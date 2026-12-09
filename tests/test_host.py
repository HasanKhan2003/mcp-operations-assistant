"""The web host's API and agent loop, with a scripted stand-in for the language model.

The real MCP server runs as a child process against a copy of the fixture database. Only the model
is replaced, so these tests never call Groq and always give the same result.
"""

import json
import sqlite3
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from host.agent import mcp_tools_to_functions
from host.app import create_app
from host.config import Settings
from host.llm import LlmReply, LlmUnavailable, OpenAICompatibleLlm, ToolCall, parse_wait
from host.protocol_log import ProtocolLog


class ScriptedLlm:
    """Plays back replies in order. A reply may be a function of the messages so far."""

    model = "scripted"

    def __init__(self, script: list[LlmReply | Callable[[list], LlmReply] | Exception]):
        self.script = list(script)
        self.calls = 0
        self.seen: list[list[dict]] = []

    async def complete(self, messages, tools):
        self.calls += 1
        self.seen.append([dict(m) for m in messages])
        if not self.script:
            raise AssertionError("the agent called the model more often than the script expects")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item(messages) if callable(item) else item


def tool(name, args, call_id="c1"):
    return LlmReply(content=None, tool_calls=[ToolCall(call_id, name, json.dumps(args))])


def text(answer):
    return LlmReply(content=answer)


def last_tool_result(messages) -> str:
    return next(m["content"] for m in reversed(messages) if m["role"] == "tool")


def make_client(db, script, max_steps=4):
    llm = ScriptedLlm(script)
    settings = Settings(llm_api_key="test", llm_base_url="http://unused", llm_model="scripted", db_path=db,
                        max_steps=max_steps)
    app = create_app(settings, llm_factory=lambda s, log: llm)
    return TestClient(app), llm


def department_of(db, emp_no):
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT dept_no FROM dept_emp WHERE emp_no = ? AND to_date = '9999-01-01'",
                            (emp_no,)).fetchone()[0]


MOVE = {"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2002-08-01"}


def confirm_from_preview(messages):
    preview = json.loads(last_tool_result(messages))
    return tool("transfer_employee", {**MOVE, "confirm_token": preview["confirm_token"]}, "c2")


# --- catalogue and health -----------------------------------------------------------------------


def test_server_catalogue(writable_db):
    client, _ = make_client(writable_db, [])
    with client:
        data = client.get("/api/server").json()
        assert len(data["tools"]) == 9 and len(data["prompts"]) == 3 and len(data["resources"]) == 3
        assert data["protocol_version"] == "2025-11-25" and data["model"] == "scripted"
        assert client.get("/api/health").json() == {"mcp_server_running": True, "llm_key_set": True}


# --- answering ----------------------------------------------------------------------------------


def test_question_answered_with_a_tool(writable_db):
    client, llm = make_client(writable_db, [tool("get_employee", {"emp_no": 10001}), text("Georgi is in Production.")])
    with client:
        result = client.post("/api/ask", json={"question": "Where does 10001 work?"}).json()
    assert result["status"] == "answered" and result["answer"] == "Georgi is in Production."
    assert result["model_calls"] == 2
    assert [s["tool"] for s in result["steps"]] == ["get_employee"]
    assert "Facello" in last_tool_result(llm.seen[1])  # the model got the real tool result
    assert "2002-08-01" in llm.seen[0][0]["content"]  # the server's instructions are in the system prompt


def test_tool_errors_are_passed_back_to_the_model(writable_db):
    client, llm = make_client(writable_db, [tool("get_employee", {"emp_no": 1}), text("No such employee.")])
    with client:
        result = client.post("/api/ask", json={"question": "Who is employee 1?"}).json()
    assert result["steps"][0]["is_error"] is True
    assert last_tool_result(llm.seen[1]).startswith("ERROR: ")


def test_malformed_tool_arguments_are_reported_to_the_model(writable_db):
    bad = LlmReply(content=None, tool_calls=[ToolCall("c1", "get_employee", "{emp_no: 10001")])
    client, llm = make_client(writable_db, [bad, text("Sorry.")])
    with client:
        client.post("/api/ask", json={"question": "x"})
    assert "not a valid JSON object" in last_tool_result(llm.seen[1])


def test_model_that_never_answers_is_stopped(writable_db):
    client, _ = make_client(writable_db, [tool("list_departments", {}, f"c{i}") for i in range(3)], max_steps=3)
    with client:
        result = client.post("/api/ask", json={"question": "loop"}).json()
    assert result["status"] == "failed" and "No answer after 3 model calls" in result["error"]


def test_model_unavailable_is_reported(writable_db):
    client, _ = make_client(writable_db, [LlmUnavailable("The model's rate limit was reached; try again in 30 s.")])
    with client:
        result = client.post("/api/ask", json={"question": "x"}).json()
    assert result["status"] == "failed" and "rate limit" in result["error"]


@pytest.mark.parametrize("body", [{"question": ""}, {"question": "x" * 2001}, {}])
def test_bad_questions_are_rejected(writable_db, body):
    client, _ = make_client(writable_db, [])
    with client:
        assert client.post("/api/ask", json=body).status_code == 422


