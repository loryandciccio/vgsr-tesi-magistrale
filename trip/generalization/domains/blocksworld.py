"""Blocksworld (PlanBench-like), as a spec only: action/state planning, not catalog choice.

The same core handles it: one slot per step chooses a grounded action (catalog
produced from STRIPS schemas by the manifest), a derived slot computes the state,
constraints check preconditions and the goal. No planner code is domain-specific.
"""


def PREV(var):
    return ['if', ['is_first', var], ['req', 'init'], ['cell', 'state', ['sub', ['var', var], 1]]]


def ACTION(var, field):
    return ['get', ['row', ['cell', 'action', ['var', var]]], field]


SPEC = {
    'name': 'blocksworld',
    'description': 'Find a sequence of actions that transforms the initial state into one satisfying the goal.',
    'requirements': {
        'init': {'type': 'list', 'source': 'context', 'description': 'initial facts'},
        'goal': {'type': 'list', 'source': 'context', 'description': 'goal facts'},
        'horizon': {'type': 'number', 'source': 'context', 'description': 'maximum number of steps'},
    },
    'catalogs': {'actions': {'key': 'name', 'fields': ['name', 'pre', 'add', 'del']}},
    'dims': {'step': ['req', 'horizon']},
    'slots': {
        'action': {'dim': 'step', 'catalog': 'actions', 'description': 'action at this step (null = no-op)'},
        'state': {'dim': 'step', 'kind': 'text',
                  'derive': ['union', ['minus', PREV('i'), ACTION('i', 'del')], ACTION('i', 'add')]},
    },
    'constraints': [
        {'id': 'applicable', 'forall': [['t', 'step']], 'label': 'step {t}: action preconditions do not hold',
         'uses': [PREV('t')],
         'check': ['implies', ['filled', ['cell', 'action', ['var', 't']]],
                   ['subset', ACTION('t', 'pre'), PREV('t')]]},
        {'id': 'goal', 'label': 'the final state does not satisfy the goal',
         'check': ['subset', ['req', 'goal'], ['cell', 'state', ['size', 'step']]]},
        {'id': 'no_gaps', 'forall': [['t', 'step']], 'label': 'step {t}: action after a no-op',
         'where': ['not', ['is_first', 't']],
         # Written with the earlier step as the condition, so the derived order is t-1 -> t.
         'check': ['implies', ['not', ['filled', ['cell', 'action', ['sub', ['var', 't'], 1]]]],
                   ['not', ['filled', ['cell', 'action', ['var', 't']]]]]},
    ],
}

SCHEMAS = [
    {'name': 'pick-up {x}', 'params': ['x'], 'pre': ['clear {x}', 'ontable {x}', 'handempty'],
     'add': ['holding {x}'], 'del': ['clear {x}', 'ontable {x}', 'handempty']},
    {'name': 'stack {x} {y}', 'params': ['x', 'y'], 'pre': ['holding {x}', 'clear {y}'],
     'add': ['on {x} {y}', 'clear {x}', 'handempty'], 'del': ['holding {x}', 'clear {y}']},
    {'name': 'put-down {x}', 'params': ['x'], 'pre': ['holding {x}'],
     'add': ['ontable {x}', 'clear {x}', 'handempty'], 'del': ['holding {x}']},
    {'name': 'unstack {x} {y}', 'params': ['x', 'y'], 'pre': ['on {x} {y}', 'clear {x}', 'handempty'],
     'add': ['holding {x}', 'clear {y}'], 'del': ['on {x} {y}', 'clear {x}', 'handempty']},
]
