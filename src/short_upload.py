"""
src/short_upload.py
===================
The YouTube Short, private first (rc90; SHORTS_PRIVATE_FIRST). YouTube limits how many videos Upload-Post's customers
upload together each day; the limit resets at midnight Pacific Time and runs out during the day, so a Short uploaded
at its Reel's slot was refused (production, 22 and 24 Dec 2026). Here the approved Short is uploaded as PRIVATE soon
after the reset, and that same video is made public once its Reel has posted.

Why it never goes up twice: every upload asks for "private", so a lost answer, a crash or a repeat leaves at most a
spare private copy nobody sees; and only one copy of a run can enter "releasing" (a unique index), after which only
that video id is ever made public. Making one video public twice changes nothing. With no call from here a private
copy stays private: a held, failed, moved or cancelled Reel needs nothing stopped.

The operator ruling of 2026-12-19 (a public Short is never re-sent on Upload-Post's word) is untouched: a run with any
"youtube-shorts" record belongs to that flow (publisher.find_short, settle_short, repost_short) and never to this one.

States of a copy (table short_uploads, one row per upload; made on first use, ignored by earlier releases):
  sending -> private -> releasing -> public
  refused      not uploaded (the daily limit, or another refusal): a new upload in the next window
  deferred     Upload-Post postponed it and sends it by itself: never sent again meanwhile
  unconfirmed  no usable answer: read again by its key
  missing      YouTube no longer has the copy being released: you decide
  held         not uploaded early: the run's own release checks refuse it now (its slot says why)
  set_aside    a spare copy: the video or its text changed, or another copy came first. Never made public
  simulated    a dry run's: the requests were built and logged, nothing was sent

Answers as documented at docs.upload-post.com (guides/youtube-upload-limit, api/edit-post, api/youtube-videos,
api/comments, api/upload-status).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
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
    SHORT_CHANNEL,
    SHORT_SENDING_SECONDS,
    MetaPublisher,
    NotConfigured,
    PublishFailed,
    PublishUnknown,
    UploadPostPublisher,
    _never_sent,
    _results,
    _sender_alive,
    _when,
    daily_limit_until,
    platform_words,
    short_sender,
    upload_post_said,
    youtube_short_fields,
)

log = logging.getLogger(__name__)

PACIFIC = ZoneInfo("America/Los_Angeles")   # YouTube's daily quotas reset at its midnight, summer time included
WINDOW_FROM = timedelta(minutes=15)         # the guide's "08:15 and 12:00 UTC", counted from the winter reset
WINDOW_TO = timedelta(hours=4)
AHEAD = timedelta(hours=48)                 # a booked Reel this near has its Short uploaded: two windows for most
UPLOAD_LOCK = "short-upload"                # one early upload at a time; never the lock a Reel or Story posts under
OWED_PREFIX = "short-owed:"                 # a posted Reel whose Short is not public yet: {"since": when it posted}
READ_AGAIN = timedelta(minutes=10)          # an unconfirmed or postponed upload is asked about this often
READ_FOR = timedelta(hours=48)              # and no longer than this
HELD_FOR = timedelta(hours=1)               # the release checks refused an early upload: asked again after this
RELEASE_PAUSES = (60, 120, 240, 480, 900, 1800)   # seconds between tries to make a copy public; the last repeats
RELEASE_LATE = timedelta(hours=3)           # not public this long after the first try: it needs you (and goes on)
REFUSED_DAYS = 3                            # refused under this many daily limits in a row: it needs you (and goes on)
COMMENT_TRIES = 3                           # a first comment refused (never one unanswered) is tried this often
CALL_TIMEOUT = (6, 25)                      # these calls send no video
DEFERRED_LATE = timedelta(hours=2)          # past its own time by this much, a postponed upload is unconfirmed

LIVE = ("sending", "private", "releasing", "public", "deferred", "unconfirmed", "missing")
CHOSEN = ("releasing", "public", "missing")   # at most one copy of a run, ever (the unique index)
_QUOTA_CODES = ("youtube_daily_budget_exhausted", "youtube_shared_budget_exhausted", "youtube_quota_exhausted")
_VIDEO_ID = re.compile(r"(?:[?&]v=|/shorts/|youtu\.be/)([A-Za-z0-9_-]{6,})")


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


def copies(db: Any, run_id: str) -> list[dict[str, Any]]:
    """The run's copies, oldest first, each with its "detail" read."""
    return _query(db, "run_id = ?", (run_id,))


