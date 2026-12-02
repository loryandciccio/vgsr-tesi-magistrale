"""Offline accuracy of the LLM constraint extraction on the GLM 308 test queries.

Derived from analyze_qwen308_extraction_accuracy.py: only the run sources (six GLM
scoped blocks; block 6 from two runs, without the partial row 420), the official
directory naming and labels change.

Compares, query by query, the interpretation produced by lab-glm53-fast during the six
blocks with the official structured test annotations (HF revision c0edcef). Two views:
- raw: the JSON object returned by the model;
- effective: the specification actually used by the pipeline (campaign_corrections_v2.build_spec).
The annotations are read only here, after all plans were frozen; they never entered
planning or repair. No model or network access. Outcomes are linked to the official
per-instance results written by evaluate_glm308_official.py.
"""
import argparse
import ast
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'scripts')]
from analyze_final_test_campaign import contrast  # noqa: E402
from autonomous_llm_planning.adapters.travelplanner import campaign_corrections_v2  # noqa: E402

ANNOTATED_SHA256 = '841ad5d3d447b673ca208c2c620c9c1600267ca43c1aff135ffa1d92f1da06ea'
RUNS = 'results/rq0/glm308_scoped_resilient_v1_seed42'
BLOCKS = ('4811ea151af632347eae930046723bed03c393f72eae2de91c62001f9c5e4c58',
          '03e823addc8a5214d9cea08c70c30043f8963a64f61bdfc613cbe7783885efc5',
          '30c7775cb32b8f5086f0752ae3a49d12efcde1b098c38d7060d724f3714d7b55',
          'd4f4e6ee3a71d6cc25242306240dc0275d54258ee0d92ea99cae767fc468d774',
          '16903551f2d8d72baa01baad04503ed55d5436caa7c56a512ff19383ace4fdcd',
          '160ccb471272719af177e872d1d8f7ea744d85fb0e1ca740c9ffd9e04b209860',
          'fa31f736063d3bc6c2b5d9631364735b7448e0caa1ee693d4832ea918ab8eb28')
STOPPED = '160ccb471272719af177e872d1d8f7ea744d85fb0e1ca740c9ffd9e04b209860'

SCALARS = ('origin', 'destination', 'city_count', 'days', 'dates', 'party', 'budget', 'terminal')
CONSTRAINTS = ('room type', 'house rule', 'transportation', 'cuisine')
FIELDS = SCALARS + CONSTRAINTS
OUTCOME_EXPORTS = ('B0-initial', 'D-chain-initial', 'D-auto-initial', 'D-chain-R5', 'D-auto-R5',
                   'D-chain-global', 'D-auto-global')
HARD_RULE = {'room type': 'valid_room_type', 'house rule': 'valid_room_rule',
             'transportation': 'valid_transportation', 'cuisine': 'valid_cuisine'}
ROOM = {('entire', 'requested'): 'entire room', ('private', 'requested'): 'private room',
        ('shared', 'requested'): 'shared room', ('shared', 'forbid'): 'not shared room'}
TRANSPORT = {'avoid_flying': 'no flight', 'avoid_self_driving': 'no self-driving'}


def norm(value):
    return value.strip().casefold() if isinstance(value, str) else value


def number(value):
    try:
        return int(float(str(value).replace(',', '').replace('$', '')))
    except (TypeError, ValueError):
        return None


def mapped(items):
    """Map pipeline constraint items to the annotation vocabulary, one set per annotation key."""
    out = {k: set() for k in CONSTRAINTS}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        kind, value, polarity = item.get('kind'), item.get('value'), item.get('polarity') or 'requested'
        if kind == 'room':
            out['room type'].add(ROOM.get((value, polarity), f'{polarity}:{value}'))
        elif kind == 'house_permission':
            text = str(value).replace('_', ' ')
            out['house rule'].add(text if polarity == 'requested' else f'{polarity}:{text}')
        elif kind == 'transport':
            out['transportation'].add(TRANSPORT.get(value, f'{polarity}:{value}'))
        elif kind == 'cuisine':
            out['cuisine'].update(str(v).casefold() for v in (value if isinstance(value, list) else [value]))
    return out


def gold_view(row):
    local = ast.literal_eval(row['local_constraint'])
    dates = ast.literal_eval(row['date'])
    view = dict(origin=norm(row['org']), destination=norm(row['dest']), city_count=int(row['visiting_city_number']),
                days=int(row['days']), dates=(dates[0], dates[-1]), party=int(row['people_number']),
                budget=int(row['budget']), terminal=None)
    for key in CONSTRAINTS:
        value = local.get(key)
        if key == 'cuisine':
            view[key] = {v.casefold() for v in value} if value else set()
        else:
            view[key] = {value} if value else set()
    return view


