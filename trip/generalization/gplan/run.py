"""Command line: run any benchmark manifest end to end.

    python3 -m gplan.run domains/manifests/meetings.json --conditions direct,guards,chain \\
        --arms global,cost_aware --out /tmp/out.json

Only the offline stand-in model is available from the command line (``--model greedy``,
using the dataset's ``_oracle_extraction`` field for requirement extraction). A live
model is wired in Python with ``ChatBackend(send)``, where ``send`` wraps a reviewed
transport under its own frozen protocol and authorization.
"""
import argparse
import json
from pathlib import Path

from .benchmark import Benchmark
from .fake import greedy_model
from .pipeline import ARMS, CONDITIONS, dumps, run_campaign


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('manifest')
    p.add_argument('--model', choices=['greedy'], default='greedy')
    p.add_argument('--conditions', default=','.join(CONDITIONS))
    p.add_argument('--arms', default=','.join(ARMS))
    p.add_argument('--limit', type=int)
    p.add_argument('--max-rounds', type=int, default=3)
    p.add_argument('--call-budget', type=int)
    p.add_argument('--out')
    a = p.parse_args(argv)
    bench = Benchmark.load(a.manifest)
    campaign = run_campaign(bench, lambda inst: greedy_model({inst.query: inst.raw.get('_oracle_extraction', {})}),
                            limit=a.limit, conditions=a.conditions.split(','), arms=a.arms.split(','),
                            max_rounds=a.max_rounds, call_budget=a.call_budget)
    if a.out:
        with Path(a.out).open('x', encoding='utf-8') as stream:
            stream.write(dumps(campaign))
    print(json.dumps(dict(benchmark=campaign['benchmark'], summary=campaign['summary']), indent=1))


if __name__ == '__main__':
    main()
