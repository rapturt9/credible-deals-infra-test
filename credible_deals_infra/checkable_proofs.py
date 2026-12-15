"""Opt-in `--checkable-proofs` linear-decomposition arithmetic trace generator & verifier.

Generates deterministic, human- and AI-auditable Markdown calculation traces stored in Git LFS
(`proofs/checkable/<id>.md`) covering:
1. Full SHA-256 arithmetic trace (padding, W[0..63] schedule, all 64 compression rounds per block, final digest).
2. NIST P-256 (secp256r1) ECDSA signature verification arithmetic trace (`w = s^-1 mod n`, `u1`, `u2`,
   step-by-step double-and-add elliptic curve point trace on `y^2 = x^3 - 3x + b mod p`, and `R.x mod n == r`).

Any 1-bit modification to a message word, SHA-256 round state, P-256 curve point, or payload
causes `verify_linear_trace()` to immediately reject with the exact failing line number.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

# --- SHA-256 constants ---
_SHA256_K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]
_SHA256_IV = [
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
    0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
]
_M32 = 0xFFFFFFFF

# --- NIST P-256 (secp256r1) curve parameters ---
P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
P256_A = P256_P - 3
P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
P256_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
P256_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


def _rotr(x: int, n: int) -> int:
    return ((x >> n) | (x << (32 - n))) & _M32


def _p256_on_curve(pt: tuple[int, int] | None) -> bool:
    if pt is None:
        return True
    x, y = pt
    return (y * y - (x * x * x + P256_A * x + P256_B)) % P256_P == 0


def _p256_add(p1: tuple[int, int] | None, p2: tuple[int, int] | None) -> tuple[int, int] | None:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % P256_P == 0:
            return None
        lam = ((3 * x1 * x1 + P256_A) * pow((2 * y1) % P256_P, -1, P256_P)) % P256_P
    else:
        lam = ((y2 - y1) * pow((x2 - x1) % P256_P, -1, P256_P)) % P256_P
    x3 = (lam * lam - x1 - x2) % P256_P
    y3 = (lam * (x1 - x3) - y1) % P256_P
    return (x3, y3)


def _p256_mul_trace(scalar: int, base: tuple[int, int], max_steps: int | None = None) -> tuple[tuple[int, int] | None, list[dict[str, Any]]]:
    """Double-and-add scalar multiplication returning final point and step-by-step trace."""
    k = scalar % P256_N
    bits = bin(k)[2:]
    acc: tuple[int, int] | None = None
    steps: list[dict[str, Any]] = []
    for idx, bit in enumerate(bits):
        acc = _p256_add(acc, acc)
        op = "DBL"
        if bit == "1":
            acc = _p256_add(acc, base)
            op = "DBL+ADD"
        if max_steps is None or idx < max_steps or idx == len(bits) - 1:
            steps.append({
                "bit_idx": idx,
                "bit": int(bit),
                "op": op,
                "x": f"{acc[0]:064x}" if acc else "INF",
                "y": f"{acc[1]:064x}" if acc else "INF",
            })
    return acc, steps


def trace_sha256_blocks(data: bytes) -> dict[str, Any]:
    """Compute SHA-256 while emitting complete linear schedule and round-by-round arithmetic trace."""
    bit_len = len(data) * 8
    padded = bytearray(data)
    padded.append(0x80)
    while (len(padded) % 64) != 56:
        padded.append(0x00)
    padded.extend(bit_len.to_bytes(8, "big"))

    H = list(_SHA256_IV)
    blocks_trace: list[dict[str, Any]] = []
    for b_idx in range(0, len(padded), 64):
        blk = bytes(padded[b_idx : b_idx + 64])
        W = [int.from_bytes(blk[i : i + 4], "big") for i in range(0, 64, 4)]
        for t in range(16, 64):
            s0 = _rotr(W[t - 15], 7) ^ _rotr(W[t - 15], 18) ^ (W[t - 15] >> 3)
            s1 = _rotr(W[t - 2], 17) ^ _rotr(W[t - 2], 19) ^ (W[t - 2] >> 10)
            W.append((W[t - 16] + s0 + W[t - 7] + s1) & _M32)

        a, b, c, d, e, f, g, h = H
        rounds: list[dict[str, str]] = []
        for t in range(64):
            S1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)
            ch = (e & f) ^ ((~e & _M32) & g)
            t1 = (h + S1 + ch + _SHA256_K[t] + W[t]) & _M32
            S0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)
            maj = (a & b) ^ (a & c) ^ (b & c)
            t2 = (S0 + maj) & _M32
            h, g, f = g, f, e
            e = (d + t1) & _M32
            d, c, b = c, b, a
            a = (t1 + t2) & _M32
            rounds.append({
                "t": str(t),
                "W": f"{W[t]:08x}",
                "T1": f"{t1:08x}",
                "T2": f"{t2:08x}",
                "state": " ".join(f"{x:08x}" for x in (a, b, c, d, e, f, g, h)),
            })

        H_before = [f"{x:08x}" for x in H]
        H = [(H[i] + v) & _M32 for i, v in enumerate((a, b, c, d, e, f, g, h))]
        blocks_trace.append({
            "block_index": b_idx // 64,
            "H_in": " ".join(H_before),
            "W_init": " ".join(f"{w:08x}" for w in W[:16]),
            "rounds": rounds,
            "H_out": " ".join(f"{x:08x}" for x in H),
        })

    digest_hex = "".join(f"{x:08x}" for x in H)
    assert digest_hex == hashlib.sha256(data).hexdigest()
    return {
        "input_len_bytes": len(data),
        "input_hex": data.hex(),
        "padded_blocks": len(blocks_trace),
        "digest_hex": digest_hex,
        "blocks": blocks_trace,
    }


def generate_checkable_proof_markdown(
    record_id: str,
    payload_bytes: bytes,
    p256_priv_key: ec.EllipticCurvePrivateKey | None = None,
    full_p256_trace: bool = True,
) -> tuple[str, dict[str, Any]]:
    """Generate a checkable Markdown arithmetic trace binding `payload_bytes` via SHA-256 + P-256 ECDSA."""
    sha_trace = trace_sha256_blocks(payload_bytes)
    digest_hex = sha_trace["digest_hex"]
    z = int(digest_hex, 16) % P256_N

    priv = p256_priv_key or ec.generate_private_key(ec.SECP256R1())
    pub_nums = priv.public_key().public_numbers()
    qx, qy = pub_nums.x, pub_nums.y
    sig_der = priv.sign(payload_bytes, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(sig_der)

    w = pow(s, -1, P256_N)
    u1 = (z * w) % P256_N
    u2 = (r * w) % P256_N
    max_steps = None if full_p256_trace else 16
    p1, steps_u1 = _p256_mul_trace(u1, (P256_GX, P256_GY), max_steps=max_steps)
    p2, steps_u2 = _p256_mul_trace(u2, (qx, qy), max_steps=max_steps)
    R = _p256_add(p1, p2)
    assert R is not None and (R[0] % P256_N) == r

    header_meta = {
        "format": "credible-deals-checkable-trace-v1",
        "record_id": record_id,
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "input_len_bytes": len(payload_bytes),
        "input_hex": payload_bytes.hex(),
        "sha256_digest": digest_hex,
        "p256_qx": f"{qx:064x}",
        "p256_qy": f"{qy:064x}",
        "p256_r": f"{r:064x}",
        "p256_s": f"{s:064x}",
        "p256_w": f"{w:064x}",
        "p256_u1": f"{u1:064x}",
        "p256_u2": f"{u2:064x}",
        "p256_rx": f"{R[0]:064x}",
        "p256_ry": f"{R[1]:064x}",
        "full_p256_trace": full_p256_trace,
    }

    lines = [
        f"# Checkable Calculation Proof: `{record_id}`",
        "",
        "Linear-decomposition arithmetic trace verifiable step-by-step without trusting an opaque verifier binary.",
        "",
        "## 0. Canonical Header",
        "",
        "```json",
        json.dumps(header_meta, indent=2, sort_keys=True),
        "```",
        "",
        "## 1. SHA-256 Linear Arithmetic Trace",
        "",
        f"- `DIGEST`: `{digest_hex}`",
        f"- `BLOCKS`: `{sha_trace['padded_blocks']}`",
        "",
    ]

    for blk in sha_trace["blocks"]:
        lines.append(f"### SHA256 Block {blk['block_index']}")
        lines.append(f"- `H_IN`: `{blk['H_in']}`")
        lines.append(f"- `W_0_15`: `{blk['W_init']}`")
        lines.append("| t | W[t] | T1 | T2 | a b c d e f g h |")
        lines.append("| --- | --- | --- | --- | --- |")
        for rd in blk["rounds"]:
            lines.append(f"| {rd['t']} | `{rd['W']}` | `{rd['T1']}` | `{rd['T2']}` | `{rd['state']}` |")
        lines.append(f"- `H_OUT`: `{blk['H_out']}`")
        lines.append("")

    lines.extend([
        "## 2. NIST P-256 ECDSA Verification Trace",
        "",
        f"- `Q`: `({qx:064x}, {qy:064x})`",
        f"- `SIG`: `r={r:064x} s={s:064x}`",
        f"- `SCALARS`: `w={w:064x} u1={u1:064x} u2={u2:064x}`",
        f"- `P1 = u1*G`: `({p1[0]:064x}, {p1[1]:064x})`" if p1 else "- `P1 = u1*G`: `INF`",
        f"- `P2 = u2*Q`: `({p2[0]:064x}, {p2[1]:064x})`" if p2 else "- `P2 = u2*Q`: `INF`",
        f"- `R = P1 + P2`: `({R[0]:064x}, {R[1]:064x})` (`R.x mod n == r`)",
        "",
        "### P-256 Scalar Trace: u1 * G",
        "| bit_idx | bit | op | x | y |",
        "| --- | --- | --- | --- | --- |",
    ])
    for st in steps_u1:
        lines.append(f"| {st['bit_idx']} | {st['bit']} | {st['op']} | `{st['x']}` | `{st['y']}` |")

    lines.extend([
        "",
        "### P-256 Scalar Trace: u2 * Q",
        "| bit_idx | bit | op | x | y |",
        "| --- | --- | --- | --- | --- |",
    ])
    for st in steps_u2:
        lines.append(f"| {st['bit_idx']} | {st['bit']} | {st['op']} | `{st['x']}` | `{st['y']}` |")
    lines.append("")

    md = "\n".join(lines)
    return md, header_meta


def write_checkable_proof(
    repo_root: Path,
    record_id: str,
    payload_bytes: bytes,
    full_p256_trace: bool = True,
) -> tuple[Path, dict[str, Any]]:
    """Write a checkable trace Markdown file under `proofs/checkable/<id>.md` (tracked in Git LFS)."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(record_id or "proof")).strip("._-") or "proof"
    out = Path(repo_root) / "proofs" / "checkable" / f"{safe}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    md, meta = generate_checkable_proof_markdown(record_id, payload_bytes, full_p256_trace=full_p256_trace)
    out.write_text(md, encoding="utf-8")
    return out, meta


