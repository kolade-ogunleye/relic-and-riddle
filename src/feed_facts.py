"""
src/feed_facts.py
=================
Corrected facts and second sources for the daily Facebook posts (coordinator, 2026-12-28): data/feed_facts.json, laid
over an episode's fact sheet in memory. The sheet's file and its signed records are never touched, and nothing but the
text posts and photo cards reads this.

  {"topic", "was"}     the topic and the sheet's exact statement. A sheet that reads otherwise switches the entry off
  use true             "statement" takes its place, resting on "sources": each with its "url", "publisher", "tier" and
                       "why" that tier, and the exact "passage" of the page it rests on (at most PASSAGE_WORDS words,
                       one a source). "keep_evidence": the sheet's own quotes still stand beside them
  use false            the fact is not told, "why" says for what reason
  correction true      a Reel that told the old wording may be corrected openly (fb_text_post.CORRECTION)

Tier 1: peer-reviewed journals, universities, state geological or heritage bodies, museums. Tier 2: specialist magazines
and named experts' own pages. One tier-1 source or two of tier 2 on different sites carry a statement. An entry that
breaks a rule withholds its fact.
"""
from __future__ import annotations

import json
from typing import Any

PASSAGE_WORDS = 14


class FactsUnreadable(ValueError):
    """data/feed_facts.json cannot be read: nobody can tell which facts must not be told, so no episode is told."""
    source = "data/feed_facts.json (no episode is told until it reads again; the dates go on)"


def entries() -> list[dict[str, Any]]:
    from . import config
    try:
        read = json.loads((config.DATA_DIR / "feed_facts.json").read_text(encoding="utf-8"))["entries"]
        return [{**e, "topic": e["topic"], "was": e["was"], "use": e["use"]} for e in read]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise FactsUnreadable(f"{type(e).__name__}: {e}") from e


def problem(entry: dict[str, Any]) -> str:
    """Why an entry's statement may not be told, or ""."""
    from .anniversaries import site
    if entry["use"] is not True:
        return str(entry.get("why") or "it is not to be used")
    if not str(entry.get("statement") or "").strip():
        return "it has no statement"
    sources = entry.get("sources") or []
    for s in sources:
        if not all(str(s.get(k) or "").strip() for k in ("url", "publisher", "why", "passage")):
            return "a source needs its address, publisher, passage and the reason of its tier"
        if s.get("tier") not in (1, 2, 3) or len(str(s["passage"]).split()) > PASSAGE_WORDS:
            return f"a source needs a tier and a passage of at most {PASSAGE_WORDS} words"
    if len({s["url"] for s in sources}) != len(sources):
        return "one passage a source"
    if any(s["tier"] == 1 for s in sources) or len({site(s["url"]) for s in sources if s["tier"] == 2}) >= 2:
        return ""
    return "it needs one tier-1 source or two of tier 2 on different sites"


def _laid(fact: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    evidence = [{"url": s["url"], "tier": s["tier"], "quote": s["passage"]} for s in entry["sources"]]
    if entry.get("keep_evidence"):
        evidence += list(fact.get("evidence") or [])
    return {**fact, "statement": entry["statement"], "disputed": False, "hedge": "", "evidence": evidence,
            "was": entry["was"], "correction": entry.get("correction") is True}


def over(topic_id: str, sheet: dict[str, Any]) -> dict[str, Any]:
    """The sheet as the daily posts tell it: its corrected facts in place of the old ones, those not to be told left
    out."""
    from . import feed_faults
    mine = {e["was"]: e for e in entries() if e["topic"] == topic_id}
    facts, sources = [], list(sheet.get("sources") or [])
    for f in sheet.get("facts") or []:
        entry = mine.get(str(f.get("statement") or ""))
        if entry is None:
            facts.append(f)
        elif why := problem(entry):
            if entry["use"] is not False:
                feed_faults.note(f"the corrected fact {f.get('id')} of {topic_id}", ValueError(why))
        else:
            facts.append(_laid(f, entry))
            # the shape fb_text_post.publisher reads a name from, whatever words the name has
            sources += [{"title": f"Source ({s['publisher']}): page", "url": s["url"]} for s in entry["sources"]]
    return {**sheet, "facts": facts, "sources": sources}


def as_it_was(sheet: dict[str, Any]) -> dict[str, Any]:
    """The laid-over facts of `sheet` in their old words: what a Reel or an earlier post may have told already."""
    return {**sheet, "facts": [{**f, "statement": f["was"]} for f in sheet.get("facts") or [] if f.get("was")]}
