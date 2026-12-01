from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from .llm_provider import LLMProvider, NullProvider
from .models import (
    Evidence,
    HypothesisBranch,
    InvestigationRequest,
    InvestigationState,
)
from .retrieval import LocalRetriever, tokenize
from .tools import SyntheticClusterTools


# Dropped before building a retrieval query: generic Kubernetes/log noise
# (beyond retrieval.STOPWORDS's generic English function words) that appears
# across almost every incident and would otherwise dilute the lexical
# similarity signal for a small runbook corpus (see Checkpoint 3.1's
# retrieval-design rationale).
QUERY_STOPWORDS = {"container", "terminated", "restarted", "process", "kubelet"}


class IntakeAgent:
    """Validates the request and pulls incident metadata before any evidence tool runs."""

    def run(self, incident_id: str, raw_text: str, tools: SyntheticClusterTools) -> InvestigationRequest:
        if not incident_id or not re.fullmatch(r"[a-z0-9-]+", incident_id):
            raise ValueError("Incident ID is missing or malformed.")
        metadata = tools.get_incident_metadata(incident_id)
        return InvestigationRequest(incident_id=incident_id, raw_text=raw_text, **metadata)


class EvidenceCollectionAgent:
    """Pulls the first, narrow evidence window via the read-only cluster tools."""

    def run(self, state: InvestigationState, tools: SyntheticClusterTools) -> None:
        assert state.request is not None
        incident_id = state.request.incident_id
        state.evidence = Evidence(
            events=tools.fetch_cluster_events(incident_id),
            logs=tools.query_logs(incident_id),
            metrics=tools.query_metrics(incident_id),
        )
        state.tool_calls = tools.call_count
        state.audit_log.append({"agent": "evidence", "tool_calls": state.tool_calls})

    def expand(self, state: InvestigationState, tools: SyntheticClusterTools) -> Evidence:
        """Widens the query window once, shared by every INCONCLUSIVE branch.

        Mirrors Checkpoint 4.1's fallback rule: when evidence is merely
        missing (not contradictory), re-query a wider time window before
        escalating to a human.
        """
        assert state.request is not None
        incident_id = state.request.incident_id
        expanded = Evidence(
            events=state.evidence.events,
            logs=tools.query_logs(incident_id, expand=True),
            metrics=tools.query_metrics(incident_id, expand=True),
        )
        state.tool_calls = tools.call_count
        state.audit_log.append({"agent": "evidence", "action": "expand_window", "tool_calls": state.tool_calls})
        return expanded


# Each hypothesis is defined by a name, a human-readable statement, a
# verification plan, and the metric names whose mere *presence* in the
# evidence counts as "we have relevant telemetry for this" -- used to tell
# missing evidence apart from evidence that contradicts the hypothesis.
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


class HypothesisResearchAgent:
    """Generates up to three competing hypotheses and grounds each in the RAG store.

    The retrieval query is built purely from the incident's own evidence text
    (events, logs, metric names) -- never from a canned per-hypothesis
    string -- so a different incident with different evidence genuinely
    retrieves (or fails to retrieve) different runbook chunks. The same
    evidence-grounded query is shared across every hypothesis at this depth;
    whether a retrieved chunk actually counts *for* a given hypothesis is
    still gated by CriticAgent's independent telemetry/log checks, so a
    coincidental lexical match can add at most 0.2 to a branch's score and
    can never by itself push an unsupported hypothesis past the 0.4 "pruned"
    floor (see CriticAgent.evaluate).
    """

    def __init__(self, retriever: LocalRetriever, llm: LLMProvider | None = None):
        self.retriever = retriever
        self.llm = llm or NullProvider()

    @staticmethod
    def _evidence_signature(evidence: Evidence) -> str:
        parts = [item.get("reason", "") + " " + item.get("message", "") for item in evidence.events]
        parts += [item.get("message", "") for item in evidence.logs]
        parts += [item.get("name", "") for item in evidence.metrics]
        raw = " ".join(p for p in parts if p)
        seen: list[str] = []
        for token in tokenize(raw):
            if token not in QUERY_STOPWORDS and token not in seen:
                seen.append(token)
        return " ".join(seen)

    def _order_by_signal(self, evidence: Evidence) -> list[str]:
        event_text = " ".join(item.get("reason", "") + " " + item.get("message", "") for item in evidence.events).lower()
        log_text = " ".join(item.get("message", "") for item in evidence.logs).lower()
        if "oom" in event_text or "memory" in log_text:
            return ["application-memory", "node-starvation", "upstream-timeout"]
        if "timeout" in log_text or "timed out" in log_text or "probefailed" in event_text:
            return ["upstream-timeout", "application-memory", "node-starvation"]
        return ["node-starvation", "application-memory", "upstream-timeout"]

    def run(self, state: InvestigationState, depth: int = 1) -> list[HypothesisBranch]:
        assert state.request is not None
        signature = self._evidence_signature(state.evidence)
        retrieved = self.retriever.search(signature, k=4)
        branches = []
        for index, name in enumerate(self._order_by_signal(state.evidence), start=1):
            spec = HYPOTHESES[name]
            try:
                statement = self.llm.phrase_hypothesis(name, signature) or spec["statement"]
            except Exception:
                # Narrative enrichment is best-effort; any provider failure
                # must fall back to the deterministic wording, never crash
                # the investigation.
                statement = spec["statement"]
            branches.append(
                HypothesisBranch(
                    branch_id=f"branch-{index}-{name}",
                    name=name,
                    statement=statement,
                    verification_plan=spec["plan"],
                    depth=depth,
                    retrieved=list(retrieved),
                    evidence=Evidence(
                        events=list(state.evidence.events),
                        logs=list(state.evidence.logs),
                        metrics=list(state.evidence.metrics),
                    ),
                )
            )
        return branches


class CriticAgent:
    """Independently scores and prunes each branch; never generates hypotheses itself."""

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
        scored = replace(branch, telemetry_score=telemetry, log_score=logs, rag_score=rag, score=score)

        if score >= 0.4:
            return replace(scored, status="supported", missing_evidence=False)
        if not has_relevant_telemetry:
            # The telemetry this hypothesis depends on was never fetched in
            # this window -- missing, not contradicted. Worth widening the
            # window rather than discarding the branch outright.
            return replace(
                scored,
                status="inconclusive",
                missing_evidence=True,
                notes=["Relevant telemetry was not present in this query window."],
            )
        return replace(scored, status="pruned", missing_evidence=False, notes=["Evidence contradicts or does not support this hypothesis."])


class ReportingAgent:
    def run(self, state: InvestigationState, confidence_threshold: float = 0.85, llm: LLMProvider | None = None):
        from .models import InvestigationReport

        llm = llm or NullProvider()
        selected = next((b for b in state.branches if b.status == "selected"), None)
        if selected is None:
            state.escalated = True
            if not state.escalation_reason:
                state.escalation_reason = "No hypothesis met the confidence threshold with sufficient evidence."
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
        try:
            summary = llm.phrase_summary(selected.name, evidence_summary, remediation) or f"Most supported cause: {selected.statement}"
        except Exception:
            summary = f"Most supported cause: {selected.statement}"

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
            limitations=["Synthetic, read-only data; recommendations require human approval."],
        )
