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

## 3. Things in the data or the problem that surprised me

- "Current" rows use `to_date = 9999-01-01`, a placeholder rather than a date.
- The data ends on 2002-08-01. Anything "as of today" has to use that date, not the real current date; it is stored in the `meta` table as `data_end_date`.
- Only 240,124 of the 300,024 employees are current. Leaving is not recorded directly; it can only be read from the last record's end date.
- Salaries have no currency.
- The source dumps use two layouts (first row on the `INSERT` line, or on the next line).

## 4. What I tried that did not work

At least one item. What it was, how you noticed, what you changed.

## 5. Results

The numbers your eval harness printed on the provided dev set, as a table. Say which model and provider you used and how many model calls the full run made.

## 6. What I would do with one more week

Three items, each with the reason it matters.

## 7. Time spent

Rough hours per part. Honest numbers help us calibrate the assessment, they do not affect your score.
