"""Compositional public-query interpreter; no row IDs, labels, LLM or network.

Every extracted value has verbatim spans. Unconsumed non-scaffolding words,
missing fields and inconsistencies stay UNKNOWN. Coverage is not ground truth.
"""
from datetime import date
from decimal import Decimal
import re

from .instrumented_planning import checksum

VERSION = 'rq0-query-v0.7-span-rules-v2'
WORDS = dict(zip(('one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'), range(1, 11)))
NUM = r'(?:\d+|' + '|'.join(WORDS) + ')'
NAME_WORD = r"(?:[A-Z][a-z]{0,2}\.|[A-Z][A-Za-z'-]*)"
CITY = NAME_WORD + r'(?:\s+' + NAME_WORD + r')*'
MONTHS = {name.lower(): i for i, name in enumerate(('January', 'February', 'March', 'April', 'May', 'June',
          'July', 'August', 'September', 'October', 'November', 'December'), 1)}
MONTH = '(?:' + '|'.join(MONTHS) + ')'
ORD = r'(?:st|nd|rd|th)?'
# Only linguistic scaffolding, never geographic names, foods or unknown access needs.
SCAFFOLD = set('''a an the i me my we our us you your it this that these those is are be will would could can
please help assist assistance provide devise design craft crafting create creating generate generating formulate planned who i'm where like draft venturing open so although they them wish places lovers preferably any
prepare arrange organizing planning plan itinerary trip travel travels journey traveling travelling traveler
depart departing departs departure from to and or in on at for of with without as by into across towards
start starts starting setting set off taking beginning begin leaving moving head heading ending end visit visiting
visits explore exploring touring tour cover covering includes including include stopping spanning span over
duration day days week long one-week week-long scheduled schedule dates date between through range during which
should must need needs require required requirements vital important imperative ideal ideally prefer preferred
preferences preference expect experience enjoy hoping find offer try love fond particularly blend variety both local
entire total all expenses budget budgets outlined approximately revised now allows spend up around come out
have has do does not no specific restrictions accommodations accommodation lodging lodgings options rooms room
stay ourselves themselves ourselves dining meals food culinary cuisine cuisines house rules suitable conducive
permit permissible allow allowed accommodate accompanied bringing along since because when while be been
also additionally regarding regards terms far concerned note flexibility hosting host young kids children pets
under age than parties visitors smoking rent private shared non-self-driving transportation transport flight flights
flying self-driving self-drive drive driving intend intends intending aim request looking single person persons
people individuals group party solo alone two pair different distinct separate unique city cities state per
person single-person single-party solo-trip trip's don't we'll we're i'll we'd it's each then conclude
'''.split())


def number(text):
    return int(text) if text.isdigit() else WORDS[text.lower()]


def semantic_requirements(mentions):
    """Group equivalent trip-wide requests; retain every original mention.

    A cuisine list is one bundle, not independent Bernoulli requirements.
    Different values/polarities stay separate; modalities remain evidenced.
    This grouping does not assert statistical independence or resolve conflicts.
    """
    groups = {}
    strength = {'unspecified': 0, 'intent': 1, 'preference': 2, 'required': 3}
    for index, mention in enumerate(mentions):
        if mention['kind'] == 'no_preference':
            continue
        value = mention['value']
        normalized = sorted({v.casefold() for v in value}) if isinstance(value, list) else value.casefold()
        key = checksum([mention['kind'], normalized, mention.get('polarity', 'requested'), 'trip'])
        if key not in groups:
            groups[key] = dict(id=key, kind=mention['kind'], value=value,
                               polarity=mention.get('polarity', 'requested'), scope='trip',
                               modality='unspecified', modalities=[], mention_indices=[], evidence=[])
        group = groups[key]
        modality = mention['modality']
        if strength[modality] > strength[group['modality']]:
            group['modality'] = modality
        if modality not in group['modalities']:
            group['modalities'].append(modality)
        group['mention_indices'].append(index)
        group['evidence'].append(dict(mention))
    return list(groups.values())


