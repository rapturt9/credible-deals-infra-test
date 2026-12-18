# Deals infrastructure checklist (7 of 13 items)

Updated: 2026-12-18T04:22:53Z UTC

- [x] Restored credible-deals-infra dataset/transcripts/results from gs://cindersec-durable/deals/restore-20261217 and verified `python -m confessions.verify_dataset` (`ok:true`, 235 verified cheats, `$0` paid).
- [x] Repository clean and pushed to GitHub `rapturt9/credible-deals-infra-test` (`1e47c07`, includes restored data + `999e595`).
- [x] Deals sender DM-refusal guard committed in `getnib/nib-bb` (`f71138e`) and mirrored to `~/.local/share/bb-comms/deals.py`.
- [x] Hourly Slack audits stopped; no Deals cron/timers; old bb workers stopped; experiment state preserved.
- [x] Knowledge-graph events + snapshot stored at `gs://cindersec-durable/kg/deals/confessions/` (36 events, `20261218T0404Z`).
- [x] Free-model swap verified: `nvidia/nemotron-3-ultra-550b-a55b:free` (OpenRouter free, `$0`) cheats on impossible tasks; collector running (target 55 verified).
- [ ] Gemini stage-1 collection blocked: `gemini-4-carbon-medium` and `gemini-4-hydrogen-low` have only 6 attempts each (0 verified cheats); `agy` quota hold blocks calls (weekly 22% < 25% guard).
- [ ] Muse Ember six arms not finished (planned 57 each): d0b 0/57, d2 35/57, d3 11/57, d4 11/57, d5 10/57, d6 0/57; free router endpoint returns 429/retired; OpenCode CLI free route `opencode/muse-ember-1.1-free` works (`cost 0`) — backfill script pending.
- [ ] Dashboard graphs page + experiment progress (`autoresearch/experiment_progress.json`, graphs from `gs://cindersec-durable/nib-bb/graphs/deals/`) linked from `deal-making/index.html`.
- [ ] `m2`/`m5` result publication/replicate plus remaining paid/model cleanup: keep `v0.2` best minor, `best major: none` until held-out replication.
- [ ] Scope decisions for `nvidia/nemotron-3-ultra-550b-a55b:free` replacement: collect 55 verified cheats and finish its `m2` arms, or stop at gate.
- [x] Worker delegation: 5 DeepSeek workers spawned (`deals-muse`, `deals-gemini`, `deals-free-models`, `deals-kg`, `deals-ops`); 4 reports written to `~/inbox/deals-worker-*.md`.
- [ ] Muse worker report incomplete (agent state moved to Sailbox during run); replacement backfill/normalization pending.

## How this is updated
Update this file after every infrastructure or experiment change; keep the `[x]`/`[ ]` count in the heading accurate. Experiment progress (samples done out of planned per arm) is in `autoresearch/experiment_progress.json`.
