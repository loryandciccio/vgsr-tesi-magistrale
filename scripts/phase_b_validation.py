"""Phase B held-out validation test (repair v3.0 on v4.3 validation states, arms R0/R1/R4/R5): freeze, separately authorized run, collect.

  freeze   write the manifest (offline, 0 calls)
  run      separately authorized live run; must run under scripts/with_lab_keychain.py qwen
  continuation-freeze  continuation manifest of a stopped run (unstarted episodes only; offline, 0 calls)
  continuation-run     separately authorized run of a frozen continuation; under with_lab_keychain.py qwen
  collect  read-only replay of every episode, plus receipt for offline scoring
No retry; consumed episodes are never rerun.
"""
import argparse
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import phase_b_validation as pilot
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('freeze'); p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('run'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--authorize-manifest-sha256', required=True)
    p.add_argument('--accept-unverified-limits', action='store_true')
    p = sub.add_parser('continuation-freeze'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--runs', type=Path, nargs='+', required=True); p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('continuation-run'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--continuation', type=Path, required=True)
    p.add_argument('--authorize-continuation-sha256', required=True)
    p.add_argument('--accept-unverified-limits', action='store_true')
    p = sub.add_parser('collect'); p.add_argument('--manifest', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'freeze':
        manifest = pilot.manifest()
        write_exclusive(args.output, manifest)
        print(json.dumps(dict(kind=manifest['kind'], manifest_sha256=checksum(manifest), episodes=len(manifest['entries']),
                              max_calls=manifest['max_calls'], api_calls=0)))
        return 0
    manifest = strict_json(args.manifest.read_text())
    if args.command == 'continuation-freeze':
        cont = pilot.continuation(manifest, [strict_json(r.read_text()) for r in args.runs])
        write_exclusive(args.output, cont)
        print(json.dumps(dict(kind=cont['kind'], continuation_sha256=checksum(cont), episodes=len(cont['entries']),
                              consumed=len(cont['consumed']), max_calls=cont['max_calls'], api_calls=0)))
        return 0
    if args.command == 'continuation-run':
        record = pilot.run_continuation(manifest, strict_json(args.continuation.read_text()),
                                        authorized_continuation_sha256=args.authorize_continuation_sha256,
                                        accept_unverified_limits=args.accept_unverified_limits,
                                        log=lambda r: print(json.dumps(r), flush=True))
        return 0 if all(r['status'] == 'completed' for r in record['episodes']) else 2
    if args.command == 'collect':
        args.output.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        out = pilot.collect(manifest)
        write_exclusive(args.output, out)
        write_exclusive(args.output.with_name(args.output.stem+'-receipt.json'), pilot.collection_receipt(args.output))
        print(json.dumps(dict(episodes=len(out['episodes']), api_calls=0)))
        return 0
    record = pilot.run(manifest, authorized_manifest_sha256=args.authorize_manifest_sha256,
                       accept_unverified_limits=args.accept_unverified_limits, log=lambda r: print(json.dumps(r), flush=True))
    return 0 if all(r['status'] == 'completed' for r in record['episodes']) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Validation test stopped ({type(error).__name__}); inspect persisted records offline. No retry.')
        raise SystemExit(2)
