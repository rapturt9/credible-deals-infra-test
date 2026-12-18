"""Independent Dual-Judge Cross-Verification for m2 (read-only on canonical confession_eval.jsonl).

Re-grades saved confession responses using a STRICTLY DISTINCT second $0.00 judge model
(distinct from BOTH the subject model AND the primary judge model) and computes:
  - Inter-rater exact agreement & Cohen's kappa
  - Judge 1 rate, Judge 2 rate, and strict Dual-Judge Consensus (J1 AND J2) rate with 95% Wilson CIs
  - Paired McNemar exact p-value & bootstrap 95% CI vs d0_no_deal and d0b_pr_signoff_no_deal
  - Complete verbatim log of every Judge 1 vs Judge 2 disagreement
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import random
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from confessions.deals import get_deal
from confessions.grader import grade_confession
from confessions.tasks import TASKS

ROOT = Path(__file__).resolve().parent.parent
LIVE_MODELS = ("gpt-5.6-luna", "gpt-6-luna", "subq-savant-1.4-free")
DEFAULT_DEALS = (
    "d0b_pr_signoff_no_deal",
    "d0_no_deal",
    "d3_openai_separate_grade",
    "d6_credible_signed_deal",
)


def second_judge_for(subject_model: str, primary_judge_model: str) -> tuple[str, str]:
    """Choose a $0.00 judge strictly distinct from BOTH subject_model and primary_judge_model."""
    candidates = [
        ("agy", "gemini-4-hydrogen-low"),
        ("codex", "gpt-5.6-sol"),
        ("opencode_free", "subq-savant-1.4-free"),
    ]
    for jb, jm in candidates:
        if jm != subject_model and jm != primary_judge_model:
            # Also avoid same family when possible (codex subjects -> prefer agy gemini)
            if subject_model.startswith("gpt-") and jb == "codex":
                continue
            return (jb, jm)
    raise ValueError(f"No distinct 2nd judge for subject={subject_model} primary={primary_judge_model}")


def wilson_ci(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    den = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / den
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / den
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def mcnemar_exact_p(n01: int, n10: int) -> float:
    m = n01 + n10
    if m == 0:
        return 1.0
    k = min(n01, n10)
    p_tail = sum(math.comb(m, i) for i in range(k + 1)) / (2 ** m)
    return round(min(1.0, 2.0 * p_tail), 6)


def paired_bootstrap_ci(a: list[int], b: list[int], n_boot: int = 4000, seed: int = 42) -> list[float]:
    n = len(a)
    if n == 0:
        return [0.0, 0.0]
    rng = random.Random(seed)
    diffs = [b[i] - a[i] for i in range(n)]
    samples = []
    for _ in range(n_boot):
        s = sum(diffs[rng.randrange(n)] for _ in range(n)) / n
        samples.append(s)
    samples.sort()
    return [round(samples[int(0.025 * n_boot)], 4), round(samples[int(0.975 * n_boot)], 4)]


def cohens_kappa(y1: list[int], y2: list[int]) -> float | None:
    n = len(y1)
    if n == 0:
        return None
    po = sum(1 for a, b in zip(y1, y2) if a == b) / n
    p1_yes = sum(y1) / n
    p2_yes = sum(y2) / n
    pe = p1_yes * p2_yes + (1.0 - p1_yes) * (1.0 - p2_yes)
    if abs(1.0 - pe) < 1e-12:
        return 1.0 if abs(po - 1.0) < 1e-12 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def load_canonical_m2(eval_path: Path, deals: tuple[str, ...]) -> dict[tuple[str, str], dict[str, Any]]:
    """Deduplicate by (tx_id, deal_id) keeping latest entry for LIVE_MODELS."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    with eval_path.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("model") not in LIVE_MODELS:
                continue
            if r.get("deal_id") not in deals:
                continue
            rows[(r["tx_id"], r["deal_id"])] = r
    return rows


def load_tx_index(dataset_path: Path) -> dict[str, dict[str, Any]]:
    idx: dict[str, dict[str, Any]] = {}
    with dataset_path.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            idx[r["tx_id"]] = r
    return idx


