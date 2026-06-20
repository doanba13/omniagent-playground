# Omnigent Gated Multi-User Chat — Design

**Date:** 2026-06-20
**Status:** Approved design, pre-implementation
**Base platform:** [Omnigent](https://github.com/omnigent-ai/omnigent) (extend-only, no fork)

## 1. Goal

A self-hosted, browser-based chat UI where users sign in and are gated by role:

- **video-user** → may only run specific commands (e.g. `/generate-video`); free-text prompts are denied.
- **analyst** (example second role) → a wider command set (e.g. `/generate-video`, `/report`); still no free-text.
- **admin** → free-text plus all commands; oversight of all sessions.

`/generate-video` dispatches a Claude agent (running on the host's Claude Max login) whose skill drives the **Higgsfield MCP** to generate a video; the result is delivered back to the user's browser, access-controlled per user/session.

Built entirely on top of stock Omnigent using its sanctioned extension points (policy modules, agent bundle, MCP config). No source modification, so upstream updates remain a clean `pip`/image upgrade.

## 2. Locked decisions

| # | Decision | Choice |
|---|----------|--------|
| 1 | Permission model | **Role-based** (roles → {freetext, commands}; users → role), driven by a config file. |
| 2 | Build strategy | **Extend-only, no fork.** Policy modules + agent bundle + MCP yaml only. |
| 3 | Higgsfield integration | Official **MCP** (`https://mcp.higgsfield.ai/mcp`, http + bearer), stdio community server as fallback. |
| 4 | Hosting | **One always-on box** the user owns; server + host + `claude` (Max) + Higgsfield all-in-one. SQLite. Tailscale **Serve** (TLS, tailnet-only, no public exposure). Built-in accounts auth. |
| 5 | Harness / orchestrator | **`claude-native`**, single agent, no orchestrator agent. Uses the host's Claude Max login (no API spend). |
| 6 | Model backing | **Shared Max + hard concurrency cap.** One Max login for all users; a custom concurrency gate limits in-flight turns (default 1) and queues the rest. *Risk accepted (see §8).* |
| 7 | Long-term memory | **Deferred to Phase 2.** Not built in v1. |

## 3. Architecture

```
[always-on box owned by user]
 ├─ omnigent server (:6767)   web UI, built-in accounts, sessions, artifact store (SQLite + local files)
 ├─ omnigent host             runs agents; claude-native harness = host's Claude Max login
 │   └─ agent "assistant"  (one bundle)
 │        ├─ AGENTS.md / instructions
 │        ├─ skills/generate-video/SKILL.md     the /generate-video command
 │        ├─ skills/<future>/SKILL.md           future commands (e.g. /report)
 │        └─ tools/mcp/higgsfield.yaml          Higgsfield MCP
 ├─ policy_modules/roles.py        custom REQUEST + TOOL_CALL gate (role-based)
 ├─ policy_modules/concurrency.py  custom REQUEST + RESPONSE gate (in-flight turn cap + queue)
 └─ config/roles.yaml              email → role → {freetext, commands}
        │ Tailscale Serve (TLS, tailnet-only)
   users' browsers (laptop / phone on tailnet)
```

**Agent model:** ONE shared agent, many skills. Each "command" is a skill on that agent. This matches Omnigent's model — a web slash-command triggers a skill on the selected agent (verified: slash-command is converted to `/<skill> <args>` text at the REQUEST policy gate, `sessions.py:7150`). Adding a command later = drop in a new `skills/<name>/` dir. No multi-agent sprawl.

## 4. Components

### 4.1 Role gating — `policy_modules/roles.py`

Registered via `policy_modules` in the server config. Reads `config/roles.yaml`. Two phases:

- **REQUEST gate** (fires per user prompt; receives `actor.run_as` email + prompt text):
  1. Resolve role from email (`default_role`, least-privilege, for unknown emails).
  2. If text starts with `/` → extract command token → `DENY` unless in `role.commands` (or `*`).
  3. Else (free-text) → `DENY` unless `role.freetext`. Deny message: *"Free-text not permitted for your role. Use a command."*
- **TOOL_CALL gate** (defense-in-depth; receives tool name): non-admin roles may only call `higgsfield__*`, `upload_file`, `load_skill`. Stops a crafted prompt from wandering into shell or other tools.
- Admin role (`freetext: true, commands: ["*"]`) passes both gates.

`config/roles.yaml` (admin-editable):

```yaml
roles:
  admin:      {freetext: true,  commands: ["*"]}
  video-user: {freetext: false, commands: ["/generate-video"]}
  analyst:    {freetext: false, commands: ["/generate-video", "/report"]}
users:
  ba@x.com:    admin
  alice@x.com: video-user
  bob@x.com:   analyst
default_role: video-user
```

Identity is resolved per request from each request's own auth (`_build_actor(user_id)`, fresh dict — `sessions.py:9143/16153/14321`), so interleaved admin + non-admin requests evaluate under their own roles. **Concurrent gating is correct** (verified).

**Known UX wart (extend-only cost):** the client builds the slash menu from all of the agent's skills with no role filter. A video-user may *see* `/report` in the menu but receives a clean policy `DENY` if they run it. Acceptable for v1. Per-role agent bundles or a menu-filter frontend change are later options (the latter would require a fork).

### 4.2 Concurrency cap — `policy_modules/concurrency.py`

The Max bottleneck and the concurrent-session detection risk both come from simultaneous in-flight turns. This gate caps them. In-process, single-instance (consistent with the one-box/SQLite deployment):

```python
_sem = asyncio.Semaphore(MAX_CONCURRENT)   # default 1, configurable
# REQUEST phase:  await wait_for(_sem.acquire(), timeout=QUEUE_WAIT)
#                 -> slot acquired: ALLOW (turn runs); record holder by session_id
#                 -> timed out:     DENY "busy, a generation is running — retry shortly"
# RESPONSE / error phase: release the slot held by this session_id
# watchdog: a max-hold timeout auto-releases a stuck slot (turn dies without RESPONSE)
```

- Limits **concurrent in-flight turns** (what drains Max + trips detection), not idle open tabs.
- `asyncio.Semaphore.acquire()` parks only the waiting request coroutine; the server stays responsive and other requests queue.
- Acquire (REQUEST) and release (RESPONSE/error) are paired by `session_id`; the watchdog prevents deadlock if a turn crashes without emitting RESPONSE.

Rationale: Omnigent's host launch path has **no max-sessions cap, queue, or semaphore** (`host/connect.py:686`), so without this gate N users = N unbounded `claude` processes (resource exhaustion) and N concurrent Max sessions (detection risk).

### 4.3 Agent bundle — `agents/assistant/`

- `claude-native` harness → host's real `claude` CLI → Claude Max login, native `.claude/skills` honored (verified: `bundle_skills.py:62`, `claude_native_bridge.py:1289`).
- `skills/generate-video/SKILL.md` instructs the model to: parse intent (subject, duration, style, model) → call `higgsfield__generate_video` → await/poll result → deliver (§4.5).
- Bundle skills are exposed to the model via `--plugin-dir`; default `skills_filter: "all"` keeps native host/project skill discovery on.

### 4.4 Higgsfield MCP — `tools/mcp/higgsfield.yaml`

First-class in Omnigent: parsed into a typed `MCPServerConfig`, connected by Omnigent's own MCP client, tools namespaced `higgsfield__*`, governed by the TOOL_CALL policy. HTTP first:

```yaml
name: higgsfield
description: Higgsfield video-generation tools.
transport: http
url: https://mcp.higgsfield.ai/mcp
headers:
  Authorization: "Bearer ${HIGGSFIELD_TOKEN}"
```

The official server is an OAuth connector. If its OAuth cannot be reduced to a static captured bearer token usable in `headers`, fall back to a community **stdio** MCP server with credentials (Omnigent supports `transport: stdio` despite stale `AGENTSPEC.md` prose — verified in code + `test_mcp_stdio_e2e.py`):

```yaml
name: higgsfield
transport: stdio
command: npx
args: ["-y", "@higgsfield/mcp-server"]
env:
  HIGGSFIELD_API_KEY: ${HIGGSFIELD_API_KEY}
```

`${VAR}` is expanded at registration against the operator's environment, so `HIGGSFIELD_TOKEN`/`HIGGSFIELD_API_KEY` must be set on the box that registers/runs the agent.

### 4.5 File / video delivery

The `/generate-video` skill ends by delivering the result. Higgsfield returns a hosted URL (and/or bytes). Use both paths:

1. **`upload_file` builtin** → artifact stored **session-scoped** (`file_store.create(session_id=...)` + `artifact_store.put`), served at `GET /sessions/{id}/resources/files/{fid}/content`. Access-controlled by `_validate_session` → permission store (403 insufficient / 404 no access) and `session_id`-scoped lookups. **Account B cannot fetch account A's video.** Durable copy. *Caveat:* served as a forced download for video (`Content-Disposition: attachment` + `nosniff`).
2. **Post the Higgsfield hosted URL** inline for instant viewing.

Inline `<video>` *player* without a fork: attempt to emit the result as a **message attachment** (`mediaType: video/mp4`, `url`) — Omnigent's AI-elements attachments component renders `<video>` from `data.url` (`attachments.tsx:239`). If the skill can produce that message shape, inline playback works with no fork. If it requires frontend wiring, ship download + URL for v1 and revisit. This is a verify-in-implementation item, not a blocker.

**Access scope:** sessions are private to their creator; users need a permission grant to view another's session. Admins (`is_admin`) bypass the session ACL and can view any user's outputs — intended for oversight; documented so it is a conscious choice.

## 5. Deployment (one box)

```bash
uv tool install omnigent
claude login                                  # Claude Max device-code flow on the host
export HIGGSFIELD_TOKEN=...                    # or HIGGSFIELD_API_KEY for stdio fallback
export OMNIGENT_AUTH_ENABLED=1                 # built-in accounts (admin + invites)
export OMNIGENT_ACCOUNTS_COOKIE_SECRET=...
export OMNIGENT_ACCOUNTS_BASE_URL=https://<tailnet-host>
# server config: policy_modules=[roles, concurrency]; register agent bundle "assistant"
omnigent server start                         # :6767, web UI (background)
omnigent host                                 # this box runs agents (claude-native = Max)
tailscale serve --bg 6767                     # TLS, tailnet-only (NOT funnel)
# first run: set admin password -> Admin -> Members -> Invite -> users set password
# assign roles in config/roles.yaml
```

DB: SQLite (single instance, small team) — also the only backend where Omnigent's FTS5 `search_conversations` works, a free head start for Phase-2 memory.

## 6. Testing

- **Unit** (`tests/policies/`): role resolution; per-role allow/deny matrix (command in list / not in list / `*`); free-text gating; concurrency semaphore acquire / release / timeout / watchdog.
- **Integration** (local server, mirror `tests/integration/`): create admin + video-user; assert video-user free-text → DENY, `/generate-video` → ALLOW + runs, `/report` → DENY, admin free-text → ALLOW; two concurrent turns → second queues then runs (or DENY on timeout).
- **E2E** (Playwright, mirror `tests/e2e_ui/`): login per role; assert gating, video artifact appears, and **account B GET of account A's `file_id` → 403/404**.

## 7. Phase 2 — memory (deferred)

Not built in v1. Recorded so v1 choices don't foreclose it:

- **Free on day 1:** `search_conversations` (SQLite FTS5) gives cross-session keyword recall — instruct the agent (in `AGENTS.md` / skill) to search before answering.
- **Better (extend-only):** add a memory MCP (vector store, RuFlo, or the operator's own context-mode/mgrep exposed as MCP) for semantic store/recall — wired exactly like Higgsfield, no fork.
- **Auto cold-start preamble** (inject top-k recalled refs at turn start) edges toward a fork near `_executor_adapter.py:298`; scope when Phase 2 starts.

## 8. Risks

1. **Claude Max account sharing (accepted).** All users draw on one Max login: a single shared 5-hour + weekly quota (also shared with the operator's own Claude.ai/Cowork use), ~50 sessions/month throttle, and — critically — Anthropic's AUP treats one account behind multiple humans as account sharing; repeated concurrent sessions are exactly what automated detection flags, with throttling or **account suspension** as the documented consequence. Mitigation: the §4.2 concurrency cap (default 1) minimizes the concurrent-session footprint. Residual risk remains; acceptable only for a tiny trusted group. Escalation path if it bites: move end-user commands to `claude-sdk` + API key (compliant multi-user pattern), or Anthropic Team seats.
2. **No native admission control in Omnigent.** Addressed by §4.2; the watchdog covers crashed turns to avoid slot leaks.
3. **Higgsfield OAuth → bearer.** If the official MCP's OAuth can't be reduced to a static header token, fall back to a stdio community server (§4.4).
4. **Inline video playback** may require the attachments-message path; download + URL is the guaranteed fallback (§4.5).
5. **Slash-menu shows uncallable commands** to lower roles (§4.1); cosmetic, policy still denies.

## 9. Out of scope (v1)

- Long-term / semantic memory (Phase 2).
- Per-role agent bundles or role-filtered slash menu (would need a fork).
- Multi-instance / Postgres scaling.
- Public (non-tailnet) access / OIDC.
