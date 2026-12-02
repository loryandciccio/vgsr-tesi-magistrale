"""PREPARE only: immutable train:1 segments payload; no EXECUTE option."""
import argparse
import json
from pathlib import Path
import socket
from unittest.mock import patch

from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning.rq0_v5_prepare import prepare
from autonomous_llm_planning.rq0_v5_qwen import http_body
from autonomous_llm_planning.travelplanner import TRAIN_SHA256, load_instance

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output_dir.exists():
        raise ValueError('new_output_directory_required')
    def forbidden(*args, **kwargs):
        raise RuntimeError('RQ0 v0.5 PREPARE: network forbidden')
    with patch.object(socket.socket, 'connect', forbidden), patch.object(socket.socket, 'connect_ex', forbidden), patch(
            'socket.create_connection', forbidden):
        instance = load_instance(ROOT / 'data/travelplanner/train.csv', split='train', row_index=1,
                                 expected_sha256=TRAIN_SHA256)
        prepared = prepare(instance.planner_input(),
                           (ROOT / 'protocols/rq0_qwen_single_node_v0_1_proposed.json').read_bytes(),
                           (ROOT / 'protocols/rq0_qwen_single_node_v0_5_prepare.json').read_bytes())
        args.output_dir.mkdir(parents=True, exist_ok=False)
        write_exclusive(args.output_dir / 'preparation.json', prepared)
        write_exclusive(args.output_dir / 'request.json', prepared['request'])
        write_exclusive(args.output_dir / 'payload.json', prepared['request']['payload'])
        # Exact serializer bytes used by B0's HTTP client, without credentials.
        with (args.output_dir / 'http-body.json').open('x', encoding='utf-8') as stream:
            stream.write(http_body(prepared['request']))
    print(json.dumps(dict(mode='PREPARE', api_calls=0, execution_enabled=False,
                          payload_sha256=prepared['config']['payload_sha256'],
                          input_estimate=prepared['admission']['input_estimate'],
                          live_blockers=prepared['live_blockers']), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
