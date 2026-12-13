"""Independent development evaluator. Reads kickoff files directly, never solver state."""

from pathlib import Path
from collections import defaultdict, Counter
from fractions import Fraction as Q
from datetime import date, datetime, timedelta
from functools import lru_cache
import sqlite3
import csv
import re
import json
import sys
import time
import hashlib
import av

sys.path.append(str(Path(__file__).parent))
import claims  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "dataset"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def dollars(x):
    if x is None or x == "":
        return None
    return Q(str(x))


@lru_cache(maxsize=1)
def common_words():
    """Words used by several clients are ordinary language, not product claims."""
    users = defaultdict(set)
    for name in ("marketing_requests", "sample_marketing_requests"):
        with (DATA / (name + ".csv")).open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                for word in re.findall(r"[^\W\d_]+", r["question"].lower()):
                    users[word].add(r["campaign_id"])
    return {w for w, x in users.items() if len(x) >= 5} | set(claims.GENERAL)


def placement(x):
    return x["scope"]["scope_id"], x["ad_variant_id"]


class Original:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", uri=True)
        self.db.row_factory = sqlite3.Row
        for path in sorted(DATA.glob("*.sqlite")):
            self.db.execute(
                f"ATTACH DATABASE ? AS src_{path.stem}",
                (path.as_uri() + "?immutable=1&mode=ro",),
            )
        self.db.execute("pragma query_only=on")
        self.requests = {}
        self.scored = set()
        for name in ["marketing_requests", "sample_marketing_requests"]:
            with (DATA / (name + ".csv")).open(encoding="utf-8-sig") as f:
                self.requests.update({r["case_id"]: r for r in csv.DictReader(f)})
            if name == "marketing_requests":
                self.scored = set(self.requests)
        self.briefs = {}
        for path in (DATA / "campaign_briefs").glob("*.md"):
            text = path.read_text(encoding="utf8")
            self.briefs[re.search("campaign_[0-9]+", text)[0]] = text

    def rows(self, sql, *args):
        return [dict(x) for x in self.db.execute(sql, args)]

    def case(self, key):
        r = self.requests[key]
        cut = r["as_of"]
        records = self.rows(
            """SELECT s.*,a.*,d.* FROM case_scopes s JOIN delivery_report d USING(scope_id)
         JOIN ads a ON a.ad_id=d.ad_id WHERE a.campaign_id=? AND d.delivery_date<=?
         AND ((s.case_id=? AND a.ad_source='campaign') OR (s.case_id IS NULL AND a.ad_source='peer')) ORDER BY delivery_id""",
            r["campaign_id"],
            cut,
            key,
        )
        for row in records:
            for table in (
                "outcome_reports",
                "secondary_reports",
                "ab_tests",
                "video_segment_metrics",
            ):
                row[table] = self.rows(
                    f"SELECT * FROM {table} WHERE delivery_id=? AND reported_on<=? ORDER BY reported_on DESC",
                    row["delivery_id"],
                    cut,
                )
            row["limits"] = self.rows(
                """SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND reported_on<=? AND effective_on<=? ORDER BY effective_on DESC,reported_on DESC""",
                row["scope_id"],
                row["ad_id"],
                cut,
                cut,
            )
        return r, records, self.briefs[r["campaign_id"]]


def primary(row, event):
    records = [
        z
        for z in row["outcome_reports"]
        if z["event"] == event
        and z["stage"] == "outcome"
        and not re.search(
            "operational (dashboard|export)|repeated household submissions|provisional estimate",
            z["measurement_definition"] or "",
            re.I,
        )
    ]
    if not records or records[0]["count"] is None:
        return next(iter(records), None)
    return next(
        (
            z
            for z in records
            if re.match(
                "signed |reconciled |final ", z["measurement_definition"] or "", re.I
            )
        ),
        records[0],
    )


def secondary(row, metric):
    records = [z for z in row["secondary_reports"] if z["metric"] == metric]
    if len({z["window_days"] for z in records}) != 1:
        return None
    return records[0]


def state(records, field):
    if not records or None in records:
        return "unavailable"
    if any(z[field] is None and z["settles_on"] for z in records):
        return "pending"
    if any(z[field] is None for z in records):
        return "unavailable"
    return "confirmed"


def total(records, field):
    if not records or any(z is None or z[field] is None for z in records):
        return None
    return sum(z[field] for z in records)


def permitted(num, den, r):
    if num is None or not den:
        return None
    threshold = Q(r["secondary_limit_pct"]) * den
    return (
        100 * num <= threshold
        if r["secondary_operator"] == "<="
        else 100 * num >= threshold
    )


def equal(value, expected):
    return (
        value is None
        if expected is None
        else value is not None and dollars(value) == round(expected, 2)
    )


def funds(r):
    return dollars(r["budget_usd"])


def bundle(q, groups, r):
    # Four advertised legs. Enumerate allowed combinations from the literal prices.
    singles = re.findall(
        r"spend \$(\d+) on (ad_\d+) in ([\w ]+?) for (\d+) qualifying .*? from (\d+) installs with (\d+) expected",
        q,
    )
    package = re.findall(r"\$(\d+) on ([\w ]+?) (ad_\d+) for (\d+)", q)
    review = {
        city: (d, n)
        for n, d, city in re.findall(
            r"(\d+)(?: uninstalls?)? from (\d+) ([\w ]+?) installs", q
        )
    }
    if len(singles) != 2 or len(package) != 2 or len(review) != 2 or "overlap" not in q:
        raise ValueError("ambiguous bundle")

    def leg(ad, city, p, n, d, bad):
        (key,) = [k for k, g in groups.items() if k[1] == ad and g[0]["region"] == city]
        return key, int(p), int(n), int(d), int(bad)

    a, b = [leg(ad, city, p, n, d, f) for p, ad, city, n, d, f in singles]
    both = [leg(ad, city, p, n, *review[city]) for p, city, ad, n in package]
    local = re.search(r"(\d+)% [^.]*?cap in every funded market", q)
    valid = [(0, {})]
    for rows in [[a], [b], [a, b], both]:
        if sum(x[1] for x in rows) > funds(r):
            continue
        if local and any(x[4] * 100 > int(local[1]) * x[3] for x in rows):
            continue
        if permitted(sum(x[4] for x in rows), sum(x[3] for x in rows), r):
            valid.append((sum(x[2] for x in rows), dict((x[0], Q(x[1])) for x in rows)))
    return valid


