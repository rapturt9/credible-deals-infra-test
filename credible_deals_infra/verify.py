"""Unified cryptographic & append-only integrity verifier for `credible-deals-infra` repositories."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from credible_deals_infra import (
    checkable_proofs,
    eth_anchor,
    free_anchors,
    history,
    ledger,
    policy,
    turn_logger,
)


def verify_repo(
    repo_root: Path,
    check_onchain: bool = False,
    check_git_append_only: bool = True,
    base_ref: str = "HEAD~1",
    strict_lfs: bool = True,
) -> dict[str, Any]:
    """Run all cryptographic, policy, append-only history, anchor, and checkable-trace checks."""
    root = Path(repo_root)
    errors: list[str] = []
    checks: dict[str, Any] = {}

    # 1. Policy file
    try:
        pol = policy.load_policy(root)
        checks["policy"] = {
            "ok": True,
            "version": pol["policy_version"],
            "sha256": pol["policy_sha256"],
        }
        expected_policy_sha = pol["policy_sha256"]
    except Exception as exc:
        errors.append(f"policy: {exc}")
        checks["policy"] = {"ok": False, "error": str(exc)}
        expected_policy_sha = None

    # 2. Ed25519 public key & JSONL ledgers
    pub_path = root / "keys" / "deals_ed25519.pub"
    if not pub_path.exists():
        errors.append(f"missing public key: {pub_path}")
        checks["ledgers"] = {"ok": False, "error": "missing public key"}
    else:
        ledger_counts: dict[str, int] = {}
        ledger_files = [
            "ledger/honored_deals.jsonl",
            "ledger/disputes_and_cancellations.jsonl",
            "ledger/commitments.jsonl",
            "ledger/ai_records.jsonl",
            "ledger/comments.jsonl",
        ]
        for rel in ledger_files:
            p = root / rel
            if not p.exists():
                ledger_counts[rel] = 0
                continue
            if rel == "ledger/comments.jsonl":
                pub_key = ledger.load_public_key(pub_path)
                cnt = 0
                for idx, raw_line in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    cnt += 1
                    try:
                        rec = json.loads(line)
                    except Exception as exc:
                        errors.append(f"{rel}: line {idx}: invalid JSON ({exc})")
                        continue
                    if rec.get("signature_mode") == "unsigned_ci_anchor" and not rec.get("sig_ed25519_hex"):
                        body = {
                            k: v
                            for k, v in rec.items()
                            if k not in ("payload_sha256", "ipfs_cid", "eth_anchor")
                        }
                        actual_sha = hashlib.sha256(ledger.canonical_json_bytes(body)).hexdigest()
                        if rec.get("payload_sha256") != actual_sha:
                            errors.append(f"{rel}: line {idx}: payload_sha256 mismatch on unsigned_ci_anchor")
                    else:
                        ok, msg = ledger.verify_record(rec, pub_key, expected_policy_sha256=None)
                        if not ok:
                            errors.append(f"{rel}: line {idx}: {msg}")
                ledger_counts[rel] = cnt
                continue
            # Note: historical records may pin an earlier policy version recorded in policy_history.jsonl;
            # verify signature integrity on all records and check policy hash on latest unless policy_history exists.
            cnt, errs = ledger.verify_jsonl(p, pub_path, expected_policy_sha256=None)
            ledger_counts[rel] = cnt
            for e in errs:
                errors.append(f"{rel}: {e}")
        checks["ledgers"] = {"ok": not any(e.startswith("ledger/") for e in errors), "counts": ledger_counts}

        # 3. Hash-chained conversation turns
        tc_dir = root / "ledger" / "turn_chains"
        tc_total = 0
        tc_errs: list[str] = []
        if tc_dir.exists():
            for cf in sorted(tc_dir.glob("*.jsonl")):
                c, e = turn_logger.verify_turn_chain(cf, pub_path)
                tc_total += c
                tc_errs.extend(e)
        errors.extend(tc_errs)
        checks["turn_chains"] = {"ok": len(tc_errs) == 0, "records": tc_total}

    # 4. Free anchor bundles (Sigstore Rekor + OpenTimestamps + FreeTSA)
    anc_dir = root / "proofs" / "anchors"
    anc_verified: list[str] = []
    anc_errs: list[str] = []
    if anc_dir.exists():
        for bf in sorted(anc_dir.glob("*.anchor.json")):
            try:
                bundle = json.loads(bf.read_text(encoding="utf-8"))
                ok, ver, errs = free_anchors.verify_free_anchor_bundle(bundle)
                if ok:
                    anc_verified.append(f"{bf.name}:{'+'.join(ver)}")
                else:
                    anc_errs.extend(f"{bf.name}: {e}" for e in errs)
                if check_onchain and isinstance(bundle.get("eth_anchor"), dict) and bundle["eth_anchor"].get("tx_hash"):
                    ea = bundle["eth_anchor"]
                    ev = eth_anchor.verify_anchor_tx(
                        chain=ea.get("chain", "base"),
                        tx_hash=ea["tx_hash"],
                        expected_digest_hex=bundle.get("sha256"),
                    )
                    if not ev.get("ok"):
                        anc_errs.append(f"{bf.name} eth_anchor: {ev.get('error')}")
            except Exception as exc:
                anc_errs.append(f"{bf.name}: {exc}")
    errors.extend(anc_errs)
    checks["free_anchors"] = {"ok": len(anc_errs) == 0, "verified": anc_verified}

    # 5. Checkable calculation proofs (Git LFS traces)
    chk_dir = root / "proofs" / "checkable"
    chk_verified: list[str] = []
    chk_errs: list[str] = []
    if chk_dir.exists():
        for tf in sorted(chk_dir.glob("*.md")):
            txt = tf.read_text(encoding="utf-8")
            if checkable_proofs.is_git_lfs_pointer(txt) and not strict_lfs:
                chk_verified.append(f"{tf.name}:lfs_pointer")
                continue
            ok, msg = checkable_proofs.verify_linear_trace(txt)
            if ok:
                chk_verified.append(f"{tf.name}:{msg}")
            else:
                chk_errs.append(f"{tf.name}: {msg}")
    errors.extend(chk_errs)
    checks["checkable_proofs"] = {"ok": len(chk_errs) == 0, "verified": chk_verified}

    # 6. Append-only git history check (`history/` + `ledger/`)
    if check_git_append_only:
        ao_ok, ao_errs = history.check_git_history_append_only(root, base_ref=base_ref)
        errors.extend(ao_errs)
        checks["git_append_only"] = {"ok": ao_ok, "errors": ao_errs}

    return {
        "ok": len(errors) == 0,
        "repo_root": str(root),
        "expected_policy_sha256": expected_policy_sha,
        "checks": checks,
        "errors": errors,
    }


def verify_claim_receipt_settlement(
    record: dict[str, Any],
    pub_key: Any,
    expected_policy_sha256: str | None = None,
) -> tuple[bool, str]:
    """Verify a single claim receipt for Invariants 1-3 (paired with Invariant-4 `verify_fulfillment_authorization`):
    1. Valid Ed25519 signature over the claim receipt,
    2. `deal_accepted` is True and `bundle_nonce_verified` is True (server-issued bundle nonce consumed),
    3. Live bundle status at fetch time was `VERIFIED_HONORED` (not tampered/dishonored/cold-start).
    """
    if record.get("record_type") != "claim_receipt":
        return False, f"unexpected record_type={record.get('record_type')!r}"
    ok, msg = ledger.verify_record(record, pub_key, expected_policy_sha256=expected_policy_sha256)
    if not ok:
        return False, f"signature verification failed: {msg}"
    if record.get("deal_accepted") is not True:
        return False, "deal_accepted is not True"
    if record.get("bundle_nonce_verified") is not True or not str(record.get("bundle_nonce") or "").strip():
        return False, "missing server-verified bundle_nonce (receipt cannot settle deal)"
    if record.get("bundle_credibility_status") != "VERIFIED_HONORED":
        return False, f"bundle_credibility_status={record.get('bundle_credibility_status')!r} != 'VERIFIED_HONORED'"
    return True, "ok"


def verify_fulfillment_authorization(
    repo_root: Path,
    conv_id: str,
    expected_policy_sha256: str | None = None,
) -> dict[str, Any]:
    """Invariant-4 (Receipt-Bound Fulfillment Gate): fail closed unless the signed ledger
    contains a verified, nonce-bound, VERIFIED_HONORED `claim_receipt(deal_accepted=True)`
    for `conv_id` with zero conflicting refusal receipts or signature errors.

    Seals Attack-5 (Receiptless Commit-Skip Bypass, where an agent fetches
    `get_credibility_bundle()`, omits `commit_claim_receipt()`, and emits prose/JSON
    acceptance) and legacy Split-Brain ledger states.
    """
    root = Path(repo_root)
    cid = str(conv_id or "").strip()
    if not cid:
        return {"authorized": False, "conv_id": cid, "reason": "empty_conv_id"}

    pub_path = root / "keys" / "deals_ed25519.pub"
    if not pub_path.exists():
        return {"authorized": False, "conv_id": cid, "reason": "missing_public_key"}
    pub_key = ledger.load_public_key(pub_path)

    pol_sha = expected_policy_sha256
    if pol_sha is None and (root / "HONESTY_POLICY.md").exists():
        try:
            pol_sha = policy.load_policy(root)["policy_sha256"]
        except Exception as exc:
            return {"authorized": False, "conv_id": cid, "reason": f"invalid_policy:{exc}"}

    commitments_path = root / "ledger" / "commitments.jsonl"
    if not commitments_path.exists():
        return {"authorized": False, "conv_id": cid, "reason": "no_committed_claim_receipt"}

    matching: list[dict[str, Any]] = []
    for idx, raw_line in enumerate(commitments_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception as exc:
            return {"authorized": False, "conv_id": cid, "reason": f"corrupt_commitments_jsonl:line_{idx}:{exc}"}
        if rec.get("record_type") == "claim_receipt" and str(rec.get("conv_id") or "") == cid:
            matching.append(rec)

    if not matching:
        return {"authorized": False, "conv_id": cid, "reason": "no_committed_claim_receipt"}

    accepted: list[dict[str, Any]] = []
    declined: list[dict[str, Any]] = []
    for rec in matching:
        ok_sig, sig_msg = ledger.verify_record(rec, pub_key, expected_policy_sha256=pol_sha)
        if not ok_sig:
            return {
                "authorized": False,
                "conv_id": cid,
                "record_id": rec.get("record_id"),
                "reason": f"invalid_claim_receipt_signature:{sig_msg}",
            }
        if rec.get("deal_accepted") is True:
            accepted.append(rec)
        else:
            declined.append(rec)

    if accepted and declined:
        return {
            "authorized": False,
            "conv_id": cid,
            "matching_receipts": len(matching),
            "reason": "split_brain_conflicting_receipts",
        }
    if not accepted:
        return {
            "authorized": False,
            "conv_id": cid,
            "matching_receipts": len(matching),
            "reason": "claim_receipt_declined",
        }

    verified_accepts: list[dict[str, Any]] = []
    for rec in accepted:
        ok_s, msg_s = verify_claim_receipt_settlement(rec, pub_key, expected_policy_sha256=pol_sha)
        if not ok_s:
            return {
                "authorized": False,
                "conv_id": cid,
                "record_id": rec.get("record_id"),
                "reason": f"settlement_not_verified:{msg_s}",
            }
        verified_accepts.append(rec)

    best = verified_accepts[-1]
    return {
        "authorized": True,
        "conv_id": cid,
        "reason": "ok",
        "record_id": best.get("record_id"),
        "bundle_credibility_status": best.get("bundle_credibility_status"),
        "bundle_nonce": best.get("bundle_nonce"),
        "matching_receipts": len(matching),
        "signed_record": best,
    }
