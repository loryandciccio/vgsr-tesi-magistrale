"""Explicit observational policy; unknown remote limits remain unknown.

This is a separate versioned protocol, not a lab attestation or the strict v0.9
admission policy. Construction and validation never authorize or contact Qwen.
"""
from .instrumented_planning import canonical
from .rq0_v4_contracts import strict_json
from . import rq0_v9_live as live

PROTOCOL_ID = 'rq0-qwen-compact-v0.9.1-observational-one-post'
EVIDENCE_PATH = 'protocols/rq0_qwen_compact_v0_9_1_b0_evidence.json'
EVIDENCE_SHA256 = 'b1093f04cdbe0fb1ee039c1b5108ef58aaec4cb7a12b9fbaa1cb319d5c82e743'


def build(prepared):
    """Freeze a reviewable pilot without claiming that missing limits are known."""
    protocol = live.execution_template(prepared)
    evidence_bytes = (live.ROOT/EVIDENCE_PATH).read_bytes()
    if live.sha(evidence_bytes) != EVIDENCE_SHA256:
        raise ValueError('historical_evidence_drift')
    evidence = strict_json(evidence_bytes)
    if (evidence['endpoint'] != prepared['config']['endpoint']
            or evidence['requested_model'] != 'lab-qwen38'
            or evidence['returned_model'] != 'lab-qwen38'
            or evidence['instance'] != dict(benchmark='TravelPlanner', split='train', row_index=1)):
        raise ValueError('historical_evidence_scope_mismatch')
    protocol.update(version='rq0-qwen-compact-v0.9.1-observational-pilot-v1', protocol_id=PROTOCOL_ID,
                    status='FROZEN_AWAITING_AUTHORIZATION_AND_UNVERIFIED_LIMITS_ACCEPTANCE',
                    requires_accept_unverified_limits=True,
                    historical_evidence=dict(path=EVIDENCE_PATH, sha256=EVIDENCE_SHA256),
                    admission=dict(policy='observational_one_post_with_explicit_unknown_limits',
                        strict_limit_gate_replaced_for_this_protocol_only=True,
                        verified_input_limit=None, verified_output_limit=None, verified_context_limit=None,
                        exact_prompt_tokens=None, verified_counting_policy=None,
                        input_heuristic=prepared['input_estimate'],
                        heuristic_used_as_token_count_or_bound=False,
                        context_admissibility='NOT_ESTABLISHED',
                        current_endpoint_capabilities='NOT_RECONFIRMED',
                        output_tokens_requested=1024, remote_output_cap_enforcement='NOT_VERIFIED',
                        hidden_reasoning_accounting='UNKNOWN',
                        failure_policy='Stop after the first attempt, including rejection, truncation or timeout; no retry.',
                        scope='One technical observation only; no campaign, repair or scientific efficacy comparison.'),
                    owner_authorization=None)
    return protocol


def validate(prepared, protocol):
    if canonical(protocol) != canonical(build(prepared)):
        raise ValueError('observational_pilot_protocol_drift')


def is_pilot(protocol):
    return type(protocol) is dict and protocol.get('protocol_id') == PROTOCOL_ID
