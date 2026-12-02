"""Separate PREPARE / offline freeze / authorized EXECUTE / read-only replay."""
import argparse
import json
from pathlib import Path
import socket
from unittest.mock import patch

from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning import rq0_v9_live as live


def _offline():
    from contextlib import ExitStack
    stack = ExitStack()
    def forbidden(*args, **kwargs):
        raise RuntimeError('PREPARE/freeze/replay: network and DNS forbidden')
    for name in ('socket.socket.connect', 'socket.socket.connect_ex', 'socket.create_connection', 'socket.getaddrinfo'):
        stack.enter_context(patch(name, forbidden))
    return stack


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prepare = commands.add_parser('prepare')
    prepare.add_argument('--output-dir', type=Path, required=True)
    for name in ('freeze', 'freeze-pilot', 'execute', 'replay'):
        command = commands.add_parser(name)
        command.add_argument('--preparation', type=Path, required=True)
        if name in ('freeze', 'freeze-pilot'):
            if name == 'freeze':
                command.add_argument('--confirmation', type=Path, required=True)
            command.add_argument('--output', type=Path, required=True)
        else:
            command.add_argument('--protocol', type=Path, required=True)
        if name == 'execute':
            command.add_argument('--authorize-protocol-sha256', required=True)
            command.add_argument('--accept-unverified-limits', action='store_true')
    args = parser.parse_args(argv)
    from contextlib import nullcontext
    with nullcontext() if args.command == 'execute' else _offline():
        if args.command == 'prepare':
            prepared = live.prepare(live.sources())
            live.persist_prepare(args.output_dir, prepared)
            summary = dict(mode='PREPARE', api_calls=0, execution_enabled=False,
                           config_sha256=prepared['config_sha256'], input_estimate=prepared['input_estimate'],
                           blockers=prepared['blockers'])
        else:
            prepared = strict_json(args.preparation.read_bytes())
            if args.command in ('freeze', 'freeze-pilot'):
                if args.command == 'freeze':
                    protocol = live.freeze(prepared, strict_json(args.confirmation.read_bytes()))
                else:
                    from autonomous_llm_planning.rq0_v9_pilot import build
                    protocol = build(prepared)
                write_exclusive(args.output, protocol)
                summary = dict(mode='FREEZE_OFFLINE', api_calls=0, protocol_sha256=checksum(protocol),
                               authorization_required=True)
            else:
                protocol = strict_json(args.protocol.read_bytes())
                event = live.replay(prepared, protocol) if args.command == 'replay' else live.execute(
                    prepared, protocol, authorized_protocol_sha256=args.authorize_protocol_sha256,
                    accept_unverified_limits=args.accept_unverified_limits)
                summary = {k: event.get(k) for k in ('state', 'status', 'attempts', 'error_kind', 'actual_server_usage')}
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, TypeError, OSError, RuntimeError):
        # No original exception/header/credential text or traceback on stdout.
        print(json.dumps(dict(status='blocked_or_failed', retry=False, action='inspect_local_evidence_and_documented_prerequisites')))
        raise SystemExit(2) from None
