"""Defence in depth for the live path (A5-C2-N01, A5-C3-N01).

The guarantee that a live run executes only reviewed code comes from
``live/run_live.py``: an isolated process, without ``site``, that loads project code only
from files whose hash the authorization names (``code_sha256``). Inside that process
there is no foreign code that could replace a verifier. The checks below add, in the
runner, two in-process controls:

``verify_loaded()`` recompiles each module of ``REVIEWED`` from its source into a
fresh namespace and compares it with the loaded module. Inside the live entry point the
source is the bytes the import guard already checked against ``code_sha256`` and
compiled; the file is never read again, so nothing unchecked is executed (A5-LD-02).
Outside it (offline tests) the source file is read once. It compares every function (the whole code
object, every field, plus defaults and globals), every class (its whole ``__dict__``),
every constant (type and value) and every imported name (the same object).

``check_instances`` admits only the attributes the constructors set, with the reviewed
callables: ``time.sleep``, ``time.monotonic``, ``os.environ`` and ``reviewed_exchange``.
Tests inject other callables offline; a live run never does.
"""
import importlib
import io
import os
from pathlib import Path, PurePath
import time
import types

REVIEWED = ('live.https', 'live.transport', 'live.backend', 'live.integrity', 'live.run_live')
_HERE = Path(__file__).resolve().parent
_SKIP = {'__builtins__', '__cached__', '__loader__', '__spec__', '__file__', '__name__', '__package__', '__doc__'}
_CLASS_SKIP = {'__dict__', '__weakref__', '_abc_impl'}   # _abc_impl: per-class ABC cache


class IntegrityError(RuntimeError):
    pass


def _source(name):
    return _HERE / (name.rsplit('.', 1)[1] + '.py')


def code_sha256():
    """The hash a live authorization names: every code file the live run may execute
    (``live.run_live.code_manifest``)."""
    from .run_live import code_sha256 as tree_sha256
    return tree_sha256()


_CODE_FIELDS = ('co_argcount', 'co_posonlyargcount', 'co_kwonlyargcount', 'co_nlocals', 'co_stacksize',
                'co_flags', 'co_firstlineno', 'co_code', 'co_names', 'co_varnames', 'co_freevars', 'co_cellvars',
                'co_name', 'co_qualname', 'co_linetable', 'co_exceptiontable')


def _const(k):
    if isinstance(k, types.CodeType):
        return ('code', _code(k))
    if isinstance(k, (tuple, frozenset)):
        items = [_const(x) for x in k]
        return (type(k).__name__, tuple(sorted(items, key=repr)) if isinstance(k, frozenset) else tuple(items))
    return (type(k).__name__, repr(k))


def _code(c):
    """The whole code object, every field (bytecode, constants, names, exception table,
    stack size, line table ...), without its file name: a .pyc may record another path.
    Built field by field, not with ``marshal``: marshal marks an object as shared
    according to its current reference count, so the same code gave other bytes once
    it had run (a false "code replaced" inside a live run)."""
    return tuple((f, getattr(c, f)) for f in _CODE_FIELDS) + (('co_consts', tuple(_const(k) for k in c.co_consts)),)


_PLAIN = (str, int, float, bool, type(None), bytes, tuple, list, dict, set, frozenset)


def _own(obj, module):
    return getattr(obj, '__module__', None) == module.__name__ and (isinstance(obj, type) or hasattr(obj, '__code__'))


