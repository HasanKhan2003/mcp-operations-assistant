"""Read-only tools: departments and employees.

Every query uses bound parameters; no tool accepts SQL. Dates default to the
last date in the data (2002-08-01), because the dataset stops there.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from hr_mcp.db import Database, open_end
from hr_mcp.errors import invalid, not_found
from hr_mcp.models import (
    Department,
    DepartmentAssignment,
    DepartmentList,
    DepartmentMember,
    DepartmentMemberPage,
    EmployeeDetail,
    EmployeePage,
    EmployeeSummary,
    ManagerRef,
    SalaryRecord,
    TitleRecord,
)
from hr_mcp.pagination import DEFAULT_LIMIT, MAX_LIMIT, decode_cursor, encode_cursor
from hr_mcp.schema import CURRENT_MARKER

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

# Each employee is matched to one dept_emp row: the current one for current
# staff, the last one for former staff. (emp_no, to_date) is unique in the
# data, so MAX(to_date) picks exactly one row. For status="current" the cheaper
# condition to_date = CURRENT_MARKER is used instead of the correlated subquery.
LATEST_DEPT = "de.to_date = (SELECT MAX(x.to_date) FROM dept_emp x WHERE x.emp_no = e.emp_no)"
LATEST_TITLE = """(SELECT t.title FROM titles t WHERE t.emp_no = e.emp_no
                   ORDER BY t.to_date DESC, t.from_date DESC LIMIT 1)"""


def _like_prefix(word: str) -> str:
    escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"


def register_read_tools(server: MCPServer, db: Database) -> None:
    def check_dept(dept_no: str) -> str:
        if dept_no not in db.dept_names:
            codes = ", ".join(f"{k} {v}" for k, v in sorted(db.dept_names.items()))
            raise not_found(f"no department {dept_no}. Valid codes: {codes}.")
        return db.dept_names[dept_no]

    @server.tool(annotations=READ_ONLY)
    def list_departments(as_of: AsOf = None) -> DepartmentList:
        """List all 9 departments with their headcount and manager on a date.

        Use this first to get department codes (d001 to d009) for other tools.
        """
        day = db.resolve_date(as_of)
        sql = """
            SELECT d.dept_no, d.dept_name,
                   (SELECT COUNT(*) FROM dept_emp de
                     WHERE de.dept_no = d.dept_no AND de.from_date <= :day AND de.to_date > :day) AS headcount,
                   m.emp_no AS mgr_no, e.first_name || ' ' || e.last_name AS mgr_name, m.from_date AS mgr_since
            FROM departments d
            LEFT JOIN dept_manager m ON m.dept_no = d.dept_no AND m.from_date <= :day AND m.to_date > :day
            LEFT JOIN employees e ON e.emp_no = m.emp_no
            ORDER BY d.dept_no
        """
        with db.read() as conn:
            rows = conn.execute(sql, {"day": day}).fetchall()
        return DepartmentList(
            as_of=day,
            departments=[
                Department(
                    dept_no=r["dept_no"],
                    name=r["dept_name"],
                    headcount=r["headcount"],
                    manager=ManagerRef(emp_no=r["mgr_no"], name=r["mgr_name"], since=r["mgr_since"])
                    if r["mgr_no"]
                    else None,
                )
                for r in rows
            ],
        )

    @server.tool(annotations=READ_ONLY)
    def search_employees(
        name: Annotated[
            str | None,
            Field(
                max_length=60,
                description="Name words to match, case-insensitive. Each word must start a first or last name: "
                "'georgi', 'facello', 'georgi facello'.",
            ),
        ] = None,
        dept_no: Annotated[
            str | None,
            Field(pattern=r"^d\d{3}$", description="Department code (current department, or last for former staff)."),
        ] = None,
        title: Annotated[
            Literal[TITLES] | None,  # type: ignore[valid-type]
            Field(description="Job title (current title, or last for former staff)."),
        ] = None,
        gender: Literal["M", "F"] | None = None,
        hired_from: Annotated[date | None, Field(description="Hired on or after this date, YYYY-MM-DD.")] = None,
        hired_to: Annotated[date | None, Field(description="Hired on or before this date, YYYY-MM-DD.")] = None,
        status: Annotated[
            Literal["current", "former", "all"],
            Field(description="current = still employed on 2002-08-01; former = left before then."),
        ] = "current",
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
    ) -> EmployeePage:
        """Find employees by name, department, title, gender, hire date or status. Results are paged.

        Returns total_count for all matches. When next_cursor is not null, more pages exist: call again with the
        same arguments plus that cursor. For counts and averages, use the summary tools instead of paging.
        """
        if hired_from and hired_to and hired_from > hired_to:
            raise invalid("hired_from is after hired_to.")
        if dept_no:
            check_dept(dept_no)
        filters = {
            "name": name.strip().lower() if name else None,
            "dept_no": dept_no,
            "title": title,
            "gender": gender,
            "hired_from": hired_from,
            "hired_to": hired_to,
            "status": status,
        }
        after = decode_cursor(cursor, filters)

        where, params = [], {}
        if filters["name"]:
            words = filters["name"].split()
            if len(words) > 4:
                raise invalid("name has more than 4 words.")
            for i, word in enumerate(words):
                params[f"w{i}"] = _like_prefix(word)
                where.append(f"(e.first_name LIKE :w{i} ESCAPE '\\' OR e.last_name LIKE :w{i} ESCAPE '\\')")
        if dept_no:
            where.append("de.dept_no = :dept_no")
            params["dept_no"] = dept_no
        if title:
            if status == "current":
                where.append(
                    f"e.emp_no IN (SELECT emp_no FROM titles WHERE title = :title AND to_date = '{CURRENT_MARKER}')"
                )
            else:
                where.append(f"{LATEST_TITLE} = :title")
            params["title"] = title
        if gender:
            where.append("e.gender = :gender")
            params["gender"] = gender
        if hired_from:
            where.append("e.hire_date >= :hired_from")
            params["hired_from"] = hired_from.isoformat()
        if hired_to:
            where.append("e.hire_date <= :hired_to")
            params["hired_to"] = hired_to.isoformat()
        if status == "current":
            where.append(f"de.to_date = '{CURRENT_MARKER}'")
        elif status == "former":
            where.append(f"de.to_date <> '{CURRENT_MARKER}' AND {LATEST_DEPT}")
        else:
            where.append(LATEST_DEPT)

        base = "FROM employees e JOIN dept_emp de ON de.emp_no = e.emp_no WHERE " + " AND ".join(where)
        page_sql = f"""
            SELECT e.emp_no, e.first_name, e.last_name, e.gender, e.hire_date,
                   de.dept_no, de.to_date AS dept_to, {LATEST_TITLE} AS title
            {base} AND e.emp_no > :after
            ORDER BY e.emp_no LIMIT :limit
        """
        with db.read() as conn:
            total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
            rows = conn.execute(page_sql, {**params, "after": after, "limit": limit + 1}).fetchall()

        has_more = len(rows) > limit
        rows = rows[:limit]
        employees = [
            EmployeeSummary(
                emp_no=r["emp_no"],
                name=f"{r['first_name']} {r['last_name']}",
                gender=r["gender"],
                hire_date=r["hire_date"],
                status="current" if r["dept_to"] == CURRENT_MARKER else "former",
                dept_no=r["dept_no"],
                department=db.dept_names[r["dept_no"]],
                title=r["title"],
                left_on=open_end(r["dept_to"]),
            )
            for r in rows
        ]
        return EmployeePage(
            total_count=total,
            returned=len(employees),
            next_cursor=encode_cursor(rows[-1]["emp_no"], filters) if has_more else None,
            employees=employees,
        )

    @server.tool(annotations=READ_ONLY)
    def get_employee(emp_no: EmpNo) -> EmployeeDetail:
        """Get one employee's profile and full history: every department, title and salary, oldest first.

        A to_date of null means the record is still current.
        """
        with db.read() as conn:
            emp = conn.execute("SELECT * FROM employees WHERE emp_no = ?", (emp_no,)).fetchone()
            if emp is None:
                raise not_found(f"no employee {emp_no}. Use search_employees to look up employee numbers by name.")
            depts = conn.execute(
                "SELECT dept_no, from_date, to_date FROM dept_emp WHERE emp_no = ? ORDER BY from_date", (emp_no,)
            ).fetchall()
            titles = conn.execute(
                "SELECT title, from_date, to_date FROM titles WHERE emp_no = ? ORDER BY from_date", (emp_no,)
            ).fetchall()
            salaries = conn.execute(
                "SELECT salary, from_date, to_date FROM salaries WHERE emp_no = ? ORDER BY from_date", (emp_no,)
            ).fetchall()

        current_dept = next((d for d in depts if d["to_date"] == CURRENT_MARKER), None)
        current_title = next((t for t in titles if t["to_date"] == CURRENT_MARKER), None)
        current_salary = next((s for s in salaries if s["to_date"] == CURRENT_MARKER), None)
        last_end = max(d["to_date"] for d in depts)
        return EmployeeDetail(
            emp_no=emp["emp_no"],
            first_name=emp["first_name"],
            last_name=emp["last_name"],
            gender=emp["gender"],
            birth_date=emp["birth_date"],
            hire_date=emp["hire_date"],
            status="current" if current_dept else "former",
            left_on=open_end(last_end),
            current_dept_no=current_dept["dept_no"] if current_dept else None,
            current_department=db.dept_names[current_dept["dept_no"]] if current_dept else None,
            current_title=current_title["title"] if current_title else None,
            current_salary=current_salary["salary"] if current_salary else None,
            departments=[
                DepartmentAssignment(
                    dept_no=d["dept_no"],
                    department=db.dept_names[d["dept_no"]],
                    from_date=d["from_date"],
                    to_date=open_end(d["to_date"]),
                )
                for d in depts
            ],
            titles=[TitleRecord(title=t["title"], from_date=t["from_date"], to_date=open_end(t["to_date"])) for t in titles],
            salaries=[
                SalaryRecord(salary=s["salary"], from_date=s["from_date"], to_date=open_end(s["to_date"]))
                for s in salaries
            ],
        )

    @server.tool(annotations=READ_ONLY)
    def list_department_employees(
        dept_no: DeptNo,
        as_of: AsOf = None,
        limit: Limit = DEFAULT_LIMIT,
        cursor: Cursor = None,
    ) -> DepartmentMemberPage:
        """List the employees in one department on a date, with the title each held then. Results are paged.

        total_count is the department's headcount on that date. When next_cursor is not null, call again with the
        same arguments plus that cursor.
        """
        department = check_dept(dept_no)
        day = db.resolve_date(as_of)
        filters = {"dept_no": dept_no, "as_of": day}
        after = decode_cursor(cursor, filters)
        params = {"dept": dept_no, "day": day}
        base = "FROM dept_emp de WHERE de.dept_no = :dept AND de.from_date <= :day AND de.to_date > :day"
        page_sql = f"""
            SELECT de.emp_no, e.first_name, e.last_name, de.from_date,
                   (SELECT t.title FROM titles t WHERE t.emp_no = de.emp_no
                     AND t.from_date <= :day AND t.to_date > :day ORDER BY t.from_date DESC LIMIT 1) AS title
            FROM dept_emp de JOIN employees e ON e.emp_no = de.emp_no
            WHERE de.dept_no = :dept AND de.from_date <= :day AND de.to_date > :day AND de.emp_no > :after
            ORDER BY de.emp_no LIMIT :limit
        """
        with db.read() as conn:
            total = conn.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
            rows = conn.execute(page_sql, {**params, "after": after, "limit": limit + 1}).fetchall()
        has_more = len(rows) > limit
        rows = rows[:limit]
        return DepartmentMemberPage(
            dept_no=dept_no,
            department=department,
            as_of=day,
            total_count=total,
            returned=len(rows),
            next_cursor=encode_cursor(rows[-1]["emp_no"], filters) if has_more else None,
            employees=[
                DepartmentMember(
                    emp_no=r["emp_no"],
                    name=f"{r['first_name']} {r['last_name']}",
                    title=r["title"],
                    in_department_since=r["from_date"],
                )
                for r in rows
            ],
        )
