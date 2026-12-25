"""
src/topic_proposer.py
=====================
Keeps the topic queue full. Claude researches new topics that fit the niche and don't
duplicate the bank; each proposal waits for a human "Add" before it joins the bank.

  propose()   research + structured proposals (sources limited to URLs the search returned)
  add()       appends an approved proposal to topic_bank.json and image_queries.json,
              then syncs the database
"""

import difflib
import html
import json
import logging
import re
import unicodedata
from typing import Optional

from . import config
from .config import TOPICS_DIR
from .topic_store import serialized
from .db import PipelineDatabase
from .llm import claude_available, format_sources, research, structured_call, task as llm_task
from .models import TopicProposal, TopicProposals
from .topic_policy import UNASSESSED, VIRAL_TAG, intake_problems, readiness, sensitivity_note


class AssessedProposal(TopicProposal):
    """The proposal the research model returns: its region and sensitivity are required in the call's schema, so
    every proposal comes assessed (an optional field with a default was left out, and every card said "assessment
    pending": batch 2026-12-09). A stored proposal without them still counts as unassessed (TopicProposal)."""
    region_group: str
    sensitivity: list[str]


class AssessedProposals(TopicProposals):
    topics: list[AssessedProposal]

log = logging.getLogger(__name__)

PENDING_KEY = "topic_proposals_pending"
BANK = TOPICS_DIR / "topic_bank.json"
QUERIES = TOPICS_DIR / "image_queries.json"

RESEARCH_SYSTEM = """You find topics for a channel of 45-second documentary Reels in the niche "Historical Curiosities & Ancient Marvels": real places, objects, feats of engineering and strange-but-true events. Good topics have a concrete, surprising hook that is TRUE, well-documented facts from reliable sources, an honest open question or remarkable detail, and openly licensed images likely to exist on Wikimedia Commons. Avoid pseudo-archaeology (aliens, Atlantis, lost super-civilisations), recent tragedies, and topics where the popular story is mostly myth unless the myth-busting is the story."""

STRUCTURE_SYSTEM = "You turn topic research into structured proposals. Use only facts and sources present in the research."


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:50]


_STOP = {"the", "a", "an", "of", "and", "in", "on", "at", "to", "s", "its", "how", "why", "what", "that", "with",
         "for", "from", "ancient", "mystery", "lost", "secret", "great", "old", "year"}


def _key_words(title: str) -> set:
    words = re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower())
    return {w for w in words if w not in _STOP and not w.isdigit() and len(w) > 2}


def near_duplicate(title: str, existing: list[str]) -> Optional[str]:
    """Returns the existing title this one duplicates (shared key words or very similar wording), if any."""
    new = _key_words(title)
    for other in existing:
        old = _key_words(other)
        shared = new & old
        if len(shared) >= 2 and len(shared) / min(len(new), len(old)) >= 0.5:
            return other
        if difflib.SequenceMatcher(None, title.lower(), other.lower()).ratio() >= 0.75:
            return other
    return None


def _bank() -> dict:
    from .topic_store import read_bank, transaction
    with transaction(BANK):
        return read_bank(BANK)   # the shipped bank with this host's own topics (QF-111)


def pending(db: PipelineDatabase) -> dict[str, dict]:
    return json.loads(db.get_setting(PENDING_KEY, "{}"))


def _normalize_id(tid: str) -> str:
    parts = tid.split("_", 1)
    return parts[1] if len(parts) > 1 and parts[0].isdigit() else tid


@serialized
@llm_task("topic_proposals")
def _billed(ask):
    """A Gemini call of the idea search: on the billed key, so inside the monthly cap for heavy tasks and in llm_usage
    (free_llm.billed; before 2026-12-25 neither held). A spent cap is a refusal in its own words."""
    from . import free_llm
    from .operator_jobs import Refusal
    try:
        return free_llm.billed(ask, "topic ideas")
    except free_llm.FreeQuotaUnavailable as e:
        raise Refusal(str(e)) from e


