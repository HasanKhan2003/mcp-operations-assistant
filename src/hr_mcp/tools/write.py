"""The one tool that changes data: transfer_employee.

A transfer takes two calls, so a change is never a side effect of one careless call:

1. Without ``confirm_token``: every rule is checked and a preview is returned with the exact
   changes and a token. Nothing is written.
2. With the token: the rules are checked again inside a write transaction, then the employee's
   current department row is closed, the new one is opened and an audit_log row is added, all
   in that same transaction.

The token is an HMAC over the arguments, the employee's current assignment and an expiry time,
signed with a key held only by this server process. So it cannot be forged or reused for other
arguments, it stops working after five minutes, and it is single-use: once the transfer is
applied the current assignment changes and the old token no longer matches. A token also stops
working if the server restarts.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from hr_mcp.db import Database
from hr_mcp.errors import invalid, not_found, refused
from hr_mcp.models import TransferResponse
from hr_mcp.schema import CURRENT_MARKER
from hr_mcp.tools.common import DeptNo, EmpNo, department_name

TOKEN_TTL_SECONDS = 300

WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)


class TokenSigner:
    def __init__(self, key: bytes | None = None, clock: Callable[[], float] = time.time):
        self._key = key or secrets.token_bytes(32)
        self._clock = clock

    def _mac(self, payload: str, expires: int) -> str:
        message = f"{payload}|{expires}".encode()
        return hmac.new(self._key, message, hashlib.sha256).hexdigest()[:32]

    def issue(self, payload: str) -> tuple[str, int]:
        expires = int(self._clock()) + TOKEN_TTL_SECONDS
        raw = json.dumps({"exp": expires, "mac": self._mac(payload, expires)})
        return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("="), expires

    def check(self, token: str, payload: str) -> None:
        try:
            data = json.loads(base64.urlsafe_b64decode((token + "=" * (-len(token) % 4)).encode()))
            expires, mac = int(data["exp"]), str(data["mac"])
        except (ValueError, KeyError, TypeError):
            raise refused("confirm_token is not valid. Call transfer_employee without it to get a new preview.") from None
        if not hmac.compare_digest(mac, self._mac(payload, expires)):
            raise refused(
                "confirm_token does not match this transfer. It is only valid for the exact arguments of its preview "
                "and only once; if the employee's department changed since, it no longer applies. "
                "Call without confirm_token for a new preview."
            )
        if self._clock() > expires:
            raise refused("confirm_token has expired (5 minutes). Call without confirm_token for a new preview.")


def register_write_tools(server: MCPServer, db: Database, signer: TokenSigner | None = None) -> None:
    signer = signer or TokenSigner()

    def plan(conn: sqlite3.Connection, emp_no: int, to_dept_no: str, effective: str) -> dict:
        """Check every rule and describe the change. Raises a ToolError if the transfer is not allowed."""
        to_department = department_name(db, to_dept_no)
        emp = conn.execute(
            "SELECT first_name || ' ' || last_name AS name FROM employees WHERE emp_no = ?", (emp_no,)
        ).fetchone()
        if emp is None:
            raise not_found(f"no employee {emp_no}. Use search_employees to look up employee numbers by name.")
        current = conn.execute(
            "SELECT dept_no, from_date FROM dept_emp WHERE emp_no = ? AND to_date = ?", (emp_no, CURRENT_MARKER)
        ).fetchone()
        if current is None:
            raise refused(f"employee {emp_no} is a former employee (no current department) and cannot be transferred.")
        if current["dept_no"] == to_dept_no:
            raise refused(f"employee {emp_no} is already in {to_dept_no} {to_department}.")
        if effective <= current["from_date"]:
            raise refused(
                f"effective_date must be after {current['from_date']}, when the employee joined "
                f"{current['dept_no']} {db.dept_names[current['dept_no']]}."
            )
        manages = conn.execute(
            "SELECT dept_no FROM dept_manager WHERE emp_no = ? AND to_date = ?", (emp_no, CURRENT_MARKER)
        ).fetchone()
        if manages:
            raise refused(
                f"employee {emp_no} is the current manager of {manages['dept_no']} "
                f"{db.dept_names[manages['dept_no']]}. Transferring them would leave it without a manager; "
                "changing managers is not supported."
            )
        from_dept = current["dept_no"]
        return {
            "emp_no": emp_no,
            "name": emp["name"],
            "from_dept_no": from_dept,
            "from_since": current["from_date"],
            "to_dept_no": to_dept_no,
            "effective": effective,
            "changes": [
                f"End the current assignment to {from_dept} {db.dept_names[from_dept]} "
                f"(since {current['from_date']}) on {effective}.",
                f"Start a new assignment to {to_dept_no} {to_department} from {effective}, open-ended.",
                "Title and salary are not changed.",
                "Add a row to audit_log recording the change.",
            ],
        }

    def token_payload(p: dict) -> str:
        # Binds the token to the arguments and to the assignment it will close.
        return json.dumps([p["emp_no"], p["to_dept_no"], p["effective"], p["from_dept_no"], p["from_since"]])

    def response(p: dict, **extra) -> TransferResponse:
        return TransferResponse(
            emp_no=p["emp_no"],
            employee_name=p["name"],
            from_dept_no=p["from_dept_no"],
            from_department=db.dept_names[p["from_dept_no"]],
            to_dept_no=p["to_dept_no"],
            to_department=db.dept_names[p["to_dept_no"]],
            effective_date=p["effective"],
            changes=p["changes"],
            **extra,
        )

    @server.tool(annotations=WRITE)
    def transfer_employee(
        emp_no: EmpNo,
        to_dept_no: DeptNo,
        effective_date: Annotated[
            date,
            Field(description="Date the move takes effect, YYYY-MM-DD. Must be after the current assignment began "
                  "and no later than 2002-08-01."),
        ],
        confirm_token: Annotated[
            str | None,
            Field(description="Leave out on the first call. To apply, pass the confirm_token from the preview, "
                  "with exactly the same other arguments, after the user has approved the preview."),
        ] = None,
    ) -> TransferResponse:
        """Move a current employee to another department. CHANGES DATA, in two steps.

        Step 1, without confirm_token: returns a preview of the exact changes and a confirm_token. Nothing is saved.
        Show the preview to the user and ask them to approve it.
        Step 2, only after the user approves: call again with the same arguments plus confirm_token to save it.
        The employee keeps their title and salary. Managers of a department cannot be transferred.
        """
        effective = db.resolve_date(effective_date, "effective_date")

        if confirm_token is None:
            with db.read() as conn:
                p = plan(conn, emp_no, to_dept_no, effective)
            token, expires = signer.issue(token_payload(p))
            return response(
                p,
                status="preview",
                confirm_token=token,
                expires_at=datetime.fromtimestamp(expires, UTC).isoformat(timespec="seconds"),
                next_step="Nothing has changed. Show these changes to the user. Only if they approve, call "
                "transfer_employee again with the same arguments and this confirm_token.",
            )

        with db.write() as conn:
            p = plan(conn, emp_no, to_dept_no, effective)  # re-checked under the write lock
            signer.check(confirm_token, token_payload(p))
            closed = conn.execute(
                "UPDATE dept_emp SET to_date = ? WHERE emp_no = ? AND dept_no = ? AND from_date = ? AND to_date = ?",
                (effective, emp_no, p["from_dept_no"], p["from_since"], CURRENT_MARKER),
            ).rowcount
            if closed != 1:
                raise invalid("the current assignment changed while applying; nothing was saved. Try again.")
            conn.execute(
                "INSERT INTO dept_emp (emp_no, dept_no, from_date, to_date) VALUES (?, ?, ?, ?)",
                (emp_no, to_dept_no, effective, CURRENT_MARKER),
            )
            before = {"dept_no": p["from_dept_no"], "from_date": p["from_since"], "to_date": CURRENT_MARKER}
            after = {
                "closed": {"dept_no": p["from_dept_no"], "from_date": p["from_since"], "to_date": effective},
                "opened": {"dept_no": to_dept_no, "from_date": effective, "to_date": CURRENT_MARKER},
            }
            audit_id = conn.execute(
                "INSERT INTO audit_log (created_at, tool, emp_no, before_json, after_json) VALUES (?, ?, ?, ?, ?)",
                (
                    datetime.now(UTC).isoformat(timespec="seconds"),
                    "transfer_employee",
                    emp_no,
                    json.dumps(before),
                    json.dumps(after),
                ),
            ).lastrowid
        return response(
            p,
            status="applied",
            audit_id=audit_id,
            next_step="The transfer is saved. get_employee shows the updated history.",
        )
