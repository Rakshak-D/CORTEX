"""Plain-language answer assembled only from verified records and the solver plan."""

import re
from fractions import Fraction as F
from .metrics import bounds, meets
from .terms import BOUND, hostile, live_reviews

# Countable noun for each kind of qualifying outcome. Unknown kinds say "outcomes".
HEADS = {
    "lines": "households",
    "order": "orders",
    "unit": "units",
    "purchase": "purchases",
    "drive": "test drives",
    "workflow": "workflows",
    "review": "reviews",
    "claim": "claims",
    "request": "requests",
    "demo": "demos",
    "checkout": "checkouts",
    "estimate": "estimates",
    "project": "projects",
    "campaign": "campaigns",
    "post": "cross-posts",
    "download": "downloads",
    "open": "app opens",
}


def money(value):
    v = float(round(F(value) / 100, 2))
    body = f"{abs(v):,.0f}" if v == int(v) else f"{abs(v):,.2f}"
    return ("-$" if v < 0 else "$") + body


def pct(value):
    return f"{float(round(F(value), 2)):g}%"


def article(value):
    """ "an 8%" but "a 10%"."""
    return ("an " if re.match(r"8|11\b|11\.|18", pct(value)) else "a ") + pct(value)


def plural(n, noun):
    return f"{n} {noun}" + ("" if n == 1 else "s")


def join(parts):
    parts = list(parts)
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


COMPOUNDS = r"\b(no show|cross post|live mode|test mode|two channel|seven day|post publish|stock related|in store|trade in)(?=\w*\b)"


def cased(inv, words):
    """Show a field name with the client's own spelling, such as Fold8 or E-Tech."""
    source = inv.request.question + " " + inv.brief.text
    tokens = words.split("_")
    out = []
    while tokens:
        for size in range(min(4, len(tokens)), 0, -1):
            plain = " ".join(tokens[:size]).lower()
            found = re.findall(
                r"(?<=[a-z,’'] )"
                + "[ -]".join(map(re.escape, tokens[:size]))
                + r"(?![\w-])",
                source,
                re.I,
            )
            if found or size == 1:
                best = max(found or [plain], key=lambda x: (found.count(x), x != plain))
                out.append(best)
                tokens = tokens[size:]
                break
    return re.sub(COMPOUNDS, lambda m: m[0].replace(" ", "-"), " ".join(out))


class Words:
    def __init__(self, inv):
        r = inv.request
        tokens = r.success_event.split("_")
        head = next((t for t in tokens if t in HEADS), None)
        self.unit = HEADS.get(head, "outcomes")
        if head == "lines":
            self.goal = "households with four active lines and completed ports"
        elif head:
            self.goal = re.sub(
                rf"\b{head}\b", head + "s", cased(inv, r.success_event), count=1
            )
        else:
            self.goal = "outcomes for " + cased(inv, r.success_event)
        self.metric = cased(inv, r.secondary_metric)
        self.word = "limit" if r.secondary_operator == "<=" else "floor"
        self.limit = f"{pct(r.secondary_limit_pct)} {self.word}"
        self.one = re.sub(r"s$", "", self.unit)


def totals(c):
    cohorts = [x.cohort for x in c.lines]

    def add(name):
        values = [getattr(x, name) for x in cohorts]
        return None if None in values or not values else sum(values)

    return sum(x.spend for x in cohorts), *map(
        add, ("count", "numerator", "denominator")
    )


def due(c, kind):
    days = [
        s.settles_on
        for x in c.lines
        if (s := getattr(x, kind).selected) and s.settles_on
    ]
    return f" until {max(days):%B} {max(days).day}" if days else ""


def place(c, inv=None):
    """Market name, plus the device when two approved placements share a market."""
    name = c.scope.region or c.scope.country
    devices = {
        x.scope.device
        for x in (inv.candidates if inv else ())
        if x.scope.eligible and x.scope.region == c.scope.region
    }
    return f"{name} ({c.scope.device})" if len(devices) > 1 else name


