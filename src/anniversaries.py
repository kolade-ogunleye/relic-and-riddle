"""The anniversary calendar: verified day-precision dates per topic, read by topic selection, the topic cards and the
"on this day" (F5) text posts.

Each bank topic may carry `anniversaries`, a list of records written by scripts/seed_anniversaries.py and curated by
hand:

    {"event": "...", "month_day": "06-30", "year": 1908, "source": "https://...", "verified": true,
     "how": "...", "conflict": "", "use": "reel"}

A record is used only when it is verified and carries no conflict (`usable`): at least two independent sources
(distinct sites: a fact-sheet evidence URL, Wikidata, the item's own Wikipedia article, another evidence URL) give the
same day, month and year (lander ruling, 2026-12-05: one source is never enough, however good). A disagreement
between sources is recorded in `conflict` and the date is never used. Heritage-listing and other designation dates
are excluded by rule (they drew no attention on the day, decisions/TREND-SIGNALS-CHECK-2026-12-05). `use` is "reel"
for the topic's own event (the date its Wikidata item gives as its point in time, discovery or start), which brings
the topic forward 7-14 days ahead and books its approved Reel for the day itself (topic_policy.next_safe_slot), and
"text" for a side date, which only feeds an F5 text post; "skip" is a date curated out, with a `note`.

Everything here is offline; only the seeding script reads Wikidata and Wikipedia.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from . import config

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
USES = ("reel", "text", "skip")   # skip: verified but not worth an "on this day" post (curation, with a note)
POSTABLE = ("reel", "text")
GREGORIAN = "http://www.wikidata.org/entity/Q1985727"
DAY_PRECISION = 11
HERITAGE_PROPERTY = "P1435"   # heritage designation: every date inside its statements is excluded by rule
SIGNIFICANT_EVENT = "P793"
# Wikidata properties whose day-precision value on the topic's own item dates its event, with the phrase a label uses.
EVENT_PROPERTIES = {
    "P585": "the event", "P575": "the discovery", "P571": "the founding", "P580": "the start", "P582": "the end",
    "P577": "the publication", "P1619": "the official opening", "P746": "the disappearance",
}
# Of those, the ones that date the topic's own event (a Reel anniversary). P571 (inception) is not one: on a site or
# a park it is a founding or designation date. P577/P582/P746 stay side dates too.
OWN_EVENT_PROPERTIES = ("P585", "P575", "P580", "P1619")
# A designation, not an event: a significant event (P793) naming one, or an inception (P571) of an item that is one
# (a park, a reserve). Their dates join the heritage listings, excluded by rule.
DESIGNATION = re.compile(r"heritage|national park|nature reserve|protected area|biosphere|ramsar|inscri|designat"
                         r"|\blisted\b|\bin danger\b", re.I)
WIKIMEDIA_SITES = ("wikipedia.org", "wikidata.org", "wikimedia.org", "wikisource.org", "wikivoyage.org",
                   "wiktionary.org", "wikiquote.org", "wikibooks.org", "wikinews.org", "wikiversity.org",
                   "mediawiki.org")
REFERENCE_URL, STATED_IN = "P854", "P248"
NEARBY_DAYS = 7   # Wikidata and a fact sheet giving days this close in the same year disagree on one event
# A source may be in another language: Russian month names (genitive, as a date writes them) are read day-first too.
_RUSSIAN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
            "ноября", "декабря")
MONTH_INDEX = {name: i + 1 for names in (MONTHS, _RUSSIAN) for i, name in enumerate(names)}
_MONTH = "|".join(MONTHS)
_ANY_MONTH = "|".join(MONTH_INDEX)
_DATE = re.compile(
    rf"\b(?:(?P<d1>\d{{1,2}})\s+(?P<m1>{_ANY_MONTH})(?:\s*(?P<b1>\[[^\]]{{0,40}}\]))?,?\s+(?P<y1>\d{{3,4}})"
    rf"|(?P<m2>{_MONTH})\s+(?P<d2>\d{{1,2}})(?:\s*(?P<b2>\[[^\]]{{0,40}}\]))?,?\s+(?P<y2>\d{{3,4}}))"
    r"(?!\s*(?:(?:г\.|года)\s*)?(?:BC\b|BCE\b|B\.C\.|до\s*н\.\s*э\.))(?!\d)")
# "1 or 2 February", "1-2 March", "1 или 2 июля", "1 и 2 июля", "с 1 по 2 июля", "1 либо 2 июля": one of two days
_EITHER = re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\s*(?:or|and|to|или|либо|и|по|-|\u2013|\u2014|/)\s*$")
# An Old Style (Julian) marker: "17 июня [ст. ст.] 1908", "17 June 1908 (O.S.)", "по старому стилю"
_JULIAN = re.compile(r"(?:по\s+)?ст\.\s*ст\.|по\s+старому\s+стилю|\bO\.\s*S\.|\bold\s+style\b", re.I)
_JULIAN_AFTER = re.compile(r"\s*(?:г\.|года)?\s*[(\[,]?\s*(?:(?:по\s+)?ст\.\s*ст\.|по\s+старому\s+стилю|O\.\s*S\.|"
                           r"old\s+style)", re.I)


# ------------------------------------------------------------------ reading dates from text

def dates_in(text: str, uncertain: bool = False) -> list[tuple[int, int, int]]:
    """Every full Gregorian-style date (year, month, day) written out in `text` ("30 June 1908", "June 30, 1908",
    "30 June [O.S. 17 June] 1908"); a BC year is not one, and an impossible day is skipped. A day given as one of
    two ("1 or 2 February 1959", "1-2 February 1959", "1 или 2 июля", "с 1 по 2 июля") is uncertain: left out, or
    the only ones with `uncertain`. A day marked Old Style (Julian: "17 июня [ст. ст.] 1908", "(O.S.)" after it) is
    never read, as Wikidata's Julian days are skipped: no conversion is guessed."""
    text = str(text or "")
    found = []
    for m in _DATE.finditer(text):
        day, month, year = (m["d1"], m["m1"], m["y1"]) if m["d1"] else (m["d2"], m["m2"], m["y2"])
        bracket = m["b1"] or m["b2"] or ""
        if (bracket and _JULIAN.search(bracket) and not day_months_in(bracket)) or _JULIAN_AFTER.match(text, m.end()):
            continue   # the bracket marks this day Old Style ("[O.S. 17 June]" instead names the other day)
        y, mo, d = int(year), MONTH_INDEX[month], int(day)
        either = bool(m["d1"]) and bool(_EITHER.search(text[max(0, m.start() - 16):m.start()]))
        if _valid(y, mo, d) and either == uncertain:
            found.append((y, mo, d))
    return found


