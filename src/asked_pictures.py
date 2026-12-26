"""What a topic asks to see, told from words alone (no network, no model).

A category holds what people photographed, not what a story needs: "Why does the Washington Monument change colour?"
got 20 files of it, none with the change (production, 2026-12-26). free_evidence.choose does the same for sentences.

The things a title or an opening question can ask to see, and the words that say a picture shows them, are a general
list (data/topics/asked_words.json). A topic that asks for none of them has nothing `asked`: its pictures are chosen
and approved as before."""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from .credits import normalize

# the release's own list, wherever the topics are kept
WORDS_FILE = Path(__file__).resolve().parents[1] / "data" / "topics" / "asked_words.json"
LEAST = 2   # pictures of a set that must show what the topic asks
# in a set's credits.json, written by the review: how many show it, which files, and in plain words what is missing
SHOWN, FILES, NOTE = "asked_shown", "asked_files", "asked_note"
# A set held for it waits only so long: a search that ran to its end looked for it (LOOKED), or HOLD_FOR has
# passed since SINCE, whatever the searches did. MISSED: when such a set was approved without it although its
# whole question is that very thing: the topic is then not made by itself (the gate's MISSED).
SINCE, LOOKED, MISSED = "asked_held_since", "asked_looked", "asked_missed"
HOLD_FOR = timedelta(hours=44)   # two nights: held in one, searched in the next, let go at the start of the third


@lru_cache(maxsize=1)
def _words() -> dict[str, Any]:
    return json.loads(WORDS_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=4096)
def _groups(text: str) -> frozenset[str]:
    """The groups of the list that `text` names, set phrases about something else ("a color photograph") left out."""
    said = normalize(text)
    for phrase in _words()["ignore"]:
        said = said.replace(phrase, " ")
    tokens = set(re.findall(r"[a-z]+", said))
    tokens |= {t[:-1] for t in tokens if t.endswith("s")}
    return frozenset(name for name, words in _words()["groups"].items() if tokens & set(words))


def hold_over(credits: dict[str, Any], now: datetime | None = None) -> bool:
    """Whether a set need not wait (any longer) for a picture of what its topic asks to see."""
    if credits.get(LOOKED) is True:
        return True
    try:
        return bool(credits.get(SINCE)) and (now or datetime.now(UTC)) - datetime.fromisoformat(
            credits[SINCE]) >= HOLD_FOR
    except (TypeError, ValueError):   # a damaged mark holds nothing
        return True


def holding(credits: dict[str, Any], now: datetime | None = None) -> str:
    """The reason a set waits for a picture of what its topic asks to see, or "": none does, its time is over, it is
    approved, or you decided on it."""
    if not credits.get(SINCE) or credits.get("reviewed") is True or credits.get("reviewed_by") == "operator":
        return ""
    return "" if hold_over(credits, now) else str(credits.get(NOTE) or "")


def missed(credits: dict[str, Any]) -> str:
    """The reason an approved set's topic is not made by itself (MISSED), or "": your approval ends it."""
    return str(credits.get(NOTE) or "") if credits.get(MISSED) and credits.get("reviewed") is True and (
        credits.get("reviewed_by") != "operator") else ""


def _says(text: str, words: Iterable[str]) -> bool:
    return any(re.search(rf"\b{re.escape(word)}s?\b", text) for word in words)


