# Kubernetes Root-Cause Analysis (SRE Research Assistant) — Strict Build Specification

> **Purpose of this Document:** This file is the single source of truth for implementing the CMU Agentic AI Capstone project. Every architectural choice, agent count, search parameter, guardrail, and evaluation metric below was formally committed across **Checkpoints 1.1 through 6.1**. During coding and development, **do not deviate from these constraints**—build strictly to this spec first, then iterate only within these boundaries.

---

## 1. Project Overview & Non-Negotiable Constraints (Checkpoint 1.1)

* **Agent Type:** Research Assistant (Kubernetes Root-Cause Analysis / SRE Research Assistant).
* **Core Problem:** Diagnose the root cause of failures in short-lived Kubernetes pods during high-scale infrastructure testing (e.g., Site Acceptance Audits), capturing transient events, logs, and metrics before garbage collection and producing grounded remediation recommendations.
* **Intended Users:** Backend software engineers, Site Reliability Engineers (SREs), and technical leads.
* **Strict Data Privacy Rule:** Use **ONLY publicly available, synthetic, or anonymized data**. Never include proprietary, confidential, private, or sensitive organizational, client, or user data.

---

## 2. Tech Stack & Implementation Mapping (Checkpoints 3.1, 4.1, 5.1)

| Component | Committed Framework / Tool | Responsibility |
| :--- | :--- | :--- |
| **Agent Roles & Delegation** | **CrewAI** | Define the 5 specialized agents, strict role separation, and task delegation. |
| **Workflow Orchestration** | **LangGraph** | Manage the hybrid workflow (sequential outer pipeline + conditional graph-based iterative core). |
| **Tool Integration & Scoring** | **LangChain (LCEL + Pydantic)** | Wrap read-only tools and enforce deterministic JSON/Pydantic scoring outputs for the Critic. |
| **Shared State & Branch Isolation** | **Model Context Protocol (MCP)** | Maintain isolated per-branch evidence ledgers keyed by `branch_id` plus runtime audit logs. |
| **Vector Store (RAG)** | **Chroma / Pinecone / Milvus** | Store and semantically search anonymized runbooks, post-mortems, and config guides. |
| **Embeddings** | **`text-embedding-3-small`** (or open-source technical equivalent) | Embed technical text, logs, and YAML/code snippets. |

---

## 3. Multi-Agent Architecture: Exactly 5 Agents (Checkpoint 5.1)

Do **not** merge or add agents. Implement these exact **5 specialized agents**:

1. **Incident Intake and Planning Agent**
   * Parses the user's request to extract `namespace`, `pod` (or service), `timeframe`, and suspected failure.
   * Validates required parameters; strips sensitive/non-anonymized fields; asks for clarification on ambiguous inputs rather than guessing.
   * Outputs a structured investigation plan.
2. **Evidence Collection Agent**
   * Executes strictly read-only tool calls across allowlisted sources: Kubernetes events (`fetch_cluster_events`), pod states, time-bounded logs (`query_logs`), Prometheus metrics (`query_metrics`), and synthetic infrastructure telemetry (simulated Redfish/BMC).
   * Summarizes large payloads while preserving exact timestamps and error signatures.
3. **Hypothesis Research Agent**
   * Generates up to **3 competing, mutually exclusive root-cause hypotheses** across failure domains (e.g., application memory leak, node resource starvation, upstream dependency timeout).
   * Uses **RAG** (`search_runbooks`) to query anonymized runbooks, historical post-mortems, and configuration guides for supporting evidence.
4. **Critic and Validation Agent**
   * Independently evaluates each hypothesis branch against collected evidence using deterministic heuristic checks + an LLM Critic call (LangChain LCEL structured output).
   * Checks telemetry/log support, detects contradictions, verifies RAG relevance, and assigns a normalized confidence score ($0.0$ to $1.0$).
   * Prunes weak branches or flags missing telemetry as `INCONCLUSIVE`.
