"""Prompts: reusable instructions for tasks people repeat.

Each prompt names the tools to call and in what order, so the answer is built from data rather than
guessed, and asks for a factual report: figures and dates, no judgements about the people involved.
"""

from __future__ import annotations

import re

from mcp.server import MCPServer
from mcp.server.mcpserver.prompts.base import UserMessage
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS

from hr_mcp.db import Database

FACTUAL = (
    "Report only what the tools return: names, dates, departments, titles and figures. "
    "Do not rate or judge the employee or department, and do not speculate about reasons. "
    "If a tool refuses a request, say what it said."
)


def _emp_no(value: str) -> int:
    if not re.fullmatch(r"\d{1,9}", value.strip()):
        raise MCPError(INVALID_PARAMS, f"emp_no must be a number such as 10001, got {value!r}")
    return int(value)


def _dept_no(value: str) -> str:
    if not re.fullmatch(r"d\d{3}", value.strip()):
        raise MCPError(INVALID_PARAMS, f"dept_no must be a code such as d005, got {value!r}")
    return value.strip()


def _as_of(value: str, db: Database) -> str:
    day = value.strip()
    if not day:
        return db.data_end_date
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not (db.data_start_date <= day <= db.data_end_date):
        raise MCPError(
            INVALID_PARAMS, f"as_of must be a date from {db.data_start_date} to {db.data_end_date}, got {value!r}"
        )
    return day


def register_prompts(server: MCPServer, db: Database) -> None:
    @server.prompt(title="Employee profile")
    def employee_profile_review(emp_no: str) -> list[UserMessage]:
        """Summarise one employee's record: departments, titles, salary changes and current manager."""
        emp = _emp_no(emp_no)
        return [
            UserMessage(
                f"Summarise the record of employee {emp}.\n"
                f"1. Call get_employee with emp_no={emp}.\n"
                f"2. If they are a current employee, call get_employee_manager with emp_no={emp}.\n"
                "3. Write: status (current or former, with left_on if former), hire date, each department "
                "with dates, each title with dates, first and latest salary with the number of salary changes, "
                "and the current manager.\n"
                f"{FACTUAL}"
            )
        ]

    @server.prompt(title="Department report")
    def department_report(dept_no: str, as_of: str = "") -> list[UserMessage]:
        """Report on one department: headcount, manager history, salaries by title and hiring per year."""
        dept = _dept_no(dept_no)
        day = _as_of(as_of, db)
        date_arg = f", as_of={day}"
        return [
            UserMessage(
                f"Write a report on department {dept} as of {day}.\n"
                f"1. Call list_departments with as_of={day} for its name, headcount and manager.\n"
                f"2. Call get_department_managers with dept_no={dept}.\n"
                f"3. Call salary_summary with group_by=title, dept_no={dept}{date_arg}.\n"
                f"4. Call hiring_summary with dept_no={dept}.\n"
                "5. Present: headcount and manager; manager history as a table; salary by title as a table "
                "(employees, min, average, max); hires per year as a table.\n"
                f"{FACTUAL}"
            )
        ]

    @server.prompt(title="Prepare a transfer")
    def transfer_check(emp_no: str, to_dept_no: str) -> list[UserMessage]:
        """Check an employee and prepare a department transfer for approval. Does not apply it."""
        emp, dept = _emp_no(emp_no), _dept_no(to_dept_no)
        return [
            UserMessage(
                f"Prepare a transfer of employee {emp} to department {dept}.\n"
                f"1. Call get_employee with emp_no={emp} and state their current department and title.\n"
                f"2. Call get_employee_manager with emp_no={emp} for their current manager.\n"
                f"3. Call list_departments to confirm {dept} exists and to see its manager.\n"
                f"4. Call transfer_employee with emp_no={emp}, to_dept_no={dept} and effective_date="
                f"{db.data_end_date}, WITHOUT confirm_token. This only returns a preview.\n"
                "5. Show the preview's changes and ask me whether to apply them.\n"
                "Do not call transfer_employee with confirm_token unless I reply that I approve. "
                f"{FACTUAL}"
            )
        ]
