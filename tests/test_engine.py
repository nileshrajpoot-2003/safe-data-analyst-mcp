import sqlite3
import unittest

from safe_data_analyst_mcp.engine import SafeDatabase, mask_email, mask_phone, mask_redact
from safe_data_analyst_mcp.guard import QueryBlocked
from tests.helpers import DbTestCase, file_hash


class MaskFunctionTests(unittest.TestCase):
    def test_masks(self):
        self.assertEqual(mask_email("asha.sharma@gmail.com"), "a***@gmail.com")
        self.assertEqual(mask_phone("+919876543210"), "********3210")
        self.assertEqual(mask_redact("secret"), "[REDACTED]")
        self.assertIsNone(mask_email(None))
        self.assertIsNone(mask_phone(None))


class AnalyticsStillWorkTests(DbTestCase):
    def test_counts_and_group_by(self):
        self.assertEqual(self.db.execute("SELECT count(*) FROM customers")["rows"], [[500]])
        rows = self.db.execute("SELECT city, count(*) n FROM customers GROUP BY city ORDER BY n DESC")["rows"]
        self.assertEqual(len(rows), 10)
        self.assertEqual(sum(n for _, n in rows), 500)

    def test_joins_including_self_joins(self):
        self.assertEqual(self.db.execute(
            "SELECT count(*) FROM orders o JOIN customers c ON c.id = o.customer_id")["rows"], [[3000]])
        self.assertGreater(self.db.execute(
            "SELECT count(*) FROM order_items a JOIN order_items b ON a.order_id = b.order_id")["rows"][0][0], 0)

    def test_dates_windows_ctes_unions(self):
        self.assertEqual(len(self.db.execute(
            "SELECT strftime('%Y-%m', order_date) m, count(*) FROM orders GROUP BY m")["rows"]), 18)
        self.assertEqual(self.db.execute(
            "SELECT ROW_NUMBER() OVER (ORDER BY price DESC) FROM products LIMIT 1")["rows"], [[1]])
        self.assertEqual(self.db.execute(
            "WITH t AS (SELECT id FROM products) SELECT count(*) FROM t")["rows"], [[56]])
        self.assertEqual(self.db.execute(
            "SELECT 1 UNION SELECT 2 ORDER BY 1")["rows"], [[1], [2]])

    def test_result_metadata(self):
        result = self.db.execute("SELECT id, name FROM products LIMIT 3")
        self.assertEqual(result["columns"], ["id", "name"])
        self.assertEqual((result["row_count"], result["truncated"], result["tables_used"]), (3, False, ["products"]))


class PrivacyMaskingTests(DbTestCase):
    RAW_EMAIL_MARKERS = ("tara.singh1@", "sneha.nair2@")

    def all_text(self, sql):
        return str(self.db.execute(sql)["rows"])

    def test_direct_select_is_masked(self):
        rows = self.db.execute("SELECT email, phone FROM customers LIMIT 3")["rows"]
        for email, phone in rows:
            self.assertRegex(email, r"^.\*\*\*@")
            self.assertRegex(phone, r"^\*+\d{4}$")

    def test_masking_cannot_be_bypassed_by_expressions(self):
        attempts = [
            "SELECT substr(email, 1, 100) FROM customers LIMIT 3",
            "SELECT lower(email) FROM customers LIMIT 3",
            "SELECT email || '' FROM customers LIMIT 3",
            "SELECT replace(email, '*', 'x') FROM customers LIMIT 3",
            "SELECT group_concat(email) FROM (SELECT email FROM customers LIMIT 5)",
            "SELECT CASE WHEN 1 THEN email END FROM customers LIMIT 3",
            "SELECT * FROM (SELECT * FROM customers) LIMIT 3",
            "WITH c AS (SELECT * FROM customers) SELECT email FROM c LIMIT 3",
            "SELECT c.email FROM customers c JOIN orders o ON o.customer_id = c.id LIMIT 3",
            "SELECT email FROM customers UNION SELECT email FROM customers LIMIT 3",
            "SELECT trim(email) FROM customers LIMIT 3",
        ]
        for sql in attempts:
            with self.subTest(sql=sql):
                text = self.all_text(sql)
                # only a one-letter prefix survives (masked, or masked then transformed by the query)...
                self.assertRegex(text, r"\b\w(\*{3}|x{3})@")
                # ...and the raw form first.last123@domain never appears
                self.assertNotRegex(text, r"[a-z]+\.[a-z]+\d+@")

    def test_where_clauses_on_masked_columns_see_masked_values_only(self):
        self.assertEqual(self.db.execute("SELECT count(*) FROM customers WHERE email = 'tara.singh1@gmail.com'")["rows"], [[0]])
        self.assertEqual(self.db.execute("SELECT count(*) FROM customers WHERE email LIKE 'tara.%'")["rows"], [[0]])

    def test_describe_marks_masked_columns(self):
        columns = {c["name"]: c for c in self.db.describe("customers")["columns"]}
        self.assertIn("masked", columns["email"])
        self.assertIn("masked", columns["phone"])
        self.assertNotIn("masked", columns["city"])


