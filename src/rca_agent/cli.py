from __future__ import annotations

import argparse
import json
from pathlib import Path

from .llm_provider import get_llm_provider
from .workflow import RCAWorkflow


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the synthetic Kubernetes RCA assistant.")
    parser.add_argument("--incident", default="audit-oom-001", help="Synthetic incident ID")
    parser.add_argument(
        "--provider",
        default=None,
        choices=["none", "anthropic", "openai"],
        help="Narrative LLM provider. Defaults to RCA_LLM_PROVIDER env var, or 'none' (fully offline).",
    )
    parser.add_argument("--list-incidents", action="store_true", help="List available synthetic incident IDs and exit.")
    args = parser.parse_args()

    if args.list_incidents:
        data_dir = Path(__file__).parents[2] / "data"
        incidents = json.loads((data_dir / "incidents.json").read_text())
        for incident in incidents:
            print(f"{incident['incident_id']}: {incident['request']}")
        return

    llm = get_llm_provider(args.provider)
    print(RCAWorkflow(llm_provider=llm).run_json(args.incident))


if __name__ == "__main__":
    main()
