# MCP Operations Assistant

An MCP server that exposes an HR database (employees, departments, managers, titles, salaries) to AI assistants through the [Model Context Protocol](https://modelcontextprotocol.io), and a web host that starts the server, lists its tools, answers questions with an LLM, and shows every protocol message in both directions.

> Work in progress. Sections below are filled in as each module is committed.

## Project layout

```
src/hr_mcp/   MCP server (stdio)
src/host/     web host: FastAPI backend, MCP client, LLM agent loop, web page
scripts/      database build script
tests/        automated tests
eval/         evaluation questions, expected answers and runner
docs/         real-client proof and working notes
```

## Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv sync
uv run pytest
```

## Data source

MySQL "employees" sample database by Fusheng Wang and Carlo Zaniolo, maintained at
[datacharmer/test_db](https://github.com/datacharmer/test_db), licensed under
[CC BY-SA 3.0](http://creativecommons.org/licenses/by-sa/3.0/).
