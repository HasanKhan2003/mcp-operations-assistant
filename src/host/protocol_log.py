"""Record of every message the host sends and receives, kept in memory and streamed to the page.

Each entry has a sequence number, a timestamp, a channel and a direction:

* channel "mcp": JSON-RPC messages between the host and the MCP server
  (direction "out" = host to server, "in" = server to host), and the server's stderr lines ("stderr").
* channel "llm": requests to and replies from the language model (added by the agent).

Subscribers (one per open WebSocket) get each new entry as it is added.
"""

from __future__ import annotations

import asyncio
import itertools
from collections import deque
from datetime import UTC, datetime
from typing import Any, Literal

Channel = Literal["mcp", "llm", "host"]
Direction = Literal["out", "in", "stderr", "info"]

MAX_ENTRIES = 5000


class ProtocolLog:
    def __init__(self, max_entries: int = MAX_ENTRIES):
        self._entries: deque[dict[str, Any]] = deque(maxlen=max_entries)
        self._seq = itertools.count(1)
        self._subscribers: set[asyncio.Queue] = set()

    def add(self, channel: Channel, direction: Direction, message: Any) -> dict[str, Any]:
        entry = {
            "seq": next(self._seq),
            "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "channel": channel,
            "direction": direction,
            "message": message,
        }
        self._entries.append(entry)
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(entry)
            except asyncio.QueueFull:  # a stalled page must not slow the host down
                self._subscribers.discard(queue)
        return entry

    def entries(self, after_seq: int = 0) -> list[dict[str, Any]]:
        return [e for e in self._entries if e["seq"] > after_seq]

    def subscribe(self, max_queue: int = 1000) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=max_queue)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)
