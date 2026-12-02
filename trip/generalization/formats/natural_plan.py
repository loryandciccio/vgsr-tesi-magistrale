"""NATURAL PLAN Trip Planning format layer: prompt text -> catalogs, golden plan -> cells.

The benchmark gives its context as natural language inside the prompt, not as
tables, so a format parser is needed (or an LLM table extraction). This parser is
deliberately template-light: it reads the direct-flight list first to learn the
city names, then attaches "N days" and "between day a and day b" to the city named
in the same sentence. Sentences it cannot attribute are reported, never guessed.

UNVERIFIED: written from the paper's examples; check it against the real file
before any use (field names, flight-list wording, multi-sentence variants).
"""
import re

FLIGHTS = re.compile(r'Here are the cities that have direct flights:\s*(?P<body>.+?)(?:\n\n|$)', re.S)
TOTAL = re.compile(r'visit (?P<cities>\d+) (?:\w+ )?cities for (?P<days>\d+) days')
# the export's own line and the dataset's lines: 'Visiting X', 'Visit X', 'Arriving in X and visit X'
PLAN_LINE = re.compile(r'\*\*Day (?P<a>\d+)-(?P<b>\d+):\*\* (?:Arriving in .+? and visit|Visit(?:ing)?) '
                       r'(?P<city>.+?) for (?P<n>\d+) days?\.')


def _problem(prompt):
    """The last task in the prompt (few-shot prompts repeat the template)."""
    marks = [m.start() for m in re.finditer(r'TASK:', prompt)]
    return prompt[marks[-1]:] if marks else prompt


def parse_prompt(prompt):
    text = _problem(prompt)
    issues = []
    m = FLIGHTS.search(text)
    pairs = []
    if m:
        for part in re.split(r',\s*|\n', m['body'].strip().rstrip('.')):
            directed = re.fullmatch(r'\s*from (.+?) to (.+?)\s*', part)
            ab = directed or re.fullmatch(r'\s*(.+?) and (.+?)\s*', part)
            if ab:
                pairs.append((ab[1], ab[2], bool(directed)))
            elif part.strip():
                issues.append(f'flight item not parsed: {part.strip()[:60]}')
    else:
        issues.append('no direct-flight list')
    names = sorted({c for a, b, _ in pairs for c in (a, b)}, key=len, reverse=True)
    cities = {}
    head = text[:m.start()] if m else text
    for sentence in re.split(r'(?<=\.)\s+', head):
        named = [c for c in names if re.search(rf'\b{re.escape(c)}\b', sentence)]
        days = re.search(r'(\d+) days?\b', sentence)
        window = re.search(r'(?:between|from|during) day (\d+) (?:and|to) day (\d+)', sentence, re.I)
        if TOTAL.search(sentence):
            continue
        if not (days or window):
            if re.search(r'\bday \d+', sentence, re.I):  # a day reference we cannot read: never silent
                issues.append(f'day reference not parsed: {sentence[:80]}')
            continue
        if len(named) != 1:
            issues.append(f'sentence not attributed to one city: {sentence[:80]}')
            continue
        row = cities.setdefault(named[0], dict(name=named[0], days=None, window_start=None, window_end=None))
        if window:
            row['window_start'], row['window_end'] = int(window[1]), int(window[2])
        elif days:
            row['days'] = int(days[1])
    flights = [dict(pair=f'{a}|{b}', a=a, b=b) for a, b, _ in pairs]
    flights += [dict(pair=f'{b}|{a}', a=b, b=a) for a, b, directed in pairs if not directed]  # "A and B": both ways
    missing = sorted(set(names) - set(cities))
    issues += [f'city without stay length: {c}' for c in missing]
    return dict(cities=list(cities.values()), flights=flights), issues


def oracle_extraction(prompt):
    """Requirement answers with verbatim evidence; used only by the offline stand-in model."""
    m = TOTAL.search(_problem(prompt))
    if not m:
        return {}
    return {'cities': {'value': int(m['cities']), 'evidence': m[0]}, 'days': {'value': int(m['days']), 'evidence': m[0]}}


def parse_plan(text):
    """Golden or predicted plan text -> cells (visit order only; days are derived)."""
    visits = [m['city'] for m in PLAN_LINE.finditer(text)]
    return {f'city[{k}]': c for k, c in enumerate(visits, 1)}


def record(raw, manifest):
    """Manifest ``parser`` hook: one dataset record -> catalogs, constants, gold, issues."""
    fields = manifest['data']
    prompt = raw[fields['query']]
    catalogs, issues = parse_prompt(prompt)
    gold = parse_plan(raw[fields['gold']]) if fields.get('gold') and raw.get(fields['gold']) else None
    raw.setdefault('_oracle_extraction', oracle_extraction(prompt))
    return dict(catalogs=catalogs, constants={}, gold=gold, issues=issues)


def evaluator_view(response):
    """(city, stay) sequence as the official evaluator rebuilds it, re-implemented from a static
    reading of evaluate_trip_planning.py (19/11/2026) to check our export offline. Note its
    flight pattern captures single-word city names only. The original script is authoritative."""
    total, visits, flights = None, [], []
    for line in response.split('\n'):
        m = re.search(r'European cities for (\d+) days', line)
        if m:
            total = int(m[1])
        v = re.search(r'\d+-\d+', line)
        if v:
            visits.append(v[0])
            if int(v[0].split('-')[1]) == total:
                break
        f = re.match(r'.*Day (\d+).*from (\w+) to (\w+)', line)
        if f:
            flights.append((int(f[1]), f[2], f[3]))
    if not visits or not flights:
        return []
    cities = [flights[0][1]] + [b for _, _, b in flights]
    days = [1] + [d for d, _, _ in flights] + [int(visits[-1].split('-')[1])]
    return [(c, days[i + 1] - days[i] + 1) for i, c in enumerate(cities)]
