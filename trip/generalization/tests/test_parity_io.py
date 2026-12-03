"""Synthetic fixtures for the TravelPlanner format layer and the public-rule spec. No raw data."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'parity'))

import tp_io  # noqa: E402
from formats.travelplanner_tables import TABLES  # noqa: E402
from domains.travelplanner_public import SPEC  # noqa: E402
from gplan.spec import Spec  # noqa: E402
from gplan.verify import verify  # noqa: E402


def table(prefix, rows):
    cols = TABLES[prefix]
    cells = [cols] + [tuple(str(v) for v in r) for r in rows]
    widths = [max(len(c[i]) for c in cells) for i in range(len(cols))]
    return '\n'.join(' '.join(v.rjust(w) for v, w in zip(c, widths)) for c in cells)


SECTIONS = [
    ('Flight from Washington to Tampa on 2022-03-25', table('Flight from ', [
        ('F100', '200', '08:00', '10:30', '2 hours 30 minutes', '2022-03-25', 'Washington', 'Tampa', '1300.0')])),
    ('Taxi from Tampa to Washington', 'taxi, from Tampa to Washington, duration: 14 hours 10 mins, distance: 1500 km, cost: 1500'),
    ('Accommodations in Tampa', table('Accommodations in ', [
        ('Bay Loft', '100.0', 'Private room', 'No parties', '2.0', '2.0', '4.0', 'Tampa'),
        ('Long Stay', '50.0', 'Private room', 'No pets', '5.0', '2.0', '4.0', 'Tampa')])),
    ('Restaurants in Tampa', table('Restaurants in ', [
        ('Cafe A', '10', 'Cafe', '4.0', 'Tampa'), ('Grill B', '20', 'BBQ', '4.0', 'Tampa'),
        ('Deli C', '15', 'Deli', '4.0', 'Tampa'), ('Bistro D', '30', 'French', '4.0', 'Tampa')])),
    ('Attractions in Tampa', table('Attractions in ', [
        ('Zoo', '1', '2', 'Addr', '555', 'x', 'Tampa'), ('Aquarium', '1', '2', 'Addr', '555', 'x', 'Tampa')])),
]
REFS = repr([dict(Description=d, Content=c) for d, c in SECTIONS])
SPECIFICATION = dict(days=3, party=2, budget_usd='3000', budget_qualifier='requested_ceiling',
                     dates=['2022-03-25', '2022-03-27'])


def day(city, transport, breakfast, attraction, lunch, dinner, accommodation):
    return dict(current_city=city, transportation=transport, breakfast=breakfast, attraction=attraction,
                lunch=lunch, dinner=dinner, accommodation=accommodation)


PLAN = [
    day('from Washington to Tampa', 'Flight Number: F100, from Washington to Tampa, Departure Time: 08:00, '
        'Arrival Time: 10:30', '-', 'Zoo, Tampa;', 'Cafe A, Tampa', 'Grill B, Tampa', 'Bay Loft, Tampa'),
    day('Tampa', '-', 'Deli C, Tampa', 'Aquarium, Tampa;Zoo, Tampa;', 'Bistro D, Tampa', 'Subway, Washington',
        'Bay Loft, Tampa'),
    day('from Tampa to Washington', 'Taxi, from Tampa to Washington, duration: 14 hours 10 mins, '
        'distance: 1500 km, cost: 1500', '-', '-', '-', 'Subway, Washington', '-'),
]


class FormatLayerTests(unittest.TestCase):
    def setUp(self):
        self.spec = Spec.from_dict(SPEC)
        self.cats = tp_io.catalogs(REFS)
        self.reqs = tp_io.requirements(SPECIFICATION)
        self.plan = tp_io.cells(PLAN)
        self.states = {(f.cid, dict(f.binding).get('d')): f.state
                       for f in verify(self.spec, self.cats, self.reqs, self.plan)}

    def test_cells(self):
        self.assertEqual(self.reqs['dates'], ['2022-03-25', '2022-03-26', '2022-03-27'])
        self.assertEqual(self.plan['attractions[2]'], ['Aquarium, Tampa', 'Zoo, Tampa'])
        self.assertEqual((self.plan['from[3]'], self.plan['to[3]']), ('Tampa', 'Washington'))
        self.assertTrue(self.plan['transport[1]'].startswith('flight|F100|'))

    def test_transport_grounding_flight_and_road(self):
        self.assertEqual((self.states[('transport', 1)], self.states[('transport', 3)]), ('PASS', 'PASS'))
        self.assertEqual(self.states[('transport_modes', None)], 'PASS')

    def test_list_attractions_grounded_but_repeated(self):
        self.assertEqual(self.states[('activity', 2)], 'PASS')
        self.assertEqual(self.states[('diverse_attractions', None)], 'FAIL')

    def test_city_without_table_is_unknown_not_fail(self):
        # transit day Tampa -> Washington: Washington is allowed but has no restaurant table
        self.assertEqual(self.states[('meal_dinner', 3)], 'UNKNOWN')

    def test_wrong_city_on_a_stay_day_is_fail(self):
        # stay day in Tampa: a Washington restaurant is wrong whatever tables exist
        self.assertEqual(self.states[('meal_dinner', 2)], 'FAIL')

    def test_minimum_stay_and_budget(self):
        self.assertEqual(self.states[('minimum_stay', 1)], 'PASS')  # 2 nights >= 2
        # 200*2 + 1500*1 + 100*1*2 nights + (10+20+15+30)*2 = 2250 <= 3000, Subway unpriced -> UNKNOWN
        self.assertEqual(self.states[('budget', None)], 'UNKNOWN')
        plan = dict(self.plan, **{'accommodation[1]': 'Long Stay, Tampa', 'accommodation[2]': 'Long Stay, Tampa'})
        states = {(f.cid, dict(f.binding).get('d')): f.state for f in verify(self.spec, self.cats, self.reqs, plan)}
        self.assertEqual(states[('minimum_stay', 1)], 'FAIL')

    def test_budget_fail_on_listed_lower_bound(self):
        reqs = dict(self.reqs, budget=2000.0)
        states = {f.cid: f.state for f in verify(self.spec, self.cats, reqs, self.plan) if f.cid == 'budget'}
        self.assertEqual(states['budget'], 'FAIL')

    def test_presence(self):
        self.assertEqual(self.states[('present_meals', 2)], 'PASS')
        self.assertEqual(self.states[('present_accommodation', 2)], 'PASS')
        self.assertNotIn(('present_accommodation', 3), self.states)


if __name__ == '__main__':
    unittest.main()
