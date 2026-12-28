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
    "a an and that at by for from in into of on or the to under with its his her their is it de la el al "
    "without after before beside between no not what which who why where how was did became has left"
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
    "during male line strait treasury poverty vegetable emerald desk bay fort mound cotton walls birthplace "
    "cliff story colossal capital fair gallery cabin table banner relief statue statues horses arms winged "
    "finding leaving rebuilding mechanical bent beast mosaic papyrus codex edges delights smashed monsters rock "
    "well hill chalice hat lying birthdays name real invented unknown scattered letters hoard library chapel "
    "mask sword cannon carpet disc helmet vase textile zodiac pillar pillars gods boxes seal shrine lance "
    "crooked empty dark journey words stairway ring bible gateway revels sunken buried cursed famous strange "
    "curse skull rows spheres roads dwellings palimpsest diptych tapestries planisphere cauldron khipus cong "
    "mummy portraits stele atlas mermaid festival reliefs photograph chessmen tiger wolf pyramid pyramids hoax "
    "codebook ballgame round many nobody note angel glow camera poisoned born hold did was is president captain "
    "lady prince princess lonely warrior own only bloodstain hours student lock hair became african burial "
    "enclosure street skeleton killed page single without will blood hand broken finger fingers places changed "
    "designed massacre believed creek declaration rockshelter figurine moved"
).split())
# Words a short form never ends on: they ask for the next one
OPEN = frozenset((
    "two three first last lost missing hidden largest never old new great royal earthly fallen empty dark north "
    "lying invented arctic real gold cart modern crooked cryptic magnetic coded own only melted left has behind "
    "african smashed"
).split())


ASKS = frozenset("what which who why where how was is did became has left".split())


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
    if not _proper(subject.split()):   # a title of plain words alone ("heart on the coffin lid")
        return own and len(words) > 1
    return own and bool(_proper(name.split()))


def _title(subject: str) -> str:
    """The topic's own title: a sender's suffix ("Nazca Lines · TikTok") is no part of its name."""
    return " ".join(str(subject or "").split()).partition(" · ")[0]


def _proper(words: list[str]) -> list[int]:
    """Where the proper names of a title stand: a word with a capital that is no plain one. Of a title's first word the
    capital says nothing where the rest is written small ("Reading the bullets of Little Bighorn"), so a plain English
    word there is in PLAIN."""
    named = [n for n, w in enumerate(words) if re.sub(r"^\W+", "", w)[:1].isupper() and _bare(w) not in PLAIN | EMPTY
            and not _bare(w).isdigit()]
    of = words.index("of") if "of" in words[1:] else 0    # "Tiara of Saitaphernes", "Whispering Gallery of Gol Gumbaz"
    after = [n for n in named if n > of]
    thing = of and after and (of == 1 or _bare(words[of - 1]) in PLAIN) and not any(
        re.search(r"['’]s?$|[,:;]$", w) for w in words[:of])
    return after if thing else named


def begins(subject: str, room: int, titles: Iterable[str] = ()) -> str:
    """Its first letters and an ellipsis in `room` units, when no other title begins with them and a proper name stands
    there; else ""."""
    subject = _title(subject)
    start = subject
    while start and units(start) > room - 1:
        start = start[:-1]
    start = start.rstrip(" ,;:·-'’“\"(")
    others = [t for t in (*_catalogue(), *titles) if t.casefold() != subject.casefold()]
    alone = len(start) > 3 and not any(t.casefold().startswith(start.casefold()) for t in others)
    first = _proper(subject.split())
    return f"{start}…" if alone and (not first or first[0] == 0) else ""


def usual(subject: str, place: str = "", titles: Iterable[str] = ()) -> list[str]:
    """The names a topic goes by, each saying which topic it is: its title; its place, when the title holds it; what
    stands before a comma, or after "of" ("Underground City of Derinkuyu"), where its first proper name stands there."""
    subject = _title(subject)
    words, first = subject.split(), (_proper(subject.split()) or [0])[0]
    after = re.sub(r"^(the|a|an) ", "", subject.partition(" of ")[2], flags=re.IGNORECASE)
    parts = [place if place.casefold() in subject.casefold() else "",
             subject.partition(",")[0] if "," in subject and _proper(subject.partition(",")[0].split()) else "",
             after if after and "of" in words[:first] else ""]
    return [subject, *(p for p in parts if p and p != subject and distinct(p, subject, titles))]


def _names(words: list[str]) -> list[set[int]]:
    """The proper names of a title as sets of words, each whole ("Hagia Sophia", "Benjamin Franklin"): the
    capitals that stand together, up to one with an 's, without the plain words around the name ("Queen Nzinga")."""
    out, run, proper = [], [], set(_proper(words))
    for n, word in enumerate([*words, ""]):
        joins = bool(run) and word in ("de", "del", "della", "la", "von", "van", "da", "di")    # "Venus de Milo"
        if joins or re.sub(r"^\W+", "", word)[:1].isupper() and _bare(word) not in ASKS | EMPTY:
            run.append(n)
            if joins or not re.search(r"['’]s?$|[,;:?!.]$", word):
                continue
        while run and run[0] not in proper:
            run.pop(0)
        while run and run[-1] not in proper:       # nor the kind of thing it is ("Phaistos Disc")
            run.pop()
        out += [set(run)] if run else []
        run = []
    return out


