"""Concurrency-cap function policy: bound concurrent in-flight turns globally."""
from __future__ import annotations

import asyncio
from typing import Any, Callable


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
                return {"result": "ALLOW"}
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=self._queue_wait)
        except asyncio.TimeoutError:
            return {"result": "DENY",
                    "reason": "Busy — a generation is already running. Retry shortly."}
        async with self._lock:
            self._held[key] = self._time()
        return {"result": "ALLOW"}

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
            return {"result": "ALLOW"}
        return {"result": "ALLOW"}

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
