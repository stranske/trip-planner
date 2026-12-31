# Product contract — stranske/trip-planner
_First draft generated 2026-09-20 from the audit scorecard; the repo owns this file from now on. A PR that adds a user-facing route, command or page adds a line here. The audit's Phase 1.5 scores every line below and prints any surface not listed as UNSCORED._

## Purpose
Enable a business traveller to plan a trip and hand it to Travel-Plan-Permission for policy approval and travel documents.

## Primary journey
Sign up → create business trip → compare options → message planner → check policy → submit proposal → print/export approval packet.

## Core functions

The **status** column tracks the latest **offline** `product-probe.json` from
`python scripts/check_full_product_verification.py --live-tpp off --contract-report product-probe.json`
with no `--browser-canary-result` argument (commit on `main` when the doc was last refreshed).
CI fails when that column drifts via [`tests/docs/test_product_contract_probe_drift.py`](../tests/docs/test_product_contract_probe_drift.py).
The offline probe uses real application routes with local TPP fixture envelopes.

**Two evidence levels for TP7:** (1) offline backend readiness from [`_probe_packet`](../scripts/check_full_product_verification.py)
— persisted proposal/evaluation inputs only, which keeps the table at **PARTIAL**; (2) the simulated-TPP
browser canary (`scripts/run_two_trip_ui_canary.sh` → `frontend/e2e/approval-packet-journey.spec.ts`) that
records `approval-packet-browser-result.json`, verifies printable PDF text, and may promote TP7 to **WORKS**
in CI `product-probe` when passed to `--browser-canary-result` for the same `git_commit` / workflow run.
Print-invocation alone never promotes TP7.

| id | a user can … and sees … | entry point | probe (how to exercise it; vary these determinants) | status (product-probe.json, latest main run) |
|---|---|---|---|---|
| TP1 | a traveller can sign up or sign in and sees a session that survives navigation | `POST /api/auth/signup`, `POST /api/auth/login`, `GET /api/auth/session` | vary fresh signup and existing-account login; navigate/create request then read session | WORKS |
| TP2 | a traveller can create a business trip and sees persisted destination, dates, party and purpose | `/trips/new` → `POST /api/trips` | POST trips with different destination, dates, party and purpose; read each trip | WORKS |
| TP3 | a traveller can compare scenarios and sees ranked cost, travel time, transfers and feasibility for the trip | Compare tab → `GET /api/workspace/{id}`. Destination probe → `GET /api/workspace/{id}/scenarios/compare`. | Vary destination (Chicago vs. Reykjavik, Iceland, from Seattle) and entered transport component totals (USD 250 vs. 700 via `PUT /api/workspace/{id}/prices` with geography and party held fixed). Party 1 vs. 8 is an unscored control. | WORKS |
| TP4 | a traveller can message the planner and sees a reply responsive to the request | Plan tab → `POST /api/planner/{id}/turns` | vary cancellation and gibberish; assert cancellation acknowledgement versus fallback reply | PARTIAL |
| TP5 | a traveller can check policy and sees a policy snapshot and posture for the trip | Backend fixture probe → `PUT /api/workspace/{id}/policy` | vary policy payload cabin and lodging limits; inspect resulting policy state | WORKS |
| TP6 | a traveller can submit for approval and sees a TPP proposal execution | Backend fixture probe → `PUT /api/workspace/{id}/proposal` | vary proposal home_airport and policy context; inspect execution/error | WORKS |
| TP7 | a traveller can print or export an approval packet and sees a printable approver document | Policy tab Print / Export (`ApprovalPacket`) | offline: submit then evaluation-ready workspace; browser canary (simulated TPP transport): signup → policy submit → open packet → print/export with verified PDF text | PARTIAL |
| TP8 | a traveller can choose which saved route idea is active and sees the workspace and proposal follow that idea | Plan tab saved ideas → `PUT /api/workspace/{id}/active-saved-scenario` | create trip with two saved ideas; switch active idea; submit proposal and read `source_version.saved_scenario_id` | WORKS |

Baseline (hand-measured 2026-09-20, superseded by `product-probe.json`): TP1 WORKS, TP2 WORKS, TP3 FABRICATED, TP4 PARTIAL, TP5 BROKEN, TP6 BROKEN, TP7 BROKEN.

## Known gaps (aligned with latest `product-probe.json`)
- TP3: the verdict measures sensitivity to destination and entered component totals. Party size is recorded for reference because entered prices already cover the trip component. Duration sensitivity remains unmeasured.
- TP4: planner replies remain **PARTIAL** on deterministic fallback without a configured LLM provider (distinct replies, not byte-identical — see issue #1742).
- TP5–TP6: [contract probes](../scripts/check_full_product_verification.py#L1358-L1453) report **WORKS** for fixture-backed backend `PUT /policy` and `PUT /proposal` paths, including populated `home_airport` values. The frontend policy call exists in [`syncWorkspacePolicy`](../frontend/src/api/workspace.ts#L1048-L1059). The frontend `POST /policy/sync` and `POST /proposal/submit` journeys and live TPP/hosted behaviour remain unverified by these probes.
- TP7: offline backend packet readiness passes; the status column stays **PARTIAL** until the contract doc is refreshed from an offline report. CI may report **WORKS** when the approval-packet browser canary supplies a same-run, PDF-verified result (see `_probe_packet` and `approval-packet-browser-result.json`).
