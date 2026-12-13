"""Request and response shapes for human-entered trip prices."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TripPriceComponent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component: str
    label: str
    currency: str
    #: None when nobody has priced this component. Never 0.0 as a stand-in for absent.
    typical_amount: float | None = None
    note: str = ""
    transport_category: str | None = None
    flight_amount: float | None = None
    lowest_amount: float | None = None
    lowest_evidence_url: str | None = None
    evidence_attested: bool = False
    cabin_class: str | None = None
    flight_hours: float | None = None
    evidence_url: str | None = None
    price_source: dict[str, str] | None = None


class TripPriceTotal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    typical_amount: float
    currency: str
    price_source: dict[str, str]


class TripPricesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    components: list[TripPriceComponent]
    total: TripPriceTotal | None = None
    priced_component_count: int
    unpriced_component_count: int


class TripPriceUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component: str
    #: Omit or send null to withdraw a figure that turned out to be wrong.
    amount: float | None = None
    # An omitted currency means preserve the existing component's stated unit.
    # New components still default to USD in the service layer.
    currency: str | None = None
    note: str = Field(default="", max_length=400)
    #: air | ground | mixed. When omitted there is no documented transport category.
    transport_category: str | None = None
    #: Airfare included in a mixed transport total.
    flight_amount: float | None = None
    #: Lowest fare available for the same journey, as the traveller found it.
    lowest_amount: float | None = None
    #: Link to the independent comparison fare.
    lowest_evidence_url: str | None = Field(default=None, max_length=500)
    #: The traveller states they hold fare evidence (e.g. a screenshot) for the approver.
    evidence_attested: bool = False
    #: economy | premium_economy | business | first, from the traveller's quote.
    cabin_class: str | None = None
    #: Longest flight's duration in hours, from the traveller's itinerary.
    flight_hours: float | None = None
    #: https link to the fare chosen (Google Flights or the airline), as fare evidence.
    evidence_url: str | None = Field(default=None, max_length=500)
