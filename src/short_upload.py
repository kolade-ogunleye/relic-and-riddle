"""
src/short_upload.py
===================
The YouTube Short, private first (rc90; SHORTS_PRIVATE_FIRST). YouTube limits how many videos Upload-Post's customers
upload together each day; the limit resets at midnight Pacific Time and runs out during the day, so a Short uploaded
at its Reel's slot was refused (production, 22 and 24 Dec 2026). Here the approved Short is uploaded as PRIVATE soon
after the reset, and that same video is made public once its Reel has posted.

The rules that keep one public Short per episode:
  1. Every upload asks for "private", so a lost answer, a crash or a repeat leaves at most a private copy.
  2. Only one copy of a run can enter "releasing" (a unique index), and only that video id is ever made public.
  3. Only a fresh read of OUR channel's video says what is true. An edit's answer is Upload-Post's word: it records
     nothing. A video not shown to be on our channel is never changed or recorded.
  4. Before a copy is made public or another is uploaded, every known copy is read; one already public is the Short.
  5. A copy YouTube does not show leads to no upload until you answered "Not there" (🔎 Check YouTube Short).
  6. Whose Short it is, this module's or the public flow's, is written with the claim of the Reel's slot (claim_mark).
     A run with a "youtube-shorts" record belongs to the public flow and its ruling of 2026-12-19
     (publisher.find_short, settle_short, repost_short). Outside the slot, a copy is changed only after Upload-Post
     said, for this pass, that it knows no public upload of the Short; and a run with copies is uploaded in public
     only after they were read (before_public).
With no call from here a private copy stays private: a held, failed, moved or cancelled Reel needs nothing stopped.

States of a copy (table short_uploads, one row per upload; made on first use, ignored by earlier releases). MOVES is
the one table of what may follow what, and _move the one place that writes it:
  sending      being uploaded
  uploaded     Upload-Post named its video; not yet read on our channel
  private      read on our channel, private: ready
  releasing    chosen to be made public (its Reel has posted), until a read shows that it is
  public       read as public: recorded as the Short
  missing      YouTube does not show the copy being released: you answer 🔎 Check YouTube Short
  refused      not uploaded (the daily limit, or another refusal): a new upload in the next window
  deferred     Upload-Post postponed it and sends it by itself: never sent again meanwhile
  unconfirmed  no usable answer: read again by its key
  held         not uploaded early: the run's own release checks refuse it now (its slot says why)
  set_aside    a spare copy: the video or its text changed, or another copy came first. Never made public here

Answers as documented at docs.upload-post.com (guides/youtube-upload-limit, api/edit-post, api/youtube-videos,
api/youtube-channel, api/comments, api/upload-status).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from . import config, post_schedule
from .publication_lock import exclusive
from .publisher import (
    DAILY_LIMIT_CODE,
    OPERATOR_BY,
    RUNNING,
    SENDING_HERE,
    SHORT_CHANNEL,
    SHORT_SENDING_SECONDS,
    MetaPublisher,
    NotConfigured,
    PublishFailed,
    UploadPostPublisher,
    _never_sent,
    _results,
    _sender_alive,
    _when,
    _youtube_url,
    platform_words,
    short_request_id,
    short_sender,
    upload_post_said,
    youtube_short_fields,
)

log = logging.getLogger(__name__)

PACIFIC = ZoneInfo("America/Los_Angeles")   # YouTube's daily quotas reset at its midnight, summer time included
WINDOW_FROM = timedelta(minutes=15)         # the guide's "08:15 and 12:00 UTC", counted from the winter reset
WINDOW_TO = timedelta(hours=4)
AHEAD = timedelta(hours=48)                 # a booked Reel this near has its Short uploaded: two windows for most
UPLOAD_LOCK = "short-upload"                # one early upload at a time; never the lock a Reel posts under
MARK_PREFIX = "short-flow:"                 # whose Short a posted Reel's is (claim_mark)
TOLD_PREFIX = "short-told:"                 # what you were told of a run's Short (note)
READ_AGAIN = timedelta(minutes=10)          # an upload with no final answer, or not yet read, is asked about this often
READ_FOR = timedelta(hours=48)              # and no longer than this
CHECK_EVERY = timedelta(minutes=30)         # a ready copy is compared with the approved run, and read, this often
NEAR_SLOT = timedelta(minutes=5)            # and not this shortly before its Reel's slot
HELD_FOR = timedelta(hours=1)               # the release checks refused it: asked again after this
RELEASE_PAUSES = (60, 120, 240, 480, 900, 1800)   # seconds between tries to make a copy public; the last repeats
RELEASE_LATE = timedelta(hours=3)           # not public this long after the first try: it needs you (and goes on)
GONE_READS = 3                              # YouTube not showing a copy this many reads in a row: it needs you
LIMIT_DAYS = 3                              # refused under this many daily limits in a row: it needs you (and goes on)
CALL_TIMEOUT = (6, 25)                      # these calls send no video
DEFERRED_LATE = timedelta(hours=2)          # past its own time by this much, a postponed upload is unconfirmed
FARTHEST = timedelta(days=2)                # a time an answer names is believed only this far ahead
CHANNEL_FOR = 6 * 3600.0                    # the connected channel's id is read this rarely
WHY_LENGTH = 120                            # characters of another service's reason on a screen

# What may follow what: {state: {event: the state after it}}; "" is no row yet. Every write goes through _move or
# _insert (and _choose, the one move that also checks the run), which refuse anything else.
MOVES: dict[str, dict[str, str]] = {
    "": {"start": "sending", "hold": "held"},
    "held": {"hold": "held"},
    "sending": {"named": "uploaded", "postponed": "deferred", "refused": "refused", "unclear": "unconfirmed"},
    "deferred": {"named": "uploaded", "postponed": "deferred", "refused": "refused", "unclear": "unconfirmed"},
    "unconfirmed": {"named": "uploaded", "postponed": "deferred", "refused": "refused", "unclear": "unconfirmed",
                    "spare": "set_aside"},
    "refused": {},
    "uploaded": {"unread": "uploaded", "shown_private": "private", "not_ours": "unconfirmed", "gone": "missing",
                 "spare": "set_aside", "shown_public": "public"},
    "private": {"checked": "private", "gone": "missing", "chosen": "releasing", "spare": "set_aside",
                "shown_public": "public"},
    "releasing": {"wait": "releasing", "gone": "missing", "spare": "set_aside", "shown_public": "public"},
    "missing": {"wait": "missing", "shown_again": "releasing", "shown_private": "private",
                "not_there": "set_aside", "spare": "set_aside", "shown_public": "public"},
    "public": {"commented": "public"},
    "set_aside": {"shown_public": "public", "undone": "missing"},
}
STATES = tuple(state for state in MOVES if state)
CHOSEN = ("releasing", "public", "missing")   # at most one copy of a run, ever (the unique index)
OPEN = ("sending", "deferred", "unconfirmed", "uploaded", "private", *CHOSEN)   # no other upload beside one of these
VISIBLE = ("public", "unlisted")              # what others can open
_QUOTA_CODES = ("youtube_daily_budget_exhausted", "youtube_shared_budget_exhausted", "youtube_quota_exhausted")
PRIVATE_COPY = "private_copy"                 # in a record your "It's on YouTube" wrote: the copy it answered for
_VIDEO_ID = re.compile(r"(?:[?&]v=|/shorts/|youtu\.be/)([A-Za-z0-9_-]{6,})")
_CHANNEL: dict[str, tuple[float, str]] = {}   # {profile: (when it was read, the connected channel's id)}


# ---------------------------------------------------------------------------------------------- the daily window
def _reset(day: date) -> datetime:
    return datetime.combine(day, clock(0), tzinfo=PACIFIC).astimezone(UTC)


def last_reset(now: datetime) -> datetime:
    """The latest reset of the daily upload limit at or before `now` (midnight Pacific Time), in UTC."""
    return _reset(now.astimezone(PACIFIC).date())


def in_window(now: datetime) -> bool:
    """Whether `now` is in the hours after a reset when the shared limit is least likely to be used up."""
    return WINDOW_FROM <= now - last_reset(now) < WINDOW_TO


def next_window(now: datetime) -> datetime:
    """The start of the next upload window: today's when it has not begun, else the next day's."""
    today = last_reset(now) + WINDOW_FROM
    return today if now < today else _reset(now.astimezone(PACIFIC).date() + timedelta(days=1)) + WINDOW_FROM


def next_public_time(now: datetime) -> datetime:
    """When a Short uploaded the night after its Reel goes public: the next Reel posting time (REEL_POST_TIMES)."""
    today = now.astimezone(post_schedule.tz()).date()
    times = [datetime.combine(today + timedelta(days=d), clock.fromisoformat(t.zfill(5)), tzinfo=post_schedule.tz())
             for d in (0, 1) for t in config.REEL_POST_TIMES]
    return min((t.astimezone(UTC) for t in times if t >= now), default=now)


# ----------------------------------------------------------------------------------------------------- the table
def ensure_schema(db: Any) -> None:
    with db._conn() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS short_uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, request_id TEXT UNIQUE, state TEXT NOT NULL,
            video_id TEXT, content TEXT, next_at REAL NOT NULL DEFAULT 0, detail_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS short_uploads_run ON short_uploads (run_id)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS short_uploads_chosen ON short_uploads (run_id) "
                     "WHERE state IN ('releasing', 'public', 'missing')")


def _query(db: Any, where: str, args: tuple = ()) -> list[dict[str, Any]]:
    try:
        with db._conn() as conn:
            found = conn.execute(f"SELECT * FROM short_uploads WHERE {where} ORDER BY id", args).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):   # nothing was ever uploaded this way here
            return []
        raise
    rows = []
    for row in found:
        try:
            detail = json.loads(row["detail_json"] or "{}")
        except ValueError:
            detail = {}
        rows.append({**dict(row), "detail": detail if isinstance(detail, dict) else {}})
    return rows


def has_upload_record(conn: sqlite3.Connection, run_id: str) -> bool:
    """A preflight hold has no upload. Protect all requests, copies and uncertain states."""
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='short_uploads'").fetchone()
    return bool(exists and conn.execute(
        "SELECT 1 FROM short_uploads WHERE run_id=? AND (state IS NOT 'held' OR request_id IS NOT NULL "
        "OR video_id IS NOT NULL OR content IS NOT NULL)", (run_id,)).fetchone())


def copies(db: Any, run_id: str) -> list[dict[str, Any]]:
    """The run's copies, oldest first, each with its "detail" read."""
    return _query(db, "run_id = ?", (run_id,))


