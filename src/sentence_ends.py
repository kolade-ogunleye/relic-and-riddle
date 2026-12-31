"""
src/sentence_ends.py
====================
Where a sentence ends: the one rule of every reader that cuts text into sentences (narration, captions and their
sidecars, slides, the fact trace, the source check, the copy checks).

A full stop does not end a sentence when it belongs to an initial ("T. rex", "H. L. Hunley", "J. P. Morgan"), a title
or a common abbreviation ("St.", "Dr.", "c. 1200", "No. 5", "vs."), or an ordinal or list number ("the 3. dynasty",
"1. Find it"). Production, 28 December 2026: "One was the family of T. rex, whose ..." was cut after "T.", in the
subtitles and in the source check. The word after it decides where both readings are possible: "John T. Next came" and
"in 210 B.C. The city" are ends. Word shapes and closed lists only, no topic. What stays undecided ("by John T.
Workers left") is read as one sentence: two read as one are still true, one read as two is not.
"""
from __future__ import annotations

import re
from collections.abc import Sequence

_OPENING, _CLOSING = "\"'“‘([", "\"'”’)]"


def after_stop(marks: str = ".!?") -> str:
    """Match after a terminal mark or closing delimiter, preserving all closing punctuation."""
    return rf"(?<=[{re.escape(marks + '…' + _CLOSING)}])"


BREAK = re.compile(after_stop() + r"\s+")


_REPORTING = frozenset("""asked. said. replied. answered. added. wrote. whispered. shouted. continued.
    explained. observed. wondered. exclaimed. recalled. remarked. insisted. warned. declared. responded.""".split())
# A voice word can carry the same ordinal as a printed regnal numeral (audio_engine.normalize_speech_text).
_ORDINALS = frozenset("""First Second Third Fourth Fifth Sixth Seventh Eighth Ninth Tenth Eleventh
    Twelfth Thirteenth Fourteenth Fifteenth Sixteenth""".split())


def _attribution(following: str) -> bool:
    """A name and a short speech tag such as 'Dr. Lee asked.' A new fact after the verb stays separate."""
    parts = following.split(None, 7)[:7]
    for i, word in enumerate(parts):
        if i and word in _REPORTING:
            return True
        if i and word == "I":
            return i + 1 < len(parts) and parts[i + 1] in _REPORTING
        if i and word == "the":
            return (i + 2 < len(parts) and parts[i + 1] in _ORDINALS and parts[i + 2] in _REPORTING)
        if (not word[0].isupper() or word.lower() in _STARTERS
                or word.endswith(".") and word[:-1].lower() not in _TITLES and len(word) != 2
                or not all(c.isalpha() or c in ".-'’" for c in word)):
            return False
    return False


def _continues(word: str, following: str) -> bool:
    """A closing delimiter can lead into a speaker's name, a lowercase attribution or a continuation."""
    bare = word.rstrip(_CLOSING)
    if not bare.endswith((".", "?", "!", "…")) or following.lstrip(_OPENING)[:1].islower():
        return True
    return any(c in "\"'”’" for c in word[len(bare):]) and _attribution(following)

# Words that open a sentence and follow no initial or abbreviation as part of a name
_STARTERS = frozenset("""the a an it its he she they his her their this that these those there then next now but and
    so yet or nor in on at by for from with without when where while what who whose why how which if as after before
    until since although though because however instead meanwhile today tonight some many most few several no not
    nobody nothing one two three four five six seven eight nine ten we you i our your my was were is are did do does
    could can would should had has have to of once only even every each all both another other others perhaps maybe
    still later here soon according about around between during under over inside outside against among through
    scientists historians archaeologists archeologists researchers experts scholars engineers""".split())
_TITLES = frozenset("mr mrs ms dr prof rev gen col capt lt sgt maj cmdr adm gov sen hon messrs".split())
_PLACES = frozenset("st ste sts mt mts ft pt".split())              # before a name, or after one ("Fleet St. The")
_LEADS = frozenset("c ca approx vs viz cf eg ie est fl incl esp".split())   # always lead on to what follows
_NUMBERED = frozenset("no nos vol vols fig figs pp ch".split())     # only before a number: "The answer was no. Then"
_MONTHS = frozenset("jan feb mar apr jun jul aug sep sept oct nov dec".split())
_AFTER = frozenset("jr sr inc ltd co corp bros".split())      # after a name, which may go on ("King Jr. Memorial")
_MAY_END = frozenset("etc al dept ed eds ave".split())
_UNITS = frozenset("ft in mi yd sq cu lb lbs oz hr hrs min sec".split())    # after a number
_ERAS = frozenset(("b.c", "b.c.e", "a.d", "c.e", "b.p", "a.m", "p.m"))
_SMALL = frozenset("cpvbdrns")                                      # before a year or a page: "b. 1820", "p. 12"
_REGNAL = frozenset("IVX")                                          # "Elizabeth I. Parliament ..."
_LETTERED = frozenset("""vitamin plan type hepatitis section group level class grade phase chamber tomb trench block
    room cave point site building layer area appendix""".split())