# --- writes need a person -----------------------------------------------------------------------


def test_transfer_waits_for_approval_then_applies(writable_db):
    client, llm = make_client(
        writable_db, [tool("transfer_employee", MOVE), confirm_from_preview, text("Transferred to Marketing.")]
    )
    with client:
        paused = client.post("/api/ask", json={"question": "Move 10001 to Marketing"}).json()
        assert paused["status"] == "needs_approval"
        approval = paused["approval"]
        assert approval["arguments"] == MOVE  # the token is not shown
        assert approval["preview"]["status"] == "preview" and approval["preview"]["to_dept_no"] == "d001"
        assert department_of(writable_db, 10001) == "d004"  # nothing saved yet

        done = client.post("/api/approve", json={"approval_id": approval["id"], "approve": True}).json()
    assert done["status"] == "answered" and done["answer"] == "Transferred to Marketing."
    assert department_of(writable_db, 10001) == "d001"
    assert json.loads(last_tool_result(llm.seen[2]))["status"] == "applied"


def test_rejected_transfer_is_not_applied(writable_db):
    client, llm = make_client(
        writable_db, [tool("transfer_employee", MOVE), confirm_from_preview, text("The transfer was not made.")]
    )
    with client:
        paused = client.post("/api/ask", json={"question": "Move 10001 to Marketing"}).json()
        done = client.post("/api/approve", json={"approval_id": paused["approval"]["id"], "approve": False}).json()
    assert done["status"] == "answered"
    assert department_of(writable_db, 10001) == "d004"
    assert "REJECTED" in last_tool_result(llm.seen[2])


def test_approval_can_be_used_once(writable_db):
    client, _ = make_client(writable_db, [tool("transfer_employee", MOVE), confirm_from_preview, text("Done.")])
    with client:
        paused = client.post("/api/ask", json={"question": "Move"}).json()
        approval_id = paused["approval"]["id"]
        client.post("/api/approve", json={"approval_id": approval_id, "approve": True})
        again = client.post("/api/approve", json={"approval_id": approval_id, "approve": True}).json()
    assert again["status"] == "failed" and "expired or was already decided" in again["error"]


def test_preview_left_unapplied_is_offered_for_approval(writable_db):
    """The model stops after the preview and asks in text; the host offers the approval itself."""
    client, llm = make_client(
        writable_db,
        [tool("transfer_employee", MOVE), text("If you approve, I will finalise the transfer."), text("Transferred.")],
    )
    with client:
        paused = client.post("/api/ask", json={"question": "Move 10001 to Marketing"}).json()
        assert paused["status"] == "needs_approval"
        assert paused["answer"].startswith("If you approve")
        assert paused["approval"]["arguments"] == MOVE
        assert department_of(writable_db, 10001) == "d004"
        done = client.post("/api/approve", json={"approval_id": paused["approval"]["id"], "approve": True}).json()
    assert done["status"] == "answered" and department_of(writable_db, 10001) == "d001"
    assert json.loads(last_tool_result(llm.seen[2]))["status"] == "applied"


def test_failed_preview_is_not_offered(writable_db):
    refused = {**MOVE, "to_dept_no": "d004"}  # already in d004: the server refuses the preview
    client, _ = make_client(writable_db, [tool("transfer_employee", refused), text("10001 is already there.")])
    with client:
        result = client.post("/api/ask", json={"question": "Move 10001 to Production"}).json()
    assert result["status"] == "answered" and result["approval"] is None


def test_applied_transfer_is_not_offered_again(writable_db):
    client, _ = make_client(writable_db, [tool("transfer_employee", MOVE), confirm_from_preview, text("Done.")])
    with client:
        paused = client.post("/api/ask", json={"question": "Move"}).json()
        done = client.post("/api/approve", json={"approval_id": paused["approval"]["id"], "approve": True}).json()
    assert done["status"] == "answered" and done["approval"] is None


# --- protocol log -------------------------------------------------------------------------------


def test_log_records_the_exchange(writable_db):
    client, _ = make_client(writable_db, [tool("get_employee", {"emp_no": 10001}), text("ok")])
    with client:
        client.post("/api/ask", json={"question": "x"})
        entries = client.get("/api/log").json()
        later = client.get(f"/api/log?after={entries[-2]['seq']}").json()
    methods = [(e["direction"], e["message"].get("method")) for e in entries if e["channel"] == "mcp"
               and isinstance(e["message"], dict)]
    assert ("out", "initialize") in methods and ("out", "tools/call") in methods
    assert len(later) == 1


def test_websocket_sends_backlog_and_live_entries(writable_db):
    client, _ = make_client(writable_db, [tool("list_departments", {}), text("ok")])
    with client, client.websocket_connect("/ws/log") as ws:
        first = ws.receive_json()
        assert first["seq"] == 1 and first["channel"] == "host"
        client.post("/api/ask", json={"question": "x"})
        total = len(client.get("/api/log").json())
        seen = [first] + [ws.receive_json() for _ in range(total - 1)]  # exactly what exists: never blocks
    assert [e["seq"] for e in seen] == list(range(1, total + 1))
    assert any(e["channel"] == "mcp" and e["message"].get("method") == "tools/call" for e in seen)


