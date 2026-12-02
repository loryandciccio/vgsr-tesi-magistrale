"""Cohort v4.3 ablation on validation (pre-registered 2x2: structure x derived context): D-fixed-nc, D-chain-nc.

  freeze-construction  write the manifest (offline, 0 calls)
  run-construction     separately authorized live run; must run under scripts/with_lab_keychain.py qwen
  collect              read-only replay of every row and condition, plus receipt for offline scoring
No retry; consumed phases are never rerun.
"""
import argparse
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import cohort_v43_ablation as cohort
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('freeze-construction'); p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('run-construction'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--authorize-manifest-sha256', required=True)
    p.add_argument('--accept-unverified-limits', action='store_true')
    p = sub.add_parser('collect'); p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'freeze-construction':
        manifest = cohort.construction_manifest()
        write_exclusive(args.output, manifest)
        print(json.dumps(dict(kind=manifest['kind'], manifest_sha256=checksum(manifest), entries=len(manifest['rows']),
                              max_calls=manifest['max_calls'], api_calls=0)))
        return 0
    if args.command == 'collect':
        args.output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        out = cohort.collect()
        write_exclusive(args.output, out)
        write_exclusive(args.output.with_name(args.output.stem+'-receipt.json'), cohort.collection_receipt(args.output))
        print(json.dumps(dict(rows=len(out['construction']), api_calls=0)))
        return 0
    manifest = strict_json(args.manifest.read_text())
    record = cohort.run_construction(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256,
                                     accept_unverified_limits=args.accept_unverified_limits,
                                     log=lambda r: print(json.dumps(r), flush=True))
    return 0 if all(r['B'] == 'completed' for r in record['rows']) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Cohort stopped ({type(error).__name__}); inspect persisted records offline. No retry.')
        raise SystemExit(2)
