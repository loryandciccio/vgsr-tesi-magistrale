"""From an accepted onboarding to a ``kernel_v1`` benchmark, mechanically (no artifact by hand).

Plan: docs/piano_meeting_planning_20261124.md, P2 (decisions E1-E3 of 24/11/2026).

* ``benchmark_manifest``: the onboarding's manifest (spec, reading rules, export template,
  all data proposed by the model and accepted by the gates) becomes a benchmark manifest
  for ``domains/benchmarks/<name>/benchmark.json``, unchanged but for its name and data path,
  plus ``provenance`` (the sha256 of the onboarding manifest, which binds the development set).
  The parser is the declarative ``gplan.rules:record``; no benchmark code is written.
* ``write_benchmark``: writes it once; an existing manifest is never overwritten.
* ``attested_development``: the development file ``qualify_spec`` needs. The requirements of
  each development record are the onboarding's own model extraction (the values its gates
  accepted), re-grounded with the kernel rule (``kernel_ground_requirement``) and stored as
  ``_attested_extraction``. A record whose extraction is missing, does not ground under the
  kernel rule, or grounds to another value than the one the gates used is left out and
  reported. Graded entries are the onboarding's graded answers (official grades computed on
  development data only), read with the accepted answer rules. Every extraction is bound to
  its record by index, id, query and digest; graded answers follow their record by content;
  the benchmark must be the one written from this onboarding (audit M1-E-01, M1-E-03).
  ``experiment.development_set`` re-checks every attested value on load (M1-E-02).

The trusted anchor is the benchmark manifest (under ``code_sha256`` once in
``domains/benchmarks``). Its ``provenance`` names the identity of the whole configuration
(``benchmark_identity``: everything but name, data path and provenance) and the digest of the
onboarding's development extractions and graded answers. On load an onboarded benchmark
requires an attested development set, and every record, value and graded answer of it is
checked against that anchor (M1-C1-N05 … N07).

The delivery check of such a benchmark during a run is the read-back with its own answer
rules (``export.roundtrip`` without ``delivery``): the official evaluator is used only on
development data and at the end, on the exports (E2).
"""
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import re

from .kernel.values import typed_equal
from .onboard import answer_digest, record_digest
from .planner import kernel_ground_requirement
from .rules import read_output
from .spec import Spec

PARSER = 'gplan.rules:record'
_NAME = re.compile(r'[a-z0-9_]+')


class BridgeError(ValueError):
    pass


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def benchmark_identity(manifest):
    """sha256 of a benchmark's whole configuration but its name, data path and provenance."""
    m = copy.deepcopy(manifest)
    for k in ('name', 'provenance'):
        m.pop(k, None)
    if isinstance(m.get('data'), dict):
        m['data'].pop('path', None)
    return _sha(m)


def development_anchor(extractions, graded, records):
    """sha256 of the onboarding's development records, extractions and graded answers."""
    return _sha(dict(extractions=extractions or [], graded=graded or [], records=records or []))


def _anchor_of(result):
    return development_anchor(result.get('dev_extractions'), result.get('dev_graded'), result.get('dev_records'))


def _triples(graded_digests):
    return Counter((g['record_sha256'], g['answer_sha256'], bool(g['grade'])) for g in graded_digests or [])


def expected_attestation(spec, records, extractions, graded_digests):
    """What the development set of an onboarding must hold, from its anchored data alone:
    the record digests included, the exclusion report and the graded answers due (as a
    multiset of (record digest, answer digest, grade)). Shared by the bridge and the load."""
    by_index = {e['index']: e for e in extractions or []}
    included, excluded, values = [], {}, {}
    for r in records or []:
        rid, e = str(r.get('id')), by_index.get(r['index'])
        if e is None:
            excluded[rid] = 'no_extraction'
            continue
        attested, reason = attest_values(spec, e, e['query'])
        if reason is not None:
            excluded[rid] = reason
            continue
        included.append(r['record_sha256'])
        values[r['record_sha256']] = attested
    due = Counter({t: n for t, n in _triples(graded_digests).items() if t[0] in set(included)})
    graded_excluded = sum(n for t, n in _triples(graded_digests).items() if t[0] not in set(included))
    return dict(included=included, excluded=excluded, values=values, graded_due=due,
                graded_excluded=graded_excluded)


def attest_values(spec, e, query):
    """The attested requirement values of one onboarding extraction ``e``, re-grounded with the
    kernel rule: (values, None), or (None, reason) when a value does not ground or grounds to
    another value than the one the onboarding gates used."""
    attested = {}
    for name, req in spec.query_requirements().items():
        answer = (e.get('answers') or {}).get(name)
        value, issue = kernel_ground_requirement(req, answer, query)
        if issue is not None:
            return None, f'{name}: {issue}'
        if not typed_equal(value, (e.get('reqs') or {}).get(name)):
            return None, f'{name}: grounds to another value than the gates used'
        if value is not None and isinstance(answer, dict) and answer.get('value') is not None:
            attested[name] = dict(value=value, evidence=answer.get('evidence'))
        # otherwise not stated: the qualification uses the spec default, as in a run
    return attested, None


