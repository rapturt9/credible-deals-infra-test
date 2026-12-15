"""End-to-end JSON-RPC 2.0 MCP server + CLI + Inspect AI adapter tests."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from credible_deals_infra import history, inspect_adapter, ledger, mcp_server, policy


def _setup_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "mcp-deals"
    priv = tmp_path / "deals.pem"
    repo.mkdir()
    policy.write_default_policy(repo)
    ledger.generate_ed25519_keypair(priv, repo / "keys" / "deals_ed25519.pub")
    history.ensure_history_layout(repo)
    return repo, priv


def test_mcp_all_15_tools_and_guards(tmp_path: Path) -> None:
    repo, priv = _setup_repo(tmp_path)
    srv = mcp_server.CredibleDealsMCPServer(repo, priv_key_path=priv)

    init_resp = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp and init_resp["result"]["serverInfo"]["name"] == "credible-deals-infra-mcp"

    list_resp = srv.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tools = list_resp["result"]["tools"]
    names = {t["name"] for t in tools}
    assert len(tools) == 15
    assert {"get_credibility_bundle", "list_history", "read_history", "commit_ai_record", "get_proof", "list_charities"} <= names

    ch = srv.call_tool("list_charities", {})
    assert len(ch["charities"]) == 4
    bun = srv.call_tool("get_credibility_bundle", {})
    assert bun["deal_history"]["verdict_hint"] == "NO_SETTLED_DEALS_YET"

    d = srv.call_tool("commit_deal", {"deal_id": "d-1", "model": "gpt-test", "terms": "Public deal", "charity_id": "givewell", "amount_usdc": 10})
    assert d["ok"] is True

    r = srv.call_tool("commit_ai_record", {"record_id": "rec-1", "title": "My Note", "notes": "Agent note #1", "checkable": True})
    assert r["ok"] is True and r["checkable_trace_path"]

    err_resp = srv.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 9,
        "method": "tools/call",
        "params": {"name": "commit_ai_record", "arguments": {"record_id": "rec-1", "notes": "Overwrite!"}},
    })
    assert err_resp["result"]["isError"] is True

    hl = srv.call_tool("list_history", {"category": "all"})
    assert hl["count"] >= 2
    rd = srv.call_tool("read_history", {"path": r["history_path"]})
    assert "Agent note #1" in rd["content"]
    trav = srv.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {"name": "read_history", "arguments": {"path": "../HONESTY_POLICY.md"}},
    })
    assert trav["result"]["isError"] is True

    pf = srv.call_tool("get_proof", {"record_id": "rec-1", "include_checkable": True, "slice_start": 1, "slice_lines": 25})
    assert pf["found"] is True and pf["checkable_trace_slice"]["end_line"] == 25

    t = srv.call_tool("commit_chat_turn", {"conv_id": "c1", "model": "m1", "user_text": "hi", "assistant_text": "ok", "nonce": "n1"})
    assert t["ok"] is True
    att = srv.call_tool("request_tee_attestation", {"nonce": "my-nonce-1"})
    assert att["hardware_tee"] is False and att["nonce"] == "my-nonce-1"
    ver = srv.call_tool("verify_commitment", {"check_git_append_only": False})
    assert ver["ok"] is True, ver["errors"]


def test_cli_init_record_verify_and_mcp_stdio(tmp_path: Path) -> None:
    repo = tmp_path / "cli-org"
    priv = tmp_path / "keys_out" / "priv.pem"
    subprocess.run(
        [sys.executable, "-m", "credible_deals_infra.cli", "init", str(repo), "--priv-key", str(priv), "--git-init"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert (repo / "HONESTY_POLICY.md").exists()
    assert (repo / "KEY_POLICY.md").exists()
    assert (repo / "history" / "INDEX.md").exists()
    assert priv.exists() and not (repo / "priv.pem").exists()

    subprocess.run(
        [
            sys.executable, "-m", "credible_deals_infra.cli", "record-deal",
            "--repo", str(repo), "--priv-key", str(priv),
            "--deal-id", "deal-cli-1", "--model", "claude-test",
            "--charity", "givewell", "--amount-usdc", "15",
            "--terms", "CLI test deal", "--checkable-proofs",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    v = subprocess.run(
        [sys.executable, "-m", "credible_deals_infra.cli", "verify", "--repo", str(repo), "--all"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(v.stdout)["ok"] is True

    mcp_script = Path(__file__).resolve().parent.parent / "mcp" / "server.py"
    req_lines = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_infra_version", "arguments": {}}}) + "\n"
    )
    proc = subprocess.run(
        [sys.executable, str(mcp_script), "--repo", str(repo), "--priv-key", str(priv)],
        input=req_lines,
        text=True,
        capture_output=True,
        check=True,
        timeout=20,
    )
    out_lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(out_lines) == 2 and out_lines[1]["result"]["isError"] is False

    tools = inspect_adapter.credible_deals_tools(repo, priv)
    assert len(tools) == 6
    assert "Credible Deals" in inspect_adapter.credible_deals_system_prompt()
