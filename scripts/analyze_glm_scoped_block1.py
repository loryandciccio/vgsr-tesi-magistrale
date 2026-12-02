"""Read-only offline audit of the completed GLM scoped block; never dispatches."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import patch

from autonomous_llm_planning.adapters.travelplanner import final_test_campaign as campaign
from autonomous_llm_planning.direct_plan import parse_direct_v2
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.operational_verifier_v2 import PublicReferences
from autonomous_llm_planning.rq0_v4_contracts import restore_registry

ROOT = Path(__file__).resolve().parents[1]
BINDING = '4811ea151af632347eae930046723bed03c393f72eae2de91c62001f9c5e4c58'


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT/'scripts'/(name+'.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inventory(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob('*')) if p.is_file()}


def analyze(run, output):
    frozen, summary = read(run/'manifest.json'), read(run/'summary.json')
    assert checksum(frozen) == summary['manifest_sha256'] == BINDING
    assert summary['analysis']['complete'] and summary['official_feedback_used'] is False
    assert [e['row'] for e in summary['episodes']] == frozen['rows']
    for episode in summary['episodes']:
        assert episode == read(run/f"{episode['row']:04}"/'summary.json')
    before = inventory(run)
    dataset = ROOT/'data/travelplanner/test.csv'
    assert hashlib.sha256(dataset.read_bytes()).hexdigest() == frozen['dataset_sha256']
    for path, digest in frozen['code_sha256'].items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest() == digest, path
    runner = load_script('glm_scoped_resilient')
    assert runner.freeze(dataset, count=52, seed=42, row_indices=frozen['rows']) == frozen
    runtime = runner.CampaignTransport('glm', run/'transport-attempts', BINDING)
    profiles = {}

    def profile(row, condition):
        key = row, condition
        if key not in profiles:
            case = run/f'{row:04}'
            instance = campaign.load_instance(dataset, split='test', row_index=row,
                                               expected_sha256=frozen['dataset_sha256'])
            profiles[key] = runner.ScopedProfile(instance, condition,
                read(case/'interpretation/request.json'), read(case/'interpretation/response.json'),
                run, runtime=runtime)
        return profiles[key]

    request_index = {}
    for path in run.rglob('*request.json'):
        value = read(path)
        if isinstance(value, dict) and 'payload' in value:
            request_index[checksum(value)] = value
    responses, output_reserved = [], 0
    physical_events = Counter()
    for directory in sorted((run/'transport-attempts').iterdir()):
        if not directory.is_dir():
            continue
        binding = read(directory/'request-binding.json')
        assert binding['campaign_sha256'] == BINDING
        request = request_index[binding['request_sha256']]
        assert request['payload']['model'] == 'lab-glm53-fast'
        assert request['payload']['temperature'] == 0
        assert 'chat_template_kwargs' not in request['payload']
        events = [json.loads(line) for line in (directory/'attempt-1-ledger/events.jsonl').read_text().splitlines()]
        physical_events.update(e['state'] for e in events)
        sending = [e for e in events if e['state'] == 'sending']
        assert len(sending) == 1 and events[-1]['state'] == 'completed'
        response = read(directory/'attempt-1-response.json')
        assert response['model'] == 'lab-glm53-fast' and response['http_status'] == 200
        responses.append(response)
        output_reserved += request['payload']['max_tokens']
    audit = runtime.audit_summary()
    audit['logical_dispatches'] = len(responses)  # reconstruct this in-memory counter from durable bindings
    assert audit == summary['transport_audit']
    assert len(responses) <= frozen['max_calls'] and output_reserved <= frozen['max_output_reserved']
    physical = dict(audit, output_reserved=output_reserved,
        tokens={name: dict(known=sum(r.get(name) is not None for r in responses),
            total=sum(r[name] for r in responses) if all(r.get(name) is not None for r in responses) else None,
            known_subtotal=sum(r[name] for r in responses if r.get(name) is not None))
            for name in ('input_tokens', 'output_tokens', 'reasoning_tokens')},
        finish_reasons=dict(Counter(r['finish_reason'] for r in responses)),
        visible_reasoning_responses=sum(bool(r.get('has_reasoning_content')) for r in responses),
        max_http_seconds=max(r['http_seconds'] for r in responses), ledger_event_counts=dict(physical_events))

    prefixes, segments, failures, paired_states = [], [], [], []
    for episode in summary['episodes']:
        row = episode['row']
        if episode.get('prefix_error'):
            specification = profile(row, 'D-chain')._interpreted()[0]
            prefixes.append(dict(row=row, error=episode['prefix_error'], unknowns=specification['unknowns']))
        segment_path = run/f'{row:04}/segments/response.json'
        if segment_path.exists():
            response = read(segment_path)
            request = read(segment_path.with_name('request.json'))
            assert runner.scope.SCOPED_RULE in request['payload']['messages'][0]['content']
            value = json.loads(response['content'])
            assert value['status'] == 'complete' and value['unknowns'] == []
            segments.append(row)
        for condition, branches in episode['repair'].items():
            s0 = read(run/f'{row:04}'/condition/'construction/B/result.json')
            assert {v['s0_sha256'] for v in branches.values()} == {checksum(s0)}
            assert set(branches) == set(frozen['arms'])
            paired_states.append(dict(row=row, condition=condition,
                initial_fails=[f['id'] for f in s0['verification']['findings'] if f['state']=='FAIL'],
                outcomes={arm: b['outcome'] for arm, b in branches.items()},
                final_fails={arm: [f['id'] for f in b['verification']['findings'] if f['state']=='FAIL']
                             for arm,b in branches.items()}, s0_sha256=checksum(s0)))
        for condition in frozen['conditions']:
            if condition == 'B0':
                continue
            for path in (run/f'{row:04}'/condition/'construction').glob('*/result.json'):
                result = read(path)
                if result['status'] == 'completed':
                    continue
                registry = restore_registry(result['snapshot'])
                adapter = profile(row, condition)
                graph = runner._engine(adapter).graph(registry, result['phase']=='B')
                for record in result['records']:
                    if record['validation'] != 'FAIL':
                        continue
                    node = next(n for n in graph if n.identity == record['identity'])
                    try:
                        adapter.validate_output(node, record['response'], registry, adapter.public)
                    except ValueError as error:
                        reason = str(error)
                    else:
                        raise AssertionError('failed_saved_response_unexpectedly_accepted')
                    failures.append(dict(row=row, condition=condition, phase=result['phase'],
                        identity=node.identity, reason=reason,
                        response_sha256=checksum(record['response'])))

    global_candidates, baseline_parsing, individual_grounding = [], [], []
    for episode in summary['episodes']:
        row, case = episode['row'], run/f"{episode['row']:04}"
        baseline = episode['construction']['B0']
        if baseline['status'] != 'completed':
            parsed = parse_direct_v2(read(case/'B0/response.json')['content'], expected_days=3)
            baseline_parsing.append(dict(row=row, parser_valid=parsed.valid, issues=parsed.errors))
        for condition, branches in episode['repair'].items():
            for number, attempt in enumerate(branches['global']['trace'], 1):
                path = case/condition/'repair/global'/f'attempt_{number}'/'response.json'
                response = read(path)
                parsed = parse_direct_v2(response['content'], expected_days=3)
                global_candidates.append(dict(row=row, condition=condition, attempt=number,
                    parser_valid=parsed.valid, parser_issues=parsed.errors, decision=attempt['status'],
                    error=attempt['error'], finding_states=dict(Counter(
                        f['state'] for f in (attempt.get('verification') or {}).get('findings', [])))))
        # Diagnostic only: lookup individual attraction names without rescoring plans.
        candidates = [('B0', baseline)]
        candidates += [(condition, a) for condition,b in episode['repair'].items()
                       for a in b['global']['trace'] if a.get('export')]
        refs = None
        for condition, record in candidates:
            if not record.get('export') or not record.get('verification'):
                continue
            if refs is None:
                instance = campaign.load_instance(dataset, split='test', row_index=row,
                    expected_sha256=frozen['dataset_sha256'])
                refs = PublicReferences(instance.reference_information)
            for finding in record['verification']['findings']:
                if not finding['id'].startswith('activity:') or finding['state'] != 'FAIL':
                    continue
                day = int(finding['id'].split(':')[1])
                text = record['export']['plan'][day-1]['attraction']
                items = [v.strip() for v in text.split(';') if v.strip()]
                matched = [len(refs.entity(v, 'Attractions in ', 'Name')[0]) == 1 for v in items]
                individual_grounding.append(dict(row=row, condition=condition, day=day,
                    items=len(items), individually_unique_grounded=bool(items) and all(matched)))

    exports = {}
    export_dir = output/'exports'
    export_dir.mkdir(exist_ok=False)
    for condition in frozen['conditions']:
        for arm in [None]+(frozen['arms'] if condition in frozen['repair_conditions'] else []):
            rows = list(campaign.leaderboard_rows(dataset, frozen, summary, condition, arm))
            assert [row['idx'] for row in rows] == list(range(1,1001))
            assert all(not row['plan'] for i,row in enumerate(rows) if i not in frozen['rows'])
            name = condition+('' if arm is None else '-'+arm)+'.jsonl'
            path = export_dir/name
            with path.open('x') as stream:
                for record in rows:
                    stream.write(json.dumps(record, ensure_ascii=False)+'\n')
            exports[name] = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), rows=1000,
                                delivered=sum(bool(row['plan']) for row in rows))
    diagnostics = dict(prefix_errors=prefixes, accepted_segments_rows=segments,
        construction_validation_failures=failures, eligible_repair_states=paired_states,
        global_candidates=global_candidates, baseline_parser_failures=baseline_parsing,
        activity_identity_fail_individual_lookup=individual_grounding)
    write(output/'diagnostics.json', diagnostics)
    write(output/'raw-inventory.sha256.json', before)
    assert before == inventory(run), 'raw_run_was_modified_during_analysis'
    detailed = read(output/'operational-analysis.json')
    metrics = dict(manifest_sha256=BINDING, version=frozen['version'], code_files_verified=len(frozen['code_sha256']),
        raw_files=len(before), raw_inventory_sha256=checksum(before),
        audit_checks=dict(raw_unchanged=True, saved_episode_summaries_match=True, source_hashes_match=True,
                          dataset_hash_matches=True, all_repair_arms_share_s0=True, exports_validated=True),
        coverage=dict(planned=52, complete=52, partial=0, unstarted=0,
            eligible_repair_states=len(paired_states), eligible_unique_queries=len({s['row'] for s in paired_states}),
            usable_segments=len(segments), prefix_errors=dict(Counter(e['error'] for e in prefixes))),
        physical=physical, budgets={k: frozen[k] for k in ('max_calls','max_transport_attempts','max_output_reserved')},
        construction=summary['analysis']['construction'], by_condition=detailed['by_condition'],
        construction_contrasts=detailed['construction_contrasts'], repair_contrasts=detailed['repair_contrasts'],
        structure_context_interaction=detailed['structure_context_interaction'],
        construction_failure_reasons=dict(Counter(e['reason'] for e in failures)),
        construction_failure_reasons_by_condition={c: dict(Counter(e['reason'] for e in failures if e['condition']==c))
                                                  for c in frozen['conditions'] if c!='B0'},
        global_parser=dict(candidates=len(global_candidates), valid=sum(c['parser_valid'] for c in global_candidates),
            decisions=dict(Counter(c['decision'] for c in global_candidates)),
            issues=dict(Counter(str(i) for c in global_candidates for i in c['parser_issues']))),
        identity_diagnostic={c: dict(fail_findings=sum(v['condition']==c for v in individual_grounding),
            all_items_individually_grounded=sum(v['condition']==c and v['individually_unique_grounded']
                                               for v in individual_grounding)) for c in ('B0','D-auto','D-chain')},
        exports=exports, eligible_states=paired_states,
        analysis_script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        diagnostics_sha256=hashlib.sha256((output/'diagnostics.json').read_bytes()).hexdigest(),
        detailed_analysis_sha256=hashlib.sha256((output/'operational-analysis.json').read_bytes()).hexdigest(),
        scope='descriptive post-test development, operational verifier only; no new model calls or rescoring')
    write(output/'audit-and-metrics.json', metrics)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    with ExitStack() as guards:
        for name in ('socket.socket.connect', 'socket.create_connection', 'socket.getaddrinfo'):
            guards.enter_context(patch(name, side_effect=AssertionError('OFFLINE_ONLY')))
        metrics = analyze(args.run_dir, args.output_dir)
    print(json.dumps(dict(coverage=metrics['coverage'],physical=metrics['physical'],
                         construction_failure_reasons=metrics['construction_failure_reasons'],
                         global_parser=metrics['global_parser'],identity_diagnostic=metrics['identity_diagnostic'])))


if __name__ == '__main__':
    main()
