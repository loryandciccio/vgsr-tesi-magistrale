"""Preregistered campaigns on the trusted kernel: the only runner that applies the gate.

Phase 5. ``run_preregistered`` is the single entry point for a kernel_v1
experiment. It never contains network code: a live run passes a model factory
that wraps the reviewed transport. Before any model call it

1. checks the protocol with ``preregistration.assert_runnable`` (a live run needs
   a frozen protocol and a separate authorization naming its exact hash);
2. qualifies every benchmark spec on the protocol's development examples and
   refuses a qualification whose seal differs from the one frozen in the
   protocol (``qualification.seals``), so the spec, the examples and the
   qualification report are the ones that were preregistered;
3. refuses development examples that share an id or a request with a test instance;
4. enforces ``budgets.max_total_calls`` across all benchmarks and ablations
   (``CallCapReached`` stops the run, it is never retried);
5. records every call in one new ``gplan-replay-ledger/2`` per run.

``replay_check`` re-runs the same campaigns from the ledger alone and compares
them with the recorded ones, minus timings.
"""
import copy
import hashlib
import json
from pathlib import Path

from . import preregistration as prereg
from .benchmark import Benchmark
from .kernel import qualify_spec
from .ledger import Ledger, RecordingModel, ReplayMiss, ReplayModel, _phases
from .model import RunStop

ROOT = Path(__file__).resolve().parents[1]


class ExperimentError(RuntimeError):
    pass


class CallCapReached(RunStop):
    """``budgets.max_total_calls`` reached: the run stops (stopping rule)."""


def _reviewed_live_types():
    from live.backend import QwenModel
    from live.transport import QwenTransport, reviewed_exchange
    return QwenModel, QwenTransport, reviewed_exchange


def _launched():
    """This process is the isolated live entry point (``live/run_live.py``): ``-I -S``, with its
    import guard installed before any project module (A5-C3-N01 … N03)."""
    import sys
    return bool(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode) and any(
        type(f).__name__ == 'ImportGuard' and type(f).__module__ == '__main__' for f in sys.meta_path)


def _bind_live(model, protocol, authorization):
    """A live run uses only the reviewed adapter on the reviewed transport (F-04, A5-C-03).

    Self-declared identity is not enough: the model must be exactly
    ``live.backend.QwenModel`` (no subclass, no method replaced on the instance), its
    transport exactly ``live.transport.QwenTransport`` with the reviewed HTTPS exchange,
    both opened for this protocol hash. The identity is then read through the classes'
    own methods (model id, family, concurrency) and compared with the authorization.
    The loaded ``live`` modules must be exactly their source files, whose hash the
    authorization names (``code_sha256``), and the instances may hold only the
    reviewed callables (A5-C2-N01). Anything else stops the run before its first call.
    """
    QwenModel, QwenTransport, reviewed_exchange = _reviewed_live_types()
    if not _launched():
        raise ExperimentError('a live run starts only from live/run_live.py (python3 -I -S -B)')
    from live import integrity
    try:   # the loaded live code is the reviewed source the authorization names (A5-C2-N01)
        integrity.verify_loaded()
        if integrity.code_sha256() != authorization.get('code_sha256'):
            raise integrity.IntegrityError('the live code differs from the reviewed code the authorization names')
    except integrity.IntegrityError as exc:
        raise ExperimentError(f'live code not reviewed: {exc}') from None
    if type(model) is not QwenModel:
        raise ExperimentError(f'a live run admits only the reviewed adapter, not {type(model).__name__}')
    transport = vars(model).get('transport')
    if type(transport) is not QwenTransport:
        raise ExperimentError('a live adapter must use the reviewed transport')
    overridden = {'complete', 'attested_identity'} & set(vars(model)) | {'exchange', 'settings'} & set(vars(transport))
    if overridden:
        raise ExperimentError(f'live adapter methods replaced on the instance: {sorted(overridden)}')
    if vars(transport).get('exchange_factory') is not reviewed_exchange:
        raise ExperimentError('a live transport must use the reviewed HTTPS exchange')
    try:   # only the attributes the constructors set, with the reviewed clock, sleep and environment
        integrity.check_instances(model)
    except integrity.IntegrityError as exc:
        raise ExperimentError(str(exc)) from None
    if model.authorized_sha256 != protocol['sha256'] or transport.binding != protocol['sha256']:
        raise ExperimentError('the live adapter was not opened for this protocol hash')
    got = QwenModel.attested_identity(model)
    want = dict(model=authorization['model'], model_family=authorization['model_family'],
                protocol_sha256=protocol['sha256'])
    if any(got.get(k) != v for k, v in want.items()):
        raise ExperimentError(f'live adapter {got} does not match the authorization {want}')
    if type(got.get('max_concurrency')) is not int or not 1 <= got['max_concurrency'] <= authorization['max_concurrency']:
        raise ExperimentError('live adapter concurrency exceeds the authorization')
    return model


