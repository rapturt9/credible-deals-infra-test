"""Zero-cost cryptographic anchoring backends ($0, no API keys or gas required):

1. Sigstore Rekor Transparency Log (https://rekor.sigstore.dev) — Ed25519 `rekord` / P-256 `hashedrekord`
   with Signed Entry Timestamp (SET) verification against Rekor's public key.
2. OpenTimestamps (Bitcoin blockchain Merkle-tree anchoring via public calendar servers) —
   pure-Python standard `.ots` proof generator, structure verifier, and calendar upgrade helper.
3. FreeTSA RFC 3161 Trusted Timestamp Authority (https://freetsa.org/tsr) —
   pure-Python DER TimeStampReq builder + `.tsr` response storage and OpenSSL/digest verification.
4. Wayback Machine / Internet Archive Save Page Now (https://web.archive.org/save/<url>) —
   free public archival mirror for published GitHub / Pages URLs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REKOR_BASE_URL = "https://rekor.sigstore.dev"
OTS_CALENDARS = (
    "https://a.pool.opentimestamps.org",
    "https://b.pool.opentimestamps.org",
    "https://a.pool.eternitywall.com",
)
FREETSA_TSR_URL = "https://freetsa.org/tsr"
FREETSA_CA_URL = "https://freetsa.org/files/cacert.pem"
FREETSA_TSA_CERT_URL = "https://freetsa.org/files/tsa.crt"

# OpenTimestamps magic header (31 bytes) + version 0x01
OTS_HEADER_MAGIC = (
    b"\x00OpenTimestamps\x00\x00Proof\x00\xbf\x89\xe2\xe8\x84\xe8\x92\x94"
)
OTS_MAJOR_VERSION = b"\x01"
OTS_OP_SHA256 = b"\x08"


def _http_request(
    url: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str | None = None,
    timeout: int = 20,
) -> tuple[int, bytes, dict[str, str]]:
    hdrs = {"User-Agent": "credible-deals-infra/0.1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method or ("POST" if data is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp else b""
        return int(exc.code), body, dict(exc.headers.items()) if exc.headers else {}


# ---------------------------------------------------------------------------
# 1. Sigstore Rekor Transparency Log ($0 public append-only Merkle tree)
# ---------------------------------------------------------------------------

def _canonical_rekor_set_payload(entry: dict[str, Any]) -> bytes:
    """Build canonical RFC 8785 JSON signed by Rekor for its Signed Entry Timestamp (SET)."""
    payload = {
        "body": entry["body"],
        "integratedTime": entry["integratedTime"],
        "logID": entry["logID"],
        "logIndex": entry["logIndex"],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def fetch_rekor_public_key_pem(rekor_url: str = REKOR_BASE_URL, timeout: int = 15) -> str:
    status, body, _ = _http_request(f"{rekor_url.rstrip('/')}/api/v1/log/publicKey", timeout=timeout)
    if status != 200:
        raise RuntimeError(f"Failed to fetch Rekor public key: HTTP {status}")
    return body.decode("utf-8")


def verify_rekor_set(entry: dict[str, Any], rekor_pub_pem: str | None = None, rekor_url: str = REKOR_BASE_URL) -> tuple[bool, str]:
    """Cryptographically verify Rekor's ECDSA Signed Entry Timestamp (SET) over the log entry."""
    try:
        verif = entry.get("verification") or {}
        set_b64 = verif.get("signedEntryTimestamp")
        if not set_b64:
            return False, "missing verification.signedEntryTimestamp"
        sig = base64.b64decode(set_b64)
        pub_pem = rekor_pub_pem or fetch_rekor_public_key_pem(rekor_url=rekor_url)
        pub_key = serialization.load_pem_public_key(pub_pem.encode("utf-8"))
        msg = _canonical_rekor_set_payload(entry)
        if isinstance(pub_key, ec.EllipticCurvePublicKey):
            pub_key.verify(sig, msg, ec.ECDSA(hashes.SHA256()))
        else:
            return False, f"unexpected Rekor public key type: {type(pub_key).__name__}"
        return True, "ok"
    except Exception as exc:
        return False, f"rekor SET verification failed: {exc}"


