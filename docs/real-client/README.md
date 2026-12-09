# Real MCP client: VS Code + GitHub Copilot

The server was run by VS Code (GitHub Copilot chat, free plan) from [`.vscode/mcp.json`](../../.vscode/mcp.json):
VS Code starts `uv run hr-mcp` as a child process and talks to it over stdio, the same way the web host does.
It used a separate copy of the database (`data/hr-vscode.db`).

| Screenshot | What it shows |
|---|---|
| [01-server-running.png](01-server-running.png) | `.vscode/mcp.json` with VS Code reporting the `hr-records` server as running |
| [02-mcp-servers.png](02-mcp-servers.png) | `hr-records` listed and enabled among VS Code's MCP servers |
| [03-tool-permission.png](03-tool-permission.png) | Copilot asking permission before calling `get_employee_manager` with `{"emp_no": 10010, "on_date": "1997-01-01"}` |
| [04-answer.png](04-answer.png) | The answer: Oscar Ghazalie (110420), which matches the expected value for this question in `eval/questions.yaml` (q04) |

## Transcript

> **User:** #hr-records Who was employee 10010's manager on 1997-01-01?
>
> **Copilot** (model chosen by Copilot: MAI Code 2 Flash) requests the tool call
> `hr-records: get_employee_manager {"emp_no": 10010, "on_date": "1997-01-01"}` and waits for permission.
>
> **User:** Allow once.
>
> **Copilot:** Oscar Ghazalie (employee 110420) was employee 10010's manager on 1997-01-01.

## Note on the VS Code warning

VS Code marks this server "Partially supported" for Copilot's newer agent runtime, which reads a
root `.mcp.json` file that has no working-directory setting. The server needs `cwd` so that `uv run`
finds the project, so it stays in `.vscode/mcp.json`; the standard Copilot chat used above reads it.
