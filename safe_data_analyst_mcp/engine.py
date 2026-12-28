"""Runs agent-written SQL with several independent safety layers (defence in depth).

1. guard.py     - parse the SQL; only a single SELECT is accepted, with clear error messages.
2. read-only    - the database file is opened with mode=ro and PRAGMA query_only=ON.
3. authorizer   - SQLite calls our hook for every table, column and function the query touches:
                  system tables, denied tables and direct base-table reads are refused, and only an
                  allow-list of functions may run. This works even if the parser is fooled.
4. masked views - every table is exposed through a TEMP view that masks sensitive columns, so no
                  expression (substr(email, ...), lower(email), ...) can ever see the raw value.
5. limits       - a timeout (progress handler), a row cap, and size limits on strings and SQL.
"""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any

from . import guard
from .config import Policy
from .guard import QueryBlocked

ALLOWED_FUNCTIONS = frozenset(
    """abs avg ceil ceiling coalesce concat count date datetime floor glob group_concat ifnull iif instr julianday
    length like lower ltrim max min nullif replace round rtrim sqrt strftime substr substring sum time total trim
    typeof unixepoch upper
    row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value nth_value
    mask_email mask_phone mask_redact""".split()
)


# ---- masking functions (registered inside SQLite so views can use them) -------------------------
def mask_email(value: Any) -> Any:
    if not isinstance(value, str) or "@" not in value:
        return value if value is None else "[masked]"
    local, _, domain = value.rpartition("@")
    return f"{local[:1]}***@{domain}"


def mask_phone(value: Any) -> Any:
    if value is None:
        return None
    digits = re.sub(r"\D", "", str(value))
    return "*" * max(len(digits) - 4, 0) + digits[-4:]


def mask_redact(value: Any) -> Any:
    return None if value is None else "[REDACTED]"


MASKERS = {"mask_email": mask_email, "mask_phone": mask_phone, "mask_redact": mask_redact}


@dataclass
class Column:
    name: str
    type: str
    primary_key: bool
    masked_by: str | None = None
    allowed_values: list[str] | None = None  # set for low-cardinality text columns (e.g. status)


