"""Candidate-based selective repair with cost-aware ordering (v3.0, phase B: RQ0-RQ3).

One episode = one arm. It starts from an isolated copy of a sealed failed state S0
and runs under a wallet of model calls that is identical for every arm. Each round:

1. compute the candidate interventions of the arm from the operational report of the
   current best state (never the official evaluator);
2. order them with the arm's policy;
3. dispatch the first candidate that fits the remaining wallet and has not reached
   ``MAX_ATTEMPTS`` attempts since the last strict score improvement;
4. regenerate its conservative invalidation closure Inv(I) in topological order
   (sibling context, feedback and previous-attempt feedback as in v2.5);
5. re-verify and accept iff the score (mandatory FAIL count, blocking UNKNOWN count)
   is not worse than the best state, as in v2.4.

The episode stops at RECOVERED, when no target can be localized, when the candidates
are exhausted, or when the wallet cannot cover any remaining candidate.

Arms (candidates / order):

* ``R0`` the single candidate {all repairable generative producers};
* ``R1`` the single candidate {union of the producers owning blocking findings};
* ``R3`` single producers and pairs inside the support of each blocking finding (owners
  of its scope plus generative ancestors, adapter ``candidate_support``), with U(I) > 0;
  fixed order (size, topological position);
* ``R4`` the R3 candidates after deterministic screening (adapter ``screen``), ordered
  by P0: U(I) descending, then the fixed order;
* ``R5`` the same candidates and screening as R4, ordered by P1: U(I)/(C(I)+EPSILON)
  descending, then the fixed order.

Here U(I) is the number of blocking findings whose scope meets Inv(I) and that
screening does not exclude (R3: no screening). C(I) is the number of generative
producers in Inv(I), i.e. exactly the model calls the candidate costs. R4 and R5
differ only in the order.

After every round the result records the cumulative calls and the best state's score
and outcome (anytime trace). Quality at a smaller budget b is therefore read from a
single run without re-execution. Replay re-derives everything from persisted files.
Files of v2.0-v2.5 are not modified.
"""
from dataclasses import asdict
from itertools import combinations
from pathlib import Path
import time

from ..instrumented_planning import checksum
from ..ledger import LedgerError
from ..rq0_v4_contracts import restore_registry, strict_json
from ..rq0_v7_campaign import admission_units
from .engine import detached, read_events
from .repair import _Checker, _Writer, outcome, symptoms, transitions
from .repair_best import _Discarded, _content, score
from .repair_best_v25 import DiagnosedBestStateRepairEngine

VERSION = 'core-repair-v3.0-candidates-cost-aware'
ARMS = {'R0': dict(candidates='all_repairable', screening=False, order='single'),
        'R1': dict(candidates='symptom_union', screening=False, order='single'),
        'R3': dict(candidates='support_singles_and_pairs', screening=False, order='fixed'),
        'R4': dict(candidates='support_singles_and_pairs', screening=True, order='P0'),
        'R5': dict(candidates='support_singles_and_pairs', screening=True, order='P1')}
EPSILON = 0.5
MAX_ATTEMPTS = 2
POLICY = dict(
    utility='U(I) = number of blocking findings whose scope meets Inv(I), not excluded by screening (R3: no screening)',
    cost='C(I) = number of generative producers in the conservative closure Inv(I) = model calls of the candidate',
    P0='U descending; tie: candidate size, then topological positions', P1=f'U/(C+{EPSILON}) descending; same tie',
    admission='first candidate in order with C <= remaining wallet and fewer than '
              f'{MAX_ATTEMPTS} attempts since the last strict score improvement; identical rule for every arm',
    acceptance='score(new) <= score(best), lexicographic (FAIL count, blocking UNKNOWN count); deliver the best state',
    pairs='pairs only inside the support of one blocking finding')


def candidate_key(entry):
    return (len(entry['targets']), entry['positions'])


