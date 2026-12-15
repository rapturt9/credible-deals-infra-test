# Key Governance, Treasury Separation & Audit Log Policy

- **Signing Key (`keys/deals_ed25519.pub`):** Ed25519 public key `a52f01cb85dee87b98fb74f533da90f947115b9be348927d154b1d64e8a87792` signs MCP commitments, turn chains, AI records, comment mirrors, and ledger receipts. The private key lives strictly outside git (mode `0600`).
- **Treasury & Anchoring Separation (`keys/identity.json`):** The Base USDC treasury wallet (`(unassigned)`, chain `base` / `8453`) is strictly separated from the Ed25519 signing key and from low-balance anchoring wallets. Monetary payouts require explicit authorization and cap gating.
- **Failures, Cancellations & Disputes (`ledger/disputes_and_cancellations.jsonl`):** Every failed run, revoked offer, or fulfillment dispute is logged explicitly with Ed25519 signatures rather than silently deleted.
- **Privacy Guarantee:** Private deals (`visibility="private"`) anchor and mirror ONLY salted SHA-256 commitment digests, CIDv1 envelopes, and Ed25519 signatures; plaintext terms remain in `.gitignored` `private_terms/`.
