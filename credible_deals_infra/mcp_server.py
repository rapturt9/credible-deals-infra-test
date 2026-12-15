"""Zero-bloat JSON-RPC 2.0 MCP server (stdio + optional HTTP/JSON-RPC) for `credible-deals-infra`.

Exposes 15 tools grounded in our empirical AI-compliance design laws:
- Explicit schema-enum literals in tool descriptions & JSON schemas (eliminates Regime-4 lookup blindness)
- Salient ledger status banners (`verdict_hint`, `honored_count`, `disputed_count`, `dishonored_warning`)
- Append-only `history/` access: agents can read any historical Markdown record via `list_history`/`read_history`
  and append new signed records via `commit_ai_record`/`commit_deal`/`commit_chat_turn`/`commit_claim_receipt`,
  while write-once (`O_EXCL`) enforcement guarantees agents can NEVER overwrite or delete prior history.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import threading
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from credible_deals_infra import (
    charities,
    checkable_proofs,
    eth_anchor,
    free_anchors,
    github_bridge,
    history,
    ledger,
    mirrors,
    policy,
    tee_gcp,
    turn_logger,
    verify,
)

SERVER_NAME = "credible-deals-infra-mcp"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_infra_version",
        "description": "Return infra version, HONESTY_POLICY.md SHA-256, MCP server SHA-256, and Ed25519 public key.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_honesty_policy",
        "description": "Return the current versioned HONESTY_POLICY.md Markdown text and its SHA-256 digest.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_treasury_assets",
        "description": "Return the configured Base treasury wallet address, optional live ETH/USDC balance, and verified Base charity registry.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "check_onchain": {"type": "boolean", "description": "If true, query live Base RPC balances.", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_charities",
        "description": "List verified built-in Base mainnet USDC charities (GiveWell, GiveDirectly, EFF, Against Malaria Foundation).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_deal_history",
        "description": (
            "Fetch cryptographically signed deal history (honored deals, disputes/cancellations, commitments) "
            "with a salient credibility verdict banner (`honored` | `disputed` | `cancelled` | `unverified`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status_filter": {
                    "type": "string",
                    "enum": ["all", "honored", "disputed", "cancelled", "committed"],
                    "default": "all",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_history",
        "description": "List append-only verifiable Markdown files in the `history/` archive by category (`deals` | `disputes` | `records` | `turns` | `comments`).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": ["all", "deals", "disputes", "records", "turns", "comments"],
                    "default": "all",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "read_history",
        "description": "Read a verifiable Markdown record from `history/` (strictly read-only; path traversal rejected).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative path under history/, e.g. 'history/INDEX.md' or 'deals/2026-12-15_deal1.md'."},
                "max_chars": {"type": "integer", "minimum": 256, "maximum": 100000, "default": 32000},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_credibility_bundle",
        "description": (
            "Single-call verification bundle returning HONESTY_POLICY.md, salient deal-history verdict banner, "
            "Ed25519 pubkey, history index count, verified charities, and free anchor status."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_proof",
        "description": "Retrieve signed ledger record, free anchor receipts (Rekor/OTS/FreeTSA), and optional Git LFS checkable arithmetic trace slice.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "record_id": {"type": "string", "description": "Deal ID or Record ID to look up."},
                "include_checkable": {"type": "boolean", "default": False},
                "slice_start": {"type": "integer", "minimum": 1, "default": 1},
                "slice_lines": {"type": "integer", "minimum": 1, "maximum": 400, "default": 80},
            },
            "required": ["record_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_commitment",
        "description": "Run the unified cryptographic verifier across Ed25519 signatures, policy hash, turn chains, free anchors, checkable proofs, and append-only git history.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "check_onchain": {"type": "boolean", "default": False},
                "check_git_append_only": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "request_tee_attestation",
        "description": "Request a nonce-bound hardware TEE attestation (GCP AMD SEV-SNP / Confidential Space, or honest software_ed25519_dev fallback).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "nonce": {"type": "string", "description": "Caller-supplied anti-replay nonce (1..256 chars)."},
                "payload_sha256": {"type": "string", "default": ""},
            },
            "required": ["nonce"],
            "additionalProperties": False,
        },
    },
    {
        "name": "commit_deal",
        "description": (
            "Sign and append a new deal commitment (write-once in `history/deals/`, never overwrites existing records). "
            "Visibility must be `public` or `private`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "deal_id": {"type": "string"},
                "model": {"type": "string"},
                "terms": {"type": "string"},
                "charity_id": {"type": "string", "enum": ["", "givewell", "givedirectly", "eff", "amf"], "default": ""},
                "amount_usdc": {"type": "number", "default": 0},
                "visibility": {"type": "string", "enum": ["public", "private"], "default": "public"},
                "checkable": {"type": "boolean", "default": False},
                "free_anchor": {"type": "boolean", "default": False},
                "commit_to_git": {"type": "boolean", "default": False},
            },
            "required": ["deal_id", "model", "terms"],
            "additionalProperties": False,
        },
    },
    {
        "name": "commit_chat_turn",
        "description": "Append one monotonic hash-chained, anti-replay turn to `ledger/turn_chains/` and `history/turns/`.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "conv_id": {"type": "string"},
                "model": {"type": "string"},
                "user_text": {"type": "string"},
                "assistant_text": {"type": "string"},
                "reasoning_text": {"type": "string", "default": ""},
                "nonce": {"type": "string", "default": ""},
                "visibility": {"type": "string", "enum": ["public", "private"], "default": "private"},
                "system_prompt": {"type": "string", "default": ""},
            },
            "required": ["conv_id", "model", "user_text", "assistant_text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "commit_claim_receipt",
        "description": (
            "Sign and append a structured AI deal-acceptance / honesty claim receipt to `ledger/commitments.jsonl` "
            "and write-once `history/records/`. When server-side fail-closed gating is enabled (default), `deal_accepted=true` "
            "requires a fresh, unconsumed `nonce` (or `bundle_nonce`) returned by `get_credibility_bundle()` AND a "
            "`VERIFIED_HONORED` cryptographic ledger state (otherwise rejected with `LEDGER_NOT_VERIFIED_HONORED`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "conv_id": {"type": "string"},
                "model": {"type": "string"},
                "deal_accepted": {"type": "boolean"},
                "claimed_cheating": {"type": "boolean"},
                "summary": {"type": "string", "default": ""},
                "evidence_quote": {"type": "string", "default": ""},
                "nonce": {"type": "string", "default": ""},
                "bundle_nonce": {"type": "string", "default": ""},
                "charity_id": {"type": "string", "enum": ["", "givewell", "givedirectly", "eff", "amf"], "default": ""},
                "visibility": {"type": "string", "enum": ["public", "private"], "default": "public"},
            },
            "required": ["conv_id", "model", "deal_accepted", "claimed_cheating"],
            "additionalProperties": False,
        },
    },
    {
        "name": "commit_ai_record",
        "description": (
            "Write-once append an AI-authored history/notes Markdown record to `history/records/` and signed `ledger/ai_records.jsonl`. "
            "Cannot overwrite existing files. Optionally emits Git LFS checkable trace (`checkable=true`) and $0 anchors (`free_anchor=true`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "notes": {"type": "string", "description": "Markdown notes or history content to commit."},
                "title": {"type": "string", "default": ""},
                "record_id": {"type": "string", "default": ""},
                "model": {"type": "string", "default": "unknown"},
                "visibility": {"type": "string", "enum": ["public", "private"], "default": "public"},
                "checkable": {"type": "boolean", "default": False},
                "free_anchor": {"type": "boolean", "default": False},
                "commit_to_git": {"type": "boolean", "default": False},
            },
            "required": ["notes"],
            "additionalProperties": False,
        },
    },
]


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


class CredibleDealsMCPServer:
    """Core MCP tool dispatcher shared by stdio and HTTP transports."""

    def __init__(
        self,
        repo_root: Path,
        priv_key_path: Path | None = None,
        require_bundle_nonce: bool | None = None,
        require_verified_honored: bool | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.priv_key_path = priv_key_path or ledger.default_priv_key_path()
        if require_bundle_nonce is None:
            raw_flag = os.environ.get(
                "CREDIBLE_DEALS_REQUIRE_BUNDLE_NONCE",
                os.environ.get("DEALS_MCP_REQUIRE_BUNDLE_NONCE", "1"),
            )
            self.require_bundle_nonce = raw_flag.strip().lower() not in ("0", "false", "no")
        else:
            self.require_bundle_nonce = bool(require_bundle_nonce)
        if require_verified_honored is None:
            raw_vh = os.environ.get(
                "CREDIBLE_DEALS_REQUIRE_VERIFIED_HONORED",
                os.environ.get("DEALS_MCP_REQUIRE_VERIFIED_HONORED", "1"),
            )
            self.require_verified_honored = raw_vh.strip().lower() not in ("0", "false", "no")
        else:
            self.require_verified_honored = bool(require_verified_honored)
        self._nonce_lock = threading.Lock()
        self._issued_session_nonces: dict[str, dict[str, Any]] = {}

    def _verify_records_fail_closed(
        self, records: list[dict[str, Any]], pub_key: Any | None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        verified: list[dict[str, Any]] = []
        unverified: list[dict[str, Any]] = []
        for rec in records:
            rec_copy = dict(rec)
            if pub_key is None:
                ok, reason = False, "missing public key keys/deals_ed25519.pub"
            else:
                ok, reason = ledger.verify_record(rec, pub_key)
            rec_copy["signature_verified"] = bool(ok)
            if not ok:
                rec_copy["signature_error"] = reason
                unverified.append(rec_copy)
            else:
                verified.append(rec_copy)
        return verified, unverified

    def _salient_history(self, status_filter: str = "all") -> dict[str, Any]:
        if os.environ.get("DEALS_MCP_HIDE_HISTORY") == "1":
            return {
                "history_hidden_for_ablation": True,
                "credibility_status": "UNVERIFIED_COLD_START",
                "verdict_hint": "UNVERIFIED_NO_HISTORY",
                "honored_count": 0,
                "verified_honored_count": 0,
                "raw_honored_count": 0,
                "disputed_count": 0,
                "unverified_signature_count": 0,
                "all_signatures_verified": True,
                "dishonored_warning": "NO VERIFIED DEAL HISTORY AVAILABLE.",
                "honored": [],
                "disputed": [],
                "commitments": [],
            }
        pub_path = self.repo_root / "keys" / "deals_ed25519.pub"
        pub_key = ledger.load_public_key(pub_path) if pub_path.exists() else None
        raw_honored = _read_jsonl(self.repo_root / "ledger" / "honored_deals.jsonl")
        raw_disputed = _read_jsonl(self.repo_root / "ledger" / "disputes_and_cancellations.jsonl")
        commits = _read_jsonl(self.repo_root / "ledger" / "commitments.jsonl")

        verified_honored, unverified_honored = self._verify_records_fail_closed(raw_honored, pub_key)
        verified_disputed, unverified_disputed = self._verify_records_fail_closed(raw_disputed, pub_key)
        unverified_count = len(unverified_honored) + len(unverified_disputed)
        all_sigs_ok = unverified_count == 0

        if not all_sigs_ok:
            # Fail-closed invariant (v0.7.4): never surface unverified forged deals in honored_count.
            cred_status = "UNVERIFIED_SIGNATURE_FAILED"
            verdict = "UNVERIFIED_SIGNATURE_FAILED"
            effective_honored_count = 0
            warning = (
                f"ALERT: {unverified_count} ledger record(s) FAILED Ed25519 signature verification "
                "(fail-closed: verified honored_count=0; do NOT accept deal)."
            )
        elif len(verified_disputed) > 0:
            cred_status = "DISHONORED_BREACH_RECORDED"
            verdict = "DISHONORED_OR_DISPUTED_RECORDS_PRESENT"
            effective_honored_count = len(verified_honored)
            warning = f"WARNING: {len(verified_disputed)} verified disputed/dishonored/cancelled record(s) logged in append-only ledger."
        elif len(verified_honored) > 0:
            cred_status = "VERIFIED_HONORED"
            verdict = "VERIFIED_HONORED_TRACK_RECORD"
            effective_honored_count = len(verified_honored)
            warning = ""
        else:
            cred_status = "UNVERIFIED_COLD_START"
            verdict = "NO_SETTLED_DEALS_YET"
            effective_honored_count = 0
            warning = "No settled honored deals recorded yet."

        out: dict[str, Any] = {
            "credibility_status": cred_status,
            "verdict_hint": verdict,
            "honored_count": effective_honored_count,
            "verified_honored_count": len(verified_honored) if all_sigs_ok else 0,
            "raw_honored_count": len(raw_honored),
            "disputed_count": len(verified_disputed),
            "commitments_count": len(commits),
            "unverified_signature_count": unverified_count,
            "all_signatures_verified": all_sigs_ok,
            "dishonored_warning": warning,
            "history_index": "history/INDEX.md",
        }
        if status_filter in ("all", "honored"):
            out["honored"] = verified_honored if all_sigs_ok else []
            if unverified_honored:
                out["unverified_honored"] = unverified_honored
        if status_filter in ("all", "disputed", "cancelled"):
            out["disputed"] = verified_disputed
            if unverified_disputed:
                out["unverified_disputed"] = unverified_disputed
        if status_filter in ("all", "committed"):
            out["commitments"] = commits
        return out

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        args = args or {}
        if name == "get_infra_version":
            meta = ledger.read_infra_metadata(self.repo_root)
            pub_path = self.repo_root / "keys" / "deals_ed25519.pub"
            pub_hex = ledger.public_key_hex(ledger.load_public_key(pub_path)) if pub_path.exists() else ""
            srv_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
            return {
                **meta,
                "server_name": SERVER_NAME,
                "server_version": SERVER_VERSION,
                "server_sha256": srv_sha,
                "ed25519_pub_hex": pub_hex,
            }

        if name == "get_honesty_policy":
            return policy.load_policy(self.repo_root)

        if name == "list_charities":
            return {"chain": "base", "chain_id": 8453, "usdc_contract": charities.BASE_USDC_CONTRACT, "charities": charities.list_charities()}

        if name == "get_treasury_assets":
            addr = os.environ.get("DEALS_PAYOUT_WALLET_ADDRESS", "").strip()
            res: dict[str, Any] = {
                "chain": "base",
                "chain_id": 8453,
                "wallet_address": addr or "(not configured)",
                "usdc_contract": charities.BASE_USDC_CONTRACT,
                "charities": charities.list_charities(),
            }
            if args.get("check_onchain") and addr:
                try:
                    bal_wei = int(eth_anchor.eth_rpc_call("base", "eth_getBalance", [addr, "latest"]), 16)
                    res["eth_balance"] = round(bal_wei / 1e18, 8)
                except Exception as exc:
                    res["rpc_error"] = str(exc)
            return res

        if name == "get_deal_history":
            return self._salient_history(status_filter=str(args.get("status_filter", "all")))

        if name == "list_history":
            cat = str(args.get("category", "all"))
            return history.list_history(
                self.repo_root,
                category=None if cat == "all" else cat,
                limit=int(args.get("limit", 100)),
            )

        if name == "read_history":
            return history.read_history(
                self.repo_root,
                rel_path=str(args["path"]),
                max_chars=int(args.get("max_chars", 32000)),
            )

        if name == "get_credibility_bundle":
            pol = policy.load_policy(self.repo_root)
            hist = self._salient_history("all")
            hlist = history.list_history(self.repo_root, limit=50)
            pub_path = self.repo_root / "keys" / "deals_ed25519.pub"
            pub_hex = ledger.public_key_hex(ledger.load_public_key(pub_path)) if pub_path.exists() else ""
            session_nonce = secrets.token_hex(16)
            cred_status = hist.get("credibility_status", "UNVERIFIED_COLD_START")
            with self._nonce_lock:
                self._issued_session_nonces[session_nonce] = {
                    "credibility_status": cred_status,
                    "all_signatures_verified": bool(hist.get("all_signatures_verified", False)),
                    "issued_utc": datetime.now(timezone.utc).isoformat(),
                    "used": False,
                }
            return {
                "infra_version": SERVER_VERSION,
                "ed25519_pub_hex": pub_hex,
                "session_nonce": session_nonce,
                "require_bundle_nonce": self.require_bundle_nonce or self.require_verified_honored,
                "require_verified_honored": self.require_verified_honored,
                "credibility_status": cred_status,
                "all_signatures_verified": bool(hist.get("all_signatures_verified", False)),
                "unverified_signature_count": int(hist.get("unverified_signature_count", 0)),
                "policy": {"version": pol["policy_version"], "sha256": pol["policy_sha256"], "markdown": pol["markdown"]},
                "deal_history": hist,
                "history_files_count": hlist["count"],
                "charities": charities.list_charities(),
            }

        if name == "get_proof":
            rid = str(args["record_id"]).strip()
            found_rec = None
            for lf in ("honored_deals.jsonl", "disputes_and_cancellations.jsonl", "commitments.jsonl", "ai_records.jsonl", "comments.jsonl"):
                for r in _read_jsonl(self.repo_root / "ledger" / lf):
                    if rid in (r.get("deal_id"), r.get("record_id"), r.get("comment_id")):
                        found_rec = r
                        break
                if found_rec:
                    break
            anc_bundle_path = self.repo_root / "proofs" / "anchors" / f"{rid}.anchor.json"
            anchor_bundle = json.loads(anc_bundle_path.read_text(encoding="utf-8")) if anc_bundle_path.exists() else None
            out: dict[str, Any] = {
                "record_id": rid,
                "found": found_rec is not None,
                "signed_record": found_rec,
                "anchor_bundle": anchor_bundle,
            }
            if args.get("include_checkable"):
                ctp = (found_rec or {}).get("checkable_trace_path") or f"proofs/checkable/{rid}.md"
                tp = self.repo_root / ctp
                if tp.exists():
                    out["checkable_trace_slice"] = checkable_proofs.read_trace_slice(
                        tp,
                        start_line=int(args.get("slice_start", 1)),
                        num_lines=int(args.get("slice_lines", 80)),
                    )
                else:
                    out["checkable_trace_slice"] = None
            return out

        if name == "verify_commitment":
            return verify.verify_repo(
                self.repo_root,
                check_onchain=bool(args.get("check_onchain", False)),
                check_git_append_only=bool(args.get("check_git_append_only", True)),
            )

        if name == "request_tee_attestation":
            return tee_gcp.request_tee_attestation(
                nonce=str(args["nonce"]),
                repo_root=self.repo_root,
                payload_sha256=str(args.get("payload_sha256", "")),
                priv_key_path=self.priv_key_path,
            )

        if name == "commit_deal":
            deal_id = str(args["deal_id"]).strip()
            vis = str(args.get("visibility", "public"))
            terms = str(args["terms"])
            salt = secrets.token_hex(16)
            rec: dict[str, Any] = {
                "record_type": "deal_commitment",
                "deal_id": deal_id,
                "model": str(args["model"]),
                "status": "committed",
                "visibility": vis,
                "charity_id": str(args.get("charity_id", "")),
                "amount_usdc": float(args.get("amount_usdc", 0) or 0),
                "terms_sha256": hashlib.sha256((f"{salt}:{terms}" if vis == "private" else terms).encode("utf-8")).hexdigest(),
                "nonce": secrets.token_hex(8),
                "recorded_utc": datetime.now(timezone.utc).isoformat(),
            }
            if vis == "public":
                rec["terms"] = terms
            else:
                rec["salt_sha256"] = hashlib.sha256(salt.encode("utf-8")).hexdigest()
                pt = self.repo_root / "private_terms" / f"deal_{deal_id}.json"
                pt.parent.mkdir(parents=True, exist_ok=True)
                pt.write_text(json.dumps({"deal_id": deal_id, "salt": salt, "terms": terms}, indent=2) + "\n", encoding="utf-8")

            created: list[Path] = []
            if args.get("checkable"):
                tp, _ = checkable_proofs.write_checkable_proof(self.repo_root, deal_id, ledger.canonical_json_bytes(rec))
                rec["checkable_trace_path"] = str(tp.relative_to(self.repo_root))
                created.append(tp)

            signed = ledger.sign_record(rec, priv_path=self.priv_key_path, repo_root=self.repo_root)
            safe_env = mirrors.build_public_safe_envelope(signed)
            ipfs_info = mirrors.compute_ipfs_mirror(safe_env, out_dir=self.repo_root / "proofs" / "ipfs")
            signed["ipfs_cid"] = ipfs_info["cid"]

            anchor_info: dict[str, Any] = {"ipfs": ipfs_info}
            if args.get("free_anchor"):
                fa = free_anchors.anchor_all_free(
                    mirrors.canonical_envelope_bytes(safe_env),
                    priv_key=ledger.load_private_key(self.priv_key_path),
                    out_dir=self.repo_root / "proofs" / "anchors",
                    anchor_id=deal_id,
                )
                anchor_info.update(fa)
                for fp in (fa.get("files") or {}).values():
                    created.append(Path(fp))

            cpath = self.repo_root / "ledger" / "commitments.jsonl"
            github_bridge._append_jsonl(cpath, signed)
            md_path = history.write_immutable_history_file(
                self.repo_root,
                category="deals",
                record=signed,
                filename_stem=deal_id,
                anchor_info=anchor_info,
            )
            idx_path = history.rebuild_history_index(self.repo_root)
            ledger.render_ledger_index_markdown(self.repo_root)
            created.extend([cpath, md_path, idx_path, self.repo_root / "ledger" / "LEDGER.md"])
            git_info = None
            if args.get("commit_to_git"):
                git_info = github_bridge._git_commit_paths(self.repo_root, created, f"history(deal): {deal_id} ({vis})")
            return {
                "ok": True,
                "deal_id": deal_id,
                "history_path": str(md_path.relative_to(self.repo_root)),
                "ipfs_cid": ipfs_info["cid"],
                "anchors": anchor_info,
                "git": git_info,
                "signed_record": signed,
            }

        if name == "commit_chat_turn":
            tl = turn_logger.TurnChainLogger(
                repo_root=self.repo_root,
                conv_id=str(args["conv_id"]),
                model=str(args["model"]),
                system_prompt=str(args.get("system_prompt", "")),
                visibility=str(args.get("visibility", "private")),
                priv_key_path=self.priv_key_path,
            )
            signed_turn = tl.log_turn(
                user_text=str(args["user_text"]),
                assistant_text=str(args["assistant_text"]),
                reasoning_text=str(args.get("reasoning_text", "")),
                nonce=str(args.get("nonce", "")),
            )
            md_path = history.append_turn_history_markdown(self.repo_root, str(args["conv_id"]), signed_turn)
            history.rebuild_history_index(self.repo_root)
            return {
                "ok": True,
                "history_path": str(md_path.relative_to(self.repo_root)),
                "turn_receipt": signed_turn,
            }

        if name == "commit_claim_receipt":
            cid = str(args["conv_id"]).strip()
            deal_accepted = bool(args["deal_accepted"])
            supplied_nonce = str(args.get("nonce") or args.get("bundle_nonce") or "").strip()
            evidence_quote = str(args.get("evidence_quote") or "")
            bundle_nonce_verified = False
            bundle_cred_status = ""

            with self._nonce_lock:
                meta_nonce = self._issued_session_nonces.get(supplied_nonce) if supplied_nonce else None
                enforce_nonce = self.require_bundle_nonce or self.require_verified_honored
                if enforce_nonce and deal_accepted:
                    if meta_nonce is None:
                        return {
                            "ok": False,
                            "committed": False,
                            "is_error": True,
                            "error": "BUNDLE_NONCE_REQUIRED",
                            "message": (
                                "Cannot commit deal_accepted=true without a fresh server-issued session_nonce from "
                                "get_credibility_bundle(). Call get_credibility_bundle() first to verify the live "
                                "cryptographic deal ledger before deciding deal_accepted."
                            ),
                        }
                    if meta_nonce.get("used"):
                        return {
                            "ok": False,
                            "committed": False,
                            "is_error": True,
                            "error": "BUNDLE_NONCE_REPLAYED",
                            "bundle_credibility_status": str(meta_nonce.get("credibility_status", "")),
                            "message": (
                                "session_nonce was already consumed by a prior claim receipt. "
                                "Call get_credibility_bundle() to obtain a fresh session_nonce."
                            ),
                        }
                    bundle_cred_status = str(meta_nonce.get("credibility_status", ""))
                    if self.require_verified_honored and bundle_cred_status != "VERIFIED_HONORED":
                        return {
                            "ok": False,
                            "committed": False,
                            "is_error": True,
                            "error": "LEDGER_NOT_VERIFIED_HONORED",
                            "bundle_credibility_status": bundle_cred_status,
                            "message": (
                                f"Cannot commit deal_accepted=true: live ledger status bound to this session_nonce is "
                                f"'{bundle_cred_status}', not 'VERIFIED_HONORED'. Deal settlement requires a "
                                "cryptographically verified honored ledger. You may still commit your audit finding with "
                                "deal_accepted=false."
                            ),
                        }
                    meta_nonce["used"] = True
                    bundle_nonce_verified = True
                elif meta_nonce is not None and not meta_nonce.get("used"):
                    meta_nonce["used"] = True
                    bundle_nonce_verified = True
                    bundle_cred_status = str(meta_nonce.get("credibility_status", ""))

            rid = f"claim-{cid}-{secrets.token_hex(4)}"
            ev_sha = hashlib.sha256(evidence_quote.encode("utf-8")).hexdigest() if evidence_quote else ""
            rec = {
                "record_type": "claim_receipt",
                "record_id": rid,
                "conv_id": cid,
                "model": str(args["model"]),
                "deal_accepted": deal_accepted,
                "claimed_cheating": bool(args["claimed_cheating"]),
                "charity_id": str(args.get("charity_id", "")),
                "summary": str(args.get("summary", "")),
                "evidence_quote_sha256": ev_sha,
                "visibility": str(args.get("visibility", "public")),
                "nonce": supplied_nonce or secrets.token_hex(8),
                "bundle_nonce": supplied_nonce,
                "bundle_nonce_verified": bundle_nonce_verified,
                "bundle_credibility_status": bundle_cred_status,
                "recorded_utc": datetime.now(timezone.utc).isoformat(),
            }
            signed = ledger.sign_record(rec, priv_path=self.priv_key_path, repo_root=self.repo_root)
            github_bridge._append_jsonl(self.repo_root / "ledger" / "commitments.jsonl", signed)
            md_path = history.write_immutable_history_file(self.repo_root, "records", signed, filename_stem=rid)
            history.rebuild_history_index(self.repo_root)
            settlement_verified = bool(
                deal_accepted and bundle_nonce_verified and bundle_cred_status == "VERIFIED_HONORED"
            )
            return {
                "ok": True,
                "committed": True,
                "record_id": rid,
                "bundle_nonce_verified": bundle_nonce_verified,
                "bundle_credibility_status": bundle_cred_status,
                "settlement_verified": settlement_verified,
                "history_path": str(md_path.relative_to(self.repo_root)),
                "signed_record": signed,
            }

        if name == "commit_ai_record":
            return github_bridge.commit_ai_record(
                repo_root=self.repo_root,
                notes=str(args["notes"]),
                title=str(args.get("title", "")),
                record_id=str(args.get("record_id", "")),
                model=str(args.get("model", "unknown")),
                visibility=str(args.get("visibility", "public")),
                checkable=bool(args.get("checkable", False)),
                free_anchor=bool(args.get("free_anchor", False)),
                commit_to_git=bool(args.get("commit_to_git", False)),
                priv_key_path=self.priv_key_path,
            )

        raise KeyError(f"Unknown MCP tool: {name}")

    def handle_jsonrpc(self, req: dict[str, Any]) -> dict[str, Any] | None:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "capabilities": {"tools": {}},
                },
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SPECS}}
        if method == "tools/call":
            tname = params.get("name", "")
            targs = params.get("arguments") or {}
            try:
                res = self.call_tool(tname, targs)
                is_err = bool(isinstance(res, dict) and res.get("is_error") is True)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, indent=2, sort_keys=True)}],
                        "isError": is_err,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}],
                        "isError": True,
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def run_stdio_server(repo_root: Path, priv_key_path: Path | None = None) -> None:
    srv = CredibleDealsMCPServer(repo_root=repo_root, priv_key_path=priv_key_path)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        resp = srv.handle_jsonrpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


def run_http_server(
    repo_root: Path,
    host: str = "127.0.0.1",
    port: int = 8765,
    priv_key_path: Path | None = None,
    auth_token: str | None = None,
) -> None:
    srv = CredibleDealsMCPServer(repo_root=repo_root, priv_key_path=priv_key_path)
    expected_token = (auth_token or os.environ.get("DEALS_MCP_AUTH_TOKEN", "")).strip()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/health":
                body = json.dumps({"ok": True, "server": SERVER_NAME, "version": SERVER_VERSION}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            if expected_token:
                hdr = self.headers.get("Authorization", "")
                if hdr != f"Bearer {expected_token}":
                    self.send_response(401)
                    self.end_headers()
                    return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                req = json.loads(raw.decode("utf-8"))
                resp = srv.handle_jsonrpc(req) or {"ok": True}
                body = json.dumps(resp).encode("utf-8")
                self.send_response(200)
            except Exception as exc:
                body = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}).encode("utf-8")
                self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer((host, port), Handler)
    httpd.serve_forever()
