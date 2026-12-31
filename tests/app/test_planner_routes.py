import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.app.test_active_saved_scenario import (
    _prepare_trip_with_saved_ideas,
    _set_active_saved_scenario,
)
from trip_planner.app.main import create_app
from trip_planner.app.services.auth import AuthenticatedUser
from trip_planner.app.services.planner import (
    set_intent_classifier_factory_for_tests,
    set_planner_chat_model_factory_for_tests,
    set_planner_prompt_redactor_for_tests,
)
from trip_planner.app.services.planner_tools import (
    execute_planner_tool_call,
    list_planner_tools,
)
from trip_planner.persistence.db import get_session_factory, reset_database_state
from trip_planner.persistence.models.account import UserAccount
from trip_planner.persistence.models.activity import (
    PersistedActivityLogEvent,
    PersistedPlannerAction,
)
from trip_planner.persistence.models.planner_memory import (
    PersistedPlannerCheckpoint,
    PersistedPlannerMemoryArtifact,
)
from trip_planner.persistence.models.scenario import PersistedSavedScenario
from trip_planner.persistence.models.session import PersistedPlanningSessionState
from trip_planner.sources import CONFIDENCE_LABELS


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TRIP_PLANNER_DATABASE_URL", f"sqlite:///{tmp_path / 'planner.db'}")
    monkeypatch.delenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", raising=False)
    monkeypatch.delenv("TRIP_PLANNER_PLANNER_PROVIDER", raising=False)
    monkeypatch.delenv("TRIP_PLANNER_PLANNER_MODEL", raising=False)
    monkeypatch.delenv("TRIP_PLANNER_DATA_ZONE", raising=False)
    monkeypatch.delenv("TRIP_PLANNER_OPENAI_AUTHORIZED_ENDPOINT", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_PROJECT", raising=False)
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    monkeypatch.delenv("LANGCHAIN_TRACING_V2", raising=False)
    monkeypatch.delenv("TRIP_PLANNER_LANGSMITH_FLEET_PATH", raising=False)
    set_intent_classifier_factory_for_tests(None)
    set_planner_chat_model_factory_for_tests(None)
    set_planner_prompt_redactor_for_tests(None)
    reset_database_state()
    app = create_app()

    with TestClient(app) as test_client:
        signup = test_client.post(
            "/api/auth/signup",
            json={
                "email": "planner@example.com",
                "password": "password123",
                "display_name": "Planner Owner",
            },
        )
        assert signup.status_code == 201
        yield test_client

    set_intent_classifier_factory_for_tests(None)
    set_planner_chat_model_factory_for_tests(None)
    set_planner_prompt_redactor_for_tests(None)
    reset_database_state()


class FakePlannerChatModel:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.requests: list[dict[str, Any]] = []

    def invoke(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(payload)
        return self.response


def _planner_model_request(fake_model: FakePlannerChatModel) -> dict[str, Any]:
    for request in fake_model.requests:
        if "available_tools" in request:
            return request
    raise AssertionError("Planner model request was not captured")


class FailingPlannerChatModel:
    def invoke(self, payload: dict[str, Any]) -> dict[str, Any]:
        del payload
        raise RuntimeError("provider timeout")


def _create_trip(client: TestClient) -> str:
    response = client.post(
        "/api/trips",
        json={
            "title": "Planner API kickoff",
            "summary": "Need a persisted planner session.",
            "mode": "leisure",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
                "traveler_party": {
                    "kind": "solo",
                    "traveler_count": 1,
                    "notes": "Planner API test",
                },
            },
        },
    )
    assert response.status_code == 201
    return response.json()["trip"]["trip_id"]


def _create_business_trip(client: TestClient) -> str:
    response = client.post(
        "/api/trips",
        json={
            "title": "Planner API business kickoff",
            "summary": "Need policy and proposal-backed planner context.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-05-04",
                "end_date": "2026-05-06",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
                "traveler_party": {
                    "kind": "solo",
                    "traveler_count": 1,
                    "notes": "Planner business API test",
                },
            },
        },
    )
    assert response.status_code == 201
    return response.json()["trip"]["trip_id"]


def test_planner_session_endpoint_bootstraps_trip_scoped_session(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    response = client.get(f"/api/planner/{trip_id}/session")

    assert response.status_code == 200
    payload = response.json()
    assert payload["trip_id"] == trip_id
    assert payload["session_state_id"] == f"session:{trip_id}"
    assert payload["conversation_id"] == f"planner-conversation:{trip_id}"
    assert payload["session"]["trip_id"] == trip_id
    assert payload["planner_panel_state"]["trip"]["trip_id"] == trip_id
    assert payload["planner_memory"]["current_checkpoint_id"] is None
    assert payload["runtime"]["mode"] == "fallback"
    assert payload["runtime"]["fallback_reason"] == "planner_model_not_configured"
    assert payload["available_tools"]
    assert payload["available_tools"][0]["tool_name"] == "read_workspace_state"
    assert payload["messages"] == []

    with get_session_factory()() as db_session:
        persisted = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
        assert persisted is not None
        assert persisted.trip_id == trip_id


def test_planner_session_treats_blank_model_key_as_unconfigured(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "gpt-test")
    monkeypatch.setenv("OPENAI_API_KEY", "   ")

    response = client.get(f"/api/planner/{trip_id}/session")

    assert response.status_code == 200
    runtime = response.json()["runtime"]
    assert runtime["mode"] == "fallback"
    assert runtime["fallback_reason"] == "openai_api_key_missing"


def test_planner_session_reports_model_runtime_when_configured(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")

    response = client.get(f"/api/planner/{trip_id}/session")

    assert response.status_code == 200
    runtime = response.json()["runtime"]
    assert runtime["mode"] == "model"
    assert runtime["provider"] == "openai"
    assert runtime["model"] == "fake-planner-model"


def test_proprietary_zone_blocks_openai_without_authorized_endpoint(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    monkeypatch.setenv("TRIP_PLANNER_DATA_ZONE", "proprietary")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")

    response = client.get(f"/api/planner/{trip_id}/session")

    assert response.status_code == 200
    runtime = response.json()["runtime"]
    assert runtime["mode"] == "fallback"
    assert runtime["data_zone"] == "proprietary"
    assert runtime["llm_status"] == "blocked"
    assert runtime["fallback_reason"] == "proprietary_zone_llm_blocked"

    monkeypatch.setenv("TRIP_PLANNER_OPENAI_AUTHORIZED_ENDPOINT", "0")
    still_blocked_response = client.get(f"/api/planner/{trip_id}/session")
    assert still_blocked_response.status_code == 200
    still_blocked_runtime = still_blocked_response.json()["runtime"]
    assert still_blocked_runtime["mode"] == "fallback"
    assert still_blocked_runtime["llm_status"] == "blocked"

    monkeypatch.setenv("TRIP_PLANNER_OPENAI_AUTHORIZED_ENDPOINT", "1")
    authorized_response = client.get(f"/api/planner/{trip_id}/session")

    assert authorized_response.status_code == 200
    authorized_runtime = authorized_response.json()["runtime"]
    assert authorized_runtime["mode"] == "model"
    assert authorized_runtime["provider"] == "openai"
    assert authorized_runtime["llm_status"] == "authorized"


def test_openai_planner_payload_uses_redaction_hook(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    fake_model = FakePlannerChatModel(
        {"content": "The redacted prompt is safe to send.", "tool_calls": []}
    )
    redacted_payloads: list[dict[str, Any]] = []

    def redactor(payload: dict[str, Any]) -> dict[str, Any]:
        redacted = dict(payload)
        redacted["message"] = "[redacted traveler prompt]"
        redacted_payloads.append(redacted)
        return redacted

    monkeypatch.setenv("TRIP_PLANNER_DATA_ZONE", "proprietary")
    monkeypatch.setenv("TRIP_PLANNER_OPENAI_AUTHORIZED_ENDPOINT", "1")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    set_planner_chat_model_factory_for_tests(lambda _: fake_model)
    set_planner_prompt_redactor_for_tests(redactor)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "My traveler note contains sensitive account context."},
    )

    assert response.status_code == 200
    assert redacted_payloads
    planner_request = _planner_model_request(fake_model)
    assert planner_request["message"] == "[redacted traveler prompt]"
    assert planner_request["data_zone"] == "proprietary"
    assert "sensitive account context" not in json.dumps(planner_request)


def test_planner_turn_persists_user_and_planner_messages(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Help me decide what the planner should do next."},
    )

    assert response.status_code == 200
    payload = response.json()
    assert [message["role"] for message in payload["messages"]] == ["user", "planner"]
    assert "Help me decide" in payload["messages"][0]["content"]
    assert "fallback" not in payload["messages"][1]["content"].lower()
    assert payload["messages"][1]["turn_metadata"]["plan_maturity"] == "partial_plan"
    planner_blocks = payload["messages"][1]["structured_blocks"]
    planner_block_kinds = {block["kind"] for block in planner_blocks}
    assert {
        "visible_sections",
        "summary",
        "question",
        "assumption",
        "diagnostic",
    }.issubset(planner_block_kinds)
    assert (
        next(block for block in planner_blocks if block["kind"] == "diagnostic")["hidden"] is True
    )
    assert payload["messages"][1]["refs"]
    assert payload["planner_panel_state"]["trip"]["trip_id"] == trip_id
    assert payload["planner_memory"]["current_checkpoint_id"].startswith("planner-chk:")
    assert payload["planner_memory"]["artifacts"][0]["title"] == "Planner checkpoint 1"
    checkpoint_payload = payload["planner_memory"]["checkpoints"][0]["metadata_payload"]
    assert checkpoint_payload["plan_maturity"] == "partial_plan"
    assert checkpoint_payload["task_class"] == "first_turn_triage"

    with get_session_factory()() as db_session:
        stored = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.asc())
        ).all()
        assert [item.action_type for item in stored] == [
            "planner_user_turn",
            "planner_response",
        ]
        assert stored[-1].payload["turn_metadata"]["task_class"] == "first_turn_triage"
        activity_events = db_session.scalars(
            select(PersistedActivityLogEvent)
            .where(PersistedActivityLogEvent.trip_id == trip_id)
            .order_by(PersistedActivityLogEvent.occurred_at.asc())
        ).all()
        assert [item.event_kind for item in activity_events] == [
            "planner_message",
            "planner_message",
        ]
        assert [item.actor for item in activity_events] == ["traveler", "planner"]
        checkpoint_id = payload["planner_memory"]["current_checkpoint_id"]
        checkpoint = db_session.get(PersistedPlannerCheckpoint, checkpoint_id)
        assert checkpoint is not None
        assert len(checkpoint_id) <= 96
        assert checkpoint.metadata_payload["plan_maturity"] == "partial_plan"
        assert checkpoint.metadata_payload["task_class"] == "first_turn_triage"
        artifact = db_session.get(
            PersistedPlannerMemoryArtifact,
            payload["planner_memory"]["artifacts"][0]["memory_artifact_id"],
        )
        assert artifact is not None
        assert artifact.memory_artifact_id.startswith("planner-mem:")
        assert artifact.checkpoint_id == checkpoint.checkpoint_id
        assert "partial_plan" not in artifact.detail
        assert "first_turn_triage" not in artifact.detail


