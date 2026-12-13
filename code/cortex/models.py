"""Immutable source records. All currency fields with a _cents suffix are integral."""

from datetime import date
from typing import Literal
from fractions import Fraction
from pydantic import BaseModel, ConfigDict, model_validator, NonNegativeInt


def cents(v):
    n = Fraction(str(v)) * 100
    if n.denominator != 1:
        raise ValueError("sub-cent amount")
    return int(n)


Money = NonNegativeInt
Operator = Literal["<=", ">="]
Status = Literal["confirmed", "pending", "partial_window", "unavailable", "projected"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Monetary(Record):
    """Normalize raw USD once. Serialized evidence already carries cents."""

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, data):
        if not isinstance(data, dict):
            return data
        data = data.copy()
        for source, target in (
            ("budget_usd", "budget_cents"),
            ("outcome_value_usd", "value_cents"),
            ("incentive_cost_usd", "incentive_cents"),
            ("max_spend_usd", "cap_cents"),
            ("spend_usd", "spend_cents"),
        ):
            if source in data:
                if target in data:
                    raise ValueError("ambiguous money units")
                value = data.pop(source)
                data[target] = None if value is None else cents(value)
        return data


class Request(Monetary):
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_cents: Money
    objective: Literal["cost_per_outcome", "max_confirmed_outcomes", "net_value"]
    success_event: str
    value_cents: Money | None
    incentive_cents: Money | None
    secondary_metric: str
    secondary_operator: Operator
    secondary_limit_pct: Fraction


class Brief(Record):
    campaign_id: str
    path: str
    text: str


class Scope(Monetary):
    scope_id: str
    case_id: str | None
    eligible: bool | None
    cap_cents: Money | None
    country: str
    region: str | None
    audience: str
    platform: str
    channel: str
    device: str | None
    os: str | None
    language: str | None
    age_band: str | None


class Ad(Record):
    ad_id: str
    campaign_id: str
    ad_copy: str | None
    cta: str | None
    media_path: str
    ad_source: Literal["campaign", "peer"]
    brand: str


class Asset(Record):
    ad_id: str
    path: str
    position: int


class Delivery(Monetary):
    delivery_id: str
    scope_id: str
    delivery_date: date
    impressions: NonNegativeInt
    clicks: NonNegativeInt
    interactions: NonNegativeInt | None
    video_starts: NonNegativeInt | None
    spend_cents: Money
    ad_id: str


class Published(Record):
    reported_on: date


class Limit(Published, Monetary):
    limit_id: str
    scope_id: str
    ad_id: str
    cap_cents: Money | None
    remaining_capacity: NonNegativeInt | None
    effective_on: date
    reason: str


class Report(Published):
    report_id: str
    delivery_id: str
    settles_on: date | None


class Outcome(Report):
    event: str
    stage: Literal["funnel", "outcome"]
    count: NonNegativeInt | None
    measurement_definition: str | None


class Secondary(Report):
    metric: str
    numerator: NonNegativeInt | None
    denominator: NonNegativeInt | None
    window_days: NonNegativeInt


class Assignment(Published):
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str


class Segment(Published):
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: NonNegativeInt
    playbacks_at_end: NonNegativeInt
    cta_clicks: NonNegativeInt | None


class History(Record):
    delivery: Delivery
    outcomes: tuple[Outcome, ...]
    secondary: tuple[Secondary, ...]
    assignments: tuple[Assignment, ...]
    segments: tuple[Segment, ...]


class Evidence(Record):
    scope: Scope
    ad: Ad
    assets: tuple[Asset, ...]
    history: History
    limits: tuple[Limit, ...]
