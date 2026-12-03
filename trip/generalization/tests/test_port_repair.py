"""Offline synthetic tests for historical R4/R5 parity; no LLM or domain data."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gplan.decompose import Graph, Node  # noqa: E402
from gplan.verify import Finding  # noqa: E402
from gplan.repair_policy_v2 import (  # noqa: E402
    Candidate, CandidateBatch, ExclusionProof, RetryState, Support, accept_score, admit, after_round,
    candidate_options, finding_support, previous_attempt_feedback, rank_candidates,
    record_attempt, retire_unchanged_closure,
)


def graph(genes, derived=(), edges=()):
    nodes = {}
    cell_node = {}
    for name in genes:
        nodes[name] = Node(name, name, None, [name], [name], False)
        cell_node[name] = name
    for name in derived:
        nodes[name] = Node(name, name, None, [name], [name], True)
        cell_node[name] = name
    # Fixture order is already topological.
    order = list(genes) + list(derived)
    return Graph(nodes, set(edges), set(edges), order, cell_node, {}, "guards")


def finding(cid, scope, state="FAIL"):
    return Finding(cid, (), state, frozenset(scope), True, cid)


def batch(g, findings, **kwargs):
    return candidate_options(g, findings, invalidation=g.descendants, **kwargs)


def targets(batch_):
    return {tuple(c.targets) for c in batch_.options}


def candidate(name, utility, cost, pos):
    return Candidate((name,), (pos,), (name,), cost, utility, ("f",), ())


class CandidateUniverseTests(unittest.TestCase):
    def test_same_universe_under_both_policies(self):
        g = graph(["a", "b", "c"], ["z"], [("a", "z"), ("b", "z")])
        all_ = batch(g, [finding("f1", ["z"]), finding("f2", ["c"])])
        self.assertEqual(targets(all_), {("a",), ("b",), ("a", "b"), ("c",)})
        self.assertEqual(set(rank_candidates(all_.options, "P0")),
                         set(rank_candidates(all_.options, "P1")))

    def test_pairs_only_inside_one_finding(self):
        g = graph(["a", "b", "c"], ["z"], [("a", "z"), ("b", "z")])
        all_ = batch(g, [finding("f1", ["z"]), finding("f2", ["c"])])
        self.assertNotIn(("a", "c"), targets(all_))
        self.assertNotIn(("b", "c"), targets(all_))

    def test_generating_ancestors_not_only_nearest(self):
        g = graph(["a", "b"], ["z"], [("a", "b"), ("b", "z")])
        s = finding_support(g, finding("f", ["z"]))
        self.assertEqual(s.producers, frozenset({"a", "b"}))
        self.assertTrue(s.complete)
        self.assertEqual(targets(batch(g, [finding("f", ["z"])])),
                         {("a",), ("b",), ("a", "b")})

    def test_symptom_owner_explicitly_included(self):
        g = graph(["a", "b"], ["z"], [("a", "z")])
        s = finding_support(g, finding("f", ["z"]), symptom_producers=["b"])
        self.assertEqual(s.producers, frozenset({"a", "b"}))

    def test_legacy_symptom_producers_read_from_finding(self):
        g = graph(["a", "b"], ["z"], [("a", "z")])
        legacy = {"id": "f", "state": "FAIL", "scope": ["z"],
                  "symptom_producers": ["b"]}
        self.assertEqual(finding_support(g, legacy).producers, frozenset({"a", "b"}))
        self.assertIn(("a", "b"), targets(batch(g, [legacy])))

    def test_cooutput_scope_and_invalidation_count(self):
        g = graph(["a", "b"], ["z"], [("a", "z")])
        # The external closure adds a co-output node and must determine cost.
        def closure(chosen):
            return g.descendants(chosen) | ({"b"} if "a" in chosen else set())
        out = candidate_options(g, [finding("f", ["z"])], invalidation=closure)
        self.assertEqual(len(out.options), 1)
        self.assertEqual(out.options[0].invalid, ("a", "b", "z"))
        self.assertEqual(out.options[0].cost, 2)

    def test_invalid_invalidation_rejected(self):
        g = graph(["a", "b"])
        with self.assertRaises(ValueError):
            candidate_options(g, [finding("f", ["a"])], invalidation=lambda chosen: [])
        with self.assertRaises(ValueError):
            candidate_options(g, [finding("f", ["a"])],
                              invalidation=lambda chosen: chosen | {"not-a-node"})

    def test_unknown_scope_is_not_implied_recoverable(self):
        g = graph(["a", "b"])
        result = batch(g, [finding("u", ["missing"], "UNKNOWN")])
        self.assertFalse(result.complete_localization)
        self.assertEqual(result.unresolved, ("u",))
        self.assertEqual(result.options, ())

    def test_partial_scope_fails_open_and_reports_uncertainty(self):
        g = graph(["a", "b"])
        out = batch(g, [finding("f", ["a", "missing"], "UNKNOWN")])
        self.assertIn("f", out.unresolved)
        self.assertIn(("a",), targets(out))

    def test_support_hook_untrusted_expands_universe(self):
        g = graph(["a", "b"])
        out = batch(g, [finding("f", ["a"])],
                    support=lambda f: Support(frozenset(["a"]), False, "observed_ref_unknown"))
        self.assertIn("f", out.unresolved)
        self.assertEqual(targets(out), {("a",), ("a", "b")})
        # b alone has no verified scope overlap, so U=0 and is not ranked.

    def test_hard_false_or_pass_not_counted(self):
        g = graph(["a"])
        soft = Finding("soft", (), "FAIL", frozenset(["a"]), False, "soft")
        self.assertFalse(batch(g, [soft, finding("pass", ["a"], "PASS")]).options)

    def test_no_targets_when_scope_is_only_deterministic_with_no_ancestor(self):
        g = graph(["a"], ["derived"])
        out = batch(g, [finding("f", ["derived"])])
        self.assertEqual(out.options, ())
        self.assertTrue(out.complete_localization)

    def test_unknown_with_known_scope_counts_as_potential_not_success(self):
        g = graph(["a"])
        out = batch(g, [finding("u", ["a"], "UNKNOWN")])
        self.assertEqual(out.options[0].utility, 1)
        self.assertEqual(out.options[0].findings, ("u",))

    def test_bad_repairable_config_rejected(self):
        g = graph(["a"], ["derived"])
        with self.assertRaises(ValueError):
            batch(g, [finding("f", ["a"])], repairable=["derived"])


class SoundScreeningTests(unittest.TestCase):
    def setUp(self):
        self.g = graph(["a", "b"], ["z"], [("a", "z"), ("b", "z")])
        self.findings = [finding("f", ["z"])]

    @staticmethod
    def witness(f, t, closure):
        return ExclusionProof("lower_bound", {"bound": 8}) if t == frozenset(["a"]) else None

    @staticmethod
    def validator(f, t, closure, proof):
        return proof.reason == "lower_bound" and proof.evidence["bound"] == 8

    def test_no_exclusion_without_independent_proof_check(self):
        out = batch(self.g, self.findings, screen=self.witness)
        self.assertIn(("a",), targets(out))
        self.assertTrue(any("unverified_screen_witness" in x for x in out.diagnostics))

    def test_exclusion_with_certified_proof(self):
        out = batch(self.g, self.findings, screen=self.witness, validate_proof=self.validator)
        self.assertNotIn(("a",), targets(out))
        self.assertIn(("b",), targets(out))
        self.assertIn(("a", "b"), targets(out))

    def test_invalid_or_false_witness_cannot_prune(self):
        out = batch(self.g, self.findings, screen=lambda *_: False,
                    validate_proof=self.validator)
        self.assertIn(("a",), targets(out))
        out = batch(self.g, self.findings, screen=self.witness,
                    validate_proof=lambda *_: False)
        self.assertIn(("a",), targets(out))

    def test_verifier_exception_fails_open(self):
        def bad(*args):
            raise RuntimeError("cannot certify")
        out = batch(self.g, self.findings, screen=self.witness, validate_proof=bad)
        self.assertIn(("a",), targets(out))


class OrderingTests(unittest.TestCase):
    def test_manual_R4_R5_exact_formula_and_ties(self):
        records = (candidate("a", 2, 3, 0), candidate("b", 1, 1, 1),
                   candidate("c", 1, 1, 2), candidate("d", 2, 3, 3))
        self.assertEqual([c.targets[0] for c in rank_candidates(records, "P0")],
                         ["a", "d", "b", "c"])
        self.assertEqual([c.targets[0] for c in rank_candidates(records, "P1")],
                         ["b", "c", "a", "d"])
        self.assertAlmostEqual(records[0].utility / (records[0].cost + .5), 2 / 3.5)

    def test_r5_and_gplan_cost_aware_are_not_synonyms(self):
        # A covers two findings but regenerates three nodes; B covers one at cost 1.
        g = graph(["a", "b", "c"], edges=[("a", "b"), ("a", "c")])
        all_ = batch(g, [finding("f1", ["b"]), finding("f2", ["c"])])
        self.assertEqual(rank_candidates(all_.options, "P0")[0].targets, ("a",))
        self.assertEqual(rank_candidates(all_.options, "P1")[0].targets, ("b",))

    def test_equal_ratio_uses_only_historical_candidate_size_then_position(self):
        single = candidate("later", 2, 3, 2)
        pair = Candidate(("x", "y"), (0, 1), ("x", "y"), 3, 2, ("f", "g"), ())
        # 2/3.5 equal, single beats pair irrespective of position.
        self.assertEqual(rank_candidates([pair, single], "P1")[0], single)

    def test_invalid_policy_rejected(self):
        with self.assertRaises(ValueError):
            rank_candidates([], "cost_aware")


class AdmissionAndRetryTests(unittest.TestCase):
    def setUp(self):
        self.expensive = candidate("a", 4, 3, 0)
        self.cheap = candidate("b", 1, 1, 1)

    def test_wallet_skips_expensive_and_admits_cheaper(self):
        chosen, reason = admit([self.expensive, self.cheap], 1, RetryState())
        self.assertEqual(chosen, self.cheap)
        self.assertIsNone(reason)

    def test_wallet_not_just_max_rounds(self):
        self.assertEqual(admit([self.expensive], 2, RetryState())[1],
                         "wallet_insufficient_for_candidates")
        self.assertEqual(admit([], 2, RetryState())[1], "no_localizable_target")

    def test_unmapped_hard_unknown_must_not_be_terminal_no_target(self):
        # A5 P1: empty candidate set with unresolved scope is a localization risk.
        g = graph(["a", "b"])
        unknown = batch(g, [finding("uncertain", ["unmapped_cell"], "UNKNOWN")])
        self.assertEqual(unknown.options, ())
        self.assertEqual(unknown.unresolved, ("uncertain",))
        self.assertEqual(admit(unknown, 10, RetryState()),
                         (None, "localization_incomplete"))

    def test_unresolved_survives_ranking_and_precedes_wallet_or_exhaustion(self):
        g = graph(["a", "b"])
        partial = batch(g, [finding("partial", ["a", "missing"], "UNKNOWN")])
        self.assertTrue(partial.options)
        for policy in ("P0", "P1"):
            ordered = rank_candidates(partial, policy)
            self.assertIsInstance(ordered, CandidateBatch)
            self.assertEqual(ordered.unresolved, partial.unresolved)
            for wallet in (0, 2):
                self.assertEqual(admit(ordered, wallet, RetryState())[1],
                                 "localization_incomplete")
        # Exhausted retry slots must not mask unresolved localization.
        exhausted = RetryState(tuple((c.targets, 2) for c in partial.options))
        self.assertEqual(admit(rank_candidates(partial, "P1"), 2, exhausted)[1],
                         "localization_incomplete")
        # A caller that holds an independently ranked tuple can supply metadata.
        self.assertEqual(admit(rank_candidates(partial.options, "P1"), 2, RetryState(),
                               unresolved=partial.unresolved)[1],
                         "localization_incomplete")

    def test_complete_batch_ranking_and_wallet_are_unchanged(self):
        initial = CandidateBatch((self.expensive, self.cheap))
        for policy in ("P0", "P1"):
            ordered = rank_candidates(initial, policy)
            self.assertIsInstance(ordered, CandidateBatch)
            self.assertEqual(ordered.unresolved, ())
            self.assertEqual(ordered.options, rank_candidates(initial.options, policy))
            self.assertEqual(admit(ordered, 1, RetryState()),
                             (self.cheap, None))
        self.assertEqual(admit(CandidateBatch(()), 1, RetryState())[1],
                         "no_localizable_target")

    def test_bounded_retry_resets_only_after_strict_best_progress(self):
        state = RetryState()
        state = record_attempt(state, self.cheap)
        state = record_attempt(state, self.cheap)
        self.assertEqual(admit([self.cheap], 12, state)[1], "candidates_exhausted")
        unchanged = after_round(state, (2, 1), (2, 1), accepted=True)
        self.assertEqual(unchanged, state)
        rejected = after_round(state, (2, 1), (3, 0), accepted=False)
        self.assertEqual(rejected, state)
        improved = after_round(state, (2, 1), (1, 1), accepted=True)
        self.assertEqual(improved.count(self.cheap.targets), 0)
        self.assertEqual(improved.epoch, 1)
        self.assertEqual(admit([self.cheap], 12, improved)[0], self.cheap)

    def test_output_reservation_optional_extra_gate(self):
        chosen, reason = admit([self.cheap], 1, RetryState(), output_remaining=3,
                               output_reservation=lambda c: 4)
        self.assertIsNone(chosen)
        self.assertEqual(reason, "wallet_insufficient_for_candidates")
        with self.assertRaises(ValueError):
            admit([self.cheap], 1, RetryState(), output_remaining=3)

    def test_v30_vs_v34_acceptance_explicit(self):
        self.assertTrue(accept_score((2, 1), (2, 1)))
        self.assertFalse(accept_score((2, 1), (2, 1), strict=True))
        self.assertTrue(accept_score((2, 1), (1, 3), strict=True))
        self.assertFalse(accept_score((1, 0), (1, 1)))

    def test_equal_closure_cannot_retire_distinct_interventions(self):
        # A5 P1: equality of invalidation sets is not equivalence of interventions.
        first = Candidate(("a",), (0,), ("a", "b"), 2, 1, ("f",), ())
        second = Candidate(("b",), (1,), ("a", "b"), 2, 1, ("f",), ())
        state = record_attempt(RetryState(), first)
        next_state, retired = retire_unchanged_closure(state, [first, second], first,
                                                      unchanged=True)
        self.assertEqual(retired, ())
        self.assertEqual(next_state, state)
        self.assertEqual(admit([first, second], 10, next_state)[0], first)
        # After two genuine attempts on 'a', 'b' still gets its own allowance.
        next_state = record_attempt(next_state, first)
        self.assertEqual(admit([first, second], 10, next_state)[0], second)


class FeedbackTests(unittest.TestCase):
    def test_invalid_output_own_vs_other_node(self):
        last = dict(round=5, reason="invalid_output", identity="a",
                    validator_reason="bad_schema", output={"value": "x"})
        own = previous_attempt_feedback("a", last)
        other = previous_attempt_feedback("b", last)
        self.assertEqual(own["validator_reason"], "bad_schema")
        self.assertEqual(own["your_rejected_output"], {"value": "x"})
        self.assertEqual(other["invalid_producer"], "a")
        self.assertNotIn("your_rejected_output", other)

    def test_regression_feedback_only_own_symptoms(self):
        last = dict(round=2, reason="mandatory_checks_got_worse", worsened=[
            dict(id="constraint_1", symptom_producers=["a"]),
            dict(id="constraint_2", symptom_producers=["b"])])
        out = previous_attempt_feedback("a", last)
        self.assertEqual([f["id"] for f in out["worsened_findings"]], ["constraint_1"])

    def test_no_prior_attempt(self):
        self.assertIsNone(previous_attempt_feedback("a", None))


if __name__ == "__main__":
    unittest.main()
