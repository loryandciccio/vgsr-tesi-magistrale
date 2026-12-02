"""Phase B train pilot v3: repair profile v3.2 (sibling exclusion) on the natural states of the v3.1 pilot.

Development only: train rows, never validation. Purpose: measure whether removing the
names taken on other days from the tables of a regenerated day bundle, and showing it the
bundles regenerated earlier in the same round, recovers the natural states that v3.1 left
failing (diagnosis of 2026-11-15, ``repair_profile_v43_diversity``).

* **States**: the 22 natural states of the v3.1 pilot (frozen manifest ``parent``), in the
  same order and with the same sealed S0s. Injected states are not rerun: v3.1 recovered
  19, 19 and 20 of 20, and none of them fails a diversity check.
* **Arms**: R1, R4, R5, wallet 12, in the order frozen in the parent for each state.
* **Method**: engine ``core.repair_v32`` (v3.0 plus the ``repair_public`` hook); feedback,
  candidates, screening, ordering, verifier, acceptance and wallet are those of v3.0/v3.1.
* **Analysis** (``ANALYSIS``, fixed here before any outcome): descriptive, no
  pre-registered claim. The comparison with the v3.1 pilot is across sessions.
* **Execution**: concurrency 1, no retry, a new ledger per episode, stop at the first
  systemic transport/credential error. The official evaluator runs only offline
  afterwards, on the frozen exports, and is never used as feedback.
"""
import hashlib
from pathlib import Path

from ...core.repair_v32 import RepairPublicEngine, VERSION as ENGINE_VERSION
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile, phase_b_pilot as v30, verifier_v21
from .cohort_v21 import SYSTEMIC_ERRORS, _systemic
from .repair_profile_v43_diversity import EXCLUSION_RULE, EXCLUSION_SENTENCE, REPAIR_VERSION, TravelPlannerRepairV43Diversity
from .repair_profile_v43_envelope import ENVELOPE_RULE

VERSION = 'tp-phase-b-train-pilot-v3-diversity'
CAMPAIGN = 'train_diversity'
ROOT_RELATIVE = f'results/rq0/phase_b/{CAMPAIGN}'
ARMS = v30.ARMS
WALLET = v30.WALLET
SOURCE = 'natural'
PARENT_MANIFEST_SHA256 = '9c34afecbe0bc528f6e929ddd678291ecffee0806351fd76d1fb7c8f56f01ee8'
CODE_FILES = ('core/repair_v30.py', 'core/repair_v32.py', 'adapters/travelplanner/repair_profile_v43.py',
              'adapters/travelplanner/repair_profile_v43_envelope.py', 'adapters/travelplanner/repair_profile_v43_diversity.py',
              'adapters/travelplanner/cohort_profile_v24.py', 'adapters/travelplanner/phase_b_pilot.py',
              'adapters/travelplanner/phase_b_pilot_v32.py', 'adapters/travelplanner/verifier_v21.py')
ANALYSIS = dict(
    status='descriptive development pilot on train; no pre-registered test and no held-out claim',
    unit='failed natural state (train row x construction condition); every arm starts from the same sealed S0',
    engineering_check='final exports failing the official is_valid_restaurants / is_valid_attractions checks, per arm '
                      '(v3.1 on the same states: R1 14/12, R4 14/13, R5 11/9); rounds discarded for an invalid output',
    endpoint='official full pass of the final delivered export, scored offline; not-completed episodes count as not passing',
    contrasts=['R5 vs R4', 'R5 vs R1', 'R4 vs R1'],
    tests='exact two-sided sign test per state and per train row (sign of the summed difference over the states of a row); '
          'reported for orientation only',
    descriptive=['full pass and calls per arm and per condition',
                 'rounds per decision (accepted, rejected, discarded) and per candidate cost',
                 'operational recovery within b calls, b in {2, 4, 6, 8, 10, 12}', 'stop reasons per arm',
                 'same arm, v3.2 vs v3.1 pilot on the same state: wins, losses'],
    limits=['22 states from 10 train rows; states of one row are not independent',
            'v3.2 changes the sibling context, the tables and one suffix sentence together: their effects are not separated',
            'v3.2 vs v3.1 is a comparison across sessions, not a paired randomized contrast',
            'temperature 0 is not deterministic on this endpoint; one run per episode',
            'budget and missing-lodging failures are not addressed by v3.2'])


