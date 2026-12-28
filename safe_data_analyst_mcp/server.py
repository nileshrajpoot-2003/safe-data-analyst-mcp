"""MCP server: a safe, read-only window onto one SQLite database."""
from __future__ import annotations

import functools

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .audit import AuditLog
from .config import Policy
from .engine import SafeDatabase
from .guard import QueryBlocked

INSTRUCTIONS = """Read-only data analyst for a SQLite database.
Workflow: call list_tables, then describe_table for the tables you need, then run_query with ONE SELECT.
Rules enforced by the server (you cannot change them): only SELECT is allowed; results are capped at a
maximum number of rows and a time limit; sensitive columns (email, phone, ...) are masked and some tables
are restricted. Use SQLite SQL (strftime for dates). Prefer aggregation over fetching raw rows.
If a query is blocked, read the reason and write a compliant query; never try to bypass the safeguards.
Never invent numbers: report only what the query returned."""

mcp = MCPServer("safe-data-analyst", instructions=INSTRUCTIONS, version="0.1.0")

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)

_db: SafeDatabase | None = None
_audit: AuditLog | None = None


def configure(db: SafeDatabase, audit: AuditLog | None = None) -> None:
    """Used by tests and embedders to inject a database."""
    global _db, _audit
    _db, _audit = db, audit or AuditLog(None)


def _state() -> tuple[SafeDatabase, AuditLog]:
    global _db, _audit
    if _db is None:
        policy = Policy.from_env()
        _db, _audit = SafeDatabase(policy), AuditLog(policy.audit_log_path)
    return _db, _audit  # type: ignore[return-value]


def tool(fn):
    """Register fn as a read-only tool; blocked queries become readable errors and are audited."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        db, audit = _state()
        sql = kwargs.get("sql")
        try:
            result = fn(db, *args, **kwargs)
        except QueryBlocked as exc:
            audit.record(fn.__name__, sql, allowed=False, reason=exc.reason)
            raise ToolError(str(exc)) from exc
        audit.record(
            fn.__name__, sql, allowed=True,
            rows=result.get("row_count") if isinstance(result, dict) else None,
            ms=result.get("elapsed_ms") if isinstance(result, dict) else None,
        )
        return result

    # hide the injected `db` parameter from the tool's public signature
    import inspect
    signature = inspect.signature(fn)
    wrapper.__signature__ = signature.replace(parameters=list(signature.parameters.values())[1:])
    wrapper.__annotations__ = {k: v for k, v in fn.__annotations__.items() if k != "db"}
    return mcp.tool(annotations=READ)(wrapper)


@tool
def list_tables(db: SafeDatabase) -> dict:
    """List the tables you can query, with row counts and column names. Start here."""
    return {"tables": db.overview()}


@tool
def describe_table(db: SafeDatabase, table: str) -> dict:
    """Columns, types, keys and foreign keys of one table. Columns marked 'masked' hide their real values."""
    return db.describe(table)


@tool
def sample_rows(db: SafeDatabase, table: str, limit: int = 5) -> dict:
    """A few example rows from a table (sensitive columns masked). `limit` is 1-20."""
    name = db.describe(table)["table"]
    return db.execute(f'SELECT * FROM "{name}" LIMIT {max(1, min(int(limit), 20))}')


@tool
def run_query(db: SafeDatabase, sql: str) -> dict:
    """Run ONE read-only SELECT (SQLite dialect) and return columns and rows. Results are capped, have a time
    limit and mask sensitive columns. Anything other than a single SELECT is refused."""
    return db.execute(sql)


@tool
def explain_query(db: SafeDatabase, sql: str) -> dict:
    """Show how SQLite would execute a SELECT, without running it. Useful for checking slow queries."""
    return db.explain(sql)


@mcp.tool(annotations=READ)
def recent_audit_log(limit: int = 10) -> dict:
    """The most recent query attempts (allowed and blocked), newest last. Result data is never logged."""
    _, audit = _state()
    return {"entries": audit.recent(limit)}


@mcp.resource("schema://overview", mime_type="text/markdown")
def schema_overview() -> str:
    """Markdown overview of the queryable tables."""
    db, _ = _state()
    lines = ["# Database overview", ""]
    for table in db.overview():
        lines.append(f"- **{table['table']}** ({table['row_count']} rows): {', '.join(table['columns'])}")
    return "\n".join(lines)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
