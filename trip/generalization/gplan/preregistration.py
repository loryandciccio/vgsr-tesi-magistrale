"""Preregistered protocols: canonical hash, campaign settings, run gate.

Phase 5. A protocol fixes, before any data is seen, the arms, budgets, search
options and the single success criterion (the kernel certificate). This module
never runs anything and contains no network code. It only answers two
questions:

* ``campaign_kwargs(protocol)``: which ``run_campaign`` settings the protocol
  fixes (callers must not override them);
* ``assert_runnable(protocol, live=..., authorization=...)``: whether a run is
  allowed. Offline runs (PolicyModel, replay) are allowed on a draft. A live run
  needs ``status: frozen`` and a separate authorization record that names the
  protocol's exact SHA-256, the model, the API concurrency limit and the hash of
  the reviewed code (``code_sha256``, see ``live/run_live.py``). The key
  being available is never an authorization.
"""
import hashlib
import json
from datetime import date
from pathlib import Path

REQUIRED = ('name', 'version', 'status', 'purpose', 'pipeline', 'success_criterion', 'metrics',
            'budgets', 'ledger', 'model_limits', 'forbidden')
PIPELINE_KEYS = {'protocol', 'conditions', 'arms', 'closure_mode', 'repair_search', 'max_rounds',
                 'improve_rounds', 'call_budget', 'historical_round_limit', 'feedback', 'reuse_repeats',
                 'candidates', 'construction', 'construction_budget', 'objective_search', 'empty_choice'}
API_CONCURRENCY = {'qwen': 4, 'glm': 1}   # project limits
CONSUMED = ('RQ0 v0.9.1',)


class ProtocolError(ValueError):
    pass


def canonical_sha256(protocol):
    body = {k: v for k, v in protocol.items() if k != 'sha256'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def load(path):
    protocol = json.loads(Path(path).read_text(encoding='utf-8'))
    validate(protocol)
    return protocol


def validate(protocol):
    missing = [k for k in REQUIRED if k not in protocol]
    if missing:
        raise ProtocolError(f'protocol misses {missing}')
    if protocol['status'] not in ('draft', 'frozen'):
        raise ProtocolError('status must be draft or frozen')
    pipe = protocol['pipeline']
    if set(pipe) - PIPELINE_KEYS:
        raise ProtocolError(f'unknown pipeline settings {sorted(set(pipe) - PIPELINE_KEYS)}')
    if pipe.get('protocol') != 'kernel_v1':
        raise ProtocolError('preregistered campaigns use the kernel_v1 protocol')
    if protocol['success_criterion'].get('state') != 'CERTIFIED_UNDER_ASSUMPTIONS':
        raise ProtocolError('the success criterion is the kernel certificate, for every arm')
    if protocol['ledger'].get('format') != 'gplan-replay-ledger/2' or protocol['ledger'].get('reuse_allowed'):
        raise ProtocolError('a new gplan-replay-ledger/2 per run; no ledger reuse')
    for name in CONSUMED:
        if name not in protocol['forbidden'].get('reuse', []):
            raise ProtocolError(f'the consumed {name} protocol/ledger must be listed as forbidden')
    for family, limit in protocol['model_limits'].get('max_concurrency', {}).items():
        if family in API_CONCURRENCY and limit > API_CONCURRENCY[family]:
            raise ProtocolError(f'{family} concurrency {limit} exceeds the project limit {API_CONCURRENCY[family]}')
    if protocol['status'] == 'frozen' and protocol.get('sha256') != canonical_sha256(protocol):
        raise ProtocolError('a frozen protocol must carry its own canonical sha256')
    if protocol['status'] == 'frozen' and open_items(protocol):
        raise ProtocolError(f'a frozen protocol cannot have open items: {open_items(protocol)}')
    return True


def open_items(protocol):
    """What still has to be fixed before a freeze (A5 P2: no freeze with open points)."""
    out = list(protocol.get('open_before_freeze') or [])
    if protocol.get('budgets', {}).get('max_total_calls') is None:
        out.append('budgets.max_total_calls')
    if not isinstance(protocol.get('stopping_rules'), dict):
        out.append('stopping_rules')
    if not protocol.get('benchmarks'):
        out.append('benchmarks')
    if not (protocol.get('qualification') or {}).get('seals'):
        out.append('qualification.seals')
    return out


def freeze(protocol):
    """Frozen copy with its hash. Freezing is NOT an authorization to run live.

    Refused while anything is open: benchmarks, qualification seals, a total call
    cap and machine-readable stopping rules must be fixed first.
    """
    missing = open_items(protocol)
    if missing:
        raise ProtocolError(f'cannot freeze with open items: {missing}')
    frozen = dict(protocol, status='frozen')
    frozen.pop('sha256', None)
    frozen['sha256'] = canonical_sha256(frozen)
    validate(frozen)
    return frozen


def campaign_kwargs(protocol):
    validate(protocol)
    pipe = dict(protocol['pipeline'])
    out = {k: v for k, v in pipe.items() if k in ('protocol', 'conditions', 'arms', 'closure_mode',
                                                  'repair_search', 'max_rounds', 'improve_rounds',
                                                  'call_budget', 'historical_round_limit', 'feedback',
                                                  'reuse_repeats', 'candidates', 'construction',
                                                  'construction_budget', 'objective_search', 'empty_choice')}
    for key in ('conditions', 'arms'):
        if key in out:
            out[key] = tuple(out[key])
    return out


def assert_runnable(protocol, *, live, authorization=None):
    validate(protocol)
    if not live:
        return True
    if protocol['status'] != 'frozen':
        raise ProtocolError('live runs need a frozen protocol')
    if (protocol.get('success_criterion') or {}).get('delivery_gate') is not True:
        raise ProtocolError('a live protocol gates success on the delivered text (success_criterion.delivery_gate)')
    if not isinstance(authorization, dict):
        raise ProtocolError('live runs need a separate, explicit authorization record')
    if authorization.get('protocol_sha256') != protocol['sha256']:
        raise ProtocolError('authorization does not name this exact protocol hash')
    family = authorization.get('model_family')
    if family not in API_CONCURRENCY:
        raise ProtocolError('authorization must name the model family')
    if not isinstance(authorization.get('model'), str) or not authorization['model'].strip():
        raise ProtocolError('authorization must name the exact model')
    conc = authorization.get('max_concurrency')
    if type(conc) is not int or not 1 <= conc <= API_CONCURRENCY[family]:
        raise ProtocolError('authorization needs a concurrency between 1 and the API limit')
    code = authorization.get('code_sha256')
    if type(code) is not str or len(code) != 64 or any(c not in '0123456789abcdef' for c in code):
        raise ProtocolError('authorization must name the reviewed code (code_sha256)')
    if not authorization.get('granted_by'):
        raise ProtocolError('authorization must record who granted it and when')
    try:
        date.fromisoformat(str(authorization.get('granted_on')))
    except ValueError:
        raise ProtocolError('authorization must record who granted it and when (ISO date)') from None
    return True
