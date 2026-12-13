"""Independent brute force uses direct totals, not compiled solver rows."""

from datetime import date
from fractions import Fraction as F
from itertools import product
from random import Random
import pytest
from cortex.optimizer import Option, Leg, Gate, Problem, Review, Cap, solve
from cortex.experiment import Arm, Experiment, assess

REF = ("signed",)


def leg(name, cost, n, bad=0, total=10, *, unresolved=0, margin=2, capacity=None):
    return Leg(
        key=(name, "ad"),
        cents=cost,
        outcomes=n,
        evidence_count=10,
        unit_margin_cents=margin,
        capacity_used=capacity,
        review=Review(numerator=bad, total=total, unresolved=unresolved, refs=REF),
    )


def offer(name, *legs, slots=(), clear=True, div=False):
    return Option(
        name=name,
        legs=legs,
        slots=slots,
        refs=REF,
        clearance=REF if clear else (),
        divisible=div,
    )


def gate(level="placement", limit=10, op="<=", fixed=False):
    return Gate(level=level, op=op, pct=limit, fixed_bounds=fixed, refs=REF)


def problem(*options, budget=12, gates=None, goal="volume", caps=(), minimum=0):
    return Problem(
        options=options,
        budget=budget,
        gates=gates or (gate(),),
        goal=goal,
        caps=caps,
        minimum=minimum,
        refs=REF,
    )


def test_overlap_and_local_vs_portfolio():
    a = offer("first", leg("a", 6, 12, 3, 20), slots=("a",))
    b = offer("second", leg("b", 6, 8, 1, 20), slots=("b",))
    bundle = offer(
        "bundle", leg("a", 4, 10, 1, 12), leg("b", 5, 7, 1, 18), slots=("a", "b")
    )
    combined = gate("portfolio")
    plan = solve(problem(a, b, bundle, budget=30, gates=(combined,)))
    assert plan.outcomes == 20 and plan.spent_cents == 12
    assert any("exclusive" in s for s in plan.certificate.options[0].reason)
    local = solve(problem(bundle, b, a, budget=30, gates=(combined, gate("scope", 12))))
    assert local.outcomes == 17 and local.spent_cents == 9
    assert len(local.allocations) == 2
    assert solve(problem(a, b, bundle, budget=5)).spent_cents == 0


def test_crossing_shared_and_capacity():
    a, b, c = [
        offer(k, leg(k, 1, n, capacity=F(1, 2)), div=True)
        for k, n in zip("abc", (5, 4, 4))
    ]

    def cap(keys, limit, ops=False):
        return Cap(
            name=keys,
            members=tuple((k, "ad") for k in keys),
            maximum=limit,
            capacity=ops,
            refs=REF,
        )

    p = problem(a, b, c, caps=(cap("ab", 5), cap("ac", 5), cap("c", 2, True)))
    result = solve(p)
    assert result.outcomes == 37 and result.spent_cents == 9
    assert result == solve(problem(c, b, a, caps=p.caps[::-1], gates=p.gates[::-1]))
    assert all(x.slack >= 0 for x in result.certificate.constraints)
    assert (
        solve(
            problem(offer("x", leg("a", 1, 5)), caps=(cap("a", 1, True),))
        ).spent_cents
        == 0
    )


def test_fixed_cohort_and_minimum():
    a = offer("one", leg("a", 9, 10, 1, 30, unresolved=2))
    assert not solve(problem(a)).spent_cents
    for op, pct in [("<=", 10), (">=", F(10, 3))]:
        assert (
            solve(
                problem(a, gates=(gate("placement", pct, op, True),), minimum=10)
            ).spent_cents
            == 9
        )
    assert not solve(problem(a, gates=(gate(fixed=True),), minimum=11)).spent_cents
    assert not solve(
        problem(a, gates=(gate(limit=F(999, 100), fixed=True),))
    ).spent_cents
    assert not solve(
        problem(a, gates=(gate(limit=4, op=">=", fixed=True),))
    ).spent_cents


def test_objectives_and_clearance():
    a = offer("a", leg("a", 3, 4, margin=0), slots=("single",))
    b = offer("b", leg("b", 9, 8, margin=3), slots=("single",))
    assert solve(problem(a, b, goal="efficiency")).cost_per_outcome_cents == F(3, 4)
    assert solve(problem(a, b)).outcomes == 8
    assert solve(problem(a, b, goal="net")).net_cents == 15
    assert solve(problem(a, goal="net")).spent_cents == 0
    blocked = problem(offer("unsafe", leg("x", 3, 4), clear=False))
    assert not solve(blocked).spent_cents
    assert solve(blocked, diagnostic=True).diagnostic
    with pytest.raises(ValueError):
        problem(a, a)


