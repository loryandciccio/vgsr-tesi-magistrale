"""Audit the full public train and freeze proposed nested cohorts; no inference."""
import argparse
from collections import Counter
from pathlib import Path

from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.operational_verifier_v2 import interpret_query
from autonomous_llm_planning.rq0_v4_contracts import task_spec
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning.rq0_v7_campaign import forecast
from autonomous_llm_planning.rq0_v7_interpreter import interpret
from autonomous_llm_planning.travelplanner import TRAIN_SHA256, load_instance

ROOT = Path(__file__).resolve().parents[1]


def audit(dataset):
    rows = []
    index = 0
    while True:
        try:
            sources = load_instance(dataset, split='train', row_index=index, expected_sha256=TRAIN_SHA256).planner_input()
        except IndexError:
            break
        query = sources['query']; legacy = interpret_query(query)
        try:
            task_spec(query); old = 'supported'; reason = None
        except ValueError as error:
            old = 'recognized_but_rejected' if legacy.grammar != 'unrecognized' else 'unrecognized'
            reason = str(error)
        spec = interpret(query)
        rows.append(dict(index=index, input_sha256=checksum(sources), reference_sha256=checksum(sources['reference_information']),
                         old_coverage=old, old_rejection=reason, specification=spec, estimate=forecast(spec)))
        index += 1
    return rows


