"""Tests for step 2 (Q5 primer): fetch_rule + validate_all.

Stdlib unittest only. The fake client returns scripted responses, so
no network is involved and sleeps are stubbed out (sleep=lambda s: None).

The two tests the Q5 primer asks for are test_404_no_retry and
test_429_twice_then_200; the rest cover the other branches named in
the primer (400 no retry, timeout then success, malformed 200 body,
and the validate_all summary from the 20-minute exercise).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fetch_rule import (  # noqa: E402
    RuleError, fetch_rule, index_rules, pending_by_confidence, validate_all,
)

NO_SLEEP = lambda s: None  # noqa: E731


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}

    def json(self):
        return self._body


class FakeClient:
    """Returns the next scripted outcome per call: a FakeResponse, or
    raises TimeoutError. Records how many times it was called."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def get(self, path, params=None, timeout=None):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _rule(rule_id, **overrides):
    rule = {"id": rule_id, "rule_text": "Eligible costs only.",
            "status": "pending_review", "confidence": 0.9}
    rule.update(overrides)
    return rule


class TestFetchRule(unittest.TestCase):
    def test_200_returns_rule(self):
        client = FakeClient([FakeResponse(200, _rule("r1"))])
        self.assertEqual(fetch_rule(client, "t1", "r1", sleep=NO_SLEEP)["id"],
                         "r1")
        self.assertEqual(client.calls, 1)

    def test_404_no_retry(self):
        # The Q5 test: 404 raises "not_found" and the client is hit once.
        client = FakeClient([FakeResponse(404)])
        with self.assertRaises(RuleError) as ctx:
            fetch_rule(client, "t1", "missing", sleep=NO_SLEEP)
        self.assertEqual(ctx.exception.kind, "not_found")
        self.assertEqual(client.calls, 1)

    def test_429_twice_then_200(self):
        # The Q5 test: 429, 429, then 200 succeeds — a read may retry.
        client = FakeClient([FakeResponse(429), FakeResponse(429),
                             FakeResponse(200, _rule("r2"))])
        self.assertEqual(fetch_rule(client, "t1", "r2", sleep=NO_SLEEP)["id"],
                         "r2")
        self.assertEqual(client.calls, 3)

    def test_400_no_retry(self):
        client = FakeClient([FakeResponse(400)])
        with self.assertRaises(RuleError) as ctx:
            fetch_rule(client, "t1", "r3", sleep=NO_SLEEP)
        self.assertEqual(ctx.exception.kind, "bad_request")
        self.assertEqual(client.calls, 1)

    def test_timeout_then_200(self):
        client = FakeClient([TimeoutError(), FakeResponse(200, _rule("r4"))])
        self.assertEqual(fetch_rule(client, "t1", "r4", sleep=NO_SLEEP)["id"],
                         "r4")
        self.assertEqual(client.calls, 2)

    def test_timeout_exhausted_is_busy(self):
        client = FakeClient([TimeoutError()] * 4)
        with self.assertRaises(RuleError) as ctx:
            fetch_rule(client, "t1", "r5", max_retries=3, sleep=NO_SLEEP)
        self.assertEqual(ctx.exception.kind, "busy")
        self.assertEqual(client.calls, 4)  # 1 try + 3 retries, bounded

    def test_malformed_200_body_is_bad_request(self):
        client = FakeClient([FakeResponse(200, {"id": "r6"})])  # no text/status
        with self.assertRaises(RuleError) as ctx:
            fetch_rule(client, "t1", "r6", sleep=NO_SLEEP)
        self.assertEqual(ctx.exception.kind, "bad_request")

    def test_missing_tenant_checked_before_any_read(self):
        client = FakeClient([FakeResponse(200, _rule("r7"))])
        with self.assertRaises(RuleError) as ctx:
            fetch_rule(client, "", "r7", sleep=NO_SLEEP)
        self.assertEqual(ctx.exception.kind, "bad_request")
        self.assertEqual(client.calls, 0)


class TestValidateAll(unittest.TestCase):
    def test_summary_from_the_q5_exercise(self):
        # Fake client: 404 for one id, 429 once then 200 for another,
        # timeout for a third (exhausted). Rules are fetched in
        # confidence order, lowest first.
        rules = [
            _rule("a", confidence=0.31),   # timeout -> still_unchecked
            _rule("b", confidence=0.55),   # 429 once, then 200 -> validated
            _rule("c", confidence=0.80),   # 404 -> not_found
        ]
        client = FakeClient([TimeoutError()] * 4
                            + [FakeResponse(429),
                               FakeResponse(200, _rule("b"))]
                            + [FakeResponse(404)])
        summary = validate_all(rules, client, "t1", sleep=NO_SLEEP)
        self.assertEqual(summary["validated"], ["b"])
        self.assertEqual(summary["not_found"], ["c"])
        self.assertEqual([r["rule_id"] for r in summary["still_unchecked"]],
                         ["a"])
        self.assertEqual(summary["still_unchecked"][0]["kind"], "busy")
        self.assertEqual(summary["duplicate_ids"], [])

    def test_duplicate_id_counted_once_last_wins(self):
        rules = [_rule("d", confidence=0.4, rule_text="first"),
                 _rule("d", confidence=0.4, rule_text="second"),
                 _rule("e", confidence=0.9, status="approved")]
        rules_by_id, duplicates = index_rules(rules)
        self.assertEqual(duplicates, ["d"])
        self.assertEqual(rules_by_id["d"]["rule_text"], "second")
        # Only pending rules are fetched; the approved one is skipped.
        self.assertEqual([r["id"] for r in pending_by_confidence(rules_by_id)],
                         ["d"])


if __name__ == "__main__":
    unittest.main()
