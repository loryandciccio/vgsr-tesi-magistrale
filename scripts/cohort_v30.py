"""Cohort v3.0 on the 60 three-day validation rows: offline freeze/collect; separately authorized live phases.

Phases, each with its own frozen manifest and authorization (exact SHA-256):
  b0            B0 Direct Planning on the 60 rows (one call per row)
  construction  frozen v2.1 construction on the rows the interpreter v3.0 made eligible
  repair        repair v2.5 (R0, R1, R1-nc) on the failed S0, frozen after construction
Live subcommands must run under scripts/with_lab_keychain.py qwen. No retry; consumed phases are never rerun.
"""
import argparse
import json
from pathlib import Path

from autonomous_llm_planning import b0_v30
from autonomous_llm_planning.adapters.travelplanner import cohort_v30 as cohort
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for phase in ('b0', 'construction', 'repair'):
        p = sub.add_parser(f'freeze-{phase}'); p.add_argument('--output', type=Path, required=True)
        p = sub.add_parser(f'run-{phase}'); p.add_argument('--manifest', type=Path, required=True)
        p.add_argument('--authorize-manifest-sha256', required=True)
        if phase == 'construction':
            p.add_argument('--accept-unverified-limits', action='store_true')
    p = sub.add_parser('collect'); p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    cohort.universe_check()
    if args.command.startswith('freeze-'):
        phase = args.command[7:]
        manifest = (b0_v30.manifest(cohort.UNIVERSE) if phase == 'b0' else cohort.construction_manifest()
                    if phase == 'construction' else cohort.repair_manifest())
        write_exclusive(args.output, manifest)
        print(json.dumps(dict(kind=manifest['kind'], manifest_sha256=checksum(manifest), rows=len(manifest['rows']),
                              max_calls=manifest['max_calls'], api_calls=0)))
        return 0
    if args.command == 'collect':
        out = cohort.collect()
        write_exclusive(args.output, out)
        write_exclusive(args.output.with_name(args.output.stem+'-receipt.json'), cohort.collection_receipt(args.output))
        print(json.dumps(dict(universe=len(out['universe']), constructed=len(out['construction']),
                              repaired_rows=len(out['repair']), b0_delivered=sum(v is not None for v in out['b0'].values()),
                              api_calls=0)))
        return 0
    manifest = strict_json(args.manifest.read_text()); log = lambda r: print(json.dumps(r), flush=True)
    if args.command == 'run-b0':
        rows = b0_v30.run(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256, log=log)
        return 0 if all(r.get('status') == 'completed' for r in rows if 'status' in r) else 2
    if args.command == 'run-construction':
        record = cohort.run_construction(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256,
                                         accept_unverified_limits=args.accept_unverified_limits, log=log)
        return 0 if all(r['B'] == 'completed' for r in record['rows']) else 2
    rows = cohort.run_repairs(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256, log=log)
    return 0 if all(r['status'] == 'completed' for r in rows if 'status' in r) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Cohort stopped ({type(error).__name__}); inspect persisted records offline. No retry.')
        raise SystemExit(2)
