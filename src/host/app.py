"""The web host: a FastAPI backend that starts the MCP server and serves the page.

Routes:
  GET  /                the page (src/host/static/index.html)
  GET  /api/server      server details, tools, resources, resource templates, prompts, model name
  POST /api/ask         {"question": "..."} -> answer, steps, model calls, or a pending approval
  POST /api/approve     {"approval_id": "...", "approve": true|false} -> continues the paused question
  GET  /api/resource    ?uri=... reads a resource through the MCP server
  POST /api/prompt      {"name": "...", "arguments": {...}} gets a prompt from the MCP server
  GET  /api/log         protocol log entries (optionally ?after=<seq>)
  WS   /ws/log          the log: everything so far, then each new entry as it happens
  GET  /api/health      whether the MCP server is running and an LLM key is set
  GET/POST /login       only when ACCESS_PASSWORD is set: the sign-in page (see access.py)

Start it with ``uv run hr-host``.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from host.access import protect, websocket_allowed
from host.agent import Agent
from host.config import Settings
from host.llm import Llm, OpenAICompatibleLlm
from host.mcp_client import McpError, McpStdioClient
from host.protocol_log import ProtocolLog

STATIC_DIR = Path(__file__).parent / "static"


class Utf8JSONResponse(JSONResponse):
    """JSON with the charset stated, so clients such as Windows PowerShell 5 decode it as UTF-8."""

    media_type = "application/json; charset=utf-8"


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class PromptRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    arguments: dict[str, str] = Field(default_factory=dict)


class ApproveRequest(BaseModel):
    approval_id: str = Field(min_length=1, max_length=64)
    approve: bool


class HostState:
    def __init__(self, settings: Settings, log: ProtocolLog, mcp: McpStdioClient, llm: Llm):
        self.settings, self.log, self.mcp, self.llm = settings, log, mcp, llm
        self.agent: Agent | None = None
        self.catalog: dict[str, Any] = {}
        # One question at a time: keeps the protocol log readable and stays inside the model's rate limits.
        self.busy = asyncio.Lock()

    async def connect(self) -> None:
        await self.mcp.start()
        tools = await self.mcp.list_tools()
        self.catalog = {
            "server_info": self.mcp.server_info,
            "protocol_version": self.mcp.protocol_version,
            "instructions": self.mcp.instructions,
            "tools": tools,
            "resources": await self.mcp.list_resources(),
            "resource_templates": await self.mcp.list_resource_templates(),
            "prompts": await self.mcp.list_prompts(),
            "model": self.llm.model,
        }
        self.agent = Agent(
            self.mcp,
            self.llm,
            tools,
            max_steps=self.settings.max_steps,
            max_tool_result_chars=self.settings.max_tool_result_chars,
        )


def create_app(
    settings: Settings | None = None,
    llm_factory: Callable[[Settings, ProtocolLog], Llm] | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    log = ProtocolLog()
    llm = (llm_factory or _default_llm)(settings, log)
    state = HostState(settings, log, McpStdioClient.for_hr_server(str(settings.db_path), log), llm)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await state.connect()
        yield
        await state.mcp.close()

    app = FastAPI(title="HR MCP host", lifespan=lifespan, default_response_class=Utf8JSONResponse)
    app.state.host = state
    if settings.access_password:
        protect(app, settings.access_password)

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"mcp_server_running": state.mcp.alive, "llm_key_set": bool(settings.llm_api_key)}

    @app.get("/api/server")
    async def server() -> dict[str, Any]:
        return state.catalog

    @app.post("/api/ask")
    async def ask(body: AskRequest) -> dict[str, Any]:
        if not state.mcp.alive:
            raise HTTPException(503, "The MCP server is not running. Restart the host.")
        if state.busy.locked():
            raise HTTPException(409, "Another question is being answered. Wait for it to finish.")
        async with state.busy:
            state.log.add("host", "info", {"event": "question", "text": body.question})
            result = await state.agent.ask(body.question.strip())
            state.log.add("host", "info", {"event": "result", "status": result.status, "model_calls": result.model_calls})
            return result.to_dict()

    @app.post("/api/approve")
    async def approve(body: ApproveRequest) -> dict[str, Any]:
        if state.busy.locked():
            raise HTTPException(409, "Another question is being answered. Wait for it to finish.")
        async with state.busy:
            state.log.add("host", "info", {"event": "approved" if body.approve else "rejected", "id": body.approval_id})
            result = await state.agent.decide(body.approval_id, body.approve)
            return result.to_dict()

    @app.get("/api/resource")
    async def resource(uri: str) -> dict[str, Any]:
        """Read a resource through the MCP server (the request appears in the protocol log)."""
        try:
            result = await state.mcp.read_resource(uri)
        except McpError as exc:
            raise HTTPException(400, exc.message) from None
        return result

    @app.post("/api/prompt")
    async def prompt(body: PromptRequest) -> dict[str, Any]:
        """Get a prompt from the MCP server with the given arguments."""
        try:
            return await state.mcp.get_prompt(body.name, body.arguments)
        except McpError as exc:
            raise HTTPException(400, exc.message) from None

    @app.get("/api/log")
    async def get_log(after: int = 0) -> list[dict[str, Any]]:
        return state.log.entries(after)

    @app.websocket("/ws/log")
    async def ws_log(ws: WebSocket) -> None:
        if not websocket_allowed(app, ws):
            await ws.close(code=1008)  # policy violation: not signed in
            return
        await ws.accept()
        queue = state.log.subscribe()
        try:
            for entry in state.log.entries():
                await ws.send_json(entry)
            while True:
                await ws.send_json(await queue.get())
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # recorded so a dropped live log can be diagnosed from the log itself
            state.log.add("host", "info", {"event": "log stream closed", "error": f"{type(exc).__name__}: {exc}"})
        finally:
            state.log.unsubscribe(queue)

    @app.get("/")
    async def index():
        page = STATIC_DIR / "index.html"
        if not page.exists():
            return JSONResponse({"detail": "The page is not built yet; the API is under /api."})
        return FileResponse(page)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def _default_llm(settings: Settings, log: ProtocolLog) -> Llm:
    return OpenAICompatibleLlm(settings.llm_api_key, settings.llm_base_url, settings.llm_model, log)


def main() -> None:
    settings = Settings.from_env()
    if not settings.db_path.exists():
        raise SystemExit(f"Database not found at {settings.db_path}. Build it with: uv run hr-build-db")
    print(f"HR MCP host on http://{settings.host}:{settings.port}  (model: {settings.llm_model})")
    log_level = os.environ.get("HOST_LOG_LEVEL", "warning")
    # Idle connections stay open 75 s (uvicorn's default is 5 s). With 5 s, a client that pauses about
    # 5 s between requests can send on a connection at the moment the server closes it, and Windows
    # reports that as "connection aborted" (WinError 10053/10054). The evaluation runner hit exactly that.
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level=log_level,
                timeout_keep_alive=75)


if __name__ == "__main__":
    main()
