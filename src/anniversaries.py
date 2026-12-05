"""The anniversary calendar: verified day-precision dates per topic, read by topic selection, the topic cards and the
"on this day" (F5) text posts.

Each bank topic may carry `anniversaries`, a list of records written by scripts/seed_anniversaries.py and curated by
hand:

    {"event": "...", "month_day": "06-30", "year": 1908, "source": "https://...", "verified": true,
     "how": "...", "conflict": "", "use": "reel"}

A record is used only when it is verified against its source and carries no conflict (`usable`): a fact-sheet
statement or evidence quote with its source URL, or a Wikidata date that a second source (the fact sheet, or the
item's own Wikipedia article) gives as the same day, month and year. A disagreement between sources is recorded in
`conflict` and the date is never used. Heritage-listing dates are excluded by rule (they drew no attention on the
day, decisions/TREND-SIGNALS-CHECK-2026-12-05). `use` is "reel" for the topic's own event (the date its Wikidata
item gives as its point in time, discovery or start), which brings the topic forward 7-14 days ahead and books its
approved Reel for the day itself (topic_policy.next_safe_slot), and "text" for a side date, which only feeds an F5
text post; "skip" is a verified date curated out, with a `note`.

Everything here is offline; only the seeding script reads Wikidata and Wikipedia.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime
import re
from collections.abc import Iterable
from typing import Any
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
# Of those, the ones that date the topic's own event (a Reel anniversary); P577/P582/P746 stay side dates.
OWN_EVENT_PROPERTIES = ("P585", "P575", "P571", "P580", "P1619")
_MONTH = "|".join(MONTHS)
_DATE = re.compile(
    rf"\b(?:(?P<d1>\d{{1,2}})\s+(?P<m1>{_MONTH})(?:\s*\[[^\]]{{0,40}}\])?,?\s+(?P<y1>\d{{3,4}})"
    rf"|(?P<m2>{_MONTH})\s+(?P<d2>\d{{1,2}})(?:\s*\[[^\]]{{0,40}}\])?,?\s+(?P<y2>\d{{3,4}}))"
    r"(?!\s*(?:BC|BCE|B\.C\.)\b)(?!\d)")
_EITHER = re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\s*(?:or|and|to|-|\u2013|\u2014|/)\s*$")


# ------------------------------------------------------------------ reading dates from text

def dates_in(text: str, uncertain: bool = False) -> list[tuple[int, int, int]]:
    """Every full Gregorian-style date (year, month, day) written out in `text` ("30 June 1908", "June 30, 1908",
    "30 June [O.S. 17 June] 1908"); a BC year is not one, and an impossible day is skipped. A day given as one of
    two ("1 or 2 February 1959", "1-2 February 1959") is uncertain: left out, or the only ones with `uncertain`."""
    text = str(text or "")
    found = []
    for m in _DATE.finditer(text):
        day, month, year = (m["d1"], m["m1"], m["y1"]) if m["d1"] else (m["d2"], m["m2"], m["y2"])
        y, mo, d = int(year), MONTHS.index(month) + 1, int(day)
        either = bool(m["d1"]) and bool(_EITHER.search(text[max(0, m.start() - 16):m.start()]))
        if _valid(y, mo, d) and either == uncertain:
            found.append((y, mo, d))
    return found


def day_months_in(text: str) -> set[tuple[int, int]]:
    """(month, day) of every day-and-month mention in `text`, with or without a year."""
    out = set()
    for m in re.finditer(rf"\b(\d{{1,2}})\s+({_MONTH})\b|\b({_MONTH})\s+(\d{{1,2}})\b(?!\d)", str(text or "")):
        day, month = (m[1], m[2]) if m[1] else (m[4], m[3])
        out.add((MONTHS.index(month) + 1, int(day)))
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
    heritage-designation statement goes to "heritage" (excluded by rule); a Julian-calendar day goes to "skipped"
    (no conversion is guessed). Other qualifier dates (image dates, list memberships, update stamps) are not events."""
    qid = entity.get("id", "")
    label = ((entity.get("labels") or {}).get("en") or {}).get("value") or qid
    out: dict[str, list] = {"candidates": [], "heritage": [], "skipped": []}

    def add(snak, prop, event, bucket=None):
        value = ((snak or {}).get("datavalue") or {}).get("value")
        if not isinstance(value, dict) or value.get("precision") != DAY_PRECISION:
            return
        m = re.match(r"^\+(\d{1,4})-(\d\d)-(\d\d)T", str(value.get("time") or ""))
        if not m or not _valid(int(m[1]), int(m[2]), int(m[3])):
            return
        item = {"source": "wikidata", "property": prop, "year": int(m[1]), "month": int(m[2]), "day": int(m[3]),
                "url": f"https://www.wikidata.org/wiki/{qid}#{prop}", "event": event, "item": label}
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
                add(st.get("mainsnak"), prop, f"{label}: {EVENT_PROPERTIES[prop]}")
            elif prop == SIGNIFICANT_EVENT:
                target = (((st.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}).get("id", "")
                name = (event_labels or {}).get(target) or target
                for q in ("P585", "P580"):
                    for snak in (st.get("qualifiers") or {}).get(q) or []:
                        add(snak, f"{prop}>{q}", f"{label}: {name}")
    return out


def fact_sheet_candidates(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """Dated statements of a fact sheet, each with the source that carries it. A date written in a statement counts
    when one evidence quote gives its day and month and the quotes from that same URL give its year (not as one of two
    days); a date written in an evidence quote is the source's own words, and counts when the statement names its
    year and gives no day of its own (a byline or a side mention does not). A disputed fact's dates are kept,
    marked disputed (never used, but they can reveal a conflict)."""
    out = []
    for fact in sheet.get("facts") or []:
        evidence = [e for e in fact.get("evidence") or [] if str(e.get("url", "")).startswith("https://")]
        seen = set()
        for y, m, d in dates_in(fact.get("statement", "")):
            for e in evidence:
                same_url = " ".join(x.get("quote", "") for x in evidence if x.get("url") == e["url"])
                if (m, d) in day_months_in(e.get("quote", "")) and re.search(rf"\b{y}\b", same_url) \
                        and (y, m, d) not in dates_in(same_url, uncertain=True):
                    out.append(_fs(fact, y, m, d, e["url"], "statement"))
                    seen.add((y, m, d))
                    break
        if dates_in(fact.get("statement", "")):
            continue   # a statement with its own day: another date in its quotes is a side mention
        for e in evidence:   # a quote's date backs the fact only when the statement names its year (not a byline)
            for y, m, d in dates_in(e.get("quote", "")):
                if (y, m, d) not in seen and re.search(rf"\b{y}\b", fact.get("statement", "")):
                    out.append(_fs(fact, y, m, d, e["url"], "quote", e.get("quote", "")))
                    seen.add((y, m, d))
    return out


def _fs(fact, y, m, d, url, where, quote=""):
    return {"source": "fact sheet", "fact": fact.get("id", ""), "year": y, "month": m, "day": d, "url": url,
            "where": where, "disputed": bool(fact.get("disputed")), "text": quote or fact.get("statement", "")}


def article_says(text: str, year: int, month: int, day: int) -> str:
    """'agrees' when an article gives this exact date, 'uncertain' when it gives it only as one of two days,
    'differs' when it gives this day and month only with another year, else 'absent'."""
    dates = dates_in(text)
    if (year, month, day) in dates:
        return "agrees"
    if (year, month, day) in dates_in(text, uncertain=True):
        return "uncertain"
    return "differs" if any((m, d) == (month, day) for _y, m, d in dates) else "absent"


def reconcile(wikidata: Iterable[dict], fact_sheet: Iterable[dict], article: str = "",
              article_url: str = "") -> list[dict[str, Any]]:
    """The anniversary records of one topic from its candidates (and the text of its item's Wikipedia article).

    The rule: a date is verified when a fact sheet gives it with its source and the fact is not disputed, or when
    Wikidata gives it and a second source agrees (the fact sheet, or the article). Any other source giving the same
    day and month with another year is a conflict: the record keeps both and is never used. Wikidata alone, or a
    disputed fact alone, stays unverified."""
    wikidata, fact_sheet = list(wikidata), list(fact_sheet)
    by_date: dict[tuple[int, int, int], dict[str, list]] = {}
    for c in wikidata + fact_sheet:
        by_date.setdefault((c["year"], c["month"], c["day"]), {"wikidata": [], "fact sheet": []})[c["source"]].append(c)
    records = []
    for (y, m, d), found in sorted(by_date.items(), key=lambda kv: (kv[0][1], kv[0][2], kv[0][0])):
        wd = sorted(found["wikidata"], key=lambda c: list(EVENT_PROPERTIES).index(c["property"].split(">")[-1]))
        fs = found["fact sheet"]
        clean = [c for c in fs if not c["disputed"]]
        others = sorted({c["year"] for c in wikidata + fact_sheet
                         if (c["month"], c["day"]) == (m, d) and c["year"] != y})
        said = article_says(article, y, m, d) if wd and article else "absent"
        conflict = ""
        if others:
            conflict = (f"another source gives {d} {MONTHS[m - 1]} {', '.join(map(str, others))}: "
                        + "; ".join(f"{c['source']} {c['year']} ({c['url']})"
                                    for c in wikidata + fact_sheet if (c["month"], c["day"]) == (m, d)))
        elif said == "differs":
            conflict = f"the Wikipedia article gives {d} {MONTHS[m - 1]} with another year ({article_url})"
        elif said == "uncertain":
            conflict = f"the Wikipedia article gives the day as one of two ({article_url})"
        how, verified = "", False
        if clean:
            first = clean[0]
            how = f"fact sheet {first['where']} ({first['fact']}) cites {first['url']}"
            verified = True
            if wd:
                how += f"; Wikidata {wd[0]['property']} agrees"
        elif wd and said == "agrees":
            how, verified = f"Wikidata {wd[0]['property']} and the Wikipedia article ({article_url}) agree", True
        elif fs:
            how = f"fact sheet marks {fs[0]['fact']} disputed"
        else:
            how = "Wikidata only; no second source gives this date"
        own = any(c["property"] in OWN_EVENT_PROPERTIES for c in wd)
        lead = wd[0] if wd else (clean or fs)[0]
        records.append({
            "event": lead.get("event") or _clip(lead.get("text", "")),
            "month_day": f"{m:02d}-{d:02d}", "year": y,
            "source": (clean[0]["url"] if clean else lead["url"]),
            "verified": bool(verified and not conflict), "how": how, "conflict": conflict,
            "use": "reel" if own else "text",
            "checked": sorted({c["url"] for c in wd + fs} | ({article_url} if wd and said == "agrees" else set())),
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
            "source": record["source"], "how": record.get("how", "")}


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


def reel_flag(topic: dict[str, Any], now: date | None = None) -> dict[str, Any] | None:
    """The topic's own anniversary 7-14 days ahead (ANNIVERSARY_LEAD_*), or None: such a topic is made first so its
    Reel is ready to post on the day."""
    found = upcoming(topic, now or today(), uses=("reel",))
    return found[0] if found else None


def on_this_day(topics: Iterable[dict[str, Any]], day: date) -> list[dict[str, Any]]:
    """F5 "on this day" text-post candidates for `day`: every usable anniversary (own event or side date) falling
    on it. The record the text-post product consumes: topic_id, title, date, years, event, year, source, how."""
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
    when = "tomorrow" if flag["days"] == 1 else f"in {flag['days']} days"
    return (f"📅 <b>Anniversary {when}:</b> {day.day} {MONTHS[day.month - 1][:3]} {flag['year']} "
            f"({flag['years']} years)")


def selection_rank(topic: dict[str, Any], now: date | None = None) -> int:
    """Sort key part for topic selection: the days to a flagged anniversary (sooner first), else past every flag."""
    flag = reel_flag(topic, now)
    return flag["days"] if flag else config.ANNIVERSARY_LEAD_MAX_DAYS + 1

