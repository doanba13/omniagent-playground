#!/usr/bin/env bash
set -euo pipefail
# Run from the project root on the always-on box.

# --- preflight ---
command -v omnigent >/dev/null || { echo "omnigent not installed (uv tool install omnigent)"; exit 1; }
command -v claude   >/dev/null || { echo "claude CLI not installed"; exit 1; }
: "${HIGGSFIELD_TOKEN:?export HIGGSFIELD_TOKEN before starting}"
: "${OMNIGENT_ACCOUNTS_COOKIE_SECRET:?export OMNIGENT_ACCOUNTS_COOKIE_SECRET}"
: "${OMNIGENT_ACCOUNTS_BASE_URL:?export OMNIGENT_ACCOUNTS_BASE_URL (tailnet https URL)}"

export OMNIGENT_AUTH_ENABLED=1                       # built-in accounts (admin + invites)
export OMNIAGENTS_ROLES_PATH="$(pwd)/config/roles.yaml"
export PYTHONPATH="$(pwd)/src:${PYTHONPATH:-}"        # make omniagents_gate importable by the server

echo "Reminder: ensure 'claude login' (Claude Max) has been run on this box."

omnigent server start \
  --config config/server_config.yaml \
  --agent agents/assistant
omnigent host

echo "Now expose on the tailnet (TLS, tailnet-only):"
echo "  tailscale serve --bg 6767"
