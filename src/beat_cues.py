"""
src/beat_cues.py
================
When a graphic's figures and dates come in: on the word that says them (rc92, graphics redesign release A).

A graphic is on screen for one beat of the narration. Its beat's words and their times (words.json, carried on the
beat: scene_planner.segment_beats) decide what it may show and when:

  - only what its own beat says: a number card whose figure is not said there is left out, a timeline needs two of its
    dates said there, a scale or a section its figures, a map its place;
  - a figure or date starts LEAD_S before its spoken word and is fully in ENTER_S later (a place name may lead);
  - a figure whose word falls in the beat's last LATE_S is not shown there: the beat keeps its photograph;
  - every word is read once at the reading pace and the last one rests (graphic_timing.reading_end), else the beat
    keeps its photograph too.

plan() decides it from the graphic's declared spec, before the picture plan (graphic_match.on_beat: a beat that cannot
carry a graphic never gets it) and again when the graphic is drawn for its beat (graphics.draw_for_beats). A plan that
holds is made current() while the graphic is drawn: the renderers read their items' starts and the clip's length from
it. No topic names, no plans of the script: numbers, years and their words only.
"""
from __future__ import annotations

import contextlib
import contextvars
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from . import graphic_timing
from .narrative_hedges import _MULTIPLES, _SCALES, _SMALL

LEAD_S = 0.10          # s: a figure starts to show this long before its spoken word
ENTER_S = 0.25         # s: and is fully in this long after it starts (the rule's ceiling is 0.3)
NUMBER_IN_S = 8 / 30    # s: a number card's figure comes in over this and is in on its word
NUMBER_HOLD_S = 2.2    # s: and stands at least this long after it
LATE_S = 1.2           # s: a figure said in the beat's last LATE_S is not shown (the last word's rest)
WORD_SAID_BY = 1.0     # s: a spelled number's words are one number while each follows the last within this
# s: a Reel's locator map is never on screen before this (operator, 28 Dec 2026; production had it at 3 to 5 s, on
# the beat after the hook, in 10 of 11 runs). A beat that starts later may show a place the narration named before it.
MAP_EARLIEST_S = 10.0
# The beat that names the place is the map's while it starts in this share of the Reel; later than that (production:
# "California is not an island" at 34.6 s of 49.5) the first line from MAP_EARLIEST_S on that follows the naming has it.
MAP_NAMED_BY = 0.5
MAP_EARLY = f"its beat starts before {MAP_EARLIEST_S:g} s"
MAP_ELSEWHERE = "its beat names another place"
_ERA_BC = re.compile(r"^b\.?\s?c", re.IGNORECASE)
_ERA = re.compile(r"(?:b\.?\s?c(?:\.?\s?e)?|a\.?\s?d|c\.?\s?e)\b", re.IGNORECASE)
_ERA_AD = re.compile(r"^(?:a\.?\s?d|c\.?\s?e)\b", re.IGNORECASE)
_MANY = {"millennium": 1000, "millennia": 1000}
_ORDINAL = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
            "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
            "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20}
_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)(st|nd|rd|th|m|bn|k)?(?![\d])", re.IGNORECASE)
_SUFFIX = {"m": 1e6, "bn": 1e9, "k": 1e3}


@dataclass(frozen=True)
class Said:
    """One number of a text: its value ("17th": an ordinal, told apart), when it starts to be said and, for a year,
    its era ("BC", "AD" or ""), and the few words said straight after it ("144 | feet across at")."""
    value: float
    at: float
    ordinal: bool = False
    era: str = ""
    then: tuple[str, ...] = ()


@dataclass(frozen=True)
class Beat:
    """A graphic's time on screen: its seconds, its words as (word, start) on its own clock, the few words said after
    its cut (an era or a unit: "400 | BCE"), the words of its sentence said before it began and, for a beat that starts
    at or after MAP_EARLIEST_S alone, the narration before it: a map may show there a place that was named earlier."""
    seconds: float
    words: tuple[tuple[str, float], ...] = ()
    after: tuple[str, ...] = ()
    before: tuple[str, ...] = ()
    earlier: str = ""

    @classmethod
    def of(cls, beat: Mapping[str, Any]) -> Beat | None:
        """The beat of a scene plan (segment_beats' "words"), or None where it carries no word times."""
        said = beat.get("words")
        if not said:
            return None
        start = float(beat["start"])
        return cls(float(beat["end"]) - start, tuple((str(w), float(t) - start) for w, t in said),
                   tuple(beat.get("after") or ()), tuple(beat.get("before") or ()), str(beat.get("earlier") or ""))

    @classmethod
    def cut(cls, words: Sequence[Mapping[str, Any]], start: float, seconds: float, carried: bool = False) -> Beat:
        """The beat of `seconds` from `start` of a narration's words (words.json); `carried`: with the narration
        before it (a map's beat that starts at or after MAP_EARLIEST_S)."""
        end = start + seconds
        inside = [w for w in words if start - 1e-3 <= float(w["start"]) < end - 1e-3]
        spoken = [str(w["word"]) for w in words]
        first = sum(float(w["start"]) < start - 1e-3 for w in words)
        return cls(float(seconds), tuple((str(w["word"]), float(w["start"]) - start) for w in inside),
                   tuple(spoken[first + len(inside):][:AFTER_WORDS]), sentence_before(spoken, first),
                   " ".join(spoken[:first]) if carried else "")


AFTER_WORDS = 4


def sentence_before(words: Sequence[str], first: int) -> tuple[str, ...]:
    """The words of word `first`'s sentence said before it."""
    j = first
    while j > 0 and words[j - 1].rstrip("\"')\u201d")[-1:] not in (".", "!", "?"):
        j -= 1
    return tuple(words[j:first])


def _pieces(words: Sequence[tuple[str, float]]) -> list[tuple[str, float]]:
    """The words with a hyphen, dash or slash between them split ("144-foot", "94–104M"), punctuation off."""
    out = []
    for word, at in words:
        for part in re.split(r"[-‐-―/]", word):
            part = part.strip(" \t\n\"'‘’“”()[]?!;:~±≈+")
            part = re.sub(r"^(?:US|C|A)?([$£€¥])(?=\d)", "", part)
            if part.rstrip("."):
                out.append((part, at))
    return out


