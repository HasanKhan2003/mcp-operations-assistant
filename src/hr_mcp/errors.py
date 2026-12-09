"""Errors a tool can return to the model.

``ToolError`` from the SDK becomes a tool result with ``isError: true`` and
the message as text, so the model can read why the call was refused and
correct it. Messages are one or two short sentences and, where possible, say
which tool or value to use instead.
"""

from mcp.server.mcpserver.exceptions import ToolError


def not_found(message: str) -> ToolError:
    return ToolError(f"Not found: {message}")


def invalid(message: str) -> ToolError:
    return ToolError(f"Invalid request: {message}")


def refused(message: str) -> ToolError:
    return ToolError(f"Refused: {message}")
