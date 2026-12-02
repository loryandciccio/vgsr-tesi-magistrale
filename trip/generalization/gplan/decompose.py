"""Automatic decomposition: the task DAG is derived from the spec, not hand-written.

Nodes are slot groups at one index (one model call each, or one derivation).
Edges come from the constraints themselves:

* guard edges (mandatory): a cell that conditions, filters or derives another
  must be decided first (e.g. ``grounded(hotel[d], city == to[d])`` gives
  ``to[d] -> hotel[d]``);
* coupling edges (strategy ``chain``): cells checked together by one constraint
  (budget sums, distinctness, run lengths) are decided in a fixed order, so later
  decisions see earlier ones;
* proposed edges (strategy ``auto``): extra edges from the model, accepted only
  if they reference known nodes and keep the graph acyclic.
"""
from dataclasses import dataclass, field

from .dsl import SpecError, key
from .spec import references

STRATEGIES = ('none', 'guards', 'chain', 'auto')


@dataclass
class Node:
    id: str
    group: str
    index: int | None
    slots: list
    cells: list
    deterministic: bool


@dataclass
class Graph:
    nodes: dict
    edges: set
    guard_edges: set
    order: list
    cell_node: dict
    relevant: dict                 # cell -> [(constraint, env)] that read it
    strategy: str
    rejected: list = field(default_factory=list)

    def parents(self, nid):
        return sorted(a for a, b in self.edges if b == nid)

    def descendants(self, nids):
        """Conservative closure over the union of strategy and guard edges."""
        edges = self.edges | self.guard_edges
        found, frontier = set(nids), set(nids)
        while frontier:
            frontier = {b for a, b in edges if a in frontier} - found
            found |= frontier
        return found

    def llm_nodes(self):
        return [n for n in self.order if not self.nodes[n].deterministic]


def _topo(nodes, edges, rank):
    indeg = {n: 0 for n in nodes}
    for _, b in edges:
        indeg[b] += 1
    ready = sorted((n for n, d in indeg.items() if d == 0), key=rank)
    order = []
    while ready:
        n = ready.pop(0)
        order.append(n)
        for a, b in sorted(edges):
            if a == n:
                indeg[b] -= 1
                if indeg[b] == 0:
                    ready.append(b)
        ready.sort(key=rank)
    return order if len(order) == len(nodes) else None


def decompose(spec, catalogs, reqs, strategy='guards', proposed_edges=()):
    if strategy not in STRATEGIES:
        raise ValueError(f'strategy must be one of {STRATEGIES}')
    group_rank = {}
    for s in spec.slots:
        group_rank.setdefault(spec.group_of(s), len(group_rank))

    nodes, cell_node = {}, {}
    for s, slot in spec.slots.items():
        g = spec.group_of(s)
        for i in spec.indices(s, catalogs, reqs):
            nid = key(g, i)
            node = nodes.setdefault(nid, Node(nid, g, i, [], [], slot.derive is not None))
            node.slots.append(s)
            node.cells.append(key(s, i))
            cell_node[key(s, i)] = nid

    def rank(nid):
        # Same index: ready derivations first, so model calls see every computable value.
        n = nodes[nid]
        return (n.index or 0, not n.deterministic, group_rank[n.group])

    guard, coupling, relevant = set(), set(), {}
    for s, slot in spec.slots.items():
        if slot.derive is None:
            continue
        for i in spec.indices(s, catalogs, reqs):
            env = {'i': i} if i is not None else {}
            for k, _ in references(spec, slot.derive, catalogs, reqs, env):
                if cell_node[k] != cell_node[key(s, i)]:
                    guard.add((cell_node[k], cell_node[key(s, i)]))
    for con in spec.constraints:
        for env in spec.bindings(con, catalogs, reqs):
            refs = references(spec, con['check'], catalogs, reqs, env)
            if 'where' in con:
                refs |= {(k, 'guard') for k, _ in references(spec, con['where'], catalogs, reqs, env)}
            declared = {k for e in con.get('uses', []) for k, _ in references(spec, e, catalogs, reqs, env)}
            # Explicit `uses` are reads too, even when the DSL check never
            # mentions the cell directly. The verifier's index must not omit them.
            refs |= {(k, 'guard') for k in declared}
            for k, _ in refs:
                relevant.setdefault(k, []).append((con, env))
            target_cells = {k for k, r in refs if r == 'target'} - declared
            # A cell both conditioning and checked is coupled, not upstream, unless declared in "uses".
            guards = {cell_node[k] for k, r in refs if r == 'guard' and (k not in target_cells or k in declared)}
            targets = {cell_node[k] for k in target_cells}
            guard |= {(g, t) for g in guards for t in targets if g != t}
            ordered = sorted(targets, key=rank)
            coupling |= {(a, b) for x, a in enumerate(ordered) for b in ordered[x + 1:]}

    if _topo(nodes, guard, rank) is None:
        raise SpecError('cyclic guard dependencies: put the mutually dependent slots in one group')
    if strategy == 'none':
        edges = {(a, b) for a, b in guard if nodes[a].deterministic}
    else:
        edges = set(guard)
    extra = sorted(coupling - guard, key=lambda e: (rank(e[1]), rank(e[0]))) if strategy == 'chain' else []
    rejected = []
    if strategy == 'auto':
        extra = []
        for e in proposed_edges:
            e = tuple(e)
            if len(e) != 2 or e[0] not in nodes or e[1] not in nodes or e[0] == e[1]:
                rejected.append((e, 'unknown_node_or_self_edge'))
            else:
                extra.append(e)
    for e in extra:
        if e in edges:
            continue
        if _topo(nodes, edges | {e}, rank) is None:
            rejected.append((e, 'would_create_cycle'))
        else:
            edges.add(e)
    order = _topo(nodes, edges, rank)
    return Graph(nodes, edges, guard, order, cell_node, relevant, strategy, rejected)
