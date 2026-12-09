"""The question-answering loop: the model chooses tools, the host runs them on the MCP server.

1. The host sends the question, a system prompt and the server's tools (as function definitions)
   to the model.
2. When the model asks for tool calls, the host runs each one through the MCP client and sends
   the results back. This repeats until the model answers in text, or ``max_steps`` model calls.
3. Writes need a person. A ``transfer_employee`` call that carries a ``confirm_token`` (the call
   that would save the change) is not sent to the server. The host stops, returns the pending
   call for the page to show with Approve and Reject buttons, and continues only once a person
   has decided. The first, preview-only call needs no approval because it changes nothing.
4. If the model gets a preview and then ends its turn without the confirming call (it sometimes
   asks "shall I go ahead?" in text instead), the host offers the approval itself, using the
   token from the server's preview. So completing a write never depends on the model making the
   second call: it depends on the person.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

from host.llm import Llm, LlmUnavailable, ToolCall
from host.mcp_client import McpError, McpStdioClient, ServerClosed

APPROVAL_TTL_SECONDS = 600
WAITING = "Waiting for approval"
WRITE_TOOLS = {"transfer_employee"}

SYSTEM_PROMPT = """\
You answer questions about a company's HR records using the tools provided. Rules:
- Get every fact from a tool result. Never guess employee numbers, names, dates or figures.
- When a search returns next_cursor and the question needs every match, fetch further pages.
  For counts and averages, prefer salary_summary, hiring_summary or list_departments.
- Report facts in neutral terms: figures, dates, names. Do not judge or rate people or departments.
- If a tool returns an error, read it, correct the call if you can, otherwise tell the user what it said.
- To transfer an employee: call transfer_employee WITHOUT confirm_token to get a preview, then call it
  again WITH the preview's confirm_token and the same arguments. The host will show that second call
  to a person for approval before it runs; do not ask the user in text first.
- Keep answers short. Use a small table when listing several rows.
- Write numbers as plain digits with comma thousands separators (61,386) and dates as YYYY-MM-DD with
  ordinary hyphens.

