"""RQ0 import and intervention contracts. Deliberately contains no model executor."""
from dataclasses import dataclass
import hashlib
import json
from typing import Literal

from .direct_plan import ParsedPlan, parse_direct_v2
from .task_dag import Artifact, ArtifactRef, Provenance, Registry


STRATEGIES = ('R0', 'R1', 'R-upstream')
REPAIR_PROMPT_VERSION = 'rq0-repair-preview-v0.1'


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def import_b0(parsed: ParsedPlan, *, query: str, references: str, original_text: str) -> Registry:
    if not parsed.valid:
        raise ValueError('Structural validation must pass before DAG import')
    original = parse_direct_v2(original_text, expected_days=len(parsed.plan))
    if not original.valid or original.plan != parsed.plan:
        raise ValueError('Parsed values must match the original B0 text')
    sources = (('query', digest(query)), ('references', digest(references)), ('b0_plan', digest(original_text)))
    unknown = Provenance(sources, False, False,
                         'B0 monolithic output: decision-level reads unobserved; extraction is not generation provenance')
    history = []
    def add(identity, kind, value, parents):
        history.append(Artifact(identity, 1, kind, 'b0-import-v1:' + identity, json.dumps(value),
                                tuple(ArtifactRef(p, 1) for p in parents), (), unknown))
    add('route', 'route', [d['current_city'] for d in parsed.plan], [])
    for day in parsed.plan:
        n = day['days']
        transport = f'transport:{n}'
        add(transport, 'transport', day['transportation'], ['route'])
        add(f'lodging:{n}', 'lodging', day['accommodation'], ['route', transport])
        add(f'meals:{n}', 'meals', {f: day[f] for f in ('breakfast', 'lunch', 'dinner')}, ['route', transport])
        add(f'activities:{n}', 'activities', day['attraction'], ['route', transport])
    inputs = [a.identity for a in history]
    # This node is an operational contract, not a claim about B0 construction order.
    add('global', 'global', {'query_sha256': digest(query), 'budget': 'requires verification'}, inputs)
    return Registry(tuple(history))


@dataclass(frozen=True)
class RepairBudget:
    max_calls: int = 1
    max_attempts: int = 1
    max_output_tokens: int = 4096
    max_estimated_input_tokens: int = 65000  # frozen byte estimator admission units, not actual tokens
    timeout_seconds: int = 180
    episode_seconds: int = 240

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in (
                self.max_calls, self.max_attempts, self.max_output_tokens,
                self.max_estimated_input_tokens, self.timeout_seconds, self.episode_seconds)):
            raise ValueError('Budget fields must be positive integers')
        if self.max_calls != 1 or self.max_attempts != 1:
            raise ValueError('v0.1 contract permits only one call and one attempt')
        if self.timeout_seconds >= self.episode_seconds:
            raise ValueError('Episode budget must include local overhead')


@dataclass(frozen=True)
class Intervention:
    strategy: str
    target: tuple[str, ...]
    invalidated: tuple[str, ...]
    symptom: str
    global_fallback: bool
    budget: RepairBudget
    candidates: tuple[str, ...]


def propose(registry: Registry, strategy: Literal['R0', 'R1', 'R-upstream'], *, symptom: str,
            budget: RepairBudget = RepairBudget()) -> Intervention:
    current = registry.current()
    if strategy not in STRATEGIES or symptom not in current or current[symptom].kind == 'global':
        raise ValueError('Unknown strategy or non-generative symptom')
    generative = {i for i, a in current.items() if a.kind != 'global'}
    ancestors = registry.ancestors({symptom}) & generative
    # Root-most declared/observed ancestor; lexical tie break. No causal or cost claim.
    candidates = tuple(sorted(ancestors, key=lambda i: (len(registry.ancestors({i})), i)))
    if strategy == 'R0':
        target = tuple(sorted(generative))
    elif strategy == 'R1':
        target = (symptom,)
    else:
        if not candidates:
            raise ValueError('No upstream candidate: record not_identifiable, do not substitute R0')
        target = (candidates[0],)
    invalidation = registry.invalidate(target)
    return Intervention(strategy, target, tuple(sorted(invalidation.identities)), symptom,
                        invalidation.global_fallback, budget, candidates)


def repair_prompt(*, query: str, references: str, original_text: str, registry: Registry,
                  findings, intervention: Intervention) -> str:
    """Reviewable prompt preview only; this function cannot send a request.

    The common state is byte-identical across strategies; only treatment differs.
    Callers must admit by the frozen context/budget policy before any future send.
    """
    state = {
        'query': query, 'reference_information': references, 'initial_plan': original_text,
        'artifacts': [dict(identity=a.identity, version=a.version, kind=a.kind,
                           producer=a.producer, value=a.value(),
                           declared=[(r.identity, r.version) for r in a.declared],
                           observed=[(r.identity, r.version) for r in a.observed],
                           provenance_complete=a.provenance.complete,
                           provenance_bounded=a.provenance.bounded,
                           sources=a.provenance.sources) for a in registry.current().values()],
        'feedback': [dict(check=f.check, state=f.state.value, scope=f.scope,
                          evidence=f.evidence, mandatory=f.mandatory) for f in findings],
    }
    treatment = dict(strategy=intervention.strategy, target=intervention.target,
                     invalidated=intervention.invalidated,
                     global_fallback=intervention.global_fallback)
    return (
        'RQ0 repair preview v0.1. Use only the query and public references below. '
        'Feedback reports symptoms, not proven causes. UNKNOWN means unverified. '
        'R0 replans all decisions; R1 directly targets the symptomatic artifact; '
        'R-upstream directly targets the nominated earlier decision. Rebuild invalidated '
        'dependents as necessary; global_fallback means selective reuse is unsafe. '
        'Preserve values outside the invalidated set exactly. Return a complete Direct plan '
        'with Day N, Current City, Transportation, Breakfast, Attraction, Lunch, Dinner, '
        'Accommodation labels in that order, using the initial plan syntax. No prose/fences.\n'
        + json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        + '\nTREATMENT\n' + json.dumps(treatment, sort_keys=True, separators=(',', ':'))
    )
