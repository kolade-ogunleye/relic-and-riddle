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
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from . import config, free_llm
from .llm import LLMError
from .llm import task as llm_task
from .topic_subject import _content, matches, subject_query

log = logging.getLogger(__name__)

KEY = "main_subjects"   # in a set's credits.json: {"of": the record they were decided from, "by", "subjects"}
MOST = 4


class MainSubject(BaseModel):
    name: str
    kind: Literal["person", "thing", "place", "event"]


class TopicSubjects(BaseModel):
    subjects: list[MainSubject] = Field(min_length=1)


SYSTEM = f"""You name the main subjects of one topic of a history documentary channel, so that a picture editor knows \
which pictures show what the story is about.
Return one to {MOST}, the most important first, each with its name as an archive would caption it and its kind: \
person, thing (an object, document, artwork, ship, building part, animal or species), place (a site, building or \
city) or event.
- A person the story is about is a main subject even when the title names something of theirs (a letter, a grave, a \
coin, a house), and so is that thing.
- A thing that is lost, was never found or may never have existed is still a main subject.
- A place is one only when the story is about that place or the event it tells happened there and the title or the \
hook names it.
- Not a main subject: the museum, library, archive or town where something is kept or was found; the researchers, \
discoverers, owners and side persons of the story; a country, a people or a period; a general kind of thing (coins, \
codes, wars)."""


def _page(topic: dict[str, Any]) -> str:
    """The subject page the topic's photo search is tied to (an exact Wikipedia title), "" when none is recorded."""
    from .topic_store import read_queries
    try:
        spec = read_queries(config.TOPICS_DIR / "image_queries.json").get(topic.get("id"))
        return str((spec or {}).get("wikidata_title") or "")
    except (AttributeError, OSError, TypeError, ValueError):
        return ""


def _says(text: str, name: str) -> bool:
    """Whether `text` says a word of `name`."""
    said = _content(text)
    return any(matches(w, s) for w in _content(name) for s in said)


def _own_place(topic: dict[str, Any], page: str) -> bool:
    """The topic is named after the place it is about (Borobudur, the Winchester House): each word of its title is the
    place's or the page's, and each word of the place's name the title's or the page's."""
    title, place = _content(topic.get("title") or ""), _content((topic.get("location") or {}).get("name") or "")
    named = _content(page)

    def within(words: list[str], others: list[str]) -> bool:
        return bool(words) and all(any(matches(w, o) for o in others) for w in words)
    return within(title, place) and within(place, title + named)


def _asked(topic: dict[str, Any], page: str) -> list[dict[str, str]]:
    """The model's answer, checked against the record; [] when none came or nothing of it stands."""
    title, hook = str(topic.get("title") or ""), str(topic.get("hook") or "")
    facts = [str(f) for f in topic.get("key_facts") or []]
    place = str((topic.get("location") or {}).get("name") or "")
    prompt = (f"Title: {title}\nHook: {hook}\nSubject page: {page or 'none recorded'}\nPlace on record: {place}\n"
              "Key facts:\n" + "\n".join(f"- {f}" for f in facts))
    try:
        with llm_task("image_review"):
            reply = free_llm.call(SYSTEM, prompt, TopicSubjects, role="checker", task_class="light", effort="low",
                                  max_tokens=2000)
        if not isinstance(reply, TopicSubjects):
            return []
    except (LLMError, OSError, ValidationError) as e:
        log.warning("The main subjects of %s were not decided (%s).", topic.get("id"), e)
        return []
    headline = " ".join((title, hook, page))
    out: list[dict[str, str]] = []
    for s in reply.subjects:
        name = " ".join(s.name.split())[:120]
        # a place only the facts or the location record name is the setting
        said = headline if s.kind == "place" else " ".join((headline, *facts))
        if _says(said, name) and name.casefold() not in {o["name"].casefold() for o in out}:
            out.append({"name": name, "kind": s.kind})
    return out[:MOST]


def of(topic: dict[str, Any], credits: dict[str, Any] | None = None) -> dict[str, Any]:
    """The topic's main subjects as they are kept under KEY: those in `credits` when they were decided from the record
    as it is now, else decided now. "by" is "record", "model" or "" (a stand-in: not kept, asked again next time)."""
    page = _page(topic)
    record = [topic.get("title"), topic.get("hook"), topic.get("key_facts"), page]
    digest = hashlib.sha256(json.dumps(record, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
    kept = (credits or {}).get(KEY)
    if isinstance(kept, dict) and kept.get("of") == digest:
        try:
            names = [MainSubject.model_validate(s).model_dump() for s in kept.get("subjects") or []]
        except ValidationError:
            names = []
        if names:
            return {"of": digest, "by": str(kept.get("by") or ""), "subjects": names}
    alone = page or subject_query(topic) or str(topic.get("id") or "the topic")
    if _own_place(topic, page):
        return {"of": digest, "by": "record", "subjects": [{"name": alone, "kind": "place"}]}
    if topic.get("hook") or topic.get("key_facts"):
        if names := _asked(topic, page):
            log.info("Main subjects of %s: %s.", topic.get("id"), "; ".join(s["name"] for s in names))
            return {"of": digest, "by": "model", "subjects": names}
    return {"of": digest, "by": "", "subjects": [{"name": alone, "kind": ""}]}


def keep(credits: dict[str, Any], subjects: dict[str, Any]) -> None:
    """Keeps decided subjects in the set's record (the caller saves it); a stand-in is not kept."""
    if subjects.get("by"):
        credits[KEY] = subjects


def lines(subjects: dict[str, Any]) -> str:
    """The subjects as the review's prompt lists them, numbered from 1."""
    return "\n".join(f"{i}. {s['name']}" + (f" ({s['kind']})" if s["kind"] else "")
                     for i, s in enumerate(subjects["subjects"], 1))