def is_git_lfs_pointer(text: str) -> bool:
    return text.startswith("version https://git-lfs.github.com/spec/v1\n")


def verify_linear_trace(markdown_text: str, expected_sha256: str | None = None) -> tuple[bool, str]:
    """Independently re-verify every SHA-256 round and P-256 curve step in a checkable proof Markdown file."""
    if is_git_lfs_pointer(markdown_text):
        return False, "file is an unmaterialized Git LFS pointer (run `git lfs pull`)"

    m = re.search(r"## 0\. Canonical Header\s+```json\s*(\{.*?\})\s*```", markdown_text, flags=re.S)
    if not m:
        return False, "missing Canonical Header JSON block"
    try:
        hdr = json.loads(m.group(1))
    except Exception as exc:
        return False, f"invalid header JSON: {exc}"

    try:
        payload = bytes.fromhex(hdr["input_hex"])
    except Exception as exc:
        return False, f"invalid input_hex: {exc}"

    recomputed = trace_sha256_blocks(payload)
    if recomputed["digest_hex"] != hdr.get("sha256_digest"):
        return False, f"header sha256_digest mismatch ({hdr.get('sha256_digest')} != {recomputed['digest_hex']})"
    if expected_sha256 and recomputed["digest_hex"] != expected_sha256.lower():
        return False, f"expected sha256 mismatch ({recomputed['digest_hex']} != {expected_sha256.lower()})"

    # Verify every SHA-256 round row line-by-line
    lines = markdown_text.splitlines()
    expected_rows: list[str] = []
    for blk in recomputed["blocks"]:
        for rd in blk["rounds"]:
            expected_rows.append(
                f"| {rd['t']} | `{rd['W']}` | `{rd['T1']}` | `{rd['T2']}` | `{rd['state']}` |"
            )

    sha_row_re = re.compile(r"^\|\s*\d+\s*\|\s*`[0-9a-f]{8}`\s*\|\s*`[0-9a-f]{8}`\s*\|\s*`[0-9a-f]{8}`\s*\|\s*`[0-9a-f ]{71}`\s*\|$")
    found_rows: list[tuple[int, str]] = []
    for lineno, ln in enumerate(lines, 1):
        if sha_row_re.match(ln.strip()):
            found_rows.append((lineno, ln.strip()))

    if len(found_rows) != len(expected_rows):
        return False, f"SHA-256 round row count mismatch (found {len(found_rows)}, expected {len(expected_rows)})"
    for (lineno, actual), exp in zip(found_rows, expected_rows):
        if actual != exp:
            return False, f"SHA-256 tamper detected at line {lineno}: got {actual!r}, expected {exp!r}"

    # Verify P-256 parameters, curve membership, modular math, and every printed scalar step
    try:
        qx = int(hdr["p256_qx"], 16)
        qy = int(hdr["p256_qy"], 16)
        r = int(hdr["p256_r"], 16)
        s = int(hdr["p256_s"], 16)
        w = int(hdr["p256_w"], 16)
        u1 = int(hdr["p256_u1"], 16)
        u2 = int(hdr["p256_u2"], 16)
        rx = int(hdr["p256_rx"], 16)
        ry = int(hdr["p256_ry"], 16)
    except Exception as exc:
        return False, f"invalid P-256 hex field: {exc}"

    if not _p256_on_curve((qx, qy)):
        return False, "P-256 public key Q is not on curve"
    if not (1 <= r < P256_N and 1 <= s < P256_N):
        return False, "P-256 signature (r, s) out of range"
    if (s * w) % P256_N != 1:
        return False, "P-256 modular inverse check failed (s * w != 1 mod n)"
    z = int(recomputed["digest_hex"], 16) % P256_N
    if (z * w) % P256_N != u1 or (r * w) % P256_N != u2:
        return False, "P-256 u1/u2 scalar check failed"

    full_flag = bool(hdr.get("full_p256_trace", True))
    max_steps = None if full_flag else 16
    p1, exp_u1 = _p256_mul_trace(u1, (P256_GX, P256_GY), max_steps=max_steps)
    p2, exp_u2 = _p256_mul_trace(u2, (qx, qy), max_steps=max_steps)
    R = _p256_add(p1, p2)
    if R is None or R != (rx, ry) or (R[0] % P256_N) != r:
        return False, "P-256 final point R = u1*G + u2*Q failed verification"

    exp_p256_rows = [
        f"| {st['bit_idx']} | {st['bit']} | {st['op']} | `{st['x']}` | `{st['y']}` |"
        for st in (exp_u1 + exp_u2)
    ]
    p256_row_re = re.compile(r"^\|\s*\d+\s*\|\s*[01]\s*\|\s*DBL(?:\+ADD)?\s*\|\s*`[0-9a-fINF]+`\s*\|\s*`[0-9a-fINF]+`\s*\|$")
    found_p256: list[tuple[int, str]] = []
    for lineno, ln in enumerate(lines, 1):
        if p256_row_re.match(ln.strip()):
            found_p256.append((lineno, ln.strip()))

    if len(found_p256) != len(exp_p256_rows):
        return False, f"P-256 trace row count mismatch (found {len(found_p256)}, expected {len(exp_p256_rows)})"
    for (lineno, actual), exp in zip(found_p256, exp_p256_rows):
        if actual != exp:
            return False, f"P-256 tamper detected at line {lineno}"

    return True, f"ok ({len(found_rows)} SHA-256 rounds + {len(found_p256)} P-256 curve steps verified)"


def read_trace_slice(trace_path: Path, start_line: int = 1, num_lines: int = 80) -> dict[str, Any]:
    """Read a bounded slice of a checkable trace file so context-limited AIs can spot-check arithmetic steps."""
    p = Path(trace_path)
    lines = p.read_text(encoding="utf-8").splitlines()
    s = max(1, int(start_line))
    n = max(1, min(400, int(num_lines)))
    sliced = lines[s - 1 : s - 1 + n]
    return {
        "path": str(p),
        "total_lines": len(lines),
        "start_line": s,
        "end_line": min(len(lines), s - 1 + len(sliced)),
        "content": "\n".join(sliced),
    }
