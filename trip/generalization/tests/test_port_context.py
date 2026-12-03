"""Offline adversarial and exhaustive checks for the generic context prototype."""
import copy
import itertools
import unittest

from gplan.context_v2 import build_context
from gplan.decompose import decompose
from gplan.planner import Run
from gplan.spec import Spec
from gplan.verify import verify


def _spec(*, name, catalogs, requirements, dims, slots, constraints, groups=None):
    return Spec.from_dict({
        "name": name, "description": "Synthetic resource allocation task",
        "catalogs": catalogs, "requirements": requirements,
        "dims": dims, "slots": slots, "constraints": constraints,
        "groups": groups or {},
    })


def _run(spec, catalogs, reqs, plan=None):
    graph = decompose(spec, catalogs, reqs, "chain")
    return Run("synthetic fixture", catalogs, reqs, graph, dict(plan or {}))


def _inventory():
    spec = _spec(
        name="inventory",
        catalogs={"items": {"key": "id", "fields": ["id", "stock", "capacity", "cost"]}},
        requirements={k: {"type": "number", "source": "context"} for k in ("quantity", "budget")},
        dims={},
        slots={"item": {"kind": "ref", "catalog": "items"}},
        constraints=[
            {"id": "stock", "check": ["le", ["req", "quantity"],
                                      ["get", ["row", ["cell", "item"]], "stock"]]},
            {"id": "capacity", "check": ["le", ["req", "quantity"],
                                         ["get", ["row", ["cell", "item"]], "capacity"]]},
            {"id": "budget", "check": ["le", ["get", ["row", ["cell", "item"]], "cost"],
                                       ["req", "budget"]]},
        ],
    )
    rows = [
        {"id": "A", "stock": 5, "capacity": 5, "cost": 3},
        {"id": "B", "stock": 2, "capacity": 5, "cost": 1},
        {"id": "C", "stock": 7, "capacity": 1, "cost": 1},
        {"id": "D", "stock": 10, "capacity": 10, "cost": 20},
    ]
    return spec, {"items": rows}, {"quantity": 3, "budget": 12}


def _schedule(n=2, rows=None):
    spec = _spec(
        name="schedule",
        catalogs={"resources": {"key": "id", "fields": ["id", "cost"]}},
        requirements={"n": {"type": "number", "source": "context"},
                      "limit": {"type": "number", "source": "context"}},
        dims={"periods": ["req", "n"]},
        slots={"allocation": {"kind": "ref", "catalog": "resources", "dim": "periods"}},
        constraints=[
            {"id": "exclusive", "check": [
                "distinct", "j", "periods", ["cell", "allocation", ["var", "j"]]]},
            {"id": "budget", "check": [
                "le",
                ["sum", "j", "periods",
                 ["get", ["row", ["cell", "allocation", ["var", "j"]]], "cost"]],
                ["req", "limit"]]},
        ],
    )
    return spec, {"resources": rows if rows is not None else [
        {"id": "X", "cost": 3}, {"id": "Y", "cost": 4}, {"id": "Z", "cost": 9}]}, {
        "n": n, "limit": 8}


