"""Phase B held-out test: candidate-based cost-aware repair (core.repair_v30) on the v4.3 validation substrate.

Method frozen after the train pilot (docs/phase_b_train_pilot_live_20261111.md), with no
changes induced by its outcomes. Choices approved by the owner
(docs/phase_b_repair_design_20261111.md, decisions (a)-(e)):

* **States**: every delivered validation v4.3 construction that operational verifier
  v2.1 classifies as not RECOVERED (75 at freeze time: D-fixed 42, D-chain 17, D-auto 16).
  The population is defined by the operational verifier only; there are no injections
  on validation and official scores are not read.
* **Arms**: R0, R1, R4, R5, with a wallet of 12 generative calls each. The order is
  rotated by state index mod 4.
* **Pre-registered analysis** (``ANALYSIS``): a single primary endpoint, the official full
  pass of the final delivered state, R5 vs R4. Secondary contrasts use Holm; strata
  are descriptive.
* **Execution**: concurrency 1, no retry, a new ledger per episode, stop at the first
  systemic transport/credential error. The official evaluator runs only offline
  afterwards, on the frozen exports, and is never used as feedback.
"""
import hashlib
from pathlib import Path

from ...core.engine import Engine
from ...core.repair import outcome
from ...core.repair_v30 import CandidateRepairEngine, VERSION as ENGINE_VERSION
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_contracts import restore_registry
from ...rq0_v4_runner import write_exclusive
from . import verifier_v21
from .cohort_profile_v43_validation import TravelPlannerTaskGraphV43Validation
from .cohort_v21 import SYSTEMIC_ERRORS, _systemic
from .cohort_v43_validation import eligible_rows, unknown_by_construction
from .repair_profile_v43 import REPAIR_VERSION, TravelPlannerRepairV43Validation
from . import cohort_profile

VERSION = 'tp-phase-b-validation-test-v1'
CAMPAIGN = 'validation_test'
ROOT_RELATIVE = f'results/rq0/phase_b/{CAMPAIGN}'
ARMS = ('R0', 'R1', 'R4', 'R5')
WALLET = 12
CONDITIONS = ('D-fixed', 'D-chain', 'D-auto')
TRAIN_PILOT_MANIFEST_SHA256 = '6b04b5dca6642dca454b6fea8166d420eb3732840b49e62b96f9918fc941e072'
ANALYSIS = dict(
    unit='failed state (validation row x construction condition); every arm starts from the same sealed S0',
    primary=dict(contrast='R5 vs R4', endpoint='official full pass of the final delivered export',
                 test='exact two-sided sign test on discordant states', alpha=0.05,
                 note='not-completed episodes count as not passing'),
    secondary=dict(contrasts=['R4 vs R1', 'R1 vs R0', 'R5 vs R0'], endpoint='official full pass',
                   test='exact two-sided sign test', correction='Holm over the three secondary contrasts', alpha=0.05),
    descriptive=['full pass per arm and per stratum (D-fixed, D-chain, D-auto; blocking family)',
                 'operational recovery within b calls, b in {2, 4, 6, 8, 10, 12} (anytime trace)',
                 'generative calls and output tokens per arm; calls to recovery',
                 'regressions: official rules passed by S0 and failed by the final state',
                 'agreement between operational outcome and official full pass',
                 'share of states where P0 and P1 choose a different first candidate',
                 'RQ0: share of states recovered by R4 or R5 and not by R1, exact 95% interval'],
    endpoint_scope='official evaluator offline after the run, on frozen exports; never feedback')


def root():
    return cohort_profile.RESULTS_ROOT/ROOT_RELATIVE


def base_s0(row, condition):
    base = TravelPlannerTaskGraphV43Validation(row, condition); prepared = base.prepare()
    return base, prepared, Engine(base).replay(base.live_root/'B', prepared)


def load_state(row, condition):
    base, prepared, s0 = base_s0(row, condition)
    return TravelPlannerRepairV43Validation(row, condition, campaign=CAMPAIGN), prepared, s0


