"""Cohort v3.0: frozen train method (v2.1 construction, v2.5 repair) on the 60 three-day validation rows.

Universe: the 60 validation rows with ``days == 3`` (metadata column). A row is
constructed only if the frozen LLM interpreter v3.0 produced a complete,
single-destination, closed-loop specification; every other row counts as not
delivered in the offline scoring. Construction and repair have their own
manifests, each frozen before any of its outcomes and authorized once by its
canonical SHA-256; the repair manifest is frozen after construction, from the
persisted S0. Validation is held out: the official evaluator only scores final
plans offline and is never feedback.
"""
from pathlib import Path

from ...core.engine import Engine
from ...core.repair import outcome
from ...core.repair_best_v25 import DiagnosedBestStateRepairEngine
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_contracts import restore_registry
from ...rq0_v4_runner import write_exclusive
from ...travelplanner import load_instance
from ...travelplanner_validation import VALIDATION_SHA256
from . import cohort_profile, cohort_profile_v25
from .cohort_profile_v25 import REPAIR_SUFFIX_V25
from .cohort_profile_v30 import (COHORT_ROOT_RELATIVE, REPAIR_VERSION, SPLIT, VERSION, TravelPlannerCohortV30,
                                 interpreted)
from .cohort_v21 import MAX_ROUNDS, REPAIR_ARMS, SYSTEMIC_ERRORS, arm_order, _systemic  # noqa: F401

UNIVERSE = tuple(range(0, 20))+tuple(range(60, 80))+tuple(range(120, 140))


def universe_check():
    path = cohort_profile.ROOT/'data/travelplanner/validation.csv'
    days = [load_instance(path, split=SPLIT, row_index=i, expected_sha256=VALIDATION_SHA256).days for i in range(180)]
    if tuple(i for i, d in enumerate(days) if d == 3) != UNIVERSE:
        raise ValueError('validation_universe_mismatch')
    return UNIVERSE


def eligibility_table(rows=UNIVERSE):
    return {row: interpreted(row)[1] for row in rows}


def eligible_rows(rows=UNIVERSE):
    return tuple(row for row, reason in eligibility_table(rows).items() if reason is None)


def cohort_root():
    return cohort_profile.RESULTS_ROOT/COHORT_ROOT_RELATIVE


def adapter(row):
    return TravelPlannerCohortV30(row)


def code_sha256():
    return dict(TravelPlannerCohortV30(UNIVERSE[0]).code_hashes(), **cohort_profile_v25.code_sha256())


# Construction ------------------------------------------------------------------------------------
def construction_manifest(rows=None):
    rows = eligible_rows() if rows is None else tuple(rows)
    entries = []
    for row in rows:
        a = adapter(row); engine = Engine(a)
        prepared = a.prepare()
        protocol = engine.build_protocol(prepared)
        entries.append(dict(row=row, prepared_sha256=checksum(prepared), protocol_A_sha256=checksum(protocol),
                            phase_directory=a.live_root_relative))
    return dict(version=VERSION, kind='COHORT_CONSTRUCTION', split=SPLIT, rows=entries, universe=list(UNIVERSE),
                not_constructed={str(r): reason for r, reason in eligibility_table().items() if reason},
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                phase_B_rule="B protocol = Engine.build_protocol(prepared,'B',parent=replay(A)); run only if A completed",
                order='rows ascending; A then B per row; concurrency 1', retry=False,
                max_calls=7*len(rows), output_reserved=10240*len(rows), model='lab-qwen38', temperature=0,
                thinking_requested='off', continue_policy=('continue after a node-level invalid_output; stop the cohort '
                                                           'at the first systemic transport/credential error'),
                systemic_errors=list(SYSTEMIC_ERRORS), official_evaluator='offline after freeze; never feedback',
                method='frozen train method: v2.1 construction catalogue; specification from interpreter v3.0',
                code_sha256=code_sha256(), root=COHORT_ROOT_RELATIVE)


