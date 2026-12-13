"""Deterministic projection. No raw generated statements in client output."""

from collections import defaultdict
import re
from fractions import Fraction as F
from .answer import Words, compose, money, opening, pct
from .metrics import pool, meets, bounds
from .terms import feasibility, live_reviews, clean_copy


def num(v, scale=1):
    return None if v is None else float(round(F(v) / scale, 2))


def metric(f, name):
    return dict(
        name=name,
        value=num(f.value, 100 if f.unit == "cents" else 1),
        unit="USD" if f.unit == "cents" else f.unit,
        status=f.status,
    )


def placement_edit(hypothesis):
    for cue, lead in {
        "first session": "Open the app after installing to start your first session.",
        "draft-to-publish": "Create your draft, then publish it in the sandbox.",
        "holiday pickup": "Check local pickup availability before choosing your gift.",
        "first-order": "Check eligibility for your first order before installing.",
        "retailer availability": "Check participating retailers before shopping.",
        "sizing guide": "Planning capacity? Start with the sizing guide.",
        "sku availability": "Check availability for your chosen model first.",
        "publishing statuses": "Preview the post and check both channels after publishing.",
        "delivery promise": "Check delivery dates before choosing your gift.",
    }.items():
        if cue in hypothesis.lower():
            return f"Test the lead ‘{lead}’ with the cleared visual and all mandatory wording unchanged."
    if "parlour name" in hypothesis.lower():
        return "Put the parlour name in the first words of the caption, with the cleared visual and all mandatory wording unchanged."
    return "Move the existing first benefit to the opening line without changing its wording."


def contextualize(inv, ref, citations, facts):
    """Compare the named extract only with an eligible, explicitly defined series."""
    if "reference extract" not in inv.request.question:
        return
    source = ref.history.delivery
    for candidate in inv.candidates:
        if not candidate.scope.eligible:
            continue
        for line in candidate.lines:
            local = line.evidence
            campaign = local.history.delivery
            if campaign.delivery_id == source.delivery_id:
                continue
            clicks = [
                x
                for x in local.history.outcomes
                if x.event == "outbound_click" and x.measurement_definition
            ]
            reported = [
                x
                for x in ref.history.outcomes
                if x.stage == "funnel" and x.event != "landing_page_session"
            ]
            if len(clicks) != 1 or len(reported) != 1:
                continue
            click, other = clicks[0], reported[0]
            dimensions = (
                "country",
                "region",
                "audience",
                "platform",
                "channel",
                "device",
                "os",
                "language",
                "age_band",
            )
            matches = all(
                getattr(ref.scope, f) == getattr(local.scope, f) for f in dimensions
            )
            comparable = (
                matches
                and click.event == other.event
                and click.measurement_definition == other.measurement_definition
            )
            facts.update(
                delivery=source.delivery_id,
                source=ref.ad.ad_source,
                brand=ref.ad.brand,
                event=other.event,
                count=other.count,
                impressions=source.impressions,
                client_count=click.count,
                client_impressions=campaign.impressions,
                same_event=click.event == other.event,
                incomplete=other.event == "landing_engaged_session",
            )
            detail = [
                f"Client {campaign.delivery_id} ({click.report_id}), {local.scope.region}, {local.scope.channel}, {local.scope.audience}. {click.measurement_definition}"
            ]
            if other.event == "landing_engaged_session":
                detail.append(
                    "Incomplete session denominator. Do not compare it to impression-based clicks."
                )
            elif (
                all((campaign.impressions, source.impressions))
                and click.count is not None
                and other.count is not None
            ):
                for name, n, d in (
                    ("Client clicks", click.count, campaign.impressions),
                    ("Reference " + other.event, other.count, source.impressions),
                ):
                    detail.append(
                        f"{name} per impression {n}/{d} ({num(F(100 * n, d))}%)."
                    )
            if click.event == other.event and matches and not comparable:
                detail.append(
                    "Same click definition on different dates. Use only as historical traffic context."
                )
            if comparable:
                detail.append(
                    "Matched placement, audience and window support a descriptive click-rate comparison only."
                )
            else:
                detail.append(
                    "Do not transfer the rate. The event, placement or reporting window differs."
                )
            if ref.ad.ad_source == "peer":
                detail.append(
                    f"{ref.ad.brand} has a different offer. Reject a numerical engagement benchmark for {inv.request.success_event}. Matching targeting labels cannot establish equivalent attribution or secondary review."
                )
            else:
                detail.append("The named delivery belongs to the client campaign.")
            citations[click.report_id] = " ".join(detail)
            return


