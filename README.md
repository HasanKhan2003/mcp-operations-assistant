# MCP Operations Assistant

An HR records database exposed to AI assistants through the
[Model Context Protocol](https://modelcontextprotocol.io) (MCP), with a web host that shows the
whole exchange.

- **MCP server** (`hr-mcp`): runs locally over stdio, so any MCP client can start it. 9 tools
  (8 read-only, 1 that changes data), 4 resources and 3 prompts over 300,024 employees and
  2.8 million salary records.
- **Web host** (`hr-host`): starts the server, lists its tools, answers questions with an LLM
  (Groq, `openai/gpt-oss-120b`) and shows every protocol message in both directions as it happens.
  A change to the data waits for a person to click **Approve**.
- **Evaluation** (`eval/`): 15 questions with expected answers computed by SQL, and a runner that
  asks them through the host and checks the answers.
- **Real client proof**: the same server used from VS Code + GitHub Copilot
  ([`docs/real-client/`](docs/real-client/)).

**Live demo:** <https://mcp-operations-assistant.onrender.com/> (password protected; the password
is in the submission email). It runs on Render's free plan, so after 15 minutes without visitors
it sleeps, and the first visit then takes about a minute to load.

Design decisions and what did not work are in [DECISIONS.md](DECISIONS.md); how AI tools were used
is in [AI_USAGE.md](AI_USAGE.md).

---

## Contents