def run_construction(manifest, *, authorized_manifest_sha256, accept_unverified_limits=False, log=print):
    if authorized_manifest_sha256 != checksum(manifest) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if manifest != construction_manifest(tuple(e['row'] for e in manifest['rows'])):
        raise ValueError('frozen_manifest_drift')
    cohort_root().mkdir(parents=True, mode=0o700, exist_ok=True)
    summary = []
    for entry in manifest['rows']:
        a = adapter(entry['row']); engine = Engine(a)
        prepared = a.prepare()
        pa = engine.build_protocol(prepared)
        if checksum(pa) != entry['protocol_A_sha256'] or checksum(prepared) != entry['prepared_sha256']:
            raise ValueError('frozen_row_protocol_drift')
        if (a.live_root/'A').exists():
            raise LedgerError('row_phase_already_consumed')
        result_a = engine.execute(prepared, pa, authorized_protocol_sha256=checksum(pa), accept_unverified_limits=True)
        row = dict(row=entry['row'], A=result_a['status'], A_error=result_a['error'], B=None, B_error=None)
        if result_a['status'] == 'completed':
            pb = engine.build_protocol(prepared, 'B', parent=engine.replay(a.live_root/'A', prepared))
            result_b = engine.execute(prepared, pb, authorized_protocol_sha256=checksum(pb), accept_unverified_limits=True)
            row.update(B=result_b['status'], B_error=result_b['error'],
                       outcome=outcome(result_b['verification'], a.unknown_by_construction) if result_b['verification'] else None,
                       calls=result_b['cumulative_metrics']['actual_model_calls'])
            systemic = _systemic(result_b)
        else:
            systemic = _systemic(result_a)
        summary.append(row); log(row)
        if systemic:
            log(dict(stopped='systemic_error', row=entry['row']))
            break
    record = dict(manifest_sha256=checksum(manifest), rows=summary)
    write_exclusive(cohort_root()/f'construction-run-{checksum(manifest)[:16]}.json', record)
    return record


def s0_of(row, prepared):
    a = adapter(row)
    return Engine(a).replay(a.live_root/'B', prepared)


# Repair (v2.5 method) ---------------------------------------------------------------------------
def repair_manifest(rows=None, *, max_rounds=MAX_ROUNDS):
    rows = eligible_rows() if rows is None else tuple(rows)
    entries = []
    for row in rows:
        a = adapter(row)
        if not (a.live_root/'B'/'result.json').exists():
            continue
        prepared = a.prepare()
        s0 = s0_of(row, prepared)
        if s0['status'] != 'completed' or not s0['verification']:
            continue
        state = outcome(s0['verification'], a.unknown_by_construction)
        if state == 'RECOVERED':
            entries.append(dict(row=row, s0_outcome=state, arms=[]))
            continue
        repair = DiagnosedBestStateRepairEngine(a)
        protocols = {arm: repair.build_protocol(prepared, s0, arm, max_rounds=max_rounds) for arm in REPAIR_ARMS+('RU',)}
        registry = restore_registry(s0['snapshot']); graph = Engine(a).graph(registry, True)
        aliased = (a.invalidation(registry, protocols['RU']['initial_targets'], graph)
                   == a.invalidation(registry, protocols['R0']['initial_targets'], graph))
        arms = [dict(arm=arm, protocol_sha256=checksum(protocols[arm]), targets=protocols[arm]['initial_targets'])
                for arm in arm_order(row)+(() if aliased else ('RU',))]
        entries.append(dict(row=row, s0_outcome=state, s0_result_sha256=checksum(s0), arms=arms,
                            RU='ALIASED_TO_R0_NOT_EXECUTED' if aliased else 'EXECUTED',
                            wallet=protocols['R0']['wallet']))
    calls = sum(e['wallet']['calls']*len(e['arms']) for e in entries if e['arms'])
    return dict(version=REPAIR_VERSION, kind='COHORT_REPAIR', split=SPLIT, rows=entries, max_rounds=max_rounds,
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', max_calls=calls, retry=False,
                order='rows ascending; arms rotated by row index; concurrency 1',
                feedback='operational verifier only; official evaluator never consulted',
                continue_policy='continue after arm-level errors; stop at the first systemic transport/credential error',
                s0_source=f'{COHORT_ROOT_RELATIVE} (live v3.0 construction, phase B)',
                method='repair v2.5 unchanged (best state, budget context, lodging/diversity, name diagnosis)',
                repair_suffix_sha256=checksum(REPAIR_SUFFIX_V25), code_sha256=code_sha256(), root=COHORT_ROOT_RELATIVE)