def _parts(subject: str, strict: bool) -> dict[str, tuple]:
    """{a shorter name of the title: its worth}, the best the highest: every one holds a whole proper name when the
    title has one, or, not `strict`, the end of it ("Wheatley's Desk"). A run of its words; or a name's own thing
    without what describes it ("Rome's crooked dice": "Rome's dice")."""
    words = subject.split()
    whole_names = _names(words)
    names = whole_names if strict else [{max(n)} for n in whole_names]
    out: dict[str, tuple] = {}

    def add(text: str, kept: set[int], whole: bool) -> None:
        text = text.strip(" ,;:·?!.—-(“”\"")
        if not whole:       # "Ada Lovelace's Note G": "Ada Lovelace"
            text = re.sub(r"['’]s?$", "", text)
        cut = re.search(r"(^|\s)['‘]\S", text) and not re.search(r"\S['’]$", text)
        if not text or cut or text.count("(") != text.count(")") or text.count('"') % 2 or (
                text.count("“") != text.count("”")):
            return
        held = [n for n in names if n <= kept]
        if names and not held:
            return
        # not one that stops between capitals that stand together ("smashed Mesha" of "smashed Mesha Stele")
        end = max(kept) + 1
        cut = end < len(words) and words[end][:1].isupper() and words[end - 1][:1].isupper() and not re.search(
            r"['’]s?$|,$", words[end - 1])
        worth = (bool(names) and names[0] <= kept, len(held), not cut, units(text), -min(kept))
        out[text] = max(out.get(text, worth), worth)
    for a in range(len(words)):
        for b in range(a + 1, len(words) + 1):
            part = words[a:b]
            if _bare(part[0]) in EMPTY or _bare(part[-1]) in EMPTY or not _bare(part[0]) or not _bare(part[-1]):
                continue
            if any(_bare(w) in ASKS for w in part) or any(w.endswith((",", ";", ":")) for w in part[:-1]) or (
                    b < len(words) and _bare(part[-1]) in OPEN):
                continue
            kept = set(range(a, b))
            owner = b < len(words) and re.search(r"['’]s?$", part[-1])
            if owner and not any(all(k < min(n) and _bare(words[k]) in PLAIN for k in kept - n) for n in names):
                continue            # "Laure in Manet's Olympia": never "Laure in Manet"
            add(" ".join(part), kept, b == len(words))
    for name in names:         # the owner and what is theirs
        n = max(name)
        if not re.search(r"['’]s?$", words[n]):
            continue
        end = next((k for k in range(n + 1, len(words)) if _bare(words[k]) in EMPTY or words[k - 1].endswith(",")),
                   len(words))
        if end - n > 2 and len(_bare(words[end - 1])) > 2 and _bare(words[end - 1]) not in ("again", "believed"):
            add(" ".join([*(words[k] for k in sorted(name)), words[end - 1]]), {*name, end - 1}, True)
    return out


@lru_cache(maxsize=4096)
def _best(subject: str, room: int, titles: tuple[str, ...], strict: bool = True) -> str:
    fitting = {p: worth for p, worth in _parts(subject, strict).items() if units(p) <= room and (
        distinct(p, subject, titles) or not _held(p, subject, titles))}
    return max(fitting, key=lambda p: fitting[p], default="")


def end_of(subject: str, room: int, titles: Iterable[str] = ()) -> str:
    """The best part that holds at least the end of a proper name ("Gwinnett's Grave"): where a whole one has no
    room."""
    return _best(_title(subject), room, tuple(titles), False)


def clipped(subject: str, room: int, titles: Iterable[str] = ()) -> str:
    """For the least room: a part cut within its last word after the end of a proper name, where what is left stands in
    no other title ("Gwinnett's si…" beside "Gwinnett's Gr…"); else ""."""
    subject = _title(subject)
    words = subject.split()
    ends = [words[max(n)] for n in _names(words)]
    others = " | ".join(t for t in (*_catalogue(), *titles) if t.casefold() != subject.casefold()).casefold()
    found = []
    for part in _parts(subject, False):
        cut = part
        while units(cut) > room - 1:
            cut = cut[:-1]
        cut = cut.rstrip()
        if any(end in cut and not cut.endswith(end) for end in ends) and cut.casefold() not in others:
            found.append(cut + "…")
    return max(found, key=units, default="")


def _held(name: str, subject: str, titles: tuple[str, ...]) -> bool:
    """Whether another title holds all the words of a name that is no run of words of its own title ("Rome's dice")."""
    words = {_bare(w) for w in name.split()}
    if tuple(_bare(w) for w in name.split()) in _holders(titles):
        return True         # a run of words: `distinct` has the answer
    return any(words <= {_bare(w) for w in t.split()} for t in (*_catalogue(), *titles)
               if t.casefold() != subject.casefold())


def within(subject: str, room: int, place: str = "", titles: Iterable[str] = ()) -> str:
    """The best name of this topic in `room` units, "" when no part of it that fits says which topic it is: one it
    goes by (`usual`), else the best of its parts (`_parts`) that no other title shares."""
    whole, subject, titles = " ".join(str(subject or "").split()), _title(subject), tuple(titles)
    if units(whole) <= room:
        return whole
    return next((name for name in usual(subject, place, titles) if units(name) <= room), "") or _best(
        subject, room, titles)
