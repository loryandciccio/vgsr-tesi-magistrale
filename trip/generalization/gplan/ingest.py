"""Generic context ingestion: whatever reference information a dataset gives -> catalogs.

Two declarative steps, both configured in the benchmark manifest:

1. ``parse_context``: turn the raw context into named tables of records. Supported
   shapes are detected, not configured: a JSON object of record lists, a JSON list
   of records, a list of ``{Description, Content}`` sections (TravelPlanner-like)
   whose contents are CSV, Markdown tables, JSON or plain text, or a single CSV or
   Markdown table. Unknown text is kept as a ``text`` record, never dropped silently.
2. ``map_catalogs``: rules ``{match: regex on table name, catalog, key: template,
   fields: {new: template}, numbers: [...]}`` merge tables into the spec catalogs;
   named groups of the regex become fields (e.g. the city in "Restaurants in Rome").

``infer_schema`` describes the result (fields, numeric fields, unique columns) so a
model can be asked to write the spec from it (see ``induce``).
"""
import csv
import io
import json
import re


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    if not isinstance(value, str):
        return value
    text = value.strip().replace('$', '')
    if re.fullmatch(r'-?\d{1,3}(,\d{3})+(\.\d+)?', text):
        text = text.replace(',', '')
    try:
        return int(text) if re.fullmatch(r'-?\d+', text) else float(text)
    except ValueError:
        return value


def _markdown(text):
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    if len(lines) < 2 or not all(l.startswith('|') for l in lines) or not re.fullmatch(r'\|[\s:\-|]+\|', lines[1]):
        return None
    split = lambda l: [c.strip() for c in l.strip('|').split('|')]  # noqa: E731
    header = split(lines[0])
    return [dict(zip(header, split(l))) for l in lines[2:]]


def _csv(text):
    lines = text.strip().splitlines()
    if len(lines) < 2 or ',' not in lines[0]:
        return None
    rows = list(csv.DictReader(io.StringIO(text.strip())))
    width = len(rows[0]) if rows else 0
    if not rows or any(len(r) != width or None in r for r in rows):
        return None
    return rows


def _json(text):
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _table(content):
    """Records from one section content, or None."""
    if isinstance(content, list) and all(isinstance(r, dict) for r in content):
        return content
    if isinstance(content, str):
        parsed = _json(content)
        if isinstance(parsed, list) and all(isinstance(r, dict) for r in parsed):
            return parsed
        return _markdown(content) or _csv(content)
    return None


def parse_context(context):
    """Raw context -> ({table name: [records]}, [issues])."""
    issues = []
    if isinstance(context, str):
        parsed = _json(context)
        if parsed is None:
            try:
                import ast
                parsed = ast.literal_eval(context)  # safe literal parser, never code execution
            except (ValueError, SyntaxError):
                parsed = None
        if parsed is None:
            rows = _markdown(context) or _csv(context)
            return ({'table': rows} if rows else {'text': [dict(text=context)]}), ([] if rows else ['unstructured_text'])
        context = parsed
    if isinstance(context, dict):
        tables = {}
        for name, content in context.items():
            rows = _table(content)
            if rows is None:
                tables[name] = [dict(text=content if isinstance(content, str) else json.dumps(content))]
                issues.append(f'{name}: kept as text')
            else:
                tables[name] = rows
        return tables, issues
    if isinstance(context, list) and all(isinstance(s, dict) and set(s) == {'Description', 'Content'} for s in context):
        tables = {}
        for s in context:
            name = s['Description']
            rows = _table(s['Content'])
            if name in tables:
                issues.append(f'{name}: duplicate section ignored')
                continue
            tables[name] = rows if rows is not None else [dict(text=s['Content'])]
            if rows is None:
                issues.append(f'{name}: kept as text')
        return tables, issues
    if isinstance(context, list) and all(isinstance(r, dict) for r in context):
        return {'table': context}, issues
    return {'text': [dict(text=str(context))]}, ['unsupported_context_shape']


class _Fields(dict):
    def __missing__(self, key):
        raise KeyError(key)


def map_catalogs(tables, rules, spec_catalogs):
    """Tables -> spec catalogs by declarative rules; unmatched tables are reported."""
    out = {name: [] for name in spec_catalogs}
    unmatched = []
    for table, rows in tables.items():
        rule, match = None, None
        for r in rules:
            match = re.fullmatch(r['match'], table)
            if match:
                rule = r
                break
        if rule is None:
            unmatched.append(table)
            continue
        groups = match.groupdict()
        for row in rows:
            values = _Fields({**row, **groups})
            record = {}
            for field, template in rule.get('fields', {}).items():
                record[field] = template.format_map(values) if isinstance(template, str) else template
            for field in spec_catalogs[rule['catalog']]['fields']:
                if field not in record and field in values:
                    record[field] = values[field]
            key_field = spec_catalogs[rule['catalog']]['key']
            record[key_field] = rule['key'].format_map(values) if 'key' in rule else record.get(key_field)
            for field in rule.get('numbers', []):
                record[field] = _number(record.get(field))
            for field in rule.get('lists', []):
                v = record.get(field)
                record[field] = v if isinstance(v, list) else [x.strip() for x in str(v or '').split(';') if x.strip()]
            out[rule['catalog']].append(record)
    return out, unmatched


def infer_schema(tables, sample=3):
    """Per table: fields, numeric fields, columns with unique values (key candidates), samples."""
    schema = {}
    for name, rows in tables.items():
        fields = sorted({k for r in rows for k in r})
        numeric = [f for f in fields if rows and all(isinstance(_number(r.get(f)), (int, float)) for r in rows)]
        unique = [f for f in fields if rows and len({json.dumps(r.get(f), sort_keys=True) for r in rows}) == len(rows)]
        schema[name] = dict(rows=len(rows), fields=fields, numeric=numeric, key_candidates=unique, sample=rows[:sample])
    return schema


def ground_actions(objects, schemas):
    """STRIPS-style grounding: action schemas x objects -> catalog rows {name, pre, add, del}.

    A schema: {"name": "stack {x} {y}", "params": ["x", "y"], "pre": [...], "add": [...],
    "del": [...], "distinct": true}. Facts are strings with the same placeholders.
    """
    from itertools import product
    rows = []
    for schema in schemas:
        params = schema.get('params', [])
        for combo in product(objects, repeat=len(params)):
            if schema.get('distinct', True) and len(set(combo)) < len(combo):
                continue
            b = dict(zip(params, combo))
            fill = lambda xs: sorted({x.format(**b) for x in xs})  # noqa: E731
            rows.append(dict(name=schema['name'].format(**b), pre=fill(schema.get('pre', [])),
                             add=fill(schema.get('add', [])), **{'del': fill(schema.get('del', []))}))
    return rows
