"""What a topic is about, for the photo review (rc95): its main subjects, the persons, things, places and events its
own record names. The review took the one object of the title for the subject, so twenty good pictures of Mary, Queen
of Scots rated 0 "topic" for the topic about her lost letters.

Decided once per topic and kept in its set's credits.json (KEY) until its title, hook, facts or subject page change:
from the record alone where that says it (a topic named after its own place), else by one light text call, whose names
must be said by the record. When no model answers, the subject page (or the title) stands in and nothing is kept.
Topic-agnostic: no subject is named here."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from . import config, free_llm
from .llm import LLMError
from .llm import task as llm_task
from .topic_subject import _content, fold, matches, subject_query, words

log = logging.getLogger(__name__)

KEY = "main_subjects"   # in a set's credits.json: {"of": the record they were decided from, "by", "subjects"}
MOST = 4


class MainSubject(BaseModel):
    name: str
    kind: Literal["person", "thing", "place", "event"]
    likeness: bool = False   # a thing that is itself the likeness of a person: a famous portrait, a bust, coins


class TopicSubjects(BaseModel):
    subjects: list[MainSubject] = Field(min_length=1)


SYSTEM = f"""You name the main subjects of one topic of a history documentary channel, so that a picture editor knows \
which pictures show what the story is about.
Return one to {MOST}, the most important first, each with its name as an archive would caption it and its \
kind: person, \
thing (an object, document, artwork, ship, building part, animal or species), place (a site, building or city) or event.
- A person is one only when the title names them or the hook asks about them: then they are one even when the \
title names \
something of theirs (a letter, a grave, a coin, a house), and so is that thing.
- A thing that is lost, was never found or may never have existed is still a main subject.
- A place is one only when the story is about that place or the event it tells happened there and the title \
or the hook \
names it.
- Not a main subject: the museum, library, archive or town where something is kept or was found; the researchers, \
discoverers, makers, owners, rivals and side persons of the story; a country, a people or a period; a general kind of \
thing (coins, codes, wars).
- Use the names and words of the record; add none of your own.
- likeness: true only for a thing that is itself the likeness of a person (a famous portrait, a bust, coins \
with a head)."""

_KEEPS = re.compile(r"\b(museums?|museo|musee|museet|museu|librar(?:y|ies)|bibliothe(?:que|ca|k)|biblioteca|archives?|"
                    r"archivio|galler(?:y|ies)|galleria|collections?|universit(?:y|e|at)|institut(?:e|ion)?)\b")
_TITLES = {"queen", "king", "emperor", "empress", "pharaoh", "pope", "saint", "president", "prince", "princess", "lord",
           "lady", "sir", "captain", "general", "duke", "earl"}   # shared by many: no other name is found by one
_LIKENESS = re.compile(r"\b(busts?|portraits?|coins?|medals?|paintings?|statues?|masks?|heads?)\b")
_ASKS = r"^(?:(?:why|how|when|where|what)\s+)?(?:did|does|do|was|is|were|are|could|can|would|had|has)\s+(?:the\s+)?"


def _spec(topic: dict[str, Any]) -> dict[str, Any]:
    """The topic's photo search as recorded, {} when there is none."""
    from .topic_store import read_queries
    try:
        spec = read_queries(config.TOPICS_DIR / "image_queries.json").get(topic.get("id"))
    except (AttributeError, OSError, TypeError, ValueError):
        return {}
    return spec if isinstance(spec, dict) else {}


def _page(topic: dict[str, Any]) -> str:
    """The subject page the topic's photo search is tied to (an exact Wikipedia title), "" when none is recorded."""
    return str(_spec(topic).get("wikidata_title") or "")


_NUMERAL = r"[ivxl]+"
_BRACKETS = re.compile(r"\([^)]*\)")


def distinctive(name: str) -> list[str]:
    """The words of a name that tell it from others, its bracketed note ("Endurance (1912 ship)") and a ruler's number
    left out: an archive often writes "Cleopatra" for "Cleopatra VII" (_says holds another number against it)."""
    return [w for w in _content(_BRACKETS.sub(" ", name)) if not re.fullmatch(_NUMERAL, w)]


def _numbers(text: str, word: str) -> set[str]:
    """The numbers `text` gives a ruler of that name ("ramesses" in "Ramesses II and III": {"ii"})."""
    said = words(text)
    return {n for w, n in zip(said, said[1:], strict=False) if re.fullmatch(_NUMERAL, n) and matches(w, word)}


