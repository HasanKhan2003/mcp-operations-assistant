# MCP Operations Assistant

An MCP server that exposes an HR database (employees, departments, managers, titles, salaries) to AI assistants through the [Model Context Protocol](https://modelcontextprotocol.io), and a web host that starts the server, lists its tools, answers questions with an LLM, and shows every protocol message in both directions.

> Work in progress. Sections below are filled in as each module is committed.

## Project layout

```
src/hr_mcp/   MCP server (stdio) and the database build (build_db.py, schema.py)
src/host/     web host: FastAPI backend, MCP client, LLM agent loop, web page
tests/        automated tests
eval/         evaluation questions, expected answers and runner
docs/         real-client proof and working notes
```

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv sync                # install Python packages into .venv
uv run hr-build-db     # download the source dumps (about 170 MB) and build data/hr.db
uv run pytest          # run the tests (they use a small built-in dataset, not data/hr.db)
```

`hr-build-db` downloads the eight dump files from a pinned commit of the source
repository, checks each file's SHA-256, checks that the files contain only
`INSERT` statements, loads them into SQLite, adds indexes, and verifies row
counts and foreign keys. It takes under a minute and produces a database of
about 450 MB. Run it again with `--force` to rebuild.

## Tests

```bash
uv run pytest
```

| File | Covers |
|---|---|
| `tests/test_build_db.py` | Database build: checksums, rejecting non-INSERT SQL, row counts, foreign keys, overlaps |
| `tests/test_read_tools.py`, `tests/test_report_tools.py` | Every read tool, paging, cursors, argument checking |
| `tests/test_transfer.py` | Preview, token rules, every refusal, audit log, rollback on failure |
| `tests/test_resources_prompts.py` | Resources and prompts, including bad arguments |
| `tests/test_stdio_protocol.py` | The server as a separate process: handshake, raw JSON-RPC, broken messages, exit behaviour |
| `tests/test_mcp_client.py` | The host's stdio client: handshake, lists, calls, errors, message log, concurrent requests, server exit |
| `tests/test_host.py` | Host API and agent loop with a scripted model: answers, tool errors, step limit, approval and rejection of writes, live log |

The tests build a 10-employee database in the same format as the real dumps, so they run in
seconds without the 170 MB download.

## Run the MCP server

```bash
uv run hr-mcp
```

The server speaks MCP over stdio: it reads JSON-RPC requests on stdin and writes
responses on stdout, so it is normally started by an MCP client rather than by
hand. It looks for the database at `data/hr.db` in the project folder; set
`HR_DB_PATH` to use another file.

### Tools

| Tool | What it does |
|---|---|
| `list_departments` | All 9 departments with headcount and manager on a date |
| `search_employees` | Find employees by name, department, title, gender, hire dates or status; paged |
| `get_employee` | One employee's department, title and salary history |
| `list_department_employees` | Who was in a department on a date, with their title then; paged |
| `get_department_managers` | Every manager of a department, with the dates of each term |
| `get_employee_manager` | An employee's department and manager on a date (follows transfers and manager changes) |
| `salary_summary` | Count, minimum, average and maximum salary by department or title on a date |
| `hiring_summary` | Hires per year, and how many of each year's hires were still employed on 2002-08-01 |
| `transfer_employee` | **Changes data.** Moves a current employee to another department, in two steps (below) |

### How a change is made

`transfer_employee` never changes anything on its first call. It checks the
rules and returns a preview of the exact changes plus a `confirm_token`. Only a
second call with the same arguments and that token saves the transfer, in one
transaction that also writes an `audit_log` row.

The token is signed by the server, tied to those exact arguments and to the
employee's current assignment, expires after five minutes, and works once.
Transfers are refused for former employees, for a move to the same department,
for a date not after the current assignment began, and for a department's
current manager.

All dates default to 2002-08-01, the last date in the data.

### Resources

| URI | Contents |
|---|---|
| `hr://schema` | Tables, columns and keys |
| `hr://codebook` | Conventions: the 2002-08-01 data end, current vs former, department codes, salaries |
| `hr://departments/{dept_no}` | One department: headcount, manager, headcount by title, manager history |
| `hr://audit-log` | The 50 most recent changes made through `transfer_employee` |

### Prompts

| Prompt | Arguments | Task |
|---|---|---|
| `employee_profile_review` | `emp_no` | Summarise one employee's record from `get_employee` and `get_employee_manager` |
| `department_report` | `dept_no`, `as_of` (optional) | Headcount, manager history, salary by title and hiring per year |
| `transfer_check` | `emp_no`, `to_dept_no` | Check the employee and get a transfer preview; apply only after approval |

## Run the web host

Put your LLM key in `.env` first (`copy .env.example .env`, then set `LLM_API_KEY`). Groq is the
default; any OpenAI-compatible endpoint works by changing `LLM_BASE_URL` and `LLM_MODEL`.

```bash
uv run hr-host        # http://127.0.0.1:8000
```

The host starts the MCP server as a child process, runs the handshake, and lists its tools,
resources and prompts. For each question it sends the tools to the model, runs the tool calls the
model asks for, and returns the answer. A `transfer_employee` call that would save a change is held
until a person approves it.

Open http://127.0.0.1:8000 for the page:

- **Left:** the server's tools (read-only or changes data, arguments, descriptions), resources (read
  them) and prompts (fill in the arguments and load the prompt into the question box).
