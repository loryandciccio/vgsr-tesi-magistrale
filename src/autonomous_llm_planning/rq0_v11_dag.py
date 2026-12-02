"""TravelPlanner closed-loop contract shim over preserved compact DAG v0.8.

The query interpreter retains user-explicit return intent. The public benchmark
requires the *plan* to form a closed loop, even when the query leaves return
unspecified. This shim supplies an effective terminal only at DAG validation,
not as fabricated evidence of user intent.
"""
from copy import deepcopy

from . import rq0_v8_dag as baseline
from .rq0_v8_dag import (VERSION as BASELINE_VERSION, GEN, envelope, schema,
                         layout, topology, outputs, owner, invalidation,
                         assert_fresh, assemble)

BENCHMARK_POLICY = "travelplanner_closed_loop"
BENCHMARK_UPSTREAM_COMMIT = "e52c87f4ac348a3410c46dc3553c519db5ec5e23"
BENCHMARK_FUNCTION_SHA256 = "13cfda27b03d3c638a3a597a8a5f9cbb21ab49fe482745f13db435c9b0c88a6d"
BENCHMARK_RULE = "evaluation/commonsense_constraint.py:is_reasonable_visiting_city"
VERSION = "rq0-v1.1-benchmark-closed-loop-contract-v1"


def with_benchmark_policy(spec):
    """Attach a sourced domain rule without modifying parsed user evidence."""
    spec = deepcopy(spec)
    if "benchmark_route_contract" in spec:
        raise ValueError("benchmark_policy_already_applied")
    origin = spec.get("origin")
    explicit = spec.get("terminal_destination")
    if not origin or not spec.get("days"):
        raise ValueError("benchmark_policy_requires_complete_route_spec")
    if explicit is not None and explicit != origin:
        # Contradictory user intent is not silently overwritten.
        raise ValueError("explicit_terminal_conflicts_with_benchmark_closed_loop")
    if spec.get("city_count") and spec["city_count"] >= spec["days"]:
        raise ValueError("insufficient_days_for_benchmark_closed_loop")
    spec["benchmark_route_contract"] = dict(
        name=BENCHMARK_POLICY,
        required_terminal=origin,
        provenance_kind="PUBLIC_BENCHMARK_RULE_NOT_USER_QUERY",
        source=BENCHMARK_RULE,
        upstream_commit=BENCHMARK_UPSTREAM_COMMIT,
        source_sha256=BENCHMARK_FUNCTION_SHA256,
        user_return_policy=spec.get("return_policy"),
        user_explicit_terminal=explicit,
    )
    return spec


def effective_spec(spec):
    """Derived validation view only; the registry keeps the literal user parse."""
    rule = spec.get("benchmark_route_contract")
    if (not isinstance(rule, dict) or rule.get("name") != BENCHMARK_POLICY
            or rule.get("required_terminal") != spec.get("origin")
            or rule.get("provenance_kind") != "PUBLIC_BENCHMARK_RULE_NOT_USER_QUERY"
            or rule.get("source") != BENCHMARK_RULE
            or rule.get("upstream_commit") != BENCHMARK_UPSTREAM_COMMIT
            or rule.get("source_sha256") != BENCHMARK_FUNCTION_SHA256
            or rule.get("user_return_policy") != spec.get("return_policy")
            or rule.get("user_explicit_terminal") != spec.get("terminal_destination")):
        raise ValueError("benchmark_policy_provenance_or_contract_drift")
    if spec.get("terminal_destination") not in (None, spec["origin"]):
        raise ValueError("explicit_terminal_conflicts_with_benchmark_closed_loop")
    effective = dict(spec)
    effective["terminal_destination"] = spec["origin"]
    return effective


def validate_route(route, spec, cities):
    return baseline.validate_route(route, effective_spec(spec), cities)


def validate(node, value, version, inputs):
    if node.kind == "segments":
        enriched = dict(inputs)
        enriched["specification"] = effective_spec(inputs["specification"])
        return baseline.validate(node, value, version, enriched)
    return baseline.validate(node, value, version, inputs)


def produce(node, version, inputs, external, feedback=None):
    if node.kind == "segments":
        enriched = dict(inputs)
        enriched["specification"] = effective_spec(inputs["specification"])
        return baseline.produce(node, version, enriched, external, feedback)
    return baseline.produce(node, version, inputs, external, feedback)
