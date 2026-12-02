"""Cohort v2.3: repair arms R0/R1/R1-nc with budget context and a two-round wallet, on the live v2.1 S0.

Differences from v2.2 (see ``cohort_profile_v23``): budget context in the
feedback of transfers, lodging and day bundles, eligible public rooms for
lodging, and a wallet of max_rounds x generative producers (identical for every
arm) so that a second round fits. Construction is v2.1's (same functions, same
roots). The manifest is frozen before any v2.3 outcome is observed, authorized
once by its canonical SHA-256 and binds the SHA-256 of the v2.3 modules.
"""
from pathlib import Path

from ...core.engine import Engine
from ...core.repair import RepairEngine, outcome
from ...instrumented_planning import checksum
from ...rq0_v4_contracts import restore_registry
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile
from .cohort_profile_v21 import COHORT_ROOT_RELATIVE as CONSTRUCTION_ROOT_RELATIVE
from .cohort_profile_v23 import (REPAIR_ROOT_RELATIVE, REPAIR_SUFFIX_V23, REPAIR_VERSION,
                                 TravelPlannerCohortV23, code_sha256)
from .cohort_v21 import (MAX_ROUNDS, REPAIR_ARMS, ROWS, SYSTEMIC_ERRORS, arm_order,  # noqa: F401
                         construction_manifest, run_construction)

VERSION = REPAIR_VERSION


class RepairEngineV23(RepairEngine):
    """Same episode semantics; the wallet covers max_rounds full regenerations of every generative producer."""

    def build_protocol(self, prepared, s0, arm, *, qualification=False, max_rounds=MAX_ROUNDS):
        protocol = super().build_protocol(prepared, s0, arm, qualification=qualification, max_rounds=max_rounds)
        per_round = protocol['wallet']
        calls = per_round['calls']*max_rounds
        return dict(protocol, repair_version=VERSION, wallet=dict(
            calls=calls, output_reserved=per_round['output_reserved']*max_rounds,
            seconds=calls*self.engine.transport.REQUEST_SECONDS+60, transfer_between_arms=False,
            rule='max_rounds x generative producers, identical for every arm'))


def cohort_root():
    return cohort_profile.RESULTS_ROOT/REPAIR_ROOT_RELATIVE


def adapter(row):
    return TravelPlannerCohortV23(row)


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
        repair = RepairEngineV23(a)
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
                change_from_v22='budget_context feedback (all arms), eligible_accommodations for lodging, two-round wallet',
                repair_suffix_sha256=checksum(REPAIR_SUFFIX_V23), code_sha256=code_sha256(),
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
        a = adapter(entry['row']); repair = RepairEngineV23(a)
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
                result = RepairEngineV23(a).replay(directory, prepared, s0)
                out['repair'].setdefault(row, {})[arm] = dict(status=result['status'], outcome=result['outcome'],
                    export=result['export'], transitions=result['transitions'], metrics=result['metrics'],
                    stop=result['stop_reason'])
    return out


def collection_receipt(path):
    """Binds the replayed collection file for the external scorer (Python 3.10, no package import)."""
    import hashlib
    return dict(status='COHORT_V23_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)
