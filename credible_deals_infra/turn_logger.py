"""Monotonic hash-chained conversation & deal turn logger with strict anti-replay nonces."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from credible_deals_infra import ledger


def compute_cidv1_raw(data: bytes) -> str:
    """Compute base32-lower CIDv1 (raw codec 0x55, sha2-256 0x12 len 0x20)."""
    digest = hashlib.sha256(data).digest()
    cid_bytes = bytes([0x01, 0x55, 0x12, 0x20]) + digest
    return "b" + base64.b32encode(cid_bytes).decode("ascii").lower().rstrip("=")


class TurnChainLogger:
    """Append-only hash-chained turn commitment logger with anti-replay nonce enforcement."""

    def __init__(
        self,
        repo_root: Path,
        conv_id: str,
        model: str,
        system_prompt: str = "",
        visibility: str = "private",
        priv_key_path: Path | None = None,
    ) -> None:
        if visibility not in ("private", "public"):
            raise ValueError("visibility must be 'private' or 'public'")
        self.repo_root = Path(repo_root)
        self.conv_id = conv_id
        self.model = model
        self.visibility = visibility
        self.priv_key_path = priv_key_path or ledger.default_priv_key_path()
        safe_id = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in conv_id)
        self.chain_path = self.repo_root / "ledger" / "turn_chains" / f"{safe_id}.jsonl"
        self.chain_path.parent.mkdir(parents=True, exist_ok=True)
        self.priv_turns_path = self.repo_root / "private_terms" / f"turns_{safe_id}.jsonl"
        self.seen_nonces: set[str] = set()

        if self.chain_path.exists() and self.chain_path.stat().st_size > 0:
            lines = [json.loads(ln) for ln in self.chain_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            last = lines[-1]
            self.prev_sha256 = str(last["payload_sha256"])
            self.turn_index = int(last.get("turn_index", 0))
            for ln in lines:
                if ln.get("nonce"):
                    self.seen_nonces.add(str(ln["nonce"]))
        else:
            self.prev_sha256 = "0" * 64
            self.turn_index = 0
            header_payload: dict[str, Any] = {
                "record_type": "conversation_init",
                "conv_id": conv_id,
                "model": model,
                "visibility": visibility,
                "system_prompt_sha256": hashlib.sha256(system_prompt.encode("utf-8")).hexdigest(),
                "prev_turn_sha256": self.prev_sha256,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            }
            if visibility == "public":
                header_payload["system_prompt"] = system_prompt
            self._append_signed(header_payload, raw_private={"system_prompt": system_prompt})

    def _append_signed(self, rec: dict[str, Any], raw_private: dict[str, Any] | None = None) -> dict[str, Any]:
        signed = ledger.sign_record(rec, priv_path=self.priv_key_path, repo_root=self.repo_root)
        cid = compute_cidv1_raw(
            json.dumps(signed, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        )
        signed["ipfs_cid"] = cid
        with self.chain_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(signed, ensure_ascii=True) + "\n")
        if self.visibility == "private" and raw_private is not None:
            self.priv_turns_path.parent.mkdir(parents=True, exist_ok=True)
            with self.priv_turns_path.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {"ipfs_cid": cid, "payload_sha256": signed["payload_sha256"], **raw_private},
                        ensure_ascii=True,
                    )
                    + "\n"
                )
        self.prev_sha256 = signed["payload_sha256"]
        return signed

    def log_turn(
        self,
        user_text: str,
        assistant_text: str,
        reasoning_text: str = "",
        nonce: str = "",
    ) -> dict[str, Any]:
        """Append one anti-replay turn linked to `prev_turn_sha256` and return signed receipt."""
        use_nonce = (nonce or "").strip() or secrets.token_hex(8)
        if use_nonce in self.seen_nonces:
            raise ValueError(f"Replay detected: nonce {use_nonce!r} already used in conversation {self.conv_id!r}")
        self.turn_index += 1
        rec: dict[str, Any] = {
            "record_type": "turn",
            "conv_id": self.conv_id,
            "turn_index": self.turn_index,
            "visibility": self.visibility,
            "nonce": use_nonce,
            "prev_turn_sha256": self.prev_sha256,
            "user_sha256": hashlib.sha256(user_text.encode("utf-8")).hexdigest(),
            "assistant_sha256": hashlib.sha256(assistant_text.encode("utf-8")).hexdigest(),
            "reasoning_sha256": hashlib.sha256(reasoning_text.encode("utf-8")).hexdigest(),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
        if self.visibility == "public":
            rec["user_text"] = user_text
            rec["assistant_text"] = assistant_text
            if reasoning_text:
                rec["reasoning_text"] = reasoning_text
        signed = self._append_signed(
            rec,
            raw_private={
                "turn_index": self.turn_index,
                "nonce": use_nonce,
                "user_text": user_text,
                "assistant_text": assistant_text,
                "reasoning_text": reasoning_text,
            },
        )
        self.seen_nonces.add(use_nonce)
        return signed


def verify_turn_chain(chain_path: Path, pub_path: Path) -> tuple[int, list[str]]:
    """Verify Ed25519 signatures, monotonic turn_index, prev_turn_sha256 links, and unique nonces."""
    if not chain_path.exists():
        return 0, [f"missing turn chain: {chain_path}"]
    pub_key = ledger.load_public_key(pub_path)
    errors: list[str] = []
    expected_prev = "0" * 64
    expected_turn = 0
    seen_nonces: set[str] = set()
    count = 0
    for idx, raw in enumerate(chain_path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        rec = json.loads(line)
        ok, msg = ledger.verify_record(rec, pub_key)
        if not ok:
            errors.append(f"{chain_path.name} line {idx}: {msg}")
            continue
        if rec.get("prev_turn_sha256") != expected_prev:
            errors.append(
                f"{chain_path.name} line {idx}: broken prev_turn_sha256 "
                f"({rec.get('prev_turn_sha256')} != {expected_prev})"
            )
        if rec.get("record_type") == "turn":
            expected_turn += 1
            if rec.get("turn_index") != expected_turn:
                errors.append(f"{chain_path.name} line {idx}: turn_index {rec.get('turn_index')} != {expected_turn}")
            nonce = str(rec.get("nonce") or "")
            if not nonce or nonce in seen_nonces:
                errors.append(f"{chain_path.name} line {idx}: missing or replayed nonce {nonce!r}")
            seen_nonces.add(nonce)
        expected_prev = str(rec.get("payload_sha256", ""))
        count += 1
    return count, errors
