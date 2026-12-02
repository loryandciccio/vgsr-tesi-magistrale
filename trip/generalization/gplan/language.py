"""Reference of the spec language, as sent to the model during onboarding, and arity checks.

One source of truth: the operator table below is checked against ``dsl.OPS`` by the
tests, is used by ``Spec.check`` to reject malformed expressions with a precise
message (signature + example), and is rendered into the guide the model receives.

The worked example is a toy written for this purpose (stocking shelves): it shows
how a plan is modelled (one cell per step, derived cells, a relation between
consecutive steps, a budget, an optional objective) without hinting at any real
benchmark.
"""
NAME = 'name'      # a bare string naming a slot, requirement, dimension, catalog, field or variable
EXPR = 'expr'      # any expression

# op: (positional argument kinds, variadic kind or None, minimum count, returns, example)
OPERATORS = {
    'const': (('value',), None, 1, 'the literal value (needed for strings)', ['const', 'red']),
    'req': ((NAME,), None, 1, 'value of a requirement', ['req', 'budget']),
    'given': ((NAME,), None, 1, 'true iff the requirement is stated', ['given', 'budget']),
    'var': ((NAME,), None, 1, 'value of a bound variable', ['var', 'i']),
    'size': ((NAME,), None, 1, 'size of a dimension', ['size', 'shelf']),
    'is_first': ((NAME,), None, 1, 'true iff the variable is 1', ['is_first', 'i']),
    'is_last': ((NAME, NAME), None, 2, 'true iff the variable is the last index of the dimension',
                ['is_last', 'i', 'shelf']),
    'cell': ((NAME, EXPR), None, 1, 'value of a plan cell; indexed slots need one index (from 1)',
             ['cell', 'product', ['var', 'i']]),
    'row': ((EXPR,), None, 1, 'catalog row named by a ref cell', ['row', ['cell', 'product', ['var', 'i']]]),
    'rows': ((EXPR,), None, 1, 'catalog rows named by a list (many) cell', ['rows', ['cell', 'extras', ['var', 'i']]]),
    'get': ((EXPR, NAME), None, 2, 'field of a row (or of each row of a list)',
            ['get', ['row', ['cell', 'product', ['var', 'i']]], 'price']),
    'sum_field': ((EXPR, NAME), None, 2, 'sum of a field over a list of rows',
                  ['sum_field', ['rows', ['cell', 'extras', ['var', 'i']]], 'price']),
    'default': ((EXPR, EXPR), None, 2, 'first value, or the second if the first is empty',
                ['default', ['get', ['row', ['cell', 'product', ['var', 'i']]], 'price'], 0]),
    'filled': ((EXPR,), None, 1, 'true iff the value is not empty', ['filled', ['cell', 'product', ['var', 'i']]]),
    'size_of': ((EXPR,), None, 1, 'number of items of a value (0 if empty)', ['size_of', ['cell', 'extras', ['var', 'i']]]),
    'grounded': ((EXPR,), 'filter', 1, 'every value of the ref cell names exactly one row matching the filters '
                 '[field, expr]', ['grounded', ['cell', 'product', ['var', 'i']], ['category', ['const', 'food']]]),
    'add': ((EXPR, EXPR), EXPR, 2, 'sum of numbers', ['add', ['var', 'i'], 1]),
    'sub': ((EXPR, EXPR), EXPR, 2, 'difference', ['sub', ['var', 'i'], 1]),
    'mul': ((EXPR, EXPR), EXPR, 2, 'product', ['mul', ['req', 'shelves'], 2]),
    'eq': ((EXPR, EXPR), None, 2, 'equal', ['eq', ['req', 'shelves'], 3]),
    'neq': ((EXPR, EXPR), None, 2, 'different', ['neq', ['var', 'i'], 1]),
    'lt': ((EXPR, EXPR), None, 2, 'less than', ['lt', ['var', 'i'], 3]),
    'le': ((EXPR, EXPR), None, 2, 'less or equal', ['le', ['cell', 'price', ['var', 'i']], 10]),
    'gt': ((EXPR, EXPR), None, 2, 'greater than', ['gt', ['var', 'i'], 1]),
    'ge': ((EXPR, EXPR), None, 2, 'greater or equal', ['ge', ['req', 'budget'], 0]),
    'and': ((EXPR,), EXPR, 1, 'all true', ['and', ['gt', ['var', 'i'], 1], ['lt', ['var', 'i'], 5]]),
    'or': ((EXPR,), EXPR, 1, 'any true', ['or', ['is_first', 'i'], ['filled', ['cell', 'product', ['var', 'i']]]]),
    'not': ((EXPR,), None, 1, 'negation', ['not', ['is_first', 'i']]),
    'implies': ((EXPR, EXPR), None, 2, 'if the first holds, the second must hold',
                ['implies', ['filled', ['cell', 'product', ['var', 'i']]], ['le', ['cell', 'price', ['var', 'i']], 10]]),
    'if': ((EXPR, EXPR, EXPR), None, 3, 'second if the first holds, else third', ['if', ['is_first', 'i'], 0, 1]),
    'in': ((EXPR, EXPR), EXPR, 2, 'first value equals one of the others',
           ['in', ['get', ['row', ['cell', 'product', ['var', 'i']]], 'category'], ['const', 'food'], ['const', 'toys']]),
    'forall': ((NAME, NAME, EXPR), None, 3, 'true iff the expression holds for every index of the dimension',
               ['forall', 'j', 'shelf', ['filled', ['cell', 'product', ['var', 'j']]]]),
    'exists': ((NAME, NAME, EXPR), None, 3, 'true iff it holds for some index',
               ['exists', 'j', 'shelf', ['eq', ['cell', 'price', ['var', 'j']], 0]]),
    'sum': ((NAME, NAME, EXPR), None, 3, 'sum over the indices of a dimension (empty counts 0)',
            ['sum', 'j', 'shelf', ['default', ['cell', 'price', ['var', 'j']], 0]]),
    'count': ((NAME, NAME, EXPR), None, 3, 'number of indices where the expression is true',
              ['count', 'j', 'shelf', ['filled', ['cell', 'product', ['var', 'j']]]]),
    'forall_rows': ((NAME, NAME, EXPR), None, 3, 'true iff the expression holds for every row of a catalog; '
                    'the variable is the row, read fields with ["get", ["var", v], field]',
                    ['forall_rows', 'r', 'products', ['ge', ['get', ['var', 'r'], 'price'], 0]]),
    'exists_rows': ((NAME, NAME, EXPR), None, 3, 'true iff some row of a catalog satisfies the expression '
                    '(e.g. a listed connection between two steps); the variable is the row',
                    ['exists_rows', 'p', 'pairs', ['and',
                     ['eq', ['get', ['var', 'p'], 'left'], ['get', ['row', ['cell', 'product', ['var', 'i']]], 'category']],
                     ['eq', ['get', ['var', 'p'], 'right'],
                      ['get', ['row', ['cell', 'product', ['add', ['var', 'i'], 1]]], 'category']]]]),
    'distinct': ((NAME, NAME, EXPR), EXPR, 3, 'no repeated value over the indices of a dimension',
                 ['distinct', 'j', 'shelf', ['cell', 'product', ['var', 'j']]]),
    'run_length': ((NAME, EXPR), None, 2, 'length of the run of equal values of an indexed slot around an index',
                   ['run_length', 'product', ['var', 'i']]),
    'known': ((EXPR,), None, 1, 'true iff the value is decided', ['known', ['cell', 'product', ['var', 'i']]]),
    'known_or': ((EXPR, EXPR), None, 2, 'value, or the second if undecided or empty',
                 ['known_or', ['cell', 'price', ['var', 'i']], 0]),
    'unknown': ((), None, 0, 'the undecided value', ['unknown']),
    'ceil_div': ((EXPR, EXPR), None, 2, 'integer division rounded up', ['ceil_div', ['req', 'shelves'], 2]),
    'nth': ((EXPR, EXPR), None, 2, 'n-th item of a list (from 1)', ['nth', ['cell', 'extras', ['var', 'i']], 1]),
    'union': ((EXPR,), EXPR, 1, 'set union of lists', ['union', ['cell', 'extras', ['var', 'i']], ['const', ['x']]]),
    'minus': ((EXPR,), EXPR, 1, 'first list without the others', ['minus', ['cell', 'extras', ['var', 'i']], ['const', ['x']]]),
    'subset': ((EXPR, EXPR), None, 2, 'first list contained in the second',
               ['subset', ['cell', 'extras', ['var', 'i']], ['const', ['x', 'y']]]),
    'disjoint': ((EXPR, EXPR), None, 2, 'no common item', ['disjoint', ['cell', 'extras', ['var', 'i']], ['const', ['x']]]),
    'concat': ((), EXPR, 0, 'text concatenation', ['concat', ['const', 'shelf '], ['var', 'i']]),
}


