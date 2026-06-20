"""Load and resolve the role configuration (config/roles.yaml)."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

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
    roles: Mapping[str, Role]
    users: Mapping[str, str]
    default_role: str


def _coerce_bool(value: object) -> bool:
    """Coerce a YAML-parsed value to a real bool, fail-closed on unknown.

    Needed because importing ``omnigent`` monkeypatches PyYAML's global bool
    resolver (YAML 1.2 narrowing), so ``false`` can arrive as the string
    ``'false'`` (and ``bool('false')`` is True). For the security-sensitive
    ``freetext`` field a gate must fail closed: only explicit truthy tokens
    yield True; anything unrecognized yields False.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def parse_roles(raw: dict) -> RolesConfig:
    roles: dict[str, Role] = {}
    for name, spec in (raw.get("roles") or {}).items():
        roles[name] = Role(
            name=name,
            freetext=_coerce_bool(spec.get("freetext")),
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
    return RolesConfig(
        roles=MappingProxyType(roles),
        users=MappingProxyType(users),
        default_role=default_role,
    )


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