def test_experiment():
    plan = solve(problem(offer("a", leg("a", 4, 2))))
    arm = Arm(media_cents=3, required=7, available=7, per_day=4, refs=REF)
    t = Experiment(
        arms=(arm, arm.model_copy(update=dict(per_day=3))),
        setup_cents=2,
        start=date(2026, 1, 1),
        delay_days=2,
        deadline=date(2026, 1, 6),
        approved=True,
        refs=REF,
    )
    ok = assess(plan, t)
    assert ok["feasible"] and ok["delivery_days"] == 3 and ok["headroom_cents"] == 0
    assert plan.remaining_cents == 8
    for change in [
        dict(setup_cents=3),
        dict(approved=False),
        dict(deadline=date(2026, 1, 5)),
        dict(arms=(arm, arm.model_copy(update=dict(available=6)))),
        dict(arms=(arm, arm.model_copy(update=dict(per_day=0)))),
    ]:
        assert not assess(plan, t.model_copy(update=change))["feasible"]
    assert (
        assess(plan, t.model_copy(update=dict(deadline=None)))["fits_deadline"] is None
    )


def oracle(p):
    best = F()
    winners = {(0,) * len(p.options)}
    for counts in product(
        *(range(p.budget + 1 if x.divisible else 2) for x in p.options)
    ):
        picked = [x for x, n in zip(p.options, counts) for _ in range(n)]
        slots = [s for x in picked for s in x.slots]
        if len(set(slots)) != len(slots):
            continue
        legs = [leg for x in picked for leg in x.legs]
        cost = sum(x.cents for x in legs)
        if not cost or cost > p.budget:
            continue
        if any(
            sum(
                x.capacity_used if cap.capacity else x.cents
                for x in legs
                if x.key in cap.members
            )
            > cap.maximum
            for cap in p.caps
        ):
            continue
        valid = True
        for g in p.gates:
            groups = {}
            for x in legs:
                key = {"placement": x.key, "scope": x.key[0], "portfolio": None}[
                    g.level
                ]
                groups.setdefault(key, []).append(x.review)
            for reviews in groups.values():
                rate = F(
                    100
                    * sum(
                        r.numerator + (r.unresolved if g.op == "<=" else 0)
                        for r in reviews
                    ),
                    sum(r.total for r in reviews),
                )
                if rate > g.pct if g.op == "<=" else rate < g.pct:
                    valid = False
        if valid:
            n = sum(x.outcomes for x in legs)
            score = {
                "volume": n,
                "efficiency": n / cost,
                "net": sum(x.outcomes * x.unit_margin_cents for x in legs) - cost,
            }[p.goal]
            if score > best:
                winners = set()
                best = score
            if score == best:
                winners.add(counts)
    return best, winners


@pytest.mark.parametrize("goal", ["volume", "efficiency", "net"])
def test_random_oracle(goal):
    rng = Random({"volume": 812, "net": 813, "efficiency": 814}[goal])
    for _ in range(150):
        choices = []
        for i in range(4):
            divisible = i < 2 and rng.choice([True, False])
            legs = [
                leg(
                    rng.choice("abc"),
                    1 if divisible else rng.randint(1, 5),
                    rng.randint(1, 6),
                    rng.randint(0, 7),
                    10,
                    margin=rng.randint(-1, 4),
                    unresolved=rng.randint(0, 2),
                    capacity=rng.randint(1, 3),
                )
                for _ in range(1 if divisible else rng.randint(1, 2))
            ]
            choices.append(
                offer(
                    str(i),
                    *legs,
                    slots=() if divisible else (rng.choice("xy"),),
                    div=divisible,
                )
            )
        caps = tuple(
            Cap(
                name=keys,
                members=tuple((k, "ad") for k in keys),
                maximum=rng.randint(1, 7),
                capacity=rng.choice([True, False]),
                refs=REF,
            )
            for keys in ("ab", "bc")
        )
        gates = tuple(
            gate(level, rng.randint(10, 80), rng.choice(["<=", ">="]), True)
            for level in rng.choice(
                [("portfolio",), ("placement",), ("portfolio", "scope")]
            )
        )
        p = problem(
            *choices, goal=goal, budget=rng.randint(2, 8), caps=caps, gates=gates
        )
        sol = solve(p)
        score = {
            "volume": sol.outcomes,
            "net": sol.net_cents,
            "efficiency": sol.outcomes / sol.spent_cents if sol.spent_cents else 0,
        }[goal]
        best, winners = oracle(p)
        assert score == best, p
        assert tuple(x.quantity for x in sol.certificate.options) in winners
        assert (
            sum(x[2] for x in sol.allocations)
            == sol.spent_cents
            == p.budget - sol.remaining_cents
        )
        assert type(sol).model_validate_json(sol.model_dump_json()) == sol
        assert sol == solve(
            p.model_copy(update=dict(options=p.options[::-1], caps=p.caps[::-1]))
        )