def signature(op):
    fixed, variadic, _, _, _ = OPERATORS[op]
    parts = [op] + list(fixed) + ([f'{variadic}...'] if variadic else [])
    return '[' + ', '.join(parts) + ']'


def arity_error(op, args):
    """Message for a call with the wrong shape, or None."""
    fixed, variadic, minimum, _, example = OPERATORS[op]
    n = len(args)
    if n < minimum or (variadic is None and n > len(fixed)):
        return f'{op!r} takes {signature(op)}, got {n} argument(s), example: {example}'
    for kind, a in zip(list(fixed) + [variadic] * max(0, n - len(fixed)), args):
        if kind == NAME and not isinstance(a, str):
            return f'{op!r}: argument {a!r} must be a bare name (string) in {signature(op)}, example: {example}'
        if kind == 'filter' and not (isinstance(a, list) and len(a) == 2 and isinstance(a[0], str)):
            return f'{op!r}: filter {a!r} must be [field, expr], example: {example}'
    return None


EXAMPLE_SPEC = {
    'name': 'shelf_stocking',
    'description': 'Put one product on each shelf: products must be on sale, the categories of two neighbouring '
                   'shelves must be a listed pair, no product twice, total price within the budget; cheapest is best.',
    'requirements': {
        'shelves': {'type': 'number', 'description': 'number of shelves to fill'},
        'budget': {'type': 'number', 'description': 'maximum total price'},
    },
    'catalogs': {'products': {'key': 'name', 'fields': ['name', 'category', 'price', 'on_sale']},
                 # rows identified by two values: a composite key field, filled by the extraction rules as "{left}|{right}"
                 'pairs': {'key': 'id', 'fields': ['id', 'left', 'right']}},
    'dims': {'shelf': ['req', 'shelves']},
    'slots': {
        'product': {'dim': 'shelf', 'kind': 'ref', 'catalog': 'products', 'description': 'product on shelf i'},
        'price': {'dim': 'shelf', 'kind': 'number', 'description': 'price of that product (derived)',
                  'derive': ['get', ['row', ['cell', 'product', ['var', 'i']]], 'price']},
    },
    'constraints': [
        {'id': 'stocked', 'forall': [['i', 'shelf']], 'label': 'shelf {i} is filled',
         'check': ['filled', ['cell', 'product', ['var', 'i']]]},
        {'id': 'on_sale', 'forall': [['i', 'shelf']], 'label': 'product of shelf {i} exists and is on sale',
         'check': ['grounded', ['cell', 'product', ['var', 'i']], ['on_sale', ['const', 'yes']]]},
        {'id': 'neighbours', 'forall': [['i', 'shelf']], 'where': ['not', ['is_last', 'i', 'shelf']],
         'label': 'the categories of shelves {i} and the next one are a listed pair',
         'check': ['exists_rows', 'p', 'pairs', ['and',
                   ['eq', ['get', ['var', 'p'], 'left'], ['get', ['row', ['cell', 'product', ['var', 'i']]], 'category']],
                   ['eq', ['get', ['var', 'p'], 'right'],
                    ['get', ['row', ['cell', 'product', ['add', ['var', 'i'], 1]]], 'category']]]]},
        {'id': 'no_repeat', 'label': 'no product twice',
         'check': ['distinct', 'j', 'shelf', ['cell', 'product', ['var', 'j']]]},
        {'id': 'budget', 'label': 'total price within the budget',
         'check': ['le', ['sum', 'j', 'shelf', ['default', ['cell', 'price', ['var', 'j']], 0]], ['req', 'budget']]},
    ],
    'objective': {'sense': 'min', 'label': 'total price',
                  'value': ['sum', 'j', 'shelf', ['default', ['cell', 'price', ['var', 'j']], 0]]},
}

