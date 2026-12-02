"""Opt-in v4.3 profile for offline qualification of the checked interpretation."""

from dataclasses import asdict
import hashlib
from pathlib import Path

from ... import rq0_v13 as v13
from ...core.engine import Engine, detached, structural
from ...direct_plan import reference_tables
from ...instrumented_planning import checksum
from ...rq0_v7_interpreter import validate_specification
from ...rq0_v4_contracts import strict_json
from ...task_dag import Registry
from . import cohort_profile, decomposer_v40, interpretation_llm, interpretation_llm_v31
from .cohort_profile_v30 import interpreted
from .cohort_profile_v43_validation import TravelPlannerTaskGraphV43Validation
from .repair_profile_v43 import RepairHooksV30
from .repair_profile_v43_diversity import SiblingExclusion
from .repair_profile_v43_envelope import EnvelopeNormalization
from .repair_profile_v43_lodging import DeterministicLodging, cheapest_lodging

VERSION = 'tp-cohort-v4.3-checked-interpretation-v1'


def room_filter_constraints(constraints):
    """Translate the negative room constraint for the catalogue only."""
    return [dict(c, value='not_shared', polarity='requested')
            if c['kind'] == 'room' and c['value'] == 'shared' and c.get('polarity') == 'forbid'
            else c for c in constraints]


class TravelPlannerTaskGraphV43Checked(TravelPlannerTaskGraphV43Validation):
    """Reinterpret sealed validation responses with the new public-query checks."""

    version = VERSION

    def __init__(self, row_index, condition):
        super().__init__(row_index, condition)
        self.live_root_relative = self.live_root_relative.replace('/v4_3_validation/', '/v4_3_checked/')
        self.live_root = cohort_profile.RESULTS_ROOT / self.live_root_relative
        self.protocol_prefix = f'tp-v4.3-checked-{condition}-validation{row_index:03}-'

    def _interpreted(self):
        if self._interpretation is None:
            _, _, provenance = interpreted(self.row_index)
            query = interpretation_llm.public_query('validation', self.row_index)
            directory = interpretation_llm.directory_for('validation', self.row_index)
            response = strict_json((directory / 'response.json').read_text())
            if checksum(response) != provenance['response_sha256']:
                raise ValueError('interpretation_response_drift')
            spec, reason = interpretation_llm_v31.benchmark_spec(query, response['content'])
            self._interpretation = (spec, reason or cohort_profile.eligibility(spec),
                                    dict(provenance, version=interpretation_llm_v31.VERSION))
        return self._interpretation

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), interpretation=interpretation_llm_v31.VERSION,
                    method='v4.3 with semantic cross-checks and non-shared room filtering')

    def node_instructions(self, node, body):
        if node.kind in ('lodging', 'transfer', 'day_bundle'):
            inputs = body['inputs']
            entry = inputs['constraints']
            value = entry['value']
            constraints = room_filter_constraints(value['constraints'])
            body = dict(body, inputs=dict(inputs, constraints=dict(entry, value=dict(value, constraints=constraints))))
        return super().node_instructions(node, body)

    def code_hashes(self):
        package = Path(__file__).resolve().parent
        hashes = super().code_hashes()
        for name in ('interpretation_llm_v31.py', Path(__file__).name):
            hashes[f'adapters/travelplanner/{name}'] = hashlib.sha256((package / name).read_bytes()).hexdigest()
        return hashes


class TravelPlannerCheckedTestProfile(DeterministicLodging, SiblingExclusion, EnvelopeNormalization, RepairHooksV30,
                                      TravelPlannerTaskGraphV43Checked):
    """Bind construction and repair to one indexed test row and its sealed extraction."""

    version = 'tp-v4.3-checked-test-repair-v1'
    repair_version = 'tp-repair-v3.3-checked-room-catalogue-v1'

    def __init__(self, instance, condition, request, response):
        if instance.split != 'test' or instance.days != 3:
            raise ValueError('three_day_test_instance_required')
        if request != interpretation_llm.request_for(instance.query, self.model_alias):
            raise ValueError('interpretation_request_drift')
        if response['model'] != self.model_id or response['finish_reason'] != 'stop':
            raise ValueError('invalid_interpretation_response')
        super().__init__(instance.row_index, condition)
        self.dataset_sha256 = instance.source_sha256
        self.public = instance.planner_input()
        spec, reason = interpretation_llm_v31.benchmark_spec(instance.query, response['content'])
        reason = reason or cohort_profile.eligibility(spec)
        if spec['days'] != instance.days:
            reason = reason or 'interpretation_duration_conflicts_with_cohort'
        provenance = dict(version=interpretation_llm_v31.VERSION, request_sha256=checksum(request),
                          response_sha256=checksum(response))
        self._interpretation = (spec, reason, provenance)
        tag = condition.lower().replace('-', '_')
        root = f'results/rq0/v4_3_checked_test/{tag}/test_{self.row_index:04}'
        self.live_root_relative = root+'/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.repair_root_relative = root+'/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative
        self.protocol_prefix = f'tp-v4.3-checked-{condition}-test{self.row_index:04}-'

    def prepare(self, public=None):
        if public is not None and public != self.public:
            raise ValueError('bound_test_row_inputs_required')
        spec, reason, provenance = self._interpreted()
        validate_specification(spec)
        if reason:
            raise ValueError('ineligible_single_destination:'+reason)
        public = self.public
        engine = Engine(self)
        registry = Registry(())
        graph = self.nodes(spec)
        structural(graph)
        for node in graph:
            if engine.is_generative(node):
                break
            value, external = self.deterministic(node, registry, public)
            registry = registry.append(engine.artifact(node, value, registry, external))
        tables, issues = reference_tables(public['reference_information'])
        index = dict(version='public-reference-index-v1', source_sha256=checksum(public['reference_information']),
                     tables=tables, issues=issues, usage='deterministic index; original references supplied unchanged')
        return detached(dict(version=self.version, condition=self.condition, mode='PREPARE', api_calls=0,
                             base_commit=self.base_commit, dataset_sha256=self.dataset_sha256, split='test',
                             row_index=self.row_index, public=public, interpretation=provenance,
                             ancestors=[asdict(x) for x in registry.history], reference_index=index,
                             code=self.code_hashes(), prompt=self.prompt,
                             contracts={k: decomposer_v40.schema(k) for k in self.caps},
                             caps=self.caps, transport=v13.transport.settings()))

    def construction_verify(self, registry, public):
        return self.verify(registry, public)

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), split='test')

    def deterministic(self, node, registry, public):
        if node.kind != 'lodging':
            return super().deterministic(node, registry, public)
        current = registry.current()
        inputs = {p: current[p].value() for p in node.parents}
        constraints = inputs['constraints']
        inputs['constraints'] = dict(constraints, constraints=room_filter_constraints(constraints['constraints']))
        value = cheapest_lodging(node, inputs, public['reference_information'])
        return (value if value is not None else current[node.identity].value()), {k: public[k] for k in node.external}

    def code_hashes(self):
        root = Path(__file__).resolve().parents[2]
        hashes = super().code_hashes()
        for name in ('core/repair_v30.py', 'core/repair_v32.py', 'core/repair_v33.py',
                     'adapters/travelplanner/repair_profile_v43.py',
                     'adapters/travelplanner/repair_profile_v43_diversity.py',
                     'adapters/travelplanner/repair_profile_v43_envelope.py',
                     'adapters/travelplanner/repair_profile_v43_lodging.py',
                     'adapters/travelplanner/verifier_v21.py'):
            hashes[name] = hashlib.sha256((root/name).read_bytes()).hexdigest()
        return hashes