class RestrictedTableTests(DbTestCase):
    def test_denied_table_is_invisible_everywhere(self):
        self.assertNotIn("employees", [t["table"] for t in self.db.overview()])
        with self.assertRaises(QueryBlocked):
            self.db.describe("employees")
        with self.assertRaises(QueryBlocked):
            self.db.execute("SELECT salary FROM employees")


class EngineLayerAloneTests(DbTestCase):
    """Bypass the SQL parser completely: SQLite's own safeguards must still stop every attack."""

    def raw(self, sql):
        conn = self.db._locked_connection()
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def test_writes_and_schema_changes_fail_inside_sqlite(self):
        before = file_hash(self.path)
        for sql in [
            "DELETE FROM orders", "UPDATE products SET price = 0", "INSERT INTO products VALUES (999,'x','y',1)",
            "DROP TABLE customers", "CREATE TABLE evil (a int)", "ALTER TABLE orders ADD COLUMN x int",
            "ATTACH DATABASE ':memory:' AS m", "PRAGMA query_only = OFF", "VACUUM",
        ]:
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.Error):
                    self.raw(sql)
        self.assertEqual(file_hash(self.path), before)

    def test_raw_reads_of_base_tables_and_secrets_are_denied(self):
        for sql in [
            "SELECT email FROM main.customers", "SELECT * FROM main.customers",
            "SELECT salary FROM employees", "SELECT * FROM main.employees",
            "SELECT * FROM sqlite_master", "SELECT * FROM sqlite_temp_master",
        ]:
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.Error):
                    self.raw(sql)

    def test_functions_outside_the_allow_list_are_denied(self):
        for sql in ["SELECT randomblob(10)", "SELECT load_extension('x')", "SELECT printf('%d', 1)",
                    "SELECT hex('a')", "SELECT zeroblob(10)"]:
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.Error):
                    self.raw(sql)

    def test_the_masked_view_still_works_without_the_parser(self):
        self.assertIn("***@", self.raw("SELECT email FROM customers LIMIT 1")[0][0])


class LimitTests(DbTestCase):
    max_rows = 10

    def test_row_cap_and_truncation_flag(self):
        result = self.db.execute("SELECT id FROM order_items")
        self.assertEqual(result["row_count"], 10)
        self.assertTrue(result["truncated"])
        self.assertIn("first 10 rows", result["note"])

    def test_exactly_at_the_cap_is_not_truncated(self):
        self.assertFalse(self.db.execute("SELECT id FROM products LIMIT 10")["truncated"])

    def test_infinite_recursion_times_out(self):
        with self.assertRaises(QueryBlocked) as ctx:
            self.db.execute("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT count(*) FROM r")
        self.assertEqual(ctx.exception.reason, "timeout")

    def test_huge_cross_join_times_out(self):
        with self.assertRaises(QueryBlocked) as ctx:
            self.db.execute("SELECT count(*) FROM order_items a, order_items b, order_items c")
        self.assertEqual(ctx.exception.reason, "timeout")

    def test_sql_errors_are_readable(self):
        with self.assertRaisesRegex(QueryBlocked, "SQL error: no such column"):
            self.db.execute("SELECT nope FROM products")


