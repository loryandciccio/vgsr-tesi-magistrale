"""TravelPlanner cohort repair profile v2.5: v2.4 plus a deterministic name diagnosis for rejected outputs.

Live v2.4 (manifest 59398529…efbe) completed 36/36 arms but discarded 12 rounds
with ``ungrounded_entity``: the validator code does not say which name failed,
so ``previous_attempt`` could not lead to a fix (row 30 kept dropping "The" from
"The Fayetteville Area Transportation and Local History Museum"; row 2 public
names already contain the city).

v2.5 keeps everything of v2.4 (S0, arms, verifier, budget context, acceptance,
wallet) and adds, for a lodging or day bundle whose output the validator
rejected, ``previous_attempt.name_diagnosis``: every selection of that output
that does not ground exactly as the v1.3 validator requires (``Name, City`` with
Name equal to one public row of an allowed city), with the reason and up to five
public literals that do ground, nearest first (difflib ratio on the name). It
is computed from the rejected output and the public tables of the state it was
validated against, re-implementing the validator's rule; the validator is not
changed. The repair suffix adds one NAMES paragraph.

v2.0-v2.4 files are not modified; consumed phases stay replayable.
"""
import difflib
import hashlib
from collections import Counter
from pathlib import Path

from ... import rq0_v13 as v13
from ...operational_verifier_v2 import PublicReferences
from ...rq0_v4_contracts import strict_json
from . import cohort_profile
from .cohort_profile_v24 import REPAIR_SUFFIX_V24, TravelPlannerCohortV24

REPAIR_VERSION = 'tp-dfixed-cohort-v2.5-repair-name-diagnosis-v1'
REPAIR_ROOT_RELATIVE = 'results/rq0/v2_5/repair'
NAMES_RULE = (
    "NAMES: if feedback.previous_attempt.name_diagnosis is present, each listed value was not an exact public "
    "literal. Replace it with one of its candidates copied verbatim (a literal is 'Name, City' with Name exactly as "
    "in the table, even when Name already contains the city), unless the candidate is already used elsewhere.\n")
REPAIR_SUFFIX_V25 = REPAIR_SUFFIX_V24.replace('REPAIR MODE (v2.4).', 'REPAIR MODE (v2.5).', 1)+NAMES_RULE
CODE_FILES = ('core/repair_best.py', 'core/repair_best_v25.py', 'adapters/travelplanner/cohort_profile_v24.py',
              'adapters/travelplanner/cohort_profile_v25.py', 'adapters/travelplanner/cohort_v25.py')
CANDIDATES = 5
assert REPAIR_SUFFIX_V25.startswith('REPAIR MODE (v2.5).')


def code_sha256():
    package = Path(__file__).resolve().parents[2]
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def _fields(kind):
    if kind == 'lodging':
        return [('days', 'value', 'Accommodations in ', 'NAME')]
    return [('meals', f, 'Restaurants in ', 'Name') for f in ('breakfast', 'lunch', 'dinner')]+[
        ('activities', 'value', 'Attractions in ', 'Name')]


def _grounding_literals(refs, prefix, column, cities):
    """Public literals that pass the v1.3 grounding rule, for the allowed cities."""
    out = []
    for city in cities:
        rows = refs.tables.get(prefix+city, [])
        counts = Counter(r[column] for r in rows)
        for name in counts:
            literal = f'{name}, {city}'
            matches, parsed_city, _ = refs.entity(literal, prefix, column)
            if counts[name] == 1 and len(matches) == 1 and parsed_city == city:
                out.append((name, literal))
    return out


def grounding_diagnosis(kind, value, windows, public):
    """Selections of ``value`` that fail the v1.3 grounding rule, with reasons and nearest public literals."""
    if kind not in ('lodging', 'day_bundle') or not isinstance(value, dict):
        return None
    refs = PublicReferences(public['reference_information'])
    issues = []
    for collection, field, prefix, column in _fields(kind):
        for row in (value.get('data') or {}).get(collection) or []:
            text = row.get(field)
            day = windows.get(row.get('day'))
            if text in (None, '-') or day is None:
                continue
            matches, city, known = refs.entity(text, prefix, column)
            allowed = [day['destination']] if kind == 'lodging' else v13.allowed_entity_cities(day)
            if len(matches) == 1 and city in allowed:
                continue
            reason = ('city_not_allowed' if known and city not in allowed else
                      'no_city_section' if not known else
                      'ambiguous_public_name' if matches else 'no_exact_public_name')
            name = text.strip().rpartition(', ')[0] or text
            literals = _grounding_literals(refs, prefix, column, allowed)
            ranked = sorted(literals, key=lambda x: (-difflib.SequenceMatcher(None, name.lower(), x[0].lower()).ratio(), x[1]))
            issues.append(dict(day=row.get('day'), field=f'{collection}.{field}', value=text, reason=reason,
                               allowed_cities=allowed, candidates=[x[1] for x in ranked[:CANDIDATES]]))
    return issues or None


class TravelPlannerCohortV25(TravelPlannerCohortV24):
    repair_version = REPAIR_VERSION

    def __init__(self, row_index):
        super().__init__(row_index)  # construction roots, prefix and version stay v2.1
        self.repair_root_relative = f'{REPAIR_ROOT_RELATIVE}/train_{row_index:02}'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative
        self._diagnoses = {}

    feedback_rule = (TravelPlannerCohortV24.feedback_rule+' After an invalid lodging or day-bundle output, '
                     'previous_attempt adds name_diagnosis (public tables only).')

    def validate_output(self, node, response, registry, public):
        try:
            value = super().validate_output(node, response, registry, public)
        except ValueError:
            current = registry.current()
            windows = {current[p].value()['day']['day']: current[p].value()['day']
                       for p in node.parents if p.startswith('window:') and p in current}
            try:
                output = strict_json(response.get('content') or 'null')
            except ValueError:
                output = None
            self._diagnoses[node.identity] = grounding_diagnosis(node.kind, output, windows, public)
            raise
        self._diagnoses.pop(node.identity, None)
        return value

    def invalid_diagnosis(self, identity):
        """Diagnosis of the last rejected output of ``identity`` (deterministic, recomputed on replay)."""
        return self._diagnoses.get(identity)

    def repair_suffix(self, node):
        return REPAIR_SUFFIX_V25
