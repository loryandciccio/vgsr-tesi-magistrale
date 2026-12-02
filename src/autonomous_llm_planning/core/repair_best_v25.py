"""Best-state repair (v2.4) plus an adapter-provided diagnosis of invalid outputs (v2.5).

Identical to ``core.repair_best`` except that, after a round discarded for an
invalid output, ``previous_attempt`` for the producer whose output was invalid
also carries ``name_diagnosis = adapter.invalid_diagnosis(identity)`` when the
adapter implements it and returns a value. The diagnosis must be deterministic
and derived from the rejected output and public data only (it is recomputed on
replay). Acceptance, wallet and every other rule are unchanged.
"""
from .repair_best import ACCEPTANCE, BestStateRepairEngine

VERSION = 'core-repair-v2.5-best-state-diagnosed'
ACCEPTANCE_V25 = dict(ACCEPTANCE, diagnosis='previous_attempt.name_diagnosis from adapter.invalid_diagnosis for the invalid producer')


class DiagnosedBestStateRepairEngine(BestStateRepairEngine):
    version = VERSION

    def build_protocol(self, prepared, s0, arm, *, qualification=False, max_rounds=2):
        protocol = super().build_protocol(prepared, s0, arm, qualification=qualification, max_rounds=max_rounds)
        return dict(protocol, version=VERSION, acceptance=ACCEPTANCE_V25)

    def _previous_attempt(self, node, last):
        attempt = super()._previous_attempt(node, last)
        if (attempt is not None and last['reason'] == 'invalid_output' and last['identity'] == node.identity
                and hasattr(self.a, 'invalid_diagnosis')):
            diagnosis = self.a.invalid_diagnosis(node.identity)
            if diagnosis is not None:
                attempt = dict(attempt, name_diagnosis=diagnosis)
        return attempt
