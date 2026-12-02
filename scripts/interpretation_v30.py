"""LLM query interpretation v3.0: offline freeze and label agreement; separately authorized live run.

freeze     write the frozen one-call-per-row manifest (0 API calls)
run        live, under scripts/with_lab_keychain.py qwen, with the manifest SHA-256; no retry
agreement  offline comparison of the replayed specifications with the CSV labels and with the
           rule interpreter v0.7. Train only by default; --allow-validation-audit is for an audit
           after the method is frozen, never for tuning.
"""
import argparse
import ast
import csv
import json
from pathlib import Path

from autonomous_llm_planning import rq0_v13 as v13
from autonomous_llm_planning.adapters.travelplanner import interpretation_llm as il
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive

HOUSE = {'pets': 'pets', 'smoking': 'smoking', 'parties': 'parties', 'visitors': 'visitors',
         'children under 10': 'children_under_10'}
ROOM = {'entire room': ('entire', 'requested'), 'private room': ('private', 'requested'),
        'shared room': ('shared', 'requested'), 'not shared room': ('shared', 'forbid')}
TRANSPORT = {'no flight': 'avoid_flying', 'no self-driving': 'avoid_self_driving'}


def labelled(row):
    local = ast.literal_eval(row['local_constraint'])
    dates = ast.literal_eval(row['date'])
    wanted = set()
    if local.get('house rule'):
        wanted.add(('house_permission', HOUSE[local['house rule']], 'requested'))
    if local.get('room type'):
        value, polarity = ROOM[local['room type']]; wanted.add(('room', value, polarity))
    if local.get('transportation'):
        wanted.add(('transport', TRANSPORT[local['transportation']], 'requested'))
    if local.get('cuisine'):
        wanted.add(('cuisine', tuple(sorted(local['cuisine'])), 'requested'))
    single = int(row['visiting_city_number']) == 1
    return dict(origin=row['org'], destinations=[row['dest']] if single else [], region=None if single else row['dest'],
                city_count=int(row['visiting_city_number']), days=int(row['days']), dates=[dates[0], dates[-1]],
                party=int(row['people_number']), budget_usd=str(int(row['budget'])), constraints=wanted)


def extracted(spec):
    got = {(r['kind'], tuple(sorted(r['value'])) if isinstance(r['value'], list) else r['value'], r['polarity'])
           for r in spec['requirements']}
    return dict({k: spec[k] for k in ('origin', 'destinations', 'region', 'city_count', 'days', 'dates', 'party',
                                       'budget_usd')}, constraints=got)


def agreement(split, root=None):
    path, _ = il.DATASETS[split]
    rows = list(csv.DictReader(open(il.ROOT/path, encoding='utf-8-sig')))
    out = []
    base = Path(root or il.ROOT/il.ROOT_RELATIVE)/split
    for directory in sorted(base.glob('row_*')):
        index = int(directory.name[4:])
        if not (directory/'response.json').exists():
            out.append(dict(row=index, status='no_response')); continue
        loaded = il.load(split, index, root)
        spec, label = loaded['spec'], labelled(rows[index])
        got = extracted(spec)
        wrong = sorted(k for k in label if got[k] != label[k])
        try:
            rule = v13.interpret_benchmark(rows[index]['query'])
            rule_status = rule['status']
        except ValueError:
            rule_status = 'policy_error'
        out.append(dict(row=index, days=label['days'], spec_status=spec['status'], policy_error=loaded['policy_error'],
                        unknowns=sorted({u['kind'] for u in spec['unknowns']}), label_mismatch=wrong,
                        exact=spec['status'] == 'complete' and not wrong, rule_interpreter_status=rule_status,
                        missing_constraints=sorted(map(str, label['constraints']-got['constraints'])),
                        extra_constraints=sorted(map(str, got['constraints']-label['constraints']))))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('freeze'); p.add_argument('--split', choices=tuple(il.DATASETS), required=True)
    p.add_argument('--rows', required=True, help='comma-separated zero-based rows, or all'); p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('run'); p.add_argument('--manifest', type=Path, required=True); p.add_argument('--authorize-manifest-sha256', required=True)
    p = sub.add_parser('agreement'); p.add_argument('--split', choices=tuple(il.DATASETS), default='train')
    p.add_argument('--allow-validation-audit', action='store_true'); p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        if args.rows == 'all':
            path, _ = il.DATASETS[args.split]
            rows = list(range(sum(1 for _ in csv.DictReader(open(il.ROOT/path, encoding='utf-8-sig')))))
        else:
            rows = [int(x) for x in args.rows.split(',')]
        frozen = il.manifest(args.split, rows)
        write_exclusive(args.output, frozen)
        print(json.dumps(dict(kind=frozen['kind'], split=frozen['split'], rows=len(rows), max_calls=frozen['max_calls'],
                              manifest_sha256=checksum(frozen), api_calls=0)))
        return 0
    if args.command == 'agreement':
        if args.split == 'validation' and not args.allow_validation_audit:
            parser.error('validation labels only for a post-freeze audit (--allow-validation-audit)')
        result = agreement(args.split)
        write_exclusive(args.output, result)
        done = [r for r in result if r.get('spec_status')]
        print(json.dumps(dict(rows=len(result), complete=sum(r['spec_status'] == 'complete' for r in done),
                              exact=sum(r['exact'] for r in done), api_calls=0)))
        return 0
    frozen = strict_json(args.manifest.read_text())
    summary = il.run(frozen, authorized_manifest_sha256=args.authorize_manifest_sha256,
                     log=lambda r: print(json.dumps(r), flush=True))
    return 0 if all(r.get('status') == 'completed' for r in summary if 'status' in r) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Interpretation stopped ({type(error).__name__}); inspect persisted records offline. No retry.')
        raise SystemExit(2)
