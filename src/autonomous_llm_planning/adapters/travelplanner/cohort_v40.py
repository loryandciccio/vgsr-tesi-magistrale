"""Cohort v4.0 (train, development): construction D-fixed vs D-auto with catalogue v4.0.

One manifest, frozen before any outcome and authorized once by its canonical
SHA-256, lists per row and condition the phase A protocol hash and the declared
rule "phase B = Engine.build_protocol(prepared, 'B', parent=replay(A)) only if A
completed". Rows: the 14 single-destination train rows of the v2.1 cohort.
Order: rows ascending; per row the two conditions in an order rotated by the row
index; concurrency 1; no retry. A rejected D-auto task graph is a recorded
decomposer failure (phase A error) and that row/condition gets no plan. The
official evaluator is run separately, offline, after freezing; never feedback.
"""
from ...core.engine import Engine
from ...core.repair import outcome
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_contracts import strict_json
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile
from .cohort_profile_v40 import CONDITIONS, COHORT_ROOT_RELATIVE, VERSION, TravelPlannerTaskGraphV40
from .cohort_v21 import ROWS, SYSTEMIC_ERRORS, _systemic
from .decomposer_v40 import CATALOGUE, TaskGraphError, legs_of, stays_of, validate_task_graph

UNKNOWN_BY_CONSTRUCTION = ('budget_cost_coverage', 'budget')


def unknown_by_construction(finding_id):
    return finding_id.startswith('timing:') or finding_id in UNKNOWN_BY_CONSTRUCTION


def cohort_root():
    return cohort_profile.RESULTS_ROOT/COHORT_ROOT_RELATIVE


def adapter(row, condition):
    return TravelPlannerTaskGraphV40(row, condition)


def condition_order(row):
    return CONDITIONS if row % 2 == 0 else tuple(reversed(CONDITIONS))


def max_calls_B(route):
    """Upper bound of phase B producers for any valid task graph on ``route``."""
    return 1+len(legs_of(route))+len(stays_of(route))+len(route)


def construction_manifest(rows=ROWS):
    entries = []
    for row in rows:
        for condition in condition_order(row):
            a = adapter(row, condition); engine = Engine(a)
            prepared = a.prepare()
            protocol = engine.build_protocol(prepared)
            entries.append(dict(row=row, condition=condition, prepared_sha256=checksum(prepared),
                                protocol_A_sha256=checksum(protocol), phase_directory=a.live_root_relative,
                                max_calls_A=protocol['max_calls']))
    # 3-day closed loop with one destination: 2 legs, 1 stay, 3 days.
    bound_B = dict(zip(CONDITIONS, (6, 7)))
    calls = sum(e['max_calls_A']+bound_B[e['condition']] for e in entries)
    return dict(version=VERSION, kind='COHORT_CONSTRUCTION_D_FIXED_VS_D_AUTO', split='train', catalogue=CATALOGUE,
                conditions=list(CONDITIONS), rows=entries, status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                phase_B_rule="B protocol = Engine.build_protocol(prepared,'B',parent=replay(A)); run only if A completed",
                order='rows ascending; conditions rotated by row parity; A then B; concurrency 1', retry=False,
                decomposer_retry=False, max_calls=calls, model='lab-qwen38', temperature=0, thinking_requested='off',
                continue_policy=('continue after a node-level invalid_output (including a rejected task graph); stop '
                                 'the cohort at the first systemic transport/credential error'),
                systemic_errors=list(SYSTEMIC_ERRORS), official_evaluator='offline after freeze; never feedback',
                purpose='development on train: does an LLM-generated task graph change construction quality and cost?',
                root=COHORT_ROOT_RELATIVE)


