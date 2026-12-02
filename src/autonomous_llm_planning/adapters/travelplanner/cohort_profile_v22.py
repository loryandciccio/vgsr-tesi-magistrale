"""TravelPlanner cohort repair profile v2.2: v2.1 repair plus the artifact envelope rule in the repair suffix.

The live v2.1 repair (manifest a9346ee3…2592) stopped 35/36 arms at the first
regenerated day bundle with ``output_identity_version_status``: Qwen wrote
``artifact_version: 2`` for a corrected artifact, while the v1.3 node contract
validates every model output as version 1 (repair versions are tracked by the
registry, not by the model). The v2.0 repair suffix never stated the rule, and
the synthetic ``fixing`` producer copied the previous envelope, so offline
qualification could not see it. Resetting only that field, 32/35 of the real
rejected outputs validate.

v2.2 changes only the repair suffix (one added envelope sentence and the label).
Construction is untouched: ``prepare()``, the construction protocols and the
live construction roots are exactly v2.1's, so the v2.1 phase B states are the
S0 of v2.2 and still replay. Repair arms go to a new root; v2.0/v2.1 files are
not modified and consumed v2.1 repair arms stay replayable.
"""
import hashlib
from pathlib import Path

from . import cohort_profile
from .cohort_profile_v21 import TravelPlannerCohortV21
from .repair_profile import REPAIR_SUFFIX

REPAIR_VERSION = 'tp-dfixed-cohort-v2.2-repair-envelope-v1'
REPAIR_ROOT_RELATIVE = 'results/rq0/v2_2/repair'
ENVELOPE_RULE = (
    "ARTIFACT ENVELOPE: copy artifact_id and artifact_version unchanged from feedback.previous_output "
    "(artifact_version stays 1; repair versions are tracked by the system, never by you).\n")
REPAIR_SUFFIX_V22 = REPAIR_SUFFIX.replace('REPAIR MODE (v2.0).', 'REPAIR MODE (v2.2).', 1)+ENVELOPE_RULE
CODE_FILES = ('adapters/travelplanner/cohort_profile_v22.py', 'adapters/travelplanner/cohort_v22.py')
assert REPAIR_SUFFIX_V22.startswith('REPAIR MODE (v2.2).')


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


class TravelPlannerCohortV22(TravelPlannerCohortV21):
    repair_version = REPAIR_VERSION

    def __init__(self, row_index):
        super().__init__(row_index)  # construction roots, prefix and version stay v2.1
        self.repair_root_relative = f'{REPAIR_ROOT_RELATIVE}/train_{row_index:02}'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative

    def repair_suffix(self, node):
        return REPAIR_SUFFIX_V22