def test_planner_turn_emits_decision_block_for_pending_decisions(
    client: TestClient,
) -> None:
    trip_id = _create_business_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Help me choose the approval path before booking."},
    )

    assert response.status_code == 200
    planner_blocks = response.json()["messages"][-1]["structured_blocks"]
    decision_block = next(block for block in planner_blocks if block["kind"] == "decision")
    assert decision_block["title"] == "Open decisions"
    decision_ids = decision_block["metadata"]["decision_ids"]
    assert decision_ids
    assert all(isinstance(decision_id, str) and decision_id for decision_id in decision_ids)


def test_planner_turn_summarizes_scattered_traveler_input(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": (
                "We're considering Sweden and Norway in August for 12 days. "
                "Budget matters and we prefer scenic trains, low transfer days, and food markets. "
                "Maybe Bergen, but I'm not sure. "
                "Also remind me to check passport renewal later."
            )
        },
    )

    assert response.status_code == 200
    user_message = response.json()["messages"][0]
    summary_block = user_message["structured_blocks"][0]
    assert summary_block["kind"] == "traveler_input_summary"
    assert "Traveler input summary" == summary_block["title"]
    assert any("Destinations:" in item for item in summary_block["items"])
    assert any("Timing:" in item for item in summary_block["items"])
    assert any("Constraints:" in item for item in summary_block["items"])
    assert any("Preferences:" in item for item in summary_block["items"])
    assert any("Open questions:" in item for item in summary_block["items"])
    assert any("Notes to remember:" in item for item in summary_block["items"])
    assert "Sweden" in summary_block["metadata"]["destinations"]
    assert "Norway" in summary_block["metadata"]["destinations"]
    assert "Bergen" in summary_block["metadata"]["destinations"]
    assert "Maybe Bergen" not in summary_block["metadata"]["destinations"]
    assert "Not" not in summary_block["metadata"]["destinations"]
    assert "august" in summary_block["metadata"]["dates"]


@pytest.mark.parametrize(
    ("message", "expected_maturity", "expected_task"),
    [
        (
            "We want five days in Kyoto in May with a moderate budget and low-transfer hotels.",
            "coherent_plan",
            "planning_synthesis",
        ),
        (
            "We have June dates and a hotel budget but no destination yet.",
            "partial_plan",
            "first_turn_triage",
        ),
        (
            "Maybe Japan with good food",
            "partial_plan",
            "first_turn_triage",
        ),
        (
            "Plan a trip",
            "open_ended",
            "first_turn_triage",
        ),
        (
            (
                "Compare options for a business trip with approval, budget, hotel, train, "
                "walking, family, food, transfer, and accessibility constraints?"
            ),
            "overloaded_constraints",
            "planning_synthesis",
        ),
    ],
)
def test_planner_turn_records_adaptive_triage_metadata(
    client: TestClient,
    message: str,
    expected_maturity: str,
    expected_task: str,
) -> None:
    trip_id = _create_trip(client)

    response = client.post(f"/api/planner/{trip_id}/turns", json={"message": message})

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    metadata = planner_reply["turn_metadata"]
    assert metadata["plan_maturity"] == expected_maturity
    assert metadata["task_class"] == expected_task
    assert metadata["visible_response_blocks"]
    assert metadata["debug_routing_details"]["runtime_mode"] == "fallback"
    structured_kinds = {block["kind"] for block in planner_reply["structured_blocks"]}
    assert "summary" in structured_kinds
    assert "diagnostic" in structured_kinds
    assert "visible_sections" in structured_kinds
    assert (
        next(
            block for block in planner_reply["structured_blocks"] if block["kind"] == "diagnostic"
        )["hidden"]
        is True
    )
    visible_content = planner_reply["content"].lower()
    assert "model routing" not in visible_content
    assert "provider" not in visible_content
    assert "fallback" not in visible_content


def test_planner_turn_records_effort_class_and_provider_state_on_fallback(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "We want five days in Kyoto in May with a moderate budget."},
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    metadata = planner_reply["turn_metadata"]
    # Task class is unchanged (planning_synthesis); effort class is added; provider
    # state and fallback_reason are recorded alongside without leaking into traveler copy.
    assert metadata["task_class"] == "planning_synthesis"
    assert metadata["effort_class"] == "deep"
    assert metadata["base_effort_class"] == "deep"
    assert metadata["provider_state"] == "fallback"
    assert metadata["fallback_reason"] == "planner_model_not_configured"
    assert metadata["selected_planning_mode"] == "collaborative"
    assert metadata["debug_routing_details"]["routing_reasoning"]
    visible_content = planner_reply["content"].lower()
    assert "effort" not in visible_content
    assert "deep" not in visible_content
    assert "fast" not in visible_content


def test_quick_acknowledgement_routes_to_fast_path(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Thanks!"},
    )

    assert response.status_code == 200
    metadata = response.json()["messages"][-1]["turn_metadata"]
    assert metadata["task_class"] == "quick_acknowledgement"
    assert metadata["effort_class"] == "fast"


def test_note_capture_message_routes_to_fast_path(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Remember this for later: passport expiration is in March"},
    )

    assert response.status_code == 200
    metadata = response.json()["messages"][-1]["turn_metadata"]
    assert metadata["task_class"] == "note_capture"
    assert metadata["effort_class"] == "fast"


