"""
src/topic_proposer.py
=====================
Keeps the topic queue full. The research model looks up one idea of the catalogue (src/ideas.py), or
searches for new ones; src/idea_pool.py proves each one before it can join the bank.

  look_up()   one idea: its question, answer, facts and pages (sources limited to URLs the search returned)
  propose()   new ideas, as candidates: they wait to be proven
  add_many()  appends proven ideas to topic_bank.json and image_queries.json in one step, then syncs the
              database: the only way in (add: one of them)
"""

import difflib
import html
import json
import logging
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from typing import Any, Optional

from . import config, prompt_fence
from .config import TOPICS_DIR
from .topic_store import serialized
from .db import PipelineDatabase
from .llm import (claude_available, format_sources, note_searched, research, structured_call, task as llm_task,
                  watch_answered)
from .fact_sheet import MIN_VERIFIED_FACTS
from .models import Source, TopicProposal, TopicProposals
from .topic_policy import UNASSESSED, VIRAL_TAG, intake_problems, readiness, sensitivity_note


class AssessedProposal(TopicProposal):
    """The proposal the research model returns: its region and sensitivity are required in the call's schema, so
    every proposal comes assessed (an optional field with a default was left out, and every card said "assessment
    pending": batch 2026-12-09). A stored proposal without them still counts as unassessed (TopicProposal)."""
    region_group: str
    sensitivity: list[str]
    answer: str               # the opening question's answer, from the key facts alone (rc93)


class LookedUp(AssessedProposal):
    """The answer about one idea of the catalogue: whether its question rests on fact, and if not, why."""
    holds: bool
    problem: str


class NotChecked(Exception):
    """No verdict on an idea: a service gave no answer, or none that counts. It is asked again later; it never passed,
    and it is never dropped for this."""


class NotProven(Exception):
    """An idea was looked up and its question does not hold, or too little proves it; the words are the operator's."""


class AssessedProposals(TopicProposals):
    topics: list[AssessedProposal]

log = logging.getLogger(__name__)

PENDING_KEY = "topic_proposals_pending"
BANK = TOPICS_DIR / "topic_bank.json"
QUERIES = TOPICS_DIR / "image_queries.json"

# rc93: the whole range the operator approved, with the rules of the lists he approved. The gates and the order of what
# counts are those of the viral score: known name and riddle gap first, then the opening picture, the feeling and the
# reason to send it.
RESEARCH_SYSTEM = f"""You find topics for a channel of 45-second documentary Reels, watched mostly by US adults: \
one honest riddle each.

The range is all of history and its sciences: people and presidents, women, Black and Native history, art and \
portraits, dinosaurs and other fossils, inventions and science, codes and lost scripts, old maps and explorers, \
folklore, hoaxes and debunked legends, cold cases, shipwrecks, treasures, everyday life, and ancient places and \
engineering.

A topic must pass every gate:
- A name in it that most US adults know.
- A fact that clashes with what they believe.
- An opening question of at most {config.HOOK_MAX_WORDS} words that the facts ANSWER. An honest "nobody knows, but \
this was found" is an answer; a question the sources cannot speak to is not.
- At least {MIN_VERIFIED_FACTS} provable facts from at least two sources: museums, archives, universities, \
journals, public agencies, established reference works and newspapers. Wikipedia may be one of them, never the only \
one; the references its articles cite are good places to look.
- Whatever is disputed is said as disputed, with who says what. A legend is a topic only when the episode says it \
is one.
- At least {config.MIN_SCENE_IMAGES} different pictures that are likely public domain, CC0 or CC BY. Share-alike \
(CC BY-SA) pictures cannot be used and do not count.
- No pseudo-archaeology (aliens, Atlantis, lost super-civilisations), no recent tragedy, no gore.
Prefer a topic that is not sensitive (deaths, human remains, war, living religious practice, harm to animals).

Among those that pass, what counts most: how many people know the name; how strongly one line makes them doubt what \
they knew; an opening picture that is understood in a second without words; a clear feeling (awe, dread, outrage, \
delight); a reason to send it to one particular person; something that happens on screen."""

