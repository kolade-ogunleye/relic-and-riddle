"""The queue's own order mixes what the topics are about (rc104): one of eight categories each, never two of one in a
row and at least three in any five, as far as what is ready allows. Told from the record's own words, no model asked:
its theme first ("Painting Puzzle"), then its title, then its opening question."""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Any

from . import config

log = logging.getLogger(__name__)

PEOPLE, ART, OBJECTS, CODES, NATURE, MYTHS, PLACES, EVENTS = (
    "people", "art", "objects", "codes", "nature", "myths", "places", "events")
CATEGORIES = (PEOPLE, ART, OBJECTS, CODES, NATURE, MYTHS, PLACES, EVENTS)
KEY, BEFORE = "category", "made_before"   # in a topic: its category when its record names one; what was made before it
IN_FIVE = 3

# The first that says something wins: "Myth Put to the Test" is a myth whatever its title is about, a fossil is nature
# before it is a riddle, and only what nothing else claims is a place or an object.
_WORDS = [(name, re.compile(rf"\b(?:{words})\b", re.IGNORECASE)) for name, words in (
    (CODES, r"codes?|cod(?:ed|ex)|ciphers?|cryptic|secret letters?|scripts?|syllabary|alphabet|hieroglyphs?|"
            r"document detective|word detective|hidden symbols?|manuscripts?|librar(?:y|ies)|scrolls?|enigma machine"),
    (MYTHS, r"myths?|mythical|legends?|legendary|folklore|lost wonders?|ghosts?|haunted|curses?|monsters?|"
            r"unicorns?|dragons?|fountain of youth|vampires?|witch(?:es)?"),
    (NATURE, r"fossils?|dinosaurs?|species|geolog\w+|forces? of nature|volcan\w+|living fossil|animals? that|meteor\w*|"
             r"asteroids?|natural|\w{3,}(?:saurus|raptor)|mammoths?|whales?|rainforest"),
    (EVENTS, r"events?|expeditions?|disasters?|disappearances?|plague|heists?|declassified|incidents?|warfare|naval|"
             r"battles?|shipwrecks?|floods?|sieges?|eruption|operation|paradox"),
    (ART, r"art|arts|paintings?|painted|portraits?|masterpieces?|statues?|sculptures?|frescoe?s?|mosaics?|geoglyphs?|"
          r"murals?|busts?"),
    (PEOPLE, r"forensics?|medicine|graves?|relics? of a night|biograph\w+|royal lives|inventors?|queens?|kings?|"
             r"emperors?|empress|pharaohs?|presidents?|he|she|his|her|who"),
    (OBJECTS, r"relics?|metals?|metallurgy|materials?|mechanisms?|inventions?|weapons?|treasures?|swords?|machines?|"
              r"computers?|cups?|crowns?|thrones?|maps?|globes?|coins?|symbols?|batter(?:y|ies)|curiosit(?:y|ies)|"
              r"cartographic|astronomical|microscopic|industry|mummies|detectors?|devices?|engines?|jewels?|eggs?|"
              r"lost engineering|submarine|museum mistake"),
    (PLACES, r"cit(?:y|ies)|sites?|civili[sz]ations?|megaliths?|temples?|monuments?|chambers?|subterranean|"
             r"architectur\w+|engineering|infrastructure|monaster(?:y|ies)|islands?|pyramids?|walls?|tombs?|caves?|"
             r"quarr(?:y|ies)|castles?|churches|cathedrals?|prehistoric|acoustic|wonders?|defen[cs]e|transport|house"))]


# the fields of the list of ideas (data/topics/ideas.json); "science" says nothing of what is to be seen
FIELDS = {"people": PEOPLE, "black": PEOPLE, "art": ART, "objects": OBJECTS, "daily": OBJECTS, "maps": OBJECTS,
          "codes": CODES, "fossils": NATURE, "myths": MYTHS, "places": PLACES, "building": PLACES, "tombs": PLACES,
          "cold": EVENTS, "wrecks": EVENTS}


@lru_cache(maxsize=1)
def _ideas() -> dict[str, str]:
    """{topic id: category} of the list of ideas: a topic taken from it before its record kept the field."""
    from .topic_proposer import _slugify
    try:
        rows = json.loads((config.TOPICS_DIR / "ideas.json").read_text(encoding="utf-8"))["ideas"]
        return {_slugify(r["title"]): FIELDS[r["field"]] for r in rows if r.get("field") in FIELDS}
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.warning("The fields of the ideas could not be read: %s", e)
        return {}


