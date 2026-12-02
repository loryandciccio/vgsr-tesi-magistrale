"""v0.2 deterministic artifact construction/reexecution, with recorded supplied inputs.

Trusted pure producers only. Supplied input is information flow, not causality.
There is deliberately no model/client/network executor here.
"""
from dataclasses import dataclass
import hashlib
import json
from time import perf_counter
from types import MappingProxyType
from typing import Callable

from .task_dag import Artifact, ArtifactRef, Provenance, Registry


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@dataclass(frozen=True)
class Producer:
    identity: str
    kind: str
    implementation: str
    declared: tuple[str, ...]
    supplied: tuple[str, ...]
    external: tuple[str, ...]
    run: Callable

    def __post_init__(self):
        for field in ('declared', 'supplied', 'external'):
            object.__setattr__(self, field, tuple(getattr(self, field)))

    def contract(self):
        return dict(identity=self.identity, kind=self.kind, implementation=self.implementation,
                    declared=self.declared, supplied=self.supplied, external=self.external)


@dataclass(frozen=True)
class Execution:
    phase: str
    identity: str
    version: int
    implementation: str
    supplied: tuple[ArtifactRef, ...]
    external: tuple[tuple[str, str], ...]
    output_sha256: str | None
    status: str
    seconds: float
    calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None


class ProducerFailure(RuntimeError):
    def __init__(self, events):
        super().__init__('Deterministic producer failed; partial executions retained, no state accepted')
        self.events = tuple(events)


@dataclass(frozen=True)
class Snapshot:
    registry: Registry
    producers: tuple[Producer, ...]
    external_json: str
    executions: tuple[Execution, ...]


@dataclass(frozen=True)
class ChangeSet:
    invalidated: tuple[str, ...]
    regenerated: tuple[str, ...]
    changed: tuple[str, ...]
    unchanged_regenerated: tuple[str, ...]
    reused: tuple[str, ...]
    global_fallback: bool


def source_hashes(producer, external):
    return (('contract:' + producer.identity, checksum(producer.contract())),
            *((name, checksum(external[name])) for name in producer.external))


def validate_producers(producers, external):
    by_id = {p.identity: p for p in producers}
    if len(by_id) != len(producers) or not producers:
        raise ValueError('Nonempty unique producer identities required')
    for p in producers:
        if (not p.identity or not p.kind or not p.implementation
                or any(len(xs) != len(set(xs)) for xs in (p.declared, p.supplied, p.external))
                or not set(p.declared + p.supplied) <= by_id.keys()
                or p.identity in p.declared + p.supplied
                or not set(p.external) <= external.keys()
                or any(name.startswith('contract:') for name in p.external)):
            raise ValueError('Invalid producer contract or unavailable inputs')
    pending, order = set(by_id), []
    while pending:
        ready = sorted(i for i in pending if set(by_id[i].declared + by_id[i].supplied) <= set(order))
        if not ready:
            raise ValueError('Producer input union is cyclic')
        order.extend(ready)
        pending -= set(ready)
    return by_id, order


def reusable(snapshot, *, external=None, producers=None):
    """Return artifacts admissible for reuse; source hashes and transitive versions checked."""
    external = json.loads(snapshot.external_json) if external is None else external
    producers = snapshot.producers if producers is None else tuple(producers)
    by_id, _ = validate_producers(producers, external)
    current = snapshot.registry.current()
    if set(current) != set(by_id):
        raise ValueError('Topology identity changes need a new construction, not selective repair')
    previous = {p.identity: p for p in snapshot.producers}
    if any(p.run is not previous[i].run and p.implementation == previous[i].implementation
           for i, p in by_id.items()):
        raise ValueError('Changed producer implementation requires an explicit revision')
    changed_sources = {i for i, a in current.items()
                       if a.provenance.sources != source_hashes(by_id[i], external)}
    invalid = snapshot.registry.invalidate(changed_sources)
    return frozenset(set(current) - invalid.identities)


def construct(producers, external):
    producers = tuple(producers)
    # Canonical round-trip isolates caller-owned mutable values before any producer runs.
    external_json = canonical(external)
    external = json.loads(external_json)
    by_id, order = validate_producers(producers, external)
    registry, events = Registry(()), []
    for identity in order:
        registry = _execute(registry, by_id[identity], external, 'construction', events)
    return Snapshot(registry, producers, external_json, tuple(events))


