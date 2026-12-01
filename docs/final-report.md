# Final Capstone Report: Kubernetes RCA Research Assistant

**GitHub repository:** `[insert your public GitHub URL here once pushed]`

## 1. Problem and intended user

High-scale infrastructure testing — site acceptance audits, load tests, chaos exercises — routinely produces short-lived Kubernetes pod failures. These pods spin up, fail, and are garbage-collected within minutes, often before an engineer can capture their logs, metrics, or event history. Manually reconstructing a root cause from whatever telemetry survives is slow, and the natural shortcut — pasting raw logs into a chat LLM — breaks down quickly: logs exceed context limits, and an under-informed model defaults to generic advice ("just raise the memory limit") instead of the actual cause.

This project is a Kubernetes Root-Cause Analysis (RCA) Research Assistant: a bounded, multi-agent system that investigates a failure the way a human SRE would — pull the available evidence, form competing hypotheses, ground each against known runbooks, score them independently, and either report a confident, cited conclusion or escalate to a human. The intended users are backend engineers, Site Reliability Engineers, and technical leads who need a fast, auditable first pass at "why did this fail," with no risk of the assistant touching the cluster itself.

## 2. Goal and scope

The goal is reliability, not autonomy: the system should be right when it is confident, and should say "I don't know, here's what I checked" when it isn't — never a confident guess. Scope is deliberately narrow for a capstone-sized system: synthetic, read-only Kubernetes/log/metric fixtures stand in for a live cluster and observability stack; a small, deterministic lexical retriever stands in for a production embedding-based RAG store; and the pipeline has no write capability of any kind. These constraints make the system fully reviewable and reproducible offline, with explicit extension points to the production versions (see Section 8).

## 3. Final architecture and major components

Five agents, each a focused class in `src/rca_agent/agents.py`, are orchestrated by `RCAWorkflow` (`src/rca_agent/workflow.py`):

1. **Intake Agent** validates the request (namespace, pod, timeframe) and rejects malformed input before any tool runs.
2. **Evidence Collection Agent** pulls cluster events, logs, and metrics through `SyntheticClusterTools` — a read-only tool class with no mutating method and a hard cap (default 9) on total calls.
3. **Hypothesis Research Agent** generates up to three competing root-cause hypotheses (application memory accumulation, node-level resource starvation, upstream dependency timeout) and grounds them against a local runbook store through `LocalRetriever`.
4. **Critic Agent** independently scores each hypothesis — `0.4 × telemetry support + 0.4 × log support + 0.2 × RAG similarity` — and classifies it as `supported`, `pruned` (evidence contradicts it), or `inconclusive` (the relevant telemetry was never fetched in this window).
5. **Reporting Agent** either writes a cited report for the selected hypothesis or escalates with a concrete reason.

The orchestration is a bounded beam search: at each depth, the top `beam_width=2` branches are kept; if the best one clears a `0.85` confidence threshold it is selected; if not, and at least one surviving branch is merely `inconclusive` (not contradicted), the query window is widened once and that branch alone is re-evaluated. This repeats until a branch resolves or `max_depth=3` is reached, at which point the system escalates rather than keep guessing. Each hypothesis branch owns its own copy of the evidence and retrieved runbook chunks — an in-process stand-in for the MCP-keyed, per-branch ledger described in Checkpoints 4.1 and 5.1, so widening the window for one hypothesis can never leak into another's analysis.

## 4. How the design evolved across the program

- **Checkpoint 1.1** framed the problem and environment: an agent that queries cluster, log, and runbook tools because a static LLM has no live access and no room for gigabytes of logs in its context.
- **Checkpoint 2.1** added a ReAct-style reason/act/observe loop, short-term working memory for the active investigation, and long-term memory (conceptually, persisted past resolutions) to avoid re-deriving the same diagnosis.
- **Checkpoint 3.1** introduced RAG: a vector-store-backed retrieval layer over anonymized runbooks, with a cosine-similarity gate and metadata filtering to avoid injecting irrelevant guidance.
- **Checkpoint 4.1** added selective Tree-of-Thought reasoning for root-cause hypothesis exploration specifically — beam search (`k=2`, `d=3`) instead of a single linear chain, so the system doesn't anchor on the first plausible explanation, plus a fallback rule to widen the query window for inconclusive (not contradicted) evidence before escalating.
- **Checkpoint 5.1** split the single agent into the five roles described above, with a hybrid sequential/iterative coordination strategy and structured, per-branch state to prevent cross-hypothesis contamination.
- **Checkpoint 6.1** formalized the safety layer: read-only tool limits, confidence-gated escalation, groundedness requirements, and explicit human-intervention criteria.

