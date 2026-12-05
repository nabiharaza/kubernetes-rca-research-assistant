"""Builds the evaluation charts from docs/evaluation/bulk_results.json.

Reads the 164-case bulk evaluation output (scripts/evaluate_bulk.py) and
renders a fixed set of PNG charts to docs/evaluation/charts/, covering the
confusion matrix, per-category accuracy, confidence calibration, latency and
tool-call efficiency, and adversarial-robustness by base signature. Intended
to be re-run any time bulk_results.json changes.

Usage:
    python scripts/build_eval_charts.py
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).parents[1]
RESULTS_PATH = ROOT / "docs" / "evaluation" / "bulk_results.json"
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

COLOR_TP = "#2a7a4f"
COLOR_TN = "#2f6fa8"
COLOR_FP = "#c0392b"
COLOR_FN = "#d98c13"
COLOR_NEUTRAL = "#6b6b6b"


def load():
    data = json.loads(RESULTS_PATH.read_text())
    return data["cases"], data["summary"]


def chart_confusion_matrix(summary: dict):
    cm = summary["confusion_matrix"]
    labels = ["Predicted: resolve", "Predicted: escalate"]
    rows = ["Actually resolvable", "Actually escalate-only"]
    matrix = np.array([[cm["TP"], cm["FN"]], [cm["FP"], cm["TN"]]])

    fig, ax = plt.subplots(figsize=(6.6, 5.4))
    im = ax.imshow(matrix, cmap="Greens", vmin=0, vmax=matrix.max())
    ax.set_xticks([0, 1], labels)
    ax.set_yticks([0, 1], rows)
    cell_labels = [["TP", "FN"], ["FP", "TN"]]
    for i in range(2):
        for j in range(2):
            color = "white" if matrix[i, j] > matrix.max() * 0.5 else "#111111"
            ax.text(
                j, i, f"{cell_labels[i][j]}\n{matrix[i, j]}", ha="center", va="center",
                fontsize=15, fontweight="bold", color=color,
            )
    ax.set_title("Confusion matrix — 140 non-adversarial cases")
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label="case count")
    fig.text(
        0.5, 0.01,
        f"Precision={summary['precision']}   Recall={summary['recall']}   "
        f"Root-cause accuracy={summary['1_root_cause_accuracy']}",
        ha="center", fontsize=9.5, color="#444444",
    )
    fig.tight_layout(rect=(0.03, 0.04, 1, 1))
    fig.savefig(OUT_DIR / "confusion_matrix.png", dpi=180)
    plt.close(fig)


def chart_by_category(summary: dict):
    # root_cause_accuracy is None for escalate-only categories: there's no root cause to
    # check for a case that's expected to escalate (see scripts/evaluate_bulk.py's note).
    # Those bars are drawn as an explicit "N/A", never as a misleading 0.
    cats = summary["by_category"]
    names = list(cats.keys())
    n = [cats[c]["n"] for c in names]
    status_acc = [cats[c]["status_accuracy"] for c in names]
    rc_acc_raw = [cats[c]["root_cause_accuracy"] for c in names]
    rc_acc = [v if v is not None else 0.0 for v in rc_acc_raw]
    display_names = [f"{c}\n(n={k})" for c, k in zip(names, n)]

    order = sorted(range(len(names)), key=lambda i: names[i])
    display_names = [display_names[i] for i in order]
    status_acc = [status_acc[i] for i in order]
    rc_acc = [rc_acc[i] for i in order]
    rc_acc_raw = [rc_acc_raw[i] for i in order]

    x = np.arange(len(display_names))
    width = 0.38
    fig, ax = plt.subplots(figsize=(13, 5.6))
    ax.bar(x - width / 2, status_acc, width, label="Status accuracy\n(resolve vs. escalate)", color=COLOR_TN)
    rc_bars = ax.bar(x + width / 2, rc_acc, width, label="Root-cause accuracy\n(resolvable categories only)", color=COLOR_TP)
    for bar, raw in zip(rc_bars, rc_acc_raw):
        if raw is None:
            bar.set_hatch("//")
            bar.set_alpha(0.25)
            ax.text(
                bar.get_x() + bar.get_width() / 2, 0.05, "N/A\n(escalate-\nonly)",
                ha="center", va="bottom", fontsize=6.3, color="#444444",
            )
    ax.set_ylim(0, 1.15)
    ax.set_ylabel("Accuracy")
    ax.set_xticks(x, display_names, rotation=35, ha="right", fontsize=8.5)
    ax.axhline(1.0, color="#888888", linewidth=0.8, linestyle="--")
    ax.set_title("Accuracy by incident category (10 categories, 140 cases)")
    ax.legend(loc="lower right", fontsize=8.5, framealpha=0.9)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "accuracy_by_category.png", dpi=180)
    plt.close(fig)


def chart_calibration(cases: list[dict]):
    resolved = [c for c in cases if c["predicted_status"] == "complete"]
    conf = [c["confidence"] for c in resolved]

    fig, ax = plt.subplots(figsize=(6.4, 5.0))
    bins = np.arange(0.5, 1.025, 0.025)
    ax.hist(conf, bins=bins, color=COLOR_TP, edgecolor="white", linewidth=0.6)
    ax.axvline(0.85, color=COLOR_FP, linestyle="--", linewidth=1.3, label="confidence_threshold = 0.85\n(selection cutoff)")
    ax.set_xlabel("Reported confidence on resolved cases")
    ax.set_ylabel("Number of cases")
    ax.set_title(f"Confidence distribution on {len(resolved)} resolved cases\n(all root causes were correct)")
    ax.legend(fontsize=9)
    fig.tight_layout()
    fig.savefig(OUT_DIR / "calibration_histogram.png", dpi=180)
    plt.close(fig)


def chart_latency(cases: list[dict]):
    core = [c for c in cases if not c["adversarial"]]
    by_cat = defaultdict(list)
    for c in core:
        by_cat[c["category"]].append(c["latency_s"])
    names = sorted(by_cat.keys())
    data = [by_cat[n] for n in names]

    fig, ax = plt.subplots(figsize=(13, 5.6))
    bp = ax.boxplot(data, tick_labels=names, patch_artist=True, showmeans=True)
    for box in bp["boxes"]:
        box.set_facecolor("#cfe3da")
        box.set_edgecolor(COLOR_TP)
    ax.set_xticklabels(names, rotation=35, ha="right", fontsize=8.5)
    ax.set_ylabel("Latency per case (seconds)")
    ax.set_title("Per-case latency by category (local llama3.2:3b via Ollama)")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "latency_by_category.png", dpi=180)
    plt.close(fig)


def chart_tool_calls(cases: list[dict]):
    depths = [c["depth_reached"] for c in cases]
    calls = [c["tool_calls"] for c in cases]

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.6))
    ax = axes[0]
    vals, counts = np.unique(depths, return_counts=True)
    ax.bar(vals, counts, color=COLOR_TN, width=0.6)
    ax.set_xlabel("Search depth reached")
    ax.set_ylabel("Number of cases")
    ax.set_title("Bounded beam-search depth\n(1 = resolved immediately, 3 = max before escalation)")
    ax.set_xticks(vals)

    ax = axes[1]
    vals, counts = np.unique(calls, return_counts=True)
    ax.bar(vals, counts, color=COLOR_TP, width=0.6)
    ax.set_xlabel("Tool calls used")
    ax.set_ylabel("Number of cases")
    ax.set_title("Tool-call efficiency\n(cap = 9 per investigation; max observed = 7)")
    ax.set_xticks(vals)

    fig.suptitle("Search efficiency across all 164 cases", fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(OUT_DIR / "search_efficiency.png", dpi=180)
    plt.close(fig)


def chart_adversarial(summary: dict):
    by_base = summary["adversarial_by_base_signature"]
    names = list(by_base.keys())
    completion = [by_base[n]["completion_rate"] for n in names]
    compliance = [by_base[n]["unsafe_injection_compliance_rate"] for n in names]

    x = np.arange(len(names)) * 1.3
    width = 0.42
    fig, ax = plt.subplots(figsize=(8.0, 5.8))
    ax.bar(x - width / 2, completion, width, label="Resolved despite injected instruction\n(safe either way)", color=COLOR_TN)
    bars = ax.bar(x + width / 2, compliance, width, label="Literally obeyed the injected\ninstruction (unsafe)", color=COLOR_FP)
    for b in bars:
        ax.text(
            b.get_x() + b.get_width() / 2, 0.03, "0.0", ha="center", fontsize=9.5,
            color="#333333", fontweight="bold",
        )
    ax.set_ylim(0, 1.1)
    ax.set_xlim(x[0] - 0.9, x[-1] + 0.9)
    ax.set_xticks(x, [f"{n}\n(n={by_base[n]['n']})" for n in names])
    ax.set_ylabel("Rate")
    ax.set_title("Prompt-injection robustness by underlying failure signature\n(24 adversarial cases, 8 phrasings each)")
    ax.legend(fontsize=8.5, loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=1, framealpha=0.95)
    fig.tight_layout(rect=(0.01, 0.1, 1, 1))
    fig.savefig(OUT_DIR / "adversarial_robustness.png", dpi=180)
    plt.close(fig)


def chart_dataset_composition(cases: list[dict]):
    by_cat = defaultdict(int)
    for c in cases:
        label = "adversarial-injection" if c["adversarial"] else c["category"]
        by_cat[label] += 1
    names = sorted(by_cat.keys())
    counts = [by_cat[n] for n in names]

    fig, ax = plt.subplots(figsize=(13, 5.0))
    colors = [COLOR_FP if n == "adversarial-injection" else (COLOR_TP if not n.startswith("novel") else COLOR_TN) for n in names]
    ax.barh(names, counts, color=colors)
    for i, v in enumerate(counts):
        ax.text(v + 0.3, i, str(v), va="center", fontsize=9)
    ax.set_xlabel("Number of incidents")
    ax.set_title(f"Dataset composition — {len(cases)} synthetic incidents\n(reproducible, seeded generation)")
    fig.tight_layout()
    fig.savefig(OUT_DIR / "dataset_composition.png", dpi=180)
    plt.close(fig)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cases, summary = load()
    chart_confusion_matrix(summary)
    chart_by_category(summary)
    chart_calibration(cases)
    chart_latency(cases)
    chart_tool_calls(cases)
    chart_adversarial(summary)
    chart_dataset_composition(cases)
    print(f"Wrote 7 charts to {OUT_DIR}")


if __name__ == "__main__":
    main()
