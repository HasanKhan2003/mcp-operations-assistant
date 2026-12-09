"""Resources and prompts, against the fixture database."""

import json

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError

from hr_mcp.server import create_server
from hr_mcp.tools.write import TokenSigner

INVALID_PARAMS = -32602


@pytest.fixture
def server(writable_db):
    return create_server(writable_db, signer=TokenSigner(key=b"k" * 32))


async def read(server, uri):
    async with Client(server) as client:
        return (await client.read_resource(uri)).contents[0].text


async def prompt_text(server, name, args):
    async with Client(server) as client:
        return (await client.get_prompt(name, args)).messages[0].content.text


async def protocol_error(request) -> MCPError:
    """Run a request expected to fail with a JSON-RPC error and return that error.

    The error is caught inside the client session: raised out of it, it would arrive wrapped
    in an ExceptionGroup from the session's task group.
    """
    try:
        await request
    except MCPError as exc:
        return exc
    raise AssertionError("expected a protocol error")


async def read_error(server, uri) -> MCPError:
    async with Client(server) as client:
        return await protocol_error(client.read_resource(uri))


async def prompt_error(server, name, args) -> MCPError:
    async with Client(server) as client:
        return await protocol_error(client.get_prompt(name, args))


# --- resources ----------------------------------------------------------------------------------


async def test_resources_are_listed(server):
    async with Client(server) as client:
        static = {r.uri for r in (await client.list_resources()).resources}
        templates = {t.uri_template for t in (await client.list_resource_templates()).resource_templates}
    assert static == {"hr://schema", "hr://codebook", "hr://audit-log"}
    assert templates == {"hr://departments/{dept_no}"}


async def test_schema_describes_tables_and_keys(server):
    text = await read(server, "hr://schema")
    for table in ("employees", "dept_emp", "salaries", "audit_log"):
        assert f"## {table}" in text
    assert "`emp_no` references `employees.emp_no`" in text


async def test_codebook_explains_conventions(server):
    text = await read(server, "hr://codebook")
    assert "2002-08-01" in text and "9999-01-01" in text
    assert "| d004 | Production |" in text


async def test_department_resource(server):
    data = json.loads(await read(server, "hr://departments/d004"))
    assert data["headcount"] == 4
    assert data["current_manager"]["emp_no"] == 10010
    assert data["headcount_by_title"] == {"Senior Engineer": 2, "Engineer": 1, "Manager": 1}
    assert [m["emp_no"] for m in data["manager_history"]] == [10003, 10010]


async def test_unknown_department_resource(server):
    error = await read_error(server, "hr://departments/d099")
    assert error.code == INVALID_PARAMS
    assert "No department d099" in error.message


async def test_unknown_resource(server):
    error = await read_error(server, "hr://passwords")
    assert "Unknown resource" in error.message


async def test_audit_log_shows_applied_transfers(server):
    assert json.loads(await read(server, "hr://audit-log"))["total_changes"] == 0
    args = {"emp_no": 10001, "to_dept_no": "d001", "effective_date": "2002-08-01"}
    async with Client(server) as client:
        preview = (await client.call_tool("transfer_employee", args)).structured_content
        await client.call_tool("transfer_employee", {**args, "confirm_token": preview["confirm_token"]})
    log = json.loads(await read(server, "hr://audit-log"))
    assert log["total_changes"] == 1
    entry = log["entries"][0]
    assert entry["emp_no"] == 10001 and entry["before"]["dept_no"] == "d004"
    assert entry["after"]["opened"]["dept_no"] == "d001"


# --- prompts ------------------------------------------------------------------------------------


async def test_prompts_are_listed_with_arguments(server):
    async with Client(server) as client:
        prompts = {p.name: p for p in (await client.list_prompts()).prompts}
    assert set(prompts) == {"employee_profile_review", "department_report", "transfer_check"}
    args = {a.name: a.required for a in prompts["department_report"].arguments}
    assert args == {"dept_no": True, "as_of": False}


async def test_employee_profile_prompt_names_the_tools(server):
    text = await prompt_text(server, "employee_profile_review", {"emp_no": "10001"})
    assert "get_employee with emp_no=10001" in text and "Do not rate or judge" in text


async def test_department_report_prompt_defaults_to_data_end(server):
    text = await prompt_text(server, "department_report", {"dept_no": "d004"})
    assert "as of 2002-08-01" in text and "salary_summary with group_by=title, dept_no=d004" in text


async def test_transfer_prompt_only_prepares_the_transfer(server):
    text = await prompt_text(server, "transfer_check", {"emp_no": "10001", "to_dept_no": "d001"})
    assert "WITHOUT confirm_token" in text
    assert "unless I reply that I approve" in text


@pytest.mark.parametrize(
    ("name", "args", "expected"),
    [
        ("employee_profile_review", {"emp_no": "abc"}, "emp_no must be a number"),
        ("employee_profile_review", {}, "Missing argument(s) for employee_profile_review: emp_no"),
        ("employee_profile_review", {"emp_no": "1", "extra": "x"}, "Unknown argument(s)"),
        ("department_report", {"dept_no": "sales"}, "dept_no must be a code"),
        ("department_report", {"dept_no": "d001", "as_of": "2030-01-01"}, "as_of must be a date"),
        ("no_such_prompt", {}, "Unknown prompt"),
    ],
)
async def test_bad_prompt_requests_are_invalid_params(server, name, args, expected):
    error = await prompt_error(server, name, args)
    assert error.code == INVALID_PARAMS
    assert expected in error.message