def category(topic: dict[str, Any]) -> str:
    """The topic's category, always one of CATEGORIES: as its record or the list of ideas has it, else by its words;
    PLACES when they say none and it is named after its own place, else OBJECTS."""
    named = str(topic.get(KEY) or "").casefold().strip()
    if named in CATEGORIES:
        return named
    if known := _ideas().get(str(topic.get("id") or "")):
        return known
    for text in (topic.get("sub_theme"), topic.get("title"), topic.get("hook")):
        for name, words in _WORDS:
            if words.search(str(text or "")):
                return name
    location = topic.get("location") if isinstance(topic.get("location"), dict) else {}
    where = str(location.get("name") or "").casefold()
    return PLACES if where and where in str(topic.get("title") or "").casefold() else OBJECTS


def _enough(said: Sequence[str]) -> bool:
    return len(said) < 5 or len(set(said[-5:])) >= IN_FIVE


STEPS = 3000   # of the search for an order that keeps both rules to the end: a few milliseconds


def _whole(names: list[str], before: Sequence[str]) -> list[str] | None:
    """The categories in an order that keeps both rules to the end, each place going to the first that can; None when
    there is none, or none was found within STEPS."""
    dead: set[tuple[Any, ...]] = set()
    steps = 0

    def hopeless(left: list[str], last: str | None) -> bool:
        counts = Counter(left).most_common(2)
        n = len(left)
        return bool(left) and (2 * counts[0][1] > n + (counts[0][0] != last)
                               or sum(c for _, c in counts) > n - n // 5)

    def go(left: list[str], said: list[str]) -> list[str] | None:
        nonlocal steps
        if not left:
            return []
        state = (tuple(sorted(Counter(left).items())), tuple(said[-4:]))
        steps += 1
        if state in dead or steps > STEPS or hopeless(left, said[-1] if said else None):
            return None
        for name in dict.fromkeys(left):
            if (said and name == said[-1]) or not _enough([*said, name]):
                continue
            at = left.index(name)
            if (rest := go(left[:at] + left[at + 1:], [*said[-4:], name])) is not None:
                return [name, *rest]
        dead.add(state)
        return None
    return go(names, list(before))


def mix(topics: Iterable[dict[str, Any]], before: Sequence[str] = ()) -> list[dict[str, Any]]:
    """The topics in their own order as far as variety allows: each place goes to the first whose category is not the
    one before it and that leaves three in five. `before`: the categories made last, oldest first. Where no order of
    them all keeps both rules, the front of the queue does as long as it can: the rule of three gives way first, then
    the other, and every topic stays in the list."""
    left = [(t, category(t)) for t in topics]
    said, out = list(before)[-4:], []
    if (order := _whole([c for _, c in left], said)) is not None:
        for name in order:
            out.append(left.pop(next(i for i, (_, c) in enumerate(left) if c == name))[0])
        return out
    while left:
        counts, last = Counter(c for _, c in left), said[-1] if said else None
        most, n = counts.most_common(1)[0]
        pressing = most if 2 * n > len(left) and most != last else None
        fits = [i for i, (_, c) in enumerate(left) if c != last]
        best = [i for i in fits if _enough([*said, left[i][1]])]
        choice = next((i for some in (best, fits) for i in some if pressing in (None, left[i][1])), None)
        at = choice if choice is not None else (best or fits or [0])[0]
        topic, name = left.pop(at)
        out.append(topic)
        said.append(name)
    return out


def made_before(conn: Any, least: int = 4) -> tuple[str, ...]:
    """The categories of the episodes made last, oldest first: finished, in review, booked, out or being made."""
    rows = conn.execute(
        "SELECT t.id, t.title, t.sub_theme, t.hook, t.location_json, t.editorial_json FROM runs r JOIN topics t ON "
        "t.id = r.topic_id WHERE COALESCE(r.content_format, '') <> 'deep_dive' AND r.status IN ('producing', "
        "'pending_approval', 'approved', 'scheduled', 'publishing', 'publish_unknown', 'published', 'simulated') "
        "ORDER BY r.rowid DESC LIMIT ?", (least,)).fetchall()
    return tuple(category({**json.loads(r["editorial_json"] or "{}"), "id": r["id"], "title": r["title"],
                           "sub_theme": r["sub_theme"], "hook": r["hook"],
                           "location": json.loads(r["location_json"] or "{}")})
                 for r in reversed(rows))
