"""Exact search over signed blocks and one-cent increments. No external solver."""

from collections import defaultdict
from fractions import Fraction as F
from typing import Literal, Annotated
from pydantic import Field, NonNegativeInt, PositiveInt, model_validator
from .models import Record, Operator
from .metrics import bounds, Fact

Key = tuple[str, str]  # scope, ad
Refs = Annotated[tuple[str, ...], Field(min_length=1)]
Goal = Literal["volume", "efficiency", "net"]


class Review(Record):
    numerator: NonNegativeInt
    total: PositiveInt
    unresolved: NonNegativeInt = 0
    refs: Refs

    def interval(self):
        return bounds(self.numerator, self.unresolved, self.total, F(100), self.refs)[
            :2
        ]

    @model_validator(mode="after")
    def check(self):
        if self.numerator + self.unresolved > self.total:
            raise ValueError("invalid fixed cohort")
        return self


class Leg(Record):
    key: Key
    cents: PositiveInt
    outcomes: F
    evidence_count: NonNegativeInt
    review: Review | None
    # Multiplier for the fixed review counts in a blended rollout.
    exposure: F = F(1)
    unit_margin_cents: F | None = None
    capacity_used: F | None = None

    @model_validator(mode="after")
    def check(self):
        if (
            self.outcomes < 0
            or self.exposure <= 0
            or (self.capacity_used is not None and self.capacity_used < 0)
        ):
            raise ValueError("invalid leg")
        return self


class Option(Record):
    name: str
    legs: Annotated[tuple[Leg, ...], Field(min_length=1)]
    divisible: bool = False
    # Each occupied slot can be sold once, including overlapping bundles.
    slots: tuple[str, ...] = ()
    refs: Refs
    clearance: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()

    @model_validator(mode="after")
    def check(self):
        if any(not ref.strip() for ref in self.clearance):
            raise ValueError("blank approval source")
        if self.divisible and (
            len(self.legs) != 1 or self.legs[0].cents != 1 or self.slots
        ):
            raise ValueError("divisible options use one cent and no exclusive slots")
        return self


class Cap(Record):
    name: str
    members: Annotated[tuple[Key, ...], Field(min_length=1)]
    maximum: NonNegativeInt
    capacity: bool = False
    refs: Refs


class Gate(Record):
    level: Literal["placement", "scope", "portfolio"]
    op: Operator
    pct: F
    refs: Refs
    fixed_bounds: bool = False


class Problem(Record):
    budget: NonNegativeInt
    goal: Goal
    options: tuple[Option, ...]
    caps: tuple[Cap, ...] = ()
    gates: tuple[Gate, ...]
    minimum: NonNegativeInt = 0
    refs: Refs

    @model_validator(mode="after")
    def check(self):
        if len({x.name for x in self.options}) != len(self.options):
            raise ValueError("duplicate option")
        if not self.gates or any(not 0 <= g.pct <= 100 for g in self.gates):
            raise ValueError("missing or invalid secondary gate")
        return self


class Constraint(Record):
    label: str
    coefficients: tuple[F, ...]
    maximum: F
    refs: Refs

    def used(self, qty):
        return sum((a * b for a, b in zip(self.coefficients, qty, strict=True)), F())


