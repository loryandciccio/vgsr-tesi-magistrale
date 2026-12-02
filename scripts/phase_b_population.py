"""Phase B populations: the consumed v4.3 constructions re-verified with operational verifier v2.1.

Read-only replay with 0 calls. The population is defined by the operational verifier
only: official scores are never read here. For each split and condition it lists the
delivered states that are not RECOVERED under v2.1, with their blocking finding
families.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import decomposer_v40, verifier_v21
from autonomous_llm_planning.adapters.travelplanner.cohort_profile_v43 import TravelPlannerTaskGraphV43
from autonomous_llm_planning.adapters.travelplanner.cohort_profile_v43_validation import TravelPlannerTaskGraphV43Validation
from autonomous_llm_planning.adapters.travelplanner.cohort_v43_validation import eligible_rows, unknown_by_construction
from autonomous_llm_planning.core.engine import Engine
from autonomous_llm_planning.core.repair import outcome, symptoms
from autonomous_llm_planning.rq0_v4_contracts import restore_registry

ROOT = Path(__file__).resolve().parents[1]
CONDITIONS = ('D-fixed', 'D-chain', 'D-auto')


def reverify(a):
    prepared = a.prepare(); result = Engine(a).replay(a.live_root/'B', prepared)
    if result['status'] != 'completed':
        return None
    registry = restore_registry(result['snapshot']); graph = a.graph_of(registry)
    report = verifier_v21.apply(a.verify(registry, prepared['public']), registry.current(), a.specification(registry),
                                prepared['public']['reference_information'],
                                owner=lambda i: decomposer_v40.owner(i, graph, a.caps))
    return report


def population(split):
    if split == 'train':
        rows = json.loads((ROOT/'results/rq0/v4_3/final/collection.json').read_text())['rows']
        make = TravelPlannerTaskGraphV43
    else:
        rows, make = eligible_rows(), TravelPlannerTaskGraphV43Validation
    out = {}
    for condition in CONDITIONS:
        states, families, outcomes = [], Counter(), Counter()
        for row in rows:
            a = make(int(row), condition)
            if not (a.live_root/'B'/'result.json').exists():
                outcomes['not_delivered'] += 1; continue
            report = reverify(a)
            if report is None:
                outcomes['not_delivered'] += 1; continue
            state = outcome(report, unknown_by_construction); outcomes[state] += 1
            if state != 'RECOVERED':
                blocking = sorted({f['id'].split(':')[0] for f in symptoms(report, unknown_by_construction)})
                families.update(blocking)
                states.append(dict(row=int(row), outcome=state, blocking=blocking))
        out[condition] = dict(outcomes=dict(outcomes), failed_states=states, blocking_families=dict(families))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    record = dict(verifier=verifier_v21.VERSION, official_scores_read=False, api_calls=0,
                  train=population('train'), validation=population('validation'))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=1)+'\n')
    for split in ('train', 'validation'):
        for c, v in record[split].items():
            print(split, c, v['outcomes'], v['blocking_families'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