class _CallCap:
    def __init__(self, limit):
        self.limit, self.used = limit, 0

    def wrap(self, model):
        cap = self

        class Capped:
            # the wrapped model stays visible to the alias guard (A5-C-05)
            _inner = model

            def complete(self, task, payload):
                if cap.used >= cap.limit:
                    raise CallCapReached(f'max_total_calls={cap.limit} reached')
                cap.used += 1
                return model.complete(task, payload)
        return Capped()


def load_benchmark(name):
    """A benchmark of this repository, by name: ``domains/benchmarks/<name>/benchmark.json``.
    A path, or any name outside that folder, is refused (A5-C4-N01): the manifests a run
    may load are the ones the code hash of a live run covers."""
    import re
    base = (ROOT / 'domains' / 'benchmarks').resolve()
    if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9_]+', name):
        raise ExperimentError(f'benchmark {name!r}: a name of domains/benchmarks/, not a path')
    path = (base / name / 'benchmark.json').resolve()
    if path.parent.parent != base or not path.is_file():
        raise ExperimentError(f'benchmark {name!r}: not a benchmark of this repository')
    return Benchmark.load(path)


def development_set(bench, dev):
    """(examples, negatives, graded) for ``qualify_spec`` from records in the benchmark format.

    ``graded`` entries name a record, a plan and the benchmark's own verdict on it
    (``official_pass``), computed offline by the benchmark evaluator on development data.

    Requirements come from the record's attested extraction plus the instance
    constants and the spec defaults; nothing is extracted by a model here. The attested
    extraction is ``_oracle_extraction`` (computed by benchmark code, e.g. NATURAL PLAN
    Trip) or ``_attested_extraction`` (the onboarding's model extraction, re-grounded with
    the kernel rule and accepted by its gates: ``gplan.onboard_bridge``), never both.
    """
    spec = bench.spec
    examples, by_id, index = [], {}, {}
    # the benchmark's provenance, not the document, decides the mode (M1-C1-N06): an onboarded
    # benchmark takes only a development set attested by its own onboarding, checked against
    # the anchor its manifest holds; any other benchmark takes no attested extraction
    prov = (getattr(bench, 'manifest', None) or {}).get('provenance') or {}
    attested_set = prov.get('source') == 'onboarding'
    if attested_set:
        _check_attestation_binding(bench, dev)
    elif any('_attested_extraction' in r for r in dev['records']):
        raise ExperimentError('an attested extraction needs a benchmark written from an onboarding')
    for record in dev['records']:
        inst = bench.instance(record)
        if '_oracle_extraction' in record and '_attested_extraction' in record:
            raise ExperimentError(f'development record {inst.id}: two attested extractions')
        if inst.id in by_id:      # graded and negative entries name records by id (M1-E-01)
            raise ExperimentError(f'development record {inst.id}: duplicate id')
        if attested_set and '_attested_extraction' not in record:
            raise ExperimentError(f'development record {inst.id}: an attested set attests every record')
        if '_attested_extraction' in record:
            attested = _revalidated_extraction(spec, record['_attested_extraction'], inst)
        else:
            attested = record.get('_oracle_extraction') or {}
        reqs = {}
        for name, r in spec.requirements.items():
            if name in attested:
                reqs[name] = attested[name]['value']
            elif name in inst.constants:
                reqs[name] = inst.constants[name]
            else:
                reqs[name] = r.get('default')
        gold = inst.gold if inst.gold is not None else record['gold']   # parsed by the format layer if any
        ex = dict(id=inst.id, query=inst.query, catalogs=inst.catalogs, reqs=reqs, plan=dict(gold))
        index[inst.id] = len(examples)
        examples.append(ex)
        by_id[inst.id] = ex
    negatives = []
    for neg in dev.get('negatives', []):
        base = by_id[neg['record']]
        negatives.append(dict(catalogs=base['catalogs'], reqs=dict(base['reqs'], **neg.get('reqs', {})),
                              plan=dict(neg['plan'])))
    graded = []
    for g in dev.get('graded', []):
        base = by_id[g['record']]
        if attested_set and g.get('reqs'):
            # an official grade is about the record as it is: no other requirements (M1-E-02)
            raise ExperimentError(f'graded entry of {g["record"]}: requirements cannot be overridden')
        graded.append(dict(catalogs=base['catalogs'], reqs=dict(base['reqs'], **g.get('reqs', {})),
                           plan=dict(g['plan']), official_pass=g['official_pass'],
                           valid_alternative=g.get('valid_alternative'),
                           # with an objective the kernel compares the graded plan with the gold of
                           # its own example and record (qualify_spec, check 6); without one the
                           # entry is unchanged
                           **(dict(example=index[g['record']], record=g['record'])
                              if spec.objective is not None else {})))
    return examples, negatives, graded