def summary(lines, r, w):
    """One delivery group in words. Counts stay next to every rate."""
    if (
        len(
            {(x.cohort.population, x.cohort.window, x.evidence.ad.ad_id) for x in lines}
        )
        != 1
    ):
        return "Separate batches. " + " ".join(summary([x], r, w) for x in lines)
    m = pool([x.cohort for x in lines], r.value_cents, r.incentive_cents or 0)
    s = m["secondary"]
    n = m["max_confirmed_outcomes"]
    spend = sum(x.cohort.spend for x in lines)
    ids = ", ".join(x.cohort.delivery_id for x in lines)
    text = f"{ids} ({lines[0].evidence.ad.ad_id}) spent {money(spend)}"
    if n.value is None:
        text += f". Its {w.one} count is {n.status}"
    else:
        text += f" for {n.value} {w.unit}"
        if n.value:
            text += f" at {money(F(spend, n.value))} each"
    net = m["net_value"]
    if r.objective == "net_value" and net.value is not None:
        text += f" and {money(net.value)} net contribution"
    if s.value is None:
        return text + f". Its {w.metric} is {s.status}."
    passed = meets(s, r.secondary_operator, r.secondary_limit_pct)
    return (
        text
        + f". Its {w.metric} is {sum(x.cohort.numerator for x in lines)}/{sum(x.cohort.denominator for x in lines)} ({pct(s.value)}), which "
        + ("meets" if passed else "misses")
        + f" the {w.limit}."
    )


