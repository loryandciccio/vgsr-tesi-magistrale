"""The one place where data names code: ``module:attr`` references in benchmark manifests.

A manifest may name a spec, answer rules, a format parser or a delivery check by
``package.module:attr`` (A5-C4-N01). A reference is resolved only if:

* the module is a top-level module of a project code package (``domains`` or
  ``formats``), named by identifiers only: no standard library, no ``builtins``,
  no relative or dotted attribute. The only ``gplan`` entry is the generic
  declarative parser ``gplan.rules:record`` that onboarding writes (``GPLAN_ENTRIES``);
* the attribute is public (no leading underscore);
* a callable is a plain function defined in that module itself (not one it imports, a
  class, a builtin or a bound method); anything else is plain data (dict, list, tuple,
  str, number, bool, None).

Both packages are inside the hashed code of a live run (``live/run_live.py``), so a
manifest can choose only among reviewed functions and data.
"""
import importlib
import re
import types

PACKAGES = ('domains', 'formats')
# the generic declarative parser that onboarding writes into manifests (gplan.onboard)
GPLAN_ENTRIES = frozenset({'gplan.rules:record'})
_REF = re.compile(r'(?P<module>(?:%s)\.[a-z_][a-z0-9_]*):(?P<attr>[A-Za-z][A-Za-z0-9_]*)' % '|'.join(PACKAGES))
_DATA = (dict, list, tuple, str, int, float, bool, type(None))


class CodeRefError(ValueError):
    pass


def resolve(ref):
    if isinstance(ref, str) and ref in GPLAN_ENTRIES:
        module, attr = ref.split(':')
        return _checked(ref, importlib.import_module(module), attr)
    match = _REF.fullmatch(ref) if isinstance(ref, str) else None
    if not match:
        raise CodeRefError(f'{ref!r}: a code reference is domains.<module>:<name> or formats.<module>:<name>')
    return _checked(ref, importlib.import_module(match['module']), match['attr'])


def _checked(ref, module, attr):
    try:
        obj = vars(module)[attr]
    except KeyError:
        raise CodeRefError(f'{ref!r}: no such name in {module.__name__}') from None
    if type(obj) is types.FunctionType:
        if obj.__module__ != module.__name__:
            raise CodeRefError(f'{ref!r}: the function is not defined in {module.__name__}')
        return obj
    if type(obj) not in _DATA:
        raise CodeRefError(f'{ref!r}: only functions defined in the module, or plain data')
    return obj
