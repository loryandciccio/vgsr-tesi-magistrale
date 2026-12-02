"""End-to-end episode and campaign, identical for every benchmark.

Per instance: requirements (extracted and grounded, or given by the context) ->
for each construction condition (``direct`` = one-call baseline B0, or a DAG
strategy) -> verification -> for each repair arm from the same initial state
(``global`` or a selective selector, optionally ``+fallback``) -> export.
Every phase records model calls and input/output units. The official evaluator,
when a benchmark has one, runs afterwards on the exports and never feeds repair.
"""
from collections import Counter, defaultdict
from contextlib import nullcontext
import json

from .export import export
from .model import Meter
from .planner import Planner
from .repair import global_repair, repair
from .historical_v2 import repair_historical
from .verify import objective_value, score, verify

CONDITIONS = ('direct', 'none', 'guards', 'chain', 'auto')
ARMS = ('global', 'coverage', 'cost_aware', 'ratio', 'cost_aware+fallback')
# Opt-in arms, never silently substitute the existing cost_aware/ratio baselines.
HISTORICAL_ARMS = {'R4-P0': 'P0', 'R5-P1': 'P1'}
# 'legacy' is byte-compatible with the historical baselines. 'kernel_v1' judges
# every state (construction and every arm, Global included) by the trusted
# kernel and builds S0 identically whatever arms are requested.
PROTOCOLS = ('legacy', 'kernel_v1')
# How a model decision's prompt context is recorded (applies to S0 and repair alike):
# 'conservative' = functional input (any upstream change invalidates the suffix);
# 'selective'    = evidence only, inputs are the declared DAG reads (Phase 3).
CLOSURE_MODES = {'conservative': 'observed', 'selective': 'evidence'}


class _ModelAliasGuard:
    """Reject reuse of model identities, including familiar transport wrappers.

    Distinct Python objects are only a necessary condition for isolation:
    neither seed equivalence nor hidden remote state can be proved here.
    """

    def __init__(self):
        self.seen = []

    @staticmethod
    def objects(model):
        stack, found = [model], []
        names = ('model', '_model', 'backend', '_backend', 'inner',
                 '_inner', 'wrapped', '_wrapped', 'delegate', 'client', 'policy', 'send')
        while stack:
            obj = stack.pop()
            if obj is None or any(obj is seen for seen in found):
                continue
            found.append(obj)
            for name in names:
                try:
                    child = getattr(obj, name, None)
                except Exception:
                    continue
                if child is not None and child is not obj and (
                        hasattr(child, 'complete') or hasattr(child, 'send')
                        or (name == 'policy' and callable(child))):
                    stack.append(child)
        return found

    def register(self, model, phase):
        if model is None:
            raise ValueError('isolated model factory returned None: ' + phase)
        parts = self.objects(model)
        if any(obj is prior for obj in parts for prior in self.seen):
            raise ValueError('model factory reused a model/backend object: ' + phase)
        # Keep strong references: id() reuse after garbage collection must not
        # produce a false independence result.
        self.seen.extend(parts)


def _delta(meter, before):
    now = meter.snapshot()
    return dict(calls=now['total_calls'] - before['total_calls'], units_in=now['units_in'] - before['units_in'],
                units_out=now['units_out'] - before['units_out'])


def _answer_rules(bench):
    """The benchmark's answer-reading rules (``read_gold`` in the manifest, inline or module:attr)."""
    rules = (getattr(bench, 'manifest', None) or {}).get('read_gold')
    if isinstance(rules, str):
        from .coderef import resolve
        rules = resolve(rules)
    return rules


def _delivery(bench):
    """The benchmark's delivery check (``delivery`` in the manifest: ``view`` and ``expect``,
    each ``module:attr``), or None (A5-C-06)."""
    d = (getattr(bench, 'manifest', None) or {}).get('delivery')
    if not d:
        return None
    from .coderef import resolve
    view, expect = resolve(d['view']), resolve(d['expect'])
    if not callable(view) or not callable(expect):
        raise ValueError('delivery view and expect must be functions')
    return view, expect


