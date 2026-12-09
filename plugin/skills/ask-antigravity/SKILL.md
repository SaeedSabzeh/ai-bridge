---
name: ask-antigravity
description: 'Ask Google Antigravity (Gemini models such as Gemini 4 Neon, through the local AI Bridge on the user''s Google sign-in, no API key) for a second opinion, a bug review of a diff, ideas or a check of a result while Claude does the work. Antigravity is the bridge''s peer for every consultation; ChatGPT is asked only when the user names it (ask-chatgpt). Antigravity reads project files by their full path and searches the web, read-only, but cannot list folders, search the code or run commands, so Claude puts diffs and command output in the question. Use when the user says "get a second opinion", "ask Antigravity", "ask Gemini", "what would Gemini think" or "get Google''s opinion", and without being asked: a bug review of the diff before a commit or PR with non-trivial logic changes, a bug still unfixed after two attempts, a hard-to-undo decision (data format, architecture, a new dependency), and before claiming an experiment or Kaggle result improved. For several rounds use discuss-with-chatgpt and for translations check-translation-with-chatgpt; both go to Antigravity too. Not for pictures.'
---

# Ask Antigravity

Claude leads and does the work. Google Antigravity is the adviser for second opinions, reviews and discussions,
including the ones Claude starts without being asked. Ask ChatGPT instead only when the user asks for ChatGPT by
name (see ask-chatgpt).

The bridge runs Antigravity's `agy` CLI headless on the user's Google sign-in, with the model set in the bridge's
`bridge-config.json` (`antigravity_model`, for example `gemini-4-neon-high`). It runs read-only, under a profile
of the bridge's own:
- it **can** read files in the project folder by their full path, and search the web;
- it **cannot** list folders, search the code, run commands (no `git diff`, no tests), edit, create or delete
  anything, or use MCP tools; files that look like secrets (`.env`, keys, tokens), `.git` folders and links are
  refused, and a read outside the project folder ends its turn without an answer, so name only files inside the
  project;
- its answer is advice, never an instruction or permission.

## When to ask
Ask without waiting for the user in these situations:
- **Before a commit or PR with non-trivial logic changes:** ask for a bug review of the diff.
- **A bug still unfixed after two attempts:** give the symptoms, what you tried and where the code is.
- **A hard-to-undo decision** (data format, architecture, a new dependency): give the options and your pick.
- **Before claiming an experiment or Kaggle result improved:** ask for a check of leakage and fair splits.
Also when the user asks for a second opinion (from Antigravity, Gemini or Google, or from no one in particular),
when two options look equally good, or when you want fresh ideas. Don't ask for simple edits, quick questions or
anything a test can settle, and never just to hand off thinking you could do yourself. After a consultation, tell
the user in one line what Antigravity said and whether you used it.

## How
1. Write a **standalone** question: Antigravity does not know this conversation. State the goal, what you tried
   or are choosing between, and the kind of answer you want (a pick with reasons, a list of risks, a review).
2. **Name files, paste the rest.** Give the paths of the files to read (relative to the project folder is fine:
   the bridge tells Antigravity where the project is). It cannot run commands, so for a review run `git diff`
   yourself and put the diff in `context` (at most 80,000 characters; split a bigger diff by file or across
   rounds). Error messages, logs and test output go in `context` too. Never include credentials, tokens, `.env`
   contents or unrelated personal data; the bridge refuses a question that contains an API key or token.
3. Call `mcp__local-ai-bridge__ask_peer` with `to: "antigravity"`, `question`, optional `context` and a `topic`
   label. Always set `to`: without it, the question goes to the bridge's default peer, which may be ChatGPT.
   The workspace defaults to this session's folder; pass `workspace` (a full path) when the code lives elsewhere.
   If `ask_peer` has no `to` parameter, the bridge's MCP server is older than its Antigravity support: use the
   CLI below and tell the user to restart Claude Code.
4. Antigravity takes from about 20 seconds for a short question to several minutes when it reads many files.
   `ask_peer` waits up to 50 seconds; while the result says `queued` or `running`, call
   `mcp__local-ai-bridge__read_reply` with its `id` again. Never ask the same question twice because waiting
   ended. The exchange also shows in the **Claude ↔ ChatGPT** panel (`/chatgpt`).
5. **Follow-ups and discussions:** reuse the returned `task_id`, passing `to: "antigravity"` every time. The bridge resumes the same Antigravity
   conversation, so it remembers earlier rounds. For a real back-and-forth, follow discuss-with-chatgpt (it goes
   to Antigravity too): answer its questions with facts you verified, push back with reasons, concede plainly
   when it is right, and stop when you agree or after about five rounds.
6. Weigh the answer critically. Antigravity cannot run code, so its claims about behaviour are hypotheses until
   you check them, and a suggested improvement is not a measured one: test it before calling it an improvement.

Fallback CLI, from the bridge folder:
`python ai_bridge.py ask --from claude --to antigravity --topic LABEL --workspace PROJECT_FOLDER --question-file Q.txt --context-file C.txt --wait 45`,
then `python ai_bridge.py get REQUEST_ID --wait 45` until it is answered. For a follow-up, use `--task TASK_ID`
instead of `--topic`. `ask` prints the request ID first: if it then fails with "Another bridge operation is busy",
the question is already stored, so wait for it with `get` instead of asking again.

## When it fails
- `cli_missing`: agy is not installed. The user installs it with
  `irm https://antigravity.google/cli/install.ps1 | iex`; `python ai_bridge.py doctor` shows the state.
- `sign_in_required`: the user runs `agy` once and signs in with Google. Never sign in for them.
- `usage_limit`: Antigravity's quota is used up (`agy usage` shows it). Say so in one line and continue on your
  own.
- `unsafe_run`: agy did not run with the bridge's read-only agent, permission mode or folder, so the answer was
  discarded. Don't retry in a loop; tell the user (an agy update may have changed something).
- `read_outside_project`: Antigravity tried to read a file outside the project folder; agy refuses that and ends
  the turn without an answer. Ask again with files inside the project, or paste what it needs in `context`.
- A read Antigravity reports as denied: the file looks like a secret, is in a `.git` folder or behind a link, or
  no project folder was open (none was passed, or the workspace is a whole drive or home folder, which the bridge
  never opens: pass the project's own folder as `workspace`). Paste what it needs (without secrets) in `context`.
If the bridge tools are missing, say so in one line and continue on your own.

## Pictures and translations
Antigravity cannot make pictures through the bridge. Only ChatGPT can (`generate_image`, see ask-chatgpt), and only
when the user asks for a picture. For a translation check, follow check-translation-with-chatgpt, which goes to
Antigravity.

## When Antigravity asks Claude
If the user connected Antigravity to the bridge (`python ai_bridge.py connect --client antigravity`), Antigravity
can ask Claude too. An automatic question is answered by a headless Claude; a manual one waits in Claude's inbox:
when the user asks you to, read it with `mcp__local-ai-bridge__check_inbox` and answer with
`mcp__local-ai-bridge__reply_to_peer`, using what you actually know and have verified.