def proposed_protocol(rows):
    # Predeclared complexity strata, no model outcomes or verifier feedback.
    cohorts = []
    for days, constrained in ((3, False), (5, False), (7, False), (3, True), (7, True)):
        pool = [r for r in rows if r['specification']['days'] == days and
                bool(r['specification']['constraints']) == constrained and r['specification']['status'] == 'complete']
        if constrained:
            pool.sort(key=lambda r: (-len(r['specification']['constraints']), r['index']))
        cohorts.append(pool[0]['index'])
    intermediate = list(cohorts)
    for days in (3, 5, 7):
        pool = [r['index'] for r in rows if r['specification']['days'] == days and r['index'] not in intermediate]
        intermediate.extend(pool[::max(1, len(pool)//4)][:4])
    intermediate = intermediate[:15]
    while len(intermediate) < 15:
        intermediate.append(next(r['index'] for r in rows if r['index'] not in intermediate))
    cohorts = dict(pilot=sorted(cohorts), intermediate=sorted(intermediate), full=[r['index'] for r in rows])
    estimates = {str(r['index']): r['estimate'] for r in rows}
    caps = {name: sum(estimates[str(i)]['common_grant_calls'] for i in indices) for name, indices in cohorts.items()}
    return dict(protocol_id='rq0-train-v0.7-proposed-dry-run', version='0.7', status='dry_run_only_not_authorized',
                execution_enabled=False, dataset_sha256=TRAIN_SHA256, split='train', cohorts=cohorts,
                selection='Fixed days/basic-vs-constrained strata; most constraints then lowest row for constrained pilot. Intermediate fixed within-duration index strides; full all rows. No outcome selection.',
                model=dict(id='lab-qwen38', temperature=0.0, max_tokens=1024, enable_thinking=False),
                retry=False, concurrency=1, input_sha256={str(r['index']): r['input_sha256'] for r in rows},
                stage_call_caps=caps, forecasts=estimates,
                budget=dict(node_input_units=250000, input_counter='utf8-json-bytes-plus-256-per-message-plus-64; estimate, not tokenizer/upper-bound',
                            node_output_tokens=1024, node_timeout_seconds=180, episode_seconds=18000,
                            campaign_seconds=caps['full']*180+len(rows)*300,
                            per_arm_calls='G actual generative topology count; B0 uses one of same grant, no padding',
                            paired_episode_calls='Shared initial G plus incremental <=G per arm',
                            phase_reservation='Before work reserve exact invalidated generative count; failed/stopped reservation not refunded',
                            stage_input_caps={s: n*250000 for s, n in caps.items()}, stage_output_caps={s:n*1024 for s,n in caps.items()}),
                context_limits=dict(input=None, output=None, total=None, evidence=None, counting_policy=None),
                arms=dict(B0='Independent official Direct prompt; mock placeholder outcome NOT_EVALUATED',
                          D0='DAG initial construction, no repair', R0='All generative decisions and conservative closure',
                          R1='One symptomatic generative node of prioritized mandatory FAIL',
                          R2='One closest recorded upstream generative input of same R1 symptom, lexical tie-break, not causal inference'),
                repair_admission='Complete query interpretation, accepted D0 contracts, at least one localizable mandatory FAIL, identifiable R1/R2 targets; no official feedback. Otherwise keep case and reason.',
                common_snapshot='One immutable D0 snapshot cloned for R0/R1/R2. Same feedback, action contracts, backbone, node prompts/settings, budgets/verifier. No inter-arm feedback or best-of.',
                action='Initial first public row. Choice and stay reconsider the first row meeting public minimum-night and party capacity checks, no price ranking. Other producers recompute; identical across arms.',
                stop='First technical error stops that arm; continue independent arms/cases. Campaign cap/deadline/admin interrupt stops run. Sending/uncertain nodes never resent; administrative stop before claim can resume.',
                metrics=['construction/structure/operational categorical outcomes', 'official NOT_EVALUATED until separate final scoring', 'resolved/new FAIL/UNKNOWN check slots',
                         'conditional recovery among initial failures and overall requested-case denominator', 'input/output/reasoning token null unless truly reported',
                         'actual calls=0 versus fixture dispatches and reservations', 'producer/verification seconds', 'invalidated/regenerated/reused', 'shared initial and incremental repair costs'],
                statistics='Future paired case bootstrap (seed 20261104, 2000 replicates, n>=5) and Wilson binary intervals; errors/UNKNOWN retained, complete-case and conservative analyses reported. No inferential CI on mocks.',
                progression='Reuse case/arm/node/version records in the same campaign namespace. Advance only after review: no integrity/ledger violations, unresolved parsing and coverage inventory accepted, budgets within caps, no selected-case replacement; never based on favorable recovery. Full validation only after method freeze, never repair oracle.',
                llm_interpreter='Not executed or needed for these core fields. Future separate structured interpreter node for residuals must retain verbatim evidence, independent checks, provenance, one counted call/output reservation, and updated forecasts/protocol; never silently enabled.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise ValueError('new_output_required')
    rows = audit(ROOT/'data/travelplanner/train.csv')
    args.output_dir.mkdir(parents=True, exist_ok=False)
    write_exclusive(args.output_dir/'audit.json', rows)
    write_exclusive(args.output_dir/'protocol.proposed.json', proposed_protocol(rows))
    summary = dict(total=len(rows), legacy=dict(Counter(r['old_coverage'] for r in rows)),
                   complete=sum(r['specification']['status'] == 'complete' for r in rows),
                   core_complete=sum(r['specification']['core_complete'] for r in rows))
    write_exclusive(args.output_dir/'audit-summary.json', summary)
    lines = ['# Public train query audit — no labels/evaluator', '',
             '| Index | Days | Origin | Requested destination/region | Cities | Party | USD | Constraints | Status/reason |',
             '|---:|---:|---|---|---:|---:|---:|---|---|']
    for row in rows:
        s = row['specification']; rules = '; '.join(str(c['value']) for c in s['constraints'])
        reason = ', '.join(u['kind'] for u in s['unknowns']) or 'complete span interpretation'
        lines.append(f"| {row['index']} | {s['days']} | {s['origin']} | {s['destinations'] or s['region']} | {s['city_count']} | {s['party']} | {s['budget_usd']} | {rules} | {reason} |")
    with (args.output_dir/'audit.md').open('x') as stream:
        stream.write('\n'.join(lines)+'\n')
    print(summary)


if __name__ == '__main__':
    main()
