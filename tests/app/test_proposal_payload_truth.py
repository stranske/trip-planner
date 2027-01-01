"""The gate for issue 1846: send TPP what its rules read, and nothing invented.

Before this, every submission was blocked whatever the trip. TPP's fare and expense rules
fail on ABSENT data, and trip-planner never sent the lowest fare, the evidence flag or the
expense lines. It sent the traveller's flight as one "itinerary" line filed as `other`, the
placeholder "workspace" as the origin city, and the policy id as the department.

These tests capture the trip plan exactly as it would go over the wire, by intercepting the
TPP client, and assert on that — not on an internal helper.
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.app.tpp_intercept import TPP_SENT, seed_policy

_SENT = TPP_SENT


@pytest.fixture
def client(tpp_client: TestClient) -> TestClient:
    return tpp_client


def _business_trip(client: TestClient) -> str:
    response = client.post(
        "/api/trips",
        json={
            "title": "Chicago client review",
            "summary": "Quarterly review with the client team.",
            "mode": "business",
            "trip_frame": {
                "origin": "Seattle",
                "start_date": "2026-10-05",
                "end_date": "2026-10-07",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["trip"]["trip_id"])


_seed_policy = seed_policy


def _submit(client: TestClient, trip_id: str) -> Any:
    workspace = client.get(f"/api/workspace/{trip_id}").json()
    scenario_id = workspace["runtime_scenario_comparison"]["scenarios"][0]["scenario_id"]
    return client.post(
        f"/api/workspace/{trip_id}/proposal/submit", json={"scenario_id": scenario_id}
    )


def test_the_trip_plan_carries_what_tpp_rules_read(client: TestClient) -> None:
    trip_id = _business_trip(client)
    _seed_policy(client, trip_id)
    client.put(
        f"/api/workspace/{trip_id}/prices",
        json={
            "component": "transport",
            "amount": 486.0,
            "transport_category": "air",
            "note": "United.com economy",
            "lowest_amount": 470.0,
            "lowest_evidence_url": "https://fares.example/comparison",
            "evidence_attested": True,
            "cabin_class": "economy",
            "flight_hours": 4.5,
        },
    )
    client.put(
        f"/api/workspace/{trip_id}/prices",
        json={"component": "lodging", "amount": 612.0, "note": "Hyatt corporate rate"},
    )

    response = _submit(client, trip_id)
    assert response.status_code == 200, response.text
    assert _SENT, "no trip plan reached the TPP client"
    plan = _SENT[-1]

    assert plan["origin_city"] == "Seattle"
    assert plan["selected_fare"] == 486.0
    assert plan["flight_cost"] == 486.0
    assert plan["lowest_fare"] == 470.0
    assert plan["fare_evidence_attached"] is True
    assert plan["cabin_class"] == "economy"
    assert plan["flight_duration_hours"] == 4.5
    assert plan["transportation_mode"] == "air"
    assert plan["estimated_cost"] == pytest.approx(1098.0)
    assert {item["category"] for item in plan["expenses"]} == {"airfare", "lodging"}
    assert plan["comparable_hotels"] is None
    assert "department" not in plan
    assert "funding_source" not in plan


def test_an_absent_attestation_is_sent_as_absent_not_as_true(client: TestClient) -> None:
    """A rule that fails for want of evidence must keep failing until the traveller says so."""

    trip_id = _business_trip(client)
    _seed_policy(client, trip_id)
    client.put(
        f"/api/workspace/{trip_id}/prices",
        json={"component": "transport", "amount": 486.0, "transport_category": "air"},
    )

    assert _submit(client, trip_id).status_code == 200
    plan = _SENT[-1]
    assert plan["fare_evidence_attached"] is False
    assert plan["lowest_fare"] is None


@pytest.mark.parametrize(
    ("category", "flight_amount", "comparison_url", "expected_costs", "expected_lowest"),
    [
        ("air", None, None, {"airfare": 620.0}, None),
        ("ground", None, "https://fares.example/alternate", {"ground_transport": 620.0}, None),
        (
            "mixed",
            480.0,
            "https://fares.example/alternate",
            {"airfare": 480.0, "ground_transport": 140.0},
            480.0,
        ),
        ("air", None, "https://fares.example/selected#details", {"airfare": 620.0}, None),
        ("air", None, "https://FARES.example/selected", {"airfare": 620.0}, None),
        ("air", None, "https://fares.example:443/selected", {"airfare": 620.0}, None),
        ("mixed", None, None, {"other": 620.0}, None),
        (None, None, None, {"other": 620.0}, None),
    ],
    ids=[
        "air-only",
        "ground-only",
        "mixed",
        "selected-link-reused",
        "selected-link-host-case",
        "selected-link-default-port",
        "mixed-without-split",
        "legacy",
    ],
)
def test_weekly_review_carry_true_airfare_and_independent_quote_evidence_into_tpp_proposals(
    client: TestClient,
    category: str | None,
    flight_amount: float | None,
    comparison_url: str | None,
    expected_costs: dict[str, float],
    expected_lowest: float | None,
) -> None:
    trip_id = _business_trip(client)
    _seed_policy(client, trip_id)
    selected_url = "https://fares.example/selected"
    prices_path = f"/api/workspace/{trip_id}/prices"
    saved = client.put(
        prices_path,
        json={
            "component": "transport",
            "transport_category": category,
            "amount": 620.0,
            "flight_amount": flight_amount,
            "note": "Selected booking",
            "evidence_url": selected_url,
            "lowest_amount": (flight_amount or 620.0) if comparison_url else None,
            "lowest_evidence_url": comparison_url,
            "cabin_class": "business",
            "flight_hours": 8.5,
            "evidence_attested": True,
        },
    )
    assert saved.status_code == 200, saved.text
    transport = next(
        row
        for row in client.get(prices_path).json()["components"]
        if row["component"] == "transport"
    )
    assert transport["transport_category"] == category
    assert transport["flight_amount"] == flight_amount
    assert transport["lowest_evidence_url"] == comparison_url

    submitted = _submit(client, trip_id)
    assert submitted.status_code == 200, submitted.text
    plan = _SENT[-1]
    assert plan["selected_fare"] == plan["flight_cost"] == expected_costs.get("airfare")
    assert plan["expected_costs"] == plan["expense_breakdown"] == expected_costs
    assert {line["category"]: line["amount"] for line in plan["expenses"]} == expected_costs
    assert {line["category"] for line in plan["expenses"] if line.get("receipt_url")} == (
        {"airfare"} if "airfare" in expected_costs else set()
    )
    assert plan["estimated_cost"] == 620.0
    assert plan["lowest_fare"] == expected_lowest
    # An unclassified row withholds its airfare amount, not the flight facts saved beside it.
    has_flight = category != "ground"
    assert plan["fare_evidence_attached"] is (True if has_flight else None)
    assert plan["cabin_class"] == ("business" if has_flight else None)
    assert plan["flight_duration_hours"] == (8.5 if has_flight else None)

    proposal = client.get(f"/api/workspace/{trip_id}/proposal").json()["proposal_state"]["proposal"]
    assert proposal["cost_summary"]["category_estimates"] == expected_costs
    comparables = proposal["comparables"]
    if expected_lowest is None:
        assert comparables == []
    else:
        (comparable,) = comparables
        assert comparable["category"] == "airfare"
        assert comparable["estimated_cost"]["typical_amount"] == expected_lowest
        assert comparable["vendor"] != "Selected booking"
        assert f"Comparison fare link: {comparison_url}" in comparable["notes"]
        assert all(selected_url not in note for note in comparable["notes"])


@pytest.mark.parametrize(
    ("saved_facts", "expected"),
    [
        (
            {"cabin_class": "business", "flight_hours": 8.5, "evidence_attested": True},
            ("business", 8.5, True),
        ),
        ({"evidence_attested": True}, (None, None, True)),
        ({"cabin_class": "economy"}, ("economy", None, False)),
        ({"flight_hours": 8.5}, (None, 8.5, False)),
        ({}, (None, None, None)),
    ],
    ids=["all-facts", "attested-only", "cabin-only", "hours-only", "no-flight-facts"],
)
def test_an_unclassified_transport_price_keeps_its_saved_flight_facts(
    client: TestClient, saved_facts: dict[str, Any], expected: tuple[Any, ...]
) -> None:
    """Rows saved before transport_category existed have no category after the migration.

    Nobody said how much of the amount is airfare, so that stays unsent. The cabin, flight
    time and attestation are the traveller's own entries and do not depend on the split.
    """

    trip_id = _business_trip(client)
    _seed_policy(client, trip_id)
    saved = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={"component": "transport", "amount": 620.0, "lowest_amount": 600.0, **saved_facts},
    )
    assert saved.status_code == 200, saved.text

    assert _submit(client, trip_id).status_code == 200
    plan = _SENT[-1]
    assert (
        plan["cabin_class"],
        plan["flight_duration_hours"],
        plan["fare_evidence_attached"],
    ) == expected
    assert plan["selected_fare"] is None
    assert plan["lowest_fare"] is None
    assert plan["expected_costs"] == {"other": 620.0}


def test_an_unpriced_trip_is_refused_rather_than_sent_as_zero(client: TestClient) -> None:
    """The old path fell back to the budget cap or 0.0, and a $0 trip passes every spend rule."""

    trip_id = _business_trip(client)
    _seed_policy(client, trip_id)

    response = _submit(client, trip_id)
    assert response.status_code == 422, response.text
    assert "no price yet" in response.json()["detail"]
    assert _SENT == []


def test_a_missing_origin_is_sent_as_missing_not_as_a_placeholder(client: TestClient) -> None:
    """`home_airport` is a required internal field that falls back to "workspace"; that
    placeholder reached TPP as the city of departure. With no origin, send none."""

    response = client.post(
        "/api/trips",
        json={
            "title": "No origin given",
            "summary": "Client review.",
            "mode": "business",
            "trip_frame": {
                "start_date": "2026-10-05",
                "end_date": "2026-10-07",
                "duration_days": 3,
                "primary_regions": ["Chicago"],
            },
        },
    )
    assert response.status_code == 201, response.text
    trip_id = str(response.json()["trip"]["trip_id"])
    _seed_policy(client, trip_id)
    client.put(f"/api/workspace/{trip_id}/prices", json={"component": "lodging", "amount": 612.0})

    assert _submit(client, trip_id).status_code == 200
    plan = _SENT[-1]
    assert plan["origin_city"] is None
    assert "workspace" not in {str(value) for value in plan.values()}


def test_a_trip_the_planner_could_not_map_can_still_go_to_the_policy_check(
    client: TestClient,
) -> None:
    """Issue 1827: with no measured route there is no scenario, but the prices are the
    traveller's and so is the approval request. Nothing about the submission needs a route."""

    response = client.post(
        "/api/trips",
        json={
            "title": "Site visit",
            "summary": "Supplier audit.",
            "mode": "business",
            "trip_frame": {
                "origin": "Seattle",
                "start_date": "2026-10-05",
                "end_date": "2026-10-07",
                "duration_days": 3,
                "primary_regions": ["Zzqxwv Nonexistent Place"],
            },
        },
    )
    trip_id = str(response.json()["trip"]["trip_id"])
    _seed_policy(client, trip_id)
    client.put(f"/api/workspace/{trip_id}/prices", json={"component": "lodging", "amount": 400.0})
    workspace = client.get(f"/api/workspace/{trip_id}").json()
    assert workspace["runtime_scenario_comparison"]["scenarios"] == []

    submitted = client.post(f"/api/workspace/{trip_id}/proposal/submit", json={})

    assert submitted.status_code == 200, submitted.text
    assert len(_SENT) == 1


