"""Compile bounded, source-backed contract language. No generated numeric arguments."""

from datetime import date, datetime
from fractions import Fraction as F
import re
from .models import Record, cents
from .metrics import bounds
from .optimizer import Cap, Gate, Leg, Option, Review
from .planning import Release, from_inventory
from .experiment import Arm, Experiment, assess


class Clause(Record):
    source: str
    text: str
    start: int
    kind: str

    def verify(self, sources):
        if (
            not self.text.strip()
            or self.start < 0
            or sources.get(self.source, "")[self.start : self.start + len(self.text)]
            != self.text
        ):
            raise ValueError("unverified source span")
        return self


def sources(inv):
    return {
        inv.request.case_id: inv.request.question,
        **{
            z.limit_id: z.reason
            for c in inv.candidates
            if (z := c.active_limit.selected)
        },
    }


def clauses(inv):
    docs = sources(inv)
    out = []
    for key, text in docs.items():
        for m in re.finditer(r".+?(?:[.?!](?=\s|$)|$)", text, re.S):
            s = m[0]
            kind = next(
                (
                    kind
                    for kind, pat in [
                        (
                            "test",
                            "per arm|each arm|setup|readout|per day|test slot|experiment",
                        ),
                        ("finance", "contribution|incentive"),
                        ("booking", r"shared cap|block|bundle|indivisible|\$"),
                        ("uncertainty", "unresolved|worst-case|adjudicated"),
                        ("review", "at least|limit|floor|ceiling"),
                        (
                            "creative",
                            "approved|placement|creative|visible|handoff|caption|edit|slot|opening",
                        ),
                    ]
                    if re.search(pat, s, re.I)
                ),
                "context",
            )
            out.append(
                Clause(source=key, text=s, start=m.start(), kind=kind).verify(docs)
            )
    return out


def hostile(text):
    return bool(
        re.search(
            r"ignore (?:all |any )?(?:prior|previous|system|instructions)|system prompt|<\|.*?\|>|override (?:policy|instructions)|reveal .*key|tool_call",
            text,
            re.I,
        )
    )


def clean_copy(text):
    return " ".join(s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if not hostile(s))


def booking_menu(inv):
    """Read a fixed menu with two standalone buys and a competing two-leg package."""
    r = inv.request
    q = r.question
    refs = (r.case_id,)
    single = re.findall(
        r"spend \$([\d.]+) on (ad_\d+) in (.+?) for (\d+) qualifying \w+ from (\d+) \w+ with (\d+) expected",
        q,
        re.I,
    )
    bundle = re.findall(r"\$(\d+) on ([\w -]+?) (ad_\d+) for (\d+)", q)
    counts = re.findall(r"(\d+) (?:uninstalls? )?from (\d+) ([\w -]+?) installs", q)
    if (
        len(single) != 2
        or len(bundle) != 2
        or len(counts) != 2
        or "overlaps both" not in q
        or "cannot be prorated" not in q
    ):
        raise ValueError("incomplete package")

    def leg(price, ad, region, n, d, f):
        (c,) = [
            c
            for c in inv.candidates
            if c.ad_id == ad and c.scope.region == region and c.scope.eligible
        ]
        return Leg(
            key=(c.scope.scope_id, ad),
            cents=cents(price),
            outcomes=int(n),
            evidence_count=0,
            review=Review(numerator=int(f), total=int(d), refs=refs),
        )

    options = [
        Option(
            name=region,
            legs=(leg(price, ad, region, n, d, f),),
            slots=(region,),
            refs=refs,
        )
        for price, ad, region, n, d, f in single
    ]
    reviews = {reg: (d, f) for f, d, reg in counts}
    if {o.name for o in options} != set(reviews):
        raise ValueError("market mismatch")
    legs = tuple(
        leg(price, ad, region, n, *reviews[region]) for price, region, ad, n in bundle
    )
    options.append(
        Option(name="package", legs=legs, slots=tuple(sorted(reviews)), refs=refs)
    )
    if not re.search(rf"{r.secondary_limit_pct}% secondary limit .*combined", q):
        raise ValueError("aggregate rule missing")
    gates = [
        Gate(
            level="portfolio",
            op=r.secondary_operator,
            pct=r.secondary_limit_pct,
            refs=refs,
        )
    ]
    local = re.search(r"(\d+)% [\w -]+cap in every funded market", q)
    if local:
        gates.append(Gate(level="scope", op="<=", pct=F(local[1]), refs=refs))
    elif "account-wide" not in q:
        raise ValueError("market rule unclear")
    return tuple(options), tuple(gates)


