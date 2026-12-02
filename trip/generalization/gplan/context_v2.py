"""Proof-conservative, domain-independent context for one gplan decision node.

This module does not alter Planner or Verify. A hard exclusion is only a
conditional theorem about the *fixed* decisions and immutable run snapshot;
it is never a claim that the full task is UNSAT. All other signals are advisory.
"""
from __future__ import annotations

import json
import math
from collections import Counter

from .dsl import UNK, ev
from .verify import check_binding

# These DSL operators can turn missing data/undecided values into decisive
# booleans or numeric defaults. Their outcomes are useful as hints, not as
# certificates for pruning against incomplete catalogs/partial plans.
_UNSAFE_PROOF_OPS = frozenset({
    "known", "known_or", "count", "exists_rows", "forall_rows",
    "sum_field", "grounded", "default", "in",
    "union", "minus", "subset", "disjoint",
})


def _walk(expr):
    if not isinstance(expr, list) or not expr:
        return
    yield expr
    if expr[0] == "const":
        return
    for arg in expr[1:]:
        if isinstance(arg, list):
            # Grounded filters use [field, expression], not regular AST nodes.
            if expr[0] == "grounded" and len(arg) == 2 and isinstance(arg[0], str):
                yield from _walk(arg[1])
            else:
                yield from _walk(arg)


def _slots(expr):
    return {x[1] for x in _walk(expr) if x[0] == "cell" and len(x) > 1}


def _ops(expr):
    return {x[0] for x in _walk(expr)}


def _safe_expr(spec, expr, catalogs, dimension_evidence):
    """Static sufficient (not necessary) condition for an expression proof."""
    if _ops(expr) & _UNSAFE_PROOF_OPS:
        return False, "non_monotone_or_open_world_operator"
    if not dimension_evidence:
        return False, "dimension_not_proven"
    for x in _walk(expr):
        if x[0] != "get" or len(x) < 3:
            continue
        # Only direct key-grounded row lookups can certify the column.
        src, fld = x[1], x[2]
        if not (isinstance(src, list) and len(src) == 2 and
                src[0] == "row" and isinstance(src[1], list) and
                len(src[1]) >= 2 and src[1][0] == "cell"):
            return False, "indirect_field_lookup"
        slot = spec.slots.get(src[1][1])
        if slot is None or slot.catalog is None:
            return False, "unknown_row_source"
        rows = catalogs.get(slot.catalog)
        if not isinstance(rows, list) or not rows or any(fld not in r or r[fld] is None for r in rows):
            return False, "incomplete_catalog_field"
    return True, None


def _evaluate(spec, catalogs, reqs, plan, expr, env):
    ctx = spec.ctx(catalogs, reqs, plan)
    val = ev(expr, ctx, env)
    return val, set(ctx.reads)


def _dimension_proof(spec, catalogs, reqs):
    """Reject invalid/undetermined dimensions; Ctx.size otherwise maps UNK to 0."""
    known, details = True, {}
    for name, expr in spec.dims.items():
        try:
            value, reads = _evaluate(spec, catalogs, reqs, {}, expr, {})
            valid = (isinstance(value, int) and not isinstance(value, bool)
                     and 0 <= value <= 10000 and not reads)
        except (ArithmeticError, ValueError, TypeError, KeyError, IndexError) as exc:
            valid, value = False, type(exc).__name__
        details[name] = {"state": "FACT" if valid else "UNKNOWN",
                         "size": value if valid else None,
                         "source": "spec.dims." + name}
        known &= valid
    return bool(known), details


