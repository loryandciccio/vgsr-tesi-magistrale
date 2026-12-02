"""Cohort v2.4: repair arms R0/R1/R1-nc with best-state acceptance, on the live v2.1 S0.

Differences from v2.3 (see ``cohort_profile_v24`` and ``core.repair_best``): a
round is kept only if it does not worsen the operational score, every round
starts from and the episode delivers the best state, an invalid output discards
the round instead of ending the arm, plus the lodging and diversity rules.
Wallet (max_rounds x generative producers), S0, arms and verifier are v2.3's.
The manifest is frozen before any v2.4 outcome is observed, authorized once by
its canonical SHA-256 and binds the SHA-256 of the v2.4 modules.
"""
from pathlib import Path

from ...core.engine import Engine
from ...core.repair import outcome
from ...core.repair_best import BestStateRepairEngine
from ...instrumented_planning import checksum
from ...rq0_v4_contracts import restore_registry
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile
from .cohort_profile_v21 import COHORT_ROOT_RELATIVE as CONSTRUCTION_ROOT_RELATIVE
from .cohort_profile_v24 import (REPAIR_ROOT_RELATIVE, REPAIR_SUFFIX_V24, REPAIR_VERSION,
                                 TravelPlannerCohortV24, code_sha256)
from .cohort_v21 import (MAX_ROUNDS, REPAIR_ARMS, ROWS, SYSTEMIC_ERRORS, arm_order,  # noqa: F401
                         construction_manifest, run_construction)

VERSION = REPAIR_VERSION


def cohort_root():
    return cohort_profile.RESULTS_ROOT/REPAIR_ROOT_RELATIVE


def adapter(row):
    return TravelPlannerCohortV24(row)


def s0_of(row, prepared):
    a = adapter(row)
    return Engine(a).replay(a.live_root/'B', prepared)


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
        repair = BestStateRepairEngine(a)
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
    return dict(version=VERSION, kind='COHORT_REPAIR', split='train', rows=entries, max_rounds=max_rounds,
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', max_calls=calls, retry=False,
                order='rows ascending; arms rotated by row index; concurrency 1',
                feedback='operational verifier only; official evaluator never consulted',
                continue_policy='continue after arm-level errors; stop at the first systemic transport/credential error',
                s0_source=f'{CONSTRUCTION_ROOT_RELATIVE} (live v2.1 construction, phase B)',
                change_from_v23=('best-state acceptance engine (core.repair_best); lodging never "-" with eligible rooms '
                                 '(within_available); names_used_on_other_days in context arms; previous_attempt feedback'),
                repair_suffix_sha256=checksum(REPAIR_SUFFIX_V24), code_sha256=code_sha256(),
                root=REPAIR_ROOT_RELATIVE)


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
        a = adapter(entry['row']); repair = BestStateRepairEngine(a)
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
                result = BestStateRepairEngine(a).replay(directory, prepared, s0)
                out['repair'].setdefault(row, {})[arm] = dict(status=result['status'], outcome=result['outcome'],
                    export=result['export'], transitions=result['transitions'], metrics=result['metrics'],
                    stop=result['stop_reason'])
    return out


def collection_receipt(path):
    """Binds the replayed collection file for the external scorer (Python 3.10, no package import)."""
    import hashlib
    return dict(status='COHORT_V24_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
