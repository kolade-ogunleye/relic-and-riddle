"""
src/number_words.py
===================
The numbers a text says in words, for the number check (trace_check.untraced_numbers): "over one hundred" is the figure
100 as "over 100" is, in the facts and in the script alike (2026-12-28: a title was refused four times for "Over 100"
because its fact said "over one hundred").

Read are cardinals ("two thousand and five", "three point five"), "a hundred", "a dozen", "half a million", "two and
a half", "20 million", "94 and 104 million", years said in two halves, and ordinals from the fourth on, the first three
only as a century's or a dynasty's. Not read, since they state no figure: "one" that counts no unit ("no one", "one of
them"), "hundreds", "several thousand", fractions ("two thirds", "a fifth"), "twice".
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_UNITS = {w: n for n, w in enumerate("one two three four five six seven eight nine".split(), 1)}
_TEENS = {w: n for n, w in enumerate("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
                                     "nineteen".split(), 10)}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_ORDINALS = {w: n for n, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth "
    "sixteenth seventeenth eighteenth nineteenth twentieth".split(), 1)} | {
    w[:-1] + "ieth": n for w, n in _TENS.items()}
_PARTS = {"half", "halves", "third", "thirds", "quarter", "quarters", "fourth", "fourths", "fifth", "fifths", "sixths",
          "sevenths", "eighths", "ninths", "tenth", "tenths", "hundredth", "hundredths", "thousandth", "thousandths"}
_AGES = {"century", "centuries", "millennium", "millennia", "dynasty", "dynasties"}
UNITS = re.compile(     # what makes "one" a figure
    r"(?:square|cubic|metres?|meters?|kilomet(?:re|er)s?|centimet(?:re|er)s?|millimet(?:re|er)s?|foot|feet|inch(?:es)?|"
    r"miles?|yards?|tonnes?|tons?|kilograms?|grams?|kilos?|pounds?|ounces?|degrees?|percent|hectares?|acres?|"
    r"lit(?:re|er)s?|gallons?)$")
_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?(?![\w])|[A-Za-z]+(?:['’][a-z]+)?|[^\s\w-]|[-–—]")


@dataclass(frozen=True)
class Said:
    """One number said: its values (more than one where it can be read in two ways: the "two" of "two or three
    million"), its words, the word after it, whether it numbers a century, and whether it is a least ("over ...")."""
    readings: tuple[float, ...]
    words: str
    after: str = ""
    century: bool = False
    least: bool = False


class _Reader:
    def __init__(self, text: str):
        found = [m for m in _TOKEN.finditer(text or "") if m[0] != "-"]   # a hyphen joins: "twenty-five"
        self.text, self.at = text or "", [(m.start(), m.end()) for m in found]
        self.words = [re.sub(r"['’]s$", "", m[0].lower()) for m in found] + [""] * 9   # the end, for every look ahead

    def under_hundred(self, i: int) -> tuple[int, int] | None:
        """(the value, the next place) of "seven", "fifteen", "sixty", "sixty-three"."""
        word = self.words[i]
        if word in _TENS:
            unit = _UNITS.get(self.words[i + 1])
            return (_TENS[word] + unit, i + 2) if unit else (_TENS[word], i + 1)
        value = _UNITS.get(word) or _TEENS.get(word)
        return (value, i + 1) if value else None

    def group(self, i: int) -> tuple[int, int] | None:
        """... of what stands before a scale: "two hundred and five", "eighteen hundred", "a hundred"."""
        if self.words[i] in ("a", "an") and self.words[i + 1] == "hundred":
            value, i = 1, i + 1
        elif got := self.under_hundred(i):
            value, i = got
        else:
            return None
        if self.words[i] != "hundred":
            return value, i
        value, i = value * 100, i + 1
        rest = self.under_hundred(i + (self.words[i] == "and"))
        return (value + rest[0], rest[1]) if rest else (value, i)

    def cardinal(self, i: int) -> tuple[float, int] | None:
        words = self.words
        if words[i] == "half" and words[i + 1] in ("a", "an"):
            size = _SCALES.get(words[i + 2]) or {"dozen": 12, "hundred": 100}.get(words[i + 2])
            return (size / 2, i + 3) if size else None
        if words[i][:1].isdigit():   # "20 million", "1.5 billion"
            size = _SCALES.get(words[i + 1])
            return (float(words[i].replace(",", "")) * size, i + 2) if size else None
        if words[i] in ("a", "an") and (size := _SCALES.get(words[i + 1]) or {"dozen": 12}.get(words[i + 1])):
            total, i, last = float(size), i + 2, size
        else:
            if not (got := self.group(i)):
                return None
            total, i, last = float(got[0]), got[1], 0
            if words[i] == "dozen":
                return total * 12, i + 1
            if words[i] == "point" and words[i + 1] in _UNITS | {"zero": 0}:
                digits = ""
                i += 1
                while words[i] in _UNITS | {"zero": 0}:
                    digits, i = digits + str(_UNITS.get(words[i], 0)), i + 1
                total += float(f"0.{digits}")
            elif words[i:i + 3] == ["and", "a", "half"]:
                total, i = total + 0.5, i + 3
            if size := _SCALES.get(words[i]):
                total, i, last = total * size, i + 1, size
        while last > 100:   # "... thousand (and) two hundred", "two million three hundred thousand"
            part = self.group(i + (words[i] == "and"))
            if not part:
                break
            size = _SCALES.get(words[part[1]], 1)
            if part[0] * size >= last:
                break
            total, i, last = total + part[0] * size, part[1] + (size > 1), size
        if last > 100 and words[i:i + 3] == ["and", "a", "half"]:   # "a million and a half"
            total, i = total + last / 2, i + 3
        return total, i

    def year(self, i: int) -> tuple[int, int] | None:
        """... of a year said in two halves: "nineteen sixty-three", "nineteen oh-two", "ten sixty-six"."""
        first = self.under_hundred(i)
        if not first or not 10 <= first[0] <= 20:
            return None
        if self.words[first[1]] in ("oh", "o") and (unit := _UNITS.get(self.words[first[1] + 1])):
            return first[0] * 100 + unit, first[1] + 2
        second = self.under_hundred(first[1])
        return (first[0] * 100 + second[0], second[1]) if second and second[0] >= 10 else None

    def scale_after(self, i: int) -> int:
        """The scale of the other end of a span whose first end stops at `i`: "94 and 104 million"."""
        i += self.words[i] in ("and", "or", "to", "–", "—")
        end = i + 1 if self.words[i][:1].isdigit() else (self.group(i) or (0, i))[1]
        return _SCALES.get(self.words[end], 0)

    def shares_a_scale(self, i: int) -> tuple[float, int] | None:
        """... of the first end of such a span."""
        word = self.words[i]
        got = (float(word.replace(",", "")), i + 1) if word[:1].isdigit() else self.under_hundred(i)
        return got if got and self.words[got[1]] not in _SCALES and self.scale_after(got[1]) else None

    def ordinal(self, i: int) -> tuple[int, int] | None:
        word, after = self.words[i], self.words[i + 1]
        if word in _TENS and after in _ORDINALS and _ORDINALS[after] < 10:
            return _TENS[word] + _ORDINALS[after], i + 2
        return (_ORDINALS[word], i + 1) if word in _ORDINALS else None

    def of_an_age(self, i: int) -> bool:
        """Whether an ordinal that ends at `i` numbers a century: "eighth century", "fifth and sixth centuries",
        "third to the tenth century"."""
        for _ in range(3):
            if self.words[i] in _AGES:
                return True
            i += self.words[i] in ("early", "mid", "late")
            if self.words[i] not in ("and", "or", "to", "through", "–", "—"):
                return self.words[i] in _AGES
            i += 1
            i += self.words[i] in ("the", "early", "mid", "late")
            i += self.words[i] in ("early", "mid", "late")
            if not (more := self.ordinal(i)):
                return False
            i = more[1]
        return self.words[i] in _AGES

    def all(self) -> list[Said]:
        out, i, words = [], 0, self.words
        while i < len(self.at):
            before = words[i - 1] if i else ""
            if got := self.ordinal(i):
                value, end = got
                century = self.of_an_age(end)
                if century or (value > 3 and before not in ("a", "an", "one") and before not in _UNITS):
                    out.append(self._said((float(value),), i, end, century))
                i = end
                continue
            if shared := self.shares_a_scale(i):
                value, end = shared
                out.append(self._said((float(value * self.scale_after(end)), float(value)), i, end))
                i = end
                continue
            got = self.cardinal(i)
            year = self.year(i)
            if not got and not year:
                i += 1
                continue
            value, end = got or (0.0, i)
            if year and year[1] > end:
                if not UNITS.match(words[year[1]]) and words[year[1]] != "year":   # "twelve twenty-foot statues"
                    out.append(self._said((float(year[0]),), i, year[1]))
                    i = year[1]
                    continue
            if words[end] in _PARTS or self.ordinal(end) or (
                    value == 1 and end == i + 1 and not UNITS.match(words[end])):
                i = end + 1 if words[end] in _PARTS or self.ordinal(end) else end
                continue
            out.append(self._said((value,), i, end))
            i = end
        return out

    def _said(self, readings, i: int, end: int, century: bool = False) -> Said:
        words = " ".join(self.text[self.at[i][0]:self.at[end - 1][1]].split())
        least = " ".join(self.words[max(0, i - 2):i]).endswith(("over", "more than", "at least"))
        return Said(tuple(readings), words, self.words[end], century, least)


def said(text: str) -> list[Said]:
    return _Reader(text).all()
