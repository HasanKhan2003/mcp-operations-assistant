"""Linked-record and summary tools, against the fixture database.

Expected figures are worked out by hand from tests/fixture_data.py.
"""

import pytest

from hr_mcp.server import create_server
from test_read_tools import error_text, ok


@pytest.fixture
def server(fixture_db):
    return create_server(fixture_db)


# --- get_department_managers --------------------------------------------------------------------


async def test_department_manager_history(server):
    data = await ok(server, "get_department_managers", {"dept_no": "d004"})
    assert [(m["emp_no"], m["from_date"], m["to_date"]) for m in data["managers"]] == [
        (10003, "1985-01-01", "1996-01-03"),
        (10010, "1996-01-03", None),
    ]


async def test_department_manager_unknown_department(server):
    assert "Not found" in await error_text(server, "get_department_managers", {"dept_no": "d077"})


# --- get_employee_manager -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("emp_no", "on_date", "dept_no", "manager"),
    [
        (10001, None, "d004", 10010),  # today: Production's current manager
        (10001, "1990-01-01", "d004", 10003),  # before the change of manager in 1996
        (10006, "1992-01-01", "d002", 10009),  # before the transfer: Finance
        (10006, "2000-01-01", "d003", 10005),  # after the transfer: Human Resources
        (10006, "1995-01-01", "d003", 10005),  # the transfer day counts as the new department
    ],
)
async def test_manager_follows_transfers_and_manager_changes(server, emp_no, on_date, dept_no, manager):
    args = {"emp_no": emp_no, **({"on_date": on_date} if on_date else {})}
    data = await ok(server, "get_employee_manager", args)
    assert (data["dept_no"], data["manager"]["emp_no"]) == (dept_no, manager)
    assert data["is_own_manager"] is False


async def test_manager_of_a_manager_is_themselves(server):
    data = await ok(server, "get_employee_manager", {"emp_no": 10010})
    assert data["is_own_manager"] is True


async def test_manager_for_someone_who_had_left(server):
    text = await error_text(server, "get_employee_manager", {"emp_no": 10007})
    assert "not in any department on 2002-08-01" in text
    assert "1989-02-10 to 2000-01-01" in text


async def test_manager_before_first_assignment(server):
    """10002 was hired in 1985 but has no department until 1996, a pattern common in the real data."""
    text = await error_text(server, "get_employee_manager", {"emp_no": 10002, "on_date": "1990-01-01"})
    assert "1996-08-03 to now" in text


async def test_manager_unknown_employee(server):
    assert "Not found" in await error_text(server, "get_employee_manager", {"emp_no": 5})


# --- salary_summary -----------------------------------------------------------------------------


def as_rows(data):
    return {g["dept_no"] or g["group"]: (g["employees"], g["min_salary"], g["avg_salary"], g["max_salary"]) for g in data["groups"]}


async def test_salary_by_department(server):
    data = await ok(server, "salary_summary")
    assert as_rows(data) == {
        "d001": (2, 46671, 59599, 72527),
        "d002": (1, 60929, 60929, 60929),
        "d003": (2, 40000, 67346, 94692),
        "d004": (4, 40054, 61203, 88958),
    }
    overall = data["overall"]
    assert (overall["employees"], overall["min_salary"], overall["avg_salary"], overall["max_salary"]) == (
        9, 40000, 62181, 94692,
    )


async def test_salary_by_title(server):
    data = await ok(server, "salary_summary", {"group_by": "title"})
    rows = as_rows(data)
    assert rows["Manager"] == (4, 46671, 68695, 94692)
    assert rows["Senior Engineer"][0] == 2
    assert sum(r[0] for r in rows.values()) == data["overall"]["employees"] == 9


async def test_salary_by_title_within_department(server):
    data = await ok(server, "salary_summary", {"group_by": "title", "dept_no": "d004"})
    assert {k: v[0] for k, v in as_rows(data).items()} == {"Engineer": 1, "Manager": 1, "Senior Engineer": 2}


async def test_salary_uses_the_amount_in_force_on_the_date(server):
    """10005's raise starts on 2002-08-01, so the day before shows the old salary."""
    before = await ok(server, "salary_summary", {"dept_no": "d003", "as_of": "2002-07-31"})
    after = await ok(server, "salary_summary", {"dept_no": "d003"})
    assert before["overall"]["max_salary"] == 78228
    assert after["overall"]["max_salary"] == 94692


async def test_salary_with_nobody_employed(server):
    text = await error_text(server, "salary_summary", {"dept_no": "d001", "as_of": "1986-01-01"})
    assert "no employees" in text


# --- hiring_summary -----------------------------------------------------------------------------


async def test_hiring_per_year(server):
    data = await ok(server, "hiring_summary")
    years = {y["year"]: (y["hired"], y["still_employed"]) for y in data["years"]}
    assert years == {1985: (3, 3), 1986: (2, 2), 1989: (3, 2), 1990: (1, 1), 1991: (1, 1)}
    assert data["total_hired"] == 10


async def test_hiring_by_first_department(server):
    data = await ok(server, "hiring_summary", {"dept_no": "d002"})  # 10009 and 10006 started in Finance
    assert data["department"] == "Finance"
    assert [(y["year"], y["hired"]) for y in data["years"]] == [(1985, 1), (1990, 1)]


async def test_hiring_year_range(server):
    data = await ok(server, "hiring_summary", {"from_year": 1989, "to_year": 1990})
    assert data["total_hired"] == 4


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({"from_year": 2000, "to_year": 1990}, "from_year is after to_year"),
        ({"from_year": 1970}, "from_year: Input should be greater than or equal to 1985"),
    ],
)
async def test_hiring_bad_years(server, args, expected):
    assert expected in await error_text(server, "hiring_summary", args)