def states(rows=None):
    """(row, condition) of every failed validation state, conditions in fixed order, rows ascending."""
    rows = eligible_rows() if rows is None else tuple(rows)
    out = []
    for condition in CONDITIONS:
        for row in rows:
            base = TravelPlannerTaskGraphV43Validation(row, condition)
            if not (base.live_root/'B'/'result.json').exists():
                continue
            adapter, prepared, s0 = load_state(row, condition)
            if s0['status'] != 'completed':
                continue
            state = outcome(adapter.verify(restore_registry(s0['snapshot']), prepared['public']), unknown_by_construction)
            if state != 'RECOVERED':
                out.append((row, condition))
    return out


def episode_order(index):
    k = index % len(ARMS)
    return ARMS[k:]+ARMS[:k]


def manifest(rows=None):
    rows = eligible_rows() if rows is None else tuple(rows)
    entries = []
    for index, (row, condition) in enumerate(states(rows)):
        adapter, prepared, s0 = load_state(row, condition)
        engine = CandidateRepairEngine(adapter)
        for arm in episode_order(index):
            protocol = engine.build_protocol(prepared, s0, arm, wallet_calls=WALLET)
            entries.append(dict(index=index, row=row, condition=condition, arm=arm, s0_sha256=checksum(s0),
                                protocol_sha256=checksum(protocol), phase_directory=f'{adapter.repair_root_relative}/{arm}',
                                initial_first_candidate=protocol['initial_candidates'][0] if protocol['initial_candidates'] else None))
    return dict(version=VERSION, kind='PHASE_B_VALIDATION_TEST_REPAIR', split='validation', engine=ENGINE_VERSION,
                repair_profile=REPAIR_VERSION, verifier=verifier_v21.VERSION, rows=list(rows), arms=list(ARMS),
                wallet_calls=WALLET, entries=entries, max_calls=WALLET*len(entries),
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', retry=False, concurrency=1, model='lab-qwen38',
                temperature=0, thinking_requested='off', order='states in fixed order; arms rotated by state index mod 4',
                continue_policy='continue after node-level invalid outputs; stop at the first systemic transport/credential error',
                systemic_errors=list(SYSTEMIC_ERRORS), injections=False, population='operational verifier v2.1 only',
                method_frozen_after=dict(train_pilot_manifest_sha256=TRAIN_PILOT_MANIFEST_SHA256,
                                         changes_from_pilot='none'),
                analysis=ANALYSIS,
                official_evaluator='offline after the run on the frozen exports; never feedback',
                purpose='held-out test of RQ2 (R5 vs R4), with RQ1/RQ0 secondaries', root=ROOT_RELATIVE)


def _execute(frozen, entries, record_sha, log):
    summary = []
    for entry in entries:
        adapter, prepared, s0 = load_state(entry['row'], entry['condition'])
        engine = CandidateRepairEngine(adapter)
        protocol = engine.build_protocol(prepared, s0, entry['arm'], wallet_calls=WALLET)
        if checksum(protocol) != entry['protocol_sha256'] or checksum(s0) != entry['s0_sha256']:
            raise ValueError('frozen_episode_drift')
        if (adapter.repair_root/entry['arm']).exists():
            raise LedgerError('episode_already_consumed')
        result = engine.run(prepared, protocol, s0, authorization=checksum(protocol))
        row = dict(index=entry['index'], row=entry['row'], condition=entry['condition'], arm=entry['arm'],
                   status=result['status'], error=result['error'], stop=result['stop_reason'],
                   initial=result['initial_outcome'], outcome=result['outcome'], calls=result['metrics']['calls'],
                   recovered_at=result['recovered_at_calls'])
        summary.append(row); log(row)
        if _systemic(result):
            log(dict(stopped='systemic_error', index=entry['index'], arm=entry['arm']))
            break
    record = dict(manifest_sha256=record_sha, parent_manifest_sha256=checksum(frozen), episodes=summary)
    write_exclusive(root()/f'run-{record_sha[:16]}.json', record)
    return record


def run(frozen, *, authorized_manifest_sha256, accept_unverified_limits=False, log=print):
    if authorized_manifest_sha256 != checksum(frozen) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if frozen != manifest(frozen['rows']):
        raise ValueError('frozen_manifest_drift')
    return _execute(frozen, frozen['entries'], checksum(frozen), log)


