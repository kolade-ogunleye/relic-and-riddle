"""Whom a background job is about, worked out once from its resource ("fetchimages:<topic>", "ccar:<run>"): the topic
with the number Queue and /photos know it by, the run by its short name, the track by its title, or the words typed.
Every screen that names a job names its subject with it (rc97: ten lines "Fetching images" said nothing).

A new kind of job belongs in KINDS; one that is about nobody is NOBODY there (tests/test_rc97_job_names.py)."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

TOPIC, RUN, POST, TRACK, WORDS, GIVEN, NOBODY = "topic", "run", "post", "track", "words", "given", "nobody"
KINDS = {
    "fetchimages": TOPIC, "filmfind": TOPIC, "review": TOPIC, "photosubject": TOPIC,
    "ccar": RUN, "rvx": RUN, "ccov": RUN, "covers": RUN, "edittext": RUN,
    "v2.slideset": RUN,
    "fbtextset": POST,
    "claude-compare": GIVEN,   # the topics compared (rc102)
    "mkeep": TRACK, "mdel": TRACK, "mnext": TRACK,
    "source-check": GIVEN,   # the list that is checked (rc102)
    "fb-test-drafts": GIVEN,   # how many test drafts (src/fb_text_trial.py)
    "add": WORDS, "issue": WORDS, "mfetch": WORDS, "propose": WORDS,
    # its starter knows: the idea's name or the field, the topic of a picture you send
    "topic-research": GIVEN, "guided-image": GIVEN, "telegram-upload": GIVEN,
    "caccounts": NOBODY, "accounts": NOBODY, "cstat": NOBODY, "status": NOBODY, "v2.figures": NOBODY, "cmusic": NOBODY,
    "music": NOBODY, "mreview": NOBODY, "mlibrary": NOBODY,
}
KEEPS = {"source-check": "the groups that were finished are kept",
         "v2.slideset": "the carousel stays held, and its page on Posting shows which words are saved",
         "claude-compare": "the scripts that were finished are kept",
         "fb-test-drafts": "the days that were finished are kept, and you see them on Facebook week",
         "fetchimages": "what was found is kept"}   # what a cancelled job leaves; the others leave nothing
WORDS_SHOWN = 60
LEAST_RECORDS = 3   # as few completed jobs of a kind say how long one usually takes


def split(resource: str) -> tuple[str, str]:
    kind, _, ref = str(resource or "").partition(":")
    return kind, ref.strip()


def _topic(db: Any, ref: str) -> tuple[str, str]:
    from .db import name_within, short_title
    from .telegram_images import numbered_topic

    serial, topic = numbered_topic(db.list_all_topics(), (ref.split() or [""])[0].split("@")[0])
    if not topic:
        return "", ""
    title = str(topic.get("title") or "").strip()
    if not title:
        return "", ""
    place = str((topic.get("location") or {}).get("name") or "")
    return f"{title} · #{serial}", name_within(short_title(title), 40, place)


def _run(db: Any, ref: str) -> tuple[str, str]:
    key = ref.split(":")[0].split("@")[0].split()[0] if ref.split() else ""
    run_id = db.resolve_run(key) if key else ""
    if not run_id or not db.get_run(run_id):
        return "", ""
    name = db.run_name(run_id)
    return f"{name} · run #{db.run_key(run_id)}", name


def _track(ref: str) -> tuple[str, str]:
    from . import music

    key = ref.partition(".")[0]
    title = next((str(t.get("title") or "") for t in music.load_library(available_only=False)
                  if music.track_key(t) == key), "")
    return title, title


def _post(db: Any, ref: str) -> tuple[str, str]:
    with db._conn() as conn:
        row = conn.execute("SELECT * FROM scheduled_posts WHERE id = ?", (ref.partition("@")[0].split()[0],)).fetchone()
    if row is None:
        return "", ""
    from .local_time import show

    row = dict(row)
    name = db.run_name(row["run_id"]) if row.get("run_id") else ""
    when = show(row["due_at"], "%a %H:%M %Z") if row.get("due_at") else ""
    return " · ".join(x for x in (name, "Facebook", when) if x), name


def _words(text: str) -> tuple[str, str]:
    said = " ".join(text.split("[Context from replied message]")[0].split("[Replied card]")[0].split())
    if len(said) > WORDS_SHOWN:
        said = said[:WORDS_SHOWN - 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"
    return (f"“{said}”" if said else ""), said


def subject(db: Any, resource: str) -> tuple[str, str]:
    """(whom the job is about, as its page says it; the short name for a line or a button); ("", "") for a job about
    nobody, or about something that is gone. Never an internal id."""
    kind, ref = split(resource)
    rule = KINDS.get(kind, NOBODY)
    if not ref or rule in (GIVEN, NOBODY):
        return "", ""
    try:
        if rule == TOPIC:
            return _topic(db, ref)
        if rule == RUN:
            return _run(db, ref)
        if rule == TRACK:
            return _track(ref)
        if rule == POST:
            return _post(db, ref)
        return _words(ref)
    except Exception as e:  # noqa: BLE001 - a job is never stopped by its name
        log.debug("The subject of %s is not known: %s", kind, e)
        return "", ""


def of(db: Any, job: dict[str, Any]) -> tuple[str, str]:
    """subject() of a job's record, as it is now (a topic's number changes); what it was called when it began, once its
    topic or run is gone."""
    whole, short = subject(db, job.get("resource", ""))
    if whole:
        return whole, short
    return str(job.get("subject") or ""), str(job.get("short") or job.get("subject") or "")


def usual_minutes(db: Any, resource: str) -> float | None:
    """How long a job of this kind took, in minutes: the middle one of the last ten that were completed. None with fewer
    than LEAST_RECORDS."""
    kind, _ = split(resource)
    with db._conn() as conn:
        rows = conn.execute(
            "SELECT value FROM settings WHERE key LIKE 'operator_job:%' AND json_valid(value) "
            "AND json_extract(value,'$.state') = 'completed' AND json_extract(value,'$.ended_at') IS NOT NULL "
            "AND (json_extract(value,'$.resource') = ? OR json_extract(value,'$.resource') LIKE ?) "
            "ORDER BY updated_at DESC LIMIT 10", (kind, kind.replace("%", "") + ":%")).fetchall()
    took = []
    for row in rows:
        job = json.loads(row[0])
        try:
            took.append((datetime.fromisoformat(job["ended_at"])
                         - datetime.fromisoformat(job["running_at"])).total_seconds() / 60)
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(took)[len(took) // 2] if len(took) >= LEAST_RECORDS else None


def usually(db: Any, resource: str) -> str:
    """"Usually about 4 min.", or "" without records."""
    try:
        minutes = usual_minutes(db, resource)
    except Exception as e:  # noqa: BLE001 - said without it
        log.debug("How long %s takes is not known: %s", resource, e)
        return ""
    if minutes is None:
        return ""
    return "Usually under a minute." if minutes < 0.75 else f"Usually about {max(1, round(minutes))} min."