_YEAR = r"(?:[1-9]\d{0,3}|[1-9],\d{3})"
_YEAR_RANGE = re.compile(
    rf"(?<![^\s('“‘\"]){_YEAR}(?:\s+to\s+|\s*[-‐-―]\s*){_YEAR}\s+({_ERA.pattern})", re.IGNORECASE)


def _range_eras(words: Sequence[tuple[str, float]], after: Sequence[str]) -> dict[int, str]:
    """An explicit trailing era also dates the first year of a range. Check the original punctuation
    before _pieces removes it, so a slash or sentence break never acts as a dash."""
    text = " ".join([*(w for w, _ in words), *after])
    eras = {}
    for match in _YEAR_RANGE.finditer(text):
        prefix = text[:match.start()]
        # "AD 1479" is explicitly dated. In "1800 CE. 1479–1458 BCE", CE belongs
        # to the preceding sentence, so only the new range supplies its era.
        pieces = _pieces([(w, 0.0) for w in prefix.split()])
        prior = " ".join(t.rstrip(".,") for t, _ in pieces[-3:])
        ended = re.search(rf"\b{_YEAR}\s+{_ERA.pattern}\.?[.!?][\s()'\"“”‘’]*$", prefix, re.IGNORECASE)
        if not ended and re.search(rf"\b{_ERA.pattern}$", prior, re.IGNORECASE):
            continue
        eras[len(pieces)] = "BC" if _ERA_BC.match(match[1]) else "AD"
    return eras


def _counted(toks: Sequence[tuple[str, float]], i: int, j: int, before: str) -> bool:
    """Exclude counts from bare years. Explicit eras take precedence at the caller.
    'In 1986 workers dug' dates a clause. 'They found 1986 coins' counts objects."""
    from .figures import COUNT_UNITS

    raw = toks[i][0].rstrip(".,")
    if raw[:1].isdigit() and not raw.isdigit():  # 1,754 coins, 1754ft, 1754.5
        return True
    if j >= len(toks) or toks[j - 1][0].endswith((".", ",")):
        return False
    first = toks[j][0].lower()
    noun = first.rstrip(".,")
    if measured(noun) or noun in {"m", "ft", "cm", "km", "kg", "mi", "%"}:
        return True
    if noun in COUNT_UNITS and noun not in {"people", "persons"}:
        return True
    # Date introductions can extend over a pair, including a single dash-separated token.
    prior_year = before
    if before in {"and", "or"} and i >= 2:
        prior_year = toks[i - 2][0].rstrip(".,")
    if re.fullmatch(r"[1-9]\d{3}", prior_year):
        return False
    if before in {"the", "a", "an"}:  # the 1754 census, a 2023 soil study
        return False
    if noun in {"of", "in", "and", "or", "to", "when", "by", "from", "as", "was", "is", "has",
                "this", "its", "his", "they", "it", "the", "a", "an", "he", "she", "with"}:
        return False
    if before in {"in", "since", "by", "after", "before", "during", "until", "to", "from"} and (
            not first.endswith((".", ",")) and j + 1 < len(toks)
            and toks[j + 1][0].lower() not in {"of", "in", "on", "at", "from", "per", "to"}):
        return False
    # A count can have several modifiers ("1754 ancient gold coins"). Stop at a clause boundary.
    for word, _ in toks[j:j + 3]:
        plain = word.lower().rstrip(".,")
        if plain in {"in", "on", "at", "with", "when", "and", "or", "was", "is", "has", "the", "a", "an"}:
            break
        if plain in _PEOPLE | {"children", "men", "women", "teeth"} or re.fullmatch(r"[a-z]{3,}s[.,]?", word):
            return True
        if word.endswith((".", ",")):
            break
    return False


def numbers(words: Sequence[tuple[str, float]], after: Sequence[str] = (), *,
            years_only: bool = False, prior: str = "") -> list[Said]:
    """Every number the words say, in order: in digits ("2,670", "144-foot", "10 million", "17th") or spelled ("two
    thousand", "seventy-three"), a year with its era. A lone "one" is no number ("by one estimate")."""
    shared = _range_eras(words, after)
    toks = _pieces(words)
    n = len(toks)
    toks += [(p, math.inf) for p, _ in _pieces([(w, 0.0) for w in after])]
    out: list[Said] = []

    def era(j: int) -> str:
        nxt = " ".join(t for t, _ in toks[j:j + 2])
        return "BC" if _ERA_BC.match(nxt) else "AD" if _ERA_AD.match(nxt) else ""

    def then(j: int) -> tuple[str, ...]:
        return ("percent",) * ("%" in toks[j - 1][0]) + tuple(t for t, _ in toks[j:j + AFTER_WORDS])
    i = 0
    while i < n:
        word, at = toks[i]
        low = word.lower().rstrip(".,")
        before = (toks[i - 1][0] if i else prior).lower().rstrip(".,")
        m = _NUMBER.fullmatch(low) or _NUMBER.match(low)
        if m and m.start() == 0:
            value, suffix = float(m.group(1).replace(",", "")), (m.group(2) or "").lower()
            j = i + 1
            while j < n and toks[j][0].lower().strip(".,") in _SCALES:
                value *= _SCALES[toks[j][0].lower().strip(".,")]
                j += 1
            value *= _SUFFIX.get(suffix, 1.0)
            e = era(j) or shared.get(i) or ("AD" if before in ("ad", "a.d", "ce") else "")
            if not years_only or e or not _counted(toks, i, j, before):
                out.append(Said(value, at, suffix in ("st", "nd", "rd", "th"), e, then(j)))
            i = j
            continue
        if low in _ORDINAL and i + 1 < len(toks) and (low != "second" or _is_century(toks, i)):
            out.append(Said(float(_ORDINAL[low]), at, True, then=then(i + 1)))
            i += 1
            continue
        if low in _SMALL or low in _SCALES:
            total, current, j, last = 0.0, 0.0, i, at
            while j < n:
                w = toks[j][0].lower().rstrip(".,")
                if toks[j][1] - last > WORD_SAID_BY:
                    break
                if w in _SMALL:
                    current += _SMALL[w]
                elif w in _SCALES or w in _MANY:
                    size = _SCALES.get(w) or _MANY[w]
                    current = max(current, 1.0) * size
                    if size >= 1000:
                        total, current = total + current, 0.0
                elif not (w == "and" and j > i and j + 1 < n and toks[j + 1][0].lower().rstrip(".,") in _SMALL
                          and toks[j - 1][0].lower().rstrip(".,") in _SCALES):
                    break
                last, j = toks[j][1], j + 1
            if not (j == i + 1 and low == "one") and (
                    not years_only or era(j) or not _counted(toks, i, j, before)):
                out.append(Said(total + current, at, era=era(j), then=then(j)))
            i = max(j, i + 1)
            continue
        i += 1
    return out