def consumed(entry):
    adapter = TravelPlannerRepairV43Validation(entry['row'], entry['condition'], campaign=CAMPAIGN)
    return (adapter.repair_root/entry['arm']).exists()


def continuation(frozen, previous_runs):
    """Continuation of a stopped run: the episodes of the frozen manifest never started, unchanged.

    Every consumed episode (completed or stopped by an error, such as a timeout) stays
    consumed and is never rerun; in the pre-registered analysis a not-completed episode
    counts as not passing. Protocols, S0s, arms, order, wallet and analysis are those of
    the parent manifest, bound by its hash.
    """
    parent = checksum(frozen)
    done = [dict(index=e['index'], row=e['row'], condition=e['condition'], arm=e['arm'], status=e['status'],
                 error=e['error']) for r in previous_runs for e in r['episodes']]
    if any(r['manifest_sha256'] not in (parent,) and r.get('parent_manifest_sha256') != parent for r in previous_runs):
        raise ValueError('run_record_of_another_manifest')
    keys = {(e['index'], e['arm']) for e in done}
    for e in frozen['entries']:
        if ((e['index'], e['arm']) in keys) != consumed(e):
            raise ValueError('run_records_and_consumed_directories_disagree')
    entries = [e for e in frozen['entries'] if (e['index'], e['arm']) not in keys]
    return dict(version=VERSION+'-continuation-1', kind='PHASE_B_VALIDATION_TEST_CONTINUATION', split='validation',
                parent_manifest_sha256=parent, consumed=done, entries=entries, max_calls=WALLET*len(entries),
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', retry=False, concurrency=1,
                rerun_of_consumed=False, analysis='parent manifest (unchanged); not-completed episodes count as not passing',
                continue_policy=frozen['continue_policy'], systemic_errors=frozen['systemic_errors'], root=ROOT_RELATIVE)


def run_continuation(frozen, cont, *, authorized_continuation_sha256, accept_unverified_limits=False, log=print):
    if authorized_continuation_sha256 != checksum(cont) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if cont['parent_manifest_sha256'] != checksum(frozen) or frozen != manifest(frozen['rows']):
        raise ValueError('frozen_manifest_drift')
    parent = {(e['index'], e['arm']): e for e in frozen['entries']}
    if any(parent.get((e['index'], e['arm'])) != e for e in cont['entries']):
        raise ValueError('continuation_entry_not_in_parent')
    todo, done = ({(e['index'], e['arm']) for e in cont[k]} for k in ('entries', 'consumed'))
    if todo & done or len(todo | done) != len(frozen['entries']) or any(consumed(e) for e in cont['entries']):
        raise ValueError('continuation_does_not_partition_parent')
    return _execute(frozen, cont['entries'], checksum(cont), log)


def collect(frozen):
    """Read-only replay of every episode of the frozen manifest; exports for offline scoring."""
    out = dict(version=VERSION, split='validation', manifest_sha256=checksum(frozen), episodes=[])
    for entry in frozen['entries']:
        adapter, prepared, s0 = load_state(entry['row'], entry['condition'])
        directory = adapter.repair_root/entry['arm']
        if not (directory/'result.json').exists():
            out['episodes'].append(dict(entry, source='natural', status='not_run', s0_export=s0['export'])); continue
        result = CandidateRepairEngine(adapter).replay(directory, prepared, s0)
        out['episodes'].append(dict(entry, source='natural', status=result['status'], error=result['error'],
                                    stop=result['stop_reason'], initial=result['initial_outcome'], outcome=result['outcome'],
                                    export=result['export'], s0_export=s0['export'], trace=result['trace'],
                                    recovered_at=result['recovered_at_calls'],
                                    rounds=[dict(round=r['round'], targets=r['candidate']['targets'], cost=r['candidate']['cost'],
                                                 utility=r['candidate']['utility'], decision=r['decision']) for r in result['rounds']],
                                    metrics=result['metrics']))
    return out


def collection_receipt(path):
    return dict(status='PHASE_B_VALIDATION_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                split='validation', collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)


__all__ = ('ANALYSIS', 'ARMS', 'VERSION', 'WALLET', 'collect', 'continuation', 'manifest', 'run', 'run_continuation', 'states')
