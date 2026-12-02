"""Typed value domain of the trusted kernel.

Three disjoint kinds of value (invariant I2):

* a *known* value is any plain Python value other than ``None``;
* ``NULL`` is a decided absence (an empty plan cell, a requirement the user did
  not state, a catalog field whose spec declares ``null_means: null``);
* ``Unknown(reason)`` is a value that cannot be determined (a missing cell, a
  failed extraction, a catalog field that is NULL by default, a type error).

Requirement records carry an explicit status, so a failed extraction never
collapses into "not stated" (invariant I5).
"""
from dataclasses import dataclass, field
from fractions import Fraction
import math


class _Null:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self):
        return 'NULL'

    def __bool__(self):
        raise TypeError('NULL has no truth value in the kernel')


NULL = _Null()


@dataclass(frozen=True)
class Unknown:
    reason: str = 'unknown'

    def __bool__(self):
        raise TypeError('Unknown has no truth value; use Kleene operators')


def is_unknown(value):
    """Unknown itself or a list/dict/tuple that contains one."""
    if isinstance(value, Unknown):
        return True
    if isinstance(value, (list, tuple)):
        return any(is_unknown(v) for v in value)
    if isinstance(value, dict):
        return any(is_unknown(v) for v in value.values())
    return False


def first_unknown(*values):
    for v in values:
        if isinstance(v, Unknown):
            return v
        if isinstance(v, (list, tuple)):
            u = first_unknown(*v)
            if u is not None:
                return u
        if isinstance(v, dict):
            u = first_unknown(*v.values())
            if u is not None:
                return u
    return None


def is_bool(value):
    return value is True or value is False


def is_number(v):
    """A plan, catalog or requirement number: int, float or Fraction, never a bool."""
    return isinstance(v, (int, float, Fraction)) and not is_bool(v)


def exact(v):
    """The exact rational value of a number (A5 final audit F-01).

    Integers and Fractions are already exact; a finite float is read through its
    shortest repr, so 0.1 is the decimal 1/10 the data wrote, never
    0.1000000000000000055. Every kernel operator computes on these values, so
    0.1 + 0.2 == 0.3 and 0.1 + 0.2 > 0.3 is false, as written. Non-finite floats
    are handled before (Unknown) and return None here.
    """
    if isinstance(v, Fraction):
        return v
    if isinstance(v, int):
        return Fraction(v)
    if isinstance(v, float) and math.isfinite(v):
        return Fraction(repr(v))
    return None


def plain(v):
    """A kernel number back in plain form: int when integral, else the Fraction itself."""
    return int(v) if isinstance(v, Fraction) and v.denominator == 1 else v


def typed_key(v):
    """Typed identity of a value: True and 1 differ, 1 and 1.0 do not (A5-KR-03).

    Every comparison of values in the kernel goes through this key; objects that
    carry their own identity (catalog rows) expose ``_kernel_key()``.
    """
    if v is None:
        return ('none',)
    if v is NULL:
        return ('null',)
    if is_bool(v):
        return ('bool', v)
    if is_number(v):
        e = exact(v)
        return ('num', e) if e is not None else ('num_non_finite', repr(v))
    if isinstance(v, str):
        return ('str', v)
    if isinstance(v, (list, tuple)):
        return ('list', tuple(typed_key(x) for x in v))
    if isinstance(v, dict):
        return ('dict', tuple(sorted(((typed_key(k), typed_key(x)) for k, x in v.items()), key=repr)))
    if isinstance(v, Unknown):
        return ('unknown', v.reason)
    own = getattr(v, '_kernel_key', None)
    if callable(own):
        return own()
    return ('other', type(v).__name__, repr(v))


def typed_equal(a, b):
    return typed_key(a) == typed_key(b)


# Requirement status --------------------------------------------------------

STATED = 'stated'
NOT_STATED = 'not_stated'
EXTRACTION_FAILED = 'extraction_failed'
REQ_STATUSES = (STATED, NOT_STATED, EXTRACTION_FAILED)

GROUNDING_STRONG = 'strong'          # deterministic evidence binds the value
GROUNDING_WEAK = 'weak'              # evidence exists but cannot bind the value
GROUNDING_UNVERIFIED = 'unverified'  # evidence not available to the kernel
GROUNDING_NA = 'not_applicable'      # context requirement, or a development record
# A query requirement the model reports as not stated: absence has no span to
# check, so it is never silent truth (A5 P0-3) and becomes an assumption.
GROUNDING_ABSENCE = 'absence_unverified'
GROUNDINGS = (GROUNDING_STRONG, GROUNDING_WEAK, GROUNDING_UNVERIFIED, GROUNDING_NA, GROUNDING_ABSENCE)


@dataclass(frozen=True)
class ReqRecord:
    status: str
    value: object = None
    evidence: str | None = None
    issue: str | None = None
    grounding: str = GROUNDING_NA

    def __post_init__(self):
        # Invariants of a record (A5 re-audit): a failed extraction carries no value
        # and no grounding; an absence is never grounded; a stated value is never
        # an absence. A record that breaks them is refused at construction.
        if self.status not in REQ_STATUSES:
            raise ValueError(f'unknown requirement status {self.status!r}')
        if self.grounding not in GROUNDINGS:
            raise ValueError(f'unknown grounding {self.grounding!r}')
        if self.status == EXTRACTION_FAILED and (self.value is not None or self.grounding != GROUNDING_NA):
            raise ValueError('a failed extraction has no value and no grounding')
        if self.status == NOT_STATED and self.grounding not in (GROUNDING_NA, GROUNDING_ABSENCE,
                                                                 GROUNDING_UNVERIFIED):
            raise ValueError('an absent requirement cannot be grounded')
        if self.status == STATED and self.grounding == GROUNDING_ABSENCE:
            raise ValueError('a stated requirement is not an absence')


@dataclass(frozen=True)
class Reads:
    """Everything one evaluation looked at (I6)."""
    cells: frozenset = field(default_factory=frozenset)           # cells read by the expression
    derived_inputs: frozenset = field(default_factory=frozenset)  # cells read while recomputing derives
    requirements: frozenset = field(default_factory=frozenset)
    rows: frozenset = field(default_factory=frozenset)            # (catalog, key value)
    dims: frozenset = field(default_factory=frozenset)
