"""Deterministic offline stand-in model, identical for every benchmark. Not an LLM.

* extract: answers from an oracle table keyed by request (only for offline demos);
* decide: first pruned candidate per slot, avoiding repeats inside one step;
* direct / replan: first catalog row per cell (direct) or the current values (replan),
  i.e. a deliberately weak whole-plan writer;
* edges: none.

``mistakes[node_id]`` overrides the first answer for that node, to exercise repair.
"""
from .model import PolicyModel


def greedy_model(oracle=None, mistakes=None):
    oracle, mistakes, seen = dict(oracle or {}), dict(mistakes or {}), set()

    def first_key(row, catalogs_key):
        return row.get(catalogs_key) if catalogs_key else next(iter(row.values()))

    def policy(task, payload):
        if task == 'extract':
            return oracle.get(payload['request'], {})
        if task == 'edges':
            return {'edges': []}
        if task in ('replan', 'direct'):
            if task == 'replan':
                return {c: v['current'] for c, v in payload['cells'].items()}
            out, used = {}, set()
            for cell, info in payload['cells'].items():
                rows = [r for r in payload['catalogs'].get(info.get('catalog') or '', []) if r.get(info.get('key')) not in used]
                out[cell] = rows[0][info['key']] if rows and info.get('key') else None
                used.add(out[cell])
            return out
        step = payload['step']
        if step['id'] in mistakes and step['id'] not in seen:
            seen.add(step['id'])
            return mistakes[step['id']]
        out, used = {}, set()
        for s in step['slots']:
            k = payload.get('keys', {}).get(s['name'])
            rows = [r for r in payload['candidates'].get(s['name']) or [] if first_key(r, k) not in used]
            choice = first_key(rows[0], k) if rows else None
            used.add(choice)
            out[s['name']] = [choice] if s['many'] and choice is not None else choice
        return out
    return PolicyModel(policy)
