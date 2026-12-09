# Container image for deploying the web host (with the MCP server and the database inside).
#
#   docker build -t hr-mcp .
#   docker run -p 8000:8000 -e LLM_API_KEY=... -e ACCESS_PASSWORD=... hr-mcp
#
# The database is built while the image is built, so the container starts in seconds and needs
# no disk of its own. Transfers made in the deployed demo last until the container restarts.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

RUN pip install --no-cache-dir "uv>=0.9,<1"

WORKDIR /app

# Dependencies first, so this layer is reused when only the code changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev

# Download the source data, check it and build data/hr.db; the raw dumps are not kept.
RUN .venv/bin/hr-build-db && rm -rf data/raw

# Listen on all interfaces; hosting platforms set PORT themselves.
ENV HOST_BIND=0.0.0.0 \
    PORT=8000 \
    HOST_LOG_LEVEL=info
EXPOSE 8000

CMD [".venv/bin/hr-host"]
