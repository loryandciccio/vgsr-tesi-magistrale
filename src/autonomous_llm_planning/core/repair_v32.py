"""Repair engine v3.2: v3.0 plus one adapter hook on the public inputs of a repair request.

``CandidateRepairEngine`` (v3.0) is unchanged. The only difference: when a repair
request is built (``feedback`` is not None), the adapter hook
``repair_public(node, public, feedback)`` may return a reduced copy of the public
inputs for that request. Construction requests, validation, verification, candidates,
ordering, acceptance, wallet and ledger are those of v3.0. Output validation and the
artifact provenance keep using the full public inputs: the reduced copy is a subset
derived deterministically from them and is persisted verbatim in the request.
"""
from .repair_v30 import CandidateRepairEngine

VERSION = 'core-repair-v3.2-candidates-cost-aware-repair-public'


class _RepairRequests:
    """The construction engine, with ``request_for`` routed through the adapter hook in repair mode."""

    def __init__(self, engine, adapter):
        self._engine, self._adapter = engine, adapter

    def __getattr__(self, name):
        return getattr(self._engine, name)

    def request_for(self, node, registry, public, feedback=None, **options):
        if feedback is not None:
            public = self._adapter.repair_public(node, public, feedback)
        return self._engine.request_for(node, registry, public, feedback, **options)


class RepairPublicEngine(CandidateRepairEngine):
    """Adapter hook beyond v3.0: ``repair_public(node, public, feedback)``."""
    version = VERSION

    def __init__(self, adapter, transport=None):
        super().__init__(adapter, transport)
        self.engine = _RepairRequests(self.engine, adapter)


__all__ = ('VERSION', 'RepairPublicEngine')
