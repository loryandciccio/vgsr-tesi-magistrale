"""Independent v0.2 operational catalogue over public inputs and explicit contracts.

No official evaluator or model imports. Full PASS is scoped to this catalogue,
not official success or real-world availability. Unknowns remain explicit.
"""
import ast
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import re

from .direct_plan import FLIGHT, ParsedPlan, reference_tables_v2
from .operational_verifier import Finding, State, number, query_facts
from .rq0 import digest

VERSION = 'rq0-operational-v0.2'
BASE_CHECKS = frozenset({'structure', 'query_coverage', 'itinerary', 'transport_grounding',
                         'overnights', 'minimum_stay', 'entities', 'completeness', 'diversity', 'timing', 'budget'})


@dataclass(frozen=True)
class QueryContract:
    query_sha256: str
    grammar: str
    origin: str | None
    destination: str | None
    region: str | None
    city_count: int | None
    days: int | None
    start: str | None
    end: str | None
    complete: bool
    evidence: str  # complete original query; no gold/structured labels


MONTHS = {name: n for n, name in enumerate(('January', 'February', 'March', 'April', 'May', 'June',
                                          'July', 'August', 'September', 'October', 'November', 'December'), 1)}
DATES = r'(?P<month>[A-Z][a-z]+) (?P<first>\d+)(?:st|nd|rd|th)? to (?P<month2>[A-Z][a-z]+) (?P<last>\d+)(?:st|nd|rd|th)?, (?P<year>\d{4})'
MONEY = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?'
GRAMMARS = (
    ('single-destination-v1', r'Can you provide a travel plan for (?P<party>\d+) person(?:s)? departing from (?P<origin>.+?) to (?P<destination>.+?) for (?P<days>\d+) days, from ' + DATES + r', with a budget of \$(?P<budget>' + MONEY + r')\?'),
    ('family-destination-v1', r'Could you devise a (?P<days>\d+)-day travel plan for (?P<party>\d+) people departing (?P<origin>.+?) and heading to (?P<destination>.+?) from ' + DATES + r', with a budget of \$(?P<budget>' + MONEY + r')\? It is vital that our accommodations allow children under the age of 10 as we will be traveling with kids\. We prefer non-self-driving transportation and expect to experience a blend of (?P<cuisines>[A-Za-z, ]+) cuisines during our stay\.'),
    ('region-pets-v1', r"Can you help with generating a (?P<days>\d+)-day travel plan for a party of (?P<party>\d+)\? We're setting off from (?P<origin>.+?) and planning to explore (?P<city_count>\d+) cities in (?P<region>.+?) from " + DATES + r"\. We have a budget of \$(?P<budget>" + MONEY + r") for this trip\. We'll be bringing our pets, so pet-friendly accommodations are a must\. We're also hoping to find places that offer (?P<cuisines>[A-Za-z, ]+) cuisines\. Entire rooms for accommodations would be ideal\."),
)


def interpret_query(query):
    """Anchored, auditable development grammar; unmatched clauses never disappear."""
    for name, pattern in GRAMMARS:
        match = re.fullmatch(pattern, query.strip())
        if not match:
            continue
        fields = match.groupdict()
        try:
            start = date(int(fields['year']), MONTHS[fields['month']], int(fields['first']))
            end = date(int(fields['year']), MONTHS[fields['month2']], int(fields['last']))
            complete = (end - start).days + 1 == int(fields['days']) and int(fields['party']) > 0
            return QueryContract(digest(query), name, fields['origin'], fields.get('destination'), fields.get('region'),
                                 int(fields['city_count']) if fields.get('city_count') else None,
                                 int(fields['days']), start.isoformat(), end.isoformat(), complete, query)
        except (ValueError, KeyError):
            break
    return QueryContract(digest(query), 'unrecognized', None, None, None, None, None, None, None, False, query)


@dataclass(frozen=True)
class Event:
    day: int
    field: str
    item: int
    city: str
    start: int
    end: int


@dataclass(frozen=True)
class OperationalContract:
    identity: str = 'roundtrip-listed-costs-schedule-v0.2'
    round_trip: bool = True  # explicit operational convention, not inferred from destination wording
    road_vehicle_capacity: int | None = None  # never inferred from official scorer constants

    def __post_init__(self):
        if self.road_vehicle_capacity is not None and (type(self.road_vehicle_capacity) is not int or self.road_vehicle_capacity < 1):
            raise ValueError('Road capacity must be explicitly positive or unknown')


