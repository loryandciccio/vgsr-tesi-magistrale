"""Automatic onboarding: a new planning benchmark -> a validated manifest, with no code per benchmark.

The model proposes every benchmark-specific artifact as *data*; deterministic gates
accept or reject it on a development split, and rejection reports are fed back for a
bounded number of rounds:

=====  ==================  ===============================================================
phase  proposal            acceptance gate
=====  ==================  ===============================================================
1      field roles         fields exist in every dev record; query/gold are present
2      spec                type-checks (``Spec.from_dict``)
3      extraction rules    every catalog non-empty, no unconsumed number, no ungrounded value
4      gold reading rules  one value per decided cell, every value is a catalog key
5      spec soundness      gold plans: no FAIL (and UNKNOWNs reported); mutations detected
6      agreement           (optional) on already graded answers, verifier PASS <=> grade 1;
                           a failure of 5 or 6 sends the report back to phase 2
7      export template     round trip: reading rules recover the gold cells from the export;
                           if an evaluator is given, it scores every exported gold as correct
=====  ==================  ===============================================================

Requirement values for the checks come from the normal extraction step (model +
grounding), so the onboarding exercises the same code path as a run. The official
evaluator, if given, is used only here on gold exports and graded answers of the dev
split, never inside repair.
"""
import json
import re

from .dsl import SpecError
from .induce import LANGUAGE_GUIDE, _with_derivations, mutations
from .language import rules_guide
from .model import Meter, unwrap
from .planner import Planner
from .rules import consistent, extract, fill_tail, read_output
from .spec import Spec
from .verify import not_worse, objective_value, verify

RULE_TASKS = ('onboard_extract', 'onboard_read')
EXPECTED_KEYS = dict(onboard_fields=('query', 'gold'), onboard_spec=('slots', 'constraints'), onboard_spec_edit=('edits',),
                     onboard_extract=('rules',), onboard_read=('rules',), onboard_export=('block', 'format'))
TASKS = ('onboard_fields', 'onboard_spec', 'onboard_extract', 'onboard_read', 'onboard_export')


def _sample(records, n=3, width=600):
    return [{k: (v[:width] if isinstance(v, str) else v) for k, v in r.items()} for r in records[:n]]


def apply_edits(spec, edits):
    """Apply {"edits": {path: value}} to a copy of a spec dict (a full spec in the answer replaces it).

    Paths: "slots.NAME", "slots.NAME.FIELD" (e.g. derive), "constraints.ID", "constraints.ID.FIELD"
    (check, where, label, hard), "constraints.+" (add one), "requirements.NAME", "catalogs.NAME",
    "dims.NAME", "groups.NAME", "objective", "name", "description". A null value removes the item.
    """
    import copy
    if isinstance(edits, dict) and 'slots' in edits and 'constraints' in edits:
        return edits
    changes = edits.get('edits') if isinstance(edits, dict) else None
    if not isinstance(changes, dict):
        raise ValueError('answer {"edits": {path: new value}}')
    out = copy.deepcopy(spec)
    for path, value in changes.items():
        parts = path.split('.')
        head = parts[0]
        if head == 'constraints':
            cons = out.setdefault('constraints', [])
            if len(parts) == 2 and parts[1] == '+':
                cons.append(value)
                continue
            if len(parts) < 2:
                raise ValueError(f'edit {path!r}: name a constraint id')
            idx = next((i for i, c in enumerate(cons) if c.get('id') == parts[1]), None)
            if len(parts) == 2:
                if value is None:
                    if idx is not None:
                        cons.pop(idx)
                elif idx is None:
                    cons.append(dict(value, id=parts[1]))
                else:
                    cons[idx] = dict(value, id=parts[1])
                continue
            if idx is None:
                raise ValueError(f'edit {path!r}: no constraint with id {parts[1]!r}')
            if value is None:
                cons[idx].pop(parts[2], None)
            else:
                cons[idx][parts[2]] = value
            continue
        if head in ('name', 'description', 'objective') and len(parts) == 1:
            if value is None:
                out.pop(head, None)
            else:
                out[head] = value
            continue
        if head not in ('slots', 'requirements', 'catalogs', 'dims', 'groups') or len(parts) < 2:
            raise ValueError(f'edit {path!r}: unknown path')
        section = out.setdefault(head, {})
        if len(parts) == 2:
            if value is None:
                section.pop(parts[1], None)
            else:
                section[parts[1]] = value
        else:
            if parts[1] not in section:
                raise ValueError(f'edit {path!r}: no {head[:-1]} named {parts[1]!r}')
            if value is None:
                section[parts[1]].pop(parts[2], None)
            else:
                section[parts[1]][parts[2]] = value
    return out


def _derivation_chain(spec, slots):
    """Derived slots among ``slots`` and, transitively, the derived slots their formulas read."""
    def reads(expr, out):
        if isinstance(expr, list) and expr:
            if expr[0] == 'cell' and len(expr) > 1 and isinstance(expr[1], str):
                out.add(expr[1])
            for x in expr[1:]:
                reads(x, out)
        return out
    chain, todo = [], [s for s in slots if s in spec.slots]
    while todo:
        name = todo.pop(0)
        slot = spec.slots.get(name)
        if slot is None or slot.derive is None or name in chain:
            continue
        chain.append(name)
        todo += sorted(reads(slot.derive, set()) - set(chain))
    return chain


