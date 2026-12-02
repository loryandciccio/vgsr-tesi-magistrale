"""TravelPlanner repair hooks for ``core.repair`` (v2.0), on the v1.3 catalogue.

* Feedback for a regenerated producer: its previous output plus every certifiable
  finding (mandatory FAIL, or UNKNOWN outside the by-construction set) that lists
  it among ``symptom_producers``. Source: the operational verifier of the current
  state only; the official evaluator is never consulted.
* By-construction UNKNOWN, declared before any repair outcome is observed:
  ``timing:*`` (no public opening hours/durations), ``budget_cost_coverage`` (no
  all-in bound) and ``budget`` when not FAIL (only a listed lower bound exists).
* Sibling context, only for day bundles and only in context arms: meals and
  activities of the other days that are already final in the current round.
* Invalidation: the v0.8 closure with invocation co-outputs.

The node prompts of construction are unchanged; repair adds one fixed suffix.
"""
from ... import rq0_v13 as v13
from ...core.repair import symptoms
from ...rq0_v9_live import ROOT
from . import cohort_profile
from .cohort_profile import COHORT_ROOT_RELATIVE, TravelPlannerCohort
from .v13_profile import TravelPlannerV13

REPAIR_SUFFIX = (
    "REPAIR MODE (v2.0). You are repairing ONE existing DAG artifact. "
    "feedback.previous_output is the artifact produced before for this node; "
    "feedback.findings lists what an independent operational verifier reported for it: "
    "FAIL means an observed violation, UNKNOWN means missing evidence. Produce a corrected "
    "artifact for the SAME node and scope that resolves every listed finding without "
    "introducing new violations, and still obeys every NODE SCOPE rule above. Whole-trip "
    "rules named in findings (for example repeated restaurants or attractions across days, "
    "accommodation required on every night except the last, budget) apply to the whole plan. "
    "If feedback.sibling_context is present, it lists selections already fixed in other "
    "artifacts of this plan: treat them as taken. Keep values that no finding implicates. "
    "Never invent names, prices or routes; use '-' with status='unknown' only if no public "
    "option satisfies the rules.\n")


class RepairHooks:
    unknown_by_construction_declaration = dict(
        prefixes=['timing:'], ids=['budget_cost_coverage', 'budget'],
        budget_note='budget counts as by-construction UNKNOWN only when not FAIL (listed lower bound only)',
        reason='No public opening hours/durations and no all-in cost bound in the reference information.')
    feedback_rule = ('Previous output of the producer plus every mandatory FAIL, and every mandatory UNKNOWN '
                     'outside unknown_by_construction, whose symptom_producers include the producer; '
                     'id, state, scope and evidence copied verbatim from the operational report.')

    def unknown_by_construction(self, finding_id):
        return finding_id.startswith('timing:') or finding_id in ('budget_cost_coverage', 'budget')

    def invalidation(self, registry, targets, graph):
        return v13.dag.invalidation(registry, targets, graph)

    def feedback_for(self, node, report, registry, graph, round_):
        current = registry.current()
        findings = [dict(id=f['id'], state=f['state'], scope=f['scope'], evidence=f['evidence'])
                    for f in symptoms(report, self.unknown_by_construction) if node.identity in f['symptom_producers']]
        return dict(mode='REPAIR', round=round_, source='operational_verifier', official_evaluator_used=False,
                    previous_output=current[node.identity].value() if node.identity in current else None,
                    findings=findings)

    def context_for(self, node, registry, graph, pending):
        if node.kind != 'day_bundle':
            return (), None
        day = node.identity.split(':')[1]
        current = registry.current()
        identities, payload = [], {}
        for other in sorted(n.identity.split(':')[1] for n in graph if n.kind == 'day_bundle'):
            if other == day:
                continue
            pair = (f'meals:{other}', f'activities:{other}')
            if any(i in pending or i not in current for i in pair):
                continue
            identities.extend(pair)
            payload[f'day_{int(other)}'] = dict(meals=current[pair[0]].value()['data']['days'],
                                                activities=current[pair[1]].value()['data']['days'])
        return tuple(identities), (payload or None)

    def repair_suffix(self, node):
        return REPAIR_SUFFIX


class TravelPlannerCohortRepair(RepairHooks, TravelPlannerCohort):
    def __init__(self, row_index):
        super().__init__(row_index)
        self.repair_root_relative = f'{COHORT_ROOT_RELATIVE}/train_{row_index:02}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative


class TravelPlannerV13Repair(RepairHooks, TravelPlannerV13):
    """Repair of the sealed real v1.3 train:1 state with the v1.3 producer labels."""
    repair_root_relative = 'results/rq0/v2_0/train1_v13_s0/repair'
    repair_root = ROOT/repair_root_relative
