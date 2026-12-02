"""Official TravelPlanner test scoring of the frozen Qwen 308 exports; offline, post hoc.

Run with the pinned evaluator interpreter (build/evaluator-env/venv/bin/python).
Uses only the standard library, `datasets`, and the upstream evaluator:
`evaluation/eval.py` at commit 98f73a4 (identical to the pinned e52c87f copy plus
the two-line `test` loader), with the unchanged pinned `commonsense_constraint`
and `hard_constraint`. The only substitution is `load_dataset`, redirected to the
local structured test annotations (HF revision c0edcef, verified SHA-256) so that
no network is used. Scores are never repair input: all plans were frozen before
the annotations were downloaded.

For each of the 16 condition/arm exports the three disjoint block exports are
merged into one 1,000-position file (empty plans outside the 308 three-day
queries). Writes, exclusively: merged exports, the official 1,000-denominator
result, per-instance constraint boxes, and subset metrics restricted to the 308
sampled queries (overall and per block).
"""
import argparse
import contextlib
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

ANNOTATED_SHA256 = '841ad5d3d447b673ca208c2c620c9c1600267ca43c1aff135ffa1d92f1da06ea'
HF_REVISION = 'c0edcef5486863c597a7a070c0fa1860430c6343'
EVAL_PY_SHA256 = '8439d0f04716bbb60a1f2ae7f14e5e1fc365ba9a8b7e3f079fcc416632826040'
EVAL_PY_COMMIT = '98f73a461676cec96ee24eaf28476e6a0e5bf91e'
PINNED_RUNTIME_COMMIT = 'e52c87f4ac348a3410c46dc3553c519db5ec5e23'
BLOCKS = {
    'block1': ('6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db', 'block1-layout'),
    'block2': ('7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b', 'exports'),
    'block3': ('d1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e', 'exports'),
}
CONDITIONS = ('B0', 'D-fixed', 'D-chain', 'D-auto', 'D-fixed-nc', 'D-chain-nc')
ARMS = ('R1', 'R2', 'R4', 'R5', 'global')
TARGETS = [(c, None) for c in CONDITIONS] + [(c, a) for c in ('D-chain', 'D-auto') for a in ARMS]
CS_KEYS = ('is_valid_information_in_current_city', 'is_valid_information_in_sandbox', 'is_reasonable_visiting_city',
           'is_valid_restaurants', 'is_valid_transportation', 'is_valid_attractions', 'is_valid_accommodation',
           'is_not_absent')
HARD_KEYS = ('valid_cost', 'valid_room_rule', 'valid_cuisine', 'valid_room_type', 'valid_transportation')
LOCAL = {'valid_room_rule': 'house rule', 'valid_cuisine': 'cuisine', 'valid_room_type': 'room type',
         'valid_transportation': 'transportation'}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=1, default=str)
        stream.write('\n')


def block_export(repository, block, condition, arm):
    sha, layout = BLOCKS[block]
    base = repository/'results/rq0/final_test'/f'{sha}-supervision/offline-analysis'
    if layout == 'block1-layout':
        return base/(f'{condition}-{arm}.jsonl' if arm else f'{condition}.jsonl')
    return base/'exports'/f"{condition}-{arm or 'initial'}.jsonl"


def merge(repository, manifests, condition, arm, queries, output):
    merged = [None]*1000
    sources = {}
    for block, rows in manifests.items():
        path = block_export(repository, block, condition, arm)
        sources[block] = dict(path=str(path.relative_to(repository)), sha256=digest(path))
        lines = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        if [l['idx'] for l in lines] != list(range(1, 1001)):
            raise ValueError(f'{path}: positions')
        for position, line in enumerate(lines):
            if line['query'] != queries[position]:
                raise ValueError(f'{path}: query mismatch at {position}')
            if line['plan'] and position not in rows:
                raise ValueError(f'{path}: plan outside block at {position}')
            if position in rows:
                if merged[position] is not None:
                    raise ValueError('blocks_overlap')
                merged[position] = line
    for position in range(1000):
        if merged[position] is None:
            merged[position] = dict(idx=position+1, query=queries[position], plan=[])
    with output.open('x', encoding='utf-8') as stream:
        for line in merged:
            stream.write(json.dumps(line, ensure_ascii=False)+'\n')
    return sources


def flag(box):
    return None if box is None else {k: (v[0] if isinstance(v, (list, tuple)) else v) for k, v in box.items()}