def run_construction(manifest, *, authorized_manifest_sha256, accept_unverified_limits=False, log=print):
    if authorized_manifest_sha256 != checksum(manifest) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if manifest != construction_manifest(tuple(dict.fromkeys(e['row'] for e in manifest['rows']))):
        raise ValueError('frozen_manifest_drift')
    cohort_root().mkdir(parents=True, mode=0o700, exist_ok=True)
    summary = []
    for entry in manifest['rows']:
        a = adapter(entry['row'], entry['condition']); engine = Engine(a)
        prepared = a.prepare(); pa = engine.build_protocol(prepared)
        if checksum(pa) != entry['protocol_A_sha256'] or checksum(prepared) != entry['prepared_sha256']:
            raise ValueError('frozen_row_protocol_drift')
        if (a.live_root/'A').exists():
            raise LedgerError('row_phase_already_consumed')
        result_a = engine.execute(prepared, pa, authorized_protocol_sha256=checksum(pa), accept_unverified_limits=True)
        row = dict(row=entry['row'], condition=entry['condition'], A=result_a['status'], A_error=result_a['error'],
                   A_failed_node=next((r['identity'] for r in result_a['records'] if r['validation'] == 'FAIL'), None),
                   B=None, B_error=None)
        systemic = _systemic(result_a)
        if result_a['status'] == 'completed':
            pb = engine.build_protocol(prepared, 'B', parent=engine.replay(a.live_root/'A', prepared))
            result_b = engine.execute(prepared, pb, authorized_protocol_sha256=checksum(pb), accept_unverified_limits=True)
            row.update(B=result_b['status'], B_error=result_b['error'], B_producers=pb['max_calls'],
                       outcome=outcome(result_b['verification'], unknown_by_construction) if result_b['verification'] else None,
                       calls=result_b['cumulative_metrics']['actual_model_calls'])
            systemic = _systemic(result_b)
        summary.append(row); log(row)
        if systemic:
            log(dict(stopped='systemic_error', row=entry['row'], condition=entry['condition']))
            break
    record = dict(manifest_sha256=checksum(manifest), rows=summary)
    write_exclusive(cohort_root()/f'construction-run-{checksum(manifest)[:16]}.json', record)
    return record


def task_graph_summary(a, prepared, result_a):
    """Decomposer outcome: the graph and its shape, or the Structural Validator code of a rejection."""
    record = next((r for r in result_a['records'] if r['identity'] == 'task_graph'), None)
    if record is None:
        snapshot = {x['identity']: x for x in result_a['snapshot']}
        value = strict_json(snapshot['task_graph']['value_json']) if 'task_graph' in snapshot else None
    elif record['validation'] == 'PASS':
        value = strict_json(record['artifact']['value_json'])
    else:
        code = None
        try:
            content = strict_json(record['response']['content']) if record['response'] else None
            snapshot = {x['identity']: strict_json(x['value_json']) for x in result_a['snapshot']}
            validate_task_graph(content, snapshot['specification'], snapshot['segments']['data']['days'])
        except TaskGraphError as error:
            code = error.code
        except ValueError:
            code = 'unparsable'
        return dict(valid=False, rejection=code)
    if value is None:
        return None
    nodes = value['data']['nodes']
    return dict(valid=True, nodes=len(nodes), types={t: sum(n['type'] == t for n in nodes) for t in
                ('transport', 'lodging', 'day_bundle', 'budget_allocation')},
                edges=sum(len(n['inputs']) for n in nodes),
                bundle_days=sorted(len(n['days']) for n in nodes if n['type'] == 'day_bundle'),
                bundle_chain=sum(1 for n in nodes if n['type'] == 'day_bundle' for r in n['inputs']
                                 if next(m for m in nodes if m['id'] == r[1:])['type'] == 'day_bundle'),
                graph=value['data'])


def collect(rows=ROWS):
    """Read-only replay of every row and condition."""
    out = dict(split='train', version=VERSION, rows=list(rows), conditions=list(CONDITIONS), construction={})
    for row in rows:
        for condition in CONDITIONS:
            a = adapter(row, condition); engine = Engine(a)
            if not (a.live_root/'A'/'result.json').exists():
                continue
            prepared = a.prepare()
            result_a = engine.replay(a.live_root/'A', prepared)
            entry = dict(A=result_a['status'], A_error=result_a['error'], task_graph=task_graph_summary(a, prepared, result_a),
                         status='not_run', export=None, outcome=None, metrics=result_a['cumulative_metrics'])
            if (a.live_root/'B'/'result.json').exists():
                result_b = engine.replay(a.live_root/'B', prepared)
                entry.update(status=result_b['status'], export=result_b['export'], B_error=result_b['error'],
                             outcome=outcome(result_b['verification'], unknown_by_construction) if result_b['verification'] else None,
                             findings={s: sorted(f['id'] for f in result_b['verification']['findings'] if f['mandatory'] and f['state'] == s)
                                       for s in ('FAIL', 'UNKNOWN')} if result_b['verification'] else None,
                             metrics=result_b['cumulative_metrics'])
            elif result_a['status'] == 'completed':
                entry['status'] = 'B_not_run'
            else:
                entry['status'] = 'A_error'
            out['construction'].setdefault(str(row), {})[condition] = entry
    return out


def collection_receipt(path):
    import hashlib
    from pathlib import Path
    return dict(status='COHORT_V40_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                split='train', collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
