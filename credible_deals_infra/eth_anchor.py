"""Ethereum / Base L2 calldata anchoring and independent on-chain verification.

Zero external Ethereum SDK dependencies: implements standard Keccak-256 (0x01 padding),
EIP-55 address checksumming, RLP encoding, EIP-1559 (type 0x02) transaction signing via
`cryptography` SECP256K1 + canonical low-s ECDSA recovery ID, JSON-RPC broadcasting,
and independent receipt/calldata verification.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.request
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

USER_AGENT = "credible-deals-infra/0.1.0"

CHAIN_CONFIG: dict[str, dict[str, Any]] = {
    "base": {
        "chain_id": 8453,
        "rpcs": [
            "https://mainnet.base.org",
            "https://base-rpc.publicnode.com",
            "https://1rpc.io/base",
        ],
        "explorer_tx": "https://basescan.org/tx/",
        "usdc_contract": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    },
    "base-sepolia": {
        "chain_id": 84532,
        "rpcs": [
            "https://sepolia.base.org",
            "https://base-sepolia-rpc.publicnode.com",
        ],
        "explorer_tx": "https://sepolia.basescan.org/tx/",
        "usdc_contract": "0x036CbD53842c5426634e7929541eC2318f3dCF7e",
    },
    "ethereum": {
        "chain_id": 1,
        "rpcs": [
            "https://ethereum-rpc.publicnode.com",
            "https://1rpc.io/eth",
        ],
        "explorer_tx": "https://etherscan.io/tx/",
        "usdc_contract": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
    },
}

# --- Pure-Python Keccak-256 (Ethereum / original Keccak padding 0x01) ---

_RC = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)
_ROT = (
    (0, 36, 3, 41, 18),
    (1, 44, 10, 45, 2),
    (62, 6, 43, 15, 61),
    (28, 55, 25, 21, 56),
    (27, 20, 39, 8, 14),
)
_MASK64 = (1 << 64) - 1


def _rol64(v: int, s: int) -> int:
    return ((v << s) | (v >> (64 - s))) & _MASK64


def _keccak_f1600(state: list[int]) -> None:
    for rc in _RC:
        c = [state[x] ^ state[x + 5] ^ state[x + 10] ^ state[x + 15] ^ state[x + 20] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol64(c[(x + 1) % 5], 1) for x in range(5)]
        for i in range(25):
            state[i] ^= d[i % 5]
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol64(state[x + 5 * y], _ROT[x][y])
        for x in range(5):
            for y in range(5):
                state[x + 5 * y] = b[x + 5 * y] ^ ((~b[((x + 1) % 5) + 5 * y] & _MASK64) & b[((x + 2) % 5) + 5 * y])
        state[0] ^= rc


def keccak256(data: bytes) -> bytes:
    """Compute Ethereum Keccak-256 digest (32 bytes)."""
    rate = 136
    padded = bytearray(data)
    padded.append(0x01)
    while len(padded) % rate != 0:
        padded.append(0x00)
    padded[-1] |= 0x80

    state = [0] * 25
    for off in range(0, len(padded), rate):
        block = padded[off : off + rate]
        for i in range(rate // 8):
            state[i] ^= int.from_bytes(block[8 * i : 8 * (i + 1)], "little")
        _keccak_f1600(state)

    out = bytearray()
    for i in range(4):
        out.extend(state[i].to_bytes(8, "little"))
    return bytes(out)


def to_checksum_address(address: str) -> str:
    """Convert an Ethereum address to EIP-55 mixed-case checksum format."""
    clean = address.strip()
    if clean.startswith(("0x", "0X")):
        clean = clean[2:]
    if len(clean) != 40 or any(c not in "0123456789abcdefABCDEF" for c in clean):
        raise ValueError(f"Invalid Ethereum address: {address!r}")
    lower = clean.lower()
    digest = keccak256(lower.encode("ascii")).hex()
    chars = [ch.upper() if int(digest[i], 16) >= 8 else ch for i, ch in enumerate(lower)]
    return "0x" + "".join(chars)


def is_valid_checksum_address(address: str) -> bool:
    try:
        return address == to_checksum_address(address)
    except ValueError:
        return False


# --- RLP Encoding ---

def _int_to_be_minimal(n: int) -> bytes:
    if n < 0:
        raise ValueError("RLP integer must be non-negative")
    if n == 0:
        return b""
    return n.to_bytes((n.bit_length() + 7) // 8, "big")


def rlp_encode(item: Any) -> bytes:
    if isinstance(item, int):
        item = _int_to_be_minimal(item)
    if isinstance(item, (bytes, bytearray)):
        b = bytes(item)
        if len(b) == 1 and b[0] < 0x80:
            return b
        if len(b) <= 55:
            return bytes([0x80 + len(b)]) + b
        lb = _int_to_be_minimal(len(b))
        return bytes([0xB7 + len(lb)]) + lb + b
    if isinstance(item, (list, tuple)):
        payload = b"".join(rlp_encode(x) for x in item)
        if len(payload) <= 55:
            return bytes([0xC0 + len(payload)]) + payload
        lp = _int_to_be_minimal(len(payload))
        return bytes([0xF7 + len(lp)]) + lp + payload
    raise TypeError(f"Unsupported RLP type: {type(item).__name__}")


# --- secp256k1 math for ECDSA public key recovery & address derivation ---

_SECP_P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
_SECP_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_SECP_GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
_SECP_GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8
_SECP_G = (_SECP_GX, _SECP_GY)


def _secp_add(p1: tuple[int, int] | None, p2: tuple[int, int] | None) -> tuple[int, int] | None:
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2:
        if (y1 + y2) % _SECP_P == 0:
            return None
        lam = (3 * x1 * x1 * pow(2 * y1, -1, _SECP_P)) % _SECP_P
    else:
        lam = ((y2 - y1) * pow((x2 - x1) % _SECP_P, -1, _SECP_P)) % _SECP_P
    x3 = (lam * lam - x1 - x2) % _SECP_P
    y3 = (lam * (x1 - x3) - y1) % _SECP_P
    return (x3, y3)


def _secp_mul(k: int, pt: tuple[int, int] | None) -> tuple[int, int] | None:
    k %= _SECP_N
    res: tuple[int, int] | None = None
    addend = pt
    while k > 0:
        if k & 1:
            res = _secp_add(res, addend)
        addend = _secp_add(addend, addend)
        k >>= 1
    return res


def _privkey_int(private_key_hex: str) -> int:
    clean = private_key_hex.strip()
    if clean.startswith(("0x", "0X")):
        clean = clean[2:]
    val = int(clean, 16)
    if not (1 <= val < _SECP_N):
        raise ValueError("Private key out of secp256k1 range")
    return val


def address_from_private_key(private_key_hex: str) -> str:
    """Derive EIP-55 checksummed Ethereum address from a 32-byte hex private key."""
    d = _privkey_int(private_key_hex)
    pub = _secp_mul(d, _SECP_G)
    assert pub is not None
    raw64 = pub[0].to_bytes(32, "big") + pub[1].to_bytes(32, "big")
    return to_checksum_address("0x" + keccak256(raw64)[-20:].hex())


def _recover_pubkey(digest32: bytes, r: int, s: int, v: int) -> tuple[int, int] | None:
    if not (1 <= r < _SECP_N and 1 <= s < _SECP_N and v in (0, 1)):
        return None
    x = r
    y_sq = (pow(x, 3, _SECP_P) + 7) % _SECP_P
    y = pow(y_sq, (_SECP_P + 1) // 4, _SECP_P)
    if (y * y) % _SECP_P != y_sq:
        return None
    if (y & 1) != v:
        y = _SECP_P - y
    R = (x, y)
    z = int.from_bytes(digest32, "big")
    r_inv = pow(r, -1, _SECP_N)
    u1 = (-z * r_inv) % _SECP_N
    u2 = (s * r_inv) % _SECP_N
    return _secp_add(_secp_mul(u1, _SECP_G), _secp_mul(u2, R))


def sign_digest_secp256k1(digest32: bytes, private_key_hex: str) -> tuple[int, int, int]:
    """Sign a 32-byte pre-hashed digest with low-s canonical ECDSA; returns (v, r, s)."""
    d = _privkey_int(private_key_hex)
    expected_pub = _secp_mul(d, _SECP_G)
    priv = ec.derive_private_key(d, ec.SECP256K1())
    der = priv.sign(digest32, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
    r, s = utils.decode_dss_signature(der)
    if s > _SECP_N // 2:
        s = _SECP_N - s
    for v in (0, 1):
        if _recover_pubkey(digest32, r, s, v) == expected_pub:
            return v, r, s
    raise RuntimeError("Failed to recover matching secp256k1 public key")


def build_anchor_calldata(kind: str, digest_hex: str, ref: str = "") -> bytes:
    """Build compact ASCII calldata `CDI1:<kind>:<sha256>` (+ optional `:<ref>`)."""
    clean_kind = "".join(c for c in kind.strip().lower() if c.isalnum() or c in ("-", "_"))
    clean_digest = digest_hex.strip().lower()
    if clean_digest.startswith("0x"):
        clean_digest = clean_digest[2:]
    if len(clean_digest) != 64 or any(c not in "0123456789abcdef" for c in clean_digest):
        raise ValueError(f"digest_hex must be 64-char sha256 hex, got {digest_hex!r}")
    payload = f"CDI1:{clean_kind}:{clean_digest}"
    if ref:
        safe_ref = "".join(c for c in ref.strip() if 32 <= ord(c) <= 126)[:96]
        payload = f"{payload}:{safe_ref}"
    return payload.encode("ascii")


def sign_eip1559_tx(
    *,
    chain_id: int,
    nonce: int,
    max_priority_fee_per_gas: int,
    max_fee_per_gas: int,
    gas_limit: int,
    to_address: str,
    value_wei: int,
    data: bytes,
    private_key_hex: str,
) -> tuple[bytes, str]:
    """Sign an EIP-1559 (type 0x02) transaction; returns (raw_tx_bytes, tx_hash_0x)."""
    to_bytes = bytes.fromhex(to_checksum_address(to_address)[2:])
    unsigned = [
        chain_id,
        nonce,
        max_priority_fee_per_gas,
        max_fee_per_gas,
        gas_limit,
        to_bytes,
        value_wei,
        data,
        [],  # accessList
    ]
    sighash = keccak256(b"\x02" + rlp_encode(unsigned))
    v, r, s = sign_digest_secp256k1(sighash, private_key_hex)
    signed = b"\x02" + rlp_encode(unsigned + [v, r, s])
    tx_hash = "0x" + keccak256(signed).hex()
    return signed, tx_hash


# --- JSON-RPC Helpers ---

def _rpc_urls(chain: str, rpc_url: str | None = None) -> list[str]:
    if rpc_url:
        return [rpc_url]
    env_key = f"CREDIBLE_DEALS_{chain.upper().replace('-', '_')}_RPC"
    env_url = os.environ.get(env_key, "").strip()
    cfg = CHAIN_CONFIG.get(chain)
    if not cfg:
        raise ValueError(f"Unknown chain {chain!r}; choose from {sorted(CHAIN_CONFIG)}")
    urls = ([env_url] if env_url else []) + list(cfg["rpcs"])
    return urls


def eth_rpc_call(chain: str, method: str, params: list[Any], rpc_url: str | None = None, timeout: int = 15) -> Any:
    last_err: Exception | None = None
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    for url in _rpc_urls(chain, rpc_url):
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            if "error" in obj and obj["error"] is not None:
                raise RuntimeError(f"RPC error from {url}: {obj['error']}")
            return obj.get("result")
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"All RPCs failed for {chain}.{method}: {last_err}")


def anchor_digest_onchain(
    *,
    kind: str,
    digest_hex: str,
    private_key_hex: str,
    chain: str = "base",
    ref: str = "",
    rpc_url: str | None = None,
    wait_receipt: bool = True,
    wait_timeout_s: int = 60,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Broadcast a 0-value self-tx anchoring `CDI1:<kind>:<sha256>` on Base L2 or Ethereum L1."""
    cfg = CHAIN_CONFIG.get(chain)
    if not cfg:
        raise ValueError(f"Unsupported chain: {chain}")
    sender = address_from_private_key(private_key_hex)
    calldata = build_anchor_calldata(kind, digest_hex, ref=ref)
    if dry_run:
        return {
            "dry_run": True,
            "chain": chain,
            "chain_id": cfg["chain_id"],
            "sender": sender,
            "calldata_ascii": calldata.decode("ascii"),
            "calldata_hex": "0x" + calldata.hex(),
            "digest_hex": digest_hex.lower(),
        }

    nonce = int(eth_rpc_call(chain, "eth_getTransactionCount", [sender, "pending"], rpc_url=rpc_url), 16)
    gas_price = int(eth_rpc_call(chain, "eth_gasPrice", [], rpc_url=rpc_url), 16)
    try:
        prio = int(eth_rpc_call(chain, "eth_maxPriorityFeePerGas", [], rpc_url=rpc_url), 16)
    except Exception:
        prio = max(1_000_000, gas_price // 10)
    max_fee = max(gas_price * 2 + prio, prio + 1_000_000)

    gas_est = int(
        eth_rpc_call(
            chain,
            "eth_estimateGas",
            [{"from": sender, "to": sender, "value": "0x0", "data": "0x" + calldata.hex()}],
            rpc_url=rpc_url,
        ),
        16,
    )
    gas_limit = int(gas_est * 1.25) + 2000

    raw_tx, tx_hash = sign_eip1559_tx(
        chain_id=int(cfg["chain_id"]),
        nonce=nonce,
        max_priority_fee_per_gas=prio,
        max_fee_per_gas=max_fee,
        gas_limit=gas_limit,
        to_address=sender,
        value_wei=0,
        data=calldata,
        private_key_hex=private_key_hex,
    )
    sent_hash = eth_rpc_call(chain, "eth_sendRawTransaction", ["0x" + raw_tx.hex()], rpc_url=rpc_url)

    receipt: dict[str, Any] | None = None
    if wait_receipt:
        deadline = time.time() + wait_timeout_s
        while time.time() < deadline:
            rec = eth_rpc_call(chain, "eth_getTransactionReceipt", [sent_hash], rpc_url=rpc_url)
            if rec is not None:
                receipt = rec
                break
            time.sleep(2.0)

    status_ok = bool(receipt and int(receipt.get("status", "0x0"), 16) == 1)
    block_num = int(receipt["blockNumber"], 16) if (receipt and receipt.get("blockNumber")) else None
    gas_used = int(receipt["gasUsed"], 16) if (receipt and receipt.get("gasUsed")) else None
    return {
        "ok": status_ok if wait_receipt else True,
        "chain": chain,
        "chain_id": cfg["chain_id"],
        "sender": sender,
        "tx_hash": sent_hash,
        "computed_tx_hash": tx_hash,
        "explorer_url": cfg["explorer_tx"] + sent_hash,
        "block_number": block_num,
        "gas_used": gas_used,
        "calldata_ascii": calldata.decode("ascii"),
        "calldata_hex": "0x" + calldata.hex(),
        "digest_hex": digest_hex.lower(),
    }


def verify_anchor_tx(
    tx_hash: str,
    expected_digest_hex: str,
    *,
    chain: str = "base",
    expected_sender: str | None = None,
    rpc_url: str | None = None,
) -> dict[str, Any]:
    """Independently fetch a transaction + receipt from RPC and verify status=1 and digest in calldata."""
    cfg = CHAIN_CONFIG.get(chain)
    if not cfg:
        raise ValueError(f"Unsupported chain: {chain}")
    tx = eth_rpc_call(chain, "eth_getTransactionByHash", [tx_hash], rpc_url=rpc_url)
    receipt = eth_rpc_call(chain, "eth_getTransactionReceipt", [tx_hash], rpc_url=rpc_url)
    errors: list[str] = []
    if not tx:
        errors.append("transaction not found on chain")
    if not receipt:
        errors.append("transaction receipt not found")
    if errors:
        return {"ok": False, "chain": chain, "tx_hash": tx_hash, "errors": errors}

    status = int(receipt.get("status", "0x0"), 16)
    if status != 1:
        errors.append(f"tx status != 1 (got {status})")
    tx_from = to_checksum_address(tx.get("from", "0x" + "0" * 40))
    if expected_sender and tx_from != to_checksum_address(expected_sender):
        errors.append(f"sender mismatch ({tx_from} != {to_checksum_address(expected_sender)})")

    input_hex = str(tx.get("input") or "").lower()
    raw_input = bytes.fromhex(input_hex[2:] if input_hex.startswith("0x") else input_hex)
    try:
        input_ascii = raw_input.decode("ascii", errors="replace")
    except Exception:
        input_ascii = ""
    exp = expected_digest_hex.strip().lower()
    if exp.startswith("0x"):
        exp = exp[2:]
    if exp not in input_ascii.lower() and exp not in input_hex:
        errors.append(f"expected digest {exp} not found in tx calldata")

    return {
        "ok": len(errors) == 0,
        "chain": chain,
        "chain_id": cfg["chain_id"],
        "tx_hash": tx_hash,
        "explorer_url": cfg["explorer_tx"] + tx_hash,
        "from": tx_from,
        "block_number": int(receipt.get("blockNumber", "0x0"), 16),
        "status": status,
        "calldata_ascii": input_ascii,
        "errors": errors,
    }


def compute_merkle_root(digests_hex: list[str]) -> str:
    """Compute canonical binary SHA-256 Merkle root over a non-empty list of hex digests."""
    if not digests_hex:
        return hashlib.sha256(b"").hexdigest()
    level = [bytes.fromhex(d.removeprefix("0x")) for d in sorted(digests_hex)]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        level = [hashlib.sha256(level[i] + level[i + 1]).digest() for i in range(0, len(level), 2)]
    return level[0].hex()
