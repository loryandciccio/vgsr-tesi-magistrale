"""RQ0 export v1.4: DAG plans get the same logged evaluation record as B0.

B0 candidates were produced by ``direct_plan.evaluation_record_v2`` (T1/T2,
notably ``append_terminal_semicolon`` on attractions, every edit logged), while
the v1.0-v1.3 DAG runners exported ``submission_record`` literals unchanged. The
pinned evaluator parses attractions with ``split(';')[:-1]``, so DAG attractions
were never checked. v1.4 applies the identical B0 function to the DAG literal,
keeping literal, candidate and transformation log separately.

``reexport_sealed_v13`` derives a v1.4 export of the sealed real v1.3 plan
offline in a NEW directory: no model call, no change to v1.3 files, no new
generation. The official evaluator result is never repair feedback.
"""
from pathlib import Path
import hashlib

from . import rq0_v13 as v13
from .direct_plan import (SUBMISSION_VERSION, evaluation_record_v2, parse_direct_v2,
                          submission_record)
from .instrumented_planning import checksum
from .rq0_v4_contracts import restore_registry, strict_json
from .rq0_v4_runner import write_exclusive

EXPORT_VERSION = 'rq0-dag-export-v1.4-b0-evaluation-record-v2'
RECEIPT_STATUS = 'V14_REEXPORT_OF_SEALED_V13_VERIFIED_FOR_EXTERNAL_SCORING'


def export(direct, *, days, row_index, query, reference_text):
    """Literal (v1.3 convention) plus the B0 evaluation record and its edit log."""
    parsed = parse_direct_v2(direct, expected_days=days)
    literal = submission_record(parsed, row_index=row_index, query=query)
    candidate, transformations = evaluation_record_v2(parsed, row_index=row_index, query=query,
                                                      reference_text=reference_text)
    return dict(version=EXPORT_VERSION, b0_submission_version=SUBMISSION_VERSION,
                literal=literal, candidate=candidate, transformations=transformations)


def _file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def reexport_sealed_v13(output_dir, preparation_path, phase_directory=None):
    """Re-export the sealed LIVE v1.3 B plan under v1.4. Offline and read-only on v1.3."""
    phase_directory = Path(phase_directory or v13.LIVE_ROOT/'B')
    preparation_path = Path(preparation_path)
    prepared = strict_json(preparation_path.read_text())
    result = v13.replay(phase_directory, prepared)  # full read-only provenance check
    if result['mode'] != 'LIVE' or result['phase'] != 'B' or result['status'] != 'completed' or not result['export']:
        raise ValueError('completed_live_v13_B_required')
    receipt_path = phase_directory/'scoring-receipt.json'
    receipt = strict_json(receipt_path.read_text())
    sources = dict(result=phase_directory/'result.json', candidate=phase_directory/'candidate_eval.json',
                   preparation=preparation_path)
    if (receipt.get('status') != 'REPLAY_VERIFIED_FOR_EXTERNAL_SCORING'
            or receipt.get('official_feedback_allowed_for_repair') is not False
            or receipt['result_file_sha256'] != _file_sha(sources['result'])
            or receipt['candidate_file_sha256'] != _file_sha(sources['candidate'])
            or receipt['preparation_file_sha256'] != _file_sha(sources['preparation'])):
        raise ValueError('sealed_v13_receipt_mismatch')
    registry = restore_registry(result['snapshot'])
    assembled = v13.dag.assemble(registry)
    exported = export(assembled['direct'], days=registry.current()['specification'].value()['days'],
                      row_index=1, query=prepared['public']['query'],
                      reference_text=prepared['public']['reference_information'])
    if exported['literal'] != result['export']:
        raise ValueError('v14_literal_differs_from_sealed_v13_export')
    record = dict(exported, mode='OFFLINE_REEXPORT_OF_SEALED_LIVE_V13', model_calls=0,
                  source_v13_protocol_sha256=result['protocol_sha256'],
                  source_files={k: dict(path=str(v), sha256=_file_sha(v)) for k, v in sources.items()},
                  source_receipt_sha256=_file_sha(receipt_path),
                  official_feedback_allowed_for_repair=False)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
    write_exclusive(output_dir/'reexport.json', record)
    write_exclusive(output_dir/'scoring-receipt.json', dict(
        status=RECEIPT_STATUS, export_version=EXPORT_VERSION, official_feedback_allowed_for_repair=False,
        reexport_file_sha256=_file_sha(output_dir/'reexport.json'),
        candidate_sha256=checksum(exported['candidate']), literal_sha256=checksum(exported['literal']),
        **{f'source_{k}_file_sha256': v['sha256'] for k, v in record['source_files'].items()}))
    return record
