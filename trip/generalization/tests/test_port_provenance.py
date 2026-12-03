"""Offline, benchmark-neutral tests for the isolated provenance prototype."""
from dataclasses import replace
import unittest

from gplan.provenance_v2 import Artifact, CoOutputManifest, DynamicRead, InputRef, Registry, fingerprint


def artifact(name, version=1, value=None, producer="offline", **kwargs):
    # Fixture source/observations are explicitly marked as complete.
    kwargs.setdefault("complete", True)
    kwargs.setdefault("bounded", True)
    return Artifact.from_value(name, version, producer, value, **kwargs)


class ProvenanceTests(unittest.TestCase):

    def test_observed_sibling_context_before_after(self):
        # OLD: structural edges only: a decision could read allocation during its
        # prompt without an edge; changing allocation would leave quote stale.
        allocation = artifact("allocation", value={"pool": 10})
        quote = artifact("quote", value=5, observed=(allocation.ref,))
        reg = Registry((allocation, quote))
        self.assertEqual(reg.closure({"allocation"}).identities,
                         frozenset({"allocation", "quote"}))
        reg = reg.append(artifact("allocation", 2, {"pool": 8}))
        self.assertIn("quote", reg.closure().stale)
        self.assertFalse(reg.can_reuse("quote"))
        with self.assertRaisesRegex(ValueError, "stale"):
            reg.assert_fresh()

    def test_unnecessary_observed_edge_overinvalidates_safely(self):
        inventory = artifact("inventory", value=7)
        cached = artifact("cached", value="constant", observed=(inventory.ref,))
        reg = Registry((inventory, cached))
        self.assertTrue(reg.can_reuse("cached"))
        self.assertIn("cached", reg.closure({"inventory"}).identities)

    def test_dynamic_index_captures_selector_and_full_data_universe(self):
        idx = artifact("index", value=1)
        shelf1 = artifact("shelf[1]", value=20)
        shelf2 = artifact("shelf[2]", value=30)
        read = DynamicRead(idx.ref, (shelf1.ref, shelf2.ref), shelf1.ref, complete=True)
        derived = artifact("derived_stock", value=20, dynamic=(read,))
        reg = Registry((idx, shelf1, shelf2, derived))
        self.assertIn("derived_stock", reg.closure({"index"}).identities)
        self.assertIn("derived_stock", reg.closure({"shelf[1]"}).identities)
        self.assertIn("derived_stock", reg.closure({"shelf[2]"}).identities)
        changed = reg.append(artifact("index", 2, 2))
        self.assertFalse(changed.can_reuse("derived_stock"))
        self.assertIn("derived_stock", changed.closure().stale)

    def test_dynamic_unknown_index_with_known_universe_is_safe(self):
        idx = artifact("selector", value=None)
        left = artifact("left", value=4)
        right = artifact("right", value=6)
        derived = artifact("lookup", value=None,
                           dynamic=(DynamicRead(idx.ref, (left.ref, right.ref), complete=True),))
        reg = Registry((idx, left, right, derived))
        self.assertFalse(reg.closure().global_fallback)
        self.assertIn("lookup", reg.closure({"right"}).identities)

    def test_unbounded_dynamic_universe_causes_global_fallback(self):
        idx = artifact("index", value=1)
        value = artifact("item_a", value=10)
        independent = artifact("independent", value=9)
        read = DynamicRead(idx.ref, (value.ref,), complete=False)
        derived = artifact("derived", value=10, dynamic=(read,))
        reg = Registry((idx, value, independent, derived))
        inv = reg.closure()
        self.assertTrue(inv.global_fallback)
        self.assertEqual(inv.identities, frozenset(reg.current()))
        self.assertFalse(reg.can_reuse("independent"))

    def test_bounded_incomplete_dependency_fails_closed(self):
        source = artifact("resource", value=2)
        unaffected = artifact("unrelated", value=5)
        uncertain = artifact("summary", value=2, complete=False, bounded=True,
                             unknown_scope=("resource",))
        consumer = artifact("consumer", value=2, declared=(uncertain.ref,))
        reg = Registry((source, unaffected, uncertain, consumer))
        inv = reg.closure()
        self.assertFalse(inv.global_fallback)
        self.assertEqual(inv.identities, frozenset({"summary", "consumer"}))
        self.assertTrue(reg.can_reuse("unrelated"))

    def test_unbounded_incomplete_dependency_fails_global(self):
        source = artifact("resource", value=3)
        unknown = artifact("summary", value=3, complete=False, bounded=False)
        reg = Registry((source, unknown))
        self.assertTrue(reg.closure().global_fallback)

    def test_a5_partial_group_publication_is_rejected(self):
        # A5 reproduction: publishing only a of {a,b} must never become reusable.
        a = artifact("a", value=1, co_output_group="pair", generation="g1")
        with self.assertRaisesRegex(ValueError, "co-output"):
            Registry().append(a)

    def test_cooutputs_invalidate_as_one_invocation(self):
        a = artifact("inventory_value", value=2, co_output_group="batch",
                     generation="execution-1")
        b = artifact("inventory_label", value="low", co_output_group="batch",
                     generation="execution-1")
        c = artifact("decision", value="reorder", declared=(b.ref,))
        m1 = CoOutputManifest("batch", "execution-1", 1,
                              ("inventory_value", "inventory_label"), attested=True)
        m2 = CoOutputManifest("batch", "execution-2", 2,
                              ("inventory_value", "inventory_label"), attested=True)
        reg = Registry((a, b, c), co_output_manifests=(m1,))
        self.assertEqual(reg.closure({"inventory_value"}).identities,
                         frozenset({"inventory_value", "inventory_label", "decision"}))
        a2 = artifact("inventory_value", 2, 4, co_output_group="batch",
                      generation="execution-2")
        b2 = artifact("inventory_label", 2, "ok", co_output_group="batch",
                      generation="execution-2")
        with self.assertRaisesRegex(ValueError, "incomplete co-output"):
            reg.append(a2, manifest=m2)
        refreshed = reg.append_batch((a2, b2), manifests=(m2,))
        self.assertIn("decision", refreshed.closure().stale)
        self.assertFalse(refreshed.can_reuse("decision"))

    def test_adding_edges_never_decreases_closure(self):
        a = artifact("a", value=1)
        b = artifact("b", value=2)
        c = artifact("c", value=3, declared=(a.ref,))
        d0 = artifact("d", value=4, declared=(c.ref,))
        d1 = artifact("d", value=4, declared=(c.ref,), observed=(b.ref,))
        before = Registry((a, b, c, d0))
        after = Registry((a, b, c, d1))
        for changed in ({"a"}, {"b"}, {"c"}, {"a", "b"}):
            self.assertLessEqual(before.closure(changed).identities,
                                 after.closure(changed).identities)

    def test_version_gap_rejected(self):
        one = artifact("a", value=1)
        with self.assertRaisesRegex(ValueError, "contiguous"):
            Registry((one, artifact("a", 3, 2)))

    def test_cyclic_identity_dependencies_rejected_including_observed(self):
        a1 = artifact("a", value=1)
        b1 = artifact("b", value=2, declared=(a1.ref,))
        a2 = artifact("a", 2, 3, observed=(b1.ref,))
        with self.assertRaisesRegex(ValueError, "cyclic"):
            Registry((a1, b1, a2))

    def test_missing_or_wrong_version_fingerprint_rejected(self):
        a = artifact("a", value=10)
        unknown = InputRef("a", 2, a.fingerprint)
        bogus = InputRef("a", 1, fingerprint(11))
        for ref in (unknown, bogus):
            with self.subTest(ref=ref):
                with self.assertRaisesRegex(ValueError, "dependency"):
                    Registry((a, artifact("b", value=1, declared=(ref,))))

    def test_conflicting_input_versions_rejected(self):
        a1 = artifact("a", value=1)
        a2 = artifact("a", 2, 2)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            artifact("derived", value=2, declared=(a1.ref,), observed=(a2.ref,))
        Registry((a1, a2))

    def test_content_fingerprint_tampering_rejected(self):
        a = artifact("item", value={"z": 1})
        with self.assertRaisesRegex(ValueError, "fingerprint mismatch"):
            replace(a, fingerprint=fingerprint({"z": 2}))
        self.assertEqual(fingerprint({"b": 1, "a": 2}),
                         fingerprint({"a": 2, "b": 1}))

    def test_external_context_requires_explicit_matching_hash(self):
        h = fingerprint({"catalog_revision": 1})
        item = artifact("allocation", value=10, external_fingerprint=h)
        reg = Registry((item,))
        self.assertTrue(reg.can_reuse("allocation", external_fingerprint=h))
        self.assertFalse(reg.can_reuse("allocation"))
        self.assertFalse(reg.can_reuse("allocation",
                                       external_fingerprint=fingerprint({"catalog_revision": 2})))

    def test_same_content_new_version_invalidates_consumers(self):
        a1 = artifact("capacity", value=10)
        plan = artifact("plan", value=5, declared=(a1.ref,))
        reg = Registry((a1, plan)).append(artifact("capacity", 2, 10))
        self.assertFalse(reg.can_reuse("plan"))

    def test_dynamic_selected_must_belong_to_universe(self):
        idx = artifact("idx", value=1)
        a = artifact("a", value=11)
        b = artifact("b", value=12)
        with self.assertRaisesRegex(ValueError, "captured universe"):
            DynamicRead(idx.ref, (a.ref,), selected=b.ref, complete=True)

    def test_unknown_changed_artifact_is_rejected(self):
        reg = Registry((artifact("slot", value=1),))
        with self.assertRaisesRegex(ValueError, "unknown changed"):
            reg.closure({"not_a_slot"})

    def test_input_snapshot_provides_observed_refs(self):
        capacity = artifact("capacity", value=12)
        price = artifact("price", value=2)
        reg = Registry((capacity, price))
        self.assertEqual(reg.refs(["price", "capacity", "price"]),
                         (capacity.ref, price.ref))

    def test_inventory_and_resource_allocation_transitive(self):
        capacity = artifact("capacity", value=4)
        stock = artifact("inventory", value=4, observed=(capacity.ref,))
        allocation = artifact("allocation", value=3, declared=(stock.ref,))
        remaining = artifact("remaining", value=1, declared=(allocation.ref, stock.ref))
        reg = Registry((capacity, stock, allocation, remaining))
        self.assertEqual(reg.closure({"capacity"}).identities,
                         frozenset({"capacity", "inventory", "allocation", "remaining"}))


    def test_exhaustive_four_node_monotonicity(self):
        # Every forward-only DAG on four nodes, every additional edge, and
        # every nonempty changed set: closure may grow, never shrink.
        from itertools import combinations
        names = ("n0", "n1", "n2", "n3")
        possible = tuple((i, j) for i in range(4) for j in range(i + 1, 4))
        subsets = [set(c) for size in range(1, 5)
                   for c in combinations(names, size)]
        comparisons = 0

        def build(edges):
            arts = []
            for j, name in enumerate(names):
                parents = tuple(arts[i].ref for i in range(j) if (i, j) in edges)
                arts.append(artifact(name, value=j, declared=parents))
            return Registry(tuple(arts))

        for mask in range(1 << len(possible)):
            edges = {e for bit, e in enumerate(possible) if mask & (1 << bit)}
            base = build(edges)
            for e in set(possible) - edges:
                enlarged = build(edges | {e})
                for changed in subsets:
                    self.assertLessEqual(base.closure(changed).identities,
                                         enlarged.closure(changed).identities)
                    comparisons += 1
        self.assertEqual(comparisons, 2880)

    def test_recycled_generation_cannot_hide_partial_cooutput_update(self):
        left = artifact("left", value=1, co_output_group="paired",
                        generation="run-1")
        right = artifact("right", value=2, co_output_group="paired",
                         generation="run-1")
        manifest = CoOutputManifest("paired", "run-1", 1,
                                    ("left", "right"), attested=True)
        reg = Registry((left, right), co_output_manifests=(manifest,))
        false_update = artifact("left", 2, 3, co_output_group="paired",
                                generation="run-1")
        with self.assertRaisesRegex(ValueError, "co-output member or version"):
            reg.append(false_update)


    def test_completeness_claims_must_be_explicit(self):
        with self.assertRaisesRegex(ValueError, "completeness"):
            Artifact.from_value("a", 1, "source", 1)
        idx = artifact("index", value=1)
        source = artifact("data", value=4)
        with self.assertRaisesRegex(ValueError, "complete flag"):
            DynamicRead(idx.ref, (source.ref,))


    def test_evidence_hashes_are_immutable_and_well_formed(self):
        request_sha = fingerprint({"prompt": "resource allocation"})
        recorded = artifact("decision", value=2,
                            evidence_hashes=(("request", request_sha),))
        self.assertEqual(recorded.evidence_hashes, (("request", request_sha),))
        with self.assertRaisesRegex(ValueError, "evidence"):
            artifact("bad", value=1,
                     evidence_hashes=(("request", request_sha),
                                      ("request", request_sha)))
        with self.assertRaisesRegex(ValueError, "evidence"):
            artifact("bad", value=1,
                     evidence_hashes=(("request", "not-a-sha"),))

    def test_long_dependency_chain_is_transitive(self):
        history = [artifact("source_0", value=0)]
        for i in range(1, 101):
            history.append(artifact(f"source_{i}", value=i,
                                    declared=(history[-1].ref,)))
        reg = Registry(tuple(history))
        self.assertEqual(len(reg.closure({"source_0"}).identities), 101)


    def test_attested_batch_is_atomic_and_does_not_mutate_failed_base(self):
        a = artifact("a", value=2, co_output_group="pair", generation="g1")
        b = artifact("b", value=3, co_output_group="pair", generation="g1")
        cert = CoOutputManifest("pair", "g1", 1, ("a", "b"), attested=True)
        base = Registry((artifact("independent", value=7),))
        with self.assertRaisesRegex(ValueError, "incomplete co-output"):
            base.append(a, manifest=cert)
        with self.assertRaisesRegex(ValueError, "incomplete co-output"):
            base.append_batch((a,), manifests=(cert,))
        with self.assertRaisesRegex(ValueError, "incomplete co-output"):
            Registry((a,), co_output_manifests=(cert,))
        self.assertEqual(set(base.current()), {"independent"})
        self.assertTrue(base.can_reuse("independent"))
        done = base.append_batch((a, b), manifests=(cert,))
        self.assertTrue(done.can_reuse("a"))
        self.assertTrue(done.can_reuse("b"))
        with self.assertRaisesRegex(ValueError, "unknown co-output"):
            Registry(done.history)  # cannot replay without manifest

    def test_unknown_group_and_generation_fail_closed(self):
        a = artifact("a", value=1, co_output_group="pair", generation="g1")
        b = artifact("b", value=2, co_output_group="pair", generation="g1")
        with self.assertRaisesRegex(ValueError, "unknown co-output"):
            Registry().append(a)
        with self.assertRaisesRegex(ValueError, "unknown co-output"):
            Registry((a, b))
        wrong = CoOutputManifest("pair", "g2", 1, ("a", "b"), attested=True)
        with self.assertRaisesRegex(ValueError, "unknown co-output"):
            Registry((a, b), co_output_manifests=(wrong,))
        with self.assertRaisesRegex(ValueError, "duplicate co-output"):
            Registry(co_output_manifests=(wrong, wrong))

    def test_membership_attestation_is_explicit(self):
        for flag in (None, False, 1):
            with self.subTest(flag=flag):
                with self.assertRaisesRegex(ValueError, "attested"):
                    CoOutputManifest("pair", "g1", 1, ("a", "b"), attested=flag)
        for members in (("a",), ("a", "a"), ("a", ""), (), "ab"):
            with self.subTest(members=members):
                with self.assertRaisesRegex(ValueError, "members"):
                    CoOutputManifest("pair", "g1", 1, members, attested=True)


    def test_grouped_output_invocation_version_must_match(self):
        a1 = artifact("a", value=1, co_output_group="pair", generation="g1")
        b1 = artifact("b", value=2, co_output_group="pair", generation="g1")
        wrong = CoOutputManifest("pair", "g1", 2, ("a", "b"), attested=True)
        with self.assertRaisesRegex(ValueError, "co-output member or version"):
            Registry((a1, b1), co_output_manifests=(wrong,))
        m1 = CoOutputManifest("pair", "g1", 1, ("a", "b"), attested=True)
        reg = Registry((a1, b1), co_output_manifests=(m1,))
        a2 = artifact("a", 2, 3, co_output_group="pair", generation="g2")
        b2 = artifact("b", 2, 4, co_output_group="pair", generation="g2")
        wrong_new = CoOutputManifest("pair", "g2", 1, ("a", "b"), attested=True)
        with self.assertRaisesRegex(ValueError, "co-output member or version"):
            reg.append_batch((a2, b2), manifests=(wrong_new,))
        with self.assertRaisesRegex(ValueError, "duplicate co-output"):
            reg.append_batch((a2, b2), manifests=(m1,))
        m2 = CoOutputManifest("pair", "g2", 2, ("a", "b"), attested=True)
        self.assertEqual(reg.append_batch((a2, b2), manifests=(m2,))
                         .current()["b"].version, 2)

    def test_membership_cannot_change_between_generations(self):
        a = artifact("a", value=1, co_output_group="pair", generation="g1")
        b = artifact("b", value=2, co_output_group="pair", generation="g1")
        m1 = CoOutputManifest("pair", "g1", 1, ("a", "b"), attested=True)
        reg = Registry((a, b), co_output_manifests=(m1,))
        changed = CoOutputManifest("pair", "g2", 2, ("a", "c"), attested=True)
        with self.assertRaisesRegex(ValueError, "membership cannot change"):
            reg.append_batch((), manifests=(changed,))
        with self.assertRaisesRegex(ValueError, "cannot enter or leave"):
            reg.append(artifact("a", 2, 4))
        overlap = CoOutputManifest("other", "g1", 1, ("a", "c"), attested=True)
        with self.assertRaisesRegex(ValueError, "multiple groups"):
            reg.append_batch((), manifests=(overlap,))


    def test_peer_change_invalidates_group_observed_and_dynamic(self):
        a1 = artifact("capacity", value=10, co_output_group="pair", generation="g1")
        b1 = artifact("stock", value=4, co_output_group="pair", generation="g1")
        selector = artifact("index", value=1)
        decision = artifact("decision", value=3, observed=(b1.ref,))
        lookup = artifact("lookup", value=4,
                          dynamic=(DynamicRead(selector.ref, (a1.ref, b1.ref),
                                               selected=b1.ref, complete=True),))
        independent = artifact("unrelated", value=99)
        m1 = CoOutputManifest("pair", "g1", 1, ("stock", "capacity"), attested=True)
        reg = Registry((a1, b1, selector, decision, lookup, independent),
                       co_output_manifests=(m1,))
        self.assertTrue(reg.can_reuse("lookup"))
        a2 = artifact("capacity", 2, 9, co_output_group="pair", generation="g2")
        b2 = artifact("stock", 2, 5, co_output_group="pair", generation="g2")
        m2 = CoOutputManifest("pair", "g2", 2, ("capacity", "stock"), attested=True)
        with self.assertRaisesRegex(ValueError, "incomplete co-output"):
            reg.append(a2, manifest=m2)
        updated = reg.append_batch((a2, b2), manifests=(m2,))
        self.assertEqual(updated.closure({"capacity"}).identities,
                         frozenset({"capacity", "stock", "decision", "lookup"}))
        self.assertIn("lookup", updated.closure().stale)
        self.assertIn("decision", updated.closure().stale)
        self.assertFalse(updated.can_reuse("decision"))
        self.assertFalse(updated.can_reuse("lookup"))
        self.assertTrue(updated.can_reuse("unrelated"))

    def test_mismatched_peer_generation_and_partial_history_rejected(self):
        a1 = artifact("a", value=1, co_output_group="pair", generation="g1")
        b1 = artifact("b", value=2, co_output_group="pair", generation="g1")
        m1 = CoOutputManifest("pair", "g1", 1, ("a", "b"), attested=True)
        m2 = CoOutputManifest("pair", "g2", 2, ("a", "b"), attested=True)
        a2 = artifact("a", 2, 3, co_output_group="pair", generation="g2")
        b2_wrong = artifact("b", 2, 4, co_output_group="pair", generation="g3")
        with self.assertRaisesRegex(ValueError, "unknown co-output"):
            Registry((a1, b1, a2, b2_wrong),
                     co_output_manifests=(m1, m2))
        with self.assertRaisesRegex(ValueError, "incomplete co-output"):
            Registry((a1, b1, a2), co_output_manifests=(m1, m2))


if __name__ == "__main__":
    unittest.main()
