"""Freeze, run once, or collect the four-call GLM repair pilot."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

from autonomous_llm_planning import phase_b_glm_transport as transport
from autonomous_llm_planning.adapters.travelplanner import phase_b_pilot_v33 as v33
from autonomous_llm_planning.adapters.travelplanner.repair_profile_v43_lodging import TravelPlannerRepairV43Lodging
from autonomous_llm_planning.config import MODELS
from autonomous_llm_planning.core.repair_v33 import DeterministicProducerEngine
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_runner import write_exclusive

ROOT = Path(__file__).resolve().parents[1]
PARENT = ROOT / 'protocols/phase_b_train_pilot_v4_lodging_frozen.json'
PARENT_HASH = 'ff482cfd8b8e0bfd8e6aa4f22043d2086600bac75e8dd18dfacb825b6bb5e9d5'
CAMPAIGN = 'train_glm_budget4'
VERSION = 'tp-phase-b-glm-budget4-v1'
WALLET = 4
ARMS = ('R4', 'R5')


class GLMRepairProfile(TravelPlannerRepairV43Lodging):
    model_alias = 'glm'
    model_id = MODELS[model_alias].model_id

    def validate_output(self, node, response, registry, public):
        if response['model'] != self.model_id:
            raise ValueError('unexpected_response_model')
        if node.kind in ('task_graph', 'budget_allocation'):
            return super().validate_output(node, response, registry, public)
        # The historical leaf validator hardcodes Qwen in its model gate.
        # Preserve the actual GLM response in the record and reuse its remaining checks.
        return super().validate_output(node, dict(response, model=MODELS['qwen'].model_id), registry, public)


class GLMRepairEngine(DeterministicProducerEngine):
    def __init__(self, adapter):
        super().__init__(adapter, transport)

    def build_protocol(self, *args, **kwargs):
        return dict(super().build_protocol(*args, **kwargs),
                    thinking_requested='default', engine=self.version,
                    campaign=VERSION)


class StableProducerEngine:
    def __init__(self, engine):
        self.engine = engine

    def __getattr__(self, key):
        return getattr(self.engine, key)

    def artifact(self, node, value, registry, external, **options):
        artifact = self.engine.artifact(node, value, registry, external, **options)
        if options.get('request') is not None:
            # The registry tracks ownership across versions, not the selected backbone.
            # The request and response hashes bind the actual model for this invocation.
            artifact = replace(artifact, producer=registry.current()[node.identity].producer)
        return artifact


def load_episode(row, condition):
    _, prepared, s0 = v33.load_state(row, condition)
    adapter = GLMRepairProfile(row, condition, campaign=f'{CAMPAIGN}/natural')
    engine = GLMRepairEngine(adapter)
    engine.engine = StableProducerEngine(engine.engine)
    return adapter, engine, prepared, s0


def input_states():
    parent = json.loads(PARENT.read_text())
    if checksum(parent) != PARENT_HASH:
        raise ValueError('historical_manifest_mismatch')
    # Fixed semantic preference: chain, then auto, then independent days.
    precedence = ('D-chain', 'D-auto', 'D-fixed')
    states = {}
    for entry in parent['entries']:
        if entry['source'] != 'natural':
            continue
        row, condition = entry['row'], entry['condition']
        if row not in states or precedence.index(condition) < precedence.index(states[row]['condition']):
            states[row] = entry
    return [states[row] for row in sorted(states)]


def manifest():
    entries = []
    for i, old in enumerate(input_states()):
        row, condition = old['row'], old['condition']
        adapter, engine, prepared, s0 = load_episode(row, condition)
        if checksum(s0) != old['s0_sha256']:
            raise ValueError('sealed_state_drift')
        order = ARMS if i % 2 == 0 else ARMS[::-1]
        for arm in order:
            protocol = engine.build_protocol(prepared, s0, arm, wallet_calls=WALLET)
            entries.append(dict(row=row, condition=condition, arm=arm, s0_sha256=checksum(s0),
                                protocol_sha256=checksum(protocol),
                                phase_directory=f'{adapter.repair_root_relative}/{arm}'))
    files = [Path(__file__)]
    files += [ROOT/'scripts'/name for name in ('with_lab_keychain.py', 'evaluate_phase_b_glm_pilot.py',
                                             'evaluate_cohort_v30.py', 'evaluate_cohort_v20.py',
                                             'evaluate_travelplanner_subset.py')]
    files += sorted((ROOT/'src/autonomous_llm_planning').rglob('*.py'))
    return dict(version=VERSION, parent_sha256=PARENT_HASH, split='train', status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                purpose='Exploratory robustness to repair model on existing natural training states',
                selection='One natural frozen state per row by D-chain, D-auto, D-fixed priority; sorted rows; alternating arm order',
                model=MODELS['glm'].model_id, thinking_requested='default', temperature=0,
                concurrency=1, retry=False, stop='First episode error or completion of frozen entries',
                wallet_calls=WALLET, max_calls=WALLET*len(entries), entries=entries,
                max_output_reserved=WALLET*len(entries)*2048,
                endpoint='Paired official full pass at max four calls; incomplete episodes count as failure',
                analysis='R5 minus R4 in full pass, wins, losses, ties and descriptive exact two-sided sign test per query',
                code_sha256={str(p.resolve().relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in files})


def run(frozen, authorization):
    if authorization != checksum(frozen) or frozen != manifest():
        raise ValueError('campaign_authorization_or_manifest_drift')
    if (ROOT / 'results/rq0/phase_b' / CAMPAIGN).exists():
        raise ValueError('campaign_already_started')
    for entry in frozen['entries']:
        adapter, engine, prepared, s0 = load_episode(entry['row'], entry['condition'])
        arm = entry['arm']
        protocol = engine.build_protocol(prepared, s0, arm, wallet_calls=WALLET)
        if checksum(s0) != entry['s0_sha256'] or checksum(protocol) != entry['protocol_sha256']:
            raise ValueError('episode_binding_drift')
        result = engine.run(prepared, protocol, s0, authorization=entry['protocol_sha256'])
        print(json.dumps(dict(row=entry['row'], arm=arm, status=result['status'],
                              calls=result['metrics']['calls'], error=result['error'])), flush=True)
        if result['status'] != 'completed':
            return 2
    return 0


def collect(frozen):
    if frozen != manifest():
        raise ValueError('manifest_drift')
    episodes = []
    for entry in frozen['entries']:
        adapter, engine, prepared, s0 = load_episode(entry['row'], entry['condition'])
        path = adapter.repair_root / entry['arm']
        record = dict(entry, status='not_run', export=None, s0_export=s0['export'])
        if path.exists():
            protocol_path = path / 'protocol.json'
            if checksum(json.loads(protocol_path.read_text())) != entry['protocol_sha256']:
                raise ValueError('collected_protocol_drift')
            result = engine.replay(path, prepared, s0)
            record.update({key: result[key] for key in
                           ('status', 'error', 'export', 'outcome', 'trace', 'metrics', 'stop_reason', 'rounds')})
        episodes.append(record)
    return dict(version=VERSION, manifest_sha256=checksum(frozen), episodes=episodes,
                official_feedback_allowed_for_repair=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    freeze = sub.add_parser('freeze')
    freeze.add_argument('--output', required=True, type=Path)
    live = sub.add_parser('run')
    live.add_argument('--manifest', required=True, type=Path)
    live.add_argument('--authorize-manifest-sha256', required=True)
    read = sub.add_parser('collect')
    read.add_argument('--manifest', required=True, type=Path)
    read.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.command == 'freeze':
        frozen = manifest()
        write_exclusive(args.output, frozen)
        print(json.dumps(dict(sha256=checksum(frozen), episodes=len(frozen['entries']), max_calls=frozen['max_calls'])))
        return 0
    frozen = json.loads(args.manifest.read_text())
    if args.command == 'collect':
        write_exclusive(args.output, collect(frozen))
        return 0
    return run(frozen, args.authorize_manifest_sha256)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'GLM pilot stopped ({type(error).__name__}). No retry.')
        raise SystemExit(2)
