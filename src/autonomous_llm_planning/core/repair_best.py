"""Domain-independent repair episodes with best-state acceptance (v2.4).

``core.repair`` (v2.0) always continues from, and delivers, the last state. On the
live v2.3 cohort the second round resolved 15 mandatory FAILs but introduced 18
regressions, so the delivered state was often worse than after round 1. This
engine keeps every v2.0 rule (arms, selectors, conservative invalidation,
sibling context, wallet check per round, no official evaluator) and changes only
which state a round starts from and which state is delivered:

* after a complete round the new state is **accepted** iff its score is not worse
  than the best state so far, score = (mandatory FAIL count, blocking UNKNOWN
  count) compared lexicographically; otherwise the round is **rejected**;
* a model output rejected by the adapter's validator (``invalid_output``) no
  longer ends the episode: the round is **discarded** at that node, without
  dispatching the rest of the round;
* every round starts from the best state, and the best state is finalized;
* after a rejected or discarded round, every producer regenerated in the next
  round receives ``feedback.previous_attempt``: why the attempt was discarded,
  the worsened findings that list the producer among their symptom producers,
  and, for the producer whose output was invalid, its output and the
  validator's reason code. Requests therefore differ from the rejected ones.

Scores come from the adapter's operational verifier only. Transport,
credential and persistence errors still end the episode with ``status='error'``.
Versions stay contiguous: a discarded artifact never enters the registry.
v2.0 files are not modified; replay re-derives everything from persisted files.
"""
from dataclasses import asdict
import time

from ..instrumented_planning import checksum
from ..ledger import LedgerError
from ..rq0_v4_contracts import restore_registry, strict_json
from ..rq0_v7_campaign import admission_units
from .repair import RepairEngine, outcome, select, symptoms, transitions

VERSION = 'core-repair-v2.4-best-state'
ACCEPTANCE = dict(
    rule='accept a complete round iff score(new) <= score(best), lexicographic; start every round from and deliver the best state',
    score='(mandatory FAIL count, mandatory UNKNOWN count outside unknown_by_construction)',
    invalid_output='discard the round at the invalid node; continue with the next round if the wallet allows',
    feedback='previous_attempt for every producer regenerated after a rejected or discarded round')


def score(report, unknown_by_construction):
    blocking = symptoms(report, unknown_by_construction)
    fails = sum(f['state'] == 'FAIL' for f in blocking)
    return (fails, len(blocking)-fails)


class _Discarded(Exception):
    def __init__(self, identity, reason, output):
        super().__init__(identity)
        self.identity, self.reason, self.output = identity, reason, output


def _content(response):
    try:
        return strict_json((response or {}).get('content') or 'null')
    except ValueError:
        return (response or {}).get('content')


