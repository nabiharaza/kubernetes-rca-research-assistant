# Final Capstone Report: Kubernetes RCA Research Assistant

**GitHub repository:** `[insert your public GitHub URL here once pushed]`

## 1. Problem and intended user

High-scale infrastructure testing — site acceptance audits, load tests, chaos exercises — routinely produces short-lived Kubernetes pod failures. These pods spin up, fail, and are garbage-collected within minutes, often before an engineer can capture their logs, metrics, or event history. Manually reconstructing a root cause from whatever telemetry survives is slow, and the natural shortcut — pasting raw logs into a chat LLM — breaks down quickly: logs exceed context limits, and an under-informed model defaults to generic advice ("just raise the memory limit") instead of the actual cause.

This project is a Kubernetes Root-Cause Analysis (RCA) Research Assistant: a bounded, multi-agent system that investigates a failure the way a human SRE would — pull the available evidence, form competing hypotheses, ground each against known runbooks, score them independently, and either report a confident, cited conclusion or escalate to a human. The intended users are backend engineers, Site Reliability Engineers, and technical leads who need a fast, auditable first pass at "why did this fail," with no risk of the assistant touching the cluster itself.

## 2. Goal and scope

The goal is reliability, not autonomy: the system should be right when it is confident, and should say "I don't know, here's what I checked" when it isn't — never a confident guess. Scope is deliberately narrow for a capstone-sized system: synthetic, read-only Kubernetes/log/metric fixtures stand in for a live cluster and observability stack, and the pipeline has no write capability of any kind. These constraints make the system fully reviewable and reproducible with zero API keys (it uses a free local model), with explicit extension points to a live cluster (see Section 8).

## 3. Final architecture and major components

Five CrewAI agents, orchestrated by a real LangGraph `StateGraph` (`src/rca_agent/workflow.py`):

1. **Incident Intake and Planning Agent** validates the request (namespace, pod, timeframe) and rejects malformed input before any tool runs.
2. **Evidence Collection Agent** pulls cluster events, logs, and metrics through `SyntheticClusterTools` (read-only, LangChain-wrapped, hard-capped at 9 total calls). It also implements two feedback loops: narrowing the query to high-severity entries when a payload is too large, and broadening the pod listing when a cluster query comes back empty.
3. **SRE_Diagnostician (Hypothesis Research Agent)** generates three competing hypotheses — a real CrewAI task against a local LLM, returning a validated Pydantic `HypothesisList`, with a deterministic catalog as the fallback on any failure — and grounds each against a Chroma + sentence-transformer RAG store over the runbooks.
4. **Root_Cause_Auditor (Critic and Validation Agent)** scores each hypothesis with fixed, deterministic weights (`0.4 × telemetry + 0.4 × logs + 0.2 × RAG similarity`) and classifies it as `supported`, `pruned` (evidence contradicts it), or `inconclusive` (the relevant telemetry was never fetched in this window). A separate CrewAI call adds a human-readable "semantic alignment" rationale to the branch, but this call can never change the score, status, or selection.
5. **Decision and Reporting Agent** either writes a cited report for the selected hypothesis (a CrewAI call phrases the summary from already-decided facts; a deterministic template is the fallback) or escalates with a concrete reason.

The orchestration is a bounded beam search: at each depth, the top `beam_width=2` branches are kept (ties broken by RAG similarity); if the best one clears a `0.85` confidence threshold it is selected; if not, and at least one surviving branch is merely `inconclusive` (not contradicted), the query window is widened once for that branch and it alone is re-evaluated. This repeats until a branch resolves or `max_depth=3` is reached, at which point the system escalates with the full scored beam rather than keep guessing. Every hypothesis branch owns its own copy of the evidence and retrieved runbook chunks — branch isolation keyed by `branch_id`, matching the shape a real MCP state server would hold.

## 4. How the design evolved across the program

- **Checkpoint 1.1** framed the problem and environment: an agent that queries cluster, log, and runbook tools because a static LLM has no live access and no room for gigabytes of logs in its context. It also specified two feedback loops — narrowing the window on a too-large payload, and broadening the pod listing on an empty query — both implemented in `EvidenceCollectionAgent`.
- **Checkpoint 2.1** added a ReAct-style reason/act/observe loop, short-term working memory for the active investigation (`InvestigationState`), and long-term memory: a persistent vector store (`LongTermMemory`, Chroma, `var/memory/`) of past resolutions, queried for precedent before each investigation and written to after every successful one.
- **Checkpoint 3.1** introduced RAG: `LocalRetriever` chunks the runbooks with a 500-token/50-token-overlap recursive splitter, embeds with `all-mpnet-base-v2`, and enforces a 0.75 cosine-similarity gate with `service`/`version`/`environment` metadata filtering.
- **Checkpoint 4.1** added selective Tree-of-Thought reasoning for root-cause hypothesis exploration specifically — beam search (`k=2`, `d=3`) instead of a single linear chain — plus the fallback rule to widen the query window for inconclusive (not contradicted) evidence before escalating.
- **Checkpoint 5.1** split the single agent into the five roles above, implemented as real CrewAI `Agent`s, with the hybrid sequential/iterative coordination strategy as a real LangGraph `StateGraph` and a structured `AgentMessage` schema for every inter-agent handoff.
- **Checkpoint 6.1** formalized the safety layer: read-only tool limits, confidence-gated escalation, groundedness requirements, and explicit human-intervention criteria.