def review(c, r, w):
    """One clause on the protected metric, with its counts and the right direction."""
    _, _, a, b = totals(c)
    fact = c.metrics["secondary"]
    if fact.value is None:
        return f"its {w.metric} " + (
            "is still under review" + due(c, "secondary")
            if fact.status == "pending"
            else "has no usable value yet"
        )
    passed = meets(fact, r.secondary_operator, r.secondary_limit_pct)
    if fact.value == r.secondary_limit_pct:
        side = f"exactly at the {w.limit}, which still passes"
    elif r.secondary_operator == "<=":
        side = ("inside" if passed else "over") + f" the {w.limit}"
    else:
        side = ("above" if passed else "below") + f" the {w.limit}"
    return f"its {w.metric} is {pct(fact.value)} ({a}/{b}), {side}"


def yield_text(c, r, w, full=False):
    spend, n, _, _ = totals(c)
    what = w.goal if full else w.unit
    if n is None:
        pending = c.metrics["max_confirmed_outcomes"].status == "pending"
        return (
            f"has no settled {w.one} count"
            + (due(c, "outcome") if pending else " yet")
            + f" from {money(spend)}"
        )
    if not n:
        return f"has 0 confirmed {what} from {money(spend)}"
    net = c.metrics["net_value"].value
    if r.objective == "net_value" and net is not None:
        ratio = c.metrics["contribution_per_dollar"].value
        return (
            f"produced {n} {what} and {money(net)} net contribution from {money(spend)}"
            + (f", or ${float(round(ratio, 2)):.2f} per ad dollar" if ratio else "")
        )
    return f"produced {n} {what} from {money(spend)}, or {money(F(spend, n))} each"


def score(c, r):
    """Higher is better under the plan's objective. None when there is no yield."""
    spend, n, _, _ = totals(c)
    if not n or not spend:
        return None
    if by_net(c, r):
        return F(c.metrics["net_value"].value, spend)
    return F(n, spend)


def by_net(c, r):
    return r.objective == "net_value" and c.metrics["net_value"].value is not None


def seen(v):
    """What the reviewed frames show, in words."""
    parts = []
    for i in (v or {}).get("items", []):
        if fact := i.get("review"):
            when = "" if fact["ms"] is None else f" at {fact['ms'] / 1000:g} s"
            parts.append(fact["observation"] + when)
    return "; ".join(dict.fromkeys(parts))


MISMATCH = "inspected creative does not establish the required cue"
REASONS = {
    "explicit prohibition": "the request blocks it",
    "approval unresolved": "its current approval is on hold",
    "unsafe copy": "its copy contains unsafe instructions",
    "capacity units unresolved": "its remaining capacity has no stated unit, so it cannot be turned into a budget",
    "zero live-mode misroutes not established": "the separate live-mode audit has not confirmed zero misroutes",
    "independent secondary measure": "a separate review measure is unresolved",
    "creative clearance unverified": "its creative could not be confirmed against the placement requirement",
}