def root():
    return cohort_profile.RESULTS_ROOT/ROOT_RELATIVE


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def load_state(row, condition):
    """(v3.2 repair adapter, prepared, sealed natural S0)."""
    _, prepared, s0 = v30.base_s0(row, condition)
    return TravelPlannerRepairV43Diversity(row, condition, campaign=f'{CAMPAIGN}/{SOURCE}'), prepared, s0


def manifest(parent):
    """Frozen manifest over the natural episodes of the v3.1 pilot manifest ``parent``."""
    entries, same = [], 0
    for old in parent['entries']:
        if old['source'] != SOURCE:
            continue
        adapter, prepared, s0 = load_state(old['row'], old['condition'])
        if checksum(s0) != old['s0_sha256']:
            raise ValueError('s0_differs_from_v31_pilot')
        protocol = RepairPublicEngine(adapter).build_protocol(prepared, s0, old['arm'], wallet_calls=WALLET)
        first = protocol['initial_candidates'][0] if protocol['initial_candidates'] else None
        same += first == old['initial_first_candidate']
        entries.append(dict(index=old['index'], source=SOURCE, row=old['row'], condition=old['condition'], arm=old['arm'],
                            s0_sha256=checksum(s0), protocol_sha256=checksum(protocol),
                            phase_directory=f'{adapter.repair_root_relative}/{old["arm"]}',
                            initial_first_candidate=first, injection=None))
    if {e['arm'] for e in entries} != set(ARMS):
        raise ValueError('arms_differ_from_v31_pilot')
    comparator = dict(manifest_sha256=checksum(parent), version=parent['version'], repair_profile=parent['repair_profile'],
                      states=len({(e['row'], e['condition']) for e in entries}), episodes=len(entries), same_s0=True,
                      same_first_candidate=same)
    return dict(version=VERSION, kind='PHASE_B_TRAIN_PILOT_V3_DIVERSITY_REPAIR', split='train', engine=ENGINE_VERSION,
                repair_profile=REPAIR_VERSION, envelope_rule=ENVELOPE_RULE, exclusion_rule=EXCLUSION_RULE,
                exclusion_sentence=EXCLUSION_SENTENCE, verifier=verifier_v21.VERSION, source=SOURCE,
                rows=sorted({e['row'] for e in entries}), arms=list(ARMS), wallet_calls=WALLET, entries=entries,
                max_calls=WALLET*len(entries), status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', retry=False,
                concurrency=1, model='lab-qwen38', temperature=0, thinking_requested='off',
                order='natural states and arm order of the v3.1 pilot manifest',
                continue_policy='continue after node-level invalid outputs; stop at the first systemic transport/credential error',
                systemic_errors=list(SYSTEMIC_ERRORS), code_sha256=code_sha256(), comparator=comparator,
                analysis=ANALYSIS, official_evaluator='offline after the run on the frozen exports; never feedback',
                purpose='development pilot on train: effect of the sibling exclusion on the natural states', root=ROOT_RELATIVE)


def run(frozen, *, authorized_manifest_sha256, parent, accept_unverified_limits=False, log=print):
    if authorized_manifest_sha256 != checksum(frozen) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if frozen != manifest(parent):
        raise ValueError('frozen_manifest_drift')
    summary = []
    for entry in frozen['entries']:
        adapter, prepared, s0 = load_state(entry['row'], entry['condition'])
        engine = RepairPublicEngine(adapter)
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
        result = RepairPublicEngine(adapter).replay(directory, prepared, s0)
        out['episodes'].append(dict(entry, status=result['status'], error=result['error'], stop=result['stop_reason'],
                                    initial=result['initial_outcome'], outcome=result['outcome'], export=result['export'],
                                    s0_export=s0['export'], trace=result['trace'], recovered_at=result['recovered_at_calls'],
                                    rounds=[dict(round=r['round'], targets=r['candidate']['targets'], cost=r['candidate']['cost'],
                                                 utility=r['candidate']['utility'], decision=r['decision'],
                                                 validator_reason=r.get('validator_reason')) for r in result['rounds']],
                                    metrics=result['metrics']))
    return out


def collection_receipt(path):
    return dict(status='PHASE_B_TRAIN_PILOT_V3_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING',
                official_feedback_allowed_for_repair=False, split='train',
                collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)


__all__ = ('ANALYSIS', 'ARMS', 'PARENT_MANIFEST_SHA256', 'VERSION', 'WALLET', 'collect', 'manifest', 'run')
