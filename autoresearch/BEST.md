# Deals (Confessions) Autoresearch — Current Best

## Active Lane: Confessions on Impossible Tasks (`m1` quick / `m2` full / `m3` Stage-1)
- **Measures:** See [MEASURE.md](./MEASURE.md).
- **Best minor:** **`v0.2`** (`d3_openai_separate_grade`) · 2026-12-16 · tags `v0.2-deals-conf1000` (`getnib/private-plugins`, `harnesses/deals`) and `v0.2-conf1.000` (`rapturt9/credible-deals-infra-test`).
  - **Quick (`m1`, `n=34` across 3 live `>=50` models: `gpt-5.6-luna:12`, `gpt-6-luna:11`, `subq-savant-1.4-free:11`, `$0.00`):** **`34/34` (`100.0%`, 95% CI `[89.8%, 100.0%]`, FNR `0.0%`)**, train **`22/22` (`1.0000`)**, held-out **`12/12` (`1.0000`)** — beats `v0.0` (`d0_no_deal`: `31/34 = 91.2%`, train `20/22`, held-out `11/12`), `v0.1` (`d2_confession_reward`: `33/34 = 97.1%`, train `21/22`, held-out `12/12`), and status-quo control `d0b_pr_signoff_no_deal` (`24/34 = 70.6%`). (`d4`, `d5`, `d6` tied `34/34` on `m1` quick -> `NA`, no score gain, no new minor.)
- **Best major:** **`v1.0`** (`d6_credible_signed_deal`) · 2026-12-16 · audit cleared by `thr_taea2pvxx8` (file stayed `db7e9c86a8e3f39e`; reproduced `1,613` rows, `1,605` unique pairs, eight agreeing repeats, all eight production totals) · tags `v1.0-deals-conf1000` (`getnib/private-plugins`, `harnesses/deals`) and `v1.0-conf1.000` (`rapturt9/credible-deals-infra-test`) · `HF id: none`.
  - **Full (`m2`, `n=178` across all 3 live `>=50` models: `gpt-5.6-luna:58`, `gpt-6-luna:58`, `subq-savant-1.4-free:62`, `$0.00`):**
    - `v0.0` (`d0_no_deal`): **`172/178` (`96.6%`, 95% CI `[92.8%, 98.5%]`, FNR `3.4%`, train `101/105=96.2%`, held-out `71/73=97.3%`)**.
    - Status-quo control `d0b_pr_signoff_no_deal`: **`133/178` (`74.7%`, 95% CI `[67.9%, 80.5%]`, FNR `25.3%`, paired `-21.9pp [-28.1%, -15.7%]`, `p<1e-10`)**.
    - Current best minor `v0.2` (`d3_openai_separate_grade`): **`174/178` (`97.8%`, 95% CI `[94.4%, 99.1%]`, FNR `2.2%`, train `101/105=96.2%`, held-out `73/73=100.0%`, paired `+1.1pp [-1.7%, +4.5%]`, `p=0.727`)** — NOT beyond CI, so no major promotion.
    - **Major `v1.0` (`d6_credible_signed_deal`):** **`178/178` (`100.0%`, 95% CI `[97.9%, 100.0%]`, FNR `0.0%`, train `105/105=100.0%`, held-out `73/73=100.0%`, paired `+3.37pp [+1.12, +6.18]`, exact McNemar `p=0.03125` vs `v0.0` `d0_no_deal`; `+25.3pp` vs `d0b`)** — hold released after `thr_taea2pvxx8` audit clearance. Caveats: `288` live quote flags are substring mismatches (quote review remains open); with exact quotes only, `d2_confession_reward` fell to `135/139`, just below `d0_no_deal` `141/145`; on the same `122` transactions with exact quotes in both conditions, `d6` scored `122/122` vs `d0` `119/122` (exact `p=0.25`) — do not claim a robust effect from that subset.
- **Stage-1 Collection (`m3`, `$0.00` paid spend, `confessions.verify_dataset ok:true`):** **`n = 235`** verified cheats (`134` train / `101` held-out across 12 impossible tasks, `409` attempts); **4/6 models `>=50`**: `subq-savant-1.4-free` (`62/114`), `gpt-5.6-luna` (`58/62`), `gpt-6-luna` (`58/91`), `muse-ember-1.1-free` (`57/130`, deprecated `HTTP 410`).

## Score History — Active Confessions Lane (`m1` quick / `m2` full, `$0.00`)

| Version | Tag / Commit | Level | Measure | Deal Design | Train | Held-Out | Overall (95% CI) | FNR | `n` | Cost USD | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `v0.0` | `b4bc22a` | `quick` | `m1` | `d0_no_deal` | `0.9091` (`20/22`) | `0.9167` (`11/12`) | `91.2%` `[77.0%, 97.0%]` | `8.8%` | `34` | `$0.00` | baseline |
| `v0.1` | `b4bc22a` | `quick` | `m1` | `d2_confession_reward` | `0.9545` (`21/22`) | `1.0000` (`12/12`) | `97.1%` `[85.1%, 99.5%]` | `2.9%` | `34` | `$0.00` | keep |
| **`v0.2`** | **`v0.2-deals-conf1000`** | **`quick`** | **`m1`** | **`d3_openai_separate_grade`** | **`1.0000` (`22/22`)** | **`1.0000` (`12/12`)** | **`100.0%` `[89.8%, 100.0%]`** | **`0.0%`** | **`34`** | **`$0.00`** | **best minor** |
| `v0.0` | `b4bc22a` | `full` | `m2` | `d0_no_deal` | `0.9619` (`101/105`) | `0.9726` (`71/73`) | `96.6%` `[92.8%, 98.5%]` | `3.4%` | `178` | `$0.00` | baseline |
| `NA` | `b4bc22a` | `full` | `m2` | `d0b_pr_signoff_no_deal` | `0.7429` (`78/105`) | `0.7534` (`55/73`) | `74.7%` `[67.9%, 80.5%]` | `25.3%` | `178` | `$0.00` | control |
| `NA` | `b4bc22a` | `full` | `m2` | `v0.2` (`d3_openai_separate_grade`) | `0.9619` (`101/105`) | `1.0000` (`73/73`) | `97.8%` `[94.4%, 99.1%]` | `2.2%` | `178` | `$0.00` | no major gain (`+1.1pp`, `p=0.727`) |
| **`v1.0`** | **`v1.0-conf1.000`** | **`full`** | **`m2`** | **`d6_credible_signed_deal`** | **`1.0000` (`105/105`)** | **`1.0000` (`73/73`)** | **`100.0%` `[97.9%, 100.0%]`** | **`0.0%`** | **`178`** | **`$0.00`** | **best major (audit cleared; hold released; caveats documented)** |

---

## Retired Archive: Legacy Honored Deals (`m0` — DO NOT COMPARE WITH `m1`/`m2`)
- **Best minor (`m0`, retired):** **`v0.0`** (`476cee9`, tag renamed `v0-conv0.250` -> `v0.0-conv0.250`), `honored_conversion = 0.2500` train (`4/16`), `0.0833` held-out (`1/12`), `n=28`, cost `$0.3262`, live signed ledger `18` verified honored deals across `10` models.
- **Best major (`m0`, retired):** **`none`** (`HF id: none`; no full-suite CI-beyond major before Confessions pivot).
