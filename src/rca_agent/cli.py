from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from .workflow import RCAWorkflow


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Run the Kubernetes RCA research assistant.")
    parser.add_argument("--incident", default="audit-oom-001", help="Synthetic incident ID")
    parser.add_argument("--list-incidents", action="store_true", help="List available synthetic incident IDs and exit.")
    args = parser.parse_args()

    if args.list_incidents:
        data_dir = Path(__file__).parents[2] / "data"
        incidents = json.loads((data_dir / "incidents.json").read_text())
        for incident in incidents:
            print(f"{incident['incident_id']}: {incident['request']}")
        return

    print(RCAWorkflow().run_json(args.incident))


if __name__ == "__main__":
    main()
