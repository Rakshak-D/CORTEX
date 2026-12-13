"""Compile a trusted M1 inventory and separately verified booking terms."""

from collections import defaultdict
from fractions import Fraction as F
from .engine import Inventory
from .optimizer import Key, Review, Option, Leg, Cap, Problem, Gate, Goal, Refs
from .models import Record


class Release(Record):
    case_id: str
    placement: Key
    resolved: tuple[str, ...]
    refs: Refs


def from_inventory(
    inv: Inventory,
    *,
    offers: tuple[Option, ...] | None = None,
    capacity_per_outcome: F | None = None,
    shared: tuple[Cap, ...] = (),
    gates: tuple[Gate, ...] | None = None,
    minimum: int = 0,
    releases: dict[Key, Release] | None = None,
    goal: Goal | None = None,
) -> Problem:
    """Without signed offers, assume divisible spend at historical yield.

    releases must cite the review that resolved every outstanding condition for
    each placement. A signed offer alone never clears the underlying creative.
    """
    r = inv.request
    placements = {}
    caps = list(shared)
    scopes = defaultdict(list)
    generated = []
    for c in inv.candidates:
        key = c.scope.scope_id, c.ad_id
        if (
            key in placements
            or c.scope.case_id != r.case_id
            or not c.lines
            or any(
                x.cohort.case_id != r.case_id
                or x.evidence.ad.ad_source != "campaign"
                or x.evidence.ad.campaign_id != r.campaign_id
                or x.evidence.ad.ad_id != c.ad_id
                or x.evidence.scope != c.scope
                for x in c.lines
            )
        ):
            raise ValueError("invalid ownership")
        placements[key] = c
        scopes[key[0]].append(key)
        limit = c.active_limit.selected
        if limit:
            for capacity, amount in [
                (False, limit.cap_cents),
                (True, limit.remaining_capacity),
            ]:
                if amount is not None:
                    caps.append(
                        Cap(
                            name=("capacity " if capacity else "ad ") + limit.limit_id,
                            members=(key,),
                            maximum=amount,
                            capacity=capacity,
                            refs=(limit.limit_id,),
                        )
                    )
        if offers is not None:
            continue
        spend = sum(x.cohort.spend for x in c.lines)
        primary = c.metrics["max_confirmed_outcomes"]
        reviewed = c.metrics["secondary"]
        review = None
        if reviewed.status == "confirmed" and reviewed.value is not None:
            review = Review(
                numerator=sum(x.cohort.numerator for x in c.lines),
                total=sum(x.cohort.denominator for x in c.lines),
                refs=reviewed.refs,
            )
        count = int(primary.value or 0)
        leg = Leg(
            key=key,
            cents=1,
            outcomes=F(count, spend) if spend else F(),
            evidence_count=count,
            review=review,
            capacity_used=F(count, spend) * capacity_per_outcome
            if spend and capacity_per_outcome is not None
            else None,
            exposure=F(1, spend) if spend else F(1),
            unit_margin_cents=r.value_cents - (r.incentive_cents or 0)
            if r.value_cents is not None
            else None,
        )
        generated.append(
            Option(
                name="/".join(key),
                legs=(leg,),
                divisible=True,
                refs=primary.refs,
                blocked=()
                if spend and count and primary.status == "confirmed"
                else ("no mature historical yield",),
            )
        )
    for scope in inv.scopes:
        if scope.cap_cents is not None and scopes[scope.scope_id]:
            caps.append(
                Cap(
                    name="scope " + scope.scope_id,
                    members=tuple(sorted(scopes[scope.scope_id])),
                    maximum=scope.cap_cents,
                    refs=(scope.scope_id,),
                )
            )
    options = []
    for option in generated if offers is None else offers:
        blocked = list(option.blocked)
        legs = []
        refs = list(option.refs)
        clearance = []
        for leg in option.legs:
            if leg.key not in placements:
                raise ValueError("unknown placement")
            c = placements[leg.key]
            if not c.scope.eligible:
                blocked.append("ineligible scope")
            if c.active_limit.reason == "conflict":
                blocked.append("conflicting restrictions")
            if (
                c.active_limit.selected
                and c.active_limit.selected.remaining_capacity == 0
            ):
                blocked.append("closed capacity")
            history = c.metrics["max_confirmed_outcomes"]
            refs.extend(history.refs)
            count = int(history.value or 0) if history.status == "confirmed" else 0
            legs.append(leg.model_copy(update={"evidence_count": count}))
            release = (releases or {}).get(leg.key)
            cleared = (
                release
                and release.case_id == r.case_id
                and release.placement == leg.key
                and set(c.outstanding) <= set(release.resolved)
            )
            clearance.append(release.refs if cleared else ())
        options.append(
            option.model_copy(
                update=dict(
                    legs=tuple(legs),
                    blocked=tuple(blocked),
                    refs=tuple(dict.fromkeys(refs)),
                    clearance=tuple(ref for group in clearance for ref in group)
                    if all(clearance)
                    else (),
                )
            )
        )
    if gates is None:
        gates = (
            Gate(
                level="placement",
                op=r.secondary_operator,
                pct=r.secondary_limit_pct,
                refs=(r.case_id,),
            ),
        )
    # For divisible cost requests maximize outcomes at the available budget.
    return Problem(
        budget=r.budget_cents,
        goal=goal or ("net" if r.objective == "net_value" else "volume"),
        options=tuple(options),
        caps=tuple(caps),
        minimum=minimum,
        gates=gates,
        refs=(r.case_id,),
    )
