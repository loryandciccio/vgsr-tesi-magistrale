"""Repair profile v3.3 on the v4.3 substrate: v3.2 plus a deterministic lodging choice in repair.

Read-only diagnosis of the v3.2 train pilot (2026-11-15, zero calls), 72 regenerated
lodging artifacts on the 22 natural states. The lodging prompt already lists the
eligible rooms with their stay cost, cheapest first (``decomposer_v41.eligible_rooms``),
and says to choose one of them and never answer '-':

* 32 chose the first (cheapest) eligible room;
* 27 answered '-' although the list was not empty (train row 31: 19 of 20), which is
  8 of the 10 final official ``is_not_absent`` failures;
* 13 chose a more expensive eligible room (train row 32: 1,326 instead of 686, with
  every other item already at its minimum).

v3.3 changes one thing: in repair, a ``lodging`` node is not sent to the model. Its
artifact is the first room of the same eligible list, for every night of the node. When
the list is empty the current artifact is kept unchanged. The node stays a repairable
target and a member of the invalidation closure (engine ``core.repair_v33``); it costs
no call. The verifier is unchanged, so the chosen room is checked like any other.

Sibling exclusion (v3.2) and envelope normalization (v3.1) are kept. Feedback,
candidates, screening, ordering, wallet and acceptance are those of v3.0. Budget
failures that need fewer or cheaper meals, and transfers, are not addressed. Only a
train class is provided.
"""
from ...operational_verifier_v2 import PublicReferences
from . import cohort_profile, decomposer_v40, decomposer_v41
from .cohort_profile_v43 import TravelPlannerTaskGraphV43
from .repair_profile_v43 import PHASE_B_ROOT, RepairHooksV30
from .repair_profile_v43_diversity import SiblingExclusion
from .repair_profile_v43_envelope import EnvelopeNormalization

REPAIR_VERSION = 'tp-repair-v3.3-v43-substrate-deterministic-lodging-v1'
LODGING_RULE = ('in repair a lodging node is not sent to the model: its artifact is the first room of '
                'decomposer_v41.eligible_rooms (cheapest stay cost, then name) for every night of the node; '
                'when no room is eligible the current artifact is kept')


def cheapest_lodging(node, inputs, reference_text):
    """The lodging artifact value with the cheapest eligible room, or None when no room is eligible."""
    windows = decomposer_v40._windows(inputs)
    rooms = decomposer_v41.eligible_rooms(PublicReferences(reference_text), windows[0]['destination'], len(windows),
                                          inputs['specification']['party'], inputs['constraints']['constraints'])
    if not rooms:
        return None
    return dict(artifact_id=node.identity, artifact_version=1, status='complete', unknowns=[],
                data=dict(days=[dict(day=w['day'], value=rooms[0]['name']) for w in windows]))


class DeterministicLodging:
    """Mixin placed before the v3.2 and v3.1 mixins, the v3.0 repair hooks and the construction profile."""
    repair_version = REPAIR_VERSION
    lodging_rule = LODGING_RULE

    def repair_deterministic(self, node):
        return node.kind == 'lodging'

    def deterministic(self, node, registry, public):
        if node.kind != 'lodging':
            return super().deterministic(node, registry, public)
        current = registry.current()
        value = cheapest_lodging(node, {p: current[p].value() for p in node.parents}, public['reference_information'])
        return (value if value is not None else current[node.identity].value()), {k: public[k] for k in node.external}


class TravelPlannerRepairV43Lodging(DeterministicLodging, SiblingExclusion, EnvelopeNormalization, RepairHooksV30,
                                    TravelPlannerTaskGraphV43):
    """Repair v3.3 of a consumed train v4.3 construction (development only)."""

    def __init__(self, row_index, condition, campaign='train_lodging'):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.protocol_prefix = self.protocol_prefix.replace('v4.3-', 'v4.3-lodging-', 1)
        self.repair_root_relative = f'{PHASE_B_ROOT}/{campaign}/{tag}/train_{row_index:02}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative


__all__ = ('LODGING_RULE', 'REPAIR_VERSION', 'DeterministicLodging', 'TravelPlannerRepairV43Lodging', 'cheapest_lodging')
