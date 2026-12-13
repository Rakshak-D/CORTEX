"""A proposed experiment never consumes today's rollout allocation."""

from datetime import date, timedelta
from pydantic import NonNegativeInt, PositiveInt
from .models import Record
from .optimizer import Decision, Refs


class Arm(Record):
    media_cents: NonNegativeInt
    required: PositiveInt
    available: NonNegativeInt
    per_day: NonNegativeInt
    refs: Refs


class Experiment(Record):
    arms: tuple[Arm, Arm]
    setup_cents: NonNegativeInt
    start: date
    delay_days: NonNegativeInt
    deadline: date | None = None
    refs: Refs
    approved: bool = False


def assess(plan: Decision, test: Experiment) -> dict:
    cost = sum(a.media_cents for a in test.arms) + test.setup_cents
    balance = plan.remaining_cents
    samples = all(a.available >= a.required and a.per_day for a in test.arms)
    days = (
        max((a.required + a.per_day - 1) // a.per_day for a in test.arms)
        if samples
        else None
    )
    ready = test.start + timedelta(days=days + test.delay_days) if samples else None
    timing = bool(ready and ready <= test.deadline) if test.deadline else None
    return dict(
        estimated_cost_cents=cost,
        available_for_test_cents=balance,
        headroom_cents=balance - cost,
        fits_budget=cost <= balance,
        sample_ok=samples,
        delivery_days=days,
        ready=ready,
        fits_deadline=timing,
        feasible=test.approved
        and not plan.diagnostic
        and cost <= balance
        and samples
        and timing is not False,
        terms=test,
        rollout_refs=tuple(
            dict.fromkeys(
                (
                    *plan.certificate.refs,
                    *(
                        ref
                        for item in plan.certificate.options
                        if item.quantity
                        for ref in item.option.refs
                    ),
                )
            )
        ),
        formula="sum(arm costs) + setup vs budget - rollout; start + max(ceil(required/daily)) + reporting days",
    )
