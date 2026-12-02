"""Conservative, domain-independent artifact provenance and freshness.

Isolated prototype: no runtime hooks, model calls, or domain-specific logic.

Declared dependencies describe a contract; observed dependencies describe values
supplied in execution context. Neither establishes actual causal influence.
Unknown reads cause over-invalidation rather than unsafe artifact reuse.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json


def canonical_json(value: object) -> str:
    """Strict deterministic JSON serialization of a value."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def fingerprint(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _sha256(value: str) -> bool:
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def _identity(value: str) -> bool:
    return isinstance(value, str) and bool(value)


@dataclass(frozen=True, order=True)
class InputRef:
    identity: str
    version: int
    fingerprint: str

    def __post_init__(self) -> None:
        if (not _identity(self.identity) or type(self.version) is not int
                or self.version < 1 or not _sha256(self.fingerprint)):
            raise ValueError("invalid input identity, version or fingerprint")


@dataclass(frozen=True)
class CoOutputManifest:
    """Trusted membership of one co-output invocation, frozen by the caller.

    Group membership is stable across generations. The caller must not infer
    expected members from the outputs that actually arrived.
    """
    group: str
    generation: str
    version: int
    members: tuple[str, ...]
    attested: bool | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.members, (tuple, list)):
            raise ValueError("co-output members must be an explicit list of identities")
        object.__setattr__(self, "members", tuple(self.members))
        if (not _identity(self.group) or not _identity(self.generation)
                or type(self.version) is not int or self.version < 1):
            raise ValueError("invalid co-output invocation identity/version")
        if (len(self.members) < 2
                or any(not _identity(m) for m in self.members)
                or len(set(self.members)) != len(self.members)):
            raise ValueError("co-output members require two or more unique identities")
        if self.attested is not True:
            raise ValueError("co-output membership must be explicitly attested")
        object.__setattr__(self, "members", tuple(sorted(self.members)))


@dataclass(frozen=True)
class DynamicRead:
    """Read of data selected by a runtime index.

    The selector is tracked AND every possible source in the bounded candidate
    universe is tracked. This deliberately over-invalidates when an unselected
    candidate changes. If the universe is unknown, complete=False mandates a
    global fallback. selected is optional audit evidence, not the sole data edge.
    """
    selector: InputRef
    sources: tuple[InputRef, ...] = ()
    selected: InputRef | None = None
    # The caller must explicitly certify that the candidate universe is complete.
    complete: bool | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "sources", tuple(self.sources))
        if not isinstance(self.selector, InputRef):
            raise ValueError("dynamic selector must be an InputRef")
        if not isinstance(self.complete, bool):
            raise ValueError("dynamic complete flag must be bool")
        if any(not isinstance(x, InputRef) for x in self.sources):
            raise ValueError("dynamic sources must be InputRefs")
        if self.complete and not self.sources:
            raise ValueError("complete dynamic read needs a nonempty source universe")
        if self.selected is not None and self.selected not in self.sources:
            raise ValueError("selected source must belong to the captured universe")

    def inputs(self) -> tuple[InputRef, ...]:
        return (self.selector,) + self.sources


