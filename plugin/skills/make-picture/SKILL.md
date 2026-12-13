---
name: make-picture
description: 'Make a picture, image, photo, illustration, icon, logo, banner, background or mockup and save it as a file in the project, with Google Antigravity (Gemini image generation) through the local AI Bridge on the user''s Google sign-in - no API key. Use whenever the user asks to make, generate, draw or create an image or picture, says "use Antigravity for the picture", or when the task they gave you needs one. ChatGPT makes it only when the user asks for ChatGPT by name. Not for charts of data, for editing an existing image file, or for simple shapes you can draw better as SVG or CSS.'
---

# Make a picture

Antigravity makes the picture and the bridge saves it as a new file in the project. It runs on the user's Google
sign-in, with a picture allowance that is small (on 13 Dec 2026 it ran out after about seven pictures) and shared by
every session: write the description carefully, make only the pictures the task needs, and for a long list tell the
user it may take several rounds. Don't switch to the user's OpenAI API key, which costs money, unless they ask.

1. Write `prompt` as a full description: subject, style (photo, illustration, flat icon...), mood, composition and
   framing, colours, light, and the exact text if any should appear. Antigravity sees only this description, not
   the conversation or the project, and it is told not to open files: describe an existing picture in words if the
   new one should match it.
   **Say the shape:** `1:1` (the default), `2:3`, `3:2`, `3:4`, `4:3`, `9:16` or `16:9`.
2. Call `mcp__local-ai-bridge__generate_image` with `to: "antigravity"`, `prompt` and `save_to`: a new file in the
   project, relative to the workspace (`images/hero.jpg`) or a full path inside it. An existing file is refused;
   pick a new name. Pass `workspace` (a full path) when the project is elsewhere. Use `to: "chatgpt"` only when the
   user asks for ChatGPT by name.
   **If the tool has no `to` parameter**, this session's bridge server is older than Antigravity's pictures and
   would ask ChatGPT: use the CLI below instead, and tell the user that restarting Claude Code fixes it.
3. One call makes one picture, usually within a minute or two. While the result says `queued` or `running`, call
   `mcp__local-ai-bridge__read_reply` with its `id`; never ask again because waiting ended. For several pictures,
   make one call per picture. Antigravity does one thing at a time, so they and any questions wait in line.
4. Use the result's `image_path`, not the name you asked for: Antigravity makes JPEG, so `hero.png` is saved as
   `hero.jpg`, and a name taken meanwhile gets `-2`.
5. **Open the file with Read** and check it against the request, above all any text in it, before you say it is done.
   If it misses, make the description clearer and try once or twice more under a new name. Give the user the path.

JPEG has no transparency. For an exact pixel size, a PNG or a smaller file, convert the result with a local tool;
for a transparent background, ask for a plain solid background and cut it out, or draw the picture as SVG.

Fallback CLI, from the bridge folder:
`python ai_bridge.py image --to antigravity --workspace PROJECT_FOLDER --save-to images\hero.jpg --prompt-file P.txt --wait 45`,
then `python ai_bridge.py get REQUEST_ID --wait 45` until it is answered.

## When it fails
- `no_image`: the error gives the reason. Adjust the description and try once more, or tell the user.
- `rate_limit`, `provider_unavailable`: wait a little and try once more, then tell the user.
- `usage_limit` with "image limit": the picture allowance is used up. It is separate from the one for questions, so
  Antigravity still answers those, and `agy usage` does not show it. Don't retry before the time the error gives;
  tell the user when that is.
- `sign_in_required`, `cli_missing`, `unsafe_run`: see **When it fails** in ask-antigravity. Tell the
  user, and offer to draw it yourself (SVG, CSS or canvas) when that suits the picture.
- `save_failed`: the picture was made; the error details say where it still is.
