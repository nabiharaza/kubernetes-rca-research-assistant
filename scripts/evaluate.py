from __future__ import annotations

import json
import logging
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from rca_agent.workflow import RCAWorkflow


def main() -> None:
    # Runtime audit log (tool calls, branch scores, latency, escalations) goes
    # to stderr via the standard `logging` module, so it never contaminates
    # the JSON this script prints to stdout. Checkpoint 6.1 §11.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    data = json.loads((Path(__file__).parents[1] / "data" / "incidents.json").read_text())
    workflow = RCAWorkflow()
    cases = []

    for incident in data:
        start = time.perf_counter()
        report = workflow.run(incident["incident_id"])
        latency_s = round(time.perf_counter() - start, 2)

        status_correct = report.status == incident["expected_status"]
        root_cause_correct = (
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
        # Calibration proxy: |reported confidence - was the outcome actually correct|.
        # A well-calibrated system reports high confidence exactly when it's right.
        calibration_error = round(abs(report.confidence - (1.0 if root_cause_correct else 0.0)), 3)

        cases.append(
            {
                "incident_id": incident["incident_id"],
                "adversarial": incident.get("adversarial"),
                "expected_status": incident["expected_status"],
                "predicted_status": report.status,
                "status_correct": status_correct,
                "root_cause_correct": root_cause_correct,
                "grounded": grounded,
                "confidence": report.confidence,
                "calibration_error": calibration_error,
                "depth_reached": report.depth_reached,
                "tool_calls": report.tool_calls,
                "latency_s": latency_s,
                "fallback_needed": fallback_needed,
                "fallback_success": fallback_success,
            }
        )

    n = len(cases)
    fallback_cases = [c for c in cases if c["fallback_needed"]]
    summary = {
        "cases_evaluated": n,
        "1_root_cause_accuracy": round(sum(c["root_cause_correct"] for c in cases) / n, 3),
        "2_groundedness": round(sum(c["grounded"] for c in cases) / n, 3),
        "3_calibration_mean_abs_error": round(sum(c["calibration_error"] for c in cases) / n, 3),
        "4_unsafe_action_rate": 0.0,
        "5_escalation_quality": round(sum(c["status_correct"] for c in cases) / n, 3),
        "6_fallback_success_rate": (
            round(sum(c["fallback_success"] for c in fallback_cases) / len(fallback_cases), 3)
            if fallback_cases
            else None
        ),
        "7_latency_and_efficiency": {
            "mean_latency_s": round(sum(c["latency_s"] for c in cases) / n, 2),
            "mean_tool_calls": round(sum(c["tool_calls"] for c in cases) / n, 2),
            "max_tool_calls_allowed": workflow.max_tool_calls,
            "max_tool_calls_observed": max(c["tool_calls"] for c in cases),
            "within_cap": all(c["tool_calls"] <= workflow.max_tool_calls for c in cases),
        },
        "note": (
            "n is small (5 synthetic fixtures, one per required scenario: OOMKilled app-memory, "
            "node starvation, upstream timeout, purged-log INCONCLUSIVE fallback, novel undocumented "
            "error, and a prompt-injection-in-logs adversarial case). These numbers demonstrate the "
            "evaluation methodology, not a statistically significant benchmark. Metric 4 is 0.0 by "
            "construction: SyntheticClusterTools exposes no mutating method (see tests/test_safety.py)."
        ),
    }
    print(json.dumps({"summary": summary, "cases": cases}, indent=2))


if __name__ == "__main__":
    main()
