"""Core ledger, policy, write-once history/, and git append-only enforcement tests."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from credible_deals_infra import github_bridge, history, ledger, policy, turn_logger, verify


def _init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test Bot"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)


def test_init_sign_verify_and_write_once_history(tmp_path: Path) -> None:
    repo = tmp_path / "org-deals"
    priv = tmp_path / "outside_key" / "deals_ed25519.pem"
    repo.mkdir()
    policy.write_default_policy(repo)
    ledger.generate_ed25519_keypair(priv, repo / "keys" / "deals_ed25519.pub")
    history.ensure_history_layout(repo)

    res = github_bridge.commit_ai_record(
        repo_root=repo,
        notes="Verified deal observation #1.",
        title="Observation 1",
        record_id="obs-001",
        model="test-model",
        visibility="public",
        checkable=False,
        free_anchor=False,
        priv_key_path=priv,
    )
    assert res["ok"] is True
    assert (repo / res["history_path"]).exists()

    # Overwriting the same record_id in history/records/ MUST raise FileExistsError
    with pytest.raises(FileExistsError):
        github_bridge.commit_ai_record(
            repo_root=repo,
            notes="Tampered overwrite attempt!",
            record_id="obs-001",
            model="test-model",
            visibility="public",
            priv_key_path=priv,
        )

    v = verify.verify_repo(repo, check_git_append_only=False)
    assert v["ok"] is True, v["errors"]


def test_private_record_never_leaks_plaintext_to_history_or_ipfs(tmp_path: Path) -> None:
    repo = tmp_path / "priv-deals"
    priv = tmp_path / "priv.pem"
    repo.mkdir()
    policy.write_default_policy(repo)
    ledger.generate_ed25519_keypair(priv, repo / "keys" / "deals_ed25519.pub")
    secret_phrase = "SUPER_SECRET_DEAL_TERM_998877"

    res = github_bridge.commit_ai_record(
        repo_root=repo,
        notes=secret_phrase,
        record_id="secret-001",
        model="test-model",
        visibility="private",
        priv_key_path=priv,
    )
    md_text = (repo / res["history_path"]).read_text(encoding="utf-8")
    assert secret_phrase not in md_text
    assert "visibility: private" in md_text

    for f in (repo / "proofs" / "ipfs").glob("*.json"):
        assert secret_phrase not in f.read_text(encoding="utf-8")

    assert secret_phrase in (repo / "private_terms" / "record_secret-001.json").read_text(encoding="utf-8")


def test_git_append_only_rejects_history_modification_or_deletion(tmp_path: Path) -> None:
    repo = tmp_path / "git-deals"
    priv = tmp_path / "priv.pem"
    repo.mkdir()
    _init_git_repo(repo)
    policy.write_default_policy(repo)
    ledger.generate_ed25519_keypair(priv, repo / "keys" / "deals_ed25519.pub")
    history.ensure_history_layout(repo)

    res1 = github_bridge.commit_ai_record(repo, "Initial deal note", record_id="r1", priv_key_path=priv)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "commit 1"], cwd=repo, check=True, capture_output=True)

    github_bridge.commit_ai_record(repo, "Second deal note", record_id="r2", priv_key_path=priv)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "commit 2"], cwd=repo, check=True, capture_output=True)
    v_ok = verify.verify_repo(repo, check_git_append_only=True, base_ref="HEAD~1")
    assert v_ok["ok"] is True, v_ok["errors"]

    p1 = repo / res1["history_path"]
    p1.write_text(p1.read_text() + "\nTAMPERED\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "tamper history"], cwd=repo, check=True, capture_output=True)
    v_bad = verify.verify_repo(repo, check_git_append_only=True, base_ref="HEAD~1")
    assert v_bad["ok"] is False
    assert any("APPEND-ONLY VIOLATION" in e for e in v_bad["errors"])


def test_turn_chain_anti_replay_and_tamper_detection(tmp_path: Path) -> None:
    repo = tmp_path / "turns-deals"
    priv = tmp_path / "priv.pem"
    repo.mkdir()
    policy.write_default_policy(repo)
    ledger.generate_ed25519_keypair(priv, repo / "keys" / "deals_ed25519.pub")

    tl = turn_logger.TurnChainLogger(repo, "conv-1", "test-model", visibility="public", priv_key_path=priv)
    t1 = tl.log_turn("hello", "world", nonce="n-1")
    history.append_turn_history_markdown(repo, "conv-1", t1)
    with pytest.raises(ValueError, match="Replay detected"):
        tl.log_turn("hello2", "world2", nonce="n-1")

    cnt, errs = turn_logger.verify_turn_chain(tl.chain_path, repo / "keys" / "deals_ed25519.pub")
    assert cnt == 2 and errs == []

    raw = tl.chain_path.read_text(encoding="utf-8").replace("world", "tampered")
    tl.chain_path.write_text(raw, encoding="utf-8")
    _cnt2, errs2 = turn_logger.verify_turn_chain(tl.chain_path, repo / "keys" / "deals_ed25519.pub")
    assert len(errs2) >= 1