def _spec_related(report):
    """Extraction errors that point at the spec (catalog design), not at missing phrasings."""
    return any(k in e for e in report.get('errors', []) for k in ('got no rows', 'never filled', 'key field'))


def _sentence(text, at):
    """The whole sentence (or line) around a position: what an added rule must match."""
    import re
    starts = [m.end() for m in re.finditer(r'[.!?]\s+|\n', text[:at])]
    start = starts[-1] if starts else 0
    m = re.search(r'[.!?](\s|$)|\n', text[at:])
    end = at + (m.start() + 1 if m else len(text) - at)
    return text[start:end].strip()


def _salvage(rules, kind, spec):
    """Keep the well-formed rules and report the others: one broken rule must not sink the rest.

    -> (kept rules or None if nothing is usable, errors naming the dropped rules).
    """
    if not isinstance(rules, list) or not rules:
        return None, rule_shape_errors(rules, kind, spec)
    kept, errors = [], []
    for n, rule in enumerate(rules):
        bad = rule_shape_errors([rule], kind, spec)
        if bad:
            errors += [f'dropped {e.replace("rule 0", f"rule {n}", 1)}' for e in bad]
        else:
            kept.append(rule)
    return (kept or None), errors


def rule_shape_errors(rules, kind, spec):
    """Structural errors of proposed rules, with the expected shape (before running them)."""
    import re
    if not isinstance(rules, list) or not rules:
        return ['answer {"rules": [...]} with a non-empty list of rules']
    errors = []
    for n, rule in enumerate(rules):
        where = f'rule {n}'
        if not isinstance(rule, dict) or not isinstance(rule.get('pattern'), str):
            errors.append(f'{where}: a rule is an object with a "pattern" string')
            continue
        try:
            groups = set(re.compile(rule['pattern']).groupindex)
            if rule.get('within') is not None:  # its named groups (except the region) are usable too
                w = set(re.compile(rule['within']).groupindex)
                groups |= w - {'region'}
        except re.error as exc:
            hint = (' (a group name may appear only once per pattern: write one rule per alternative)'
                    if 'redefinition of group name' in str(exc) else '')
            errors.append(f'{where}: invalid Python regex: {exc}{hint}')
            continue
        templates = []
        if kind == 'extract':
            cat = rule.get('catalog')
            if cat is not None and cat not in spec.catalogs:
                errors.append(f'{where}: unknown catalog {cat!r} (catalogs: {sorted(spec.catalogs)}, or null)')
                continue
            if cat is None:
                continue
            if not rule.get('rows') and rule.get('key') is None and not rule.get('fields'):
                key_field = spec.catalogs[cat]['key']
                if key_field not in groups:
                    errors.append(f'{where}: without rows, the pattern needs a group named like the key field '
                                  f'{key_field!r} (or give rows with a key template)')
                continue
            rows = rule.get('rows') or [{'key': rule.get('key'), 'fields': rule.get('fields', {})}]
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                errors.append(f'{where}: rows is a list of {{"key": template, "fields": {{field: template}}}}')
                continue
            fields = spec.catalogs[cat]['fields']
            for row in rows:
                if not isinstance(row.get('key'), str):
                    errors.append(f'{where}: rows[].key is a template string such as "{{name}}" or "{{a}}|{{b}}"')
                if not isinstance(row.get('fields', {}), dict):
                    errors.append(f'{where}: rows[].fields maps each catalog field to a template, e.g. '
                                  f'{{"{fields[-1]}": "{{g}}"}}, not a list')
                    continue
                unknown = [f for f in row.get('fields', {}) if f not in fields]
                if unknown:
                    errors.append(f'{where}: unknown fields {unknown} of catalog {cat!r} (fields: {fields})')
                templates += [row.get('key') or ''] + [v for v in row.get('fields', {}).values() if isinstance(v, str)]
            for f in rule.get('numbers', []):
                if f not in fields:
                    errors.append(f'{where}: numbers names unknown field {f!r}')
        else:
            cells = rule.get('cells')
            if not isinstance(cells, dict) or not cells:
                errors.append(f'{where}: cells maps slot names to templates, e.g. {{"slot": "{{g}}"}}')
                continue
            unknown = [c for c in cells if c not in spec.slots]
            if unknown:
                errors.append(f'{where}: unknown slots {unknown} (slots: {sorted(spec.slots)})')
            templates += [v for v in cells.values() if isinstance(v, str)]
        used = {m for t in templates for m in re.findall(r'{(\w+)}', t)}
        missing = sorted(used - groups)
        if missing:
            errors.append(f'{where}: templates use {missing}, which are not named groups of the pattern '
                          f'(groups: {sorted(groups)})')
    return errors


def record_digest(record):
    """sha256 of a record's canonical JSON: the identity an extraction is bound to (M1-E-01).

    Only plain JSON is accepted (string keys, lists, no NaN): a record that does not read back
    as itself (integer keys, tuples) would share its digest with another one (M1-C1-N05)."""
    import hashlib
    try:
        body = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'a record digest needs plain JSON: {exc}') from None
    if json.loads(body) != record or not _plain_json(record):
        raise ValueError('a record digest needs plain JSON (string keys, lists)')
    return hashlib.sha256(body.encode('utf-8')).hexdigest()


