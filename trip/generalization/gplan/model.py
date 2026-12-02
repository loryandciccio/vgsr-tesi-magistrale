"""Model interface, generic prompt rendering and accounting.

The core only sends structured payloads; ``render`` turns them into chat
messages, identical for every domain. No network client lives here: a live
backend must be a reviewed adapter under a frozen protocol (see the README).
"""
import copy
import json
from contextlib import contextmanager
from threading import RLock


class RunStop(RuntimeError):
    """The run must stop: not an answer of the model, and never a failed trial.

    Raised by the infrastructure (transport halted on an uncertain POST, call cap
    reached, a replay without the recorded call, a missing authorization). Repair
    loops treat a model failure as a rejected trial; a ``RunStop`` passes through
    them, so an infrastructure stop can never be scored as a failure of an arm.
    """

INSTRUCTIONS = {
    'extract': ('Extract the listed requirements from the request. For each one return '
                '{"value": ..., "evidence": "<verbatim span of the request>"}, or null when the '
                'request does not state it. Do not infer values that are not written.'),
    'decide': ('Fill the listed slots of one plan step. Use only keys from the candidates; '
               'null means deliberately empty. Respect the decided context and the feedback. '
               'If an objective is given, prefer the values that make it best while keeping every constraint.'),
    'replan': ('Rewrite the whole plan: return a value for every listed cell, using only catalog keys. '
               'The feedback lists the problems of the current plan. '
               'If an objective is given, make it as good as possible while keeping every constraint.'),
    'direct': ('Write the whole plan in one answer: return a value for every listed cell, using only '
               'catalog keys (null = deliberately empty). '
               'If an objective is given, make it as good as possible while keeping every constraint.'),
    'edges': ('Propose extra dependency edges [from_node, to_node] between the listed plan steps '
              'when a later step should see an earlier decision. Return {"edges": [...]}.'),
    'onboard_fields': ('Given sample records of a planning dataset, name the fields that hold the id, the request '
                       '(query), the reference context (if separate from the query) and the gold plan. '
                       'Return {"id": ..., "query": ..., "context": ..., "gold": ...}.'),
    'onboard_spec': ('Write a domain specification in the given JSON language for this planning task. '
                     'Fix every problem in previous_report and soundness. If previous_proposal is given, it was '
                     'rejected: return a corrected spec that changes at least one expression listed in '
                     'previous_report.fix_targets; never return the same spec again.'),
    'onboard_spec_edit': ('current_spec was rejected for the reasons in previous_report and soundness (with the '
                          'concrete values of the failures). Return only the changes: {"edits": {path: new value}}, '
                          'e.g. {"edits": {"slots.end_day.derive": [...], "constraints.total.check": [...]}}. Paths: '
                          'slots.NAME, slots.NAME.FIELD, constraints.ID, constraints.ID.FIELD, constraints.+ (add), '
                          'requirements.NAME, catalogs.NAME, dims.NAME, objective; null removes. Change at least one '
                          'of previous_report.fix_targets (they include every derivation the failing cells depend '
                          'on). earlier_attempts lists edits already tried with the number of gold failures they '
                          'left: do not repeat them; compare the derived values with the days stated in the gold '
                          'text. If focus is given, this answer MUST change that path (it is a suspect not explored yet).'),
    'onboard_extract': ('Write extraction rules (regex with named groups) that turn the context text into rows '
                        'of the given catalogs. Every number in the text must be matched by some rule. '
                        'If add_rules_for is given, previous_proposal is kept: return only the NEW rules that match '
                        'those sentences (they are added to the previous ones). Return {"rules": [...]}.'),
    'onboard_read': ('Write reading rules (regex with named groups) that turn a plan text into the decided '
                     'cells, in order of appearance. Return {"rules": [...]}.'),
    'onboard_export': ('Write an export template that renders the plan cells in the output format of the gold '
                       'plans, so that the reading rules recover the same cells.'),
    'induce_spec': ('Write a domain specification in the given JSON language for this task. '
                    'Return the spec object only. Fix every problem listed in the report.'),
}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), default=str)


def render(task, payload):
    system = 'You are a planning component. Answer with one JSON object and nothing else. ' + INSTRUCTIONS[task]
    return [dict(role='system', content=system), dict(role='user', content=canonical(payload))]