def _is_century(toks: Sequence[tuple[str, float]], i: int) -> bool:
    return any(t.lower().startswith("centur") for t, _ in toks[i + 1:i + 5])


def _vague(text: str) -> set[str]:
    """The quantity words of a text that has no number ("Thousands", "Dozens of")."""
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w in _MULTIPLES}


_UNITS = {"ft": "foot", "feet": "foot", "m": "metre", "meter": "metre", "km": "kilometre", "kilometer": "kilometre",
          "mi": "mile", "lb": "pound", "t": "tonne", "%": "percent", "yr": "year", "yrs": "year", "millennia": "year",
          "millennium": "year", "hr": "hour", "hrs": "hour", "lbs": "pound", "in": "inch",
          "inche": "inch", "mph": "hour", "kg": "kilogram", "sq": "square", "centurie": "century"}
_NO_UNIT = {"about", "est", "estimated", "approx", "approximately", "around", "roughly", "nearly", "almost", "some",
            "over", "under", "up", "to", "and", "between", "from", "more", "less", "than", "at", "least", "most", "ago",
            "by", "one", "estimate", "as", "early", "late", "many", "much", "circa", "c", "bc", "bce", "ad", "ce", "of",
            "the", "a", "an", "in", "perhaps", "probably", "possibly", "single", "per", "cent"}
_PEOPLE = {"people", "person", "individual", "human", "worker", "labourer", "laborer", "soldier", "prisoner", "victim",
           "civilian", "inhabitant", "resident", "body", "bodie", "remain", "burial", "skeleton", "dead"}


def _nouns(text: str) -> set[str]:
    """The words of a text that name what it counts or measures: units in one form, a people word as "people"."""
    from .graphic_match import _stem
    text = re.sub(r"(?<=\d)%", " percent ", text)
    out = set()
    for word in re.findall(r"[a-z%]+", _pieces_text(text)):
        plain = _UNITS.get(word) or _UNITS.get(_stem(word)) or _stem(word)
        if word not in _NO_UNIT and word not in _SCALES and word not in _SMALL and word not in _MULTIPLES:
            out.add("people" if plain in _PEOPLE else plain)
    return out


def measured(word: str) -> bool:
    """Whether a word is a unit of measure ("meters", "feet,")."""
    from .graphic_match import _stem
    low = re.sub(r"[^a-z%]", "", word.lower())
    return len(low) > 1 and low != "in" and bool({low, _stem(low)} & (_UNITS.keys() | set(_UNITS.values())))


def _pieces_text(text: str) -> str:
    from .unesco import _fold
    return re.sub(r"\d[\d,.]*(?:st|nd|rd|th|bn|k)?\b", " ", str(_fold(text)).lower())


_SIDES = ({"external", "outer", "exterior", "outside"}, {"internal", "inner", "interior", "inside"})


def _same_side(label: str, beat: Beat) -> bool:
    """Whether a card about an outer or an inner measure stands on a line that speaks of that side: an outside diameter
    has no place on a line about a whisper crossing the dome."""
    said = {re.sub(r"[^a-z]", "", w.lower()) for w in [*beat.before, *(w for w, _t in beat.words), *beat.after]}
    return all(side & said for side in _SIDES if side & set(re.findall(r"[a-z]+", label.lower())))


_DIMENSIONS = {"depth": "depth", "deep": "depth", "height": "height", "tall": "height", "high": "height",
               "length": "length", "long": "length", "width": "width", "wide": "width", "breadth": "width",
               "diameter": "diameter", "across": "diameter"}
_ADJECTIVES = {"deep", "tall", "high", "long", "wide", "across"}


def _same_dimension(label: str, beat: Beat) -> bool:
    """Whether a card that names a dimension stands on a line that names none or the same: "180 ft, Depth of the shaft"
    is no fact of "a wall 180 feet long". An adjective counts straight after a number alone ("as long as")."""
    own = {_DIMENSIONS[w] for w in re.findall(r"[a-z]+", label.lower()) if w in _DIMENSIONS}
    if not own:
        return True
    plain = [re.sub(r"[^a-z]", "", w.lower()) for w in [*beat.before, *(w for w, _t in beat.words)]]
    said = {_DIMENSIONS[w] for w in plain if w in _DIMENSIONS and w not in _ADJECTIVES}
    for number in numbers(beat.words, beat.after):
        then = [re.sub(r"[^a-z]", "", t.lower()) for t in number.then[:3]]
        said |= {_DIMENSIONS[w] for w in then if w in _ADJECTIVES}
    return not said or bool(own & said)


def said_at(text: str, beat: Beat, label: str | None = None) -> float | None:
    """When the beat first says the quantity `text` shows (a card's value): every number of it said in the beat, in
    any form, a bracketed conversion apart; a quantity in words ("Thousands") by the same word. None: not said.

    A number alone is no fact ("180 ft" is not "180 rooms"): with the card's `label` the mention taken is the one its
    own unit follows, or, for a value without a unit, the one nearest a telling word of the label in its sentence."""
    text = re.sub(r"\([^)]*\)", " ", text)
    if label is not None and not (_same_side(label, beat) and _same_dimension(label, beat)):
        return None
    shown = numbers([(w, 0.0) for w in text.split()])
    said = numbers(beat.words, beat.after)
    unit = _nouns(text) if label is not None else set()
    about = _nouns(label or "") - {w for w in ("estimated", "total", "number")}
    near = [(at, w) for word, at in [*((w, -0.4 * k) for k, w in enumerate(reversed(beat.before), 1)), *beat.words,
                                     *((w, beat.seconds) for w in beat.after)] for w in _nouns(word)]
    told = [at for at, w in near if w in about]

    def its_own(mentions: Sequence[Said], at: float) -> float | None:
        """How far the mention stands from what the card counts; None where it counts something else."""
        if label is None:
            return 0.0
        if unit:
            return 0.0 if any(unit & _nouns(" ".join(m.then)) for m in mentions) else None
        return min((abs(t - at) for t in told), default=None)
    if not shown:
        vague = _vague(text)
        got = [(far, at) for w, at in beat.words if vague and vague & _vague(w)
               and (far := its_own((), at)) is not None]
        return min(got)[1] if got else None

    def same(s: Said, want: Said) -> bool:
        return (s.ordinal == want.ordinal and not (s.era and want.era and s.era != want.era)
                and math.isclose(s.value, want.value, rel_tol=1e-9))
    ways = []
    for k, first in enumerate(said):
        if not same(first, shown[0]):
            continue
        rest = [next((s for s in said[k + 1:] if same(s, want)), None) for want in shown[1:]]
        mentions = [first, *(s for s in rest if s is not None)]
        far = its_own(mentions, first.at)
        if len(mentions) == len(shown) and far is not None:
            ways.append((far, first.at))
    return min(ways)[1] if ways else None