def _same(live, fresh, module, where):
    if isinstance(fresh, (staticmethod, classmethod)):
        if type(live) is not type(fresh):
            raise IntegrityError(f'{where}: replaced')
        return _same(live.__func__, fresh.__func__, module, where)
    if isinstance(fresh, property):
        if type(live) is not property:
            raise IntegrityError(f'{where}: replaced')
        for part in ('fget', 'fset', 'fdel'):
            a, b = getattr(live, part), getattr(fresh, part)
            if (a is None) != (b is None):
                raise IntegrityError(f'{where}.{part}: replaced')
            if b is not None:
                _same(a, b, module, f'{where}.{part}')
        return True
    if not _own(fresh, module):
        if type(fresh) in _PLAIN or isinstance(fresh, PurePath):   # data: same type and value
            if type(live) is not type(fresh) or live != fresh:
                raise IntegrityError(f'{where}: value changed')
            return True
        if live is not fresh:              # imported module, function, class or object: the same one
            raise IntegrityError(f'{where}: imported object replaced')
        return True
    if isinstance(fresh, type):
        if type(live) is not type(fresh) or live.__qualname__ != fresh.__qualname__:
            raise IntegrityError(f'{where}: class replaced')
        if len(live.__bases__) != len(fresh.__bases__):
            raise IntegrityError(f'{where}: bases changed')
        for a, b in zip(live.__bases__, fresh.__bases__):
            if not (a is b or (b.__module__ == module.__name__ and _same(a, b, module, f'{where}<base>'))):
                raise IntegrityError(f'{where}: bases changed')
        la, fa = set(vars(live)) - _CLASS_SKIP, set(vars(fresh)) - _CLASS_SKIP
        if la != fa:
            raise IntegrityError(f'{where}: members added or removed {sorted(la ^ fa)}')
        for k in sorted(fa):
            _same(vars(live)[k], vars(fresh)[k], module, f'{where}.{k}')
        return True
    if type(live) is not type(fresh) or not hasattr(fresh, '__code__'):
        raise IntegrityError(f'{where}: replaced')
    if live.__globals__ is not vars(module):
        raise IntegrityError(f'{where}: globals replaced')
    if _code(live.__code__) != _code(fresh.__code__) or (live.__closure__ is None) != (fresh.__closure__ is None):
        raise IntegrityError(f'{where}: code replaced')
    for part in ('__defaults__', '__kwdefaults__'):
        a, b = getattr(live, part), getattr(fresh, part)
        if (a is None) != (b is None):
            raise IntegrityError(f'{where}{part}: changed')
        if b is not None:
            items = list(b.items()) if isinstance(b, dict) else list(enumerate(b))
            if (set(a) if isinstance(a, dict) else len(a)) != (set(b) if isinstance(b, dict) else len(b)):
                raise IntegrityError(f'{where}{part}: changed')
            for k, v in items:
                _same(a[k], v, module, f'{where}{part}[{k}]')
    if vars(live):
        raise IntegrityError(f'{where}: attributes set on the function')
    return True


def _guard():
    import sys
    for f in sys.meta_path:
        if type(f).__name__ == 'ImportGuard' and type(f).__module__ == '__main__':
            return f
    return None


def _checked_source(path, guard):
    """Inside the live entry point, the bytes its guard verified; never the file again."""
    if guard is None:
        return path.read_bytes()
    data = guard.verified.get(str(path.resolve()))
    if data is None:
        raise IntegrityError(f'{path.name}: not loaded through the import guard of this live run')
    return data


def verify_loaded():
    """Each reviewed module, as loaded, is exactly its source (see module docstring)."""
    guard = _guard()
    for name in REVIEWED:
        module = importlib.import_module(name)
        path = _source(name)
        fresh = dict(__name__=name, __package__=name.rsplit('.', 1)[0], __file__=str(path))
        exec(compile(_checked_source(path, guard), str(path), 'exec'), fresh)
        live_keys, fresh_keys = set(vars(module)) - _SKIP, set(fresh) - _SKIP
        if live_keys != fresh_keys:
            raise IntegrityError(f'{name}: names added or removed {sorted(live_keys ^ fresh_keys)}')
        for key in sorted(fresh_keys):
            _same(vars(module)[key], fresh[key], module, f'{name}.{key}')
    return True


_TRANSPORT_KEYS = {'root', 'binding', 'max_calls', 'exchange_factory', 'sleep', 'environ', 'clock', 'calls',
                   'halted', '_lock'}
_MODEL_KEYS = {'transport', 'caps', 'authorized_sha256', 'errors', 'usage'}


def check_instances(model):
    """The adapter and its transport hold only what their constructors set, with the
    reviewed callables (no injected clock, sleep, environment or wire)."""
    from .backend import QwenModel
    from .transport import QwenTransport, reviewed_exchange
    if type(model) is not QwenModel or set(vars(model)) != _MODEL_KEYS:
        raise IntegrityError('the live adapter holds attributes its constructor does not set')
    transport = vars(model)['transport']
    if type(transport) is not QwenTransport or set(vars(transport)) != _TRANSPORT_KEYS:
        raise IntegrityError('the live transport holds attributes its constructor does not set')
    t = vars(transport)
    reviewed = dict(exchange_factory=reviewed_exchange, sleep=time.sleep, environ=os.environ, clock=time.monotonic)
    replaced = sorted(k for k, v in reviewed.items() if t[k] is not v)
    if replaced:
        raise IntegrityError(f'the live transport uses injected code: {replaced}')
    if type(t['max_calls']) is not int or type(t['calls']) is not int or not isinstance(t['root'], Path) \
            or type(t['binding']) is not str or not (t['halted'] is None or type(t['halted']) is str) \
            or not (t['_lock'] is None or type(t['_lock']) is io.TextIOWrapper):
        raise IntegrityError('the live transport state has unexpected types')
    m = vars(model)
    if type(m['caps']) is not dict or any(type(k) is not str or type(v) is not int or v < 1
                                          for k, v in m['caps'].items()):
        raise IntegrityError('the live adapter output caps must be positive integers')
    if type(m['authorized_sha256']) is not str or type(m['errors']) is not list or type(m['usage']) is not dict:
        raise IntegrityError('the live adapter state has unexpected types')
    return True