GOOGLE_FARE = "https://www.google.com/travel/flights/booking?tfs=CBwQAhoeEgoyMDI2LTEwLTA1"


def test_the_fare_link_is_kept_and_sent_with_the_airfare(client: TestClient) -> None:
    """Deep link plus paste: the traveller finds the fare on Google Flights through the link
    the Budget tab builds, and pastes back the fare and the page's link as evidence."""

    trip_id = _business_trip(client)
    _seed_policy(client, trip_id)
    saved = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={
            "component": "transport",
            "amount": 486.0,
            "transport_category": "air",
            "note": "Google Flights, United economy",
            "lowest_amount": 470.0,
            "lowest_evidence_url": "https://fares.example/alternate",
            "evidence_attested": True,
            "evidence_url": GOOGLE_FARE,
        },
    )
    assert saved.status_code == 200, saved.text
    transport = next(c for c in saved.json()["components"] if c["component"] == "transport")
    assert transport["evidence_url"] == GOOGLE_FARE

    assert _submit(client, trip_id).status_code == 200
    airfare = next(item for item in _SENT[-1]["expenses"] if item["category"] == "airfare")
    assert airfare["receipt_url"] == GOOGLE_FARE
    assert airfare.get("receipt_attached") is None

    proposal = client.get(f"/api/workspace/{trip_id}/proposal").json()["proposal_state"]["proposal"]
    lowest = next(
        item
        for item in proposal["comparables"]
        if item["label"] == "Lowest available fare (for comparison)"
    )
    assert all(GOOGLE_FARE not in note for note in lowest["notes"])
    chosen = next(item for item in proposal["selected_options"] if item["category"] == "airfare")
    assert GOOGLE_FARE in chosen["justification_refs"]


@pytest.mark.parametrize(
    "bad",
    [
        "javascript:alert(1)",
        "http://example.com/fare",
        "not a link",
        "https://[broken",
        "https://@",
    ],
)
def test_a_fare_link_must_be_a_web_address(client: TestClient, bad: str) -> None:
    trip_id = _business_trip(client)
    response = client.put(
        f"/api/workspace/{trip_id}/prices",
        json={"component": "transport", "amount": 486.0, "evidence_url": bad},
    )
    assert response.status_code in {400, 422}, bad
    prices = client.get(f"/api/workspace/{trip_id}/prices").json()
    transport = next(item for item in prices["components"] if item["component"] == "transport")
    assert transport["evidence_url"] is None
