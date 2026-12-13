"""Values are exact. All monetary inputs and monetary results use cents."""

from fractions import Fraction as F
from math import floor
from .models import Record, Status, Operator, Segment


class Fact(Record):
    value: F | None
    unit: str
    status: Status
    formula: str
    refs: tuple[str, ...]


def fact(value, unit, formula, refs, status="confirmed") -> Fact:
    if not refs:
        raise ValueError("missing provenance")
    if value is None and status == "confirmed":
        status = "unavailable"
    return Fact(
        value=value,
        unit=unit,
        status=status,
        formula=formula,
        refs=tuple(dict.fromkeys(refs)),
    )


def rate(
    n: int | None,
    d: int | None,
    refs,
    formula="100 * numerator / denominator",
    status="confirmed",
) -> Fact:
    return fact(
        F(100 * n, d) if n is not None and d else None, "percent", formula, refs, status
    )


def meets(x: Fact, op: Operator, limit: F) -> bool | None:
    if x.unit != "percent" or op not in ("<=", ">="):
        raise ValueError("invalid rate gate")
    if x.status not in ("confirmed", "projected") or x.value is None:
        return None
    return x.value <= limit if op == "<=" else x.value >= limit


def economics(
    spend: int,
    n: int | None,
    refs,
    value: int | None = None,
    incentive: int = 0,
    status="confirmed",
) -> dict[str, Fact]:
    net = (
        n * (value - incentive) - spend if value is not None and n is not None else None
    )
    return {
        "max_confirmed_outcomes": fact(
            n, "count", "sum of distinct delivery qualifying counts", refs, status
        ),
        "cost_per_outcome": fact(
            F(spend, n) if n else None,
            "cents",
            "matched spend / qualifying count",
            refs,
            status,
        ),
        "net_value": fact(
            net, "cents", "count * (unit value - incentive) - spend", refs, status
        ),
        "contribution_per_dollar": fact(
            F(net, spend) if net is not None and spend else None,
            "ratio",
            "net value / matched spend",
            refs,
            status,
        ),
    }


def project(price: int, n: int, spend: int, refs) -> Fact:
    if min(price, n, spend) < 0:
        raise ValueError("negative projection input")
    return fact(
        price * n // spend if spend else None,
        "count",
        "floor(price * qualifying / spend)",
        refs,
        "projected" if spend else "unavailable",
    )


def bounds(
    failures: int, unresolved: int, total: int, limit: F, refs
) -> tuple[Fact, Fact, Fact]:
    if min(failures, unresolved) < 0 or failures + unresolved > total or total <= 0:
        raise ValueError("invalid cohort")
    return (
        rate(
            failures, total, refs, "100 * observed failures / fixed total", "projected"
        ),
        rate(
            failures + unresolved,
            total,
            refs,
            "100 * (observed + unresolved) / fixed total",
            "projected",
        ),
        fact(
            floor(F(limit) * total / 100) - failures,
            "count",
            "floor(limit_pct * total / 100) - observed failures",
            refs,
        ),
    )


def difference(a: Fact, b: Fact) -> Fact:
    if a.unit != b.unit or a.unit != "percent":
        raise ValueError("rates required")
    v = a.value - b.value if a.value is not None and b.value is not None else None
    return fact(
        v,
        "percentage_points",
        f"({a.formula}) - ({b.formula})",
        a.refs + b.refs,
        combine([a.status, b.status]),
    )


def engagement(s: Segment) -> dict[str, Fact]:
    return {
        "cta": rate(
            s.cta_clicks,
            s.playbacks_at_start,
            [s.segment_report_id],
            "100 * CTA clicks / playbacks at start",
        ),
        "retention": rate(
            s.playbacks_at_end,
            s.playbacks_at_start,
            [s.segment_report_id],
            "100 * playbacks at end / playbacks at start",
        ),
    }


def combine(states):
    return next(
        (
            s
            for s in ("unavailable", "pending", "partial_window", "projected")
            if s in states
        ),
        "confirmed",
    )


class Cohort(Record):
    case_id: str
    delivery_id: str
    population: str
    event: str
    metric: str
    window: int | None
    spend: int
    count: int | None
    numerator: int | None
    denominator: int | None
    primary_status: Status
    secondary_status: Status
    refs: tuple[str, ...]


def pool(rows: list[Cohort], value=None, incentive=0) -> dict[str, Fact]:
    if not rows or len({x.delivery_id for x in rows}) != len(rows):
        raise ValueError("empty or repeated delivery")
    if len({(x.case_id, x.population, x.event, x.metric, x.window) for x in rows}) != 1:
        raise ValueError("incompatible cohorts")
    refs = tuple(k for row in rows for k in row.refs)

    def total(field):
        values = [getattr(row, field) for row in rows]
        return None if None in values else sum(values)

    result = economics(
        total("spend"),
        total("count"),
        refs,
        value,
        incentive,
        combine([x.primary_status for x in rows]),
    )
    result["secondary"] = rate(
        total("numerator"),
        total("denominator"),
        refs,
        "100 * sum(numerators) / sum(denominators)",
        combine([x.secondary_status for x in rows]),
    )
    return result
