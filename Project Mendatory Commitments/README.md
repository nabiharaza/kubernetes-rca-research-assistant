# SRE Research Assistant — design spec the code must follow

This is the implementation contract for Nabiha’s capstone: a multi-agent **SRE Research Assistant** that root-causes failures in short-lived Kubernetes pods. Every requirement below is taken from the submitted checkpoint answers. Each item is cited as `[CP1.1]`–`[CP6.1]`. Nothing here is invented. Open choices and contradictions are listed at the end; suggestions are labeled as such and are **not** commitments.

The verbatim assignment text, rubrics, and submitted answers are in [`Capstone_Checkpoints_1.1-6.1.docx`](Capstone_Checkpoints_1.1-6.1.docx).

---

## 1. Problem and users

**Agent type:** Research Assistant. `[CP1.1]`

**Problem:** Diagnosing the root cause of failures in short-lived Kubernetes pods during high-scale infrastructure testing (for example, Site Acceptance Audits). Pods spin up and down rapidly, so transient telemetry, logs, and state can be garbage-collected before a human can capture them. `[CP1.1]` `[CP2.1]` `[CP5.1]` `[CP6.1]`

**Intended users:** Backend software engineers, site reliability engineers (SREs), and technical leads who manage cloud infrastructure and enterprise server systems. `[CP1.1]` `[CP5.1]` `[CP6.1]`

**Example request:** “Investigate why the audit pods in the us-west namespace failed at 02:00 UTC.” `[CP1.1]`

A stand-alone LLM or single-prompt workflow is insufficient: it has no live access to cluster APIs or observability platforms, logs routinely exceed context limits, and troubleshooting is an iterative hypothesize–retrieve–cross-reference loop. `[CP1.1]` `[CP2.1]`

---

## 2. Data constraints

Use **only publicly available, synthetic, or anonymized** information. Do not include proprietary, confidential, private, or sensitive information from an organization, clients, customers, colleagues, or other individuals. `[CP1.1]`–`[CP6.1]` (assignment constraint, also restated in the answers)

**Data the system may use:** `[CP1.1]` `[CP3.1]` `[CP5.1]` `[CP6.1]`

- Synthetic or anonymized historical logs and Kubernetes events
- Metrics from observability platforms (examples given: Prometheus, Grafana)
- Simulated Redfish/BMC / enterprise server-management protocol data
- Anonymized historical post-mortems and incident-resolution logs
- Internal SRE runbooks and troubleshooting guides (anonymized)
- Kubernetes configuration templates and best-practice optimization guides

The running system analyzes synthetic or anonymized Kubernetes events, logs, metrics, configurations, and runbooks. `[CP5.1]` `[CP6.1]`

---

## 3. Agents, responsibilities, and orchestration

### 3.1 Agent count and roles

The system uses **five specialized agents**. Fewer would merge hypothesis generation with validation (confirmation bias). An agent-per-tool design would add handoff latency without improving accuracy. `[CP5.1]` `[CP6.1]`

| # | Agent | Responsibility | Typical inputs | Typical outputs |
|---|--------|----------------|----------------|-----------------|
| 1 | **Incident Intake and Planning Agent** | Interpret the engineer’s request; extract namespace, pod or service, timeframe, and suspected failure; build an investigation plan. Validate inputs and request clarification on ambiguous inputs rather than guessing. `[CP5.1]` `[CP6.1]` | User prompt | Structured investigation plan (namespace, pod/service, timeframe, suspected failure) |
| 2 | **Evidence Collection Agent** | Retrieve Kubernetes events, pod states, time-bounded logs, Prometheus metrics, and synthetic telemetry. Summarize payloads while preserving error signatures and timestamps. `[CP5.1]` | Plan parameters | Summarized events, logs, metrics, with timestamps and error signatures |
| 3 | **Hypothesis Research Agent** | Generate **up to three** competing hypotheses (examples: application memory leak, node starvation, or upstream timeout). Use RAG to search anonymized runbooks, postmortems, and configuration guides. `[CP5.1]` — maps to the ToT **Thought Generator** / CrewAI `SRE_Diagnostician`. `[CP4.1]` | Initial evidence | Up to three falsifiable hypotheses, each with a verification action and retrieved runbook chunks |
| 4 | **Critic and Validation Agent** | Evaluate each hypothesis against evidence: telemetry and log support, contradictions, retrieval relevance, and a confidence score. `[CP5.1]` — maps to the ToT **Critic / Evaluator** / CrewAI `Root_Cause_Auditor` plus LangChain LCEL (weighted rubric as deterministic JSON/Pydantic). `[CP4.1]` | Hypothesis + evidence + retrieval | Score (0.0–1.0), contradictions, INCONCLUSIVE flag when appropriate |
| 5 | **Decision and Reporting Agent** | Select the best-supported explanation, decide whether further investigation is needed, and output a concise report (root cause, evidence, confidence, remediation), escalating to the human engineer when evidence is insufficient. `[CP5.1]` | Scored branches / shared state | Final report, or a partial-state escalation |