@dataclass(frozen=True)
class Artifact:
    identity: str
    version: int
    producer: str
    value_json: str
    fingerprint: str
    declared: tuple[InputRef, ...] = ()
    observed: tuple[InputRef, ...] = ()
    dynamic: tuple[DynamicRead, ...] = ()
    # Immutable replay/audit hashes (e.g. contract, request, response, invocation).
    evidence_hashes: tuple[tuple[str, str], ...] = ()
    # All outputs of the same invocation share group and generation.
    co_output_group: str | None = None
    generation: str | None = None
    # Hash of exogenous requirements/catalogs/config read by this artifact.
    external_fingerprint: str | None = None
    # Both flags are mandatory: no implicit completeness claim on new artifacts.
    complete: bool | None = None
    bounded: bool | None = None
    unknown_scope: tuple[str, ...] = ()

    @classmethod
    def from_value(cls, identity: str, version: int, producer: str, value: object,
                   **kwargs: object) -> Artifact:
        return cls(identity, version, producer, canonical_json(value),
                   fingerprint(value), **kwargs)

    def __post_init__(self) -> None:
        for name in ("declared", "observed", "dynamic", "unknown_scope"):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if (not _identity(self.identity) or not _identity(self.producer)
                or type(self.version) is not int or self.version < 1):
            raise ValueError("invalid artifact identity, version or producer")
        if not isinstance(self.value_json, str) or not _sha256(self.fingerprint):
            raise ValueError("invalid serialized value or fingerprint")
        try:
            raw = json.loads(self.value_json)
            if canonical_json(raw) != self.value_json or fingerprint(raw) != self.fingerprint:
                raise ValueError("artifact content fingerprint mismatch")
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("invalid artifact JSON") from exc
        if any(not isinstance(x, (tuple, list)) or len(x) != 2
               for x in self.evidence_hashes):
            raise ValueError("evidence entries must be (label, SHA-256) pairs")
        evidence = tuple((k, h) for k, h in self.evidence_hashes)
        if (any(not _identity(k) or not _sha256(h) for k, h in evidence)
                or len({k for k, _ in evidence}) != len(evidence)):
            raise ValueError("evidence labels must be unique with valid SHA-256")
        object.__setattr__(self, "evidence_hashes", evidence)
        if (any(not isinstance(r, InputRef) for r in self.declared + self.observed)
                or any(not isinstance(d, DynamicRead) for d in self.dynamic)):
            raise ValueError("invalid artifact references")
        if (type(self.complete) is not bool or type(self.bounded) is not bool
                or (self.complete and not self.bounded)):
            raise ValueError("invalid completeness/boundedness flags")
        if (any(not _identity(s) for s in self.unknown_scope)
                or (self.complete and self.unknown_scope)):
            raise ValueError("invalid unknown dependency scope")
        if (self.co_output_group is None) != (self.generation is None):
            raise ValueError("co-output group and generation must be provided together")
        if self.co_output_group is not None and (
                not _identity(self.co_output_group) or not _identity(self.generation)):
            raise ValueError("invalid co-output metadata")
        if self.external_fingerprint is not None and not _sha256(self.external_fingerprint):
            raise ValueError("invalid external fingerprint")
        refs = self.inputs()
        by_id: dict[str, InputRef] = {}
        for r in refs:
            if r.identity == self.identity:
                raise ValueError("self dependency")
            if r.identity in by_id and by_id[r.identity] != r:
                raise ValueError("conflicting versions/fingerprints of one input")
            by_id[r.identity] = r

    def inputs(self) -> tuple[InputRef, ...]:
        return (self.declared + self.observed
                + tuple(r for d in self.dynamic for r in d.inputs()))

    @property
    def ref(self) -> InputRef:
        return InputRef(self.identity, self.version, self.fingerprint)

    def value(self) -> object:
        return json.loads(self.value_json)


@dataclass(frozen=True)
class Invalidation:
    identities: frozenset[str]
    uncertain: frozenset[str]
    stale: frozenset[str]
    global_fallback: bool