def raw_view(content):
    try:
        raw = json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None

    def value(name):
        item = raw.get(name)
        return item.get('value') if isinstance(item, dict) else item
    dates = raw.get('dates') if isinstance(raw.get('dates'), dict) else {}
    view = dict(origin=norm(value('origin')), destination=norm(value('destination')),
                city_count=number(value('city_count')), days=number(value('days')),
                dates=(dates.get('start'), dates.get('end')), party=number(value('party')),
                budget=number(value('budget')), terminal=norm(value('terminal')))
    view.update(mapped(raw.get('constraints')))
    return view


def effective_view(spec):
    destinations = spec.get('destinations') or []
    dates = spec.get('dates') or [None, None]
    view = dict(origin=norm(spec.get('origin')), destination=norm(destinations[0]) if len(destinations) == 1 else
                (None if not destinations else tuple(norm(d) for d in destinations)),
                city_count=spec.get('city_count'), days=spec.get('days'), dates=(dates[0], dates[-1]),
                party=spec.get('party'), budget=number(spec.get('budget_usd')),
                terminal=norm(spec.get('terminal_destination')))
    view.update(mapped(spec.get('requirements')))
    return view


def compare(predicted, gold):
    if predicted is None:
        return {f: dict(correct=False, kind='unparsed') for f in FIELDS}
    result = {}
    for field in FIELDS:
        p, g = predicted[field], gold[field]
        if p == g:
            result[field] = dict(correct=True)
        elif field in CONSTRAINTS:
            kind = 'missed' if not p else 'spurious' if not g else 'wrong_value'
            result[field] = dict(correct=False, kind=kind, predicted=sorted(p), gold=sorted(g))
        else:
            kind = 'missing' if p is None else 'spurious' if g is None else 'wrong_value'
            if kind == 'wrong_value' and isinstance(p, str) and isinstance(g, str) and p.startswith(g):
                kind = 'surface_alias'
            result[field] = dict(correct=False, kind=kind, predicted=p, gold=g)
    return result


def rate(rows, key, field):
    n = len(rows)
    ok = sum(r[key][field]['correct'] for r in rows)
    return dict(correct=ok, n=n, accuracy=ok/n if n else None)


