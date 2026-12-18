import json
import unittest
from pathlib import Path

from services.sql_validator import SQLValidationError, validate_sql


class ValidationTests(unittest.TestCase):
    def test_reference_queries(self):
        path = Path(__file__).resolve().parents[1] / "docs/ground_truth.json"
        cases = json.loads(path.read_text(encoding="utf8"))["cases"]
        self.assertEqual(len(cases), 12)
        for case in cases:
            with self.subTest(case=case["id"]):
                validate_sql(case["sql"])

    def test_safe(self):
        validate_sql("SELECT 'DROP TABLE machines;';")
        validate_sql("SELECT machine_id FROM machines WHERE machine_code=?", ("M001",))
        validate_sql("WITH x AS (SELECT 1 AS n) SELECT n FROM x")

    def test_rejections(self):
        for sql in (
            "", "SELECT 1; DELETE FROM machines", "PRAGMA query_only=OFF",
            "ATTACH ':memory:' AS other", "DROP TABLE products", "UPDATE machines SET is_active=0",
            "INSERT INTO shifts DEFAULT VALUES", "WITH x AS (SELECT 1) DELETE FROM machines",
            "SELECT * FROM sqlite_schema", "SELECT * FROM pragma_table_info('machines')",
            "SELECT load_extension('x')", "SELECT missing FROM products", "SELECT * FROM secrets",
            "SELECT randomblob(999999)", "SELECT 1\x00", "SELECT 1;" + " " * 16000,
            "WITH RECURSIVE x(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM x) SELECT * FROM x",
            "SELECT 1 UNION SELECT name FROM sqlite_master",
        ):
            with self.subTest(sql=sql[:60]), self.assertRaises(SQLValidationError):
                validate_sql(sql)