@dataclass(frozen=True)
class Registry:
    """Immutable append-only history; current versions may temporarily be stale."""
    history: tuple[Artifact, ...] = field(default_factory=tuple)
    co_output_manifests: tuple[CoOutputManifest, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "history", tuple(self.history))
        object.__setattr__(self, "co_output_manifests", tuple(self.co_output_manifests))
        manifests: dict[tuple[str, str], CoOutputManifest] = {}
        stable_members: dict[str, tuple[str, ...]] = {}
        claimed_member: dict[str, str] = {}
        for declaration in self.co_output_manifests:
            if not isinstance(declaration, CoOutputManifest):
                raise ValueError("invalid co-output manifest")
            invocation = (declaration.group, declaration.generation)
            if invocation in manifests:
                raise ValueError("duplicate co-output invocation manifest")
            manifests[invocation] = declaration
            previous = stable_members.setdefault(declaration.group, declaration.members)
            if previous != declaration.members:
                raise ValueError("co-output group membership cannot change between generations")
            for member in declaration.members:
                claimed = claimed_member.setdefault(member, declaration.group)
                if claimed != declaration.group:
                    raise ValueError("co-output identity claimed by multiple groups")
        published: dict[tuple[str, str], set[str]] = {}
        known: dict[tuple[str, int], InputRef] = {}
        current: dict[str, Artifact] = {}
        for art in self.history:
            if not isinstance(art, Artifact):
                raise ValueError("history requires Artifact objects")
            prev = current.get(art.identity)
            if art.version != (1 if prev is None else prev.version + 1):
                raise ValueError("artifact versions must start at 1 and be contiguous")
            if prev is not None and prev.producer != art.producer:
                raise ValueError("artifact identity cannot change producer")
            if (art.identity in claimed_member
                    and art.co_output_group != claimed_member[art.identity]):
                raise ValueError("co-output identity cannot enter or leave its attested group")
            if art.co_output_group is not None:
                invocation = (art.co_output_group, art.generation)
                declaration = manifests.get(invocation)
                if declaration is None:
                    raise ValueError("unknown co-output group/generation: manifest required")
                if (art.identity not in declaration.members
                        or art.version != declaration.version):
                    raise ValueError("co-output member or version differs from attested invocation")
                published.setdefault(invocation, set()).add(art.identity)
            for ref in art.inputs():
                if known.get((ref.identity, ref.version)) != ref:
                    raise ValueError("missing, future or fingerprint-inconsistent dependency")
            known[(art.identity, art.version)] = art.ref
            current[art.identity] = art

        # An observed edge is as relevant as a declared edge for cycle checks.
        parents = {i: {r.identity for r in a.inputs()} for i, a in current.items()}
        pending = set(parents)
        visited: set[str] = set()
        while pending:
            ready = {n for n in pending if parents[n] <= visited}
            if not ready:
                raise ValueError("cyclic dependency union")
            pending -= ready
            visited |= ready

        # Every represented invocation has precisely its attested outputs.
        # Checking all history also rejects partially published old generations.
        for invocation, members in published.items():
            if members != set(manifests[invocation].members):
                raise ValueError("incomplete co-output invocation: atomic publication required")
        for art in current.values():
            if any(s not in current for s in art.unknown_scope):
                # A missing possible dependency cannot be safely bounded.
                raise ValueError("unknown scope contains an absent artifact")

    def current(self) -> dict[str, Artifact]:
        return {a.identity: a for a in self.history}

    def refs(self, identities: set[str] | tuple[str, ...] | list[str]) -> tuple[InputRef, ...]:
        """Capture versions and content hashes of actual context inputs."""
        current = self.current()
        if any(i not in current for i in identities):
            raise ValueError("unknown artifact in context")
        return tuple(current[i].ref for i in sorted(set(identities)))

    def append_batch(self, artifacts: tuple[Artifact, ...] | list[Artifact], *,
                     manifests: tuple[CoOutputManifest, ...] = ()) -> Registry:
        """Atomically publish complete invocations, or raise without mutating self.

        Membership manifests must come from a trusted, frozen producer contract
        independent of received outputs. Persist them with history for replay.
        """
        return Registry(self.history + tuple(artifacts),
                        self.co_output_manifests + tuple(manifests))

    def append(self, artifact: Artifact, *,
               manifest: CoOutputManifest | None = None) -> Registry:
        return self.append_batch((artifact,),
                                 manifests=(manifest,) if manifest is not None else ())

    def closure(self, changed: set[str] | tuple[str, ...] | list[str] = (),
                *, external_fingerprint: str | None = None) -> Invalidation:
        current = self.current()
        changed = set(changed)
        if not changed <= current.keys():
            raise ValueError("unknown changed artifact")
        if external_fingerprint is not None and not _sha256(external_fingerprint):
            raise ValueError("invalid external fingerprint")
        stale = {i for i, art in current.items()
                 if any(current[r.identity].ref != r for r in art.inputs())}
        uncertain = {i for i, art in current.items()
                     if not art.complete or any(not d.complete for d in art.dynamic)}
        # Missing/uncertain inputs outside a known universe require full invalidation.
        global_fallback = any(
            (not art.complete and not art.bounded)
            or any(not d.complete for d in art.dynamic)
            for art in current.values()
        )
        # No current external hash means that an artifact which used exogenous
        # context cannot prove that it is still fresh.
        external_dirty = {i for i, art in current.items()
                          if art.external_fingerprint is not None
                          and art.external_fingerprint != external_fingerprint}
        if global_fallback:
            return Invalidation(frozenset(current), frozenset(uncertain),
                                frozenset(stale), True)
        affected = changed | stale | uncertain | external_dirty
        children: dict[str, set[str]] = {i: set() for i in current}
        groups: dict[str, set[str]] = {}
        for i, art in current.items():
            for r in art.inputs():
                children[r.identity].add(i)
            # Incomplete but bounded reads are conservatively linked to their
            # declared possible scope (and the consumer is already uncertain).
            for s in art.unknown_scope:
                children[s].add(i)
            if art.co_output_group is not None:
                groups.setdefault(art.co_output_group, set()).add(i)
        # Queue-based least fixed point: each node and co-output group is
        # expanded at most once, avoiding quadratic rescans on long chains.
        queue = list(affected)
        head = 0
        expanded_groups: set[str] = set()
        while head < len(queue):
            i = queue[head]
            head += 1
            successors = children[i]
            g = current[i].co_output_group
            if g is not None and g not in expanded_groups:
                successors = successors | groups[g]
                expanded_groups.add(g)
            for child in successors:
                if child not in affected:
                    affected.add(child)
                    queue.append(child)
        return Invalidation(frozenset(affected), frozenset(uncertain),
                            frozenset(stale), False)

    def can_reuse(self, identity: str, *,
                  external_fingerprint: str | None = None) -> bool:
        if identity not in self.current():
            raise ValueError("unknown artifact")
        return identity not in self.closure(external_fingerprint=external_fingerprint).identities

    def assert_fresh(self, identities: set[str] | None = None, *,
                     external_fingerprint: str | None = None) -> None:
        current = self.current()
        identities = set(current) if identities is None else set(identities)
        if not identities <= current.keys():
            raise ValueError("unknown artifact")
        stale = identities & self.closure(external_fingerprint=external_fingerprint).identities
        if stale:
            raise ValueError("stale or uncertain artifacts: " + ", ".join(sorted(stale)))
