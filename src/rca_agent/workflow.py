from __future__ import annotations

import json
from pathlib import Path

from .agents import (
    CriticAgent,
    EvidenceCollectionAgent,
    HypothesisResearchAgent,
    IntakeAgent,
    ReportingAgent,
)
from .llm_provider import LLMProvider, get_llm_provider
from .models import InvestigationReport, InvestigationState
from .retrieval import LocalRetriever
from .tools import SyntheticClusterTools


class RCAWorkflow:
    """Bounded multi-agent orchestration for synthetic Kubernetes incidents.

    Coordination strategy: a sequential intake -> evidence pass, then a
    beam-search hypothesis loop (width `beam_width`, depth limit `max_depth`)
    that only widens the query window for branches marked INCONCLUSIVE
    (missing telemetry), never for ones that were actively contradicted. The
    loop exits early once a branch clears `confidence_threshold`, and the
    whole run is hard-capped at `max_tool_calls` read-only tool calls.
    """

    def __init__(
        self,
        data_dir: str | Path | None = None,
        beam_width: int = 2,
        max_depth: int = 3,
        max_tool_calls: int = 9,
        confidence_threshold: float = 0.85,
        llm_provider: LLMProvider | None = None,
    ):
        root = Path(data_dir or Path(__file__).parents[2] / "data")
        self.beam_width = beam_width
        self.max_depth = max_depth
        self.max_tool_calls = max_tool_calls
        self.confidence_threshold = confidence_threshold
        self.tools = SyntheticClusterTools(root / "incidents.json", max_calls=max_tool_calls)
        # Checkpoint 3.1 specified a 0.75 cosine-similarity gate for a
        # production embedding retriever. This deterministic lexical
        # stand-in (see LocalRetriever) is a cruder signal, so its gate is
        # empirically recalibrated to 0.60 -- documented in README/final
        # report as a known limitation versus a real embedding model.
        self.retriever = LocalRetriever(root / "runbooks.json", similarity_threshold=0.60)
        self.llm = llm_provider or get_llm_provider()
        self.intake = IntakeAgent()
        self.evidence = EvidenceCollectionAgent()
        self.research = HypothesisResearchAgent(self.retriever, llm=self.llm)
        self.critic = CriticAgent()
        self.reporting = ReportingAgent()

    @staticmethod
    def _escalation_reason(beam) -> str:
        if not beam:
            return "No hypotheses could be generated for this request."
        if all(branch.status == "pruned" for branch in beam):
            return "All candidate hypotheses were contradicted by the collected evidence."
        if any(branch.status == "supported" for branch in beam):
            return "The best-supported hypothesis did not reach the required confidence threshold."
        return (
            "No hypothesis reached the confidence threshold even after widening the query window; "
            "this may be a novel failure mode not covered by any runbook."
        )

    def _escalate_at_intake(self, incident_id: str, exc: Exception) -> InvestigationReport:
        return InvestigationReport(
            incident_id=incident_id,
            status="escalated",
            summary="Investigation could not start safely.",
            root_cause=None,
            confidence=0.0,
            evidence_citations=[],
            remediation="Clarify the request or review tool permissions and availability.",
            selected_branch_id=None,
            tool_calls=self.tools.call_count,
            depth_reached=0,
            limitations=[str(exc)],
        )

    def run(self, incident_id: str) -> InvestigationReport:
        self.tools.call_count = 0
        self.tools.call_log.clear()
        state = InvestigationState()
        try:
            state.request = self.intake.run(
                incident_id,
                self.tools.incidents[incident_id].get("request", ""),
                self.tools,
            )
            self.evidence.run(state, self.tools)
        except (KeyError, ValueError, RuntimeError) as exc:
            state.escalated = True
            state.escalation_reason = str(exc)
            return self._escalate_at_intake(incident_id, exc)

        depth = 1
        branches = self.research.run(state, depth=depth)

        while True:
            evaluated = [self.critic.evaluate(branch) for branch in branches]
            evaluated.sort(key=lambda branch: branch.score, reverse=True)
            beam = evaluated[: self.beam_width]
            state.branches = beam
            state.depth_reached = depth

            top = beam[0] if beam else None
            if top is not None and top.score >= self.confidence_threshold:
                top.status = "selected"
                state.selected_branch_id = top.branch_id
                break

            if depth >= self.max_depth:
                state.escalation_reason = self._escalation_reason(beam)
                break

            expandable_names = {branch.name for branch in beam if branch.status == "inconclusive"}
            if not expandable_names:
                state.escalation_reason = self._escalation_reason(beam)
                break

            try:
                expanded_evidence = self.evidence.expand(state, self.tools)
            except RuntimeError as exc:
                state.escalation_reason = str(exc)
                break

            depth += 1
            expanded_state = InvestigationState(request=state.request, evidence=expanded_evidence)
            fresh_by_name = {branch.name: branch for branch in self.research.run(expanded_state, depth=depth)}
            branches = [fresh_by_name.get(branch.name, branch) for branch in beam]

        return self.reporting.run(state, confidence_threshold=self.confidence_threshold, llm=self.llm)

    def run_json(self, incident_id: str) -> str:
        report = self.run(incident_id)
        return json.dumps(report.__dict__, indent=2)