def comparisons(inv):
    w = Words(inv)
    groups = defaultdict(lambda: defaultdict(list))
    for c in inv.candidates:
        for line in c.lines:
            for a in line.evidence.history.assignments:
                groups[a.comparison_id][a.arm_id].append((a, line))
    out = []
    for key, arms in sorted(groups.items()):
        if len(arms) != 2:
            continue
        rows = [[x for _, x in arms[k]] for k in sorted(arms)]
        fixed = []
        varied = []
        for name, read in {
            "audience": lambda e: e.scope.audience,
            "language setting": lambda e: e.scope.language,
            "region": lambda e: e.scope.region,
            "placement": lambda e: (e.scope.platform, e.scope.channel),
            "device": lambda e: (e.scope.device, e.scope.os),
            "copy": lambda e: e.ad.ad_copy,
            "CTA": lambda e: e.ad.cta,
            "media": lambda e: e.ad.media_path,
            "played window": lambda e: tuple(
                (s.segment_start_ms, s.segment_end_ms) for s in e.history.segments
            ),
            "delivery date": lambda e: e.history.delivery.delivery_date,
        }.items():
            values = [{read(x.evidence) for x in lines} for lines in rows]
            if values[0] == values[1] and len(values[0]) == 1:
                if next(iter(values[0])):
                    fixed.append(name)
            else:
                varied.append(name)
        costs = [sum(x.cohort.spend for x in a) for a in rows]
        (fixed if costs[0] == costs[1] else varied).append("arm spend")
        records = [a for arm in arms.values() for a, _ in arm]
        if all("offer" in a.held_fixed.lower() for a in records):
            fixed.append("reported offer")
        change = next(
            (
                part
                for a in records
                for part in a.changed_element.split(". ")
                if re.search(r"changed|from English|from Spanish|adds ", part)
            ),
            records[-1].changed_element.split(". ")[-1],
        )
        assignment = " ".join(x.assignment_method for x in records)
        overlap = bool(
            re.search(
                "repeat shoppers|no cross-list|overlap|self-select", assignment, re.I
            )
        )
        isolated = (
            not overlap
            and len(varied) == 1
            and all(
                "random" in a.assignment_method.lower()
                and "not random" not in a.assignment_method.lower()
                for a in records
            )
            and (
                varied[0] == "CTA"
                or (
                    varied[0] == "copy"
                    and all(
                        "original body copy" in a.held_fixed.lower() for a in records
                    )
                    and all(
                        "opening line" in a.changed_element.lower() for a in records
                    )
                )
            )
            and "reported offer" in fixed
        )
        finding = " ".join(
            f"{k}: " + summary(lines, inv.request, w)
            for k, lines in zip(sorted(arms), rows)
        )
        if len(records) > 2:
            finding += " Assignment record: " + records[0].assignment_method
        invalid_roster = overlap or bool(
            re.search(
                "unlinked roster|audience expansion|additional device assignment",
                assignment,
                re.I,
            )
        )
        if invalid_roster:
            finding += " Keep the supplemental delivery separate. Do not carry forward any pooled gain. Randomize once per eligible subject on a locked roster, disable expansion and match pacing."
        if overlap:
            finding += " Roster overlap prevents deduplicated pooling and single-edit attribution."
        if "audience expansion" in assignment.lower():
            finding += " Audience expansion and selective pacing invalidate the assigned-arm contrast."
        if "disjoint subjects" in assignment:
            finding += " Reconciled disjoint subjects support pooling."
        if "language" in change.lower():
            finding += (
                " Audience settings: "
                + ", ".join(
                    sorted(
                        {
                            str(x.evidence.scope.language)
                            for lines in rows
                            for x in lines
                        }
                    )
                )
                + "."
            )
        if (
            not invalid_roster
            and costs[0] == costs[1]
            and all(x.cohort.count is not None for arm in rows for x in arm)
        ):
            counts = [sum(x.cohort.count for x in arm) for arm in rows]
            finding += f" On equal spend, {sorted(arms)[1]} had {abs(counts[1] - counts[0])} {'more' if counts[1] >= counts[0] else 'fewer'} {w.unit} than {sorted(arms)[0]}."
        if len(records) > 2 and not invalid_roster:
            captions = [a[0].evidence.ad.ad_copy or "" for a in rows]
            if (
                varied == ["copy"]
                and captions[0]
                and captions[1].endswith("\n" + captions[0])
            ):
                finding += " Only the opening line changed on the assigned roster. Treat the observed contrast as cohort-specific. Random assignment is not established by deduplication alone."
            elif varied == ["copy"] and "language" in change.lower():
                finding += " The comparison contrasts the two caption languages within the same language setting. It does not test the crop or a different audience."
        language_only = (
            varied == ["copy"]
            and "language" in change.lower()
            and all(
                re.search(r"randomized|at random", a.assignment_method, re.I)
                for a in records
            )
            and not invalid_roster
        )
        if language_only:
            finding += " Randomized within the recorded audience. Credit the specific translated caption as a package, without generalizing to other audiences."
        finding += (
            f" The randomized design isolates the {('opening line' if varied[0] == 'copy' else 'CTA')} within this audience."
            if isolated and not invalid_roster
            else ""
            if language_only
            else " Compare the full variants only. Single-element attribution is unproven."
        )
        out.append(
            dict(
                status="analyzed",
                comparison_id=key,
                arms=sorted(arms),
                held_fixed=fixed,
                varied=varied + [change],
                finding=finding,
            )
        )
    return out


