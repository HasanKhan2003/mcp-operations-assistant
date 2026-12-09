"""Tests for the database build: loading, checks, and failure handling."""

import sqlite3

import fixture_data
import pytest

from hr_mcp import build_db
from hr_mcp.build_db import BuildError, build, check_dump_text, download_dumps


def connect(path):
    return sqlite3.connect(path)


def test_row_counts_match_fixture(fixture_db):
    with connect(fixture_db) as conn:
        assert build_db.table_counts(conn) == fixture_data.expected_counts()


def test_meta_records_data_end_and_source(fixture_db):
    with connect(fixture_db) as conn:
        meta = dict(conn.execute("SELECT key, value FROM meta"))
    assert meta["data_end_date"] == fixture_data.DATA_END_DATE
    assert meta["current_marker"] == "9999-01-01"
    assert meta["source_commit"] == build_db.SOURCE_COMMIT
    assert meta["license"] == "CC BY-SA 3.0"


def test_indexes_created(fixture_db):
    with connect(fixture_db) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"idx_employees_last_name", "idx_dept_emp_dept_dates", "idx_salaries_emp_dates"} <= names


def test_foreign_keys_hold(fixture_db):
    with connect(fixture_db) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_audit_log_starts_empty(fixture_db):
    with connect(fixture_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0


def test_employee_can_return_to_a_former_department(writable_db):
    """The widened dept_emp key allows a second stint in the same department."""
    with connect(writable_db) as conn:
        conn.execute("INSERT INTO dept_emp VALUES (10006, 'd002', '2002-08-01', '9999-01-01')")
        rows = conn.execute("SELECT COUNT(*) FROM dept_emp WHERE emp_no = 10006 AND dept_no = 'd002'").fetchone()
    assert rows[0] == 2


@pytest.mark.parametrize(
    "text",
    [
        "DROP TABLE employees;",
        "INSERT INTO `salaries` VALUES (1,2,'a','b');",  # right syntax, wrong table
        "INSERT INTO `employees` VALUES (1);\nDELETE FROM employees;",
        "INSERT INTO `employees` VALUES (1,'a');DROP TABLE employees;",  # second statement on a row line
        "(1,'a'),\n(2,'b');UPDATE employees SET gender = 'X';",
    ],
)
def test_dump_check_rejects_anything_but_inserts(text):
    with pytest.raises(BuildError):
        check_dump_text(text, "employees", "load_employees.dump")


def test_dump_check_accepts_source_format():
    check_dump_text(fixture_data.dump_text("employees", fixture_data.EMPLOYEES), "employees", "x.dump")


def test_wrong_row_counts_fail_and_leave_no_file(tmp_path):
    raw = tmp_path / "raw"
    fixture_data.write_dumps(raw)
    out = tmp_path / "hr.db"
    with pytest.raises(BuildError, match="row counts"):
        build(raw, out)  # default expects the full published counts
    assert not out.exists()
    assert not list(tmp_path.glob("*.building"))


def test_broken_reference_fails(tmp_path):
    raw = tmp_path / "raw"
    fixture_data.write_dumps(raw)
    bad_rows = fixture_data.DEPT_EMP + [(99999, "d001", "2000-01-01", "9999-01-01")]
    (raw / "load_dept_emp.dump").write_text(fixture_data.dump_text("dept_emp", bad_rows))
    with pytest.raises(BuildError, match="reference missing"):
        build(raw, tmp_path / "hr.db", expected_counts=None)
    assert not (tmp_path / "hr.db").exists()


def test_overlapping_assignments_fail(tmp_path):
    """Two departments at once for one person would break the tools' counts."""
    raw = tmp_path / "raw"
    fixture_data.write_dumps(raw)
    bad_rows = fixture_data.DEPT_EMP + [(10001, "d001", "1990-01-01", "1991-01-01")]  # inside 10001's d004 spell
    (raw / "load_dept_emp.dump").write_text(fixture_data.dump_text("dept_emp", bad_rows))
    with pytest.raises(BuildError, match="dept_emp: 1 records overlap"):
        build(raw, tmp_path / "hr.db", expected_counts=None)


def test_missing_dump_fails(tmp_path):
    raw = tmp_path / "raw"
    fixture_data.write_dumps(raw)
    (raw / "load_titles.dump").unlink()
    with pytest.raises(BuildError, match="missing"):
        build(raw, tmp_path / "hr.db", expected_counts=None)


def test_checksum_mismatch_is_reported(tmp_path):
    """A corrupted or changed download is caught before it is loaded."""
    fixture_data.write_dumps(tmp_path)  # same names as the real files, different bytes
    with pytest.raises(BuildError, match="checksum mismatch"):
        download_dumps(tmp_path)


def test_main_skips_existing_database(fixture_db, capsys):
    assert build_db.main(["--out", str(fixture_db), "--no-download"]) == 0
    assert "already exists" in capsys.readouterr().out


def test_main_reports_failure_cleanly(tmp_path, capsys):
    code = build_db.main(["--out", str(tmp_path / "hr.db"), "--raw-dir", str(tmp_path / "none"), "--no-download"])
    assert code == 1
    assert "Build failed" in capsys.readouterr().err
