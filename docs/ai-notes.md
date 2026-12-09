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
| 2026-12-09 | Plan said malformed tool arguments would come back as JSON-RPC errors | Checked against SDK v2: unknown tools and invalid arguments come back as tool results with `isError: true` (the current spec treats them as tool execution errors). JSON-RPC errors remain for malformed protocol messages. Plan corrected. |
| 2026-12-09 | Assumed the SDK rejects unknown tool arguments | Tested: it drops them silently. Added a check in `HRServer.call_tool` and `additionalProperties: false` in every schema. |
| 2026-12-09 | First search query picked the latest department by `from_date` | Counts did not reconcile (59,929 former + 240,124 current ≠ 300,024). Cause: 29 zero-length assignments share a `from_date`. Switched to `to_date`. |
| 2026-12-09 | Code comment claimed overlaps were "checked when building" | They were not. Added the check to `hr-build-db` (no employee may have two departments, titles or salaries on one date), with a test, so the comment is true. |
| 2026-12-09 | Plan said tokens would be stored server-side with an expiry | Changed to a signed token (HMAC) so no state needs cleaning up; single use follows from signing over the assignment the transfer closes. Covered by tests for reuse, other arguments, expiry, another server's key, and a stale token after a different transfer. |
| 2026-12-09 | Relied on the SDK's handling of bad prompt arguments | Tested: a missing or malformed prompt argument came back as a generic "Internal server error" (-32603) with no reason. `HRServer.get_prompt` now returns invalid-params (-32602) with the reason, for unknown prompts, unknown or missing arguments and bad values. |
| 2026-12-09 | Assumed the SDK answers broken JSON with a JSON-RPC parse error | Tested over a real pipe: it sends nothing, so the client hangs. Added `hr_mcp/stdio.py` to reply -32700 / -32600, with a protocol test for each kind of broken message. |
| 2026-12-09 | Plan said the server would speak the 2026-07-28 protocol revision | Tested: over stdio `initialize`, SDK 2.3 negotiates 2025-11-25 even when the client asks for 2026-07-28. The tests and README state 2025-11-25. |
| 2026-12-09 | First WebSocket test read a fixed 30 log entries | It hung: fewer than 30 existed and the test client has no receive timeout. The test now reads exactly the number of entries `/api/log` reports. |
| 2026-12-09 | First page version left the "waiting" step in place after approval | Seen in a screenshot of the approve flow: the list showed the applied call and a stale "waiting" row. The host now replaces the placeholder with the real outcome; a test checks it. |
