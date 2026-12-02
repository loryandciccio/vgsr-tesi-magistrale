"""Additional public-query checks for the frozen v3.0 extraction format."""

from datetime import date
import re

from ... import rq0_v11_dag as dag
from ...instrumented_planning import canonical
from ...rq0_v4_contracts import strict_json
from ...rq0_v7_interpreter import interpret, validate_specification
from . import interpretation_llm as v30

VERSION = 'tp-query-llm-v3.1-checked-evidence-v1'
NON_SHARED = re.compile(r'\b(?:non[- ]shared|not[- ]shared|no shared)\s+rooms?\b', re.I)


def build_spec(query, content):
    """Cross-check supported wording without using evaluation metadata."""
    spec = v30.build_spec(query, content)
    rules = interpret(query)

    # Recover an omitted length or a matching JSON integer from evidenced dates.
    # A conflicting scalar stays invalid and the rule parse checks explicit text.
    if spec['days'] is None and spec['dates']:
        start, end = map(date.fromisoformat, spec['dates'])
        days = (end - start).days + 1
        if 1 <= days <= 30:
            value = strict_json(content)
            days_field = value.get('days')
            missing = days_field is None or isinstance(days_field, dict) and days_field.get('value') is None
            matching_scalar = type(days_field) is int and days_field == days
            if missing or matching_scalar:
                value['days'] = dict(value=days, evidence=None)
                spec = v30.build_spec(query, canonical(value))

    issues = spec['unknowns']
    # Check the roles of cited cities using the independently recognized
    # departure and destination phrases, even if the rule parse is partial.
    if (rules['origin'] and rules['origin'] in spec['destinations'] and
            spec['origin'] in rules['destinations']):
        issues.append(dict(kind='reversed_route_roles', origin=spec['origin'],
                           destinations=spec['destinations']))
    for key in ('days', 'party'):
        if rules[key] is not None and spec[key] is not None and rules[key] != spec[key]:
            issues.append(dict(kind=f'query_{key}_conflict', expected=rules[key], extracted=spec[key]))
    if any(item['kind'] == 'inconsistent_dates_and_duration' for item in rules['unknowns']):
        if not any(item['kind'] == 'inconsistent_dates_and_duration' for item in issues):
            issues.append(dict(kind='inconsistent_dates_and_duration'))

    non_shared = NON_SHARED.search(query)
    if non_shared and not any(r['kind'] == 'room' and r['value'] == 'shared' and r['polarity'] == 'forbid'
                              for r in spec['requirements']):
        issues.append(dict(kind='missing_or_inverted_non_shared_room', text=non_shared[0],
                           start=non_shared.start(), end=non_shared.end()))
    spec['version'] = VERSION
    if issues:
        spec['status'] = 'unknown'
    validate_specification(spec)
    return spec


def benchmark_spec(query, content):
    spec = build_spec(query, content)
    try:
        return dag.with_benchmark_policy(spec), None
    except ValueError as error:
        return spec, str(error)
