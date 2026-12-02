"""Read frozen v0.7 evidence and write a separate review; no dispatch or network."""
import argparse
from collections import Counter
import json
from pathlib import Path

from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.ledger import Ledger
from autonomous_llm_planning.rq0_v4_contracts import restore_registry, strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning.rq0_v7_interpreter import interpret
from autonomous_llm_planning.rq0_v7_metrics import coverage, transitions
from autonomous_llm_planning.rq0_v7_verifier import verify
from autonomous_llm_planning.travelplanner import TRAIN_SHA256, load_instance

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return strict_json(path.read_text())


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def review(campaign, dataset):
    cases, unavailable, comparison = [], [], []
    requests = dispatches = 0
    changes = Counter()
    for index in range(45):
        sources = load_instance(dataset, split='train', row_index=index, expected_sha256=TRAIN_SHA256).planner_input()
        spec = interpret(sources['query'])
        directory = campaign/'cases'/str(index)
        initial = read(directory/'D0/snapshot.json')
        old_initial = read(directory/'D0/result.json')
        require(checksum(initial) == old_initial['registry_sha256'], 'initial_snapshot_integrity')
        revised = verify(restore_registry(initial['history']), sources['reference_information'])
        changes[old_initial['verification']['state']+'->'+revised['state']] += 1
        phases = {}
        pins = {}
        for arm in ('B0', 'D0', 'R0', 'R1', 'R2'):
            folder = directory/arm
            if not folder.exists():
                continue
            result = read(folder/'result.json');snapshot = read(folder/'snapshot.json')
            pins[arm] = read(folder/'phase.json')['pin']
            require(checksum(snapshot) == result['registry_sha256'], 'phase_snapshot_integrity')
            artifacts = {(a['identity'], a['version']): a for a in snapshot['history']}
            Ledger(folder/'ledger').inspect(0)  # Read-only chain validation.
            events = [strict_json(line) for line in (folder/'ledger/events.jsonl').read_text().splitlines()]
            sends = {(e['identity'], e['version']): e for e in events if e['state'] == 'sending'}
            for event in events:
                if event['state'] != 'completed':
                    continue
                require(event.get('status') == 'success', 'historical_phase_not_successful')
                artifact = event['artifact'];key = (artifact['identity'], artifact['version'])
                sent = sends[key];request = read(campaign/sent['request_path'])
                require(checksum(request) == sent['request_sha256'], 'request_integrity')
                body = request['body']
                require(checksum(body['external']) == sent['sources_sha256']
                        and all(v == sources[k] for k, v in body['external'].items()), 'public_source_integrity')
                require(checksum(body['inputs']) == sent['inputs_sha256'], 'supplied_input_integrity')
                for identity, supplied in body['inputs'].items():
                    parent = artifacts[(identity, supplied['ref']['version'])]
                    require(supplied['ref']['identity'] == identity and strict_json(parent['value_json']) == supplied['value']
                            and checksum(supplied['value']) == supplied['sha256'], 'input_version_integrity')
                require(artifact['declared'] == artifact['observed'] == [body['inputs'][k]['ref'] for k in body['node']['parents']],
                        'dependency_provenance')
                require(checksum(event['artifact']) == event['artifact_sha256'] and artifact == artifacts[key], 'artifact_integrity')
                require(checksum(event['response']) == event['response_sha256'], 'response_integrity')
                require(dict(artifact['provenance']['sources'])['request'] == sent['request_sha256'], 'request_provenance')
                require(checksum(request['body']['feedback']) == pins[arm]['feedback_sha256'], 'feedback_integrity')
                require(request['payload']['model'] == 'lab-qwen38' and request['payload']['temperature'] == 0
                        and request['payload']['max_tokens'] == 1024
                        and request['payload']['chat_template_kwargs'] == {'enable_thinking': False}, 'model_conditions')
                requests += 1;dispatches += sent['fixture_dispatches']
            require(sum(e['fixture_dispatches'] for e in sends.values()) == result['fixture_dispatches'], 'phase_cost_integrity')
            if arm.startswith('R'):
                require(snapshot['history'][:len(initial['history'])] == initial['history'], 'shared_snapshot_history')
                require(result['initial_sha256'] == pins[arm]['initial_sha256'] == checksum(initial), 'shared_snapshot_hash')
                after = verify(restore_registry(snapshot['history']), sources['reference_information'])
                phases[arm] = dict(verification=after, transitions=transitions(revised, after),
                                   initial_dispatches=old_initial['fixture_dispatches'], incremental_dispatches=result['fixture_dispatches'])
        if 'R0' in pins:
            require(all(pins[a]['feedback_sha256'] == pins['R0']['feedback_sha256']
                        and pins[a]['graph_sha256'] == pins['R0']['graph_sha256'] for a in ('R1', 'R2')), 'unequal_repair_conditions')
            comparison.append(dict(index=index, snapshot=checksum(initial), feedback=pins['R0']['feedback_sha256'],
                                   graph=pins['R0']['graph_sha256'],
                                   reservations={a: pins[a]['calls_reserved'] for a in ('R0','R1','R2')}))
        current = restore_registry(initial['history']).current()
        for day in range(1, spec['days']+1):
            identity = f'transport:{day:02}'
            value = current[identity].value()
            if value['data']['days'][0]['value'].strip() == 'No valid information.':
                route = current[f'window:{day:02}'].value()['day']
                old_check = next(f for f in old_initial['verification']['findings'] if f['id'] == identity)
                new_check = next(f for f in revised['findings'] if f['id'] == identity)
                unavailable.append(dict(index=index, route=route, original_artifact=value,
                                        original_check=old_check, revised_check=new_check))
        cases.append(dict(index=index, specification=spec, original_state=old_initial['verification']['state'],
                          revised_verification=revised, repairs=phases))
    summary = dict(cases=len(cases), interpreted_without_residuals=sum(c['specification']['status'] == 'complete' for c in cases),
                   original_structures_valid=sum(c['revised_verification']['assembly']['structurally_valid'] for c in cases),
                   original_requests_verified=requests, original_fixture_dispatches=dispatches,
                   paired_cases_verified=len(comparison), paired_arm_checks=3*len(comparison),
                   d0_state_transitions=dict(changes),
                   d0_revised_states=dict(Counter(c['revised_verification']['state'] for c in cases)),
                   semantic_groups=sum(len(c['specification']['requirements']) for c in cases),
                   textual_mentions=sum(len(c['specification']['constraints']) for c in cases),
                   unavailable_selected_transfers=len(unavailable), actual_model_calls=0,
                   costs=dict(initial_dag=sum(read(campaign/f'cases/{i}/D0/result.json')['fixture_dispatches'] for i in range(45)),
                              direct=45, incremental={a:sum(c['repairs'].get(a, {}).get('incremental_dispatches', 0) for c in cases) for a in ('R0','R1','R2')}),
                   repair_units={a:{key:sum(len(c['repairs'][a]['transitions']['mandatory_units'][key]) for c in cases if a in c['repairs'])
                                    for key in ('resolved','regressions','newly_observed_failures','evidence_lost','lost_checks')}
                                 for a in ('R0','R1','R2')},
                   d0_coverage=dict(observable=sum(coverage(c['revised_verification'])['observable_units'] for c in cases),
                                    declared_units=sum(coverage(c['revised_verification'])['mandatory_units'] for c in cases)),
                   source_campaign=str(campaign),
                   notice='Reverification of frozen source outputs, not construction/repair execution by this script. No comparison across verifier versions; initial and repaired outputs both reverified with v2.')
    return dict(summary=summary, cases=cases, unavailable_transfers=unavailable, comparison=comparison)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--campaign', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    require(not args.output_dir.exists(), 'new_output_required')
    report = review(args.campaign, ROOT/'data/travelplanner/train.csv')
    args.output_dir.mkdir(parents=True, exist_ok=False)
    write_exclusive(args.output_dir/'review.json', report)
    write_exclusive(args.output_dir/'summary.json', report['summary'])
    print(json.dumps(report['summary'], indent=2))


if __name__ == '__main__':
    main()
