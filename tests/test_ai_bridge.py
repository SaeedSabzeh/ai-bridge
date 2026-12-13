import concurrent.futures
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'ai_bridge.py'
spec = importlib.util.spec_from_file_location('ai_bridge', SCRIPT)
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)
REAL_LAUNCH_WORKER = b.launch_worker
AGY_SESSION = '0f8e2c4a-1111-4222-8333-944455556666'


def agy_stream(response='fine', session=AGY_SESSION, status='SUCCESS', agent='bridge-adviser',
               mode='request-review', steps=(), error=None, cwd=None, init=True):
    """agy --output-format stream-json output, shaped like agy 1.5.25's (init, step_update..., result).
    init=False is a turn that never started, such as a resume of a conversation agy does not know."""
    started = {'model': 'gemini-4-neon-high', 'agent': agent, 'permission_mode': mode, 'tools': ['run_command', 'view_file'],
               **({'cwd': cwd} if cwd is not None else {})}
    events = [{'event': 'init', 'conversation_id': session, 'init': started}] if init else []
    events += [{'event': 'step_update', 'step_update': {'conversation_id': session, 'step_type': 'tool', **step}}
               for step in steps]
    result = {'conversation_id': session, 'status': status, 'response': response, 'num_turns': 1}
    if error:
        result['error'] = error
    events.append({'event': 'result', 'result': result})
    return '\n'.join(json.dumps(event) for event in events) + '\n'


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.config = b.init(self.base)
        self.calls = []
        self.release = threading.Event()
        self.release.set()
        def runner(peer, question, context, base, config):
            self.calls.append((peer, question, context))
            self.release.wait(5)
            if question == 'simulate error':
                raise RuntimeError('Simulated unavailable model')
            return 'TEST DOUBLE: ' + question + ' / ' + context
        self.mailbox = b.Mailbox(self.base, self.config, runner)
        self.worker_patch = patch.object(b, 'launch_worker', side_effect=lambda base, job_id: self.mailbox.pools[b.read_json(base / 'data/requests' / (job_id + '.json'))['recipient']].submit(self.mailbox.work, job_id))
        self.worker_patch.start()

    def tearDown(self):
        self.worker_patch.stop()
        self.release.set()
        self.mailbox.close()
        self.temp.cleanup()

    def submit(self, **changes):
        data = dict(sender='chatgpt', recipient='claude', question='Review this', context='متن فارسی')
        data.update(changes)
        return b.api(self.base, '/api/requests', data)

    def wait(self, item):
        for _ in range(200):
            item = b.api(self.base, '/api/requests/' + item['id'])
            if item['status'] in b.TERMINAL:
                return item
            time.sleep(.01)
        self.fail('Job never finished')

    def test_auto_roundtrip_and_local_transcript(self):
        item = self.wait(self.submit())
        self.assertEqual(item['status'], 'answered')
        self.assertIn('متن فارسی', item['answer'])
        self.assertEqual(item, b.read_json(self.base / 'data/requests' / (item['id'] + '.json')))
        self.assertEqual(len(self.calls), 1)

    def test_simultaneous_idempotent_submission_invokes_model_once(self):
        job_id = 'a' * 32
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(lambda _: self.submit(id=job_id), range(10)))
        self.wait(items[0])
        self.assertEqual(len(self.calls), 1)
        with self.assertRaises(b.BridgeError) as caught:
            self.submit(id=job_id, question='Different question')
        self.assertEqual(caught.exception.status, 409)

    def test_manual_mcp_exchange_in_both_directions(self):
        item = b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'What is 2+2?', 'mode': 'manual'})
        self.assertEqual(item['recipient'], 'chatgpt')
        inbox = b.mcp_call(self.base, 'chatgpt', 'check_inbox', {})
        self.assertEqual(inbox['requests'][0]['id'], item['id'])
        with self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'claude', 'reply_to_peer', {'request_id': item['id'], 'answer': '4'})
        b.mcp_call(self.base, 'chatgpt', 'reply_to_peer', {'request_id': item['id'], 'answer': '4'})
        result = b.mcp_call(self.base, 'claude', 'read_reply', {'request_id': item['id']})
        self.assertEqual(result['answer'], '4')
        self.assertEqual(result['answered_by'], 'manual:chatgpt')
        self.assertEqual(self.calls, [])

    def test_inputs_and_traversal_rejected(self):
        for changes in ({'question': ''}, {'question': 123}, {'context': []}, {'context': 'x' * 80001},
                        {'sender': 'claude'}, {'mode': 'weird'}, {'id': '../escape'}):
            with self.assertRaises(b.BridgeError):
                self.submit(**changes)
        with self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'claude', 'read_reply', {'request_id': '../access-token.txt'})
        with self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'hey', 'sender': 'user'})
        self.assertEqual(self.calls, [])

    def test_limit_works_with_large_history(self):
        for _ in range(105):
            item = self.submit(mode='manual')
            b.api(self.base, '/api/requests/' + item['id'] + '/reply', {'sender': 'claude', 'answer': 'old'})
        for _ in range(8):
            self.submit(mode='manual')
        with self.assertRaises(b.BridgeError) as caught:
            self.submit(mode='manual')
        self.assertEqual(caught.exception.status, 429)

    def test_cancel_queued_request_and_error_visibility(self):
        item = self.submit(mode='manual')
        self.assertEqual(b.api(self.base, '/api/requests/' + item['id'] + '/cancel', {})['status'], 'cancelled')
        item = self.wait(self.submit(question='simulate error'))
        self.assertEqual(item['status'], 'failed')
        self.assertEqual(item['error_code'], 'worker_error')
        self.assertIn('Simulated unavailable', item['error_detail'])

    def test_recursive_review_blocked(self):
        with patch.dict(os.environ, {'AI_BRIDGE_WORKER': '1'}):
            with self.assertRaises(b.BridgeError):
                b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'ask again'})

    def test_stdio_handshake_and_tools_call(self):
        requests = [
            {'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}},
            {'jsonrpc':'2.0','method':'notifications/initialized'},
            {'jsonrpc':'2.0','id':2,'method':'tools/list'},
            {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'ask_peer','arguments':{'question':'hello','mode':'manual'}}},
        ]
        run = subprocess.run([sys.executable, str(SCRIPT), '--data-dir', str(self.base), 'mcp', '--identity', 'claude'],
                             input='\n'.join(map(json.dumps, requests)) + '\n', capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        output = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual(len(output), 3)
        self.assertEqual(output[0]['result']['protocolVersion'], '2025-06-18')
        self.assertIn('save_checkpoint', [tool['name'] for tool in output[1]['result']['tools']])
        item = json.loads(output[2]['result']['content'][0]['text'])
        self.assertEqual(item['sender'], 'claude')
        self.assertEqual(item['recipient'], 'chatgpt')

    def test_codex_conversation_view_is_filtered_and_read_only(self):
        item = self.submit(mode='manual', task_id='sample', question='Show this exchange',
                           context='PRIVATE_CONTEXT_MARKER')
        self.submit(mode='manual', task_id='other', question='Different task')
        path = self.base / 'data/requests' / (item['id'] + '.json')
        item.update(mode='auto', updated_at='2000-01-01T00:00:00+00:00')
        b.atomic_json(path, item)
        before = path.read_bytes()
        calls = [
            ('initialize', {'protocolVersion': '2025-06-18'}),
            ('tools/list', {}),
            ('resources/read', {'uri': 'ui://ai-bridge/conversation.html'}),
            ('tools/call', {'name': 'show_conversation', 'arguments': {'task_id': 'sample'}}),
            ('tools/call', {'name': 'refresh_conversation', 'arguments': {'task_id': 'sample'}}),
            ('tools/call', {'name': 'refresh_conversation', 'arguments': {'request_id': item['id']}}),
        ]
        requests = [{'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params}
                    for i, (method, params) in enumerate(calls)]
        run = subprocess.run(
            [sys.executable, str(SCRIPT), '--data-dir', str(self.base), 'mcp',
             '--identity', 'chatgpt', '--conversation-view'],
            input='\n'.join(map(json.dumps, requests)) + '\n',
            capture_output=True, encoding='utf-8', timeout=20,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        hello, tools, resource, show, refresh, details = [json.loads(line)['result'] for line in run.stdout.splitlines()]
        self.assertIn('resources', hello['capabilities'])
        self.assertIn('show_conversation', [tool['name'] for tool in tools['tools']])
        self.assertIn('text/html;profile=mcp-app', resource['contents'][0]['mimeType'])
        self.assertIn('refresh_conversation', resource['contents'][0]['text'])
        self.assertEqual(show['_meta'], refresh['_meta'])
        self.assertEqual([entry['id'] for entry in show['_meta']['conversation']['exchanges']], [item['id']])
        self.assertEqual(show['_meta']['conversation']['exchanges'][0]['status'], 'Waiting')
        self.assertIn('Show this exchange', show['content'][0]['text'])
        self.assertNotIn('PRIVATE_CONTEXT_MARKER', json.dumps(show))
        self.assertEqual(details['_meta']['request']['context'], 'PRIVATE_CONTEXT_MARKER')
        self.assertEqual(path.read_bytes(), before)

    def test_named_topics_are_isolated_and_checkpoint_persists(self):
        first = self.wait(self.submit(topic='Kaggle', question='Only in the first topic'))
        second = self.wait(self.submit(topic='Kaggle', question='A separate run'))
        self.assertNotEqual(first['task_id'], second['task_id'])
        self.assertNotIn(first['question'], self.calls[-1][2])
        notes = 'Decision: use grouped folds. Open: is the gain stable?'
        b.mcp_call(self.base, 'chatgpt', 'save_checkpoint', {'task_id': first['task_id'], 'summary': notes})
        process = subprocess.run([sys.executable, '-B', str(SCRIPT), '--data-dir', str(self.base),
                                  'checkpoint', first['task_id']], capture_output=True, encoding='utf-8', timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout)['summary'], notes)
        followup = self.wait(self.submit(task_id=first['task_id'], question='Continue the first run'))
        self.assertEqual(followup['topic'], 'Kaggle')
        self.assertIn(first['question'], self.calls[-1][2])
        self.assertNotIn(second['question'], self.calls[-1][2])

    def test_two_distinct_requests_wait_and_finish_once_each(self):
        self.release.clear()
        first = self.submit(question='First queued job')
        second = self.submit(question='Second queued job')
        deadline = time.monotonic() + 3
        while self.mailbox.get(first['id'])['status'] == 'queued' and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(self.mailbox.get(first['id'])['status'], 'running')
        self.assertEqual(self.mailbox.get(second['id'])['status'], 'queued')
        self.release.set()
        self.assertEqual(self.wait(first)['status'], 'answered')
        self.assertEqual(self.wait(second)['status'], 'answered')
        self.assertEqual([call[1] for call in self.calls], [first['question'], second['question']])

    def test_killed_worker_fails_promptly_without_replay(self):
        box = b.Mailbox(self.base, self.config, external_workers=True)
        with patch.object(b, 'launch_worker'):
            item = box.submit(dict(sender='claude', recipient='chatgpt', question='Kill the worker fixture'))
        code = '''
import sys, time
from pathlib import Path
from ai_bridge import Mailbox, config_for
base = Path(sys.argv[1])
def hold(*args):
    time.sleep(30)
Mailbox(base, config_for(base), runner=hold, external_workers=True).work(sys.argv[2])
'''
        process = subprocess.Popen([sys.executable, '-B', '-c', code, str(self.base), item['id']], cwd=SCRIPT.parent)
        try:
            deadline = time.monotonic() + 5
            while box.get(item['id'])['status'] == 'queued' and time.monotonic() < deadline:
                time.sleep(.025)
            self.assertEqual(box.get(item['id'])['status'], 'running')
        finally:
            process.kill()
            process.wait(timeout=5)
        final = box.get(item['id'])
        self.assertEqual(final['status'], 'failed')
        self.assertEqual(final['error_code'], 'worker_stopped')
        self.assertIn('before returning', final['error'])
        self.assertEqual(box.get(item['id']), final)

    def test_worker_that_never_started_fails_after_startup_deadline(self):
        box = b.Mailbox(self.base, self.config, external_workers=True)
        with patch.object(b, 'launch_worker'):
            item = box.submit(dict(sender='claude', recipient='chatgpt', question='Never start this worker'))
        self.assertEqual(box.get(item['id'])['status'], 'queued')
        item['start_by'] = '2000-01-01T00:00:00.000000+00:00'
        b.atomic_json(box.path(item['id']), item)
        self.assertEqual(box.get(item['id'])['error_code'], 'launch_failed')

    def test_panel_finds_bridge_and_python_in_moved_directory(self):
        moved = self.base / 'moved bridge with spaces'
        project = moved / 'nested project'
        project.mkdir(parents=True)
        for filename in ('ai_bridge.py', 'peer_sessions.py'):
            (moved / filename).touch()
        hook = (SCRIPT.parent / 'plugin/hooks/register.tsx').read_text(encoding='utf-8')
        bootstrap = hook.split('const DISCOVER = `', 1)[1].split('`', 1)[0]
        env = os.environ.copy()
        env.pop('AI_BRIDGE_HOME', None)
        result = subprocess.run([sys.executable, '-B', '-c', bootstrap], cwd=project, env=env,
                                capture_output=True, encoding='utf-8', timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        location = json.loads(result.stdout)
        self.assertEqual(Path(location['root']), moved.resolve())
        self.assertEqual(Path(location['python']).resolve(), Path(sys.executable).resolve())

    def test_provider_limit_is_actionable_and_never_retried_on_resume(self):
        session = 'saved-session-123'
        b.SessionStore(self.base).set('claude', 'topic', session)
        result = {'is_error': True, 'num_turns': 1, 'api_error': 'usage_limit_reached',
                  'result': "You've hit your weekly limit · resets Nov 9, 7pm (Europe/Rome)"}
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'auth_status'), \
                patch.object(b, 'run_process', return_value=(1, json.dumps(result), '')) as process:
            with self.assertRaises(b.ReviewError) as caught:
                b.cli_reply('claude', 'Continue', '', self.base, self.config, task_id='topic')
        self.assertEqual(process.call_count, 1)
        self.assertEqual(caught.exception.code, 'usage_limit')
        self.assertIn('Claude has reached its weekly limit', str(caught.exception))
        self.assertIn('Nov 9, 7pm (Europe/Rome)', str(caught.exception))
        self.assertEqual(b.SessionStore(self.base).get('claude', 'topic'), session)

    def test_resume_only_falls_back_for_confirmed_missing_session(self):
        session = 'saved-session-123'
        b.SessionStore(self.base).set('claude', 'topic', session)
        progress = []
        responses = [(1, '', 'No conversation found with session ID: ' + session),
                     (0, json.dumps({'result': 'answer', 'session_id': 'new-session-123'}), '')]
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'auth_status'), \
                patch.object(b, 'run_process', side_effect=responses) as process:
            answer = b.cli_reply('claude', 'Continue', '', self.base, self.config, task_id='topic',
                                 checkpoint='Older decision', history='Recent exchange',
                                 progress=lambda message, **fields: progress.append(fields))
        self.assertEqual(answer, 'answer')
        self.assertEqual(process.call_count, 2)
        self.assertIn('--resume', process.call_args_list[0].args[0])
        self.assertIn('Older decision', process.call_args_list[1].args[3])
        self.assertIn('Recent exchange', process.call_args_list[1].args[3])
        self.assertEqual(progress[-1]['continuity'], 'recovered')
        self.assertEqual(b.SessionStore(self.base).get('claude', 'topic'), 'new-session-123')

    def test_codex_missing_session_starts_fresh_with_real_cli_message(self):
        session = '00000000-0000-4000-8000-000000000000'
        b.SessionStore(self.base).set('chatgpt', 'topic', session)
        # Exact stderr from `codex exec resume` with an unknown thread ID (checked against the real CLI).
        missing = ('Error: thread/resume: thread/resume failed: no rollout found for thread id '
                   + session + ' (code -32600)\n')
        fresh = '\n'.join(json.dumps(event) for event in (
            {'type': 'thread.started', 'thread_id': 'new-thread-123'},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'answer'}},
            {'type': 'turn.completed'}))
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'auth_status'), \
                patch.object(b, 'run_process', side_effect=[(0, '--ignore-user-config', ''), (0, '', ''), (1, '', missing), (0, fresh, '')]) as process:
            answer = b.cli_reply('chatgpt', 'Continue', '', self.base, self.config, task_id='topic')
        self.assertEqual(answer, 'answer')
        turns = process.call_args_list[2:]  # The first two calls only read Codex's --help output.
        self.assertEqual(len(turns), 2)
        self.assertIn('resume', turns[0].args[0])
        self.assertNotIn('resume', turns[1].args[0])
        self.assertEqual(b.SessionStore(self.base).get('chatgpt', 'topic'), 'new-thread-123')

    def test_codex_other_resume_failure_keeps_session_and_does_not_retry(self):
        session = '00000000-0000-4000-8000-000000000000'
        b.SessionStore(self.base).set('chatgpt', 'topic', session)
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'auth_status'), \
                patch.object(b, 'run_process', side_effect=[(0, '--ignore-user-config', ''), (0, '', ''), (1, '', 'Error: stream disconnected before completion')]) as process:
            with self.assertRaises(b.ReviewError) as caught:
                b.cli_reply('chatgpt', 'Continue', '', self.base, self.config, task_id='topic')
        self.assertEqual(caught.exception.code, 'provider_error')
        self.assertEqual(process.call_count, 3)  # Two --help checks and one provider turn, no retry.
        self.assertEqual(b.SessionStore(self.base).get('chatgpt', 'topic'), session)

    def test_resume_and_checkpoint_recovery_across_worker_processes(self):
        box = b.Mailbox(self.base, self.config, external_workers=True)
        code = '''
import json, sys
from pathlib import Path
import ai_bridge as bridge
base, job, missing = Path(sys.argv[1]), sys.argv[2], sys.argv[3] == 'missing'
bridge.executable_for = lambda *args: ['fixture-claude']
bridge.auth_status = lambda *args: None
def reply(command, cwd, timeout, prompt, env=None):
    if missing and '--resume' in command:
        return 1, '', 'No conversation found with session ID: fixture-session'
    return 0, json.dumps({'result': 'fixture reply', 'session_id': 'fixture-session'}), ''
bridge.run_process = reply
bridge.Mailbox(base, bridge.config_for(base), runner=bridge.cli_reply, external_workers=True).work(job)
'''

        def run_worker(**fields):
            missing = fields.pop('missing', False)
            with patch.object(b, 'launch_worker'):
                item = box.submit(dict(sender='chatgpt', recipient='claude', **fields))
            process = subprocess.run([sys.executable, '-B', '-c', code, str(self.base), item['id'],
                                      'missing' if missing else 'present'], cwd=SCRIPT.parent,
                                     capture_output=True, encoding='utf-8', timeout=10)
            self.assertEqual(process.returncode, 0, process.stderr)
            return box.get(item['id'])

        first = run_worker(topic='Model validation', question='Original decision')
        self.assertEqual(first['continuity'], 'new')
        task_id = first['task_id']
        resumed = run_worker(task_id=task_id, question='Continue after restart')
        self.assertEqual(resumed['continuity'], 'resumed')
        self.assertNotIn('shared_history', resumed)
        box.checkpoint(task_id, 'Decision: grouped folds. Open: inspect drift.')
        for index in range(6):
            item = box.submit(dict(sender='chatgpt', recipient='claude', mode='manual',
                                   task_id=task_id, question=f'Recent exchange {index}'))
            box.reply(item['id'], dict(sender='claude', answer='Understood'))
        recovered = run_worker(task_id=task_id, question='Recover the discussion', missing=True)
        self.assertEqual(recovered['continuity'], 'recovered')
        self.assertIn('grouped folds', recovered['shared_checkpoint'])
        self.assertIn('inspect drift', recovered['shared_checkpoint'])
        self.assertIn('Recent exchange 0', recovered['shared_history'])
        self.assertNotIn('Original decision', recovered['shared_history'])

    def test_transient_process_launch_is_retried_only_before_start(self):
        with patch.object(b.subprocess, 'Popen') as spawn, patch.object(b.time, 'sleep'):
            process = spawn.return_value
            process.communicate.return_value = (b'hello', b'')
            process.returncode = 0
            spawn.side_effect = [OSError(b.errno.EAGAIN, 'resource unavailable'), process]
            self.assertEqual(b.run_process(['fixture'], self.base, 10), (0, 'hello', ''))
        self.assertEqual(spawn.call_count, 2)
        process.communicate.assert_called_once()

    def test_uncertain_timeout_does_not_replay_a_saved_session(self):
        b.SessionStore(self.base).set('claude', 'topic', 'new-session-123')
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'auth_status'), \
                patch.object(b, 'run_process', side_effect=b.ReviewError('timeout', 'Timed out.')) as process:
            with self.assertRaises(b.ReviewError):
                b.cli_reply('claude', 'Continue', '', self.base, self.config, task_id='topic')
        self.assertEqual(process.call_count, 1)
        self.assertEqual(b.SessionStore(self.base).get('claude', 'topic'), 'new-session-123')

    def test_worker_auth_refuses_api_billing(self):
        cases = [('claude', (0, '{"authMethod":"api_key"}', '')),
                 ('chatgpt', (0, 'Logged in using an API key', ''))]
        for peer, result in cases:
            with patch.object(b, 'run_process', return_value=result):
                with self.assertRaises(b.BridgeError):
                    b.auth_status(peer, ['mock'], self.base)
        with patch.dict(os.environ, {'ANTHROPIC_API_KEY':'secret', 'OPENAI_API_KEY':'secret', 'CLAUDECODE':'1'}):
            env = b.clean_env()
            self.assertNotIn('ANTHROPIC_API_KEY', env)
            self.assertNotIn('OPENAI_API_KEY', env)
            self.assertNotIn('CLAUDECODE', env)

    def test_cli_adapters_parse_success_and_errors(self):
        for peer in b.PEERS:
            captured = []
            def process(cmd, cwd, timeout, input_text=None, env=None):
                captured.append((cmd, input_text, env))
                if '--help' in cmd:
                    return (0, '--ignore-user-config', '')
                if peer == 'claude':
                    return (0, '{"is_error":false,"result":"an answer"}', '')
                if peer == 'antigravity':
                    return (0, agy_stream('an answer', cwd=str(cwd)), '')
                return (0, '{"type":"item.completed","item":{"type":"agent_message","text":"an answer"}}\n', '')
            with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'auth_status'), patch.object(b, 'run_process', side_effect=process):
                answer = b.cli_reply(peer, 'literal $(bad) & `test`', 'context', self.base, self.config)
            self.assertEqual(answer, 'an answer')
            cmd, stdin, env = captured[-1]
            self.assertNotIn('literal $(bad) & `test`', cmd)
            self.assertIn('literal $(bad) & `test`', stdin)
            self.assertNotIn('--dangerously-skip-permissions', cmd)
            if peer == 'antigravity':  # Runs with the bridge's own agy profile and read-only agent, never the user's.
                self.assertEqual(Path(env['USERPROFILE']), b.agy_home(self.base).resolve())
                self.assertEqual(cmd[cmd.index('--agent') + 1], 'bridge-adviser')
                self.assertIn('literal $(bad) & `test`', json.loads(stdin)['message']['content'])
                self.assertNotIn('--mode', cmd)
                self.assertNotIn('--add-dir', cmd)
            if peer == 'chatgpt':
                self.assertIn('read-only', cmd)
                self.assertGreater(cmd.index('--ignore-user-config'), cmd.index('exec'))

    def test_restart_does_not_replay_uncertain_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            config = b.init(base)
            item = dict(id='f'*32, mode='auto', status='running', sender='claude', recipient='chatgpt', created_at=b.now())
            b.atomic_json(base / 'data/requests' / ('f'*32 + '.json'), item)
            mailbox = b.Mailbox(base, config, runner=lambda *args: self.fail('Replayed uncertain request'), recover=True)
            self.assertEqual(mailbox.get('f'*32)['status'], 'failed')
            mailbox.close()

    def test_followup_task_includes_prior_experiment(self):
        first = self.wait(self.submit(question='Baseline score: 0.71', task_id='kaggle-test'))
        self.wait(self.submit(question='New score: 0.73. What next?', task_id='kaggle-test'))
        self.assertIn('Baseline score: 0.71', self.calls[-1][2])
        self.assertIn(first['answer'], self.calls[-1][2])
        self.wait(self.submit(question='Unrelated task', task_id='separate-task'))
        self.assertNotIn('Baseline score: 0.71', self.calls[-1][2])

    def test_cross_process_manual_messages(self):
        commands = [[sys.executable, str(SCRIPT), '--data-dir', str(self.base), 'ask', '--from', 'claude', '--to', 'chatgpt', '--manual', '--question', 'process ' + str(i)] for i in range(6)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda cmd: subprocess.run(cmd, capture_output=True, text=True, timeout=15), commands))
        self.assertTrue(all(result.returncode == 0 for result in results), [result.stderr for result in results])
        self.assertEqual(len(b.api(self.base, '/api/requests')['requests']), 6)

    @unittest.skipUnless(os.name == 'nt', 'Windows desktop install layout')
    def test_codex_desktop_discovery_without_path(self):
        home = self.base / 'user'
        install = home / 'AppData/Local/OpenAI/Codex/bin'
        old, new = (install / version / 'codex.exe' for version in ('old', 'new'))
        for executable in (old, new):
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b'fixture')
        os.utime(old, (1000, 1000))
        os.utime(new, (2000, 2000))
        with patch.dict(os.environ, {'USERPROFILE': str(home), 'LOCALAPPDATA': str(self.base / 'redirected'),
                                     'AI_BRIDGE_CODEX': ''}), patch.object(b.shutil, 'which', return_value=None):
            self.assertEqual(b.executable_for('chatgpt', self.base, {}), [str(new.resolve())])
            self.assertEqual(b.executable_for('chatgpt', self.base, {'codex_path': str(old)}),
                             [str(old.resolve())])

    def test_real_async_worker_reports_missing_cli(self):
        self.config['codex_path'] = str(self.base / 'nonexistent-cli.exe')
        b.atomic_json(self.base / 'bridge-config.json', self.config)
        processes = []
        def capture_worker(*args):
            processes.append(REAL_LAUNCH_WORKER(*args))
        with patch.object(b, 'launch_worker', capture_worker):
            item = self.wait(self.submit(sender='claude', recipient='chatgpt'))
        for process in processes:
            process.wait(timeout=10)
        self.assertEqual(item['status'], 'failed')
        self.assertEqual(item['error_code'], 'cli_missing')
        self.assertIn('codex CLI was not found', item['error'])

    def test_tool_replies_are_brief_and_inbox_shows_waiting_questions_in_full(self):
        asked = b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'Long question ' + 'x' * 400,
                                                             'context': 'BULKY_CONTEXT', 'mode': 'manual'})
        self.assertEqual(asked['status'], 'queued')
        self.assertIn('do not submit', asked['next'])
        for hidden in ('question', 'context', 'events'):
            self.assertNotIn(hidden, asked)
        inbox = b.mcp_call(self.base, 'chatgpt', 'check_inbox', {})
        self.assertEqual(inbox['waiting_for_you'], 1)
        self.assertEqual(inbox['requests'][0]['context'], 'BULKY_CONTEXT')
        self.assertTrue(inbox['requests'][0]['question'].endswith('x' * 400))
        self.assertEqual(b.mcp_call(self.base, 'claude', 'check_inbox', {}), {'waiting_for_you': 0, 'requests': []})
        replied = b.mcp_call(self.base, 'chatgpt', 'reply_to_peer', {'request_id': asked['id'], 'answer': 'Done'})
        self.assertNotIn('context', replied)
        read = b.mcp_call(self.base, 'claude', 'read_reply', {'request_id': asked['id']})
        self.assertEqual((read['status'], read['answer']), ('answered', 'Done'))
        self.assertNotIn('BULKY_CONTEXT', json.dumps(read))
        self.assertNotIn('next', read)
        summary = b.mcp_call(self.base, 'chatgpt', 'check_inbox', {})
        self.assertEqual(summary['waiting_for_you'], 0)
        self.assertLessEqual(len(summary['requests'][0]['question']), 201)
        self.assertNotIn('answer', summary['requests'][0])
        self.assertNotIn('context', summary['requests'][0])

    def test_ask_peer_waits_for_the_automatic_answer(self):
        answered = b.mcp_call(self.base, 'chatgpt', 'ask_peer', {'question': 'Wait for me', 'wait_seconds': 10})
        self.assertEqual(answered['status'], 'answered')
        self.assertIn('Wait for me', answered['answer'])
        self.release.clear()
        pending = b.mcp_call(self.base, 'chatgpt', 'ask_peer', {'question': 'Too slow', 'wait_seconds': 0})
        self.assertIn(pending['status'], ('queued', 'running'))
        self.assertNotIn('answer', pending)
        self.assertEqual(b.mcp_call(self.base, 'chatgpt', 'read_reply',
                                    {'request_id': pending['id'], 'wait_seconds': 0})['status'], pending['status'])
        self.release.set()
        later = b.mcp_call(self.base, 'chatgpt', 'read_reply', {'request_id': pending['id'], 'wait_seconds': 10})
        self.assertEqual(later['status'], 'answered')
        for bad in ('5', 51, -1, True, 1.5):
            with self.assertRaises(b.BridgeError):
                b.mcp_call(self.base, 'chatgpt', 'ask_peer', {'question': 'Bad wait', 'wait_seconds': bad})

    def test_stale_manual_question_expires_and_never_blocks_automatic_requests(self):
        old = self.submit(mode='manual', question='Forgotten question')
        path = self.base / 'data/requests' / (old['id'] + '.json')
        stale = (b.dt.datetime.now(b.dt.timezone.utc) - b.dt.timedelta(hours=b.MANUAL_EXPIRY_HOURS + 1))
        old['created_at'] = stale.isoformat(timespec='microseconds')
        b.atomic_json(path, old)
        expired = b.api(self.base, '/api/requests/' + old['id'])
        self.assertEqual((expired['status'], expired['error_code']), ('failed', 'expired'))
        self.assertEqual(b.read_json(path)['status'], 'failed')
        fresh = self.submit(mode='manual', question='Asked just now')
        self.assertEqual(b.api(self.base, '/api/requests/' + fresh['id'])['status'], 'queued')
        for _ in range(b.MAX_PENDING - 1):
            self.submit(mode='manual')
        self.assertEqual(self.wait(self.submit(question='Automatic still works'))['status'], 'answered')

    def test_damaged_or_stray_files_do_not_break_the_mailbox(self):
        good = self.submit(mode='manual', question='Still readable')
        folder = self.base / 'data/requests'
        (folder / ('d' * 32 + '.json')).write_text('{not json', encoding='utf-8')
        (folder / ('e' * 32 + '.json')).write_text('{"id": 1}', encoding='utf-8')
        (folder / 'notes.json').write_text('[]', encoding='utf-8')
        for name, stamp in (('1' * 32, 'broken'), ('2' * 32, '2026-11-10T12:00:00')):  # Not a date; no time zone.
            b.atomic_json(folder / (name + '.json'), {**good, 'id': name, 'created_at': stamp, 'updated_at': stamp})
        self.assertEqual([item['id'] for item in b.api(self.base, '/api/requests')['requests']], [good['id']])
        self.assertEqual(self.submit(mode='manual', question='A new one')['status'], 'queued')
        with self.assertRaises(b.BridgeError) as caught:
            b.api(self.base, '/api/requests/' + 'd' * 32)
        self.assertEqual(caught.exception.status, 500)
        requests = [{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                     'params': {'name': 'read_reply', 'arguments': {'request_id': 'e' * 32, 'wait_seconds': 0}}},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'check_inbox', 'arguments': {}}}]
        run = subprocess.run([sys.executable, str(SCRIPT), '--data-dir', str(self.base), 'mcp', '--identity', 'claude'],
                             input='\n'.join(map(json.dumps, requests)) + '\n', capture_output=True, encoding='utf-8', timeout=10)
        damaged, inbox = [json.loads(line)['result'] for line in run.stdout.splitlines()]
        self.assertTrue(damaged['isError'])
        self.assertFalse(inbox['isError'])
        self.assertEqual(json.loads(inbox['content'][0]['text'])['waiting_for_you'], 2)

    def test_question_or_context_with_a_credential_is_refused(self):
        # Built at run time so this file itself never contains anything that looks like a credential.
        samples = ['gh' + 'p_' + 'a1B2' * 9, 's' + 'k-' + 'proj-' + 'Zz09' * 8, 'AK' + 'IA' + 'ABCD1234EFGH5678',
                   '-----BEGIN RSA ' + 'PRIVATE KEY-----']
        for secret in samples:
            for field in ('question', 'context'):
                with self.assertRaises(b.BridgeError) as caught:
                    self.submit(mode='manual', **{field: 'please check ' + secret})
                self.assertIn(field, str(caught.exception))
                self.assertNotIn(secret, str(caught.exception))
        self.assertEqual(list((self.base / 'data/requests').glob('*.json')), [])
        self.assertIsNone(b.secret_in('task sk-learn pipeline, risk-adjusted, token = os.environ["KEY"]'))

    def test_workspace_is_validated_stored_and_used_as_the_peer_folder(self):
        project = self.base / 'my project'
        project.mkdir()
        for bad in ('relative/folder', str(self.base / 'missing'), 5, 'x' * 1001):
            with self.assertRaises(b.BridgeError):
                self.submit(mode='manual', workspace=bad)
        self.assertEqual(self.submit(mode='manual', workspace=str(project))['workspace'], str(project.resolve()))
        fixture = b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'q', 'mode': 'manual'}, str(project))
        self.assertEqual(fixture['workspace'], str(project.resolve()))
        seen = []

        def process(cmd, cwd, timeout, input_text=None, env=None):
            seen.append((cmd, Path(cwd), input_text))
            return (0, '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n', '')
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'ready'), \
                patch.object(b, 'run_process', side_effect=process), patch.object(b, 'codex_windows_sandbox', return_value='elevated'):
            b.cli_reply('chatgpt', 'Look at the code', '', self.base, self.config, sender='claude', workspace=str(project))
            b.cli_reply('chatgpt', 'No folder', '', self.base, self.config, sender='claude', workspace=str(self.base / 'gone'))
            b.cli_reply('chatgpt', 'Locked down', '', self.base, {**self.config, 'peer_tools': False},
                        sender='claude', workspace=str(project))
        (with_folder, without_folder, locked) = seen
        # The folder's real path: a temp folder can be named in its short 8.3 form (RUNNER~1 on GitHub's runners).
        self.assertEqual(with_folder[1], project.resolve())
        self.assertIn(str(project.resolve()), with_folder[2])
        self.assertIn('read-only', with_folder[2])
        self.assertIn('windows.sandbox="elevated"', with_folder[0])
        self.assertIn('web_search="live"', with_folder[0])
        self.assertNotIn('features.shell_tool=false', with_folder[0])
        self.assertEqual(without_folder[1], self.base / 'data/workers/chatgpt')
        self.assertEqual(locked[1], self.base / 'data/workers/chatgpt')
        self.assertIn('features.shell_tool=false', locked[0])
        self.assertIn('do not run tools', locked[2])
        for cmd, _, _ in seen:
            self.assertIn('sandbox_mode="read-only"', cmd)
            self.assertNotIn('--dangerously-bypass-approvals-and-sandbox', cmd)

    def test_codex_answer_is_the_last_message_after_lookups(self):
        events = '\n'.join(json.dumps(event) for event in (
            {'type': 'thread.started', 'thread_id': 'new-thread-123'},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'I will read the file first.'}},
            {'type': 'item.completed', 'item': {'type': 'command_execution', 'command': 'git diff', 'exit_code': 0}},
            {'type': 'item.completed', 'item': {'type': 'web_search', 'query': 'python release'}},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'The final answer.'}},
            {'type': 'turn.completed'}))
        notes = []
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'ready'), \
                patch.object(b, 'run_process', return_value=(0, events, '')):
            answer = b.cli_reply('chatgpt', 'Review', '', self.base, self.config, task_id='topic',
                                 progress=lambda message, **fields: notes.append(message))
        self.assertEqual(answer, 'The final answer.')
        self.assertIn('Codex ran 2 read-only lookups before answering', notes)

    def test_sign_in_is_checked_every_turn_and_only_the_codex_version_check_is_remembered(self):
        executable = self.base / 'fake-cli.exe'
        executable.write_bytes(b'fixture')
        with patch.object(b, 'auth_status') as auth, \
                patch.object(b, 'run_process', return_value=(0, '--ignore-user-config', '')) as process:
            for _ in range(3):
                b.ready('chatgpt', [str(executable)], self.base, self.base)
            self.assertEqual((auth.call_count, process.call_count), (3, 2))
            b.ready('claude', [str(executable)], self.base, self.base)
            self.assertEqual((auth.call_count, process.call_count), (4, 2))
            os.utime(executable, (1000, 1000))  # An updated CLI is checked again.
            b.ready('chatgpt', [str(executable)], self.base, self.base)
            self.assertEqual(process.call_count, 4)
        # A login that changed to API billing after an earlier good check is still refused.
        with patch.object(b, 'run_process', return_value=(0, 'Logged in using an API key', '')):
            with self.assertRaises(b.BridgeError):
                b.ready('chatgpt', [str(executable)], self.base, self.base)

    def test_resumed_session_gets_the_current_rules_and_only_the_final_codex_message(self):
        b.SessionStore(self.base).set('chatgpt', 'topic', '00000000-0000-4000-8000-000000000000')
        events = '\n'.join(json.dumps(event) for event in (
            {'type': 'turn.started'},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'Working...'}},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'Final answer'}}))
        with patch.object(b, 'executable_for', return_value=['fake']), patch.object(b, 'ready'), \
                patch.object(b, 'run_process', return_value=(0, events, '')) as process:
            answer = b.cli_reply('chatgpt', 'Continue', '', self.base, self.config, task_id='topic')
        self.assertEqual(answer, 'Final answer')
        command, prompt = process.call_args.args[0], process.call_args.args[3]
        self.assertIn('resume', command)
        self.assertIn('replacing any earlier rule', prompt)
        self.assertIn('never edit', prompt)

    def test_config_accepts_model_settings_and_rejects_bad_ones(self):
        path = self.base / 'bridge-config.json'
        b.atomic_json(path, {**self.config, 'codex_model': 'gpt-example', 'codex_effort': 'high', 'claude_model': 'opus',
                             'antigravity_model': 'neon', 'antigravity_effort': 'high'})
        captured = []

        def process(cmd, cwd, timeout, input_text=None, env=None):
            captured.append(cmd)
            if 'fake-antigravity' in cmd:
                return (0, agy_stream('ok', cwd=str(cwd)), '')
            return (0, '{"is_error":false,"result":"ok"}', '') if 'fake-claude' in cmd else \
                (0, '{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n', '')
        for peer in b.PEERS:
            with patch.object(b, 'executable_for', return_value=['fake-' + peer]), patch.object(b, 'ready'), \
                    patch.object(b, 'run_process', side_effect=process):
                b.cli_reply(peer, 'Hello', '', self.base, b.config_for(self.base))
        claude, codex, agy = captured
        self.assertEqual(claude[claude.index('--model') + 1], 'opus')
        self.assertEqual((agy[agy.index('--model') + 1], agy[agy.index('--effort') + 1]), ('neon', 'high'))
        self.assertEqual(codex[codex.index('--model') + 1], 'gpt-example')
        self.assertIn('model_reasoning_effort="high"', codex)
        for key, value in (('codex_model', '--oss'), ('claude_effort', 'high; rm'), ('antigravity_model', '--mode=auto'), ('peer_tools', 'yes'),
                           ('timeout_seconds', 5), ('codex_windows_sandbox', 'none')):
            b.atomic_json(path, {**self.config, key: value})
            with self.assertRaises(b.BridgeError):
                b.config_for(self.base)

    def test_a_working_reviewer_gets_an_hour_by_default_and_up_to_four(self):
        self.assertEqual(self.config['timeout_seconds'], 3600)
        path = self.base / 'bridge-config.json'
        b.atomic_json(path, {**self.config, 'timeout_seconds': 4 * 3600})
        self.assertEqual(b.config_for(self.base)['timeout_seconds'], 4 * 3600)
        b.atomic_json(path, {**self.config, 'timeout_seconds': 4 * 3600 + 1})
        with self.assertRaises(b.BridgeError):
            b.config_for(self.base)

    def test_timeout_says_the_reviewer_was_still_working(self):
        with self.assertRaises(b.ReviewError) as caught:
            b.run_process([sys.executable, '-c', 'import time; time.sleep(30)'], self.base, 1)
        self.assertEqual(caught.exception.code, 'timeout')
        self.assertIn('did not finish within 1 seconds', str(caught.exception))
        self.assertIn('timeout_seconds', str(caught.exception))

    def test_cancelled_request_stops_waiting_for_its_provider(self):
        job = 'c' * 32
        stamp = b.now()
        path = self.base / 'data/requests' / (job + '.json')
        b.atomic_json(path, dict(id=job, sender='chatgpt', recipient='claude', question='Wait', context='', mode='auto',
                                 task_id=job, status='queued', created_at=stamp, updated_at=stamp, answer=None, error=None))
        done = threading.Event()
        worker = threading.Thread(target=lambda: (self.mailbox.work(job), done.set()))
        # Another request holds the provider, so this one waits in line.
        with patch.object(b, 'LOCK_RECHECK_SECONDS', .05), b.FileLock(self.base / 'data/claude.lock'):
            worker.start()
            # Cancel only once the worker has claimed the request and is waiting for the provider.
            for _ in range(500):
                if b.read_json(path).get('worker_lock'):
                    break
                time.sleep(.01)
            self.assertTrue(b.read_json(path).get('worker_lock'))
            self.assertFalse(done.is_set())
            self.assertEqual(b.api(self.base, '/api/requests/' + job + '/cancel', {})['status'], 'cancelled')
            self.assertTrue(done.wait(5))
        worker.join(5)
        self.assertEqual(self.calls, [])
        self.assertEqual(b.read_json(path)['status'], 'cancelled')

    @unittest.skipUnless(os.name == 'nt', 'Only Windows refuses to replace a file that is open elsewhere.')
    def test_save_waits_while_the_file_is_open_elsewhere(self):
        path = self.base / 'held.json'
        b.atomic_json(path, {'n': 1})
        # Python opens files without FILE_SHARE_DELETE, so this handle makes a plain os.replace fail.
        reader = path.open('rb')
        self.addCleanup(reader.close)
        release = threading.Timer(.3, reader.close)
        release.start()
        self.addCleanup(release.join)
        b.atomic_json(path, {'n': 2})
        self.assertEqual(b.read_json(path), {'n': 2})
        self.assertEqual(list(self.base.glob('held.json.*.tmp')), [])

    def test_save_gives_up_on_a_lasting_lock_and_never_retries_other_errors(self):
        path = self.base / 'held.json'
        b.atomic_json(path, {'n': 1})
        locked = PermissionError(13, 'Access is denied')
        locked.winerror = 5
        with patch.object(b.os, 'replace', side_effect=locked) as replace, patch.object(b.time, 'sleep'):
            with self.assertRaises(PermissionError):
                b.atomic_json(path, {'n': 2})
        self.assertEqual(replace.call_count, b.REPLACE_ATTEMPTS)
        # A real permission problem (no Windows lock code) fails at once.
        with patch.object(b.os, 'replace', side_effect=PermissionError(13, 'Permission denied')) as replace, \
                patch.object(b.time, 'sleep'):
            with self.assertRaises(PermissionError):
                b.atomic_json(path, {'n': 2})
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(b.read_json(path), {'n': 1})
        self.assertEqual(list(self.base.glob('held.json.*.tmp')), [])

    def test_readme_is_the_only_guide_and_setup_never_overwrites_it(self):
        readme = SCRIPT.parent / 'README.md'
        before = readme.read_bytes()
        self.assertEqual(b.guide(self.base), readme.read_text(encoding='utf-8'))
        with patch('builtins.print'):
            b.setup(self.base, refresh_docs=True)
        self.assertEqual((self.base / 'README.md').read_text(encoding='utf-8'), readme.read_text(encoding='utf-8'))
        self.assertIn('ask --from YOUR_NAME', (self.base / 'CLAUDE.md').read_text(encoding='utf-8'))
        self.assertIn('Note for ChatGPT', (self.base / 'AGENTS.md').read_text(encoding='utf-8'))
        self.assertEqual(readme.read_bytes(), before)

    # Image requests. Codex is replaced by a fake run that leaves a picture where Codex's image tool would.
    THREAD = '01a1ff29-4272-7870-8495-cd1070e8839e'

    def image_setup(self, caption='A blue square.', make_image=True, during_run=None):
        project = self.base / 'project'
        project.mkdir(exist_ok=True)
        # The bridge stores the real path; a temp folder can have a short 8.3 name (RUNNER~1) on Windows.
        project = project.resolve()
        home = self.base / 'codex-home'
        folder = home / 'generated_images' / self.THREAD
        folder.mkdir(parents=True, exist_ok=True)
        runs = []

        def run(command, cwd, timeout, prompt=None, env=None):
            if command[-1] == '-':
                runs.append((command, cwd, prompt))
                if make_image:
                    (folder / 'exec-1.png').write_bytes(b'\x89PNG fake')
                if during_run:
                    during_run()
                events = [{'type': 'thread.started', 'thread_id': self.THREAD}, {'type': 'turn.started'}]
                if caption:
                    events.append({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': caption}})
                events.append({'type': 'turn.completed'})
                return 0, '\n'.join(map(json.dumps, events)), ''
            return 0, '', ''

        patches = [patch.object(b, 'executable_for', return_value=['codex']), patch.object(b, 'ready'),
                   patch.object(b, 'run_process', side_effect=run), patch.dict(os.environ, {'CODEX_HOME': str(home)})]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        return project, runs

    def test_image_request_saves_a_new_file_through_codex_image_tool(self):
        project, runs = self.image_setup()
        item = b.mcp_call(self.base, 'claude', 'generate_image',
                          {'prompt': 'A blue square on white', 'save_to': 'art/square.png', 'wait_seconds': 10}, str(project))
        self.assertEqual(item['status'], 'answered', item)
        self.assertEqual(item['kind'], 'image')
        saved = project / 'art' / 'square.png'
        self.assertEqual(Path(item['image_path']), saved)
        self.assertEqual(saved.read_bytes(), b'\x89PNG fake')
        self.assertIn('A blue square.', item['answer'])
        self.assertIn(str(saved), item['answer'])
        command, cwd, prompt = runs[0]
        self.assertIn('features.image_generation=true', command)
        self.assertIn('features.shell_tool=false', command)
        self.assertIn('--ephemeral', command)
        self.assertNotEqual(Path(cwd).resolve(), project.resolve())
        self.assertTrue(prompt.startswith(b.IMAGE_RULES))
        self.assertTrue(prompt.endswith('A blue square on white'))
        # A retry of the same request returns it instead of refusing the file it created.
        record = b.read_json(self.base / 'data/requests' / (item['id'] + '.json'))
        again = b.api(self.base, '/api/requests', {key: record[key] for key in
                      ('id', 'sender', 'recipient', 'kind', 'question', 'save_to', 'workspace')})
        self.assertEqual(again['status'], 'answered')
        with self.assertRaises(b.BridgeError):
            b.api(self.base, '/api/requests', {key: record[key] for key in ('id', 'sender', 'recipient', 'question', 'workspace')})
        self.assertEqual(len(runs), 1)

    # Antigravity's pictures: agy is replaced by a fake run that leaves one where the real agy 1.5.30 does, in its
    # profile's brain folder under the conversation's ID, next to another conversation's picture.
    def agy_image_setup(self, make_image=True, sign_in=0, stderr='', **stream):
        project = self.base / 'project'
        project.mkdir(exist_ok=True)
        brain = b.agy_home(self.base) / '.gemini/antigravity-cli/brain'
        for session, name in ((AGY_SESSION, 'bike_2.jpg'), ('11111111-1111-4222-8333-944455556666', 'other.jpg')):
            (brain / session).mkdir(parents=True)
            if make_image or name == 'other.jpg':
                (brain / session / name).write_bytes(b'\xff\xd8 ' + name.encode())
        runs, clock = [], [0]

        def check(command, cwd, timeout, prompt=None, env=None):
            if 'usage' in command:
                clock[0] += sign_in
                return 0, '{"status": "SUCCESS"}', ''
            settings = b.read_json(b.agy_home(self.base) / '.gemini/antigravity-cli/settings.json')
            runs.append(dict(command=command, cwd=cwd, timeout=timeout, prompt=prompt, env=env, settings=settings))
            return 0, agy_stream(**{'response': 'A red bike.', 'agent': 'bridge-painter', 'cwd': str(cwd), **stream}), stderr

        for item in (patch.object(b, 'executable_for', return_value=['agy']), patch.object(b, 'run_process', side_effect=check),
                     patch.object(b.time, 'monotonic', side_effect=lambda real=time.monotonic: real() + clock[0])):
            item.start()
            self.addCleanup(item.stop)
        return project.resolve(), runs

    def test_antigravity_makes_a_picture_with_only_its_image_tool(self):
        project, runs = self.agy_image_setup(sign_in=100)
        item = b.mcp_call(self.base, 'claude', 'generate_image',
                          {'prompt': 'A red bike, 16:9', 'save_to': 'art/bike.png', 'to': 'antigravity', 'wait_seconds': 10},
                          str(project))
        self.assertEqual((item['status'], item['recipient']), ('answered', 'antigravity'), item)
        saved = project / 'art' / 'bike.jpg'  # agy makes JPEG, so the name follows.
        self.assertEqual(Path(item['image_path']), saved)
        self.assertEqual(saved.read_bytes(), b'\xff\xd8 bike_2.jpg')  # This conversation's picture, not the other one's.
        self.assertIn('A red bike.', item['answer'])
        run, = runs
        self.assertEqual(run['command'][run['command'].index('--agent') + 1], 'bridge-painter')
        self.assertTrue(json.loads(run['prompt'])['message']['content'].endswith('DESCRIPTION:\nA red bike, 16:9'))
        self.assertLessEqual(run['timeout'], self.config['timeout_seconds'] - 99)  # The sign-in check counts too.
        self.assertTrue(b.same_folder(run['cwd'], b.agy_workdir(self.base)))
        self.assertTrue(b.same_folder(run['env']['HOME'], b.agy_home(self.base)))
        agent = (b.agy_home(self.base) / '.gemini/config/agents/bridge-painter.md').read_text(encoding='utf-8')
        self.assertIn('tools: [generate_image]\n', agent)
        self.assertIn('never pass image files', agent)
        # The next question's profile has no agent that makes pictures, and the other way round.
        agents = lambda: sorted(path.name for path in (b.agy_home(self.base) / '.gemini/config/agents').iterdir())
        self.assertEqual(agents(), ['bridge-painter.md'])
        b.agy_env(self.base, self.config)
        self.assertEqual(agents(), ['bridge-adviser.md'])
        rules = run['settings']['permissions']
        self.assertEqual(rules['allow'], [])
        for rule in ('write_file(*)', 'command(*)', 'mcp(*)', 'read_file(*)', 'read_url(*)'):
            self.assertIn(rule, rules['deny'])

    def test_a_picture_without_a_caption_is_still_saved(self):
        project, _ = self.agy_image_setup(response='', stderr='headless mode cannot prompt')
        item = b.mcp_call(self.base, 'claude', 'generate_image',
                          {'prompt': 'x', 'save_to': 'a.jpg', 'to': 'antigravity', 'wait_seconds': 10}, str(project))
        self.assertEqual((item['status'], Path(item['image_path'])), ('answered', project / 'a.jpg'), item)

    def test_the_peer_claude_asks_makes_the_pictures(self):
        project, _ = self.agy_image_setup()
        tool = lambda default=None: next(t for t in b.mcp_tools('claude', default) if t['name'] == 'generate_image')
        self.assertIn('Default: chatgpt.', tool()['inputSchema']['properties']['to']['description'])
        self.assertIn('Default: antigravity.', tool('antigravity')['inputSchema']['properties']['to']['description'])
        with self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'claude', 'generate_image', {'prompt': 'x', 'save_to': 'a.png', 'to': 'claude'}, str(project))
        b.atomic_json(self.base / 'bridge-config.json', {**self.config, 'claude_asks': 'antigravity'})
        item = b.mcp_call(self.base, 'claude', 'generate_image', {'prompt': 'x', 'save_to': 'a.jpg', 'wait_seconds': 10}, str(project))
        self.assertEqual((item['status'], item['recipient']), ('answered', 'antigravity'), item)
        with patch('sys.stdout', new_callable=io.StringIO) as out, patch('sys.stderr', new_callable=io.StringIO):
            b.main(['--data-dir', str(self.base), 'image', '--prompt', 'x', '--save-to', 'b.jpg', '--workspace', str(project)])
        item = json.loads(out.getvalue())
        self.assertEqual((item['status'], item['recipient']), ('answered', 'antigravity'), item)
        with patch.object(b, 'image_reply', side_effect=b.ReviewError('stop', 'stopped')) as reply, \
                patch('sys.stdout', new_callable=io.StringIO), patch('sys.stderr', new_callable=io.StringIO):
            b.main(['--data-dir', str(self.base), 'image', '--to', 'chatgpt', '--prompt', 'x', '--save-to', 'c.jpg',
                    '--workspace', str(project)])
        self.assertEqual(reply.call_args.args[0], 'chatgpt')

    def test_antigravity_picture_failures_say_why(self):
        tool_failed = lambda text: [{'step_index': 2, 'state': 'DONE', 'tool_name': 'generate_image',
                                     'tool_info': {'name': 'generate_image', 'error': text}}]
        cases = ((dict(response='I cannot draw that.', make_image=False), 'no_image', 'I cannot draw that.'),
                 (dict(steps=tool_failed({'message': 'RESOURCE_EXHAUSTED: image quota'}), make_image=False), 'usage_limit', 'usage limit'),
                 # agy 1.5.30's own words when the picture allowance ran out (13 Dec 2026).
                 (dict(steps=tool_failed('image generation quota exceeded, try again later: transport error '
                                         '(ResourceExhausted, HTTP 429): You have exhausted your capacity on this model. '
                                         'Your quota will reset after 4h34m14s.: RESOURCE_EXHAUSTED (code 429): You have '
                                         'exhausted your capacity on this model. Your quota will reset after 4h34m14s.'),
                       make_image=False), 'usage_limit', 'reached its image limit. Try again in 4h34m14s.'),
                 (dict(steps=tool_failed({'code': 'RESOURCE_EXHAUSTED'}), make_image=False), 'usage_limit', 'usage limit'),
                 (dict(steps=tool_failed('503 Service Unavailable'), make_image=False), 'provider_unavailable', 'unavailable'),
                 (dict(steps=tool_failed('Blocked by the safety filter'), make_image=False), 'no_image', 'did not make'),
                 (dict(response='', stderr='headless mode cannot prompt', make_image=False), 'no_image', 'did not make'),
                 (dict(agent='bridge-adviser'), 'unsafe_run', 'discarded'),
                 (dict(session='../../outside', make_image=False), 'no_image', 'did not make an image'))
        for number, (setup, code, text) in enumerate(cases):
            with self.subTest(code=code, case=number):
                shutil.rmtree(b.agy_home(self.base), ignore_errors=True)
                project, _ = self.agy_image_setup(**setup)
                item = b.mcp_call(self.base, 'claude', 'generate_image', {'prompt': 'x', 'save_to': f'{number}.jpg',
                                  'to': 'antigravity', 'wait_seconds': 10}, str(project))
                self.assertEqual((item['status'], item.get('error_code')), ('failed', code), item)
                self.assertIn(text, item['error'])
                self.assertEqual(list(project.iterdir()), [])

    def test_image_never_replaces_a_file_and_takes_the_real_file_type(self):
        project, _ = self.image_setup(caption='')
        (project / 'pic.png').write_bytes(b'keep me')
        item = b.mcp_call(self.base, 'claude', 'generate_image',
                          {'prompt': 'A cat', 'save_to': 'pic.jpg', 'wait_seconds': 10}, str(project))
        self.assertEqual(item['status'], 'answered', item)
        self.assertEqual(Path(item['image_path']), project / 'pic-2.png')
        self.assertEqual((project / 'pic.png').read_bytes(), b'keep me')
        self.assertTrue(item['answer'].startswith('Saved the image to'))
        self.assertEqual(sorted(path.name for path in project.iterdir()), ['pic-2.png', 'pic.png'])  # No temporary file left.

    def test_ask_peer_chooses_the_peer_with_to(self):
        for identity, default in (('claude', 'chatgpt'), ('chatgpt', 'claude'), ('antigravity', 'claude')):
            ask = b.mcp_tools(identity)[0]['inputSchema']
            others = [peer for peer in b.PEERS if peer != identity]
            self.assertEqual(ask['properties']['to']['enum'], others)
            self.assertNotIn('to', ask['required'])
            self.assertIn('Default: ' + default, ask['properties']['to']['description'])
            item = b.mcp_call(self.base, identity, 'ask_peer', {'question': 'Default from ' + identity, 'wait_seconds': 10})
            self.assertEqual(item['recipient'], default, item)
        item = b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'Hi', 'to': 'antigravity', 'wait_seconds': 10})
        self.assertEqual((item['status'], item['recipient']), ('answered', 'antigravity'), item)
        item = b.mcp_call(self.base, 'antigravity', 'ask_peer', {'question': 'Hi', 'to': 'chatgpt', 'wait_seconds': 10})
        self.assertEqual((item['status'], item['sender'], item['recipient']), ('answered', 'antigravity', 'chatgpt'), item)
        self.assertEqual([call[0] for call in self.calls][-2:], ['antigravity', 'chatgpt'])
        for bad in ('claude', 'user', 'gemini'):  # Never yourself, never someone unknown.
            with self.subTest(to=bad), self.assertRaises(b.BridgeError):
                b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'x', 'to': bad})
        self.assertIn('generate_image', [tool['name'] for tool in b.mcp_tools('claude')])
        self.assertNotIn('generate_image', [tool['name'] for tool in b.mcp_tools('antigravity')])
        with self.assertRaises(b.BridgeError):
            b.api(self.base, '/api/requests', {'sender': 'antigravity', 'recipient': 'chatgpt', 'kind': 'image',
                                               'question': 'x', 'save_to': 'a.png', 'workspace': str(self.base)})
        manual = b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'For a person', 'to': 'antigravity', 'mode': 'manual'})
        self.assertEqual(b.mcp_call(self.base, 'antigravity', 'check_inbox', {})['waiting_for_you'], 1)
        b.mcp_call(self.base, 'antigravity', 'reply_to_peer', {'request_id': manual['id'], 'answer': 'Done'})
        with patch.dict(os.environ, {'AI_BRIDGE_WORKER': '1'}), self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'antigravity', 'ask_peer', {'question': 'x', 'to': 'claude'})

    def test_agy_profile_denies_writes_commands_and_mcp(self):
        real_home = self.base / 'real-home'
        settings = b.agy_settings(self.config, real_home)
        self.assertEqual(settings['agentMode'], '')  # Unset, a headless run may approve edits.
        deny = settings['permissions']['deny']
        for rule in ('write_file(*)', 'command(*)', 'mcp(*)', 'execute_url(*)', 'download_url(*)',
                     f"read_file({real_home / '.ssh'})", f"read_file({real_home / '.gemini'})"):
            self.assertIn(rule, deny)
        # search_web needs no rule (agy 1.5.25 searched without one), so no URL read is approved in advance.
        self.assertEqual(settings['permissions']['allow'], [])
        self.assertNotIn('read_url(*)', deny)
        # No project folder: every read is refused by a rule (agy 1.5.25 then went on with the turn).
        self.assertIn('read_file(*)', deny)
        self.assertIn('read_url(*)', b.agy_settings({**self.config, 'web_search': False}, real_home)['permissions']['deny'])
        project = real_home / 'code' / 'project'
        opened = b.agy_settings(self.config, real_home, workspace=project)['permissions']
        self.assertEqual(opened['allow'], [f'read_file({project})'])
        self.assertNotIn('read_file(*)', opened['deny'])  # It would outrank the allow rule.
        for wide in (real_home, real_home.parent, Path(real_home.anchor)):  # Never a whole home folder or drive.
            with self.subTest(workspace=wide):
                closed = b.agy_settings(self.config, real_home, workspace=wide)['permissions']
                self.assertEqual((closed['allow'], 'read_file(*)' in closed['deny']), ([], True))
        quiet = b.agy_settings({**self.config, 'peer_tools': False}, real_home)['permissions']
        self.assertEqual(quiet['allow'], [])
        self.assertIn('read_file(*)', quiet['deny'])
        with patch.dict(os.environ, {'GEMINI_API_KEY': 'x', 'AGY_ADC_AUTH': 'true', 'USERPROFILE': str(real_home),
                                     'GOOGLE_APPLICATION_CREDENTIALS': 'sa.json', 'GOOGLE_GENAI_USE_VERTEXAI': 'true'}):
            env = b.agy_env(self.base, self.config)
        home = b.agy_home(self.base)
        self.assertEqual((env['USERPROFILE'], env['HOME'], env['AI_BRIDGE_WORKER']), (str(home.resolve()), str(home.resolve()), '1'))
        for key in ('GEMINI_API_KEY', 'AGY_ADC_AUTH', 'GOOGLE_APPLICATION_CREDENTIALS', 'GOOGLE_GENAI_USE_VERTEXAI'):
            self.assertNotIn(key, env)
        written = b.read_json(home / '.gemini/antigravity-cli/settings.json')
        self.assertEqual(written, b.agy_settings(self.config, real_home))
        self.assertEqual(b.read_json(home / '.gemini/config/mcp_config.json'), {'mcpServers': {}})
        agent = (home / '.gemini/config/agents/bridge-adviser.md').read_text(encoding='utf-8')
        self.assertEqual(agent, b.agy_agent(self.config))
        # agy 1.5.25's own tool names: an agent listing IDE names (view_file, grep_search...) got only read_file.
        tools = next(line for line in agent.splitlines() if line.startswith('tools:'))
        self.assertEqual(tools, 'tools: [read_file, search_web]')
        for config in ({**self.config, 'web_search': False}, {**self.config, 'peer_tools': False}):
            self.assertIn('tools: [read_file]\n', b.agy_agent(config))
        for tool in ('write_file', 'edit_file', 'run_command', 'call_mcp_tool', 'schedule', 'send_message', 'invoke_subagent'):
            self.assertNotIn(tool, agent)

    def test_agy_starts_outside_the_project_and_cannot_read_its_secrets(self):
        project = self.base.resolve() / 'project'
        secrets = [project / '.env', project / 'config' / '.env.local', project / 'keys' / 'server.PEM',
                   project / 'id_ed25519', project / 'api_token.txt', project / 'credentials', project / '.git']
        for path in (*secrets[:-2], project / 'credentials' / 'aws.json', project / '.git' / 'config',
                     project / 'notes.txt', project / 'node_modules' / 'pkg' / 'fixture.pem',
                     project / 'VENV' / 'lib' / 'server.key', project / 'environment.py'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('x', encoding='utf-8')
        # The project's own agy customizations, which agy would load if it started there.
        (project / '.agents' / 'agents').mkdir(parents=True)
        (project / '.agents' / 'hooks.json').write_text('{}', encoding='utf-8')
        # A link is closed itself and not followed: agy 1.5.25 checked its rules against a junction's real target,
        # but symbolic links were not tested. (A junction needs no admin rights, so this always runs.)
        outside = self.base.resolve() / 'outside'
        outside.mkdir()
        (outside / '.env').write_text('x', encoding='utf-8')
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(outside), str(project / 'linked'))
        else:
            os.symlink(outside, project / 'linked', target_is_directory=True)
        secrets.append(project / 'linked')
        found, partial = b.project_secrets(project)
        self.assertEqual((sorted(found), partial), (sorted(secrets), False))

        class Unreadable:  # An entry that cannot be checked counts as a link.
            def is_symlink(self):
                raise PermissionError('denied')
        self.assertTrue(b.is_link(Unreadable()))
        # Nearest first: a big folder cannot hide a shallow secret, and the search says that it stopped.
        tree = self.base.resolve() / 'tree'
        for name in [f'a/f{n}' for n in range(40)] + ['a/sub/.env', 'z/.env']:
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            (tree / name).write_text('x', encoding='utf-8')
        self.assertEqual(b.project_secrets(tree, limit=44), ([tree / 'z' / '.env'], True))
        self.assertEqual(sorted(b.project_secrets(tree)[0]), [tree / 'a' / 'sub' / '.env', tree / 'z' / '.env'])
        workdir = (self.base / 'data' / 'workers' / 'antigravity').resolve()
        captured, events = [], []

        def process(cmd, cwd, timeout, input_text=None, env=None):
            captured.append((Path(cwd).resolve(), json.loads(input_text)['message']['content']))
            return (0, agy_stream(cwd=str(cwd)), '')
        agy = (patch.object(b, 'executable_for', return_value=['agy']), patch.object(b, 'auth_status'))
        with agy[0], agy[1], patch.object(b, 'run_process', side_effect=process):
            self.assertEqual(b.cli_reply('antigravity', 'Q', '', self.base, self.config, sender='claude',
                                         workspace=str(project)), 'fine')
        cwd, prompt = captured[-1]
        self.assertEqual(cwd, workdir)  # Never the project, so its .agents folder and AGENTS.md are not loaded.
        self.assertIn(f"Claude's project folder is {project}; read its files by full path.", prompt)
        # A repository of its own, made by hand, so agy does not look for .agents in the folders above.
        self.assertTrue((workdir / '.git' / 'HEAD').read_text(encoding='utf-8').startswith('ref: refs/'))
        self.assertTrue((workdir / '.git' / 'objects').is_dir() and (workdir / '.git' / 'refs').is_dir())
        if shutil.which('git'):  # git itself takes it for a repository.
            top = subprocess.run(['git', '-C', str(workdir), 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
            self.assertEqual(Path(top.stdout.strip()).resolve(), workdir, top.stderr)
        rules = b.read_json(b.agy_home(self.base) / '.gemini/antigravity-cli/settings.json')['permissions']
        # agy asks before reading outside its folder (a headless run cannot ask): the project gets an allow rule,
        # and the deny rules, which outrank it (checked with agy 1.5.25), keep its secrets closed.
        self.assertEqual(rules['allow'], [f'read_file({project})'])
        deny = rules['deny']
        for path in secrets:
            self.assertIn(f'read_file({path})', deny)
        self.assertNotIn('read_file(*)', deny)
        self.assertFalse(any(word in rule for rule in deny for word in ('notes.txt', 'node_modules', 'VENV', 'environment.py',
                                                                        'outside')))
        # The init event says where agy started: an answer from a run inside the project, or from a run that does
        # not say where it started (agy 1.5.25 always did), is not used.
        for where in (str(project), None):
            with self.subTest(cwd=where):
                with agy[0], agy[1], patch.object(b, 'run_process', return_value=(0, agy_stream(cwd=where), '')), \
                        self.assertRaises(b.ReviewError) as caught:
                    b.cli_reply('antigravity', 'Q', '', self.base, self.config, workspace=str(project))
                self.assertEqual(caught.exception.code, 'unsafe_run')
        # A project too big to check whole is checked nearest first, and the panel says so.
        with agy[0], agy[1], patch.object(b, 'run_process', side_effect=process), patch.object(b, 'SECRET_SCAN_LIMIT', 3):
            b.cli_reply('antigravity', 'Q', '', self.base, self.config, workspace=str(project),
                        progress=lambda message, **details: events.append(message))
        self.assertTrue(any('checked its nearest 3 files and folders' in event for event in events), events)
        # A whole home folder (or drive) is never opened: no allow rule, and Antigravity is told to work without files.
        with agy[0], agy[1], patch.object(b, 'run_process', side_effect=process), \
                patch.dict(os.environ, {'USERPROFILE': str(project)}):
            b.cli_reply('antigravity', 'Q', '', self.base, self.config, sender='claude', workspace=str(project))
        self.assertIn('is a whole drive or home folder, so the bridge gives you no files to read and refuses every read',
                      captured[-1][1])
        rules = b.read_json(b.agy_home(self.base) / '.gemini/antigravity-cli/settings.json')['permissions']
        self.assertEqual((rules['allow'], 'read_file(*)' in rules['deny']), ([], True))
        # Nor searched for secrets, as nothing in it can be read.
        for path in (project / '.env', project / 'linked'):
            self.assertNotIn(f'read_file({path})', rules['deny'])
        # A folder that cannot be made its own repository is not used.
        broken = self.base / 'broken' / 'data' / 'workers' / 'antigravity'
        broken.mkdir(parents=True)
        (broken / '.git').write_text('not a folder', encoding='utf-8')
        with self.assertRaises(b.ReviewError) as caught:
            b.agy_workdir(self.base / 'broken')
        self.assertEqual(caught.exception.code, 'unsafe_run')

    def test_agy_replies_sessions_and_failures(self):
        events = []
        progress = lambda message, **details: events.append(message)
        here = b.agy_workdir(self.base)  # Where agy starts: every init event of agy 1.5.25 names its folder.
        folder = b.started_in(here)
        stream = lambda *args, **kwargs: agy_stream(*args, **{'cwd': str(here), **kwargs})
        agy = (patch.object(b, 'executable_for', return_value=['agy']), patch.object(b, 'auth_status'))
        steps = ({'step_index': 2, 'state': 'ACTIVE', 'tool_name': 'read_file'},  # One call: ACTIVE, then DONE.
                 {'step_index': 2, 'state': 'DONE', 'tool_name': 'read_file', 'tool_info': {'name': 'read_file', 'output': '2 lines'}},
                 # A file that merely mentions a refusal is a lookup, not a refusal.
                 {'step_index': 3, 'state': 'DONE', 'tool_name': 'read_file', 'tool_info': {'output': 'Permission denied (publickey)'}},
                 {'step_index': 4, 'state': 'ERROR', 'tool_name': 'read_file',
                  'tool_info': {'error': {'type': 'TOOL_ERROR', 'message': 'Permission denied for read_file(C:/x/.ssh). '
                                                                           'Matches user-configured deny rule.'}}})
        with agy[0], agy[1], patch.object(b, 'run_process', return_value=(0, stream(steps=steps), '')) as process:
            self.assertEqual(b.cli_reply('antigravity', 'Q', '', self.base, self.config, task_id='topic', progress=progress), 'fine')
        sent = json.loads(process.call_args.args[3])  # One stream-json message on stdin.
        self.assertEqual(sent['event'], 'user')
        self.assertIn('Q', sent['message']['content'])
        # Saved with the folder it started in: a conversation keeps that folder when resumed (agy 1.5.25).
        self.assertEqual(b.SessionStore(self.base).get('antigravity', 'topic', folder), AGY_SESSION)
        self.assertIsNone(b.SessionStore(self.base).get('antigravity', 'topic', b.started_in(self.base)))
        self.assertTrue(any('ran 2 read-only lookups' in event for event in events), events)
        self.assertTrue(any('refused 1 action' in event for event in events), events)
        # Steps without a usable index still count once each.
        self.assertEqual(len(b.agy_events(stream(steps=({'step_index': None, 'state': 'DONE'},) * 2))[2]), 2)
        # The sign-in check before the turn gets the turn's own deadline, and its time counts toward it.
        with agy[0], patch.object(b, 'auth_status') as auth, patch.object(b, 'run_process', return_value=(0, stream(), '')) as process:
            b.cli_reply('antigravity', 'Q', '', self.base, self.config)
        self.assertEqual(auth.call_args.args[3], self.config['timeout_seconds'])
        self.assertTrue(self.config['timeout_seconds'] - 5 <= process.call_args.args[2] <= self.config['timeout_seconds'])
        # A saved conversation that agy no longer knows, as agy 1.5.25 reports it (exit 1, no init event):
        # start fresh once, then remember the new one.
        gone = agy_stream('', status='ERROR', error=f'conversation "{AGY_SESSION}" not found', init=False)
        new = '1a2b3c4d-1111-4222-8333-944455556666'
        with agy[0], agy[1], patch.object(b, 'run_process', side_effect=[
                (1, gone, f'error: conversation "{AGY_SESSION}" not found'), (0, stream(session=new), '')]) as process:
            self.assertEqual(b.cli_reply('antigravity', 'Again', '', self.base, self.config, task_id='topic'), 'fine')
        self.assertEqual(process.call_args_list[0].args[0][-2:], ['--conversation', AGY_SESSION])
        self.assertNotIn('--conversation', process.call_args_list[1].args[0])
        self.assertEqual(b.SessionStore(self.base).get('antigravity', 'topic', folder), new)
        # A turn that started (or names another conversation) is never replayed in a fresh session.
        for output in (stream('', status='ERROR', error=f'conversation "{new}" not found'),
                       agy_stream('', status='ERROR', error=f'conversation "{AGY_SESSION}" not found', init=False)):
            with self.subTest(output=output[:60]), agy[0], agy[1], \
                    patch.object(b, 'run_process', return_value=(1, output, '')) as process:
                with self.assertRaises(b.ReviewError) as caught:
                    b.cli_reply('antigravity', 'Again', '', self.base, self.config, task_id='topic')
                self.assertEqual((caught.exception.code, process.call_count), ('provider_error', 1))
        self.assertEqual(b.SessionStore(self.base).get('antigravity', 'topic', folder), new)
        # The same when agy says so only on stderr, with nothing on stdout.
        newer = '1a2b3c4d-2222-4222-8333-944455556666'
        with agy[0], agy[1], patch.object(b, 'run_process', side_effect=[
                (1, '', f'error: conversation "{new}" not found'), (0, stream(session=newer), '')]) as process:
            self.assertEqual(b.cli_reply('antigravity', 'Again', '', self.base, self.config, task_id='topic'), 'fine')
        self.assertEqual(process.call_count, 2)
        self.assertEqual(b.SessionStore(self.base).get('antigravity', 'topic', folder), newer)
        # A conversation saved without agy's own folder (before the bridge recorded it, or started elsewhere) is not
        # resumed: it would bring back the other folder's AGENTS.md and hooks. A fresh one replaces it.
        b.SessionStore(self.base).set('antigravity', 'old', AGY_SESSION)
        b.SessionStore(self.base).set('antigravity', 'moved', AGY_SESSION, b.started_in(self.base / 'project'))
        for task in ('old', 'moved'):
            with self.subTest(task=task), agy[0], agy[1], \
                    patch.object(b, 'run_process', return_value=(0, stream(session=new), '')) as process:
                self.assertEqual(b.cli_reply('antigravity', 'Again', '', self.base, self.config, task_id=task), 'fine')
                self.assertNotIn('--conversation', process.call_args.args[0])
                self.assertEqual(b.SessionStore(self.base).get('antigravity', task, folder), new)
        # Line separators inside a JSON string do not split an event.
        answer = stream('x').replace('"response": "x"', '"response": "one\u2028two\u0085three"')
        with agy[0], agy[1], patch.object(b, 'run_process', return_value=(0, answer, '')):
            self.assertEqual(b.cli_reply('antigravity', 'Q', '', self.base, self.config), 'one\u2028two\u0085three')
        quota_text = ({'step_index': 2, 'state': 'DONE', 'tool_info': {'output': 'You have reached your usage limit'}},)
        # agy 1.5.25 when a read no rule allows is refused: no answer, and this on stderr.
        headless = ('jetski: no output produced - a tool required the "read_file" permission that headless mode cannot '
                    'prompt for, so it was auto-denied.')
        try:  # A path that would name agy's folder only when read against the bridge's own current folder.
            relative = os.path.relpath(here)
        except ValueError:  # On another drive.
            relative = 'antigravity'
        for output, code in (((0, stream(agent=None), ''), 'unsafe_run'),  # Ran without the read-only agent.
                             ((0, stream(mode='always-proceed'), ''), 'unsafe_run'),
                             ((0, stream(cwd=None), ''), 'unsafe_run'),  # Does not say where it ran.
                             ((0, stream(cwd=''), ''), 'unsafe_run'),
                             ((0, stream(cwd=relative), ''), 'unsafe_run'),
                             ((0, stream(cwd=str(self.base)), ''), 'unsafe_run'),  # Ran somewhere else.
                             ((0, stream() + stream(cwd=str(self.base)), ''), 'unsafe_run'),  # Once here, once not.
                             ((0, stream(init=False), ''), 'unsafe_run'),  # A success that cannot be verified.
                             ((1, stream('', status='ERROR', agent='default', error='boom'), ''), 'unsafe_run'),
                             ((1, stream('', status='ERROR', error='authentication required'), 'error: authentication required'), 'sign_in_required'),
                             ((1, stream('', status='ERROR', error='RESOURCE_EXHAUSTED: quota exceeded'), ''), 'usage_limit'),
                             # No result event: the error of a JSON event still explains the failure.
                             ((1, '{"event": "error", "error": {"message": "authentication required"}}\n', ''), 'sign_in_required'),
                             # ...even with a warning on stderr.
                             ((1, '{"event": "error", "error": {"message": "RESOURCE_EXHAUSTED: quota exceeded"}}\n',
                               'warning: slow network'), 'usage_limit'),
                             ((1, stream('', status='ERROR', error='failed'), 'quota exceeded'), 'usage_limit'),
                             ((0, stream('', status='CANCELED'), ''), 'provider_error'),
                             ((0, stream('', status='CANCELED', steps=quota_text), ''), 'provider_error'),
                             ((0, stream(''), headless), 'read_outside_project'),
                             ((0, stream('  '), ''), 'empty_answer'),
                             ((0, 'not json', ''), 'provider_error')):
            with self.subTest(code=code, output=output[1][-80:]), agy[0], agy[1], \
                    patch.object(b, 'run_process', return_value=output):
                with self.assertRaises(b.ReviewError) as caught:
                    b.cli_reply('antigravity', 'Q', '', self.base, self.config)
                self.assertEqual(caught.exception.code, code)
        # A turn that ended without an answer is not kept for follow-ups.
        with agy[0], agy[1], patch.object(b, 'run_process', return_value=(0, stream(''), headless)), \
                self.assertRaises(b.ReviewError):
            b.cli_reply('antigravity', 'Q', '', self.base, self.config, task_id='refused')
        self.assertIsNone(b.SessionStore(self.base).get('antigravity', 'refused', folder))

    def test_worker_outlasts_a_busy_mailbox(self):
        # Quick readers give up after 10 seconds; a worker holding a finished answer waits much longer.
        self.assertEqual(b.Mailbox(self.base, self.config, external_workers=True).lock.timeout, 10)
        seen = []
        with patch.object(b.Mailbox, 'work', lambda box, job_id: seen.append(box.lock.timeout)):
            self.assertEqual(b.main(['--data-dir', str(self.base), 'worker', 'a' * 32]), 0)
        self.assertEqual(seen, [b.WORKER_LOCK_SECONDS])
        self.assertGreaterEqual(b.WORKER_LOCK_SECONDS, 120)

    def test_busy_mailbox_never_costs_a_finished_answer(self):
        box = b.Mailbox(self.base, self.config, external_workers=True)
        job_id = 'e' * 32

        def store(seconds_ago):
            started = (b.dt.datetime.now(b.dt.timezone.utc) - b.dt.timedelta(seconds=seconds_ago)).isoformat()
            b.atomic_json(box.path(job_id), dict(id=job_id, mode='auto', status='running', sender='claude',
                                                 recipient='antigravity', created_at=started, updated_at=started))
        # A running turn may finish near its timeout and then wait up to WORKER_LOCK_SECONDS to save the answer.
        store(self.config['timeout_seconds'] + 90 + b.WORKER_LOCK_SECONDS - 30)
        self.assertEqual(box.get(job_id)['status'], 'running')
        store(self.config['timeout_seconds'] + 90 + b.WORKER_LOCK_SECONDS + 30)
        self.assertEqual(box.get(job_id)['error_code'], 'deadline')
        # A progress note that cannot get the mailbox is skipped instead of failing the turn.
        store(0)
        busy = patch.object(b.FileLock, '__enter__', side_effect=b.BridgeError('Another bridge operation is busy.', 409))
        with busy:
            box.progress(job_id, 'Antigravity ran 3 read-only lookups before answering')
        box.progress(job_id, 'Reply saved soon')
        self.assertEqual([event['message'] for event in box.get(job_id)['events']], ['Reply saved soon'])
        # A note waits briefly for a mailbox someone else keeps busy, not the worker's WORKER_LOCK_SECONDS:
        # the peer's turn lock is held meanwhile.
        box.lock.timeout = b.WORKER_LOCK_SECONDS
        holder, taken, done = b.FileLock(box.lock.path), threading.Event(), threading.Event()

        def hold():
            with holder:
                taken.set()
                done.wait(30)
        thread = threading.Thread(target=hold)
        thread.start()
        try:
            self.assertTrue(taken.wait(10))
            started = time.monotonic()
            with patch.object(b, 'PROGRESS_LOCK_SECONDS', 0.3):
                box.progress(job_id, 'Skipped while busy')
            self.assertLess(time.monotonic() - started, 5)
        finally:
            done.set()
            thread.join()
        with box.lock:  # Inside a mailbox operation of its own thread, a note uses the lock already held.
            box.progress(job_id, 'Noted inside the lock')
        self.assertEqual([event['message'] for event in box.get(job_id)['events']], ['Reply saved soon', 'Noted inside the lock'])

    def test_agy_sign_in_check_reads_usage(self):
        signed_in = json.dumps({'conversation_id': '', 'status': 'SUCCESS', 'response': 'Gemini Models\tWeekly Limit Remaining\t100%'})
        with patch.object(b, 'run_process', return_value=(0, signed_in, '')) as process:
            self.assertEqual(b.auth_status('antigravity', ['agy'], self.base), 'signed in with Google')
        self.assertEqual(process.call_args.args[0], ['agy', 'usage', '--json'])
        for output, code in (((1, json.dumps({'status': 'ERROR', 'error': 'authentication required'}), ''), 'sign_in_required'),
                             ((1, '', 'error: not signed in'), 'sign_in_required'),
                             ((1, '', 'x509: certificate signed by unknown authority'), 'auth_check_failed'),
                             ((1, '', 'process ended by signal 9'), 'auth_check_failed'),
                             ((0, 'garbage', ''), 'auth_check_failed')):
            with self.subTest(code=code), patch.object(b, 'run_process', return_value=output):
                with self.assertRaises(b.ReviewError) as caught:
                    b.auth_status('antigravity', ['agy'], self.base)
                self.assertEqual(caught.exception.code, code)
        # A check that does not answer in time says so, with the limit it had: before a turn, the turn's deadline.
        late = b.ReviewError('timeout', 'The reviewer did not finish within 30 seconds and was stopped.', 504,
                             'CLI deadline: 30 seconds.')
        for limit, said in ((None, '30 seconds'), (1800, '30 minutes')):
            with self.subTest(limit=limit), patch.object(b, 'run_process', side_effect=late) as process:
                with self.assertRaises(b.ReviewError) as caught:
                    b.auth_status('antigravity', ['agy'], self.base, limit)
                self.assertEqual(process.call_args.args[2], limit or 30)
                self.assertEqual(caught.exception.code, 'auth_check_failed')
                self.assertIn(f'sign-in check (agy usage --json) did not answer within {said}, so the question was not sent',
                              str(caught.exception))

    def test_agy_executable_is_never_a_shim_and_missing_is_optional(self):
        shim = self.base / 'agy.cmd'
        shim.write_text('@echo off', encoding='utf-8')
        with patch.dict(os.environ, {'AI_BRIDGE_AGY': str(shim)}), self.assertRaises(b.ReviewError) as caught:
            b.agy_executable(self.base, {})
        self.assertEqual(caught.exception.code, 'cli_missing')
        exe = self.base / ('agy.exe' if os.name == 'nt' else 'agy')
        exe.write_bytes(b'')
        self.assertEqual(b.agy_executable(self.base, {'antigravity_path': exe.name}), [str(exe.resolve())])
        def find(peer, base, config):
            if peer == 'antigravity':
                raise b.ReviewError('cli_missing', 'agy was not found.', 503)
            return ['fake-' + peer]
        with patch.object(b, 'executable_for', side_effect=find), patch.object(b, 'auth_status', return_value='ok'), \
                patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(b.main(['--data-dir', str(self.base), 'doctor']), 0)
        self.assertTrue(json.loads(out.getvalue())['providers']['antigravity']['optional'])
        with patch.object(b, 'connect_antigravity') as connect, patch.object(b, 'executable_for', side_effect=find), \
                patch.object(b, 'run_process', return_value=(1, '', '')), patch('sys.stdout', new_callable=io.StringIO):
            b.main(['--data-dir', str(self.base), 'connect'])
        connect.assert_not_called()  # Only `connect --client antigravity` touches Antigravity's config.

    def test_connect_antigravity_keeps_other_servers_and_never_overwrites(self):
        folder = self.base / 'gemini' / 'config'
        path = folder / 'mcp_config.json'
        with self.assertRaises(b.BridgeError):
            b.connect_antigravity(self.base, path)  # Antigravity never ran: nothing is created.
        self.assertFalse(folder.parent.exists())
        folder.parent.mkdir()
        b.connect_antigravity(self.base, path)  # Signed in, but no MCP server or agent added yet.
        self.assertEqual(list(json.loads(path.read_text(encoding='utf-8'))['mcpServers']), ['local-ai-bridge'])
        path.write_text('', encoding='utf-8')  # A fresh install leaves an empty file.
        b.connect_antigravity(self.base, path)
        entry = json.loads(path.read_text(encoding='utf-8'))['mcpServers']['local-ai-bridge']
        self.assertEqual(entry['command'], sys.executable)
        self.assertEqual(entry['args'][1:], ['--data-dir', str(self.base), 'mcp', '--identity', 'antigravity'])
        before = path.read_text(encoding='utf-8')
        with self.assertRaises(b.BridgeError):
            b.connect_antigravity(self.base, path)
        self.assertEqual(path.read_text(encoding='utf-8'), before)
        path.write_text(json.dumps({'mcpServers': {'other': {'command': 'x'}}, 'extra': 1}), encoding='utf-8')
        b.connect_antigravity(self.base, path)
        config = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual((config['extra'], config['mcpServers']['other']), (1, {'command': 'x'}))
        for broken in ('{not json', '[]', '{"mcpServers": []}', '{"mcpServers": null}'):
            with self.subTest(broken=broken):
                path.write_text(broken, encoding='utf-8')
                with self.assertRaises(b.BridgeError):
                    b.connect_antigravity(self.base, path)
                self.assertEqual(path.read_text(encoding='utf-8'), broken)
        # `connect --client antigravity` (named twice) registers once and touches no other client.
        with patch.object(b, 'connect_antigravity', return_value='Added') as connect, \
                patch.object(b, 'run_process') as process, patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(b.main(['--data-dir', str(self.base), 'connect', '--client', 'antigravity',
                                     '--client', 'antigravity']), 0)
        connect.assert_called_once()
        process.assert_not_called()
        self.assertEqual(json.loads(out.getvalue()), {'antigravity': {'registered': True, 'message': 'Added'}})

    def test_ask_without_to_goes_to_the_default_peer(self):
        for sender, default in (('claude', 'chatgpt'), ('antigravity', 'claude')):
            with patch('sys.stdout', new_callable=io.StringIO) as out, patch('sys.stderr', new_callable=io.StringIO):
                b.main(['--data-dir', str(self.base), 'ask', '--from', sender, '--manual', '--question', 'Hi', '--full'])
            self.assertEqual(json.loads(out.getvalue())['recipient'], default)
        with self.assertRaises(b.BridgeError), patch('sys.stderr', new_callable=io.StringIO):
            b.main(['--data-dir', str(self.base), 'ask', '--from', 'user', '--manual', '--question', 'Hi'])

    def test_claude_asks_sets_the_peer_claude_reaches_without_to(self):
        # Without a ChatGPT subscription, bridge-config.json makes Antigravity the peer Claude asks by default.
        self.assertEqual(self.config['claude_asks'], 'chatgpt')  # New configs list the setting.
        self.assertEqual(b.default_peer('claude', {}), 'chatgpt')  # An older config without it keeps ChatGPT.
        path = self.base / 'bridge-config.json'
        b.atomic_json(path, {**b.read_json(path), 'claude_asks': 'antigravity'})
        config = b.config_for(self.base)
        self.assertEqual([b.default_peer(peer, config) for peer in b.PEERS], ['antigravity', 'claude', 'claude'])
        item = b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'Plain', 'wait_seconds': 10})
        self.assertEqual((item['status'], item['recipient']), ('answered', 'antigravity'), item)
        item = b.mcp_call(self.base, 'claude', 'ask_peer', {'question': 'Named', 'to': 'chatgpt', 'wait_seconds': 10})
        self.assertEqual((item['status'], item['recipient']), ('answered', 'chatgpt'), item)
        item = b.mcp_call(self.base, 'chatgpt', 'ask_peer', {'question': 'From Codex', 'wait_seconds': 10})
        self.assertEqual(item['recipient'], 'claude', item)
        with patch('sys.stdout', new_callable=io.StringIO) as out, patch('sys.stderr', new_callable=io.StringIO):
            b.main(['--data-dir', str(self.base), 'ask', '--from', 'claude', '--manual', '--question', 'Hi', '--full'])
        self.assertEqual(json.loads(out.getvalue())['recipient'], 'antigravity')
        # The MCP server names that peer in its instructions and in ask_peer's schema.
        lines = [json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}),
                 json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}})]
        with patch('sys.stdin', io.StringIO('\n'.join(lines) + '\n')), patch('sys.stdout', new_callable=io.StringIO) as out:
            b.serve_mcp(self.base, 'claude')
        hello, listing = [json.loads(line)['result'] for line in out.getvalue().splitlines()]
        self.assertIn('ask_peer goes to antigravity unless you set to: chatgpt.', hello['instructions'])
        self.assertIn('Set to: chatgpt only when the user asks for ChatGPT by name.', hello['instructions'])
        ask = next(tool for tool in listing['tools'] if tool['name'] == 'ask_peer')
        self.assertIn('Default: antigravity.', ask['inputSchema']['properties']['to']['description'])
        for bad in ('gemini', 'claude', 1, ''):
            b.atomic_json(path, {**b.read_json(path), 'claude_asks': bad})
            with self.subTest(claude_asks=bad), self.assertRaises(b.BridgeError):
                b.config_for(self.base)
        # A broken setting, or a config that is not JSON, fails each call with its own message, but the server
        # still starts (through main, as Claude Code starts it) with the usual default.
        call = json.dumps({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                           'params': {'name': 'ask_peer', 'arguments': {'question': 'x', 'wait_seconds': 0}}})
        for broken, message in ((None, 'claude_asks must be'), ('{"timeout_seconds": 60,', '')):
            if broken is not None:
                path.write_text(broken, encoding='utf-8')
            with self.subTest(config=broken or 'bad claude_asks'), \
                    patch('sys.stdin', io.StringIO('\n'.join([lines[0], lines[1], call]) + '\n')), \
                    patch('sys.stdout', new_callable=io.StringIO) as out:
                self.assertEqual(b.main(['--data-dir', str(self.base), 'mcp', '--identity', 'claude']), 0)
                hello, listing, answer = [json.loads(line)['result'] for line in out.getvalue().splitlines()]
                self.assertIn('ask_peer goes to chatgpt unless', hello['instructions'])
                self.assertNotIn('only when the user asks for ChatGPT', hello['instructions'])
                self.assertTrue(listing['tools'])
                self.assertTrue(answer['isError'], answer)
                self.assertIn(message, answer['content'][0]['text'])
        b.atomic_json(path, {**self.config, 'claude_asks': None})  # null keeps ChatGPT.
        self.assertEqual(b.default_peer('claude', b.config_for(self.base)), 'chatgpt')

    def test_image_request_rules(self):
        project, runs = self.image_setup()
        (project / 'taken.png').write_bytes(b'x')
        self.assertIn('generate_image', [tool['name'] for tool in b.mcp_tools('claude')])
        self.assertNotIn('generate_image', [tool['name'] for tool in b.mcp_tools('chatgpt')])
        with self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'chatgpt', 'generate_image', {'prompt': 'x', 'save_to': 'a.png'}, str(project))
        for save_to in ('../outside.png', str(self.base / 'outside.png'), 'picture.gif', 'taken.png', 'folder/',
                        'taken.png:hidden.png', 'sub:dir/a.png'):
            with self.subTest(save_to=save_to), self.assertRaises(b.BridgeError):
                b.mcp_call(self.base, 'claude', 'generate_image', {'prompt': 'x', 'save_to': save_to}, str(project))
        with self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'claude', 'generate_image', {'prompt': 'x', 'save_to': 'a.png'}, None)
        image = dict(sender='claude', recipient='chatgpt', kind='image', question='x', save_to='a.png', workspace=str(project))
        for change in ({'mode': 'manual'}, {'context': 'extra'}, {'task_id': 'topic'}, {'sender': 'user'}, {'kind': 'video'},
                       {'recipient': 'claude'}):
            with self.subTest(change=change), self.assertRaises(b.BridgeError):
                b.api(self.base, '/api/requests', {**image, **change})
        with patch.dict(os.environ, {'AI_BRIDGE_WORKER': '1'}), self.assertRaises(b.BridgeError):
            b.mcp_call(self.base, 'claude', 'generate_image', {'prompt': 'x', 'save_to': 'a.png'}, str(project))
        self.assertEqual(runs, [])

    def test_image_failures_are_reported_and_save_nothing(self):
        project, _ = self.image_setup(caption='I cannot draw that.', make_image=False)
        item = b.mcp_call(self.base, 'claude', 'generate_image',
                          {'prompt': 'Something', 'save_to': 'none.png', 'wait_seconds': 10}, str(project))
        self.assertEqual(item['status'], 'failed')
        self.assertEqual(item['error_code'], 'no_image')
        self.assertIn('I cannot draw that.', item['error'])
        self.assertFalse((project / 'none.png').exists())

    def test_image_is_not_saved_when_the_request_stopped_meanwhile(self):
        def give_up():
            path = next((self.base / 'data/requests').glob('*.json'))
            record = b.read_json(path)
            record.update(status='failed', error='Deadline passed')
            b.atomic_json(path, record)
        project, _ = self.image_setup(during_run=give_up)
        item = b.mcp_call(self.base, 'claude', 'generate_image',
                          {'prompt': 'Late', 'save_to': 'late.png', 'wait_seconds': 10}, str(project))
        self.assertEqual(item['status'], 'failed')
        time.sleep(.2)  # Let the worker finish after the record already failed.
        self.assertFalse((project / 'late.png').exists())
        self.assertNotIn('image_path', b.api(self.base, '/api/requests/' + item['id']))

    @unittest.skipUnless(os.name == 'nt', 'Directory junctions are a Windows feature')
    def test_image_is_not_saved_when_the_workspace_was_swapped_for_a_link(self):
        import _winapi
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir()

        def swap():
            (self.base / 'project').rename(self.base / 'project-old')
            _winapi.CreateJunction(str(elsewhere), str(self.base / 'project'))
        project, _ = self.image_setup(during_run=swap)
        item = b.mcp_call(self.base, 'claude', 'generate_image',
                          {'prompt': 'Swapped', 'save_to': 'swap.png', 'wait_seconds': 10}, str(project))
        self.assertEqual(item['status'], 'failed', item)
        self.assertEqual(item['error_code'], 'save_failed')
        self.assertEqual(list(elsewhere.iterdir()), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
