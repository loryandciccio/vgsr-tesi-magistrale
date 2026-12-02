"""B0 Direct Planning on the 60 three-day validation rows (cohort v3.0 baseline); one call per row, no feedback.

Same treatment as the train B0 (``b0.prepare_b0``): official ``direct_v1``
template rendered with the original query and reference information as one
user message, Qwen lab-qwen38, temperature 0, thinking off, 4096 output tokens;
the plan is parsed with ``parse_direct_v2`` and converted with
``evaluation_record_v2`` (T1/T2 only). Differences, outside the model-facing
request: the RQ0 v1.0 HTTPS transport (240 s request budget instead of 180 s),
the RQ0 WAL ledger and a frozen manifest over the validation rows. The official
evaluator is run separately and offline; it is never feedback.
"""
import hashlib
from pathlib import Path
import time

from . import rq0_v10_transport as transport
from .client import request_payload
from .config import GenerationConfig, MODELS
from .core.engine import read_events
from .direct_plan import evaluation_record_v2, parse_direct_v2
from .instrumented_planning import canonical, checksum
from .ledger import Ledger, LedgerError
from .prompting import load_template
from .rq0_v4_contracts import strict_json
from .rq0_v4_runner import write_exclusive
from .rq0_v7_campaign import admission_units
from .rq0_v9_live import ROOT
from .travelplanner import load_instance
from .travelplanner_validation import VALIDATION_SHA256

VERSION = 'b0-direct-v1-validation-v3.0'
SPLIT = 'validation'
ROOT_RELATIVE = 'results/rq0/v3_0/b0'
OUTPUT_CAP = 4096
MAX_INPUT_UNITS = 250000  # same local cap as a DAG node; bytes-based, not a token bound
CODE_FILES = ('b0_v30.py', 'direct_plan.py', 'prompting.py', 'travelplanner_validation.py')


def code_sha256():
    package = Path(__file__).resolve().parent
    return {name: hashlib.sha256((package/name).read_bytes()).hexdigest() for name in CODE_FILES}


def instance(row):
    return load_instance(ROOT/'data/travelplanner/validation.csv', split=SPLIT, row_index=row,
                         expected_sha256=VALIDATION_SHA256)


def request_for(row):
    prompt = load_template(family='official', name='direct_v1').render(instance(row))
    options = GenerationConfig(temperature=0, max_tokens=OUTPUT_CAP, reasoning_mode='off',
                               timeout_seconds=transport.REQUEST_SECONDS)
    payload = request_payload(MODELS['qwen'], prompt.messages, options)
    if admission_units(payload['messages']) > MAX_INPUT_UNITS:
        raise ValueError('local_input_units_cap_not_token_bound')
    return strict_json(canonical(dict(body=dict(version=VERSION, split=SPLIT, row=row, template_sha256=prompt.template_sha256,
                                                input_sha256=prompt.input_sha256), payload=payload)))


def candidate_for(row, content):
    """(candidate, reason): the evaluation_record_v2 row, or None with the parse failure."""
    inst = instance(row)
    parsed = parse_direct_v2(content or '', expected_days=inst.days)
    if not parsed.valid:
        return None, 'direct_format_invalid'
    record, _ = evaluation_record_v2(parsed, row_index=row, query=inst.query, reference_text=inst.reference_information)
    return record, None


def directory_for(row, root=None):
    return Path(root or ROOT/ROOT_RELATIVE)/f'row_{row:03}'


def manifest(rows):
    rows = tuple(rows)
    if len(set(rows)) != len(rows) or any(type(r) is not int or r < 0 for r in rows):
        raise ValueError('rows')
    entries = [dict(row=r, request_sha256=checksum(request_for(r)),
                    input_units=admission_units(request_for(r)['payload']['messages'])) for r in rows]
    return dict(version=VERSION, kind='B0_DIRECT', split=SPLIT, dataset_sha256=VALIDATION_SHA256, rows=entries,
                max_calls=len(rows), output_reserved=OUTPUT_CAP*len(rows), model='lab-qwen38', temperature=0,
                thinking_requested='off', retry=False, order='rows ascending; concurrency 1',
                template='official/direct_v1', parser='parse_direct_v2 + evaluation_record_v2 (T1/T2)',
                status='FROZEN_AWAITING_SEPARATE_OWNER_AUTHORIZATION', code_sha256=code_sha256(),
                official_evaluator='offline after freeze; never feedback',
                continue_policy='continue after an unparsable plan; stop at the first transport/credential error',
                root=ROOT_RELATIVE)


def run(frozen, *, authorized_manifest_sha256, exchange=None, root=None, log=print):
    if authorized_manifest_sha256 != checksum(frozen):
        raise ValueError('separate_authorization_required')
    if frozen != manifest([e['row'] for e in frozen['rows']]):
        raise ValueError('frozen_manifest_drift')
    if (exchange is None) != (root is None):
        raise ValueError('qualification_requires_injected_exchange_and_separate_root')
    base = Path(root or ROOT/ROOT_RELATIVE)
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    ledger = Ledger(base/'ledger'); summary = []
    for entry in frozen['rows']:
        request = request_for(entry['row'])
        if checksum(request) != entry['request_sha256']:
            raise ValueError('frozen_row_drift')
        directory = directory_for(entry['row'], root)
        directory.mkdir(parents=True, mode=0o700, exist_ok=False)
        write_exclusive(directory/'request.json', request)
        started = time.monotonic(); response = None; error = None
        with ledger.claim(entry['row'], f'b0:{SPLIT}:{entry["row"]}', manifest_sha256=checksum(frozen)) as claim:
            claim.transition('sending', attempts=1, request_sha256=checksum(request), authorization_sha256=authorized_manifest_sha256,
                             output_reserved=OUTPUT_CAP, input_units=entry['input_units'], retry=False, actual_server_usage=None)
            try:
                response = (exchange or transport.exchange)(request, transport.REQUEST_SECONDS)
                write_exclusive(directory/'response.json', response)
                claim.transition('completed', status='success', actual_server_usage=response.get('reported_usage'))
            except BaseException as failure:
                if read_events(base)[-1]['state'] != 'sending':
                    raise LedgerError('terminal_persistence_failure_replay_only') from None
                is_http = isinstance(failure, transport.HTTPSAttemptError)
                error = failure.kind if is_http else 'interrupted_or_persistence'
                write_exclusive(directory/'failure.json', dict(error=error, http_status=getattr(failure, 'http_status', None)))
                claim.transition('uncertain' if (not is_http or failure.uncertain) else 'completed', status='error',
                                 error_kind=error)
        row = dict(row=entry['row'], status='error' if error else 'completed', error=error,
                   seconds=round(time.monotonic()-started, 3))
        if response is not None:
            candidate, reason = candidate_for(entry['row'], response['content'])
            row.update(delivered=candidate is not None, reason=reason, finish_reason=response.get('finish_reason'))
        summary.append(row); log(row)
        if error:
            log(dict(stopped='systemic_error', row=entry['row'])); break
    write_exclusive(base/f'run-{checksum(frozen)[:16]}.json', dict(manifest_sha256=checksum(frozen), rows=summary))
    return summary


def collect(rows, root=None):
    """Read-only replay: {row: candidate or None}; the request must be unchanged."""
    out = {}
    for row in rows:
        directory = directory_for(row, root)
        if not (directory/'response.json').exists():
            out[row] = None; continue
        if strict_json((directory/'request.json').read_text()) != request_for(row):
            raise ValueError('b0_request_drift')
        out[row] = candidate_for(row, strict_json((directory/'response.json').read_text())['content'])[0]
    return out
