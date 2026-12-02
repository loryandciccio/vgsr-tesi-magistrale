"""Freeze, execute once, or export the final three-day TravelPlanner campaign."""

import argparse
import fcntl
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import final_test_campaign as campaign
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.config import MODELS
from autonomous_llm_planning.rq0_v4_runner import write_exclusive

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    freeze = sub.add_parser('freeze')
    freeze.add_argument('--dataset', required=True, type=Path)
    freeze.add_argument('--count', required=True, type=int)
    freeze.add_argument('--seed', required=True, type=int)
    freeze.add_argument('--include-r2', action='store_true')
    freeze.add_argument('--revision', choices=('v1', 'v2', 'v3'), default='v1')
    freeze.add_argument('--model', choices=('qwen', 'glm'), default='qwen')
    freeze.add_argument('--output', required=True, type=Path)
    run = sub.add_parser('run')
    run.add_argument('--dataset', required=True, type=Path)
    run.add_argument('--manifest', required=True, type=Path)
    run.add_argument('--authorize-manifest-sha256', required=True)
    run.add_argument('--accept-unverified-limits', action='store_true')
    export = sub.add_parser('export')
    for flag in ('dataset', 'manifest', 'summary', 'output'):
        export.add_argument('--'+flag, required=True, type=Path)
    export.add_argument('--condition', choices=campaign.CONDITIONS, required=True)
    export.add_argument('--arm', choices=(*campaign.REPAIR_ARMS, 'R2'))
    args = parser.parse_args()
    if args.command == 'freeze':
        frozen = campaign.freeze(args.dataset, count=args.count, seed=args.seed, include_r2=args.include_r2,
                                 revision=args.revision, model=args.model)
        write_exclusive(args.output, frozen)
        print(json.dumps({k: frozen[k] for k in ('max_calls', 'max_output_reserved', 'arms')} |
                         {'rows': len(frozen['rows']), 'manifest_sha256': checksum(frozen)}))
        return 0
    frozen = json.loads(args.manifest.read_text())
    if args.command == 'export':
        summary = json.loads(args.summary.read_text())
        rows = list(campaign.leaderboard_rows(args.dataset, frozen, summary, args.condition, args.arm))
        with args.output.open('x', encoding='utf-8') as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False)+'\n')
        return 0
    if not args.accept_unverified_limits:
        raise ValueError('explicit_acceptance_of_unverified_service_limits_required')
    if frozen['model'] not in {config.model_id for config in MODELS.values()}:
        raise ValueError('unsupported_campaign_model')
    root = ROOT/'results/rq0/final_test'/args.authorize_manifest_sha256
    # A lock is per backbone, so Qwen and GLM can run together but duplicate
    # launches of the same model fail before dispatch.
    lock_directory = ROOT/'results/rq0/final_test'
    lock_directory.mkdir(parents=True, exist_ok=True)
    with (lock_directory/(frozen['model']+'.lock')).open('a') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = campaign.run(frozen, args.dataset, root, args.authorize_manifest_sha256,
                              log=lambda r: print(json.dumps(r), flush=True))
    return 0 if all(r['status']=='completed' for r in result['episodes']) else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'Campaign stopped ({type(error).__name__}). Inspect the ledger. No automatic retry.')
        raise SystemExit(2)