def year_said_at(year: int, beat: Beat) -> float | None:
    """When the beat says the year: its number, with BC said for a year before Christ, never a plain quantity of the
    same size for an early year ("73 days" is no AD 73). None: not said."""
    prior = beat.before[-1] if beat.before else ""
    for s in numbers(beat.words, beat.after, years_only=True, prior=prior):
        if s.ordinal or not math.isclose(s.value, abs(year)):
            continue
        if (year < 0) != (s.era == "BC"):
            continue
        if 0 < year < 1000 and s.era != "AD":
            continue
        return s.at
    return None


def _name_words(text: str) -> list[tuple[str, str]]:
    """(as written, folded) for each word, its punctuation and a possessive off."""
    from .unesco import _fold as fold
    out = []
    for word in re.split(r"[\s,;/()]+", text):
        plain = re.sub(r"['\u2019]s$", "", word.strip(".:!?\"'\u2018\u2019\u201c\u201d-\u2013\u2014"))
        if plain:
            out.append((plain, re.sub(r"[^a-z0-9]", "", fold(plain))))
    return out


def _same_name(a: str, b: str) -> bool:
    """The same name in another spelling: equal, or one letter more, less or other in a name of five or more (Odessa,
    Odesa); never an adjective of it (America, American) nor a plural."""
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or (a[0], a[-1]) != (b[0], b[-1]) or abs(len(a) - len(b)) > 1:
        return False
    k = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))
    return a[k + 1:] == b[k + 1:] or a[k + 1:] == b[k:] or a[k:] == b[k + 1:]


_PLACED = frozenset("in at near within across inside beneath under from to into outside around on onto through over "
                    "above below beyond toward towards between".split())
_AFTER = frozenset("is was were are has had have lies lay stands stood sits rises rose and or but with by for as at in "
                   "on to from of the a an that which who where when while until before after during near under over "
                   "began became remains remained fell itself today now endured "
                   "holds held covers covered marks grew saw lost kept drew still once also".split())


def _stands_as_place(text: str, heard: Sequence[tuple[str, str]], j: int, n: int) -> bool:
    """Whether words j to j + n of the text name a place, not a thing called after it ("historical Damascus
    steel"): they end a phrase, or a verb or a small word follows, or a word of place comes before them."""
    follows = heard[j + n][0] if j + n < len(heard) else ""
    if not follows or follows[:1].isupper() or follows[:1].isdigit() or follows.lower() in _AFTER:
        return True
    raw = [w for w in re.split(r"[\s/()]+", text) if re.search(r"\w", w)]
    if len(raw) == len(heard):
        if re.search(r"[,;:.!?]$|['\u2019]s$", raw[j + n - 1]):
            return True
    before = [w[1] for w in heard[max(0, j - 2):j] if w[1] not in ("the", "a", "an")]
    return bool(before) and before[-1] in _PLACED or re.search(r"(?:ing|ed)$", follows) is not None


def name_said(name: str, text: str, before: str = "", after: str = "") -> str | None:
    """The place's `name` where the text says it, or a telling part of it ("Damascus" of "Damascus Old City", never
    "underground city" alone): always the whole name, in the text's own spelling where it says all of it. The words said
    straight `before` the text and `after` it complete a name the cut falls in ("Machu | Picchu"); one of the name's
    words is the text's own. None: not said."""
    got = _name_heard(name, text, before, after)
    return got[0] if got else None


def _name_heard(name: str, text: str, before: str = "", after: str = "") -> tuple[str, int, int] | None:
    """name_said, and which words of all the text (`before` and `after` with it) say it: (name, the first, how many)."""
    from .unesco import GENERIC_WORDS
    own = _name_words(name)
    first, last = len(_name_words(before)), len(_name_words(before)) + len(_name_words(text))
    text = " ".join(filter(None, (before, text, after)))
    heard = _name_words(text)
    article = 1 if own and own[0][1] in ("the", "a") else 0
    best: tuple[int, int, int] | None = None            # (words, first in the name, first in the text)
    for i in range(article, len(own)):
        for j in range(min(last, len(heard))):
            n = 0
            while i + n < len(own) and j + n < len(heard) and _same_name(own[i + n][1], heard[j + n][1]):
                n += 1
            run = list(zip(own[i:i + n], heard[j:j + n], strict=True))
            telling = any(yours[0][:1].isupper() and w[1] not in GENERIC_WORDS
                          and (len(w[1]) > 3 or n == len(own) - article) for w, yours in run)
            whole = n > 1 and n == len(own) - article        # "Machu Picchu walls": no thing is called after both words
            if n and j + n > first and telling and (best is None or n > best[0]) \
                    and (whole or _stands_as_place(text, heard, j, n)):
                best = (n, i, j)
    if best is None:
        return None
    n, i, j = best
    said = [mine if mine_f == yours_f else yours for (mine, mine_f), (yours, yours_f)
            in zip(own[i:i + n], heard[j:j + n], strict=True)]
    if n < len(own) - article or all(x == y[0] for x, y in zip(said, own[i:i + n], strict=True)):
        return name, j, n
    return " ".join([w for w, _f in own[:article]] + said), j, n


def place_said(place: Mapping[str, Any], text: str, before: str = "", after: str = "",
               levels: Sequence[str] = ("site", "city", "region", "country")) -> dict[str, str] | None:
    """What of the topic's place the text names (name_said, across its cuts): {"name", "level": "site", "city", "region"
    or "country"}, the narrowest it says, its name whole. None: none of it; a map would then show a place nobody
    spoke of."""
    got = _place_heard(place, text, before, after, levels)
    return got[0] if got else None


