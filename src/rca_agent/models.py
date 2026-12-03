from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

Status = Literal["supported", "pruned", "inconclusive", "selected"]


class InvestigationRequest(BaseModel):
    incident_id: str
    namespace: str | None = None
    pod: str | None = None
    timeframe: str | None = None
    raw_text: str = ""


class Evidence(BaseModel):
    events: list[dict[str, Any]] = Field(default_factory=list)
    logs: list[dict[str, Any]] = Field(default_factory=list)
    metrics: list[dict[str, Any]] = Field(default_factory=list)


class RetrievedChunk(BaseModel):
    document_id: str
    title: str
    text: str
    score: float
    metadata: dict[str, Any] = Field(default_factory=dict)


class CriticScore(BaseModel):
    """Deterministic JSON/Pydantic scoring output of the Critic and Validation Agent.

    `rationale` is the only LLM-influenced field: it records the Critic
    Agent LLM call's semantic-alignment judgment for human review, but it
    never changes `score`, `status`, or `missing_evidence`, which are always
    computed by the deterministic heuristic checks (Checkpoint 6.1).
    """

    telemetry_score: float = 0.0
    log_score: float = 0.0
    rag_score: float = 0.0
    score: float = 0.0
    status: Status = "inconclusive"
    missing_evidence: bool = False
    notes: list[str] = Field(default_factory=list)
    rationale: str | None = None


class HypothesisBranch(BaseModel):
    """One node of the bounded hypothesis tree.

    Each branch owns its own `evidence`/`retrieved` copy (the in-process
    stand-in for an MCP-keyed branch ledger) so that widening the query
    window for one hypothesis can never leak into, or get confused with,
    another hypothesis's evidence. Branches are isolated and merged across
    an expansion by hypothesis `name`, not `branch_id`: `branch_id` embeds
    the generation index (`branch-{index}-{name}`), which is only stable
    when the deterministic hypothesis catalog is used -- the LLM path may
    return the same three hypotheses in a different order on a later call,
    so `name` (one of the three fixed failure domains) is the only key
    that is guaranteed stable across the initial generation and an
    `expand` re-generation.
    """

    branch_id: str
    name: str
    statement: str
    verification_plan: str
    depth: int = 1
    evidence: Evidence = Field(default_factory=Evidence)
    retrieved: list[RetrievedChunk] = Field(default_factory=list)
    observation_summary: str = ""
    telemetry_score: float = 0.0
    log_score: float = 0.0
    rag_score: float = 0.0
    score: float = 0.0
    status: Status = "inconclusive"
    missing_evidence: bool = False
    notes: list[str] = Field(default_factory=list)
    critic_rationale: str | None = None


class HypothesisItem(BaseModel):
    """One candidate hypothesis as returned by the SRE Diagnostician (CrewAI) agent."""

    name: Literal["application-memory", "node-starvation", "upstream-timeout"]
    statement: str
    verification_plan: str


class HypothesisList(BaseModel):
    """Structured output schema for the Hypothesis Research Agent's CrewAI task."""

    hypotheses: list[HypothesisItem]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AgentMessage(BaseModel):
    """Mandatory inter-agent message schema (Checkpoint 5.1, Section 4).

    Every handoff between agents -- one-way (intake -> evidence -> reporting)
    or the two-way validation loop (evidence <-> research <-> critic) -- is
    recorded as one of these, in order, in `InvestigationState.messages`.
    """

    branch_id: str | None
    hypothesis_or_task: str
    supporting_evidence: list[str] = Field(default_factory=list)
    source_and_timestamp: str = Field(default_factory=_now_iso)
    tool_results: dict[str, Any] = Field(default_factory=dict)
    confidence_score: float | None = None
    unresolved_questions: list[str] = Field(default_factory=list)


class InvestigationState(BaseModel):
    """The LangGraph state threaded through every node."""

    model_config = {"arbitrary_types_allowed": True}

    request: InvestigationRequest | None = None
    evidence: Evidence = Field(default_factory=Evidence)
    branches: list[HypothesisBranch] = Field(default_factory=list)
    selected_branch_id: str | None = None
    depth: int = 1
    depth_reached: int = 1
    tool_calls: int = 0
    escalated: bool = False
    escalation_reason: str | None = None
    messages: list[AgentMessage] = Field(default_factory=list)
    audit_log: list[dict[str, Any]] = Field(default_factory=list)
    report: "InvestigationReport | None" = None
    error: str | None = None
    next_step: Literal["expand", "reporting"] | None = None
    expandable_branch_names: list[str] = Field(default_factory=list)


class InvestigationReport(BaseModel):
    incident_id: str
    status: Literal["complete", "escalated"]
    summary: str
    root_cause: str | None
    confidence: float
    evidence_citations: list[str]
    remediation: str
    selected_branch_id: str | None
    tool_calls: int
    depth_reached: int = 1
    limitations: list[str] = Field(default_factory=list)


InvestigationState.model_rebuild()
