"""Train-only development check of verifier v2.1 against the consumed official train scores.

For every consumed train construction of cohorts v4.1-v4.3 (read-only replay, 0
calls), it compares:
- the operational budget state (v2.0 and v2.1) with the official ``valid_cost``;
- the operational outcome with the official full pass.

The official scores used here are offline train scores already written. This is
train development; validation scores are never read here. The acceptance criteria
were fixed in docs/phase_b_repair_design_20261111.md before running:
- no operational FAIL on an official full pass;
- no RECOVERED where the official ``valid_cost`` fails.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import decomposer_v40, cohort_profile_v41, cohort_profile_v42, cohort_profile_v43, verifier_v21
from autonomous_llm_planning.adapters.travelplanner.cohort_v43_validation import unknown_by_construction
from autonomous_llm_planning.core.engine import Engine
from autonomous_llm_planning.core.repair import outcome
from autonomous_llm_planning.rq0_v4_contracts import restore_registry

ROOT = Path(__file__).resolve().parents[1]
COHORTS = (('v4.1', cohort_profile_v41.TravelPlannerTaskGraphV41, ('D-fixed', 'D-auto'), 'results/rq0/v4_1'),
           ('v4.2', cohort_profile_v42.TravelPlannerTaskGraphV42, ('D-fixed', 'D-chain', 'D-auto'), 'results/rq0/v4_2'),
           ('v4.3', cohort_profile_v43.TravelPlannerTaskGraphV43, ('D-fixed', 'D-chain', 'D-auto'), 'results/rq0/v4_3'))


def states():
    for name, cls, conditions, root in COHORTS:
        official = json.loads((ROOT/root/'final/official/official-cohort-score.json').read_text())['per_row']
        collection = json.loads((ROOT/root/'final/collection.json').read_text())
        for row in collection['rows']:
            for condition in conditions:
                a = cls(int(row), condition)
                if not (a.live_root/'B'/'result.json').exists():
                    continue
                prepared = a.prepare(); result = Engine(a).replay(a.live_root/'B', prepared)
                if result['status'] != 'completed':
                    continue
                registry = restore_registry(result['snapshot'])
                v20 = a.verify(registry, prepared['public'])
                graph = a.graph_of(registry)
                v21 = verifier_v21.apply(json.loads(json.dumps(v20)), registry.current(), a.specification(registry),
                                         prepared['public']['reference_information'],
                                         owner=lambda i: decomposer_v40.owner(i, graph, a.caps))
                yield dict(cohort=name, condition=condition, row=int(row), official=official[condition][str(row)],
                           v20=v20, v21=v21)


def budget_state(report):
    return next((f['state'] for f in report['findings'] if f['id'] == 'budget'), 'NA')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    table = dict(budget_v20=Counter(), budget_v21=Counter(), outcome_v20=Counter(), outcome_v21=Counter())
    violations = []
    for s in states():
        cost = s['official']['hard']['valid_cost']['value']
        full = bool(s['official']['full_pass'])
        o20, o21 = outcome(s['v20'], unknown_by_construction), outcome(s['v21'], unknown_by_construction)
        table['budget_v20'][f'{budget_state(s["v20"])}|official_cost_{cost}'] += 1
        table['budget_v21'][f'{budget_state(s["v21"])}|official_cost_{cost}'] += 1
        table['outcome_v20'][f'{o20}|full_pass_{full}'] += 1
        table['outcome_v21'][f'{o21}|full_pass_{full}'] += 1
        if (o21 == 'FAIL' and full) or (o21 == 'RECOVERED' and cost is False):
            violations.append(dict(cohort=s['cohort'], condition=s['condition'], row=s['row'], outcome=o21, full_pass=full,
                                   official_cost=cost, budget=next(f for f in s['v21']['findings'] if f['id'] == 'budget')['evidence']))
    out = dict(scope='train only, consumed constructions v4.1-v4.3, read-only; development', verifier=verifier_v21.VERSION,
               tables={k: dict(sorted(v.items())) for k, v in table.items()}, acceptance_violations=violations,
               accepted=not violations, api_calls=0)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(out, indent=1, default=str)+'\n')
    print(json.dumps(dict(tables=out['tables'], violations=len(violations), accepted=out['accepted']), indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
