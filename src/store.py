"""Step 5 of the funding-rules agent: SQL readiness queries (Q6 primer).

Stdlib sqlite3 only, in-memory by default. Three tables, exactly the Q6
schema, and the three Q6 queries — with two hardening changes worth
naming in an interview:

- Tenant filter on EVERY query, not just readiness. Q6's first two
  queries filtered by opportunity alone; here each one joins back to
  funding_opportunities and filters tenant_id, so a caller from another
  tenant gets an empty result, never another institution's rules.
- COUNT(DISTINCT ...) in readiness. rule_validations holds one row per
  deterministic check, so a rule checked twice would otherwise be
  counted twice in total/approved/never-validated.

All values are bound parameters — never string-concatenated — so LLM or
user text cannot become SQL (the Q2/Q3 "text is data" rule, in SQL).
NULL confidence is not zero and not a failure: pending rules with NULL
confidence sort first, because "unknown" is what a reviewer should see
before "low".
"""

import sqlite3

__all__ = ["connect", "pending_rules", "rules_with_validation", "readiness"]

SCHEMA = """
CREATE TABLE funding_opportunities (
    id INTEGER PRIMARY KEY, tenant_id TEXT NOT NULL,
    title TEXT, sponsor TEXT, deadline TEXT);
CREATE TABLE extracted_rules (
    id INTEGER PRIMARY KEY, opportunity_id INTEGER NOT NULL,
    rule_text TEXT, confidence REAL, status TEXT);
CREATE TABLE rule_validations (
    id INTEGER PRIMARY KEY, rule_id INTEGER NOT NULL,
    result TEXT, checked_at TEXT, reviewed_by TEXT);
"""


def connect():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _require_tenant(tenant_id):
    if not tenant_id or not isinstance(tenant_id, str):
        raise ValueError("tenant_id is required on every query")


def pending_rules(conn, tenant_id, opportunity_id):
    """Q6 query 1: rules waiting for a human, least certain first.

    NULL confidence sorts before any number (unknown before low).
    """
    _require_tenant(tenant_id)
    rows = conn.execute(
        """SELECT r.id, r.rule_text, r.confidence
           FROM extracted_rules r
           JOIN funding_opportunities o ON o.id = r.opportunity_id
           WHERE o.tenant_id = ? AND r.opportunity_id = ?
             AND r.status = 'pending_review'
           ORDER BY r.confidence IS NOT NULL, r.confidence ASC, r.id""",
        (tenant_id, opportunity_id)).fetchall()
    return [dict(r) for r in rows]


def rules_with_validation(conn, tenant_id, opportunity_id):
    """Q6 query 2: every rule with its validation(s), LEFT JOIN so a
    rule never validated still shows up (result/checked_at NULL)
    instead of silently disappearing as an INNER JOIN would hide it.
    """
    _require_tenant(tenant_id)
    rows = conn.execute(
        """SELECT r.id, r.rule_text, r.status, v.result, v.checked_at
           FROM extracted_rules r
           JOIN funding_opportunities o ON o.id = r.opportunity_id
           LEFT JOIN rule_validations v ON v.rule_id = r.id
           WHERE o.tenant_id = ? AND r.opportunity_id = ?
           ORDER BY r.id, v.id""",
        (tenant_id, opportunity_id)).fetchall()
    return [dict(r) for r in rows]


def readiness(conn, tenant_id):
    """Q6 query 3: per-opportunity readiness for one tenant, worst
    first — only opportunities that still have never-validated rules.
    WHERE filters before grouping; HAVING filters after.
    """
    _require_tenant(tenant_id)
    rows = conn.execute(
        """SELECT o.id, o.title,
                  COUNT(DISTINCT r.id) AS total_rules,
                  COUNT(DISTINCT CASE WHEN r.status = 'approved'
                                      THEN r.id END) AS approved_rules,
                  COUNT(DISTINCT CASE WHEN v.id IS NULL
                                      THEN r.id END) AS never_validated
           FROM funding_opportunities o
           JOIN extracted_rules r ON r.opportunity_id = o.id
           LEFT JOIN rule_validations v ON v.rule_id = r.id
           WHERE o.tenant_id = ?
           GROUP BY o.id, o.title
           HAVING never_validated > 0
           ORDER BY never_validated DESC, o.id""",
        (tenant_id,)).fetchall()
    return [dict(r) for r in rows]
