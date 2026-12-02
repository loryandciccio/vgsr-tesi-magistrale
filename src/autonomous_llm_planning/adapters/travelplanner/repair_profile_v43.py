"""TravelPlanner hooks for ``core.repair_v30`` on the v4.3 substrate (phase B).

* **Verifier**: v2.0 (the construction verifier, used only to check the sealed S0)
  followed by v2.1 (``verifier_v21``). All repair decisions use v2.1. The official
  evaluator is never consulted.
* **Unknown by construction** (declared before any repair outcome): ``timing:*``
  (no public opening hours or durations) and ``budget_cost_coverage`` (no all-in
  bound). ``budget`` is certifiable under v2.1 and therefore blocking.
* **Repairable producers**: every generative producer except ``segments`` and
  ``task_graph``. The route and the task graph stay fixed, so topology never
  changes; R0 is the replanning of every content producer of the fixed graph.
* **Candidate support** of a finding: the owners of its scope (``symptom_producers``)
  plus every generative ancestor of its scope in the executed graph.
* **Screening**: deterministic, public tables only, zero calls. A candidate is
  excluded for a finding only when even its best case cannot resolve that finding
  with the rest of the plan held fixed:
  - ``budget`` FAIL: lower bound of the total, with every cost-bearing producer in
    Inv(I) at its public minimum. Transfer: cheapest admissible leg. Lodging:
    cheapest room of the city, without filters. Bundle: three cheapest meals per
    stay day, 0 on travel days. Excluded iff the bound > budget.
  - ``diverse_restaurants`` / ``diverse_attractions``: excluded iff, after removing
    every day whose bundle is in Inv(I), some name still occurs on two or more days.
  - every other finding: never excluded.
* Invalidation: the v0.8 fixpoint with the v4.x co-outputs (multi-day bundles). Feedback, sibling context and
  repair suffix are those of v2.0/v2.5 (``repair_profile.RepairHooks``).
"""
from decimal import Decimal
import math

from ...operational_verifier_v2 import PublicReferences
from ...rq0_v7_dag import numeric
from . import cohort_profile, decomposer_v40, decomposer_v42, verifier_v21
from .cohort_profile_v43 import TravelPlannerTaskGraphV43
from .cohort_profile_v43_validation import TravelPlannerTaskGraphV43Validation
from .repair_profile import RepairHooks

REPAIR_VERSION = 'tp-repair-v3.0-v43-substrate-v1'
PHASE_B_ROOT = 'results/rq0/phase_b'
NOT_REPAIRABLE = ('segments', 'task_graph')


