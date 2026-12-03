"""The language guide sent to the model: complete, consistent with the evaluator, with a working example."""
import json
from pathlib import Path
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))

from gplan.dsl import OPS, SpecError  # noqa: E402
from gplan.induce import LANGUAGE_GUIDE  # noqa: E402
from gplan.language import EXAMPLE_SPEC, OPERATORS, arity_error  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import objective_value, verify  # noqa: E402

CATALOGS = {'products': [dict(name='apples', category='food', price=3, on_sale='yes'),
                         dict(name='robot', category='toys', price=8, on_sale='yes'),
                         dict(name='bread', category='food', price=2, on_sale='yes'),
                         dict(name='kite', category='toys', price=5, on_sale='no')],
            'pairs': [dict(id='food|toys', left='food', right='toys'), dict(id='toys|food', left='toys', right='food')]}
REQS = {'shelves': 3, 'budget': 15}


class LanguageTests(unittest.TestCase):
    def test_every_operator_is_documented(self):
        self.assertEqual(set(OPERATORS), set(OPS))

    def test_every_documented_example_has_the_documented_shape(self):
        for op, spec in OPERATORS.items():
            example = spec[4]
            self.assertEqual(example[0], op)
            self.assertIsNone(arity_error(op, example[1:]), op)

    def test_worked_example_type_checks_and_judges_plans(self):
        spec = Spec.from_dict(EXAMPLE_SPEC)
        plan = {'product[1]': 'apples', 'product[2]': 'robot', 'product[3]': 'bread'}
        plan.update({f'price[{i}]': CATALOGS['products'][[r['name'] for r in CATALOGS['products']].index(v)]['price']
                     for i, v in ((1, 'apples'), (2, 'robot'), (3, 'bread'))})
        self.assertTrue(all(f.state == 'PASS' for f in verify(spec, CATALOGS, REQS, plan)))
        self.assertEqual(objective_value(spec, CATALOGS, REQS, plan), 13)
        bad = dict(plan, **{'product[2]': 'bread', 'price[2]': 2})       # same category next to apples, repeated
        fails = {f.cid for f in verify(spec, CATALOGS, REQS, bad) if f.state == 'FAIL'}
        self.assertEqual(fails, {'neighbours', 'no_repeat'})

    def test_guide_is_json_and_carries_rules_signatures_and_example(self):
        text = json.dumps(LANGUAGE_GUIDE)
        self.assertIn('JSON array [operator, arguments...]', text)
        self.assertEqual(LANGUAGE_GUIDE['operators']['sum']['signature'], '[sum, name, name, expr]')
        self.assertEqual(LANGUAGE_GUIDE['worked_example']['name'], 'shelf_stocking')

    def test_typical_mistakes_get_precise_messages(self):
        base = dict(EXAMPLE_SPEC)
        cases = [
            ('sum(price) <= req(budget)', 'JSON array [operator, arguments...]'),            # infix text
            (['count', ['cell', 'product', ['var', 'i']]], "'count' takes [count, name, name, expr]"),
            (['le', 'price', ['req', 'budget']], "bare name 'price'"),
            (['grounded', ['cell', 'product', ['var', 'i']], 'on_sale'], 'must be [field, expr]'),
        ]
        for check, expected in cases:
            spec = dict(base, constraints=[{'id': 'x', 'forall': [['i', 'shelf']], 'check': check}])
            with self.assertRaises(SpecError) as ctx:
                Spec.from_dict(spec)
            self.assertIn(expected, str(ctx.exception))


if __name__ == '__main__':
    unittest.main()


