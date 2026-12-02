"""Requirement records and strict, deterministic grounding (claim b, invariant I5)."""
import math
import re
import unicodedata
from fractions import Fraction

from .values import (ReqRecord, STATED, NOT_STATED, EXTRACTION_FAILED,
                     GROUNDING_WEAK, GROUNDING_UNVERIFIED, GROUNDING_NA, GROUNDING_ABSENCE,
                     is_bool, typed_equal, exact, is_number)

_DIGITS = re.compile(r'\d+(?:[.,]\d+)*')
_MINUS = ('-', '\u2212')
_SIGNED = re.compile(r'[-+\u2212]?\d+(?:[.,]\d+)*')


def exact_number(value):
    """Exact rational value of a plan or requirement number, or None (``values.exact``).

    Integers stay exact (9007199254740993 is not 9007199254740992, A5 P0-N1); a
    float is read through its shortest repr. Bools are not numbers.
    """
    return exact(value) if is_number(value) else None


_WORD_UNITS = {w: i for i, w in enumerate(
    'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen '
    'sixteen seventeen eighteen nineteen'.split())}
_WORD_TENS = {w: 10 * i for i, w in enumerate('_ _ twenty thirty forty fifty sixty seventy eighty ninety'.split())
              if w != '_'}
_WORD_NUMBER = re.compile(r'(?<![\w-])(?:(%s)(?:-(%s))?|(%s))(?!\w)' % (
    '|'.join(_WORD_TENS), '|'.join(w for w in _WORD_UNITS if w not in ('zero', 'ten') and _WORD_UNITS[w] < 10),
    '|'.join(_WORD_UNITS)))
_ORDINAL = re.compile(r'(?:st|nd|rd|th)(?!\w)')


def _numbers(text):
    """Every whole number of ``text``, exact and with its sign (A5-KR-01, P0-N1).

    The sign is read from the character just before the digits, whatever comes
    before it: "-50", "budget-50", "budget,-50" and "budget -50" are all -50. A
    dash right after a digit is a range: "50-60" is 50 and 60. Digits glued to a
    word or to a separator ("a50", "500", "x.50", "50km") are not a number,
    except an ordinal suffix ("3rd" is 3). A thousands separator may carry a
    decimal part ("1,000.50" is 1000.5). Word numbers up to ninety-nine
    ("two", "twenty-five") are numbers too: like every number they are only
    ever ``weak`` (the role is never proven), so reading them costs no trust
    and avoids rejecting correct extractions (TravelPlanner delivery losses).
    """
    out = set()
    for m in _DIGITS.finditer(text):
        start, end = m.start(), m.end()
        before = text[start - 1] if start else ''
        if end < len(text) and re.match(r'\w', text[end]) and not _ORDINAL.match(text, end):
            continue
        if before and (re.match(r'\w', before) or before in '.,'):
            continue
        raw = m.group()
        if re.fullmatch(r'\d{1,3}(,\d{3})+(\.\d+)?', raw):
            raw = raw.replace(',', '')
        else:
            raw = raw.replace(',', '.')
        try:
            number = Fraction(raw)
        except (ValueError, ZeroDivisionError):
            continue
        ahead = text[start - 2] if start >= 2 else ''
        negative = before != '' and before in _MINUS and not ahead.isdigit()
        out.add(-number if negative else number)
    for m in _WORD_NUMBER.finditer(text):
        tens, unit, alone = m.groups()
        out.add(Fraction(_WORD_TENS[tens] + (_WORD_UNITS[unit] if unit else 0)) if tens else Fraction(_WORD_UNITS[alone]))
    return out


_TYPOGRAPHY = str.maketrans({'\u2018': "'", '\u2019': "'", '\u201b': "'", '\u2032': "'", '\u201c': '"',
                             '\u201d': '"', '\u2033': '"', '\u2013': '-', '\u2014': '-', '\u2010': '-',
                             '\u2011': '-'})


def _flat(text):
    """Comparison form of a request or an evidence span: the same for both.

    Unicode compatibility forms (NFKC: no-break spaces, full-width digits), curly
    quotes and dashes are mapped to their ASCII form, case and whitespace are
    folded. A model that retypes the request with straight quotes still quotes it.
    The minus sign U+2212 is kept: it is read as a sign by ``_numbers``.
    """
    text = unicodedata.normalize('NFKC', str(text)).translate(_TYPOGRAPHY)
    return ' '.join(text.split()).lower()


def _span_in(needle, haystack):
    """``needle`` occurs in ``haystack`` as a whole token.

    It never cuts a word ("50" is not in "500") nor a number: a needle that starts
    with a digit is not found right after a sign, a digit or a decimal separator
    ("50" is not in "-50", "+50", "1.50"), and one that ends with a digit is not
    found before a decimal part ("50" is not in "50.5"). A5 re-audit of 037b5d0.
    """
    if not needle:
        return False
    pre = r'(?<!\w)' if re.match(r'\w', needle) else ''
    if needle[0].isdigit():
        pre += r'(?<![-+.,\u2212])'
    post = r'(?!\w)' if re.search(r'\w$', needle) else ''
    if needle[-1].isdigit():
        post += r'(?![.,]\d)'
    return re.search(pre + re.escape(needle) + post, haystack) is not None


def _literal_in(item, ev):
    """A number, or a string, written in the evidence; bools and structures have no span."""
    if exact_number(item) is not None:
        return exact_number(item) in _numbers(ev)
    if isinstance(item, str):
        text = _flat(item)
        if _SIGNED.fullmatch(text):
            # a number written as a string keeps its sign: "50" is not "-50"
            numbers = _numbers(text)
            return len(numbers) == 1 and numbers <= _numbers(ev)
        return _span_in(text, ev)
    return False