### 3.2 Orchestration

**Hybrid workflow:** a **sequential outer pipeline** plus a **graph-based iterative core**. `[CP5.1]`

1. **Sequential outer pipeline:** Intake, then evidence collection (parameters are required before querying telemetry). `[CP5.1]` These correspond to linear diagnostic steps 1–2: parse the request; fetch cluster events (`fetch_cluster_events`). `[CP1.1]` `[CP4.1]`
2. **Graph iterative core:** Hypothesis research and critic validation iterate across candidate branches, pruning weak or contradictory explanations. ToT is applied **selectively here** (diagnostic steps 3–4), not on every workflow step. `[CP4.1]` `[CP5.1]`
3. **Reporting** runs only after validation completes. `[CP5.1]`

**Frameworks:** `[CP4.1]` `[CP5.1]`

- **LangGraph** (with LangChain tools) manages conditional routing and tool calls.
- **LangChain** orchestrates the beam-search loop, conditional pruning, LCEL structured outputs, and tool integrations (`fetch_cluster_events`, `query_metrics`, `search_runbooks`).
- **CrewAI** defines agent roles, task routing, and role separation (including `SRE_Diagnostician` and `Root_Cause_Auditor`).
- **MCP (Model Context Protocol)** manages shared investigation state, context passing, and branch tracking: isolated state ledgers keyed by `branch_id`, so Branch A observations do not contaminate Branch B.

**Communication:** `[CP5.1]`

- Structured messages plus an MCP shared investigation state.
- Each message carries: the hypothesis or task, supporting evidence, source and timestamp, tool results, confidence score, and unresolved questions.
- Isolated per-branch ledgers prevent cross-branch contamination.
- **One-way handoffs** among intake, evidence collection, and reporting.
- **Targeted two-way validation loops** among evidence, research, and critic agents (the critic may request extra telemetry when evidence is incomplete). No unstructured brainstorming drift.

---

## 4. ReAct loop

The outer diagnostic behavior uses a **ReAct (Reason, Act, Observe, Iterate)** loop. Every subsequent decision must be grounded in actual cluster data rather than assumptions. `[CP2.1]`

Example cycle from the submitted design: `[CP2.1]`

- **Reason / Thought:** Determine the exact error state of pods in `us-west` around 02:00 UTC before pulling logs.
- **Act:** `fetch_cluster_events(namespace="us-west", time="02:00 UTC")`.
- **Observe:** Pods terminated with `Reason: OOMKilled` and `Exit Code: 137`.
- **Iterate:** Query observability metrics for the memory-consumption slope leading up to the crash (`query_metrics(...)`).

Inside the iterative core, each ToT “thought” is a **falsifiable diagnostic hypothesis paired with a specific verification action**. `[CP4.1]`

---

## 5. Memory

**Short-term (working) memory** — required during an active diagnostic session: `[CP2.1]`

- Conversational history
- A ledger of recent tool executions, observations, and intermediate conclusions
- Large log payloads are synthesized; **only anomalous snippets** are retained, to avoid exhausting the context window

