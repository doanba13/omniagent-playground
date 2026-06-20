# Deploy runbook — gated chat on one box

## One-time
1. `uv tool install omnigent` (Python 3.12).
2. `claude login` — authenticate the host's **Claude Max** (device-code flow).
3. Capture a Higgsfield token: `export HIGGSFIELD_TOKEN=...` (or use the stdio
   fallback in `agents/assistant/tools/mcp/higgsfield.yaml`).
4. `export OMNIGENT_ACCOUNTS_COOKIE_SECRET=$(openssl rand -hex 32)`
5. `export OMNIGENT_ACCOUNTS_BASE_URL=https://<tailnet-host>`

## Start
- `./scripts/run.sh` — runs `omnigent server` (the deploy/Docker form that accepts `--config/--agent`) in the background with `&`, waits for it to bind, then starts `omnigent host`.
- `tailscale serve --bg 6767`  (TLS, tailnet-only — NOT `funnel`)
- First run: open the URL, set the admin password, then
  **Admin → Members → Invite** to add users; have them set passwords.
- Map each user's email to a role in `config/roles.yaml` (live-reloaded).

## Manual verification checklist
- [ ] Log in as a `video-user`; type `what is the weather` → **denied**.
- [ ] As the same user, run `/generate-video a cat surfing, 8s` → runs; a video
      artifact appears; the hosted URL plays.
- [ ] Log in as `admin`; type `what is the weather` → **answered**.
- [ ] As a second account, attempt to fetch the first user's file id
      (`/v1/sessions/<their-session>/resources/files/<id>/content`) → **403/404**.
- [ ] Start two `/generate-video` turns at once → the second is told "Busy …"
      (or queues up to ~20s) — confirms the concurrency cap.
- [ ] `python scripts/smoke.py https://<tailnet-host> admin@x.com alice@x.com`
      → prints both OK lines.

## Troubleshooting
- **Everyone sees "Busy …" for several minutes, no turn running.** A turn that
  crashed or was abandoned (LLM/runner kill, client disconnect mid-turn) never
  emits a `response` event, so it holds the single concurrency slot until the
  stale-hold reclaim frees it (`max_hold`, default 900s ≈ 15 min). It self-heals;
  to shorten the window lower `max_hold` in `agents/assistant/config.yaml`
  (`guardrails.policies.concurrency_gate.function.arguments.max_hold`).

## Risk reminder
One shared Claude Max backs all users (AUP-gray; shared quota; suspension risk).
The concurrency cap (default 1) minimizes the concurrent-session footprint.
Escalation if it bites: move end-user commands to `claude-sdk` + API key.
