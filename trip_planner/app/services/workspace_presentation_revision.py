"""Revision identity for the workspace planner option presentation."""

from __future__ import annotations

import secrets
from typing import Any

_REVISION_KEYS = (
    "option_set_id",
    "surfaced_option_ids",
    "bundle_ids_by_option",
    "lodging_base_counts",
)


class WorkspaceStalePresentationError(ValueError):
    """Raised when planner feedback targets an outdated workspace option presentation."""


def workspace_panel_presentation_id(trip_id: str) -> str:
    return f"presentation:{trip_id}:workspace-panel:{secrets.token_hex(8)}"


def current_presentation_snapshot(recent_option_presentations: list[Any] | None) -> dict[str, Any]:
    if not recent_option_presentations:
        return {}
    presentation = recent_option_presentations[0]
    return presentation if isinstance(presentation, dict) else {}


def require_matching_presentation(
    recent_option_presentations: list[Any] | None, *, presentation_id: str
) -> dict[str, Any]:
    current = current_presentation_snapshot(recent_option_presentations)
    current_id = current.get("presentation_id")
    if not current_id or presentation_id != current_id:
        raise WorkspaceStalePresentationError(
            "Workspace planner presentation is stale; refresh the workspace before submitting feedback."
        )
    return current


def stamp_presentation_revision(
    previous: dict[str, Any] | None, presentation: dict[str, Any], *, trip_id: str
) -> dict[str, Any]:
    """Give the presentation a new ID whenever what the traveler sees behind an ID changes."""
    if (
        previous is not None
        and previous.get("presentation_id")
        and all(previous.get(key) == presentation.get(key) for key in _REVISION_KEYS)
    ):
        return presentation
    revision = {
        key: value for key, value in presentation.items() if key != "accepted_evidence_option_ids"
    }
    revision["presentation_id"] = workspace_panel_presentation_id(trip_id)
    return revision
