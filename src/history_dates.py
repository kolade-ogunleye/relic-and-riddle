"""
src/history_dates.py
====================
"Today in history" (F5): the calendar of dated events a Facebook text post may tell on their own day.

The file is data/history_dates.json: a list of entries (or {"entries": [...]}), one per event:

    {"month_day": "11-16", "year": 1992, "calendar": "gregorian",
     "event": "On November 16, 1992, Eric Lawes went into an English field ...",
     "facts": [{"id": "f1", "statement": "...", "sources": ["https://...", "https://..."]}],
     "sensitivity": [], "sources": ["https://...", "https://..."], "conflict": "", "wording": [],
     "subject": "Hoxne hoard", "fit": "core",
     "check": {"verdict": "OK", "date": "2026-12-27", "day": "confirmed", "facts": {"f1": "confirmed_by_two"}}}

  month_day, year   the day the sources print
  calendar          "gregorian"; "julian": the sources print the day of the old calendar (its day in today's is in
                    gregorian_equivalent, "MM-DD") and the post says "by the calendar of the time"; "julian-converted":
                    the day was moved to today's calendar and the post says that
  event             one sentence that states the event
  facts             single statements, each with the pages that carry it
  sensitivity       reasons for care ([] for none): such a post keeps a clear day from other sensitive topics
                    (topic_policy) and carries no humour
  sources           the pages that give the day
  conflict          a note on what the sources say differently; `wording` holds what follows from it
  source_names      one or two publishers of `sources` and the facts told, as the post's "Source:" line names them
  must, must_say    the ids of facts, and phrases, the post must have: held in code
  wording           how the post must word it ("by the usual account", "about 15,000"): the writer and the second reader
                    both get these
  subject           what it is about, in the words that name it: one subject is told once in SUBJECT_DAYS, and never
                    within EPISODE_DAYS of an episode on it
  fit               "core" (archaeology, relics, exploration, ancient engineering, discoveries) or "other" (astronomy,
                    modern oddities: only in a week with nothing else)
  check             the independent fact check of the entry: its verdict (OK, FIX or DROP), its date, "applied": true
                    once a FIX was made in the entry, whether the day is "confirmed", and what it found of each fact
                    (confirmed_by_two or one_source; one found wrong or doubtful is taken out of the entry)
  must              optional: the ids of facts every post on it must tell (the victims beside the hero)
  recheck           optional: what you must look up again shortly before the day; the draft says so
  source_names      optional: at most two publishers to name in the post ("The British Museum"); never an address

An entry is used only when it is well formed, its fact check says OK (or FIX, applied) and confirms the day, two
independent sites give the day (anniversaries.site), and MIN_FACTS of its facts are confirmed by two independent sites.
A post tells the event and those facts, no other. Everything here is offline.
`python -m src.history_dates <file>` checks a file and says what is used and why not.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

from .anniversaries import occurrence, site
from .config import DATA_DIR

log = logging.getLogger(__name__)

FILE = DATA_DIR / "history_dates.json"
TOPIC = "today_in_history"          # the content ledger's topic of these posts
RUN_PREFIX = "today-"               # a post of a date belongs to no episode: its row's run_id is this and the date
CALENDARS = ("gregorian", "julian", "julian-converted")
FITS = ("core", "other")
CONFIRMED, ONE_SOURCE = "confirmed_by_two", "one_source"
MIN_FACTS = 3
SUBJECT_DAYS = 21
EPISODE_DAYS = 7
AGAIN_AFTER_DAYS = 730              # a date is told once in two years
ROUND = 25                          # a round anniversary comes first where several dates compete
_ADDRESS = re.compile(r"https?:|www\.|\w\.\w|/", re.IGNORECASE)
_cache: dict[str, Any] = {}


def _sites(urls: Any) -> set[str]:
    return {s for u in urls or [] if str(u).startswith("https://") and (s := site(str(u)))}


def problems(entry: Any) -> list[str]:
    """What makes an entry malformed: such a one is never used."""
    if not isinstance(entry, dict):
        return ["an entry must be an object"]
    out = []
    md, year = str(entry.get("month_day") or ""), entry.get("year")
    if not re.fullmatch(r"\d\d-\d\d", md):
        out.append(f"month_day {md!r} is not MM-DD")
    elif type(year) is not int:
        out.append("year must be a whole number")
    else:
        try:
            date(year, int(md[:2]), int(md[3:]))
        except ValueError:
            out.append(f"{year}-{md} is not a date")
    if entry.get("calendar") not in CALENDARS:
        out.append(f"calendar must be one of {', '.join(CALENDARS)}")
    elif entry["calendar"] == "julian" and not re.fullmatch(r"(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])",
                                                           str(entry.get("gregorian_equivalent") or "")):
        out.append("a julian day needs its gregorian_equivalent (MM-DD)")
    elif entry["calendar"] == "gregorian" and type(year) is int and year < 1583:
        out.append("no day before 1583 is a gregorian one")
    if entry.get("fit") not in FITS:
        out.append(f"fit must be one of {', '.join(FITS)}")
    if not str(entry.get("subject") or "").strip():
        out.append("subject is required")
    if not str(entry.get("event") or "").strip():
        out.append("event is required")
    elif type(year) is int and not re.search(rf"\b{year}\b", str(entry["event"])):
        out.append("event does not name its year")
    care = entry.get("sensitivity")
    if not isinstance(care, list) or not all(isinstance(c, str) and c.strip() for c in care):
        out.append("sensitivity must be a list of reasons ([] for none)")
    if not isinstance(entry.get("wording", []), list) or not all(isinstance(w, str) for w in entry.get("wording", [])):
        out.append("wording must be a list of rules")
    facts, ids = entry.get("facts"), set()
    if not isinstance(facts, list):
        out.append("facts must be a list")
    for f in facts if isinstance(facts, list) else []:
        if not isinstance(f, dict) or not str(f.get("statement") or "").strip() or not str(f.get("id") or "").strip():
            out.append("each fact needs an id and a statement")
        elif f["id"] in ids:
            out.append(f"two facts have the id {f['id']}")
        else:
            ids.add(f["id"])
    if not isinstance(entry.get("must", []), list) or set(entry.get("must", [])) - ids:
        out.append("must names a fact the entry does not have")
    if not isinstance(entry.get("must_say", []), list) or not all(
            isinstance(x, str) and x.strip() for x in entry.get("must_say", [])):
        out.append("must_say must be a list of phrases")
    if not set(map(str, entry.get("source_names") or [])) - {"Wikipedia"}:
        out.append("source_names must name one or two publishers, one of them not Wikipedia")
    for name in entry.get("source_names") or []:
        if not isinstance(name, str) or not name.strip() or _ADDRESS.search(name):
            out.append(f"source name {name!r} is not a publisher's name (never an address)")
    return out


def check_problem(entry: dict[str, Any]) -> str:
    """Why the entry's independent fact check does not let it be used, or "": anything but a dated OK, or a dated FIX
    that was applied, does not."""
    check = entry.get("check")
    if not isinstance(check, dict) or not check.get("verdict"):
        return "not fact-checked yet"
    try:
        date.fromisoformat(str(check.get("date") or ""))
    except ValueError:
        return "its fact check has no date"
    if check.get("day") != "confirmed":
        return "its fact check does not confirm the day"
    found = check.get("facts")
    if not isinstance(found, dict) or any(found.get(f["id"]) not in (CONFIRMED, ONE_SOURCE) for f in entry["facts"]):
        return "its fact check does not stand behind each of its facts"
    if check["verdict"] == "OK" or (check["verdict"] == "FIX" and check.get("applied") is True):
        return ""
    return f"its fact check says {check['verdict']}" + (", not applied" if check["verdict"] == "FIX" else "")


def _found(entry: dict[str, Any], fact: dict[str, Any]) -> str:
    return str(((entry.get("check") or {}).get("facts") or {}).get(fact["id"]) or "")


def solid(entry: dict[str, Any], fact: dict[str, Any]) -> bool:
    """Whether two independent sites carry this fact and the fact check confirmed that."""
    return len(_sites(fact.get("sources"))) >= 2 and _found(entry, fact) == CONFIRMED


def chosen_facts(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """The facts a post tells after the event, in the entry's order: MIN_FACTS of the confirmed ones, always the last,
    which the collector put there as the best, and those the entry says a post must tell."""
    good = [f for f in entry["facts"] if solid(entry, f)]
    must = set(entry.get("must") or [])
    if len(good) < MIN_FACTS or must - {f["id"] for f in good}:
        return []
    first = sorted(good[:-1], key=lambda f: f["id"] not in must)[:max(MIN_FACTS - 1, len(must))]
    return [f for f in good if f in first or f is good[-1]]


def unused_reason(entry: Any) -> str:
    """Why an entry is not used, or ""."""
    found = problems(entry)
    if found:
        return "; ".join(found)
    if why := check_problem(entry):
        return why
    if len(_sites(entry.get("sources"))) < 2:
        return "fewer than two independent sources give its day"
    if not chosen_facts(entry):
        return f"fewer than {MIN_FACTS} facts confirmed by two independent sites, or none of one it must tell"
    return ""


def load(path: Path | None = None) -> list[dict[str, Any]]:
    """The usable entries, each day once (a second entry of the same date is set aside). An unreadable file is said in
    the log and gives none; read again only when it changed."""
    path = path or FILE
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
        if _cache.get("stamp") == stamp:
            return _cache["entries"]
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data.get("entries") if isinstance(data, dict) else data
        if not isinstance(entries, list):
            raise ValueError("not a list of entries")
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        log.warning("The calendar of history dates cannot be read (%s); no such post is planned.", e)
        return []
    out, seen = [], set()
    for e in entries:
        why = unused_reason(e)
        if why:
            log.debug("History date %s not used: %s.", e.get("month_day") if isinstance(e, dict) else "?", why)
        elif key(e) not in seen:
            seen.add(key(e))
            out.append(e)
    _cache.update(stamp=stamp, entries=out)
    return out


def key(entry: dict[str, Any]) -> str:
    return f"{RUN_PREFIX}{entry['year']:04d}-{entry['month_day']}"


def label(run_id: str) -> str:
    """A post of a date as the screens name it, from its row's run_id; "" for an episode's."""
    found = re.fullmatch(RUN_PREFIX + r"(\d{4})-(\d\d)-(\d\d)", str(run_id or ""))
    if not found:
        return ""
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"Today in history: {int(found[3])} {months[int(found[2]) - 1]} {int(found[1])}"


def is_round(entry: dict[str, Any], day: date) -> bool:
    years = day.year - entry["year"]
    return years > 0 and years % ROUND == 0


def on_day(day: date, path: Path | None = None) -> list[dict[str, Any]]:
    """The usable entries whose day `day` (the audience's) is, the best first: one that fits the page, a round
    anniversary, then the one with more facts, then the older."""
    found = [e for e in load(path) if e["year"] < day.year and occurrence(e, day.year) == day]
    return sorted(found, key=lambda e: (e["fit"] != "core", not is_round(e, day), -len(chosen_facts(e)), e["year"]))


def sheet(entry: dict[str, Any]) -> dict[str, Any]:
    """The entry as a fact sheet: the event, then chosen_facts, in the order they are told."""
    rows = [("event", entry["event"], entry["sources"])]
    rows += [(f["id"], f["statement"], f["sources"]) for f in chosen_facts(entry)]
    return {"topic_id": TOPIC, "built_at": "", "sources": [],
            "facts": [{"id": i, "statement": " ".join(s.split()), "kind": "other", "disputed": False, "hedge": "",
                       "evidence": [{"url": u, "tier": 2, "quote": ""} for u in urls]} for i, s, urls in rows]}


_NAMES_NOTHING = {"lost", "stone", "discovery", "statue", "first", "ancient", "ship", "tomb", "city", "museum", "great"}


def same_subject(entry: dict[str, Any], *texts: str) -> bool:
    """Whether a topic (its id, its title) or another entry's subject is about what this entry is about: they share a
    word of the subject that names something."""
    words = {w for w in re.findall(r"[a-z]{4,}", str(entry["subject"]).lower())} - _NAMES_NOTHING
    said = set(re.findall(r"[a-z]{4,}", " ".join(str(t or "") for t in texts).lower().replace("_", " ")))
    return bool(words & said)


def check(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """(the usable entries of a file, one line for each that is not used)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("entries") if isinstance(data, dict) else data
    lines = [f"{e.get('month_day')} {e.get('year')}: {why}" if isinstance(e, dict) else why
             for e in entries or [] if (why := unused_reason(e))]
    return load(path), lines


if __name__ == "__main__":
    good, bad = check(Path(sys.argv[1]) if len(sys.argv) > 1 else FILE)
    for line in bad:
        print("not used:", line)
    print(f"{len(good)} usable, {len(bad)} not used")
