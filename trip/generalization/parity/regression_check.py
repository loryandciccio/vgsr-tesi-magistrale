"""Regression check after any change to the core: must stay identical. Offline, no model call.

    python3 parity/regression_check.py            (from generalization/)

1. NATURAL PLAN Trip onboarding check with the reference artifacts on the real file
   (1600 records): accepted, held-out counts identical to the saved run2 result.
2. TravelPlanner parity on the frozen Qwen block-1 run: identical construction states,
   compared and agreeing pairs (14077 of 14964) and confusion table.

Results are written to a temporary folder; the saved results are only read.
Exit status 0 iff both checks are identical.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))


def main():
    ok = True
    tmp = Path(tempfile.mkdtemp(prefix='gplan_regression_'))
    import natural_plan_onboarding_check as trip
    saved = json.loads((trip.OUT/'findings.json').read_text())
    trip.OUT = tmp/'trip'
    with contextlib.redirect_stdout(io.StringIO()):
        trip.main()
    new = json.loads((trip.OUT/'findings.json').read_text())
    for k in ('accepted', 'held_out'):
        same = json.dumps(saved[k], sort_keys=True) == json.dumps(new[k], sort_keys=True)
        ok &= same
        print(f'trip {k}:', 'identical' if same else f'DIFFERENT saved={saved[k]} new={new[k]}')
    import block1_parity as parity
    old = json.loads(next(parity.BASE.glob('spec-45bded6a03a3/findings.json')).read_text())
    parity.BASE = tmp/'parity'
    with contextlib.redirect_stdout(io.StringIO()):
        parity.main()
    new = json.loads(next(parity.BASE.glob('spec-*/findings.json')).read_text())
    keys = ('construction_states', 'compared_pairs', 'agreeing_pairs', 'confusion')
    same = all(old[k] == new[k] for k in keys)
    ok &= same
    print('travelplanner parity:', 'identical' if same else 'DIFFERENT',
          f"({new['agreeing_pairs']} of {new['compared_pairs']} pairs agree)")
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
