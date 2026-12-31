"""TPP interception shared by the app tests (see `tpp_client` in conftest.py).

State lives here, not in conftest.py: pytest imports conftest under its own module name,
so a list defined there and imported by a test module would be a second, empty copy.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from trip_planner.integrations.tpp.contracts import TPPResponseEnvelope

TPP_SENT: list[dict[str, Any]] = []


def _blocked_response(request: Any) -> TPPResponseEnvelope:
    return TPPResponseEnvelope.from_dict(
        {
            "operation": request.operation,
            "request_id": request.request_id,
            "correlation_id": request.correlation_id.to_dict(),
            "transport_pattern": "sync",
            "execution_status": {"state": "accepted", "terminal": False, "summary": "queued"},
            "result_payload": {"execution_id": "exec-test", "queue_state": "queued"},
        }
    )


def seed_policy(client: TestClient, trip_id: str) -> None:
    response = client.post(f"/api/workspace/{trip_id}/policy/sync", json={})
    assert response.status_code == 200, response.text


def save_current_policy(client: TestClient, trip_id: str) -> None:
    """Import the standard fixture policy, current as of now: live submission needs one."""
    fixture = json.loads(
        (
            Path(__file__).resolve().parents[1]
            / "fixtures/integrations/tpp/policy/standard_policy_sync.json"
        ).read_text(encoding="utf-8")
    )
    now = datetime.now(UTC)
    freshness = fixture["response"]["result_payload"]["freshness"]
    freshness["captured_at"] = now.isoformat().replace("+00:00", "Z")
    freshness["fresh_until"] = (now + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    imported = client.put(
        f"/api/workspace/{trip_id}/policy",
        json={"request": fixture["request"], "response": fixture["response"]},
    )
    assert imported.status_code == 200, imported.text
