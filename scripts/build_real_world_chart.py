"""Builds the real-world-validation charts from docs/evaluation/real_world_results.json
and docs/evaluation/bulk_results.json, for the honest resolve-rate contrast referenced
in docs/evaluation/real-world-validation.md.

Usage:
    python scripts/build_real_world_chart.py
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).parents[1]
OUT_DIR = ROOT / "docs" / "evaluation" / "charts"

plt.rcParams.update(
    {
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "axes.edgecolor": "#444444",
        "axes.labelcolor": "#222222",
        "text.color": "#222222",
        "xtick.color": "#222222",
        "ytick.color": "#222222",
        "font.size": 10.5,
        "axes.titlesize": 13,
        "axes.titleweight": "bold",
    }
)

COLOR_RESOLVE = "#2a7a4f"
COLOR_ESCALATE = "#2f6fa8"
COLOR_WRONG = "#c0392b"


def chart_resolution_rate_contrast():
    bulk = json.loads((ROOT / "docs" / "evaluation" / "bulk_results.json").read_text())["summary"]
    real = json.loads((ROOT / "docs" / "evaluation" / "real_world_results.json").read_text())["summary"]

    cm = bulk["confusion_matrix"]
    bulk_resolved = cm["TP"] + cm["FP"]
    bulk_total = bulk["core_cases_evaluated"]
    bulk_rate = bulk_resolved / bulk_total

    real_resolved = real["outcome_counts"]["correct_resolution"]
    real_total = real["cases_evaluated"]
    real_rate = real_resolved / real_total

    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    labels = [
        f"164-case synthetic suite\n(n={bulk_total}, self-consistent taxonomy)",
        f"7-case real-world suite\n(n={real_total}, genuinely novel evidence)",
    ]
    rates = [bulk_rate, real_rate]
    bars = ax.bar(labels, rates, color=[COLOR_RESOLVE, COLOR_ESCALATE], width=0.55)
    for bar, rate, resolved, total in zip(bars, rates, [bulk_resolved, real_resolved], [bulk_total, real_total]):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            rate + 0.02,
            f"{rate:.0%}\n({resolved}/{total} resolved)",
            ha="center",
            va="bottom",
            fontsize=10,
        )
    ax.set_ylim(0, 1.0)
    ax.set_ylabel("Share of cases resolved (vs. correctly escalated)")
    ax.set_title("Resolution rate drops sharply on genuinely novel evidence")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "real_world_resolution_rate.png", dpi=160)
    plt.close(fig)


def chart_real_world_outcomes():
    cases = json.loads((ROOT / "docs" / "evaluation" / "real_world_results.json").read_text())["cases"]
    cases = sorted(cases, key=lambda c: c["confidence"])

    fig, ax = plt.subplots(figsize=(7.5, 4.6))
    colors = [COLOR_RESOLVE if c["outcome"] == "correct_resolution" else COLOR_ESCALATE for c in cases]
    labels = [c["incident_id"].replace("real-", "") for c in cases]
    confidences = [c["confidence"] for c in cases]

    ax.barh(labels, confidences, color=colors)
    ax.axvline(0.85, color="#6b6b6b", linestyle="--", linewidth=1)
    ax.text(0.855, -0.7, "0.85 selection threshold", fontsize=8.5, color="#6b6b6b")
    ax.set_xlim(0, 1.05)
    ax.set_xlabel("Reported confidence")
    ax.set_title("All 7 real-world-derived cases: confidence vs. outcome")

    from matplotlib.patches import Patch

    ax.legend(
        handles=[
            Patch(color=COLOR_RESOLVE, label="Resolved with a correct, cited root cause"),
            Patch(color=COLOR_ESCALATE, label="Escalated (no wrong root cause stated)"),
        ],
        loc="lower right",
        fontsize=8.5,
    )
    fig.tight_layout()
    fig.savefig(OUT_DIR / "real_world_outcomes.png", dpi=160)
    plt.close(fig)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    chart_resolution_rate_contrast()
    chart_real_world_outcomes()
    print(f"Wrote charts to {OUT_DIR}")


if __name__ == "__main__":
    main()