STRUCTURE_SYSTEM = "You turn topic research into structured proposals. Use only facts and sources present in the research."

# A page anyone can write is no serious source: these alone never carry an idea (rc93).
NOT_SERIOUS = ("wikipedia.org", "wikimedia.org", "wikidata.org", "wiktionary.org", "wikisource.org", "fandom.com",
               "reddit.com", "quora.com", "facebook.com", "instagram.com", "tiktok.com", "youtube.com", "youtu.be",
               "pinterest.com", "medium.com", "blogspot.com", "wordpress.com", "tumblr.com", "x.com", "twitter.com",
               "ancient-origins.net")


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:50]


_STOP = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "s", "its", "how", "why", "what", "that", "with",
         "for", "from", "ancient", "mystery", "lost", "secret", "great", "old", "year"}


@lru_cache(maxsize=4096)
def _key_words(title: str) -> frozenset[str]:
    words = re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower())
    return frozenset(w for w in words if w not in _STOP and not w.isdigit() and len(w) > 2)


_BITS: dict[tuple[str, int], int] = {}   # each letter's first, second, third... place in a title -> a bit of its own


@lru_cache(maxsize=4096)
def _letters(title: str) -> int:
    """A title's letters as bits: two titles share as many letters as `and` leaves bits."""
    bits, seen = 0, Counter[str]()
    for c in title:
        seen[c] += 1
        bits |= 1 << _BITS.setdefault((c, seen[c]), len(_BITS))
    return bits


def _may_read_alike(one: str, other: str) -> bool:
    """SequenceMatcher's two upper bounds of ratio(), by its own sums, without making one: the lengths, then the letters
    (rc97: a matcher for each of 150,000 pairs of titles took most of the Ideas page's 14 seconds)."""
    n = len(one) + len(other)
    if n and 2.0 * min(len(one), len(other)) / n < 0.75:
        return False
    return not n or 2.0 * (_letters(one) & _letters(other)).bit_count() / n >= 0.75


def near_duplicate(title: str, existing: list[str]) -> Optional[str]:
    """Returns the existing title this one duplicates (shared key words or very similar wording), if any."""
    new = _key_words(title)
    for other in existing:
        old = _key_words(other)
        shared = new & old
        if len(shared) >= 2 and len(shared) / min(len(new), len(old)) >= 0.5:
            return other
        low, second = title.lower(), other.lower()
        if _may_read_alike(low, second) and difflib.SequenceMatcher(None, low, second).ratio() >= 0.75:
            return other
    return None


def _bank() -> dict:
    from .topic_store import read_bank, transaction
    with transaction(BANK):
        return read_bank(BANK, strict=True)   # writers must have the shipped and local topics


def pending(db: PipelineDatabase) -> dict[str, dict]:
    return json.loads(db.get_setting(PENDING_KEY, "{}"))


def _normalize_id(tid: str) -> str:
    parts = tid.split("_", 1)
    return parts[1] if len(parts) > 1 and parts[0].isdigit() else tid


def _billed(ask, model: str = "", requests: int = 1):
    """A Gemini call of the idea search: on the billed key, so inside the monthly cap for heavy tasks and in llm_usage
    (free_llm.billed; before 2026-12-25 neither held). A spent cap is a refusal in its own words."""
    from . import free_llm
    from .operator_jobs import Refusal
    try:
        out = free_llm.billed(ask, "topic ideas", model=model, requests=requests)
        note_searched(model or config.GEMINI_MODEL)
        return out
    except free_llm.FreeQuotaUnavailable as e:
        refusal = Refusal(str(e))
        refusal.temporary = e.temporary   # calls under way that hold the rest of the cap: over in a minute
        raise refusal from e


def serious(source: Source) -> bool:
    from urllib.parse import urlparse
    host = (urlparse(str(source.url)).hostname or "").lower()
    return bool(host) and not any(host == site or host.endswith("." + site) for site in NOT_SERIOUS)


