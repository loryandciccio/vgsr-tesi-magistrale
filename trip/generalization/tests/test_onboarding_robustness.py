"""Onboarding through a text channel, as with a real model (amendment v1.1). Offline.

1. A chat model answers one JSON object: rule proposals travel as {"rules": [...]}
   and the onboarding is accepted through ``ChatBackend`` (JSON text in, JSON out).
2. Malformed proposals of any shape are rejections with a reason, never a crash.
"""
from collections import Counter
import json
from pathlib import Path
import random
import sys
import unittest

GEN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GEN))
sys.path.insert(0, str(GEN/'tests'))

from formats.natural_plan import oracle_extraction  # noqa: E402
from gplan.model import ChatBackend, INSTRUCTIONS, PolicyModel  # noqa: E402
from gplan.onboard import Onboarding  # noqa: E402
from test_onboarding import GRADED, PROPOSALS, R1, R2, evaluator  # noqa: E402


def chat_proposer():
    """Answers as text, like a chat model; rule lists are wrapped in an object."""
    tasks = {v: k for k, v in INSTRUCTIONS.items()}
    calls = Counter()

    def send(messages):
        system, user = messages
        task = next(t for text, t in tasks.items() if system['content'].endswith(text))
        payload = json.loads(user['content'])
        if task == 'extract':
            return json.dumps(oracle_extraction(payload['request']))
        options = PROPOSALS[task]
        calls[task] += 1
        answer = options[min(calls[task], len(options)) - 1]
        return json.dumps({'rules': answer} if isinstance(answer, list) else answer)
    return ChatBackend(send)


class RobustnessTests(unittest.TestCase):
    def test_rules_as_object_are_accepted_through_a_text_channel(self):
        model = chat_proposer()
        result = Onboarding(model, [R1, R2], 'Plan a multi-city trip with direct flights.',
                            evaluator=evaluator, graded=GRADED).run()
        self.assertTrue(result['accepted'], [(h['task'], h['accepted']) for h in result['history']])
        self.assertEqual(model.errors, [])

    def test_malformed_proposals_never_crash(self):
        junk = [{}, {'a': 1}, {'rules': []}, {'rules': 'x'}, {'rules': [{'pattern': '('}]}, {'slots': []},
                {'name': 'x', 'slots': {'s': {'kind': 'ref'}}},
                {'name': 'x', 'requirements': {}, 'catalogs': {'c': {'key': 'k', 'fields': ['k']}},
                 'slots': {'s': {'kind': 'ref', 'catalog': 'c', 'dim': 'd'}}, 'dims': {'d': ['const', 2]},
                 'constraints': [{'id': 'z', 'check': ['eq', ['cell', 's', ['const', 1]], ['const', 'q']]}]},
                {'id': 'id', 'query': 'prompt_0shot', 'gold': 'golden_plan'}]
        for seed in range(300):
            rnd = random.Random(seed)

            def policy(task, payload, rnd=rnd):
                if task == 'extract':
                    return {}
                if task == 'onboard_fields' and rnd.random() < .7:
                    return junk[-1]
                return rnd.choice(junk)
            result = Onboarding(PolicyModel(policy), [dict(R1, id='a'), dict(R2, id='b')], 'd', rounds=2).run()
            self.assertIn('accepted', result)



class MemoryTests(unittest.TestCase):
    def test_rejected_proposal_is_sent_back(self):
        seen = []

        def policy(task, payload):
            if task == 'onboard_fields':
                seen.append(payload.get('previous_proposal'))
                return {'id': 'id'} if len(seen) == 1 else {'id': 'id', 'query': 'prompt_0shot', 'gold': 'golden_plan'}
            return {}
        Onboarding(PolicyModel(policy), [dict(R1, id='a')], 'd', rounds=2).run()
        self.assertEqual(seen[:2], [None, {'id': 'id'}])


class IncrementalRulesTests(unittest.TestCase):
    def test_uncovered_sentences_get_new_rules_added_to_the_old_ones(self):
        from domains import natural_plan_trip as npt
        base = [r for r in npt.EXTRACT if 'During' not in r['pattern']]
        added = [r for r in npt.EXTRACT if 'During' in r['pattern']]
        seen = []

        def policy(task, payload):
            if task == 'extract':
                return oracle_extraction(payload['request'])
            if task == 'onboard_extract':
                seen.append(payload.get('add_rules_for'))
                return {'rules': base if len(seen) == 1 else added}
            return {**PROPOSALS, 'onboard_spec': [PROPOSALS['onboard_spec'][-1]]}[task][-1]
        result = Onboarding(PolicyModel(policy), [R1, R2], 'trip', evaluator=evaluator, graded=GRADED).run()
        self.assertIsNone(seen[0])
        self.assertTrue(any('During day 1 and day 3' in x for x in seen[1]))
        self.assertTrue(result['accepted'], [(h['task'], h['accepted']) for h in result['history']])
        self.assertEqual(result['manifest']['extract'], base + added)


