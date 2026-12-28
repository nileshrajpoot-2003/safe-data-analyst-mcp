"""Settings that decide what the agent may see and do."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

# Column-name patterns that are masked automatically in EVERY table, and how.
DEFAULT_MASK_RULES: tuple[tuple[str, str], ...] = (
    (r"e[-_]?mail", "mask_email"),
    (r"phone|mobile|contact_?no", "mask_phone"),
    (r"ssn|aadhaar|pan_?number|passport|card_?number|password|token|secret", "mask_redact"),
)


@dataclass(frozen=True)
class Policy:
    database_path: Path
    max_rows: int = 200
    timeout_seconds: float = 5.0
    max_sql_chars: int = 4000
    deny_tables: frozenset[str] = frozenset({"employees"})
    mask_rules: tuple[tuple[str, str], ...] = DEFAULT_MASK_RULES
    audit_log_path: Path | None = None

    def mask_function_for(self, column_name: str) -> str | None:
        """Name of the masking function for this column, or None if it is not sensitive."""
        for pattern, function in self.mask_rules:
            if re.search(pattern, column_name, flags=re.IGNORECASE):
                return function
        return None

    @classmethod
    def from_env(cls) -> "Policy":
        database = os.getenv("SDA_DATABASE")
        if not database:
            raise ValueError(
                "Set SDA_DATABASE to the path of a SQLite file (create a sample with `python -m "
                "safe_data_analyst_mcp.sample_db shop.db`)."
            )
        deny = os.getenv("SDA_DENY_TABLES")
        audit = os.getenv("SDA_AUDIT_LOG")
        return cls(
            database_path=Path(database),
            max_rows=int(os.getenv("SDA_MAX_ROWS", "200")),
            timeout_seconds=float(os.getenv("SDA_TIMEOUT_SECONDS", "5")),
            deny_tables=frozenset(t.strip().lower() for t in deny.split(",") if t.strip())
            if deny is not None
            else frozenset({"employees"}),
            audit_log_path=Path(audit) if audit else Path("audit_log.jsonl"),
        )
