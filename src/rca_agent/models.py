from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


Status = Literal["supported", "pruned", "inconclusive", "selected"]


@dataclass
class InvestigationRequest:
    incident_id: str
    namespace: str | None = None
    pod: str | None = None
    timeframe: str | None = None
    raw_text: str = ""


@dataclass
class Evidence:
    events: list[dict[str, Any]] = field(default_factory=list)
    logs: list[dict[str, Any]] = field(default_factory=list)
    metrics: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RetrievedChunk:
    document_id: str
    title: str
    text: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class HypothesisBranch:
    """One node of the bounded hypothesis tree.

    Each branch owns its own `evidence`/`retrieved` copy (the in-process
    stand-in for an MCP-keyed branch ledger) so that widening the query
    window for one hypothesis can never leak into, or get confused with,
    another hypothesis's evidence.
    """

    branch_id: str
    name: str
    statement: str
    verification_plan: str
    depth: int = 1
    evidence: Evidence = field(default_factory=Evidence)
    retrieved: list[RetrievedChunk] = field(default_factory=list)
    telemetry_score: float = 0.0
    log_score: float = 0.0
    rag_score: float = 0.0
    score: float = 0.0
    status: Status = "inconclusive"
    missing_evidence: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class InvestigationState:
    request: InvestigationRequest | None = None
    evidence: Evidence = field(default_factory=Evidence)
    branches: list[HypothesisBranch] = field(default_factory=list)
    selected_branch_id: str | None = None
    depth_reached: int = 1
    tool_calls: int = 0
    escalated: bool = False
    escalation_reason: str | None = None
    audit_log: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class InvestigationReport:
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
    limitations: list[str] = field(default_factory=list)