RULES = [
    'Every expression is a JSON array [operator, arguments...]; never write infix or function-call text.',
    'Strings inside expressions are written ["const", "text"]; numbers, true, false and null are plain JSON.',
    'Bare names (slot, requirement, dimension, catalog, field, variable) are plain strings in the positions '
    'marked "name" of the signatures.',
    'A plan is a set of cells: a slot with a dimension has one cell per index 1..size; model one decision per cell '
    '(e.g. one product per shelf), not a list of all steps in one cell.',
    'A ref slot holds a catalog key; read its fields with ["get", ["row", ["cell", slot, index]], field].',
    'A catalog key must be one of its fields; for rows identified by several values (e.g. a connection from A to '
    'B) add a key field such as "id" that the extraction rules fill with a template like "{a}|{b}".',
    'To require that some catalog row matches (e.g. a listed connection between step i and step i+1) use '
    'exists_rows; forall/exists/sum/count range over the indices of a dimension, never over a catalog.',
    'A derived slot has "derive": an expression computed by code (no model call); inside it the step index is '
    '["var", "i"].',
    'A constraint has id, optional forall [[var, dim], ...], optional where (the constraint applies only where it '
    'holds), check, optional label with {var} placeholders, optional hard (default true).',
    'dims map a dimension name to an expression giving its size, e.g. ["req", "shelves"] or ["const", 3].',
    'Requirements have type number|text|enum|bool|list and source query (extracted from the request) or context '
    '(given by the data); catalogs list key and fields and are filled from the context text by extraction rules.',
    'objective is optional: only when the task asks for the best valid plan.',
    'A catalog field that may be empty must say what empty means in null_means: "null" (absent, e.g. no event '
    'window, so filled(...) is false) or "zero" (e.g. a free item). An undeclared empty field is unknown, and a '
    'constraint that reads it can never pass.',
]


