"""Offline pooled analysis of the three Qwen 308 blocks (operational verifier only).

Reads the local per-block operational analyses and raw transport ledgers; never
contacts a model, never uses the Official Evaluator. Block 1 used the original v3
transport, blocks 2-3 the extended resilient transport: both are declared.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'scripts')]
from analyze_final_test_campaign import COSTS, contrast, distribution  # noqa: E402
from autonomous_llm_planning.instrumented_planning import checksum  # noqa: E402

BLOCKS = {
    'block1': dict(sha='6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db',
                   manifest='protocols/qwen308_v3_seed42/block_1_103.json',
                   transport='original v3 (120/480/600 s, at most 2 attempts)'),
    'block2': dict(sha='7d57b66c7b24ce5cd9a376c3e1791cc4072023081cd83afd2e7a09865f3db43b',
                   manifest='protocols/qwen_block2_resilient_v1/block_2_103.json',
                   transport='extended resilient (240/900/1200 s, at most 6 attempts); descriptive rerun'),
    'block3': dict(sha='d1a0fb2158bfcf2150151cd08f8a5ccf38763ac3bc8cb67eeb3d68d348ab044e',
                   manifest='protocols/qwen_block3_resilient_v1/block_3_102.json',
                   transport='extended resilient (240/900/1200 s, at most 6 attempts); first run of block 3'),
}
REPAIR = ('D-chain', 'D-auto')
CONTRASTS = (('R5', 'global'), ('R5', 'R4'), ('R4', 'R1'), ('R4', 'R2'), ('R5', 'R1'))
CONSTRUCTION = (('D-chain', 'D-fixed'), ('D-chain-nc', 'D-fixed-nc'), ('D-chain', 'D-chain-nc'),
                ('D-fixed', 'D-fixed-nc'), ('D-auto', 'D-chain'), ('D-auto', 'B0'), ('D-chain', 'B0'))


def physical(run):
    attempts = run/'transport-attempts'
    sending = reserved = 0
    finals = Counter()
    for ledger in attempts.glob('*/attempt-*-ledger/events.jsonl'):
        events = [json.loads(line) for line in ledger.read_text().splitlines()]
        sent = [e for e in events if e['state'] == 'sending']
        sending += len(sent)
        finals[events[-1]['state']] += 1
        if ledger.parent.name == 'attempt-1-ledger':
            reserved += sum(e.get('output_reserved') or 0 for e in sent)
    responses = [json.loads(p.read_text()) for p in attempts.glob('*/attempt-*-response.json')]
    failures = [json.loads(p.read_text()) for p in attempts.glob('*/attempt-*-failure.json')]
    usage = {f: dict(known_sum=sum(r[f] for r in responses if r.get(f) is not None),
                     missing=sum(r.get(f) is None for r in responses))
             for f in ('input_tokens', 'output_tokens', 'reasoning_tokens')}
    return dict(logical_dispatches=sum(1 for p in attempts.iterdir() if p.is_dir()), physical_attempts=sending,
                ledger_final_states=dict(finals), successful_responses=len(responses),
                failed_attempts=len(failures), retries=sum(1 for _ in attempts.glob('*/attempt-[2-9]-ledger')),
                uncertain=finals.get('uncertain', 0),
                finish_reason=dict(Counter(str(r.get('finish_reason')) for r in responses)),
                http_seconds=sum(r.get('http_seconds') or 0 for r in responses+failures),
                logical_output_reserved=reserved, reported_usage=usage)


def table(rows, frozen):
    out = {}
    for condition in frozen['conditions']:
        built = [r['conditions'][condition] for r in rows]
        entry = dict(n=len(rows), delivered=sum(b['delivered'] for b in built),
                     recovered=sum(b['outcome'] == 'RECOVERED' for b in built),
                     delivered_unassessed=sum(b['delivered'] and b['outcome'] in (None, 'UNKNOWN', 'unassessed')
                                              for b in built),
                     outcomes=dict(Counter(b['outcome'] or 'none' for b in built)))
        if condition in REPAIR:
            eligible = [b for b in built if b['repair_eligible']]
            entry['repair_eligible'] = len(eligible)
            entry['arms'] = {}
            for arm in frozen['arms']:
                branches = [b['arms'][arm] for b in eligible if arm in b['arms']]
                entry['arms'][arm] = dict(
                    observed=len(branches), complete=sum(x['complete'] for x in branches),
                    recovered=sum(x['recovered'] for x in branches),
                    end_to_end_recovered=entry['recovered'] + sum(x['recovered'] for x in branches),
                    repair_cost={f: distribution([x['cost'][f] for x in branches]) for f in COSTS})
        out[condition] = entry
    return out


def paired(rows, condition, a, b):
    eligible = [r['conditions'][condition] for r in rows if r['conditions'][condition]['repair_eligible']]
    pairs = [(x['arms'][a], x['arms'][b]) for x in eligible if a in x['arms'] and b in x['arms']
             and x['arms'][a]['complete'] and x['arms'][b]['complete']]
    result = dict(eligible=len(eligible), complete_pairs=len(pairs),
                  complete_case=contrast([(x['recovered'], y['recovered']) for x, y in pairs]))
    result['paired_cost_left_minus_right'] = {
        f: distribution([x['cost'][f]-y['cost'][f] if x['cost'][f] is not None and y['cost'][f] is not None
                         else None for x, y in pairs]) for f in COSTS}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rows, blocks, frozen0 = [], {}, None
    for name, spec in BLOCKS.items():
        frozen = json.loads((ROOT/spec['manifest']).read_text())
        if checksum(frozen) != spec['sha']:
            raise ValueError(f'{name}_manifest_drift')
        analysis_path = ROOT/'results/rq0/final_test'/f"{spec['sha']}-supervision/offline-analysis/operational-analysis.json"
        analysis = json.loads(analysis_path.read_text())
        if analysis['manifest_sha256'] != spec['sha'] or [q['query_index'] for q in analysis['queries']] != frozen['rows']:
            raise ValueError(f'{name}_analysis_binding')
        for key in ('conditions', 'arms', 'repair_conditions', 'output_wallet', 'repair_wallet_calls', 'model',
                    'temperature', 'dataset_sha256'):
            if frozen0 is not None and frozen[key] != frozen0[key]:
                raise ValueError(f'{name}_matrix_drift_{key}')
        frozen0 = frozen0 or frozen
        block_rows = analysis['queries']
        rows += block_rows
        primary = paired(block_rows, 'D-auto', 'R5', 'global')['complete_case']
        blocks[name] = dict(manifest_sha256=spec['sha'], manifest_path=spec['manifest'], transport=spec['transport'],
                            transport_policy=frozen['transport_policy'], planned=len(frozen['rows']),
                            completed=analysis['completed_queries'], position_offset=frozen['selection']['position_offset'],
                            outcomes=table(block_rows, frozen), primary_D_auto_R5_vs_global=primary,
                            physical=physical(ROOT/'results/rq0/final_test'/spec['sha']))
    indices = [q['query_index'] for q in rows]
    if len(indices) != 308 or len(set(indices)) != 308:
        raise ValueError('population_not_308_disjoint')
    pooled = table(rows, frozen0)
    contrasts = {c: {f'{a}_vs_{b}': paired(rows, c, a, b) for a, b in CONTRASTS} for c in REPAIR}
    construction = {f'{a}_vs_{b}': contrast([(r['conditions'][a]['outcome'] == 'RECOVERED',
                                              r['conditions'][b]['outcome'] == 'RECOVERED') for r in rows])
                    for a, b in CONSTRUCTION}
    totals = {k: sum(b['physical'][k] for b in blocks.values())
              for k in ('logical_dispatches', 'physical_attempts', 'successful_responses', 'failed_attempts',
                        'retries', 'uncertain', 'http_seconds', 'logical_output_reserved')}
    totals['reported_usage'] = {f: {k: sum(b['physical']['reported_usage'][f][k] for b in blocks.values())
                                    for k in ('known_sum', 'missing')}
                                for f in ('input_tokens', 'output_tokens', 'reasoning_tokens')}
    report = dict(
        scope='Qwen lab-qwen38, 308 three-day TravelPlanner test queries, seed 42, three disjoint blocks',
        score_type='operational verifier; not official benchmark scores; Official Evaluator not used',
        population=dict(planned=308, completed=sum(b['completed'] for b in blocks.values()), distinct_indices=308),
        blocks=blocks, pooled=pooled, pooled_repair_contrasts=contrasts, pooled_construction_contrasts=construction,
        physical_totals=totals,
        caveats=['Pooling is descriptive: block 1 used the original v3 transport, blocks 2-3 the extended one; '
                 'no transport failures occurred in any block.',
                 'Block 2 is a full descriptive rerun after a preserved partial run; the partial run is not pooled.',
                 'Test rows were observed after method development; no renewed independence.',
                 'The two repair substrates of the same query are not independent units.',
                 'Missing telemetry stays null; reasoning tokens are not reported, not zero.'])
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=1)
        stream.write('\n')
    print(json.dumps(dict(pooled={c: dict(delivered=v['delivered'], recovered=v['recovered'])
                                  for c, v in pooled.items()}, totals=totals)))


if __name__ == '__main__':
    main()