def _check_attestation_binding(bench, dev):
    """An attested development set is the one of the onboarding the benchmark was written from,
    checked against the anchor of the benchmark manifest (M1-E-03, M1-C1-N05 … N07)."""
    from .onboard_bridge import BridgeError, check_attested_development
    try:
        check_attested_development(bench, dev)
    except (BridgeError, ValueError) as exc:
        raise ExperimentError(str(exc)) from None


def _revalidated_extraction(spec, attested, inst):
    """``_attested_extraction`` re-checked on load (M1-E-02): each value a query requirement of
    the spec, grounded in this record's request by the kernel rule, to the same value."""
    from .kernel.values import typed_equal
    from .planner import kernel_ground_requirement
    wanted = spec.query_requirements()
    if not isinstance(attested, dict):
        raise ExperimentError(f'development record {inst.id}: attested extraction is not a mapping')
    for name, a in attested.items():
        if name not in wanted or not isinstance(a, dict) or a.get('value') is None:
            raise ExperimentError(f'development record {inst.id}: attested {name!r} is not a stated requirement')
        value, issue = kernel_ground_requirement(wanted[name], dict(value=a['value'], evidence=a.get('evidence')),
                                                 inst.query)
        if issue is not None or not typed_equal(value, a['value']):
            raise ExperimentError(f'development record {inst.id}: attested {name!r} does not ground ({issue})')
    return attested


def qualify_benchmark(bench, dev, *, require_graded=False):
    examples, negatives, graded = development_set(bench, dev)
    if require_graded and not graded:
        raise ExperimentError(f'{bench.name}: the protocol requires graded development plans')
    tests = bench.instances()
    test_ids = {i.id for i in tests}
    test_queries = {' '.join(i.query.split()).lower() for i in tests}
    for ex in examples:
        if ex['id'] in test_ids or ' '.join(ex['query'].split()).lower() in test_queries:
            raise ExperimentError(f'{bench.name}: development example {ex["id"]} is a test instance')
    return qualify_spec(bench.spec, examples, negatives, graded=graded)


