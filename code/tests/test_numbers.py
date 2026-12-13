from fractions import Fraction as F
import pytest
from cortex.metrics import (
    economics,
    bounds,
    project,
    difference,
    meets,
    rate,
    pool,
    Cohort,
)
from cortex.models import cents

REF = ["source"]


@pytest.mark.parametrize("op", ["<=", ">="])
def test_equality_and_no_display_rounding(op):
    assert meets(rate(47, 50, REF), op, F(94))
    assert not meets(rate(940001 if op == "<=" else 939999, 1000000, REF), op, F(94))
    assert meets(rate(0, 10, REF), "<=", F(0))
    assert meets(rate(None, 10, REF, status="pending"), op, F(94)) is None


def test_missing_and_zero():
    assert rate(0, 0, REF).status == "unavailable"
    assert rate(None, 20, REF).value is None
    assert rate(0, 20, REF).value == 0
    zero = economics(1000, 0, REF, 500)
    assert zero["max_confirmed_outcomes"].status == "confirmed"
    assert zero["cost_per_outcome"].status == "unavailable"
    assert zero["net_value"].value == -1000
    assert (
        economics(1000, None, REF, status="pending")["max_confirmed_outcomes"].value
        is None
    )
    with pytest.raises(ValueError):
        rate(1, 2, [])


def test_economics():
    assert cents("0.29") == 29
    with pytest.raises(ValueError):
        cents("1.001")
    m = economics(1000, 3, REF, 600, 50)
    assert m["net_value"].value == 650
    assert m["contribution_per_dollar"].value == F(13, 20)
    assert m["cost_per_outcome"].value == F(1000, 3)
    assert project(999, 3, 1000, REF).value == 2
    assert project(999, 3, 0, REF).status == "unavailable"
    assert all(v.refs and v.formula for v in m.values())


def test_uncertainty():
    low, high, room = bounds(1, 2, 100, F(3), REF)
    assert (low.value, high.value, room.value) == (1, 3, 2)
    assert high.status == "projected"
    assert difference(high, low).value == 2
    assert bounds(4, 0, 100, F(3), REF)[2].value == -1
    with pytest.raises(ValueError):
        bounds(9, 2, 10, F(10), REF)


def test_pool():
    a = Cohort(
        case_id="k",
        delivery_id="a",
        population="p",
        event="sale",
        metric="loss",
        window=7,
        spend=50,
        count=1,
        numerator=1,
        denominator=2,
        primary_status="confirmed",
        secondary_status="confirmed",
        refs=("a",),
    )
    b = a.model_copy(
        update=dict(delivery_id="b", numerator=0, denominator=8, refs=("b",))
    )
    p = pool([a, b])
    assert p["secondary"].value == 10 and p["secondary"].refs == ("a", "b")
    assert p["cost_per_outcome"].value == 50
    for field, val in [
        ("population", "q"),
        ("event", "click"),
        ("window", 3),
        ("case_id", "other"),
        ("metric", "refund"),
    ]:
        with pytest.raises(ValueError):
            pool([a, b.model_copy(update={field: val})])
    assert (
        pool([a, b.model_copy(update=dict(count=None, primary_status="pending"))])[
            "cost_per_outcome"
        ].value
        is None
    )