class Asked:
    """What `topic` asks to see: `things`, the groups its title and opening question name and its own category does
    not (every picture of that one shows them)."""

    def __init__(self, topic: dict[str, Any], spec: dict[str, Any] | None = None):
        from .free_evidence import _asked
        spec = spec or {}
        title, hook = str(topic.get("title") or ""), str(topic.get("hook") or "")
        categories = spec.get("commons_categories") or topic.get("commons_categories") or []
        own = " ".join([*categories[:1], str(spec.get("wikidata_title") or "")])
        self.things = _groups(f"{title} | {hook}") - _groups(own)
        self.words = _asked(topic, [title.split(":")[0], own]) if self.things else set()   # what else it speaks of
        # in plain words, what the title promises to show ("" when only the opening question names it: such a topic's
        # pictures are chosen by it, and its set is not held for it)
        # held for it: the title promises it and it can be shown; `whole`: the opening question asks for that very thing
        self.holds = bool(_groups(title) & self.things) and not topic.get("asked_no_hold") and not _says(
            normalize(f"{title} | {hook}"), _words()["unseen"])
        self.whole = self.holds and bool(_groups(title) & _groups(hook) & self.things)
        said = title.split(":", 1)[-1].strip() if ":" in title else ""
        names = [w for w in re.findall(r"[^\W\d_]+", title) if _groups(w) & self.things]
        self.asks_with = next((w.lower() for w in re.findall(r"[^\W\d_]+", f"{title} {hook}")
                               if _groups(w) & self.things), "")
        text = " ".join([hook, *(str(fact) for fact in topic.get("key_facts") or [])])
        self.phrase = re.sub(r"[^\W\d_]+", lambda w: w[0] if re.search(rf"[a-z,] {w[0]}\b", text) else w[0].lower(),
                             said) if _groups(said) & self.things else f"the {names[0].lower()}" if names else ""

        # what is asked can only be seen in a photograph, unless the topic is itself about a printed or drawn thing
        about = normalize(" | ".join([title, *(spec.get("keywords") or []), *(spec.get("queries") or [])]))
        self.photographs = bool(self.things & set(_words()["photograph"])) and not _says(
            about, [*_words()["print"], "seal", "bill", "banknote", "map", "manuscript"])

    def __bool__(self) -> bool:
        return bool(self.things)

    def kinds(self) -> str:
        """The words of the list that count as showing it, for the look: one rule for the search and the look."""
        return ", ".join(word for name in sorted(self.things) for word in _words()["groups"][name])

    def words_asked(self) -> str:
        """One word for what is asked, for a search: the title's own, else the opening question's."""
        return self.asks_with

    def named(self, text: str) -> bool:
        """Whether `text` (a file's or a category's name, a search) names what is asked."""
        return bool(self.things & _groups(text))

    def told(self, picture: dict[str, Any]) -> bool:
        """Whether a file's record says that it shows what is asked: its name, caption, description or categories, or
        the category it was listed in."""
        return any(self.named(str(text)) for text in (
            picture.get("title") or "", picture.get("description") or "", picture.get("listed_in") or "",
            *(picture.get("categories") or [])))

    def shows(self, picture: dict[str, Any]) -> bool:
        """Whether a picture of a set shows it: what the look said, else (not looked at, or before it was asked for)
        its record. A weak one, too dark or unclear for a video, shows it to nobody."""
        from .image_review import tier
        if tier(picture) == "weak":
            return False
        seen = (picture.get("vision_review") or {}).get("shows_asked")
        return seen if isinstance(seen, bool) else self.told(picture)

    def first(self, cands: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """Those of `cands` (best first) whose record says they show it, the most telling first: more of what is asked,
        in the name before the description, then the topic's other words, one that few files say counting most."""
        from .free_evidence import _asked_words
        told = [cand for cand in cands if self.told(cand)]
        others = [_asked_words(f"{c.get('title') or ''} {c.get('description') or ''}") & self.words for c in told]
        often = Counter(word for words in others for word in words)

        def worth(row: tuple[dict[str, Any], set[str]]) -> float:
            cand, words = row
            named = self.things & (_groups(str(cand.get("title") or "")) | _groups(str(cand.get("listed_in") or "")))
            return -(3 * len(named) + sum(1 / often[word] ** 0.5 for word in words))
        return [cand for cand, _ in sorted(zip(told, others, strict=True), key=worth)]

    def record(self, pictures: Sequence[dict[str, Any]]) -> dict[str, Any]:
        """What the review keeps with a set of `pictures`; {} for a topic that asks to see nothing in particular."""
        if not self.things:
            return {}
        files = [p["file"] for p in pictures if self.shows(p)]
        note = "" if len(files) >= LEAST or not self.phrase else (
            f"no picture shows {self.phrase} yet" if not files
            else f"only {len(files)} picture shows {self.phrase}, {LEAST} are needed")
        return {SHOWN: len(files), FILES: files, NOTE: note}


def _series(picture: dict[str, Any]) -> tuple[str, str]:
    """A file's name without its numbers, and its author: the pages of one article share both."""
    name = re.sub(r"\.\w+$", "", normalize(picture.get("title") or ""))
    return re.sub(r"[\W\d_]+", " ", name).strip(), str(picture.get("artist") or "")


_CIRCA = re.compile(r"\b(?:c|ca|circa)\.? ?1[0-8]\d\d\b")
FIRST_PHOTOGRAPHS = 1900   # an older picture of a place is a print, or too faint a photograph to show such a thing


def _is_print(picture: dict[str, Any]) -> bool:
    title, said = normalize(picture.get("title") or ""), normalize(picture.get("description") or "")
    year = picture.get("year")
    if isinstance(year, int):
        if year < FIRST_PHOTOGRAPHS:
            return True
    elif _CIRCA.search(f"{title} | {said}") or re.search(r"\b1[0-8]\d\d\b", title):
        return True
    words = _words()
    return _says(title, [*words["print"], *words["text_page"]]) or any(
        _says(normalize(str(text)), words["print"]) for text in (said, *(picture.get("categories") or [])))


def prints(pictures: Iterable[dict[str, Any]]) -> set[str]:
    """The titles of those of `pictures` that are no photograph of today's thing: a print, a drawing, a page, by their
    date or their record, and the other files of such a one's series."""
    pictures = list(pictures)
    found = [p for p in pictures if _is_print(p)]
    series = {_series(p) for p in found}
    return {str(p.get("title")) for p in pictures if _series(p) in series}


def poor(picture: dict[str, Any], topic_text: str = "") -> bool:
    """Whether a file's name says that it is a scanned page of text, or a scene in which the subject is small: such a
    file is taken last. `topic_text`: the topic's title and searches; a kind they name themselves is not poor."""
    from .commons import PAPER_SUBJECTS
    title, own = normalize(picture.get("title") or ""), normalize(topic_text)
    kinds = _words()["small"] + ([] if _says(own, PAPER_SUBJECTS) else _words()["text_page"])
    return _says(title, (word for word in kinds if not _says(own, [word])))
