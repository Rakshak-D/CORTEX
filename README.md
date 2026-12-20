# CORTEX

**Campaign Optimization and Reasoning Through Evidence**

A local, evidence-driven decision system that recommends how to allocate advertising budgets under client objectives, contractual restrictions and incomplete reporting. It combines read-only SQL retrieval, model-assisted interpretation, exact arithmetic and an independent evaluator.

Built individually by Rakshak D with Codex and Claude Code during [HackerRank Orchestrate — December 2026](https://www.hackerrank.com/hackerrank-orchestrate-december26). This repository is a source-only portfolio release, not the original competition submission.

## Results

| Official competition result | Score |
| --- | ---: |
| Output CSV | **24.6 / 30 (82%)** |
| Overall | 61.9 / 100 |
| Final rank (HackerRank certificate) | 1,411 / 4,459 |

The output score is an official evaluation component, not a measured classification accuracy. [Engineering notes](docs/ENGINEERING.md) distinguish competition scores, local checks, and remaining limitations.

## What it does

- Reconstructs campaign performance from case-specific, dated SQLite records.
- Keeps pending outcomes distinct from confirmed zero and respects reporting cutoffs.
- Computes cost per qualifying outcome, net contribution, pooled rates and worst-case bounds.
- Enforces placement eligibility, spending ceilings, shared limits and mutually exclusive bookings.
- Checks creative requirements using reviewed observations tied to media hashes and playback timestamps.
- Produces explainable allocation recommendations, evidence citations and controlled A/B test proposals.
- Independently checks plans and writes reproducible CSV output and execution traces.

CORTEX recommends allocations; it does not buy advertising or execute transactions.

## Architecture

```mermaid
flowchart TD
    A[Campaign request and cutoff] --> B[Read-only SQLite retrieval]
    B --> C[Reconstruct authoritative reports]
    C --> D[Exact performance metrics]
    B --> E[Signed terms and creative evidence]
    F[Local text model: restriction labels] --> E
    G[Reviewed media observations] --> E
    D --> H[Deterministic constraint solver]
    E --> H
    H --> I[Plan, rationale and citations]
    B --> J[Independent evaluator]
    I --> J
    J --> K[Validated CSV and reports]
```

| Component | Implementation |
| --- | --- |
| Request orchestration | [agent.py](code/cortex/agent.py), [provider.py](code/cortex/provider.py) |
| Evidence retrieval and time filtering | [store.py](code/cortex/store.py), [temporal.py](code/cortex/temporal.py) |
| Restriction interpretation | [terms.py](code/cortex/terms.py), [reader.py](code/cortex/reader.py) |
| Media inspection | [media.py](code/cortex/media.py), [creative.py](code/cortex/creative.py) |
| Metrics and allocation | [metrics.py](code/cortex/metrics.py), [planning.py](code/cortex/planning.py), [optimizer.py](code/cortex/optimizer.py) |
| Explanations and experiments | [answer.py](code/cortex/answer.py), [render.py](code/cortex/render.py), [experiment.py](code/cortex/experiment.py) |
| Independent verification | [independent.py](code/evaluation/independent.py), [claims.py](code/evaluation/claims.py) |

Python controls evidence retrieval and financial decisions. The solver uses integer cents and exact fractions, greedy allocation for suitable nested constraints, and bounded search when bookings or caps interact. Gemma labels unfamiliar restriction sentences; Python grounds amounts and effects in the source text. Model labels cannot grant spending permission. LFM3-VL describes visual content, but unverified model descriptions cannot independently clear a creative.

## Quick start: source-only checkout

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/). The project uses Pydantic, Pillow, PyAV and Python's built-in SQLite driver. No API keys or model server are needed for the synthetic tests.

Run from the repository root (Windows PowerShell; the uv commands also work in a compatible shell):

```powershell
$env:PYTHONUTF8 = '1'
uv sync --project code --locked --python 3.12
uv run --project code --frozen python -m pytest code/tests -q
uv run --project code --frozen ruff check code
uv run --project code --frozen ruff format --check code
```

To see the request-processing and checkpoint-recovery logic with a temporary synthetic SQLite archive and simulated model provider:

```powershell
uv run --project code --frozen python -m pytest code/tests/test_agent.py::test_mock_agent_recovery -v
```

The source-only checkout was previously verified with 47 passing tests and 50 intentionally skipped integration tests. The skips require original inputs excluded from this repository.

## Running with authorized local inputs

Full campaign execution requires the original compatible archive and its reviewed media indexes. See the [original challenge repository](https://github.com/interviewstreet/hackerrank-orchestrate-december26) for the data schema. The reviewed indexes were prepared during development and are not distributed here; the source-only release cannot independently reproduce the full competition run.

Keep authorized inputs in this layout:

```text
dataset/
code/cortex/assets.json
code/cortex/reviewed.json
```

Install [Ollama](https://ollama.com/) and start its local service (port 11434). Download the models if needed:

```powershell
ollama pull gemma4:e2b
ollama pull lfm3-vl:latest
uv run --project code --frozen python code/demo.py --samples --list
uv run --project code --frozen python code/demo.py
```

For the original complete 500-request archive, with a new run name and no existing output CSV:

```powershell
uv run --project code --frozen python code/main.py local_run
Get-Content M1-run/local_run/verdicts.jsonl | ForEach-Object { $_ | ConvertFrom-Json } | Group-Object verdict
```

The batch entry point generates plans, verifies them, writes reports under `M1-run/local_run/` and exports `output.csv`. The terminal demo and batch runner share the same agent implementation. See [config.example.ps1](code/config.example.ps1) for interactive model settings.

## Historical engineering verification

| Check | Reported result |
| --- | --- |
| Isolated checkout with original inputs | 97 tests passed |
| Optimizer oracle | 450 seeded small problems, compared with exhaustive enumeration |
| Published sample metric pairs | 270 / 270 matched |
| Published sample allocations | 36 / 37 matched |
| Full historical run | 500 recommendations; 351 s generation, 408 s including verification |
| Local evaluator | 500 / 500 passed implemented checks |
| External inference fees | $0; local compute still has resource costs |

These are recorded development results, not new tests run against this documentation update. The official output score above is the external benchmark.

## Limitations

- A larger model does not eliminate ambiguous evidence, parser bugs, incorrect annotations or optimization errors.
- Reviewed creative observations are shared between the agent and evaluator; an incorrect annotation can affect both.
- Unfamiliar visual requirements or ambiguous capacity units can result in conservative holds.
- Restriction parsing and explanation checks cover a bounded range of language. New wording can still be missed.
- Removing model labels did not change the 500 scored plans. Their demonstrated value was handling reworded restrictions, not improving the official output score.
- The complete benchmark requires the original input archive and reviewed indexes. Full reproduction was tested on Windows; model tags and hardware may affect runs.

For more on the algorithm, testing and lessons learned, see [Engineering notes](docs/ENGINEERING.md).

## Repository scope

The original campaign inputs, media indexes, generated answers, execution traces, private development transcripts, caches and credentials are intentionally excluded. The public source retains the runtime, tests and locked dependencies. AI-assisted development is disclosed above. No affiliation with or endorsement by HackerRank is implied.
