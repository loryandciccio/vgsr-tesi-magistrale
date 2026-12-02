"""TravelPlanner adapter, D-fixed profile identical to the sealed RQ0 v1.3 runner.

Every domain decision is delegated unchanged to ``rq0_v13`` (catalogue, prompt,
grounding, topology, verifier, export, repair preparation), so the core engine
running this profile rebuilds the same protocols, requests, artifacts, reports
and exports as v1.3 and replays the sealed live v1.3 phases. Historical modules
are not modified; new profiles are added as separate adapters.
"""
from ... import rq0_v13 as v13
from ...core.adapter import DomainAdapter
from ...direct_plan import parse_direct_v2, submission_record
from ...travelplanner import TRAIN_SHA256
from ...rq0_v9_live import INPUT_SHA256


class TravelPlannerV13(DomainAdapter):
    version = v13.VERSION
    base_commit = v13.BASE_COMMIT
    dataset_sha256 = TRAIN_SHA256
    live_root = v13.LIVE_ROOT
    live_root_relative = 'results/rq0/v1_3/live'
    protocol_prefix = 'rq0-v1.3-'
    prompt = v13.PROMPT
    caps = v13.CAPS
    success = ('A: complete validated segments; B: assembled structurally valid export. '
               'Operational FAIL/UNKNOWN retained.')

    def prepare(self, public=None):
        return v13.prepare(public)

    def public_sha256(self, prepared):
        return INPUT_SHA256

    def specification(self, registry):
        return registry.current()['specification'].value()

    def expansion_input(self, registry):
        return registry.current()['segments'].value()['data']['days']

    def nodes(self, spec, expansion=None):
        return v13.nodes(spec, expansion)

    def check_expansion_parent(self, registry, expected_producer):
        segment = registry.current()['segments']
        if segment.producer != expected_producer:
            raise ValueError('real_segments_required_for_live_B')
        current = registry.current()
        v13.dag.validate(self.nodes(self.specification(registry))[-1], segment.value(), 1,
                         {p: current[p].value() for p in ('specification', 'constraints', 'city_order')})
        if segment.value()['status'] != 'complete' or segment.value()['unknowns']:
            raise ValueError('segments_not_usable')

    def protocol_domain_fields(self, spec):
        return dict(benchmark_route_contract=spec['benchmark_route_contract'])

    def schema(self, kind):
        return v13.dag.schema(kind)

    def node_instructions(self, node, body):
        return v13.node_instructions(node, body)

    def validate_output(self, node, response, registry, public):
        return v13.validate_output(node, response, registry, public)

    def deterministic(self, node, registry, public):
        return v13.deterministic(node, registry, public)

    def assert_fresh(self, registry):
        v13.dag.assert_fresh(registry)

    def verify(self, registry, public):
        return v13.verify(registry, public)

    def finalize(self, registry, public):
        report = self.verify(registry, public)
        assembled = v13.dag.assemble(registry)
        if not assembled['structurally_valid']:
            raise ValueError('invalid_final_assembly')
        parsed = parse_direct_v2(assembled['direct'], expected_days=self.specification(registry)['days'])
        export = submission_record(parsed, row_index=1, query=public['query'])
        files = {'candidate_eval.json': export, 'direct-plan.json': assembled, 'operational-report.json': report,
                 'repair-preparation.json': v13.repair_branches(registry, report)}
        return report, export, files

    def code_hashes(self):
        return v13.code_hashes()
