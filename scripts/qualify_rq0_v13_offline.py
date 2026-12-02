"""Independent v1.3 offline end-to-end qualification. No DNS, network or keys.

Creates a fresh output directory and exercises two synthetically authorized
phases with explicit synthetic provenance, then verifies read-only replay.
Never falls back to the real HTTPS transport.
"""
from pathlib import Path
from dataclasses import asdict
from unittest.mock import patch
import argparse
import hashlib
import json
import socket

from autonomous_llm_planning import rq0_v13 as pilot
from autonomous_llm_planning.instrumented_planning import checksum, canonical
from autonomous_llm_planning.rq0_v4_contracts import Node
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def fixture(request, seconds):
    body=request["body"]
    node=Node(**body["node"])
    values={k:v["value"] for k,v in body["inputs"].items()}
    output=pilot.dag.produce(node,1,values,body["external"])
    return dict(content=canonical(output),model="lab-qwen38",finish_reason="stop",
                reported_usage=None,input_tokens=None,output_tokens=None,
                reasoning_tokens=None,http_seconds=None,
                evidence=dict(origin="SYNTHETIC_FIXTURE_NOT_QWEN"))


def file_sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1048576),b""):
            h.update(block)
    return h.hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    args=parser.parse_args()
    root=args.output_dir
    if root.exists():
        raise FileExistsError("Qualification output must be fresh")
    prepared=pilot.prepare()
    with (patch.object(socket.socket,"connect",side_effect=AssertionError("No network")),
          patch.object(socket.socket,"connect_ex",side_effect=AssertionError("No network")),
          patch.object(socket,"getaddrinfo",side_effect=AssertionError("No DNS")),
          patch("socket.create_connection",side_effect=AssertionError("No network")),
          patch("autonomous_llm_planning.rq0_v10_transport._environment_credential",
                side_effect=AssertionError("No real credentials")),
          patch("autonomous_llm_planning.rq0_v10_transport.exchange",
                side_effect=AssertionError("No live transport"))):
        pilot.persist_prepare(root/"prepare",prepared)
        a_protocol=pilot.build_protocol(prepared,qualification=True)
        a=pilot._run(root/"A",prepared,a_protocol,
                     authorization=checksum(a_protocol),accept_unverified_limits=True,
                     exchange=fixture)
        if a["status"]!="completed":
            raise ValueError("synthetic phase A did not complete")
        b_protocol=pilot.build_protocol(prepared,"B",parent=a,qualification=True)
        b=pilot._run(root/"B",prepared,b_protocol,parent=a,
                     authorization=checksum(b_protocol),accept_unverified_limits=True,
                     exchange=fixture)
        if b["status"]!="completed":
            raise ValueError("synthetic phase B did not complete")
        def hashes():
            return {str(p):file_sha(p) for p in root.rglob("*") if p.is_file()}
        before=hashes()
        replay_a=pilot.replay(root/"A",prepared)
        replay_b=pilot.replay(root/"B",prepared)
        after=hashes()
        if replay_a!=a or replay_b!=b or before!=after:
            raise ValueError("Replay mismatch or write")
        findings={x["id"]:x["state"] for x in b["verification"]["findings"]}
        if findings["return_convention"]!="PASS" or findings["itinerary_contract"]!="PASS":
            raise ValueError("Wrong benchmark loop interpretation")
        summary=dict(
            provenance="SYNTHETIC_QUALIFICATION_NOT_QWEN",
            actual_model_calls=0,
            POST_attempts=0,
            synthetic_dispatches_a=a["metrics"]["synthetic_dispatches"],
            synthetic_dispatches_b=b["metrics"]["synthetic_dispatches"],
            artifacts=len(b["snapshot"]),
            export_days=len(b["export"]["plan"]),
            status_a=a["status"],status_b=b["status"],
            operational_state=b["verification"]["state"],
            operational_counts=b["metrics"]["operational_counts"],
            return_convention=findings["return_convention"],
            itinerary_contract=findings["itinerary_contract"],
            official_success="NOT_EVALUATED",
            repair_status="PREPARED_NOT_EXECUTABLE",
            replay_no_writes=True,
            benchmark_rule=pilot.dag.BENCHMARK_RULE,
            benchmark_source_sha256=pilot.dag.BENCHMARK_FUNCTION_SHA256
        )
        write_exclusive(root/"summary.json",summary)
        print(json.dumps(summary,ensure_ascii=False))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
