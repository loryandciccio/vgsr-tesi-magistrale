"""Repair profile v3.2 on the v4.3 substrate: v3.1 plus deterministic exclusion of names taken on other days.

Read-only diagnosis of the v3.1 train pilot (2026-11-15, zero calls), natural states:

* all 14 D-fixed states fail ``diverse_restaurants`` / ``diverse_attractions``; R5 recovers 2;
* of 155 regenerated day bundles that received ``sibling_context``, 110 (71%) selected a
  restaurant or attraction that the context listed on another day. Every city has 20
  attractions and 18 to 43 restaurants, so this is not scarcity;
* the v2.0 suffix inherited by v3.0 only says to treat sibling selections "as taken". The
  explicit ``names_used_on_other_days`` rule of v2.4 was not carried into v3.0.

* bundles regenerated in the same round do not see each other: the v2.0 context reads
  ``meals:NN`` / ``activities:NN``, which are still pending until every bundle of the
  round has been produced. Rounds with two bundles: each saw one other day (57 rounds);
  with three bundles: none saw any (58 rounds). They can therefore collide again.

v3.2 changes three things, for regenerated day bundles only:

0. ``sibling_context`` also lists the days of a bundle already regenerated earlier in the
   same round, read from that bundle's new artifact (same per-day shape); the bundle is
   recorded as an observed input, like every other context identity;
1. the restaurants and attractions selected on the other days that are fixed for the
   request (``feedback.sibling_context``) are removed from the
   ``Restaurants in <city>`` / ``Attractions in <city>`` tables of the reference
   information sent with that request (``repair_public``, engine ``core.repair_v32``).
   Other sections, the header and the remaining rows are byte-identical;
2. one sentence is appended to the repair suffix saying so.

Output validation still grounds names
on the full reference information; the operational verifier is unchanged, so a reused
name is still a finding. The envelope normalization of v3.1 is kept. Feedback,
candidates, screening, ordering, wallet and acceptance are those of v3.0.

A table that cannot be aligned row by row with the parsed public tables raises
``ValueError``: nothing is filtered by guesswork. Only a train class is provided.
"""
import ast
import re

from ...operational_verifier_v2 import PublicReferences
from . import cohort_profile, decomposer_v40
from .cohort_profile_v24 import used_names
from .cohort_profile_v43 import TravelPlannerTaskGraphV43
from .repair_profile_v43 import PHASE_B_ROOT, RepairHooksV30
from .repair_profile_v43_envelope import EnvelopeNormalization

REPAIR_VERSION = 'tp-repair-v3.2-v43-substrate-sibling-exclusion-v1'
SECTIONS = (('Restaurants in ', 'restaurants'), ('Attractions in ', 'attractions'))
EXCLUSION_RULE = ('sibling_context of a regenerated day bundle also lists bundles regenerated earlier in the same round; '
                  'restaurants and attractions selected on the other days listed in '
                  'feedback.sibling_context are removed from the Restaurants/Attractions tables of that request')
EXCLUSION_SENTENCE = (
    "TAKEN NAMES: for a day bundle, the restaurants and attractions listed in feedback.sibling_context are used on "
    "other days and have been removed from the Restaurants and Attractions tables of this request. Select meals and "
    "attractions only from the tables as given here; never copy a name from feedback.sibling_context.\n")


def _starts(line, name):
    """A table line starts with the row name, possibly after the integer index printed by pandas."""
    line = line.strip()
    return line.startswith(name) or re.sub(r'^\d+\s+', '', line, count=1).startswith(name)


def reference_without(text, taken):
    """``text`` without the table rows of ``taken`` (``dict(restaurants=[...], attractions=[...])``, 'Name, City')."""
    wanted = {}
    for prefix, key in SECTIONS:
        for value in taken.get(key) or ():
            name, separator, city = value.strip().rpartition(', ')
            if separator:
                wanted.setdefault(prefix+city, set()).add(name)
    if not wanted:
        return text
    sections = ast.literal_eval(text)
    tables = PublicReferences(text).tables
    changed = False
    for section in sections:
        names = wanted.get(section['Description'])
        if not names:
            continue
        lines = section['Content'].split('\n')
        rows = tables.get(section['Description'])
        if rows is None or len(rows) != len(lines)-1 or not all(
                _starts(line, row['Name']) for line, row in zip(lines[1:], rows)):
            raise ValueError('reference_table_not_aligned')
        kept = [lines[0]]+[line for line, row in zip(lines[1:], rows) if row['Name'] not in names]
        if len(kept) != len(lines):
            section['Content'] = '\n'.join(kept); changed = True
    return repr(sections) if changed else text


class SiblingExclusion:
    """Mixin placed before the envelope mixin, the v3.0 repair hooks and the construction profile."""
    repair_version = REPAIR_VERSION
    exclusion_rule = EXCLUSION_RULE

    def context_for(self, node, registry, graph, pending):
        identities, payload = super().context_for(node, registry, graph, pending)
        if node.kind != 'day_bundle':
            return identities, payload
        current = registry.current()
        identities, payload = list(identities), dict(payload or {})
        for other in graph:
            if (other.kind != 'day_bundle' or other.identity == node.identity or other.identity in pending
                    or other.identity not in current):
                continue
            data = current[other.identity].value()['data']
            missing = [d for d in decomposer_v40.bundle_days(other.identity) if f'day_{d}' not in payload]
            for day in missing:
                payload[f'day_{day}'] = dict(meals=[m for m in data['meals'] if m['day'] == day],
                                             activities=[x for x in data['activities'] if x['day'] == day])
            if missing:
                identities.append(other.identity)
        return tuple(identities), (payload or None)

    def repair_public(self, node, public, feedback):
        payload = feedback.get('sibling_context')
        if node.kind != 'day_bundle' or not payload or 'reference_information' not in node.external:
            return public
        return dict(public, reference_information=reference_without(public['reference_information'], used_names(payload)))

    def repair_suffix(self, node):
        return super().repair_suffix(node)+EXCLUSION_SENTENCE


class TravelPlannerRepairV43Diversity(SiblingExclusion, EnvelopeNormalization, RepairHooksV30, TravelPlannerTaskGraphV43):
    """Repair v3.2 of a consumed train v4.3 construction (development only)."""

    def __init__(self, row_index, condition, campaign='train_diversity'):
        super().__init__(row_index, condition)
        tag = condition.lower().replace('-', '_')
        self.protocol_prefix = self.protocol_prefix.replace('v4.3-', 'v4.3-diversity-', 1)
        self.repair_root_relative = f'{PHASE_B_ROOT}/{campaign}/{tag}/train_{row_index:02}/repair'
        self.repair_root = cohort_profile.RESULTS_ROOT/self.repair_root_relative


__all__ = ('EXCLUSION_RULE', 'EXCLUSION_SENTENCE', 'REPAIR_VERSION', 'SiblingExclusion',
           'TravelPlannerRepairV43Diversity', 'reference_without')
