"""GLM-only full-matrix train qualification; shared Qwen sources stay frozen."""
import argparse
from dataclasses import asdict
import fcntl
from functools import partial
import hashlib
import importlib.util
import json
from pathlib import Path

from autonomous_llm_planning.adapters.travelplanner import final_test_campaign as common
from autonomous_llm_planning.adapters.travelplanner.final_test_campaign import (
    CONDITIONS, REPAIR_CONDITIONS, WALLET, OUTPUT_WALLET, CHECKPOINTS,
    _call, _usage, _candidate, _whole_plan, _repair_checkpoints, _changed_fields, _rotated,
    operational_analysis, whole_plan_request, verify_whole_plan, outcome, checksum,
    interpretation_llm, transport, write_exclusive, restore_registry,
)
from autonomous_llm_planning.adapters.travelplanner import cohort_profile
from autonomous_llm_planning.adapters.travelplanner.campaign_corrections_v2 import benchmark_spec
from autonomous_llm_planning.adapters.travelplanner.campaign_transport_v3 import CampaignTransport, RuntimeEngine
from autonomous_llm_planning.adapters.travelplanner.cohort_profile_v43_checked import TravelPlannerTaskGraphV43Checked
from autonomous_llm_planning.adapters.travelplanner.cohort_v21 import _systemic as shared_systemic
from autonomous_llm_planning.core.repair_v34 import ProgressRepairEngine
from autonomous_llm_planning.core.repair_v32 import _RepairRequests
from autonomous_llm_planning.core.repair_v33 import _DeterministicRepairs
from autonomous_llm_planning.core.engine import detached, structural
from autonomous_llm_planning.direct_plan import reference_tables
from autonomous_llm_planning.rq0_v7_interpreter import validate_specification
from autonomous_llm_planning.task_dag import Registry
from autonomous_llm_planning.adapters.travelplanner import decomposer_v40
from autonomous_llm_planning.ledger import Ledger
from autonomous_llm_planning.travelplanner import TRAIN_SHA256, load_instance

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'glm-train-full-matrix-scoped-segments-v1'
ROWS = (0, 1, 2, 3, 4, 15, 16, 17, 18, 30)
spec = importlib.util.spec_from_file_location('glm_segments_scope', ROOT/'scripts/glm_segments_pilot.py')
scope = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope)


class TrainTransport(CampaignTransport):
    REQUEST_SECONDS = 600

    def __init__(self, root, binding, max_calls, max_output_reserved, attempt=None):
        super().__init__('glm', root, binding, attempt=attempt)
        self.max_calls, self.max_output_reserved, self.reserved = max_calls, max_output_reserved, 0

    def settings(self):
        return dict(super().settings(), max_attempts=1, retry_delay_seconds=0, retry=False,
                    request_seconds=600, version='glm-train-single-attempt-transport-v1')

    def exchange(self, request, seconds):
        cap = request['payload']['max_tokens']
        if (self.calls >= self.max_calls or self.reserved+cap > self.max_output_reserved
                or request['payload'] != scope.retarget(request, 'glm')['payload']):
            raise transport.HTTPSAttemptError('authorized_budget_or_payload_guard')
        self.calls += 1
        self.reserved += cap
        directory = self.root/f'{self.calls:06}'
        directory.mkdir(parents=True, exist_ok=False)
        write_exclusive(directory/'request-binding.json', dict(request_sha256=checksum(request),
                                                             campaign_sha256=self.binding))
        with Ledger(directory/'attempt-1-ledger').claim(1, 'attempt-1', manifest_sha256=self.binding) as claim:
            claim.transition('sending', attempts=1, request_sha256=checksum(request), retry=False,
                             output_reserved=cap)
            try:
                response = self.attempt(request, min(seconds, 600))
            except transport.HTTPSAttemptError as error:
                evidence = error.evidence or {}
                not_sent = (evidence.get('transport_phase') == 'connect'
                    and evidence.get('http_request_attempted') is False and error.http_status is None
                    and error.kind not in ('tls', 'tls_configuration', 'interrupted'))
                failure = dict(kind=error.kind, uncertain=error.uncertain, evidence=evidence,
                    http_seconds=error.http_seconds, http_status=error.http_status,
                    attested_not_sent=not_sent, retry_scheduled=False)
                write_exclusive(directory/'attempt-1-failure.json', failure)
                claim.transition('uncertain' if error.uncertain and not not_sent else 'completed',
                                 status='error', failure_sha256=checksum(failure))
                raise
            write_exclusive(directory/'attempt-1-response.json', response)
            claim.transition('completed', status='success', response_sha256=checksum(response))
            return dict(response, transport_attempts=1, transport_retry_count=0,
                        transport_audit=str(directory), transport_failures=[])


