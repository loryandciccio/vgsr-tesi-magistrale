"""Benchmark manifest: the declarative entry point for any planning dataset.

A new benchmark needs one JSON manifest (and a spec, written or induced)::

    {
      "name": "...",
      "data":    {"path": "data.jsonl", "id": "id", "query": "query", "context": "context",
                  "constants": "problem", "gold": "gold"},
      "spec":    "spec.json" | "package.module:ATTRIBUTE",
      "catalogs": "direct" | [ {"match": regex, "catalog": name, "key": template, ...} ],
      "export":  {template, see gplan.export},
      "ground":  {"catalog": "actions", "objects": "objects", "schemas": [...]}  (optional, STRIPS)
      "parser":  "formats.module:function"   (optional format layer for natural-language contexts;
                                      returns {catalogs, constants, gold, issues})
      "official": {"command": [...], "note": "..."}        (optional, never repair feedback)
    }

Paths are relative to the manifest. Code references are resolved by ``gplan.coderef``. Data may be JSONL, a JSON list or CSV.
"""
from dataclasses import dataclass, field
import csv
import hashlib
import json
from pathlib import Path

from .coderef import resolve
from .ingest import ground_actions, map_catalogs, parse_context
from .spec import Spec


@dataclass
class Instance:
    id: str
    query: str
    catalogs: dict
    constants: dict
    gold: dict | None
    issues: list = field(default_factory=list)
    raw: dict = field(default_factory=dict)


def _load_records(path):
    return _parse_records(path.read_bytes(), path.suffix)


def _parse_records(data, suffix):
    """The records of a data file, from its bytes (a fresh structure on every call)."""
    text = data.decode('utf-8')
    if suffix == '.jsonl':
        return [json.loads(l) for l in text.splitlines() if l.strip()]
    if suffix == '.csv':
        return list(csv.DictReader(text.splitlines()))
    data = json.loads(text)
    if isinstance(data, list):
        return data
    if 'records' in data:
        return data['records']
    return [dict(id=k, **v) for k, v in data.items()]  # {example_id: record}, e.g. NATURAL PLAN


def _load_spec(ref, base):
    if isinstance(ref, dict):
        return ref
    if ':' in ref and not ref.endswith('.json'):
        return resolve(ref)
    return json.loads((base/ref).read_text(encoding='utf-8'))


class Benchmark:
    def __init__(self, manifest, base=Path('.')):
        self.manifest, self.base = manifest, Path(base)
        self.name = manifest['name']
        self.spec_dict = _load_spec(manifest['spec'], self.base)
        self.spec = Spec.from_dict(self.spec_dict)
        self.export_template = manifest.get('export')
        self.official = manifest.get('official')

    @classmethod
    def load(cls, path):
        """From the manifest's bytes, read once; ``manifest_sha256`` names those bytes."""
        path = Path(path)
        raw = path.read_bytes()
        bench = cls(json.loads(raw.decode('utf-8')), path.parent)
        bench.manifest_path, bench.manifest_sha256 = path.resolve(), hashlib.sha256(raw).hexdigest()
        return bench

    def data_path(self):
        return self.base / self.manifest['data']['path']

    def hold_data(self):
        """Read the data file once and keep its bytes (A5-LD-01): from now on ``instances``
        parses only these bytes, never the file again. Returns their sha256."""
        path = self.data_path()
        self._data = (path.read_bytes(), path.suffix)
        self.data_sha256 = hashlib.sha256(self._data[0]).hexdigest()
        return self.data_sha256

    def instance(self, record):
        d = self.manifest['data']
        if self.manifest.get('parser'):  # format layer for natural-language contexts
            parsed = resolve(self.manifest['parser'])(record, self.manifest)
            return Instance(str(record.get(d.get('id', 'id'))), record[d.get('query', 'query')], parsed['catalogs'],
                            parsed.get('constants', {}), parsed.get('gold'), parsed.get('issues', []), record)
        context = record.get(d.get('context', 'context'), {})
        rules = self.manifest.get('catalogs', 'direct')
        tables, issues = parse_context(context)
        if rules == 'direct':
            catalogs = {name: tables.get(name, []) for name in self.spec.catalogs}
            unmatched = sorted(set(tables) - set(catalogs))
        else:
            catalogs, unmatched = map_catalogs(tables, rules, self.spec.catalogs)
        issues += [f'unmatched table: {t}' for t in unmatched]
        constants = record.get(d['constants'], {}) if d.get('constants') else {}
        ground = self.manifest.get('ground')  # action schemas (PDDL-like benchmarks)
        if ground:
            catalogs[ground['catalog']] = ground_actions(constants[ground['objects']], ground['schemas'])
        return Instance(str(record.get(d.get('id', 'id'))), record[d.get('query', 'query')], catalogs,
                        constants, record.get(d['gold']) if d.get('gold') else None, issues, record)

    def instances(self, limit=None, records=None):
        """From the manifest's data file, or from ``records`` (e.g. a held-out split)."""
        if records is None:
            held = getattr(self, '_data', None)
            records = _parse_records(*held) if held else _load_records(self.data_path())
        return [self.instance(r) for r in records[:limit]]
