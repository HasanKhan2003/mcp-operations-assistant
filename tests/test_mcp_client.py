"""The host's hand-written stdio client, against the real server process and the fixture database."""

import asyncio

import pytest

from host.mcp_client import McpError, McpStdioClient, ServerClosed
from host.protocol_log import ProtocolLog


@pytest.fixture
async def client(writable_db):
    log = ProtocolLog()
    c = McpStdioClient.for_hr_server(writable_db, log, timeout=20)
    await c.start()
    yield c
    await c.close()


def mcp_messages(log, direction):
    return [e["message"] for e in log.entries() if e["channel"] == "mcp" and e["direction"] == direction]


async def test_handshake_records_server_details(client):
    assert client.protocol_version == "2025-11-25"
    assert client.server_info["name"] == "hr-records"
    assert "tools" in client.capabilities
    assert "2002-08-01" in client.instructions


async def test_lists(client):
    assert len(await client.list_tools()) == 9
    assert {r["uri"] for r in await client.list_resources()} == {"hr://schema", "hr://codebook", "hr://audit-log"}
    assert len(await client.list_resource_templates()) == 1
    assert len(await client.list_prompts()) == 3


async def test_call_read_and_prompt(client):
    result = await client.call_tool("get_employee", {"emp_no": 10001})
    assert result["structuredContent"]["current_dept_no"] == "d004"
    codebook = await client.read_resource("hr://codebook")
    assert "2002-08-01" in codebook["contents"][0]["text"]
    prompt = await client.get_prompt("employee_profile_review", {"emp_no": "10001"})
    assert "get_employee" in prompt["messages"][0]["content"]["text"]


async def test_tool_refusal_is_a_result(client):
    result = await client.call_tool("get_employee", {"emp_no": 1})
    assert result["isError"] is True


async def test_protocol_error_raises_mcp_error(client):
    with pytest.raises(McpError) as exc:
        await client.read_resource("hr://departments/d099")
    assert exc.value.code == -32602


async def test_every_message_is_logged_in_both_directions(client):
    await client.call_tool("list_departments", {})
    sent = mcp_messages(client.log, "out")
    received = mcp_messages(client.log, "in")
    assert [m.get("method") for m in sent[:3]] == ["initialize", "notifications/initialized", "tools/call"]
    request_ids = [m["id"] for m in sent if "id" in m]
    assert request_ids == [m["id"] for m in received if "id" in m]  # each request answered, in order
    seqs = [e["seq"] for e in client.log.entries()]
    assert seqs == sorted(seqs)


async def test_log_subscribers_receive_live_entries(client):
    queue = client.log.subscribe()
    await client.ping()
    entries = [queue.get_nowait() for _ in range(queue.qsize())]
    assert [(e["direction"], e["message"].get("method")) for e in entries if e["channel"] == "mcp"] == [
        ("out", "ping"),
        ("in", None),
    ]


async def test_concurrent_requests_are_matched_by_id(client):
    results = await asyncio.gather(*(client.call_tool("get_employee", {"emp_no": n}) for n in (10001, 10002, 10003)))
    assert [r["structuredContent"]["emp_no"] for r in results] == [10001, 10002, 10003]


async def test_requests_after_close_fail_cleanly(writable_db):
    c = McpStdioClient.for_hr_server(writable_db, ProtocolLog(), timeout=20)
    await c.start()
    await c.close()
    assert not c.alive
    with pytest.raises(ServerClosed):
        await c.ping()


async def test_server_that_dies_fails_pending_requests(tmp_path):
    log = ProtocolLog()
    c = McpStdioClient.for_hr_server(tmp_path / "missing.db", log, timeout=20)
    with pytest.raises(ServerClosed):
        await c.start()
    await asyncio.sleep(0.2)  # the stderr reader thread may finish just after the exit is seen
    stderr = [e["message"] for e in log.entries() if e["direction"] == "stderr"]
    assert any("Database not found" in line for line in stderr)