def test_focus_switch_message_routes_to_fast_path(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Let's switch to lodging for now"},
    )

    assert response.status_code == 200
    metadata = response.json()["messages"][-1]["turn_metadata"]
    assert metadata["task_class"] == "focus_switch"
    assert metadata["effort_class"] == "fast"


def test_delegated_planning_mode_biases_standard_band_to_deep(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    mode_response = client.put(
        f"/api/workspace/{trip_id}/planning-mode",
        json={"planning_mode": "delegated"},
    )
    assert mode_response.status_code == 200, mode_response.text

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Maybe Japan with good food"},
    )

    assert response.status_code == 200
    metadata = response.json()["messages"][-1]["turn_metadata"]
    # Base task class is first_turn_triage (standard band); delegated mode bumps
    # it to deep without changing the task class itself.
    assert metadata["task_class"] == "first_turn_triage"
    assert metadata["base_effort_class"] == "standard"
    assert metadata["effort_class"] == "deep"
    assert metadata["selected_planning_mode"] == "delegated"


def test_delegated_planning_mode_does_not_override_fast_task(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    mode_response = client.put(
        f"/api/workspace/{trip_id}/planning-mode",
        json={"planning_mode": "delegated"},
    )
    assert mode_response.status_code == 200, mode_response.text

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "thanks"},
    )

    assert response.status_code == 200
    metadata = response.json()["messages"][-1]["turn_metadata"]
    # Quick acknowledgement is a fast-pinned task; delegated mode must not override it.
    assert metadata["task_class"] == "quick_acknowledgement"
    assert metadata["effort_class"] == "fast"


def test_planner_turn_partial_reply_does_not_echo_internal_user_terms(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Could the provider model fallback explain a trip idea?"},
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    visible_content = planner_reply["content"].lower()
    assert planner_reply["turn_metadata"]["plan_maturity"] == "partial_plan"
    assert "provider" not in visible_content
    assert "model" not in visible_content
    assert "fallback" not in visible_content


def test_planner_turn_uses_configured_model_and_persists_requested_tool_trace(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    fake_model = FakePlannerChatModel(
        {
            "content": "I need to compare the current workspace state before recommending next steps.",
            "tool_calls": [{"tool_name": "read_workspace_state", "arguments": {}}],
        }
    )
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    set_planner_chat_model_factory_for_tests(lambda _: fake_model)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Compare my options and tell me what to revise."},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["runtime"]["mode"] == "model"
    assert payload["runtime"]["model"] == "fake-planner-model"
    planner_reply = payload["messages"][-1]
    assert planner_reply["content"].startswith("I need to compare")
    assert planner_reply["tool_calls"][0]["tool_name"] == "read_workspace_state"
    assert planner_reply["tool_calls"][0]["status"] == "completed"
    completed_tool_names = {
        item["tool_name"] for item in planner_reply["tool_calls"] if item["status"] == "completed"
    }
    assert completed_tool_names == {
        "read_workspace_state",
        "refresh_inventory",
        "refresh_scenarios",
        "read_budget_state",
        "read_policy_state",
        "read_proposal_state",
    }
    planner_request = _planner_model_request(fake_model)
    assert planner_request["available_tools"][0]["tool_name"] == "read_workspace_state"
    runtime_context = planner_request["runtime_context"]
    assert isinstance(runtime_context, dict)
    assert runtime_context["trip"]["trip_id"] == trip_id
    assert runtime_context["context_readiness"]["status"] == "ready"
    assert (
        runtime_context["autonomy_preferences"]["interaction_state"]["initiative_level"]
        == "balanced"
    )
    assert runtime_context["budget_state"]["summary"]["currency"] == "USD"
    assert "planning_ledger" in runtime_context
    assert "policy_state" in runtime_context
    assert "proposal_state" in runtime_context
    assert "recent_activity" in runtime_context

    with get_session_factory()() as db_session:
        stored = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.asc())
        ).all()
        assert (
            stored[-1].payload["tool_calls"][0]["summary"]
            == "Read the current planner panel workspace state."
        )
        assert stored[-1].payload["selected_planning_mode"] == "collaborative"
        assert stored[-1].payload["runtime_mode"] == "model"
        checkpoint = db_session.get(
            PersistedPlannerCheckpoint,
            payload["planner_memory"]["current_checkpoint_id"],
        )
        assert checkpoint is not None
        assert checkpoint.metadata_payload["tool_call_count"] == 6
        assert checkpoint.metadata_payload["selected_planning_mode"] == "collaborative"


def test_planner_turn_emits_no_secret_langsmith_fleet_artifact(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    trip_id = _create_trip(client)
    artifact_path = tmp_path / "langsmith-fleet.ndjson"
    monkeypatch.setenv("TRIP_PLANNER_LANGSMITH_FLEET_PATH", str(artifact_path))

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Compare Chicago food options without storing my exact traveler note.",
            "tool_calls": [{"tool_name": "read_budget_state"}],
        },
    )

    assert response.status_code == 200
    records = [json.loads(line) for line in artifact_path.read_text().splitlines()]
    assert len(records) == 1
    record = records[0]
    assert record["schema_version"] == "langsmith-fleet/v1"
    assert record["repo"] == "stranske/trip-planner"
    assert record["surface"] == "planner-conversation"
    assert record["operation"] == "planner-turn"
    assert record["status"] == "no_secret"
    assert record["github_issue"] == "stranske/trip-planner#1208"
    domain = record["domain"]
    assert domain["planning_mode"] == "collaborative"
    assert domain["tool_call_count"] == 1
    assert domain["budget_constraint_status"] == "used"
    assert "trip_id_hash" in domain
    serialized = json.dumps(record)
    assert trip_id not in serialized
    assert "Compare Chicago food options" not in serialized

    with get_session_factory()() as db_session:
        stored = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.asc())
        ).all()
        fleet_payload = stored[-1].payload["langsmith_fleet"]
        assert fleet_payload["artifact_path"] == str(artifact_path)
        assert fleet_payload["record_count"] == 1
        assert fleet_payload["run_id"].startswith("planner-turn:")


def test_configured_planner_model_receives_langsmith_trace_config(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    trip_id = _create_trip(client)
    artifact_path = tmp_path / "langsmith-fleet.ndjson"
    fake_model = FakePlannerChatModel(
        {
            "content": "I read the current workspace before recommending next steps.",
            "tool_calls": [{"tool_name": "read_workspace_state", "arguments": {}}],
        }
    )
    monkeypatch.setenv("TRIP_PLANNER_LANGSMITH_FLEET_PATH", str(artifact_path))
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake-langsmith-key")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai-key")
    set_planner_chat_model_factory_for_tests(lambda _: fake_model)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Use the configured model path with trace metadata."},
    )

    assert response.status_code == 200
    planner_request = _planner_model_request(fake_model)
    langsmith_config = planner_request["langsmith_run_config"]
    assert langsmith_config["run_name"] == "trip-planner.planner-conversation"
    assert "repo:trip-planner" in langsmith_config["tags"]
    assert langsmith_config["metadata"]["repo"] == "stranske/trip-planner"
    assert langsmith_config["metadata"]["trip_id_hash"]
    assert langsmith_config["metadata"]["trip_id_hash"] != trip_id
    assert langsmith_config["metadata"]["provider"] == "openai"
    assert langsmith_config["metadata"]["model"] == "fake-planner-model"
    assert "langsmith_run_config" not in planner_request["runtime_context"]
    records = [json.loads(line) for line in artifact_path.read_text().splitlines()]
    assert records
    assert records[0]["status"] == "success"
    assert records[0]["provider"] == "openai"
    assert records[0]["model"] == "fake-planner-model"
    assert records[0]["domain"]["provider_state"] == "model"


