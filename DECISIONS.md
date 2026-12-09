# Decision log

Keep this to about one page. Short, specific sentences beat long general ones. We read this before we read your code.

## 1. Approach in five lines

What you built and how the pieces fit. Five lines, no more.

## 2. Key decisions

| Decision | What else I considered | Why I chose this |
|---|---|---|
| Data: MySQL "employees" sample database (6 tables, 300,024 employees, 2.8M salary rows) | Open University Learning Analytics Dataset (OULAD) | Linked by keys, large enough to need paging, and a transfer between departments is a natural write. OULAD's composite keys and 453 MB click file were too much for a one-day build. |
| Storage: SQLite, built locally by `hr-build-db` | PostgreSQL | One file, no database server to install, built into Python. Any MCP client can start the server with nothing else running. |
| Build downloads dumps from a pinned commit and checks SHA-256 per file | Committing the database | The built file is about 450 MB, over GitHub's 100 MB limit. Pinning and checksums make every build start from the same bytes. |
| Dump files are checked line by line (only `INSERT` rows for the expected table) before they run | Executing the downloaded SQL directly | The dumps are downloaded files; nothing in them runs until it passes the check. |
| `dept_emp` key widened to (emp_no, dept_no, from_date) | The source key (emp_no, dept_no) | With the source key an employee could never be transferred back to a department they had left. |
| MCP server built on the official Python SDK v2 (`MCPServer`), stdio transport | Writing the protocol by hand; Streamable HTTP | The brief says "any MCP client can start it", which is the stdio model. The SDK handles the handshake and schemas, so the server code is about the data. |
| No free-form SQL tool; each tool has typed, bounded arguments | A `run_query` tool | The model cannot guess table or column names or write a query that changes data. |
| Unknown arguments are refused, not ignored | The SDK default (drops them silently) | A misspelt filter such as `department` instead of `dept_no` would otherwise return unfiltered results that look correct. |
| Keyset pagination on `emp_no`, cursor tied to a fingerprint of the filters | OFFSET paging | Stays fast on deep pages of 240k rows; a cursor reused with other filters is refused instead of returning a wrong page. |
| Summary tools (`salary_summary`, `hiring_summary`) compute figures in SQL | Letting the model page through rows and add them up | An average over 61,386 people would take over 1,200 pages and the model would do the arithmetic; one call returns exact figures. |
| One write tool, `transfer_employee`, in two calls: preview + signed `confirm_token`, then apply | A single call with `confirm: true` | A flag can be set by the model in the same call; a token can only come from a preview the model has already shown. The host can also hold back the second call until a person approves. |
| Token = HMAC over arguments + the assignment being closed + expiry, key held in server memory | Storing pending tokens in the database | No extra state to clean up. Reuse fails by itself, because applying changes the current assignment the token was signed over. |
| Rules re-checked inside `BEGIN IMMEDIATE`; update, insert and audit row in one transaction | Checking once at preview time | Data can change between preview and confirm; a failure mid-way (tested by removing the audit table) leaves nothing half-written. |
| Transferring a department's current manager is refused | Allowing it | It would leave the department with no manager, and choosing a new one is a separate decision this tool does not make. |
| Resources for context (schema, codebook, department overview, audit log); prompts for three repeated tasks | Putting all of it in tool descriptions | Context the model or user reads once does not need to be in every tool call. The audit log as a resource makes changes visible outside the tool that made them. |
| A thin line check in front of the SDK's stdio transport (`hr_mcp/stdio.py`) | The SDK transport as is | The SDK drops a line that is not valid JSON-RPC and sends nothing back, so the client waits forever. The check answers -32700 / -32600 as JSON-RPC 2.0 requires; valid lines pass through untouched. |
| Protocol tests drive the server as a subprocess with raw JSON-RPC, no client library | Testing only through the SDK client | Checks the bytes a real client receives: one JSON object per line, LF endings, correct error codes, the process surviving bad input. |
| Host's MCP client written by hand against the JSON-RPC wire format (`host/mcp_client.py`, about 200 lines) | The SDK's `Client` | The page must show every message in both directions exactly as sent; owning the client makes that a one-line log call at the single write and read points. The server side still uses the SDK, and the protocol tests check the two agree. |
| Child process driven with `subprocess.Popen` and reader threads | `asyncio.create_subprocess_exec` | On Windows asyncio subprocesses need the Proactor event loop; uvicorn with `--reload` runs the Selector loop, where they fail. Threads work under either. |
| The host holds back any `transfer_employee` call that carries a `confirm_token` until a person clicks Approve | Trusting the model to ask first | The model can be wrong or be talked into it; the person's click is the one step it cannot skip. The preview call changes nothing, so it runs without asking. |
| Model reached through the `openai` package with a configurable base URL; Groq `openai/gpt-oss-120b` by default | Groq's own SDK | Swapping to another free provider (Gemini, OpenRouter) is a `.env` change. |
| One question at a time; 429 replies retried after the wait the provider names | Parallel questions | Keeps the live log readable and the free tier's tokens-per-minute limit from failing whole questions. |
| Page is one HTML file, one CSS file and plain JavaScript, served by FastAPI | React or another framework | No build step or Node install for whoever runs it; the page only renders three lists, an answer and a log. |
| Host replaces narrow no-break spaces and non-breaking hyphens in answers with `,` and `-` | Leaving the model's text as is | gpt-oss wrote "61 386" with U+202F and dates with U+2011; they display oddly in Windows PowerShell and break copying and the evaluation's matching. |
| If the model gets a transfer preview and ends its turn without the confirming call, the host offers the approval itself from the server's preview | Relying on the model to make the second call | In the first evaluation run the model asked "If you approve, I will finalize the transfer" in text and never made the call (q14), while in q13 it did. Completing a write now depends only on the person. |
| Evaluation expected values computed by SQL (`eval/ground_truth.py`) and checked against the YAML by a test | Writing expected answers by hand | A typo in an expected figure would show up as a model failure; the test proves the answer key matches the data. |
| Runner talks to the real host over HTTP on a copy of the database | Calling the agent in-process | It exercises what a user gets (host, stdio server, model, approvals) and the write questions cannot change `data/hr.db`. |
| Runner opens a new HTTP connection per request; host keeps idle connections 75 s | Default keep-alive (uvicorn closes idle connections after 5 s) | Two runs on Windows lost one question each to "connection aborted" (WinError 10053/10054). The host was still running and never logged the request: the runner's 5 s pause matched uvicorn's 5 s idle timeout, so a request was sometimes sent on a connection the server was closing. |
| On a connection error the runner records the question as failed and restarts the host only if it has exited | Stopping the whole run | One failed request should not cost the rest of the run; the host log is kept when a restart happens. |
| Answer matching ignores case and thousands separators, and numbers must not match inside larger numbers | Exact string match; asking an LLM to grade | Deterministic and free; "61,386" vs "61386" is formatting, but "141" inside "1414" would be a false pass. |
| Dates default to 2002-08-01 and are refused outside 1985-01-01 to 2002-08-01 | Using today's date | The data stops in 2002; "today" in 2026 would make every current-state answer empty. |

