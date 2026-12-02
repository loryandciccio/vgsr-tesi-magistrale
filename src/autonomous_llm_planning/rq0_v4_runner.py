"""Persistent, mock-only stochastic-producer boundary. No API/client imports.

LLM outputs are validated observations, never treated as deterministic functions.
The existing durable Ledger protects every node/version before dispatch. There
is intentionally no environment-variable, endpoint, credential or live switch.
"""
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import time

from .direct_plan import parse_direct_v2
from .instrumented_planning import canonical, checksum
from .ledger import Ledger, LedgerError
from .operational_verifier_v2 import Event
from .operational_verifier_v4 import verify
from .prompting import ContextBudget
from .rq0_v4_contracts import (
    assemble, deterministic, initial_nodes, output_schema, restore_registry,
    segment_nodes, strict_json, validate_output,
)
from .rq0_v4_mock import MockTransport
from .task_dag import Artifact, Provenance, Registry

PROMPT_PATH = Path(__file__).parent / 'prompts/rq0_v4/producer_v1.txt'
PROMPT_METADATA_PATH = PROMPT_PATH.with_suffix('.json')
PHASES = ('construction', 'repair', 'reexecution')


def jsonable(value):
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(jsonable(v) for v in value)
    if isinstance(value, (tuple, list)):
        return [jsonable(v) for v in value]
    return value


@dataclass(frozen=True)
class Settings:
    model: str = 'lab-qwen38'
    temperature: float = 0.0
    reasoning_mode: str = 'off'
    max_output_tokens: int = 2048
    max_input_units: int = 65000
    max_episode_input_units: int = 1235000
    max_episode_output_reserved: int = 38912
    max_dispatches: int = 19
    node_timeout_seconds: float = 180.0
    episode_seconds: float = 3540.0
    mock_context_window: int = 200000
    safety_margin: int = 512

    def __post_init__(self):
        if (self.model != 'lab-qwen38' or type(self.temperature) not in (int, float)
                or self.temperature != 0 or self.reasoning_mode != 'off'):
            raise ValueError('unsupported_generation_configuration')
        for k, v in asdict(self).items():
            if k in ('model', 'temperature', 'reasoning_mode'):
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                raise ValueError('invalid_budget_' + k)
            if k not in ('node_timeout_seconds', 'episode_seconds') and type(v) is not int:
                raise ValueError('integer_budget_required')


