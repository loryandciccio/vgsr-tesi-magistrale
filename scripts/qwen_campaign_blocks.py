"""Prepare or collect model-specific blocks offline; execute one authorized manifest at a time."""
import argparse
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import qwen_campaign_blocks as blocks
from autonomous_llm_planning.adapters.travelplanner import final_test_campaign as campaign
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_runner import write_exclusive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    prepare = sub.add_parser('prepare')
    prepare.add_argument('--dataset', type=Path, required=True)
    prepare.add_argument('--directory', type=Path, required=True)
    prepare.add_argument('--seed', type=int, default=42)
    prepare.add_argument('--model', choices=('qwen', 'glm'), default='qwen')
    prepare.add_argument('--revision', choices=('v2', 'v3'), default='v3')
    prepare.add_argument('--sizes', type=int, nargs='+')
    collect = sub.add_parser('collect')
    collect.add_argument('--dataset', type=Path, required=True)
    collect.add_argument('--directory', type=Path, required=True)
    collect.add_argument('--output', type=Path, required=True)
    export = sub.add_parser('export')
    export.add_argument('--dataset', type=Path, required=True)
    export.add_argument('--directory', type=Path, required=True)
    export.add_argument('--condition', choices=campaign.CONDITIONS, required=True)
    export.add_argument('--arm', choices=(*campaign.REPAIR_ARMS, 'R2'))
    export.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'prepare':
        sizes = args.sizes or ((52, 52, 51, 51, 51, 51) if args.model == 'glm' else blocks.SIZES)
        plan = blocks.prepare(args.dataset, args.directory, seed=args.seed, sizes=sizes,
                              model=args.model, revision=args.revision)
        print(json.dumps(dict(parent_sha256=checksum(plan), blocks=plan['blocks'])))
        return
    summary = blocks.collect(args.dataset, args.directory)
    if args.command == 'collect':
        write_exclusive(args.output, summary)
    else:
        plan, _ = blocks.load_plan(args.directory)
        with args.output.open('x', encoding='utf-8') as stream:
            for row in campaign.leaderboard_rows(args.dataset, plan, summary, args.condition, args.arm):
                stream.write(json.dumps(row, ensure_ascii=False)+'\n')
    print(json.dumps(dict(complete=summary['analysis']['complete'], blocks=summary['blocks'],
                         missing_queries=len(summary['missing_rows']))))


if __name__ == '__main__':
    main()
