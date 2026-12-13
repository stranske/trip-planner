#!/usr/bin/env python3
"""Build a section-15 execution receipt from same-run Cross-Repo Smoke evidence.

The receipt follows `docs/design-coverage-map.md` section 15. It records the observed
result only; any missing, incomplete or mismatched evidence leaves it ineligible for PASS.
Standard library only, so it still runs after a failed dependency install.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Literal

CONFIGURED_FULL_PRODUCT_COMMAND = (
    "python scripts/check_full_product_verification.py --live-tpp=required"
)
PINNED_TWO_APP_COMMAND = (
    "../Travel-Plan-Permission/.venv/bin/python -m pytest "
    "tests/integration/test_tpp_portal_contract.py "
    "tests/integration/test_authenticated_two_app_handoff.py -q"
)
COMPLIANT_HANDOFF_TEST = "test_weekly_review_prove_a_producer_issued_compliant_verdict_and_manager_decision_on_the_same_trip"
COMPLIANT_HANDOFF_PROPERTY = "compliant_handoff"
EXPECTED_COMMANDS = {
    "configured_full_product": CONFIGURED_FULL_PRODUCT_COMMAND,
    "pinned_two_app": PINNED_TWO_APP_COMMAND,
}
# Mirror verifier.FULL_PRODUCT_REQUIRED_CHECKS; stay import-free for stdlib-only runs.
FULL_PRODUCT_REQUIRED_CHECK_NAMES = (
    "frontend-runtime-smoke",
    "local-leisure-journey",
    "local-business-journey",
    "live-tpp",
)
_SHA = re.compile(r"[0-9a-f]{40}")
# Production portal snapshots prefix the digest. Older receipts used bare hex.
_SNAPSHOT_HASH = re.compile(r"(?:sha256:)?[0-9a-f]{64}")
_RUN_URL = re.compile(r"https://github\.com/[^/\s?#]+/[^/\s?#]+/actions/runs/[1-9][0-9]*")
_ARTIFACT_URL = re.compile(_RUN_URL.pattern + r"/artifacts/[1-9][0-9]*")
_TPP_PINNED_REF = re.compile(r"^\s*TPP_PINNED_REF:\s*([0-9a-f]{40})\s*$", re.MULTILINE)
SMOKE_OBSERVED_LAYERS = ("pinned_two_app", "configured_full_product")
SelectionStatus = Literal["current", "historical", "unavailable"]


def environment(layer: str, *, runner: str, python_version: str) -> str:
    """Describe the bounded environment; local loopback never implies hosted transport."""
    base = f"GitHub Actions {runner} runner, CPython {python_version}"
    if layer == "pinned_two_app":
        return (
            f"{base}; one interpreter (TPP .venv) importing both apps; pinned "
            "Travel-Plan-Permission producer served by in-process uvicorn on 127.0.0.1 "
            "loopback HTTP; trip-planner consumer in-process; TPP bootstrap-token auth with "
            "test-minted tokens and test signing secrets; temporary SQLite stores; no "
            "external providers; not hosted and not in an approved deployment perimeter"
        )
    return (
        f"{base}; trip-planner in-process TestClient with temporary file SQLite; pinned "
        "Travel-Plan-Permission auto-started as a local subprocess on 127.0.0.1 loopback "
        "HTTP with a static CI access token (TPP_OIDC_PROVIDER=google, no real OIDC); "
        "planner forced to deterministic fallback (no managed LLM call); Maps provider "
        "unconfigured (fallback map); local fixture envelopes enabled; not hosted and not "
        "in an approved deployment perimeter"
    )


def _load_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _full_product_observation(
    result_path: Path | None,
) -> tuple[dict[str, Any], str | None, list[dict[str, Any]], list[str]]:
    result = _load_json(result_path)
    if result is None:
        observed: dict[str, Any] = {
            "status": "MISSING",
            "summary": "No strict full-product result was written.",
        }
        return observed, None, [], ["strict full-product result missing or unreadable"]
    reasons = []
    required = result.get("required_checks")
    if not isinstance(required, list) or not required:
        reasons.append("strict result lists no required checks")
        required = []
    names: list[str] = []
    for check in required:
        if not isinstance(check, dict):
            continue
        name = check.get("name")
        if isinstance(name, str):
            names.append(name)
    if len(names) != len(required):
        reasons.append("required_checks entries must be objects with a name")
    required_set = set(FULL_PRODUCT_REQUIRED_CHECK_NAMES)
    seen: set[str] = set()
    for name in names:
        if name in seen:
            reasons.append(f"duplicate required check name: {name}")
        seen.add(name)
        if name not in required_set:
            reasons.append(f"unknown required check name: {name}")
    for name in FULL_PRODUCT_REQUIRED_CHECK_NAMES:
        if name not in seen:
            reasons.append(f"required check missing: {name}")
    statuses = [check.get("status") for check in required if isinstance(check, dict)]
    skipped = sum(status in ("SKIPPED", "BLOCKED") for status in statuses)
    if result.get("exit_code") != 0:
        reasons.append(f"strict gate exit code {result.get('exit_code')!r}")
    if result.get("status") != "PASS":
        reasons.append(f"strict result status {result.get('status')!r}")
    if len(statuses) != len(required) or any(status != "PASS" for status in statuses):
        reasons.append("not every required check passed")
    summary = "Required checks: " + ", ".join(
        f"{check.get('name')}={check.get('status')}"
        for check in required
        if isinstance(check, dict)
    )
    observed = {
        "status": result.get("status") if isinstance(result.get("status"), str) else "UNKNOWN",
        "summary": summary,
        "skipped": skipped,
        "required_checks": required,
        "exit_code": result.get("exit_code"),
    }
    if isinstance(result.get("failure"), str):
        observed["failure"] = result["failure"]
    optional = result.get("optional_observations")
    command = result.get("command") if isinstance(result.get("command"), str) else None
    return observed, command, optional if isinstance(optional, list) else [], reasons


def _compliant_handoff_evidence(suites: list[ET.Element]) -> dict[str, str] | None:
    cases = [
        case
        for suite in suites
        for case in suite.findall("testcase")
        if case.get("classname") == "tests.integration.test_authenticated_two_app_handoff"
        and case.get("name") == COMPLIANT_HANDOFF_TEST
    ]
    if len(cases) != 1 or any(
        cases[0].find(tag) is not None for tag in ("failure", "error", "skipped")
    ):
        return None
    properties = cases[0].findall(f"properties/property[@name='{COMPLIANT_HANDOFF_PROPERTY}']")
    if len(properties) != 1:
        return None
    try:
        evidence = json.loads(properties[0].get("value", ""))
    except ValueError:
        return None
    fields = (
        "consumer_sha",
        "producer_sha",
        "trip_id",
        "proposal_state_id",
        "proposal_id",
        "proposal_version",
        "source_snapshot_hash",
        "readback_proposal_state_id",
        "readback_proposal_id",
        "readback_proposal_version",
        "readback_source_snapshot_hash",
        "producer_draft_id",
        "producer_review_id",
        "producer_execution_id",
        "producer_verdict",
        "manager_decision",
        "manager_decision_at",
    )
    if not isinstance(evidence, dict) or any(
        not isinstance(evidence.get(field), str) or not evidence[field].strip() for field in fields
    ):
        return None
    if (
        evidence["producer_verdict"] != "compliant"
        or evidence["manager_decision"] != "approved"
        or evidence["proposal_id"] != f"proposal:{evidence['trip_id']}"
        or evidence["readback_proposal_state_id"] != evidence["proposal_state_id"]
        or evidence["readback_proposal_id"] != evidence["proposal_id"]
        or evidence["readback_proposal_version"] != evidence["proposal_version"]
        or not _SNAPSHOT_HASH.fullmatch(evidence["source_snapshot_hash"])
        or evidence["readback_source_snapshot_hash"] != evidence["source_snapshot_hash"]
    ):
        return None
    return {field: evidence[field] for field in fields}


def _pinned_two_app_observation(
    junit_path: Path | None, exit_code: int | None, *, consumer_sha: str, producer_sha: str
) -> tuple[dict[str, Any], list[str]]:
    if junit_path is None or not junit_path.is_file():
        observed: dict[str, Any] = {
            "status": "MISSING",
            "summary": "No pinned two-app pytest report was written.",
        }
        return observed, ["pinned two-app pytest report missing"]
    try:
        root = ET.parse(junit_path).getroot()
    except OSError, ET.ParseError:
        observed = {
            "status": "MISSING",
            "summary": "Pinned two-app pytest report is unreadable.",
        }
        return observed, ["pinned two-app pytest report unreadable"]
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    try:
        counts = {
            key: sum(int(suite.get(key, "0") or 0) for suite in suites)
            for key in ("tests", "failures", "errors", "skipped")
        }
    except ValueError:
        observed = {"status": "MISSING", "summary": "Pinned two-app pytest report is invalid."}
        return observed, ["pinned two-app pytest report has invalid counts"]
    passed = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
    reasons = []
    if exit_code != 0:
        reasons.append(f"pytest exit code {exit_code!r}")
    if counts["tests"] == 0:
        reasons.append("pytest collected no tests")
    if counts["failures"] or counts["errors"]:
        reasons.append("pytest reported failures or errors")
    if counts["skipped"]:
        reasons.append("pytest skipped required tests")
    status = "PASS" if not reasons else ("SKIPPED" if counts["skipped"] else "FAIL")
    observed = {
        "status": status,
        "summary": (
            f"{passed} passed, {counts['failures']} failed, {counts['errors']} errors, "
            f"{counts['skipped']} skipped of {counts['tests']} pinned two-app tests"
        ),
        "skipped": counts["skipped"],
        "passed": passed,
        "failed": counts["failures"],
        "errors": counts["errors"],
        "tests": counts["tests"],
        "exit_code": exit_code,
    }
    evidence = _compliant_handoff_evidence(suites)
    if evidence is None:
        reasons.append("pinned two-app report has no valid compliant handoff and decision evidence")
    elif (evidence["consumer_sha"], evidence["producer_sha"]) != (consumer_sha, producer_sha):
        reasons.append("compliant handoff evidence was recorded for a different revision pair")
    else:
        observed[COMPLIANT_HANDOFF_PROPERTY] = evidence
    return observed, reasons


def build_receipt(
    *,
    layer: str,
    consumer_sha: str,
    producer_sha: str,
    run_url: str,
    artifact_url: str,
    environment_text: str,
    result_json: Path | None = None,
    junit_xml: Path | None = None,
    pytest_exit_code: int | None = None,
) -> dict[str, Any]:
    expected_command = EXPECTED_COMMANDS[layer]
    observations: list[dict[str, Any]] = []
    if layer == "configured_full_product":
        observed, recorded_command, observations, reasons = _full_product_observation(result_json)
        if observed.get("status") == "MISSING":
            command = expected_command
        else:
            if not recorded_command or not recorded_command.strip():
                reasons.append("strict result recorded no command")
            command = recorded_command or expected_command
    else:
        observed, reasons = _pinned_two_app_observation(
            junit_xml, pytest_exit_code, consumer_sha=consumer_sha, producer_sha=producer_sha
        )
        command = expected_command
    if command != expected_command:
        reasons.append("recorded command is not the layer's required command")
    for name, sha in (("consumer_sha", consumer_sha), ("producer_sha", producer_sha)):
        if not _SHA.fullmatch(sha):
            reasons.append(f"{name} is not a full 40-character SHA")
    if not _RUN_URL.fullmatch(run_url):
        reasons.append("run URL is not an Actions run URL")
    if not _ARTIFACT_URL.fullmatch(artifact_url):
        reasons.append("evidence artifact URL is missing or not an Actions artifact URL")
    elif artifact_url.rsplit("/artifacts/", 1)[0] != run_url:
        reasons.append("evidence artifact does not belong to this run")
    if reasons:
        # Fail closed: an incomplete receipt keeps its observations but never reads as PASS.
        if observed.get("status") == "PASS":
            observed["status"] = "INELIGIBLE"
        observed["ineligible_reasons"] = reasons
    observed.setdefault("skipped", None)
    return {
        "layer": layer,
        "consumer_sha": consumer_sha,
        "producer_sha": producer_sha,
        "environment": environment_text,
        "command": command,
        "run": run_url,
        "artifact": artifact_url,
        "observed_result": observed,
        # Optional provider skips stay visible but outside the claimed layer.
        "observations_outside_claim": observations,
    }


def parse_tpp_pinned_ref(workflow_text: str) -> str | None:
    """Read the configured producer pin from cross-repo-smoke workflow text."""
    match = _TPP_PINNED_REF.search(workflow_text)
    return match.group(1) if match else None


def load_reviewed_execution_claims(coverage_map_path: Path) -> list[dict[str, Any]]:
    """Return execution claims from the coverage map registry without modifying it."""
    text = coverage_map_path.read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)\n```", text, re.DOTALL)
    if len(blocks) != 1:
        raise ValueError("coverage map must contain one execution-claims JSON block")
    payload = json.loads(blocks[0])
    claims = payload.get("execution_claims")
    if not isinstance(claims, list):
        raise ValueError("execution_claims must be a list")
    return claims


def resolve_configured_pair(
    *,
    repo_root: Path,
    workflow_path: Path,
    consumer_sha: str | None = None,
) -> tuple[str, str]:
    """Resolve the current consumer SHA and configured producer pin."""
    workflow_text = workflow_path.read_text(encoding="utf-8")
    producer_sha = parse_tpp_pinned_ref(workflow_text)
    if producer_sha is None:
        raise ValueError("cross-repo-smoke workflow is missing a full TPP_PINNED_REF")
    if consumer_sha is not None and consumer_sha.strip():
        resolved_consumer = consumer_sha.strip()
    else:
        origin_head = subprocess.run(
            ["git", "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
        ).stdout.strip()
        resolved_consumer = ""
        for ref in (origin_head, "refs/heads/main", "HEAD"):
            if not ref:
                continue
            completed = subprocess.run(
                ["git", "rev-parse", "--verify", f"{ref}^{{commit}}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
            )
            if completed.returncode == 0:
                resolved_consumer = completed.stdout.strip()
                break
    if not _SHA.fullmatch(resolved_consumer):
        raise ValueError("consumer SHA must be a full 40-character revision")
    return resolved_consumer, producer_sha


def _run_sort_key(run: dict[str, Any]) -> tuple[int, str]:
    run_id = run.get("run_id")
    if isinstance(run_id, int):
        return run_id, ""
    if isinstance(run_id, str) and run_id.isdigit():
        return int(run_id), ""
    return 0, str(run_id)


def select_exact_main_push_run(
    runs: list[dict[str, Any]],
    *,
    consumer_sha: str,
    producer_sha: str,
) -> tuple[dict[str, Any] | None, SelectionStatus]:
    """Pick the newest exact-main push run for the configured pair, if retained."""
    main_pushes = []
    for run in runs:
        if run.get("event") != "push" or run.get("branch") != "main":
            continue
        run_url = run.get("run_url")
        if not isinstance(run_url, str) or not _RUN_URL.fullmatch(run_url):
            continue
        if "run_id" in run and not run_url.rstrip("/").endswith(f"/actions/runs/{run['run_id']}"):
            continue
        main_pushes.append(run)
    exact = [
        run
        for run in main_pushes
        if run.get("consumer_sha") == consumer_sha and run.get("producer_sha") == producer_sha
    ]
    if exact:
        return max(exact, key=_run_sort_key), "current"
    if main_pushes:
        return max(main_pushes, key=_run_sort_key), "historical"
    return None, "unavailable"


def _load_retained_receipt(path: Path) -> dict[str, Any] | None:
    receipt = _load_json(path)
    return receipt if isinstance(receipt, dict) else None


def _receipt_pair_matches_run(
    receipt: dict[str, Any],
    *,
    layer: str,
    consumer_sha: str,
    producer_sha: str,
    run_url: str,
) -> list[str]:
    reasons = []
    if receipt.get("layer") != layer:
        reasons.append(f"{layer} receipt layer mismatch")
    for field, expected in (
        ("consumer_sha", consumer_sha),
        ("producer_sha", producer_sha),
        ("run", run_url),
        ("command", EXPECTED_COMMANDS[layer]),
    ):
        if receipt.get(field) != expected:
            reasons.append(f"{layer} receipt {field} mismatch")
    artifact = receipt.get("artifact")
    if (
        not isinstance(artifact, str)
        or not _ARTIFACT_URL.fullmatch(artifact)
        or artifact.rsplit("/artifacts/", 1)[0] != run_url
    ):
        reasons.append(
            f"{layer} receipt artifact must be an Actions artifact URL for the recorded run"
        )
    return reasons


def _retained_evidence_errors(
    receipt: dict[str, Any],
    *,
    layer: str,
    evidence_dir: Path | None,
    consumer_sha: str,
    producer_sha: str,
) -> list[str]:
    if evidence_dir is None:
        return ["selected run needs a retained evidence directory inside the repository"]
    filename = (
        "pinned_two_app.junit.xml"
        if layer == "pinned_two_app"
        else "configured_full_product.result.json"
    )
    evidence_path = (evidence_dir / filename).resolve()
    if not evidence_path.is_relative_to(evidence_dir):
        return [f"{filename} escapes the retained evidence directory"]

    recorded = receipt.get("observed_result")
    command: str | None
    if layer == "pinned_two_app":
        exit_code = recorded.get("exit_code") if isinstance(recorded, dict) else None
        observed, reasons = _pinned_two_app_observation(
            evidence_path, exit_code=exit_code, consumer_sha=consumer_sha, producer_sha=producer_sha
        )
        command = EXPECTED_COMMANDS[layer]
        observations: list[dict[str, Any]] = []
    else:
        observed, command, observations, reasons = _full_product_observation(evidence_path)
    if observed != recorded:
        reasons.append(f"{layer} evidence observed result mismatch")
    if command != receipt.get("command"):
        reasons.append(f"{layer} evidence command mismatch")
    if observations != receipt.get("observations_outside_claim", []):
        reasons.append(f"{layer} evidence optional observations mismatch")
    return reasons


def _observed_layer_from_receipt(
    receipt: dict[str, Any], *, layer: str, reasons: list[str]
) -> dict[str, Any]:
    observed = receipt.get("observed_result")
    entry: dict[str, Any] = {
        "layer": layer,
        "run": receipt.get("run"),
        "artifact": receipt.get("artifact"),
        "command": receipt.get("command"),
        "observed_result": observed if isinstance(observed, dict) else None,
        "observations_outside_claim": (
            receipt.get("observations_outside_claim")
            if isinstance(receipt.get("observations_outside_claim"), list)
            else []
        ),
        "validation_errors": reasons,
    }
    entry["passing"] = bool(
        not reasons and isinstance(observed, dict) and observed.get("status") == "PASS"
    )
    return entry


def weekly_review_report(
    *,
    repo_root: Path,
    workflow_path: Path,
    coverage_map_path: Path,
    retained_runs_path: Path | None = None,
    retained_runs: list[dict[str, Any]] | None = None,
    consumer_sha: str | None = None,
) -> dict[str, Any]:
    """Read-only status for the configured pair, same-run receipts and reviewed claims."""
    consumer, producer = resolve_configured_pair(
        repo_root=repo_root,
        workflow_path=workflow_path,
        consumer_sha=consumer_sha,
    )
    claims = load_reviewed_execution_claims(coverage_map_path)
    if retained_runs is None:
        if retained_runs_path is None:
            runs: list[dict[str, Any]] = []
        else:
            payload = _load_json(retained_runs_path)
            raw = payload.get("runs") if isinstance(payload, dict) else None
            runs = raw if isinstance(raw, list) else []
    else:
        runs = retained_runs

    selected, selection_status = select_exact_main_push_run(
        runs, consumer_sha=consumer, producer_sha=producer
    )
    report: dict[str, Any] = {
        "configured_pair": {
            "consumer_sha": consumer,
            "producer_sha": producer,
            "producer_pin": producer,
        },
        "selection_status": selection_status,
        "selected_run": None,
        "observed_layers": None,
        "reviewed_execution_claims": claims,
    }
    if selected is None:
        return report

    report["selected_run"] = {
        key: selected.get(key)
        for key in ("run_id", "run_url", "consumer_sha", "producer_sha", "event", "branch")
    }
    if selected.get("artifacts_expired") is True:
        report["selection_status"] = "unavailable"
        report["unavailable_reason"] = "retained artifacts expired or missing"
        return report
    if selection_status == "historical":
        report["pair_mismatch"] = {
            "configured": {"consumer_sha": consumer, "producer_sha": producer},
            "run": {
                "consumer_sha": selected.get("consumer_sha"),
                "producer_sha": selected.get("producer_sha"),
            },
        }
        return report

    receipts_dir = selected.get("receipts_dir")
    if not isinstance(receipts_dir, str):
        report["selection_status"] = "unavailable"
        report["unavailable_reason"] = "selected run retained no receipt directory"
        return report
    base = (repo_root / receipts_dir).resolve()
    resolved_root = repo_root.resolve()
    if not base.is_relative_to(resolved_root):
        report["selection_status"] = "unavailable"
        report["unavailable_reason"] = "receipt directory escapes repository"
        return report

    evidence_dir = selected.get("evidence_dir")
    evidence_base = (repo_root / evidence_dir).resolve() if isinstance(evidence_dir, str) else None
    if evidence_base is not None and not evidence_base.is_relative_to(resolved_root):
        evidence_base = None
    run_url = selected["run_url"]
    layers: dict[str, Any] = {}
    for layer in SMOKE_OBSERVED_LAYERS:
        receipt_path = base / f"{layer}.json"
        receipt = _load_retained_receipt(receipt_path)
        if receipt is None:
            layers[layer] = {
                "layer": layer,
                "passing": False,
                "validation_errors": [f"missing retained {layer} receipt"],
            }
            continue
        reasons = _receipt_pair_matches_run(
            receipt,
            layer=layer,
            consumer_sha=consumer,
            producer_sha=producer,
            run_url=run_url,
        )
        reasons.extend(
            _retained_evidence_errors(
                receipt,
                layer=layer,
                evidence_dir=evidence_base,
                consumer_sha=consumer,
                producer_sha=producer,
            )
        )
        layers[layer] = _observed_layer_from_receipt(receipt, layer=layer, reasons=reasons)

    if not all(layers[layer]["passing"] for layer in SMOKE_OBSERVED_LAYERS):
        report["selection_status"] = "unavailable"
        report["unavailable_reason"] = (
            "retained receipts or evidence missing or invalid for the exact pair"
        )
    else:
        report["selection_status"] = "current"
    report["observed_layers"] = layers
    return report


def report_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report Section 15 smoke evidence for the configured main/producer pair."
    )
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--workflow",
        type=Path,
        default=Path(".github/workflows/cross-repo-smoke.yml"),
    )
    parser.add_argument(
        "--coverage-map",
        type=Path,
        default=Path("docs/design-coverage-map.md"),
    )
    parser.add_argument("--retained-runs", type=Path, required=True)
    parser.add_argument("--consumer-sha", default="")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    report = weekly_review_report(
        repo_root=repo_root,
        workflow_path=(repo_root / args.workflow).resolve(),
        coverage_map_path=(repo_root / args.coverage_map).resolve(),
        retained_runs_path=(repo_root / args.retained_runs).resolve(),
        consumer_sha=args.consumer_sha.strip() or None,
    )
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0


def build_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layer", choices=sorted(EXPECTED_COMMANDS), required=True)
    parser.add_argument("--consumer-sha", default="")
    parser.add_argument("--producer-sha", default="")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--artifact-url", default="")
    parser.add_argument("--result-json", type=Path)
    parser.add_argument("--junit-xml", type=Path)
    parser.add_argument("--pytest-exit-code-file", type=Path)
    parser.add_argument("--runner", default="ubuntu-latest")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    exit_code: int | None = None
    if args.pytest_exit_code_file is not None and args.pytest_exit_code_file.is_file():
        try:
            exit_code = int(args.pytest_exit_code_file.read_text(encoding="utf-8").strip())
        except ValueError:
            exit_code = None
    receipt = build_receipt(
        layer=args.layer,
        consumer_sha=args.consumer_sha.strip(),
        producer_sha=args.producer_sha.strip(),
        run_url=args.run_url.strip(),
        artifact_url=args.artifact_url.strip(),
        environment_text=environment(
            args.layer, runner=args.runner, python_version=platform.python_version()
        ),
        result_json=args.result_json,
        junit_xml=args.junit_xml,
        pytest_exit_code=exit_code,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    observed = receipt["observed_result"]
    print(f"{args.layer}: {observed['status']} - {observed['summary']}")
    for reason in observed.get("ineligible_reasons", []):
        print(f"  ineligible: {reason}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "report":
        return report_main(argv[1:])
    return build_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
