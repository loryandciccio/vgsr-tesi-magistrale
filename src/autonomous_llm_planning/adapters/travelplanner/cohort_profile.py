"""TravelPlanner adapter, D-fixed cohort profile v2.0 (any single-destination train row).

Same node catalogue, prompt, grounding, topology and operational verifier as the
sealed v1.3 runner (``rq0_v13``, unchanged), so the treatment is identical to the
real ``train:1`` episode. Differences, all outside the model-facing contract:

* preparation for any train row whose query names exactly one destination and is
  compatible with the public closed-loop rule (no explicit other terminal);
* own version label, live root per row and code hashes covering the core;
* export through ``rq0_v14_export.export`` (the B0 evaluation record), with the
  zero-based train row index, as required for a fair comparison with B0.

Requests are identical to v1.3 for the same row: Node contracts keep the v1.3
implementation label, because the catalogue *is* the v1.3 one.
"""
from dataclasses import asdict
import hashlib
from pathlib import Path

from ... import rq0_v13 as v13
from . import verifier_v20
from ...core.adapter import DomainAdapter
from ...core.engine import Engine, detached, structural
from ...direct_plan import reference_tables
from ...instrumented_planning import checksum
from ...rq0_v14_export import export as export_v14
from ...rq0_v7_interpreter import validate_specification
from ...rq0_v9_live import ROOT
from ...task_dag import Registry
from ...travelplanner import TRAIN_SHA256, load_instance

VERSION = 'tp-dfixed-cohort-v2.0-v13-catalogue-v1'
RESULTS_ROOT = ROOT  # repository root for results; data always come from ROOT
COHORT_ROOT = ROOT/'results/rq0/v2_0/cohort'
COHORT_ROOT_RELATIVE = 'results/rq0/v2_0/cohort'
CODE_FILES = ('core/engine.py', 'core/adapter.py', 'core/repair.py', 'adapters/travelplanner/cohort_profile.py',
              'adapters/travelplanner/repair_profile.py', 'adapters/travelplanner/verifier_v20.py',
              'adapters/travelplanner/cohort.py', 'rq0_v14_export.py', 'direct_plan.py', 'rq0_v7_verifier.py',
              'rq0_v7_interpreter.py', 'operational_verifier_v2.py')


def public_inputs(row_index):
    return load_instance(ROOT/'data/travelplanner/train.csv', split='train', row_index=row_index,
                         expected_sha256=TRAIN_SHA256).planner_input()


def eligibility(spec):
    """Reason code if the fixed single-destination topology cannot serve the query, else None."""
    if spec['status'] != 'complete':
        return 'interpretation_incomplete'
    if spec['city_count'] != 1 or len(spec['destinations']) != 1:
        return 'requires_generative_destinations'
    if spec['terminal_destination'] is not None:
        return 'explicit_terminal'
    if spec['benchmark_route_contract']['required_terminal'] != spec['origin']:
        return 'closed_loop_contract'
    return None


class TravelPlannerCohort(DomainAdapter):
    version = VERSION
    base_commit = v13.BASE_COMMIT
    dataset_sha256 = TRAIN_SHA256
    prompt = v13.PROMPT
    caps = v13.CAPS
    success = ('A: complete validated segments; B: assembled structurally valid export. '
               'Operational FAIL/UNKNOWN retained.')

    def __init__(self, row_index):
        if type(row_index) is not int or row_index < 0:
            raise ValueError('row_index')
        self.row_index = row_index
        self.live_root_relative = f'{COHORT_ROOT_RELATIVE}/train_{row_index:02}/construction'
        self.live_root = RESULTS_ROOT/self.live_root_relative
        self.protocol_prefix = f'tp-cohort-v2.0-train{row_index}-'

    # Preparation -----------------------------------------------------------
    def prepare(self, public=None):
        public = public_inputs(self.row_index) if public is None else detached(public)
        if set(public) != {'query', 'reference_information'} or checksum(public) != checksum(public_inputs(self.row_index)):
            raise ValueError('pinned_train_row_inputs_required')
        spec = v13.interpret_benchmark(public['query']); validate_specification(spec)
        reason = eligibility(spec)
        if reason:
            raise ValueError('ineligible_for_fixed_topology:'+reason)
        engine = Engine(self)
        registry = Registry(())
        graph = self.nodes(spec); structural(graph)
        for node in graph:
            if node.kind in self.caps:
                continue
            value, external = self.deterministic(node, registry, public)
            registry = registry.append(engine.artifact(node, value, registry, external))
        tables, issues = reference_tables(public['reference_information'])
        index = dict(version='public-reference-index-v1', source_sha256=checksum(public['reference_information']),
                     tables=tables, issues=issues, usage='deterministic index; original references supplied unchanged')
        return detached(dict(version=VERSION, mode='PREPARE', api_calls=0, base_commit=self.base_commit,
                             dataset_sha256=TRAIN_SHA256, row_index=self.row_index, public=public,
                             ancestors=[asdict(a) for a in registry.history], reference_index=index,
                             code=self.code_hashes(), prompt=self.prompt,
                             contracts={k: v13.dag.schema(k) for k in self.caps}, caps=self.caps,
                             transport=v13.transport.settings()))

    def public_sha256(self, prepared):
        return checksum(prepared['public'])

    # Graph -----------------------------------------------------------------
    def specification(self, registry):
        return registry.current()['specification'].value()

    def expansion_input(self, registry):
        return registry.current()['segments'].value()['data']['days']

    def nodes(self, spec, expansion=None):
        return v13.nodes(spec, expansion)

    def check_expansion_parent(self, registry, expected_producer):
        current = registry.current()
        segment = current['segments']
        if segment.producer != expected_producer:
            raise ValueError('real_segments_required_for_live_B')
        v13.dag.validate(self.nodes(self.specification(registry))[-1], segment.value(), 1,
                         {p: current[p].value() for p in ('specification', 'constraints', 'city_order')})
        if segment.value()['status'] != 'complete' or segment.value()['unknowns']:
            raise ValueError('segments_not_usable')

    def protocol_domain_fields(self, spec):
        return dict(benchmark_route_contract=spec['benchmark_route_contract'], row_index=self.row_index,
                    split='train', export_version='rq0-dag-export-v1.4-b0-evaluation-record-v2')

    # Catalogue (unchanged v1.3) --------------------------------------------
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

    # Verification and export ----------------------------------------------
    def verify(self, registry, public):
        # v1.3 catalogue plus hard local constraints with the public semantics (verifier v2.0).
        report = v13.verify(registry, public)
        return verifier_v20.apply(report, registry.current(), self.specification(registry),
                                  public['reference_information'])

    def export(self, registry, public):
        assembled = v13.dag.assemble(registry)
        if not assembled['structurally_valid']:
            raise ValueError('invalid_final_assembly')
        exported = export_v14(assembled['direct'], days=self.specification(registry)['days'],
                              row_index=self.row_index, query=public['query'],
                              reference_text=public['reference_information'])
        return assembled, exported

    def finalize(self, registry, public):
        report = self.verify(registry, public)
        assembled, exported = self.export(registry, public)
        files = {'candidate_eval.json': exported['candidate'], 'export-v14.json': exported,
                 'direct-plan.json': assembled, 'operational-report.json': report}
        return report, exported['candidate'], files

    def code_hashes(self):
        package = Path(__file__).resolve().parents[2]
        hashes = dict(v13.code_hashes())
        for name in CODE_FILES:
            path = package/name
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        return hashes