class CandidateRepairEngine(DiagnosedBestStateRepairEngine):
    """Adapter hooks beyond v2.5: ``repairable(node)``, ``candidate_support(finding, registry, graph)``,
    ``screen(finding, targets, invalid, registry, public)`` and ``construction_verify(registry, public)``."""
    version = VERSION

    def repairable(self, graph):
        return {n.identity for n in graph if self.engine.is_generative(n) and self.a.repairable(n)}

    def candidates(self, arm, report, registry, graph, public):
        """Ordered candidate list of ``arm`` on the current state (deterministic)."""
        a, ubc = self.a, self.a.unknown_by_construction
        rule = ARMS[arm]
        blocking = symptoms(report, ubc)
        if not blocking:
            return []
        repairable = self.repairable(graph)
        position = {n.identity: i for i, n in enumerate(graph)}
        if rule['candidates'] == 'all_repairable':
            sets = [frozenset(repairable)]
        elif rule['candidates'] == 'symptom_union':
            union = frozenset({p for f in blocking for p in f['symptom_producers']} & repairable)
            sets = [union] if union else []
        else:
            seen = set()
            for f in blocking:
                support = sorted(set(a.candidate_support(f, registry, graph)) & repairable, key=position.get)
                for size in (1, 2):
                    for combo in combinations(support, size):
                        seen.add(frozenset(combo))
            sets = list(seen)
        out = []
        for targets in sets:
            ordered = sorted(targets, key=position.get)
            invalid = a.invalidation(registry, ordered, graph)
            cost = sum(1 for n in graph if n.identity in invalid and self.engine.is_generative(n))
            meets = [f for f in blocking if set(f['scope']) & invalid]
            useful = [f for f in meets if a.screen(f, frozenset(ordered), invalid, registry, public)] if rule['screening'] else meets
            if rule['order'] != 'single' and not useful:
                continue
            out.append(dict(targets=ordered, positions=tuple(position[t] for t in ordered), invalid=sorted(invalid),
                            cost=cost, utility=len(useful), findings=sorted(f['id'] for f in useful),
                            screened_out=sorted(f['id'] for f in meets if f not in useful)))
        if rule['order'] == 'P0':
            out.sort(key=lambda e: (-e['utility'],)+candidate_key(e))
        elif rule['order'] == 'P1':
            out.sort(key=lambda e: (-e['utility']/(e['cost']+EPSILON),)+candidate_key(e))
        else:
            out.sort(key=candidate_key)
        return [dict(e, positions=list(e['positions'])) for e in out]

    def build_protocol(self, prepared, s0, arm, *, qualification=False, wallet_calls=12):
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
        if a.construction_verify(registry, prepared['public']) != s0['verification']:
            raise ValueError('s0_report_drift')
        report = a.verify(registry, prepared['public'])
        graph = e.graph(registry, True)
        ranked = self.candidates(arm, report, registry, graph, prepared['public'])
        cap = max(a.caps[n.kind] for n in graph if n.identity in self.repairable(graph))
        directory = f'{a.repair_root_relative}/{arm}'
        return detached(dict(version=VERSION, adapter_version=a.version, repair_version=getattr(a, 'repair_version', None),
            protocol_id=f'{a.protocol_prefix}repair-v30-{arm}', kind='REPAIR', arm=arm, arm_rule=ARMS[arm], policy=POLICY,
            mode=expected_mode, status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', prepared_sha256=checksum(prepared),
            code=prepared['code'], model=a.model_id, endpoint=a.endpoint, temperature=0, thinking_requested='off',
            s0=dict(result_sha256=checksum(s0), snapshot_sha256=checksum(s0['snapshot']), protocol_sha256=s0['protocol_sha256'],
                    construction_report_sha256=checksum(s0['verification']), report_sha256=checksum(report),
                    verifier=report['version'], outcome=outcome(report, a.unknown_by_construction)),
            initial_candidates=ranked, wallet=dict(calls=wallet_calls, output_reserved=wallet_calls*cap,
                                                   seconds=wallet_calls*e.transport.REQUEST_SECONDS+60,
                                                   transfer_between_arms=False, rule='identical for every arm'),
            unknown_by_construction=a.unknown_by_construction_declaration,
            feedback=dict(source='operational verifier of the current best state only', official_evaluator_used=False,
                          rule=a.feedback_rule, previous_attempt='v2.5 rule after a rejected or discarded round'),
            context=True, repair_suffix_sha256=checksum(a.repair_suffix(None)), phase_directory=directory,
            ledger=directory+'/ledger', retry=False, max_attempts_per_call=1, transport=e.transport.settings(),
            success='RECOVERED: no mandatory FAIL and no UNKNOWN outside unknown_by_construction.',
            official_evaluator='External offline scoring of the frozen final export of every arm; never feedback.'))

    def _choose(self, ranked, remaining, attempts):
        tried = [c for c in ranked if attempts.get(tuple(c['targets']), 0) >= MAX_ATTEMPTS]
        open_ = [c for c in ranked if c not in tried]
        if not ranked:
            return None, 'no_localizable_target'
        if not open_:
            return None, 'candidates_exhausted'
        fitting = [c for c in open_ if c['cost'] <= remaining]
        return (fitting[0], None) if fitting else (None, 'wallet_insufficient_for_candidates')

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
        records, rounds, trace = [], [], [dict(calls=0, score=list(score(report, ubc)), outcome=outcome(report, ubc))]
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
                    trace.append(dict(calls=calls, score=list(score(best_report, ubc)), outcome=outcome(best_report, ubc)))
                    continue
                if [n.identity for n in e.graph(registry, True)] != [n.identity for n in graph]:
                    raise ValueError('topology_change_unsupported')
                a.assert_fresh(registry)
                report = a.verify(registry, public)
                accepted = score(report, ubc) <= score(best_report, ubc)
                delta = transitions(best_report, report)
                if accepted:
                    if score(report, ubc) < score(best_report, ubc):
                        attempts = {}  # attempt counts restart only after a strict improvement
                    best_registry, best_report, best_round, last = registry, report, rnd, None
                else:
                    worse = set(delta['regressions'])|set(delta['new_fails'])|set(delta['evidence_lost'])|set(delta['unknown_to_fail'])
                    last = dict(round=rnd, reason='mandatory_checks_got_worse',
                                worsened=[dict(id=f['id'], state=f['state'], scope=f['scope'], evidence=f['evidence'],
                                               symptom_producers=f['symptom_producers'])
                                          for f in symptoms(report, ubc) if f['id'] in worse])
                rounds.append(dict(common, regenerated=regenerated, generative_calls=len(needed),
                                   decision='accepted' if accepted else 'rejected', score=list(score(report, ubc)),
                                   best_round=best_round, outcome=outcome(report, ubc), transitions=delta))
                trace.append(dict(calls=calls, score=list(score(best_report, ubc)), outcome=outcome(best_report, ubc)))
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

    def run(self, prepared, protocol, s0, *, authorization=None, exchange=None, directory=None):
        a = self.a
        qualification = protocol['mode'] == 'QUALIFICATION'
        expected = self.build_protocol(prepared, s0, protocol['arm'], qualification=qualification,
                                       wallet_calls=protocol['wallet']['calls'])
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
                                           wallet_calls=protocol['wallet']['calls']):
            raise LedgerError('replay_protocol_drift')
        auth = strict_json((directory/'authorization.json').read_text())
        if auth != dict(protocol_sha256=checksum(protocol), mode=protocol['mode']):
            raise LedgerError('replay_authorization_drift')
        events = read_events(directory)
        sends = [(ev['experiment_id'], ev['request_sha256']) for ev in events if ev['state'] == 'sending']
        result = self._episode(_Checker(directory), prepared, protocol, s0, None)
        derived = [(f"r{r['round']}:{r['identity']}", checksum(r['request'])) for r in result['records']
                   if r['request'] is not None]
        if sends != derived:
            raise LedgerError('replay_WAL_drift')
        return result


__all__ = ('ARMS', 'EPSILON', 'MAX_ATTEMPTS', 'POLICY', 'VERSION', 'CandidateRepairEngine')
