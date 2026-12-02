"""Independent v0.1 checks from query text, public tables and explicit contracts.

No official scorer, structured dataset labels, annotated plans or model client.
PASS refers only to the named operational check, never to the whole benchmark.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
import re

from .direct_plan import ParsedPlan, reference_tables_v2

VERSION = 'rq0-operational-v0.1'
REQUIRED_CHECKS = frozenset({'minimum_stay', 'budget', 'itinerary', 'transport_feasibility',
                             'activities_and_completeness', 'query_coverage'})


class State(str, Enum):
    PASS = 'PASS'
    FAIL = 'FAIL'
    UNKNOWN = 'UNKNOWN'


@dataclass(frozen=True)
class Finding:
    check: str
    state: State
    scope: tuple[str, ...]
    evidence: str
    mandatory: bool = True


@dataclass(frozen=True)
class QueryFacts:
    party: int | None
    budget: Decimal | None
    cuisines: tuple[str, ...]
    prohibitions: tuple[str, ...]
    non_self_driving: bool
    ambiguous_room: bool
    evidence: tuple[str, ...]


def query_facts(query: str) -> QueryFacts:
    """Narrow development grammar; evidence spans are retained for human review."""
    party = re.search(r'(?:for (\d+) (?:person|people)|party of (\d+))', query, re.I)
    budget = re.search(r'budget of \$((?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*|0)(?:\.\d{2})?)(?![\d,]|\.\d)', query, re.I)
    cuisine = re.search(r'(?:blend of|offer) ([A-Za-z, ]+) cuisines', query)
    cuisines = tuple(x.strip() for x in re.split(r',|\band\b', cuisine[1]) if x.strip()) if cuisine else ()
    spans = [m[0] for m in (party, budget, cuisine) if m]
    prohibitions = []
    for phrase, rule in (('allow children under the age of 10', 'No children under 10'),
                         ('pet-friendly accommodations are a must', 'No pets')):
        if phrase in query:
            prohibitions.append(rule)
            spans.append(phrase)
    nonself = 'prefer non-self-driving transportation' in query
    if nonself:
        spans.append('prefer non-self-driving transportation')
    ambiguous = 'Entire rooms for accommodations would be ideal' in query
    if ambiguous:
        spans.append('Entire rooms for accommodations would be ideal')
    return QueryFacts(int(next(g for g in party.groups() if g)) if party else None,
                      Decimal(budget[1].replace(',', '')) if budget else None,
                      cuisines, tuple(prohibitions), nonself, ambiguous, tuple(spans))


def number(value):
    try:
        value = Decimal(value)
        return value if value.is_finite() and value >= 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def verify(parsed: ParsedPlan, *, query: str, reference_text: str) -> tuple[Finding, ...]:
    """Full recheck; no cached verdict or dependency on official feedback."""
    if not parsed.valid:
        return (Finding('structure', State.FAIL, (), '; '.join(parsed.errors)),)
    tables, issues, _ = reference_tables_v2(reference_text)
    facts = query_facts(query)
    findings = []
    def emit(check, state, scope, evidence):
        findings.append(Finding(check, state, tuple(scope), evidence))
    def lookup(value, prefix, name_column):
        name, separator, city = value.rpartition(', ')
        section = prefix + city
        if not separator or section not in tables or any('duplicate table' in i for i in issues):
            return []
        return [r for r in tables[section] if r[name_column] == name]

    # Listed accommodation is a night-after-day assignment. Consecutive runs,
    # not total occurrences, constitute stays under the v0.1 contract.
    stays = []
    for day in parsed.plan:
        value = day['accommodation']
        identity = f"lodging:{day['days']}"
        if value == '-':
            if day['days'] != len(parsed.plan):
                emit('stay_presence', State.UNKNOWN, [identity], 'Interior night omitted; no exemption inferred')
            continue
        if stays and stays[-1][0] == value and stays[-1][1][-1]['days'] + 1 == day['days']:
            stays[-1][1].append(day)
        else:
            stays.append((value, [day]))
    if not stays:
        emit('minimum_stay', State.UNKNOWN, [], 'No identified stays')
    lodging_lower = Decimal(0)
    for value, days in stays:
        scope = [f"lodging:{d['days']}" for d in days]
        rows = lookup(value, 'Accommodations in ', 'NAME')
        if len(rows) != 1:
            emit('minimum_stay', State.UNKNOWN, scope, 'Accommodation missing/ambiguous in public references')
        else:
            minimum = number(rows[0]['minimum nights'])
            if minimum is not None and minimum != minimum.to_integral_value():
                minimum = None
            state = State.UNKNOWN if minimum is None else (State.PASS if len(days) >= minimum else State.FAIL)
            emit('minimum_stay', state, scope, f"{len(days)} listed consecutive nights; reference minimum={rows[0]['minimum nights']}; entity={value}")
        prices = [number(r['price']) for r in rows]
        if prices and all(p is not None for p in prices):
            lodging_lower += min(prices) * len(days)  # at least one unit; no guessed capacity multiplier
        for prohibition in facts.prohibitions:
            rules = [set(r['house_rules'].split(' & ')) for r in rows]
            # Absence of a prohibition is not evidence of affirmative permission.
            state = State.FAIL if rules and all(prohibition in r for r in rules) else State.UNKNOWN
            emit('house_permission', state, scope, f"query forbids {prohibition!r}; reference rules={[r['house_rules'] for r in rows]}; permission not inferred from absence")

    meal_scope = [f"meals:{d['days']}" for d in parsed.plan]
    known_cuisines = set()
    possible_cuisines = set()
    all_meals_identified = True
    meal_lower = Decimal(0)
    for day in parsed.plan:
        for field in ('breakfast', 'lunch', 'dinner'):
            value = day[field]
            if value == '-':
                continue
            rows = lookup(value, 'Restaurants in ', 'Name')
            if not rows:
                all_meals_identified = False
                continue
            sets = [set(x.strip() for x in r['Cuisines'].split(',')) for r in rows]
            known_cuisines |= set.intersection(*sets)
            possible_cuisines |= set.union(*sets)
            prices = [number(r['Average Cost']) for r in rows]
            if facts.party and all(p is not None for p in prices):
                meal_lower += min(prices) * facts.party
    for cuisine in facts.cuisines:
        state = (State.PASS if cuisine in known_cuisines else
                 State.FAIL if all_meals_identified and cuisine not in possible_cuisines else State.UNKNOWN)
        emit('cuisine_coverage', state, meal_scope, f"Requested cuisine={cuisine}; at least one listed meal required; duplicate records handled as alternatives")
    if facts.non_self_driving:
        for day in parsed.plan:
            value = day['transportation']
            lower = value.lower()
            state = (State.FAIL if lower.startswith('self-driving,') else
                     State.PASS if value == '-' or lower.startswith(('flight number:', 'taxi,')) else State.UNKNOWN)
            emit('transport_preference', state, [f"transport:{day['days']}"], 'query: prefer non-self-driving transportation; mode only, no grounding/timing claim')
    # Independent partial-cost contract, never a full budget PASS. The omitted
    # costs are nonnegative. A partial sum already above budget proves failure
    # of this operational cost contract, not equality with official accounting.
    lower = lodging_lower + meal_lower
    budget_state = State.FAIL if facts.party and facts.budget is not None and lower > facts.budget else State.UNKNOWN
    scope = [f"lodging:{d['days']}" for d in parsed.plan] + meal_scope + [f"transport:{d['days']}" for d in parsed.plan]
    emit('budget', budget_state, scope,
         f"partial contractual lower sum USD={lower}; query ceiling={facts.budget}; meals per person + >=1 lodging unit/night; transport/capacity/completeness unresolved")
    if facts.ambiguous_room:
        emit('room_preference', State.UNKNOWN, [f"lodging:{d['days']}" for d in parsed.plan],
             'Entire rooms is ambiguous; no forced mapping to Entire home/apt')
    for check, scope, reason in (
        ('itinerary', ['route'], 'Origin/dates/destination coverage and geographic continuity not implemented'),
        ('transport_feasibility', [f"transport:{d['days']}" for d in parsed.plan], 'Route/date grounding and intra-day timing not implemented; mixed modes alone do not prove impossibility'),
        ('activities_and_completeness', [f"activities:{d['days']}" for d in parsed.plan] + meal_scope, 'Entity grounding, completeness, diversity and day schedule not fully covered'),
        ('query_coverage', ['global'], 'Narrow query grammar is not an exhaustive semantic interpretation; manual review required'),
    ):
        emit(check, State.UNKNOWN, scope, reason)
    return tuple(findings)


def recovery_state(findings: tuple[Finding, ...]) -> State:
    """Aggregate a complete verifier catalogue; not an episode success certificate.

    Complete output, provenance and output contract remain separate prerequisites.
    An accidentally filtered/empty catalogue cannot establish PASS.
    """
    mandatory = [f for f in findings if f.mandatory]
    if any(f.state == State.FAIL for f in mandatory):
        return State.FAIL
    if (not REQUIRED_CHECKS <= {f.check for f in mandatory}
            or any(f.state == State.UNKNOWN for f in mandatory)):
        return State.UNKNOWN
    return State.PASS