def propose(db: PipelineDatabase, n: int = 3) -> list[TopicProposal]:
    from .operator_jobs import Refusal, checkpoint
    checkpoint()
    from . import gemini
    if not claude_available() and not gemini.available():
        raise Refusal("Neither ANTHROPIC_API_KEY nor GEMINI_API_KEY is configured.")
    existing = [t["title"] for t in _bank()["topics"]] + [p["title"] for p in pending(db).values()]
    candidate_count = max(n + 2, 5)
    prompt = (f"Find {candidate_count} new topics. Do not repeat or closely overlap these existing topics:\n"
              + "\n".join(f"- {t}" for t in existing)
              + "\nFor each: the core facts with sources, a true hook, location, why it would hold viewers, "
                "and whether Wikimedia Commons is likely to have openly licensed images of it.")

    notes, retrieved = None, None
    from . import free_llm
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
        notes, retrieved = _billed(lambda: gemini.research(RESEARCH_SYSTEM, prompt))

    sources_instruction = (
        "sources: only from retrieved_sources."
        if retrieved
        else "sources: provide 1-3 reliable public reference URLs for each topic (e.g. Wikipedia, museum, or academic sources)."
    )

    struct_prompt = (
        f"<research>\n{notes}\n</research>\n<retrieved_sources>\n{format_sources(retrieved)}\n</retrieved_sources>\n"
        f"Return {candidate_count} proposals. key_facts: exactly 5, hedged where sources disagree, at least one with a "
        "number, a scale or a contrast. hashtags: exactly 7, never #ReelsViral. "
        f"hook: a question or a stark verified claim of at most {config.HOOK_MAX_WORDS} words, its number, scale, "
        f"contrast or question within the first {config.HOOK_SIGNAL_WITHIN}. region_group: the broad geographic "
        "region. sensitivity: the reasons the subject needs care (deaths, human remains, war, living religious "
        "practice, animal harm), or an empty list after assessing none. "
        "image_queries: 2-4 Wikimedia Commons searches, the first the subject's bare name (no place or extra words), "
        "then its name in the local language or its official name where the research gives one. image_keywords: "
        "2-6 lowercase words or short phrases from the subject's own name, at least one of which must appear in a "
        "relevant image file title; never a word of its kind, culture, period, material or setting alone (temple, "
        f"roman, bronze, park): those admit other subjects' photos. {sources_instruction}"
    )
    checkpoint()
    proposals = None
    if use_claude:
        try:
            proposals = structured_call(STRUCTURE_SYSTEM, struct_prompt, AssessedProposals, effort="medium")
        except Exception as e:
            log.warning("Claude structured call failed (%s); trying Gemini fallback.", e)
            if not gemini.available():
                raise
    checkpoint()
    if proposals is None:
        proposals = _billed(lambda: gemini.structured(STRUCTURE_SYSTEM, struct_prompt, AssessedProposals,
                                                      thinking="medium"))   # the effort the Claude path asks for (QF-99)
    def _norm_url(u: str) -> str:
        return (u or "").strip().rstrip("/").lower().replace("http://", "https://")

    norm_retrieved = {_norm_url(s.url): s for s in retrieved if s and s.url}
    store = pending(db)
    taken = {_normalize_id(t["id"]) for t in _bank()["topics"]} | {t["id"] for t in _bank()["topics"]} | set(store)
    fresh = []
    for p in proposals.topics:
        p.slug = _slugify(p.slug or p.title)
        valid_sources = []
        if retrieved:
            for s in (p.sources or []):
                if not s or not s.url:
                    continue
                nu = _norm_url(s.url)
                if nu in norm_retrieved:
                    valid_sources.append(norm_retrieved[nu])
                elif any(nu.split("://")[-1] in r or r.split("://")[-1] in nu for r in norm_retrieved):
                    valid_sources.append(s)
        else:
            valid_sources = [s for s in (p.sources or []) if s and s.url]
        p.sources = valid_sources
        p.hashtags = [tag for tag in p.hashtags if tag.casefold() != VIRAL_TAG]

        dup = near_duplicate(p.title, existing)
        if intake_problems(p.model_dump(mode="json")) or p.slug in taken or len(p.key_facts) < 3 or dup:
            log.info("Skipping proposal %s (no verified source, duplicate%s, or too thin).", p.slug,
                     f" of '{dup}'" if dup else "")
            continue
        existing.append(p.title)
        taken.add(p.slug)
        store[p.slug] = p.model_dump()
        fresh.append(p)
        if len(fresh) >= n:
            break
    checkpoint()
    db.set_setting(PENDING_KEY, json.dumps(store))
    return fresh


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


