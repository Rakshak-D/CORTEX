"""Apply measurement policy to visible histories, keeping explicit dispositions."""

from .models import Record, Outcome, Secondary, Limit, Status, History, Request


class Policy(Record):
    window_days: int | None = None
    required_definition: tuple[str, ...] = ()
    excluded_definition: tuple[str, ...] = (
        "operational dashboard",
        "operational export",
        "provisional estimate",
        "includes repeated household submissions",
    )
    population: str | None = None


class Selection(Record):
    selected: Outcome | Secondary | Limit | None
    status: Status
    rejected: dict[str, str]
    reason: str


def identity(row):
    return row.limit_id if isinstance(row, Limit) else row.report_id


def choose(rows, rank, rejected, partial=False):
    if not rows:
        return Selection(
            selected=None,
            status="unavailable",
            rejected=rejected,
            reason="no compatible visible record",
        )
    best = max(map(rank, rows))
    winners = [row for row in rows if rank(row) == best]
    for row in rows:
        if rank(row) != best:
            rejected[identity(row)] = "superseded"
    if len(winners) != 1:
        for row in winners:
            rejected[identity(row)] = "conflicting authority"
        return Selection(
            selected=None, status="unavailable", rejected=rejected, reason="conflict"
        )
    row = winners[0]
    status = "partial_window" if partial else "confirmed"
    if (
        isinstance(row, Outcome)
        and row.count is None
        or isinstance(row, Secondary)
        and row.numerator is None
    ):
        status = "pending" if row.settles_on else "unavailable"
    elif isinstance(row, Secondary) and not row.denominator:
        status = "unavailable"
    return Selection(
        selected=row,
        status=status,
        rejected=rejected,
        reason="latest compatible publication"
        if not isinstance(row, Limit)
        else "latest effective revision",
    )


def outcome(h: History, r: Request, policy: Policy) -> Selection:
    keep = []
    reject = {}
    for row in h.outcomes:
        if row.reported_on > r.as_of:
            continue
        definition = (row.measurement_definition or "").casefold()
        if row.delivery_id != h.delivery.delivery_id:
            raise ValueError("wrong delivery")
        if row.stage != "outcome" or row.event != r.success_event:
            reject[row.report_id] = "different event or stage"
        elif any(t.casefold() in definition for t in policy.excluded_definition):
            reject[row.report_id] = "incompatible population or authority"
        elif row.count is not None and not all(
            t.casefold() in definition for t in policy.required_definition
        ):
            reject[row.report_id] = "missing required definition"
        else:
            keep.append(row)

    # A lower-authority refresh cannot displace a signed reconciliation.
    # A later unresolved review still withdraws assurance.
    def authoritative(row):
        text = (row.measurement_definition or "").casefold()
        return text.startswith(("signed ", "final ", "reconciled "))

    signed = [x.reported_on for x in keep if authoritative(x)]
    if signed:
        for row in keep:
            if (
                row.reported_on >= max(signed)
                and row.count is not None
                and not authoritative(row)
            ):
                reject[row.report_id] = "lower authority than signed reconciliation"
        keep = [row for row in keep if row.report_id not in reject]
    return choose(keep, lambda x: x.reported_on, reject)


def secondary(h: History, r: Request, policy: Policy) -> Selection:
    keep = []
    reject = {}
    for row in h.secondary:
        if row.reported_on > r.as_of:
            continue
        if row.delivery_id != h.delivery.delivery_id:
            raise ValueError("wrong delivery")
        if row.metric != r.secondary_metric:
            reject[row.report_id] = "other measure"
        else:
            keep.append(row)
    windows = {x.window_days for x in keep}
    target = policy.window_days
    if target is None and len(windows) > 1:
        reject.update({x.report_id: "ambiguous window" for x in keep})
        return choose([], lambda x: x.reported_on, reject)
    partial = False
    if target is not None:
        if target not in windows and any(w < target for w in windows):
            target = max(w for w in windows if w < target)
            partial = True
        reject.update(
            {x.report_id: "different window" for x in keep if x.window_days != target}
        )
        keep = [x for x in keep if x.window_days == target]
    return choose(keep, lambda x: x.reported_on, reject, partial)


def current(limits: tuple[Limit, ...], r: Request) -> Selection:
    return choose(
        [x for x in limits if max(x.effective_on, x.reported_on) <= r.as_of],
        lambda x: (x.effective_on, x.reported_on),
        {},
    )