def _all_said(text: str, name: str) -> bool:
    """Whether `text` says every distinctive word of `name`, and gives its ruler no other number."""
    said, own = _content(text), distinctive(name)
    if not own or not all(any(matches(w, s) for s in said) for w in own):
        return False
    return all(not (mine := _numbers(name, w)) or not (theirs := _numbers(text, w)) or bool(mine & theirs) for w in own)


def _own_place(topic: dict[str, Any], page: str) -> bool:
    """The topic is named after the place it is about (Borobudur, the Winchester House): each word of its title is the
    place's or the page's, and each word of the place's name the title's or the page's."""
    title, place = _content(topic.get("title") or ""), _content((topic.get("location") or {}).get("name") or "")
    named = _content(page)

    def within(words_: list[str], others: list[str]) -> bool:
        return bool(words_) and all(any(matches(w, o) for o in others) for w in words_)
    return within(title, place) and within(place, title + named)


def _first_name_only(name: str, record: str, *texts: str) -> bool:
    """Whether one of `texts` goes on with the name: "Mary" of "Mary, Queen of Scots", "Betsy" of "Betsy Ross". An
    ordinary word after it is a surname only where the record never leaves it out ("Nefertiti Bust", "Nefertiti's")."""
    from .photo_queries import common_words
    own = distinctive(name)
    if len(own) != 1:
        return False
    plain = words(record)

    def always(word: str) -> bool:
        return all(after == word for at, after in zip(plain, [*plain[1:], ""], strict=True) if at == own[0])
    for text in texts:
        said = re.findall(r"[^\W_]+(?:['’]\w*)?|[,:;.?!]", text)
        for i, token in enumerate(said[:-1]):
            if re.search(r"['’]", token) or not any(matches(w, own[0]) for w in words(token)):
                continue
            rest = [t for t in said[i + 1:i + 4] if fold(t) not in (",", "the")]
            follows = fold(rest[0]) if rest else ""
            if follows in _TITLES or (said[i + 1] != "," and said[i + 1][:1].isupper()
                                      and (follows not in common_words() or always(follows))
                                      and not re.fullmatch(_NUMERAL, follows)):
                return True
    return False


def _person_stands(name: str, topic: dict[str, Any], page: str, record: str) -> bool:
    """Whether the story is about the person, by the record: the title or the subject page names them, whole or by the
    last word ("Lincoln's Pockets"; of two who share it, the one the record names more), by their office ("The Pope's
    Stone") or by another name the topic's searches have for them; or the hook asks about them ("Did Sarah Winchester
    ...", "Ramesses' birthday"). Not one they are said not to be ("The Woman Who Is Not Sappho"), the maker in the
    page's brackets ("Moses (Michelangelo)"), a bare first name, or one the hook mentions ("a Columbus map")."""
    title, hook, own = str(topic.get("title") or ""), str(topic.get("hook") or ""), distinctive(name)
    outside, bare = _BRACKETS.sub(" ", page), " ".join(words(_BRACKETS.sub(" ", name)))
    if re.search(rf"\bnot(?: \w+){{0,2}} {re.escape(own[-1])}\b", " ".join(words(title))):
        return False
    if (_all_said(" ".join(_BRACKETS.findall(page)), name) and not _all_said(outside, name)) \
            or _first_name_only(name, record, title, outside, hook):
        return False
    headline = f"{title} {outside}"
    if _all_said(headline, name):
        return True
    if any(matches(own[-1], s) for s in _content(headline)):
        firsts = Counter(w for first, last in re.findall(r"(?<![\w'’])([^\W\d_]{3,}) (?=([^\W\d_]+))", record)
                         if first[:1].isupper() and fold(last) == own[-1] and (w := fold(first)) not in _TITLES)
        mine = max((n for w, n in firsts.items() if w in own[:-1]), default=0)
        return len(own) == 1 or all(n <= max(mine, 1) for w, n in firsts.items() if w not in own)
    office = words(name)[0]
    if office in _TITLES and re.search(rf"\b(?:{office}['’]s|the {office})\b(?!,? of\b)", fold(title)):
        return True
    searches = [" ".join(words(str(k))) for k in _spec(topic).get("keywords") or []]
    if bare in searches and any(matches(w, p) for w in own if w not in _TITLES for p in _content(outside)):
        return True
    asked = " ".join(words(hook))
    plain = re.sub(rf"(?: {_NUMERAL})+$", "", bare)
    after = re.sub(_ASKS, "", asked)
    return ((after != asked and re.match(rf"{re.escape(plain)}\b", after) is not None)
            or re.search(rf"\b{re.escape(plain)}(?:['’]s\b|['’] )", fold(re.sub(r"[,.]", "", hook))) is not None)


