"""TravelPlanner reference parsing, cloned for ``generalization/`` (no import of the thesis code).

Behaviour copied from the thesis sources so that the parity study compares rules,
not table parsing: ``TABLES``/``FLIGHT``/``reference_tables_v2`` (direct_plan.py),
``number`` (operational_verifier.py), ``PublicReferences``/``minutes``/``road``
(operational_verifier_v2.py) and ``numeric`` (rq0_v7_dag.py).
``tests/test_parity_io.py`` checks the clone on synthetic tables.
"""
import ast
from decimal import Decimal, InvalidOperation
import re

TABLES = {
    'Attractions in ': ('Name', 'Latitude', 'Longitude', 'Address', 'Phone', 'Website', 'City'),
    'Restaurants in ': ('Name', 'Average Cost', 'Cuisines', 'Aggregate Rating', 'City'),
    'Accommodations in ': ('NAME', 'price', 'room type', 'house_rules', 'minimum nights',
                           'maximum occupancy', 'review rate number', 'city'),
    'Flight from ': ('Flight Number', 'Price', 'DepTime', 'ArrTime', 'ActualElapsedTime',
                     'FlightDate', 'OriginCityName', 'DestCityName', 'Distance'),
}
FLIGHT = re.compile(
    r'Flight Number: (?P<number>[^,]+), from (?P<origin>.+?) to (?P<destination>.+?), '
    r'Departure Time: (?P<departure>\d{2}:\d{2}), Arrival Time: (?P<arrival>\d{2}:\d{2})')


def number(value):
    try:
        value = Decimal(value)
        return value if value.is_finite() and value >= 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def numeric(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result >= 0 else None
    except (InvalidOperation, TypeError):
        return None


def reference_tables_v2(text):
    """Description/Content literals and right-aligned pandas tables -> (tables, issues, empty)."""
    tables, issues, empty_sections = {}, [], {}
    try:
        sections = ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError):
        return {}, ['reference literal unsupported'], {}
    if not isinstance(sections, list):
        return {}, ['reference sections must be a list'], {}
    for index, section in enumerate(sections):
        if (not isinstance(section, dict) or set(section) != {'Description', 'Content'}
                or not all(isinstance(v, str) for v in section.values())):
            issues.append(f'section {index}: unsupported shape')
            continue
        description, content = section['Description'], section['Content']
        columns = next((cols for prefix, cols in TABLES.items() if description.startswith(prefix)), None)
        if columns is None:
            issues.append(f'section {index}: unsupported reference type')
            continue
        if description in tables:
            issues.append(f'section {index}: duplicate table')
            continue
        if description.startswith('Flight from ') and re.fullmatch(
                r'There is no flight from .+ to .+ on \d{4}-\d{2}-\d{2}\.', content):
            tables[description] = []
            empty_sections[description] = 'no_flight_listed'
            continue
        lines = content.splitlines()
        try:
            header = lines[0]
            ends, position = [], 0
            for column in columns:
                position = header.index(column, position) + len(column)
                ends.append(position)
            rows = []
            for line in lines[1:]:
                if not line.strip():
                    continue
                if all(token in ('...', '…') for token in line.split()) or len(line) > ends[-1]:
                    raise ValueError
                values = [line[start:end].strip() for start, end in zip([0, *ends[:-1]], ends)]
                if description.startswith('Restaurants in '):   # pandas keeps a numeric row index
                    values[0] = re.sub(r'^\d+\s+', '', values[0])
                if not all(values):
                    raise ValueError
                rows.append(dict(zip(columns, values)))
            if not rows:
                raise ValueError
            tables[description] = rows
        except (ValueError, IndexError):
            issues.append(f'section {index}: unsupported/truncated table')
    return tables, issues, empty_sections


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
                if (isinstance(section, dict) and set(section) == {'Description', 'Content'}
                        and all(isinstance(v, str) for v in section.values())):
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
