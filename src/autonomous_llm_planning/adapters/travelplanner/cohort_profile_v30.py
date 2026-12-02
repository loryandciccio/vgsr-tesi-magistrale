"""TravelPlanner cohort profile v3.0: the frozen v2.1 construction and v2.5 repair on validation rows.

The method is the one developed on train and frozen before any validation
outcome: catalogue v1.3 with the v2.1 flight literal, verifier v2.0, repair v2.5
(best state, budget context, lodging/diversity rules, name diagnosis). The only
differences are outside the model-facing method:

* inputs are a pinned validation row (``travelplanner_validation``);
* the ``specification`` artifact is the replayed output of the frozen LLM
  interpreter v3.0 (``interpretation_llm``), not the train-phrased rule parser;
* own version labels, roots and protocol prefix.

Every earlier file is untouched, so consumed train phases stay replayable.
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
from ...travelplanner import load_instance
from ...travelplanner_validation import VALIDATION_SHA256
from . import cohort_profile, interpretation_llm
from .cohort_profile import eligibility
from .cohort_profile_v25 import TravelPlannerCohortV25

VERSION = 'tp-dfixed-cohort-v3.0-validation-llm-spec-v1'
REPAIR_VERSION = 'tp-dfixed-cohort-v3.0-repair-v2.5-method-v1'
COHORT_ROOT_RELATIVE = 'results/rq0/v3_0/cohort'
SPLIT = 'validation'
CODE_FILES = ('adapters/travelplanner/cohort_profile_v30.py', 'adapters/travelplanner/cohort_v30.py',
              'adapters/travelplanner/interpretation_llm.py', 'travelplanner_validation.py')


def public_inputs(row_index):
    return load_instance(cohort_profile.ROOT/'data/travelplanner/validation.csv', split=SPLIT, row_index=row_index,
                         expected_sha256=VALIDATION_SHA256).planner_input()


def interpreted(row_index):
    """(spec, reason, interpretation hashes); reason is None only for an eligible row."""
    loaded = interpretation_llm.load(SPLIT, row_index)
    spec = loaded['spec']
    reason = ('benchmark_policy:'+loaded['policy_error']) if loaded['policy_error'] else eligibility(spec)
    return spec, reason, dict(version=interpretation_llm.VERSION, request_sha256=loaded['request_sha256'],
                              response_sha256=loaded['response_sha256'])


class TravelPlannerCohortV30(TravelPlannerCohortV25):
    version = VERSION
    repair_version = REPAIR_VERSION
    dataset_sha256 = VALIDATION_SHA256

    def __init__(self, row_index):
        super().__init__(row_index)
        base = f'{COHORT_ROOT_RELATIVE}/{SPLIT}_{row_index:03}'
        self.live_root_relative = f'{base}/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.repair_root_relative = f'{base}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative
        self.protocol_prefix = f'tp-cohort-v3.0-{SPLIT}{row_index}-'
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
            raise ValueError('ineligible_for_fixed_topology:'+reason)
        engine = Engine(self); registry = Registry(())
        graph = self.nodes(spec); structural(graph)
        for node in graph:
            if node.kind in self.caps:
                continue
            value, external = self.deterministic(node, registry, public)
            registry = registry.append(engine.artifact(node, value, registry, external))
        tables, issues = reference_tables(public['reference_information'])
        index = dict(version='public-reference-index-v1', source_sha256=checksum(public['reference_information']),
                     tables=tables, issues=issues, usage='deterministic index; original references supplied unchanged')
        prepared = detached(dict(version=VERSION, mode='PREPARE', api_calls=0, base_commit=self.base_commit,
                                 dataset_sha256=VALIDATION_SHA256, split=SPLIT, row_index=self.row_index, public=public,
                                 interpretation=provenance, ancestors=[asdict(a) for a in registry.history],
                                 reference_index=index, code=self.code_hashes(), prompt=self.prompt,
                                 contracts={k: v13.dag.schema(k) for k in self.caps}, caps=self.caps,
                                 transport=v13.transport.settings()))
        self._public = prepared['public']
        return prepared

    def deterministic(self, node, registry, public):
        if node.identity == 'specification':
            return self._interpreted()[0], {p: public[p] for p in node.external}
        return super().deterministic(node, registry, public)

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), split=SPLIT, interpretation=interpretation_llm.VERSION,
                    method='frozen train method: v2.1 construction, v2.5 repair')

    def code_hashes(self):
        package = Path(__file__).resolve().parents[2]
        hashes = dict(super().code_hashes())
        for name in CODE_FILES:
            hashes[name] = hashlib.sha256((package/name).read_bytes()).hexdigest()
        return hashes