def _state(bench, run, plan, findings, protocol='legacy'):
    s = score(findings)
    extra = {}
    if protocol == 'kernel_v1':
        from .kernel_bridge import summary, verdict_for
        extra['kernel'] = summary(verdict_for(bench.spec, run, plan))
        rules = _answer_rules(bench)
        if rules is not None:
            from .export import roundtrip
            extra['export_roundtrip'] = roundtrip(bench.spec, run.catalogs, run.reqs, plan,
                                                  bench.export_template, rules, _delivery(bench))
    return dict(**extra,score=list(s), no_fail=s[0] == 0, operational_pass=s == (0, 0),
                objective=objective_value(bench.spec, run.catalogs, run.reqs, plan),
                fails=sorted(f.ident for f in findings if f.state == 'FAIL' and f.hard),
                unknown=sorted(f.ident for f in findings if f.state == 'UNKNOWN' and f.hard),
                export=export(bench.spec, run.catalogs, run.reqs, plan, bench.export_template))


def run_episode(bench, instance, model, conditions=CONDITIONS, arms=ARMS, max_rounds=3, call_budget=None,
                improve_rounds=2, *, historical_round_limit=12, integration_context='off',
                audit_for_instance=None, condition_model_factory=None,
                arm_model_factory=None, _model_alias_guard=None,
                protocol='legacy', qualification=None, closure_mode='conservative',
                repair_search=None, feedback='labels', reuse_repeats=False,
                candidates='advisory', construction='greedy', construction_budget=None,
                objective_search='first', empty_choice='never'):
    from .planner import (CANDIDATE_MODES, CONSTRUCTION_MODES, EMPTY_CHOICE_MODES, FEEDBACK_MODES,
                          OBJECTIVE_SEARCH_MODES)
    if feedback not in FEEDBACK_MODES:
        raise ValueError(f'feedback must be one of {FEEDBACK_MODES}')
    if candidates not in CANDIDATE_MODES:
        raise ValueError(f'candidates must be one of {CANDIDATE_MODES}')
    if construction not in CONSTRUCTION_MODES:
        raise ValueError(f'construction must be one of {CONSTRUCTION_MODES}')
    if construction != 'greedy' and construction_budget is None:
        raise ValueError('a search construction needs a construction_budget')
    if objective_search not in OBJECTIVE_SEARCH_MODES:
        raise ValueError(f'objective_search must be one of {OBJECTIVE_SEARCH_MODES}')
    if objective_search != 'first' and construction == 'greedy':
        raise ValueError('objective_search needs a search construction (backtrack or search)')
    build = {} if (candidates, construction) == ('advisory', 'greedy') else dict(
        candidates=candidates, construction=construction, construction_budget=construction_budget)
    if objective_search != 'first':   # absent by default: earlier planners are built as before
        build['objective_search'] = objective_search
    if empty_choice not in EMPTY_CHOICE_MODES:
        raise ValueError(f'empty_choice must be one of {EMPTY_CHOICE_MODES}')
    if empty_choice != 'never' and construction == 'greedy':
        raise ValueError('empty_choice needs a search construction (backtrack or search)')
    if empty_choice != 'never':       # absent by default, as objective_search
        build['empty_choice'] = empty_choice
    if not isinstance(reuse_repeats, bool):
        raise ValueError('reuse_repeats must be true or false')
    if protocol not in PROTOCOLS:
        raise ValueError(f'protocol must be one of {PROTOCOLS}')
    if closure_mode not in CLOSURE_MODES:
        raise ValueError(f'closure_mode must be one of {tuple(CLOSURE_MODES)}')
    context_provenance = CLOSURE_MODES[closure_mode]
    # Phase 4 search options for the historical arms (see repair_historical).
    search = dict(repair_search or {})
    unknown_options = set(search) - {'acceptance', 'screening', 'backjump', 'retire_unchanged',
                                     'worsened_feedback', 'guarded_candidates',
                                     'swap_on_collision', 'suffix_escalation'}
    if unknown_options:
        raise ValueError(f'unknown repair_search options: {sorted(unknown_options)}')
    guard = (_model_alias_guard or _ModelAliasGuard()) if (
        arm_model_factory is not None or condition_model_factory is not None
        or _model_alias_guard is not None) else None
    if guard is not None:
        guard.register(model, 'extraction')
    meter = model if isinstance(model, Meter) else Meter(model)
    spec = bench.spec
    before = meter.snapshot()
    extractor = Planner(spec, meter, grounding='kernel' if protocol == 'kernel_v1' else 'legacy')
    reqs, issues = extractor.extract(instance.query, instance.constants)
    extraction = getattr(extractor, 'last_extraction', None)
    extraction_failed = bool(reqs) and all(value is None for value in reqs.values())
    episode = dict(id=instance.id, requirements=reqs, extraction_issues=issues, ingest_issues=instance.issues,
                   shared_cost=_delta(meter, before), extraction_failed=extraction_failed, conditions={})
    if protocol == 'kernel_v1':
        from .kernel_bridge import records_for
        records = records_for(spec, reqs, extraction, instance.query)
        episode['protocol'] = protocol
        episode['requirement_status'] = {n: dict(status=r.status, grounding=r.grounding, issue=r.issue)
                                         for n, r in records.items()}
        episode['s0_depends_on_arms'] = False
    if protocol == 'kernel_v1' or closure_mode != 'conservative':
        episode['closure_mode'] = closure_mode
    if search:
        episode['repair_search'] = search
    if extraction_failed:
        return episode  # an unreadable request must not become a supposedly valid empty plan
    historical_requested = any(arm in HISTORICAL_ARMS for arm in arms)
    if historical_requested:
        # Shared S0 does not imply comparable repair calls when the same
        # stateful model object serves successive policies. Fresh factories
        # avoid cross-arm state leakage, but equivalent seeds/replay remain
        # a separate experimental attestation.
        episode['historical_comparison'] = dict(
            s0_shared_by_arms=True,
            model_state=('distinct_objects_state_unattested' if arm_model_factory is not None
                         else 'shared_uncontrolled'),
            paired_fairness_attested=False)
    for condition in conditions:
        # Optional fresh backend per construction condition. The default
        # shared-model path remains byte-compatible with historic baselines.
        condition_model = (condition_model_factory(condition, instance)
                           if condition_model_factory is not None else None)
        if guard is not None and condition_model_factory is not None:
            guard.register(condition_model, 'construction:' + condition)
        condition_meter = (condition_model if isinstance(condition_model, Meter)
                           else Meter(condition_model)) if condition_model_factory is not None else meter
        before = condition_meter.snapshot()
        # legacy: tracking (and so S0) depends on the requested arms (CE4);
        # kernel_v1: every DAG condition is tracked, whatever the arms.
        tracked = condition != 'direct' and (historical_requested or protocol == 'kernel_v1')
        planner = Planner(spec, condition_meter, 'guards' if condition == 'direct' else condition,
                          track_provenance=tracked, context_provenance=context_provenance,
                          context_mode='off',  # freeze S0 exactly as the legacy construction
                          **(build if condition != 'direct' else {}))
        run = (planner.direct(instance.query, instance.catalogs, reqs) if condition == 'direct'
               else planner.construct(instance.query, instance.catalogs, reqs))
        from .kernel.values import typed_equal
        if extraction is not None and typed_equal(extraction.get('reqs'), run.reqs):
            run.extraction = extraction  # read by the kernel only; never serialized
        findings = verify(spec, run.catalogs, run.reqs, run.plan)
        if run.registry is not None:
            # The operational score must not conceal a contract-invalid S0.
            from .integration_v2 import contract_findings
            findings += contract_findings(run)
        record = dict(construction=dict(**_state(bench, run, run.plan, findings, protocol), cost=_delta(condition_meter, before),
                                        graph=dict(nodes=len(run.graph.nodes), edges=len(run.graph.edges),
                                                   rejected_edges=run.graph.rejected),
                                        node_errors=[e for e in run.events if e.get('errors')],
                                        **({'search': planner.last_search} if planner.last_search else {})),
                      repair={})
        if protocol == 'kernel_v1':
            # the same judge as the final states: Global (and the legacy arms) repair every S0
            # the kernel does not pass, and are skipped only on an S0 it passes
            s0_valid = bool(record['construction']['kernel']['kernel_pass'])
            baseline_repair_eligible = not s0_valid or spec.objective is not None
        else:
            baseline_repair_eligible = score(findings)[0] > 0 or spec.objective is not None
        if baseline_repair_eligible or historical_requested:
            for arm in arms:
                # An already valid S0 is still reportable for R4/R5 (zero calls);
                # never turn on unrelated legacy repair arms as a side effect.
                if not baseline_repair_eligible and arm not in HISTORICAL_ARMS:
                    continue
                # Independent arm backends are opt-in: callers may supply a
                # fresh model or a replay checkpoint for each policy. No model
                # state from a preceding arm is silently shared in this mode.
                arm_model = (arm_model_factory(arm, condition, instance)
                             if arm_model_factory is not None else None)
                if guard is not None and arm_model_factory is not None:
                    guard.register(arm_model, 'repair:' + condition + ':' + arm)
                arm_meter = (arm_model if isinstance(arm_model, Meter)
                             else Meter(arm_model)) if arm_model_factory is not None else condition_meter
                before = arm_meter.snapshot()
                legacy_planner = (planner if arm_model_factory is None and feedback == 'labels' else Planner(
                    spec, arm_meter, 'guards' if condition == 'direct' else condition,
                    prune=planner.prune, track_provenance=planner.track_provenance,
                    context_mode='off', context_provenance=context_provenance, feedback=feedback))
                repeats_before = arm_meter.repeats_served
                scope = arm_meter.reuse_repeats() if reuse_repeats else nullcontext()
                if arm in HISTORICAL_ARMS:
                    if run.registry is None:
                        # A direct/whole-plan call has no per-node artifact history.
                        # Never fabricate a provenance certificate from its output.
                        record['repair'][arm] = dict(
                            status='unsupported_untracked_direct', certified=False,
                            trace=[], cost=_delta(arm_meter, before))
                        continue
                    audit, evidence = (audit_for_instance(bench, instance, run)
                                       if audit_for_instance is not None else (None, None))
                    # Separate repair-only policy: preserve byte-identical
                    # legacy S0 while never using unproved legacy pruning in R4/R5.
                    # guarded_candidates (opt-in): the repair sees the guarded domain in order, as in
                    # the v3.4 TravelPlanner repair; by default the unpruned catalog, as before
                    guarded = bool(search.get('guarded_candidates'))
                    repair_planner = Planner(
                        spec, arm_meter, 'guards' if condition == 'direct' else condition,
                        prune=guarded, track_provenance=True,
                        context_mode=integration_context, context_provenance=context_provenance,
                        feedback=feedback, ordered_candidates=guarded)
                    with scope:
                        result = repair_historical(
                            repair_planner, run, policy=HISTORICAL_ARMS[arm],
                            call_budget=12 if call_budget is None else call_budget,
                            max_rounds=historical_round_limit,
                            audit=audit, evidence=evidence, qualification=qualification,
                            **{k: v for k, v in search.items() if k != 'guarded_candidates'})
                    extra = {}
                    if protocol == 'kernel_v1' and result.certificate is not None:
                        from .kernel_bridge import summary
                        extra = dict(certificate=summary(result.certificate),
                                     qualification_source=result.qualification_source)
                    record['repair'][arm] = dict(
                        **_state(bench, run, result.plan, result.findings, protocol), **extra,
                        cost=_delta(arm_meter, before), trace=result.trace,
                        status=result.status, certified=result.certified,
                        verified_fresh=True, wallet_calls=result.calls,
                        units_are_provider_tokens=False,
                        **({'repeats_served': arm_meter.repeats_served - repeats_before} if reuse_repeats else {}))
                    continue
                with scope:
                    if arm == 'global':
                        result = global_repair(legacy_planner, run, max_rounds, improve_rounds)
                    else:
                        selector, _, extra = arm.partition('+')
                        result = repair(legacy_planner, run, selector, max_rounds, call_budget,
                                        fallback=extra == 'fallback', improve_rounds=improve_rounds)
                record['repair'][arm] = dict(**_state(bench, run, result.plan, result.findings, protocol),
                                             cost=_delta(arm_meter, before), trace=result.trace,
                                             **({'repeats_served': arm_meter.repeats_served - repeats_before}
                                                if reuse_repeats else {}))
        episode['conditions'][condition] = record
    return episode


