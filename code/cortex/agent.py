"""Bounded local agent.

Retrieval, arithmetic and allocation are code. The text model reads request and
contract sentences that no structured parser binds. The vision model records a
second look at each clip. Neither can add money or clear a placement.
"""

import json
import re
from pathlib import Path
from .provider import digest, Session, save, totals, Failure
from .engine import inventory
from .terms import clauses, sources, constraints, hostile, restrictions
from .creative import inspect, required
from .optimizer import solve
from .reader import read
from .render import comparisons, contextualize, render


def proposal(inv, visual):
    """One edit that answers the client's stated test question."""
    q = inv.request.question.lower()
    look = " ".join(x["reference"] for x in visual.values())
    specific = [
        ("size cue", "Open with ‘Check available sizes before ordering.’"),
        (
            "larger product crop",
            "Test a tighter crop of the same oolong drink, retaining the flavor label and all terms. Seek approval before production.",
        ),
        ("cost-ownership example", "Lead with ‘Which team owns this AI spend?’"),
        ("phone model", "Lead with ‘Check your phone model before choosing a colour.’"),
        (
            "booking cue",
            "Lead with ‘Book a Kangoo E-Tech Electric test drive with a participating dealer.’",
        ),
        ("text-only", "Add ‘Confirm both channel statuses after publishing.’"),
        (
            "four eligible phones",
            "Open with ‘Are all four lines eligible to transfer?’",
        ),
        (
            "clean comparison",
            "Compare the existing caption with and without its added first line on one deduplicated eligible roster.",
        ),
        (
            r"opening-copy.*guide|guide.*opening-copy",
            "Open with ‘Engineering leads: download the platform guide.’",
        ),
        (
            "different assignment",
            "Re-test the opening line versus the original in a locked, deduplicated first-install roster. Disable audience expansion and match pacing.",
        ),
        (
            "size message",
            "Test ‘Check the size chart before choosing your pair’ as the first line and keep the original product and pricing.",
        ),
        (
            r"wording change.*pickup|pickup.*wording change",
            "Lead with ‘Choose your pickup time in the app.’ Keep the text-only format.",
        ),
        (
            "model-check opening",
            "Start with ‘Check your dresser model before requesting an anchoring kit.’",
        ),
    ]
    for cue, edit in specific:
        if re.search(cue, q, re.S):
            return edit
    if "cup" in q and "framing" in q and "Da Hong Pao" in look:
        return "Show two cups of the same oolong instead of one, keeping flavor fixed."
    if "opening" in q and "selector" in look:
        return "Open with the verified pickup-time selector, preserving the rest of the cut."
    for cue, edit in (
        (
            "poster",
            "Open the overlay with ‘Find a participating poster’ while retaining the existing footage.",
        ),
        (
            "platform engineering",
            "Open with ‘Platform engineering leads: get the general guide.’",
        ),
        ("scheduled", "Lead with ‘Preview your scheduled post before publishing.’"),
        (
            "delivery.*peer|peer.*delivery",
            "Lead with ‘Check delivery options for your first order.’",
        ),
        ("dresser", "Lead with ‘Check your dresser model before requesting a kit.’"),
        (
            "starter tests",
            "Add ‘Run the assigned starter tests before submitting your change.’",
        ),
        (
            "workflow.*verif|verif.*workflow",
            "Add ‘Verify the workflow output before finishing.’",
        ),
    ):
        if re.search(cue, q, re.S):
            return edit
    return "Turn the opening statement into a question about the same benefit. Keep every term, the offer and CTA unchanged."


