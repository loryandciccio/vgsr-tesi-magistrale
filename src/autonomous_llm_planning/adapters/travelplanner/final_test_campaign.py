"""One pre-registered sole-planning campaign; all endpoints scored after generation."""

from collections import defaultdict
from functools import partial
import csv
from dataclasses import asdict
import hashlib
import io
from math import comb
from pathlib import Path
import random

from ... import rq0_v10_transport as transport
from ...core.engine import Engine
from ...core.repair import outcome
from ...core.repair_best import score
from ...core.repair_v33 import DeterministicProducerEngine
from ...core.repair_v34 import ProgressRepairEngine
from ...direct_plan import evaluation_record_v2
from ...instrumented_planning import checksum
from ...ledger import Ledger
from ...rq0_v4_contracts import restore_registry
from ...rq0_v4_runner import write_exclusive
from ...rq0_v7_campaign import admission_units
from ...travelplanner import DATASET_REVISION, load_instance
from . import cohort_profile_v43_ablation as ablation, interpretation_llm
from .cohort_profile_v43_checked import TravelPlannerCheckedTestProfile
from .campaign_transport_v3 import CampaignTransport, RuntimeEngine, POLICY as TRANSPORT_POLICY, reasoning, validate_entity_output
from ...config import MODELS
from .campaign_corrections_v2 import CampaignCorrections, POLICY as CORRECTIONS
from .cohort_v21 import _systemic
from .final_comparators import DIRECT_CAP, parsed_reply, verify_whole_plan, whole_plan_request

VERSION = 'tp-three-day-final-test-v1'
CORRECTED_VERSION = 'tp-three-day-final-test-v2'
RESILIENT_VERSION = 'tp-three-day-final-test-v3-model-transport'
TEST_CSV_SHA256 = 'd1c8918683455ee9986e2e61a1aa31cf8f7a493a775b6d7ff59f26a421b89cc1'
CONDITIONS = ('D-fixed', 'D-chain', 'D-auto', 'D-fixed-nc', 'D-chain-nc', 'B0')
REPAIR_CONDITIONS = ('D-chain', 'D-auto')
REPAIR_ARMS = ('R1', 'R4', 'R5', 'global')
WALLET = 12
OUTPUT_WALLET = WALLET * 2048
CHECKPOINTS = (2, 4, 6, 8, 10, 12)
# Each DAG: two transfers, one lodging, at most three bundles, plus the
# optional budget node and generated task graph in D-auto.
CONSTRUCTION_CALLS = 2 + 4 * 6 + 8 + 1
CONSTRUCTION_OUTPUT = 2048 + 1024 + 5 * (3 * 1024 + 3 * 2048) + 512 + 1536 + DIRECT_CAP


class CampaignProfile(TravelPlannerCheckedTestProfile):
    def __init__(self, instance, condition, request, response, root, *, segment=None, qualification=False, r2=False, runtime=None):
        self.campaign_transport = runtime
        if runtime is not None:
            self.model_alias = runtime.model
            self.model_id = MODELS[runtime.model].model_id
        self.label = condition
        self.segment = segment
        self.qualification = qualification
        self.r2 = r2
        super().__init__(instance, ablation.BASE.get(condition, condition), request, response)
        self.live_root = root/f'{instance.row_index:04}'/condition/'construction'
        self.repair_root = root/f'{instance.row_index:04}'/condition/'repair'
        self.live_root_relative = self.live_root.as_posix()
        self.protocol_prefix = f'{VERSION}-{condition}-{instance.row_index}-'
        if runtime is not None:
            self.protocol_prefix = f'{RESILIENT_VERSION}-{runtime.model}-{condition}-{instance.row_index}-'
        if r2:
            self.repair_root /= 'R2'
            self.protocol_prefix += 'r2-'
        self.repair_root_relative = self.repair_root.as_posix()

    def prepare(self, public=None):
        prepared = super().prepare(public)
        prepared['condition'] = self.label
        if self.segment is not None:
            request, response = self.segment
            engine = _engine(self)
            registry = restore_registry(prepared['ancestors'])
            node = next(n for n in engine.graph(registry, False) if n.kind == 'segments')
            expected = engine.request_for(node, registry, prepared['public'])
            if request != expected:
                raise ValueError('shared_segment_request_drift')
            value = self.validate_output(node, response, registry, prepared['public'])
            mode = 'QUALIFICATION' if self.qualification else 'LIVE'
            artifact = engine.artifact(node, value, registry, request['body']['external'],
                                       request=request, response=response, mode=mode)
            prepared['ancestors'].append(asdict(artifact))
        if self.campaign_transport is not None:
            prepared['transport'] = self.campaign_transport.settings()
        return prepared

    def node_instructions(self, node, body):
        if self.label in ablation.BASE and node.kind not in ('segments', 'task_graph'):
            return ablation.node_instructions(node, body)
        return super().node_instructions(node, body)

    def validate_entity_output(self, node, response, registry, public):
        if self.campaign_transport is not None:
            return validate_entity_output(node, response, registry, public, self.model_id)
        from ... import rq0_v13
        return rq0_v13.validate_output(node, response, registry, public)

    def candidate_support(self, finding, registry, graph):
        if not self.r2:
            return super().candidate_support(finding, registry, graph)
        symptoms = set(finding['symptom_producers'])
        available = {n.identity for n in graph if n.kind in self.caps and self.repairable(n)}
        parents = {p for n in graph if n.identity in symptoms for p in n.parents}
        children = {n.identity for n in graph if symptoms.intersection(n.parents)}
        return sorted((symptoms | parents | children) & available)