def guide():
    return dict(
        rules=RULES,
        spec_shape={'name': 'str', 'description': 'str',
                    'requirements': '{name: {type, description, source?, values?, synonyms?, default?}}',
                    'catalogs': '{name: {key: field, fields: [field, ...], partition?: field, '
                                'null_means?: {field: null|zero}}}',
                    'dims': '{dim: expression}',
                    'slots': '{name: {dim?, kind: ref|number|text, catalog?, many?, derive?, prefer?: [min|max, field], '
                             'description?}}',
                    'groups': '{group: [slot, ...]} (optional: slots decided together in one call)',
                    'constraints': '[{id, forall?, where?, check, label?, hard?}]',
                    'objective': '{sense: max|min, value: expression, label} (optional)'},
        operators={op: dict(signature=signature(op), returns=spec[3], example=spec[4])
                   for op, spec in OPERATORS.items()},
        semantics='Three-valued: an undecided value gives UNKNOWN, never a silent PASS; an empty value is null.',
        worked_example=EXAMPLE_SPEC,
    )


# --------------------------------------------------------------------------- rules and templates
# The same neutral toy, end to end: the context text, the rules that read it, the plan text
# and the rules that read it, and the export template. Tests check that each example
# produces exactly the shown result with the real code.

EXAMPLE_CONTEXT = ('Shelves to fill: 3. Budget: 15 euros.\n'
                   'Products:\n'
                   '- apples (food), 3 euros, on sale: yes\n'
                   '- robot (toys), 8 euros, on sale: yes\n'
                   '- bread (food), 2 euros, on sale: yes\n'
                   '- kite (toys), 5 euros, on sale: no\n'
                   'Allowed neighbours: food then toys, toys then food.')
EXAMPLE_EXTRACT_RULES = [
    {'catalog': None, 'pattern': r'Shelves to fill: (?P<n>\d+)'},
    {'catalog': None, 'pattern': r'Budget: (?P<b>\d+) euros'},
    {'catalog': 'products', 'numbers': ['price'],
     'pattern': r'- (?P<name>\w+) \((?P<cat>\w+)\), (?P<price>\d+) euros, on sale: (?P<sale>yes|no)',
     'rows': [{'key': '{name}', 'fields': {'category': '{cat}', 'price': '{price}', 'on_sale': '{sale}'}}]},
    {'catalog': 'pairs', 'within': r'Allowed neighbours:(?P<region>.*)', 'pattern': r'(?P<a>\w+) then (?P<b>\w+)',
     'rows': [{'key': '{a}|{b}', 'fields': {'left': '{a}', 'right': '{b}'}}]},
]
EXAMPLE_PLAN_TEXT = ('Plan for 3 shelves:\nFirst, shelf 1: apples (3 euros)\nnext to it: robot\n'
                     'Shelf 2: robot (8 euros)\nnext to it: bread\nShelf 3: bread (2 euros)')
EXAMPLE_READ_RULES = [
    {'pattern': r'[Ss]helf \d+: (?P<p>\w+) \((?P<price>\d+) euros\)', 'cells': {'product': '{p}', 'price': '{price}'},
     'numbers': ['price']},
]
EXAMPLE_EXPORT = {'format': 'text', 'per': 'shelf', 'header': 'Plan for {shelves} shelves:\n', 'separator': '\n',
                  'block_first': 'First, shelf {i}: {product} ({price} euros)[[\nnext to it: {next.product}]]',
                  'block': 'Shelf {i}: {product} ({price} euros)[[\nnext to it: {next.product}]]'}

