"""Phase B train pilot v4: repair profile v3.3 (deterministic lodging) on the natural states of the v3.2 pilot.

Development only: train rows, never validation. Purpose: measure whether choosing the
cheapest eligible room without a model call in repair removes the missing-lodging and
lodging-cost failures that v3.2 left (diagnosis of 2026-11-15, ``repair_profile_v43_lodging``).

* **States**: the 22 natural states of the v3.2 pilot (frozen manifest ``parent``), in the
  same order and with the same sealed S0s.
* **Arms**: R1, R4, R5, wallet 12, in the order frozen in the parent for each state.
* **Method**: engine ``core.repair_v33`` (v3.2 plus ``repair_deterministic``); feedback,
  screening, ordering, verifier, acceptance and wallet are those of v3.0. A candidate
  that contains a lodging node costs one call less than in v3.2.
* **Analysis** (``ANALYSIS``, fixed here before any outcome): descriptive, no
  pre-registered claim. The comparison with the v3.2 pilot is across sessions.
* **Execution**: concurrency 1, no retry, a new ledger per episode, stop at the first
  systemic transport/credential error. The official evaluator runs only offline
  afterwards, on the frozen exports, and is never used as feedback.
"""
import hashlib
from pathlib import Path

from ...core.repair_v33 import DeterministicProducerEngine, VERSION as ENGINE_VERSION
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile, phase_b_pilot as v30, verifier_v21
from .cohort_v21 import SYSTEMIC_ERRORS, _systemic
from .repair_profile_v43_diversity import EXCLUSION_RULE, EXCLUSION_SENTENCE
from .repair_profile_v43_lodging import LODGING_RULE, REPAIR_VERSION, TravelPlannerRepairV43Lodging
from .repair_profile_v43_envelope import ENVELOPE_RULE

VERSION = 'tp-phase-b-train-pilot-v4-lodging'
CAMPAIGN = 'train_lodging'
ROOT_RELATIVE = f'results/rq0/phase_b/{CAMPAIGN}'
ARMS = v30.ARMS
WALLET = v30.WALLET
SOURCE = 'natural'
PARENT_MANIFEST_SHA256 = '7c4be6d9074de56acf608896ed272ed85abd06e26fc1377f51968b892d81dd40'
CODE_FILES = ('core/repair_v30.py', 'core/repair_v32.py', 'core/repair_v33.py', 'adapters/travelplanner/repair_profile_v43.py',
              'adapters/travelplanner/repair_profile_v43_envelope.py', 'adapters/travelplanner/repair_profile_v43_diversity.py',
              'adapters/travelplanner/repair_profile_v43_lodging.py', 'adapters/travelplanner/decomposer_v41.py',
              'adapters/travelplanner/cohort_profile_v24.py', 'adapters/travelplanner/phase_b_pilot.py',
              'adapters/travelplanner/phase_b_pilot_v33.py', 'adapters/travelplanner/verifier_v21.py')
ANALYSIS = dict(
    status='descriptive development pilot on train; no pre-registered test and no held-out claim',
    unit='failed natural state (train row x construction condition); every arm starts from the same sealed S0',
    engineering_check='final exports failing the official is_not_absent check, per arm (v3.2 on the same states: '
                      'R1 3, R4 4, R5 3); model requests for a lodging node (expected 0); rounds discarded for an '
                      'invalid output; final exports failing is_valid_restaurants / is_valid_attractions (v3.2: 0)',
    endpoint='official full pass of the final delivered export, scored offline; not-completed episodes count as not passing',
    contrasts=['R5 vs R4', 'R5 vs R1', 'R4 vs R1'],
    tests='exact two-sided sign test per state and per train row (sign of the summed difference over the states of a row); '
          'reported for orientation only',
    descriptive=['full pass and calls per arm and per condition',
                 'rounds per decision (accepted, rejected, discarded) and per candidate cost',
                 'operational recovery within b calls, b in {2, 4, 6, 8, 10, 12}', 'stop reasons per arm',
                 'same arm, v3.3 vs v3.2 pilot on the same state: wins, losses',
                 'final official valid_cost failures per arm (v3.2: R1 8, R4 8, R5 10)'],
    limits=['22 states from 14 train rows; states of one row are not independent',
            'v3.3 vs v3.2 is a comparison across sessions, not a paired randomized contrast',
            'temperature 0 is not deterministic on this endpoint; one run per episode',
            'a candidate with a lodging node costs one call less than in v3.2, so candidate order and wallet use also change',
            'budget failures that need fewer or cheaper meals, or cheaper transfers, are not addressed by v3.3'])


def root():
    return cohort_profile.RESULTS_ROOT/ROOT_RELATIVE


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def load_state(row, condition):
    """(v3.3 repair adapter, prepared, sealed natural S0)."""
    _, prepared, s0 = v30.base_s0(row, condition)
    return TravelPlannerRepairV43Lodging(row, condition, campaign=f'{CAMPAIGN}/{SOURCE}'), prepared, s0


