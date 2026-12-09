"""Argument types and helpers shared by every tool, so each argument is described the same way everywhere."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from mcp.types import ToolAnnotations
from pydantic import Field

from hr_mcp.db import Database
from hr_mcp.errors import not_found
from hr_mcp.pagination import MAX_LIMIT

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)

TITLES = ("Assistant Engineer", "Engineer", "Manager", "Senior Engineer", "Senior Staff", "Staff", "Technique Leader")

# Shared argument types, so every tool describes them the same way.
AsOf = Annotated[
    date | None,
    Field(description="Date to report for, YYYY-MM-DD. Defaults to 2002-08-01, the last date in the data."),
]
DeptNo = Annotated[
    str,
    Field(
        pattern=r"^d\d{3}$",
        description="Department code such as d005. list_departments gives every code with its name.",
    ),
]
EmpNo = Annotated[int, Field(ge=1, description="Employee number, e.g. 10001. search_employees finds it by name.")]
Limit = Annotated[int, Field(ge=1, le=MAX_LIMIT, description=f"Results per page, 1 to {MAX_LIMIT}.")]
Cursor = Annotated[
    str | None,
    Field(description="next_cursor from the previous page of the same call. Omit for the first page."),
]


def department_name(db: Database, dept_no: str) -> str:
    """Name of a department, or a not-found error that lists every valid code."""
    if dept_no not in db.dept_names:
        codes = ", ".join(f"{k} {v}" for k, v in sorted(db.dept_names.items()))
        raise not_found(f"no department {dept_no}. Valid codes: {codes}.")
    return db.dept_names[dept_no]
