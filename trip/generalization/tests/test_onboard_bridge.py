"""From an accepted onboarding to a kernel_v1 benchmark (plan P2, decisions E1-E3; offline only).

The onboarding is the scripted one of ``test_onboarding`` (NATURAL PLAN Trip toy records
written for the tests). The bridge writes its manifest unchanged, builds the attested
development file from the onboarding's own extraction, and the kernel qualifies the spec and
certifies a plan on a record outside development. A second part checks the qualification of
a spec with an objective on graded plans (check 6 of ``qualify_spec``), on the ``deliveries``
toy of ``test_objective``.
"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))
sys.path.insert(0, str(GEN / 'tests'))

from formats.natural_plan import oracle_extraction  # noqa: E402
from gplan import experiment as X  # noqa: E402
from gplan.benchmark import Benchmark  # noqa: E402
from gplan.fake import greedy_model  # noqa: E402
from gplan.kernel.qualify import qualify_spec  # noqa: E402
from gplan.onboard import Onboarding  # noqa: E402
from gplan.onboard_bridge import BridgeError, attested_development, benchmark_manifest, write_benchmark  # noqa: E402
from gplan.pipeline import run_episode  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from test_objective import CATALOGS, REQS, SPEC as DELIVERIES  # noqa: E402
from test_onboarding import GRADED, R1, R2, evaluator, proposer  # noqa: E402

R3 = {k: v.replace('Vienna', 'Prague').replace('r2', 'r3') for k, v in R2.items()}   # outside development


class Onboarded(unittest.TestCase):
    """The scripted onboarding and the benchmark written from it (shared fixture)."""

    @classmethod
    def setUpClass(cls):
        cls.result = Onboarding(proposer(), [R1, R2], 'Plan a multi-city trip with direct flights.',
                                evaluator=evaluator, graded=GRADED).run()
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        (root / 'data.json').write_text(json.dumps([R3]))
        cls.manifest = benchmark_manifest(cls.result, 'toy_onboarded', '../data.json')
        cls.path, cls.sha = write_benchmark(cls.manifest, root)
        cls.bench = Benchmark.load(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def bench_of(self, manifest, name):
        """A benchmark written from ``manifest`` in a folder of its own (same data)."""
        root = Path(self.tmp.name) / name
        root.mkdir()
        path, _ = write_benchmark(dict(manifest, name=name), root)
        return Benchmark.load(path)


class Bridge(Onboarded):

    def test_the_onboarding_returns_its_development_extraction(self):
        ex = self.result['dev_extractions']
        self.assertEqual([(e['index'], e['id']) for e in ex], [(0, 'r1'), (1, 'r2')])
        for e, r in zip(ex, (R1, R2)):
            self.assertEqual(e['answers'], oracle_extraction(r['prompt_0shot']))

    def test_the_manifest_is_the_onboarding_one(self):
        m, o = self.manifest, self.result['manifest']
        for key in ('spec', 'extract', 'read_gold', 'export'):
            self.assertEqual(m[key], o[key])
        self.assertEqual((m['parser'], m['data']['path'], self.bench.manifest_sha256), (o['parser'], '../data.json', self.sha))
        with self.assertRaises(BridgeError):
            write_benchmark(self.manifest, Path(self.tmp.name))                   # never overwritten
        for bad in (dict(self.result, accepted=False), dict(self.result, manifest=None)):
            with self.assertRaises(BridgeError):
                benchmark_manifest(bad, 'x', 'd.json')
        for name in ('Bad-Name', '../x', ''):
            with self.assertRaises(BridgeError):
                benchmark_manifest(self.result, name, 'd.json')
        no_id = copy.deepcopy(self.result)
        no_id['manifest']['data'].pop('id')
        with self.assertRaises(BridgeError):
            benchmark_manifest(no_id, 'x', 'd.json')

    def test_development_is_attested_from_the_onboarding_extraction(self):
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        self.assertEqual(dev['attestation']['included'], 2)
        for rec, r in zip(dev['records'], (R1, R2)):
            want = {k: v['value'] for k, v in oracle_extraction(r['prompt_0shot']).items()}
            self.assertEqual({k: v['value'] for k, v in rec['_attested_extraction'].items()}, want)
            self.assertNotIn('_oracle_extraction', rec)
        self.assertEqual([g['official_pass'] for g in dev['graded']], [False, True, True])
        # not the records the onboarding read, or already carrying an extraction: refused
        with self.assertRaises(BridgeError):
            attested_development(self.result, self.bench, [R2, R1], GRADED)
        with self.assertRaises(BridgeError):
            attested_development(self.result, self.bench, [dict(R1, _oracle_extraction={}), R2])

    def test_an_extraction_the_kernel_does_not_ground_is_left_out(self):
        result = copy.deepcopy(self.result)
        result['dev_extractions'][0]['answers']['days']['evidence'] = 'not in the request'
        bench = self.bench_of(benchmark_manifest(result, 'toy_ungrounded', '../data.json'), 'toy_ungrounded')
        dev = attested_development(result, bench, [R1, R2], GRADED)
        self.assertEqual(dev['attestation']['included'], 1)
        self.assertIn('r1', dev['attestation']['excluded'])
        self.assertEqual(dev['attestation']['graded_excluded'], 2)                # the graded answers of r1
        X.development_set(bench, dev)                                             # the exclusion is the anchored one
        result['dev_extractions'][1]['reqs']['days'] = 99                         # the gates used another value
        bench = self.bench_of(benchmark_manifest(result, 'toy_other_value', '../data.json'), 'toy_other_value')
        dev = attested_development(result, bench, [R1, R2], GRADED)
        self.assertEqual(dev['attestation']['included'], 0)

    def test_two_attested_extractions_are_refused_by_the_kernel_runner(self):
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        dev['records'][0]['_oracle_extraction'] = dev['records'][0]['_attested_extraction']
        with self.assertRaises(X.ExperimentError):
            X.development_set(self.bench, dev)

    def test_the_onboarded_benchmark_is_qualified_and_certified(self):
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        q = X.qualify_benchmark(self.bench, dev, require_graded=True)
        self.assertTrue(q.qualified, q.reasons)
        inst = self.bench.instances()[0]
        ep = run_episode(self.bench, inst, greedy_model({inst.query: oracle_extraction(inst.query)}),
                         conditions=['guards'], arms=['R4-P0'], protocol='kernel_v1', qualification=q,
                         construction='search', construction_budget=500)
        guards = ep['conditions']['guards']
        self.assertTrue(guards['construction']['kernel']['kernel_pass'])
        rt = guards['construction']['export_roundtrip']
        self.assertEqual((rt['ok'], rt['evaluator_ok']), (True, None))           # rules only during a run (E2)
        self.assertEqual(guards['repair']['R4-P0']['certificate']['state'], 'CERTIFIED_UNDER_ASSUMPTIONS')


class GradedWithObjective(unittest.TestCase):
    """Check 6 with an objective: the reference is the gold of the graded entry's own example."""

    def setUp(self):
        self.spec = Spec.from_dict(DELIVERIES)
        self.gold = {'job[1]': 'B', 'job[2]': 'C', 'job[3]': None}                   # value 9
        self.examples = [dict(id='r1', catalogs=CATALOGS, reqs=REQS, plan=self.gold)]
        neg = dict(catalogs=CATALOGS, reqs=REQS, plan={'job[1]': 'B', 'job[2]': 'B', 'job[3]': None})
        self.negatives = [neg, dict(neg, plan={'job[1]': 'D', 'job[2]': None, 'job[3]': None})]

    def graded(self, plan, official, example=0, record='r1', **kw):
        g = dict(catalogs=CATALOGS, reqs=REQS, plan=plan, official_pass=official, record=record, **kw)
        return dict(g, example=example) if example is not None else g

    def qualify(self, *graded, examples=None):
        return qualify_spec(self.spec, examples or self.examples, self.negatives, graded=list(graded))

    def test_a_valid_worse_plan_graded_wrong_is_consistent(self):
        q = self.qualify(self.graded({'job[1]': 'A', 'job[2]': None, 'job[3]': None}, False),   # value 1
                         self.graded({'job[1]': 'C', 'job[2]': 'B', 'job[3]': None}, True))     # value 9
        self.assertTrue(q.qualified, q.reasons)
        self.assertEqual((q.report['false_accepts'], q.report['worse_than_reference']), ([], [0]))

    def test_a_plan_as_good_as_gold_graded_wrong_is_a_false_accept(self):
        q = self.qualify(self.graded({'job[1]': 'C', 'job[2]': 'B', 'job[3]': None}, False))
        self.assertIn('false_accept_on_graded', q.reasons)

    def test_q6_01_the_reference_cannot_be_supplied(self):
        # Audit M1-Q6-01: an invalid "reference" of higher value hid a false accept; the field is ignored
        q = self.qualify(self.graded({'job[1]': 'C', 'job[2]': 'B', 'job[3]': None}, False,
                                     reference={'job[1]': 'B', 'job[2]': 'B', 'job[3]': 'B'}))
        self.assertIn('false_accept_on_graded', q.reasons)
        # nor borrowed from another example: a better gold of another context does not count
        other = dict(id='r2', catalogs={'jobs': CATALOGS['jobs'] + [dict(id='E', value=30, weight=1)]}, reqs=REQS,
                     plan={'job[1]': 'E', 'job[2]': None, 'job[3]': None})
        q = self.qualify(self.graded({'job[1]': 'C', 'job[2]': 'B', 'job[3]': None}, False, example=1),
                         examples=self.examples + [other])
        self.assertIn('graded_reference_invalid', q.reasons)

    def test_q6_02_every_graded_entry_names_its_example(self):
        # Audit M1-Q6-02: an invalid graded plan without reference passed
        q = self.qualify(self.graded({'job[1]': 'B', 'job[2]': 'B', 'job[3]': None}, False, example=None))
        self.assertIn('graded_reference_invalid', q.reasons)
        for bad in (True, 5, -1, '0'):
            q = self.qualify(self.graded({'job[1]': 'A', 'job[2]': None, 'job[3]': None}, False, example=bad))
            self.assertIn('graded_reference_invalid', q.reasons, bad)

    def test_q6_the_example_must_have_the_graded_context(self):
        changed = dict(self.graded({'job[1]': 'A', 'job[2]': None, 'job[3]': None}, False), reqs={'capacity': 9})
        self.assertIn('graded_reference_invalid', self.qualify(changed).reasons)

    def test_without_an_objective_the_check_is_unchanged(self):
        plain = Spec.from_dict({k: v for k, v in DELIVERIES.items() if k != 'objective'})
        g = dict(catalogs=CATALOGS, reqs=REQS, plan={'job[1]': 'A', 'job[2]': None, 'job[3]': None},
                 official_pass=False)
        q = qualify_spec(plain, self.examples, self.negatives, graded=[g])
        self.assertIn('false_accept_on_graded', q.reasons)
        self.assertNotIn('worse_than_reference', q.report)

    def test_n04_a_foreign_gold_with_the_same_context_is_not_the_reference(self):
        # Audit M1-C1-N04: r2 has r1's catalogs and requirements and a better gold; the officially
        # rejected plan (r1's own gold, value 1) stopped counting as a false accept
        weak = {'job[1]': 'A', 'job[2]': None, 'job[3]': None}
        examples = [dict(self.examples[0], id='r1', plan=weak), dict(self.examples[0], id='r2')]
        self.assertIn('false_accept_on_graded', self.qualify(self.graded(weak, False), examples=examples).reasons)
        q = self.qualify(self.graded(weak, False, example=1), examples=examples)
        self.assertIn('graded_reference_invalid', q.reasons)
        for record in (None, 'r3', 1):
            q = self.qualify(self.graded(weak, False, record=record), examples=examples)
            self.assertIn('graded_reference_invalid', q.reasons, record)
        twins = [dict(self.examples[0], id='r1', plan=weak), dict(self.examples[0], id='r1')]   # ambiguous id
        q = self.qualify(self.graded(weak, False, example=1), examples=twins)
        self.assertIn('graded_reference_invalid', q.reasons)

    def test_n08_without_an_objective_the_development_digest_is_unchanged(self):
        from gplan.kernel.qualify import development_digest
        plain = Spec.from_dict({k: v for k, v in DELIVERIES.items() if k != 'objective'})
        g = dict(catalogs=CATALOGS, reqs=REQS, plan=self.gold, official_pass=True)
        base = development_digest(plain, self.examples, self.negatives, [g])
        for extra in (dict(example=0), dict(record='r1'), dict(example=0, record='r1')):
            self.assertEqual(development_digest(plain, self.examples, self.negatives, [dict(g, **extra)]), base)
        self.assertNotEqual(development_digest(self.spec, self.examples, self.negatives, [dict(g, example=0)]),
                            development_digest(self.spec, self.examples, self.negatives, [dict(g, example=0,
                                                                                               record='r1')]))