def _prepare_trial(spec, run, plan, graph, node, value_cell=None, value=None):
    """Copy fixed cells, discard the target and stale descendants, derive afresh.

    We deliberately do not trust pre-existing derived cell values. An expression
    involving undecided-state coercions never becomes a proof-producing value.
    """
    changed = set(graph.descendants({node.id})) if hasattr(graph, "descendants") else {node.id}
    unsafe = {c for nid in changed for c in graph.nodes[nid].cells}
    for n in graph.nodes.values():
        if n.deterministic:
            unsafe.update(n.cells)
    trial = {c: v for c, v in plan.items() if c not in unsafe}
    if value_cell is not None:
        trial[value_cell] = value
    fixed = set(trial)
    derived_deps = {}
    for nid in graph.order:
        n = graph.nodes[nid]
        if not n.deterministic:
            continue
        for slot_name, cell in zip(n.slots, n.cells):
            expr = spec.slots[slot_name].derive
            if expr is None:
                continue
            try:
                ok, _ = _safe_expr(spec, expr, run.catalogs, True)
                if not ok:
                    continue
                value, reads = _evaluate(spec, run.catalogs, run.reqs, trial, expr,
                                         {"i": n.index} if n.index is not None else {})
                if value is UNK or value is None or not reads <= fixed:
                    continue
                trial[cell] = value
                fixed.add(cell)
                derived_deps[cell] = reads
            except (ArithmeticError, TypeError, ValueError, KeyError, IndexError):
                pass
    return trial, fixed, derived_deps


def _constraint_pairs(spec, run, graph, node, max_bindings):
    """Select by slot syntax, not graph.relevant (which can miss dynamic refs)."""
    pairs, truncated, errors = [], 0, []
    target = set(node.slots)
    if hasattr(graph, "descendants"):
        for nid in graph.descendants({node.id}):
            derived = graph.nodes[nid]
            if derived.deterministic:
                target.update(derived.slots)
    for con in spec.constraints:
        expressions = [con["check"]]
        if "where" in con:
            expressions.append(con["where"])
        expressions += con.get("uses", [])
        if not any(_slots(expr) & target for expr in expressions):
            continue
        try:
            for env in spec.bindings(con, run.catalogs, run.reqs):
                if len(pairs) >= max_bindings:
                    truncated += 1
                else:
                    pairs.append((con, env))
        except (ArithmeticError, TypeError, ValueError, KeyError, IndexError) as exc:
            errors.append({"source": "constraint." + con["id"],
                           "type": type(exc).__name__, "message": str(exc)[:160]})
    return pairs, truncated, errors


def _row_errors(spec, run, slot):
    cat = slot.catalog
    schema = spec.catalogs[cat]
    rows = run.catalogs.get(cat)
    if not isinstance(rows, list):
        return [], [{"source": "catalog." + cat, "issue": "missing_catalog"}], False
    errors = []
    key = schema["key"]
    seen = Counter()
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or not isinstance(r.get(key), str) or not r[key]:
            errors.append({"source": f"catalog.{cat}[{i}]", "issue": "invalid_or_missing_key"})
        else:
            seen[r[key]] += 1
    for k, n in seen.items():
        if n > 1:
            errors.append({"source": "catalog." + cat, "issue": "duplicate_key", "key": k, "count": n})
    return rows, errors, not errors


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _resource_status(spec, run, plan, con, env, fixed, dimensions_ok):
    """Only exact evaluation yields a residual fact; partial sums are hints."""
    expr = con["check"]
    if not (isinstance(expr, list) and len(expr) == 3 and expr[0] in ("le", "ge")):
        return None
    a, b = expr[1:]
    result = {"constraint": con["id"], "binding": dict(env),
              "source": "spec.constraints." + con["id"], "operator": expr[0]}
    try:
        va, ra = _evaluate(spec, run.catalogs, run.reqs, plan, a, env)
        vb, rb = _evaluate(spec, run.catalogs, run.reqs, plan, b, env)
        safe_a, _ = _safe_expr(spec, a, run.catalogs, dimensions_ok)
        safe_b, _ = _safe_expr(spec, b, run.catalogs, dimensions_ok)
        if safe_a and safe_b and _number(va) and _number(vb) and (ra | rb) <= fixed:
            result.update(state="FACT", lhs=va, rhs=vb,
                          residual=vb - va if expr[0] == "le" else va - vb,
                          condition="fixed_decisions_and_run_snapshot")
            return result
        result["state"] = "UNKNOWN"
        if _number(vb):
            result["rhs_known"] = vb
        if isinstance(a, list) and len(a) == 4 and a[0] == "sum":
            var, dim, term = a[1:]
            n = spec.ctx(run.catalogs, run.reqs, {}).size(dim)
            known, pending = [], 0
            for i in range(1, n + 1):
                v, reads = _evaluate(spec, run.catalogs, run.reqs, plan,
                                     term, {**env, var: i})
                if _number(v) and reads <= fixed:
                    known.append(v)
                else:
                    pending += 1
            result["partial_sum_hint"] = {
                "observed_sum": sum(known), "known_terms": len(known),
                "pending_terms": pending, "is_lower_bound": False,
                "reason": "no_nonnegative_certificate_for_unassigned_terms"}
    except (ArithmeticError, TypeError, ValueError, KeyError, IndexError) as exc:
        result.update(state="UNKNOWN", reason=type(exc).__name__)
    return result