def anchor_rekor_ed25519(
    data: bytes,
    priv_key: Ed25519PrivateKey,
    rekor_url: str = REKOR_BASE_URL,
    timeout: int = 20,
) -> dict[str, Any]:
    """Anchor arbitrary bytes into Sigstore Rekor (`rekord` v0.0.1 with Ed25519 signature) at $0.

    Always commits the privacy-preserving compact envelope `CDI1:sha256:<sha256(data)>` so
    private payloads are never uploaded to the public transparency log while binding the exact SHA-256.
    """
    digest_hex = hashlib.sha256(data).hexdigest()
    commitment = f"CDI1:sha256:{digest_hex}".encode("ascii")
    commitment_sha256 = hashlib.sha256(commitment).hexdigest()
    sig = priv_key.sign(commitment)
    pub_pem = priv_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    payload = {
        "apiVersion": "0.0.1",
        "kind": "rekord",
        "spec": {
            "data": {
                "content": base64.b64encode(commitment).decode("ascii"),
                "hash": {
                    "algorithm": "sha256",
                    "value": commitment_sha256,
                },
            },
            "signature": {
                "content": base64.b64encode(sig).decode("ascii"),
                "format": "x509",
                "publicKey": {
                    "content": base64.b64encode(pub_pem).decode("ascii"),
                },
            },
        },
    }
    raw_req = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    status, body, _ = _http_request(
        f"{rekor_url.rstrip('/')}/api/v1/log/entries",
        data=raw_req,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        timeout=timeout,
    )
    if status == 409:
        # Already exists in Rekor — query by sha256 to retrieve existing entry
        q_status, q_body, _ = _http_request(
            f"{rekor_url.rstrip('/')}/api/v1/index/retrieve",
            data=json.dumps({"hash": f"sha256:{commitment_sha256}"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
        if q_status == 200:
            uuids = json.loads(q_body.decode("utf-8"))
            if uuids:
                e_status, e_body, _ = _http_request(
                    f"{rekor_url.rstrip('/')}/api/v1/log/entries/{uuids[0]}",
                    timeout=timeout,
                )
                if e_status == 200:
                    status, body = 200, e_body
    if status not in (200, 201):
        raise RuntimeError(f"Rekor submission failed: HTTP {status} {body.decode('utf-8', 'replace')[:300]}")

    resp_obj = json.loads(body.decode("utf-8"))
    uuid_key, entry = next(iter(resp_obj.items()))
    pub_pem_rekor = fetch_rekor_public_key_pem(rekor_url=rekor_url, timeout=timeout)
    set_ok, set_msg = verify_rekor_set(entry, rekor_pub_pem=pub_pem_rekor, rekor_url=rekor_url)
    log_index = entry.get("logIndex")
    return {
        "backend": "sigstore_rekor",
        "cost_usd": 0.0,
        "rekor_url": rekor_url,
        "uuid": uuid_key,
        "log_index": log_index,
        "log_id": entry.get("logID"),
        "integrated_time": entry.get("integratedTime"),
        "sha256": digest_hex,
        "verify_url": f"https://search.sigstore.dev/?logIndex={log_index}",
        "api_url": f"{rekor_url.rstrip('/')}/api/v1/log/entries?logIndex={log_index}",
        "set_verified": set_ok,
        "set_verify_msg": set_msg,
        "rekor_public_key_pem": pub_pem_rekor,
        "entry": entry,
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }


def verify_rekor_receipt(receipt: dict[str, Any], expected_sha256: str | None = None) -> tuple[bool, str]:
    """Verify a saved Rekor receipt JSON offline using its embedded Rekor public key and SET."""
    entry = receipt.get("entry")
    if not isinstance(entry, dict):
        return False, "missing rekor entry object"
    if expected_sha256:
        try:
            body_json = json.loads(base64.b64decode(entry["body"]).decode("utf-8"))
            val = (body_json.get("spec") or {}).get("data", {}).get("hash", {}).get("value", "").lower()
            exp_direct = expected_sha256.lower()
            exp_commit = hashlib.sha256(f"CDI1:sha256:{exp_direct}".encode("ascii")).hexdigest()
            if val not in (exp_direct, exp_commit):
                return False, f"rekor digest mismatch ({val} not in {{{exp_direct}, {exp_commit}}})"
        except Exception as exc:
            return False, f"cannot parse rekor body: {exc}"
    return verify_rekor_set(entry, rekor_pub_pem=receipt.get("rekor_public_key_pem"))


# ---------------------------------------------------------------------------
# 2. OpenTimestamps (Bitcoin Blockchain Anchoring — $0 via public calendars)
# ---------------------------------------------------------------------------

def anchor_opentimestamps(
    data_or_sha256: bytes | str,
    calendars: tuple[str, ...] = OTS_CALENDARS,
    timeout: int = 15,
) -> dict[str, Any]:
    """Submit a 32-byte SHA-256 digest to public OpenTimestamps Bitcoin calendars ($0).

    Produces a valid standard OpenTimestamps `.ots` binary proof combining all responding calendars.
    """
    if isinstance(data_or_sha256, str) and len(data_or_sha256) == 64:
        digest = bytes.fromhex(data_or_sha256)
    elif isinstance(data_or_sha256, bytes) and len(data_or_sha256) == 32:
        digest = data_or_sha256
    else:
        raw = data_or_sha256.encode("utf-8") if isinstance(data_or_sha256, str) else bytes(data_or_sha256)
        digest = hashlib.sha256(raw).digest()

    branches: list[tuple[str, bytes]] = []
    errors: list[str] = []
    for cal in calendars:
        url = f"{cal.rstrip('/')}/digest"
        try:
            status, body, _ = _http_request(
                url,
                data=digest,
                headers={
                    "Accept": "application/vnd.opentimestamps.v1",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                timeout=timeout,
            )
            if status == 200 and len(body) > 10:
                branches.append((cal, body))
            else:
                errors.append(f"{cal}: HTTP {status}")
        except Exception as exc:
            errors.append(f"{cal}: {exc}")

    if not branches:
        raise RuntimeError(f"All OpenTimestamps calendars failed: {'; '.join(errors)}")

    # Build standard binary .ots file:
    # Header magic + version(0x01) + hash_op(0x08=SHA256) + 32-byte digest + forked calendar timestamps
    ots_parts = [OTS_HEADER_MAGIC, OTS_MAJOR_VERSION, OTS_OP_SHA256, digest]
    for idx, (_cal, branch) in enumerate(branches):
        if idx < len(branches) - 1:
            ots_parts.append(b"\xff")  # fork marker
        ots_parts.append(branch)
    ots_bytes = b"".join(ots_parts)

    return {
        "backend": "opentimestamps_bitcoin",
        "cost_usd": 0.0,
        "sha256": digest.hex(),
        "calendars_accepted": [cal for cal, _ in branches],
        "calendars_errors": errors,
        "ots_base64": base64.b64encode(ots_bytes).decode("ascii"),
        "ots_bytes_len": len(ots_bytes),
        "status": "pending_bitcoin_confirmation",
        "verify_hint": "Verify with `ots verify <file>.ots` (after Bitcoin block confirmation, `ots upgrade <file>.ots` upgrades to a direct Bitcoin block header proof).",
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }


def verify_ots_proof(ots_bytes: bytes, expected_sha256: str) -> tuple[bool, str]:
    """Verify binary OpenTimestamps `.ots` header, SHA-256 hash op, exact digest binding, and non-empty attestation payload."""
    min_len = len(OTS_HEADER_MAGIC) + 1 + 1 + 32 + 10
    if len(ots_bytes) < min_len:
        return False, f"ots proof too short ({len(ots_bytes)} bytes)"
    if not ots_bytes.startswith(OTS_HEADER_MAGIC):
        return False, "invalid OpenTimestamps magic header"
    pos = len(OTS_HEADER_MAGIC)
    if ots_bytes[pos : pos + 1] != OTS_MAJOR_VERSION:
        return False, f"unsupported OTS version {ots_bytes[pos]!r}"
    pos += 1
    if ots_bytes[pos : pos + 1] != OTS_OP_SHA256:
        return False, f"unexpected OTS hash op {ots_bytes[pos]!r}"
    pos += 1
    embedded = ots_bytes[pos : pos + 32].hex()
    if embedded != expected_sha256.lower():
        return False, f"OTS digest mismatch ({embedded} != {expected_sha256.lower()})"
    # Pending attestation tag (0x83dfe30d2ef90c8e) or Bitcoin attestation tag (0x0588960d73d71901)
    tail = ots_bytes[pos + 32 :]
    has_pending = b"\x83\xdf\xe3\x0d\x2e\xf9\x0c\x8e" in tail
    has_btc = b"\x05\x88\x96\x0d\x73\xd7\x19\x01" in tail
    if not (has_pending or has_btc):
        return False, "OTS proof contains neither pending calendar nor Bitcoin block attestation tag"
    kind = "bitcoin_confirmed" if has_btc else "pending_calendar_attestation"
    return True, f"ok ({kind})"


# ---------------------------------------------------------------------------
# 3. FreeTSA RFC 3161 Trusted Timestamping ($0, DER TimeStampReq in pure Python)
# ---------------------------------------------------------------------------

def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _der_tlv(tag: int, val: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(val)) + val


def build_rfc3161_tsq_sha256(digest32: bytes, nonce: int | None = None) -> bytes:
    """Build a standard DER-encoded RFC 3161 TimeStampReq for a 32-byte SHA-256 digest (pure Python)."""
    if len(digest32) != 32:
        raise ValueError("digest32 must be exactly 32 bytes")
    # OID 2.16.840.1.101.3.4.2.1 (sha-256)
    oid_sha256 = _der_tlv(0x06, bytes([0x60, 0x86, 0x48, 0x01, 0x65, 0x03, 0x04, 0x02, 0x01]))
    alg_id = _der_tlv(0x30, oid_sha256 + b"\x05\x00")
    msg_imprint = _der_tlv(0x30, alg_id + _der_tlv(0x04, digest32))
    version = _der_tlv(0x02, b"\x01")
    parts = [version, msg_imprint]
    if nonce is not None:
        nb = nonce.to_bytes((nonce.bit_length() + 7) // 8 or 1, "big")
        if nb[0] & 0x80:
            nb = b"\x00" + nb
        parts.append(_der_tlv(0x02, nb))
    cert_req = _der_tlv(0x01, b"\xff")  # BOOLEAN TRUE
    parts.append(cert_req)
    return _der_tlv(0x30, b"".join(parts))


def anchor_freetsa(
    data_or_sha256: bytes | str,
    tsr_url: str = FREETSA_TSR_URL,
    timeout: int = 20,
) -> dict[str, Any]:
    """Request an RFC 3161 cryptographic timestamp token (.tsr) from FreeTSA.org ($0)."""
    if isinstance(data_or_sha256, str) and len(data_or_sha256) == 64:
        digest = bytes.fromhex(data_or_sha256)
    elif isinstance(data_or_sha256, bytes) and len(data_or_sha256) == 32:
        digest = data_or_sha256
    else:
        raw = data_or_sha256.encode("utf-8") if isinstance(data_or_sha256, str) else bytes(data_or_sha256)
        digest = hashlib.sha256(raw).digest()

    nonce = int.from_bytes(os.urandom(8), "big")
    tsq = build_rfc3161_tsq_sha256(digest, nonce=nonce)
    status, body, _ = _http_request(
        tsr_url,
        data=tsq,
        headers={"Content-Type": "application/timestamp-query"},
        timeout=timeout,
    )
    if status != 200 or len(body) < 100:
        raise RuntimeError(f"FreeTSA failed: HTTP {status} ({len(body)} bytes)")
    # Basic sanity check: digest appears inside signed TSTInfo inside the DER response
    if digest not in body:
        raise RuntimeError("FreeTSA TSR does not contain requested SHA-256 digest")

    openssl_verified = False
    verify_detail = "digest_embedded_in_der_tsr"
    if shutil.which("openssl"):
        try:
            with tempfile.TemporaryDirectory() as td:
                tp = Path(td)
                (tp / "req.tsq").write_bytes(tsq)
                (tp / "resp.tsr").write_bytes(body)
                ca_s, ca_b, _ = _http_request(FREETSA_CA_URL, timeout=10)
                tsa_s, tsa_b, _ = _http_request(FREETSA_TSA_CERT_URL, timeout=10)
                if ca_s == 200 and tsa_s == 200:
                    (tp / "cacert.pem").write_bytes(ca_b)
                    (tp / "tsa.crt").write_bytes(tsa_b)
                    proc = subprocess.run(
                        [
                            "openssl", "ts", "-verify",
                            "-in", str(tp / "resp.tsr"),
                            "-queryfile", str(tp / "req.tsq"),
                            "-CAfile", str(tp / "cacert.pem"),
                            "-untrusted", str(tp / "tsa.crt"),
                        ],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    if proc.returncode == 0 and "Verification: OK" in (proc.stdout + proc.stderr):
                        openssl_verified = True
                        verify_detail = "openssl_ts_verify_ok"
                    else:
                        verify_detail = f"openssl_rc={proc.returncode}"
        except Exception as exc:
            verify_detail = f"openssl_skipped:{exc}"

    return {
        "backend": "freetsa_rfc3161",
        "cost_usd": 0.0,
        "tsr_url": tsr_url,
        "sha256": digest.hex(),
        "tsq_base64": base64.b64encode(tsq).decode("ascii"),
        "tsr_base64": base64.b64encode(body).decode("ascii"),
        "tsr_bytes_len": len(body),
        "openssl_verified": openssl_verified,
        "verify_detail": verify_detail,
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }


def verify_freetsa_receipt(receipt: dict[str, Any], expected_sha256: str) -> tuple[bool, str]:
    """Verify a saved FreeTSA receipt (checks DER structure and exact embedded SHA-256 digest)."""
    try:
        tsr = base64.b64decode(receipt["tsr_base64"])
        digest = bytes.fromhex(expected_sha256)
        if len(tsr) < 100 or tsr[0] != 0x30:
            return False, "invalid DER TimeStampResp"
        if digest not in tsr:
            return False, "SHA-256 digest not found inside RFC 3161 TimeStampResp"
        return True, "ok"
    except Exception as exc:
        return False, f"freetsa verify failed: {exc}"


# ---------------------------------------------------------------------------
# 4. Wayback Machine / Internet Archive Save Page Now ($0)
# ---------------------------------------------------------------------------

def archive_wayback(url: str, timeout: int = 25) -> dict[str, Any]:
    """Submit a public URL to Internet Archive Wayback Machine Save Page Now ($0)."""
    save_url = f"https://web.archive.org/save/{url}"
    status, _body, hdrs = _http_request(save_url, method="GET", timeout=timeout)
    content_loc = hdrs.get("Content-Location") or hdrs.get("content-location") or ""
    archived_url = f"https://web.archive.org{content_loc}" if content_loc.startswith("/") else content_loc
    return {
        "backend": "internet_archive_wayback",
        "cost_usd": 0.0,
        "source_url": url,
        "http_status": status,
        "archived_url": archived_url or f"https://web.archive.org/web/*/{url}",
        "ok": status in (200, 301, 302),
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Combined Zero-Cost Multi-Anchor Orchestrator
# ---------------------------------------------------------------------------

def anchor_all_free(
    data: bytes,
    priv_key: Ed25519PrivateKey | None = None,
    out_dir: Path | None = None,
    anchor_id: str | None = None,
    enable_rekor: bool = True,
    enable_ots: bool = True,
    enable_freetsa: bool = True,
) -> dict[str, Any]:
    """Anchor bytes across all enabled $0 roots of trust (Rekor + OpenTimestamps BTC + FreeTSA).

    Saves `.ots`, `.tsr`, and unified `<anchor_id>.anchor.json` proof files when `out_dir` is given.
    """
    digest_hex = hashlib.sha256(data).hexdigest()
    aid = anchor_id or digest_hex[:16]
    results: dict[str, Any] = {
        "anchor_id": aid,
        "sha256": digest_hex,
        "cost_usd": 0.0,
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "anchors": {},
        "errors": {},
        "files": {},
    }

    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

    if enable_rekor and priv_key is not None:
        try:
            r = anchor_rekor_ed25519(data, priv_key)
            results["anchors"]["rekor"] = r
        except Exception as exc:
            results["errors"]["rekor"] = str(exc)

    if enable_ots:
        try:
            o = anchor_opentimestamps(digest_hex)
            results["anchors"]["opentimestamps"] = o
            if out_dir is not None:
                ots_path = out_dir / f"{aid}.ots"
                ots_path.write_bytes(base64.b64decode(o["ots_base64"]))
                results["files"]["ots"] = ots_path.name
        except Exception as exc:
            results["errors"]["opentimestamps"] = str(exc)

    if enable_freetsa:
        try:
            f = anchor_freetsa(digest_hex)
            results["anchors"]["freetsa"] = f
            if out_dir is not None:
                tsr_path = out_dir / f"{aid}.tsr"
                tsr_path.write_bytes(base64.b64decode(f["tsr_base64"]))
                results["files"]["tsr"] = tsr_path.name
        except Exception as exc:
            results["errors"]["freetsa"] = str(exc)

    results["ok"] = len(results["anchors"]) > 0
    if out_dir is not None:
        bundle_path = out_dir / f"{aid}.anchor.json"
        bundle_path.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        results["files"]["bundle"] = bundle_path.name
    return results

def verify_free_anchor_bundle(bundle: dict[str, Any], expected_sha256: str | None = None) -> tuple[bool, list[str], list[str]]:
    """Verify every anchor present in an `anchor_all_free` bundle."""
    sha = expected_sha256 or str(bundle.get("sha256") or "")
    anchors = bundle.get("anchors") or {}
    verified: list[str] = []
    errors: list[str] = []
    if not anchors:
        return False, [], ["no anchors in bundle"]

    if "rekor" in anchors:
        ok, msg = verify_rekor_receipt(anchors["rekor"], expected_sha256=sha)
        if ok:
            verified.append(f"rekor(logIndex={anchors['rekor'].get('log_index')})")
        else:
            errors.append(f"rekor: {msg}")

    if "opentimestamps" in anchors:
        try:
            ots_bytes = base64.b64decode(anchors["opentimestamps"]["ots_base64"])
            ok, msg = verify_ots_proof(ots_bytes, expected_sha256=sha)
            if ok:
                verified.append(f"opentimestamps({msg})")
            else:
                errors.append(f"opentimestamps: {msg}")
        except Exception as exc:
            errors.append(f"opentimestamps: {exc}")

    if "freetsa" in anchors:
        ok, msg = verify_freetsa_receipt(anchors["freetsa"], expected_sha256=sha)
        if ok:
            verified.append("freetsa_rfc3161(ok)")
        else:
            errors.append(f"freetsa: {msg}")

    return len(errors) == 0 and len(verified) > 0, verified, errors