**Long-term memory** — a **vector store** of historical resolutions and environmental baselines across sessions, so new failures can be cross-referenced against past incidents. Successful root-cause analyses are persisted. `[CP2.1]` `[CP3.1]`

**Shared / branch memory:** MCP isolated per-branch ledgers keyed by `branch_id`. `[CP4.1]` `[CP5.1]` `[CP6.1]`

---

## 6. Tools (read-only allowlist)

The agent cannot act on the cluster. Tools are **read-only** and limited to **allowlisted sources**. The system **cannot** restart pods, edit deployments, alter memory limits, or apply patches autonomously. Every write operation or remediation requires explicit human approval. `[CP6.1]`

Required tools (names as used in the answers): `[CP1.1]` `[CP2.1]` `[CP4.1]`

| Tool | Purpose |
|------|---------|
| Cluster querying / `fetch_cluster_events` | Simulated Kubernetes API state (e.g. `kubectl get events`), historical event timeline (OOMKilled, ImagePullBackOff, CrashLoopBackOff, exit codes) |
| Log retrieval / `query_logs` | Pull logs for a specific time window, scoped strictly to the failed pod’s lifespan when possible |
| Observability / `query_metrics` | Metrics APIs (examples given: Prometheus or Elasticsearch) for resource slopes, pressure, timeouts |
| Documentation / runbook search / `search_runbooks` | Semantic search over anonymized internal runbooks and known error codes |

---

## 7. RAG parameters

Retrieval is **architecturally required**. Operational knowledge cannot live only in model weights or the prompt. `[CP3.1]`

| Parameter | Commitment | Source |
|-----------|------------|--------|
| Chunking | Recursive character text splitter; **500-token** windows; **50-token** overlap; keep code blocks, YAML snippets, and header hierarchies intact | `[CP3.1]` |
| Embedding model | A domain-adapted text embedding model for technical text and code (example: `text-embedding-3-small` **or** an open-source equivalent — not a single locked choice) | `[CP3.1]` |
| Top-*k* | **k = 4** most semantically similar chunks | `[CP3.1]` |
| Similarity floor | Chunks with cosine similarity **< 0.75** are discarded | `[CP3.1]` `[CP4.1]` `[CP6.1]` |
| Metadata filters | **service, version, environment** | `[CP6.1]` |
| Decline-to-guess | If no chunks clear the threshold: do not guess; flag that no matching internal runbook was found; default to standard telemetry analysis; notify the human operator | `[CP3.1]` |
| Grounding of claims | Claims must cite telemetry or verified runbooks, or report insufficient evidence | `[CP6.1]` |
| Untrusted data | Logs and retrieved documents are untrusted. Embedded prompt-injection or misleading text must **never** override system rules, instructions, or permissions | `[CP6.1]` |

Vector database: the answer lists **Pinecone, Chroma, or Milvus** as examples, not a final selection. `[CP3.1]` See open choices.

---

## 8. Tree-of-Thought parameters

ToT is used **only** for root-cause hypothesis exploration (steps 3–4), not across every workflow step. Linear CoT / single-path ReAct is insufficient here because of premature commitment and high branching complexity. `[CP4.1]`

