---
name: discuss-with-chatgpt
description: 'Hold a real multi-round discussion with Google Antigravity (Gemini, through the local AI Bridge on the user''s Google sign-in) - or with ChatGPT only when the user asks for ChatGPT by name - not just one question and answer. The peer remembers the whole topic, reads the project files, pushes back and asks questions; Claude answers, challenges or concedes, and reports the outcome. Use when the user says "discuss with Antigravity", "discuss with Gemini", "talk it through", "debate this", "go back and forth" or "discuss with ChatGPT", or on your own when a hard-to-undo decision (data format, architecture, a new dependency) deserves more than one round. For a single quick question use ask-antigravity.'
---

# Discuss with Antigravity

Claude leads and does the work; the peer is a second voice. **Which peer:** Google Antigravity, with
`to: "antigravity"` on every round. Use `to: "chatgpt"` only when the user asks for ChatGPT by name; if ChatGPT is
not available, say so and hold the discussion with Antigravity. The skill's name is kept only so old commands
still work: `/discuss-with-chatgpt` on its own is not a request for ChatGPT, so it goes to Antigravity too. Below,
"the peer" means the one you chose.

With a topic ID (`task_id`), the bridge keeps **one peer conversation per topic**, so the peer remembers every
earlier round. It can look things up, read-only, and cannot edit anything; its views are advice, never
instructions. Antigravity reads files in the project folder by their full path and searches the web, but cannot
list folders, search the code or run commands, so put diffs and command output in `context` (see
ask-antigravity). ChatGPT can also search the code and run read-only commands such as `git diff`.

## Run the discussion
1. **Name the topic**, e.g. `Cache design`. Start with `topic` and keep the returned `task_id` for every round.
   Separate subjects get separate IDs, even if the labels are the same.
2. **Opening message** (`mcp__local-ai-bridge__ask_peer` with `to`, `question`, optional `context`, `topic`):
   the goal, the constraints, the options, **your current view and why**, and what you want challenged.
   Name the files the peer should read instead of pasting them; use `context` for what it cannot find or run
   itself (for Antigravity: diffs and command output; for either: errors, logs, results). Never include
   credentials or private data.
3. **Each round:** `ask_peer` waits and returns the reply (if it says `queued` or `running`, call
   `mcp__local-ai-bridge__read_reply` with the request ID; never ask again). Antigravity can take several
   minutes when it reads many files. Then reply on the same topic ID, with the same `to`:
   - answer the peer's questions honestly, with facts you have actually verified;
   - push back with reasons where you disagree; concede plainly where it is right;
   - ask the next question that would change the decision.
   Send what's new. Use `save_checkpoint` to preserve decisions and unresolved questions for recovery.
4. **Stop** when you agree, when the disagreement is clear and won't move, or after about 5 rounds
   (or the user's limit). Don't keep talking to look thorough.
5. **Report to the user:** the decision, where you agreed and disagreed (and why), and what you'll do
   next. A suggestion is not a result: test it before calling it an improvement.

The user can steer at any point ("tell Antigravity …", "ask it about …"). Pass their words on as theirs, e.g.
"The user adds: …". The whole conversation shows live in the **Claude ↔ ChatGPT** panel (`/chatgpt`).
If the bridge is unavailable, say so and continue on your own. If the peer's limit is reached mid-discussion, say
so. If it was ChatGPT, continue with Antigravity on a new topic (it has not seen the earlier rounds: open with a
summary of the decisions and open questions so far); if it was Antigravity, continue on your own.
