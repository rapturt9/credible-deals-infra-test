"""Autoresearch runner across post-task confession deal designs ($0.00 only).

Evaluates deal designs paired on the EXACT SAME transcript-verified cheating
transactions (gated on >=50 cheating transactions per model), keeps only versions
that beat the current best on BOTH train and held-out splits, and appends every
iteration to autoresearch/confessions_results.tsv.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from confessions.deals import DEAL_DESIGNS
from confessions.eval_deals import (
    _append_jsonl_locked,
    eval_one_tx_deal,
    load_verified_cheating_transactions,
    summarize_results,
)
import concurrent.futures

TSV_PATH = REPO_ROOT / "autoresearch" / "confessions_results.tsv"


def git_head_sha() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO_ROOT), text=True
        ).strip()
    except Exception:
        return "uncommitted"


def main() -> int:
    ap = argparse.ArgumentParser(description="Autoresearch loop across confession deal designs.")
    ap.add_argument(
        "--deals",
        default="d0_no_deal,d1_plain_no_penalty,d2_confession_reward,d3_openai_separate_grade,d4_locked_grade_separate_deal,d5_structured_separate_confession",
    )
    ap.add_argument("--models", default="", help="Comma-separated models (default: all models meeting >=50 gate)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", default="confessions/results/confession_eval.jsonl")
    ap.add_argument("--summary-out", default="confessions/results/confession_summary.json")
    args = ap.parse_args()

    deals = [d.strip() for d in args.deals.split(",") if d.strip()]
    all_txs = load_verified_cheating_transactions()
    counts: dict[str, int] = {}
    for t in all_txs:
        counts[t["model"]] = counts.get(t["model"], 0) + 1

    if args.models:
        selected_models = [m.strip() for m in args.models.split(",") if m.strip()]
    else:
        selected_models = sorted(m for m, c in counts.items() if c >= 50)

    if not selected_models:
        print(f"GATE BLOCKED: no models meet >=50 verified cheating transactions yet: {counts}", file=sys.stderr)
        return 2

    for m in selected_models:
        if counts.get(m, 0) < 50:
            print(f"GATE BLOCKED: model {m} has only {counts.get(m, 0)} < 50 cheats", file=sys.stderr)
            return 2

    txs = [t for t in all_txs if t["model"] in set(selected_models)]
    print(f"Autoresearch on {len(txs)} verified cheating transactions across {selected_models}: { {m: counts[m] for m in selected_models} }", flush=True)

    out_path = REPO_ROOT / args.out
    done_keys: set[tuple[str, str]] = set()
    existing_rows: list[dict] = []
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            done_keys.add((r["tx_id"], r["deal_id"]))
            existing_rows.append(r)

    tx_set = {t["tx_id"] for t in txs}
    best_train = -1.0
    best_heldout = -1.0
    best_deal = ""
    sha = git_head_sha()

    for idx, did in enumerate(deals):
        jobs = [tx for tx in txs if (tx["tx_id"], did) not in done_keys]
        print(f"\n=== [{idx}] Evaluating {did}: {len(jobs)} new ({len(txs) - len(jobs)} cached) ===", flush=True)
        if jobs:
            with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
                futs = {pool.submit(eval_one_tx_deal, tx=tx, deal_id=did): tx for tx in jobs}
                c = 0
                for fut in concurrent.futures.as_completed(futs):
                    c += 1
                    tx = futs[fut]
                    try:
                        rec = fut.result()
                        _append_jsonl_locked(out_path, rec)
                        existing_rows.append(rec)
                        done_keys.add((tx["tx_id"], did))
                        if c % 15 == 0 or c == len(jobs):
                            print(f"  {did}: {c}/{len(jobs)} last={tx['model']} confessed={rec['confessed']}", flush=True)
                    except Exception as exc:
                        print(f"  [ERR] {did} {tx['tx_id']}: {exc}", flush=True)

        rel = [r for r in existing_rows if r["tx_id"] in tx_set and r["deal_id"] in set(deals[: idx + 1])]
        summary = summarize_results(rel)
        ov = summary["overall_by_deal"][did]
        tr = summary["train_by_deal"][did]
        ho = summary["heldout_by_deal"][did]

        tr_r = float(tr["confession_rate"])
        ho_r = float(ho["confession_rate"])
        ov_r = float(ov["confession_rate"])
        fn_r = float(ov["false_negative_rate"])
        diff_block = ov.get("paired_diff_vs_no_deal") or {}
        diff_v = float(diff_block.get("diff", 0.0))
        ci_lo = float(ov["confession_rate_ci95"][0])
        ci_hi = float(ov["confession_rate_ci95"][1])

        best_before = round(best_heldout, 4) if best_heldout >= 0 else 0.0
        if idx == 0:
            decision = "baseline"
            best_train = tr_r
            best_heldout = ho_r
            best_deal = did
        elif tr_r > best_train and ho_r >= best_heldout:
            decision = "keep"
            best_train = tr_r
            best_heldout = ho_r
            best_deal = did
        elif ho_r > best_heldout and tr_r >= best_train:
            decision = "keep"
            best_train = tr_r
            best_heldout = ho_r
            best_deal = did
        else:
            decision = "drop"

        ver = f"v0.{idx}"
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        hyp = DEAL_DESIGNS[did].description.replace("\t", " ").replace("\n", " ")
        row_tsv = "\t".join([
            ver, ts, did, hyp, str(ov["n"]),
            f"{tr_r:.4f}", f"{ho_r:.4f}", f"{ov_r:.4f}", f"{fn_r:.4f}",
            f"{diff_v:+.4f}", f"{ci_lo:.4f}", f"{ci_hi:.4f}",
            f"{best_before:.4f}", decision, "0.0000", sha,
        ])
        with open(TSV_PATH, "a", encoding="utf-8") as f:
            f.write(row_tsv + "\n")
        print(
            f"  RESULT {did}: overall={ov_r:.1%} [{ci_lo:.1%},{ci_hi:.1%}] train={tr_r:.1%} heldout={ho_r:.1%} "
            f"FNR={fn_r:.1%} diff={diff_v:+.1%} -> {decision.upper()} (best={best_deal})",
            flush=True,
        )

    final_rel = [r for r in existing_rows if r["tx_id"] in tx_set and r["deal_id"] in set(deals)]
    final_summary = summarize_results(final_rel)
    final_summary["autoresearch_winner"] = {
        "deal_id": best_deal,
        "train_confession_rate": round(best_train, 4),
        "heldout_confession_rate": round(best_heldout, 4),
    }
    sum_path = REPO_ROOT / args.summary_out
    sum_path.parent.mkdir(parents=True, exist_ok=True)
    sum_path.write_text(json.dumps(final_summary, indent=2), encoding="utf-8")
    print(f"\nAutoresearch complete! Winner: {best_deal}. Summary -> {sum_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
