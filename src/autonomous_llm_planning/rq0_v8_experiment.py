"""Paired granularity preparation v0.8: exact mocks only; no live transport seam.

A single writer persists all grants/order before results. Every phase has its
own wallet and start-relative deadline. Terminal errors/censoring are retained,
never retried. D0 is immutable and physically counted once per granularity.
"""
from dataclasses import asdict
import fcntl
import hashlib
from pathlib import Path
import time

from . import rq0_v7_dag as fine, rq0_v8_dag as compact
from .instrumented_planning import canonical, checksum
from .ledger import Ledger, LedgerError
from .prompting import load_template
from .rq0_v4_contracts import Node, restore_registry, strict_json
from .rq0_v4_mock import Reply
from .rq0_v4_runner import write_exclusive
from .rq0_v7_campaign import admission_units, code_hashes as historical_hashes
from .rq0_v7_interpreter import interpret
from .rq0_v7_metrics import coverage, transitions
from .rq0_v8_verifier import verify
from .task_dag import Artifact, Provenance, Registry
from .travelplanner import TRAIN_SHA256, load_instance

VERSION = 'rq0-paired-granularity-v0.8-offline-v1'
ARMS = ('R0', 'R1', 'R2')
ORDERS = (ARMS, ('R1','R2','R0'), ('R2','R0','R1'), ('R0','R2','R1'), ('R2','R1','R0'), ('R1','R0','R2'))
ACTION = 'First public lodging satisfying minimum consecutive nights and party capacity; no price ranking. All other selections recomputed by the same fixed public-row rule.'


def code_hashes():
    directory = Path(__file__).parent
    return {**historical_hashes(), **{name: hashlib.sha256((directory/name).read_bytes()).hexdigest()
            for name in ('rq0_v8_dag.py', 'rq0_v8_experiment.py', 'rq0_v8_verifier.py', 'rq0_v4_mock.py')}}


def make_protocol(cohorts):
    """Use historical cohorts verbatim; schedule uses no generated outcomes."""
    sequence = list(dict.fromkeys(i for stage in ('pilot','intermediate','full') for i in cohorts[stage]))
    return dict(version=VERSION, status='offline_only_not_authorized', execution_enabled=False,
                split='train', dataset_sha256=TRAIN_SHA256, cohorts=cohorts,
                model=dict(id='lab-qwen38', temperature=0.0, enable_thinking=False),
                concurrency=1, retry=False,
                schedule={str(i):dict(repair=list(ORDERS[n % 6]),
                          granularity=['fine','compact'] if n % 2 == 0 else ['compact','fine']) for n,i in enumerate(sequence)},
                budget=dict(node_input_units=250000, node_output_tokens=1024, node_seconds=180,
                            direct_output_base=2048, direct_output_per_day=2048,
                            direct_request_timeout='remaining common episode deadline; no DAG-node timeout for a whole plan',
                            phase_slack_seconds=300, episode_policy='2 * fine G for calls/input/output; D0 and each repair independently reserve fine G. Direct uses one call and 2048+2048D output within the same episode ceiling.',
                            input_counter='UTF-8 canonical messages + 256/message + 64; not server tokens or a proved upper bound'),
                repair_rule='R0 all generative producers; R1 owner of first prioritized mandatory FAIL; R2 closest observed upstream generative producer, lexical tie-break. Minimum stay then occupancy then check ID. Frozen for both granularities.',
                action=ACTION, administrative_policy='No common elapsed case deadline. All grants escrowed before results. Administrative stop/censoring is explicit, retained, never a success or a replacement case.',
                actual_model_calls=0, live_limits=dict(input=None,output=None,context=None,counting_policy=None))