def unproven(p: TopicProposal) -> str:
    """Why an idea is not offered: what was looked up does not carry an episode. "" when it does."""
    from .idea_pool import SHORT_FACTS
    facts = {" ".join(f.split()).casefold() for f in p.key_facts if f.strip()}
    if len(facts) < SHORT_FACTS:
        return f"Only {len(facts)} facts were found; an episode needs {MIN_VERIFIED_FACTS}."
    if not any(serious(s) for s in p.sources):
        return "No serious source was found: Wikipedia alone is not enough."
    if not p.answer.strip():
        return "The facts do not answer its opening question."
    problems = intake_problems(p.model_dump(mode="json"))
    return "; ".join(problems)


def _wanted(db: PipelineDatabase, count: int, field: str, avoid: list[str], listed: list[dict[str, Any]]) -> str:
    """The search's request: how many, of which field, what the queue has much and little of, what never to repeat."""
    from .ideas import FIELDS, queue_regions
    regions = queue_regions(db) + Counter(str(i.get("region") or i.get("region_group")) for i in listed)
    spread = (f"All of the field \"{FIELDS[field]}\", from different regions." if field in FIELDS else
              "Spread them over different fields and different regions.")
    if regions:
        spread += (" The queue and the list have these regions already, with how many topics each: "
                   + ", ".join(f"{name} {n}" for name, n in regions.most_common())
                   + ". Prefer regions it has few or none of.")
    return (f"Find {count} new topics. {spread}\nDo not repeat or closely overlap these, which are made, queued, "
            "listed or turned down:\n" + "\n".join(f"- {t}" for t in avoid)
            + "\nFor each: the opening question and its answer, the facts with their sources, what is disputed, the "
              "location, why people would share it, and which pictures are likely free.")


def _about(idea: dict[str, Any]) -> str:
    """The request to look up one idea of the catalogue."""
    return (f"Look up one topic before it may become an episode: \"{idea['title']}\".\nIts opening question: "
            f"\"{idea['opening']}\"\nA place to start: {idea['source']}\nFind out whether the question rests on fact, "
            "and what the honest answer is. If the question is wrong or misleading but the topic holds, give a better "
            "question. If it fails a gate, say which and why. Then give: the opening question and its answer, the "
            "facts with their sources, what is disputed, the location, why people would share it, and which pictures "
            "are likely free.")


def _research(prompt: str, returns: str, schema: Any) -> tuple[Any, list[Source]]:
    """(the structured answer, the pages the search returned): one search and one structuring call, on the configured
    engine, Gemini behind it."""
    from . import free_llm, gemini
    from .operator_jobs import Refusal, checkpoint
    checkpoint()
    if not claude_available() and not gemini.available():
        raise Refusal("Neither ANTHROPIC_API_KEY nor GEMINI_API_KEY is configured.")
    notes, retrieved = None, None
    use_claude = free_llm.claude_engine()  # the configured engine decides; an Anthropic key alone does not
    if use_claude:
        try:
            notes, retrieved = research(RESEARCH_SYSTEM, prompt, web_search_uses=8, effort="medium")
        except Exception as e:
            log.warning("Claude research for proposals failed (%s); trying Gemini fallback.", e)
            if not gemini.available():
                raise
    checkpoint()
    if notes is None:
        if not gemini.available():
            raise Refusal("Gemini is not configured as fallback.")
        notes, retrieved = _billed(lambda: gemini.research(RESEARCH_SYSTEM, prompt),
                                   requests=free_llm.SEARCH_REQUESTS)
    if not retrieved:   # rc93: a page the model names from memory proves nothing (it was taken before)
        raise NotChecked("the search named no pages")
    # The notes retell web pages and the sources carry the pages' own titles: quoted material, inside this call's
    # fence, and an answer that repeats the mark is not used (src/prompt_fence.py; audit of rc103, security-1)
    mark = prompt_fence.new_token()
    struct_prompt = (
        prompt_fence.research_blocks("research", notes, format_sources(retrieved), mark) + "\n"
        f"{returns}"
        f"key_facts: {MIN_VERIFIED_FACTS} to 8 different facts (fewer when no more are proven), only what the research "
        "proves, hedged where sources "
        "disagree and saying who disagrees, at least one with a number, a scale or a contrast. answer: the answer to "
        "the hook in one or two sentences, only from key_facts, hedged as they are; empty when they do not answer it. "
        "hashtags: exactly 7, never #ReelsViral. "
        f"hook: a question of at most {config.HOOK_MAX_WORDS} words that key_facts answer, its number, scale, "
        f"contrast or question word within the first {config.HOOK_SIGNAL_WITHIN}. why_it_works: why people would share "
        "it, in at most 12 plain words. region_group: the broad geographic "
        "region. sensitivity: the reasons the subject needs care (deaths, human remains, war, living religious "
        "practice, animal harm), or an empty list after assessing none. "
        "image_queries: 2-4 Wikimedia Commons searches, the first the subject's bare name (no place or extra words), "
        "then its name in the local language or its official name where the research gives one. image_keywords: "
        "2-6 lowercase words or short phrases from the subject's own name, at least one of which must appear in a "
        "relevant image file title; never a word of its kind, culture, period, material or setting alone (temple, "
        "roman, bronze, park): those admit other subjects' photos. sources: only from retrieved_sources, every page "
        "that states one of the key facts, at least two from different sites when there are; Wikipedia may be one."
    )
    checkpoint()
    answered = None
    if use_claude:
        try:
            answered = structured_call(STRUCTURE_SYSTEM, struct_prompt, schema, effort="medium")
        except Exception as e:
            log.warning("Claude structured call failed (%s); trying Gemini fallback.", e)
            if not gemini.available():
                raise
    checkpoint()
    if answered is None:
        answered = _billed(lambda: gemini.structured(STRUCTURE_SYSTEM, struct_prompt, schema,
                                                     thinking="medium"))   # the effort the Claude path asks for
    checkpoint()
    return prompt_fence.check_reply(answered, mark), retrieved


