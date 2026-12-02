"""TravelPlanner cohort profile v4.0: construction with a task graph, D-fixed or D-auto (LLM Decomposer).

Phase A executes the v1.3 prefix (specification ... segments), a deterministic
``reference_index`` (section names and sizes only) and ``task_graph``:

* ``D-auto``: Qwen generates ``task_graph``; the Structural Validator
  (``decomposer_v40.validate_task_graph``) rejects it with a reason code;
* ``D-fixed``: ``task_graph`` is the predefined v1.3 topology, written
  deterministically in the same format and checked by the same validator.

Phase B executes the expansion of the validated task graph with catalogue v4.0
(same prompts in both conditions), then verifier v2.0 and export v1.4, both
reading only the per-day projections. Specification: the train rule interpreter,
as in the v2.1 train cohort, so the 14 rows are the same. Train only
(development); no repair in this profile.
"""
from dataclasses import asdict
import hashlib
from pathlib import Path

from ... import rq0_v13 as v13
from ...core.engine import Engine, detached, structural
from ...direct_plan import reference_tables
from ...instrumented_planning import checksum
from ...rq0_v4_contracts import strict_json
from ...rq0_v7_interpreter import validate_specification
from ...task_dag import Registry
from . import cohort_profile, decomposer_v40 as dec
from .cohort_profile import TravelPlannerCohort, eligibility

VERSION = 'tp-cohort-v4.0-task-graph-construction-v1'
COHORT_ROOT_RELATIVE = 'results/rq0/v4_0/cohort'
CONDITIONS = ('D-fixed', 'D-auto')
CODE_FILES = ('adapters/travelplanner/decomposer_v40.py', 'adapters/travelplanner/cohort_profile_v40.py',
              'adapters/travelplanner/cohort_v40.py', 'adapters/travelplanner/cohort_profile_v21.py')


class TravelPlannerTaskGraphV40(TravelPlannerCohort):
    version = VERSION
    success = ('A: complete validated segments and task graph; B: assembled structurally valid export. '
               'Operational FAIL/UNKNOWN retained.')

    def __init__(self, row_index, condition):
        if condition not in CONDITIONS:
            raise ValueError('condition')
        super().__init__(row_index)
        self.condition = condition
        self.auto = condition == 'D-auto'
        self.caps = dict(segments=v13.CAPS['segments'], **dec.CAPS_B,
                         **(dict(task_graph=dec.TASK_GRAPH_CAP) if self.auto else {}))
        tag = condition.lower().replace('-', '_')
        self.live_root_relative = f'{COHORT_ROOT_RELATIVE}/{tag}/train_{row_index:02}/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.protocol_prefix = f'tp-cohort-v4.0-{condition}-train{row_index}-'

    # Preparation -----------------------------------------------------------
    def prepare(self, public=None):
        public = cohort_profile.public_inputs(self.row_index) if public is None else detached(public)
        if (set(public) != {'query', 'reference_information'}
                or checksum(public) != checksum(cohort_profile.public_inputs(self.row_index))):
            raise ValueError('pinned_train_row_inputs_required')
        spec = v13.interpret_benchmark(public['query']); validate_specification(spec)
        reason = eligibility(spec)
        if reason:
            raise ValueError('ineligible_single_destination:'+reason)
        engine = Engine(self); registry = Registry(())
        graph = self.nodes(spec); structural(graph)
        for node in graph:
            if node.kind in self.caps:
                break  # deterministic nodes after the first producer run in phase A
            value, external = self.deterministic(node, registry, public)
            registry = registry.append(engine.artifact(node, value, registry, external))
        tables, issues = reference_tables(public['reference_information'])
        index = dict(version='public-reference-index-v1', source_sha256=checksum(public['reference_information']),
                     tables=tables, issues=issues, usage='deterministic index; original references supplied unchanged')
        return detached(dict(version=VERSION, condition=self.condition, mode='PREPARE', api_calls=0,
                             base_commit=self.base_commit, dataset_sha256=self.dataset_sha256, row_index=self.row_index,
                             public=public, ancestors=[asdict(a) for a in registry.history], reference_index=index,
                             code=self.code_hashes(), prompt=self.prompt,
                             contracts={k: dec.schema(k) for k in self.caps}, caps=self.caps,
                             transport=v13.transport.settings()))

    # Graph -----------------------------------------------------------------
    def expansion_input(self, registry):
        current = registry.current()
        return dict(route=current['segments'].value()['data']['days'], task_graph=current['task_graph'].value())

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

    def graph_of(self, registry):
        return self.nodes(self.specification(registry), self.expansion_input(registry))

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), condition=self.condition, catalogue=dec.CATALOGUE,
                    decomposer='LLM (Qwen) task_graph after the route' if self.auto else
                               'predefined v1.3 topology written as a task_graph',
                    decomposer_retry=False, structural_validator='decomposer_v40.validate_task_graph')

    # Catalogue --------------------------------------------------------------
    def schema(self, kind):
        return dec.schema(kind)

    def node_instructions(self, node, body):
        return dec.node_instructions(node, body)

    def validate_output(self, node, response, registry, public):
        if node.kind in ('task_graph', 'budget_allocation'):
            if response['model'] != self.model_id or response['finish_reason'] != 'stop':
                raise ValueError('model_or_incomplete_response')
            count = response['output_tokens']
            if count is not None and count > self.caps[node.kind]:
                raise ValueError('reported_output_reservation_exceeded')
            value = strict_json(response['content'])
            current = registry.current(); spec = current['specification'].value()
            if node.kind == 'budget_allocation':
                return dec.validate_budget(value, spec)
            dec.validate_task_graph(value, spec, current['segments'].value()['data']['days'])
            return value
        return getattr(self, 'validate_entity_output', v13.validate_output)(node, response, registry, public)

    def deterministic(self, node, registry, public):
        current = registry.current()
        inputs = {p: current[p].value() for p in node.parents}
        external = {p: public[p] for p in node.external}
        if node.kind == 'reference_index':
            return dec.reference_index(public['reference_information']), external
        if node.kind == 'task_graph':
            value = dec.fixed_task_graph(inputs['segments']['data']['days'])
            dec.validate_task_graph(value, inputs['specification'], inputs['segments']['data']['days'])
            return value, external
        if node.kind in ('meals_projection', 'activities_projection'):
            return dec.day_projection(node, inputs), external
        return v13.deterministic(node, registry, public)

    # Verification -----------------------------------------------------------
    def verify(self, registry, public):
        """Verifier v2.0 unchanged; symptom producers recomputed on the executed task graph."""
        report = super().verify(registry, public)
        graph = self.graph_of(registry); by_id = {n.identity: n for n in graph}
        for finding in report['findings']:
            finding['symptom_producers'] = sorted({o for i in finding['scope'] if i in by_id
                                                   for o in [dec.owner(i, graph, self.caps)] if o})
        report['producer_attribution'] = 'decomposer_v40.owner on the executed task graph'
        return report

    def code_hashes(self):
        package = Path(__file__).resolve().parents[2]
        hashes = dict(super().code_hashes())
        for name in CODE_FILES:
            hashes[name] = hashlib.sha256((package/name).read_bytes()).hexdigest()
        return hashes
