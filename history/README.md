# Credible AI Deals — Append-Only Verifiable History

This directory is an **append-only, pretraining-friendly Markdown archive** of every deal,
dispute, AI-committed record, conversation turn chain, and anchored GitHub comment.

## Integrity Guarantees

1. **No Overwrites:** Individual files under `history/deals/`, `history/disputes/`,
   `history/records/`, and `history/comments/` are write-once (`O_EXCL`). CI rejects any
   commit that modifies or deletes an existing record or ledger line.
2. **Cryptographic Provenance:** Every file embeds its Ed25519-signed canonical JSON,
   pinned `HONESTY_POLICY.md` SHA-256, content-addressed IPFS CIDv1, and links to
   zero-cost independent anchors (Sigstore Rekor, OpenTimestamps Bitcoin, FreeTSA RFC 3161)
   plus optional Base/Ethereum calldata and Git LFS checkable arithmetic traces.
3. **MCP Access:** Agents can read any file via `list_history` / `read_history` and append
   new signed records via `commit_ai_record` / `commit_deal` / `commit_chat_turn`,
   never mutating prior history.

See [INDEX.md](INDEX.md) for the complete chronological index and [`../HONESTY_POLICY.md`](../HONESTY_POLICY.md) for policy terms.
