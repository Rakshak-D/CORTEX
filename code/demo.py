"""Browse requests and run a single live campaign in a fresh local folder."""

import argparse
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import sys
import time

from cortex.agent import run
from cortex.media import extract
from cortex.provider import Failure, Local, save
from cortex.store import Archive
from evaluation.independent import Original, evaluate

ROOT = Path(__file__).resolve().parents[1]


def matches(db, query, samples=False):
    words = query.casefold().split()
    for key, r in db.requests.items():
        text = f"{key} {r.campaign_id} {r.question} {r.success_event}".casefold()
        if (not samples or key in db.samples) and all(w in text for w in words):
            yield key


def preview(db, key):
    r = db.requests[key]
    print(
        f"\n{key} | {'sample' if key in db.samples else 'scored request'} | {r.campaign_id} | as of {r.as_of}"
    )
    print(r.question)
    print(
        f"Budget USD {r.budget_cents / 100:.2f} | {r.objective} | {r.secondary_metric} {r.secondary_operator} {r.secondary_limit_pct}%"
    )


def frames(tools, trace, folder):
    """Export only original frames behind reviewed observations with matching hashes."""
    wanted = {
        (*v["placement"], i["hash"]): i["review"]["ms"]
        for v in trace["observations"]
        for i in v["items"]
        if i.get("review") and i["review"]["ms"] is not None
    }
    for d in tools.deliveries():
        if not wanted:
            break
        for asset in tools.assets(d.delivery_id):
            if Path(asset.path).suffix.lower() != ".mp4":
                continue
            spans = [
                (s.segment_start_ms, s.segment_end_ms)
                for s in tools.history(d.delivery_id).segments
            ]
            key, images = extract(ROOT / "dataset" / asset.path, spans)
            match = (d.scope_id, d.ad_id, key)
            if match in wanted:
                ms = wanted.pop(match)
                im = next((im for stamp, im in images if stamp == ms), None)
                if im is None:
                    # A reviewed instant reused in a shifted window need not be
                    # one of the regular inspection samples for this delivery.
                    _, frame = extract(ROOT / "dataset" / asset.path, spans, at=ms)
                    if frame[0][0] != ms:
                        raise ValueError("review timestamp not served")
                    im = frame[0][1]
                path = folder / f"{d.ad_id}-{d.delivery_id}-{ms}ms.png"
                im.save(path)
                print("  Frame", path.name)


def cite(plan):
    print("\nSources")
    for x in plan["evidence_refs_json"]:
        print(" ", x["source_id"], x["detail"])


def display(m):
    return (
        m["status"]
        if m["value"] is None
        else f"{m['value']} {m['unit']} ({m['status']})"
    )


def explain(t, v):
    p = t["plan"]
    print("\nTool sequence")
    for s in t["steps"]:
        if "tool" in s:
            print(f"  {s['by']:9} {s['tool']} {s.get('source', '')}")
    print(
        "  code = fixed retrieval or arithmetic. model = local model reading request text."
    )
    found = [
        x
        for s in t["steps"]
        if s.get("tool") == "read_restrictions"
        for x in s["result"]
        if x["effect"] not in ("none", "bound")
    ]
    print("\nRestrictions found by the model beyond the structured parsers")
    for x in found:
        print(f"  {x['effect']}: {x['quote']}")
    if not found:
        print("  None in this request")
    print("\nPlacement evidence")
    for m in p["decision_metrics_json"]:
        a, b = m["primary"], m["secondary"]
        n = m["qualifying_outcomes"]
        print(
            f"  {m['scope']['scope_id']} / {m['ad_variant_id']}  Historical spend USD {m['spend_usd']:.2f}, qualifying {n if n is not None else 'unknown'}"
        )
        print("   ", a["name"], display(a))
        counts = f"{b['numerator']}/{b['denominator']} =" if "numerator" in b else ""
        print(
            "   ",
            b["name"],
            counts,
            display(b),
            {True: "passes", False: "fails", None: "unresolved"}[b["meets_limit"]],
        )
    if t["observations"]:
        print("\nCreative checks from reviewed evidence")
        print("  Raw vision guesses are unverified. See observations in trace.json.")
        for ob in t["observations"]:
            print(
                " ",
                " / ".join(ob["placement"]),
                "cue matched" if ob["compliant"] else "not cleared",
                ob["reference"] or "unverified",
            )
    print("\nRecommendation")
    for a in p["allocations_json"]:
        print(
            f"  {a['scope']['scope_id']} / {a['ad_variant_id']}  USD {a['allocation_usd']:.2f}"
        )
    print(f"  Unallocated USD {p['unallocated_budget_usd']:.2f}")
    rationale = p["rationale"]
    for c in p["comparisons_json"]:
        if c.get("finding"):
            rationale = rationale.replace(c["finding"], "")
    print(rationale.strip())
    for c in p["comparisons_json"]:
        print(
            "\n"
            + (c["comparison_id"] or "Proposed test")
            + " | "
            + " vs ".join(c["arms"])
        )
        print("  Changed:", " / ".join(c["varied"]))
        print("  Fixed:", ", ".join(c["held_fixed"]))
        print(" ", c.get("finding") or c.get("decision_rule"))
        if "fits_budget" in c:
            print(
                f"  Test USD {c['estimated_cost_usd']:.2f} | fits budget {c['fits_budget']} | fits deadline {c.get('fits_deadline', 'unspecified')}"
            )
    print(
        "\nIndependent local check",
        v["verdict"],
        "|",
        "  ".join(f"{k} {value}" for k, value in v["dimensions"].items()),
    )
    for category in ("errors", "reviews"):
        for reasons in v[category].values():
            for reason in reasons:
                print(" ", reason)
    u = t["usage"]
    print(
        f"Calls {u['calls']} | cache hits {u['cache_hits']} | tokens {u['input']} in / {u['output']} out"
    )


