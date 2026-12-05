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
    status_color = "1;92" if resolved else "1;93"  # bold green / bold yellow
    conf_color = "92" if report.confidence >= threshold else "91"  # green / red
    comparison = ">=" if report.confidence >= threshold else "<"
    header_color = "1;96" if resolved else "1;33"  # bold cyan / bold amber, matches the verdict
    label = lambda text: _color(text, "1", color)  # noqa: E731 -- bold field labels

    print(f"\n{_color('=' * 72, header_color, color)}")
    print(_color(f"Synthetic incident {index}/{total}: {report.incident_id}", header_color, color))
    print(_color("-" * 72, header_color, color))
    print(f"{label('Issue:')}          {report.summary}")
    print(
        f"{label('Status:')}         {_color(status_label, status_color, color)}   "
        f"(confidence {_color(f'{report.confidence:.2f}', conf_color, color)} "
        f"{comparison} {threshold:.2f} resolve threshold)"
    )
    if report.root_cause:
        print(f"{label('Root cause:')}     {_color(report.root_cause, '95', color)}")
    print(f"{label('Recommendation:')} {_color(report.remediation, '94', color)}")
    if report.evidence_citations:
        print(f"{label('Cited evidence:')} {_color(', '.join(report.evidence_citations), '2', color)}")
    if report.limitations:
        print(f"{label('Limitations:')}    {_color('; '.join(report.limitations), '2;93', color)}")
    print(_color(
        f"(tool calls used: {report.tool_calls} of 9 allowed; search depth reached: {report.depth_reached})",
        "2",
        color,
    ))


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
