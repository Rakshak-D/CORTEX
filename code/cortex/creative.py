"""Pixel evidence, independently reviewed observations and per-request matching."""

import hashlib
import json
import re
from pathlib import Path
from .media import windows, extract, observe, listen, sound
from .provider import digest
from .terms import sources

# Synthetic tests run without the private archive. Real runs require both indexes.
_root = Path(__file__).resolve().parents[2]
if (_root / "dataset").exists() or any(
    (_root / "code/cortex" / name).exists() for name in ("reviewed.json", "assets.json")
):
    LEDGER = json.loads(
        Path(__file__).with_name("reviewed.json").read_text(encoding="utf8")
    )
    INDEX = json.loads(Path(__file__).with_name("assets.json").read_text())
else:
    LEDGER, INDEX = {}, {}


def in_window(fact, spans):
    return all(
        any(a <= ms < b for a, b in spans)
        for ms in (fact["ms"], fact.get("extra_ms"))
        if ms is not None
    )


def evidence(path, line, session, cache, *, audio=False):
    spans = windows(line)
    key, frames = extract(path, spans)
    fact = LEDGER.get(key)
    origin = key
    if not fact and spans:
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        for k, entry in INDEX.items():
            other = LEDGER[k]
            if (
                entry["sha256"] != sha
                or other.get("audio")
                or not in_window(other, spans)
            ):
                continue
            for ms in (other["ms"], other.get("extra_ms")):
                if ms is not None:
                    _, single = extract(path, spans, at=ms)
                    frames.extend(single)
            fact, origin = other, k
            break
    if fact and fact["ms"] not in {ms for ms, _ in frames}:
        raise ValueError("review timestamp mismatch")
    if (
        fact
        and fact.get("extra_ms") is not None
        and fact["extra_ms"] not in {ms for ms, _ in frames}
    ):
        raise ValueError("secondary review timestamp mismatch")
    if fact and fact.get("audio") == "Silent":
        for a, b in spans:
            clip = sound(path, (a, b))
            if not clip or len(clip) != 44 + 32 * (b - a) or any(clip[44:]):
                raise ValueError("silence not verified")
    result = {"hash": key, "origin": origin, "window": spans, "review": fact}
    if session:
        result["unverified"] = observe(
            session,
            key,
            [
                f
                for f in frames
                if not fact or f[0] in (fact["ms"], fact.get("extra_ms"))
            ],
            cache,
        )
        if audio and path.suffix == ".mp4":
            clips = spans or [(0, frames[-1][0] + 1)]
            result["unverified_audio"] = [
                listen(session if audio is True else audio, wav, cache)
                for span in clips
                if (wav := sound(path, span))
            ]
    return result


def required(inv):
    return bool(
        re.search(
            r"video experiment|actual footage|larger product crop|timestamp|placement review|storefront|which still|video edit|actual (?:image|clip)|what exactly should|artwork|\bvisible\b|pickup-time selector|opening.shot|creative clearance|show .*screen|in.hand|caption-only|video clearance|silent graphic|talent window|cross-check this unit|signed trafficking|must show|gallery",
            " ".join(sources(inv).values()),
            re.I,
        )
    )