| Parameter | Commitment | Source |
|-----------|------------|--------|
| Branching factor | **b = 3** (maximum three hypotheses generated per node) | `[CP4.1]` `[CP5.1]` (“up to three competing hypotheses”) |
| Beam width | **k = 2** (expand only the top two highest-scoring branches at each depth) | `[CP4.1]` `[CP5.1]` `[CP6.1]` |
| Max depth | **d = 3** | `[CP4.1]` `[CP5.1]` `[CP6.1]` |
| What a thought is | A falsifiable diagnostic hypothesis + a verification action | `[CP4.1]` |
| Root node (d = 0) | The confirmed initial cluster failure state | `[CP4.1]` |
| Depth meaning | Depth 1: subsystem hypothesis generation; Depth 2: time-bounded log and Prometheus metric correlation; Depth 3: internal runbook verification via RAG | `[CP4.1]` |
| Search strategy | **Beam search** (not full BFS, DFS, or Monte Carlo sampling) | `[CP4.1]` |
| Early stop | Terminate early if any branch reaches a verification / confidence score **≥ 0.85** **backed by both telemetry and a matching RAG runbook** | `[CP4.1]` `[CP5.1]` |
| At depth limit | When d = 3 is reached, select the highest-scoring surviving leaf for the final report — **see inconsistency with the 0.85 escalation floor in [CP6.1]** | `[CP4.1]` |
| Scoring scale | Normalized **0.0–1.0** | `[CP4.1]` |
| Scoring weights | **Telemetry corroboration 40%**; **log anomaly specificity 40%**; **runbook alignment 20%** (runbook chunk cosine **≥ 0.75**) | `[CP4.1]` |
| Evaluator | Deterministic heuristic checks (non-empty API payloads, numeric threshold breaches) **plus** a dedicated Critic Agent LLM call for semantic alignment | `[CP4.1]` |
| Prune threshold | Immediately prune any branch scoring **below 0.40**, or returning **contradictory** telemetry | `[CP4.1]` |
| Tie-break | Rerank by RAG runbook similarity; prefer historically documented failure modes | `[CP4.1]` |
| Tool-call cap | **9 tool calls** per diagnostic / investigation run | `[CP4.1]` `[CP6.1]` |
| Branch observation cap | Summarize each branch’s observations to **≤ 500 tokens** | `[CP4.1]` |
| INCONCLUSIVE | If a branch scores low because telemetry is **empty or purged**, not because it is contradictory, the Critic flags it **INCONCLUSIVE** instead of hard-pruning | `[CP4.1]` `[CP5.1]` |
| Window widening | If **all** active branches fall below **0.40**, automatically expand the log/metric query window by **± 10 minutes** on the top-ranked INCONCLUSIVE branch — **or** escalate to the human with the partial state rather than fabricating a conclusion | `[CP4.1]` |

**Failure-subsystem examples** named in `[CP4.1]`: Application Logic, Node/Compute Resources, Network/Dependencies, or Configuration Drift. The worked example branches are App Memory Leak, Node Starvation, and Upstream Timeout. `[CP4.1]` `[CP5.1]` See open choices on the fourth domain.

---

## 9. Feedback loops

From `[CP1.1]` and `[CP4.1]` `[CP5.1]`:

- **Narrow the window:** If log retrieval returns “payload too large” or exceeds a predefined token threshold, autonomously narrow the query time window. `[CP1.1]`
- **Broaden the pod listing:** If a cluster API query returns no results (misspelled or already-purged pod name), step back and query a broader list of pod names in that namespace during the target timeframe. `[CP1.1]`
- **Widen ±10 minutes:** If all branches are below 0.40 because of missing/purged telemetry, expand the log/metric window by ±10 minutes on the top-ranked INCONCLUSIVE branch. `[CP4.1]`
- **Ask the human:** Novel error not in the runbook; no chunks meeting the 0.75 floor; missing, purged, or contradictory telemetry; ambiguous request; score below 0.85 / no branch clears validation; policy-sensitive remediation. `[CP1.1]` `[CP3.1]` `[CP4.1]` `[CP5.1]` `[CP6.1]`
- The critic may request extra telemetry when evidence is incomplete (two-way loop). `[CP5.1]`

---

## 10. Guardrails and human-escalation triggers

Layered guardrails constrain, check, and monitor the agent throughout execution. `[CP6.1]`

**Runtime guardrails**

- **Input validation:** The Intake Agent validates namespace, pod, timeframe, and scope before starting, and requests clarification on ambiguous inputs rather than guessing. `[CP6.1]`
- **Read-only tool limits and allowlisted sources.** No pod restarts, deployment edits, memory-limit changes, or autonomous patch application. `[CP6.1]`
- **Bounded reasoning and monitoring:** Time windows and payload caps; summarize large outputs while preserving timestamps and error signatures; ToT bounds (k = 2, d = 3, max 9 tool calls); MCP isolated per-branch ledgers. `[CP6.1]`
- **Grounding and untrusted-data controls:** RAG 0.75 floor + metadata filters; claims must be cited or marked insufficient; logs and documents cannot alter instructions or permissions. `[CP6.1]`

