"""Offline replay of a completed live run under the current code (no network, no model).

Serves every recorded call from the run's ledger and compares the campaigns with ``out/campaigns.json``,
timings aside. Used to show that a code change leaves earlier live runs identical.

    python3 -B experiments/replay_live_run_offline.py protocols/kernel_v1/<protocol>.frozen.json ../results/<run>
"""
import json
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from gplan import experiment as X, preregistration as prereg  # noqa: E402
from gplan.ledger import Ledger  # noqa: E402


def main(protocol_path, run_dir):
    protocol = prereg.load(Path(protocol_path))
    ledger = Ledger.load(Path(run_dir) / 'out/ledger.jsonl')
    results = json.loads((Path(run_dir) / 'out/campaigns.json').read_text())
    consumed = set()
    again = X.replay(protocol, ledger, live=True, consumed=consumed, inputs=X.Inputs(protocol, live=True))
    a = json.dumps(X._strip_timings(results), sort_keys=True, default=str)
    b = json.dumps(X._strip_timings(json.loads(json.dumps(again, sort_keys=True, default=str))),
                   sort_keys=True, default=str)
    print(json.dumps(dict(identical=a == b, all_consumed=consumed == set(range(len(ledger.entries))),
                          entries=len(ledger.entries), consumed=len(consumed))))


if __name__ == '__main__':
    main(*sys.argv[1:3])
