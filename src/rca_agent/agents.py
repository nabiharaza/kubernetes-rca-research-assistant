from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from crewai import Agent, Crew, Task

from .llm_provider import get_llm
from .models import (
    AgentMessage,
    Evidence,
    HypothesisBranch,
    HypothesisList,
    InvestigationRequest,
    InvestigationState,
)
from .retrieval import LocalRetriever, LongTermMemory, build_search_runbooks_tool
from .tools import PayloadTooLargeError, SyntheticClusterTools

logger = logging.getLogger("rca_agent")


def _derive_service_name(pod: str | None) -> str | None:
    """Best-effort service name from a pod name (`audit-worker-7f9d` ->
    `audit-worker`), used as the `service` metadata filter on runbook
    search (Checkpoint 6.1)."""
    if not pod:
        return None
    match = re.match(r"^(.*)-[0-9a-f]{3,}$", pod)
    return match.group(1) if match else pod

# Each hypothesis's deterministic fallback wording and the metric names
# whose mere *presence* in the evidence counts as "we have relevant
# telemetry for this" -- used to tell missing evidence apart from evidence
# that contradicts the hypothesis (Checkpoint 4.1's INCONCLUSIVE rule).
HYPOTHESES: dict[str, dict[str, Any]] = {
    "application-memory": {
        "statement": "The application or logging client is accumulating memory.",
        "plan": "Check pending records, client version, and memory growth.",
        "relevant_metrics": {"container_memory_working_set_bytes", "audit_pending_records"},
    },
    "node-starvation": {
        "statement": "The pod was affected by node-level memory pressure.",
        "plan": "Check node pressure and eviction telemetry.",
        "relevant_metrics": {"node_memory_pressure"},
    },
    "upstream-timeout": {
        "statement": "An upstream dependency caused the process to retain work or miss its readiness probe.",
        "plan": "Check dependency latency and timeout errors.",
        "relevant_metrics": {"ledger_request_latency_ms"},
    },
}

MAX_BRANCH_SUMMARY_TOKENS = 500


def _truncate_to_tokens(text: str, max_tokens: int = MAX_BRANCH_SUMMARY_TOKENS) -> str:
    # ~4 chars/token is the same approximation CrewAI itself uses when a
    # model has no native tokenizer -- good enough for a soft cap on each
    # branch's observation summary (Checkpoint 4.1).
    max_chars = max_tokens * 4
    return text if len(text) <= max_chars else text[:max_chars] + " ...[truncated to the branch token budget]"


def _run_crew_task(agent: Agent, description: str, expected_output: str, output_pydantic=None):
    """Runs one CrewAI task and returns its (possibly structured) result, or
    None on any failure -- model unreachable, timeout, bad output. Every
    caller already has a deterministic fallback for None: the LLM layer is
    additive narrative/semantic enrichment, never a dependency for the
    pipeline to produce a diagnosis (Checkpoint 6.1 safety boundary)."""
    try:
        task = Task(
            description=description,
            expected_output=expected_output,
            agent=agent,
            output_pydantic=output_pydantic,
        )
        crew = Crew(agents=[agent], tasks=[task], verbose=False)
        result = crew.kickoff()
        return result.pydantic if output_pydantic else str(result.raw)
    except Exception:
        return None


class IntakeAgent:
    """Checkpoint 5.1 Agent 1: Incident Intake and Planning Agent.

    Validating/extracting parameters is deterministic -- there is no
    judgment call -- so this agent's CrewAI `Agent` identity exists for role
    separation and logging, but the work itself is not delegated to the LLM.
    """

    def __init__(self):
        self.crew_agent = Agent(
            role="Incident Intake and Planning Agent",
            goal="Validate the request and build a structured investigation plan.",
            backstory="A careful SRE on-call lead who asks for clarification rather than guessing at missing parameters.",
            llm=get_llm(),
            allow_delegation=False,
        )

    def run(self, incident_id: str, raw_text: str, tools: SyntheticClusterTools) -> InvestigationRequest:
        if not incident_id or not re.fullmatch(r"[a-z0-9-]+", incident_id):
            raise ValueError("Incident ID is missing or malformed.")
        metadata = tools.get_incident_metadata(incident_id)
        return InvestigationRequest(incident_id=incident_id, raw_text=raw_text, **metadata)


