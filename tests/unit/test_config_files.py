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
