"""Natural-language questions -> guarded DuckDB SQL -> results."""

from .agent import AgentResult, SQLAgent
from .config import Settings

__all__ = ["AgentResult", "SQLAgent", "Settings"]
