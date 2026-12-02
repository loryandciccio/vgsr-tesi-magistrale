"""Read three original B0 plans, verify independently, export a NEW offline directory."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import socket
from time import perf_counter
from unittest.mock import patch

from autonomous_llm_planning.direct_plan import parse_direct_v2
from autonomous_llm_planning.operational_verifier import State, query_facts, recovery_state, verify, VERSION
from autonomous_llm_planning.rq0 import STRATEGIES, digest, import_b0, propose, repair_prompt, REPAIR_PROMPT_VERSION
from autonomous_llm_planning.travelplanner import TRAIN_SHA256, load_instance

ROWS = (1, 30, 40)
PROTOCOL = 'b0_train12_historical_context_20261103'


def prepare(dataset: Path, originals: Path):
    sources = {}
    for path in originals.glob('*/summary.json'):
        summary = json.loads(path.read_text())
        instance = summary.get('instance', {})
        row = instance.get('row_index')
        if row not in ROWS:
            continue
        if (instance.get('split') != 'train' or instance.get('dataset_sha256') != TRAIN_SHA256
                or summary.get('protocol', {}).get('id') != PROTOCOL
                or summary.get('status') != 'success' or summary.get('finish_reason') != 'stop'
                or summary.get('attempts') != 1 or row in sources):
            raise ValueError('Nonunique or incompatible B0 source')
        sources[row] = path
    if set(sources) != set(ROWS):
        raise ValueError('All three original B0 sources are required')
    cases = []
    for row in ROWS:
        start = perf_counter()
        instance = load_instance(dataset, split='train', row_index=row, expected_sha256=TRAIN_SHA256)
        plan_path = sources[row].parent / 'plan.txt'
        text = plan_path.read_bytes().decode('utf-8')
        parsed = parse_direct_v2(text, expected_days=instance.days)
        graph = import_b0(parsed, query=instance.query, references=instance.reference_information, original_text=text)
        feedback = verify(parsed, query=instance.query, reference_text=instance.reference_information)
        first = next((f for f in feedback if f.state == State.FAIL and f.scope), None)
        symptom = next((i for i in first.scope if graph.current()[i].kind != 'global'), None) if first else None
        interventions = []
        for strategy in STRATEGIES if symptom else ():
            proposal = propose(graph, strategy, symptom=symptom)
            preview = repair_prompt(query=instance.query, references=instance.reference_information,
                                    original_text=text, registry=graph, findings=feedback, intervention=proposal)
            # Same estimator as B0: canonical one-user-message JSON, plus 256+64.
            messages = [{'role': 'user', 'content': preview}]
            canonical = json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            estimated_input = len(canonical.encode()) + 256 + 64
            interventions.append(dict(asdict(proposal), prompt_version=REPAIR_PROMPT_VERSION,
                                      prompt_sha256=digest(preview),
                                      estimated_input_tokens=estimated_input,
                                      input_admission_within_proposed_cap=estimated_input <= proposal.budget.max_estimated_input_tokens))
        facts = asdict(query_facts(instance.query))
        facts['budget'] = str(facts['budget'])
        cases.append({
            'row_index': row, 'split': 'train', 'dataset_sha256': TRAIN_SHA256,
            'source_plan': str(plan_path.resolve()), 'source_plan_sha256': digest(text),
            'source_summary_sha256': digest(sources[row].read_bytes().decode('utf-8')),
            'query_sha256': digest(instance.query), 'reference_sha256': digest(instance.reference_information),
            'structure_valid': parsed.valid, 'query_facts': facts,
            'registry': asdict(graph), 'findings': [asdict(f) for f in feedback],
            'counts': dict(Counter(f.state.value for f in feedback)),
            'operational_state': recovery_state(feedback).value,
            'admission': 'offline_diagnostic_only_live_blocked',
            'symptom': symptom, 'interventions': interventions,
            'generative_artifacts': len(graph.current()) - 1,
            'offline_seconds': perf_counter() - start,
            'api_calls': 0, 'regenerated': 0, 'actual_reuse': None,
        })
    return {'protocol': 'rq0-pilot-v0.1-proposed', 'verifier': VERSION,
            'execution': 'offline_only_no_repairs', 'cases': cases}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path('data/travelplanner/train.csv'))
    parser.add_argument('--originals', type=Path, default=Path('results/diagnostics/b0_train12_live'))
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    # No network even if a future dependency accidentally adds a network path.
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline only')), patch(
            'socket.create_connection', side_effect=AssertionError('Offline only')):
        report = prepare(args.dataset, args.originals)
    args.output_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    with (args.output_dir / 'report.json').open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2)
        stream.write('\n')
    (args.output_dir / 'report.json').chmod(0o600)
    for case in report['cases']:
        print(f"train:{case['row_index']}: {case['counts']}; artifacts={case['generative_artifacts']}+1; fallback=global; api=0")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
