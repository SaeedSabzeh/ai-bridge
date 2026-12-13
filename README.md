# Local AI Bridge

Let **Claude Code**, **ChatGPT** (through the Codex CLI) and **Google Antigravity** (through its `agy` CLI) work
together on your computer. One assistant does the work and asks another for a second opinion, a code review,
ideas, a translation check or a picture, and the answer comes back into the same session.

Each assistant answers through **its own CLI and sign-in** (your Claude and ChatGPT subscriptions, your Google
account for Antigravity), so no API keys and no API billing are involved.
The bridge is a single Python script with no third-party dependencies; messages are plain JSON files on disk.

![Animated: Claude asks ChatGPT (Codex) to review a diff, ChatGPT reads the code and finds a real bug, then Claude reports the fix and ChatGPT confirms it is good to commit.](docs/review-demo.gif)

*A code review through the bridge, shown live in the conversation viewer (sample data).*

## What it does

- **Second opinions with real context.** The assistant that answers can look things up before it replies: read
  the project's files, search the code (Claude and Codex), run read-only commands such as `git diff` (Codex) and
  search the web (Codex and Antigravity). It can never edit, create or delete anything.
- **Reviews before a commit.** Claude can send a diff to Antigravity or ChatGPT for a bug review, or hold a
  multi-round discussion on a hard design decision. Topics keep their own provider session, with checkpoints
  for recovery.
- **Pictures without an API key.** Claude's `generate_image` has Antigravity or ChatGPT draw an image on your own
  sign-in, and the bridge saves it as a new file in the project. It never replaces a file.
- **Google Antigravity as a third peer.** Claude can also ask Antigravity (Gemini models such as Gemini 4 Neon)
  through its `agy` CLI on your Google sign-in, read-only, and Antigravity can ask Claude or ChatGPT. The Claude
  Code skills ask Antigravity for second opinions, discussions, translation checks and pictures, and ChatGPT
  only when you name it.
- **A live view of the conversation.** A Claude Code side panel and a Codex panel show the exchange as it
  happens.
- **Safety by default.** The peer is read-only, questions that contain an API key or token are refused,
  a request is never silently retried, and workers cannot call the bridge recursively.

## The bridge or the OpenAI API?

You can also reach ChatGPT's models with an API key. Each has its place.

**Use the bridge when:**
- **Cost matters.** It runs on the ChatGPT subscription you already pay for, while the API bills every
  request. Long review loops or scoring images round after round add up quickly on the API.
- **The answer depends on your files.** The peer opens the code, diffs, logs and images in the project
  folder itself, so nothing has to be uploaded or pasted into a prompt.
- **The work runs in rounds.** A topic keeps its session, so in a review-fix-review or score-and-improve
  loop the peer remembers the earlier rounds and knows what changed since the last answer.

**Use the API when:**
- **You need repeatable numbers.** With a fixed model and settings, the same input gets nearly the same
  answer. Through the bridge the result can drift a little between sessions, which matters when you
  compare close scores such as 7.9 and 8.1.
- **You process a batch.** Scoring or checking hundreds of items from one script is simple with the API
  and slow through a conversational bridge.
- **The bridge is unavailable.** For example when the subscription's usage limit is reached or the Codex
  CLI cannot run.

## Requirements

