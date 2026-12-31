"""Consumer preparation persistence; producer answer validation is not mocked acceptance."""

import io
import json
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from urllib import error
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

from tests.integration.test_workspace_portal_receipt import ReceiptClient, decide
from trip_planner.app.main import create_app
from trip_planner.app.routes.proposal import prepare_workspace_proposal_portal_handoff
from trip_planner.app.schemas.proposal import WorkspaceProposalHandoffRequest
from trip_planner.app.services.auth import (
    SESSION_COOKIE_NAME,
    create_session_for_user,
    require_authenticated_user,
)
from trip_planner.app.services.portal_receipt import refresh_workspace_portal_receipt
from trip_planner.app.services.proposal import (
    _bind_portal_handoff_evaluation_snapshot,
    _bind_portal_handoff_snapshot,
    get_workspace_proposal_payload,
    save_workspace_proposal_evaluation,
)
from trip_planner.app.services.trips import update_trip
from trip_planner.integrations.tpp.portal_receipt import PortalBrowserSession
from trip_planner.integrations.tpp.portal_receipt_client import (
    OwnerPortalReceiptClient,
    PortalOwnerIdentity,
    PortalPreparationError,
)
from trip_planner.persistence.db import (
    get_db_session,
    get_session_factory,
    reset_database_state,
)
from trip_planner.persistence.models.account import UserAccount
from trip_planner.persistence.models.proposal import PersistedProposalState
from trip_planner.persistence.models.trip import PersistedTrip
from trip_planner.persistence.models.trip_price import PersistedTripPrice


class PreparationClient(ReceiptClient):
    """Exercise consumer correlation independently of the producer's required-answer gate."""

    def __init__(self):
        super().__init__()
        self.preparations = []
        self.browser_bindings = []
        self.capability = uuid4().hex
        self.browser_failure = None

    def prepare_handoff(self, *, identity, handoff_id, snapshot_version, answers):
        self.preparations.append((handoff_id, snapshot_version, deepcopy(answers)))
        if self.failure:
            raise self.failure
        self.payload = {
            "handoff_id": handoff_id,
            "snapshot_version": snapshot_version,
            "snapshot_sha256": sha256(str(answers).encode()).hexdigest(),
            "draft_id": "draft-1",
            "contract_version": "portal-receipt/v1",
            "state": "prepared",
            "prepared_at": "2026-10-10T12:00:00Z",
            "observed_at": "2026-10-10T12:30:00Z",
            "request_id": None,
            "execution_id": None,
            "review_id": None,
            "submitted_at": None,
            "decision": None,
            "decision_at": None,
        }
        return deepcopy(self.payload)

    def create_browser_session(self, *, identity, binding):
        self.browser_bindings.append(binding)
        if self.browser_failure:
            raise self.browser_failure
        return PortalBrowserSession(draft_id=binding.draft_id, handoff_token=self.capability)


def prepare(saved_portal_handoff, client):
    session, user, trip_id, _ = saved_portal_handoff
    response = Response()
    result = prepare_workspace_proposal_portal_handoff(
        trip_id=trip_id,
        _payload=WorkspaceProposalHandoffRequest(),
        response=response,
        user=user,
        db_session=session,
        client=client,
    ).model_dump()
    assert response.headers["cache-control"] == "no-store"
    return result