def grounding_strength(spec_req, value, evidence, query):
    """(strength, issue). ``rejected`` strengths come back as issue codes.

    What the kernel can check deterministically is only that the value is
    *written* in the request:

    * the evidence must be a literal span of the request, cut at word boundaries;
    * every number (a number requirement, a numeric list item or enum value, a
      numeric string) is compared exactly, with its sign, against the numbers of the span;
    * an enum value or one of its synonyms, a text value and every list item must
      occur in the span as a whole token; a bool must be a bool.

    A bool is checked against declared cue words of its polarity, and an empty list
    has nothing to check: without cues both are ``unverified`` (A5 final audit F-07).

    A failed check is an extraction failure. A passed check is always ``weak``:
    a span proves that a word is in the request, never which role it plays there
    ("fifty-day anniversary" is not a room tier, "not premium" is not premium, the
    budget is not the length of the stay). No deterministic rule can bind the
    role (A5 re-audits P0-2, P0-N2, 0b54b1c, b3448ea), so every value the model
    extracted and a hard constraint reads is an explicit assumption of the
    certificate. ``strong`` is never produced at runtime.
    """
    q, ev = _flat(query or ''), _flat(evidence or '')
    if not ev or not _span_in(ev, q):
        return None, 'evidence_not_in_request'
    kind = spec_req.get('type')
    if kind == 'number':
        if exact_number(value) is None:
            return None, 'number_not_a_number'
        if exact_number(value) not in _numbers(ev):
            return None, 'number_not_in_evidence'
        return GROUNDING_WEAK, None
    if kind == 'enum':
        if not any(typed_equal(value, x) for x in spec_req.get('values', [])):
            return None, 'enum_not_in_evidence'
        synonyms = spec_req.get('synonyms', {})
        words = [value] + (synonyms.get(value, []) if isinstance(value, str) else [])
        if not any(_literal_in(w, ev) for w in words):
            return None, 'enum_not_in_evidence'
        return GROUNDING_WEAK, None
    if kind == 'text':
        if not isinstance(value, str) or not _literal_in(value, ev):
            return None, 'text_not_in_evidence'
        return GROUNDING_WEAK, None
    if kind == 'bool':
        if not isinstance(value, bool):
            return None, 'not_a_bool'
        # a polarity is checked only against declared cue words (F-07): synonyms
        # {"true": [...], "false": [...]}; without them nothing in the span is checked
        cues = (spec_req.get('synonyms') or {}).get('true' if value else 'false')
        if cues is None:
            return GROUNDING_UNVERIFIED, None
        if not any(_literal_in(w, ev) for w in cues):
            return None, 'bool_cue_not_in_evidence'
        return GROUNDING_WEAK, None
    if kind == 'list':
        if not isinstance(value, list):
            return None, 'not_a_list'
        if not value:
            return GROUNDING_UNVERIFIED, None      # an absence of items has no span (F-07)
        if not all(_literal_in(v, ev) for v in value):
            return None, 'list_item_not_in_evidence'
        return GROUNDING_WEAK, None
    return None, 'unknown_requirement_type'


def requirement_records(spec, reqs, issues, answers=None, query=None):
    """Build kernel requirement records from the planner's extraction output.

    ``reqs``/``issues`` are what ``Planner.extract`` returns. ``answers`` are the
    model's raw ``{name: {value, evidence}}`` replies; without them a stated value
    is ``unverified`` (an assumption of the verdict, never a silent truth).
    A query requirement reported as not stated is ``absence_unverified``: nothing
    in the request can prove an absence, so it is an assumption too (A5 P0-3).
    """
    issues = issues or {}
    query_reqs = spec.query_requirements()
    out = {}
    for name, r in spec.requirements.items():
        value = reqs.get(name)
        if name in issues:
            out[name] = ReqRecord(EXTRACTION_FAILED, None, None, str(issues[name]))
            continue
        if name not in query_reqs:
            out[name] = (ReqRecord(EXTRACTION_FAILED, None, None, 'context_requirement_missing')
                         if value is None else ReqRecord(STATED, value, None, None, GROUNDING_NA))
            continue
        if value is None:
            out[name] = ReqRecord(NOT_STATED, None, grounding=GROUNDING_ABSENCE)
            continue
        if answers is None:
            out[name] = ReqRecord(STATED, value, None, None, GROUNDING_UNVERIFIED)
            continue
        answer = answers.get(name)
        if not isinstance(answer, dict) or answer.get('value') is None:
            # the user did not state it: the value can only be the spec default
            if not typed_equal(value, r.get('default')):
                out[name] = ReqRecord(EXTRACTION_FAILED, None, None, 'value_without_reply')
            else:
                out[name] = ReqRecord(NOT_STATED, value, grounding=GROUNDING_ABSENCE)
            continue
        if not typed_equal(answer.get('value'), value):
            out[name] = ReqRecord(EXTRACTION_FAILED, None, answer.get('evidence'),
                                  'value_differs_from_reply')
            continue
        strength, issue = grounding_strength(r, value, answer.get('evidence'), query)
        if issue:
            out[name] = ReqRecord(EXTRACTION_FAILED, None, answer.get('evidence'), issue)
        else:
            out[name] = ReqRecord(STATED, value, answer.get('evidence'), None, strength)
    return out