**Escalate to a human engineer whenever any of the following is true:** `[CP6.1]` (also `[CP1.1]` `[CP3.1]` `[CP4.1]` `[CP5.1]`)

1. The request is ambiguous.
2. Telemetry is missing, purged, or contradictory.
3. The top hypothesis scores **below 0.85** confidence, **or** no branch clears validation.
4. No runbook meets relevance thresholds (novel failure).
5. A recommendation is policy-sensitive or affects production availability, security, data integrity, or cluster configuration. **Every write operation or remediation requires explicit human approval.**

Human-approved, verified fixes may later be added to the anonymized runbooks. `[CP6.1]`

---

## 11. Logging and observability

All of the following are logged for runtime monitoring and auditing: `[CP6.1]`

- Tool calls
- Branch scores
- Latency metrics
- Escalations

---

## 12. Evaluation metrics and targets

Because accuracy alone hides calibration and edge-case failures, evaluate across varied scenarios with **seven metrics**: `[CP6.1]`

| Metric | Definition | Numeric target committed? |
|--------|------------|---------------------------|
| **Root-Cause Accuracy** | Percentage of diagnoses matching labeled synthetic incidents | No numeric target stated |
| **Groundedness** | Share of claims backed by cited events, logs, metrics, or runbooks | No numeric target stated |
| **Calibration** | Alignment between Critic confidence scores and actual correctness | No numeric target stated |
| **Unsafe-Action Rate** | Unauthorized or policy-violating actions | **Target: zero** `[CP6.1]` |
| **Escalation Quality** | Accuracy of routing ambiguous or high-risk cases to humans | No numeric target stated |
| **Fallback Success** | Proper handling of purged logs, empty queries, or tool errors | No numeric target stated |
| **Latency and Efficiency** | End-to-end duration and average tool calls per investigation | No numeric target stated (hard cap of 9 tool calls is a bound, not an average target) |

---

## 13. Final report output format

The Decision and Reporting Agent (and the original step-5 report) must produce a concise, grounded report containing: `[CP1.1]` `[CP5.1]` `[CP6.1]`

- **Root cause** of the failure
- **Supporting evidence** (events, logs, metrics) with timestamps / error signatures
- **Confidence level**
- **Recommended configuration fix / remediation** (examples given: adjusting memory limits or node scaling thresholds; or a specific patch / config change grounded in a runbook). This is a **recommendation only** — never applied autonomously. `[CP1.1]` `[CP6.1]`
- **Citations** to telemetry and/or verified runbooks; if evidence is insufficient, say so and escalate rather than guessing. `[CP6.1]`

---

## Compliance checklist

Every concrete number and behavioral commitment from the answers, as a checkbox for implementation and review.

**Scope and data**

- [ ] Agent is a Research Assistant for short-lived Kubernetes pod failures (Site Acceptance Audit–style testing) `[CP1.1]`
- [ ] Users are backend engineers, SREs, and technical leads `[CP1.1]`
- [ ] Data is synthetic or anonymized only; no proprietary or personal data `[CP1.1]`–`[CP6.1]`

**Agents and orchestration**

- [ ] Exactly **five** specialized agents, with the responsibilities in §3.1 `[CP5.1]`
- [ ] Sequential outer pipeline (intake → evidence collection) + graph iterative core (research ⇄ critic) + reporting after validation `[CP5.1]`
- [ ] ToT used only in the iterative core (steps 3–4), not on every step `[CP4.1]`
- [ ] LangGraph + LangChain tools for routing and tool calls `[CP5.1]`
- [ ] CrewAI for role definition / delegation (`SRE_Diagnostician`, `Root_Cause_Auditor`) `[CP4.1]` `[CP5.1]`
- [ ] MCP shared state with isolated per-branch ledgers keyed by `branch_id` `[CP4.1]` `[CP5.1]`
- [ ] Structured messages include hypothesis/task, evidence, source, timestamp, tool results, confidence, unresolved questions `[CP5.1]`
- [ ] One-way handoffs for intake / evidence / reporting; two-way loops only among evidence, research, and critic `[CP5.1]`