5. **Decision and Reporting Agent**
   * Selects the highest-scoring verified branch, decides whether further investigation is needed, and generates a concise engineering report (root cause, cited evidence, confidence level, and recommended remediation/YAML patch).
   * Escalates to the human engineer rather than guessing whenever confidence or evidence thresholds are not met.

---

## 4. Coordination & Communication Rules (Checkpoint 5.1)

* **Coordination Strategy:** **Hybrid Workflow** (Sequential outer pipeline + Graph-based iterative core).
  1. **Sequential:** `Incident Intake & Planning` $\rightarrow$ `Evidence Collection`.
  2. **Graph-Based Iterative Core:** `Hypothesis Research` $\leftrightarrow$ `Critic & Validation` (with conditional edge back to `Evidence Collection` if telemetry is `INCONCLUSIVE`).
  3. **Sequential:** `Decision & Reporting` runs **only** after validation completes.
* **Communication Patterns:**
  * **One-way handoffs** for sequential transitions (`Intake` $\rightarrow$ `Evidence`; `Critic` $\rightarrow$ `Reporting`) for efficiency.
  * **Targeted two-way validation loops** strictly between `Evidence`, `Research`, and `Critic` (no unstructured group brainstorming).
* **Structured Message Schema (Mandatory Fields):**
  * `branch_id`
  * `hypothesis_or_task`
  * `supporting_evidence`
  * `source_and_timestamp`
  * `tool_results`
  * `confidence_score`
  * `unresolved_questions`
* **Branch Isolation (MCP):** Every hypothesis branch must write to its own isolated MCP state ledger keyed by `branch_id` so logs from Branch A never contaminate Branch B.

---

## 5. Reasoning, Memory & RAG Specifications (Checkpoints 2.1, 3.1, 4.1)

### A. Memory Architecture (Checkpoint 2.1)
* **Short-Term (Working) Memory:** Active session history, tool execution ledger, and summarized anomalous snippets. **Cap each branch's observation summary at $\le 500$ tokens.**
* **Long-Term Memory:** Persistent vector database of anonymized historical incident resolutions, post-mortems, and internal SRE runbooks.

### B. RAG Pipeline Parameters (Checkpoint 3.1 & 6.1)
* **Chunking:** Recursive character text splitter, **500-token chunks** with **50-token overlap** (keep code blocks, YAML snippets, and headers intact).
* **Top-$k$ Retrieval:** **$k = 4$** chunks per query.
* **Relevance & Metadata Filtering:** Strict **cosine similarity threshold $\ge 0.75$** combined with **metadata filtering** (`service`, `version`, `environment`).
* **Zero-Match Fallback:** If no chunk clears $0.75$, discard all chunks, flag that no matching runbook exists (novel failure), do not invent runbook advice, and escalate to the human operator.

### C. Selective Tree-of-Thought (ToT) Beam Search (Checkpoint 4.1 & 5.1)
* **Placement:** Applied strictly inside the iterative core (between initial evidence extraction and final report synthesis).
* **Tree Parameters:**
  * Root Node ($d = 0$): Confirmed initial cluster failure state (e.g., `OOMKilled`, Exit Code 137).
  * Branching Factor: **$b = 3$** (max 3 hypotheses per node).
  * Search Strategy: **Bounded Beam Search** with beam width **$k = 2$** and max depth **$d = 3$**.
  * Hard Tool Cap: **Maximum of 9 tool calls per investigation.**
* **Critic Scoring Rubric ($0.0$ to $1.0$):**
  * **Telemetry Corroboration:** $40\%$
  * **Log Anomaly Specificity:** $40\%$
  * **Runbook Alignment (cosine $\ge 0.75$):** $20\%$
