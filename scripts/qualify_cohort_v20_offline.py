"""End-to-end dry run of cohort v2.0 through the LIVE code path, fully offline.

The HTTPS exchange is replaced by a synthetic producer, the credential lookup and
every socket/DNS call are forbidden, and all roots point to a fresh directory.
Construction manifest -> authorized run (A then B per row) -> repair manifest ->
authorized arms -> read-only collection. Nothing here is Qwen evidence.
"""
import argparse
import json
import socket
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tests'))
import repair_fixtures as fx  # noqa: E402

from autonomous_llm_planning import rq0_v13 as v13  # noqa: E402
from autonomous_llm_planning.adapters.travelplanner import cohort, cohort_v21, cohort_v22, cohort_v23, cohort_v24, cohort_v25, cohort_profile  # noqa: E402
from autonomous_llm_planning.instrumented_planning import canonical, checksum  # noqa: E402
from autonomous_llm_planning.rq0_v4_contracts import Node  # noqa: E402
from autonomous_llm_planning.rq0_v4_runner import write_exclusive  # noqa: E402


def producer(request, seconds):
    """Construction: public mock mechanics; repair: the fixing producer."""
    body = request['body']
    if body['feedback'] is not None:
        response = fx.fixing(request, seconds)
    else:
        value = v13.dag.produce(Node(**body['node']), 1, {k: v['value'] for k, v in body['inputs'].items()}, body['external'])
        response = dict(content=canonical(value), model='lab-qwen38', finish_reason='stop', reported_usage=None,
                        input_tokens=None, output_tokens=None, reasoning_tokens=None, http_seconds=0.01)
    return dict(response, http_request_attempted=True, evidence=dict(origin='SYNTHETIC_DRY_RUN_NOT_QWEN'))


def dry_run(root, rows=cohort.ROWS, log=lambda r: None, module=cohort):
    cohort = module
    root = Path(root)
    if root.exists():
        raise FileExistsError('dry-run root must be fresh')
    guards = [patch.object(socket.socket, 'connect', side_effect=AssertionError('No network')),
              patch.object(socket.socket, 'connect_ex', side_effect=AssertionError('No network')),
              patch.object(socket, 'getaddrinfo', side_effect=AssertionError('No DNS')),
              patch('socket.create_connection', side_effect=AssertionError('No network')),
              patch('autonomous_llm_planning.rq0_v10_transport._environment_credential',
                    side_effect=AssertionError('No real credentials')),
              patch('autonomous_llm_planning.rq0_v10_transport.exchange', side_effect=producer),
              patch.object(cohort_profile, 'RESULTS_ROOT', root)]
    if hasattr(cohort, 'COHORT_ROOT'):
        guards.append(patch.object(cohort, 'COHORT_ROOT', root/cohort_profile.COHORT_ROOT_RELATIVE))
    for g in guards:
        g.start()
    try:
        manifest = cohort.construction_manifest(rows)
        built = cohort.run_construction(manifest, authorized_manifest_sha256=checksum(manifest),
                                        accept_unverified_limits=True, log=log)
        repair = cohort.repair_manifest(rows)
        arms = cohort.run_repairs(repair, authorized_manifest_sha256=checksum(repair), log=log)
        collected = cohort.collect(rows)
        return dict(construction_manifest_sha256=checksum(manifest), repair_manifest_sha256=checksum(repair),
                    construction=built['rows'], arms=arms, collected=collected,
                    repair_manifest=repair)
    finally:
        for g in reversed(guards):
            g.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--version', choices=('v2.0', 'v2.1', 'v2.2', 'v2.3', 'v2.4', 'v2.5'), default='v2.1')
    args = parser.parse_args()
    result = dry_run(args.output_dir, module=dict(v2_0=cohort, v2_1=cohort_v21, v2_2=cohort_v22, v2_3=cohort_v23, v2_4=cohort_v24, v2_5=cohort_v25)[args.version.replace('.', '_')])
    summary = dict(provenance='SYNTHETIC_DRY_RUN_NOT_QWEN', api_calls=0,
                   rows=len(result['construction']),
                   constructed=sum(r['B'] == 'completed' for r in result['construction']),
                   arms_run=len(result['arms']),
                   outcomes={f"{r['row']}:{r['arm']}": r['outcome'] for r in result['arms']},
                   synthetic_calls=sum(r['calls'] for r in result['arms']) +
                   sum(r.get('calls') or 0 for r in result['construction']))
    (args.output_dir/'dry-run-summary.json').write_text(json.dumps(summary, indent=1, sort_keys=True))
    write_exclusive(args.output_dir/'collection.json', result['collected'])
    write_exclusive(args.output_dir/'collection-receipt.json', (cohort_v21 if args.version == 'v2.1' else cohort).collection_receipt(args.output_dir/'collection.json'))
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