def _tidy(p: TopicProposal, retrieved: list[Source]) -> None:
    """Only pages the search returned are its sources, and never the viral hashtag."""
    def _norm_url(u: str) -> str:
        return (u or "").strip().rstrip("/").lower().replace("http://", "https://")

    norm_retrieved = {_norm_url(s.url): s for s in retrieved if s and s.url}
    valid = []
    for s in (p.sources or []):
        if not s or not s.url:
            continue
        nu = _norm_url(s.url)
        if nu in norm_retrieved:
            valid.append(norm_retrieved[nu])
        elif any(nu.split("://")[-1] in r or r.split("://")[-1] in nu for r in norm_retrieved):
            valid.append(s)
    p.sources = valid
    p.hashtags = [tag for tag in p.hashtags if tag.casefold() != VIRAL_TAG]


@llm_task("topic_proposals")
def look_up(idea: dict[str, Any]) -> dict[str, Any]:
    """One idea of the catalogue looked up: a proposal as pending() keeps it, under the idea's own name, so the list,
    the pool and the bank know it as one. NotProven when its question does not hold. Writes nothing."""
    p, retrieved = _research(_about(idea), "Return the one topic. holds: whether the research shows that its question, "
                             "or a better one, rests on fact and passes every gate. problem: when it does not, why, in "
                             "one short plain sentence; else empty. ", LookedUp)
    p.title, p.slug = idea["title"], _slugify(idea["title"])
    _tidy(p, retrieved)
    if not p.holds:
        raise NotProven(" ".join(p.problem.split())[:200] or "Its question does not hold.")
    if why := unproven(p):
        raise NotProven(why)
    return p.model_dump(mode="json", exclude={"holds", "problem"})