def benchmark_manifest(result, name, data_path):
    """The benchmark manifest of an accepted onboarding ``result`` (``Onboarding.run()``)."""
    if not isinstance(result, dict) or result.get('accepted') is not True or not result.get('manifest'):
        raise BridgeError('only an accepted onboarding becomes a benchmark')
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise BridgeError(f'benchmark name {name!r}: lowercase letters, digits and underscores')
    m = copy.deepcopy(result['manifest'])
    if m.get('parser') != PARSER:
        raise BridgeError(f'an onboarded benchmark is read by {PARSER}')
    missing = [k for k in ('spec', 'data', 'extract', 'read_gold', 'export') if m.get(k) is None]
    if missing:
        raise BridgeError(f'onboarding manifest without {missing}')
    if not (m['data'] or {}).get('id'):
        raise BridgeError('the onboarding fields name no record id')
    Spec.from_dict(m['spec'])          # type-checked again, as the run will load it
    out = dict(name=name, spec=m['spec'], parser=PARSER, data=dict(m['data'], path=str(data_path)),
               extract=m['extract'], read_gold=m['read_gold'], export=m['export'])
    out['provenance'] = dict(source='onboarding', onboarding_manifest_sha256=_sha(result['manifest']),
                             benchmark_identity_sha256=benchmark_identity(out),
                             development_sha256=_anchor_of(result))
    return out


def write_benchmark(manifest, root):
    """Write ``<root>/<name>/benchmark.json`` once; returns (path, sha256 of the bytes written)."""
    name = manifest.get('name')
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise BridgeError(f'benchmark name {name!r}')
    path = Path(root) / name / 'benchmark.json'
    if path.exists():
        raise BridgeError(f'{path} exists: a benchmark manifest is never overwritten')
    raw = (json.dumps(manifest, indent=1, sort_keys=True, ensure_ascii=False) + '\n').encode('utf-8')
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'xb') as fh:
        fh.write(raw)
    return path, hashlib.sha256(raw).hexdigest()


def attested_development(result, bench, records, graded=()):
    """The development file for ``experiment.qualify_benchmark`` of an onboarded ``bench``.

    ``records``: the development records given to the onboarding, in the same order.
    ``graded``: the onboarding's ``(record, answer_text, official_grade)`` triples.
    Returns ``dict(records, graded, negatives, attestation)``.
    """
    if not isinstance(result, dict) or result.get('accepted') is not True:
        raise BridgeError('only an accepted onboarding attests a development set')
    # the benchmark must be the one written from this onboarding, all of it (M1-E-03, M1-C1-N07)
    prov = bench.manifest.get('provenance') or {}
    identity = benchmark_identity(bench.manifest)
    anchor = _anchor_of(result)
    if (prov.get('onboarding_manifest_sha256') != _sha(result['manifest'])
            or identity != benchmark_identity(result['manifest']) or prov.get('benchmark_identity_sha256') != identity
            or prov.get('development_sha256') != anchor):
        raise BridgeError('the benchmark was not written from this onboarding')
    extractions = {e['index']: e for e in result.get('dev_extractions') or []}
    anchored_graded = {(g['record_sha256'], g['answer_sha256'], g['grade']) for g in result.get('dev_graded') or []}
    fields = bench.manifest['data']
    spec = bench.spec
    rids = [str(record.get(fields['id'])) for record in records]
    if len(set(rids)) != len(rids):
        raise BridgeError('development records with the same id')
    # all and only the records given to the onboarding, in its order (C2-N04)
    if [record_digest(r) for r in records] != [r['record_sha256'] for r in result.get('dev_records') or []]:
        raise BridgeError('not the development records given to the onboarding, in its order')
    # all and only the graded answers the onboarding used (C2-N03)
    if Counter((record_digest(r), answer_digest(a), bool(g)) for r, a, g in graded) != _triples(result.get('dev_graded')):
        raise BridgeError('not the graded answers the onboarding used')
    out, excluded, by_digest = [], {}, {}
    for index, record in enumerate(records):
        rid = rids[index]
        if '_oracle_extraction' in record or '_attested_extraction' in record:
            raise BridgeError(f'development record {rid} already carries an extraction')
        e = extractions.get(index)
        query = record.get(fields['query'])
        if e is None:
            excluded[rid] = 'no_extraction'
            continue
        # the same record the onboarding read: index, id, query and digest (M1-E-01)
        if e['query'] != query or str(e.get('id')) != rid or e.get('record_sha256') != record_digest(record):
            raise BridgeError(f'development record {rid}: not the record the onboarding read')
        attested, reason = attest_values(spec, e, query)
        if reason is not None:
            excluded[rid] = reason
            continue
        out.append(dict(copy.deepcopy(record), _attested_extraction=attested))
        by_digest[record_digest(record)] = rid
    graded_out, graded_excluded = [], 0
    for record, answer, grade in graded:
        digest = record_digest(record)
        if (digest, answer_digest(answer), bool(grade)) not in anchored_graded:
            raise BridgeError('a graded answer the onboarding did not grade')
        rid = by_digest.get(digest)      # the graded answer's record, by content
        if rid is None:
            graded_excluded += 1
            continue
        graded_out.append(dict(record=rid, record_sha256=digest, answer=str(answer),
                               plan=read_output(str(answer), bench.manifest['read_gold']),
                               official_pass=bool(grade)))
    return dict(records=out, graded=graded_out, negatives=[],
                attestation=dict(source='onboarding', rule='kernel_ground_requirement',
                                 included=len(out), excluded=excluded, graded_excluded=graded_excluded,
                                 onboarding_manifest_sha256=_sha(result['manifest']),
                                 benchmark_identity_sha256=identity,
                                 extractions=copy.deepcopy(result.get('dev_extractions') or []),
                                 graded_digests=copy.deepcopy(result.get('dev_graded') or []),
                                 records=copy.deepcopy(result.get('dev_records') or [])))