class Inputs:
    """Every file a preregistered run reads as data, read once (A5-LD-01).

    The development file, each benchmark manifest and each benchmark's test data are read
    into memory here, and the checks of a frozen protocol are made on those bytes:
    ``qualification.dev_examples_sha256``, ``split.data_sha256`` (required for every
    benchmark of a live protocol) and, inside the live entry point, the manifest hash its
    import guard holds. Qualification, the run and its replay then use only these bytes and
    these benchmark objects: no path is opened again, so a file replaced after the check
    is never read. ``code_sha256`` does not cover data files.
    """

    def __init__(self, protocol, *, live=False, dev_path=None):
        q = protocol.get('qualification') or {}
        self.protocol_sha256, self.live = protocol.get('sha256'), bool(live)
        self._dev = Path(dev_path or ROOT / q['dev_examples']).read_bytes()
        self.dev_sha256 = hashlib.sha256(self._dev).hexdigest()
        self.benches = {}
        for name in protocol['benchmarks']:
            bench = load_benchmark(name)
            bench.hold_data()
            self.benches[name] = bench
        guarded = _guard_manifest()
        for name, bench in self.benches.items():
            if guarded is not None and guarded.get(str(bench.manifest_path)) != bench.manifest_sha256:
                raise ExperimentError(f'{name}: the manifest differs from the hashed code of this live run')
        if protocol['status'] != 'frozen':
            return
        expected = q.get('dev_examples_sha256')
        if not expected or self.dev_sha256 != expected:
            raise ExperimentError('the development examples differ from the frozen protocol')
        fixed = (protocol.get('split') or {}).get('data_sha256')
        if live and (not isinstance(fixed, dict) or set(fixed) != set(protocol['benchmarks'])):
            raise ExperimentError('a live protocol fixes the sha256 of every benchmark\'s test data '
                                  '(split.data_sha256)')
        for name, sha in (fixed or {}).items():
            if name not in self.benches:
                raise ExperimentError(f'{name}: split.data_sha256 names a benchmark the protocol does not run')
            if self.benches[name].data_sha256 != sha:
                raise ExperimentError(f'{name}: the test data differ from the frozen protocol')

    def dev(self):
        """The development file, parsed from the bytes read once (a fresh structure per call)."""
        return json.loads(self._dev.decode('utf-8'))

    def bound_to(self, protocol, live):
        if self.protocol_sha256 != protocol.get('sha256') or self.live != bool(live):
            raise ExperimentError('these inputs were read for another protocol or mode')
        return self


def _guard_manifest():
    """The {path: sha256} of the live entry point's import guard, or None outside it."""
    import sys
    for f in sys.meta_path:
        if type(f).__name__ == 'ImportGuard' and type(f).__module__ == '__main__':
            return dict(f.manifest)
    return None


def qualifications(protocol, dev_path=None, *, inputs=None):
    inputs = inputs or Inputs(protocol, dev_path=dev_path)
    dev = inputs.dev()
    need = bool((protocol.get('qualification') or {}).get('require_graded'))
    return {name: qualify_benchmark(inputs.benches[name], dev['benchmarks'][name], require_graded=need)
            for name in protocol['benchmarks']}


def seal_protocol(protocol, dev_path=None):
    """Copy of a draft with the qualification seals of its benchmarks (before ``freeze``)."""
    out = copy.deepcopy(protocol)
    inputs = Inputs(out, dev_path=dev_path)     # the seals and the hash name the same bytes
    quals = qualifications(out, inputs=inputs)
    bad = {n: list(q.reasons) for n, q in quals.items() if not q.qualified}
    if bad:
        raise ExperimentError(f'specs not qualified: {bad}')
    out['qualification']['seals'] = {n: dict(spec_hash=q.spec_hash, seal=q.seal) for n, q in quals.items()}
    out['qualification']['dev_examples_sha256'] = inputs.dev_sha256
    return out


def _stamp(campaign, protocol):
    """Mark a campaign as produced by this runner under this protocol.

    ``run_campaign`` called directly never carries the stamp, so its output cannot
    pass for a preregistered result.
    """
    return dict(campaign, preregistration=dict(protocol_sha256=protocol.get('sha256'),
                                               protocol_name=protocol['name'], status=protocol['status'],
                                               primary_metric=primary_metric(protocol),
                                               delivery_gate=delivery_gate(protocol),
                                               pipeline=dict(arms=list(protocol['pipeline'].get('arms', [])),
                                                             conditions=list(protocol['pipeline'].get(
                                                                 'conditions', [])))))


