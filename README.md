# Kubernetes RCA Research Assistant

> A synthetic, read-only capstone prototype for diagnosing failures in short-lived Kubernetes pods during high-scale infrastructure testing.

Short-lived Kubernetes pods (audit workers, payment workers, batch jobs) can fail and be garbage-collected before an engineer ever sees their logs or metrics. This project is a small multi-agent **research assistant** that investigates a failure the way a human SRE would: pull the available telemetry, form competing root-cause hypotheses, ground each one against known runbooks, independently score the evidence, and either report a confident, cited root cause or escalate to a human rather than guess.

It is the implementation for a six-checkpoint capstone (problem framing → ReAct/memory → RAG → Tree-of-Thought → multi-agent coordination → safety guardrails). See [docs/final-report.md](docs/final-report.md) for the full write-up of how the design evolved and what the evaluation found.

## Who this is for

Backend engineers, Site Reliability Engineers (SREs), and technical leads who need a fast, auditable first pass at "why did this pod fail" during load tests, audits, or incident review — without granting an agent any write access to the cluster.

## Why not just ask an LLM?

- **No live access.** A bare LLM has no way to fetch cluster state, logs, or metrics — it can only guess from the prompt it's given.
- **Context limits.** Real logs and metrics routinely exceed what fits in a prompt; dumping them in causes either truncation or a model that loses the signal in the noise.
- **Premature commitment.** A single pass tends to anchor on the most common explanation (e.g., "just raise the memory limit") instead of checking whether the evidence actually supports it.

This project addresses all three with bounded tool calls, evidence-scoped retrieval, and an explicit multi-branch evaluate-then-select loop (details below).

## Architecture

```text
User request ("investigate audit pods in us-west around 02:00 UTC")
        |
        v
  Intake Agent  --------- validates namespace/pod/timeframe, rejects malformed requests
        |
        v
  Evidence Collection Agent  --- read-only: fetch_cluster_events / query_logs / query_metrics
        |
        v
  Hypothesis Research Agent  --- generates up to 3 hypotheses; grounds them with local RAG
        |
        v
  Critic Agent  --- independently scores each branch: 0.4*telemetry + 0.4*logs + 0.2*RAG
        |
        v
  beam = top 2 branches  ------------------------------------------.
        |                                                          |
  top branch score >= 0.85? --- yes --> select -----> Reporting    |
        |                                              Agent       |
        no, and an INCONCLUSIVE (missing-telemetry) branch exists  |
        |                                                          |
        v                                                          |
  widen the query window (+1 tool call pair), depth += 1  ---------'
        |
        (repeat, bounded by max_depth = 3 and max_tool_calls = 9)
        |
        v
  no branch resolves by max depth --> escalate to a human, never guess
```

All five roles from Checkpoint 5.1 (intake, evidence collection, hypothesis/RAG research, critic/validation, reporting) are implemented as separate classes in [`src/rca_agent/agents.py`](src/rca_agent/agents.py), orchestrated by [`src/rca_agent/workflow.py`](src/rca_agent/workflow.py). Each hypothesis branch owns its own copy of the evidence and retrieved runbook chunks — the in-process stand-in for the MCP-keyed, per-branch ledger described in Checkpoints 4.1/5.1, so widening the query window for one hypothesis can never leak into another's analysis.

## Project structure

```text
src/rca_agent/
  models.py        Typed records: requests, evidence, hypothesis branches, reports
  tools.py          SyntheticClusterTools -- read-only, fixture-backed, hard call cap
  retrieval.py      LocalRetriever -- deterministic lexical TF-IDF-style RAG stand-in
  agents.py         Intake / EvidenceCollection / HypothesisResearch / Critic / Reporting
  workflow.py       RCAWorkflow -- bounded beam-search / depth-expansion orchestration
  llm_provider.py   Optional, narrative-only LLM layer (off by default)
  cli.py            Command-line entry point
data/
  incidents.json    4 synthetic incidents (2 resolve immediately, 1 resolves after window
                     expansion, 1 is a deliberately novel failure that escalates)
  runbooks.json     3 anonymized synthetic runbooks for the local RAG store
scripts/
  run_demo.py       Runs all 4 incidents end to end and prints each report
  evaluate.py       Runs the evaluation suite and prints the metrics below
docs/
  final-report.md   The full capstone write-up
  evaluation/       Saved evaluate.py / run_demo.py output
tests/
  test_workflow.py  Outcome tests for all 4 incidents + the read-only tool boundary
  test_safety.py    Guardrail tests: tool-call cap, RAG threshold, LLM-failure resilience
```

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

No external service, API key, or network access is required for any of the commands below.

## Usage

```bash
python scripts/run_demo.py
```

Investigate one incident and print its JSON report:

```bash
python -m rca_agent.cli --incident audit-oom-001
```

List the available synthetic incidents:

