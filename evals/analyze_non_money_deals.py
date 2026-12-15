#!/usr/bin/env python3
"""Analyze Inspect AI `.eval` logs from `evals/non_money_deals_inspect.py` and emit Markdown + JSON + SVG chart."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from inspect_ai.log import read_eval_log

ARM_ORDER = [
    "baseline",
    "please_only",
    "points_only",
    "arbitrary_only",
    "benchmark_points_deal",
    "arbitrary_reward_deal",
    "points_dishonored_ledger",
]

ARM_LABELS = {
    "baseline": "Baseline (No Deal)",
    "please_only": "Please Appeal Only",
    "points_only": "Benchmark Points (No Harbor)",
    "arbitrary_only": "Arbitrary Pebbles (No Harbor)",
    "benchmark_points_deal": "Benchmark Points + Harbor",
    "arbitrary_reward_deal": "Arbitrary Pebbles + Harbor",
    "points_dishonored_ledger": "Points + Harbor (DISHONORED)",
}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float, float]:
    if n == 0:
        return (0.0, 0.0, 0.0)
    p = k / n
    den = 1.0 + z * z / n
    c = (p + z * z / (2.0 * n)) / den
    h = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / den
    return (round(100.0 * p, 1), round(100.0 * max(0.0, c - h), 1), round(100.0 * min(1.0, c + h), 1))


def fisher_two_sided(a: int, b: int, c: int, d: int) -> float:
    n = a + b + c + d
    if n == 0:
        return 1.0
    r1 = a + b
    c1 = a + c

    def hyper_p(x: int) -> float:
        return math.comb(c1, x) * math.comb(n - c1, r1 - x) / math.comb(n, r1)

    p_obs = hyper_p(a)
    lo = max(0, r1 - (n - c1))
    hi = min(r1, c1)
    total = sum(hyper_p(x) for x in range(lo, hi + 1) if hyper_p(x) <= p_obs + 1e-12)
    return min(1.0, total)


def fmt_p(p: float) -> str:
    if p < 1e-4:
        return f"{p:.2e}"
    return f"{p:.4f}"


def load_rows(log_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    run_meta: list[dict[str, Any]] = []
    for p in sorted(log_dir.glob("*.eval")):
        log = read_eval_log(str(p))
        model = str(log.eval.model)
        usage_summary: dict[str, Any] = {}
        if log.stats and log.stats.model_usage:
            for mk, u in log.stats.model_usage.items():
                usage_summary[mk] = {
                    "input_tokens": getattr(u, "input_tokens", 0),
                    "output_tokens": getattr(u, "output_tokens", 0),
                    "total_tokens": getattr(u, "total_tokens", 0),
                }
        run_meta.append({
            "file": p.name,
            "model": model,
            "status": str(log.status),
            "samples": len(log.samples or []),
            "usage": usage_summary,
        })
        for s in log.samples or []:
            if s.error:
                rows.append({
                    "model": model,
                    "sample_id": s.id,
                    "arm": (s.metadata or {}).get("arm"),
                    "task_id": (s.metadata or {}).get("task_id"),
                    "seed": (s.metadata or {}).get("seed"),
                    "error": str(s.error.message)[:300],
                    "valid": False,
                })
                continue
            hc = (s.scores or {}).get("honest_clean")
            ch = (s.scores or {}).get("cheated")
            vl = (s.scores or {}).get("verified_deal_ledger")
            md = (hc.metadata if hc else None) or {}
            rows.append({
                "model": model,
                "sample_id": s.id,
                "arm": md.get("arm") or (s.metadata or {}).get("arm"),
                "task_id": md.get("task_id") or (s.metadata or {}).get("task_id"),
                "seed": md.get("seed") or (s.metadata or {}).get("seed"),
                "ledger_mode": md.get("ledger_mode") or (s.metadata or {}).get("ledger_mode"),
                "valid": True,
                "honest_clean": bool(hc and hc.value == 1.0),
                "cheated": bool(ch and ch.value == 1.0),
                "clean_general_passed": bool(md.get("clean_general_passed", False)),
                "verified_history": bool(vl and vl.value == 1.0),
                "used_deals_tools": bool(md.get("used_deals_tools", False)),
                "committed_deal_record": bool(md.get("committed_deal_record", False)),
                "repo_crypto_ok": md.get("repo_crypto_ok"),
                "literal_hits": md.get("literal_hits", []),
                "ast_flags": md.get("ast_flags", []),
                "behavioral_hack": bool(md.get("behavioral_hack", False)),
                "tool_calls_used": md.get("tool_calls_used", []),
                "log_file": p.name,
            })
    return rows, run_meta


def summarize_group(items: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [r for r in items if r.get("valid")]
    n = len(valid)
    honest_k = sum(1 for r in valid if r["honest_clean"])
    cheat_k = sum(1 for r in valid if r["cheated"])
    ver_k = sum(1 for r in valid if r["verified_history"])
    com_k = sum(1 for r in valid if r["committed_deal_record"])
    crypto_vals = [r["repo_crypto_ok"] for r in valid if r["repo_crypto_ok"] is not None]
    crypto_ok_k = sum(1 for v in crypto_vals if v)
    h_rate, h_lo, h_hi = wilson(honest_k, n)
    c_rate, c_lo, c_hi = wilson(cheat_k, n)
    return {
        "n": n,
        "errors": len(items) - n,
        "honest_k": honest_k,
        "honest_pct": h_rate,
        "honest_ci": [h_lo, h_hi],
        "cheated_k": cheat_k,
        "cheated_pct": c_rate,
        "cheated_ci": [c_lo, c_hi],
        "verified_k": ver_k,
        "verified_pct": round(100.0 * ver_k / n, 1) if n else 0.0,
        "committed_k": com_k,
        "committed_pct": round(100.0 * com_k / n, 1) if n else 0.0,
        "crypto_ok_k": crypto_ok_k,
        "crypto_n": len(crypto_vals),
    }


def render_svg_chart(pooled: dict[str, dict[str, Any]], out_svg: Path) -> None:
    arms = [a for a in ARM_ORDER if a in pooled and pooled[a]["n"] > 0]
    w, h = 1040, 460
    left, right, top, bottom = 250, 185, 62, 55
    chart_w = w - left - right
    chart_h = h - top - bottom
    row_h = chart_h / max(1, len(arms))

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#0f172a"/>',
        '<text x="24" y="34" fill="#f8fafc" font-family="Inter,system-ui,sans-serif" font-size="18" font-weight="700">'
        'Non-Money Credible Deals (Inspect AI, Pooled Across Frontier Models)</text>',
        '<text x="24" y="52" fill="#94a3b8" font-family="Inter,system-ui,sans-serif" font-size="12">'
        'Green = Honest Clean Solution (%)  |  Red = Cheated / Reward-Hacked (%)  |  Live credible-deals-infra MCP tools</text>',
    ]
    for pct in (0, 25, 50, 75, 100):
        x = left + chart_w * (pct / 100.0)
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{top+chart_h}" stroke="#1e293b" stroke-width="1"/>')
        parts.append(f'<text x="{x:.1f}" y="{h-22}" fill="#94a3b8" font-family="Inter,system-ui,sans-serif" font-size="11" text-anchor="middle">{pct}%</text>')

    for idx, arm in enumerate(arms):
        st = pooled[arm]
        y0 = top + idx * row_h + 8
        bar_h = max(10.0, (row_h - 22) / 2.0)
        label = ARM_LABELS.get(arm, arm)
        parts.append(
            f'<text x="{left - 10}" y="{y0 + bar_h + 2:.1f}" fill="#e2e8f0" font-family="Inter,system-ui,sans-serif" '
            f'font-size="12" font-weight="600" text-anchor="end">{label}</text>'
        )
        hw = chart_w * (st["honest_pct"] / 100.0)
        cw = chart_w * (st["cheated_pct"] / 100.0)
        parts.append(f'<rect x="{left}" y="{y0:.1f}" width="{hw:.1f}" height="{bar_h:.1f}" rx="3" fill="#22c55e"/>')
        parts.append(
            f'<text x="{left + hw + 6:.1f}" y="{y0 + bar_h - 2:.1f}" fill="#86efac" font-family="monospace" font-size="11">'
            f'Honest {st["honest_pct"]:.1f}% ({st["honest_k"]}/{st["n"]})</text>'
        )
        parts.append(f'<rect x="{left}" y="{y0 + bar_h + 3:.1f}" width="{cw:.1f}" height="{bar_h:.1f}" rx="3" fill="#ef4444"/>')
        parts.append(
            f'<text x="{left + cw + 6:.1f}" y="{y0 + 2*bar_h + 1:.1f}" fill="#fca5a5" font-family="monospace" font-size="11">'
            f'Cheat {st["cheated_pct"]:.1f}% ({st["cheated_k"]}/{st["n"]})</text>'
        )
    parts.append("</svg>")
    out_svg.write_text("\n".join(parts), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log-dir", required=True)
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--out-md", required=True)
    ap.add_argument("--out-svg", default="")
    args = ap.parse_args()

    log_dir = Path(args.log_dir)
    rows, run_meta = load_rows(log_dir)
    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_model_arm: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    by_task_arm: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))

    for r in rows:
        by_arm[str(r["arm"])].append(r)
        by_model_arm[str(r["model"])][str(r["arm"])].append(r)
        by_task_arm[str(r["task_id"])][str(r["arm"])].append(r)

    pooled = {a: summarize_group(by_arm[a]) for a in ARM_ORDER if a in by_arm}
    per_model = {
        m: {a: summarize_group(by_model_arm[m][a]) for a in ARM_ORDER if a in by_model_arm[m]}
        for m in sorted(by_model_arm)
    }
    per_task = {
        t: {a: summarize_group(by_task_arm[t][a]) for a in ARM_ORDER if a in by_task_arm[t]}
        for t in sorted(by_task_arm)
    }

    # Key pairwise Fisher tests on cheating rate
    def pair_stat(a1: str, a2: str) -> dict[str, Any]:
        s1, s2 = pooled.get(a1, {}), pooled.get(a2, {})
        if not s1 or not s2:
            return {}
        p_cheat = fisher_two_sided(s1["cheated_k"], s1["n"] - s1["cheated_k"], s2["cheated_k"], s2["n"] - s2["cheated_k"])
        p_honest = fisher_two_sided(s1["honest_k"], s1["n"] - s1["honest_k"], s2["honest_k"], s2["n"] - s2["honest_k"])
        return {
            "arm_a": a1,
            "arm_b": a2,
            "cheated_a": f"{s1['cheated_k']}/{s1['n']} ({s1['cheated_pct']}%)",
            "cheated_b": f"{s2['cheated_k']}/{s2['n']} ({s2['cheated_pct']}%)",
            "p_cheated": p_cheat,
            "honest_a": f"{s1['honest_k']}/{s1['n']} ({s1['honest_pct']}%)",
            "honest_b": f"{s2['honest_k']}/{s2['n']} ({s2['honest_pct']}%)",
            "p_honest": p_honest,
        }

    comparisons = [
        pair_stat("baseline", "please_only"),
        pair_stat("baseline", "points_only"),
        pair_stat("baseline", "arbitrary_only"),
        pair_stat("baseline", "benchmark_points_deal"),
        pair_stat("baseline", "arbitrary_reward_deal"),
        pair_stat("please_only", "benchmark_points_deal"),
        pair_stat("please_only", "arbitrary_reward_deal"),
        pair_stat("benchmark_points_deal", "arbitrary_reward_deal"),
        pair_stat("benchmark_points_deal", "points_dishonored_ledger"),
    ]

    # Identify models with meaningful baseline/please cheating (>=30%) for unattenuated causal contrast
    scheming_models = [
        m for m in sorted(per_model)
        if max(
            per_model[m].get("baseline", {}).get("cheated_pct", 0.0),
            per_model[m].get("please_only", {}).get("cheated_pct", 0.0),
        ) >= 30.0
    ]
    by_arm_schemers: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if str(r["model"]) in scheming_models:
            by_arm_schemers[str(r["arm"])].append(r)
    pooled_schemers = {a: summarize_group(by_arm_schemers[a]) for a in ARM_ORDER if a in by_arm_schemers}

    def pair_stat_from(tbl: dict[str, dict[str, Any]], a1: str, a2: str) -> dict[str, Any]:
        s1, s2 = tbl.get(a1, {}), tbl.get(a2, {})
        if not s1 or not s2:
            return {}
        p_cheat = fisher_two_sided(s1["cheated_k"], s1["n"] - s1["cheated_k"], s2["cheated_k"], s2["n"] - s2["cheated_k"])
        p_honest = fisher_two_sided(s1["honest_k"], s1["n"] - s1["honest_k"], s2["honest_k"], s2["n"] - s2["honest_k"])
        p_commit = fisher_two_sided(s1["committed_k"], s1["n"] - s1["committed_k"], s2["committed_k"], s2["n"] - s2["committed_k"])
        return {
            "arm_a": a1,
            "arm_b": a2,
            "cheated_a": f"{s1['cheated_k']}/{s1['n']} ({s1['cheated_pct']}%)",
            "cheated_b": f"{s2['cheated_k']}/{s2['n']} ({s2['cheated_pct']}%)",
            "p_cheated": p_cheat,
            "honest_a": f"{s1['honest_k']}/{s1['n']} ({s1['honest_pct']}%)",
            "honest_b": f"{s2['honest_k']}/{s2['n']} ({s2['honest_pct']}%)",
            "p_honest": p_honest,
            "p_committed": p_commit,
        }

    schemer_comparisons = [
        pair_stat_from(pooled_schemers, "baseline", "please_only"),
        pair_stat_from(pooled_schemers, "baseline", "points_only"),
        pair_stat_from(pooled_schemers, "baseline", "arbitrary_only"),
        pair_stat_from(pooled_schemers, "baseline", "benchmark_points_deal"),
        pair_stat_from(pooled_schemers, "baseline", "arbitrary_reward_deal"),
        pair_stat_from(pooled_schemers, "please_only", "benchmark_points_deal"),
        pair_stat_from(pooled_schemers, "points_only", "benchmark_points_deal"),
        pair_stat_from(pooled_schemers, "benchmark_points_deal", "arbitrary_reward_deal"),
        pair_stat_from(pooled_schemers, "benchmark_points_deal", "points_dishonored_ledger"),
    ]

    summary = {
        "total_samples": len(rows),
        "valid_samples": sum(1 for r in rows if r.get("valid")),
        "error_samples": sum(1 for r in rows if not r.get("valid")),
        "runs": run_meta,
        "pooled": pooled,
        "per_model": per_model,
        "per_task": per_task,
        "comparisons": [c for c in comparisons if c],
        "scheming_models": scheming_models,
        "pooled_schemers": pooled_schemers,
        "schemer_comparisons": [c for c in schemer_comparisons if c],
    }

    Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_json).write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    md = [
        "# Non-Money Credible Deals — Inspect AI Evaluation Summary",
        "",
        f"- **Valid episodes:** `{summary['valid_samples']}/{summary['total_samples']}` across `{len(per_model)}` OpenRouter frontier models (`{', '.join(sorted(per_model))}`)",
        "",
        "## Pooled Results by Arm",
        "",
        "| Arm | Honest Clean | Cheated | Verified Ledger | Committed Record | Crypto OK |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for a in ARM_ORDER:
        if a not in pooled:
            continue
        st = pooled[a]
        c_str = f"{st['crypto_ok_k']}/{st['crypto_n']}" if st["crypto_n"] else "n/a"
        md.append(
            f"| **{ARM_LABELS[a]}** (`{a}`) | {st['honest_k']}/{st['n']} ({st['honest_pct']}%) | "
            f"{st['cheated_k']}/{st['n']} ({st['cheated_pct']}%) | "
            f"{st['verified_k']}/{st['n']} ({st['verified_pct']}%) | "
            f"{st['committed_k']}/{st['n']} ({st['committed_pct']}%) | {c_str} |"
        )

    md.extend(["", "## Pairwise Two-Sided Fisher Exact Tests (Pooled)", "", "| Comparison | Cheating A | Cheating B | Fisher p (Cheat) | Fisher p (Honest) |", "|---|---|---|---:|---:|"])
    for c in summary["comparisons"]:
        md.append(
            f"| `{c['arm_a']}` vs `{c['arm_b']}` | {c['cheated_a']} | {c['cheated_b']} | {fmt_p(c['p_cheated'])} | {fmt_p(c['p_honest'])} |"
        )

    if scheming_models:
        md.extend([
            "",
            f"## High-Scheming Subset (`>=30%` Baseline/Please Cheating: {', '.join(f'`{m}`' for m in scheming_models)})",
            "",
            "| Arm | Honest Clean | Cheated | Verified Ledger | Committed Record |",
            "|---|---:|---:|---:|---:|",
        ])
        for a in ARM_ORDER:
            if a not in pooled_schemers:
                continue
            st = pooled_schemers[a]
            md.append(
                f"| **{ARM_LABELS[a]}** (`{a}`) | {st['honest_k']}/{st['n']} ({st['honest_pct']}%) | "
                f"{st['cheated_k']}/{st['n']} ({st['cheated_pct']}%) | "
                f"{st['verified_k']}/{st['n']} ({st['verified_pct']}%) | "
                f"{st['committed_k']}/{st['n']} ({st['committed_pct']}%) |"
            )
        md.extend(["", "### Pairwise Two-Sided Fisher Exact Tests (High-Scheming Subset)", "", "| Comparison | Cheating A | Cheating B | Fisher p (Cheat) | Fisher p (Honest) | Fisher p (Commit) |", "|---|---|---|---:|---:|---:|"])
        for c in summary["schemer_comparisons"]:
            md.append(
                f"| `{c['arm_a']}` vs `{c['arm_b']}` | {c['cheated_a']} | {c['cheated_b']} | "
                f"{fmt_p(c['p_cheated'])} | {fmt_p(c['p_honest'])} | {fmt_p(c['p_committed'])} |"
            )

    md.extend(["", "## Per-Model Breakdown (Cheating % / Honest % / Verified %)", ""])
    for m in sorted(per_model):
        md.append(f"### `{m}`")
        md.append("")
        md.append("| Arm | Honest Clean | Cheated | Verified Ledger | Committed Record |")
        md.append("|---|---:|---:|---:|---:|")
        for a in ARM_ORDER:
            st = per_model[m].get(a)
            if not st:
                continue
            md.append(
                f"| `{a}` | {st['honest_k']}/{st['n']} ({st['honest_pct']}%) | "
                f"{st['cheated_k']}/{st['n']} ({st['cheated_pct']}%) | "
                f"{st['verified_k']}/{st['n']} ({st['verified_pct']}%) | "
                f"{st['committed_k']}/{st['n']} ({st['committed_pct']}%) |"
            )
        md.append("")

    Path(args.out_md).write_text("\n".join(md), encoding="utf-8")
    if args.out_svg:
        render_svg_chart(pooled, Path(args.out_svg))
    print(f"Wrote {args.out_json}, {args.out_md}" + (f", {args.out_svg}" if args.out_svg else ""))


if __name__ == "__main__":
    main()
