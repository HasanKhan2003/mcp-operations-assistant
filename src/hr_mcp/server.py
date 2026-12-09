"""The MCP server: registers the tools and runs over stdio.

Start it with ``uv run hr-mcp``. An MCP client normally starts it for you and
talks to it through stdin and stdout; stdout carries only JSON-RPC messages,
so logs go to stderr.
"""

from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path
from typing import Any

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS
from pydantic import ValidationError

from hr_mcp import __version__
from hr_mcp.db import Database, DatabaseMissing
from hr_mcp.prompts import register_prompts
from hr_mcp.resources import register_resources
from hr_mcp.stdio import serve_stdio
from hr_mcp.tools.read import register_read_tools
from hr_mcp.tools.reports import register_report_tools
from hr_mcp.tools.write import TokenSigner, register_write_tools

INSTRUCTIONS = """\
HR records for a company of 300,024 employees in 9 departments, 1985 to 2002.
- The data ends on 2002-08-01. Treat that date as "today"; tools default to it.
- "Current" means still employed on 2002-08-01. Former employees have a left_on date.
- Departments are identified by codes d001 to d009; list_departments gives the names.
- Search results are paged: when next_cursor is not null, more results exist.
- Salaries have no currency in the source data; report them as plain numbers.
- transfer_employee is the only tool that changes data. It returns a preview first; apply it only
  after the user has seen the preview and approved it.
"""


class HRServer(MCPServer):
    """MCPServer with stricter argument checking.

    The SDK drops unknown arguments silently, so a misspelt filter (``department``
    instead of ``dept_no``) would return unfiltered results that look correct.
    This server refuses unknown arguments and reports validation failures as one
    short line per field instead of the full pydantic text.
    """

    def finalize(self) -> None:
        """Close each tool's input schema to other arguments and tidy its description."""
        for tool in self._tool_manager.list_tools():
            tool.parameters["additionalProperties"] = False
            tool.description = inspect.cleandoc(tool.description)

    async def call_tool(self, name: str, arguments: dict[str, Any], context=None):
        tool = self._tool_manager.get_tool(name)
        if tool is not None:
            allowed = set(tool.parameters.get("properties", {}))
            unknown = sorted(set(arguments) - allowed)
            if unknown:
                raise ToolError(
                    f"Invalid request: unknown argument(s) {', '.join(unknown)} for {name}. "
                    f"Allowed: {', '.join(sorted(allowed)) or 'none'}."
                )
            try:
                tool.fn_metadata.arg_model.model_validate(arguments)
            except ValidationError as exc:
                problems = "; ".join(
                    f"{'.'.join(str(p) for p in err['loc']) or 'arguments'}: {err['msg']}" for err in exc.errors()
                )
                raise ToolError(f"Invalid request: {problems}.") from None
        return await super().call_tool(name, arguments, context)


    async def get_prompt(self, name: str, arguments: dict[str, Any] | None = None, context=None):
        """Refuse an unknown prompt, missing or unknown arguments with a clear invalid-params error.

        The SDK reports these as a generic internal error (-32603) without the reason.
        """
        prompt = self._prompt_manager.get_prompt(name)
        if prompt is None:
            raise MCPError(INVALID_PARAMS, f"Unknown prompt: {name}")
        args = arguments or {}
        known = {a.name for a in prompt.arguments or []}
        required = {a.name for a in prompt.arguments or [] if a.required}
        if unknown := sorted(set(args) - known):
            raise MCPError(INVALID_PARAMS, f"Unknown argument(s) for {name}: {', '.join(unknown)}")
        if missing := sorted(required - set(args)):
            raise MCPError(INVALID_PARAMS, f"Missing argument(s) for {name}: {', '.join(missing)}")
        return await super().get_prompt(name, arguments, context)


def create_server(db_path: str | Path, signer: TokenSigner | None = None) -> HRServer:
    db = Database(db_path)
    server = HRServer("hr-records", version=__version__, instructions=INSTRUCTIONS)
    register_read_tools(server, db)
    register_report_tools(server, db)
    register_write_tools(server, db, signer)
    register_resources(server, db)
    register_prompts(server, db)
    server.finalize()
    return server


# Project root when run from a source checkout; used so the server finds the
# database whatever folder the MCP client starts it from.
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    db_path = Path(os.environ.get("HR_DB_PATH", "data/hr.db"))
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path
    try:
        server = create_server(db_path)
    except DatabaseMissing as exc:
        print(f"hr-mcp: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    anyio.run(serve_stdio, server)


if __name__ == "__main__":
    main()
