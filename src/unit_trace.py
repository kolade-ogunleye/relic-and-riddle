"""
src/unit_trace.py
=================
A figure the copy gives in another unit than its fact (rc88, production 2026-12-21: the Unfinished Obelisk of Aswan was
set aside because the fact checker refused "between roughly 137 feet and 138 feet" for a fact that says "between
roughly 41.75 metres and 42 metres": "converting to a derived/rounded figure in feet is not stated in the fact sheet").
The writer is told to give US units first (script_engine.SYSTEM: "measurements in US units first with metric in
parentheses"), the graphics write "about 280 ft", and the checking models (trace_check.check, evidence_check) judged
the conversion itself, refusing it on one run and passing it on another.

A conversion is now decided here, in code: a measure in the copy that is an exact conversion of a fact's measure
(length, area, volume, mass, temperature, speed; any two units of one kind), rounded no more coarsely than the fact
states it, is shown to the checking model as that fact's own figure (in_fact_units), so the model judges only what the
claim says, never the arithmetic. A wrong, over-rounded or over-precise conversion is left as written, and judged
as before. The number check (trace_check.untraced_numbers) reads the same rule (number_verdicts): a faithful
conversion is a number of the sheet in every kind, and one stated more finely than its fact is not.

Rules (faithful), with a number read at its coarsest ("140" may be to the ten, "137" is to the foot):
- same kind, another unit, and as many ends as the fact's (a span for a span, one figure for one);
- each end is the fact's end converted and rounded to the copy's step ("137" for 136.98 ft);
- no coarser than the fact: the copy's step (the coarsest of its ends) is no coarser than the fact's, converted; a span
  is stated to its coarsest end ("41.75 to 42 metres" to the metre: 3.28 ft), so "137 to 138 feet" keeps it and
  "140 feet" (a step of 10 ft) does not; "41.75 metres" alone keeps only a figure to the hundredth of a foot;
- no finer than the fact: each end has at most one significant digit more than its fact's end, so "138 feet" is
  "42 metres" and "137.8 feet" (or "328.08 feet" for "100 m", "1.6093 km" for "1 mile") is not.
A figure said as an approximation or a limit (rc89: "about 280 feet" for 85 metres, 278.9 ft) may be rounded more
coarsely than its fact, never wrongly (_rounded): it is still the fact's figure rounded to its own last digit, at most
1 % off, or at most 2 % when the fact's own rounding leaves that much open ("about 10 feet" for 3 metres); a limit so
rounded stays true ("over 280 feet" for 85 metres does not), and a span keeps two ends.

The same rules give the writer each metric fact's US figure ready made (us_figures, us_note: rc89), so it says US
units without converting anything, and name a measure the finished copy gives in metric only (metric_only).

A figure is read only when it is read whole (figures.py's rule: never its first digits): a sign is kept ("-30 °C"); a
figure in two units ("7 ft 2 in"), a fraction ("1/3 feet"), a dimension pair ("33 x 66 ft") or a rate ("10 m per
second") is no measure here, so it goes to the checker as written, never converted. A whole number to twelve is read in
words too ("two kilometres").
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise, product
from typing import Any

from . import sentence_ends
from .figures import GLUED_SCALE, NUMBER_WORDS, SCALE_WORDS
from .figures import _value as figure_value   # the one number reader (figures.py: commas, a sign, number words)

# (kind, size in the kind's base unit) for each unit's canonical name; temperature is converted by _temperature.
_SIZES: dict[str, tuple[str, float]] = {
    "mm": ("length", 0.001), "cm": ("length", 0.01), "m": ("length", 1.0), "km": ("length", 1000.0),
    "in": ("length", 0.0254), "ft": ("length", 0.3048), "yd": ("length", 0.9144), "mi": ("length", 1609.344),
    "m2": ("area", 1.0), "km2": ("area", 1e6), "ha": ("area", 1e4), "ft2": ("area", 0.09290304),
    "yd2": ("area", 0.83612736), "mi2": ("area", 2589988.110336), "acre": ("area", 4046.8564224),
    "m3": ("volume", 1.0), "l": ("volume", 0.001), "ml": ("volume", 1e-6), "ft3": ("volume", 0.028316846592),
    "yd3": ("volume", 0.764554857984), "gal": ("volume", 0.003785411784),
    "g": ("mass", 0.001), "kg": ("mass", 1.0), "t": ("mass", 1000.0), "lb": ("mass", 0.45359237),
    "oz": ("mass", 0.028349523125), "short ton": ("mass", 907.18474), "long ton": ("mass", 1016.0469088),
    "m/s": ("speed", 1.0), "km/h": ("speed", 1 / 3.6), "mph": ("speed", 0.44704), "kn": ("speed", 1852 / 3600),
    "c": ("temperature", 1.0), "f": ("temperature", 5 / 9),
}
# How copy writes each unit (lower case; matched whole, longest first). Never a bare "in", "l" or "g", nor a bare
# "ton" (short in US copy, a tonne in metric copy: which one is not said).
_SPELLINGS: dict[str, tuple[str, ...]] = {
    "mm": ("mm", "millimetre", "millimetres", "millimeter", "millimeters"),
    "cm": ("cm", "centimetre", "centimetres", "centimeter", "centimeters"),
    "m": ("m", "metre", "metres", "meter", "meters"),
    "km": ("km", "kilometre", "kilometres", "kilometer", "kilometers"),
    "in": ("inch", "inches"), "ft": ("ft", "foot", "feet"), "yd": ("yd", "yard", "yards"),
    "mi": ("mi", "mile", "miles"),
    "m2": ("m²", "m2", "sq m", "square metre", "square metres", "square meter", "square meters"),
    "km2": ("km²", "km2", "sq km", "square kilometre", "square kilometres", "square kilometer", "square kilometers"),
    "ha": ("ha", "hectare", "hectares"),
    "ft2": ("ft²", "sq ft", "square foot", "square feet"), "yd2": ("yd²", "sq yd", "square yard", "square yards"),
    "mi2": ("mi²", "sq mi", "square mile", "square miles"), "acre": ("acre", "acres"),
    "m3": ("m³", "m3", "cubic metre", "cubic metres", "cubic meter", "cubic meters"),
    "l": ("litre", "litres", "liter", "liters"), "ml": ("ml", "millilitre", "millilitres", "milliliter", "milliliters"),
    "ft3": ("ft³", "cu ft", "cubic foot", "cubic feet"), "yd3": ("yd³", "cu yd", "cubic yard", "cubic yards"),
    "gal": ("gal", "gallon", "gallons"),
    "g": ("gram", "grams", "gramme", "grammes"), "kg": ("kg", "kilogram", "kilograms", "kilogramme", "kilogrammes"),
    "t": ("tonne", "tonnes", "metric ton", "metric tons"), "lb": ("lb", "lbs", "pound", "pounds"),
    "oz": ("oz", "ounce", "ounces"), "short ton": ("short ton", "short tons"), "long ton": ("long ton", "long tons"),
    "m/s": ("m/s", "metres per second", "meters per second"),
    "km/h": ("km/h", "kph", "kmh", "kilometres per hour", "kilometers per hour"),
    "mph": ("mph", "miles per hour"), "kn": ("knot", "knots"),
    "c": ("°c", "ºc", "° c", "degrees celsius", "degree celsius", "degrees c", "celsius"),
    "f": ("°f", "ºf", "° f", "degrees fahrenheit", "degree fahrenheit", "degrees f", "fahrenheit"),
}
_CANON = {s: unit for unit, spelled in _SPELLINGS.items() for s in spelled}
_UNIT = "|".join(re.escape(s) for s in sorted(_CANON, key=len, reverse=True))
_WORDS = {w: str(i) for i, w in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"), 1)}
_DIGIT_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_NUM = _DIGIT_NUMBER + r"|(?:" + "|".join(_WORDS) + r")\b"
# a number word that ends a longer one ("twenty-five", "one hundred and five"): its last word is not the figure
_LONGER_WORD = re.compile(r"\b(?:\w+ty|hundred|thousand|million|point)[\s-]+(?:and\s+)?$", re.IGNORECASE)
_FRACTION = "/½¼¾⅓⅔⅛⅜⅝⅞"
# A number, its sign ("-30", "−30"), and the unit after it (a space or a hyphen between: "137 feet", "137-foot",
# "42m"), the unit optional. Never a part of a fraction ("1/3", "1½").
_NUMBER = re.compile(r"(?<![\w.,/])(?P<sign>[-−](?=\d))?(?P<num>" + _NUM + r")(?![\d" + _FRACTION
                     + r"])(?:[\s -]*(?P<unit>" + _UNIT + r")(?![\w²³]))?", re.IGNORECASE)
# What makes a measure no figure of its own: inches after feet (a bare "in" is no unit here: "7 ft 2 in"), a dimension
# pair ("33 x 66 ft", "10 by 20 m"), a rate ("10 m per second", "5 km/day")
_INCHES_AFTER = re.compile(r"\s*,?\s*(?:and\s+)?\d+(?:\.\d+)?\s*(?:in\b|\"|″)", re.IGNORECASE)
_PAIR_BEFORE = re.compile(r"\d\s*(?:x|×|by)\s*$", re.IGNORECASE)
# ("16.5 centimeters by 13.2 centimeters" is two whole measures: only a side without its unit is a part)
_PAIR_AFTER = re.compile(r"\s*(?:x|×|by)\s*(?:" + _NUM
                         + r")(?![.,]?\d|[\s-]*(?:" + _UNIT + r")(?![\w²³]))", re.IGNORECASE)
_RATE_AFTER = re.compile(r"\s*(?:/|per\b|an?\s+(?:second|minute|hour|day|week|month|year)\b)", re.IGNORECASE)
_TWO_UNITS_GAP = re.compile(r"\s*,?\s*(?:and\s+)?")
_SPAN_JOIN = re.compile(r"\s*(?:-|–|—|to)\s*", re.IGNORECASE)
_AND_JOIN = re.compile(r"\s+and\s+", re.IGNORECASE)
_BETWEEN = re.compile(r"\bbetween\s+(?:\w+\s+){0,2}$", re.IGNORECASE)
_PAIRED = re.compile(r"\s*\(")   # "137 feet (41.75 m)": the copy gives the fact's own figure beside it
# How a figure is said as an approximation or a limit, just before it ("about 280 feet", "between roughly 137 and ...")
_BOUNDS = {
    "about": r"about|around|roughly|approximately|approx\.?|some|close to|(?:an?\s+)?estimated|circa|~|≈",
    "floor": r"(?:just |slightly |well )?over|more than|greater than|at least|exceeding|upwards of|no less than",
    # "nearly 10,000 feet" says it is less: never for 3,060 m, 10,039 ft (review of rc89, R1)
    "ceiling": r"nearly|almost|up to|at most|"
               r"as (?:far|much|deep|long|high|wide|tall|thick|large|heavy|hot|cold|fast) as|"
               r"no more than|less than|(?:just |slightly |well )?under",
}
_BOUND = re.compile(r"(?<!\w)(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _BOUNDS.items())
                    + r")(?:\s+(?:between|from|an?|the))?\s*$", re.IGNORECASE)
_SPOKEN_PAIR = re.compile(r"(,)?\s*or\s+(?:(?:" + "|".join(_BOUNDS.values()) + r")\s+)?", re.IGNORECASE)


@dataclass(frozen=True)
class Measure:
    """One measure as written: its ends (one, or two for a span) as the digits say them, its canonical unit, its
    characters in the text, and how it is said there (_BOUNDS: "about", "floor", "ceiling", or "" said flatly) with the
    words that say so."""
    ends: tuple[str, ...]
    unit: str
    start: int
    end: int
    bound: str = ""
    bound_words: str = ""

    @property
    def kind(self) -> str:
        return _SIZES[self.unit][0]


def measures(text: str) -> list[Measure]:
    """The measures in `text` with a unit (_SPELLINGS): a span takes its one unit ("137-138 ft", "41.75 to 42
    metres", "between 41.75 and 42 metres") or the same unit on both ends ("137 feet and 138 feet"; joined by "and"
    only after "between" or with the unit said twice)."""
    text = text or ""
    found = []
    for m in _NUMBER.finditer(text):
        start, num = m.start(), m.group("num")
        if num.lower() in _WORDS:
            if _LONGER_WORD.search(text[:start]):
                continue
            num = _WORDS[num.lower()]
        if m.group("sign"):
            if re.search(r"\d\s*$", text[:start]):   # "137 -138": a span's dash, not a sign
                start += 1
            else:
                num = "-" + num
        found.append((start, m.end(), num, _CANON.get((m.group("unit") or "").lower())))
    out: list[Measure] = []
    i = 0
    while i < len(found):
        start, end, num, unit = found[i]
        if i + 1 < len(found):
            start2, end2, num2, unit2 = found[i + 1]
            gap = text[end:start2]
            joined = _SPAN_JOIN.fullmatch(gap) or (_AND_JOIN.fullmatch(gap) and (
                _BETWEEN.search(text[:start]) or (unit and unit == unit2) or _second_span(text, start, out)))
            if joined and unit2 and unit in (None, unit2):
                out.append(Measure((num, num2), unit2, start, end2))
                i += 2
                continue
        if unit:
            out.append(Measure((num,), unit, start, end))
        i += 1
    return [_bounded(text, m) for m in out if not _not_whole(text, m, out)]


def _second_span(text: str, start: int, before: list[Measure]) -> bool:
    """Whether a figure at `start` gives the span just before it in another unit ("between 178 and 186 miles, or 287 and
    300 kilometers"), so its "and" joins a span too."""
    return bool(before and len(before[-1].ends) == 2 and re.fullmatch(
        _SPOKEN_PAIR.pattern + r"|\s*\(\s*", text[before[-1].end:start], re.IGNORECASE))


def _bounded(text: str, m: Measure) -> Measure:
    said = _BOUND.search(text[:m.start])
    if not said:
        return m
    kind = str(said.lastgroup)
    return replace(m, bound=kind, bound_words=said.group(kind))


def _not_whole(text: str, m: Measure, found: list[Measure]) -> bool:
    """Whether `m` is only a part of a figure (module docstring): one of two units ("7 ft 2 in", "5 feet 9 inches"),
    one side of a dimension pair, or a rate."""
    after, before = text[m.end:], text[:m.start]
    if _PAIR_BEFORE.search(before) or _PAIR_AFTER.match(after) or _RATE_AFTER.match(after):
        return True
    if m.unit in ("ft", "yd", "mi") and _INCHES_AFTER.match(after):
        return True
    for other in found:   # a single figure just before or after it in another unit of its kind, the larger first
        if other is m or other.kind != m.kind or other.unit == m.unit or len(other.ends) + len(m.ends) != 2:
            continue
        first, second = (m, other) if other.start >= m.end else (other, m)
        if _TWO_UNITS_GAP.fullmatch(text[first.end:second.start]) and _SIZES[first.unit][1] > _SIZES[second.unit][1]:
            return True
    return False


def _value(number: str) -> float:
    return figure_value(number)


def _digits(number: str) -> str:
    return number.lstrip("-").replace(",", "")


def _step_min(number: str) -> float:
    """The finest step a number as written may state: its last written digit ("137" to the foot, "41.75" to the
    hundredth)."""
    raw = _digits(number)
    return 10.0 ** -len(raw.split(".")[1]) if "." in raw else 1.0


def _step_max(number: str) -> float:
    """The coarsest step a number as written may state: an integer's trailing zeros may be no digits ("140" may be to
    the ten, "1,000" to the thousand)."""
    raw = _digits(number)
    if "." in raw or not raw.strip("0"):
        return _step_min(number)
    return 10.0 ** (len(raw) - len(raw.rstrip("0")))


def _significant(number: str, zeros: bool) -> int:
    """Its significant digits; an integer's trailing zeros counted (`zeros`) or not."""
    raw = _digits(number)
    if "." in raw:
        return max(len(raw.replace(".", "").lstrip("0")), 1)
    raw = raw.lstrip("0")
    return max(len(raw if zeros else raw.rstrip("0")), 1)


def _convert(value: float, unit: str, to: str) -> float:
    if _SIZES[unit][0] == "temperature":
        celsius = value if unit == "c" else (value - 32) * 5 / 9
        return celsius if to == "c" else celsius * 9 / 5 + 32
    return value * _SIZES[unit][1] / _SIZES[to][1]


def _scale(unit: str, to: str) -> float:
    """How a step in `unit` measures in `to` (a difference: no temperature offset)."""
    return _SIZES[unit][1] / _SIZES[to][1]


# The number check's tolerance for a conversion (fact_sheet._number_supported, +-3 %): a faithful figure is never
# further off than the check it replaces would allow.
TOLERANCE = 0.03


def _converts(copy: Measure, fact: Measure) -> bool:
    return copy.unit != fact.unit and copy.kind == fact.kind and len(copy.ends) == len(fact.ends)


def _too_fine(copy: Measure, fact: Measure) -> bool:
    """Some end has more than one significant digit more than its fact's end (an integer's trailing zeros read in
    the copy's favour: not digits in the copy, digits in the fact)."""
    return any(_significant(said, zeros=False) > _significant(stated, zeros=True) + 1
               for said, stated in zip(copy.ends, fact.ends, strict=True))


def _within(said: str, stated: str, fact: Measure, unit: str) -> bool:
    """Each end within the number check's tolerance of the fact's, converted (TOLERANCE)."""
    converted = _convert(_value(stated), fact.unit, unit)
    return abs(_value(said) - converted) <= TOLERANCE * abs(converted) + 1e-9


def faithful(copy: Measure, fact: Measure) -> bool:
    """Whether `copy` is a conversion of `fact` by the module's rules: an exact one, or, said as an approximation or a
    limit, a fair rounding of it; a limit always true of it (_true_side: "over 6,600 feet" is not, of over 2 km, which
    is 6,562)."""
    return (_converts(copy, fact) and not _too_fine(copy, fact) and _true_side(copy, fact)
            and (_exact(copy, fact) or _rounded(copy, fact)))


def _exact(copy: Measure, fact: Measure) -> bool:
    """Rounded no more coarsely than the fact, and within the number check's tolerance (TOLERANCE: "2 km" for "1 mile"
    is 1.61 km to the kilometre, but 24 % off: never)."""
    for said, stated in zip(copy.ends, fact.ends, strict=True):
        if abs(_value(said) - _convert(_value(stated), fact.unit, copy.unit)) > _step_max(said) / 2 + 1e-9:
            return False
        if not _within(said, stated, fact, copy.unit):
            return False
    coarsest_copy = max(_step_max(e) for e in copy.ends)
    coarsest_fact = max(_step_min(e) for e in fact.ends) * _scale(fact.unit, copy.unit)
    return coarsest_copy <= coarsest_fact * (1 + 1e-9)


ROUNDED = 0.01        # how far off a figure said with "about" may be, of the fact's, converted
ROUNDED_OPEN = 0.02   # ... when the fact's own rounding leaves that much open ("3 metres" is 2.5 to 3.5)


def _rounded(copy: Measure, fact: Measure) -> bool:
    """Said as an approximation or a limit (_BOUNDS): each end is the fact's rounded to the copy's own last digit, at
    most ROUNDED off (ROUNDED_OPEN inside half a step of the fact's finest end); a span keeps two ends."""
    if not copy.bound or len(set(copy.ends)) < len(set(fact.ends)):
        return False
    open_to = min(_step_max(e) for e in fact.ends) / 2 * _scale(fact.unit, copy.unit)
    for said, stated in zip(copy.ends, fact.ends, strict=True):
        value, converted = _value(said), _convert(_value(stated), fact.unit, copy.unit)
        off, size = abs(value - converted), abs(converted)
        if off > _step_max(said) / (2 if copy.bound == "about" else 1) + 1e-9:
            return False
        if off > ROUNDED * size and (off > ROUNDED_OPEN * size or off > open_to):
            return False
    return True


# How far on the wrong side a limit must be to refuse a script or a drawn line for it (false_limits): two real Reels say
# "almost 31 miles" for almost 50 km (31.07, 0.2 % off). Nearer than this it is left, as written, to the checking model.
LIMIT_SLACK = 0.0025


def _true_side(copy: Measure, fact: Measure, slack: float = 1e-9) -> bool:
    """Whether a floor ("over") is no higher, and a ceiling ("up to", "nearly", "under") no lower, than the fact,
    and neither stands for the other."""
    if {copy.bound, fact.bound} == {"floor", "ceiling"}:
        return False
    ends = [(_value(said), _convert(_value(stated), fact.unit, copy.unit))
            for said, stated in zip(copy.ends, fact.ends, strict=True)]
    return not (copy.bound == "floor" and any(v > c + slack * abs(c) for v, c in ends)
                or copy.bound == "ceiling" and any(v < c - slack * abs(c) for v, c in ends))


def over_precise(copy: Measure, fact: Measure) -> bool:
    """Whether `copy` gives `fact` in another unit (each end within 3 % of the fact's, converted) more finely than the
    fact states it: "137.8 feet" or "137.795 feet" for "42 metres"."""
    if not _converts(copy, fact) or not _too_fine(copy, fact):
        return False
    return all(_within(said, stated, fact, copy.unit) for said, stated in zip(copy.ends, fact.ends, strict=True))


def _fact_measures(sheet: dict[str, Any] | None) -> list[tuple[str, str, Measure]]:
    """(fact id, the text, a measure in it) for every measure the sheet's facts state: in a statement and in its
    hedge, the form the copy is told to say (a disputed fact's signed form: the Unfinished Obelisk's fact-3 says
    "around 41.75 metres" and its hedge "between roughly 41.75 metres and 42 metres"; figure_gate.evidence_texts
    reads both too)."""
    out = []
    for fact in (sheet or {}).get("facts") or []:
        if isinstance(fact, dict):
            for text in dict.fromkeys(str(fact.get(field) or "") for field in ("statement", "hedge")):
                out += [(str(fact.get("id") or ""), text, m) for m in measures(text)]
    return out


def number_verdicts(text: str, sheet: dict[str, Any] | None) -> tuple[set[float], set[float]]:
    """For the number check (trace_check.untraced_numbers), the numbers of `text` this module decides, as unsigned
    values (fact_sheet.numbers_in reads no sign): (each end of a measure that is a faithful conversion of a fact's
    measure: a number of the sheet, in every kind; each end of one that gives a fact's measure more finely than the
    fact states it and is faithful to none: not one)."""
    facts = [f for _, _, f in _fact_measures(sheet)]
    traced: set[float] = set()
    finer: set[float] = set()
    for m in measures(text) if facts else []:
        values = {abs(_value(e)) for e in m.ends}
        if any(faithful(m, f) for f in facts):
            traced |= values
        elif any(over_precise(m, f) for f in facts):
            finer |= values
    return traced, finer - traced


@dataclass(frozen=True)
class Conversion:
    """A measure of the copy shown to the checker in its fact's own words: `said` (as published) on surface `where`
    became `shown` (the fact's figure as the fact writes it), traced to fact `fact_id`."""
    where: str
    said: str
    shown: str
    fact_id: str


def in_fact_units(pairs: list[tuple[str, str]], sheet: dict[str, Any] | None
                  ) -> tuple[list[tuple[str, str]], list[Conversion]]:
    """`pairs` (where, text) with every faithful conversion of a fact's measure written as that fact's figure, and
    the conversions made. A measure the copy already pairs with a bracketed figure ("137 feet (41.75 m)") is left as
    written: the fact's figure is there to read. One paired aloud ("about 280 feet, or 85 meters": us_note) becomes the
    fact's figure once, not "85 metres, or 85 meters"."""
    facts = _fact_measures(sheet)
    if not facts:
        return list(pairs), []
    out, made = [], []
    for where, text in pairs:
        pieces, last = [], 0
        found = measures(text)
        for i, m in enumerate(found):
            if _PAIRED.match(text, m.end):
                continue
            near = found[max(i - 1, 0):i + 2]
            hits = [(_spoken_pair(text, m, f, near), fid, statement, f)
                    for fid, statement, f in facts if faithful(m, f)]
            if not hits:
                continue
            (start, end), fid, statement, f = next((h for h in hits if h[0] != (m.start, m.end)), hits[0])
            shown = statement[f.start:f.end]
            words = _BOUND.search(text[:start])
            flat_half = (start, end) == (m.start, m.end) and _beside(text, m, f, near)
            if (m.bound == "about" and f.bound in ("floor", "ceiling") and words and words.start() >= last
                    and not flat_half):
                # us_figure's "about 20 feet" for "over 6 metres": the fact's own limit, not "about 6 metres"
                start, shown = words.start(), f"{f.bound_words} {shown}"
            pieces += [text[last:start], shown]
            last = end
            made.append(Conversion(where, text[start:end], shown, fid))
        out.append((where, "".join(pieces) + text[last:]))
    return out, made


def _spoken_pair(text: str, m: Measure, fact: Measure, near: list[Measure]) -> tuple[int, int]:
    """The characters of `m`, with the fact's own figure said beside it ("about 280 feet, or 85 meters,": either
    first)."""
    for other in near:
        # a limit's own figure said flat is left to be judged, unless one word covers both ("more than 6.6 short tons,
        # or 6 tonnes")
        flat = fact.bound in ("floor", "ceiling") and fact.bound not in (other.bound, m.bound)
        if (other is m or other.unit != fact.unit or flat
                or not _same_ends(other, fact)):
            continue
        first, second = sorted((m, other), key=lambda x: x.start)
        joined = _SPOKEN_PAIR.fullmatch(text[first.end:second.start])
        if joined:
            aside = joined.group(1) and re.match(r",(?=\s+[a-z])", text[second.end:])   # the aside's closing comma
            return first.start, second.end + (1 if aside else 0)
    return m.start, m.end


def _beside(text: str, m: Measure, fact: Measure, near: list[Measure]) -> bool:
    """Whether the fact's own figure is said beside `m`, whatever word it is said with."""
    return any(_spoken_pair(text, m, replace(fact, bound=""), [other]) != (m.start, m.end) for other in near)


def as_published(claim: str, where: str, made: list[Conversion]) -> str:
    """A claim the checker reported, in the published copy's words again: each fact figure shown in place of a
    conversion on that surface (any surface when the checker named none) given back as it was said."""
    for c in made:
        if c.shown in claim and (not where or where == c.where):
            claim = claim.replace(c.shown, c.said, 1)
    return claim


# ---------------------------------------------------------------- each metric fact's US figure, ready made (rc89)
# A Reel came out in metres only though the house rule and the operator's note ask for US units first (Derinkuyu,
# 2026-12-23): the writer was told both to give US units and never to derive a figure. Code now gives it the figures.
_METRIC = ("mm", "cm", "m", "km", "m2", "km2", "ha", "m3", "l", "ml", "g", "kg", "t", "m/s", "km/h", "c")
_US_NAMES = {"in": ("inch", "inches"), "ft": ("foot", "feet"), "mi": ("mile", "miles"),
             "ft2": ("square foot", "square feet"), "mi2": ("square mile", "square miles"), "acre": ("acre", "acres"),
             "ft3": ("cubic foot", "cubic feet"), "gal": ("gallon", "gallons"), "oz": ("ounce", "ounces"),
             "lb": ("pound", "pounds"), "short ton": ("short ton", "short tons"), "mph": ("mph", "mph"),
             "f": ("degree Fahrenheit", "degrees Fahrenheit")}
_FINEST = 6   # significant digits tried
NO_US_UNIT = "no US unit is in use for it"
_SMALL = r"(?:nano|micro)met(?:re|er)s?|nm|µm|μm"
_METRIC_UNIT = "|".join(re.escape(s) for s in sorted((s for s, u in _CANON.items() if u in _METRIC), key=len,
                                                     reverse=True))
_METRIC_FIGURE = re.compile(r"(?<![\w.,])(?:" + _NUM + r")[\s-]*(?:(?P<small>" + _SMALL + r")|(?P<ton>tons?)|"
                            + _METRIC_UNIT + r")(?![\w²³])", re.IGNORECASE)


@dataclass(frozen=True)
class UsFigure:
    """A metric measure of a fact as the fact says it (`said`) and its US figure as copy says it (`us`: "about 280
    feet"), or `us` "" and the reason there is none (`why`). `kept`: a mass in tonnes that has none, as copy says it
    ("1,090 metric tons": the fact's own number)."""
    fact_id: str
    said: str
    us: str
    why: str = ""
    kept: str = ""


def _us_units(m: Measure) -> tuple[str, ...]:
    """The US units a reader expects for a metric measure of that size, best first; () when none is in use."""
    largest = max(abs(_value(e)) for e in m.ends) * _SIZES[m.unit][1]
    if m.kind == "length":
        if m.unit == "km":
            return ("mi", "ft") if largest >= 1590 else ("ft",)
        return ("in",) if largest < 1 else ("ft",)
    if m.kind == "mass":
        if m.unit == "t":   # a heavier one keeps the fact's own number, in "metric tons" (_metric_tons; rc104)
            return ("lb",) if largest < 5000 else ()
        return ("oz",) if largest < 0.45 else ("lb",)
    return {"m2": ("ft2",), "ha": ("acre",), "km2": ("mi2", "acre") if largest >= 2.56e6 else ("acre",),
            "m3": ("ft3",), "l": ("gal",), "m/s": ("mph",), "km/h": ("mph",), "c": ("f",)}.get(m.unit, ())


def _metric_tons(m: Measure) -> str:
    """A mass in tonnes with no US unit in use, as American copy says it: the fact's own number and words, the unit
    spelled "metric tons" (rc104: the Unfinished Obelisk's "1090 metric tons" was handed to the writer as "about 1,200
    short tons" and published so). "" for any other measure."""
    if m.unit != "t" or _us_units(m):
        return ""
    return " ".join(x for x in (m.bound_words, " to ".join(m.ends),
                                "metric ton" if m.ends == ("1",) else "metric tons") if x)


def _rounded_to(value: float, places: int, bound: str) -> list[str]:
    """`value` at 10^-places, as copy writes it: the side its limit keeps true first ("over": below it), else the
    nearest."""
    step = 10.0 ** -places
    down, up = math.floor(value / step), math.ceil(value / step)
    steps = [down, up] if bound == "floor" else [up, down] if bound == "ceiling" else sorted(
        (down, up), key=lambda n: abs(n * step - value))
    said = [f"{n * step:,.{max(places, 0)}f}" for n in steps]
    return [x.rstrip("0").rstrip(".") if "." in x else x for x in said]


def us_figure(m: Measure) -> str:
    """The US figure for a fact's metric measure, as copy says it aloud: the roundest one `faithful` accepts (a span's
    ends to one step). A flat fact's is flat within ROUNDED, else said with "about" (review R4). A limit's keeps its
    words where a figure of two digits is true of them ("more than 830 square miles"), else is said with "about" ("about
    20 feet" for over 6 metres: "over 20" is false and "over 19.6" is not said aloud; round 2). "" when no US unit is
    in use for it, or none is faithful."""
    if m.bound in ("floor", "ceiling"):
        tries = [((m.bound,), 2), (("about",), 2), ((m.bound,), _FINEST), (("about",), _FINEST)]
    else:
        tries = [((m.bound,) if m.bound else ("", "about"), _FINEST)]
    for unit in _us_units(m) if m.unit in _METRIC else ():
        for bounds, digits in tries:
            if said := _ready(m, unit, bounds, digits):
                words = m.bound_words.lower() if said.bound == m.bound else said.bound
                name = _US_NAMES[unit][0 if said.ends == ("1",) else 1]
                return " ".join(x for x in (words, " to ".join(said.ends), name) if x)
    return ""


def _ready(m: Measure, unit: str, bounds: tuple[str, ...], digits: int) -> Measure | None:
    """The roundest figure in `unit` for the fact's measure `m`, said in one of `bounds`, of at most `digits`
    significant digits: faithful, true of a limit, and flat only within ROUNDED."""
    values = [_convert(_value(e), m.unit, unit) for e in m.ends]
    first = -math.floor(math.log10(max(abs(v) for v in values) or 1.0))
    for places in range(first, first + _FINEST):
        for figures in product(*(_rounded_to(v, places, bounds[0]) for v in values)):
            if max(_significant(x, zeros=False) for x in figures) > digits:
                continue
            for bound in bounds:
                said = Measure(figures, unit, 0, 0, bound)
                close = bound or all(abs(_value(x) - v) <= ROUNDED * abs(v)
                                     for x, v in zip(figures, values, strict=True))
                if close and faithful(said, m):
                    return said
    return None


@dataclass(frozen=True)
class FalseLimit:
    """A figure the copy says as a limit (`said`: "over 20 feet") that is not true of the measure it converts (`fact`:
    "over 6 metres", 19.7 feet), and that measure's figure as copy may say it (`us`)."""
    said: str
    fact: str
    us: str


def false_limits(text: str, texts: list[str]) -> list[FalseLimit]:
    """Each measure of `text`, said as a limit, that converts a measure of `texts` (the facts and their quotes, or a
    run's evidence) on its wrong side (by more than LIMIT_SLACK) or with a word that points the other way ("up to 20
    feet" for over 6 metres). None where they state that very figure (it is then judged as any claim), or where it is
    true of one of them."""
    limits = [m for m in measures(text) if m.bound in ("floor", "ceiling")]
    stated = [(t, found, m) for t in texts for found in [measures(t)] for m in found] if limits else []
    out = []
    for copy in limits:
        if any(m.unit == copy.unit and _same_ends(m, copy) for _, _, m in stated):
            continue
        near = [(t, found, m) for t, found, m in stated if _converts(copy, m) and all(
            _within(x, y, m, copy.unit) for x, y in zip(copy.ends, m.ends, strict=True))]
        wrong = [x for x in near if not _true_side(copy, x[2], LIMIT_SLACK)]
        if wrong and len(wrong) == len(near):
            t, found, m = wrong[0]
            as_said = " ".join(x for x in (m.bound_words, t[m.start:m.end]) if x)
            us = (_stated_us(t, m, found) or us_figure(m)) if m.unit in _METRIC else as_said
            out.append(FalseLimit(f"{copy.bound_words} {text[copy.start:copy.end]}", as_said, us))
    return out


def fact_texts(sheet: dict[str, Any] | None) -> list[str]:
    """What the sheet's facts state: each statement, hedge and quote."""
    return [str(t) for f in (sheet or {}).get("facts") or [] if isinstance(f, dict)
            for t in (f.get("statement"), f.get("hedge"),
                      *(e.get("quote") for e in f.get("evidence") or [] if isinstance(e, dict))) if t]


def _same_ends(a: Measure, b: Measure) -> bool:
    return [_value(e) for e in a.ends] == [_value(e) for e in b.ends]


def _counterpart(copy: Measure, fact: Measure) -> bool:
    """The same quantity in another unit, allowing for the rounding the number check accepts."""
    return _converts(copy, fact) and all(_within(a, b, fact, copy.unit)
                                          for a, b in zip(copy.ends, fact.ends, strict=True))


def _stated_us(text: str, m: Measure, found: list[Measure]) -> str:
    """The US figure the fact itself gives for `m` ("44 meters (144 feet)"), its unit spelled as us_figure's, or ""."""
    if _metric_tons(m):  # Even when a source prints both units, the writer and metric_only keep the metric mass.
        return ""
    own = [u for u in found if u.unit not in _METRIC and _counterpart(u, m)
           and not (m.unit == "t" and u.unit in ("short ton", "long ton"))]
    near = min(own, key=lambda u: abs(u.start - m.start), default=None)
    if near is None:
        return ""
    name = _US_NAMES.get(near.unit, (near.unit, near.unit))
    return " ".join(x for x in (m.bound_words or near.bound_words, " to ".join(near.ends),
                                name[0 if near.ends == ("1",) else 1]) if x)


@lru_cache(maxsize=1024)   # the draw-time gates read a sheet's facts for every figure
def with_us(text: str) -> tuple[str, ...]:
    """`text` (a fact's statement or hedge), and, when it gives a measure in metric only, the same with its US figure
    (us_figure) in that measure's place: both are what the fact says, so a figure drawn in either is signed."""
    found, out, last = measures(text), "", 0
    for m in (x for x in found if x.unit in _METRIC):
        us = "" if _stated_us(text, m, found) else us_figure(m)
        if us:
            before = _BOUND.search(text[:m.start]) or _BETWEEN.search(text[:m.start])   # said again in the US figure
            out += text[last:before.start() if before else m.start] + us
            last = m.end
    return (text, out + text[last:]) if out else (text,)


# What may stand between two units of one quantity and still leave them unjoined: nothing, a comma or an "and", after at
# most the measure's own "of <noun>" or dimension word ("27,000 square feet of reliefs, 2,500 square meters", "280 feet
# deep, 85 meters"). Any other words ("30 feet tall, or 9 meters", "10 feet high and 3 meters thick") are read as sense.
_LOOSE_GAP = re.compile(r"(?:\s+of(?:\s+\w+){1,3}|\s+(?:deep|tall|high|wide|long|thick|across)(?=\s*,))?"
                        r"(?:\s*,\s*(?:and\s+)?|\s+(?:and\s+)?)", re.IGNORECASE)
# a bare figure right after a measure, with nothing it counts ("27,000 square feet, 2,500."), never "Within 40 miles, 12
# temples stand"
_LOOSE_FIGURE = re.compile(r"\s*,?\s+\d[\d,.]*(?<![,.])(?![\d,.]*\d)(?=\s*(?:[,;.!?]|$|and\b))")


def loose_measures(text: str) -> list[str]:
    """Each place `text` leaves two measures of one sentence without the word that joins them, as written: one quantity
    in two units with no "or" or bracket between, or a measure with a bare figure right after it. Only what cannot be
    read as sense (review of rc90: a false find refuses a sound edit, which is worse than a miss)."""
    out = []
    for sentence in sentence_ends.split(text or ""):
        found = measures(sentence)
        for a, b in pairwise(found):
            one = _converts(a, b) and all(_within(x, y, b, a.unit) for x, y in zip(a.ends, b.ends, strict=True))
            if one and _LOOSE_GAP.fullmatch(sentence[a.end:b.start]):
                out.append(sentence[a.start:b.end])
        out += [sentence[m.start:m.end + x.end()] for m in found
                for x in [_LOOSE_FIGURE.match(sentence[m.end:])] if x]
    return list(dict.fromkeys(out))


@lru_cache(maxsize=1024)
def in_brackets(text: str) -> str:
    """`text` with each measure said aloud in both units ("about 280 feet, or 85 meters, down") written as print pairs
    them ("about 280 feet (85 meters) down"): the form every reader of drawn figures knows as one figure."""
    out, last, found = "", 0, measures(text)
    for a, b in pairwise(found):
        joined = _SPOKEN_PAIR.fullmatch(text[a.end:b.start])
        us, metric = (a, b) if b.unit in _METRIC else (b, a)
        if (not joined or a.start < last or us.unit in _METRIC or metric.unit not in _METRIC
                or not _converts(us, metric)
                or not all(_within(x, y, metric, us.unit) for x, y in zip(us.ends, metric.ends, strict=True))):
            continue
        out += f"{text[last:a.end]} ({text[b.start:b.end]})"
        last = b.end + (1 if joined.group(1) and re.match(r",(?=\s+[a-z])", text[b.end:]) else 0)
    return out + text[last:]


def us_figures(sheet: dict[str, Any] | None) -> list[UsFigure]:
    """Every metric measure the sheet's facts state (statement and hedge), once per fact and figure, with its US figure
    or the reason there is none."""
    out: dict[tuple[str, str], UsFigure] = {}
    for fact in (sheet or {}).get("facts") or []:
        if not isinstance(fact, dict):
            continue
        fid = str(fact.get("id") or "")
        for text in dict.fromkeys(str(fact.get(field) or "") for field in ("statement", "hedge")):
            found = measures(text)
            for m in (x for x in found if x.unit in _METRIC):
                said = " ".join(x for x in (m.bound_words, text[m.start:m.end]) if x)
                us = _stated_us(text, m, found) or us_figure(m)
                out.setdefault((fid, said.lower()), UsFigure(fid, said, us, "" if us else (
                    "every US figure rounded as it is would misstate it" if _us_units(m) else NO_US_UNIT),
                    "" if us else _metric_tons(m)))
            for x in _METRIC_FIGURE.finditer(text):
                if not any(m.start <= x.start() < m.end for m in found):
                    why = (NO_US_UNIT if x.group("small") else
                           "a bare ton: the fact does not say which" if x.group("ton") else
                           "one side of a dimension pair, a rate or a part of a figure")
                    out.setdefault((fid, x.group(0).lower()), UsFigure(fid, x.group(0), "", why))
    return list(out.values())


US_RULE = """UNITS: the audience is American, so say each measure in US units first, with the metric figure beside it.
<us_figures> gives the US figure of each metric measure in the facts, worked out by code and accepted by the fact
checks: it counts as the fact's own figure wherever a rule asks for a figure the facts state. Use it exactly as given,
its "about" included. Never convert or round anything yourself: a measure with no line here is said as its fact says it.
- Narration (the voice drops brackets): "about 280 feet, or 85 meters," the first time the main measure is said; that
  measure again, and any lesser one the word range has no room for, in the US figure alone. A figure that needs its
  "about" is told in the body, never in the first sentence, the payoff or the final loop sentence.
- Captions, slides and the first comment: "about 280 feet (85 m)", or the US figure alone where room is short.
- Titles and covers: the US figure alone, with its hedge. A number card: "About 280 ft (85 m)" within its limit, else
  the US figure alone, and only a figure the narration says. A scale comparison: the US figure's number, in ft.
- A limit keeps the fact's own words on the metric figure: "about 20 feet, or just over 6 meters".
- A mass whose line here is in metric tons is said once, exactly as that line gives it, on every surface, a number card
  too ("1,090 metric tons"): never converted to short tons, and never a bare "tons".
- A disputed fact's hedge covers both figures: "by one estimate, about 280 feet, or 85 meters"."""


def us_note(sheet: dict[str, Any] | None) -> str:
    """The writer's and every editor's units block: the one rule and each metric measure's ready US figure, a mass in
    tonnes as it is said (its own number in "metric tons"); "" when the sheet has none (nothing to convert)."""
    lines = [f'{u.fact_id}: "{u.said}" = {u.us or u.kept}' for u in us_figures(sheet) if u.us or u.kept]
    return "\n\n" + US_RULE + "\n<us_figures>\n" + "\n".join(lines) + "\n</us_figures>" if lines else ""


# Quote a whole figure on the review card, including a scale word, a compound number or a span. This is
# text for a reader, so recognising "twenty-five tons" here gives the number checker no new conversions.
_TON_WORD = r"(?:" + "|".join((*NUMBER_WORDS, "hundred", *SCALE_WORDS)) + r")\b"
_TON_SCALE = rf"(?:[\s‑-]+(?:{'|'.join(SCALE_WORDS)})|(?:{'|'.join(GLUED_SCALE)})\b)"
_TON_END = (rf"(?:(?:{_DIGIT_NUMBER}){_TON_SCALE}?"
            rf"|{_TON_WORD}(?:[\s‑-]+(?:(?:and|point)\s+)?{_TON_WORD}){{0,12}})")
_LOOSE_TON = re.compile(rf"(?<![\w.,/]){_TON_END}(?:\s*(?:[–—-]|\bto\b|\band\b)\s*{_TON_END})?"
                        r"\+?[\s‑–-]*(?:(?P<which>metric|short|long|U\.?S\.?|imperial)[\s‑–-]+)?"
                        r"tons?(?![\w²³])", re.IGNORECASE)
LOOSE_TON = 'a ton that is not said as a metric ton; say the mass as its fact gives it, a tonne as "metric tons"'


def loose_tons(pairs: list[tuple[str, str]], sheet: dict[str, Any] | None) -> list[tuple[str, str, str]]:
    """(the figure as said, where, why) for each figure of `pairs` (where, text) in tons that are not metric tons: a
    bare "tons" or a conversion. Only a fact that states the mass in short or long tons alone keeps that unit.
    A conversion in a supporting quote cannot override the fact. Once per figure, its surfaces joined."""
    stated = _fact_measures(sheet)
    given = [m for fid, _, m in stated if m.unit in ("short ton", "long ton")
             and not any(other == fid and t.unit == "t" and _counterpart(m, t) for other, _, t in stated)]
    out: dict[str, tuple[str, list[str]]] = {}
    for where, text in pairs:
        found = measures(text)
        for x in _LOOSE_TON.finditer(text):
            own = next((m for m in found if m.start <= x.start() < m.end), None)
            if (x.group("which") or "").lower() == "metric" or (
                    own and any(g.unit == own.unit and _same_ends(g, own) for g in given)):
                continue
            places = out.setdefault(x.group(0).lower(), (x.group(0), []))[1]
            if where not in places:
                places.append(where)
    return [(said, ", ".join(places), LOOSE_TON) for said, places in out.values()]


def metric_only(pairs: list[tuple[str, str]], sheet: dict[str, Any] | None) -> list[tuple[str, str, str]]:
    """(the measure as said, where, its US figure) for each measure of a fact that a surface of `pairs` gives in metric
    with no US figure for it on that surface, where the fact has one; once per US figure, its surfaces joined."""
    facts = [(f, _stated_us(text, f, measures(text)) or us_figure(f))
             for _, text, f in _fact_measures(sheet) if f.unit in _METRIC]
    out: dict[str, tuple[str, list[str]]] = {}
    for where, text in pairs:
        found = measures(text)
        for m in (x for x in found if x.unit in _METRIC):
            us = next((us for f, us in facts if us and _equal(m, f)), "")
            beside = [(end, u.unit) for u in found if u.unit not in _METRIC and u.kind == m.kind for end in u.ends]
            if us and not all(any(_within(said, stated, m, unit) for said, unit in beside) for stated in m.ends):
                places = out.setdefault(us, (text[m.start:m.end], []))[1]
                if where not in places:
                    places.append(where)
    return [(said, ", ".join(places), us) for us, (said, places) in out.items()]


def _equal(a: Measure, b: Measure) -> bool:
    """The same metric measure, in any metric unit of its kind ("1,800 m", "1.8 km")."""
    return a.kind == b.kind and len(a.ends) == len(b.ends) and all(
        math.isclose(_convert(_value(x), a.unit, b.unit), _value(y), rel_tol=1e-6)
        for x, y in zip(a.ends, b.ends, strict=True))
