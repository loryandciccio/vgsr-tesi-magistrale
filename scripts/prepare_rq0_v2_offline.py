"""v0.2 diagnostics of unchanged B0 + separate deterministic synthetic experiments."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import socket
from time import perf_counter
from unittest.mock import patch

from autonomous_llm_planning.direct_plan import parse_direct_v2
from autonomous_llm_planning.instrumented_planning import construct, reexecute, cost_summary
from autonomous_llm_planning.operational_verifier import Finding, State
from autonomous_llm_planning.operational_verifier_v2 import compare, verify, VERSION
from autonomous_llm_planning.rq0 import digest, import_b0
from autonomous_llm_planning.rq0_v2 import candidates
from autonomous_llm_planning.rq0_examples import QUERY, plan_text, public_references, schedule, synthetic_producers, fixed_choice
from autonomous_llm_planning.travelplanner import TRAIN_SHA256, load_instance

ROWS = (1, 30, 40)


def serializable(value):
    if isinstance(value, dict):
        return {k: serializable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [serializable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(serializable(v) for v in value)
    return value


def prepare(dataset, originals):
    source = {}
    for path in originals.glob('*/summary.json'):
        summary = json.loads(path.read_text())
        instance = summary.get('instance', {})
        row = instance.get('row_index')
        if row not in ROWS:
            continue
        if (instance.get('split') != 'train' or instance.get('dataset_sha256') != TRAIN_SHA256
                or summary.get('protocol', {}).get('id') != 'b0_train12_historical_context_20261103'
                or summary.get('status') != 'success' or summary.get('finish_reason') != 'stop'
                or summary.get('attempts') != 1 or row in source):
            raise ValueError('Incompatible or duplicate original B0 source')
        source[row] = path.parent / 'plan.txt'
    if set(source) != set(ROWS):
        raise ValueError('Three original train B0 cases required')
    cases = []
    for row in ROWS:
        instance = load_instance(dataset, split='train', row_index=row, expected_sha256=TRAIN_SHA256)
        text = source[row].read_bytes().decode()
        parsed = parse_direct_v2(text, expected_days=instance.days)
        graph = import_b0(parsed, query=instance.query, references=instance.reference_information, original_text=text)
        start = perf_counter()
        verification = verify(parsed, query=instance.query, reference_text=instance.reference_information)
        seconds = perf_counter() - start
        proposals = candidates(graph, verification.findings)
        cases.append(dict(row_index=row, source_plan=str(source[row].resolve()), source_sha256=digest(text),
                          dataset_sha256=TRAIN_SHA256, verification=asdict(verification),
                          state=verification.state.value, counts=dict(Counter(f.state.value for f in verification.findings)),
                          verification_seconds=seconds, checks=len(verification.findings),
                          candidates=[asdict(c) for c in proposals], artifacts=len(graph.current()),
                          scope='B0_monolithic_diagnostic_only', calls=0, repairs=0, regenerated=0,
                          actual_reuse=None, official_success='NOT_EVALUATED'))
    producers, external = synthetic_producers()
    construction_start = perf_counter()
    initial = construct(producers, external)
    construction_seconds = perf_counter() - construction_start
    failures = (Finding('minimum_stay', State.FAIL, ('stay:A',), 'Synthetic known-input scenario'),)
    selection_start = perf_counter()
    proposed = candidates(initial.registry, failures)
    selection_seconds = perf_counter() - selection_start
    treatments = []
    for strategy in ('R1', 'R-upstream', 'R0'):
        repair_start = perf_counter()
        intervention = next(c for c in proposed if c.strategy == strategy)
        # Fixed deterministic replacement supplied to the upstream/global treatments;
        # not an optimization policy or LLM result. R1 keeps its upstream input fixed.
        revised = producers if strategy == 'R1' else fixed_choice(producers)
        after, changes = reexecute(initial, intervention.targets, producers=revised)
        stay = after.registry.current()['stay:A'].value()
        verification_start = perf_counter()
        all_stays_valid = all(a.value()['nights'] >= a.value()['minimum'] for a in after.registry.current().values() if a.kind == 'stay')
        rule_verification_seconds = perf_counter() - verification_start
        treatments.append(dict(strategy=strategy, intervention=asdict(intervention), changes=asdict(changes),
                               rule_satisfied=stay['nights'] >= stay['minimum'],
                               all_synthetic_stay_rules_pass=all_stays_valid,
                               repair_wall_seconds=perf_counter() - repair_start,
                               rule_verification_seconds=rule_verification_seconds, rule_checks=2,
                               initial_generative_artifacts=sum(a.kind != 'global' for a in initial.registry.current().values()),
                               reused_generative_artifacts=sum(initial.registry.current()[i].kind != 'global' for i in changes.reused),
                               construction_and_repair_cost=cost_summary(after.executions),
                               executions=[asdict(e) for e in after.executions],
                               final_registry=asdict(after.registry)))
    verification_events = []
    def synthetic_verification(label, text, events):
        start = perf_counter()
        result = verify(parse_direct_v2(text, expected_days=3), query=QUERY, reference_text=public_references(), schedule=events)
        verification_events.append(dict(phase='verification', identity=label, seconds=perf_counter() - start,
                                        checks=len(result.findings), calls=0, input_tokens=None, output_tokens=None,
                                        reasoning_tokens=None))
        return result
    before = synthetic_verification('initial', plan_text(), schedule())
    after = synthetic_verification('final', plan_text('Short Stay'), schedule())
    without_witness = synthetic_verification('without_witness', plan_text('Short Stay'), ())
    return serializable(dict(protocol='rq0-pilot-v0.2-proposed', verifier=VERSION,
                             real_api_calls=0, real_repairs=0, b0_diagnostics=cases,
                             synthetic_dag=dict(initial_registry=asdict(initial.registry), treatments=treatments,
                                                construction_wall_seconds=construction_seconds,
                                                selection_seconds=selection_seconds),
                             synthetic_plan_verification=dict(before=asdict(before), after=asdict(after),
                                                              schedule=[asdict(e) for e in schedule()],
                                                              verification_events=verification_events,
                                                              comparison=compare(before, after),
                                                              without_schedule=compare(before, without_witness)),
                             note='Synthetic DAG rule demo and synthetic full-plan catalogue demo are separate; neither repairs B0 or proves model-policy efficacy'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path('data/travelplanner/train.csv'))
    parser.add_argument('--originals', type=Path, default=Path('results/diagnostics/b0_train12_live'))
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise FileExistsError('New output directory required; no overwrite')
    with patch.object(socket.socket, 'connect', side_effect=RuntimeError('Offline only')), patch.object(
            socket.socket, 'connect_ex', side_effect=RuntimeError('Offline only')), patch(
            'socket.create_connection', side_effect=RuntimeError('Offline only')):
        report = prepare(args.dataset, args.originals)
    args.output_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (args.output_dir / 'report.json').open('x') as stream:
        json.dump(report, stream, indent=2)
        stream.write('\n')
    (args.output_dir / 'report.json').chmod(0o600)
    for case in report['b0_diagnostics']:
        print(f"train:{case['row_index']}: {case['counts']}, cost={case['verification']['cost_lower']}..{case['verification']['cost_upper']}, B0 global fallback")
    for treatment in report['synthetic_dag']['treatments']:
        print(treatment['strategy'], 'invalidated', len(treatment['changes']['invalidated']), 'reused', len(treatment['changes']['reused']), 'rule', treatment['rule_satisfied'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