def summarize(episodes):
    table = defaultdict(lambda: defaultdict(Counter))
    for ep in episodes:
        for cond, rec in ep['conditions'].items():
            c = rec['construction']
            t = table[cond]['construction']
            t['n'] += 1
            t['no_fail'] += c['no_fail']
            t['operational_pass'] += c['operational_pass']
            if 'kernel' in c:
                t['kernel_pass'] += c['kernel']['kernel_pass']
            t['calls'] += c['cost']['calls']
            t['units_in'] += c['cost']['units_in']
            if c.get('objective') is not None:
                t['objective_sum'] += c['objective']
            for arm, r in rec['repair'].items():
                if 'score' not in r:
                    continue  # unsupported direct/historical combination
                a = table[cond][arm]
                a['eligible'] += 1
                a['recovered_no_fail'] += r['no_fail']
                if 'kernel' in r:
                    a['kernel_pass'] += r['kernel']['kernel_pass']
                if 'certified' in r:
                    a['certified'] += r['certified']
                    a['operational_pass'] += r['operational_pass']
                if r.get('objective') is not None:
                    a['objective_sum'] += r['objective']
                    a['objective_changed'] += r['objective'] != c.get('objective')
                a['calls'] += r['cost']['calls']
                a['units_in'] += r['cost']['units_in']
    result = {cond: {k: dict(v) for k, v in arms.items()} for cond, arms in table.items()}
    result['extraction'] = dict(total=len(episodes),
                                failed=sum(bool(ep.get('extraction_failed')) for ep in episodes),
                                eligible=sum(not ep.get('extraction_failed') for ep in episodes))
    return result