@serialized
def add(db: PipelineDatabase, slug: str) -> str:
    """Appends an approved proposal to the bank and its image searches."""
    store = pending(db)
    if any(t["id"] == slug for t in _bank().get("topics", [])):
        db._seed_topics_from_json()
        store.pop(slug, None)
        db.set_setting(PENDING_KEY, json.dumps(store))
        return slug
    if slug not in store:
        raise ValueError(f"No pending proposal '{slug}'.")
    p = TopicProposal.model_validate(store[slug])
    problems = intake_problems(p.model_dump(mode="json"))
    if problems:   # refused before anything is written; the proposal stays waiting
        raise ValueError("; ".join(problems))
    store.pop(slug)
    bank = _bank()
    topic_id = p.slug
    bank["topics"].append({
        # A hook that fails the opening rule is not passed on (QF-73): the writer opens from the facts instead.
        "id": topic_id, "title": p.title, "sub_theme": p.sub_theme,
        "hook": p.hook if readiness({"hook": p.hook})["hook_passes"] else "",
        "location": p.location.model_dump(), "key_facts": p.key_facts,
        "meta_categories": ["History & Philosophy", "Travel & Culture"],
        "hashtags": [tag for tag in p.hashtags if tag.casefold() != VIRAL_TAG],
        "sources": [s.model_dump() for s in p.sources],
        "region_group": p.region_group or "unclassified", "sensitivity": list(p.sensitivity),
        "added": added_record("research proposal", f"approved in Telegram ({len(p.sources)} sources)"),
    })
    bank["total"] = len(bank["topics"])
    from .topic_store import read_queries
    queries = read_queries(QUERIES)
    if p.image_queries and p.image_keywords:
        queries[topic_id] = {"queries": p.image_queries, "keywords": [k.lower() for k in p.image_keywords]}
    else:
        from .shot_archetypes import decompose_topic_visuals
        decomp = decompose_topic_visuals(p.title, context_facts=p.key_facts)
        queries[topic_id] = {
            "queries": decomp["queries"],
            "keywords": decomp["keywords"],
            "archetypes": decomp.get("archetypes", {}),
        }
    from .photo_queries import new_topic_spec
    queries[topic_id] = new_topic_spec(queries[topic_id], candidates=_subject_pages(p),
                                       places=(p.location.city, p.location.region, p.location.country),
                                       city=p.location.city)
    from .topic_store import commit
    commit(BANK, QUERIES, bank, queries)
    db.set_setting(PENDING_KEY, json.dumps(store))
    db._seed_topics_from_json()
    return topic_id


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
    queries = read_queries(QUERIES)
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
def skip(db: PipelineDatabase, slug: str) -> None:
    store = pending(db)
    store.pop(slug, None)
    db.set_setting(PENDING_KEY, json.dumps(store))


def proposal_text(p: TopicProposal) -> str:
    e = html.escape
    facts = "\n".join(f"• {e(f)}" for f in p.key_facts)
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
    return (f"<b>{e(p.title)}</b>\n📍 {e(loc)} · {e(p.sub_theme)}\n"
            + (f"⚠️ {e(chip)}\n" if chip else "") + f"{e(checks)}\n\n"
            f"<i>\"{e(p.hook)}\"</i>\n\n"
            f"<blockquote expandable><b>Verified facts</b>\n{facts}\n\n"
            f"<b>Why it works</b>: {e(p.why_it_works)}\n\n"
            f"{src}</blockquote>")[:4000]
