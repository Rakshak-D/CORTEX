from collections import defaultdict
from fractions import Fraction
from .models import Record, Request, Evidence, Brief, Scope
from .store import Tools
from .temporal import Policy, Selection, current, outcome, secondary, choose
from .metrics import Fact, Cohort, combine, rate, engagement, pool, meets


class Line(Record):
    evidence: Evidence
    outcome: Selection
    secondary: Selection
    funnel: dict[str, Fact]
    segments: dict[str, dict[str, Fact]]
    cohort: Cohort


class Candidate(Record):
    scope: Scope
    ad_id: str
    lines: tuple[Line, ...]
    active_limit: Selection
    metrics: dict[str, Fact]
    gate_formula: str
    gate_refs: tuple[str, ...]
    meets_limit: bool | None
    exclusions: tuple[str, ...]
    quantitative: bool
    outstanding: tuple[str, ...]
    authorized: bool = False


class Inventory(Record):
    request: Request
    brief: Brief
    scopes: tuple[Scope, ...]
    candidates: tuple[Candidate, ...]


def line(e: Evidence, r: Request, p: Policy) -> Line:
    d = e.history.delivery
    if (
        e.scope.case_id != r.case_id
        or e.ad.campaign_id != r.campaign_id
        or e.ad.ad_source != "campaign"
        or d.scope_id != e.scope.scope_id
        or d.ad_id != e.ad.ad_id
        or d.delivery_date > r.as_of
    ):
        raise ValueError("ownership or cutoff")
    reports = (
        *e.history.outcomes,
        *e.history.secondary,
        *e.history.segments,
        *e.history.assignments,
    )
    if any(x.delivery_id != d.delivery_id or x.reported_on > r.as_of for x in reports):
        raise ValueError("foreign or future evidence")
    if any(
        x.scope_id != d.scope_id
        or x.ad_id != d.ad_id
        or max(x.reported_on, x.effective_on) > r.as_of
        for x in e.limits
    ):
        raise ValueError("foreign or future restriction")
    a = outcome(e.history, r, p)
    b = secondary(e.history, r, p)
    u = a.selected
    v = b.selected
    refs = [r.case_id, d.scope_id, d.ad_id, d.delivery_id] + [
        x.report_id for x in (u, v) if x
    ]
    c = Cohort(
        case_id=r.case_id,
        delivery_id=d.delivery_id,
        population=p.population or d.scope_id,
        event=r.success_event,
        metric=r.secondary_metric,
        window=v.window_days if v else None,
        spend=d.spend_cents,
        count=u.count if u else None,
        numerator=v.numerator if v else None,
        denominator=v.denominator if v else None,
        primary_status=a.status,
        secondary_status=b.status,
        refs=tuple(refs),
    )
    funnel = {}
    for event in sorted({x.event for x in e.history.outcomes if x.stage == "funnel"}):
        step = choose(
            [x for x in e.history.outcomes if x.stage == "funnel" and x.event == event],
            lambda x: x.reported_on,
            {},
        )
        if step.selected:
            funnel[event] = rate(
                c.count,
                step.selected.count,
                refs + [step.selected.report_id],
                "100 * qualifying / funnel count",
                combine([a.status, step.status]),
            )
    return Line(
        evidence=e,
        outcome=a,
        secondary=b,
        cohort=c,
        funnel=funnel,
        segments={x.segment_report_id: engagement(x) for x in e.history.segments},
    )


def candidate(lines: list[Line], r: Request) -> Candidate:
    e = lines[0].evidence
    if any(
        x.cohort.case_id != r.case_id
        or x.evidence.ad != e.ad
        or x.evidence.scope != e.scope
        for x in lines
    ):
        raise ValueError("mixed placement")
    lim = current(e.limits, r)
    cap = lim.selected
    reasons = []
    pending = [
        "request terms, population and brief",
        "creative and placement clearance",
    ]
    if r.objective == "net_value" and r.value_cents is None:
        pending.append("resolve signed unit contribution and incentive treatment")
    if any(len({v.metric for v in x.evidence.history.secondary}) > 1 for x in lines):
        pending.append("check independent secondary gates")
    if e.limits:
        pending.append("interpret active limit terms")
    if not e.scope.eligible:
        reasons.append("ineligible scope")
    if e.scope.cap_cents == 0:
        reasons.append("scope closed")
    if lim.reason == "conflict":
        reasons.append("conflicting limits")
    if cap and cap.cap_cents == 0:
        reasons.append("ad closed")
    if cap and cap.remaining_capacity == 0:
        reasons.append("no capacity")
    if cap and cap.remaining_capacity:
        pending.append("translate capacity into supported bookings")
    cohorts = [x.cohort for x in lines]
    if len({x.window for x in cohorts}) > 1:
        reasons.append("incompatible review windows")
        cohorts = [
            x.model_copy(
                update=dict(
                    window=None,
                    numerator=None,
                    denominator=None,
                    secondary_status="unavailable",
                )
            )
            for x in cohorts
        ]
    metrics = pool(cohorts, r.value_cents, r.incentive_cents or 0)
    passed = meets(metrics["secondary"], r.secondary_operator, r.secondary_limit_pct)
    primary = metrics[r.objective]
    if primary.status != "confirmed":
        reasons.append("primary " + primary.status)
    elif primary.value is None or primary.value <= 0:
        reasons.append("no positive primary support")
    if metrics["max_confirmed_outcomes"].value == 0:
        reasons.append("no confirmed volume")
    if passed is not True:
        reasons.append(
            "secondary failed"
            if passed is False
            else "secondary " + metrics["secondary"].status
        )
    return Candidate(
        scope=e.scope,
        ad_id=e.ad.ad_id,
        lines=tuple(lines),
        active_limit=lim,
        metrics=metrics,
        gate_formula=f"100 * numerator {r.secondary_operator} {r.secondary_limit_pct} * denominator (confirmed, positive denominator)",
        gate_refs=metrics["secondary"].refs,
        meets_limit=passed,
        exclusions=tuple(reasons),
        quantitative=not reasons,
        outstanding=tuple(pending),
    )


def inventory(tools: Tools, policy: Policy = Policy()) -> Inventory:
    groups = defaultdict(list)
    r = tools.request
    for d in tools.deliveries():
        groups[d.scope_id, d.ad_id].append(
            line(tools.evidence(d.delivery_id), r, policy)
        )
    return Inventory(
        request=r,
        brief=tools.brief(),
        scopes=tools.scopes(),
        candidates=tuple(candidate(groups[k], r) for k in sorted(groups)),
    )


def divisible_baseline(inv: Inventory) -> dict[tuple[str, str], int]:
    """Diagnostic only. Ignores unresolved semantics and indivisibility."""
    left = inv.request.budget_cents
    used = defaultdict(int)
    plan = {}

    def priority(c):
        spend = sum(x.cohort.spend for x in c.lines)
        benefit = c.metrics[
            "net_value"
            if inv.request.objective == "net_value"
            else "max_confirmed_outcomes"
        ].value
        return (-Fraction(benefit, spend), c.scope.scope_id, c.ad_id)

    for c in sorted(
        (
            x
            for x in inv.candidates
            if x.quantitative and sum(y.cohort.spend for y in x.lines)
        ),
        key=priority,
    ):
        scope = c.scope.scope_id
        room = c.scope.cap_cents
        active = c.active_limit.selected
        amount = min(
            left,
            room - used[scope] if room is not None else left,
            active.cap_cents if active and active.cap_cents is not None else left,
        )
        if amount > 0:
            plan[scope, c.ad_id] = amount
            left -= amount
            used[scope] += amount
    return plan