def _place_heard(place: Mapping[str, Any], text: str, before: str, after: str, levels: Sequence[str]
                 ) -> tuple[dict[str, str], int, int] | None:
    """place_said, and which words say it (_name_heard)."""
    from .geo import ALIASES
    for level in levels:
        whole = str(place.get("label" if level == "site" else level) or "")
        for part in [whole] if level == "site" else re.split(r"\s*[/,]\s*", whole):
            low = part.strip().lower()
            forms = {part, ALIASES.get(low, ""), *(k for k, v in ALIASES.items() if v in (low, ALIASES.get(low)))}
            for form in sorted(filter(str.strip, forms), key=lambda f: f != part):
                got = _name_heard(form, text, before, after)
                if got:
                    return {"name": got[0] if form is part else part, "level": level}, *got[1:]
    return None


_DIRECTIONS = {"north", "south", "east", "west", "northern", "southern", "eastern", "western", "central", "upper",
               "lower", "mainland", "inland", "rural", "modern", "ancient", "present", "day", "presentday", "today",
               "todays", "what", "now", "is", "the", "a", "an", "in", "southeastern", "northeastern", "southwestern",
               "northwestern", "southeast", "northeast", "southwest", "northwest"}
_LINKS = {"in", "of", "at", "near", "outside", "inside", "across", "within", "around", "on", "beneath", "under"}
_GOALS = {"to", "toward", "towards", "into", "onto", "for", "from"}         # something goes there, or came from there
_CONTINENTS = {"america", "americas", "mesoamerica", "asia", "africa", "europe", "eurasia"}
_NO_PLACE = {"today", "now", "later", "still", "then", "here", "once", "instead", "yet", "january", "february",
             "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
             "spring", "summer", "autumn", "winter", "monday", "tuesday", "wednesday", "thursday", "friday",
             "saturday", "sunday", "ad", "bc", "bce", "ce", "i", "and", "but"}
_NO_NAME = {"of", "de", "da", "di", "del", "des", "du", "la", "le", "les", "el", "al", "san", "santa", "st", "saint",
            "new", "mount"}                                     # a word in many places' names tells none of them apart
_KINDS = {"mine", "mines", "temple", "temples", "palace", "tomb", "tombs", "church", "cathedral", "monastery", "castle",
          "fortress", "pyramid", "pyramids", "caves", "quarry", "quarries", "catacombs", "library", "museum", "obelisk",
          "statue", "statues", "monument", "ruins", "shipwreck", "wreck", "lighthouse", "mausoleum", "stones"}


def _marked(text: str) -> list[tuple[str, str, str, bool]]:
    """The text's words as (as written, folded, the mark after it, whether it is a sentence's first)."""
    said: list[tuple[str, str, str, bool]] = []
    for raw in re.split(r"[\s/()]+", text):
        words, mark = _name_words(raw), re.search(r"[,;:.!?\u2014\u2013]+[\"'\u2019\u201d]*$", raw)
        opens = not said or said[-1][2][:1] in (".", "!", "?")
        said += [(w, f, mark.group() if mark and k == len(words) - 1 else "", opens and k == 0)
                 for k, (w, f) in enumerate(words)]
    return said


def _own_names(place: Mapping[str, Any]) -> tuple[list[str], set[str]]:
    """(the topic's own names: its place, town, region, country and that country's other names; their words, folded,
    with the continents': no place of another's)."""
    from .geo import ALIASES
    names = [str(place.get(key) or "") for key in ("label", "city", "region", "country")]
    state = names[-1].strip().lower()
    names += [ALIASES.get(state, ""), *(k for k, v in ALIASES.items() if v in (state, ALIASES.get(state)))]
    return names, {f for name in names for _w, f in _name_words(name)} - _DIRECTIONS - _NO_NAME | _CONTINENTS


def _proper(said: Sequence[tuple[str, str, str, bool]], k: int) -> bool:
    """Whether word k is a name: capitalised, not a sentence's first word, no word of time or direction."""
    return (0 <= k < len(said) and said[k][0][:1].isupper() and said[k][1] not in _NO_PLACE | _DIRECTIONS
            and not said[k][3])


_WHERE = (_LINKS | _GOALS | {"through", "beyond"}) - {"of", "on", "under", "beneath"}


def names_another(place: Mapping[str, Any], text: str, before: str = "", *,
                  named: tuple[int, int] | None = None) -> bool:
    """Whether the text names a place that is not the topic's: a name after a word of place or of a way there that
    ends its phrase, with no word of ours in it ("shipped down the river to Karnak and Luxor", "discerned at the
    Moon,"). Never a name something else is called after ("from Napoleon Bonaparte's troops", "in Roman times").
    `before`: its sentence before the cut, for a name the cut falls in or after its small word ("to | Karnak"); a
    name said wholly there is the beat before's. The map is the topic's own: such a line keeps its photograph,
    whatever the narration before it named. 'named' gives the span of our place in the sentence, if said on this
    beat. Allow its immediate surroundings ("Machu Picchu in the Andes"), never a second statement about another
    place ("Machu Picchu had a twin in Paris")."""
    from .unesco import GENERIC_WORDS

    lead = len(_marked(before))
    sentence = " ".join(filter(None, (before, text)))
    said, (names, ours) = _marked(sentence), _own_names(place)
    ours -= GENERIC_WORDS
    # An explicit destination can also be the subject ("Karnak was their destination").
    destination = re.match(r"([A-Z][\w'-]*(?:\s+[A-Z][\w'-]*)*)\s+(?:is|was) (?:the|their|its) destination\b", text)
    if destination and not ours.intersection(f for _, f in _name_words(destination[1])):
        return True
    for at, (raw, word, mark, first) in enumerate(said):
        # A town and country can stand alone at the start of a sentence ("Rome, Italy, ...").
        if (first and at >= lead and raw[:1].isupper() and word not in ours | _NO_PLACE | _DIRECTIONS
                and mark.startswith(",") and _proper(said, at + 1) and said[at + 1][1] not in ours
                and said[at + 1][2].startswith(",")):
            return True
        if mark or word not in _WHERE:
            continue
        if named and at == named[1] and word in _LINKS and not said[at - 1][2]:
            continue
        k = at + 1
        while k < len(said) and said[k][1] in _DIRECTIONS and not said[k][2]:
            k += 1
        if (k + 2 < len(said) and said[k][1] in {"city", "town", "port", "island", "village", "country"}
                and said[k + 1][1] == "of"):
            k += 2
        elif word == "for" and not any(w in {"left", "bound", "sailed", "headed", "departed", "set", "destined"}
                                       for _, w, _, _ in said[max(0, at - 5):at]):
            continue                                       # "meant for the Temple of Jupiter"
        run = []
        while _proper(said, k):
            run.append(said[k][1])
            k += 1
            if said[k - 1][2]:
                break
        # A lowercase connector can end the capitalized run inside a name we already matched in full
        # ("Great Wall | of China", "Valley | of the Kings"). Only exempt words inside that very match.
        if named and named[0] <= k - len(run) < k <= named[1]:
            continue
        if not run or k <= lead or ours & set(run) or any(run == [f for _, f in _name_words(n)] for n in names):
            continue
        if (named and word in _LINKS and k < named[0] and not said[k - 1][2]
                and all(f in _DIRECTIONS and not m for _, f, m, _ in said[k:named[0]])):
            continue                                       # "Near Krakow in southern Poland"
        if k < len(said) and not said[k - 1][2] and said[k][1] not in _AFTER:
            if said[k][1] in {"times", "days", "era", "period", "antiquity"}:
                continue
            if re.search(rf"\b{re.escape(said[k - 1][0])}['’]s\s+{re.escape(said[k][0])}\b", sentence):
                continue                                   # "from Napoleon Bonaparte's troops"
        return True
    return False


