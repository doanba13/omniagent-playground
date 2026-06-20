---
name: generate-video
description: Generate a video from a text prompt via the Higgsfield MCP, then deliver it to the user. Parses subject, duration, style, and model from the prompt.
---

# generate-video

Generate a video for the user with the Higgsfield MCP tools (`higgsfield__*`).

## Procedure
1. Parse the user's prompt into: subject/scene (required), duration seconds
   (default 5, max 15), style (default "cinematic"), and model (default the
   provider's recommended video model). If the subject is missing, ask one
   short clarifying question and stop.
2. Call the Higgsfield video-generation tool (`higgsfield__*`) with those
   parameters. If the tool exposes a poll/await step, follow it until the job
   completes. Report a one-line status while waiting.
3. On success you will have either a hosted URL or file bytes.
   - Always call `upload_file` to store a durable, session-scoped copy so the
     user can download it. Report the returned `file_id`.
   - Also post the hosted URL inline (if provided) for instant viewing.
4. If generation fails, report the provider error verbatim and stop. Do not
   retry more than once.
