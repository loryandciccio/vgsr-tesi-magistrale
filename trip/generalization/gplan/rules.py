"""Declarative text rules: replace per-benchmark parser code with data a model can propose.

Extraction rules (context text -> catalog rows)::

    {"catalog": "flights", "within": "direct flights:(?P<w>.*)",      # optional region
     "pattern": "(?P<a>[A-Z][\\\\w ]*?) and (?P<b>[A-Z][\\\\w ]*?)(?=,|\\\\.|$)",
     "rows": [{"key": "{a}|{b}", "fields": {"a": "{a}", "b": "{b}"}},
              {"key": "{b}|{a}", "fields": {"a": "{b}", "b": "{a}"}}],
     "numbers": ["days"]}

A rule with ``"catalog": null`` only marks its matches as consumed (for spans that the
requirement extraction handles). Rows with the same key are merged (later fields fill or overwrite), so one rule can
give a city its stay and another its event window. Output rules (plan text -> cells)::

    {"pattern": "Fly from (?P<a>.+?) to (?P<b>.+?)\\\\.", "cells": {"city": "{a}"}, "first_only": true}

Reading rules may also read *derived* cells stated in the text (e.g. a stay's first and
last day, ``"numbers": [...]`` converts them); ``consistent`` then rejects a plan whose
stated values contradict the derivation.

Generic checks: every number in the context must be consumed by some match (numbers
carry the constraints), and every extracted value must occur in the text.
Regexes are data: they are compiled and matched, never executed as code.
"""
import re

_NUMBER = re.compile(r'\b\d+(?:\.\d+)?\b')


def _fill(template, groups):
    return template.format_map(groups) if isinstance(template, str) else template


def _num(v):
    try:
        return int(v) if re.fullmatch(r'-?\d+', str(v)) else float(v)
    except (TypeError, ValueError):
        return v


def default_row(rule, catalog, groups):
    """Without ``rows``: named groups called like the catalog fields fill those fields (key included)."""
    if rule.get('key') is not None or rule.get('fields'):
        return {'key': rule.get('key'), 'fields': rule.get('fields', {})}
    k = catalog['key']
    return {'key': '{' + k + '}' if k in groups else None,
            'fields': {f: '{' + f + '}' for f in catalog['fields'] if f in groups and f != k}}


def extract(text, rules, spec_catalogs):
    """-> (catalogs, report). Report: unconsumed numbers, ungrounded values, rule hit counts."""
    out = {name: {} for name in spec_catalogs}
    consumed, hits, ungrounded = [], [], []
    lists = []  # spans of text where a rule matched several items: their unmatched items are reported
    for n, rule in enumerate(rules):
        count = 0
        for region, offset, context in regions(text, rule.get('within')):
            spans = []
            for m in re.finditer(rule['pattern'], region, re.S):
                count += 1
                consumed.append((offset + m.start(), offset + m.end()))
                spans.append((offset + m.start(), offset + m.end()))
                groups = {**context, **{k: (v.strip() if isinstance(v, str) else v) for k, v in m.groupdict().items()
                                        if v is not None or k not in context}}
                _rows(rule, groups, m, out, spec_catalogs, text, n, ungrounded)
            if len(spans) >= 2:
                lists.append(spans)
        hits.append(count)
    unconsumed = [m.group() + ' @' + str(m.start()) for m in _NUMBER.finditer(text)
                  if not any(a <= m.start() < b for a, b in consumed)]
    catalogs = {}
    for name, rows in out.items():
        fields = spec_catalogs[name]['fields']
        catalogs[name] = [{f: r.get(f) for f in fields} for r in rows.values()]
    return catalogs, dict(rule_hits=hits, unconsumed_numbers=unconsumed, ungrounded=ungrounded,
                          unmatched_items=unmatched_items(text, lists, consumed))


def unmatched_items(text, lists, consumed):
    """Items of a list that no rule matched, e.g. "from A to B" among "A and B, C and D".

    A gap between two consecutive matches of the same rule is a list item when it is delimited by
    list separators (, ; or a line break) and contains no sentence end, so prose between matches of
    a rule (". You would like to ...") is never reported.
    """
    out = []
    for spans in lists:
        for (_, a), (b, _) in zip(spans, spans[1:]):
            gap = text[a:b]
            m = re.fullmatch(r'\s*[,;\n]\s*(.*?)\s*[,;\n]\s*', gap, re.S)
            if not m or re.search(r'[.!?](\s|$)', gap):
                continue
            for item in re.split(r'\s*[,;\n]\s*', m.group(1)):
                pos = text.find(item, a, b)
                if item and len(item) > 2 and not any(x < pos + len(item) and pos < y for x, y in consumed) \
                        and item not in out:
                    out.append(item)
    return out


