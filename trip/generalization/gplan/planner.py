"""Generic construction: requirement extraction, DAG execution, candidate pruning."""
from dataclasses import dataclass, field
import re

from .decompose import decompose
from .dsl import UNK, UNKNOWN_VALUE, contains_unknown, decode_unknown, ev, normalize, encode_unknown
from .model import Meter, canonical, unwrap
from .verify import check_binding_reads, objective_value, rank, score, verify

FEEDBACK_MODES = ('labels', 'grounded')
CANDIDATE_MODES = ('advisory', 'binding')
CONSTRUCTION_MODES = ('greedy', 'backtrack', 'search')
OBJECTIVE_SEARCH_MODES = ('first', 'improve')
EMPTY_CHOICE_MODES = ('never', 'last')

_NUMBER = re.compile(r'\d+(?:[.,]\d+)*')


def _numbers(text):
    out = set()
    for m in _NUMBER.findall(text):
        raw = m.replace(',', '') if re.fullmatch(r'\d{1,3}(,\d{3})+', m) else m.replace(',', '.')
        try:
            out.add(float(raw))
        except ValueError:
            pass
    return out


def ground_requirement(spec_req, answer, query):
    """Deterministic check that an extracted value is written in the request.

    Returns (value or None, issue or None). ``None`` means not stated.
    """
    if answer is None:
        return spec_req.get('default'), None
    if not isinstance(answer, dict):  # a bare value without its evidence cannot be checked
        return spec_req.get('default'), 'answer_without_value_and_evidence'
    if answer.get('value') is None:
        return spec_req.get('default'), None
    value, evidence = answer.get('value'), answer.get('evidence') or ''
    flat = ' '.join(query.split()).lower()
    ev_flat = ' '.join(str(evidence).split()).lower()
    if not ev_flat or ev_flat not in flat:
        return spec_req.get('default'), 'evidence_not_in_request'
    kind = spec_req['type']
    if kind == 'number':
        if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) not in _numbers(ev_flat):
            return spec_req.get('default'), 'number_not_in_evidence'
    elif kind == 'enum':
        words = [value] + spec_req.get('synonyms', {}).get(value, [])
        if value not in spec_req.get('values', []) or not any(str(w).lower() in ev_flat for w in words):
            return spec_req.get('default'), 'enum_not_in_evidence'
    elif kind == 'text':
        if not isinstance(value, str) or value.lower() not in ev_flat:
            return spec_req.get('default'), 'text_not_in_evidence'
    elif kind == 'bool' and not isinstance(value, bool):
        return spec_req.get('default'), 'not_a_bool'
    return value, None


def kernel_ground_requirement(spec_req, answer, query):
    """``ground_requirement`` with the trusted kernel's rule (same contract: value or default, issue)."""
    from .kernel.grounding import grounding_strength
    if answer is None:
        return spec_req.get('default'), None
    if not isinstance(answer, dict):
        return spec_req.get('default'), 'answer_without_value_and_evidence'
    if answer.get('value') is None:
        return spec_req.get('default'), None
    _, issue = grounding_strength(spec_req, answer.get('value'), answer.get('evidence'), query)
    return (spec_req.get('default'), issue) if issue else (answer.get('value'), None)


@dataclass
class Run:
    query: str
    catalogs: dict
    reqs: dict
    graph: object
    plan: dict
    events: list = field(default_factory=list)
    registry: object = None
    external_fingerprint: str | None = None
    audit: object = None
    graph_audit: object = None
    output_contracts: dict = field(default_factory=dict)  # current version only
    # Extraction record (query, reqs, issues, raw answers) for the trusted kernel:
    # without it a failed extraction is indistinguishable from "not stated".
    extraction: dict | None = None
    # How model-decision context was recorded in the registry ('observed' | 'evidence').
    context_provenance: str = 'observed'