# --- pieces -------------------------------------------------------------------------------------


async def test_missing_api_key_gives_a_clear_error():
    llm = OpenAICompatibleLlm("", "http://unused", "m", ProtocolLog())
    with pytest.raises(LlmUnavailable, match="LLM_API_KEY is not set"):
        await llm.complete([{"role": "user", "content": "x"}], [])


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("12", 12), ("7.66s", 7.66), ("1m2.5s", 62.5), ("250ms", 0.25), ("2h", 7200), ("soon", None), ("1x", None)],
)
def test_retry_wait_parsing(value, seconds):
    result = parse_wait(value)
    assert result == pytest.approx(seconds) if seconds is not None else result is None


def test_tool_definitions_for_the_model():
    tools = [{"name": "t", "description": "d", "inputSchema": {"type": "object", "title": "tArguments",
              "properties": {"a": {"type": "integer", "title": "A"}}, "additionalProperties": False}}]
    [fn] = mcp_tools_to_functions(tools)
    assert fn == {"type": "function", "function": {"name": "t", "description": "d", "parameters": {
        "type": "object", "properties": {"a": {"type": "integer"}}, "additionalProperties": False}}}


def test_approved_step_replaces_the_waiting_placeholder(writable_db):
    client, _ = make_client(writable_db, [tool("transfer_employee", MOVE), confirm_from_preview, text("Done.")])
    with client:
        paused = client.post("/api/ask", json={"question": "Move"}).json()
        assert paused["steps"][-1]["result"] == "Waiting for approval"
        done = client.post("/api/approve", json={"approval_id": paused["approval"]["id"], "approve": True}).json()
    assert [s["result"] == "Waiting for approval" for s in done["steps"]] == [False, False]
    assert json.loads(done["steps"][-1]["result"])["status"] == "applied"


def test_page_resource_and_prompt_routes(writable_db):
    client, _ = make_client(writable_db, [])
    with client:
        page = client.get("/")
        assert page.status_code == 200 and "HR Records Assistant" in page.text
        assert client.get("/static/app.js").status_code == 200
        codebook = client.get("/api/resource", params={"uri": "hr://codebook"})
        assert "charset=utf-8" in codebook.headers["content-type"]
        assert "2002-08-01" in codebook.json()["contents"][0]["text"]
        assert client.get("/api/resource", params={"uri": "hr://departments/d099"}).status_code == 400
        prompt = client.post("/api/prompt", json={"name": "employee_profile_review", "arguments": {"emp_no": "10001"}})
        assert "get_employee" in prompt.json()["messages"][0]["content"]["text"]
        assert client.post("/api/prompt", json={"name": "employee_profile_review", "arguments": {}}).status_code == 400


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("61 386", "61,386"),
        ("1 234 567 people", "1,234,567 people"),
        ("2002‑08‑01", "2002-08-01"),
        ("as of 2002", "as of 2002"),
        ("12 345", "12 345"),  # an ordinary space is left alone
    ],
)
def test_answer_text_normalisation(raw, clean):
    from host.agent import normalise_text

    assert normalise_text(raw) == clean


# --- optional password (deployed host) ----------------------------------------------------------


def make_protected_client(db, password="s3cret"):
    settings = Settings(llm_api_key="test", llm_base_url="http://unused", llm_model="scripted", db_path=db,
                        access_password=password)
    return TestClient(create_app(settings, llm_factory=lambda s, log: ScriptedLlm([])))


def test_without_a_password_nothing_is_locked(writable_db):
    client, _ = make_client(writable_db, [])
    with client:
        assert client.get("/api/server").status_code == 200
        assert client.get("/login").status_code == 404  # no login page at all


def test_password_locks_pages_api_and_log(writable_db):
    with make_protected_client(writable_db) as client:
        page = client.get("/", follow_redirects=False)
        assert page.status_code == 303 and page.headers["location"] == "/login"
        assert client.get("/api/server").status_code == 401
        assert client.post("/api/ask", json={"question": "x"}).status_code == 401
        assert client.get("/static/app.js", follow_redirects=False).status_code == 303
        assert client.get("/api/health").status_code == 200  # left open for the platform's health check
        with pytest.raises(Exception):
            with client.websocket_connect("/ws/log") as ws:
                ws.receive_json()


def test_wrong_password_is_refused(writable_db):
    with make_protected_client(writable_db) as client:
        response = client.post("/login", data={"password": "guess"}, follow_redirects=False)
        assert response.status_code == 401 and "Wrong password" in response.text
        assert client.get("/api/server").status_code == 401


def test_right_password_unlocks_everything(writable_db):
    with make_protected_client(writable_db) as client:
        response = client.post("/login", data={"password": "s3cret"}, follow_redirects=False)
        assert response.status_code == 303 and "hr_access" in response.cookies
        assert "s3cret" not in response.headers["set-cookie"]  # the cookie is not the password
        assert client.get("/api/server").status_code == 200
        assert client.get("/").status_code == 200
        with client.websocket_connect("/ws/log") as ws:
            assert ws.receive_json()["seq"] == 1
