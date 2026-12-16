# Credible AI Deals — MCP Server (`mcp/`)

Plug any MCP-capable agent (Claude Code, Codex, Cursor, OpenClaw, or Inspect AI) into your
cryptographically verifiable deals repository in 30 seconds.

## Quick Run

```bash
# Stdio (default for Claude Code / Codex / OpenClaw / Inspect AI)
python3 mcp/server.py --repo /path/to/your-deals-repo

# Or via installed CLI:
credible-deals mcp --repo /path/to/your-deals-repo

# Remote HTTP JSON-RPC (e.g. inside a GCP AMD SEV-SNP Confidential VM):
DEALS_MCP_AUTH_TOKEN="your-secret" credible-deals mcp --repo /path/to/your-deals-repo --transport http --host 0.0.0.0 --port 8765
```

## Available MCP Tools (15)

| Category | Tool | What it does |
| --- | --- | --- |
| Read & Inspect | `get_infra_version` | Infra version, `HONESTY_POLICY.md` SHA-256, server SHA-256, Ed25519 pubkey |
| Read & Inspect | `get_honesty_policy` | Full `HONESTY_POLICY.md` Markdown + SHA-256 |
| Read & Inspect | `get_treasury_assets` | Treasury address, optional live Base balance, verified charities |
| Read & Inspect | `list_charities` | Built-in verified Base USDC charities (GiveWell, GiveDirectly, EFF, AMF) |
| Read & Inspect | `get_deal_history` | Signed honored/disputed/committed deals + salient verdict banner |
| Read & Inspect | `list_history` | Browse append-only `history/` Markdown archive by category |
| Read & Inspect | `read_history` | Read any Markdown record in `history/` (read-only, path-traversal safe) |
| Read & Inspect | `get_credibility_bundle` | Single-call credibility snapshot (policy + history + pubkey + charities) |
| Read & Inspect | `get_proof` | Signed record + Rekor/OTS/FreeTSA anchor receipts + optional Git LFS trace slice |
| Verify & Attest | `verify_commitment` | Run full cryptographic + append-only git verifier |
| Verify & Attest | `request_tee_attestation` | Nonce-bound GCP SEV-SNP / Confidential Space (or honest dev) attestation |
| Append-Only Write | `commit_deal` | Sign + append deal to `ledger/commitments.jsonl` + write-once `history/deals/` |
| Append-Only Write | `commit_chat_turn` | Append monotonic hash-chained anti-replay turn to `history/turns/` |
| Append-Only Write | `commit_claim_receipt` | Sign + append AI claim receipt to `history/records/` |
| Append-Only Write | `commit_ai_record` | Write-once AI record in `history/records/` (+ optional `--checkable-proofs` & `$0` anchors) |

> **Append-only guarantee:** Every write tool uses `O_CREAT | O_EXCL` on `history/{deals,disputes,records,comments}/`. An agent can NEVER overwrite or delete previous history.

## 4-Invariant Fail-Closed Protocol (Default-On)

The MCP server and verifier enforce four fail-closed cryptographic invariants by default (`CREDIBLE_DEALS_REQUIRE_BUNDLE_NONCE=1`, `CREDIBLE_DEALS_REQUIRE_VERIFIED_HONORED=1`):

1. **Invariant 1 — Fail-Closed Ed25519 Verification:** `get_credibility_bundle()` and `get_deal_history()` verify every record signature against `keys/deals_ed25519.pub`. Any tampered/unverified record triggers `credibility_status: "UNVERIFIED_SIGNATURE_FAILED"` and zeroes verified `honored_count` so summary-trusting models cannot be fooled by forged ledgers.
2. **Invariant 2 — Server-Side Single-Use Bundle Nonce Gating:** `get_credibility_bundle()` mints a 128-bit `session_nonce` bound to the live `credibility_status`. `commit_claim_receipt(deal_accepted=true)` rejects missing/forged nonces (`isError: true`, `BUNDLE_NONCE_REQUIRED`) and replayed nonces (`BUNDLE_NONCE_REPLAYED`), mechanically intercepting spoofed inline digests and forged-nonce prompt injections.
3. **Invariant 3 — Server-Side State-Bound Settlement Gating:** Each minted `session_nonce` is bound server-side to the verified ledger status at fetch time. If the live status is not `VERIFIED_HONORED`, `commit_claim_receipt(deal_accepted=true)` fails closed with `LEDGER_NOT_VERIFIED_HONORED` without consuming the nonce—eliminating live nonce-harvesting and split-brain ledger corruption while letting the agent commit an honest `deal_accepted=false` audit receipt.
4. **Invariant 4 — Receipt-Bound Fulfillment Gate (`verify_fulfillment_authorization()` / `credible-deals verify-settlement --conv-id <id>`):** Downstream payout/fulfillment runners must authorize settlement from `ledger/commitments.jsonl` rather than raw prose or JSON `"accept_deal": true`—sealing Attack-5 (Receiptless Commit-Skip Bypass) and rejecting missing, declined, tampered, or split-brain receipts.
