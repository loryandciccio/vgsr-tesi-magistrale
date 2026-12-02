"""Phase B train pilot: candidate-based cost-aware repair (core.repair_v30) on the v4.3 train substrate.

Development only: train rows, never validation. Choices approved by the owner
(docs/phase_b_repair_design_20261111.md, decision (f), reduced pilot):

* **States**:
  - every consumed train v4.3 construction that verifier v2.1 classifies as not
    RECOVERED (natural failures; 22 at freeze time);
  - counterfactual injections (``injection_v1``, kinds ``lodging_rule`` and
    ``budget_overrun``) on the first five RECOVERED states of D-chain and of D-auto,
    in ascending row order.
  Injected S0s are written once at freeze time and bound by hash.
* **Arms**: R1, R4, R5, with a wallet of 12 calls each, rotated by episode index mod 3.
* **Execution**: concurrency 1, no retry, a new ledger per episode, stop at the first
  systemic transport/credential error.
* The official evaluator runs only offline afterwards, on the frozen exports, and is
  never used as feedback.
"""
import hashlib
import json
from pathlib import Path

from ...core.engine import Engine
from ...core.repair_v30 import CandidateRepairEngine, VERSION as ENGINE_VERSION
from ...instrumented_planning import checksum
from ...ledger import LedgerError
from ...rq0_v4_contracts import restore_registry, strict_json
from ...rq0_v4_runner import write_exclusive
from . import cohort_profile, decomposer_v40, injection_v1, verifier_v21
from .cohort_profile_v43 import TravelPlannerTaskGraphV43
from .cohort_v21 import SYSTEMIC_ERRORS, _systemic
from .cohort_v43_validation import unknown_by_construction
from .repair_profile_v43 import REPAIR_VERSION, TravelPlannerRepairV43
from ...core.repair import outcome

VERSION = 'tp-phase-b-train-pilot-v1'
CAMPAIGN = 'train_pilot'
ROOT_RELATIVE = f'results/rq0/phase_b/{CAMPAIGN}'
ARMS = ('R1', 'R4', 'R5')
WALLET = 12
INJECTED_PER_CONDITION = 5
CONDITIONS = ('D-fixed', 'D-chain', 'D-auto')


def root():
    return cohort_profile.RESULTS_ROOT/ROOT_RELATIVE


def train_rows():
    path = cohort_profile.RESULTS_ROOT/'results/rq0/v4_3/final/collection.json'
    return tuple(int(r) for r in json.loads(path.read_text())['rows'])


def base_s0(row, condition):
    base = TravelPlannerTaskGraphV43(row, condition); prepared = base.prepare()
    return base, prepared, Engine(base).replay(base.live_root/'B', prepared)


def operational_outcome(row, condition, source='natural'):
    adapter = TravelPlannerRepairV43(row, condition, campaign=f'{CAMPAIGN}/{source}')
    base, prepared, s0 = base_s0(row, condition)
    if s0['status'] != 'completed':
        return None
    return outcome(adapter.verify(restore_registry(s0['snapshot']), prepared['public']), unknown_by_construction)


def states(rows=None):
    """(source, row, condition) for every pilot state, in a fixed order."""
    rows = train_rows() if rows is None else tuple(rows)
    out, recovered = [], {c: [] for c in CONDITIONS}
    for condition in CONDITIONS:
        for row in rows:
            state = operational_outcome(row, condition)
            if state is None:
                continue
            if state != 'RECOVERED':
                out.append(('natural', row, condition))
            else:
                recovered[condition].append(row)
    for condition in ('D-chain', 'D-auto'):
        for row in recovered[condition][:INJECTED_PER_CONDITION]:
            out.extend((kind, row, condition) for kind in injection_v1.KINDS)
    return out


def s0_path(source, row, condition):
    return root()/'s0'/f"{condition.lower().replace('-', '_')}_train_{row:02}_{source}.json"


def load_state(source, row, condition, *, create=False):
    """(repair adapter, prepared, S0) for a pilot state; injected S0s are written once at freeze."""
    base, prepared, s0 = base_s0(row, condition)
    adapter = TravelPlannerRepairV43(row, condition, campaign=f'{CAMPAIGN}/{source}')
    if source == 'natural':
        return adapter, prepared, s0
    rebuilt = injection_v1.injected_s0(source, adapter, base, s0, prepared)
    if rebuilt is None:
        return None
    path = s0_path(source, row, condition)
    if create and not path.exists():
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        write_exclusive(path, rebuilt)
    stored = strict_json(path.read_text())
    if checksum(stored) != checksum(rebuilt):
        raise ValueError('injected_s0_drift')
    return adapter, prepared, stored