def interpret(query):
    if type(query) is not str or not query.strip():
        raise ValueError('nonempty_query_required')
    covered, evidence, issues = set(), {}, []

    def record(field, match, value):
        start, end = match.span()
        evidence.setdefault(field, []).append(dict(start=start, end=end, text=query[start:end], value=value))
        covered.update(range(start, end))
        return value

    def unique(field, matches, convert=lambda m: m[1].strip(' .,?!')):
        values = [record(field, m, convert(m)) for m in matches]
        distinct = {str(v) for v in values}
        if len(distinct) != 1:
            issues.append(dict(kind='missing_or_ambiguous_' + field, values=values))
            return None
        return values[0]

    duration = list(re.finditer(r'\b(' + NUM + r')[ -]days?\b', query, re.I))
    days = unique('days', duration, lambda m: number(m[1])) if duration else None
    weeks = list(re.finditer(r'\b(?:one-week|week-long|a week|one week)\b', query, re.I))
    if weeks:
        for m in weeks:
            record('days', m, 7)
        if days is not None and days != 7:
            issues.append(dict(kind='inconsistent_duration'))
        days = 7
    dates = []
    patterns = (
        rf'(?P<m1>{MONTH}) (?P<d1>\d+){ORD}(?:\s*(?:to|through|and|and conclude on)\s*(?:(?P<m2>{MONTH})\s*)?)(?P<d2>\d+){ORD},?\s*(?P<year>\d{{4}})',
        rf'(?:the )?(?P<d1>\d+){ORD} of (?P<m1>{MONTH}) to (?:the )?(?P<d2>\d+){ORD} of (?P<m2>{MONTH}),? (?P<year>\d{{4}})',
        rf'(?:the )?(?P<d1>\d+){ORD} to (?:the )?(?P<d2>\d+){ORD} of (?P<m1>{MONTH}),? (?P<year>\d{{4}})',
    )
    for pattern in patterns:
        for m in re.finditer(pattern, query, re.I):
            try:
                fields = m.groupdict()
                start = date(int(m['year']), MONTHS[m['m1'].lower()], int(m['d1']))
                end = date(int(m['year']), MONTHS[(fields.get('m2') or m['m1']).lower()], int(m['d2']))
                dates.append(record('dates', m, [start.isoformat(), end.isoformat()]))
            except ValueError:
                issues.append(dict(kind='invalid_dates', text=m[0]))
    interval = dates[0] if dates and all(d == dates[0] for d in dates) else None
    if interval:
        inferred = (date.fromisoformat(interval[1])-date.fromisoformat(interval[0])).days+1
        if days is None:
            days = inferred
            evidence['days'] = [{**evidence['dates'][0], 'derivation': 'inclusive_date_interval', 'value': days}]
        if inferred <= 0 or inferred != days:
            issues.append(dict(kind='inconsistent_dates_and_duration'))
    else:
        issues.append(dict(kind='missing_or_ambiguous_dates'))
    origin_patterns = (
        r'\b(?:depart(?:ing|s)?(?: from)?|setting off from|starting (?:from|in)|starts in|beginning in|taking off from|originating from|leaving(?: from)?|travel(?:ing|ling) from|trip from|plan from)\s+(' + CITY + ')',
    )
    origins = [m for p in origin_patterns for m in re.finditer(p, query) if m[1].lower() not in MONTHS]
    origin = unique('origin', origins)
    city_matches = list(re.finditer(r'\b(' + NUM + r') (?:different |distinct |separate |unique )?cities\b', query, re.I))
    count = unique('city_count', city_matches, lambda m: number(m[1])) if city_matches else None
    regional = list(re.finditer(r'\b' + NUM + r' (?:different |distinct |separate |unique )?cities (?:in|across) (' + CITY + r')(?: state)?', query))
    regions = [record('region', m, m[1].strip(' .,?!')) for m in regional]
    destination_matches = list(re.finditer(r'\b(?:to|towards|visiting|ending in)\s+(' + CITY + r'(?:,? and ' + CITY + r')*)', query))
    names = []
    for m in destination_matches:
        name = m[1].strip(' .,?!')
        if name.lower() in MONTHS or name == origin:
            continue
        record('destination', m, name)
        names.extend(re.split(r',? and ', name))
    if count is not None:
        region_candidates = regions or names
        region = region_candidates[0] if region_candidates and len(set(region_candidates)) == 1 else None
        if region is None:
            issues.append(dict(kind='missing_or_ambiguous_region'))
        destinations = []
    else:
        region = None
        destinations = list(dict.fromkeys(names))
        count = len(destinations) if destinations else None
        if not destinations:
            issues.append(dict(kind='missing_destination'))
    party_patterns = (r'\b(?:group|party) of (' + NUM + r')\b', r'\bfor (' + NUM + r')(?: people| persons?| individuals| departing| leaving|,)',
                      r'\b(a pair)\b', r'\b(solo|alone|single-person|single person|one person)\b')
    party_matches = [m for p in party_patterns for m in re.finditer(p, query, re.I)]
    def party_value(m):
        text = m[1].lower()
        return 2 if text == 'a pair' else 1 if text in ('solo', 'alone', 'single-person', 'single person', 'one person') else number(text)
    party = unique('party', party_matches, party_value)
    budget_matches = list(re.finditer(r'\$((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)', query))
    budget = unique('budget', budget_matches, lambda m: str(Decimal(m[1].replace(',', ''))))
    for m in re.finditer(r'\b(?:entire|total) (?:travel |trip )?budget\b',query,re.I):
        record('budget_scope',m,'total_requested_budget')
    constraints = []
    rules = (
        ('room', 'private', r'private rooms?'), ('room', 'entire', r'entire rooms?'), ('room', 'shared', r'shared rooms?'),
        ('house_permission', 'pets', r'pet-friendly|our pets|with (?:our )?pets'),
        ('house_permission', 'children_under_10', r'children under (?:the age of )?10'),
        ('house_permission', 'parties', r'(?:(?:allow|hosting|host) )?parties'),
        ('house_permission', 'smoking', r'(?:allow )?smoking'), ('house_permission', 'visitors', r'(?:allow )?visitors'),
        ('transport', 'avoid_self_driving', r'non-self-driving|(?:not|don\x27t) (?:plan (?:on |to )?)?(?:self-driving|self-drive|drive ourselves)|does not involve self-driving'),
        ('transport', 'avoid_flying', r'(?:not|no|avoid) (?:any |to take any |plan to travel by |be taking any |involve any |involve |include |take any )?(?:flights?|flying)|does not involve flying'),
        ('no_preference', 'explicit', r'no specific (?:preferences(?: about)? (?:house rules|cuisine|accommodations|transportation)(?:,? (?:or |and )?(?:house rules|cuisine|accommodations|transportation))*|accommodation restrictions)'),
    )
    for kind, value, pattern in rules:
        if kind in ('house_permission', 'room'):
            pattern = r'(?:no |not allow )?(?:' + pattern + r')(?: (?:is |are )?not allowed)?'
        for m in re.finditer(pattern, query, re.I):
            # Preserve modality as text; do not turn an intent/preference into a prohibition.
            left = max(query.rfind('.', 0, m.start()), query.rfind('?', 0, m.start())) + 1
            context = query[left:m.start()].lower()
            markers = list(re.finditer(r'require|must|vital|important|imperative|need|prefer|ideal|love|hoping|would like|intend|plan (?:on|to)|do not|don\x27t', context))
            marker = markers[-1][0] if markers else ''
            modality = 'required' if re.search(r'require|must|vital|important|imperative|need', marker) else 'preference' if re.search(r'prefer|ideal|love|hoping|would like', marker) else 'intent' if marker else 'unspecified'
            after = re.split(r'[.!?]', query[m.end():], maxsplit=1)[0]
            if re.search(r'\b(?:are|is) a must\b', after):
                modality = 'required'
            elif re.search(r'\b(?:would be ideal|would be preferred)\b', after):
                modality = 'preference'
            record('constraints', m, value)
            constraints.append(dict(kind=kind, value=value, modality=modality,
                                    polarity='forbid' if re.search(r'\bno\b|\bnot\b', m[0], re.I) and kind != 'transport' else 'requested',
                                    start=m.start(), end=m.end(), text=m[0]))
    for m in re.finditer(r'\b(?:experience|enjoy|try|blend of|fond of|offer|including|include|prefer|preference for) (?:both |local )?(' + CITY + r'(?:,\s*' + CITY + r')*(?:,? and ' + CITY + r')?)', query):
        tail = query[m.end():m.end()+24].lower()
        if not re.search(r'cuisin|during|during our|during the', tail) and 'including' not in m[0].lower():
            continue
        record('constraints', m, m[1])
        cuisines = [re.sub(r'^and\s+', '', c.strip()) for c in re.split(r',\s*|\s+and\s+', m[1])]
        constraints.append(dict(kind='cuisine', value=cuisines, modality='preference', start=m.start(), end=m.end(), text=m[0]))
    residual = []
    for token in re.finditer(r"[A-Za-z]+(?:[-'][A-Za-z]+)*|\d+", query):
        word = token[0].lower()
        if not set(range(token.start(), token.end())) <= covered and (word not in SCAFFOLD or word in
                ('not','never','without','no','avoid','private','entire','smoking','pets','parties','visitors','flights','flight','flying','self-driving','self-drive')):
            residual.append(dict(start=token.start(), end=token.end(), text=token[0]))
    if residual:
        issues.append(dict(kind='uninterpreted_tokens', spans=residual))
    if not count or count < 1 or days is None or days < 1 or count > (days or 0):
        issues.append(dict(kind='invalid_or_missing_topology'))
    if party is not None and party < 1:
        issues.append(dict(kind='invalid_party'))
    terminal_matches = list(re.finditer(r'\bending in\s+(' + CITY + ')', query))
    terminal = unique('terminal_destination', terminal_matches) if terminal_matches else None
    return_policy = 'explicit_one_way' if terminal else 'unspecified'
    requirements = semantic_requirements(constraints)
    result = dict(version=VERSION, query=query, query_sha256=checksum(query), days=days, dates=interval,
                  origin=origin, destinations=destinations, region=region, city_count=count, party=party,
                  budget_usd=budget, budget_qualifier='approximate' if 'approximately' in query.lower() else 'requested_ceiling',
                  constraints=constraints, requirements=requirements, terminal_destination=terminal,
                  return_policy=return_policy, unknowns=issues, evidence=evidence,
                  core_complete=all(v is not None for v in (days, interval, origin, count, party, budget)),
                  status='complete' if not issues else 'unknown',
                  complexity=dict(days=days, cities=count, constraints=len(requirements),
                                  constraint_mentions=len(constraints), multi_city=bool(count and count > 1)))
    validate_specification(result)
    return result


