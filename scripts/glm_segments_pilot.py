"""Isolated GLM-only train pilot. Preparation is offline; run needs a new grant."""
import argparse
import copy
import fcntl
import hashlib
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner.campaign_transport_v3 import (
    CampaignTransport, POLICY, retarget,
)
from autonomous_llm_planning.adapters.travelplanner.cohort_profile import TravelPlannerCohort
from autonomous_llm_planning.core.engine import Engine
from autonomous_llm_planning.instrumented_planning import checksum
from autonomous_llm_planning.rq0_v4_contracts import Node, restore_registry, strict_json
from autonomous_llm_planning.rq0_v4_runner import write_exclusive
from autonomous_llm_planning.rq0_v6_https import HTTPSAttemptError
from autonomous_llm_planning.travelplanner import TRAIN_SHA256
from autonomous_llm_planning import rq0_v13

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'glm-segments-train-scope-pilot-v1'
ROWS = (0, 1, 2, 3, 4)
ARMS = ('original', 'scoped')
RULE = ("Day bundles must set status='unknown' and include "
        "'temporal_feasibility_unverified' in unknowns, because public tables lack "
        "complete opening times and durations. ")
SCOPED_RULE = (
    "This node is segments, not a day bundle. Validate only the requested "
    "day indices, dates, origins, destinations, continuity and city order. "
    "Do not assess transport schedules, opening hours or activity durations here. "
    "If all required route fields are supported by the supplied inputs, use "
    "status='complete' and unknowns=[]. If a required route field cannot be "
    "supported, retain status='unknown' and state the actual missing route information. "
    "Do not use temporal_feasibility_unverified merely because activity opening "
    "hours or durations are absent; they are outside this node's scope. "
)


def read(path):
    return json.loads(Path(path).read_text())


def scoped(request):
    """Copy one GLM segments request; only the system instruction changes."""
    if request['payload']['model'] != 'lab-glm53-fast' or request['body']['node']['kind'] != 'segments':
        raise ValueError('glm_segments_only')
    result = copy.deepcopy(request)
    text = result['payload']['messages'][0]['content']
    if text.count(RULE) != 1:
        raise ValueError('original_rule_drift')
    result['payload']['messages'][0]['content'] = text.replace(RULE, SCOPED_RULE, 1)
    return result


def requests_for(row):
    profile = TravelPlannerCohort(row)
    prepared = profile.prepare()
    registry = restore_registry(prepared['ancestors'])
    node = next(n for n in profile.nodes(profile.specification(registry)) if n.kind == 'segments')
    original = retarget(Engine(profile).request_for(node, registry, prepared['public']), 'glm')
    return {'original': original, 'scoped': scoped(original)}


