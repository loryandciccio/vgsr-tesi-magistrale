"""Operational verifier v2.0: query requirements as TravelPlanner hard local constraints.

The v0.7 catalogue kept query requirements (house rule, room type, cuisine,
transportation) non-mandatory unless phrased as "required", and returned UNKNOWN
for a house permission whenever the listing did not state a ban. The pinned public
benchmark treats these local constraints as hard constraints with explicit
semantics (``evaluation/hard_constraint.py``, read statically, never executed on
outputs and never used as feedback):

* house rule: violated iff a selected accommodation lists ``No <rule>``;
* room type: entire -> ``Entire home/apt``, private -> ``Private room``,
  shared -> ``Shared room``, not shared -> anything but ``Shared room``;
* cuisine: every requested cuisine among the selected restaurants outside the
  origin city;
* transportation: no ``Self-driving`` / no ``Flight`` literal on any day.

Here every requirement finding becomes mandatory with those semantics. Missing
selections and ungrounded names stay UNKNOWN (missing evidence, never PASS).
"""
from ...operational_verifier_v2 import PublicReferences
from ...rq0_v7_metrics import coverage
from ...instrumented_planning import checksum

HARD_RULES_SOURCE = dict(
    repository='OSU-NLP-Group/TravelPlanner', upstream_commit='e52c87f4ac348a3410c46dc3553c519db5ec5e23',
    path='evaluation/hard_constraint.py',
    source_sha256='18ffc300e9b61b87bcaf27fd54c5aa09c1319a4f403f308b53df3b696e5185b5',
    functions=['is_valid_room_rule', 'is_valid_room_type', 'is_valid_cuisine', 'is_valid_transportation'],
    usage='Static reading of public rules; the evaluator is never run on outputs or used as repair feedback.')
VERSION = 'tp-operational-v2.0-hard-local-constraints-v1'
HOUSE_BANS = {'pets': 'No pets', 'parties': 'No parties', 'smoking': 'No smoking', 'visitors': 'No visitors',
              'children_under_10': 'No children under 10'}
ROOM_TYPES = {'entire': 'Entire home/apt', 'private': 'Private room', 'shared': 'Shared room'}


def _missing(text):
    return text in ('', '-', None)


def requirement_state(rule, spec, stays, meals, transports, refs):
    kind, value, polarity = rule['kind'], rule['value'], rule.get('polarity', 'requested')
    if kind == 'transport':
        literal = 'Self-driving' if value == 'avoid_self_driving' else 'Flight'
        bad = [t for t in transports if not _missing(t) and literal in t]
        return ('FAIL' if bad else 'PASS'), dict(forbidden_literal=literal, violating=bad)
    if kind in ('house_permission', 'room'):
        selected = sorted({s for s in stays if not _missing(s)})
        if not selected:
            return 'UNKNOWN', dict(reason='no_accommodation_selected')
        states, rows = [], {}
        for name in selected:
            matches, _, _ = refs.entity(name, 'Accommodations in ', 'NAME')
            if len(matches) != 1:
                states.append('UNKNOWN'); continue
            row = matches[0]
            if kind == 'room':
                rows[name] = row['room type']
                if polarity == 'forbid':
                    states.append(('FAIL' if row['room type'] == 'Shared room' else 'PASS') if value == 'shared' else 'UNKNOWN')
                else:
                    states.append('PASS' if row['room type'] == ROOM_TYPES[value] else 'FAIL')
            else:
                rows[name] = row['house_rules']
                if polarity == 'forbid':
                    states.append('UNKNOWN')  # no public semantics for a requested ban
                else:
                    states.append('FAIL' if HOUSE_BANS[value] in str(row['house_rules']) else 'PASS')
        state = 'FAIL' if 'FAIL' in states else 'PASS' if all(s == 'PASS' for s in states) else 'UNKNOWN'
        return state, dict(selected=rows)
    if kind == 'cuisine':
        found, unknown = set(), []
        for text in meals:
            if _missing(text):
                continue
            matches, city, _ = refs.entity(text, 'Restaurants in ', 'Name')
            if len(matches) != 1:
                unknown.append(text); continue
            if city == spec['origin']:
                continue  # the public rule ignores restaurants in the origin city
            found |= {c for c in rule['value'] if c in matches[0]['Cuisines']}
        missing = [c for c in rule['value'] if c not in found]
        state = 'PASS' if not missing else 'UNKNOWN' if unknown else 'FAIL'
        return state, dict(satisfied=sorted(found), missing=missing, ungrounded=unknown)
    return 'UNKNOWN', dict(reason='unsupported_requirement_kind')


def apply(report, current, spec, references):
    """Re-evaluate requirement findings in place; recompute state and coverage."""
    refs = PublicReferences(references)
    days = range(1, spec['days']+1)
    stays = [current[f'stay:{d:02}'].value()['data']['days'][0]['value'] for d in days]
    transports = [current[f'transport:{d:02}'].value()['data']['days'][0]['value'] for d in days]
    meals = [current[f'meals:{d:02}'].value()['data']['days'][0][f] for d in days for f in ('breakfast', 'lunch', 'dinner')]
    for finding in report['findings']:
        if not finding['id'].startswith('requirement:'):
            continue
        rule = finding['evidence']
        rule = rule.get('requirement', rule) if isinstance(rule, dict) else rule
        state, detail = requirement_state(rule, spec, stays, meals, transports, refs)
        finding.update(state=state, mandatory=True,
                       evidence=dict(requirement=rule, public_rule='evaluation/hard_constraint.py', detail=detail),
                       missing_information=detail if state == 'UNKNOWN' else [])
        if finding['id'] not in report['required_check_ids']:
            report['required_check_ids'].append(finding['id'])
    states = [f['state'] for f in report['findings'] if f['mandatory']]
    report['state'] = 'FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'PASS'
    report.update(version=VERSION, public_hard_rules_source=HARD_RULES_SOURCE,
                  contract_sha256=checksum([report['contract_sha256'], 'hard-local-constraints-v1']))
    report['coverage'] = coverage(report)
    return report
