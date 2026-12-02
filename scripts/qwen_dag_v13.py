"""Offline prepare/freeze/replay; separately authorized live A and B only."""
import argparse
import json
import hashlib
from pathlib import Path

from autonomous_llm_planning import rq0_v13 as pilot
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare');p.add_argument('--output-dir',type=Path,required=True)
    p=sub.add_parser('freeze-b');p.add_argument('--preparation',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p=sub.add_parser('seal-score');p.add_argument('--preparation',type=Path,required=True)
    p=sub.add_parser('forecast');p.add_argument('--output',type=Path,required=True)
    p=sub.add_parser('replay');p.add_argument('--preparation',type=Path,required=True);p.add_argument('--phase',choices=('A','B'),required=True)
    p=sub.add_parser('execute');p.add_argument('--preparation',type=Path,required=True);p.add_argument('--protocol',type=Path,required=True)
    p.add_argument('--authorize-protocol-sha256',required=True);p.add_argument('--accept-unverified-limits',action='store_true')
    args=parser.parse_args(argv)
    if args.command=='prepare':
        prepared=pilot.prepare();pilot.persist_prepare(args.output_dir,prepared)
        print(json.dumps(dict(mode='PREPARE',api_calls=0,preparation_sha256=checksum(prepared),
                              protocol_A_sha256=checksum(pilot.build_protocol(prepared)))))
        return 0
    if args.command=='forecast':
        write_exclusive(args.output,pilot.campaign_forecast());print('DESIGN_ONLY; api_calls=0');return 0
    prepared=strict_json(args.preparation.read_text())
    if args.command=='seal-score':
        result=pilot.replay(pilot.LIVE_ROOT/'B',prepared)
        if result['mode'] != 'LIVE' or result['status'] != 'completed':
            raise ValueError('completed_live_B_required')
        directory=pilot.LIVE_ROOT/'B'
        digest=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
        receipt=dict(status='REPLAY_VERIFIED_FOR_EXTERNAL_SCORING',official_feedback_allowed_for_repair=False,
                     result_file_sha256=digest(directory/'result.json'),candidate_file_sha256=digest(directory/'candidate_eval.json'),
                     preparation_file_sha256=digest(args.preparation))
        write_exclusive(directory/'scoring-receipt.json',receipt)
        print('External scoring receipt created offline; model_calls=0');return 0
    if args.command=='freeze-b':
        parent=pilot.replay(pilot.LIVE_ROOT/'A',prepared)
        protocol=pilot.build_protocol(prepared,'B',parent=parent)
        write_exclusive(args.output,protocol)
        print(json.dumps(dict(protocol_B_sha256=checksum(protocol),status=protocol['status'],api_calls=0)))
        return 0
    if args.command=='replay':
        result=pilot.replay(pilot.LIVE_ROOT/args.phase,prepared)
    else:
        protocol=strict_json(args.protocol.read_text())
        result=pilot.execute(prepared,protocol,authorized_protocol_sha256=args.authorize_protocol_sha256,
                             accept_unverified_limits=args.accept_unverified_limits)
    print(json.dumps({k:result.get(k) for k in ('phase','mode','status','error','metrics','official_success')}))
    return 0 if result['status']=='completed' else 2


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception:
        # Avoid exception chains or arbitrary filesystem/server/credential text.
        print('RQ0 v1.3 stopped; inspect persisted records offline. No retry.');raise SystemExit(2)