def test_production_route_uses_configured_owner_client_and_saved_facts(saved_portal_handoff):
    session, user, trip_id, original = saved_portal_handoff
    client = PreparationClient()
    app = create_app(portal_receipt_client=client)
    app.dependency_overrides[require_authenticated_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: session
    with TestClient(app) as browser:
        prepared = browser.post(f"/api/workspace/{trip_id}/proposal/handoff", json={})
    assert prepared.status_code == 200
    assert prepared.headers["cache-control"] == "no-store"
    result = prepared.json()
    assert result["action_url"] == "https://tpp.example/portal/handoff/receipt"
    assert result["fields"] == {"handoff_token": client.capability}
    assert result["method"] == "POST"
    assert client.users == [user.user_id]
    assert client.preparations[0][2] == original["fields"]
    # Missing traveler answers are not invented; the real producer rejects them.
    assert "destination_zip" not in client.preparations[0][2]
    assert "booking_date" not in client.preparations[0][2]
    assert result["handoff"]["manager_submission_status"] == "unknown"
    assert result["handoff"]["manager_decision"] is None
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    assert record.portal_handoff["producer_owner"] == client.identity.owner_binding()
    assert record.portal_handoff["producer_binding"] == client.browser_bindings[0].model_dump()
    assert record.portal_handoff["browser_review"]["draft_id"] == "draft-1"
    assert client.capability not in str(record.portal_handoff)
    assert client.identity.authorization not in str(record.portal_handoff)
    public = get_workspace_proposal_payload(session, user=user, trip_id=trip_id)
    assert public["proposal_state"]["portal_handoff"] == result["handoff"]
    assert (
        not {"producer_owner", "producer_binding", "browser_review", "receipt", "source_snapshot"}
        & result["handoff"].keys()
    )


@pytest.mark.parametrize("already_bound", [False, True], ids=["first-preparation", "bound-retry"])
@pytest.mark.parametrize("suffix", ["/handoff", "/handoff/status"])
@pytest.mark.parametrize(
    ("request_kwargs", "status_code"),
    [
        ({"json": {"action_url": "https://caller.example/portal/handoff"}}, 422),
        ({"json": {"fields": {"traveler_name": "Caller supplied traveler"}}}, 422),
        ({"json": {"source_snapshot_hash": "sha256:" + "0" * 64}}, 422),
        (
            {"json": {}, "params": {"action_url": "https://caller.example/portal/handoff"}},
            422,
        ),
        ({"json": {}, "params": {"traveler_name": "Caller supplied traveler"}}, 422),
        ({"data": {"traveler_name": "Caller supplied traveler"}}, 415),
    ],
    ids=[
        "json-destination",
        "json-fields",
        "json-binding",
        "query-destination",
        "query-fact",
        "form",
    ],
)
def test_authenticated_routes_reject_caller_facts_before_producer_side_effects(
    saved_portal_handoff, already_bound, suffix, request_kwargs, status_code
):
    session, user, trip_id, original = saved_portal_handoff
    client = PreparationClient()
    if already_bound:
        prepare(saved_portal_handoff, client)
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    trip = session.get(PersistedTrip, trip_id)
    before = deepcopy(record.portal_handoff)
    evaluation = deepcopy(record.evaluation_record)
    revision, trip_revision = record.updated_at, trip.updated_at
    calls = (
        list(client.users),
        deepcopy(client.preparations),
        list(client.browser_bindings),
        client.reads,
    )
    app = create_app(portal_receipt_client=client)
    app.dependency_overrides[require_authenticated_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: session

    with TestClient(app) as browser:
        rejected = browser.post(f"/api/workspace/{trip_id}/proposal{suffix}", **request_kwargs)
        assert rejected.status_code == status_code
        # Neither preparation nor status refresh may contact the producer or
        # resolve forwarded owner identity for caller-controlled handoff inputs.
        assert (client.users, client.preparations, client.browser_bindings, client.reads) == calls
        session.expire_all()
        assert record.portal_handoff == before
        assert record.evaluation_record == evaluation
        assert record.updated_at == revision
        assert trip.updated_at == trip_revision

        retried = browser.post(f"/api/workspace/{trip_id}/proposal/handoff", json={})

    assert retried.status_code == 200
    result = retried.json()
    assert result["action_url"] == "https://tpp.example/portal/handoff/receipt"
    assert result["method"] == "POST"
    assert len(client.preparations) == 1
    assert client.preparations[0][2] == original["fields"]
    assert result["handoff"]["source_snapshot_hash"] == before["source_snapshot_hash"]
    assert result["handoff"]["manager_submission_status"] == "unknown"
    assert result["handoff"]["manager_decision"] is None
    assert "source_snapshot" not in result["handoff"]


@pytest.mark.parametrize("status_code", [400, 422])
def test_production_route_preserves_validation_refusal_and_can_retry(
    saved_portal_handoff, status_code
):
    session, user, trip_id, original = saved_portal_handoff
    client = PreparationClient()
    client.failure = PortalPreparationError(status_code)
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    before = deepcopy(record.portal_handoff)
    revision = record.updated_at
    app = create_app(portal_receipt_client=client)
    app.dependency_overrides[require_authenticated_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: session

    with TestClient(app) as browser:
        rejected = browser.post(f"/api/workspace/{trip_id}/proposal/handoff", json={})
        assert rejected.status_code == status_code
        assert set(rejected.json()) == {"detail"}
        assert user.display_name not in rejected.text
        assert "source_snapshot" not in rejected.text
        assert not client.browser_bindings
        session.expire_all()
        assert record.portal_handoff == before and record.updated_at == revision

        # A corrected producer response may reuse the same saved policy facts;
        # the refusal must not establish authority or consume the retry key.
        client.failure = None
        accepted = browser.post(f"/api/workspace/{trip_id}/proposal/handoff", json={})
    assert accepted.status_code == 200
    assert accepted.headers["cache-control"] == "no-store"
    assert accepted.json()["action_url"] == "https://tpp.example/portal/handoff/receipt"
    assert accepted.json()["method"] == "POST"
    assert accepted.json()["handoff"]["manager_submission_status"] == "unknown"
    assert accepted.json()["handoff"]["manager_decision"] is None
    assert client.preparations[0] == client.preparations[1]
    assert client.preparations[0][2] == original["fields"]


@pytest.mark.parametrize(
    ("producer_status", "expected_status"),
    [(400, 400), (422, 422), (None, 502)],
    ids=["incomplete-draft", "invalid-draft", "transport-unavailable"],
)
def test_real_preparation_transport_refusal_never_creates_a_browser_handoff(
    saved_portal_handoff, monkeypatch, producer_status, expected_status
):
    session, user, trip_id, original = saved_portal_handoff
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    trip = session.get(PersistedTrip, trip_id)
    # The fixture has already tested the legacy form; begin authenticated
    # preparation from an eligible saved verdict without any producer binding.
    record.portal_handoff = {**record.portal_handoff, "status": "eligible", "prepared_at": None}
    session.commit()
    session.expire_all()
    before = deepcopy(record.portal_handoff)
    verdict = deepcopy(record.evaluation_record)
    revision, trip_revision = record.updated_at, trip.updated_at
    public_before = get_workspace_proposal_payload(session, user=user, trip_id=trip_id)
    monkeypatch.setenv("TRIP_PLANNER_ENV", "production")
    identity = PortalOwnerIdentity("oidc:tenant-a", "traveler-a", "Bearer " + uuid4().hex)
    resolved_users, requests, closed_bodies = [], [], []

    def resolve_owner(user_id):
        resolved_users.append(user_id)
        return identity

    client = OwnerPortalReceiptClient(resolve_owner)

    def refused_preparation(outgoing, *, timeout):
        requests.append(outgoing)
        assert timeout == 15
        assert outgoing.full_url == "https://tpp.example/api/planner/portal-handoffs"
        assert outgoing.get_method() == "POST"
        assert outgoing.get_header("Authorization") == identity.authorization
        body = json.loads(outgoing.data)
        assert body["answers"] == original["fields"]
        assert body["snapshot_version"] == before["source_snapshot_hash"]
        assert (
            body["handoff_id"]
            == "planner:"
            + sha256(f"{trip_id}:{before['source_snapshot_hash']}".encode()).hexdigest()
        )
        assert "destination_zip" not in body["answers"]
        if producer_status is None:
            raise error.URLError("Private transport diagnostic")
        private_body = io.BytesIO(b"Private producer validation diagnostic")
        closed_bodies.append(private_body)
        raise error.HTTPError(outgoing.full_url, producer_status, "Draft refused", {}, private_body)

    # Keep the production HTTP client, serialization and error translation.
    # Only replace the network boundary; this does not prove producer acceptance.
    monkeypatch.setattr(client._opener, "open", refused_preparation)
    app = create_app(portal_receipt_client=client)
    app.dependency_overrides[require_authenticated_user] = lambda: user
    app.dependency_overrides[get_db_session] = lambda: session
    with TestClient(app) as browser:
        rejected = browser.post(f"/api/workspace/{trip_id}/proposal/handoff", json={})

    assert rejected.status_code == expected_status
    assert set(rejected.json()) == {"detail"}
    assert "Private" not in rejected.text
    assert user.display_name not in rejected.text
    assert identity.authorization not in rejected.text
    assert resolved_users == [user.user_id]
    # No browser-session POST or receipt read may follow a refusal.
    assert len(requests) == 1
    assert all(body.closed for body in closed_bodies)
    session.expire_all()
    assert record.portal_handoff == before
    assert record.evaluation_record == verdict
    assert record.updated_at == revision
    assert trip.updated_at == trip_revision
    assert get_workspace_proposal_payload(session, user=user, trip_id=trip_id) == public_before


@pytest.mark.parametrize("decision", ["approved", "rejected", "changes_requested"])
@pytest.mark.parametrize("restart", [False, True], ids=["same-app", "restarted-app"])
def test_real_owner_client_prepares_and_returns_correlated_status_through_live_session(
    saved_portal_handoff, monkeypatch, decision, restart
):
    """Exercise consumer HTTP serialization; synthetic replies are not producer acceptance."""
    session, user, trip_id, original = saved_portal_handoff
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    snapshot = deepcopy(record.portal_handoff["source_snapshot"])
    source_hash = record.portal_handoff["source_snapshot_hash"]
    browser_session, _ = create_session_for_user(
        session, user=session.get(UserAccount, user.user_id)
    )
    monkeypatch.setenv("TRIP_PLANNER_ENV", "production")
    monkeypatch.setenv("TPP_PORTAL_BASE_URL", "https://traveler-portal.example:8443")
    monkeypatch.setenv("TPP_BASE_URL", "https://policy-api.example")
    identity = PortalOwnerIdentity("oidc:tenant-a", "traveler-a", "Bearer " + uuid4().hex)
    resolved_users, requests, capabilities = [], [], []
    handoff_id = "planner:" + sha256(f"{trip_id}:{source_hash}".encode()).hexdigest()
    receipt = {
        "handoff_id": handoff_id,
        "snapshot_version": source_hash,
        "snapshot_sha256": sha256(json.dumps(original["fields"]).encode()).hexdigest(),
        "draft_id": "draft-1",
        "contract_version": "portal-receipt/v1",
        "state": "prepared",
        "prepared_at": "2026-10-10T12:00:00Z",
        "observed_at": "2026-10-10T12:30:00Z",
        "request_id": None,
        "execution_id": None,
        "review_id": None,
        "submitted_at": None,
        "decision": None,
        "decision_at": None,
    }

    def resolve_owner(user_id):
        resolved_users.append(user_id)
        return identity

    client = OwnerPortalReceiptClient(resolve_owner)

    @contextmanager
    def exchange(outgoing, *, timeout):
        parsed = urlsplit(outgoing.full_url)
        assert parsed.scheme == "https" and parsed.netloc == "traveler-portal.example:8443"
        assert outgoing.get_header("Authorization") == identity.authorization
        assert timeout == 15
        method = outgoing.get_method()
        requests.append((method, parsed.path))
        base_path = "/api/planner/portal-handoffs"
        bound_path = f"{base_path}/{quote(handoff_id, safe='')}"
        if parsed.path == base_path:
            assert method == "POST" and not parsed.query
            assert json.loads(outgoing.data) == {
                "handoff_id": handoff_id,
                "snapshot_version": source_hash,
                "answers": original["fields"],
            }
            assert outgoing.get_header("Content-type") == "application/json; charset=utf-8"
            payload = receipt
        else:
            assert parse_qs(parsed.query) == {"snapshot_version": [source_hash]}
            if parsed.path == f"{bound_path}/browser-session":
                assert method == "POST" and outgoing.data == b""
                capabilities.append(uuid4().hex)
                payload = {"draft_id": receipt["draft_id"], "handoff_token": capabilities[-1]}
            else:
                assert parsed.path == bound_path and method == "GET" and outgoing.data is None
                payload = receipt
        with io.BytesIO(json.dumps(payload).encode()) as response:
            response.status = 200
            yield response

    # Keep the actual owner client, route dependencies, session authentication,
    # persistence and receipt validators. Replace only the producer network boundary.
    monkeypatch.setattr(client._opener, "open", exchange)
    app = create_app(portal_receipt_client=client)
    assert not app.dependency_overrides
    path = f"/api/workspace/{trip_id}/proposal/handoff"
    with ExitStack() as browsers:
        browser = browsers.enter_context(TestClient(app))
        browser.cookies.set(SESSION_COOKIE_NAME, browser_session)
        prepared = browser.post(path, json={})
        assert prepared.status_code == 200
        form = prepared.json()
        assert form["action_url"] == "https://traveler-portal.example:8443/portal/handoff/receipt"
        assert form["method"] == "POST" and form["fields"] == {"handoff_token": capabilities[0]}
        assert prepared.headers["cache-control"] == "no-store"
        assert form["handoff"]["manager_submission_status"] == "unknown"
        assert form["handoff"]["manager_decision"] is None

        if restart:
            proposal_path = path.removesuffix("/handoff")
            before_restart = browser.get(proposal_path).json()
            browsers.close()
            session.close()
            reset_database_state()
            # Recreate both app and transport: the producer binding and local
            # session must come from disk, not an old dependency or ORM cache.
            client = OwnerPortalReceiptClient(resolve_owner)
            monkeypatch.setattr(client._opener, "open", exchange)
            restarted_app = create_app(portal_receipt_client=client)
            assert not restarted_app.dependency_overrides
            browser = browsers.enter_context(TestClient(restarted_app))
            browser.cookies.set(SESSION_COOKIE_NAME, browser_session)
            assert browser.get(proposal_path).json() == before_restart
            assert len(requests) == 2

        for state in ("submitted", "pending_review", "decision_recorded"):
            receipt.update(state=state, request_id="request-1", execution_id="execution-1")
            if state != "submitted":
                receipt.update(review_id="review-1", submitted_at="2026-10-10T12:10:00Z")
            if state == "decision_recorded":
                receipt.update(decision=decision, decision_at="2026-10-10T12:20:00Z")
            refreshed = browser.post(f"{path}/status", json={})
            assert refreshed.status_code == 200
            assert refreshed.headers["cache-control"] == "no-store"
            public = refreshed.json()["proposal_state"]["portal_handoff"]
            assert public["receipt_status"] == "current"
            assert public["manager_submission_status"] == state
            assert public["manager_decision"] == (
                decision if state == "decision_recorded" else None
            )
            assert public["source_snapshot_hash"] == source_hash
            assert not {"producer_owner", "producer_binding", "receipt", "source_snapshot"} & (
                public.keys()
            )
            assert identity.authorization not in refreshed.text
            assert all(capability not in refreshed.text for capability in capabilities)

        retried = browser.post(path, json={})
        assert retried.status_code == 200
        assert retried.json()["fields"] == {"handoff_token": capabilities[1]}
        assert retried.json()["handoff"]["manager_decision"] == decision
        assert retried.json()["handoff"]["prepared_at"] == form["handoff"]["prepared_at"]
        assert (
            browser.get(path.removesuffix("/handoff")).json()["proposal_state"]["portal_handoff"]
            == retried.json()["handoff"]
        )

    assert resolved_users == [user.user_id] * 5
    assert [method for method, _ in requests] == [
        "POST",
        "POST",
        "GET",
        "GET",
        "GET",
        "GET",
        "POST",
    ]
    with get_session_factory()() as reloaded_session:
        record = reloaded_session.get(PersistedProposalState, f"proposal-state:{trip_id}")
        assert record.portal_handoff["source_snapshot"] == snapshot
        assert record.portal_handoff["producer_owner"] == identity.owner_binding()
        assert record.portal_handoff["producer_binding"]["snapshot_version"] == source_hash
        assert record.portal_handoff["receipt"]["decision"] == decision
        assert all(capability not in str(record.portal_handoff) for capability in capabilities)
        assert identity.authorization not in str(record.portal_handoff)


@pytest.mark.parametrize("already_bound", [False, True], ids=["first-preparation", "bound-retry"])
@pytest.mark.parametrize("field", [None, "source_snapshot", "return_url", "destination_zip"])
def test_authenticated_preparation_validates_prefill_before_forwarding_to_producer(
    saved_portal_handoff, monkeypatch, already_bound, field
):
    session, _user, trip_id, original = saved_portal_handoff
    client = PreparationClient()
    if already_bound:
        prepare(saved_portal_handoff, client)
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    trip = session.get(PersistedTrip, trip_id)
    before = deepcopy(record.portal_handoff)
    revision, trip_revision = record.updated_at, trip.updated_at
    calls = (list(client.users), deepcopy(client.preparations), list(client.browser_bindings))
    # Simulate mapper drift: internal facts and traveler-completed answers must
    # be rejected even when the authenticated path posts answers server to server.
    invalid = {**original["fields"], field: "Unsupported prefill"} if field else {}
    with monkeypatch.context() as invalid_mapper:
        invalid_mapper.setattr(
            "trip_planner.app.services.proposal.build_portal_fields", lambda _: invalid
        )
        with pytest.raises(HTTPException) as rejected:
            prepare(saved_portal_handoff, client)
    assert rejected.value.status_code == 422
    assert "Unsupported prefill" not in rejected.value.detail
    assert (client.users, client.preparations, client.browser_bindings) == calls
    assert client.reads == 0
    session.expire_all()
    assert record.portal_handoff == before
    assert record.updated_at == revision
    assert trip.updated_at == trip_revision

    retried = prepare(saved_portal_handoff, client)
    assert retried["action_url"] == "https://tpp.example/portal/handoff/receipt"
    assert len(client.preparations) == 1
    assert client.preparations[0][2] == original["fields"]


@pytest.mark.parametrize(
    ("failure_stage", "status_code"), [("answers", 400), ("answers", 422), ("browser", 503)]
)
def test_failed_preparation_is_atomic_and_same_snapshot_retries_same_key(
    saved_portal_handoff, failure_stage, status_code
):
    session, _user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    before = deepcopy(record.portal_handoff)
    revision = record.updated_at
    if failure_stage == "answers":
        client.failure = PortalPreparationError(status_code)
    else:
        client.browser_failure = PortalPreparationError(status_code)
    with pytest.raises(HTTPException) as failure:
        prepare(saved_portal_handoff, client)
    assert failure.value.status_code == status_code
    session.expire_all()
    assert record.portal_handoff == before and record.updated_at == revision
    client.failure = client.browser_failure = None
    result = prepare(saved_portal_handoff, client)
    assert client.preparations[0] == client.preparations[1]
    assert result["handoff"]["manager_submission_status"] == "unknown"


@pytest.mark.parametrize("decision", ["approved", "rejected", "changes_requested"])
def test_authenticated_retry_preserves_actual_decision_without_creating_another_draft(
    saved_portal_handoff, decision
):
    session, user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    first = prepare(saved_portal_handoff, client)
    decide(client, decision)
    refresh_workspace_portal_receipt(session, user=user, trip_id=trip_id, client=client)
    result = prepare(saved_portal_handoff, client)
    assert len(client.preparations) == 1
    assert client.reads == 2
    assert result["handoff"]["prepared_at"] == first["handoff"]["prepared_at"]
    assert result["handoff"]["manager_decision"] == decision
    assert result["handoff"]["manager_submission_status"] == "decision_recorded"


@pytest.mark.parametrize("change", ["owner", "origin"])
def test_bound_retry_does_not_transport_to_another_owner_or_origin(
    saved_portal_handoff, monkeypatch, change
):
    session, user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    prepare(saved_portal_handoff, client)
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    before = deepcopy(record.portal_handoff)
    if change == "owner":
        client.identity = replace(client.identity, subject="another-owner")
    else:
        monkeypatch.setenv("TPP_PORTAL_BASE_URL", "https://another.example")
    with pytest.raises(HTTPException) as rejected:
        prepare(saved_portal_handoff, client)
    assert rejected.value.status_code == 403
    assert client.reads == 0 and len(client.browser_bindings) == 1
    assert record.portal_handoff == before
    refresh_workspace_portal_receipt(session, user=user, trip_id=trip_id, client=client)
    assert client.reads == 0
    assert record.portal_handoff["receipt_status"] == "unauthorized"


@pytest.mark.parametrize("change", ["price", "proposal", "cleared-verdict", "traveler-name"])
def test_slow_preparation_cannot_overwrite_a_concurrent_edit(
    saved_portal_handoff, monkeypatch, change
):
    session, user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    before = deepcopy(record.portal_handoff)
    original_browser_session = client.create_browser_session

    def edit_during_request(**kwargs):
        with get_session_factory()() as other:
            if change == "price":
                price = other.get(PersistedTripPrice, f"trip-price:{trip_id}:transport")
                price.amount += 1
            elif change == "traveler-name":
                account = other.get(UserAccount, user.user_id)
                account.display_name = "Renamed during authenticated preparation"
            elif change == "cleared-verdict":
                assert (
                    update_trip(
                        other,
                        user=user,
                        trip_id=trip_id,
                        changes={"summary": "Changed during authenticated preparation"},
                    )
                    is not None
                )
            else:
                proposal = other.get(PersistedProposalState, record.proposal_state_id)
                proposal.portal_handoff = {**proposal.portal_handoff, "newer_write": True}
            other.commit()
        return original_browser_session(**kwargs)

    monkeypatch.setattr(client, "create_browser_session", edit_during_request)
    with pytest.raises(HTTPException) as rejected:
        prepare(saved_portal_handoff, client)
    assert rejected.value.status_code == 409
    session.expire_all()
    if change == "cleared-verdict":
        assert session.query(PersistedProposalState).filter_by(trip_id=trip_id).count() == 0
        trip = session.get(PersistedTrip, trip_id)
        assert trip.summary == "Changed during authenticated preparation"
        assert (
            get_workspace_proposal_payload(session, user=user, trip_id=trip_id)["proposal_state"]
            is None
        )
        # A producer capability for the removed verdict must never become a
        # saved browser handoff, including when the traveler retries.
        with pytest.raises(HTTPException) as retry:
            prepare(saved_portal_handoff, client)
        assert retry.value.status_code == 409
        assert len(client.preparations) == 1
        assert len(client.browser_bindings) == 1
        return
    assert record.portal_handoff == (
        {**before, "newer_write": True} if change == "proposal" else before
    )
    assert "producer_binding" not in record.portal_handoff


@pytest.mark.parametrize("invalid", ["foreign-draft", "invalid-copy"])
def test_invalid_capability_cannot_establish_a_preparation(
    saved_portal_handoff, monkeypatch, invalid
):
    session, _user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    before = deepcopy(record.portal_handoff)
    capability = PortalBrowserSession(draft_id="draft-1", handoff_token=client.capability)
    capability = capability.model_copy(
        update=(
            {"draft_id": "another-draft"} if invalid == "foreign-draft" else {"draft_id": "bad/id"}
        )
    )
    monkeypatch.setattr(client, "create_browser_session", lambda **kwargs: capability)
    with pytest.raises(HTTPException) as rejected:
        prepare(saved_portal_handoff, client)
    assert rejected.value.status_code == 502
    assert client.capability not in rejected.value.detail
    session.expire_all()
    assert record.portal_handoff == before


def test_producer_version_must_match_saved_policy_snapshot(saved_portal_handoff):
    session, _user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    prepare(saved_portal_handoff, client)
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    record.portal_handoff = {
        **record.portal_handoff,
        "producer_binding": {
            **record.portal_handoff["producer_binding"],
            "snapshot_version": "other",
        },
    }
    session.commit()
    with pytest.raises(HTTPException) as rejected:
        prepare(saved_portal_handoff, client)
    assert rejected.value.status_code == 409
    assert client.reads == 0 and len(client.browser_bindings) == 1


@pytest.mark.parametrize("rebinding", ["submission", "evaluation"])
def test_new_policy_snapshot_retains_private_producer_history(saved_portal_handoff, rebinding):
    session, user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    prepare(saved_portal_handoff, client)
    decide(client, "changes_requested")
    refresh_workspace_portal_receipt(session, user=user, trip_id=trip_id, client=client)
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    before = deepcopy(record.portal_handoff)
    if rebinding == "submission":
        _bind_portal_handoff_snapshot(
            record=record,
            trip_record=session.get(PersistedTrip, trip_id),
            user=user,
            trip_prices=session.query(PersistedTripPrice).all(),
            status="awaiting_evaluation",
        )
    else:
        result = deepcopy(record.evaluation_record)
        result["evaluation_result"]["evaluation_id"] = "fresh-policy-check"
        record.evaluation_record = result
        _bind_portal_handoff_evaluation_snapshot(
            record=record, current_snapshot=deepcopy(before["source_snapshot"])
        )
    session.commit()
    assert record.portal_handoff["producer_history"] == [before]
    assert "producer_binding" not in record.portal_handoff
    assert record.portal_handoff["manager_decision"] is None
    public = get_workspace_proposal_payload(session, user=user, trip_id=trip_id)
    assert "producer_history" not in public["proposal_state"]["portal_handoff"]


@pytest.mark.parametrize("decision", ["approved", "rejected", "changes_requested"])
def test_fresh_policy_result_cannot_downgrade_an_authenticated_handoff(
    saved_portal_handoff, decision
):
    session, user, trip_id, _ = saved_portal_handoff
    client = PreparationClient()
    prepare(saved_portal_handoff, client)
    decide(client, decision)
    refresh_workspace_portal_receipt(session, user=user, trip_id=trip_id, client=client)
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    previous = deepcopy(record.portal_handoff)
    evaluation = deepcopy(record.evaluation_record)
    changed_result = {
        **evaluation["evaluation_result"],
        "evaluation_id": "fresh-policy-check",
    }
    request = {
        "operation": "fetch_evaluation_result",
        "request_id": evaluation["request_id"],
        "correlation_id": evaluation["correlation_id"],
        "transport_pattern": evaluation["transport_pattern"],
        "organization_id": record.organization_id,
        "trip_id": trip_id,
        "proposal_id": record.proposal_id,
        "payload": evaluation["request_payload"],
    }
    refreshed = save_workspace_proposal_evaluation(
        session,
        user=user,
        trip_id=trip_id,
        request_payload=request,
        response_payload={
            **request,
            "execution_status": evaluation["execution_status"],
            "result_payload": {
                **evaluation["response_payload"],
                "evaluation_result": changed_result,
            },
        },
        proposal_version=record.proposal_version,
        scenario_id=record.scenario_id,
    )
    metadata = refreshed["proposal_state"]["portal_handoff"]
    assert metadata["status"] == "eligible"
    assert metadata["source_snapshot_hash"] != previous["source_snapshot_hash"]
    assert metadata["manager_decision"] is None
    before = deepcopy(record.portal_handoff)
    revision = record.updated_at
    trip = session.get(PersistedTrip, trip_id)
    trip_updated_at = trip.updated_at

    # Losing the trusted owner client after a fresh check must not silently
    # replace the authenticated receipt path with an uncorrelated browser form.
    with pytest.raises(HTTPException) as rejected:
        prepare(saved_portal_handoff, None)
    assert rejected.value.status_code == 409
    session.expire_all()
    assert record.portal_handoff == before
    assert record.updated_at == revision
    assert trip.updated_at == trip_updated_at

    # Restoring the client prepares the new version and retains the old decision
    # privately; that decision is never treated as approval of the fresh check.
    result = prepare(saved_portal_handoff, client)
    assert len(client.preparations) == 2
    assert client.preparations[0][0] != client.preparations[1][0]
    assert client.preparations[1][1] == metadata["source_snapshot_hash"]
    assert result["action_url"] == "https://tpp.example/portal/handoff/receipt"
    assert result["fields"] == {"handoff_token": client.capability}
    assert result["handoff"]["manager_submission_status"] == "unknown"
    assert result["handoff"]["manager_decision"] is None
    assert record.portal_handoff["producer_history"] == [previous]
    assert record.portal_handoff["producer_binding"]["snapshot_version"] == (
        metadata["source_snapshot_hash"]
    )
    assert "producer_history" not in result["handoff"]
    assert "source_snapshot" not in result["handoff"]
    assert client.capability not in str(record.portal_handoff)
    assert (
        get_workspace_proposal_payload(session, user=user, trip_id=trip_id)["proposal_state"][
            "portal_handoff"
        ]
        == result["handoff"]
    )


def test_owner_portal_preparation_rejects_handoff_when_policy_changes_during_producer_request(
    saved_portal_handoff,
):
    from trip_planner.app.services.proposal import policy_context_evidence
    from trip_planner.persistence.models.policy import PersistedPolicyState

    session, user, trip_id, _ = saved_portal_handoff
    record = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    assert record is not None
    policy_record = PersistedPolicyState(
        policy_state_id=f"policy-state:{trip_id}",
        trip_id=trip_id,
        user_id=user.user_id,
        owner_profile_id=record.owner_profile_id,
        source_kind="tpp_sync",
        source_request_id="req-policy-a",
        source_correlation_id="corr-policy-a",
        policy_id="policy-standard-2026-02",
        organization_id=record.organization_id,
        policy_version="2026.02",
        sync_status="current",
        imported_at="2026-02-16T11:50:00Z",
        constraint_set={
            "policy_id": "policy-standard-2026-02",
            "organization_id": record.organization_id,
            "policy_version": "2026.02",
            "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 5000},
        },
        organization_context={"policy_status": "pass"},
        freshness={"status": "current"},
        raw_payload={},
        tags=[],
        notes=[],
    )
    session.add(policy_record)
    updated_payload = deepcopy(record.proposal_payload)
    updated_payload["policy_context"] = policy_context_evidence(policy_record)
    record.proposal_payload = updated_payload
    trip = session.get(PersistedTrip, trip_id)
    assert trip is not None
    trip_prices = session.query(PersistedTripPrice).filter_by(trip_id=trip_id).all()
    _bind_portal_handoff_snapshot(
        record=record,
        trip_record=trip,
        user=user,
        trip_prices=trip_prices,
        status="eligible",
    )
    session.commit()

    before = deepcopy(record.portal_handoff)

    class PolicyMutatingPreparationClient(PreparationClient):
        def prepare_handoff(self, *, identity, handoff_id, snapshot_version, answers):
            result = super().prepare_handoff(
                identity=identity,
                handoff_id=handoff_id,
                snapshot_version=snapshot_version,
                answers=answers,
            )
            # Simulate a policy revision committing while the producer request is in flight.
            with get_session_factory()() as other_session:
                concurrent_policy = other_session.get(
                    PersistedPolicyState, f"policy-state:{trip_id}"
                )
                assert concurrent_policy is not None
                concurrent_policy.policy_version = "2026.03"
                concurrent_policy.constraint_set = {
                    **concurrent_policy.constraint_set,
                    "policy_version": "2026.03",
                    "budget_rules": {"rule_id": "BUD-001", "max_trip_total_usd": 900},
                }
                other_session.commit()
            return result

    client = PolicyMutatingPreparationClient()
    with pytest.raises(HTTPException) as rejected:
        prepare(saved_portal_handoff, client)
    assert rejected.value.status_code == 409
    assert len(client.preparations) == 1
    session.expire_all()
    persisted = session.get(PersistedProposalState, f"proposal-state:{trip_id}")
    assert persisted is not None
    assert persisted.portal_handoff == before
