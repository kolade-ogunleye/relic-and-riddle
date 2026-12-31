"""
src/rehearsal.py
================
Every post is rehearsed before its slot (rc98). Production, 26 December 2026: a carousel was drawn at its slot and only
then held, for a credit record nobody could have asked about before. Four more would have failed the same way.

A rehearsal runs the slot's OWN code (main._post_booking, main._send_carousel, the publisher) on a stand-in coordinator
and stops where the first byte would leave for a platform (Stopped). So whatever the slot would refuse is found here,
also a refusal added later. It changes nothing:

- it works on a copy of the database, thrown away afterwards (no booking, approval, slot, photo or ledger row changes);
- the uploaders it holds cannot send: each raises Stopped when it is about to (_mute);
- the release report its code writes goes to a folder of its own (`place`), and slides are drawn in carousel_draw/,
  never where the publisher posts from. One record is written where the slot writes it, so that both have one answer: a
  fact check asked again after a code update (fact_evidence.RECHECK_FILE, signed and bound to the approved copy). A
  refusal in it holds as it holds the slot: until the rules, the research or the copy change;
- the bot it talks to is silent: what it would have said is read here instead.

`before_review` rehearses a finished package before its review, `work` every booked post of the next DAYS days once a
night and once after each new version of the bot. What nobody can know before (a platform that is down, a quota, a
checker without a verdict) is no finding: the post is rehearsed again next time.
"""
from __future__ import annotations

import copy
import html
import json
import logging
import re
import sqlite3
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import config

log = logging.getLogger(__name__)

DAYS = 7                     # how far ahead the booked posts are rehearsed
HOUR = 5                     # local time: the nightly round starts from here, before the day's first post
QUIET = timedelta(minutes=20)   # none is started this close to a due post, which is never delayed (a deck takes ~8 min)
DECK_CALLS = 20              # model calls a deck's drawing may take: not started with fewer left today
STATE = "rehearsal"          # setting: {"round", "left": [booking ids], "day", "calls", "done_at", "seen", "bad"}
FOUND = "rehearsal:"         # setting per booking: {"problem", "final", "at", "said", "redrawn"}
BEGUN = timedelta(hours=2)   # a round that is not done this long after it began was kept from running all night
SOON = timedelta(hours=24)   # and a post that goes out this soon is then named with what kept it
REDRAWS = 2                  # how often a deck its look holds is drawn afresh by the rounds, in all
KEY = "rehearsal:"           # the Needs-you item of a booking that would not post
_SIDE: ContextVar[Path | None] = ContextVar("rehearsal_side", default=None)


class Stopped(BaseException):
    """The rehearsed post reached the point of sending: every check before it passed. Never an Exception, so no
    `except Exception` between the uploader and the rehearsal takes it for a failed upload."""


@dataclass
class Result:
    """What a rehearsal found: `problem` ("" for none), `final` when nothing about this post can mend it, `sure` False
    when it could not be judged now (never said as a problem)."""
    problem: str = ""
    final: bool = False
    sure: bool = True
    look: bool = False      # the slides as drawn are held: drawn afresh they may pass
    redrawn: bool = False   # they were drawn afresh in this rehearsal
    note: str = ""          # what it goes without, which is no problem: said in the day's line


def place(path: Path | str) -> Path:
    """Where a file of a run's folder is written and read: in its place, or in the rehearsal's own folder."""
    side = _SIDE.get()
    return Path(path) if side is None else side / Path(path).name


def under_way() -> bool:
    """Whether what runs here is a rehearsal: it ends before anything is sent."""
    return _SIDE.get() is not None


def _plain(text: str, limit: int = 500) -> str:
    from .control import clip_words
    said = html.unescape(re.sub(r"<[^>]+>", "", str(text)))
    return clip_words(" ".join(said.split()), limit)


def _as(thing: Any, kind: type) -> Any:
    """A copy of an object as a `kind` of its own class; a method set on the object itself never hides the kind's."""
    made = copy.copy(thing)
    made.__class__ = kind
    for name in [n for n, value in vars(made).items() if callable(value) and callable(getattr(kind, n, None))]:
        del made.__dict__[name]
    return made


def _mute(uploader: Any) -> Any:
    """The uploader, unable to send: every request of it takes its headers (or goes through _call) just before it
    leaves, so its text, files and fields are made as they would be, and then it stops."""
    def stop(self: Any, *a: Any, **k: Any) -> Any:
        raise Stopped(type(self).__name__)
    names = [n for n in ("_headers", "_call") if hasattr(uploader, n)] or [
        n for n in dir(uploader) if n.startswith(("publish", "upload", "set_", "retry", "send"))]
    return _as(uploader, type(type(uploader).__name__, (type(uploader),), dict.fromkeys(names, stop)))


class _Silent:
    """A bot that says nothing: any call on it answers None."""
    def __getattr__(self, name: str) -> Callable[..., None]:
        return lambda *a, **k: None


def _stand_in(coordinator: Any, folder: Path, may_draw: bool = True, drawn: bool = False, afresh: bool = False) -> Any:
    """The coordinator as it is, on a copy of its database, with muted uploaders and a silent bot. `drawn`: its slides
    were drawn a moment ago (the review, the preview) and are taken as they lie. `afresh`: slides that are held as they
    were drawn are drawn once more."""
    from . import carousel_lazy, slide_fix
    from .fact_evidence import RecheckUnavailable
    from .publication_lock import publication_lock
    from .release import ReleaseReportLocked
    real_db = coordinator.db
    source, target = sqlite3.connect(str(real_db.db_path), timeout=30), sqlite3.connect(str(folder / "copy.db"))
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    db = copy.copy(real_db)
    db.db_path = folder / "copy.db"
    db.claim_publication = lambda *a, **k: True          # its time is not now: spacing is asked for its own slot
    db._check_topic_booking = lambda *a, **k: None

    class StandIn(type(coordinator)):
        refused: list[Result]
        said: list[str]
        redrawn = False
        note = ""

        def _alert(self, text: str, *a: Any, **item: Any) -> bool:
            if "needs" in (item.get("section"), item.get("group")):
                self.said.append(_plain(text))
            return True

        def _may_post(self, run_id: str) -> bool:
            return True

        def _need_second_check(self, run: dict[str, Any], posting: bool = True) -> None:
            """A second fact check still missing (rc102) is made up by itself before the slot, so it is no problem of
            the post: said, and the rest is looked at. One that said no is."""
            from .second_check import WAITS, StillMissing
            try:
                super()._need_second_check(run, posting)
            except StillMissing:
                self.note = f"{WAITS}; it is asked for by itself"

        def _timed_upload(self, run: Any, upload: Callable[[], Any]) -> Any:
            return upload()

        def _ledger_error(self, run_id: str, kind: str, exc: Exception) -> None:
            log.info("Rehearsal: the repeat check of %s could not run (%s).", run_id, exc)

        def _draw_for_slot(self, run: dict[str, Any]) -> list[str]:
            """As the slot draws it, in carousel_draw/: the slot then posts this very drawing."""
            run_dir = Path(run["master_video_path"]).parent
            home, payload = slide_fix.source(self.db, run)       # rc102: the words you corrected, where there are any
            at = home or run_dir
            if drawn:
                record = carousel_lazy.load(at) or {"held": "not drawn yet", "transient": True}
            elif carousel_lazy.held_as_drawn(run_dir, payload, home) and not (afresh and may_draw):
                record = carousel_lazy.load(at) or {}
            elif not may_draw and not carousel_lazy.ready(run_dir, payload, home):
                record = {"held": "not drawn yet", "transient": True}
            else:
                self.redrawn = carousel_lazy.held_as_drawn(run_dir, payload, home)
                record = self._draw(run, run_dir, payload, reuse=not self.redrawn, home=home)
            if record.get("held"):
                raise carousel_lazy.CarouselHeld(record["held"], record)
            return sorted(str(p) for p in (at / carousel_lazy.STAGE / "carousel").glob(carousel_lazy.SLIDES))

        def _draw(self, run: dict[str, Any], run_dir: Path, payload: dict[str, Any], reuse: bool,
                  home: Path | None = None) -> dict[str, Any]:
            try:
                with publication_lock(real_db.db_path, "carousel:" + run["run_id"]):
                    return carousel_lazy.draw(run_dir, payload, self.multiformat_gen, _auditor(), reuse=reuse,
                                              in_use=self._photo_in_use(run["run_id"]), approved=True, home=home)
            except ValueError as e:   # its lock: a preview draws it now
                return {"held": str(e), "transient": True}

        def _hold_carousel(self, post: Any, held: Exception, binding: bool = False, final: bool = False,
                           when: str = "") -> None:
            record = getattr(held, "record", None) or {}
            self.refused.append(Result(_plain(str(held), 700), binding or final, not record.get("transient"),
                                       look=bool(record.get("held")), redrawn=self.redrawn))

        def _block_booking(self, post: Any, exc: Exception, now: datetime) -> None:
            self.refused.append(Result(_plain("; ".join(self._block_reasons(post["run_id"], exc)), 700)))

        def _hold_booking(self, post: Any, exc: Exception) -> None:
            sure = isinstance(exc, ValueError) and not isinstance(exc, (RecheckUnavailable, ReleaseReportLocked))
            self.refused.append(Result(_plain(str(exc)), sure=sure))

    twin = _as(coordinator, StandIn)
    twin.db, twin.telegram_bot, twin.refused, twin.said = db, _Silent(), [], []
    twin.topic_engine = copy.copy(coordinator.topic_engine)
    twin.topic_engine.db = db

    class Publisher(type(coordinator.publisher)):
        envelope: dict[str, Any] | None = None

        def publish_reel(self, envelope: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
            self.envelope = envelope
            return super().publish_reel(envelope, dry_run=dry_run)

        def publish_photos(self, run_id: str, topic_id: str, kind: str, photos: list[str], caption: str = "",
                           platforms: list[str] | None = None, **k: Any) -> dict[str, Any]:
            """Each request up to its sending: the first would hide what is wrong with Facebook's own."""
            names, stop, answer = platforms or ["facebook", "instagram"], None, {}
            for group in ([n for n in names if n != "facebook"], [n for n in names if n == "facebook"]):
                if not group:
                    continue
                try:
                    answer = super().publish_photos(run_id, topic_id, kind, photos, caption, platforms=group, **k)
                    if answer.get("held_platforms"):   # Facebook alone: the rest goes out, and nothing is to be done
                        twin.note = _plain("; ".join(answer["held_platforms"].values()))
                    else:
                        twin.refused.append(Result(_plain(str(answer.get("error")))))
                except Stopped as e:
                    stop = e
            if stop:
                raise stop
            return answer

        def voice_gate(self, run_id: str, what: str = "Reel") -> dict[str, Any]:
            gate = super().voice_gate(run_id, what)
            if gate.get("blocked"):
                twin.refused.append(Result(_plain(gate["error"])))
            return gate

        def tiktok_room(self, now: Any = None) -> str:
            return ""                                    # how many go out until then is not known

        def _tiktok_offered(self, up: Any, now: Any = None) -> list[str]:
            return [config.TIKTOK_PRIVACY_LEVEL]         # the account is asked at its slot
    muted = _as(coordinator.publisher, Publisher)
    muted.db, muted.publishers = db, [_mute(p) for p in coordinator.publisher.publishers]
    muted.__dict__["voice_notes"] = {}
    twin.publisher = muted
    return twin


def _auditor() -> Any:
    from .video_qa import QualityAuditor
    return QualityAuditor()


def _run(twin: Any, post: dict[str, Any], at: datetime) -> Result:
    """The booking as its slot at `at` treats it, up to the point of sending. An account that is not set up on this
    computer is a setting, said on Accounts, and nothing about the post. Its model calls are the rehearsal's cost."""
    from .run_cost import run_context, stage_context
    with run_context(post["run_id"]), stage_context("rehearsal"):
        found = _asked(twin, post, at)
    if NOT_SET.search(found.problem):
        return Result(found.problem, sure=False)
    return found


NOT_SET = re.compile(r"not configured|no publisher is configured|\b[A-Z]{2,}_[A-Z_]+\b.*\bnot set\b|token not set")


def _asked(twin: Any, post: dict[str, Any], at: datetime) -> Result:
    from . import post_schedule
    sent = False
    try:
        if post["kind"] == "carousel":
            run = twin.db.get_run(post["run_id"]) or {}
            refused = twin._carousel_refused(post, run)
            if refused:
                twin._hold_carousel(post, refused[0], **refused[1])
            else:
                reach = post_schedule.carousel_platforms(at, post_schedule.feed_posts_on(twin.db))
                only = {"platforms": list(reach)} if reach and reach != post_schedule.CAROUSEL_PLATFORMS else {}
                twin._send_carousel(post, run, at, only)
        else:
            if post["kind"] == "tiktok":                 # it follows its Reel, which has posted by then
                twin.db.update_run(post["run_id"], "published")
            elif post["kind"] == "reel":
                run = twin.db.get_run(post["run_id"]) or {}
                why = twin.db.topic_problem(run.get("topic_id") or "", at, run_id=post["run_id"], spacing_only=True)
                if why:
                    twin.refused.append(Result(_plain(why)))
            twin._post_booking(post, at)
    except Stopped:
        sent = True
    except Exception as e:  # noqa: BLE001 - at its slot this would end the posting pass; an outage says nothing
        log.info("The rehearsal of booking %s ended with %s: %s", post["id"], type(e).__name__, e, exc_info=True)
        sure = isinstance(e, (ValueError, TypeError, LookupError, AttributeError))
        twin.refused.append(Result(_plain(str(e)), sure=sure))
    if sent and post["kind"] == "reel" and twin.publisher.envelope and not twin.refused:
        sent = _short(twin)
    if twin.refused:
        return next((r for r in twin.refused if r.sure), twin.refused[0])
    if sent:
        return Result(note=twin.note, redrawn=twin.redrawn)   # its own words, or the missing second check
    if twin.said:
        return Result(twin.said[-1])
    return Result("it was not posted, and nothing said why", sure=False)


def _short(twin: Any) -> bool:
    """The Reel's YouTube Short, from the same envelope; it goes out right after the Reel."""
    envelope = twin.publisher.envelope
    if not config.YOUTUBE_SHORTS or "youtube" in (envelope.get("platforms") or []):
        return True
    try:
        for uploader in twin.publisher.publishers:       # in its own words: publish_short says only that it failed
            if hasattr(uploader, "short_request"):
                uploader.short_request(envelope)
        answer = twin.publisher.publish_short(envelope)
    except Stopped:
        return True
    except (ValueError, KeyError, TypeError) as e:
        answer = {"status": "failed", "error": str(e)}
    if answer.get("status") != "skipped" and not twin.refused:
        twin.refused.append(Result("its YouTube Short: " + _plain(str(answer.get("error")))))
    return True


@contextmanager
def _stage(coordinator: Any, may_draw: bool = True, drawn: bool = False,
           afresh: bool = False) -> Iterator[Any]:
    with tempfile.TemporaryDirectory(prefix="rehearsal-", ignore_cleanup_errors=True) as name:
        folder = Path(name)
        own = folder / "side"
        own.mkdir()
        token = _SIDE.set(own)
        try:
            yield _stand_in(coordinator, folder, may_draw, drawn, afresh)
        finally:
            _SIDE.reset(token)


def rehearse(coordinator: Any, post: dict[str, Any], at: datetime, may_draw: bool = True,
             afresh: bool = False) -> Result:
    """One booked post, as its slot at `at` will treat it; `afresh`: slides held as they were drawn are drawn again."""
    with _stage(coordinator, may_draw, afresh=afresh) as twin:
        return _run(twin, dict(post), at)


# ------------------------------------------------------------------ before the review
MENDS = {"reel": "Edit text changes its words; New version makes it again.",
         "carousel": "New version for the pictures may show others. The video is not affected."}


def before_review(coordinator: Any, run_id: str, kinds: tuple[str, ...] = ("reel", "carousel")) -> dict[str, Result]:
    """What the slots would refuse of a finished package: {kind: the refusal}, {} when nothing."""
    found = asked(coordinator, run_id, kinds)
    for kind, result in found.items():
        if result.problem and not result.sure:
            log.info("Rehearsal of the %s of %s not judged: %s", kind, run_id, result.problem)
    return {kind: r for kind, r in found.items() if r.problem and r.sure}


def asked(coordinator: Any, run_id: str, kinds: tuple[str, ...]) -> dict[str, Result]:
    """A finished package rehearsed as if it were approved now: {kind: the result}. Its slides are taken as they lie.
    The copy of the database gets the review card's record and an approval; a run already approved keeps its own."""
    from . import publishable
    found: dict[str, Result] = {}
    for kind in kinds:
        with _stage(coordinator, drawn=True) as twin:
            db = twin.db
            run = db.get_run(run_id) or {}
            master = Path(run["master_video_path"])
            if (db.get_approval(run_id) or {}).get("decision") != "approved":
                record = publishable.card_record(
                    run["script_payload"], db, run_dir=master.parent, topic_id=run["topic_id"], posting="slot",
                    master=run["master_video_path"], cover=run.get("thumbnail_cover_path") or None, run_id=run_id)
                publishable.save_record(db, run_id, record)
                db.record_approval(run_id, run["topic_id"])
                db.update_approval_decision(run_id, "approved", decided_by="rehearsal")
            from . import booked_version

            if source := booked_version.owner(db, run_id):
                # This schedule belongs only to the disposable copy made by _stage. Leave the real hold in place.
                side = _SIDE.get()
                if (not side or Path(db.db_path).resolve() != (side.parent / "copy.db").resolve()
                        or Path(coordinator.db.db_path).resolve() == Path(db.db_path).resolve()):
                    raise ValueError("The rehearsal needs its own copy of the schedule.")
                with db._conn() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    booked_version.bind_decision(conn, source, run_id, datetime.now(UTC).isoformat())
                    conn.execute("DELETE FROM settings WHERE key=?", (booked_version.HOLD + source,))
                    conn.execute("UPDATE scheduled_posts SET status='cancelled' WHERE run_id=? "
                                 "AND kind IN ('reel','carousel','tiktok')", (source,))
            db.update_run(run_id, "scheduled")
            now = datetime.now(UTC)
            pid = db.add_scheduled_post(run_id, kind, now.isoformat() if kind == "reel" else None, [],
                                        status="pending" if kind == "reel" else "waiting")
            post = next(p for p in db.list_scheduled_posts(("pending", "waiting"), run_id=run_id) if p["id"] == pid)
            found[kind] = _run(twin, post, now)
    return found


def review_note(found: dict[str, Result]) -> str:
    """The review card's lines for what `before_review` found, each with what mends it."""
    names = {"reel": "video", "carousel": "carousel"}
    return "\n".join(f"🎭 The {names[kind]} would not post like this: {r.problem.rstrip('.')}. {MENDS[kind]}"
                     for kind, r in found.items())


# ------------------------------------------------------------------ the booked posts
def booked(coordinator: Any, now: datetime) -> list[tuple[dict[str, Any], datetime]]:
    """Every booked post of the next DAYS days that this bot will post, with its time, the soonest first. One whose time
    has passed posts now, or says itself why it is held."""
    from . import post_schedule
    from .posting_view import carousel_outlook
    from . import booked_version
    db, out = coordinator.db, []
    for post in db.list_scheduled_posts(("pending",)):
        if post["kind"] in booked_version.KINDS and booked_version.paused(db, post["run_id"]):
            continue
        try:
            due = post_schedule.booking_time(post["due_at"])
        except ValueError:
            due = None       # its slot says so itself, at once
        if due and (post["kind"] in ("fb_text", "fb_photo") or coordinator._may_post(post["run_id"])):
            out.append((post, due))
    waiting = [p for p in db.list_scheduled_posts(("waiting",))
               if coordinator._may_post(p["run_id"]) and not booked_version.paused(db, p["run_id"])]
    plan = carousel_outlook(db, now, may_post=coordinator._may_post)["plan"] if waiting else {}
    out += [(p, plan[p["id"]]) for p in waiting if p["id"] in plan]
    return sorted((x for x in out if now < x[1] <= now + timedelta(days=DAYS)), key=lambda x: x[1])


def _state(db: Any) -> dict[str, Any]:
    try:
        state = json.loads(db.get_setting(STATE) or "{}")
        return state if isinstance(state, dict) else {}
    except ValueError:
        return {}


def _found(db: Any, post_id: Any) -> dict[str, Any]:
    try:
        return json.loads(db.get_setting(f"{FOUND}{post_id}") or "{}")
    except ValueError:
        return {}


def would_not_post(db: Any, post_id: Any) -> str:
    """What the last rehearsal found wrong with a booking, "" when nothing (or it was not rehearsed)."""
    return str(_found(db, post_id).get("problem") or "")


def _name(kind: str) -> str:
    from .posting_view import POST_NAME
    return {"reel": "video", "carousel": "carousel"}.get(kind) or POST_NAME.get(kind, kind)


def answered(db: Any, run_id: str) -> None:
    """A Preview drew the carousel anew and its slot would post it: what the last round said of it is mended."""
    from . import notifications
    for post in db.list_scheduled_posts(("waiting",), run_id=run_id):
        found = _found(db, post["id"])
        if post["kind"] == "carousel" and found.get("problem"):
            if _keep(db, post, {"redrawn": found.get("redrawn") or 0}):
                notifications.close_key(db, f"{KEY}{post['id']}")


def _keep(db: Any, post: dict[str, Any], found: dict[str, Any]) -> bool:
    """After a notice, recheck that the rehearsed version still owns a live booking."""
    from . import booked_version

    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT run_id, kind, status FROM scheduled_posts WHERE id=?", (post["id"],)).fetchone()
        if not row or row["run_id"] != post["run_id"] or row["status"] not in db._OPEN_KEPT:
            return False
        if row["kind"] in booked_version.KINDS and booked_version.held(conn, row["run_id"]):
            return False
        booked_version._set(conn, f"{FOUND}{post['id']}", json.dumps(found) if any(found.values()) else "",
                            datetime.now(UTC).isoformat())
    return True


def _file(coordinator: Any, post: dict[str, Any], at: datetime, result: Result) -> bool:
    """One item per booking, said when it is new or says something else; closed when nothing is wrong any more. False,
    and nothing is said, when the booking was cancelled or went out while it was rehearsed."""
    from . import notifications
    from .local_time import show
    from .posting_view import new_version_button
    from main import _notice
    db, before = coordinator.db, _found(coordinator.db, post["id"])
    if not db.booking_open(post["id"], owner=post["run_id"]):
        return False
    redrawn, key = int(before.get("redrawn") or 0) + result.redrawn, db.run_key(post["run_id"])
    # a Facebook gallery that would not go out asks nothing of you: its carousel is out, and this waits (rc99)
    quiet = post["kind"] == "fb_gallery"
    item = f"gallery-booked:{post['run_id']}" if quiet else f"{KEY}{post['id']}"
    if not result.problem:
        if not _keep(db, post, {"redrawn": redrawn}):
            return False
        if before.get("said"):
            notifications.close_key(db, item)
        if result.redrawn:   # other slides than were seen: said once, quietly
            _notice(coordinator, f"🖼 <b>{html.escape(db.run_name(post['run_id']))}</b>: its carousel was drawn again "
                    "and now passes.", section="info", key=f"rehearsal-redrawn:{post['id']}", run=post["run_id"],
                    replace=True, buttons=[[{"text": "🖼 Preview carousel", "callback_data": f"ccar:{key}"}]])
        return True
    if result.look and redrawn < REDRAWS:
        tail = "It is drawn again tonight."
    elif result.look:
        tail = f"Drawn again {redrawn} times it was held each time. Redraw draws it once more now, and shows it."
    elif result.final:
        tail = ("Nothing about it can be changed any more: only a new version of the bot could mend it, and then it is "
                "checked again.")
    else:
        tail = "It is checked again each night."
    text = (f"{html.escape(result.problem.rstrip('.'))}.\n\nFound in a rehearsal: nothing was sent, and it stays "
            f"booked. {tail}")
    said = before.get("said") == text
    if not said:
        rows = [[new_version_button(db, post["run_id"])]] if post["kind"] == "reel" else []
        if post["kind"] == "carousel" and not post["files"]:
            rows = [[{"text": "🔁 Redraw" if result.look else "🖼 Preview carousel", "callback_data": f"ccar:{key}"}]]
        said = _notice(coordinator, f"⚠️ <b>{html.escape(db.run_name(post['run_id']))}: its {_name(post['kind'])} "
                       f"({html.escape(show(at, '%a %d %b %H:%M %Z'))}) would not post</b>\n\n{text}",
                       section="info" if quiet else "needs",
                       key=f"gallery-booked:{post['run_id']}" if quiet else f"rehearsal:{post['id']}",
                       run=post["run_id"], replace=True,
                       buttons=[*rows, [{"text": "📋 Episode", "callback_data": f"cpost:{key}"}]])
    return _keep(db, post, {"problem": result.problem, "final": result.final, "at": at.isoformat(),
                            "said": text if said else "", "redrawn": redrawn})


def _round(db: Any, state: dict[str, Any], now: datetime) -> str:
    """The round due now, "" when none is: one a night, and one with each new version of the bot."""
    from .local_time import local
    from .release_info import release_label
    version = release_label() or ""
    night = local(now - timedelta(hours=HOUR)).date().isoformat()
    if state.get("version") != version or state.get("night") != night:
        state.update(version=version, night=night)
        return f"{night}|{version}"
    return ""


def work(coordinator: Any, idle: Callable[[], Any], now: Callable[[], datetime] | None = None) -> int:
    """The daemon's pass: starts the round that is due and rehearses what is left of it, one post at a time, while
    nothing else is being made and no post is close. `idle()` is a context manager that keeps the bot idle and gives
    True, or gives what it is busy with (words, or False). Returns how many were rehearsed."""
    from .llm import watch_served
    clock = now or (lambda: datetime.now(UTC))
    db, state, done = coordinator.db, _state(coordinator.db), 0
    if _round(db, state, clock()):
        week = booked(coordinator, clock())
        state.update(left=[p["id"] for p, _at in week], due={str(p["id"]): at.isoformat() for p, at in week},
                     begun=clock().isoformat(), seen=0, bad=0, unsure=0, aside=0)
        _forget(coordinator)
        db.set_setting(STATE, json.dumps(state))
    while state.get("left"):
        at_now = clock()
        posts = booked(coordinator, at_now)
        if any(at - at_now < QUIET for _p, at in posts):
            _kept(db, state, "a post was about to go out", at_now)
            break
        found = next(((p, at) for p, at in posts if p["id"] in state["left"]), None)
        if found is None:   # the rest posted, was cancelled or moved out of the week
            state["left"] = []
        else:
            day = at_now.date().isoformat()
            if state.get("day") != day:
                state.update(day=day, calls=0)
            left = config.REHEARSAL_CALLS_PER_DAY - int(state.get("calls") or 0)
            with idle() as free:
                if free is not True:
                    _kept(db, state, free or "a video was being made", at_now)
                    break
                with watch_served() as served:
                    try:
                        tried = int(_found(db, found[0]["id"]).get("redrawn") or 0)
                        result = rehearse(coordinator, *found, may_draw=left >= DECK_CALLS, afresh=tried < REDRAWS)
                    except Exception as e:  # noqa: BLE001 - a rehearsal that breaks is no finding about the post
                        log.exception("The rehearsal of booking %s broke.", found[0]["id"])
                        result = Result(f"{type(e).__name__}: {e}", sure=False)
                state.pop("kept", None)
                counts = True
                if result.sure:
                    counts = _file(coordinator, *found, result)
                else:
                    log.info("Rehearsal of booking %s not judged: %s", found[0]["id"], result.problem)
            state["calls"] = int(state.get("calls") or 0) + len(served)
            state["left"] = [i for i in state["left"] if i != found[0]["id"]]
            tally = "unsure" if not result.sure else "bad" if result.problem else "aside" if result.note else ""
            state["seen"] = int(state.get("seen") or 0) + counts
            if tally and counts:
                state[tally] = int(state.get(tally) or 0) + 1
            done += 1
        state["done_at"] = clock().isoformat()
        db.set_setting(STATE, json.dumps(state))
    return done


def _kept(db: Any, state: dict[str, Any], why: str, now: datetime) -> None:
    """What keeps the round from going on, and since when: said when it stays so all night (`line`)."""
    if (state.get("kept") or {}).get("why") != why:
        state["kept"] = {"why": why, "since": now.isoformat()}
        db.set_setting(STATE, json.dumps(state))


def _forget(coordinator: Any) -> None:
    """What was found about a booking that is not open any more goes, with its item."""
    from . import notifications
    db = coordinator.db
    ids = {str(p["id"]) for p in db.list_scheduled_posts(("pending", "waiting", "posting", "blocked"))}
    with db._conn() as conn:
        keys = [r["key"] for r in conn.execute("SELECT key FROM settings WHERE key LIKE ? AND value != ''",
                                               (FOUND + "%",))]
    for key in keys:
        if key.removeprefix(FOUND) not in ids:
            notifications.close_key(db, KEY + key.removeprefix(FOUND))
            db.set_setting(key, "")


def line(db: Any, now: datetime | None = None) -> str | None:
    """The day's one line: how many of the week's posts were rehearsed, what came of it and how many are still to be. A
    post that goes out within a day and was kept from its rehearsal all night is named with what kept it. None before
    the first round, and when nothing is booked."""
    from .local_time import show
    state, now = _state(db), now or datetime.now(UTC)
    seen, bad, unsure, aside = (int(state.get(k) or 0) for k in ("seen", "bad", "unsure", "aside"))
    left = [i for i in state.get("left") or [] if db.booking_open(i)]
    if not seen:
        said = f"🎭 {len(left)} booked post{'s' if len(left) != 1 else ''} not rehearsed yet" if left else ""
    else:
        what = (f"{bad} would not post (see Needs you)" if bad else
                "all would post" if not unsure and not left else "none would be held")
        said = (f"🎭 {seen} booked post{'s' if seen != 1 else ''} rehearsed "
                f"{show(state['done_at'], '%a %H:%M %Z')}: {what}"
                + (f", {aside} without Facebook (no AI label for photos there)" if aside else "")
                + (f", {unsure} not judged yet" if unsure else "")
                + (f", {len(left)} not rehearsed yet" if left else ""))
    due, kept = state.get("due") or {}, state.get("kept") or {}
    soon = sum(1 for i in left if due.get(str(i)) and datetime.fromisoformat(due[str(i)]) - now <= SOON)
    if soon and kept and now - datetime.fromisoformat(state["begun"]) >= BEGUN:
        said += (f". {soon} of them go{'es' if soon == 1 else ''} out within a day; what kept the check from "
                 f"running: {kept['why']} (since {show(kept['since'], '%a %H:%M %Z')})")
    return said or None
