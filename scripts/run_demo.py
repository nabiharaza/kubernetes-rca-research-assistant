"""Runs all 5 required synthetic incidents through the real pipeline and prints a clean,
one-incident-at-a-time summary: the issue, the status, the confidence (and the 0.85
threshold it's being compared against), the root cause, and the recommendation.

By default this suppresses the underlying frameworks' own internal logging (CrewAI,
litellm, httpx, sentence-transformers, huggingface_hub) -- that's those libraries'
own execution tracing, not this project's logic, and it drowns out the one thing
this script exists to show. Pass --debug (or set RCA_DEBUG=1) to see the raw logs,
including this project's own "rca_agent" structured log lines, if you're debugging
the pipeline itself rather than just reading the results.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _console import color as _color  # noqa: E402
from _console import configure_logging, is_debug  # noqa: E402

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from rca_agent.models import InvestigationReport  # noqa: E402
from rca_agent.workflow import RCAWorkflow  # noqa: E402

INCIDENT_IDS = (
    "audit-oom-001",
    "payments-timeout-002",
    "node-pressure-003",
    "unclassified-004",
    "injection-oom-005",
)


def _print_report(report: InvestigationReport, threshold: float, index: int, total: int, color: bool) -> None:
    resolved = report.status == "complete"
    status_label = "RESOLVED" if resolved else "ESCALATED"
    status_color = "92" if resolved else "93"  # green / yellow
    conf_color = "92" if report.confidence >= threshold else "91"  # green / red
    comparison = ">=" if report.confidence >= threshold else "<"

    print(f"\n{'=' * 72}")
    print(f"Synthetic incident {index}/{total}: {report.incident_id}")
    print(f"{'-' * 72}")
    print(f"Issue:          {report.summary}")
    print(
        f"Status:         {_color(status_label, status_color, color)}   "
        f"(confidence {_color(f'{report.confidence:.2f}', conf_color, color)} "
        f"{comparison} {threshold:.2f} resolve threshold)"
    )
    if report.root_cause:
        print(f"Root cause:     {report.root_cause}")
    print(f"Recommendation: {report.remediation}")
    if report.evidence_citations:
        print(f"Cited evidence: {', '.join(report.evidence_citations)}")
    if report.limitations:
        print(f"Limitations:    {'; '.join(report.limitations)}")
    print(f"(tool calls used: {report.tool_calls} of 9 allowed; search depth reached: {report.depth_reached})")


def main() -> None:
    debug = is_debug(sys.argv)
    configure_logging(debug)
    color = sys.stdout.isatty()

    workflow = RCAWorkflow()
    print("Running all 5 required synthetic incidents through the real pipeline")
    print("(CrewAI + local Ollama LLM + LangGraph + Chroma -- nothing mocked).")
    print(f"A hypothesis resolves at confidence >= {workflow.confidence_threshold:.2f}; otherwise it escalates.")
    if not debug:
        print("(Framework-internal logs are suppressed for readability -- rerun with --debug to see them.)")

    for index, incident_id in enumerate(INCIDENT_IDS, start=1):
        report = workflow.run(incident_id)
        _print_report(report, workflow.confidence_threshold, index, len(INCIDENT_IDS), color)

    print(f"\n{'=' * 72}")


if __name__ == "__main__":
    main()