1. [The data](#the-data)
2. [Quick start](#quick-start)
3. [Project layout](#project-layout)
4. [The MCP server](#the-mcp-server)
5. [The web host](#the-web-host)
6. [Using the server from a real MCP client](#using-the-server-from-a-real-mcp-client)
7. [Evaluation](#evaluation)
8. [Tests](#tests)
9. [Configuration](#configuration)
10. [Deployment](#deployment)
11. [Troubleshooting](#troubleshooting)
12. [Data source and licence](#data-source-and-licence)

---

## The data

The MySQL **"employees" sample database**: the HR records of a fictional company from 1985 to
2002. The people are invented, so the data carries no privacy concerns.

| Table | Rows | Contents | Keys |
|---|---|---|---|
| `employees` | 300,024 | Name, gender, birth date, hire date | `emp_no` |
| `departments` | 9 | Marketing, Finance, HR, Production, Development, Quality Management, Sales, Research, Customer Service | `dept_no` (d001 to d009) |
| `dept_emp` | 331,603 | Which department each employee was in, from when to when | `emp_no` → employees, `dept_no` → departments |
| `dept_manager` | 24 | Who managed each department, from when to when | `emp_no` → employees, `dept_no` → departments |
| `titles` | 443,308 | Job title history (7 titles) | `emp_no` → employees |
| `salaries` | 2,844,047 | Salary history, up to 18 records per person | `emp_no` → employees |

### Why it meets the brief's structure

| The brief asks for | How this data meets it |
|---|---|
| Several kinds of related records linked by keys | Six tables linked by `emp_no` and `dept_no`. History tables carry `from_date`/`to_date`, so many questions join tables *by key and by date*: "who managed employee 10010 on 1997-01-01" needs the employee's department on that date (`dept_emp`) and that department's manager on that date (`dept_manager`). |
| Enough volume that answers need searching and paging | 240,124 current employees; Development alone has 61,386. Lists come back in pages of at most 50 with a cursor; totals come from summary tools instead of the model counting rows. |
| At least one action that changes data | Transferring an employee to another department: it closes one history record and opens another, so it has real rules (only current staff, not to the same department, not before the current assignment began, not a department's manager). |

### Questions a real user would ask

These are the questions the tools were designed for. Each has its expected answer in
[`eval/questions.yaml`](eval/questions.yaml), computed by SQL in
[`eval/ground_truth.py`](eval/ground_truth.py).

| # | Question | Type | Tools that answer it |
|---|---|---|---|
| q01 | How many current employees does each department have, and how many in total? | Aggregate | `list_departments` |
| q02 | Who is the current manager of the Sales department, and since when? | Lookup | `list_departments`, `get_department_managers` |
| q03 | Who managed Quality Management before Dung Pesch, and when did that term end? | Linked records | `get_department_managers` |
| q04 | Who was employee 10010's manager on 1997-01-01, and which department was 10010 in then? | Linked records (by key and date) | `get_employee_manager` |
| q05 | What is the average current salary for each job title? | Aggregate over 240k rows | `salary_summary` |
| q06 | What is the average current salary in Development, and how many people does it cover? | Aggregate | `salary_summary` |
| q07 | How many people were hired in 1999, and how many of them were still employed on 2002-08-01? | Aggregate across tables | `hiring_summary` |
| q08 | How many current employees have the last name Facello? | Search | `search_employees` |
| q09 | How many current employees were hired in December 1999? List their employee numbers. | Search, 31 results | `search_employees` |
| q10 | What were employee 10001's first and latest salaries, and how many salary records are there? | History | `get_employee` |
| q11 | How many people worked in Sales on 2010-01-01? | Must be refused: the data ends 2002-08-01 | none, or a tool that refuses |
| q12 | Show me the full record of employee 600000. | Must be refused: no such employee | `get_employee` |
| q13 | Transfer employee 10001 to Marketing, effective 2002-08-01. | Write, approved | `transfer_employee` |
| q14 | Transfer employee 10002 to Finance, effective 2002-08-01. | Write, rejected by the person | `transfer_employee` |
| q15 | Transfer employee 111133 to Marketing, effective 2002-08-01. | Write, refused by the rules (111133 manages Sales) | `transfer_employee` or a read tool |

### What to know about the data

- **The data ends on 2002-08-01.** Tools treat that date as "today", default every date argument
  to it and refuse dates after it.
- **"Current" is stored as `to_date = 9999-01-01`.** Tools return it as `to_date: null`.
- Only 240,124 of the 300,024 employees are current; the other 59,900 have left. The data does not
  record why.
- About half the employees (149,733) were hired before their first department assignment began.
  In that gap they have no department and so no manager; the tools say so rather than guess.
- Salaries have no currency in the source.
- The source key of `dept_emp` was `(emp_no, dept_no)`, which would make transferring someone back
  to a former department impossible; this project widens it to `(emp_no, dept_no, from_date)`.

The full list, and what was done about each, is in [DECISIONS.md](DECISIONS.md) section 3.

---

## Quick start

Requirements: **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)**. uv downloads Python 3.12
itself if it is missing. On Windows, install uv with:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Then, in the project folder:

```bash
uv sync                          # 1. install the Python packages into .venv
uv run pytest                    # 2. run the tests (about 1 min; no download or API key needed)
uv run hr-build-db               # 3. download the source data (~170 MB) and build data/hr.db (~450 MB)
cp .env.example .env             # 4. on Windows: copy .env.example .env
                                 #    then put your Groq key after LLM_API_KEY= in .env
uv run hr-host                   # 5. start the web host and open http://127.0.0.1:8000
uv run python eval/run_eval.py   # 6. (optional) run the evaluation, with the host from step 5 stopped
```

A free Groq key comes from [console.groq.com](https://console.groq.com). Steps 1 to 3 need no key.

---

## Project layout

```
mcp-operations-assistant/
├── README.md, DECISIONS.md, AI_USAGE.md
├── pyproject.toml, uv.lock          dependencies (uv) and the commands hr-build-db, hr-mcp, hr-host
├── .env.example                     settings template (copy to .env)
├── .vscode/mcp.json                 VS Code configuration that starts the server as an MCP client would
├── Dockerfile, .dockerignore        container image for deployment
│
├── src/hr_mcp/                      THE MCP SERVER
│   ├── server.py                    entry point (hr-mcp); creates the server, stricter argument checks
│   ├── stdio.py                     stdio transport: answers malformed JSON-RPC lines with errors
│   ├── tools/read.py                list_departments, search_employees, get_employee, list_department_employees
│   ├── tools/reports.py             get_department_managers, get_employee_manager, salary_summary, hiring_summary
│   ├── tools/write.py               transfer_employee: preview, signed token, transaction, audit log
│   ├── tools/common.py              argument types shared by the tools
│   ├── resources.py                 hr://schema, hr://codebook, hr://departments/{dept_no}, hr://audit-log
│   ├── prompts.py                   employee_profile_review, department_report, transfer_check
│   ├── models.py                    result shapes (published as each tool's output schema)
│   ├── db.py                        read-only and read-write connections, date range checks
│   ├── pagination.py                cursors tied to the query's filters
│   ├── errors.py                    the three kinds of refusal (not found, invalid, refused)
│   ├── schema.py                    tables and indexes
│   └── build_db.py                  hr-build-db: download, verify and load the source data
│
├── src/host/                        THE WEB HOST
│   ├── app.py                       entry point (hr-host); FastAPI routes and the WebSocket log
│   ├── mcp_client.py                MCP client written against JSON-RPC over stdio
│   ├── agent.py                     question loop: model -> tool calls -> answer; approval of writes
│   ├── llm.py                       calls to the model (OpenAI-compatible API, Groq by default)
│   ├── protocol_log.py              record of every message, streamed to the page
│   ├── config.py                    settings from .env
│   ├── access.py                    optional site password for a deployed host
│   └── static/                      the page: index.html, app.js, styles.css (no build step)
│
├── eval/
│   ├── questions.yaml               the 15 questions and their expected answers
│   ├── ground_truth.py              computes every expected answer with SQL and checks the YAML
│   ├── run_eval.py                  runs the questions through the host and scores them
│   └── results/                     reports of each run (Markdown and JSON)
│
├── tests/                           205 tests (pytest); fixture_data.py is a 10-employee dataset
├── docs/
│   ├── real-client/                 screenshots and transcript from VS Code + GitHub Copilot
│   └── ai-notes.md                  log of AI suggestions that were changed or rejected
└── data/                            (not in git) raw dumps and the built databases
```

---

## The MCP server

```bash
uv run hr-mcp
```

The server speaks MCP (protocol version **2025-11-25**) over **stdio**: it reads one JSON-RPC
message per line on stdin and writes one per line on stdout. It is normally started by an MCP
client, not by hand. It is built with the official MCP Python SDK (`mcp` 2.x, `MCPServer`).
It uses `data/hr.db` in the project folder unless `HR_DB_PATH` says otherwise.

### Tools

| Tool | What it does | Paged |
|---|---|---|
| `list_departments` | All 9 departments with headcount and manager on a date | |
| `search_employees` | Find employees by name, department, title, gender, hire dates, current/former | yes |
| `get_employee` | One employee's profile and full department, title and salary history | |
| `list_department_employees` | Who was in a department on a date, with the title each held then | yes |
| `get_department_managers` | Every manager of a department, with the dates of each term | |
| `get_employee_manager` | An employee's department and manager on a date (follows transfers and manager changes) | |
| `salary_summary` | Count, minimum, average and maximum salary by department or by title on a date | |
| `hiring_summary` | Hires per year, and how many of each year's hires were still employed on 2002-08-01 | |
| `transfer_employee` | **Changes data.** Moves a current employee to another department, in two calls | |

Every tool has typed, bounded arguments and publishes a JSON schema for its input and its output.
There is no tool that runs free-form SQL. Paged tools return `total_count` and `next_cursor`
(at most 50 rows per page).

### How a change is made

1. **First call** to `transfer_employee` (no `confirm_token`): the server checks every rule and
   returns a **preview** of the exact changes and a `confirm_token`. Nothing is written.
2. **Second call** with the same arguments and that token: the server checks the rules again under
   a write lock, then closes the current department record, opens the new one and adds an
   `audit_log` row, all in **one transaction**.

The token is signed by the server (HMAC), tied to the exact arguments and to the record the
transfer will close, expires after 5 minutes, works once, and stops working if the server
restarts. The tool is marked `readOnlyHint: false, destructiveHint: true`, so clients such as VS
Code ask the user before running it. The web host also holds the confirming call until a person
clicks **Approve**.

Transfers are refused for: former employees, a move to the current department, a date not after
the current assignment began or after 2002-08-01, a department's current manager, and unknown
employees or departments.

### How bad requests are refused

| Request | Response |
|---|---|
| Line that is not JSON | JSON-RPC error `-32700` (parse error) |
| JSON that is not a JSON-RPC message, or a batch | `-32600` (invalid request) |
| Unknown method | `-32601` |
| `tools/call` without valid params; bad resource URI or prompt arguments | `-32602` |
| Unknown tool, unknown or misspelt argument, wrong type, value out of range | Tool result with `isError: true` and a one-line reason |
| Valid request that cannot be carried out (unknown employee, date outside the data, transfer against the rules, expired token) | Tool result with `isError: true`, starting `Not found:`, `Invalid request:` or `Refused:` |

The server keeps running after every one of these; the protocol tests check that.

### Resources

| URI | Contents |
|---|---|
| `hr://schema` | Tables, columns and keys, read from the database |
| `hr://codebook` | Conventions: the 2002-08-01 data end, current vs former, how dates work, department codes, salaries |
| `hr://departments/{dept_no}` | One department: headcount, manager, headcount by title, manager history |
| `hr://audit-log` | The 50 most recent changes made through `transfer_employee`, with before and after values |

### Prompts

| Prompt | Arguments | Task |
|---|---|---|
| `employee_profile_review` | `emp_no` | Summarise one employee's record from `get_employee` and `get_employee_manager` |
| `department_report` | `dept_no`, `as_of` (optional) | Headcount, manager history, salary by title and hiring per year |
| `transfer_check` | `emp_no`, `to_dept_no` | Check the employee and get a transfer preview; apply only after the user approves |

---

## The web host

```bash
uv run hr-host        # http://127.0.0.1:8000
```

On start the host launches the MCP server as a child process, runs the handshake (`initialize`,
then `notifications/initialized`) and lists the server's tools, resources and prompts. For each
question it sends the tools to the model, runs each tool call the model asks for through the MCP
server, sends the results back, and repeats until the model answers (at most 8 model calls).

**Writes wait for a person.** A `transfer_employee` call that carries a `confirm_token` is never
sent straight to the server: the host pauses and shows an approval card. If the model gets a
preview and stops without the confirming call, the host offers the approval itself from the
server's preview. Approvals expire after 10 minutes and work once.

### The page

- **Left:** tools (marked read-only or changes data, with arguments and descriptions), resources
  (read them) and prompts (fill in the arguments; the prompt goes into the question box).
- **Centre:** question box with example questions, the answer, each tool call the model made with
  its result, and the **Approve / Reject** card when a change is waiting.
- **Right:** the live protocol log. Every JSON-RPC message between host and server (→ sent,
  ← received), every request to and reply from the model, the server's stderr and host events.
  Click a row for the full message.

### API

| Route | Purpose |
|---|---|
| `GET /` | The page |
| `GET /api/server` | Server details, protocol version, tools, resources, templates, prompts, model |
| `POST /api/ask` | `{"question": "..."}` → status, answer, tool steps, model calls, or a pending approval |
| `POST /api/approve` | `{"approval_id": "...", "approve": true}` → continues the paused question |
| `GET /api/resource?uri=...` | Read a resource through the MCP server |
| `POST /api/prompt` | `{"name": "...", "arguments": {...}}` → the prompt's messages |
| `GET /api/log` | The protocol log (`?after=<seq>` for newer entries only) |
| `WS /ws/log` | The protocol log, live |
| `GET /api/health` | Whether the MCP server is running and an LLM key is set |

The host answers one question at a time. When the model's provider replies "rate limited" (HTTP
429), the host waits as long as the provider asks (up to 60 s) and retries.

---

## Using the server from a real MCP client

Any MCP client that can start a stdio server can use `hr-mcp`. This repository includes
[`.vscode/mcp.json`](.vscode/mcp.json) for **VS Code + GitHub Copilot** (the free plan is enough):

1. Give the client its own copy of the database, so changes made there do not touch `data/hr.db`
   (which the evaluation expects unchanged): `copy data\hr.db data\hr-vscode.db`
2. Open this folder in VS Code. Open `.vscode/mcp.json` and click **Start** above `hr-records`
   (it shows **Running** once started).
3. In Copilot Chat, start a message with `#hr-records`, for example
   `#hr-records Who was employee 10010's manager on 1997-01-01?`. Copilot asks permission before
   each tool call.

VS Code may label the server "Partially supported" for Copilot's newer agent runtime, which reads
a root `.mcp.json` without a working-directory setting. The server needs `cwd` so that `uv run`
finds the project, so the configuration stays in `.vscode/mcp.json`.

Screenshots and the transcript are in [`docs/real-client/`](docs/real-client/).

---

## Evaluation

```bash
uv run python eval/ground_truth.py            # check questions.yaml against data/hr.db
uv run python eval/run_eval.py                # run all 15 questions through the host
uv run python eval/run_eval.py --only q11 q12 # run some of them
```

`run_eval.py`:

1. copies `data/hr.db` to a temporary file, so the write questions never change it (and refuses
   to start if `data/hr.db` already has changes in its `audit_log`);
2. starts the host on a free port with the model in `.env`;
3. asks each question through `POST /api/ask`, and approves or rejects a change as the question
   says (any approval a question did not plan for is rejected);
4. checks each answer:
   - **values**: the expected values appear in the answer (case-insensitive; `61,386` also matches
     `61386`; a number does not match inside a larger number);
   - **tools**: at least one of the expected tools was used;
   - **refusal** (q11, q12, q15): a tool returned an error, or the model declined without any
     successful call to the refused tool, and the answer gives the reason;
   - **approval**: exactly one approval request for q13 and q14, none for q15;
   - **database**: the employee's department in the database copy afterwards;
5. prints a table and writes `eval/results/run-<time>.md` and `.json` with every answer, the
   checks, model calls, tool calls, tokens and time.

It pauses 5 s between questions for the free tier's rate limits (`--pause` to change).

### Results

Model `openai/gpt-oss-120b` on Groq (free tier). Reports are in [`eval/results/`](eval/results/).

| Run | Passed | Model calls | Tool calls | Tokens | What changed afterwards |
|---|---|---|---|---|---|
| 1 | 12 / 15 | 34 | 19 | 76,493 | q14: the model stopped after the preview, so the host now offers unapplied previews for approval. q11, q15: the model refused correctly without a failing tool call, so the refusal check now accepts that. |
| 2 | stopped at q03 | n/a | n/a | n/a | Connection aborted (WinError 10053) |
| 3 | 14 / 15 | 34 | 20 | 78,744 | q12 lost to a connection reset; cause: the runner's 5 s pause matched the server's 5 s keep-alive. Fixed in the runner and the host. |
| 4 (q11, q12) | 2 / 2 | 3 | 1 | 5,394 | Confirms the connection fix. |

Combining run 3 with run 4, every question has passed with the final code: **15 / 15**.

Per question in run 3: q01 to q10 each took 2 or 3 model calls. q11 was refused by the model from
the server's instructions (1 call, no tool). q13 and q14 used 4 calls, including the preview and
the confirming call. q15 was refused by the model after reading that 111133 manages Sales.
q09 (31 results) was answered in one `search_employees` call because the model asked for 50 rows
per page; paging across several pages is covered by the tests (`test_paging_returns_every_match_once`).

---

## Tests

```bash
uv run pytest            # 205 tests, about 1 minute (3 to 4 minutes on Windows)
```

The tests build a 10-employee database in exactly the format of the real dumps
([`tests/fixture_data.py`](tests/fixture_data.py)), so they need neither the download nor an API
key. The language model is replaced by a scripted stand-in.

| File | Covers |
|---|---|
| `test_build_db.py` | Build: checksums, refusing anything but `INSERT` rows, row counts, foreign keys, overlapping records, no half-built file on failure |
| `test_read_tools.py` | Each lookup tool, name search, paging, cursors tied to filters, dates outside the data, unknown and misspelt arguments |
| `test_report_tools.py` | Manager history, manager on a date across transfers, salary and hiring summaries |
| `test_transfer.py` | Preview changes nothing; token is single-use, tied to its arguments, expires, fails across servers; every rule; audit row; rollback when a step fails; the read connection cannot write |
| `test_resources_prompts.py` | Each resource and prompt; bad URIs and prompt arguments give `-32602` |
| `test_stdio_protocol.py` | The server as a separate process with raw JSON-RPC: handshake, version negotiation, broken messages, stdout carries only JSON-RPC, clean exit |
| `test_mcp_client.py` | The host's stdio client: handshake, lists, calls, errors, the message log, concurrent requests, a server that dies |
| `test_host.py` | Host API and question loop: answers, tool errors passed to the model, step limit, approval, rejection, unapplied previews, live log |
| `test_eval.py` | Question file, answer matching, scoring, the expected values against the full database (skipped if it is not built) |

---

## Configuration

Settings come from `.env` in the project folder (see [`.env.example`](.env.example)).

| Variable | Default | Used by |
|---|---|---|
| `LLM_API_KEY` | (empty) | Host: key for the model provider. Required to answer questions. |
| `LLM_BASE_URL` | `https://api.groq.com/openai/v1` | Host: any OpenAI-compatible endpoint |
| `LLM_MODEL` | `openai/gpt-oss-120b` | Host: model name at that endpoint |
| `HR_DB_PATH` | `data/hr.db` | Server, host, build: database file; a relative path is resolved from the project folder |
| `HOST_PORT` / `PORT` | `8000` | Host: port to listen on |
| `HOST_BIND` | `127.0.0.1` | Host: address to listen on |
| `HOST_LOG_LEVEL` | `warning` | Host: web server log level |
| `ACCESS_PASSWORD` | (empty) | Host: when set, the whole site asks for this password first (for a deployed host). Empty means no sign-in, as when running locally. |

---

## Deployment

The repository includes a [`Dockerfile`](Dockerfile) that packages the host, the MCP server and a
ready-built database in one image. The database is built while the image is built (about
170 MB download), so the container starts in seconds. Inside the container the host still starts
the MCP server as a child process over stdio, exactly as it does locally.

```bash
docker build -t hr-mcp .
docker run -p 8000:8000 -e LLM_API_KEY=your-key -e ACCESS_PASSWORD=choose-one hr-mcp
```

The live demo at <https://mcp-operations-assistant.onrender.com/> runs on **Render's free web
service**, built from this Dockerfile:

1. On Render, create a **Web Service** from this repository; Render detects the `Dockerfile`
   (runtime **Docker**, instance type **Free**).
2. Add the environment variables `LLM_API_KEY` and `ACCESS_PASSWORD`.
3. Set the health check path to `/api/health` (it stays open without the password).

The first build takes about 5 to 10 minutes because it downloads the data and builds the database.
Each push to `main` deploys again.

What to expect on the free plan: the service sleeps after 15 minutes without visitors and takes
about a minute to wake up; it has a tenth of a CPU, so heavy questions are slower than locally; and
its disk is not kept, so transfers made in the demo are undone when it restarts.

Set `ACCESS_PASSWORD` on any public deployment: without it, anyone with the link can spend the
LLM quota and approve transfers. Changes made in a deployed demo last until the container
restarts, after which the database is back to its original state.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `uv` is not recognised (Windows) | Open a new PowerShell window, or run `$env:Path = "$env:USERPROFILE\.local\bin;$env:Path"` |
| `Database not found at ...` | Run `uv run hr-build-db` |
| The evaluation says `data/hr.db` has changes | A transfer was applied to it (from the page). Rebuild with `uv run hr-build-db --force` |
| Answers fail with "LLM_API_KEY is not set" | Put the key in `.env` and restart the host |
| "rate limit was reached" | Free-tier limit; wait a minute, or use `--pause 10` for the evaluation |
| Odd characters in PowerShell output | Use PowerShell 7, or read the answer on the page; responses are UTF-8 |

---

## Data source and licence

MySQL "employees" sample database: original data by Fusheng Wang and Carlo Zaniolo, relational
schema by Giuseppe Maxia, maintained at [datacharmer/test_db](https://github.com/datacharmer/test_db)
and licensed under [CC BY-SA 3.0](http://creativecommons.org/licenses/by-sa/3.0/). `hr-build-db`
downloads it from commit `56a76a9` and checks every file's SHA-256 before loading it.