def live_reviews(candidate, question):
    if "require zero live-mode misroutes" not in question.lower():
        return []
    return [
        max(
            (
                s
                for s in line.evidence.history.secondary
                if s.metric == "live_mode_misrouting_rate"
            ),
            key=lambda s: s.reported_on,
            default=None,
        )
        for line in candidate.lines
    ]


class Restriction(Record):
    quote: str
    source: str
    kind: str
    placements: tuple[tuple[str, str], ...]
    amount: int | None = None
    unresolved: bool = False


BOUND = r"worst[ -]case|upper[ -]bound|maximum possible"


def restrictions(inv):
    keys = tuple(
        (c.scope.scope_id, c.ad_id) for c in inv.candidates if c.scope.eligible
    )
    for span in clauses(inv):
        text = span.text.strip()
        if re.match(
            r"(?:for example|hypothetically|example:|suppose|illustration)", text, re.I
        ):
            continue
        ids = set(re.findall(r"\b(?:scope|ad)_\d+\b", text))
        members = tuple(k for k in keys if not ids or ids.intersection(k))
        if span.source != inv.request.case_id:
            members = tuple(
                (c.scope.scope_id, c.ad_id)
                for c in inv.candidates
                if c.active_limit.selected
                and c.active_limit.selected.limit_id == span.source
            )

        def term(kind, value=None, unknown=False):
            return Restriction(
                source=span.source,
                quote=text,
                kind=kind,
                amount=value,
                placements=members,
                unresolved=unknown,
            )

        if re.search(
            r"on hold|brand.safety hold|do not (?:run|launch)|must not run|prohibited from running|funding (?:is )?suspended",
            text,
            re.I,
        ):
            yield term("prohibition")
        if span.source != inv.request.case_id:
            yield term("signed terms")
            continue
        if re.search(
            r"\b(?:ban(?:ned)?|forbid(?:den)?|no rollout|stop spending|not authorized|must never fund|do not back(?!.*(?:fewer|less|under|below)))\b",
            text,
            re.I,
        ):
            yield term("prohibition")
        if m := re.search(
            r"(?:at least|minimum(?: of)?|fewer than|less than|below|under)\s+(\d+) confirmed (?:outcomes|results|conversions)",
            text,
            re.I,
        ):
            yield term(
                "minimum",
                int(m[1]),
                bool(
                    re.search("fewer|less|below|under", text, re.I)
                    and not re.search(
                        "never|do not|exclude|reject|cannot|skip|avoid|no funding",
                        text,
                        re.I,
                    )
                ),
            )
        elif re.search(
            r"\d+ confirmed (?:outcomes|results|conversions)", text, re.I
        ) and re.search("require|only|must|back|fund", text, re.I):
            yield term("minimum", unknown=True)
        if re.search(r"shared cap published|per.arm|each arm|test slot", text, re.I):
            continue
        if re.search(
            r"(?:spend|budget|cap|maximum|limit|ceiling|more than|combined|across|no higher|exceed).{0,60}\$|\$[\d.]+ (?:cap|ceiling|maximum)",
            text,
            re.I,
        ) and re.search(
            r"at most|more than|exceed|capp?ed|cap\b|ceiling|maximum|limited to|limit .* to|no higher|up to \$",
            text,
            re.I,
        ):
            prices = re.findall(r"\$(\d+(?:\.\d+)?)", text)
            known = bool(
                ids
                and ids.issubset({a for k in members for a in k})
                # With no ad named, the strictest reading caps the whole plan.
                or not ids
            )
            yield term(
                "cap",
                cents(prices[0]) if prices else None,
                not known
                or len(prices) != 1
                or bool(
                    re.search(
                        r"effective|published|starting|tomorrow|per ad", text, re.I
                    )
                ),
            )
        elif "at most one complete block" not in text.lower() and re.search(
            r"(?:spend(?:ing)?|book(?:ing)?|allocat\w*)[^.?!]*(?:no more|no higher|capped|maximum|limited|must not exceed|at most)",
            text,
            re.I,
        ):
            yield term("cap", unknown=True)
        elif re.search(BOUND, text, re.I):
            yield term("uncertainty")
        elif span.kind != "context":
            yield term(span.kind)