def regions(text, within):
    """Where a rule's pattern applies: the whole text, or each region anchored by ``within``.

    ``within`` anchors a sentence: the region is the whole sentence (or line) that contains the
    match, so the pattern may come before or after the anchor in that sentence. A group named
    ``region`` sets the region explicitly instead. The other named groups of ``within`` (e.g. the
    city a sentence is about) are available to the rule's templates.
    """
    if not within:
        return [(text, 0, {})]
    out = []
    compiled = re.compile(within, re.S)
    names = list(compiled.groupindex)
    region_group = 'region' if 'region' in names else 0
    for w in compiled.finditer(text):
        if w.group(region_group) is None:
            continue
        context = {k: v.strip() for k, v in w.groupdict().items() if k != region_group and v is not None}
        if region_group == 'region':
            start, end = w.start('region'), w.end('region')
        elif w.group(0).rstrip().endswith(':'):  # a header: the region is the section it introduces
            start, end = w.start(), _section_end(text, w.end())
        else:
            start, end = _sentence_bounds(text, w.start(), w.end())
        out.append((text[start:end], start, context))
    return out


_BOUNDARY = re.compile(r'[.!?](?=\s)|\n')


def _section_end(text, at):
    """End of the paragraph that follows a header: the next blank line, or the end of the text."""
    m = re.search(r'\n\s*\n', text[at:].lstrip('\n'))
    skipped = len(text[at:]) - len(text[at:].lstrip('\n'))
    return at + skipped + m.start() if m else len(text)


def _sentence_bounds(text, start, end):
    """Start and end of the sentence(s) or line(s) covering ``text[start:end]``."""
    before = [m.end() for m in _BOUNDARY.finditer(text, 0, start)]
    after = _BOUNDARY.search(text, max(end - 1, start))
    return (before[-1] if before else 0), (after.end() if after else len(text))


def _rows(rule, groups, m, out, spec_catalogs, text, n, ungrounded):
    """Write the catalog rows of one match (rows with the same key are merged)."""
    if rule.get('catalog') is None:  # span handled elsewhere (e.g. by requirement extraction)
        return
    catalog = spec_catalogs[rule['catalog']]
    for spec_row in rule.get('rows') or [default_row(rule, catalog, groups)]:
        key = _fill(spec_row['key'], groups)
        row = out[rule['catalog']].setdefault(key, {catalog['key']: key})
        for field, template in spec_row.get('fields', {}).items():
            value = _fill(template, groups)
            if field in rule.get('numbers', []):
                value = _num(value)
            if isinstance(value, str) and value.lower() not in text.lower() and '{' not in str(template):
                ungrounded.append(f'rule {n}: {field}={value!r}')
            row[field] = value


def read_output(text, rules):
    """Plan text -> cells, numbering each slot by order of appearance."""
    cells, counters, first_done = {}, {}, set()
    for line in text.splitlines():
        for n, rule in enumerate(rules):
            for m in re.finditer(rule['pattern'], line):
                groups = {k: (v.strip() if isinstance(v, str) else v) for k, v in m.groupdict().items()}
                if rule.get('first_only') and n in first_done:
                    continue
                for slot, template in rule['cells'].items():
                    counters[slot] = counters.get(slot, 0) + 1
                    value = _fill(template, groups)
                    cells[f'{slot}[{counters[slot]}]'] = _num(value) if slot in rule.get('numbers', []) else value
                first_done.add(n)
    return cells


def record(raw, manifest):
    """Generic manifest ``parser``: uses ``manifest['extract']`` and ``manifest['read_gold']`` rules."""
    from .benchmark import _load_spec
    from pathlib import Path
    fields = manifest['data']
    spec = _load_spec(manifest['spec'], Path(manifest.get('_base', '.')))
    text = raw[fields.get('context') or fields['query']]
    catalogs, report = extract(text, manifest['extract'], spec['catalogs'])
    gold = None
    if fields.get('gold') and raw.get(fields['gold']) is not None and manifest.get('read_gold'):
        gold = read_output(str(raw[fields['gold']]), manifest['read_gold'])
    issues = [f'unconsumed number {u}' for u in report['unconsumed_numbers']] + report['ungrounded']
    return dict(catalogs=catalogs, constants={}, gold=gold, issues=issues)


def fill_tail(spec, catalogs, reqs, cells):
    """Plans of variable length: decided cells after the last one read are deliberately empty.

    A plan text lists its steps in order; a shorter plan (e.g. fewer meetings than the
    possible ones) leaves the remaining indexed cells of a slot empty (None). A slot never
    read at all is left missing, so a reading rule that fails is still detected.
    """
    out = dict(cells)
    for name, slot in spec.slots.items():
        if slot.derive is not None or slot.dim is None:
            continue
        read = [int(c.split('[')[1].rstrip(']')) for c in cells if c.split('[')[0] == name and '[' in c]
        if not read:
            continue
        for i in spec.indices(name, catalogs, reqs):
            if i > max(read):
                out.setdefault(f'{name}[{i}]', None)
    return out


def consistent(spec, catalogs, reqs, cells):
    """Derive from the decided cells only; -> (plan, contradictions of stated derived cells)."""
    from .induce import _with_derivations
    cells = fill_tail(spec, catalogs, reqs, cells)
    decided = {c: v for c, v in cells.items() if c.split('[')[0] in spec.slots
               and spec.slots[c.split('[')[0]].derive is None}
    plan = _with_derivations(spec, catalogs, reqs, decided)
    wrong = [c for c, v in cells.items() if c in plan and c not in decided and plan[c] != v]
    return plan, wrong
