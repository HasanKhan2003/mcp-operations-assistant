"""End-to-end protocol tests: the real server as a separate process, raw JSON-RPC over stdin/stdout.

This is how MCP clients such as Claude Desktop and the web host run the server. These tests use no
MCP client library, so they check the bytes on the wire rather than what a library makes of them.
"""

import json
import os
import queue
import subprocess
import sys
import threading

import pytest

TIMEOUT = 15


class StdioPeer:
    """Starts ``python -m hr_mcp.server`` and exchanges newline-delimited JSON-RPC with it."""

    def __init__(self, db_path):
        env = {**os.environ, "HR_DB_PATH": str(db_path)}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hr_mcp.server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        self.raw_lines: list[bytes] = []
        self._lines: queue.Queue[bytes] = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()
        self._next_id = 100

    def _pump(self):
        for line in self.proc.stdout:
            self.raw_lines.append(line)
            self._lines.put(line)

    def send_raw(self, text: str):
        self.proc.stdin.write(text.encode() + b"\n")
        self.proc.stdin.flush()

    def send(self, message: dict):
        self.send_raw(json.dumps(message))

    def receive(self) -> dict:
        try:
            return json.loads(self._lines.get(timeout=TIMEOUT))
        except queue.Empty:
            raise AssertionError("no response from server") from None

    def request(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        response = self.receive()
        assert response["id"] == self._next_id
        return response

    def initialize(self, version="2025-11-25") -> dict:
        response = self.request(
            "initialize",
            {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "pytest", "version": "1"}},
        )
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return response

    def call_tool(self, name: str, arguments: dict) -> dict:
        return self.request("tools/call", {"name": name, "arguments": arguments})["result"]

    def close(self) -> int:
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                return self.proc.wait(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                raise
        return self.proc.returncode


@pytest.fixture
def peer(writable_db):
    p = StdioPeer(writable_db)
    p.initialize()
    yield p
    p.close()


def test_handshake(writable_db):
    p = StdioPeer(writable_db)
    result = p.initialize()["result"]
    p.close()
    assert result["protocolVersion"] == "2025-11-25"
    assert result["serverInfo"]["name"] == "hr-records"
    assert {"tools", "resources", "prompts"} <= set(result["capabilities"])
    assert "2002-08-01" in result["instructions"]


def test_unsupported_protocol_version_gets_the_servers_version(writable_db):
    p = StdioPeer(writable_db)
    result = p.initialize(version="1999-01-01")["result"]
    p.close()
    assert result["protocolVersion"] == "2025-11-25"


def test_everything_is_listed(peer):
    tools = peer.request("tools/list")["result"]["tools"]
    assert len(tools) == 9
    assert sum(1 for t in tools if t["annotations"]["readOnlyHint"]) == 8
    assert len(peer.request("resources/list")["result"]["resources"]) == 3
    assert len(peer.request("resources/templates/list")["result"]["resourceTemplates"]) == 1
    assert len(peer.request("prompts/list")["result"]["prompts"]) == 3


def test_tool_call_returns_text_and_structured_content(peer):
    result = peer.call_tool("get_employee", {"emp_no": 10001})
    assert result["isError"] is False
    assert result["structuredContent"]["current_dept_no"] == "d004"
    assert json.loads(result["content"][0]["text"])["emp_no"] == 10001


def test_refused_tool_call_is_a_result_not_a_protocol_error(peer):
    result = peer.call_tool("get_employee", {"emp_no": 424242})
    assert result["isError"] is True
    assert "Not found" in result["content"][0]["text"]


def test_transfer_preview_and_confirm_over_stdio(peer, writable_db):
    args = {"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2002-08-01"}
    preview = peer.call_tool("transfer_employee", args)["structuredContent"]
    applied = peer.call_tool("transfer_employee", {**args, "confirm_token": preview["confirm_token"]})
    assert applied["structuredContent"]["status"] == "applied"
    log = json.loads(peer.request("resources/read", {"uri": "hr://audit-log"})["result"]["contents"][0]["text"])
    assert log["total_changes"] == 1


def test_token_does_not_survive_a_server_restart(writable_db):
    args = {"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2002-08-01"}
    first = StdioPeer(writable_db)
    first.initialize()
    token = first.call_tool("transfer_employee", args)["structuredContent"]["confirm_token"]
    first.close()
    second = StdioPeer(writable_db)
    second.initialize()
    result = second.call_tool("transfer_employee", {**args, "confirm_token": token})
    second.close()
    assert result["isError"] is True and "does not match" in result["content"][0]["text"]


@pytest.mark.parametrize(
    ("raw", "code", "reply_id"),
    [
        ("{this is not json", -32700, None),
        ('{"id": 7, "method": "ping"}', -32600, 7),  # missing "jsonrpc": "2.0"
        ('[{"jsonrpc": "2.0", "id": 8, "method": "ping"}]', -32600, None),  # batches are not part of MCP
        ('"just a string"', -32600, None),
        ('{"jsonrpc": "2.0", "id": 9, "method": "no/such/method"}', -32601, 9),
        ('{"jsonrpc": "2.0", "id": 10, "method": "tools/call"}', -32602, 10),  # params missing
        ('{"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": 42}}', -32602, 11),
    ],
)
def test_broken_messages_get_an_error_and_the_server_keeps_going(peer, raw, code, reply_id):
    peer.send_raw(raw)
    reply = peer.receive()
    assert reply["error"]["code"] == code
    assert reply["id"] == reply_id
    assert peer.request("ping")["result"] == {}  # still serving


def test_notifications_get_no_reply(peer):
    peer.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert peer.request("ping")["result"] == {}  # the next line is the ping reply, not a reply to the notification


def test_unknown_resource_is_a_protocol_error(peer):
    reply = peer.request("resources/read", {"uri": "hr://departments/d099"})
    assert reply["error"]["code"] == -32602 and "d099" in reply["error"]["message"]


def test_stdout_carries_only_json_rpc(peer):
    peer.call_tool("list_departments", {})
    peer.send_raw("{broken")
    peer.receive()
    peer.request("ping")
    assert peer.raw_lines
    for line in peer.raw_lines:
        assert line.endswith(b"\n") and not line.endswith(b"\r\n")
        assert json.loads(line)["jsonrpc"] == "2.0"


def test_server_exits_cleanly_when_stdin_closes(writable_db):
    p = StdioPeer(writable_db)
    p.initialize()
    assert p.close() == 0


def test_missing_database_exits_with_a_clear_message(tmp_path):
    p = StdioPeer(tmp_path / "nowhere.db")
    code = p.proc.wait(timeout=TIMEOUT)
    assert code == 1
    assert b"Database not found" in p.proc.stderr.read()
