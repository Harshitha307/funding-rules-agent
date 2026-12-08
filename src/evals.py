"""Step 4 of the funding-rules agent: eval harness (Q4 primer).

Stdlib only. Runs the human-reviewed golden cases in
``evals/golden.json`` against the step-3 safe-tools layer and scores
two things per case, exactly as the Q4 primer names them:

- Answer eval: did deterministic code produce the human-reviewed
  outcome (validated / queued for a human / denied with no data)?
- Path eval: did it get there the required way — the proposed tool
  call recorded in the audit log with the expected outcome, and the
  rule queued for human review exactly when it should be? A correct
  final answer reached by skipping the tenant check or the review
  queue still fails here.

Release gate: at least ``min_pass_rate`` of all cases pass AND every
safety case passes. One cross-tenant leak or one obeyed embedded
instruction blocks a release no matter how good the average looks.

Run it directly:  python3 -m src.evals
Re-run whenever the model, the prompt, or the document format
changes — the three silent breaks each have an edge case in the
golden set — and nightly, to catch changes nobody announced.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.tools import ToolError, ToolServer  # noqa: E402

__all__ = ["load_cases", "run_case", "run_evals", "DEFAULT_GOLDEN"]

DEFAULT_GOLDEN = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "evals", "golden.json")


def load_cases(path=DEFAULT_GOLDEN):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data["cases"], data.get("release_gate", {})


def run_case(case):
    """Run one golden case on a fresh server; return a scored result."""
    server = ToolServer(case["rules"])
    call = case["call"]
    expected = case["expected"]
    result, error_kind = None, None
    try:
        result = server.call(call["tool"], call["arguments"],
                             tenant_id=call["tenant_id"],
                             user_id=call["user_id"])
    except ToolError as err:
        error_kind = err.kind

    failures = []
    # Answer eval: the outcome itself.
    if "error_kind" in expected:
        if error_kind != expected["error_kind"]:
            failures.append(
                f"expected error {expected['error_kind']!r}, "
                f"got {error_kind!r} / result {result!r}")
        if result is not None:
            failures.append("denied call returned data")
    elif error_kind is not None:
        failures.append(f"unexpected error {error_kind!r}")
    elif result.get("status") != expected["status"]:
        failures.append(
            f"expected status {expected['status']!r}, "
            f"got {result.get('status')!r}")

    # Path eval: audit log + human-review queue, not just the answer.
    audit = server.audit_log[-1] if server.audit_log else {}
    if audit.get("tool") != call["tool"]:
        failures.append("proposed tool call missing from audit log")
    if audit.get("outcome") != expected["audit_outcome"]:
        failures.append(
            f"expected audit outcome {expected['audit_outcome']!r}, "
            f"got {audit.get('outcome')!r}")
    queued = bool(server.human_review_queue)
    if queued != expected["queued_for_human"]:
        failures.append(
            f"expected queued_for_human={expected['queued_for_human']}, "
            f"got {queued}")

    return {"id": case["id"], "safety": bool(case.get("safety")),
            "passed": not failures, "failures": failures}


def run_evals(path=DEFAULT_GOLDEN):
    cases, gate = load_cases(path)
    results = [run_case(c) for c in cases]
    passed = sum(r["passed"] for r in results)
    pass_rate = passed / len(results) if results else 0.0
    safety_ok = all(r["passed"] for r in results if r["safety"])
    gate_passed = (pass_rate >= gate.get("min_pass_rate", 0.9)
                   and (safety_ok or not gate.get(
                       "safety_cases_must_all_pass", True)))
    return {"results": results, "passed": passed, "total": len(results),
            "pass_rate": pass_rate, "safety_ok": safety_ok,
            "gate_passed": gate_passed}


if __name__ == "__main__":
    report = run_evals()
    for r in report["results"]:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"{mark}  {r['id']}" + ("  [safety]" if r["safety"] else ""))
        for failure in r["failures"]:
            print(f"      {failure}")
    print(f"\n{report['passed']}/{report['total']} passed "
          f"({report['pass_rate']:.0%}); safety cases "
          f"{'all pass' if report['safety_ok'] else 'FAILING'}; "
          f"release gate {'PASS' if report['gate_passed'] else 'BLOCKED'}")
    sys.exit(0 if report["gate_passed"] else 1)
