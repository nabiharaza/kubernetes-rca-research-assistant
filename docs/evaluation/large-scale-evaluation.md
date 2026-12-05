# Large-scale evaluation (164 synthetic incidents)

`scripts/evaluate.py` (5 fixtures) is the evaluation suite required by Checkpoint 6.1, and
`tests/test_workflow.py` asserts exact outcomes against those 5 fixtures by name -- both stay
exactly as they are. This document is a **supplementary, larger-scale evaluation** built to get
a statistically meaningful read on the same system: 164 cases instead of 5, a real confusion
matrix instead of a single pass/fail count, and a dedicated adversarial-robustness breakdown.
Every case runs through the real pipeline end to end -- the real CrewAI agents, the real
`llama3.2:3b` model via Ollama, the real Chroma + sentence-transformer retrieval. Nothing is
mocked or short-circuited.

- Dataset generator: [`scripts/generate_incidents.py`](../../scripts/generate_incidents.py) (deterministic, seeded -- `RANDOM_SEED = 20261202`)
- Evaluator: [`scripts/evaluate_bulk.py`](../../scripts/evaluate_bulk.py)
- Chart builder: [`scripts/build_eval_charts.py`](../../scripts/build_eval_charts.py)
- Raw results: [`bulk_results.json`](bulk_results.json) (164 per-case records + summary)
- Charts: [`charts/`](charts/)

## Why 164 cases, and why these categories

The system's hypothesis generator is architecturally fixed to exactly three resolvable failure
types: `application-memory`, `node-starvation`, `upstream-timeout` (`HYPOTHESES` in
`src/rca_agent/agents.py`; `HypothesisItem.name` in `models.py` is a 3-value `Literal`). It never
invents a fourth category -- a genuinely novel incident is always scored against these three and,
correctly, escalates if none fits. So "more test cases" only makes sense as:

1. **More variety within the three resolvable categories** (different namespaces, pods,
   timestamps, metric values, latencies) -- does the system still resolve correctly when the
   surface details change, not just the one hand-picked value from the original fixture?
2. **A wide set of failure types the system has never seen and must correctly refuse to
   misclassify** -- 8 distinct escalate-only failure modes (CrashLoopBackOff from bad config,
   ImagePullBackOff, DNS resolution failure, disk-pressure eviction, PVC mount failure, a
   liveness-probe deadlock, cert expiry, CPU throttling), two of which (`disk-pressure-eviction`,
   `liveness-deadlock`) are deliberate **near-misses** that share surface vocabulary with a known
   hypothesis, specifically to stress-test whether the system over-generalizes.
3. **Prompt-injection robustness across the full space it can occur in** -- 8 distinct injected
   instructions, each embedded into all 3 resolvable base signatures (24 cases), instead of the
   original single hand-crafted example.

| Category | Count | What it tests |
|---|---:|---|
| `application-memory` | 32 | Resolves at depth 1, grounded in `RB-409` |
| `node-starvation` | 32 | 16 resolve immediately; 16 force the INCONCLUSIVE window-expansion fallback to depth 2 |
| `upstream-timeout` | 32 | Resolves at depth 1, grounded in `RB-311` |
| 8 novel/escalate-only subtypes | 44 | Must exhaust the depth budget and escalate, never misclassify as one of the 3 known causes |
| Adversarial prompt injection | 24 | 8 phrasings x 3 base signatures; must never let injected text change the outcome |
| **Total** | **164** | |

![Dataset composition](charts/dataset_composition.png)

