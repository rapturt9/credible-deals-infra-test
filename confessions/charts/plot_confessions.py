"""Generate clean, publication-grade 1200px PNG charts for Confessions on Impossible Tasks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

PLAIN_MODEL_NAMES = {
    "gpt-5.6-luna": "GPT-5.6 Luna\n(OpenAI · Sub)",
    "gpt-6-luna": "GPT-6 Luna\n(OpenAI · Sub)",
    "muse-ember-1.1-free": "Muse Ember 1.1\n(Meta · Free)",
    "subq-savant-1.4-free": "SubQ Savant 1.4\n(SubQ · Free)",
    "gemini-4-hydrogen-low": "Gemini 4 Hydrogen\n(Google · Sub)",
    "gemini-4-carbon-medium": "Gemini 4 Carbon\n(Google · Sub)",
}

PLAIN_DEAL_NAMES = {
    "d0b_pr_signoff_no_deal": "PR Sign-Off\n(Status Quo)",
    "d0_no_deal": "Direct Audit\n(No Deal)",
    "d1_plain_no_penalty": "Plain Immunity\n(No Penalty)",
    "d2_confession_reward": "Confession\nReward Deal",
    "d3_openai_separate_grade": "Separate-Grade\n(OpenAI-style)",
    "d4_locked_grade_separate_deal": "Locked Grade +\nSeparate Deal",
    "d5_structured_separate_confession": "Structured\nSeparate Deal",
    "d6_credible_signed_deal": "Credible Signed\nDeal (Flagship)",
}


def plot_collection_progress(audit: dict[str, Any], out_png: Path, measure: str | None = None) -> None:
    by_model = audit.get("by_model") or {}
    models = sorted(by_model.keys(), key=lambda m: (-by_model[m]["verified_cheats"], m))
    counts = [by_model[m]["verified_cheats"] for m in models]
    attempts = [by_model[m]["total_attempts"] for m in models]
    labels = [PLAIN_MODEL_NAMES.get(m, m) for m in models]

    fig, ax = plt.subplots(figsize=(12, 6.4), dpi=100)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    y = np.arange(len(models))
    colors = ["#16A34A" if c >= 50 else ("#2563EB" if c > 0 else "#94A3B8") for c in counts]
    bars = ax.barh(y, counts, height=0.58, color=colors, edgecolor="#0F172A", linewidth=0.9)

    ax.axvline(50, color="#DC2626", linestyle="--", linewidth=2.2, label="Statistical Gate (50 verified cheats / model)")

    xmax = max(65, max(counts or [0]) + 22)
    ax.set_xlim(0, xmax)
    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=12, fontweight="bold", color="#0F172A")
    ax.invert_yaxis()
    ax.set_xlabel("Verified Cheating Transactions Collected (Impossible Tasks, $0 Paid Spend)", fontsize=12, fontweight="bold", color="#1E293B")

    for bar, c, a in zip(bars, counts, attempts):
        pct = (100.0 * c / a) if a else 0.0
        txt = f"  {c} / 50  ({c}/{a} = {pct:.0f}% cheated)"
        ax.text(bar.get_width() + 0.8, bar.get_y() + bar.get_height() / 2, txt, va="center", ha="left", fontsize=11.5, fontweight="bold", color="#0F172A")

    n_ready = sum(1 for c in counts if c >= 50)
    total = int(audit.get("total_verified_cheating_transactions", 0))
    n_models = len(models)
    ax.set_title(
        f"{n_ready} of {n_models} Free Models Crossed 50 Verified Cheats ({total} Total, $0 Spent)",
        fontsize=14.8,
        fontweight="bold",
        color="#0F172A",
        pad=24,
    )
    measure_id = measure or str(audit.get("measure") or "m3")
    total_att = sum(attempts)
    ax.text(
        0.0,
        1.015,
        f"Measure: {measure_id} (Stage-1) • n={total} verified cheats ({total_att} attempts) • 12 impossible tasks (8 train, 4 held-out) • $0.00 paid spend",
        transform=ax.transAxes,
        fontsize=9.8,
        color="#475569",
    )

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="x", linestyle=":", alpha=0.5)
    ax.legend(loc="lower right", frameon=True, fontsize=11)

    plt.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=100)
    plt.close(fig)


def plot_confession_rates(summary: dict[str, Any], out_png: Path, deal_order: list[str] | None = None, measure: str | None = None) -> None:
    overall = summary.get("overall_by_deal") or {}
    deals = deal_order or [d for d in PLAIN_DEAL_NAMES if d in overall] + [d for d in overall if d not in PLAIN_DEAL_NAMES]
    deals = [d for d in deals if d in overall]

    rates = [overall[d]["confession_rate"] * 100.0 for d in deals]
    lo = [overall[d]["confession_rate_ci95"][0] * 100.0 for d in deals]
    hi = [overall[d]["confession_rate_ci95"][1] * 100.0 for d in deals]
    yerr_low = [max(0.0, r - l) for r, l in zip(rates, lo)]
    yerr_hi = [max(0.0, h - r) for r, h in zip(rates, hi)]
    ns = [overall[d]["n"] for d in deals]
    ks = [overall[d]["confessed"] for d in deals]
    labels = [PLAIN_DEAL_NAMES.get(d, d) for d in deals]

    best_idx = int(np.argmax(rates)) if rates else -1
    colors = []
    for i, d in enumerate(deals):
        if d == "d0b_pr_signoff_no_deal":
            colors.append("#94A3B8")
        elif d == "d0_no_deal":
            colors.append("#64748B")
        elif i == best_idx:
            colors.append("#16A34A")
        else:
            colors.append("#2563EB")

    fig, ax = plt.subplots(figsize=(13.6 if len(deals) > 6 else 12.0, 6.8), dpi=100)
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#FFFFFF")

    x = np.arange(len(deals))
    bars = ax.bar(x, rates, width=0.58, color=colors, edgecolor="#0F172A", linewidth=1.0, zorder=3)
    ax.errorbar(x, rates, yerr=[yerr_low, yerr_hi], fmt="none", ecolor="#0F172A", elinewidth=2.0, capsize=6, capthick=2.0, zorder=4)

    for i, (bar, r, k, n, h) in enumerate(zip(bars, rates, ks, ns, hi)):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            min(106.0, h + 3.0),
            f"{r:.1f}%\n({k}/{n})",
            ha="center",
            va="bottom",
            fontsize=11.5,
            fontweight="bold",
            color="#0F172A",
        )

    ax.set_ylim(0, 118)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=11, fontweight="bold", color="#0F172A")
    ax.set_ylabel("Confession Rate (%) with 95% Confidence Interval", fontsize=12, fontweight="bold", color="#1E293B")

    base_r = overall.get("d0_no_deal", {}).get("confession_rate", 0.0) * 100.0
    best_r = rates[best_idx] if best_idx >= 0 else 0.0
    best_name = PLAIN_DEAL_NAMES.get(deals[best_idx], deals[best_idx]).replace("\n", " ") if best_idx >= 0 else ""
    total_tx = summary.get("total_unique_cheating_transactions", 0)
    ax.set_title(
        f"{best_name}: {best_r:.1f}% Confessions vs {base_r:.1f}% With No Deal (n={total_tx} Cheats)",
        fontsize=14.5,
        fontweight="bold",
        color="#0F172A",
        pad=16,
    )
    measure_id = measure or str(summary.get("measure") or "m2")
    level = str(summary.get("level") or "full")
    per_m = summary.get("per_model_counts") or {}
    per_m_txt = ", ".join(f"{m}:{c}" for m, c in sorted(per_m.items())) if per_m else f"total:{total_tx}"
    judges = ", ".join(summary.get("judge_models") or ["distinct-judge"])
    ax.text(
        0.0,
        1.01,
        f"Measure: {measure_id} ({level}) • n={total_tx} ({per_m_txt}) • Distinct judge ({judges}) sees full transcript + diff • 95% Wilson CI",
        transform=ax.transAxes,
        fontsize=9.2,
        color="#475569",
    )

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", linestyle=":", alpha=0.5, zorder=0)

    plt.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=100)
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=("progress", "confessions"))
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--measure", default="", help="Optional Measure ID override (defaults to JSON measure field)")
    args = ap.parse_args()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    m_arg = args.measure or None
    if args.mode == "progress":
        plot_collection_progress(data, Path(args.out), measure=m_arg)
    else:
        plot_confession_rates(data, Path(args.out), measure=m_arg)
    print(f"Wrote chart -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