def freeze():
    """Fixed train rows, deterministic prefix, no model call or test-row reuse."""
    reference = read(ROOT/'protocols/qwen308_v3_seed42/block_1_103.json')
    sources = dict(reference['code_sha256'])
    sources['scripts/glm_segments_pilot.py'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if any(hashlib.sha256((ROOT/p).read_bytes()).hexdigest() != h for p, h in sources.items()):
        raise ValueError('frozen_shared_source_drift')
    dataset = ROOT/'data/travelplanner/train.csv'
    if hashlib.sha256(dataset.read_bytes()).hexdigest() != TRAIN_SHA256:
        raise ValueError('pinned_train_dataset_required')
    cases = []
    for position, row in enumerate(ROWS):
        pair = requests_for(row)
        order = list(ARMS if position % 2 == 0 else reversed(ARMS))
        cases.append(dict(row=row, order=order,
                          request_sha256={k: checksum(v) for k, v in pair.items()}))
    return dict(version=VERSION, status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
        model='lab-glm53-fast', thinking='default', temperature=0, concurrency=1,
        split='train', rows=list(ROWS), dataset_sha256=TRAIN_SHA256, code_sha256=sources,
        cases=cases, max_calls=10, max_transport_attempts=20, max_output_reserved=10240,
        transport_policy=POLICY, stop='first transport error or interruption; no resume',
        intervention='system instruction scope only; same parents, schema, cap and validator',
        prefix='existing deterministic train interpreter, shared frozen input per pair; no LLM extraction',
        endpoint='unchanged segments schema/route validation plus complete-with-no-unknowns gate',
        limits=['Five paired train cases, one generation per arm; descriptive diagnostic only.',
                'Does not qualify extraction, full DAG construction, repair or official scores.',
                'No thinking toggle; no causal conclusion about reasoning mode.',
                'Scope clarification is a prompt package, not an ablation of one word.'],
        qwen_isolation='no shared source edits or monkeypatching; existing per-model GLM lock')


def assess(request, response):
    """Original validators and strict original gate; no envelope normalization."""
    if response['model'] != 'lab-glm53-fast' or response['finish_reason'] != 'stop':
        raise ValueError('model_or_incomplete_response')
    if response.get('output_tokens') is not None and response['output_tokens'] > 1024:
        raise ValueError('output_reservation_exceeded')
    body = request['body']
    nd = body['node']
    node = Node(**dict(nd, parents=tuple(nd['parents']), external=tuple(nd['external'])))
    value = strict_json(response['content'])
    inputs = {k: v['value'] for k, v in body['inputs'].items()}
    rq0_v13.dag.validate(node, value, 1, inputs)
    return dict(structural='PASS', accepted=value['status'] == 'complete' and not value['unknowns'],
                status=value['status'], unknowns=value['unknowns'])


def execute(manifest, directory, runtime):
    """Independent loop: any transport error, including interrupted, stops here."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    write_exclusive(directory/'manifest.json', manifest)
    records, stopped = [], None
    try:
        for case in manifest['cases']:
            pair = requests_for(case['row'])
            for arm in case['order']:
                request = pair[arm]
                if checksum(request) != case['request_sha256'][arm]:
                    raise ValueError('frozen_request_drift')
                write_exclusive(directory/f"{case['row']:04}-{arm}-request.json", request)
                response = runtime.exchange(request, runtime.REQUEST_SECONDS)
                write_exclusive(directory/f"{case['row']:04}-{arm}-response.json", response)
                try:
                    result = assess(request, response)
                except ValueError as error:
                    result = dict(structural='FAIL', accepted=False, error=str(error))
                record = dict(row=case['row'], arm=arm, request_sha256=checksum(request), result=result)
                records.append(record)
                write_exclusive(directory/f"{case['row']:04}-{arm}.json", record)
    except HTTPSAttemptError as error:
        stopped = dict(kind=error.kind, uncertain=error.uncertain)
    except KeyboardInterrupt:
        stopped = dict(kind='interrupted', uncertain=True)
    summary = dict(manifest_sha256=checksum(manifest), complete=stopped is None and len(records) == 10,
                   records=records, stopped=stopped, transport_audit=runtime.audit_summary(),
                   official_feedback_used=False)
    write_exclusive(directory/'summary.json', summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    prep = sub.add_parser('prepare')
    prep.add_argument('--output', type=Path, required=True)
    run = sub.add_parser('run')
    run.add_argument('--manifest', type=Path, required=True)
    run.add_argument('--authorize-manifest-sha256', required=True)
    run.add_argument('--accept-unverified-limits', action='store_true')
    args = parser.parse_args()
    expected = freeze()
    if args.command == 'prepare':
        write_exclusive(args.output, expected)
        print(json.dumps(dict(manifest_sha256=checksum(expected), rows=list(ROWS),
                              max_calls=10, max_transport_attempts=20, max_output_reserved=10240)))
        return 0
    manifest = read(args.manifest)
    if (not args.accept_unverified_limits or manifest != expected
            or checksum(manifest) != args.authorize_manifest_sha256):
        raise ValueError('separate_owner_grant_and_unchanged_manifest_required')
    lock_directory = ROOT/'results/rq0/final_test'
    lock_directory.mkdir(parents=True, exist_ok=True)
    with (lock_directory/'lab-glm53-fast.lock').open('a') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        root = ROOT/'results/rq0/glm_segments_pilot'/checksum(manifest)
        runtime = CampaignTransport('glm', root/'transport-attempts', checksum(manifest))
        result = execute(manifest, root, runtime)
    return 0 if result['complete'] else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'GLM pilot stopped ({type(error).__name__}); preserve ledger, do not relaunch.')
        raise SystemExit(2)
