# Working notes for AI_USAGE.md

A running log, kept during the build, of AI suggestions that were changed, rejected or checked.
Used to write AI_USAGE.md at the end.

| Date | Suggestion | What happened |
|---|---|---|
| 2026-12-09 | Use the Open University Learning Analytics Dataset (OULAD) | Dropped: seven tables with composite keys and a 453 MB click file were too much for a one-day build. Switched to the MySQL employees sample database. |
| 2026-12-09 | "SQLite fits the stdio setup" | Questioned: the database and the transport are independent choices. The real reason for stdio is the brief's wording ("any MCP client can start it"). |
| 2026-12-09 | Planned model `llama-3.3-70b-versatile` | Checked Groq's changelog: that model was shut down in August 2026. Switched to `openai/gpt-oss-120b`. |
| 2026-12-09 | Two write tools (salary change and transfer) | Reduced to one (`transfer_employee`); the brief asks for at least one. |
