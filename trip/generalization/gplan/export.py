"""Declarative export: plan cells -> the output format a benchmark's evaluator expects.

Template (in the manifest)::

    {"format": "text", "header": "Travel Plan:", "per": "day", "separator": "\\n\\n",
     "block": "Day {i}:\\nCurrent City: {current_city}\\n...", "skip_empty": false,
     "list_join": "; ", "empty": "-", "footer": ""}

``{slot}`` is the slot value at the block index, ``{i}`` the index; scalar slots and
requirements are available in every block. Also ``{slot.field}`` (a catalog field of a ref
slot), ``{next.slot}`` / ``{prev.slot}`` (the neighbouring step, also ``{next.slot.field}``),
and optional parts ``[[ ... ]]``, written only if every placeholder inside has a value (e.g.
a transition line that the last step does not have). With ``"format": "json"`` the export is
``{cell: value}`` (or ``{"plan": [ {slot: value} per index ]}`` when ``per`` is given).
``block_first`` and ``block_last`` (optional) replace ``block`` for the first and the last
written step, for formats that open or close a plan differently.
"""
import re
from string import Formatter

TEMPLATE_KEYS = {'format', 'per', 'header', 'footer', 'block', 'block_first', 'block_last', 'separator',
                 'empty', 'list_join', 'skip_empty'}

from .dsl import UNKNOWN_VALUE, key, normalize


def _value(spec, slot, value):
    """Same normalisation as the verifier: list slots may arrive as "a; b". A derived value
    left unknown (the recorded marker) is written as empty, never as the marker."""
    if value == UNKNOWN_VALUE:
        return None
    if spec.slots[slot].many and isinstance(value, str):
        value = value.split(';')
    if isinstance(value, str):  # keep layout (e.g. a trailing newline); only blank means empty
        return None if value.strip() in ('', '-') else value
    return normalize(value)


def _show(value, template):
    if value is None or value == []:
        return template.get('empty', '-')
    if isinstance(value, list):
        return template.get('list_join', '; ').join(str(v) for v in value)
    return str(value)


class _Keep(dict):
    def __missing__(self, k):
        return '{' + k + '}'