class TrainEngine(RuntimeEngine):
    def request_for(self, node, *args, **kwargs):
        request = super().request_for(node, *args, **kwargs)
        return scope.scoped(request) if node.kind == 'segments' else request

    def build_protocol(self, *args, **kwargs):
        result = super().build_protocol(*args, **kwargs)
        result.update(thinking_requested='default', retry=False, max_attempts_per_node=1)
        return result


class TrainProfile(common.CorrectedCampaignProfile):
    version = VERSION

    def __init__(self, instance, condition, request, response, root, *, segment=None,
                 qualification=False, r2=False, runtime=None):
        if instance.split != 'train' or instance.source_sha256 != TRAIN_SHA256 or instance.days != 3:
            raise ValueError('pinned_three_day_train_instance_required')
        if runtime is None or runtime.model != 'glm':
            raise ValueError('isolated_glm_runtime_required')
        if request != interpretation_llm.request_for(instance.query, 'glm'):
            raise ValueError('interpretation_request_drift')
        if response['model'] != 'lab-glm53-fast' or response['finish_reason'] != 'stop':
            raise ValueError('invalid_interpretation_response')
        # Initialize topology only; bypass the test-only constructor without
        # relabelling a train instance as test or loading validation artifacts.
        TravelPlannerTaskGraphV43Checked.__init__(self, instance.row_index,
                                                 common.ablation.BASE.get(condition, condition))
        self.model_alias, self.model_id = 'glm', 'lab-glm53-fast'
        self.campaign_transport, self.label, self.segment = runtime, condition, segment
        self.qualification, self.r2 = qualification, r2
        self.dataset_sha256, self.public = TRAIN_SHA256, instance.planner_input()
        parsed, reason = benchmark_spec(instance.query, response['content'])
        reason = reason or cohort_profile.eligibility(parsed)
        if parsed['days'] != instance.days:
            reason = reason or 'interpretation_duration_conflicts_with_cohort'
        self._interpretation = (parsed, reason, dict(version=VERSION,
            request_sha256=checksum(request), response_sha256=checksum(response),
            corrections=parsed.get('interpretation_corrections', [])))
        self.live_root = Path(root)/f'{instance.row_index:04}'/condition/'construction'
        self.repair_root = Path(root)/f'{instance.row_index:04}'/condition/'repair'
        self.protocol_prefix = f'{VERSION}-glm-{condition}-train{instance.row_index}-'
        if r2:
            self.repair_root /= 'R2'
            self.protocol_prefix += 'r2-'
        self.live_root_relative, self.repair_root_relative = str(self.live_root), str(self.repair_root)

    def _interpreted(self):
        return self._interpretation

    def prepare(self, public=None):
        if public is not None and public != self.public:
            raise ValueError('bound_train_row_inputs_required')
        spec, reason, provenance = self._interpreted()
        validate_specification(spec)
        if reason:
            raise ValueError('ineligible_single_destination:'+reason)
        engine, registry = _engine(self), Registry(())
        graph = self.nodes(spec)
        structural(graph)
        for node in graph:
            if engine.is_generative(node):
                break
            value, external = self.deterministic(node, registry, self.public)
            registry = registry.append(engine.artifact(node, value, registry, external))
        if self.segment is not None:
            request, response = self.segment
            node = next(n for n in graph if n.kind == 'segments')
            if request != engine.request_for(node, registry, self.public):
                raise ValueError('shared_segment_request_drift')
            value = self.validate_output(node, response, registry, self.public)
            artifact = engine.artifact(node, value, registry, request['body']['external'],
                request=request, response=response, mode='QUALIFICATION' if self.qualification else 'LIVE')
            registry = registry.append(artifact)
        tables, issues = reference_tables(self.public['reference_information'])
        prepared = detached(dict(version=self.version, condition=self.label, mode='PREPARE', api_calls=0,
            base_commit=self.base_commit, dataset_sha256=TRAIN_SHA256, split='train', row_index=self.row_index,
            public=self.public, interpretation=provenance, ancestors=[asdict(a) for a in registry.history],
            reference_index=dict(version='public-reference-index-v1', source_sha256=checksum(self.public['reference_information']),
                                 tables=tables, issues=issues, usage='deterministic index; original references supplied unchanged'),
            code=self.code_hashes(), prompt=self.prompt, contracts={k:decomposer_v40.schema(k) for k in self.caps},
            caps=self.caps, transport=self.campaign_transport.settings()))
        return prepared

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), split='train', glm_train_variant=VERSION)

    def code_hashes(self):
        hashes = super().code_hashes()
        for filename in ('scripts/glm_train_full_campaign.py', 'scripts/glm_segments_pilot.py'):
            hashes[filename] = hashlib.sha256((ROOT/filename).read_bytes()).hexdigest()
        return hashes


