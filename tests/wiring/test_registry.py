import pytest

registry = pytest.importorskip("omnigent.policies.registry")

def test_custom_handlers_register_and_are_allowlisted():
    registry.load_registry(extra_modules=["omniagents_gate.roles", "omniagents_gate.concurrency"])
    assert registry.is_registered_handler("omniagents_gate.roles.role_gate")
    assert registry.is_registered_handler("omniagents_gate.concurrency.concurrency_gate")
