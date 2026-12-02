"""v0.2 target candidates from all operational FAIL scopes, not a cause estimator."""
from dataclasses import dataclass
from itertools import combinations

from .operational_verifier import State
from .task_dag import Registry


@dataclass(frozen=True)
class Candidate:
    strategy: str
    targets: tuple[str, ...]
    covered_findings: tuple[int, ...]
    invalidated: tuple[str, ...]
    global_fallback: bool


def candidates(registry: Registry, findings, *, max_candidates=12, max_compound=2):
    if type(max_candidates) is not int or max_candidates < 3 or max_compound != 2:
        raise ValueError('v0.2 uses a cap >=3 and singles/pairs only')
    current = registry.current()
    generative = {i for i, a in current.items() if a.kind != 'global'}
    scopes = [(n, set(f.scope) & generative) for n, f in enumerate(findings) if f.state == State.FAIL]
    if not scopes:
        return ()
    # Never silently truncate an unknown constraint scope to convenient artifacts.
    if any(not set(findings[n].scope) <= current.keys() or not scope for n, scope in scopes):
        raise ValueError('FAIL scope missing or incompatible with this DAG; localization unknown')
    local = set().union(*(scope for _, scope in scopes))
    upstream = set()
    for symptom in local:
        # Closest recorded/declared input decisions first. A root is not preferred.
        upstream |= registry.parents()[symptom] & generative
    def make(strategy, targets):
        targets = tuple(sorted(targets))
        invalid = registry.invalidate(targets)
        # Incidence plausibility only: not predicted recovery or causal coverage.
        covered = tuple(n for n, scope in scopes if scope & set(invalid.identities))
        return Candidate(strategy, targets, covered, tuple(sorted(invalid.identities)), invalid.global_fallback)
    result = [make('R0', generative)]
    # One result per strategy can be a single OR a compound; keep all singles
    # before pairs, spanning all FAIL scopes rather than choosing only first FAIL.
    for strategy, pool in (('R1', local), ('R-upstream', upstream)):
        ordered = sorted(pool)
        targets = [(i,) for i in ordered] + list(combinations(ordered, 2))
        # Reserve a fair cap for each strategy. Rank by incidence count, not cost
        # or number of ancestors. With equal coverage prefer singles, then ids.
        proposed = [make(strategy, t) for t in targets]
        proposed.sort(key=lambda c: (-len(c.covered_findings), len(c.targets), c.targets))
        result.extend(proposed[:(max_candidates - 1) // 2])
    return tuple(result)
