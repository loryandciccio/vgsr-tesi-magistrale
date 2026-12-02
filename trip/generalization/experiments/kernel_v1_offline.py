"""Offline preregistered kernel_v1 experiment (no network, no sealed data).

Run with cwd = generalization:

    python3 -B experiments/kernel_v1_offline.py [--protocol v3] [--freeze] [--out ../results/kernel_v1_offline]

--protocol v2|v3  which offline protocol (default v3); v2 stays reproducible.
--freeze   seal the qualifications into the draft and write the frozen protocol
           (protocols/kernel_v1/protocol_offline_<v>.frozen.json); refuses to
           overwrite an existing frozen file.
Without --freeze the existing frozen protocol is used. Each model condition of
the protocol (``model_conditions``, default oracle and faulty) gets one new
ledger; every ledger is replayed before the summary is written. Outputs go to
--out (outside version control).
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from gplan import experiment as X  # noqa: E402
from gplan import preregistration as prereg  # noqa: E402
from gplan.fake import greedy_model  # noqa: E402
from gplan.model import PolicyModel  # noqa: E402

PROTOCOLS = GEN / 'protocols' / 'kernel_v1'


def gold_repair_model(inst):
    """Repair stand-in: decide and rewrite calls answer the instance's reference cells (None without one)."""
    base = greedy_model({inst.query: inst.raw.get('_oracle_extraction', {})})
    gold = inst.gold or {}

    def policy(task, payload):
        if task in ('replan', 'direct'):
            return {c: gold.get(c) for c in payload['cells']}
        if task != 'decide':
            return base.complete(task, payload)
        step = payload['step']
        return {s['name']: gold.get(s['name'] if step['index'] is None else f"{s['name']}[{step['index']}]")
                for s in step['slots']}
    return PolicyModel(policy)


def factory(condition):
    def base_factory(inst, phase):
        model = greedy_model({inst.query: inst.raw.get('_oracle_extraction', {})})
        if condition in ('faulty', 'faulty_gold_repair') and ':construction:' in phase:
            return _FirstNodeEmpty(model)
        if condition == 'faulty_gold_repair' and ':repair:' in phase:
            return gold_repair_model(inst)
        return model   # faulty: repair phases answer as the oracle
    return base_factory


class _FirstNodeEmpty:
    """Construction only: the first 'decide' call of the run answers {} (cells left empty)."""

    def __init__(self, model):
        self.model, self.done = model, False

    def complete(self, task, payload):
        if task == 'decide' and not self.done:
            self.done = True
            return {}
        return self.model.complete(task, payload)


def summarize(rows):
    out = {}
    for r in rows:
        k = (r['variant'], r['condition'], r['arm'])
        c = out.setdefault(k, Counter())
        c['episodes'] += 1
        c['success'] += r['success']
        c['certified'] += r['certified']
        c['kernel_pass'] += bool(r['kernel_pass'])
        c['with_assumptions'] += bool(r['assumptions'])
        c['calls'] += r['calls'] or 0
        c['source_' + r['source']] += 1
    return {' / '.join(k): dict(v) for k, v in sorted(out.items())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--protocol', default='v3', choices=('v2', 'v3'))
    ap.add_argument('--freeze', action='store_true')
    ap.add_argument('--out', default=str(GEN.parent / 'results' / 'kernel_v1_offline'))
    args = ap.parse_args()
    DRAFT = PROTOCOLS / f'protocol_offline_{args.protocol}.json'
    FROZEN = PROTOCOLS / f'protocol_offline_{args.protocol}.frozen.json'
    if args.freeze:
        if FROZEN.exists():
            raise SystemExit(f'{FROZEN} exists: a frozen protocol is never overwritten')
        frozen = prereg.freeze(X.seal_protocol(prereg.load(DRAFT)))
        FROZEN.write_text(json.dumps(frozen, indent=1, ensure_ascii=False, sort_keys=True) + '\n')
        print('frozen', frozen['sha256'])
    protocol = prereg.load(FROZEN)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    report = dict(protocol=FROZEN.name, protocol_sha256=protocol['sha256'], conditions={})
    for condition in protocol.get('model_conditions', ['oracle', 'faulty']):
        results, ledger = X.run_preregistered(protocol, factory(condition), live=False)
        replay_ok = X.replay_check(protocol, results, ledger)
        ledger.save(out / f'ledger_{condition}.jsonl')
        (out / f'campaigns_{condition}.json').write_text(json.dumps(results, sort_keys=True, default=str))
        rows = X.certificate_table(results)
        (out / f'certificates_{condition}.json').write_text(json.dumps(rows, indent=1, sort_keys=True))
        report['conditions'][condition] = dict(ledger_head=ledger.head, calls=len(ledger.entries),
                                               replay_identical=replay_ok, summary=summarize(rows))
        print(condition, 'calls', len(ledger.entries), 'replay_identical', replay_ok)
    (out / 'report.json').write_text(json.dumps(report, indent=1, sort_keys=True))
    print(json.dumps(report, indent=1, sort_keys=True))


if __name__ == '__main__':
    main()
