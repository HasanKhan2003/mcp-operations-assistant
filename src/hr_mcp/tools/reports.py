"""Read-only tools that link records across tables or summarise many rows.

These answer questions a client could not answer from single lookups without
paging through thousands of rows: who managed someone on a date (dept_emp
joined to dept_manager by date), and salary or hiring figures across
departments and titles.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from mcp.server import MCPServer
from pydantic import Field

from hr_mcp.db import Database, open_end
from hr_mcp.errors import invalid, not_found, refused
from hr_mcp.models import (
    DepartmentManagers,
    EmployeeManager,
    HiringSummary,
    HiringYear,
    ManagerTerm,
    SalaryGroup,
    SalarySummary,
)
from hr_mcp.schema import CURRENT_MARKER
from hr_mcp.tools.common import READ_ONLY, AsOf, DeptNo, EmpNo, department_name

FIRST_YEAR, LAST_YEAR = 1985, 2002


def register_report_tools(server: MCPServer, db: Database) -> None:
    @server.tool(annotations=READ_ONLY)
    def get_department_managers(dept_no: DeptNo) -> DepartmentManagers:
        """List everyone who has managed a department, with the dates of each term, oldest first.

        A to_date of null means the person is the current manager.
        """
        department = department_name(db, dept_no)
        with db.read() as conn:
            rows = conn.execute(
                """SELECT m.emp_no, e.first_name || ' ' || e.last_name AS name, m.from_date, m.to_date
                   FROM dept_manager m JOIN employees e ON e.emp_no = m.emp_no
                   WHERE m.dept_no = ? ORDER BY m.from_date""",
                (dept_no,),
            ).fetchall()
        return DepartmentManagers(
            dept_no=dept_no,
            department=department,
            managers=[
                ManagerTerm(emp_no=r["emp_no"], name=r["name"], from_date=r["from_date"], to_date=open_end(r["to_date"]))
                for r in rows
            ],
        )

    @server.tool(annotations=READ_ONLY)
    def get_employee_manager(
        emp_no: EmpNo,
        on_date: Annotated[
            date | None,
            Field(description="Date to check, YYYY-MM-DD. Defaults to 2002-08-01, the last date in the data."),
        ] = None,
    ) -> EmployeeManager:
        """Find who managed an employee on a date: their department on that date and that department's manager.

        Works for past dates, so it follows transfers and changes of manager.
        """
        day = db.resolve_date(on_date, "on_date")
        with db.read() as conn:
            emp = conn.execute(
                "SELECT first_name || ' ' || last_name AS name FROM employees WHERE emp_no = ?", (emp_no,)
            ).fetchone()
            if emp is None:
                raise not_found(f"no employee {emp_no}. Use search_employees to look up employee numbers by name.")
            assignment = conn.execute(
                """SELECT dept_no FROM dept_emp
                   WHERE emp_no = ? AND from_date <= ? AND to_date > ? ORDER BY from_date DESC LIMIT 1""",
                (emp_no, day, day),
            ).fetchone()
            if assignment is None:
                span = conn.execute(
                    "SELECT MIN(from_date) AS start, MAX(to_date) AS end FROM dept_emp WHERE emp_no = ?", (emp_no,)
                ).fetchone()
                end = open_end(span["end"]) or "now"
                raise refused(
                    f"employee {emp_no} was not in any department on {day}. "
                    f"Their department assignments run from {span['start']} to {end}."
                )
            dept_no = assignment["dept_no"]
            manager = conn.execute(
                """SELECT m.emp_no, e.first_name || ' ' || e.last_name AS name, m.from_date, m.to_date
                   FROM dept_manager m JOIN employees e ON e.emp_no = m.emp_no
                   WHERE m.dept_no = ? AND m.from_date <= ? AND m.to_date > ?""",
                (dept_no, day, day),
            ).fetchone()
        term = (
            ManagerTerm(
                emp_no=manager["emp_no"],
                name=manager["name"],
                from_date=manager["from_date"],
                to_date=open_end(manager["to_date"]),
            )
            if manager
            else None
        )
        return EmployeeManager(
            emp_no=emp_no,
            employee_name=emp["name"],
            on_date=day,
            dept_no=dept_no,
            department=db.dept_names[dept_no],
            manager=term,
            is_own_manager=bool(term and term.emp_no == emp_no),
        )

    @server.tool(annotations=READ_ONLY)
    def salary_summary(
        group_by: Annotated[
            Literal["department", "title"],
            Field(description="Group employees by their department or by their job title on as_of."),
        ] = "department",
        dept_no: Annotated[
            str | None,
            Field(pattern=r"^d\d{3}$", description="Only include this department, e.g. d005."),
        ] = None,
        as_of: AsOf = None,
    ) -> SalarySummary:
        """Salary statistics on a date: employee count, minimum, average and maximum salary per group, plus overall.

        Covers everyone employed on as_of. Combine group_by="title" with dept_no for titles within one department.
        Salaries have no currency in the source data.
        """
        day = db.resolve_date(as_of)
        if dept_no:
            department_name(db, dept_no)
        params = {"day": day, "dept": dept_no}
        # CROSS JOIN fixes the join order: department rows on the date first, then each person's
        # salary on that date through the (emp_no, to_date) index. Left to itself the planner
        # scanned salaries by date range instead, which took over 10 s on the full data.
        title_join = (
            "CROSS JOIN titles t ON t.emp_no = de.emp_no AND t.from_date <= :day AND t.to_date > :day"
            if group_by == "title"
            else ""
        )
        key = "t.title" if group_by == "title" else "de.dept_no"
        dept_filter = "AND de.dept_no = :dept" if dept_no else ""
        sql = f"""
            SELECT {key} AS grp, COUNT(*) AS n, MIN(s.salary) AS lo, SUM(s.salary) AS total, MAX(s.salary) AS hi
            FROM dept_emp de
            {title_join}
            CROSS JOIN salaries s ON s.emp_no = de.emp_no AND s.from_date <= :day AND s.to_date > :day
            WHERE de.from_date <= :day AND de.to_date > :day {dept_filter}
            GROUP BY grp ORDER BY grp
        """
        with db.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        if not rows:
            raise not_found(f"no employees with a salary on {day} for these filters.")

        # Assignments, titles and salaries never overlap for one person (hr-build-db refuses data
        # where they do), so each person is in exactly one group and the overall figures can be added up.
        groups = [
            SalaryGroup(
                group=db.dept_names[r["grp"]] if group_by == "department" else r["grp"],
                dept_no=r["grp"] if group_by == "department" else None,
                employees=r["n"],
                min_salary=r["lo"],
                avg_salary=round(r["total"] / r["n"]),
                max_salary=r["hi"],
            )
            for r in rows
        ]
        count = sum(r["n"] for r in rows)
        overall = SalaryGroup(
            group="All",
            dept_no=dept_no,
            employees=count,
            min_salary=min(r["lo"] for r in rows),
            avg_salary=round(sum(r["total"] for r in rows) / count),
            max_salary=max(r["hi"] for r in rows),
        )
        return SalarySummary(as_of=day, group_by=group_by, dept_no=dept_no, groups=groups, overall=overall)

    @server.tool(annotations=READ_ONLY)
    def hiring_summary(
        dept_no: Annotated[
            str | None,
            Field(pattern=r"^d\d{3}$", description="Only employees whose first department was this one, e.g. d008."),
        ] = None,
        from_year: Annotated[int, Field(ge=FIRST_YEAR, le=LAST_YEAR)] = FIRST_YEAR,
        to_year: Annotated[int, Field(ge=FIRST_YEAR, le=LAST_YEAR)] = LAST_YEAR,
    ) -> HiringSummary:
        """Count hires per year, and how many of each year's hires were still employed on 2002-08-01.

        With dept_no, counts employees whose first department assignment was that department.
        """
        if from_year > to_year:
            raise invalid("from_year is after to_year.")
        department = department_name(db, dept_no) if dept_no else None
        sql = f"""
            WITH first_dept AS (
                SELECT emp_no, dept_no FROM (
                    SELECT emp_no, dept_no,
                           ROW_NUMBER() OVER (PARTITION BY emp_no ORDER BY from_date, to_date) AS rn
                    FROM dept_emp)
                WHERE rn = 1),
            current_staff AS (SELECT emp_no FROM dept_emp WHERE to_date = '{CURRENT_MARKER}')
            SELECT CAST(strftime('%Y', e.hire_date) AS INTEGER) AS year,
                   COUNT(*) AS hired,
                   SUM(e.emp_no IN current_staff) AS still_employed
            FROM employees e JOIN first_dept f ON f.emp_no = e.emp_no
            WHERE (:dept IS NULL OR f.dept_no = :dept) AND year BETWEEN :from_year AND :to_year
            GROUP BY year ORDER BY year
        """
        with db.read() as conn:
            rows = conn.execute(sql, {"dept": dept_no, "from_year": from_year, "to_year": to_year}).fetchall()
        years = [HiringYear(year=r["year"], hired=r["hired"], still_employed=r["still_employed"]) for r in rows]
        return HiringSummary(
            dept_no=dept_no,
            department=department,
            from_year=from_year,
            to_year=to_year,
            total_hired=sum(y.hired for y in years),
            years=years,
        )
