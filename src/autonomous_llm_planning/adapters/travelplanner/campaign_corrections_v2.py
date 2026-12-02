"""Opt-in post-test development profile; qualify on train or synthetic inputs.

The consumed v1 test campaign is the diagnostic source, not a new held-out
qualification set. Assumptions, verifier changes and repair policy are explicit.
"""
from decimal import Decimal
import hashlib
import math
import re

from ... import rq0_v13
from ...core.repair_best import score
from ...instrumented_planning import canonical, checksum
from ...operational_verifier_v2 import PublicReferences, State, clock, transport
from ...rq0_v4_contracts import strict_json
from ...rq0_v7_dag import numeric
from ...rq0_v7_interpreter import interpret, validate_specification
from ...rq0_v7_metrics import coverage
from . import cohort_profile, interpretation_llm_v31
from .repair_profile_v43_envelope import normalized_response

VERSION = 'tp-campaign-corrections-v2'
POLICY = dict(
    interpretation='query-evidenced scalar normalization; explicit default of one traveler only without group cues',
    terminal='preserve user endpoint and declare incompatibility with the benchmark closed loop',
    transport='exact public flight identity is groundable despite unresolved local-clock rollover; timing remains UNKNOWN',
    occupancy='inferred identical-room multiplicity ceil(party/capacity), matching the public cost convention',
    acceptance='strict lexicographic improvement in FAIL, blocking UNKNOWN, budget excess in USD',
    stagnation='retire an unchanged invalidation closure until a strict improvement; shared by selective arms',
    scientific_scope='post-test development; a repeat on consumed queries is a descriptive rerun')
GROUP_CUES = re.compile(r'\b(?:we|us|our|group|people|persons|travelers|travellers|friends|family|couple|pair)\b', re.I)


def build_spec(query, content):
    """Normalize supported scalar fields only when an independent query parse agrees."""
    try:
        raw = strict_json(content)
    except ValueError:
        return interpretation_llm_v31.build_spec(query, content)
    if not isinstance(raw, dict):
        return interpretation_llm_v31.build_spec(query, content)
    rules = interpret(query)
    corrections = []
    fields = {'party': 'party', 'budget': 'budget_usd', 'days': 'days', 'city_count': 'city_count'}
    for name, source in fields.items():
        item = raw.get(name)
        value = item.get('value') if isinstance(item, dict) else item
        evidence = rules.get('evidence', {}).get(name, [])
        matches = value is not None and not isinstance(value, bool) and str(value) == str(rules.get(source))
        if matches and evidence and (not isinstance(item, dict) or not item.get('evidence')):
            raw[name] = dict(value=value, evidence=evidence[0]['text'])
            corrections.append(dict(field=name, rule='independent_query_evidence', evidence=evidence[0]['text']))
    spec = interpretation_llm_v31.build_spec(query, canonical(raw))
    party_item = raw.get('party')
    party_value = party_item.get('value') if isinstance(party_item, dict) else party_item
    if (spec['party'] is None and party_value in (None, 1) and not isinstance(party_value, bool)
            and rules['party'] is None and not GROUP_CUES.search(query)):
        spec['party'] = 1
        spec['unknowns'] = [issue for issue in spec['unknowns'] if issue.get('field') != 'party'
                            and issue['kind'] != 'missing_or_ambiguous_party']
        spec['evidence']['party'] = [dict(start=0, end=len(query), text=query, value=1,
                                        derivation='declared_default_single_traveler', assumption=True)]
        corrections.append(dict(field='party', rule='default_single_traveler', value=1,
                                assumption=True, evidence=None))
    spec['interpretation_corrections'] = corrections
    spec['core_complete'] = all(spec[k] is not None for k in ('days', 'dates', 'origin', 'city_count', 'party', 'budget_usd'))
    spec['status'] = 'complete' if spec['core_complete'] and not spec['unknowns'] else 'unknown'
    spec['version'] = VERSION
    validate_specification(spec)
    return spec


def benchmark_spec(query, content):
    spec = build_spec(query, content)
    try:
        return rq0_v13.dag.with_benchmark_policy(spec), None
    except ValueError as error:
        return spec, str(error)


def grounded_transport(value, origin, destination, day_date, refs):
    """Accept an exact table match without claiming a known overnight event window."""
    result = transport(value, origin, destination, day_date, refs)
    state, rows, duration, window = result
    if state == State.UNKNOWN and rows:
        valid_clocks = all(isinstance(row, dict) and isinstance(row.get('DepTime'), str)
                           and isinstance(row.get('ArrTime'), str) and clock(row['DepTime']) is not None
                           and clock(row['ArrTime']) is not None for row in rows)
        if valid_clocks:
            return State.PASS, rows, duration, window
    return result


def repair_score(report, unknown_by_construction):
    excess = Decimal(0)
    for finding in report['findings']:
        if finding['id'] == 'budget' and finding['state'] == 'FAIL':
            evidence = finding['evidence']
            excess = max(Decimal(0), Decimal(evidence['total'])-Decimal(evidence['ceiling']))
    # USD amounts in this catalogue are small enough for JSON numeric telemetry.
    return (*score(report, unknown_by_construction), float(excess))


