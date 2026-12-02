"""Cohort v4.3 on validation (held out): the frozen v4.3 method, D-fixed vs D-chain vs D-auto.

Universe: the 60 three-day validation rows (``cohort_v30.UNIVERSE``), the only
single-destination rows of validation. Rows run: those the frozen v3.0 LLM
interpreter makes eligible (replayed, 0 new calls); the others are scored as not
delivered in every condition, as in the v3.0 cohort. Same protocol rules as the
train cohorts v4.0-v4.3: one manifest frozen before any outcome, authorized once
by its canonical SHA-256; phase B only if A completed; rows ascending,
conditions rotated by row index mod 3; concurrency 1; no retry, no decomposer
fallback. The manifest pre-registers the analysis (hypotheses, test, correction).
The official evaluator is run separately, offline, after freezing; never feedback.
"""
from ...core.engine import Engine
from ...core.repair import outcome
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile
from .cohort_profile_v43_validation import CONDITIONS, COHORT_ROOT_RELATIVE, SPLIT, VERSION, TravelPlannerTaskGraphV43Validation
from .cohort_v21 import SYSTEMIC_ERRORS, _systemic
from .cohort_v30 import UNIVERSE, eligibility_table, universe_check
from .cohort_v43 import budget_floor, task_graph_summary, transport_modes
from .decomposer_v40 import legs_of, stays_of
from .decomposer_v43 import CATALOGUE

UNKNOWN_BY_CONSTRUCTION = ('budget_cost_coverage', 'budget')


def unknown_by_construction(finding_id):
    return finding_id.startswith('timing:') or finding_id in UNKNOWN_BY_CONSTRUCTION


METHOD_FROZEN_FROM = dict(commit='3e9b043', train_manifest_sha256='f11e8ca7833429311f88ac67851fa780ef9cec1deb0084626bc5407d1c30b32a',
                          catalogue=CATALOGUE, note='decomposer_v40-v43 and cohort_profile_v40-v43 byte-identical to the train run')
ANALYSIS_PLAN = dict(
    universe='60 three-day validation rows; a row not run or without a plan is scored as not delivered (official evaluator)',
    primary_endpoint='official full pass per row (commonsense macro and hard macro, official functions, pinned commit)',
    hypotheses=dict(H1='D-chain vs D-fixed', H2='D-auto vs D-fixed', H3='D-auto vs D-chain'),
    test='exact two-sided sign test on discordant rows (McNemar exact), alpha 0.05, Holm correction over H1-H3',
    secondary=['commonsense micro and macro', 'hard macro', 'delivery', 'model calls',
               'descriptive and sign test vs the consumed v3.0 B0 (direct planning) and R0 (repair) on the same 60 rows'],
    no_post_hoc='no row exclusion, no rerun, no method change after this freeze')
REFERENCE = dict(collection='results/rq0/v3_0/repair_final/collection.json', conditions=['B0', 'S0', 'R0'],
                 use='read-only reference scored in the same offline evaluator run; never rerun')


def eligible_rows(rows=UNIVERSE):
    return tuple(row for row, reason in eligibility_table(rows).items() if reason is None)


def cohort_root():
    return cohort_profile.RESULTS_ROOT/COHORT_ROOT_RELATIVE


def adapter(row, condition):
    return TravelPlannerTaskGraphV43Validation(row, condition)


def condition_order(row):
    k = row % len(CONDITIONS)
    return CONDITIONS[k:]+CONDITIONS[:k]


def max_calls_B(route):
    """Upper bound of phase B producers for any valid task graph on ``route``."""
    return 1+len(legs_of(route))+len(stays_of(route))+len(route)


def construction_manifest(rows=None):
    rows = eligible_rows() if rows is None else tuple(rows)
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
    return dict(version=VERSION, kind='COHORT_VALIDATION_D_FIXED_VS_D_CHAIN_VS_D_AUTO', split=SPLIT, catalogue=CATALOGUE,
                conditions=list(CONDITIONS), rows=entries, status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                phase_B_rule="B protocol = Engine.build_protocol(prepared,'B',parent=replay(A)); run only if A completed",
                order='rows ascending; conditions rotated by row index mod 3; A then B; concurrency 1', retry=False,
                decomposer_retry=False, max_calls=calls, model='lab-qwen38', temperature=0, thinking_requested='off',
                continue_policy=('continue after a node-level invalid_output (including a rejected task graph); stop '
                                 'the cohort at the first systemic transport/credential error'),
                systemic_errors=list(SYSTEMIC_ERRORS), official_evaluator='offline after freeze; never feedback',
                purpose='held-out validation of the frozen v4.3 method: dependency structure and LLM decomposition',
                universe=list(universe_check()), ineligible={str(r): x for r, x in eligibility_table().items() if x},
                method_frozen_from=METHOD_FROZEN_FROM, analysis_plan=ANALYSIS_PLAN, reference=REFERENCE,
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


def collect(rows=None):
    """Read-only replay of every row and condition (rows: the eligible ones)."""
    rows = eligible_rows() if rows is None else tuple(rows)
    out = dict(split=SPLIT, version=VERSION, universe=list(UNIVERSE), rows=list(rows), conditions=list(CONDITIONS),
               construction={})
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
    return dict(status='COHORT_V43_VALIDATION_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                split=SPLIT, collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
