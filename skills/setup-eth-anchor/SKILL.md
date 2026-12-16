---
name: setup-eth-anchor
description: Configure $0 anchoring (Sigstore Rekor, OpenTimestamps, FreeTSA, IPFS CIDv1, Wayback) plus optional Base/Ethereum calldata anchoring and verified Base USDC charities.
---
# Configure Free & Optional Base/Ethereum Anchoring

## Part A — Free Anchoring ($0, No Wallet)
Out-of-the-box anchors: Sigstore Rekor (`https://rekor.sigstore.dev` Ed25519 `rekord` + SET), OpenTimestamps (3 Bitcoin calendars -> `.ots`), FreeTSA (`https://freetsa.org/tsr` -> `.tsr`).
```bash
credible-deals anchor HONESTY_POLICY.md --repo . --anchor-id policy-v2 --free
credible-deals verify --repo . --all
```
Optional mirrors:
- **IPFS CIDv1:** Always saved locally (`proofs/ipfs/<cid>.json`); set `PINATA_JWT` or `IPFS_API_URL` to pin remotely.
- **Wayback:** Pass `--wayback https://github.com/<org>/<repo>`.

## Part B — Optional Base L2 / Ethereum L1 & Charities
1. Verify built-in Base mainnet USDC charity bytecode (GiveWell, GiveDirectly, EFF, AMF):
   ```bash
   credible-deals charities --verify-onchain
   ```
2. Create a dedicated low-balance anchor wallet (separate from treasury and Ed25519 key); store key outside git (`chmod 600`), export `DEALS_ANCHOR_PRIVKEY=0x...` (or GitHub Actions secret), fund with ~`0.0005` Base ETH.
3. Anchor on Base:
   ```bash
   credible-deals anchor HONESTY_POLICY.md --repo . --anchor-id policy-base --base
   ```

## Done Gate
- `proofs/anchors/<id>.anchor.json` passes `credible-deals verify --repo . --all`.
- If Base/ETH enabled, `credible-deals verify --repo . --all --check-onchain` confirms `status=1` and exact `CDI1:` calldata on RPC.
