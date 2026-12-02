"""Analyze a saved final TravelPlanner run offline and write a JSON report."""

import argparse
from collections import Counter, defaultdict
import json
from math import sqrt
from pathlib import Path
from random import Random
from statistics import NormalDist, mean, quantiles

from autonomous_llm_planning.adapters.travelplanner.final_test_campaign import _paired
from autonomous_llm_planning.instrumented_planning import checksum


USAGE = ('input_tokens', 'output_tokens', 'reasoning_tokens', 'http_seconds')
COSTS = ('calls', 'output_reserved', *USAGE, 'engine_seconds')
BOOTSTRAP_SAMPLES = 2000


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def total(values):
    values = list(values)
    return sum(values) if all(v is not None for v in values) else None


def distribution(values):
    known = sorted(v for v in values if v is not None)
    bins = quantiles(known, n=10, method='inclusive') if len(known) > 1 else known * 9
    return dict(n=len(values), known=len(known), mean=mean(known) if known else None,
                median=bins[4] if bins else None, p90=bins[8] if bins else None)


def contrast(pairs):
    result = _paired(pairs)
    differences = [int(a) - int(b) for a, b in pairs]
    rng = Random(42)
    interval = None
    if differences:
        draws = sorted(mean(rng.choices(differences, k=len(differences))) for _ in range(BOOTSTRAP_SAMPLES))
        interval = [draws[49], draws[1949]]
    # Simultaneous intervals for the two discordance probabilities also
    # cover the all-ties case where the empirical bootstrap collapses.
    n = len(pairs)
    score_interval = None
    if n:
        z = NormalDist().inv_cdf(0.9875)
        bounds = []
        for count in (result['wins'], result['losses']):
            p = count / n
            center = (p + z*z/(2*n)) / (1 + z*z/n)
            half = z*sqrt(p*(1-p)/n + z*z/(4*n*n)) / (1 + z*z/n)
            bounds.append((center-half, center+half))
        win, loss = bounds
        score_interval = [max(-1, win[0]-loss[1]), min(1, win[1]-loss[0])]
    return dict(result, bootstrap_95=interval, bonferroni_wilson_95=score_interval)


def summed_cost(*parts):
    return {field: total(part.get(field) for part in parts) for field in COSTS}


def request_cost(response, cap):
    return dict(calls=1, output_reserved=cap, **{field: response.get(field) for field in USAGE})


def call_cost(path):
    request = read(path/'request.json')
    response = read(path/'response.json') if (path/'response.json').is_file() else {}
    if (path/'failure.json').is_file():
        response = read(path/'failure.json')
    return request_cost(response, request['payload']['max_tokens'])


def findings(record):
    return [{'id': f['id'], 'state': f['state'], 'scope': f.get('scope')}
            for f in (record.get('verification') or {}).get('findings', [])]


def finding_counts(records):
    counts = defaultdict(Counter)
    for record in records:
        for item in record['findings']:
            counts[item['id']][item['state']] += 1
    return {check: dict(states) for check, states in sorted(counts.items())}


def construction_cost(case, condition):
    path = case/condition
    if condition == 'B0':
        return call_cost(path) if (path/'request.json').is_file() else {}
    phases = [read(p) for p in (path/'construction').glob('*/result.json')]
    metrics = [phase['metrics'] for phase in phases]
    if not metrics:
        return {}
    return dict(calls=total(m['attempts_consumed'] for m in metrics),
                output_reserved=total(m['output_reserved'] for m in metrics),
                engine_seconds=total(m['measured_total_seconds'] for m in metrics),
                http_seconds=total(r.get('http_seconds') for m in metrics for r in m['per_inference'])
                if all(len(m['per_inference']) == m['attempts_consumed'] for m in metrics) else None,
                **{f: total(m[f] for m in metrics) for f in USAGE if f != 'http_seconds'})