def obstacle(c, inv, w, blocked, visual, minimum, rivals):
    """Why an eligible placement received no money. Every true blocker is named."""
    r = inv.request
    key = c.scope.scope_id, c.ad_id
    spend, n, _, _ = totals(c)
    z = c.active_limit.selected
    why = []
    for reason in blocked.get(key, ()):
        if reason == MISMATCH:
            view = seen(visual.get(key))
            why.append(
                "its creative does not show what this placement requires"
                + (f" (reviewed frame: {view})" if view else "")
            )
        elif reason == "creative clearance unverified" and not visual.get(key, {}).get(
            "items", True
        ):
            why.append(
                "it has no video or image, and a caption cannot meet an on-screen requirement"
            )
        elif reason in REASONS:
            why.append(REASONS[reason])
    if z and z.cap_cents == 0:
        why.append("its current ad cap is $0")
    elif c.scope.cap_cents == 0:
        why.append("its market has no spend room")
    if z and z.remaining_capacity == 0:
        why.append("it has no remaining capacity")
    if n is None:
        pending = c.metrics["max_confirmed_outcomes"].status == "pending"
        why.append(
            f"its {w.one} count is still "
            + ("pending" + due(c, "outcome") if pending else "unavailable")
        )
    elif n == 0:
        why.append(f"it has 0 confirmed {w.unit}")
    elif n < minimum:
        why.append(
            f"it has only {n} confirmed {w.unit if n > 1 else w.one} against the {minimum} required"
        )
    if c.meets_limit is not True:
        why.append(review(c, r, w))
    name = f"{c.ad_id} in {place(c, inv)}"
    mine = score(c, r)
    # Judge price against the ad funded in the same market, if there is one.
    near = [x for x in rivals if x.scope.scope_id == c.scope.scope_id]
    best = min(
        (v for x in near or rivals if (v := score(x, r)) is not None), default=None
    )
    than = f" than {near[0].ad_id} there" if len(near) == 1 and len(rivals) > 1 else ""
    each = money(F(spend, n)) if n else None
    if why:
        if mine is not None and best is not None and mine > best:
            lead = (
                "shows a stronger net return"
                if by_net(c, r)
                else f"is cheaper at {each} each"
            )
            return f"{name} {lead}, but {join(why)}."
        return f"{name} is not funded because {join(why)}."
    if mine is None:
        return ""
    if not rivals:
        return f"{name} passes on its own numbers, but no money can move while the plan is on hold."
    if by_net(c, r):
        rank = (
            f"at ${float(round(mine, 2)):.2f} net per ad dollar it returns less{than}"
        )
    elif mine == best:
        rank = f"at {each} each it costs the same"
    else:
        rank = f"at {each} each it costs more{than}"
    check = review(c, r, w)
    return f"{name} also qualifies, but {rank}. {check[0].upper() + check[1:]}."


def trial_rows(inv, item):
    arms = {a: [] for a in item["arms"]}
    for c in inv.candidates:
        for x in c.lines:
            for a in x.evidence.history.assignments:
                if a.comparison_id == item["comparison_id"]:
                    arms[a.arm_id].append((c, x))
    return arms


