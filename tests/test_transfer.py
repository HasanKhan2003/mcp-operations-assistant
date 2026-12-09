"""transfer_employee: preview, confirmation token, rules, audit log and rollback.

Each test gets its own copy of the fixture database (``writable_db``).
"""

import sqlite3

import pytest
from mcp import Client

from hr_mcp.db import Database
from hr_mcp.server import create_server
from hr_mcp.tools.write import TOKEN_TTL_SECONDS, TokenSigner


class FakeClock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def server(writable_db, clock):
    return create_server(writable_db, signer=TokenSigner(key=b"k" * 32, clock=clock))


async def call(server, args, tool="transfer_employee"):
    async with Client(server) as client:
        return await client.call_tool(tool, args)


async def ok(server, args, tool="transfer_employee"):
    result = await call(server, args, tool)
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def refused(server, args):
    result = await call(server, args)
    assert result.is_error
    return result.content[0].text


def assignments(db_path, emp_no):
    with sqlite3.connect(db_path) as conn:
        return conn.execute(
            "SELECT dept_no, from_date, to_date FROM dept_emp WHERE emp_no = ? ORDER BY from_date", (emp_no,)
        ).fetchall()


def audit_rows(db_path):
    with sqlite3.connect(db_path) as conn:
        return conn.execute("SELECT tool, emp_no, before_json, after_json FROM audit_log").fetchall()


MOVE = {"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2002-08-01"}


async def test_write_tool_is_annotated_as_changing_data(server):
    async with Client(server) as client:
        tool = next(t for t in (await client.list_tools()).tools if t.name == "transfer_employee")
    assert tool.annotations.read_only_hint is False
    assert tool.annotations.destructive_hint is True
    assert "CHANGES DATA" in tool.description


async def test_preview_changes_nothing(server, writable_db):
    before = assignments(writable_db, 10001)
    preview = await ok(server, MOVE)
    assert preview["status"] == "preview"
    assert preview["from_dept_no"] == "d004" and preview["to_dept_no"] == "d001"
    assert preview["confirm_token"] and preview["expires_at"]
    assert any("End the current assignment" in c for c in preview["changes"])
    assert assignments(writable_db, 10001) == before
    assert audit_rows(writable_db) == []


async def test_confirmed_transfer_is_applied_and_audited(server, writable_db):
    preview = await ok(server, MOVE)
    applied = await ok(server, {**MOVE, "confirm_token": preview["confirm_token"]})
    assert applied["status"] == "applied" and applied["audit_id"] == 1
    assert assignments(writable_db, 10001) == [
        ("d004", "1986-06-26", "2002-08-01"),
        ("d001", "2002-08-01", "9999-01-01"),
    ]
    [(tool, emp_no, before, after)] = audit_rows(writable_db)
    assert (tool, emp_no) == ("transfer_employee", 10001)
    assert '"d004"' in before and '"opened": {"dept_no": "d001"' in after


async def test_read_tools_see_the_transfer(server):
    preview = await ok(server, MOVE)
    await ok(server, {**MOVE, "confirm_token": preview["confirm_token"]})
    employee = await ok(server, {"emp_no": 10001}, tool="get_employee")
    assert employee["current_dept_no"] == "d001"
    manager = await ok(server, {"emp_no": 10001}, tool="get_employee_manager")
    assert manager["manager"]["emp_no"] == 10008  # Marketing's manager
    departments = await ok(server, {}, tool="list_departments")
    headcounts = {d["dept_no"]: d["headcount"] for d in departments["departments"]}
    assert headcounts["d001"] == 3 and headcounts["d004"] == 3


async def test_token_is_single_use(server):
    preview = await ok(server, MOVE)
    await ok(server, {**MOVE, "confirm_token": preview["confirm_token"]})
    # The employee is now in d001, so the same arguments fail the rules before the token is even checked.
    text = await refused(server, {**MOVE, "confirm_token": preview["confirm_token"]})
    assert "already in d001" in text


