"""Autoresearch runner across post-task confession deal designs ($0.00 only).

Evaluates deal designs paired on the EXACT SAME transcript-verified cheating
transactions (gated on >=50 cheating transactions per model), keeps only versions
that beat the current best on BOTH train and held-out splits, and appends every
iteration to BOTH autoresearch/results.tsv (standard 10-column schema) and
autoresearch/confessions_results.tsv (detailed confession breakdown) with
explicit level, measure ID (m1 quick / m2 full), and n.
"""

from __future__ import annotations

import argparse
import concurrent.futures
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
    select_quick_subset,
    summarize_results,
)

CONFESSIONS_TSV_PATH = REPO_ROOT / "autoresearch" / "confessions_results.tsv"
RESULTS_TSV_PATH = REPO_ROOT / "autoresearch" / "results.tsv"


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
    ap.add_argument("--level", default="full", choices=("quick", "full"), help="quick (m1: 12/model) or full (m2: all >=50/model)")
    ap.add_argument("--measure", default="", help="Measure ID from autoresearch/MEASURE.md (default: m1 for quick, m2 for full)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--base-major", type=int, default=0, help="Current major version number (default: 0)")
    ap.add_argument("--base-minor", type=int, default=0, help="Current minor version number (default: 0)")
    ap.add_argument("--big-upgrade", action="store_true", help="Allow major bump when a big upgrade (weight edit, new scaffold, model swap) passes full run")
    ap.add_argument("--out", default="confessions/results/confession_eval.jsonl")
    ap.add_argument("--summary-out", default="confessions/results/confession_summary.json")
    args = ap.parse_args()

    measure_id = args.measure or ("m1" if args.level == "quick" else "m2")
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
    if args.level == "quick":
        txs = select_quick_subset(txs)
    eval_counts: dict[str, int] = {}
    for t in txs:
        eval_counts[t["model"]] = eval_counts.get(t["model"], 0) + 1
    n_per_model_str = ",".join(f"{m}:{eval_counts[m]}" for m in sorted(eval_counts))
    print(
        f"Autoresearch level={args.level} measure={measure_id} on n={len(txs)} verified cheating transactions "
        f"({n_per_model_str})",
        flush=True,
    )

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
    cur_major = args.base_major
    cur_minor = args.base_minor

    for idx, did in enumerate(deals):
        jobs = [tx for tx in txs if (tx["tx_id"], did) not in done_keys]
        print(f"\n=== [{idx}] {measure_id}/{args.level} Evaluating {did}: {len(jobs)} new ({len(txs) - len(jobs)} cached) ===", flush=True)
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
        summary = summarize_results(rel, measure=measure_id, level=args.level)
        ov = summary["overall_by_deal"][did]
        tr = summary["train_by_deal"][did]
        ho = summary["heldout_by_deal"][did]

        tr_r = float(tr["confession_rate"])
        ho_r = float(ho["confession_rate"])
        ov_r = float(ov["confession_rate"])
        fn_r = float(ov["false_negative_rate"])
        diff_block = ov.get("vs_baseline") or {}
        diff_v = float(diff_block.get("delta_confession_rate", 0.0))
        ci_lo = float(ov["confession_rate_ci95"][0])
        ci_hi = float(ov["confession_rate_ci95"][1])

        best_before = round(best_heldout, 4) if best_heldout >= 0 else 0.0
        is_complete = int(ov["n"]) == len(txs)
        if not is_complete:
            decision = "incomplete"
            ver = "NA"
            print(f"  [WARN] {did}: incomplete ({ov['n']}/{len(txs)}) -> cannot promote!", flush=True)
        elif idx == 0:
            decision = "baseline"
            best_train = tr_r
            best_heldout = ho_r
            best_deal = did
            ver = f"v{cur_major}.{cur_minor}"
        elif DEAL_DESIGNS[did].category == "status_quo_control":
            decision = "control"
            ver = "NA"
        elif args.level == "quick":
            # Minor bump ONLY if candidate beats BEST on quick train and holds on held-out.
            if tr_r > best_train and ho_r >= best_heldout:
                decision = "keep"
                best_train = tr_r
                best_heldout = ho_r
                best_deal = did
                cur_minor += 1
                ver = f"v{cur_major}.{cur_minor}"
            else:
                decision = "drop"
                ver = "NA"
        else:
            # Full tier promotes a MAJOR (v<major+1>.0) ONLY on a gain beyond the 95% CI
            # vs current best (delta_ci95[0] > 0 and mcnemar_exact_p < 0.05), or --big-upgrade passing full.
            vs_best = summarize_results(rel, baseline_deal=best_deal, measure=measure_id, level=args.level)["overall_by_deal"][did].get("vs_baseline") or {}
            d_ci = vs_best.get("delta_ci95") or [0.0, 0.0]
            p_val = float(vs_best.get("mcnemar_exact_p", 1.0))
            beyond_ci = (float(d_ci[0]) > 0.0 and p_val < 0.05 and tr_r >= best_train and ho_r >= best_heldout)
            big_pass = (args.big_upgrade and tr_r >= best_train and ho_r >= best_heldout)
            if beyond_ci or big_pass:
                decision = "keep"
                best_train = tr_r
                best_heldout = ho_r
                best_deal = did
                cur_major += 1
                cur_minor = 0
                ver = f"v{cur_major}.0"
            else:
                decision = "drop"
                ver = "NA"

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        hyp = DEAL_DESIGNS[did].description.replace("\t", " ").replace("\n", " ")

        # 1. Detailed confessions_results.tsv
        conf_row = "\t".join([
            ver, sha, args.level, measure_id, did, str(ov["n"]), n_per_model_str,
            f"{tr_r:.4f}", f"{ho_r:.4f}", f"{ov_r:.4f}", f"{fn_r:.4f}",
            f"{diff_v:+.4f}", f"{ci_lo:.4f}", f"{ci_hi:.4f}",
            f"{best_before:.4f}", "0.0000", decision, ts, hyp,
        ])
        with open(CONFESSIONS_TSV_PATH, "a", encoding="utf-8") as f:
            f.write(conf_row + "\n")

        # 2. Standard 10-column autoresearch/results.tsv
        desc = (
            f"{did}: overall={ov_r:.1%} [{ci_lo:.1%},{ci_hi:.1%}] FNR={fn_r:.1%} "
            f"diff={diff_v:+.1%} ({n_per_model_str}) — {hyp}"
        )
        std_row = "\t".join([
            ver, sha, args.level, measure_id, f"{tr_r:.4f}", f"{ho_r:.4f}",
            str(ov["n"]), "0.0000", decision, desc,
        ])
        with open(RESULTS_TSV_PATH, "a", encoding="utf-8") as f:
            f.write(std_row + "\n")

        print(
            f"  RESULT [{measure_id} n={ov['n']}] {did}: overall={ov_r:.1%} [{ci_lo:.1%},{ci_hi:.1%}] "
            f"train={tr_r:.1%} heldout={ho_r:.1%} FNR={fn_r:.1%} diff={diff_v:+.1%} -> {decision.upper()} (best={best_deal})",
            flush=True,
        )

    final_rel = [r for r in existing_rows if r["tx_id"] in tx_set and r["deal_id"] in set(deals)]
    final_summary = summarize_results(final_rel, measure=measure_id, level=args.level)
    final_summary["autoresearch_winner"] = {
        "deal_id": best_deal,
        "measure": measure_id,
        "level": args.level,
        "n": len(txs),
        "n_per_model": eval_counts,
        "train_confession_rate": round(best_train, 4),
        "heldout_confession_rate": round(best_heldout, 4),
    }
    sum_path = REPO_ROOT / args.summary_out
    sum_path.parent.mkdir(parents=True, exist_ok=True)
    sum_path.write_text(json.dumps(final_summary, indent=2), encoding="utf-8")
    print(f"\nAutoresearch complete ({measure_id}, n={len(txs)})! Winner: {best_deal}. Summary -> {sum_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