class UnwrapTests(unittest.TestCase):
    def test_single_wrapper_is_opened_only_when_it_holds_the_expected_keys(self):
        from gplan.model import unwrap
        self.assertEqual(unwrap({'requirements': {'days': 3}}, ['days']), {'days': 3})
        self.assertEqual(unwrap({'days': 3}, ['days']), {'days': 3})
        self.assertEqual(unwrap({'note': {'x': 1}}, ['days']), {'note': {'x': 1}})
        self.assertEqual(unwrap({'a': {'days': 1}, 'b': {'days': 2}}, ['days']), {'a': {'days': 1}, 'b': {'days': 2}})

    def test_wrapped_requirements_are_read(self):
        from domains import natural_plan_trip as npt
        from gplan.planner import Planner
        from gplan.spec import Spec
        answer = oracle_extraction(R2['prompt_0shot'])
        planner = Planner(Spec.from_dict(npt.SPEC), PolicyModel(lambda t, p: {'requirements': answer}))
        reqs, issues = planner.extract(R2['prompt_0shot'])
        self.assertEqual((reqs['cities'], reqs['days'], issues), (3, 9, {}))


class SoundnessFeedbackTests(unittest.TestCase):
    def test_gold_failure_shows_concrete_values(self):
        import copy
        from domains import natural_plan_trip as npt
        wrong = copy.deepcopy(npt.SPEC)
        for c in wrong['constraints']:
            if c['id'] == 'total_days':
                c['check'] = ['eq', c['check'][1], ['add', ['req', 'days'], 1]]   # off by one: gold fails
        proposals = dict(PROPOSALS, onboard_spec=[wrong])

        def policy(task, payload):
            if task == 'extract':
                return oracle_extraction(payload['request'])
            return proposals[task][-1] if not isinstance(proposals[task][-1], list) else {'rules': proposals[task][-1]}
        result = Onboarding(PolicyModel(policy), [R1, R2], 'trip', rounds=1).run()
        sound = next(h for h in result['history'] if h['task'] == 'soundness')
        detail = sound['report']['failure_details'][0]
        self.assertEqual(detail['constraint'], 'total_days')
        self.assertIn('GOLD', detail['note'])
        self.assertTrue(detail['cells_read'] and detail['requirements']['days'] in (9, 14))
        self.assertIn('Day', detail['gold_text'])


class UnchangedProposalTests(unittest.TestCase):
    def test_spec_revision_without_changes_is_rejected_without_rerunning_gates(self):
        import copy
        from domains import natural_plan_trip as npt
        wrong = copy.deepcopy(npt.SPEC)
        for c in wrong['constraints']:
            if c['id'] == 'total_days':
                c['check'] = ['eq', c['check'][1], ['add', ['req', 'days'], 1]]
        seen = []

        def policy(task, payload):
            if task == 'extract':
                return oracle_extraction(payload['request'])
            if task == 'onboard_spec':
                return wrong
            if task == 'onboard_spec_edit':
                seen.append(payload)
                return {'edits': {}}                          # changes nothing
            last = PROPOSALS[task][-1]
            return {'rules': last} if isinstance(last, list) else last
        result = Onboarding(PolicyModel(policy), [R1, R2], 'trip', rounds=2).run()
        self.assertFalse(result['accepted'])
        self.assertIn('constraints.total_days.check', seen[0]['previous_report']['fix_targets'])
        edits = [h['report'] for h in result['history'] if h['task'] == 'onboard_spec_edit']
        self.assertTrue(edits and all(any(m in ' '.join(r['errors']) for m in ('change nothing', 'unchanged', 'must change'))
                                      for r in edits))
        self.assertEqual(sum(h['task'] == 'soundness' for h in result['history']), 1)   # gates not rerun

    def test_edits_fix_the_spec(self):
        import copy
        from domains import natural_plan_trip as npt
        from gplan.onboard import apply_edits
        wrong = copy.deepcopy(npt.SPEC)
        right_check = next(c['check'] for c in npt.SPEC['constraints'] if c['id'] == 'total_days')
        for c in wrong['constraints']:
            if c['id'] == 'total_days':
                c['check'] = ['eq', c['check'][1], ['add', ['req', 'days'], 1]]
        fixed = apply_edits(wrong, {'edits': {'constraints.total_days.check': right_check}})
        self.assertEqual(fixed, npt.SPEC)
        self.assertNotEqual(wrong, npt.SPEC)
        with self.assertRaises(ValueError):
            apply_edits(wrong, {'edits': {'constraints.nope.check': 1}})


class MissingRequirementsTests(unittest.TestCase):
    def test_one_failed_extraction_is_skipped_and_retried(self):
        failures = {'left': 1}

        def policy(task, payload):
            if task == 'extract':
                if failures['left'] and payload['request'] == R2['prompt_0shot']:
                    failures['left'] -= 1
                    return {}                                     # e.g. a transport failure
                return oracle_extraction(payload['request'])
            last = PROPOSALS[task][-1]
            return {'rules': last} if isinstance(last, list) else last
        records = [dict(R1, id=f'a{i}') for i in range(5)] + [R2]
        result = Onboarding(PolicyModel(policy), records, 'trip', evaluator=evaluator, graded=GRADED).run()
        self.assertTrue(result['accepted'], [(h['task'], h['accepted'], h['report'].get('errors')) for h in result['history']])


