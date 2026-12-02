"""Phase B train pilot v2: repair profile v3.1 (envelope) on the states of the v3.0 train pilot.

Development only: train rows, never validation. Purpose: measure how the contrasts of
the v3.0 pilot change once regenerated outputs are no longer discarded for
``artifact_version`` (audit of 2026-11-15, ``repair_profile_v43_envelope``).

* **States**: exactly those of the v3.0 pilot (``phase_b_pilot.states``), in the same
  order, with the same sealed S0s. Injected S0s are read from the v3.0 pilot root and
  never rewritten; each must equal the S0 rebuilt now. When the frozen v3.0 manifest is
  supplied as ``parent``, every state and S0 hash must match it, and the manifest
  records for R1/R4/R5 whether the first candidate equals the one frozen in v3.0.
* **Arms**: R1, R4, R5, wallet 12, rotated by state index mod 3: the arms and the
  episode order of the v3.0 pilot, which is therefore the direct comparator. R3 is
  not run: its fixed order (number of targets, then topological position) picks the
  same first candidate as P0 in 42 of 42 states (the most upstream single producer),
  so it would not separate "cheap candidates first" from the cost-aware order.
* **Method**: engine ``core.repair_v30`` unchanged; prompts, suffix, feedback,
  candidates, screening, ordering and verifier are those of v3.0. Only the envelope
  normalization differs, so requests are byte-identical to v3.0 for the same state.
* **Analysis** (``ANALYSIS``, fixed here before any outcome): descriptive, no
  pre-registered claim. The comparison with the v3.0 pilot is across sessions, and
  identical requests at temperature 0 gave different outputs in 68 of 822 pairs of the
  validation test.
* **Execution**: concurrency 1, no retry, a new ledger per episode, stop at the first
  systemic transport/credential error. The official evaluator runs only offline
  afterwards, on the frozen exports, and is never used as feedback.
"""
import hashlib
from pathlib import Path

from ...core.repair_v30 import CandidateRepairEngine, VERSION as ENGINE_VERSION
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_contracts import strict_json
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile, injection_v1, phase_b_pilot as v30, verifier_v21
from .cohort_v21 import SYSTEMIC_ERRORS, _systemic
from .repair_profile_v43_envelope import ENVELOPE_RULE, REPAIR_VERSION, TravelPlannerRepairV43Envelope

VERSION = 'tp-phase-b-train-pilot-v2-envelope'
CAMPAIGN = 'train_envelope'
ROOT_RELATIVE = f'results/rq0/phase_b/{CAMPAIGN}'
ARMS = v30.ARMS
SHARED_ARMS = ARMS
WALLET = v30.WALLET
PARENT_MANIFEST_SHA256 = '6b04b5dca6642dca454b6fea8166d420eb3732840b49e62b96f9918fc941e072'
CODE_FILES = ('core/repair_v30.py', 'adapters/travelplanner/repair_profile_v43.py',
              'adapters/travelplanner/repair_profile_v43_envelope.py', 'adapters/travelplanner/phase_b_pilot.py',
              'adapters/travelplanner/phase_b_pilot_v31.py', 'adapters/travelplanner/injection_v1.py',
              'adapters/travelplanner/verifier_v21.py')
ANALYSIS = dict(
    status='descriptive development pilot on train; no pre-registered test and no held-out claim',
    unit='failed state (train row x construction condition x source); every arm starts from the same sealed S0',
    engineering_check='rounds discarded with validator reason output_identity_version_status: expected 0',
    endpoint='official full pass of the final delivered export, scored offline; not-completed episodes count as not passing',
    contrasts=['R5 vs R4', 'R5 vs R1', 'R4 vs R1'],
    tests='exact two-sided sign test per state and per train row (sign of the summed difference over the states of a row); '
          'reported for orientation only',
    descriptive=['full pass and calls per arm, per source (natural, injected) and per condition',
                 'rounds per decision (accepted, rejected, discarded) and per candidate cost',
                 'operational recovery within b calls, b in {2, 4, 6, 8, 10, 12}',
                 'stop reasons per arm (wallet actually usable by single-candidate arms)',
                 'same arm, v3.1 vs v3.0 pilot on the same state: wins, losses'],
    limits=['42 states from 14 train rows; states of one row are not independent',
            'v3.1 vs v3.0 is a comparison across sessions, not a paired randomized contrast',
            'temperature 0 is not deterministic on this endpoint; one run per episode'])


