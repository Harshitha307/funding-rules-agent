"""Step 5 tests: the Q6 exercise — 2 opportunities, 5 rules, validation
rows for only some, plus NULL confidence, a never-validated rule, a
rule checked twice, and a different tenant that must see nothing.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.store import connect, pending_rules, readiness, rules_with_validation


def seeded():
    conn = connect()
    conn.executemany(
        "INSERT INTO funding_opportunities VALUES (?,?,?,?,?)",
        [(42, "tenant-7", "Climate grant", "Sponsor A", "2027-01-15"),
         (43, "tenant-9", "Other tenant grant", "Sponsor B", "2027-02-01")])
    conn.executemany(
        "INSERT INTO extracted_rules VALUES (?,?,?,?,?)",
        [(1, 42, "Budget cap is 50000", 0.91, "approved"),
         (2, 42, "Deadline is Jan 15", 0.31, "pending_review"),
         (3, 42, "Matching funds required", None, "pending_review"),
         (4, 42, "Report due quarterly", 0.88, "approved"),
         (5, 43, "Tenant 9 secret rule", 0.20, "pending_review")])
    # Rule 1 checked twice (two rows), rule 4 once; 2, 3, 5 never.
    conn.executemany(
        "INSERT INTO rule_validations VALUES (?,?,?,?,?)",
        [(1, 1, "pass", "2026-12-08", "reviewer-a"),
         (2, 1, "pass", "2026-12-08", "reviewer-b"),
         (3, 4, "pass", "2026-12-08", "reviewer-a")])
    return conn


class TestStore(unittest.TestCase):
    def setUp(self):
        self.conn = seeded()

    def test_pending_null_confidence_first_then_lowest(self):
        rows = pending_rules(self.conn, "tenant-7", 42)
        self.assertEqual([r["id"] for r in rows], [3, 2])  # NULL, then 0.31

    def test_left_join_keeps_never_validated_rules(self):
        rows = rules_with_validation(self.conn, "tenant-7", 42)
        by_id = {}
        for r in rows:
            by_id.setdefault(r["id"], []).append(r)
        self.assertEqual(sorted(by_id), [1, 2, 3, 4])
        self.assertIsNone(by_id[2][0]["result"])   # never validated, still shown
        self.assertIsNone(by_id[3][0]["result"])
        self.assertEqual(len(by_id[1]), 2)          # checked twice, two rows

    def test_readiness_counts_distinct_rules_not_validation_rows(self):
        rows = readiness(self.conn, "tenant-7")
        self.assertEqual(rows, [{"id": 42, "title": "Climate grant",
                                 "total_rules": 4, "approved_rules": 2,
                                 "never_validated": 2}])

    def test_other_tenant_sees_nothing(self):
        self.assertEqual(pending_rules(self.conn, "tenant-9", 42), [])
        self.assertEqual(rules_with_validation(self.conn, "tenant-9", 42), [])
        self.assertEqual([r["id"] for r in readiness(self.conn, "tenant-9")], [43])

    def test_tenant_required_and_injection_text_is_just_a_value(self):
        with self.assertRaises(ValueError):
            pending_rules(self.conn, "", 42)
        self.assertEqual(
            pending_rules(self.conn, "tenant-7' OR '1'='1", 42), [])


if __name__ == "__main__":
    unittest.main()
