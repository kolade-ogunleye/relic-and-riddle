"""rc103: checked records for topics that still wait in the queue, sent to the bot as a file.

A topic's title, first sentence, key facts and sources come from the shipped bank or from this host's own topics, and
nothing in the chat could change them. A .json file does now: {"<topic id>": {"hook": ..., "key_facts": [...],
"sources": [{"title": ..., "url": ...}], ...}}. The bot checks every record, shows what would change and changes
nothing before the button.

- Only a topic that waits in the queue and was never posted, booked or put in review (db.topic_untouched), asked again
  under the lock a new run takes its topic with (main.run_cycle), so a run has the old record or the new one.
- A change is kept beside the bank (topic_store.UPDATES_FILE) and read over it: the shipped bank is synced into the
  database at every start and would undo a change made there. Where a release changes the same field, the release wins.
- The record's stamp makes a fact sheet built from another version outdated (fact_sheet.outdated).
- Undo puts back exactly what stood there before, while the topic is still untouched.
"""
from __future__ import annotations

import hashlib
import html
import json
import secrets
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from . import topic_store
from .operator_jobs import Refusal

MAX_BYTES, MOST_TOPICS = 512 * 1024, 100
MOST_FACTS, MOST_SOURCES, MOST_TRAPS, MOST_CHARS = 15, 10, 15, 300
TEXTS, LISTS = ("title", "hook", "region_group"), ("key_facts", "traps", "sensitivity")
FIELDS = (*TEXTS, *LISTS, "sources")
NAMES = {"title": "Title", "hook": "First sentence", "region_group": "Region", "key_facts": "Facts",
         "traps": "Never say", "sensitivity": "Reasons for care", "sources": "Sources"}
FILE, UNDO = "topic-file", "topic-file-undo"   # telegram_state namespaces: a file shown, a change that can be undone
KEPT_SECONDS = 24 * 3600
PAGE_CHARS = 3200
GONE = "This file was used already or is older than a day. Send it again."
Entry = dict[str, Any]


# ------------------------------------------------------------------ the file
def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise Refusal("A name stands twice in the file")
    return out


def parse(data: bytes) -> dict[str, dict[str, Any]]:
    """The records of a file, or a Refusal. What is wrong with one record is said beside it (problems)."""
    if len(data) > MAX_BYTES:
        raise Refusal(f"The file is larger than {MAX_BYTES // 1024} KB")
    try:
        records = json.loads(bytes(data).decode("utf-8-sig"), object_pairs_hook=_once)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as e:
        raise Refusal("The file is not readable JSON") from e
    if not isinstance(records, dict) or not records or not all(isinstance(r, dict) and r for r in records.values()):
        raise Refusal("The file must hold topics by their ID, each with its fields")
    if len(records) > MOST_TOPICS:
        raise Refusal(f"At most {MOST_TOPICS} topics in one file")
    return {topic_id: {field: _tidy(value) for field, value in record.items()} for topic_id, record in records.items()}


def _tidy(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, list):
        return [_tidy(v) for v in value]
    return {k: _tidy(v) for k, v in value.items()} if isinstance(value, dict) else value


def _bare_site(source: dict[str, str]) -> bool:
    """Whether a source's title is only its site's address. The subject of a topic is read from its sources' titles
    (topic_subject.head_terms): "www.nps.gov" would make "nps" and "gov" the subject, and facts about the real one
    would be thrown away as being about something else."""
    title = source["title"].casefold().removeprefix("www.").rstrip("/")
    host = (urlparse(source["url"]).hostname or "").casefold().removeprefix("www.")
    return "." in title and " " not in title and (host == title or host.endswith("." + title)
                                                  or title.endswith("." + host))


def _texts(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and 0 < len(v) <= MOST_CHARS for v in value)