def episode_order(index):
    k = index % len(ARMS)
    return ARMS[k:]+ARMS[:k]


def manifest(rows=None, *, create=False):
    rows = train_rows() if rows is None else tuple(rows)
    entries = []
    for index, (source, row, condition) in enumerate(states(rows)):
        loaded = load_state(source, row, condition, create=create)
        if loaded is None:
            continue
        adapter, prepared, s0 = loaded
        engine = CandidateRepairEngine(adapter)
        for arm in episode_order(index):
            protocol = engine.build_protocol(prepared, s0, arm, wallet_calls=WALLET)
            entries.append(dict(index=index, source=source, row=row, condition=condition, arm=arm,
                                s0_sha256=checksum(s0), protocol_sha256=checksum(protocol),
                                phase_directory=f'{adapter.repair_root_relative}/{arm}',
                                initial_first_candidate=protocol['initial_candidates'][0] if protocol['initial_candidates'] else None,
                                injection=s0.get('injection')))
    calls = WALLET*len(entries)
    return dict(version=VERSION, kind='PHASE_B_TRAIN_PILOT_REPAIR', split='train', engine=ENGINE_VERSION,
                repair_profile=REPAIR_VERSION, verifier=verifier_v21.VERSION, injection=injection_v1.VERSION,
                rows=list(rows), arms=list(ARMS), wallet_calls=WALLET, entries=entries, max_calls=calls,
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', retry=False, concurrency=1, model='lab-qwen38',
                temperature=0, thinking_requested='off', order='states in fixed order; arms rotated by state index mod 3',
                continue_policy='continue after node-level invalid outputs; stop at the first systemic transport/credential error',
                systemic_errors=list(SYSTEMIC_ERRORS), official_evaluator='offline after freeze on the frozen exports; never feedback',
                purpose=('development pilot of RQ0-RQ2 on train: engine live behaviour, P0/P1 informativeness, costs, '
                         'operational recovery; no pre-registered test'),
                root=ROOT_RELATIVE)


def run(frozen, *, authorized_manifest_sha256, accept_unverified_limits=False, log=print):
    if authorized_manifest_sha256 != checksum(frozen) or accept_unverified_limits is not True:
        raise ValueError('separate_authorization_and_risk_acceptance_required')
    if frozen != manifest(frozen['rows']):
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
            log(dict(stopped='systemic_error', **{k: entry[k] for k in ('index', 'arm')}))
            break
    record = dict(manifest_sha256=checksum(frozen), episodes=summary)
    write_exclusive(root()/f'run-{checksum(frozen)[:16]}.json', record)
    return record


def collect(frozen):
    """Read-only replay of every episode of the frozen manifest; exports for offline scoring."""
    out = dict(version=VERSION, split='train', episodes=[])
    for entry in frozen['entries']:
        adapter, prepared, s0 = load_state(entry['source'], entry['row'], entry['condition'])
        directory = adapter.repair_root/entry['arm']
        if not (directory/'result.json').exists():
            out['episodes'].append(dict(entry, status='not_run')); continue
        result = CandidateRepairEngine(adapter).replay(directory, prepared, s0)
        out['episodes'].append(dict(entry, status=result['status'], error=result['error'], stop=result['stop_reason'],
                                    initial=result['initial_outcome'], outcome=result['outcome'], export=result['export'],
                                    s0_export=s0['export'], trace=result['trace'], recovered_at=result['recovered_at_calls'],
                                    rounds=[dict(round=r['round'], targets=r['candidate']['targets'], cost=r['candidate']['cost'],
                                                 utility=r['candidate']['utility'], decision=r['decision']) for r in result['rounds']],
                                    metrics=result['metrics']))
    return out


def collection_receipt(path):
    return dict(status='PHASE_B_TRAIN_PILOT_COLLECTION_REPLAYED_FOR_EXTERNAL_SCORING', official_feedback_allowed_for_repair=False,
                split='train', collection_file_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(), version=VERSION)


__all__ = ('ARMS', 'VERSION', 'WALLET', 'collect', 'manifest', 'run', 'states')