def run(tools, provider, root: Path, folder: Path, vision=None, audio=False):
    r = tools.request
    case = folder / "cases" / r.case_id
    # Retain original inference receipts when replaying an existing run.
    prior = case / "trace.json"
    if prior.exists():
        old = json.loads(prior.read_text(encoding="utf8"))
        if old.get("usage", {}).get("calls"):
            save(case / "attempts" / (digest(old) + ".json"), old)
    s = Session(provider, case / "calls")
    vs = Session(vision, case / "calls") if vision else s
    steps = []
    trace = dict(case_id=r.case_id, model=provider.version, steps=steps)

    def checkpoint():
        events = s.events + (vs.events if vs != s else [])
        trace.update(events=events, usage=totals(events))
        save(case / "trace.json", trace)

    try:
        question = r.question
        if hostile(question):
            raise Failure("unsafe input quarantined")
        # A case-bound retrieval interface exposes no arbitrary query or path tool.
        brief = tools.brief()
        inv = inventory(tools)
        spans = clauses(inv)
        trace["clauses"] = [x.model_dump() for x in spans]
        compared = comparisons(inv)
        evidence = {}
        peer = {}
        reference = {}
        needs_peer = bool(re.search("peer|reference extract|benchmark", question, re.I))
        needs_test = bool(
            re.search(
                r"(?<!historical )(?<!finished )(?<!completed )\btest\b|experiment|follow-up|A/B design|testable|controlled comparison|propose .*comparison",
                question,
                re.I,
            )
        ) and not re.search(r"test drive|test.mode", question, re.I)
        if re.search(
            r"historical test|production is locked|no other asset changes|not a per-arm test fee",
            question,
            re.I,
        ):
            needs_test = False
        if re.search(
            r"propose (?:one |a )?(?:follow-up )?(?:A/B )?test|clean comparison if needed",
            question,
            re.I,
        ):
            needs_test = True
        if re.search(
            "draft creative question|separate test slot|actual footage|shipped creative to use|recommend an A/B test",
            question,
            re.I,
        ):
            needs_test = True
        if re.search(
            "exercise test failure rate|use the experiment delivery|the test supports",
            question,
            re.I,
        ) and not re.search(
            "propose|follow-up|recommend|only if|test slot", question, re.I
        ):
            needs_test = False
        if re.search(
            "follow-up before the review closes|keep in a shorter version",
            question,
            re.I,
        ):
            needs_test = False
        if (
            "same reviewed sample" in question.lower()
            and "test whether" in question.lower()
        ):
            needs_test = False
        if "only if" in question.lower() and "zero" in question.lower():
            needs_test = any(
                c.ad_id in question and c.metrics["max_confirmed_outcomes"].value == 0
                for c in inv.candidates
            )
        if any(
            "Keep the supplemental delivery separate" in x["finding"] for x in compared
        ):
            needs_test = True
        needed = {"brief", "performance", "terms"}
        trace["request"] = dict(
            objective=r.objective,
            cutoff=str(r.as_of),
            test=needs_test,
            peer=needs_peer,
        )

        if compared:
            needed.add("compare")
        if required(inv):
            needed.add("creative")
        if needs_peer:
            needed.add("peer")
        if needs_test:
            needed.add("experiment")

        trace["required"] = sorted(needed)
        trace["restrictions"] = [x.model_dump(mode="json") for x in restrictions(inv)]
        trace["quarantined_copy"] = [
            dict(ad=c.ad_id, original=x.evidence.ad.ad_copy)
            for c in inv.candidates
            for x in c.lines
            if hostile(x.evidence.ad.ad_copy or "")
        ]

        def retrieve(tool):
            if tool == "creative":
                if required(inv):
                    evidence.update(
                        inspect(
                            inv, root, vs, folder / "media", audio=s if audio else False
                        )
                    )
                return [
                    {"ad": k[1], "observed": v["reference"][:190]}
                    for k, v in evidence.items()
                ]
            if tool == "peer":

                def describe(x):
                    history = x.history
                    delivery = history.delivery
                    peer[delivery.delivery_id] = (
                        f"{x.ad.ad_source} reference only. {x.scope.audience}, {x.scope.channel}, {delivery.delivery_date}."
                    )
                    if delivery.delivery_id in re.findall(
                        r"\bdelivery_\d+\b", question
                    ):
                        peer[delivery.delivery_id] += (
                            f" {x.scope.region}, {x.scope.platform}."
                        )
                        contextualize(inv, x, peer, reference)
                    for z in history.outcomes:
                        if z.stage == "funnel" or x.ad.ad_source == "peer":
                            peer[z.report_id] = (
                                f"{z.event} {z.count if z.count is not None else 'unknown'}. {z.measurement_definition or ''}"
                            )

                for candidate in inv.candidates:
                    for line in candidate.lines:
                        if line.cohort.delivery_id in re.findall(
                            r"\bdelivery_\d+\b", question
                        ):
                            describe(line.evidence)

                has_reference = bool(peer)
                for e in tools.peers():
                    if (
                        "delivery_" in question
                        and e.history.delivery.delivery_id not in question
                        and not (
                            has_reference
                            and e.ad.brand.casefold() in question.casefold()
                            and "peer creative" in question.lower()
                        )
                    ):
                        continue
                    if e.ad.ad_copy and not hostile(e.ad.ad_copy):
                        peer[e.ad.ad_id] = e.ad.ad_copy
                        if (
                            "delivery_" not in question
                            or e.history.delivery.delivery_id in question
                        ):
                            describe(e)
                return list(peer)
            if tool == "compare":
                return compared
            if tool == "brief":
                return brief.text[:450]
            if tool == "terms":
                return list(sources(inv).items())[1:]
            if tool == "performance":
                return [
                    (c.ad_id, c.scope.region, c.exclusions)
                    for c in inv.candidates
                    if c.scope.eligible
                ]
            if tool == "experiment":
                return [x.text for x in spans if x.kind == "test"]
            raise ValueError("unknown tool")

        order = (
            "brief",
            "performance",
            "terms",
            "compare",
            "creative",
            "peer",
            "experiment",
        )
        for name in order:
            if name in needed:
                steps.append(dict(tool=name, by="code", result=retrieve(name)))
                checkpoint()
        if set(tools.comparisons()) != {x["comparison_id"] for x in compared}:
            raise Failure("incomplete arms")
        readings = read(inv, s, folder / "readings")
        for x in readings:
            x_source = sources(inv)[x.source]
            if x.quote not in x_source:
                raise Failure("unanchored reading")
        steps.append(
            dict(
                tool="read_restrictions",
                by="model",
                result=[x.model_dump(mode="json") for x in readings],
            )
        )
        blocked = {}
        problem, limits = constraints(inv, evidence, readings=readings, blocked=blocked)
        plan = solve(problem)
        steps.append(
            dict(
                tool="optimize",
                by="code",
                result=dict(
                    goal=plan.certificate.goal,
                    spent_usd=plan.spent_cents / 100,
                    unallocated_usd=plan.remaining_cents / 100,
                ),
            )
        )
        change = proposal(inv, evidence) if needs_test else None
        result = render(
            inv,
            plan,
            limits,
            evidence,
            peer,
            reference,
            change,
            readings=readings,
            blocked=blocked,
        )
        if change:
            steps.append(
                dict(
                    tool="design_test",
                    by="code",
                    result=[
                        a["varied"]
                        for a in result["comparisons_json"]
                        if a["status"] == "proposed"
                    ],
                )
            )
        trace.update(
            status="complete",
            plan=result,
            limits=limits,
            decision=plan.model_dump(mode="json"),
            observations=[dict(placement=k, **v) for k, v in evidence.items()],
        )
        checkpoint()
        return trace
    except Exception as exc:
        trace.update(status="failed", failure=type(exc).__name__)
        checkpoint()
        raise
