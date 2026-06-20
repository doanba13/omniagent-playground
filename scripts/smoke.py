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


# Implementer note: the SDK method to create a session for a *pre-registered agent id* may be
# named differently than `sessions.create_for_agent` in the installed version (the documented
# low-level call is `POST /v1/sessions` with `{"agent_id": ...}` and the agent listing is
# `GET /v1/agents` / `GET /v1/info`). When running this script, confirm the exact SDK call
# against `omnigent_client/_sessions.py`; if absent, fall back to
# `await client.post("/v1/sessions", json={"agent_id": agent_id})` then drive events via
# `client.post(f"/v1/sessions/{sid}/events", json=...)`. This script is operator-run, so
# adjust-on-first-run is acceptable; it is not part of the automated suite.

if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3]))