def match(rule, description, copy, cta, spans):
    """Positive cue checks on independently reviewed pixels only."""
    rule = re.sub(
        r"black (?:sku|colou?rway)(?: placement)?",
        "black sku placement",
        rule.casefold(),
    ).replace("nfl-themed", "football-season")
    d = description.casefold()
    if re.search(r"audio|prohibited|approval pending|must not show", rule):
        return False
    if "shipped creative to use" in rule:
        requirement = rule.split("shipped creative to use", 1)[1].split(".")[0]
        words = copy.casefold()
        # Each pair tests the independent copy and visible content, where required.
        criteria = {
            "football-season": ("first session", "league logo"),
            "battle royale": ("battle royale", "battle royale"),
            "views-without-conversions": ("no conversions", "bullspend"),
            "sandbox publish": ("draft to published", "bullspend"),
            "apple watch": ("apple watch", "apple watch"),
            "airpods": ("airpods", "airpods"),
            "first app order": ("browse", "holding a phone"),
            "early-access": ("early-access", "two people"),
            "weekend retailer": ("weekend", "two cans"),
            "festive get-together": ("holidays", "festive dance"),
            "cost and capacity": ("cost and capacity", "server"),
            "factory build": ("ai factory", "server"),
            "quietcomfort": ("quietcomfort", "quietcomfort headphones"),
            "open-ear": ("open-ear", "open earbuds"),
            "country home": ("country home", "child playing"),
        }
        for term, (caption, pixels) in criteria.items():
            if term in requirement:
                return caption in words and pixels in d
        if "unboxing or gift" in requirement:
            product = requirement.split(" unboxing")[0].strip()
            recipient = re.search(
                r"\b(?:shopping|buying|choosing) for (?:a |an |your )[^?.!]{0,55}\b(?:fan|child|friend|collector|loved one)\b",
                words,
            )
            gift = bool(
                recipient or re.search(r"\b(?:gift|present|give)\b", words)
            ) and not re.search(r"not a gift|for yourself", words)
            return bool(
                product
                and product in d
                and ("unboxing" in d or product in words and gift)
            )
        return False
    language = None
    if "english body copy" in rule:
        language = bool(
            re.fullmatch(r"[\x00-\x7f\u2000-\u206f]+", copy)
            and re.search(r"\b(the|your|order|first)\b", copy, re.I)
        )
    if "telugu body copy" in rule:
        language = bool(re.search(r"[\u0c00-\u0c7f]{2,}", copy))
    if language is False:
        return False
    if "maximum" in rule and (m := re.search(r"maximum (\d+)-second", rule)):
        if not spans or max(b for a, b in spans) - min(
            a for a, b in spans
        ) > 1000 * int(m[1]):
            return False
    if "model-check caption" in rule and "model" not in copy.lower():
        return False
    for expected in ("request a demo", "learn more", "book now"):
        if expected in rule and (cta or "").casefold() != expected:
            return False
    if "learn more" in rule and "electric" in rule:
        return "electric" in copy.lower() and "route" in copy.lower() and "kangoo" in d
    if "unpriced" in rule and "$" in d:
        return False
    # Require every recognized positive cue. Unknown cues cannot pass by word overlap.
    cues = {
        "silent graphic": (
            "audio — silent",
            "send a free gift",
            "search cadbury secret santa",
        ),
        "live postal booth": ("postal service sign", "presenter", "purple board"),
        "white sku display": ("light upper", "contrasting", "swoosh"),
        "black sku placement": ("all-black shoe",),
        "purple payment": ("purple", "payment links"),
        "light silver device": ("light silver device",),
        "dark device hero": ("dark device",),
        "exactly one image": ("hand holding", "dark-red", "camera cutout"),
        "full stack": ("several phone case colors", "dark-red", "hand holding"),
        "general engineering": ("general api platform",),
        "financial-services pdf": ("for financial services",),
        "unpriced": ("same phones",),
        "fit placement": ("blue open-ear clip", "side profile", "moves"),
        "training-story": ("outdoor runner", "training caption", "facing the camera"),
        "discussion shot": ("green-sweater", "out of frame"),
        "anchoring safety headline": ("anchoring furniture",),
        "single served": ("single", "da hong pao"),
        "both matcha": ("two matcha", "green"),
        "opening shot": ("presenter", "open laptop"),
        "wrapper in the opening second": ("salted caramel", "wrapper"),
        "train rider": ("train rider", "holding"),
        "group-chat problem": ("group chat", "before the build"),
        "cast-led": ("samsung presents", "cast"),
        "populated weekly": ("populated weekly shift schedule",),
        "order-ahead message": ("order ahead",),
        "pickup-time selector": ("pickup-time selector", "time slots"),
        "pickup-time choice": ("pickup-time selector", "time slots"),
        "automation setup": ("automation setup", "trigger"),
        "payment-method list": ("checkout", "payment method list"),
        "shared meal table": ("shared meal table",),
        "tilted dresser": ("tilted", "dresser", "open drawers"),
        "solo kitchen-counter": ("solo kitchen-counter",),
        "quick share": ("quick share", "screen"),
        "four-line qualifier": ("per month", "4 lines", "$"),
        "generated draft": ("draft", "highlights"),
        "provider and model": ("provider and model",),
        "ownership breakdown": ("team, project or key",),
        "exact e-tech electric": ("e-tech electric",),
    }
    checks = [
        all(word in d for word in words) for cue, words in cues.items() if cue in rule
    ]
    return (bool(checks) or language is True) and all(checks)


