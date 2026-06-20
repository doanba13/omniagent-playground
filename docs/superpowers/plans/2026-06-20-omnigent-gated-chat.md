# Omnigent Gated Multi-User Chat — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship an extend-only Omnigent layer — two custom policy modules (role gating + concurrency cap), an `assistant` agent bundle with a `/generate-video` skill driving the Higgsfield MCP, config, and deploy tooling — so a small team can use a gated browser chat on one always-on box.

**Architecture:** A pip-installable Python package `omniagents_gate` exporting two function-policy handlers (`role_gate`, `concurrency_gate`). An Omnigent AGENTSPEC bundle (`agents/assistant/`) runs the `claude-native` harness (host's Claude Max login), auto-discovers the `generate-video` skill, and declares the Higgsfield MCP. A server config registers the policy modules and pre-registers the agent. Gating decisions are pure functions (exhaustively unit-tested); wiring is validated offline; the LLM-dependent end-to-end path has a manual smoke script.

**Tech Stack:** Python 3.12, `omnigent` (the framework, installed via `uv tool`/pip), `pyyaml`, pytest + pytest-asyncio + httpx (dev), Tailscale Serve, SQLite.

## Global Constraints

- Python **3.12** (matches the documented `uv tool install --python 3.12` path).
- Harness identifier is exactly **`claude-native`** at `executor.config.harness` (canonical; do not alias).
- Policies are declared under **`guardrails.policies`** in the agent `config.yaml` — NOT a top-level `policies:` key.
- For `type: function` policies, **`on:` is ignored** — every handler MUST self-select by checking `event["type"]`.
- Policy event phase strings are lowercase: **`request`, `tool_call`, `tool_result`, `response`, `llm_request`, `llm_response`**.
- Policy return dict: `{"result": "ALLOW"|"DENY"|"ASK", "reason": "..."}` — use UPPERCASE result. `None` return == ALLOW.
- Read the actor email at `event["context"]["actor"]["run_as"]` (empty string when unknown).
- Custom policy modules MUST be importable on the server PYTHONPATH AND listed under `policy_modules:` in the server config so `is_registered_handler` accepts them on the (untrusted) bundle-upload path.
- A gate fails **closed** (DENY) on its own config/internal error.
- Skill directory name MUST equal the `name:` in its `SKILL.md` frontmatter.
- Project root for all paths below: `/Users/bastol/Documents/Work/utilities/omniagents`.

---

## File Structure

```
omniagents/                              (project root = cwd, git repo)
├── pyproject.toml                       package "omniagents-gate" (module omniagents_gate)
├── src/omniagents_gate/
│   ├── __init__.py
│   ├── config.py                        roles.yaml loader + role resolution (pure)
│   ├── roles.py                         role_gate policy handler + POLICY_REGISTRY
│   └── concurrency.py                   concurrency_gate policy handler + POLICY_REGISTRY
├── config/
│   ├── roles.yaml                       email -> role -> {freetext, commands, blocked_tools}
│   └── server_config.yaml               policy_modules + server settings
├── agents/assistant/
│   ├── config.yaml                      claude-native + guardrails.policies + (mcp auto-discovered)
│   ├── AGENTS.md                        agent system prompt (auto-loaded as instructions)
│   ├── skills/generate-video/SKILL.md   the /generate-video command
│   └── tools/mcp/higgsfield.yaml        Higgsfield MCP (http; stdio fallback documented)
├── tests/
│   ├── unit/
│   │   ├── test_config.py               loader + resolution
│   │   ├── test_roles.py                full allow/deny matrix
│   │   └── test_concurrency.py          cap / queue-timeout / release / stale-reclaim
│   └── wiring/
│       ├── test_bundle_loads.py         omnigent.spec.load(agents/assistant) assertions
│       └── test_registry.py             handlers registered + accepted
├── scripts/
│   ├── run.sh                           start server (--agent, --config) + host + tailscale serve
│   └── smoke.py                         MANUAL end-to-end via omnigent_client SDK (needs live Max)
└── docs/
    ├── DEPLOY.md                        operator runbook + manual verification checklist
    └── superpowers/{specs,plans}/...
```

---

### Task 1: Project scaffold + installable package

**Files:**
- Create: `pyproject.toml`
- Create: `src/omniagents_gate/__init__.py`
- Create: `.gitignore`

**Interfaces:**
- Produces: importable package `omniagents_gate` (version `0.1.0`).

- [ ] **Step 1: Create `.gitignore`**

```
__pycache__/
*.pyc
.venv/
*.egg-info/
.pytest_cache/
*.db
.env
```

- [ ] **Step 2: Create `pyproject.toml`**

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "omniagents-gate"
version = "0.1.0"
description = "Role-gating and concurrency policies for an Omnigent gated chat deployment."
requires-python = ">=3.12"
dependencies = ["pyyaml>=6.0"]

[project.optional-dependencies]
dev = ["pytest>=8.0", "pytest-asyncio>=0.23", "httpx>=0.27"]

[tool.hatch.build.targets.wheel]
packages = ["src/omniagents_gate"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

> Note: `omnigent` itself is installed separately on the host (`uv tool install omnigent`); it is NOT a build dependency of this package. The `wiring/` tests import `omnigent` and are skipped if it is absent (see Task 6).

- [ ] **Step 3: Create the package init**

`src/omniagents_gate/__init__.py`:
```python
"""Extend-only Omnigent policies for a gated multi-user chat."""

__version__ = "0.1.0"
```

- [ ] **Step 4: Create a virtualenv and install editable + dev deps**

Run:
```bash
python3.12 -m venv .venv && . .venv/bin/activate && pip install -q -e ".[dev]"
```
Expected: ends with `Successfully installed omniagents-gate-0.1.0 ...` (plus pyyaml, pytest, pytest-asyncio, httpx).

- [ ] **Step 5: Verify import**

Run:
```bash
. .venv/bin/activate && python -c "import omniagents_gate; print(omniagents_gate.__version__)"
```
Expected: `0.1.0`

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml src/omniagents_gate/__init__.py .gitignore
git commit -m "chore: scaffold omniagents-gate package"
```

---

### Task 2: Roles config loader (`config.py`)

**Files:**
- Create: `src/omniagents_gate/config.py`
- Test: `tests/unit/test_config.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) Role` with fields `name: str`, `freetext: bool`, `commands: tuple[str, ...]`, `blocked_tools: tuple[str, ...]`, and property `is_admin: bool` (== `"*" in commands`).
  - `@dataclass(frozen=True) RolesConfig` with `roles: dict[str, Role]`, `users: dict[str, str]` (email→role name), `default_role: str`.
  - `parse_roles(raw: dict) -> RolesConfig` — pure, validates.
  - `load_roles(path: str) -> RolesConfig` — reads YAML file, mtime-cached.
  - `resolve_role(email: str, cfg: RolesConfig) -> Role` — user's role or `default_role`.

- [ ] **Step 1: Write the failing test**

`tests/unit/test_config.py`:
```python
import pytest
from omniagents_gate.config import parse_roles, resolve_role, Role

RAW = {
    "roles": {
        "admin": {"freetext": True, "commands": ["*"]},
        "video-user": {"freetext": False, "commands": ["/generate-video"]},
        "analyst": {"freetext": False, "commands": ["/generate-video", "/report"],
                    "blocked_tools": ["Bash"]},
    },
    "users": {"ba@x.com": "admin", "alice@x.com": "video-user", "bob@x.com": "analyst"},
    "default_role": "video-user",
}

def test_parse_builds_roles_and_admin_flag():
    cfg = parse_roles(RAW)
    assert cfg.roles["admin"].is_admin is True
    assert cfg.roles["video-user"].is_admin is False
    assert cfg.roles["analyst"].blocked_tools == ("Bash",)
    assert cfg.roles["video-user"].commands == ("/generate-video",)

def test_resolve_known_user():
    cfg = parse_roles(RAW)
    assert resolve_role("alice@x.com", cfg).name == "video-user"
    assert resolve_role("ba@x.com", cfg).name == "admin"

def test_resolve_unknown_user_falls_back_to_default():
    cfg = parse_roles(RAW)
    assert resolve_role("nobody@x.com", cfg).name == "video-user"
    assert resolve_role("", cfg).name == "video-user"

def test_parse_rejects_default_role_not_in_roles():
    bad = {"roles": {}, "users": {}, "default_role": "ghost"}
    with pytest.raises(ValueError, match="default_role"):
        parse_roles(bad)

def test_parse_rejects_user_pointing_at_unknown_role():
    bad = {"roles": {"admin": {"freetext": True, "commands": ["*"]}},
           "users": {"x@x.com": "ghost"}, "default_role": "admin"}
    with pytest.raises(ValueError, match="unknown role"):
        parse_roles(bad)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `. .venv/bin/activate && pytest tests/unit/test_config.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'omniagents_gate.config'`

- [ ] **Step 3: Write minimal implementation**

`src/omniagents_gate/config.py`:
```python
"""Load and resolve the role configuration (config/roles.yaml)."""
from __future__ import annotations

import os
from dataclasses import dataclass

import yaml


@dataclass(frozen=True)
class Role:
    name: str
    freetext: bool
    commands: tuple[str, ...]
    blocked_tools: tuple[str, ...] = ()

    @property
    def is_admin(self) -> bool:
        return "*" in self.commands


@dataclass(frozen=True)
class RolesConfig:
    roles: dict[str, Role]
    users: dict[str, str]
    default_role: str


def parse_roles(raw: dict) -> RolesConfig:
    roles: dict[str, Role] = {}
    for name, spec in (raw.get("roles") or {}).items():
        roles[name] = Role(
            name=name,
            freetext=bool(spec.get("freetext", False)),
            commands=tuple(spec.get("commands", []) or []),
            blocked_tools=tuple(spec.get("blocked_tools", []) or []),
        )
    default_role = raw.get("default_role")
    if default_role not in roles:
        raise ValueError(f"default_role {default_role!r} is not a defined role")
    users = dict(raw.get("users") or {})
    for email, role_name in users.items():
        if role_name not in roles:
            raise ValueError(f"user {email!r} points at unknown role {role_name!r}")
    return RolesConfig(roles=roles, users=users, default_role=default_role)


def resolve_role(email: str, cfg: RolesConfig) -> Role:
    role_name = cfg.users.get(email, cfg.default_role)
    return cfg.roles[role_name]


_CACHE: dict[str, tuple[float, RolesConfig]] = {}


def load_roles(path: str) -> RolesConfig:
    """Parse the YAML at ``path``, caching by file mtime so live edits take effect."""
    mtime = os.path.getmtime(path)
    cached = _CACHE.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    cfg = parse_roles(raw)
    _CACHE[path] = (mtime, cfg)
    return cfg
```

- [ ] **Step 4: Run test to verify it passes**

Run: `. .venv/bin/activate && pytest tests/unit/test_config.py -v`
Expected: PASS — 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/omniagents_gate/config.py tests/unit/test_config.py
git commit -m "feat: roles config loader and resolution"
```

---

### Task 3: Role-gating policy (`roles.py`)

**Files:**
- Create: `src/omniagents_gate/roles.py`
- Test: `tests/unit/test_roles.py`

**Interfaces:**
- Consumes: `omniagents_gate.config.{RolesConfig, resolve_role, load_roles}`.
- Produces:
  - `evaluate_role(event: dict, cfg: RolesConfig) -> dict` — pure decision over the event dict.
  - `role_gate(event: dict) -> dict` — registered handler; loads config from `OMNIAGENTS_ROLES_PATH` (fail-closed DENY on error) and delegates to `evaluate_role`.
  - `POLICY_REGISTRY: list[dict]` exporting handler `omniagents_gate.roles.role_gate` (kind `"callable"`).

- [ ] **Step 1: Write the failing test**

`tests/unit/test_roles.py`:
```python
from omniagents_gate.config import parse_roles
from omniagents_gate.roles import evaluate_role

CFG = parse_roles({
    "roles": {
        "admin": {"freetext": True, "commands": ["*"]},
        "video-user": {"freetext": False, "commands": ["/generate-video"]},
        "analyst": {"freetext": False, "commands": ["/generate-video", "/report"],
                    "blocked_tools": ["Bash"]},
    },
    "users": {"ba@x.com": "admin", "alice@x.com": "video-user", "bob@x.com": "analyst"},
    "default_role": "video-user",
})

def _req(email, text):
    return {"type": "request", "data": text, "context": {"actor": {"run_as": email}}}

def _tool(email, name):
    return {"type": "tool_call", "target": name,
            "data": {"name": name, "arguments": {}}, "context": {"actor": {"run_as": email}}}

# --- REQUEST phase: free-text ---
def test_admin_freetext_allowed():
    assert evaluate_role(_req("ba@x.com", "what is the weather in Hanoi"), CFG)["result"] == "ALLOW"

def test_video_user_freetext_denied():
    r = evaluate_role(_req("alice@x.com", "what is the weather in Hanoi"), CFG)
    assert r["result"] == "DENY"
    assert "Free-text" in r["reason"]

def test_unknown_user_gets_default_role_freetext_denied():
    assert evaluate_role(_req("ghost@x.com", "hello"), CFG)["result"] == "DENY"

# --- REQUEST phase: commands ---
def test_video_user_allowed_command():
    assert evaluate_role(_req("alice@x.com", "/generate-video a cat surfing"), CFG)["result"] == "ALLOW"

def test_video_user_denied_other_command():
    r = evaluate_role(_req("alice@x.com", "/report Q3"), CFG)
    assert r["result"] == "DENY"
    assert "/report" in r["reason"]

def test_analyst_allowed_report():
    assert evaluate_role(_req("bob@x.com", "/report Q3"), CFG)["result"] == "ALLOW"

def test_admin_wildcard_allows_any_command():
    assert evaluate_role(_req("ba@x.com", "/anything goes"), CFG)["result"] == "ALLOW"

def test_leading_whitespace_command_still_parsed():
    assert evaluate_role(_req("alice@x.com", "   /generate-video x"), CFG)["result"] == "ALLOW"

# --- TOOL_CALL phase: defense-in-depth ---
def test_admin_tool_call_always_allowed():
    assert evaluate_role(_tool("ba@x.com", "Bash"), CFG)["result"] == "ALLOW"

def test_non_admin_tool_not_blocked_by_default():
    assert evaluate_role(_tool("alice@x.com", "higgsfield__generate_video"), CFG)["result"] == "ALLOW"

def test_non_admin_blocked_tool_denied():
    r = evaluate_role(_tool("bob@x.com", "Bash"), CFG)
    assert r["result"] == "DENY"
    assert "Bash" in r["reason"]

# --- other phases pass through ---
def test_response_phase_allowed():
    assert evaluate_role({"type": "response", "data": "hi", "context": {"actor": {"run_as": "alice@x.com"}}}, CFG)["result"] == "ALLOW"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `. .venv/bin/activate && pytest tests/unit/test_roles.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'omniagents_gate.roles'`

- [ ] **Step 3: Write minimal implementation**

`src/omniagents_gate/roles.py`:
```python
"""Role-gating function policy: gate free-text and slash-commands per role."""
from __future__ import annotations

import fnmatch
import logging
import os
from typing import Any

from omniagents_gate.config import RolesConfig, load_roles, resolve_role

_log = logging.getLogger(__name__)
_ALLOW: dict[str, Any] = {"result": "ALLOW"}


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
                return _ALLOW
            return {"result": "DENY", "reason": f"Command {command} not permitted for your role."}
        # free-text
        if role.freetext:
            return _ALLOW
        return {"result": "DENY", "reason": "Free-text not permitted for your role. Use a command."}

    if etype == "tool_call":
        if role.is_admin:
            return _ALLOW
        tool = event.get("target") or (event.get("data") or {}).get("name") or ""
        for pattern in role.blocked_tools:
            if fnmatch.fnmatch(tool, pattern):
                return {"result": "DENY", "reason": f"Tool {tool} not permitted for your role."}
        return _ALLOW

    return _ALLOW


def role_gate(event: dict) -> dict:
    """Registered handler. Fails closed (DENY) if the role config can't be loaded."""
    path = os.environ.get("OMNIAGENTS_ROLES_PATH", "config/roles.yaml")
    try:
        cfg = load_roles(path)
    except Exception:  # noqa: BLE001 - a gate must fail closed
        _log.exception("role_gate: failed to load roles config at %s", path)
        return {"result": "DENY", "reason": "Authorization config unavailable."}
    return evaluate_role(event, cfg)


POLICY_REGISTRY: list[dict[str, Any]] = [
    {
        "handler": "omniagents_gate.roles.role_gate",
        "kind": "callable",
        "name": "Role Gate",
        "description": "Gate free-text and slash-commands per user role (config/roles.yaml).",
    },
]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `. .venv/bin/activate && pytest tests/unit/test_roles.py -v`
Expected: PASS — 12 passed.

- [ ] **Step 5: Commit**

```bash
git add src/omniagents_gate/roles.py tests/unit/test_roles.py
git commit -m "feat: role-gating policy with allow/deny matrix"
```

---

### Task 4: Concurrency-cap policy (`concurrency.py`)

**Files:**
- Create: `src/omniagents_gate/concurrency.py`
- Test: `tests/unit/test_concurrency.py`

**Interfaces:**
- Produces:
  - `class _Gate` with async `on_request(key: str) -> dict` and async `on_release(key: str) -> None`, ctor `(_Gate(max_concurrent: int, queue_wait: float, max_hold: float, time_fn=None))`, and a `time_fn` for testability.
  - `concurrency_gate(max_concurrent: int = 1, queue_wait: float = 20.0, max_hold: float = 900.0)` — factory returning an async `evaluate(event)` handler (acquires on `request`, releases on `response`).
  - `_reset_for_tests()` — drops the process-global gate singleton.
  - `POLICY_REGISTRY` exporting `omniagents_gate.concurrency.concurrency_gate` (kind `"factory"`).

**Design notes (read before coding):**
- One process-global gate is shared across all sessions (single-box deploy), so the cap is global, not per-session.
- `request` acquires a slot, bounded-waiting up to `queue_wait` (real queueing); on timeout → DENY "busy". `response` releases. Because the `response` phase firing for `claude-native` is not guaranteed, every `request` first **reclaims** any slot held longer than `max_hold` — this self-heals a missed release. Key by conversation id if present, else actor email, else `"default"`.

- [ ] **Step 1: Write the failing test**

`tests/unit/test_concurrency.py`:
```python
import asyncio
import pytest
from omniagents_gate.concurrency import _Gate, concurrency_gate, _reset_for_tests

@pytest.fixture(autouse=True)
def _reset():
    _reset_for_tests()
    yield
    _reset_for_tests()

@pytest.mark.asyncio
async def test_single_slot_first_allows_second_times_out():
    gate = _Gate(max_concurrent=1, queue_wait=0.05, max_hold=100.0)
    assert (await gate.on_request("a"))["result"] == "ALLOW"
    r = await gate.on_request("b")
    assert r["result"] == "DENY"
    assert "Busy" in r["reason"]

@pytest.mark.asyncio
async def test_release_frees_slot():
    gate = _Gate(max_concurrent=1, queue_wait=0.05, max_hold=100.0)
    await gate.on_request("a")
    await gate.on_release("a")
    assert (await gate.on_request("b"))["result"] == "ALLOW"

@pytest.mark.asyncio
async def test_same_key_reentrant_keeps_slot():
    gate = _Gate(max_concurrent=1, queue_wait=0.05, max_hold=100.0)
    assert (await gate.on_request("a"))["result"] == "ALLOW"
    assert (await gate.on_request("a"))["result"] == "ALLOW"  # same key, still one slot

@pytest.mark.asyncio
async def test_stale_hold_is_reclaimed():
    clock = {"t": 1000.0}
    gate = _Gate(max_concurrent=1, queue_wait=0.05, max_hold=10.0, time_fn=lambda: clock["t"])
    assert (await gate.on_request("a"))["result"] == "ALLOW"
    clock["t"] += 11.0  # exceed max_hold
    assert (await gate.on_request("b"))["result"] == "ALLOW"  # 'a' reclaimed

@pytest.mark.asyncio
async def test_evaluate_routes_request_and_response():
    handler = concurrency_gate(max_concurrent=1, queue_wait=0.05, max_hold=100.0)
    ev_a = {"type": "request", "context": {"actor": {"run_as": "a@x"}}}
    ev_b = {"type": "request", "context": {"actor": {"run_as": "b@x"}}}
    rel_a = {"type": "response", "context": {"actor": {"run_as": "a@x"}}}
    assert (await handler(ev_a))["result"] == "ALLOW"
    assert (await handler(ev_b))["result"] == "DENY"
    assert (await handler(rel_a))["result"] == "ALLOW"   # release returns ALLOW
    assert (await handler(ev_b))["result"] == "ALLOW"    # slot freed

@pytest.mark.asyncio
async def test_non_gated_phase_allows():
    handler = concurrency_gate()
    assert (await handler({"type": "tool_call", "context": {}}))["result"] == "ALLOW"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `. .venv/bin/activate && pytest tests/unit/test_concurrency.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'omniagents_gate.concurrency'`

- [ ] **Step 3: Write minimal implementation**

`src/omniagents_gate/concurrency.py`:
```python
"""Concurrency-cap function policy: bound concurrent in-flight turns globally."""
from __future__ import annotations

import asyncio
from typing import Any, Callable

_ALLOW: dict[str, Any] = {"result": "ALLOW"}


class _Gate:
    def __init__(self, max_concurrent: int, queue_wait: float, max_hold: float,
                 time_fn: Callable[[], float] | None = None) -> None:
        self._sem = asyncio.Semaphore(max_concurrent)
        self._queue_wait = queue_wait
        self._max_hold = max_hold
        self._held: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._time = time_fn or (lambda: asyncio.get_event_loop().time())

    def _reclaim_stale(self) -> None:
        now = self._time()
        for key in [k for k, t in self._held.items() if now - t > self._max_hold]:
            self._held.pop(key, None)
            self._sem.release()

    async def on_request(self, key: str) -> dict:
        async with self._lock:
            self._reclaim_stale()
            if key in self._held:            # re-entrant: already holds a slot
                self._held[key] = self._time()
                return _ALLOW
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self._queue_wait)
        except asyncio.TimeoutError:
            return {"result": "DENY",
                    "reason": "Busy — a generation is already running. Retry shortly."}
        async with self._lock:
            self._held[key] = self._time()
        return _ALLOW

    async def on_release(self, key: str) -> None:
        async with self._lock:
            if key in self._held:
                self._held.pop(key, None)
                self._sem.release()


_GATE: _Gate | None = None


def _reset_for_tests() -> None:
    global _GATE
    _GATE = None


def _turn_key(event: dict) -> str:
    ctx = event.get("context", {}) or {}
    labels = ctx.get("labels", {}) or {}
    return labels.get("conversation_id") or ctx.get("actor", {}).get("run_as") or "default"


def concurrency_gate(max_concurrent: int = 1, queue_wait: float = 20.0,
                     max_hold: float = 900.0):
    """Factory: returns the async evaluator bound to the process-global gate."""
    global _GATE
    if _GATE is None:
        _GATE = _Gate(max_concurrent, queue_wait, max_hold)
    gate = _GATE

    async def evaluate(event: dict) -> dict:
        etype = event.get("type")
        key = _turn_key(event)
        if etype == "request":
            return await gate.on_request(key)
        if etype == "response":
            await gate.on_release(key)
            return _ALLOW
        return _ALLOW

    return evaluate


POLICY_REGISTRY: list[dict[str, Any]] = [
    {
        "handler": "omniagents_gate.concurrency.concurrency_gate",
        "kind": "factory",
        "name": "Concurrency Gate",
        "description": "Cap concurrent in-flight turns globally; queue then reject when busy.",
        "params_schema": {
            "type": "object",
            "properties": {
                "max_concurrent": {"type": "integer", "minimum": 1},
                "queue_wait": {"type": "number", "minimum": 0},
                "max_hold": {"type": "number", "minimum": 1},
            },
        },
    },
]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `. .venv/bin/activate && pytest tests/unit/test_concurrency.py -v`
Expected: PASS — 6 passed.

- [ ] **Step 5: Run the full unit suite**

Run: `. .venv/bin/activate && pytest tests/unit -v`
Expected: PASS — 23 passed.

- [ ] **Step 6: Commit**

```bash
git add src/omniagents_gate/concurrency.py tests/unit/test_concurrency.py
git commit -m "feat: global concurrency-cap policy with queue + stale reclaim"
```

---

### Task 5: Config files (`roles.yaml`, `server_config.yaml`)

**Files:**
- Create: `config/roles.yaml`
- Create: `config/server_config.yaml`
- Test: `tests/unit/test_config_files.py`

**Interfaces:**
- Produces: a real `config/roles.yaml` parseable by `load_roles`, and a server config with `policy_modules`.

- [ ] **Step 1: Write the failing test**

`tests/unit/test_config_files.py`:
```python
import yaml
from omniagents_gate.config import load_roles

def test_roles_yaml_parses():
    cfg = load_roles("config/roles.yaml")
    assert cfg.default_role in cfg.roles
    assert cfg.roles["admin"].is_admin is True

def test_server_config_lists_policy_modules():
    with open("config/server_config.yaml", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    assert "omniagents_gate.roles" in raw["policy_modules"]
    assert "omniagents_gate.concurrency" in raw["policy_modules"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `. .venv/bin/activate && pytest tests/unit/test_config_files.py -v`
Expected: FAIL — `FileNotFoundError: ... config/roles.yaml`

- [ ] **Step 3: Create `config/roles.yaml`**

```yaml
# Edit this file to manage who can do what. Changes are picked up live (mtime-cached).
roles:
  admin:
    freetext: true
    commands: ["*"]
  video-user:
    freetext: false
    commands: ["/generate-video"]
  analyst:
    freetext: false
    commands: ["/generate-video", "/report"]
    blocked_tools: ["Bash"]   # defense-in-depth (fnmatch globs); empty by default

users:
  # email (as authenticated) -> role name
  ba@x.com: admin
  alice@x.com: video-user
  bob@x.com: analyst

default_role: video-user        # unknown emails get least privilege
```

- [ ] **Step 4: Create `config/server_config.yaml`**

```yaml
# Server config passed via: omnigent server --config config/server_config.yaml
# Registers the custom policy modules so their handlers are importable + allowlisted.
policy_modules:
  - omniagents_gate.roles
  - omniagents_gate.concurrency
```

- [ ] **Step 5: Run test to verify it passes**

Run: `. .venv/bin/activate && pytest tests/unit/test_config_files.py -v`
Expected: PASS — 2 passed.

- [ ] **Step 6: Commit**

```bash
git add config/roles.yaml config/server_config.yaml tests/unit/test_config_files.py
git commit -m "feat: roles and server config files"
```

---

### Task 6: Agent bundle (`agents/assistant/`) + offline wiring tests

**Files:**
- Create: `agents/assistant/config.yaml`
- Create: `agents/assistant/AGENTS.md`
- Create: `agents/assistant/skills/generate-video/SKILL.md`
- Create: `agents/assistant/tools/mcp/higgsfield.yaml`
- Test: `tests/wiring/test_bundle_loads.py`
- Test: `tests/wiring/test_registry.py`

**Interfaces:**
- Consumes: the `omnigent` framework (installed on host); `omniagents_gate` handlers by dotted path.
- Produces: a loadable AGENTSPEC bundle pre-registerable via `omnigent server --agent agents/assistant`.

**Note:** the `wiring/` tests import `omnigent`; they `pytest.importorskip("omnigent")` so they pass-skip on a machine without the framework (e.g. a thin CI) and run fully on the host.

- [ ] **Step 1: Write the failing bundle-load test**

`tests/wiring/test_bundle_loads.py`:
```python
import pytest

omnigent_spec = pytest.importorskip("omnigent.spec")

def test_assistant_bundle_loads_with_expected_wiring():
    spec = omnigent_spec.load("agents/assistant")
    # harness
    assert spec.executor.harness_kind == "claude-native"
    # MCP server present
    names = {m.name for m in spec.mcp_servers}
    assert "higgsfield" in names
    # skill discovered with matching name
    skill_names = {s.name for s in spec.skills}
    assert "generate-video" in skill_names
    # both policies wired under guardrails
    policy_paths = {p.function.path for p in spec.guardrails.policies}
    assert "omniagents_gate.roles.role_gate" in policy_paths
    assert "omniagents_gate.concurrency.concurrency_gate" in policy_paths
```

> If a property name above differs in the installed `omnigent` version (e.g. `spec.executor.harness_kind`), adjust the assertion to the equivalent accessor — the loader contract is `omnigent.spec.load(<dir>)` returning the parsed AgentSpec; the four facts asserted (harness, mcp name, skill name, policy paths) are stable. Verify accessors against `omnigent/spec/types.py` if an AttributeError appears.

- [ ] **Step 2: Run test to verify it fails**

Run: `. .venv/bin/activate && pytest tests/wiring/test_bundle_loads.py -v`
Expected: FAIL — error loading `agents/assistant` (no `config.yaml`), or skip if `omnigent` absent.

- [ ] **Step 3: Create `agents/assistant/config.yaml`**

```yaml
spec_version: 1
name: assistant
description: Gated assistant. Commands run as skills; access is governed by role policies.

executor:
  type: omnigent
  config:
    harness: claude-native
    permission_mode: auto        # headless: auto-approve (no ApprovalCards in this flow)

os_env:
  type: caller_process
  cwd: .
  sandbox:
    type: none

guardrails:
  policies:
    role_gate:
      type: function
      function:
        path: omniagents_gate.roles.role_gate
    concurrency_gate:
      type: function
      function:
        path: omniagents_gate.concurrency.concurrency_gate
        arguments:
          max_concurrent: 1
          queue_wait: 20
          max_hold: 900
```

> `role_gate` is declared first so unauthorized turns are denied before a concurrency slot is taken. No `on:` keys — both handlers self-select via `event["type"]` (required for `type: function`).

- [ ] **Step 4: Create `agents/assistant/AGENTS.md`**

```markdown
# Assistant

You are a task assistant operating inside a gated chat. Most users may only run
specific slash-commands; do exactly what the invoked command's skill instructs.

When the `/generate-video` skill is loaded, follow it precisely. Do not run
shell commands or edit files unless a loaded skill explicitly requires it.
Keep replies short. Surface errors plainly.
```

- [ ] **Step 5: Create `agents/assistant/skills/generate-video/SKILL.md`**

```markdown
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
```

- [ ] **Step 6: Create `agents/assistant/tools/mcp/higgsfield.yaml`**

```yaml
# Primary: official hosted MCP (OAuth-connector; supply a captured bearer token).
name: higgsfield
transport: http
url: https://mcp.higgsfield.ai/mcp
headers:
  Authorization: "Bearer ${HIGGSFIELD_TOKEN}"
# Fallback if the OAuth token can't be used as a static header — replace the
# block above with a community stdio server:
#   name: higgsfield
#   transport: stdio
#   command: npx
#   args: ["-y", "higgsfield-mcp"]
#   env:
#     HIGGSFIELD_API_KEY: "${HIGGSFIELD_API_KEY}"
```

> `${HIGGSFIELD_TOKEN}` is expanded at registration time against the operator's environment (operator `--agent` template path), so it must be exported before starting the server.

- [ ] **Step 7: Run the bundle-load test to verify it passes**

Run: `. .venv/bin/activate && pytest tests/wiring/test_bundle_loads.py -v`
Expected (on a host with `omnigent`): PASS — 1 passed. (On a machine without `omnigent`: 1 skipped.)

- [ ] **Step 8: Write + run the registry test**

`tests/wiring/test_registry.py`:
```python
import pytest

registry = pytest.importorskip("omnigent.policies.registry")

def test_custom_handlers_register_and_are_allowlisted():
    registry.load_registry(extra_modules=["omniagents_gate.roles", "omniagents_gate.concurrency"])
    assert registry.is_registered_handler("omniagents_gate.roles.role_gate")
    assert registry.is_registered_handler("omniagents_gate.concurrency.concurrency_gate")
```

Run: `. .venv/bin/activate && pytest tests/wiring/test_registry.py -v`
Expected (host with `omnigent`): PASS — 1 passed. (Else: 1 skipped.)

- [ ] **Step 9: Commit**

```bash
git add agents/assistant tests/wiring
git commit -m "feat: assistant agent bundle (claude-native + generate-video skill + higgsfield MCP)"
```

---

### Task 7: Deploy tooling, manual smoke script, and runbook

**Files:**
- Create: `scripts/run.sh`
- Create: `scripts/smoke.py`
- Create: `docs/DEPLOY.md`

**Interfaces:**
- Consumes: installed `omnigent` CLI, `omnigent_client` SDK (ships with omnigent), the bundle + configs from prior tasks.
- Produces: a one-command server launcher, an operator-run end-to-end smoke test, and a verification checklist.

**Why a manual smoke script:** the LLM-dependent ALLOW path needs the host's real Claude Max. Omnigent's in-process mock-LLM harness lives in its private `tests/` and is not importable from the installed package, so full automation of the run path isn't possible here. `scripts/smoke.py` uses the public `omnigent_client` SDK and is run by the operator against the live server. The pure gating logic is already exhaustively unit-tested (Tasks 3–4); this script verifies the wiring end-to-end.

- [ ] **Step 1: Create `scripts/run.sh`**

```bash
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
```

- [ ] **Step 2: Make it executable and shellcheck it**

Run:
```bash
chmod +x scripts/run.sh && bash -n scripts/run.sh && echo "syntax-ok"
```
Expected: `syntax-ok`

- [ ] **Step 3: Create `scripts/smoke.py`**

```python
"""Manual end-to-end smoke test. Run against a LIVE server on the box (real Max).

Usage:
    python scripts/smoke.py https://<tailnet-host> admin@x.com alice@x.com

Verifies: (1) admin free-text is NOT policy-denied, (2) a non-admin free-text IS
denied, (3) cross-user artifact access is blocked. Uses only the public SDK.
"""
import asyncio
import sys

from omnigent_client import OmnigentClient


async def send_freetext(client: OmnigentClient, agent_id: str, text: str) -> dict:
    sess = await client.sessions.create_for_agent(agent_id)  # see note below
    return await sess.post_event(
        {"type": "message", "data": {"role": "user",
         "content": [{"type": "input_text", "text": text}]}}
    )


async def main(base_url: str, admin: str, user: str) -> None:
    # Resolve the pre-registered 'assistant' agent id.
    async with OmnigentClient(base_url, headers={"X-Forwarded-Email": admin}) as c:
        agents = await c.get("/v1/agents")  # public listing endpoint
        agent_id = next(a["id"] for a in agents if a["name"] == "assistant")

    async with OmnigentClient(base_url, headers={"X-Forwarded-Email": user}) as c:
        r = await send_freetext(c, agent_id, "what is the weather in Hanoi")
        assert r.get("denied") is True, f"expected non-admin free-text DENY, got {r}"
        print("OK: non-admin free-text denied")

    async with OmnigentClient(base_url, headers={"X-Forwarded-Email": admin}) as c:
        r = await send_freetext(c, agent_id, "what is the weather in Hanoi")
        assert r.get("denied") is not True, f"expected admin free-text allowed, got {r}"
        print("OK: admin free-text allowed (not policy-denied)")

    print("Smoke checks passed. Manually run /generate-video as a video-user and "
          "confirm the artifact appears and another account cannot fetch it.")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3]))
```

> **Implementer note:** the SDK method to create a session for a *pre-registered agent id* may be named differently than `sessions.create_for_agent` in the installed version (the documented low-level call is `POST /v1/sessions` with `{"agent_id": ...}` and the agent listing is `GET /v1/agents` / `GET /v1/info`). When running this script, confirm the exact SDK call against `omnigent_client/_sessions.py`; if absent, fall back to `await client.post("/v1/sessions", json={"agent_id": agent_id})` then drive events via `client.post(f"/v1/sessions/{sid}/events", json=...)`. This script is operator-run, so adjust-on-first-run is acceptable; it is not part of the automated suite.

- [ ] **Step 4: Byte-compile the smoke script**

Run:
```bash
. .venv/bin/activate && python -m py_compile scripts/smoke.py && echo "compile-ok"
```
Expected: `compile-ok`

- [ ] **Step 5: Create `docs/DEPLOY.md`**

```markdown
# Deploy runbook — gated chat on one box

## One-time
1. `uv tool install omnigent` (Python 3.12).
2. `claude login` — authenticate the host's **Claude Max** (device-code flow).
3. Capture a Higgsfield token: `export HIGGSFIELD_TOKEN=...` (or use the stdio
   fallback in `agents/assistant/tools/mcp/higgsfield.yaml`).
4. `export OMNIGENT_ACCOUNTS_COOKIE_SECRET=$(openssl rand -hex 32)`
5. `export OMNIGENT_ACCOUNTS_BASE_URL=https://<tailnet-host>`

## Start
- `./scripts/run.sh`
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

## Risk reminder
One shared Claude Max backs all users (AUP-gray; shared quota; suspension risk).
The concurrency cap (default 1) minimizes the concurrent-session footprint.
Escalation if it bites: move end-user commands to `claude-sdk` + API key.
```

- [ ] **Step 6: Commit**

```bash
git add scripts/run.sh scripts/smoke.py docs/DEPLOY.md
git commit -m "feat: deploy script, manual smoke test, and runbook"
```

---

### Task 8: Final verification

**Files:** none (verification only).

- [ ] **Step 1: Run the full automated suite**

Run: `. .venv/bin/activate && pytest -v`
Expected: all unit tests PASS (25); `wiring/` tests PASS on a host with `omnigent`, else SKIP. Zero failures.

- [ ] **Step 2: Confirm clean tree and history**

Run: `git status --short && git log --oneline -8`
Expected: clean working tree; commits for scaffold, config loader, roles policy, concurrency policy, config files, agent bundle, deploy tooling.

- [ ] **Step 3: On the always-on box, run the manual checklist in `docs/DEPLOY.md`.**

This is the gate for "done" on the LLM-dependent paths (generate-video runs, artifact isolation, admin free-text). Record results.

---

## Self-Review

**Spec coverage (spec §2 decisions → tasks):**
1. Role-based gating → Tasks 2, 3, 5. ✅
2. Extend-only → entire plan is a separate package + bundle; no Omnigent source touched. ✅
3. Higgsfield MCP (http + stdio fallback) → Task 6 (`higgsfield.yaml`). ✅
4. One box / SQLite / Tailscale Serve / built-in accounts → Task 7 (`run.sh`, `DEPLOY.md`). ✅
5. claude-native, single agent, no orchestrator → Task 6 (`config.yaml`). ✅
6. Shared Max + concurrency cap → Task 4 + wired in Task 6; risk in `DEPLOY.md`. ✅
7. Memory deferred → out of scope, not in plan. ✅
- Spec §4.5 file/video delivery → Task 6 SKILL.md (upload_file + URL); inline-video player is the documented optional follow-up. ✅
- Spec §6 testing (unit/integration/e2e) → unit fully automated (Tasks 3–4); integration/e2e realized as offline wiring tests (Task 6) + manual smoke (Task 7) due to the un-importable mock-LLM harness, with rationale stated. ⚠️ Deviation documented, not a gap.

**Placeholder scan:** no TBD/TODO; every code step shows complete code. The two "implementer notes" (bundle accessor names in Task 6; SDK session-create method in Task 7) name exact fallbacks (HTTP endpoints) rather than leaving blanks — they exist because those two names can vary across installed `omnigent` versions and are verified at run time.

**Type consistency:** `Role`/`RolesConfig`/`resolve_role`/`load_roles` defined in Task 2 are used with matching signatures in Tasks 3, 5. `evaluate_role(event, cfg)` and `role_gate(event)` consistent between Task 3 definition and Task 6 wiring (`omniagents_gate.roles.role_gate`). `concurrency_gate(max_concurrent, queue_wait, max_hold)` factory signature in Task 4 matches the `arguments:` block in Task 6. `_reset_for_tests` used only in Task 4 tests. Phase strings (`request`/`tool_call`/`response`) consistent across handlers and tests.

## Execution Handoff

(Provided after the user reviews this plan.)