class EvidenceCollectionAgent:
    """Checkpoint 5.1 Agent 2: Evidence Collection Agent.

    Implements both Checkpoint 1.1 feedback loops: narrowing the query
    window on a too-large payload, and broadening the pod listing on an
    empty cluster-events result.
    """

    def __init__(self):
        self.crew_agent = Agent(
            role="Evidence Collection Agent",
            goal="Retrieve events, logs, and metrics for the incident using only read-only tools.",
            backstory="An SRE who only reads telemetry and never mutates the cluster.",
            llm=get_llm(),
            allow_delegation=False,
        )

    def run(self, state: InvestigationState, tools: SyntheticClusterTools) -> None:
        assert state.request is not None
        incident_id = state.request.incident_id
        events = tools.fetch_cluster_events(incident_id)
        unresolved: list[str] = []
        if not events:
            candidates = tools.list_pods_in_namespace(state.request.namespace or "", state.request.timeframe or "")
            unresolved.append(
                f"fetch_cluster_events returned no events for pod '{state.request.pod}'; "
                f"broadened to candidate pods seen in this namespace/timeframe: {candidates}"
            )
        try:
            logs = tools.query_logs(incident_id)
        except PayloadTooLargeError as exc:
            unresolved.append(f"{exc} Narrowed to high-severity log entries only.")
            logs = tools.query_logs(incident_id, narrow=True)
        metrics = tools.query_metrics(incident_id)

        state.evidence = Evidence(events=events, logs=logs, metrics=metrics)
        state.tool_calls = tools.call_count
        state.audit_log.append({"agent": "evidence", "tool_calls": state.tool_calls})
        logger.info("tool_calls incident_id=%s total=%d/%d", incident_id, state.tool_calls, tools.max_calls)
        state.messages.append(
            AgentMessage(
                branch_id=None,
                hypothesis_or_task="evidence_collection",
                supporting_evidence=[_truncate_to_tokens(f"events={events} logs={logs} metrics={metrics}")],
                tool_results={"events": len(events), "logs": len(logs), "metrics": len(metrics)},
                unresolved_questions=unresolved,
            )
        )

    def expand(self, state: InvestigationState, tools: SyntheticClusterTools) -> Evidence:
        """Checkpoint 4.1's query-window-widening fallback for branches
        marked INCONCLUSIVE (missing, not contradicted, telemetry)."""
        assert state.request is not None
        incident_id = state.request.incident_id
        expanded = Evidence(
            events=state.evidence.events,
            logs=tools.query_logs(incident_id, expand=True),
            metrics=tools.query_metrics(incident_id, expand=True),
        )
        state.tool_calls = tools.call_count
        state.audit_log.append({"agent": "evidence", "action": "expand_window_10min", "tool_calls": state.tool_calls})
        logger.info("tool_calls incident_id=%s total=%d/%d action=expand_window_10min", incident_id, state.tool_calls, tools.max_calls)
        state.messages.append(
            AgentMessage(
                branch_id=None,
                hypothesis_or_task="widen_query_window_10min",
                supporting_evidence=[_truncate_to_tokens(f"logs={expanded.logs} metrics={expanded.metrics}")],
                tool_results={"logs": len(expanded.logs), "metrics": len(expanded.metrics)},
            )
        )
        return expanded