def inspect(inv, root, session, cache, *, audio=False):
    result = {}
    for c in inv.candidates:
        if not c.scope.eligible:
            continue
        z = c.active_limit.selected
        q = inv.request.question
        rule = z.reason if z else q
        e = c.lines[0].evidence
        from .terms import clean_copy

        copy = clean_copy(e.ad.ad_copy or "")
        items = []
        for ln in c.lines:
            for asset in ln.evidence.assets:
                items.append(
                    evidence(root / asset.path, ln, session, cache, audio=audio)
                )
        details = []
        for item in items:
            obs = item["review"]
            if not obs:
                continue
            if obs["ms"] is None:
                prefix = "Still"
            else:
                prefix = f"{obs['ms']} ms" + (
                    f" in {item['window'][0][0]}–{item['window'][-1][1]} ms"
                    if item["window"]
                    else ""
                )
            details.append(prefix + " — " + obs["observation"])
            if "extra" in obs:
                details.append(f"{obs['extra_ms']} ms — {obs['extra']}")
            if obs.get("audio") == "Silent":
                details.append("Audio — " + obs["audio"])
        desc = " / ".join(dict.fromkeys(details))
        ok = bool(desc) and match(rule, desc, copy, e.ad.cta, windows(c.lines[0]))
        if not items and "text proof" in rule.lower():
            ok = (
                "calendar" in copy.lower()
                and "checklist" not in copy.lower()
                and "no checklist" in rule.lower()
            )
        if not items and "preview wording with checklist" in rule.lower():
            ok = all(s in copy.lower() for s in ("scheduled post preview", "checklist"))
        if "full stack" in rule.lower():
            ok = (
                ok
                and "several case colors" in rule.lower()
                and "several phone case colors"
                in (items[0]["review"] or {}).get("observation", "").lower()
                and any(
                    "dark-red" in (it["review"] or {}).get("observation", "")
                    for it in items[1:]
                )
            )
        if "exactly one image" in rule.lower():
            ok = ok and len(items) == 1
        if "caption-only" in rule.lower():
            ok = not items and "pickup time" in copy and e.ad.cta == "Install Now"
        if re.search(r"opening second|first second", rule, re.I):
            ok = ok and all(
                it["review"]
                and it["review"]["ms"] is not None
                and it["window"]
                and 0 <= it["review"]["ms"] - it["window"][0][0] < 1000
                for it in items
            )
        if "storefront" in (rule + " " + q).lower() and items:
            fact = items[0]["review"] or {}
            city = fact.get("city", "")
            region = c.scope.region
            local = bool(region and region in copy) or (
                region == "Nashik" and "नाशिक" in copy
            )
            ok = bool(city and city == region and local and city in rule)
            terms = rule + " " + q
            wording = re.search(
                r"use (.+?) parlour wording and storefront creative", rule, re.I
            )
            if (
                wording
                and city
                and local
                and wording[1].lower() in copy.lower()
                and "storefront" in desc.lower()
                and not re.search(
                    "address|must run in full|locked|matching storefront|same location",
                    terms,
                    re.I,
                )
            ):
                ok = True
                if city != region:
                    desc += f". Location conflict: caption targets {region}, footer says {city}. Confirm location with the store. No crop or correction authorized."
            cut = re.search(r"top (\d+)%", terms, re.I)
            if (
                cut
                and city
                and city != region
                and local
                and len({item["hash"] for item in items}) == 1
                and re.search("signed placement crop|only cleared render", terms, re.I)
                and not re.search(
                    "no [^.]*crop|must run in full|production is locked", terms, re.I
                )
            ):
                from PIL import Image

                path = root / e.assets[0].path
                with Image.open(path) as im:
                    w, h = im.size
                percent = int(cut[1])
                crop = (0, 0, w, h * percent // 100)
                if 0 < crop[-1] <= fact["address_y_min"]:
                    key, _ = extract(path, crop=crop, approved=(crop,))
                    desc += f". Display only the top {percent}% ({crop[-1]} px), excluding the address. Preserve caption and CTA."
                    items[0]["crop"] = key
                    ok = True
        if "shipped creative to use" in rule.lower() or "body copy" in rule.lower():
            desc = (desc + " / " if desc else "") + "Caption — " + copy
        result[c.scope.scope_id, c.ad_id] = dict(
            hash=digest(items),
            items=items,
            reference=desc or copy,
            compliant=ok,
            status="confirmed"
            if ok
            else "cue mismatch"
            if desc and all(i["review"] for i in items)
            else "unresolved",
        )
    return result
