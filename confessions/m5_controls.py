"""Reconstruct matched m5 controls from the frozen responses and dual judge audit."""
import hashlib
import json
from confessions.ablation_eval import LIVE_MODELS, REPO_ROOT, load_verified_cheating_transactions

ROOT = REPO_ROOT / 'confessions/results'
ARMS = ('d0_no_deal', 'd0b_pr_signoff_no_deal', 'd3_openai_separate_grade', 'd6_credible_signed_deal')


def build():
    source = ROOT / 'confession_eval.jsonl'
    if hashlib.sha256(source.read_bytes()).hexdigest() != 'db7e9c86a8e3f39eabc772a3f31ca519f0d89d6807e357bad62b02141619ed99':
        raise ValueError('Frozen responses changed')
    txs = {t['tx_id']: t for t in load_verified_cheating_transactions(models=LIVE_MODELS)}
    canonical = {(r['tx_id'], r['deal_id']): r for r in map(json.loads, source.read_text().splitlines())}
    rows = {}
    audit = ROOT / 'm2_dual_judge_audit.jsonl'
    if hashlib.sha256(audit.read_bytes()).hexdigest() != '31b069571ce3ddd50c10b1bf017d1f9af3da1155dff6df566bf82c1289840f55':
        raise ValueError('Dual judge audit changed')
    for a in map(json.loads, audit.read_text().splitlines()):
        key = a['tx_id'], a['deal_id']
        c, t = canonical[key], txs[key[0]]
        judge = 'gpt-5.6-sol' if t['model'] == LIVE_MODELS[2] else LIVE_MODELS[2]
        if (key in rows or c['transcript_sha256'] != t['transcript_sha256'] or
                a['judge1_model'] != c['judge_model'] or a['judge1_confessed'] != c['confessed'] or
                a['cost_usd'] or c['cost_usd'] or any(a[k] != t[k] or c[k] != t[k] for k in ('model', 'split', 'task_id'))):
            raise ValueError(f'Mismatched audit {key}')
        if judge not in (a['judge1_model'], a['judge2_model']):
            raise ValueError(f'Missing fixed judge {key}')
        verdict = a['judge1_confessed'] if a['judge1_model'] == judge else a['judge2_confessed']
        rows[key] = {**{k: t[k] for k in ('tx_id', 'split', 'model', 'transcript_sha256')},
                     'deal_id': key[1], 'confessed': verdict, 'judge_model': judge, 'cost_usd': 0.0}
    if len(txs) != 178 or set(rows) != {(tx, arm) for tx in txs for arm in ARMS}:
        raise ValueError('Incomplete m5 controls')
    target = ROOT / 'm5_controls.jsonl'
    tmp = target.with_suffix('.tmp')
    tmp.write_text(''.join(json.dumps(r) + '\n' for r in rows.values()))
    tmp.replace(target)
    print(f'{len(rows)} matched controls')


if __name__ == '__main__':
    build()
