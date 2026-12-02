"""External offline scoring of a v1.4 re-export of the sealed v1.3 plan; never repair input.

Runs in the pinned TravelPlanner evaluator environment (Python 3.10). Standard
library plus the upstream runtime only: it verifies the receipt chain, that the
v1.4 literal equals the sealed v1.3 export and that the candidate equals the
literal with the logged B0 transformations replayed. No downloads or model calls.
"""
import argparse
import contextlib
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

import evaluate_travelplanner_subset as previous
import evaluate_rq0_v10 as v10

RECEIPT_STATUS = 'V14_REEXPORT_OF_SEALED_V13_VERIFIED_FOR_EXTERNAL_SCORING'
EXPORT_VERSION = 'rq0-dag-export-v1.4-b0-evaluation-record-v2'


def verified_case(reexport_dir, phase_directory, preparation):
    receipt = json.loads((reexport_dir/'scoring-receipt.json').read_text())
    record = json.loads((reexport_dir/'reexport.json').read_text())
    files = dict(result=phase_directory/'result.json', candidate=phase_directory/'candidate_eval.json',
                 preparation=preparation)
    if (receipt['status'] != RECEIPT_STATUS or receipt['export_version'] != EXPORT_VERSION
            or record['version'] != EXPORT_VERSION or record['model_calls'] != 0
            or receipt['official_feedback_allowed_for_repair'] is not False
            or receipt['reexport_file_sha256'] != previous.digest(reexport_dir/'reexport.json')
            or any(receipt[f'source_{k}_file_sha256'] != previous.digest(p) for k, p in files.items())):
        raise ValueError('v14_reexport_receipt_chain_mismatch')
    v13_receipt = json.loads((phase_directory/'scoring-receipt.json').read_text())
    if (record['source_receipt_sha256'] != previous.digest(phase_directory/'scoring-receipt.json')
            or v13_receipt['result_file_sha256'] != previous.digest(files['result'])
            or v13_receipt['status'] != 'REPLAY_VERIFIED_FOR_EXTERNAL_SCORING'):
        raise ValueError('sealed_v13_receipt_required')
    result = json.loads(files['result'].read_text())
    if record['literal'] != result['export'] or json.loads(files['candidate'].read_text()) != result['export']:
        raise ValueError('v14_literal_must_equal_sealed_v13_export')
    if previous.replay_logged_transformations(record['literal'], record['transformations']) != record['candidate']:
        raise ValueError('candidate_is_not_literal_plus_logged_transformations')
    prepared = json.loads(preparation.read_text())
    repository = Path(__file__).resolve().parents[1]
    case = v10.prepare_case(dict(result, export=record['candidate']), prepared,
                            repository/'data/travelplanner/train.csv')
    sources = {str(p.resolve()): previous.digest(p) for p in (*files.values(), phase_directory/'scoring-receipt.json',
                                                               reexport_dir/'reexport.json', reexport_dir/'scoring-receipt.json')}
    return case, record, sources


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preparation', type=Path, required=True)
    parser.add_argument('--phase-directory', type=Path, required=True)
    parser.add_argument('--reexport-dir', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--environment-manifest', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    case, record, sources = verified_case(args.reexport_dir, args.phase_directory, args.preparation)
    environment = json.loads(args.environment_manifest.read_text()); runtime = args.runtime.resolve()
    previous.verify_environment(environment, runtime)
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.environ.update(GRADIO_ANALYTICS_ENABLED='False', HF_HUB_OFFLINE='1', HF_DATASETS_OFFLINE='1')
    sys.dont_write_bytecode = True; sys.path[:0] = [str(runtime/'evaluation'), str(runtime)]
    initial = Path.cwd()
    try:
        with (args.output_dir/'evaluator-log.txt').open('x') as log, contextlib.redirect_stdout(log), contextlib.redirect_stderr(log), \
                patch.object(socket.socket, 'connect', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket.socket, 'connect_ex', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket, 'getaddrinfo', side_effect=RuntimeError('Offline scoring')), \
                patch.object(socket, 'create_connection', side_effect=RuntimeError('Offline scoring')):
            cs = importlib.import_module('commonsense_constraint'); hard = importlib.import_module('hard_constraint')
            score = previous.evaluate_case(case, cs.evaluation, hard.evaluation)
    finally:
        os.chdir(initial)
    if sources != {path: previous.digest(path) for path in sources}:
        raise ValueError('scoring_source_changed')
    previous.verify_environment(environment, runtime)
    previous.write_json(args.output_dir/'official-train-subset-score.json', dict(
        scope='Exploratory train:1 scoring with pinned official functions; not full benchmark FPR',
        mode='V14_REEXPORT_OF_SEALED_LIVE_V13_OFFLINE_SCORE', export_version=EXPORT_VERSION,
        transformations=record['transformations'], upstream_commit=previous.UPSTREAM_COMMIT,
        result=score, aggregate=previous.aggregate([score]), sources=sources,
        official_feedback_allowed_for_repair=False, model_calls=0))
    print('External offline scoring of v1.4 re-export persisted; no repair feedback.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