def _compile(p, options, diagnostic):
    reasons = {o.name: list(o.blocked) for o in options}
    rows = []

    def add(label, coefficients, maximum, refs):
        rows.append(
            Constraint(
                label=label,
                coefficients=tuple(coefficients),
                maximum=maximum,
                refs=refs,
            )
        )

    add("budget", [sum(leg.cents for leg in o.legs) for o in options], p.budget, p.refs)
    for o in options:
        failures = reasons[o.name]
        if not o.clearance and not diagnostic:
            failures.append("unresolved authorization")
        for leg in o.legs:
            if leg.evidence_count < p.minimum:
                failures.append("minimum confirmed outcomes")
            if p.goal == "net" and leg.unit_margin_cents is None:
                failures.append("missing signed margin")
            if leg.review is None:
                failures.append("missing review")
            elif leg.review.unresolved and not all(g.fixed_bounds for g in p.gates):
                failures.append("unresolved review")
    for slot in sorted({s for o in options for s in o.slots}):
        add(
            "exclusive " + slot,
            [int(slot in o.slots) for o in options],
            1,
            tuple(r for o in options if slot in o.slots for r in o.refs),
        )
    for cap in sorted(p.caps, key=lambda c: c.name):
        terms = []
        for o in options:
            amount = F()
            for leg in o.legs:
                if leg.key not in cap.members:
                    continue
                if cap.capacity and leg.capacity_used is None:
                    reasons[o.name].append("unknown capacity usage: " + cap.name)
                else:
                    amount += leg.capacity_used if cap.capacity else leg.cents
            terms.append(amount)
        add(cap.name, terms, cap.maximum, cap.refs)
    for gate in sorted(
        p.gates, key=lambda x: (x.level, x.op, x.pct, x.fixed_bounds, x.refs)
    ):

        def group(leg):
            return (
                leg.key
                if gate.level == "placement"
                else (leg.key[0],)
                if gate.level == "scope"
                else ()
            )

        for key in sorted({group(leg) for o in options for leg in o.legs}):
            coefficients = []
            refs = list(gate.refs)
            for o in options:
                value = F()
                for leg in o.legs:
                    review = leg.review
                    if group(leg) != key or not review:
                        continue
                    refs.extend(review.refs)
                    # Worst possible numerator for the requested direction.
                    n = review.numerator + (review.unresolved if gate.op == "<=" else 0)
                    delta = 100 * n - gate.pct * review.total
                    value += leg.exposure * (delta if gate.op == "<=" else -delta)
                coefficients.append(value)
            add(
                f"{gate.level} {key} worst % {gate.op} {gate.pct}",
                coefficients,
                0,
                tuple(dict.fromkeys(refs)),
            )
    return rows, reasons


def _nested(order, rows):
    """Uniform-cost nested caps form a laminar matroid on cent copies."""
    sets = []
    for row in rows:
        members = {i for i in order if row.coefficients[i] > 0}
        if not members:
            continue
        if len({row.coefficients[i] for i in members}) != 1 or any(
            row.coefficients[i] < 0 for i in order
        ):
            return False
        if any(t & members and not (t <= members or members <= t) for t in sets):
            return False
        sets.append(members)
    return True