def _shape_problems(record: dict[str, Any]) -> list[str]:
    said = [f"unknown field: {f[:40]}" for f in record if f not in FIELDS]
    said += [f"{NAMES[f]}: it must be a text of at most {MOST_CHARS} characters" for f in TEXTS
             if f in record and not (isinstance(record[f], str) and 0 < len(record[f]) <= MOST_CHARS)]
    said += [f"{NAMES[f]}: it must be a list of texts of at most {MOST_CHARS} characters" for f in LISTS
             if f in record and not _texts(record[f])]
    if "sources" in record and not (isinstance(record["sources"], list) and all(
            isinstance(s, dict) and set(s) == {"title", "url"} and all(isinstance(v, str) and v for v in s.values())
            for s in record["sources"])):
        said.append("Sources: each needs a title and a url, and nothing else")
    return said


def problems(topic: dict[str, Any], record: dict[str, Any], titles: list[str]) -> list[str]:
    """Why `record` may not change `topic` (as it stands now); `titles`: the other topics'. The rules are the bank's
    own (topic_policy), held to the topic as it would be."""
    from .fact_sheet import MIN_VERIFIED_FACTS
    from .script_engine import hook_problems
    from .topic_policy import (
        UNASSESSED,
        UNCLASSIFIED,
        care_words,
        has_concrete_fact,
        hook_hedge_problems,
        sources_valid,
    )
    from .topic_proposer import near_duplicate
    if said := _shape_problems(record):
        return said
    after = {**topic, **record}
    if "key_facts" in record:
        if "sources" not in record:
            said.append("new facts need their sources in the same record")
        count, different = len(record["key_facts"]), {f.casefold() for f in record["key_facts"]}
        if not MIN_VERIFIED_FACTS <= count <= MOST_FACTS:
            said.append(f"it has {count} facts and needs {MIN_VERIFIED_FACTS} to {MOST_FACTS}")
        if len(different) < count:
            said.append("a fact stands twice")
        if not has_concrete_fact(after):
            said.append("no fact has a number, a scale or a contrast")
    if "sources" in record:
        if not 1 <= len(record["sources"]) <= MOST_SOURCES:
            said.append(f"it needs 1 to {MOST_SOURCES} sources")
        said += [f"not a public https page: {s['url'][:80]}" for s in record["sources"] if not sources_valid([s])]
        if bare := [s["title"][:60] for s in record["sources"] if _bare_site(s)]:
            said.append("the title of a source is only a web address: " + ", ".join(dict.fromkeys(bare)))
    if len(record.get("traps") or []) > MOST_TRAPS:
        said.append(f"at most {MOST_TRAPS} lines under {NAMES['traps']}")
    if "hook" in record or "key_facts" in record:
        opening = str(after.get("hook") or "")   # a topic without one gets its opening from the writer
        said += [f"first sentence: {p}" for p in ([*hook_problems(opening), *hook_hedge_problems(after)]
                                                  if opening else [])]
    if "title" in record and (other := near_duplicate(record["title"], titles)):
        said.append(f"the title is too close to another topic's: {other}")
    if str(record.get("region_group") or "").casefold() == UNCLASSIFIED:
        said.append("the region is missing")
    had, has = topic.get("sensitivity") or [], after.get("sensitivity") or []
    if gone := [r for r in had if r not in has and r != UNASSESSED]:
        said.append("a reason for care may not be taken away: " + ", ".join(gone))
    if "sensitivity" in record and UNASSESSED in has:
        said.append("the reasons for care must be decided: [] for none")
    words = care_words(str(after.get("title") or ""), str(after.get("hook") or ""), *(after.get("key_facts") or []))
    if words and not has:
        said.append("its words speak of " + " and ".join(words) + ", so it needs a reason for care")
    return said


# ------------------------------------------------------------------ what would change
def _by_id(db: Any, updated: bool = True) -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in topic_store.read_bank(db.topic_bank_file, updated=updated)["topics"]}