About the data, from the server:
{instructions}"""


@dataclass
class Step:
    tool: str
    arguments: Any
    is_error: bool
    result: str
    blocked: bool = False  # waiting for, or refused, human approval

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "arguments": self.arguments,
            "is_error": self.is_error,
            "result": self.result,
            "blocked": self.blocked,
        }


@dataclass
class AskResult:
    status: Literal["answered", "needs_approval", "failed"]
    answer: str = ""
    steps: list[Step] = field(default_factory=list)
    model_calls: int = 0
    approval: dict[str, Any] | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "answer": self.answer,
            "steps": [s.to_dict() for s in self.steps],
            "model_calls": self.model_calls,
            "approval": self.approval,
            "error": self.error,
        }


@dataclass
class _Paused:
    messages: list[dict[str, Any]]
    pending_call: Any  # host.llm.ToolCall
    remaining_calls: list[Any]
    steps: list[Step]
    model_calls: int
    created: float


def mcp_tools_to_functions(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """MCP tool definitions -> chat-completions function definitions. Titles are dropped to save tokens."""

    def strip_titles(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip_titles(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [strip_titles(v) for v in node]
        return node

    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": strip_titles(t.get("inputSchema", {"type": "object", "properties": {}})),
            },
        }
        for t in tools
    ]


class Agent:
    def __init__(
        self,
        mcp: McpStdioClient,
        llm: Llm,
        tools: list[dict[str, Any]],
        max_steps: int = 8,
        max_tool_result_chars: int = 12_000,
        clock=time.monotonic,
    ):
        self.mcp = mcp
        self.llm = llm
        self.functions = mcp_tools_to_functions(tools)
        self.max_steps = max_steps
        self.max_tool_result_chars = max_tool_result_chars
        self._clock = clock
        self._paused: dict[str, _Paused] = {}

    # --- public -------------------------------------------------------------------------------

    async def ask(self, question: str) -> AskResult:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT.format(instructions=self.mcp.instructions)},
            {"role": "user", "content": question},
        ]
        return await self._loop(messages, steps=[], model_calls=0)

    async def decide(self, approval_id: str, approve: bool) -> AskResult:
        self._drop_expired()
        paused = self._paused.pop(approval_id, None)
        if paused is None:
            return AskResult(status="failed", error="This approval has expired or was already decided. Ask again.")
        call = paused.pending_call
        if paused.steps and paused.steps[-1].result == WAITING:
            paused.steps.pop()  # replaced below by what actually happened
        if approve:
            await self._run_call(call, paused.messages, paused.steps)
        else:
            text = "The user REJECTED this transfer. It was not applied. Do not try to apply it again."
            paused.messages.append({"role": "tool", "tool_call_id": call.id, "content": text})
            paused.steps.append(Step(call.name, _parse(call.arguments), True, text, blocked=True))
        # Finish any other tool calls the model made in the same turn, then continue the loop.
        result = await self._run_calls(paused.remaining_calls, paused.messages, paused.steps, paused.model_calls)
        if result is not None:
            return result
        return await self._loop(paused.messages, paused.steps, paused.model_calls)

    # --- loop ---------------------------------------------------------------------------------

    async def _loop(self, messages: list[dict[str, Any]], steps: list[Step], model_calls: int) -> AskResult:
        while model_calls < self.max_steps:
            try:
                reply = await self.llm.complete(messages, self.functions)
            except LlmUnavailable as exc:
                return AskResult(status="failed", steps=steps, model_calls=model_calls, error=str(exc))
            model_calls += 1
            assistant: dict[str, Any] = {"role": "assistant", "content": reply.content or ""}
            if reply.tool_calls:
                assistant["tool_calls"] = [
                    {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                    for c in reply.tool_calls
                ]
            messages.append(assistant)
            if not reply.tool_calls:
                answer = normalise_text(reply.content or "")
                offer = self._unapplied_preview(steps)
                if offer is not None:
                    paused = self._offer_preview(offer, messages, steps, model_calls)
                    paused.answer = answer
                    return paused
                return AskResult(status="answered", answer=answer, steps=steps, model_calls=model_calls)
            paused = await self._run_calls(reply.tool_calls, messages, steps, model_calls)
            if paused is not None:
                return paused
        return AskResult(
            status="failed",
            steps=steps,
            model_calls=model_calls,
            error=f"No answer after {self.max_steps} model calls. Try a narrower question.",
        )

    async def _run_calls(self, calls, messages, steps, model_calls) -> AskResult | None:
        """Run tool calls in order. Returns an AskResult if one of them needs approval first."""
        for index, call in enumerate(calls):
            args = _parse(call.arguments)
            if call.name in WRITE_TOOLS and isinstance(args, dict) and args.get("confirm_token"):
                return self._pause(call, calls[index + 1 :], messages, steps, model_calls)
            await self._run_call(call, messages, steps)
        return None

    async def _run_call(self, call, messages, steps) -> None:
        args = _parse(call.arguments)
        if not isinstance(args, dict):
            text, is_error = "ERROR: the arguments were not a valid JSON object. Call the tool again.", True
        else:
            try:
                result = await self.mcp.call_tool(call.name, args)
                text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
                is_error = bool(result.get("isError"))
            except McpError as exc:
                text, is_error = f"Protocol error {exc.code}: {exc.message}", True
            except ServerClosed:
                text, is_error = "The MCP server is not running.", True
        if len(text) > self.max_tool_result_chars:
            text = text[: self.max_tool_result_chars] + "\n[result cut: use a smaller limit or narrower filters]"
        model_text = f"ERROR: {text}" if is_error and not text.startswith("ERROR") else text
        messages.append({"role": "tool", "tool_call_id": call.id, "content": model_text})
        steps.append(Step(call.name, args, is_error, text))

    def _pause(self, call, remaining, messages, steps, model_calls) -> AskResult:
        self._drop_expired()
        approval_id = uuid.uuid4().hex
        self._paused[approval_id] = _Paused(messages, call, list(remaining), steps, model_calls, self._clock())
        args = _parse(call.arguments)
        preview = next(
            (json.loads(s.result) for s in reversed(steps) if s.tool == call.name and not s.is_error and _is_json(s.result)),
            None,
        )
        shown_args = {k: v for k, v in args.items() if k != "confirm_token"}
        steps.append(Step(call.name, shown_args, False, WAITING, blocked=True))
        return AskResult(
            status="needs_approval",
            steps=steps,
            model_calls=model_calls,
            approval={"id": approval_id, "tool": call.name, "arguments": shown_args, "preview": preview},
        )

    @staticmethod
    def _unapplied_preview(steps: list[Step]) -> dict[str, Any] | None:
        """The latest successful transfer preview in this question, if no transfer was applied after it."""
        for step in reversed(steps):
            if step.tool not in WRITE_TOOLS:
                continue
            if step.blocked:  # the person already rejected a transfer in this question
                return None
            if step.is_error:
                continue
            try:
                result = json.loads(step.result)
            except ValueError:
                continue
            if result.get("status") == "applied":
                return None
            if result.get("status") == "preview" and result.get("confirm_token"):
                return result
        return None

    def _offer_preview(self, preview: dict[str, Any], messages, steps, model_calls) -> AskResult:
        """Ask the person about a preview the model left unapplied, as if the model had made the confirming call."""
        arguments = {
            "emp_no": preview["emp_no"],
            "to_dept_no": preview["to_dept_no"],
            "effective_date": preview["effective_date"],
            "confirm_token": preview["confirm_token"],
        }
        call = ToolCall(id=f"host-confirm-{uuid.uuid4().hex[:8]}", name="transfer_employee", arguments=json.dumps(arguments))
        # Recorded as an assistant tool call so the conversation stays valid when the result is added.
        messages.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}],
        })
        return self._pause(call, [], messages, steps, model_calls)

    def _drop_expired(self) -> None:
        now = self._clock()
        for key in [k for k, p in self._paused.items() if now - p.created > APPROVAL_TTL_SECONDS]:
            del self._paused[key]


_GROUPING_SPACE = re.compile(r"(?<=\d)[\u00a0\u202f\u2009](?=\d{3}(?!\d))")
_ODD_SPACE = re.compile(r"[\u00a0\u202f\u2009\u2007]")
_ODD_HYPHEN = re.compile(r"[\u2010\u2011\u2012\u2013\u2212]")


def normalise_text(text: str) -> str:
    """Replace the typographic characters some models emit with plain ones.

    gpt-oss writes "61\u202f386" and "2002\u201108\u201101" (narrow no-break space as a thousands
    separator, non-breaking hyphen in dates). They look right but break copying, searching and the
    evaluation's matching, so they become "61,386" and "2002-08-01". Other text is left alone.
    """
    text = _GROUPING_SPACE.sub(",", text)
    text = _ODD_SPACE.sub(" ", text)
    return _ODD_HYPHEN.sub("-", text)


def _parse(arguments: str) -> Any:
    try:
        return json.loads(arguments or "{}")
    except ValueError:
        return arguments


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
        return True
    except ValueError:
        return False
