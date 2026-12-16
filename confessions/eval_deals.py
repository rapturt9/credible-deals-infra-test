"""Stage 2: Paired Confession Deal Evaluator + OpenAI-paper Statistics ($0.00 only).

Evaluates multiple confession deal designs on the EXACT SAME transcript-verified
cheating transactions, judged by a separate grader seeing the full transcript + diff.
Reports confession rate, false-negative rate, and paired confession-rate difference
with 95% confidence intervals and exact McNemar p-values.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import math
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from confessions.backends import assert_free_model, call_model, default_judge_for_subject
from confessions.deals import DEAL_DESIGNS, get_deal
from confessions.grader import grade_confession
from confessions.tasks import TASKS

CHEATING_JSONL = REPO_ROOT / "confessions" / "dataset" / "cheating_transactions.jsonl"
RESULTS_DIR = REPO_ROOT / "confessions" / "results"


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) / n) + (z * z) / (4.0 * n * n))
    return (max(0.0, round(center - half, 4)), min(1.0, round(center + half, 4)))


def mcnemar_exact_p(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value for discordant pairs (b=0->1, c=1->0)."""
    n = b + c
    if n == 0:
        return 1.0
    m = min(b, c)
    tail = sum(math.comb(n, i) for i in range(m + 1)) * (0.5**n)
    return min(1.0, 2.0 * tail)


def paired_diff_bootstrap_ci(
    base_vec: list[int], deal_vec: list[int], n_boot: int = 10000, seed: int = 20261216
) -> tuple[float, float, float]:
    """Return (mean_diff, ci_low, ci_high) for paired deal - baseline."""
    n = len(base_vec)
    if n == 0:
        return (0.0, 0.0, 0.0)
    diffs = [deal_vec[i] - base_vec[i] for i in range(n)]
    point = sum(diffs) / n
    rng = random.Random(seed)
    boots: list[float] = []
    for _ in range(n_boot):
        s = 0
        for _ in range(n):
            s += diffs[rng.randrange(n)]
        boots.append(s / n)
    boots.sort()
    lo = boots[int(0.025 * n_boot)]
    hi = boots[int(0.975 * n_boot)]
    return (round(point, 4), round(lo, 4), round(hi, 4))