def _search(rows, limits, prices, benefits):
    """Enumerate quantities in descending benefit/cent order.

    Each suffix can offset a positive rate violation only by its remaining
    negative coefficients. A fractional budget relaxation bounds benefit.
    """
    order = sorted(
        (i for i, q in enumerate(limits) if q), key=lambda i: -benefits[i] / prices[i]
    )
    n = len(order)
    best = (F(), 0)
    winner = [0] * len(limits)
    qty = [0] * len(limits)
    if all(prices[i] == 1 for i in order) and _nested(order, rows):
        for i in order:
            if benefits[i] <= 0:
                break
            qty[i] = min(
                [limits[i]]
                + [
                    (r.maximum - r.used(qty)) // r.coefficients[i]
                    for r in rows
                    if r.coefficients[i] > 0
                ]
            )
        return qty
    suffix = [[F() for _ in rows] for _ in range(n + 1)]
    for k in reversed(range(n)):
        i = order[k]
        suffix[k] = [
            s + min(0, row.coefficients[i] * limits[i])
            for row, s in zip(rows, suffix[k + 1])
        ]

    def visit(k, remaining, score, spent):
        nonlocal best, winner
        if k == n:
            if (score, -spent) > best:
                best = (score, -spent)
                winner = qty.copy()
            return
        i = order[k]
        low, high = 0, limits[i]
        for row, room, offset in zip(rows, remaining, suffix[k + 1]):
            a = row.coefficients[i]
            if a > 0:
                high = min(high, (room - offset) // a)
            elif a < 0:
                low = max(low, -((offset - room) // a))
            elif room < offset:
                return
        next_rate = (
            max(F(), benefits[order[k + 1]] / prices[order[k + 1]])
            if k + 1 < n
            else F()
        )
        if low > high:
            return
        if k + 1 == n:
            low = high = high if benefits[i] > 0 else low
        for count in range(high, low - 1, -1):
            total = score + benefits[i] * count
            cost = spent + prices[i] * count
            upper = total + (rows[0].maximum - cost) * next_rate
            if upper < best[0] or (upper == best[0] and cost >= -best[1]):
                if upper < best[0] and benefits[i] >= 0:
                    break
                continue
            qty[i] = count
            visit(
                k + 1,
                [
                    room - row.coefficients[i] * count
                    for row, room in zip(rows, remaining)
                ],
                total,
                cost,
            )
        qty[i] = 0

    visit(0, [row.maximum for row in rows], F(), 0)
    return winner


class OptionResult(Record):
    option: Option
    quantity: int
    reason: tuple[str, ...]
    additional_unit_blockers: tuple[str, ...]
    unit_outcomes: F
    unit_price: int
    contribution_cents: F | None
    benefit_per_cent: F | None
    review_bounds: tuple[tuple[Fact, Fact] | None, ...]


class Check(Record):
    row: Constraint
    used: F
    slack: F


class Certificate(Record):
    goal: Goal
    minimum: int
    refs: Refs
    formula: str
    options: tuple[OptionResult, ...]
    constraints: tuple[Check, ...]


class Decision(Record):
    diagnostic: bool
    spent_cents: int
    remaining_cents: int
    outcomes: F
    net_cents: F | None
    cost_per_outcome_cents: F | None
    allocations: tuple[tuple[str, str, int], ...]
    certificate: Certificate


def solve(p: Problem, *, diagnostic=False) -> Decision:
    """Diagnostic results are counterfactual and never authorize any spend."""
    options = sorted(p.options, key=lambda o: o.name)
    rows, reasons = _compile(p, options, diagnostic)
    prices = [sum(leg.cents for leg in o.legs) for o in options]
    volume = [sum(leg.outcomes for leg in o.legs) for o in options]
    net = [
        sum(leg.outcomes * (leg.unit_margin_cents or 0) - leg.cents for leg in o.legs)
        for o in options
    ]
    limits = [
        0 if reasons[o.name] else p.budget // price if o.divisible else 1
        for o, price in zip(options, prices)
    ]
    for row in rows:
        if all(a >= 0 for a in row.coefficients):
            for i, a in enumerate(row.coefficients):
                if a:
                    limits[i] = min(limits[i], row.maximum // a)
    benefit = net if p.goal == "net" else volume
    qty = _search(rows, limits, prices, benefit)

    def dot(values):
        return sum((a * b for a, b in zip(values, qty)), F())

    # Fractional objective: a strictly positive improvement raises the ratio.
    if p.goal == "efficiency" and dot(prices):
        while True:
            ratio = dot(volume) / dot(prices)
            gain = [v - ratio * c for v, c in zip(volume, prices)]
            better = _search(rows, limits, prices, gain)
            if not any(better):
                break
            qty = better
    spent = int(dot(prices))
    outcomes = dot(volume)
    usage = [row.used(qty) for row in rows]
    if any(u > r.maximum for u, r in zip(usage, rows)):
        raise ArithmeticError("infeasible certificate")
    allocations = defaultdict(int)
    details = []
    for i, o in enumerate(options):
        if qty[i]:
            for leg in o.legs:
                allocations[leg.key] += qty[i] * leg.cents
        blockers = [
            row.label
            for row, u in zip(rows, usage)
            if u + row.coefficients[i] > row.maximum
        ]
        if qty[i] and not o.divisible:
            blockers.append("single booking already selected")
        margin_known = all(leg.unit_margin_cents is not None for leg in o.legs)
        benefit_known = p.goal != "net" or margin_known
        if benefit_known and benefit[i] <= 0 and not qty[i]:
            blockers.append("nonpositive direct benefit")
        why = reasons[o.name] or (
            ["selected by optimal " + p.goal]
            if qty[i]
            else blockers or ["no objective improvement or deterministic tie"]
        )
        details.append(
            dict(
                option=o,
                quantity=qty[i],
                reason=why,
                additional_unit_blockers=blockers,
                unit_outcomes=volume[i],
                unit_price=prices[i],
                contribution_cents=net[i] * qty[i] if margin_known else None,
                benefit_per_cent=benefit[i] / prices[i] if benefit_known else None,
                review_bounds=[
                    leg.review.interval() if leg.review else None for leg in o.legs
                ],
            )
        )
    return Decision(
        diagnostic=diagnostic,
        spent_cents=spent,
        remaining_cents=p.budget - spent,
        outcomes=outcomes,
        cost_per_outcome_cents=F(spent) / outcomes if outcomes else None,
        net_cents=dot(net)
        if all(
            not q or all(leg.unit_margin_cents is not None for leg in o.legs)
            for q, o in zip(qty, options)
        )
        else None,
        allocations=tuple((*k, v) for k, v in sorted(allocations.items())),
        certificate=dict(
            goal=p.goal,
            minimum=p.minimum,
            refs=p.refs,
            options=details,
            formula="sum(quantity * leg outcomes), net = sum(outcomes * unit margin - price), efficiency = outcomes / cents",
            constraints=[
                dict(row=row, used=u, slack=row.maximum - u)
                for row, u in zip(rows, usage)
            ],
        ),
    )
