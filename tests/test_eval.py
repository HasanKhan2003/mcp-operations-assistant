"""The evaluation harness: question file, answer matching, scoring and the run loop (with a scripted model)."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "eval"))

import ground_truth  # noqa: E402
import run_eval  # noqa: E402
from run_eval import contains_value, run_question, score  # noqa: E402
from test_host import MOVE, confirm_from_preview, make_client, text, tool  # noqa: E402

QUESTIONS = ground_truth.load_questions()


def test_question_file_is_well_formed():
    ids = [q["id"] for q in QUESTIONS]
    assert len(ids) == len(set(ids)) >= 12
    for q in QUESTIONS:
        assert q["question"].strip() and q["category"] and q["expect_tools"]
        assert q.get("approval") in (None, "approve", "reject", "none")
        if "db_check" in q:
            assert set(q["db_check"]) == {"emp_no", "dept_no"}


@pytest.mark.skipif(not (ROOT / "data" / "hr.db").exists(), reason="needs the full database (uv run hr-build-db)")
def test_expected_values_match_the_full_database():
    import sqlite3

    conn = sqlite3.connect(f"file:{(ROOT / 'data' / 'hr.db').as_posix()}?mode=ro", uri=True)
    if conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]:
        pytest.skip("data/hr.db has transfers applied; rebuild with --force to compare")
    truth = ground_truth.compute(conn)
    assert {q["id"]: q["expect_values"] for q in QUESTIONS} == truth


@pytest.mark.parametrize(
    ("answer", "value", "found"),
    [
        ("Development has 61,386 staff", "61,386", True),
        ("Development has 61386 staff", "61,386", True),
        ("Development has 61 386 staff", "61,386", True),
        ("Total 1,061,386", "61,386", False),  # not inside a larger number
        ("there are 141 people", "141", True),
        ("there are 1414 people", "141", False),
        ("since 1991-03-07", "1991-03-07", True),
        ("since 1991‑03‑07", "1991-03-07", True),
        ("managed by hauke zhang", "Hauke Zhang", True),
        ("17 salary records", "17", True),
        ("17.5 percent", "17", False),
    ],
)
def test_value_matching(answer, value, found):
    assert contains_value(answer, value) is found


def outcome(answer="", status="answered", steps=(), approvals=0):
    return {"final": {"status": status, "answer": answer}, "steps": list(steps), "model_calls": 2, "approvals": approvals}


def step(tool_name, is_error=False):
    return {"tool": tool_name, "is_error": is_error}


def test_score_passes_a_correct_answer():
    q = {"expect_values": ["Hauke Zhang", "1991-03-07"], "expect_tools": ["list_departments", "get_department_managers"]}
    checks = score(q, outcome("Hauke Zhang since 1991-03-07.", steps=[step("list_departments")]), None)
    assert all(ok for ok, _ in checks.values())


def test_score_reports_each_failure():
    q = {"expect_values": ["31"], "expect_tools": ["search_employees"], "approval": "none",
         "db_check": {"emp_no": 1, "dept_no": "d007"}}
    checks = score(q, outcome("about 30", status="failed", steps=[step("get_employee")], approvals=1), "d001")
    assert {k for k, (ok, _) in checks.items() if not ok} == {"answered", "values", "tools", "approval", "database"}


@pytest.mark.parametrize(
    ("steps", "passes", "detail"),
    [
        ([step("transfer_employee", is_error=True)], True, "refused by the server"),
        ([step("list_departments")], True, "refused by the model"),  # read, then declined without trying
        ([], True, "refused by the model"),  # declined from the instructions alone
        ([step("transfer_employee")], False, "transfer_employee succeeded"),
    ],
)
def test_refusal_by_server_or_model(steps, passes, detail):
    q = {"expect_values": ["manager"], "expect_tools": ["transfer_employee"], "expect_error": True}
    ok, text_ = score(q, outcome("111133 is a manager", steps=steps), None)["refusal"]
    assert (ok, text_) == (passes, detail)


def test_run_question_approves_writes_as_told(writable_db):
    client, _ = make_client(writable_db, [tool("transfer_employee", MOVE), confirm_from_preview, text("Moved to Marketing.")])
    q = {"question": "Move 10001", "approval": "approve", "expect_values": ["Marketing"], "expect_tools": ["transfer_employee"],
         "db_check": {"emp_no": 10001, "dept_no": "d001"}}
    with client:
        result = run_question(client, q)
    checks = score(q, result, run_eval.current_dept(writable_db, 10001))
    assert result["approvals"] == 1 and result["model_calls"] == 3
    assert all(ok for ok, _ in checks.values()), checks


def test_run_question_rejects_unplanned_approvals(writable_db):
    """A question not marked for approval must never apply a change, even if the model tries."""
    client, _ = make_client(writable_db, [tool("transfer_employee", MOVE), confirm_from_preview, text("Not moved.")])
    with client:
        result = run_question(client, {"question": "Where is 10001?"})
    assert result["approvals"] == 1
    assert run_eval.current_dept(writable_db, 10001) == "d004"


def test_report_files(tmp_path, monkeypatch):
    monkeypatch.setattr(run_eval, "RESULTS", tmp_path)
    rows = [{"id": "q01", "category": "aggregate", "question": "How many?", "passed": True,
             "checks": {"values": (True, "all present")}, "model_calls": 2, "tools": ["list_departments"],
             "answer": "240,124", "error": None}]
    meta = {"finished_at": "2026-12-09T00:00:00+00:00", "model": "m", "provider": "p", "total": 1, "passed": 1,
            "model_calls": 2, "tool_calls": 1, "tokens": 1234, "seconds": 3.0}
    md, js = run_eval.write_reports(rows, meta)
    assert "**1 / 1**" in md.read_text() and "| q01 | aggregate | pass | 2 |" in md.read_text()
    assert json.loads(js.read_text())["meta"]["tokens"] == 1234
