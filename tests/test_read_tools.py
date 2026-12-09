"""Read tools, called through a real MCP client session against the fixture database.

Expected values come from tests/fixture_data.py: on 2002-08-01 Marketing (d001)
has 2 people, Finance (d002) 1, Human Resources (d003) 2 and Production (d004) 4.
10006 moved from Finance to HR in 1995; 10007 left Production in 2000;
Production's manager changed from 10003 to 10010 in 1996.
"""

import pytest
from mcp import Client

from hr_mcp.server import create_server

READ_TOOLS = {"list_departments", "search_employees", "get_employee", "list_department_employees"}


@pytest.fixture
def server(fixture_db):
    return create_server(fixture_db)


async def call(server, tool, args=None):
    async with Client(server) as client:
        return await client.call_tool(tool, args or {})


async def ok(server, tool, args=None):
    result = await call(server, tool, args)
    assert not result.is_error, result.content[0].text
    return result.structured_content


async def error_text(server, tool, args=None):
    result = await call(server, tool, args)
    assert result.is_error
    return result.content[0].text


async def all_pages(server, tool, args):
    """Follow next_cursor to the end and return every employee number, in order."""
    seen, cursor = [], None
    while True:
        page = await ok(server, tool, {**args, **({"cursor": cursor} if cursor else {})})
        seen += [e["emp_no"] for e in page["employees"]]
        cursor = page["next_cursor"]
        if cursor is None:
            return seen, page["total_count"]


# --- tool listing -------------------------------------------------------------------------------


async def test_tools_are_listed_as_read_only_and_closed(server):
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert READ_TOOLS <= set(tools)
    for name in READ_TOOLS:
        tool = tools[name]
        assert tool.annotations.read_only_hint is True
        assert tool.input_schema["additionalProperties"] is False
        assert tool.description and tool.output_schema


# --- list_departments ---------------------------------------------------------------------------


async def test_list_departments_defaults_to_data_end(server):
    data = await ok(server, "list_departments")
    assert data["as_of"] == "2002-08-01"
    by_code = {d["dept_no"]: d for d in data["departments"]}
    assert {k: v["headcount"] for k, v in by_code.items()} == {"d001": 2, "d002": 1, "d003": 2, "d004": 4}
    assert by_code["d004"]["manager"] == {"emp_no": 10010, "name": "Duangkaew Piveteau", "since": "1996-01-03"}


async def test_list_departments_on_a_past_date(server):
    data = await ok(server, "list_departments", {"as_of": "1990-06-01"})
    by_code = {d["dept_no"]: d for d in data["departments"]}
    assert by_code["d002"]["headcount"] == 2  # 10006 was still in Finance
    assert by_code["d004"]["headcount"] == 5  # 10007 had not left yet
    assert by_code["d004"]["manager"]["emp_no"] == 10003


async def test_dates_outside_the_data_are_refused(server):
    assert "outside the data" in await error_text(server, "list_departments", {"as_of": "2010-01-01"})
    assert "outside the data" in await error_text(server, "list_departments", {"as_of": "1970-01-01"})


# --- search_employees ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["facello", "FACELLO", "georgi", "geor fac", "Georgi Facello"])
async def test_search_by_name_is_case_insensitive_prefix(server, name):
    data = await ok(server, "search_employees", {"name": name})
    assert [e["emp_no"] for e in data["employees"]] == [10001]


async def test_search_name_wildcards_are_literal(server):
    data = await ok(server, "search_employees", {"name": "%", "status": "all"})
    assert data["total_count"] == 0


async def test_search_defaults_to_current_staff(server):
    data = await ok(server, "search_employees", {"limit": 50})
    assert data["total_count"] == 9
    assert 10007 not in [e["emp_no"] for e in data["employees"]]


async def test_search_former_staff(server):
    data = await ok(server, "search_employees", {"status": "former"})
    assert data["total_count"] == 1
    former = data["employees"][0]
    assert former["emp_no"] == 10007
    assert former["left_on"] == "2000-01-01"
    assert former["dept_no"] == "d004"
    assert former["title"] == "Engineer"


async def test_search_by_department_and_title(server):
    data = await ok(server, "search_employees", {"dept_no": "d004"})
    assert [e["emp_no"] for e in data["employees"]] == [10001, 10003, 10004, 10010]
    managers = await ok(server, "search_employees", {"title": "Manager"})
    assert [e["emp_no"] for e in managers["employees"]] == [10005, 10008, 10009, 10010]  # 10003 no longer
    former_engineers = await ok(server, "search_employees", {"title": "Engineer", "status": "former"})
    assert [e["emp_no"] for e in former_engineers["employees"]] == [10007]