def constraint_metrics(rows, key, field):
    """Detection over queries: tp = annotated and exactly matched; precision over predicted mentions."""
    annotated = [r for r in rows if r['gold'][field]]
    predicted = [r for r in rows if r[key + '_values'] is not None and r[key + '_values'][field]]
    exact = sum(r[key][field]['correct'] for r in annotated)
    detected = sum(bool(r[key + '_values'] and r[key + '_values'][field]) for r in annotated)
    correct_predicted = sum(r[key][field]['correct'] for r in predicted)
    errors = Counter(r[key][field]['kind'] for r in rows if not r[key][field]['correct'])
    return dict(annotated=len(annotated), predicted=len(predicted), detected=detected,
                exact_on_annotated=exact, recall_exact=exact/len(annotated) if annotated else None,
                precision_exact=correct_predicted/len(predicted) if predicted else None,
                query_accuracy=rate(rows, key, field)['accuracy'], errors=dict(errors))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--annotations', type=Path, required=True)
    parser.add_argument('--official-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if digest(args.annotations) != ANNOTATED_SHA256:
        raise ValueError('annotations_sha256_mismatch')
    csv.field_size_limit(10**9)
    with args.annotations.open(newline='', encoding='utf-8') as stream:
        gold_rows = list(csv.DictReader(stream))
    official = {name: {r['position']: r for r in json.loads((args.official_dir/f'{name}.instances.json').read_text())}
                for name in OUTCOME_EXPORTS}
    rows = []
    for sha in BLOCKS:
        run = ROOT/RUNS/sha
        kept = None
        if sha == STOPPED:
            kept = {e['row'] for e in json.loads((run/'summary.json').read_text())['episodes']
                    if e['status'] == 'completed'}
        for case in sorted(p for p in run.iterdir() if p.is_dir() and p.name.isdigit()):
            if kept is not None and int(case.name) not in kept:
                continue
            summary = json.loads((case/'summary.json').read_text())
            request = json.loads((case/'interpretation/request.json').read_text())
            response = json.loads((case/'interpretation/response.json').read_text())
            position = summary['row']
            row = gold_rows[position]
            query = request['body']['query']
            if query != row['query'] or row['days'] != '3':
                raise ValueError(f'{position}_query_binding')
            gold = gold_view(row)
            raw = raw_view(response['content'])
            try:
                spec = campaign_corrections_v2.build_spec(query, response['content'])
                effective, spec_error = effective_view(spec), None
                stored = summary.get('interpretation', {}).get('corrections')
                if stored is not None and stored != spec['interpretation_corrections']:
                    raise ValueError(f'{position}_corrections_not_reproduced')
                spec_status = spec['status']
            except ValueError as error:
                effective, spec_error, spec_status = None, str(error), None
            entry = dict(position=position, block=sha[:8], level=row['level'], gold=gold,
                         raw=compare(raw, gold), effective=compare(effective, gold),
                         raw_values=raw, effective_values=effective, spec_error=spec_error,
                         spec_status=spec_status, prefix_error=summary.get('prefix_error'),
                         spec_unknowns=sorted({u.get('kind') for u in spec['unknowns']}) if spec_error is None else None,
                         construction={c: dict(status=v.get('status'), error=v.get('error'))
                                       for c, v in summary['construction'].items()},
                         official={name: dict(delivered=official[name][position]['delivered'],
                                              final_pass=official[name][position]['final_pass'],
                                              hard=official[name][position]['hard'])
                                   for name in OUTCOME_EXPORTS})
            for key in ('raw', 'effective'):
                entry[key + '_all_correct'] = all(v['correct'] for v in entry[key].values())
                entry[key + '_constraints_correct'] = all(entry[key][f]['correct'] for f in CONSTRAINTS)
                entry[key + '_scalars_except_terminal_correct'] = all(
                    entry[key][f]['correct'] for f in SCALARS if f != 'terminal')
            rows.append(entry)
    if len(rows) != 308 or len({r['position'] for r in rows}) != 308:
        raise ValueError('population_not_308')

    report = dict(
        scope='GLM lab-glm53-fast interpretation of the 308 three-day test queries vs official structured annotations; '
              'post hoc, offline, descriptive',
        annotations=dict(path=str(args.annotations.resolve().relative_to(ROOT)), sha256=ANNOTATED_SHA256,
                         hf_revision='c0edcef5486863c597a7a070c0fa1860430c6343'),
        mapping=dict(terminal='annotations encode the benchmark closed loop; any extracted terminal is a divergence',
                     room=dict((f'{v}/{p}', g) for (v, p), g in ROOM.items()),
                     transportation=TRANSPORT, house_rule='house_permission value with "_" -> " "',
                     cuisine='set comparison, order and case ignored', cities='case-insensitive exact match',
                     modality='preference/required/intent ignored: the annotation has no modality'))
    for key in ('raw', 'effective'):
        report[key] = dict(
            field_accuracy={f: rate(rows, key, f) for f in FIELDS},
            constraints={f: constraint_metrics(rows, key, f) for f in CONSTRAINTS},
            all_fields_correct=sum(r[key + '_all_correct'] for r in rows),
            all_constraints_correct=sum(r[key + '_constraints_correct'] for r in rows),
            scalars_except_terminal_correct=sum(r[key + '_scalars_except_terminal_correct'] for r in rows),
            by_level={lvl: dict(n=sum(r['level'] == lvl for r in rows),
                                all_fields_correct=sum(r[key + '_all_correct'] for r in rows if r['level'] == lvl))
                      for lvl in ('easy', 'medium', 'hard')})
    report['prefix_errors'] = dict(Counter(r['prefix_error'] or 'none' for r in rows))
    report['spec_status'] = dict(Counter(str(r['spec_status']) for r in rows))
    incomplete = [r for r in rows if r['prefix_error'] and 'interpretation_incomplete' in r['prefix_error']]
    report['interpretation_incomplete'] = dict(
        queries=len(incomplete), unknown_kinds=dict(Counter(k for r in incomplete for k in r['spec_unknowns'])),
        raw_model_output_correct_except_terminal=sum(all(r['raw'][f]['correct'] for f in FIELDS if f != 'terminal')
                                                     for r in incomplete))
    causes = {}
    for condition in ('D-chain', 'D-auto'):
        cells = Counter()
        for r in rows:
            built = r['construction'].get(condition, {})
            if built.get('status') == 'completed':
                continue
            error = str(built.get('error'))
            cause = ('terminal_conflict' if 'explicit_terminal_conflicts' in error else
                     'interpretation_incomplete' if 'interpretation_incomplete' in error else error)
            errs = [f for f in FIELDS if not r['effective'][f]['correct']]
            cells[(cause, 'extraction_correct' if not errs else '+'.join(sorted(
                f'{f}:{r["effective"][f]["kind"]}' for f in errs)))] += 1
        causes[condition] = {f'{a}|{b}': n for (a, b), n in sorted(cells.items())}
    report['nondelivery_causes'] = causes
    terminal = [r for r in rows if not r['effective']['terminal']['correct']]
    report['terminal_divergence'] = dict(
        queries=len(terminal), equal_to_destination=sum(r['effective_values']['terminal'] == r['gold']['destination']
                                                        for r in terminal),
        prefix_errors=dict(Counter(r['prefix_error'] or 'none' for r in terminal)),
        b0_official_final_pass=sum(r['official']['B0-initial']['final_pass'] for r in terminal))

    # Decomposition of the best export: extraction correct vs not, delivered, official pass.
    decomposition = {}
    for name in ('D-chain-initial', 'D-chain-R5', 'D-auto-R5', 'D-chain-global', 'B0-initial'):
        cells = Counter()
        for r in rows:
            ok = 'extraction_correct' if r['effective_all_correct'] else 'extraction_error'
            o = r['official'][name]
            cells[(ok, 'pass' if o['final_pass'] else 'delivered_fail' if o['delivered'] else 'not_delivered')] += 1
        decomposition[name] = {f'{a}|{b}': n for (a, b), n in sorted(cells.items())}
    report['outcome_by_extraction'] = decomposition

    # Constraint extraction errors vs the matching official hard rule on D-chain-R5.
    hard_link = {}
    for field in CONSTRAINTS:
        cells = Counter()
        for r in rows:
            if not r['gold'][field] and r['effective'][field]['correct']:
                continue
            o = r['official']['D-chain-R5']
            rule = o['hard'].get(HARD_RULE[field]) if o['hard'] else None
            state = 'correct' if r['effective'][field]['correct'] else r['effective'][field]['kind']
            cells[(state, 'not_delivered' if not o['delivered'] else str(rule))] += 1
        hard_link[field] = {f'{a}|{b}': n for (a, b), n in sorted(cells.items())}
    report['constraint_errors_vs_official_hard_rule_D_chain_R5'] = hard_link

    # Paired: does B0 (no extraction) beat D-chain-R5 on queries with extraction errors?
    errors = [r for r in rows if not r['effective_all_correct']]
    clean = [r for r in rows if r['effective_all_correct']]
    report['paired_D_chain_R5_vs_B0'] = {
        'extraction_error_queries': contrast([(r['official']['D-chain-R5']['final_pass'],
                                               r['official']['B0-initial']['final_pass']) for r in errors]),
        'extraction_correct_queries': contrast([(r['official']['D-chain-R5']['final_pass'],
                                                 r['official']['B0-initial']['final_pass']) for r in clean])}

    def jsonable(value):
        if isinstance(value, set):
            return sorted(value)
        if isinstance(value, tuple):
            return list(value)
        raise TypeError(type(value))
    report['queries'] = [dict(position=r['position'], block=r['block'], level=r['level'],
                              prefix_error=r['prefix_error'], spec_status=r['spec_status'],
                              spec_error=r['spec_error'], spec_unknowns=r['spec_unknowns'],
                              construction_errors={c: v['error'] for c, v in r['construction'].items() if v['error']},
                              raw_errors={f: v for f, v in r['raw'].items() if not v['correct']},
                              effective_errors={f: v for f, v in r['effective'].items() if not v['correct']},
                              official_final_pass={n: o['final_pass'] for n, o in r['official'].items()},
                              official_delivered={n: o['delivered'] for n, o in r['official'].items()})
                         for r in rows]
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=1, default=jsonable)
        stream.write('\n')
    for key in ('raw', 'effective'):
        part = report[key]
        print(key, 'all', part['all_fields_correct'], 'constraints', part['all_constraints_correct'],
              {f: v['correct'] for f, v in part['field_accuracy'].items()})
        for f, v in part['constraints'].items():
            print('  ', f, {k: v[k] for k in ('annotated', 'predicted', 'exact_on_annotated', 'errors')})
    for k in ('prefix_errors', 'spec_status', 'interpretation_incomplete', 'nondelivery_causes', 'terminal_divergence', 'outcome_by_extraction',
              'constraint_errors_vs_official_hard_rule_D_chain_R5', 'paired_D_chain_R5_vs_B0'):
        print(k, json.dumps(report[k], default=jsonable))


if __name__ == '__main__':
    main()