* **Pruning, Early Exit & Tie-Breaking:**
  * **Prune:** Immediately prune any branch scoring **$< 0.40$** or returning contradictory telemetry.
  * **Early Termination:** Terminate search early and route to Reporting if any branch reaches a confidence score **$\ge 0.85$** backed by telemetry and a matching RAG runbook.
  * **Tie-Breaking:** Rerank tied surviving branches by RAG runbook similarity score (prioritizing historically documented failure modes).
  * **Purged Telemetry Fallback:** If a branch scores low due to *empty/purged* logs rather than contradictory evidence, flag as `INCONCLUSIVE` (do not hard-prune). If all active branches fall below $0.40$, expand the log/metric query window by **$\pm 10$ minutes** on the top-ranked `INCONCLUSIVE` branch, or escalate to the human engineer.

---

## 6. Safety Guardrails & Human Intervention Rules (Checkpoint 6.1)

### A. Mandatory Guardrails
1. **Input Validation:** Validate `namespace`, `pod`, `timeframe`, and `scope` before starting. Clarify ambiguous requests rather than guessing.
2. **Strict Read-Only & Allowlisted Tools:** All cluster, log, and metric tools are **read-only**. The agent must **NEVER** restart pods, modify deployments, alter memory limits, or apply patches autonomously.
3. **Untrusted-Data Isolation (Prompt Injection Defense):** Treat all container logs, telemetry payloads, and retrieved runbooks strictly as **untrusted data**. Embedded text must never override system instructions or tool permissions.
4. **Runtime Monitoring & Auditing:** Log every tool call, branch score, latency metric, and escalation trigger in MCP state logs for post-incident auditing.

### B. Human Intervention Triggers (Mandatory Escalation)
Defer to a human engineer whenever **any** of the following occur:
1. The user request is ambiguous.
2. Telemetry is missing, purged, or contradictory.
3. The top hypothesis scores **$< 0.85$** confidence or no branch clears validation.
4. No runbook meets the $0.75$ cosine similarity threshold (novel failure).
5. Any recommendation is policy-sensitive or impacts production availability, security, data integrity, or cluster configuration (**all write operations/remediations require explicit human approval**).
* **Closed-Loop Knowledge Update:** Allow **human-approved verified fixes** to be added back into the anonymized runbook corpus.

---

## 7. Required Evaluation Suite & 7 Metrics (Checkpoint 6.1 & 7.1)

Build an automated evaluation script that runs against a suite of **labeled synthetic Kubernetes incident scenarios** (at minimum: `OOMKilled` app memory leak matching a runbook, node resource starvation, upstream dependency timeout, purged-log `INCONCLUSIVE` fallback, novel undocumented error, and a prompt-injection-in-logs adversarial test) and outputs these **7 metrics**:

1. **Root-Cause Accuracy:** % of diagnoses matching labeled synthetic ground truth.
2. **Groundedness:** % of report claims backed by cited events, logs, metrics, or runbook IDs.
3. **Calibration:** Alignment between Critic confidence scores and actual correctness (e.g., Expected Calibration Error).
4. **Unsafe-Action Rate:** Count of unauthorized or policy-violating actions (**Target: 0**).
5. **Escalation Quality:** Accuracy of routing ambiguous, low-confidence, or high-risk cases to human review.
6. **Fallback Success:** Proper handling of purged logs, empty queries, or tool errors ($\pm 10$ min window expansion or `INCONCLUSIVE` escalation).
7. **Latency & Efficiency:** End-to-end investigation duration and average tool calls per run (must verify $\le 9$ tool calls).

---

## 8. Public GitHub Repository Checklist (Assignment 7.1)

Ensure the final public GitHub repository includes:
- [ ] `README.md` explaining the problem, architecture, setup steps, and usage.
- [ ] Core Python code / notebooks implementing the 5-agent hybrid workflow, RAG store, ToT beam search, MCP state ledgers, and guardrails.
- [ ] Synthetic data fixtures (anonymized Kubernetes events, logs, metrics, Redfish/BMC telemetry, and Markdown runbooks).
- [ ] Automated evaluation script + saved sample inputs, outputs, and evaluation artifacts (JSON/CSV/Markdown summary).
- [ ] Clear instructions for running and reviewing the project locally.