- Windows (the bridge is developed and tested there; other systems may need small changes)
- Python 3.10 or newer
- [Claude Code](https://code.claude.com) signed in with a Claude subscription, and the
  [Codex CLI](https://github.com/openai/codex) signed in with a ChatGPT subscription
- Optional: the [Antigravity CLI](https://antigravity.google/docs/install/) (`agy`) signed in with Google, to
  use Google Antigravity as a third peer

Whatever the peer reads is processed by its provider, under your own account. Keep secrets out of
project folders you share with it.

## Status

A personal project, maintained when I have time. Issues and pull requests are welcome, but replies may be slow.
The tests run on Windows with Python 3.10 and 3.12 on every push.

## Plugins

The `plugin/` folder is a Claude Code plugin (`chatgpt-bridge`): a **Claude ↔ ChatGPT** side panel
that shows the conversation live, Antigravity included (`/chatgpt` opens it), plus five skills. `ask-antigravity`,
`discuss-with-chatgpt`, `check-translation-with-chatgpt` and `make-picture` send second opinions, discussions,
translation checks and pictures to Antigravity; `ask-chatgpt` asks ChatGPT only when you name it. The older
skills keep their names so existing commands still work. To have plain `ask_peer` and `generate_image`
calls (no `to`) go to Antigravity too, set `claude_asks` to `"antigravity"` (see [Settings](#settings)). Install it in Claude Code with
`/plugin marketplace add <this repository or folder>` then `/plugin install chatgpt-bridge@ai-bridge`.
The panel finds the bridge from the current folder or the registered user-scope
`local-ai-bridge` MCP entry. Set `AI_BRIDGE_HOME` to point it to a different bridge folder.

For Codex, run `.\codex-plugin\Install.ps1` from the bridge folder in PowerShell.
Open a new local Codex chat, select **Claude Bridge** from the plugin picker, and
ask **“Show the Claude–Codex conversation.”** The plugin reads the same mailbox
and offers a live panel in clients that render MCP Apps. The conversation is
also available as text. To prepare the local marketplace without installing
it, run `.\codex-plugin\Install.ps1 -BuildOnly`.

For a live view beside the chat, ask Codex to open the Claude–Codex side panel.
The panel can also be started from the bridge folder with
`python codex_conversation.py`. Open the printed local URL to follow the
conversation. The viewer closes after five minutes without a refresh.

## Setup

Run the following commands from the bridge folder.

    python ai_bridge.py doctor
    python ai_bridge.py connect

`doctor` checks that Claude Code (`claude auth login`) and Codex CLI (`codex login`) are installed and signed in,
and reports whether the optional Antigravity CLI (`agy`) is installed.
`connect` registers the bridge as an MCP entry named `local-ai-bridge` in each detected client
(existing entries are never overwritten). Refresh the client's MCP list to see `ask_peer`, `read_reply`,
`check_inbox`, `reply_to_peer`, and `save_checkpoint`, plus `generate_image` in Claude Code.
To add Google Antigravity as well, run `connect --client antigravity` (see
[Google Antigravity as a third peer](#google-antigravity-as-a-third-peer)).

If a client is not detected, set `claude_path` or `codex_path` in `bridge-config.json`.
Relative override paths are resolved from the bridge data folder. After moving
the bridge, remove any MCP entry that points to the old folder and rerun `connect`.
Install the clients if needed:

    winget install --id Anthropic.ClaudeCode -e
    npm install --prefix tools @openai/codex

## Claude asks ChatGPT

With MCP: call `ask_peer`. It waits up to 45 seconds for the answer and returns it. If the result still says
`queued` or `running`, call `read_reply` with the returned request ID; it waits too.
With the CLI:

    python ai_bridge.py ask --from claude --to chatgpt --workspace C:\path\to\project --question-file question.txt
    python ai_bridge.py get REQUEST_ID --wait 45

`ask` waits up to 45 seconds. If it is still running, use `get` with the same ID; do not submit again.
Both print a short record (status, answer, IDs). Add `--full` to see the stored question, context and events.

### What the peer can see and do

- **Files:** the peer can read files in the workspace folder (Codex and Claude start there). With MCP the
  workspace is the folder the asking session runs in; with the CLI pass `--workspace`. So a question can say
  "review `src/cache.py`" (or, to Codex, "run `git diff`") instead of pasting the code. `--context-file`
  (or `context`) is for what is not on disk: an error message, a log, results.
- **Codex** runs inside its read-only sandbox: it can run commands that read (`git diff`, `git log`, `rg`,
  `type`) and search the web, and any attempt to write is denied by the sandbox.
- **Claude** gets only its `Read`, `Grep` and `Glob` tools: no shell, no edits, no network.
  Common secret files (`.env`, keys, tokens, `~/.ssh`) are blocked for it.
- **Antigravity** can read files in the workspace by their full path and search the web, under its own
  deny-rule profile: it cannot list folders, search the code or run commands, and it has no edits and no MCP.
  Give it file paths and paste diffs (see [Google Antigravity as a third peer](#google-antigravity-as-a-third-peer)).
- **Limits you should know:** for Codex and Claude, read access is not confined to the workspace. Codex's
  read-only sandbox can read other folders on the computer, and the block lists of Claude and Antigravity cover
  common secret files, not every one. Whatever the peer reads is processed by its provider. Keep secrets out of
  project folders you share.
- To switch all of this off and have the peer answer only from the text you send, set `"peer_tools": false`
  in `bridge-config.json`. `"web_search": false` turns off only the web search of Codex and Antigravity.

Start a new subject with `--topic "Experiment review"` (or `topic` in MCP).
The label is for display. New requests without `--task` get a unique task ID,
even if another topic has the same label. Reuse the returned `--task TASK_ID`
(or `task_id` in MCP) to continue that topic explicitly. Existing named task IDs
still work. Use `save_checkpoint` in MCP or the following CLI command to save
decisions and unresolved questions for recovery.

    python ai_bridge.py checkpoint TASK_ID --summary-file decisions.txt

A confirmed lost provider session can restart using the checkpoint and up to
six recent answered exchanges from that topic. The local browser view shows
session continuity and lets you open the full context and diagnostics.

## Claude asks for a picture

`ask_peer` cannot make pictures, because the peer is told never to create anything. Use `generate_image`
instead: give it a description (`prompt`) and the file to create (`save_to`), relative to the workspace
or a full path inside it, ending in `.png`, `.jpg`, `.jpeg` or `.webp`. With the CLI:

    python ai_bridge.py image --to antigravity --workspace C:\path\to\project --save-to images\hero.jpg --prompt-file prompt.txt

- **Who makes it:** `to` (CLI: `--to`) is `antigravity` or `chatgpt`. Without it, the peer set by `claude_asks`
  makes the picture (see [Settings](#settings)), ChatGPT unless you changed it.
- **Antigravity:** the bridge runs `agy` with a separate agent, `bridge-painter`, whose only working tool makes
  pictures. The rules against writing, commands, MCP, web pages and file reads stay on. agy saves the picture in the
  bridge's own profile folder and the bridge copies it into your project. Say the shape in the description
  (`1:1`, `2:3`, `3:2`, `3:4`, `4:3`, `9:16` or `16:9`). One limit: agy's file rules do not cover its picture tool's
  reference-image option (agy 1.5.30 opened a picture named there although every read was denied), so the agent is
  told never to use it. It obeyed in three tests out of three, but that is an instruction, not a lock.
- **ChatGPT:** the bridge starts a separate one-off Codex session with the shell off and image generation on. Its
  image tool saves the picture under `%USERPROFILE%\.codex\generated_images` and the bridge copies it.
- Both use the allowance of your own sign-in, not an API key. Antigravity's picture allowance is separate from its
  allowance for questions, and small: it ran out after about seven pictures on 13 Dec 2026. The error says when it resets.
- **Never replaces a file:** an existing `save_to` is refused. If the name is taken by the time the picture is
  ready, `-2`, `-3` is added. The file type follows the real image, so `hero.png` becomes `hero.jpg` when the
  picture is a JPEG (Antigravity) and `hero.jpg` becomes `hero.png` when it is a PNG (ChatGPT). The result's `image_path` is the file that was written.
- **Only into the workspace:** `save_to` must be inside the workspace folder (by default the folder the Claude
  session runs in). Only Claude can request a picture; Codex and Antigravity can make pictures themselves.
- A picture often takes one to two minutes. If the result says `queued` or `running`, call `read_reply` (or `get`).
  If no picture is made, the request fails with `no_image` and its reason.

## ChatGPT asks Claude

    python ai_bridge.py ask --from chatgpt --to claude --question "Find weaknesses in this design"

Or use the MCP `ask_peer` tool in Codex. For manual replies add `--manual`, then the other side runs
`inbox --for claude` and `reply REQUEST_ID --as claude --answer-file answer.txt`.

## Google Antigravity as a third peer

Claude (or ChatGPT) can ask Google Antigravity, and Antigravity can ask either of them. `ask_peer` takes `to`
to choose who answers; left out, Claude asks the peer set by `claude_asks` (ChatGPT unless it says
`"antigravity"`) and the others ask Claude. With the CLI:

    python ai_bridge.py ask --from claude --to antigravity --workspace C:\path\to\project --question-file question.txt

**Antigravity answering.** The bridge runs the Antigravity CLI, `agy`, headless on your Google sign-in (no API key):

1. Install it: `irm https://antigravity.google/cli/install.ps1 | iex` (it goes to `%LOCALAPPDATA%\agy\bin`).
2. Run `agy` once and sign in with Google. `doctor` checks the sign-in with `agy usage`, which makes no model call.
3. Optionally choose the model: `agy models` lists them, e.g. `"antigravity_model": "gemini-4-neon-high"` in
   `bridge-config.json` (the effort is part of the name; `antigravity_effort` is for models without one).

`agy` has no read-only switch, cannot skip your MCP servers for one run, and a headless run may default to a mode
that approves edits. So the bridge runs it with a profile of its own, `data\workers\antigravity-home` (it sets
`USERPROFILE` and `HOME` for that run; your Google sign-in lives in the system keyring and works there too).
Two layers in that profile each stopped a file write on their own when tested against agy 1.5.25 in a mode that
approves edits, where the same prompt without them did write the file:

- **The agent `bridge-adviser`**, whose tool list holds only `read_file`, plus `search_web` when `web_search` is
  on. Other tools (writing files, the shell, MCP, the browser, scheduling, messages, subagents) do not exist in
  the run. agy adds `manage_task`, which can only look after background tasks this agent cannot start.
- **Deny rules** in its `settings.json` for `write_file`, `command`, `mcp`, `execute_url`, `download_url`, reads
  of common credential files in your real home folder, and reads of secret-looking files in the project
  (`.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa*`, `id_ed25519*`, `credentials*`, `*token*.txt`, as for Claude)
  and of its `.git` folders (a remote URL can hold a token). agy's rules name paths (patterns such as `*.env` were
  not tested), so the bridge looks for these before every turn, nearest folders first, skipping `node_modules`,
  virtual environments and caches, and stopping after 50,000 files and folders (the panel says when a project was
  too big to check whole). Deny rules hold in every mode, and agy checks them against the real path: a read
  through a junction met its target's rule. Symbolic links were not tested (making one needs admin rights or
  Developer Mode), so every link in the project is closed too.

**It never starts in your project.** agy loads the `.agents` folder (custom agents, hooks that run commands) and
`AGENTS.md` of the folder it starts in, or of the repository root when that folder is inside a git repository.
Tested with agy 1.5.25: started in a project with its own `.agents\agents\bridge-adviser.md`, agy used that agent
instead of the bridge's, and the project's `.agents\hooks.json` ran its commands. So the bridge starts agy in
`data\workers\antigravity`, which it makes a git repository of its own (only the three parts git checks, so no
git program is needed), and agy then does not look in the folders above it. A conversation also keeps the folder
it started in: resumed from another folder, it still loaded the first folder's `AGENTS.md` and ran its hooks. So
the bridge records where each conversation started and resumes only those it started in its own folder. Every
answer is checked: one from a run without the read-only agent, in another permission mode or in another folder
(or one that does not say where it ran) is discarded.

**What it may read.** One allow rule opens the project folder and everything in it (not a sibling folder such as
`project-old`), unless the folder is a whole drive or your home folder. agy asks before reading anything else and
a headless run cannot ask, so the read is refused, and agy then ends the turn without an answer: the request
fails with `read_outside_project`. Files under the temp folder were readable in tests even without a rule. With
no project folder (none passed, or a whole drive or home folder), a rule refuses every read, temp files included,
and Antigravity works from the question: in tests the turn went on after the refusal.

What this means for questions: Antigravity reads files by their full path and searches the web, but it cannot
list folders, search the code or run `git diff`. Name files inside the project and paste diffs or command output
in the context. Its MCP config is empty, and your own `agy` settings and MCP servers are never read or changed.
Conversations it keeps for follow-ups are stored in the bridge's profile folder.

**Antigravity asking.** Register the bridge in Antigravity once (Antigravity must be installed and run once, so
`%USERPROFILE%\.gemini` exists):

    python ai_bridge.py connect --client antigravity

This adds a `local-ai-bridge` entry to `%USERPROFILE%\.gemini\config\mcp_config.json`, keeps every other entry,
and never overwrites an existing `local-ai-bridge`. Then reload the MCP servers in Antigravity (agent panel menu →
MCP Servers → Manage MCP Servers) or restart it. Antigravity may start the bridge outside your project, so tell
its agent to pass `workspace` (the full path of the project folder); otherwise the peer has no files to read.
Only Claude can ask for a picture (`generate_image`).

## Coach each other

Tell either assistant, **“Use peer coaching on this task. Ask the other assistant to challenge your plan, then test its feedback.”**

1. **Lead:** Share the goal, constraints, proposed approach and checks already run. Ask for the biggest thing you may have missed. Use one bridge topic ID for the exchange.
2. **Coach:** Pick one concrete concern. Explain why it matters and what principle the lead can reuse. Suggest a small check and predict what it will show if the concern is real. If you find no material issue, say what you reviewed.
3. **Lead:** Run the check and report the evidence. Say whether you confirmed the concern and what you changed, ruled it out, or need more evidence. Use the same topic ID if a follow-up could resolve uncertainty, then bring any remaining open decision to the user.

Either Claude or Codex can lead. The lead owns edits and verification, and the coach replies through the bridge. Both panels show the exchange.

## Settings

`bridge-config.json` in the bridge folder (created on first run, not committed):

| Setting | Default | Meaning |
| --- | --- | --- |
| `timeout_seconds` | 3600 | Longest one answer may take, in seconds (10 to 14400), counting the sign-in check before it. A reviewer that is still working is left to finish until then. |
| `claude_asks` | `"chatgpt"` | Who answers Claude's `ask_peer`, and makes its `generate_image` pictures, when it leaves out `to`: `"chatgpt"` or `"antigravity"` (for example without a ChatGPT subscription). Restart Claude Code after changing it, so its instructions name the new peer. |
| `peer_tools` | true | Let the peer read files and look things up, read-only. |
| `web_search` | true | Let Codex and Antigravity search the web. |
| `codex_model` | `"gpt-6.2-astra"` | Model Codex answers with. `null` uses the Codex CLI's default. |
| `codex_effort` | `"high"` | Codex reasoning effort. `null` uses the default. |
| `claude_model` | null | Model Claude answers with. `null` uses the Claude CLI's default. |
| `claude_effort` | null | Claude reasoning effort, e.g. `"high"`. `null` uses the default. |
| `codex_windows_sandbox` | null | `"elevated"` or `"unelevated"`. `null` follows your own Codex setting. |
| `antigravity_model` | null | Model Antigravity answers with (`agy models` lists them). `null` uses agy's default. |
| `antigravity_effort` | null | Antigravity reasoning effort: `low`, `medium`, `high`, `xhigh` or `max`, as the model allows. |
| `claude_path`, `codex_path`, `antigravity_path` | null | Where a CLI is, if it is not found automatically. |

Installations made before the one-hour default keep the `timeout_seconds` they saved (often 300). Raise it in `bridge-config.json` to give long answers time to finish.

The bridge does not load your personal Codex or Claude settings for these answers, so a model you chose
there is not used unless you also set it here.

## History

Every request is one file under `data/requests/REQUEST_ID.json`. Use the commands to change them.
A manual question nobody answers within 24 hours is closed as expired.

## Troubleshooting

- `doctor` shows which provider is not ready and why.
- Calls count against each provider's subscription limits and can fail when a limit is reached.
- A worker that stops after claiming a request is marked failed when checked. The bridge does not replay a request with an uncertain outcome. Use `cancel REQUEST_ID` for a queued one.
- At most eight pending automatic requests and eight waiting manual questions, one active CLI call per provider,
  one hour maximum runtime per answer by default (`timeout_seconds`).
- Worker output is logged to `data/workers.log`.
- With many sessions open, every panel reads the mailbox when a request changes. A worker waits up to five
  minutes for its turn to save, so a finished answer is not lost; a quick command gives up after 10 seconds with
  "Another bridge operation is busy" and can simply be run again.
- The providers still process submitted text on their servers; keep credentials out of questions.
  The bridge refuses a question or context that contains a recognisable API key, token or private key.
- If Codex answers "blocked by policy" when it tries to read a file on Windows, set `codex_windows_sandbox`
  to `"unelevated"` in `bridge-config.json`.
- Antigravity errors: `sign_in_required` means run `agy` once and sign in with Google; `usage_limit` means its
  quota is used up (`agy usage` shows it); `unsafe_run` means agy did not run with the bridge's read-only agent,
  permission mode or folder, so the answer was discarded (update the bridge, or check what changed in `agy`);
  `read_outside_project` means it tried to read a file outside the project folder, which agy refuses and then
  ends the turn without an answer (name files inside the project, or paste what it needs in the context).
  When Antigravity says a read was denied, the file looks like a secret, is in a `.git` folder or behind a link,
  or no project folder was open.
- A damaged file in `data/requests` is skipped; the other requests keep working.

## Tests

    python -m pytest -q tests
    claude plugin test plugin

GitHub Actions runs the Python tests on every push and pull request (`.github/workflows/tests.yml`).

## License

MIT. See [LICENSE](LICENSE).