def root():
    return cohort_profile.RESULTS_ROOT/ROOT_RELATIVE


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def load_state(source, row, condition):
    """(v3.1 repair adapter, prepared, S0); injected S0s come read-only from the v3.0 pilot root."""
    base, prepared, s0 = v30.base_s0(row, condition)
    adapter = TravelPlannerRepairV43Envelope(row, condition, campaign=f'{CAMPAIGN}/{source}')
    if source == 'natural':
        return adapter, prepared, s0
    rebuilt = injection_v1.injected_s0(source, adapter, base, s0, prepared)
    stored = strict_json(v30.s0_path(source, row, condition).read_text())
    if rebuilt is None or checksum(stored) != checksum(rebuilt):
        raise ValueError('injected_s0_drift')
    return adapter, prepared, stored


def episode_order(index):
    k = index % len(ARMS)
    return ARMS[k:]+ARMS[:k]


def _comparator(parent, entries):
    """Binding to the frozen v3.0 pilot: same states and S0s; first candidates of the shared arms."""
    if parent is None:
        return None
    old = {(e['source'], e['row'], e['condition'], e['arm']): e for e in parent['entries']}
    key = lambda e: (e['source'], e['row'], e['condition'])
    if {key(e) for e in entries} != {k[:3] for k in old}:
        raise ValueError('states_differ_from_v30_pilot')
    shared = [e for e in entries if e['arm'] in SHARED_ARMS]
    if any(e['s0_sha256'] != old[key(e)+(e['arm'],)]['s0_sha256'] for e in shared):
        raise ValueError('s0_differs_from_v30_pilot')
    same = sum(e['initial_first_candidate'] == old[key(e)+(e['arm'],)]['initial_first_candidate'] for e in shared)
    return dict(manifest_sha256=checksum(parent), version=parent['version'], repair_profile=parent['repair_profile'],
                states=len({key(e) for e in entries}), shared_arms=list(SHARED_ARMS), shared_episodes=len(shared),
                same_s0=True, same_first_candidate=same)


def manifest(rows=None, *, parent=None):
    rows = v30.train_rows() if rows is None else tuple(rows)
    entries = []
    for index, (source, row, condition) in enumerate(v30.states(rows)):
        if source != 'natural' and not v30.s0_path(source, row, condition).exists():
            continue  # v3.0 skipped a state whose injection was not applicable
        adapter, prepared, s0 = load_state(source, row, condition)
        engine = CandidateRepairEngine(adapter)
        for arm in episode_order(index):
            protocol = engine.build_protocol(prepared, s0, arm, wallet_calls=WALLET)
            entries.append(dict(index=index, source=source, row=row, condition=condition, arm=arm,
                                s0_sha256=checksum(s0), protocol_sha256=checksum(protocol),
                                phase_directory=f'{adapter.repair_root_relative}/{arm}',
                                initial_first_candidate=protocol['initial_candidates'][0] if protocol['initial_candidates'] else None,
                                injection=s0.get('injection')))
    return dict(version=VERSION, kind='PHASE_B_TRAIN_PILOT_V2_ENVELOPE_REPAIR', split='train', engine=ENGINE_VERSION,
                repair_profile=REPAIR_VERSION, envelope_rule=ENVELOPE_RULE, verifier=verifier_v21.VERSION,
                injection=injection_v1.VERSION, rows=list(rows), arms=list(ARMS), wallet_calls=WALLET, entries=entries,
                max_calls=WALLET*len(entries), status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', retry=False,
                concurrency=1, model='lab-qwen38', temperature=0, thinking_requested='off',
                order='states and arm rotation of the v3.0 pilot (state index mod 3)',
                continue_policy='continue after node-level invalid outputs; stop at the first systemic transport/credential error',
                systemic_errors=list(SYSTEMIC_ERRORS), code_sha256=code_sha256(), comparator=_comparator(parent, entries),
                analysis=ANALYSIS, official_evaluator='offline after the run on the frozen exports; never feedback',
                purpose='development pilot on train: effect of the envelope normalization on R1/R4/R5', root=ROOT_RELATIVE)


