"""Pluggable zero-cost & optional paid mirroring backends for Credible AI Deals.

Always-on free mirrors:
- Local deterministic IPFS CIDv1 (`raw` codec 0x55, sha2-256) + public IPFS gateway links
- Free multi-root cryptographic anchoring (Sigstore Rekor + OpenTimestamps BTC + FreeTSA RFC 3161)
- Static Markdown / `llms.txt` / GitHub Pages export

Optional mirrors (enabled via environment variables, never required):
- Pinata IPFS pinning (`PINATA_JWT`)
- Local Kubo IPFS node (`IPFS_API_URL`, e.g. `http://127.0.0.1:5001`)
- Internet Archive Wayback Machine (`archive_wayback(url)`)
- S3 / GCS object mirror (`DEALS_MIRROR_CLOUD_URI`, e.g. `s3://...` or `gs://...`)
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from credible_deals_infra.turn_logger import compute_cidv1_raw


def build_public_safe_envelope(signed_record: dict[str, Any]) -> dict[str, Any]:
    """Strip private plaintext fields before mirroring so private deals only expose commitments."""
    vis = str(signed_record.get("visibility", "public"))
    if vis == "public":
        return dict(signed_record)
    safe = {}
    for k, v in signed_record.items():
        if k in ("terms", "user_text", "assistant_text", "reasoning_text", "system_prompt", "notes", "history"):
            continue
        safe[k] = v
    return safe


def canonical_envelope_bytes(envelope: dict[str, Any]) -> bytes:
    return json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def compute_ipfs_mirror(envelope: dict[str, Any], out_dir: Path | None = None) -> dict[str, Any]:
    """Compute deterministic IPFS CIDv1 (and optionally pin to local Kubo or Pinata if configured)."""
    raw = canonical_envelope_bytes(envelope)
    cid = compute_cidv1_raw(raw)
    sha = hashlib.sha256(raw).hexdigest()
    result: dict[str, Any] = {
        "backend": "ipfs_cidv1",
        "cost_usd": 0.0,
        "cid": cid,
        "sha256": sha,
        "bytes": len(raw),
        "gateway_urls": [
            f"https://ipfs.io/ipfs/{cid}",
            f"https://dweb.link/ipfs/{cid}",
        ],
        "pinned_remote": False,
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        blob = out_dir / f"{cid}.json"
        if not blob.exists():
            blob.write_bytes(raw)
        result["local_blob"] = str(blob)

    # Optional Pinata pinning if PINATA_JWT is provided (Pinata offers a free tier)
    pinata_jwt = os.environ.get("PINATA_JWT", "").strip()
    if pinata_jwt:
        try:
            body = json.dumps({"pinataContent": envelope, "pinataMetadata": {"name": f"cdi-{sha[:12]}"}}).encode("utf-8")
            req = urllib.request.Request(
                "https://api.pinata.cloud/pinning/pinJSONToIPFS",
                data=body,
                headers={
                    "Authorization": f"Bearer {pinata_jwt}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                pdata = json.loads(resp.read().decode("utf-8"))
                result["pinata_cid"] = pdata.get("IpfsHash")
                result["pinned_remote"] = True
        except Exception as exc:
            result["pinata_error"] = str(exc)

    # Optional local Kubo IPFS node if IPFS_API_URL is set
    kubo_url = os.environ.get("IPFS_API_URL", "").strip()
    if kubo_url:
        try:
            boundary = "----CredibleDealsIPFSBoundary"
            mp = (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{sha[:12]}.json"\r\n'
                f"Content-Type: application/json\r\n\r\n"
            ).encode("utf-8") + raw + f"\r\n--{boundary}--\r\n".encode("utf-8")
            req = urllib.request.Request(
                f"{kubo_url.rstrip('/')}/api/v0/add?cid-version=1&raw-leaves=true&pin=true",
                data=mp,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                kdata = json.loads(resp.read().decode("utf-8"))
                result["kubo_cid"] = kdata.get("Hash")
                result["pinned_remote"] = True
        except Exception as exc:
            result["kubo_error"] = str(exc)

    return result


def sync_cloud_mirror(local_dir: Path, cloud_uri: str | None = None) -> dict[str, Any]:
    """Optional S3 / GCS mirror sync if DEALS_MIRROR_CLOUD_URI or `cloud_uri` is provided."""
    uri = (cloud_uri or os.environ.get("DEALS_MIRROR_CLOUD_URI", "")).strip()
    if not uri:
        return {"backend": "cloud_mirror", "skipped": True, "reason": "no DEALS_MIRROR_CLOUD_URI set"}
    if uri.startswith("s3://") and shutil.which("aws"):
        cmd = ["aws", "s3", "sync", str(local_dir), uri]
    elif uri.startswith("gs://") and shutil.which("gcloud"):
        cmd = ["gcloud", "storage", "rsync", "-r", str(local_dir), uri]
    else:
        return {"backend": "cloud_mirror", "skipped": True, "reason": f"unsupported uri or missing CLI: {uri}"}
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    return {
        "backend": "cloud_mirror",
        "uri": uri,
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stderr": proc.stderr[-300:] if proc.stderr else "",
    }