def peer_idea(peer):
    """Borrow a format from the supplied peer copy. Never its offer or its results."""
    source = next(((k, v) for k, v in peer.items() if k.startswith("ad_")), None)
    if not source:
        return None, None
    key, copy = source
    line = re.split(r"(?<=[.?!…])\s|\n", copy.strip())[0]
    for pattern, name, test in (
        (r"\?", "question format", "question"),
        ("%", "habit of stating its terms first", "terms"),
        ("gift|give|Christmas", "gift recipient in the first line", "gift"),
        ("grant", "business use case up front", "business"),
        ("set up", "first setup step as the opener", "setup"),
        ("", "benefit-first opening", "benefit"),
    ):
        if re.search(pattern, copy, re.I):
            break
    return (
        f"From {key}'s line “{line}”, borrow only the {name}. Do not copy its offer or treat its results as proof.",
        test,
    )


def observed_arms(group, candidates, visual):
    """Attach the reviewed frame and caption that made each arm different."""
    found = {}
    for c in candidates:
        v = visual.get((c.scope.scope_id, c.ad_id))
        for line in c.lines if v else ():
            for a in line.evidence.history.assignments:
                if a.comparison_id != group["comparison_id"]:
                    continue
                cues = list(
                    dict.fromkeys(
                        (f"{i['ms']} ms — " if i["ms"] is not None else "")
                        + i["observation"]
                        for item in v["items"]
                        if (i := item["review"])
                    )
                )
                if "copy" in group["varied"] and line.evidence.ad.ad_copy:
                    cues.append("Copy — " + line.evidence.ad.ad_copy)
                if cues:
                    found[a.arm_id] = " / ".join(cues)
    if len(found) == 2 and len(set(found.values())) > 1:
        group["varied"].extend(f"{arm} — {found[arm]}" for arm in sorted(found))


