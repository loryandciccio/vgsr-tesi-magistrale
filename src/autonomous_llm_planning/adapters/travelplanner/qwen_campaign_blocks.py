"""Offline partitioning and collection for manually started model-specific blocks."""
import json
from pathlib import Path
import random

from ...instrumented_planning import checksum
from ...rq0_v4_runner import write_exclusive
from . import final_test_campaign as campaign

VERSION = 'tp-qwen-three-blocks-v2'
MODEL_VERSION = 'tp-model-manual-blocks-v3'
SIZES = (103, 103, 102)
ROOT = Path(__file__).resolve().parents[4]


def build_plan(dataset, *, seed=42, sizes=SIZES, qualification=False, model='qwen', revision='v2'):
    digest, rows = campaign._read_csv(dataset)
    population = [i for i, row in enumerate(rows) if row['days'] == '3']
    if not sizes or any(type(size) is not int or size < 1 for size in sizes) or sum(sizes) != len(population):
        raise ValueError('blocks_must_partition_the_three_day_population')
    ordered = list(population)
    random.Random(seed).shuffle(ordered)
    manifests, entries = {}, []
    offset = 0
    for number, size in enumerate(sizes, 1):
        selected = ordered[offset:offset+size]
        frozen = campaign.freeze(dataset, count=size, seed=seed, include_r2=True,
                                 qualification=qualification, revision=revision, model=model, row_indices=selected,
                                 position_offset=offset)
        filename = f'block_{number}_{size}.json'
        digest_block = checksum(frozen)
        entries.append(dict(block=number, file=filename, count=size, position_offset=offset,
                            manifest_sha256=digest_block, max_calls=frozen['max_calls'],
                            max_output_reserved=frozen['max_output_reserved'],
                            run_directory=f'results/rq0/final_test/{digest_block}'))
        manifests[filename] = frozen
        offset += size
    first = next(iter(manifests.values()))
    plan = dict(version=MODEL_VERSION if revision == 'v3' else VERSION, dataset_sha256=digest, dataset_revision=first['dataset_revision'],
                seed=seed, rows=ordered, three_day_population=len(population), block_sizes=list(sizes),
                model=first['model'], concurrency=1, qualification=qualification,
                conditions=first['conditions'], repair_conditions=first['repair_conditions'], arms=first['arms'],
                blocks=entries, max_calls=sum(e['max_calls'] for e in entries),
                max_output_reserved=sum(e['max_output_reserved'] for e in entries),
                execution='one block per explicitly authorized invocation; later blocks start only on owner instruction',
                official='post-generation scoring; preserve original test indices',
                scientific_scope=first['evaluation_scope'])
    if revision == 'v3':
        plan.update(transport_policy=first['transport_policy'], thinking=first['thinking'],
                    max_transport_attempts=sum(m['max_transport_attempts'] for m in manifests.values()))
    return plan, manifests


def prepare(dataset, directory, *, seed=42, sizes=SIZES, qualification=False, model='qwen', revision='v2'):
    plan, manifests = build_plan(dataset, seed=seed, sizes=sizes, qualification=qualification, model=model, revision=revision)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    for filename, manifest in manifests.items():
        write_exclusive(directory/filename, manifest)
    write_exclusive(directory/'campaign.json', plan)
    return plan