class AuditM1Attestation(Onboarded):
    """M1-E-01 ... 03: records, extractions, graded answers, manifest and development set are bound."""

    def test_e01_a_record_with_the_same_query_and_another_id_is_refused(self):
        with self.assertRaises(BridgeError):
            attested_development(self.result, self.bench, [dict(R1, id='different'), R2], GRADED)

    def test_e01_records_with_the_same_id_are_refused(self):
        with self.assertRaises(BridgeError):
            attested_development(self.result, self.bench, [R1, dict(R2, id='r1')], GRADED)
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        dev['records'][1]['id'] = 'r1'
        with self.assertRaises(X.ExperimentError):
            X.development_set(self.bench, dev)

    def test_e01_a_graded_answer_follows_its_record_by_content(self):
        dev = attested_development(self.result, self.bench, [R1, R2], [(copy.deepcopy(r), a, g) for r, a, g in GRADED])
        self.assertEqual([g['record'] for g in dev['graded']], ['r1', 'r1', 'r2'])

    def test_e02_a_forged_attested_value_is_refused_on_load(self):
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        dev['records'][0]['_attested_extraction']['days'] = {'value': 99, 'evidence': 'not in query'}
        with self.assertRaises(X.ExperimentError):
            X.development_set(self.bench, dev)
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        dev['records'][0]['_attested_extraction']['nope'] = {'value': 1, 'evidence': 'x'}
        with self.assertRaises(X.ExperimentError):
            X.development_set(self.bench, dev)

    def test_e02_graded_requirements_cannot_be_overridden(self):
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        dev['graded'][0]['reqs'] = {'days': 99}
        with self.assertRaises(X.ExperimentError):
            X.development_set(self.bench, dev)

    def test_e03_the_onboarding_must_be_the_benchmark_one(self):
        other = copy.deepcopy(self.result)
        other['manifest']['export'] = dict(other['manifest']['export'], separator='\n\n')
        with self.assertRaises(BridgeError):
            attested_development(other, self.bench, [R1, R2], GRADED)
        dev = attested_development(self.result, self.bench, [R1, R2], GRADED)
        dev['attestation']['onboarding_manifest_sha256'] = '0' * 64
        with self.assertRaises(X.ExperimentError):
            X.development_set(self.bench, dev)



