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
