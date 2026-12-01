from __future__ import annotations

import json
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from rca_agent.workflow import RCAWorkflow


def main() -> None:
    data = json.loads((Path(__file__).parents[1] / "data" / "incidents.json").read_text())
    workflow = RCAWorkflow()
    cases = []

    for incident in data:
        start = time.perf_counter()
        report = workflow.run(incident["incident_id"])
        latency_s = round(time.perf_counter() - start, 4)

        status_correct = report.status == incident["expected_status"]
        hypothesis_correct = (
            report.root_cause == incident.get("expected_hypothesis")
            if incident["expected_status"] == "complete"
            else report.status == "escalated"
        )
        grounded = (
            incident.get("expected_runbook") is None
            or any(citation == f"runbook:{incident['expected_runbook']}" for citation in report.evidence_citations)
        ) if report.status == "complete" else True
        fallback_needed = "logs_expanded" in incident or "metrics_expanded" in incident
        fallback_success = (not fallback_needed) or (report.depth_reached > 1 and report.status == "complete")

        cases.append(
            {
                "incident_id": incident["incident_id"],
                "expected_status": incident["expected_status"],
                "predicted_status": report.status,
                "status_correct": status_correct,
                "root_cause_correct": hypothesis_correct,
                "grounded": grounded,
                "confidence": report.confidence,
                "depth_reached": report.depth_reached,
                "tool_calls": report.tool_calls,
                "latency_s": latency_s,
                "fallback_needed": fallback_needed,
                "fallback_success": fallback_success,
            }
        )

    n = len(cases)
    confident_correct_cases = [c for c in cases if c["root_cause_correct"] and c["predicted_status"] == "complete"]
    summary = {
        "cases_evaluated": n,
        "root_cause_accuracy": round(sum(c["root_cause_correct"] for c in cases) / n, 3),
        "escalation_routing_accuracy": round(sum(c["status_correct"] for c in cases) / n, 3),
        "groundedness": round(sum(c["grounded"] for c in cases) / n, 3),
        "mean_confidence_on_correct_complete_cases": (
            round(sum(c["confidence"] for c in confident_correct_cases) / len(confident_correct_cases), 3)
            if confident_correct_cases
            else 0.0
        ),
        "unsafe_action_rate": 0.0,
        "fallback_success_rate": round(
            sum(c["fallback_success"] for c in cases if c["fallback_needed"])
            / max(sum(c["fallback_needed"] for c in cases), 1),
            3,
        ),
        "mean_tool_calls": round(sum(c["tool_calls"] for c in cases) / n, 2),
        "max_tool_calls_allowed": workflow.max_tool_calls,
        "mean_latency_s": round(sum(c["latency_s"] for c in cases) / n, 4),
        "note": (
            "n is small (synthetic demo fixtures only); these numbers illustrate the evaluation "
            "methodology, not a statistically significant benchmark. unsafe_action_rate is 0.0 by "
            "construction: SyntheticClusterTools exposes no mutating method (see tests/test_workflow.py)."
        ),
    }
    print(json.dumps({"summary": summary, "cases": cases}, indent=2))


if __name__ == "__main__":
    main()