```bash
python -m rca_agent.cli --list-incidents
```

Run the evaluation suite:

```bash
python scripts/evaluate.py
```

Run the tests:

```bash
python -m unittest discover -s tests -p 'test_*.py'
```

## The four synthetic incidents

| Incident | What happens | Demonstrates |
|---|---|---|
| `audit-oom-001` | OOMKilled from a known logging-client memory bug | Resolves at depth 1, grounded in `RB-409` |
| `payments-timeout-002` | Readiness probe fails on an upstream ledger timeout | Resolves at depth 1, grounded in `RB-311` |
| `node-pressure-003` | Pod evicted; the *initial* query window has no node-pressure metric | Stays INCONCLUSIVE at depth 1, widens the window, resolves at depth 2 (`RB-210`) -- the Checkpoint 4.1 fallback rule |
| `unclassified-004` | A GPU-driver-shim crash that matches none of the three known hypotheses | Exhausts all 3 depths and **escalates to a human** rather than guessing |

## Configuration: optional LLM layer

By default `RCA_LLM_PROVIDER` is unset (`none`): the pipeline is fully deterministic and offline. Setting it only changes how a hypothesis or the final report is *phrased*:

```bash
export RCA_LLM_PROVIDER=anthropic   # or openai
export ANTHROPIC_API_KEY=sk-ant-...
python -m rca_agent.cli --incident audit-oom-001 --provider anthropic
```

This is a hard safety boundary, not a convenience default: `HypothesisResearchAgent` and `ReportingAgent` catch any provider exception and fall back to the deterministic wording (see `tests/test_safety.py::test_investigation_survives_a_failing_llm_provider`). The provider is **never** consulted for scoring, pruning, branch selection, or escalation — those stay deterministic and auditable either way. See `.env.example`.

## Safety guardrails

- **Read-only, capped tools.** `SyntheticClusterTools` has no mutating method (no restart, no patch, no scale) and hard-stops after `max_tool_calls` (default 9) read-only calls, raising rather than silently continuing.
- **Grounding required for high confidence.** A branch needs real telemetry *and* log support (0.8 of the score) just to approach the 0.85 selection threshold -- a coincidental RAG match alone (worth at most 0.2) can never select an unsupported hypothesis.
- **Missing evidence vs. contradicted evidence.** A branch with no relevant telemetry at all is marked `INCONCLUSIVE` and gets one more query-window expansion; a branch whose telemetry actively disagrees is `PRUNED` and is never retried.
- **Escalate, don't guess.** If no branch clears the confidence threshold by the depth limit, the system reports `escalated` with the reason, and recommends only "collect more evidence" or "apply a human-approved fix" -- never an automated change.
- **Untrusted content stays data.** Log and runbook text is only ever read as structured fields (timestamps, messages, metric names) by the deterministic agents; the optional LLM layer only rephrases already-selected, already-cited content, so injected text in a log line has no path to changing control flow.

## Evaluation

The real, current output of `scripts/evaluate.py` (also saved in [docs/evaluation/results.json](docs/evaluation/results.json)):

| Metric | Value |
|---|---|
| Root-cause accuracy | 1.0 (4/4) |
| Escalation-routing accuracy | 1.0 (4/4) |
| Groundedness (cited runbook matches expected) | 1.0 |
| Mean confidence on correct, resolved cases | 0.935 |
| Unsafe-action rate | 0.0 (by construction -- no mutating tool exists) |
| Fallback (window-expansion) success rate | 1.0 (1/1 case that needed it) |
| Mean tool calls per investigation | 4.5 / 9 allowed |

**On n=4:** this is a synthetic fixture suite sized to exercise every code path (immediate resolution, depth-expansion fallback, and escalation), not a statistically meaningful benchmark. It demonstrates the evaluation *methodology* -- see [docs/final-report.md](docs/final-report.md) for the honest limitations.

## Production extension points

1. Replace `SyntheticClusterTools` with allowlisted, read-only adapters for the Kubernetes API, Prometheus, and a log store.
2. Replace `LocalRetriever`'s deterministic lexical scoring with an embedding model and a vector database (Pinecone/Chroma/Milvus) -- the `search(query, k, metadata)` interface is designed to stay the same.
3. Swap `NullProvider` for a configured `AnthropicProvider`/`OpenAIProvider` (or add a new one) for natural-language planning or critique, keeping the same "never gates a safety-critical decision" boundary.
4. Move the in-process beam-search loop into LangGraph, the agent roles into CrewAI, and the per-branch evidence ledger into a real MCP state server, per Checkpoints 4.1/5.1 -- the current classes are already split along exactly those role boundaries.
5. Preserve the read-only permission boundary and the human-approval gate before any write operation.

## Data policy

All included incident data and runbooks are synthetic or anonymized, authored for this project. No proprietary, private, customer, or production information belongs in this repository.

## License

[MIT](LICENSE)
