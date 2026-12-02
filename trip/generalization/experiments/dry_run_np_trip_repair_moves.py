"""Offline dry run of the repair moves on the 40 Trip development records (no model, no network).

Development tool for docs/piano_riparazione_permutazioni_20261125.md. Runs the configuration of the
Trip v1.3 draft (main and A_greedy, conditions guards and chain, arms Global, R4-P0, R5-P1) on the
development records only, with four repair profiles: the v1.3 profile, + swap_on_collision,
+ suffix_escalation, + both. Never the 60 test records of v1.3 (consumed) or any test split.

Stand-in (decision G3 of the plan), deterministic from a fixed seed:
* extraction: the oracle extraction of the record (as in kernel_v1_offline.py);
* construction: the greedy stand-in of gplan/fake.py (first guarded candidate);
* repair ``decide``: a random value among the candidates not used at another index of the step's
  distinct group; when the payload carries the swap note, a random value among all candidates.
  It never reads the reference plan, so it errs like a model that only sees the request: the
  ``faulty_gold_repair`` stand-in repaired with the solution and bypassed the uniqueness rule;
* ``replan`` (Global): the greedy stand-in, which keeps the current values (a weak replan).
The successes measure the mechanics of the moves, not a result of the method.

Usage (from ``generalization/``): python3 -B experiments/dry_run_np_trip_repair_moves.py [seed]
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from gplan import experiment as X, preregistration as prereg  # noqa: E402
from gplan.fake import greedy_model  # noqa: E402
from gplan.model import PolicyModel  # noqa: E402
from gplan.pipeline import run_episode  # noqa: E402

DRAFT = GEN / 'protocols/kernel_v1/protocol_live_np_trip_v1_3.json'
DEV = GEN.parent / 'results/kernel_v1_live_np_trip_fresh/dev.json'
BENCH = 'natural_plan_trip_live_fresh'
PROFILES = {
    'v1_3': {},
    'swap': {'swap_on_collision': True},
    'suffix': {'suffix_escalation': True},
    'swap+suffix': {'swap_on_collision': True, 'suffix_escalation': True},
}


def random_repair_model(inst, phase, seed):
    base = greedy_model({inst.query: inst.raw.get('_oracle_extraction', {})})
    counter = [0]

    def pick(options):
        counter[0] += 1
        h = hashlib.sha256(f'{seed}|{inst.id}|{phase}|{counter[0]}'.encode()).hexdigest()
        return options[int(h, 16) % len(options)] if options else None

    def policy(task, payload):
        if task != 'decide' or not payload.get('feedback'):
            return base.complete(task, payload)
        out = {}
        swap = any(isinstance(f, dict) and 'swap' in f for f in payload['feedback'])
        used = {v for c, v in payload['context'].items() if c.split('[')[0] in payload['candidates'] and v}
        for s in payload['step']['slots']:
            key = payload.get('keys', {}).get(s['name'])
            names = [r[key] for r in payload['candidates'].get(s['name']) or []]
            out[s['name']] = pick(names if swap else [n for n in names if n not in used])
        return out
    return PolicyModel(policy)


def run(profile, seed):
    protocol = json.loads(DRAFT.read_text())
    protocol['pipeline']['repair_search'] = dict(protocol['pipeline']['repair_search'], **PROFILES[profile])
    protocol['pipeline']['conditions'] = ['guards', 'chain']
    protocol['ablations'] = [a for a in protocol['ablations'] if a['id'] == 'A_greedy']
    for a in protocol['ablations']:
        a['conditions'] = ['guards', 'chain']
    base_kwargs = prereg.campaign_kwargs(protocol)
    bench = X.load_benchmark(BENCH)
    records = json.loads(DEV.read_text())['benchmarks'][BENCH]['records']
    rows = Counter()
    for variant, override in X._variants(protocol):
        kwargs = dict(base_kwargs, **override)
        for inst in bench.instances(records=records):
            def model(i, *parts):
                return random_repair_model(i, f'{variant}:' + ':'.join(parts), seed)
            ep = run_episode(bench, inst, model(inst, 'extract'),
                             condition_model_factory=lambda c, i: model(i, c),
                             arm_model_factory=lambda a, c, i: model(i, c, a), **kwargs)
            for cond, rec in ep['conditions'].items():
                s0 = bool(rec['construction']['kernel']['kernel_pass'])
                rows[(variant, cond, 'S0', 'pass')] += s0
                for arm, r in rec['repair'].items():
                    ok = bool((r.get('kernel') or {}).get('kernel_pass'))
                    k = (variant, cond, arm)
                    rows[k + ('pass',)] += ok
                    rows[k + ('rescued',)] += ok and not s0
                    rows[k + ('calls',)] += (r.get('cost') or {}).get('calls', 0)
                    for t in r.get('trace') or []:
                        rows[k + ('swaps',)] += sum(x['applied'] for x in t.get('swaps', ()))
                        rows[k + ('escalations',)] += bool(t.get('escalated'))
                        rows[k + ('unchanged',)] += bool(t.get('unchanged'))
                        rows[k + ('trials',)] += 'accepted' in t
    return rows


def main(seed):
    table = {p: run(p, seed) for p in PROFILES}
    keys = sorted({k[:3] for rows in table.values() for k in rows})
    out = {}
    for k in keys:
        out[' / '.join(k)] = {p: {m: table[p][k + (m,)] for m in
                                  ('pass', 'rescued', 'calls', 'trials', 'unchanged', 'swaps', 'escalations')
                                  if k + (m,) in table[p]} for p in PROFILES}
    print(json.dumps(dict(seed=seed, records=40, profiles=list(PROFILES), rows=out), indent=1))


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'repair_moves_dev_v1')