def live(db, key, refs):
    tools = db.case(key)
    start = time.perf_counter()
    print("\n[1/3] Checking local Ollama models...", flush=True)
    text = Local(os.getenv("CORTEX_TEXT_MODEL", "gemma4:e2b"))
    vision = Local(os.getenv("CORTEX_VISION_MODEL", "lfm3-vl:latest"))
    folder = ROOT / "M1-run/demos" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    print("Demo folder", folder)
    print(
        f"[2/3] Running {text.model} with {vision.model} for media. Retrieving evidence and optimizing...",
        flush=True,
    )
    trace = run(tools, text, db.root, folder, vision)
    print("[3/3] Reopening original evidence for independent checks...", flush=True)
    audit = Original()
    with closing(audit.db):
        verdict = evaluate(audit.case(key), trace)
    save(folder / "verdict.json", verdict)
    explain(trace, verdict)
    if refs:
        cite(trace["plan"])
    print("\nFiles in the demo folder")
    print("  verdict.json and", verdict["trace"])
    frames(tools, trace, folder)
    print(f"Elapsed {time.perf_counter() - start:.2f} seconds")
    return trace["plan"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("case", nargs="?", help="case ID for a fresh live run")
    mode.add_argument(
        "--list", nargs="?", const="", metavar="WORDS", help="browse without inference"
    )
    parser.add_argument(
        "--samples", action="store_true", help="limit to worked requests"
    )
    parser.add_argument("--refs", action="store_true", help="print all citations")
    args = parser.parse_args()
    with closing(Archive(ROOT / "dataset")) as db:
        if args.case:
            if (
                args.case not in db.requests
                or args.samples
                and args.case not in db.samples
            ):
                parser.error("Unknown case for this split. Use --list to find an ID.")
            preview(db, args.case)
            live(db, args.case, args.refs)
            return
        if args.list is not None:
            keys = list(matches(db, args.list, args.samples))
            for key in keys:
                print(key, db.requests[key].question[:105])
            print(len(keys), "matches")
            return
        print(
            "CORTEX | Local walkthrough\nEnter keywords to search, an exact case ID to preview, or q to quit."
        )
        while True:
            query = input("\nSearch or ID > ").strip()
            if query.lower() == "q":
                return
            keys = list(matches(db, query, args.samples))
            if query not in keys:
                for key in keys[:10]:
                    print(key, db.requests[key].question[:96])
                print(len(keys), "matches. Enter a displayed ID or refine your search.")
                continue
            preview(db, query)
            if input("Run live locally? [y/N] ").strip().lower() in ("y", "yes"):
                plan = live(db, query, args.refs)
                if not args.refs and input(
                    "Show citations? [y/N] "
                ).strip().lower() in ("y", "yes"):
                    cite(plan)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nWalkthrough closed.")
    except Failure as exc:
        print(
            f"Local inference failed ({exc}). Check ollama list and the model names.",
            file=sys.stderr,
        )
        sys.exit(1)
