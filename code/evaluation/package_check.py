"""Build per-run reports and validate trace receipts. Packaging is a separate operation."""

from collections import Counter, defaultdict
from fractions import Fraction
import json
import sys
from independent import ROOT, read, Original, evaluate

CODE = ROOT / "code"
RUNS = ROOT / "M1-run"
LIMIT = 52428800


def reports(folder, original):
    run = read(folder / "pilot.json")
    live = read(original / "pilot.json")
    verdicts = [
        json.loads(line)
        for line in (folder / "verdicts.jsonl").read_text(encoding="utf8").splitlines()
    ]
    rows = [
        "# Scored release candidate",
        "",
        "Direct SQL reconstruction, contract checks and comparison audit. Traces contain selected evidence, tool outputs and the optimizer certificate. PASS means the implemented checks found no discrepancy. It does not certify unrestricted prose or creative judgment. The evaluator independently decodes the media but uses the same reviewed observations. REVIEW requires interpretation.",
        "",
    ]
    totals = defaultdict(Counter)
    traces = []
    assert not live["errors"] and not run["errors"] and len(verdicts) == 500
    assert (
        len({v["case"] for v in verdicts}) == 500
        and {v["case"] for v in verdicts} == run["plans"].keys()
    )
    for v in verdicts:
        k = v["case"]
        trace = read(folder / v["trace"])
        initial = read(original / v["trace"])
        assert (
            trace["plan"] == run["plans"][k]
            and initial["decision"] == trace["decision"]
        )

        def receipts(data):
            return [
                {k: v for k, v in e.items() if k != "cached"} for e in data["events"]
            ]

        assert receipts(trace) == receipts(initial)
        for e in initial["events"]:
            m = totals[e["model"]]
            if e["cached"]:
                m["hits"] += 1
            else:
                m.update(e["usage"])
                m["calls"] += 1
        # Preserve both charge status and replay status within the scored trace.
        record = dict(
            trace,
            origin_cache_flags=[e["cached"] for e in initial["events"]],
            original_usage=initial["usage"],
        )
        traces.append(
            ("traces/" + v["trace"], json.dumps(record, ensure_ascii=False).encode())
        )
        tools = ", ".join(
            dict.fromkeys(s["tool"] for s in trace["steps"] if "tool" in s)
        )
        why = [
            x
            for name in ("errors", "reviews")
            for reasons in v[name].values()
            for x in reasons
        ]
        c = v["checked"]
        reason = (
            ", ".join(why)
            or f"Reconciled {c['placements']} placements, {c['comparisons']} comparisons and {c['tests']} proposals at {c['cutoff']}. Balance USD {float(Fraction(c['remaining'])):.2f}."
        )
        dims = ", ".join(
            f"{name} {verdict}" for name, verdict in v["dimensions"].items()
        )
        rows.append(
            f"- [{k}](../traces/{v['trace']}) **{v['verdict']}** | {dims} | {reason} | {tools} | {', '.join(v['support'])}"
        )
    usage = [
        "# Release candidate usage",
        "",
        "Ollama on local hardware. Count actual inference once on the originating full run. Replay uses the identical receipts with no further charge. Excludes development, samples, electricity and hardware.",
        "",
        "|Model and digest|Calls|Hits|Input|Output|Tokens|Tokens/request|USD|USD/request|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model, counts in [*totals.items(), ("Total", sum(totals.values(), Counter()))]:
        recorded = live["usage"] if model == "Total" else live["models"][model]
        assert all(
            counts[f] == recorded[f] for f in ("calls", "input", "output", "usd")
        )
        assert (
            counts["hits"] == recorded["cache_hits"] and not recorded["unknown_usage"]
        )
        n = counts["input"] + counts["output"]
        usage.append(
            f"|{model}|{counts['calls']}|{counts['hits']}|{counts['input']}|{counts['output']}|{n}|{n / 500:.3f}|{counts['usd']}|{counts['usd'] / 500}|"
        )
    if original != folder:
        assert run["usage"]["calls"] == 0
        usage.extend(
            [
                "",
                f"Final projection replay used {run['usage']['cache_hits']} validated model receipts across 500 cases.",
            ]
        )
    usage.extend(
        [
            "",
            f"Generation run {folder.name}. Per request {live['usage']['calls'] / 500:.3f} live calls, {live['usage']['input'] / 500:.3f} input and {live['usage']['output'] / 500:.3f} output tokens. Unknown usage events {live['usage']['unknown_usage']}.",
            "",
            "Hits reuse exact receipts and contribute no new tokens. Offline coding-agent media review preceded scoring. No external API or separately metered preprocessing calls in this generation. Development, demos, ablations and independent reproduction are outside these totals. "
            + (
                "No earlier run replayed."
                if folder == original
                else "Renderer replay disclosed above."
            ),
        ]
    )
    target = folder / "evaluation"
    target.mkdir(exist_ok=True)
    for name, lines in [("evaluation.md", rows), ("usage_report.md", usage)]:
        (target / name).write_text(
            "\n".join(lines) + "\n", encoding="utf8", newline="\n"
        )
    print("verified traces", len(traces))
    print("\n".join(usage))


def differences(folder, baseline):
    db = Original()
    initial = read(baseline / "pilot.json")["plans"]
    final = read(folder / "pilot.json")["plans"]
    counts = Counter()
    flags = Counter()
    changes = []
    for k, p in final.items():
        old = initial[k]
        v = evaluate(db.case(k), read(baseline / "cases" / k / "trace.json"))
        flags.update([v["verdict"]])
        changed = [f for f in p if p[f] != old[f]]
        counts.update(changed)
        moves = {name: {"old": old[name], "new": p[name]} for name in changed}
        if moves:
            changes.append(
                {"case": k, "changes": moves, "baseline_errors": v["errors"]}
            )
    print("changed", len(changes), counts, "old under new checks", flags)
    (folder / "changes.json").write_text(
        json.dumps(changes, ensure_ascii=False), encoding="utf8"
    )
    print(
        "allocation changes",
        [x["case"] for x in changes if "allocations_json" in x["changes"]],
    )


if __name__ == "__main__":
    root = RUNS / sys.argv[1]
    reports(root, RUNS / sys.argv[2] if len(sys.argv) > 2 else root)
    if len(sys.argv) > 3:
        differences(root, RUNS / sys.argv[3])
