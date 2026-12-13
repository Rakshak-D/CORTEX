"""Run a local development split, retaining each attempt separately."""

import argparse
import ast
import json
import time
import shutil
import hashlib
from pathlib import Path
from contextlib import closing
from cortex.store import Archive
from cortex.agent import run
from cortex.provider import Local, totals, save

ROOT = Path(__file__).resolve().parents[1]


def compatible_calls(old, sources):
    """Receipts can survive changes confined to the final, post-inference renderer."""
    recorded = json.loads((old / "pilot.json").read_text(encoding="utf8"))["sources"]
    if sources == recorded:
        return True
    changed = {
        k for k in sources.keys() | recorded.keys() if sources.get(k) != recorded.get(k)
    }
    snapshot = old / "render.snapshot"
    if changed != {"render.py"} or not snapshot.exists():
        return False
    original = snapshot.read_bytes()
    if hashlib.sha256(original).hexdigest() != recorded.get("render.py"):
        return False
    current = (ROOT / "code/cortex/render.py").read_bytes()

    def inference_tree(source):
        tree = ast.parse(source)
        if (
            not isinstance(tree.body[-1], ast.FunctionDef)
            or tree.body[-1].name != "render"
        ):
            raise ValueError("unexpected output stage")
        tree.body[-1].body = []
        return ast.dump(tree)

    return inference_tree(original) == inference_tree(current)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--reuse")
    parser.add_argument("--samples", action="store_true")
    parser.add_argument("--text", default="gemma4:e2b")
    parser.add_argument("--vision", default="lfm3-vl:latest")
    args = parser.parse_args()
    if not all(x.isidentifier() for x in (args.name, args.reuse or "none")):
        parser.error("invalid directory")
    start = time.perf_counter()
    folder = ROOT / "M1-run" / args.name
    folder.mkdir(parents=True)
    sources = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((ROOT / "code/cortex").glob("*.*"))
    }
    if args.reuse:
        old = folder.parent / args.reuse
        if not compatible_calls(old, sources):
            parser.error("Cannot reuse a different inference implementation")
        for src in [old / "media", old / "readings", *old.glob("cases/*/calls")]:
            if src.exists():
                shutil.copytree(src, folder / src.relative_to(old))
    llm = Local(args.text)
    vision = Local(args.vision)
    errors = {}
    events = []
    plans = {}
    elapsed = {}
    with closing(Archive(ROOT / "dataset")) as db:
        ids = [k for k in db.requests if (k in db.samples) == args.samples]
        for i, k in enumerate(ids, 1):
            before = time.perf_counter()
            try:
                trace = run(db.case(k), llm, db.root, folder, vision)
                plans[k] = trace["plan"]
            except Exception as exc:
                errors[k] = type(exc).__name__ + " " + str(exc)[:180]
                print(k, errors[k], flush=True)
                path = folder / "cases" / k / "trace.json"
                if not path.exists():
                    save(
                        path,
                        dict(case_id=k, status="failed", failure=errors[k], events=[]),
                    )
                trace = json.loads(path.read_text(encoding="utf8"))
            elapsed[k] = time.perf_counter() - before
            events.extend(trace["events"])
            if i % 25 == 0:
                print(i, round(time.perf_counter() - start, 2), len(errors), flush=True)
    report = dict(
        development=args.samples,
        plans=plans,
        errors=errors,
        elapsed=elapsed,
        sources=sources,
        usage=totals(events),
        models={
            m: totals([e for e in events if e["model"] == m])
            for m in sorted({e["model"] for e in events})
        },
    )
    save(folder / "pilot.json", report)
    timing = dict(
        seconds=time.perf_counter() - start,
        plans=len(plans),
        errors=len(errors),
        usage=report["usage"],
    )
    save(folder / "timing.json", timing)
    print(timing)
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
