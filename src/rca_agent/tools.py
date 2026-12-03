from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from langchain_core.tools import tool

logger = logging.getLogger("rca_agent")


class PayloadTooLargeError(RuntimeError):
    """Raised when a log/metric query would exceed the token-budget guardrail.

    Mirrors the Checkpoint 1.1 feedback loop: "If log retrieval returns
    'payload too large' ... the agent will autonomously adjust its behavior
    by narrowing the time-window of its query." EvidenceCollectionAgent
    catches this and retries with `narrow=True`.
    """


class SyntheticClusterTools:
    """Read-only tools over synthetic incident fixtures.

    This class is the safe seam for future Kubernetes/Prometheus/log adapters.
    It deliberately has no mutation methods: there is no restart_pod,
    apply_patch, or scale_deployment here, by design (see Checkpoint 6.1).
    """

    # A small, deliberately tight cap standing in for a real token-budget
    # threshold -- large enough that ordinary incidents never hit it, small
    # enough to exercise the narrow-window feedback loop on demand.
    MAX_LOG_ENTRIES = 25

    def __init__(self, incident_path: str | Path, max_calls: int = 9):
        incidents = json.loads(Path(incident_path).read_text())
        self.incidents = {item["incident_id"]: item for item in incidents}
        self.max_calls = max_calls
        self.call_count = 0
        self.call_log: list[dict[str, Any]] = []

    def _read(self, operation: str, incident_id: str) -> Any:
        if self.call_count >= self.max_calls:
            raise RuntimeError("Tool-call safety limit reached; human review required.")
        if incident_id not in self.incidents:
            raise KeyError(f"Unknown synthetic incident: {incident_id}")
        self.call_count += 1
        self.call_log.append({"operation": operation, "incident_id": incident_id})
        logger.info("tool_call operation=%s incident_id=%s count=%d/%d", operation, incident_id, self.call_count, self.max_calls)
        incident = self.incidents[incident_id]
        if operation not in incident:
            return []
        return incident[operation]

    def fetch_cluster_events(self, incident_id: str) -> list[dict[str, Any]]:
        return self._read("events", incident_id)

    def query_logs(self, incident_id: str, expand: bool = False, narrow: bool = False) -> list[dict[str, Any]]:
        if expand and "logs_expanded" in self.incidents.get(incident_id, {}):
            logs = self._read("logs_expanded", incident_id)
        else:
            logs = self._read("logs", incident_id)
        if narrow:
            return [item for item in logs if item.get("level") in {"ERROR", "FATAL", "WARN"}]
        if len(logs) > self.MAX_LOG_ENTRIES:
            raise PayloadTooLargeError(
                f"query_logs returned {len(logs)} entries, over the {self.MAX_LOG_ENTRIES}-entry "
                "budget; narrow the time window or set narrow=True."
            )
        return logs

    def query_metrics(self, incident_id: str, expand: bool = False) -> list[dict[str, Any]]:
        if expand and "metrics_expanded" in self.incidents.get(incident_id, {}):
            return self._read("metrics_expanded", incident_id)
        return self._read("metrics", incident_id)

    def list_pods_in_namespace(self, namespace: str, timeframe: str) -> list[str]:
        """Checkpoint 1.1's second feedback loop: if a cluster query comes back
        empty (misspelled or already-purged pod name), broaden to every pod
        name seen in that namespace during the target timeframe."""
        return sorted(
            {
                incident["pod"]
                for incident in self.incidents.values()
                if incident["namespace"] == namespace and incident["timeframe"] == timeframe
            }
        )

    def get_incident_metadata(self, incident_id: str) -> dict[str, Any]:
        incident = self.incidents[incident_id]
        return {
            "namespace": incident["namespace"],
            "pod": incident["pod"],
            "timeframe": incident["timeframe"],
        }


def build_langchain_tools(tools: SyntheticClusterTools) -> list:
    """LangChain @tool wrappers over SyntheticClusterTools, bound to one
    instance, for use by LangGraph nodes and CrewAI agents (Checkpoint 2's
    "Tool Integration" row: LangChain wraps the read-only tools).
    """

    @tool
    def fetch_cluster_events(incident_id: str) -> list[dict[str, Any]]:
        """Fetch the Kubernetes event timeline for a synthetic incident (read-only)."""
        return tools.fetch_cluster_events(incident_id)

    @tool
    def query_logs(incident_id: str, expand: bool = False, narrow: bool = False) -> list[dict[str, Any]]:
        """Fetch time-bounded logs for a synthetic incident (read-only). `expand`
        widens the query window; `narrow` returns only high-severity entries."""
        return tools.query_logs(incident_id, expand=expand, narrow=narrow)

    @tool
    def query_metrics(incident_id: str, expand: bool = False) -> list[dict[str, Any]]:
        """Fetch Prometheus-style metrics for a synthetic incident (read-only)."""
        return tools.query_metrics(incident_id, expand=expand)

    @tool
    def list_pods_in_namespace(namespace: str, timeframe: str) -> list[str]:
        """List every known pod name in a namespace during a timeframe (read-only);
        used to recover from an empty/misspelled pod query."""
        return tools.list_pods_in_namespace(namespace, timeframe)

    return [fetch_cluster_events, query_logs, query_metrics, list_pods_in_namespace]
