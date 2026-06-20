import pytest
from pathlib import Path

omnigent_spec = pytest.importorskip("omnigent.spec")

def test_assistant_bundle_loads_with_expected_wiring(monkeypatch):
    monkeypatch.setenv("HIGGSFIELD_TOKEN", "dummy-token-for-test")
    spec = omnigent_spec.load(Path("agents/assistant"))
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