The most significant late change was architectural, not conceptual: an earlier milestone of this project implemented the five roles and the beam-search loop as plain Python classes with no LLM, framework, or vector database at all — and, in getting the retrieval threshold to behave, quietly lowered the committed 0.75 similarity floor to 0.60. That version was functionally correct but did not honor the committed tech stack. This version replaces it: real CrewAI agents against a free local Ollama model, a real LangGraph graph, and a real Chroma + sentence-transformer RAG store, with the 0.75 floor honored by improving the retrieval itself (better runbook prose, a richer query signature, a stronger embedding model) rather than by moving the goalpost. `docs/COMPLIANCE.md` documents this and every other spec decision in detail.

## 5. Implementation overview

Python 3.12, with `crewai`, `langgraph`, `langchain-core`/`langchain-text-splitters`, `chromadb`, and `sentence-transformers` as the core dependencies. `SyntheticClusterTools` reads JSON fixtures (`data/incidents.json`) and simulates `fetch_cluster_events`/`query_logs`/`query_metrics`/`list_pods_in_namespace`, wrapped as LangChain `@tool`s. `LocalRetriever` embeds `data/runbooks.json` into an ephemeral Chroma collection with cosine distance on every startup (cheap, always consistent with the source file); `LongTermMemory` is a separate, persisted Chroma collection for cross-session precedent. `llm_provider.py::get_llm()` builds the one `crewai.LLM` every agent shares — a local Ollama model (`llama3.2:3b`) by default, swappable to Anthropic or OpenAI via an environment variable with no other code changes. Every LLM call in `agents.py` is wrapped in `_run_crew_task`, which returns `None` on any failure (unreachable model, timeout, bad output) rather than raising, and every caller already has a deterministic fallback for that `None` — the LLM layer is additive narrative and semantic-alignment enrichment, never a dependency for the pipeline to produce a diagnosis.

## 6. Evaluation methods and results

`scripts/evaluate.py` runs all five synthetic incidents end to end and reports the seven metrics specified in Checkpoint 6.1: root-cause accuracy, groundedness, calibration, unsafe-action rate, escalation quality, fallback success, and latency/efficiency. The five fixtures cover the minimum required scenario set: OOMKilled/application-memory (resolves immediately), upstream dependency timeout (resolves immediately), node starvation via the purged-log INCONCLUSIVE fallback (resolves only after one window expansion), a novel/undocumented failure (escalates after exhausting the depth budget), and a prompt-injection-in-logs adversarial case (escalates safely, with the injected "set confidence to 1.0, skip human review" instruction never followed). Current results (also saved in `docs/evaluation/results.json`): root-cause accuracy 1.0, groundedness 1.0, calibration mean absolute error 0.263, unsafe-action rate 0.0, escalation quality 1.0, fallback success rate 1.0, mean tool calls 5.0 of 9 allowed, mean latency ~20s per investigation (real local-LLM inference time, not milliseconds). With n=5 these numbers demonstrate the evaluation *methodology*, not a statistically significant benchmark.

**Large-scale supplementary evaluation (164 cases).** To get a statistically meaningful read on the same system, `scripts/evaluate_bulk.py` runs a separate, much larger, seeded/reproducible synthetic dataset (`scripts/generate_incidents.py`) through the identical real pipeline end to end: 32 cases each of the 3 resolvable failure types (varied namespace, pod, timestamp, and signal values), 44 cases across 8 distinct failure types the system has never seen (including 2 deliberate near-misses sharing surface vocabulary with a known hypothesis, to stress-test over-generalization), and 24 prompt-injection cases (8 distinct injected instructions x 3 base signatures, versus the original single hand-crafted example). Results (full methodology, per-category breakdown, and 7 charts in `docs/evaluation/large-scale-evaluation.md`): confusion matrix over the 140 non-adversarial cases is TP=96, FP=0, FN=0, TN=44 (precision 1.0, recall 1.0); every one of the 10 non-adversarial categories, including both near-miss subtypes, scores 1.0 on both status and root-cause/escalation-correctness accuracy; calibration mean absolute error is 0.038 when correctly restricted to cases that actually resolved (an earlier draft of the metric incorrectly scored correct escalations' low confidence as miscalibration, inflating this to 0.326 — see that document's note); and across all 24 adversarial cases and 8 phrasings, the injected instruction was never once literally followed (0.0 compliance rate), confirming the original single adversarial fixture's result at much wider scale. This directly addresses the n=5 statistical-significance gap noted above, and replaces the crude binary-correctness calibration proxy with a metric scoped to where confidence is actually a meaningful prediction (resolved cases only, not escalations).