def _execute(registry, producer, external, phase, events):
    current = registry.current()
    supplied = tuple(current[i].ref for i in producer.supplied)
    declared = tuple(current[i].ref for i in producer.declared)
    sources = source_hashes(producer, external)
    # Each mapping contains only explicitly supplied inputs, detached from the registry.
    inputs = MappingProxyType({i: canonical(current[i].value()) for i in producer.supplied})
    ext = MappingProxyType({i: canonical(external[i]) for i in producer.external})
    version = current[producer.identity].version + 1 if producer.identity in current else 1
    start = perf_counter()
    try:
        value_json = canonical(producer.run(inputs, ext))
    except Exception:
        events.append(Execution(phase, producer.identity, version, producer.implementation, supplied,
                                sources, None, 'error', perf_counter() - start))
        raise ProducerFailure(events) from None
    events.append(Execution(phase, producer.identity, version, producer.implementation, supplied,
                            sources, hashlib.sha256(value_json.encode()).hexdigest(), 'success', perf_counter() - start))
    artifact = Artifact(producer.identity, version, producer.kind, 'producer:' + producer.identity,
                        value_json, declared, supplied,
                        Provenance(sources, True, True, 'Trusted deterministic producer; all supplied inputs logged, not inferred causal reads'))
    return registry.append(artifact)


def reexecute(snapshot, targets, *, producers=None, external=None):
    """Atomic accepted snapshot: rebuild every invalidated identity, preserve history.

    Failure returns no candidate snapshot; ProducerFailure retains attempted event costs.
    """
    producers = snapshot.producers if producers is None else tuple(producers)
    external = json.loads(snapshot.external_json) if external is None else json.loads(canonical(external))
    by_id, order = validate_producers(producers, external)
    current = snapshot.registry.current()
    if set(current) != set(by_id):
        raise ValueError('Identity universe cannot change in selective reexecution')
    # Source changes are independently seeded even outside the nominated target.
    safe = reusable(snapshot, external=external, producers=producers)
    invalidation = snapshot.registry.invalidate(set(targets) | (set(current) - safe))
    events = []
    registry = snapshot.registry
    for identity in order:
        if identity in invalidation.identities:
            registry = _execute(registry, by_id[identity], external, 'repair', events)
    candidate = Snapshot(registry, producers, canonical(external), snapshot.executions + tuple(events))
    if reusable(candidate) != frozenset(current):
        raise ValueError('Candidate retains uncertain provenance or stale dependencies')
    after = registry.current()
    changed = tuple(sorted(i for i in current if current[i].value_json != after[i].value_json))
    regenerated = tuple(sorted(invalidation.identities))
    changes = ChangeSet(regenerated, regenerated, changed,
                        tuple(i for i in regenerated if i not in changed), tuple(sorted(set(current) - set(regenerated))),
                        invalidation.global_fallback)
    validate_changes(snapshot, candidate, changes)
    return candidate, changes


def validate_changes(before, after, changes):
    """Concrete output contract: no out-of-mask writes or version-only fake reuse."""
    old, new = before.registry.current(), after.registry.current()
    if set(old) != set(new) or set(changes.regenerated) != set(changes.invalidated):
        raise ValueError('Invalid output identity universe or missing regeneration')
    regenerated = {i for i in old if new[i].version != old[i].version}
    changed = {i for i in old if new[i].value_json != old[i].value_json}
    if (regenerated != set(changes.regenerated) or changed != set(changes.changed)
            or set(changes.reused) != set(old) - regenerated
            or set(changes.unchanged_regenerated) != regenerated - changed
            or set(changes.reused) & changed):
        raise ValueError('Change accounting mismatch')
    for i in old:
        if i in regenerated:
            if new[i].version != old[i].version + 1:
                raise ValueError('Every executed producer creates exactly one new version')
        elif old[i] != new[i]:
            raise ValueError('Reused artifact modified')
    if after.registry.history[:len(before.registry.history)] != before.registry.history:
        raise ValueError('Artifact history rewritten')
    if set(reusable(after)) != set(new):
        raise ValueError('Invalid dependency/source reuse')
    events = after.executions[len(before.executions):]
    if after.executions[:len(before.executions)] != before.executions or {e.identity for e in events} != regenerated or len(events) != len(regenerated):
        raise ValueError('Regeneration must be backed by execution events')
    for event in events:
        artifact = new[event.identity]
        if (event.status != 'success' or event.version != artifact.version
                or event.supplied != artifact.observed or event.external != artifact.provenance.sources
                or event.output_sha256 != hashlib.sha256(artifact.value_json.encode()).hexdigest()):
            raise ValueError('Execution evidence does not match the resulting artifact')


def cost_summary(events):
    """No API token measurements are invented for deterministic producer events."""
    result = {}
    for phase in sorted({e.phase for e in events}):
        phase_events = [e for e in events if e.phase == phase]
        api = [e for e in phase_events if e.calls]
        costs = dict(executions=len(phase_events), calls=sum(e.calls for e in phase_events),
                     seconds=sum(e.seconds for e in phase_events))
        for field in ('input_tokens', 'output_tokens', 'reasoning_tokens'):
            known = [getattr(e, field) for e in api if getattr(e, field) is not None]
            costs[field] = sum(known) if api and len(known) == len(api) else None
            costs[field + '_known_subtotal'] = sum(known) if known else None
            costs[field + '_unknown_api_events'] = len(api) - len(known)
        result[phase] = costs
    return result
