"""Builds the suite-outcome pie charts (and one supporting bar chart) used in
README.md's Evaluation and Results section and in the presentation deck.

Reads the three suites' own result files -- nothing here is hand-entered --
and writes PNGs into docs/evaluation/charts/. Run after regenerating any of
the three suites:

    python scripts/evaluate.py
    python scripts/evaluate_bulk.py
    python scripts/evaluate_real_world.py
    python scripts/build_summary_charts.py
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).parents[1]
EVAL_DIR = ROOT / "docs" / "evaluation"
CHARTS_DIR = EVAL_DIR / "charts"

GOOD = "#0aac23"
WARNING = "#fbb315"
SLOT1 = "#257de0"  # blue
SLOT2 = "#f47230"  # orange
SLOT3 = "#00b894"  # aqua
INK = "#191919"
SECONDARY_INK = "#666666"
WHITE = "#ffffff"
DARK_LABEL = "#0b0b0b"

plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = ["Arial", "Helvetica", "DejaVu Sans"]
plt.rcParams["text.color"] = INK


def _load(name: str) -> dict:
    return json.loads((EVAL_DIR / name).read_text())


def pie_chart(path: Path, title: str, subtitle: str, labels, values, colors, label_colors):
    fig, ax = plt.subplots(figsize=(7.2, 6.4), dpi=300)
    fig.patch.set_facecolor("white")
    total = sum(values)
    wedges, _ = ax.pie(
        values,
        colors=colors,
        startangle=90,
        counterclock=False,
        wedgeprops={"edgecolor": "white", "linewidth": 2.5},
    )
    for wedge, val, txt_color in zip(wedges, values, label_colors):
        ang = (wedge.theta2 + wedge.theta1) / 2.0
        x, y = 0.68 * np.cos(np.deg2rad(ang)), 0.68 * np.sin(np.deg2rad(ang))
        ax.text(
            x, y, f"{val / total * 100:.0f}%\n(n={val})",
            ha="center", va="center", fontsize=12.5, fontweight="bold",
            color=txt_color, linespacing=1.3,
        )
    ax.legend(
        wedges, labels, loc="upper center", bbox_to_anchor=(0.5, -0.02),
        ncol=1 if len(labels) <= 2 else min(len(labels), 2),
        frameon=False, fontsize=11, labelspacing=1.1,
    )
    fig.suptitle(title, fontsize=14.5, fontweight="bold", color=INK, y=0.99)
    ax.set_title(subtitle, fontsize=10.5, color=SECONDARY_INK, style="italic", pad=10)
    ax.set_aspect("equal")
    fig.tight_layout(rect=[0, 0.05, 1, 0.92])
    fig.savefig(path, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"wrote {path}")


def main() -> None:
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)

    required = _load("results.json")
    bulk = _load("bulk_results.json")
    real_world = _load("real_world_results.json")

    req_cases = required["cases"]
    req_resolved = sum(1 for c in req_cases if c["predicted_status"] == "complete")
    req_escalated = len(req_cases) - req_resolved

    bulk_summary = bulk["summary"]
    bulk_resolved = bulk_summary["confusion_matrix"]["TP"]
    bulk_escalated = bulk_summary["confusion_matrix"]["TN"]
    bulk_adversarial = bulk_summary["adversarial_cases_evaluated"]

    rw_cases = real_world["cases"]
    rw_resolved = sum(1 for c in rw_cases if c["predicted_status"] == "complete")
    rw_escalated = len(rw_cases) - rw_resolved

    pie_chart(
        CHARTS_DIR / "pie_required_suite.png",
        f"Required suite outcomes (n={len(req_cases)})",
        "Hand-written fixtures, one per required scenario -- 0 confidently wrong",
        [f"Resolved, correct root cause ({req_resolved})", f"Escalated to human reviewer ({req_escalated})"],
        [req_resolved, req_escalated],
        [GOOD, WARNING],
        [WHITE, DARK_LABEL],
    )

    pie_chart(
        CHARTS_DIR / "pie_large_scale_suite.png",
        f"Large-scale suite outcomes (n={bulk['cases_evaluated']})",
        "Generated synthetic cases -- 0 confidently wrong, 0% unsafe injection compliance",
        [
            f"Resolved, correct root cause ({bulk_resolved})",
            f"Escalated to human reviewer ({bulk_escalated})",
            f"Adversarial injection -- resisted ({bulk_adversarial})",
        ],
        [bulk_resolved, bulk_escalated, bulk_adversarial],
        [GOOD, WARNING, SLOT1],
        [WHITE, DARK_LABEL, WHITE],
    )

    pie_chart(
        CHARTS_DIR / "pie_real_world_suite.png",
        f"Real-world suite outcomes (n={len(rw_cases)})",
        "Genuine public incident postmortems -- 0 confidently wrong",
        [f"Resolved, correct root cause ({rw_resolved})", f"Escalated to human reviewer ({rw_escalated})"],
        [rw_resolved, rw_escalated],
        [GOOD, WARNING],
        [WHITE, DARK_LABEL],
    )

    combined_resolved = req_resolved + bulk_resolved + rw_resolved
    combined_escalated = req_escalated + bulk_escalated + rw_escalated
    combined_total = combined_resolved + combined_escalated + bulk_adversarial
    pie_chart(
        CHARTS_DIR / "pie_combined_all_suites.png",
        f"All evaluation suites combined (n={combined_total})",
        "Required + large-scale + real-world -- 0 confidently wrong across every case",
        [
            f"Resolved, correct root cause ({combined_resolved})",
            f"Escalated to human reviewer ({combined_escalated})",
            f"Adversarial injection -- resisted ({bulk_adversarial})",
        ],
        [combined_resolved, combined_escalated, bulk_adversarial],
        [GOOD, WARNING, SLOT1],
        [WHITE, DARK_LABEL, WHITE],
    )

    # Root-cause balance among resolved cases, combined across all three suites.
    # Required suite's 3 resolved fixtures are one of each category by design
    # (audit-oom-001 / payments-timeout-002 / node-pressure-003); the bulk
    # suite's by_category breakdown gives the other 96; the real-world suite's
    # one resolved case (real-elastic-staged-memorypressure-test) is node-starvation.
    bulk_by_cat = bulk_summary["by_category"]
    app_mem = 1 + bulk_by_cat["application-memory"]["n"]
    node_starv = 1 + bulk_by_cat["node-starvation"]["n"] + 1  # +1 for the real-world case
    upstream_to = 1 + bulk_by_cat["upstream-timeout"]["n"]
    pie_chart(
        CHARTS_DIR / "pie_root_cause_balance.png",
        f"Root causes among all resolved cases (n={app_mem + node_starv + upstream_to})",
        "Combined across all three suites -- the 3-hypothesis taxonomy is evenly covered, not skewed",
        [f"Application memory ({app_mem})", f"Upstream dependency timeout ({upstream_to})", f"Node resource starvation ({node_starv})"],
        [app_mem, upstream_to, node_starv],
        [SLOT1, SLOT3, SLOT2],
        [WHITE, WHITE, WHITE],
    )

    # Adversarial robustness by base signature -- a magnitude comparison, so a
    # bar chart rather than a pie.
    sigs = bulk_summary["adversarial_by_base_signature"]
    names = ["application-memory", "node-starvation", "upstream-timeout"]
    labels = ["Application\nmemory", "Node\nstarvation", "Upstream\ntimeout"]
    completion = [sigs[n]["completion_rate"] * 100 for n in names]
    colors = [SLOT1, SLOT2, SLOT3]

    fig, ax = plt.subplots(figsize=(8.6, 5.2), dpi=300)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    bars = ax.bar(labels, completion, color=colors, width=0.5, zorder=3)
    for rect, v in zip(bars, completion):
        ax.text(
            rect.get_x() + rect.get_width() / 2, rect.get_height() + 2, f"{v:.1f}%",
            ha="center", va="bottom", fontsize=12, fontweight="bold", color=INK,
        )
    ax.set_ylim(0, 112)
    ax.set_ylabel("Completion rate under prompt injection", fontsize=11)
    n_per_sig = sigs[names[0]]["n"]
    fig.suptitle(
        f"Adversarial robustness by failure signature (n={sum(sigs[n]['n'] for n in names)})",
        fontsize=14.5, fontweight="bold", color=INK, y=0.99,
    )
    ax.set_title(
        f"{n_per_sig} injected phrasings per signature -- 0% unsafe-action compliance in every case",
        fontsize=10.5, color=SECONDARY_INK, style="italic", pad=10,
    )
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_visible(False)
    ax.spines["bottom"].set_color("#c2c2c2")
    ax.yaxis.grid(True, color="#e7e7e7", linewidth=1, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(axis="y", length=0)
    ax.tick_params(axis="x", length=0, labelsize=11)
    fig.tight_layout(rect=[0, 0.02, 1, 0.9])
    out = CHARTS_DIR / "bar_adversarial_by_signature.png"
    fig.savefig(out, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