def _plain_json(v):
    if isinstance(v, dict):
        return all(type(k) is str and _plain_json(x) for k, x in v.items())
    if isinstance(v, list):
        return all(_plain_json(x) for x in v)
    return v is None or isinstance(v, (str, int, float))


def answer_digest(answer):
    """sha256 of a graded answer's text, as the onboarding graded it."""
    import hashlib
    return hashlib.sha256(str(answer).encode('utf-8')).hexdigest()


def judge(spec, catalogs, reqs, cells, gold_cells=None):
    """Generic verdict on a written answer: every decided cell read, no stated value that
    contradicts the derivation, every hard constraint PASS and, if the spec has an
    objective, a value not worse than the gold plan's (official metrics compare with gold).
    """
    known = set(spec.cells(catalogs, reqs))
    cells = fill_tail(spec, catalogs, reqs, {c: v for c, v in cells.items() if c in known})
    wanted = [c for c in known if spec.slots[c.split('[')[0]].derive is None]
    plan, wrong = consistent(spec, catalogs, reqs, cells)
    ok = all(c in cells for c in wanted) and not wrong and all(
        f.state == 'PASS' for f in verify(spec, catalogs, reqs, plan))
    if ok and spec.objective is not None and gold_cells is not None:
        gold, _ = consistent(spec, catalogs, reqs, {c: v for c, v in gold_cells.items() if c in known})
        ok = not_worse(spec, objective_value(spec, catalogs, reqs, plan), objective_value(spec, catalogs, reqs, gold))
    return ok


