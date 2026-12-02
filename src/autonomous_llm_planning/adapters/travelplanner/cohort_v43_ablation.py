"""Cohort v4.3 ablation on validation: dependency structure x deterministic node context (2x2).

The four cells:

|                      | without derived context | with derived context (frozen v4.3) |
|----------------------|-------------------------|------------------------------------|
| independent days     | D-fixed-nc (this run)   | D-fixed (consumed v4.3 validation) |
| chained days         | D-chain-nc (this run)   | D-chain (consumed v4.3 validation) |

Only the two ``-nc`` conditions are run. The other two cells are read, in read-only
mode, from the consumed v4.3 validation collection, with its hash fixed in the manifest,
and scored again in the same offline evaluator run. The rows, inputs, replayed
interpretation, ordering rule (rotation by row mod 2), concurrency, no-retry and
stop rules are those of the v4.3 validation cohort. The manifest pre-registers the
analysis. The official evaluator runs only offline, after the freeze, and is never
used as feedback.
"""
import hashlib
from pathlib import Path

from ...core.engine import Engine
from ...core.repair import outcome
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile
from .cohort_profile_v43_ablation import ABLATION, CONDITIONS, COHORT_ROOT_RELATIVE, VERSION, TravelPlannerTaskGraphV43Ablation
from .cohort_profile_v43_validation import SPLIT
from .cohort_v21 import SYSTEMIC_ERRORS, _systemic
from .cohort_v30 import UNIVERSE, eligibility_table, universe_check
from .cohort_v43 import budget_floor, task_graph_summary, transport_modes
from .cohort_v43_validation import METHOD_FROZEN_FROM, eligible_rows, unknown_by_construction
from .decomposer_v43 import CATALOGUE

REFERENCE = dict(
    collection='results/rq0/v4_3_validation/final/collection.json',
    collection_sha256='f1b6fcffaf29dea52922d7a7a972d941a6b7ea366852ac83fd68cda06f85f347',
    receipt='results/rq0/v4_3_validation/final/collection-receipt.json',
    receipt_sha256='0ec399700543e4c64f5797f7422c514b61dddde31f8edcab908819754bd241f7',
    conditions=['D-fixed', 'D-chain', 'D-auto'], manifest_sha256='adbd1d57372573b12c7d2affb4f427d616d43b7e532a365afa48b13e78d14690',
    use='consumed v4.3 validation cohort, read only; scored again in the same offline evaluator run; never rerun')
SECONDARY_REFERENCE = dict(collection='results/rq0/v3_0/repair_final/collection.json', conditions=['B0', 'R0'],
                           use='read-only, as in the v4.3 validation analysis')
ANALYSIS_PLAN = dict(
    universe='60 three-day validation rows; a row not run or without a plan is scored as not delivered (official evaluator)',
    primary_endpoint='official full pass per row (commonsense macro and hard macro, official functions, pinned commit)',
    hypotheses=dict(H4='D-chain vs D-chain-nc (effect of derived node context, chained topology)',
                    H5='D-chain-nc vs D-fixed-nc (effect of dependency structure without derived context)'),
    test='exact two-sided sign test on discordant rows (McNemar exact), alpha 0.05, Holm correction over H4-H5',
    secondary=['D-fixed vs D-fixed-nc (context effect, independent days)',
               'interaction, descriptive: (D-chain - D-fixed) minus (D-chain-nc - D-fixed-nc) in full passes',
               'D-chain-nc vs B0 (v3.0 direct planning), sign test, uncorrected',
               'commonsense micro and macro, hard macro, delivery, model calls, per-rule failure counts'],
    caveat=('the context cells were run in an earlier live session (same model alias, temperature 0, same inputs); '
            'paired rows, but not the same run'),
    no_post_hoc='no row exclusion, no rerun, no method change after this freeze')


def cohort_root():
    return cohort_profile.RESULTS_ROOT/COHORT_ROOT_RELATIVE


def adapter(row, condition):
    return TravelPlannerTaskGraphV43Ablation(row, condition)


def condition_order(row):
    k = row % len(CONDITIONS)
    return CONDITIONS[k:]+CONDITIONS[:k]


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
    bound_B = 6  # 3-day closed loop with one destination: 2 legs, 1 stay, 3 bundles (fixed topologies, no budget node)
    calls = sum(e['max_calls_A']+bound_B for e in entries)
    return dict(version=VERSION, kind='COHORT_ABLATION_STRUCTURE_X_DERIVED_CONTEXT', split=SPLIT, catalogue=CATALOGUE,
                conditions=list(CONDITIONS), ablation=ABLATION, rows=entries,
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                phase_B_rule="B protocol = Engine.build_protocol(prepared,'B',parent=replay(A)); run only if A completed",
                order='rows ascending; conditions rotated by row index mod 2; A then B; concurrency 1', retry=False,
                max_calls=calls, model='lab-qwen38', temperature=0, thinking_requested='off',
                continue_policy='continue after a node-level invalid_output; stop at the first systemic transport/credential error',
                systemic_errors=list(SYSTEMIC_ERRORS), official_evaluator='offline after freeze; never feedback',
                purpose='which part of the v4.3 gain is due to dependency edges and which to deterministic node context',
                universe=list(universe_check()), ineligible={str(r): x for r, x in eligibility_table().items() if x},
                method_frozen_from=METHOD_FROZEN_FROM, analysis_plan=ANALYSIS_PLAN, reference=REFERENCE,
                secondary_reference=SECONDARY_REFERENCE, root=COHORT_ROOT_RELATIVE)


def reference_intact(root=None):
    """The consumed v4.3 validation collection must be byte-identical to the one named in the manifest."""
    root = Path(__file__).resolve().parents[4] if root is None else Path(root)
    return all(hashlib.sha256((root/REFERENCE[k]).read_bytes()).hexdigest() == REFERENCE[k+'_sha256']
               for k in ('collection', 'receipt'))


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
    """Read-only replay of every row and ablation condition (rows: the eligible ones)."""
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
    return dict(status='COHORT_V43_ABLATION_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                split=SPLIT, collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
