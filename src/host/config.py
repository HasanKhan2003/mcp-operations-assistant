"""Host settings, read from environment variables and the project's .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    db_path: Path
    host: str = "127.0.0.1"
    port: int = 8000
    max_steps: int = 8  # model calls per question before the host gives up
    max_tool_result_chars: int = 12_000  # longer tool results are cut before going to the model
    access_password: str = ""  # when set, the whole site needs this password (for a deployed host)

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv(PROJECT_ROOT / ".env")
        db_path = Path(os.environ.get("HR_DB_PATH", "data/hr.db"))
        if not db_path.is_absolute():
            db_path = PROJECT_ROOT / db_path
        return cls(
            llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
            llm_base_url=os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1").strip(),
            llm_model=os.environ.get("LLM_MODEL", "openai/gpt-oss-120b").strip(),
            db_path=db_path,
            host=os.environ.get("HOST_BIND", "127.0.0.1"),
            port=int(os.environ.get("PORT", os.environ.get("HOST_PORT", "8000"))),
            access_password=os.environ.get("ACCESS_PASSWORD", "").strip(),
        )
