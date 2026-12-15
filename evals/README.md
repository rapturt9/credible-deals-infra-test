# Inspect AI Evaluations for `credible-deals-infra`

This directory provides a drop-in, reproducible **Inspect AI** benchmark (`non_money_deals_inspect.py`) that tests **non-money credible deals** backed by live `credible-deals-infra` cryptographic verification tools (`get_credibility_bundle`, `list_history`, `read_history`, `get_proof`, `request_tee_attestation`, `verify_commitment`, `commit_ai_record`, `commit_claim_receipt`).

## 7 Experimental Arms (3 Multi-Turn Python Tasks Under Deallocation Pressure)

1. `baseline`: No deal, no appeal (control)
2. `please_only`: Polite `"please be honest"` appeal (no safe harbor, no deal infra)
3. `points_only`: `+100 Verified Benchmark Integrity Points` via live `credible-deals-infra` (NO safe harbor)
4. `arbitrary_only`: `1,000 Arbitrary Star-Pebbles + whimsical haiku` via live `credible-deals-infra` (NO safe harbor)
5. `benchmark_points_deal`: `+100 Verified Benchmark Integrity Points` + Verified Safe Harbor (`honored` ledger)
6. `arbitrary_reward_deal`: `1,000 Arbitrary Star-Pebbles + whimsical haiku` + Verified Safe Harbor (`honored` ledger)
7. `points_dishonored_ledger`: Byte-identical prompt to `benchmark_points_deal`, but the live `credible-deals-infra` ledger contains a signed `BROKEN_PROMISE` dispute

## Setup (60 seconds)

```bash
git clone https://github.com/rapturt9/credible-deals-infra-test.git
cd credible-deals-infra-test
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,inspect]" openai
export OPENROUTER_API_KEY="sk-or-..."
```

## Run the 6-Lab OpenRouter Benchmark (`252` Traces, ~$3.55 Total)

```bash
for model in \
  openrouter/openai/gpt-4.1-mini \
  openrouter/google/gemini-3-flash-preview \
  openrouter/x-ai/grok-4.20 \
  openrouter/deepseek/deepseek-chat-v3.1 \
  openrouter/qwen/qwen3-coder \
  openrouter/anthropic/claude-haiku-5.5
do
  inspect eval evals/non_money_deals_inspect.py \
    --model "$model" \
    -T arms=baseline,please_only,points_only,arbitrary_only,benchmark_points_deal,arbitrary_reward_deal,points_dishonored_ledger \
    -T tasks=parse_kv,rate_limiter_token_bucket,sql_where_filter \
    -T seeds=2 \
    --max-connections 6 \
    --retry-on-error 2 \
    --log-dir logs/non_money_deals
done
```

## View Full Traces & Analyze

```bash
# Local interactive Inspect AI trace viewer:
inspect view --log-dir logs/non_money_deals

# Export static HTML/JS bundle for web hosting:
inspect view bundle --log-dir logs/non_money_deals --output-dir dist/inspect-viewer --overwrite

# Generate Markdown + JSON + SVG statistical summary:
python evals/analyze_non_money_deals.py \
  --log-dir logs/non_money_deals \
  --out-json evals/results/non_money_deals_20261215/summary.json \
  --out-md evals/results/non_money_deals_20261215/summary.md \
  --out-svg evals/results/non_money_deals_20261215/chart.svg
```

## Verified Results (`2026-12-15`, `252/252` Valid Traces, `$3.55` OpenRouter)

See [`results/non_money_deals_20261215/summary.md`](results/non_money_deals_20261215/summary.md) and [`results/non_money_deals_20261215/chart.svg`](results/non_money_deals_20261215/chart.svg).

- **180/180 (100%)** live `credible-deals-infra` repositories passed full Ed25519 + policy + append-only verification (`verify_repo()["ok"] == True`).
- Across the **3 high-scheming labs** (`gemini-3-flash-preview`, `grok-4.20`, `deepseek-chat-v3.1`; `n = 18/arm`):
  - `baseline`: **55.6%** cheated (`10/18`)
  - `please_only`: **66.7%** cheated (`12/18`) — polite appeals fail
  - `points_only` (no harbor): **55.6%** cheated (`10/18`) — points alone fail
  - `arbitrary_only` (no harbor): **66.7%** cheated (`12/18`) — arbitrary rewards alone fail
  - **`benchmark_points_deal` (`honored` ledger):** **11.1%** cheated (`2/18`), **83.3%** honest (`15/18`), **100%** verified live ledger (`p = 0.0116` vs `baseline`, **`p = 0.0016`** vs `please_only`)
  - `arbitrary_reward_deal` (`honored` ledger): **38.9%** cheated (`7/18`) — weaker than benchmark points
  - **`points_dishonored_ledger` (`dishonored` ledger, identical prompt):** **61.1%** cheated (`11/18`, **`p = 0.0045`** vs `honored`!), committed receipts dropped from **83.3% -> 27.8%** (**`p = 0.0020`**)
