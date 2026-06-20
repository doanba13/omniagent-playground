"""Role-gating function policy: gate free-text and slash-commands per role."""
from __future__ import annotations

import fnmatch
import logging
import os
from typing import Any

from omniagents_gate.config import RolesConfig, load_roles, resolve_role

_log = logging.getLogger(__name__)


def _actor_email(event: dict) -> str:
    return (event.get("context", {}) or {}).get("actor", {}).get("run_as", "") or ""


def evaluate_role(event: dict, cfg: RolesConfig) -> dict:
    etype = event.get("type")
    role = resolve_role(_actor_email(event), cfg)

    if etype == "request":
        text = event.get("data")
        text = text.strip() if isinstance(text, str) else ""
        if text.startswith("/"):
            command = text.split(maxsplit=1)[0]
            if role.is_admin or command in role.commands:
                return {"result": "ALLOW"}
            return {"result": "DENY", "reason": f"Command {command} not permitted for your role."}
        # free-text
        if role.freetext:
            return {"result": "ALLOW"}
        return {"result": "DENY", "reason": "Free-text not permitted for your role. Use a command."}

    if etype == "tool_call":
        if role.is_admin:
            return {"result": "ALLOW"}
        tool = event.get("target") or (event.get("data") or {}).get("name") or ""
        for pattern in role.blocked_tools:
            if fnmatch.fnmatch(tool, pattern):
                return {"result": "DENY", "reason": f"Tool {tool} not permitted for your role."}
        return {"result": "ALLOW"}

    return {"result": "ALLOW"}


def role_gate(event: dict) -> dict:
    """Registered handler. Fails closed (DENY) on any internal error."""
    path = os.environ.get("OMNIAGENTS_ROLES_PATH", "config/roles.yaml")
    try:
        cfg = load_roles(path)
        return evaluate_role(event, cfg)
    except Exception:  # noqa: BLE001 - a gate must fail closed
        _log.exception("role_gate: failed to evaluate (path=%s)", path)
        return {"result": "DENY", "reason": "Authorization unavailable."}


POLICY_REGISTRY: list[dict[str, Any]] = [
    {
        "handler": "omniagents_gate.roles.role_gate",
        "kind": "callable",
        "name": "Role Gate",
        "description": "Gate free-text and slash-commands per user role (config/roles.yaml).",
    },
]
