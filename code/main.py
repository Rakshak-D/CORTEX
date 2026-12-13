"""One release entry point. Expects this directory at code/ beside dataset/."""

import argparse
from pathlib import Path
import subprocess
import sys
import time
from release import ROOT, export


def generate(name):
    if not name.isidentifier():
        raise ValueError("Use a new run name without path separators")
    folder = ROOT / "M1-run" / name
    folder.parent.mkdir(exist_ok=True)
    start = time.perf_counter()
    for script in ("development.py", "evaluation/independent.py"):
        subprocess.run(
            [sys.executable, str(Path(__file__).parent / script), name], check=True
        )
    export(folder)
    subprocess.run(
        [
            sys.executable,
            str(Path(__file__).parent / "evaluation/package_check.py"),
            name,
        ],
        check=True,
    )
    print(f"Generation, evaluation and reports {time.perf_counter() - start:.3f}s")
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("name", nargs="?", default="candidate")
    generate(parser.parse_args().name)
