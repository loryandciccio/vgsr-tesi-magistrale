"""Adversarial RED/GREEN tests for catalog quantifier provenance and certification."""
import unittest

from gplan.decompose import decompose
from gplan.dsl import ev
from gplan.historical_v2 import repair_historical
from gplan.integration_v2 import (
    FreshnessError, assert_fresh, audit_development, closure_nodes,
    initialize, record_node,
)
from gplan.model import PolicyModel
from gplan.planner import Planner, Run
from gplan.spec import Spec, references
from gplan.spec_guard_v2 import audit_graph, recovered_is_semantically_qualified
from gplan.verify import score, verify


ROWS = [
    {"id": "first", "idx": 1, "expected": "A"},
    {"id": "second", "idx": 2, "expected": "B"},
]


def fixture(quantifier="forall_rows", rows=None, nested=False):
    rows = [dict(row) for row in (ROWS if rows is None else rows)]
    expr = ["eq", ["cell", "item", ["get", ["var", "r"], "idx"]],
            ["get", ["var", "r"], "expected"]]
    if nested:
        expr = ["forall", "j", "n", ["or", ["neq", ["get", ["var", "r"], "idx"],
                                               ["var", "j"]], expr]]
    derive = [quantifier, "r", "rows", expr]
    spec = Spec.from_dict({
        "name": "row_quantifiers", "description": "check every assigned resource",
        "requirements": {},
        "catalogs": {"rows": {"key": "id", "fields": ["id", "idx", "expected"]}},
        "dims": {"n": 2},
        "slots": {
            "item": {"kind": "text", "dim": "n"},
            "all_ok": {"kind": "number", "derive": derive},
        },
        "constraints": [
            {"id": "filled", "forall": [["i", "n"]],
             "check": ["filled", ["cell", "item", ["var", "i"]]]},
            {"id": "goal", "check": ["eq", ["cell", "all_ok"], True]},
        ],
    })
    return spec, {"rows": rows}


def gold():
    return {"item[1]": "A", "item[2]": "B", "all_ok": True}


def publish(run, spec):
    initialize(run, spec)
    for node_id in run.graph.order:
        record_node(run, spec, run.graph.nodes[node_id], run.plan)


