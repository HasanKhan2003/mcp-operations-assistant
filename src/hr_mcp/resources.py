"""Resources: read-only context a client can load without calling a tool.

* ``hr://schema``                 tables, columns and keys
* ``hr://codebook``               what the codes and conventions in the data mean
* ``hr://departments/{dept_no}``  one department: headcount, manager, titles, manager history
* ``hr://audit-log``              the most recent changes made through transfer_employee
"""

from __future__ import annotations

import json

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError

from hr_mcp.db import Database, open_end
from hr_mcp.schema import CURRENT_MARKER

AUDIT_LOG_LIMIT = 50

COLUMN_NOTES = {
    "employees": "One row per person ever employed. hire_date is the date of hire.",
    "departments": "The 9 departments. dept_no d001 to d009.",
    "dept_emp": "Which department each employee was in, and when. Rows for one person never overlap.",
    "dept_manager": "Who managed each department, and when.",
    "titles": "Job title history. Rows for one person never overlap.",
    "salaries": "Salary history. Rows for one person never overlap.",
    "meta": "Facts about the dataset: data_end_date, source, licence.",
    "audit_log": "One row per change made through transfer_employee, with before and after values as JSON.",
}

CODEBOOK = f"""\
# Codebook

## Dates
- All dates are YYYY-MM-DD.
- The data ends on {{data_end}}. Treat that date as "today". Tools default to it and refuse dates after it.
- `to_date = {CURRENT_MARKER}` in the tables means "still current". Tools return it as `to_date: null`.
- A record is in force on day D when `from_date <= D < to_date`. So on the day of a transfer the employee
  is already in the new department.

## Employees
- **Current** employee: has a department assignment still in force on the data end date.
- **Former** employee: all assignments have ended. `left_on` is the end date of the last one.
  The data does not record why anyone left.
- About half the employees were hired before their first department assignment began. Between those two
  dates they have no department, so no manager either.

## Departments
| Code | Name |
|---|---|
{{dept_rows}}

## Titles
Assistant Engineer, Engineer, Senior Engineer, Staff, Senior Staff, Technique Leader, Manager.

## Salaries
Whole numbers with no currency given in the source. Report them as plain numbers.

## Changes
`transfer_employee` is the only way data changes. Every change is recorded in `audit_log` (see hr://audit-log).
"""


def register_resources(server: MCPServer, db: Database) -> None:
    @server.resource("hr://schema", name="schema", title="Database schema", mime_type="text/markdown")
    def schema() -> str:
        """Tables, columns, keys and indexes of the HR database."""
        lines = ["# Schema", ""]
        with db.read() as conn:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )]
            for table in tables:
                lines += [f"## {table}", "", COLUMN_NOTES.get(table, ""), "", "| Column | Type | Key |", "|---|---|---|"]
                for col in conn.execute(f"PRAGMA table_info({table})"):
                    key = "PK" if col["pk"] else ""
                    lines.append(f"| {col['name']} | {col['type']} | {key} |")
                fks = conn.execute(f"PRAGMA foreign_key_list({table})").fetchall()
                for fk in fks:
                    lines.append(f"\n`{fk['from']}` references `{fk['table']}.{fk['to']}`")
                lines.append("")
        return "\n".join(lines)

    @server.resource("hr://codebook", name="codebook", title="Codebook and conventions", mime_type="text/markdown")
    def codebook() -> str:
        """What the codes and conventions in the data mean: current/former, dates, departments, salaries."""
        dept_rows = "\n".join(f"| {code} | {name} |" for code, name in sorted(db.dept_names.items()))
        return CODEBOOK.format(data_end=db.data_end_date, dept_rows=dept_rows)

    @server.resource(
        "hr://departments/{dept_no}",
        name="department",
        title="Department overview",
        mime_type="application/json",
    )
    def department(dept_no: str) -> str:
        """One department on the data end date: headcount, manager, headcount by title, and manager history."""
        if dept_no not in db.dept_names:
            raise ResourceNotFoundError(f"No department {dept_no}. Codes run from d001 to d009.")
        day = db.data_end_date
        with db.read() as conn:
            headcount = conn.execute(
                "SELECT COUNT(*) FROM dept_emp WHERE dept_no = ? AND from_date <= ? AND to_date > ?",
                (dept_no, day, day),
            ).fetchone()[0]
            by_title = conn.execute(
                """SELECT t.title, COUNT(*) AS n FROM dept_emp de
                   CROSS JOIN titles t ON t.emp_no = de.emp_no AND t.from_date <= :d AND t.to_date > :d
                   WHERE de.dept_no = :dept AND de.from_date <= :d AND de.to_date > :d
                   GROUP BY t.title ORDER BY n DESC""",
                {"dept": dept_no, "d": day},
            ).fetchall()
            managers = conn.execute(
                """SELECT m.emp_no, e.first_name || ' ' || e.last_name AS name, m.from_date, m.to_date
                   FROM dept_manager m JOIN employees e ON e.emp_no = m.emp_no
                   WHERE m.dept_no = ? ORDER BY m.from_date""",
                (dept_no,),
            ).fetchall()
        history = [
            {"emp_no": m["emp_no"], "name": m["name"], "from_date": m["from_date"], "to_date": open_end(m["to_date"])}
            for m in managers
        ]
        return json.dumps(
            {
                "dept_no": dept_no,
                "name": db.dept_names[dept_no],
                "as_of": day,
                "headcount": headcount,
                "current_manager": next((m for m in history if m["to_date"] is None), None),
                "headcount_by_title": {r["title"]: r["n"] for r in by_title},
                "manager_history": history,
            },
            indent=2,
        )

    @server.resource("hr://audit-log", name="audit-log", title="Recent changes", mime_type="application/json")
    def audit_log() -> str:
        """The most recent changes made through transfer_employee, newest first, with before and after values."""
        with db.read() as conn:
            rows = conn.execute(
                "SELECT id, created_at, tool, emp_no, before_json, after_json FROM audit_log ORDER BY id DESC LIMIT ?",
                (AUDIT_LOG_LIMIT,),
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        return json.dumps(
            {
                "total_changes": total,
                "shown": len(rows),
                "entries": [
                    {
                        "id": r["id"],
                        "created_at": r["created_at"],
                        "tool": r["tool"],
                        "emp_no": r["emp_no"],
                        "before": json.loads(r["before_json"]),
                        "after": json.loads(r["after_json"]),
                    }
                    for r in rows
                ],
            },
            indent=2,
        )
