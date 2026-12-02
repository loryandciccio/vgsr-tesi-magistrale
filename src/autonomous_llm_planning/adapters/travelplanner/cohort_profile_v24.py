"""TravelPlanner cohort repair profile v2.4: v2.3 plus best-state acceptance and two prompt-level fixes.

Live v2.3 (manifest 48a6ae5d…9b7c) produced the first full official pass (row 4,
R0 and R1) and made ``valid_cost`` pass 11/16 times, but round 2 had a net
negative effect, from two observed mechanisms:

1. lodging answered '-' (10 regressions of ``present_accommodation``) when the
   cheapest eligible room exceeded ``available_for_this_artifact`` (rows 3, 18,
   34): the model used '-' to save money despite the rule;
2. under budget pressure, day bundles reused the cheapest restaurants of the
   days already fixed in ``sibling_context`` (rows 16, 18: the same three
   restaurants on every day).

v2.4 keeps S0 (live v2.1 construction), arms, selectors, verifier, budget
context and construction prompts, and changes:

* the engine: ``core.repair_best`` (accept a round only if it does not worsen
  the operational score, start from and deliver the best state, an invalid
  output discards the round instead of ending the episode, and the next round
  sees ``previous_attempt``);
* lodging ``budget_context.eligible_accommodations`` rows gain
  ``within_available``; the suffix says '-' is never allowed when that list is
  non-empty (the overrun is recovered on meals and transport);
* in context arms only (the sibling-context ablation is preserved),
  ``sibling_context.names_used_on_other_days`` lists the restaurants and
  attractions already fixed, and the suffix says saving money never justifies
  reusing them.

v2.0-v2.3 files are not modified; consumed phases stay replayable.
"""
import hashlib
from decimal import Decimal
from pathlib import Path

from . import cohort_profile
from .cohort_profile_v23 import REPAIR_SUFFIX_V23, TravelPlannerCohortV23

REPAIR_VERSION = 'tp-dfixed-cohort-v2.4-repair-best-state-v1'
REPAIR_ROOT_RELATIVE = 'results/rq0/v2_4/repair'
V24_RULES = (
    "LODGING: if feedback.budget_context.eligible_accommodations is non-empty, never answer '-' for a night: choose "
    "the cheapest listed room with within_available=true that satisfies the query's room type and house rules, or, "
    "if none is within_available, the cheapest listed room that satisfies them (the overrun is recovered on meals "
    "and transport).\n"
    "DIVERSITY BEFORE BUDGET: every name in feedback.sibling_context.names_used_on_other_days is already taken; "
    "never reuse it, not even to save money. Choose other public options, the cheapest ones if the budget is short.\n"
    "PREVIOUS ATTEMPT: if feedback.previous_attempt is present, that attempt was discarded; do not repeat it, and "
    "fix validator_reason or worsened_findings when listed.\n")
REPAIR_SUFFIX_V24 = REPAIR_SUFFIX_V23.replace('REPAIR MODE (v2.3).', 'REPAIR MODE (v2.4).', 1)+V24_RULES
CODE_FILES = ('core/repair_best.py', 'adapters/travelplanner/cohort_profile_v24.py', 'adapters/travelplanner/cohort_v24.py')
assert REPAIR_SUFFIX_V24.startswith('REPAIR MODE (v2.4).')


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def used_names(payload):
    restaurants, attractions = set(), set()
    for day in (payload or {}).values():
        for meals in day['meals']:
            restaurants |= {meals[f] for f in ('breakfast', 'lunch', 'dinner') if meals.get(f) not in (None, '-')}
        for activity in day['activities']:
            attractions |= {x.strip() for x in str(activity.get('value') or '').split(';') if x.strip() not in ('', '-')}
    return dict(restaurants=sorted(restaurants), attractions=sorted(attractions))


class TravelPlannerCohortV24(TravelPlannerCohortV23):
    repair_version = REPAIR_VERSION

    def __init__(self, row_index):
        super().__init__(row_index)  # construction roots, prefix and version stay v2.1
        self.repair_root_relative = f'{REPAIR_ROOT_RELATIVE}/train_{row_index:02}'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative

    feedback_rule = (TravelPlannerCohortV23.feedback_rule+' Eligible rooms carry within_available; context arms add '
                     'names_used_on_other_days to sibling_context; after a rejected or discarded round the engine '
                     'adds previous_attempt.')

    def feedback_for(self, node, report, registry, graph, round_):
        feedback = super().feedback_for(node, report, registry, graph, round_)
        context = feedback.get('budget_context')
        if context and 'eligible_accommodations' in context:
            available = Decimal(context['available_for_this_artifact'])
            rooms = [dict(r, within_available=Decimal(r['stay_cost']) <= available)
                     for r in context['eligible_accommodations']]
            feedback = dict(feedback, budget_context=dict(context, eligible_accommodations=rooms))
        return feedback

    def context_for(self, node, registry, graph, pending):
        identities, payload = super().context_for(node, registry, graph, pending)
        if payload is None:
            return identities, None
        return identities, dict(payload, names_used_on_other_days=used_names(payload))

    def repair_suffix(self, node):
        return REPAIR_SUFFIX_V24
