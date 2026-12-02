"""External offline scoring of a frozen LIVE v1.0 export; never repair input.

Run in the preserved TravelPlanner evaluator environment. No downloads or model
calls. Reuses pinned upstream environment checks and scoring semantics from B0.
"""
import argparse
import ast
import contextlib
import csv
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

import evaluate_travelplanner_subset as previous


def prepare_case(result, prepared, dataset):
    if (result.get('mode') != 'LIVE' or result.get('phase') != 'B' or result.get('status') != 'completed'
            or result.get('official_success') != 'NOT_EVALUATED' or not result.get('export')):
        raise ValueError('frozen_real_completed_B_required')
    if previous.digest(dataset) != previous.TRAIN_SHA256:
        raise ValueError('dataset_integrity')
    # Metadata belongs exclusively to the external scorer after export freeze.
    # Never expose structured constraints or annotated plans to the DAG runner.
    with Path(dataset).open(newline='',encoding='utf-8') as stream:
        row=next(r for i,r in enumerate(csv.DictReader(stream)) if i==1)
    question={key:row[key] for key in previous.QUERY_FIELDS}
    for key in ('days','visiting_city_number','people_number','budget'):question[key]=int(question[key])
    question['local_constraint']=ast.literal_eval(question['local_constraint'])
    candidate=result['export']
    previous.validate_candidate(candidate,question,1)
    if candidate['query'] != prepared['public']['query']:
        raise ValueError('query_drift')
    return dict(row_index=1,upstream_idx=2,days=question['days'],level=question['level'],question=question,candidate=candidate)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preparation',type=Path,required=True)
    parser.add_argument('--phase-directory',type=Path,required=True)
    parser.add_argument('--runtime',type=Path,required=True)
    parser.add_argument('--environment-manifest',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args(argv)
    # Runner replay is performed by the project's Python environment beforehand.
    # This scorer runs under Python 3.10, so it verifies a sealed replay receipt
    # rather than importing the Python >=3.11 planning package.
    prepared=json.loads(args.preparation.read_text())
    result_path=args.phase_directory/'result.json';candidate_path=args.phase_directory/'candidate_eval.json'
    result=json.loads(result_path.read_text())
    receipt=json.loads((args.phase_directory/'scoring-receipt.json').read_text())
    sources={str(p.resolve()):previous.digest(p) for p in (args.preparation,result_path,candidate_path,args.phase_directory/'scoring-receipt.json')}
    if (receipt['result_file_sha256'] != previous.digest(result_path)
            or receipt['candidate_file_sha256'] != previous.digest(candidate_path)
            or receipt['preparation_file_sha256'] != previous.digest(args.preparation)
            or receipt['status'] != 'REPLAY_VERIFIED_FOR_EXTERNAL_SCORING'
            or receipt['official_feedback_allowed_for_repair'] is not False):
        raise ValueError('sealed_replay_receipt_required')
    if json.loads(candidate_path.read_text()) != result['export']:
        raise ValueError('export_drift')
    repository=Path(__file__).resolve().parents[1]
    case=prepare_case(result,prepared,repository/'data/travelplanner/train.csv')
    environment=json.loads(args.environment_manifest.read_text());runtime=args.runtime.resolve()
    previous.verify_environment(environment,runtime)
    args.output_dir.mkdir(parents=True,mode=0o700,exist_ok=False)
    os.environ.update(GRADIO_ANALYTICS_ENABLED='False',HF_HUB_OFFLINE='1',HF_DATASETS_OFFLINE='1')
    sys.dont_write_bytecode=True;sys.path[:0]=[str(runtime/'evaluation'),str(runtime)]
    initial=Path.cwd()
    try:
        with (args.output_dir/'evaluator-log.txt').open('x') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log), \
                patch.object(socket.socket,'connect',side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket.socket,'connect_ex',side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket,'getaddrinfo',side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket,'create_connection',side_effect=RuntimeError('Offline scoring')):
            cs=importlib.import_module('commonsense_constraint');hard=importlib.import_module('hard_constraint')
            score=previous.evaluate_case(case,cs.evaluation,hard.evaluation)
    finally:
        os.chdir(initial)
    if sources != {path:previous.digest(path) for path in sources}:
        raise ValueError('scoring_source_changed')
    previous.verify_environment(environment,runtime)
    previous.write_json(args.output_dir/'official-train-subset-score.json',dict(
        scope='Exploratory train:1 scoring with pinned official functions; not full benchmark FPR',
        mode='LIVE_FROZEN_PLAN_OFFLINE_SCORE',upstream_commit=previous.UPSTREAM_COMMIT,
        result=score,aggregate=previous.aggregate([score]),sources=sources,
        official_feedback_allowed_for_repair=False,model_calls=0))
    print('External offline scoring persisted; no repair feedback.')
    return 0


if __name__=='__main__':raise SystemExit(main())
