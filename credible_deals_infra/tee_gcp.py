"""GCP Confidential Compute (AMD SEV-SNP & Confidential Space) attestation helper and offline verifier.

Hardware detection order:
1. Linux `configfs-tsm` (`/sys/kernel/config/tsm/report`) — native kernel interface for AMD SEV-SNP / Intel TDX
   quotes on GCP Confidential VMs (n2d / c3d / c3 with SEV-SNP).
2. GCP Confidential Space Unix socket (`/run/container_launcher/teeserver.sock`) — Google-signed OIDC JWT
   binding hardware SEV-SNP measurement + container image digest + nonce.
3. Honest software dev fallback (`mode="software_ed25519_dev"`, `hardware_tee=False`) when not running
   inside a Confidential VM — never fakes hardware attestation.

Also parses binary AMD SEV-SNP 1,184-byte attestation reports and verifies `report_data`, expected
launch `measurement`, and optional AMD VCEK ECDSA P-384 signature offline.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from credible_deals_infra import ledger

CONFIDENTIAL_SPACE_SOCK = Path("/run/container_launcher/teeserver.sock")
CONFIGFS_TSM_REPORT = Path("/sys/kernel/config/tsm/report")
SEV_GUEST_DEV = Path("/dev/sev-guest")


def parse_sev_snp_report(report_bytes: bytes) -> dict[str, Any]:
    """Parse a standard 1,184-byte AMD SEV-SNP attestation report binary structure (ABI rev 1.55)."""
    if len(report_bytes) < 1184:
        raise ValueError(f"SEV-SNP report too short: {len(report_bytes)} bytes (need >=1184)")
    version, guest_svn, policy = struct.unpack_from("<IIQ", report_bytes, 0)
    family_id = report_bytes[16:32].hex()
    image_id = report_bytes[32:48].hex()
    vmpl, sig_algo = struct.unpack_from("<II", report_bytes, 48)
    current_tcb = report_bytes[56:64].hex()
    platform_info = struct.unpack_from("<Q", report_bytes, 64)[0]
    report_data = report_bytes[80:144]  # 64 bytes
    measurement = report_bytes[144:192]  # 48 bytes (SHA-384 launch digest)
    host_data = report_bytes[192:224].hex()
    chip_id = report_bytes[416:480].hex()
    # Signature starts at offset 672: r (72 bytes LE, padded P-384 48B), s (72 bytes LE)
    sig_r_le = report_bytes[672 : 672 + 48]
    sig_s_le = report_bytes[744 : 744 + 48]
    return {
        "version": version,
        "guest_svn": guest_svn,
        "policy": f"0x{policy:016x}",
        "family_id": family_id,
        "image_id": image_id,
        "vmpl": vmpl,
        "signature_algo": sig_algo,
        "current_tcb": current_tcb,
        "platform_info": f"0x{platform_info:016x}",
        "report_data_hex": report_data.hex(),
        "report_data_first32_hex": report_data[:32].hex(),
        "measurement_hex": measurement.hex(),
        "host_data_hex": host_data,
        "chip_id_hex": chip_id,
        "sig_r_hex": sig_r_le[::-1].hex(),
        "sig_s_hex": sig_s_le[::-1].hex(),
    }


def verify_sev_snp_report(
    report_bytes: bytes,
    expected_report_data_first32_hex: str | None = None,
    expected_measurement_hex: str | None = None,
    vcek_cert_pem: bytes | None = None,
) -> tuple[bool, dict[str, Any], list[str]]:
    """Verify parsed AMD SEV-SNP report fields and optional VCEK ECDSA P-384 signature."""
    errors: list[str] = []
    try:
        parsed = parse_sev_snp_report(report_bytes)
    except Exception as exc:
        return False, {}, [str(exc)]

    if expected_report_data_first32_hex:
        if parsed["report_data_first32_hex"].lower() != expected_report_data_first32_hex.lower():
            errors.append(
                f"SEV-SNP report_data[:32] mismatch ({parsed['report_data_first32_hex']} != {expected_report_data_first32_hex})"
            )
    if expected_measurement_hex:
        if parsed["measurement_hex"].lower() != expected_measurement_hex.lower():
            errors.append(
                f"SEV-SNP measurement mismatch ({parsed['measurement_hex']} != {expected_measurement_hex})"
            )

    if vcek_cert_pem is not None:
        try:
            from cryptography import x509

            cert = x509.load_pem_x509_certificate(vcek_cert_pem)
            pub = cert.public_key()
            r_int = int(parsed["sig_r_hex"], 16)
            s_int = int(parsed["sig_s_hex"], 16)
            der_sig = encode_dss_signature(r_int, s_int)
            if not isinstance(pub, ec.EllipticCurvePublicKey):
                errors.append("VCEK certificate public key is not EC")
            else:
                # SEV-SNP signs bytes [0:672] with ECDSA P-384 / SHA-384
                pub.verify(der_sig, report_bytes[:672], ec.ECDSA(hashes.SHA384()))
                parsed["vcek_signature_verified"] = True
        except Exception as exc:
            errors.append(f"VCEK ECDSA P-384 verification failed: {exc}")

    return len(errors) == 0, parsed, errors


def _try_configfs_tsm_quote(report_data_64: bytes) -> tuple[bytes | None, str]:
    """Fetch a raw hardware quote via Linux configfs-tsm (`/sys/kernel/config/tsm/report`)."""
    if not CONFIGFS_TSM_REPORT.exists():
        return None, ""
    try:
        entry = Path(tempfile.mkdtemp(prefix="cdi_", dir=str(CONFIGFS_TSM_REPORT)))
        try:
            (entry / "inblob").write_bytes(report_data_64)
            outblob = (entry / "outblob").read_bytes()
            provider = (entry / "provider").read_text(encoding="utf-8").strip() if (entry / "provider").exists() else "configfs_tsm"
            return outblob, provider
        finally:
            try:
                entry.rmdir()
            except Exception:
                pass
    except Exception:
        return None, ""


def _try_confidential_space_jwt(nonce: str, audience: str = "https://credible-deals-infra") -> str | None:
    if not CONFIDENTIAL_SPACE_SOCK.exists():
        return None
    try:
        body = json.dumps({"audience": audience, "token_type": "OIDC", "nonces": [nonce]}).encode("utf-8")
        req = (
            f"POST /v1/token HTTP/1.1\r\nHost: localhost\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("utf-8") + body
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5.0)
            s.connect(str(CONFIDENTIAL_SPACE_SOCK))
            s.sendall(req)
            resp = s.recv(65536).decode("utf-8", "replace")
        return resp.split("\r\n\r\n", 1)[-1].strip() or None
    except Exception:
        return None


def request_tee_attestation(
    nonce: str,
    repo_root: Path,
    payload_sha256: str = "",
    priv_key_path: Path | None = None,
) -> dict[str, Any]:
    """Generate a nonce-bound attestation tying infra version, policy SHA-256, server SHA-256, and optional payload."""
    clean_nonce = str(nonce or "").strip()
    if not clean_nonce or len(clean_nonce) > 256:
        raise ValueError("nonce must be 1..256 chars")

    root = Path(repo_root)
    meta = ledger.read_infra_metadata(root)
    server_file = Path(__file__).resolve().parent / "mcp_server.py"
    server_sha = hashlib.sha256(server_file.read_bytes()).hexdigest() if server_file.exists() else ""
    binding_str = f"{clean_nonce}|{meta['infra_version']}|{meta['policy_sha256']}|{server_sha}|{payload_sha256}"
    challenge_digest = hashlib.sha256(binding_str.encode("utf-8")).digest()
    challenge_hex = challenge_digest.hex()
    report_data_64 = challenge_digest + b"\x00" * 32

    mode = "software_ed25519_dev"
    hardware_tee = False
    raw_evidence: Any = None
    parsed_sev: dict[str, Any] | None = None

    tsm_blob, provider = _try_configfs_tsm_quote(report_data_64)
    if tsm_blob:
        mode = f"gcp_{provider}_hardware_quote"
        hardware_tee = True
        raw_evidence = base64.b64encode(tsm_blob).decode("ascii")
        if len(tsm_blob) >= 1184:
            try:
                parsed_sev = parse_sev_snp_report(tsm_blob)
            except Exception:
                parsed_sev = None
    else:
        cs_jwt = _try_confidential_space_jwt(clean_nonce)
        if cs_jwt:
            mode = "gcp_confidential_space_jwt"
            hardware_tee = True
            raw_evidence = cs_jwt
        elif SEV_GUEST_DEV.exists():
            mode = "sev_guest_dev_present_unprivileged"
            hardware_tee = False

    rec: dict[str, Any] = {
        "record_type": "tee_attestation",
        "mode": mode,
        "hardware_tee": hardware_tee,
        "nonce": clean_nonce,
        "payload_sha256": payload_sha256,
        "server_sha256": server_sha,
        "challenge_sha256": challenge_hex,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
    if parsed_sev is not None:
        rec["sev_snp_parsed"] = parsed_sev
    if raw_evidence is not None:
        rec["hardware_evidence"] = raw_evidence

    pk = priv_key_path or ledger.default_priv_key_path()
    if pk.exists():
        return ledger.sign_record(rec, priv_path=pk, repo_root=root)
    rec["infra_version"] = meta["infra_version"]
    rec["policy_version"] = meta["policy_version"]
    rec["policy_sha256"] = meta["policy_sha256"]
    return rec
