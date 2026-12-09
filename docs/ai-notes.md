# Working notes for AI_USAGE.md

A running log, kept during the build, of AI suggestions that were changed, rejected or checked.
Used to write AI_USAGE.md at the end.

| Date | Suggestion | What happened |
|---|---|---|
| 2026-12-09 | Use the Open University Learning Analytics Dataset (OULAD) | Dropped: seven tables with composite keys and a 453 MB click file were too much for a one-day build. Switched to the MySQL employees sample database. |
| 2026-12-09 | "SQLite fits the stdio setup" | Questioned: the database and the transport are independent choices. The real reason for stdio is the brief's wording ("any MCP client can start it"). |
| 2026-12-09 | Planned model `llama-3.3-70b-versatile` | Checked Groq's changelog: that model was shut down in August 2026. Switched to `openai/gpt-oss-120b`. |
| 2026-12-09 | Two write tools (salary change and transfer) | Reduced to one (`transfer_employee`); the brief asks for at least one. |
| 2026-12-09 | Dump check assumed every `INSERT` line carries its first row | Wrong: the first build on the real files stopped at `load_departments.dump`, which puts its rows on the next line. The check now accepts both layouts and the test fixture writes both. |
| 2026-12-09 | First version of the dump check allowed any line starting with `(` | Too loose: `(1,'a');DROP TABLE ...` would have passed. Replaced with a pattern that matches exactly one row of values per line, with tests for that case. |