def _engine(profile):
    return TrainEngine(profile, profile.campaign_transport)


class TrainRepairEngine(ProgressRepairEngine):
    def __init__(self, profile, runtime):
        super().__init__(profile, runtime)
        self.engine = _DeterministicRepairs(_RepairRequests(TrainEngine(profile, runtime), profile), profile)

    def build_protocol(self, *args, **kwargs):
        protocol = super().build_protocol(*args, **kwargs)
        protocol.update(thinking_requested='default', retry=False, max_attempts_per_call=1)
        return protocol


def _systemic(result):
    return shared_systemic(result) or (result['status'] == 'error' and (
        result['error'] in ('interrupted', 'interrupted_or_persistence', 'authorized_budget_or_payload_guard')
        or any(r.get('error') in ('interrupted', 'interrupted_or_persistence', 'authorized_budget_or_payload_guard')
               for r in result.get('records', []))))


def freeze(*, qualification=False, rows=ROWS):
    if not qualification and tuple(rows) != ROWS:
        raise ValueError('fixed_ten_train_rows_required')
    sources = dict(scope.read(ROOT/'protocols/glm_segments_scope_pilot_v1.json')['code_sha256'])
    sources['scripts/glm_train_full_campaign.py'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if any(hashlib.sha256((ROOT/p).read_bytes()).hexdigest() != h for p, h in sources.items()):
        raise ValueError('frozen_source_drift')
    digest, dataset_rows = common._read_csv(ROOT/'data/travelplanner/train.csv')
    if digest != TRAIN_SHA256:
        raise ValueError('pinned_train_dataset_required')
    for row in rows:
        scope.requests_for(row)  # offline compatibility, never a model call
    arms = list(common.REPAIR_ARMS)+['R2']
    count = len(rows)
    return dict(version=VERSION, qualification=qualification, split='train', rows=list(rows),
        dataset_sha256=TRAIN_SHA256, dataset_rows=len(dataset_rows), model='lab-glm53-fast',
        temperature=0, thinking='default', concurrency=1, retry=False, seed=42,
        code_sha256=sources, conditions=list(CONDITIONS), repair_conditions=list(REPAIR_CONDITIONS),
        arms=arms, checkpoints=list(CHECKPOINTS), repair_wallet_calls=WALLET, output_wallet=OUTPUT_WALLET,
        max_calls=count*(common.CONSTRUCTION_CALLS+2*(4*WALLET+OUTPUT_WALLET//common.DIRECT_CAP)),
        max_output_reserved=count*(common.CONSTRUCTION_OUTPUT+2*len(arms)*OUTPUT_WALLET),
        max_transport_attempts=count*143, direct_cap=common.DIRECT_CAP,
        transport_policy=dict(connect_seconds=120, read_seconds=480, attempt_seconds=600, max_attempts=1),
        corrections=common.CORRECTIONS, prompt_intervention='GLM segments scope only; same frozen pilot wording',
        primary='Train end-to-end qualification; paired operational repair contrasts descriptive only',
        scope='ten development train queries, fresh GLM extraction, full six-condition and ten-repair-arm matrix',
        official='not run; operational outcomes are not official scores',
        stop='first systemic transport failure, interrupt, or ten completed queries; no resume',
        status='FROZEN_FOR_OWNER_AUTHORIZED_GLM_TRAIN_CAMPAIGN')


def run_train(frozen, root, authorization, *, exchange=None, log=print):
    qualification = frozen['qualification']
    expected = freeze(qualification=qualification, rows=tuple(frozen['rows']))
    if frozen != expected or authorization != checksum(frozen) or qualification != (exchange is not None):
        raise ValueError('campaign_authorization_or_manifest_drift')
    dataset = ROOT/'data/travelplanner/train.csv'
    root = Path(root)
    if not qualification and root.resolve() != (ROOT/'results/rq0/glm_train_full'/authorization).resolve():
        raise ValueError('train_live_root_binding_required')
    runtime = TrainTransport(root/'transport-attempts', authorization, frozen['max_calls'],
                             frozen['max_output_reserved'], attempt=exchange)
    exchange = runtime.exchange
    seconds, revision, model, selection = 600, 'v3', 'glm', {}
    root.mkdir(parents=True, exist_ok=False)
    write_exclusive(root/'manifest.json', frozen)
    results = []
    profile_class = TrainProfile
    if runtime is not None:
        profile_class = partial(profile_class, runtime=runtime)
    repair_engine_class = TrainRepairEngine
    try:
        for index, row in enumerate(frozen['rows']):
            index += selection.get('position_offset', 0)
            case = root/f'{row:04}'
            case.mkdir()
            instance = load_instance(dataset, split='train', row_index=row, expected_sha256=frozen['dataset_sha256'])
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
    except KeyboardInterrupt:
        if results:
            results[-1].update(status='stopped', systemic_error='interrupted')
    except Exception as error:
        if results:
            results[-1].update(status='stopped', systemic_error='local_'+type(error).__name__)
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
    prep.add_argument('--output', type=Path, required=True)
    run = sub.add_parser('run')
    run.add_argument('--manifest', type=Path, required=True)
    run.add_argument('--authorize-manifest-sha256', required=True)
    run.add_argument('--accept-unverified-limits', action='store_true')
    args = parser.parse_args()
    expected = freeze()
    if args.command == 'prepare':
        write_exclusive(args.output, expected)
        print(json.dumps(dict(manifest_sha256=checksum(expected), max_calls=expected['max_calls'],
                              max_output_reserved=expected['max_output_reserved'], rows=expected['rows'])))
        return 0
    frozen = json.loads(args.manifest.read_text())
    if (not args.accept_unverified_limits or frozen != expected
            or checksum(frozen) != args.authorize_manifest_sha256):
        raise ValueError('owner_authorization_or_frozen_manifest_required')
    directory = ROOT/'results/rq0/glm_train_full'/args.authorize_manifest_sha256
    with (ROOT/'results/rq0/final_test/lab-glm53-fast.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = run_train(frozen, directory, args.authorize_manifest_sha256,
                           log=lambda record: print(json.dumps(record), flush=True))
    return 0 if result['analysis']['complete'] else 2


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f'GLM train campaign stopped ({type(error).__name__}); preserve ledger, no relaunch.')
        raise SystemExit(2)

