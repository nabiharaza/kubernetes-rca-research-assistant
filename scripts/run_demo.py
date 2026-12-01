from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from rca_agent.workflow import RCAWorkflow


if __name__ == "__main__":
    workflow = RCAWorkflow()
    for incident_id in (
        "audit-oom-001",
        "payments-timeout-002",
        "node-pressure-003",
        "unclassified-004",
        "injection-oom-005",
    ):
        print(f"\n=== {incident_id} ===")
        print(workflow.run_json(incident_id))
