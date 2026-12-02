"""TravelPlanner cohort profile v4.3 on validation: the frozen v4.3 method, held out.

The method is catalogue v4.3 and cohort profile v4.3 exactly as developed and run on
train (commit 3e9b043; train manifest f11e8ca7...), frozen before any v4.x
validation outcome. Three conditions: D-fixed, D-chain, D-auto. The only
differences are outside the model-facing method, as in the v3.0 validation cohort:

* inputs are a pinned validation row (``cohort_profile_v30.public_inputs``);
* the ``specification`` artifact is the replayed output of the frozen LLM
  interpreter v3.0 (``interpretation_llm``, 0 new calls), not the train rule parser;
* own version labels, roots and protocol prefix.

Every earlier file is untouched, so consumed phases stay replayable.
"""
from dataclasses import asdict
import hashlib
from pathlib import Path

from ... import rq0_v13 as v13
from ...core.engine import Engine, detached, structural
from ...direct_plan import reference_tables
from ...instrumented_planning import checksum
from ...rq0_v7_interpreter import validate_specification
from ...task_dag import Registry
from ...travelplanner_validation import VALIDATION_SHA256
from . import cohort_profile, decomposer_v40, interpretation_llm
from .cohort_profile_v30 import interpreted, public_inputs
from .cohort_profile_v43 import CODE_FILES as CODE_FILES_V43, CONDITIONS, TravelPlannerTaskGraphV43

VERSION = 'tp-cohort-v4.3-validation-frozen-method-v1'
COHORT_ROOT_RELATIVE = 'results/rq0/v4_3_validation/cohort'
SPLIT = 'validation'
CODE_FILES = CODE_FILES_V43+('adapters/travelplanner/cohort_profile_v43_validation.py',
                             'adapters/travelplanner/cohort_v43_validation.py',
                             'adapters/travelplanner/cohort_profile_v30.py', 'adapters/travelplanner/interpretation_llm.py',
                             'travelplanner_validation.py')


class TravelPlannerTaskGraphV43Validation(TravelPlannerTaskGraphV43):
    version = VERSION
    dataset_sha256 = VALIDATION_SHA256

    def __init__(self, row_index, condition):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.live_root_relative = f'{COHORT_ROOT_RELATIVE}/{tag}/{SPLIT}_{row_index:03}/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.protocol_prefix = f'tp-cohort-v4.3-validation-{condition}-{SPLIT}{row_index}-'
        self._interpretation = None

    def _interpreted(self):
        if self._interpretation is None:
            self._interpretation = interpreted(self.row_index)
        return self._interpretation

    def prepare(self, public=None):
        public = public_inputs(self.row_index) if public is None else detached(public)
        if set(public) != {'query', 'reference_information'} or checksum(public) != checksum(public_inputs(self.row_index)):
            raise ValueError('pinned_validation_row_inputs_required')
        spec, reason, provenance = self._interpreted()
        validate_specification(spec)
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
                             base_commit=self.base_commit, dataset_sha256=VALIDATION_SHA256, split=SPLIT,
                             row_index=self.row_index, public=public, interpretation=provenance,
                             ancestors=[asdict(a) for a in registry.history], reference_index=index,
                             code=self.code_hashes(), prompt=self.prompt,
                             contracts={k: decomposer_v40.schema(k) for k in self.caps}, caps=self.caps,
                             transport=v13.transport.settings()))

    def deterministic(self, node, registry, public):
        if node.identity == 'specification':
            return self._interpreted()[0], {p: public[p] for p in node.external}
        return super().deterministic(node, registry, public)

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), split=SPLIT, interpretation=interpretation_llm.VERSION,
                    method='frozen train method v4.3 (catalogue tp-catalogue-v4.3-task-graph-v1)')

    def code_hashes(self):
        package = Path(__file__).resolve().parents[2]
        hashes = dict(super().code_hashes())
        for name in CODE_FILES:
            hashes[name] = hashlib.sha256((package/name).read_bytes()).hexdigest()
        return hashes


__all__ = ('CONDITIONS', 'COHORT_ROOT_RELATIVE', 'VERSION', 'SPLIT', 'TravelPlannerTaskGraphV43Validation')
