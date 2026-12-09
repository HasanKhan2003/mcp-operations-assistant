"""Cursor pagination.

Results are ordered by ``emp_no``. A cursor holds the last ``emp_no`` returned
and a fingerprint of the filters it was made for. Keyset paging (``emp_no > ?``)
stays fast on deep pages, unlike OFFSET. The fingerprint stops a cursor from
one query being reused with different filters, which would return a silently
wrong page.
"""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from hr_mcp.errors import invalid

DEFAULT_LIMIT = 20
MAX_LIMIT = 50


def _fingerprint(filters: dict[str, Any]) -> str:
    canonical = json.dumps(filters, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


def encode_cursor(last_emp_no: int, filters: dict[str, Any]) -> str:
    payload = json.dumps({"after": last_emp_no, "q": _fingerprint(filters)})
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None, filters: dict[str, Any]) -> int:
    """Return the emp_no to continue after (0 for the first page)."""
    if not cursor:
        return 0
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
        after = int(payload["after"])
        fingerprint = payload["q"]
    except (ValueError, KeyError, TypeError):
        raise invalid("cursor is not valid. Repeat the call without a cursor to start from the first page.") from None
    if fingerprint != _fingerprint(filters):
        raise invalid(
            "cursor belongs to a call with different filters. Use the cursor only with the same arguments, "
            "or omit it to start again."
        )
    return after
