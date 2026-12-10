import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    db_path: str = field(default_factory=lambda: _env("SQLAGENT_DB", "data/tpch.duckdb"))
    model: str = field(default_factory=lambda: _env("SQLAGENT_MODEL", "openai/gpt-oss-120b"))
    # one generation + up to two repairs
    max_attempts: int = field(default_factory=lambda: int(_env("SQLAGENT_MAX_ATTEMPTS", "3")))
    # rows returned to the caller; the guard adds/caps LIMIT to this
    row_limit: int = field(default_factory=lambda: int(_env("SQLAGENT_ROW_LIMIT", "500")))
    # seconds before a running query is interrupted
    timeout_s: float = field(default_factory=lambda: float(_env("SQLAGENT_TIMEOUT", "10")))
    groq_api_key: str = field(default_factory=lambda: _env("GROQ_API_KEY", ""), repr=False)