def run_campaign(bench, model_factory, limit=None, *, isolate_models=False, **kwargs):
    """Campaign runner with optional independent model instances per arm.

    isolate_models=True obtains independent factory instances for extraction,
    each construction condition and each repair arm. Callers remain responsible
    for equivalent seeds, prompts and any required S0 replay checkpoint.
    The default preserves the historical shared-model baseline unchanged.
    """
    if isolate_models:
        if 'condition_model_factory' in kwargs or 'arm_model_factory' in kwargs:
            raise ValueError('isolate_models cannot be combined with explicit model factories')
        kwargs = dict(kwargs,
            condition_model_factory=lambda condition, instance: model_factory(instance),
            arm_model_factory=lambda arm, condition, instance: model_factory(instance),
            _model_alias_guard=_ModelAliasGuard())
    episodes = [run_episode(bench, inst, model_factory(inst), **kwargs) for inst in bench.instances(limit)]
    campaign = dict(benchmark=bench.name, episodes=episodes, summary=summarize(episodes),
                    official=dict(configured=bool(bench.official), executed=False,
                                  note='Run the benchmark evaluator offline on the exports; never as repair feedback.'))
    if isolate_models:
        campaign['model_isolation'] = 'distinct_objects_state_unattested'
    return campaign


def official_inputs(campaign, condition, arm=None):
    """Exports of one condition/arm (falls back to the construction export), ready for an evaluator."""
    rows = []
    for ep in campaign['episodes']:
        if ep.get('extraction_failed'):
            continue  # separately reported as failures, never passed to an official evaluator
        rec = ep['conditions'][condition]
        final = rec['repair'].get(arm) if arm else None
        if not final or 'export' not in final:      # not run, or no plan (unsupported direct/historical)
            final = rec['construction']
        rows.append(dict(id=ep['id'], plan=final['export']))
    return rows


def dumps(campaign):
    return json.dumps(campaign, ensure_ascii=False, indent=1, default=str)
