"""TravelPlanner cohort profile v4.1: v4.0 construction (D-fixed vs D-auto) with catalogue v4.1.

Same phase A, task-graph format, Structural Validator, grounding, verifier v2.0
and export v1.4 as v4.0. Phase B uses catalogue v4.1 (``decomposer_v41``):
transitive visibility among chained day bundles, deterministic candidate lists
(names already used, ambiguous and non-Latin names removed; uncovered requested
cuisines) and eligible lodging rooms. The fixes are shared by both conditions;
only who decides the task graph differs. Train only (development).
"""
from . import cohort_profile, decomposer_v41 as dec
from .cohort_profile_v40 import CODE_FILES as CODE_FILES_V40, TravelPlannerTaskGraphV40

VERSION = 'tp-cohort-v4.1-task-graph-construction-v1'
COHORT_ROOT_RELATIVE = 'results/rq0/v4_1/cohort'
CONDITIONS = ('D-fixed', 'D-auto')
CODE_FILES = CODE_FILES_V40+('adapters/travelplanner/decomposer_v41.py', 'adapters/travelplanner/cohort_profile_v41.py',
                             'adapters/travelplanner/cohort_v41.py', 'adapters/travelplanner/cohort_profile_v23.py')


class TravelPlannerTaskGraphV41(TravelPlannerTaskGraphV40):
    version = VERSION

    def __init__(self, row_index, condition):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.live_root_relative = f'{COHORT_ROOT_RELATIVE}/{tag}/train_{row_index:02}/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.protocol_prefix = f'tp-cohort-v4.1-{condition}-train{row_index}-'

    def prepare(self, public=None):
        return dict(super().prepare(public), version=VERSION)

    def nodes(self, spec, expansion=None):
        prefix = dec.initial_nodes(spec, decomposer_execution='qwen' if self.auto else 'deterministic')
        if expansion is None:
            return prefix
        return dec.expanded_nodes(prefix, spec, expansion['route'], expansion['task_graph'])

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), catalogue=dec.CATALOGUE,
                    bundle_visibility='transitive closure of declared day_bundle ancestors',
                    producer_context='deterministic candidate names, used names, uncovered cuisines, eligible rooms')

    def node_instructions(self, node, body):
        return dec.node_instructions(node, body)

    def verify(self, registry, public):
        report = super().verify(registry, public)
        report['producer_attribution'] = 'decomposer_v40.owner on the executed v4.1 task graph'
        return report

    def code_hashes(self):
        from pathlib import Path
        import hashlib
        package = Path(__file__).resolve().parents[2]
        hashes = dict(super().code_hashes())
        for name in CODE_FILES:
            hashes[name] = hashlib.sha256((package/name).read_bytes()).hexdigest()
        return hashes