def primary_metric(protocol):
    """The success criterion a protocol froze (A5 final audit F-05).

    ``success_criterion.primary_metric`` when the protocol names it; otherwise read from
    the frozen text: v3 declares ``kernel_pass`` for every arm, v2 the certificate for
    R4/R5 and ``kernel_pass`` for Global (``mixed_v2``).
    """
    named = (protocol.get('success_criterion') or {}).get('primary_metric')
    if named in ('kernel_pass', 'mixed_v2'):
        return named
    return 'kernel_pass' if str((protocol.get('metrics') or {}).get('primary', '')).startswith('kernel_pass') else 'mixed_v2'


def delivery_gate(protocol):
    """True when the frozen criterion also needs the delivered text to be the plan (A5-C-06):
    ``success_criterion.delivery_gate``. Required for a live protocol; v2/v3 do not set it."""
    return (protocol.get('success_criterion') or {}).get('delivery_gate') is True


def _sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _check_dev_file(protocol):
    """The checks of ``Inputs`` alone (kept for callers that only check)."""
    Inputs(protocol)


def _check_test_data(protocol, live):
    """The checks of ``Inputs`` alone (kept for callers that only check)."""
    Inputs(protocol, live=live)


def _variants(protocol):
    yield 'main', {}
    for abl in protocol.get('ablations', []):
        yield abl['id'], {k: v for k, v in abl.items() if k != 'id'}


def run_preregistered(protocol, base_factory, *, live=False, authorization=None, ledger=None,
                      allow_draft=False, limit=None, inputs=None):
    """Run every benchmark and ablation of a protocol; returns (results, ledger).

    ``base_factory(instance, phase)`` returns a fresh model for one phase. ``inputs`` (an
    ``Inputs`` read for this protocol and mode) lets the caller replay on the same bytes;
    without it the data are read once here.
    """
    prereg.assert_runnable(protocol, live=live, authorization=authorization)
    if protocol['status'] != 'frozen' and not allow_draft:
        raise ExperimentError('a preregistered run needs a frozen protocol')
    if limit is not None and protocol['status'] == 'frozen':
        raise ExperimentError('a frozen protocol fixes the test instances: no limit')
    inputs = (inputs or Inputs(protocol, live=live)).bound_to(protocol, live)
    seals = (protocol.get('qualification') or {}).get('seals') or {}
    quals = qualifications(protocol, inputs=inputs)
    for name, q in quals.items():
        frozen_seal = seals.get(name, {})
        if not q.covers(inputs.benches[name].spec):
            raise ExperimentError(f'{name}: spec not qualified: {list(q.reasons)}')
        if protocol['status'] == 'frozen' and (frozen_seal.get('seal') != q.seal
                                               or frozen_seal.get('spec_hash') != q.spec_hash):
            raise ExperimentError(f'{name}: qualification differs from the frozen protocol')
    header = dict(protocol_sha256=protocol.get('sha256'), protocol_name=protocol['name'],
                  mode='live' if live else 'offline', limit=limit, runner_concurrency=1)
    if live:
        header['authorization'] = {k: authorization[k] for k in _AUTH_KEYS}
    expected = Ledger(header).header
    ledger = ledger if ledger is not None else Ledger(header)
    if ledger.entries:
        raise ExperimentError('a preregistered run needs a new, empty ledger')
    if ledger.header != expected:   # a ledger given by the caller states exactly this run (A5-C-04)
        raise ExperimentError('the ledger header differs from this run (protocol, mode, limit, authorization)')
    _check_ledger_header(protocol, ledger, live)
    cap = _CallCap(protocol['budgets'].get('max_total_calls') or 0) if protocol['budgets'].get(
        'max_total_calls') is not None else _CallCap(float('inf'))
    base_kwargs = prereg.campaign_kwargs(protocol)
    results = {}
    source = base_factory
    if live:
        def base_factory(inst, phase_label):
            return _bind_live(source(inst, phase_label), protocol, authorization)
    try:
        _run_variants(protocol, inputs, base_kwargs, base_factory, ledger, cap, quals, limit, results)
    except BaseException as exc:
        # the calls made so far stay on record: the caller saves them (never a result)
        exc.partial_ledger = ledger
        raise
    ledger.verify()
    return results, ledger