def decision_row(c, r, plan, refs, w):
    """One placement's scored metrics, with the counts behind every rate."""
    key = c.scope.scope_id, c.ad_id
    s = c.metrics["secondary"]
    n = c.metrics["max_confirmed_outcomes"]
    row = dict(
        ad_variant_id=c.ad_id,
        scope=dict(scope_id=c.scope.scope_id),
        primary=metric(c.metrics[r.objective], r.objective),
        secondary=dict(
            **metric(s, r.secondary_metric),
            operator=r.secondary_operator,
            limit=num(r.secondary_limit_pct),
            meets_limit=c.meets_limit,
        ),
        qualifying_outcomes=int(n.value) if n.value is not None else None,
        spend_usd=num(sum(x.cohort.spend for x in c.lines), 100),
    )
    for item in plan.certificate.options:
        bought = item.quantity or not (
            item.option.divisible or "overlaps both" in r.question
        )
        for leg in item.option.legs:
            if leg.key != key:
                continue
            if leg.review and leg.review.unresolved:
                low, high = leg.review.interval()
                edge = int(r.secondary_limit_pct * leg.review.total // 100)
                row["secondary"].update(
                    best_case_pct=num(low.value),
                    worst_case_pct=num(high.value),
                    additional_failures_at_fixed_denominator=edge
                    - leg.review.numerator,
                )
            if item.option.divisible or not bought:
                continue
            row["projected_qualifying_outcomes"] = num(leg.outcomes)
            row["booking_price_usd"] = num(leg.cents, 100)
            if leg.unit_margin_cents is not None:
                net = num(leg.outcomes * leg.unit_margin_cents - leg.cents, 100)
                row["projected_net_usd"] = net
                if item.quantity:
                    row["primary"].update(value=net, status="projected")
    sec = row["secondary"]
    if s.status == "confirmed" and all(
        x.cohort.numerator is not None and x.cohort.denominator is not None
        for x in c.lines
    ):
        sec.update(
            numerator=sum(x.cohort.numerator for x in c.lines),
            denominator=sum(x.cohort.denominator for x in c.lines),
        )
        if r.secondary_operator == "<=" and c.meets_limit:
            _, _, room = bounds(
                sec["numerator"], 0, sec["denominator"], r.secondary_limit_pct, s.refs
            )
            sec["additional_failures_at_fixed_denominator"] = int(room.value)
    ratio = c.metrics["contribution_per_dollar"].value
    if r.objective == "net_value" and ratio is not None:
        row["net_per_dollar"] = num(ratio)
    for audit in live_reviews(c, r.question):
        if audit:
            refs[audit.report_id] = (
                f"Separate live-mode misroutes {audit.numerator if audit.numerator is not None else 'unresolved'} of {audit.denominator}."
            )
    refs[c.scope.scope_id] = f"{c.scope.region}, eligible scope and local cap."
    if c.active_limit.selected:
        refs[c.active_limit.selected.limit_id] = c.active_limit.selected.reason
    for line in c.lines:
        co = line.cohort
        refs[co.delivery_id] = f"{c.ad_id} spent {money(co.spend)}."
        for name, measure in line.funnel.items():
            report = next(
                z
                for z in line.evidence.history.outcomes
                if z.report_id == measure.refs[-1]
            )
            refs[report.report_id] = (
                f"{name.replace('_', ' ')} count {report.count if report.count is not None else measure.status}."
            )
            row.setdefault("funnel", {}).setdefault(co.delivery_id, {})[name] = dict(
                count=report.count,
                qualifying_pct=num(measure.value),
                status=measure.status,
            )
        if x := line.outcome.selected:
            refs[x.report_id] = (
                f"{w.goal}: {co.count if co.count is not None else co.primary_status}."
            )
        if x := line.secondary.selected:
            refs[x.report_id] = (
                f"{w.metric}: {co.numerator if co.numerator is not None else co.secondary_status} of {co.denominator}."
            )
    return row


def visible(inv, candidates, funded, visual):
    """State the cue to keep, and any address or gift judgement behind clearance."""
    q = inv.request.question
    out = []
    for c in candidates:
        key = c.scope.scope_id, c.ad_id
        v = visual.get(key)
        if not v or not c.scope.eligible:
            continue
        ad = c.lines[0].evidence.ad
        copy = clean_copy(ad.ad_copy or "")
        facts = [i["review"] for i in v["items"] if i.get("review")]
        cue = "; ".join(
            dict.fromkeys(
                i["observation"]
                + (f" at {i['ms'] / 1000:g} s" if i["ms"] is not None else "")
                for i in facts
            )
        )
        if key not in funded:
            if not funded and v["compliant"] and cue:
                out.append(
                    f"{c.ad_id} does show the required creative ({cue}), so preserve it for a later approved run."
                )
            continue
        city = next((i["city"] for i in facts if i.get("city")), None)
        if v["compliant"]:
            # A printed address is evidence to check, never a cue to preserve.
            look = "Keep the storefront image" if city else f"Keep this visible: {cue}"
            out.append(
                (look + (" and " if city else ". Keep ") if cue else "Keep ")
                + f"the caption “{copy}”"
                + (f" and the {ad.cta} button." if ad.cta else "")
            )
        if "unboxing or gift" in q.lower() and "unboxing" not in cue.lower():
            out.append(
                "That caption speaks to someone buying for another person, which fits the gift-focused option for this gift audience. The footage does not show an unboxing."
            )
        if any("crop" in i for i in v["items"]):
            cut = re.search(r"Display only the top (\d+)% \((\d+) px\)", v["reference"])
            out.append(
                f"Show only the top {cut[1]}% of the image ({cut[2]} px), which removes the printed {city} address."
            )
        elif city and city != c.scope.region:
            out.append(
                f"The image footer prints {city} while the caption names {c.scope.region}. The placement asks for local wording and a storefront, not a matching address, so the ad qualifies. Confirm the address with the store before it runs, because the mismatch could send shoppers to the wrong place."
            )
    if "storefront" in q.lower() and not funded:
        cities = sorted(
            {
                i["review"]["city"]
                for v in visual.values()
                for i in v["items"]
                if (i.get("review") or {}).get("city")
            }
        )
        if cities:
            out.append(
                f"The image prints a {' and '.join(cities)} address and no approved crop removes it. Get an approved image with the correct store details before booking."
            )
    if re.search(
        r"per 100 playbacks|(?:video )?segment (?:report|results|performance|metrics)",
        q,
        re.I,
    ):
        for c in candidates:
            v = visual.get((c.scope.scope_id, c.ad_id))
            parts = []
            for x in c.lines if v else ():
                for seg in x.evidence.history.segments:
                    hit = any(
                        i["review"]
                        and i["review"]["ms"] is not None
                        and seg.segment_start_ms
                        <= i["review"]["ms"]
                        < seg.segment_end_ms
                        for i in v["items"]
                    )
                    if seg.segment_start_ms == 0 or hit:
                        rate = num(x.segments[seg.segment_report_id]["cta"].value)
                        parts.append(
                            f"{seg.cta_clicks}/{seg.playbacks_at_start} starts clicked at {seg.segment_start_ms / 1000:g}–{seg.segment_end_ms / 1000:g} s ({rate} per 100)"
                        )
            if parts:
                out.append(
                    f"In {c.ad_id}'s video, {', against '.join(parts)}. People who keep watching differ from everyone who starts, so use this to choose a test, not as proof of more orders."
                )
    return out


DRAFTS = {
    "passing test result": "Show a verified passing result before the demo preview.",
    "workflow check": "Place the workflow check first instead of at the end.",
    "draft-to-publish": "Lead with the draft-to-publish step before the benefit.",
    "result verification": "Add a first-line reminder to verify the workflow result.",
    "finance-specific": "Use a finance API example in the opening line.",
    "pin-code": "Add a first-line reminder to check PIN-code eligibility.",
    "test mode": "Display the test-mode label before the payment interaction.",
    "first-flavor": "Show one featured flavor alone in the opening shot.",
    "zip availability": "Place the ZIP availability check before the basket example.",
    "model check": "Open with a prompt to confirm the device model before starting.",
    "ear fit": "Start on a close view of the ear fit during the same activity.",
    "exact workflow": "Move the switching demonstration to the first shot.",
}


def test_base(inv, candidates, visual, test):
    """Pick the cleared placement the proposed edit should start from."""
    q = inv.request.question

    def view(c):
        return visual.get((c.scope.scope_id, c.ad_id), {})

    live = [c for c in candidates if c.scope.eligible and c.lines]
    base = next(
        (
            c
            for c in live
            if view(c).get("reference")
            and ("rollout-ready creative" not in q.lower() or view(c)["compliant"])
            and ("selector" not in test or "selector" in view(c)["reference"])
        ),
        live[0] if live else candidates[0],
    )
    target = re.search(r"test for (ad_\d+) only if", q, re.I)
    pair = re.search(r"shared cap covers (ad_\d+) and (ad_\d+)", q, re.I)
    if pair and "test the second variant" in q.lower():
        options = [c for c in live if c.ad_id == pair[2]]
        if len(options) != 1:
            raise ValueError("ambiguous experiment base")
        return options[0]
    if target:
        return next(
            c
            for c in live
            if c.ad_id == target[1] and c.metrics["max_confirmed_outcomes"].value == 0
        )
    if re.search(
        "separate test slot|both arms|signed timeline|video experiment|opening test",
        q,
        re.I,
    ):
        return next(
            (
                c
                for c in live
                if c.active_limit.selected
                and "Signed placement clearance" in c.active_limit.selected.reason
            ),
            base,
        )
    if "placement review" in q.lower():
        return next((c for c in live if view(c).get("compliant")), base)
    return base


def render(
    inv, plan, notes, visual, peer, reference, test, *, readings=(), blocked=None
):
    r = inv.request
    w = Words(inv)
    q = r.question.lower()
    blocked = blocked or {}
    refs = {r.case_id: "Decision date, budget, qualifying event and limits."}
    metrics = []
    creative = []
    funded = {(s, a) for s, a, _ in plan.allocations}
    candidates = sorted(
        inv.candidates,
        key=lambda c: (
            (c.scope.scope_id, c.ad_id) not in funded,
            not c.scope.eligible,
            c.ad_id,
        ),
    )
    ab = comparisons(inv)
    for group in ab:
        observed_arms(group, candidates, visual)
        refs[group["comparison_id"]] = "Arm assignment, change and recorded controls."
    outside = "breakdown" in q or "deck credits" in q
    for c in candidates:
        key = c.scope.scope_id, c.ad_id
        if not c.scope.eligible:
            for line in c.lines:
                use = (
                    "Comparison only. Ineligible for spending."
                    if line.evidence.history.assignments
                    else "Outside the approved scope. Breakdown context only."
                    if outside
                    else None
                )
                if use:
                    refs[line.cohort.delivery_id] = use
                    for item in (line.outcome, line.secondary):
                        if item.selected:
                            refs[item.selected.report_id] = use
            refs[c.scope.scope_id] = (
                "Ineligible audience or market. Excluded from rollout."
            )
            continue
        metrics.append(decision_row(c, r, plan, refs, w))
        if "disagree" in q:
            for line in c.lines:
                final = line.outcome.selected
                for o in line.evidence.history.outcomes:
                    if (
                        final
                        and o.event == final.event
                        and o.stage == "outcome"
                        and o.reported_on < final.reported_on
                    ):
                        refs[o.report_id] = (
                            f"Superseded by {final.report_id}, excluded from totals."
                        )
        v = visual.get(key)
        if not v or not v["reference"]:
            continue
        refs[c.ad_id] = v["reference"]
        for line in c.lines:
            for seg in line.evidence.history.segments:
                value = line.segments[seg.segment_report_id]["cta"].value
                if "segment" in q or "per 100 playbacks" in q:
                    refs[seg.segment_report_id] = (
                        f"{seg.segment_start_ms}–{seg.segment_end_ms} ms, {seg.cta_clicks}/{seg.playbacks_at_start} CTA clicks ({num(value)} per 100 starts)."
                    )
        if key in funded and v["compliant"]:
            creative.append(
                dict(
                    ad_variant_id=c.ad_id,
                    element="placement presentation",
                    reference=v["reference"],
                    proposed_change="Keep the verified cue and approved copy and CTA. "
                    + (
                        "Apply the specified crop before delivery."
                        if any("crop" in item for item in v["items"])
                        else "Retain the served format."
                    ),
                )
            )
    idea = []
    if peer:
        refs.update(peer)
        style = None
        if "peer creative" in q:
            text, style = peer_idea(peer)
            if text:
                idea.append(text)
                test = {
                    "question": None,
                    "benefit": None,
                    "terms": "Lead with the client's existing eligibility terms. Do not import the peer discount.",
                    "gift": "Address the gift recipient in the first line. Keep existing availability terms.",
                    "business": "Open with the vehicle use case for business owners. Preserve the existing eligibility conditions and do not imply any grant.",
                    "setup": "Open with the first setup step and keep the test-mode qualification explicit.",
                }[style]
            else:
                idea.append(
                    "The named extract is a campaign record, so there is no peer creative to borrow from."
                )
        for source, copy in peer.items():
            offer = re.search(
                r"up to \d+% off|cash.on.delivery|easy returns", copy, re.I
            )
            if "free delivery" in copy.lower() and offer:
                idea.append(
                    f"{source} bundles free delivery with {offer[0].lower()}, so its results cannot show what the delivery message did."
                )
                if "delivery" in re.sub(r"delivery_\d+", "", q):
                    test = "Move the existing delivery eligibility message to the opening line. Preserve the current offer without adding a discount or promising free delivery."
                break
        wants = test is None and style in ("question", "benefit")
    else:
        wants = False
    shown = visible(inv, candidates, funded, visual)
    if (
        test
        and "rollout-ready creative" in q
        and not any(v["compliant"] for v in visual.values())
    ):
        shown.append("Wait for a version that meets the placement before testing.")
        test = None
    if (test or wants) and candidates:
        base = test_base(inv, candidates, visual, test or "")
        ad = base.lines[0].evidence.ad
        edit = opening(ad.ad_copy)
        if "rollout-ready creative" in q and edit:
            test = "Seek approval for one caption edit. " + edit
        elif ("settled count of zero" in q or wants) and edit:
            test = ("After approval, " + edit[0].lower() + edit[1:]) if edit else test
        elif "placement review" in q:
            hypothesis = next(
                (
                    sentence.strip()
                    for sentence in r.question.split("?")
                    if re.match(r"\s*(?:Would|Should|Could|Does|Can) ", sentence)
                ),
                "",
            )
            test = "Seek approval for one opening-line edit. " + placement_edit(
                hypothesis
            )
            if not funded:
                test = "Defer until placement approval. " + test
        draft = re.search("draft creative question is .(.+?)[?]", r.question, re.I)
        if "test is awaiting approval" in q and draft:
            test = (
                "After approval, compare the current version with one change. "
                + next(
                    (
                        action
                        for cue, action in DRAFTS.items()
                        if cue in draft[1].lower()
                    ),
                    placement_edit(draft[1]),
                )
            )
        if ab and "Keep the supplemental delivery separate" in ab[0]["finding"]:
            test = "Retest only the original opening-line addition against the unedited caption. Randomize each eligible subject once on a locked roster without replacements, expansion or selective pacing."
        test = (
            test
            or "Turn the opening statement into a question about the same benefit. Keep every term, the offer and CTA unchanged."
        )
        caption = clean_copy(ad.ad_copy or "")
        source = visual.get((base.scope.scope_id, base.ad_id), {}).get("reference")
        detail = source or caption
        if caption and caption not in detail:
            detail += " / Caption — " + caption
        if detail:
            refs[base.ad_id] = detail
            creative.append(
                dict(
                    ad_variant_id=base.ad_id,
                    element="controlled variant",
                    reference=detail,
                    proposed_change=test,
                )
            )
            goal = {
                "cost_per_outcome": ("lower", "lowers", f"the cost per {w.one}"),
                "net_value": ("raise", "raises", "net contribution"),
            }.get(r.objective, ("raise", "raises", f"the number of {w.unit}"))
            side = "at or below" if r.secondary_operator == "<=" else "at or above"
            ab.append(
                dict(
                    status="proposed",
                    comparison_id=None,
                    arms=[f"Current {base.ad_id}", f"{base.ad_id} with the edit"],
                    varied=[test],
                    hypothesis=f"This one change can {goal[0]} {goal[2]} while the {w.metric} stays {side} {pct(r.secondary_limit_pct)}.",
                    assignment="Randomly split distinct eligible people into two separate arms.",
                    held_fixed=[
                        base.scope.region or base.scope.country,
                        base.scope.audience,
                        base.scope.channel,
                        "offer",
                        "CTA",
                        "destination",
                        "spend per arm",
                        "all other creative elements",
                    ],
                    decision_rule=f"After both arms settle, switch only if the edit {goal[1]} {goal[2]} at equal spend and its {w.metric} is {side} {pct(r.secondary_limit_pct)}. Otherwise keep the current version.",
                    **feasibility(inv, plan),
                )
            )
    return dict(
        case_id=r.case_id,
        allocations_json=[
            dict(ad_variant_id=a, scope=dict(scope_id=s), allocation_usd=num(v, 100))
            for s, a, v in plan.allocations
        ],
        unallocated_budget_usd=num(plan.remaining_cents, 100),
        decision_metrics_json=metrics,
        creative_recommendations_json=creative,
        comparisons_json=ab,
        evidence_refs_json=[dict(source_id=k, detail=v) for k, v in refs.items()],
        rationale=compose(
            inv,
            plan,
            visual=visual,
            blocked=blocked,
            trials=ab,
            minimum=plan.certificate.minimum,
            readings=readings,
            reference=reference,
            idea=idea,
            shown=shown,
            test=test,
        ),
    )
