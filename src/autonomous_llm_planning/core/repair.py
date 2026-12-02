"""Domain-independent repair episodes on a sealed failed state S0 (RQ2, v2.0).

One episode = one arm, started from an isolated copy of the same S0 snapshot, with
the same operational feedback rule and an identical wallet. Arms differ only in
which producers are regenerated and whether sibling context is read:

* ``R0``   global replanning: every generative producer;
* ``R1``   union of the producers owning certifiable FAIL/UNKNOWN symptoms, with context;
* ``R1-nc`` same targets as R1, without sibling context (ablation of dependencies);
* ``RU``   first generative producer upstream of the R1 targets (v0.8 rule).

Invalidation is conservative (adapter closure over declared and observed edges)
and every invalidated producer is regenerated in topological order, projections
included. Sibling context is restricted to artifacts already final in this round
and recorded as observed edges, so freshness holds without global fallback.

A round is executed only if all of its generative calls fit in the remaining
wallet; otherwise the episode stops with ``wallet_insufficient_for_round``. The
official evaluator is never consulted. Replay re-derives every request, artifact,
report and the result from the persisted files, without writes or dispatch.
"""
from dataclasses import asdict
from pathlib import Path
import time

from ..instrumented_planning import checksum
from ..ledger import Ledger, LedgerError
from ..rq0_v4_contracts import restore_registry, strict_json
from ..rq0_v4_runner import write_exclusive
from ..rq0_v7_campaign import admission_units
from .engine import Engine, detached, read_events

VERSION = 'core-repair-v2.0'
ARMS = {'R0': dict(selector='all_generative', context=True),
        'R1': dict(selector='symptom_union', context=True),
        'R1-nc': dict(selector='symptom_union', context=False),
        'RU': dict(selector='first_upstream_generative', context=True)}
TIMING_KEYS = frozenset(('seconds', 'measured_total_seconds', 'started_unix', 'deadline_unix', 'http_seconds'))


def untimed(value):
    if isinstance(value, dict):
        return {k: untimed(v) for k, v in value.items() if k not in TIMING_KEYS}
    if isinstance(value, list):
        return [untimed(v) for v in value]
    return value


def outcome(report, unknown_by_construction):
    """RECOVERED: no mandatory FAIL and no UNKNOWN outside the pre-declared by-construction set."""
    mandatory = [f for f in report['findings'] if f['mandatory']]
    if any(f['state'] == 'FAIL' for f in mandatory):
        return 'FAIL'
    if any(f['state'] == 'UNKNOWN' and not unknown_by_construction(f['id']) for f in mandatory):
        return 'UNKNOWN'
    return 'RECOVERED'


def symptoms(report, unknown_by_construction):
    """Certifiable mandatory findings that block recovery."""
    return [f for f in report['findings'] if f['mandatory'] and (
        f['state'] == 'FAIL' or f['state'] == 'UNKNOWN' and not unknown_by_construction(f['id']))]


def transitions(before, after):
    old = {f['id']: f['state'] for f in before['findings'] if f['mandatory']}
    new = {f['id']: f['state'] for f in after['findings'] if f['mandatory']}
    pairs = [(i, old.get(i), new.get(i)) for i in sorted(set(old) | set(new))]
    return dict(resolved=sorted(i for i, x, y in pairs if x == 'FAIL' and y == 'PASS'),
                fail_to_unknown=sorted(i for i, x, y in pairs if x == 'FAIL' and y == 'UNKNOWN'),
                regressions=sorted(i for i, x, y in pairs if x == 'PASS' and y == 'FAIL'),
                new_fails=sorted(i for i, x, y in pairs if x is None and y == 'FAIL'),
                evidence_lost=sorted(i for i, x, y in pairs if x == 'PASS' and y == 'UNKNOWN'),
                unknown_to_pass=sorted(i for i, x, y in pairs if x == 'UNKNOWN' and y == 'PASS'),
                unknown_to_fail=sorted(i for i, x, y in pairs if x == 'UNKNOWN' and y == 'FAIL'),
                persisting_fails=sorted(i for i, x, y in pairs if x == 'FAIL' and y == 'FAIL'),
                counts_before={s: sum(v == s for v in old.values()) for s in ('PASS', 'FAIL', 'UNKNOWN')},
                counts_after={s: sum(v == s for v in new.values()) for s in ('PASS', 'FAIL', 'UNKNOWN')})