def check_attested_development(bench, dev):
    """An onboarded benchmark's development set checked against its manifest (on load).

    Raises ``BridgeError``. The manifest's provenance is the anchor: the configuration must be
    the one it names, the extractions and graded digests the development set carries must be
    the ones it names, every record must be one of those extractions, attested with exactly the
    values the kernel rule grounds from them, and every extraction that grounds must be there;
    every graded answer must be one the onboarding graded, of the record it names, read with
    the benchmark's rules (M1-C1-N05 … N07).
    """
    prov = bench.manifest.get('provenance') or {}
    a = dev.get('attestation') or {}
    identity = benchmark_identity(bench.manifest)
    if prov.get('source') != 'onboarding' or prov.get('benchmark_identity_sha256') != identity:
        raise BridgeError('the benchmark configuration is not the one its provenance names')
    if (a.get('source') != 'onboarding' or a.get('benchmark_identity_sha256') != identity
            or a.get('onboarding_manifest_sha256') != prov.get('onboarding_manifest_sha256')
            or development_anchor(a.get('extractions'), a.get('graded_digests'), a.get('records'))
            != prov.get('development_sha256')):
        raise BridgeError("the development set is not bound to this benchmark's onboarding")
    fields, spec = bench.manifest['data'], bench.spec
    want = expected_attestation(spec, a['records'], a['extractions'], a['graded_digests'])
    by_digest = {e.get('record_sha256'): e for e in a['extractions']}
    seen, digests = [], {}
    for record in dev.get('records') or []:
        if '_oracle_extraction' in record or not isinstance(record.get('_attested_extraction'), dict):
            raise BridgeError('an onboarded benchmark is qualified on attested records only')
        raw = {k: v for k, v in record.items() if k != '_attested_extraction'}
        digest = record_digest(raw)
        e = by_digest.get(digest)
        rid = str(raw.get(fields['id']))
        if e is None or str(e.get('id')) != rid or e.get('query') != raw.get(fields['query']) or digest in seen:
            raise BridgeError(f'development record {rid}: not a record the onboarding read')
        if digest not in want['values'] or _sha(want['values'][digest]) != _sha(record['_attested_extraction']):
            raise BridgeError(f'development record {rid}: attested values are not the onboarding ones')
        seen.append(digest)
        digests[rid] = digest
    # all and only the included records, in the onboarding's order (nothing attested left out)
    if seen != want['included']:
        raise BridgeError('the development records are not all and only the ones the onboarding attests')
    # the exclusion report is the one the anchor gives (C2-N04)
    if (a.get('included') != len(want['included']) or a.get('excluded') != want['excluded']
            or a.get('graded_excluded') != want['graded_excluded']):
        raise BridgeError('the attestation report is not the one of the onboarding')
    got = Counter()
    for g in dev.get('graded') or []:
        rid = g.get('record')
        if rid not in digests or g.get('record_sha256') != digests[rid] or 'answer' not in g \
                or type(g.get('official_pass')) is not bool \
                or _sha(g.get('plan')) != _sha(read_output(str(g['answer']), bench.manifest['read_gold'])) \
                or g.get('reqs') or g.get('valid_alternative') is not None:
            raise BridgeError(f'graded entry of {rid}: not an answer the onboarding graded for that record')
        got[(digests[rid], answer_digest(g['answer']), g['official_pass'])] += 1
    # all and only the graded answers due, with their multiplicity (C2-N03)
    if got != want['graded_due']:
        raise BridgeError('the graded answers are not all and only the ones the onboarding graded')
    if dev.get('negatives'):
        raise BridgeError('an onboarded development set has no hand-written negatives')