The implementation in this repository keeps every one of those decisions, but makes one deliberate, documented departure from the checkpoint narrative: rather than wiring in CrewAI, LangGraph, and a real MCP server from the start, the five roles, the beam-search loop, and the per-branch ledger were first built as plain, dependency-free Python classes with the *same role boundaries* those frameworks would impose. Section 5 explains why, and Section 8 names exactly where each framework would slot in.

## 5. Implementation overview

The system is pure Python (3.10+), with zero required third-party dependencies. `SyntheticClusterTools` reads JSON fixtures (`data/incidents.json`) and simulates `fetch_cluster_events` / `query_logs` / `query_metrics`. `LocalRetriever` is a deterministic TF-IDF-style lexical scorer (cosine similarity blended with query-coverage, with stopword and camelCase-aware tokenization) over `data/runbooks.json`, used as an explicitly-labeled stand-in for a production embedding model and vector database. An optional `llm_provider.py` module adds a narrative-only layer behind `AnthropicProvider`/`OpenAIProvider`/`NullProvider`, selected via `RCA_LLM_PROVIDER`; it defaults to `NullProvider` (no network calls, no API key) and, even when enabled, is only ever asked to rephrase an already-decided hypothesis statement or report summary — never to score, prune, select, or escalate. This was a deliberate scoping decision for the current milestone: get the deterministic reasoning, retrieval, and safety core verifiably correct first, with the LLM and multi-agent-framework integration as a clean, swappable extension point rather than a dependency the whole system needs to run or be graded.

## 6. Evaluation methods and results

`scripts/evaluate.py` runs all four synthetic incidents end to end and reports root-cause accuracy, escalation-routing accuracy, groundedness (does the cited runbook match the expected one), mean confidence on correctly-resolved cases, unsafe-action rate, fallback (window-expansion) success rate, and mean tool calls per investigation. The four fixtures were designed to exercise every control-flow path rather than to be numerous: two resolve immediately from the first evidence window, one requires exactly one window expansion before resolving, and one is a deliberately novel failure signature that exhausts the depth limit and escalates. Current results (also saved in `docs/evaluation/results.json`): root-cause accuracy 1.0, escalation-routing accuracy 1.0, groundedness 1.0, mean confidence on resolved cases 0.935, unsafe-action rate 0.0, fallback success rate 1.0, mean tool calls 4.5 of 9 allowed. With n=4 these numbers demonstrate the evaluation *methodology*, not a statistically significant benchmark — the honest limitation is that a larger, more varied incident set is needed before these numbers mean anything beyond "the code does what it was designed to do."

## 7. Safety, reliability, and human oversight

The tool layer is read-only by construction — there is no restart, patch, or scale method anywhere in `SyntheticClusterTools`, verified by a dedicated test. A hard cap on tool calls converts a runaway investigation into an escalation rather than an infinite loop. Selecting a hypothesis at high confidence structurally requires both telemetry and log corroboration — RAG similarity alone (at most 20% of the score) can never push an unsupported hypothesis past the pruning floor. Missing evidence (never fetched) is distinguished from contradicted evidence (fetched and disagrees): only the former earns one window-expansion retry; the latter is never retried. Any failure in the optional LLM layer is caught and silently falls back to deterministic wording, verified by `test_investigation_survives_a_failing_llm_provider`. When no hypothesis clears the confidence bar by the depth limit, the system reports `escalated` with the specific reason and recommends only evidence-gathering or a human-approved fix — never an automated change.

## 8. Limitations and future improvements

The lexical retriever is a known, explicitly documented stand-in for a real embedding model; its similarity gate was empirically recalibrated (0.60, versus the 0.75 specified for a production embedding retriever in Checkpoint 3.1) to work with this toy corpus's weaker lexical signal, and that gap should close once real embeddings are swapped in. The four-incident fixture set is designed for code-path coverage, not statistical significance. The next production step is exactly what Checkpoint 5.1 specified: move the orchestration into LangGraph, the agent roles into CrewAI, and the per-branch evidence ledger into a real MCP server, while keeping the read-only tool boundary, the confidence-gated escalation, and the "LLM never gates a safety-critical decision" rule unchanged.
