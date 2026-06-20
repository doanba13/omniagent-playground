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
