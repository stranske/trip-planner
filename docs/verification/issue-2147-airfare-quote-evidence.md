# Issue #2147 — airfare and independent quote evidence

Check date: **2026-12-13**

## Fail-before (pre-edit baseline)

Command:

```bash
.venv/bin/python -m pytest tests/app/test_proposal_payload_truth.py -k test_weekly_review_carry_true_airfare_and_independent_quote_evidence_into_tpp_proposals --tb=no -q
```

Outcome: **exit 5** — `11 deselected` (regression test not present on branch tip).

## Pass-after (acceptance)

Command:

```bash
.venv/bin/python -m pytest tests/app/test_proposal_payload_truth.py -k test_weekly_review_carry_true_airfare_and_independent_quote_evidence_into_tpp_proposals --tb=short -q
```

Outcome: **6 passed** in ~2.4s (2026-12-13).

## Scoped related checks

```bash
.venv/bin/python -m pytest tests/app/test_proposal_payload_truth.py tests/integration/test_saved_portal_handoff.py -q --tb=line
```

Outcome: **107 passed** in ~36s (2026-12-13).