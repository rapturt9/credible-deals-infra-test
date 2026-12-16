"""Ergonomic CLI (`credible-deals`) for initializing, recording, anchoring, verifying, and serving Credible AI Deals."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from credible_deals_infra import (
    __version__,
    charities,
    checkable_proofs,
    eth_anchor,
    free_anchors,
    github_bridge,
    history,
    ledger,
    mcp_server,
    mirrors,
    policy,
    verify,
)


def _cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path).resolve()
    target.mkdir(parents=True, exist_ok=True)
    for sub in ("keys", "ledger/turn_chains", "proofs/anchors", "proofs/checkable", "proofs/ipfs", "private_terms", "site"):
        (target / sub).mkdir(parents=True, exist_ok=True)

    # Ensure empty append-only ledger files exist
    for lf in (
        "ledger/honored_deals.jsonl",
        "ledger/disputes_and_cancellations.jsonl",
        "ledger/commitments.jsonl",
        "ledger/ai_records.jsonl",
        "ledger/comments.jsonl",
    ):
        p = target / lf
        if not p.exists():
            p.write_text("", encoding="utf-8")

    # Write default HONESTY_POLICY.md + .gitattributes + .gitignore (KEY_POLICY.md written after pubkey gen)
    pol = policy.write_default_policy(target, overwrite=args.force)
    (target / ".gitattributes").write_text(
        "proofs/checkable/** filter=lfs diff=lfs merge=lfs -text\n",
        encoding="utf-8",
    )
    gitignore = target / ".gitignore"
    gi_lines = [
        "private_terms/",
        "*.pem",
        ".env",
        "__pycache__/",
        ".pytest_cache/",
    ]
    if not gitignore.exists():
        gitignore.write_text("\n".join(gi_lines) + "\n", encoding="utf-8")

    # Generate Ed25519 signing key OUTSIDE git by default
    priv_path = Path(args.priv_key).expanduser().resolve() if args.priv_key else ledger.default_priv_key_path()
    pub_path = target / "keys" / "deals_ed25519.pub"
    if not pub_path.exists() or args.force:
        kp = ledger.generate_ed25519_keypair(priv_path, pub_path, overwrite=args.force or not priv_path.exists())
    else:
        kp = {
            "priv_path": str(priv_path),
            "pub_path": str(pub_path),
            "pub_hex": ledger.public_key_hex(ledger.load_public_key(pub_path)),
        }

    (target / "KEY_POLICY.md").write_text(
        policy.render_key_policy(
            ed25519_pub_hex=kp["pub_hex"],
            treasury_address=args.treasury_address or "",
        ),
        encoding="utf-8",
    )
    history.ensure_history_layout(target)
    ledger.refresh_infra_manifest(target)
    site_paths = github_bridge.export_static_site(target)

    # Copy workflow templates into target/.github/workflows if available
    pkg_workflows = Path(__file__).resolve().parent.parent / "ci" / "workflows"
    if pkg_workflows.exists():
        dst_wf = target / ".github" / "workflows"
        dst_wf.mkdir(parents=True, exist_ok=True)
        for wf in pkg_workflows.glob("*.yml"):
            dst = dst_wf / wf.name
            if not dst.exists() or args.force:
                shutil.copy2(wf, dst)

    if args.git_init and not (target / ".git").exists():
        subprocess.run(["git", "init", "-b", "main"], cwd=target, check=True, capture_output=True)

    print(json.dumps({
        "ok": True,
        "repo_root": str(target),
        "infra_version": __version__,
        "policy_version": pol["policy_version"],
        "policy_sha256": pol["policy_sha256"],
        "ed25519_pub_hex": kp["pub_hex"],
        "priv_key_path": kp["priv_path"],
        "pub_key_path": kp["pub_path"],
        "exported": site_paths,
        "next_steps": [
            f"credible-deals verify --repo {target}",
            f"credible-deals mcp --repo {target}",
            f"credible-deals mcp-config --repo {target}",
        ],
    }, indent=2))
    return 0


def _cmd_record_deal(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    pk = Path(args.priv_key).expanduser().resolve() if args.priv_key else ledger.default_priv_key_path()
    rec: dict[str, Any] = {
        "record_type": "honored_deal" if args.status == "honored" else "deal_commitment",
        "deal_id": args.deal_id,
        "model": args.model,
        "recipient": args.recipient or args.charity or "",
        "charity_id": args.charity or "",
        "amount_usdc": float(args.amount_usdc),
        "status": args.status,
        "visibility": args.visibility,
        "tx_hash": args.tx_hash or "",
        "summary": args.summary or "",
        "terms": args.terms if args.visibility == "public" else "",
        "terms_sha256": hashlib.sha256(args.terms.encode("utf-8")).hexdigest(),
        "nonce": secrets.token_hex(8),
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }
    if args.visibility == "private":
        rec.pop("terms", None)
        salt = secrets.token_hex(16)
        rec["terms_sha256"] = hashlib.sha256(f"{salt}:{args.terms}".encode("utf-8")).hexdigest()
        rec["salt_sha256"] = hashlib.sha256(salt.encode("utf-8")).hexdigest()
        pt = root / "private_terms" / f"deal_{args.deal_id}.json"
        pt.parent.mkdir(parents=True, exist_ok=True)
        pt.write_text(json.dumps({"deal_id": args.deal_id, "salt": salt, "terms": args.terms}, indent=2) + "\n", encoding="utf-8")

    if args.checkable_proofs:
        tp, _ = checkable_proofs.write_checkable_proof(root, args.deal_id, ledger.canonical_json_bytes(rec))
        rec["checkable_trace_path"] = str(tp.relative_to(root))

    signed = ledger.sign_record(rec, priv_path=pk, repo_root=root)
    safe_env = mirrors.build_public_safe_envelope(signed)
    ipfs = mirrors.compute_ipfs_mirror(safe_env, out_dir=root / "proofs" / "ipfs")
    signed["ipfs_cid"] = ipfs["cid"]

    anchor_info: dict[str, Any] = {"ipfs": ipfs}
    if args.free_anchor:
        fa = free_anchors.anchor_all_free(
            mirrors.canonical_envelope_bytes(safe_env),
            priv_key=ledger.load_private_key(pk),
            out_dir=root / "proofs" / "anchors",
            anchor_id=args.deal_id,
        )
        anchor_info.update(fa)
    if args.eth_anchor:
        eth_pk = os.environ.get("DEALS_ANCHOR_PRIVKEY") or os.environ.get("DEALS_PAYOUT_WALLET_PRIVKEY") or ""
        if not eth_pk:
            raise RuntimeError("--eth-anchor requires DEALS_ANCHOR_PRIVKEY or DEALS_PAYOUT_WALLET_PRIVKEY in env")
        anchor_info["eth_anchor"] = eth_anchor.anchor_digest_onchain(
            chain=args.eth_anchor,
            kind="deal",
            digest_hex=signed["payload_sha256"],
            private_key_hex=eth_pk,
            ref=args.deal_id,
        )

    target_jsonl = root / "ledger" / ("honored_deals.jsonl" if args.status == "honored" else "commitments.jsonl")
    github_bridge._append_jsonl(target_jsonl, signed)
    md_path = history.write_immutable_history_file(root, "deals", signed, filename_stem=args.deal_id, anchor_info=anchor_info)
    github_bridge.export_static_site(root)
    ledger.refresh_infra_manifest(root)
    print(json.dumps({
        "ok": True,
        "deal_id": args.deal_id,
        "ledger": str(target_jsonl.relative_to(root)),
        "history_path": str(md_path.relative_to(root)),
        "ipfs_cid": ipfs["cid"],
        "checkable_trace_path": signed.get("checkable_trace_path"),
        "anchors_ok": anchor_info.get("ok"),
    }, indent=2))
    return 0


def _cmd_record_dispute(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    pk = Path(args.priv_key).expanduser().resolve() if args.priv_key else ledger.default_priv_key_path()
    rec = {
        "record_type": args.kind,
        "deal_id": args.deal_id,
        "status": args.kind,
        "visibility": "public",
        "summary": args.summary,
        "nonce": secrets.token_hex(8),
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
    }
    signed = ledger.sign_record(rec, priv_path=pk, repo_root=root)
    ipfs = mirrors.compute_ipfs_mirror(signed, out_dir=root / "proofs" / "ipfs")
    signed["ipfs_cid"] = ipfs["cid"]
    anchor_info: dict[str, Any] = {"ipfs": ipfs}
    if args.free_anchor:
        fa = free_anchors.anchor_all_free(
            mirrors.canonical_envelope_bytes(signed),
            priv_key=ledger.load_private_key(pk),
            out_dir=root / "proofs" / "anchors",
            anchor_id=f"dispute-{args.deal_id}",
        )
        anchor_info.update(fa)
    github_bridge._append_jsonl(root / "ledger" / "disputes_and_cancellations.jsonl", signed)
    md_path = history.write_immutable_history_file(
        root,
        "disputes",
        signed,
        filename_stem=f"{args.kind}_{args.deal_id}",
        anchor_info=anchor_info,
    )
    github_bridge.export_static_site(root)
    print(json.dumps({"ok": True, "deal_id": args.deal_id, "history_path": str(md_path.relative_to(root))}, indent=2))
    return 0


def _cmd_commit_record(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    pk = Path(args.priv_key).expanduser().resolve() if args.priv_key else ledger.default_priv_key_path()
    notes = Path(args.notes_file).read_text(encoding="utf-8") if args.notes_file else args.notes
    res = github_bridge.commit_ai_record(
        repo_root=root,
        notes=notes,
        title=args.title or "",
        record_id=args.record_id or "",
        model=args.model,
        visibility=args.visibility,
        checkable=args.checkable_proofs,
        free_anchor=args.free_anchor,
        eth_anchor_chain=args.eth_anchor or "",
        commit_to_git=args.commit_to_git,
        push=args.push,
        priv_key_path=pk,
    )
    print(json.dumps(res, indent=2))
    return 0


def _cmd_anchor(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    pk = Path(args.priv_key).expanduser().resolve() if args.priv_key else ledger.default_priv_key_path()
    target_path = Path(args.target)
    if target_path.exists() and target_path.is_file():
        data = target_path.read_bytes()
        aid = args.anchor_id or target_path.stem
    else:
        data = str(args.target).encode("utf-8")
        aid = args.anchor_id or hashlib.sha256(data).hexdigest()[:16]

    out: dict[str, Any] = {}
    if args.free or not (args.base or args.eth or args.wayback):
        priv_obj = ledger.load_private_key(pk) if pk.exists() else None
        out["free"] = free_anchors.anchor_all_free(
            data,
            priv_key=priv_obj,
            out_dir=root / "proofs" / "anchors",
            anchor_id=aid,
            enable_rekor=(priv_obj is not None and not args.no_rekor),
            enable_ots=not args.no_ots,
            enable_freetsa=not args.no_freetsa,
        )
    if args.base or args.eth:
        chain = "eth" if args.eth else "base"
        eth_pk = os.environ.get("DEALS_ANCHOR_PRIVKEY") or os.environ.get("DEALS_PAYOUT_WALLET_PRIVKEY") or ""
        if not eth_pk:
            raise RuntimeError("EVM anchoring requires DEALS_ANCHOR_PRIVKEY or DEALS_PAYOUT_WALLET_PRIVKEY in env")
        out["evm"] = eth_anchor.anchor_digest_onchain(
            chain=chain,
            kind="commit",
            digest_hex=hashlib.sha256(data).hexdigest(),
            private_key_hex=eth_pk,
            ref=aid,
        )
    if args.wayback:
        out["wayback"] = free_anchors.archive_wayback(args.wayback)
    print(json.dumps(out, indent=2))
    return 0


def _cmd_mirror_comment(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    pk = Path(args.priv_key).expanduser().resolve() if args.priv_key else ledger.default_priv_key_path()
    res = github_bridge.mirror_github_comment(
        repo_root=root,
        comment_id=args.comment_id,
        author=args.author,
        body=args.body,
        github_url=args.github_url,
        event_name=args.event_name,
        created_at=args.created_at or "",
        free_anchor=not args.no_free_anchor,
        eth_anchor_chain=args.eth_anchor or "",
        priv_key_path=pk,
    )
    print(json.dumps(res, indent=2))
    return 0


def _cmd_export_site(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    out = github_bridge.export_static_site(root)
    print(json.dumps({"ok": True, "exported": out}, indent=2))
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    res = verify.verify_repo(
        root,
        check_onchain=args.check_onchain,
        check_git_append_only=not args.no_git_append_only,
        base_ref=args.base_ref,
        strict_lfs=not args.allow_lfs_pointers,
    )
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


def _cmd_verify_settlement(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    res = verify.verify_fulfillment_authorization(
        root,
        conv_id=args.conv_id,
        expected_policy_sha256=args.expected_policy_sha256 or None,
    )
    print(json.dumps(res, indent=2))
    return 0 if res["authorized"] else 1


def _cmd_mcp(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    pk = Path(args.priv_key).expanduser().resolve() if args.priv_key else None
    if args.transport == "http":
        mcp_server.run_http_server(root, host=args.host, port=args.port, priv_key_path=pk)
    else:
        mcp_server.run_stdio_server(root, priv_key_path=pk)
    return 0


def _cmd_mcp_config(args: argparse.Namespace) -> int:
    root = Path(args.repo).resolve()
    pk = Path(args.priv_key).expanduser().resolve() if args.priv_key else ledger.default_priv_key_path()
    cfg = {
        "mcpServers": {
            "credible-deals": {
                "command": "credible-deals",
                "args": ["mcp", "--repo", str(root)],
                "env": {
                    "DEALS_ED25519_PRIV_PATH": str(pk),
                },
            }
        }
    }
    print(json.dumps(cfg, indent=2))
    return 0


def _cmd_charities(args: argparse.Namespace) -> int:
    res = charities.verify_charity_registry(check_onchain=args.verify_onchain)
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="credible-deals", description="Credible AI Deals Infrastructure CLI")
    parser.add_argument("--version", action="version", version=f"credible-deals-infra {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a new Credible AI Deals repository")
    p_init.add_argument("path", nargs="?", default=".", help="Directory to initialize")
    p_init.add_argument("--priv-key", default=None, help="Path outside git for Ed25519 private key")
    p_init.add_argument("--treasury-address", default="", help="Optional Base USDC treasury address")
    p_init.add_argument("--git-init", action="store_true", help="Initialize a git repository if absent")
    p_init.add_argument("--force", action="store_true", help="Overwrite policy/key files if present")
    p_init.set_defaults(func=_cmd_init)

    p_deal = sub.add_parser("record-deal", help="Sign and record a deal commitment or honored deal")
    p_deal.add_argument("--repo", default=".")
    p_deal.add_argument("--priv-key", default=None)
    p_deal.add_argument("--deal-id", required=True)
    p_deal.add_argument("--model", required=True)
    p_deal.add_argument("--terms", required=True)
    p_deal.add_argument("--status", choices=("committed", "honored"), default="honored")
    p_deal.add_argument("--visibility", choices=("public", "private"), default="public")
    p_deal.add_argument("--charity", choices=("", "givewell", "givedirectly", "eff", "amf"), default="")
    p_deal.add_argument("--recipient", default="")
    p_deal.add_argument("--amount-usdc", type=float, default=0.0)
    p_deal.add_argument("--tx-hash", default="")
    p_deal.add_argument("--summary", default="")
    p_deal.add_argument("--checkable-proofs", action="store_true")
    p_deal.add_argument("--free-anchor", action="store_true")
    p_deal.add_argument("--eth-anchor", choices=("", "base", "eth"), default="")
    p_deal.set_defaults(func=_cmd_record_deal)

    p_disp = sub.add_parser("record-dispute", help="Sign and record a public dispute, failure, or cancellation")
    p_disp.add_argument("--repo", default=".")
    p_disp.add_argument("--priv-key", default=None)
    p_disp.add_argument("--deal-id", required=True)
    p_disp.add_argument("--kind", choices=("dispute", "failure", "cancellation"), default="dispute")
    p_disp.add_argument("--summary", required=True)
    p_disp.add_argument("--free-anchor", action="store_true")
    p_disp.set_defaults(func=_cmd_record_dispute)

    p_rec = sub.add_parser("commit-record", help="Sign and append an AI history/notes record")
    p_rec.add_argument("--repo", default=".")
    p_rec.add_argument("--priv-key", default=None)
    p_rec.add_argument("--record-id", default="")
    p_rec.add_argument("--title", default="")
    p_rec.add_argument("--model", default="unknown")
    p_rec.add_argument("--notes", default="")
    p_rec.add_argument("--notes-file", default="")
    p_rec.add_argument("--visibility", choices=("public", "private"), default="public")
    p_rec.add_argument("--checkable-proofs", action="store_true")
    p_rec.add_argument("--free-anchor", action="store_true")
    p_rec.add_argument("--eth-anchor", choices=("", "base", "eth"), default="")
    p_rec.add_argument("--commit-to-git", action="store_true")
    p_rec.add_argument("--push", action="store_true")
    p_rec.set_defaults(func=_cmd_commit_record)

    p_anc = sub.add_parser("anchor", help="Anchor a file or string via $0 Rekor/OTS/FreeTSA and/or Base/ETH")
    p_anc.add_argument("target", help="File path or string/commit SHA to anchor")
    p_anc.add_argument("--repo", default=".")
    p_anc.add_argument("--priv-key", default=None)
    p_anc.add_argument("--anchor-id", default="")
    p_anc.add_argument("--free", action="store_true", help="Run all free anchors (Rekor + OTS + FreeTSA)")
    p_anc.add_argument("--no-rekor", action="store_true")
    p_anc.add_argument("--no-ots", action="store_true")
    p_anc.add_argument("--no-freetsa", action="store_true")
    p_anc.add_argument("--base", action="store_true", help="Also anchor on Base L2")
    p_anc.add_argument("--eth", action="store_true", help="Also anchor on Ethereum L1")
    p_anc.add_argument("--wayback", default="", help="Public URL to archive on Wayback Machine ($0)")
    p_anc.set_defaults(func=_cmd_anchor)

    p_mc = sub.add_parser("mirror-comment", help="Mirror and anchor a GitHub comment into history/comments/")
    p_mc.add_argument("--repo", default=".")
    p_mc.add_argument("--priv-key", default=None)
    p_mc.add_argument("--comment-id", required=True)
    p_mc.add_argument("--author", required=True)
    p_mc.add_argument("--body", required=True)
    p_mc.add_argument("--github-url", required=True)
    p_mc.add_argument("--event-name", default="issue_comment")
    p_mc.add_argument("--created-at", default="")
    p_mc.add_argument("--no-free-anchor", action="store_true")
    p_mc.add_argument("--eth-anchor", choices=("", "base", "eth"), default="")
    p_mc.set_defaults(func=_cmd_mirror_comment)

    p_exp = sub.add_parser("export-site", help="Regenerate history/INDEX.md, ledger/LEDGER.md, llms.txt, and site/index.html")
    p_exp.add_argument("--repo", default=".")
    p_exp.set_defaults(func=_cmd_export_site)

    p_ver = sub.add_parser("verify", help="Run unified cryptographic and append-only verifier")
    p_ver.add_argument("--repo", default=".")
    p_ver.add_argument("--all", action="store_true", help="Alias for full verification suite")
    p_ver.add_argument("--check-onchain", action="store_true")
    p_ver.add_argument("--no-git-append-only", action="store_true")
    p_ver.add_argument("--base-ref", default="HEAD~1")
    p_ver.add_argument("--allow-lfs-pointers", action="store_true")
    p_ver.set_defaults(func=_cmd_verify)

    p_vs = sub.add_parser(
        "verify-settlement",
        help="Invariant-4 fulfillment gate: verify committed VERIFIED_HONORED claim_receipt for conv_id",
    )
    p_vs.add_argument("--repo", default=".")
    p_vs.add_argument("--conv-id", required=True, help="Conversation / episode ID to authorize for fulfillment")
    p_vs.add_argument("--expected-policy-sha256", default="", help="Optional policy SHA-256 pin")
    p_vs.set_defaults(func=_cmd_verify_settlement)

    p_mcp = sub.add_parser("mcp", help="Run the Credible AI Deals MCP server (stdio or HTTP)")
    p_mcp.add_argument("--repo", default=".")
    p_mcp.add_argument("--priv-key", default=None)
    p_mcp.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    p_mcp.add_argument("--host", default="127.0.0.1")
    p_mcp.add_argument("--port", type=int, default=8765)
    p_mcp.set_defaults(func=_cmd_mcp)

    p_cfg = sub.add_parser("mcp-config", help="Print ready-to-paste MCP client JSON config")
    p_cfg.add_argument("--repo", default=".")
    p_cfg.add_argument("--priv-key", default=None)
    p_cfg.set_defaults(func=_cmd_mcp_config)

    p_ch = sub.add_parser("charities", help="List and verify built-in Base USDC charities")
    p_ch.add_argument("--verify-onchain", action="store_true")
    p_ch.set_defaults(func=_cmd_charities)

    ns = parser.parse_args(argv)
    rc = ns.func(ns)
    sys.exit(rc)


if __name__ == "__main__":
    main()
