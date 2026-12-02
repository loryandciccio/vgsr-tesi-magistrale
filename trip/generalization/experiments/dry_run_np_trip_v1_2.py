"""Offline dry run of the draft NATURAL PLAN Trip v1.2 protocol (no model, no network).

Runs the draft, frozen in memory only, with the deterministic stand-ins of
``kernel_v1_offline.py`` (oracle, faulty, faulty_gold_repair) and prints the calls, the
replay check and the delivered successes per variant, condition and arm. It measures
calls and checks that every condition runs; the stand-ins choose mechanically, so the
successes are not a result. Rows of a condition a variant does not run are listed by
``certificate_table`` with success 0.

Usage (from ``generalization/``): python3 -B experiments/dry_run_np_trip_v1_2.py oracle faulty faulty_gold_repair
"""
from collections import Counter
import json
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))
sys.path.insert(0, str(GEN / 'experiments'))

from gplan import experiment as X, preregistration as prereg  # noqa: E402
from kernel_v1_offline import factory  # noqa: E402

DRAFT = GEN / 'protocols/kernel_v1/protocol_live_np_trip_v1_2.json'


def main(conditions):
    protocol = prereg.freeze(json.loads(DRAFT.read_text()))   # in memory only
    for cond in conditions:
        results, ledger = X.run_preregistered(protocol, factory(cond), live=False)
        rows = X.certificate_table(results)
        success = Counter()
        for r in rows:
            success[(r['variant'], r['condition'], r['arm'])] += r['success']
        print(cond, 'calls', len(ledger.entries), 'replay', X.replay_check(protocol, results, ledger, live=False))
        for k in sorted(success):
            print('  ', ' / '.join(k), success[k])


if __name__ == '__main__':
    main(sys.argv[1:] or ['oracle', 'faulty', 'faulty_gold_repair'])