def run_repairs(manifest, *, authorized_manifest_sha256, log=print):
    if authorized_manifest_sha256 != checksum(manifest):
        raise ValueError('separate_authorization_required')
    rows = tuple(e['row'] for e in manifest['rows'])
    if manifest != repair_manifest(rows, max_rounds=manifest['max_rounds']):
        raise ValueError('frozen_manifest_drift')
    cohort_root().mkdir(parents=True, mode=0o700, exist_ok=True)
    summary = []

    def seal(stopped):
        write_exclusive(cohort_root()/f'repair-run-{checksum(manifest)[:16]}.json',
                        dict(manifest_sha256=checksum(manifest), rows=summary, stopped=stopped))

    for entry in manifest['rows']:
        a = adapter(entry['row']); repair = DiagnosedBestStateRepairEngine(a)
        prepared = a.prepare(); s0 = s0_of(entry['row'], prepared)
        for arm in entry['arms']:
            protocol = repair.build_protocol(prepared, s0, arm['arm'], max_rounds=manifest['max_rounds'])
            if checksum(protocol) != arm['protocol_sha256']:
                raise ValueError('frozen_arm_protocol_drift')
            result = repair.run(prepared, protocol, s0, authorization=checksum(protocol))
            row = dict(row=entry['row'], arm=arm['arm'], status=result['status'], error=result['error'],
                       outcome=result['outcome'], stop=result['stop_reason'], calls=result['metrics']['calls'])
            summary.append(row); log(row)
            if result['status'] == 'error' and result['error'] in SYSTEMIC_ERRORS:
                log(dict(stopped='systemic_error', row=entry['row'], arm=arm['arm']))
                seal(True)
                return summary
    seal(False)
    return summary


# Collection ------------------------------------------------------------------------------------
def collect(rows=UNIVERSE, *, b0_root=None):
    """Read-only replay over the whole universe (B0, S0, arms); ineligible rows are listed with their reason."""
    from ... import b0_v30
    out = dict(split=SPLIT, universe=list(rows), not_constructed={}, construction={}, repair={},
               b0=b0_v30.collect(rows, root=b0_root))
    for row, reason in eligibility_table(rows).items():
        if reason:
            out['not_constructed'][row] = reason
            continue
        a = adapter(row)
        if not (a.live_root/'B'/'result.json').exists():
            out['not_constructed'][row] = 'construction_not_completed'
            continue
        prepared = a.prepare(); s0 = s0_of(row, prepared)
        out['construction'][row] = dict(status=s0['status'], export=s0['export'],
                                        outcome=outcome(s0['verification'], a.unknown_by_construction) if s0['verification'] else None,
                                        metrics=s0['cumulative_metrics'])
        for arm in REPAIR_ARMS+('RU',):
            directory = a.repair_root/arm
            if (directory/'result.json').exists():
                result = DiagnosedBestStateRepairEngine(a).replay(directory, prepared, s0)
                out['repair'].setdefault(row, {})[arm] = dict(status=result['status'], outcome=result['outcome'],
                    export=result['export'], transitions=result['transitions'], metrics=result['metrics'],
                    stop=result['stop_reason'])
    return out


def collection_receipt(path):
    import hashlib
    return dict(status='COHORT_V30_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                split=SPLIT, collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