class PublicReferences:
    def __init__(self, text):
        self.tables, self.issues, _ = reference_tables_v2(text)
        try:
            sections = ast.literal_eval(text)
        except (SyntaxError, ValueError, TypeError):
            sections = []
        self.sections = {}
        if isinstance(sections, list):
            for section in sections:
                if isinstance(section, dict) and set(section) == {'Description', 'Content'} and all(isinstance(v, str) for v in section.values()):
                    self.sections.setdefault(section['Description'], []).append(section['Content'])
        self.ambiguous = {k for k, values in self.sections.items() if len(values) != 1}

    def entity(self, value, prefix, name_column):
        name, separator, city = value.strip().rpartition(', ')
        section = prefix + city
        if section not in self.sections and city.endswith('.'):
            city = city[:-1]
            section = prefix + city
        if not separator or section not in self.tables or section in self.ambiguous:
            return [], city, False
        return [r for r in self.tables[section] if r[name_column] == name], city, True


def minutes(text):
    match = re.fullmatch(r'(?:(\d+) hours?(?: (\d+) (?:mins?|minutes?))?|(\d+) (?:mins?|minutes?))', text, re.I)
    return (int(match[1] or 0) * 60 + int(match[2] or match[3] or 0)) if match else None


def clock(text):
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', text):
        return None
    return int(text[:2]) * 60 + int(text[3:])


def road(text):
    match = re.fullmatch(r'(self-driving|taxi), from (.+?) to (.+?), (.+)', text, re.I)
    if not match:
        return None
    fields = {}
    for item in re.split(r', (?=[A-Za-z]+:)', match[4]):
        key, sep, value = item.partition(': ')
        if not sep or key.lower() in fields:
            return None
        fields[key.lower()] = value
    if not {'duration', 'cost'} <= fields.keys() or not set(fields) <= {'duration', 'cost', 'distance'}:
        return None
    cost = number(fields['cost'].removeprefix('$'))
    duration = minutes(fields['duration'])
    return dict(mode=match[1].lower(), origin=match[2], destination=match[3], duration=duration,
                cost=cost, distance=fields.get('distance')) if cost is not None and duration is not None else None


def transport(value, origin, destination, day_date, refs):
    """Status, possible public prices, duration, fixed event window (if a flight)."""
    if value == '-':
        return (State.PASS if origin == destination else State.FAIL), [], 0, None
    match = FLIGHT.fullmatch(value)
    if match:
        if not day_date:
            return State.UNKNOWN, [], None, None
        section = f'Flight from {origin} to {destination} on {day_date}'
        if section not in refs.tables or section in refs.ambiguous:
            return State.UNKNOWN, [], None, None
        rows = [r for r in refs.tables[section] if (r['Flight Number'], r['OriginCityName'], r['DestCityName'], r['DepTime'], r['ArrTime'], r['FlightDate']) ==
                (match['number'], match['origin'], match['destination'], match['departure'], match['arrival'], day_date)]
        if (match['origin'], match['destination']) != (origin, destination) or not rows:
            return State.FAIL, [], None, None
        dep, arr = clock(match['departure']), clock(match['arrival'])
        if dep is None or arr is None or arr <= dep:
            return State.UNKNOWN, rows, None, None  # rollover/time zones not guessed
        durations = {minutes(r['ActualElapsedTime']) for r in rows}
        duration = next(iter(durations)) if len(durations) == 1 else None
        # Different local clock bases/rollover cannot be repaired by guessing offsets.
        if duration != arr - dep:
            duration = None
        return State.PASS, rows, duration, (dep, arr)
    parsed = road(value)
    if parsed:
        section = f"{'Self-driving' if parsed['mode'] == 'self-driving' else 'Taxi'} from {origin} to {destination}"
        contents = refs.sections.get(section, [])
        if len(contents) != 1:
            return State.UNKNOWN, [], None, None
        reference = road(contents[0])
        if reference is None:
            return State.UNKNOWN, [], None, None
        if ((parsed['origin'], parsed['destination']) != (origin, destination)
                or any(parsed[k] != reference[k] for k in ('mode', 'origin', 'destination', 'cost', 'duration'))
                or (parsed['distance'] is not None and parsed['distance'] != reference['distance'])):
            return State.FAIL, [], None, None
        return (State.PASS if parsed['duration'] <= 1440 else State.FAIL), [dict(Price=str(reference['cost']), mode=parsed['mode'])], parsed['duration'], None
    return State.UNKNOWN, [], None, None