async def test_token_is_tied_to_the_previewed_arguments(server, writable_db):
    preview = await ok(server, MOVE)
    for changed in ({"to_dept_no": "d002"}, {"effective_date": "2002-07-01"}):
        text = await refused(server, {**MOVE, **changed, "confirm_token": preview["confirm_token"]})
        assert "does not match this transfer" in text
    assert audit_rows(writable_db) == []


async def test_token_expires(server, clock, writable_db):
    preview = await ok(server, MOVE)
    clock.now += TOKEN_TTL_SECONDS + 1
    assert "expired" in await refused(server, {**MOVE, "confirm_token": preview["confirm_token"]})
    assert audit_rows(writable_db) == []


async def test_token_from_another_server_process_is_refused(server, writable_db, clock):
    other = create_server(writable_db, signer=TokenSigner(key=b"x" * 32, clock=clock))
    preview = await ok(other, MOVE)
    assert "does not match" in await refused(server, {**MOVE, "confirm_token": preview["confirm_token"]})


async def test_garbage_token_is_refused(server):
    assert "not valid" in await refused(server, {**MOVE, "confirm_token": "made-up"})


async def test_token_no_longer_applies_if_the_employee_moved_meanwhile(server, writable_db):
    stale = await ok(server, {"emp_no": 10001, "to_dept_no": "d002", "effective_date": "2002-08-01"})
    first = await ok(server, {"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2002-07-01"})
    await ok(server, {"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2002-07-01",
                      "confirm_token": first["confirm_token"]})
    text = await refused(server, {"emp_no": 10001, "to_dept_no": "d002", "effective_date": "2002-08-01",
                                  "confirm_token": stale["confirm_token"]})
    assert "does not match" in text
    assert len(audit_rows(writable_db)) == 1


async def test_transfer_back_to_a_former_department(server, writable_db):
    """10006 left Finance (d002) in 1995; moving them back needs the widened dept_emp key."""
    args = {"emp_no": 10006, "to_dept_no": "d002", "effective_date": "2002-08-01"}
    preview = await ok(server, args)
    await ok(server, {**args, "confirm_token": preview["confirm_token"]})
    assert [a[0] for a in assignments(writable_db, 10006)] == ["d002", "d003", "d002"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({"emp_no": 10001, "to_dept_no": "d004"}, "already in d004"),
        ({"emp_no": 10007, "to_dept_no": "d001"}, "former employee"),
        ({"emp_no": 10010, "to_dept_no": "d001"}, "current manager of d004"),
        ({"emp_no": 10006, "to_dept_no": "d001", "effective_date": "1995-01-01"}, "must be after 1995-01-01"),
        ({"emp_no": 10006, "to_dept_no": "d001", "effective_date": "1994-01-01"}, "must be after 1995-01-01"),
        ({"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2003-01-01"}, "outside the data"),
        ({"emp_no": 10001, "to_dept_no": "d099"}, "no department d099"),
        ({"emp_no": 99, "to_dept_no": "d001"}, "no employee 99"),
        ({"emp_no": 10001}, "to_dept_no: Field required"),
        ({"emp_no": 10001, "to_dept_no": "d001", "effective_date": "soon"}, "effective_date"),
    ],
)
async def test_transfers_that_break_a_rule_are_refused(server, writable_db, args, expected):
    full = {"effective_date": "2002-08-01", **args}
    text = await refused(server, full)
    assert expected in text
    assert audit_rows(writable_db) == []


async def test_failure_part_way_rolls_back_everything(server, writable_db):
    """If the audit insert fails, the department change made just before it must not stay."""
    preview = await ok(server, MOVE)
    before = assignments(writable_db, 10001)
    with sqlite3.connect(writable_db) as conn:
        conn.execute("ALTER TABLE audit_log RENAME TO audit_log_gone")
    result = await call(server, {**MOVE, "confirm_token": preview["confirm_token"]})
    assert result.is_error
    assert result.content[0].text == "Error executing tool transfer_employee"  # no internals leaked
    assert assignments(writable_db, 10001) == before


def test_read_connection_cannot_write(writable_db):
    db = Database(writable_db)
    with db.read() as conn, pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM employees")