def _insert(db: Any, run_id: str, state: str, request_id: str | None, detail: dict[str, Any], *,
            content: str | None = None, next_at: float = 0.0, at: datetime | None = None) -> int:
    now = (at or datetime.now(UTC)).isoformat()
    with db._conn() as conn:
        return conn.execute(
            "INSERT INTO short_uploads (run_id, request_id, state, content, next_at, detail_json, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, request_id, state, content, next_at, json.dumps(detail, default=str), now, now)).lastrowid


def _move(db: Any, row: dict[str, Any], state: str, *, next_at: float | None = None, video_id: str | None = None,
          **detail: Any) -> bool:
    """`row` to `state` with `detail` merged into its own, only while it still has the state it was read in: two
    passes, a tap and the slot never both act on one copy. Updates `row` when it applied."""
    kept = {**row["detail"], **detail}
    video, due = video_id or row["video_id"], float(row["next_at"] if next_at is None else next_at)
    try:
        with db._conn() as conn:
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
    """The run's records of the public flow (a dry run's aside)."""
    return [p for p in db.list_publications(run_id)
            if p.get("channel") == SHORT_CHANNEL and p.get("status") != "simulated"]


def switched_on() -> bool:
    return bool(config.YOUTUBE_SHORTS and config.SHORTS_PRIVATE_FIRST)


def owns(db: Any, run_id: str) -> bool:
    """Whether the run's Short is this module's: the switch is on and the public flow has no record of it; or a copy
    of it is already being made public, whatever the switch says now (so the public flow never sends another)."""
    if not switched_on() and not any(c["state"] in CHOSEN for c in copies(db, run_id)):
        return False
    return not _public_records(db, run_id)


def unfinished(db: Any) -> bool:
    """Whether a copy is being made public: that ends even with the switch turned off."""
    return bool(_query(db, "state = 'releasing'"))


def owe(db: Any, run_id: str, now: datetime | None = None) -> None:
    """Its Reel has posted: the Short is due. Kept until it is public."""
    if not db.get_setting(OWED_PREFIX + run_id):
        db.set_setting(OWED_PREFIX + run_id, json.dumps({"since": (now or datetime.now(UTC)).isoformat()}))


def _owed(db: Any) -> dict[str, datetime]:
    with db._conn() as conn:
        found = conn.execute("SELECT key, value FROM settings WHERE key LIKE ? AND COALESCE(value, '') != ''",
                             (OWED_PREFIX + "%",)).fetchall()
    out = {}
    for key, value in found:
        try:
            since = _when(json.loads(value).get("since"))
        except (ValueError, AttributeError):
            since = None
        out[key[len(OWED_PREFIX):]] = datetime.fromtimestamp(since or 0, UTC)
    return out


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


def read_answer(answer: Any) -> dict[str, Any]:
    """An upload's status answer, or a refusal's, as {"outcome": "private" (with "video_id"), "deferred" or "limit"
    (with "until"), "refused" (with "why") or "open": nothing final is known}. "deferred": the answer names a
    retry_at, so Upload-Post sends it by itself ("Nothing. Don't send it again.")."""
    if not isinstance(answer, dict):
        return {"outcome": "open"}
    youtube = [r for r in _results(answer) if str(r.get("platform") or "youtube").lower() == "youtube"]
    done = next((r for r in youtube if r.get("success") is True and not r.get("skipped") and video_id_of(r)), None)
    if done:
        return {"outcome": "private", "video_id": video_id_of(done)}
    if until := next((at for r in [*youtube, answer] if (at := _when(r.get("retry_at")))), None):
        return {"outcome": "deferred", "until": until}
    if until := daily_limit_until(answer if youtube else {"results": [answer]}):   # refused at once: its own code
        return {"outcome": "limit", "until": until}
    failed = next((r for r in youtube if r.get("success") is False and (platform_words(r) or r.get("error_code"))),
                  None)
    if failed and answer.get("status") in ("completed", "failed"):
        return {"outcome": "refused", "why": platform_words(failed) or str(failed.get("error_code"))}
    return {"outcome": "open"}


class YouTubeVideos:
    """The calls on a video already on the channel. None of them uploads anything."""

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

    def edit_body(self, video_id: str, privacy: str, ai: bool) -> dict[str, Any]:
        """The AI declaration goes again with the change when the Short needs it: Upload-Post echoes the video's
        status only for the fields sent beside the privacy, and YouTube gives this flag in no other answer."""
        return {"platform": "youtube", "user": self.up.user, "post_id": video_id, "privacyStatus": privacy,
                **({"containsSyntheticMedia": True} if ai else {})}

    def make_public(self, video_id: str, privacy: str, ai: bool) -> dict[str, Any]:
        """Asks for `privacy` on that one video. {"ok", "privacy" and "ai" as YouTube echoed them (None: not said),
        "why", "quota": YouTube's allowance for changes is used up, "until": when that ends}."""
        code, body = self._call("POST", "posts/edit", json=self.edit_body(video_id, privacy, ai))
        status = body.get("status")
        status = status if isinstance(status, dict) else {}
        flag = status.get("containsSyntheticMedia")
        out: dict[str, Any] = {"ok": 0 < code < 400 and body.get("success") is True,
                               "privacy": status.get("privacyStatus"), "ai": flag if isinstance(flag, bool) else None,
                               "why": "", "quota": False, "until": None}
        if out["ok"]:
            return out
        named = str(body.get("error_code") or body.get("youtube_reason") or "")
        out["quota"] = named in _QUOTA_CODES or "quota" in f"{named} {platform_words(body)}".lower()
        if out["quota"] or code == 429:
            wait = body.get("retry_after")
            out["until"] = _when(body.get("resets_at")) or (
                time.time() + float(wait) if isinstance(wait, (int, float)) and not isinstance(wait, bool) else None)
        said = upload_post_said(body)
        out["why"] = f"Upload-Post answered HTTP {code}" if said == "no reason given" else said
        return out

    def privacy(self, video_id: str) -> str | None:
        """The video's privacyStatus now, "missing" when YouTube does not have it, None when it could not be read."""
        code, body = self._call("GET", "youtube/videos",
                                params={"user": self.up.user, "ids": video_id, "parts": "status"})
        if code != 200 or body.get("success") is not True:
            return None
        for item in body.get("items") or []:
            if isinstance(item, dict) and item.get("id") == video_id and isinstance(item.get("status"), dict):
                return item["status"].get("privacyStatus")
        return "missing" if video_id in (body.get("not_found") or []) else None

    def comment(self, video_id: str, text: str) -> str:
        """"sent", "refused" (a documented refusal: nothing was posted) or "unclear" (never sent again)."""
        code, body = self._call("POST", "comments/create", json={
            "platform": "youtube", "user": self.up.user, "post_id": video_id, "message": text})
        if 0 < code < 400 and body.get("success") is True:
            return "sent"
        return "refused" if 400 <= code < 500 else "unclear"


# --------------------------------------------------------------------------------------------------- the actions
def content_of(envelope: dict[str, Any]) -> str:
    """What a private copy was made from: the video's and the captions' bytes, its text and its AI label. A copy is
    made public only while this is still what the approved run would send."""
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


class PrivateShorts:
    """`prepare(run_id)` gives the run's checked envelope (its approval, release checks and copy) or raises why not;
    `dry(run_id)` says whether this service may only build and log the requests of the run."""

    def __init__(self, db: Any, publisher: MetaPublisher, prepare: Callable[[str], dict[str, Any]],
                 dry: Callable[[str], bool]):
        self.db, self.publisher, self.prepare, self.dry = db, publisher, prepare, dry

    def _up(self) -> UploadPostPublisher | None:
        """The uploader, only when it is set up."""
        return next((p for p in self.publisher.publishers if isinstance(p, UploadPostPublisher) and p.configured()),
                    None)

    def _checked(self, run_id: str) -> dict[str, Any]:
        """The run's envelope, its release checks passed; raises ValueError why not."""
        try:
            envelope = self.prepare(run_id)
        except ValueError:
            raise
        except Exception as e:   # a check that could not run holds the Short, never uploads or releases it
            log.warning("The YouTube Short of %s could not be checked: %r", run_id, e)
            raise ValueError(f"it could not be checked ({type(e).__name__})") from e
        return envelope

    # -- which Shorts to upload now
    def due(self, now: datetime) -> list[str]:
        """The runs whose Short is to be uploaded now, the most urgent first: those whose Reel has posted, then the
        booked Reels of the next AHEAD, each at most once per daily limit. In the window; outside it only when the
        Reel posts before the next one and nothing was tried since the reset."""
        if not switched_on():
            return []
        wanted: dict[str, datetime] = dict(_owed(self.db))
        booked = []
        for post in self.db.list_scheduled_posts(("pending",)):
            if post["kind"] != "reel":
                continue
            try:
                at = post_schedule.booking_time(post["due_at"])
            except ValueError:   # an unreadable time is held at its slot
                continue
            if at and now < at <= now + AHEAD:
                booked.append((at, post["run_id"]))
        for at, run_id in sorted(booked):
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
        if self._up() is None or self.dry(run_id):   # its requests are built and logged, once
            return not any(r["state"] == "simulated" for r in rows)
        if any(r["state"] in LIVE and not _given_up(r, now) for r in rows):
            return False
        reset = last_reset(now)
        tried = any((_when(r["created_at"]) or 0) >= reset.timestamp() for r in rows
                    if r["state"] not in ("held", "simulated", "set_aside") and not r["detail"].get("not_sent"))
        if tried or now - reset < WINDOW_FROM:
            return False
        return in_window(now) or reel_at < next_window(now)

    # -- the upload
    def upload(self, run_id: str, now: datetime | None = None, replace_missing: bool = False) -> dict[str, Any]:
        """One private upload of the run's Short, under a key of its own. {"state": the copy's state, "busy" or
        "settled"}. Its lock is its own, so a Reel, Story or carousel due meanwhile posts as usual.
        `replace_missing`: you asked for another upload of one whose copy YouTube no longer has."""
        now = now or datetime.now(UTC)
        with exclusive(self.db.db_path, UPLOAD_LOCK) as mine:
            if not mine:
                return {"state": "busy"}
            with self.publisher.short_action(run_id) as held:
                if not held:
                    return {"state": "busy"}
                ensure_schema(self.db)
                for row in copies(self.db, run_id):
                    if replace_missing and row["state"] == "missing":
                        _move(self.db, row, "set_aside", why="you asked for another upload")
                return self._upload(run_id, now)

    def _upload(self, run_id: str, now: datetime) -> dict[str, Any]:
        rows = copies(self.db, run_id)
        if not owns(self.db, run_id) or any(r["state"] in LIVE and not _given_up(r, now) for r in rows):
            return {"state": "settled"}
        try:
            envelope = self._checked(run_id)
            gate = self.publisher.voice_gate(run_id, "YouTube Short")   # QF-127: the one gate of a master's audio
            if gate["blocked"]:
                raise ValueError(gate["error"])
        except ValueError as e:   # the slot runs the same checks and says so to you
            return self._held(run_id, rows, str(e), now)
        up = self._up()
        n = 1 + max((int(str(r["request_id"]).rsplit(":", 1)[1]) for r in rows if r["request_id"]), default=0)
        key = f"{run_id}:youtube-short:early:{n}"   # never a key of the public flow (publisher.short_request_id)
        envelope = dict(envelope, short_private=True, short_request_id=key)
        if up is None or self.dry(run_id):
            return self.simulate(envelope)
        for row in rows:   # an earlier upload whose outcome was never known may have left a copy: counted as spare
            if row["state"] == "unconfirmed":
                _move(self.db, row, "set_aside", why="its upload was never confirmed")
        fields = youtube_short_fields(envelope["metadata"])
        row_id = _insert(self.db, run_id, "sending", key, {
            "ai": bool(envelope["metadata"]["is_ai_generated"]), "caption": fields["description"],
            "comment": fields["first_comment"], **short_sender()}, content=content_of(envelope), at=now)
        row = next(r for r in copies(self.db, run_id) if r["id"] == row_id)
        log.info("Uploading the YouTube Short of %s as private (%s).", run_id, key)
        self._send(lambda: up.publish_short(envelope), row, now)
        log.info("The private upload of %s: %s.", run_id, row["state"])
        return {"state": row["state"], "why": row["detail"].get("why")}

    def _send(self, send: Callable[[], dict[str, Any]], row: dict[str, Any], now: datetime) -> None:
        """Makes the upload and records what it came to."""
        try:
            answer = send()
        except (NotConfigured, PublishFailed) as e:
            cause = e.__cause__
            if isinstance(e, NotConfigured) or (isinstance(cause, Exception) and _never_sent(cause)):
                _move(self.db, row, "refused", next_at=(now + READ_AGAIN).timestamp(), not_sent=True,
                      why="Upload-Post could not be reached")
            elif cause is None:
                self._settle(row, read_answer(getattr(e, "answer", None)), str(getattr(e, "said", "") or e), now)
            else:   # the connection broke while it was being sent
                self._settle(row, {"outcome": "open"}, "the connection broke while it was being sent", now)
        except (PublishUnknown, OSError, ValueError, KeyError, TypeError) as e:
            self._settle(row, {"outcome": "open"}, str(getattr(e, "said", "") or e), now)
        else:
            self._settle(row, read_answer(answer.get("raw")), "Upload-Post gave no video id", now)

    def _held(self, run_id: str, rows: list[dict[str, Any]], why: str, now: datetime) -> dict[str, Any]:
        log.info("The YouTube Short of %s is not uploaded early: %s", run_id, why)
        until, kept = (now + HELD_FOR).timestamp(), next((r for r in rows if r["state"] == "held"), None)
        if kept:
            _move(self.db, kept, "held", next_at=until, why=why[:300])
        else:
            _insert(self.db, run_id, "held", None, {"why": why[:300]}, next_at=until)
        return {"state": "held", "why": why}

    def simulate(self, envelope: dict[str, Any]) -> dict[str, Any]:
        """A dry run: the requests as they would be sent (upload, release, first comment), logged and kept, and
        nothing sent."""
        ensure_schema(self.db)
        run_id, meta = envelope["run_id"], envelope["metadata"]
        up = self._up() or UploadPostPublisher(api_key="", user="")
        data, srt = up.short_request({"short_request_id": f"{run_id}:youtube-short:early:1", **envelope,
                                      "short_private": True})
        edit = YouTubeVideos(up).edit_body("<its video id>", config.YOUTUBE_SHORTS_PRIVACY,
                                           bool(meta["is_ai_generated"]))
        said = {"upload": [list(f) for f in data if f[0] != "user"], "captions": srt.name if srt.is_file() else None,
                "release": {k: v for k, v in edit.items() if k != "user"},
                "first_comment": youtube_short_fields(meta)["first_comment"],
                "next_window": next_window(datetime.now(UTC)).isoformat()}
        log.info("Dry run: the YouTube Short of %s was not sent. Its requests: %s", run_id,
                 json.dumps(said, ensure_ascii=False))
        if not any(r["state"] == "simulated" for r in copies(self.db, run_id)):
            _insert(self.db, run_id, "simulated", None, said)
        return {"state": "simulated", **said}

    def _settle(self, row: dict[str, Any], found: dict[str, Any], why: str, now: datetime) -> None:
        """What an upload came to, from read_answer's reading."""
        outcome, until, run_id = found["outcome"], float(found.get("until") or 0), row["run_id"]
        if outcome == "private":
            if _public_records(self.db, run_id) or any(
                    r["id"] != row["id"] and r["state"] in ("private", *CHOSEN) for r in copies(self.db, run_id)):
                _move(self.db, row, "set_aside", video_id=found["video_id"], why="another copy came first")
                return
            # Its Reel posted before the last reset and this went up at night: public at the next Reel posting time
            since = _owed(self.db).get(run_id)
            waits = since is not None and since < last_reset(now) and in_window(now)
            _move(self.db, row, "private", video_id=found["video_id"], why="",
                  next_at=next_public_time(now).timestamp() if waits else 0)
        elif outcome == "deferred":
            _move(self.db, row, "deferred", next_at=max(until, now.timestamp()) + READ_AGAIN.total_seconds(),
                  why=DAILY_LIMIT_CODE, until=until)
        elif outcome == "limit":
            _move(self.db, row, "refused", next_at=until, why=DAILY_LIMIT_CODE)
        elif outcome == "refused":   # Upload-Post's word, not YouTube's: a copy may be there, and it would be private
            _move(self.db, row, "refused", next_at=0, why=str(found.get("why") or why)[:300], maybe=True)
        else:
            _move(self.db, row, "unconfirmed", next_at=(now + READ_AGAIN).timestamp(), why=why[:300], maybe=True)

    # -- uploads with no final answer yet
    def settle(self, now: datetime | None = None, ask: bool = True) -> None:
        """Marks the uploads whose process is gone and, with `ask`, reads (never sends) what became of those that
        ended without an answer or were postponed."""
        now = now or datetime.now(UTC)
        for row in _query(self.db, "state = 'sending'"):
            alive = _sender_alive(row["detail"])
            if alive is None:
                alive = now.timestamp() - (_when(row["created_at"]) or 0) < SHORT_SENDING_SECONDS
            if not alive:
                self._settle(row, {"outcome": "open"}, "the program stopped while it was being sent", now)
        up = self._up()
        if up is None or not ask:
            return
        for row in _query(self.db, "state IN ('unconfirmed', 'deferred') AND next_at <= ?", (now.timestamp(),)):
            if now.timestamp() - (_when(row["created_at"]) or 0) > READ_FOR.total_seconds():
                _move(self.db, row, "set_aside", why="its upload was never confirmed", maybe=True)
                continue
            found = self._read(up, row["request_id"])
            if row["state"] == "deferred" and found["outcome"] in ("open", "deferred"):
                until = max(float(row["detail"].get("until") or 0), float(found.get("until") or 0))
                if now.timestamp() < until + DEFERRED_LATE.total_seconds():   # it goes by itself: asked again later
                    _move(self.db, row, "deferred", next_at=(now + READ_AGAIN).timestamp(), until=until)
                    continue
                found = {"outcome": "open"}
            self._settle(row, found, str(row["detail"].get("why") or "no final answer yet"), now)

    @staticmethod
    def _read(up: UploadPostPublisher, request_id: str) -> dict[str, Any]:
        """One upload's outcome from Upload-Post's status answer, else from its upload history."""
        found = read_answer(up.status_answer(request_id))
        if found["outcome"] != "open":
            return found
        item = next((i for i in (up.upload_history(request_id) or {}).get("history") or []
                     if i.get("success") is True and str(i.get("platform") or "").lower() == "youtube"
                     and i.get("request_id") == request_id and video_id_of(i)), None)
        return {"outcome": "private", "video_id": video_id_of(item)} if item else found

    # -- the release
    def releases_due(self, now: datetime) -> list[str]:
        """The runs with a copy to make public now: a release under way whose pause is over, or a posted Reel's."""
        under_way = [r["run_id"] for r in _query(self.db, "state = 'releasing' AND next_at <= ?", (now.timestamp(),))]
        ready = [run_id for run_id in (_owed(self.db) if switched_on() else ()) if any(
            r["state"] == "private" and r["next_at"] <= now.timestamp() for r in copies(self.db, run_id))]
        return list(dict.fromkeys(under_way + ready))

    def release(self, run_id: str, now: datetime | None = None,
                envelope: dict[str, Any] | None = None) -> dict[str, Any]:
        """Makes the run's private copy public, once its Reel has posted. {"state": "public" (with "post_urls" and
        "ai_unconfirmed"), "releasing" (with "why" and "quota"), "missing", "none" (no copy of what is approved
        now), "held" (with "why") or "busy"}. `envelope`: the one the slot has just checked and posted the Reel with."""
        now = now or datetime.now(UTC)
        with self.publisher.short_action(run_id) as mine:
            if not mine:
                return {"state": "busy"}
            rows, up = copies(self.db, run_id), self._up()
            if up is None or self.dry(run_id):
                return {"state": "none"}
            if any(r["state"] == "missing" for r in rows):
                return {"state": "missing"}
            row = next((r for r in rows if r["state"] == "releasing"), None)
            if row is None:
                row = next((r for r in reversed(rows) if r["state"] == "private"), None)
                if row is None:
                    return {"state": "none"}
                try:
                    current = envelope or self._checked(run_id)
                    gate = self.publisher.voice_gate(run_id, "YouTube Short")
                    if gate["blocked"]:
                        raise ValueError(gate["error"])
                except ValueError as e:
                    _move(self.db, row, "private", next_at=(now + HELD_FOR).timestamp(), why=str(e)[:300])
                    return {"state": "held", "why": str(e)}
                if content_of(current) != row["content"]:
                    _move(self.db, row, "set_aside", why="the video or its text changed since it was uploaded")
                    return {"state": "none"}
                if not self._choose(row, now):
                    return {"state": "none"}
            return self._make_public(up, row, now)

    def _choose(self, row: dict[str, Any], now: datetime) -> bool:
        """The one step that chooses the copy to be made public: its Reel has posted, the public flow has no record,
        and no other copy was chosen (the unique index)."""
        detail = {**row["detail"], "release_started": now.isoformat(), "why": ""}
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            run = conn.execute("SELECT status FROM runs WHERE run_id = ?", (row["run_id"],)).fetchone()
            if not run or run["status"] != "published" or conn.execute(
                    "SELECT 1 FROM publications WHERE run_id = ? AND channel = ? AND status != 'simulated'",
                    (row["run_id"], SHORT_CHANNEL)).fetchone():
                return False
            try:
                done = conn.execute("UPDATE short_uploads SET state = 'releasing', next_at = 0, detail_json = ?, "
                                    "updated_at = ? WHERE id = ? AND state = 'private'",
                                    (json.dumps(detail, default=str), now.isoformat(), row["id"])).rowcount == 1
            except sqlite3.IntegrityError:
                return False
        if done:
            row.update(state="releasing", next_at=0.0, detail=detail)
        return done

    def _make_public(self, up: UploadPostPublisher, row: dict[str, Any], now: datetime) -> dict[str, Any]:
        run_id, video, detail = row["run_id"], row["video_id"], row["detail"]
        target, youtube = config.YOUTUBE_SHORTS_PRIVACY, YouTubeVideos(up)
        edit = youtube.make_public(video, target, bool(detail.get("ai")))
        seen = youtube.privacy(video)
        ai = edit["ai"] if edit["ai"] is not None else detail.get("ai_answer")
        if seen == "missing":
            _move(self.db, row, "missing", why="YouTube does not have the video any more")
            return {"state": "missing"}
        # Read back. Only when that read gives nothing does the edit's own echo of YouTube's record stand for it
        if (seen or (edit["privacy"] if edit["ok"] else None)) != target:
            tries = int(detail.get("tries") or 0) + 1
            pause = RELEASE_PAUSES[min(tries, len(RELEASE_PAUSES)) - 1]
            why = edit["why"] or (f"YouTube still shows it as {seen}" if seen else "YouTube did not confirm it")
            _move(self.db, row, "releasing", tries=tries, why=why[:300], quota=edit["quota"], ai_answer=ai,
                  next_at=max(now.timestamp() + pause, float(edit["until"] or 0)))
            return {"state": "releasing", "why": why, "quota": edit["quota"]}
        urls = {"youtube": f"https://www.youtube.com/shorts/{video}"}
        self.publisher._short_published(
            run_id, self.publisher.short_rows(run_id),
            {"status": "published", "post_urls": urls, "request_id": row["request_id"], "platform_post_id": video},
            None, gate=self.publisher.voice_gate(run_id, "YouTube Short"), caption=detail.get("caption"))
        comments = bool(detail.get("comment")) and target != "private"
        _move(self.db, row, "public", next_at=0, why="", ai_answer=ai, comment_state="due" if comments else "none")
        self.db.set_setting(OWED_PREFIX + run_id, "")
        return {"state": "public", "post_urls": urls, "ai_unconfirmed": bool(detail.get("ai")) and ai is not True}

    def comments(self, now: datetime | None = None) -> None:
        """The first comment of each Short made public, sent once: YouTube takes none on a private video. One with
        no clear answer is never sent again; a refused one is tried COMMENT_TRIES times."""
        now, up = now or datetime.now(UTC), self._up()
        if up is None:
            return
        due = [r for r in _query(self.db, "state = 'public' AND next_at <= ?", (now.timestamp(),))
               if r["detail"].get("comment_state") == "due"]
        for run_id in dict.fromkeys(r["run_id"] for r in due):
            with self.publisher.short_action(run_id) as mine:
                row = next((r for r in copies(self.db, run_id) if r["state"] == "public"
                            and r["detail"].get("comment_state") == "due"), None)
                if not mine or row is None:
                    continue
                tries = int(row["detail"].get("comment_tries") or 0) + 1
                _move(self.db, row, "public", comment_state="unclear", comment_tries=tries)   # before it is sent
                said = YouTubeVideos(up).comment(row["video_id"], str(row["detail"].get("comment")))
                _move(self.db, row, "public", next_at=now.timestamp() + 300 * tries,
                      comment_state="due" if said == "refused" and tries < COMMENT_TRIES else said)
                log.info("The first comment of %s's YouTube Short: %s.", run_id, said)


def _given_up(row: dict[str, Any], now: datetime) -> bool:
    """An unconfirmed upload from before the last reset: another private copy may be uploaded."""
    return row["state"] == "unconfirmed" and (_when(row["created_at"]) or 0) < last_reset(now).timestamp()


def refused_windows(db: Any, run_id: str) -> int:
    """Under how many daily limits the run's upload was refused with no copy uploaded since."""
    days = set()
    for row in copies(db, run_id):
        if row["state"] in ("private", *CHOSEN):
            return 0
        if row["state"] == "refused" and not row["detail"].get("not_sent"):
            days.add(last_reset(datetime.fromtimestamp(_when(row["created_at"]) or 0, UTC)))
    return len(days)


def late(db: Any, now: datetime) -> list[str]:
    """The runs whose copy is not public RELEASE_LATE after the first try, whenever the next one is."""
    return [r["run_id"] for r in _query(db, "state = 'releasing'")
            if now.timestamp() - (_when(r["detail"].get("release_started")) or 0) >= RELEASE_LATE.total_seconds()]


def note(db: Any, run_id: str, name: str) -> bool:
    """Records, on the run's newest copy, that you were told `name`; False when you were told before."""
    rows = copies(db, run_id)
    if not rows or any(r["detail"].get(name) for r in rows):
        return False
    told = {**rows[-1]["detail"], name: True}
    return _move(db, {**rows[-1], "detail": told}, rows[-1]["state"])


# --------------------------------------------------------------------------------------------- what screens say
def _at(value: float | datetime) -> str:
    from .local_time import show
    return show(value.timestamp() if isinstance(value, datetime) else value, "%H:%M %Z on %d %b")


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
    owed = _owed(db).get(run_id)
    rows = [r for r in copies(db, run_id) if r["state"] not in ("set_aside", "simulated")]
    row = next((r for r in reversed(rows) if r["state"] in LIVE), rows[-1] if rows else None)
    if (not posted and booked not in ("pending", "blocked", "posting")) or (posted and row is None and owed is None):
        return None   # nothing booked; or a Reel posted before the switch was on: its Short is offered as before
    try:
        reel_at = owed or post_schedule.booking_time((reel or {}).get("due_at")) or now
    except ValueError:
        reel_at = now
    after = "goes public next" if posted else "waits for the Reel" if booked == "blocked" else \
        "goes public after the Reel posts"
    if row is None:
        return "wait", f"uploads as private {_next_upload(reel_at, now)}, {after}"
    detail, due = row["detail"], max(float(row["next_at"]), now.timestamp())
    why = str(detail.get("why") or "").rstrip(".")
    if row["state"] == "private":
        if posted and row["next_at"] > now.timestamp():
            return "ready", (f"private on YouTube, held: {why}" if why else
                             f"private on YouTube, goes public at {_at(due)}")
        return "ready", f"private on YouTube, {after}"
    if row["state"] == "releasing":
        if detail.get("quota"):
            why = "YouTube's daily allowance for changes through Upload-Post is used up"
        return ("problem", f"not public yet: {why}; next try {_at(due)}") if why else ("send", "being made public now")
    if row["state"] == "deferred":
        return "wait", ("YouTube's daily limit for Upload-Post was reached; Upload-Post sends it by itself after "
                        f"{_at(float(detail.get('until') or due))}")
    said = {"sending": ("send", "uploading as private now"), "public": ("send", "public, being recorded"),
            "missing": ("problem", "its private copy is no longer on YouTube"),
            "unconfirmed": ("wait", "its private upload is not confirmed yet; checked again on its own"),
            "held": ("wait", f"not uploaded early ({why}); tried again on its own")}.get(row["state"])
    if said:
        return said
    if detail.get("not_sent"):
        return "wait", f"{why}; next try {_at(due)}"
    tried = (_when(row["created_at"]) or 0) >= last_reset(now).timestamp()
    return "wait", (("YouTube's daily limit for Upload-Post was reached" if why == DAILY_LIMIT_CODE else
                     f"Upload-Post says it failed: {why}") + f"; next try {_next_upload(reel_at, now, tried)}")


def spare_lines(db: Any, run_id: str) -> list[str]:
    """The run's private copies on YouTube that nothing will make public, counted and named, for you to delete in
    YouTube Studio (nothing here deletes a video). Plain text."""
    rows = copies(db, run_id)
    if not rows:
        return []
    run = (db.get_run(run_id) or {}).get("status")
    waiting = run in ("published", "publishing", "publish_unknown") or any(
        p["kind"] == "reel" for p in db.list_scheduled_posts(("pending", "blocked", "posting"), run_id=run_id))
    superseded = any(p.get("status") == "published" for p in _public_records(db, run_id))
    unused = [r for r in rows if r["state"] == "private" and (superseded or not waiting)]
    spare = [r for r in rows if r["state"] == "set_aside" and r["video_id"]] + unused
    maybe = [r for r in rows if not r["video_id"] and r["detail"].get("maybe")
             and r["state"] in ("set_aside", "refused")]
    lines = []
    if spare:
        names = "; ".join(f"video {r['video_id']}, uploaded {_at(_when(r['created_at']) or 0)}" for r in spare)
        them = "it" if len(spare) == 1 else "them"
        lines.append(f"Spare private Shorts on YouTube: {len(spare)} ({names}). Only you can see {them}; you can "
                     f"delete {them} in YouTube Studio."
                     + (" Not used yet: it goes public if this Reel is booked again and posts."
                        if unused and not superseded else ""))
    if maybe:
        times = "; ".join(_at(_when(r["created_at"]) or 0) for r in maybe)
        lines.append(f"Private uploads never confirmed: {len(maybe)} ({times}). Each may have left a private copy in "
                     "YouTube Studio.")
    return lines
