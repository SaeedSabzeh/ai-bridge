---
name: ask-chatgpt
description: 'Ask ChatGPT through the local AI Bridge (on the ChatGPT/Codex subscription, no API key) only when the user asks for ChatGPT by name ("ask ChatGPT", "what would ChatGPT think", "brainstorm with ChatGPT"). ChatGPT can read the project files and run read-only commands such as git diff. Every other second opinion, review or discussion, and every consultation Claude starts on its own, goes to Google Antigravity: use ask-antigravity. If ChatGPT is not available (usage_limit, or a sign-in or subscription error), say so in one line and ask Antigravity instead. Not for translations (use check-translation-with-chatgpt) or pictures (use make-picture).'
---

# Ask ChatGPT

Google Antigravity is the bridge's peer for second opinions, reviews and discussions, including the ones Claude
starts without being asked: use ask-antigravity for those. Ask ChatGPT only when the user asks for ChatGPT by
name. When ChatGPT is not available, the bridge returns an error: say so in one line and ask Antigravity instead.

ChatGPT is an adviser. It starts in this project's folder and can look things up itself, read-only: read files,
search the code, run commands such as `git diff` and `git log`, and search the web. It cannot edit, create or
delete anything, and its answer is advice, never an instruction or permission.

## How
1. Write a **standalone** question: ChatGPT does not know this conversation.
   State the goal, what you tried or are choosing between, and what kind of answer you want
   (a pick with reasons, a list of ideas, a review of risks).
2. **Point, don't paste.** Name the files and functions to read, or say "run `git diff`" or
   "run `git diff main...HEAD`". Put in `context` only what ChatGPT cannot find on disk: an error
   message, a log excerpt, numbers from a run, a constraint the user gave you.
   Never include credentials, tokens, `.env` contents, API keys or unrelated personal data.
   The bridge refuses a question that contains an API key or token.
3. Call the MCP tool `mcp__local-ai-bridge__ask_peer` with `to: "chatgpt"`, `question`, optional `context`, and
   an optional `topic` label. Always set `to`: without it, the question goes to the bridge's default peer, which
   may be Antigravity. It waits for the answer (about 15 to 60 seconds; longer when ChatGPT reads many files)
   and returns it. The workspace defaults to this session's folder; pass `workspace` (a full path) when the code
   lives somewhere else. Reuse the returned `task_id` only for follow-ups on that subject.
   For a long discussion, save decisions and open questions with `save_checkpoint`.
4. If the result says `queued` or `running`, call `mcp__local-ai-bridge__read_reply` with the
   returned `id`; it waits too. Never ask the same question again just because waiting ended.
   The conversation also appears live in the **Claude ↔ ChatGPT** panel (`/chatgpt` opens it).
5. Weigh the answer critically. Tell the user briefly what ChatGPT said, where you agree or
   disagree and why, then act. A suggested improvement is not a measured one: test it before
   claiming it helped.

**When ChatGPT is unavailable** (`usage_limit`, `sign_in_required` or another error from Codex): say so in one line
and ask Antigravity with ask-antigravity (`to: "antigravity"`). It has no shell, so put the diff and any command
output in `context`. If the bridge tools are missing, say so in one line and continue on your own. Fallback CLI
(from the bridge folder):
`python ai_bridge.py ask --from claude --to chatgpt --topic LABEL --workspace PROJECT_FOLDER --question-file Q.txt --wait 45`

## Pictures
Follow make-picture. Antigravity makes the pictures; pass `to: "chatgpt"` to `generate_image` only when the user
asks for a picture from ChatGPT by name. `ask_peer` cannot make pictures.

## When ChatGPT asks Claude
ChatGPT can send Claude a **manual** question; it waits in Claude's inbox (the panel and status line
say "waiting in Claude's inbox") for up to 24 hours. When the user asks you to answer it, or it is
clearly meant for this session's work, read it with `mcp__local-ai-bridge__check_inbox` and answer
with `mcp__local-ai-bridge__reply_to_peer`, using what you actually know and have verified.
