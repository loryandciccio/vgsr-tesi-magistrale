"""Persistent train campaign, DRY-RUN ONLY. No model/client/HTTPS imports.

One cooperative writer, phase reservations before work, exact request files
fsynced before per-node WAL dispatch. Replay revalidates artifacts, never retries.
"""
from dataclasses import asdict
import fcntl
import hashlib
import json
from pathlib import Path
import time

from .instrumented_planning import canonical, checksum
from .ledger import Ledger, LedgerError
from .prompting import load_template
from .rq0_v4_contracts import Node, restore_registry, strict_json
from .rq0_v4_runner import write_exclusive
from .rq0_v4_mock import Reply
from .rq0_v7_dag import GEN, PROMPT, assemble, produce, schema, topology, validate
from .rq0_v7_interpreter import interpret
from .rq0_v7_verifier import verify
from .task_dag import Artifact, Provenance, Registry
from .travelplanner import TRAIN_SHA256, load_instance

VERSION = 'rq0-train-campaign-v0.7-dry-v1'


class StopCampaign(RuntimeError):
    pass


class MockProducer:
    def __init__(self, faults=None):
        self.faults = faults or {}
        self.dispatches = 0

    def send(self, request, timeout_seconds):
        self.dispatches += 1
        body = request['body']
        fault = self.faults.get(request['task_id'])
        if fault == 'timeout':
            raise TimeoutError('mock_timeout')
        if fault == 'interrupt':
            raise KeyboardInterrupt
        if fault == 'invalid':
            return Reply('{}')
        if body['node']['kind'] == 'direct':
            return Reply('OFFLINE_DIRECT_PLACEHOLDER_NOT_AN_ITINERARY')
        node = Node(**body['node'])
        values = {k: v['value'] for k, v in body['inputs'].items()}
        return Reply(canonical(produce(node, body['version'], values, body['external'], body['feedback'])))


def code_hashes():
    directory = Path(__file__).parent
    names = ('rq0_v7_interpreter.py', 'rq0_v7_dag.py', 'rq0_v7_verifier.py', 'rq0_v7_campaign.py',
             'rq0_v7_metrics.py', 'ledger.py', 'task_dag.py', 'travelplanner.py', 'instrumented_planning.py',
             'rq0_v4_contracts.py', 'rq0_v4_runner.py', 'operational_verifier_v2.py', 'operational_verifier.py',
             'rq0.py', 'direct_plan.py', 'prompting.py', 'prompts/official/direct_v1.txt', 'prompts/official/direct_v1.json')
    return {n: hashlib.sha256((directory/n).read_bytes()).hexdigest() for n in names}


def admission_units(messages):
    return len(canonical(messages).encode()) + 256*len(messages) + 64


def closure(nodes, seeds):
    found = set(seeds)
    while True:
        expanded = found | {n.identity for n in nodes if found.intersection(n.parents)}
        if expanded == found:
            return found
        found = expanded


def forecast(spec):
    nodes = topology(spec)
    generative = {n.identity for n in nodes if n.kind in GEN}
    symptoms = {n.identity for n in nodes if n.kind in ('transport', 'stay', 'meals', 'activities', 'calendar')}
    upstream = {p for n in nodes if n.identity in symptoms for p in n.parents if p in generative} | {'segments'}
    count = lambda ids: len(generative.intersection(closure(nodes, ids)))
    local = [count((i,)) for i in symptoms]
    prior = [count((i,)) for i in upstream]
    g = len(generative)
    return dict(B0=1, D0=g, R0=g, R1=dict(min=min(local), max=max(local)),
                R2=dict(min=min(prior), max=max(prior)), shared_initial_counted_once=True,
                maximum_topology_calls=1+g+g+max(local)+max(prior),
                common_grant_calls=1+4*g, generative_nodes=sorted(generative), total_artifacts=len(nodes))