def _run_variants(protocol, inputs, base_kwargs, base_factory, ledger, cap, quals, limit, results):
    from .pipeline import run_campaign
    for variant, override in _variants(protocol):
        kwargs = dict(base_kwargs, **override)
        for name in protocol['benchmarks']:
            bench = inputs.benches[name]

            def phase(inst, *parts, _v=variant):
                return f'{_v}:' + _phases(inst, *parts)

            factories = dict(
                condition_model_factory=lambda c, inst: RecordingModel(
                    cap.wrap(base_factory(inst, phase(inst, c))), ledger, phase(inst, c)),
                arm_model_factory=lambda a, c, inst: RecordingModel(
                    cap.wrap(base_factory(inst, phase(inst, c, a))), ledger, phase(inst, c, a)))
            results[f'{variant}/{name}'] = _stamp(run_campaign(
                bench, lambda inst: RecordingModel(cap.wrap(base_factory(inst, phase(inst))), ledger, phase(inst)),
                limit, qualification=quals[name], **factories, **kwargs), protocol)


_AUTH_KEYS = ('protocol_sha256', 'model', 'model_family', 'max_concurrency', 'code_sha256', 'granted_by',
              'granted_on')


def _check_ledger_header(protocol, ledger, live):
    """The ledger names this protocol and mode; a live one carries a valid authorization
    for this exact hash, and every ledger records the runner's concurrency of 1 (A5-C-04)."""
    header = ledger.header
    if header.get('runner_concurrency') != 1:
        raise ExperimentError('the ledger does not record the runner concurrency')
    if live:
        auth = header.get('authorization')
        if not isinstance(auth, dict) or set(auth) != set(_AUTH_KEYS):
            raise ExperimentError('a live ledger must record the whole authorization')
        try:
            prereg.assert_runnable(protocol, live=True, authorization=auth)
        except Exception as exc:
            raise ExperimentError(f'the ledger authorization is not valid for this protocol: {exc}') from None
    elif 'authorization' in header:
        raise ExperimentError('an offline ledger carries no live authorization')
    if header.get('protocol_sha256') != protocol.get('sha256') or header.get('protocol_name') != protocol['name']:
        raise ExperimentError('the ledger was not recorded under this protocol')
    if header.get('mode') != ('live' if live else 'offline'):
        raise ExperimentError('the ledger mode differs from the replayed mode')
    if protocol['status'] == 'frozen' and header.get('limit') is not None:
        raise ExperimentError('a ledger of a frozen protocol cannot cover only part of the instances')


def replay(protocol, ledger, *, live=False, consumed=None, inputs=None):
    """The same campaigns served only by the ledger (fails closed on any unrecorded call).

    The ledger must name this protocol (hash, name, mode). ``consumed`` collects
    the ``seq`` of every served entry, so ``replay_check`` can prove that no
    recorded call was left over.
    """
    ledger.verify()
    _check_ledger_header(protocol, ledger, live)
    inputs = (inputs or Inputs(protocol, live=live)).bound_to(protocol, live)
    consumed = set() if consumed is None else consumed
    quals = qualifications(protocol, inputs=inputs)
    base_kwargs = prereg.campaign_kwargs(protocol)
    results = {}
    from .pipeline import run_campaign
    for variant, override in _variants(protocol):
        kwargs = dict(base_kwargs, **override)
        for name in protocol['benchmarks']:
            bench = inputs.benches[name]

            def phase(inst, *parts, _v=variant):
                return f'{_v}:' + _phases(inst, *parts)

            results[f'{variant}/{name}'] = _stamp(run_campaign(
                bench, lambda inst: ReplayModel(ledger, phase(inst), consumed), ledger.header.get('limit'),
                qualification=quals[name],
                condition_model_factory=lambda c, inst: ReplayModel(ledger, phase(inst, c), consumed),
                arm_model_factory=lambda a, c, inst: ReplayModel(ledger, phase(inst, c, a), consumed),
                **kwargs), protocol)
    return results