def run(frozen, *, authorized_manifest_sha256, accept_unverified_limits=False, parent=None, log=print):
    if authorized_manifest_sha256 != checksum(frozen) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if frozen != manifest(frozen['rows'], parent=parent):
        raise ValueError('frozen_manifest_drift')
    summary = []
    for entry in frozen['entries']:
        adapter, prepared, s0 = load_state(entry['source'], entry['row'], entry['condition'])
        engine = CandidateRepairEngine(adapter)
        protocol = engine.build_protocol(prepared, s0, entry['arm'], wallet_calls=WALLET)
        if checksum(protocol) != entry['protocol_sha256'] or checksum(s0) != entry['s0_sha256']:
            raise ValueError('frozen_episode_drift')
        if (adapter.repair_root/entry['arm']).exists():
            raise LedgerError('episode_already_consumed')
        result = engine.run(prepared, protocol, s0, authorization=checksum(protocol))
        row = dict(index=entry['index'], source=entry['source'], row=entry['row'], condition=entry['condition'],
                   arm=entry['arm'], status=result['status'], error=result['error'], stop=result['stop_reason'],
                   initial=result['initial_outcome'], outcome=result['outcome'], calls=result['metrics']['calls'],
                   recovered_at=result['recovered_at_calls'])
        summary.append(row); log(row)
        if _systemic(result):
            log(dict(stopped='systemic_error', index=entry['index'], arm=entry['arm']))
            break
    record = dict(manifest_sha256=checksum(frozen), episodes=summary)
    write_exclusive(root()/f'run-{checksum(frozen)[:16]}.json', record)
    return record


def collect(frozen):
    """Read-only replay of every episode of the frozen manifest; exports for offline scoring."""
    out = dict(version=VERSION, split='train', manifest_sha256=checksum(frozen), episodes=[])
    for entry in frozen['entries']:
        adapter, prepared, s0 = load_state(entry['source'], entry['row'], entry['condition'])
        directory = adapter.repair_root/entry['arm']
        if not (directory/'result.json').exists():
            out['episodes'].append(dict(entry, status='not_run', s0_export=s0['export'])); continue
        result = CandidateRepairEngine(adapter).replay(directory, prepared, s0)
        out['episodes'].append(dict(entry, status=result['status'], error=result['error'], stop=result['stop_reason'],
                                    initial=result['initial_outcome'], outcome=result['outcome'], export=result['export'],
                                    s0_export=s0['export'], trace=result['trace'], recovered_at=result['recovered_at_calls'],
                                    rounds=[dict(round=r['round'], targets=r['candidate']['targets'], cost=r['candidate']['cost'],
                                                 utility=r['candidate']['utility'], decision=r['decision'],
                                                 validator_reason=r.get('validator_reason')) for r in result['rounds']],
                                    metrics=result['metrics']))
    return out


def collection_receipt(path):
    return dict(status='PHASE_B_TRAIN_PILOT_V2_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                official_feedback_allowed_for_repair=False, split='train',
                collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)


__all__ = ('ANALYSIS', 'ARMS', 'PARENT_MANIFEST_SHA256', 'VERSION', 'WALLET', 'collect', 'manifest', 'run')