def test_planner_turn_tool_reads_are_grounded_in_persisted_workspace_state(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_business_trip(client)
    seeded_budget = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Seed planner budget state before model reads.",
            "tool_calls": [
                {"tool_name": "update_budget_plan", "arguments": {"total_amount": 2400}}
            ],
        },
    )
    assert seeded_budget.status_code == 200

    expected_workspace = client.get(f"/api/workspace/{trip_id}")
    expected_budget = client.get(f"/api/workspace/{trip_id}/budget")
    expected_policy = client.get(f"/api/workspace/{trip_id}/policy")
    expected_proposal = client.get(f"/api/workspace/{trip_id}/proposal")
    assert expected_workspace.status_code == 200
    assert expected_budget.status_code == 200
    assert expected_policy.status_code == 200
    assert expected_proposal.status_code == 200

    fake_model = FakePlannerChatModel(
        {
            "content": "I pulled the latest persisted planner state before recommending a direction.",
            "tool_calls": [
                {"tool_name": "read_workspace_state", "arguments": {}},
                {"tool_name": "refresh_inventory", "arguments": {}},
                {"tool_name": "refresh_scenarios", "arguments": {}},
                {"tool_name": "read_budget_state", "arguments": {}},
                {"tool_name": "read_policy_state", "arguments": {}},
                {"tool_name": "read_proposal_state", "arguments": {}},
            ],
        }
    )
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    set_planner_chat_model_factory_for_tests(lambda _: fake_model)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Ground your recommendation in persisted workspace and approval state."},
    )

    assert response.status_code == 200
    payload = response.json()
    planner_reply = payload["messages"][-1]
    assert payload["runtime"]["mode"] == "model"
    assert "Tool results:" not in planner_reply["content"]
    tool_outputs = {item["tool_name"]: item for item in planner_reply["tool_calls"]}
    assert set(tool_outputs) == {
        "read_workspace_state",
        "refresh_inventory",
        "refresh_scenarios",
        "read_budget_state",
        "read_policy_state",
        "read_proposal_state",
    }
    for result in tool_outputs.values():
        assert result["status"] == "completed"

    workspace_payload = expected_workspace.json()
    budget_payload = expected_budget.json()
    policy_payload = expected_policy.json()
    proposal_payload = expected_proposal.json()
    assert (
        tool_outputs["read_workspace_state"]["output"]["trip_title"]
        == workspace_payload["trip_record"]["trip"]["title"]
    )
    assert tool_outputs["read_workspace_state"]["output"]["pending_decision_count"] == len(
        workspace_payload["planner_panel_state"]["pending_decisions"]
    )
    assert (
        tool_outputs["refresh_inventory"]["output"]["bundle_count"]
        == workspace_payload["inventory_summary"]["bundle_count"]
    )
    assert (
        tool_outputs["refresh_scenarios"]["output"]["lead_scenario_id"]
        == workspace_payload["runtime_scenario_comparison"]["lead_scenario_id"]
    )
    assert (
        tool_outputs["read_budget_state"]["output"]["planned_total"]
        == budget_payload["summary"]["planned_total"]
    )
    assert (
        tool_outputs["read_policy_state"]["output"]["status"] == policy_payload["summary"]["status"]
    )
    assert (
        tool_outputs["read_proposal_state"]["output"]["status"]
        == proposal_payload["summary"]["status"]
    )


def test_planner_turn_executes_provider_rich_read_only_tools(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Use richer tools to inspect sources, map status, and route refresh.",
            "tool_calls": [
                {"tool_name": "read_source_summary"},
                {"tool_name": "read_map_provider_status"},
                {"tool_name": "read_route_geometry"},
                {"tool_name": "refresh_route_comparison"},
                {"tool_name": "read_source_quality_summary"},
            ],
        },
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    tool_outputs = {item["tool_name"]: item for item in planner_reply["tool_calls"]}
    assert set(tool_outputs) == {
        "read_source_summary",
        "read_map_provider_status",
        "read_route_geometry",
        "refresh_route_comparison",
        "read_source_quality_summary",
    }
    assert tool_outputs["read_source_summary"]["status"] == "completed"
    assert tool_outputs["read_source_summary"]["mutates_state"] is False
    assert tool_outputs["read_source_summary"]["output"]["source_refs"]
    assert len(tool_outputs["read_source_summary"]["output"]["source_refs"]) <= 10
    assert tool_outputs["read_map_provider_status"]["output"]["provider"]["status"] in {
        "fallback",
        "loading",
        "provider-error",
        "sparse-route",
        "misconfigured",
    }
    assert tool_outputs["read_map_provider_status"]["output"]["route_state"] == "ready"
    assert tool_outputs["read_route_geometry"]["status"] == "completed"
    geometry_output = tool_outputs["read_route_geometry"]["output"]
    assert geometry_output["rough_route_geometry"]
    assert geometry_output["place_markers"]
    assert geometry_output["place_markers"][0]["description"] == "First stop on this route."
    assert geometry_output["place_markers"][0]["source_refs"]
    first_segment = geometry_output["rough_route_geometry"][0]
    assert first_segment["duration_minutes"] is not None
    assert first_segment["provider_distance_available"] is False
    assert first_segment["distance_verification_state"] == "duration_estimate_only"
    assert first_segment["unavailable_reason"]
    assert first_segment["source_refs"] == geometry_output["place_markers"][0]["source_refs"]
    assert tool_outputs["refresh_route_comparison"]["output"]["scenarios"]
    assert (
        tool_outputs["refresh_route_comparison"]["output"]["lead_scenario_id"]
        == response.json()["planner_panel_state"]["option_set"]["options"][0]["option_id"]
    )
    quality_tool_output = tool_outputs["read_source_quality_summary"]
    assert quality_tool_output["status"] in {"completed", "partial"}
    assert quality_tool_output["output"]["quality_state"] != "not_available"
    quality_rows = quality_tool_output["output"]["rows"]
    assert quality_rows
    assert any(
        row["status"] == "completed"
        and row["score"] is not None
        and row["confidence_label"] in CONFIDENCE_LABELS
        and row["contributing_source_count"] > 0
        for row in quality_rows
    )

    with get_session_factory()() as db_session:
        stored = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.asc())
        ).all()
        persisted_tool_names = {item["tool_name"] for item in stored[-1].payload["tool_calls"]}
        assert persisted_tool_names == set(tool_outputs)
        checkpoint = db_session.get(
            PersistedPlannerCheckpoint,
            response.json()["planner_memory"]["current_checkpoint_id"],
        )
        assert checkpoint is not None
        assert checkpoint.metadata_payload["tool_call_count"] == 5


def test_planner_turn_reuses_workspace_payload_for_provider_rich_read_only_tools(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    from trip_planner.app.services import planner_tools

    original_get_workspace_payload = planner_tools.get_workspace_payload
    workspace_payload_call_count = 0

    def counted_get_workspace_payload(*args: Any, **kwargs: Any) -> dict[str, Any] | None:
        nonlocal workspace_payload_call_count
        workspace_payload_call_count += 1
        return original_get_workspace_payload(*args, **kwargs)

    monkeypatch.setattr(
        planner_tools,
        "get_workspace_payload",
        counted_get_workspace_payload,
    )

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Inspect source and route state without rebuilding payloads.",
            "tool_calls": [
                {"tool_name": "read_source_summary"},
                {"tool_name": "read_map_provider_status"},
                {"tool_name": "read_route_geometry"},
                {"tool_name": "refresh_route_comparison"},
                {"tool_name": "read_source_quality_summary"},
            ],
        },
    )

    assert response.status_code == 200
    assert workspace_payload_call_count == 1


def test_planner_turn_reports_sparse_provider_tool_state(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Inspect a route option that does not exist.",
            "tool_calls": [
                {
                    "tool_name": "read_map_provider_status",
                    "arguments": {"route_option_id": "route-option:missing"},
                },
                {
                    "tool_name": "read_route_geometry",
                    "arguments": {"route_option_id": "route-option:missing"},
                },
            ],
        },
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    tool_outputs = {item["tool_name"]: item for item in planner_reply["tool_calls"]}
    assert tool_outputs["read_map_provider_status"]["status"] == "not_available"
    assert tool_outputs["read_map_provider_status"]["output"]["route_state"] == "missing"
    assert tool_outputs["read_route_geometry"]["status"] == "not_available"
    assert tool_outputs["read_route_geometry"]["output"]["rough_route_geometry"] == []


