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

A figure is read only when it is read whole (figures.py's rule: never its first digits): a sign is kept ("-30 °C"); a
figure in two units ("7 ft 2 in"), a fraction ("1/3 feet"), a dimension pair ("33 x 66 ft") or a rate ("10 m per
second") is no measure here, so it goes to the checker as written, never converted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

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
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_FRACTION = "/½¼¾⅓⅔⅛⅜⅝⅞"
# A number, its sign ("-30", "−30"), and the unit after it (a space or a hyphen between: "137 feet", "137-foot",
# "42m"), the unit optional. Never a part of a fraction ("1/3", "1½").
_NUMBER = re.compile(r"(?<![\w.,/])(?P<sign>[-−](?=\d))?(?P<num>" + _NUM + r")(?![\d" + _FRACTION
                     + r"])(?:[\s -]*(?P<unit>" + _UNIT + r")(?![\w²³]))?", re.IGNORECASE)
# What makes a measure no figure of its own: inches after feet (a bare "in" is no unit here: "7 ft 2 in"), a dimension
# pair ("33 x 66 ft", "10 by 20 m"), a rate ("10 m per second", "5 km/day")
_INCHES_AFTER = re.compile(r"\s*,?\s*(?:and\s+)?\d+(?:\.\d+)?\s*(?:in\b|\"|″)", re.IGNORECASE)
_PAIR_BEFORE = re.compile(r"\d\s*(?:x|×|by)\s*$", re.IGNORECASE)
_PAIR_AFTER = re.compile(r"\s*(?:x|×|by)\s*\d", re.IGNORECASE)
_RATE_AFTER = re.compile(r"\s*(?:/|per\b|an?\s+(?:second|minute|hour|day|week|month|year)\b)", re.IGNORECASE)
_TWO_UNITS_GAP = re.compile(r"\s*,?\s*(?:and\s+)?")
_SPAN_JOIN = re.compile(r"\s*(?:-|–|—|to)\s*", re.IGNORECASE)
_AND_JOIN = re.compile(r"\s+and\s+", re.IGNORECASE)
_BETWEEN = re.compile(r"\bbetween\s+(?:\w+\s+){0,2}$", re.IGNORECASE)
_PAIRED = re.compile(r"\s*\(")   # "137 feet (41.75 m)": the copy gives the fact's own figure beside it


@dataclass(frozen=True)
class Measure:
    """One measure as written: its ends (one, or two for a span) as the digits say them, its canonical unit, and its
    characters in the text."""
    ends: tuple[str, ...]
    unit: str
    start: int
    end: int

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
                _BETWEEN.search(text[:start]) or (unit and unit == unit2)))
            if joined and unit2 and unit in (None, unit2):
                out.append(Measure((num, num2), unit2, start, end2))
                i += 2
                continue
        if unit:
            out.append(Measure((num,), unit, start, end))
        i += 1
    return [m for m in out if not _not_whole(text, m, out)]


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
    """Whether `copy` is an exact conversion of `fact` (the module's rules), and within the number check's tolerance
    (TOLERANCE: "2 km" for "1 mile" is 1.61 km to the kilometre, but 24 % off: never)."""
    if not _converts(copy, fact):
        return False
    for said, stated in zip(copy.ends, fact.ends, strict=True):
        if abs(_value(said) - _convert(_value(stated), fact.unit, copy.unit)) > _step_max(said) / 2 + 1e-9:
            return False
        if not _within(said, stated, fact, copy.unit):
            return False
    coarsest_copy = max(_step_max(e) for e in copy.ends)
    coarsest_fact = max(_step_min(e) for e in fact.ends) * _scale(fact.unit, copy.unit)
    return coarsest_copy <= coarsest_fact * (1 + 1e-9) and not _too_fine(copy, fact)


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
    written: the fact's figure is there to read."""
    facts = _fact_measures(sheet)
    if not facts:
        return list(pairs), []
    out, made = [], []
    for where, text in pairs:
        pieces, last = [], 0
        for m in measures(text):
            if _PAIRED.match(text, m.end):
                continue
            hit = next(((fid, statement, f) for fid, statement, f in facts if faithful(m, f)), None)
            if hit is None:
                continue
            fid, statement, f = hit
            shown = statement[f.start:f.end]
            pieces += [text[last:m.start], shown]
            last = m.end
            made.append(Conversion(where, text[m.start:m.end], shown, fid))
        out.append((where, "".join(pieces) + text[last:]))
    return out, made


def as_published(claim: str, where: str, made: list[Conversion]) -> str:
    """A claim the checker reported, in the published copy's words again: each fact figure shown in place of a
    conversion on that surface (any surface when the checker named none) given back as it was said."""
    for c in made:
        if c.shown in claim and (not where or where == c.where):
            claim = claim.replace(c.shown, c.said, 1)
    return claim