def inner(word: str, after: str, before: str = "", opens: bool = False) -> bool:
    """Whether the full stop at the end of `word` stands inside a sentence that goes on with the word `after`.
    `before`: the word before it; `opens`: `word` is its sentence's first. Without a word after it a stop is an end."""
    last = word.strip()
    if last.endswith(tuple(_CLOSING + "…")):
        return _continues(last, after.strip())
    core, nxt = word.strip().lstrip(_OPENING), after.strip().lstrip(_OPENING)
    if not nxt or not core.endswith(".") or core.endswith(".."):
        return False
    core, prev = core[:-1], before.strip().lstrip(_OPENING)
    low, small, digit = core.lower(), nxt[0].islower(), nxt[0].isdigit()
    starter = re.sub(r"['’].*|\W+$", "", nxt).lower() in _STARTERS and not re.match(r"[A-Za-z]\.", nxt)
    counted = prev[:1].isdigit()
    if len(core) == 1 and core.isalpha():
        named = prev[:1].isupper() and not re.fullmatch(r"[A-Z]\.", prev)
        if core.islower():
            return small or not counted and (core in _SMALL if digit else core in "cv" and not starter)
        if digit:
            # "Built C. 1200" and headings in capitals have the same circa prefix. A lettered
            # object ("chamber C.") or "vitamin C." can end just before the next sentence's number.
            return core == "C" and not counted and prev.lower() not in _LETTERED
        if small:
            return True
        if starter or counted or prev.lower() in _LETTERED or core in _REGNAL and named and nxt[1:2] != ".":
            return False
        return True
    if "." in core and re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]", core):
        if low in ("e.g", "i.e") or small:
            return True
        if low in _ERAS:
            return digit and not counted
        return not digit and not starter
    if re.fullmatch(r"\d{1,2}", core):
        return small or opens and not starter
    if low in _TITLES or low in _LEADS:
        return low in _TITLES or digit or small or low not in ("est", "fl")
    if low in _NUMBERED:
        return digit
    if low in _UNITS and counted:
        return small
    if low in _PLACES:
        return not digit and not (starter and not small)
    if low in _MONTHS:
        return core[0].isupper() and (digit or small)
    if low in _AFTER:
        return core[0].isupper() and not digit and not starter or small
    return low in _MAY_END and small


def _at(words: Sequence[str], k: int) -> tuple[str, str, str, bool]:
    before = words[k - 1] if k else ""
    return words[k], words[k + 1] if k + 1 < len(words) else "", before, not k or before.endswith((".", "!", "?"))


def inner_at(words: Sequence[str], k: int) -> bool:
    """`inner` for word k of a text's words."""
    if words[k].rstrip().endswith(tuple(_CLOSING)):
        return _continues(words[k].rstrip(), " ".join(words[k + 1:k + 8]))
    return inner(*_at(words, k))


def joined(words: Sequence[str]) -> set[int]:
    """The words k whose stop ties them to the next one: an initial and its name ("T. rex", "H. L. Hunley"), a title or
    "St." and its name, "c." or "No." and its figure. No caption or line parts them."""
    out = set()
    for k in range(len(words) - 1):
        if words[k].rstrip().endswith(".") and inner_at(words, k):
            core = words[k].strip().lstrip(_OPENING)[:-1].lower()
            nxt = words[k + 1].strip().lstrip(_OPENING)
            if core in {"a.d", "c.e", "b.c", "b.c.e"} and nxt[:1].isdigit():
                out.add(k)
            elif core in _TITLES | _PLACES | _LEADS | _NUMBERED or len(core) == 1 or (
                    "." in core and core not in _ERAS and nxt[:1].isupper()):
                out.add(k)
    return out


def is_inside(text: str, at: int, start: int = 0) -> bool:
    """Whether the stop before this position belongs inside the current sentence."""
    left = max(start, at - 80)
    head, tail = text[left:at].rstrip(), text[at:at + 160]
    if head.endswith(tuple(_CLOSING + "…")):
        return _continues(head, tail.lstrip())
    if not head.endswith("."):
        return False
    gap = text[left + len(head):at] + tail[:len(tail) - len(tail.lstrip())]
    if not gap:
        # A missing separator may be a typo. Only a digit on each side makes
        # a decimal point, and only a single letter on each side joins A.D.
        if head[-2:-1].isdigit() and tail[:1].isdigit():
            return True
        if re.search(r"\b[A-Za-z]\.$", head) and re.match(r"[A-Za-z]\.", tail):
            return True
    said, rest = head.split(), tail.split()
    if not rest or "\n" in gap and not rest[0][:1].islower():
        return False   # a line of its own
    before = said[-2] if len(said) > 1 else ""
    return inner(said[-1], rest[0], before, not before or before.endswith((".", "!", "?")))


def breaks(text: str, pattern: re.Pattern[str] = BREAK) -> list[re.Match[str]]:
    """The matches of `pattern` in `text` that are really a sentence's end."""
    out = []
    start = 0
    for match in pattern.finditer(text):
        if not is_inside(text, match.end(), start):
            out.append(match)
            # Without a space, the preceding sentence would become part of
            # the next name ("disputed.Dr." instead of "Dr.").
            start = match.end()
    return out


def split(text: str, pattern: re.Pattern[str] = BREAK) -> list[str]:
    """re.split(pattern, text), its groups too, at the real ends alone."""
    out, at = [], 0
    for m in breaks(text, pattern):
        out += [text[at:m.start()], *m.groups()]
        at = m.end()
    return [*out, text[at:]]


def split_after(text: str, pattern: re.Pattern[str]) -> list[str]:
    """Keep any closing marks matched before the space with the sentence they close."""
    out = []
    start = 0
    for match in breaks(text, pattern):
        if sentence := text[start:match.end()].strip():
            out.append(sentence)
        start = match.end()
    if last := text[start:].strip():
        out.append(last)
    return out