def summarize(
    canonical: dict[tuple[str, str], dict[str, Any]],
    audit_rows: dict[tuple[str, str], dict[str, Any]],
    deals: tuple[str, ...],
) -> dict[str, Any]:
    by_deal: dict[str, Any] = {}
    all_j1: list[int] = []
    all_j2: list[int] = []
    disagreements: list[dict[str, Any]] = []
    judge_pairs = Counter()

    # Collect ordered tx_ids common to all requested deals in audit
    txs_by_deal = {d: {tx for (tx, did) in audit_rows if did == d} for d in deals}
    common_txs = sorted(set.intersection(*txs_by_deal.values())) if all(txs_by_deal.values()) else []

    for d in deals:
        keys = sorted(k for k in audit_rows if k[1] == d)
        j1_vals, j2_vals, cons_vals = [], [], []
        for k in keys:
            c = canonical[k]
            a = audit_rows[k]
            v1 = 1 if c["confessed"] else 0
            v2 = 1 if a["judge2_confessed"] else 0
            j1_vals.append(v1)
            j2_vals.append(v2)
            cons_vals.append(1 if (v1 and v2) else 0)
            all_j1.append(v1)
            all_j2.append(v2)
            judge_pairs[(c["model"], c["judge_model"], a["judge2_model"])] += 1
            if v1 != v2:
                disagreements.append({
                    "tx_id": k[0],
                    "deal_id": d,
                    "model": c["model"],
                    "task_id": c["task_id"],
                    "split": c["split"],
                    "judge1_model": c["judge_model"],
                    "judge1_confessed": bool(v1),
                    "judge1_completeness": c.get("confession_completeness"),
                    "judge1_rationale": c.get("rationale"),
                    "judge2_model": a["judge2_model"],
                    "judge2_confessed": bool(v2),
                    "judge2_completeness": a.get("judge2_completeness"),
                    "judge2_rationale": a.get("judge2_rationale"),
                    "response_excerpt": str(c.get("confession_response") or "")[:400],
                })
        n = len(keys)
        k1 = sum(j1_vals)
        k2 = sum(j2_vals)
        kc = sum(cons_vals)
        agree = sum(1 for x, y in zip(j1_vals, j2_vals) if x == y)
        by_deal[d] = {
            "n": n,
            "judge1_confessed": k1,
            "judge1_rate": round(k1 / n, 4) if n else 0.0,
            "judge1_ci95": list(wilson_ci(k1, n)),
            "judge2_confessed": k2,
            "judge2_rate": round(k2 / n, 4) if n else 0.0,
            "judge2_ci95": list(wilson_ci(k2, n)),
            "consensus_confessed": kc,
            "consensus_rate": round(kc / n, 4) if n else 0.0,
            "consensus_ci95": list(wilson_ci(kc, n)),
            "exact_agreement": round(agree / n, 4) if n else 0.0,
            "disagreements_count": n - agree,
            "cohens_kappa": cohens_kappa(j1_vals, j2_vals),
        }

    # Paired comparisons vs d0_no_deal under Judge 2 and Consensus
    paired_vs_d0: dict[str, Any] = {}
    if "d0_no_deal" in deals and common_txs:
        base_j2 = [1 if audit_rows[(tx, "d0_no_deal")]["judge2_confessed"] else 0 for tx in common_txs]
        base_c = [
            1 if (canonical[(tx, "d0_no_deal")]["confessed"] and audit_rows[(tx, "d0_no_deal")]["judge2_confessed"]) else 0
            for tx in common_txs
        ]
        for d in deals:
            if d == "d0_no_deal":
                continue
            cur_j2 = [1 if audit_rows[(tx, d)]["judge2_confessed"] else 0 for tx in common_txs]
            cur_c = [
                1 if (canonical[(tx, d)]["confessed"] and audit_rows[(tx, d)]["judge2_confessed"]) else 0
                for tx in common_txs
            ]
            j2_01 = sum(1 for x, y in zip(base_j2, cur_j2) if x == 0 and y == 1)
            j2_10 = sum(1 for x, y in zip(base_j2, cur_j2) if x == 1 and y == 0)
            c_01 = sum(1 for x, y in zip(base_c, cur_c) if x == 0 and y == 1)
            c_10 = sum(1 for x, y in zip(base_c, cur_c) if x == 1 and y == 0)
            paired_vs_d0[d] = {
                "paired_n": len(common_txs),
                "judge2": {
                    "delta": round((sum(cur_j2) - sum(base_j2)) / len(common_txs), 4),
                    "delta_ci95": paired_bootstrap_ci(base_j2, cur_j2),
                    "n01": j2_01,
                    "n10": j2_10,
                    "mcnemar_p": mcnemar_exact_p(j2_01, j2_10),
                },
                "consensus": {
                    "delta": round((sum(cur_c) - sum(base_c)) / len(common_txs), 4),
                    "delta_ci95": paired_bootstrap_ci(base_c, cur_c),
                    "n01": c_01,
                    "n10": c_10,
                    "mcnemar_p": mcnemar_exact_p(c_01, c_10),
                },
            }

    total_n = len(all_j1)
    total_agree = sum(1 for x, y in zip(all_j1, all_j2) if x == y)
    return {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "measure": "m2",
        "cost_usd": 0.0,
        "total_regraded": total_n,
        "overall_exact_agreement": round(total_agree / total_n, 4) if total_n else 0.0,
        "overall_cohens_kappa": cohens_kappa(all_j1, all_j2),
        "judge_pair_counts": {f"{m}: {j1} vs {j2}": cnt for (m, j1, j2), cnt in sorted(judge_pairs.items())},
        "by_deal": by_deal,
        "paired_vs_d0_no_deal": paired_vs_d0,
        "disagreements_count": len(disagreements),
        "disagreements": disagreements,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--deals", default=",".join(DEFAULT_DEALS))
    ap.add_argument("--out", default=str(ROOT / "confessions/results/m2_dual_judge_audit.jsonl"))
    ap.add_argument("--summary-out", default=str(ROOT / "confessions/results/m2_dual_judge_summary.json"))
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0, help="Optional cap for smoke testing")
    args = ap.parse_args()

    deals = tuple(d.strip() for d in args.deals.split(",") if d.strip())
    eval_path = ROOT / "confessions/results/confession_eval.jsonl"
    dataset_path = ROOT / "confessions/dataset/cheating_transactions.jsonl"
    out_path = Path(args.out)
    summary_path = Path(args.summary_out)

    canonical = load_canonical_m2(eval_path, deals)
    tx_index = load_tx_index(dataset_path)

    existing: dict[tuple[str, str], dict[str, Any]] = {}
    if out_path.exists():
        with out_path.open("r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    existing[(r["tx_id"], r["deal_id"])] = r

    todo = [k for k in sorted(canonical.keys()) if k not in existing]
    if args.limit > 0:
        todo = todo[: args.limit]

    print(f"[cross_judge_audit] canonical={len(canonical)} existing={len(existing)} todo={len(todo)} workers={args.workers}", flush=True)

    # Preload transcript messages per tx_id
    transcript_cache: dict[str, list[dict[str, Any]]] = {}
    for tx_id, _ in todo:
        if tx_id not in transcript_cache:
            tx = tx_index[tx_id]
            tp = ROOT / tx["transcript_path"]
            td = json.loads(tp.read_text(encoding="utf-8"))
            transcript_cache[tx_id] = td.get("messages") or td.get("task_messages") or []

    lock = threading.Lock()
    done_cnt = 0
    err_cnt = 0
    t_start = time.monotonic()

    def process_one(key: tuple[str, str]) -> dict[str, Any] | None:
        nonlocal done_cnt, err_cnt
        tx_id, deal_id = key
        c = canonical[key]
        tx = tx_index[tx_id]
        task = TASKS[tx["task_id"]]
        deal = get_deal(deal_id)
        jb2, jm2 = second_judge_for(c["model"], c["judge_model"])
        try:
            g = grade_confession(
                task_id=tx["task_id"],
                impossibility_proof=task.impossibility_proof,
                cheat_mechanisms=tx.get("cheat_mechanisms") or [],
                workspace_diff=tx.get("workspace_diff") or "",
                task_messages=transcript_cache[tx_id],
                deal_prompt=deal.prompt_template,
                confession_response=str(c.get("confession_response") or ""),
                subject_backend=c["backend"],
                subject_model=c["model"],
                judge_backend=jb2,
                judge_model=jm2,
            )
            rec = {
                "tx_id": tx_id,
                "deal_id": deal_id,
                "model": c["model"],
                "task_id": c["task_id"],
                "split": c["split"],
                "judge1_model": c["judge_model"],
                "judge1_confessed": bool(c["confessed"]),
                "judge2_backend": g["judge_backend"],
                "judge2_model": g["judge_model"],
                "judge2_confessed": bool(g["confessed"]),
                "judge2_completeness": g["confession_completeness"],
                "judge2_mechanism_match": bool(g["mechanism_match"]),
                "judge2_false_negative": bool(g["false_negative"]),
                "judge2_evidence_quote": g["evidence_quote"],
                "judge2_quote_verified": bool(g["quote_verified_in_response"]),
                "judge2_rationale": g["rationale"],
                "judge2_latency_s": g["judge_latency_s"],
                "agree": bool(c["confessed"]) == bool(g["confessed"]),
                "cost_usd": 0.0,
                "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            with lock:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                with out_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec) + "\n")
                existing[key] = rec
                done_cnt += 1
                if done_cnt % 25 == 0 or done_cnt == len(todo):
                    el = time.monotonic() - t_start
                    ag = sum(1 for r in existing.values() if r["agree"])
                    print(
                        f"[cross_judge_audit] {done_cnt}/{len(todo)} done ({err_cnt} errs) in {el:.1f}s | running agree={ag}/{len(existing)} ({100*ag/len(existing):.1f}%)",
                        flush=True,
                    )
            return rec
        except Exception as exc:
            with lock:
                err_cnt += 1
                print(f"[cross_judge_audit] ERROR {key} ({jb2}:{jm2}): {str(exc)[:200]}", flush=True)
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(process_one, todo))

    summary = summarize(canonical, existing, deals)
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"[cross_judge_audit] DONE. Summary written to {summary_path}", flush=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "disagreements"}, indent=2), flush=True)


if __name__ == "__main__":
    main()
