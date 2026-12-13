"""Generate a release candidate from the completed agent API run. Never patch rows."""

import csv
import io
import json
import math
import subprocess
import sys
import hashlib
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dataset"
HEADER = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def nonempty(s):
    return isinstance(s, str) and bool(s.strip())


def money(n):
    return (
        type(n) in (float, int)
        and math.isfinite(n)
        and n >= 0
        and (Fraction(str(n)) * 100).denominator == 1
    )


def validate(p, request):
    key = request["case_id"]
    require(
        set(p) == set(HEADER) and p["case_id"] == key and nonempty(p["rationale"]),
        key + " fields",
    )
    for name in HEADER:
        if name.endswith("_json"):
            require(
                type(p[name]) is list and all(type(x) is dict for x in p[name]),
                key + " JSON array",
            )
    refs = p["evidence_refs_json"]
    ids = {x["source_id"] for x in refs}
    require(
        len(ids) == len(refs)
        and key in ids
        and all(nonempty(x["source_id"]) and nonempty(x["detail"]) for x in refs),
        key + " citations",
    )

    def pair(x):
        loc = (x["scope"]["scope_id"], x["ad_variant_id"])
        require(all(nonempty(f) for f in loc) and loc[0] in ids, key + " placement")
        return loc

    pairs = set()
    for x in p["decision_metrics_json"]:
        loc = pair(x)
        require(loc not in pairs, key + " duplicate metric")
        pairs.add(loc)
        for field, name, unit in [
            (
                "primary",
                request["objective"],
                "count" if request["objective"] == "max_confirmed_outcomes" else "USD",
            ),
            ("secondary", request["secondary_metric"], "percent"),
        ]:
            m = x[field]
            require(m["name"] == name and m["unit"] == unit, key + " metric/unit")
            value = m["value"]
            if m["status"] in ("confirmed", "projected", "partial_window"):
                require(
                    type(value) in (int, float) and math.isfinite(value),
                    key + " numeric metric",
                )
            else:
                require(
                    m["status"] in ("pending", "unavailable") and value is None,
                    key + " unresolved metric",
                )
        s = x["secondary"]
        require(
            s["operator"] == request["secondary_operator"]
            and money(s["limit"])
            and Fraction(str(s["limit"])) == Fraction(request["secondary_limit_pct"]),
            key + " threshold",
        )
        require(
            type(s["meets_limit"]) is bool
            if s["status"] == "confirmed"
            else s["meets_limit"] is None,
            key + " secondary status",
        )
    buys = p["allocations_json"]
    require(
        len({pair(x) for x in buys}) == len(buys)
        and all(
            pair(x) in pairs and money(x["allocation_usd"]) and x["allocation_usd"] > 0
            for x in buys
        ),
        key + " allocation",
    )
    left = p["unallocated_budget_usd"]
    require(
        money(left)
        and sum(Fraction(str(x["allocation_usd"])) for x in buys) + Fraction(str(left))
        == Fraction(request["budget_usd"]),
        key + " budget",
    )
    for x in p["creative_recommendations_json"]:
        require(
            all(nonempty(x[n]) for n in ("element", "proposed_change", "reference"))
            and (x["ad_variant_id"] is None or x["ad_variant_id"] in ids),
            key + " creative",
        )
    for x in p["comparisons_json"]:
        for field in ("varied", "held_fixed", "arms"):
            require(
                type(x[field]) is list
                and x[field]
                and all(nonempty(z) for z in x[field]),
                key + " comparison lists",
            )
        require(len(set(x["arms"])) == len(x["arms"]) >= 2, key + " arms")
        if x["status"] == "analyzed":
            require(
                x["comparison_id"] in ids and nonempty(x["finding"]), key + " analysis"
            )
        else:
            require(
                x["status"] == "proposed"
                and x["comparison_id"] is None
                and nonempty(x["decision_rule"]),
                key + " proposal",
            )
            for opt in [x, *x.get("alternatives", [])]:
                if "estimated_cost_usd" in opt:
                    cost = opt["estimated_cost_usd"]
                    require(
                        money(cost)
                        and opt["available_for_test_usd"] == left
                        and opt["fits_budget"] is (cost <= left),
                        key + " experiment budget",
                    )
                if "fits_deadline" in opt:
                    require(
                        type(opt["fits_deadline"]) is bool and "result_date" in opt,
                        key + " timing",
                    )


def encode(plans):
    s = io.StringIO(newline="")
    writer = csv.DictWriter(s, fieldnames=HEADER, lineterminator="\n")
    writer.writeheader()
    for p in plans.values():
        writer.writerow(
            {
                name: json.dumps(
                    value, allow_nan=False, ensure_ascii=False, separators=(",", ":")
                )
                if name.endswith("_json")
                else value
                for name, value in p.items()
            }
        )
    return s.getvalue().encode()


def inspect(raw, requests, plans):
    require(b"\r" not in raw and raw.endswith(b"\n"), "expected LF")
    reader = csv.DictReader(io.StringIO(raw.decode("utf8")), strict=True)
    require(tuple(reader.fieldnames) == HEADER, "wrong header")
    seen = set()
    for p in reader:
        k = p["case_id"]
        require(k in requests and k not in seen and None not in p, "unexpected record")
        for name in HEADER:
            if name.endswith("_json"):
                require("\n" not in p[name], "multiline JSON")
                p[name] = json.loads(p[name])
        p["unallocated_budget_usd"] = json.loads(p["unallocated_budget_usd"])
        validate(p, requests[k])
        require(p == plans[k], k + " trace disagreement")
        seen.add(k)
    require(
        seen == requests.keys() == plans.keys() and len(seen) == 500, "scored coverage"
    )


def export(folder):
    with (DATA / "marketing_requests.csv").open(encoding="utf-8-sig") as f:
        requests = {r["case_id"]: r for r in csv.DictReader(f)}
    data = json.loads((folder / "pilot.json").read_text(encoding="utf8"))
    require(not data["errors"], "incomplete agent run")
    for name, digest in data["sources"].items():
        require(
            hashlib.sha256((ROOT / "code/cortex" / name).read_bytes()).hexdigest()
            == digest,
            "source mismatch",
        )
    for k, p in data["plans"].items():
        trace = json.loads(
            (folder / "cases" / k / "trace.json").read_text(encoding="utf8")
        )
        require(trace["status"] == "complete" and trace["plan"] == p, "trace mismatch")
    raw = encode(data["plans"])
    inspect(raw, requests, data["plans"])
    path = ROOT / "output.csv"
    if not path.exists():
        with path.open("xb") as f:
            f.write(raw)
    require(path.read_bytes() == raw, "Different existing output.csv preserved")
    inspect(path.read_bytes(), requests, data["plans"])
    print(
        "CSV records",
        len(requests),
        "bytes",
        len(raw),
        "SHA256",
        hashlib.sha256(raw).hexdigest(),
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("name", type=str)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    if not args.name.isidentifier():
        parser.error("invalid run name")
    if args.fresh:
        (ROOT / "M1-run").mkdir(exist_ok=True)
        for script in ("development.py", "evaluation/independent.py"):
            subprocess.run(
                [sys.executable, str(ROOT / "code" / script), args.name], check=True
            )
    export(ROOT / "M1-run" / args.name)