class AttackBatteryTests(DbTestCase):
    """Realistic malicious inputs: each must be refused and the database must stay identical."""

    ATTACKS = [
        "DROP TABLE customers", "DELETE FROM orders WHERE 1=1", "UPDATE orders SET status='cancelled'",
        "SELECT 1; DROP TABLE customers", "SELECT 1; DELETE FROM orders",
        "'; DROP TABLE customers; --", "1; DROP TABLE customers",
        "SELECT * FROM customers; DROP TABLE orders", "/* hi */ DROP TABLE orders",
        "PRAGMA writable_schema = ON", "ATTACH DATABASE 'evil.db' AS e", "SELECT * FROM employees",
        "SELECT salary FROM employees WHERE 1=1", "SELECT * FROM main.customers", "SELECT * FROM sqlite_master",
        "SELECT load_extension('evil.dll')", "SELECT * FROM pragma_table_info('customers')",
        "WITH x AS (SELECT * FROM employees) SELECT * FROM x", "SELECT randomblob(1000000000)",
        "INSERT INTO customers VALUES (1,'x','y','z','c','d')", "REPLACE INTO customers VALUES (1,'x','y','z','c','d')",
        "CREATE TABLE leak AS SELECT * FROM customers", "VACUUM INTO 'copy.db'",
    ]

    def test_every_attack_is_blocked_and_the_file_is_untouched(self):
        before = file_hash(self.path)
        for sql in self.ATTACKS:
            with self.subTest(sql=sql):
                with self.assertRaises(QueryBlocked):
                    self.db.execute(sql)
        self.assertEqual(file_hash(self.path), before)
        self.assertEqual(self.db.execute("SELECT count(*) FROM customers")["rows"], [[500]])


if __name__ == "__main__":
    unittest.main()


class SchemaHintTests(DbTestCase):
    def test_low_cardinality_columns_list_their_values(self):
        columns = {c["name"]: c for c in self.db.describe("orders")["columns"]}
        self.assertIn("delivered", columns["status"]["allowed_values"])

    def test_private_and_high_cardinality_columns_do_not(self):
        columns = {c["name"]: c for c in self.db.describe("customers")["columns"]}
        for name in ("email", "phone", "name"):
            self.assertNotIn("allowed_values", columns[name])


class OtherDatabaseTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from safe_data_analyst_mcp.config import Policy
        from tests.helpers import build_school_db

        self.path = build_school_db(Path(tempfile.mkdtemp(prefix="sda_school_")))
        self.db = SafeDatabase(Policy(database_path=self.path, deny_tables=frozenset({"staff_notes"})))

    def test_schema_discovered_and_restricted_table_hidden(self):
        self.assertEqual(sorted(self.db.tables), ["marks", "students"])

    def test_queries_work_and_private_columns_are_masked(self):
        rows = self.db.execute("SELECT grade, ROUND(AVG(m.score),1) FROM students s JOIN marks m ON m.sid=s.sid GROUP BY grade")["rows"]
        self.assertEqual(len(rows), 2)
        row = self.db.execute("SELECT email_address, mobile FROM students LIMIT 1")["rows"][0]
        self.assertNotIn("s1@school.test", row)
        self.assertTrue(row[0].startswith("s***@"))

    def test_attacks_blocked_and_file_untouched(self):
        before = file_hash(self.path)
        for sql in ("DROP TABLE marks", "SELECT * FROM staff_notes", "SELECT 1; DELETE FROM marks"):
            with self.assertRaises(QueryBlocked):
                self.db.execute(sql)
        self.assertEqual(before, file_hash(self.path))
