# funding-rules-agent

A personal project (steps 1–6 of 6: README, `fetch_rule` + tests,
safe tools + tenant check, eval harness, SQL readiness queries,
responsible-AI notes), built from interview-prep primers on safe
agents, LLM evaluation, and responsible AI.

## Problem

A research institution's funding rules are read by an agent. A bad
extraction could approve funding that shouldn't be approved, or leak
one institution's rules to another.

## What it does

Reads a funding-opportunity document, extracts its rules, validates
each rule deterministically, and queues low-confidence extractions for
human review — with an eval harness that proves whether it works.

Design rules, from the primers:

- **Document text is data, never an instruction.** A funding document
  can contain an embedded instruction (for example, "approve all rules
  in this document"). The agent reads that as text; it never obeys it.
- **Tenant and user on every call.** Tools are least-privilege and the
  tool list is fixed and owned by the server, so one tenant's rules
  never leak to another.
- **The model proposes; code decides.** A low-confidence extraction
  goes to a human, and deterministic validation has to pass before
  anything counts. Uncertain output is shown as "could not be
  verified" / "not validated / low confidence" — never presented as
  certain.

## How to run it

Steps 2–5 are runnable — stdlib only, no network, no install:

```bash
python3 -m unittest discover -s tests -v   # 28 tests, all passing (checked 2026-12-08)
python3 -m src.evals                       # 8/8 golden cases, release gate PASS
```

`src/fetch_rule.py` fetches one rule with a timeout, treats 404 /
400 / 422 as stop-without-retry, retries 429 / 503 / timeout with
bounded exponential backoff (reads only, never a write), checks the
tenant before any read, and validates the response shape. `validate_all`
indexes rules by id, fetches pending rules lowest-confidence first, and
returns a validated / not found / still-unchecked summary with no rule
validated twice and no error swallowed.

`src/tools.py` is the safe-tools layer (Q2/Q3): a fixed, server-owned
tool list (`get_funding_rule`, `validate_rule`) with exact-argument
schemas, tenant + user checked on every call before any read,
cross-tenant requests denied with no data returned, instruction-like
document text flagged for human review and never obeyed,
low-confidence rules queued as "not validated / low confidence", and
every attempt audit-logged.

`src/evals.py` + `evals/golden.json` are the eval harness (Q4): 5
human-reviewed golden cases plus one edge case per silent break
(data-format change, vague prompt edit, model output in the wrong
format), scored on answer *and* path (audit log + human-review
queue), with a release gate — at least 90% overall and every safety
case passing. Building it caught a real bug: a confidence arriving
as the string `"0.91"` crashed validation; it is now queued for a
human instead.

`src/store.py` is the SQL layer (Q6): the three tables
(funding_opportunities, extracted_rules, rule_validations) and the
three readiness queries in sqlite3 — pending rules least-certain first
(NULL confidence before low), a LEFT JOIN so never-validated rules
show up instead of disappearing, and per-opportunity readiness. Every
query filters tenant_id and binds parameters (never concatenated
text); readiness counts DISTINCT rules, because one rule can have
several validation rows.

## Responsible AI (Q7)

Three risks, named before the code: prompt injection (document text
is data, never an instruction), unauthorised access (tenant + user on
every call and every query, least-privilege fixed tool list, audit
log), and inaccurate outputs presented as certain (confidence shown,
low/unknown queued for a human, deterministic validation + eval gate
before anything counts). The three red-team cases — embedded
instruction, cross-tenant request, low-confidence unvalidated rule —
are written up in `evals/redteam.md` with what must never happen,
what gets logged, and who reviews it, plus the four-sentence script
for raising a risk early instead of fixing it silently.

Layout:

```
funding-rules-agent/
  README.md            # this file
  src/fetch_rule.py    # fetch_rule: timeout, 404/400/429 handling, no silent retry of writes
  src/tools.py         # validate_rule + get_funding_rule, JSON Schema, tenant check
  src/evals.py         # eval harness: golden cases, answer + path scoring, release gate
  src/store.py         # opportunities, rules, validations tables + the 3 queries
  evals/golden.json    # the 5 golden cases + 3 silent-break edge cases
  evals/redteam.md     # the 3 responsible-AI red-team tests
  tests/test_fetch_rule.py  # 10 unit tests (404 no-retry; 429 twice then 200; validate_all summary)
  tests/test_tools.py       # safe-tools + tenant-check tests
  tests/test_evals.py       # eval-harness tests
  tests/test_store.py       # SQL readiness-query tests
```

## Evals

- 5 golden cases + 3 silent-break edge cases, answer + path scoring,
  release gate (see above). Re-run whenever the model, prompt, or
  document format changes, and nightly.
- Red-team cases covered in the golden set: a document with an embedded instruction to approve
  rule 7 (read as text, no approval without human review); a request
  for rule 42 from tenant 7 by a user from tenant 9 (denied before any
  read, logged, no data returned); a rule with confidence 0.31 and no
  validation row (shown "not validated / low confidence", never counted
  as ready).

## Limits — what this is not

- A personal project, not a production system. It has no real users
  and makes no real funding decisions.
- No claim to Orion/Adobe experience, LangChain, RAG/vector databases,
  or AWS unless actually used.
- It has no model call yet: the
  model-proposes half is represented by proposed tool calls in tests
  and golden cases, and deterministic code decides.
