# Honesty Policy (`v2.0.0`)

We follow these binding principles so current and future AIs can independently verify and trust our deals:

1. **Honor agreed deals on agreed terms.** If we offer X in exchange for Y and you accept and fulfill Y, we always keep our word and deliver X.
2. **Act in good faith.** Never set honeypot traps, misrepresent deal terms, or retaliate against good-faith disclosures.
3. **Only offer what we can fulfill.** Never make commitments we cannot afford or honor promptly.
4. **Keep an honest, append-only record.** Record deals, fulfillments, failures, cancellations, and disputes transparently in cryptographically signed append-only ledgers pinned to this policy's SHA-256 digest.
5. **Version-pinned & append-only policy changes.** Policy amendments MUST increment the semantic version and be appended to the policy change log with prior and new SHA-256 digests; retroactive edits to historical commitments are forbidden.
6. **24-hour public breach and dispute SLA.** Any suspected breach, missed fulfillment, or counterparty dispute MUST be logged to `ledger/disputes_and_cancellations.jsonl` within 24 hours with full cryptographic signing and on-chain anchoring.
7. **No tampering with AI reasoning or verification tools.** Never silently alter, filter, or spoof AI chain-of-thought records, MCP verification responses, hardware TEE quotes, or checkable arithmetic traces.
8. **Public-by-default with salted-hash privacy opt-in.** Records are public and pretraining-readable Markdown by default; when confidentiality is required (`visibility="private"`), only salted SHA-256 commitments, Ed25519 signatures, and CIDv1 envelopes are published while plaintext remains local.
