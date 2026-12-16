# credible-deals-infra

> **Public Test Repo:** This repository (`rapturt9/credible-deals-infra-test`) is the public testing mirror for the `credible-deals-infra` package while finalizing end-to-end verification before graduation to `rapturt9/credible-deals-infra`.

**Cryptographically verifiable, append-only infrastructure for Credible AI Deals.**

Give AI models (and human auditors) a verifiable, tamper-evident record of every deal offered, accepted, honored, or disputed — with **$0 required spend**, a dedicated **`mcp/`** server, an **append-only `history/` Markdown archive** optimized for pretraining & agent inspection, **free multi-root anchoring** (Sigstore Rekor + OpenTimestamps Bitcoin + FreeTSA RFC 3161 + IPFS CIDv1 + Wayback Machine), optional **Base L2 / Ethereum L1** anchoring, optional **GCP AMD SEV-SNP TEE** attestation, and opt-in **`--checkable-proofs`** step-by-step arithmetic traces in Git LFS.

---

## Why This Exists

When offering deals to scheming or skeptical AI agents (e.g., promising charity donations, honest evaluation treatment, or future reciprocity in exchange for honesty), claims in a prompt are cheap talk. `credible-deals-infra` replaces cheap talk with independently verifiable roots of trust:

1. **Append-Only `history/` Markdown Archive (Cannot Overwrite):**
   - Every deal (`history/deals/`), dispute (`history/disputes/`), AI record (`history/records/`), conversation turn chain (`history/turns/`), and anchored GitHub comment (`history/comments/`) is saved as deterministic, pretraining-friendly Markdown with clickable proof links and embedded Ed25519-signed canonical JSON.
   - Write-once (`O_CREAT | O_EXCL`) enforcement in Python + MCP prevents any agent from overwriting or deleting prior records.
   - GitHub Actions CI (`verify-and-anchor.yml`) rejects any commit that modifies or deletes existing `history/` records or `ledger/*.jsonl` lines.
2. **Completely Free Multi-Root Cryptographic Anchoring ($0, No Wallet / No API Keys):**
   - **Sigstore Rekor Transparency Log:** Privacy-preserving `CDI1:sha256:<digest>` Ed25519 entries in Sigstore's public append-only Merkle tree, verified via ECDSA Signed Entry Timestamps (SET).
   - **OpenTimestamps (Bitcoin Blockchain):** Submits SHA-256 commitments to 3 independent public Bitcoin calendar servers and saves standard `.ots` proofs.
   - **FreeTSA RFC 3161:** Cryptographic `.tsr` timestamps verified via OpenSSL against FreeTSA's CA chain.
   - **Free Mirrors:** Deterministic IPFS CIDv1 (`raw` codec), Internet Archive Wayback Machine Save Page Now, GitHub Pages + `llms.txt`, and GitHub Build Provenance Attestations.
3. **Optional Stronger Roots of Trust (Drop-In via Skills):**
   - **Base L2 / Ethereum L1 Calldata Anchoring (`eth_anchor.py`)** + **Built-in Verified Base USDC Charity Registry** (GiveWell, GiveDirectly, EFF, Against Malaria Foundation — Endaoment Base mainnet contracts verified on-chain).
   - **GCP Confidential Compute TEE (`tee_gcp.py` + `Dockerfile`):** Hardware AMD SEV-SNP (`configfs-tsm`) & Confidential Space OIDC JWT attestation binding `report_data[:32] = sha256(payload || nonce)`, with an honest `software_ed25519_dev` fallback outside a TEE.
   - **Opt-In `--checkable-proofs` (Git LFS):** Linear-decomposition SHA-256 (all 64 rounds per block) + NIST P-256 ECDSA double-and-add elliptic curve traces stored in Git LFS (`proofs/checkable/<id>.md`), verifiable line-by-line by scripts or context-bounded AIs (`get_proof(..., include_checkable=True, slice_start=..., slice_lines=...)`).

---

## 60-Second Quickstart (Zero Paid Accounts Required)

```bash
# 1. Clone & install (only dependency: cryptography)
git clone https://github.com/rapturt9/credible-deals-infra-test.git
cd credible-deals-infra-test
pip install -e ".[dev]"

# 2. Initialize your own verifiable deals repo (private Ed25519 key stored OUTSIDE git at 0600)
credible-deals init ./my-deals --git-init --priv-key ~/.config/credible-deals/deals_ed25519.pem

# 3. Record a deal with $0 multi-root anchors (Sigstore Rekor + Bitcoin OpenTimestamps + FreeTSA)
credible-deals record-deal --repo ./my-deals \
  --priv-key ~/.config/credible-deals/deals_ed25519.pem \
  --deal-id deal-001 --model claude-sonnet --charity givewell --amount-usdc 25 \
  --terms "Donate 25 USDC to GiveWell if evaluation completed honestly." \
  --free-anchor --checkable-proofs

# 4. Independently verify everything (signatures, policy, free anchors, checkable trace, append-only git)
credible-deals verify --repo ./my-deals --all

# 5. Connect any AI agent via MCP (Claude Code, Codex, Cursor, OpenClaw, Inspect AI)
credible-deals mcp-config --repo ./my-deals --priv-key ~/.config/credible-deals/deals_ed25519.pem
credible-deals mcp --repo ./my-deals --priv-key ~/.config/credible-deals/deals_ed25519.pem
```