def select(arm, report, registry, graph, generative, unknown_by_construction):
    rule = ARMS[arm]['selector']
    if rule == 'all_generative':
        return sorted(generative)
    owners = sorted({p for f in symptoms(report, unknown_by_construction) for p in f['symptom_producers']} & generative)
    if rule == 'symptom_union':
        return owners
    parents = registry.parents(); upstream = set()
    for target in owners:
        frontier, seen = set(parents[target]), set()
        while frontier and not frontier & generative:
            seen |= frontier
            frontier = {p for i in frontier for p in parents[i]}-seen
        upstream |= frontier & generative
    return sorted(upstream)


class _Writer:
    replay = False

    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=False)  # never resume a consumed episode
        self.ledger = Ledger(self.directory/'ledger')

    def put(self, name, value):
        write_exclusive(self.directory/name, value)
        return detached(value)

    def phase(self, seconds):
        deadline = time.time()+seconds
        self.put('phase.json', dict(started_unix=time.time(), deadline_unix=deadline))
        return deadline

    def expired(self, deadline):
        return time.time() >= deadline

    def exchange(self, exchange, request, remaining, stem):
        return exchange(request, remaining)

    def claim(self, row, identity, manifest):
        return self.ledger.claim(row, identity, manifest_sha256=manifest)


class _Checker:
    """Replay IO: every write must equal the persisted file up to measured timing."""
    replay = True

    def __init__(self, directory):
        self.directory = Path(directory)

    def put(self, name, value):
        path = self.directory/name
        if not path.exists():
            raise LedgerError('replay_missing_file:'+name)
        stored = strict_json(path.read_text())
        if untimed(stored) != untimed(detached(value)):
            raise LedgerError('replay_drift:'+name)
        return stored

    def phase(self, seconds):
        return self.put('phase.json', dict(started_unix=0, deadline_unix=0))['deadline_unix']

    def expired(self, deadline):
        return False

    def exchange(self, exchange, request, remaining, stem):
        response = self.directory/(stem+'-response.json')
        failure = self.directory/(stem+'-failure.json')
        if response.exists():
            return strict_json(response.read_text())
        if failure.exists():
            from .. import rq0_v10_transport as transport
            record = strict_json(failure.read_text())
            raise transport.HTTPSAttemptError(record['error'], uncertain=False)
        raise LedgerError('replay_missing_response:'+stem)

    class _Claim:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def transition(self, *args, **kwargs):
            return None

    def claim(self, row, identity, manifest):
        return self._Claim()