def grants(spec, protocol):
    b = protocol['budget']; g = sum(n.kind in fine.GEN for n in fine.topology(spec))
    wallet = dict(calls=g, input_units=g*b['node_input_units'], output_reserved=g*b['node_output_tokens'],
                  seconds=g*b['node_seconds']+b['phase_slack_seconds'])
    return dict(construction=wallet, repair=dict(wallet),
                direct=dict(calls=1, input_units=2*wallet['input_units'],
                            output_reserved=b['direct_output_base']+spec['days']*b['direct_output_per_day'], seconds=2*wallet['seconds']),
                episode=dict(calls=2*g, input_units=2*wallet['input_units'], output_reserved=2*wallet['output_reserved'], seconds=2*wallet['seconds']))


def select_targets(registry, report, nodes, granularity):
    gen = fine.GEN if granularity == 'fine' else compact.GEN
    ids = {n.identity for n in nodes if n.kind in gen}
    eligible = sorted((f for f in report['findings'] if f['mandatory'] and f['state'] == 'FAIL'),
                      key=lambda f:(0 if f['id'].startswith('minimum_stay') else 1 if f['id'].startswith('occupancy') else 2, f['id']))
    # The same symptom is chosen in daily artifact space, then bound to the
    # producer at the tested granularity. No selection on closure size/quality.
    detail = {f'{kind}:{day:02}' for day in range(1,registry.current()['specification'].value()['days']+1)
              for kind in ('transport','stay','meals','activities','calendar')}
    symptom = next((i for f in eligible for i in sorted(f['scope']) if i in ids or i in detail), None)
    if symptom is None:
        return None
    target = symptom if granularity == 'fine' else compact.owner(symptom, nodes)
    if target is None:
        return None
    frontier, seen = set(registry.parents()[target]), set()
    while frontier:
        upstream = sorted(frontier & ids)
        if upstream:
            return dict(R0=sorted(ids), R1=[target], R2=[upstream[0]], symptom=symptom)
        seen |= frontier
        frontier = {p for i in frontier for p in registry.parents()[i]}-seen
    return None


class OfflineMock:
    def __init__(self, faults=None):
        self.faults = dict(faults or {}); self.dispatches = 0

    def send(self, request, timeout_seconds):
        self.dispatches += 1
        fault = self.faults.get(request['invocation_id'])
        if fault == 'timeout':
            raise TimeoutError('offline_timeout')
        if fault == 'interrupt':
            raise KeyboardInterrupt
        if fault == 'invalid':
            return Reply('{}')
        body = request['body']
        if body['node']['kind'] == 'direct':
            return Reply('OFFLINE_DIRECT_PLACEHOLDER_NOT_AN_ITINERARY')
        module = fine if request['granularity'] == 'fine' else compact
        node = Node(**body['node'])
        return Reply(canonical(module.produce(node, body['version'],
                     {k:v['value'] for k,v in body['inputs'].items()}, body['external'], body['feedback'])))


class PhaseStop(RuntimeError):
    pass