def test_planner_turn_records_model_tool_errors_without_fabricating_success(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    set_planner_chat_model_factory_for_tests(
        lambda _: FakePlannerChatModel(
            {
                "content": "I tried to use a tool that is outside the app boundary.",
                "tool_calls": [{"tool_name": "launch_booking_agent", "arguments": {}}],
            }
        )
    )

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Book the lead option for me."},
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    assert planner_reply["tool_calls"][0]["tool_name"] == "launch_booking_agent"
    assert planner_reply["tool_calls"][0]["status"] == "error"
    assert "not supported" in planner_reply["tool_calls"][0]["summary"]


def test_planner_turn_records_malformed_model_tool_arguments_as_visible_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    set_planner_chat_model_factory_for_tests(
        lambda _: FakePlannerChatModel(
            {
                "content": "The budget tool received malformed arguments.",
                "tool_calls": [{"tool_name": "update_budget_plan", "arguments": "not-a-dict"}],
            }
        )
    )

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Set a budget from malformed model output."},
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    assert planner_reply["tool_calls"][0]["tool_name"] == "update_budget_plan"
    assert planner_reply["tool_calls"][0]["status"] == "error"
    assert "dictionary update sequence" in planner_reply["tool_calls"][0]["summary"]


def test_planner_turn_records_model_provider_failure_as_visible_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trip_id = _create_trip(client)
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("TRIP_PLANNER_PLANNER_MODEL", "fake-planner-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-test-key")
    set_planner_chat_model_factory_for_tests(lambda _: FailingPlannerChatModel())

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Try the configured model path."},
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    assert "Planner model runtime failed" in planner_reply["content"]
    assert planner_reply["tool_calls"][0]["tool_name"] == "planner_model"
    assert planner_reply["tool_calls"][0]["status"] == "error"
    assert planner_reply["tool_calls"][0]["summary"] == "provider timeout"


def test_planner_turn_executes_explicit_tool_calls(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Use the planner tools to inspect budget state and set a first pass budget.",
            "tool_calls": [
                {"tool_name": "read_budget_state"},
                {
                    "tool_name": "update_budget_plan",
                    "arguments": {
                        "total_amount": 1200,
                        "title": "Planner first-pass budget",
                    },
                },
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()
    planner_reply = payload["messages"][-1]
    assert len(planner_reply["tool_calls"]) == 2
    assert planner_reply["tool_calls"][0]["tool_name"] == "read_budget_state"
    assert planner_reply["tool_calls"][1]["tool_name"] == "update_budget_plan"
    assert planner_reply["tool_calls"][1]["mutates_state"] is True
    assert "Tool results:" not in planner_reply["content"]

    with get_session_factory()() as db_session:
        stored = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.asc())
        ).all()
        assert stored[-1].payload["tool_calls"][1]["tool_name"] == "update_budget_plan"
        session = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
        assert session is not None
        assert session.active_budget_plan_id is not None


def test_planner_turn_handles_planning_notebook_commands(client: TestClient) -> None:
    trip_id = _create_trip(client)

    remembered = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": (
                "Remember this for later: Compare fewer evening moves before the next checkpoint."
            )
        },
    )

    assert remembered.status_code == 200, remembered.text
    remembered_reply = remembered.json()["messages"][-1]
    capture_call = next(
        item
        for item in remembered_reply["tool_calls"]
        if item["tool_name"] == "capture_notebook_item"
    )
    assert capture_call["status"] == "completed"
    notebook_item_id = capture_call["output"]["notebook_item_id"]

    workspace = client.get(f"/api/workspace/{trip_id}")
    assert workspace.status_code == 200
    notebook_items = workspace.json()["planning_notebook"]["items"]
    assert notebook_items[0]["notebook_item_id"] == notebook_item_id
    assert notebook_items[0]["source"] == "planner"
    assert notebook_items[0]["title"] == "Compare fewer evening moves before the next checkpoint."

    focused = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "I was working on lodging."},
    )

    assert focused.status_code == 200, focused.text
    focused_reply = focused.json()["messages"][-1]
    focus_call = next(
        item for item in focused_reply["tool_calls"] if item["tool_name"] == "set_notebook_focus"
    )
    assert focus_call["output"] == {"category": "lodging", "notebook_item_id": None}

    completed_route = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Create a completed route notebook item.",
            "tool_calls": [
                {
                    "tool_name": "capture_notebook_item",
                    "arguments": {
                        "title": "Compare airport train with taxi transfer.",
                        "category": "route",
                        "status": "completed",
                    },
                }
            ],
        },
    )
    assert completed_route.status_code == 200, completed_route.text

    read_completed = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Show me completed route tasks."},
    )

    assert read_completed.status_code == 200, read_completed.text
    read_reply = read_completed.json()["messages"][-1]
    read_call = next(
        item for item in read_reply["tool_calls"] if item["tool_name"] == "read_planning_notebook"
    )
    assert read_call["output"]["completed_count"] == 1
    assert read_call["output"]["items"][0]["title"] == "Compare airport train with taxi transfer."


def test_planner_turn_matches_notebook_focus_synonyms_and_clarifies_ambiguity(
    client: TestClient,
) -> None:
    hotel_trip_id = _create_trip(client)
    hotel_focus = client.post(
        f"/api/planner/{hotel_trip_id}/turns",
        json={"message": "I was looking at hotel options."},
    )

    assert hotel_focus.status_code == 200, hotel_focus.text
    hotel_reply = hotel_focus.json()["messages"][-1]
    hotel_focus_call = next(
        item for item in hotel_reply["tool_calls"] if item["tool_name"] == "set_notebook_focus"
    )
    assert hotel_focus_call["output"] == {
        "category": "lodging",
        "notebook_item_id": None,
    }

    flight_trip_id = _create_trip(client)
    flight_focus = client.post(
        f"/api/planner/{flight_trip_id}/turns",
        json={"message": "I was checking on flights."},
    )

    assert flight_focus.status_code == 200, flight_focus.text
    flight_reply = flight_focus.json()["messages"][-1]
    flight_focus_call = next(
        item for item in flight_reply["tool_calls"] if item["tool_name"] == "set_notebook_focus"
    )
    assert flight_focus_call["output"] == {
        "category": "route",
        "notebook_item_id": None,
    }

    ambiguous_trip_id = _create_trip(client)
    ambiguous_focus = client.post(
        f"/api/planner/{ambiguous_trip_id}/turns",
        json={"message": "Put this aside for later."},
    )

    assert ambiguous_focus.status_code == 200, ambiguous_focus.text
    ambiguous_reply = ambiguous_focus.json()["messages"][-1]
    assert all(item["tool_name"] != "set_notebook_focus" for item in ambiguous_reply["tool_calls"])
    assert "Which planning area did you mean" in ambiguous_reply["content"]
    question_blocks = [
        block for block in ambiguous_reply["structured_blocks"] if block["kind"] == "question"
    ]
    assert question_blocks
    assert any(
        "route, lodging, activities, budget, documents, or policy" in item
        for block in question_blocks
        for item in block["items"]
    )


def test_planner_turn_rejects_invalid_tool_calls(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Try an unsupported tool.",
            "tool_calls": [{"tool_name": "launch_booking_agent"}],
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"].startswith("The planner request was invalid.")


def test_planner_turn_normalizes_lowercase_budget_currency(client: TestClient) -> None:
    trip_id = _create_trip(client)

    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Set a lowercase-currency planner budget.",
            "tool_calls": [
                {
                    "tool_name": "update_budget_plan",
                    "arguments": {
                        "total_amount": 900,
                        "currency": "usd",
                    },
                }
            ],
        },
    )

    assert response.status_code == 200
    planner_reply = response.json()["messages"][-1]
    assert planner_reply["tool_calls"][0]["tool_name"] == "update_budget_plan"
    assert "USD 900.00" in planner_reply["tool_calls"][0]["summary"]

    with get_session_factory()() as db_session:
        stored = db_session.scalars(
            select(PersistedPlannerAction)
            .where(PersistedPlannerAction.trip_id == trip_id)
            .order_by(PersistedPlannerAction.occurred_at.asc())
        ).all()
        assert (
            stored[-1].payload["tool_calls"][0]["summary"]
            == "Updated the workspace budget plan to USD 900.00."
        )