def manifest(parent):
    """Frozen manifest over the episodes of the v3.2 pilot manifest ``parent``."""
    entries, same = [], 0
    for old in parent['entries']:
        if old['source'] != SOURCE:
            continue
        adapter, prepared, s0 = load_state(old['row'], old['condition'])
        if checksum(s0) != old['s0_sha256']:
            raise ValueError('s0_differs_from_v32_pilot')
        protocol = DeterministicProducerEngine(adapter).build_protocol(prepared, s0, old['arm'], wallet_calls=WALLET)
        first = protocol['initial_candidates'][0] if protocol['initial_candidates'] else None
        same += first == old['initial_first_candidate']
        entries.append(dict(index=old['index'], source=SOURCE, row=old['row'], condition=old['condition'], arm=old['arm'],
                            s0_sha256=checksum(s0), protocol_sha256=checksum(protocol),
                            phase_directory=f'{adapter.repair_root_relative}/{old["arm"]}',
                            initial_first_candidate=first, injection=None))
    if {e['arm'] for e in entries} != set(ARMS):
        raise ValueError('arms_differ_from_v32_pilot')
    comparator = dict(manifest_sha256=checksum(parent), version=parent['version'], repair_profile=parent['repair_profile'],
                      states=len({(e['row'], e['condition']) for e in entries}), episodes=len(entries), same_s0=True,
                      same_first_candidate=same)
    return dict(version=VERSION, kind='PHASE_B_TRAIN_PILOT_V4_LODGING_REPAIR', split='train', engine=ENGINE_VERSION,
                repair_profile=REPAIR_VERSION, envelope_rule=ENVELOPE_RULE, exclusion_rule=EXCLUSION_RULE,
                exclusion_sentence=EXCLUSION_SENTENCE, lodging_rule=LODGING_RULE, verifier=verifier_v21.VERSION, source=SOURCE,
                rows=sorted({e['row'] for e in entries}), arms=list(ARMS), wallet_calls=WALLET, entries=entries,
                max_calls=WALLET*len(entries), status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', retry=False,
                concurrency=1, model='lab-qwen38', temperature=0, thinking_requested='off',
                order='states and arm order of the v3.2 pilot manifest',
                continue_policy='continue after node-level invalid outputs; stop at the first systemic transport/credential error',
                systemic_errors=list(SYSTEMIC_ERRORS), code_sha256=code_sha256(), comparator=comparator,
                analysis=ANALYSIS, official_evaluator='offline after the run on the frozen exports; never feedback',
                purpose='development pilot on train: effect of the deterministic lodging choice on the natural states', root=ROOT_RELATIVE)


def run(frozen, *, authorized_manifest_sha256, parent, accept_unverified_limits=False, log=print):
    if authorized_manifest_sha256 != checksum(frozen) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if frozen != manifest(parent):
        raise ValueError('frozen_manifest_drift')
    summary = []
    for entry in frozen['entries']:
        adapter, prepared, s0 = load_state(entry['row'], entry['condition'])
        engine = DeterministicProducerEngine(adapter)
        protocol = engine.build_protocol(prepared, s0, entry['arm'], wallet_calls=WALLET)
        if checksum(protocol) != entry['protocol_sha256'] or checksum(s0) != entry['s0_sha256']:
            raise ValueError('frozen_episode_drift')
        if (adapter.repair_root/entry['arm']).exists():
            raise LedgerError('episode_already_consumed')
        result = engine.run(prepared, protocol, s0, authorization=checksum(protocol))
        row = dict(index=entry['index'], source=SOURCE, row=entry['row'], condition=entry['condition'],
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
        adapter, prepared, s0 = load_state(entry['row'], entry['condition'])
        directory = adapter.repair_root/entry['arm']
        if not (directory/'result.json').exists():
            out['episodes'].append(dict(entry, status='not_run', s0_export=s0['export'])); continue
        result = DeterministicProducerEngine(adapter).replay(directory, prepared, s0)
        out['episodes'].append(dict(entry, status=result['status'], error=result['error'], stop=result['stop_reason'],
                                    initial=result['initial_outcome'], outcome=result['outcome'], export=result['export'],
                                    s0_export=s0['export'], trace=result['trace'], recovered_at=result['recovered_at_calls'],
                                    rounds=[dict(round=r['round'], targets=r['candidate']['targets'], cost=r['candidate']['cost'],
                                                 utility=r['candidate']['utility'], decision=r['decision'],
                                                 validator_reason=r.get('validator_reason')) for r in result['rounds']],
                                    lodging_requests=sum(r['request'] is not None and r['identity'].startswith('lodging:')
                                                         for r in result['records']),
                                    metrics=result['metrics']))
    return out


def collection_receipt(path):
    return dict(status='PHASE_B_TRAIN_PILOT_V4_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                official_feedback_allowed_for_repair=False, split='train',
                collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)


__all__ = ('ANALYSIS', 'ARMS', 'PARENT_MANIFEST_SHA256', 'VERSION', 'WALLET', 'collect', 'manifest', 'run')
