"""Model reading of restrictions the structured parsers did not bind.

The model only names the kind of restriction in one exact source sentence. Code
grounds the amount, placements and effect. A reading can lower a cap, raise the
evidence bar, block a placement or hold the plan. It can never release money.
"""

import json
import re
from fractions import Fraction as F
from .models import Record, cents
from .terms import BOUND, clauses, restrictions

KINDS = {
    "spending_ceiling": "it caps how much money may be spent on an ad, market or the whole plan.",
    "money_held_back": "it tells us to keep part of the budget unspent.",
    "evidence_minimum": "it demands a minimum number of results before an ad can get money.",
    "do_not_fund": "it blocks, pauses or withdraws an ad, a market or all spending.",
    "ordinary_text": "anything else. Questions, background, how to count a result, test design, instructions on what to review, remaining budget, examples, and other accounts are ordinary_text.",
}
PROMPT = (
    "Classify one sentence from a client's advertising request.\n"
    + "\n".join(f"{k}: {v}" for k, v in KINDS.items())
    + "\nSentence: "
)
SCHEMA = dict(
    type="object",
    properties=dict(kind=dict(type="string", enum=list(KINDS))),
    required=["kind"],
    additionalProperties=False,
)
SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
SHARES = {
    "half": F(1, 2),
    "a third": F(1, 3),
    "one third": F(1, 3),
    "two thirds": F(2, 3),
    "a quarter": F(1, 4),
    "one quarter": F(1, 4),
    "three quarters": F(3, 4),
}
# A label alone never stops the plan. The sentence must also use limiting words.
CUES = dict(
    spending_ceiling=r"\bcap(?:s|ped)?\b|ceiling|limit|\blid\b|\bmax|no more|\b(?:not?|never) \w* ?(?:over|above|beyond|past|exceed)|at most|exceed|up to\b|tops? out|restrict|allowance|tight",
    money_held_back=r"\b(?:back|keep|reserve\w*|aside|unspent|buffer|sav\w+|leave|retain|protect|off the table)\b",
    evidence_minimum=r"minimum|at least|enough|requir|\bneeds?\b|\bmust\b|fewer|less than|\bshort|\bunder\b|below|until|unless|or more|\bnot yet\b|threshold|\bbar\b|proven|track record|sufficient",
)
# Plain withdrawal wording about a named ad is honoured even if the label misses it.
STOPPED = r"\b(?:withdr[ae]w\w*|revok\w+|rescind\w*|suspend\w*|paus(?:e|ed|ing)|halt\w*|banned|frozen|pulled)\b"
RESUMED = r"\b(?:resum\w+|reinstat\w+|lifted|approved again|no longer|not)\b"
ARTWORK = r"artwork|crop|render|creative|visual|image|video|footage|caption|\bcopy\b|\bcut\b|-second"


class Reading(Record):
    source: str
    quote: str
    kind: str
    effect: str
    reason: str
    amount: int | None = None
    placements: tuple[tuple[str, str], ...] = ()
    separately: bool = False


def spelled(text):
    """Rewrite small spelled-out numbers as digits, so amounts can be grounded."""
    ones = "|".join(SMALL)
    text = re.sub(
        rf"\b({'|'.join(TENS)})(?:[- ]({ones}))?\b",
        lambda m: str(
            (TENS.index(m[1].lower()) + 2) * 10
            + (SMALL.index(m[2].lower()) if m[2] else 0)
        ),
        text,
        flags=re.I,
    )
    text = re.sub(
        rf"\b({ones})\b", lambda m: str(SMALL.index(m[1].lower())), text, flags=re.I
    )
    return re.sub(
        r"\b(?:(\d+)|a) hundred(?: and (\d+)| (\d+))?\b",
        lambda m: str(int(m[1] or 1) * 100 + int(m[2] or m[3] or 0)),
        text,
        flags=re.I,
    )


def amount(text, budget):
    """A single dollar amount or a stated share of the budget, in cents."""
    plain = spelled(text).replace(",", "")
    found = {
        cents(a or b)
        for a, b in re.findall(
            r"(?:\$|USD )(\d+(?:\.\d{1,2})?)|\b(\d+(?:\.\d{1,2})?) dollars", plain
        )
    }
    if found:
        return found.pop() if len(found) == 1 else None
    money = r"(?: of)? (?:the |our |this |its )?(?:whole |total |remaining )*(?:budget|balance|money|funds)"
    for word, share in SHARES.items():
        if re.search(rf"\b{word}{money}", text, re.I):
            return int(budget * share)
    if m := re.search(rf"(\d+)%{money}", plain, re.I):
        return int(budget * F(int(m[1]), 100))
    return None


def already_bound(text, inv, parsed):
    """Name the structured reader that consumes this sentence, if there is one."""
    q = inv.request.question
    if any(
        x.quote == text and x.kind in ("cap", "minimum", "prohibition") for x in parsed
    ):
        return "restriction parser"
    if (
        re.match(r"(?:only )?(?:count|credit)\b", text, re.I)
        or re.search(
            r", (?:only )?(?:count|credit) (?:one|an?|each|only)\b", text, re.I
        )
        or re.search(r"\bcounts?[.]?$|\bcounts (?:once|after|when)\b", text, re.I)
    ) and "$" not in text:
        return "qualifying outcome"
    if re.match(r"(?:for example|hypothetically|example:|suppose)", text, re.I):
        return "illustration"
    if re.search(r"shared cap (?:covers|published)", text, re.I):
        return "shared cap reader"
    if re.search(r"per arm|each arm|both arms|test slot|one-time \$", text, re.I):
        return "test pricing reader"
    if "contribution terms published" in text:
        return "contribution reader"
    if "overlaps both" in q and re.search(
        r"spend \$\d|each option at most once|every funded market|combined projected",
        text,
        re.I,
    ):
        return "fixed booking reader"
    if re.search(BOUND, text, re.I):
        return "uncertainty reader"
    if text.endswith("?") and not re.search(r"\d|\$", spelled(text)):
        return "question"
    return None


