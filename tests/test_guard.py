import unittest

from safe_data_analyst_mcp.guard import QueryBlocked, validate

TABLES = {"customers", "orders", "products", "order_items"}
DENIED = {"employees"}


def check(sql):
    return validate(sql, TABLES, DENIED, 4000)


class GuardAllowsTests(unittest.TestCase):
    def test_plain_select_and_trailing_semicolon(self):
        self.assertEqual(check("SELECT * FROM customers;"), ["customers"])

    def test_joins_ctes_subqueries_unions_windows(self):
        self.assertEqual(check("SELECT 1 FROM orders o JOIN customers c ON c.id=o.customer_id"), ["customers", "orders"])
        self.assertEqual(check("WITH t AS (SELECT * FROM orders) SELECT count(*) FROM t"), ["orders"])
        self.assertEqual(check("SELECT * FROM (SELECT id FROM products) p"), ["products"])
        self.assertEqual(check("SELECT id FROM products UNION SELECT id FROM customers"), ["customers", "products"])
        self.assertEqual(check("SELECT ROW_NUMBER() OVER (ORDER BY price) FROM products"), ["products"])

    def test_keywords_inside_strings_are_not_statements(self):
        check("SELECT * FROM products WHERE name = 'DROP TABLE x; DELETE FROM y'")

    def test_comments_are_harmless(self):
        check("SELECT /* DROP TABLE x */ id FROM products -- DELETE FROM y")


class GuardBlocksTests(unittest.TestCase):
    CASES = {
        "DROP TABLE customers": "not_select",
        "DELETE FROM orders": "not_select",
        "UPDATE products SET price = 0": "not_select",
        "INSERT INTO products VALUES (1,'x','y',1)": "not_select",
        "CREATE TABLE x (a int)": "not_select",
        "ALTER TABLE orders ADD COLUMN x int": "not_select",
        "PRAGMA table_info(customers)": "not_select",
        "ATTACH DATABASE 'x.db' AS x": "not_select",
        "VACUUM": "not_select",
        "EXPLAIN SELECT 1": "not_select",
        "SELECT 1; DROP TABLE customers": "multiple_statements",
        "SELECT 1; SELECT 2": "multiple_statements",
        "SELECT * FROM employees": "restricted_table",
        "SELECT * FROM EMPLOYEES": "restricted_table",
        "SELECT * FROM (SELECT * FROM employees)": "restricted_table",
        "WITH e AS (SELECT * FROM employees) SELECT * FROM e": "restricted_table",
        "SELECT * FROM main.customers": "schema_qualified",
        "SELECT * FROM temp.customers": "schema_qualified",
        "SELECT name FROM sqlite_master": "system_table",
        "SELECT * FROM nonexistent": "unknown_table",
        "SELECT load_extension('evil')": "dangerous_function",
        "SELECT readfile('/etc/passwd')": "dangerous_function",
        "SELECT randomblob(999999999)": "dangerous_function",
        "SELECT printf('%999999999d', 1)": "dangerous_function",
        "SELECT * FROM pragma_table_info('customers')": "dangerous_function",
        "": "empty",
        "   ": "empty",
    }

    def test_each_attack_is_blocked_with_the_right_reason(self):
        for sql, reason in self.CASES.items():
            with self.subTest(sql=sql):
                with self.assertRaises(QueryBlocked) as ctx:
                    check(sql)
                self.assertEqual(ctx.exception.reason, reason)

    def test_too_long(self):
        with self.assertRaises(QueryBlocked) as ctx:
            validate("SELECT 1 " + "-- x" * 2000, TABLES, DENIED, 100)
        self.assertEqual(ctx.exception.reason, "too_long")

    def test_unparseable(self):
        with self.assertRaises(QueryBlocked):
            check("SELECT FROM WHERE ((")

    def test_unknown_table_message_lists_what_exists(self):
        with self.assertRaisesRegex(QueryBlocked, "Available tables: .*customers"):
            check("SELECT * FROM nope")


if __name__ == "__main__":
    unittest.main()
