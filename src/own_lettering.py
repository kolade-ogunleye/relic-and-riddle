"""Lettering that belongs to what a picture shows (rc97, 2026-12-26).

An old map has its place names, a title in a cartouche and a scale; a manuscript page is writing; a coin has a legend.
The picture screen read them as text printed into the picture and set the picture aside, although the map was the very
subject. They are no fault when that object is what the documentary, the search or the line is about (`own`): both the
picture's own record and that text must name the same kind of object, so a street sign or a site's map board in a photo
of a palace stays unwanted. What was put on the object or its scan later never belongs to it (`added`): a library
stamp, a shelf mark, a colour chart, a watermark.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

RULE = 1   # of the verdicts kept with it: one made without is asked again, for such pictures only

# The kinds of object that carry lettering of their own: what the picture question calls it, and the words for it (an
# archive's language too).
KINDS: dict[str, tuple[str, re.Pattern[str]]] = {
    "map": ("an old map, chart or globe", re.compile(
        r"\b(maps?|map-?mak(?:er|ers|ing)|cartograph\w*|(?:sea|nautical|marine|star|celestial|portolan) "
        r"charts?|portolans?|atlas(?:es)?|"
        r"(?<!across the )(?<!around the )(?<!round the )(?<!over the )globes?|planispheres?|"
        r"mapp(?:a|ae) mundi|mappemondes?|mapa(?:s|mundi)?|"
        r"cartes? (?:de|du|nautique|marine)|(?:land|see|welt)karten?|(?:land|zee|wereld)kaart(?:en)?)\b",
        re.IGNORECASE)),
    "page": ("a manuscript, book page or document", re.compile(
        r"\b(manuscripts?|codex|codices|folios?|scrolls?|papyr(?:us|i)|parchments?|(?:book|title|printed) pages?|"
        r"illustrated pages|incunab\w+|documents?|decrees?|treat(?:y|ies)|newspapers?|diar(?:y|ies)|notebooks?)\b",
        re.IGNORECASE)),
    "coin": ("a coin, medal or banknote", re.compile(r"\b(coins?|coinage|medals?|medallions?|banknotes?)\b",
                                                     re.IGNORECASE)),
    "plan": ("a drawn plan", re.compile(r"\b((?:ground|floor|site|city|building) ?plans?|blueprints?)\b",
                                        re.IGNORECASE)),
}
# What was added to the object or its picture: never its own, whatever the object is.
_ADDED = re.compile(
    r"\b(stamps?|stamped|shelf ?-?marks?|accession\w*|catalog\w*|inventory|call numbers?|bar ?codes?|watermarks?|"
    r"logos?|"
    r"copyright\w*|credits?|url|web ?site|www\S*|colou?r (?:charts?|targets?|bars?|swatch\w*|checkers?|controls?)|"
    r"gr[ae]y ?scales?|calibration|rulers?|scanner\w*|digiti[sz]\w*|caption strips?|museum labels?|placards?|stickers?|"
    r"pencil(?:led)?|date stamps?|timestamps?|modern|librar(?:y|ies)|archive (?:mark|number)s?|collection marks?|"
    r"publication|plate numbers?|alamy|shutterstock|getty\w*|istock\w*|dreamstime|depositphotos|google|openstreetmap|"
    r"map data|interface|buttons?|you are here|signatures?|signed|exhibit\w*|subtitles?|overla(?:y|id|ys|ying)|"
    r"(?:below|beneath|under|above|beside|outside|next to) the (?:maps?|charts?|globes?|pages?|coins?|plans?|"
    r"documents?|sheets?|frames?))\b", re.IGNORECASE)
_OWN = re.compile(
    r"\b(place ?-?names?|toponyms?|names? of|labels?|cartouches?|legends?|scale ?bars?|scales?|titles?|inscriptions?|"
    r"letter(?:ing|s)|compass|writing|written|handwrit\w*|script|text|words?|captions?|dedications?|coordinates|"
    r"latitudes?|longitudes?|numerals?|annotations?|notes?)\b", re.IGNORECASE)


def kinds(text: Any) -> set[str]:
    """The kinds of lettered object a text names (KINDS)."""
    said = str(text or "").replace("_", " ")
    return {kind for kind, (_name, words) in KINDS.items() if words.search(said)}


def about(topic: dict[str, Any] | None) -> str:
    """What says what a topic is about: its title, theme and opening question."""
    return " ".join(str((topic or {}).get(k) or "") for k in ("title", "sub_theme", "hook"))


def own(entry: dict[str, Any] | None, subject: str) -> str:
    """What the picture of a record is (KINDS' name) when it is such an object and `subject` (what the documentary, the
    search or the line is about) speaks of one of that kind; "" otherwise."""
    entry = entry or {}
    said = entry.get("vision_review")
    review: dict[str, Any] = said if isinstance(said, dict) else {}
    shown = kinds(" ".join(str(x or "") for x in (entry.get("title"), entry.get("description"), review.get("reason"))))
    both = shown & kinds(subject)
    return next((name for kind, (name, _words) in KINDS.items() if kind in both), "")


def of_file(path: Path, subject: str) -> str:
    """`own` for a picture on disk, by the record its lineage leads to."""
    if not kinds(subject):
        return ""
    from .scene_planner import _photo_entry
    return own(_photo_entry(Path(path)), subject)


def added(said: Any) -> bool:
    """Whether words about a picture's text name something put on the object or its scan later."""
    return bool(_ADDED.search(str(said or "")))


def only_own(said: Any) -> bool:
    """Whether words about the text in a picture of such an object name nothing but the object's own lettering."""
    return bool(_OWN.search(str(said or ""))) and not added(said)


def told(name: str) -> str:
    """The sentence the picture question adds for such an object ("" when `name` is)."""
    return (f"\nThe picture is of {name}, and that object is the subject: its own lettering is part of it, not printed "
            "text. Say there is text only for what was added to it or to its picture later.") if name else ""