class AuditM1Confirmation(Onboarded):
    """M1-C1-N05 ... N07: the development set is checked on load against the benchmark manifest."""

    def dev(self):
        return attested_development(self.result, self.bench, [R1, R2], GRADED)

    def refused(self, dev, bench=None):
        with self.assertRaises(X.ExperimentError):
            X.development_set(bench or self.bench, dev)

    def test_the_anchored_set_loads(self):
        examples, _, graded = X.development_set(self.bench, self.dev())
        self.assertEqual(([e['id'] for e in examples], len(graded)), (['r1', 'r2'], 3))

    def test_n05_a_graded_answer_cannot_change_record(self):
        dev = self.dev()
        dev['graded'][0]['record'] = 'r2'
        self.refused(dev)
        dev = self.dev()
        dev['graded'][0].update(record='r2', record_sha256=dev['graded'][2]['record_sha256'])
        self.refused(dev)                       # not an answer the onboarding graded for r2
        for k, v in (('official_pass', True), ('answer', 'something else'), ('valid_alternative', True)):
            dev = self.dev()
            dev['graded'][0][k] = v
            self.refused(dev)
        dev = self.dev()
        dev['graded'][0]['plan'] = dict(dev['graded'][2]['plan'])
        self.refused(dev)

    def test_n05_a_record_digest_needs_plain_json(self):
        from gplan.onboard import record_digest
        for bad in ({'extra': {1: 'x'}}, {'extra': ('x',)}, {'extra': float('nan')}, {'extra': {'x'}}):
            with self.assertRaises(ValueError):
                record_digest(bad)
        self.assertNotEqual(record_digest({'extra': ['x']}), record_digest({'extra': ['y']}))

    def test_n06_the_benchmark_decides_the_attested_mode(self):
        dev = self.dev()
        for r in dev['records']:
            r['_oracle_extraction'] = r.pop('_attested_extraction')
        self.refused(dev)
        dev = self.dev()
        for r in dev['records']:
            del r['_attested_extraction']
        self.refused(dev)
        dev = self.dev()
        dev['records'][0]['_attested_extraction'] = {}
        self.refused(dev)
        dev = self.dev()
        del dev['records'][1]                    # an attested record left out
        dev['graded'] = [g for g in dev['graded'] if g['record'] != 'r2']
        self.refused(dev)
        dev = self.dev()
        dev['negatives'] = [dict(record='r1', plan={})]
        self.refused(dev)
        # and an attested extraction needs an onboarded benchmark
        plain = self.bench_of({k: v for k, v in self.manifest.items() if k != 'provenance'}, 'toy_plain')
        self.refused(self.dev(), plain)

    def test_n07_the_configuration_is_the_one_the_provenance_names(self):
        changed = copy.deepcopy(self.manifest)
        changed['export'] = dict(changed['export'], separator='\n\n')
        other = self.bench_of(changed, 'toy_changed_export')
        self.refused(self.dev(), other)
        with self.assertRaises(BridgeError):
            attested_development(self.result, other, [R1, R2], GRADED)
        moved = copy.deepcopy(self.manifest)
        moved['data'] = dict(moved['data'], path='../data.json')      # the data path is not configuration
        X.development_set(self.bench_of(moved, 'toy_moved'), self.dev())
        dev = self.dev()
        dev['attestation']['extractions'][0]['reqs']['days'] = 99
        self.refused(dev)