def _strip_timings(obj):
    if isinstance(obj, dict):
        return {k: _strip_timings(v) for k, v in obj.items() if k not in ('elapsed_seconds', 'seconds')}
    if isinstance(obj, list):
        return [_strip_timings(v) for v in obj]
    return obj


def replay_check(protocol, results, ledger, *, live=False, inputs=None):
    """True iff the ledger, replayed alone, reproduces ``results`` exactly (timings aside)
    and every recorded call was served exactly once (no orphan, no missing call).

    A ledger recorded under another protocol raises ``ExperimentError``.
    """
    consumed = set()
    try:
        again = replay(protocol, ledger, live=live, consumed=consumed, inputs=inputs)
    except ReplayMiss:
        return False    # a call the ledger does not hold: never invented
    a = json.dumps(_strip_timings(results), sort_keys=True, default=str)
    b = json.dumps(_strip_timings(again), sort_keys=True, default=str)
    return a == b and consumed == set(range(len(ledger.entries)))


def _success(arm, record, metric, gate=False):
    """The frozen criterion for one final state of an arm.

    ``kernel_pass``: the kernel verdict of the final state, the same for every arm.
    ``mixed_v2``: the certificate for R4/R5 and ``kernel_pass`` for Global (protocol v2).
    With the delivery gate, the exported text must also be read back, by the rules and
    by the benchmark's evaluator view, as exactly that plan (``export_roundtrip.ok``);
    a state without that check is not delivered. The certificate is always reported on
    its own column, whatever the criterion.
    """
    kernel_pass = bool((record.get('kernel') or {}).get('kernel_pass'))
    ok = bool(record.get('certified')) if metric == 'mixed_v2' and arm != 'global' else kernel_pass
    return ok and (not gate or _delivered(record) is True)


def _delivered(record):
    rt = record.get('export_roundtrip')
    return None if rt is None else rt.get('ok') is True


def certificate_table(results, arms=None, conditions=None, *, objective=False):
    """One row per variant, benchmark, episode, condition and arm: the same episodes for every arm.

    ``arms``/``conditions`` default to the stamped protocol's pipeline (or to the
    ones seen). ``source`` says where the final state comes from:

    * ``repair``: the arm ran;
    * ``initial``: the arm did not run because S0 was already valid (Global is only
      run on a failing S0 or with an objective): its final state is S0, judged with
      the arm's own criterion (``kernel_pass`` for Global);
    * ``extraction_failed`` / ``not_attempted``: no final state, never a success.

    ``success`` follows the criterion stamped from the frozen protocol (``primary_metric``);
    ``kernel_pass`` and ``certified`` are always reported on their own columns.

    ``objective=True`` (opt-in: the default rows are unchanged) adds the kernel's exact
    objective of the final state (``objective``) and of S0 (``s0_objective``), as JSON numbers
    (int, exact float or ``"p/q"``), and the construction search outcome (``search_outcome``:
    ``best_found``, ``budget_exhausted``, ``complete``, ``no_alternative`` or None). None of
    them is a success or an optimum: see ``optimality_table``.
    """
    rows = []
    for key, campaign in sorted(results.items()):
        variant, bench = key.split('/', 1)
        stamp = campaign.get('preregistration') or {}
        pipe = stamp.get('pipeline') or {}
        metric = stamp.get('primary_metric', 'kernel_pass')
        gate = stamp.get('delivery_gate') is True
        arm_list = list(arms or pipe.get('arms') or sorted({a for ep in campaign['episodes']
                                                            for rec in (ep.get('conditions') or {}).values()
                                                            for a in rec.get('repair', {})}))
        cond_list = list(conditions or pipe.get('conditions') or sorted({c for ep in campaign['episodes']
                                                                         for c in (ep.get('conditions') or {})}))
        for ep in campaign['episodes']:
            for cond in cond_list:
                rec = (ep.get('conditions') or {}).get(cond)
                for arm in arm_list:
                    r = (rec or {}).get('repair', {}).get(arm)
                    if r is not None:
                        source, state = 'repair', r
                    elif rec is None:
                        source, state = ('extraction_failed' if ep.get('extraction_failed') else 'not_attempted'), None
                    elif arm == 'global' and (rec['construction'].get('kernel') or {}).get('kernel_pass'):
                        source, state = 'initial', rec['construction']
                    else:
                        source, state = 'not_attempted', None
                    cert = (state or {}).get('certificate') or {}
                    kern = (state or {}).get('kernel') or {}
                    # the certificate when the arm has one (R4/R5), otherwise the kernel
                    # verdict itself (Global, S0): state, assumptions and blocking are never dropped
                    judged = cert or kern
                    rows.append(dict(variant=variant, benchmark=bench, episode=ep['id'], condition=cond, arm=arm,
                                     source=source, success=state is not None and _success(arm, state, metric, gate),
                                     delivered=None if state is None else _delivered(state),
                                     success_metric=('certified' if metric == 'mixed_v2' and arm != 'global'
                                                     else 'kernel_pass'),
                                     certified=bool((state or {}).get('certified')), state=judged.get('state'),
                                     kernel_state=kern.get('state'),
                                     kernel_pass=bool(kern.get('kernel_pass')),
                                     assumptions=list(judged.get('assumptions', [])),
                                     blocking=list(judged.get('blocking', [])),
                                     calls=(0 if source == 'initial' else (state or {}).get(
                                         'wallet_calls', ((state or {}).get('cost') or {}).get('calls')))))
                    if objective:
                        construction = (rec or {}).get('construction') or {}
                        rows[-1].update(
                            objective=kern.get('objective') if state is not None else None,
                            s0_objective=(construction.get('kernel') or {}).get('objective'),
                            search_outcome=(construction.get('search') or {}).get('outcome'))
    return rows


