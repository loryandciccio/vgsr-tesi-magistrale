"""TravelPlanner cohort profile v2.1: v2.0 plus the exact public flight literal in transfer prompts.

The live v2.0 construction (14 rows) stopped on 7 rows at a transfer node: Qwen
selected an existing public flight but copied the raw table row, while grounding
and the benchmark parse only ``Flight Number: F…, from A to B, Departure Time:
HH:MM, Arrival Time: HH:MM`` (the format of the official TravelPlanner planner
prompt example and of ``direct_plan.FLIGHT``). The v1.3 transfer scope named the
fields but never the template. v2.1 appends that template to transfer scopes
only; every other prompt, the catalogue, verifier v2.0, repair hooks and export
are unchanged. v2.0 files are not modified, so consumed v2.0 phases stay replayable.
"""
import hashlib
from pathlib import Path

from . import cohort_profile
from .cohort_profile import TravelPlannerCohort
from .repair_profile import TravelPlannerCohortRepair
from ...core.engine import detached

VERSION = 'tp-dfixed-cohort-v2.1-v13-catalogue-flight-literal-v1'
COHORT_ROOT_RELATIVE = 'results/rq0/v2_1/cohort'
FLIGHT_TEMPLATE = (
    "FLIGHT LITERAL FORMAT (public TravelPlanner format): if you choose a flight, value must be EXACTLY "
    "'Flight Number: <Flight Number>, from <OriginCityName> to <DestCityName>, Departure Time: <DepTime>, "
    "Arrival Time: <ArrTime>' with the values copied from ONE row of the supplied flight table, for example "
    "'Flight Number: F0000000, from CityA to CityB, Departure Time: 08:15, Arrival Time: 10:30'. "
    "Never copy the raw table row, its header, price, date or distance into value.\n")
CODE_FILES = ('adapters/travelplanner/cohort_profile_v21.py', 'adapters/travelplanner/cohort_v21.py')


class TravelPlannerCohortV21(TravelPlannerCohortRepair):
    version = VERSION

    def __init__(self, row_index):
        super().__init__(row_index)
        self.live_root_relative = f'{COHORT_ROOT_RELATIVE}/train_{row_index:02}/construction'
        self.live_root = cohort_profile.RESULTS_ROOT/self.live_root_relative
        self.repair_root_relative = f'{COHORT_ROOT_RELATIVE}/train_{row_index:02}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative
        self.protocol_prefix = f'tp-cohort-v2.1-train{row_index}-'

    def prepare(self, public=None):
        prepared = super().prepare(public)
        return detached(dict(prepared, version=VERSION))

    def node_instructions(self, node, body):
        text = super().node_instructions(node, body)
        return text+FLIGHT_TEMPLATE if node.kind == 'transfer' else text

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec),
                    catalogue='v1.3 node catalogue; v2.1 adds the public flight literal template to transfer scopes')

    def code_hashes(self):
        package = Path(__file__).resolve().parents[2]
        hashes = dict(super().code_hashes())
        for name in CODE_FILES:
            hashes[name] = hashlib.sha256((package/name).read_bytes()).hexdigest()
        return hashes


assert issubclass(TravelPlannerCohortV21, TravelPlannerCohort)
