import json
import sqlite3
import unittest
from pathlib import Path

from services.query_executor import connection, execute_query


class ExecutorTests(unittest.TestCase):
    def test_reference_answers(self):
        path = Path(__file__).resolve().parents[1] / "docs" / "ground_truth.json"
        cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
        self.assertEqual(len(cases), 12)
        with connection() as session:
            for case in cases:
                with self.subTest(query=case["id"]):
                    self.assertEqual(session.execute_query(case["sql"]),
                                     {"columns": case["columns"], "rows": case["rows"]})
        with self.assertRaises(sqlite3.ProgrammingError):
            session.execute_query("SELECT 1")

    def test_bound_values(self):
        sql = "SELECT machine_id FROM machines WHERE machine_code = ?"
        self.assertEqual(execute_query(sql, ("M001",))["rows"], [[1]])
        self.assertEqual(execute_query(sql, ("M001' OR 1=1 --",))["rows"], [])

    def test_read_only(self):
        with connection() as session:
            for sql in ("DELETE FROM machines WHERE 0", "CREATE TEMP TABLE t(x)",
                        "PRAGMA query_only=OFF", "ATTACH ':memory:' AS extra",
                        "SELECT 1; SELECT 2"):
                with self.subTest(sql=sql), self.assertRaises(sqlite3.DatabaseError):
                    session.execute_query(sql)
            self.assertEqual(session.execute_query("SELECT 1")["rows"], [[1]])
