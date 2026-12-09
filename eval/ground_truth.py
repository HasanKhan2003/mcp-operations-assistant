"""Compute each expected answer in questions.yaml with SQL and check the file agrees.

    uv run python eval/ground_truth.py              # uses data/hr.db
    uv run python eval/ground_truth.py --db other.db

Runs against a database with no transfers applied (a fresh build), since q13 changes data.
Exit code 0 when every expected value matches the SQL result, 1 otherwise.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).parent
C = "9999-01-01"  # "current" marker
END = "2002-08-01"


def fmt(n: float) -> str:
    return f"{round(n):,}"


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()


def compute(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Expected values per question id, from the data."""
    heads = dict(conn.execute("SELECT dept_no, COUNT(*) FROM dept_emp WHERE to_date = ? GROUP BY dept_no", (C,)))
    total = sum(heads.values())

    def manager(dept, day):
        return one(conn, """SELECT e.first_name || ' ' || e.last_name, m.from_date, m.to_date FROM dept_manager m
                            JOIN employees e ON e.emp_no = m.emp_no
                            WHERE m.dept_no = ? AND m.from_date <= ? AND m.to_date > ?""", dept, day, day)

    sales_name, sales_since, _ = manager("d007", END)
    pesch_start = one(conn, "SELECT from_date FROM dept_manager WHERE dept_no = 'd006' AND emp_no = 110854")[0]
    before = one(conn, """SELECT e.first_name || ' ' || e.last_name, m.to_date FROM dept_manager m
                          JOIN employees e ON e.emp_no = m.emp_no WHERE m.dept_no = 'd006' AND m.to_date = ?""",
                 pesch_start)
    dept_1997 = one(conn, "SELECT dept_no FROM dept_emp WHERE emp_no = 10010 AND from_date <= ? AND to_date > ?",
                    "1997-01-01", "1997-01-01")[0]
    dept_name = dict(conn.execute("SELECT dept_no, dept_name FROM departments"))

    by_title = dict(conn.execute(
        """SELECT t.title, AVG(s.salary) FROM dept_emp de
           CROSS JOIN titles t ON t.emp_no = de.emp_no AND t.to_date = ?
           CROSS JOIN salaries s ON s.emp_no = de.emp_no AND s.to_date = ?
           WHERE de.to_date = ? GROUP BY t.title""", (C, C, C)))
    dev_avg, dev_n = one(conn, """SELECT AVG(s.salary), COUNT(*) FROM dept_emp de
                                  CROSS JOIN salaries s ON s.emp_no = de.emp_no AND s.to_date = ?
                                  WHERE de.to_date = ? AND de.dept_no = 'd005'""", C, C)
    hired, still = one(conn, """SELECT COUNT(*), SUM(EXISTS(SELECT 1 FROM dept_emp d WHERE d.emp_no = e.emp_no
                                AND d.to_date = ?)) FROM employees e WHERE hire_date LIKE '1999%'""", C)
    facello = one(conn, """SELECT COUNT(*) FROM employees e JOIN dept_emp d ON d.emp_no = e.emp_no AND d.to_date = ?
                           WHERE e.last_name = 'Facello'""", C)[0]
    december = [r[0] for r in conn.execute(
        """SELECT e.emp_no FROM employees e JOIN dept_emp d ON d.emp_no = e.emp_no AND d.to_date = ?
           WHERE e.hire_date LIKE '1999-12%' ORDER BY e.emp_no""", (C,))]
    salaries = [r[0] for r in conn.execute("SELECT salary FROM salaries WHERE emp_no = 10001 ORDER BY from_date")]

    return {
        "q01": [fmt(heads["d005"]), fmt(heads["d004"]), fmt(heads["d007"]), fmt(total)],
        "q02": [sales_name, sales_since],
        "q03": [before[0], before[1]],
        "q04": [manager(dept_1997, "1997-01-01")[0], dept_name[dept_1997]],
        "q05": [fmt(by_title[t]) for t in ("Senior Staff", "Senior Engineer", "Manager", "Assistant Engineer")],
        "q06": [fmt(dev_avg), fmt(dev_n)],
        "q07": [fmt(hired), fmt(still)],
        "q08": [str(facello)],
        "q09": [str(len(december)), str(december[-1]), str(december[-3])],
        "q10": [fmt(salaries[0]), fmt(salaries[-1]), str(len(salaries))],
        "q11": [END],
        "q12": ["600000"] if one(conn, "SELECT 1 FROM employees WHERE emp_no = 600000") is None else ["EXISTS"],
        "q13": [dept_name["d001"]],
        "q14": [],
        "q15": ["manager"] if one(conn, "SELECT 1 FROM dept_manager WHERE emp_no = 111133 AND to_date = ?", C) else [],
    }


def load_questions(path: Path = HERE / "questions.yaml") -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=HERE.parent / "data" / "hr.db")
    args = parser.parse_args(argv)
    conn = sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True)
    truth = compute(conn)
    mismatches = 0
    for q in load_questions():
        expected, actual = q.get("expect_values", []), truth[q["id"]]
        ok = expected == actual
        mismatches += not ok
        print(f"{q['id']}  {'ok ' if ok else 'MISMATCH'}  yaml={expected}  sql={actual}")
    print("All expected values match the database." if not mismatches else f"{mismatches} question(s) differ.")
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
