"""Offline v1.4 re-export of the sealed real v1.3 plan. No model calls, no v1.3 writes."""
import argparse
import json
from pathlib import Path

from autonomous_llm_planning import rq0_v14_export as exporter


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preparation', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    record = exporter.reexport_sealed_v13(args.output_dir, args.preparation)
    print(json.dumps(dict(version=record['version'], model_calls=0,
                          transformations=[t['op'] for t in record['transformations']])))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