def write_exclusive(path, value):
    """New immutable JSON file, fsynced together with its directory."""
    with Path(path).open('x', encoding='utf-8') as stream:
        stream.write(canonical(value) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    descriptor = os.open(Path(path).parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def source_code_hashes():
    directory = Path(__file__).parent
    names = ('rq0_v4_contracts.py', 'rq0_v4_runner.py', 'rq0_v4_mock.py', 'ledger.py',
             'task_dag.py', 'direct_plan.py', 'operational_verifier.py',
             'operational_verifier_v2.py', 'rq0.py', 'prompting.py', 'instrumented_planning.py')
    names += ('operational_verifier_v4.py',)
    return {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in names}


def invalidation(initial, targets, sources, config_sha256):
    changed = set(targets)
    expected = {k: checksum(v) for k, v in sources.items()}
    expected['execution_config'] = config_sha256
    for identity, artifact in initial.current().items():
        hashes = dict(artifact.provenance.sources)
        if hashes.get('execution_config') != config_sha256 or any(
                k in hashes and hashes[k] != h for k, h in expected.items()):
            changed.add(identity)
    return initial.invalidate(changed)


class Runner:
    def __init__(self, directory, sources, *, protocol_sha256, transport=None,
                 settings=Settings(), phase='construction', initial=None, targets=()):
        if set(sources) != {'query', 'reference_information'} or not all(isinstance(v, str) for v in sources.values()):
            raise ValueError('planner_inputs_only')
        if phase not in PHASES or len(protocol_sha256) != 64:
            raise ValueError('invalid_episode_identity')
        self.transport = MockTransport() if transport is None else transport
        if type(self.transport) is not MockTransport:
            raise ValueError('live_transport_disabled_requires_new_reviewed_implementation')
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.sources = json.loads(canonical(sources))
        self.settings, self.phase = settings, phase
        self.initial = Registry(()) if initial is None else initial
        if self.initial.history and (not {'specification', 'segments'} <= self.initial.current().keys()
                or any(not a.producer.startswith('rq0-v0.4:') for a in self.initial.history)):
            raise ValueError('requires_original_instrumented_v04_snapshot_not_B0_import')
        if any(dict(a.provenance.sources).get('output') != checksum(a.value()) for a in self.initial.history):
            raise ValueError('initial_artifact_output_integrity')
        if phase == 'construction' and self.initial.history:
            raise ValueError('construction_requires_new_snapshot')
        if phase != 'construction' and not self.initial.history:
            raise ValueError('repair_requires_instrumented_initial_snapshot')
        self.registry = self.initial
        self.prompt = PROMPT_PATH.read_text()
        prompt_metadata = strict_json(PROMPT_METADATA_PATH.read_text())
        if (prompt_metadata['sha256'] != hashlib.sha256(PROMPT_PATH.read_bytes()).hexdigest()
                or prompt_metadata['renderer'] != 'canonical-node-json-suffix-v1'):
            raise ValueError('producer_prompt_metadata_mismatch')
        self.config = dict(settings=asdict(settings), protocol_sha256=protocol_sha256,
                           prompt_id='rq0-producer-v0.4-v1', prompt_sha256=checksum(self.prompt),
                           prompt_metadata=prompt_metadata,
                           code_sha256=source_code_hashes(), transport=self.transport.descriptor())
        self.config_sha256 = checksum(self.config)
        self.invalid = invalidation(self.initial, targets, self.sources, self.config_sha256)
        self.targets = tuple(sorted(targets))
        pin = dict(config=self.config, inputs_sha256=checksum(self.sources), phase=phase,
                   initial_sha256=checksum(asdict(self.initial)), targets=self.targets)
        path = self.directory / 'episode.json'
        if not path.exists():
            write_exclusive(path, dict(pin=pin, started_unix=time.time(), episode_seconds=settings.episode_seconds))
        self.manifest = strict_json(path.read_text())
        if canonical(self.manifest['pin']) != canonical(pin):
            raise ValueError('episode_configuration_or_input_drift')
        self.deadline = self.manifest['started_unix'] + settings.episode_seconds
        self.start = time.perf_counter()
        self.ledger = Ledger(self.directory / 'ledger')
        self.replayed, self.regenerated = [], []
        self.graph_sha256 = None

    def _row(self, identity, version):
        return int(checksum([self.phase, identity, version]), 16)

    def _records(self):
        path = self.ledger.directory / 'events.jsonl'
        if not path.exists():
            return []
        # The public inspect path validates the complete WAL and fails closed.
        self.ledger.inspect(0)
        return [strict_json(line) for line in path.read_text().splitlines()]

    def _check_drift(self):
        current = dict(self.config, code_sha256=source_code_hashes(), transport=self.transport.descriptor(),
                       prompt_sha256=checksum(PROMPT_PATH.read_text()), settings=asdict(self.settings),
                       prompt_metadata=strict_json(PROMPT_METADATA_PATH.read_text()))
        if checksum(current) != self.config_sha256:
            raise ValueError('runtime_configuration_drift')
        if strict_json((self.directory / 'episode.json').read_text()) != self.manifest:
            raise ValueError('episode_manifest_drift')
        if checksum(self.sources) != self.manifest['pin']['inputs_sha256']:
            raise ValueError('runtime_input_drift')
        if self.graph_sha256 and checksum(strict_json((self.directory / 'graph.json').read_text())) != self.graph_sha256:
            raise ValueError('runtime_graph_drift')

    def _context(self, messages):
        def count(values):
            return len(canonical(values).encode()) + 256 * len(values) + 64
        return ContextBudget(context_window_tokens=self.settings.mock_context_window,
                             count_tokens=count, counter_id='utf8_json_bytes_plus_256_per_message_plus_64_v1',
                             limit_source='SIMULATOR_ONLY_NOT_LAB_VERIFIED', safety_margin_tokens=self.settings.safety_margin,
                             is_estimate=True, allow_estimate=True, input_limit_tokens=self.settings.max_input_units,
                             input_limit_source='mock_protocol_admission').check(messages, self.settings.max_output_tokens)

    def _budget(self, estimate):
        records = self._records()
        sends = [e for e in records if e['state'] == 'sending' and e.get('execution_kind') == 'mock_llm']
        if (len(sends) + 1 > self.settings.max_dispatches
                or sum(e['input_admission_units'] for e in sends) + estimate > self.settings.max_episode_input_units
                or (len(sends) + 1) * self.settings.max_output_tokens > self.settings.max_episode_output_reserved):
            raise ValueError('episode_budget_exhausted')

    def _node(self, node):
        self._check_drift()
        current = self.registry.current()
        if node.identity in self.initial.current() and node.identity not in self.invalid.identities:
            artifact = current[node.identity]
            if dict(artifact.provenance.sources).get('contract') != checksum(node.contract()):
                raise ValueError('reused_contract_drift')
            return artifact
        parents = tuple(current[k].ref for k in node.parents)
        inputs = {k: dict(ref=asdict(current[k].ref), sha256=checksum(current[k].value()), value=current[k].value())
                  for k in node.parents}
        external = {k: self.sources[k] for k in node.external}
        version = self.initial.current()[node.identity].version + 1 if node.identity in self.initial.current() else 1
        body = dict(node=node.contract(), version=version, inputs=inputs, external=external)
        if node.execution == 'mock_llm':
            body['schema'] = output_schema(node.kind)
        messages = [dict(role='user', content=self.prompt + canonical(body))]
        payload = dict(model=self.settings.model, messages=messages, temperature=self.settings.temperature,
                       max_tokens=self.settings.max_output_tokens, chat_template_kwargs={'enable_thinking': False})
        request = json.loads(canonical(dict(body=body, payload=payload)))
        request_sha256 = checksum(request)
        row = self._row(node.identity, version)
        latest, _ = self.ledger.inspect(row)
        if latest:
            if latest['state'] != 'completed':
                raise LedgerError('node_attempt_already_claimed_or_consumed')
            if (latest.get('request_sha256') != request_sha256 or latest.get('status') != 'success'
                    or checksum(latest.get('request')) != request_sha256):
                raise ValueError('completed_node_integrity_or_error')
            restored = restore_registry([asdict(a) for a in self.registry.history] + [latest['artifact']])
            artifact = restored.current()[node.identity]
            if (artifact.identity != node.identity or artifact.version != version
                    or artifact.kind != node.kind or artifact.declared != parents or artifact.observed != parents
                    or checksum(asdict(artifact)) != latest['artifact_sha256']
                    or dict(artifact.provenance.sources).get('request') != request_sha256):
                raise ValueError('completed_artifact_integrity')
            response = latest.get('response')
            if dict(artifact.provenance.sources).get('response') != checksum(response if response else artifact.value()):
                raise ValueError('completed_response_integrity')
            if response:
                envelope = strict_json(response['content'])
                validate_output(node, envelope, version, {k: v['value'] for k, v in inputs.items()})
                if canonical(envelope) != artifact.value_json:
                    raise ValueError('completed_response_artifact_mismatch')
            self.registry = restored
            self.replayed.append(node.identity)
            return artifact
        input_values = {k: v['value'] for k, v in inputs.items()}
        with self.ledger.claim(row, f'{self.phase}:{node.identity}:v{version}', manifest_sha256=self.config_sha256) as claim:
            sending, response, context, transport_seconds = False, None, None, None
            start = time.perf_counter()
            try:
                remaining = min(self.deadline - time.time(),
                                self.settings.episode_seconds - (time.perf_counter() - self.start))
                if remaining < (self.settings.node_timeout_seconds if node.execution == 'mock_llm' else 0):
                    raise ValueError('episode_deadline_insufficient')
                if node.execution == 'mock_llm':
                    context = self._context(messages)
                    self._budget(context['input_tokens'])
                self._check_drift()
                # All exact information is fsynced BEFORE mock transport/execution.
                claim.transition('sending', identity=node.identity, version=version, phase=self.phase,
                                 execution_kind=node.execution, attempts=1, request=request,
                                 request_sha256=request_sha256, context=context,
                                 input_admission_units=context['input_tokens'] if context else 0,
                                 output_reserved=self.settings.max_output_tokens if context else 0,
                                 measured_dispatches=0, simulated_dispatches=int(node.execution == 'mock_llm'))
                sending = True
                if node.execution == 'mock_llm':
                    dispatch_start = time.perf_counter()
                    try:
                        reply = self.transport.send(request, self.settings.node_timeout_seconds)
                    finally:
                        transport_seconds = time.perf_counter() - dispatch_start
                    response = asdict(reply)
                    if (reply.model != self.settings.model or reply.usage_origin != 'simulated'
                            or any(v is not None and (type(v) is not int or v < 0)
                                   for v in (reply.prompt_tokens, reply.completion_tokens, reply.reasoning_tokens))):
                        raise ValueError('invalid_response_model_or_usage')
                    if reply.finish_reason != 'stop':
                        raise ValueError('incomplete_response')
                    if ((reply.completion_tokens or 0) > self.settings.max_output_tokens
                            or (reply.prompt_tokens or 0) > self.settings.max_input_units):
                        raise ValueError('reported_simulated_usage_exceeds_budget')
                    value = strict_json(reply.content)
                    validate_output(node, value, version, input_values)
                else:
                    value = deterministic(node, input_values, external)
                elapsed = time.perf_counter() - start
                if time.time() > self.deadline or elapsed > self.settings.node_timeout_seconds:
                    raise TimeoutError('deadline_exceeded_after_execution')
                hashes = [('contract', checksum(node.contract())), ('execution_config', self.config_sha256),
                          ('request', request_sha256), ('response', checksum(response if response else value)),
                          ('output', checksum(value))]
                hashes.extend((k, checksum(v)) for k, v in external.items())
                artifact = Artifact(node.identity, version, node.kind, 'rq0-v0.4:' + node.identity,
                                    canonical(value), parents, parents, Provenance(tuple(hashes), True, True,
                                    'Complete supplied-input provenance; mock response, not deterministic LLM purity or cognitive causality'))
                candidate = self.registry.append(artifact)
                claim.transition('completed', status='success', artifact=asdict(artifact), artifact_sha256=checksum(asdict(artifact)),
                                 response=response, measured_seconds=elapsed, measured_transport_seconds=transport_seconds, actual_usage=None,
                                 simulated_usage={k: response[k] for k in ('prompt_tokens', 'completion_tokens', 'reasoning_tokens')}
                                 if response else None)
                self.registry = candidate
                self.regenerated.append(node.identity)
                return artifact
            except BaseException as error:
                state = 'uncertain' if sending and isinstance(error, (KeyboardInterrupt, SystemExit, TimeoutError)) else 'completed' if sending else 'local_failure'
                claim.transition(state, status='error', identity=node.identity, version=version, phase=self.phase,
                                 execution_kind=node.execution, request_sha256=request_sha256,
                                 request=request, context=getattr(error, 'report', context),
                                 error_kind=type(error).__name__, reason=str(error) if isinstance(error, ValueError) else type(error).__name__,
                                 response=response, actual_usage=None,
                                 measured_transport_seconds=transport_seconds,
                                 measured_seconds=time.perf_counter() - start)
                raise

    def run(self):
        status, error, assembly, verification, nodes = 'complete', None, None, None, []
        verification_seconds = 0.0
        try:
            for node in initial_nodes():
                nodes.append(node)
                self._node(node)
            segments = self.registry.current()['segments'].value()['data']
            if self.initial.history and [s['id'] for s in segments['segments']] != [
                    s['id'] for s in self.initial.current()['segments'].value()['data']['segments']]:
                raise ValueError('topology_change_requires_new_construction')
            planned = initial_nodes() + segment_nodes(segments)
            graph = [n.contract() for n in planned]
            graph_path = self.directory / 'graph.json'
            if graph_path.exists():
                if canonical(strict_json(graph_path.read_text())) != canonical(graph):
                    raise ValueError('graph_configuration_drift')
            else:
                write_exclusive(graph_path, graph)
            self.graph_sha256 = checksum(graph)
            for node in planned[2:]:
                nodes.append(node)
                self._node(node)
            assembly = assemble(self.registry)
            # Independent event: verification is never billed as producer inference.
            row = self._row('operational_verification', 1)
            latest, _ = self.ledger.inspect(row)
            verification_key = checksum([assembly, self.config_sha256])
            if latest is None:
                with self.ledger.claim(row, 'operational_verification') as claim:
                    claim.transition('sending', phase='verification', execution_kind='operational_verifier',
                                     request_sha256=verification_key, measured_dispatches=0, simulated_dispatches=0)
                    try:
                        verification_start = time.perf_counter()
                        result = verify(parse_direct_v2(assembly['direct'], expected_days=self.registry.current()['specification'].value()['days']),
                                        query=self.sources['query'], reference_text=self.sources['reference_information'],
                                        schedule=tuple(Event(**e) for e in assembly['schedule']))
                        verification_seconds = time.perf_counter() - verification_start
                        mapped = []
                        for finding in result.findings:
                            if not set(finding.scope) <= assembly['aliases'].keys():
                                raise ValueError('unbound_verifier_scope')
                            scope = {i for alias in finding.scope for i in assembly['aliases'][alias]}
                            if finding.check == 'timing':
                                scope.update(n.identity for n in nodes if n.kind == 'calendar')
                            mapped.append(dict(**asdict(finding), artifact_scope=sorted(scope)))
                        verification = jsonable(dict(**asdict(result), state=result.state.value, mapped_findings=mapped,
                                                measured_seconds=verification_seconds, official_success='NOT_EVALUATED'))
                        claim.transition('completed', status='success', verification=verification, measured_seconds=verification_seconds)
                    except BaseException as failure:
                        claim.transition('uncertain', status='error', error_kind=type(failure).__name__)
                        raise
            elif latest.get('request_sha256') != verification_key or latest['state'] != 'completed':
                raise ValueError('verification_ledger_mismatch')
            elif latest.get('status') != 'success':
                raise ValueError('previous_verification_failed')
            else:
                verification = latest['verification']
        except (Exception, KeyboardInterrupt, SystemExit) as failure:
            status, error = 'blocked_or_error', dict(kind=type(failure).__name__,
                                                    reason=str(failure) if isinstance(failure, (ValueError, LedgerError)) else type(failure).__name__)
        events = self._records()
        sends = [e for e in events if e['state'] == 'sending' and e.get('execution_kind') == 'mock_llm']
        latest = {e['row_index']: e for e in events}
        attempted = [latest[e['row_index']] for e in sends]
        simulated_usage = {k: sum((e.get('response') or {}).get(k) or 0 for e in attempted)
                           for k in ('prompt_tokens', 'completion_tokens', 'reasoning_tokens')}
        known_subtotals = dict(simulated_usage)
        unknown_usage = {k: sum((e.get('response') or {}).get(k) is None for e in attempted)
                         for k in simulated_usage}
        simulated_usage = {k: None if unknown_usage[k] else v for k, v in simulated_usage.items()}
        phase_costs = {}
        for phase in (*PHASES, 'verification'):
            phase_sends = [e for e in events if e['state'] == 'sending' and e.get('phase') == phase]
            ends = [latest[e['row_index']] for e in phase_sends]
            phase_costs[phase] = dict(execution_attempts=len(phase_sends),
                                     simulated_dispatches=sum(e.get('execution_kind') == 'mock_llm' for e in phase_sends),
                                     api_calls=0, actual_server_usage=None,
                                     measured_seconds_known_subtotal=sum(e.get('measured_seconds') or 0 for e in ends),
                                     unknown_duration_events=sum(e.get('measured_seconds') is None for e in ends),
                                     blocked_before_send=sum(e['state'] == 'local_failure' and e.get('phase') == phase for e in latest.values()))
        return dict(status=status, error=error, mode='mock_only', phase=self.phase,
                    initial_sha256=checksum(asdict(self.initial)), configuration=self.config,
                    invalidation=asdict(self.invalid), registry=asdict(self.registry),
                    graph=[n.contract() for n in nodes], assembly=assembly, verification=verification,
                    regenerated=self.regenerated, replayed_completed=self.replayed,
                    reused=sorted(set(self.initial.current()) - set(self.invalid.identities)) if status == 'complete' else None,
                    events=events, costs=dict(api_calls=0, simulated_dispatches=len(sends),
                    measured_wall_seconds=time.perf_counter() - self.start, actual_server_usage=None,
                    simulated_usage=simulated_usage, simulated_unknown_usage_events=unknown_usage,
                    simulated_usage_known_subtotals=known_subtotals,
                    construction_or_repair_phase=self.phase, verification_seconds=verification_seconds,
                    modeled_latency_seconds=sum(e['response']['modeled_latency_seconds'] for e in attempted if e.get('response')),
                    measured_transport_seconds_known_subtotal=sum(e.get('measured_transport_seconds') or 0 for e in attempted),
                    measured_transport_unknown_events=sum(e.get('measured_transport_seconds') is None for e in attempted),
                    input_admission_units=sum(e['input_admission_units'] for e in sends),
                    reserved_output_units=len(sends) * self.settings.max_output_tokens,
                    by_phase=phase_costs,
                    retry=0, concurrency=1), official_success='NOT_EVALUATED')