def aggregate(states):
    if any(s == State.FAIL for s in states):
        return State.FAIL
    return State.UNKNOWN if not states or any(s == State.UNKNOWN for s in states) else State.PASS


@dataclass(frozen=True)
class Verification:
    query_sha256: str
    references_sha256: str
    plan_sha256: str
    contract_sha256: str
    findings: tuple[Finding, ...]
    required: frozenset[str]
    cost_lower: str
    cost_upper: str | None
    cost_complete: bool
    query_contract: QueryContract
    schedule_sha256: str = ''
    version: str = VERSION

    @property
    def state(self):
        if any(f.state == State.FAIL for f in self.findings if f.mandatory):
            return State.FAIL
        present = {f.check for f in self.findings if f.mandatory}
        if not self.required <= present:
            return State.UNKNOWN
        return aggregate([f.state for f in self.findings if f.mandatory])


def verify(parsed: ParsedPlan, *, query: str, reference_text: str,
           contract=OperationalContract(), schedule: tuple[Event, ...] = ()) -> Verification:
    from dataclasses import asdict
    from .instrumented_planning import checksum
    specification = interpret_query(query)
    facts = query_facts(query)
    # The grammar captures party directly too; v0.1's narrower phrase parser
    # already recognizes all admitted grammar variants used here.
    required = set(BASE_CHECKS)
    if facts.cuisines:
        required.add('cuisine_coverage')
    if facts.prohibitions:
        required.add('house_permission')
    if facts.non_self_driving:
        required.add('transport_preference')
    if facts.ambiguous_room:
        required.add('room_preference')
    if specification.region:
        required.update(('destination_region', 'destination_count'))
    findings = []
    def emit(check, state, scope, evidence):
        if not specification.complete and check in {'cuisine_coverage', 'house_permission', 'transport_preference', 'budget', 'destination_count', 'destination_region'}:
            state = State.UNKNOWN  # partial regex snippets are not a reviewed query interpretation
        findings.append(Finding(check, state, tuple(scope), evidence))
    lower, upper, complete = Decimal(0), Decimal(0), specification.complete
    def cost_interval(values):
        nonlocal lower, upper, complete
        if not values or any(v is None for v in values):
            complete = False
            return
        lower += min(values)
        upper += max(values)
    if not parsed.valid:
        emit('structure', State.FAIL, (), '; '.join(parsed.errors))
    else:
        emit('structure', State.PASS, (), 'Local Direct structural parser, distinct from operational semantics')
        refs = PublicReferences(reference_text)
        emit('query_coverage', State.PASS if specification.complete and not facts.ambiguous_room else State.UNKNOWN,
             ['global'], f'Anchored grammar={specification.grammar}; full query span retained; ambiguous or unmatched clauses block certification')
        routes, route_states = [], []
        for day in parsed.plan:
            current = day['current_city']
            match = re.fullmatch(r'from (.+) to (.+)', current)
            origin, destination = (match[1], match[2]) if match else (current, current)
            routes.append((origin, destination))
        if not routes or not specification.complete or specification.days != len(routes):
            route_states.append(State.UNKNOWN)
        else:
            route_states.append(State.PASS if routes[0][0] == specification.origin else State.FAIL)
            if contract.round_trip:
                route_states.append(State.PASS if routes[-1][1] == specification.origin else State.FAIL)
            for previous, current in zip(routes, routes[1:]):
                route_states.append(State.PASS if previous[1] == current[0] else State.FAIL)
            visited = {c for pair in routes for c in pair} - {specification.origin}
            if specification.destination:
                route_states.append(State.PASS if visited == {specification.destination} else State.FAIL)
            if specification.city_count is not None:
                emit('destination_count', State.PASS if len(visited) == specification.city_count else State.FAIL, ['route'], 'Distinct visited non-origin cities vs query count')
            if specification.region:
                emit('destination_region', State.UNKNOWN, ['route'], 'Public reference tables provide city names but no certified state/region mapping')
        emit('itinerary', aggregate(route_states), ['route'], 'Daily departure/arrival continuity, origin, destination/count, explicit round-trip contract; not causality')
        if 'destination_count' in required and not any(f.check == 'destination_count' for f in findings):
            emit('destination_count', State.UNKNOWN, ['route'], 'Incomplete query/route interpretation')
        if 'destination_region' in required and not any(f.check == 'destination_region' for f in findings):
            emit('destination_region', State.UNKNOWN, ['route'], 'Region not verifiable')
        entities, completeness, overnight_states = [], [], []
        diversity_states = []
        cuisine_guaranteed, cuisine_possible, cuisine_identified = set(), set(), True
        required_events, transports, item_cities = set(), {}, {}
        selected_entities, duplicates = set(), []
        stays = []
        for day, (origin, destination) in zip(parsed.plan, routes):
            n = day['days']
            day_date = (date.fromisoformat(specification.start) + timedelta(days=n - 1)).isoformat() if specification.start else None
            state, options, duration, fixed = transport(day['transportation'], origin, destination, day_date, refs)
            emit('transport_grounding', state, [f'transport:{n}', 'route'], f'Day {n}: public route/date/tuple or road duration/cost match; no hidden database')
            if day['transportation'] != '-':
                required_events.add((n, 'transportation', 0))
                transports[n] = (duration, fixed)
                prices = [number(r['Price']) for r in options]
                if options and facts.party:
                    if options[0].get('mode'):
                        capacity = contract.road_vehicle_capacity
                        if facts.party == 1 or capacity:
                            vehicles = (facts.party + (capacity or 1) - 1) // (capacity or 1)
                            cost_interval([p * vehicles if p is not None else None for p in prices])
                        else:
                            # A single vehicle is a valid partial lower contribution;
                            # capacity unknown means no full party-price upper bound.
                            cost_interval(prices)
                            complete = False
                    else:
                        cost_interval([p * facts.party if p is not None else None for p in prices])
                else:
                    cost_interval([])
                if state != State.PASS:
                    complete = False
            if facts.non_self_driving:
                value = day['transportation'].lower()
                pref = State.FAIL if value.startswith('self-driving,') else State.PASS if value == '-' or value.startswith(('flight number:', 'taxi,')) else State.UNKNOWN
                emit('transport_preference', pref, [f'transport:{n}'], 'Explicit non-self-driving query preference; separate from grounding')
            lodging = day['accommodation']
            lodging_rows, lodging_city, parsed_table = refs.entity(lodging, 'Accommodations in ', 'NAME') if lodging != '-' else ([], '', False)
            if n == len(parsed.plan) and contract.round_trip and specification.origin is None:
                overnight_states.append(State.UNKNOWN)
            elif n == len(parsed.plan) and contract.round_trip and destination == specification.origin:
                overnight_states.append(State.PASS if lodging == '-' else State.FAIL)
            elif lodging == '-':
                overnight_states.append(State.FAIL)
            else:
                overnight_states.append(State.PASS if lodging_rows and lodging_city == destination else State.FAIL if parsed_table else State.UNKNOWN)
            if lodging != '-':
                entities.append(State.PASS if lodging_rows else State.FAIL if parsed_table else State.UNKNOWN)
                if stays and stays[-1][0] == lodging and stays[-1][1][-1] + 1 == n:
                    stays[-1][1].append(n)
                else:
                    stays.append((lodging, [n], lodging_rows))
                values = []
                for row in lodging_rows:
                    price, capacity = number(row['price']), number(row['maximum occupancy'])
                    units = ((facts.party + int(capacity) - 1) // int(capacity)) if facts.party and capacity and capacity == int(capacity) else None
                    values.append(price * units if price is not None and units else None)
                cost_interval(values)
            for field, prefix, name in (('breakfast', 'Restaurants in ', 'Name'), ('lunch', 'Restaurants in ', 'Name'),
                                        ('dinner', 'Restaurants in ', 'Name'), ('attraction', 'Attractions in ', 'Name')):
                value = day[field]
                if value == '-':
                    # No exemption from missing meals/activities is inferred from a transfer.
                    completeness.append(State.UNKNOWN)
                    continue
                items = value.split(';') if field == 'attraction' else [value]
                if field == 'attraction' and items[-1] == '':
                    items = items[:-1]
                for index, item in enumerate(items):
                    key = (n, field, index)
                    required_events.add(key)
                    rows, city, parsed_table = refs.entity(item, prefix, name)
                    item_cities[key] = city
                    entities.append(State.PASS if rows else State.FAIL if parsed_table else State.UNKNOWN)
                    diversity_states.append(State.PASS if rows else State.FAIL if parsed_table else State.UNKNOWN)
                    if rows:
                        entity_key = (prefix, rows[0][name], city)
                        if entity_key in selected_entities:
                            duplicates.append(entity_key)
                        selected_entities.add(entity_key)
                    # Endpoint city membership; detailed ordering is checked only with schedule.
                    completeness.append(State.PASS if rows and city in (origin, destination) else State.FAIL if rows else State.UNKNOWN)
                    if field != 'attraction':
                        if not rows:
                            cuisine_identified = False
                        else:
                            sets = [set(c.strip() for c in r['Cuisines'].split(',')) for r in rows]
                            cuisine_guaranteed |= set.intersection(*sets)
                            cuisine_possible |= set.union(*sets)
                        cost_interval([number(r['Average Cost']) * facts.party if number(r['Average Cost']) is not None and facts.party else None for r in rows])
        for lodging, nights, rows in stays:
            minimums = [number(r['minimum nights']) for r in rows]
            if not minimums or any(m is None or m != m.to_integral_value() for m in minimums):
                state = State.UNKNOWN
            elif len(nights) >= max(minimums):
                state = State.PASS
            elif len(nights) < min(minimums):
                state = State.FAIL
            else:
                state = State.UNKNOWN
            emit('minimum_stay', state, [f'lodging:{n}' for n in nights], f'{len(nights)} consecutive planned nights; public minima={[str(m) for m in minimums]}')
            for prohibition in facts.prohibitions:
                positive = 'Pets allowed' if prohibition == 'No pets' else 'Children under 10 allowed'
                permissions = [State.FAIL if prohibition in r['house_rules'].split(' & ') else State.PASS if positive in r['house_rules'].split(' & ') else State.UNKNOWN for r in rows]
                state = (State.FAIL if permissions and all(s == State.FAIL for s in permissions) else
                         State.PASS if permissions and all(s == State.PASS for s in permissions) else State.UNKNOWN)
                emit('house_permission', state, [f'lodging:{n}' for n in nights], f'Explicit prohibition={prohibition}; affirmative permission={positive}; absence is UNKNOWN')
        if not stays:
            emit('minimum_stay', State.UNKNOWN, [], 'No stays available to check')
        if facts.prohibitions and not stays:
            emit('house_permission', State.UNKNOWN, [], 'No identified lodging permissions')
        emit('overnights', aggregate(overnight_states), [f'lodging:{d["days"]}' for d in parsed.plan] + ['route'], 'Night-after-day at arrival city, no final overnight after round-trip return')
        emit('entities', aggregate(entities), [f'{kind}:{d["days"]}' for d in parsed.plan for kind in ('lodging', 'meals', 'activities')], 'Literal public name/city lookup, only declared terminal city punctuation normalization')
        emit('completeness', aggregate(completeness), ['route'] + [f'{kind}:{d["days"]}' for d in parsed.plan for kind in ('meals', 'activities')], 'Meals/activities listed and in daily endpoint cities; omissions are UNKNOWN, not automatically exempt')
        emit('diversity', State.FAIL if duplicates else State.UNKNOWN if not diversity_states or any(s != State.PASS for s in diversity_states) else State.PASS,
             [f'{kind}:{d["days"]}' for d in parsed.plan for kind in ('meals', 'activities')],
             f'No repeated named restaurant/attraction under explicit diversity contract; duplicate selections={duplicates}')
        for cuisine in facts.cuisines:
            state = State.PASS if cuisine in cuisine_guaranteed else State.FAIL if cuisine_identified and cuisine not in cuisine_possible else State.UNKNOWN
            emit('cuisine_coverage', state, [f'meals:{d["days"]}' for d in parsed.plan], f'Query cuisine={cuisine}, guaranteed vs possible public categories')
        if facts.ambiguous_room:
            emit('room_preference', State.UNKNOWN, [f'lodging:{d["days"]}' for d in parsed.plan], 'Entire rooms has no reliable unique room-type interpretation')
        # A complete temporal witness is required; no fabricated schedules for B0.
        keys = [(e.day, e.field, e.item) for e in schedule]
        timing = []
        if len(set(keys)) != len(keys) or set(keys) - required_events:
            timing.append(State.FAIL)
        if not required_events <= set(keys):
            timing.append(State.UNKNOWN)
        for event in schedule:
            if (type(event.day) is not int or type(event.start) is not int or type(event.end) is not int
                    or not 1 <= event.day <= len(routes) or not 0 <= event.start < event.end <= 1440):
                timing.append(State.FAIL)
                continue
            key = (event.day, event.field, event.item)
            origin, destination = routes[event.day - 1]
            if event.field == 'transportation':
                duration, fixed = transports.get(event.day, (None, None))
                timing.append(State.UNKNOWN if duration is None else State.PASS if event.end - event.start >= duration else State.FAIL)
                if fixed:
                    timing.append(State.PASS if (event.start, event.end) == fixed else State.FAIL)
            else:
                timing.append(State.PASS if event.city == item_cities.get(key) else State.FAIL)
                trips = [e for e in schedule if e.day == event.day and e.field == 'transportation']
                if origin != destination:
                    if len(trips) != 1:
                        timing.append(State.UNKNOWN)
                    else:
                        trip = trips[0]
                        timing.append(State.PASS if (event.city == origin and event.end <= trip.start) or (event.city == destination and event.start >= trip.end) else State.FAIL)
                else:
                    timing.append(State.PASS if event.city == origin else State.FAIL)
        for n in range(1, len(routes) + 1):
            events = sorted((e for e in schedule if e.day == n), key=lambda e: e.start)
            if any(a.end > b.start for a, b in zip(events, events[1:])):
                timing.append(State.FAIL)
        emit('timing', aggregate(timing), ['route'] + [f'{kind}:{d["days"]}' for d in parsed.plan for kind in ('transport', 'meals', 'activities')], 'Complete explicit event witness; nonoverlap, travel duration, city before/after transfer; no opening-hours or timezone guarantee')
        budget_state = State.UNKNOWN
        if facts.budget is not None and facts.party:
            if lower > facts.budget:
                budget_state = State.FAIL
            elif complete and upper <= facts.budget:
                budget_state = State.PASS
        emit('budget', budget_state, ['route'] + [f'{kind}:{d["days"]}' for d in parsed.plan for kind in ('transport', 'lodging', 'meals')],
             f'Contractual listed-cost ledger USD lower={lower}, upper={upper if complete else None}, complete={complete}; meals/flight per person, lodging units by public capacity, roads by explicit vehicle capacity; attractions/unlisted costs outside contract, not asserted free')
    return Verification(digest(query), digest(reference_text), checksum(parsed.plan), checksum(asdict(contract)), tuple(findings),
                        frozenset(required), str(lower), str(upper) if complete else None, complete and parsed.valid, specification,
                        schedule_sha256=checksum([asdict(e) for e in schedule]))


def compare(before: Verification, after: Verification):
    """Separate resolved constraints, partial improvement, full recovery, official status."""
    if (before.query_sha256, before.references_sha256, before.contract_sha256, before.required, before.version) != (after.query_sha256, after.references_sha256, after.contract_sha256, after.required, after.version):
        raise ValueError('Comparison requires identical query, references, contract and catalogue')
    def grouped(report):
        return {name: aggregate([f.state for f in report.findings if f.check == name and f.mandatory]) for name in report.required}
    old, new = grouped(before), grouped(after)
    resolved = tuple(sorted(c for c in old if old[c] == State.FAIL and new[c] == State.PASS))
    regressions = tuple(sorted(c for c in old if old[c] == State.PASS and new[c] != State.PASS))
    old_fail = sum(f.state == State.FAIL for f in before.findings)
    new_fail = sum(f.state == State.FAIL for f in after.findings)
    return dict(resolved_constraints=resolved, partial_improvement=new_fail < old_fail,
                regressions=regressions, operational_recovery=before.state == State.FAIL and after.state == State.PASS,
                final_operational_state=after.state.value, official_success='NOT_EVALUATED')