def _check_candidate(spec, run, graph, node, pairs, fixed_plan, cell, value,
                     dimensions_ok):
    trial, fixed, derived_deps = _prepare_trial(spec, run, fixed_plan, graph, node, cell, value)
    blocked, unknown = [], []
    for con, env in pairs:
        if not con.get("hard", True):
            continue
        try:
            finding = check_binding(spec, con, run.catalogs, run.reqs, trial, env)
        except (ArithmeticError, TypeError, ValueError, KeyError, IndexError):
            unknown.append({"constraint": con["id"], "reason": "evaluation_error"})
            continue
        if finding is None or finding.state == "PASS":
            continue
        if finding.state == "UNKNOWN":
            unknown.append({"constraint": con["id"], "reason": "undecidable"})
            continue
        safe_where, why_where = _safe_expr(spec, con.get("where"), run.catalogs, dimensions_ok)
        safe_check, why_check = _safe_expr(spec, con["check"], run.catalogs, dimensions_ok)
        scope = set(finding.scope)
        # Runtime provenance closes over freshly recomputed deterministic cells.
        # The current verifier reports the derived cell, not its producer.
        expanded = set()
        pending = list(scope)
        while pending:
            current = pending.pop()
            if current in expanded:
                continue
            expanded.add(current)
            pending.extend(derived_deps.get(current, ()))
        if (cell in expanded and expanded <= fixed and safe_where and safe_check):
            blocked.append({"constraint": con["id"], "binding": dict(env),
                            "scope": sorted(scope), "expanded_scope": sorted(expanded),
                            "source": "spec.constraints." + con["id"],
                            "proof": "hard_FAIL_on_fixed_read_set"})
        else:
            unknown.append({"constraint": con["id"], "reason": why_where or why_check or
                            "FAIL_not_stable_under_unassigned_cells",
                            "scope": sorted(scope)})
    return blocked, unknown