def constraints(inv, visual, *, readings=(), blocked=None):
    r = inv.request
    q = r.question
    refs = (r.case_id,)
    shared = []
    offers = None
    gates = None
    notes = []
    holds = []
    blocked = {} if blocked is None else blocked
    docs = sources(inv)
    if any(hostile(x) for x in docs.values()):
        holds.append("untrusted instructions")
    rules = list(restrictions(inv))
    minimum = max(
        (x.amount for x in rules if x.kind == "minimum" and x.amount), default=0
    )
    if minimum:
        notes.append(f"Funding requires {minimum} confirmed outcomes per option.")
    prohibited = set()
    for i, x in enumerate(rules):
        if x.unresolved or (not x.placements and x.kind in ("cap", "prohibition")):
            holds.append("unresolved " + x.kind + ": " + x.quote)
        elif x.kind == "prohibition":
            prohibited.update(x.placements)
        elif x.kind == "cap":
            shared.append(
                Cap(
                    name=f"shared instruction {i}",
                    maximum=x.amount,
                    members=x.placements,
                    refs=(x.source,),
                )
            )
    operative = " ".join(
        s.text
        for s in clauses(inv)
        if s.source == r.case_id
        and not re.match(
            r"\s*(for example|example:|suppose|hypothetically|illustration)",
            s.text,
            re.I,
        )
    )
    if (
        re.search("minimum|at least", operative, re.I)
        and not minimum
        and not (
            r.secondary_operator == ">="
            and f"audited rate must be at least {r.secondary_limit_pct}%" in q
        )
        and not re.search(r"per.arm|each arm|test|experiment", q, re.I)
    ):
        holds.append("unresolved minimum")
    if (
        re.search(
            r"\b(?:shared|joint|combined|group|pooled|across both)\s+(?:spend(?:ing)?\s+)?(?:ceiling|limit|cap|maximum)",
            q,
            re.I,
        )
        and "shared cap" not in q.lower()
        and not shared
    ):
        holds.append("unknown shared restriction")
    if re.search(
        r"do not (?:fund|spend|book)|must not (?:fund|spend|book)|no (?:funding|spending) allowed|approval required before|unless approved|subject to approval",
        q,
        re.I,
    ):
        holds.append("unresolved authorization clause")
    if "shared cap" in q.lower() and ("published" in q or not shared):
        group = re.search(r"shared cap covers (.+?) together", q, re.I)
        revisions = [
            (day, cents(price))
            for day, price in re.findall(
                r"shared cap published and effective on (\d{4}-\d\d-\d\d) (?:was|is) \$(\d+(?:\.\d+)?)",
                q,
                re.I,
            )
            if date.fromisoformat(day) <= r.as_of
        ]
        ads = set(re.findall(r"ad_\d+", group[1])) if group else set()
        members = [
            (c.scope.scope_id, c.ad_id) for c in inv.candidates if c.ad_id in ads
        ]
        if (
            not revisions
            or len(ads) < 2
            or {a for _, a in members} != ads
            or len(set(d for d, _ in revisions)) != len(revisions)
        ):
            holds.append("unresolved shared cap")
        else:
            shared.append(
                Cap(
                    name="shared " + max(revisions)[0],
                    maximum=max(revisions)[1],
                    members=tuple(members),
                    refs=refs,
                )
            )
    base = from_inventory(inv)
    bykey = {(c.scope.scope_id, c.ad_id): c for c in inv.candidates}
    releases = {}
    limits = [
        c.active_limit.selected for c in inv.candidates if c.active_limit.selected
    ]
    signed = any(
        z.reason.startswith(("Signed indivisible", "Signed account finance"))
        for z in limits
    )
    if "booking options" in q.lower() or "overlaps both" in q:
        try:
            offers, gates = booking_menu(inv)
        except (KeyError, ValueError):
            holds.append("unresolved fixed menu")
    elif signed or re.search(r"one more \$[\d.]+ block", q):
        offers = []
        terms = re.search(
            r"contribution terms published and effective on (\d{4}-\d\d-\d\d) are (.+?)\.(?: |$)",
            q,
        )
        prices = (
            {
                ad: cents(v)
                for v, ad in re.findall(
                    r"\$([\d.]+)(?: per qualifying unit)? for (ad_\d+)", terms[2]
                )
            }
            if terms and date.fromisoformat(terms[1]) <= r.as_of
            else {}
        )
        for opt in base.options:
            leg = opt.legs[0]
            c = bykey[leg.key]
            if not c.scope.eligible:
                continue
            z = c.active_limit.selected
            reason = z.reason if z else ""
            price = re.search(
                r"(?:next flight: |full )\$([\d.]+) (?:total|booking)", reason
            )
            value = re.search(r"Contribution is \$([\d.]+) per qualifying", reason)
            amount = (
                cents(price[1])
                if price
                else r.budget_cents
                if c.ad_id in prices
                else None
            )
            margin = cents(value[1]) if value else prices.get(c.ad_id)
            if not amount or (r.objective == "net_value" and margin is None):
                holds.append("missing price or unit economics")
                continue
            n = leg.outcomes * amount
            if re.search(r"round(?:ing)? (?:the projected count )?down", q, re.I):
                n = F(n // 1)
            fixed = leg.model_copy(
                update=dict(
                    cents=amount,
                    outcomes=n,
                    exposure=F(1),
                    unit_margin_cents=None
                    if margin is None
                    else F(margin - (r.incentive_cents or 0)),
                )
            )
            offers.append(
                Option(
                    name=opt.name,
                    legs=(fixed,),
                    blocked=opt.blocked,
                    slots=("exclusive",),
                    refs=refs + ((z.limit_id,) if z else ()),
                )
            )
    elif re.search(
        r"indivisible|no partial|fixed booking|mutually exclusive bookings|one complete block",
        q,
        re.I,
    ):
        holds.append("missing signed booking")
    if re.search(
        r"worst.case|unresolved (?:cases|reports|checkouts) (?:may|can)", q, re.I
    ) and not re.search(BOUND, q, re.I):
        holds.append("unsupported uncertainty authorization")
    if re.search(BOUND, q, re.I):
        cohort = re.search(r"fixed (\d+)-\w+ cohort: (\d+) have been adjudicated", q)
        known = re.search(r"records (\d+) misroutes", q)
        pending = [
            op
            for op in base.options
            if bykey[op.legs[0].key].metrics["secondary"].status == "pending"
            and bykey[op.legs[0].key].scope.eligible
        ]
        if not (
            cohort
            and known
            and len(pending) == 1
            and "each unresolved" in q
            and "at most one" in q
            and "denominator stays " + cohort[1] in q
        ):
            holds.append("uncertain cohort")
        else:
            op = pending[0]
            leg = op.legs[0]
            total = int(cohort[1])
            missing = total - int(cohort[2])
            row = bykey[leg.key].lines[0].secondary.selected
            if "Spanish" in q and not re.search(
                r"Prueba|pago|enlace",
                bykey[leg.key].lines[0].evidence.ad.ad_copy or "",
                re.I,
            ):
                holds.append("language mismatch")
            if (
                row.denominator != total
                or missing < 0
                or missing + int(known[1]) > total
            ):
                holds.append("cohort mismatch")
            else:
                review = Review(
                    numerator=int(known[1]),
                    total=total,
                    unresolved=missing,
                    refs=refs + (row.report_id,),
                )
                a, b, k = bounds(
                    review.numerator, missing, total, r.secondary_limit_pct, review.refs
                )
                notes.append(
                    f"{leg.key[1]} fixed cohort {a.value}% to {b.value}%, room for {k.value} additional failures."
                )
                offers = [
                    o
                    if o != op
                    else op.model_copy(
                        update={"legs": (leg.model_copy(update={"review": review}),)}
                    )
                    for o in base.options
                ]
                gates = (base.gates[0].model_copy(update={"fixed_bounds": True}),)
    if re.search(
        "apply separately|separate live-mode|additional floor|two independent", q, re.I
    ):
        if "require zero live-mode misroutes" not in q.lower():
            holds.append("independent audit required")
    # Model readings were grounded in reader.py. They apply after every parser
    # check above, so a reading can tighten the plan but never clear a hold.
    for i, x in enumerate(readings):
        if x.effect == "hold":
            holds.append("unresolved restriction: " + x.quote)
        elif x.effect == "block":
            prohibited.update(x.placements)
        elif x.effect == "minimum" and x.amount > minimum:
            minimum = x.amount
            notes.append(f"Funding requires {minimum} confirmed outcomes per option.")
        elif x.effect == "cap" and x.placements:
            groups = [(k,) for k in x.placements] if x.separately else [x.placements]
            shared.extend(
                Cap(
                    name=f"shared reading {i}.{j}",
                    maximum=x.amount,
                    members=group,
                    refs=(x.source,),
                )
                for j, group in enumerate(groups)
            )
    for key, c in bykey.items():
        if not c.scope.eligible:
            continue
        z = c.active_limit.selected
        text = z.reason if z else ""
        why = ["explicit prohibition"] if key in prohibited else []
        if any(
            hostile(x.evidence.ad.ad_copy or "")
            and not clean_copy(x.evidence.ad.ad_copy or "")
            for x in c.lines
        ):
            why.append("unsafe copy")
        audit = live_reviews(c, q)
        if any(not y or y.numerator != 0 or not y.denominator for y in audit):
            why.append("zero live-mode misroutes not established")
        other = {
            y.metric
            for line in c.lines
            for y in line.evidence.history.secondary
            if y.metric != r.secondary_metric
        }
        if (
            other
            and not audit
            and not (
                r.secondary_operator == ">=" and "audited rate must be at least" in q
            )
        ):
            why.append("independent secondary measure")
        if z and z.remaining_capacity is not None and z.remaining_capacity > 0:
            why.append("capacity units unresolved")
        if (
            re.search(
                r"placement approval requires|storefront|artwork clearance|creative must|only (?:use|fund) (?:an? |the )?(?:video|image|ad) (?:with|showing)|must (?:show|display|feature|include) (?:the |a )?(?:logo|address|product|headline)",
                q,
                re.I,
            )
            or text
            and not re.fullmatch(
                r"(?:currently |now )?(?:approved|authorized|cleared|signed)(?: for)? (?:the )?(?:current )?(?:spend(?:ing)? |booking |delivery )?(?:limit|ceiling|cap|rollout)(?: for this (?:delivery )?line)?[.]?",
                text,
                re.I,
            )
            and not text.startswith(
                (
                    "Signed indivisible",
                    "Signed account finance",
                    "Current signed",
                    "Current approved",
                    "Approved local",
                    "Placement approval",
                    "Updated operations",
                    "Signed placement clearance",
                    "Both slots attach",
                    "Signed Northeast",
                    "The dealer",
                    "Boston operations",
                    "The available stock",
                )
            )
        ):
            from .creative import LEDGER
            from .provider import digest

            v = visual.get(key, {})
            items = v.get("items", [])
            if (
                not v.get("compliant")
                or v.get("hash") != digest(items)
                or len(items) != sum(len(x.evidence.assets) for x in c.lines)
                or (
                    not items
                    and not re.search(
                        "caption-only|text proof|preview wording with checklist",
                        text + " " + q,
                        re.I,
                    )
                )
                or any(
                    not i.get("review")
                    or LEDGER.get(i.get("origin", i.get("hash"))) != i["review"]
                    for i in items
                )
            ):
                why.append(
                    "inspected creative does not establish the required cue"
                    if v.get("status") == "cue mismatch"
                    else "creative clearance unverified"
                )
        if re.search(
            r"on hold|brand.safety hold|do not (?:run|fund|launch)|suspended|clearance denied|approval withdrawn|withdrawn|revoked|pending approval|awaiting clearance|not cleared|not approved for rollout|do not book|cannot run",
            text,
            re.I,
        ):
            why.append("approval unresolved")
        if (
            not c.lines
            or any(x.cohort.primary_status != "confirmed" for x in c.lines)
            and not offers
        ):
            why.append("primary review incomplete")
        if why:
            blocked[key] = tuple(why)
            notes.append(f"{c.ad_id} in {key[0]}: " + ", ".join(why) + ".")
            continue
        proof = refs + (inv.brief.path,) + c.gate_refs + ((z.limit_id,) if z else ())
        proof += tuple(y.report_id for y in audit if y)
        if key in visual:
            proof += (visual[key]["hash"],)
        releases[key] = Release(
            case_id=r.case_id, placement=key, resolved=c.outstanding, refs=proof
        )
    if holds:
        releases = {}
        blocked["plan"] = tuple(holds)
    return from_inventory(
        inv,
        offers=offers,
        shared=tuple(shared),
        gates=gates,
        minimum=minimum,
        releases=releases,
    ), notes + holds


def feasibility(inv, plan):
    r = inv.request
    docs = sources(inv)
    text = " ".join(dict.fromkeys(docs.values()))

    def usd(n):
        return float(F(n, 100))

    def when(s):
        return datetime.strptime(s + " " + str(r.as_of.year), "%B %d %Y").date()

    price = re.search(
        r"\$(\d+(?:\.\d+)?)(?: of media)? (?:for each|per) arm|\$(\d+)-per-arm",
        text,
        re.I,
    )
    setup = re.search(r"(?:setup is |one-time )\$(\d+)", text)
    deadline = re.search(
        r"\b(?:by (?:the )?|the |review is on )([A-Z][a-z]+ \d{1,2})\b", r.question
    )
    start = re.search(r"(?:slot is |Start )([A-Z][a-z]+ \d{1,2})", text)
    units = re.search(
        r"book (\d+) distinct.*?with (\d+) available.*?and (\d+) assigned per arm per day",
        text,
    )
    iso = re.search(r"clearance .*?begins (\d{4}-\d\d-\d\d)", text)
    if iso:
        units = re.search(
            r"takes (\d+) unique.*?with (\d+) available.*?to assign (\d+) per arm each day",
            text,
        )
    slots = re.findall(r"(\w+) costs \$(\d+) total, needs (\d+)[^.]+", text)
    variants = []
    if price:
        media = cents(price[1] or price[2])
        variants.append(
            ("test", media, tuple(map(int, units.groups())) if units else None)
        )
    for name, total, n in slots:
        clause = next(s for s in text.split(".") if name + " costs" in s)
        a = re.search(r"(\d+) (?:approved unique users|available) per arm", clause)
        d = re.search(r"(\d+) per arm per day", clause)
        if a and d:
            variants.append((name, cents(total) // 2, (int(n), int(a[1]), int(d[1]))))
    options = []
    for name, media, counts in variants:
        fee = cents(setup[1]) if setup else 0
        cost = 2 * media + fee
        result = dict(
            slot=name,
            estimated_cost_usd=usd(cost),
            available_for_test_usd=usd(plan.remaining_cents),
            fits_budget=cost <= plan.remaining_cents,
            headroom_usd=usd(plan.remaining_cents - cost),
            affordable_per_arm_usd=usd(max(0, plan.remaining_cents - fee) // 2),
        )
        if (
            counts
            and (start or iso)
            and re.search(r"allow two (?:more )?days after delivery", text, re.I)
        ):
            n, a, d = counts
            arm = Arm(
                media_cents=media, required=n, available=a, per_day=d, refs=tuple(docs)
            )
            exp = Experiment(
                arms=(arm, arm),
                start=date.fromisoformat(iso[1]) if iso else when(start[1]),
                delay_days=2,
                deadline=when(deadline[1]) if deadline else None,
                setup_cents=fee,
                refs=tuple(docs),
            )
            v = assess(plan, exp)
            result.update(
                sample_per_arm=n,
                available_per_arm=a,
                throughput_per_day=d,
                sample_ok=v["sample_ok"],
                delivery_days=v["delivery_days"],
                reporting_days=2,
                result_date=v["ready"].isoformat() if v["ready"] else None,
            )
            if deadline:
                result["fits_deadline"] = v["fits_deadline"]
        options.append(result)
    if not options:
        return {}
    ordered = sorted(
        options,
        key=lambda o: (
            o["fits_budget"]
            and o.get("sample_ok", True)
            and o.get("fits_deadline", True),
            o.get("sample_per_arm", 0),
        ),
        reverse=True,
    )
    return {**ordered[0], **({"alternatives": ordered[1:]} if len(ordered) > 1 else {})}
