"""Cohort v2.1 (flight literal template) on train single-destination rows: D-fixed construction, then repair arms.

Two manifests, each frozen before any of its outcomes is observed and authorized
once by its canonical SHA-256 (an operator gate, not a signature):

1. construction: per row, phase A protocol hashes plus the declared rule
   "phase B = Engine.build_protocol(prepared, 'B', parent=replay(A)) only if A
   completed", executed sequentially with concurrency 1;
2. repair: per failed S0 (operational outcome not RECOVERED), arms R0, R1, R1-nc
   with identical wallets, in a rotated order fixed by the row index. RU is
   executed only when its targets differ from R0's; otherwise it is recorded as
   aliased (same targets, same feedback, same requests up to labels).

Rows: every zero-based train index whose query names one destination and is
compatible with the closed-loop rule. Train only: development, not a final
estimate. The official evaluator is run separately, offline, after freezing.
"""
from pathlib import Path

from ...core.engine import Engine
from ...core.repair import RepairEngine, outcome
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_contracts import restore_registry, strict_json
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile
from .cohort_profile_v21 import COHORT_ROOT_RELATIVE, VERSION, TravelPlannerCohortV21


ROWS = (0, 1, 2, 3, 4, 15, 16, 17, 18, 30, 31, 32, 33, 34)
REPAIR_ARMS = ('R0', 'R1', 'R1-nc')
MAX_ROUNDS = 2
# Any transport-level failure stops the cohort (cf. the v0.9.1 timeout): no further row is attempted.
SYSTEMIC_ERRORS = ('credential_unavailable_or_invalid', 'tls', 'tls_configuration', 'redirect', 'http',
                   'timeout', 'transport', 'deadline', 'response_too_large', 'phase_deadline_before_dispatch',
                   'local_or_persistence_failure', 'finalization_or_deadline_failure')


def cohort_root():
    return cohort_profile.RESULTS_ROOT/COHORT_ROOT_RELATIVE


def adapter(row):
    return TravelPlannerCohortV21(row)


def construction_manifest(rows=ROWS):
    entries = []
    for row in rows:
        a = adapter(row); engine = Engine(a)
        prepared = a.prepare()
        protocol = engine.build_protocol(prepared)
        entries.append(dict(row=row, prepared_sha256=checksum(prepared), protocol_A_sha256=checksum(protocol),
                            phase_directory=a.live_root_relative))
    calls = 7*len(rows)  # 3-day single-city closed loop: segments + 2 transfers + 1 lodging + 3 bundles
    return dict(version=VERSION, kind='COHORT_CONSTRUCTION', split='train', rows=entries,
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                phase_B_rule="B protocol = Engine.build_protocol(prepared,'B',parent=replay(A)); run only if A completed",
                order='rows ascending; A then B per row; concurrency 1', retry=False,
                max_calls=calls, output_reserved=10240*len(rows), model='lab-qwen38', temperature=0,
                thinking_requested='off', continue_policy=('continue after a node-level invalid_output; stop the cohort '
                                                           'at the first systemic transport/credential error'),
                systemic_errors=list(SYSTEMIC_ERRORS), official_evaluator='offline after freeze; never feedback',
                root=COHORT_ROOT_RELATIVE)


def _systemic(result):
    return result['status'] == 'error' and (result['error'] in SYSTEMIC_ERRORS or any(
        r.get('error') in SYSTEMIC_ERRORS for r in result['records']))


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


def arm_order(row):
    k = row % len(REPAIR_ARMS)
    return REPAIR_ARMS[k:]+REPAIR_ARMS[:k]


def repair_manifest(rows=ROWS, *, max_rounds=MAX_ROUNDS):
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
        repair = RepairEngine(a)
        protocols = {arm: repair.build_protocol(prepared, s0, arm, max_rounds=max_rounds) for arm in REPAIR_ARMS+('RU',)}
        # RU is an alias of R0 when both invalidate the same closure: same regenerations, same feedback rule.
        registry = restore_registry(s0['snapshot']); graph = Engine(a).graph(registry, True)
        aliased = (a.invalidation(registry, protocols['RU']['initial_targets'], graph)
                   == a.invalidation(registry, protocols['R0']['initial_targets'], graph))
        arms = [dict(arm=arm, protocol_sha256=checksum(protocols[arm]), targets=protocols[arm]['initial_targets'])
                for arm in arm_order(row)+(() if aliased else ('RU',))]
        entries.append(dict(row=row, s0_outcome=state, s0_result_sha256=checksum(s0), arms=arms,
                            RU='ALIASED_TO_R0_NOT_EXECUTED' if aliased else 'EXECUTED',
                            wallet=protocols['R0']['wallet']))
    calls = sum(e['wallet']['calls']*len(e['arms']) for e in entries if e['arms'])
    return dict(version=VERSION, kind='COHORT_REPAIR', split='train', rows=entries, max_rounds=max_rounds,
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', max_calls=calls, retry=False,
                order='rows ascending; arms rotated by row index; concurrency 1',
                feedback='operational verifier only; official evaluator never consulted',
                continue_policy='continue after arm-level errors; stop at the first systemic transport/credential error',
                root=COHORT_ROOT_RELATIVE)


def run_repairs(manifest, *, authorized_manifest_sha256, log=print):
    if authorized_manifest_sha256 != checksum(manifest):
        raise ValueError('separate_authorization_required')
    rows = tuple(e['row'] for e in manifest['rows'])
    if manifest != repair_manifest(rows, max_rounds=manifest['max_rounds']):
        raise ValueError('frozen_manifest_drift')
    summary = []
    for entry in manifest['rows']:
        a = adapter(entry['row']); repair = RepairEngine(a)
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
                write_exclusive(cohort_root()/f'repair-run-{checksum(manifest)[:16]}.json',
                                dict(manifest_sha256=checksum(manifest), rows=summary, stopped=True))
                return summary
    write_exclusive(cohort_root()/f'repair-run-{checksum(manifest)[:16]}.json',
                    dict(manifest_sha256=checksum(manifest), rows=summary, stopped=False))
    return summary


def collect(rows=ROWS):
    """Read-only replay of every persisted episode; candidates per condition for offline scoring."""
    out = dict(construction={}, repair={})
    for row in rows:
        a = adapter(row)
        if not (a.live_root/'B'/'result.json').exists():
            continue
        prepared = a.prepare(); s0 = s0_of(row, prepared)
        out['construction'][row] = dict(status=s0['status'], export=s0['export'],
                                        outcome=outcome(s0['verification'], a.unknown_by_construction) if s0['verification'] else None,
                                        metrics=s0['cumulative_metrics'])
        for arm in REPAIR_ARMS+('RU',):
            directory = a.repair_root/arm
            if (directory/'result.json').exists():
                result = RepairEngine(a).replay(directory, prepared, s0)
                out['repair'].setdefault(row, {})[arm] = dict(status=result['status'], outcome=result['outcome'],
                    export=result['export'], transitions=result['transitions'], metrics=result['metrics'],
                    stop=result['stop_reason'])
    return out


def collection_receipt(path):
    """Binds the replayed collection file for the external scorer (Python 3.10, no package import)."""
    import hashlib
    return dict(status='COHORT_V21_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
