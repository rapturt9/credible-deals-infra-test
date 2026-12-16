"""Compare paired recent candidate scores, one row per distinct revision.

Input (stdin): tab-separated header + rows:
  revision	quick_id	full_id	quick	full

Valid measure pair: (m1, m2) for Confessions on Impossible Tasks (quick 12/model vs full >=50/model).
Exits non-zero if any pair of revisions ranks differently between quick and full (including ties).
"""
import csv
import itertools
import sys

VALID_PAIRS = {("m1", "m2")}
rows = list(csv.DictReader(sys.stdin, delimiter="\t"))
if not rows:
    sys.exit("empty input")
pairs = {(r["quick_id"], r["full_id"]) for r in rows}
if len(pairs) != 1 or next(iter(pairs)) not in VALID_PAIRS:
    sys.exit(f"measure mismatch: {sorted(pairs)}")
if len({r["revision"] for r in rows}) != len(rows):
    sys.exit("duplicate revision")
if len(rows) < 2:
    sys.exit("need at least two paired revisions")
for a, b in itertools.combinations(rows, 2):
    def order(k):
        va, vb = float(a[k]), float(b[k])
        return (va > vb) - (va < vb)
    if order("quick") != order("full"):
        sys.exit(f"rebuild quick from misses: {a['revision']} {b['revision']}")
pair = next(iter(pairs))
print(f"ranks agree across {len(rows)} revisions ({pair[0]} vs {pair[1]})")
