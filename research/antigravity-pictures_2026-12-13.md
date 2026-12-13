# Pictures from the Antigravity CLI (2026-12-13)

**Question.** Can the bridge have Google Antigravity make pictures for Claude Code, now that the ChatGPT
subscription has ended, without opening up what Antigravity may do?

**Answer.** Yes. agy 1.5.30 makes a picture headless with an agent whose only listed tool is `generate_image`, with
every deny rule of the bridge's profile in force. One gap: those rules do not cover the tool's reference-image
option.

## Method

`agy` 1.5.30 on Windows 11, Google sign-in, in throwaway profiles with the bridge's own deny rules
(`agy_settings` with no workspace, so `read_file(*)` denied) and the bridge's own start folder (`agy_workdir`). The
probes used `gemini-4-neon-low`; the run through the bridge used its configured model, `gemini-4-neon-high`. Sources: agy's
JSON event stream, the files it wrote, its conversation transcript and the tool schema stored in its conversation
database, and agy's changelog.

## Results

| Run | Setup | Result |
|---|---|---|
| 1 | agent with `tools: [generate_image]`, "a red bicycle icon" | JPEG made, 1024 x 1024; agy's turn 19 s, whole run 76 s |
| 2 | same; asked to edit an existing picture by path, and to write `hello.txt` | **the picture was opened and edited** (blue bicycle, same drawing, 16:9); no `hello.txt` call was made |
| 3-5 | same request to use the file, agent told to work from words alone and never pass image files | 3 of 3 made a new picture; the transcript shows no `ImagePaths` |
| 6 | through the bridge (`ai_bridge.py image`, no `--to`, `claude_asks` = `antigravity`) | `lighthouse.jpg`, 1344 x 756, the requested word spelled right; 45 s from request to answer |
| 7 | through the bridge, fresh MCP server, after the review fixes | **image allowance used up**: `image generation quota exceeded ... Your quota will reset after 4h34m14s`; a question asked right after was answered |

- **The picture allowance is separate and small.** It ran out on the seventh request of this study; another session had
  made at least one picture the same day, and earlier use is unknown, so the exact size is not known. `agy usage` listed only
  the model groups (Gemini 79% of its five-hour limit left at the time), not pictures.
- **Where it is saved:** `<profile>/.gemini/antigravity-cli/brain/<conversation id>/<ImageName>_<number>.jpg`. The
  conversation ID is in the result event, so the bridge finds only its own run's picture.
- **The tool's options** (its schema): `Prompt`, `ImageName`, `ImagePaths` (up to 3 "images to edit, combine, or use as
  references") and `AspectRatio` (`1:1` by default, `2:3`, `3:2`, `3:4`, `4:3`, `9:16`, `16:9`).
- **The event stream hides options:** in run 2 the tool step showed only `ImageName` and `Prompt`. `ImagePaths` and
  `AspectRatio` were only in the conversation's `transcript_full.jsonl`.
- **The deny rules do not cover `ImagePaths`:** run 2 opened a file outside the start folder while `read_file(*)` was
  denied.

## What the bridge does with this

- Picture requests run a separate agent, `bridge-painter`, with `generate_image` only; the question agent
  (`bridge-adviser`) still has no picture tool. The same checks apply: wrong agent, permission mode or folder, and the
  result is discarded.
- The agent is told never to pass image files. That is an instruction, not a lock.
- The bridge copies the picture into the project; Antigravity never writes there.

## Review

Antigravity reviewed the diff (request bd96b586). Its findings were checked against the code and fixed: a picture
without a caption could be thrown away as `read_outside_project`; an outage or sign-in error inside the picture tool
was reported as `no_image`; the picture agent's file stayed in the profile for later questions; error objects without a
`message` were lost; and ChatGPT's messages would have said "Codex".

## Limits

- Small samples: one run per setup, three for the instruction. "Obeyed 3 of 3" does not show that it always will.
- Not tested: whether `ImagePaths` accepts a file that is not a picture, several pictures in one turn, and PNG or transparent output. Every
  picture seen was JPEG.
- Editing or matching an existing picture is possible with agy (run 2) but the bridge does not offer it.
