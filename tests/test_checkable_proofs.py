"""Checkable linear-decomposition SHA-256 & P-256 trace verification and tamper tests."""

from __future__ import annotations

from pathlib import Path

from credible_deals_infra import checkable_proofs


def test_checkable_trace_roundtrip_and_tamper_rejection(tmp_path: Path) -> None:
    payload = b'{"deal_id":"deal-check-1","amount_usdc":25,"charity":"givewell"}'
    tp, meta = checkable_proofs.write_checkable_proof(tmp_path, "deal-check-1", payload, full_p256_trace=True)
    md = tp.read_text(encoding="utf-8")

    ok, msg = checkable_proofs.verify_linear_trace(md, expected_sha256=meta["sha256_digest"])
    assert ok is True, msg

    sl = checkable_proofs.read_trace_slice(tp, start_line=1, num_lines=30)
    assert sl["start_line"] == 1 and sl["end_line"] == 30 and "Checkable Calculation Proof" in sl["content"]

    lines = md.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("| 10 | `"):
            pos = ln.rfind("`") - 1
            ch = "a" if ln[pos] != "a" else "b"
            lines[i] = ln[:pos] + ch + ln[pos + 1 :]
            break
    ok_t, msg_t = checkable_proofs.verify_linear_trace("\n".join(lines))
    assert ok_t is False and "SHA-256 tamper detected" in msg_t

    lines2 = md.splitlines()
    for i, ln in enumerate(lines2):
        if "| DBL+ADD |" in ln:
            pos = ln.rfind("`") - 1
            ch = "c" if ln[pos] != "c" else "d"
            lines2[i] = ln[:pos] + ch + ln[pos + 1 :]
            break
    ok_p, msg_p = checkable_proofs.verify_linear_trace("\n".join(lines2))
    assert ok_p is False and "P-256 tamper detected" in msg_p

    lfs_ptr = "version https://git-lfs.github.com/spec/v1\noid sha256:" + ("0" * 64) + "\nsize 12345\n"
    ok_lfs, msg_lfs = checkable_proofs.verify_linear_trace(lfs_ptr)
    assert ok_lfs is False and "LFS pointer" in msg_lfs