def load_plan(directory):
    directory = Path(directory)
    plan = json.loads((directory/'campaign.json').read_text())
    if plan['version'] not in (VERSION, MODEL_VERSION) or not plan['blocks']:
        raise ValueError('invalid_block_plan')
    manifests, ordered = [], []
    for number, entry in enumerate(plan['blocks'], 1):
        expected_name = f"block_{number}_{entry['count']}.json"
        if entry['block'] != number or entry['file'] != expected_name:
            raise ValueError('invalid_block_identity')
        frozen = json.loads((directory/expected_name).read_text())
        if checksum(frozen) != entry['manifest_sha256']:
            raise ValueError('block_manifest_hash_mismatch')
        if (frozen['version'] != (campaign.RESILIENT_VERSION if plan['version'] == MODEL_VERSION else campaign.CORRECTED_VERSION) or len(frozen['rows']) != entry['count']
                or frozen.get('selection') != dict(kind='explicit_original_indices', position_offset=len(ordered))
                or entry['position_offset'] != len(ordered)):
            raise ValueError('invalid_block_partition')
        for key in ('dataset_sha256', 'dataset_revision', 'seed', 'model', 'concurrency', 'qualification',
                    'conditions', 'repair_conditions', 'arms'):
            if frozen[key] != plan[key]:
                raise ValueError('block_configuration_mismatch')
        if plan['version'] == MODEL_VERSION and (frozen['transport_policy'] != plan['transport_policy']
                or frozen['thinking'] != plan['thinking']):
            raise ValueError('block_transport_mismatch')
        if manifests and frozen['code_sha256'] != manifests[0]['code_sha256']:
            raise ValueError('block_source_mismatch')
        if (entry['max_calls'], entry['max_output_reserved']) != (frozen['max_calls'], frozen['max_output_reserved']):
            raise ValueError('block_budget_mismatch')
        if entry['run_directory'] != f"results/rq0/final_test/{entry['manifest_sha256']}":
            raise ValueError('invalid_block_run_directory')
        ordered.extend(frozen['rows'])
        manifests.append(frozen)
    if (ordered != plan['rows'] or len(set(ordered)) != len(ordered)
            or len(ordered) != plan['three_day_population']
            or plan['block_sizes'] != [entry['count'] for entry in plan['blocks']]
            or plan['max_calls'] != sum(m['max_calls'] for m in manifests)
            or plan['max_output_reserved'] != sum(m['max_output_reserved'] for m in manifests)):
        raise ValueError('incomplete_or_overlapping_partition')
    if plan['version'] == MODEL_VERSION and plan['max_transport_attempts'] != sum(
            m['max_transport_attempts'] for m in manifests):
        raise ValueError('block_transport_budget_mismatch')
    return plan, manifests


def collect(dataset, directory, *, run_root=None):
    """Read each child's summary; pending blocks stay visible and never dispatch."""
    plan, manifests = load_plan(directory)
    digest, rows = campaign._read_csv(dataset)
    population = {i for i, row in enumerate(rows) if row['days'] == '3'}
    if digest != plan['dataset_sha256'] or set(plan['rows']) != population:
        raise ValueError('block_dataset_mismatch')
    run_root = Path(run_root) if run_root is not None else ROOT/'results/rq0/final_test'
    episodes, receipts, seen = [], [], set()
    for entry, frozen in zip(plan['blocks'], manifests):
        path = run_root/entry['manifest_sha256']/'summary.json'
        if not path.exists():
            receipts.append(dict(block=entry['block'], status='pending', observed_queries=0))
            continue
        summary = json.loads(path.read_text())
        if (summary['manifest_sha256'] != entry['manifest_sha256']
                or summary['qualification'] != plan['qualification']
                or summary.get('official_feedback_used') is not False):
            raise ValueError('block_summary_binding_mismatch')
        observed = summary['episodes']
        indices = [episode['row'] for episode in observed]
        if len(set(indices)) != len(indices) or not set(indices).issubset(frozen['rows']) or seen.intersection(indices):
            raise ValueError('duplicate_or_foreign_block_episode')
        expected_prefix = frozen['rows'][:len(indices)]
        if indices != expected_prefix:
            raise ValueError('block_execution_order_mismatch')
        complete = len(indices) == len(frozen['rows']) and all(e['status'] == 'completed' for e in observed)
        receipts.append(dict(block=entry['block'], status='completed' if complete else 'partial',
                             observed_queries=len(indices), manifest_sha256=entry['manifest_sha256'],
                             summary_sha256=checksum(summary)))
        if 'transport_audit' in summary:
            receipts[-1]['transport_audit'] = summary['transport_audit']
        episodes.extend(observed)
        seen.update(indices)
    position = {row: index for index, row in enumerate(plan['rows'])}
    episodes.sort(key=lambda episode: position[episode['row']])
    return dict(kind='COLLECTED_BLOCKS', manifest_sha256=checksum(plan), qualification=plan['qualification'],
                episodes=episodes, blocks=receipts, official_feedback_used=False,
                analysis=campaign.operational_analysis(plan, episodes),
                missing_rows=[row for row in plan['rows'] if row not in seen])