- **Centre:** the question box, the answer, each tool call the model made with its result, and an
  Approve / Reject card when a change is waiting.
- **Right:** the live protocol log. Every JSON-RPC message between host and server, every request to
  and reply from the model, and the server's stderr. Click a row for the full message.

| Route | Purpose |
|---|---|
| `GET /api/server` | Server details, tools, resources, templates, prompts, model |
| `POST /api/ask` | `{"question": "..."}` → answer, tool steps, model calls, or a pending approval |
| `POST /api/approve` | `{"approval_id": "...", "approve": true}` → continues the question |
| `GET /api/resource?uri=` | Read a resource through the MCP server |
| `POST /api/prompt` | `{"name": "...", "arguments": {...}}` → the prompt's messages |
| `GET /api/log` | Every protocol message so far (`?after=<seq>` for newer ones) |
| `WS /ws/log` | The same log, live |
| `GET /api/health` | Whether the MCP server is running and a key is set |

## Use the server from a real MCP client (VS Code + GitHub Copilot)

Any MCP client that can start a stdio server can use `hr-mcp`. This repository includes
[`.vscode/mcp.json`](.vscode/mcp.json), so VS Code with GitHub Copilot (the free plan is enough)
picks the server up when you open the folder:

1. Make a separate copy of the database for it, so changes made from VS Code do not touch
   `data/hr.db` (which the evaluation expects unchanged):
   `copy data\hr.db data\hr-vscode.db`
2. Open this folder in VS Code. In `.vscode/mcp.json`, click **Start** above `hr-records`
   (or run **MCP: List Servers** from the command palette and start it).
3. Open Copilot Chat, switch the mode to **Agent**, and check that the `hr-records` tools are
   ticked in the tools menu. Copilot asks for confirmation before it runs a tool.

Screenshots of a session are in [`docs/real-client/`](docs/real-client/).

## Evaluation

`eval/questions.yaml` holds 15 questions with the answers they should get: lookups, linked records,
aggregates, a search that needs more than one page, refusals, and three writes (approved, rejected,
and refused by the rules). Every expected value is computed with SQL in `eval/ground_truth.py`:

```bash
uv run python eval/ground_truth.py   # checks questions.yaml against data/hr.db
uv run python eval/run_eval.py       # runs every question through the host with the model in .env
```

`run_eval.py` copies the database to a temporary file (so the write questions never change
`data/hr.db`), starts the host on a free port, asks each question, approves or rejects the change
when the question says so, and checks:

- the expected values appear in the answer (`61,386` also matches `61386`),
- at least one of the expected tools was used,
- refusals: a tool returned an error and the answer reports it,
- writes: one approval request (none where the rules should refuse), and the department in the
  database afterwards.

It prints a table and writes Markdown and JSON reports to `eval/results/`, including the number of
model calls and tokens. It pauses 5 s between questions for the free tier's rate limits
(`--pause` to change; `--only q01 q13` to run some questions).

## Data source

MySQL "employees" sample database. Original data by Fusheng Wang and Carlo Zaniolo; relational schema by Giuseppe Maxia; maintained at
[datacharmer/test_db](https://github.com/datacharmer/test_db), licensed under
[CC BY-SA 3.0](http://creativecommons.org/licenses/by-sa/3.0/).