def private_copies(db: Any) -> list[dict[str, Any]]:
    """Every copy read as private on our channel, ready for its Reel."""
    return _query(db, "state = 'private' AND video_id IS NOT NULL")


def copy_states(db: Any, run_id: str) -> list[list[Any]]:
    """[id, state] of the run's copies: what a confirmation about its Short is bound to (control._short_binding)."""
    return [[r["id"], r["state"]] for r in copies(db, run_id)]


def after(state: str, event: str) -> str:
    """The state `event` leads to from `state` (MOVES), or ValueError: that never happens to such a copy."""
    if event not in MOVES[state]:
        raise ValueError(f"a Short's copy that is {state or 'not there yet'} cannot be {event}")
    return MOVES[state][event]


def _insert(db: Any, run_id: str, event: str, request_id: str | None, detail: dict[str, Any], *,
            content: str | None = None, next_at: float = 0.0, at: datetime | None = None) -> int:
    now = (at or datetime.now(UTC)).isoformat()
    with db._conn() as conn:
        if event == "start":
            from .booked_version import may_send
            conn.execute("BEGIN IMMEDIATE")
            if not may_send(conn, db, run_id, at or datetime.now(UTC)):
                return 0
        return conn.execute(
            "INSERT INTO short_uploads (run_id, request_id, state, content, next_at, detail_json, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, request_id, after("", event), content, next_at, json.dumps(detail, default=str), now,
             now)).lastrowid


def _approved_release(conn: Any, db: Any, run_id: str, now: datetime) -> bool:
    """At choice and just before changing visibility, the same posted Reel must still own the Short."""
    from .booked_version import may_send

    return bool(conn.execute(
        "SELECT 1 FROM runs r WHERE r.run_id=? AND r.status='published' AND NOT EXISTS "
        "(SELECT 1 FROM publications p WHERE p.run_id=r.run_id AND p.channel=? AND p.status!='simulated')",
        (run_id, SHORT_CHANNEL)).fetchone()) and may_send(conn, db, run_id, now)


def _move(db: Any, row: dict[str, Any], event: str, *, next_at: float | None = None, video_id: str | None = None,
          releasing_at: datetime | None = None, **detail: Any) -> bool:
    """`event` happens to `row` (MOVES), with `detail` merged into its own, only while it still has the state it was
    read in: two passes, a tap and the slot never both act on one copy. Updates `row` when it applied."""
    state, kept = after(row["state"], event), {**row["detail"], **detail}
    video = row["video_id"] if video_id is None else video_id or None
    due = float(row["next_at"] if next_at is None else next_at)
    try:
        with db._conn() as conn:
            if releasing_at is not None:
                conn.execute("BEGIN IMMEDIATE")
                if not _approved_release(conn, db, row["run_id"], releasing_at):
                    return False
            done = conn.execute("UPDATE short_uploads SET state = ?, next_at = ?, video_id = ?, detail_json = ?, "
                                "updated_at = ? WHERE id = ? AND state = ?",
                                (state, due, video, json.dumps(kept, default=str), datetime.now(UTC).isoformat(),
                                 row["id"], row["state"])).rowcount == 1
    except sqlite3.IntegrityError:   # another copy of the run is the one being made public
        return False
    if done:
        row.update(state=state, next_at=due, video_id=video, detail=kept)
    return done


# ------------------------------------------------------------------------------------------- whose Short is it
def _public_records(db: Any, run_id: str) -> list[dict[str, Any]]:
    """The run's "youtube-shorts" records (a dry run's aside)."""
    return [p for p in db.list_publications(run_id)
            if p.get("channel") == SHORT_CHANNEL and p.get("status") != "simulated"]


def switched_on() -> bool:
    return bool(config.YOUTUBE_SHORTS and config.SHORTS_PRIVATE_FIRST)


def _mark(db: Any, run_id: str) -> tuple[str, datetime | None]:
    """(whose Short the posted Reel's is: "private", "public" or "" when no claim said it, when its slot was
    claimed)."""
    try:
        said = json.loads(db.get_setting(MARK_PREFIX + run_id) or "{}")
        since = _when(said.get("since"))
        return str(said.get("flow") or ""), datetime.fromtimestamp(since, UTC) if since else None
    except (ValueError, AttributeError, OverflowError, OSError):
        return "", None


def claim_mark(db: Any, run_id: str, now: datetime | None = None) -> dict[str, str]:
    """The setting that says whose Short this Reel's will be, for db.claim_publication to write with its claim of the
    slot: before the Reel's upload begins, so it is never lost between the two. Empty (nothing is written) while the
    switch is off and the run has no private copy: as earlier releases."""
    if _public_records(db, run_id):
        return {}
    flow = "private" if switched_on() else "public" if copies(db, run_id) else ""
    return {MARK_PREFIX + run_id: json.dumps(
        {"flow": flow, "since": (now or datetime.now(UTC)).isoformat()})} if flow else {}


def _posted(db: Any, run_id: str) -> bool:
    return (db.get_run(run_id) or {}).get("status") == "published"


def owe(db: Any, run_id: str, now: datetime | None = None, flow: str = "private", ask_at: float = 0) -> None:
    """Marks a posted Reel's Short as this module's (or the public flow's). `ask_at`: when Upload-Post, which could not
    say whether the public upload was made, is asked again (_ask_at)."""
    db.set_setting(MARK_PREFIX + run_id, json.dumps({"flow": flow, "since": (now or datetime.now(UTC)).isoformat(),
                                                     **({"ask_at": ask_at} if ask_at else {})}))


def owns(db: Any, run_id: str) -> bool:
    """Whether the run's Short is this module's. With a "youtube-shorts" record it never is. A copy already being made
    public always is, whatever the switch says now. Else the switch is on and, once the Reel has posted, its slot was
    claimed for a private-first Short; one with no mark only when it has a copy (release asks first whether the public
    flow sent one too)."""
    if not switched_on() and not any(c["state"] in CHOSEN for c in copies(db, run_id)):
        return False
    if _public_records(db, run_id):
        return False
    rows = copies(db, run_id)
    if any(c["state"] in CHOSEN for c in rows):
        return True
    if (db.get_run(run_id) or {}).get("status") not in ("publishing", "published", "publish_unknown"):
        return True
    flow = _mark(db, run_id)[0]
    return flow == "private" or (not flow and any(c["state"] in OPEN for c in rows))


def _lost(db: Any, run_id: str, now: datetime) -> bool:
    """Whether a posted Reel's Short went to the public flow (its mark) and nothing was ever recorded of it: its upload
    was cut off. Only RELEASE_LATE after the mark, and not while this process is still making that upload."""
    flow, since = _mark(db, run_id)
    return flow == "public" and _posted(db, run_id) and not _public_records(db, run_id) \
        and now - (since or now) >= RELEASE_LATE and short_request_id(run_id) not in SENDING_HERE


def _ask_at(db: Any, run_id: str) -> float:
    try:
        return float(json.loads(db.get_setting(MARK_PREFIX + run_id) or "{}").get("ask_at") or 0)
    except (ValueError, TypeError, AttributeError):
        return 0.0


def unfinished(db: Any) -> bool:
    """Whether a copy is being made public: that ends even with the switch turned off."""
    return bool(_query(db, "state IN ('releasing', 'missing')"))


