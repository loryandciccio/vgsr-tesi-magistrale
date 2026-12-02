"""TravelPlanner I/O for the generic verifier: reference text -> catalogs, Day plan -> cells.

This is the benchmark *format* layer (parsing), not rules. It uses a clone of the
thesis parsers for the reference tables, flight strings and road strings
(``formats/travelplanner_tables.py``), so the parity study compares rules, not table
parsing, without importing the thesis code. No rule decision lives here.
"""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from formats.travelplanner_tables import FLIGHT, PublicReferences, numeric, road  # noqa: E402

PREFIXES = {'Accommodations in ': ('hotels', 'NAME'), 'Restaurants in ': ('restaurants', 'Name'),
            'Attractions in ': ('attractions', 'Name')}


def num(value):
    v = numeric(value)
    return float(v) if v is not None else None


def entity_key(text):
    """``Name, City`` split on the last comma, trailing period of the city dropped."""
    name, sep, city = text.strip().rpartition(', ')
    if not sep:
        return text.strip()
    return f'{name}, {city[:-1] if city.endswith(".") else city}'


def road_key(parsed):
    return f"{parsed['mode']}|{parsed['origin']}|{parsed['destination']}|{num(parsed['cost'])}|{parsed['duration']}"


def transport_key(text):
    text = text.strip()
    m = FLIGHT.fullmatch(text)
    if m:
        return f"flight|{m['number']}|{m['origin']}|{m['destination']}|{m['departure']}|{m['arrival']}"
    parsed = road(text)
    return road_key(parsed) if parsed else text


def catalogs(reference_text):
    refs = PublicReferences(reference_text)
    out = {'transport': [], 'hotels': [], 'restaurants': [], 'attractions': []}
    seen_transport = set()
    for section, rows in refs.tables.items():
        if section in refs.ambiguous:
            continue
        for prefix, (catalog, column) in PREFIXES.items():
            if section.startswith(prefix):
                city = section[len(prefix):]
                for r in rows:
                    row = dict(key=f'{r[column]}, {city}', city=city)
                    if catalog == 'hotels':
                        row.update(price=num(r['price']), room_type=r['room type'],
                                   min_nights=num(r['minimum nights']), max_occupancy=num(r['maximum occupancy']))
                    elif catalog == 'restaurants':
                        row.update(avg_cost=num(r['Average Cost']))
                    out[catalog].append(row)
        if section.startswith('Flight from '):
            for r in rows:
                k = (f"flight|{r['Flight Number']}|{r['OriginCityName']}|{r['DestCityName']}|"
                     f"{r['DepTime']}|{r['ArrTime']}")
                if (k, r['FlightDate']) not in seen_transport:
                    seen_transport.add((k, r['FlightDate']))
                    out['transport'].append(dict(key=k, mode='flight', origin=r['OriginCityName'],
                                                 dest=r['DestCityName'], date=r['FlightDate'],
                                                 price=num(r['Price']), unit=1))
    for section, contents in refs.sections.items():
        if section.startswith(('Self-driving from ', 'Taxi from ')) and len(contents) == 1:
            parsed = road(contents[0])
            if parsed and parsed['cost'] is not None:
                out['transport'].append(dict(key=road_key(parsed), mode=parsed['mode'], origin=parsed['origin'],
                                             dest=parsed['destination'], date=None, price=num(parsed['cost']),
                                             unit=5 if parsed['mode'] == 'self-driving' else 4))
    return out


def _missing(text):
    return text is None or str(text).strip() in ('', '-')


def cells(plan_days):
    """Export plan (list of Day dicts) -> generic cells. Keys follow the spec slot names."""
    out = {}
    for d, day in enumerate(plan_days, 1):
        city = day['current_city'].strip()
        leg = re.fullmatch(r'from (.+) to (.+)', city)
        out[f'from[{d}]'], out[f'to[{d}]'] = leg.groups() if leg else (city, city)
        t = day.get('transportation')
        out[f'transport[{d}]'] = None if _missing(t) else transport_key(t)
        for src, dst in (('accommodation', 'accommodation'), ('breakfast', 'breakfast'),
                         ('lunch', 'lunch'), ('dinner', 'dinner')):
            v = day.get(src)
            out[f'{dst}[{d}]'] = None if _missing(v) else entity_key(v)
            if dst in ('breakfast', 'lunch', 'dinner'):
                out[f'{dst}_city[{d}]'] = None if _missing(v) else entity_key(v).rpartition(', ')[2] or None
        items = [entity_key(a) for a in str(day.get('attraction') or '').split(';') if not _missing(a)]
        out[f'attractions[{d}]'] = items or None
    return out


def requirements(specification):
    from datetime import date, timedelta
    start = date.fromisoformat(specification['dates'][0])
    budget = specification.get('budget_usd')
    return dict(days=specification['days'], party=specification['party'],
                budget=num(budget) if budget is not None and specification.get('budget_qualifier') == 'requested_ceiling' else None,
                dates=[(start+timedelta(days=i)).isoformat() for i in range(specification['days'])])