def _stands(subject: MainSubject, topic: dict[str, Any], page: str, record: str) -> bool:
    """Whether the record bears the subject out: it says every distinctive word of the name, and
    - a person is whom the story is about (_person_stands);
    - a museum, library or archive, and the place on record, by whatever kind it was given, by the title or the page;
    - another place also by the hook, but none that is only part of the subject's name (the Alexandria of the "Library
      of Alexandria"), unless the title is that place's name."""
    title, hook, own = str(topic.get("title") or ""), str(topic.get("hook") or ""), distinctive(subject.name)
    if not _all_said(record, subject.name):
        return False
    if subject.kind == "person":
        return _person_stands(subject.name, topic, page, record)
    if subject.kind == "place" and not _all_said(subject.name, subject_query(topic)):
        named = distinctive(page.split(",")[0])
        if _all_said(page.split(",")[0], subject.name) and not all(any(matches(w, o) for o in own) for w in named):
            return False
    headline = f"{title} {page}"
    if _all_said(headline, subject.name):
        return True
    if _KEEPS.search(fold(subject.name)):
        return False
    place = distinctive(str((topic.get("location") or {}).get("name") or ""))
    if subject.kind == "place" or (place and all(any(matches(w, p) for p in place) for w in own)):
        return _all_said(f"{headline} {hook}", subject.name)
    return True


def _asked(topic: dict[str, Any], page: str) -> list[dict[str, Any]] | None:
    """The model's answer, checked against the record ([]: nothing of it stands); None when none came."""
    spec = _spec(topic)
    title, hook = str(topic.get("title") or ""), str(topic.get("hook") or "")
    facts = [str(f) for f in topic.get("key_facts") or []]
    place = str((topic.get("location") or {}).get("name") or "")
    prompt = (f"Title: {title}\nHook: {hook}\nSubject page: {page or 'none recorded'}\nPlace on record: {place}\n"
              "Key facts:\n" + "\n".join(f"- {f}" for f in facts))
    try:
        with llm_task("image_review"):
            reply = free_llm.call(SYSTEM, prompt, TopicSubjects, role="checker", task_class="light", effort="low",
                                  max_tokens=2000)
    except (LLMError, OSError, ValidationError) as e:
        log.warning("The main subjects of %s were not decided (%s).", topic.get("id"), e)
        return None
    if not isinstance(reply, TopicSubjects):
        return None
    record = " | ".join([title, hook, page, place, *facts,
                       *[str((s or {}).get("title") or "") for s in topic.get("sources") or []],
                       *[str(x) for key in ("keywords", "queries", "commons_categories") for x in spec.get(key) or []]])
    out: list[dict[str, Any]] = []
    for s in reply.subjects:
        s = s.model_copy(update={"name": " ".join(s.name.split())[:120], "likeness": s.kind == "thing"
                                 and (s.likeness or _LIKENESS.search(fold(s.name)) is not None)})
        if _stands(s, topic, page, record) and s.name.casefold() not in {o["name"].casefold() for o in out}:
            out.append(s.model_dump())
    return out[:MOST]


