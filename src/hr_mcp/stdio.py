"""Stdio transport that answers unreadable messages instead of dropping them.

The SDK's stdio transport drops a line it cannot parse as a JSON-RPC message and sends no reply,
so a client that sent broken JSON is left waiting. JSON-RPC 2.0 asks for an error response:

* -32700 Parse error      the line is not JSON
* -32600 Invalid Request  the line is JSON but not a JSON-RPC message (no "jsonrpc": "2.0",
                          no method, a batch array: MCP removed batching in 2025-06-18)

This module checks each line before the SDK sees it, writes those error responses itself, and
passes every valid line through unchanged. The rest of the protocol is the SDK's.
"""

from __future__ import annotations

import json
import sys
from io import TextIOWrapper
from typing import Any

import anyio
import mcp_types
from mcp.server import MCPServer
from mcp.server.stdio import stdio_server

PARSE_ERROR = -32700
INVALID_REQUEST = -32600


def check_line(line: str) -> dict[str, Any] | None:
    """Return the JSON-RPC error response for a line that is not a valid message, else None."""
    try:
        data = json.loads(line)
    except ValueError:
        return _error(None, PARSE_ERROR, "Parse error: the message is not valid JSON")
    try:
        mcp_types.jsonrpc_message_adapter.validate_json(line, by_name=False)
    except Exception:
        request_id = data.get("id") if isinstance(data, dict) else None
        if not isinstance(request_id, (str, int)) or isinstance(request_id, bool):
            request_id = None
        reason = (
            "batches are not supported" if isinstance(data, list) else "not a JSON-RPC 2.0 request, response or notification"
        )
        return _error(request_id, INVALID_REQUEST, f"Invalid Request: {reason}")
    return None


def _error(request_id, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class _LockedWriter:
    """Serialises writes from the SDK's writer and from the line checker onto one stdout."""

    def __init__(self, stream: anyio.AsyncFile[str]):
        self._stream = stream
        self._lock = anyio.Lock()

    async def write(self, text: str) -> None:
        async with self._lock:
            await self._stream.write(text)

    async def flush(self) -> None:
        async with self._lock:
            await self._stream.flush()


class _CheckedLines:
    """Async iterator over stdin lines that answers invalid ones and yields only valid messages."""

    def __init__(self, source: anyio.AsyncFile[str], out: _LockedWriter):
        self._source = source
        self._out = out

    def __aiter__(self):
        return self._lines()

    async def _lines(self):
        async for line in self._source:
            if not line.strip():
                continue
            error = check_line(line)
            if error is None:
                yield line
                continue
            print(f"hr-mcp: refused message: {error['error']['message']}", file=sys.stderr)
            await self._out.write(json.dumps(error) + "\n")
            await self._out.flush()


async def serve_stdio(server: MCPServer) -> None:
    # newline="\n": write bare LF on Windows too, so every message is exactly one line.
    stdin = anyio.wrap_file(TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace"))
    stdout = _LockedWriter(anyio.wrap_file(TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n")))
    async with stdio_server(stdin=_CheckedLines(stdin, stdout), stdout=stdout) as (read_stream, write_stream):
        lowlevel = server._lowlevel_server  # the same object MCPServer.run("stdio") uses
        await lowlevel.run(read_stream, write_stream, lowlevel.create_initialization_options())
