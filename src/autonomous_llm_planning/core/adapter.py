"""Contract between the domain-independent core and one benchmark adapter.

The core owns provenance, ledger, transport, protocol freeze, execution, replay
and accounting. An adapter declares everything that depends on the benchmark:
public inputs, the request interpretation, the node catalogue (schemas, output
caps, prompts, grounding), the topology, the operational verifier, the export
and the repair preparation. The core never reads benchmark fields directly.

A two-phase episode is generic: phase A executes the generative nodes of the
initial graph; phase B executes the graph expanded from one validated A output
(``expansion_input``). Each phase needs its own frozen protocol and authorization.
"""
from pathlib import Path


class DomainAdapter:
    """Abstract adapter. Attributes are data; methods are pure unless stated."""

    # Identity and fixed experimental conditions.
    version: str
    base_commit: str
    dataset_sha256: str
    live_root: Path                 # absolute directory of live phases
    live_root_relative: str         # same, as recorded in the protocol
    protocol_prefix: str            # e.g. 'rq0-v1.3-'
    prompt: str                     # shared system prompt prefix
    caps: dict                      # generative node kind -> output reservation
    model_alias: str = 'qwen'       # key of config.MODELS, used in producer labels
    model_id: str = 'lab-qwen38'
    endpoint: str = 'https://<servizio-modelli>/v1/chat/completions'
    max_input_units_per_node: int = 250000
    auxiliary_deterministic_artifacts: int = 1
    failure_policy: str = 'Stop phase at first blocking error; all attempted nodes consumed; replay only.'
    official_evaluator: str = 'External offline scoring of frozen export; never repair feedback'
    success: str = ('A: validated expansion input; B: assembled structurally valid export. '
                    'Operational FAIL/UNKNOWN retained.')

    # Preparation (offline, deterministic).
    def prepare(self, public=None):
        raise NotImplementedError

    def public_sha256(self, prepared):
        raise NotImplementedError

    # Graph.
    def nodes(self, spec, expansion=None):
        """Initial graph if ``expansion`` is None, else the expanded graph."""
        raise NotImplementedError

    def specification(self, registry):
        raise NotImplementedError

    def expansion_input(self, registry):
        """Value of the validated A output that drives the expansion."""
        raise NotImplementedError

    def check_expansion_parent(self, registry, expected_producer):
        """Raise unless the A output in ``registry`` may seed phase B."""
        raise NotImplementedError

    def protocol_domain_fields(self, spec):
        return {}

    # Node catalogue.
    def schema(self, kind):
        raise NotImplementedError

    def node_instructions(self, node, body):
        raise NotImplementedError

    def validate_output(self, node, response, registry, public):
        raise NotImplementedError

    def deterministic(self, node, registry, public):
        """Return (value, external) for a non-generative node."""
        raise NotImplementedError

    def assert_fresh(self, registry):
        raise NotImplementedError

    # Verification and export (phase B only).
    def finalize(self, registry, public):
        """Return (report, export, files) where files maps file name -> JSON value."""
        raise NotImplementedError

    def verify(self, registry, public):
        raise NotImplementedError

    # Accounting.
    def code_hashes(self):
        raise NotImplementedError
