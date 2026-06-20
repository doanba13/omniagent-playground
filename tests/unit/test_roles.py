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