class ContextPortTests(unittest.TestCase):
    def test_inventory_stock_capacity_and_budget_are_proved(self):
        spec, catalogs, reqs = _inventory()
        run = _run(spec, catalogs, reqs)
        before = copy.deepcopy(run.plan)
        ctx = build_context(spec, run, run.plan, run.graph, "item")
        options = ctx["candidates"]["item"]
        self.assertEqual([x["id"] for x in options["eligible_rows"]], ["A"])
        self.assertEqual({x["key"] for x in options["excluded"]}, {"B", "C", "D"})
        self.assertEqual({
            x["key"]: x["proofs"][0]["constraint"] for x in options["excluded"]
        }, {"B": "stock", "C": "capacity", "D": "budget"})
        self.assertEqual(run.plan, before)
        self.assertEqual(ctx["volume"]["provider_token_count"], None)
        self.assertEqual(options["satisfiable"], "UNKNOWN")

    def test_exhaustive_soundness_inventory(self):
        spec, catalogs, reqs = _inventory()
        run = _run(spec, catalogs, reqs)
        ctx = build_context(spec, run, {}, run.graph, "item")
        excluded = {x["key"] for x in ctx["candidates"]["item"]["excluded"]}
        solutions = {row["id"] for row in catalogs["items"] if all(
            f.state == "PASS" for f in verify(spec, catalogs, reqs, {"item": row["id"]}) if f.hard)}
        self.assertFalse(excluded & solutions)
        self.assertTrue(solutions <= {r["id"] for r in ctx["candidates"]["item"]["eligible_rows"]})

    def test_schedule_shared_exclusion_and_budget(self):
        spec, catalogs, reqs = _schedule()
        run = _run(spec, catalogs, reqs, {"allocation[1]": "X"})
        ctx = build_context(spec, run, run.plan, run.graph, "allocation[2]")
        options = ctx["candidates"]["allocation"]
        self.assertEqual([r["id"] for r in options["eligible_rows"]], ["Y"])
        self.assertEqual({x["key"] for x in options["excluded"]}, {"X", "Z"})
        by_key = {x["key"]: x for x in options["excluded"]}
        self.assertEqual(by_key["X"]["proofs"][0]["constraint"], "exclusive")
        self.assertEqual(by_key["Z"]["proofs"][0]["constraint"], "budget")
        self.assertTrue(any(r["state"] == "UNKNOWN" for r in ctx["resources"]))

    def test_exhaustive_soundness_schedule_all_fixed_prefixes(self):
        spec, catalogs, reqs = _schedule()
        domain = [r["id"] for r in catalogs["resources"]]
        feasible = {(a, b) for a, b in itertools.product(domain, repeat=2)
                    if all(f.state == "PASS" for f in
                           verify(spec, catalogs, reqs, {"allocation[1]": a, "allocation[2]": b})
                           if f.hard)}
        for a in domain:
            run = _run(spec, catalogs, reqs, {"allocation[1]": a})
            ctx = build_context(spec, run, run.plan, run.graph, "allocation[2]")
            excluded = {x["key"] for x in ctx["candidates"]["allocation"]["excluded"]}
            self.assertFalse({b for left, b in feasible if left == a} & excluded)
            self.assertTrue({b for left, b in feasible if left == a} <= {
                row["id"] for row in ctx["candidates"]["allocation"]["eligible_rows"]})

    def test_partial_sum_not_lower_bound_with_negative_future(self):
        # A negative remaining term can rescue what looks over budget.
        rows = [{"id": "X", "cost": 3}, {"id": "Y", "cost": 9},
                {"id": "CREDIT", "cost": -20}]
        spec, catalogs, reqs = _schedule(3, rows)
        run = _run(spec, catalogs, reqs, {"allocation[1]": "X"})
        ctx = build_context(spec, run, run.plan, run.graph, "allocation[2]")
        option = ctx["candidates"]["allocation"]
        self.assertIn("Y", {r["id"] for r in option["eligible_rows"]})
        hint = [h for h in ctx["hints"] if h["source"] == "spec.constraints.budget"]
        self.assertTrue(hint)
        self.assertFalse(hint[0]["is_lower_bound"])
        self.assertGreater(hint[0]["pending_terms"], 0)
        final = {"allocation[1]": "X", "allocation[2]": "Y",
                 "allocation[3]": "CREDIT"}
        self.assertTrue(all(f.state == "PASS" for f in
                            verify(spec, catalogs, reqs, final) if f.hard))

    def test_mixed_ref_text_group_does_not_prune_on_pending_text(self):
        spec = _spec(
            name="mixed", catalogs={"items": {"key": "id", "fields": ["id", "stock"]}},
            requirements={"need": {"type": "number", "source": "context"}},
            dims={}, groups={"selection": ["item", "note"]},
            slots={"item": {"kind": "ref", "catalog": "items"},
                   "note": {"kind": "text"}},
            constraints=[
                {"id": "stock", "check": ["le", ["req", "need"],
                                          ["get", ["row", ["cell", "item"]], "stock"]]},
                {"id": "note_filled", "check": ["filled", ["cell", "note"]]},
            ],
        )
        run = _run(spec, {"items": [{"id": "A", "stock": 4},
                                   {"id": "B", "stock": 0}]}, {"need": 2})
        ctx = build_context(spec, run, run.plan, run.graph, "selection")
        self.assertEqual([r["id"] for r in ctx["candidates"]["item"]["eligible_rows"]], ["A"])
        self.assertNotIn("note", ctx["candidates"])
        self.assertIn("free_form_or_non_ref_decision",
                      {m["issue"] for m in ctx["missing_evidence"]})
        self.assertTrue(any(c["id"] == "note_filled" and c["state"] == "UNKNOWN"
                            for c in ctx["constraints"]))

    def test_incomplete_catalog_never_promotes_absence_to_unsat(self):
        spec, _, reqs = _inventory()
        run = _run(spec, {}, reqs)
        ctx = build_context(spec, run, {}, run.graph, "item")
        self.assertTrue(ctx["candidates"]["item"]["pool_exhausted"])
        self.assertEqual(ctx["candidates"]["item"]["satisfiable"], "UNKNOWN")
        self.assertTrue(any(m["issue"] == "empty_or_incomplete_pool_no_unsat_claim"
                            for m in ctx["missing_evidence"]))

    def test_missing_field_blocks_pruning_not_creates_zero_value(self):
        spec, catalogs, reqs = _inventory()
        catalogs["items"][1].pop("stock")
        run = _run(spec, catalogs, reqs)
        ctx = build_context(spec, run, {}, run.graph, "item")
        excluded = {x["key"] for x in ctx["candidates"]["item"]["excluded"]}
        self.assertNotIn("B", excluded)
        self.assertIn("B", {x["id"] for x in ctx["candidates"]["item"]["eligible_rows"]})

    def test_nonmonotone_known_or_is_not_a_pruning_proof(self):
        spec = _spec(
            name="fallible", catalogs={"items": {"key": "id", "fields": ["id", "stock"]}},
            requirements={"need": {"type": "number", "source": "context"}},
            dims={}, slots={
                "item": {"kind": "ref", "catalog": "items"},
                "later": {"kind": "number"}},
            constraints=[{"id": "combined", "check": [
                "ge", ["add", ["get", ["row", ["cell", "item"]], "stock"],
                              ["known_or", ["cell", "later"], 0]], ["req", "need"]]}],
        )
        run = _run(spec, {"items": [{"id": "A", "stock": 1}]}, {"need": 3})
        ctx = build_context(spec, run, {}, run.graph, "item")
        self.assertEqual(len(ctx["candidates"]["item"]["excluded"]), 0)
        self.assertEqual(len(ctx["candidates"]["item"]["eligible_rows"]), 1)
        self.assertTrue(any(x["unresolved"] for x in ctx["candidates"]["item"]["advisory"]))

    def test_binding_limit_turns_off_hard_filters(self):
        spec, catalogs, reqs = _inventory()
        run = _run(spec, catalogs, reqs)
        ctx = build_context(spec, run, {}, run.graph, "item", max_bindings=1)
        self.assertEqual(len(ctx["candidates"]["item"]["excluded"]), 0)
        self.assertEqual(len(ctx["candidates"]["item"]["eligible_rows"]), len(catalogs["items"]))
        self.assertTrue(any(x["issue"] == "binding_preview_limit"
                            for x in ctx["missing_evidence"]))

    def test_duplicate_keys_are_ambiguous_not_pruned(self):
        spec, catalogs, reqs = _inventory()
        catalogs["items"].append(dict(catalogs["items"][0]))
        run = _run(spec, catalogs, reqs)
        ctx = build_context(spec, run, {}, run.graph, "item")
        self.assertFalse(ctx["candidates"]["item"]["excluded"])
        self.assertIn("duplicate_key", {e["issue"] for e in ctx["errors"]})


    def test_derived_cell_recomputed_and_provenance_expanded(self):
        spec = _spec(
            name="derived", catalogs={"items": {"key": "id", "fields": ["id", "stock"]}},
            requirements={"minimum": {"type": "number", "source": "context"}},
            dims={},
            slots={"item": {"kind": "ref", "catalog": "items"},
                   "computed": {"kind": "number",
                                "derive": ["get", ["row", ["cell", "item"]], "stock"]}},
            constraints=[{"id": "minimum", "check": [
                "ge", ["cell", "computed"], ["req", "minimum"]]}],
        )
        catalogs = {"items": [{"id": "LOW", "stock": 1}, {"id": "HIGH", "stock": 5}]}
        stale = {"item": "HIGH", "computed": 999}
        run = _run(spec, catalogs, {"minimum": 3}, stale)
        ctx = build_context(spec, run, run.plan, run.graph, "item")
        opts = ctx["candidates"]["item"]
        self.assertEqual([r["id"] for r in opts["eligible_rows"]], ["HIGH"])
        evidence = opts["excluded"][0]["proofs"][0]
        self.assertEqual(evidence["scope"], ["computed"])
        self.assertEqual(evidence["expanded_scope"], ["computed", "item"])
        self.assertEqual(run.plan, stale)

    def test_proved_residual_is_not_promoted_from_known_or(self):
        spec = _spec(
            name="unsafe_residual",
            catalogs={"items": {"key": "id", "fields": ["id", "cost"]}},
            requirements={"limit": {"type": "number", "source": "context"}},
            dims={},
            slots={"item": {"kind": "ref", "catalog": "items"},
                   "later": {"kind": "number"}},
            constraints=[{"id": "budget", "check": [
                "le", ["add", ["known_or", ["cell", "later"], 0],
                              ["get", ["row", ["cell", "item"]], "cost"]],
                ["req", "limit"]]}],
        )
        run = _run(spec, {"items": [{"id": "A", "cost": 3}]},
                   {"limit": 4}, {"item": "A"})
        ctx = build_context(spec, run, run.plan, run.graph, "later")
        resources = ctx["resources"]
        self.assertEqual(len(resources), 1)
        self.assertEqual(resources[0]["state"], "UNKNOWN")




    def test_a5_p0_many_cardinality_preserves_list_solution(self):
        spec = _spec(name="multi_cardinality",
            catalogs={"items": {"key": "id", "fields": ["id"]}},
            requirements={}, dims={},
            slots={"bag": {"kind": "ref", "catalog": "items", "many": True}},
            constraints=[{"id": "two", "check": ["ge", ["size_of", ["cell", "bag"]], 2]}])
        catalogs = {"items": [{"id": "A"}, {"id": "B"}]}
        run = _run(spec, catalogs, {})
        self.assertTrue(all(f.state == "PASS" for f in verify(
            spec, catalogs, {}, {"bag": ["A", "B"]}) if f.hard))
        options = build_context(spec, run, run.plan, run.graph, "bag")["candidates"]["bag"]
        self.assertEqual([r["id"] for r in options["eligible_rows"]], ["A", "B"])
        self.assertEqual(options["excluded"], [])
        self.assertEqual(options["satisfiable"], "UNKNOWN")
        self.assertFalse(options["pool_exhausted"])
        self.assertTrue(all(x.get("unresolved") for x in options["advisory"]))

    def test_exhaustive_many_subsets_cardinality_compatibility_resources(self):
        for n in (2, 3, 4):
            rows = [{"id": chr(65 + i), "cost": i + 1} for i in range(n)]
            spec = _spec(name="subset_resources",
                catalogs={"items": {"key": "id", "fields": ["id", "cost"]}},
                requirements={"budget": {"type": "number", "source": "context"}},
                dims={}, slots={"bag": {"kind": "ref", "catalog": "items", "many": True}},
                constraints=[
                    {"id": "minimum", "check": ["ge", ["size_of", ["cell", "bag"]], 2]},
                    {"id": "compatibility", "check": [
                        "disjoint", ["cell", "bag"], ["const", ["D"]]]},
                    {"id": "resources", "check": ["le",
                        ["sum_field", ["rows", ["cell", "bag"]], "cost"],
                        ["req", "budget"]]}])
            cats, reqs = {"items": rows}, {"budget": 4}
            run = _run(spec, cats, reqs)
            options = build_context(spec, run, run.plan, run.graph, "bag")["candidates"]["bag"]
            excluded = {x["key"] for x in options["excluded"]}
            supported = set()
            keys = [r["id"] for r in rows]
            for k in range(n + 1):
                for combo in itertools.combinations(keys, k):
                    if all(f.state == "PASS" for f in verify(
                            spec, cats, reqs, {"bag": list(combo)}) if f.hard):
                        supported.update(combo)
            self.assertTrue(supported, n)
            self.assertFalse(excluded & supported, (n, excluded, supported))
            self.assertTrue(supported <= {r["id"] for r in options["eligible_rows"]})
            self.assertEqual(excluded, set(), n)  # no list-completion proof
            self.assertEqual(options["satisfiable"], "UNKNOWN")

    def test_many_mixed_ref_text_and_scalar_proofs_unchanged(self):
        spec = _spec(name="mixed_membership",
            catalogs={"items": {"key": "id", "fields": ["id", "stock"]}},
            requirements={"need": {"type": "number", "source": "context"}},
            dims={}, groups={"decision": ["bag", "pick", "note"]},
            slots={"bag": {"kind": "ref", "catalog": "items", "many": True},
                   "pick": {"kind": "ref", "catalog": "items"},
                   "note": {"kind": "text"}},
            constraints=[
                {"id": "min", "check": ["ge", ["size_of", ["cell", "bag"]], 2]},
                {"id": "stock", "check": ["ge",
                    ["get", ["row", ["cell", "pick"]], "stock"], ["req", "need"]]},
                {"id": "note", "check": ["filled", ["cell", "note"]]}])
        cats = {"items": [{"id": "A", "stock": 3}, {"id": "B", "stock": 0}]}
        run = _run(spec, cats, {"need": 2})
        ctx = build_context(spec, run, run.plan, run.graph, "decision")
        self.assertEqual([r["id"] for r in ctx["candidates"]["bag"]["eligible_rows"]],
                         ["A", "B"])
        self.assertEqual(ctx["candidates"]["bag"]["excluded"], [])
        self.assertEqual([r["id"] for r in ctx["candidates"]["pick"]["eligible_rows"]],
                         ["A"])
        self.assertEqual([e["key"] for e in ctx["candidates"]["pick"]["excluded"]],
                         ["B"])
        self.assertIn("free_form_or_non_ref_decision",
                      {x["issue"] for x in ctx["missing_evidence"]})
        self.assertTrue(all(f.state == "PASS" for f in verify(spec, cats, run.reqs,
            {"bag": ["A", "B"], "pick": "A", "note": "ready"}) if f.hard))

    def test_many_empty_pool_remains_unknown(self):
        spec = _spec(name="empty_multi",
            catalogs={"items": {"key": "id", "fields": ["id"]}},
            requirements={}, dims={},
            slots={"bag": {"kind": "ref", "catalog": "items", "many": True}},
            constraints=[{"id": "min", "check": ["ge", ["size_of", ["cell", "bag"]], 2]}])
        run = _run(spec, {"items": []}, {})
        ctx = build_context(spec, run, run.plan, run.graph, "bag")
        opts = ctx["candidates"]["bag"]
        self.assertTrue(opts["pool_exhausted"])
        self.assertEqual(opts["excluded"], [])
        self.assertEqual(opts["satisfiable"], "UNKNOWN")
        self.assertIn("empty_or_incomplete_pool_no_unsat_claim",
                      {x["issue"] for x in ctx["missing_evidence"]})

if __name__ == "__main__":
    unittest.main()