class BestStateRepairEngine(RepairEngine):
    version = VERSION

    def build_protocol(self, prepared, s0, arm, *, qualification=False, max_rounds=2):
        protocol = super().build_protocol(prepared, s0, arm, qualification=qualification, max_rounds=max_rounds)
        per_round = protocol['wallet']
        calls = per_round['calls']*max_rounds
        return dict(protocol, version=VERSION, repair_version=getattr(self.a, 'repair_version', None), acceptance=ACCEPTANCE, wallet=dict(
            calls=calls, output_reserved=per_round['output_reserved']*max_rounds,
            seconds=calls*self.engine.transport.REQUEST_SECONDS+60, transfer_between_arms=False,
            rule='max_rounds x generative producers, identical for every arm'))

    def _previous_attempt(self, node, last):
        if last is None:
            return None
        attempt = dict(round=last['round'], discarded_because=last['reason'],
                       note='That attempt was discarded and the plan was restored to the best state; '
                            'produce a different correction that avoids what made it worse.')
        if last['reason'] == 'invalid_output':
            if last['identity'] == node.identity:
                attempt.update(your_rejected_output=last['output'], validator_reason=last['validator_reason'])
            else:
                attempt.update(invalid_producer=last['identity'])
        else:
            attempt['worsened_findings'] = [f for f in last['worsened'] if node.identity in f['symptom_producers']]
        return attempt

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
        records, rounds = [], []
        calls = 0; status = 'completed'; error_kind = None; stop = 'max_rounds'
        retired = set(registry.current())
        last = None  # the last rejected/discarded round, for feedback
        try:
            for rnd in range(1, protocol['max_rounds']+1):
                registry, report = best_registry, best_report
                graph = e.graph(registry, True)
                if outcome(report, ubc) == 'RECOVERED':
                    stop = 'recovered'; break
                generative = self.generative(graph)
                targets = select(arm, report, registry, graph, generative, ubc)
                if not targets:
                    stop = 'no_localizable_target'; break
                invalid = a.invalidation(registry, targets, graph)
                order = [n for n in graph if n.identity in invalid]
                needed = [n for n in order if self.engine.is_generative(n)]
                if calls+len(needed) > protocol['wallet']['calls']:
                    stop = 'wallet_insufficient_for_round'; break
                pending = {n.identity for n in order}
                regenerated = []; dispatched = 0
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
                            context, payload = (a.context_for(node, registry, graph, pending-{node.identity})
                                                if protocol['context'] else ((), None))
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
                    rounds.append(dict(round=rnd, targets=targets, invalidated=sorted(invalid), regenerated=regenerated,
                                       generative_calls=dispatched, planned_generative_calls=len(needed),
                                       decision='discarded_invalid_output', invalid_identity=discarded.identity,
                                       validator_reason=discarded.reason, best_round=best_round,
                                       outcome=outcome(best_report, ubc), transitions=None))
                    continue
                if [n.identity for n in e.graph(registry, True)] != [n.identity for n in graph]:
                    raise ValueError('topology_change_unsupported_in_v2_0')
                a.assert_fresh(registry)
                report = a.verify(registry, public)
                accepted = score(report, ubc) <= score(best_report, ubc)
                delta = transitions(best_report, report)
                if accepted:
                    best_registry, best_report, best_round, last = registry, report, rnd, None
                else:
                    worse = set(delta['regressions'])|set(delta['new_fails'])|set(delta['evidence_lost'])|set(delta['unknown_to_fail'])
                    last = dict(round=rnd, reason='mandatory_checks_got_worse',
                                worsened=[dict(id=f['id'], state=f['state'], scope=f['scope'], evidence=f['evidence'],
                                               symptom_producers=f['symptom_producers'])
                                          for f in symptoms(report, ubc) if f['id'] in worse])
                rounds.append(dict(round=rnd, targets=targets, invalidated=sorted(invalid), regenerated=regenerated,
                                   generative_calls=len(needed), decision='accepted' if accepted else 'rejected',
                                   score=list(score(report, ubc)), best_round=best_round,
                                   outcome=outcome(report, ubc), transitions=delta))
            else:
                if outcome(best_report, ubc) == 'RECOVERED':
                    stop = 'recovered'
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
        result = dict(version=VERSION, kind='REPAIR', arm=arm, mode=protocol['mode'], status=status, error=error_kind,
                      stop_reason=stop, protocol_sha256=checksum(protocol), prepared_sha256=checksum(prepared),
                      s0_result_sha256=checksum(s0), rounds=rounds, records=records, best_round=best_round,
                      snapshot=[asdict(x) for x in registry.history], verification=final, export=export,
                      outcome=outcome(final, ubc) if final else 'ERROR',
                      initial_outcome=outcome(initial_report, ubc),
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
                                   rounds=len(rounds), accepted_rounds=sum(r['decision'] == 'accepted' for r in rounds),
                                   measured_total_seconds=time.monotonic()-started,
                                   per_call_seconds=[r.get('seconds') for r in generated],
                                   **usage))
        return io.put('result.json', result)