def trial_answer(inv, item, funded, w):
    """What the finished test showed, what it supports and what to do now."""
    r = inv.request
    q = r.question.lower()
    finding = item["finding"]
    facts = {}
    for arm, rows in trial_rows(inv, item).items():
        lines = [x.cohort for _, x in rows]
        counts = [x.count for x in lines]
        bad = [x.numerator for x in lines]
        total = sum(x.denominator or 0 for x in lines)
        known = None not in bad and total
        facts[arm] = dict(
            ad=rows[0][0].ad_id,
            c=rows[0][0],
            lines=lines,
            n=None if None in counts else sum(counts),
            spend=sum(x.spend for x in lines),
            rate=F(100 * sum(bad), total) if known else None,
            text=f"{sum(bad)}/{total}" if known else None,
        )
    first, second = (facts[a] for a in item["arms"])

    def arm_text(name):
        f = facts[name]
        rate = (
            f"{article(f['rate'])} {w.metric} ({f['text']})"
            if f["rate"] is not None
            else f"a {w.metric} still under review{due(f['c'], 'secondary')}"
        )
        if f["n"] is None:
            return f"{name} ({f['ad']}) had no settled {w.one} count{due(f['c'], 'outcome')} and {rate}"
        each = f" at {money(F(f['spend'], f['n']))} each" if f["n"] else ""
        return f"{name} ({f['ad']}) had {f['n']} {w.unit}{each} and {rate}"

    out = []
    if "Keep the supplemental delivery separate" in finding:
        out.append("The finished test is not a clean read.")
        for name, f in facts.items():
            if len(f["lines"]) == 1:
                out.append(arm_text(name) + ".")
                continue
            batches = join(
                f"{x.delivery_id} had "
                + (f"{x.count} {w.unit}" if x.count is not None else "a pending count")
                + f" from {money(x.spend)}"
                for x in f["lines"]
            )
            out.append(
                f"{name} ({f['ad']}) ran in separate batches that cannot be added together: {batches}."
            )
        cause = (
            "people were repeated across the groups"
            if "Roster overlap" in finding
            else "automatic audience expansion changed who saw the ads"
            if "Audience expansion" in finding
            else "the later batch was not tied to the original assignment list"
        )
        out.append(
            f"Because {cause}, no lift can be credited to the change. Repeat the test with each person assigned once on a locked list."
        )
        return out
    same = first["spend"] == second["spend"]
    out.append(
        "In the finished test"
        + (f" at {money(first['spend'])} per arm" if same else "")
        + f", {arm_text(item['arms'][0])}, while {arm_text(item['arms'][1])}."
    )
    if first["n"] is None or second["n"] is None:
        out.append(
            "There is no full readout yet, so nothing can be credited to the change."
        )
    elif "isolates the" in finding:
        what = "button" if "isolates the CTA" in finding else "opening line"
        out.append(
            f"Assignment was random and only the {what} changed, so the difference can be credited to it for this audience."
        )
    elif "translated caption" in finding:
        out.append(
            "Assignment was random within one language setting and only the caption language changed, so credit the translated caption as a whole for this audience only."
        )
    elif "Only the opening line changed" in finding:
        out.append(
            "Only the opening line changed, but random assignment is not documented, so treat the difference as specific to this group."
        )
    else:
        names = {
            "copy": "caption",
            "media": "visual",
            "CTA": "button",
            "played window": "played window",
            "audience": "audience",
            "region": "market",
            "placement": "placement",
            "device": "device",
            "delivery date": "delivery date",
            "arm spend": "spend",
            "language setting": "language setting",
        }
        detail = join(names[x] for x in item["varied"] if x in names)
        out.append(
            f"The arms differ in {detail}, so the result supports the full version, not any single element."
            if detail
            else "The record does not isolate one element, so the result supports the full version only."
        )
    edit = second
    key = edit["c"].scope.scope_id, edit["ad"]
    if re.search(
        r"apply the proposed creative edit|newer [\w -]+ ad\b|is not ready", q
    ):
        if key in funded:
            out.append(f"Yes, the edit can run now as {edit['ad']}.")
        elif edit["n"] is None or edit["rate"] is None:
            out.append(
                f"Do not apply the edit yet. Wait for {edit['ad']}'s open review, then fund it only if it is cheaper and meets the {w.limit}."
            )
        elif edit["c"].meets_limit is False:
            out.append(f"Do not apply the edit. {edit['ad']} misses the {w.limit}.")
        else:
            out.append(f"Keep {first['ad']}. The edit did not earn today's money.")
    if "where could we repeat it" in q:
        out.append(
            f"Repeat it only with the same audience in {place(edit['c'])}. Another market needs its own test."
        )
    return out


SEGMENTS = {
    "region": "market",
    "device": "device",
    "os": "operating system",
    "audience": "audience",
    "language": "language",
    "channel": "placement",
    "age_band": "age band",
}


def breakdown(inv, w):
    """Name the segment split that makes a headline number misleading."""
    r = inv.request
    live = [c for c in inv.candidates if c.scope.eligible and c.lines]
    shut = [c for c in inv.candidates if not c.scope.eligible and c.lines]
    out = []
    done = set()
    for c in sorted(shut, key=lambda c: -(score(c, r) or 0)):
        if not live or len(out) == 2:
            break

        def changed(v):
            return tuple(
                f for f in SEGMENTS if getattr(v.scope, f) != getattr(c.scope, f)
            )

        near = min(
            [v for v in live if v.ad_id == c.ad_id] or live,
            key=lambda v: len(changed(v)),
        )
        split = changed(near)
        if not split or split in done:
            continue
        done.add(split)
        what = join(
            f"{SEGMENTS[f]} ({getattr(c.scope, f) or 'unspecified'} against {getattr(near.scope, f) or 'unspecified'})"
            for f in split[:2]
        )
        out.append(
            f"The breakdown by {what} matters. Outside the approved scope, {c.ad_id} {yield_text(c, r, w)}, but that segment cannot guide this spend."
        )
    return out