@dataclass
class Table:
    name: str
    columns: list[Column]
    foreign_keys: list[dict[str, str]] = field(default_factory=list)
    row_count: int = 0


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class SafeDatabase:
    def __init__(self, policy: Policy):
        self.policy = policy
        self.tables = self._introspect()

    # ---- schema (read once, with a plain read-only connection) ----------------------------------
    def _raw(self) -> sqlite3.Connection:
        uri = f"file:{self.policy.database_path.resolve().as_posix()}?mode=ro"
        return sqlite3.connect(uri, uri=True)

    def _introspect(self) -> dict[str, Table]:
        if not self.policy.database_path.exists():
            raise ValueError(f"Database file not found: {self.policy.database_path}")
        tables: dict[str, Table] = {}
        conn = self._raw()
        try:
            names = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            for name in names:
                if name.lower() in self.policy.deny_tables:
                    continue
                columns = [
                    Column(r[1], r[2] or "", bool(r[5]), self.policy.mask_function_for(r[1]))
                    for r in conn.execute(f"PRAGMA table_info({_quote(name)})")
                ]
                fks = [{"column": r[3], "references": f"{r[2]}.{r[4]}"}
                       for r in conn.execute(f"PRAGMA foreign_key_list({_quote(name)})")]
                count = conn.execute(f"SELECT COUNT(*) FROM {_quote(name)}").fetchone()[0]
                for column in columns:
                    if column.masked_by or column.primary_key or "CHAR" not in column.type.upper() and "TEXT" not in column.type.upper():
                        continue
                    values = [r[0] for r in conn.execute(
                        f"SELECT DISTINCT {_quote(column.name)} FROM {_quote(name)} LIMIT 11") if r[0] is not None]
                    if 0 < len(values) <= 10 and count >= 3 * len(values):
                        column.allowed_values = sorted(str(v) for v in values)
                tables[name.lower()] = Table(name, columns, fks, count)
        finally:
            conn.close()
        return tables

    # ---- a fresh, locked-down connection for every query ----------------------------------------
    def _locked_connection(self) -> sqlite3.Connection:
        conn = self._raw()
        for name, function in MASKERS.items():
            conn.create_function(name, 1, function, deterministic=True)
        for table in self.tables.values():
            columns = ", ".join(
                f"{column.masked_by}({_quote(column.name)}) AS {_quote(column.name)}" if column.masked_by
                else _quote(column.name)
                for column in table.columns
            )
            conn.execute(f"CREATE TEMP VIEW {_quote(table.name)} AS SELECT {columns} FROM main.{_quote(table.name)}")
        conn.execute("PRAGMA query_only = ON")
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, self.policy.max_sql_chars * 2)
        conn.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 10)
        conn.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 50)
        conn.set_authorizer(self._authorizer)
        return conn

    def _authorizer(self, action, arg1, arg2, database, source):  # noqa: D401 - sqlite callback
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION:
            return sqlite3.SQLITE_OK if (arg2 or "").lower() in ALLOWED_FUNCTIONS else sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_READ:
            table = (arg1 or "").lower()
            if table.startswith("sqlite_") or table in self.policy.deny_tables:
                return sqlite3.SQLITE_DENY
            # Base tables (database 'main') may only be read by our own masked views, never by the query.
            # A read that names a column and does not come from one of our views is a raw read: refuse it.
            # (SQLite also reports an empty column name for things like count(*); that exposes no data.)
            if database == "main" and source is None and arg2:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY  # INSERT, UPDATE, DELETE, DROP, ATTACH, PRAGMA, CREATE, ...

    # ---- public API ------------------------------------------------------------------------------
    def execute(self, sql: str) -> dict[str, Any]:
        """Validate and run one SELECT. Returns rows (masked, capped) or raises QueryBlocked."""
        tables_used = guard.validate(
            sql, set(self.tables), set(self.policy.deny_tables), self.policy.max_sql_chars
        )
        sql = sql.strip().rstrip(";").strip()
        conn = self._locked_connection()
        deadline = time.monotonic() + self.policy.timeout_seconds
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 2000)
        started = time.monotonic()
        try:
            cursor = conn.execute(sql)
            columns = [d[0] for d in cursor.description or []]
            fetched = cursor.fetchmany(self.policy.max_rows + 1)
        except sqlite3.OperationalError as exc:
            if "interrupted" in str(exc).lower():
                raise QueryBlocked("timeout", f"The query took longer than {self.policy.timeout_seconds:g}s and was stopped.") from None
            raise QueryBlocked("sql_error", f"SQL error: {exc}") from None
        except sqlite3.DatabaseError as exc:
            if "not authorized" in str(exc).lower() or "authoriz" in str(exc).lower():
                raise QueryBlocked("not_authorized", "Blocked: that query touches data or functions that are not permitted.") from None
            raise QueryBlocked("sql_error", f"SQL error: {exc}") from None
        finally:
            conn.close()

        truncated = len(fetched) > self.policy.max_rows
        rows = [[_json_safe(v) for v in row] for row in fetched[: self.policy.max_rows]]
        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "tables_used": tables_used,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            **({"note": f"Showing the first {self.policy.max_rows} rows only. Add filters or aggregate."} if truncated else {}),
        }

    def explain(self, sql: str) -> dict[str, Any]:
        """Show SQLite's plan for a (validated) SELECT without running it."""
        guard.validate(sql, set(self.tables), set(self.policy.deny_tables), self.policy.max_sql_chars)
        sql = sql.strip().rstrip(";").strip()
        conn = self._locked_connection()
        try:
            plan = [r[3] for r in conn.execute(f"EXPLAIN QUERY PLAN {sql}")]
        except sqlite3.DatabaseError as exc:
            raise QueryBlocked("sql_error", f"SQL error: {exc}") from None
        finally:
            conn.close()
        return {"plan": plan}

    def describe(self, name: str) -> dict[str, Any]:
        table = self.tables.get((name or "").strip().lower())
        if table is None:
            raise QueryBlocked("unknown_table", f"Unknown table '{name}'. Available tables: {', '.join(sorted(self.tables))}.")
        return {
            "table": table.name,
            "row_count": table.row_count,
            "columns": [
                {"name": c.name, "type": c.type, "primary_key": c.primary_key,
                 **({"masked": "values are hidden (privacy policy)"} if c.masked_by else {}),
                 **({"allowed_values": c.allowed_values} if c.allowed_values else {})}
                for c in table.columns
            ],
            "foreign_keys": table.foreign_keys,
        }

    def overview(self) -> list[dict[str, Any]]:
        return [
            {"table": t.name, "row_count": t.row_count, "columns": [c.name for c in t.columns]}
            for t in sorted(self.tables.values(), key=lambda t: t.name)
        ]


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return f"<binary {len(value)} bytes>"
    return value