def apply_report(report, registry, public, spec):
    current = registry.current()
    refs = PublicReferences(public['reference_information'])
    route = {day['day']: day for day in current['segments'].value()['data']['days']}
    for finding in report['findings']:
        identity = finding['id']
        if identity.startswith('transport:'):
            day = route[int(identity.split(':')[1])]
            value = current[identity].value()['data']['days'][0]['value']
            state, rows, _, window = grounded_transport(value, day['origin'], day['destination'], day['date'], refs)
            if rows and isinstance(rows[0], dict) and 'Flight Number' in rows[0] and state == State.PASS:
                finding.update(state='PASS', missing_information=[], evidence=dict(
                    selected=value, rule='exact public flight identity, route, date and local times',
                    timing_window_known=window is not None, timing_feasibility='UNKNOWN'))
        elif identity.startswith('occupancy:'):
            day = int(identity.split(':')[1])
            name = current[f'stay:{day:02}'].value()['data']['days'][0]['value']
            matches, city, _ = refs.entity(name, 'Accommodations in ', 'NAME')
            capacity = numeric(matches[0]['maximum occupancy']) if len(matches) == 1 and city == route[day]['destination'] else None
            party = spec['party']
            valid = capacity is not None and capacity > 0 and capacity == int(capacity) and party is not None
            rooms = math.ceil(party/capacity) if valid else None
            finding.update(state='PASS' if valid else 'UNKNOWN', evidence=dict(
                rule='inferred identical rooms under public cost convention; availability not asserted',
                party=party, capacity=str(capacity) if capacity is not None else None, rooms=rooms))
        elif identity == 'budget' and isinstance(finding['evidence'], dict):
            evidence = finding['evidence']
            evidence['saving_required_usd'] = str(max(Decimal(0), Decimal(evidence['total'])-Decimal(evidence['ceiling'])))
    states = [f['state'] for f in report['findings'] if f['mandatory']]
    report['state'] = 'FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'PASS'
    report['version'] += '+'+VERSION
    report['contract_sha256'] = checksum([report['contract_sha256'], POLICY])
    report['correction_policy'] = POLICY
    report['coverage'] = coverage(report)
    return report


class CampaignCorrections:
    """Mixin for the new campaign, including both construction and repair verification."""
    version = 'tp-v4.3-corrected-campaign-v2'
    repair_version = 'tp-repair-v3.4-progress-multiroom-v2'
    strict_repair_progress = True
    retire_unchanged_closures = True
    correction_policy = POLICY

    def __init__(self, instance, condition, request, response, *args, **kwargs):
        super().__init__(instance, condition, request, response, *args, **kwargs)
        spec, reason = benchmark_spec(instance.query, response['content'])
        reason = reason or cohort_profile.eligibility(spec)
        if spec['days'] != instance.days:
            reason = reason or 'interpretation_duration_conflicts_with_cohort'
        self._interpretation = (spec, reason, dict(
            version=VERSION, request_sha256=checksum(request), response_sha256=checksum(response),
            corrections=spec.get('interpretation_corrections', [])))
        self.protocol_prefix = self.protocol_prefix.replace('tp-three-day-final-test-v1', 'tp-three-day-final-test-v2')

    def code_hashes(self):
        from pathlib import Path
        hashes = super().code_hashes()
        hashes['adapters/travelplanner/campaign_corrections_v2.py'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        engine = Path(__file__).resolve().parents[2]/'core/repair_v34.py'
        hashes['core/repair_v34.py'] = hashlib.sha256(engine.read_bytes()).hexdigest()
        return hashes

    def validate_output(self, node, response, registry, public):
        if node.kind != 'transfer':
            return super().validate_output(node, response, registry, public)
        response = normalized_response(response)
        if response['model'] != self.model_id or response['finish_reason'] != 'stop':
            raise ValueError('model_or_incomplete_response')
        if response['output_tokens'] is not None and response['output_tokens'] > self.caps[node.kind]:
            raise ValueError('reported_output_reservation_exceeded')
        value = strict_json(response['content'])
        inputs = {p: registry.current()[p].value() for p in node.parents}
        rq0_v13.dag.validate(node, value, 1, inputs)
        refs = PublicReferences(public['reference_information'])
        windows = {v['day']['day']: v['day'] for k, v in inputs.items() if k.startswith('window:')}
        missing = False
        for selected in value['data']['days']:
            if selected['value'] in ('-', 'No valid information.'):
                missing = True
                continue
            day = windows[selected['day']]
            state, _, _, _ = grounded_transport(selected['value'], day['origin'], day['destination'], day['date'], refs)
            if state != State.PASS:
                raise ValueError('ungrounded_transfer')
        if missing and (value['status'] != 'unknown' or not value['unknowns']):
            raise ValueError('missing_selection_requires_unknown')
        return value

    def verify(self, registry, public):
        return apply_report(super().verify(registry, public), registry, public, self.specification(registry))

    repair_score = staticmethod(repair_score)

    def feedback_for(self, node, report, registry, graph, round_):
        feedback = super().feedback_for(node, report, registry, graph, round_)
        budget = next((f for f in report['findings'] if f['id'] == 'budget' and f['state'] == 'FAIL'), None)
        if budget is not None:
            evidence = budget['evidence']
            feedback['budget_repair'] = dict(
                total_usd=evidence['total'], ceiling_usd=evidence['ceiling'],
                saving_required_usd=evidence['saving_required_usd'],
                instruction='Change decisions to reduce this excess. Travel-day meals may be omitted under the public rule; '
                            'retain stay-day meals, required cuisines and other constraints. If transport is unchanged, '
                            'the same mode constraints still apply to the whole trip.')
        return feedback

    def protocol_domain_fields(self, spec):
        return dict(super().protocol_domain_fields(spec), corrections=POLICY)
