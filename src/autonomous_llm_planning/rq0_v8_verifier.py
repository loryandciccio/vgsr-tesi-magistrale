"""Common partial operational contract for both v0.8 comparison arms.

Preserves the v0.7 catalogue except that explicitly evidenced terminal returns
and repeated destination visits are checked against the versioned route rule.
No official evaluator; no geographical or full timing certification.
"""
from .instrumented_planning import checksum
from .rq0_v7_verifier import verify as previous
from .rq0_v7_metrics import coverage
from .rq0_v8_dag import assert_fresh, validate_route

VERSION = 'rq0-operational-v0.8-public-partial-v1'


def verify(registry, references):
    assert_fresh(registry)
    report = previous(registry, references)
    current = registry.current(); spec = current['specification'].value()
    route = current['segments'].value()['data']['days']
    windows = [current[f'window:{i:02}'].value()['day'] for i in range(1,spec['days']+1)]
    try:
        validate_route(route,spec,current['city_order'].value()['data']['cities'])
        valid = route == windows and set(current['city_order'].value()['data']['cities']) == set(current['destinations'].value()['data']['cities'])
    except ValueError:
        valid = False
    finding = next(f for f in report['findings'] if f['id'] == 'itinerary_contract')
    finding.update(state='PASS' if valid else 'FAIL', evidence='Independent v0.8 date/departure/continuity/first-visit-order/coverage and explicitly evidenced terminal check')
    report['version'] = VERSION
    report['contract_sha256'] = checksum([VERSION,report['contract_sha256'],'explicit-terminal-return-first-visits-v1'])
    states = [f['state'] for f in report['findings'] if f['mandatory']]
    report['state'] = 'FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'PASS'
    report['coverage'] = coverage(report)
    return report