def _digest(topic: dict[str, Any], page: str) -> str:
    record = [topic.get("title"), topic.get("hook"), topic.get("key_facts"), page]
    return hashlib.sha256(json.dumps(record, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def _kept(credits: dict[str, Any] | None) -> dict[str, Any] | None:
    """The subjects kept in a set's record, None when there are none that can be read."""
    kept = (credits or {}).get(KEY)
    if not isinstance(kept, dict) or not kept.get("by") or not isinstance(kept.get("subjects"), list):
        return None
    if not kept["subjects"] or not all(isinstance(s, dict) and isinstance(s.get("name"), str) and s["name"]
                                       and s.get("kind") in ("person", "thing", "place", "event", "")
                                       for s in kept["subjects"]):
        return None
    return {**kept, "subjects": [{**s, "likeness": s.get("likeness") is True} for s in kept["subjects"]]}


def of(topic: dict[str, Any], credits: dict[str, Any] | None = None) -> dict[str, Any]:
    """The topic's main subjects as they are kept under KEY: those in `credits` when they were decided from the record
    as it is now, else decided now. "by" is "record", "model" or "" (a stand-in, as no model answered: not kept, asked
    again next time)."""
    page = _page(topic)
    digest, kept = _digest(topic, page), _kept(credits)
    if kept and kept.get("of") == digest:
        return kept
    alone = page or subject_query(topic) or str(topic.get("id") or "the topic")

    def one(by: str, kind: str = "") -> dict[str, Any]:
        return {"of": digest, "by": by, "subjects": [{"name": alone, "kind": kind, "likeness": False}]}
    if _own_place(topic, page):
        return one("record", "place")
    if not (topic.get("hook") or topic.get("key_facts")):
        return one("record")   # the title is all there is
    names = _asked(topic, page)
    if names is None:
        return one("")
    log.info("Main subjects of %s: %s.", topic.get("id"), "; ".join(s["name"] for s in names) or alone)
    return {"of": digest, "by": "model", "subjects": names} if names else one("model")


def about(subjects: dict[str, Any] | None) -> str:
    """What a verdict was judged against: a short mark of the decided subjects, "" for a stand-in."""
    if not subjects or not subjects.get("by"):
        return ""
    names = [[s["name"], s["kind"], bool(s.get("likeness"))] for s in subjects["subjects"]]
    return hashlib.sha256(json.dumps(names, ensure_ascii=False).encode()).hexdigest()[:12]


def kept_about(topic: dict[str, Any] | None, credits: dict[str, Any]) -> str:
    """about() of the subjects kept with the set, "" when they are missing or the topic's record changed since."""
    kept = _kept(credits)
    return "" if kept is None or (topic and kept.get("of") != _digest(topic, _page(topic))) else about(kept)


# What an archive writes of a sitter it is not sure of, less the same words about the maker or the date
_UNSURE = (r"\b(?:said to (?:be|represent|show|depict)|possibly|probably|perhaps|presum\w+|suppos\w+|purport\w+|"
           r"alleged\w*|reputed\w*|thought to (?:be|represent|show)|believed to (?:be|represent|show)|so called|"
           r"traditionally (?:identified|called|known|said)|"
           r"(?:formerly|previously|once) (?:identified|called|known|thought)|"
           r"uncertainly identified)\b(?! (?:by|from|after|made|painted|drawn|dated|taken|c|ca|circa)\b)")
_NOT_KNOWN = re.compile(r"\b(?:misidentified|wrongly (?:identified|called|said)|"
                        r"unidentified (?:sitter|wom[ae]n|m[ae]n|lady|person)|"
                        r"unknown (?:sitter|wom[ae]n|m[ae]n|lady|person)|identity (?:is |of the sitter )?(?:is )?"
                        r"(?:uncertain|unknown|disputed|doubtful|not certain))\b")


def person_named(topic: dict[str, Any], name: str, image: dict[str, Any], lettering: str = "") -> bool:
    """Whether the picture's own record (title, description, categories) names the person, whole or by another name of
    theirs in the topic's searches ("Mary Stuart"), without doubting it, and the name lettered on the picture itself is
    not a bare first name ("MARY."). A name in a reviewer's sentence is never one."""
    own = distinctive(name)
    if not own:
        return False
    spec = _spec(topic)
    others = [str(x) for key in ("keywords", "queries") for x in spec.get(key) or []]
    shared = [w for w in own if w not in _TITLES] or own
    names = [name, *[o for o in others if len(distinctive(o)) >= 2
                     and any(matches(w, x) for w in distinctive(o) for x in shared)]]
    texts = [str(image.get("title") or ""), str(image.get("description") or ""),
             *[str(c) for c in image.get("categories") or []]]
    if not any(_all_said(t, n) for t in texts for n in names):
        return False
    for text in texts[:2]:
        plain = " ".join(re.findall(r"[a-z0-9]+|[?.;]", fold(text)))
        if _NOT_KNOWN.search(plain):
            return False
        for w in dict.fromkeys(w for n in names for w in distinctive(n)):
            if re.search(rf"{_UNSURE}(?: \w+){{0,5}} {re.escape(w)}", plain) or re.search(
                    rf"\b{re.escape(w)}(?: \w+)? \?", plain):
                return False
    said = _content(lettering)
    return not (len(said) == 1 and len(own) > 1 and not matches(said[0], own[-1]))


def likeness_said(credits: dict[str, Any], image: dict[str, Any]) -> bool:
    """Whether a file's record names a thing the topic is about that is itself a likeness (Nefertiti's bust)."""
    text = " | ".join([str(image.get("title") or ""), str(image.get("description") or ""),
                       *map(str, image.get("categories") or [])])
    return any(s["likeness"] and _all_said(text, s["name"]) for s in (_kept(credits) or {}).get("subjects") or [])


def keep(credits: dict[str, Any], subjects: dict[str, Any]) -> None:
    """Keeps decided subjects in the set's record (the caller saves it); a stand-in is not kept."""
    if subjects.get("by"):
        credits[KEY] = subjects


def lines(subjects: dict[str, Any]) -> str:
    """The subjects as the review's prompt lists them, numbered from 1."""
    return "\n".join(f"{i}. {s['name']}" + (f" ({s['kind']})" if s["kind"] else "")
                     for i, s in enumerate(subjects["subjects"], 1))
