"""Runtime adapter for the audited generic provenance and DAG machinery.

Opt-in only: historical/default gplan runs do not fabricate provenance.
The producer contract, previous decision context, derived reads, and
external snapshot are all represented conservatively. This is an artifact
freshness certificate, not proof that the domain specification is complete.
"""
from __future__ import annotations

from dataclasses import asdict
from .provenance_v2 import Artifact, CoOutputManifest, Registry, fingerprint
from .spec import derived_values_match, references
from .verify import Finding


class FreshnessError(RuntimeError):
    """Current plan cannot be demonstrated fresh against its recorded inputs."""


def snapshot_fingerprint(spec, run):
    """Freeze all exogenous inputs that could influence an invocation."""
    return fingerprint(dict(
        spec=asdict(spec), query=run.query, catalogs=run.catalogs,
        requirements=run.reqs,
        graph=dict(nodes={n: asdict(x) for n, x in sorted(run.graph.nodes.items())},
                   edges=sorted(map(list, run.graph.edges)),
                   guards=sorted(map(list, run.graph.guard_edges)),
                   order=run.graph.order, strategy=run.graph.strategy,
                   cell_node=run.graph.cell_node, rejected=run.graph.rejected,
                   relevant={cell: [(constraint, env) for constraint, env in entries]
                             for cell, entries in sorted(run.graph.relevant.items())}),
    ))


def initialize(run, spec):
    if getattr(run, 'registry', None) is not None:
        raise FreshnessError('registry already initialized')
    run.registry = Registry()
    run.external_fingerprint = snapshot_fingerprint(spec, run)


def _current(run, spec):
    if getattr(run, 'registry', None) is None:
        raise FreshnessError('missing verified provenance: reconstruction from a final plan is forbidden')
    if run.external_fingerprint != snapshot_fingerprint(spec, run):
        raise FreshnessError('external spec/requirements/catalog/graph snapshot has changed')
    return run.registry.current()


def assert_fresh(run, spec, plan, required=None):
    """Validate requested artifacts AND equality of plan values against their hashes."""
    current = _current(run, spec)
    ids = set(current) if required is None else set(required)
    if not ids <= set(current):
        raise FreshnessError('missing recorded artifact identities: ' + repr(sorted(ids - set(current))))
    for identity in ids:
        if identity not in plan or current[identity].fingerprint != fingerprint(plan[identity]):
            raise FreshnessError('plan/registry mismatch for ' + identity)
    try:
        run.registry.assert_fresh(ids, external_fingerprint=run.external_fingerprint)
        if not derived_values_match(spec, run.catalogs, run.reqs, plan, ids):
            raise FreshnessError('recorded deterministic output differs from recomputed value')
    except (ValueError, TypeError, KeyError, IndexError, OverflowError,
            ZeroDivisionError) as exc:
        raise FreshnessError('cannot attest deterministic freshness: ' + str(exc)) from exc


def _declared_reads(run, spec, node):
    graph = run.graph
    parents = {a for a, b in graph.edges | graph.guard_edges if b == node.id}
    cells = {cell for nid in parents for cell in graph.nodes[nid].cells}
    # Derivations can observe a selector and an entire index universe even
    # when a particular runtime evaluation reads a smaller subset.
    for slot_name, cell in zip(node.slots, node.cells):
        expr = spec.slots[slot_name].derive
        if expr is not None:
            env = {'i': node.index} if node.index is not None else {}
            cells.update(c for c, _ in references(spec, expr, run.catalogs, run.reqs, env))
    return cells - set(node.cells)


def blocking_contract_errors(errors):
    # Never treat permitted legacy skips or advice about pruned previews as
    # malformed model output; all other contract errors are blocking.
    return tuple(str(e) for e in errors
                 if e != 'no_candidates' and 'outside_pruned_candidates' not in str(e))


def contract_findings(run):
    """Bind each producer's current contract to registry version and evidence."""
    current = run.registry.current() if run.registry is not None else {}
    violations = []
    for nid in run.graph.order:
        node = run.graph.nodes[nid]
        errors = run.output_contracts.get(nid, ())
        versions = {current[c].version for c in node.cells if c in current}
        if len(versions) != 1 or any(c not in current for c in node.cells):
            raise FreshnessError('missing current producer contract for ' + nid)
        version = next(iter(versions))
        payload = dict(node=nid, errors=list(errors))
        expected = fingerprint(payload)
        for cell in node.cells:
            if ('output_contract', expected) not in current[cell].evidence_hashes:
                raise FreshnessError('output contract evidence mismatch for ' + cell)
        if errors:
            violations.append(Finding('_output_contract:' + nid, (), 'FAIL',
                                      frozenset(node.cells), True,
                                      'Model output contract violated: ' + nid))
    return violations


