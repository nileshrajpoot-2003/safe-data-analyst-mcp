"""Append-only audit trail: every query attempt, allowed or blocked. Never stores result data."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_SQL_LOGGED = 2000


class AuditLog:
    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()

    def record(self, tool: str, sql: str | None, allowed: bool, reason: str = "", **extra: Any) -> None:
        if self.path is None:
            return
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tool": tool,
            "sql": (sql or "")[:MAX_SQL_LOGGED],
            "allowed": allowed,
            "reason": reason,
            **extra,
        }
        with self._lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        if self.path is None or not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, 100)):]
        return [json.loads(line) for line in lines]