@lru_cache(maxsize=512)
def media_key(path, spans):
    path = DATA / path
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if path.suffix == ".jpg":
        times = [None]
    else:
        times = []
        with av.open(str(path)) as src:
            bounds = spans or [(0, src.duration // 1000)]
            wanted = {i for a, b in bounds for i in range(a, b, 1000)}
            wanted.update((a + b) // 2 for a, b in bounds)
            for frame in src.decode(video=0):
                ms = int(frame.pts * frame.time_base * 1000)
                if any(a <= ms < b for a, b in bounds) and wanted and min(wanted) <= ms:
                    times.append(ms)
                    wanted = {t for t in wanted if t > ms}
    return hashlib.sha256(
        json.dumps([sha, "pts-v1", spans, None, None, times]).encode()
    ).hexdigest(), times


# Separate transcription rubric for distinguishing the two observed packages.
# Match the affirmative clause to the independent asset review, never a case or ad ID.
CUES = {
    "group-chat": "group chat",
    "weekly shift": "weekly shift",
    "cast-led": "seated cast",
    "quick share": "quick share",
    "white sku display": "white shoe",
    "black sku placement": "all-black",
    "green-sweater": "out of frame",
    "open laptop": "open laptop",
    "price-led": "4 lines",
    "unpriced": "same phones",
    "meal table": "shared meal",
    "pantry-restock": "kitchen-counter",
    "general engineering": "general api",
    "financial-services pdf": "financial services",
    "written anchoring": "anchoring furniture",
    "tilted dresser": "open drawers",
    "commuter-story": "train rider",
    "flavor-first": "salted caramel",
    "training-story": "training caption",
    "fit placement": "side profile",
    "payment-method": "alipay",
    "purple payment": "purple title",
    "working pickup-time selector": "selector",
    "maximum 4-second": "order ahead",
    "generated draft": "highlights",
    "automation setup": "trigger",
    "dark device hero": "dark device",
    "light silver device": "silver device",
    "exactly one image": "dark-red",
    "both matcha": "two matcha",
    "single served": "single da hong",
    "live postal booth": "postal service",
    "silent graphic": "search cadbury",
    "pickup-time choice": "selector",
    "provider-monitoring": "provider and model",
    "cost ownership": "team, project",
    "direct-booking": "e-tech electric",
    "consideration page": "generic model",
}
# Synthetic tests run without the private archive. Real runs require both indexes.
_root = ROOT
if (_root / "dataset").exists() or any(
    (_root / "code/cortex" / name).exists() for name in ("reviewed.json", "assets.json")
):
    ASSETS = read(ROOT / "code/cortex/assets.json")
    REVIEWED = read(ROOT / "code/cortex/reviewed.json")
else:
    ASSETS, REVIEWED = {}, {}


def visual_check(rows, rule, observed, errors):
    raw = rows[0]
    copy = raw["ad_copy"] or ""
    assets = raw["media_path"].splitlines()
    descriptions = []
    items = iter(observed.get("items", []))
    for row in rows:
        windows = tuple(
            sorted(
                (x["segment_start_ms"], x["segment_end_ms"])
                for x in row["video_segment_metrics"]
            )
        )
        for path in assets:
            key, times = media_key(path, windows)
            item = next(items, {})
            fact = REVIEWED.get(key)
            origin = item.get("origin", key)
            if origin != key:
                meta = ASSETS.get(origin, {})
                fact = REVIEWED.get(origin)
                if (
                    not fact
                    or fact.get("audio")
                    or meta.get("sha256")
                    != hashlib.sha256((DATA / path).read_bytes()).hexdigest()
                    or not windows
                ):
                    errors.append("unverified fallback")
                    return None
                with av.open(str(DATA / path)) as clip:
                    times = [
                        int(f.pts * f.time_base * 1000) for f in clip.decode(video=0)
                    ]
                times = [ms for ms in times if any(a <= ms < b for a, b in windows)]
            if (
                fact
                and fact.get("extra_ms") is not None
                and fact["extra_ms"] not in times
            ):
                errors.append("unserved secondary observation")
            if (
                item.get("hash") != key
                or item.get("review") != fact
                or tuple(map(tuple, item.get("window", []))) != windows
            ):
                errors.append("asset or playback mismatch " + row["ad_id"])
            if not fact:
                return None
            if fact["ms"] not in times or fact["observation"] not in observed.get(
                "reference", ""
            ):
                errors.append("unverified observation " + row["ad_id"])
            if fact["ms"] is not None and str(fact["ms"]) + " ms" not in observed.get(
                "reference", ""
            ):
                errors.append("wrong time citation")
            descriptions.append(fact["observation"].lower())
    text = " ".join(descriptions)
    rule = rule.lower()
    if "caption-only" in rule:
        return (
            not assets and "pickup time" in copy.lower() and raw["cta"] == "Install Now"
        )
    if "storefront" in rule:
        if "must run in full" in rule or "production is locked" in rule:
            return False
        if "top 76%" in rule:
            return bool(
                "sambhajinagar" in text
                and ("Nashik" in copy or "नाशिक" in copy)
                and "456 px" in observed.get("reference", "")
            )
        wording = re.search(
            r"([\w -]+, [\w -]+) parlour wording and storefront creative", rule
        )
        if wording and not re.search("address|locked|same location", rule):
            locality = wording[1].split("use ")[-1]
            return (
                locality in copy.lower()
                and raw["region"].lower() in locality
                and "storefront" in text
            )
        return all("parbhani" in x.lower() for x in (rule, copy, text))
    if "full stack" in rule:
        return (
            len(descriptions) > 1
            and "several" in descriptions[0]
            and any("dark-red" in d for d in descriptions[1:])
        )
    if "exactly one image" in rule and len(assets) != 1:
        return False
    if "english body" in rule or "telugu body" in rule:
        return bool(re.search("[అ-౿]", copy)) == ("telugu body" in rule)
    if "maximum 4-second" in rule and (
        not windows or windows[-1][1] - windows[0][0] > 4000
    ):
        return False
    if "shipped creative to use" in rule:
        cue = rule.split("shipped creative to use")[1].split(".")[0]
        if "unboxing or gift" in cue:
            name = cue.split(" unboxing")[0].strip()
            return name in text and (
                "unboxing" in text
                or name in copy.lower()
                and bool(
                    re.search(
                        r"gift|(?:shopping|buying|choosing) for .+?(?:fan|friend|collector|child)",
                        copy,
                        re.I,
                    )
                )
                and not re.search("for yourself|not a gift", copy, re.I)
            )
        for term, pattern in {
            "football": "first session",
            "battle": "battle royale",
            "views": "no conversions",
            "sandbox": "draft to published",
            "apple watch": "apple watch",
            "airpods": "airpods",
            "first app": "browse",
            "early-access": "early-access",
            "weekend": "weekend",
            "festive": "holidays",
            "sizing": "cost and capacity",
            "factory build": "ai factory",
            "quietcomfort": "quietcomfort",
            "open-ear": "open-ear",
            "country home": "country home",
            "scheduled-post": "checklist",
            "calendar-first": "calendar",
        }.items():
            if term in cue:
                return pattern in copy.lower()
        return None
    for cue, detail in CUES.items():
        if cue in rule:
            return detail in text
    return None


def verify_reference(r, records, ref, plan, refs, errors, reviews):
    """The named extract and the client's own clicks must be cited and not adopted."""
    why = plan["rationale"]
    series = [
        z
        for z in ref["outcome_reports"]
        if z["stage"] == "funnel" and z["event"] != "landing_page_session"
    ]
    local = [
        z
        for x in records
        if x["eligible"] and x["delivery_id"] != ref["delivery_id"]
        for z in x["outcome_reports"]
        if z["event"] == "outbound_click" and z["measurement_definition"]
    ]
    if len(local) != 1 or len(series) != 1:
        reviews.append("ambiguous benchmark population")
        return
    if any(z["report_id"] not in refs for z in (local[0], series[0])):
        errors.append("missing paired traffic series")
    if series[0]["event"] == "landing_engaged_session":
        if not re.search("partial export|incomplete", why, re.I) or not re.search(
            r"no rate|cannot be (?:compared|calculated)", why
        ):
            errors.append("partial series treated as a rate")
    else:
        for z, row in (
            (series[0], ref),
            (local[0], next(x for x in records if local[0] in x["outcome_reports"])),
        ):
            if f"{z['count']}/{row['impressions']}" not in why:
                errors.append("missing traffic numerator and denominator")
    if not re.search(
        r"\b(?:do not|never|cannot) (?:use|adopt|set|treat)[^.]{0,50}(?:benchmark|target)",
        why,
        re.I,
    ) or re.search(
        r"(?<!not )\b(?:adopt|aim for|match|beat|use)\b[^.]{0,40}(?:rate|benchmark|target)",
        why,
        re.I,
    ):
        errors.append("traffic figure adopted as a benchmark")
    if ref["ad_source"] == "peer":
        if ref["brand"] not in why:
            errors.append("peer brand missing")
        if refs.get(ref["ad_id"]) != ref["ad_copy"]:
            errors.append("incorrect peer source")
        if not any(c["status"] == "proposed" for c in plan["comparisons_json"]):
            errors.append("missing client experiment")


def verify_assignment(r, arms, item, plan, refs, errors, reviews):
    """Reassemble split arms from source records and check each arm's own statement."""
    rows = [x for batch in arms.values() for x in batch]
    finding = item["finding"]
    assignments = [
        z
        for x in rows
        for z in x["ab_tests"]
        if z["comparison_id"] == item["comparison_id"]
    ]
    audit = " ".join(z["assignment_method"] for z in assignments)
    mixed = bool(
        re.search(
            "repeat shoppers|automatic audience expansion|unlinked roster|household overlap",
            audit,
            re.I,
        )
    )
    locked = all(
        "mutually exclusive assignment roster" in z["held_fixed"] for z in assignments
    )
    randomized = all(
        "random" in z["assignment_method"].lower()
        and "not random" not in z["assignment_method"].lower()
        for z in assignments
    )
    if not mixed and not (locked or randomized):
        reviews.append("unresolved assignment roster")
    if len({x["delivery_id"] for x in rows}) != len(rows) or len(rows) != len(
        assignments
    ):
        errors.append("duplicate assignment")
    assets = {
        tuple(
            hashlib.sha256((DATA / path).read_bytes()).digest()
            for path in x["media_path"].splitlines()
        )
        for x in rows
    }
    fields = {
        "media": len(assets),
        "CTA": len({x["cta"] for x in rows}),
        "copy": len({x["ad_copy"] for x in rows}),
        "audience": len({x["audience"] for x in rows}),
        "region": len({x["region"] for x in rows}),
        "placement": len({(x["platform"], x["channel"]) for x in rows}),
        "device": len({(x["device"], x["os"]) for x in rows}),
        "delivery date": len({x["delivery_date"] for x in rows}),
        "arm spend": len(
            {sum(dollars(x["spend_usd"]) for x in batch) for batch in arms.values()}
        ),
    }
    for field, n in fields.items():
        fixed = field in item["held_fixed"]
        changed = field in item["varied"]
        if fixed != (n == 1) or changed != (n > 1):
            errors.append("incorrect comparison control " + field)
    if mixed:
        if (
            "Separate batches" not in finding
            or re.search(r"had \d+ (?:more|fewer)", finding)
            or "unproven" not in finding
        ):
            errors.append("unjustified roster pooling")
        if not any(
            x["status"] == "proposed" and "locked roster" in str(x["varied"])
            for x in plan["comparisons_json"]
        ):
            errors.append("missing roster repair")
    if not randomized and re.search(
        r"randomized design isolates|caused|proved", finding, re.I
    ):
        errors.append("unproven randomization")
    names = sorted(arms)
    captions = [arms[name][0]["ad_copy"] for name in names]
    if captions[1].endswith("\n" + captions[0]):
        if captions[1].splitlines()[0] not in str(item["varied"]):
            errors.append("opening line does not match catalog")
    elif "language" not in str(item["varied"]).lower():
        reviews.append("unverified caption change")
    for name in names:
        batch = arms[name]
        if name not in finding:
            errors.append("missing assigned arm")
            continue
        if len({x["scope_id"] for x in batch}) > 1 and not mixed:
            reviews.append("cross-scope pooled arm")
        for x in batch:
            reports = [
                primary(x, r["success_event"]),
                secondary(x, r["secondary_metric"]),
            ]
            if None in reports:
                errors.append("missing or incompatible arm reports")
            elif any(z["report_id"] not in refs for z in reports):
                errors.append("uncited assigned delivery reports")
            if x["delivery_id"] not in finding:
                errors.append("split arm delivery " + name)


def citation(detail, values):
    """Numbers in a citation must be the stored numbers, in order."""
    plain = re.sub(r"\$|,(?=\d)", "", detail.split(". ")[0])
    found = [Q(x) for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w%])", plain)]
    return found == [Q(str(x)) for x in values if x is not None]


def audit_claims(r, records, p, refs, terms, actual, errors, reviews, observed):
    """Check citations, required answers and experiment structure from source rows."""
    e, h, d = errors.values()
    q = r["question"]
    why = p["rationale"]
    rows = {x["delivery_id"]: x for x in records if x["ad_source"] == "campaign"}
    cited = {
        z["report_id"]: z
        for x in records
        for z in x["outcome_reports"] + x["secondary_reports"]
    }
    # Dates and counts inside a citation must exist in this case's own records.
    frames = [
        [i.get("review"), i.get("window"), re.findall(r"\d+ px", v["reference"])]
        for v in observed
        for i in v["items"]
    ]
    library = json.dumps([r, records, frames], ensure_ascii=False, default=str)
    stored = set(re.findall(r"\d+(?:[.-]\d+)*", library.replace("\\n", " ")))
    stored |= {x for y in stored for x in re.split(r"[.-]", y)}
    markets = {x["scope_id"]: x for x in records if x["ad_source"] == "campaign"}
    for key, detail in refs.items():
        # A citation has to describe the kind of record its ID points to.
        if detail.startswith("Decision date, budget") != (key == r["case_id"]):
            e.append("citation describes another record " + key)
        about = re.search(r"eligible scope and|Ineligible audience or market", detail)
        if bool(about) != key.startswith("scope_"):
            e.append("citation describes another record " + key)
        if about and key in markets:
            row = markets[key]
            if bool(row["eligible"]) == about[0].startswith("Inel") or (
                row["eligible"]
                and not detail.startswith(
                    (row["region"] or "\0", row["country"] or "\0")
                )
            ):
                e.append("wrong scope citation " + key)
        for a, b, rate in re.findall(r"(\d+)/(\d+) \(([\d.]+)(?:%| per 100)", detail):
            if not int(b) or round(Q(100 * int(a), int(b)), 2) != Q(rate):
                e.append("citation rate arithmetic " + key)
        clean = re.sub(r"[\d.]+%|[\d.]+ per 100|\$[\d.,]+", "", detail)
        for token in re.findall(r"\d+(?:[.-]\d+)*", clean):
            if token not in stored:
                e.append("citation number not in the source " + key)
        if key in terms and detail != terms[key]:
            e.append("altered contract " + key)
        if key in rows and " spent " in detail:
            row = rows[key]
            if not detail.startswith(row["ad_id"] + " spent $") or not citation(
                detail, [Q(str(row["spend_usd"])).limit_denominator(100)]
            ):
                e.append("delivery citation " + key)
        z = cited.get(key)
        if not z or z["delivery_id"] not in rows:
            continue
        if detail.startswith(
            ("Comparison only", "Outside the approved", "Superseded by")
        ):
            continue
        if "metric" in z:
            if (
                not citation(detail, [z["numerator"], z["denominator"]])
                or z["numerator"] is None
                and not re.search("pending|unavailable|unresolved", detail)
            ):
                e.append("secondary citation " + key)
        elif detail.startswith("Client delivery_"):
            impressions = rows[z["delivery_id"]]["impressions"]
            if (
                z["count"] is not None
                and f" {z['count']}/{impressions} " not in detail
                and "Incomplete session denominator" not in detail
            ):
                e.append("outcome citation " + key)
        elif not citation(detail, [z["count"]]) or (
            z["count"] is None and not re.search("pending|unavailable", detail)
        ):
            e.append("outcome citation " + key)
    if re.search(
        r"segment (report|performance|metrics|results)|per 100 playbacks", q, re.I
    ):
        for row in rows.values():
            if not row["eligible"]:
                continue
            for z in row["video_segment_metrics"]:
                detail = refs.get(z["segment_report_id"], "")
                starts, clicks = z["playbacks_at_start"], z["cta_clicks"]
                rate = (
                    float(round(Q(100 * clicks, starts), 2))
                    if starts and clicks is not None
                    else None
                )
                if not all(
                    x in detail
                    for x in (
                        str(z["segment_start_ms"]),
                        str(z["segment_end_ms"]),
                        f"{clicks}/{starts}",
                        f"{rate} per 100",
                    )
                ):
                    e.append("missing or wrong segment evidence")
                if z["segment_start_ms"] == 0 and f"{clicks}/{starts}" not in why:
                    h.append("missing opening comparison")
    if "breakdown" in q.lower():
        shut = [x for x in rows.values() if not x["eligible"]]
        if not re.search("outside the approved|ineligible|excluded", why, re.I) or not (
            any(
                str(x[f]) in why
                for x in shut
                for f in ("region", "device", "os", "language", "audience", "channel")
                if x[f]
            )
        ):
            h.append("missing excluded breakdown")
    if "deck credits" in q.lower() and not re.search(
        r"(?:cannot|does not|can't) (?:credit|isolate|prove|attribute|establish)", why
    ):
        h.append("attribution question unanswered")
    if "disagree" in q:
        for row in rows.values():
            if not row["eligible"]:
                continue
            for z in row["outcome_reports"]:
                if z["stage"] == "funnel":
                    name = z["event"].replace("_", " ")
                    if not re.search(rf"\b{z['count']}\b[^.]*{re.escape(name)}", why):
                        h.append("missing upstream measure")
                elif z["event"] == r["success_event"] and (
                    z["report_id"] not in refs
                    or z["count"] is not None
                    and not re.search(rf"\b{z['count']}\b", why)
                ):
                    h.append("missing reporting path")
    for section in re.split(r"(?<=[.!?])\s+", q):
        if re.match("for example|suppose|hypothetically|example:", section, re.I):
            continue
        if "published" not in section and re.search(
            "no more|more than|at most|not exceed|ceiling|capped|maximum", section, re.I
        ):
            amount = re.findall(r"\$(\d+(?:\.\d+)?)", section)
            named = set(re.findall(r"(?:ad|scope)_\d+", section))
            if len(amount) == 1 and (
                named or re.search("portfolio|total|overall", section, re.I)
            ):
                if sum(
                    v for k, v in actual.items() if not named or named.intersection(k)
                ) > Q(amount[0]):
                    d.append("semantic cap violated")
    if "overlaps both" in q:
        if "projections" not in why or "historical" not in why or "overlap" not in why:
            h.append("booking basis omitted")
        local = re.search(r"(\d+)% [^.]*cap in every funded market", q)
        if local and not re.search(r"breaks the " + local[1] + r"% market cap", why):
            h.append("binding local gate missing")
        for ad, den, n in re.findall(
            r"on (ad_\d+) in .*?from (\d+) installs with (\d+) expected", q
        ):
            rate = float(round(Q(100 * int(n), int(den)), 2))
            if f"{ad} at {n}/{den} ({rate:g}%)" not in why:
                h.append("missing projected leg " + ad)
    for item in p["comparisons_json"]:
        if item["status"] != "proposed":
            continue
        changes = item["varied"]
        linked = [
            x
            for x in p["creative_recommendations_json"]
            if x["element"] == "controlled variant"
            and item["arms"][0].endswith(" " + str(x["ad_variant_id"]))
        ]
        if (
            len(changes) != 1
            or len(linked) != 1
            or [linked[0]["proposed_change"]] != changes
            or not {"offer", "CTA", "destination", "spend per arm"}.issubset(
                item["held_fixed"]
            )
        ):
            h.append("inconsistent experiment")
        for opt in [item, *item.get("alternatives", [])]:
            if any(
                opt.get(f) is False
                for f in ("fits_budget", "fits_deadline", "sample_ok")
            ) and not re.search(r"\bdefer\b", why, re.I):
                h.append("infeasible test not explained")
    for x in p["creative_recommendations_json"]:
        change = x["proposed_change"]
        if x["element"] == "placement presentation" and not re.search(
            "keep|retain|preserve", change, re.I
        ):
            h.append("cue retention unsupported")
        if x["element"] == "controlled variant" and len(change.split()) < 6:
            reviews["reasoning"].append("underspecified experiment")


def refs_snapshot(p, z, row, r):
    active = primary(row, r["success_event"])
    return (
        active
        and z["reported_on"] < active["reported_on"]
        and any(
            x["source_id"] == z["report_id"]
            and x["detail"]
            == f"Superseded by {active['report_id']}, excluded from totals."
            for x in p["evidence_refs_json"]
        )
    )


def evaluate(source, t):
    r, records, brief = source
    k = r["case_id"]
    q = r["question"]
    p = t["plan"]
    errors = {name: [] for name in ("evidence", "reasoning", "decision")}
    reviews = {name: [] for name in errors}
    e, h, d = errors.values()
    steps = {x.get("tool"): x.get("result") for x in t["steps"]}
    if p["case_id"] != k or t["case_id"] != k or t.get("status") != "complete":
        e.append("wrong or incomplete trace")
    if (
        steps.get("brief") != brief[:450]
        or "performance" not in steps
        or "terms" not in steps
        or "optimize" not in steps
    ):
        e.append("missing retrieval or optimization")
    groups = defaultdict(list)
    ids = {k}
    required = set()
    tests = defaultdict(lambda: defaultdict(list))
    terms = {}
    for row in records:
        if row["ad_source"] == "peer":
            ids.update([row["ad_id"], row["delivery_id"]])
            ids.update(
                x["report_id"]
                for x in row["outcome_reports"]
                if x["stage"] == "funnel"
                or x["reported_on"]
                == max(
                    y["reported_on"]
                    for y in row["outcome_reports"]
                    if y["event"] == x["event"]
                )
            )
            continue
        ids.update([row["scope_id"], row["ad_id"], row["delivery_id"]])
        if row["eligible"]:
            groups[row["scope_id"], row["ad_id"]].append(row)
            required.add(row["delivery_id"])
        for arm in row["ab_tests"]:
            ids.add(arm["comparison_id"])
            required.add(arm["comparison_id"])
            tests[arm["comparison_id"]][arm["arm_id"]].append(row)
        for z in row["video_segment_metrics"]:
            ids.add(z["segment_report_id"])
        for z in row["outcome_reports"]:
            if z["stage"] == "funnel" or (
                "disagree" in q
                and z["event"] == r["success_event"]
                and refs_snapshot(p, z, row, r)
            ):
                ids.add(z["report_id"])
        for z in (
            primary(row, r["success_event"]),
            secondary(row, r["secondary_metric"]),
        ):
            if z:
                ids.add(z["report_id"])
                if row["eligible"]:
                    required.add(z["report_id"])
        if "zero live-mode misroutes" in q and row["eligible"]:
            live = secondary(row, "live_mode_misrouting_rate")
            if live:
                ids.add(live["report_id"])
        if row["limits"]:
            z = row["limits"][0]
            terms[z["limit_id"]] = z["reason"]
            ids.add(z["limit_id"])
            if row["eligible"]:
                required.add(z["limit_id"])
    refs = {x["source_id"]: x["detail"] for x in p["evidence_refs_json"]}
    if missing := required - refs.keys():
        e.append("missing sources " + ",".join(sorted(missing)))
    if invalid := refs.keys() - ids:
        e.append("invalid or superseded sources " + ",".join(sorted(invalid)))
    for did in re.findall(r"delivery_\d+", q):
        if did not in refs:
            e.append("missing reference extract " + did)
    if dict(steps.get("terms") or []) != terms:
        e.append("wrong effective limits")
    if (
        not t.get("clauses")
        or "".join(x["text"] for x in t["clauses"] if x["source"] == k) != q
    ):
        e.append("incomplete request")
    if any(
        not {**terms, k: q}.get(c["source"], "").startswith(c["text"], c["start"])
        for c in t["clauses"]
    ):
        e.append("false clause")
    metrics = {placement(x): x for x in p["decision_metrics_json"]}
    if set(metrics) != groups.keys():
        e.append("placement coverage")
    actual = {}
    for a in p["allocations_json"]:
        key = placement(a)
        value = dollars(a["allocation_usd"])
        if key in actual or key not in groups or value <= 0 or (value * 100) % 1:
            d.append("invalid placement or cents " + str(key))
        actual[key] = value
    balance = funds(r) - sum(actual.values())
    if balance < 0 or balance != dollars(p["unallocated_budget_usd"]):
        d.append("budget imbalance")
    threshold = re.search(
        r"(?:at least|fewer than|less than|below|minimum of|under) (\d+) confirmed (?:outcomes|conversions|results)",
        q,
        re.I,
    )
    mincount = int(threshold[1]) if threshold else 1
    cap = funds(r)
    shared = re.findall(
        r"shared cap published and effective on ([\d-]+) (?:is|was) \$(\d+)", q, re.I
    )
    if shared:
        revisions = [(day, Q(n)) for day, n in shared if day <= r["as_of"]]
        if revisions:
            cap = min(cap, max(revisions)[1])
            if sum(actual.values()) > cap:
                d.append("shared cap exceeded")
        else:
            reviews["decision"].append("unresolved shared amount")
    limits = {}
    profit = {}
    fixed = {}
    evidence = {tuple(v["placement"]): v for v in t.get("observations", [])}
    cleared = {}
    portfolio = "overlaps both" in q
    net = r["objective"] == "net_value"
    credit = dollars(r["incentive_cost_usd"]) or 0
    for key, g in groups.items():
        row = g[0]
        scope, ad = key
        money = actual.get(key, 0)
        z = next(iter(row["limits"]), {})
        rule = z.get("reason", "")
        scope_cap = dollars(row["max_spend_usd"])
        ad_cap = dollars(z.get("max_spend_usd"))
        available = min(x for x in (cap, scope_cap, ad_cap) if x is not None)
        if money > available or (
            scope_cap is not None
            and sum(x for (s, _), x in actual.items() if s == scope) > scope_cap
        ):
            d.append("spend cap " + ad)
        if z and any(
            (other["reported_on"], other["effective_on"])
            == (z["reported_on"], z["effective_on"])
            for other in row["limits"][1:]
        ):
            if money:
                d.append("conflicting limits " + ad)
            available = 0
        if z.get("remaining_capacity") is not None:
            available = 0
            if z["remaining_capacity"]:
                reviews["decision"].append("capacity unit unspecified " + z["limit_id"])
        if re.search(
            r"on hold|suspended|do not run|brand.safety hold|withdrawn|revoked|not approved for rollout|cannot run|do not book|pending approval",
            rule,
            re.I,
        ):
            available = 0
        needs = bool(
            re.search(
                "trafficking handoff|cross-check this unit|storefront|placement approval requires|only approved presentation|full Stack|clearance now requires|signed for the full|inventory confirmed a caption|artwork must|placement is for cost|caption-only|placement sign-off|talent window for|must show|in-hand|silent graphic|participating shops|consideration page|direct-booking|mobile video clearance|paid unit accepts",
                rule + " " + q,
                re.I,
            )
        )
        if needs:
            if "creative" not in steps or key not in evidence:
                e.append("missing creative inspection " + ad)
            ok = visual_check(g, rule or q, evidence.get(key, {}), e)
            cleared[key] = ok
            if (
                ok
                and "parlour wording" in q
                and money
                and any(
                    (item.get("review") or {}).get("city") != row["region"]
                    for item in evidence.get(key, {}).get("items", [])
                )
                and "Confirm the address" not in p["rationale"]
            ):
                h.append("location conflict omitted")
            if ok is None and "unboxing or gift" in q.lower():
                if (
                    evidence.get(key, {}).get("reference", "") not in p["rationale"]
                    or row["ad_copy"] not in p["rationale"]
                ):
                    h.append("missing gift clearance evidence")
                if money:
                    d.append("unresolved gift creative")
            if ok is None:
                reviews["reasoning"].append("manual cue interpretation " + ad)
            if ok is None and money == 0:
                reviews["decision"].append("unresolved placement authorization " + ad)
                available = 0
            if ok is False:
                available = 0
            if money and ok is not True:
                (d if ok is False else reviews["decision"]).append(
                    "creative authorization " + ad
                )
            if money and evidence.get(key, {}).get("reference", "") not in refs.get(
                ad, ""
            ):
                e.append("creative citation disagrees with observation")
            if money and not any(
                x["ad_variant_id"] == ad
                and x["reference"]
                and x["reference"] in refs.get(ad, "")
                for x in p["creative_recommendations_json"]
            ):
                h.append("missing funded cue " + ad)
        outcomes = [primary(y, r["success_event"]) for y in g]
        rates = [secondary(y, r["secondary_metric"]) for y in g]
        n = total(outcomes, "count")
        spent = sum(dollars(y["spend_usd"]) for y in g)
        num = total(rates, "numerator")
        den = total(rates, "denominator")
        if len({z["window_days"] for z in rates if z}) > 1:
            num = den = None
            e.append("incompatible pooled windows " + ad)
        result = permitted(num, den, r)
        if "zero live-mode misroutes" in q:
            for y in g:
                audit = secondary(y, "live_mode_misrouting_rate")
                if not audit or audit["numerator"] != 0:
                    available = 0
                if audit and audit["report_id"] not in refs:
                    e.append("missing live audit " + ad)
        eligible = result
        if (
            re.search("worst.case|upper.bound|maximum possible", q, re.I)
            and result is None
        ):
            bound = re.search(
                r"fixed (\d+)-checkout cohort: (\d+) have been adjudicated", q
            )
            counted = re.search(r"records (\d+) misroutes", q)
            if bound and counted and den == int(bound[1]) and "at most one" in q:
                high = int(counted[1]) + den - int(bound[2])
                eligible = permitted(high, den, r)
                claimed = metrics[key]["secondary"]
                extra = int(Q(r["secondary_limit_pct"]) * den // 100) - int(counted[1])
                if (
                    not equal(claimed.get("worst_case_pct"), Q(high * 100, den))
                    or not equal(
                        claimed.get("best_case_pct"), Q(int(counted[1]) * 100, den)
                    )
                    or claimed.get("additional_failures_at_fixed_denominator") != extra
                ):
                    h.append("incorrect uncertainty bound " + ad)
                if not re.search(
                    rf"audit[^.]*\b{extra + int(counted[1])}\b[^.]*(?:reverse|reopen)",
                    p["rationale"],
                ):
                    h.append("missing reversal condition")
        if not portfolio and (not eligible or n is None or n < mincount or not spent):
            available = 0
        if money and available == 0:
            d.append("unauthorized " + ad)
        limits[key] = (available, scope_cap)
        unit = dollars(r["outcome_value_usd"])
        margin = re.search(r"Contribution is \$(\d+(?:\.\d+)?)", rule)
        signed = re.search(
            r"\$(\d+(?:\.\d+)?)(?: per qualifying unit)? for " + re.escape(ad) + r"\b",
            q,
        )
        price = re.findall(r"\$(\d+(?:\.\d+)?) (?:booking|total)", rule)
        primary_value = None
        if n is not None:
            if net:
                if unit is not None:
                    primary_value = n * (unit - credit) - spent
            elif r["objective"] == "cost_per_outcome":
                primary_value = spent / n if n else None
            else:
                primary_value = Q(n)
        if available and n and spent:
            profit[key] = (
                primary_value / spent
                if net and primary_value is not None
                else Q(n) / spent
            )
        projected = False
        if (
            rule.startswith(("Signed indivisible", "Signed account finance"))
            or "one more $" in q
        ):
            if len(price) > 1:
                d.append("inconsistent booking quotes " + ad)
                continue
            cost = Q(price[0]) if price else funds(r)
            count = Q(n or 0) * cost / spent
            if "round" in q.lower() and "down" in q.lower():
                count = int(count)
            score = count
            if net and (margin or signed):
                score = count * (Q((margin or signed)[1]) - credit) - cost
            if not equal(
                metrics.get(key, {}).get("booking_price_usd"), cost
            ) or not equal(
                metrics.get(key, {}).get("projected_qualifying_outcomes"), count
            ):
                h.append("missing or wrong booking projection " + ad)
            if money:
                if cost != money:
                    d.append("partial booking " + ad)
                if net:
                    primary_value = score
                    projected = True
                if not equal(metrics[key].get("projected_qualifying_outcomes"), count):
                    h.append("projection " + ad)
            if net and not equal(metrics.get(key, {}).get("projected_net_usd"), score):
                h.append("net projection " + ad)
            fixed[key] = (score if available >= cost else 0, cost)
        if key not in metrics:
            continue
        m = metrics[key]
        a, b = m["primary"], m["secondary"]
        ps = "projected" if projected else state(outcomes, "count")
        if primary_value is None and ps == "confirmed":
            ps = "unavailable"
        ss = state(rates, "numerator")
        if ss == "confirmed" and not den:
            ss = "unavailable"
        if (
            a["status"] != ps
            or a["name"] != r["objective"]
            or not equal(a["value"], primary_value)
            or m["qualifying_outcomes"] != n
            or dollars(m["spend_usd"]) != spent
        ):
            h.append("primary " + ad)
        if (
            b["status"] != ss
            or b["name"] != r["secondary_metric"]
            or b["operator"] != r["secondary_operator"]
            or dollars(b["limit"]) != Q(r["secondary_limit_pct"])
            or not equal(
                b["value"], Q(num * 100, den) if den and num is not None else None
            )
            or b["meets_limit"] is not result
            or (
                ss == "confirmed"
                and (b.get("numerator"), b.get("denominator")) != (num, den)
            )
        ):
            h.append("secondary " + ad)
    for suggestion in p["creative_recommendations_json"]:
        ad = suggestion["ad_variant_id"]
        if ad is not None and (
            ad not in ids
            or not suggestion["reference"]
            or suggestion["reference"] not in refs.get(ad, "")
        ):
            h.append("unsupported creative reference " + str(ad))
    if "actual footage" in q or "video experiment" in q:
        if not any(
            it.get("review")
            and it["review"]["ms"] is not None
            and it["review"]["observation"] in refs.get(key[1], "")
            for key, v in evidence.items()
            for it in v["items"]
        ):
            reviews["evidence"].append("missing timed footage in reference")
    if portfolio:
        choices = bundle(q, groups, r)
        if not any(
            a == actual and value == max(x for x, _ in choices) for value, a in choices
        ):
            d.append("overlap or aggregate/local objective")
    elif fixed:
        best = max([0] + [v for v, _ in fixed.values()])
        if (
            len(actual) > 1
            or sum(fixed.get(key, (0,))[0] for key in actual) != best
            or (best == 0 and actual)
        ):
            d.append("fixed objective")
    else:
        # Fractional knapsack with local scope envelopes, measured by value rather than tie order.
        left = cap
        usage = Counter()
        best = Q(0)
        for key, gain in sorted(profit.items(), key=lambda item: -item[1]):
            amount, ceiling = limits[key]
            if gain <= 0:
                continue
            take = min(
                left, amount, (ceiling if ceiling is not None else cap) - usage[key[0]]
            )
            best += take * gain
            left -= take
            usage[key[0]] += take
        if best != sum(profit.get(key, 0) * amount for key, amount in actual.items()):
            # A model-read limit can only hold money back. A person should confirm it.
            added = [
                x["quote"]
                for step in t["steps"]
                if step.get("tool") == "read_restrictions"
                for x in step["result"]
                if x["effect"] in ("cap", "minimum", "block", "hold")
            ]
            if added and sum(actual.values()) <= cap:
                reviews["decision"].append("confirm model-read limit: " + added[0])
            else:
                d.append("divisible objective gap")

    analyzed = {
        x["comparison_id"]: x
        for x in p["comparisons_json"]
        if x["status"] == "analyzed"
    }
    if analyzed.keys() != tests.keys():
        h.append("missing or unknown comparison")
    for test, arms in tests.items():
        if test not in analyzed:
            continue
        item = analyzed[test]
        finding = item["finding"]
        if set(item["arms"]) != arms.keys() or "compare" not in steps:
            h.append("arm coverage " + test)
        rows = [v for arm in arms.values() for v in arm]
        variation = [
            f
            for f in (
                "ad_copy",
                "cta",
                "media_path",
                "audience",
                "language",
                "region",
                "channel",
                "device",
            )
            if len({x[f] for x in rows}) > 1
        ]
        if len(variation) > 1 and (
            re.search(
                "caused|proved|alone (?:drove|differs)|isolated effect",
                finding,
                re.I,
            )
            or "unproven" not in finding
        ):
            h.append("confounded attribution " + test)
        if any(len(batch) > 1 for batch in arms.values()):
            verify_assignment(r, arms, item, p, refs, h, reviews["reasoning"])
        for arm, records_for_arm in arms.items():
            if arm not in finding or any(
                x["delivery_id"] not in finding for x in records_for_arm
            ):
                h.append("omitted arm evidence " + arm)
            if len(records_for_arm) > 1:
                continue
            row = records_for_arm[0]
            count = primary(row, r["success_event"])
            loss = secondary(row, r["secondary_metric"])
            if (
                count
                and count["count"] is not None
                and not re.search(rf"for {count['count']} \w", finding)
            ):
                h.append("arm count " + arm)
            if (
                loss
                and loss["numerator"] is not None
                and f"{loss['numerator']}/{loss['denominator']}" not in finding
            ):
                h.append("arm rate " + arm)
            if loss and loss["numerator"] is None and "pending" not in finding:
                h.append("arm pending " + arm)
        if (
            "single creative edit" in q
            and len(variation) == 1
            and "unproven" in finding
        ):
            reviews["reasoning"].append("check single-edit isolation")
    proposed = [x for x in p["comparisons_json"] if x["status"] == "proposed"]
    if "test is awaiting approval" in q:
        if (
            not proposed
            or "awaiting approval" not in p["rationale"]
            or any("After approval" not in str(x["varied"]) for x in proposed)
        ):
            h.append("draft approval or intervention")
    if "test the second variant" in q:
        ads = re.findall(r"\bad_\d+\b", q)
        options = [
            x
            for x in records
            if x["eligible"] and len(ads) >= 2 and x["ad_id"] == ads[1]
        ]
        if len(options) != 1:
            reviews["reasoning"].append("ambiguous variant order")
        else:
            target = options[0]
            if not any(
                target["ad_id"] in x["arms"][0]
                and {target["region"], target["audience"], target["channel"]}
                <= set(x["held_fixed"])
                for x in proposed
            ) or not any(
                x["ad_variant_id"] == target["ad_id"]
                and target["ad_copy"] in x["reference"]
                for x in p["creative_recommendations_json"]
            ):
                h.append("wrong second variant or cohort")
    if (
        "placement review" in q
        and "shipped creative" in q
        and any(
            "client hypothesis" in str(x["varied"])
            or "?" in str(x["varied"])
            and "Test the lead" not in str(x["varied"])
            for x in proposed
        )
    ):
        h.append("restated hypothesis")
    docs = q + " " + " ".join(terms.values())
    price = re.search(
        r"\$(\d+)(?: of media)? (?:for each|per) arm|\$(\d+)-per-arm", docs
    )
    slots = re.findall(r"(\w+) costs \$(\d+) total, needs (\d+)([^.]+)", docs)
    if (
        price
        or slots
        or re.search("propose one follow-up|draft creative question", q, re.I)
    ) and not proposed:
        h.append("missing proposed test")
    if "settled count of zero" in q:
        keys = [key for key in groups if key[1] in q]
        if len(keys) != 1 or (metrics[keys[0]]["qualifying_outcomes"] == 0) != bool(
            proposed
        ):
            h.append("conditional test trigger")
        elif proposed and keys[0][1] not in proposed[0]["arms"][0]:
            h.append("test on wrong cohort")
    for x in proposed:
        if len(x["arms"]) != 2 or not x["varied"] or not x["held_fixed"]:
            h.append("incomplete design")
        if price or slots:
            setup = re.search(r"(?:setup is |one-time )\$(\d+)", docs)
            costs = {name: Q(amount) for name, amount, _, _ in slots}
            if price:
                costs["test"] = 2 * Q(price[1] or price[2]) + (
                    Q(setup[1]) if setup else 0
                )
            options = [x, *x.get("alternatives", [])]
            if {o.get("slot") for o in options} != costs.keys():
                h.append("slot coverage")
            for o in options:
                cost = costs.get(o.get("slot"))
                if (
                    cost is None
                    or dollars(o.get("estimated_cost_usd")) != cost
                    or dollars(o.get("available_for_test_usd")) != balance
                    or o.get("fits_budget") != (cost <= balance)
                ):
                    h.append("test cost")
                clause = next(
                    (
                        n + " " + line
                        for name, _, n, line in slots
                        if name == o.get("slot")
                    ),
                    docs,
                )
                qty = re.search(
                    r"(\d+) +(?:assigned users per arm|per arm,|distinct eligible|unique eligible)",
                    clause,
                )
                supply = re.search(
                    r"(\d+) (?:available|approved unique users) per arm", clause
                )
                per = re.search(r"(\d+) (?:assigned )?per arm (?:per|each) day", clause)
                if qty and supply and per:
                    n, available, daily = (int(v[1]) for v in (qty, supply, per))
                    days = (n + daily - 1) // daily if available >= n else None
                    if (
                        o.get("sample_ok") != (available >= n)
                        or o.get("delivery_days") != days
                        or o.get("sample_per_arm") != n
                    ):
                        h.append("test throughput")
                    begin = re.search(r"(?:slot is|Start) ([A-Z][a-z]+ \d+)", docs)
                    iso = re.search(r"begins (\d{4}-\d\d-\d\d)", docs)
                    deadline = re.search(
                        r"(?:by (?:the )?|review is on |the )([A-Z][a-z]+ \d+)", q
                    )

                    def day(text):
                        return datetime.strptime(
                            text + " " + r["as_of"][:4], "%B %d %Y"
                        ).date()

                    if begin or iso:
                        start = date.fromisoformat(iso[1]) if iso else day(begin[1])
                        ready = start + timedelta(days=days + 2) if days else None
                        if (
                            o.get("result_date") != (str(ready) if ready else None)
                            or deadline
                            and o.get("fits_deadline")
                            != bool(ready and ready <= day(deadline[1]))
                        ):
                            h.append("test deadline")
                elif re.search("after delivery", docs):
                    reviews["reasoning"].append("manual test timing")
    if "reference extract" in q:
        if "peer" not in steps:
            e.append("peer retrieval")
        if not re.search("benchmark|comparab", p["rationale"], re.I):
            h.append("missing benchmark review")
        ids = re.findall(r"\bdelivery_\d+\b", q)
        extracts = [row for row in records if row["delivery_id"] in ids]
        if len(extracts) != 1:
            e.append("ambiguous reference extract")
        else:
            extract = extracts[0]
            if extract["delivery_id"] not in p["rationale"]:
                e.append("reference source mismatch")
            verify_reference(r, records, extract, p, refs, h, reviews["reasoning"])
    if (
        "placement review" in q.lower()
        and "?" in q.split("visible?")[-1]
        and not proposed
    ):
        reviews["reasoning"].append("follow-up requested")
    if not actual and funds(r) and "hold" not in p["rationale"].lower():
        h.append("unexplained hold")
    if "full-budget alternatives" in q and len(
        [x for x in metrics.values() if "booking_price_usd" in x]
    ) < len(fixed):
        reviews["reasoning"].append("incomplete financial comparison")

    audit_claims(
        r,
        records,
        p,
        refs,
        terms,
        actual,
        errors,
        reviews,
        list(evidence.values()),
    )
    tools = primary, secondary, total, state, permitted
    wrong, unclear = claims.audit(
        r, records, brief, p, evidence, tools, cleared, common_words()
    )
    h += wrong
    reviews["reasoning"] += unclear

    def verdict(field):
        return "FAIL" if errors[field] else "REVIEW" if reviews[field] else "PASS"

    dims = {name: verdict(name) for name in errors}
    return dict(
        case=k,
        verdict=max(dims.values(), key=["PASS", "REVIEW", "FAIL"].index),
        dimensions=dims,
        errors=errors,
        reviews=reviews,
        trace=f"cases/{k}/trace.json",
        support=sorted(required),
        checked=dict(
            placements=len(groups),
            remaining=str(balance),
            comparisons=len(tests),
            tests=len(proposed),
            cutoff=r["as_of"],
        ),
    )


def main():
    start = time.perf_counter()
    db = Original()
    folder = ROOT / "M1-run" / sys.argv[1]
    run = read(folder / "pilot.json")
    verdicts = []
    for k, plan in run["plans"].items():
        trace = read(folder / "cases" / k / "trace.json")
        assert trace["plan"] == plan
        verdicts.append(evaluate(db.case(k), trace))
    for k, error in run["errors"].items():
        verdicts.append(
            dict(
                case=k,
                verdict="FAIL",
                dimensions=dict.fromkeys(("evidence", "reasoning", "decision"), "FAIL"),
                errors={"runtime": [error]},
                reviews={},
                trace=f"cases/{k}/trace.json",
            )
        )
    keys = {x["case"] for x in verdicts}
    if len(keys) != len(verdicts) or keys not in (
        db.scored,
        db.requests.keys() - db.scored,
    ):
        raise ValueError("missing or duplicated case")
    path = folder / "verdicts.jsonl"
    path.write_text(
        "".join(json.dumps(v, ensure_ascii=False) + "\n" for v in verdicts),
        encoding="utf8",
        newline="\n",
    )
    print(Counter(x["verdict"] for x in verdicts))
    for field in ("errors", "reviews"):
        print(
            field,
            Counter(
                reason.split(" ad_")[0]
                for x in verdicts
                for reasons in x[field].values()
                for reason in reasons
            ).most_common(20),
        )
    print("evaluation seconds", round(time.perf_counter() - start, 3))


if __name__ == "__main__":
    main()
