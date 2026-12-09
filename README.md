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

## Data source

MySQL "employees" sample database. Original data by Fusheng Wang and Carlo Zaniolo; relational schema by Giuseppe Maxia; maintained at
[datacharmer/test_db](https://github.com/datacharmer/test_db), licensed under
[CC BY-SA 3.0](http://creativecommons.org/licenses/by-sa/3.0/).