class RowQuantifierRegression(unittest.TestCase):
    def test_all_rows_in_references_even_when_reordered(self):
        for quant in ("forall_rows", "exists_rows"):
            for reverse in (False, True):
                with self.subTest(quant=quant, reverse=reverse):
                    spec, cats = fixture(quant, list(reversed(ROWS)) if reverse else ROWS)
                    refs = {cell for cell, _ in references(
                        spec, spec.slots["all_ok"].derive, cats, {}, {})}
                    self.assertEqual(refs, {"item[1]", "item[2]"})

    def test_all_rows_in_guard_edges_and_closure(self):
        for quant in ("forall_rows", "exists_rows"):
            spec, cats = fixture(quant)
            graph = decompose(spec, cats, {}, "guards")
            self.assertIn(("item[1]", "all_ok"), graph.guard_edges)
            self.assertIn(("item[2]", "all_ok"), graph.guard_edges)
            self.assertIn("all_ok", graph.descendants({"item[2]"}))
            self.assertTrue(audit_graph(spec, graph, catalogs=cats, reqs={}).certifiable)

    def test_row_dependent_constraint_relevance_uses_all_rows(self):
        spec, cats = fixture()
        spec.constraints.append({"id": "every_row", "check": [
            "forall_rows", "r", "rows",
            ["filled", ["cell", "item", ["get", ["var", "r"], "idx"]]]
        ]})
        graph = decompose(spec, cats, {}, "guards")
        for cell in ("item[1]", "item[2]"):
            self.assertIn("every_row", {con["id"] for con, _ in graph.relevant[cell]})

    def test_nested_row_and_dimension_quantifiers(self):
        spec, cats = fixture(nested=True)
        graph = decompose(spec, cats, {}, "guards")
        self.assertTrue({("item[1]", "all_ok"), ("item[2]", "all_ok")}
                        <= graph.guard_edges)

    def test_dynamic_selector_and_all_row_reads(self):
        spec, cats = fixture()
        spec.slots["selector"] = spec.slots["all_ok"].__class__(
            name="selector", kind="number")
        spec.slots["all_ok"].derive = [
            "forall_rows", "r", "rows", ["and",
                ["filled", ["cell", "item", ["cell", "selector"]]],
                ["filled", ["cell", "item", ["get", ["var", "r"], "idx"]]]]]
        graph = decompose(spec, cats, {}, "guards")
        self.assertTrue({("selector", "all_ok"),
                         ("item[1]", "all_ok"), ("item[2]", "all_ok")}
                        <= graph.guard_edges)

    def test_empty_catalog_has_no_phantom_row(self):
        spec, cats = fixture(rows=[])
        refs = references(spec, spec.slots["all_ok"].derive, cats, {}, {})
        self.assertEqual(refs, set())
        self.assertEqual(ev(spec.slots["all_ok"].derive, spec.ctx(cats, {}, {}), {}),
                         True)

    def test_missing_row_guard_cannot_pass_structural_audit(self):
        spec, cats = fixture()
        graph = decompose(spec, cats, {}, "guards")
        graph.guard_edges.discard(("item[2]", "all_ok"))
        graph.edges.discard(("item[2]", "all_ok"))
        report = audit_graph(spec, graph, catalogs=cats, reqs={})
        self.assertFalse(report.certifiable, report.as_dict())

    def test_registry_rejects_reused_derived_after_second_row_changes(self):
        spec, cats = fixture()
        graph = decompose(spec, cats, {}, "guards")
        run = Run("plan resources", cats, {}, graph, gold())
        publish(run, spec)
        self.assertIn("all_ok", closure_nodes(run, spec, {"item[2]"}))
        run.plan["item[2]"] = "C"
        record_node(run, spec, graph.nodes["item[2]"], run.plan,
                    context_reads=("item[1]",))
        with self.assertRaises(FreshnessError):
            assert_fresh(run, spec, run.plan)

    def test_recovery_never_certifies_stale_registered_derived(self):
        spec, cats = fixture()
        graph = decompose(spec, cats, {}, "guards")
        run = Run("plan resources", cats, {}, graph, gold(),
                  graph_audit=audit_graph(spec, graph, catalogs=cats, reqs={}))
        publish(run, spec)
        negative = {"catalogs": cats, "reqs": {},
                    "plan": {**gold(), "item[2]": None}}
        audit, evidence = audit_development(
            spec, run, gold(), mandatory_slots=("item",),
            mandatory_requirements=(), hard_negatives=(negative,),
            coverage_attested=True, evidence_origin="synthetic")
        self.assertTrue(audit.certifiable, audit.as_dict())
        run.plan["item[2]"] = "C"
        record_node(run, spec, graph.nodes["item[2]"], run.plan,
                    context_reads=("item[1]",))
        planner = Planner(spec, PolicyModel(lambda task, payload: {}),
                          track_provenance=True, prune=False)
        # Any recorded stale derived value must fail the execution gate.
        with self.assertRaises(FreshnessError):
            repair_historical(planner, run, policy="P1", call_budget=0,
                              max_rounds=0, audit=audit, evidence=evidence)

    def test_even_forged_consistent_registry_cannot_attest_wrong_derived(self):
        spec, cats = fixture()
        graph = decompose(spec, cats, {}, "guards")
        stale = {**gold(), "item[2]": "C"}
        run = Run("plan resources", cats, {}, graph, stale)
        publish(run, spec)
        with self.assertRaises(FreshnessError):
            assert_fresh(run, spec, stale)

    def test_a4_recovery_gate_rejects_stale_derived_even_with_pass_findings(self):
        spec, cats = fixture()
        graph = decompose(spec, cats, {}, "guards")
        run = Run("resources", cats, {}, graph, gold())
        negative = {"catalogs": cats, "reqs": {},
                    "plan": {**gold(), "item[2]": None}}
        audit, evidence = audit_development(
            spec, run, gold(), mandatory_slots=("item",),
            mandatory_requirements=(), hard_negatives=(negative,),
            coverage_attested=True, evidence_origin="synthetic")
        self.assertTrue(audit.certifiable)
        self.assertTrue(recovered_is_semantically_qualified(
            verify(spec, cats, {}, gold()), audit, spec=spec, catalogs=cats,
            reqs={}, plan=gold(), graph=graph, evidence=evidence))
        stale = {**gold(), "item[2]": "C"}
        findings = verify(spec, cats, {}, stale)
        self.assertEqual(score(findings), (0, 0))
        self.assertFalse(recovered_is_semantically_qualified(
            findings, audit, spec=spec, catalogs=cats,
            reqs={}, plan=stale, graph=graph, evidence=evidence))

    def test_catalog_mutation_invalidates_derived_artifact(self):
        spec, cats = fixture()
        graph = decompose(spec, cats, {}, "guards")
        run = Run("mutable reference", cats, {}, graph, gold())
        publish(run, spec)
        assert_fresh(run, spec, run.plan)
        cats["rows"][1]["expected"] = "C"
        with self.assertRaises(FreshnessError):
            assert_fresh(run, spec, run.plan)

    def test_catalog_reference_expansion_fails_closed_when_unbounded(self):
        from gplan.dsl import SpecError
        rows = [{"id": str(i), "idx": 1, "expected": "A"}
                for i in range(20001)]
        spec, cats = fixture(rows=rows)
        with self.assertRaisesRegex(SpecError, "reference expansion"):
            decompose(spec, cats, {}, "guards")

    def test_row_constraint_relevance_missing_cell_is_not_certifiable(self):
        spec, cats = fixture()
        spec.constraints.append({"id": "each_present", "check": [
            "forall_rows", "r", "rows",
            ["filled", ["cell", "item", ["get", ["var", "r"], "idx"]]]
        ]})
        graph = decompose(spec, cats, {}, "guards")
        graph.relevant.pop("item[2]", None)
        self.assertFalse(audit_graph(spec, graph, catalogs=cats, reqs={}).certifiable)

    def test_normal_tracked_construction_stays_sound(self):
        spec, cats = fixture()
        def respond(task, payload):
            if task != "decide":
                return {}
            i = payload["step"]["index"]
            return {"item": "A" if i == 1 else "B"}
        planner = Planner(spec, PolicyModel(respond), track_provenance=True)
        run = planner.construct("plan resources", cats, {})
        self.assertEqual(score(verify(spec, cats, {}, run.plan)), (0, 0))
        self.assertEqual(run.plan["all_ok"], True)
        assert_fresh(run, spec, run.plan)


if __name__ == "__main__":
    unittest.main()
