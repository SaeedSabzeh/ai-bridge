# Making Antigravity Claude's default peer, 9 Dec 2026

## Question
The owner's ChatGPT subscription ended. How should the bridge and its Claude Code skills send every consultation to
Google Antigravity, without breaking setups that still use ChatGPT?

## What changed (branch `antigravity-default`)
- New `bridge-config.json` setting `claude_asks` (`"chatgpt"`, `"antigravity"` or null; missing or null means
  ChatGPT). `default_peer()` uses it for `ask_peer` and `ask --from claude` without `to`. The MCP server names that
  peer in its instructions and in ask_peer's schema. The owner's local config has `"antigravity"`.
- Skills (plugin 0.6.1): ask-antigravity, discuss-with-chatgpt and check-translation-with-chatgpt go to Antigravity
  with `to: "antigravity"` on every call. ask-chatgpt runs only when the user names ChatGPT or asks for a picture.
  Claude no longer makes pictures on its own, since only ChatGPT can make them. Skill names are kept for old commands.

## Method
- Tests: 74 pass. The new test fails when the setting is ignored everywhere, when only the MCP server ignores it,
  and when `main` reads the config before starting the MCP server (mutation checks).
- Live: a fresh `mcp --identity claude` said "ask_peer goes to antigravity unless you set to: chatgpt", and a real
  `ask --from claude` without `--to` went to Antigravity (request `2b90bf7e...`).
- Antigravity (gemini-4-neon-high) reviewed the diff (request `2b90bf7e...`). It waited about 12 minutes behind
  other sessions' questions, because the bridge runs one Antigravity turn at a time.

## Review findings (each checked against the code)
1. A broken `bridge-config.json` still stopped the MCP server: `main` read the config before starting it, and
   `serve_mcp` did not catch invalid JSON (`ValueError`). This was older behaviour; the new code comment claimed
   otherwise. Fixed: `mcp` starts before the config is read, and `ValueError` is caught. Each call still fails with
   the config's own message. Tested through `main`.
2. `/discuss-with-chatgpt` and `/check-translation-with-chatgpt` could be read as asking for ChatGPT by name.
   Fixed: both skills say their names are kept for compatibility and still go to Antigravity.
3. Follow-ups in ask-antigravity and later translation batches did not repeat `to: "antigravity"`. On a config
   that still says ChatGPT, they would have gone there. Fixed.
Smaller points used: the CLI help names `claude_asks`, the error message says null is allowed, and ask-chatgpt
triggers on "image", "photo", "illustration" and "icon" again.

## Limits and open points
- `doctor` still treats ChatGPT as required and Antigravity as optional. With no subscription, `doctor` exits 2.
  Not changed.
- `test_resume_and_checkpoint_recovery_across_worker_processes` failed once on the loaded machine, both with and
  without this change, and passed when rerun. It looks timing-sensitive; this is untested beyond that.
- Antigravity answers one question at a time for all sessions, so questions queue up behind each other.
