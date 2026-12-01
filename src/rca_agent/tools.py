from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class SyntheticClusterTools:
    """Read-only tools over synthetic incident fixtures.

    This class is the safe seam for future Kubernetes/Prometheus/log adapters.
    It deliberately has no mutation methods: there is no restart_pod,
    apply_patch, or scale_deployment here, by design (see Checkpoint 6.1).
    """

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
        incident = self.incidents[incident_id]
        if operation not in incident:
            return []
        return incident[operation]

    def fetch_cluster_events(self, incident_id: str) -> list[dict[str, Any]]:
        return self._read("events", incident_id)

    def query_logs(self, incident_id: str, expand: bool = False) -> list[dict[str, Any]]:
        if expand and "logs_expanded" in self.incidents.get(incident_id, {}):
            return self._read("logs_expanded", incident_id)
        return self._read("logs", incident_id)

    def query_metrics(self, incident_id: str, expand: bool = False) -> list[dict[str, Any]]:
        if expand and "metrics_expanded" in self.incidents.get(incident_id, {}):
            return self._read("metrics_expanded", incident_id)
        return self._read("metrics", incident_id)

    def get_incident_metadata(self, incident_id: str) -> dict[str, Any]:
        incident = self.incidents[incident_id]
        return {
            "namespace": incident["namespace"],
            "pod": incident["pod"],
            "timeframe": incident["timeframe"],
        }