def repair_details(path, arm, branch):
    if arm == 'global':
        attempts = branch['trace']
        calls = [call_cost(path/f'attempt_{i}') for i in range(1, len(attempts)+1)]
        points = [dict(calls=a['calls'], reserved=a['output_reserved'], outcome=a['outcome'],
                       output_tokens=total(c['output_tokens'] for c in calls[:i]))
                  for i, a in enumerate(attempts, 1)]
        return summed_cost(*calls) | {'engine_seconds': None}, points, [], None
    result_path = path/'result.json'
    if arm == 'R2' and not result_path.is_file():
        result_path = path/'R4'/'result.json'
    result = read(result_path)
    records = defaultdict(list)
    for record in result['records']:
        if record['request'] is not None:
            records[record['round']].append(record)
    cost = dict(result['metrics'], engine_seconds=result['metrics']['measured_total_seconds'],
                http_seconds=total((r['response'] or {}).get('http_seconds', r.get('http_seconds'))
                                   for group in records.values() for r in group))
    points = [dict(calls=0, reserved=0, output_tokens=0, outcome=result['initial_outcome'])]
    diagnostics = []
    previous = {}
    for entry in result['rounds']:
        dispatched = records[entry['round']]
        reserved = sum(r['request']['payload']['max_tokens'] for r in dispatched)
        output_tokens = total([points[-1]['output_tokens'],
                               *((r['response'] or {}).get('output_tokens') for r in dispatched)])
        points.append(dict(calls=points[-1]['calls']+len(dispatched),
                           reserved=points[-1]['reserved']+reserved, output_tokens=output_tokens,
                           outcome=entry['outcome']))
        versions = Counter()
        repeated = 0
        for record in dispatched:
            body = (record['response'] or {}).get('content')
            if not isinstance(body, str):
                continue
            node = record['identity']
            repeated += previous.get(node) == body
            previous[node] = body
            try:
                envelope = json.loads(body)
            except ValueError:
                continue
            if isinstance(envelope, dict) and type(envelope.get('artifact_version')) is int:
                versions[envelope['artifact_version']] += 1
        diagnostics.append(dict(round=entry['round'], decision=entry['decision'],
                                validator_reason=entry.get('validator_reason'),
                                planned_calls=entry.get('planned_generative_calls', entry['generative_calls']),
                                calls=len(dispatched), output_reserved=reserved,
                                invalidation_size=len(entry['candidate']['invalid']),
                                regenerated=entry['regenerated'], raw_envelope_versions=dict(versions),
                                identical_consecutive_outputs_for_node=repeated,
                                transitions=entry.get('transitions')))
    return {f: cost.get(f) for f in COSTS}, points, diagnostics, result['stop_reason']


def round_breakdown(branches):
    groups = defaultdict(Counter)
    for branch in branches:
        for attempt in branch['rounds']:
            group = groups[(attempt['planned_calls'], attempt['invalidation_size'])]
            group['rounds'] += 1
            if attempt['decision'] == 'discarded_invalid_output':
                group['discarded_rounds'] += 1
                group['discarded_calls'] += attempt['calls']
                group['discarded_output_reserved'] += attempt['output_reserved']
    return [dict(planned_calls=calls, invalidation_size=size, rounds=g['rounds'],
                 discarded_rounds=g['discarded_rounds'], discarded_calls=g['discarded_calls'],
                 discarded_output_reserved=g['discarded_output_reserved'])
            for (calls, size), g in sorted(groups.items())]


def recovered_by(record, field, limit):
    return any(p[field] is not None and p[field] <= limit and p['outcome'] == 'RECOVERED'
               for p in record['trajectory'])


