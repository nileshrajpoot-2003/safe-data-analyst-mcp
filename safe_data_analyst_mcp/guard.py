"""First line of defence: parse the SQL and refuse anything that is not one plain SELECT.

This layer exists to give the agent a clear reason ("only SELECT is allowed") and to stop obvious abuse early.
It is NOT the only protection: engine.py also enforces everything inside SQLite itself (read-only connection,
authorizer, masked views, timeout), so a query that somehow fools this parser is still stopped.
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError


class QueryBlocked(Exception):
    """The query was refused. `reason` is a short code for the audit log; the message is for the agent."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


_ROOTS = tuple(getattr(exp, name) for name in ("Select", "SetOperation") if hasattr(exp, name))
_FORBIDDEN = tuple(
    getattr(exp, name)
    for name in (
        "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Merge", "Command", "Pragma", "Attach",
        "Detach", "Transaction", "Commit", "Rollback", "Set", "Use", "Into", "Copy", "Analyze",
    )
    if hasattr(exp, name)
)
_DANGEROUS_FUNCTIONS = re.compile(
    r"^(load_extension|readfile|writefile|edit|fts3_tokenizer|randomblob|zeroblob|printf|format|"
    r"sqlite_\w+|pragma_\w+)$",
    re.IGNORECASE,
)


def validate(sql: str, visible_tables: set[str], denied_tables: set[str], max_chars: int) -> list[str]:
    """Return the tables the query reads, or raise QueryBlocked."""
    if not isinstance(sql, str) or not sql.strip():
        raise QueryBlocked("empty", "The query is empty.")
    if len(sql) > max_chars:
        raise QueryBlocked("too_long", f"The query is too long (max {max_chars} characters).")

    try:
        statements = [s for s in sqlglot.parse(sql, read="sqlite") if s is not None]
    except SqlglotError as exc:
        raise QueryBlocked("parse_error", f"Could not parse the SQL: {str(exc).splitlines()[0][:150]}") from None
    if not statements:
        raise QueryBlocked("empty", "The query is empty.")
    if len(statements) > 1:
        raise QueryBlocked("multiple_statements", "Only one statement is allowed per query.")

    tree = statements[0]
    if not isinstance(tree, _ROOTS):
        raise QueryBlocked(
            "not_select",
            f"Blocked: only read-only SELECT queries are allowed (got {type(tree).__name__.upper()}).",
        )
    bad = tree.find(*_FORBIDDEN)
    if bad is not None:
        raise QueryBlocked(
            "forbidden_statement",
            f"Blocked: {type(bad).__name__.upper()} operations are not allowed.",
        )

    for function in tree.find_all(exp.Func):
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if _DANGEROUS_FUNCTIONS.match(name or ""):
            raise QueryBlocked("dangerous_function", f"Blocked: function {name}() is not allowed.")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    used: list[str] = []
    for table in tree.find_all(exp.Table):
        if isinstance(table.this, exp.Func):
            raise QueryBlocked("dangerous_function", "Blocked: table-valued functions are not allowed.")
        name = table.name.lower()
        if table.db or table.catalog:
            raise QueryBlocked("schema_qualified", "Blocked: schema-qualified table names (main.x) are not allowed.")
        if name in cte_names:
            continue
        if name.startswith("sqlite_"):
            raise QueryBlocked("system_table", "Blocked: system tables are not accessible.")
        if name in denied_tables:
            raise QueryBlocked("restricted_table", f"Blocked: table '{table.name}' is restricted by policy.")
        if name not in visible_tables:
            known = ", ".join(sorted(visible_tables))
            raise QueryBlocked("unknown_table", f"Unknown table '{table.name}'. Available tables: {known}.")
        used.append(name)
    return sorted(set(used))
