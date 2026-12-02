"""TravelPlanner cohort profile v4.3: catalogue v4.3, conditions D-fixed, D-chain, D-auto.

As v4.2, with the v4.3 Structural Validator (transport may read another leg) and
fixed topologies whose legs are linked; every place where the v4.0 profile used
the v4.0 validator is overridden here. Train only (development).
"""
import hashlib
from pathlib import Path

from ... import rq0_v13 as v13
from ...rq0_v4_contracts import strict_json
from . import cohort_profile, decomposer_v43 as dec
from .cohort_profile_v42 import CODE_FILES as CODE_FILES_V42, CONDITIONS, TravelPlannerTaskGraphV42

VERSION = 'tp-cohort-v4.3-task-graph-construction-v1'
COHORT_ROOT_RELATIVE = 'results/rq0/v4_3/cohort'
CODE_FILES = CODE_FILES_V42+('adapters/travelplanner/decomposer_v43.py', 'adapters/travelplanner/cohort_profile_v43.py',
                             'adapters/travelplanner/cohort_v43.py')


class TravelPlannerTaskGraphV43(TravelPlannerTaskGraphV42):
    version = VERSION

    def __init__(self, row_index, condition):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.live_root_relative = f'{COHORT_ROOT_RELATIVE}/{tag}/train_{row_index:02}/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.protocol_prefix = f'tp-cohort-v4.3-{condition}-train{row_index}-'

    def prepare(self, public=None):
        return dict(super().prepare(public), version=VERSION)

    def nodes(self, spec, expansion=None):
        prefix = dec.initial_nodes(spec, decomposer_execution='qwen' if self.auto else 'deterministic')
        if expansion is None:
            return prefix
        return dec.expanded_nodes(prefix, spec, expansion['route'], expansion['task_graph'])

    def check_expansion_parent(self, registry, expected_producer):
        current = registry.current()
        if current['segments'].producer != expected_producer:
            raise ValueError('real_segments_required_for_live_B')
        expected_graph = expected_producer if self.auto else self.version+':deterministic'
        if current['task_graph'].producer != expected_graph:
            raise ValueError('task_graph_producer_mismatch')
        segment = current['segments'].value()
        if segment['status'] != 'complete' or segment['unknowns']:
            raise ValueError('segments_not_usable')
        spec = self.specification(registry)
        v13.dag.validate(v13.nodes(spec)[-1], segment, 1,
                         {p: current[p].value() for p in ('specification', 'constraints', 'city_order')})
        dec.validate_task_graph(current['task_graph'].value(), spec, segment['data']['days'])

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), catalogue=dec.CATALOGUE,
                    structural_validator='decomposer_v43.validate_task_graph (v4.0 + transport <- transport)',
                    fixed_topologies='v4.2 fixed/chain with each leg reading the previous leg',
                    cost_context='mode families, implicit ceilings without budget node, meals budget per bundle')

    def node_instructions(self, node, body):
        return dec.node_instructions(node, body)

    def validate_output(self, node, response, registry, public):
        if node.kind != 'task_graph':
            return super().validate_output(node, response, registry, public)
        if response['model'] != self.model_id or response['finish_reason'] != 'stop':
            raise ValueError('model_or_incomplete_response')
        count = response['output_tokens']
        if count is not None and count > self.caps[node.kind]:
            raise ValueError('reported_output_reservation_exceeded')
        value = strict_json(response['content'])
        current = registry.current()
        dec.validate_task_graph(value, current['specification'].value(), current['segments'].value()['data']['days'])
        return value

    def deterministic(self, node, registry, public):
        if node.kind == 'task_graph':
            inputs = {p: registry.current()[p].value() for p in node.parents}
            route = inputs['segments']['data']['days']
            value = (dec.chained_task_graph if self.condition == 'D-chain' else dec.fixed_task_graph)(route)
            dec.validate_task_graph(value, inputs['specification'], route)
            return value, {p: public[p] for p in node.external}
        return super().deterministic(node, registry, public)

    def verify(self, registry, public):
        report = super().verify(registry, public)
        report['producer_attribution'] = 'decomposer_v40.owner on the executed v4.3 task graph'
        return report

    def code_hashes(self):
        package = Path(__file__).resolve().parents[2]
        hashes = dict(super().code_hashes())
        for name in CODE_FILES:
            hashes[name] = hashlib.sha256((package/name).read_bytes()).hexdigest()
        return hashes


__all__ = ('CONDITIONS', 'COHORT_ROOT_RELATIVE', 'VERSION', 'TravelPlannerTaskGraphV43')