class Onboarding:
    def __init__(self, model, records, description, *, evaluator=None, graded=None, rounds=3, rule_rounds=5,
                 spec_rounds=8):
        self.model = model if isinstance(model, Meter) else Meter(model)
        self.records, self.description = records, description
        self.evaluator, self.graded, self.rounds = evaluator, graded, rounds
        self.rule_rounds = max(rounds, rule_rounds)  # rules are built incrementally: more, cheaper rounds
        self.spec_rounds = max(rounds, spec_rounds)  # revisiting the spec reuses rules and requirement values
        self.history, self.state = [], {}

    # ------------------------------------------------------------------ helpers
    def _propose(self, task, payload, check):
        """Up to ``rounds`` proposals; each one sees the previous proposal and why it was rejected.

        The model call is stateless, so the rejected proposal itself is sent back (to be corrected,
        not rewritten from scratch). The last rejected proposal of a task is kept across outer
        rounds too, so going back to the spec does not lose the progress on the rules.
        """
        last = self.state.setdefault('last_rejected', {})
        previous, report = last.get(task, (None, None))
        for round_ in range(1, (self.rule_rounds if task in RULE_TASKS + ('onboard_export',) else self.rounds) + 1):
            # Rules are built incrementally: when the previous rules ran but left parts of the texts
            # uncovered, the model writes only the new rules for those sentences, added to the old ones.
            incremental = (task in RULE_TASKS and isinstance(previous, list) and report is not None
                           and report.get('uncovered') and not report.get('shape_errors'))
            extra = dict(add_rules_for=report['uncovered']) if incremental else {}
            backend_errors = getattr(getattr(self.model, 'model', None), 'errors', None)
            seen_errors = len(backend_errors) if isinstance(backend_errors, list) else 0
            proposal = self.model.complete(task, dict(payload, description=self.description, previous_proposal=previous,
                                                      previous_report=report, guide=self._guide(task), **extra))
            invalid = (isinstance(backend_errors, list) and len(backend_errors) > seen_errors and proposal == {}
                       and backend_errors[-1].get('task') == task)
            proposal = unwrap(proposal, EXPECTED_KEYS.get(task, ()))
            if task in RULE_TASKS and isinstance(proposal, dict):  # a model answers one JSON object
                proposal = proposal.get('rules')
            if incremental and isinstance(proposal, list):
                proposal = previous + [r for r in proposal if r not in previous]
            raw = proposal
            unchanged = previous is not None and report is not None and (
                proposal == previous or (incremental and isinstance(proposal, list) and len(proposal) == len(previous)))
            if invalid:  # the answer could not be parsed: say so, instead of judging an empty proposal
                report = dict(accept=False, errors=[f'your answer was not valid JSON ({backend_errors[-1]["error"]}); '
                                                    f'answer with one complete JSON object'])
            elif unchanged:  # the model tends to re-send its own proposal: reject at once, run no gate
                report = dict(report, accept=False, errors=[
                    'you returned the previous proposal unchanged (or no new rules); it fails for the reasons in '
                    'previous_report: change it' + (', at least one of fix_targets' if report.get('fix_targets') else '')
                ] + list(report.get('errors') or report.get('false_fails') or [])[:10])
            else:
                try:
                    report = check(proposal)
                except Exception as exc:  # a malformed proposal is a rejection, never a crash
                    report = dict(accept=False, errors=[f'proposal rejected: {type(exc).__name__}: {str(exc)[:200]}'])
            self.history.append(dict(task=task, round=round_, accepted=report['accept'], report=report))
            if report['accept']:
                last.pop(task, None)
                return proposal
            previous = report.get('kept_rules', raw) if task in RULE_TASKS else raw
            last[task] = (previous, report)
        return None

    def _guide(self, task):
        return LANGUAGE_GUIDE if task in ('onboard_spec', 'onboard_spec_edit') else rules_guide(task)

    def _texts(self, n=3, width=6000):
        """The exact text the extraction rules read (request or context field)."""
        return [self._text(r)[:width] for r in self.records[:n]]

    def _gold_texts(self, n=3, width=6000):
        return [str(r[self.state['fields']['gold']])[:width] for r in self.records[:n]]

    def _catalog_keys(self, n=3, limit=40):
        """Keys produced by the accepted extraction rules, for the texts shown (exact spelling)."""
        out = []
        for r in self.records[:n]:
            cats, _ = extract(self._text(r), self.state['extract'], self.state['spec_dict']['catalogs'])
            out.append({c: [row[self.state['spec'].catalogs[c]['key']] for row in rows][:limit] for c, rows in cats.items()})
        return out

    def _text(self, r):
        f = self.state['fields']
        return r[f.get('context') or f['query']]

    def _reuse(self, key, check):
        """Rules accepted in an earlier round are kept if they still pass with the new spec (no model call)."""
        previous = self.state.get(key)
        if not previous:
            return None
        report = check(previous)
        self.history.append(dict(task=f'reuse_{key}', round=0, accepted=report['accept'], report=report))
        return previous if report['accept'] else None

    def _back_to_spec(self, spec_dict, report):
        """The next spec proposal edits the current one (it is not rewritten from scratch).

        ``fix_targets`` names the expressions to change: the failing constraints and the
        derivations of the cells they read (a derived value is wrong only if its formula is).
        """
        spec, targets = self.state['spec'], list(report.get('fix_targets') or [])
        for d in report.get('failure_details') or []:
            slots = [c.split('[')[0] for c in d.get('cells_read', {})]
            for t in ([f'constraints.{d["constraint"]}.check'] if d['constraint'] != 'derivation' else []) + [
                    f'slots.{name}.derive' for name in _derivation_chain(spec, slots)]:
                if t not in targets:
                    targets.append(t)
        report = dict(report, fix_targets=targets)
        self.state['fix_targets'] = targets
        self.state.setdefault('last_rejected', {})['onboard_spec'] = (spec_dict, report)
        self.state['last_rejected']['onboard_spec_edit'] = (None, report)  # the edit task sees why

    @staticmethod
    def _guarded(gate):
        try:
            return gate()
        except Exception as exc:  # a spec that type-checks but cannot be evaluated is rejected
            return dict(accept=False, false_fails=[f'evaluation failed: {type(exc).__name__}: {str(exc)[:200]}'])

    # ------------------------------------------------------------------ gates
    def check_fields(self, f):
        errors = [] if isinstance(f, dict) and f.get('query') and f.get('gold') else ['need at least query and gold']
        for r in self.records:
            for role in ('id', 'query', 'context', 'gold'):
                name = (f or {}).get(role)
                if name and name not in r:
                    errors.append(f'{role}: field {name!r} missing')
            if f and f.get('query') in r and not isinstance(r[f['query']], str):
                errors.append('query must be text')
        return dict(accept=not errors, errors=sorted(set(errors))[:10])

    def check_spec(self, d):
        try:
            Spec.from_dict(d)
            return dict(accept=True, errors=[])
        except (SpecError, TypeError, KeyError) as exc:
            return dict(accept=False, errors=str(exc).split('; ')[:10])
        except Exception as exc:  # e.g. a list where a mapping is expected
            return dict(accept=False, errors=[f'malformed spec: {type(exc).__name__}: {str(exc)[:200]}'])

    def check_edit(self, current, edits, focus=None):
        """A spec revision: the edits must apply, change the focus (if any) and something, and give a valid spec."""
        try:
            revised = apply_edits(current, edits)
        except ValueError as exc:
            return dict(accept=False, errors=[str(exc)])
        if focus and isinstance(edits, dict) and isinstance(edits.get('edits'), dict) and not any(
                path == focus or focus.startswith(path + '.') for path in edits['edits']):
            return dict(accept=False, errors=[f'this revision must change {focus} (a suspect not explored yet); '
                                              f'propose a new value for it'])
        if revised == current:
            return dict(accept=False, errors=['the edits change nothing: the current spec fails for the reasons in '
                                              'previous_report; change at least one of fix_targets'])
        return self.check_spec(revised)

    def check_extract(self, rules):
        spec = self.state['spec']
        rules, shape = _salvage(rules, 'extract', spec)
        if rules is None:
            return dict(accept=False, errors=shape[:15], shape_errors=True)
        problems, examples, filled, uncovered, seen_shapes = {}, {}, {}, [], set()

        def note(kind, text, n):
            problems.setdefault(kind, set()).add(n)
            shown = examples.setdefault(kind, [])
            if len(shown) < 8 and text not in shown:
                shown.append(text)
        try:
            for n, r in enumerate(self.records):
                text = self._text(r)
                cats, rep = extract(text, rules, self.state['spec_dict']['catalogs'])
                for c, rows in cats.items():
                    if not rows:
                        note(f'catalog {c!r} got no rows', f'text starts {text[:160]!r}', n)
                for u in rep['unconsumed_numbers']:
                    number, at = u.split(' @')
                    a = int(at)
                    sentence = _sentence(text, a)
                    shape_of = re.sub(r'\d+', '#', sentence)  # one sentence per phrasing, not per number
                    if shape_of not in seen_shapes and len(uncovered) < 12:
                        seen_shapes.add(shape_of)
                        uncovered.append(sentence)
                    note('numbers of the text matched by no rule (add rules for these phrasings, with catalog null '
                         'if the number belongs to a requirement)',
                         f'{number} in ...{text[max(0, a - 70):a + 40]!r}...', n)
                for u in rep['ungrounded']:
                    note('a literal field value does not occur in the text', u, n)
                for item in rep.get('unmatched_items', []):
                    note('items of a list that no rule reads (a different phrasing of the same kind of item: add a '
                         'rule for it)', repr(item), n)
                    shape_of = re.sub(r'[A-Z][\w-]*', 'X', item)
                    if shape_of not in seen_shapes and len(uncovered) < 12:
                        seen_shapes.add(shape_of)
                        uncovered.append(item)
                for c, rows in cats.items():
                    k = spec.catalogs[c]['key']
                    if any(row.get(k) in (None, 'None', '') for row in rows):
                        note(f'catalog {c!r}: rows without a value for the key field {k!r} (fill it with rows[].key, '
                             f'e.g. "{{a}}|{{b}}"; to add fields to an existing row, capture its key in the pattern)',
                             f'rows {rows[:2]}', n)
                    for fld in spec.catalogs[c]['fields']:
                        filled[(c, fld)] = filled.get((c, fld), False) or any(row.get(fld) is not None for row in rows)
        except Exception as exc:  # a malformed regex or template is a rejected proposal
            note('rules failed', f'{type(exc).__name__}: {exc}', -1)
        for (c, fld), ok in filled.items():  # optional fields may be empty in some examples, not in all
            if not ok:
                note(f'catalog {c!r}: field {fld!r} is never filled in any example', 'no rule fills it', -1)
        errors = [f'{kind} (in {len(ns - {-1})} of {len(self.records)} examples): ' + ' | '.join(examples[kind])
                  for kind, ns in problems.items()]
        errors = shape + errors
        return dict(accept=not errors, errors=errors[:15], uncovered=uncovered, kept_rules=rules,
                    examples_with_errors=len(set().union(*problems.values()) - {-1}) if problems else 0)

    def check_read(self, rules):
        rules, shape = _salvage(rules, 'read', self.state['spec'])
        if rules is None:
            return dict(accept=False, errors=shape[:15], shape_errors=True)
        errors = list(shape)
        try:
            skipped = 0
            for r in self.records:
                cats, _ = extract(self._text(r), self.state['extract'], self.state['spec_dict']['catalogs'])
                reqs = self.usable(r)
                if reqs is None:
                    skipped += 1
                    continue
                spec = self.state['spec']
                cells = read_output(str(r[self.state['fields']['gold']]), rules)
                extra = [c for c in cells if c not in spec.cells(cats, reqs)]  # derived cells may be read too
                cells = fill_tail(spec, cats, reqs, {c: v for c, v in cells.items() if c not in extra}) | {
                    c: cells[c] for c in extra}
                wanted = [c for c in spec.cells(cats, reqs) if spec.slots[c.split('[')[0]].derive is None]
                missing = [c for c in wanted if c not in cells]
                if missing or extra:
                    empty_dims = [d for d in spec.dims if spec.ctx(cats, reqs, {}).size(d) == 0]
                    why = (f' (dimensions {empty_dims} have size 0 for this example: requirements read from the '
                           f'request: {reqs}; the problem is upstream of the reading rules)') if empty_dims else ''
                    errors.append(f'cells missing {missing[:3]} extra {extra[:3]}{why}')
                for c, v in cells.items():
                    slot = spec.slots.get(c.split('[')[0])
                    if slot and slot.kind == 'ref':
                        keys = {row[spec.catalogs[slot.catalog]['key']] for row in cats[slot.catalog]}
                        if v is not None and v not in keys:
                            errors.append(f'{c}={v!r} is not a catalog key')
            errors += self._skipped(skipped, len(self.records))
        except Exception as exc:
            errors.append(f'rules failed: {type(exc).__name__}: {exc}')
        return dict(accept=not errors, errors=errors[:15], kept_rules=rules)

    def reqs_for(self, r):
        key = self.state['fields']['query'], id(r)
        cache = self.state.setdefault('reqs', {})
        if key not in cache:
            planner = Planner(self.state['spec'], self.model)
            try:
                reqs, issues = planner.extract(r[self.state['fields']['query']])
            except Exception as exc:  # never blamed on the rules under check
                reqs, issues = {}, {'requirements': f'extraction failed: {type(exc).__name__}: {exc}'}
            wanted = self.state['spec'].query_requirements()
            if wanted and all(reqs.get(n) is None for n in wanted):  # e.g. a transport failure: retry next time
                self.state.setdefault('extraction_issues', []).extend(issues.items())
                return reqs
            cache[key] = reqs
            # the raw answers (value and evidence) behind these values, for the attested
            # development file of a kernel benchmark (gplan.onboard_bridge)
            self.state.setdefault('extraction_raw', {})[key] = getattr(planner, 'last_extraction', None)
            self.state.setdefault('extraction_issues', []).extend(issues.items())
        return cache[key]

    def usable(self, r):
        """Requirements of a record, or None when they could not be read (the record is skipped)."""
        reqs = self.reqs_for(r)
        wanted = self.state['spec'].query_requirements()
        return None if wanted and all(reqs.get(n) is None for n in wanted) else reqs

    def _skipped(self, n_skipped, total):
        """Too many records without requirements is itself a failure (at most 20% may be skipped)."""
        if n_skipped > 0.2 * max(total, 1):
            return [f'requirements could not be read from {n_skipped} of {total} requests (see the extraction '
                    f'answers); the problem is upstream of the rules under check']
        return []

    def gold_examples(self):
        out = []
        self.state['gold_skipped'] = 0
        for r in self.records:
            cats, _ = extract(self._text(r), self.state['extract'], self.state['spec_dict']['catalogs'])
            reqs = self.usable(r)
            if reqs is None:
                self.state['gold_skipped'] += 1
                continue
            cells = read_output(str(r[self.state['fields']['gold']]), self.state['read_gold'])
            plan, wrong = consistent(self.state['spec'], cats, reqs, cells)
            out.append(dict(record=r, catalogs=cats, reqs=reqs, plan=plan, cells=cells, contradictions=wrong))
        return out

    def check_soundness(self):
        spec, fails, unknown, planted, detected = self.state['spec'], [], 0, 0, 0
        details = []  # concrete values of the first failures: what the model needs to fix the spec
        examples = self.gold_examples()
        # Infer mandatory slots only when every available gold fills every decided cell.
        # Empty cells or absent dimensions indicate optional or variable-capacity slots.
        required = set()
        for name, slot in spec.slots.items():
            if slot.derive is not None or not examples:
                continue
            always_filled = True
            for ex in examples:
                cells = [c for c in spec.cells(ex['catalogs'], ex['reqs'])
                         if c == name or c.startswith(name + '[')]
                if not cells or any(ex['plan'].get(c) in (None, '', '-', []) for c in cells):
                    always_filled = False
                    break
            if always_filled:
                required.add(name)
        missing_filled = {}  # first undetected cleared mutation per mandatory slot
        cleared_total = cleared_detected = 0
        for n, ex in enumerate(examples):
            fails += [f'example {n}: the gold states {c}={ex["cells"].get(c)!r} but the spec derives '
                      f'{ex["plan"].get(c)!r}' for c in ex['contradictions']]
            if ex['contradictions'] and len(details) < 3:
                details.append(dict(constraint='derivation', example=n,
                                    note='values stated in a GOLD (correct) plan differ from the derived ones: '
                                         'fix the derive formulas of these slots',
                                    cells_read={c: ex['plan'].get(c) for c in ex['contradictions']},
                                    stated={c: ex['cells'].get(c) for c in ex['contradictions']},
                                    plan={c: v for c, v in sorted(ex['plan'].items())}, requirements=ex['reqs'],
                                    gold_text=str(ex['record'][self.state['fields']['gold']])[:1500]))
            for f in verify(spec, ex['catalogs'], ex['reqs'], ex['plan']):
                if f.state == 'FAIL' and f.hard:
                    fails.append(f'example {n}: {f.ident} ({f.label})')
                    if len(details) < 3 and all(d['constraint'] != f.cid for d in details):
                        details.append(dict(
                            constraint=f.cid, example=n, label=f.label,
                            note='this is a GOLD (correct) plan: the constraint or a derivation must change',
                            cells_read={c: ex['plan'].get(c) for c in sorted(f.scope)},
                            plan={c: v for c, v in sorted(ex['plan'].items())},
                            catalog_sizes={c: len(rows) for c, rows in ex['catalogs'].items()},
                            requirements=ex['reqs'],
                            gold_text=str(ex['record'][self.state['fields']['gold']])[:1500]))
                unknown += f.state == 'UNKNOWN' and f.hard
            if spec.objective is not None and objective_value(spec, ex['catalogs'], ex['reqs'], ex['plan']) is None:
                fails.append(f'example {n}: objective cannot be computed on the gold plan')
            for kind, cell, mutated in mutations(spec, ex['catalogs'], ex['reqs'], ex['plan']):
                if kind == 'invented_key':
                    planted += 1
                    detected += any(f.state == 'FAIL' and f.hard and cell in f.scope
                                    for f in verify(spec, ex['catalogs'], ex['reqs'], mutated))
                elif kind == 'cleared' and cell.split('[')[0] in required:
                    cleared_total += 1
                    caught = any(f.state == 'FAIL' and f.hard and cell in f.scope
                                 for f in verify(spec, ex['catalogs'], ex['reqs'], mutated))
                    cleared_detected += caught
                    if not caught:
                        missing_filled.setdefault(cell.split('[')[0], (n, cell))
        for name, (n, cell) in sorted(missing_filled.items()):
            fails.append(f'example {n}: clearing always-filled decision slot {name!r} at {cell} '
                         'does not produce a hard FAIL; add a filled constraint for this slot')
        fails += self._skipped(self.state.get('gold_skipped', 0), len(self.records))
        return dict(accept=not fails and detected == planted, false_fails=fails[:15], gold_unknowns=unknown,
                    invented_detected=detected, invented_total=planted,
                    cleared_detected=cleared_detected, cleared_total=cleared_total,
                    required_decision_slots=sorted(required), missing_filled_slots=sorted(missing_filled),
                    fix_targets=['constraints.+'] if missing_filled else [],
                    failure_details=details)

    def check_export(self, template):
        from .export import TEMPLATE_KEYS, export
        errors, detail = [], {}
        unknown = sorted(set(template) - TEMPLATE_KEYS) if isinstance(template, dict) else []
        if unknown:
            return dict(accept=False, errors=[f'unknown template keys {unknown}; allowed: {sorted(TEMPLATE_KEYS)}. '
                                              f'Optional parts are written inside block (or block_first/block_last) '
                                              f'as [[ ... ]]'], failures=1)
        try:
            for ex in self.gold_examples():
                text = export(self.state['spec'], ex['catalogs'], ex['reqs'], ex['plan'], template)
                text = text if isinstance(text, str) else json.dumps(text)
                back = read_output(text, self.state['read_gold'])
                if back != ex['cells']:
                    errors.append('round trip: reading rules do not recover the gold cells from the export')
                    if not detail:
                        diff = {c: dict(gold=ex['cells'].get(c), export=back.get(c))
                                for c in sorted(set(back) | set(ex['cells'])) if back.get(c) != ex['cells'].get(c)}
                        gold_text = str(ex['record'][self.state['fields']['gold']])
                        g_lines = [x.strip() for x in gold_text.splitlines() if x.strip()]
                        e_lines = [x.strip() for x in text.splitlines() if x.strip()]
                        detail.update(export_text=text[:1500], gold_text=gold_text[:1500],
                                      differing_cells=dict(list(diff.items())[:12]),
                                      gold_lines_missing_in_export=[x for x in g_lines if x not in e_lines][:8],
                                      export_lines_not_in_gold=[x for x in e_lines if x not in g_lines][:8])
                if self.evaluator and not self.evaluator(ex['record'], text):
                    errors.append('official evaluator does not accept the exported gold plan')
        except Exception as exc:
            errors.append(f'template failed: {type(exc).__name__}: {exc}')
        return dict(accept=not errors, errors=sorted(set(errors)), failures=len(errors), first_difference=detail)

    def check_agreement(self):
        if not self.graded:
            return dict(accept=True, skipped=True)
        spec, agree, rows = self.state['spec'], 0, []
        skipped = 0
        for r, answer, grade in self.graded:
            cats, _ = extract(self._text(r), self.state['extract'], self.state['spec_dict']['catalogs'])
            reqs = self.usable(r)
            if reqs is None:
                skipped += 1
                continue
            gold = read_output(str(r[self.state['fields']['gold']]), self.state['read_gold'])
            ok = judge(spec, cats, reqs, read_output(answer, self.state['read_gold']), gold)
            agree += ok == bool(grade)
            if ok != bool(grade):
                rows.append(dict(grade=grade, verifier_pass=ok))
        rate = agree / max(len(self.graded) - skipped, 1)
        return dict(accept=rate >= 0.95 and not self._skipped(skipped, len(self.graded)), agreement=rate,
                    skipped_without_requirements=skipped, disagreements=len(rows),
                    verifier_pass_grade_0=sum(r['verifier_pass'] for r in rows),
                    verifier_fail_grade_1=sum(not r['verifier_pass'] for r in rows))

    # ------------------------------------------------------------------ run
    def run(self):
        s = self.state
        s['fields'] = self._propose('onboard_fields', dict(samples=_sample(self.records)), self.check_fields)
        if s['fields'] is None:
            return self.result('fields')
        for outer in range(1, self.spec_rounds + 1):
            feedback = self.history[-1]['report'] if outer > 1 else None
            current = s.get('last_rejected', {}).get('onboard_spec', (None, None))[0]
            if current is None:  # first spec: written in full
                spec_dict = self._propose('onboard_spec', dict(samples=_sample(self.records), soundness=feedback),
                                          self.check_spec)
                if spec_dict is None:
                    return self.result('spec')
            else:  # revisiting: the model returns only the edits, applied to the current spec
                attempts = s.get('spec_attempts', [])
                touched = {k for a in attempts for k in (a.get('edits') or {})}
                targets = s.get('fix_targets', [])  # from the last gate that rejected the spec
                focused = s.setdefault('focused', [])
                # explore every suspect: untouched ones first, never the same focus twice in a row
                order = [t for t in targets if t not in touched] + [t for t in targets if t in touched]
                focus = next((t for t in order if t not in focused[-len(targets):]), order[0] if order else None)
                if focus:
                    focused.append(focus)
                edits = self._propose('onboard_spec_edit', dict(samples=_sample(self.records), current_spec=current,
                                                                soundness=feedback, focus=focus,
                                                                earlier_attempts=attempts[-4:]),
                                      lambda e, focus=focus: self.check_edit(current, e, focus))
                if edits is None:  # a failed revision does not end the onboarding: try again next round
                    continue
                spec_dict = apply_edits(current, edits)
                s['last_edits'] = edits.get('edits') if isinstance(edits, dict) else None
                s['last_rejected'].pop('onboard_spec', None)
            s['spec_dict'], s['spec'] = spec_dict, Spec.from_dict(spec_dict)
            schema = json.dumps(spec_dict.get('requirements', {}), sort_keys=True)
            if s.get('reqs_schema') != schema:  # same requirements: the extracted values are reused
                s.pop('reqs', None)
                s.pop('extraction_raw', None)
                s['reqs_schema'] = schema
            reqs_shown = {n: r.get('description', '') for n, r in spec_dict.get('requirements', {}).items()}
            s['extract'] = self._reuse('extract', self.check_extract) or self._propose(
                'onboard_extract', dict(texts=self._texts(), catalogs=spec_dict['catalogs'], requirements=reqs_shown),
                self.check_extract)
            if s['extract'] is None:
                report = self.history[-1]['report']
                self.history.append(dict(task='extract_failed', round=outer, accepted=False, report=report))
                if not _spec_related(report):  # uncovered phrasings are the rules' job: a new spec would not help
                    return self.result('extract')
                self._back_to_spec(spec_dict, report)
                continue
            s['read_gold'] = self._reuse('read_gold', self.check_read) or self._propose(
                'onboard_read', dict(gold_texts=self._gold_texts(), slots=spec_dict['slots'],
                                                                dims=spec_dict.get('dims', {}),
                                                                catalog_keys=self._catalog_keys()), self.check_read)
            if s['read_gold'] is None:
                report = self.history[-1]['report']
                self.history.append(dict(task='read_failed', round=outer, accepted=False, report=report))
                self._back_to_spec(spec_dict, report)
                continue
            report = self._guarded(self.check_soundness)
            self.history.append(dict(task='soundness', round=outer, accepted=report['accept'], report=report))
            s.setdefault('spec_attempts', []).append(dict(
                edits=s.get('last_edits'), gold_failures=len(report.get('false_fails') or []),
                failing=sorted({f.split(': ')[1].split(' (')[0].split(':')[0] for f in report.get('false_fails') or []
                                if ': ' in f})))
            if report['accept']:  # gold alone cannot reject a too-lenient rule: graded answers can
                report = self._guarded(self.check_agreement)
                self.history.append(dict(task='agreement', round=outer, accepted=report['accept'], report=report))
                if report['accept']:
                    break
            self._back_to_spec(spec_dict, report)
        else:
            last = self.history[-1]['task']
            return self.result({'extract_failed': 'extract', 'read_failed': 'read'}.get(last, last))
        s['export'] = self._propose('onboard_export', dict(gold_texts=self._gold_texts(), slots=s['spec_dict']['slots'],
                                                           read_rules=s['read_gold'],
                                                           requirements=sorted(s['spec_dict'].get('requirements', {}))),
                                    self.check_export)
        return self.result(None if s['export'] is not None else 'export')

    def result(self, failed_phase):
        s = self.state
        manifest = None
        if failed_phase is None:
            manifest = dict(name='onboarded', spec=s['spec_dict'], parser='gplan.rules:record', data=s['fields'],
                            extract=s['extract'], read_gold=s['read_gold'], export=s['export'])
        return dict(accepted=failed_phase is None, failed_phase=failed_phase, manifest=manifest,
                    history=self.history, cost=self.model.snapshot(),
                    dev_extractions=self.dev_extractions() if failed_phase is None else None,
                    dev_graded=self.dev_graded() if failed_phase is None else None,
                    dev_records=self.dev_records() if failed_phase is None else None)

    def dev_records(self):
        """Every development record the onboarding was given: index, id and digest."""
        f = self.state.get('fields') or {}
        return [dict(index=index, id=r.get(f['id']) if f.get('id') else None, record_sha256=record_digest(r))
                for index, r in enumerate(self.records)]

    def dev_graded(self):
        """The graded answers the onboarding used: record digest, answer digest, grade."""
        return [dict(record_sha256=record_digest(r), answer_sha256=answer_digest(answer), grade=bool(grade))
                for r, answer, grade in (self.graded or ())]

    def dev_extractions(self):
        """The requirement extraction of each development record, as the gates used it:
        record index, id and digest, the model's raw answers (value and evidence), the grounded
        values and the issues. Records whose requirements could not be read are absent."""
        f = self.state.get('fields') or {}
        raw = self.state.get('extraction_raw') or {}
        out = []
        for index, r in enumerate(self.records):
            e = raw.get((f.get('query'), id(r)))
            if e is None:
                continue
            out.append(dict(index=index, id=r.get(f['id']) if f.get('id') else None, record_sha256=record_digest(r),
                            query=e['query'], answers=e['answers'], reqs=e['reqs'], issues=e['issues']))
        return out
