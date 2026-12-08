"""Step 2 of the funding-rules agent: fetch_rule + validate_all (Q5 primer).

Stdlib only — no external dependencies, no network, no real users.
The client is injected (a fake client in the tests); in a real repo it
would be an HTTP client whose ``get`` raises ``TimeoutError`` on timeout
and returns a response with ``.status_code`` and ``.json()``.

Rules, from the Q5 primer:
- Timeout on every call.
- 404 -> "not found", stop, no retry.
- 400 / 422 -> "bad request", stop, no retry (retrying the same bad
  request fails the same way).
- 429 / 503 / timeout -> bounded exponential backoff and retry, only
  because this is a read. Never silently retry a write/validation.
- Every error is a structured ``RuleError`` naming what failed and what
  is still unchecked — never a bare exception, never swallowed.
- Tenant is checked before anything is read (same point as Q2/Q3/Q6).
- Response shape is validated before use: id, rule_text, status.
"""

import time

__all__ = ["RuleError", "fetch_rule", "validate_all", "index_rules"]


class RuleError(Exception):
    """Structured error: what failed, and what is still unchecked."""

    def __init__(self, kind, message):
        super().__init__(message)
        # "not_found" | "bad_request" | "busy" | "upstream"
        self.kind = kind


def _check_tenant(tenant_id):
    """Tenant check happens before any read. A missing/empty tenant id
    is a bad request, not something to fetch first and sort out later."""
    if not tenant_id or not isinstance(tenant_id, str):
        raise RuleError("bad_request", "tenant_id is required before any read")


def fetch_rule(client, tenant_id, rule_id, *, timeout=5.0, max_retries=3,
               sleep=time.sleep):
    """Fetch one rule. Returns the rule dict on 200.

    Raises RuleError with kind:
      "not_found"   404 — the rule does not exist; not retried.
      "bad_request" 400/422, missing tenant, or a malformed 200 body.
      "busy"        429/503/timeout after all retries are used up.
      "upstream"    any other unexpected status.
    """
    _check_tenant(tenant_id)
    if not rule_id:
        raise RuleError("bad_request", "rule_id is required")

    for attempt in range(max_retries + 1):
        try:
            resp = client.get(f"/rules/{rule_id}",
                              params={"tenant_id": tenant_id},
                              timeout=timeout)
        except TimeoutError:
            if attempt == max_retries:
                raise RuleError("busy",
                                f"rule {rule_id}: timed out, not validated")
            sleep(2 ** attempt)  # 1s, 2s, 4s — bounded exponential backoff
            continue

        if resp.status_code == 200:
            rule = resp.json()
            # Validate the shape before using it: an LLM-shaped or
            # half-empty payload is an error, not a rule.
            if (not isinstance(rule, dict)
                    or not rule.get("id")
                    or "rule_text" not in rule
                    or "status" not in rule):
                raise RuleError(
                    "bad_request",
                    f"rule {rule_id}: response missing id/rule_text/status")
            return rule
        if resp.status_code == 404:
            raise RuleError("not_found", f"rule {rule_id} does not exist")
        if resp.status_code in (400, 422):
            raise RuleError("bad_request",
                            f"rule {rule_id}: request was invalid; do not retry")
        if resp.status_code in (429, 503):
            if attempt == max_retries:
                raise RuleError("busy",
                                f"rule {rule_id}: service busy; not validated")
            sleep(2 ** attempt)
            continue
        raise RuleError("upstream",
                        f"rule {rule_id}: unexpected status {resp.status_code}")


def index_rules(rules):
    """Index rules by id (dict, O(1) lookup) and return
    (rules_by_id, duplicate_ids).

    A duplicate id overwrites the earlier entry — dict behaviour — so
    the last occurrence wins, and the duplicate is reported rather
    than silently counted twice.
    """
    rules_by_id = {}
    duplicate_ids = []
    for rule in rules:
        rule_id = rule["id"]
        if rule_id in rules_by_id and rule_id not in duplicate_ids:
            duplicate_ids.append(rule_id)
        rules_by_id[rule_id] = rule
    return rules_by_id, duplicate_ids


def pending_by_confidence(rules_by_id):
    """Pending rules sorted by confidence ascending, lowest first, so a
    reviewer looks at the least-confident rules first (Q6 ordering)."""
    pending = [r for r in rules_by_id.values()
               if r.get("status") == "pending_review"]
    return sorted(pending, key=lambda r: r.get("confidence", 1.0))


def validate_all(rules, client, tenant_id, *, timeout=5.0, max_retries=3,
                 sleep=time.sleep):
    """Fetch each pending rule once and summarise the outcome.

    Returns a dict: validated / not_found / still_unchecked (each a list
    of rule ids), plus duplicate_ids. No rule is validated twice — a
    ``validated_ids`` set guards that — and no error is swallowed: a
    rule that fails lands in still_unchecked with its reason.
    """
    _check_tenant(tenant_id)
    rules_by_id, duplicate_ids = index_rules(rules)
    validated_ids = set()
    summary = {"validated": [], "not_found": [], "still_unchecked": [],
               "duplicate_ids": duplicate_ids}

    for rule in pending_by_confidence(rules_by_id):
        rule_id = rule["id"]
        if rule_id in validated_ids:
            continue
        try:
            fetch_rule(client, tenant_id, rule_id,
                       timeout=timeout, max_retries=max_retries, sleep=sleep)
        except RuleError as err:
            if err.kind == "not_found":
                summary["not_found"].append(rule_id)
            else:
                summary["still_unchecked"].append(
                    {"rule_id": rule_id, "kind": err.kind,
                     "reason": str(err)})
            continue
        validated_ids.add(rule_id)
        summary["validated"].append(rule_id)

    return summary