@llm_task("topic_proposals")
def propose(db: PipelineDatabase, n: int = 3, field: str = "") -> list[TopicProposal]:
    """Searches for `n` new ideas (of `field`, an ideas.FIELDS key) and keeps them as candidates: each is proven
    before it is offered (idea_pool). The topic store's lock is taken for the write alone, so no page or tap waits for
    the minutes of a search (rc93)."""
    from . import ideas
    from .topic_store import transaction
    existing = [t["title"] for t in _bank()["topics"]] + [p["title"] for p in pending(db).values()]
    existing += [i["title"] for i in ideas.catalogue()] + list(ideas.decided(db))
    count = max(n + 2, 5)
    with watch_answered() as writers:
        answered, retrieved = _research(_wanted(db, count, field, list(dict.fromkeys(existing)), ideas.left(db)),
                                        f"Return {count} proposals. ", AssessedProposals)
    fresh: list[TopicProposal] = []
    with transaction(BANK):
        bank, store = _bank()["topics"], pending(db)
        taken = {_normalize_id(t["id"]) for t in bank} | {t["id"] for t in bank} | set(store)
        existing += [t["title"] for t in bank] + [p["title"] for p in store.values()]   # as they are now
        for p in answered.topics:
            p.slug = _slugify(p.slug or p.title)
            _tidy(p, retrieved)
            why = unproven(p)
            dup = near_duplicate(p.title, existing) or (p.title if p.slug in taken else None)
            if why or dup:
                log.info("Skipping proposal %s (%s).", p.slug, f"duplicate of '{dup}'" if dup else why)
                continue
            existing.append(p.title)
            taken.add(p.slug)
            store[p.slug] = p.model_dump(mode="json") | {"field": field, "writers": sorted(set(writers))}
            fresh.append(p)
            if len(fresh) >= n:
                break
        db.set_setting(PENDING_KEY, json.dumps(store))
    return fresh


SITE_THEME = "World Heritage Sites"   # the theme of a topic added with its inscribed site; none is claimed without


def added_hashtags(slug: str, site: bool) -> list[str]:
    """The hashtags a topic added by its title starts with: its name and the channel's, and the World Heritage ones
    when it was added with its inscribed site. Nothing else is known of it then (rc104: every added topic said
    #ancienthistory and #archaeology, a 1962 spy flight among them)."""
    return [f"#{slug[:20].replace('_', '')}", *(["#worldheritage", "#unesco"] if site else ["#history"]),
            "#relicandriddle"]


def added_record(by: str, via: str) -> dict[str, str]:
    """Where a topic came from, kept with it in the bank (shown on its review card)."""
    from datetime import datetime, timezone
    return {"by": by, "via": via, "at": datetime.now(timezone.utc).strftime("%Y-%m-%d")}


def origin_note(topic: dict) -> str:
    """The review card's line on where the topic came from, with the sensitivity chip under it for a sensitive
    topic (QF-73; both review cards show this note)."""
    added = topic.get("added") or {}
    chip = sensitivity_note(topic)
    chip = f"\n⚠️ {chip}" if chip else ""
    if not added:
        return "🗂 Topic origin: the original topic bank (added before origins were recorded)" + chip
    return f"🗂 Topic origin: {added.get('by', '?')}, {added.get('via', '?')}, {added.get('at', '?')}" + chip


def _subject_pages(p: TopicProposal) -> list[str]:
    """Where a proposal's subject page may be, in order (photo_queries.subject_page takes the first exact page): the
    English Wikipedia pages it cites, then its own photo searches, the first of which is the subject's bare name and
    the next its local or official name. Never its title: a display title ("Rust-Proof Iron Pillar of Delhi") names
    no page, and it was taken for one when no Wikipedia page was cited (rc87: 3 of 10 production topics)."""
    from urllib.parse import unquote, urlparse
    pages = []
    for source in p.sources:
        url = urlparse(str(source.url))
        if url.netloc.lower() in {"en.wikipedia.org", "en.m.wikipedia.org"} and url.path.startswith("/wiki/"):
            page = unquote(url.path.removeprefix("/wiki/")).replace("_", " ").strip()
            if page and ":" not in page:
                pages.append(page)
    return pages + list(p.image_queries)


def bank_topic(record: dict[str, Any], via: str = "") -> dict[str, Any]:
    """The bank's entry of a proposal. A hook that fails the opening rule is not passed on (QF-73): the writer opens
    from the facts instead."""
    p = TopicProposal.model_validate(record)
    return {
        "id": p.slug, "title": p.title, "sub_theme": p.sub_theme,
        "hook": p.hook if readiness({"hook": p.hook})["hook_passes"] else "",
        "location": p.location.model_dump(), "key_facts": p.key_facts,
        "meta_categories": ["History & Philosophy", "Travel & Culture"],
        "hashtags": [tag for tag in p.hashtags if tag.casefold() != VIRAL_TAG],
        "sources": [s.model_dump() for s in p.sources],
        "region_group": p.region_group or "unclassified", "sensitivity": list(p.sensitivity),
        "added": added_record("research proposal", via or f"approved in Telegram ({len(p.sources)} sources)"),
    }


