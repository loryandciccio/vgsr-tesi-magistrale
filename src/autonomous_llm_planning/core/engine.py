"""Domain-independent two-phase DAG engine (extracted from the RQ0 v1.3 runner).

Semantics are those of ``rq0_v13``: frozen protocol checked against a fresh
rebuild, separate authorization by protocol hash, WAL claim before dispatch, one
attempt per node and no retry, evidence persisted before validation, read-only
replay that recomputes every artifact, report and metric. Benchmark knowledge is
reached only through a :class:`~.adapter.DomainAdapter`.
"""
from dataclasses import asdict
import fcntl
from pathlib import Path
import time

from .. import rq0_v10_transport as default_transport
from ..client import request_payload
from ..config import MODELS
from ..instrumented_planning import canonical, checksum
from ..ledger import Ledger, LedgerError
from ..rq0_v4_contracts import restore_registry, strict_json
from ..rq0_v4_runner import write_exclusive
from ..rq0_v7_campaign import admission_units
from ..task_dag import Artifact, Provenance, Registry

TRANSPORT_ERRORS = ('timeout', 'transport', 'tls', 'tls_configuration', 'redirect', 'http', 'deadline',
                    'response_too_large')


def detached(value):
    return strict_json(canonical(value))


def read_events(directory):
    """Read WAL authority without Ledger.inspect reconciliation or filesystem writes."""
    ledger = Ledger.__new__(Ledger); ledger.directory = Path(directory)/'ledger'
    return ledger._events()


def structural(nodes_, allowed_external=('query', 'reference_information')):
    known = set()
    for n in nodes_:
        if (n.identity in known or len(set(n.parents)) != len(n.parents) or not set(n.parents) <= known
                or not set(n.external) <= set(allowed_external)):
            raise ValueError('structural_dependency_contract')
        known.add(n.identity)
    return dict(state='PASS', order=[n.identity for n in nodes_],
                edges=[[p, n.identity] for n in nodes_ for p in n.parents])


def cumulative(result, parent=None):
    phases = [result['metrics']] + ([parent['metrics']] if parent else [])
    output = {}
    for field in ('attempts_consumed', 'actual_model_calls', 'synthetic_dispatches', 'output_reserved',
                  'input_units_reserved', 'input_tokens', 'output_tokens', 'reasoning_tokens', 'timeouts',
                  'transport_errors', 'measured_total_seconds'):
        values = [m[field] for m in phases]
        output[field] = sum(values) if all(v is not None for v in values) else None
    output['scope'] = 'Physical A+B once; active phase times exclude the authorization/review interval'
    return output


