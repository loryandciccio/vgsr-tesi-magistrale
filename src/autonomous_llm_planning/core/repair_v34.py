"""Versioned repair with strict budget progress and retirement of unchanged closures.

The v3.0-v3.3 engines keep their frozen sources for historical replay.
The episode derives from v3.0 with explicit progress and stagnation rules.
"""
from dataclasses import asdict
import time

from ..instrumented_planning import checksum
from ..ledger import LedgerError
from ..rq0_v4_contracts import restore_registry
from ..rq0_v7_campaign import admission_units
from .repair import outcome, symptoms, transitions
from .repair_best import _Discarded, _content, score
from .repair_v30 import MAX_ATTEMPTS
from .repair_v33 import DeterministicProducerEngine

VERSION = 'core-repair-v3.4-strict-progress'


class ProgressRepairEngine(DeterministicProducerEngine):
    version = VERSION

    def build_protocol(self, prepared, s0, arm, *, qualification=False, wallet_calls=12):
        protocol = super().build_protocol(prepared, s0, arm, qualification=qualification,
                                          wallet_calls=wallet_calls)
        if hasattr(self.engine.transport, 'model'):
            from ..adapters.travelplanner.campaign_transport_v3 import reasoning
            protocol.update(thinking_requested=reasoning(self.engine.transport.model),
                            retry='one attested pre-send connection retry', max_attempts_per_call=2)
        return dict(protocol, version=VERSION, protocol_id=f'{self.a.protocol_prefix}repair-v34-{arm}',
                    policy=dict(protocol['policy'], corrections=self.a.correction_policy))

    def score(self, report, unknown_by_construction):
        return getattr(self.a, 'repair_score', score)(report, unknown_by_construction)

    def _episode(self, io, prepared, protocol, s0, exchange):
        a, e = self.a, self.engine
        transport = e.transport
        public = prepared['public']
        arm = protocol['arm']
        ubc = a.unknown_by_construction
        registry = restore_registry(s0['snapshot'])
        initial_report = report = a.verify(registry, public)
        best_registry, best_report, best_round = registry, report, 0
        io.put('initial.json', [asdict(x) for x in registry.history])
        deadline = io.phase(protocol['wallet']['seconds'])
        started = time.monotonic()
        records, rounds, trace = [], [], [dict(calls=0, score=list(self.score(report, ubc)), outcome=outcome(report, ubc))]
        calls = 0; status = 'completed'; error_kind = None; stop = None
        retired = set(registry.current())
        last = None; attempts = {}; rnd = 0
        try:
            while True:
                registry, report = best_registry, best_report
                graph = e.graph(registry, True)
                if outcome(report, ubc) == 'RECOVERED':
                    stop = 'recovered'; break
                ranked = self.candidates(arm, report, registry, graph, public)
                chosen, why = self._choose(ranked, protocol['wallet']['calls']-calls, attempts)
                if chosen is None:
                    stop = why; break
                rnd += 1
                key = tuple(chosen['targets']); attempts[key] = attempts.get(key, 0)+1
                invalid = set(chosen['invalid'])
                order = [n for n in graph if n.identity in invalid]
                needed = [n for n in order if self.engine.is_generative(n)]
                pending = {n.identity for n in order}
                regenerated = []; dispatched = 0
                common = dict(round=rnd, candidate=chosen, rank=ranked.index(chosen), candidates_considered=len(ranked),
                              attempt=attempts[key])
                try:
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
                            context, payload = a.context_for(node, registry, graph, pending-{node.identity})
                            feedback = a.feedback_for(node, report, registry, graph, rnd)
                            if payload is not None:
                                feedback = dict(feedback, sibling_context=payload)
                            previous = self._previous_attempt(node, last)
                            if previous is not None:
                                feedback = dict(feedback, previous_attempt=previous)
                            request = e.request_for(node, registry, public, feedback, suffix=a.repair_suffix(node),
                                                    fresh=self._inputs_fresh(node, context, pending-{node.identity}))
                            io.put(stem+'-request.json', request)
                            calls += 1; dispatched += 1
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
                                                  validator_reason=str(error) if kind == 'invalid_output' else None,
                                                  context=list(context), seconds=time.monotonic()-attempt_started)
                                    record = io.put(stem+'-failure.json', record)
                                    claim.transition('uncertain' if uncertain else 'completed', status='error',
                                                     error_kind=kind, record_sha256=checksum(record))
                                    records.append(record)
                                    if kind == 'invalid_output':
                                        raise _Discarded(node.identity, str(error), _content(response)) from None
                                    raise transport.HTTPSAttemptError(kind, uncertain=uncertain) from None
                        if record['request'] is None:
                            record = io.put(stem+'-record.json', record)
                        records.append(record); registry = registry.append(art)
                        pending.discard(node.identity); regenerated.append(node.identity)
                except _Discarded as discarded:
                    last = dict(round=rnd, reason='invalid_output', identity=discarded.identity,
                                validator_reason=discarded.reason, output=discarded.output)
                    rounds.append(dict(common, regenerated=regenerated, generative_calls=dispatched,
                                       planned_generative_calls=len(needed), decision='discarded_invalid_output',
                                       invalid_identity=discarded.identity, validator_reason=discarded.reason,
                                       best_round=best_round, outcome=outcome(best_report, ubc), transitions=None))
                    trace.append(dict(calls=calls, score=list(self.score(best_report, ubc)), outcome=outcome(best_report, ubc)))
                    continue
                if [n.identity for n in e.graph(registry, True)] != [n.identity for n in graph]:
                    raise ValueError('topology_change_unsupported')
                a.assert_fresh(registry)
                report = a.verify(registry, public)
                new_score, best_score = self.score(report, ubc), self.score(best_report, ubc)
                strict = getattr(a, 'strict_repair_progress', False)
                accepted = new_score < best_score if strict else new_score <= best_score
                delta = transitions(best_report, report)
                if getattr(a, 'retire_unchanged_closures', False):
                    unchanged = self.unchanged(registry, best_registry, chosen['invalid'])
                    common['unchanged_closure'] = unchanged
                    retired_candidates = [c for c in ranked if unchanged and c['invalid'] == chosen['invalid']]
                    common['retired_equivalent_candidates'] = [c['targets'] for c in retired_candidates]
                    for candidate in retired_candidates:
                        attempts[tuple(candidate['targets'])] = MAX_ATTEMPTS
                if accepted:
                    if new_score < best_score:
                        attempts = {}  # attempt counts restart only after a strict improvement
                    best_registry, best_report, best_round, last = registry, report, rnd, None
                else:
                    worse = set(delta['regressions'])|set(delta['new_fails'])|set(delta['evidence_lost'])|set(delta['unknown_to_fail'])
                    last = dict(round=rnd, reason='no_strict_progress' if strict and new_score == best_score else 'mandatory_checks_got_worse',
                                worsened=[dict(id=f['id'], state=f['state'], scope=f['scope'], evidence=f['evidence'],
                                               symptom_producers=f['symptom_producers'])
                                          for f in symptoms(report, ubc) if f['id'] in worse])
                rounds.append(dict(common, regenerated=regenerated, generative_calls=len(needed),
                                   decision='accepted' if accepted else 'rejected', score=list(new_score),
                                   best_round=best_round, outcome=outcome(report, ubc), transitions=delta))
                trace.append(dict(calls=calls, score=list(self.score(best_report, ubc)), outcome=outcome(best_report, ubc)))
        except BaseException as error:
            if isinstance(error, LedgerError) and str(error.kind).startswith('replay_'):
                raise
            status = 'error'; stop = 'error'
            error_kind = error.kind if isinstance(error, transport.HTTPSAttemptError) else 'local_failure:'+type(error).__name__
        registry = best_registry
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
        recovered_at = next((t['calls'] for t in trace if t['outcome'] == 'RECOVERED'), None)
        result = dict(version=VERSION, kind='REPAIR', arm=arm, mode=protocol['mode'], status=status, error=error_kind,
                      stop_reason=stop, protocol_sha256=checksum(protocol), prepared_sha256=checksum(prepared),
                      s0_result_sha256=checksum(s0), rounds=rounds, records=records, best_round=best_round, trace=trace,
                      recovered_at_calls=recovered_at,
                      snapshot=[asdict(x) for x in registry.history], verification=final, export=export,
                      outcome=outcome(final, ubc) if final else 'ERROR', initial_outcome=outcome(initial_report, ubc),
                      transitions=transitions(initial_report, final) if final else None, official_success='NOT_EVALUATED',
                      metrics=dict(calls=calls, dispatches_recorded=len(generated),
                                   actual_model_calls=len(generated) if protocol['mode'] == 'LIVE' else 0,
                                   synthetic_dispatches=len(generated) if protocol['mode'] == 'QUALIFICATION' else 0,
                                   wallet_calls=protocol['wallet']['calls'],
                                   output_reserved=sum(a.caps[r['request']['body']['node']['kind']] for r in generated),
                                   input_units=sum(admission_units(r['request']['payload']['messages']) for r in generated),
                                   regenerated_generative=sum(1 for r in generated if r['artifact']),
                                   regenerated_deterministic=sum(1 for r in records if r['request'] is None),
                                   reused=len(retired-touched), artifacts=len(current_ids), rounds=len(rounds),
                                   accepted_rounds=sum(r['decision'] == 'accepted' for r in rounds),
                                   measured_total_seconds=time.monotonic()-started,
                                   per_call_seconds=[r.get('seconds') for r in generated], **usage))
        return io.put('result.json', result)

    @staticmethod
    def unchanged(registry, previous, identities):
        """Ignore envelope version increments while retaining status and uncertainty."""
        before, after = previous.current(), registry.current()
        for identity in identities:
            if identity not in before or identity not in after:
                return False
            old = {k: v for k, v in before[identity].value().items() if k != 'artifact_version'}
            new = {k: v for k, v in after[identity].value().items() if k != 'artifact_version'}
            if old != new:
                return False
        return True