class Experiment:
    def __init__(self, directory, dataset, protocol, *, transport=None, clock=time.time, stop_after=None):
        self.directory = Path(directory); self.dataset = Path(dataset)
        self.protocol = strict_json(canonical(protocol)); self.clock = clock; self.stop_after = stop_after
        self.transport = OfflineMock() if transport is None else transport
        if type(self.transport) is not OfflineMock:
            raise ValueError('exact_offline_mock_required')
        if self.protocol != make_protocol(self.protocol['cohorts']):
            raise ValueError('frozen_offline_protocol_required')
        cohorts = self.protocol['cohorts']
        if (set(cohorts) != {'pilot','intermediate','full'} or not set(cohorts['pilot']) <= set(cohorts['intermediate']) <= set(cohorts['full'])
                or any(len(v) != len(set(v)) or any(type(i) is not int or not 0 <= i < 45 for i in v) for v in cohorts.values())):
            raise ValueError('invalid_cohorts')
        # Pin all public inputs and reserve all independent wallets BEFORE results.
        inputs = {}; reservations = {}
        for i in cohorts['full']:
            source = self.source(i); spec = interpret(source['query'])
            inputs[str(i)] = checksum(source); reservations[str(i)] = grants(spec, self.protocol)
        escrow = {str(i): {'Direct': reservations[str(i)]['direct'],
                   **{g+'/'+a: reservations[str(i)]['construction' if a == 'D0' else 'repair']
                      for g in ('fine','compact') for a in ('D0',*ARMS)}} for i in cohorts['full']}
        self.pin = strict_json(canonical(dict(version=VERSION, code=code_hashes(), protocol=self.protocol,
                             inputs=inputs, reservations=reservations, escrow=escrow, faults=self.transport.faults)))
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory/'experiment.json'
        if not path.exists():
            write_exclusive(path, dict(pin=self.pin, pin_sha256=checksum(self.pin)))
        if strict_json(path.read_text()) != dict(pin=self.pin, pin_sha256=checksum(self.pin)):
            raise ValueError('experiment_freeze_drift')
        self.replayed = 0

    def source(self, index):
        return load_instance(self.dataset, split='train', row_index=index, expected_sha256=TRAIN_SHA256).planner_input()

    def _cost(self, directory):
        path = directory/'ledger/events.jsonl'
        if not path.exists():
            return dict(calls=0, input_units=0, output_reserved=0, input_bytes=0, output_bytes=0, producer_seconds=0.0)
        Ledger(path.parent).inspect(0)
        rows = [strict_json(line) for line in path.read_text().splitlines()]
        sends = [e for e in rows if e['state'] == 'sending' and e.get('generative')]
        return dict(calls=len(sends), input_units=sum(e['input_units'] for e in sends),
                    output_reserved=sum(e['output_reserved'] for e in sends), input_bytes=sum(e['input_bytes'] for e in sends),
                    output_bytes=sum(e.get('output_bytes',0) for e in rows if e['state'] == 'completed'),
                    producer_seconds=sum(e.get('measured_seconds',0) for e in rows if e['state'] in ('completed','uncertain') and e.get('generative')))

    def _execute(self, directory, index, granularity, arm, node, registry, sources, feedback, wallet, deadline):
        module = fine if granularity == 'fine' else compact
        retirement = node.execution == 'deterministic_retirement'
        gen = not retirement and (node.kind == 'direct' or node.kind in module.GEN)
        current = registry.current(); version = current[node.identity].version+1 if node.identity in current else 1
        inputs = {i:dict(ref=asdict(current[i].ref), sha256=checksum(current[i].value()), value=current[i].value()) for i in node.parents}
        external = {i:sources[i] for i in node.external}
        body = dict(node=node.contract(), version=version, inputs=inputs, external=external, feedback=feedback if gen else None)
        if gen and node.kind != 'direct':
            body['schema'] = module.schema(node.kind)
        output_cap = wallet['output_reserved'] if arm == 'Direct' else self.protocol['budget']['node_output_tokens']
        messages = sources['direct_messages'] if arm == 'Direct' else [dict(role='user',content=module.PROMPT+canonical(body))]
        payload = dict(model='lab-qwen38',temperature=0.0,max_tokens=output_cap,
                       chat_template_kwargs=dict(enable_thinking=False),messages=messages)
        identity = f'{index}/{granularity}/{arm}/{node.identity}/v{version}'
        request = strict_json(canonical(dict(invocation_id=identity,granularity=granularity,body=body,payload=payload)))
        digest = checksum(request); key = checksum([node.identity,version])
        path = directory/'requests'/(key+'.json'); ledger = Ledger(directory/'ledger'); row = int(key,16)
        latest,_ = ledger.inspect(row)
        if latest:
            if latest['state'] != 'completed' or latest.get('status') != 'success':
                raise LedgerError('attempt_consumed_no_retry')
            if (latest['request_sha256'] != digest or checksum(strict_json(path.read_text())) != digest
                    or checksum(latest['artifact']) != latest['artifact_sha256']):
                raise LedgerError('request_or_artifact_drift')
            artifact = restore_registry([asdict(a) for a in registry.history]+[latest['artifact']]).current()[node.identity]
            expected_refs = tuple(current[i].ref for i in node.parents)
            if (artifact.ref.version != version or artifact.producer != VERSION+':'+node.identity
                    or artifact.kind != node.kind or artifact.declared != expected_refs or artifact.observed != expected_refs
                    or dict(artifact.provenance.sources).get('request') != digest
                    or dict(artifact.provenance.sources).get('configuration') != checksum(self.pin)
                    or dict(artifact.provenance.sources).get('output') != checksum(artifact.value())):
                raise LedgerError('provenance_drift')
            value = artifact.value()
            if gen:
                record = latest['invocation']
                if (checksum(record) != latest['invocation_sha256'] or record['id'] != identity
                        or record['request_sha256'] != digest or record['inputs'] != inputs
                        or record['observed_dependencies'] != [asdict(ref) for ref in expected_refs]
                        or record['implementation'] != node.implementation or record['version'] != version
                        or record['external'] != external or record['external_sha256'] != checksum(external)
                        or checksum(record['output']) != record['output_sha256']
                        or record['outputs'][node.identity] != dict(version=version,sha256=checksum(value))
                        or dict(artifact.provenance.sources).get('invocation') != checksum(record)
                        or strict_json((directory/'invocations'/(key+'.json')).read_text()) != record):
                    raise LedgerError('invocation_drift')
                if node.kind != 'direct':
                    module.validate(node, value, version, {k:v['value'] for k,v in inputs.items()})
                    if strict_json(record['response']['content']) != value:
                        raise LedgerError('response_output_drift')
                elif record['response']['content'] != value['content']:
                    raise LedgerError('direct_response_drift')
            else:
                expected = dict(retired=True, reason='Absent from regenerated topology', topology_version=compact.VERSION) if retirement else module.produce(node,version,{k:v['value'] for k,v in inputs.items()},external)
                if value != expected:
                    raise LedgerError('deterministic_replay_drift')
            self.replayed += 1
            return registry.append(artifact)
        if gen:
            cost = self._cost(directory)
            if self.stop_after is not None and self.transport.dispatches >= self.stop_after:
                raise PhaseStop('administrative_censoring')
            units = admission_units(messages); byte_count = len(canonical(messages).encode())
            if (cost['calls']+1 > wallet['calls'] or cost['input_units']+units > wallet['input_units']
                    or cost['output_reserved']+output_cap > wallet['output_reserved']
                    or units > self.protocol['budget']['node_input_units']):
                raise PhaseStop('independent_phase_budget')
            remaining = deadline-self.clock()
            request_seconds = remaining if arm == 'Direct' else self.protocol['budget']['node_seconds']
            if remaining <= 0 or request_seconds > remaining:
                raise PhaseStop('independent_phase_deadline')
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if strict_json(path.read_text()) != request:
                raise LedgerError('prepared_request_drift')
        else:
            write_exclusive(path,request)
        # Only generative dispatches use WAL; deterministic artifacts also receive
        # a durable record, with zero resource cost and no invocation identity.
        with ledger.claim(row,identity,manifest_sha256=checksum(self.pin)) as claim:
            started = time.perf_counter(); reply_data = None; record = None
            try:
                claim.transition('sending',request_sha256=digest, generative=gen,
                                 input_units=units if gen else 0, input_bytes=byte_count if gen else 0,
                                 output_reserved=output_cap if gen else 0, request_timeout_seconds=request_seconds if gen else None,
                                 deadline_unix=deadline, actual_server_usage=None)
                record = None
                if gen:
                    reply = self.transport.send(request,request_seconds)
                    reply_data = asdict(reply)
                    if (reply.model != 'lab-qwen38' or reply.finish_reason != 'stop' or reply.usage_origin != 'simulated'
                            or any(v is not None and (type(v) is not int or v < 0) for v in (reply.prompt_tokens,reply.completion_tokens,reply.reasoning_tokens))
                            or reply.completion_tokens is not None and reply.completion_tokens > output_cap):
                        raise ValueError('reply_contract')
                    value = dict(content=reply.content,status='mock_placeholder') if arm == 'Direct' else strict_json(reply.content)
                    if arm != 'Direct':
                        module.validate(node,value,version,{k:v['value'] for k,v in inputs.items()})
                    if self.clock() > deadline:
                        raise TimeoutError('deadline_after_dispatch')
                    cooutputs = {node.identity:dict(version=version,sha256=checksum(value))}
                    if granularity == 'compact' and len(compact.outputs(node)) > 1:
                        for alias in compact.outputs(node)[1:]:
                            alias_version = current[alias].version+1 if alias in current else 1
                            projection = Node(alias,alias.split(':')[0]+'_projection',(),())
                            projected = compact.produce(projection,alias_version,{node.identity:value},{})
                            cooutputs[alias] = dict(version=alias_version,sha256=checksum(projected))
                    record = dict(id=identity,version=version,implementation=node.implementation,
                                  request_sha256=digest,inputs=inputs,external=external,external_sha256=checksum(external),
                                  observed_dependencies=[v['ref'] for v in inputs.values()],
                                  output=value,output_sha256=checksum(value),outputs=cooutputs,response=asdict(reply),
                                  actual_server_usage=None,causality='All supplied inputs observed; no causal separation within invocation')
                    (directory/'invocations').mkdir(exist_ok=True)
                    write_exclusive(directory/'invocations'/(key+'.json'),record)
                else:
                    value = dict(retired=True, reason='Absent from regenerated topology', topology_version=compact.VERSION) if retirement else module.produce(node,version,{k:v['value'] for k,v in inputs.items()},external)
                refs = tuple(current[i].ref for i in node.parents)
                hashes = [('request',digest),('configuration',checksum(self.pin)),('output',checksum(value))]
                hashes.extend((k,checksum(v)) for k,v in external.items())
                if record:
                    hashes.append(('invocation',checksum(record)))
                elif granularity == 'compact' and node.kind in ('transport_projection','stay_projection','meals_projection','activities_projection'):
                    parent_hashes = [dict(current[i].provenance.sources).get('invocation') for i in node.parents]
                    invocation_hash = next((h for h in parent_hashes if h), None)
                    if invocation_hash:
                        hashes.append(('invocation',invocation_hash))
                artifact = Artifact(node.identity,version,node.kind,VERSION+':'+node.identity,canonical(value),refs,refs,
                                    Provenance(tuple(hashes),True,True,'Complete supplied inputs; dependencies are observed, not causal'))
                claim.transition('completed',status='success',artifact=asdict(artifact),artifact_sha256=checksum(asdict(artifact)),
                                 invocation=record,invocation_sha256=checksum(record),measured_seconds=time.perf_counter()-started,output_bytes=len(canonical(value).encode()) if gen else 0)
                return registry.append(artifact)
            except BaseException as error:
                if gen and record is None:
                    # Invalid responses and timeouts are observations too. Keep
                    # the raw reply when available; never invent a validated output.
                    record = dict(id=identity,version=version,implementation=node.implementation,
                                  request_sha256=digest,inputs=inputs,external=external,external_sha256=checksum(external),
                                  observed_dependencies=[v['ref'] for v in inputs.values()],
                                  status='failed',output=None,output_sha256=checksum(None),outputs={},
                                  response=reply_data,raw_output_sha256=checksum(reply_data['content']) if reply_data else None,
                                  actual_server_usage=None,error_kind=type(error).__name__)
                    (directory/'invocations').mkdir(exist_ok=True)
                    error_path = directory/'invocations'/(key+'.json')
                    if not error_path.exists():
                        write_exclusive(error_path,record)
                event,_ = ledger.inspect(row)
                if event['state'] == 'sending':
                    claim.transition('uncertain' if isinstance(error,(TimeoutError,KeyboardInterrupt,SystemExit)) else 'completed',
                                     status='error',error_kind=type(error).__name__,measured_seconds=time.perf_counter()-started,
                                     invocation=record,invocation_sha256=checksum(record))
                raise

    def phase(self,index,granularity,arm,sources,*,initial=Registry(()),targets=(),feedback=None):
        if code_hashes() != self.pin['code'] or self.transport.faults != self.pin['faults'] or self.protocol != self.pin['protocol']:
            raise ValueError('runtime_freeze_drift')
        module = fine if granularity == 'fine' else compact
        spec = interpret(sources['query']); directory = self.directory/'cases'/str(index)/granularity/arm
        directory.mkdir(parents=True,exist_ok=True)
        wallet = self.pin['reservations'][str(index)]['direct' if arm == 'Direct' else 'construction' if arm == 'D0' else 'repair']
        phase_pin = dict(initial_sha256=checksum(asdict(initial)),targets=sorted(targets),feedback_sha256=checksum(feedback),
                         sources_sha256=checksum({k:sources[k] for k in ('query','reference_information')}),wallet=wallet)
        manifest_path = directory/'phase.json'
        if not manifest_path.exists():
            started = self.clock()
            write_exclusive(manifest_path,dict(pin=phase_pin,started_unix=started,deadline_unix=started+wallet['seconds']))
        manifest = strict_json(manifest_path.read_text())
        if manifest['pin'] != phase_pin:
            raise ValueError('phase_snapshot_feedback_or_budget_drift')
        if phase_pin['sources_sha256'] != self.pin['inputs'][str(index)]:
            raise ValueError('public_source_drift')
        result_path = directory/'result.json'
        saved = strict_json(result_path.read_text()) if result_path.exists() else None
        # Terminal failed phases never consume a second attempt. Successful ones
        # reconstruct and revalidate every request/artifact/invocation on replay.
        if saved and saved['status'] != 'completed':
            if (saved['cost'] != self._cost(directory) or saved['wallet'] != wallet
                    or saved['initial_sha256'] != phase_pin['initial_sha256']
                    or saved['feedback_sha256'] != phase_pin['feedback_sha256']
                    or saved['deadline_unix'] != manifest['deadline_unix']
                    or saved['registry_sha256'] != checksum(strict_json((directory/'partial-or-final-snapshot.json').read_text()))):
                raise LedgerError('terminal_phase_integrity')
            events_path = directory/'ledger/events.jsonl'
            if events_path.exists():
                for event in (strict_json(line) for line in events_path.read_text().splitlines()):
                    if event.get('generative') and event['state'] in ('completed','uncertain'):
                        record = event.get('invocation')
                        if record is not None:
                            key = f"{event['row_index']:064x}"
                            if (checksum(record) != event['invocation_sha256']
                                    or strict_json((directory/'invocations'/(key+'.json')).read_text()) != record
                                    or checksum(strict_json((directory/'requests'/(key+'.json')).read_text())) != event['request_sha256']):
                                raise LedgerError('terminal_invocation_integrity')
            return None,saved
        registry = initial; invalid = set(); regenerated = []; retired = []
        nodes = (Node('direct','direct',(),('query','reference_information'),'mock_llm',VERSION),) if arm == 'Direct' else (
            fine.topology(spec) if granularity == 'fine' else compact.topology(spec,initial.current()['segments'].value()['data']['days'] if initial.history else None))
        if initial.history:
            compact.assert_fresh(initial)
            invalid = set(initial.invalidate(targets).identities if granularity == 'fine' else compact.invalidation(initial,targets,nodes))
        else:
            invalid = {n.identity for n in nodes}
        try:
            cursor = 0
            while cursor < len(nodes):
                node = nodes[cursor]; cursor += 1
                if not initial.history or node.identity in invalid:
                    registry = self._execute(directory,index,granularity,arm,node,registry,sources,feedback,wallet,manifest['deadline_unix'])
                    regenerated.append(node.identity)
                if granularity == 'compact' and node.identity == 'segments' and arm != 'Direct':
                    old_nodes = nodes
                    nodes = compact.topology(spec,registry.current()['segments'].value()['data']['days'])
                    if initial.history and [n.contract() for n in nodes] != [n.contract() for n in old_nodes]:
                        # Retain history, retire disappeared invocation identities
                        # with deterministic tombstone versions, and rebuild ALL
                        # details under the new segmentation. No orphaned output
                        # remains active and no finer causal claim is made.
                        active = {n.identity for n in nodes}
                        for previous in old_nodes:
                            if previous.identity not in active:
                                tombstone = Node(previous.identity,previous.kind,(),(),'deterministic_retirement',compact.VERSION)
                                registry = self._execute(directory,index,granularity,arm,tombstone,registry,sources,None,wallet,manifest['deadline_unix'])
                                regenerated.append(previous.identity); retired.append(previous.identity)
                        invalid.update(n.identity for n in nodes[cursor:])
            if arm != 'Direct':
                compact.assert_fresh(registry)
                self._check_cooutputs(registry,directory)
            verification_start = time.perf_counter()
            verification = None if arm == 'Direct' else verify(registry,sources['reference_information'])
            verification_seconds = time.perf_counter()-verification_start
            if not saved and self.clock() > manifest['deadline_unix']:
                raise PhaseStop('independent_phase_deadline_after_verification')
            result = dict(status='completed',verification=verification,registry_sha256=checksum(asdict(registry)),
                          verification_seconds=saved['verification_seconds'] if saved else verification_seconds)
        except (Exception,KeyboardInterrupt,SystemExit) as error:
            if saved:
                raise LedgerError('successful_replay_failed_integrity') from error
            result = dict(status='censored' if isinstance(error,PhaseStop) else 'timeout' if isinstance(error,TimeoutError) else
                          'administratively_interrupted' if isinstance(error,(KeyboardInterrupt,SystemExit)) else 'error',
                          error=type(error).__name__,reason=str(error),verification=None,registry_sha256=checksum(asdict(registry)))
        invalid = set(invalid) | set(regenerated) if not initial.history else invalid
        result.update(arm=arm,granularity=granularity,initial_sha256=phase_pin['initial_sha256'],feedback_sha256=phase_pin['feedback_sha256'],
                      wallet=wallet,deadline_unix=manifest['deadline_unix'],cost=self._cost(directory),
                      invalidated=sorted(invalid),regenerated=regenerated,retired=retired,
                      reused=sorted(set(initial.current())-invalid),actual_model_calls=0,
                      actual_tokens=dict(input=None,output=None,reasoning=None),official_success='NOT_EVALUATED')
        if result['verification'] and feedback:
            result['transitions'] = transitions(feedback['verification'],result['verification'])
        if saved:
            if saved != result or strict_json((directory/'partial-or-final-snapshot.json').read_text()) != strict_json(canonical(asdict(registry))):
                raise LedgerError('result_or_snapshot_replay_drift')
        else:
            write_exclusive(directory/'partial-or-final-snapshot.json',asdict(registry))
            write_exclusive(result_path,result)
        return (registry if result['status'] == 'completed' else None),result

    def _check_cooutputs(self, registry, directory):
        current = registry.current(); records = {}
        # All branches retain D0 history but never read another repair branch.
        for origin in (directory.parent/'D0', directory):
            for path in (origin/'invocations').glob('*.json'):
                record = strict_json(path.read_text()); records[checksum(record)] = record
        for a in current.values():
            digest = dict(a.provenance.sources).get('invocation')
            if digest:
                record = records[digest]
                for identity,output in record['outputs'].items():
                    sibling = current[identity]
                    if (sibling.version != output['version'] or checksum(sibling.value()) != output['sha256']
                            or dict(sibling.provenance.sources).get('invocation') != digest):
                        raise ValueError('stale_or_mixed_invocation_cooutputs')

    def run(self,stage):
        lock = (self.directory/'experiment.lock').open('a+')
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            cases = []
            for index in self.protocol['cohorts'][stage]:
                source = self.source(index); spec = interpret(source['query'])
                instance = load_instance(self.dataset,split='train',row_index=index,expected_sha256=TRAIN_SHA256)
                source['direct_messages'] = load_template().render(instance).messages
                _,direct = self.phase(index,'fine','Direct',source)
                record = dict(index=index,direct=direct,granularities={})
                for granularity in self.protocol['schedule'][str(index)]['granularity']:
                    initial,d0 = self.phase(index,granularity,'D0',source)
                    phases = dict(D0=d0); record['granularities'][granularity] = dict(phases=phases)
                    if initial:
                        module = fine if granularity == 'fine' else compact
                        nodes = fine.topology(spec) if granularity == 'fine' else compact.topology(spec,initial.current()['segments'].value()['data']['days'])
                        targets = select_targets(initial,d0['verification'],nodes,granularity) if spec['status'] == 'complete' else None
                    else:
                        targets = None
                    record['granularities'][granularity]['targets'] = targets
                    # Feedback contains only the common operational D0 report and
                    # action; never outputs from another strategy or granularity.
                    feedback = dict(verification=d0['verification'],action=ACTION)
                    for arm in self.protocol['schedule'][str(index)]['repair']:
                        if targets:
                            _,phases[arm] = self.phase(index,granularity,arm,source,initial=initial,targets=targets[arm],feedback=feedback)
                        else:
                            phases[arm] = dict(status='not_admitted' if initial else 'initial_unavailable',cost=dict(calls=0,input_units=0,output_reserved=0,input_bytes=0,output_bytes=0, producer_seconds=0.0),
                                               verification=None,reason='No localizable FAIL/complete query' if initial else 'D0 failed or censored')
                cases.append(record)
            return dict(version=VERSION,mode='offline_mock_mechanics_only',stage=stage,requested_indices=self.protocol['cohorts'][stage],
                        cases=cases,new_dispatches=self.transport.dispatches,replayed_artifacts=self.replayed,
                        actual_model_calls=0,pin_sha256=checksum(self.pin))
        finally:
            lock.close()