def _speaks_of_another(place: Mapping[str, Any], text: str, first: int, count: int, level: str) -> bool:
    """Whether the words `first` to `first` + `count` of the text name the topic's town, region or country as another
    place's: "near Phnom Penh, Cambodia" and "born in Frankfurt, Germany" (a place not ours straight before it),
    "between Greece and Turkey" (two joined), "deliver water to Rome" (something's way there); or the topic's own name
    as another's, "the Pantheon in Paris" (never a whole name of two words or more: there is one Machu Picchu). In doubt
    it does: the beat keeps its photograph."""
    said, names, ours = _marked(text), *_own_names(place)
    last = first + count - 1

    def proper(k: int) -> bool:
        return _proper(said, k)

    def another(k: int, step: int) -> bool:
        """Whether the run of names from word `k` on (`step` -1: back from it) is no name of ours."""
        run = []
        while proper(k):
            run.append(said[k][1])
            if step > 0 and said[k][2] or step < 0 and k > 0 and said[k - 1][2]:
                break
            k += step
        return bool(run) and not ours & set(run)

    if level == "site":           # its own name: another's only where it is said to stand in a place that is not ours
        k, own = last + 1, [f for _w, f in _name_words(names[0]) if f not in ("the", "a")]
        if count > 1 and count == len(own):
            return False
        if said[last][2] or k >= len(said) or said[k][1] != "in":
            return False
        k += 1
        while k < len(said) and said[k][1] in _DIRECTIONS and not said[k - 1][2]:
            k += 1
        end = k
        while proper(end + 1) and not said[end][2]:
            end += 1
        stands = end + 1 >= len(said) or bool(said[end][2]) or said[end + 1][1] in _AFTER
        return stands and another(k, 1)
    k = first - 1
    if k >= 0 and said[k][2][:1] in (".", "!", "?"):
        return False
    begin = next((j for j in range(first, -1, -1) if said[j][3]), 0)
    if level in ("region", "country") and place_said(place, " ".join(w + m for w, _f, m, _o in said[begin:first]),
                                                     levels=("site", "city")):
        return False                # "in Tongeren within South East Flanders, Belgium": our own town leads to it
    goes_on = [f for _w, f, _m, _o in said[last + 1:last + 5]]
    if (said[begin][1] in ("near", "in", "outside") and said[last][2] and goes_on[:1] == ["the"]
            and _KINDS & set(goes_on)):
        return False                # "Near Krakow in southern Poland, the mine's rock salt": it goes on about our own
    if k >= 0 and not said[k][2] and said[k][0] == "New" or another(k, -1):
        return True               # "New Mexico", "Frankfurt, Germany"
    while k >= 0 and said[k][1] in _DIRECTIONS - {"in"} and not said[k][2]:
        k -= 1
    if k < 0 or said[k][2][:1] in (".", "!", "?"):
        return False
    if said[k][1] in _GOALS and not (k and said[k - 1][1] in ("close", "next")):
        return True
    if said[k][1] in ("and", "or", "versus") and another(k - 1, -1) or (
            last + 2 < len(said) and not said[last][2] and said[last + 1][1] in ("and", "or", "versus")
            and another(last + 2, 1)):
        return True
    return said[k][1] in _LINKS and another(k - 1, -1) or bool(said[k][2]) and k > 0 and another(k, -1)


MAP_MOVE_S = (0.9, 1.8)     # s: the map's flight in from the continent, on the shortest beat and on the longest


@dataclass(frozen=True)
class MapClock:
    """When the map does what (s on its beat): the view has landed at `settle`; the pin meets the ground a little
    before, as the last of the move runs out, and the name comes in with it."""
    settle: float

    @property
    def pin(self) -> float:
        return 0.86 * self.settle

    @property
    def name(self) -> tuple[float, float]:
        return self.pin, self.pin + 0.22

    @property
    def line(self) -> tuple[float, float]:
        return self.pin + 0.08, self.pin + 0.30

    @property
    def around(self) -> tuple[float, float]:
        """The seas' and the neighbours' names, after what the beat says."""
        return self.settle + 0.15, self.settle + 0.55

    def reading(self, name: str, line: str) -> dict[str, Any]:
        """The timing record of its words."""
        return graphic_timing.record("map", [graphic_timing.item("place", name, *self.name),
                                             graphic_timing.item("region", line, *self.line)])


def map_clock(seconds: float) -> MapClock:
    """The map's clock on a beat of `seconds`: a second's flight on three seconds, 1.7 on five and a half."""
    return MapClock(min(MAP_MOVE_S[1], max(MAP_MOVE_S[0], 1.0 + 0.28 * (seconds - 3.0))))


