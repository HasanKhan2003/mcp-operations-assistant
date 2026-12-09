# Decision log

## 1. Approach in five lines

1. The MySQL "employees" sample database (300,024 employees, 2.8M salary rows) is downloaded, checked and loaded into SQLite by `hr-build-db`.
2. An MCP server (`hr-mcp`, official Python SDK, stdio) offers 8 read tools, 1 guarded write tool (`transfer_employee`), 4 resources and 3 prompts.
3. A FastAPI web host starts the server as a child process, talks to it over MCP, and lets a Groq model (`openai/gpt-oss-120b`) choose which tools to call.
4. The page shows the tools, a question box, the answer, an approval card for writes, and a live log of every protocol and model message.
5. `eval/run_eval.py` runs 15 questions with SQL-computed answers through the host; VS Code + GitHub Copilot proves the server works with a real client; the host is deployed on Render behind a password.

## 2. Key decisions

| Decision | What else I considered | Why I chose this |
|---|---|---|
| MySQL employees sample data | Open University Learning Analytics Dataset | Six tables linked by keys and dates, volume that needs paging, and a natural write (a transfer). OULAD's composite keys and 453 MB click file did not fit a one-day build. |
| SQLite, built by a script from a pinned commit with SHA-256 checks; only `INSERT` lines are executed | PostgreSQL; committing the database | One file, nothing to install. The built file (~450 MB) is over GitHub's limit, so it is rebuilt; the checks stop a changed or tampered download from running. |
| Stdio transport, server on the official SDK | Streamable HTTP; writing the server protocol by hand | The brief says "any MCP client can start it", which is the stdio model. The SDK handles the handshake and schemas. |
| Tools designed from users' questions: no SQL tool, typed and bounded arguments, joins and totals inside the tools | One tool per table; a `run_query` tool | The model cannot guess table names, change data through a query, or add up 61,386 salaries itself. |
| The host holds the confirming call until a person approves, and offers any unapplied preview itself | Trusting the model to ask | In evaluation run 1 the model sometimes stopped after the preview and asked in text. Saving now depends only on the person. |
| Expected answers computed by SQL and checked by a test; runner uses a copy of the database | Hand-written answers | A wrong answer key would look like a model failure; writes in the evaluation never change `data/hr.db`. |

## 3. Things in the data or the problem that surprised me

- **The data stops on 2002-08-01**, and "still current" is stored as the date 9999-01-01. The tools treat 2002-08-01 as "today"; otherwise every question about the present would return nothing.
- **About half the employees were hired before their first department assignment began.** For those dates they have no department and no manager, so the tools say so instead of guessing.
- **The model writes numbers and dates with unusual characters** (for example "61 386" with an invisible narrow space). They showed up garbled in Windows PowerShell, so the host converts them to plain "61,386" and "2002-08-01".

## 4. What I tried that did not work

- **Trusting the model to make the second, confirming call for a transfer.** In the first evaluation run it did this for one transfer question but not the other: it stopped and asked in text instead. Now the host shows the approval card itself whenever a preview has not been applied.
- **Counting a refusal as correct only if a tool returned an error.** In two questions the model refused correctly without calling the tool at all, and the evaluation marked them as failures. Now a refusal by either the server or the model counts, as long as the change was not made.
- **Keeping the same connection open between evaluation questions.** Two runs on Windows each lost one question with "connection aborted". The runner waited 5 seconds between questions, and the web server closed idle connections after exactly 5 seconds. Now each question uses a fresh connection.

## 5. Results

Model `openai/gpt-oss-120b` on Groq (free tier); 15 questions in `eval/questions.yaml`. Reports are in `eval/results/`.

| Run | Passed | Model calls | Tool calls | Tokens | Notes |
|---|---|---|---|---|---|
| 1 | 12 / 15 | 34 | 19 | 76,493 | q14 host gap; q11 and q15 scoring too strict (both fixed) |
| 2 | stopped at q03 | n/a | n/a | n/a | connection aborted (keep-alive race) |
| 3 | 14 / 15 | 34 | 20 | 78,744 | q12 lost to the keep-alive race; the other 14 passed |
| 4 (q11, q12) | 2 / 2 | 3 | 1 | 5,394 | after the keep-alive fix |

The full run made **34 model calls**. Runs 3 and 4 together: all 15 questions pass with the final code.

## 6. What I would do with one more week

1. **Add Streamable HTTP with authentication to the MCP server.** The web host is deployed, but the MCP server itself only speaks stdio, so web clients such as claude.ai, which can only reach remote servers, cannot use it directly.
2. **Run the evaluation several times and compare models.** One run per change is weak evidence for a model that does not always choose the same steps; repeats would show how often each question passes, and whether a smaller model (`gpt-oss-20b`) is good enough.
3. **Send fewer tokens per question.** Shorter tool descriptions, or sending only the tools a question needs, would avoid the free tier's 8,000 tokens-per-minute limit, which multi-step questions such as the department report hit.
4. **User log-in with role-based permissions.** The deployed demo has one shared password for everyone. With individual accounts, each user's role would decide what they may do: for example a "viewer" can ask questions, while an "HR manager" can also approve changes such as transfers. The audit log would then record who approved each change.
5. **Follow-up questions.** Each question currently starts a new conversation, so "What is his salary?" after "Who is employee 10001?" does not work. Keeping the conversation between questions would make it a real chat assistant.

## 7. Time spent

| Part | Hours |
|---|---|
| Understanding MCP (ChatGPT and the official documentation), before building | 1 to 2 |
| Planning, data, server, host, evaluation, real client and documents, built with Claude across two sessions (estimated from session times; includes reading and checking) | about 9 |
| Testing on my machine | 0.5 so far |
