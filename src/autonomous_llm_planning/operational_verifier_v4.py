"""Versioned budget coverage over unchanged v0.2 cost and timing rules.

Listed costs remain a nonnegative lower bound when required itinerary cost
slots are unassigned. This is not an all-in real-world cost estimate.
"""
from dataclasses import dataclass, fields, replace
import re

from .instrumented_planning import checksum
from .operational_verifier import Finding, State
from .operational_verifier_v2 import OperationalContract, Verification as V2Verification, verify as verify_v2

VERSION = 'rq0-operational-v0.4-budget-coverage-v1'
BUDGET_POLICY = 'mandatory-listed-meals-overnights-transfers-v1'
COST_SCOPE = ('Three meals per day, required night-after-day lodging and explicit movements; '
              'public listed-cost conventions only. Taxes, attraction fees and other unlisted costs '
              'remain outside this contract, not asserted free or included in an all-in estimate.')


@dataclass(frozen=True)
class Verification(V2Verification):
    listed_costs: dict | None = None
    mandatory_costs_complete: bool = False
    missing_required_costs: tuple[str, ...] = ()
    budget_policy: str = BUDGET_POLICY
    cost_scope: str = COST_SCOPE
    base_verifier_version: str = ''


def verify(parsed, *, query, reference_text, contract=OperationalContract(), schedule=()):
    base = verify_v2(parsed, query=query, reference_text=reference_text, contract=contract, schedule=schedule)
    missing = []
    if not parsed.valid:
        missing.append('invalid_structure_prevents_required_cost_inventory')
    else:
        for day in parsed.plan:
            n = day['days']
            for field in ('breakfast', 'lunch', 'dinner'):
                if day[field] == '-':
                    missing.append(f'day:{n}/{field}')
            match = re.fullmatch(r'from (.+) to (.+)', day['current_city'])
            origin, destination = (match[1], match[2]) if match else (day['current_city'], day['current_city'])
            if origin != destination and day['transportation'] == '-':
                missing.append(f'day:{n}/transportation')
            if n < len(parsed.plan) or not contract.round_trip or destination != base.query_contract.origin:
                if day['accommodation'] == '-':
                    missing.append(f'day:{n}/accommodation')
    if not base.cost_complete:
        missing.append('listed_components_not_fully_priced_or_query_not_covered')
    complete = not missing
    budget = next((f for f in base.findings if f.check == 'budget'), None)
    findings = []
    for finding in base.findings:
        if finding.check == 'budget':
            state = State.UNKNOWN if finding.state == State.PASS and not complete else finding.state
            findings.append(replace(finding, state=state, evidence=finding.evidence +
                                   f'; mandatory_costs_complete={complete}; missing={missing}; '
                                   'listed lower bound over ceiling remains FAIL; missing costs are not zero'))
        else:
            findings.append(finding)
    findings.append(Finding('budget_cost_coverage', State.PASS if complete else State.UNKNOWN,
                            budget.scope if budget else ('global',),
                            f'Policy={BUDGET_POLICY}; missing_required_costs={missing}; {COST_SCOPE}'))
    payload = {f.name: getattr(base, f.name) for f in fields(base)}
    payload.update(findings=tuple(findings), required=base.required | {'budget_cost_coverage'},
                   version=VERSION, contract_sha256=checksum(dict(base=base.contract_sha256, budget_policy=BUDGET_POLICY)),
                   cost_complete=complete, cost_upper=base.cost_upper if complete else None,
                   listed_costs=dict(lower=base.cost_lower, upper=base.cost_upper,
                                     complete=base.cost_complete, state=budget.state.value if budget else 'UNKNOWN'),
                   mandatory_costs_complete=complete, missing_required_costs=tuple(missing),
                   base_verifier_version=base.version)
    return Verification(**payload)