def map_early(start: float) -> bool:
    """Whether a Reel's beat that starts at `start` is too early for the map: its first frame, on the composer's frame
    grid, would be on screen before MAP_EARLIEST_S."""
    return float(start) < MAP_EARLIEST_S - 1e-3


def map_plan(place: Mapping[str, Any], beat: Beat) -> Plan:
    """The map on a beat that names its place, or a part of it (the country it stands in), or that follows the narration
    which named it (beat.earlier, from MAP_EARLIEST_S on): it points at the topic's own
    place and names it, whatever part of it the cut left in the beat. Where the beat has no time to read all of it even
    after the shortest flight: its name over its country, its name alone, the part of its own name the voice says
    ("Ellora Caves"), its city where that is said; else the photograph. Never a region's name or a country's on a
    site's pin, and no map where the line speaks of another place there (_speaks_of_another), nor on a beat that only
    follows the naming where its own line names another place (names_another: this line is about Karnak)."""
    from .geo import place_kind
    text, before, after = " ".join(w for w, _t in beat.words), " ".join(beat.before), " ".join(beat.after)
    levels = ("site", "city", "region", "country")
    lines = [(text, before, after), *([(beat.earlier, "", "")] if beat.earlier else [])]
    heard = next(((got, line) for line in lines if (got := _place_heard(place, *line, levels))), None)
    if heard is None:
        return Plan(beat, why="its beat does not name the place")
    (said, first, count), line_ = heard
    sentence = " ".join(filter(None, (line_[1], line_[0], line_[2])))
    level = _level_heard(place, sentence, first, count, said["level"])
    named = (first, first + count) if line_ is lines[0] else None
    if _speaks_of_another(place, sentence, first, count, level) or names_another(place, text, before, named=named):
        return Plan(beat, why=MAP_ELSEWHERE)
    kind = place_kind(place)
    if kind == "unknown" or not str(place.get("label") or "").strip():
        ways = [said]
    else:
        site = said if said["level"] == "site" else {"name": str(place["label"]), "level": "site"}
        ways = [site]
        if kind == "point":                # (a region's pin says "Approximate location": that line is never left out)
            parts = [part.strip() for part in re.split(r"[,/]", str(place["label"]))]
            own = [{"name": part, "level": "site"} for part in parts if len(parts) > 1 and name_said(part, sentence)]
            city = place_said(place, sentence, levels=("city",))
            if city and str(place.get("city")) != str(place.get("region")):   # (recorded as both: which, nobody knows)
                own.append(city)
            ways = [{**way, **line} for way in (site, *own) for line in ({}, {"line": "country"}, {"line": "none"})]
    plans = []
    for way in ways:
        clock = map_clock(beat.seconds)
        while True:
            got = _judged(beat, None, (), clock.reading(way["name"], map_line(place, way)))
            plans.append(replace(got, place=way, clock=clock) if got.holds else got)
            if got.holds or clock.settle <= MAP_MOVE_S[0]:
                break
            clock = MapClock(max(MAP_MOVE_S[0], clock.settle - 0.1))
    return next((p for p in plans if p.holds), plans[0])


def _level_heard(place: Mapping[str, Any], text: str, first: int, count: int, level: str) -> str:
    """The level of what is really said: "Aswan" of "Aswan Granite Quarries" is the town's name alone."""
    heard = [f for _w, f in _name_words(text)[first:first + count]]
    town, whole = ([f for _w, f in _name_words(str(place.get(key) or ""))] for key in ("city", "label"))

    def within(words: Sequence[str]) -> bool:
        return all(any(_same_name(word, other) for other in town) for word in words)
    return "city" if level == "site" and within(heard) and not within(whole) else level


def map_line(place: Mapping[str, Any], said: Mapping[str, str]) -> str:
    """The line under the map's name as the card words it (map_card.place_lines), before the ground has its say."""
    from . import geo, map_card
    if said["level"] == "country":
        return ""
    country = str(place.get("country") or "")
    home = {"display": country, "full_name": country, "names": {geo.fold(country).casefold()}, "short_names": []}
    return map_card.said_line(map_card.place_lines(map_card.as_said(place, said), home, False)[1], said)


@dataclass(frozen=True)
class Plan:
    """What a graphic shows on its beat: `items` the indices of its cards or events shown (None: all of it), `starts`
    when each comes in (s on the beat's clock; empty: names lead, its own design), or `why` the beat cannot carry it."""
    beat: Beat
    items: tuple[int, ...] | None = None
    starts: tuple[float, ...] = ()
    why: str = ""
    brief: bool = False    # a span whose dates' labels the beat has no time to read: the dates and the interval alone
    place: Mapping[str, str] | None = None     # a map's words: {"name", "level"[, "line"]} (map_plan)
    clock: MapClock | None = None              # and when it moves and names it
    early: float = 0.0     # s: how much earlier its beat must begin for its figure to be in on its word
    shift: float = 0.0     # s: how far a scale's or a section's design clock is moved, so its figure meets its word

    @property
    def holds(self) -> bool:
        return not self.why


def _start(at: float) -> float:
    return max(0.0, at - LEAD_S)


def _reading(rows: Sequence[tuple[str, float]]) -> dict[str, Any]:
    return graphic_timing.record("plan", [graphic_timing.item("", text, start, start + ENTER_S)
                                          for text, start in rows])


def _judged(beat: Beat, items: tuple[int, ...] | None, starts: tuple[float, ...], rec: Mapping[str, Any],
            shift: float = 0.0) -> Plan:
    """The plan of figures cued at `starts` whose words are `rec`'s (graphic_timing.record): it holds, or why not."""
    if starts and max(starts) > beat.seconds - LATE_S - LEAD_S + 1e-6:
        return Plan(beat, why=f"its figure is said {max(starts) + LEAD_S:.2f} s into a {beat.seconds:.2f} s beat, "
                              f"inside its last {LATE_S:g} s")
    need = graphic_timing.reading_end(rec)
    if need > beat.seconds + graphic_timing.FRAME_TOLERANCE_S:
        return Plan(beat, why=f"its words are read by {need:.2f} s, after the {beat.seconds:.2f} s beat")
    return Plan(beat, items, starts, shift=shift)