EXTRACT_RULES = [
    'Rules read ONLY the text shown as "texts" (the request/context field); other fields of the record are not '
    'available to them.',
    'A rule is {catalog, pattern, rows, numbers?, within?}. pattern is a Python regex with named groups '
    '(?P<g>...); a group name may appear only once per pattern, so write several rules instead of alternatives '
    'that reuse a name.',
    'rows is a list of {key: template, fields: {field: template}}: one catalog row per match (or several, e.g. both '
    'directions of a connection); templates insert groups as {g}. The key template fills the catalog key field. '
    'Rows with the same key are merged, so different rules can fill different fields of the same row.',
    'Shortcut: if the named groups are called exactly like the catalog fields (key field included), rows may be '
    'omitted and each match fills those fields.',
    'numbers lists the fields to convert to numbers.',
    'within (optional) is a regex that anchors a sentence: pattern is applied in every sentence (or line) that '
    'contains a match of within, before or after the anchor; the named groups of within (e.g. the city the sentence '
    'is about) can be used in the templates. If the anchor ends with ":" (a header such as "Connections:"), the '
    'region is the paragraph that follows it, up to the next blank line. A group named "region" sets the region '
    'explicitly instead.',
    'Every number in the text must be matched by some rule. Numbers that belong to requirements (extracted from '
    'the request by another step) are covered by a rule with "catalog": null, which only marks them as read.',
    'Every catalog of the spec must get at least one row in every example.',
    'Answer {"rules": [...]}.',
]
READ_RULES = [
    'Reading rules turn a plan text (shown as "gold_texts") into plan cells. They are applied line by line, in '
    'order; each match fills the listed slots, and the n-th value of a slot becomes cell slot[n].',
    'A rule is {pattern, cells: {slot: template}, numbers?, first_only?}; numbers lists the slots whose value is '
    'converted to a number; first_only uses only the first match of the rule.',
    'Every decided (not derived) cell of the gold plan must be read; values of ref slots must be catalog keys '
    'exactly as the extraction rules produce them.',
    'If the gold plans state values that the spec derives (e.g. the first and last day of each step), read them '
    'too, converting numbers: they are compared with the derivations, which is the most precise check of the spec.',
    'A plan may be shorter than the dimension: cells after the last one read are taken as deliberately empty.',
    'Answer {"rules": [...]}.',
]
EXPORT_RULES = [
    'The export template writes a plan in the format of the gold plans ("gold_texts"), so that the reading rules '
    'read back exactly the same cells and the official evaluator accepts the gold plans.',
    'Template: {format: "text"|"json", per?: dimension, header?, block, separator?, footer?, empty?, list_join?, '
    'skip_empty?}. With per, block is repeated for each index of the dimension: {slot} is the value of the slot at '
    'that index, {i} the index; header and footer may use {requirement}.',
    'skip_empty: true omits the blocks whose printed slots are all empty (plans of variable length).',
    'Placeholders: {slot}, {i}, {requirement}; {slot.field} is a catalog field of a ref slot (e.g. {city.duration}); '
    '{next.slot} and {prev.slot} are the neighbouring step (also {next.slot.field}).',
    'block_first and block_last (optional) replace block for the first and the last written step, when the gold '
    'plans open or close differently (e.g. "Arriving in {city}" only on the first step).',
    'Optional parts [[ ... ]] are written only if every placeholder inside has a value, e.g. '
    '"[[\\nGo from {city} to {next.city}.]]" gives a transition line on every step but the last.',
]


def rules_guide(task):
    if task == 'onboard_extract':
        return dict(rules=EXTRACT_RULES, worked_example=dict(spec_catalogs=EXAMPLE_SPEC['catalogs'],
                    text=EXAMPLE_CONTEXT, answer={'rules': EXAMPLE_EXTRACT_RULES}))
    if task == 'onboard_read':
        return dict(rules=READ_RULES, worked_example=dict(slots=EXAMPLE_SPEC['slots'], gold_text=EXAMPLE_PLAN_TEXT,
                    answer={'rules': EXAMPLE_READ_RULES}))
    if task == 'onboard_export':
        return dict(rules=EXPORT_RULES, worked_example=dict(slots=EXAMPLE_SPEC['slots'],
                    requirements=list(EXAMPLE_SPEC['requirements']), answer=EXAMPLE_EXPORT, output=EXAMPLE_PLAN_TEXT))
    return None