class Engine:
    def __init__(self, adapter, transport=default_transport):
        self.a = adapter
        self.transport = transport

    # Preparation -----------------------------------------------------------
    def check_prepared(self, prepared):
        if prepared != self.a.prepare(prepared['public']):
            raise ValueError('prepared_source_code_or_configuration_drift')

    def is_generative(self, node):
        return node.kind in self.a.caps

    def graph(self, registry, expanded):
        spec = self.a.specification(registry)
        return self.a.nodes(spec, self.a.expansion_input(registry) if expanded else None)

    def producer_label(self, mode, generated):
        if not generated:
            return self.a.version+':deterministic'
        return self.a.version+(':synthetic-fixture' if mode == 'QUALIFICATION' else ':LIVE:'+self.a.model_alias)

    # Artifacts and requests -----------------------------------------------
    def artifact(self, node, value, registry, external, *, request=None, response=None, mode='LIVE',
                 version=1, context=()):
        """``context``: identities read beyond the declared parents (observed edges)."""
        current = registry.current()
        refs = tuple(current[p].ref for p in node.parents)
        observed = refs+tuple(current[c].ref for c in context)
        hashes = [('output', checksum(value)), ('contract', checksum(node.contract()))]
        hashes.extend((k, checksum(v)) for k, v in external.items())
        hashes.extend(('input:'+p, checksum(current[p].value())) for p in node.parents)
        hashes.extend(('context:'+c, checksum(current[c].value())) for c in context)
        if request is not None:
            hashes.extend((('request', checksum(request)), ('response', checksum(response))))
        # Projection provenance is also traced to its generating invocation.
        for p in node.parents:
            invocation = dict(current[p].provenance.sources).get('invocation')
            if invocation:
                hashes.append(('parent_invocation:'+p, invocation))
        if request is not None:
            hashes.append(('invocation', checksum([request, response])))
        return Artifact(node.identity, version, node.kind, self.producer_label(mode, request is not None), canonical(value),
                        refs, observed, Provenance(tuple(hashes), True, True,
                        'All supplied dependencies, not causal reads. Qualification is synthetic, not Qwen evidence.'))

    def request_for(self, node, registry, public, feedback=None, *, suffix='', fresh=None):
        """``fresh`` replaces the global freshness check (repair checks only the node's inputs)."""
        (fresh or self.a.assert_fresh)(registry)
        current = registry.current()
        body = dict(node=node.contract(), version=1, inputs={p: dict(ref=asdict(current[p].ref),
                    sha256=checksum(current[p].value()), value=current[p].value()) for p in node.parents},
                    external={k: public[k] for k in node.external}, feedback=feedback, schema=self.a.schema(node.kind))
        messages = [dict(role='system', content=self.a.prompt+self.a.node_instructions(node, body)+suffix),
                    dict(role='user', content=canonical(body))]
        if admission_units(messages) > self.a.max_input_units_per_node:
            raise ValueError('local_input_units_cap_not_token_bound')
        return detached(dict(body=body, payload=request_payload(MODELS[self.a.model_alias], messages,
                                                                 self.transport.options(self.a.caps[node.kind]))))

    # Protocol --------------------------------------------------------------
    def build_protocol(self, prepared, phase='A', *, parent=None, qualification=False):
        a = self.a
        self.check_prepared(prepared)
        if phase not in ('A', 'B'):
            raise ValueError('unknown_phase')
        registry = restore_registry(prepared['ancestors'])
        parent_binding = None
        if phase == 'B':
            if parent is None or parent['status'] != 'completed' or parent['phase'] != 'A':
                raise ValueError('validated_phase_A_parent_required')
            expected_mode = 'QUALIFICATION' if qualification else 'LIVE'
            if parent['mode'] != expected_mode or parent['prepared_sha256'] != checksum(prepared):
                raise ValueError('parent_mode_or_preparation_mismatch')
            registry = restore_registry(parent['snapshot'])
            a.check_expansion_parent(registry, self.producer_label(expected_mode, True))
            a.assert_fresh(registry)
            parent_binding = dict(result_sha256=checksum(parent), snapshot_sha256=checksum(parent['snapshot']),
                                  protocol_sha256=parent['protocol_sha256'])
        spec = a.specification(registry)
        graph = self.graph(registry, phase == 'B')
        structural(graph)
        present = set(registry.current())
        producers = [n for n in graph if self.is_generative(n) and n.identity not in present]
        maximum = sum(a.caps[n.kind] for n in producers)
        protocol = dict(version=a.version, protocol_id=a.protocol_prefix+phase, phase=phase,
            mode='QUALIFICATION' if qualification else 'LIVE', status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION',
            owner_authorization=None, prepared_sha256=checksum(prepared), code=prepared['code'],
            base_commit=a.base_commit, dataset_sha256=a.dataset_sha256, public_sha256=a.public_sha256(prepared),
            endpoint=a.endpoint, model=a.model_id, temperature=0, thinking_requested='off', hidden_reasoning='UNKNOWN',
            phase_directory=a.live_root_relative+'/'+phase, ledger=a.live_root_relative+'/'+phase+'/ledger',
            parent=parent_binding, producers=[n.contract() for n in producers],
            topology=structural(graph), contracts=prepared['contracts'], prompt_sha256=checksum(a.prompt),
            caps=a.caps, max_calls=len(producers), max_attempts_per_node=1, output_reserved=maximum,
            max_input_units_per_node=a.max_input_units_per_node, input_units_are_tokens_or_bounds=False,
            episode_seconds=len(producers)*self.transport.REQUEST_SECONDS+60, transport=self.transport.settings(),
            remote_limits=dict(input=None, output=None, context=None, counting_policy=None),
            requires_accept_unverified_limits=True, retry=False, downstream_authorized_by_A=False,
            failure_policy=a.failure_policy, official_evaluator=a.official_evaluator, success=a.success)
        protocol.update(a.protocol_domain_fields(spec))
        return detached(protocol)

    def persist_prepare(self, directory, prepared):
        self.check_prepared(prepared)
        directory = Path(directory); directory.mkdir(parents=True, mode=0o700, exist_ok=False)
        write_exclusive(directory/'preparation.json', prepared)
        registry = restore_registry(prepared['ancestors'])
        for node in self.graph(registry, False):
            if self.is_generative(node) and node.identity not in registry.current():
                write_exclusive(directory/(node.identity.replace(':', '_')+'-request.json'),
                                self.request_for(node, registry, prepared['public']))
        write_exclusive(directory/'protocol-A.json', self.build_protocol(prepared))
        write_exclusive(directory/'protocol-B-template.json', dict(version=self.a.version, phase='B',
            status='BLOCKED_PENDING_REAL_A', requires_new_authorization=True, preparation_sha256=checksum(prepared)))

    # Accounting ------------------------------------------------------------
    def metrics(self, records, events, mode, registry, graph, elapsed, report=None):
        sends = [e for e in events if e['state'] == 'sending']
        generated = [r for r in records if r['request'] is not None]
        attempted = [((r['response'] or {}).get('http_request_attempted', True) if r['response'] else
                      (r.get('evidence') or {}).get('http_request_attempted')) for r in generated]
        known_posts = sum(x is True for x in attempted)
        unknown_posts = len(sends)-sum(x is not None for x in attempted)
        live = mode == 'LIVE'
        result = dict(attempts_consumed=len(sends),
                      actual_model_calls=(known_posts if unknown_posts == 0 else None) if live else 0,
                      observed_POST_attempts=known_posts if live else 0, POST_attempts_unknown=unknown_posts if live else 0,
                      synthetic_dispatches=len(sends) if mode == 'QUALIFICATION' else 0,
                      output_reserved=sum(e['output_reserved'] for e in sends),
                      input_units_reserved=sum(e['input_units'] for e in sends),
                      measured_total_seconds=elapsed, input_units_are_tokens=False,
                      per_inference=[dict(identity=r['identity'], seconds=r['seconds'], error=r['error'],
                        http_seconds=(r['response'] or {}).get('http_seconds', r.get('http_seconds')),
                        http_status=(r['response'] or {}).get('http_status', r.get('http_status')),
                        server_usage=(r['response'] or {}).get('reported_usage') if live else None,
                        validation=r['validation']) for r in generated],
                      transport_errors=sum(r['error'] in TRANSPORT_ERRORS for r in generated),
                      timeouts=sum(r['error'] in ('timeout', 'deadline') for r in generated),
                      incomplete_outputs=sum((r['response'] or {}).get('finish_reason') not in (None, 'stop') for r in generated),
                      generative_producers=sum(self.is_generative(n) for n in graph),
                      deterministic_artifacts=sum(':deterministic' in x.producer for x in registry.history),
                      auxiliary_deterministic_artifacts=self.a.auxiliary_deterministic_artifacts,
                      artifacts_validated=len(registry.history), invalidated=0, reused=0, regenerated=0,
                      operational_counts={s: sum(f['state'] == s for f in report['findings'])
                                          for s in ('PASS', 'FAIL', 'UNKNOWN')} if report else None)
        for field in ('input_tokens', 'output_tokens', 'reasoning_tokens'):
            known = [(r['response'] or {}).get(field) for r in generated]
            subtotal = sum(x for x in known if x is not None)
            result[field] = subtotal if live and known and len(known) == len(sends) and all(x is not None for x in known) else None
            result[field+'_known_subtotal'] = subtotal if live else None
            result[field+'_unknown_attempts'] = len(sends)-sum(x is not None for x in known) if live else len(sends)
        return result

    # Execution -------------------------------------------------------------
    def run(self, directory, prepared, protocol, *, parent=None, authorization=None, accept_unverified_limits=False,
            exchange=None):
        """Shared engine; qualification calls never read real credentials."""
        a, transport = self.a, self.transport
        self.check_prepared(prepared)
        qualification = protocol['mode'] == 'QUALIFICATION'
        expected = self.build_protocol(prepared, protocol['phase'], parent=parent, qualification=qualification)
        if qualification and exchange is None or not qualification and exchange is not None:
            raise ValueError('qualification_requires_explicit_synthetic_exchange_only')
        if protocol != expected:
            raise ValueError('frozen_protocol_drift')
        if authorization != checksum(protocol) or accept_unverified_limits is not True:
            raise ValueError('separate_authorization_and_risk_acceptance_required')
        directory = Path(directory)
        directory.mkdir(parents=True, mode=0o700, exist_ok=False)  # never resume/redispatch a consumed phase
        write_exclusive(directory/'protocol.json', protocol)
        write_exclusive(directory/'authorization.json', dict(protocol_sha256=authorization, accept_unverified_limits=True,
                                                              mode=protocol['mode']))
        ledger = Ledger(directory/'ledger')
        registry = restore_registry(parent['snapshot'] if parent else prepared['ancestors'])
        initial = [asdict(x) for x in registry.history]
        write_exclusive(directory/'initial.json', initial)
        phase = protocol['phase']; records = []; started = time.monotonic()
        deadline = time.time()+protocol['episode_seconds']
        write_exclusive(directory/'phase.json', dict(started_unix=time.time(), deadline_unix=deadline))
        graph = self.graph(registry, parent is not None)
        status = 'completed'; error_kind = None
        try:
            for node in graph:
                if node.identity in registry.current():
                    continue
                response = None; request = None; value = None; record = None; attempt_started = time.monotonic()
                external = {k: prepared['public'][k] for k in node.external}
                if time.time() >= deadline:
                    raise transport.HTTPSAttemptError('phase_deadline_before_dispatch')
                stem = directory/node.identity.replace(':', '_')
                if self.is_generative(node):
                    request = self.request_for(node, registry, prepared['public'])
                    if len([r for r in records if r['request'] is not None]) >= protocol['max_calls']:
                        raise ValueError('call_budget_exhausted')
                    write_exclusive(Path(str(stem)+'-request.json'), request)
                    row = int(checksum(node.identity), 16)
                    with ledger.claim(row, node.identity, manifest_sha256=checksum(protocol)) as claim:
                        claim.transition('sending', attempts=1, request=request, request_sha256=checksum(request),
                            authorization_sha256=authorization, mode=protocol['mode'], output_reserved=a.caps[node.kind],
                            input_units=admission_units(request['payload']['messages']), deadline_unix=deadline,
                            actual_server_usage=None, retry=False)
                        try:
                            remaining = min(transport.REQUEST_SECONDS, deadline-time.time())
                            response = (exchange or transport.exchange)(request, remaining)
                            # Evidence survives invalid output, truncation, interruption and later persistence failures.
                            write_exclusive(Path(str(stem)+'-response.json'), response)
                            value = a.validate_output(node, response, registry, prepared['public'])
                            if time.time() > deadline or time.monotonic()-attempt_started > remaining:
                                raise transport.HTTPSAttemptError('deadline', uncertain=True)
                            art = self.artifact(node, value, registry, external, request=request, response=response,
                                                mode=protocol['mode'])
                            record = dict(identity=node.identity, contract=node.contract(), request=request, response=response,
                                          artifact=asdict(art), validation='PASS', error=None,
                                          seconds=time.monotonic()-attempt_started)
                            write_exclusive(Path(str(stem)+'-record.json'), record)
                            claim.transition('completed', status='success', record_sha256=checksum(record),
                                             actual_server_usage=response['reported_usage'] if not qualification else None)
                        except BaseException as error:
                            latest = read_events(directory)[-1]
                            if latest['state'] != 'sending':
                                raise LedgerError('terminal_persistence_failure_replay_only') from None
                            is_http = isinstance(error, transport.HTTPSAttemptError)
                            kind = error.kind if is_http else 'invalid_output' if isinstance(error, ValueError) else 'interrupted_or_persistence'
                            uncertain = error.uncertain if is_http else not isinstance(error, ValueError)
                            evidence = getattr(error, 'evidence', None)
                            record = dict(identity=node.identity, contract=node.contract(), request=request, response=response,
                                          artifact=None, validation='FAIL', error=kind, evidence=evidence,
                                          http_status=getattr(error, 'http_status', None),
                                          http_seconds=getattr(error, 'http_seconds', None),
                                          seconds=time.monotonic()-attempt_started)
                            write_exclusive(Path(str(stem)+'-failure.json'), record)
                            try:
                                claim.transition('uncertain' if uncertain else 'completed', status='error', error_kind=kind,
                                                 record_sha256=checksum(record), evidence=evidence,
                                                 actual_server_usage=(response or {}).get('reported_usage') if not qualification else None)
                            except OSError:
                                raise LedgerError('terminal_persistence_failure_replay_only') from None
                            records.append(record)
                            raise transport.HTTPSAttemptError(kind, uncertain=uncertain) from None
                else:
                    value, external = a.deterministic(node, registry, prepared['public'])
                    art = self.artifact(node, value, registry, external)
                    record = dict(identity=node.identity, contract=node.contract(), request=None, response=None,
                                  artifact=asdict(art), validation='PASS', error=None,
                                  seconds=time.monotonic()-attempt_started)
                    write_exclusive(Path(str(stem)+'-record.json'), record)
                records.append(record); registry = registry.append(art)
            # A ends here. Expanding B requires a new freeze and authorization.
            if phase == 'B':
                a.assert_fresh(registry)
        except BaseException as error:
            if isinstance(error, OSError) or isinstance(error, LedgerError) and error.kind == 'terminal_persistence_failure_replay_only':
                raise LedgerError('persistence_failure_replay_only') from None
            status = 'error'
            error_kind = error.kind if isinstance(error, transport.HTTPSAttemptError) else 'local_or_persistence_failure'
        report = None; export = None
        try:
            if status == 'completed' and phase == 'B':
                report, export, files = a.finalize(registry, prepared['public'])
                for name, value in files.items():
                    write_exclusive(directory/name, value)
            if status == 'completed' and time.time() > deadline:
                raise TimeoutError
        except BaseException:
            status = 'error'; error_kind = 'finalization_or_deadline_failure'; report = None; export = None
        result = dict(version=a.version, phase=phase, mode=protocol['mode'], status=status, error=error_kind,
                      prepared_sha256=checksum(prepared), protocol_sha256=checksum(protocol), initial_sha256=checksum(initial),
                      snapshot=[asdict(x) for x in registry.history], records=records, verification=report, export=export,
                      official_success='NOT_EVALUATED', structural=structural(graph),
                      metrics=self.metrics(records, read_events(directory), protocol['mode'], registry, graph,
                                           time.monotonic()-started, report))
        result['cumulative_metrics'] = cumulative(result, parent)
        write_exclusive(directory/'result.json', result)
        return detached(result)

    def execute(self, prepared, protocol, *, authorized_protocol_sha256=None, accept_unverified_limits=False):
        """Only public live entry. Authorization is an operator gate, not a signature."""
        self.check_prepared(prepared)
        if protocol.get('mode') != 'LIVE' or protocol.get('phase') not in ('A', 'B'):
            raise ValueError('live_A_or_B_protocol_required')
        if authorized_protocol_sha256 != checksum(protocol) or accept_unverified_limits is not True:
            raise ValueError('separate_authorization_and_risk_acceptance_required')
        root = self.a.live_root
        parent = self.replay(root/'A', prepared) if protocol['phase'] == 'B' else None
        if protocol != self.build_protocol(prepared, protocol['phase'], parent=parent):
            raise ValueError('frozen_protocol_drift')
        # One cooperative process for both phases, independent of credential concurrency.
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        with (root/'execution.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LedgerError('concurrency_one_required') from None
            return self.run(root/protocol['phase'], prepared, protocol, parent=parent,
                            authorization=authorized_protocol_sha256, accept_unverified_limits=True)

    # Replay ----------------------------------------------------------------
    def replay(self, directory, prepared):
        """Read-only reconstruction. Never creates a ledger, looks up secrets or dispatches."""
        a = self.a
        self.check_prepared(prepared); directory = Path(directory)
        protocol = strict_json((directory/'protocol.json').read_text())
        parent = self.replay(directory.parent/'A', prepared) if protocol['phase'] == 'B' else None
        if protocol != self.build_protocol(prepared, protocol['phase'], parent=parent,
                                           qualification=protocol['mode'] == 'QUALIFICATION'):
            raise LedgerError('replay_protocol_drift')
        auth = strict_json((directory/'authorization.json').read_text())
        if auth != dict(protocol_sha256=checksum(protocol), accept_unverified_limits=True, mode=protocol['mode']):
            raise LedgerError('replay_authorization_drift')
        initial = parent['snapshot'] if parent else prepared['ancestors']
        if strict_json((directory/'initial.json').read_text()) != initial:
            raise LedgerError('replay_initial_drift')
        registry = restore_registry(initial); records = []
        graph = self.graph(registry, parent is not None)
        events = read_events(directory); latest = {e['row_index']: e for e in events}
        for node in graph:
            if node.identity in registry.current():
                continue
            prefix = directory/node.identity.replace(':', '_')
            good = Path(str(prefix)+'-record.json'); bad = Path(str(prefix)+'-failure.json')
            event = latest.get(int(checksum(node.identity), 16))
            if self.is_generative(node):
                expected_request = self.request_for(node, registry, prepared['public'])
                request_path = Path(str(prefix)+'-request.json')
                if request_path.exists() and strict_json(request_path.read_text()) != expected_request:
                    raise LedgerError('replay_request_drift')
                if event and event['state'] in ('claimed', 'local_failure'):
                    break
                if event:
                    if (event.get('request') != expected_request or event.get('request_sha256') != checksum(expected_request)
                            or event.get('authorization_sha256') != checksum(protocol) or event.get('mode') != protocol['mode']
                            or event.get('attempts') != 1 or event.get('manifest_sha256') != checksum(protocol)):
                        raise LedgerError('replay_WAL_drift')
                if bad.exists():
                    if event and event['state'] == 'sending':
                        break  # forensic failure file without a durable terminal receipt
                    record = strict_json(bad.read_text())
                    if not event or event.get('record_sha256') != checksum(record) or event.get('status') != 'error':
                        raise LedgerError('replay_failure_drift')
                    if record['request'] != expected_request:
                        raise LedgerError('replay_failed_request_drift')
                    response_path = Path(str(prefix)+'-response.json')
                    if response_path.exists() and strict_json(response_path.read_text()) != record['response']:
                        raise LedgerError('replay_failed_response_drift')
                    records.append(record); break
                if not good.exists() or not event or event.get('status') != 'success':
                    break  # crash/sending is consumed and remains an incomplete observation
                record = strict_json(good.read_text())
                if event.get('record_sha256') != checksum(record) or record['request'] != expected_request:
                    raise LedgerError('replay_invocation_drift')
                if strict_json(Path(str(prefix)+'-response.json').read_text()) != record['response']:
                    raise LedgerError('replay_response_drift')
                value = a.validate_output(node, record['response'], registry, prepared['public'])
                expected = self.artifact(node, value, registry, {k: prepared['public'][k] for k in node.external},
                                         request=expected_request, response=record['response'], mode=protocol['mode'])
            else:
                if not good.exists():
                    break
                record = strict_json(good.read_text())
                value, external = a.deterministic(node, registry, prepared['public'])
                expected = self.artifact(node, value, registry, external)
            if record['contract'] != detached(node.contract()) or record['artifact'] != detached(asdict(expected)):
                raise LedgerError('replay_artifact_provenance_drift')
            registry = registry.append(expected); records.append(record)
        path = directory/'result.json'
        if not path.exists():
            consumed = any(e['state'] in ('sending', 'completed', 'uncertain') for e in events)
            return dict(status='incomplete_consumed' if consumed else 'incomplete_not_dispatched', phase=protocol['phase'],
                        mode=protocol['mode'], snapshot=[asdict(x) for x in registry.history], events=events,
                        api_calls_on_replay=0)
        result = strict_json(path.read_text())
        if result['snapshot'] != detached([asdict(x) for x in registry.history]) or result['records'] != records:
            raise LedgerError('replay_snapshot_or_records_drift')
        if (result['prepared_sha256'] != checksum(prepared) or result['protocol_sha256'] != checksum(protocol)
                or result['initial_sha256'] != checksum(initial) or result['phase'] != protocol['phase']
                or result['mode'] != protocol['mode'] or result['structural'] != structural(graph)):
            raise LedgerError('replay_result_drift')
        report = None
        if result['status'] not in ('completed', 'error') or (result['status'] == 'completed' and result['error'] is not None):
            raise LedgerError('replay_terminal_status_drift')
        if result['status'] == 'error' and not result['error']:
            raise LedgerError('replay_missing_failure_reason')
        if result['status'] == 'completed':
            if set(registry.current()) != {n.identity for n in graph}:
                raise LedgerError('replay_incomplete_success')
            a.assert_fresh(registry)
            if protocol['phase'] == 'B':
                report, export, files = a.finalize(registry, prepared['public'])
                if (result['verification'] != report or result['export'] != export
                        or any(strict_json((directory/name).read_text()) != value for name, value in files.items())):
                    raise LedgerError('replay_verification_export_or_repair_drift')
        expected_metrics = self.metrics(records, events, protocol['mode'], registry, graph,
                                        result['metrics']['measured_total_seconds'], report)
        if result.get('cumulative_metrics') != cumulative(result, parent):
            raise LedgerError('replay_cumulative_metrics_drift')
        if result['metrics'] != expected_metrics:
            raise LedgerError('replay_metrics_drift')
        return result
