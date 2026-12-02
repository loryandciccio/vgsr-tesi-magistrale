"""Score the four-call GLM pilot offline and retain per-query verdicts."""
import argparse
import contextlib
import importlib
import json
from math import comb
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

import evaluate_cohort_v30 as v30
import evaluate_travelplanner_subset as previous

ARMS = ('R4', 'R5')
DATASET = Path(__file__).resolve().parents[1] / 'data/travelplanner/train.csv'


def analyse(scores):
    rows = sorted({row for row, arm in scores})
    pairs = [(bool(scores[row, 'R4']['full_pass']), bool(scores[row, 'R5']['full_pass'])) for row in rows]
    wins = pairs.count((False, True))
    losses = pairs.count((True, False))
    discordant = wins + losses
    p = min(1., 2 * sum(comb(discordant, i) for i in range(min(wins, losses) + 1)) / 2**discordant)
    return dict(queries=len(rows), full_pass={arm: sum(pair[i] for pair in pairs) for i, arm in enumerate(ARMS)},
                r5_wins=wins, r5_losses=losses, ties=len(rows)-discordant,
                difference=(wins-losses)/len(rows), exact_two_sided_p_descriptive=p)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('collection', 'runtime', 'environment-manifest', 'output-dir'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    environment = json.loads(args.environment_manifest.read_text())
    sources = {str(p.resolve()): previous.digest(p) for p in (args.collection, DATASET)}
    data = json.loads(args.collection.read_text())
    if (data['version'] != 'tp-phase-b-glm-budget4-v1' or data['official_feedback_allowed_for_repair'] is not False
            or previous.digest(DATASET) != previous.TRAIN_SHA256):
        raise ValueError('scoring_input_mismatch')
    episodes = {(e['row'], e['arm']): e for e in data['episodes']}
    rows = {row for row, _ in episodes}
    if len(rows) != 14 or len(data['episodes']) != len(episodes) or set(episodes) != {(r,a) for r in rows for a in ARMS}:
        raise ValueError('incomplete_episode_inventory')
    previous.verify_environment(environment, runtime)
    output = args.output_dir.resolve()
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    os.environ.update(GRADIO_ANALYTICS_ENABLED='False', HF_HUB_OFFLINE='1', HF_DATASETS_OFFLINE='1')
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(runtime/'evaluation'), str(runtime)]
    initial = Path.cwd()
    try:
        with contextlib.ExitStack() as stack:
            log = stack.enter_context((output/'evaluator-log.txt').open('x'))
            stack.enter_context(contextlib.redirect_stdout(log))
            stack.enter_context(contextlib.redirect_stderr(log))
            for owner, attribute in ((socket.socket, 'connect'), (socket.socket, 'connect_ex'),
                                     (socket, 'getaddrinfo'), (socket, 'create_connection')):
                stack.enter_context(patch.object(owner, attribute, side_effect=RuntimeError('Offline scoring')))
            cs = importlib.import_module('commonsense_constraint')
            hard = importlib.import_module('hard_constraint')

            def score(row, export):
                return previous.evaluate_case(v30.case_for(DATASET, row, export), cs.evaluation, hard.evaluation)

            scores = {(r,a): score(r, e['export'] if e['status'] == 'completed' else None)
                      for (r,a),e in sorted(episodes.items())}
            initials = {r: score(r, episodes[r,'R4']['s0_export']) for r in sorted(rows)}
    finally:
        os.chdir(initial)
    previous.verify_environment(environment, runtime)
    if sources != {p: previous.digest(p) for p in sources}:
        raise ValueError('scoring_source_changed')
    result = analyse(scores)
    previous.write_json(output/'official-glm-score.json', dict(
        scope='Exploratory train robustness, never repair feedback', upstream_commit=previous.UPSTREAM_COMMIT,
        manifest_sha256=data['manifest_sha256'], sources=sources, official_feedback_allowed_for_repair=False,
        final={f'{r}|{a}': s for (r,a),s in scores.items()}, initial=initials, analysis=result))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