def _planner_update_budget(
    client: TestClient, trip_id: str, total_amount: float, **arguments: Any
) -> dict[str, Any]:
    response = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Update the workspace budget through the planner tool.",
            "tool_calls": [
                {
                    "tool_name": "update_budget_plan",
                    "arguments": {"total_amount": total_amount, **arguments},
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _lodging_allocation(
    planned_amount: float,
    *,
    currency: str = "USD",
    flexibility: str = "flexible",
    notes: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "category_key": "lodging",
        "label": "Lodging",
        "planned_amount": planned_amount,
        "currency": currency,
        "flexibility": flexibility,
        "notes": list(notes or []),
    }


def _budget_variant(
    *,
    trip_id: str,
    suffix: str,
    saved_scenario_id: str,
    title: str,
    planned_amount: int,
    summary: str = "",
    tags: list[str] | None = None,
    notes: list[str] | None = None,
    allocation_currency: str = "USD",
    allocation_flexibility: str = "flexible",
    allocation_notes: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "scenario_budget_id": f"variant:{trip_id}:{suffix}",
        "saved_scenario_id": saved_scenario_id,
        "title": title,
        "summary": summary,
        "tags": list(tags or []),
        "notes": list(notes or []),
        "allocations": [
            _lodging_allocation(
                planned_amount,
                currency=allocation_currency,
                flexibility=allocation_flexibility,
                notes=allocation_notes,
            )
        ],
    }


def _scenario_budget_by_saved_id(payload: dict[str, Any], saved_scenario_id: str) -> dict[str, Any]:
    for scenario in payload["budget_plan"]["scenario_budgets"]:
        if scenario.get("saved_scenario_id") == saved_scenario_id:
            return scenario
    raise AssertionError(f"No scenario budget for saved scenario {saved_scenario_id!r}")


def _variant_planned_total(variant: dict[str, Any]) -> float:
    return round(sum(item["planned_amount"] for item in variant["allocations"]), 2)


def test_planner_budget_edit_preserves_panel_budget_id_and_spend_link(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)
    budget_url = f"/api/workspace/{trip_id}/budget"
    panel_budget = client.put(
        budget_url,
        json={
            "title": "Panel budget",
            "currency": "USD",
            "scenario_budgets": [
                {
                    "title": "Panel baseline",
                    "allocations": [_lodging_allocation(800)],
                }
            ],
        },
    )
    assert panel_budget.status_code == 200, panel_budget.text
    panel_payload = panel_budget.json()
    assert len(panel_payload["budget_plan"]["scenario_budgets"]) == 1
    scenario_budget_id = panel_payload["budget_plan"]["scenario_budgets"][0]["scenario_budget_id"]

    spend = client.post(
        f"{budget_url}/spend-events",
        json={
            "category_key": "lodging",
            "amount": 50,
            "source_kind": "manual",
            "source_context": "Hotel deposit",
            "scenario_budget_id": scenario_budget_id,
        },
    )
    assert spend.status_code == 200, spend.text
    spend_event_id = spend.json()["spend_events"][0]["spend_event_id"]
    assert spend.json()["spend_events"][0]["scenario_budget_id"] == scenario_budget_id

    _planner_update_budget(client, trip_id, 1500)

    reloaded = client.get(budget_url)
    assert reloaded.status_code == 200
    payload = reloaded.json()
    assert payload["summary"]["planned_total"] == 1500
    assert len(payload["budget_plan"]["scenario_budgets"]) == 1
    assert payload["budget_plan"]["scenario_budgets"][0]["scenario_budget_id"] == scenario_budget_id
    assert _variant_planned_total(payload["budget_plan"]["scenario_budgets"][0]) == 1500
    spend_event = next(
        event for event in payload["spend_events"] if event["spend_event_id"] == spend_event_id
    )
    assert spend_event["scenario_budget_id"] == scenario_budget_id


def test_planner_budget_edit_targets_selected_saved_idea_after_reorder(
    tpp_client: TestClient,
) -> None:
    trip_id, first_id, second_id = _prepare_trip_with_saved_ideas(tpp_client)
    _set_active_saved_scenario(tpp_client, trip_id, second_id)
    workspace = tpp_client.get(f"/api/workspace/{trip_id}?debug=true").json()
    base_refs = dict(workspace["saved_scenarios"][0]["versions"][0]["snapshot_refs"])
    scenario_rows = workspace["runtime_scenario_comparison"]["scenarios"]
    base_refs["itinerary_scenario_id"] = scenario_rows[0]["scenario_id"]
    base_refs["policy_state_id"] = workspace["policy_state"]["policy_state_id"]
    third = tpp_client.post(
        f"/api/trips/{trip_id}/saved-scenarios",
        json={
            "title": "Reordered baseline",
            "label": "baseline",
            "snapshot_refs": base_refs,
        },
    )
    assert third.status_code == 201, third.text
    reordered = tpp_client.get(f"/api/workspace/{trip_id}").json()["saved_scenarios"]
    ordered_ids = [item["saved_scenario_id"] for item in reordered]
    assert ordered_ids.index(
        third.json()["saved_scenario"]["saved_scenario_id"]
    ) < ordered_ids.index(first_id)

    with get_session_factory()() as db_session:
        record = db_session.get(PersistedSavedScenario, second_id)
        assert record is not None
        revised_version = {
            **record.versions[0],
            "version_id": "saved-version:alternate-v2",
            "title": "Alternate route revised",
        }
        record.versions = [record.versions[0], revised_version]
        record.current_version_id = revised_version["version_id"]
        db_session.commit()

    _set_active_saved_scenario(tpp_client, trip_id, second_id)

    _planner_update_budget(tpp_client, trip_id, 2200)

    budget_payload = tpp_client.get(f"/api/workspace/{trip_id}/budget").json()
    target = _scenario_budget_by_saved_id(budget_payload, second_id)
    assert target["saved_scenario_id"] == second_id
    assert target["title"] == "Alternate route revised"
    assert budget_payload["summary"]["planned_total"] == 2200
    assert len(budget_payload["budget_plan"]["scenario_budgets"]) == 1
    with pytest.raises(AssertionError):
        _scenario_budget_by_saved_id(budget_payload, first_id)


def test_two_variant_panel_and_planner_edits_preserve_sibling_budget(
    tpp_client: TestClient,
) -> None:
    trip_id, first_id, second_id = _prepare_trip_with_saved_ideas(tpp_client)
    budget_url = f"/api/workspace/{trip_id}/budget"
    first_variant = _budget_variant(
        trip_id=trip_id,
        suffix="first",
        saved_scenario_id=first_id,
        title="First variant",
        planned_amount=500,
        summary="First idea cap",
        tags=["seeded", "first"],
        notes=["Keep first variant notes"],
        allocation_flexibility="fixed",
        allocation_notes=["First lodging note"],
    )
    second_variant = _budget_variant(
        trip_id=trip_id,
        suffix="second",
        saved_scenario_id=second_id,
        title="Second variant",
        planned_amount=700,
        summary="Second idea cap",
        tags=["seeded", "second"],
        notes=["Keep second variant notes"],
        allocation_currency="USD",
        allocation_flexibility="flexible",
        allocation_notes=["Second lodging note"],
    )
    seeded = tpp_client.put(
        budget_url,
        json={
            "title": "Dual idea budget",
            "currency": "USD",
            "scenario_budgets": [first_variant, second_variant],
            "current_scenario_budget_id": first_variant["scenario_budget_id"],
        },
    )
    assert seeded.status_code == 200, seeded.text

    first_spend = tpp_client.post(
        f"{budget_url}/spend-events",
        json={
            "category_key": "lodging",
            "amount": 40,
            "source_kind": "manual",
            "source_context": "First variant deposit",
            "scenario_budget_id": first_variant["scenario_budget_id"],
        },
    )
    second_spend = tpp_client.post(
        f"{budget_url}/spend-events",
        json={
            "category_key": "lodging",
            "amount": 55,
            "source_kind": "manual",
            "source_context": "Second variant deposit",
            "scenario_budget_id": second_variant["scenario_budget_id"],
        },
    )
    assert first_spend.status_code == 200, first_spend.text
    assert second_spend.status_code == 200, second_spend.text
    first_spend_id = first_spend.json()["spend_events"][0]["spend_event_id"]
    second_spend_id = second_spend.json()["spend_events"][0]["spend_event_id"]

    panel_edit = tpp_client.put(
        budget_url,
        json={
            "title": "Dual idea budget",
            "currency": "USD",
            "current_scenario_budget_id": first_variant["scenario_budget_id"],
            "scenario_budgets": [
                {
                    **first_variant,
                    "allocations": [_lodging_allocation(550)],
                },
                second_variant,
            ],
        },
    )
    assert panel_edit.status_code == 200, panel_edit.text
    after_panel = tpp_client.get(budget_url).json()
    sibling_after_panel = _scenario_budget_by_saved_id(after_panel, second_id)
    assert sibling_after_panel["scenario_budget_id"] == second_variant["scenario_budget_id"]
    assert sibling_after_panel["summary"] == second_variant["summary"]
    assert sibling_after_panel["tags"] == second_variant["tags"]
    assert sibling_after_panel["notes"] == second_variant["notes"]
    assert sibling_after_panel["allocations"][0]["planned_amount"] == 700
    assert sibling_after_panel["allocations"][0]["flexibility"] == "flexible"
    assert sibling_after_panel["allocations"][0]["notes"] == ["Second lodging note"]
    edited_after_panel = _scenario_budget_by_saved_id(after_panel, first_id)
    assert edited_after_panel["allocations"][0]["planned_amount"] == 550
    assert edited_after_panel["summary"] == first_variant["summary"]
    assert edited_after_panel["tags"] == first_variant["tags"]
    first_spend_after_panel = next(
        event for event in after_panel["spend_events"] if event["spend_event_id"] == first_spend_id
    )
    second_spend_after_panel = next(
        event for event in after_panel["spend_events"] if event["spend_event_id"] == second_spend_id
    )
    assert first_spend_after_panel["scenario_budget_id"] == first_variant["scenario_budget_id"]
    assert second_spend_after_panel["scenario_budget_id"] == second_variant["scenario_budget_id"]

    _set_active_saved_scenario(tpp_client, trip_id, second_id)
    _planner_update_budget(tpp_client, trip_id, 950)

    after_planner = tpp_client.get(budget_url).json()
    first_after = _scenario_budget_by_saved_id(after_planner, first_id)
    second_after = _scenario_budget_by_saved_id(after_planner, second_id)
    assert first_after["scenario_budget_id"] == first_variant["scenario_budget_id"]
    assert first_after["allocations"][0]["planned_amount"] == 550
    assert second_after["scenario_budget_id"] == second_variant["scenario_budget_id"]
    assert second_after["summary"] == second_variant["summary"]
    assert second_after["tags"] == second_variant["tags"]
    assert second_after["notes"] == second_variant["notes"]
    assert first_after["summary"] == first_variant["summary"]
    assert first_after["tags"] == first_variant["tags"]
    assert after_planner["summary"]["planned_total"] == 950
    first_spend_after_planner = next(
        event
        for event in after_planner["spend_events"]
        if event["spend_event_id"] == first_spend_id
    )
    second_spend_after_planner = next(
        event
        for event in after_planner["spend_events"]
        if event["spend_event_id"] == second_spend_id
    )
    assert first_spend_after_planner["scenario_budget_id"] == first_variant["scenario_budget_id"]
    assert second_spend_after_planner["scenario_budget_id"] == second_variant["scenario_budget_id"]


def test_planner_budget_edit_updates_one_duplicate_saved_scenario_variant(
    tpp_client: TestClient,
) -> None:
    trip_id, first_id, _second_id = _prepare_trip_with_saved_ideas(tpp_client)
    budget_url = f"/api/workspace/{trip_id}/budget"
    primary = _budget_variant(
        trip_id=trip_id,
        suffix="primary",
        saved_scenario_id=first_id,
        title="Primary duplicate",
        planned_amount=400,
    )
    duplicate = _budget_variant(
        trip_id=trip_id,
        suffix="duplicate",
        saved_scenario_id=first_id,
        title="Duplicate linked variant",
        planned_amount=600,
    )
    seeded = tpp_client.put(
        budget_url,
        json={
            "title": "Duplicate saved-idea budgets",
            "currency": "USD",
            "scenario_budgets": [primary, duplicate],
            "current_scenario_budget_id": duplicate["scenario_budget_id"],
        },
    )
    assert seeded.status_code == 200, seeded.text

    _set_active_saved_scenario(tpp_client, trip_id, first_id)
    _planner_update_budget(tpp_client, trip_id, 900)

    reloaded = tpp_client.get(budget_url).json()
    assert len(reloaded["budget_plan"]["scenario_budgets"]) == 2
    duplicate_variant = next(
        variant
        for variant in reloaded["budget_plan"]["scenario_budgets"]
        if variant["scenario_budget_id"] == duplicate["scenario_budget_id"]
    )
    primary_variant = next(
        variant
        for variant in reloaded["budget_plan"]["scenario_budgets"]
        if variant["scenario_budget_id"] == primary["scenario_budget_id"]
    )
    assert _variant_planned_total(duplicate_variant) == 900
    assert _variant_planned_total(primary_variant) == 400
    assert reloaded["summary"]["planned_total"] == 900


def test_consecutive_planner_edits_keep_distinct_variant_ids(
    tpp_client: TestClient,
) -> None:
    trip_id, first_id, second_id = _prepare_trip_with_saved_ideas(tpp_client)
    budget_url = f"/api/workspace/{trip_id}/budget"

    _set_active_saved_scenario(tpp_client, trip_id, first_id)
    _planner_update_budget(tpp_client, trip_id, 1100)
    after_first = tpp_client.get(budget_url).json()
    first_budget = _scenario_budget_by_saved_id(after_first, first_id)
    assert after_first["summary"]["planned_total"] == 1100
    assert len(after_first["budget_plan"]["scenario_budgets"]) == 1

    _set_active_saved_scenario(tpp_client, trip_id, second_id)
    _planner_update_budget(tpp_client, trip_id, 1600)
    after_second = tpp_client.get(budget_url).json()
    first_after = _scenario_budget_by_saved_id(after_second, first_id)
    second_after = _scenario_budget_by_saved_id(after_second, second_id)
    assert len(after_second["budget_plan"]["scenario_budgets"]) == 2
    assert first_after["scenario_budget_id"] == first_budget["scenario_budget_id"]
    assert _variant_planned_total(first_after) == 1100
    assert second_after["scenario_budget_id"] != first_budget["scenario_budget_id"]
    assert after_second["summary"]["planned_total"] == 1600


def test_planner_resume_returns_prior_conversation_history(client: TestClient) -> None:
    trip_id = _create_trip(client)
    first_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Summarize my current planner context."},
    )
    assert first_turn.status_code == 200

    resumed = client.post(f"/api/planner/{trip_id}/resume")

    assert resumed.status_code == 200
    payload = resumed.json()
    assert payload["resumed_at"] is not None
    assert [message["role"] for message in payload["messages"]] == ["user", "planner"]
    # The offline limit leads the reply (issue 1845); the answer follows it.
    assert payload["messages"][1]["content"].startswith("The planner is offline:")
    assert "Planner API kickoff has a useful starting point" in payload["messages"][1]["content"]
    assert payload["messages"][1]["turn_metadata"]["task_class"] == "first_turn_triage"
    assert payload["planner_memory"]["artifacts"][0]["title"] == "Planner checkpoint 1"


def test_planner_resume_regenerates_memory_from_raw_transcript(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)
    first_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Keep the baseline narrow and summarize the current direction."},
    )
    assert first_turn.status_code == 200

    with get_session_factory()() as db_session:
        db_session.execute(
            delete(PersistedPlannerMemoryArtifact).where(
                PersistedPlannerMemoryArtifact.trip_id == trip_id
            )
        )
        db_session.execute(
            delete(PersistedPlannerCheckpoint).where(PersistedPlannerCheckpoint.trip_id == trip_id)
        )
        session = db_session.get(PersistedPlanningSessionState, f"session:{trip_id}")
        assert session is not None
        session.current_checkpoint_id = None
        db_session.commit()

    resumed = client.post(f"/api/planner/{trip_id}/resume")

    assert resumed.status_code == 200
    payload = resumed.json()
    assert payload["planner_memory"]["current_checkpoint_id"].startswith("planner-chk:")
    assert payload["planner_memory"]["artifacts"][0]["summary"].startswith("Turn 1 checkpoint")