class HypothesisResearchAgent:
    """Checkpoint 5.1 Agent 3 / Checkpoint 4.1's "SRE_Diagnostician": the
    Thought Generator. Produces up to 3 mutually exclusive hypotheses (a
    real CrewAI task against the shared LLM; falls back to the deterministic
    catalog on any failure) and grounds each one in the same evidence-only
    RAG query (Checkpoint 3.1).
    """

    def __init__(self, retriever: LocalRetriever, memory: LongTermMemory | None = None):
        self.retriever = retriever
        self.memory = memory
        self.search_runbooks = build_search_runbooks_tool(retriever)
        self.crew_agent = Agent(
            role="SRE_Diagnostician",
            goal="Generate up to three mutually exclusive, falsifiable root-cause hypotheses grounded only in the given evidence.",
            backstory="A senior SRE who never anchors on the first plausible explanation and always proposes competing theories.",
            llm=get_llm(),
            allow_delegation=False,
        )

    @staticmethod
    def _evidence_signature(evidence: Evidence) -> str:
        parts = [f"{item.get('reason', '')} {item.get('message', '')}".strip() for item in evidence.events]
        parts += [f"{item.get('source', '')} {item.get('message', '')}".strip() for item in evidence.logs]
        parts += [item.get("name", "") for item in evidence.metrics]
        return " ".join(p for p in parts if p)

    def _generate_hypotheses(self, signature: str) -> list[dict[str, str]]:
        description = (
            "You are investigating a Kubernetes incident with this evidence summary: "
            f"{_truncate_to_tokens(signature)}\n\n"
            "Generate exactly one hypothesis for each of these three failure domains: "
            "application-memory, node-starvation, upstream-timeout. For each, give a one- or "
            "two-sentence `statement` grounded in the evidence above, and a one-sentence "
            "`verification_plan` describing what telemetry would confirm it."
        )
        result = _run_crew_task(
            self.crew_agent,
            description,
            expected_output="A JSON object with a `hypotheses` array of exactly 3 items.",
            output_pydantic=HypothesisList,
        )
        if result is not None:
            names = {item.name for item in result.hypotheses}
            if names == set(HYPOTHESES):
                return [item.model_dump() for item in result.hypotheses]
        # Deterministic fallback: identical shape, canned wording.
        return [{"name": name, "statement": spec["statement"], "verification_plan": spec["plan"]} for name, spec in HYPOTHESES.items()]

    def run(self, state: InvestigationState, depth: int = 1) -> list[HypothesisBranch]:
        assert state.request is not None
        signature = self._evidence_signature(state.evidence)
        service = _derive_service_name(state.request.pod)
        retrieved = self.search_runbooks.invoke({"query": signature, "service": service, "environment": "general", "k": 4})
        precedents = self.memory.find_similar(signature) if self.memory else []

        branches = []
        for index, item in enumerate(self._generate_hypotheses(signature), start=1):
            name = item["name"]
            notes = (
                [f"Precedent: incident {p['incident_id']} resolved as {p['hypothesis']} (similarity {p['similarity']})" for p in precedents]
                if precedents
                else []
            )
            branch_evidence = Evidence(
                events=list(state.evidence.events),
                logs=list(state.evidence.logs),
                metrics=list(state.evidence.metrics),
            )
            branches.append(
                HypothesisBranch(
                    branch_id=f"branch-{index}-{name}",
                    name=name,
                    statement=item["statement"],
                    verification_plan=item["verification_plan"],
                    depth=depth,
                    retrieved=list(retrieved),
                    evidence=branch_evidence,
                    observation_summary=_truncate_to_tokens(
                        f"events={branch_evidence.events} logs={branch_evidence.logs} metrics={branch_evidence.metrics}"
                    ),
                    notes=notes,
                )
            )
            state.messages.append(
                AgentMessage(
                    branch_id=branches[-1].branch_id,
                    hypothesis_or_task=item["statement"],
                    supporting_evidence=[chunk.document_id for chunk in retrieved],
                    unresolved_questions=[] if retrieved else ["No runbook chunk cleared the 0.75 similarity floor."],
                )
            )
        return branches


