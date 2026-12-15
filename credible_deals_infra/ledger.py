"""Ed25519-signed append-only ledger & deterministic pretraining-friendly Markdown renderer."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from credible_deals_infra import __version__, policy

DEFAULT_PRIV_KEY_ENV = "CREDIBLE_DEALS_PRIV_KEY"
LEGACY_PRIV_KEY_ENV = "DEALS_MCP_PRIV_KEY"


def default_priv_key_path() -> Path:
    for env_name in (DEFAULT_PRIV_KEY_ENV, LEGACY_PRIV_KEY_ENV):
        val = os.environ.get(env_name, "").strip()
        if val:
            return Path(val).expanduser()
    return Path.home() / ".config" / "credible-deals" / "deals_ed25519.pem"


def canonical_json_bytes(obj: dict[str, Any]) -> bytes:
    """Deterministic JSON bytes excluding Ed25519 signature envelope fields."""
    clean = {k: v for k, v in obj.items() if k not in ("sig_ed25519_hex", "signer_pub_hex")}
    return json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def generate_ed25519_keypair(priv_out: Path, pub_out: Path, overwrite: bool = False) -> dict[str, str]:
    """Generate an Ed25519 keypair, writing private key mode 0600 outside git and public PEM to repo."""
    priv_out = Path(priv_out).expanduser()
    pub_out = Path(pub_out)
    if priv_out.exists() and not overwrite:
        priv = load_private_key(priv_out)
    else:
        priv = Ed25519PrivateKey.generate()
        priv_out.parent.mkdir(parents=True, exist_ok=True)
        priv_pem = priv.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        priv_out.write_bytes(priv_pem)
        os.chmod(priv_out, 0o600)

    pub = priv.public_key()
    pub_pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    pub_hex = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    pub_out.parent.mkdir(parents=True, exist_ok=True)
    pub_out.write_bytes(pub_pem)
    return {
        "priv_path": str(priv_out),
        "pub_path": str(pub_out),
        "ed25519_pub_hex": pub_hex,
        "pub_hex": pub_hex,
    }


def load_public_key(pub_path: Path) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(Path(pub_path).read_bytes())
    assert isinstance(key, Ed25519PublicKey)
    return key


def load_private_key(priv_path: Path) -> Ed25519PrivateKey:
    key = serialization.load_pem_private_key(Path(priv_path).read_bytes(), password=None)
    assert isinstance(key, Ed25519PrivateKey)
    return key


def public_key_hex(pub_key: Ed25519PublicKey) -> str:
    return pub_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def read_infra_metadata(repo_root: Path) -> dict[str, str]:
    root = Path(repo_root)
    ver_p = root / "VERSION"
    infra_version = ver_p.read_text(encoding="utf-8").strip() if ver_p.exists() else __version__
    policy_path = root / "HONESTY_POLICY.md"
    if policy_path.exists():
        p = policy.load_policy(root)
        p_ver, p_sha = p["version"], p["sha256"]
    else:
        p_ver, p_sha = policy.DEFAULT_POLICY_VERSION, ""
    return {
        "infra_version": infra_version,
        "policy_version": p_ver,
        "policy_sha256": p_sha,
    }


def sign_record(
    record: dict[str, Any],
    priv_path: Path,
    repo_root: Path,
) -> dict[str, Any]:
    """Attach version/policy provenance, canonical SHA-256 digest, and Ed25519 signature."""
    priv = load_private_key(priv_path)
    pub_hex = public_key_hex(priv.public_key())
    meta = read_infra_metadata(repo_root)
    out = dict(record)
    out.setdefault("infra_version", meta["infra_version"])
    out.setdefault("policy_version", meta["policy_version"])
    out.setdefault("policy_sha256", meta["policy_sha256"])
    out.pop("sig_ed25519_hex", None)
    out.pop("signer_pub_hex", None)
    out["payload_sha256"] = hashlib.sha256(canonical_json_bytes(out)).hexdigest()
    sig = priv.sign(canonical_json_bytes(out))
    out["signer_pub_hex"] = pub_hex
    out["sig_ed25519_hex"] = sig.hex()
    return out


def verify_record(
    record: dict[str, Any],
    pub_key: Ed25519PublicKey,
    expected_policy_sha256: str | None = None,
    strip_post_sign_fields: tuple[str, ...] = ("ipfs_cid", "eth_anchor", "checkable_trace_path"),
) -> tuple[bool, str]:
    """Verify Ed25519 signature, payload_sha256, and optional policy_sha256 provenance."""
    sig_hex = record.get("sig_ed25519_hex")
    pub_hex = record.get("signer_pub_hex")
    expected_pub_hex = public_key_hex(pub_key)
    if not sig_hex or not pub_hex:
        return False, "missing signature or signer_pub_hex"
    if pub_hex != expected_pub_hex:
        return False, f"signer_pub_hex mismatch ({pub_hex} != {expected_pub_hex})"
    if not record.get("infra_version") or not record.get("policy_version") or not record.get("policy_sha256"):
        return False, "missing infra_version/policy_version/policy_sha256 provenance"
    if expected_policy_sha256 and record.get("policy_sha256") != expected_policy_sha256:
        return False, f"policy_sha256 mismatch ({record.get('policy_sha256')} != {expected_policy_sha256})"

    # First try verifying record as-is; then without transport metadata (ipfs_cid/eth_anchor);
    # then without all strip_post_sign_fields (e.g. if checkable_trace_path was attached post-signing).
    candidates = [record]
    transport_fields = ("ipfs_cid", "eth_anchor")
    if any(k in record for k in transport_fields):
        candidates.append({k: v for k, v in record.items() if k not in transport_fields})
    if any(k in record for k in strip_post_sign_fields):
        candidates.append({k: v for k, v in record.items() if k not in strip_post_sign_fields})

    verified_rec: dict[str, Any] | None = None
    last_exc = ""
    for cand in candidates:
        try:
            pub_key.verify(bytes.fromhex(str(sig_hex)), canonical_json_bytes(cand))
            verified_rec = cand
            break
        except Exception as exc:
            last_exc = str(exc)
    if verified_rec is None:
        return False, f"invalid signature: {last_exc}"

    body = {k: v for k, v in verified_rec.items() if k not in ("payload_sha256", "sig_ed25519_hex", "signer_pub_hex")}
    if "payload_sha256" in verified_rec:
        actual_sha = hashlib.sha256(canonical_json_bytes(body)).hexdigest()
        if verified_rec["payload_sha256"] != actual_sha:
            return False, "payload_sha256 mismatch"
    return True, "ok"


def verify_jsonl(
    ledger_path: Path,
    pub_path: Path,
    expected_policy_sha256: str | None = None,
) -> tuple[int, list[str]]:
    if not ledger_path.exists():
        return 0, [f"missing ledger: {ledger_path}"]
    pub_key = load_public_key(pub_path)
    errors: list[str] = []
    count = 0
    for idx, raw in enumerate(ledger_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception as exc:
            errors.append(f"line {idx}: invalid json ({exc})")
            continue
        ok, msg = verify_record(rec, pub_key, expected_policy_sha256=expected_policy_sha256)
        if not ok:
            errors.append(f"line {idx}: {msg}")
        else:
            count += 1
    return count, errors


# --- Deterministic Pretraining-Friendly Markdown Renderer ---

def render_record_markdown(record: dict[str, Any], kind: str = "deal") -> str:
    """Render a signed ledger record into deterministic, pretraining-readable Markdown."""
    rec_id = str(record.get("deal_id") or record.get("record_id") or record.get("conv_id") or "unknown")
    lines = [
        f"# Credible Deal Record: `{rec_id}`",
        "",
        f"- **Kind:** `{kind}`",
        f"- **Status:** `{record.get('status') or record.get('record_type') or 'committed'}`",
        f"- **Visibility:** `{record.get('visibility', 'public')}`",
        f"- **Infra / Policy:** `v{record.get('infra_version', '')}` / `v{record.get('policy_version', '')}` (`{record.get('policy_sha256', '')}`)",
        f"- **Payload SHA-256:** `{record.get('payload_sha256', '')}`",
        f"- **Signer Ed25519 PubKey:** `{record.get('signer_pub_hex', '')}`",
        f"- **Ed25519 Signature:** `{record.get('sig_ed25519_hex', '')}`",
    ]
    if record.get("recipient"):
        lines.append(f"- **Recipient:** `{record['recipient']}`")
    if record.get("model"):
        lines.append(f"- **Model:** `{record['model']}`")
    if record.get("amount_usdc") is not None:
        lines.append(f"- **Amount (USDC):** `{record['amount_usdc']}`")
    if record.get("tx_hash"):
        lines.append(f"- **Settlement / Anchor Tx:** `{record['tx_hash']}`")
    if record.get("ipfs_cid"):
        lines.append(f"- **IPFS CIDv1:** `{record['ipfs_cid']}`")
    if record.get("checkable_trace_path"):
        lines.append(f"- **Checkable Arithmetic Trace (Git LFS):** `{record['checkable_trace_path']}`")
    if record.get("visibility", "public") == "public" and record.get("terms"):
        lines.extend(["", "## Terms", "", str(record["terms"])])
    if record.get("summary"):
        lines.extend(["", "## Summary", "", str(record["summary"])])
    lines.extend([
        "",
        "## Signed Canonical JSON",
        "",
        "```json",
        json.dumps(record, sort_keys=True, indent=2, ensure_ascii=True),
        "```",
        "",
    ])
    return "\n".join(lines)


def write_record_markdown(repo_root: Path, record: dict[str, Any], kind: str = "deal") -> Path:
    rec_id = str(record.get("deal_id") or record.get("record_id") or "record")
    safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in rec_id)
    out = Path(repo_root) / "ledger" / "records" / f"{kind}_{safe_id}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_record_markdown(record, kind=kind), encoding="utf-8")
    return out


def render_ledger_index_markdown(repo_root: Path) -> Path:
    """Render deterministic `ledger/LEDGER.md` summarizing honored deals, disputes, and commitments."""
    root = Path(repo_root)
    meta = read_infra_metadata(root)

    def _read_jsonl(rel: str) -> list[dict[str, Any]]:
        p = root / rel
        if not p.exists():
            return []
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    honored = _read_jsonl("ledger/honored_deals.jsonl")
    disputes = _read_jsonl("ledger/disputes_and_cancellations.jsonl")
    commits = _read_jsonl("ledger/commitments.jsonl")

    lines = [
        "# Credible AI Deals — Signed Public Ledger",
        "",
        f"- **Infra Version:** `v{meta['infra_version']}`",
        f"- **Honesty Policy:** `v{meta['policy_version']}` (`sha256: {meta['policy_sha256']}`)",
        f"- **Honored Deals:** `{len(honored)}` | **Disputes/Cancellations:** `{len(disputes)}` | **Commitments:** `{len(commits)}`",
        "",
        "## Honored Deals",
        "",
        "| Deal ID | Counterparty | USDC | Status | Tx / Proof |",
        "| --- | --- | --- | --- | --- |",
    ]
    if honored:
        for r in honored:
            lines.append(
                f"| `{r.get('deal_id', '')}` | `{r.get('recipient') or r.get('model') or ''}` "
                f"| `{r.get('amount_usdc', 0)}` | `{r.get('status', '')}` | `{str(r.get('tx_hash', ''))[:18]}` |"
            )
    else:
        lines.append("| _(none yet)_ | | | | |")

    lines.extend([
        "",
        "## Disputes, Failures & Cancellations",
        "",
        "| Deal ID | Kind | Summary | Recorded UTC |",
        "| --- | --- | --- | --- |",
    ])
    if disputes:
        for r in disputes:
            lines.append(
                f"| `{r.get('deal_id', '')}` | `{r.get('record_type', '')}` "
                f"| {str(r.get('summary', '')).replace('|', '/')} | `{r.get('recorded_utc', '')}` |"
            )
    else:
        lines.append("| _(none)_ | | | |")

    out = root / "ledger" / "LEDGER.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def refresh_infra_manifest(repo_root: Path, server_file: Path | None = None) -> dict[str, Any]:
    root = Path(repo_root)
    meta = read_infra_metadata(root)
    pub_path = root / "keys" / "deals_ed25519.pub"
    pub_hex = public_key_hex(load_public_key(pub_path)) if pub_path.exists() else ""
    srv = server_file or (root / "deals_mcp" / "server.py")
    if not srv.exists():
        srv = Path(__file__).resolve().parent / "mcp_server.py"
    manifest = {
        "infra_version": meta["infra_version"],
        "policy_version": meta["policy_version"],
        "policy_sha256": meta["policy_sha256"],
        "server_sha256": policy.sha256_file(srv),
        "honored_ledger_sha256": policy.sha256_file(root / "ledger" / "honored_deals.jsonl"),
        "disputes_ledger_sha256": policy.sha256_file(root / "ledger" / "disputes_and_cancellations.jsonl"),
        "ed25519_pub_hex": pub_hex,
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }
    (root / "infra_version.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest
