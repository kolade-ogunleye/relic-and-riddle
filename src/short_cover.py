"""
src/short_cover.py
==================
A YouTube Short gets its cover by itself. YouTube's thumbnails.set takes Shorts since 3 November 2026, once the video
is processed, and the cover then shows on the channel's Shorts tab (production, 27 December 2026: six of six, set with
the button within seconds). QF-83 had dropped the request, when that tab still showed a frame of the video.

`work` runs beside the re-check of unconfirmed Shorts (main, every SHORT_RECHECK_MINUTES), never in an upload:

- each Short published since this first ran (SINCE), however it became so: at its slot, by a Retry, by the re-check, by
  your "It's on YouTube", or a private copy made public. Older ones have the button on Posting;
- its first try comes at least AFTER its publication, then up to len(PAUSES) more. Each is counted before it is sent, so
  a restart never starts them again. Setting a cover twice changes nothing, so a lost answer costs nothing;
- a copy that is still private is tried up to EARLY times. That says nothing and uses up no later try, and a success is
  written to `publications` only when the Short is public: a receipt of a run is read as "it is out";
- the outcome is a receipt on channel "youtube:thumbnail", as the button's; the Short's own records are only read.
"""
from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from . import post_schedule

log = logging.getLogger(__name__)

AFTER = timedelta(minutes=3)      # YouTube takes a cover once the video is processed
PAUSES = (timedelta(minutes=20), timedelta(hours=1), timedelta(hours=3))   # between its tries: four in all, in one day
EARLY = 2                         # tries on a copy that is still private
SINCE = "short_cover_since"       # setting: when this first ran
STATE = "short_cover:"            # setting per video: {"tries", "next", "early", "set"}
CHANNEL = "youtube:thumbnail"
KEY = "cover-missing:"            # the notice's key, with its run (_tell)


def _state(db: Any, video: str) -> dict[str, Any]:
    try:
        state = json.loads(db.get_setting(STATE + video) or "{}")
    except ValueError:
        return {}
    return state if isinstance(state, dict) else {}


def _keep(db: Any, video: str, state: dict[str, Any]) -> None:
    db.set_setting(STATE + video, json.dumps(state))


def begin(db: Any, now: datetime | None = None) -> datetime:
    """When this first ran, kept from then on: asked when the bot starts, so a Short of its first minutes counts too."""
    now = now or datetime.now(UTC)
    since = post_schedule._parse(db.get_setting(SINCE))
    if since is None:
        since = now
        db.set_setting(SINCE, now.astimezone(UTC).isoformat())
    return since


def _payload(row: Any) -> dict[str, Any]:
    try:
        said = json.loads(row["response_payload_json"] or "{}")
    except ValueError:
        return {}
    return said if isinstance(said, dict) else {}


def video_of(db: Any, run_id: str) -> str | None:
    """The video id of the run's posted YouTube Short, from its recorded link."""
    from .publisher import SHORT_CHANNEL
    for row in db.list_publications(run_id):
        if row.get("channel") == SHORT_CHANNEL and row.get("status") == "published":
            url = str((_payload(row).get("post_urls") or {}).get("youtube") or "")
            if found := re.search(r"(?:[?&]v=|shorts/)([A-Za-z0-9_-]{6,})", url):
                return found[1]
    return None


def is_set(db: Any, run_id: str, video: str) -> bool:
    """Whether a receipt says this video has its cover; one written before receipts named the video counts for it."""
    return any(p.get("channel") == CHANNEL and p.get("status") == "published"
               and _payload(p).get("video_id") in (None, video) for p in db.list_publications(run_id))


def _published(coordinator: Any, since: datetime) -> Iterator[tuple[str, str, datetime]]:
    """(run, video, when it was recorded) of each Short published since `since` whose link names its video."""
    from .publisher import SHORT_CHANNEL
    db = coordinator.db
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, MAX(created_at) AS at FROM publications WHERE channel = ? AND "
                            "status = 'published' AND created_at >= ? GROUP BY run_id ORDER BY at",
                            (SHORT_CHANNEL, since.astimezone(UTC).isoformat())).fetchall()
    for row in rows:
        video, at = video_of(db, row["run_id"]), post_schedule._parse(row["at"])
        if video and at:
            yield row["run_id"], video, at


def _private(db: Any, since: datetime) -> Iterator[tuple[str, str, datetime]]:
    """The same of each private copy waiting for its Reel (src/short_upload.py), by when it was sent."""
    from .short_upload import private_copies
    for row in private_copies(db):
        at = post_schedule._parse(row["created_at"])
        if at and at >= since:
            yield row["run_id"], row["video_id"], at


def pending(db: Any, run_id: str) -> bool:
    """Whether the bot still sets this Short's cover by itself (what Posting says of it)."""
    from .publisher import SHORT_CHANNEL
    since, video = post_schedule._parse(db.get_setting(SINCE)), video_of(db, run_id)
    if not video or since is None or is_set(db, run_id, video) or _state(db, video).get("tries", 0) > len(PAUSES):
        return False
    return any(p.get("channel") == SHORT_CHANNEL and p.get("status") == "published"
               and (at := post_schedule._parse(p.get("created_at"))) and at >= since
               for p in db.list_publications(run_id))


def _try(coordinator: Any, run_id: str, video: str) -> dict[str, Any]:
    try:
        return coordinator.send_short_cover(run_id, video)
    except Exception as e:  # noqa: BLE001 - as a refusal: tried again, and said after the last try
        log.exception("The cover of the Short of %s could not be sent.", run_id)
        return {"set": False, "error": f"{type(e).__name__}: {e}"[:200]}


def _record(db: Any, run_id: str, video: str, res: dict[str, Any], **more: Any) -> None:
    db.record_publication((db.get_run(run_id) or {}).get("topic_id"), run_id, CHANNEL,
                          "published" if res.get("set") else "failed",
                          {**{k: v for k, v in res.items() if k != "thumbnails"}, "video_id": video, **more})


def work(coordinator: Any, now: datetime | None = None) -> dict[str, bool]:
    """One pass: {video: whether its cover was set} for each that was tried. A fault with one Short never stops the
    others."""
    now = now or datetime.now(UTC)
    db, done = coordinator.db, {}
    since = begin(db, now)
    for run_id, video, at in list(_published(coordinator, since)):
        try:
            said = _one(coordinator, run_id, video, at, now)
        except Exception:  # noqa: BLE001
            log.exception("The cover of the Short of %s could not be followed.", run_id)
            continue
        if said is not None:
            done[video] = said
    for run_id, video, at in list(_private(db, since)):
        try:
            state = _state(db, video)
            if (state.get("set") or state.get("early", 0) >= EARLY or now < at + AFTER
                    or coordinator._short_dry(run_id)):
                continue
            state["early"] = state.get("early", 0) + 1
            _keep(db, video, state)                     # counted before it is sent
            done[video] = bool(_try(coordinator, run_id, video).get("set"))
            if done[video]:
                _keep(db, video, {**state, "set": now.astimezone(UTC).isoformat()})
        except Exception:  # noqa: BLE001
            log.exception("The cover of the private Short of %s could not be set early.", run_id)
    return done


def _one(coordinator: Any, run_id: str, video: str, at: datetime, now: datetime) -> bool | None:
    """The next step for one published Short: None when nothing is due."""
    db, state = coordinator.db, _state(coordinator.db, video)
    tries = int(state.get("tries") or 0)
    due = post_schedule._parse(state.get("next")) or at + AFTER
    if tries > len(PAUSES) or is_set(db, run_id, video) or coordinator._short_dry(run_id):
        return None
    if state.get("set"):              # set while it was private: its receipt now, and nothing is sent
        _record(db, run_id, video, {"set": True, "error": None}, set_at=state["set"])
        return True
    if now < due:
        return None
    pause = PAUSES[tries] if tries < len(PAUSES) else timedelta(0)
    _keep(db, video, {**state, "tries": tries + 1, "next": (now + pause).astimezone(UTC).isoformat()})
    res = _try(coordinator, run_id, video)
    _record(db, run_id, video, res)
    log.info("The cover of the Short of %s, try %d: %s.", run_id, tries + 1,
             "set" if res.get("set") else res.get("error"))
    if res.get("set"):
        return True
    if tries == len(PAUSES):
        _tell(coordinator, run_id, res)
    return False


def _tell(coordinator: Any, run_id: str, res: dict[str, Any]) -> None:
    from main import _notice
    db = coordinator.db
    _notice(coordinator, f"🖼 <b>{html.escape(db.run_name(run_id))}</b>: its YouTube Short has no cover\n\n"
            f"I tried {len(PAUSES) + 1} times: {html.escape(str(res.get('error') or 'no reason was given')[:300])}. "
            "The Short itself is out. The button tries once more.",
            section="info", key=f"cover-missing:{run_id}", run=run_id, replace=True,
            actions=[{"text": "▶️ YouTube thumbnail", "callback_data": f"ytthumb:{db.run_key(run_id)}"}])
