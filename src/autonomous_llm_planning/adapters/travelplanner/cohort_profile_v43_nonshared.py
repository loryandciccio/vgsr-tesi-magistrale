"""Opt-in v4.3 profile for the interpreter's non-shared room constraint."""
import hashlib
from pathlib import Path

from . import cohort_profile
from .cohort_profile_v43 import TravelPlannerTaskGraphV43


class TravelPlannerTaskGraphV43NonShared(TravelPlannerTaskGraphV43):
    """Translate shared/forbid to the catalogue's existing not_shared value."""

    def __init__(self, row_index, condition):
        super().__init__(row_index, condition)
        self.live_root_relative = self.live_root_relative.replace('/v4_3/', '/v4_3_nonshared/')
        self.live_root = cohort_profile.RESULTS_ROOT / self.live_root_relative
        self.protocol_prefix = self.protocol_prefix.replace('v4.3-', 'v4.3-nonshared-', 1)

    def node_instructions(self, node, body):
        if node.kind in ('lodging', 'transfer', 'day_bundle'):
            inputs = body['inputs']
            entry = inputs['constraints']
            value = entry['value']
            constraints = [
                dict(c, value='not_shared', polarity='requested')
                if c['kind'] == 'room' and c['value'] == 'shared' and c.get('polarity') == 'forbid'
                else c
                for c in value['constraints']
            ]
            body = dict(body, inputs=dict(inputs, constraints=dict(
                entry, value=dict(value, constraints=constraints))))
        return super().node_instructions(node, body)

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), room_filter='shared/forbid mapped to not_shared')

    def code_hashes(self):
        path = Path(__file__)
        return dict(super().code_hashes(), **{
            f'adapters/travelplanner/{path.name}': hashlib.sha256(path.read_bytes()).hexdigest()
        })