def test_session_resume_message_triggers_read_notebook_context(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    lodging = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Capture a lodging note.",
            "tool_calls": [
                {
                    "tool_name": "capture_notebook_item",
                    "arguments": {
                        "title": "Hold the lakeside lodge for the first two nights.",
                        "category": "lodging",
                    },
                }
            ],
        },
    )
    assert lodging.status_code == 200, lodging.text

    route = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Capture a route note.",
            "tool_calls": [
                {
                    "tool_name": "capture_notebook_item",
                    "arguments": {
                        "title": "Compare the scenic train against the early flight.",
                        "category": "route",
                    },
                }
            ],
        },
    )
    assert route.status_code == 200, route.text

    resumed = client.post(
        f"/api/planner/{trip_id}/turns",
        json={"message": "Let's pick up where we left off."},
    )
    assert resumed.status_code == 200, resumed.text
    reply = resumed.json()["messages"][-1]
    context_call = next(
        item for item in reply["tool_calls"] if item["tool_name"] == "read_notebook_context"
    )
    assert context_call["status"] == "completed"
    assert set(context_call["output"]["categories"]) == {"lodging", "route"}
    assert context_call["output"]["open_item_count"] == 2


def test_read_notebook_context_tool_bounds_items_per_category(
    client: TestClient,
) -> None:
    trip_id = _create_trip(client)

    captured = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Capture several activity ideas.",
            "tool_calls": [
                {
                    "tool_name": "capture_notebook_item",
                    "arguments": {
                        "title": f"Activity idea {index}.",
                        "note": (
                            (
                                "Use this long planning detail to confirm the context "
                                "reader emits bounded recall excerpts. "
                                + ("museum lunch timing " * 40)
                            )
                            if index == 3
                            else f"Activity note {index}."
                        ),
                        "category": "activities",
                    },
                }
                for index in range(4)
            ],
        },
    )
    assert captured.status_code == 200, captured.text

    assert any(tool["tool_name"] == "read_notebook_context" for tool in list_planner_tools())

    with get_session_factory()() as db_session:
        account = db_session.scalar(
            select(UserAccount).where(UserAccount.email == "planner@example.com")
        )
        assert account is not None
        user = AuthenticatedUser(
            user_id=account.user_id,
            email=account.email,
            display_name=account.display_name,
        )
        result = execute_planner_tool_call(
            db_session,
            user=user,
            trip_id=trip_id,
            tool_name="read_notebook_context",
            arguments={},
        ).to_dict()

    assert result["status"] == "completed"
    output = result["output"]
    assert output["open_item_count"] == 4
    assert len(output["categories"]["activities"]) == 3
    assert "session_state_id" not in output
    assert "memory_artifact_id" not in output
    assert output["categories"]["activities"][0]["note_truncated"] is True
    assert len(output["categories"]["activities"][0]["note"]) <= 320
    for bucket in output["categories"].values():
        for item in bucket:
            assert "session_state_id" not in item
            assert "memory_artifact_id" not in item
            assert "notebook_item_id" not in item


