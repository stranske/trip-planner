"""Persist the traveller's active saved route idea on the workspace session."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from trip_planner.app.services.auth import AuthenticatedUser
from trip_planner.app.services.workspace import (
    WorkspaceTripNotFoundError,
    _get_or_create_workspace_session_record,
    _get_owned_trip_record,
    _isoformat,
    get_workspace_payload,
)
from trip_planner.persistence.models.scenario import PersistedSavedScenario


def set_workspace_active_saved_scenario(
    db_session: Session,
    *,
    user: AuthenticatedUser,
    trip_id: str,
    saved_scenario_id: str,
    include_debug: bool = True,
) -> dict[str, Any]:
    record = _get_owned_trip_record(db_session, user=user, trip_id=trip_id)
    scenario_record = db_session.scalar(
        select(PersistedSavedScenario).where(
            PersistedSavedScenario.saved_scenario_id == saved_scenario_id
        )
    )
    if scenario_record is None or scenario_record.trip_id != trip_id:
        raise ValueError(
            f"Saved scenario '{saved_scenario_id}' is not available for trip '{trip_id}'."
        )

    session_record = _get_or_create_workspace_session_record(db_session, record=record)
    now = datetime.now(UTC)
    timestamp = _isoformat(now)
    session_record.current_saved_scenario_id = saved_scenario_id
    session_record.last_updated_at = timestamp
    record.updated_at = now
    db_session.commit()

    payload = get_workspace_payload(
        db_session,
        user=user,
        trip_id=trip_id,
        include_debug=include_debug,
    )
    if payload is None:
        raise WorkspaceTripNotFoundError(f"Trip '{trip_id}' was not found.")
    return payload