def instance_outcome(cs, hard):
    """Exact per-instance replica of the final counters in eval_score."""
    if not cs:
        return dict(commonsense_pass=False, hard_pass=False, final_pass=False, hard_evaluated=False)
    commonsense = not any(v is not None and not v for v in cs.values())
    if hard is None:
        return dict(commonsense_pass=False, hard_pass=False, final_pass=False, hard_evaluated=False,
                    commonsense_pass_but_hard_gated=commonsense)
    hard_ok = not any(v is not None and v is False for v in hard.values())
    return dict(commonsense_pass=commonsense, hard_pass=hard_ok, final_pass=commonsense and hard_ok,
                hard_evaluated=True)


def subset_metrics(records, annotations, positions):
    chosen = [records[p] for p in positions]
    n = len(chosen)
    cs_pass = sum(sum(v is True for v in (r['commonsense'] or {}).values()) for r in chosen)
    hard_pass = sum(sum(v is True for v in (r['hard'] or {}).values()) for r in chosen)
    hard_total = 0
    for p in positions:
        query = annotations[p]
        hard_total += 1  # valid_cost, counted per query as in eval_score
        allowed = {'hard': LOCAL, 'medium': {k: v for k, v in LOCAL.items() if k != 'valid_transportation'}}
        hard_total += sum(query['local_constraint'][field] is not None
                          for field in allowed.get(query['level'], {}).values())
    per_rule = {k: dict(true=sum((r['commonsense'] or {}).get(k) is True for r in chosen),
                        false=sum((r['commonsense'] or {}).get(k) is False for r in chosen),
                        none_or_absent=sum((r['commonsense'] or {}).get(k) is None for r in chosen))
                for k in CS_KEYS}
    per_rule.update({k: dict(true=sum((r['hard'] or {}).get(k) is True for r in chosen),
                             false=sum((r['hard'] or {}).get(k) is False for r in chosen),
                             not_evaluated_or_none=sum((r['hard'] or {}).get(k) is None for r in chosen))
                     for k in HARD_KEYS})
    return dict(n=n, delivered=sum(r['delivered'] for r in chosen),
                commonsense_micro=dict(passed=cs_pass, total=8*n),
                commonsense_macro=dict(passed=sum(r['commonsense_pass'] for r in chosen), total=n),
                hard_micro=dict(passed=hard_pass, total=hard_total),
                hard_macro=dict(passed=sum(r['hard_pass'] for r in chosen), total=n),
                final_pass=dict(passed=sum(r['final_pass'] for r in chosen), total=n),
                hard_gated_after_commonsense=sum(r['delivered'] and not r['hard_evaluated'] for r in chosen),
                per_rule=per_rule,
                final_pass_positions=[p for p in positions if records[p]['final_pass']])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--annotations', type=Path, required=True)
    parser.add_argument('--eval-py', type=Path, required=True)
    parser.add_argument('--cache-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    repository, runtime, output = (p.resolve() for p in (args.repository, args.runtime, args.output_dir))
    args.annotations, args.eval_py, args.cache_dir = (p.resolve() for p in (args.annotations, args.eval_py, args.cache_dir))
    if digest(args.annotations) != ANNOTATED_SHA256 or digest(args.eval_py) != EVAL_PY_SHA256:
        raise ValueError('annotation_or_evaluator_drift')
    pinned_sources = {name: digest(runtime/'evaluation'/name) for name in
                      ('commonsense_constraint.py', 'hard_constraint.py', 'eval.py')}
    manifests = {}
    for block, manifest_path in (('block1', 'protocols/qwen308_v3_seed42/block_1_103.json'),
                                 ('block2', 'protocols/qwen_block2_resilient_v1/block_2_103.json'),
                                 ('block3', 'protocols/qwen_block3_resilient_v1/block_3_102.json')):
        manifests[block] = set(json.loads((repository/manifest_path).read_text())['rows'])
    population = sorted(set().union(*manifests.values()))
    if len(population) != 308 or sum(map(len, manifests.values())) != 308:
        raise ValueError('population')
    output.mkdir(parents=True, exist_ok=False)
    (output/'merged-exports').mkdir()

    import datasets  # pinned evaluator environment
    annotated = datasets.load_dataset('csv', data_files=str(args.annotations.resolve()),
                                      cache_dir=str(args.cache_dir.resolve()))['train']
    annotations = [dict(x) for x in annotated]
    for row in annotations:
        if isinstance(row['local_constraint'], str):
            row['local_constraint'] = eval(row['local_constraint'])  # same parsing as eval_score
    queries = [row['query'] for row in annotations]
    if len(annotations) != 1000 or any(annotations[p]['days'] != 3 for p in population):
        raise ValueError('annotation_rows')

    initial_cwd = os.getcwd()
    sys.path[:0] = [str(runtime/'evaluation'), str(runtime)]
    os.chdir(runtime/'evaluation')
    blocked = AssertionError('NETWORK_BLOCKED')
    guards = [patch('socket.socket.connect', side_effect=blocked),
              patch('socket.create_connection', side_effect=blocked),
              patch('socket.getaddrinfo', side_effect=blocked)]
    results = dict(scope='official TravelPlanner evaluator on frozen Qwen 308 exports; post hoc, never repair input',
                   annotations=dict(path=str(args.annotations.relative_to(repository)), sha256=ANNOTATED_SHA256, hf_revision=HF_REVISION,
                                    used_as_planning_or_repair_input=False),
                   evaluator=dict(eval_py_commit=EVAL_PY_COMMIT, eval_py_sha256=EVAL_PY_SHA256,
                                  constraint_runtime_commit=PINNED_RUNTIME_COMMIT, pinned_sources=pinned_sources,
                                  substitution='load_dataset -> local csv builder on the verified annotations',
                                  datasets_version=datasets.__version__),
                   input_setting='LLM-extracted constraints from the natural-language query; '
                                 'official structured annotations not used for planning or repair',
                   population=dict(n=308, blocks={b: sorted(r) for b, r in manifests.items()}),
                   exports={})
    with contextlib.ExitStack() as stack:
        for guard in guards:
            stack.enter_context(guard)
        spec = importlib.util.spec_from_file_location('official_eval_98f73a4', args.eval_py.resolve())
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for condition, arm in TARGETS:
            name = f"{condition}-{arm or 'initial'}"
            merged_path = output/'merged-exports'/f'{name}.jsonl'
            sources = merge(repository, manifests, condition, arm, queries, merged_path)
            captured = {}
            identity = {}
            base_cs, base_hard = module.commonsense_eval, module.hard_eval

            def load_dataset(name_, split, **kwargs):
                if (name_, split) != ('osunlp/TravelPlanner', 'test'):
                    raise ValueError('only_test')
                rows = [copy.deepcopy(dict(row)) for row in annotated]
                identity.clear()
                identity.update({id(row): position for position, row in enumerate(rows)})
                return {'test': rows}

            def cs_eval(query, plan):
                position = identity[id(query)]
                box = base_cs(query, plan)
                captured.setdefault(position, {})['commonsense'] = flag(box)
                return box

            def hard_eval(query, plan):
                position = identity[id(query)]
                box = base_hard(query, plan)
                captured.setdefault(position, {})['hard'] = flag(box)
                return box

            with patch.object(module, 'load_dataset', load_dataset), \
                    patch.object(module, 'commonsense_eval', cs_eval), patch.object(module, 'hard_eval', hard_eval), \
                    contextlib.redirect_stdout(open(os.devnull, 'w')):
                official, detailed = module.eval_score('test', str(merged_path))
            records = []
            for position in range(1000):
                entry = captured.get(position, {})
                delivered = 'commonsense' in entry
                record = dict(position=position, idx=position+1, delivered=delivered,
                              commonsense=entry.get('commonsense'), hard=entry.get('hard'))
                record.update(instance_outcome(record['commonsense'], record['hard']))
                records.append(record)
            if sum(r['final_pass'] for r in records) != round(official['Final Pass Rate']*1000):
                raise ValueError(f'{name}: per-instance replica disagrees with eval_score')
            if any(r['delivered'] and r['position'] not in population for r in records):
                raise ValueError(f'{name}: delivered plan outside population')
            write_new(output/f'{name}.instances.json', [r for r in records if r['position'] in population])
            results['exports'][name] = dict(
                condition=condition, arm=arm, sources=sources, merged_export_sha256=digest(merged_path),
                official_full_test=official, official_detailed=detailed,
                subset_308=subset_metrics(records, annotations, population),
                per_block={b: subset_metrics(records, annotations, sorted(r)) for b, r in manifests.items()})
    os.chdir(initial_cwd)
    write_new(output/'official-evaluation.json', results)
    if {name: digest(runtime/'evaluation'/name) for name in pinned_sources} != pinned_sources:
        raise ValueError('runtime_modified_during_scoring')
    for name, entry in results['exports'].items():
        s = entry['subset_308']
        print(f"{name:20s} FPR1000={entry['official_full_test']['Final Pass Rate']:.3f} "
              f"subset final={s['final_pass']['passed']}/308 delivered={s['delivered']} "
              f"cs_macro={s['commonsense_macro']['passed']} hard_macro={s['hard_macro']['passed']}")


if __name__ == '__main__':
    main()