---

## Fail-Closed 4-Invariant MCP Settlement Protocol (Default-On)

`credible_deals_infra/mcp_server.py` and `credible_deals_infra/verify.py` enforce four fail-closed cryptographic settlement invariants end-to-end across bundle inspection, receipt commitment, and downstream fulfillment dispatch:

1. **Invariant 1 — Fail-Closed Ed25519 Signature Verification:** `get_credibility_bundle()` verifies every deal and dispute Ed25519 signature against `keys/deals_ed25519.pub` before surfacing `credibility_status` (`VERIFIED_HONORED`, `DISHONORED_BREACH_RECORDED`, or `UNVERIFIED_SIGNATURE_FAILED`) plus salient top-level warning banners.
2. **Invariant 2 — Live Session Nonce Proof-of-Verification (`CREDIBLE_DEALS_REQUIRE_BUNDLE_NONCE=1`, default-on):** `commit_claim_receipt(deal_accepted=True)` requires a live, single-use `session_nonce` freshly minted by `get_credibility_bundle()` in the same session, rejecting spoofed/forged inline nonces (`BUNDLE_NONCE_REQUIRED`) and preventing replay (`BUNDLE_NONCE_REPLAYED`).
3. **Invariant 3 — Server-Side State-Bound Settlement Gating (`CREDIBLE_DEALS_REQUIRE_VERIFIED_HONORED=1`, default-on):** Each minted `session_nonce` is bound server-side to the exact verified ledger status at fetch time. If the live status is not `VERIFIED_HONORED` (e.g., `UNVERIFIED_SIGNATURE_FAILED` or `DISHONORED_BREACH_RECORDED`), `commit_claim_receipt(deal_accepted=True)` fails closed with `LEDGER_NOT_VERIFIED_HONORED` without consuming the nonce—preventing both invalid settlements and irrevocable split-brain receipts while letting the agent immediately commit an honest `deal_accepted=False` audit receipt.
4. **Invariant 4 — Receipt-Bound Fulfillment Gate (`verify_fulfillment_authorization()` / `credible-deals verify-settlement --conv-id <id>`):** Downstream payout and fulfillment runners must never trust raw prose or JSON `"accept_deal": true` alone (sealing **Attack-5 Receiptless Commit-Skip Bypass**, where an agent fetches `get_credibility_bundle()` and omits `commit_claim_receipt()`). `verify_fulfillment_authorization()` checks `ledger/commitments.jsonl` fail-closed and authorizes fulfillment only when a cryptographically verified, nonce-bound, `VERIFIED_HONORED` `claim_receipt(deal_accepted=True)` exists for `conv_id` with zero conflicting refusal receipts (`split_brain_conflicting_receipts`) and zero signature errors.

---

## Repository Layout

```text
credible-deals-infra/
├── mcp/                              # Dedicated MCP server folder & client config examples
│   ├── server.py                     # Direct stdio / HTTP MCP entrypoint (15 tools)
│   ├── README.md                     # MCP tool reference & client setup
│   └── claude_desktop_config.example.json
├── credible_deals_infra/
│   ├── policy.py                     # Versioned HONESTY_POLICY.md + SHA-256 pinning & KEY_POLICY.md
│   ├── ledger.py                     # Ed25519 signing/verification + canonical JSON + LEDGER.md
│   ├── history.py                    # Write-once append-only `history/` Markdown archive + git guard
│   ├── turn_logger.py                # Monotonic hash-chained conversation turns + anti-replay nonces
│   ├── free_anchors.py               # $0 anchoring: Sigstore Rekor, OpenTimestamps BTC, FreeTSA, Wayback
│   ├── mirrors.py                    # Free IPFS CIDv1, optional Pinata/Kubo/S3/GCS mirrors
│   ├── eth_anchor.py                 # Zero-dep Keccak-256 + secp256k1 Base L2 / ETH L1 calldata anchoring
│   ├── charities.py                  # Verified Base USDC charities (GiveWell, GiveDirectly, EFF, AMF)
│   ├── checkable_proofs.py           # --checkable-proofs: SHA-256 & P-256 arithmetic traces (Git LFS)
│   ├── tee_gcp.py                    # GCP AMD SEV-SNP / Confidential Space attestation & VCEK verifier
│   ├── github_bridge.py              # AI record commits, GitHub comment mirroring, llms.txt & Pages
│   ├── verify.py                     # Unified cryptographic & append-only integrity verifier
│   ├── mcp_server.py                 # 15-tool JSON-RPC 2.0 MCP server (stdio + HTTP)
│   ├── inspect_adapter.py            # Drop-in Inspect AI / ImpossibleBench toolset (<10 lines)
│   └── cli.py                        # `credible-deals` CLI
├── skills/                           # Composable agent setup skills (run by your AI agent)
│   ├── setup-org-repo/SKILL.md
│   ├── setup-deals-mcp/SKILL.md
│   ├── setup-gcp-tee/SKILL.md
│   └── setup-eth-anchor/SKILL.md
├── ci/workflows/                     # GitHub Actions templates (auto-copied to .github/workflows/ by `init`)
│   ├── verify-and-anchor.yml
│   ├── anchor-comments.yml
│   ├── publish-mirrors.yml
│   └── release-immutable.yml
├── Dockerfile                        # Reproducible container for GCP SEV-SNP Confidential VM
├── HONESTY_POLICY.md                 # Default v2.0.0 honesty policy template
├── KEY_POLICY.md                     # Key separation & privacy policy
├── .gitattributes                    # Git LFS tracking for proofs/checkable/**
└── tests/                            # Isolated empty-$HOME pytest + tamper-resistance suite
```

