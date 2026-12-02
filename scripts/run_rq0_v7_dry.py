"""Run nested train campaigns with exact mocks only; no execute/live switch."""
import argparse
import json
from pathlib import Path
import socket
import uuid
from unittest.mock import patch

from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning.rq0_v7_campaign import Campaign
from autonomous_llm_planning.rq0_v7_metrics import aggregate

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--stage', choices=('pilot', 'intermediate', 'full'), required=True)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--stop-after-dispatches', type=int)
    args = parser.parse_args(argv)
    if args.output_dir.exists() != args.resume:
        raise ValueError('new_output_or_explicit_resume_required')
    protocol = strict_json((ROOT/'protocols/rq0_train_v0_7_proposed.json').read_text())
    def forbidden(*a, **k):
        raise RuntimeError('RQ0 train dry-run: network forbidden')
    with patch('socket.create_connection', forbidden), patch.object(socket.socket, 'connect', forbidden), patch.object(socket.socket, 'connect_ex', forbidden):
        campaign = Campaign(args.output_dir, ROOT/'data/travelplanner/train.csv', protocol, stop_after=args.stop_after_dispatches)
        report = campaign.run(args.stage)
    report['aggregate'] = aggregate(report)
    write_exclusive(args.output_dir/(args.stage+'-'+uuid.uuid4().hex+'.json'), report)
    print(json.dumps(dict(stage=args.stage, processed=len(report['cases']), stopped=report['stopped'],
                          api_calls=0, new_mock_dispatches=report['new_fixture_dispatches'], replayed=report['replayed_artifacts']), indent=2))
    return 0 if not report['stopped'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
