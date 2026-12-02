"""The only entry point of a live preregistered run (A5-C3-N01 … N03).

    python3 live/with_keychain.py -- python3 -I -S -B live/run_live.py \\
        --protocol <frozen protocol> --authorization <authorization.json> --audit-dir <new> --out <new>

Checks done here cannot be defeated by code in the same process only if no foreign code
is in the process. This entry point therefore makes the process contain nothing but the
interpreter, the standard library and the hashed code of ``generalization/``:

1. it refuses to start unless Python runs isolated and without ``site`` (``-I -S``):
   no user site, no ``.pth`` files, no ``PYTHON*`` variables, no current directory on
   the path, and it is the ``__main__`` program itself;
2. with the standard library only, it hashes every code file the run may execute
   (``code_manifest``: the ``.py`` files of ``gplan``, ``live``, ``domains``,
   ``formats`` and the benchmark manifests) and stops unless the authorization names
   that hash (``code_sha256``);
3. it installs an import guard before importing any project module: a module of
   ``generalization/`` is loaded only if its file is in the manifest, and only from
   source bytes whose hash is the manifest's (no ``.pyc`` is ever read);
4. it builds the reviewed adapter and transport itself (no caller factory) and runs
   ``gplan.experiment.run_preregistered`` with ``live=True``.

Replacing a verifier in memory (``live.integrity._same``, the ``live.integrity``
attribute, a code object) needs code in the process; the only code here is the hashed
code. Changing that code changes ``code_sha256``, and the run stops at step 2.
"""
import hashlib
import importlib.abc
import importlib.machinery
import json
import os
from pathlib import Path
import sys

GEN = Path(__file__).resolve().parents[1]
CODE_DIRS = ('gplan', 'live', 'domains', 'formats')
CODE_SUFFIXES = ('.py',)
MANIFEST_GLOB = 'domains/benchmarks/*/benchmark.json'


class LaunchError(RuntimeError):
    pass


def code_manifest(root=GEN):
    """{absolute path: sha256} of every file the live run may execute or follow as code."""
    root = Path(root)
    files = [p for d in CODE_DIRS for p in (root / d).rglob('*')
             if p.is_file() and p.suffix in CODE_SUFFIXES and '__pycache__' not in p.parts]
    files += list(root.glob(MANIFEST_GLOB))
    return {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(files))}


def code_sha256(root=GEN, manifest=None):
    """sha256 over the manifest, by path relative to ``generalization/``; ``manifest`` is one
    already read (the entry point hashes and guards the same reading, A5-LD-01)."""
    root = Path(root).resolve()
    h = hashlib.sha256()
    for path, digest in sorted((code_manifest(root) if manifest is None else manifest).items()):
        h.update(f'{Path(path).relative_to(root).as_posix()}\0{digest}\n'.encode())
    return h.hexdigest()


class _HashedLoader(importlib.machinery.SourceFileLoader):
    """Compiles only source bytes whose hash is in the manifest; never reads bytecode."""

    manifest, verified = {}, {}

    def get_data(self, path):
        if not str(path).endswith('.py'):
            raise OSError('bytecode is not read in a live run')   # the loader falls back to the source
        data = super().get_data(path)
        resolved = str(Path(path).resolve())
        if hashlib.sha256(data).hexdigest() != self.manifest.get(resolved):
            raise ImportError(f'{path}: not the hashed code')
        self.verified[resolved] = data    # the bytes compiled, kept for live.integrity (A5-LD-02)
        return data


class ImportGuard(importlib.abc.MetaPathFinder):
    """Modules under ``generalization/`` come only from the manifest, through ``_HashedLoader``."""

    def __init__(self, manifest, root=GEN):
        self.manifest, self.root = dict(manifest), Path(root).resolve()
        self.verified = {}       # {path: source bytes} checked against the manifest and compiled

    def find_spec(self, name, path=None, target=None):
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is None:
            return None
        origin = spec.origin and Path(spec.origin).resolve()
        locations = [Path(p).resolve() for p in (spec.submodule_search_locations or [])]
        inside = [p for p in ([origin] if origin else []) + locations if p == self.root or self.root in p.parents]
        if not inside:
            return None          # standard library: the normal finders load it
        if not origin or str(origin) not in self.manifest:
            raise ImportError(f'{name}: not in the hashed code of this live run')
        spec.loader = type('Hashed', (_HashedLoader,), dict(manifest=self.manifest,
                                                         verified=self.verified))(name, spec.origin)
        return spec