def _exact(v):
    """A JSON number of the kernel (int, exact float, "p/q") as a Fraction; None stays None."""
    from fractions import Fraction
    if v is None or isinstance(v, bool):
        return None
    return Fraction(v)


def optimality_table(results, references, arms=None, conditions=None):
    """Rows of ``certificate_table(objective=True)`` compared, after the run, with a reference optimum.

    ``references`` maps an episode id (or ``"benchmark/episode"``) to
    ``dict(optimum=<number>, sense='max'|'min', source=<how it was computed>)``. The
    reference comes from outside the run (an independent solver or enumerator, or the
    benchmark's own gold) and never reaches construction or repair. Added columns:

    * ``reference`` / ``reference_source``: the optimum and where it comes from (None without one);
    * ``optimum_reached``: the final state passes the kernel and its objective equals the
      reference; None without a reference or an objective;
    * ``gap``: how far the objective is from the reference, in the sense's direction (0 when
      reached), None when not computable;
    * ``better_than_reference``: a valid plan better than the reference, i.e. a wrong reference.

    ``success`` is left as the frozen criterion: reaching the optimum is a separate column.
    """
    rows = certificate_table(results, arms, conditions, objective=True)
    for r in rows:
        ref = references.get(f"{r['benchmark']}/{r['episode']}", references.get(r['episode']))
        r.update(reference=None, reference_source=None, optimum_reached=None, gap=None, better_than_reference=None)
        if ref is None:
            continue
        if ref.get('sense') not in ('max', 'min'):
            raise ExperimentError(f'reference of {r["episode"]}: sense must be max or min')
        best, value = _exact(ref.get('optimum')), _exact(r['objective'])
        r.update(reference=ref.get('optimum'), reference_source=ref.get('source'))
        if best is None or value is None or not r['kernel_pass']:
            r['optimum_reached'] = False if best is not None and r['state'] is not None else None
            continue
        gap = best - value if ref['sense'] == 'max' else value - best
        from .kernel_bridge import json_number
        r.update(optimum_reached=gap == 0, gap=json_number(max(gap, 0)), better_than_reference=gap < 0)
    return rows