class CriticAgent:
    """Checkpoint 5.1 Agent 4 / Checkpoint 4.1's "Root_Cause_Auditor".

    Scoring is always the deterministic heuristic checks below -- never the
    LLM. `attach_rationale` adds a separate, explicitly-labeled "Critic Agent
    LLM call for semantic alignment" (Checkpoint 4.1's Evaluator spec) as a
    human-readable `critic_rationale` string on the branch; it is called
    only for branches that survive into the beam, and it is never allowed to
    change `score`, `status`, or `missing_evidence`.
    """

    def __init__(self):
        self.crew_agent = Agent(
            role="Root_Cause_Auditor",
            goal="Independently judge whether the evidence semantically supports a hypothesis, without ever softening a deterministic score.",
            backstory="A skeptical SRE reviewer whose only job is to catch confirmation bias in someone else's hypothesis.",
            llm=get_llm(),
            allow_delegation=False,
        )

    def evaluate(self, branch: HypothesisBranch) -> HypothesisBranch:
        spec = HYPOTHESES[branch.name]
        metric_names = {item.get("name") for item in branch.evidence.metrics}
        has_relevant_telemetry = bool(metric_names & spec["relevant_metrics"])

        log_text = str(branch.evidence.logs).lower()
        metric_text = str(branch.evidence.metrics).lower()

        if branch.name == "application-memory":
            telemetry = 1.0 if "memory" in metric_text and "pending" in metric_text else 0.0
            logs = 1.0 if "retained" in log_text or "flush" in log_text else 0.0
        elif branch.name == "node-starvation":
            telemetry = 1.0 if any(
                item.get("name") == "node_memory_pressure" and item.get("value", 0) > 0
                for item in branch.evidence.metrics
            ) else 0.0
            logs = 1.0 if "pressure" in log_text or "evict" in log_text else 0.0
        else:
            telemetry = 1.0 if "latency" in metric_text and ("timeout" in log_text or "timed out" in log_text) else 0.0
            logs = 1.0 if "timeout" in log_text or "timed out" in log_text or "ledger" in log_text else 0.0

        rag = branch.retrieved[0].score if branch.retrieved else 0.0
        score = round(0.4 * telemetry + 0.4 * logs + 0.2 * rag, 3)
        branch = branch.model_copy(update={"telemetry_score": telemetry, "log_score": logs, "rag_score": rag, "score": score})

        if score >= 0.4:
            evaluated = branch.model_copy(update={"status": "supported", "missing_evidence": False})
        elif not has_relevant_telemetry:
            evaluated = branch.model_copy(
                update={
                    "status": "inconclusive",
                    "missing_evidence": True,
                    "notes": branch.notes + ["Relevant telemetry was not present in this query window."],
                }
            )
        else:
            evaluated = branch.model_copy(
                update={
                    "status": "pruned",
                    "missing_evidence": False,
                    "notes": branch.notes + ["Evidence contradicts or does not support this hypothesis."],
                }
            )
        logger.info(
            "branch_score branch_id=%s name=%s telemetry=%.1f logs=%.1f rag=%.3f score=%.3f status=%s",
            evaluated.branch_id, evaluated.name, telemetry, logs, rag, score, evaluated.status,
        )
        return evaluated

    def attach_rationale(self, branch: HypothesisBranch) -> HypothesisBranch:
        description = (
            f"Hypothesis: {branch.statement}\n"
            f"Deterministic score so far: telemetry={branch.telemetry_score}, logs={branch.log_score}, "
            f"rag={branch.rag_score}, combined={branch.score}, status={branch.status}.\n"
            f"Evidence (truncated): {_truncate_to_tokens(str(branch.evidence.logs) + str(branch.evidence.metrics))}\n\n"
            "In 1-2 sentences, judge whether the evidence is semantically consistent with this "
            "hypothesis. Do not propose a different score; just explain your agreement or disagreement."
        )
        rationale = _run_crew_task(
            self.crew_agent,
            description,
            expected_output="1-2 sentences of semantic-alignment commentary.",
        )
        return branch.model_copy(update={"critic_rationale": rationale})