# ------------------------------------------------------------------------------------------ reading the answers
def video_id_of(record: Any) -> str | None:
    """The YouTube video id a result names: in its link, else its own id field."""
    if not isinstance(record, dict):
        return None
    for name in ("post_url", "url"):
        if found := _VIDEO_ID.search(str(record.get(name) or "")):
            return found[1]
    return next((str(record[name]) for name in ("platform_post_id", "video_id", "post_id")
                 if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", str(record.get(name) or ""))), None)


def _ahead(value: Any, now: datetime) -> float | None:
    """A time an answer names, when it can be meant: not unreadable, not long past, at most FARTHEST ahead."""
    at = _when(value)
    if at is None or not math.isfinite(at) or not -86400 <= at - now.timestamp() <= FARTHEST.total_seconds():
        return None
    return at


def read_answer(answer: Any, now: datetime, refusal: bool = False) -> dict[str, Any]:
    """An upload's status answer as {"outcome": "named" (with "video_id"), "postponed" (with "until": Upload-Post sends
    it by itself, "Nothing. Don't send it again."), "refused" (with "why", and "limit": the daily one) or "unclear":
    nothing final is known}. `refusal`: the upload's own HTTP answer refused it, so its words are the reason."""
    if not isinstance(answer, dict):
        return {"outcome": "unclear"}
    youtube = [r for r in _results(answer) if str(r.get("platform") or "youtube").lower() == "youtube"]
    done = next((r for r in youtube if r.get("success") is True and not r.get("skipped") and video_id_of(r)), None)
    if done:
        return {"outcome": "named", "video_id": video_id_of(done)}
    if str(answer.get("status") or "").lower() in (*RUNNING, "retryable", "not_found"):
        return {"outcome": "unclear"}
    failed = next((r for r in youtube if r.get("success") is False or r.get("skipped")), answer if refusal else None)
    if failed is None or str(failed.get("error_code") or "") == "IDEMPOTENCY_KEY_IN_USE":
        return {"outcome": "unclear"}
    if until := _ahead(failed.get("retry_at") or answer.get("retry_at"), now):
        return {"outcome": "postponed", "until": until}
    if str(failed.get("error_code") or "").startswith(DAILY_LIMIT_CODE):
        return {"outcome": "refused", "limit": True, "why": DAILY_LIMIT_CODE}
    why = platform_words(failed) or str(failed.get("error_code") or failed.get("skip_reason") or "")
    return {"outcome": "refused", "limit": False, "why": why} if why else {"outcome": "unclear"}


class YouTubeVideos:
    """The calls on the videos already on the connected channel. None of them uploads anything."""

    def __init__(self, up: UploadPostPublisher):
        self.up = up

    def _call(self, method: str, path: str, **kw: Any) -> tuple[int, dict[str, Any]]:
        """(HTTP status, answer); status 0 when no answer came."""
        try:
            answer = requests.request(method, f"{self.up.base_url}/uploadposts/{path}", headers=self.up._headers(),
                                      timeout=CALL_TIMEOUT, **kw)
        except requests.RequestException as e:
            return 0, {"error": f"Upload-Post did not answer ({type(e).__name__})"}
        body = self.up._json(answer)
        return answer.status_code, body if isinstance(body, dict) else {}

    def channel(self) -> str | None:
        """The connected channel's id, read every CHANNEL_FOR seconds; YOUTUBE_CHANNEL_ID when it cannot be read."""
        read, known = _CHANNEL.get(self.up.user, (0.0, ""))
        if known and time.time() - read < CHANNEL_FOR:
            return known
        code, body = self._call("GET", "youtube/channel", params={"user": self.up.user})
        said = body.get("channel")
        named = said.get("id") if code == 200 and isinstance(said, dict) else None
        if isinstance(named, str) and named.startswith("UC"):
            _CHANNEL[self.up.user] = (time.time(), named)
            return named
        return known or config.YOUTUBE_CHANNEL_ID or None

    def read(self, ids: list[str]) -> dict[str, str]:
        """{video id: its privacyStatus on our channel, "missing" (YouTube does not show it) or "other" (another
        channel's)}. One that could not be read, or not be told whose it is, is not in it. YouTube shows a private
        video to its owner only, so one read as private is ours."""
        if not ids:
            return {}
        code, body = self._call("GET", "youtube/videos", params={"user": self.up.user, "ids": ",".join(ids),
                                                                 "parts": "status,snippet"})
        if code != 200 or body.get("success") is not True:
            return {}
        items, gone = body.get("items"), body.get("not_found")
        out = {i: "missing" for i in gone if i in ids} if isinstance(gone, list) else {}
        for item in items if isinstance(items, list) else []:
            status = item.get("status") if isinstance(item, dict) else None
            privacy = status.get("privacyStatus") if isinstance(status, dict) else None
            if not isinstance(privacy, str) or item.get("id") not in ids:
                continue
            snippet = item.get("snippet")
            theirs, ours = (snippet.get("channelId") if isinstance(snippet, dict) else None), None
            if privacy != "private":
                ours = self.channel()
                if not theirs or not ours:
                    continue
            out[item["id"]] = privacy if theirs == ours or privacy == "private" else "other"
        return out

    def edit_body(self, video_id: str, privacy: str, ai: bool) -> dict[str, Any]:
        """The AI declaration goes again with the change when the Short needs it: Upload-Post echoes the video's
        status only for the fields sent beside the privacy, and YouTube gives this flag in no other answer."""
        return {"platform": "youtube", "user": self.up.user, "post_id": video_id, "privacyStatus": privacy,
                **({"containsSyntheticMedia": True} if ai else {})}

    def make_public(self, video_id: str, privacy: str, ai: bool, now: datetime) -> dict[str, Any]:
        """Asks for `privacy` on that one video. {"ok", "refused" (a clear refusal: nothing changed), "privacy" and
        "ai" as the answer echoes them (None: not said), "why", "quota": YouTube's allowance for changes is used up,
        "until": when that ends}."""
        code, body = self._call("POST", "posts/edit", json=self.edit_body(video_id, privacy, ai))
        status = body.get("status")
        status = status if isinstance(status, dict) else {}
        flag, ok = status.get("containsSyntheticMedia"), 0 < code < 400 and body.get("success") is True
        out: dict[str, Any] = {"ok": ok, "refused": 400 <= code < 500, "privacy": status.get("privacyStatus"),
                               "ai": flag if isinstance(flag, bool) else None, "why": "", "quota": False, "until": None}
        if ok:
            return out
        named = str(body.get("error_code") or body.get("youtube_reason") or "")
        out["quota"] = named in _QUOTA_CODES or "quota" in f"{named} {platform_words(body)}".lower()
        if out["quota"] or code == 429:
            wait = body.get("retry_after")
            out["until"] = _ahead(body.get("resets_at"), now) or _ahead(
                now.timestamp() + wait if isinstance(wait, (int, float)) and not isinstance(wait, bool) else None, now)
        said = upload_post_said(body)
        out["why"] = f"Upload-Post answered HTTP {code}" if said == "no reason given" else said
        return out

    def comment(self, video_id: str, text: str) -> str:
        """"sent", "refused" or "unclear"."""
        code, body = self._call("POST", "comments/create", json={
            "platform": "youtube", "user": self.up.user, "post_id": video_id, "message": text})
        if 0 < code < 400 and body.get("success") is True:
            return "sent"
        return "refused" if 400 <= code < 500 else "unclear"


# --------------------------------------------------------------------------------------------------- the actions
def content_of(envelope: dict[str, Any]) -> str:
    """What a private copy was made from: the video's and the captions' bytes, its text and its AI label. A copy is
    made public only while this is still what the approved run would send. The first comment is not part of it: it is
    sent after the release, as approved then."""
    video = Path(envelope["media"]["video_path"])
    digest = hashlib.sha256()
    for path in (video, video.with_suffix(".srt")):
        if path.is_file():
            with open(path, "rb") as handle:
                while chunk := handle.read(1 << 20):
                    digest.update(chunk)
        digest.update(b"|")
    fields = {k: v for k, v in youtube_short_fields(envelope["metadata"]).items() if k != "first_comment"}
    digest.update(json.dumps([fields, bool(envelope["metadata"]["is_ai_generated"])], sort_keys=True,
                             ensure_ascii=False).encode())
    return digest.hexdigest()


def form_uploaded(envelope: dict[str, Any], content: str, releasing: bool = True) -> dict[str, Any] | None:
    """The envelope a private copy was made from, when the approved run still has it, else None. An approved run has two
    forms of its text (rc91: short captions while the credits page stands, else the full credits): a copy uploaded in
    the one is not out of date because the other would be sent now. When it is made public (`releasing`) a copy with the
    short captions needs the credits page they name: without it the copy is out of date, and the Short goes up with its
    full credits instead of waiting."""
    if content_of(envelope) == content:
        return envelope
    if isinstance(envelope.get("other_form"), dict) and not (releasing and envelope["credits"]["form"] == "full"):
        other = {**envelope, "metadata": envelope["other_form"]}
        if content_of(other) == content:
            return other
    return None


@contextlib.contextmanager
def _sending(key: str) -> Iterator[None]:
    """While this process makes the upload `key`. A "sending" row this process wrote and is not making any more
    (its answer could not be kept, say) has ended without an answer (settle)."""
    SENDING_HERE.add(key)
    try:
        yield
    finally:
        SENDING_HERE.discard(key)


def _still_sending(row: dict[str, Any], now: datetime) -> bool:
    if row["request_id"] in SENDING_HERE:
        return True
    alive = _sender_alive(row["detail"])
    if alive and row["detail"].get("pid") == os.getpid():
        return False
    return now.timestamp() - _made(row) < SHORT_SENDING_SECONDS if alive is None else alive


def _made(row: dict[str, Any]) -> float:
    return _when(row["created_at"]) or 0.0


@contextlib.contextmanager
def _alone(run_id: str) -> Iterator[None]:
    """One run's step: what goes wrong in it stops no other run's."""
    try:
        yield
    except Exception as e:
        log.exception("The YouTube Short of %s: this step failed and is tried again: %s", run_id, e)


class PrivateShorts:
    """`prepare(run_id)` gives the run's checked envelope (its approval, release checks and copy) or raises why not;
    `dry(run_id)` says whether this service may only build and log the requests of the run."""

    def __init__(self, db: Any, publisher: MetaPublisher, prepare: Callable[[str], dict[str, Any]],
                 dry: Callable[[str], bool]):
        self.db, self.publisher, self.prepare, self.dry = db, publisher, prepare, dry

    def _up(self) -> UploadPostPublisher | None:
        """The uploader, only when it is set up, and never in an isolated recovery copy."""
        if (config.BASE_DIR / ".restore-isolated").exists():
            return None
        return next((p for p in self.publisher.publishers if isinstance(p, UploadPostPublisher) and p.configured()),
                    None)

    def _checked(self, run_id: str) -> dict[str, Any]:
        """The run's envelope, its release checks passed; raises ValueError why not."""
        try:
            return self.prepare(run_id)
        except ValueError:
            raise
        except Exception as e:   # a check that could not run holds the Short, never uploads or releases it
            log.warning("The YouTube Short of %s could not be checked: %r", run_id, e)
            raise ValueError(f"it could not be checked ({type(e).__name__})") from e

    def not_there(self, run_id: str) -> bool:
        """Your answer "Not there" for the copy YouTube does not show: it no longer stands in the way of another. False
        while another action on the Short runs: nothing was noted."""
        with self.publisher.short_action(run_id) as mine:
            for row in copies(self.db, run_id) if mine else []:
                if row["state"] == "missing":
                    _move(self.db, row, "not_there", not_there=True, why="you said it is not on YouTube")
            return mine

    # -- which Shorts to upload now
    def _booked(self, now: datetime) -> list[tuple[datetime, str]]:
        """(its slot, its run) of each Reel booked within AHEAD, the soonest first."""
        from .booked_version import posting_blocked
        found = []
        for post in self.db.list_scheduled_posts(("pending",)):
            if post["kind"] != "reel" or posting_blocked(self.db, post["run_id"], now):
                continue
            try:
                at = post_schedule.booking_time(post["due_at"])
            except ValueError:   # an unreadable time is held at its slot
                continue
            if at and now < at <= now + AHEAD:
                found.append((at, post["run_id"]))
        return sorted(found)

    def due(self, now: datetime) -> list[str]:
        """The runs whose Short is to be uploaded now, the most urgent first: those whose Reel has posted, then the
        booked Reels, each at most once per daily limit. In the window; outside it only when the Reel posts before the
        next one and nothing was tried since the reset."""
        if not switched_on():
            return []
        with self.db._conn() as conn:
            marked = conn.execute("SELECT s.key FROM settings s JOIN runs r ON r.run_id = substr(s.key, ?) "
                                  "WHERE s.key LIKE ? AND s.value != '' AND r.status = 'published'",
                                  (len(MARK_PREFIX) + 1, MARK_PREFIX + "%")).fetchall()
        wanted = {row[0][len(MARK_PREFIX):]: now for row in marked}
        for at, run_id in self._booked(now):
            wanted.setdefault(run_id, at)
        return [run_id for run_id, at in wanted.items() if self._wants_upload(run_id, at, now)]

    def _wants_upload(self, run_id: str, reel_at: datetime, now: datetime) -> bool:
        run = self.db.get_run(run_id) or {}
        payload = run.get("script_payload") or {}
        if not run.get("master_video_path") or run.get("content_format") == "deep_dive" \
                or (payload.get("delivery_profile") or "reel_9x16") not in ("reel", "reel_9x16") \
                or not owns(self.db, run_id):
            return False
        rows = copies(self.db, run_id)
        if any(r["next_at"] > now.timestamp() for r in rows if r["state"] in ("refused", "held")):
            return False
        if self._up() is None or self.dry(run_id):   # its requests are built and logged, once per HELD_FOR
            return True
        if any(r["state"] in OPEN and not _given_up(r, now) for r in rows):
            return False
        reset = last_reset(now)
        tried = any(_made(r) >= reset.timestamp() for r in rows
                    if r["state"] not in ("held", "set_aside") and not r["detail"].get("not_sent"))
        if tried or now - reset < WINDOW_FROM:
            return False
        return in_window(now) or reel_at < next_window(now)

    # -- the upload
    def upload(self, run_id: str, now: datetime | None = None) -> dict[str, Any]:
        """One private upload of the run's Short, under a key of its own. {"state": the copy's state, "busy",
        "unread" (a known copy could not be read, so nothing was sent) or "settled"} and "tell" (see release). Its
        lock is its own, so a Reel or carousel due meanwhile posts as usual."""
        now = now or datetime.now(UTC)
        with exclusive(self.db.db_path, UPLOAD_LOCK) as mine:
            if not mine:
                return {"state": "busy"}
            with self.publisher.short_action(run_id) as held:
                if not held:
                    return {"state": "busy"}
                ensure_schema(self.db)
                return self._upload(run_id, now)

    def _upload(self, run_id: str, now: datetime) -> dict[str, Any]:
        from .booked_version import posting_blocked
        if posting_blocked(self.db, run_id, now):
            return {"state": "busy"}
        rows = copies(self.db, run_id)
        if not owns(self.db, run_id) or any(r["state"] in OPEN and not _given_up(r, now) for r in rows):
            return {"state": "settled"}
        up = self._up()
        if up is not None and not self.dry(run_id):   # rule 4: a copy already public is the Short; an unread one may be
            seen = YouTubeVideos(up).read([r["video_id"] for r in rows if r["video_id"]])
            for row in rows:
                if row["video_id"] and seen.get(row["video_id"]) in VISIBLE:
                    return self._found_public(row, now)
            if any(r["video_id"] and r["video_id"] not in seen and not r["detail"].get("not_there") for r in rows):
                return {"state": "unread"}
        try:
            envelope = self._checked(run_id)
            gate = self.publisher.voice_gate(run_id, "YouTube Short")   # QF-127: the one gate of a master's audio
            if gate["blocked"]:
                raise ValueError(gate["error"])
        except ValueError as e:   # the slot runs the same checks and says so to you
            return self._held(run_id, rows, str(e), now)
        if posting_blocked(self.db, run_id, now):
            return {"state": "busy"}
        n = 1 + max((int(str(r["request_id"]).rsplit(":", 1)[1]) for r in rows if r["request_id"]), default=0)
        key = f"{run_id}:youtube-short:early:{n}"   # never a key of the public flow (publisher.short_request_id)
        envelope = dict(envelope, short_private=True, short_request_id=key)
        if up is None or self.dry(run_id):
            self.simulate(envelope)
            return self._held(run_id, rows, "a dry run: nothing is sent", now, log_it=False)
        for row in rows:   # an earlier upload whose outcome was never known may have left a copy
            if row["state"] == "unconfirmed":
                _move(self.db, row, "spare", why="its upload was never confirmed", maybe=True)
        fields = youtube_short_fields(envelope["metadata"])
        with _sending(key):
            row_id = _insert(self.db, run_id, "start", key, {
                "ai": bool(envelope["metadata"]["is_ai_generated"]), "caption": fields["description"],
                **short_sender()}, content=content_of(envelope), at=now)
            if not row_id:
                return {"state": "busy"}
            row = next(r for r in copies(self.db, run_id) if r["id"] == row_id)
            log.info("Uploading the YouTube Short of %s as private (%s).", run_id, key)
            self._outcome(row, self._send(lambda: up.publish_short(envelope), now), now)
        out = {"state": row["state"], "why": row["detail"].get("why")}
        if row["state"] == "uploaded":
            out = self._look(up, row, now)
        log.info("The private upload of %s: %s.", run_id, row["state"])
        return out

    def _send(self, send: Callable[[], dict[str, Any]], now: datetime) -> dict[str, Any]:
        """Makes the upload; what it came to, as read_answer says it. Whatever goes wrong is an outcome."""
        try:
            return read_answer(send().get("raw"), now)
        except NotConfigured:
            return {"outcome": "refused", "not_sent": True, "why": "Upload-Post is not set up"}
        except PublishFailed as e:
            cause = e.__cause__
            if isinstance(cause, Exception):
                return {"outcome": "refused", "not_sent": True, "why": "Upload-Post could not be reached"} \
                    if _never_sent(cause) else {"outcome": "unclear"}   # it broke while the video was being sent
            return read_answer(getattr(e, "answer", None), now, refusal=True)
        except Exception as e:   # no answer, one that cannot be read, a file that cannot
            log.warning("The private upload of a YouTube Short gave no usable answer: %r", e)
            return {"outcome": "unclear"}

    def _held(self, run_id: str, rows: list[dict[str, Any]], why: str, now: datetime,
              log_it: bool = True) -> dict[str, Any]:
        if log_it:
            log.info("The YouTube Short of %s is not uploaded early: %s", run_id, why)
        until, kept = (now + HELD_FOR).timestamp(), next((r for r in rows if r["state"] == "held"), None)
        if kept:
            _move(self.db, kept, "hold", next_at=until, why=why[:300])
        else:
            _insert(self.db, run_id, "hold", None, {"why": why[:300]}, next_at=until)
        # posted: no slot is left to say it
        return {"state": "held", "why": why, "tell": ["blocked"] if log_it and _posted(self.db, run_id) else []}

    def simulate(self, envelope: dict[str, Any]) -> None:
        """A dry run: its requests (upload, release, first comment) in one log line. Nothing is sent."""
        up, meta = self._up() or UploadPostPublisher(api_key="", user=""), envelope["metadata"]
        upload, _ = up.short_request({"short_request_id": f"{envelope['run_id']}:youtube-short:early:1", **envelope,
                                      "short_private": True})
        release = YouTubeVideos(up).edit_body("<its video id>", config.YOUTUBE_SHORTS_PRIVACY,
                                              bool(meta["is_ai_generated"]))
        log.info("Dry run: the YouTube Short of %s was not sent. Its requests: %s", envelope["run_id"], json.dumps(
            {"upload": [f for f in upload if f[0] != "user"], "release": {**release, "user": ""},
             "first_comment": youtube_short_fields(meta)["first_comment"]}, ensure_ascii=False))

    def _outcome(self, row: dict[str, Any], found: dict[str, Any], now: datetime) -> None:
        """Records what an upload came to (read_answer)."""
        outcome, why = found["outcome"], str(found.get("why") or "")[:300]
        if outcome == "named":
            _move(self.db, row, "named", video_id=found["video_id"], next_at=0, why="", until=None)
        elif outcome == "postponed":
            _move(self.db, row, "postponed", until=found["until"], why=DAILY_LIMIT_CODE,
                  next_at=max(found["until"], now.timestamp()) + READ_AGAIN.total_seconds())
        elif outcome == "refused":
            not_sent = bool(found.get("not_sent"))
            _move(self.db, row, "refused", why=why, limit=bool(found.get("limit")), not_sent=not_sent,
                  next_at=(now + READ_AGAIN).timestamp() if not_sent else 0)
        else:
            _move(self.db, row, "unclear", next_at=(now + READ_AGAIN).timestamp(), maybe=True)

    # -- what became of an upload
    def settle(self, now: datetime | None = None, ask: bool = True) -> list[tuple[str, dict[str, Any]]]:
        """Marks the uploads that ended without an answer and, with `ask`, reads (never sends) what became of them
        and of the postponed ones, and looks for each named video on our channel. [(run, what to tell)]."""
        now, up, told = now or datetime.now(UTC), self._up(), []
        for row in _query(self.db, "state = 'sending'"):
            if not _still_sending(row, now):
                self._outcome(row, {"outcome": "unclear"}, now)
        if up is None or not ask:
            return told
        for row in _query(self.db, "state IN ('unconfirmed', 'deferred', 'uploaded') AND next_at <= ?",
                          (now.timestamp(),)):
            with _alone(row["run_id"]):
                self._settle_one(up, row, now)
                if row["state"] == "uploaded":
                    with self.publisher.short_action(row["run_id"]) as mine:
                        if mine:
                            told.append((row["run_id"], self._look(up, row, now)))
        return told

    def _settle_one(self, up: UploadPostPublisher, row: dict[str, Any], now: datetime) -> None:
        if row["state"] == "uploaded":
            return
        if row["state"] == "unconfirmed" and now.timestamp() - _made(row) > READ_FOR.total_seconds():
            _move(self.db, row, "spare", why="its upload was never confirmed", maybe=True)
            return
        found = self._read(up, row["request_id"], now)
        if row["state"] == "deferred" and found["outcome"] in ("unclear", "postponed"):
            until = max(row["detail"].get("until") or 0, found.get("until") or 0)   # it goes by itself, for a while
            found = {"outcome": "postponed", "until": until} \
                if now.timestamp() < until + DEFERRED_LATE.total_seconds() else {"outcome": "unclear"}
        self._outcome(row, found, now)

    @staticmethod
    def _read(up: UploadPostPublisher, request_id: str, now: datetime) -> dict[str, Any]:
        """One upload's outcome from Upload-Post's status answer, else from its upload history."""
        found = read_answer(up.status_answer(request_id), now)
        if found["outcome"] != "unclear":
            return found
        item = next((i for i in (up.upload_history(request_id) or {}).get("history") or []
                     if i.get("success") is True and str(i.get("platform") or "").lower() == "youtube"
                     and i.get("request_id") == request_id and video_id_of(i)), None)
        return {"outcome": "named", "video_id": video_id_of(item)} if item else found

    def _look(self, up: UploadPostPublisher, row: dict[str, Any], now: datetime) -> dict[str, Any]:
        """The first look at an uploaded copy on our channel (rule 3): only then is it ready."""
        run_id, video = row["run_id"], row["video_id"]
        seen = YouTubeVideos(up).read([video]).get(video)
        if seen in VISIBLE:
            return self._found_public(row, now)
        if seen == "private":
            if _public_records(self.db, run_id) or any(
                    r["id"] != row["id"] and r["state"] in ("private", *CHOSEN) for r in copies(self.db, run_id)):
                _move(self.db, row, "spare", why="another copy came first")
            else:
                # Its Reel posted before the last reset and this went up at night: public at the next audience hour
                since = _mark(self.db, run_id)[1] if _posted(self.db, run_id) else None
                waits = since is not None and since < last_reset(now) and in_window(now)
                _move(self.db, row, "shown_private", why="", check_at=(now + CHECK_EVERY).timestamp(),
                      next_at=next_public_time(now).timestamp() if waits else 0, audience=waits)
        elif seen == "other":   # the id Upload-Post named is another channel's video: ours is not known
            _move(self.db, row, "not_ours", video_id="", next_at=(now + READ_AGAIN).timestamp(), maybe=True)
        elif seen == "missing" and now.timestamp() - _made(row) > DEFERRED_LATE.total_seconds() \
                and _move(self.db, row, "gone", why="YouTube does not show it"):
            return {"state": "missing", "tell": ["missing"]}
        else:
            _move(self.db, row, "unread", next_at=(now + READ_AGAIN).timestamp())
        return {"state": row["state"]}

    def _found_public(self, row: dict[str, Any], now: datetime) -> dict[str, Any]:
        """`row`'s video was just read on our channel as public (or unlisted): it is the run's Short, and is recorded
        as it. {"state": "public", "post_urls", "tell"}: "early" when its Reel has not posted (the record says so too,
        and the Reel's booking can still be cancelled: db.cancel_reel_bookings), "older" when it is not the copy that
        was to be made public."""
        run_id, detail = row["run_id"], row["detail"]
        tell = ["older"] if row["state"] == "set_aside" else []
        early = not _posted(self.db, run_id)
        if early:
            tell.append("early")
        if detail.get("ai") and detail.get("ai_answer") is not True:
            tell.append("ai")
        for other in copies(self.db, run_id):
            if other["id"] != row["id"] and other["state"] in ("private", "uploaded", "releasing", "missing"):
                _move(self.db, other, "spare", why="another copy is public")
        urls = {"youtube": f"https://www.youtube.com/shorts/{row['video_id']}"}
        self.publisher._short_published(
            run_id, self.publisher.short_rows(run_id),
            {"status": "published", "post_urls": urls, "request_id": row["request_id"],
             "platform_post_id": row["video_id"], **({"early": True} if early else {})},
            None, gate=self.publisher.voice_gate(run_id, "YouTube Short"), caption=detail.get("caption"))
        comments = bool(detail.get("comment")) and config.YOUTUBE_SHORTS_PRIVACY != "private" and "older" not in tell
        _move(self.db, row, "shown_public", next_at=0, why="", comment_state="due" if comments else "none")
        self.db.set_setting(MARK_PREFIX + run_id, "")
        return {"state": "public", "post_urls": urls, "tell": tell}

    def check_copies(self, now: datetime) -> list[tuple[str, dict[str, Any]]]:
        """The ready copies of booked Reels, each every CHECK_EVERY: read, and compared with the approved run now. One
        of an earlier version is set aside, so its new version is uploaded before the slot. [(run, what to tell)]."""
        up, told = self._up(), []
        if up is None or not switched_on():
            return told
        for at, run_id in self._booked(now):
            row = next((r for r in copies(self.db, run_id) if r["state"] == "private"), None)
            if row is None or at - now < NEAR_SLOT or self.dry(run_id) \
                    or float(row["detail"].get("check_at") or 0) > now.timestamp():
                continue
            with _alone(run_id), self.publisher.short_action(run_id) as mine:   # one that fails stops no other
                if not mine:
                    continue
                _move(self.db, row, "checked", check_at=(now + CHECK_EVERY).timestamp())
                seen = YouTubeVideos(up).read([row["video_id"]]).get(row["video_id"])
                if seen in VISIBLE:
                    told.append((run_id, self._found_public(row, now)))
                    continue
                try:
                    same = form_uploaded(self._checked(run_id), row["content"], releasing=False) is not None
                except ValueError:   # refused now: its slot says so, and the copy is compared again there
                    same = True
                if not same and seen in ("private", "missing"):
                    _move(self.db, row, "spare", why="the video or its text changed since it was uploaded")
        return told

    # -- the release
    def releases_due(self, now: datetime) -> list[str]:
        """The runs with a copy to make public now: one being made public whose pause is over, or a posted Reel's
        ready copy (whether or not its mark was kept: release asks then)."""
        chosen = _query(self.db, "state IN ('releasing', 'missing') AND next_at <= ?", (now.timestamp(),))
        ready = _query(self.db, "state = 'private' AND next_at <= ? AND run_id IN (SELECT run_id FROM runs WHERE "
                                "status = 'published')", (now.timestamp(),)) if switched_on() else []
        lost = [r["run_id"] for r in _query(self.db, "1") if _lost(self.db, r["run_id"], now)
                and _ask_at(self.db, r["run_id"]) <= now.timestamp()] if switched_on() else []
        return list(dict.fromkeys([r["run_id"] for r in chosen] + lost
                                  + [r["run_id"] for r in ready if owns(self.db, r["run_id"])]))

    def release(self, run_id: str, now: datetime | None = None,
                envelope: dict[str, Any] | None = None) -> dict[str, Any]:
        """Makes the run's private copy public, once its Reel has posted. {"state": "public" (with "post_urls"),
        "releasing", "missing", "none" (no copy of what is approved now), "held" or "busy"}, and "tell": what you are
        told of it (main._after_release). `envelope`: the one the slot has just checked and posted the Reel with;
        without it every release check runs again."""
        now = now or datetime.now(UTC)
        with self.publisher.short_action(run_id) as mine:
            if not mine:
                return {"state": "busy"}
            up = self._up()
            if up is None or self.dry(run_id):
                return {"state": "none"}
            return self._release(up, run_id, now, envelope)

    def _release(self, up: UploadPostPublisher, run_id: str, now: datetime,
                 envelope: dict[str, Any] | None) -> dict[str, Any]:
        rows = copies(self.db, run_id)
        row = next((r for r in rows if r["state"] in ("releasing", "missing")), None) or next(
            (r for r in reversed(rows) if r["state"] in ("private", "uploaded")), None)
        if row and row["state"] == "missing" and not row["detail"].get("release_started"):   # never chosen
            again = YouTubeVideos(up).read([row["video_id"]]).get(row["video_id"])
            if again in VISIBLE:
                return self._found_public(row, now)
            if again != "private" or not _move(self.db, row, "shown_private", next_at=0, why=""):
                _move(self.db, row, "wait", next_at=(now + CHECK_EVERY).timestamp())
                return {"state": "missing"}
        records = _public_records(self.db, run_id)
        if row is None and _lost(self.db, run_id, now):
            row = rows[-1]   # no copy to make public, but its cut-off public upload is asked about all the same
        if row is None or not _posted(self.db, run_id):
            return {"state": "none"}
        chosen = row["state"] in ("releasing", "missing")
        if not records and not (envelope and _mark(self.db, run_id)[0] == "private"):   # not in the slot's own call
            asked = self._public_upload(up, run_id)
            if asked is None:   # not known, so nothing is changed; asked again
                again = (now + READ_AGAIN).timestamp()
                if _lost(self.db, run_id, now):
                    owe(self.db, run_id, _mark(self.db, run_id)[1], "public", ask_at=again)
                event = {"private": "checked", "uploaded": "unread", "releasing": "wait", "missing": "wait"}
                if row["state"] in event:
                    _move(self.db, row, event[row["state"]], next_at=again, unasked=True,
                          why="Upload-Post could not be asked about earlier uploads")
                return {"state": row["state"] if chosen else "none"}
            owe(self.db, run_id, _mark(self.db, run_id)[1] or now, "public" if asked else "private")
            if asked:   # one was sent and never recorded: it is settled as any of unknown outcome is
                self._record_unknown(run_id, row)
                records = _public_records(self.db, run_id)
            row["detail"]["unasked"] = False
            if row["state"] not in OPEN:   # nothing to make public
                return {"state": "none", "tell": ["unsettled"] if asked else []}
        seen = YouTubeVideos(up).read([r["video_id"] for r in rows if r["video_id"]])
        now_seen = seen.get(row["video_id"])
        if records:   # its answer was recorded and then the program stopped; or an earlier release posted its own
            return self._beside_a_record(row, records, now_seen, now)
        public = next((r for r in rows if r["video_id"] and seen.get(r["video_id"]) in VISIBLE), None)
        if public:
            return self._found_public(public, now)
        if row["state"] == "uploaded":
            self._look(up, row, now)
            if row["state"] != "private":
                return {"state": row["state"]}
            now_seen = "private"
        if not chosen:
            try:
                current = envelope or self._checked(run_id)
                gate = self.publisher.voice_gate(run_id, "YouTube Short")
                if gate["blocked"]:
                    raise ValueError(gate["error"])
            except ValueError as e:
                _move(self.db, row, "checked", next_at=(now + HELD_FOR).timestamp(), why=str(e)[:300])
                return {"state": "held", "tell": ["held"]}
            if form_uploaded(current, row["content"]) is None:
                if now_seen in ("private", "missing"):
                    _move(self.db, row, "spare", why="the video or its text changed since it was uploaded")
                return {"state": "none"}
            if not self._choose(row, now, youtube_short_fields(current["metadata"])["first_comment"]):
                return self._release_refused(row, now, "none")
        unread = any(r["id"] != row["id"] and r["video_id"] and r["video_id"] not in seen for r in rows)
        return self._make_public(up, row, now_seen, unread, now)

    @staticmethod
    def _public_upload(up: UploadPostPublisher, run_id: str) -> bool | None:
        """Whether Upload-Post knows a public upload of the run's Short (its first key, which an upload cut off before
        it was recorded went under): its status, and when that says "no such upload" its history too. None when either
        could not be read."""
        key = short_request_id(run_id)
        answer = up.status_answer(key)
        if answer is None or answer.get("status") != "not_found":
            return None if answer is None else True
        past = up.upload_history(key)
        return None if past is None else bool(past["history"] or past["in_progress"])

    def _record_unknown(self, run_id: str, row: dict[str, Any]) -> None:
        """A public upload Upload-Post knows and nobody recorded, as any Short of unknown outcome (🔎 Check YouTube
        Short and the public flow's re-check settle it). `row`: a private copy of the same Short."""
        self.db.record_publication((self.db.get_run(run_id) or {}).get("topic_id"), run_id, SHORT_CHANNEL, "unknown", {
            "error": "Upload-Post knows a public upload of it that was never recorded",
            "request_id": short_request_id(run_id), "caption": row["detail"].get("caption")})

    def _beside_a_record(self, row: dict[str, Any], records: list[dict[str, Any]], seen: str | None,
                         now: datetime) -> dict[str, Any]:
        """A copy of a run that has a "youtube-shorts" record: its own (the program stopped before the copy was
        marked), or another upload's (an earlier release's after a rollback, or one never recorded). It is never
        changed again. Public itself, it is the Short unless the other is recorded as published: then there are two;
        beside one of unknown outcome you are asked to look for a second."""
        if any(f'"{row["request_id"]}"' in str(p.get("response_payload_json") or "") for p in records):
            _move(self.db, row, "shown_public", next_at=0,
                  comment_state="due" if row["detail"].get("comment") else "none")
            return {"state": "none"}
        other = any(p.get("status") == "published" for p in records)
        if seen in VISIBLE and not other:
            found, unknown = self._found_public(row, now), records[-1].get("status") == "unknown"
            return {**found, "tell": [*found["tell"], *(["second"] if unknown else [])]}
        if seen is None:   # it may be public: looked at again
            _move(self.db, row, {"private": "checked", "uploaded": "unread"}.get(row["state"], "wait"),
                  next_at=(now + READ_AGAIN).timestamp())
            return {"state": "none", "tell": [] if other else ["unsettled"]}
        _move(self.db, row, "spare", why="another upload is the Short", seen=seen)
        return {"state": "none", "tell": [] if other and seen not in VISIBLE else ["two" if other else "unsettled"]}

    def before_public(self, run_id: str, at_slot: bool = False) -> dict[str, Any] | None:
        """Asked before a run's Short is uploaded in public (its slot with the switch off, Post Short now): None when it
        may be, else what stands instead, as publish_short answers. A run with copies never gets a second Short: not
        beside a "youtube-shorts" record of any outcome, not beside a copy that is public, and not while a copy cannot
        be read. A ready copy YouTube does not show waits for your answer to 🔎 Check YouTube Short; a spare one it does
        not show was deleted. Not `at_slot` (whose claim is moments old), nor beside a public upload Upload-Post knows
        and nobody recorded: its request id gives the same upload back for 24 hours only."""
        if not copies(self.db, run_id) and not _public_records(self.db, run_id):
            return None
        with self.publisher.short_action(run_id) as mine:
            rows, records = copies(self.db, run_id), self.publisher.short_rows(run_id)
            done = next((r for r in records if r["status"] == "published"), None)
            if done:
                return {"status": "published", "post_urls": done["said"].get("post_urls") or {}}
            if any(r["status"] != "simulated" for r in records):
                return {"status": "unknown", "error": "an earlier upload of it is not settled: use 🔎 Check YouTube "
                                                      "Short"}
            up, known = self._up(), [r for r in rows if r["video_id"]]
            seen = YouTubeVideos(up).read([r["video_id"] for r in known]) if up else {}
            public = next((r for r in known if seen.get(r["video_id"]) in VISIBLE), None)
            if mine and public:
                found = self._found_public(public, datetime.now(UTC))
                return {"status": "published", **found}
            doubt = [r for r in known if not r["detail"].get("not_there") and seen.get(r["video_id"]) != "private"
                     and not (r["state"] == "set_aside" and seen.get(r["video_id"]) == "missing")]
            gone = next((r for r in doubt if r["state"] in ("private", "uploaded")
                         and seen.get(r["video_id"]) == "missing"), None)
            if mine and not public and gone and _move(self.db, gone, "gone", why="YouTube does not show it"):
                return {"status": "unknown", "state": "missing", "tell": ["missing"], "error":
                        "YouTube does not show its private copy, so nothing was uploaded: use 🔎 Check YouTube Short"}
            if not mine or public or doubt:
                return {"status": "unknown", "error": "its private copy could not be read as private on YouTube, so "
                                                      "nothing was uploaded; look in YouTube Studio, then try ▶️ Post "
                                                      "Short now"}
            asked = False if at_slot or up is None else self._public_upload(up, run_id)
            if asked is not False:
                if asked:
                    self._record_unknown(run_id, rows[-1])
                return {"status": "unknown", "error": "Upload-Post knows an earlier upload of it: use 🔎 Check YouTube "
                                                      "Short" if asked else "Upload-Post could not be asked about "
                                                      "earlier uploads of it; try again later"}
            owe(self.db, run_id, flow="public")   # before it is sent, so a stop leaves it said
            return None

    def _release_refused(self, row: dict[str, Any], now: datetime, fallback: str) -> dict[str, Any]:
        """A changed decision can persist. Leave the copy private and check hourly, as for the other release checks.

        A competing claim or a new receipt needs normal reconciliation. Never replace it with a delayed retry.
        """
        run = row["run_id"]
        if not _posted(self.db, run) or _public_records(self.db, run):
            return {"state": fallback}
        from .booked_version import may_send
        with self.db._conn() as conn:
            if may_send(conn, self.db, run, now):
                return {"state": fallback}
        event = "checked" if row["state"] == "private" else "wait"
        if not _move(self.db, row, event, next_at=(now + HELD_FOR).timestamp(), quota=False,
                     why="The booking or its approval changed. Check the Reel under Posting."):
            return {"state": fallback}
        return {"state": "held", "tell": ["held"]}

    def _choose(self, row: dict[str, Any], now: datetime, comment: str) -> bool:
        """The one step that chooses the copy to be made public: its Reel has posted, the run has no record of a
        Short, and no other copy was chosen (the unique index). `comment`: its first comment as approved now."""
        detail = {**row["detail"], "release_started": now.isoformat(), "why": "", "comment": comment}
        state = after(row["state"], "chosen")
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not _approved_release(conn, self.db, row["run_id"], now):
                return False
            try:
                done = conn.execute("UPDATE short_uploads SET state = ?, next_at = 0, detail_json = ?, updated_at = ? "
                                    "WHERE id = ? AND state = ?",
                                    (state, json.dumps(detail, default=str), now.isoformat(), row["id"],
                                     row["state"])).rowcount == 1
            except sqlite3.IntegrityError:
                return False
        if done:
            row.update(state=state, next_at=0.0, detail=detail)
        return done

    def _make_public(self, up: UploadPostPublisher, row: dict[str, Any], seen: str | None, others_unread: bool,
                     now: datetime) -> dict[str, Any]:
        """The chosen copy, just read as `seen` (not public). It is changed when that read shows it is not public yet;
        or when it could not be read, was never changed before and no other copy is unread. Recorded only by a read."""
        youtube, target, video = YouTubeVideos(up), config.YOUTUBE_SHORTS_PRIVACY, row["video_id"]
        if seen == target:   # Shorts are kept private here (YOUTUBE_SHORTS_PRIVACY)
            return self._found_public(row, now)
        if seen == "private":
            if row["state"] == "missing":
                _move(self.db, row, "shown_again", gone=0)
            _move(self.db, row, "wait", said_public=False, changed=False, gone=0)
        elif row["state"] == "missing":
            _move(self.db, row, "wait", next_at=(now + CHECK_EVERY).timestamp())
            return {"state": "missing"}
        changed = bool(row["detail"].get("changed"))   # a change worked, or had no clear answer: it may be public
        if seen == "missing" and not changed:
            gone = int(row["detail"].get("gone") or 0) + 1
            if gone >= GONE_READS and _move(self.db, row, "gone", why="YouTube does not show it", gone=gone,
                                            next_at=(now + CHECK_EVERY).timestamp()):
                return {"state": "missing", "tell": ["missing"]}
            return self._wait(row, now, "YouTube does not show it", gone=gone)
        if seen != "private" and (changed or others_unread or seen == "other"):
            return self._wait(row, now, "" if row["detail"].get("said_public") else "YouTube could not be read")
        if not _move(self.db, row, "wait", changed=True, releasing_at=now):
            return self._release_refused(row, now, "busy")
        edit = youtube.make_public(video, target, bool(row["detail"].get("ai")), now)
        if edit["ai"] is not None:
            row["detail"]["ai_answer"] = edit["ai"]
        again = youtube.read([video]).get(video)
        if again == target:
            return self._found_public(row, now)
        said = edit["ok"] and edit["privacy"] == target and again != "private"
        why = edit["why"] or (f"YouTube still shows it as {again}" if again in ("private", *VISIBLE) else
                              "YouTube did not confirm it")
        return self._wait(row, now, "" if said else why, until=edit["until"], quota=edit["quota"], said_public=said,
                          changed=again != "private" and not edit["refused"])

    def _wait(self, row: dict[str, Any], now: datetime, why: str, until: float | None = None,
              **detail: Any) -> dict[str, Any]:
        tries = int(row["detail"].get("tries") or 0) + 1
        pause = RELEASE_PAUSES[min(tries, len(RELEASE_PAUSES)) - 1]
        _move(self.db, row, "wait", tries=tries, why=why[:300], ai_answer=row["detail"].get("ai_answer"),
              next_at=max(now.timestamp() + pause, until or 0), **{"quota": False, **detail})
        return {"state": "releasing"}

    def comments(self) -> None:
        """The first comment of each Short made public, sent once, whatever the answer: YouTube takes none on a
        private video."""
        up = self._up()
        if up is None:
            return
        for run_id in dict.fromkeys(r["run_id"] for r in _query(self.db, "state = 'public'")
                                    if r["detail"].get("comment_state") == "due"):
            with self.publisher.short_action(run_id) as mine:
                row = next((r for r in copies(self.db, run_id) if r["state"] == "public"
                            and r["detail"].get("comment_state") == "due"), None)
                if not mine or row is None:
                    continue
                _move(self.db, row, "commented", comment_state="unclear")   # before it is sent
                said = YouTubeVideos(up).comment(row["video_id"], str(row["detail"].get("comment")))
                _move(self.db, row, "commented", comment_state=said)
                log.info("The first comment of %s's YouTube Short: %s.", run_id, said)


def _given_up(row: dict[str, Any], now: datetime) -> bool:
    """An upload with no answer from before the last reset: another private copy may be uploaded."""
    return row["state"] == "unconfirmed" and _made(row) < last_reset(now).timestamp()


def is_missing(db: Any, run_id: str) -> bool:
    """Whether the run's Short waits for your answer to 🔎 Check YouTube Short."""
    return owns(db, run_id) and any(c["state"] == "missing" for c in copies(db, run_id))


def settle_missing(db: Any, publisher: MetaPublisher, run_id: str, link: str | None) -> dict[str, Any]:
    """Your answer "It's on YouTube" for a copy YouTube does not show: recorded posted as your word
    (publisher.settle_short's answers), with the link you gave. Its Undo is undo_settled."""
    link = (link or "").strip() or None
    if link is not None and (len(link) > 300 or not _youtube_url(link)):
        return {"status": "refused", "error": "that is not a YouTube link (youtube.com or youtu.be)"}
    from .short_cover import link_problem
    if why := link_problem(db, run_id, link):
        return {"status": "refused", "error": why}
    with publisher.short_action(run_id) as held:
        if not held:
            return publisher._busy(run_id)
        row = next((r for r in copies(db, run_id) if r["state"] == "missing"), None)
        if row is None:
            return {"status": "settled"}
        payload = {"status": "published", "post_urls": {"youtube": link} if link else {},
                   "request_id": row["request_id"], PRIVATE_COPY: row["id"],
                   **({} if _posted(db, run_id) else {"early": True})}
        kept = publisher._short_published(run_id, publisher.short_rows(run_id), payload, OPERATOR_BY,
                                          caption=row["detail"].get("caption"),
                                          topic=(db.get_run(run_id) or {}).get("topic_id"))
        _move(db, row, "spare", why="you said it is on YouTube", not_there=True)
        return {"status": "published", "post_urls": payload["post_urls"], "row": kept} if kept else {
            "status": "settled"}


def undo_settled(db: Any, publisher: MetaPublisher, run_id: str, row: int) -> dict[str, Any] | None:
    """Undo of settle_missing (publisher.unsettle_short's answers), or None when the record `row` is no such answer: the
    record goes, and the copy waits for your answer again. It is never handed to the public flow, which would ask about
    the private upload and take its success for a public Short."""
    last = next(iter(reversed(publisher.short_rows(run_id))), None)
    if not last or int(last["id"]) != int(row) or PRIVATE_COPY not in last["said"]:
        return None
    with publisher.short_action(run_id) as held:
        if not held:
            return publisher._busy(run_id)
        copy = next((r for r in copies(db, run_id) if r["id"] == last["said"][PRIVATE_COPY]), None)
        if copy is None or not _move(db, copy, "undone", next_at=0, why="YouTube does not show it", not_there=False):
            return {"status": "gone"}
        with db._conn() as conn:
            conn.execute("DELETE FROM publications WHERE id = ?", (int(row),))
            conn.execute("DELETE FROM content_ledger WHERE run_id = ? AND platform = 'youtube-short'", (run_id,))
        log.info("The answer that the YouTube Short of %s is on YouTube was undone: %s", run_id, last["said"])
        return {"status": "undone"}


def refusal(db: Any, run_id: str) -> tuple[str, str]:
    """(what you are told of the run's uploads refused since its last copy that went up, the newest one's reason):
    "refused" at once, "limit" (the daily one, postponed or not) after LIMIT_DAYS of them in a row, or ""."""
    rows: list[dict[str, Any]] = []
    for row in copies(db, run_id):
        if row["video_id"]:
            rows = []
        elif row["detail"].get("until") or (row["state"] == "refused" and not row["detail"].get("not_sent")):
            rows.append(row)
    limits = [bool(r["detail"].get("limit") or r["detail"].get("until")) for r in rows]
    if rows and not limits[-1]:
        return "refused", _why(rows[-1])
    days = {last_reset(datetime.fromtimestamp(_made(r), UTC)) for r, limit in zip(rows, limits, strict=True) if limit}
    return ("limit" if len(days) >= LIMIT_DAYS else ""), ""


def late(db: Any, now: datetime) -> list[tuple[str, str]]:
    """[(run, what to tell)] of the posted Reels whose private-first Short is not public RELEASE_LATE after its Reel,
    whatever keeps it (a copy, none, an answer that never comes): "unasked" when Upload-Post cannot say whether another
    was made public, "said_public" when it says ours is, "unread" when it was never read on our channel, else "late".
    Not one that waits for its audience hour, one you were told of already, or one the daily limit keeps (refusal:
    after LIMIT_DAYS)."""
    with db._conn() as conn:
        found = conn.execute("SELECT run_id, updated_at FROM runs WHERE status = 'published' AND (run_id IN (SELECT "
                             "substr(key, ?) FROM settings WHERE key LIKE ? AND value != '') OR run_id IN (SELECT "
                             "run_id FROM short_uploads))", (len(MARK_PREFIX) + 1, MARK_PREFIX + "%")).fetchall() \
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'short_uploads'").fetchone() else []
    out = []
    for run_id, updated in found:
        since = _mark(db, run_id)[1] or datetime.fromtimestamp(_when(updated) or 0, UTC)
        lost = _lost(db, run_id, now)
        if now - since < RELEASE_LATE or not (lost or owns(db, run_id)):
            continue
        rows = copies(db, run_id)
        row = next((r for r in reversed(rows) if r["state"] in OPEN or r["state"] == "refused"), None)
        kind, detail, due = (row["state"], row["detail"], row["next_at"]) if row else ("", {}, 0)
        if kind == "private" and due > now.timestamp() and detail.get("audience"):
            continue   # public at its audience hour
        if not lost and ((kind in ("deferred", "unconfirmed") and detail.get("until")) or (
                kind == "refused" and not detail.get("not_sent"))):
            what = refusal(db, run_id)[0]   # the daily limit's own rule; another refusal was said at once
        elif rows and any(t["copy"] == rows[-1]["id"] for t in _told(db, run_id)):
            continue
        else:
            what = "unasked" if lost or detail.get("unasked") else "unread" if kind == "uploaded" else \
                "said_public" if detail.get("said_public") else "late"
        if what in ("limit", "unasked", "unread", "said_public", "late"):
            out.append((run_id, what))
    return out


def _told(db: Any, run_id: str) -> list[dict[str, Any]]:
    """What you were told of the run's Short: [{"what", "copy": its newest copy then}]."""
    try:
        told = json.loads(db.get_setting(TOLD_PREFIX + run_id) or "[]")
    except ValueError:
        told = []
    return [t for t in told if isinstance(t, dict)] if isinstance(told, list) else []


def note(db: Any, run_id: str, name: str) -> bool:
    """Records that you were told `name` of the run's Short; False when you were told before."""
    told = _told(db, run_id)
    if any(t.get("what") == name for t in told):
        return False
    newest = copy_states(db, run_id)[-1:]
    db.set_setting(TOLD_PREFIX + run_id, json.dumps([*told, {"what": name, "copy": newest[0][0] if newest else None}]))
    return True


# --------------------------------------------------------------------------------------------- what screens say
def _at(value: float | datetime) -> str:
    from .local_time import show
    try:
        return show(value.timestamp() if isinstance(value, datetime) else value, "%H:%M %Z on %d %b")
    except (OSError, OverflowError, ValueError):   # a time no clock can show never stops a screen
        return "a time that cannot be read"


def _why(row: dict[str, Any]) -> str:
    from .control import short_reason
    return short_reason(str(row["detail"].get("why") or ""), WHY_LENGTH).rstrip(".")


def _next_upload(reel_at: datetime, now: datetime, tried: bool = False) -> str:
    """When the next upload starts, in words ("soon", "from 02:15 ABT on 26 Dec")."""
    if not tried and reel_at - now <= AHEAD and (in_window(now) or reel_at < next_window(now)):
        return "soon"
    return f"from {_at(next_window(max(now, reel_at - AHEAD)))}"


def state(db: Any, run_id: str, reel: dict[str, Any] | None = None,
          now: datetime | None = None) -> tuple[str, str] | None:
    """(kind, plain words) for the run's Short while it is this module's and not posted yet, or None. `reel`: its
    Reel's booking. kind: "wait", "send", "ready" or "problem"."""
    if not owns(db, run_id):
        return None
    now = now or datetime.now(UTC)
    posted = (db.get_run(run_id) or {}).get("status") == "published"
    booked = (reel or {}).get("status")
    if not posted and booked not in ("pending", "blocked", "posting"):
        return None   # nothing is booked
    rows = [r for r in copies(db, run_id) if r["state"] != "set_aside"]
    row = next((r for r in reversed(rows) if r["state"] in OPEN), rows[-1] if rows else None)
    try:
        reel_at = now if posted else post_schedule.booking_time((reel or {}).get("due_at")) or now
    except ValueError:
        reel_at = now
    then = "goes public next" if posted else "waits for the Reel" if booked == "blocked" else \
        "goes public after the Reel posts"
    if row is None:
        return "wait", f"uploads as private {_next_upload(reel_at, now)}, {then}"
    detail, due, why = row["detail"], max(float(row["next_at"]), now.timestamp()), _why(row)
    if row["state"] == "private":
        if posted and row["next_at"] > now.timestamp():
            return "ready", (f"private on YouTube, held: {why}" if why else
                             f"private on YouTube, goes public at {_at(due)}")
        return "ready", f"private on YouTube, {then}"
    if row["state"] == "releasing":
        if detail.get("said_public"):
            return "problem", ("Upload-Post says it is public; YouTube has not confirmed it yet; checked again at "
                               + _at(due))
        if detail.get("quota"):
            why = "YouTube's daily allowance for changes through Upload-Post is used up"
        return ("problem", f"not public yet: {why}; next try {_at(due)}") if why else ("send", "being made public now")
    if row["state"] == "deferred":
        return "wait", ("YouTube's daily limit for Upload-Post was reached; Upload-Post sends it by itself after "
                        f"{_at(float(detail.get('until') or due))}")
    said = {"sending": ("send", "uploading as private now"), "public": ("send", "public, being recorded"),
            "uploaded": ("wait", "uploaded as private; not yet seen on YouTube, looked for again on its own"),
            "missing": ("problem", "YouTube does not show its private copy; use 🔎 Check YouTube Short"),
            "unconfirmed": ("wait", "its private upload is not confirmed yet; checked again on its own"),
            "held": ("wait", f"not uploaded{'' if posted else ' early'} ({why}); tried again on its own"),
            }.get(row["state"])
    if said:
        return said
    if detail.get("not_sent"):
        return "wait", f"{why}; next try {_at(due)}"
    tried = _made(row) >= last_reset(now).timestamp()
    return ("wait" if detail.get("limit") else "problem"), (
        ("YouTube's daily limit for Upload-Post was reached" if detail.get("limit") else
         f"Upload-Post refused it: {why}") + f"; next try {_next_upload(reel_at, now, tried)}")


def _named(rows: list[dict[str, Any]]) -> str:
    return "; ".join(f"video {r['video_id']}, uploaded {_at(_made(r))}" for r in rows)


def spare_lines(db: Any, run_id: str) -> list[str]:
    """The run's copies on YouTube that nothing will make public, counted and named, for you to delete in YouTube
    Studio (nothing here deletes a video). Plain text."""
    rows = copies(db, run_id)
    if not rows:
        return []
    run = (db.get_run(run_id) or {}).get("status")
    waiting = run in ("published", "publishing", "publish_unknown") or any(
        p["kind"] == "reel" for p in db.list_scheduled_posts(("pending", "blocked", "posting"), run_id=run_id))
    superseded = any(p.get("status") == "published" for p in _public_records(db, run_id))
    unused = [r for r in rows if r["state"] == "private" and (superseded or not waiting)]
    aside = [r for r in rows if r["state"] == "set_aside" and r["video_id"] and not r["detail"].get("not_there")]
    second = [r for r in aside if r["detail"].get("seen") in VISIBLE]
    spare = [r for r in aside if r not in second] + unused
    maybe = [r for r in rows if not r["video_id"] and r["detail"].get("maybe") and r["state"] == "set_aside"]
    lines = []
    if second:
        lines.append(f"A second public copy is on YouTube ({_named(second)}): delete one in YouTube Studio.")
    if spare:
        lines.append(f"Spare private Shorts on YouTube: {len(spare)} ({_named(spare)}). You can delete them in YouTube "
                     "Studio." + (" The newest is used if this Reel posts." if unused and not superseded else ""))
    if maybe:
        lines.append(f"Uploads never confirmed: {len(maybe)}. Each may have left a private copy in YouTube Studio.")
    return lines