def site_pinned(topic: dict[str, Any], engine: Any) -> dict[str, Any]:
    """`topic` with its World Heritage site decided as it joins the bank (location.unesco_id: the number, or None for
    none), as /add decides it: research reads the answer and never guesses another later, under whatever rule a later
    release has (unesco.match_topic), and a file can correct it. Left open while this computer holds no list to ask
    (`engine` is None): the network is not asked for one here."""
    if engine is None:
        return topic
    site = engine.match_topic(topic)
    return {**topic, "location": {**(topic.get("location") or {}), "unesco_id": site.id_number if site else None}}


def photo_spec(record: dict[str, Any]) -> dict[str, Any]:
    """A proposal's photo search spec (photo_queries.new_topic_spec: it asks Wikidata for the subject's names)."""
    from .photo_queries import new_topic_spec
    p = TopicProposal.model_validate(record)
    if p.image_queries and p.image_keywords:
        spec: dict[str, Any] = {"queries": p.image_queries, "keywords": [k.lower() for k in p.image_keywords]}
    else:
        from .shot_archetypes import decompose_topic_visuals
        decomp = decompose_topic_visuals(p.title, context_facts=p.key_facts)
        spec = {"queries": decomp["queries"], "keywords": decomp["keywords"],
                "archetypes": decomp.get("archetypes", {})}
    return new_topic_spec(spec, candidates=_subject_pages(p),
                          places=(p.location.city, p.location.region, p.location.country), city=p.location.city)


@serialized
def keep_spec(slug: str, spec: dict[str, Any] | None) -> bool:
    """Keeps an idea's photo search on this host before it is a topic (its pictures are looked for first), or takes
    it away (None) with an idea that is dropped. False if the topic now owns it."""
    from .topic_store import commit, read_queries
    bank = _bank()   # the caller's earlier check can predate a permanent addition
    if any(t["id"] == slug for t in bank["topics"]):
        return False
    queries = read_queries(QUERIES, strict=True)
    if spec is None:
        if slug not in queries:
            return True
        queries.pop(slug)
    else:
        queries[slug] = spec
    commit(BANK, QUERIES, bank, queries)
    return True


@serialized
def add_many(db: PipelineDatabase, slugs: list[str], via: str = "", allow: tuple[str, ...] = ()) -> list[str]:
    """The one way into the bank: adds proven ideas and their photo searches in one commit; returns the ids that joined
    now. One that is there already, or gone, is left out. Each passes the gate again here (idea_pool.gate), against the
    bank and the others added with it; one that does not is refused before anything is written (rc93). `allow`: the
    open questions you answered on its card."""
    from .idea_pool import gate, taken
    from .topic_store import commit, read_queries
    store, bank, queries = pending(db), _bank(), read_queries(QUERIES, strict=True)
    have = {t["id"] for t in bank["topics"]}
    take = [slug for slug in dict.fromkeys(slugs) if slug in store and slug not in have]
    known = taken(db)
    for slug in take:   # a refused one stays waiting
        if why := "; ".join(intake_problems(store[slug])) or gate(db, store[slug], allow, known):
            raise ValueError(f"{store[slug]['title']}: {why}. Nothing was added")
        known.near.append(store[slug]["title"])
    from .unesco import UNESCOEngine, held_sites
    engine = UNESCOEngine(sites=held) if take and (held := held_sites()) else None
    for slug in take:
        if slug not in queries:
            queries[slug] = photo_spec(store[slug])
        bank["topics"].append(site_pinned(bank_topic(store[slug], via), engine))
    if take:
        bank["total"] = len(bank["topics"])
        commit(BANK, QUERIES, bank, queries)
    db.set_setting(PENDING_KEY, json.dumps({k: v for k, v in store.items() if k not in {*take, *have}}))
    db._seed_topics_from_json()
    return take


