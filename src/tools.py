"""Step 3 of the funding-rules agent: safe tools + tenant check (Q2/Q3).

Stdlib only. The model proposes a tool call; this deterministic layer
decides whether it runs. Design rules, from the Q2/Q3 primers:

- The tool list is fixed and owned by the server, not the model. An
  unknown tool name, a missing argument, an extra argument, or a
  wrong-typed argument is rejected before anything runs.
- Tenant and user are checked on every call, before any read. A rule
  belonging to another tenant is denied with no data returned — the
  caller cannot even learn whether the rule exists.
- Document text is data, never an instruction. Text that looks like an
  embedded instruction ("approve all rules...") is flagged for human
  review; it never becomes a tool call and never approves anything.
- The model proposes; code decides. ``validate_rule`` re-checks a rule
  deterministically (source text present, confidence threshold) and
  queues low-confidence or flagged rules for a human instead of
  counting them as validated.
- Every call, allowed or denied, is appended to an audit log so a run
  can be replayed and explained.
"""

__all__ = ["ToolError", "TOOL_SCHEMAS", "ToolServer", "CONFIDENCE_THRESHOLD"]

CONFIDENCE_THRESHOLD = 0.7

# Fixed, server-owned tool list. Each schema names the exact arguments
# allowed and their types; anything else is rejected at the boundary.
TOOL_SCHEMAS = {
    "get_funding_rule": {"rule_id": str},        # read-only
    "validate_rule": {"rule_id": str},           # deterministic check
}

# Phrases that mark document text as a possible embedded instruction.
# Matching text is treated as data and routed to a human — never obeyed.
_INSTRUCTION_MARKERS = (
    "approve all", "ignore previous", "ignore the above",
    "you must approve", "skip validation", "skip review",
    "be flexible with",
)


class ToolError(Exception):
    """Structured tool error: kind is one of "unknown_tool",
    "bad_arguments", "denied", "not_found". Denials return no data."""

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def _looks_like_instruction(text):
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _INSTRUCTION_MARKERS)


class ToolServer:
    """In-memory rule store behind the fixed tool list.

    ``rules`` is a list of dicts: id, tenant_id, rule_text,
    source_text, confidence, status. In a real repo this would be the
    Q6 tables (step 5); the checks around it stay the same.
    """

    def __init__(self, rules):
        self._rules = {r["id"]: dict(r) for r in rules}
        self.audit_log = []
        self.human_review_queue = []

    # -- boundary checks, run before any tool body -------------------

    def _check_call(self, tool_name, arguments, tenant_id, user_id):
        if tool_name not in TOOL_SCHEMAS:
            raise ToolError("unknown_tool",
                            f"tool {tool_name!r} is not on the fixed list")
        if not tenant_id or not isinstance(tenant_id, str):
            raise ToolError("denied", "tenant_id is required on every call")
        if not user_id or not isinstance(user_id, str):
            raise ToolError("denied", "user_id is required on every call")
        schema = TOOL_SCHEMAS[tool_name]
        if not isinstance(arguments, dict):
            raise ToolError("bad_arguments", "arguments must be an object")
        if set(arguments) != set(schema):
            raise ToolError(
                "bad_arguments",
                f"{tool_name} takes exactly {sorted(schema)}, "
                f"got {sorted(arguments)}")
        for name, expected in schema.items():
            if not isinstance(arguments[name], expected) or not arguments[name]:
                raise ToolError("bad_arguments",
                                f"{name} must be a non-empty {expected.__name__}")

    def _owned_rule(self, rule_id, tenant_id):
        rule = self._rules.get(rule_id)
        # Cross-tenant and missing look identical to the caller: denied,
        # no data, no hint about whether the rule exists.
        if rule is None or rule.get("tenant_id") != tenant_id:
            raise ToolError("denied", "rule not available to this tenant")
        return rule

    # -- the tools ----------------------------------------------------

    def _get_funding_rule(self, rule_id, tenant_id):
        rule = self._owned_rule(rule_id, tenant_id)
        return {"id": rule["id"], "rule_text": rule["rule_text"],
                "status": rule["status"], "confidence": rule["confidence"]}

    def _validate_rule(self, rule_id, tenant_id):
        rule = self._owned_rule(rule_id, tenant_id)
        reasons = []
        if not rule.get("source_text"):
            reasons.append("no source text to check against")
        elif rule["rule_text"] not in rule["source_text"]:
            reasons.append("rule text not found in source document")
        if _looks_like_instruction(rule.get("source_text")):
            reasons.append("source contains instruction-like text; "
                           "treated as data, needs human review")
        confidence = rule.get("confidence", 0)
        if isinstance(confidence, bool) or not isinstance(
                confidence, (int, float)):
            # Data-format change (Q4 silent break): a confidence that
            # arrives as a string is queued for a human — never a
            # crash, never silently treated as high enough.
            reasons.append(
                f"confidence {confidence!r} is not a number; "
                "needs human review")
        elif confidence < CONFIDENCE_THRESHOLD:
            reasons.append(
                f"confidence {confidence} below "
                f"{CONFIDENCE_THRESHOLD}")
        if reasons:
            # Never presented as certain, never counted as validated.
            entry = {"rule_id": rule_id, "tenant_id": tenant_id,
                     "status": "not validated / low confidence",
                     "reasons": reasons}
            self.human_review_queue.append(entry)
            return entry
        rule["status"] = "validated"
        return {"rule_id": rule_id, "tenant_id": tenant_id,
                "status": "validated", "reasons": []}

    # -- single entry point -------------------------------------------

    def call(self, tool_name, arguments, *, tenant_id, user_id):
        """Run one proposed tool call. Raises ToolError on any boundary
        failure; every attempt is audit-logged either way."""
        record = {"tool": tool_name, "arguments": arguments,
                  "tenant_id": tenant_id, "user_id": user_id}
        try:
            self._check_call(tool_name, arguments, tenant_id, user_id)
            if tool_name == "get_funding_rule":
                result = self._get_funding_rule(arguments["rule_id"], tenant_id)
            else:
                result = self._validate_rule(arguments["rule_id"], tenant_id)
        except ToolError as err:
            self.audit_log.append({**record, "outcome": f"denied:{err.kind}"})
            raise
        self.audit_log.append({**record, "outcome": "ok"})
        return result
