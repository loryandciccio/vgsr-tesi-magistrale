"""GLM scoped block 6, remaining 35 rows after the timeout stop of relaunch 160ccb47; same policy, row 420 regenerated anew."""
import argparse
from dataclasses import asdict
import fcntl
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import final_test_campaign as common
from autonomous_llm_planning.adapters.travelplanner import qwen_campaign_blocks as blocks
from autonomous_llm_planning.adapters.travelplanner.final_test_campaign import (
    CONDITIONS, REPAIR_CONDITIONS, WALLET, OUTPUT_WALLET, CHECKPOINTS,
    _call, _usage, _candidate, _whole_plan, _repair_checkpoints, _changed_fields, _rotated,
    operational_analysis, whole_plan_request, verify_whole_plan, outcome, checksum,
    interpretation_llm, transport, write_exclusive, restore_registry, load_instance,
)
from autonomous_llm_planning.core.repair_v34 import ProgressRepairEngine
from autonomous_llm_planning.core.repair_v32 import _RepairRequests
from autonomous_llm_planning.core.repair_v33 import _DeterministicRepairs
from autonomous_llm_planning.adapters.travelplanner.cohort_v21 import _systemic as shared_systemic

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'tp-glm308-scoped-block6-remaining35-long-deadlines-v1'
RUN_ROOT = ROOT/'results/rq0/glm308_scoped_resilient_v1_seed42'


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT/'scripts'/(name+'.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load_script('glm_scoped_campaign')
long_transport = load_script('glm_scoped_resilient_transport')
CampaignTransport = long_transport.CampaignTransport
scope = base.scope
_engine = base._engine
_systemic = base._systemic
ScopedRepairEngine = base.ScopedRepairEngine


COMPLETED = 16
OFFSET = 257
CONSUMED = ('f0f0d9da71788a92b1e32ca65d479d4780aabe08a5173e5a9d077cf7d6039ed1',
            '160ccb471272719af177e872d1d8f7ea744d85fb0e1ca740c9ffd9e04b209860')


def _remaining(dataset, *, count, seed, include_r2, row_indices, position_offset):
    reference = scope.read(ROOT/'protocols/glm308_scoped_v1_seed42/block_6_51.json')
    remaining = reference['rows'][COMPLETED:]
    if (row_indices != remaining or count != len(remaining) or seed != 42 or not include_r2
            or position_offset != OFFSET+COMPLETED):
        raise ValueError('only_block_6_remaining_35_authorized_for_this_revision')
    full = base.freeze(dataset, count=len(reference['rows']), seed=42, include_r2=True,
        row_indices=reference['rows'], position_offset=OFFSET)
    if full != reference:
        raise ValueError('only_block_6_remaining_35_authorized_for_this_revision')
    scaled = {}
    for name in ('max_calls', 'max_transport_attempts', 'max_output_reserved'):
        per_row, rest = divmod(full[name], len(reference['rows']))
        if rest:
            raise ValueError('nonlinear_block_maximum')
        scaled[name] = per_row*len(remaining)
    original = dict(full, rows=remaining, **scaled,
        selection=dict(full['selection'], position_offset=OFFSET+COMPLETED))
    return original, reference


def freeze(dataset, *, count, seed, include_r2=True, qualification=False,
           row_indices=None, position_offset=0):
    if qualification:
        original = base.freeze(dataset, count=count, seed=seed, include_r2=include_r2,
            qualification=qualification, row_indices=row_indices, position_offset=position_offset)
        reference = original
    else:
        original, reference = _remaining(dataset, count=count, seed=seed, include_r2=include_r2,
            row_indices=row_indices, position_offset=position_offset)
    frozen = dict(original, code_sha256=dict(original['code_sha256']), version=VERSION,
        previous_scoped_manifest_sha256=checksum(reference),
        transport_policy=long_transport.POLICY,
        transport_change='longer deadlines and pre-send backoff only; same one attested retry, same generation budgets')
    if not qualification:
        frozen['continuation'] = dict(consumed_manifest_sha256=list(CONSUMED),
            completed_rows_in=CONSUMED[1], completed_rows=reference['rows'][:COMPLETED],
            stopped_row=reference['rows'][COMPLETED],
            reuse='none; the stopped row and all later rows are generated anew from extraction',
            maxima='per-row maxima of the block 6 freeze times the remaining rows')
    for name in ('glm_scoped_block6_remaining_resilient.py', 'glm_scoped_resilient_transport.py'):
        frozen['code_sha256']['scripts/'+name] = hashlib.sha256((ROOT/'scripts'/name).read_bytes()).hexdigest()
    return frozen


class ScopedProfile(base.ScopedProfile):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.protocol_prefix = VERSION+'-'+self.protocol_prefix

    def code_hashes(self):
        hashes = super().code_hashes()
        for name in ('glm_scoped_block6_remaining_resilient.py', 'glm_scoped_resilient_transport.py'):
            hashes['scripts/'+name] = hashlib.sha256((ROOT/'scripts'/name).read_bytes()).hexdigest()
        return hashes


def run(frozen, dataset, root, authorization, *, exchange=None, log=print):
    qualification = frozen['qualification']
    selection = frozen.get('selection', {})
    expected = freeze(dataset, count=len(frozen['rows']), seed=frozen['seed'],
                      include_r2='R2' in frozen['arms'], qualification=qualification,
                      row_indices=frozen['rows'] if selection else None,
                      position_offset=selection.get('position_offset', 0))
    revision, model = 'v3', 'glm'
    if frozen != expected or authorization != checksum(frozen) or qualification != (exchange is not None):
        raise ValueError('campaign_authorization_or_manifest_drift')
    root = Path(root)
    runtime = CampaignTransport(model, root/'transport-attempts', authorization, attempt=exchange)
    exchange = runtime.exchange
    seconds = runtime.REQUEST_SECONDS if runtime else transport.REQUEST_SECONDS
    fixed_root = RUN_ROOT/authorization
    if not qualification and root.resolve() != fixed_root.resolve():
        raise ValueError('live_root_must_be_bound_to_manifest')
    root.mkdir(parents=True, exist_ok=False)
    write_exclusive(root/'manifest.json', frozen)
    results = []
    profile_class = ScopedProfile
    if runtime is not None:
        profile_class = partial(profile_class, runtime=runtime)
    repair_engine_class = ScopedRepairEngine
    try:
        for index, row in enumerate(frozen['rows']):
            index += selection.get('position_offset', 0)
            case = root/f'{row:04}'
            case.mkdir()
            instance = load_instance(dataset, split='test', row_index=row, expected_sha256=frozen['dataset_sha256'])
            result = dict(row=row, status='running', construction={}, repair={}, shared_cost={})
            results.append(result)
            request = interpretation_llm.request_for(instance.query, model)
            response = _call(case/'interpretation', request, authorization, exchange, seconds)
            result['shared_cost']['interpretation'] = _usage(response)
            seed_profile = seed_prepared = None
            try:
                seed_profile = profile_class(instance, 'D-chain', request, response, root, qualification=qualification)
                prepared = seed_profile.prepare()
                seed_prepared = prepared
                _, _, interpretation = seed_profile._interpreted()
                result['interpretation'] = interpretation
                engine = _engine(seed_profile)
                registry = restore_registry(prepared['ancestors'])
                node = next(n for n in engine.graph(registry, False) if n.kind == 'segments')
                segment_request = engine.request_for(node, registry, prepared['public'])
                segment_response = _call(case/'segments', segment_request, authorization, exchange, seconds)
                result['shared_cost']['segments'] = _usage(segment_response)
                seed_profile.validate_output(node, segment_response, registry, prepared['public'])
                segment = segment_request, segment_response
            except ValueError as error:
                segment = None
                result['prefix_error'] = str(error)
                if revision in ('v2', 'v3'):
                    result['prefix_classification'] = ('incompatible_user_and_benchmark_requirements' if
                        'explicit_terminal_conflicts_with_benchmark_closed_loop' in str(error) else
                        'invalid_or_unsupported_interpretation')
            for condition in _rotated(CONDITIONS, index):
                if condition == 'B0':
                    raw = _call(case/'B0', whole_plan_request(instance, model=model), authorization, exchange, seconds)
                    try:
                        parsed, export, edits = _candidate(instance, raw, model)
                        baseline = dict(status='completed', export=export, transformations=edits)
                        if seed_prepared is not None:
                            try:
                                report = verify_whole_plan(seed_profile, seed_prepared, parsed)
                                baseline.update(verification=report,
                                                outcome=outcome(report, seed_profile.unknown_by_construction))
                            except ValueError as error:
                                baseline.update(outcome='FAIL', verification_error=str(error))
                        result['construction']['B0'] = baseline
                    except ValueError as error:
                        result['construction']['B0'] = dict(status='not_delivered', error=str(error))
                    result['construction']['B0']['usage'] = _usage(raw)
                    continue
                if segment is None:
                    result['construction'][condition] = dict(status='not_delivered', error=result['prefix_error'])
                    continue
                profile = profile_class(instance, condition, request, response, root, segment=segment,
                                          qualification=qualification)
                engine = _engine(profile)
                prepared = profile.prepare()
                phase_a = engine.build_protocol(prepared, qualification=qualification)
                options = dict(exchange=exchange if qualification else None, accept_unverified_limits=True)
                a = engine.run(case/condition/'construction'/'A', prepared, phase_a, authorization=checksum(phase_a), **options)
                if _systemic(a):
                    raise transport.HTTPSAttemptError(a['error'])
                if a['status'] != 'completed':
                    result['construction'][condition] = dict(status='not_delivered', phase='A', error=a['error'])
                    continue
                phase_b = engine.build_protocol(prepared, 'B', parent=a, qualification=qualification)
                s0 = engine.run(case/condition/'construction'/'B', prepared, phase_b, parent=a,
                                authorization=checksum(phase_b), **options)
                result['construction'][condition] = dict(status=s0['status'], error=s0['error'], export=s0['export'],
                                                          metrics=s0['cumulative_metrics'], verification=s0['verification'])
                if _systemic(s0):
                    raise transport.HTTPSAttemptError(s0['error'])
                if s0['status'] != 'completed' or condition not in REPAIR_CONDITIONS:
                    if s0['status'] == 'completed':
                        result['construction'][condition]['outcome'] = outcome(
                            s0['verification'], profile.unknown_by_construction)
                    continue
                initial_outcome = outcome(s0['verification'], profile.unknown_by_construction)
                result['construction'][condition]['outcome'] = initial_outcome
                if initial_outcome == 'RECOVERED':
                    continue
                result['repair'][condition] = {}
                for arm in _rotated(tuple(frozen['arms']), index):
                    path = case/condition/'repair'/arm
                    if arm == 'global':
                        branch = _whole_plan(path, instance, profile, prepared, s0, authorization, exchange)
                    else:
                        arm_profile = profile if arm != 'R2' else profile_class(
                            instance, condition, request, response, root, segment=segment, qualification=qualification, r2=True)
                        repair_engine = repair_engine_class(arm_profile, runtime)
                        protocol = repair_engine.build_protocol(prepared, s0, 'R4' if arm == 'R2' else arm,
                                                                qualification=qualification, wallet_calls=WALLET)
                        path = Path(arm_profile.repair_root_relative)/protocol['arm'] if not qualification else path
                        repaired = repair_engine.run(prepared, protocol, s0, directory=path if qualification else None,
                                                     exchange=exchange if qualification else None,
                                                     authorization=checksum(protocol))
                        branch = dict(status=repaired['status'], error=repaired['error'], export=repaired['export'],
                                      outcome=repaired['outcome'], verification=repaired['verification'],
                                      metrics=repaired['metrics'], trace=repaired['trace'], rounds=repaired['rounds'],
                                      checkpoints=_repair_checkpoints(profile, s0, repaired) if repaired['status']=='completed' else {})
                        if _systemic(repaired):
                            raise transport.HTTPSAttemptError(repaired['error'])
                    branch['s0_sha256'] = checksum(s0)
                    branch['changed_plan_fields'] = _changed_fields(s0['export'], branch['export'])
                    result['repair'][condition][arm] = branch
            result['status'] = 'completed'
            write_exclusive(case/'summary.json', result)
            log(dict(row=row, status='completed'))
    except transport.HTTPSAttemptError as error:
        results[-1].update(status='stopped', systemic_error=error.kind)
    summary = dict(manifest_sha256=authorization, qualification=qualification, episodes=results,
                   analysis=operational_analysis(frozen, results),
                   official_feedback_used=False)
    if runtime is not None:
        summary['transport_audit'] = runtime.audit_summary()
    write_exclusive(root/'summary.json', summary)
    return summary



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    prep = sub.add_parser('prepare')
    prep.add_argument('--dataset', type=Path, required=True)
    prep.add_argument('--output', type=Path, required=True)
    live = sub.add_parser('run')
    live.add_argument('--dataset', type=Path, required=True)
    live.add_argument('--manifest', type=Path, required=True)
    live.add_argument('--authorize-manifest-sha256', required=True)
    live.add_argument('--accept-unverified-limits', action='store_true')
    args = parser.parse_args()
    if args.command == 'prepare':
        original = scope.read(ROOT/'protocols/glm308_scoped_v1_seed42/block_6_51.json')
        rows = original['rows'][COMPLETED:]
        frozen = freeze(args.dataset, count=len(rows), seed=42, row_indices=rows, position_offset=OFFSET+COMPLETED)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_exclusive(args.output, frozen)
        print(json.dumps(dict(manifest_sha256=checksum(frozen), max_calls=frozen['max_calls'],
            max_transport_attempts=frozen['max_transport_attempts'], max_output_reserved=frozen['max_output_reserved'])))
        return 0
    if not args.accept_unverified_limits:
        raise ValueError('explicit_acceptance_of_unverified_service_limits_required')
    frozen = scope.read(args.manifest)
    lock_directory = ROOT/'results/rq0/final_test'
    lock_directory.mkdir(parents=True, exist_ok=True)
    with (lock_directory/'lab-glm53-fast.lock').open('a') as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = run(frozen, args.dataset, RUN_ROOT/args.authorize_manifest_sha256,
                     args.authorize_manifest_sha256,
                     log=lambda record: print(json.dumps(record), flush=True))
    return 0 if result['analysis']['complete'] else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'GLM scoped resilient stopped ({type(error).__name__}); preserve ledger, do not relaunch.')
        raise SystemExit(2)
