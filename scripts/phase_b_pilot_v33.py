"""Phase B train pilot v4 (repair v3.3, deterministic lodging) on the natural states of the v3.2 pilot: freeze, authorized run, collect.

  freeze   write the manifest bound to the frozen v3.2 pilot manifest (offline, 0 calls)
  run      separately authorized live run; must run under scripts/with_lab_keychain.py qwen
  collect  read-only replay of every episode, plus receipt for offline scoring
No retry; consumed episodes are never rerun.
"""
import argparse
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import phase_b_pilot_v33 as pilot
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive

PARENT = Path(__file__).resolve().parents[1]/'protocols/phase_b_train_pilot_v3_diversity_frozen.json'


def parent_manifest():
    parent = strict_json(PARENT.read_text())
    if checksum(parent) != pilot.PARENT_MANIFEST_SHA256:
        raise ValueError('v32_pilot_manifest_mismatch')
    return parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('freeze'); p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('run'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--authorize-manifest-sha256', required=True)
    p.add_argument('--accept-unverified-limits', action='store_true')
    p = sub.add_parser('collect'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        manifest = pilot.manifest(parent_manifest())
        write_exclusive(args.output, manifest)
        print(json.dumps(dict(kind=manifest['kind'], manifest_sha256=checksum(manifest), episodes=len(manifest['entries']),
                              max_calls=manifest['max_calls'], comparator=manifest['comparator'], api_calls=0)))
        return 0
    manifest = strict_json(args.manifest.read_text())
    if args.command == 'collect':
        args.output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        out = pilot.collect(manifest)
        write_exclusive(args.output, out)
        write_exclusive(args.output.with_name(args.output.stem+'-receipt.json'), pilot.collection_receipt(args.output))
        print(json.dumps(dict(episodes=len(out['episodes']), api_calls=0)))
        return 0
    record = pilot.run(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256,
                       accept_unverified_limits=args.accept_unverified_limits, parent=parent_manifest(),
                       log=lambda r: print(json.dumps(r), flush=True))
    return 0 if all(r['status'] == 'completed' for r in record['episodes']) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Pilot stopped ({type(error).__name__}); inspect persisted records offline. No retry.')
        raise SystemExit(2)
