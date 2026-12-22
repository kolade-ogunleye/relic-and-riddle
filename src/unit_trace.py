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
claim says, never the arithmetic. A wrong or over-rounded conversion is left as written, and judged as before.

Rules (faithful):
- same kind, another unit, and as many ends as the fact's (a span for a span, one figure for one);
- each end is the fact's end converted and rounded to the decimals the copy writes ("137" for 136.98 ft);
- the copy's step (its last written digit, the coarsest of its ends) is no coarser than the fact's, converted: a span is
  stated to its coarsest end ("41.75 to 42 metres" to the metre: 3.28 ft), so "137 to 138 feet" keeps it and "140 feet"
  (a step of 10 ft) does not; "41.75 metres" alone keeps only a figure to the tenth of a foot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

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
# A number and the unit after it (a space or a hyphen between: "137 feet", "137-foot", "42m"), the unit optional
_NUMBER = re.compile(r"(?<![\w.,])(?P<num>" + _NUM + r")(?![\d])(?:[\s -]*(?P<unit>" + _UNIT + r")(?![\w²³]))?",
                     re.IGNORECASE)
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
    found = [(m, m.group("num"), _CANON.get((m.group("unit") or "").lower())) for m in _NUMBER.finditer(text)]
    out: list[Measure] = []
    i = 0
    while i < len(found):
        m, num, unit = found[i]
        if i + 1 < len(found):
            m2, num2, unit2 = found[i + 1]
            gap = text[m.end():m2.start()]
            joined = _SPAN_JOIN.fullmatch(gap) or (_AND_JOIN.fullmatch(gap) and (
                _BETWEEN.search(text[:m.start()]) or (unit and unit == unit2)))
            if joined and unit2 and unit in (None, unit2):
                out.append(Measure((num, num2), unit2, m.start(), m2.end()))
                i += 2
                continue
        if unit:
            out.append(Measure((num,), unit, m.start(), m.end()))
        i += 1
    return out


def _value(digits: str) -> float:
    return float(digits.replace(",", ""))


def _step(digits: str) -> float:
    """The step of a number as written: its last written digit (an integer is stated to the unit)."""
    return 10.0 ** -len(digits.split(".")[1]) if "." in digits else 1.0


def _convert(value: float, unit: str, to: str) -> float:
    if _SIZES[unit][0] == "temperature":
        celsius = value if unit == "c" else (value - 32) * 5 / 9
        return celsius if to == "c" else celsius * 9 / 5 + 32
    return value * _SIZES[unit][1] / _SIZES[to][1]


def _scale(unit: str, to: str) -> float:
    """How a step in `unit` measures in `to` (a difference: no temperature offset)."""
    return _SIZES[unit][1] / _SIZES[to][1]


def faithful(copy: Measure, fact: Measure) -> bool:
    """Whether `copy` is an exact conversion of `fact` (the module's rules)."""
    if copy.unit == fact.unit or copy.kind != fact.kind or len(copy.ends) != len(fact.ends):
        return False
    for said, stated in zip(copy.ends, fact.ends, strict=True):
        if abs(_value(said) - _convert(_value(stated), fact.unit, copy.unit)) > _step(said) / 2 + 1e-9:
            return False
    coarsest_copy = max(_step(e) for e in copy.ends)
    coarsest_fact = max(_step(e) for e in fact.ends) * _scale(fact.unit, copy.unit)
    return coarsest_copy <= coarsest_fact * (1 + 1e-9)


def _fact_measures(sheet: dict[str, Any] | None) -> list[tuple[str, str, Measure]]:
    """(fact id, its statement, a measure in it) for every measure the sheet's facts state."""
    out = []
    for fact in (sheet or {}).get("facts") or []:
        if isinstance(fact, dict):
            statement = str(fact.get("statement") or "")
            out += [(str(fact.get("id") or ""), statement, m) for m in measures(statement)]
    return out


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
