"""Cohort v2.0-v2.5 (--version, default v2.1; v2.2-v2.5 = repair only, on the v2.1 construction): offline freeze/qualify/collect; separately authorized live construction and repair.

Live subcommands must run under scripts/with_lab_keychain.py qwen and need the
exact SHA-256 of the frozen manifest. No retry; consumed phases are never rerun.
"""
import argparse
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import cohort as cohort_v20, cohort_v21, cohort_v22, cohort_v23, cohort_v24, cohort_v25
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', choices=('v2.0', 'v2.1', 'v2.2', 'v2.3', 'v2.4', 'v2.5'), default='v2.1')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('freeze-construction'); p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('run-construction'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--authorize-manifest-sha256', required=True); p.add_argument('--accept-unverified-limits', action='store_true')
    p = sub.add_parser('freeze-repair'); p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('run-repair'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--authorize-manifest-sha256', required=True)
    p = sub.add_parser('collect'); p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    cohort = dict(v2_0=cohort_v20, v2_1=cohort_v21, v2_2=cohort_v22, v2_3=cohort_v23, v2_4=cohort_v24, v2_5=cohort_v25)[args.version.replace('.', '_')]
    if args.version in ('v2.2', 'v2.3', 'v2.4', 'v2.5') and args.command in ('freeze-construction', 'run-construction'):
        parser.error('v2.2-v2.5 reuse the v2.1 construction; use --version v2.1')
    if args.command in ('freeze-construction', 'freeze-repair'):
        manifest = cohort.construction_manifest() if args.command == 'freeze-construction' else cohort.repair_manifest()
        write_exclusive(args.output, manifest)
        print(json.dumps(dict(kind=manifest['kind'], manifest_sha256=checksum(manifest), rows=len(manifest['rows']),
                              max_calls=manifest['max_calls'], api_calls=0)))
        return 0
    if args.command == 'collect':
        out = cohort.collect()
        write_exclusive(args.output, out)
        write_exclusive(args.output.with_name(args.output.stem+'-receipt.json'), cohort.collection_receipt(args.output))
        print(json.dumps(dict(construction=len(out['construction']), repaired_rows=len(out['repair']), api_calls=0)))
        return 0
    manifest = strict_json(args.manifest.read_text())
    if args.command == 'run-construction':
        record = cohort.run_construction(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256,
                                         accept_unverified_limits=args.accept_unverified_limits,
                                         log=lambda r: print(json.dumps(r), flush=True))
        return 0 if all(r['B'] == 'completed' for r in record['rows']) else 2
    rows = cohort.run_repairs(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256,
                              log=lambda r: print(json.dumps(r), flush=True))
    return 0 if all(r['status'] == 'completed' for r in rows if 'status' in r) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        # Only the exception class: no server, filesystem or credential text.
        print(f'Cohort stopped ({type(error).__name__}); inspect persisted records offline. No retry.')
        raise SystemExit(2)