class Meter:
    """Wrap a model with conservative pre-dispatch accounting (character units, not tokens)."""
    def __init__(self, model):
        self.model = model
        self.calls, self.units_in, self.units_out, self.log = {}, 0, 0, []
        self.completed_calls = 0
        self.failed_calls = 0
        self.uncertain_calls = 0
        self._call_limits = []
        self._lock = RLock()
        self._repeats = None          # reuse_repeats scope: {request: answer}
        self.repeats_served = 0

    @contextmanager
    def limit_calls(self, additional_calls):
        """Hard pre-dispatch wallet, including nested scopes."""
        if not isinstance(additional_calls, int) or additional_calls < 0:
            raise ValueError('additional_calls must be a nonnegative integer')
        marker = object()
        with self._lock:
            self._call_limits.append((marker, self.total_calls + additional_calls))
        try:
            yield self
        finally:
            # Independently ending scopes need not be LIFO across threads.
            with self._lock:
                self._call_limits = [(key, limit) for key, limit in self._call_limits
                                     if key is not marker]

    @contextmanager
    def reuse_repeats(self):
        """Inside this scope a request identical to one already answered in it (same task,
        same rendered messages) is served from that answer and never dispatched: with
        deterministic decoding (temperature 0) re-sending it can only spend a call. Served
        repeats are not calls; they are counted in ``repeats_served``."""
        with self._lock:
            outer, self._repeats = self._repeats, {}
        try:
            yield self
        finally:
            with self._lock:
                self._repeats = outer

    def complete(self, task, payload):
        messages = render(task, payload)
        key = None
        with self._lock:
            if self._repeats is not None:
                key = canonical(messages)
                if key in self._repeats:
                    self.repeats_served += 1
                    return copy.deepcopy(self._repeats[key])
        answer = self._dispatch(task, payload, messages)
        if key is not None:
            with self._lock:
                if self._repeats is not None:
                    self._repeats[key] = copy.deepcopy(answer)
        return answer

    def _dispatch(self, task, payload, messages):
        units = sum(len(m['content']) for m in messages)
        # Serialize budget check + debit; never lock over the model dispatch.
        with self._lock:
            if any(self.total_calls >= limit for _, limit in self._call_limits):
                raise RuntimeError('call_budget_exhausted_before_dispatch')
            self.calls[task] = self.calls.get(task, 0) + 1
            self.units_in += units
            entry = dict(task=task, units_in=units, status='attempted')
            self.log.append(entry)
        try:
            answer = self.model.complete(task, payload)
            output_units = len(canonical(answer))
        except Exception as exc:
            # A timeout or transport error may have reached the provider.
            with self._lock:
                self.failed_calls += 1
                self.uncertain_calls += 1
                entry.update(status='uncertain', error_type=type(exc).__name__)
            raise
        with self._lock:
            self.completed_calls += 1
            self.units_out += output_units
            entry.update(status='completed', units_out=output_units)
        return answer

    @property
    def total_calls(self):
        with self._lock:
            return sum(self.calls.values())

    def snapshot(self):
        with self._lock:
            return dict(calls=dict(self.calls), total_calls=self.total_calls,
                        attempted_calls=self.total_calls, completed_calls=self.completed_calls,
                        failed_calls=self.failed_calls, uncertain_calls=self.uncertain_calls,
                        units_in=self.units_in, units_out=self.units_out)


def unwrap(answer, expected):
    """Open a single wrapper object around the expected keys, e.g. {"requirements": {...}} or {"spec": {...}}.

    Models often add one level of nesting; when the answer has none of the expected keys at the top
    level but exactly one key whose value holds some of them, that value is the answer.
    """
    expected = set(expected)
    if not isinstance(answer, dict) or not expected or answer.keys() & expected:
        return answer
    inner = [v for v in answer.values() if isinstance(v, dict) and v.keys() & expected]
    return inner[0] if len(answer) == 1 and len(inner) == 1 else answer


def parse_json_answer(text):
    """Strict JSON object from a model reply; tolerates only a surrounding code fence."""
    text = text.strip()
    if text.startswith('```'):
        text = text.split('\n', 1)[1] if '\n' in text else ''
        text = text.rsplit('```', 1)[0]
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError('answer_is_not_a_json_object')
    return value


class ChatBackend:
    """Adapter for a real chat model. ``send(messages) -> str`` is injected by the caller.

    No network code here on purpose: a live run must wrap the project's reviewed
    transport under a frozen protocol, ledger and explicit authorization.
    An unparsable answer becomes ``{}`` (every cell empty), recorded in ``errors``.
    """

    def __init__(self, send):
        self.send, self.errors = send, []

    def complete(self, task, payload):
        reply = self.send(render(task, payload))
        try:
            return parse_json_answer(reply)
        except (ValueError, json.JSONDecodeError) as exc:
            self.errors.append(dict(task=task, error=str(exc)[:200]))
            return {}


class PolicyModel:
    """Offline stand-in for a model: ``policy(task, payload) -> dict``. For tests only."""

    def __init__(self, policy):
        self.policy = policy

    def complete(self, task, payload):
        return json.loads(canonical(self.policy(task, payload)))  # detached copy