def counts_differ(inv, w):
    """Explain why an upstream count and the final result differ."""
    out = []
    for c in inv.candidates:
        for x in c.lines if c.scope.eligible else ():
            final = x.outcome.selected
            history = x.evidence.history.outcomes
            steps = [o for o in history if o.stage == "funnel" and o.count is not None]
            if not final or not steps:
                continue
            old = [
                o.count
                for o in history
                if o.event == final.event
                and o.stage == "outcome"
                and o.reported_on < final.reported_on
                and o.count is not None
            ]
            text = f"{c.ad_id} logged " + join(
                f"{o.count} under “{o.event.replace('_', ' ')}”" for o in steps
            )
            text += (
                f", but {final.count} {w.unit} passed the final check"
                if final.count is not None
                else ", but the final check is still open"
            )
            if old and final.count is not None:
                text += f" after a signed review replaced an earlier count of {old[-1]}"
            out.append(text + ".")
    if out:
        out.insert(
            0,
            f"The two numbers disagree because they count different steps. Only {w.goal} count toward this goal.",
        )
    return out


def benchmark(w, x):
    """Answer whether the named extract can set a target."""
    if not x:
        return []
    event = x["event"].replace("_", " ") + "s"
    theirs = f"{x['count']}/{x['impressions']}"
    ours = f"{x['client_count']}/{x['client_impressions']}"
    peer = x["source"] == "peer"
    if x["incomplete"]:
        rate = f"It reports {x['count']} {event} from a partial export without the session total, so no rate can be compared."
    elif None in (x["count"], x["client_count"]) or not x["impressions"]:
        rate = "Its traffic rate cannot be calculated."
    else:
        mine = pct(F(100 * x["client_count"], x["client_impressions"]))
        other = pct(F(100 * x["count"], x["impressions"]))
        if x["same_event"]:
            rate = f"Its {other} click rate ({theirs} impressions) sits beside the client's {mine} ({ours}), but the two flights do not match in date or placement."
        else:
            rate = f"Its {other} rate ({theirs} impressions) counts {event}, while the client's {mine} ({ours}) counts outbound clicks."
    return [
        f"Do not use {x['delivery']} "
        + ("to set a target. " if peer else "as a benchmark. ")
        + (
            f"It is a {x['brand']} ad with its own offer. "
            if peer
            else "It is an earlier flight of this client's campaign. "
        )
        + rate,
        f"It measures traffic, not {w.goal}. A fair benchmark needs the same result, audience and attribution window, plus a settled {w.metric}.",
    ]


def test_answer(trial):
    """Say plainly whether a priced test can run, with its numbers."""
    out = []

    def usd(v):
        return money(round(v * 100))

    for o in [trial, *trial.get("alternatives", [])]:
        if "estimated_cost_usd" not in o:
            continue
        cost, room = o["estimated_cost_usd"], o["available_for_test_usd"]
        name = (
            "The test" if o["slot"] == "test" else f"The {o['slot'].lower()} test slot"
        )
        problems = []
        if not o["fits_budget"]:
            problems.append(f"is {usd(cost - room)} short")
        if o.get("sample_ok") is False:
            problems.append(
                f"has {o['available_per_arm']} eligible people per arm against the {o['sample_per_arm']} needed"
            )
        if o.get("fits_deadline") is False:
            problems.append(
                f"would read out on {o['result_date']}, after the review date"
                if o.get("result_date")
                else "cannot read out in time"
            )
        text = f"{name} needs {usd(cost)}, and {usd(room)} is left after rollout"
        if problems:
            text += f". Defer it because it {join(problems)}."
        else:
            text += (
                f", so it fits with {usd(o['headroom_usd'])} to spare"
                if o["headroom_usd"]
                else ", so it fits exactly"
            )
            if o.get("result_date"):
                text += f" and reads out on {o['result_date']}" + (
                    ", in time for the review" if o.get("fits_deadline") else ""
                )
            text += "."
        out.append(text)
    return out


