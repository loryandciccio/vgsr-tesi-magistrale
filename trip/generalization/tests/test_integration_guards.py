"""Offline non-travel DAG/provenance integration invariants."""
import unittest
from gplan.spec import Spec, references
from gplan.decompose import decompose
from gplan.verify import verify, score
from gplan.spec_guard_v2 import audit_graph

def streak_spec():
    return Spec.from_dict({
        "name":"streak","description":"Verify a consecutive run",
        "requirements":{"n":{"type":"number","source":"context"}},
        "catalogs":{},"dims":{"steps":["req","n"]},
        "slots":{"item":{"kind":"text","dim":"steps"},
                 "selector":{"kind":"number"},
                 "streak":{"kind":"number","derive":["run_length","item",["cell","selector"]]}},
        "constraints":[{"id":"min_streak","check":["ge",["cell","streak"],2]}]})

class DynamicGuardTests(unittest.TestCase):
    def test_run_length_index_is_a_declared_guard(self):
        spec=streak_spec()
        graph=decompose(spec,{},{"n":3},"guards")
        self.assertIn(("selector","streak"),graph.guard_edges)
        self.assertIn(("selector","streak"),graph.edges)
        self.assertIn("streak",graph.descendants({"selector"}))
        # A4 requires additional runtime evidence that a dynamic index is in-range.
        report=audit_graph(spec,graph,catalogs={},reqs={"n":3})
        self.assertIn("run_length_index_unproven", {i.code for i in report.issues})

    def test_indexed_cell_reads_selector_and_conservative_universe(self):
        spec=Spec.from_dict({"name":"lookup","description":"indexed lookup",
                            "requirements":{"n":{"type":"number","source":"context"}},
                            "catalogs":{},"dims":{"steps":["req","n"]},
                            "slots":{"index":{"kind":"number"},
                                     "item":{"kind":"text","dim":"steps"},
                                     "selected":{"kind":"text","derive":["cell","item",["cell","index"]]}},
                            "constraints":[{"id":"selected_filled","check":["filled",["cell","selected"]]}]})
        graph=decompose(spec,{},{"n":3},"guards")
        for source in ["index","item[1]","item[2]","item[3]"]:
            self.assertIn((source,"selected"),graph.guard_edges)
        self.assertIn("selected",graph.descendants({"index"}))
        self.assertTrue(audit_graph(spec,graph,catalogs={},reqs={"n":3}).certifiable)

    def test_run_length_nested_and_constraint_relevance(self):
        spec=streak_spec()
        spec.slots["streak"].derive=["add",0,["run_length","item",["cell","selector"]]]
        graph=decompose(spec,{},{"n":3},"guards")
        self.assertIn(("selector","streak"),graph.guard_edges)

    def test_missing_selector_guard_is_rejected_not_silent_pass(self):
        spec=streak_spec()
        graph=decompose(spec,{},{"n":3},"guards")
        graph.guard_edges.discard(("selector","streak"))
        graph.edges.discard(("selector","streak"))
        self.assertFalse(audit_graph(spec,graph,catalogs={},reqs={"n":3}).certifiable)


    def test_run_length_invalid_selector_is_unknown_not_exception(self):
        spec=streak_spec()
        cats,reqs={},{"n":3}
        base={"item[1]":"A","item[2]":"A","item[3]":"B"}
        for value in (None,0,4,"bad"):
            with self.subTest(index=value):
                findings=verify(spec,cats,reqs,dict(base,selector=value))
                self.assertEqual(score(findings),(0,1))

if __name__=="__main__":
    unittest.main()
