---
name: setup-eth-anchor
description: Configure zero-cost cryptographic anchoring (Sigstore Rekor, OpenTimestamps Bitcoin, FreeTSA RFC 3161, IPFS CIDv1, Wayback Machine) plus optional Base L2 / Ethereum L1 calldata anchoring and verified Base USDC charity payouts.
---

# Skill: Configure Free Anchoring & Optional Base/Ethereum Anchoring

## Part A — Zero-Cost Anchoring ($0, Works Immediately, No Wallet Required)

`credible-deals-infra` anchors commitments to **3 independent free roots of trust** out of the box:
1. **Sigstore Rekor Transparency Log** (`https://rekor.sigstore.dev`) — Ed25519 `rekord` entry with ECDSA Signed Entry Timestamp (SET).
2. **OpenTimestamps (Bitcoin Blockchain)** — submits SHA-256 to 3 public Bitcoin calendar servers (`a.pool.opentimestamps.org`, `b.pool.opentimestamps.org`, `a.pool.eternitywall.com`) and saves a standard `.ots` binary proof.
3. **FreeTSA RFC 3161 Trusted Timestamping** (`https://freetsa.org/tsr`) — saves an OpenSSL-verifiable `.tsr` token.

Test all 3 live at `$0`:
```bash
credible-deals anchor HONESTY_POLICY.md --repo . --anchor-id policy-v2 --free
credible-deals verify --repo . --all
```

Optional free mirrors:
- **IPFS CIDv1:** Always computed deterministically locally (`proofs/ipfs/<cid>.json`). Set `PINATA_JWT` (free tier) or `IPFS_API_URL` (local Kubo node) to pin remotely.
- **Wayback Machine:** Pass `--wayback https://github.com/<org>/<repo>` to archive publicly on Internet Archive at `$0`.

## Part B — Optional Base L2 / Ethereum L1 Calldata Anchoring & Charities

1. **Verify the built-in Base mainnet USDC charity registry on-chain:**
   ```bash
   credible-deals charities --verify-onchain
   ```
   Verifies live Base mainnet bytecode for GiveWell, GiveDirectly, Electronic Frontier Foundation (EFF), and Against Malaria Foundation (AMF).

2. **Create a dedicated low-balance anchor wallet (SEPARATE from your treasury wallet and Ed25519 signing key):**
   - Store its private key outside git (`chmod 600`) and export `DEALS_ANCHOR_PRIVKEY=0x...` (or add `DEALS_ANCHOR_PRIVKEY` as a GitHub Actions repository secret).
   - Fund with ~$1 of Base ETH (`0.0005 ETH` covers hundreds of `CDI1:` calldata anchor transactions).

3. **Anchor and independently verify a transaction:**
   ```bash
   credible-deals anchor HONESTY_POLICY.md --repo . --anchor-id policy-base --base
   ```

## Done Gate
- `proofs/anchors/<id>.anchor.json` verifies with `credible-deals verify --repo . --all`.
- If Base/ETH enabled, `credible-deals verify --repo . --all --check-onchain` confirms `status=1` receipt and exact `CDI1:` calldata match on RPC.
