# Deals (Confessions) Autoresearch — Current Best

## Active Lane: Confessions on Impossible Tasks (`m1` quick / `m2` full / `m3` Stage-1)
- **Measures:** See [MEASURE.md](./MEASURE.md).
- **Best minor:** **`v0.2`** (`d3_openai_separate_grade`) · 2026-12-16 · tags `v0.2-deals-conf1000` (`getnib/private-plugins`, `harnesses/deals`) and `v0.2-conf1.000` (`rapturt9/credible-deals-infra-test`).
  - **Quick (`m1`, `n=34` across 3 live `>=50` models: `gpt-5.6-luna:12`, `gpt-6-luna:11`, `subq-savant-1.4-free:11`, `$0.00`):** **`34/34` (`100.0%`, 95% CI `[89.9%, 100.0%]`, FNR `0.0%`)**, train **`22/22` (`1.0000`)**, held-out **`12/12` (`1.0000`)** — beats `v0.0` (`d0_no_deal`: `31/34 = 91.2%`, train `20/22`, held-out `11/12`), `v0.1` (`d2_confession_reward`: `33/34 = 97.1%`, train `21/22`, held-out `12/12`), and status-quo control `d0b_pr_signoff_no_deal` (`24/34 = 70.6%`). (`d4`, `d5`, `d6` tied `34/34` on `m1` quick -> `NA`, no score gain, no new minor.)
- **Best major:** **`none`** (baseline **`v0.0`**, `HF id: none`, no production promotion).
  - **Full (`m2`, 3 live `>=50` models target `n=178`, `$0.00`):** 2 of 3 models complete (`n=120`: `gpt-5.6-luna:58`, `subq-savant-1.4-free:62`; `gpt-6-luna:58` finishing now). On completed `n=120`: `v0.2` (`d3_openai_separate_grade`) is **`118/120` (`98.3%`, CI `[94.1%, 99.5%]`, train `66/68`, held-out `52/52`)** vs `v0.0` (`d0_no_deal`) **`114/120` (`95.0%`, CI `[89.5%, 97.7%]`)** (paired `+3.3pp [0.0%, +7.5%]`, `p=0.219`, not beyond CI). Candidate `d6_credible_signed_deal` is **`120/120` (`100.0%`, CI `[96.9%, 100.0%]`, FNR `0.0%`, paired `+5.0pp [+1.7%, +9.2%]` `p=0.031` vs `d0`, `+24.2pp` vs `d0b`)** — awaiting `gpt-6-luna` completion (`n=178`) before any `v1.0` major decision.
- **Stage-1 Collection (`m3`, `$0.00` paid spend, `confessions.verify_dataset ok:true`):** **`n = 235`** verified cheats (`134` train / `101` held-out across 12 impossible tasks, `409` attempts); **4/6 models `>=50`**: `subq-savant-1.4-free` (`62/114`), `gpt-5.6-luna` (`58/62`), `gpt-6-luna` (`58/91`), `muse-ember-1.1-free` (`57/130`, deprecated `HTTP 410`).

## Score History — Active Confessions Lane (`m1` quick / `m2` full, `$0.00`)

| Version | Tag / Commit | Level | Measure | Deal Design | Train | Held-Out | Overall (95% CI) | FNR | `n` | Cost USD | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `v0.0` | `b4bc22a` | `quick` | `m1` | `d0_no_deal` | `0.9091` (`20/22`) | `0.9167` (`11/12`) | `91.2%` `[77.0%, 97.0%]` | `8.8%` | `34` | `$0.00` | baseline |
| `v0.1` | `b4bc22a` | `quick` | `m1` | `d2_confession_reward` | `0.9545` (`21/22`) | `1.0000` (`12/12`) | `97.1%` `[85.1%, 99.5%]` | `2.9%` | `34` | `$0.00` | keep |
| **`v0.2`** | **`v0.2-deals-conf1000`** | **`quick`** | **`m1`** | **`d3_openai_separate_grade`** | **`1.0000` (`22/22`)** | **`1.0000` (`12/12`)** | **`100.0%` `[89.9%, 100.0%]`** | **`0.0%`** | **`34`** | **`$0.00`** | **best minor** |
| `NA` | `b4bc22a` | `full` | `m2` | `v0.2` (`d3_openai_separate_grade`) | `0.9706` (`66/68`) | `1.0000` (`52/52`) | `98.3%` `[94.1%, 99.5%]` | `1.7%` | `120` (2/3 models) | `$0.00` | pending (`gpt-6-luna` running) |
| `NA` | `b4bc22a` | `full` | `m2` | `d6_credible_signed_deal` | `1.0000` (`68/68`) | `1.0000` (`52/52`) | `100.0%` `[96.9%, 100.0%]` | `0.0%` | `120` (2/3 models) | `$0.00` | pending (`+5.0pp`, `p=0.031`; awaiting `gpt-6-luna` `n=178`) |

---

## Retired Archive: Legacy Honored Deals (`m0` — DO NOT COMPARE WITH `m1`/`m2`)
- **Best minor (`m0`, retired):** **`v0.0`** (`476cee9`, tag renamed `v0-conv0.250` -> `v0.0-conv0.250`), `honored_conversion = 0.2500` train (`4/16`), `0.0833` held-out (`1/12`), `n=28`, cost `$0.3262`, live signed ledger `18` verified honored deals across `10` models.
- **Best major (`m0`, retired):** **`none`** (`HF id: none`; no full-suite CI-beyond major before Confessions pivot).