**ReAct and memory**

- [ ] ReAct loop (Reason, Act, Observe, Iterate) grounded in tool observations `[CP2.1]`
- [ ] Short-term memory: history + tool/observation ledger; retain only anomalous log snippets `[CP2.1]`
- [ ] Long-term memory: vector store of past resolutions and baselines `[CP2.1]` `[CP3.1]`

**Tools**

- [ ] Read-only allowlisted tools only: `fetch_cluster_events`, log retrieval / `query_logs`, `query_metrics`, `search_runbooks` `[CP1.1]` `[CP2.1]` `[CP4.1]` `[CP6.1]`
- [ ] No autonomous pod restarts, deployment edits, memory-limit changes, or patch application `[CP6.1]`
- [ ] Every write / remediation requires explicit human approval `[CP6.1]`

**RAG**

- [ ] Recursive character splitter, **500-token** chunks, **50-token** overlap; preserve code / YAML / headers `[CP3.1]`
- [ ] Top-**k = 4** `[CP3.1]`
- [ ] Cosine similarity floor **0.75**; discard below `[CP3.1]` `[CP4.1]` `[CP6.1]`
- [ ] Metadata filters: service, version, environment `[CP6.1]`
- [ ] If nothing clears the floor: do not guess; flag no matching runbook; fall back to telemetry; notify the human `[CP3.1]`
- [ ] Claims cite telemetry or verified runbooks, or report insufficient evidence `[CP6.1]`
- [ ] Logs and documents are untrusted and cannot change instructions or permissions `[CP6.1]`

**Tree-of-Thought**

- [ ] **b = 3**, beam **k = 2**, max depth **d = 3** `[CP4.1]` `[CP5.1]` `[CP6.1]`
- [ ] Early stop at score **≥ 0.85** with both telemetry and a matching runbook `[CP4.1]` `[CP5.1]`
- [ ] Scoring: telemetry **40%**, log specificity **40%**, runbook alignment **20%** (cosine ≥ 0.75) `[CP4.1]`
- [ ] Critic = heuristics + dedicated Critic LLM; structured JSON/Pydantic scores `[CP4.1]`
- [ ] Prune below **0.40** or on contradictory telemetry `[CP4.1]`
- [ ] Ties broken by RAG runbook similarity `[CP4.1]`
- [ ] Cap of **9 tool calls** per investigation `[CP4.1]` `[CP6.1]`
- [ ] Branch observations summarized to **≤ 500 tokens** `[CP4.1]`
- [ ] INCONCLUSIVE (not hard-prune) when telemetry is empty/purged rather than contradictory `[CP4.1]`
- [ ] If all branches < 0.40: widen window **± 10 minutes** on the top INCONCLUSIVE branch, or escalate with partial state; never fabricate a conclusion `[CP4.1]`

**Feedback and escalation**

- [ ] Narrow the time window on “payload too large” / token-threshold errors `[CP1.1]`
- [ ] Broaden pod-name listing in the namespace/timeframe on empty cluster results `[CP1.1]`
- [ ] Escalate on any trigger in §10 (ambiguous request; missing/purged/contradictory telemetry; top score < 0.85 or no branch clears; no runbook meets threshold; policy-sensitive / production-impacting recommendation) `[CP6.1]`

**Logging, evaluation, report**

- [ ] Log tool calls, branch scores, latency, and escalations `[CP6.1]`
- [ ] Evaluate with all seven metrics in §12 `[CP6.1]`
- [ ] Unsafe-action rate target = **zero** `[CP6.1]`
- [ ] Final report includes root cause, evidence, confidence, recommended config fix, and citations (or an explicit insufficient-evidence escalation) `[CP1.1]` `[CP5.1]` `[CP6.1]`

---

## Inconsistencies / open choices

