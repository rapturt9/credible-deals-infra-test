"""GitHub bridge: AI-committed records, comment-to-Markdown mirroring, anchoring, and static site / llms.txt export."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from credible_deals_infra import checkable_proofs, eth_anchor, free_anchors, history, ledger, mirrors, policy


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, sort_keys=True, ensure_ascii=True) + "\n")


def _git_commit_paths(repo_root: Path, paths: list[Path], message: str, push: bool = False) -> dict[str, Any]:
    root = Path(repo_root)
    if not (root / ".git").exists():
        return {"committed": False, "reason": "not a git repository"}
    rels = [str(p.resolve().relative_to(root.resolve())) for p in paths if p.exists()]
    if not rels:
        return {"committed": False, "reason": "no paths to stage"}
    subprocess.run(["git", "add", "--"] + rels, cwd=root, check=True, capture_output=True, text=True)
    proc = subprocess.run(["git", "commit", "-m", message], cwd=root, capture_output=True, text=True)
    if proc.returncode != 0:
        return {"committed": False, "stderr": (proc.stderr or proc.stdout).strip()[:300]}
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    out: dict[str, Any] = {"committed": True, "commit_sha": sha, "files": rels}
    if push:
        pproc = subprocess.run(["git", "push"], cwd=root, capture_output=True, text=True)
        out["pushed"] = pproc.returncode == 0
        if pproc.returncode != 0:
            out["push_error"] = pproc.stderr.strip()[:300]
    return out


def commit_ai_record(
    repo_root: Path,
    notes: str,
    title: str = "",
    record_id: str = "",
    model: str = "unknown",
    visibility: str = "public",
    checkable: bool = False,
    free_anchor: bool = False,
    eth_anchor_chain: str = "",
    commit_to_git: bool = False,
    push: bool = False,
    priv_key_path: Path | None = None,
) -> dict[str, Any]:
    """Sign and append an AI-authored record into `ledger/ai_records.jsonl` and write-once `history/records/`."""
    if visibility not in ("public", "private"):
        raise ValueError("visibility must be 'public' or 'private'")
    root = Path(repo_root)
    pk = priv_key_path or ledger.default_priv_key_path()
    rid = (record_id or "").strip() or f"rec-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
    salt = secrets.token_hex(16)
    notes_sha256 = hashlib.sha256(f"{salt}:{notes}".encode("utf-8")).hexdigest() if visibility == "private" else hashlib.sha256(notes.encode("utf-8")).hexdigest()

    rec: dict[str, Any] = {
        "record_type": "ai_record",
        "record_id": rid,
        "title": title or f"AI Record {rid}",
        "model": model,
        "visibility": visibility,
        "notes_sha256": notes_sha256,
        "nonce": secrets.token_hex(8),
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }
    if visibility == "public":
        rec["notes"] = notes
    else:
        rec["salt_sha256"] = hashlib.sha256(salt.encode("utf-8")).hexdigest()

    # Optional checkable calculation trace (Git LFS)
    created_paths: list[Path] = []
    if checkable:
        trace_payload = ledger.canonical_json_bytes(rec)
        tp, _meta = checkable_proofs.write_checkable_proof(root, rid, trace_payload, full_p256_trace=True)
        rec["checkable_trace_path"] = str(tp.relative_to(root))
        created_paths.append(tp)

    signed = ledger.sign_record(rec, priv_path=pk, repo_root=root)
    safe_env = mirrors.build_public_safe_envelope(signed)
    ipfs_info = mirrors.compute_ipfs_mirror(safe_env, out_dir=root / "proofs" / "ipfs")
    signed["ipfs_cid"] = ipfs_info["cid"]

    anchor_info: dict[str, Any] = {"ipfs": ipfs_info}
    if free_anchor:
        priv_key = ledger.load_private_key(pk)
        fa = free_anchors.anchor_all_free(
            mirrors.canonical_envelope_bytes(safe_env),
            priv_key=priv_key,
            out_dir=root / "proofs" / "anchors",
            anchor_id=rid,
        )
        anchor_info.update(fa)
        for fp in (fa.get("files") or {}).values():
            created_paths.append(Path(fp))

    if eth_anchor_chain:
        eth_pk = os.environ.get("DEALS_ANCHOR_PRIVKEY") or os.environ.get("DEALS_PAYOUT_WALLET_PRIVKEY") or ""
        if eth_pk:
            eth_res = eth_anchor.anchor_digest_onchain(
                chain=eth_anchor_chain,
                kind="record",
                digest_hex=signed["payload_sha256"],
                private_key_hex=eth_pk,
                ref=rid,
            )
            anchor_info["eth_anchor"] = eth_res

    # Private plaintext saved only in .gitignored private_terms/
    if visibility == "private":
        pt = root / "private_terms" / f"record_{rid}.json"
        pt.parent.mkdir(parents=True, exist_ok=True)
        pt.write_text(json.dumps({"record_id": rid, "salt": salt, "notes": notes}, indent=2) + "\n", encoding="utf-8")

    # Append to ledger + write-once history/records/
    ledger_path = root / "ledger" / "ai_records.jsonl"
    _append_jsonl(ledger_path, signed)
    md_path = history.write_immutable_history_file(
        repo_root=root,
        category="records",
        record=signed,
        filename_stem=rid,
        title=rec["title"],
        anchor_info=anchor_info,
    )
    idx_path = history.rebuild_history_index(root)
    ledger.render_ledger_index_markdown(root)
    created_paths.extend([ledger_path, md_path, idx_path, root / "ledger" / "LEDGER.md"])
    if ipfs_info.get("local_blob"):
        created_paths.append(Path(ipfs_info["local_blob"]))

    git_info = None
    if commit_to_git:
        git_info = _git_commit_paths(
            root,
            created_paths,
            message=f"history(record): {rid} ({visibility})",
            push=push,
        )

    return {
        "ok": True,
        "record_id": rid,
        "history_path": str(md_path.relative_to(root)),
        "ledger_path": str(ledger_path.relative_to(root)),
        "ipfs_cid": ipfs_info["cid"],
        "checkable_trace_path": rec.get("checkable_trace_path"),
        "anchors": anchor_info,
        "git": git_info,
        "signed_record": signed,
    }


def mirror_github_comment(
    repo_root: Path,
    comment_id: str,
    author: str,
    body: str,
    github_url: str,
    event_name: str = "issue_comment",
    created_at: str = "",
    free_anchor: bool = True,
    eth_anchor_chain: str = "",
    priv_key_path: Path | None = None,
) -> dict[str, Any]:
    """Canonicalize, sign, write-once mirror to `history/comments/`, and anchor a GitHub comment."""
    root = Path(repo_root)
    pk = priv_key_path or ledger.default_priv_key_path()
    cid_str = f"gh-{event_name}-{comment_id}"
    rec: dict[str, Any] = {
        "record_type": "github_comment_mirror",
        "comment_id": cid_str,
        "github_comment_id": str(comment_id),
        "event_name": event_name,
        "author": author,
        "github_url": github_url,
        "visibility": "public",
        "body_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "notes": body,
        "recorded_utc": created_at or datetime.now(timezone.utc).isoformat(),
    }
    if pk.exists():
        signed = ledger.sign_record(rec, priv_path=pk, repo_root=root)
    else:
        meta = ledger.read_infra_metadata(root)
        unsigned_rec = {
            **rec,
            "infra_version": meta["infra_version"],
            "policy_version": meta["policy_version"],
            "policy_sha256": meta["policy_sha256"],
            "signature_mode": "unsigned_ci_anchor",
        }
        signed = {
            **unsigned_rec,
            "payload_sha256": hashlib.sha256(ledger.canonical_json_bytes(unsigned_rec)).hexdigest(),
        }
    safe_env = mirrors.build_public_safe_envelope(signed)
    ipfs_info = mirrors.compute_ipfs_mirror(safe_env, out_dir=root / "proofs" / "ipfs")
    signed["ipfs_cid"] = ipfs_info["cid"]

    anchor_info: dict[str, Any] = {"ipfs": ipfs_info}
    if free_anchor:
        priv_obj = ledger.load_private_key(pk) if pk.exists() else None
        fa = free_anchors.anchor_all_free(
            mirrors.canonical_envelope_bytes(safe_env),
            priv_key=priv_obj,
            out_dir=root / "proofs" / "anchors",
            anchor_id=cid_str,
        )
        anchor_info.update(fa)

    if eth_anchor_chain:
        eth_pk = os.environ.get("DEALS_ANCHOR_PRIVKEY") or os.environ.get("DEALS_PAYOUT_WALLET_PRIVKEY") or ""
        if eth_pk:
            anchor_info["eth_anchor"] = eth_anchor.anchor_digest_onchain(
                chain=eth_anchor_chain,
                kind="comment",
                digest_hex=signed["payload_sha256"],
                private_key_hex=eth_pk,
                ref=cid_str,
            )

    ledger_path = root / "ledger" / "comments.jsonl"
    _append_jsonl(ledger_path, signed)
    md_path = history.write_immutable_history_file(
        repo_root=root,
        category="comments",
        record=signed,
        filename_stem=cid_str,
        title=f"Anchored GitHub Comment by @{author} (`{comment_id}`)",
        body_markdown=f"> Source: {github_url}\n\n{body}",
        anchor_info=anchor_info,
    )
    history.rebuild_history_index(root)

    # Build concise reply comment for GitHub thread
    reply_lines = [
        f"### Cryptographic Anchor Receipt (`{cid_str}`)",
        f"- **Mirror (`history/`):** `{md_path.relative_to(root)}`",
        f"- **Payload SHA-256:** `{signed['payload_sha256']}`",
        f"- **IPFS CIDv1:** `{ipfs_info['cid']}`",
    ]
    rekor = (anchor_info.get("anchors") or {}).get("rekor")
    if isinstance(rekor, dict):
        reply_lines.append(f"- **Sigstore Rekor ($0):** [{rekor.get('log_index')}]({rekor.get('verify_url')})")
    if "opentimestamps" in (anchor_info.get("anchors") or {}):
        reply_lines.append(f"- **OpenTimestamps Bitcoin ($0):** `proofs/anchors/{cid_str}.ots`")
    if "freetsa" in (anchor_info.get("anchors") or {}):
        reply_lines.append(f"- **FreeTSA RFC 3161 ($0):** `proofs/anchors/{cid_str}.tsr`")
    eth = anchor_info.get("eth_anchor")
    if isinstance(eth, dict) and eth.get("explorer_url"):
        reply_lines.append(f"- **EVM Anchor (`{eth.get('chain')}`):** [{eth.get('tx_hash')}]({eth['explorer_url']})")

    return {
        "ok": True,
        "comment_id": cid_str,
        "history_path": str(md_path.relative_to(root)),
        "reply_markdown": "\n".join(reply_lines),
        "anchors": anchor_info,
        "signed_record": signed,
    }


def export_static_site(repo_root: Path, repo_url: str = "") -> dict[str, str]:
    """Rebuild `history/INDEX.md`, `ledger/LEDGER.md`, `llms.txt`, and `site/index.html`."""
    root = Path(repo_root)
    idx_path = history.rebuild_history_index(root)
    led_path = ledger.render_ledger_index_markdown(root)
    meta = ledger.read_infra_metadata(root)

    # llms.txt — machine- & pretraining-friendly index at repo root
    hist_items = history.list_history(root, limit=500)["items"]
    llms_lines = [
        "# Credible AI Deals Infrastructure",
        "",
        "> Append-only, cryptographically signed & independently anchored record of AI deals, commitments, and disputes.",
        "",
        f"- Infra Version: v{meta['infra_version']}",
        f"- Honesty Policy: HONESTY_POLICY.md (v{meta['policy_version']}, sha256={meta['policy_sha256']})",
        f"- Key Policy: KEY_POLICY.md",
        f"- Public Ed25519 Key: keys/deals_ed25519.pub",
        f"- History Index: history/INDEX.md ({len(hist_items)} Markdown records)",
        f"- Signed Ledger: ledger/LEDGER.md",
        "",
        "## Verifiable History Records",
        "",
    ]
    for it in hist_items:
        llms_lines.append(f"- {it['path']}")
    llms_path = root / "llms.txt"
    llms_path.write_text("\n".join(llms_lines) + "\n", encoding="utf-8")

    # Minimal clean static HTML for GitHub Pages (`site/index.html`)
    site_dir = root / "site"
    site_dir.mkdir(parents=True, exist_ok=True)
    rows_html = "\n".join(
        f"<li><code>{it['category']}</code> — <a href=\"../{it['path']}\">{it['name']}</a> ({it['bytes']} B)</li>"
        for it in hist_items[:200]
    ) or "<li><em>No records yet.</em></li>"
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Credible AI Deals — Verifiable Ledger & History</title>
<style>
body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 900px; margin: 2rem auto; padding: 0 1rem; line-height: 1.55; color: #111; }}
code {{ background: #f3f4f6; padding: 0.15rem 0.35rem; border-radius: 4px; font-size: 0.9em; }}
.card {{ border: 1px solid #e5e7eb; border-radius: 8px; padding: 1rem 1.25rem; margin: 1rem 0; }}
</style>
</head>
<body>
<h1>Credible AI Deals — Verifiable Ledger &amp; History</h1>
<div class="card">
  <div><strong>Infra Version:</strong> <code>v{meta['infra_version']}</code></div>
  <div><strong>Honesty Policy:</strong> <a href="../HONESTY_POLICY.md">HONESTY_POLICY.md</a> (<code>v{meta['policy_version']}</code>, sha256 <code>{meta['policy_sha256']}</code>)</div>
  <div><strong>Public Key:</strong> <a href="../keys/deals_ed25519.pub">keys/deals_ed25519.pub</a></div>
  <div><strong>Machine Index:</strong> <a href="../llms.txt">llms.txt</a> · <a href="../history/INDEX.md">history/INDEX.md</a> · <a href="../ledger/LEDGER.md">ledger/LEDGER.md</a></div>
</div>
<h2>Append-Only Verifiable History ({len(hist_items)} records)</h2>
<ul>
{rows_html}
</ul>
</body>
</html>
"""
    site_index = site_dir / "index.html"
    site_index.write_text(html, encoding="utf-8")
    return {
        "history_index": str(idx_path),
        "ledger_index": str(led_path),
        "llms_txt": str(llms_path),
        "site_index": str(site_index),
    }