def repair_comparison(rows, a, b, frozen):
    left, right = [row['arms'].get(a) for row in rows], [row['arms'].get(b) for row in rows]
    paired = [(x, y) for x, y in zip(left, right) if x and y and x['complete'] and y['complete']]
    result = dict(eligible=len(rows), complete_pairs=len(paired), missing_pairs=len(rows)-len(paired),
                  complete_case=contrast([(x['recovered'], y['recovered']) for x, y in paired]),
                  all_eligible_missing_as_nonrecovery=contrast([
                      (bool(x and x['recovered']), bool(y and y['recovered'])) for x, y in zip(left, right)
                  ]))
    token_pairs = [(x, y) for x, y in paired
                   if x['cost']['output_tokens'] is not None and y['cost']['output_tokens'] is not None]
    budgets = range(0, frozen['output_wallet']+1, 4096)
    for axis, limits, observed in [('calls', [0, *frozen['checkpoints']], paired),
                                   ('reserved', budgets, paired), ('output_tokens', budgets, token_pairs)]:
        result[f'curve_by_{axis}'] = [
            dict(limit=limit, left=sum(recovered_by(x, axis, limit) for x, _ in observed),
                 right=sum(recovered_by(y, axis, limit) for _, y in observed), n=len(observed))
            for limit in limits
        ]
    result['paired_cost_left_minus_right'] = {
        f: distribution([x['cost'][f]-y['cost'][f] if x['cost'][f] is not None and y['cost'][f] is not None
                         else None for x, y in paired]) for f in COSTS
    }
    return result


