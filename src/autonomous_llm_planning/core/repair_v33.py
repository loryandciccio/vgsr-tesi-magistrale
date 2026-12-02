"""Repair engine v3.3: v3.2 plus producers that the adapter resolves deterministically in repair.

``CandidateRepairEngine`` (v3.0) and ``RepairPublicEngine`` (v3.2) are unchanged. The
only difference: a generative producer for which the adapter hook
``repair_deterministic(node)`` is true is regenerated in repair by
``adapter.deterministic(node, registry, public)`` instead of a model call. It stays a
repairable target and a member of the invalidation closure; it adds no call to the
candidate cost C(I) and no request is dispatched for it. The S0 construction, its
verification, feedback, candidates, screening, ordering, acceptance, wallet and ledger
are those of v3.0.

The registry forbids an identity to change producer, so the new artifact keeps the
producer label of the identity's first version. It is recognisable as resolved without
the model: its record has no request and no response, and its provenance has no
``request``, ``response`` or ``invocation`` source.
"""
from dataclasses import replace

from .repair_v32 import RepairPublicEngine

VERSION = 'core-repair-v3.3-candidates-cost-aware-deterministic-repair-producers'


class _DeterministicRepairs:
    """The request engine of v3.2, with ``is_generative`` false for producers resolved without the model."""

    def __init__(self, engine, adapter):
        self._engine, self._adapter = engine, adapter

    def __getattr__(self, name):
        return getattr(self._engine, name)

    def is_generative(self, node):
        return self._engine.is_generative(node) and not self._adapter.repair_deterministic(node)

    def artifact(self, node, value, registry, external, **options):
        artifact = self._engine.artifact(node, value, registry, external, **options)
        if options.get('request') is None and self._adapter.repair_deterministic(node):
            first = next(a for a in registry.history if a.identity == node.identity)
            artifact = replace(artifact, producer=first.producer)
        return artifact


class DeterministicProducerEngine(RepairPublicEngine):
    """Adapter hook beyond v3.2: ``repair_deterministic(node)``."""
    version = VERSION

    def __init__(self, adapter, transport=None):
        super().__init__(adapter, transport)
        self.engine = _DeterministicRepairs(self.engine, adapter)

    def repairable(self, graph):
        return {n.identity for n in graph
                if (self.engine.is_generative(n) or self.a.repair_deterministic(n)) and self.a.repairable(n)}


__all__ = ('VERSION', 'DeterministicProducerEngine')
