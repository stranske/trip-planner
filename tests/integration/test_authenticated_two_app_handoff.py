"""Production consumer and pinned producer routes, real HTTP/auth/SQLite, no response mocks."""

import json
import os
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest
import uvicorn
from fastapi.testclient import TestClient

from scripts.build_section15_receipt import COMPLIANT_HANDOFF_PROPERTY
from scripts.check_full_product_verification import (
    _assert_live_tpp_compliant_response,
    _record_producer_proposal_responses,
)
from tests.integration.test_tpp_portal_contract import http_service
from trip_planner.app.main import create_app
from trip_planner.app.services.auth import SESSION_COOKIE_NAME, create_session_for_user
from trip_planner.integrations.tpp.portal_handoff import snapshot_hash
from trip_planner.integrations.tpp.portal_receipt import (
    TPPPortalReceipt,
    validate_portal_receipt,
)
from trip_planner.persistence.db import get_session_factory
from trip_planner.persistence.models.account import UserAccount
from trip_planner.persistence.models.proposal import PersistedProposalState


@contextmanager
def real_two_app(portal_handoff_trip, monkeypatch, tmp_path):
    """Serve the pinned producer over HTTP with issued traveler and manager identities."""
    session, user, trip_id, departure = portal_handoff_trip
    auth = import_module("travel_plan_permission.planner_auth")
    permission = import_module("travel_plan_permission.security").Permission
    monkeypatch.setenv("TPP_OIDC_PROVIDER", "google")
    monkeypatch.setenv("TPP_AUTH_MODE", "bootstrap-token")
    monkeypatch.setenv("TPP_BOOTSTRAP_SIGNING_SECRET", "bootstrap-secret-123")
    monkeypatch.setenv("TPP_HANDOFF_SIGNING_SECRET", "test-handoff-signing-secret")
    token = auth.mint_bootstrap_token(
        subject="issued-traveler-a",
        permissions=(permission.VIEW, permission.CREATE),
        provider="google",
        secret="bootstrap-secret-123",
        expires_in_seconds=600,
    )
    manager_token = auth.mint_bootstrap_token(
        subject="issued-manager",
        permissions=(permission.VIEW, permission.APPROVE),
        provider="google",
        secret="bootstrap-secret-123",
        expires_in_seconds=600,
    )
    identities = tmp_path / "identities.json"
    identities.write_text(
        json.dumps(
            {
                "schema_version": "tpp-owner-identities/v1",
                "users": {
                    user.user_id: {
                        "namespace": "google",
                        "subject": "issued-traveler-a",
                        "authorization": f"Bearer {token}",
                    }
                },
            }
        )
    )
    identities.chmod(0o600)
    monkeypatch.setenv("TRIP_PLANNER_TPP_IDENTITIES_FILE", str(identities))
    store = http_service.PlannerProposalStore(state_path=tmp_path / "producer.sqlite3")
    producer_app = http_service.create_app(store)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
    monkeypatch.setenv("TPP_BASE_URL", origin)
    monkeypatch.setenv("TPP_PORTAL_BASE_URL", origin)
    monkeypatch.setenv("TPP_ACCESS_TOKEN", token)
    monkeypatch.setenv("TPP_ORGANIZATION_ID", "org-acme")
    monkeypatch.delenv("TRIP_PLANNER_ALLOW_FIXTURE_TPP_RESPONSES", raising=False)
    server = uvicorn.Server(uvicorn.Config(producer_app, log_level="error", lifespan="off"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started
    answers = {
        "destination_zip": "20001",
        "booking_date": (departure - timedelta(days=30)).isoformat(),
    }
    cookie, _ = create_session_for_user(session, user=session.get(UserAccount, user.user_id))
    try:
        yield SimpleNamespace(
            trip_id=trip_id,
            token=token,
            manager_token=manager_token,
            store=store,
            producer_app=producer_app,
            answers=answers,
            cookie=cookie,
            path=f"/api/workspace/{trip_id}/proposal/handoff",
        )
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
        store.close()


@pytest.mark.parametrize("action,decision", [("approve", "approved"), ("reject", "rejected")])
@pytest.mark.usefixtures("saved_portal_handoff")
def test_authenticated_real_two_app_approval_status_roundtrip(
    portal_handoff_trip, monkeypatch, tmp_path, action, decision
):
    with real_two_app(portal_handoff_trip, monkeypatch, tmp_path) as two_app:
        _approval_status_roundtrip(two_app, action, decision)


def _approval_status_roundtrip(two_app, action, decision):
    token, manager_token = two_app.token, two_app.manager_token
    store, producer_app = two_app.store, two_app.producer_app
    answers = {
        **two_app.answers,
        "selected_fare": "430.00",
        "lowest_fare": "430.00",
        "fare_evidence_attached": "true",
        "cabin_class": "economy",
        "flight_duration_hours": "2.5",
    }
    cookie, path = two_app.cookie, two_app.path
    with TestClient(create_app()) as consumer, TestClient(producer_app) as traveler:
        assert not consumer.app.dependency_overrides
        consumer.cookies.set(SESSION_COOKIE_NAME, cookie)
        prepared = consumer.post(path, json={"traveler_answers": answers})
        assert prepared.status_code == 200, prepared.text
        payload = prepared.json()
        assert set(payload["fields"]) == {"handoff_token"}
        assert token not in prepared.text
        review = traveler.post("/portal/handoff/receipt", data=payload["fields"])
        assert review.status_code == 200, review.text
        draft = next(iter(store.portal_drafts_by_id.values()))
        assert draft.receipt_binding.owner_subject == "issued-traveler-a"
        assert not store.list_manager_reviews()
        # The view capability is not submission authority.
        assert traveler.post(f"/portal/review/{draft.draft_id}/submit").status_code == 401
        submitted = consumer.post(path + "/submit", json={})
        assert submitted.status_code == 200, submitted.text
        pending = consumer.post(path + "/status", json={})
        assert pending.status_code == 200, pending.text
        handoff = pending.json()["proposal_state"]["portal_handoff"]
        assert handoff["manager_submission_status"] == "pending_review"
        manager_review = store.lookup_manager_review_for_draft(draft.draft_id)
        result = traveler.post(
            f"/portal/manager/reviews/{manager_review.review_id}/decision",
            headers={"Authorization": f"Bearer {manager_token}"},
            data={
                "action": action,
                "rationale": "Actual authenticated manager decision",
            },
            follow_redirects=False,
        )
        assert result.status_code == 303, result.text
    # A new production consumer instance resolves credentials and persisted correlation again.
    with TestClient(create_app()) as restarted:
        restarted.cookies.set(SESSION_COOKIE_NAME, cookie)
        final = restarted.post(path + "/status", json={})
        assert final.status_code == 200, final.text
        observed = final.json()["proposal_state"]["portal_handoff"]
        assert observed["manager_submission_status"] == "decision_recorded"
        assert observed["manager_decision"] == decision
        assert observed["manager_decision_at"]
        assert token not in final.text and payload["fields"]["handoff_token"] not in final.text
        replay = restarted.post(path, json={})
        assert replay.status_code == 200, replay.text
        assert len(store.portal_drafts_by_id) == len(store.list_manager_reviews()) == 1
        changed = restarted.post(
            path, json={"traveler_answers": {**answers, "destination_zip": "20002"}}
        )
        assert changed.status_code == 409


def _retained_producer_receipt(proposal_state_id):
    with get_session_factory()() as session:
        proposal = session.get(PersistedProposalState, proposal_state_id)
        assert proposal is not None and proposal.portal_handoff is not None
        return TPPPortalReceipt.model_validate(proposal.portal_handoff["receipt"])


def _submit_compliant_proposal(consumer, workspace, trip_id):
    proposal_path = workspace + "/proposal"
    initial = consumer.get(proposal_path)
    assert initial.status_code == 200, initial.text
    assert initial.json()["proposal_state"] is None, "trip already has a seeded proposal"
    policy = consumer.post(workspace + "/policy/sync", json={})
    assert policy.status_code == 200, policy.text
    quote = consumer.put(
        workspace + "/prices",
        json={
            "component": "transport",
            "transport_category": "air",
            "amount": 430.0,
            "evidence_url": "https://example.com/selected-fare",
            "lowest_amount": 430.0,
            "lowest_evidence_url": "https://example.com/comparison-fare",
            "evidence_attested": True,
            "cabin_class": "economy",
            "flight_hours": 2.5,
        },
    )
    assert quote.status_code == 200, quote.text
    with _record_producer_proposal_responses() as responses:
        submitted = consumer.post(proposal_path + "/submit", json={})
        assert submitted.status_code == 200, submitted.text
        refreshed = consumer.post(proposal_path + "/refresh")
        assert refreshed.status_code == 200, refreshed.text
    persisted = consumer.get(proposal_path)
    assert persisted.status_code == 200, persisted.text
    state = persisted.json()["proposal_state"]
    _assert_live_tpp_compliant_response(
        trip_id=trip_id,
        submitted_state=submitted.json()["proposal_state"],
        readback_state=state,
        responses=responses,
    )
    return state


def _native_verdict_snapshot_hash(state):
    with get_session_factory()() as session:
        record = session.get(PersistedProposalState, state["proposal_state_id"])
        assert record is not None and record.portal_handoff is not None
        snapshot = record.portal_handoff["source_snapshot"]
    for field in ("trip_id", "proposal_id", "proposal_version", "execution_id"):
        assert snapshot[field] == state[field]
    assert snapshot["verdict"]["result"] == state["evaluation"]["evaluation_result"]
    assert snapshot["verdict"]["status"] == "compliant"
    assert snapshot_hash(snapshot) == state["portal_handoff"]["source_snapshot_hash"]
    return state["portal_handoff"]["source_snapshot_hash"]


def _compliant_producer_review(store, receipt):
    draft = store.lookup_portal_draft(receipt.draft_id)
    assert draft is not None and draft.submission_response is not None, "no producer submission"
    assert draft.receipt_binding.owner_subject == "issued-traveler-a"
    assert receipt.execution_id == draft.submission_response.result_payload["execution_id"]
    review = store.lookup_manager_review_for_draft(draft.draft_id)
    assert review is not None, "producer issued no manager review"
    assert receipt.review_id == review.review_id
    assert review.policy_result.status == "pass"
    assert not [issue for issue in review.policy_result.issues if issue.severity == "error"]
    return review


def _reopen_trip(cookie, workspace, path, original_identity, source_snapshot_hash):
    with TestClient(create_app()) as restarted:
        restarted.cookies.set(SESSION_COOKIE_NAME, cookie)
        opened = restarted.get(workspace)
        assert opened.status_code == 200, opened.text
        opened_handoff = opened.json()["proposal_state"]["portal_handoff"]
        assert opened_handoff["source_snapshot_hash"] == source_snapshot_hash
        final = restarted.post(path + "/status", json={})
        assert final.status_code == 200, final.text
        refreshed_state = final.json()["proposal_state"]
        assert {field: refreshed_state[field] for field in original_identity} == original_identity
        saved = restarted.get(workspace)
        assert saved.status_code == 200, saved.text
        handoff = saved.json()["proposal_state"]["portal_handoff"]
        assert handoff == refreshed_state["portal_handoff"]
        assert handoff["receipt_status"] == "current"
        assert handoff["manager_submission_status"] == "decision_recorded"
        assert handoff["manager_decision"] == "approved"
        assert handoff["source_snapshot_hash"] == source_snapshot_hash
        # The public workspace omits proposal identifiers. Read the saved identity
        # through the authenticated proposal endpoint on the same trip.
        proposal = restarted.get(workspace + "/proposal")
        assert proposal.status_code == 200, proposal.text
        saved_state = proposal.json()["proposal_state"]
        assert {field: saved_state[field] for field in original_identity} == original_identity
        assert saved_state["portal_handoff"] == handoff
        return saved_state


def test_weekly_review_prove_a_producer_issued_compliant_verdict_and_manager_decision_on_the_same_trip(
    portal_handoff_trip, monkeypatch, tmp_path, request
):
    """The pinned producer, not a saved fixture, issues the compliant verdict for this trip."""
    with real_two_app(portal_handoff_trip, monkeypatch, tmp_path) as two_app:
        trip_id, store, path = two_app.trip_id, two_app.store, two_app.path
        workspace = f"/api/workspace/{trip_id}"
        with (
            TestClient(create_app()) as consumer,
            TestClient(two_app.producer_app) as traveler,
        ):
            consumer.cookies.set(SESSION_COOKIE_NAME, two_app.cookie)
            original_state = _submit_compliant_proposal(consumer, workspace, trip_id)
            identity_fields = (
                "trip_id",
                "proposal_state_id",
                "proposal_id",
                "proposal_version",
                "execution_id",
            )
            original_identity = {field: original_state[field] for field in identity_fields}
            assert original_identity["trip_id"] == trip_id
            assert original_identity["proposal_id"] == f"proposal:{trip_id}"
            source_snapshot_hash = _native_verdict_snapshot_hash(original_state)
            prepared = consumer.post(path, json={"traveler_answers": two_app.answers})
            assert prepared.status_code == 200, prepared.text
            preparation = prepared.json()
            assert preparation["handoff"]["source_snapshot_hash"] == source_snapshot_hash
            prepared_receipt = _retained_producer_receipt(original_identity["proposal_state_id"])
            assert prepared_receipt.state == "prepared"
            assert prepared_receipt.snapshot_version == snapshot_hash(
                {"source_snapshot_hash": source_snapshot_hash, "traveler_answers": two_app.answers}
            )
            review = traveler.post("/portal/handoff/receipt", data=preparation["fields"])
            assert review.status_code == 200, review.text
            draft = next(iter(store.portal_drafts_by_id.values()))
            assert prepared_receipt.draft_id == draft.draft_id
            submitted = consumer.post(path + "/submit", json={})
            assert submitted.status_code == 200, submitted.text
            pending = consumer.post(path + "/status", json={})
            assert pending.status_code == 200, pending.text
            state = pending.json()["proposal_state"]
            handoff = state["portal_handoff"]
            assert {field: state[field] for field in identity_fields} == original_identity
            assert handoff["receipt_status"] == "current"
            assert handoff["manager_submission_status"] == "pending_review"
            assert handoff["source_snapshot_hash"] == source_snapshot_hash
            submitted_receipt = _retained_producer_receipt(original_identity["proposal_state_id"])
            producer_receipt = validate_portal_receipt(
                submitted_receipt, binding=prepared_receipt, previous=prepared_receipt
            )
            assert producer_receipt.state == "pending_review"
            manager_review = _compliant_producer_review(store, producer_receipt)
            decided = traveler.post(
                f"/portal/manager/reviews/{manager_review.review_id}/decision",
                headers={"Authorization": f"Bearer {two_app.manager_token}"},
                data={
                    "action": "approve",
                    "rationale": "Actual authenticated manager decision",
                },
                follow_redirects=False,
            )
            assert decided.status_code == 303, decided.text
        saved_state = _reopen_trip(
            two_app.cookie, workspace, path, original_identity, source_snapshot_hash
        )
        decision = saved_state["portal_handoff"]
        assert _native_verdict_snapshot_hash(saved_state) == source_snapshot_hash
        final_receipt = _retained_producer_receipt(saved_state["proposal_state_id"])
        validate_portal_receipt(final_receipt, binding=prepared_receipt, previous=producer_receipt)
        decided_review = store.lookup_manager_review(manager_review.review_id)
        assert decided_review is not None
        assert final_receipt.state == "decision_recorded"
        assert final_receipt.decision == decided_review.status.value == decision["manager_decision"]
        assert final_receipt.decision_at is not None
        assert final_receipt.decision_at == decided_review.updated_at
        assert decision["manager_decision_at"] == final_receipt.decision_at.isoformat()
        assert len(store.portal_drafts_by_id) == len(store.list_manager_reviews()) == 1

        # The portal checkout gate verifies this pin and the imported producer source.
        producer_sha = os.environ.get("TPP_PINNED_REF", "").strip()
        if producer_sha:
            consumer_sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"],
                cwd=Path(__file__).resolve().parents[2],
                text=True,
                timeout=10,
            ).strip()
            evidence = {
                "consumer_sha": consumer_sha,
                "producer_sha": producer_sha,
                "trip_id": trip_id,
                "proposal_state_id": original_identity["proposal_state_id"],
                "proposal_id": original_identity["proposal_id"],
                "proposal_version": original_identity["proposal_version"],
                "source_snapshot_hash": source_snapshot_hash,
                "readback_proposal_state_id": saved_state["proposal_state_id"],
                "readback_proposal_id": saved_state["proposal_id"],
                "readback_proposal_version": saved_state["proposal_version"],
                "readback_source_snapshot_hash": decision["source_snapshot_hash"],
                "producer_draft_id": producer_receipt.draft_id,
                "producer_review_id": producer_receipt.review_id,
                "producer_execution_id": producer_receipt.execution_id,
                "producer_verdict": "compliant",
                "manager_decision": decision["manager_decision"],
                "manager_decision_at": decision["manager_decision_at"],
            }
            request.node.user_properties.append((COMPLIANT_HANDOFF_PROPERTY, json.dumps(evidence)))
