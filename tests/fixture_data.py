"""A small HR dataset in the same dump format as the real source.

Ten employees in four departments, chosen so tests can cover every case the
tools handle: current and former staff, a past transfer, a change of title,
salary history, and a department whose manager changed.
"""

from pathlib import Path

C = "9999-01-01"  # "current" marker used by the source data

DEPARTMENTS = [
    ("d001", "Marketing"),
    ("d002", "Finance"),
    ("d003", "Human Resources"),
    ("d004", "Production"),
]

EMPLOYEES = [
    # emp_no, birth_date, first_name, last_name, gender, hire_date
    (10001, "1953-09-02", "Georgi", "Facello", "M", "1986-06-26"),
    (10002, "1964-06-02", "Bezalel", "Simmel", "F", "1985-11-21"),
    (10003, "1959-12-03", "Parto", "Bamford", "M", "1985-01-01"),
    (10004, "1954-05-01", "Chirstian", "Koblick", "M", "1986-12-01"),
    (10005, "1955-01-21", "Kyoichi", "Maliniak", "M", "1989-09-12"),
    (10006, "1953-04-20", "Anneke", "Preusig", "F", "1990-01-01"),
    (10007, "1957-05-23", "Tzvetan", "Zielinski", "F", "1989-02-10"),
    (10008, "1958-02-19", "Saniya", "Kalloufi", "M", "1991-10-01"),
    (10009, "1952-04-19", "Sumant", "Peac", "F", "1985-02-18"),
    (10010, "1963-06-01", "Duangkaew", "Piveteau", "F", "1989-08-24"),
]

DEPT_EMP = [
    # emp_no, dept_no, from_date, to_date
    (10001, "d004", "1986-06-26", C),
    (10002, "d001", "1996-08-03", C),
    (10003, "d004", "1985-01-01", C),
    (10004, "d004", "1986-12-01", C),
    (10005, "d003", "1989-09-12", C),
    (10006, "d002", "1990-01-01", "1995-01-01"),  # transferred out of Finance
    (10006, "d003", "1995-01-01", C),
    (10007, "d004", "1989-02-10", "2000-01-01"),  # left the company
    (10008, "d001", "1991-10-01", C),
    (10009, "d002", "1985-02-18", C),
    (10010, "d004", "1989-08-24", C),
]

DEPT_MANAGER = [
    (10008, "d001", "1991-10-01", C),
    (10009, "d002", "1985-02-18", C),
    (10005, "d003", "1989-09-12", C),
    (10003, "d004", "1985-01-01", "1996-01-03"),  # previous Production manager
    (10010, "d004", "1996-01-03", C),
]

TITLES = [
    # emp_no, title, from_date, to_date
    (10001, "Engineer", "1986-06-26", "1995-06-26"),
    (10001, "Senior Engineer", "1995-06-26", C),
    (10002, "Staff", "1996-08-03", C),
    (10003, "Manager", "1985-01-01", "1996-01-03"),
    (10003, "Senior Engineer", "1996-01-03", C),
    (10004, "Engineer", "1986-12-01", C),
    (10005, "Manager", "1989-09-12", C),
    (10006, "Senior Staff", "1990-01-01", C),
    (10007, "Engineer", "1989-02-10", "2000-01-01"),
    (10008, "Manager", "1991-10-01", C),
    (10009, "Manager", "1985-02-18", C),
    (10010, "Manager", "1996-01-03", C),
    (10010, "Engineer", "1989-08-24", "1996-01-03"),
]

SALARIES = [
    # emp_no, salary, from_date, to_date
    (10001, 60117, "1986-06-26", "1995-06-26"),
    (10001, 74057, "1995-06-26", "2001-06-22"),
    (10001, 88958, "2001-06-22", C),
    (10002, 65828, "1996-08-03", "2001-08-02"),
    (10002, 72527, "2001-08-02", C),
    (10003, 40006, "1985-01-01", "1996-01-03"),
    (10003, 43311, "1996-01-03", C),
    (10004, 40054, "1986-12-01", C),
    (10005, 78228, "1989-09-12", "2002-08-01"),
    (10005, 94692, "2002-08-01", C),
    (10006, 40000, "1990-01-01", C),
    (10007, 56724, "1989-02-10", "2000-01-01"),
    (10008, 46671, "1991-10-01", C),
    (10009, 60929, "1985-02-18", C),
    (10010, 72488, "1989-08-24", C),
]

# Latest real date in this fixture (10005's salary change).
DATA_END_DATE = "2002-08-01"

TABLE_ROWS = {
    "departments": DEPARTMENTS,
    "employees": EMPLOYEES,
    "dept_emp": DEPT_EMP,
    "dept_manager": DEPT_MANAGER,
    "titles": TITLES,
    "salaries": SALARIES,
}

# Same file names as the real source; the three salary files are split like the original.
FILES = {
    "load_departments.dump": ("departments", DEPARTMENTS),
    "load_employees.dump": ("employees", EMPLOYEES),
    "load_dept_emp.dump": ("dept_emp", DEPT_EMP),
    "load_dept_manager.dump": ("dept_manager", DEPT_MANAGER),
    "load_titles.dump": ("titles", TITLES),
    "load_salaries1.dump": ("salaries", SALARIES[:5]),
    "load_salaries2.dump": ("salaries", SALARIES[5:10]),
    "load_salaries3.dump": ("salaries", SALARIES[10:]),
}


def _sql_value(value) -> str:
    return str(value) if isinstance(value, int) else "'" + str(value).replace("'", "''") + "'"


def dump_text(table: str, rows, rows_on_next_line: bool = False) -> str:
    """Format rows the way the source dumps do: one INSERT, one row per line.

    The source has both layouts: the first row on the INSERT line
    (load_employees.dump) or starting on the next line (load_departments.dump).
    """
    lines = ["(" + ",".join(_sql_value(v) for v in row) + ")" for row in rows]
    separator = "\n" if rows_on_next_line else " "
    return f"INSERT INTO `{table}` VALUES" + separator + ",\n".join(lines) + ";\n"


def write_dumps(raw_dir: Path) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    for name, (table, rows) in FILES.items():
        text = dump_text(table, rows, rows_on_next_line=(table == "departments"))
        (raw_dir / name).write_text(text, encoding="utf-8")


def expected_counts() -> dict[str, int]:
    return {table: len(rows) for table, rows in TABLE_ROWS.items()}
