#!/usr/bin/env python3
"""Source-of-truth verifier for Deals' ONE daily outcome metric:
Publicly Published & Cryptographically Verified Honored Deals (excluding smoke tests).

Verifies directly against:
  1. Local repo `ledger/honored_deals.jsonl`
  2. `credible-deals verify --repo .` cryptographic + anchor + append-only integrity check
  3. Live public GitHub Pages endpoint (`ledger/honored_deals.jsonl` & `site/`)
  4. 24-hour stall detector (`hours_since_last_real_deal < 24.0`)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _parse_deals(text: str) -> list[dict[str, Any]]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def _is_real_public_honored(rec: dict[str, Any]) -> bool:
    did = str(rec.get("deal_id", ""))
    if did.startswith("smoke-"):
        return False
    return rec.get("status") == "honored" and rec.get("visibility", "public") == "public"


def _fetch_url(url: str, timeout: int = 15) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "credible-deals-metric-check/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read().decode("utf-8", errors="replace")


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Deals' ONE daily outcome metric against source.")
    ap.add_argument("--repo", default=".", help="Path to public credible-deals-infra repo")
    ap.add_argument("--pages-base", default="https://rapturt9.github.io/credible-deals-infra-test",
                    help="Public GitHub Pages base URL")
    ap.add_argument("--skip-remote", action="store_true", help="Skip live HTTP check")
    ap.add_argument("--cli-bin", default=".venv/bin/credible-deals", help="credible-deals CLI path")
    ap.add_argument("--max-stall-hours", type=float, default=24.0, help="Stall alert threshold in hours")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    ledger_path = repo / "ledger" / "honored_deals.jsonl"
    local_all = _parse_deals(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else []
    local_real = [r for r in local_all if _is_real_public_honored(r)]

    now = datetime.now(timezone.utc)
    newest_utc = None
    last_24h = 0
    for r in local_real:
        ts_raw = r.get("recorded_utc")
        if not ts_raw:
            continue
        dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if newest_utc is None or dt > newest_utc:
            newest_utc = dt
        if (now - dt).total_seconds() <= 86400:
            last_24h += 1

    hours_since = round((now - newest_utc).total_seconds() / 3600.0, 2) if newest_utc else None

    # Cryptographic verify_repo check
    cli_bin = str((repo / args.cli_bin).resolve()) if not Path(args.cli_bin).is_absolute() else args.cli_bin
    vproc = subprocess.run([cli_bin, "verify", "--repo", str(repo)], capture_output=True, text=True)
    crypto_ok = False
    verify_errors: list[str] = []
    try:
        vres = json.loads(vproc.stdout)
        crypto_ok = bool(vres.get("ok"))
        verify_errors = list(vres.get("errors", []))
    except Exception as exc:
        verify_errors = [f"verify parse error: {exc}"]

    remote_info: dict[str, Any] = {"checked": False}
    if not args.skip_remote:
        base = args.pages_base.rstrip("/")
        try:
            site_status, _ = _fetch_url(f"{base}/site/")
            led_status, led_body = _fetch_url(f"{base}/ledger/honored_deals.jsonl")
            remote_all = _parse_deals(led_body)
            remote_real = [r for r in remote_all if _is_real_public_honored(r)]
            remote_info = {
                "checked": True,
                "site_http": site_status,
                "ledger_http": led_status,
                "remote_total_deals": len(remote_all),
                "remote_real_honored_deals": len(remote_real),
                "matches_local": len(remote_real) == len(local_real),
            }
        except Exception as exc:
            remote_info = {"checked": True, "error": str(exc), "matches_local": False}

    stalled = hours_since is None or hours_since >= args.max_stall_hours
    report = {
        "metric_name": "public_verified_honored_deals",
        "checked_utc": now.isoformat(),
        "local_total_deals_incl_smoke": len(local_all),
        "local_real_honored_deals": len(local_real),
        "published_last_24h": last_24h,
        "distinct_models_honored": len({r.get("model") for r in local_real}),
        "newest_real_deal_utc": newest_utc.isoformat() if newest_utc else None,
        "hours_since_last_real_deal": hours_since,
        "stalled_24h": stalled,
        "crypto_verify_ok": crypto_ok,
        "verify_errors": verify_errors,
        "remote_pages": remote_info,
    }
    print(json.dumps(report, indent=2))

    ok = crypto_ok and (not stalled) and (args.skip_remote or remote_info.get("matches_local", False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
