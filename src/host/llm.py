"""Calls to the language model through an OpenAI-compatible chat completions API (Groq by default).

Every request and reply is added to the protocol log on the "llm" channel. Rate-limit replies
(HTTP 429) are retried after the wait the provider asks for, up to a limit.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import openai

from host.protocol_log import ProtocolLog

MAX_RATE_LIMIT_RETRIES = 4
MAX_WAIT_SECONDS = 60


class LlmUnavailable(Exception):
    """The model could not be reached or refused the request; the message is safe to show."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text, exactly as the model produced it


@dataclass
class LlmReply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)


class Llm(Protocol):
    model: str
    calls: int

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LlmReply: ...


class OpenAICompatibleLlm:
    def __init__(self, api_key: str, base_url: str, model: str, log: ProtocolLog):
        self.model = model
        self.log = log
        self.calls = 0
        self._api_key = api_key
        self._client = openai.AsyncOpenAI(api_key=api_key or "missing", base_url=base_url, max_retries=0, timeout=90)

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LlmReply:
        if not self._api_key:
            raise LlmUnavailable("LLM_API_KEY is not set. Add it to .env and restart the host.")
        last = messages[-1]
        self.log.add(
            "llm",
            "out",
            {
                "model": self.model,
                "messages": len(messages),
                "tools": len(tools),
                "last_message": {"role": last["role"], "content": _short(last.get("content"))},
            },
        )
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            try:
                self.calls += 1
                response = await self._client.chat.completions.create(
                    model=self.model, messages=messages, tools=tools, tool_choice="auto", temperature=0
                )
                break
            except openai.RateLimitError as exc:
                wait = _retry_after(exc)
                if attempt == MAX_RATE_LIMIT_RETRIES or wait > MAX_WAIT_SECONDS:
                    raise LlmUnavailable(f"The model's rate limit was reached; try again in {wait:.0f} s.") from exc
                self.log.add("llm", "info", {"event": "rate limited (429)", "retry_in_seconds": round(wait, 1)})
                await asyncio.sleep(wait)
            except openai.AuthenticationError as exc:
                raise LlmUnavailable("The LLM API key was rejected. Check LLM_API_KEY in .env.") from exc
            except openai.BadRequestError as exc:
                self.log.add("llm", "in", {"error": str(exc)})
                raise LlmUnavailable(f"The model rejected the request: {_short(str(exc), 300)}") from exc
            except (openai.APIConnectionError, openai.APITimeoutError, openai.InternalServerError) as exc:
                raise LlmUnavailable(f"The model could not be reached: {type(exc).__name__}.") from exc

        message = response.choices[0].message
        reply = LlmReply(
            content=message.content,
            tool_calls=[
                ToolCall(id=c.id, name=c.function.name, arguments=c.function.arguments or "{}")
                for c in (message.tool_calls or [])
            ],
            usage=response.usage.model_dump(include={"prompt_tokens", "completion_tokens", "total_tokens"})
            if response.usage
            else {},
        )
        self.log.add(
            "llm",
            "in",
            {
                "content": reply.content,
                "tool_calls": [{"name": c.name, "arguments": _json_or_text(c.arguments)} for c in reply.tool_calls],
                "finish_reason": response.choices[0].finish_reason,
                "usage": reply.usage,
            },
        )
        return reply


_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h)")
_UNIT_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}


def parse_wait(value: str) -> float | None:
    """Seconds from a retry header: "12", "7.66s", "1m2.5s" or "250ms"."""
    value = value.strip()
    try:
        return float(value)
    except ValueError:
        pass
    parts = _DURATION_PART.findall(value)
    if not parts or "".join(n + u for n, u in parts) != value:
        return None
    return sum(float(n) * _UNIT_SECONDS[u] for n, u in parts)


def _retry_after(exc: openai.RateLimitError) -> float:
    headers = getattr(exc.response, "headers", {}) or {}
    for name in ("retry-after", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests"):
        value = headers.get(name)
        if value and (seconds := parse_wait(str(value))) is not None:
            return seconds + 0.5
    return 10.0


def _short(value: Any, limit: int = 500) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"... [{len(value) - limit} more characters]"
    return value


def _json_or_text(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text