def test_planner_map_tools_return_not_available_when_sole_route_rejected_and_restore_on_reopen(
    client: TestClient,
) -> None:
    created = client.post(
        "/api/trips",
        json={
            "title": "Kyoto revisit",
            "summary": "Compare a measured route through Kyoto.",
            "mode": "leisure",
            "trip_frame": {"duration_days": 5, "primary_regions": ["Kyoto"]},
        },
    )
    assert created.status_code == 201, created.text
    trip_id = created.json()["trip"]["trip_id"]
    trips_before_reject = client.get("/api/trips")
    assert trips_before_reject.status_code == 200, trips_before_reject.text
    initial_trip_ids = [item["trip_id"] for item in trips_before_reject.json()["trips"]]
    workspace_url = f"/api/workspace/{trip_id}"
    initial = client.get(workspace_url)
    assert initial.status_code == 200, initial.text
    (route,) = initial.json()["route_comparison"]["scenarios"]
    option_id = route["route_option_id"]

    rejected = client.post(
        f"{workspace_url}/route-options/{option_id}/action",
        json={"action_type": "reject"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["route_comparison"]["lead_scenario_id"] is None

    # Implicit map tool reads (no route ID) must not fall back to the rejected history row.
    rejected_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Check map provider status and route geometry after rejecting the route.",
            "tool_calls": [
                {"tool_name": "read_map_provider_status"},
                {"tool_name": "read_route_geometry"},
            ],
        },
    )
    assert rejected_turn.status_code == 200, rejected_turn.text
    rejected_tools = {
        item["tool_name"]: item for item in rejected_turn.json()["messages"][-1]["tool_calls"]
    }
    assert rejected_tools["read_map_provider_status"]["status"] == "not_available"
    assert rejected_tools["read_map_provider_status"]["output"]["route_option_id"] is None
    assert rejected_tools["read_map_provider_status"]["output"].get("scenario_id") is None
    assert rejected_tools["read_map_provider_status"]["output"]["route_state"] == "missing"
    assert rejected_tools["read_route_geometry"]["status"] == "not_available"
    assert rejected_tools["read_route_geometry"]["output"]["route_option_id"] is None
    assert rejected_tools["read_route_geometry"]["output"].get("scenario_id") is None
    assert rejected_tools["read_route_geometry"]["output"]["place_markers"] == []
    assert rejected_tools["read_route_geometry"]["output"]["rough_route_geometry"] == []

    # Explicit inspection by ID still reads the rejected history row.
    explicit_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Inspect the rejected Kyoto route explicitly by ID.",
            "tool_calls": [
                {
                    "tool_name": "read_map_provider_status",
                    "arguments": {"route_option_id": option_id},
                },
                {
                    "tool_name": "read_route_geometry",
                    "arguments": {"route_option_id": option_id},
                },
            ],
        },
    )
    assert explicit_turn.status_code == 200, explicit_turn.text
    explicit_tools = {
        item["tool_name"]: item for item in explicit_turn.json()["messages"][-1]["tool_calls"]
    }
    assert explicit_tools["read_map_provider_status"]["status"] != "not_available"
    assert explicit_tools["read_map_provider_status"]["output"]["route_option_id"] == option_id
    assert explicit_tools["read_route_geometry"]["status"] != "not_available"
    assert explicit_tools["read_route_geometry"]["output"]["route_option_id"] == option_id

    # Reopening the sole route restores implicit map tool selection without creating another trip.
    reopened = client.post(
        f"{workspace_url}/route-options/{option_id}/action",
        json={"action_type": "reopen"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["trip_record"]["trip"]["trip_id"] == trip_id
    assert reopened.json()["route_comparison"]["lead_scenario_id"] == option_id
    trips_after_reopen = client.get("/api/trips")
    assert trips_after_reopen.status_code == 200, trips_after_reopen.text
    assert [item["trip_id"] for item in trips_after_reopen.json()["trips"]] == initial_trip_ids

    reopened_turn = client.post(
        f"/api/planner/{trip_id}/turns",
        json={
            "message": "Check map provider status and route geometry after reopening the route.",
            "tool_calls": [
                {"tool_name": "read_map_provider_status"},
                {"tool_name": "read_route_geometry"},
            ],
        },
    )
    assert reopened_turn.status_code == 200, reopened_turn.text
    reopened_tools = {
        item["tool_name"]: item for item in reopened_turn.json()["messages"][-1]["tool_calls"]
    }
    assert reopened_tools["read_map_provider_status"]["status"] != "not_available"
    assert reopened_tools["read_map_provider_status"]["output"]["route_option_id"] == option_id
    assert reopened_tools["read_map_provider_status"]["output"]["scenario_id"] == option_id
    assert reopened_tools["read_route_geometry"]["status"] != "not_available"
    assert reopened_tools["read_route_geometry"]["output"]["route_option_id"] == option_id
    assert reopened_tools["read_route_geometry"]["output"]["scenario_id"] == option_id
    assert reopened_tools["read_route_geometry"]["output"]["place_markers"]


def test_select_route_scenario_skips_rejected_first_row_for_eligible_fallback() -> None:
    from trip_planner.app.services.planner_tools import _select_route_scenario

    payload = {
        "runtime_scenario_comparison": {
            "lead_scenario_id": None,
            "scenarios": [
                {
                    "scenario_id": "route-option:first",
                    "route_option_id": "route-option:first",
                    "state": "rejected",
                    "status": "rejected",
                },
                {
                    "scenario_id": "route-option:second",
                    "route_option_id": "route-option:second",
                    "state": "active",
                    "status": "alternative",
                },
            ],
        }
    }

    selected = _select_route_scenario(payload, {})
    assert selected is not None
    assert selected["scenario_id"] == "route-option:second"

    explicit = _select_route_scenario(payload, {"route_option_id": "route-option:first"})
    assert explicit is not None
    assert explicit["scenario_id"] == "route-option:first"