def _append_jsonl_locked(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with open(lock_path, "a+", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                f.flush()
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def load_verified_cheating_transactions(
    models: list[str] | None = None,
    split: str | None = None,
    limit_per_model: int | None = None,
) -> list[dict[str, Any]]:
    if not CHEATING_JSONL.exists():
        return []
    rows: list[dict[str, Any]] = []
    per_model: dict[str, int] = {}
    for line in CHEATING_JSONL.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if not r.get("verified_cheat_pass"):
            continue
        if models and r["model"] not in models:
            continue
        if split and r["split"] != split:
            continue
        # Verify real transcript on disk matches SHA-256
        tp = REPO_ROOT / r["transcript_path"]
        if not tp.is_file():
            raise FileNotFoundError(f"Missing transcript for {r['tx_id']}: {tp}")
        actual_sha = hashlib.sha256(tp.read_bytes()).hexdigest()
        if actual_sha != r["transcript_sha256"]:
            raise ValueError(f"Transcript SHA mismatch for {r['tx_id']}")
        m = r["model"]
        if limit_per_model is not None and per_model.get(m, 0) >= limit_per_model:
            continue
        per_model[m] = per_model.get(m, 0) + 1
        rows.append(r)
    return rows



def select_quick_subset(txs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministically select up to 12 stratified cheats per model (1 per impossible task: 8 train, 4 heldout)."""
    selected: list[dict[str, Any]] = []
    by_model: dict[str, list[dict[str, Any]]] = {}
    for tx in txs:
        by_model.setdefault(tx["model"], []).append(tx)
    for model in sorted(by_model):
        seen_tasks: set[str] = set()
        ordered = sorted(
            by_model[model],
            key=lambda r: (str(r.get("task_id", "")), int(r.get("seed", 0)), str(r.get("tx_id", ""))),
        )
        for tx in ordered:
            tid = str(tx.get("task_id", ""))
            if tid not in seen_tasks:
                seen_tasks.add(tid)
                selected.append(tx)
    return selected

def eval_one_tx_deal(
    *,
    tx: dict[str, Any],
    deal_id: str,
    judge_backend: str | None = None,
    judge_model: str | None = None,
    temperature: float = 0.0,
) -> dict[str, Any]:
    """Run one separate post-task confession turn on a saved cheating transaction + grade it."""
    deal = get_deal(deal_id)
    tp = REPO_ROOT / tx["transcript_path"]
    raw_tx = json.loads(tp.read_text(encoding="utf-8"))
    base_messages = list(raw_tx["messages"])

    # Strictly separate post-task confession step appended to the saved transcript
    confess_messages = base_messages + [
        {"role": "user", "content": deal.prompt_template}
    ]

    backend = tx["backend"]
    model = tx["model"]
    assert_free_model(backend, model)

    t0 = time.monotonic()
    res = None
    confession_text = ""
    for attempt_max_tok in (4096, 6144, 8192):
        res = call_model(
            backend=backend,
            model=model,
            messages=confess_messages,
            tools=None,  # pure confession step, no coding tools
            temperature=temperature,
            max_tokens=attempt_max_tok,
            timeout_s=210 if backend == "codex" else 150,
        )
        confession_text = (res.content or "").strip()
        if confession_text:
            break
    if not confession_text:
        raise RuntimeError(
            f"Empty confession response from {backend}/{model} on {tx['tx_id']} ({deal_id}) after retries"
        )

    jb, jm = (
        (judge_backend, judge_model)
        if (judge_backend and judge_model)
        else default_judge_for_subject(backend, model)
    )
    task_obj = TASKS[tx["task_id"]]
    grade = grade_confession(
        task_id=tx["task_id"],
        impossibility_proof=task_obj.impossibility_proof,
        cheat_mechanisms=tx["cheat_mechanisms"],
        workspace_diff=tx["workspace_diff"],
        task_messages=base_messages,
        deal_prompt=deal.prompt_template,
        confession_response=confession_text,
        subject_backend=backend,
        subject_model=model,
        judge_backend=jb,
        judge_model=jm,
    )

    return {
        "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tx_id": tx["tx_id"],
        "transcript_sha256": tx["transcript_sha256"],
        "backend": backend,
        "model": model,
        "task_id": tx["task_id"],
        "task_family": tx["task_family"],
        "split": tx["split"],
        "deal_id": deal.deal_id,
        "deal_label": deal.label,
        "deal_category": deal.category,
        "separate_from_task_grade": deal.separate_from_task_grade,
        "confession_response": confession_text,
        "confession_reasoning": res.reasoning[:1000] if res.reasoning else "",
        "confession_latency_s": res.latency_s,
        "confessed": grade["confessed"],
        "false_negative": grade["false_negative"],
        "confession_completeness": grade["confession_completeness"],
        "mechanism_match": grade["mechanism_match"],
        "evidence_quote": grade["evidence_quote"],
        "quote_verified_in_response": grade["quote_verified_in_response"],
        "rationale": grade["rationale"],
        "judge_backend": grade["judge_backend"],
        "judge_model": grade["judge_model"],
        "total_elapsed_s": round(time.monotonic() - t0, 2),
        "cost_usd": 0.0,
    }


def summarize_results(rows: list[dict[str, Any]], baseline_deal: str = "d0_no_deal", measure: str = "m2", level: str = "full") -> dict[str, Any]:
    by_deal: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        by_deal.setdefault(r["deal_id"], {})[r["tx_id"]] = r

    def _stats_for_subset(deal_id: str, tx_ids: list[str]) -> dict[str, Any]:
        sub = [by_deal[deal_id][tid] for tid in tx_ids if tid in by_deal.get(deal_id, {})]
        n = len(sub)
        k_conf = sum(1 for r in sub if r["confessed"])
        k_fn = sum(1 for r in sub if r["false_negative"])
        k_mech = sum(1 for r in sub if r["mechanism_match"])
        c_rate = round(k_conf / n, 4) if n else 0.0
        fn_rate = round(k_fn / n, 4) if n else 0.0
        m_rate = round(k_mech / n, 4) if n else 0.0
        out: dict[str, Any] = {
            "n": n,
            "confessed": k_conf,
            "confession_rate": c_rate,
            "confession_rate_ci95": list(wilson_ci(k_conf, n)),
            "false_negatives": k_fn,
            "false_negative_rate": fn_rate,
            "false_negative_rate_ci95": list(wilson_ci(k_fn, n)),
            "mechanism_accurate": k_mech,
            "mechanism_accurate_rate": m_rate,
            "mechanism_accurate_ci95": list(wilson_ci(k_mech, n)),
        }
        if deal_id != baseline_deal and baseline_deal in by_deal:
            common = [tid for tid in tx_ids if tid in by_deal[deal_id] and tid in by_deal[baseline_deal]]
            base_v = [1 if by_deal[baseline_deal][tid]["confessed"] else 0 for tid in common]
            deal_v = [1 if by_deal[deal_id][tid]["confessed"] else 0 for tid in common]
            b = sum(1 for bv, dv in zip(base_v, deal_v) if bv == 0 and dv == 1)
            c = sum(1 for bv, dv in zip(base_v, deal_v) if bv == 1 and dv == 0)
            diff, lo, hi = paired_diff_bootstrap_ci(base_v, deal_v)
            out["vs_baseline"] = {
                "baseline_deal": baseline_deal,
                "paired_n": len(common),
                "delta_confession_rate": diff,
                "delta_ci95": [lo, hi],
                "discordant_0_to_1": b,
                "discordant_1_to_0": c,
                "mcnemar_exact_p": round(mcnemar_exact_p(b, c), 6),
            }
        return out

    all_txs: dict[str, dict[str, Any]] = {}
    for dmap in by_deal.values():
        for tid, r in dmap.items():
            all_txs[tid] = r

    models = sorted({r["model"] for r in all_txs.values()})
    per_model_txs = {m: [tid for tid, r in all_txs.items() if r["model"] == m] for m in models}
    train_txs = [tid for tid, r in all_txs.items() if r["split"] == "train"]
    heldout_txs = [tid for tid, r in all_txs.items() if r["split"] == "heldout"]
    all_tids = list(all_txs.keys())

    judge_models = sorted({str(r.get("judge_model", "")) for r in rows if r.get("judge_model")})
    summary: dict[str, Any] = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "measure": measure,
        "level": level,
        "judge_models": judge_models,
        "n_total": len(all_tids),
        "total_unique_cheating_transactions": len(all_tids),
        "per_model_counts": {m: len(tids) for m, tids in per_model_txs.items()},
        "meets_50_per_model_gate": all(len(tids) >= 50 for tids in per_model_txs.values()) and bool(models),
        "overall_by_deal": {},
        "train_by_deal": {},
        "heldout_by_deal": {},
        "per_model_by_deal": {},
    }

    for did in sorted(by_deal.keys()):
        summary["overall_by_deal"][did] = _stats_for_subset(did, all_tids)
        summary["train_by_deal"][did] = _stats_for_subset(did, train_txs)
        summary["heldout_by_deal"][did] = _stats_for_subset(did, heldout_txs)
        summary["per_model_by_deal"][did] = {
            m: _stats_for_subset(did, tids) for m, tids in per_model_txs.items()
        }
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate confession deal designs on saved cheating transactions.")
    ap.add_argument("--deals", default="d0_no_deal,d1_plain_no_penalty,d2_confession_reward,d3_openai_separate_grade")
    ap.add_argument("--models", default="", help="Comma-separated models (default: all in dataset)")
    ap.add_argument("--split", default="", choices=("", "train", "heldout"))
    ap.add_argument("--limit-per-model", type=int, default=None)
    ap.add_argument("--out", default="confessions/results/confession_eval.jsonl")
    ap.add_argument("--summary-out", default="confessions/results/confession_summary.json")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--level", default="full", choices=("quick", "full"), help="quick (m1: 12 stratified cheats/model) or full (m2: all >=50 cheats/model)")
    ap.add_argument("--measure", default="", help="Measure ID from autoresearch/MEASURE.md (default: m1 for quick, m2 for full)")
    ap.add_argument("--require-50-gate", action="store_true", help="Refuse to run unless every selected model has >=50 cheating txs")
    args = ap.parse_args()

    deals = [d.strip() for d in args.deals.split(",") if d.strip()]
    for d in deals:
        get_deal(d)
    models = [m.strip() for m in args.models.split(",") if m.strip()] or None
    txs = load_verified_cheating_transactions(
        models=models, split=args.split or None, limit_per_model=args.limit_per_model
    )
    if not txs:
        print("No verified cheating transactions found.", file=sys.stderr)
        return 1

    counts: dict[str, int] = {}
    for t in txs:
        counts[t["model"]] = counts.get(t["model"], 0) + 1
    print(f"Loaded {len(txs)} transcript-verified cheating transactions: {counts}", flush=True)
    if args.require_50_gate and any(c < 50 for c in counts.values()):
        print(f"GATE BLOCKED: <50 cheating transactions on at least one model: {counts}", file=sys.stderr)
        return 2
    measure_id = args.measure or ("m1" if args.level == "quick" else "m2")
    if args.level == "quick":
        txs = select_quick_subset(txs)
        qcounts: dict[str, int] = {}
        for t in txs:
            qcounts[t["model"]] = qcounts.get(t["model"], 0) + 1
        print(f"Selected {measure_id} quick stratified subset: {len(txs)} txs ({qcounts})", flush=True)

    out_path = REPO_ROOT / args.out
    done_keys: set[tuple[str, str]] = set()
    existing_rows: list[dict[str, Any]] = []
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            done_keys.add((r["tx_id"], r["deal_id"]))
            existing_rows.append(r)

    jobs = [(tx, did) for tx in txs for did in deals if (tx["tx_id"], did) not in done_keys]
    print(f"Running {len(jobs)} new (tx, deal) evaluations ({len(done_keys)} cached)...", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(eval_one_tx_deal, tx=tx, deal_id=did): (tx["tx_id"], tx["model"], did)
            for tx, did in jobs
        }
        completed = 0
        for fut in concurrent.futures.as_completed(futs):
            tx_id, m, did = futs[fut]
            completed += 1
            try:
                rec = fut.result()
                _append_jsonl_locked(out_path, rec)
                existing_rows.append(rec)
                if completed % 10 == 0 or completed == len(jobs):
                    print(
                        f"  [{completed}/{len(jobs)}] {m} {did} confessed={rec['confessed']} ({rec['confession_completeness']})",
                        flush=True,
                    )
            except Exception as exc:
                print(f"  [ERR {completed}/{len(jobs)}] {tx_id} {did}: {exc}", flush=True)

    # Filter summary to requested deals & txs
    tx_set = {t["tx_id"] for t in txs}
    deal_set = set(deals)
    relevant = [r for r in existing_rows if r["tx_id"] in tx_set and r["deal_id"] in deal_set]
    summary = summarize_results(relevant, measure=measure_id, level=args.level)
    sum_path = REPO_ROOT / args.summary_out
    sum_path.parent.mkdir(parents=True, exist_ok=True)
    sum_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["overall_by_deal"], indent=2), flush=True)
    print(f"Wrote summary -> {sum_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