def scope_of(text, inv, source):
    """Placements a sentence applies to. An unknown name is not silently widened."""
    live = [c for c in inv.candidates if c.scope.eligible]
    key = lambda c: (c.scope.scope_id, c.ad_id)  # noqa: E731
    if source != inv.request.case_id:
        return tuple(
            key(c)
            for c in live
            if c.active_limit.selected and c.active_limit.selected.limit_id == source
        )
    if ids := set(re.findall(r"\b(?:ad|scope)_\d+\b", text)):
        return tuple(key(c) for c in live if ids & set(key(c)))
    if regions := {
        c.scope.region
        for c in inv.candidates
        if c.scope.region and c.scope.region in text
    }:
        return tuple(key(c) for c in live if c.scope.region in regions)
    return tuple(map(key, live))


def ground(kind, text, inv, source):
    """Turn a label into a checked effect. Anything unclear becomes a hold."""
    r = inv.request
    where = scope_of(text, inv, source)
    value = amount(text, r.budget_cents)
    named = source != r.case_id or bool(
        re.search(r"\b(?:ad|scope)_\d+\b", text)
        or any(c.scope.region and c.scope.region in text for c in inv.candidates)
    )
    signed_limit = re.search(rf"\b{r.secondary_limit_pct}%", text)

    supported = kind not in CUES or re.search(CUES[kind], text, re.I)

    def result(effect, reason, amount=None, placements=where):
        return Reading(
            source=source,
            quote=text,
            kind=kind,
            effect=effect,
            reason=reason,
            amount=amount,
            placements=placements,
            separately=bool(
                re.search(r"\beach\b|apiece|per ad\b|any single|every ad\b", text, re.I)
            ),
        )

    if kind == "ordinary_text":
        if (
            named
            and where
            and re.search(STOPPED, text, re.I)
            and not re.search(RESUMED, text, re.I)
        ):
            return result("block", "withdrawal wording")
        return result("none", "no restriction")
    if kind == "money_held_back" and re.search(
        r"\bthe most\b|\bat most\b|no more than|\babsolute most\b", text, re.I
    ):
        kind = "spending_ceiling"
    if named and not where:
        return result("none", "names no eligible placement")
    if (
        kind == "do_not_fund"
        and value
        and re.search(r"\b(?:over|above|beyond|more than|past|exceed)\b", text, re.I)
    ):
        kind = "spending_ceiling"
    if kind == "spending_ceiling":
        if value is not None:
            return result("cap", "stated ceiling", value)
        if signed_limit:
            return result("bound", "secondary limit")
        if re.search(r"(?:applicable|current|approved|ad|market) (?:ad )?caps", text):
            return result("bound", "recorded caps")
        if re.search(r"at most one\b", text, re.I):
            return result("bound", "one exclusive booking")
        if re.search(r"both safety checks", text, re.I):
            return result("bound", "separate audit")
        if re.search(ARTWORK, text, re.I) and "$" not in text:
            return result("bound", "creative check")
        if not supported:
            return result("none", "no limiting words")
        return result("hold", "ceiling without a usable amount")
    if kind == "money_held_back":
        if value is not None:
            return result("cap", "reserved amount", max(0, r.budget_cents - value))
        if not supported:
            return result("none", "no limiting words")
        return result("hold", "reserve without a usable amount")
    if kind == "evidence_minimum":
        counts = re.findall(r"(?<![$\d.])\b(\d+)\b(?!%|\.\d)", spelled(text))
        if len(counts) == 1 and int(counts[0]) > (0 if supported else 1):
            return result("minimum", "stated evidence bar", int(counts[0]))
        if signed_limit or re.search(r"\b(?:floor|share|rate)\b", text, re.I):
            return result("bound", "secondary limit")
        if not supported:
            return result("none", "no limiting words")
        return result("hold", "evidence bar without a usable number")
    if kind == "do_not_fund":
        if not re.search(r"\b(?:ad|scope)_\d+\b", text) and re.search(
            ARTWORK, text, re.I
        ):
            return result("bound", "creative check")
        if re.match(
            r"(?:\w+ must )?(?:fund|commit|book|spend|reserve)\b|\w+ must commit",
            text,
            re.I,
        ) and not re.search(
            r"\b(?:no|not|never|nothing|until|unless|without)\b", text, re.I
        ):
            return result("none", "affirmative spending instruction")
        return result("block" if named else "hold", "spending is stopped")
    raise ValueError("unknown reading")


def read(inv, session, cache):
    """Read each unbound sentence once. Identical sentences share one receipt."""
    parsed = list(restrictions(inv))
    out = []
    for span in clauses(inv):
        text = span.text.strip()
        reader = already_bound(text, inv, parsed)
        if reader:
            out.append(
                Reading(
                    source=span.source,
                    quote=text,
                    kind="structured",
                    effect="bound",
                    reason=reader,
                )
            )
            continue

        def check(d):
            if not isinstance(d, dict) or set(d) != {"kind"} or d["kind"] not in KINDS:
                raise ValueError("unknown kind")
            return d["kind"]

        kind = session.ask(
            PROMPT + json.dumps(text, ensure_ascii=False),
            SCHEMA,
            check,
            cache=cache,
            label="restriction",
        )
        out.append(ground(kind, text, inv, span.source))
    return tuple(out)