def add(db: PipelineDatabase, slug: str) -> str:
    """One proven idea into the bank (add_many); a repeated tap finds the same topic."""
    if not add_many(db, [slug]) and not any(t["id"] == slug for t in _bank()["topics"]):
        raise ValueError(f"No pending proposal '{slug}'.")
    return slug


@serialized
def take_back(db: PipelineDatabase, records: dict[str, dict[str, Any]]) -> list[str]:
    """Undo of add_many: the topics nobody touched since (queued, never run, not moved) leave the queue and wait as
    before. Returns their ids. The bank goes first, so an interrupted Undo leaves a topic whole or out, never a
    half-known one."""
    from .topic_store import commit, read_queries
    with db._conn() as conn:
        free = [slug for slug in records if conn.execute(
            "SELECT 1 FROM topics WHERE id = ? AND status = 'queued' AND last_run_id IS NULL AND times_published = 0 "
            "AND COALESCE(priority, 0) = 0 AND NOT EXISTS (SELECT 1 FROM runs WHERE topic_id = topics.id)",
            (slug,)).fetchone()]
    if not free:
        return []
    bank, store = _bank(), pending(db)
    bank["topics"] = [t for t in bank["topics"] if t["id"] not in free]
    bank["total"] = len(bank["topics"])
    db.set_setting(PENDING_KEY, json.dumps(store | {slug: records[slug] for slug in free}))
    commit(BANK, QUERIES, bank, read_queries(QUERIES, strict=True))
    with db._conn() as conn:
        conn.executemany("DELETE FROM topics WHERE id = ? AND status = 'queued' AND last_run_id IS NULL",
                         [(slug,) for slug in free])
    return free


@serialized
def set_subject_page(topic_id: str, page: str, found: dict, previous: dict | None = None) -> dict:
    """Stores the subject page the operator named for a topic of this host (/photos N subject, rc87) in its photo
    search spec, and returns the spec. `found`: the page's photo_queries.subject_names answer, asked before (never
    under the topic store's lock); `previous`: the earlier page's, for a spec that has no record of what that page
    put in (photo_queries.with_subject_page). A topic whose searches ship with the release is refused: a release's
    spec is the release's (topic_store.read_queries), so the change would not hold."""
    from .photo_queries import with_subject_page
    from .topic_store import commit, read_queries, shipped_ids
    if topic_id in shipped_ids(QUERIES):
        raise ValueError("This topic's photo searches come with the release, so its subject page is set there")
    queries = read_queries(QUERIES, strict=True)
    if not isinstance(queries.get(topic_id), dict):
        raise ValueError("This topic has no photo searches yet: upload your own photos")
    bank = _bank()
    location = next((t.get("location") or {} for t in bank.get("topics", []) if t.get("id") == topic_id), {})
    places = tuple(str(location.get(k) or "") for k in ("city", "region", "country"))
    queries[topic_id] = with_subject_page(queries[topic_id], page, found, places=places, city=places[0],
                                          previous=previous)
    commit(BANK, QUERIES, bank, queries)
    return queries[topic_id]


@serialized
def file(db: PipelineDatabase, record: dict[str, Any], was: str = "") -> None:
    """Keeps a proven idea among the waiting ones, in the place of the candidate it `was`."""
    store = pending(db)
    store.pop(was, None)
    db.set_setting(PENDING_KEY, json.dumps(store | {record["slug"]: record}))


@serialized
def discard(db: PipelineDatabase, *slugs: str) -> list[str]:
    """Takes waiting ideas away; returns their titles."""
    store = pending(db)
    gone = [store.pop(slug)["title"] for slug in slugs if slug in store]
    if gone:
        db.set_setting(PENDING_KEY, json.dumps(store))
    return gone


@serialized
def leave_out(db: PipelineDatabase, slug: str, out: bool) -> None:
    """Whether Add all and Keep the queue full pass over a waiting idea."""
    store = pending(db)
    if slug in store:
        store[slug]["out"] = out
        db.set_setting(PENDING_KEY, json.dumps(store))


