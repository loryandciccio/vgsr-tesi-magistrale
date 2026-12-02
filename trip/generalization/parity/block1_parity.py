"""Offline parity: generic spec-driven verifier vs the frozen campaign verifier, Qwen v3 block 1.

Reads every construction state (B0 and the five DAG conditions) of the frozen
run, translates its exported plan into cells, evaluates the TravelPlanner
public-rule spec with the generic interpreter and compares state by state with
the frozen findings, family by family. Writes only a new folder per spec version. No model
call, no Official Evaluator, no change to the run, sources or verifier.
"""
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
GEN = HERE.parent
ROOT = Path(os.environ.get('GPLAN_REPO_ROOT') or GEN.parent)  # data/results outside a worktree
sys.path.insert(0, str(GEN))
sys.path.insert(0, str(HERE))

from domains.travelplanner_public import SPEC  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import verify  # noqa: E402
import tp_io  # noqa: E402

BASE = ROOT/'results/rq0/qwen_v3_block1_generic_verifier_parity_20261119'
# Frozen block-1 run (read as data: its files are hashed and read, none of its code is run).
RUN = ROOT/'results/rq0/final_test/6cad1012b50b0b97ef5bbe19eee5a6c880f4440973711180fc20f248293627db'
RAW_HASHES = RUN.parent/(RUN.name+'-supervision')/'offline-analysis'/'raw-artifact-sha256.json'
GLOBAL_FAMILIES = ('diverse_restaurants', 'diverse_attractions', 'transport_modes', 'budget')


def frozen_states(findings):
    """Frozen findings -> {(family, day or None): state}; lodging groups expanded to their nights."""
    out = {}
    for f in findings:
        i, parts = f['id'], f['id'].split(':')
        if i in GLOBAL_FAMILIES:
            out[(i, None)] = f['state']
        elif parts[0] in ('transport', 'activity') and len(parts) == 2:
            out[(parts[0], int(parts[1]))] = f['state']
        elif parts[0] == 'meal':
            out[(f'meal_{parts[2]}', int(parts[1]))] = f['state']
        elif parts[0] == 'lodging_identity':
            for s in f['scope']:
                out[('lodging', int(s.split(':')[1]))] = f['state']
        elif parts[0] in ('minimum_stay', 'present_transport', 'present_attraction', 'present_meals',
                          'present_accommodation'):
            out[(parts[0], int(parts[1]))] = f['state']
    return out


def generic_states(spec, cats, reqs, plan):
    out, detail = {}, {}
    for f in verify(spec, cats, reqs, plan):
        if f.cid.startswith('_'):  # implicit core constraints have no counterpart in the frozen verifier
            continue
        day = dict(f.binding).get('d')
        out[(f.cid, day)] = f.state
        detail[(f.cid, day)] = sorted(f.scope)
    return out, detail


def compare(spec, episode, folder, condition, branch):
    plan_days = branch['export']['plan']
    request = json.loads((folder/'segments/request.json').read_text())
    specification = request['body']['inputs']['specification']['value']
    cats = tp_io.catalogs(request['body']['external']['reference_information'])
    reqs = tp_io.requirements(specification)
    if len(plan_days) != reqs['days']:
        return None
    plan = tp_io.cells(plan_days)
    frozen = frozen_states(branch['verification']['findings'])
    generic, scope = generic_states(spec, cats, reqs, plan)
    rows = []
    for k in sorted(set(frozen) | set(generic), key=lambda x: (x[0], x[1] or 0)):
        fam, day = k
        cells_ = {c: plan.get(c) for c in scope.get(k, [])} if fam not in GLOBAL_FAMILIES else None
        rows.append(dict(row=episode['row'], condition=condition, family=fam, day=day,
                         frozen=frozen.get(k, 'ABSENT'), generic=generic.get(k, 'NOT_APPLICABLE'),
                         cells=cells_, raw=(plan_days[day-1] if day else None)))
    return rows


def verify_inputs():
    """The run is intact: every recorded code and raw-artifact hash still matches (bytes only)."""
    manifest = json.loads((RUN/'manifest.json').read_text())
    for rel, digest in manifest['code_sha256'].items():
        assert hashlib.sha256((ROOT/rel).read_bytes()).hexdigest() == digest, rel
    inventory = json.loads(RAW_HASHES.read_text())
    for rel, digest in inventory.items():
        assert hashlib.sha256((RUN/rel).read_bytes()).hexdigest() == digest, rel
    return manifest, len(manifest['code_sha256']), len(inventory)


def main():
    manifest, n_code, n_raw = verify_inputs()
    spec = Spec.from_dict(SPEC)
    summary = json.loads((RUN/'summary.json').read_text())
    rows, states, skipped = [], 0, Counter()
    for episode in summary['episodes']:
        folder = RUN/f"{episode['row']:04}"
        for condition, branch in episode['construction'].items():
            if not branch.get('verification') or not (branch.get('export') or {}).get('plan'):
                skipped['no_verified_export'] += 1
                continue
            out = compare(spec, episode, folder, condition, branch)
            if out is None:
                skipped['day_count_mismatch'] += 1
                continue
            states += 1
            rows.extend(out)
    confusion = defaultdict(Counter)
    for r in rows:
        confusion[r['family']][f"{r['frozen']}->{r['generic']}"] += 1
    by_condition = defaultdict(Counter)
    for r in rows:
        by_condition[r['condition']]['agree' if r['frozen'] == r['generic'] else 'disagree'] += 1
    disagreements = [r for r in rows if r['frozen'] != r['generic']]
    result = dict(manifest_sha256=RUN.name, model=manifest['model'], code_hashes_verified=n_code,
                  raw_artifact_hashes_verified=n_raw, construction_states=states, skipped=dict(skipped),
                  compared_pairs=len(rows), agreeing_pairs=len(rows)-len(disagreements),
                  confusion={k: dict(v.most_common()) for k, v in sorted(confusion.items())},
                  by_condition={k: dict(v) for k, v in sorted(by_condition.items())},
                  disagreements=disagreements,
                  limits=['Plan-level families only: interpretation, requirements, occupancy, timing and route '
                          'contracts are out of scope.',
                          'Table, flight and road parsing use a clone of the frozen parsers (format layer, identical '
                          'on all 1225 TravelPlanner references), so they are not independently tested.',
                          'Agreement is not correctness: both verifiers can share a convention that the Official '
                          'Evaluator does not.'],
                  changes='Only new files in a new folder; frozen run, sources, scores and exports untouched.')
    spec_sha = hashlib.sha256(json.dumps(SPEC, sort_keys=True).encode()).hexdigest()
    out = BASE/f'spec-{spec_sha[:12]}'  # one folder per spec version; never overwritten
    out.mkdir(parents=True, exist_ok=False)
    result['spec_sha256'] = spec_sha
    with (out/'findings.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1, default=str)
        stream.write('\n')
    print(json.dumps({k: result[k] for k in ('construction_states', 'skipped', 'compared_pairs', 'agreeing_pairs',
                                             'confusion', 'by_condition')}, indent=1))


if __name__ == '__main__':
    main()
