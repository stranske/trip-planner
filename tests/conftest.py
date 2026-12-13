import json
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
root_str = str(ROOT)
if root_str not in sys.path:
    sys.path.insert(0, root_str)


@pytest.fixture(autouse=True)
def isolate_tpp_transport_breakers() -> Iterator[None]:
    from trip_planner.integrations.tpp import client as tpp_client_module

    tpp_client_module.HTTPTPPIntegrationClient._breakers.clear()
    yield
    tpp_client_module.HTTPTPPIntegrationClient._breakers.clear()


@pytest.fixture(autouse=True)
def enable_explicit_tpp_fixture_responses(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Enable serialized TPP fixtures only inside the test process.

    Production routes ignore caller-supplied response envelopes by default.  The
    integration tests deliberately use those envelopes to model the trusted TPP
    boundary, while the security regression explicitly removes this switch to
    exercise the production behavior.
    """
    monkeypatch.setenv("TRIP_PLANNER_ALLOW_FIXTURE_TPP_RESPONSES", "true")
    yield


@pytest.fixture
def compliant_handoff_junit(tmp_path):
    from scripts.build_section15_receipt import (
        COMPLIANT_HANDOFF_PROPERTY,
        COMPLIANT_HANDOFF_TEST,
    )

    def write_report(consumer_sha, producer_sha, **evidence_overrides):
        evidence = {
            "consumer_sha": consumer_sha,
            "producer_sha": producer_sha,
            "trip_id": "trip-1",
            "proposal_state_id": "state-1",
            "proposal_id": "proposal:trip-1",
            "proposal_version": "proposal-v3",
            "source_snapshot_hash": "a" * 64,
            "readback_proposal_state_id": "state-1",
            "readback_proposal_id": "proposal:trip-1",
            "readback_proposal_version": "proposal-v3",
            "readback_source_snapshot_hash": "a" * 64,
            "producer_draft_id": "draft-1",
            "producer_review_id": "review-1",
            "producer_execution_id": "execution-1",
            "producer_verdict": "compliant",
            "manager_decision": "approved",
            "manager_decision_at": "2026-12-13T00:00:00+00:00",
            **evidence_overrides,
        }
        suite = ET.Element("testsuite", tests="3", failures="0", errors="0", skipped="0")
        case = ET.SubElement(
            suite,
            "testcase",
            classname="tests.integration.test_authenticated_two_app_handoff",
            name=COMPLIANT_HANDOFF_TEST,
        )
        ET.SubElement(
            ET.SubElement(case, "properties"),
            "property",
            name=COMPLIANT_HANDOFF_PROPERTY,
            value=json.dumps(evidence),
        )
        path = tmp_path / "compliant-handoff.xml"
        ET.ElementTree(suite).write(path, encoding="utf-8")
        return path

    return write_report
