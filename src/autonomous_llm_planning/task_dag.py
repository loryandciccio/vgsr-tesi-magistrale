"""Immutable artifact history and conservative dependency closure; no scheduler."""
from dataclasses import dataclass
import json


@dataclass(frozen=True, order=True)
class ArtifactRef:
    identity: str
    version: int

    def __post_init__(self):
        if not isinstance(self.identity, str) or not self.identity or type(self.version) is not int or self.version < 1:
            raise ValueError('Invalid dependency identity/version')


@dataclass(frozen=True)
class Provenance:
    sources: tuple[tuple[str, str], ...]  # source identity and SHA-256
    complete: bool
    bounded: bool  # missing input universe is known; otherwise global fallback
    note: str

    def __post_init__(self):
        object.__setattr__(self, 'sources', tuple(tuple(s) for s in self.sources))
        identities = set()
        for identity, checksum in self.sources:
            if (not isinstance(identity, str) or not identity or identity in identities
                    or not isinstance(checksum, str) or len(checksum) != 64
                    or any(c not in '0123456789abcdef' for c in checksum)):
                raise ValueError('Sources require unique identities and SHA-256 checksums')
            identities.add(identity)


@dataclass(frozen=True)
class Artifact:
    identity: str
    version: int
    kind: str
    producer: str
    value_json: str
    declared: tuple[ArtifactRef, ...]
    observed: tuple[ArtifactRef, ...]
    provenance: Provenance

    def __post_init__(self):
        object.__setattr__(self, 'declared', tuple(self.declared))
        object.__setattr__(self, 'observed', tuple(self.observed))
        if not isinstance(self.provenance, Provenance):
            raise ValueError('Explicit provenance record required, even if incomplete')

    @property
    def ref(self):
        return ArtifactRef(self.identity, self.version)

    def value(self):
        return json.loads(self.value_json)  # returns an isolated copy


@dataclass(frozen=True)
class Invalidation:
    identities: frozenset[str]
    uncertain: frozenset[str]
    global_fallback: bool


@dataclass(frozen=True)
class Registry:
    history: tuple[Artifact, ...]

    def __post_init__(self):
        object.__setattr__(self, 'history', tuple(self.history))
        seen = {}
        for artifact in self.history:
            if (any(not isinstance(v, str) or not v for v in (artifact.identity, artifact.producer, artifact.kind))
                    or type(artifact.version) is not int or artifact.version < 1):
                raise ValueError('Invalid artifact identity, producer, kind or version')
            json.loads(artifact.value_json)
            versions = seen.setdefault(artifact.identity, [])
            if artifact.version != len(versions) + 1:
                raise ValueError('Versions must be unique and contiguous from 1')
            if versions and (artifact.producer, artifact.kind) != (versions[0].producer, versions[0].kind):
                raise ValueError('Identity cannot change producer or kind')
            versions.append(artifact)
        refs = {a.ref for a in self.history}
        for artifact in self.history:
            for ref in artifact.declared + artifact.observed:
                if ref not in refs or ref.identity == artifact.identity:
                    raise ValueError('Missing dependency/version or self dependency')
        # Check the union, including observed edges omitted from contracts.
        parents = self.parents()
        pending = set(parents)
        done = set()
        while pending:
            ready = {i for i in pending if parents[i] <= done}
            if not ready:
                raise ValueError('Dependency union is cyclic')
            pending -= ready
            done |= ready

    def current(self):
        return {a.identity: a for a in self.history}

    def parents(self):
        return {i: {r.identity for r in a.declared + a.observed}
                for i, a in self.current().items()}

    def ancestors(self, identities):
        identities = set(identities)
        self._require_known(identities)
        parents = self.parents()
        found = set()
        frontier = set(identities)
        while frontier:
            frontier = set().union(*(parents[i] for i in frontier)) - found
            found |= frontier
        return frozenset(found - identities)

    def _require_known(self, identities):
        if not set(identities) <= self.current().keys():
            raise ValueError('Unknown artifact identity')

    def invalidate(self, changed, *, context_matches=True):
        changed = set(changed)
        self._require_known(changed)
        current = self.current()
        uncertain = {i for i, a in current.items() if not a.provenance.complete or not a.provenance.sources}
        stale = {i for i, a in current.items() for r in a.declared + a.observed
                 if current[r.identity].version != r.version}
        global_fallback = (not context_matches or bool(stale)
                           or any(not a.provenance.bounded for a in current.values()))
        if global_fallback:
            uncertain = set(current)
        closure = changed | uncertain
        while True:
            expanded = closure | {i for i, parents in self.parents().items() if parents & closure}
            if closure == expanded:
                break
            closure = expanded
        return Invalidation(frozenset(closure), frozenset(uncertain), global_fallback)

    def append(self, artifact):
        """Old versions survive; stale current consumers force fallback until rebuilt."""
        return Registry(self.history + (artifact,))