class RepairHooksV30(RepairHooks):
    repair_version = REPAIR_VERSION
    unknown_by_construction_declaration = dict(
        prefixes=['timing:'], ids=['budget_cost_coverage'],
        reason='No public opening hours/durations and no all-in cost bound; budget is certifiable under verifier v2.1.')

    def unknown_by_construction(self, finding_id):
        return finding_id.startswith('timing:') or finding_id == 'budget_cost_coverage'

    # Verification ----------------------------------------------------------------
    def construction_verify(self, registry, public):
        return super().verify(registry, public)

    def verify(self, registry, public):
        graph = self.graph_of(registry)
        return verifier_v21.apply(super().verify(registry, public), registry.current(), self.specification(registry),
                                  public['reference_information'],
                                  owner=lambda i: decomposer_v40.owner(i, graph, self.caps))

    # Invalidation ----------------------------------------------------------------
    def invalidation(self, registry, targets, graph):
        """The v0.8 closure (registry closure plus invocation co-outputs) with the v4.x co-outputs.

        ``rq0_v8_dag.outputs`` does not know multi-day bundles such as ``bundle:02+03`` (D-auto);
        ``decomposer_v40.outputs`` does. Same fixpoint as ``rq0_v8_dag.invalidation``.
        """
        changed = set(targets)
        while True:
            expanded = set(registry.invalidate(changed).identities)
            for n in graph:
                if n.kind in self.caps and expanded.intersection(decomposer_v40.outputs(n)):
                    expanded.update(decomposer_v40.outputs(n))
            if expanded == changed:
                return frozenset(expanded)
            changed = expanded

    # Candidates ------------------------------------------------------------------
    def repairable(self, node):
        return node.kind not in NOT_REPAIRABLE

    def candidate_support(self, finding, registry, graph):
        by_id = {n.identity: n for n in graph}
        frontier, seen, support = set(finding['scope']), set(), set(finding['symptom_producers'])
        while frontier:
            seen |= frontier
            support |= {i for i in frontier if i in by_id and by_id[i].kind in self.caps}
            frontier = {p for i in frontier if i in by_id for p in by_id[i].parents}-seen
        return sorted(support)

    # Screening -------------------------------------------------------------------
    def screen(self, finding, targets, invalid, registry, public):
        family = finding['id'].split(':')[0]
        if family == 'budget' and finding['state'] == 'FAIL':
            return self.budget_lower_bound(finding, invalid, registry, public) <= Decimal(finding['evidence']['ceiling'])
        if family in ('diverse_restaurants', 'diverse_attractions'):
            freed = {int(i.split(':')[1]) for i in invalid if i.startswith(('meals:', 'activities:'))}
            repeated = finding['evidence'].get('repeated', {}) if isinstance(finding['evidence'], dict) else {}
            return all(len(set(days)-freed) <= 1 for days in repeated.values())
        return True

    def budget_lower_bound(self, finding, invalid, registry, public):
        current = registry.current(); spec = self.specification(registry); party = spec['party'] or 1
        graph = self.graph_of(registry)
        refs = PublicReferences(public['reference_information'])
        constraints = current['constraints'].value()['constraints']
        route = {d['day']: d for d in current['segments'].value()['data']['days']}
        free = {n.identity for n in graph if n.identity in invalid and n.kind in self.caps}
        total = Decimal(0); charged = set()
        for item in finding['evidence']['items']:
            day, kind = item['day'], item['kind']
            artifact = f'transport:{day:02}' if kind == 'transport' else f'stay:{day:02}' if kind == 'stay' else f'meals:{day:02}'
            producer = decomposer_v40.owner(artifact, graph, self.caps)
            if producer not in free:
                total += Decimal(item['cost'])
                continue
            if (producer, day, kind) in charged:
                continue
            charged.add((producer, day, kind))
            if kind == 'transport':
                total += decomposer_v42.leg_minimum(refs, route[day], party, constraints) or Decimal(0)
            elif kind == 'stay':
                total += self._cheapest_night(refs, route[day]['destination'], party)
            elif route[day]['origin'] == route[day]['destination']:
                total += self._cheapest_meal(refs, route[day]['destination'], party)  # one stay-day meal slot
        return total

    @staticmethod
    def _cheapest_night(refs, city, party):
        prices = [numeric(r['price'])*math.ceil(party/numeric(r['maximum occupancy']))
                  for r in refs.tables.get('Accommodations in '+city, [])
                  if numeric(r.get('price')) is not None and numeric(r.get('maximum occupancy'))]
        return min(prices) if prices else Decimal(0)

    @staticmethod
    def _cheapest_meal(refs, city, party):
        costs = [numeric(r['Average Cost']) for r in refs.tables.get('Restaurants in '+city, [])
                 if numeric(r.get('Average Cost')) is not None]
        return min(costs)*party if costs else Decimal(0)


class TravelPlannerRepairV43(RepairHooksV30, TravelPlannerTaskGraphV43):
    """Repair of a consumed train v4.3 construction (phase B development)."""

    def __init__(self, row_index, condition, campaign='train_pilot'):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.repair_root_relative = f'{PHASE_B_ROOT}/{campaign}/{tag}/train_{row_index:02}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative


class TravelPlannerRepairV43Validation(RepairHooksV30, TravelPlannerTaskGraphV43Validation):
    """Repair of a consumed validation v4.3 construction (phase B held-out test)."""

    def __init__(self, row_index, condition, campaign='validation_test'):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.repair_root_relative = f'{PHASE_B_ROOT}/{campaign}/{tag}/validation_{row_index:03}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative


__all__ = ('REPAIR_VERSION', 'RepairHooksV30', 'TravelPlannerRepairV43', 'TravelPlannerRepairV43Validation')