def export(spec, catalogs, reqs, plan, template=None):
    template = dict(template or {'format': 'json'})
    for part in ('header', 'footer'):  # may name requirements, e.g. {days}
        if part in template:
            template[part] = template[part].format_map(_Keep(reqs))
    scalars = {s: _value(spec, s, plan.get(s)) for s, slot in spec.slots.items() if slot.dim is None}
    if template.get('per') is None:
        if template['format'] == 'json':
            return {c: _value(spec, c.split('[')[0], plan.get(c)) for c in spec.cells(catalogs, reqs)}
        values = {s: _show(v, template) for s, v in scalars.items()}
        return template.get('header', '') + template['block'].format(**values) + template.get('footer', '')
    dim = template['per']
    n = spec.ctx(catalogs, reqs, {}).size(dim)
    slots = [s for s, slot in spec.slots.items() if slot.dim == dim]
    shown = {f for _, f, _, _ in Formatter().parse(template['block']) if f} & set(slots)
    rows = []
    for i in range(1, n + 1):
        row = {s: _value(spec, s, plan.get(key(s, i))) for s in slots}
        if template.get('skip_empty') and all(row[s] in (None, []) for s in shown):  # only printed slots
            continue
        rows.append((i, row))
    if template['format'] == 'json':
        return dict(plan=[dict(index=i, **row) for i, row in rows], **scalars)
    every = {i: {s: _value(spec, s, plan.get(key(s, i))) for s in slots} for i in range(1, n + 1)}
    ctx = spec.ctx(catalogs, reqs, plan)

    def resolve(name, i):
        if name == 'i':
            return i
        step, parts = i, name.split('.')
        if parts[0] in ('next', 'prev') and len(parts) > 1:
            step, parts = i + (1 if parts[0] == 'next' else -1), parts[1:]
            if not 1 <= step <= n:
                return None
        head = parts[0]
        if head in every.get(step, {}) or (head in slots):
            value = every.get(step, {}).get(head)
        elif head in scalars:
            value = scalars[head]
        elif head in reqs:
            value = reqs[head]
        else:
            raise KeyError(f'unknown placeholder {{{name}}}; available: i, {sorted(set(slots) | set(scalars) | set(reqs))}, '
                           f'slot.field (catalog field of a ref slot), next.slot, prev.slot')
        if len(parts) == 2:
            slot = spec.slots.get(head)
            if slot is None or slot.catalog is None:
                raise KeyError(f'{{{name}}}: {head!r} is not a ref slot with a catalog')
            rows_ = ctx.lookup(slot.catalog, value) if value is not None else []
            value = rows_[0].get(parts[1]) if len(rows_) == 1 else None
        return value

    def fill(text, i):
        def optional(m):
            names = re.findall(r'{([\w.]+)}', m.group(1))
            if any(resolve(nm, i) in (None, []) for nm in names):
                return ''
            return fill(m.group(1), i)
        text = re.sub(r'\[\[(.*?)\]\]', optional, text, flags=re.S)
        return re.sub(r'{([\w.]+)}', lambda m: _show(resolve(m.group(1), i), template), text)

    def block_for(k):  # optional variants for the first and the last written step
        if k == 0 and template.get('block_first'):
            return template['block_first']
        if k == len(rows) - 1 and template.get('block_last'):
            return template['block_last']
        return template['block']
    blocks = [fill(block_for(k), i) for k, (i, row) in enumerate(rows)]
    return template.get('header', '') + template.get('separator', '\n').join(blocks) + template.get('footer', '')


def roundtrip(spec, catalogs, reqs, plan, template, read_rules, delivery=None):
    """Does the exported text encode exactly this plan? (A5 final audit F-08, F-09; A5-C-06)

    Two independent readings of the delivered text, both required for ``ok``:

    * ``rules``: read back with the benchmark's answer rules (``rules.read_output``),
      every derived cell recomputed from the decided cells read (``rules.consistent``);
      same decided cells as ``plan``, no stated derived value contradicting the derivation;
    * ``evaluator``: when the manifest names a ``delivery`` check, the benchmark's own
      reading of an answer (``view(text)``, a re-implementation of its evaluator's parser)
      must equal what this plan should read as (``expect(spec, catalogs, reqs, plan)``).
      A permissive internal parser cannot pass a text the evaluator would read otherwise.

    Returns ``dict(ok, contradictions, differing, evaluator_ok)``; ``evaluator_ok`` is None
    when the benchmark has no delivery check. A certificate is about the plan; this
    tells whether the delivered text is that plan.
    """
    import json as _json
    from .kernel.values import typed_equal
    from .rules import consistent, read_output
    text = export(spec, catalogs, reqs, plan, template)
    text = text if isinstance(text, str) else _json.dumps(text)
    back = read_output(text, read_rules)
    derived, wrong = consistent(spec, catalogs, reqs, back)

    def decided(cells):
        return {c: v for c, v in cells.items() if c.split('[')[0] in spec.slots
                and spec.slots[c.split('[')[0]].derive is None and v is not None}
    a, b = decided(plan), decided(derived)
    differing = sorted(c for c in set(a) | set(b) if not typed_equal(a.get(c), b.get(c)))
    evaluator_ok = None
    if delivery is not None:
        view, expect = delivery
        try:
            want = expect(spec, catalogs, reqs, plan)
            evaluator_ok = bool(want) and view(text) == want
        except Exception:      # an unreadable plan or answer is not delivered
            evaluator_ok = False
    return dict(ok=not wrong and not differing and evaluator_ok is not False, contradictions=sorted(wrong),
                differing=differing, evaluator_ok=evaluator_ok)