@dataclass
class ReportingResult:
    report: Any
    escalation_reason: str | None


class ReportingAgent:
    """Checkpoint 5.1 Agent 5: Decision and Reporting Agent. Only ever
    phrases content that was already deterministically selected and cited;
    on escalation it uses fixed, deterministic wording so a hallucinated
    narrative can never substitute for "insufficient evidence"."""

    def __init__(self, memory: LongTermMemory | None = None):
        self.memory = memory
        self.crew_agent = Agent(
            role="Decision and Reporting Agent",
            goal="Write a concise, strictly evidence-grounded incident report, or escalate rather than guess.",
            backstory="A technical writer embedded with the SRE team who never states a claim without a citation.",
            llm=get_llm(),
            allow_delegation=False,
        )

    def run(self, state: InvestigationState, confidence_threshold: float = 0.85):
        from .models import InvestigationReport

        selected = next((b for b in state.branches if b.status == "selected"), None)
        if selected is None:
            state.escalated = True
            if not state.escalation_reason:
                state.escalation_reason = "No hypothesis met the confidence threshold with sufficient evidence."
            logger.warning(
                "escalation incident_id=%s reason=%s depth_reached=%d tool_calls=%d",
                state.request.incident_id, state.escalation_reason, state.depth_reached, state.tool_calls,
            )
            return InvestigationReport(
                incident_id=state.request.incident_id,
                status="escalated",
                summary="Investigation requires human review because the available evidence is insufficient.",
                root_cause=None,
                confidence=max((b.score for b in state.branches), default=0.0),
                evidence_citations=[],
                remediation="Do not apply an automated change. Review the captured evidence and collect additional telemetry.",
                selected_branch_id=None,
                tool_calls=state.tool_calls,
                depth_reached=state.depth_reached,
                limitations=[state.escalation_reason],
            )

        citations = []
        if selected.evidence.events:
            citations.append(f"event:{selected.evidence.events[0].get('timestamp', 'unknown')}")
        if selected.evidence.logs:
            citations.extend(f"log:{item.get('timestamp', 'unknown')}" for item in selected.evidence.logs[-2:])
        if selected.evidence.metrics:
            citations.append(f"metric:{selected.evidence.metrics[0].get('name', 'unknown')}")
        citations.extend(f"runbook:{chunk.document_id}" for chunk in selected.retrieved[:1])

        remediation = selected.retrieved[0].text if selected.retrieved else "Human review is required before remediation."
        evidence_summary = " ".join(citations)

        description = (
            f"Root cause: {selected.statement}\n"
            f"Confidence: {selected.score}\n"
            f"Citations: {evidence_summary}\n"
            f"Remediation guidance: {remediation}\n\n"
            "Write a 2-sentence incident summary for an SRE using ONLY the facts above. "
            "Do not invent evidence, a different root cause, or a remediation not listed above."
        )
        summary = _run_crew_task(self.crew_agent, description, expected_output="A 2-sentence summary.")
        if summary is None:
            summary = f"Most supported cause: {selected.statement}"

        if self.memory is not None:
            self.memory.record_resolution(
                incident_id=state.request.incident_id,
                evidence_signature=HypothesisResearchAgent._evidence_signature(state.evidence),
                hypothesis_name=selected.name,
                statement=selected.statement,
                confidence=selected.score,
                citations=citations,
            )

        logger.info(
            "report_complete incident_id=%s root_cause=%s confidence=%.3f depth_reached=%d tool_calls=%d",
            state.request.incident_id, selected.name, selected.score, state.depth_reached, state.tool_calls,
        )
        return InvestigationReport(
            incident_id=state.request.incident_id,
            status="complete",
            summary=summary,
            root_cause=selected.name,
            confidence=selected.score,
            evidence_citations=citations,
            remediation=remediation,
            selected_branch_id=selected.branch_id,
            tool_calls=state.tool_calls,
            depth_reached=state.depth_reached,
            limitations=["Recommendation only; requires explicit human approval before any write operation."],
        )
