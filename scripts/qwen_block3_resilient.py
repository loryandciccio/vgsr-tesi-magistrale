"""Separate, owner-authorized rerun of Qwen block 2 with longer transport limits.

Load the campaign in a private module namespace: no shared source edits or
process-global changes to the original campaign or GLM transports.
"""
import argparse
import fcntl
import hashlib
import importlib.util
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import final_test_campaign as original
from autonomous_llm_planning.adapters.travelplanner.campaign_transport_v3 import RuntimeEngine
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from qwen_block2_resilient_transport import POLICY, ResilientTransport

ROOT = Path(__file__).resolve().parents[1]
PARENT = ROOT/'protocols/qwen308_v3_seed42/block_3_102.json'
PARENT_SHA = 'ae533378c792301fde798090a0885622bb02c5d69f14cf59c0803ef36873cf9d'
VERSION = 'tp-qwen-block3-resilient-v1'


class ResilientEngine(RuntimeEngine):
    def build_protocol(self, *args, **kwargs):
        result = super().build_protocol(*args, **kwargs)
        result.update(retry='up to five attested pre-send connection retries',
                      max_attempts_per_node=POLICY['max_attempts'])
        return result


def campaign_module():
    name = original.__package__+'._qwen_block3_resilient'
    spec = importlib.util.spec_from_file_location(name, original.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.RESILIENT_VERSION = VERSION
    module.TRANSPORT_POLICY = POLICY
    module.CampaignTransport = ResilientTransport
    module.RuntimeEngine = ResilientEngine
    base_freeze = module.freeze

    def freeze(*args, **kwargs):
        result = base_freeze(*args, **kwargs)
        result.update(max_transport_attempts=POLICY['max_attempts']*result['max_calls'],
                      retry='up to five attested pre-send connection retries',
                      derived_from_manifest_sha256=PARENT_SHA,
                      evaluation_scope='first run of block 3 with block-2 resilient transport; original v3 manifest never launched')
        for filename in ('scripts/qwen_block3_resilient.py', 'scripts/qwen_block2_resilient_transport.py'):
            result['code_sha256'][filename] = hashlib.sha256((ROOT/filename).read_bytes()).hexdigest()
        return result

    module.freeze = freeze
    return module


def frozen_manifest(dataset):
    parent = json.loads(PARENT.read_text())
    if checksum(parent) != PARENT_SHA:
        raise ValueError('parent_manifest_drift')
    expected = original.freeze(dataset, count=102, seed=42, revision='v3', model='qwen',
                               include_r2=True, row_indices=parent['rows'], position_offset=206)
    if expected != parent:
        raise ValueError('original_v3_sources_or_dataset_drift')
    return campaign_module().freeze(dataset, count=102, seed=42, revision='v3', model='qwen',
                                     include_r2=True, row_indices=parent['rows'], position_offset=206)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('freeze', 'run'))
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--authorize-manifest-sha256')
    parser.add_argument('--accept-unverified-limits', action='store_true')
    args = parser.parse_args()
    expected = frozen_manifest(args.dataset)
    sha = checksum(expected)
    if args.command == 'freeze':
        write_exclusive(args.manifest, expected)
        print(json.dumps(dict(manifest_sha256=sha, max_calls=expected['max_calls'],
                              max_transport_attempts=expected['max_transport_attempts'],
                              max_output_reserved=expected['max_output_reserved'])))
        return 0
    frozen = json.loads(args.manifest.read_text())
    if (frozen != expected or args.authorize_manifest_sha256 != sha
            or not args.accept_unverified_limits):
        raise ValueError('separate_rerun_authorization_or_manifest_drift')
    root = ROOT/'results/rq0/final_test'/sha
    with (root.parent/'lab-qwen38.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = campaign_module().run(frozen, args.dataset, root, sha,
                                       log=lambda value: print(json.dumps(value), flush=True))
    return 0 if all(e['status'] == 'completed' for e in result['episodes']) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Rerun stopped ({type(error).__name__}); preserve all ledgers; no relaunch.')
        raise SystemExit(2)
