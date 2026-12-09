"""A minimal MCP client over stdio, written directly against the JSON-RPC wire format.

The host uses this instead of the SDK's client so that it sees, and can log, every message exactly
as it is sent and received. What it does:

1. Starts the server as a child process (``python -m hr_mcp.server``).
2. Writes one JSON object per line to the server's stdin; reads one per line from its stdout.
3. Matches each response to its request by ``id``. Requests are numbered 1, 2, 3, ...
4. Handshake: ``initialize`` (protocol version, client info) -> response with the server's version,
   capabilities and instructions -> ``notifications/initialized``.
5. Answers requests the server sends to the client: ``ping`` with an empty result, anything else
   with -32601 Method not found (this client offers no sampling, roots or elicitation).

The child process is driven by plain threads rather than asyncio subprocesses, because on Windows
asyncio subprocesses only work with the Proactor event loop and some servers (uvicorn with reload)
run the Selector loop.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import subprocess
import sys
import threading
from typing import Any

from host.protocol_log import ProtocolLog

PROTOCOL_VERSION = "2025-11-25"
CLIENT_INFO = {"name": "hr-web-host", "version": "0.1.0"}


class McpError(Exception):
    """A JSON-RPC error response from the server."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(f"{message} (code {code})")
        self.code, self.message, self.data = code, message, data


class ServerClosed(ConnectionError):
    """The server process is not running."""


class McpStdioClient:
    def __init__(self, command: list[str], log: ProtocolLog, env: dict[str, str] | None = None, timeout: float = 60):
        self.command = command
        self.log = log
        self.env = env
        self.timeout = timeout
        self.server_info: dict[str, Any] = {}
        self.capabilities: dict[str, Any] = {}
        self.instructions: str = ""
        self.protocol_version: str = ""
        self._proc: subprocess.Popen | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._write_lock = threading.Lock()

    # --- process ------------------------------------------------------------------------------

    @classmethod
    def for_hr_server(cls, db_path: str, log: ProtocolLog, timeout: float = 60) -> McpStdioClient:
        env = {**os.environ, "HR_DB_PATH": str(db_path), "PYTHONUNBUFFERED": "1"}
        return cls([sys.executable, "-m", "hr_mcp.server"], log, env=env, timeout=timeout)

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    async def start(self) -> dict[str, Any]:
        """Start the server process and run the initialize handshake. Returns the initialize result."""
        self._loop = asyncio.get_running_loop()
        self._proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.env,
        )
        self.log.add("host", "info", {"event": "server started", "command": self.command, "pid": self._proc.pid})
        threading.Thread(target=self._read_stdout, daemon=True, name="mcp-stdout").start()
        threading.Thread(target=self._read_stderr, daemon=True, name="mcp-stderr").start()

        result = await self.request(
            "initialize",
            {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO},
        )
        self.protocol_version = result.get("protocolVersion", "")
        self.server_info = result.get("serverInfo", {})
        self.capabilities = result.get("capabilities", {})
        self.instructions = result.get("instructions", "") or ""
        await self.notify("notifications/initialized")
        return result

    async def close(self) -> None:
        if self._proc is None:
            return
        proc, self._proc = self._proc, None
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            await asyncio.to_thread(proc.wait, 10)
        except subprocess.TimeoutExpired:
            proc.kill()
        self.log.add("host", "info", {"event": "server stopped", "exit_code": proc.returncode})
        self._fail_pending(ServerClosed("the MCP server stopped"))

    # --- wire ---------------------------------------------------------------------------------

    def _write(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            raise ServerClosed("the MCP server is not running")
        line = json.dumps(message, separators=(",", ":")) + "\n"
        try:
            with self._write_lock:
                proc.stdin.write(line.encode())
                proc.stdin.flush()
        except OSError as exc:  # the pipe closed: the process has exited or is exiting
            raise ServerClosed("the MCP server is not running") from exc
        self.log.add("mcp", "out", message)

    def _read_stdout(self) -> None:
        proc = self._proc
        for raw in proc.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                self._threadsafe(self.log.add, "mcp", "stderr", f"unparseable line on stdout: {raw[:200]!r}")
                continue
            self._threadsafe(self._dispatch, message)
        self._threadsafe(self._on_exit, proc)

    def _read_stderr(self) -> None:
        proc = self._proc
        for raw in proc.stderr:
            self._threadsafe(self.log.add, "mcp", "stderr", raw.decode("utf-8", "replace").rstrip())

    def _threadsafe(self, fn, *args) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(fn, *args)

    def _dispatch(self, message: dict[str, Any]) -> None:
        self.log.add("mcp", "in", message)
        if "method" in message:
            if "id" in message:  # a request from the server to the client
                if message["method"] == "ping":
                    reply = {"jsonrpc": "2.0", "id": message["id"], "result": {}}
                else:
                    reply = {
                        "jsonrpc": "2.0",
                        "id": message["id"],
                        "error": {"code": -32601, "message": f"Method not found: {message['method']}"},
                    }
                try:
                    self._write(reply)
                except ServerClosed:
                    pass
            return  # notifications need no action beyond logging
        future = self._pending.pop(message.get("id"), None)
        if future is None or future.done():
            return
        if "error" in message:
            err = message["error"]
            future.set_exception(McpError(err.get("code", 0), err.get("message", ""), err.get("data")))
        else:
            future.set_result(message.get("result", {}))

    def _on_exit(self, proc: subprocess.Popen) -> None:
        if self._proc is proc:  # exited on its own, not through close()
            self.log.add("host", "info", {"event": "server exited", "exit_code": proc.poll()})
        self._fail_pending(ServerClosed("the MCP server exited"))

    def _fail_pending(self, exc: Exception) -> None:
        pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(exc)

    # --- JSON-RPC -----------------------------------------------------------------------------

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        request_id = next(self._ids)
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            self._write(message)
            return await asyncio.wait_for(future, self.timeout)
        except TimeoutError:
            raise TimeoutError(f"no reply to {method} within {self.timeout} s") from None
        finally:
            self._pending.pop(request_id, None)

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._write(message)

    # --- MCP methods --------------------------------------------------------------------------

    async def _list_all(self, method: str, key: str) -> list[dict[str, Any]]:
        """Follow nextCursor until the server has returned every item."""
        items, cursor = [], None
        while True:
            result = await self.request(method, {"cursor": cursor} if cursor else None)
            items += result.get(key, [])
            cursor = result.get("nextCursor")
            if not cursor:
                return items

    async def list_tools(self) -> list[dict[str, Any]]:
        return await self._list_all("tools/list", "tools")

    async def list_resources(self) -> list[dict[str, Any]]:
        return await self._list_all("resources/list", "resources")

    async def list_resource_templates(self) -> list[dict[str, Any]]:
        return await self._list_all("resources/templates/list", "resourceTemplates")

    async def list_prompts(self) -> list[dict[str, Any]]:
        return await self._list_all("prompts/list", "prompts")

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self.request("tools/call", {"name": name, "arguments": arguments})

    async def read_resource(self, uri: str) -> dict[str, Any]:
        return await self.request("resources/read", {"uri": uri})

    async def get_prompt(self, name: str, arguments: dict[str, str] | None = None) -> dict[str, Any]:
        return await self.request("prompts/get", {"name": name, "arguments": arguments or {}})

    async def ping(self) -> None:
        await self.request("ping")
