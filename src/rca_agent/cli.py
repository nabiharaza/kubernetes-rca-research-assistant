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
    parser.add_argument(
        "--data-dir",
        default=None,
        help=(
            "Directory containing incidents.json and runbooks.json (default: data/). "
            "Point this at data/real_world_eval, data/bulk_eval, or your own directory "
            "of the same two files to investigate different fixtures without editing code."
        ),
    )
    args = parser.parse_args()
    data_dir = Path(args.data_dir) if args.data_dir else Path(__file__).parents[2] / "data"

    if args.list_incidents:
        incidents = json.loads((data_dir / "incidents.json").read_text())
        for incident in incidents:
            print(f"{incident['incident_id']}: {incident['request']}")
        return

    print(RCAWorkflow(data_dir=data_dir).run_json(args.incident))


if __name__ == "__main__":
    main()
