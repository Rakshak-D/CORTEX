# CORTEX

CORTEX is a local campaign allocation agent. Given a budget, a client brief and reporting history, it recommends how much to spend on each eligible placement. Each recommendation includes its evidence, calculations and reasons for rejecting alternatives.

A placement with the cheapest historical conversions can still be a poor choice. Its latest report might be pending, its creative might lack approval, or it might share a spending cap with another placement. CORTEX checks these conditions before committing any of the proposed budget.

**This is a source-only repository.** The synthetic tests run without private data, a model server or API keys. Running real campaign requests requires the original archive and reviewed media indexes, which are excluded.

## Architecture

```text
Request + dated evidence
          |
          v
Read-only SQLite retrieval --> report reconstruction --> exact metrics
          |                                                    |
          v                                                    v
Signed terms + model-assisted reading + creative checks --> eligible options
                                                               |
                                                               v
Original evidence --> independent evaluator <--- plan + solver certificate
```

| Stage | Responsibility | Source |
| --- | --- | --- |
| Orchestration | Run one request, record tool results and recover compatible checkpoints | [agent.py](code/cortex/agent.py), [provider.py](code/cortex/provider.py) |
| Evidence | Bind reports to the correct campaign, scope, ad and delivery. Apply the decision cutoff and resolve revisions | [store.py](code/cortex/store.py), [temporal.py](code/cortex/temporal.py) |
| Restrictions | Parse signed terms and ground unfamiliar language in the original sentence | [terms.py](code/cortex/terms.py), [reader.py](code/cortex/reader.py) |
| Creative review | Decode images and video, check served timestamps and compare verified cues with placement requirements | [media.py](code/cortex/media.py), [creative.py](code/cortex/creative.py) |
| Allocation | Compute cost, contribution, pooled rates and uncertainty bounds. Enforce budget, caps, mutually exclusive bookings and portfolio limits | [metrics.py](code/cortex/metrics.py), [optimizer.py](code/cortex/optimizer.py) |
| Explanation | Report both comparison arms, describe confounding changes and check proposed experiment costs and deadlines | [answer.py](code/cortex/answer.py), [experiment.py](code/cortex/experiment.py) |
| Verification | Reopen source records, recompute material quantities and check claims and citations | [independent.py](code/evaluation/independent.py), [claims.py](code/evaluation/claims.py) |

Python owns financial decisions. The optimizer uses integer cents and exact fractions, a greedy method for nested spending limits and bounded exact search for more complex choices. A missing measurement stays distinct from a confirmed zero.

Gemma labels request sentences that the structured parsers did not resolve. Python checks the source words, amounts and affected placements. A grounded restriction may tighten a limit or block spending. The model cannot grant permission. LFM3-VL observations remain unverified and cannot independently authorize a creative.

## Quick start

Tested on Windows with Python 3.12.16. Install [uv](https://docs.astral.sh/uv/) and run these PowerShell commands from the repository root. [pyproject.toml](code/pyproject.toml) declares Pydantic, Pillow and PyAV alongside pytest and Ruff. [uv.lock](code/uv.lock) pins the environment. SQLite comes with Python.

```powershell
$env:PYTHONUTF8 = '1'
uv sync --project code --locked --python 3.12
uv run --project code --frozen python -m pytest code/tests -q
uv run --project code --frozen ruff check code
uv run --project code --frozen ruff format --check code
```

For a small example, run the [agent recovery test](code/tests/test_agent.py). It uses a temporary SQLite archive and a simulated provider to exercise two requests, compare allocations and verify checkpoint reuse.

```powershell
uv run --project code --frozen python -m pytest code/tests/test_agent.py::test_mock_agent_recovery -v
```

## Running with authorized local inputs

Keep the original directory layout. The archive includes request CSVs, campaign briefs, eight SQLite databases and the associated media. The two matching JSON files hold the content index and reviewed observations. All three input paths are ignored by Git.

```text
dataset/
code/cortex/assets.json
code/cortex/reviewed.json
```

Install [Ollama](https://ollama.com/) and start its local service on port 11434. If the desktop service is stopped, run `ollama serve` in a separate terminal. Download missing models once. The [example configuration](code/config.example.ps1) sets the interactive model names.

```powershell
ollama pull gemma4:e2b
ollama pull lfm3-vl:latest
uv run --project code --frozen python code/demo.py --samples --list
uv run --project code --frozen python code/demo.py
```

The [terminal demo](code/demo.py) and [batch runner](code/development.py) both call `cortex.agent.run`. For the complete reference archive, use a new run name and a working directory without an existing output CSV.

```powershell
uv run --project code --frozen python code/main.py local_run
Get-Content M1-run/local_run/verdicts.jsonl | ForEach-Object { $_ | ConvertFrom-Json } | Group-Object verdict
```

[main.py](code/main.py) generates plans, runs verification and writes local reports under `M1-run/local_run/`. The validated export is `output.csv`. Generated artifacts and model caches stay outside version control.

## Evaluation

| Check | Result |
| --- | --- |
| Source-only checkout | 47 tests passed, 50 private-input checks skipped |
| Isolated checkout with original inputs | 97 tests passed |
| Optimizer oracle | 450 seeded small problems across three objectives, compared against exhaustive enumeration |
| Historical sample metrics | 270 of 270 metric pairs matched |
| Historical sample allocations | 36 of 37 plans matched |
| Historical full run | 500 plans in 351 seconds, 408 seconds including verification and reports |

The original full run recorded 742 local model calls and 500 internal PASS verdicts. Those figures come from the private project evaluation. They measure agreement with implemented checks and provide no external accuracy guarantee. Publishing verification used offline tests and did not rerun inference.

## Limitations

- One sample specified remaining capacity without a unit. The agent withheld the ambiguous booking because the evidence did not support converting it to dollars.
- The evaluator shares reviewed creative observations with the agent. An incorrect annotation can affect both. Unfamiliar visual cues may leave an otherwise valid placement unfunded.
- Restriction parsing and prose verification cover a bounded set of expressions. Novel wording can require manual review. In the historical full run, the model added no changes to spending decisions.
- Model tags can change. Exact search can grow expensive as overlapping bookings increase. The batch validator expects the original 500-request schema and volume.
