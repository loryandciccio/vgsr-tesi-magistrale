"""TravelPlanner cohort profile v4.3 ablation on validation: dependency structure x deterministic node context.

A pure ablation of the frozen v4.3 method (commit 3e9b043), with nothing added. Two
new conditions:

* ``D-fixed-nc``: the D-fixed topology (independent days, linked legs);
* ``D-chain-nc``: the D-chain topology (each bundle reads the previous day).

They have the same nodes, parents, inputs, caps, validators and verifier as D-fixed
and D-chain. The only difference is that the producers do not receive the context
that v4.1-v4.3 compute deterministically from the public tables: candidate lists,
used names, uncovered cuisines, eligible rooms, leg options and mode families,
implicit budgets, meals budget, copy rule. Each producer gets the v4.0 catalogue
instruction for its node (``decomposer_v40.node_instructions``). Transfers also get
the static public rule ``decomposer_v43.MODE_RULE``, which is fixed text with no
computed values, so that both arms state the same benchmark rules.

The visible ancestor outputs stay in the request body in both arms: what is removed
is the derived context, not the dependency edges. Inputs, the replayed v3.0
interpretation and the eligible rows are those of the v4.3 validation cohort.
"""
import hashlib
from pathlib import Path

from . import cohort_profile, decomposer_v40, decomposer_v43
from .cohort_profile_v43_validation import CODE_FILES as CODE_FILES_V43_VALIDATION, SPLIT, TravelPlannerTaskGraphV43Validation

VERSION = 'tp-cohort-v4.3-ablation-no-deterministic-context-v1'
COHORT_ROOT_RELATIVE = 'results/rq0/v4_3_ablation/cohort'
BASE = {'D-fixed-nc': 'D-fixed', 'D-chain-nc': 'D-chain'}
CONDITIONS = tuple(BASE)
ABLATION = ('producers receive decomposer_v40.node_instructions (+ static MODE_RULE on transfers) instead of the '
            'v4.3 instructions; no candidate lists, used names, eligible rooms, leg options, mode families, implicit '
            'or meals budgets, copy rule; topology, inputs, caps, validators and verifier unchanged')
CODE_FILES = CODE_FILES_V43_VALIDATION+('adapters/travelplanner/cohort_profile_v43_ablation.py',
                                        'adapters/travelplanner/cohort_v43_ablation.py')


def node_instructions(node, body):
    """The v4.0 instruction of the node, plus the static public mode rule for transfers."""
    text = decomposer_v40.node_instructions(node, body)
    return text+decomposer_v43.MODE_RULE if node.kind == 'transfer' else text


class TravelPlannerTaskGraphV43Ablation(TravelPlannerTaskGraphV43Validation):
    """Same as the v4.3 validation profile of the base condition; only the producer instructions differ."""
    version = VERSION

    def __init__(self, row_index, condition):
        if condition not in BASE:
            raise ValueError('condition')
        super().__init__(row_index, BASE[condition])  # self.condition stays the base topology for inherited logic
        self.label = condition
        tag = condition.lower().replace('-', '_')
        self.live_root_relative = f'{COHORT_ROOT_RELATIVE}/{tag}/{SPLIT}_{row_index:03}/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.protocol_prefix = f'tp-cohort-v4.3-ablation-{condition}-{SPLIT}{row_index}-'

    def prepare(self, public=None):
        return dict(super().prepare(public), version=VERSION, condition=self.label, topology=self.condition,
                    ablation=ABLATION)

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), condition=self.label, topology=self.condition,
                    ablation=ABLATION)

    def node_instructions(self, node, body):
        if node.kind in ('segments', 'task_graph'):
            return super().node_instructions(node, body)  # phase A unchanged (deterministic task graph anyway)
        return node_instructions(node, body)

    def code_hashes(self):
        package = Path(__file__).resolve().parents[2]
        hashes = dict(super().code_hashes())
        for name in CODE_FILES:
            hashes[name] = hashlib.sha256((package/name).read_bytes()).hexdigest()
        return hashes


__all__ = ('ABLATION', 'BASE', 'CONDITIONS', 'COHORT_ROOT_RELATIVE', 'VERSION', 'TravelPlannerTaskGraphV43Ablation')