def select_targets(registry, verification, nodes):
    eligible = [f for f in verification['findings'] if f['mandatory'] and f['state'] == 'FAIL']
    priority = lambda f: (0 if f['id'].startswith('minimum_stay') else 1 if f['id'].startswith('occupancy') else 2, f['id'])
    eligible.sort(key=priority)
    generative = {n.identity for n in nodes if n.kind in GEN}
    symptom = next((i for f in eligible for i in sorted(f['scope']) if i in generative), None)
    if symptom is None:
        return None
    parents = registry.parents()
    frontier, seen, upstream = set(parents[symptom]), set(), set()
    while frontier and not upstream:
        upstream = frontier & generative
        seen |= frontier
        frontier = set().union(*(parents[i] for i in frontier)) - seen
    if not upstream:
        return None
    return dict(R0=sorted(generative), R1=[symptom], R2=[sorted(upstream)[0]])


class Campaign:
    def __init__(self, directory, dataset, protocol, *, transport=None, stop_after=None):
        self.directory, self.dataset, self.protocol = Path(directory), Path(dataset), strict_json(canonical(protocol))
        self.transport = MockProducer() if transport is None else transport
        if type(self.transport) is not MockProducer:
            raise ValueError('dry_run_only_transport')
        if (protocol['status'] != 'dry_run_only_not_authorized' or protocol['execution_enabled'] is not False
                or type(protocol['concurrency']) is not int or protocol['concurrency'] != 1 or protocol['retry'] is not False
                or protocol['split'] != 'train' or protocol['dataset_sha256'] != TRAIN_SHA256
                or canonical(protocol['model']) != canonical(dict(id='lab-qwen38', temperature=0.0, max_tokens=1024, enable_thinking=False))):
            raise ValueError('non_executable_protocol_required')
        cohorts = protocol['cohorts']
        if (set(cohorts) != {'pilot','intermediate','full'} or any(len(rows) != len(set(rows)) or
                any(type(i) is not int or not 0 <= i < 45 for i in rows) for rows in cohorts.values())
                or not set(cohorts['pilot']) <= set(cohorts['intermediate']) <= set(cohorts['full'])):
            raise ValueError('invalid_nested_cohorts')
        if any(type(protocol['budget'][key]) is not int or protocol['budget'][key] <= 0 for key in
               ('node_input_units','node_output_tokens','node_timeout_seconds','episode_seconds','campaign_seconds')):
            raise ValueError('invalid_campaign_budget')
        if protocol['budget']['node_output_tokens'] != 1024:
            raise ValueError('output_reservation_mismatch')
        self.stop_after = stop_after
        self.pin = strict_json(canonical(dict(protocol=checksum(protocol), code=code_hashes(), dataset=TRAIN_SHA256,
                        transport=dict(kind='exact_mock', faults=self.transport.faults))))
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory/'campaign.json'
        if not path.exists():
            write_exclusive(path, dict(pin=self.pin, started_unix=time.time()))
        manifest = strict_json(path.read_text())
        if manifest.get('pin') != self.pin:
            raise ValueError('campaign_configuration_drift')
        self.deadline = manifest['started_unix']+protocol['budget']['campaign_seconds']
        self.budget_ledger = Ledger(self.directory/'budget')
        self.reserved = {}
        self.replayed = 0

    def _budget_events(self):
        self.budget_ledger.inspect(0)
        path = self.budget_ledger.directory/'events.jsonl'
        return [strict_json(line) for line in path.read_text().splitlines()] if path.exists() else []

    def _reserve(self, case, arm, count, cap):
        row = int(checksum([case, arm]), 16)
        latest, _ = self.budget_ledger.inspect(row)
        if latest:
            if latest['state'] not in ('sending', 'completed') or latest['calls_reserved'] != count:
                raise LedgerError('phase_reservation_uncertain')
            return
        ends = {e['row_index']: e for e in self._budget_events()}
        if sum(e.get('calls_reserved', 0) for e in ends.values())+count > cap:
            raise StopCampaign('campaign_call_budget')
        if sum(e.get('calls_reserved',0) for e in ends.values() if e.get('case') == case)+count > self.protocol['forecasts'][str(case)]['common_grant_calls']:
            raise StopCampaign('case_call_budget')
        stage = getattr(self, 'active_stage', None)
        input_cap = self.protocol['budget']['stage_input_caps'][stage] if stage else cap*self.protocol['budget']['node_input_units']
        output_cap = self.protocol['budget']['stage_output_caps'][stage] if stage else cap*1024
        if sum(e.get('input_units_reserved',0) for e in ends.values())+count*self.protocol['budget']['node_input_units'] > input_cap:
            raise StopCampaign('campaign_input_reservation')
        if sum(e.get('output_reserved',0) for e in ends.values())+count*1024 > output_cap:
            raise StopCampaign('campaign_output_reservation')
        with self.budget_ledger.claim(row, f'{case}:{arm}', manifest_sha256=checksum(self.pin)) as claim:
            claim.transition('sending', calls_reserved=count, input_units_reserved=count*self.protocol['budget']['node_input_units'],
                             output_reserved=count*1024, case=case, phase=arm, api_calls=0)
            claim.transition('completed', status='reservation_committed')

    def _node(self, case, arm, node, registry, sources, feedback, directory, deadline):
        current = registry.current(); version = current[node.identity].version+1 if node.identity in current else 1
        inputs = {i: dict(ref=asdict(current[i].ref), sha256=checksum(current[i].value()), value=current[i].value()) for i in node.parents}
        external = {i: sources[i] for i in node.external}
        body = dict(node=node.contract(), version=version, inputs=inputs, external=external, feedback=feedback)
        generative = node.kind in GEN or node.kind == 'direct'
        if node.kind in GEN:
            body['schema'] = schema(node.kind)
        messages = sources['direct_messages'] if node.kind == 'direct' else [dict(role='user', content=PROMPT+canonical(body))]
        payload = dict(model='lab-qwen38', temperature=0.0, max_tokens=1024,
                       chat_template_kwargs={'enable_thinking': False}, messages=messages)
        task_id = f'{case}/{arm}/{node.identity}/v{version}'
        request = strict_json(canonical(dict(task_id=task_id, body=body, payload=payload)))
        digest = checksum(request)
        path = directory/'requests'/(checksum([node.identity, version])+'.json')
        ledger = Ledger(directory/'ledger'); row = int(checksum([node.identity, version]), 16)
        latest, _ = ledger.inspect(row)
        if latest:
            if latest['state'] != 'completed' or latest.get('status') != 'success':
                raise LedgerError('node_attempt_consumed')
            if (latest['request_sha256'] != digest or not path.exists() or checksum(strict_json(path.read_text())) != digest
                    or checksum(latest['artifact']) != latest['artifact_sha256']):
                raise LedgerError('completed_node_integrity')
            artifact = restore_registry([asdict(a) for a in registry.history]+[latest['artifact']]).current()[node.identity]
            if generative and node.kind != 'direct':
                validate(node, artifact.value(), version, {k: v['value'] for k, v in inputs.items()})
            if generative and (checksum(latest['response']) != latest['response_sha256']
                    or latest['response']['model'] != 'lab-qwen38' or latest['response']['finish_reason'] != 'stop'
                    or (strict_json(latest['response']['content']) != artifact.value() if node.kind != 'direct'
                        else latest['response']['content'] != artifact.value()['content'])):
                raise LedgerError('completed_response_integrity')
            expected_refs = tuple(current[i].ref for i in node.parents)
            if (artifact.identity != node.identity or artifact.kind != node.kind or artifact.version != version
                    or artifact.producer != VERSION+':'+node.identity
                    or artifact.observed != expected_refs or artifact.declared != expected_refs
                    or dict(artifact.provenance.sources).get('request') != digest
                    or artifact.value_json != latest['output_json']):
                raise LedgerError('artifact_provenance_mismatch')
            self.replayed += 1
            return registry.append(artifact)
        if generative and self.stop_after is not None and self.transport.dispatches >= self.stop_after:
            raise StopCampaign('administrative_dispatch_stop')
        units = admission_units(messages) if generative else 0
        if units > self.protocol['budget']['node_input_units']:
            raise StopCampaign('node_input_units_budget')
        if time.time()+self.protocol['budget']['node_timeout_seconds'] > deadline:
            raise StopCampaign('phase_deadline')
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if checksum(strict_json(path.read_text())) != digest:
                raise ValueError('request_file_drift')
        else:
            write_exclusive(path, request)
        with ledger.claim(row, task_id, manifest_sha256=checksum(self.pin)) as claim:
            started = time.perf_counter(); sending = False; output = None
            try:
                claim.transition('sending', phase=arm, identity=node.identity, version=version,
                                 request_sha256=digest, request_path=str(path.relative_to(self.directory)),
                                 prompt_sha256=checksum(messages), inputs_sha256=checksum(inputs), schema_sha256=checksum(body.get('schema')),
                                 sources_sha256=checksum(external), config_sha256=checksum(self.pin), attempts=1,
                                 fixture_dispatches=int(generative), api_calls=0, input_admission_units=units,
                                 output_reserved=1024 if generative else 0, deadline_unix=deadline, actual_server_usage=None)
                sending = True
                if generative:
                    reply = self.transport.send(request, self.protocol['budget']['node_timeout_seconds'])
                    output = asdict(reply)
                    if reply.model != 'lab-qwen38' or reply.finish_reason != 'stop' or reply.usage_origin != 'simulated':
                        raise ValueError('mock_reply_model_finish_or_origin')
                    if (any(v is not None and (type(v) is not int or v < 0) for v in
                            (reply.prompt_tokens,reply.completion_tokens,reply.reasoning_tokens))
                            or reply.completion_tokens is not None and reply.completion_tokens > 1024):
                        raise ValueError('mock_usage_contract')
                    value = dict(content=reply.content, status='mock_placeholder') if node.kind == 'direct' else strict_json(reply.content)
                    if node.kind != 'direct':
                        validate(node, value, version, {k: v['value'] for k, v in inputs.items()})
                else:
                    value = produce(node, version, {k: v['value'] for k, v in inputs.items()}, external)
                if time.time() > deadline or time.perf_counter()-started > self.protocol['budget']['node_timeout_seconds']:
                    raise TimeoutError('deadline_after_execution')
                refs = tuple(current[i].ref for i in node.parents)
                hashes = (('request', digest), ('configuration', checksum(self.pin)), ('output', checksum(value)),
                          *((k, checksum(v)) for k, v in external.items()))
                artifact = Artifact(node.identity, version, node.kind, VERSION+':'+node.identity,
                                    canonical(value), refs, refs, Provenance(hashes, True, True,
                                    'All supplied values recorded; mock computation is not LLM causality or purity'))
                claim.transition('completed', status='success', artifact=asdict(artifact), artifact_sha256=checksum(asdict(artifact)),
                                 output_json=artifact.value_json, response=output, response_sha256=checksum(output),
                                 measured_seconds=time.perf_counter()-started)
                return registry.append(artifact)
            except BaseException as failure:
                current_event, _ = ledger.inspect(row)
                if current_event['state'] in ('claimed', 'sending'):
                    claim.transition('uncertain' if sending and isinstance(failure, (TimeoutError, KeyboardInterrupt, SystemExit)) else 'completed' if sending else 'local_failure',
                                     status='error', error_kind=type(failure).__name__, response=output,
                                     measured_seconds=time.perf_counter()-started)
                raise

    def phase(self, case, arm, sources, spec, *, initial=Registry(()), targets=(), feedback=None, cap):
        if (code_hashes() != self.pin['code'] or checksum(self.protocol) != self.pin['protocol']
                or self.transport.faults != self.pin['transport']['faults']):
            raise ValueError('runtime_campaign_drift')
        directory = self.directory/'cases'/str(case)/arm; directory.mkdir(parents=True, exist_ok=True)
        case_path = directory.parent/'case.json'
        if not case_path.exists():
            write_exclusive(case_path, dict(started_unix=time.time(), source_sha256=checksum({k:sources[k] for k in ('query','reference_information')})))
        case_start = strict_json(case_path.read_text())['started_unix']
        nodes = (Node('direct', 'direct', (), ('query', 'reference_information'), 'mock_llm', VERSION),) if arm == 'B0' else topology(spec)
        invalid = initial.invalidate(targets).identities if initial.history else {n.identity for n in nodes}
        count = sum((n.kind in GEN or n.kind == 'direct') and n.identity in invalid for n in nodes)
        self._reserve(case, arm, count, cap)
        phase_pin = dict(initial_sha256=checksum(asdict(initial)), targets=sorted(targets), feedback_sha256=checksum(feedback),
                         graph_sha256=checksum([n.contract() for n in nodes]), calls_reserved=count)
        path = directory/'phase.json'
        if not path.exists():
            write_exclusive(path, dict(pin=phase_pin, started_unix=time.time()))
        manifest = strict_json(path.read_text())
        if manifest['pin'] != phase_pin:
            raise ValueError('phase_snapshot_or_feedback_drift')
        deadline = min(manifest['started_unix']+self.protocol['budget']['episode_seconds'], self.deadline,
                       case_start+self.protocol['forecasts'][str(case)]['common_grant_calls']*self.protocol['budget']['node_timeout_seconds']+300)
        registry = initial
        for node in nodes:
            if node.identity in invalid:
                registry = self._node(case, arm, node, registry, sources, feedback, directory, deadline)
        result_path = directory/'result.json'
        if result_path.exists():
            result = strict_json(result_path.read_text())
            if result['registry_sha256'] != checksum(asdict(registry)):
                raise ValueError('phase_result_drift')
            return registry, result
        start = time.perf_counter()
        verification = None if arm == 'B0' else verify(registry, sources['reference_information'])
        events_path = directory/'ledger/events.jsonl'
        events = [strict_json(line) for line in events_path.read_text().splitlines()] if events_path.exists() else []
        sends = [e for e in events if e['state'] == 'sending']
        result = dict(case=case, arm=arm, mode='dry_run', initial_sha256=phase_pin['initial_sha256'],
                      registry_sha256=checksum(asdict(registry)), verification=verification,
                      structural_validity=None if arm == 'B0' else verification['assembly']['structurally_valid'],
                      baseline_notice='B0 mock is a placeholder, not a generated itinerary or baseline failure' if arm == 'B0' else None,
                      invalidated=sorted(invalid), regenerated=sorted(invalid), reused=sorted(set(initial.current())-set(invalid)),
                      fixture_dispatches=sum(e['fixture_dispatches'] for e in sends),
                      input_admission_units=sum(e['input_admission_units'] for e in sends),
                      output_reserved=sum(e['output_reserved'] for e in sends), actual_model_calls=0,
                      input_tokens=None, output_tokens=None, reasoning_tokens=None, official_success='NOT_EVALUATED',
                      producer_seconds=sum(e.get('measured_seconds', 0) for e in events if e['state'] == 'completed'),
                      verification_seconds=time.perf_counter()-start)
        snapshot_path = directory/'snapshot.json'
        if snapshot_path.exists():
            if checksum(strict_json(snapshot_path.read_text())) != checksum(asdict(registry)):
                raise ValueError('snapshot_file_drift')
        else:
            write_exclusive(snapshot_path, asdict(registry))
        write_exclusive(result_path, result)
        return registry, result

    def run(self, stage):
        if stage not in self.protocol['cohorts']:
            raise ValueError('unknown_campaign_stage')
        lock = (self.directory/'campaign.lock').open('a+')
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StopCampaign('campaign_concurrency_limit') from None
            return self._run(stage)
        finally:
            lock.close()

    def _run(self, stage):
        self.active_stage = stage
        rows = self.protocol['cohorts'][stage]; cases = []; stopped = None
        cap = self.protocol['stage_call_caps'][stage]
        for index in rows:
            instance = load_instance(self.dataset, split='train', row_index=index, expected_sha256=TRAIN_SHA256)
            sources = instance.planner_input(); spec = interpret(sources['query'])
            if forecast(spec) != self.protocol['forecasts'][str(index)]:
                raise ValueError('topology_forecast_drift')
            if checksum(sources) != self.protocol['input_sha256'][str(index)]:
                raise ValueError('public_input_drift')
            sources['direct_messages'] = load_template().render(instance).messages
            record = dict(index=index, specification_status=spec['status'], phases={}, error=None)
            initial = None; initial_report = None
            def run_phase(arm, **kwargs):
                nonlocal stopped
                try:
                    result = self.phase(index, arm, sources, spec, cap=cap, **kwargs)
                    record['phases'][arm] = result[1]
                    return result
                except StopCampaign as failure:
                    stopped = str(failure); record['error'] = stopped
                except (Exception, KeyboardInterrupt, SystemExit) as failure:
                    path = self.directory/'cases'/str(index)/arm/'ledger/events.jsonl'
                    sends = []; ends = []
                    if path.exists():
                        Ledger(path.parent).inspect(0)
                        events = [strict_json(line) for line in path.read_text().splitlines()]
                        sends = [e for e in events if e['state'] == 'sending']
                        ends = [e for e in events if e['state'] in ('completed','uncertain')]
                    record['phases'][arm] = dict(error=type(failure).__name__, operational_outcome=None, actual_model_calls=0,
                        fixture_dispatches=sum(e['fixture_dispatches'] for e in sends),
                        input_admission_units=sum(e['input_admission_units'] for e in sends),
                        output_reserved=sum(e['output_reserved'] for e in sends),
                        producer_seconds=sum(e.get('measured_seconds',0) for e in ends), verification_seconds=None,
                        partial_artifacts=[e['identity'] for e in ends if e.get('status') == 'success'])
                    if isinstance(failure, (KeyboardInterrupt, SystemExit)):
                        stopped = 'interrupted'; record['error'] = stopped
                return None
            run_phase('B0')
            result = None if stopped else run_phase('D0')
            if result:
                initial, initial_report = result
                targets = select_targets(initial, initial_report['verification'], topology(spec)) if spec['status'] == 'complete' else None
                record['repair_admission'] = 'admitted' if targets else 'no_localizable_mandatory_FAIL_or_incomplete_query'
                if targets:
                    feedback = dict(findings=initial_report['verification']['findings'], action='first public lodging satisfying minimum consecutive nights and party capacity; same choice/stay action in every arm')
                    for arm in ('R0', 'R1', 'R2'):
                        if stopped:
                            break
                        run_phase(arm, initial=initial, targets=targets[arm], feedback=feedback)
            cases.append(record)
            if stopped or record['error'] == 'KeyboardInterrupt':
                break
        persisted = []
        for path in (self.directory/'cases').glob('*/*/ledger/events.jsonl'):
            Ledger(path.parent).inspect(0)  # Validate the WAL before accounting, fail closed.
            persisted.extend(strict_json(line) for line in path.read_text().splitlines())
        sends = [e for e in persisted if e['state'] == 'sending']
        return dict(version=VERSION, stage=stage, requested_indices=rows, cases=cases, stopped=stopped,
                    mode='dry_run_only', actual_model_calls=0, new_fixture_dispatches=self.transport.dispatches,
                    persisted_fixture_dispatches=sum(e['fixture_dispatches'] for e in sends),
                    persisted_input_admission_units=sum(e['input_admission_units'] for e in sends),
                    persisted_output_reserved=sum(e['output_reserved'] for e in sends),
                    replayed_artifacts=self.replayed, protocol_sha256=checksum(self.protocol),
                    live_blockers=['No executable protocol/authorization/HTTPS integration', 'Current context/input/output limits and counting policy unverified',
                                   'Partial operational coverage; return convention and regional membership unresolved'])