def check_process():
    """Isolated, without site, and this file is the program."""
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        raise LaunchError('a live run starts only as: python3 -I -S -B live/run_live.py ...')
    argv = list(getattr(sys, 'orig_argv', []))[1:]
    script = next((a for a in argv if not a.startswith('-')), '')
    flags = argv[:argv.index(script)] if script in argv else argv
    if any(f in ('-c', '-m') or f.startswith(('-c', '-m')) for f in flags) or not script \
            or Path(script).resolve() != Path(__file__).resolve():
        raise LaunchError('the command line must run live/run_live.py itself')
    main = sys.modules.get('__main__')
    if Path(getattr(main, '__file__', '') or '/').resolve() != Path(__file__).resolve():
        raise LaunchError('live/run_live.py must be the program itself')
    foreign = sorted(n for n, m in sys.modules.items() if n != '__main__' and getattr(m, '__file__', None)
                     and GEN in Path(m.__file__).resolve().parents)
    if foreign:
        raise LaunchError(f'project modules loaded before the import guard: {foreign}')


def install_guard(manifest):
    guard = ImportGuard(manifest)
    sys.meta_path.insert(0, guard)
    here = str(Path(__file__).resolve().parent)
    sys.path[:] = [str(GEN)] + [p for p in sys.path if p not in (here, str(GEN), '')]
    return guard


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    for name in ('--protocol', '--authorization', '--audit-dir', '--out'):
        ap.add_argument(name, required=True)
    args = ap.parse_args(argv)
    try:
        check_process()
        authorization = json.loads(Path(args.authorization).read_text(encoding='utf-8'))
        manifest = code_manifest()      # read once: the authorized hash and the guard name the same bytes
        if not isinstance(authorization, dict) or authorization.get('code_sha256') != code_sha256(manifest=manifest):
            raise LaunchError('the authorization does not name the code present here (code_sha256)')
        out, audit = Path(args.out), Path(args.audit_dir)
        if out.exists() or audit.exists():
            raise LaunchError('--out and --audit-dir must be new')
    except (LaunchError, OSError, ValueError) as exc:
        print(f'live run not started: {exc}', file=sys.stderr)
        return 2
    install_guard(manifest)
    from gplan import experiment as X
    from gplan import preregistration as prereg
    from live.backend import QwenModel
    from live.transport import QwenTransport
    from gplan.model import RunStop
    protocol = prereg.load(Path(args.protocol))
    prereg.assert_runnable(protocol, live=True, authorization=authorization)
    cap = protocol['budgets'].get('max_total_calls')
    if type(cap) is not int or cap < 1:
        print('live run not started: the protocol must fix budgets.max_total_calls', file=sys.stderr)
        return 2
    # the data files are read once, checked, and used for the run and its replay (A5-LD-01)
    inputs = X.Inputs(protocol, live=True)
    transport = QwenTransport(audit, binding=protocol['sha256'], max_calls=cap).open()
    try:
        results, ledger = X.run_preregistered(
            protocol, lambda inst, phase: QwenModel(transport, protocol_path=args.protocol,
                                                    authorized_sha256=protocol['sha256']),
            live=True, authorization=authorization, inputs=inputs)
    except Exception as exc:
        # a stopped run is not a result: keep its calls on record and say why it stopped
        partial = getattr(exc, 'partial_ledger', None)
        out.mkdir(parents=True)
        if partial is not None:
            partial.save(out / 'ledger.partial.jsonl')
        report = dict(status='stopped', stop=type(exc).__name__, reason=str(exc)[:500],
                      infrastructure=isinstance(exc, RunStop), protocol_sha256=protocol['sha256'],
                      code_sha256=authorization['code_sha256'],
                      calls=None if partial is None else len(partial.entries),
                      transport=transport.audit_summary())
        (out / 'report.json').write_text(json.dumps(report, indent=1, sort_keys=True))
        print(json.dumps(report, indent=1, sort_keys=True), file=sys.stderr)
        return 3
    finally:
        transport.close()
    out.mkdir(parents=True)
    ledger.save(out / 'ledger.jsonl')
    (out / 'campaigns.json').write_text(json.dumps(results, sort_keys=True, default=str))
    rows = X.certificate_table(results)
    (out / 'certificates.json').write_text(json.dumps(rows, indent=1, sort_keys=True))
    report = dict(status='completed', protocol_sha256=protocol['sha256'], code_sha256=authorization['code_sha256'],
                  calls=len(ledger.entries), replay_identical=X.replay_check(protocol, results, ledger, live=True,
                                                      inputs=inputs),
                  transport=transport.audit_summary())
    (out / 'report.json').write_text(json.dumps(report, indent=1, sort_keys=True))
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