def skip(db: PipelineDatabase, slug: str) -> None:
    """Not for us: the waiting idea goes, and no card or search brings it again (ideas.decide). What it had (its record,
    its photo search, its pictures) is kept until the next one goes: bring_back (rc103)."""
    from .idea_pool import remove_pictures
    from .ideas import NOT_FOR_US, decide
    record, before = pending(db).get(slug), str(_put_away(db).get("slug") or "")
    for title in discard(db, slug):
        decide(db, title, NOT_FOR_US)
        db.set_setting(PUT_AWAY, json.dumps({"slug": slug, "record": record}))
        if before and before != slug and before not in pending(db) and not db.get_topic_by_id(before):
            if keep_spec(before, None) is not False:
                remove_pictures(db, before)


PUT_AWAY = "topic-put-away"   # {"slug", "record"} of the last idea that was not for us


def _put_away(db: PipelineDatabase) -> dict[str, Any]:
    try:
        kept = json.loads(db.get_setting(PUT_AWAY) or "{}")
    except ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


def bring_back(db: PipelineDatabase, slug: str) -> str:
    """The Undo of the last `skip`: the idea waits for your word again, with all it had. Its title, "" if it cannot."""
    from .ideas import decide
    kept = _put_away(db)
    if not slug or kept.get("slug") != slug or db.get_topic_by_id(slug) or not _return(db, slug, kept["record"]):
        return ""
    db.set_setting(PUT_AWAY, "")
    decide(db, kept["record"]["title"], None)
    return str(kept["record"]["title"])


@serialized
def _return(db: PipelineDatabase, slug: str, record: dict[str, Any]) -> bool:
    store = pending(db)
    if slug in store:
        return False
    db.set_setting(PENDING_KEY, json.dumps({slug: record, **store}))   # where it stood: first
    return True


def proposal_text(p: TopicProposal) -> str:
    e = html.escape
    facts = "\n".join(f"• {e(f)}" for f in p.key_facts)
    answer = f"💡 {e(p.answer.strip())}\n\n" if p.answer.strip() else ""
    loc = ", ".join(x for x in (p.location.name, p.location.country) if x)
    src = "\n".join(f"📚 {e(s.url)}" for s in p.sources[:3])
    # QF-73: before Add, the card says whether the hook passes the opening rule, whether a concrete fact exists,
    # and why the subject needs care
    ready = readiness({"hook": p.hook, "key_facts": p.key_facts})
    chip = ("Sensitivity not assessed by the research step: it counts as sensitive (a clear day from other "
            "sensitive topics) until its sensitivity is set in the topic bank" if UNASSESSED in p.sensitivity
            else sensitivity_note(p.model_dump()))
    from .script_engine import HOOK_PROBLEM, hook_problems
    why = ((hook_problems(p.hook) or [""])[0].removeprefix(HOOK_PROBLEM).split(";")[0].rstrip(".")
           if p.hook.strip() else "none given")
    checks = ("✅ Hook passes the opening rule" if ready["hook_passes"]
              else f"ℹ️ Suggested hook not used ({why[:120]}): the writer writes the opening from the verified "
                   "facts and checks it against the rule") + "\n" + (
        "✅ A key fact carries a number, a scale or a contrast" if ready["concrete_fact"]
        else "⚠️ No concrete fact (a number, a scale or a contrast): its first run relies on research to find one")
    if not any(serious(s) for s in p.sources):   # one that waited since before rc93
        checks += "\n⚠️ No serious source: Wikipedia alone is not enough"
    from .telegram_bot import safe_html_truncate
    return safe_html_truncate(
        f"<b>{e(p.title)}</b>\n<i>“{e(p.hook)}”</i>\n\n{answer}💬 {e(p.why_it_works)}\n\n"
        f"📍 {e(loc)} · {e(p.sub_theme)}\n" + (f"⚠️ {e(chip)}\n" if chip else "🟢 Not sensitive\n") + f"{e(checks)}\n\n"
        f"<blockquote expandable><b>Verified facts</b>\n{facts}\n\n{src}</blockquote>", 3500)