class CorrectedCampaignProfile(CampaignCorrections, CampaignProfile):
    """Post-test development version with its own manifest and authorization."""


def _engine(profile):
    runtime = getattr(profile, 'campaign_transport', None)
    return RuntimeEngine(profile, runtime) if runtime is not None else Engine(profile)


def _read_csv(dataset):
    raw = Path(dataset).read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True)
    required = {'days', 'level', 'query', 'reference_information'}
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError('missing_test_columns')
    rows = list(reader)
    if any(None in r or not all(r.get(k) and r[k].strip() for k in required) for r in rows):
        raise ValueError('invalid_test_rows')
    return hashlib.sha256(raw).hexdigest(), rows


def freeze(dataset, *, count, seed, include_r2=False, qualification=False, revision='v1',
           row_indices=None, position_offset=0, model='qwen'):
    if revision not in ('v1', 'v2', 'v3') or model not in MODELS or (revision != 'v3' and model != 'qwen'):
        raise ValueError('unknown_campaign_revision')
    digest, rows = _read_csv(dataset)
    if not qualification and (digest != TEST_CSV_SHA256 or len(rows) != 1000):
        raise ValueError('pinned_official_test_csv_required')
    candidates = [i for i, r in enumerate(rows) if r['days'] == '3']
    if type(count) is not int or not 0 < count <= len(candidates):
        raise ValueError('invalid_three_day_sample_size')
    if row_indices is None:
        if position_offset != 0:
            raise ValueError('position_offset_requires_explicit_rows')
        selected = sorted(random.Random(seed).sample(candidates, count))
    else:
        selected = list(row_indices)
        if (len(selected) != count or any(type(i) is not int for i in selected)
                or len(set(selected)) != count or not set(selected).issubset(candidates)):
            raise ValueError('invalid_explicit_three_day_rows')
        if type(position_offset) is not int or position_offset < 0:
            raise ValueError('invalid_position_offset')
    arms = REPAIR_ARMS + (('R2',) if include_r2 else ())
    package = Path(__file__).resolve().parents[2]
    files = sorted(package.rglob('*.py'))
    boundary = package.parents[1]
    files += [boundary/'scripts'/name for name in ('final_test_campaign.py', 'with_lab_keychain.py',
                                                 'qwen_campaign_blocks.py')]
    code = {str(p.relative_to(boundary)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    frozen = dict(version={'v1': VERSION, 'v2': CORRECTED_VERSION, 'v3': RESILIENT_VERSION}[revision],
                dataset_revision=DATASET_REVISION, dataset_sha256=digest, dataset_rows=len(rows),
                qualification=qualification, seed=seed, rows=selected, three_day_population=len(candidates),
                conditions=list(CONDITIONS), repair_conditions=list(REPAIR_CONDITIONS), arms=list(arms),
                model='lab-qwen38', temperature=0, thinking='off', concurrency=1, retry=False,
                direct_prompt_sha256=checksum(whole_plan_request(load_instance(dataset, split='test', row_index=selected[0],
                                                                              expected_sha256=digest), model=model)),
                code_sha256=code, repair_wallet_calls=WALLET, output_wallet=OUTPUT_WALLET,
                global_attempt_cap=DIRECT_CAP,
                max_calls=count*(CONSTRUCTION_CALLS+len(REPAIR_CONDITIONS)*(WALLET*(len(arms)-1)+OUTPUT_WALLET//DIRECT_CAP)),
                max_output_reserved=count*(CONSTRUCTION_OUTPUT+len(REPAIR_CONDITIONS)*len(arms)*OUTPUT_WALLET),
                inputs='one extraction and one validated segments response per query; shared across DAG conditions',
                repair_policy='R2 is R4 with a one-edge producer neighborhood; global has at most six 4096-token attempts',
                checkpoints=list(CHECKPOINTS), status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
                primary='D-auto R5 vs whole-plan regeneration: paired operational full recovery within the common output reservation',
                secondary=['R5 vs R4', 'R4 vs R1', 'R4 vs R2 if qualified', 'structure x context', 'D-auto vs D-chain', 'B0'],
                statistics='exact two-sided paired sign test; secondary contrasts descriptive',
                unit='query; two construction states of the same query are not independent',
                stop='complete frozen rows or first systemic transport failure; no retries',
                official='post-run aggregate scoring only; pad nonselected original rows with empty plans')
    if revision in ('v2', 'v3'):
        frozen['corrections'] = CORRECTIONS
        frozen['evaluation_scope'] = 'post-test development; consumed rows remain descriptive on rerun'
    if revision == 'v3':
        frozen.update(model=MODELS[model].model_id, thinking=reasoning(model),
                      transport_policy=TRANSPORT_POLICY, retry='one attested pre-send connection retry',
                      max_transport_attempts=2*frozen['max_calls'],
                      stop='complete frozen rows or first unrecovered systemic failure; no uncertain POST retry')
    if row_indices is not None:
        frozen['selection'] = dict(kind='explicit_original_indices', position_offset=position_offset)
    return frozen


def _call(directory, request, binding, exchange, seconds=transport.REQUEST_SECONDS):
    directory.mkdir(parents=True, exist_ok=False)
    write_exclusive(directory/'request.json', request)
    with Ledger(directory/'ledger').claim(0, directory.name, manifest_sha256=binding) as claim:
        claim.transition('sending', attempts=1, request_sha256=checksum(request),
                         authorization_sha256=binding, output_reserved=request['payload']['max_tokens'],
                         input_units=admission_units(request['payload']['messages']), retry=False)
        try:
            response = exchange(request, seconds)
        except transport.HTTPSAttemptError as error:
            write_exclusive(directory/'failure.json', dict(error=error.kind, uncertain=error.uncertain,
                                                          http_status=error.http_status, http_seconds=error.http_seconds,
                                                          evidence=error.evidence))
            claim.transition('uncertain' if error.uncertain else 'completed', status='error', error_kind=error.kind)
            raise
        write_exclusive(directory/'response.json', response)
        claim.transition('completed', status='success', response_sha256=checksum(response))
    return response


def _candidate(instance, response, model='qwen'):
    parsed = parsed_reply(response, instance.days, model)
    export, transformations = evaluation_record_v2(parsed, row_index=instance.row_index, query=instance.query,
                                                    reference_text=instance.reference_information)
    return parsed, export, transformations


def _usage(response):
    return {k: response.get(k) for k in ('input_tokens', 'output_tokens', 'reasoning_tokens', 'http_seconds')}


def _changed_fields(initial, final):
    if not final:
        return None
    return sum(before[key] != after[key] for before, after in zip(initial['plan'], final['plan'])
               for key in before if key != 'days')


def _whole_plan(directory, instance, profile, prepared, initial, binding, exchange):
    best_plan, best_report = initial['export'], initial['verification']
    attempts = []
    previous_error = None
    for i in range(OUTPUT_WALLET//DIRECT_CAP):
        snapshot = dict(export=best_plan, verification=best_report)
        request = whole_plan_request(instance, snapshot, profile, previous_error, model=profile.model_alias)
        response = _call(directory/f'attempt_{i+1}', request, binding, exchange,
                         getattr(getattr(profile, 'campaign_transport', None), 'REQUEST_SECONDS', transport.REQUEST_SECONDS))
        attempt = dict(calls=i+1, output_reserved=(i+1)*DIRECT_CAP, status='invalid', error=None,
                       usage=_usage(response))
        try:
            parsed, export, edits = _candidate(instance, response, profile.model_alias)
            report = verify_whole_plan(profile, prepared, parsed)
            scoring = getattr(profile, 'repair_score', score)
            new_score = scoring(report, profile.unknown_by_construction)
            best_score = scoring(best_report, profile.unknown_by_construction)
            accepted = new_score < best_score if getattr(profile, 'strict_repair_progress', False) else new_score <= best_score
            if getattr(profile, 'strict_repair_progress', False):
                attempt['score'] = list(new_score)
            if accepted:
                best_plan, best_report = export, report
            attempt.update(status='accepted' if accepted else 'rejected', export=export,
                           transformations=edits, verification=report)
            if accepted:
                previous_error = None
            else:
                previous_error = ('the plan did not improve the operational score' if
                                  getattr(profile, 'strict_repair_progress', False) else
                                  'the plan worsened the operational score')
        except ValueError as error:
            attempt['error'] = str(error)
            previous_error = attempt['error']
        attempt.update(best_export=best_plan, outcome=outcome(best_report, profile.unknown_by_construction))
        attempts.append(attempt)
        write_exclusive(directory/f'attempt_{i+1}'/'decision.json', attempt)
        if attempt['outcome'] == 'RECOVERED':
            break
    checkpoints = {str(b): attempts[min(b, len(attempts))-1]['best_export'] for b in CHECKPOINTS}
    return dict(status='completed', export=best_plan, verification=best_report, trace=attempts, calls=len(attempts),
                checkpoints=checkpoints,
                outcome=outcome(best_report, profile.unknown_by_construction))


def _repair_checkpoints(profile, initial, result):
    registry = restore_registry(initial['snapshot'])
    trace = {0: initial['export']}
    by_round = defaultdict(list)
    for record in result['records']:
        if record.get('artifact'):
            by_round[record['round']].append(record['artifact'])
    calls = 0
    for entry in result['rounds']:
        calls += entry['generative_calls']
        if entry['decision'] == 'accepted':
            registry = restore_registry([asdict(a) for a in registry.history]+by_round[entry['round']])
            trace[calls] = profile.export(registry, profile.public)[1]['candidate']
    return {str(b): trace[max(k for k in trace if k <= b)] for b in CHECKPOINTS}


def _rotated(items, index):
    offset = index % len(items)
    return items[offset:] + items[:offset]


def _paired(pairs):
    wins = sum(a and not b for a, b in pairs)
    losses = sum(b and not a for a, b in pairs)
    discordant = wins+losses
    return dict(n=len(pairs), wins=wins, losses=losses, ties=len(pairs)-discordant,
                difference=(wins-losses)/len(pairs) if pairs else None,
                exact_two_sided_p=min(1., 2*sum(comb(discordant, k) for k in range(min(wins, losses)+1)) /
                                      2**discordant) if pairs else None)


def operational_analysis(frozen, episodes):
    """Evaluate queried and unrun rows under the same planned denominator."""
    by_row = {record['row']: record for record in episodes}
    records = [by_row.get(row, {}) for row in frozen['rows']]
    built = {c: [r.get('construction', {}).get(c, {}) for r in records] for c in frozen['conditions']}
    construction = {
        c: dict(delivered=sum(bool(r.get('export')) for r in branches),
                recovered=sum(r.get('outcome') == 'RECOVERED' for r in branches),
                unassessed=sum(bool(r.get('export')) and r.get('outcome') is None for r in branches),
                n=len(records)) for c, branches in built.items()}
    construction_pairs = {}
    for a, b in (('D-chain', 'D-fixed'), ('D-chain-nc', 'D-fixed-nc'), ('D-chain', 'D-chain-nc'),
                 ('D-fixed', 'D-fixed-nc'), ('D-auto', 'D-chain')):
        construction_pairs[f'{a}_vs_{b}'] = _paired([
            (x.get('outcome') == 'RECOVERED', y.get('outcome') == 'RECOVERED')
            for x, y in zip(built[a], built[b])])
    interaction = (construction_pairs['D-chain_vs_D-fixed']['difference'] -
                   construction_pairs['D-chain-nc_vs_D-fixed-nc']['difference'])
    repair = {}
    for c in frozen['repair_conditions']:
        eligible = [r['repair'][c] for r in records if c in r.get('repair', {})]
        contrasts = [('R5', 'global'), ('R5', 'R4'), ('R4', 'R1')]
        if 'R2' in frozen['arms']:
            contrasts.append(('R4', 'R2'))
        repair[c] = {f'{a}_vs_{b}': _paired([
            (e.get(a, {}).get('outcome') == 'RECOVERED', e.get(b, {}).get('outcome') == 'RECOVERED')
            for e in eligible]) for a, b in contrasts}
    return dict(grade='operational', construction=construction, construction_pairs=construction_pairs,
                structure_context_interaction=interaction, repair=repair,
                complete=len(episodes) == len(records) and all(e['status']=='completed' for e in episodes))


def run(frozen, dataset, root, authorization, *, exchange=None, log=print):
    qualification = frozen['qualification']
    revision = {VERSION: 'v1', CORRECTED_VERSION: 'v2', RESILIENT_VERSION: 'v3'}.get(frozen['version'])
    model = next((name for name, config in MODELS.items() if config.model_id == frozen['model']), None)
    selection = frozen.get('selection', {})
    expected = freeze(dataset, count=len(frozen['rows']), seed=frozen['seed'],
                      include_r2='R2' in frozen['arms'], qualification=qualification, revision=revision,
                      row_indices=frozen['rows'] if selection else None,
                      position_offset=selection.get('position_offset', 0), model=model)
    if frozen != expected or authorization != checksum(frozen) or qualification != (exchange is not None):
        raise ValueError('campaign_authorization_or_manifest_drift')
    root = Path(root)
    runtime = CampaignTransport(model, root/'transport-attempts', authorization) if revision == 'v3' else None
    exchange = exchange or (runtime.exchange if runtime else transport.exchange)
    seconds = runtime.REQUEST_SECONDS if runtime else transport.REQUEST_SECONDS
    fixed_root = Path(__file__).resolve().parents[4]/'results/rq0/final_test'/authorization
    if not qualification and root.resolve() != fixed_root:
        raise ValueError('live_root_must_be_bound_to_manifest')
    root.mkdir(parents=True, exist_ok=False)
    write_exclusive(root/'manifest.json', frozen)
    results = []
    profile_class = CorrectedCampaignProfile if revision in ('v2', 'v3') else CampaignProfile
    if runtime is not None:
        profile_class = partial(profile_class, runtime=runtime)
    repair_engine_class = ProgressRepairEngine if revision in ('v2', 'v3') else DeterministicProducerEngine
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


def leaderboard_rows(dataset, frozen, summary, condition, arm=None):
    digest, rows = _read_csv(dataset)
    if digest != frozen['dataset_sha256'] or summary['manifest_sha256'] != checksum(frozen):
        raise ValueError('submission_binding_drift')
    if condition not in frozen['conditions'] or arm is not None and (
            condition not in frozen['repair_conditions'] or arm not in frozen['arms']):
        raise ValueError('unknown_submission_arm')
    episodes = {e['row']: e for e in summary['episodes']}
    for i, row in enumerate(rows):
        episode = episodes.get(i, {})
        initial = episode.get('construction', {}).get(condition, {})
        repairs = episode.get('repair', {}).get(condition)
        record = (repairs.get(arm, {}) if arm is not None and repairs is not None else initial)
        export = record.get('export') if i in frozen['rows'] else None
        plan = [dict(day=d['days'], **{k: v for k, v in d.items() if k != 'days'}) for d in export['plan']] if export else []
        yield dict(idx=i+1, query=row['query'], plan=plan)
