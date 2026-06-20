import os
import tempfile

import pytest
import yaml

from omniagents_gate.config import load_roles, parse_roles, resolve_role, Role, _coerce_bool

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

def test_load_roles_reads_and_caches(tmp_path):
    """Test that load_roles reads a YAML file and caches by mtime."""
    yaml_file = tmp_path / "roles.yaml"
    yaml_file.write_text(yaml.dump(RAW))

    cfg1 = load_roles(str(yaml_file))
    cfg2 = load_roles(str(yaml_file))

    # Same object from cache
    assert cfg1 is cfg2
    # Content is correct
    assert resolve_role("alice@x.com", cfg1).name == "video-user"

def test_load_roles_reloads_on_mtime_change(tmp_path):
    """Test that load_roles reloads when file mtime changes."""
    yaml_file = tmp_path / "roles.yaml"
    yaml_file.write_text(yaml.dump(RAW))

    cfg1 = load_roles(str(yaml_file))
    assert resolve_role("alice@x.com", cfg1).name == "video-user"

    # Rewrite file with different role mapping
    new_raw = {
        "roles": {
            "admin": {"freetext": True, "commands": ["*"]},
            "video-user": {"freetext": False, "commands": ["/generate-video"]},
        },
        "users": {"alice@x.com": "admin"},
        "default_role": "video-user",
    }
    yaml_file.write_text(yaml.dump(new_raw))
    # Force different mtime
    stat = os.stat(str(yaml_file))
    os.utime(str(yaml_file), (stat.st_atime + 10, stat.st_mtime + 10))

    cfg2 = load_roles(str(yaml_file))
    # Different object (reloaded)
    assert cfg1 is not cfg2
    # New content
    assert resolve_role("alice@x.com", cfg2).name == "admin"

def test_roles_config_is_immutable():
    """Test that RolesConfig.roles and RolesConfig.users are truly immutable."""
    cfg = parse_roles(RAW)
    # Attempting to mutate should raise TypeError
    with pytest.raises(TypeError):
        cfg.roles["x"] = None
    with pytest.raises(TypeError):
        cfg.users["x@new.com"] = "admin"

def test_coerce_bool_truthy():
    """Test that truthy values coerce to True."""
    assert _coerce_bool(True) is True
    assert _coerce_bool("true") is True
    assert _coerce_bool("True") is True
    assert _coerce_bool("yes") is True
    assert _coerce_bool("on") is True
    assert _coerce_bool("1") is True
    assert _coerce_bool(1) is True
    assert _coerce_bool("  true  ") is True

def test_coerce_bool_falsy_and_unknown_fail_closed():
    """Test that falsy and unknown values coerce to False (fail-closed)."""
    assert _coerce_bool(False) is False
    assert _coerce_bool("false") is False
    assert _coerce_bool("False") is False
    assert _coerce_bool("no") is False
    assert _coerce_bool("off") is False
    assert _coerce_bool("0") is False
    assert _coerce_bool(0) is False
    assert _coerce_bool("") is False
    assert _coerce_bool(None) is False
    # Unknown/typo values fail closed (return False)
    assert _coerce_bool("maybe") is False
    assert _coerce_bool("fasle") is False
    assert _coerce_bool("  false  ") is False

def test_parse_roles_freetext_is_real_bool_with_string_input():
    """Test that freetext field coerces string inputs to real bool."""
    raw_with_strings = {
        "roles": {
            "admin": {"freetext": "true", "commands": ["*"]},
            "restricted": {"freetext": "false", "commands": ["/report"]},
        },
        "users": {"admin@x.com": "admin"},
        "default_role": "restricted",
    }
    cfg = parse_roles(raw_with_strings)
    # Check that the string values were coerced to real bools
    assert cfg.roles["admin"].freetext is True
    assert cfg.roles["restricted"].freetext is False
    assert isinstance(cfg.roles["admin"].freetext, bool)
    assert isinstance(cfg.roles["restricted"].freetext, bool)