async def test_search_by_hire_dates_and_gender(server):
    data = await ok(server, "search_employees", {"hired_from": "1989-01-01", "hired_to": "1990-12-31", "gender": "F"})
    assert [e["emp_no"] for e in data["employees"]] == [10006, 10010]


async def test_search_department_reflects_transfer(server):
    data = await ok(server, "search_employees", {"name": "preusig"})
    assert data["employees"][0]["dept_no"] == "d003"


async def test_paging_returns_every_match_once(server):
    seen, total = await all_pages(server, "search_employees", {"status": "all", "limit": 3})
    assert total == 10
    assert seen == sorted(seen) and len(seen) == len(set(seen)) == 10


async def test_cursor_from_other_filters_is_refused(server):
    first = await ok(server, "search_employees", {"status": "all", "limit": 3})
    text = await error_text(server, "search_employees", {"status": "current", "limit": 3, "cursor": first["next_cursor"]})
    assert "different filters" in text


async def test_garbage_cursor_is_refused(server):
    assert "cursor is not valid" in await error_text(server, "search_employees", {"cursor": "not-a-cursor"})


async def test_hire_range_backwards_is_refused(server):
    text = await error_text(server, "search_employees", {"hired_from": "1995-01-01", "hired_to": "1990-01-01"})
    assert "hired_from is after hired_to" in text


async def test_unknown_department_lists_valid_codes(server):
    text = await error_text(server, "search_employees", {"dept_no": "d099"})
    assert "d004 Production" in text


# --- get_employee -------------------------------------------------------------------------------


async def test_get_employee_with_transfer_history(server):
    data = await ok(server, "get_employee", {"emp_no": 10006})
    assert data["status"] == "current" and data["left_on"] is None
    assert data["current_dept_no"] == "d003"
    assert [(d["dept_no"], d["to_date"]) for d in data["departments"]] == [("d002", "1995-01-01"), ("d003", None)]


async def test_get_employee_salary_and_title_history(server):
    data = await ok(server, "get_employee", {"emp_no": 10001})
    assert [s["salary"] for s in data["salaries"]] == [60117, 74057, 88958]
    assert data["current_salary"] == 88958
    assert data["current_title"] == "Senior Engineer"
    assert data["titles"][-1]["to_date"] is None


async def test_get_former_employee(server):
    data = await ok(server, "get_employee", {"emp_no": 10007})
    assert data["status"] == "former" and data["left_on"] == "2000-01-01"
    assert data["current_dept_no"] is None and data["current_salary"] is None


async def test_get_unknown_employee(server):
    text = await error_text(server, "get_employee", {"emp_no": 424242})
    assert "Not found" in text and "search_employees" in text


# --- list_department_employees ------------------------------------------------------------------


async def test_department_members_now_with_titles(server):
    data = await ok(server, "list_department_employees", {"dept_no": "d004"})
    assert data["total_count"] == 4
    titles = {e["emp_no"]: e["title"] for e in data["employees"]}
    assert titles[10003] == "Senior Engineer"


async def test_department_members_in_the_past(server):
    data = await ok(server, "list_department_employees", {"dept_no": "d004", "as_of": "1990-06-01"})
    titles = {e["emp_no"]: e["title"] for e in data["employees"]}
    assert set(titles) == {10001, 10003, 10004, 10007, 10010}
    assert titles[10003] == "Manager"


async def test_department_members_paging(server):
    seen, total = await all_pages(server, "list_department_employees", {"dept_no": "d004", "limit": 3})
    assert total == 4 and seen == [10001, 10003, 10004, 10010]


async def test_department_unknown(server):
    assert "Not found" in await error_text(server, "list_department_employees", {"dept_no": "d999"})


# --- argument checking (HRServer) ---------------------------------------------------------------


async def test_unknown_argument_is_refused_not_ignored(server):
    text = await error_text(server, "search_employees", {"department": "d004"})
    assert "unknown argument(s) department" in text and "dept_no" in text


@pytest.mark.parametrize(
    ("tool", "args", "expected"),
    [
        ("get_employee", {}, "emp_no: Field required"),
        ("get_employee", {"emp_no": "ten"}, "emp_no: Input should be a valid integer"),
        ("search_employees", {"limit": 500}, "limit: Input should be less than or equal to 50"),
        ("search_employees", {"status": "retired"}, "status: Input should be"),
        ("list_department_employees", {"dept_no": "5"}, "dept_no: String should match pattern"),
        ("list_departments", {"as_of": "yesterday"}, "as_of"),
    ],
)
async def test_bad_arguments_get_one_line_reasons(server, tool, args, expected):
    text = await error_text(server, tool, args)
    assert text.startswith("Invalid request:")
    assert expected in text
    assert "errors.pydantic.dev" not in text


async def test_unknown_tool(server):
    assert "Unknown tool" in await error_text(server, "drop_everything")
