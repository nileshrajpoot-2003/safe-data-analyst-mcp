"""End to end: a real MCP client talking to the server (in memory)."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from mcp.client import Client

from safe_data_analyst_mcp import server
from safe_data_analyst_mcp.audit import AuditLog
from safe_data_analyst_mcp.engine import SafeDatabase
from tests.helpers import shared_db_file
from safe_data_analyst_mcp.config import Policy

EXPECTED = {"list_tables", "describe_table", "sample_rows", "run_query", "explain_query", "recent_audit_log"}


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.audit_path = Path(tmp.name) / "audit.jsonl"
        server.configure(SafeDatabase(Policy(database_path=shared_db_file(), timeout_seconds=2)), AuditLog(self.audit_path))

    def call(self, name, args=None):
        async def go():
            async with Client(server.mcp) as client:
                return await client.call_tool(name, args or {})

        return asyncio.run(go())

    @staticmethod
    def data(result):
        return json.loads(result.content[0].text)

    def test_tool_list_and_read_only_hints(self):
        async def go():
            async with Client(server.mcp) as client:
                return (await client.list_tools()).tools

        tools = asyncio.run(go())
        self.assertEqual({t.name for t in tools}, EXPECTED)
        self.assertTrue(all(t.annotations.read_only_hint for t in tools))
        run_query = next(t for t in tools if t.name == "run_query")
        self.assertEqual(sorted(run_query.input_schema["properties"]), ["sql"])  # no leaked internals

    def test_normal_analysis_flow(self):
        tables = self.data(self.call("list_tables"))["tables"]
        self.assertEqual({t["table"] for t in tables}, {"customers", "order_items", "orders", "products"})
        columns = [c["name"] for c in self.data(self.call("describe_table", {"table": "orders"}))["columns"]]
        self.assertIn("order_date", columns)
        result = self.data(self.call("run_query", {"sql": "SELECT status, count(*) FROM orders GROUP BY status"}))
        self.assertEqual(sum(n for _, n in result["rows"]), 3000)

    def test_sample_rows_are_masked_and_limited(self):
        rows = self.data(self.call("sample_rows", {"table": "customers", "limit": 999}))["rows"]
        self.assertEqual(len(rows), 20)
        self.assertIn("***@", rows[0][2])

    def test_blocked_query_returns_an_error_the_agent_can_read(self):
        result = self.call("run_query", {"sql": "DROP TABLE customers"})
        self.assertTrue(result.is_error)
        self.assertIn("only read-only SELECT", result.content[0].text)
        restricted = self.call("run_query", {"sql": "SELECT salary FROM employees"})
        self.assertIn("restricted by policy", restricted.content[0].text)

    def test_audit_log_records_allowed_and_blocked(self):
        self.call("run_query", {"sql": "SELECT 1"})
        self.call("run_query", {"sql": "DELETE FROM orders"})
        entries = self.data(self.call("recent_audit_log", {"limit": 5}))["entries"]
        self.assertEqual([(e["allowed"], e["reason"]) for e in entries[-2:]], [(True, ""), (False, "not_select")])
        self.assertEqual(entries[-1]["sql"], "DELETE FROM orders")

    def test_audit_log_never_contains_result_data(self):
        self.call("run_query", {"sql": "SELECT name FROM customers LIMIT 5"})
        self.assertNotIn("Tara Singh", self.audit_path.read_text(encoding="utf-8"))

    def test_explain_does_not_run_the_query(self):
        plan = self.data(self.call("explain_query", {"sql": "SELECT * FROM orders WHERE customer_id = 5"}))["plan"]
        self.assertTrue(any("orders" in line.lower() for line in plan))

    def test_resource(self):
        async def go():
            async with Client(server.mcp) as client:
                return await client.read_resource("schema://overview")

        text = asyncio.run(go()).contents[0].text
        self.assertIn("**customers**", text)
        self.assertNotIn("employees", text)


if __name__ == "__main__":
    unittest.main()