def day_months_in(text: str) -> set[tuple[int, int]]:
    """(month, day) of every day-and-month mention in `text`, with or without a year."""
    out = set()
    for m in re.finditer(rf"\b(\d{{1,2}})\s+({_ANY_MONTH})\b|\b({_MONTH})\s+(\d{{1,2}})\b(?!\d)", str(text or "")):
        day, month = (m[1], m[2]) if m[1] else (m[4], m[3])
        out.add((MONTH_INDEX[month], int(day)))
    return out


def _valid(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


# ------------------------------------------------------------------ candidates from the two sources

def wikidata_candidates(entity: dict[str, Any], event_labels: dict[str, str] | None = None) -> dict[str, list]:
    """{"candidates": [...], "heritage": [...], "skipped": [...]} of an item's day-precision dates. Candidates are main
    values of EVENT_PROPERTIES and the dates on its significant-event (P793) statements; every date inside a
    heritage-designation statement, a P793 event naming a designation (DESIGNATION: "World Heritage in Danger") and
    the inception of a designated item (a national park) go to "heritage" (excluded by rule); a Julian-calendar day
    goes to "skipped"
    (no conversion is guessed). Other qualifier dates (image dates, list memberships, update stamps) are not events."""
    qid = entity.get("id", "")
    label = ((entity.get("labels") or {}).get("en") or {}).get("value") or qid
    out: dict[str, list] = {"candidates": [], "heritage": [], "skipped": []}

    def add(snak, prop, event, bucket=None, refs=()):
        value = ((snak or {}).get("datavalue") or {}).get("value")
        if not isinstance(value, dict) or value.get("precision") != DAY_PRECISION:
            return
        m = re.match(r"^\+(\d{1,4})-(\d\d)-(\d\d)T", str(value.get("time") or ""))
        if not m or not _valid(int(m[1]), int(m[2]), int(m[3])):
            return
        item = {"source": "wikidata", "property": prop, "year": int(m[1]), "month": int(m[2]), "day": int(m[3]),
                "url": f"https://www.wikidata.org/wiki/{qid}#{prop}", "event": event, "item": label,
                "refs": list(refs)}
        if bucket is not None:
            bucket.append(item)
        elif value.get("calendarmodel") != GREGORIAN:
            out["skipped"].append(dict(item, reason="not a Gregorian-calendar date"))
        else:
            out["candidates"].append(item)

    for prop, statements in (entity.get("claims") or {}).items():
        for st in statements or []:
            if st.get("rank") == "deprecated":
                continue
            if prop == HERITAGE_PROPERTY:
                for q, snaks in (st.get("qualifiers") or {}).items():
                    for snak in snaks:
                        add(snak, f"{prop}>{q}", "heritage listing", out["heritage"])
            elif prop in EVENT_PROPERTIES:
                designation = prop == "P571" and DESIGNATION.search(label)
                add(st.get("mainsnak"), prop, f"{label}: {EVENT_PROPERTIES[prop]}",
                    out["heritage"] if designation else None, statement_refs(st, event_labels))
            elif prop == SIGNIFICANT_EVENT:
                target = (((st.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}).get("id", "")
                name = (event_labels or {}).get(target) or target
                for q in ("P585", "P580"):
                    for snak in (st.get("qualifiers") or {}).get(q) or []:
                        add(snak, f"{prop}>{q}", f"{label}: {name}",
                            out["heritage"] if DESIGNATION.search(name) else None, statement_refs(st, event_labels))
    return out


def statement_refs(statement: dict[str, Any], labels: dict[str, str] | None = None) -> list[dict[str, str]]:
    """The references of a Wikidata statement: each reference URL (P854) and each stated-in item (P248, with its
    English label from `labels`). An "imported from Wikimedia project" (P143) reference names no source: left out."""
    out: list[dict[str, str]] = []
    for ref in statement.get("references") or []:
        snaks = ref.get("snaks") or {}
        for snak in snaks.get(REFERENCE_URL) or []:
            value = (snak.get("datavalue") or {}).get("value")
            if isinstance(value, str):
                out.append({"url": value})
        for snak in snaks.get(STATED_IN) or []:
            target = ((snak.get("datavalue") or {}).get("value") or {}).get("id", "")
            if target:
                out.append({"stated_in": target, "label": (labels or {}).get(target, "")})
    return out


def independent_references(refs: Iterable[dict[str, str]]) -> list[str]:
    """The provenance keys of the references outside Wikimedia (lander ruling N1, 2026-12-05): a reference URL's site
    unless it is a Wikimedia project, or "stated in <label>" unless the work is a Wikimedia project or has no known
    label (fails closed). An unreferenced or Wikipedia-imported statement has none: it and the Wikipedia article are
    one source."""
    keys: list[str] = []
    for ref in refs:
        if ref.get("url"):
            key = site(ref["url"])
            if key and key not in WIKIMEDIA_SITES and key not in keys:
                keys.append(key)
        elif ref.get("stated_in"):
            name = str(ref.get("label") or "")
            if name and not re.search(r"wiki", name, re.I) and f"stated in {name}" not in keys:
                keys.append(f"stated in {name}")
    return keys


def fact_sheet_candidates(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """Dated statements of a fact sheet, each with the source that carries it. A date written in a statement counts
    when one evidence quote gives its day and month and the quotes from that same URL give its year (not as one of two
    days); a date written in an evidence quote is the source's own words, and counts when the statement names its
    year and gives no day of its own (a byline or a side mention does not). A disputed fact's dates are kept,
    marked disputed (never used, but they can reveal a conflict)."""
    out = []
    for fact in sheet.get("facts") or []:
        evidence = [e for e in fact.get("evidence") or [] if str(e.get("url", "")).startswith("https://")]
        by_url: dict[str, str] = {}
        for e in evidence:
            by_url[e["url"]] = (by_url.get(e["url"], "") + " " + str(e.get("quote", ""))).strip()
        stated = dates_in(fact.get("statement", ""))
        for y, m, d in stated:
            urls = [u for u, quotes in by_url.items()
                    if any((m, d) in day_months_in(e.get("quote", "")) for e in evidence if e["url"] == u)
                    and re.search(rf"\b{y}\b", quotes) and (y, m, d) not in dates_in(quotes, uncertain=True)]
            if urls:
                out.append(_fs(fact, y, m, d, urls, "statement"))
        if stated:
            continue   # a statement with its own day: another date in its quotes is a side mention
        quoted: dict[tuple[int, int, int], list[str]] = {}
        for u, quotes in by_url.items():   # a quote's date backs the fact only when the statement names its year
            for y, m, d in dates_in(quotes):
                if re.search(rf"\b{y}\b", fact.get("statement", "")) and u not in quoted.get((y, m, d), []):
                    quoted.setdefault((y, m, d), []).append(u)
        for (y, m, d), urls in quoted.items():
            text = next(str(e.get("quote", "")) for e in evidence if (y, m, d) in dates_in(e.get("quote", "")))
            out.append(_fs(fact, y, m, d, urls, "quote", text))
    return out


def _fs(fact, y, m, d, urls, where, quote=""):
    return {"source": "fact sheet", "fact": fact.get("id", ""), "year": y, "month": m, "day": d, "url": urls[0],
            "urls": list(urls), "where": where, "disputed": bool(fact.get("disputed")),
            "text": quote or fact.get("statement", "")}


def site(url: str) -> str:
    """The site a source URL is on, for independence: "en.wikipedia.org" and "www.wikidata.org" are wikipedia.org and
    wikidata.org; two pages of one site are one source."""
    host = (urlparse(str(url or "")).hostname or "").lower()
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def article_says(text: str, year: int, month: int, day: int) -> str:
    """'uncertain' when an article gives this date anywhere as one of two days, else 'agrees' when it gives it,
    'differs' when it gives this day and month only with another year, else 'absent'."""
    dates = dates_in(text)
    if (year, month, day) in dates_in(text, uncertain=True):   # first: an uncertain mention anywhere fails closed
        return "uncertain"
    if (year, month, day) in dates:
        return "agrees"
    return "differs" if any((m, d) == (month, day) for _y, m, d in dates) else "absent"


def reconcile(wikidata: Iterable[dict], fact_sheet: Iterable[dict], article: str = "",
              article_url: str = "") -> list[dict[str, Any]]:
    """The anniversary records of one topic from its candidates (and the text of its item's Wikipedia article).

    The rule: a date is verified when at least two independent sources (distinct provenance: `site`) give the same
    day, month and year: the fact sheet's evidence URLs (a fact not disputed), the article, and Wikidata only through
    a reference outside Wikimedia (independent_references; unreferenced, it is one source with Wikipedia). It is a
    conflict, recorded on every date involved and never used, when another source gives the same day and month in
    another year, when Wikidata and the fact sheet give days within NEARBY_DAYS of each other in the same year (one
    event, two days), or when the article gives the day as one of two. One source alone stays unverified."""
    wikidata, fact_sheet = list(wikidata), list(fact_sheet)
    every = wikidata + fact_sheet
    by_date: dict[tuple[int, int, int], dict[str, list]] = {}
    for c in every:
        by_date.setdefault((c["year"], c["month"], c["day"]), {"wikidata": [], "fact sheet": []})[c["source"]].append(c)
    records = []
    for (y, m, d), found in sorted(by_date.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])):
        wd = sorted(found["wikidata"], key=lambda c: list(EVENT_PROPERTIES).index(c["property"].split(">")[-1]))
        fs = found["fact sheet"]
        clean = [c for c in fs if not c["disputed"]]
        said = article_says(article, y, m, d) if article else "absent"
        conflicts = []
        others = sorted({c["year"] for c in every if (c["month"], c["day"]) == (m, d) and c["year"] != y})
        if others:
            conflicts.append(f"another source gives {d} {MONTHS[m - 1]} {', '.join(map(str, others))}: "
                             + "; ".join(f"{c['source']} {c['year']} ({c['url']})"
                                         for c in every if (c["month"], c["day"]) == (m, d)))
        here = date(y, m, d)
        near = sorted({(c["source"], c["year"], c["month"], c["day"]) for c in every
                       if c["year"] == y and (c["month"], c["day"]) != (m, d)
                       and abs((date(c["year"], c["month"], c["day"]) - here).days) <= NEARBY_DAYS
                       and ((c["source"] == "wikidata" and fs) or (c["source"] == "fact sheet" and wd))})
        if near:
            conflicts.append("another source gives a nearby day: " + "; ".join(
                f"{src} {dd} {MONTHS[mm - 1]} {yy}" for src, yy, mm, dd in near))
        if said == "differs":
            conflicts.append(f"the Wikipedia article gives {d} {MONTHS[m - 1]} with another year ({article_url})")
        elif said == "uncertain":
            conflicts.append(f"the Wikipedia article gives the day as one of two ({article_url})")
        sources: dict[str, str] = {}   # site -> what it is
        for c in clean:
            for u in c.get("urls") or [c["url"]]:
                sources.setdefault(site(u), f"fact sheet {c['where']} ({c['fact']}) cites {u}")
        if wd:   # N1: Wikidata is its own source only through a reference outside Wikimedia
            outside = independent_references(r for c in wd for r in c.get("refs") or [])
            if outside:
                sources.setdefault(outside[0], f"Wikidata {wd[0]['property']} (reference: {outside[0]})")
            elif "wikipedia.org" in sources:   # it agrees, but adds no provenance of its own: say so, count it once
                sources["wikipedia.org"] += (f"; Wikidata {wd[0]['property']} agrees but has no reference outside "
                                             "Wikimedia (the same source)")
            else:
                sources["wikipedia.org"] = (f"Wikidata {wd[0]['property']} (no reference outside Wikimedia: one "
                                            "source with Wikipedia)")
        if said == "agrees" and article_url:
            sources.setdefault(site(article_url), f"the Wikipedia article ({article_url})")
        if len(sources) >= 2:
            how = f"{len(sources)} independent sources agree: " + "; ".join(sources.values())
        elif sources:
            how = "one source only: " + next(iter(sources.values()))
        elif fs:
            how = f"fact sheet marks {fs[0]['fact']} disputed"
        else:
            how = "no source gives this date"
        own = any(c["property"] in OWN_EVENT_PROPERTIES for c in wd)
        lead = wd[0] if wd else (clean or fs)[0]
        records.append({
            "event": lead.get("event") or _clip(lead.get("text", "")),
            "month_day": f"{m:02d}-{d:02d}", "year": y,
            "source": (clean[0]["url"] if clean else lead["url"]),
            "verified": len(sources) >= 2 and not conflicts, "how": how, "conflict": " | ".join(conflicts),
            "use": "reel" if own else "text",
            "checked": sorted({u for c in wd + clean for u in c.get("urls") or [c["url"]]}
                              | ({article_url} if said == "agrees" and article_url else set())),
        })
    return records


def _clip(text: str, limit: int = 90) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


# ------------------------------------------------------------------ the rule the runtime applies

def record_problems(record: Any) -> list[str]:
    """What makes a record malformed (the bank lint): its fields, a valid month-day, a public HTTPS source."""
    if not isinstance(record, dict):
        return ["an anniversary must be an object"]
    problems = []
    md = str(record.get("month_day", ""))
    day_of_year = bool(re.fullmatch(r"\d\d-\d\d", md)) and _valid(2000, int(md[:2]), int(md[3:]))   # 2000: a leap year
    if not day_of_year:
        problems.append(f"month_day {md!r} is not a day of the year")
    if not isinstance(record.get("year"), int) or isinstance(record.get("year"), bool):
        problems.append("year must be a number")
    elif day_of_year and not _valid(record["year"], int(md[:2]), int(md[3:])):
        problems.append(f"{record['year']}-{md} is not a date")
    if not str(record.get("source", "")).startswith("https://"):
        problems.append("source must be an https URL")
    if not isinstance(record.get("verified"), bool):
        problems.append("verified must be true or false")
    if record.get("use") not in USES:
        problems.append(f"use must be one of {', '.join(USES)}")
    if not str(record.get("event", "")).strip():
        problems.append("event is required")
    if record.get("verified") and not str(record.get("how", "")).strip():
        problems.append("a verified date says how it was verified")
    return problems


def usable(record: Any) -> bool:
    """A date the calendar may use: well formed, verified against its source, no recorded conflict. (Heritage-listing
    dates never become records: wikidata_candidates sets them apart.)"""
    return (not record_problems(record) and record.get("verified") is True and not str(record.get("conflict") or "")
            and record.get("use") in POSTABLE)


def occurrence(record: dict[str, Any], year: int) -> date | None:
    """The day the anniversary falls on in `year`. A 29 February date has none in a common year: an "on this day"
    post on 28 February or 1 March would not be true."""
    month, day = int(record["month_day"][:2]), int(record["month_day"][3:])
    if (month, day) == (2, 29) and not calendar.isleap(year):
        return None
    return date(year, month, day)


def next_occurrence(record: dict[str, Any], today: date) -> date | None:
    """The first day on or after `today` the anniversary falls on (across a year end, and up to the next leap year
    for 29 February)."""
    for year in range(today.year, today.year + 9):
        day = occurrence(record, year)
        if day and day >= today:
            return day
    return None


def today() -> date:
    """The audience's calendar day (POST_TIMEZONE), the day an anniversary post is about."""
    return datetime.now(ZoneInfo(config.POST_TIMEZONE)).date()


def _entry(topic: dict[str, Any], record: dict[str, Any], day: date, now: date) -> dict[str, Any]:
    return {"topic_id": topic.get("id"), "title": topic.get("title", ""), "date": day.isoformat(),
            "days": (day - now).days, "years": day.year - int(record["year"]), "event": record["event"],
            "year": int(record["year"]), "month_day": record["month_day"], "use": record["use"],
            "source": record["source"], "how": record.get("how", ""), "note": record.get("note", ""),
            "sensitivity": list(topic.get("sensitivity") or []), "hold": topic.get("hold") or ""}


def upcoming(topic: dict[str, Any], now: date, lead: tuple[int, int] | None = None,
             uses: tuple[str, ...] = POSTABLE) -> list[dict[str, Any]]:
    """The topic's usable anniversaries `lead` (min, max) days ahead of `now`, soonest first."""
    low, high = lead or (config.ANNIVERSARY_LEAD_MIN_DAYS, config.ANNIVERSARY_LEAD_MAX_DAYS)
    out = []
    for record in topic.get("anniversaries") or []:
        if not usable(record) or record["use"] not in uses:
            continue
        day = next_occurrence(record, now)
        if day and low <= (day - now).days <= high:
            out.append(_entry(topic, record, day, now))
    return sorted(out, key=lambda e: (e["days"], e["year"]))


def booking_day(topic: dict[str, Any] | None, now: datetime) -> date | None:
    """The audience day an approved Reel of this topic should be booked for: its own anniversary, today or up to
    ANNIVERSARY_LEAD_MAX_DAYS ahead (topic_policy.next_safe_slot books that day's slot when it is free)."""
    if not topic:
        return None
    found = upcoming(topic, now.astimezone(ZoneInfo(config.POST_TIMEZONE)).date(),
                     lead=(0, config.ANNIVERSARY_LEAD_MAX_DAYS), uses=("reel",))
    return date.fromisoformat(found[0]["date"]) if found else None


def slot_reason(topic: dict[str, Any] | None, slot: datetime) -> str:
    """Why a Reel is booked for `slot`, when that is its own anniversary ("the anniversary: 30 Jun 1908"), else ""."""
    day = slot.astimezone(ZoneInfo(config.POST_TIMEZONE)).date()
    for record in (topic or {}).get("anniversaries") or []:
        if usable(record) and record["use"] == "reel" and occurrence(record, day.year) == day:
            return f"the anniversary: {day.day} {MONTHS[day.month - 1][:3]} {record['year']}"
    return ""


def reel_flag(topic: dict[str, Any], now: date | None = None) -> dict[str, Any] | None:
    """The topic's own anniversary 7-14 days ahead (ANNIVERSARY_LEAD_*), or None: such a topic is made first so its
    Reel is ready to post on the day."""
    found = upcoming(topic, now or today(), uses=("reel",))
    return found[0] if found else None


def on_this_day(topics: Iterable[dict[str, Any]], day: date) -> list[dict[str, Any]]:
    """F5 "on this day" text-post candidates for `day`: every usable anniversary (own event or side date) falling
    on it. The record the text-post product consumes: topic_id, title, date, years, event, year, source, how, the
    curator's note, and the topic's sensitivity and hold (the text-post product applies them: topic_policy)."""
    return [e for t in topics for e in upcoming(t, day, lead=(0, 0))]


def text_post_plan(topics: Iterable[dict[str, Any]], now: date | None = None,
                   horizon: int | None = None) -> list[dict[str, Any]]:
    """The F5 candidates due from `now` to `horizon` days ahead (ANNIVERSARY_LEAD_MAX_DAYS), by date: each is
    queued for its own day (`date`), never earlier."""
    now = now or today()
    topics = list(topics)
    span = config.ANNIVERSARY_LEAD_MAX_DAYS if horizon is None else horizon
    return sorted((e for t in topics for e in upcoming(t, now, lead=(0, span))),
                  key=lambda e: (e["date"], e["title"]))


def card_line(topic: dict[str, Any], now: date | None = None) -> str:
    """The topic card's anniversary line ("" without a flag), e.g. "📅 <b>Anniversary in 9 days:</b> 30 Jun 1908"."""
    flag = reel_flag(topic, now)
    if not flag:
        return ""
    day = date.fromisoformat(flag["date"])
    return (f"📅 <b>Anniversary in {flag['days']} days:</b> {day.day} {MONTHS[day.month - 1][:3]} {flag['year']} "
            f"({flag['years']} years)")


def selection_rank(topic: dict[str, Any], now: date | None = None) -> int:
    """Sort key part for topic selection: the days to a flagged anniversary (sooner first), else past every flag."""
    flag = reel_flag(topic, now)
    return flag["days"] if flag else config.ANNIVERSARY_LEAD_MAX_DAYS + 1