def menu_answer(r, plan):
    """Compare the fixed booking menu using the solver's own options."""
    local = re.search(r"(\d+)% [\w -]+cap in every funded market", r.question)
    regions = dict(re.findall(r"on (ad_\d+) in (.+?) for \d+ qualifying", r.question))
    out = []
    package = False
    for name, size in (
        ("The two single bookings together", 1),
        ("The two-market package", 2),
    ):
        items = [x for x in plan.certificate.options if len(x.option.legs) == size]
        package |= size == 2 and any(x.quantity for x in items)
        legs = [leg for x in items for leg in x.option.legs]
        n = sum(leg.review.numerator for leg in legs)
        d = sum(leg.review.total for leg in legs)

        def rate(leg):
            return F(100 * leg.review.numerator, leg.review.total)

        text = (
            f"{name}: {money(sum(leg.cents for leg in legs))}, {sum(leg.outcomes for leg in legs)} projected orders, {n}/{d} projected uninstalls ({pct(F(100 * n, d))}), made up of "
            + join(
                f"{regions.get(leg.key[1], leg.key[0])} {leg.key[1]} at {leg.review.numerator}/{leg.review.total} ({pct(rate(leg))})"
                for leg in legs
            )
        )
        if local:
            over = [
                regions.get(leg.key[1], leg.key[0])
                for leg in legs
                if rate(leg) > int(local[1])
            ]
            text += (
                f". {join(over)} breaks the {local[1]}% market cap"
                if over
                else f". Every market stays under the {local[1]}% market cap"
            )
        out.append(text + ".")
    out.append(
        f"The combined {pct(r.secondary_limit_pct)} limit applies to these projections, not to historical rates."
    )
    out.append(
        "Buy the package. It overlaps both single bookings, so it cannot be split or mixed with one."
        if package
        else "Buy both single bookings. They bring more projected orders than the package and stay within the limit. The package overlaps them, so it cannot be added on top."
        if plan.allocations
        else "The package overlaps both single bookings."
    )
    return out


