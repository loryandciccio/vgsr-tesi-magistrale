"""Pinned train inputs, mock transport only, durable restart without resending."""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import uuid
from unittest.mock import patch

from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import output_schema
from autonomous_llm_planning.rq0_v4_runner import PROMPT_METADATA_PATH, PROMPT_PATH, Runner, Settings, jsonable, write_exclusive
from autonomous_llm_planning.travelplanner import TRAIN_SHA256, load_instance

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=ROOT / 'data/travelplanner/train.csv')
    parser.add_argument('--protocol', type=Path, default=ROOT / 'protocols/rq0_pilot_v0_4_1.json')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args(argv)
    if args.output_dir.exists() != args.resume:
        raise ValueError('New output required, or explicit --resume on an existing episode')
    if args.resume and not (args.output_dir / 'episode.json').is_file():
        raise ValueError('resume_requires_existing_pinned_episode')
    protocol_bytes = args.protocol.read_bytes()
    protocol = json.loads(protocol_bytes)
    if (protocol['protocol_id'] != 'rq0-v0.4.1-train1-mock-preflight'
            or protocol['status'] != 'mock_only_not_authorized_for_inference'
            or protocol['dataset_sha256'] != TRAIN_SHA256
            or protocol['prompt_sha256'] != hashlib.sha256(PROMPT_PATH.read_bytes()).hexdigest()
            or protocol['prompt_metadata_sha256'] != hashlib.sha256(PROMPT_METADATA_PATH.read_bytes()).hexdigest()
            or protocol['schema_sha256'] != checksum({k: output_schema(k) for k in protocol['producer_kinds']})):
        raise ValueError('protocol_pin_mismatch')
    settings = Settings(**protocol['mock_execution'])
    instance = load_instance(args.dataset, split='train', row_index=1, expected_sha256=TRAIN_SHA256)
    if checksum(instance.planner_input()) != protocol['planner_input_sha256']:
        raise ValueError('original_planner_input_mismatch')
    def forbidden(*args, **kwargs):
        raise RuntimeError('RQ0 v0.4 offline: network forbidden')
    with patch.object(socket.socket, 'connect', forbidden), patch.object(socket.socket, 'connect_ex', forbidden), patch(
            'socket.create_connection', forbidden):
        runner = Runner(args.output_dir, instance.planner_input(), settings=settings,
                        protocol_sha256=hashlib.sha256(protocol_bytes).hexdigest())
        report = jsonable(runner.run())
    report['instance'] = dict(split=instance.split, row_index=instance.row_index, dataset_sha256=instance.source_sha256)
    report['planner_inputs'] = instance.planner_input()
    report['protocol_sha256'] = hashlib.sha256(protocol_bytes).hexdigest()
    name = 'resume-' + uuid.uuid4().hex if args.resume else 'report'
    write_exclusive(args.output_dir / (name + '.json'), report)
    if report['assembly'] is not None:
        with (args.output_dir / (name + '.direct.txt')).open('x') as stream:
            stream.write(report['assembly']['direct'] + '\n')
    print(json.dumps(dict(status=report['status'], error=report['error'],
                          artifacts=len(runner.registry.current()), simulated_dispatches=report['costs']['simulated_dispatches'],
                          api_calls=0, operational=report['verification']['state'] if report['verification'] else None), indent=2))
    return 0 if report['status'] == 'complete' else 1


if __name__ == '__main__':
    raise SystemExit(main())
