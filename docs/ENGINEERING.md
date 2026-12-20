# Engineering notes

## Problem and evidence model

CORTEX was created for a 24-hour campaign-allocation benchmark. Each request describes a client objective, budget, decision date and constraints. Campaign history is not a prediction guarantee: the system reconstructs what was known at the cutoff and makes a recommendation based on that evidence.

A request is bound to a case, campaign, placement scope, ad and delivery. The supplied relational archive contains eight SQLite databases. Parameterized read-only retrieval and temporal selection isolate cases and exclude future publication, effective and delivery dates. Compatible revised snapshots replace older observations rather than being added together. Unresolved outcomes remain unknown.

## Calculation and optimization

For advertising spend S, qualifying outcomes N, value per outcome V and per-outcome incentive I:

- Cost per outcome: S / N, when N is positive.
- Net contribution: N × (V − I) − S.
- A pooled failure rate: sum of compatible failures / sum of compatible exposures, not the unweighted mean of rates.
- For a fixed cohort with f confirmed failures, u unresolved outcomes and denominator d, the worst-case failure rate is (f + u) / d, where each unresolved outcome can add at most one failure.

The constraint model handles individual and shared spending caps, minimum evidence thresholds, placement and creative eligibility, combined quality limits and fixed booking options. Overlapping booking slots cannot be purchased twice. The solver uses integer cents and fractions, a greedy path for suitable nested caps and bounded search with optimistic bounds for interacting constraints. The selected objective depends on the request. A budget is a maximum, not a requirement to spend every dollar.

## Roles of the models

The text model (Gemma 4 E2B via Ollama) labels restriction types in sentences the structured parsers did not recognize. Code checks the source wording, extracts grounded amounts and applies the effects. Model outputs may tighten limits or trigger holds but cannot grant new authority.

LFM3-VL describes extracted frames. For clearance, the system relies on previously reviewed observations linked to the original asset hash and served playback interval. A coding agent prepared these observations during development. The vision model made confident visual mistakes during testing, so raw observations are not treated as authorization. Unfamiliar cues can still require review.

The fixed workflow, numerical calculations, solver and answer generation are implemented in Python. This is not an end-to-end LLM decision system.

## Verification and failure modes

The separate evaluator reopens original evidence and rebuilds metrics, constraints and comparison facts. It checks plan fields, budget reconciliation, references and written claims. The optimizer was also compared with an exhaustive oracle on 450 seeded small problems.

An independent development review found that the earlier checker passed many contradictory explanations and that unfamiliar wording could bypass restriction parsers. The final implementation strengthened claim checking and added model-assisted restriction labeling. The final review reported:

- 96 tests passed in the final competition checkout; the cleaned source release later passed 97 with original inputs available.
- 500 of 500 generated plans passed the implemented local evaluator. Hidden evaluation was separate.
- 36 of 37 published sample allocations matched; one ambiguous capacity unit was intentionally not converted into an unsupported dollar amount.
- On newly introduced corrupted-answer sets, the strengthened checker initially detected 82–92% of mistakes (FAIL or REVIEW). The final checker was subsequently tuned on those examples; this is not a new held-out accuracy estimate.
- All 16 development-time reworded restrictions were respected with model assistance, versus none without it. Disabling model labels did not change the original 500 scored plans.
- A fresh extraction of the final competition code reproduced its CSV byte for byte on the tested Windows environment.

The source release excludes the original inputs, reviewed indexes and execution records. Its synthetic tests can run without those assets; the historical results are not independently reproduced by a source-only checkout.

## Official competition outcome

HackerRank Orchestrate, December 2026: final rank **1,411 of 4,459** (HackerRank certificate), overall score **61.9/100**.

| Component | Official score |
| --- | ---: |
| Output CSV | 24.6 / 30 |
| Code ZIP | 17.4 / 30 |
| Chat transcript | 9.1 / 10 |
| AI interview | 10.8 / 30 |

The external output score is 82% of the available output points. It is not evidence that exactly 82% of cases were correct. Local PASS counts cannot be substituted for the official score.

## What I would improve next

I directed the architecture, requirements and validation, ran live campaign demonstrations, and used Codex and Claude Code to implement and independently review the solution. The competition results highlight that good output alone is insufficient: maintainable code, understanding failure modes and being able to explain the implementation matter equally.

Priorities for a future version include better generalization of restriction parsing, explicit UTF-8 handling and Unicode regression coverage, a more independent visual-verification path, and broader unseen-input tests. A larger language model alone would not resolve incorrect evidence, solver bugs or ambiguous rules. These are improvement directions, not features claimed to exist in the published version.
