"""Database schema shared by the build script, the server and the tests.

The six source tables follow the MySQL "employees" sample database. Two
changes from the original, both recorded in DECISIONS.md:

* ``dept_emp`` uses (emp_no, dept_no, from_date) as its primary key instead of
  (emp_no, dept_no). With the original key an employee could never be
  transferred back to a department they had worked in before.
* Two tables are added: ``meta`` (facts about the dataset, such as the date the
  data ends) and ``audit_log`` (one row for every change made through the
  server).
"""

import sqlite3

# Marker the source data uses in ``to_date`` for "still true today".
CURRENT_MARKER = "9999-01-01"

TABLES = """
CREATE TABLE IF NOT EXISTS departments (
    dept_no     TEXT PRIMARY KEY,
    dept_name   TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS employees (
    emp_no      INTEGER PRIMARY KEY,
    birth_date  TEXT NOT NULL,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    gender      TEXT NOT NULL CHECK (gender IN ('M', 'F')),
    hire_date   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dept_emp (
    emp_no      INTEGER NOT NULL REFERENCES employees (emp_no),
    dept_no     TEXT    NOT NULL REFERENCES departments (dept_no),
    from_date   TEXT    NOT NULL,
    to_date     TEXT    NOT NULL,
    PRIMARY KEY (emp_no, dept_no, from_date)
);

CREATE TABLE IF NOT EXISTS dept_manager (
    emp_no      INTEGER NOT NULL REFERENCES employees (emp_no),
    dept_no     TEXT    NOT NULL REFERENCES departments (dept_no),
    from_date   TEXT    NOT NULL,
    to_date     TEXT    NOT NULL,
    PRIMARY KEY (emp_no, dept_no)
);

CREATE TABLE IF NOT EXISTS titles (
    emp_no      INTEGER NOT NULL REFERENCES employees (emp_no),
    title       TEXT    NOT NULL,
    from_date   TEXT    NOT NULL,
    to_date     TEXT,
    PRIMARY KEY (emp_no, title, from_date)
);

CREATE TABLE IF NOT EXISTS salaries (
    emp_no      INTEGER NOT NULL REFERENCES employees (emp_no),
    salary      INTEGER NOT NULL,
    from_date   TEXT    NOT NULL,
    to_date     TEXT    NOT NULL,
    PRIMARY KEY (emp_no, from_date)
);

CREATE TABLE IF NOT EXISTS meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL,
    tool        TEXT    NOT NULL,
    emp_no      INTEGER NOT NULL,
    before_json TEXT    NOT NULL,
    after_json  TEXT    NOT NULL
);
"""

# Created after loading: building indexes once on full tables is faster than
# keeping them up to date row by row during the bulk insert.
INDEXES = """
CREATE INDEX IF NOT EXISTS idx_employees_last_name  ON employees (last_name);
CREATE INDEX IF NOT EXISTS idx_employees_first_name ON employees (first_name);
CREATE INDEX IF NOT EXISTS idx_employees_hire_date  ON employees (hire_date);
CREATE INDEX IF NOT EXISTS idx_dept_emp_dept_dates  ON dept_emp (dept_no, to_date, from_date);
CREATE INDEX IF NOT EXISTS idx_dept_emp_emp_dates   ON dept_emp (emp_no, to_date);
CREATE INDEX IF NOT EXISTS idx_dept_manager_dept    ON dept_manager (dept_no, from_date);
CREATE INDEX IF NOT EXISTS idx_titles_emp_dates     ON titles (emp_no, to_date);
CREATE INDEX IF NOT EXISTS idx_titles_title_dates   ON titles (title, to_date);
CREATE INDEX IF NOT EXISTS idx_salaries_emp_dates   ON salaries (emp_no, to_date);
CREATE INDEX IF NOT EXISTS idx_salaries_dates       ON salaries (to_date, from_date);
"""

SOURCE_TABLES = ("departments", "employees", "dept_emp", "dept_manager", "titles", "salaries")


def create_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(TABLES)


def create_indexes(conn: sqlite3.Connection) -> None:
    conn.executescript(INDEXES)