def plan(db: Any, records: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """One row a record: {"id", "title", "was", "now", "why"}. `why`: the reasons it is refused; `was` and `now`: the
    fields that would change (none: it stands so already)."""
    bank = _by_id(db)
    new_titles = {i: r["title"] for i, r in records.items() if isinstance(r.get("title"), str)}
    rows: list[dict[str, Any]] = []
    for topic_id, record in records.items():
        topic = bank.get(topic_id)
        row: dict[str, Any] = {"id": topic_id, "title": topic["title"] if topic else topic_id[:80], "was": {},
                               "now": {}, "why": []}
        rows.append(row)
        if topic is None:
            row["why"] = ["no topic has this ID"]
            continue
        row["why"] = problems(topic, record, [new_titles.get(i, t["title"]) for i, t in bank.items() if i != topic_id])
        if row["why"]:
            continue
        row["now"] = {f: v for f, v in record.items() if topic.get(f) != v}
        row["was"] = {f: topic.get(f) for f in row["now"]}
        if row["now"] and (busy := db.topic_untouched(topic_id)):
            row["why"] = [busy]
    return rows


# ------------------------------------------------------------------ the change
def _entry(db: Any, topic_id: str, held: Entry | None, now: dict[str, Any]) -> Entry | None:
    """What is kept of a topic's change: the bank's own values (`old`) and those read over them (`new`)."""
    base = _by_id(db, updated=False)[topic_id]
    new = {f: v for f, v in {**((held or {}).get("new") or {}), **now}.items() if base.get(f) != v}
    if not new:
        return None
    said = json.dumps(new, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"old": {f: base[f] for f in new if f in base}, "new": new, "stamp": hashlib.sha256(said).hexdigest()[:16]}


def _replace(db: Any, topic_id: str, make: Callable[[Entry | None], tuple[bool, Entry | None]]
             ) -> tuple[str, Entry | None, Entry | None]:
    """One topic's entry, replaced by `make`'s (it says whether the topic still stands as it was shown) while no run
    can take the topic: ("" or why not, the entry before, the entry now)."""
    from . import fact_sheet
    from .publication_lock import publication_lock
    try:
        with (publication_lock(db.db_path, "topic-images:" + topic_id, wait=2),
              topic_store.transaction(db.topic_bank_file)):
            if busy := db.topic_untouched(topic_id):
                return busy, None, None
            entries = topic_store.updates(db.topic_bank_file, strict=True)
            held = entries.pop(topic_id, None)
            stands, entry = make(held)
            if not stands:
                return "it was changed since", held, held
            topic_store.write_updates(db.topic_bank_file, {**entries, topic_id: entry} if entry else entries)
            fact_sheet.forget_rebuild_refused(topic_id)
            db._seed_topics_from_json()
            return "", held, entry
    except topic_store.UpdatesUnreadable as e:
        return str(e), None, None
    except ValueError:   # a lock is held
        return "it is being worked on just now; send the file again in a minute", None, None


def apply(db: Any, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Changes what `rows` (plan's, as they were shown) say: the rows with what came of each, and what undoes it."""
    done, changes = [], {}
    for row in rows:
        if row["why"] or not row["now"]:
            done.append(row)
            continue

        def make(held: Entry | None, row: dict[str, Any] = row) -> tuple[bool, Entry | None]:
            topic = _by_id(db).get(row["id"])
            if topic is None or any(topic.get(f) != v for f, v in row["was"].items()):
                return False, None
            return True, _entry(db, row["id"], held, row["now"])
        why, before, now = _replace(db, row["id"], make)
        done.append({**row, "why": [why] if why else []})
        if not why:
            changes[row["id"]] = {"before": before, "now": now}
    return done, changes


def undo(db: Any, changes: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """Puts each topic's record back as it stood before a file, while it is still as that file left it: (the topics put
    back, {the others: why not})."""
    back, left = [], {}
    for topic_id, change in changes.items():
        why, _, _ = _replace(db, topic_id, lambda held, c=change: (held == c["now"], c["before"]))
        if why:
            left[topic_id] = why
        else:
            back.append(topic_id)
    return back, left


def as_claimed(topics: Any, topic: dict[str, Any]) -> dict[str, Any]:
    """`topic` with its record read again, once a run has taken it: from then on no file changes it (main.run_cycle)."""
    from .topic_policy import EDITORIAL_KEYS
    fresh = topics.get_topic_by_id(topic["id"]) or topic
    kept = {k: v for k, v in topic.items() if k not in EDITORIAL_KEYS or k in fresh}
    return {**kept, **{f: fresh[f] for f in ("title", "hook", "key_facts", *EDITORIAL_KEYS) if f in fresh}}


def traps_note(topic: dict[str, Any]) -> str:
    """What the writer and the fact sheet's writer are told never to say of this topic; "" for a topic without any."""
    traps = "\n".join(f"- {t}" for t in topic.get("traps") or [])
    return ("\n\nKNOWN TRAPS OF THIS TOPIC (notes from a check of its sources; not facts to tell). Never state or "
            f"imply what they call wrong, unproven or to be left out:\n{traps}\n") if traps else ""


# ------------------------------------------------------------------ the screens
def receive(db: Any, data: bytes) -> str:
    """A file taken in: its token. Nothing is changed."""
    from .telegram_state import initialize, put
    records, token = parse(data), secrets.token_urlsafe(6)
    initialize(db)
    put(db, FILE, token, {"rows": plan(db, records), "until": time.time() + KEPT_SECONDS})
    return token


def _topics(n: int) -> str:
    return f"{n} topic{'s' * (n != 1)}"


def _brief(row: dict[str, Any]) -> str:
    name = f"<b>{html.escape(row['title'])}</b>"
    if row["why"]:
        said = "; ".join(row["why"])
        return f"⛔ {name}: {html.escape(said if len(said) <= 400 else said[:399] + '…')}"
    if not row["now"]:
        return f"➖ {name}: nothing new"
    return f"✏️ {name}: {', '.join(NAMES[f].lower() for f in FIELDS if f in row['now'])}"


def _shown(field: str, value: Any) -> list[str]:
    if field == "sources":
        return [f"{s.get('title') or ''} ({urlparse(str(s.get('url'))).hostname})" for s in value or []]
    return [str(v) for v in value or []] if isinstance(value, list) else [str(value)] if value else []


def _changes(row: dict[str, Any]) -> list[str]:
    """The lines of one topic: per field what goes and what comes."""
    from .topic_policy import UNASSESSED
    lines = []
    for field in (f for f in FIELDS if f in row["now"]):
        was, now = _shown(field, row["was"].get(field)), _shown(field, row["now"][field])
        stay = sum(v in was for v in now)
        lines += ["", f"<b>{NAMES[field]}</b>" + (f" · {stay} stay" if stay else "")]
        lines += [f"➖ {html.escape(v)}" for v in was if v not in now]
        lines += [f"➕ {html.escape(v)}" for v in now if v not in was] or ([] if now else ["➕ none"])
        if field == "sensitivity" and UNASSESSED in was and not now:
            lines.append("⚠️ It no longer counts as sensitive.")
    return lines


def pages(rows: list[dict[str, Any]]) -> list[str]:
    """The overview, then each topic that would change with every line of it; a long one takes more pages."""
    changing, refused = [r for r in rows if r["now"] and not r["why"]], [r for r in rows if r["why"]]
    blocks = [(f"📄 <b>New facts for {_topics(len(changing))}</b>",
               ["Nothing has changed yet." + (" ▶ shows each change." if changing else "")]
               + ([f"⛔ {_topics(len(refused))} refused."] if refused else [])
               + ["", *(_brief(r) for r in sorted(rows, key=lambda r: not r["why"]))])]
    blocks += [(f"📄 <b>{html.escape(r['title'])}</b>", _changes(r)) for r in changing]
    out = []
    for head, lines in blocks:
        page = head
        for line in lines:
            if len(page) + len(line) > PAGE_CHARS:
                out.append(page)
                page = head + " (more)"
            page += "\n" + line
        out.append(page)
    return out


def _file(db: Any, token: str, used: bool = False) -> list[dict[str, Any]]:
    from .telegram_state import get, initialize, take
    initialize(db)
    held = (take if used else get)(db, FILE, token) if token else None
    if not isinstance(held, dict) or time.time() >= float(held.get("until") or 0):
        raise Refusal(GONE)
    return held["rows"]


def screen(db: Any, token: str, page: int = 0) -> tuple[str, list[list[dict[str, str]]]]:
    from .control import pager
    rows = _file(db, token)
    shown = pages(rows)
    page = min(page, len(shown) - 1)
    buttons = pager(f"v2.facts:{token}:", page, len(shown))
    count = sum(bool(r["now"]) and not r["why"] for r in rows)
    if count:
        buttons.append([{"text": f"✅ Change {_topics(count)}", "callback_data": f"v2.factsok:{token}"}])
    return shown[page], [*buttons, [{"text": "✖ Not now" if count else "📋 Queue", "callback_data": "qrefresh:"}]]


def answer(db: Any, command: str, args: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The file's pages, its button and the Undo (control.make_command_handler)."""
    token, _, page = args.strip().partition(":")
    if command == "v2.factsok":
        return _changed(db, token)
    if command == "v2.factsundo":
        return _undone(db, token)
    return screen(db, token, int(page) if page.isdecimal() else 0)


QUEUE = [{"text": "📋 Queue", "callback_data": "qrefresh:"}]


def _changed(db: Any, token: str) -> tuple[str, list[list[dict[str, str]]]]:
    from .telegram_state import put
    done, changes = apply(db, _file(db, token, used=True))
    refused = [r for r in done if r["why"]]
    if not changes:
        return _joined(["⛔ <b>Nothing was changed</b>", "", *map(_brief, refused)]), [QUEUE]
    put(db, UNDO, token, changes)
    _logged(db, "Topic file used", list(changes))
    lines = [f"✅ <b>Changed: {_topics(len(changes))}</b>"]
    if any(r["id"] in changes and set(r["now"]) & set(topic_store.RESEARCHED) for r in done):
        lines.append("Their facts are researched again before a video is made.")
    return (_joined([*lines, *([""] if refused else []), *map(_brief, refused)]),
            [[{"text": "↩️ Undo", "callback_data": f"v2.factsundo:{token}"}], QUEUE])


def _undone(db: Any, token: str) -> tuple[str, list[list[dict[str, str]]]]:
    from .telegram_state import initialize, take
    initialize(db)
    changes = take(db, UNDO, token) if token else None
    if not isinstance(changes, dict):
        raise Refusal("This was undone already")
    back, left = undo(db, changes)
    _logged(db, "Topic file undone", back)
    names = _by_id(db)
    return _joined([f"↩️ <b>Put back: {_topics(len(back))}</b>",
                    *(f"⛔ <b>{html.escape(names.get(i, {}).get('title', i))}</b>: {html.escape(why)}"
                      for i, why in left.items())]), [QUEUE]


def _joined(lines: list[str]) -> str:
    """The lines as one page; those that do not fit are counted."""
    size = 0
    for n, line in enumerate(lines):
        size += len(line) + 1
        if size > PAGE_CHARS:
            return "\n".join([*lines[:n], f"… and {len(lines) - n} more"])
    return "\n".join(lines)


def _logged(db: Any, what: str, topic_ids: list[str]) -> None:
    if topic_ids:
        db.record_audit_event(user_id="", chat_id="", username="", event_type="setting",
                              payload=f"{what}: {', '.join(topic_ids)}"[:900], status="allowed")
