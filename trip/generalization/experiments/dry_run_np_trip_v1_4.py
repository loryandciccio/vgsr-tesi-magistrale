"""Offline dry run of the draft NATURAL PLAN Trip v1.4 protocol (no model, no network).

Runs the draft, frozen in memory only, through ``run_preregistered`` as in
``dry_run_np_trip_v1_2.py``, with the deterministic stand-ins of ``kernel_v1_offline.py``
(oracle, faulty, faulty_gold_repair) and the random repair stand-in of
``dry_run_np_trip_repair_moves.py`` (``random``: oracle extraction, greedy construction, a random
admissible city in repair). Prints, per stand-in, the calls per variant, the largest number of
calls of one episode per variant, the replay check, the delivered successes per variant,
condition and arm, and the swaps and escalations read from the R4/R5 traces. The stand-ins
choose mechanically, so the successes are not a result.

Usage (from ``generalization/``):
    python3 -B experiments/dry_run_np_trip_v1_4.py oracle faulty faulty_gold_repair random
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
from dry_run_np_trip_repair_moves import random_repair_model  # noqa: E402

DRAFT = GEN / 'protocols/kernel_v1/protocol_live_np_trip_v1_4.json'
SEED = 'np_trip_v1_4_dry_run'


def stand_in(name):
    if name == 'random':
        return lambda inst, phase: random_repair_model(inst, phase, SEED)
    return factory(name)


def trace_counts(results):
    out = Counter()
    for key, campaign in results.items():
        variant = key.split('/')[0]
        for ep in campaign['episodes']:
            for cond, rec in (ep.get('conditions') or {}).items():
                for arm, r in (rec.get('repair') or {}).items():
                    k = f'{variant} / {cond} / {arm}'
                    for t in r.get('trace') or []:
                        for s in t.get('swaps', ()):
                            out[(k, 'swap_applied' if s.get('applied') else 'swap_skipped')] += 1
                        out[(k, 'escalations')] += bool(t.get('escalated'))
                        out[(k, 'unchanged')] += bool(t.get('unchanged'))
                        out[(k, 'trials')] += 'accepted' in t
    return out


def main(names):
    protocol = prereg.freeze(X.seal_protocol(json.loads(DRAFT.read_text())))   # in memory only
    for name in names:
        results, ledger = X.run_preregistered(protocol, stand_in(name), live=False)
        per_variant, per_episode = Counter(), Counter()
        for e in ledger.entries:
            phase = e['phase'] if isinstance(e, dict) else e.phase
            variant, _, inst = phase.split(':')[:3]   # '<variant>:instance:<id>:...'
            per_variant[variant] += 1
            per_episode[(variant, inst)] += 1
        worst = Counter()
        for (variant, _), n in per_episode.items():
            worst[variant] = max(worst[variant], n)
        success = Counter()
        for r in X.certificate_table(results):
            success[(r['variant'], r['condition'], r['arm'])] += r['success']
        print(name, 'calls', len(ledger.entries), 'replay', X.replay_check(protocol, results, ledger, live=False))
        print('   calls per variant', dict(per_variant), 'max per episode', dict(worst))
        for k in sorted(success):
            print('  ', ' / '.join(k), success[k])
        counts = trace_counts(results)
        for k in sorted({k for k, _ in counts}):
            print('   trace', k, {m: counts[(k, m)] for m in
                                   ('trials', 'unchanged', 'swap_applied', 'swap_skipped', 'escalations')})
        sys.stdout.flush()


if __name__ == '__main__':
    main(sys.argv[1:] or ['oracle', 'faulty', 'faulty_gold_repair', 'random'])