def assert_contract_valid(run):
    violations = contract_findings(run)
    if violations:
        raise FreshnessError('unresolved output contract violations: ' +
                             ', '.join(f.label for f in violations))


def record_node(run, spec, node, plan, *, context_reads=(), evidence_hashes=(),
                contract_errors=()):
    """Publish all cells of one invocation atomically, with observed sibling context."""
    current = _current(run, spec)
    declared = _declared_reads(run, spec, node)
    observed = set(context_reads) - set(node.cells)
    needed = declared | observed
    missing = needed - set(current)
    if missing:
        raise FreshnessError('uncaptured current inputs for ' + node.id + ': ' + repr(sorted(missing)))
    assert_fresh(run, spec, plan, needed)
    if any(c not in plan for c in node.cells):
        raise FreshnessError('partial node output cannot be attested: ' + node.id)
    versions = {current[c].version + 1 if c in current else 1 for c in node.cells}
    if len(versions) != 1:
        raise FreshnessError('co-output versions differ')
    version = next(iter(versions))
    multi = len(node.cells) > 1
    group = 'node:' + node.id if multi else None
    generation = (node.id + ':generation:' + str(version)) if multi else None
    contract_errors = tuple(contract_errors)
    contract_proof = ('output_contract',
                      fingerprint(dict(node=node.id, errors=list(contract_errors))))
    artifacts = tuple(Artifact.from_value(
        c, version, node.id, plan[c],
        declared=run.registry.refs(declared),
        observed=run.registry.refs(observed),
        complete=True, bounded=True,
        evidence_hashes=tuple(evidence_hashes) + (contract_proof,),
        external_fingerprint=run.external_fingerprint,
        co_output_group=group, generation=generation,
    ) for c in node.cells)
    manifests = (CoOutputManifest(group, generation, version,
                                  tuple(node.cells), attested=True),) if multi else ()
    try:
        run.registry = run.registry.append_batch(artifacts, manifests=manifests)
    except ValueError as exc:
        raise FreshnessError('failed to atomically publish ' + node.id + ': ' + str(exc)) from exc
    if contract_errors:
        run.output_contracts[node.id] = contract_errors
    else:
        run.output_contracts.pop(node.id, None)


def closure_nodes(run, spec, targets):
    """Never select a closure smaller than either declared DAG or observed reads."""
    graph = run.graph
    target_nodes = set(targets)
    if not target_nodes <= set(graph.nodes):
        raise FreshnessError('unknown repair targets')
    current = _current(run, spec)
    roots = {c for n in target_nodes for c in graph.nodes[n].cells}
    if not roots <= set(current):
        raise FreshnessError('missing target artifacts')
    invalidation = run.registry.closure(roots, external_fingerprint=run.external_fingerprint)
    affected = {graph.cell_node[c] for c in invalidation.identities if c in graph.cell_node}
    affected.update(graph.descendants(target_nodes))
    # Propagate any additional observed dependencies through the declared DAG.
    changed = set(affected)
    while True:
        changed |= graph.descendants(changed)
        extra = {graph.cell_node[c] for c in run.registry.closure(
            {c for nid in changed for c in graph.nodes[nid].cells},
            external_fingerprint=run.external_fingerprint,
        ).identities if c in graph.cell_node}
        if extra <= changed:
            break
        changed |= extra
    return tuple(n for n in graph.order if n in changed)


def audit_development(spec, run, reference_plan, *, mandatory_slots,
                      mandatory_requirements, hard_negatives,
                      coverage_attested=False, evidence_origin=None,
                      allow_empty_dimensions=()):
    """Obtain an A4 gate from independently labelled synthetic/development data.

    This API NEVER derives obligations from the candidate specification or
    labels from the verifier itself. Callers supply frozen external evidence.
    Even a certifiable audit is not a proof of universal semantic completeness.
    """
    from .spec_guard_v2 import audit_spec
    evidence = dict(
        reference_plan=dict(reference_plan),
        mandatory_slots=tuple(mandatory_slots),
        mandatory_requirements=tuple(mandatory_requirements),
        hard_negatives=tuple(hard_negatives),
        coverage_attested=coverage_attested,
        evidence_origin=evidence_origin,
        allow_empty_dimensions=tuple(allow_empty_dimensions),
    )
    report = audit_spec(
        spec, catalogs=run.catalogs, reqs=run.reqs, plan=reference_plan,
        graph=run.graph, mandatory_slots=evidence['mandatory_slots'],
        mandatory_requirements=evidence['mandatory_requirements'],
        hard_negatives=evidence['hard_negatives'],
        coverage_attested=coverage_attested,
        evidence_origin=evidence_origin,
        allow_empty_dimensions=evidence['allow_empty_dimensions'])
    return report, evidence
