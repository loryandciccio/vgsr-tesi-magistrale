"""Cohort v4.3 (train, development): construction D-fixed vs D-chain vs D-auto with catalogue v4.3.

Same protocol rules as cohorts v4.0-v4.2 (one manifest frozen before any outcome,
authorized once by its canonical SHA-256; phase B only if A completed; rows
ascending, conditions rotated by row parity, concurrency 1, no retry, no
decomposer fallback); conditions rotated by row index modulo 3. Catalogue
``decomposer_v43`` in all three conditions. Fresh root ``results/rq0/v4_3``;
earlier records are never reused.
The official evaluator is run separately, offline, after freezing; never feedback.
"""
from ...core.engine import Engine
from ...core.repair import outcome
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_contracts import strict_json
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile
from .cohort_profile_v43 import CONDITIONS, COHORT_ROOT_RELATIVE, VERSION, TravelPlannerTaskGraphV43
from .cohort_v21 import ROWS, SYSTEMIC_ERRORS, _systemic
from .decomposer_v40 import legs_of, stays_of
from .decomposer_v40 import TaskGraphError
from .decomposer_v42 import below_floor, minimum_costs
from .decomposer_v43 import CATALOGUE, mode_of, validate_task_graph, visible_bundles
from ...operational_verifier_v2 import PublicReferences

UNKNOWN_BY_CONSTRUCTION = ('budget_cost_coverage', 'budget')


def unknown_by_construction(finding_id):
    return finding_id.startswith('timing:') or finding_id in UNKNOWN_BY_CONSTRUCTION


def cohort_root():
    return cohort_profile.RESULTS_ROOT/COHORT_ROOT_RELATIVE


def adapter(row, condition):
    return TravelPlannerTaskGraphV43(row, condition)


def condition_order(row):
    k = row % len(CONDITIONS)
    return CONDITIONS[k:]+CONDITIONS[:k]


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
    bound_B = {'D-fixed': 6, 'D-chain': 6, 'D-auto': 7}
    calls = sum(e['max_calls_A']+bound_B[e['condition']] for e in entries)
    return dict(version=VERSION, kind='COHORT_CONSTRUCTION_D_FIXED_VS_D_CHAIN_VS_D_AUTO', split='train', catalogue=CATALOGUE,
                conditions=list(CONDITIONS), rows=entries, status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                phase_B_rule="B protocol = Engine.build_protocol(prepared,'B',parent=replay(A)); run only if A completed",
                order='rows ascending; conditions rotated by row index mod 3; A then B; concurrency 1', retry=False,
                decomposer_retry=False, max_calls=calls, model='lab-qwen38', temperature=0, thinking_requested='off',
                continue_policy=('continue after a node-level invalid_output (including a rejected task graph); stop '
                                 'the cohort at the first systemic transport/credential error'),
                systemic_errors=list(SYSTEMIC_ERRORS), official_evaluator='offline after freeze; never feedback',
                purpose='development on train (v4.3 catalogue: v4.2 plus transport consistency and cost-aware producers): LLM task graph vs two fixed topologies',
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
    """Decomposer outcome with the v4.3 validator: shape and effective bundle visibility, or the rejection code."""
    record = next((r for r in result_a['records'] if r['identity'] == 'task_graph'), None)
    snapshot = {x['identity']: strict_json(x['value_json']) for x in result_a['snapshot']}
    if record is not None and record['validation'] != 'PASS':
        code = None
        try:
            content = strict_json(record['response']['content']) if record['response'] else None
            validate_task_graph(content, snapshot['specification'], snapshot['segments']['data']['days'])
        except TaskGraphError as error:
            code = error.code
        except ValueError:
            code = 'unparsable'
        return dict(valid=False, rejection=code)
    value = strict_json(record['artifact']['value_json']) if record is not None else snapshot.get('task_graph')
    if value is None:
        return None
    nodes = value['data']['nodes']; by_id = {n['id']: n for n in nodes}
    visible = visible_bundles(value, snapshot['specification'], snapshot['segments']['data']['days'])
    return dict(valid=True, nodes=len(nodes), types={t: sum(n['type'] == t for n in nodes) for t in
                ('transport', 'lodging', 'day_bundle', 'budget_allocation')},
                edges=sum(len(n['inputs']) for n in nodes),
                bundle_days=sorted(len(n['days']) for n in nodes if n['type'] == 'day_bundle'),
                bundle_chain=sum(1 for n in nodes if n['type'] == 'day_bundle' for r in n['inputs']
                                 if by_id[r[1:]]['type'] == 'day_bundle'),
                transport_links=sum(1 for n in nodes if n['type'] == 'transport' for r in n['inputs']
                                    if by_id[r[1:]]['type'] == 'transport'),
                visibility={k: dict(declared=d, effective=e) for k, (d, e) in visible.items()},
                added_by_closure=sum(len(e)-len(d) for d, e in visible.values()), graph=value['data'])


def transport_modes(export):
    """Modes per leg of the exported plan and the public conflict (self-driving with flight or taxi)."""
    modes = [mode_of(d['transportation']) for d in export['plan'] if d['transportation'] not in ('', '-')]
    return dict(modes=modes, conflict='self-driving' in modes and bool({'flight', 'taxi'} & set(modes)))


def budget_floor(prepared, result_b):
    """Deterministic floors and the categories where the executed budget ceiling is below them."""
    snapshot = {x['identity']: strict_json(x['value_json']) for x in result_b['snapshot']}
    if 'budget' not in snapshot:
        return None
    refs = PublicReferences(prepared['public']['reference_information'])
    floors = minimum_costs(refs, snapshot['segments']['data']['days'], snapshot['specification'],
                           snapshot['constraints']['constraints'])
    return dict(floors=floors, ceilings=snapshot['budget']['data'], below=below_floor(snapshot['budget'], floors))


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
                             metrics=result_b['cumulative_metrics'], budget_floor=budget_floor(prepared, result_b),
                             transport=transport_modes(result_b['export']) if result_b['export'] else None)
            elif result_a['status'] == 'completed':
                entry['status'] = 'B_not_run'
            else:
                entry['status'] = 'A_error'
            out['construction'].setdefault(str(row), {})[condition] = entry
    return out


def collection_receipt(path):
    import hashlib
    from pathlib import Path
    return dict(status='COHORT_V43_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                split='train', collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