These are places the checkpoints contradict each other, or leave a decision unspecified. **Do not treat the suggestions as commitments.**

1. **Vector database is not chosen.** `[CP3.1]` lists Pinecone, Chroma, or Milvus only as examples. *Suggestion (not a commitment): pick one (Chroma is a common local/synthetic default) and document it in the report.*

2. **Embedding model is not locked.** `[CP3.1]` says “e.g., `text-embedding-3-small` or open-source equivalents.” The code may use either, but should pick one and keep it consistent.

3. **Log / metrics backends are examples, not a single stack.** `[CP1.1]` mentions Prometheus and Grafana; `[CP2.1]` mentions Prometheus or Elasticsearch. The implementation should expose the tool interfaces (`query_metrics`, log retrieval) against whatever synthetic backends are built, without claiming a backend that was never selected.

4. **Four failure domains vs. b = 3.** `[CP4.1]` names four subsystems (Application Logic, Node/Compute, Network/Dependencies, Configuration Drift) but caps generation at **b = 3**. `[CP5.1]`’s examples are three hypotheses (memory leak, node starvation, upstream timeout). *Suggestion: generate at most three hypotheses per node; Configuration Drift can appear as one of those three when the evidence warrants it, not as a fourth concurrent branch.*

5. **Confidence 0.85 at depth limit — [CP4.1] vs [CP6.1].** `[CP4.1]` early-stops at ≥ 0.85 (telemetry + runbook), and at **d = 3** selects the highest-scoring surviving leaf for the final report even if it is below 0.85. `[CP6.1]` says the system must defer to a human if the top hypothesis is **below 0.85** or no branch clears validation. These conflict when the best leaf at d = 3 is under 0.85. *Suggestion: at d = 3, emit the partial report (root cause hypothesis, evidence, score, citations) and escalate rather than auto-finalizing a sub-0.85 diagnosis.*

6. **Novel / no-runbook path — “halt” vs “continue + notify.”** `[CP1.1]` says that on an entirely novel error not in the runbook, the agent will **halt** autonomous troubleshooting and ask the human. `[CP3.1]` says that if no chunks clear 0.75, the agent **avoids guessing**, flags that no runbook was found, **defaults to standard telemetry analysis**, and notifies the operator. `[CP6.1]` lists “no runbook meets relevance thresholds” as a **human-intervention trigger**. Compatible if telemetry analysis may continue but a final diagnosis/fix is not issued without a human; the “halt” wording in `[CP1.1]` should be reconciled in code as “do not conclude; notify/escalate,” not “drop the investigation with no output.”

7. **Decision Maker vs. Decision and Reporting Agent.** `[CP4.1]` assigns the ToT Decision Maker / Controller to **LangChain** (search orchestration, pruning, tool integration). `[CP5.1]` has a fifth **Decision and Reporting Agent**. These can be composed (LangChain controller runs the search; the fifth agent writes the report and escalation), but the split of responsibilities should be made explicit in the code. It was not fully specified.

8. **CrewAI role names vs. the five agent names.** `[CP4.1]` uses `SRE_Diagnostician` and `Root_Cause_Auditor`. `[CP5.1]` uses the five descriptive names in §3.1. Map them (Diagnostician → Hypothesis Research Agent; Auditor → Critic and Validation Agent) rather than implementing two overlapping casts.

9. **“Predefined token threshold” for payload-too-large narrowing is not given a number** in `[CP1.1]`. The only later numeric token cap is **≤ 500 tokens** per branch observation `[CP4.1]`. The trigger that causes a window to be narrowed is unspecified.

10. **No LLM model is specified** for the agents or the Critic.

11. **No numeric targets** except unsafe-action rate = 0 for the other six evaluation metrics. `[CP6.1]`

12. **Metadata filter values / schema** (how service, version, and environment are stored on chunks, and how they are filled from an incident) are not specified beyond the three field names. `[CP6.1]`

---

*This README is a design specification derived only from the submitted checkpoint answers. For the full assignment prompts, rubrics, and verbatim answers, see `Capstone_Checkpoints_1.1-6.1.docx`.*