class InvalidJsonTests(unittest.TestCase):
    def test_invalid_json_is_reported_as_such(self):
        answers = iter(['{"id": "id", "query": "prompt_0shot" "gold": "golden_plan"}',
                        '{"id": "id", "query": "prompt_0shot", "gold": "golden_plan"}'])
        model = ChatBackend(lambda messages: next(answers, '{}'))
        result = Onboarding(model, [dict(R1, id='a')], 'd', rounds=2).run()
        first = result['history'][0]
        self.assertFalse(first['accepted'])
        self.assertIn('not valid JSON', first['report']['errors'][0])
        self.assertTrue(result['history'][1]['accepted'])


class FocusTests(unittest.TestCase):
    def test_each_suspect_gets_the_focus_once(self):
        import copy
        from domains import natural_plan_trip as npt
        wrong = copy.deepcopy(npt.SPEC)
        for c in wrong['constraints']:
            if c['id'] == 'total_days':
                c['check'] = ['eq', c['check'][1], ['add', ['req', 'days'], 1]]
        focuses = []
        state = {'n': 0}

        def policy(task, payload):
            if task == 'extract':
                return oracle_extraction(payload['request'])
            if task == 'onboard_spec':
                return wrong
            if task == 'onboard_spec_edit':
                focuses.append(payload.get('focus'))
                state['n'] += 1                                # a harmless different edit each time
                return {'edits': {'description': f'attempt {state["n"]}'}}
            last = PROPOSALS[task][-1]
            return {'rules': last} if isinstance(last, list) else last
        result = Onboarding(PolicyModel(policy), [R1, R2], 'trip', rounds=1, spec_rounds=4).run()
        self.assertEqual(focuses[0], 'constraints.total_days.check')
        self.assertEqual(len(set(focuses)), len(focuses))          # the focus rotates over the suspects
        edits = [h['report'] for h in result['history'] if h['task'] == 'onboard_spec_edit']
        self.assertTrue(all(any(m in ' '.join(r['errors']) for m in ('must change', 'unchanged'))  # ignoring it
                            for r in edits))


if __name__ == '__main__':
    unittest.main()

class MandatoryDecisionCellTests(unittest.TestCase):
    """Domain-neutral check: always-populated decisions must reject blank mutations."""

    def make_gate(self, *, allow_blank=False, enforce_filled=False):
        from gplan.spec import Spec
        spec_dict = dict(name='shelves', description='Choose items', requirements={'n': {'type': 'number'}},
                         catalogs={'items': {'key': 'id', 'fields': ['id']}},
                         dims={'positions': ['req', 'n']},
                         slots={'item': {'kind': 'ref', 'catalog': 'items', 'dim': 'positions'}},
                         constraints=([{'id': 'every_item', 'forall': [['i', 'positions']],
                                        'check': ['filled', ['cell', 'item', ['var', 'i']]]}]
                                      if enforce_filled else []))
        spec = Spec.from_dict(spec_dict)
        records = [{'gold': 'reference one'}, {'gold': 'reference two'}]
        gate = Onboarding(PolicyModel(lambda task, payload: {}), records, 'Choose items')
        gate.state = {'spec': spec, 'fields': {'gold': 'gold'}, 'gold_skipped': 0}
        examples = []
        for n, rec in enumerate(records):
            examples.append(dict(record=rec, catalogs={'items': [{'id': 'a'}, {'id': 'b'}]},
                                 reqs={'n': 2}, plan={'item[1]': 'a',
                                                      'item[2]': None if n == 1 and allow_blank else 'b'},
                                 cells={}, contradictions=[]))
        gate.gold_examples = lambda: examples
        return gate, spec_dict

    def test_always_filled_decisions_need_explicit_constraint(self):
        gate, spec_dict = self.make_gate()
        report = gate.check_soundness()
        self.assertFalse(report['accept'])
        self.assertEqual(report['missing_filled_slots'], ['item'])
        self.assertEqual(report['fix_targets'], ['constraints.+'])
        self.assertEqual(report['cleared_total'], 4)
        gate._back_to_spec(spec_dict, report)
        self.assertIn('constraints.+', gate.state['fix_targets'])

    def test_added_filled_constraint_catches_cleared_mutations(self):
        gate, _ = self.make_gate(enforce_filled=True)
        report = gate.check_soundness()
        self.assertTrue(report['accept'], report)
        self.assertEqual(report['cleared_detected'], report['cleared_total'])

    def test_optional_slot_is_not_forced_to_be_filled(self):
        gate, _ = self.make_gate(allow_blank=True)
        report = gate.check_soundness()
        self.assertTrue(report['accept'], report)
        self.assertEqual(report['required_decision_slots'], [])