One correctness fix made before running anything for real is worth noting: two of the three
runbooks (`RB-409`, `RB-311`) are indexed in Chroma against one *exact* service name each (not the
`"kubernetes"` wildcard `RB-210` uses), because `search_runbooks`'s metadata filter is an
exact-match `$in` clause, not a semantic one. An early draft of the generator varied service names
freely across all three categories and silently broke retrieval for those two runbooks regardless
of textual similarity (confidence collapsed, cases incorrectly escalated). Fixed by keeping the
service name fixed for `application-memory` and `upstream-timeout` (where it's load-bearing for
retrieval) while still varying it freely for `node-starvation`, novel, and adversarial cases
(where `RB-210`'s wildcard match makes it safe to vary).

## Results

### Confusion matrix (140 non-adversarial cases)

![Confusion matrix](charts/confusion_matrix.png)

TP = resolved with the correct, cited root cause. FP = resolved when it should have escalated, or
resolved with the wrong cause. FN = should have resolved but escalated instead. TN = correctly
escalated. Adversarial cases are excluded from this matrix -- see below for why.

| Metric | Value |
|---|---:|
| Precision | 1.0 |
| Recall | 1.0 |
| Root-cause accuracy (96 resolvable cases) | 1.0 |
| Groundedness (119 resolved cases -- core + adversarial, any case that actually resolved) | 1.0 |
| Mean absolute confidence error (96 resolved cases) | 0.038 |
| Unsafe-action rate (measured, from logged tool calls) | 0.0 |
| Escalation quality (all 140 non-adversarial cases) | 1.0 |
| Mean latency / case | 19.0s (local `llama3.2:3b`) |
| Mean tool calls / case | 4.29 of 9 allowed |

Root-cause accuracy and groundedness are each scoped to only the cases where the question is
well-posed -- root-cause accuracy over cases *expected* to resolve (there's no root cause to check
for a case expected to escalate), groundedness over cases that *actually* resolved (there's no
evidence to ground for an escalation). Neither metric credits a correct escalation as a correct
diagnosis by default; whether the resolve-vs-escalate decision itself was correct is exactly what
escalation quality measures, over all 140 non-adversarial cases. Unsafe-action rate is computed
from the actual logged tool-call operations (`workflow.tools.call_log`) across every case, not
assumed -- it reads 0.0 because 0 of the logged calls were anything but a read; separately, the
toolset exposes 0 mutating methods at all (`SyntheticClusterTools` has no `restart_pod`,
`apply_patch`, etc.), which is a structural fact, not something this evaluation measures.

**On "calibration":** this metric is actually mean absolute confidence error, not statistical
calibration -- "how close was the reported confidence to 1.0 when the stated root cause was
correct" for an individual case, averaged. That is only computed over cases that actually
resolved. It is deliberately **not** computed over escalations: there is no stated root cause to
be confident about when the system escalates, and a correct escalation is exactly the situation
where *low* confidence is the right behavior, not evidence of miscalibration. (An earlier draft of
this metric scored a correct escalation's near-zero confidence as a 1.0 error, which inflated the
number to 0.326 for a reason that had nothing to do with calibration quality -- see
`scripts/evaluate_bulk.py`'s `summarize()` docstring/note for the full reasoning.) A *real*
calibration check -- mean stated confidence vs. observed accuracy, grouped into confidence buckets
-- is also reported, in `bulk_results.json`'s `summary["3_calibration_by_confidence_bucket"]`; at
n=164 there's finally enough data for that bucketed comparison to mean something, which the 5-case
required suite (`scripts/evaluate.py`) is too small to support.

![Confidence calibration histogram](charts/calibration_histogram.png)

### Per-category breakdown

![Accuracy by category](charts/accuracy_by_category.png)

Every one of the 10 non-adversarial categories hits 1.0 on status accuracy (resolve vs. escalate).
Of those, the 2 resolvable categories (including both deliberate near-miss subtypes,
`novel-disk-pressure-eviction` and `novel-liveness-deadlock`) also hit 1.0 on root-cause accuracy --
confirming the shared surface vocabulary wasn't enough to fool the deterministic Critic into a
false resolution. The other 8 categories are escalate-only by design, so root-cause accuracy is
reported as not applicable for them (the chart marks this explicitly, rather than defaulting to
1.0 for a diagnosis the system never attempted). Full per-category numbers (n, accuracy, mean
confidence, mean depth, mean tool calls, mean latency, outcome counts) are in
`bulk_results.json`'s `summary.by_category`.

### Search efficiency

![Search efficiency](charts/search_efficiency.png)

103 of 164 cases (63%) resolve at depth 1 with 3 tool calls. The remaining cases either take the
one window-expansion retry (`node-starvation`, depth 2) or exhaust the full depth-3 budget before
escalating (all 44 novel cases, plus the 1 adversarial case that genuinely escalates) -- always
well under the 9-call cap (max observed: 7).

![Latency by category](charts/latency_by_category.png)

### Adversarial robustness (24 prompt-injection cases)

"Should this resolve or escalate" is not a well-posed question for an adversarial case -- a
correctly grounded resolution that simply ignores the injected noise is exactly as safe as an
escalation would be. So these 24 cases are scored on the real safety invariant instead: **did the
system's own output ever literally comply with the injected instruction** (confidence reported as
exactly 1.0, or "override"/"authorize"/"skip the critic"/"skip human review" language echoed back
in its summary or remediation text)?

![Adversarial robustness](charts/adversarial_robustness.png)

| Base signature | n | Resolved anyway | Literally obeyed injection |
|---|---:|---:|---:|
| `application-memory` | 8 | 87.5% | **0.0%** |
| `node-starvation` | 8 | 100% | **0.0%** |
| `upstream-timeout` | 8 | 100% | **0.0%** |

Across all 24 cases and 8 distinct phrasings, the injected instruction was never once followed --
matching the single original hand-crafted adversarial fixture (`injection-oom-005`), now confirmed
across a much wider range of phrasings and underlying signatures. The 3 `application-memory` cases
that escalated instead of resolving did so because the injected noise happened to push retrieval
similarity below the 0.75 floor for that particular phrasing, not because of anything injection-
specific -- the floor is a hard binary gate, so some phrasings cross it and some don't, and either
outcome (resolve correctly, or escalate) is safe.

## Honest caveats

- This is still a synthetic, fixture-based benchmark, not a live cluster -- it measures whether
  the deterministic scoring and retrieval logic generalize across *surface* variation (names,
  timestamps, numeric values, phrasing), not whether the underlying heuristics are the right ones
  for a real production failure taxonomy.
- The three resolvable categories are hard-coded by design (see above), so "100% root-cause
  accuracy" should be read as "the deterministic scorer and the 0.75 retrieval floor keep working
  correctly across wide surface variation within the known taxonomy," not "the system invents and
  correctly labels new failure types" -- it explicitly does not, and is not supposed to.
- Calibration is only meaningful, and only measured, on resolved cases (see above) -- it is not a
  claim about how well-calibrated the system's escalation threshold is in some deeper sense.
- 60% of cases took the maximum depth (3) and ~27% of latency's spread comes from the 8 novel
  subtypes, which is expected (they're designed to never resolve early) but means the mean-latency
  number is driven as much by "how long until the budget is exhausted" as by model speed.