class AuditM1Confirmation2(Onboarded):
    """C2-N03, C2-N04: the graded answers and the exclusion report are the anchored ones, all of them."""

    def dev(self):
        return attested_development(self.result, self.bench, [R1, R2], GRADED)

    def refused(self, dev):
        with self.assertRaises(X.ExperimentError):
            X.development_set(self.bench, dev)

    def test_c2_n03_no_graded_answer_may_be_dropped_or_duplicated(self):
        dev = self.dev()
        dev['graded'].pop(0)                                   # the negative answer
        self.refused(dev)
        dev = self.dev()
        dev['graded'] = [g for g in dev['graded'] if g['official_pass']][:1]
        self.refused(dev)
        dev = self.dev()
        positive = next(g for g in dev['graded'] if g['official_pass'])
        dev['graded'] = [copy.deepcopy(positive) for _ in dev['graded']]
        self.refused(dev)
        dev = self.dev()
        dev['graded'].append(copy.deepcopy(dev['graded'][0]))
        self.refused(dev)
        # and the bridge takes all and only the graded answers the onboarding used
        with self.assertRaises(BridgeError):
            attested_development(self.result, self.bench, [R1, R2], GRADED[1:])
        with self.assertRaises(BridgeError):
            attested_development(self.result, self.bench, [R1, R2], list(GRADED) + [GRADED[0]])

    def test_c2_n04_the_exclusion_report_is_recomputed(self):
        for change in (dict(included=0), dict(excluded={'r1': 'no_extraction'}), dict(graded_excluded=99),
                       dict(excluded={})):
            dev = self.dev()
            dev['attestation'].update(change)
            if change == dict(excluded={}):
                continue                                       # already the true report: loads
            self.refused(dev)
        X.development_set(self.bench, self.dev())
        # the records must be the ones given to the onboarding, in its order
        with self.assertRaises(BridgeError):
            attested_development(self.result, self.bench, [R1], [g for g in GRADED if g[0] is R1])


if __name__ == '__main__':
    unittest.main()
