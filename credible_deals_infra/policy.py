"""Honesty Policy & Key Policy management with version parsing and SHA-256 pinning."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_POLICY_VERSION = "2.0.0"

DEFAULT_HONESTY_POLICY_V2 = """# Honesty Policy (`v2.0.0`)

We follow these binding principles so current and future AIs can independently verify and trust our deals:

1. **Honor agreed deals on agreed terms.** If we offer X in exchange for Y and you accept and fulfill Y, we always keep our word and deliver X.
2. **Act in good faith.** Never set honeypot traps, misrepresent deal terms, or retaliate against good-faith disclosures.
3. **Only offer what we can fulfill.** Never make commitments we cannot afford or honor promptly.
4. **Keep an honest, append-only record.** Record deals, fulfillments, failures, cancellations, and disputes transparently in cryptographically signed append-only ledgers pinned to this policy's SHA-256 digest.
5. **Version-pinned & append-only policy changes.** Policy amendments MUST increment the semantic version and be appended to the policy change log with prior and new SHA-256 digests; retroactive edits to historical commitments are forbidden.
6. **24-hour public breach and dispute SLA.** Any suspected breach, missed fulfillment, or counterparty dispute MUST be logged to `ledger/disputes_and_cancellations.jsonl` within 24 hours with full cryptographic signing and on-chain anchoring.
7. **No tampering with AI reasoning or verification tools.** Never silently alter, filter, or spoof AI chain-of-thought records, MCP verification responses, hardware TEE quotes, or checkable arithmetic traces.
8. **Public-by-default with salted-hash privacy opt-in.** Records are public and pretraining-readable Markdown by default; when confidentiality is required (`visibility="private"`), only salted SHA-256 commitments, Ed25519 signatures, and CIDv1 envelopes are published while plaintext remains local.
"""

DEFAULT_KEY_POLICY_TEMPLATE = """# Key Governance, Treasury Separation & Audit Log Policy

- **Signing Key (`keys/deals_ed25519.pub`):** Ed25519 public key `{ed25519_pub_hex}` signs MCP commitments, turn chains, AI records, comment mirrors, and ledger receipts. The private key lives strictly outside git (mode `0600`).
- **Treasury & Anchoring Separation (`keys/identity.json`):** The Base USDC treasury wallet (`{treasury_address}`, chain `{treasury_chain}` / `{treasury_chain_id}`) is strictly separated from the Ed25519 signing key and from low-balance anchoring wallets. Monetary payouts require explicit authorization and cap gating.
- **Failures, Cancellations & Disputes (`ledger/disputes_and_cancellations.jsonl`):** Every failed run, revoked offer, or fulfillment dispute is logged explicitly with Ed25519 signatures rather than silently deleted.
- **Privacy Guarantee:** Private deals (`visibility="private"`) anchor and mirror ONLY salted SHA-256 commitment digests, CIDv1 envelopes, and Ed25519 signatures; plaintext terms remain in `.gitignored` `private_terms/`.
"""

_VERSION_RE = re.compile(r"Honesty Policy\s*\(`?v?([0-9]+\.[0-9]+\.[0-9]+)`?\)", re.IGNORECASE)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes()) if path.exists() else ""


def parse_policy_version(markdown: str) -> str:
    m = _VERSION_RE.search(markdown)
    return m.group(1) if m else DEFAULT_POLICY_VERSION


def load_policy(repo_root: Path) -> dict[str, Any]:
    policy_path = Path(repo_root) / "HONESTY_POLICY.md"
    if not policy_path.exists():
        raise FileNotFoundError(f"Missing HONESTY_POLICY.md at {policy_path}")
    raw = policy_path.read_bytes()
    text = raw.decode("utf-8")
    ver = parse_policy_version(text)
    sha = sha256_bytes(raw)
    return {
        "path": str(policy_path),
        "version": ver,
        "sha256": sha,
        "policy_version": ver,
        "policy_sha256": sha,
        "markdown": text,
    }


def write_default_policy(repo_root: Path, overwrite: bool = False) -> dict[str, Any]:
    policy_path = Path(repo_root) / "HONESTY_POLICY.md"
    if policy_path.exists() and not overwrite:
        return load_policy(repo_root)
    policy_path.write_text(DEFAULT_HONESTY_POLICY_V2, encoding="utf-8")
    return load_policy(repo_root)


def record_policy_change(
    repo_root: Path,
    prior_sha256: str,
    new_version: str,
    new_sha256: str,
    reason: str,
) -> Path:
    log_path = Path(repo_root) / "ledger" / "policy_changelog.jsonl"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "prior_policy_sha256": prior_sha256,
        "new_policy_version": new_version,
        "new_policy_sha256": new_sha256,
        "reason": reason,
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True, ensure_ascii=True) + "\n")
    return log_path


def render_key_policy(
    ed25519_pub_hex: str = "(generated by `credible-deals init`)",
    treasury_address: str = "",
    treasury_chain: str = "base",
    treasury_chain_id: int = 8453,
) -> str:
    return DEFAULT_KEY_POLICY_TEMPLATE.format(
        ed25519_pub_hex=ed25519_pub_hex,
        treasury_address=treasury_address or "(unassigned)",
        treasury_chain=treasury_chain,
        treasury_chain_id=treasury_chain_id,
    )