class RulesGuideTests(unittest.TestCase):
    """The worked examples of the rules and export guides produce exactly what they show."""

    def setUp(self):
        from gplan import language as L
        self.L, self.spec = L, Spec.from_dict(L.EXAMPLE_SPEC)

    def test_examples_run_end_to_end(self):
        from gplan.export import export
        from gplan.rules import consistent, extract, read_output
        L = self.L
        cats, rep = extract(L.EXAMPLE_CONTEXT, L.EXAMPLE_EXTRACT_RULES, L.EXAMPLE_SPEC['catalogs'])
        self.assertEqual((rep['unconsumed_numbers'], rep['ungrounded']), ([], []))
        self.assertEqual(len(cats['products']), 4)
        self.assertEqual({r['id'] for r in cats['pairs']}, {'food|toys', 'toys|food'})
        reqs = {'shelves': 3, 'budget': 15}
        plan, wrong = consistent(self.spec, cats, reqs, read_output(L.EXAMPLE_PLAN_TEXT, L.EXAMPLE_READ_RULES))
        self.assertEqual(wrong, [])
        self.assertTrue(all(f.state == 'PASS' for f in verify(self.spec, cats, reqs, plan)))
        self.assertEqual(export(self.spec, cats, reqs, plan, L.EXAMPLE_EXPORT), L.EXAMPLE_PLAN_TEXT)

    def test_rule_shape_errors_name_the_expected_shape(self):
        from gplan.onboard import rule_shape_errors
        self.assertEqual(rule_shape_errors(self.L.EXAMPLE_EXTRACT_RULES, 'extract', self.spec), [])
        self.assertEqual(rule_shape_errors(self.L.EXAMPLE_READ_RULES, 'read', self.spec), [])
        cases = [
            ([{'catalog': 'products', 'pattern': '(?P<n>a)|(?P<n>b)'}], 'one rule per alternative'),
            ([{'catalog': 'products', 'pattern': '(?P<n>a)', 'rows': [{'key': '{n}', 'fields': ['name']}]}], 'not a list'),
            ([{'catalog': 'shops', 'pattern': 'x'}], 'unknown catalog'),
            ([{'catalog': 'products', 'pattern': '(?P<n>a)', 'rows': [{'key': '{m}'}]}], 'not named groups'),
        ]
        for rules, expected in cases:
            self.assertTrue(any(expected in e for e in rule_shape_errors(rules, 'extract', self.spec)), expected)
        self.assertTrue(any('unknown slots' in e for e in
                            rule_shape_errors([{'pattern': '(?P<a>x)', 'cells': {'shelfx': '{a}'}}], 'read', self.spec)))

    def test_within_matches_every_occurrence_and_shares_its_groups(self):
        from gplan.rules import extract
        text = 'Meet in Rome between day 2 and day 4. Later, in Oslo between day 6 and day 9.'
        rules = [{'catalog': 'products', 'numbers': ['price'], 'within': r'in (?P<name>\w+) between [^.]*',
                  'pattern': r'day (?P<a>\d+) and day (?P<b>\d+)',
                  'rows': [{'key': '{name}', 'fields': {'price': '{a}', 'category': '{b}'}}]}]
        cats, rep = extract(text, rules, self.L.EXAMPLE_SPEC['catalogs'])
        self.assertEqual({r['name']: r['price'] for r in cats['products']}, {'Rome': 2, 'Oslo': 6})
        self.assertEqual(rep['unconsumed_numbers'], [])

    def test_broken_rules_are_dropped_not_fatal(self):
        from gplan.onboard import _salvage
        good = self.L.EXAMPLE_EXTRACT_RULES[2]
        kept, errors = _salvage([{'catalog': 'products', 'pattern': '(?P<n>a)|(?P<n>b)'}, good], 'extract', self.spec)
        self.assertEqual(kept, [good])
        self.assertTrue(errors and errors[0].startswith('dropped rule 0'))

    def test_header_anchor_covers_its_paragraph(self):
        from gplan.rules import extract
        text = 'Allowed neighbours:\nfood then toys, toys then food.\n\nShelves to fill: 3.'
        rules = [{'catalog': 'pairs', 'within': 'Allowed neighbours:', 'pattern': r'(?P<a>\w+) then (?P<b>\w+)',
                  'rows': [{'key': '{a}|{b}', 'fields': {'left': '{a}', 'right': '{b}'}}]}]
        cats, _ = extract(text, rules, self.L.EXAMPLE_SPEC['catalogs'])
        self.assertEqual({r['id'] for r in cats['pairs']}, {'food|toys', 'toys|food'})

    def test_field_inside_row_is_normalized(self):
        spec = dict(self.L.EXAMPLE_SPEC, constraints=[
            {'id': 'cheap', 'forall': [['i', 'shelf']],
             'check': ['le', ['get', ['row', ['cell', 'product', ['var', 'i']], 'price']], 10]}])
        self.assertEqual(Spec.from_dict(spec).constraints[0]['check'],
                         ['le', ['get', ['row', ['cell', 'product', ['var', 'i']]], 'price'], 10])

    def test_export_neighbours_catalog_fields_and_optional_parts(self):
        from gplan.export import export
        plan = {'product[1]': 'apples', 'product[2]': 'robot', 'price[1]': 3, 'price[2]': 8}
        cats = {'products': [dict(name='apples', category='food', price=3, on_sale='yes'),
                             dict(name='robot', category='toys', price=8, on_sale='yes')], 'pairs': []}
        tpl = {'format': 'text', 'per': 'shelf', 'separator': '\n',
               'block': '{product} ({product.category})[[ then {next.product}]]'}
        self.assertEqual(export(self.spec, cats, {'shelves': 2, 'budget': 20}, plan, tpl),
                         'apples (food) then robot\nrobot (toys)')
        with self.assertRaises(KeyError) as ctx:
            export(self.spec, cats, {'shelves': 2, 'budget': 20}, plan, dict(tpl, block='{category}'))
        self.assertIn('available', str(ctx.exception))

    def test_export_first_and_last_blocks(self):
        from gplan.export import export
        plan = {'product[1]': 'apples', 'product[2]': 'robot', 'product[3]': 'bread'}
        cats = {'products': [dict(name=n, category='x', price=1, on_sale='yes') for n in ('apples', 'robot', 'bread')],
                'pairs': []}
        tpl = {'format': 'text', 'per': 'shelf', 'separator': ' ', 'block_first': 'Start {product}.',
               'block': 'Then {product}.', 'block_last': 'End {product}.'}
        self.assertEqual(export(self.spec, cats, {'shelves': 3, 'budget': 9}, plan, tpl),
                         'Start apples. Then robot. End bread.')