def analyze(root):
    frozen, summary = read(root/'manifest.json'), read(root/'summary.json')
    if checksum(frozen) != summary['manifest_sha256']:
        raise ValueError('summary_manifest_binding_mismatch')
    episodes = {e['row']: e for e in summary['episodes']}
    if len(episodes) != len(summary['episodes']) or set(episodes) - set(frozen['rows']):
        raise ValueError('summary_rows_do_not_match_manifest')
    rows = []
    for index in frozen['rows']:
        episode, case = episodes.get(index, {}), root/f'{index:04}'
        prefix_dirs = [case/name for name in ('interpretation', 'segments')
                       if (case/name/'request.json').is_file()]
        prefix = summed_cost(*(call_cost(path) for path in prefix_dirs))
        row = dict(query_index=index, status=episode.get('status', 'unrun'),
                   shared_dag_prefix_cost=prefix if prefix_dirs else None,
                   prefix_error=episode.get('prefix_error'), conditions={})
        for condition in frozen['conditions']:
            initial = episode.get('construction', {}).get(condition, {})
            cost = construction_cost(case, condition)
            if condition != 'B0':
                cost = summed_cost(prefix, cost)
            built = dict(delivered=bool(initial.get('export')), outcome=initial.get('outcome'),
                         status=initial.get('status', 'unobserved'), error=initial.get('error'),
                         repair_eligible=condition in frozen['repair_conditions']
                         and initial.get('status') == 'completed'
                         and initial.get('outcome') not in (None, 'RECOVERED'),
                         findings=findings(initial), cost=cost, arms={})
            row['conditions'][condition] = built
            for arm, branch in episode.get('repair', {}).get(condition, {}).items():
                path = case/condition/'repair'/arm
                cost, points, diagnostics, stop = repair_details(path, arm, branch)
                built['arms'][arm] = dict(complete=branch['status']=='completed',
                                          recovered=branch['outcome']=='RECOVERED',
                                          trajectory=points, rounds=diagnostics, stop_reason=stop,
                                          first_recovery=next((p for p in points if p['outcome']=='RECOVERED'), None),
                                          findings=findings(branch), changed_fields=branch['changed_plan_fields'],
                                          cost=cost, end_to_end_cost=summed_cost(built['cost'], cost))
        rows.append(row)
    comparisons, by_condition = {}, {}
    for condition in frozen['conditions']:
        built = [r['conditions'][condition] for r in rows]
        eligible = [r for r in built if r['repair_eligible']]
        groups = {}
        if condition in frozen['repair_conditions']:
            contrasts = [('R5', 'global'), ('R5', 'R4'), ('R4', 'R1'), ('R4', 'R2')]
            comparisons[condition] = {}
            for a, b in contrasts:
                if b not in frozen['arms']:
                    continue
                result = repair_comparison(eligible, a, b, frozen)
                result['end_to_end_all_queries_missing_as_nonrecovery'] = contrast([
                    tuple(r['outcome'] == 'RECOVERED' or r['arms'].get(arm, {}).get('recovered', False)
                          for arm in (a, b)) for r in built
                ])
                comparisons[condition][f'{a}_vs_{b}'] = result
            for arm in frozen['arms']:
                branches = [r['arms'][arm] for r in eligible if arm in r['arms']]
                decisions = Counter(d['decision'] for b in branches for d in b['rounds'])
                reasons = Counter(d['validator_reason'] for b in branches for d in b['rounds']
                                  if d['validator_reason'])
                groups[arm] = dict(eligible=len(eligible), observed=len(branches),
                                   recovered=sum(b['recovered'] for b in branches),
                                   n_recovery_within_four_calls=sum(recovered_by(b, 'calls', 4) for b in branches),
                                   end_to_end_recovered=sum(r['outcome']=='RECOVERED' for r in built)
                                   + sum(b['recovered'] for b in branches),
                                   decisions=dict(decisions), discard_reasons=dict(reasons),
                                   rounds_by_planned_calls_and_invalidation=round_breakdown(branches),
                                   final_finding_counts=finding_counts(branches),
                                   stop_reasons=dict(Counter(b['stop_reason'] or 'unreported' for b in branches)),
                                   changed_plan_fields=distribution([b['changed_fields'] for b in branches]),
                                   repair_cost={f: distribution([b['cost'][f] for b in branches]) for f in COSTS},
                                   end_to_end_cost={f: distribution([
                                       r['cost'].get(f) if not r['repair_eligible'] else
                                       r['arms'].get(arm, {}).get('end_to_end_cost', {}).get(f) for r in built
                                   ]) for f in COSTS})
        by_condition[condition] = dict(n=len(rows), delivered=sum(r['delivered'] for r in built),
                                       outcomes=dict(Counter(r['outcome'] or 'unassessed' for r in built)),
                                       finding_counts=finding_counts(built),
                                       cost={f: distribution([r['cost'].get(f) for r in built]) for f in COSTS},
                                       repair=groups)
    construction_pairs = {}
    for a, b in [('D-chain', 'D-fixed'), ('D-chain-nc', 'D-fixed-nc'), ('D-chain', 'D-chain-nc'),
                 ('D-fixed', 'D-fixed-nc'), ('D-auto', 'D-chain'), ('D-auto', 'B0'), ('D-chain', 'B0')]:
        pairs = [(r['conditions'][a]['outcome'], r['conditions'][b]['outcome']) for r in rows]
        construction_pairs[f'{a}_vs_{b}'] = contrast([(x=='RECOVERED', y=='RECOVERED') for x, y in pairs])
    return dict(manifest_sha256=summary['manifest_sha256'], qualification=frozen['qualification'],
                complete=summary['analysis']['complete'], primary=frozen['primary'],
                bootstrap=dict(method='paired query percentile', samples=BOOTSTRAP_SAMPLES, seed=42),
                score_type='operational', official_scores='separate benchmark exports',
                cost_scope=dict(calls='dispatch attempts recorded by the runner',
                                http_seconds='sum of reported per-request HTTP times',
                                engine_seconds='measured motor/phase time where available, not uniform wall time',
                                input_tokens='API-reported input tokens; missing telemetry is null',
                                output_tokens='API-reported output tokens; missing telemetry is null',
                                construction='shared DAG prefix charged once per standalone strategy'),
                sample_size=len(rows), completed_queries=sum(r['status']=='completed' for r in rows),
                by_condition=by_condition, construction_contrasts=construction_pairs,
                structure_context_interaction=summary['analysis']['structure_context_interaction'],
                repair_contrasts=comparisons, queries=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = analyze(args.run_dir)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


if __name__ == '__main__':
    main()