def summarize(report):
    summary = dict(requested=len(report['requested_indices']),actual_model_calls=0,quality_inference='NOT_ESTIMATED_MOCK',granularities={})
    for granularity in ('fine','compact'):
        arms = {}
        for arm in ('D0',*ARMS):
            phases = [c['granularities'][granularity]['phases'][arm] for c in report['cases']]
            valid = [p for p in phases if p['status'] == 'completed']
            arm_data = dict(denominator=len(phases),statuses={s:sum(p['status']==s for p in phases) for s in sorted({p['status'] for p in phases})},
                           costs={k:sum(p['cost'][k] for p in phases) for k in ('calls','input_units','output_reserved','input_bytes','output_bytes','producer_seconds')},
                           invalidated=sum(len(p.get('invalidated',())) for p in phases),regenerated=sum(len(p.get('regenerated',())) for p in phases),
                           reused=sum(len(p.get('reused',())) for p in phases),
                           operational_states={s:sum(p['verification']['state']==s for p in valid) for s in ('PASS','FAIL','UNKNOWN')},
                           coverage_observable=sum(coverage(p['verification'])['observable_units'] for p in valid),
                           coverage_units=sum(coverage(p['verification'])['mandatory_units'] for p in valid))
            if arm in ARMS:
                arm_data['transitions'] = {k:sum(len(p.get('transitions',{}).get('mandatory_units',{}).get(k,())) for p in valid)
                                          for k in ('resolved','regressions','newly_observed_failures','evidence_lost','lost_checks')}
                arm_data['shared_initial_cost'] = 'D0 counted once physically; logical episode = own D0 + own incremental repair'
                arm_data['logical_episode_costs'] = {k: sum(c['granularities'][granularity]['phases']['D0']['cost'][k]+c['granularities'][granularity]['phases'][arm]['cost'][k] for c in report['cases']) for k in ('calls','input_units','output_reserved')}
            arms[arm] = arm_data
        summary['granularities'][granularity] = arms
    summary['direct'] = dict(calls=sum(c['direct']['cost']['calls'] for c in report['cases']),
                            output_reserved=sum(c['direct']['cost']['output_reserved'] for c in report['cases']),
                            notice='Placeholder only; no quality scoring or efficacy inference')
    return summary