## 3. Things in the data or the problem that surprised me

- "Current" rows use `to_date = 9999-01-01`, a placeholder rather than a date.
- The data ends on 2002-08-01. Anything "as of today" has to use that date, not the real current date; it is stored in the `meta` table as `data_end_date`.
- Only 240,124 of the 300,024 employees are current. Leaving is not recorded directly; it can only be read from the last record's end date.
- Salaries have no currency.
- The source dumps use two layouts (first row on the `INSERT` line, or on the next line).
- 149,733 employees (about half) have a hire date earlier than their first department assignment; for example 10010 was hired in 1989 and first assigned in 1996. Department-based tools treat them as having no department in that gap and say so, rather than guessing one.
- The model (gpt-oss-120b on Groq) formats numbers with U+202F narrow no-break spaces and dates with U+2011 hyphens; the first live answer looked garbled in Windows PowerShell. Responses now declare `charset=utf-8` and the host converts those characters.
- 29 department assignments start and end on the same day (for example 21076 in d005 on 1993-07-25). Picking an employee's latest department by `from_date` returns two rows for them and inflated the "former" count (59,929 instead of 59,900). The tools pick by `to_date`, which is unique per employee, and the counts now reconcile: 240,124 current + 59,900 former = 300,024.

## 4. What I tried that did not work

- Finding each employee's latest department with a correlated `ORDER BY ... LIMIT 1` subquery: an unfiltered search took 4.4 s on the full data. Using `to_date = '9999-01-01'` for current staff and `MAX(to_date)` only where needed brought it to about 1 s.
- Reusing HTTP connections in the evaluation runner: runs 2 and 3 each lost one question to a connection aborted by Windows. My first explanation (something killed the host) was wrong; the next run's log showed the host still running and the request never received. The cause was the 5 s pause equal to uvicorn's 5 s keep-alive. Fixed on both sides.
- Relying on the model to make the confirming `transfer_employee` call: in the first evaluation run it did so in q13 but stopped after the preview in q14 and asked in text. The host now offers any unapplied preview for approval itself.
- The first evaluation required every refusal to come from a tool error. In q11 and q15 the model refused correctly without making the doomed call (it knew from the server's instructions that the data ends in 2002, and from `list_departments` that 111133 is a manager), so they were scored as failures. A refusal now passes if a tool returned an error or no call to the refused tool succeeded; the answer must still give the reason.
- Letting SQLite choose the join order for salaries on a date: it scanned the 2.8M salary rows by date range and took 11.7 s. `CROSS JOIN` fixes the order (department rows first, then each person's salary through the `(emp_no, to_date)` index): 1.4 s.

## 5. Results

The numbers your eval harness printed on the provided dev set, as a table. Say which model and provider you used and how many model calls the full run made.

## 6. What I would do with one more week

Three items, each with the reason it matters.

## 7. Time spent

Rough hours per part. Honest numbers help us calibrate the assessment, they do not affect your score.