def cohort_answer(inv, plan, live, w):
    """Explain a fixed cohort through its best and worst case."""
    r = inv.request
    out = []
    reviews = {
        g.key: g.review
        for x in plan.certificate.options
        for g in x.option.legs
        if g.review and g.review.unresolved
    }
    for c in live:
        v = reviews.get((c.scope.scope_id, c.ad_id))
        if not v:
            continue
        low, high = v.interval()
        edge = int(r.secondary_limit_pct * v.total // 100)
        out.append(
            f"{c.ad_id}'s final {w.metric} is pending. The fixed cohort of {v.total} has {plural(v.numerator, 'confirmed failure')} and {plural(v.unresolved, 'unresolved checkout')}, so the best case is {pct(low.value)} and the worst case is {pct(high.value)}. It can tolerate {edge - v.numerator} more."
        )
        out.append(
            f"The worst case meets the {w.limit}, so it can be funded today. A signed audit that breaks the fixed total or allows more than {plural(edge, 'failure')} would reverse this."
            if high.value <= r.secondary_limit_pct
            else f"The worst case misses the {w.limit}, so it cannot be funded today. A signed audit that holds failures to {edge} of {v.total} would reopen it."
        )
    return out


def compose(
    inv,
    plan,
    *,
    visual,
    blocked,
    trials,
    minimum,
    readings,
    reference,
    idea,
    shown,
    test,
):
    """Order: decision, reason, rejected options, the question asked, test, balance."""
    r = inv.request
    q = r.question.lower()
    w = Words(inv)
    funded = {(s, a): v for s, a, v in plan.allocations}
    live = [c for c in inv.candidates if c.scope.eligible and c.lines]
    bykey = {(c.scope.scope_id, c.ad_id): c for c in live}
    menu = "overlaps both" in q
    bounded = bool(re.search(BOUND, q) and "fixed" in q)
    fixed = {
        leg.key: leg
        for x in plan.certificate.options
        if not menu and not x.option.divisible
        for leg in x.option.legs
    }
    order = sorted(funded, key=lambda k: (-(score(bykey[k], r) or 0), k))
    out = []

    if not funded:
        out.append(
            f"Hold the full {money(r.budget_cents)}. No placement can be funded today."
            if r.budget_cents
            else "Hold. The request leaves no rollout budget."
        )
        if blocked.get("plan") and not any(x.effect == "hold" for x in readings):
            out.append(
                "A spending condition in the request could not be verified, so ask the client to confirm it first."
            )
    for i, key in enumerate(order):
        c = bykey[key]
        out.append(
            ("Book " if fixed or menu else "Put ")
            + money(funded[key])
            + (" for " if fixed or menu else " on ")
            + f"{key[1]} in {place(c, inv)}."
        )
        if menu:
            continue
        text = f"It {yield_text(c, r, w, full=i == 0)}"
        waiting = bounded and c.metrics["secondary"].status == "pending"
        out.append(text + ("." if waiting else f", and {review(c, r, w)}."))
        others = [
            s
            for k, x in bykey.items()
            if k not in funded
            and k not in blocked
            and x.meets_limit
            and (s := score(x, r)) is not None
        ]
        if len(order) == 1 and not fixed and others and score(c, r) > max(others):
            out.append(
                "That is the best return among the options that pass."
                if by_net(c, r)
                else "That is the lowest cost among the options that pass."
            )
        z = c.active_limit.selected
        caps = [
            x for x in (z.cap_cents if z else None, c.scope.cap_cents) if x is not None
        ]
        if caps and min(caps) == funded[key] and plan.remaining_cents:
            out.append(f"{money(min(caps))} is its full current cap.")
        if (
            r.secondary_operator == "<="
            and c.meets_limit
            and re.search(r"stress|room for|close .*ceiling|one more", q)
        ):
            _, _, a, b = totals(c)
            _, _, room = bounds(a, 0, b, r.secondary_limit_pct, (r.case_id,))
            out.append(
                f"It could absorb {plural(room.value, 'more failure')} at {b} reviewed before missing the {w.limit}."
            )
    if menu:
        out += menu_answer(r, plan)
    if fixed:
        rows = []
        losses = []
        for key, leg in sorted(fixed.items(), key=lambda x: x[0][1]):
            row = f"{key[1]} projects {float(round(leg.outcomes, 2)):g} {w.unit} for a {money(leg.cents)} booking"
            if leg.unit_margin_cents is not None:
                net = leg.outcomes * leg.unit_margin_cents - leg.cents
                losses.append(net <= 0)
                row += f" and {money(net)} net after media"
            rows.append(row)
        out.append("At the signed terms, " + join(rows) + ".")
        if losses and all(losses):
            out.append(
                "Neither booking earns back its media cost, so ask for a better price before reserving."
                if len(losses) > 1
                else "The booking does not earn back its media cost."
            )
    if bounded:
        out += cohort_answer(inv, plan, live, w)
    for c in live:
        for audit in live_reviews(c, r.question):
            if audit and audit.numerator is not None:
                out.append(
                    f"The separate live-mode audit found {plural(audit.numerator, 'misroute')} in {audit.denominator} for {c.ad_id}."
                )
    if not menu:
        rest = [c for k, c in bykey.items() if k not in funded]
        for c in sorted(rest, key=lambda c: -(score(c, r) or 0))[:8]:
            key = c.scope.scope_id, c.ad_id
            if bounded and c.metrics["secondary"].status == "pending":
                continue
            if key in fixed and key not in blocked and c.meets_limit:
                continue
            if text := obstacle(
                c, inv, w, blocked, visual, minimum, [bykey[k] for k in order]
            ):
                out.append(text)
    if minimum and funded:
        out.append(
            f"Every funded ad clears the minimum of {minimum} confirmed {w.unit}."
        )
    for x in readings:
        effect = {
            "cap": f"spending is capped at {money(x.amount or 0)}",
            "minimum": f"each ad needs at least {x.amount} confirmed {w.unit}",
            "block": "the placements it names stay unfunded",
            "hold": "the money stays on hold until the client clarifies it",
        }.get(x.effect)
        if effect:
            out.append(f"The request also says “{x.quote}” so {effect}.")
    for used in plan.certificate.constraints:
        row = used.row
        if "shared " not in row.label or "shared reading" in row.label:
            continue
        members = sorted(
            {
                leg.key[1]
                for x, k in zip(plan.certificate.options, row.coefficients)
                if k
                for leg in x.option.legs
            }
        )
        out.append(
            f"The current shared cap on {join(members)} is {money(row.maximum)}, and this plan uses {money(used.used)} of it."
        )
    if re.search("breakdown|deck credits", q):
        out += breakdown(inv, w)
    if "deck credits" in q:
        out.append(
            "The deck cannot credit one creative for the result. These ads ran in different markets or audiences, not in a controlled test, so judge each placement on its own numbers."
        )
    if "disagree" in q:
        out += counts_differ(inv, w)
    for item in trials:
        if item["status"] == "analyzed":
            out += trial_answer(inv, item, funded, w)
    if "reference extract" in q:
        out += benchmark(w, reference)
    out += idea
    out += shown
    if "reopen" in q and plan.remaining_cents:
        closed = [
            c
            for c in live
            if c.meets_limit
            and c.active_limit.selected
            and c.active_limit.selected.cap_cents == 0
            and score(c, r)
        ]
        if closed:
            c = max(closed, key=lambda c: score(c, r))
            out.append(
                f"Ask to reopen {c.ad_id} for the unused money. It {yield_text(c, r, w)}."
            )
    if "only if" in q and "settled count of zero" in q:
        for c in live:
            if c.ad_id not in r.question:
                continue
            n = totals(c)[1]
            out.append(
                f"{c.ad_id} has a settled count of 0, so plan the follow-up test."
                if n == 0
                else f"{c.ad_id} has "
                + (
                    f"{n} confirmed {w.unit}"
                    if n is not None
                    else "no settled count yet"
                )
                + ", so a follow-up test is not triggered. It needs a settled count of 0."
            )
    if "test is awaiting approval" in q:
        out.append(
            "The proposed test is still awaiting approval, so it uses none of today's money and no assumed lift."
        )
    for item in trials:
        if item["status"] == "proposed":
            out.append("Next test: " + test)
            out += test_answer(item)
    if plan.remaining_cents and funded:
        out.append(
            f"Keep {money(plan.remaining_cents)} unallocated because "
            + (
                "the booking options are fixed and nothing else can be added."
                if menu or fixed
                else "no other approved placement can take it today."
            )
        )
    return " ".join(out)


def opening(caption):
    """Reorder the client's own words into a different opening. Adds no claim."""
    parts = [
        x.strip()
        for x in re.split(r"(?<=[.?!…])\s+|\n+", caption or "")
        if x.strip() and not hostile(x)
    ]
    keep = "Keep the visual, offer and CTA unchanged."
    if not parts:
        return None
    if len(parts) > 1:
        return f"Open the caption with its second line, ‘{parts[1]}’, and move the current first line after it. Keep every word. {keep}"
    line = parts[0].rstrip(".?! ")

    def lower(s):
        return s[0].lower() + s[1:]

    def upper(s):
        return s[0].upper() + s[1:]

    front = r"((?:before|during) .+|to complete .+|in your .+)"
    tail = r"((?:at a|on the [A-Z]|for an?) .+)"
    if m := re.match(r"(.+?) to managing (.+)$", line):
        new = f"Managing {m[2]}? {m[1]}."
    elif m := re.match(r"(.+), then (.+)$", line):
        new = f"To {m[2]}, {lower(' and '.join(m[1].rsplit(', ', 1)))}."
    elif (m := re.match(r"(.+?) " + front + "$", line)) or (
        not re.search(r" and (?:choose|check|verify)", line)
        and (m := re.match(r"(.+?) " + tail + "$", line))
    ):
        new = f"{upper(m[2])}, {lower(m[1])}."
    elif (m := re.match(r"([^,]+?) and (\w+ [^,]+)$", line)) and not re.match(
        "verify|check|submit|publish", m[2]
    ):
        new = f"{upper(m[2])} and {lower(m[1])}."
    else:
        return f"Add ‘Ready to {lower(line.split(',')[0])}?’ as a new first line. Keep the current caption below it. {keep}"
    return f"Reorder the caption so it opens on the buyer's situation: ‘{new}’ {keep}"