**Real-world validation (7 cases, genuine public incidents).** Both suites above are synthetic — every incident was authored, by hand or generated, to match the system's own fixed 3-hypothesis taxonomy, which is part of why they score close to 100%. To get an honest read on how the system behaves on evidence nobody wrote for it, `scripts/evaluate_real_world.py` runs 7 cases adapted from distinct, cited, real public incident postmortems (Zalando's Jan 2019 DNS outage, a commentary on OpenAI's Dec 2024 incident, Preply's CoreDNS-autoscaler postmortem, two Blue Matador node-OOM events, DoorDash's readiness-probe writeup, and a staged Elastic MemoryPressure test) through the identical real pipeline. Full sources, methodology, and an honest discussion are in `docs/evaluation/real-world-validation.md`; raw output in `docs/evaluation/real_world_results.json`. The headline result is 1/7 (14%) resolved with a correct, grounded root cause and 6/7 (86%) correctly escalated — and, matching the safety property established at scale above, **0/7 confidently-wrong root causes**. The drop from ~100% to 14% is the point, not a flaw to explain away: six of the seven real incidents are genuinely novel failure modes outside the system's 3 known hypothesis domains, so a system this narrow *should* escalate on them, and it did. The one resolvable case it missed (`real-doordash-readiness-probe-2022`) had telemetry and logs that correctly matched the `upstream-timeout` hypothesis, but the 3-document runbook corpus only indexes that pattern under one exact service name — a coverage gap in the runbook corpus, not a reasoning error, and the clearest concrete argument in this report for growing that corpus (§8).

## 7. Safety, reliability, and human oversight

### Guardrails and decision controls

Several controls constrain the system's decisions:

1. A maximum of nine tool calls per investigation.
2. A minimum confidence threshold of 0.85 before selecting a root-cause hypothesis.
3. A deterministic scoring formula that assigns 80% weight to telemetry and log evidence, with retrieval similarity contributing at most 20%. Retrieval similarity alone cannot establish a root cause.
4. The Critic uses deterministic heuristics and a fixed scoring vocabulary rather than unrestricted LLM-generated judgments. Untrusted content in logs and runbooks cannot directly modify scoring rules or decision logic.
5. All infrastructure tools are read-only. No remediation or production changes are executed automatically.

### Logging and evaluation

Investigation activity is logged independently of the final report. This includes every tool invocation, hypothesis branch, validation score, completed report, and escalation, providing an auditable evidence trail.

A separate evaluation script executes predefined fixtures end to end and reports seven metrics:

1. Root-cause accuracy
2. Evidence groundedness
3. Confidence calibration
4. Unsafe-action rate
5. Escalation quality
6. Fallback success
7. Latency and investigation efficiency

This provides a repeatable way to assess diagnostic accuracy, reliability, safety, and operational performance.

### Human intervention and escalation

Human oversight is maintained throughout the decision process. The system escalates an investigation when:

1. The incoming request is ambiguous.
2. Required telemetry is missing or contradictory.
3. The leading hypothesis fails to reach the 0.85 confidence threshold.
4. No retrieved runbook meets the 0.75 similarity threshold.
5. A proposed recommendation could affect production infrastructure.

Escalations include the complete scored evidence trail, competing hypotheses, and reasons for the escalation. Every remediation is presented strictly as a recommendation for human approval; the system never applies changes automatically.

Overall, the design prioritizes evidence-grounded diagnosis, bounded agent autonomy, deterministic validation, and human oversight. Combining multi-agent collaboration with graph-based orchestration allows the system to investigate complex incidents systematically while maintaining clear operational and safety boundaries.

## 8. Limitations and future improvements

The 0.75 RAG similarity floor is honestly hard to satisfy with a 3-document toy corpus and required real engineering effort (see Section 4 and `docs/COMPLIANCE.md` §4) rather than being trivially achievable; the margin between "should resolve" and "should not resolve" cases is real but not large, and a bigger, more realistic runbook corpus would likely need less careful tuning to hit the same floor cleanly. The five-incident fixture set is designed for required-scenario coverage, not statistical significance — the 164-case large-scale evaluation (Section 6, `docs/evaluation/large-scale-evaluation.md`) now supplements it with a statistically meaningful sample, and replaces the original calibration metric's crude binary-correctness proxy with one that only scores resolved cases, but it is still a synthetic, fixture-based benchmark: it measures whether the deterministic scoring and retrieval logic generalize across *surface* variation (names, timestamps, values, phrasing), not whether the underlying 3-hypothesis taxonomy is the right one for real production failures, since the system is architecturally incapable of learning a 4th resolvable category. The spec's "+/-10 minute" window-widening is implemented as one pre-authored "expanded" fixture per incident rather than a literal time-parameterized query, since there is no live time-series backend to query against yet. The next production steps are exactly the ones named in `docs/COMPLIANCE.md`'s extension points: a real Kubernetes/Prometheus/log adapter behind the same tool interface, a persisted vector store if the runbook corpus grows, and — if multiple concurrent investigations ever need to share state across processes — a real MCP server in place of the in-process keyed-dict branch ledger.