def build_context(spec, run, plan, graph, node, *, max_preview=25, max_bindings=10000):
    """Build a JSON-ready immutable-snapshot context; never mutate plan or run.

    All candidate rows are checked (preview caps *display* only).
    Exclusions are conditional on earlier fixed decisions, immutable catalogs
    and immutable requirements. The candidate list is not a SAT certificate.
    """
    if isinstance(node, str):
        node = graph.nodes[node]
    if max_preview < 0 or max_bindings < 1:
        raise ValueError("max_preview must be nonnegative and max_bindings positive")
    dims_ok, dims = _dimension_proof(spec, run.catalogs, run.reqs)
    trial, fixed, derived_deps = _prepare_trial(spec, run, plan, graph, node)
    pairs, truncated, errors = _constraint_pairs(spec, run, graph, node, max_bindings)
    result = {
        "node": node.id, "scope": list(node.cells), "dimensions": dims,
        "facts": [], "hints": [], "errors": errors, "missing_evidence": [],
        "constraints": [], "resources": [], "candidates": {},
        "contract": {"proof_scope": "fixed_decisions_and_immutable_run_snapshot",
                     "candidate_semantics": "not_proven_incompatible",
                     "closed_world_assumed": False},
    }
    for name, val in sorted(run.reqs.items()):
        result["facts"].append({"kind": "requirement", "name": name,
                                "value": val, "source": "run.reqs." + name})
        if val is None:
            result["missing_evidence"].append({"source": "run.reqs." + name,
                                                "issue": "requirement_absent"})
    derivations = {c: s for n in graph.nodes.values() if n.deterministic
                   for s, c in zip(n.slots, n.cells)}
    for cell, val in sorted(trial.items()):
        result["facts"].append({"kind": "assigned_cell", "cell": cell,
                                "value": val, "depends_on": sorted(derived_deps.get(cell, ())),
                                "source": (
                                    "spec.slots." + derivations[cell] + ".derive"
                                    if cell in derivations else "run.plan." + cell)})
    for con, env in pairs:
        try:
            f = check_binding(spec, con, run.catalogs, run.reqs, trial, env)
            if f is None:
                continue
            result["constraints"].append({
                "id": con["id"], "binding": dict(env), "state": f.state,
                "hard": f.hard, "scope": sorted(f.scope),
                "source": "spec.constraints." + con["id"]})
            if f.state == "UNKNOWN":
                result["missing_evidence"].append({
                    "source": "spec.constraints." + con["id"],
                    "binding": dict(env), "issue": "constraint_not_decidable"})
            resource = _resource_status(spec, run, trial, con, env, fixed, dims_ok)
            if resource:
                result["resources"].append(resource)
                if "partial_sum_hint" in resource:
                    result["hints"].append({"source": resource["source"],
                                            **resource["partial_sum_hint"]})
        except (ArithmeticError, TypeError, ValueError, KeyError, IndexError) as exc:
            result["errors"].append({"source": "spec.constraints." + con["id"],
                                     "issue": "evaluation_error",
                                     "type": type(exc).__name__, "message": str(exc)[:160]})
    if truncated:
        result["missing_evidence"].append({"source": "constraints",
                                           "issue": "binding_preview_limit",
                                           "not_examined": truncated})
    for slot_name, cell in zip(node.slots, node.cells):
        slot = spec.slots[slot_name]
        if slot.kind != "ref" or slot.catalog is None:
            result["missing_evidence"].append({"source": "slot." + slot_name,
                                                "issue": "free_form_or_non_ref_decision"})
            continue
        rows, row_errors, sound_keys = _row_errors(spec, run, slot)
        result["errors"].extend(row_errors)
        key = spec.catalogs[slot.catalog]["key"]
        eligible, excluded, advisory = [], [], []
        if slot.many:
            # A catalog row is a possible *member*, not the whole list decision.
            # FAIL on [row_key] does not prove that every completed list
            # containing row_key fails (e.g. cardinality >= 2). No member-level
            # hard pruning without a separate sound list-completion certificate.
            result["missing_evidence"].append({
                "source": "slot." + slot_name,
                "issue": "multi_value_membership_requires_completion_proof",
            })
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or key not in row:
                advisory.append({"row_index": index, "reason": "malformed_row"})
                continue
            if slot.many:
                blocked, unknown = [], [{
                    "reason": "multi_value_membership_requires_completion_proof",
                }]
            elif sound_keys and not truncated:
                blocked, unknown = _check_candidate(spec, run, graph, node, pairs,
                                                     plan, cell, row[key], dims_ok)
            else:
                blocked, unknown = [], [{"reason": "uncertain_catalog_or_binding_coverage"}]
            if blocked:
                excluded.append({"key": row[key], "proofs": blocked})
            else:
                eligible.append(row)
                if unknown and len(advisory) < max_preview:
                    advisory.append({"key": row[key], "unresolved": unknown[:5]})
        result["candidates"][slot_name] = {
            "cell": cell, "catalog": slot.catalog, "key_field": key,
            "total_rows": len(rows), "not_proven_incompatible": len(eligible),
            "eligible_rows": eligible, "excluded": excluded,
            "advisory": advisory,
            "preview": eligible[:max_preview],
            "preview_truncated": max(0, len(eligible) - max_preview),
            "pool_exhausted": not eligible,
            "satisfiable": "UNKNOWN",
        }
        if not rows:
            result["missing_evidence"].append({"source": "catalog." + slot.catalog,
                                                "issue": "empty_or_incomplete_pool_no_unsat_claim"})
        if rows and not eligible:
            result["missing_evidence"].append({
                "source": "slot." + slot_name, "issue": "candidate_pool_exhausted_not_unsat",
                "blocking_constraints": sorted({p["constraint"] for e in excluded
                                                for p in e["proofs"]})})
    packed = json.dumps(result, sort_keys=True, ensure_ascii=False, default=str)
    result["volume"] = {
        "json_chars_excluding_volume": len(packed),
        "json_utf8_bytes_excluding_volume": len(packed.encode("utf-8")),
        "provider_token_count": None,
        "note": "chars/bytes are exact; no tokenizer or provider token claim",
        "compression": "send facts, blocking proofs and candidate preview; retain full rows for local checks",
    }
    return result