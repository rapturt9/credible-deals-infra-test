"""Append-only, pretraining-friendly Markdown archive under `history/`.

Design guarantees:
- Every deal, dispute, AI record, conversation turn chain, and anchored GitHub comment is saved
  as clean Markdown under `history/` with clickable links to cryptographic proofs & anchors
  (Ed25519 signature, Sigstore Rekor URL, OpenTimestamps .ots, FreeTSA .tsr, IPFS CIDv1,
  optional Base/Ethereum tx URL, and optional Git LFS checkable arithmetic trace).
- **Cannot overwrite:** Record files under `history/{deals,disputes,records,comments}/` are
  created exclusively (`open(..., "x")`); attempting to overwrite an existing record raises
  `FileExistsError`.
- **Git append-only verification:** `check_git_history_append_only()` verifies via `git diff`
  that no previously committed file under `history/{deals,disputes,records,comments}/` or
  previously committed line in `ledger/*.jsonl` was modified or deleted.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from credible_deals_infra import ledger

IMMUTABLE_SUBDIRS = ("deals", "disputes", "records", "comments")
ALL_SUBDIRS = ("deals", "disputes", "records", "turns", "comments")


def _safe_slug(raw: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw or "").strip())
    s = s.strip("._-") or "record"
    return s[:96]


def ensure_history_layout(repo_root: Path) -> Path:
    root = Path(repo_root)
    hdir = root / "history"
    for sub in ALL_SUBDIRS:
        (hdir / sub).mkdir(parents=True, exist_ok=True)
    readme = hdir / "README.md"
    if not readme.exists():
        readme.write_text(
            "# Credible AI Deals — Append-Only Verifiable History\n\n"
            "This directory is an **append-only, pretraining-friendly Markdown archive** of every deal,\n"
            "dispute, AI-committed record, conversation turn chain, and anchored GitHub comment.\n\n"
            "## Integrity Guarantees\n\n"
            "1. **No Overwrites:** Individual files under `history/deals/`, `history/disputes/`,\n"
            "   `history/records/`, and `history/comments/` are write-once (`O_EXCL`). CI rejects any\n"
            "   commit that modifies or deletes an existing record or ledger line.\n"
            "2. **Cryptographic Provenance:** Every file embeds its Ed25519-signed canonical JSON,\n"
            "   pinned `HONESTY_POLICY.md` SHA-256, content-addressed IPFS CIDv1, and links to\n"
            "   zero-cost independent anchors (Sigstore Rekor, OpenTimestamps Bitcoin, FreeTSA RFC 3161)\n"
            "   plus optional Base/Ethereum calldata and Git LFS checkable arithmetic traces.\n"
            "3. **MCP Access:** Agents can read any file via `list_history` / `read_history` and append\n"
            "   new signed records via `commit_ai_record` / `commit_deal` / `commit_chat_turn`,\n"
            "   never mutating prior history.\n\n"
            "See [INDEX.md](INDEX.md) for the complete chronological index and [`../HONESTY_POLICY.md`](../HONESTY_POLICY.md) for policy terms.\n",
            encoding="utf-8",
        )
    return hdir


def _format_anchor_links(anchor_info: dict[str, Any] | None, rel_prefix: str = "../..") -> list[str]:
    if not anchor_info:
        return []
    lines: list[str] = ["", "## Independent Cryptographic Anchors & Proofs", ""]
    anchors = anchor_info.get("anchors") or {}
    files = anchor_info.get("files") or {}

    rekor = anchors.get("rekor")
    if isinstance(rekor, dict):
        url = rekor.get("verify_url", "")
        idx = rekor.get("log_index", "")
        lines.append(
            f"- **Sigstore Rekor Transparency Log ($0):** Log Index [`{idx}`]({url}) "
            f"(SET verified: `{rekor.get('set_verified')}`, integratedTime: `{rekor.get('integrated_time')}`)"
        )

    ots = anchors.get("opentimestamps")
    if isinstance(ots, dict):
        cals = ", ".join(ots.get("calendars_accepted") or [])
        ots_file = files.get("ots", "")
        link = f"[`{Path(ots_file).name}`]({rel_prefix}/proofs/anchors/{Path(ots_file).name})" if ots_file else "embedded"
        lines.append(f"- **OpenTimestamps Bitcoin Anchor ($0):** {link} (calendars: `{cals}`)")

    ftsa = anchors.get("freetsa")
    if isinstance(ftsa, dict):
        tsr_file = files.get("tsr", "")
        link = f"[`{Path(tsr_file).name}`]({rel_prefix}/proofs/anchors/{Path(tsr_file).name})" if tsr_file else "embedded"
        lines.append(
            f"- **FreeTSA RFC 3161 Timestamp ($0):** {link} "
            f"(OpenSSL verified: `{ftsa.get('openssl_verified')}`)"
        )

    eth = anchor_info.get("eth_anchor") or anchors.get("eth")
    if isinstance(eth, dict) and eth.get("tx_hash"):
        tx_url = eth.get("explorer_url") or eth.get("tx_hash")
        lines.append(
            f"- **EVM Calldata Anchor (`{eth.get('chain', 'base')}`):** "
            f"[`{eth['tx_hash']}`]({tx_url})"
        )

    ipfs = anchor_info.get("ipfs")
    if isinstance(ipfs, dict) and ipfs.get("cid"):
        cid = ipfs["cid"]
        lines.append(f"- **IPFS CIDv1 ($0 content-addressed):** [`{cid}`](https://ipfs.io/ipfs/{cid})")

    bundle_file = files.get("bundle", "")
    if bundle_file:
        lines.append(
            f"- **Anchor Receipt Bundle:** [`{Path(bundle_file).name}`]({rel_prefix}/proofs/anchors/{Path(bundle_file).name})"
        )

    return lines if len(lines) > 3 else []


def render_history_markdown(
    record: dict[str, Any],
    category: str,
    title: str | None = None,
    body_markdown: str = "",
    anchor_info: dict[str, Any] | None = None,
) -> str:
    """Render an immutable pretraining-friendly Markdown document for `history/<category>/`."""
    rec_id = str(
        record.get("deal_id")
        or record.get("record_id")
        or record.get("comment_id")
        or record.get("conv_id")
        or "record"
    )
    heading = title or f"{category.rstrip('s').title()}: `{rec_id}`"
    lines = [
        f"# {heading}",
        "",
        f"- **Category:** `{category}`",
        f"- **Record ID:** `{rec_id}`",
        f"- **Recorded UTC:** `{record.get('recorded_utc') or record.get('timestamp_utc') or datetime.now(timezone.utc).isoformat()}`",
        f"- **Status:** `{record.get('status') or record.get('record_type') or 'committed'}`",
        f"- **Visibility:** `{record.get('visibility', 'public')}`",
        f"- **Infra / Policy:** `v{record.get('infra_version', '')}` / [`HONESTY_POLICY.md`](../../HONESTY_POLICY.md) (`v{record.get('policy_version', '')}`, sha256 `{record.get('policy_sha256', '')}`)",
        f"- **Payload SHA-256:** `{record.get('payload_sha256', '')}`",
        f"- **Signer Ed25519 PubKey:** `{record.get('signer_pub_hex', '')}`",
        f"- **Ed25519 Signature:** `{record.get('sig_ed25519_hex', '')}`",
    ]
    for fld, lbl in (
        ("model", "Model"),
        ("recipient", "Recipient"),
        ("charity_id", "Charity"),
        ("amount_usdc", "Amount (USDC)"),
        ("tx_hash", "Settlement / Anchor Tx"),
        ("ipfs_cid", "IPFS CIDv1"),
        ("github_url", "GitHub URL"),
        ("author", "Author"),
    ):
        if record.get(fld) not in (None, ""):
            lines.append(f"- **{lbl}:** `{record[fld]}`")

    if record.get("checkable_trace_path"):
        ctp = str(record["checkable_trace_path"])
        lines.append(f"- **Checkable Calculation Proof (Git LFS):** [`{ctp}`](../../{ctp})")

    if body_markdown.strip():
        lines.extend(["", "## Details", "", body_markdown.strip()])
    elif record.get("visibility", "public") == "public":
        if record.get("terms"):
            lines.extend(["", "## Terms", "", str(record["terms"])])
        if record.get("notes"):
            lines.extend(["", "## Notes", "", str(record["notes"])])
        if record.get("summary"):
            lines.extend(["", "## Summary", "", str(record["summary"])])
    else:
        lines.extend([
            "",
            "## Privacy Notice",
            "",
            "This record has `visibility: private`. Plaintext terms/content are kept out of git; "
            "only the salted cryptographic commitment hash and Ed25519 signature are published here.",
        ])

    lines.extend(_format_anchor_links(anchor_info))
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


def write_immutable_history_file(
    repo_root: Path,
    category: str,
    record: dict[str, Any],
    filename_stem: str | None = None,
    title: str | None = None,
    body_markdown: str = "",
    anchor_info: dict[str, Any] | None = None,
) -> Path:
    """Write a write-once Markdown file under `history/<category>/`. Raises `FileExistsError` on overwrite attempt."""
    if category not in IMMUTABLE_SUBDIRS:
        raise ValueError(f"category must be one of {IMMUTABLE_SUBDIRS}, got {category!r}")
    hdir = ensure_history_layout(repo_root)
    ts = str(record.get("recorded_utc") or record.get("timestamp_utc") or datetime.now(timezone.utc).isoformat())
    date_prefix = ts[:10] if len(ts) >= 10 and ts[4] == "-" else datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rec_id = str(
        filename_stem
        or record.get("deal_id")
        or record.get("record_id")
        or record.get("comment_id")
        or str(record.get("payload_sha256", ""))[:12]
    )
    fname = f"{date_prefix}_{_safe_slug(rec_id)}.md"
    target = (hdir / category / fname).resolve()
    allowed_dir = (hdir / category).resolve()
    if allowed_dir not in target.parents:
        raise ValueError("path traversal rejected")

    content = render_history_markdown(
        record=record,
        category=category,
        title=title,
        body_markdown=body_markdown,
        anchor_info=anchor_info,
    )
    # Strict O_CREAT | O_EXCL write-once enforcement: NEVER overwrite an existing history record!
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
    except Exception:
        try:
            target.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    return target


def append_turn_history_markdown(repo_root: Path, conv_id: str, signed_turn: dict[str, Any]) -> Path:
    """Append a hash-chained turn entry to `history/turns/<conv_id>.md` without altering previous turns."""
    hdir = ensure_history_layout(repo_root)
    fname = f"{_safe_slug(conv_id)}.md"
    target = (hdir / "turns" / fname).resolve()
    if (hdir / "turns").resolve() not in target.parents:
        raise ValueError("path traversal rejected")

    turn_idx = signed_turn.get("turn_index", 0)
    vis = signed_turn.get("visibility", "private")
    if not target.exists():
        header = (
            f"# Conversation Turn Chain: `{conv_id}`\n\n"
            f"- **Model:** `{signed_turn.get('model', '')}`\n"
            f"- **Visibility:** `{vis}`\n"
            f"- **Chain JSONL:** [`ledger/turn_chains/{fname[:-3]}.jsonl`](../../ledger/turn_chains/{fname[:-3]}.jsonl)\n\n"
        )
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(header)

    section_lines = [
        f"## Turn {turn_idx} (`{signed_turn.get('timestamp_utc', '')}`)",
        "",
        f"- **Nonce:** `{signed_turn.get('nonce', '')}`",
        f"- **Prev Turn SHA-256:** `{signed_turn.get('prev_turn_sha256', '')}`",
        f"- **Payload SHA-256:** `{signed_turn.get('payload_sha256', '')}`",
        f"- **IPFS CIDv1:** `{signed_turn.get('ipfs_cid', '')}`",
        f"- **Ed25519 Sig:** `{signed_turn.get('sig_ed25519_hex', '')}`",
    ]
    if vis == "public":
        if signed_turn.get("user_text"):
            section_lines.extend(["", "**User:**", "", str(signed_turn["user_text"])])
        if signed_turn.get("assistant_text"):
            section_lines.extend(["", "**Assistant:**", "", str(signed_turn["assistant_text"])])
    else:
        section_lines.append(
            f"- **Private Commitments:** user=`{signed_turn.get('user_sha256', '')}`, "
            f"assistant=`{signed_turn.get('assistant_sha256', '')}`"
        )
    section_lines.append("")
    with target.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(section_lines) + "\n")
    return target


def rebuild_history_index(repo_root: Path) -> Path:
    """Regenerate deterministic `history/INDEX.md` linking every immutable Markdown file in `history/`."""
    root = Path(repo_root)
    hdir = ensure_history_layout(root)
    meta = ledger.read_infra_metadata(root)
    lines = [
        "# Credible AI Deals — History Index",
        "",
        f"- **Infra Version:** `v{meta['infra_version']}`",
        f"- **Honesty Policy:** [`HONESTY_POLICY.md`](../HONESTY_POLICY.md) (`v{meta['policy_version']}`, sha256 `{meta['policy_sha256']}`)",
        "",
    ]
    total = 0
    for sub in ALL_SUBDIRS:
        files = sorted((hdir / sub).glob("*.md"))
        lines.append(f"## {sub.title()} ({len(files)})")
        lines.append("")
        if not files:
            lines.append("- _(none yet)_")
        else:
            for f in files:
                rel = f"{sub}/{f.name}"
                total += 1
                lines.append(f"- [`{f.name}`]({rel})")
        lines.append("")
    lines.insert(4, f"- **Total Indexed Markdown Records:** `{total}`")
    idx_path = hdir / "INDEX.md"
    idx_path.write_text("\n".join(lines), encoding="utf-8")
    return idx_path


def list_history(repo_root: Path, category: str | None = None, limit: int = 100) -> dict[str, Any]:
    """List files in `history/` safely for MCP/CLI consumers."""
    root = Path(repo_root)
    hdir = ensure_history_layout(root)
    cats = [category] if category and category in ALL_SUBDIRS else list(ALL_SUBDIRS)
    items: list[dict[str, Any]] = []
    for sub in cats:
        for f in sorted((hdir / sub).glob("*.md"), reverse=True):
            items.append({
                "category": sub,
                "path": f"history/{sub}/{f.name}",
                "name": f.name,
                "bytes": f.stat().st_size,
            })
            if len(items) >= limit:
                break
    return {
        "history_dir": "history",
        "index_path": "history/INDEX.md",
        "count": len(items),
        "items": items,
    }


def read_history(repo_root: Path, rel_path: str, max_chars: int = 32000) -> dict[str, Any]:
    """Read a Markdown file inside `history/` safely (strictly read-only, blocks path traversal)."""
    root = Path(repo_root).resolve()
    hdir = (root / "history").resolve()
    norm = str(rel_path or "").lstrip("/")
    if norm.startswith("history/"):
        target = (root / norm).resolve()
    else:
        target = (hdir / norm).resolve()
    if hdir not in target.parents and target != hdir:
        raise ValueError(f"path {rel_path!r} escapes history/")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"history file not found: {rel_path}")
    text = target.read_text(encoding="utf-8")
    truncated = len(text) > max_chars
    return {
        "path": str(target.relative_to(root)),
        "bytes": target.stat().st_size,
        "truncated": truncated,
        "content": text[:max_chars],
    }


def check_git_history_append_only(repo_root: Path, base_ref: str = "HEAD~1") -> tuple[bool, list[str]]:
    """Verify via git that no existing files in `history/{deals,disputes,records,comments}/`
    were modified or deleted, and no existing lines in `ledger/*.jsonl` were altered or removed.
    """
    root = Path(repo_root)
    if not (root / ".git").exists():
        return True, []
    # Check if base_ref exists
    chk = subprocess.run(["git", "rev-parse", "--verify", base_ref], cwd=root, capture_output=True, text=True)
    if chk.returncode != 0:
        return True, []  # Single-commit repo

    errors: list[str] = []
    # 1. Immutable history subdirectories: no Modified (M), Deleted (D), or Renamed (R) files allowed
    immut_paths = [f"history/{sub}" for sub in IMMUTABLE_SUBDIRS]
    diff_cmd = ["git", "diff", "--name-status", "--diff-filter=MDR", base_ref, "HEAD", "--"] + immut_paths
    res = subprocess.run(diff_cmd, cwd=root, capture_output=True, text=True)
    for line in res.stdout.splitlines():
        if line.strip():
            errors.append(f"APPEND-ONLY VIOLATION in history/: {line.strip()}")

    # 2. Append-only ledger JSONL files: no deletions/modifications of existing lines
    ledger_diff = subprocess.run(
        ["git", "diff", "-U0", base_ref, "HEAD", "--", "ledger/*.jsonl", "ledger/turn_chains/*.jsonl"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    for line in ledger_diff.stdout.splitlines():
        if line.startswith("-") and not line.startswith("---"):
            errors.append(f"APPEND-ONLY VIOLATION in ledger JSONL (removed/edited line): {line[:140]}")

    return len(errors) == 0, errors
