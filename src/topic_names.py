"""
src/topic_names.py
==================
A topic's name in little room that still says which topic it is. A name cut anywhere can name nothing ("first", "Great")
or another topic ("King", "Montezuma"), so a short form counts only when no other title holds the same words, and when
it has a word of its own (a name, not a measure or a rank). Asked by the pinned card's lines (notifications)."""
from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

# Words that alone name nothing: joining words, ranks, measures and praise
EMPTY = frozenset((
    "a an and that at by for from in into of on or the to under with its his her their is it de la el al"
).split())
PLAIN = frozenset((
    "first last lost great old new king queen emperor empire crown city town temple temples tower stone stones "
    "map grave tomb palace castle church cave wall gate river island islands lake sea mountain desert forest "
    "garden house home ancient missing hidden secret singing underground imperial royal holy golden silver iron "
    "bronze black white red blue green giant tiny one two three four five six seven eight nine ten hundred "
    "thousand years year century man woman men women people children day night world war battle message letter "
    "book code clock ship ships gold jade glass bone bones head heads face eye star stars moon sun fire water "
    "north south east west central upper lower sacred unfinished vanished settlement treasure mystery riddle "
    "sun-dried what which who why how where when address chart charts diary portrait painting reading along "
    "during star-spangled male line strait treasury poverty vegetable emerald desk bay fort mound cotton walls "
    "wall birthplace cliff story colossal capital fair gallery"
).split())
# Words a short form never ends on: they ask for the next one
OPEN = frozenset((
    "two three first last lost missing hidden largest never old new great royal earthly fallen empty"
).split())


def units(text: str) -> int:
    """Length as Telegram counts it: UTF-16 units."""
    return len(text.encode("utf-16-le")) // 2


def _bare(word: str) -> str:
    return re.sub(r"['’]s?$", "", word.strip(" ,;:·?!.“”\"()—-")).casefold()


def _spans(title: str) -> list[tuple[str, tuple[str, ...]]]:
    """Every run of words of a title, as (its text, its bare words), without a joining word at either end."""
    words = title.split()
    bare = [_bare(w) for w in words]
    return [(" ".join(words[a:b]).strip(" ,;:·?!.—-"), tuple(bare[a:b])) for a in range(len(words))
            for b in range(a + 1, len(words) + 1)
            if bare[a] not in EMPTY and bare[b - 1] not in EMPTY and bare[a] and bare[b - 1]
            and (b == len(words) or bare[b - 1] not in OPEN)]


@lru_cache(maxsize=1)
def _catalogue() -> tuple[str, ...]:
    from . import ideas
    from .db import short_title
    try:
        return tuple(dict.fromkeys(short_title(i["title"]) for i in ideas.catalogue()))
    except Exception:  # noqa: BLE001 - without the catalogue only the open topics are told apart
        return ()


@lru_cache(maxsize=4)
def _holders(titles: tuple[str, ...]) -> dict[tuple[str, ...], str]:
    """{words: the one title that holds them, "" for more than one}."""
    out: dict[tuple[str, ...], str] = {}
    for title in dict.fromkeys((*_catalogue(), *titles)):
        for _, words in _spans(title):
            out[words] = title if out.get(words, title) == title else ""
    return out


def distinct(name: str, subject: str, titles: Iterable[str] = ()) -> bool:
    """Whether `name`, a part of the title `subject`, says which topic it is."""
    if name.casefold() == subject.casefold():
        return True
    words = tuple(_bare(w) for w in name.split())
    held = _holders(tuple(titles)).get(words)
    own = held is None or held.casefold() == subject.casefold()
    return own and any(w not in PLAIN and w not in EMPTY and not w.isdigit() for w in words)


def _named(text: str) -> bool:
    """Whether a proper name stands in it."""
    return any(w[:1].isupper() and _bare(w) not in PLAIN and not w.isdigit() for w in text.split())


def begins(subject: str, room: int, titles: Iterable[str] = ()) -> str:
    """Its first letters and an ellipsis in `room` units, when no other title begins with them; else ""."""
    start = subject
    while start and units(start) > room - 1:
        start = start[:-1]
    start = start.rstrip(" ,;:·-'’")
    others = [t for t in (*_catalogue(), *titles) if t.casefold() != subject.casefold()]
    alone = len(start) > 3 and not any(t.casefold().startswith(start.casefold()) for t in others)
    return f"{start}…" if alone else ""


def usual(subject: str, place: str = "", titles: Iterable[str] = ()) -> list[str]:
    """The names a topic goes by, each saying which topic it is: its title; its place, when the title holds it; what
    stands before a comma, or after "of" ("Underground City of Derinkuyu")."""
    after = re.sub(r"^(the|a|an) ", "", subject.partition(" of ")[2], flags=re.IGNORECASE)
    parts = [place if place.casefold() in subject.casefold() else "",
             *(p for p in (subject.partition(",")[0], after) if p != subject and _named(p))]
    return [subject, *(p for p in parts if p and distinct(p, subject, titles))]


def within(subject: str, room: int, place: str = "", titles: Iterable[str] = ()) -> str:
    """The best name of this topic in `room` units, "" when no part of it that fits says which topic it is: one it
    goes by (`usual`), else its longest part that no other title shares, one with a proper name first."""
    subject, titles = " ".join(str(subject or "").split()), tuple(titles)
    if fitting := next((name for name in usual(subject, place, titles) if units(name) <= room), ""):
        return fitting
    parts = {re.sub(r"['’]s?$", "", text) for text, _ in _spans(subject) if "," not in text}   # not "Ada Lovelace's"
    return max((p for p in parts if p and units(p) <= room and distinct(p, subject, titles)),
               key=lambda p: (_named(p), units(p), subject.rfind(p)), default="")
