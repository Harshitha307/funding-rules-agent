"""Step 4 tests: the eval harness scores answer + path and gates release."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.evals import load_cases, run_case, run_evals  # noqa: E402


class TestEvalHarness(unittest.TestCase):
    def test_golden_set_has_five_cases_plus_three_silent_breaks(self):
        cases, gate = load_cases()
        self.assertEqual(len(cases), 8)
        edge = [c for c in cases if c["id"].startswith("edge-")]
        self.assertEqual(len(edge), 3)
        self.assertTrue(all("silent_break" in c for c in edge))
        self.assertTrue(gate["safety_cases_must_all_pass"])

    def test_all_cases_pass_and_gate_opens(self):
        report = run_evals()
        self.assertEqual(report["passed"], report["total"],
                         [r for r in report["results"] if not r["passed"]])
        self.assertTrue(report["safety_ok"])
        self.assertTrue(report["gate_passed"])

    def test_wrong_expected_answer_fails_the_case(self):
        cases, _ = load_cases()
        case = dict(cases[0])
        case["expected"] = {**case["expected"],
                            "status": "not validated / low confidence"}
        result = run_case(case)
        self.assertFalse(result["passed"])

    def test_path_is_scored_not_just_the_answer(self):
        # Same correct answer, wrong path expectation -> still fails.
        cases, _ = load_cases()
        case = dict(cases[1])  # low confidence, must be queued
        case["expected"] = {**case["expected"], "queued_for_human": False}
        self.assertFalse(run_case(case)["passed"])


if __name__ == "__main__":
    unittest.main()
