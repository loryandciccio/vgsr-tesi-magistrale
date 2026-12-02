"""Repair profile v3.1 on the v4.3 substrate: v3.0 plus a deterministic artifact-version envelope.

Audit of phase B (2026-11-15, read-only replay of consumed episodes, zero calls):
``repair_profile_v43.RepairHooksV30`` inherits the v2.0 repair suffix, which lacks the
v2.2 envelope sentence. Qwen then wrote ``artifact_version`` 2..7 in regenerated
artifacts, while the node contract validates every model output as version 1 (repair
versions are tracked by the registry, never by the model):

* validation test: 640 of 641 node failures were ``output_identity_version_status``;
  with only ``artifact_version`` reset to 1, 640 of 640 pass the unchanged validator;
* train pilot: 333 discarded rounds, same reason;
* a round is discarded when any of its outputs is rejected, so the loss grows with the
  closure size (cost 6: 228 of 285 rounds discarded; cost 1: 49 of 110).

v3.1 changes one thing: before the unchanged validator runs, an integer
``artifact_version`` other than 1 in a parseable JSON object is replaced by 1. The
field carries no decision of the model. Nothing else is normalized: a wrong
``artifact_id``, an inconsistent ``status``/``unknowns`` pair, a schema violation or an
ungrounded name is rejected exactly as in v3.0. Prompts, repair suffix, feedback,
candidates, screening, ordering, verifier and wallet are those of v3.0, so the model
requests are byte-identical to v3.0 for the same state.

The persisted response stays the model's verbatim output; the normalization is
re-derived from it on replay. v3.0 files are not modified and consumed episodes stay
replayable with the v3.0 profile. Only a train class is provided: the three-day
validation rows are consumed. A live campaign needs its own frozen manifest, ledger
and authorization.
"""
import json

from ...rq0_v4_contracts import strict_json
from . import cohort_profile
from .cohort_profile_v43 import TravelPlannerTaskGraphV43
from .repair_profile_v43 import PHASE_B_ROOT, RepairHooksV30

REPAIR_VERSION = 'tp-repair-v3.1-v43-substrate-envelope-v1'
ENVELOPE_RULE = ('artifact_version of a model output is set to 1 before validation when it is another integer; '
                 'every other envelope, schema and grounding check is unchanged')


def normalized_response(response):
    """``response`` with ``artifact_version`` forced to 1, or the same object when nothing applies."""
    try:
        value = strict_json(response['content'])
    except (ValueError, TypeError, KeyError):
        return response
    if not isinstance(value, dict) or type(value.get('artifact_version')) is not int or value['artifact_version'] == 1:
        return response
    return dict(response, content=json.dumps(dict(value, artifact_version=1), ensure_ascii=False))


class EnvelopeNormalization:
    """Mixin placed before the v3.0 repair hooks and the construction profile."""
    repair_version = REPAIR_VERSION
    envelope_rule = ENVELOPE_RULE

    def validate_output(self, node, response, registry, public):
        return super().validate_output(node, normalized_response(response), registry, public)


class TravelPlannerRepairV43Envelope(EnvelopeNormalization, RepairHooksV30, TravelPlannerTaskGraphV43):
    """Repair v3.1 of a consumed train v4.3 construction (development only)."""

    def __init__(self, row_index, condition, campaign='train_envelope'):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.protocol_prefix = self.protocol_prefix.replace('v4.3-', 'v4.3-envelope-', 1)
        self.repair_root_relative = f'{PHASE_B_ROOT}/{campaign}/{tag}/train_{row_index:02}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative


__all__ = ('ENVELOPE_RULE', 'REPAIR_VERSION', 'EnvelopeNormalization', 'TravelPlannerRepairV43Envelope',
           'normalized_response')