class Planner:
    def __init__(self, spec, model, strategy='guards', prune=True, max_candidates=25,
                 *, track_provenance=False, context_mode='off', context_provenance='observed',
                 grounding='legacy', feedback='labels', candidates='advisory', construction='greedy',
                 construction_budget=None, objective_search='first', empty_choice='never',
                 ordered_candidates=False):
        if candidates not in CANDIDATE_MODES:
            raise ValueError(f'candidates must be one of {CANDIDATE_MODES}')
        if construction not in CONSTRUCTION_MODES:
            raise ValueError(f'construction must be one of {CONSTRUCTION_MODES}')
        if objective_search not in OBJECTIVE_SEARCH_MODES:
            raise ValueError(f'objective_search must be one of {OBJECTIVE_SEARCH_MODES}')
        if objective_search != 'first' and construction == 'greedy':
            raise ValueError('objective_search needs a search construction (backtrack or search)')
        if empty_choice not in EMPTY_CHOICE_MODES:
            raise ValueError(f'empty_choice must be one of {EMPTY_CHOICE_MODES}')
        if empty_choice != 'never' and construction == 'greedy':
            raise ValueError('empty_choice needs a search construction (backtrack or search)')
        # never: in a search construction an empty step is a dead end (baseline, byte-identical);
        # last: the empty step is the last alternative of every decision, also without an
        # objective, so a feasibility search can leave optional choices empty (check D1 of
        # 24/11/2026). With objective_search='improve' the empty step is always tried.
        self.empty_choice = empty_choice
        if not isinstance(max_candidates, int) or isinstance(max_candidates, bool) or max_candidates < 1:
            # a preview of no row, or a negative slice, would hide the domain (M1-C1-N02)
            raise ValueError('max_candidates must be a positive integer')
        # first: a search construction stops at the first plan without hard FAIL/UNKNOWN
        #   (baseline); improve, for a spec with an objective: the search goes on after a valid
        #   plan, keeps the best one by rank, and tries an empty step as the last alternative of
        #   a decision (plans of variable length). It never claims optimality: when no
        #   alternative is left it ends 'best_found' (the best valid plan it reached, by the
        #   kernel's exact objective), out of budget 'budget_exhausted' with the same plan.
        #   Whether that plan is the best one is the benchmark's to say (decision of 24/11/2026,
        #   after confirmation C2-N01).
        self.objective_search = objective_search
        self._whole_domain = False   # set only while a search with an objective runs
        # ordered_candidates (repair only, opt-in): the candidates of a step are the whole domain
        # ordered by the guards (kept rows first, pruned rows after, rows a check refuses on the
        # cells left in place last; none removed), then the preview; never the first catalog rows
        self.ordered_candidates = bool(ordered_candidates)
        if construction_budget is not None and (not isinstance(construction_budget, int)
                                                or isinstance(construction_budget, bool) or construction_budget < 0):
            raise ValueError('construction_budget must be a nonnegative integer')
        if construction != 'greedy' and construction_budget is None:
            raise ValueError('a search construction needs a construction_budget')
        # advisory: the guarded candidate list is advice, an answer outside it is kept
        #   (byte-identical baseline); binding: such an answer is asked again once, then refused.
        self.candidate_mode = candidates
        # greedy: one pass in graph order (baseline); backtrack: on a dead end (no candidate
        #   left) go back to the previous decision, on a complete plan with a hard FAIL go back
        #   to the latest decision the failed checks read (blame), and ask the model for another
        #   value; search: the same search with deterministic choices (first candidate), no
        #   model call: a reference for what the structure alone reaches.
        self.construction = construction
        self.construction_budget = construction_budget
        self.last_search = None
        self._ask_again_allowed = True   # the search withholds it when one call is left
        if feedback not in FEEDBACK_MODES:
            raise ValueError(f'feedback must be one of {FEEDBACK_MODES}')
        # labels: the constraint's label only (byte-identical baseline);
        # grounded: the label plus the values the failed check read, including the
        #   deterministically derived ones (the model cannot recompute them reliably).
        self.feedback = feedback
        if grounding not in ('legacy', 'kernel'):
            raise ValueError('grounding must be legacy or kernel')
        # legacy: the historical substring check (byte-identical baseline);
        # kernel: the trusted kernel's rule, so the planner never builds on a value
        #   the certificate will refuse (one grounding rule, kernel_v1 protocol).
        self.grounding = grounding
        if context_provenance not in ('observed', 'evidence'):
            raise ValueError('context_provenance must be observed (conservative) or evidence (selective)')
        # observed: the prompt context is a functional input of every model decision,
        #   so any upstream change invalidates the whole suffix (conservative ablation).
        # evidence: only declared DAG reads are inputs; the context is kept as an
        #   evidence hash for audit/replay. Sound because the trusted kernel re-derives
        #   every finding of the final plan (Phase 3, CE5).
        self.context_provenance = context_provenance
        if context_mode not in ('off', 'advisory'):
            raise ValueError('context_mode must be off or advisory (no uncertified hard pruning)')
        self.spec, self.strategy, self.max_candidates = spec, strategy, max_candidates
        # Advisory context never permits legacy hard exclusions. Provenance
        # instrumentation alone must not change the frozen S0 candidate policy.
        self.prune = bool(prune) and context_mode == 'off'
        self.track_provenance = track_provenance
        self.context_mode = context_mode
        self.model = model if isinstance(model, Meter) else Meter(model)

    # Phase 0: requirements -----------------------------------------------
    def extract(self, query, constants=None):
        """Query requirements are extracted and grounded; context requirements are given."""
        constants = dict(constants or {})
        wanted = self.spec.query_requirements()
        reqs, issues = {}, {}
        for name, r in self.spec.requirements.items():
            if name not in wanted:
                reqs[name] = constants.get(name, r.get('default'))
                if reqs[name] is None:
                    issues[name] = 'context_requirement_missing'
        if not wanted:
            self._remember_extraction(query, reqs, issues, {})
            return reqs, issues
        schema = {n: {k: v for k, v in r.items() if k not in ('default', 'source')} for n, r in wanted.items()}
        answer = unwrap(self.model.complete('extract', dict(task=self.spec.description, request=query,
                                                            requirements=schema)), wanted)
        if not isinstance(answer, dict):
            issues.update({name: 'invalid_extraction_response' for name in wanted})
            answer = {}
        check = ground_requirement if self.grounding == 'legacy' else kernel_ground_requirement
        for name, r in wanted.items():
            value, issue = check(r, (answer or {}).get(name), query)
            reqs[name] = value
            if issue:
                issues[name] = issue
        self._remember_extraction(query, reqs, issues, answer)
        return reqs, issues

    def _remember_extraction(self, query, reqs, issues, answers):
        import copy
        self.last_extraction = dict(query=query, reqs=copy.deepcopy(reqs), issues=dict(issues),
                                    answers=copy.deepcopy(answers if isinstance(answers, dict) else {}))

    def _attach_extraction(self, run):
        record = getattr(self, 'last_extraction', None)
        from .kernel.values import typed_equal
        if (record is not None and record['query'] == run.query
                and typed_equal(record['reqs'], run.reqs)):
            import copy
            run.extraction = copy.deepcopy(record)
        return run

    # Phase 1: construction ------------------------------------------------
    def construct(self, query, catalogs, reqs):
        proposed = ()
        if self.strategy == 'auto':
            draft = decompose(self.spec, catalogs, reqs, 'guards')
            answer = self.model.complete('edges', dict(task=self.spec.description,
                steps=[dict(id=n, slots=draft.nodes[n].slots) for n in draft.order],
                mandatory_edges=sorted(draft.edges)))
            if not isinstance(answer, dict) or not isinstance(answer.get('edges', []), list):
                raise ValueError('edges_response_not_object_or_array')
            proposed = answer.get('edges', [])
        graph = decompose(self.spec, catalogs, reqs, self.strategy, proposed)
        run = Run(query, catalogs, reqs, graph, {}, context_provenance=self.context_provenance)
        if self.track_provenance:
            from .integration_v2 import initialize
            from .spec_guard_v2 import audit_graph
            run.graph_audit = audit_graph(self.spec, graph, catalogs=catalogs, reqs=reqs)
            initialize(run, self.spec)
        if self.construction == 'greedy':
            for nid in graph.order:
                self.run_node(run, run.plan, graph.nodes[nid])
        else:
            self._construct_search(run)
        if self.track_provenance:
            from .integration_v2 import assert_fresh
            # Construction cannot export an apparently valid plan whose
            # recorded deterministic cells disagree with their current inputs.
            assert_fresh(run, self.spec, run.plan)
        return self._attach_extraction(run)

    def candidates(self, run, plan, cell, slot, *, limit=True):
        """Guarded candidate rows; ``limit=False`` returns the whole domain (the search with an
        objective excludes the tried values first, then truncates: M1-P3-02). There the guards
        only order the rows, kept first and pruned last: a check that fails on a partial plan
        may pass once later steps are decided (``known_or``), so pruning is no proof that a row
        cannot be part of a valid plan (M1-C1-N01). A row is left out only when a hard check
        fails on it and every cell that evaluation read is fixed (a decided cell, or a derived
        one whose inputs are all fixed): every completion of this prefix gets the same failure
        (check D3 of 24/11/2026)."""
        cat = self.spec.catalogs[slot.catalog]
        rows = list(run.catalogs.get(slot.catalog, []))
        pruned, refused_rows = [], []
        if self.prune:
            g = run.graph
            node = g.cell_node[cell]
            # Derived cells downstream are recomputed for each trial value (when their inputs are known),
            # so constraints on them (e.g. a flight leg, an end date) also prune candidates.
            downstream = [n for n in g.order if n != node and g.nodes[n].deterministic and n in g.descendants({node})]
            watched = {cell} | {c for n in downstream for c in g.nodes[n].cells}
            checks, seen = [], set()
            for c in sorted(watched):
                for con, env in g.relevant.get(c, []):
                    ident = (con['id'], tuple(sorted(env.items())))
                    if ident not in seen:
                        seen.add(ident)
                        checks.append((con, env))
            kept = []
            for row in rows:
                value = [row[cat['key']]] if slot.many else row[cat['key']]
                trial = {**plan, cell: value}
                for n in downstream:
                    self._derive(run, trial, g.nodes[n], keep_unknown=True)
                if limit:   # the guarded preview (baseline, unchanged)
                    if not any(f.state == 'FAIL' and f.hard and f.scope & watched
                               for f in verify(self.spec, run.catalogs, run.reqs, trial, only=checks)):
                        kept.append(row)
                    else:
                        pruned.append(row)
                    continue
                fixed, refused, failed = None, False, False
                for con, env in checks:
                    f, reads = check_binding_reads(self.spec, con, run.catalogs, run.reqs, trial, env)
                    if f is None or not (f.state == 'FAIL' and f.hard and f.scope & watched):
                        continue
                    failed = True
                    fixed = self._fixed_cells(run, trial) if fixed is None else fixed
                    if reads <= fixed:
                        refused = True
                        break
                if refused:
                    # fails in every completion of this prefix: left out of a search. In a repair
                    # the fixed cells may be the wrong ones still to repair, so the row only goes
                    # last (lab check of 24/11/2026: removing it left steps without candidates)
                    refused_rows.append(row)
                    continue
                (pruned if failed else kept).append(row)
            rows = kept
        if slot.prefer:
            direction, fld = slot.prefer
            for group in (rows, pruned, refused_rows):
                group.sort(key=lambda r: (r.get(fld) is None, r.get(fld) or 0), reverse=direction == 'max')
        if limit:
            return rows[:self.max_candidates]
        return rows + pruned + (refused_rows if self.ordered_candidates and not self._whole_domain else [])

    def _fixed_cells(self, run, trial):
        """Cells of ``trial`` whose value no later step can change: the cells of a decided step,
        and the cells of a derived step whose inputs (guard edges) are all fixed and known."""
        g, fixed = run.graph, set()
        for nid in g.order:
            node = g.nodes[nid]
            if not node.cells or not all(c in trial for c in node.cells):
                continue
            if not node.deterministic:
                fixed |= set(node.cells)
                continue
            inputs = {a for a, b in g.guard_edges if b == nid}
            if all(c in fixed for p in inputs for c in g.nodes[p].cells) and not any(
                    contains_unknown(decode_unknown(trial[c])) or trial[c] == UNKNOWN_VALUE for c in node.cells):
                fixed |= set(node.cells)
        return fixed

    def objective_hint(self, run, plan):
        """What the model is told about the objective (None when the task has none)."""
        o = self.spec.objective
        if o is None:
            return None
        return dict(sense=o['sense'], label=o.get('label', 'objective'),
                    current=objective_value(self.spec, run.catalogs, run.reqs, plan))

    def run_node(self, run, plan, node, feedback=(), deterministic_choice=False, exclude=(), _asked_again=False):
        """Execute one node in place on ``plan``. Returns the event record."""
        if node.deterministic:
            self._derive(run, plan, node)
            if self.track_provenance:
                from .integration_v2 import record_node
                record_node(run, self.spec, node, plan)
            event = dict(node=node.id, kind='derive')
            run.events.append(event)
            return event
        whole = self._whole_domain or self.ordered_candidates
        cands = {s: self.candidates(run, plan, cell, self.spec.slots[s], limit=not whole)
                 for s, cell in zip(node.slots, node.cells) if self.spec.slots[s].kind == 'ref'}
        if exclude:
            # values already tried at this step under the same earlier decisions (backtracking)
            for s in cands:
                key = self.spec.catalogs[self.spec.slots[s].catalog]['key']
                tried = {canonical(x.get(s)) for x in exclude}
                cands[s] = [r for r in cands[s] if canonical([r[key]] if self.spec.slots[s].many else r[key])
                            not in tried]
            feedback = list(feedback) + [dict(already_tried=list(exclude),
                                              note='these values led to a dead end or a failed plan; '
                                                   'they are no longer candidates')]
        if whole:   # the tried values are gone: the next ones of the domain come into the preview
            cands = {s: rows[:self.max_candidates] for s, rows in cands.items()}
        # a search construction takes a step whose candidates leave one value without a call:
        # a deduction of the guards, not a choice (recorded as 'forced')
        forced = (not deterministic_choice and self.construction != 'greedy' and bool(cands)
                  and len(cands) == len(node.slots) and all(len(rows) == 1 for rows in cands.values()))
        if deterministic_choice or forced:
            for s, cell in zip(node.slots, node.cells):
                rows = cands.get(s) or []
                k = self.spec.catalogs[self.spec.slots[s].catalog]['key'] if s in cands else None
                choice = rows[0][k] if rows else None
                plan[cell] = [choice] if self.spec.slots[s].many and choice is not None else choice
            if self.track_provenance:
                from .integration_v2 import record_node
                reads, extra = self._context_record(set(plan) - set(node.cells), plan)
                record_node(run, self.spec, node, plan, context_reads=reads, evidence_hashes=extra)
            event = dict(node=node.id, kind='forced' if forced else 'fallback', values={c: plan[c] for c in node.cells})
            run.events.append(event)
            return event
        # The DAG encodes causal dependencies for scheduling and invalidation, not
        # every decision that may affect a new choice. Include the actual partial
        # plan so the model sees earlier decisions even without a direct DAG edge.
        context = {c: v for c, v in plan.items() if c not in node.cells}
        if self.track_provenance:
            from .integration_v2 import assert_fresh, _declared_reads
            assert_fresh(run, self.spec, plan,
                         _declared_reads(run, self.spec, node) |
                         (set(context) if self.context_provenance == 'observed' else set()))
        if cands and all(not rows for rows in cands.values()) and len(cands) == len(node.slots):
            for cell in node.cells:
                plan[cell] = None
            if self.track_provenance:
                from .integration_v2 import record_node
                reads, extra = self._context_record(context, plan)
                record_node(run, self.spec, node, plan, context_reads=reads, evidence_hashes=extra)
            event = dict(node=node.id, kind='decide', errors=['no_candidates'], skipped_model_call=True)
            run.events.append(event)
            return event
        payload = dict(task=self.spec.description, request=run.query, requirements=run.reqs,
                       step=dict(id=node.id, index=node.index, slots=[
                           dict(name=s, kind=self.spec.slots[s].kind, many=self.spec.slots[s].many,
                                description=self.spec.slots[s].description) for s in node.slots]),
                       context=context, candidates=cands, feedback=list(feedback),
                       keys={s: self.spec.catalogs[self.spec.slots[s].catalog]['key'] for s in cands})
        if self.spec.objective is not None:
            payload['objective'] = self.objective_hint(run, plan)
        if self.context_mode == 'advisory':
            from .context_v2 import build_context
            advisory = build_context(self.spec, run, plan, run.graph, node, max_preview=10)
            payload['constraint_context'] = dict(
                facts=advisory['facts'][:30],
                constraints=advisory['constraints'][:30],
                resources=advisory['resources'][:20],
                hints=advisory['hints'][:20],
                missing_evidence=advisory['missing_evidence'][:20],
                candidates={s: dict(
                    total_rows=d['total_rows'],
                    not_proven_incompatible=d['not_proven_incompatible'],
                    preview=d['preview'], preview_truncated=d['preview_truncated'],
                    satisfiable=d['satisfiable'])
                    for s, d in advisory['candidates'].items()},
                truncation='Only previews; no hard pruning by advisory context',
            )
        raw_answer = self.model.complete('decide', payload)
        answer = unwrap(raw_answer or {}, node.slots)
        hashes = ()
        if self.track_provenance:
            from .model import render
            from .provenance_v2 import fingerprint
            hashes = (('model_request', fingerprint(render('decide', payload))),
                      ('model_response', fingerprint(raw_answer)))
        event = dict(node=node.id, kind='decide', errors=[])
        outside = []
        if not isinstance(answer, dict):
            event['errors'].append('response_not_object')
            answer = {}
        unexpected = set(answer) - set(node.slots)
        if unexpected:
            event['errors'].append('unexpected_slots: ' + ','.join(sorted(map(str, unexpected))))
        for s, cell in zip(node.slots, node.cells):
            if s not in answer:
                event['errors'].append(f'{s}: missing_slot')
            value, error = self.validate_value(run, s, answer.get(s))
            # A pruned candidate list is an advisory constraint for the model,
            # not a hard validator: retain catalog-grounded choices that violate
            # constraints so the verifier can diagnose and repair them.
            if s in cands and value is not None:
                allowed = {r[self.spec.catalogs[self.spec.slots[s].catalog]['key']] for r in cands[s]}
                chosen = value if isinstance(value, list) else [value]
                if not all(v in allowed for v in chosen):
                    if self.candidate_mode == 'binding':
                        outside.append(s)
                        value = None
                    else:
                        event['errors'].append(f'{s}: outside_pruned_candidates')
            elif self.candidate_mode == 'binding' and cands.get(s) and s not in answer:
                outside.append(s)       # no answer for a step that has candidates: asked again too
            plan[cell] = value
            if error:
                event['errors'].append(f'{s}: {error}')
        if outside and not _asked_again and self._ask_again_allowed:
            # binding candidates: one more request naming the refused values, then refusal
            run.events.append(dict(event, errors=event['errors'] + [
                f'{s}: outside_pruned_candidates_asked_again' for s in outside]))
            for cell in node.cells:
                plan.pop(cell, None)
            again = list(feedback) + [dict(refused={s: answer.get(s) for s in outside},
                                           note='choose only among the listed candidates')]
            return self.run_node(run, plan, node, again, exclude=exclude, _asked_again=True)
        if outside:
            event['errors'] += [f'{s}: outside_pruned_candidates_refused' for s in outside]
        if self.track_provenance:
            from .integration_v2 import record_node, blocking_contract_errors
            reads, extra = self._context_record(context, plan)
            record_node(run, self.spec, node, plan, context_reads=reads,
                        evidence_hashes=hashes + extra,
                        contract_errors=blocking_contract_errors(event['errors']))
        run.events.append(event)
        return event

    # Construction with backtracking -----------------------------------------
    def _construct_search(self, run):
        """Depth-first construction in graph order (``backtrack`` or ``search``).

        A decision step whose candidates are all gone, or whose value ends empty, is a dead
        end: the search returns to the previous decision and excludes its value. A complete
        plan with a hard FAIL returns to the latest decision whose cells the failed checks
        read (blame). ``construction_budget`` bounds the model calls of the whole search
        (and, for ``search``, the decision steps). When it runs out, or no alternative is
        left, the best complete plan reached is kept (fewest hard FAILs, then UNKNOWNs);
        if none was completed, the current plan with its empty steps.
        """
        g, spec = run.graph, self.spec
        order = list(g.order)
        code = self.construction == 'search'
        budget = self.construction_budget
        start_calls = self.model.total_calls
        tried = {nid: [] for nid in order}
        best, steps, backtracks, outcome = None, 0, 0, 'complete'
        improve = self.objective_search == 'improve' and spec.objective is not None
        self._whole_domain = improve
        improvements, empty_choices = 0, 0

        def valid(r):
            if improve:   # (0, objective key): the kernel passes the plan with an exact objective
                return r is not None and r[0] == 0
            return r is not None and tuple(r[:2]) == (0, 0)

        def kernel_rank(findings):
            # validity and objective of the trusted kernel, exact (M1-C1-N03): the legacy rank
            # uses floats. A plan counts as valid only if the kernel and the legacy checks agree.
            from .kernel_bridge import verdict_for
            self._attach_extraction(run)
            v = verdict_for(spec, run, dict(run.plan))
            legacy_ok = score(findings) == (0, 0)
            if v.state == 'OPERATIONAL_PASS' and v.objective is not None and legacy_ok:
                return (0, -v.objective if spec.objective['sense'] == 'max' else v.objective), v.objective
            return (1,) + tuple(score(findings)), None

        def empty_tried(nid):
            return any(all(v is None for v in t.values()) for t in tried[nid])

        def ended():
            # the search ended: the best valid plan reached, with no claim that it is the best one
            if not (improve and best is not None and valid(best[0])):
                return 'no_alternative'
            return 'best_found'

        def decided(nid):
            return {s: run.plan.get(c) for s, c in zip(g.nodes[nid].slots, g.nodes[nid].cells)}

        def back_to(j, i_from):
            for nid in order[j + 1:i_from + 1]:
                tried[nid] = []
            tried[order[j]].append(decided(order[j]))
            for nid in order[j:]:
                for c in g.nodes[nid].cells:
                    run.plan.pop(c, None)

        def previous_decision(i):
            return next((j for j in range(i - 1, -1, -1) if not g.nodes[order[j]].deterministic), None)

        def spent():
            return steps if code else self.model.total_calls - start_calls

        i = 0
        while True:
            if i == len(order):
                findings = verify(spec, run.catalogs, run.reqs, run.plan)
                if self.track_provenance:
                    from .integration_v2 import contract_findings
                    findings = findings + contract_findings(run)
                plan_rank, exact = kernel_rank(findings) if improve else (score(findings), None)
                if best is None or plan_rank < best[0]:
                    improvements += improve and valid(plan_rank)
                    best = (plan_rank, dict(run.plan), run.registry, len(run.events), dict(run.output_contracts),
                            exact)
                if valid(plan_rank):
                    if not improve:
                        break
                    # a valid plan: go on to the latest decision for a better one
                    j = previous_decision(len(order))
                    if j is None:
                        outcome = ended()
                        break
                    back_to(j, len(order) - 1)
                    backtracks += 1
                    i = j
                    continue
                # blame: the decisions the failed checks read, directly or through derived cells.
                # A finding's scope is diagnostic, not a proof that later decisions are irrelevant
                # (M1-P3-01): a search with an objective backtracks chronologically instead.
                j = None
                if not improve:
                    culprits = {c for f in findings if f.state == 'FAIL' and f.hard for c in f.scope}
                    read_nodes = {g.cell_node[c] for c in culprits if c in g.cell_node}
                    j = max((k for k, nid in enumerate(order) if not g.nodes[nid].deterministic
                             and (nid in read_nodes or g.descendants({nid}) & read_nodes)), default=None)
                j = previous_decision(len(order)) if j is None else j
                if j is None:
                    outcome = ended()
                    break
                back_to(j, len(order) - 1)
                backtracks += 1
                i = j
                continue
            nid = order[i]
            node = g.nodes[nid]
            if node.deterministic:
                self.run_node(run, run.plan, node)
                i += 1
                continue
            if code and spent() >= budget:
                outcome = 'budget_exhausted'
                break
            steps += 1
            if code or len([s for s in node.slots if spec.slots[s].kind == 'ref']) != len(node.slots):
                # a step without an enumerable catalog choice is tried once per prefix
                exhausted = bool(tried[nid]) and not code
            else:
                exhausted = False
            if exhausted:
                event = dict(errors=['no_candidates'])
            else:
                self._ask_again_allowed = code or budget - spent() >= 2
                try:
                    if code:
                        event = self.run_node(run, run.plan, node, exclude=tuple(tried[nid]),
                                              deterministic_choice=True)
                    else:
                        # a forced step needs no call: it runs even when the budget is spent
                        with self.model.limit_calls(budget - spent()):
                            event = self.run_node(run, run.plan, node, exclude=tuple(tried[nid]))
                except RuntimeError as exc:
                    if str(exc) != 'call_budget_exhausted_before_dispatch':
                        raise
                    for c in node.cells:
                        run.plan.pop(c, None)
                    steps -= 1
                    outcome = 'budget_exhausted'
                    break
                finally:
                    self._ask_again_allowed = True
            empty = any(run.plan.get(c) is None for c, s in zip(node.cells, node.slots)
                        if spec.slots[s].kind == 'ref')
            if 'no_candidates' in event.get('errors', ()) or (empty and (code or self.candidate_mode == 'binding')):
                if (improve or self.empty_choice == 'last') and not empty_tried(nid):
                    # the empty step is the last alternative of a decision (variable length)
                    for c, s in zip(node.cells, node.slots):
                        if spec.slots[s].kind == 'ref':
                            run.plan[c] = None
                    if self.track_provenance:   # a real execution of the step (M1-P3-05)
                        from .integration_v2 import record_node
                        reads, extra = self._context_record(set(run.plan) - set(node.cells), run.plan)
                        record_node(run, spec, node, run.plan, context_reads=reads, evidence_hashes=extra)
                    empty_choices += 1
                    run.events.append(dict(node=nid, kind='empty_choice'))
                    i += 1
                    continue
                j = previous_decision(i)
                if j is None:
                    outcome = ended()
                    break
                tried[nid] = []
                back_to(j, i)
                backtracks += 1
                i = j
                continue
            i += 1
        if improve or outcome != 'complete' or best is None or best[0] != (0, 0):
            if best is not None:
                run.plan, run.registry, run.output_contracts = best[1], best[2], best[4]
            else:
                self._finish_empty(run, order)
        self.last_search = dict(mode=self.construction, outcome=outcome, steps=steps, backtracks=backtracks,
                                calls=self.model.total_calls - start_calls,
                                best=list(best[0]) if best is not None else None)
        if self.empty_choice != 'never' and not improve:   # reported only with the setting
            self.last_search.update(empty_choices=empty_choices)
        if improve:   # reported only with the setting: earlier records are unchanged
            from .kernel_bridge import json_number
            self.last_search.update(
                best=[json_number(x) for x in best[0]] if best is not None else None,
                objective=json_number(best[5]) if valid(best and best[0]) else None,   # the kernel's, exact
                improvements=improvements, empty_choices=empty_choices)
        self._whole_domain = False
        run.events.append(dict(node='construction', kind='search', **self.last_search))

    def _finish_empty(self, run, order):
        """Complete a stopped search without a model call: undecided steps stay empty."""
        g = run.graph
        for nid in order:
            node = g.nodes[nid]
            if all(c in run.plan for c in node.cells):
                continue
            if node.deterministic:
                self.run_node(run, run.plan, node)
                continue
            for c in node.cells:
                run.plan[c] = None
            if self.track_provenance:
                from .integration_v2 import record_node
                context = {c: v for c, v in run.plan.items() if c not in node.cells}
                reads, extra = self._context_record(context, run.plan)
                record_node(run, self.spec, node, run.plan, context_reads=reads, evidence_hashes=extra)
            run.events.append(dict(node=node.id, kind='decide', errors=['search_stopped'], skipped_model_call=True))

    def _context_record(self, context_cells, plan):
        """(context_reads, extra evidence hashes) for record_node, per context_provenance."""
        if self.context_provenance == 'observed':
            return set(context_cells), ()
        from .provenance_v2 import fingerprint
        seen = {c: plan.get(c) for c in sorted(context_cells)}
        return (), (('observed_context', fingerprint(seen)),)

    def _derive(self, run, plan, node, keep_unknown=False):
        """Evaluate a deterministic node; UNK becomes decided-empty, or stays undecided in trials."""
        for s, cell in zip(node.slots, node.cells):
            env = {'i': node.index} if node.index is not None else {}
            v = ev(self.spec.slots[s].derive, self.spec.ctx(run.catalogs, run.reqs, plan), env)
            if v is UNK and keep_unknown:
                plan.pop(cell, None)
            else:
                plan[cell] = (encode_unknown(v) if self.track_provenance
                              else None if v is UNK else v)

    def validate_value(self, run, slot_name, value):
        slot = self.spec.slots[slot_name]
        if slot.many and isinstance(value, str):
            value = value.split(';')
        value = normalize(value)
        if value is None:
            return None, None
        if slot.kind == 'number':
            ok = isinstance(value, (int, float)) and not isinstance(value, bool)
            return (value, None) if ok else (None, 'not_a_number')
        if slot.kind == 'text':
            return (value, None) if isinstance(value, str) else (None, 'not_text')
        keys = {r.get(self.spec.catalogs[slot.catalog]['key']) for r in run.catalogs.get(slot.catalog, [])}
        items = value if isinstance(value, list) else [value]
        if not slot.many and isinstance(value, list):
            return None, 'list_for_single_slot'
        if not all(isinstance(x, str) and x in keys for x in items):
            return None, 'not_a_catalog_key'  # strict: an invented value is never kept
        return (items if slot.many else value), None

    # Direct baseline (B0) and global baseline --------------------------------
    def direct(self, query, catalogs, reqs):
        """One call writes the whole plan; derivations are recomputed. Same graph for blame."""
        graph = decompose(self.spec, catalogs, reqs, 'guards')
        run = Run(query, catalogs, reqs, graph, {})
        run.plan = self.replan(run, [], task='direct')
        return self._attach_extraction(run)

    def _cell_info(self, cell, current):
        slot = self.spec.slots[cell.split('[')[0]]
        catalog = slot.catalog if slot.kind == 'ref' else None
        return dict(slot=slot.name, kind=slot.kind, many=slot.many, catalog=catalog,
                    key=self.spec.catalogs[catalog]['key'] if catalog else None, current=current)

    def feedback_text(self, run, plan, finding):
        """What the model is told about one finding (``feedback`` mode)."""
        if self.feedback == 'labels':
            return finding.label
        facts = []
        for cell in sorted(finding.scope, key=_cell_order):
            if cell not in plan:
                continue
            value = plan[cell]
            slot = self.spec.slots.get(cell.split('[')[0])
            fact = f'{cell}=unknown' if value == UNKNOWN_VALUE else f'{cell}={value}'
            if slot is not None and slot.kind == 'ref' and slot.catalog and not slot.many and value is not None:
                key = self.spec.catalogs[slot.catalog]['key']
                row = next((r for r in run.catalogs.get(slot.catalog, ()) if r.get(key) == value), None)
                if row is not None:
                    fact += ' (' + ', '.join(f'{k}={v}' for k, v in row.items() if k != key) + ')'
            facts.append(fact)
        return finding.label + (' [' + '; '.join(facts) + ']' if facts else '')

    def replan(self, run, findings, task='replan', extra_feedback=()):
        decided = [c for c in run.graph.cell_node if not run.graph.nodes[run.graph.cell_node[c]].deterministic]
        payload = dict(task=self.spec.description, request=run.query, requirements=run.reqs,
                       cells={c: self._cell_info(c, run.plan.get(c)) for c in decided},
                       catalogs=run.catalogs,
                       feedback=[self.feedback_text(run, run.plan, f) for f in findings if f.state == 'FAIL']
                       + list(extra_feedback))
        if self.feedback == 'grounded':
            # the values computed from the current plan, read-only: the model sees what its plan implies
            payload['derived'] = {c: run.plan.get(c) for c in sorted(run.graph.cell_node, key=_cell_order)
                                  if run.graph.nodes[run.graph.cell_node[c]].deterministic
                                  and run.plan.get(c) != UNKNOWN_VALUE
                                  and self.spec.slots[c.split('[')[0]].kind != 'text'}
        if self.spec.objective is not None:
            payload['objective'] = self.objective_hint(run, run.plan)
        answer = unwrap(self.model.complete(task, payload) or {}, decided)
        if not isinstance(answer, dict):
            raise ValueError('invalid_whole_plan_response_not_object')
        if task != 'direct':
            missing = set(decided) - set(answer)
            unexpected = set(answer) - set(decided)
            if missing or unexpected:
                raise ValueError('invalid_whole_plan_keys: missing=' +
                                 repr(sorted(missing)) + ' unexpected=' + repr(sorted(unexpected)))
        plan = {c: v for c, v in run.plan.items() if c not in decided}
        for c in decided:
            value, error = self.validate_value(run, c.split('[')[0], answer.get(c))
            if task != 'direct' and error:
                raise ValueError('invalid_whole_plan_value: ' + c + ': ' + error)
            plan[c] = value
        for nid in run.graph.order:  # recompute derivations that read decided cells
            if run.graph.nodes[nid].deterministic:
                if self.track_provenance:
                    # Whole-plan rewriting is a separate untracked Global arm.
                    # Do not assign provenance from the source run to a newly
                    # invented whole-plan generation.
                    self._derive(run, plan, run.graph.nodes[nid])
                else:
                    self.run_node(run, plan, run.graph.nodes[nid])
        return plan


def _cell_order(cell):
    """slot[1] < slot[2] < slot[10]: cells in plan order, not string order."""
    name, _, rest = cell.partition('[')
    index = rest.rstrip(']')
    return (int(index) if index.isdigit() else -1, name, cell)