def plan(kind: str, spec: Any, beat: Beat, drawn: Mapping[str, Any] | None = None) -> Plan:
    """What the graphic of `kind` ("numbers", "timeline", "scale", "cross-section", "route", "map"), drawn from `spec`
    (its payload field; a map's place), shows on `beat`. `drawn`: its designed clip's timing record, whose words a
    scale or a section is read by (a number card's and a timeline's are their spec's own)."""
    if kind == "numbers":
        cued = sorted((at, k) for k, c in enumerate(spec or ())
                      if (at := said_at(str(c.get("value") or ""), beat, str(c.get("label") or ""))) is not None)
        if not cued:
            return Plan(beat, why="its figure is not said in the beat")
        # one figure a beat: the first said that the beat carries, read as it is drawn, whole (QF-23)
        from .number_card import statement_of
        cards = {k: statement_of(str(spec[k].get("value") or ""), str(spec[k].get("label") or "")) for _at, k in cued}
        plans = [replace(_judged(beat, (k,), (max(0.0, at - NUMBER_IN_S),),
                                 _reading([(f"{st.text} {st.line}", max(0.0, at - NUMBER_IN_S))])),
                         early=max(0.0, NUMBER_IN_S - at)) if at <= beat.seconds - NUMBER_HOLD_S else
                 Plan(beat, why=f"its figure is said {at:.2f} s into a {beat.seconds:.2f} s beat: too late to stand "
                                f"{NUMBER_HOLD_S:g} s")
                 for at, k in cued for st in (cards[k],)]
        return next((p for p in plans if p.holds), plans[0])
    if kind == "timeline":
        first_event = {}
        for k, event in enumerate(spec or ()):
            first_event.setdefault(int(event["year"]), k)
        cued = [(at, k) for year, k in first_event.items() if (at := year_said_at(year, beat)) is not None]
        if len(cued) < 2:
            return Plan(beat, why="its beat does not say two of its dates")
        if cued != sorted(cued):      # said out of their order: a line that builds the other way reads wrong
            return Plan(beat, why="its dates are not said in their order")
        cued = cued[:2]                        # one bar between two dates, said in one sentence
        between = [w for w, at in beat.words if cued[0][0] <= at < cued[1][0]]
        if any(w.rstrip("\"')\u201d")[-1:] in ".!?" and not _ERA.match(w.strip("(,")) for w in between):
            return Plan(beat, why="its two dates are said in two sentences")
        starts = tuple(_start(at) for at, _ in cued)
        rows = [(f"{abs(int(spec[k]['year']))} BC {spec[k].get('label')}", s)
                for (_, k), s in zip(cued, starts, strict=True)]
        interval = [("ABOUT 1,000 YEARS", starts[1])]
        which = tuple(k for _, k in cued)
        full = _judged(beat, which, starts, _reading(rows + interval))
        if full.holds:
            return full
        bare = [(row.rsplit(" BC ", 1)[0] + " BC", s) for row, s in rows]
        return replace(_judged(beat, which, starts, _reading(bare + interval)), brief=True)
    if kind in ("scale", "cross-section"):
        if not drawn:
            return Plan(beat, why="its designed clip has no record of its words")
        said, unit = numbers(beat.words, beat.after), _nouns(str((spec or {}).get("unit") or "ft"))
        times = []
        for value in _measures(kind, spec):      # in the unit it leads with: "85 metres" is no cue for a drawn 280 FEET
            got = [s.at for s in said if not s.ordinal and s.value in (value, float(round(value)))
                   and unit & _nouns(" ".join(s.then))]
            if not got:
                return Plan(beat, why="a figure it draws is not said in the beat")
            times.append(min(got))
        if not times:
            return Plan(beat, why="it states no figure")
        start = _start(min(times))
        shift = start - figure_at(drawn)
        return _judged(beat, None, (start,), shifted(drawn, shift), shift)
    if kind == "map":
        if not spec:
            return Plan(beat, why="its place is not known")
        return map_plan(spec, beat)
    return Plan(beat)


def _measures(kind: str, spec: Any) -> list[float]:
    if not isinstance(spec, Mapping):
        return []
    if kind == "scale":
        return [float(spec["value"])] if spec.get("value") else []
    levels = [float(lv["depth_ft"]) for lv in spec.get("levels") or [] if lv.get("depth_ft")]
    return list(dict.fromkeys([*levels, *([float(spec["total_depth_ft"])] if spec.get("total_depth_ft") else [])]))


def figure_at(rec: Mapping[str, Any]) -> float:
    """When a drawing's first stated figure comes in on its design clock (its axis' own figures are no statement)."""
    return min((float(r["start"]) for r in rec["items"] if re.search(r"\d", str(r["text"]))
                and not str(r["name"]).startswith("ruler")), default=0.0)


def shifted(rec: Mapping[str, Any], shift: float) -> dict[str, Any]:
    """A drawing's timing record with its design clock moved by `shift` (its subject's name, which leads, stays)."""
    rows = []
    for r in rec["items"]:
        at = max(0.0, float(r["start"]) + (0.0 if r["name"] == "subject" else shift))
        rows.append({**r, "start": at, "land": at + ENTER_S})
    return graphic_timing.record(str(rec.get("kind") or ""), rows)


_CURRENT: contextvars.ContextVar[Plan | None] = contextvars.ContextVar("beat_cues_plan", default=None)


def current() -> Plan | None:
    """The plan the graphic being drawn is drawn for; None: its designed clip (the poster, the documentary)."""
    return _CURRENT.get()


@contextlib.contextmanager
def drawing(plan_: Plan | None) -> Iterator[None]:
    """The renderers called inside draw for `plan_`: its beat's exact length, its items on their words."""
    token = _CURRENT.set(plan_)
    try:
        yield
    finally:
        _CURRENT.reset(token)



def landings(plan_: Plan, rec: Mapping[str, Any] | None) -> list[dict[str, float]]:
    """How a drawn clip's figures met their words, for the run's record: per cue, when its word is said, when the
    clip starts to show the figure and when it is fully in (s in the beat)."""
    rows = [(float(r["start"]), float(r["land"])) for r in (rec or {}).get("items") or () if not r.get("ambient")]
    out = []
    for cue in plan_.starts:
        if rows:
            start, land = min(rows, key=lambda r: abs(r[0] - cue))
            out.append({"cue": round(cue, 3), "start": round(start, 3), "in": round(land, 3)})
    return out
