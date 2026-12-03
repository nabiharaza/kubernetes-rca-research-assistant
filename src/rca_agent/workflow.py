from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from langgraph.graph import END, StateGraph

from .agents import (
    CriticAgent,
    EvidenceCollectionAgent,
    HypothesisResearchAgent,
    IntakeAgent,
    ReportingAgent,
)
from .models import InvestigationReport, InvestigationRequest, InvestigationState
from .retrieval import LocalRetriever, LongTermMemory
from .tools import SyntheticClusterTools

logger = logging.getLogger("rca_agent")


class RCAWorkflow:
    """LangGraph orchestration of the 5-agent hybrid workflow (Checkpoint 5.1):

        intake -> evidence -> research --> critic --(expand)--> critic --(expand)--> ...
                                                 \\-- reporting (selected, max depth, or no inconclusive branch left)

    - Sequential outer pipeline: intake, then evidence collection.
    - Graph-based iterative core: research <-> critic, with a conditional
      edge back through `expand` when a branch is merely INCONCLUSIVE
      (missing, not contradicted, telemetry) -- Checkpoint 4.1's bounded
      beam search (`beam_width=2`, `max_depth=3`).
    - Reporting runs only once the iterative core has a selection or has
      exhausted its depth budget.

    All read-only tool calls are hard-capped at `max_tool_calls`.
    """

    def __init__(
        self,
        data_dir: str | Path | None = None,
        beam_width: int = 2,
        max_depth: int = 3,
        max_tool_calls: int = 9,
        confidence_threshold: float = 0.85,
        memory_dir: str | Path | None = None,
    ):
        root = Path(data_dir or Path(__file__).parents[2] / "data")
        self.beam_width = beam_width
        self.max_depth = max_depth
        self.max_tool_calls = max_tool_calls
        self.confidence_threshold = confidence_threshold

        self.tools = SyntheticClusterTools(root / "incidents.json", max_calls=max_tool_calls)
        self.retriever = LocalRetriever(root / "runbooks.json", similarity_threshold=0.75)
        self.memory = LongTermMemory(memory_dir or Path(__file__).parents[2] / "var" / "memory")

        self.intake = IntakeAgent()
        self.evidence_agent = EvidenceCollectionAgent()
        self.research = HypothesisResearchAgent(self.retriever, memory=self.memory)
        self.critic = CriticAgent()
        self.reporting = ReportingAgent(memory=self.memory)

        self.graph = self._build_graph()

    # -- graph construction -------------------------------------------------

    def _build_graph(self):
        graph = StateGraph(InvestigationState)
        graph.add_node("intake", self._node_intake)
        graph.add_node("evidence", self._node_evidence)
        graph.add_node("research", self._node_research)
        graph.add_node("critic", self._node_critic)
        graph.add_node("expand", self._node_expand)
        graph.add_node("reporting", self._node_reporting)

        graph.set_entry_point("intake")
        graph.add_conditional_edges("intake", self._route_after_intake, {"evidence": "evidence", "reporting": "reporting"})
        graph.add_conditional_edges("evidence", self._route_after_evidence, {"research": "research", "reporting": "reporting"})
        graph.add_edge("research", "critic")
        graph.add_conditional_edges("critic", self._route_after_critic, {"expand": "expand", "reporting": "reporting"})
        graph.add_conditional_edges("expand", self._route_after_expand, {"critic": "critic", "reporting": "reporting"})
        graph.add_edge("reporting", END)
        return graph.compile()

    # -- nodes ---------------------------------------------------------------

    def _node_intake(self, state: InvestigationState) -> InvestigationState:
        incident_id = state.request.incident_id
        try:
            raw_text = self.tools.incidents.get(incident_id, {}).get("request", "")
            state.request = self.intake.run(incident_id, raw_text, self.tools)
        except (KeyError, ValueError) as exc:
            state.error = str(exc)
        return state

    def _node_evidence(self, state: InvestigationState) -> InvestigationState:
        try:
            self.evidence_agent.run(state, self.tools)
        except RuntimeError as exc:
            state.error = str(exc)
        return state

    def _node_research(self, state: InvestigationState) -> InvestigationState:
        state.branches = self.research.run(state, depth=state.depth)
        return state

    def _node_critic(self, state: InvestigationState) -> InvestigationState:
        evaluated = [self.critic.evaluate(branch) for branch in state.branches]
        # Scoring, then ties broken by RAG runbook similarity (Checkpoint 4.1).
        evaluated.sort(key=lambda branch: (branch.score, branch.rag_score), reverse=True)
        beam = evaluated[: self.beam_width]
        beam = [self.critic.attach_rationale(branch) for branch in beam]
        state.branches = beam
        state.depth_reached = state.depth

        top = beam[0] if beam else None
        if top is not None and top.score >= self.confidence_threshold:
            top.status = "selected"
            state.selected_branch_id = top.branch_id
            state.next_step = "reporting"
            return state

        if state.depth >= self.max_depth:
            state.escalation_reason = self._escalation_reason(beam)
            state.next_step = "reporting"
            return state

        expandable_names = [branch.name for branch in beam if branch.status == "inconclusive"]
        if not expandable_names:
            state.escalation_reason = self._escalation_reason(beam)
            state.next_step = "reporting"
            return state

        state.expandable_branch_names = expandable_names
        state.next_step = "expand"
        return state

    def _node_expand(self, state: InvestigationState) -> InvestigationState:
        try:
            expanded_evidence = self.evidence_agent.expand(state, self.tools)
        except RuntimeError as exc:
            state.escalation_reason = str(exc)
            state.next_step = "reporting"
            return state

        state.depth += 1
        state.next_step = None
        expanded_state = InvestigationState(request=state.request, evidence=expanded_evidence)
        fresh_by_name = {branch.name: branch for branch in self.research.run(expanded_state, depth=state.depth)}
        state.branches = [
            fresh_by_name.get(branch.name, branch) if branch.name in state.expandable_branch_names else branch
            for branch in state.branches
        ]
        return state

    def _node_reporting(self, state: InvestigationState) -> InvestigationState:
        if state.error:
            state.report = InvestigationReport(
                incident_id=state.request.incident_id if state.request else "unknown",
                status="escalated",
                summary="Investigation could not start safely.",
                root_cause=None,
                confidence=0.0,
                evidence_citations=[],
                remediation="Clarify the request or review tool permissions and availability.",
                selected_branch_id=None,
                tool_calls=self.tools.call_count,
                depth_reached=0,
                limitations=[state.error],
            )
            return state
        state.report = self.reporting.run(state, confidence_threshold=self.confidence_threshold)
        return state

    # -- routers ---------------------------------------------------------------

    def _route_after_intake(self, state: InvestigationState) -> str:
        return "reporting" if state.error else "evidence"

    def _route_after_evidence(self, state: InvestigationState) -> str:
        return "reporting" if state.error else "research"

    def _route_after_critic(self, state: InvestigationState) -> str:
        return state.next_step or "reporting"

    def _route_after_expand(self, state: InvestigationState) -> str:
        return "reporting" if state.escalation_reason else "critic"

    @staticmethod
    def _escalation_reason(beam: list) -> str:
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

    # -- entry point -----------------------------------------------------------

    def run(self, incident_id: str) -> InvestigationReport:
        self.tools.call_count = 0
        self.tools.call_log.clear()
        started = time.monotonic()
        seed = InvestigationState(request=InvestigationRequest(incident_id=incident_id))
        result = self.graph.invoke(seed, config={"recursion_limit": 50})
        state = InvestigationState.model_validate(result)
        latency_s = time.monotonic() - started
        logger.info(
            "investigation_finished incident_id=%s status=%s tool_calls=%d depth_reached=%d latency_s=%.2f",
            incident_id,
            state.report.status if state.report else "unknown",
            state.tool_calls,
            state.depth_reached,
            latency_s,
        )
        return state.report

    def run_json(self, incident_id: str) -> str:
        report = self.run(incident_id)
        return report.model_dump_json(indent=2)
