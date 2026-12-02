"""Reproducible synthetic qualification, explicitly NOT Qwen inference."""
import argparse
from pathlib import Path
import socket
from unittest.mock import patch

from autonomous_llm_planning import rq0_v10 as p
from autonomous_llm_planning.instrumented_planning import canonical, checksum
from autonomous_llm_planning.rq0_v4_contracts import Node
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def fixture(request, seconds):
    body=request['body'];node=Node(**body['node'])
    value=p.dag.produce(node,1,{k:v['value'] for k,v in body['inputs'].items()},body['external'])
    if node.kind=='segments':
        # This is a validated artificial route, never a returned model answer.
        value.update(status='complete',unknowns=[])
    return dict(content=canonical(value),model='lab-qwen38',finish_reason='stop',reported_usage=None,
                input_tokens=None,output_tokens=None,reasoning_tokens=None,http_seconds=None,
                evidence=dict(origin='SYNTHETIC_PUBLIC_ROW_FIXTURE_NOT_QWEN'))


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args();args.output_dir.mkdir(parents=True,mode=0o700,exist_ok=False)
    with patch.object(socket,'getaddrinfo',side_effect=RuntimeError('Offline qualification')), \
            patch.object(socket,'create_connection',side_effect=RuntimeError('Offline qualification')), \
            patch.object(socket.socket,'connect',side_effect=RuntimeError('Offline qualification')), \
            patch.object(socket.socket,'connect_ex',side_effect=RuntimeError('Offline qualification')), \
            patch.object(p.transport,'_environment_credential',side_effect=RuntimeError('No credentials')):
        prepared=p.prepare();p.persist_prepare(args.output_dir/'prepare',prepared)
        pa=p.build_protocol(prepared,qualification=True)
        ar=p._run(args.output_dir/'A',prepared,pa,authorization=checksum(pa),accept_unverified_limits=True,exchange=fixture)
        pb=p.build_protocol(prepared,'B',parent=ar,qualification=True)
        br=p._run(args.output_dir/'B',prepared,pb,parent=ar,authorization=checksum(pb),accept_unverified_limits=True,exchange=fixture)
        before={str(x):checksum(x.read_text()) for x in args.output_dir.rglob('*') if x.is_file()}
        replay=p.replay(args.output_dir/'B',prepared)
        after={str(x):checksum(x.read_text()) for x in args.output_dir.rglob('*') if x.is_file()}
        if replay != br or before != after:raise RuntimeError('replay_integrity')
        summary=dict(origin='SYNTHETIC_QUALIFICATION_NOT_LLM_RESULTS',api_calls=0,
                     A=ar['status'],B=br['status'],cumulative_metrics=br['cumulative_metrics'],
                     operational_counts=br['metrics']['operational_counts'],official_success='NOT_EVALUATED',
                     artifacts=len(br['snapshot']),replay_identical=True,replay_writes=0,
                     repair_prepared=p.repair_branches(p.restore_registry(br['snapshot']),br['verification'])['status'])
        write_exclusive(args.output_dir/'summary.json',summary)
        write_exclusive(args.output_dir/'campaign-design.json',p.campaign_forecast())
        print(canonical(summary))
    return 0


if __name__=='__main__':raise SystemExit(main())