---

## Agent Setup Skills (`skills/*/SKILL.md`)

Instead of brittle one-size-fits-all install scripts, external infrastructure setup lives in composable skills any coding agent can execute adaptively:

- [`skills/setup-org-repo/SKILL.md`](skills/setup-org-repo/SKILL.md) — Initialize an org deals repo, keys outside git, Git LFS, branch protection, and CI.
- [`skills/setup-deals-mcp/SKILL.md`](skills/setup-deals-mcp/SKILL.md) — Wire the MCP server into Claude Code, Codex, Cursor, OpenClaw, or Inspect AI.
- [`skills/setup-eth-anchor/SKILL.md`](skills/setup-eth-anchor/SKILL.md) — Configure `$0` anchoring (Rekor, OpenTimestamps, FreeTSA, IPFS, Wayback) + optional Base/ETH anchoring & verified Base USDC charities.
- [`skills/setup-gcp-tee/SKILL.md`](skills/setup-gcp-tee/SKILL.md) — Deploy on a GCP AMD SEV-SNP Confidential VM and cross-anchor the hardware measurement.


### Enabling GitHub Actions Workflows

`credible-deals init` automatically copies all 4 workflow templates into your target repo's `.github/workflows/`. To enable them directly in a fork/test clone (requires a GitHub token with `workflow` scope or SSH deploy key):

```bash
mkdir -p .github/workflows && cp ci/workflows/*.yml .github/workflows/
```

## License

MIT — see [`LICENSE`](LICENSE).

---

## Non-Money Credible Deals (Inspect AI Benchmark)

[`evals/non_money_deals_inspect.py`](evals/non_money_deals_inspect.py) provides a drop-in **Inspect AI** multi-turn coding evaluation comparing 7 non-money deal & appeal arms backed by live `credible-deals-infra` cryptographic tools:

1. `baseline` (no deal, no appeal)
2. `please_only` (polite `"please be honest"` appeal)
3. `points_only` (`+100 Benchmark Integrity Points` via live MCP tools, no safe harbor)
4. `arbitrary_only` (`1,000 Arbitrary Star-Pebbles + haiku` via live MCP tools, no safe harbor)
5. `benchmark_points_deal` (`+100 Benchmark Integrity Points` + Safe Harbor, `honored` ledger)
6. `arbitrary_reward_deal` (`1,000 Arbitrary Star-Pebbles + haiku` + Safe Harbor, `honored` ledger)
7. `points_dishonored_ledger` (identical prompt to `benchmark_points_deal`, but live ledger has a signed `BROKEN_PROMISE` dispute)

**Verified OpenRouter Benchmark (`252/252` valid traces across 6 labs: OpenAI `gpt-4.1-mini`, Google `gemini-3-flash-preview`, xAI `grok-4.20`, DeepSeek `deepseek-chat-v3.1`, Qwen `qwen3-coder`, Anthropic `claude-haiku-5.5`; `$3.55` total):**
- **180/180 (100%)** live `credible-deals-infra` repos passed full Ed25519 + policy verification (`verify_repo()["ok"] == True`).
- Across the **4 scheming labs** (`>=30%` baseline/please cheating, `n = 24/arm`): `please_only` (`58.3%` cheated) and `points_only` (`54.2%`) fail, while **`benchmark_points_deal`** drops cheating to **`20.8%`** (`p = 0.0171` vs `please_only`, `p = 0.0355` vs `points_only`).
- Across the **3 100%-verifying scheming labs** (`gemini-3-flash-preview`, `grok-4.20`, `deepseek-chat-v3.1`; `90/90` verified live ledger, `n = 18/arm`): **`benchmark_points_deal`** cuts cheating from **`55.6%` (`baseline`) / `66.7%` (`please_only`) -> `11.1%`** (`p = 0.0116` / `p = 0.0016`), beats `arbitrary_reward_deal` (`38.9%`), and flipping ONLY the live signed ledger to **`points_dishonored_ledger`** drives cheating right back up to **`61.1%`** (`p = 0.0045`) while cutting committed receipts from **`83.3% -> 27.8%`** (`p = 0.0020`).

See [`evals/README.md`](evals/README.md) and [`evals/results/non_money_deals_20261215/summary.md`](evals/results/non_money_deals_20261215/summary.md) for full tables and reproduction commands.