class RepairEngine:
    """Repair episodes for one adapter. The adapter must also implement the repair hooks:
    ``unknown_by_construction``, ``invalidation``, ``feedback_for``, ``context_for``,
    ``repair_suffix`` and ``repair_root``."""

    def __init__(self, adapter, transport=None):
        self.engine = Engine(adapter, transport) if transport else Engine(adapter)
        self.a = adapter

    def generative(self, graph):
        return {n.identity for n in graph if self.engine.is_generative(n)}

    def build_protocol(self, prepared, s0, arm, *, qualification=False, max_rounds=2):
        a, e = self.a, self.engine
        e.check_prepared(prepared)
        if arm not in ARMS:
            raise ValueError('unknown_arm')
        expected_mode = 'QUALIFICATION' if qualification else 'LIVE'
        if s0['status'] != 'completed' or s0['phase'] != 'B' or s0['mode'] != expected_mode or not s0['export']:
            raise ValueError('completed_phase_B_state_required')
        if s0['prepared_sha256'] != checksum(prepared):
            raise ValueError('s0_preparation_mismatch')
        registry = restore_registry(s0['snapshot']); a.assert_fresh(registry)
        report = a.verify(registry, prepared['public'])
        if report != s0['verification']:
            raise ValueError('s0_report_drift')
        graph = e.graph(registry, True)
        generative = self.generative(graph)
        targets = select(arm, report, registry, graph, generative, a.unknown_by_construction)
        calls = len(generative)
        reserved = sum(a.caps[n.kind] for n in graph if n.identity in generative)
        directory = f'{a.repair_root_relative}/{arm}'
        return detached(dict(version=VERSION, adapter_version=a.version, protocol_id=f'{a.protocol_prefix}repair-{arm}',
            kind='REPAIR', arm=arm, arm_rule=ARMS[arm], mode=expected_mode,
            status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', prepared_sha256=checksum(prepared),
            code=prepared['code'], model=a.model_id, endpoint=a.endpoint, temperature=0, thinking_requested='off',
            s0=dict(result_sha256=checksum(s0), snapshot_sha256=checksum(s0['snapshot']),
                    protocol_sha256=s0['protocol_sha256'], report_sha256=checksum(report),
                    outcome=outcome(report, a.unknown_by_construction)),
            initial_targets=targets, max_rounds=max_rounds,
            wallet=dict(calls=calls, output_reserved=reserved,
                        seconds=calls*e.transport.REQUEST_SECONDS+60, transfer_between_arms=False),
            unknown_by_construction=a.unknown_by_construction_declaration,
            feedback=dict(source='operational verifier of the current state only', official_evaluator_used=False,
                          rule=a.feedback_rule),
            context=ARMS[arm]['context'], repair_suffix_sha256=checksum(a.repair_suffix(None)),
            phase_directory=directory, ledger=directory+'/ledger', retry=False, max_attempts_per_call=1,
            transport=e.transport.settings(),
            success='RECOVERED: no mandatory FAIL and no UNKNOWN outside unknown_by_construction.',
            official_evaluator='External offline scoring of the frozen final export of every arm; never feedback.'))

    # Episode ---------------------------------------------------------------
    def _inputs_fresh(self, node, context, pending):
        def check(registry):
            current = registry.current()
            for identity in tuple(node.parents)+tuple(context):
                if identity in pending:
                    raise ValueError('repair_input_pending')
                for ref in current[identity].declared+current[identity].observed:
                    if current[ref.identity].version != ref.version:
                        raise ValueError('repair_input_stale')
        return check

    def _episode(self, io, prepared, protocol, s0, exchange):
        a, e = self.a, self.engine
        transport = e.transport
        public = prepared['public']
        arm = protocol['arm']
        registry = restore_registry(s0['snapshot'])
        initial_report = report = a.verify(registry, public)
        io.put('initial.json', [asdict(x) for x in registry.history])
        deadline = io.phase(protocol['wallet']['seconds'])
        started = time.monotonic()
        records, rounds = [], []
        calls = 0; status = 'completed'; error_kind = None; stop = 'max_rounds'
        retired = set(registry.current())  # identities that existed in S0
        try:
            for rnd in range(1, protocol['max_rounds']+1):
                graph = e.graph(registry, True)
                if outcome(report, a.unknown_by_construction) == 'RECOVERED':
                    stop = 'recovered'; break
                generative = self.generative(graph)
                targets = select(arm, report, registry, graph, generative, a.unknown_by_construction)
                if not targets:
                    stop = 'no_localizable_target'; break
                invalid = a.invalidation(registry, targets, graph)
                order = [n for n in graph if n.identity in invalid]
                needed = [n for n in order if self.engine.is_generative(n)]
                if calls+len(needed) > protocol['wallet']['calls']:
                    stop = 'wallet_insufficient_for_round'; break
                pending = {n.identity for n in order}
                regenerated = []
                for node in order:
                    current = registry.current()
                    version = current[node.identity].version+1 if node.identity in current else 1
                    stem = f'r{rnd}_'+node.identity.replace(':', '_')
                    attempt_started = time.monotonic()
                    if io.expired(deadline):
                        raise transport.HTTPSAttemptError('phase_deadline_before_dispatch')
                    if not self.engine.is_generative(node):
                        value, external = a.deterministic(node, registry, public)
                        art = e.artifact(node, value, registry, external, version=version)
                        record = dict(round=rnd, identity=node.identity, version=version, request=None, response=None,
                                      artifact=asdict(art), validation='PASS', error=None)
                    else:
                        context, payload = (a.context_for(node, registry, graph, pending-{node.identity})
                                            if protocol['context'] else ((), None))
                        feedback = a.feedback_for(node, report, registry, graph, rnd)
                        if payload is not None:
                            feedback = dict(feedback, sibling_context=payload)
                        request = e.request_for(node, registry, public, feedback, suffix=a.repair_suffix(node),
                                                fresh=self._inputs_fresh(node, context, pending-{node.identity}))
                        io.put(stem+'-request.json', request)
                        calls += 1
                        external = {k: public[k] for k in node.external}
                        response = None
                        with io.claim(int(checksum(f'{rnd}:{node.identity}'), 16), f'r{rnd}:{node.identity}',
                                      checksum(protocol)) as claim:
                            claim.transition('sending', attempts=1, request_sha256=checksum(request),
                                             authorization_sha256=checksum(protocol), mode=protocol['mode'],
                                             output_reserved=a.caps[node.kind],
                                             input_units=admission_units(request['payload']['messages']),
                                             deadline_unix=deadline, retry=False)
                            try:
                                remaining = min(transport.REQUEST_SECONDS, deadline-time.time())
                                response = io.exchange(exchange or transport.exchange, request, remaining, stem)
                                if not io.replay:
                                    io.put(stem+'-response.json', response)
                                value = a.validate_output(node, response, registry, public)
                                art = e.artifact(node, value, registry, external, request=request, response=response,
                                                 mode=protocol['mode'], version=version, context=context)
                                record = dict(round=rnd, identity=node.identity, version=version, request=request,
                                              response=response, artifact=asdict(art), validation='PASS', error=None,
                                              context=list(context), seconds=time.monotonic()-attempt_started)
                                record = io.put(stem+'-record.json', record)
                                claim.transition('completed', status='success', record_sha256=checksum(record))
                            except BaseException as error:
                                is_http = isinstance(error, transport.HTTPSAttemptError)
                                kind = error.kind if is_http else 'invalid_output' if isinstance(error, ValueError) else 'interrupted_or_persistence'
                                uncertain = error.uncertain if is_http else not isinstance(error, ValueError)
                                record = dict(round=rnd, identity=node.identity, version=version, request=request,
                                              response=response, artifact=None, validation='FAIL', error=kind,
                                              context=list(context), seconds=time.monotonic()-attempt_started)
                                record = io.put(stem+'-failure.json', record)
                                claim.transition('uncertain' if uncertain else 'completed', status='error',
                                                 error_kind=kind, record_sha256=checksum(record))
                                records.append(record)
                                raise transport.HTTPSAttemptError(kind, uncertain=uncertain) from None
                    if record['request'] is None:
                        record = io.put(stem+'-record.json', record)
                    records.append(record); registry = registry.append(art)
                    pending.discard(node.identity); regenerated.append(node.identity)
                if [n.identity for n in e.graph(registry, True)] != [n.identity for n in graph]:
                    raise ValueError('topology_change_unsupported_in_v2_0')
                a.assert_fresh(registry)
                before = report
                report = a.verify(registry, public)
                rounds.append(dict(round=rnd, targets=targets, invalidated=sorted(invalid), regenerated=regenerated,
                                   generative_calls=len(needed), outcome=outcome(report, a.unknown_by_construction),
                                   transitions=transitions(before, report)))
            else:
                if outcome(report, a.unknown_by_construction) == 'RECOVERED':
                    stop = 'recovered'
        except BaseException as error:
            if isinstance(error, LedgerError) and str(error.kind).startswith('replay_'):
                raise
            status = 'error'; stop = 'error'
            error_kind = error.kind if isinstance(error, transport.HTTPSAttemptError) else 'local_failure:'+type(error).__name__
        final = None; export = None
        if status == 'completed':
            final, export, files = a.finalize(registry, public)
            for name, value in files.items():
                io.put(name, value)
        current_ids = set(registry.current())
        touched = {r['identity'] for r in records if r['artifact']}
        generated = [r for r in records if r['request'] is not None]
        usage = {}
        for field in ('input_tokens', 'output_tokens', 'reasoning_tokens'):
            known = [(r['response'] or {}).get(field) for r in generated]
            usage[field] = (sum(known) if known and all(x is not None for x in known) else None) if protocol['mode'] == 'LIVE' else None
        result = dict(version=VERSION, kind='REPAIR', arm=arm, mode=protocol['mode'], status=status, error=error_kind,
                      stop_reason=stop, protocol_sha256=checksum(protocol), prepared_sha256=checksum(prepared),
                      s0_result_sha256=checksum(s0), rounds=rounds, records=records,
                      snapshot=[asdict(x) for x in registry.history], verification=final, export=export,
                      outcome=outcome(final, a.unknown_by_construction) if final else 'ERROR',
                      initial_outcome=outcome(initial_report, a.unknown_by_construction),
                      transitions=transitions(initial_report, final) if final else None,
                      official_success='NOT_EVALUATED',
                      metrics=dict(calls=calls, dispatches_recorded=len(generated),
                                   actual_model_calls=len(generated) if protocol['mode'] == 'LIVE' else 0,
                                   synthetic_dispatches=len(generated) if protocol['mode'] == 'QUALIFICATION' else 0,
                                   wallet_calls=protocol['wallet']['calls'],
                                   output_reserved=sum(a.caps[r['request']['body']['node']['kind']] for r in generated),
                                   input_units=sum(admission_units(r['request']['payload']['messages']) for r in generated),
                                   regenerated_generative=sum(1 for r in generated if r['artifact']),
                                   regenerated_deterministic=sum(1 for r in records if r['request'] is None),
                                   reused=len(retired-touched), artifacts=len(current_ids),
                                   rounds=len(rounds), measured_total_seconds=time.monotonic()-started,
                                   per_call_seconds=[r.get('seconds') for r in generated],
                                   **usage))
        return io.put('result.json', result)

    def run(self, prepared, protocol, s0, *, authorization=None, exchange=None, directory=None):
        a = self.a
        qualification = protocol['mode'] == 'QUALIFICATION'
        expected = self.build_protocol(prepared, s0, protocol['arm'], qualification=qualification,
                                       max_rounds=protocol['max_rounds'])
        if protocol != expected:
            raise ValueError('frozen_protocol_drift')
        if qualification and exchange is None or not qualification and exchange is not None:
            raise ValueError('qualification_requires_explicit_synthetic_exchange_only')
        if authorization != checksum(protocol):
            raise ValueError('separate_authorization_required')
        if not qualification and directory is not None:
            raise ValueError('live_directory_is_fixed_by_protocol')
        root = Path(directory) if directory else a.repair_root/protocol['arm']
        io = _Writer(root)
        io.put('protocol.json', protocol)
        io.put('authorization.json', dict(protocol_sha256=authorization, mode=protocol['mode']))
        io.put('s0-binding.json', dict(result_sha256=checksum(s0), protocol_sha256=s0['protocol_sha256']))
        return self._episode(io, prepared, protocol, s0, exchange)

    def replay(self, directory, prepared, s0):
        directory = Path(directory)
        protocol = strict_json((directory/'protocol.json').read_text())
        if protocol != self.build_protocol(prepared, s0, protocol['arm'], qualification=protocol['mode'] == 'QUALIFICATION',
                                           max_rounds=protocol['max_rounds']):
            raise LedgerError('replay_protocol_drift')
        auth = strict_json((directory/'authorization.json').read_text())
        if auth != dict(protocol_sha256=checksum(protocol), mode=protocol['mode']):
            raise LedgerError('replay_authorization_drift')
        events = read_events(directory)
        sends = [(e['experiment_id'], e['request_sha256']) for e in events if e['state'] == 'sending']
        result = self._episode(_Checker(directory), prepared, protocol, s0, None)
        derived = [(f"r{r['round']}:{r['identity']}", checksum(r['request'])) for r in result['records']
                   if r['request'] is not None]
        if sends != derived:
            raise LedgerError('replay_WAL_drift')
        return result