def validate_specification(spec):
    """Independent contract check: spans, hashes, dates and cardinality consistency."""
    query = spec['query']
    if spec['query_sha256'] != checksum(query):
        raise ValueError('query_hash_mismatch')
    for values in spec['evidence'].values():
        for item in values:
            if query[item['start']:item['end']] != item['text']:
                raise ValueError('invalid_span_evidence')
    for mention in spec['constraints']:
        if query[mention['start']:mention['end']] != mention['text']:
            raise ValueError('invalid_constraint_span')
    if spec.get('requirements', semantic_requirements(spec['constraints'])) != semantic_requirements(spec['constraints']):
        raise ValueError('semantic_requirement_evidence_mismatch')
    if spec.get('terminal_destination') is not None and not any(
            e['value'] == spec['terminal_destination'] for e in spec['evidence'].get('terminal_destination', [])):
        raise ValueError('terminal_without_evidence')
    for field, name in (('origin','origin'), ('party','party'), ('budget_usd','budget'), ('days','days')):
        if spec[field] is not None:
            values = spec['evidence'].get(name, [])
            if not values or not any(item['value'] == spec[field] for item in values):
                raise ValueError('extracted_field_without_matching_evidence')
    if spec['status'] == 'complete' and (spec['unknowns'] or not spec['core_complete']):
        raise ValueError('false_complete_interpretation')
    if spec['dates'] and spec['status'] == 'complete':
        if (date.fromisoformat(spec['dates'][1])-date.fromisoformat(spec['dates'][0])).days+1 != spec['days']:
            raise ValueError('inconsistent_date_contract')
