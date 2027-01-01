"""
src/review_panel.py
===================
The review in the navigator (rc93, step 4 of the bot remodel; docs/reviews/rc93-review-2026-12/README.md).

- **Opened on request.** No review lies in the chat by itself: it is opened from the pinned card, Home, Reviews, the
  ring line or Next. An open review is two messages: the navigator, which shows all it is made of as one card
  (review_card), and under it the video, which carries the verdict and the buttons (a phone opens at the bottom: the
  video, the verdict and Approve are what it shows). Leaving it, by any way, takes the video out of the chat. A video
  that Telegram did not take leaves the verdict and the buttons on the card itself, without Approve.
- **Its pages** (Edit text, the reasons for a new version or a rejection, your own words, a note) are drawn where the
  buttons are.
- **Decisions.** Approve is one tap, on a button that names the episode. The card stays on that episode: a label that
  does nothing stands where Approve stood, Undo is on the card until 15 minutes before the post, and the next review
  opens only with Next. Approve counts only on a card that has stood still for APPROVE_STILL_SECONDS, and only with
  the number the bot gives out now (APPROVE_NUMBER): a tap from before a restart, or from a gap in which the bot heard
  nothing from Telegram, carries an older one. Telegram gives a tap no time of its own: the bot knows when it arrived,
  never when it was made. A message of the bot's own that must go out while an Approve is on the screen turns it into
  "Show Approve again" first (sleep), so nothing moves under the finger.
- **The bot itself never takes away a card whose Undo runs** (rest): after 15 minutes without a tap, a restart or the
  daily re-post only its video goes.
- **Uploads.** Each video and picture is sent once, silently, when nobody is active in the chat, and removed at once;
  from then on it is shown by Telegram's own number for it (prepare). What could not be sent is said on the card.

What a decision is checked against is unchanged: the bound message, the revision and the question on the button, the
files as they were when the video was shown, the release gate and the posting copy on record.

Every value shown comes from the run's own records: its script payload, its release gate report, the copy Approve
posts (publishable.card_record, the QF-43 record the envelope must match) and the files under its folder.

Lock order: Layout._rebuild_lock -> the bot's _dashboard_lock -> Layout._lock -> ReviewPanel._lock -> the message's
lock. Each entry that a tap, a typed word or the renderer's round calls takes the first four in that order (_serial);
sleep() takes only the last two, so a sender holding Layout._lock can call it. While they are held nothing calls a
command handler or kicks the layout: those calls wait until the locks are released.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import html
import json
import logging
import re
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import config, publishable, review_card, review_order, slide_words
from .credits import sha256_file
from .review_card import bold, para, quote
from .review_evidence import ReviewEvidence

log = logging.getLogger(__name__)

REMINDED = "review-reminded:"  # setting, for each run: the delivery whose closing was rung
CLOSING = "v2-review-closing"  # setting: the line that says a review closes, and the button that opens that review
OPEN = "v2-review"  # setting: the open review (which run, its messages, its page)
STATE = "review-panel"  # telegram_state namespace: each delivered review's record (files, file ids)
HANDLES = "review-media-handle"  # telegram_state namespace: a Telegram file handle -> its uploaded bytes' digest
NOTE = "review-note:"  # setting: words typed at a reason page, kept with the run until it is decided
OLD_SLOT = "layout:review"  # the review message of rc89 to rc92 (a telegram_cards row)
OLD_REDRAW = "review-panel-redraw"  # while a review waits this says "draw": never read here; a release before this one,
#                                     after a step back, sends its own review message then
REDRAW_KEY = "v2-review-redraw"  # set by a process that is not the renderer: the renderer draws the open review
SLEEP_KEY = "v2-review-sleep"  # ... or puts its Approve to sleep, because that process is about to send
CAPTION_HEAD = "📄 <b>Current caption</b>\nTap the text to copy it whole, edit it, then send it as a new message."
REASON_SECONDS = 300  # the reason page goes back to the review after this
REJECT_NOTE_SECONDS = 120  # a note after a rejection's reason can be typed this long
INPUT_SECONDS = 600  # Edit text and In my words wait this long
INPUT = "rvin"  # the review's name in the bot's one armed input (awaiting_reply)
SLIDES_HEAD = "🖼 <b>The slides' words</b>\nCopy what you want to change with its label, edit it, then send it."
FULL_CAPTION_KEY = "review-full-caption"  # the message Edit text's 📄 Full caption sent
EDIT_FAILED = "❌ Not changed: the edit could not be finished. Try other words, or send it again in a minute."
EDIT_BUSY = "❌ Not changed: another edit of this episode is still being checked. Send yours again in a minute."
STRAY = "v2-review-stray"  # setting: the card under which a video may stand whose sending got no answer
APPROVE, UNDO, LABEL, WAKE, AGAIN = "v2.ok", "v2.undo", "v2.off", "v2.wake", "v2.again"
NO_FLASH = review_card.NO_FLASH
REVIEW_ACTIONS = {
    APPROVE,
    UNDO,
    LABEL,
    WAKE,
    AGAIN,
    NO_FLASH,
    "rvp",
    "rvr",
    "rvg",
    "rvk",
    "rvs",
    "rvn",
    "rvd",
    "rvu",
    "rve",
    "rvc",
    "rvshow",
    "rvua",
    "rvx",
    "rvf",
}
OPENERS = {"rvshow", "rvp", AGAIN}
DECISION_CONTROLS = {APPROVE, UNDO, WAKE, "rvr", "rvg", "rvk", "rvs", "rvn", "rvd", "rvu", "rve", "rvc", "rvf"}
DECISION_CONTROLS.add(NO_FLASH)
REFUSED_SECONDS = 60.0  # after a drawing Telegram refused, the next one the round tries by itself (_follow)
PARTED_SECONDS = 15.0  # after an edit that left card and video apart, the next try to bring them together
COPY_LIMIT = 256  # what Telegram's copy_text button holds (CopyTextButton.text: 1-256 characters)
APPROVE_STILL_SECONDS = 3.0  # Approve counts on a card that has stood still this long
OTHER_STILL_SECONDS = 1.0  # ... and an Undo, or a reason that decides, this long (the end of a double tap)
APPROVE_NUMBER = "review-approve-number"  # setting: the number an Approve must carry to count (renumber)
CHAT_MOVED = "review-chat-moved"  # setting: when a process of the bot last sent or deleted a message
BOOKING_SECONDS = 600  # how long "its time is being booked" is said after the Undo window
VIDEO_KEPT_SECONDS = 1200  # the video is on record to be deleted this far ahead, moved on while it is open
QUIET_SECONDS = 120  # nothing is uploaded this soon after a tap or a word of the operator's
UPLOAD_AGAIN_SECONDS = 600  # an upload that failed is tried again after this, or when the review is opened
PREVIEW_SECONDS = 20 * 60  # a carousel preview still being drawn after this is given up
NOTE_SHOWN = 160  # a kept note's words on a page (the whole note is stored)
NOT_YET_MOVED = "☝️ Not approved yet: the screen had just changed when you tapped. Tap Approve again if you meant it."
NOT_YET_AWAY = (
    "☝️ Not approved yet: the bot was away between drawing this button and your tap. Tap Approve again if you meant it."
)
JUST_MOVED = "Nothing was done: the card had just changed. Tap it again if you meant it."
CHANGED_REVIEW = "This review changed since this card was drawn, so nothing was done."
REASON_VERBS = {"rej": "Reject", "reg": "New version"}  # a reason page's stamp -> the button that opens it again
SAID = {"approved": "✅ Approved", "rejected": "❌ Rejected", "regenerate": "🔄 New version ordered"}
PROMPTS = {"edit", "reject", "regen", "limit", "words", "noted", "got"}


def enabled() -> bool:
    return bool(getattr(config, "TELEGRAM_CLEAN_CHAT", False))


def has_delivery_manifest(record: dict[str, Any] | None) -> bool:
    return bool(
        isinstance(record, dict)
        and record.get("revision") is not None
        and record.get("fingerprint")
        and record.get("files")
        and record.get("video_hash")
    )


def _control_revision(view: dict[str, Any]) -> str:
    """The delivered cut, plus the particular question when a button answers a prompt."""
    revision = view.get("revision")
    if revision is None:
        return ""
    if view.get("face"):
        return f"{revision:x}.{view['face'][:3]}.{view.get('prompt', '')}"
    return f"{revision:x}"


def reason_labels() -> dict[str, str]:
    """improve.REASONS as the reason page shows them, Pictures first: "Other" is "In my words", which asks for your
    words (operator ruling, 2026-11-11). The codes are unchanged, so the ledger and the new version read them as
    before."""
    from .improve import REASONS

    return {"pictures": REASONS["pictures"], **REASONS, "other": "In my words"}


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def cut(text: Any, room: int) -> str:
    """A plain text within `room` characters: whole when it fits, else cut at a word with an ellipsis."""
    from .notifications import clip

    text = str(text if text is not None else "")
    return text if len(text) <= room else clip(text, room)


# ------------------------------------------------------------------ the run's records
def side_by_side(images: list[Path], out: Path, height: int = 720) -> Path | None:
    """One picture of an illustration beside its reference(s), as the review albums showed them in turn."""
    try:
        from PIL import Image

        opened = []
        for p in images:
            with Image.open(p) as im:
                im = im.convert("RGB")
                w = max(1, round(im.width * height / max(1, im.height)))
                opened.append(im.resize((w, height)))
        gap = 16
        canvas = Image.new("RGB", (sum(i.width for i in opened) + gap * (len(opened) - 1), height), (18, 18, 18))
        x = 0
        for im in opened:
            canvas.paste(im, (x, 0))
            x += im.width + gap
        if canvas.width > 2560:  # a photo Telegram shows whole: width at most 2,560
            canvas = canvas.resize((2560, max(1, round(height * 2560 / canvas.width))))
        out.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out, "JPEG", quality=85)
        return out
    except Exception as e:  # noqa: BLE001 - the illustration and its reference are then shown one after the other
        log.warning("Could not put the illustration beside its reference (%s): %s", out.name, e)
        return None


def covers_of(payload: dict[str, Any], run_dir: Path, cover: Path) -> list[dict[str, Any]]:
    """The Covers tab: the Reel's final cover and its profile-grid tile, the covers Approve posts (a documentary
    posts its 16:9 thumbnail, which its video shows: none). The dashboard's Covers screen shows the same two."""
    if payload.get("delivery_profile") == "deep_dive_16x9" or not cover.is_file():
        return []
    out = [{"path": str(cover), "caption": "Final cover · the Reel's cover"}]
    grid = run_dir / "thumbnail_profile_grid.jpg"
    if grid.is_file():
        out.append({"path": str(grid), "caption": "Profile-grid tile · how the Reel shows in the profile grid"})
    return out


def pictures_of(payload: dict[str, Any], run_dir: Path) -> list[dict[str, Any]]:
    """The Pictures tab, in order: each illustration beside its reference(s) (one picture; the narrated line, the
    reference's title and licence as its caption, from the run's picture_fit record), then the
    carousel slides Approve posts."""
    out: list[dict[str, Any]] = []
    for g in (payload.get("picture_fit") or {}).get("generated") or []:
        if not isinstance(g, dict):
            continue
        art = Path(str(g.get("path") or "")) if g.get("path") else run_dir / str(g.get("to") or "")
        if not art.is_file():
            continue
        refs = [
            r for r in g.get("references") or [] if isinstance(r, dict) and Path(str(r.get("path") or "")).is_file()
        ]
        beat = str(g.get("beat"))
        pair = (
            side_by_side([art] + [Path(str(r["path"])) for r in refs], run_dir / "review_pairs" / f"beat_{beat}.jpg")
            if refs
            else None
        )
        line = f"“{_e(str(g.get('line') or '')[:400])}”"
        if refs:
            said = "; ".join(f"{_e(str(r.get('title') or '')[:160])} ({_e(r.get('licence') or '?')})" for r in refs)
            caption = f"{line}\nBeat {_e(beat)} · illustration, then its reference: {said}"
        else:
            caption = f"{line}\nBeat {_e(beat)} · illustration · no reference: a kind of thing, drawn from the facts"
        if pair:
            out.append({"path": str(pair), "caption": caption})
        else:
            out.append({"path": str(art), "caption": caption})
            out += [
                {
                    "path": str(r["path"]),
                    "caption": f"Beat {_e(beat)} · reference: {_e(str(r.get('title') or '')[:160])} "
                    f"({_e(r.get('licence') or '?')})",
                }
                for r in refs
            ]
    slides = sorted((run_dir / "carousel").glob("carousel_slide_*.jpg"))
    out += [
        {"path": str(p), "caption": f"Carousel slide {n} of {len(slides)} · posted on approval"}
        for n, p in enumerate(slides, 1)
    ]
    return out


def video_photos(run_dir: Path) -> int | None:
    """How many photos the video shows: the distinct source pages of the photos its provenance ledger records
    (origin "source_media"; a graphic drawn over a photo counts that photo once, a drawn map or timeline none). None
    when the ledger cannot be read. The card's facts line says this, and the Pictures tab's button counts its own
    pages (pictures_of: illustrations, carousel slides): "2 pictures" on a video of 7 photos counted
    those (dev Derinkuyu, 2026-12-18). The operator's own photographs count too, each by its file (its
    sha256, else its name): they have no public page (their source is "Own work ...", image_upload), and every
    upload has the same title ("Operator-supplied image": review round 2, L-a counted 3 of them as 1)."""
    try:
        assets = json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8")).get("assets") or []
    except (OSError, ValueError, AttributeError):
        return None

    def photo(a: dict[str, Any]) -> str | None:
        source = str(a.get("source_url") or "").strip()
        if source.startswith("http"):
            return source
        if a.get("own_work") or source.lower().startswith("own work"):
            return "own:" + str(a.get("sha256") or a.get("file") or a.get("title"))
        return None  # a drawn map or timeline

    return len({photo(a) for a in assets if isinstance(a, dict) and a.get("origin") == "source_media"} - {None})


def frames_of(run_dir: Path) -> list[dict[str, Any]]:
    """Pictures of the finished video, in order: the ones its own check looked at, at most review_card.FRAMES of them,
    evenly apart."""
    found = sorted((Path(run_dir) / "qa_frames").glob("qa_*.jpg"))
    if len(found) > review_card.FRAMES:
        step = (len(found) - 1) / (review_card.FRAMES - 1)
        found = [found[round(n * step)] for n in range(review_card.FRAMES)]
    return [{"path": str(p)} for p in found]


# ------------------------------------------------------------------ the review
def _serial(fn):
    """One entry at a time, with the locks in their order (module docstring); what must run without them runs after."""

    @functools.wraps(fn)
    def run(self, *args, **kwargs):
        if self._lock._is_owned():  # nested: already in order
            return fn(self, *args, **kwargs)
        layout = self.bot.layout
        with layout._rebuild_lock, self.bot._dashboard_lock, layout._lock, self._lock:
            self._holding = True
            try:
                result = fn(self, *args, **kwargs)
            finally:
                self._holding = False
                later, self._deferred = self._deferred, []
        for call in later:
            try:
                call()
            except Exception as e:  # noqa: BLE001 - a deferred redraw never breaks the tap that asked for it
                log.warning("Review follow-up failed: %s", e)
        return result

    return run


def _text_to_edit(posted: Any, payload: dict[str, Any]) -> str:
    """The caption Edit text offers. With short captions (rc91) it is the stored caption whole, without its credit
    lines, which the pipeline writes: both forms of the post are made from it, so a cut form is never sent back as the
    caption. "" while there are none: the posted caption is then offered as before."""
    from .credits import without_credit_lines

    return (
        without_credit_lines(str(payload.get("caption") or ""))
        if isinstance(posted, dict) and posted.get("short_copy")
        else ""
    )


SHORT_EDIT_NOTE = (
    "This is the whole caption. The short captions are cut from it, and the credits are written again by themselves.\n"
)


class ReviewPanel:
    """The one open review of a bot. Only the renderer process sends, edits or deletes it: another process (a run's
    worker, a command line) writes the review's records and asks the renderer to draw."""

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.clock = time.time
        self._lock = threading.RLock()
        self._holding = False
        self._deferred: list = []
        self._wrote = False
        self._uploads = threading.Lock()  # one upload at a time
        self._uploading = False
        self._tried: dict[str, float] = {}  # run -> when its files were last sent ahead
        self._refused = (0.0, 0.0)  # when Telegram last refused a drawing, and how long the round then waits
        self._mine = threading.local()  # this thread is drawing the review itself (TelegramApprovalBot._api)

    def _later(self, call) -> None:
        """Runs `call` once the locks are released (now, when they are not held)."""
        if self._holding:
            self._deferred.append(call)
        else:
            call()

    def _kick(self) -> None:
        self._wrote = True
        self._later(self.bot.layout.kick)

    def _redraw_notes(self) -> None:
        """A tap wrote an item (Approved, Rejected, an Undo): the pinned card is drawn now, as a tap on it does."""
        layout = self.bot.layout
        if layout.is_renderer():
            layout.redraw()
        else:
            layout.kick()

    def _may_draw(self) -> bool:
        """Only the renderer draws: this process when it holds the lease, or takes it because nobody holds it (a command
        line run alone)."""
        from .telegram_layout import holder

        other = holder(self.db, self.clock())
        layout = self.bot.layout
        return other == layout.owner or (other is None and layout.take())

    @contextlib.contextmanager
    def drawing(self):
        """What this thread sends or edits meanwhile is the review itself."""
        before, self._mine.now = getattr(self._mine, "now", False), True
        try:
            yield
        finally:
            self._mine.now = before

    def is_drawing(self) -> bool:
        return bool(getattr(self._mine, "now", False))

    # ---------------------------------------------------------- what is on record
    def record(self, run_id: str) -> dict[str, Any] | None:
        from .telegram_state import get_record

        value = get_record(self.db, STATE, run_id)
        if isinstance(value, dict) and value.get("pictures"):  # an earlier release listed its Story pictures too
            value["pictures"] = [
                p for p in value["pictures"] if Path(str(p.get("path") or "")).parent.name != "stories"
            ]
        return value

    def view(self) -> dict[str, Any]:
        """The open review as it was last drawn, or {}."""
        try:
            value = json.loads(self.db.get_setting(OPEN) or "{}")
        except (ValueError, TypeError, AttributeError):
            value = {}
        return value if isinstance(value, dict) else {}

    def _navigator(self) -> int | None:
        stored = self.db.get_setting("telegram_dashboard_id")
        return self.bot._current_panel(int(stored)) if stored and stored.isdigit() else None

    def message(self) -> int | None:
        """The navigator, while it shows a review."""
        mid = self.view().get("mid")
        return int(mid) if mid and mid == self._navigator() else None

    def video_message(self) -> int | None:
        return self.view().get("video") if self.message() else None

    @staticmethod
    def _board_of(view: dict[str, Any]) -> int | None:
        """The message that carries the verdict and the buttons: the video, or the card when there is none."""
        return view.get("video") or view.get("mid")

    def board(self) -> int | None:
        """The open review's message with the buttons, the one its review is bound to; None while none is open."""
        return self._board_of(self.view()) if self.message() else None

    def as_navigator(self, cq: dict[str, Any]) -> None:
        """A tap under the video on a button that is not the review's (Home, Queue, its posts) is a tap on the
        navigator above it: that page is drawn there."""
        message = cq.get("message") or {}
        if (
            str(cq.get("data", "")).partition(":")[0] not in REVIEW_ACTIONS
            and message.get("message_id")
            and message["message_id"] == self.video_message()
        ):
            cq["message"] = {k: v for k, v in message.items() if k not in ("video", "caption")} | {
                "message_id": self.message()
            }

    def _save(self, view: dict[str, Any], *, conn=None) -> None:
        value = json.dumps(view)
        if conn is None:
            self.db.set_setting(OPEN, value)
            self._sync_input(view)
        else:
            conn.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES(?,?,datetime('now')) ON CONFLICT(key) DO "
                "UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (OPEN, value),
            )

    def waiting(self) -> list[str]:
        """The reviews that can be decided now, the newest first (review_order)."""
        return [
            w.run_id
            for w in review_order.reviews(self.db)
            if (self.db.get_run(w.run_id) or {}).get("status") == "pending_approval"
        ]

    def decided(self, view: dict[str, Any]) -> str | None:
        """The decision this view shows: the one on record for its run, whoever took it. None while it waits."""
        decision = (self.db.get_approval(view.get("run")) or {}).get("decision") if view.get("run") else None
        return decision if decision in SAID else None

    def late(self, run_id: str) -> bool:
        """It closed without a decision."""
        stale = getattr(self.db, "review_stale", None)
        decision = (self.db.get_approval(run_id) or {}).get("decision")
        return decision == "timeout" or (decision == "pending" and callable(stale) and bool(stale(run_id)))

    def _undo_runs(self, view: dict[str, Any]) -> bool:
        """Whether the card holds an Undo that can still be used."""
        return self.decided(view) in ("approved", "rejected") and self._stands(view)[0] in ("undo", "booking")

    def approve_shown(self, view: dict[str, Any] | None = None) -> bool:
        """Whether a live Approve is on the screen."""
        view = self.view() if view is None else view
        return bool(self.message() and view.get("approve") and not view.get("asleep") and not view.get("face"))

    # ---------------------------------------------------------- a decided review
    def _stands(self, view: dict[str, Any]) -> list[Any]:
        """What time or the worker changes on a decided card: [its state, when its Undo ends, its booked time].
        "undo": it can be undone; "booking": the Undo window is over and its time is being booked (Undo comes back
        with the booking); "over": too late to undo here; "out": it went out; "back": taken back from its booked
        time; "made": a new version was ordered."""
        run_id, decision = view["run"], self.decided(view)
        if decision == "regenerate":
            return ["made", None, None]
        until, now = self.undo_until(run_id), self.clock()
        if decision == "rejected":
            waits = (self.db.get_run(run_id) or {}).get("status") == "pending_approval"
            return ["undo", int(until), None] if until and now < until and waits else ["over", None, None]
        booked = next(
            (p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"), None
        )
        due = str(booked["due_at"]) if booked else None
        status = (self.db.get_run(run_id) or {}).get("status")
        # Only the Reel and its followers count. A separate Facebook post has its own approval.
        begun = not booked and (
            status in ("published", "publishing", "publish_unknown")
            or any(
                p.get("kind") not in ("fb_text", "fb_photo")
                for p in self.db.list_scheduled_posts(("posting", "published", "unknown", "blocked"), run_id=run_id)
            )
        )
        if view.get("back") == run_id and not booked and not begun:
            return ["back", None, None]
        if until and now < until and not begun:
            return ["undo", int(until), due]
        if (
            not booked
            and not begun
            and until
            and now < until + BOOKING_SECONDS
            and publishable.shown_record(self.db, run_id).get("posting") == "slot"
            and status in ("pending_approval", "approved")
        ):
            return ["booking", None, None]
        return ["out" if status == "published" else "over", None, due]

    def _undo_ends(self, until: float, zone: str = " %Z") -> str:
        """When an Undo ends: the time, with its day unless that is today."""
        from .local_time import local, show

        today = local(until).date() == local(self.clock()).date()
        return show(until, ("%H:%M" if today else "%a %H:%M") + zone)

    def _decided_lines(self, view: dict[str, Any], posted: dict[str, Any], held: str = "") -> list[str]:
        """A decided card's own words: what was decided, on which episode; when and where it goes out; its Undo. `held`:
        why it will not go out all the same."""
        from .local_time import show

        run_id, decision = view["run"], self.decided(view)
        state, until, due = self._stands(view)
        name = self.db.run_name_within(run_id, 24)
        said = self._reason_said(run_id)
        if decision == "regenerate":
            return [
                f"🔄 New version ordered · {name}",
                *([said] if said else []),
                "Its progress card shows it, and you can stop it there.",
            ]
        if decision == "rejected":
            return [
                f"❌ Rejected · {name}",
                *([said] if said else []),
                "Nothing goes out. "
                + (
                    f"Undo until {self._undo_ends(until)}; then the topic is set aside."
                    if state == "undo"
                    else "The topic is set aside."
                ),
            ]
        if state == "back":
            more = self.db.list_scheduled_posts(("pending", "waiting"), run_id=run_id)  # a Facebook post stays booked
            return [
                f"↩️ Taken back · {name}",
                "Its Reel does not go out. Posting shows what is still booked."
                if more
                else "Nothing goes out. Posting has the next steps.",
            ]
        when, where = due or posted.get("slot"), where_it_goes(posted, brief=bool(view.get("video")))
        to = f": {where}." if where else "."
        if state == "out":
            goes = "It went out" + to
        elif posted.get("posting") == "dry_run":
            goes = "Dry run: nothing is posted."
        elif held:
            goes = held
        elif state == "over" and not due:  # being posted, refused, held or moved: Posting knows, this card does not
            goes = "Posting shows where it stands."
        elif when:
            goes = f"Goes out {show(when, '%a %d %b %H:%M %Z')}" + to
        elif posted.get("scheduling_hold"):
            goes = f"Waits for a time: {posted['scheduling_hold']}"
        else:
            goes = "Goes out when the Undo time is over" + to
        # what the approval said it moves is true of the slot it named, not of a time chosen since
        if view.get("effect") and state in ("undo", "booking") and (not due or _same_time(due, posted.get("slot"))):
            goes += f"\n{view['effect']}"
        if state == "undo":
            then = f"Undo until {self._undo_ends(until)}."
        elif state == "booking":
            then = "Its time is being booked; then Undo comes back."
        elif due:
            then = "Undo time is over. Cancel on Posting works until the upload begins."
        else:
            then = "Undo time is over." if float(config.REVIEW_UNDO_MINUTES) > 0 else ""
        return [f"✅ Approved · {name}", goes, *([then] if then else [])]

    def _reason_said(self, run_id: str) -> str:
        try:
            given = json.loads(self.db.get_setting(f"decision_reason:{run_id}") or "{}")
        except ValueError:
            given = {}
        label, text = reason_labels().get(given.get("reason") or "", ""), str(given.get("text") or "")
        if given.get("reason") == "other" and text:
            return f"Your words: “{text}”"
        return f"Your reason: {label}." + (f" “{text}”" if text else "") if label else ""

    # ---------------------------------------------------------- the card
    def review(self, run_id: str) -> review_card.Review:
        """The review as it is on record now (review_card draws it)."""
        from .bot_identity import first_line
        from .control import runs_are_dry
        from . import local_time
        from .run_cost import format_run_cost_line

        run = self.db.get_run(run_id) or {}
        payload = run.get("script_payload") or {}
        evidence = ReviewEvidence.load(self.db, run_id, run)
        order = review_order.reviews(self.db)
        number = next((w.number for w in order if w.run_id == run_id), None)
        refused: list[str] = []
        from . import edit_refusal

        if claims := edit_refusal.load(run, (self.db.get_approval(run_id) or {}).get("revision")):
            refused = edit_refusal.blocks(claims)
        master = run.get("master_video_path")
        posted = evidence.posted if isinstance(evidence.posted, dict) else {}
        effect = ""
        if number and posted.get("posting") == "slot":
            from .own_time import approve_effect

            try:
                effect = approve_effect(self.db, run_id)
            except Exception as e:  # noqa: BLE001 - one line of the card, never the card
                log.warning("What approving %s would move could not be worked out: %s", run_id, e)
        from . import source_warn

        return review_card.Review(
            effect=effect,
            sources=source_warn.shown(self.db),
            run_id=run_id,
            key=self.db.run_key(run_id),
            name=self.db.run_name(run_id),
            short=self.db.run_name_within(run_id, 24),
            title=str(payload.get("title") or self.db.run_label(run_id)),
            payload=payload,
            evidence=evidence,
            record=self.record(run_id) or {},
            run_dir=Path(master).parent if master else None,
            live=posted.get("posting") != "dry_run",
            who=review_card.plain_text(first_line(self.bot.bot_token, not runs_are_dry(self.db))),
            place=f"review {number} of {len(order)}" if number and len(order) > 1 else "",
            first=""
            if (soonest := review_order.soonest(order)) and soonest.run_id == run_id
            else review_order.closes_first(self.db, order),
            stays=f"{local_time.show(until, '%a %d %b')}"
            if number and (until := review_order.stays_open(self.db, run_id))
            else "",
            cost=format_run_cost_line(self.db, run_id),
            refused=refused,
            note=str(self.db.get_setting("regenerating:" + run_id) or ""),
        )

    def page(self, view: dict[str, Any]) -> tuple[list[dict[str, Any]], list, str, list]:
        """(the card's blocks and buttons, the video's words and buttons) of the page in view. The buttons are on one of
        the two. `view` is told whether they offer an Approve."""
        from .asset_names import naming_for, topic_dir_of

        run = self.db.get_run(view.get("run")) or {}
        with naming_for(topic_dir_of(run.get("topic_id"))):  # its photos by their sheet numbers
            r = self.review(view["run"])
            if view.get("face") in PROMPTS:
                own, rows = self._prompt(view, r)
                whole = r.top() + own
            else:
                own, whole, rows = self._main(view, r)
            if view.get("video"):
                from .bot_identity import tag

                v = None if self.decided(view) else self._verdict(view, r)
                blocks = review_card.card(r, v, under=True)
                caption = review_card.as_caption(review_card.named(r, tag(self.bot.bot_token)), own)
        for button in [b for row in rows for b in row]:
            data = button.get("callback_data", "")
            if data.partition(":")[0] in DECISION_CONTROLS:
                button["callback_data"] = f"{data}:{_control_revision(view)}"
        return (blocks, [], caption, rows) if view.get("video") else (whole, rows, "", [])

    def words(self) -> str:
        """The open card's words (what a reply to it is about, the card ledger, the tests)."""
        if not self.view().get("run"):
            return ""
        blocks, _, caption, _ = self.page(self.view())
        return review_card.read(blocks) + ("\n" + review_card.plain_text(caption) if caption else "")

    def _verdict(self, view: dict[str, Any], r: review_card.Review) -> review_card.Verdict:
        v = review_card.verdict(
            r, seen=bool(view.get("seen")), late=self.late(r.run_id), undo=float(config.REVIEW_UNDO_MINUTES) > 0
        )
        revision = (self.db.get_approval(r.run_id) or {}).get("revision")
        if v.head != review_card.BLOCKED and not v.ok:
            return v  # its time is over
        if not has_delivery_manifest(r.record) or r.record.get("revision") != revision or view.get("resend"):
            return review_card.Verdict(
                False,
                review_card.BLOCKED,
                [
                    "Why: its video and its text on record do not belong together any more.",
                    "What fixes it: open it again (no cost).",
                ],
                "Why: its records do not belong together.",
                {"text": "🎬 Open it again", "style": "primary", "callback_data": f"resend:{r.key}"},
            )
        return v

    def _main(self, view: dict[str, Any], r: review_card.Review):
        """The review's own page: (what stands with the buttons, the whole card with it, the buttons)."""
        from .telegram_ui import HOME

        key, notice = r.key, str(view.get("notice") or "")
        view["approve"] = False
        waiting = self.waiting()
        at = waiting.index(r.run_id) if r.run_id in waiting else -1
        after = waiting[at + 1 :] + waiting[: max(at, 0)]  # Next goes round, by the numbers
        last = [
            {
                "text": f"Next: {self.db.run_name_within(after[0], 20)} ▶",
                "callback_data": f"rvshow:{self.db.run_key(after[0])}",
            }
            if after
            else {"text": "📜 All reviews", "callback_data": "creviews:"},
            HOME,
        ]

        def dead(words: str) -> dict[str, Any]:
            return {"text": words, "callback_data": f"{LABEL}:{key}"}

        decision = self.decided(view)
        if decision:
            from .voice_licence import gate_on

            held = (
                "It will not go out: its voice is not commercially licensed."
                if decision == "approved" and gate_on() and review_card.voice_flag(r)
                else ""
            )
            state, until, _ = self._stands(view)
            first = (
                {
                    "text": f"↩️ Undo · until {self._undo_ends(until, '')}",
                    "style": "primary",
                    "callback_data": f"{UNDO}:{key}",
                }
                if state == "undo"
                else {"text": "⏳ Progress", "callback_data": "cprog:"}
                if state == "made"
                else dead({"booking": "⏳ Booking its time", "back": "Undone"}.get(state, "Undo time is over"))
            )
            rows = [
                [first],
                [
                    {"text": "🗓 Its posts", "callback_data": f"cpost:{key}"}
                    if decision == "approved"
                    else {"text": "📋 Queue", "callback_data": "qrefresh:"}
                ],
                [dead("↩️ Taken back" if state == "back" else SAID[decision])],
                last,
            ]
            lead = self._decided_lines(view, r.posted, held)
            return (
                review_card.decision(r, None, lead, notice),
                [] if view.get("video") else review_card.card(r, lead=lead, notice=notice),
                rows,
            )
        v = self._verdict(view, r)
        if view.get("preview"):
            r.record["carousel"] = {
                "note": "⏳ Drawing both copies and checking them as its slot would. You can keep using the bot."
            }
        own = review_card.brief(r, v, notice)
        whole = [] if view.get("video") else review_card.card(r, v, notice=notice)
        if self.late(r.run_id):
            return (
                own,
                whole,
                [[v.fix], [{"text": "📋 Queue", "callback_data": "qrefresh:"}], [dead("🕘 Closed")], last],
            )
        top = [{"text": "✏️ Edit text", "callback_data": f"rve:{key}"}]
        if r.posted.get("carousel_at_slot") and not r.posted.get("carousel_held") and not view.get("preview"):
            top.append({"text": "🖼 Preview carousel", "callback_data": f"rvx:{key}"})  # drawn on demand (QF-81)
        if v.ok and view.get("asleep"):
            decide = {"text": "👁 Show Approve again", "callback_data": f"{WAKE}:{key}"}
        elif v.ok:
            view["approve"] = True
            decide = {
                "text": self._approve_label(r),
                "style": "success" if r.live else "primary",
                "callback_data": f"{APPROVE}:{key}:{view.get('number') or self.number()}",
            }
        else:
            decide = v.fix
        return (
            own,
            whole,
            [
                top,
                [
                    {"text": "🔄 New version", "callback_data": f"rvg:{key}"},
                    {"text": "❌ Reject", "style": "danger", "callback_data": f"rvr:{key}"},
                ],
                [decide],
                last,
            ],
        )

    def _approve_label(self, r: review_card.Review) -> str:
        def named(run_id: str):
            return functools.partial(self.db.run_name_within, run_id)

        return approve_label(named(r.run_id), r.key, [named(o) for o in self.waiting() if o != r.run_id], r.live)

    def _prompt(self, view: dict[str, Any], r: review_card.Review):
        """The pages that ask: Edit text, a reason, your words, a note. (what stands with the buttons, the buttons)"""
        from .telegram_ui import HOME

        face, key, view["approve"] = view["face"], r.key, False
        notice = [para(bold(str(view["notice"])))] if view.get("notice") else []
        regen = view.get("decision") == "regenerate"
        back = {"text": "← Keep it as it is", "callback_data": f"rvk:{key}"}
        cancel = [{"text": "← Back to the review", "callback_data": f"rvc:{key}"}, HOME]
        from .local_time import show

        until = (
            f"⌛ Waiting for your text until {show(float(view.get('input_until') or 0), '%H:%M %Z')}."
            if view.get("input_until")
            else ""
        )
        if face in ("reject", "regen"):
            return self._reasons(view, r, notice, back)
        if face == "limit" and view.get("short"):
            from .control import job_button
            from .telegram_images import topic_ref

            ref = topic_ref((self.db.get_run(r.run_id) or {}).get("topic_id") or "")
            return (
                [
                    para(bold("🔄 A new version cannot be made now")),
                    para(f"{view['short']}."),
                    para("This review stays as it is. Look for pictures first, then order the new version here."),
                ],
                [
                    [{**job_button(self.db, f"fetchimages:{ref}", "🔎 Find more"), "style": "primary"}],
                    [{"text": "🖼 Its pictures", "callback_data": f"v2.pics:{ref}"}],
                    [{**back, "text": "← Back to the review"}, HOME],
                ],
            )
        if face == "limit":
            from .control import NO_MORE_VERSIONS, no_more_versions_words

            words = review_card.plain_text(no_more_versions_words(self._verdict(view, r).ok))
            return (
                [para(bold(f"🔄 {NO_MORE_VERSIONS}")), para(words)],
                [[{**back, "text": "← Back to the review"}, HOME]],
            )
        if face == "noted":
            said = reason_labels().get(view.get("reason") or "", "")
            ask = (
                "Add a note for the new version: type it now, or tap Done. It starts then."
                if regen
                else "Add a note for the improvement log: type it now, or tap Done."
            )
            if regen and view.get("reason") == "pictures":
                from .photo_directions import HELP
                ask += "\n" + HELP
            if view.get("kept"):
                ask = f"📝 Note kept: “{view['kept']}”\nAdd to it: type now, or tap Done."
            row = [{"text": "Done", "style": "primary", "callback_data": f"rvd:{key}"}]
            if not regen and float(config.REVIEW_UNDO_MINUTES) > 0:
                row.append({"text": "↩️ Undo", "callback_data": f"rvu:{key}"})
            return (
                [para(bold(f"{SAID['regenerate' if regen else 'rejected']} · {said}")), para(ask)] + notice,
                [row, [HOME]],
            )
        if face == "words":
            return (
                [
                    para(bold("✍️ In your words")),
                    para(
                        "Type what to change below and send it. That starts the new version."
                        if regen
                        else "Type what was wrong below and send it. That rejects it."
                    ),
                    para(until),
                ]
                + notice,
                [cancel],
            )
        if face == "got":
            return (
                [
                    para(bold("✅ Got it")),
                    quote(str(view.get("said") or "")),
                    para(f"⏳ It waits behind {n} job{'s' * (n != 1)}; then the facts are checked again. You can keep "
                         "using the bot." if (n := int(view.get("behind") or 0)) else
                         "⏳ The facts are checked again. You can keep using the bot."),
                ],
                [[{**cancel[0], "callback_data": f"rvshow:{key}"}, HOME]],
            )
        current = self._caption(r)
        # QF-175: a copy button holds COPY_LIMIT characters, so it is offered only for a caption it holds whole; a
        # longer one is sent by itself, where one tap copies it.
        whole = bool(current) and review_card._units(current) <= COPY_LIMIT
        slides = slide_words.fields(r.payload)
        blocks = [
            para(bold("✏️ Edit the post text")),
            para(
                "Send the new caption as a message. It replaces the Reel caption on Instagram and "
                "Facebook. The facts are checked again before anything changes."
            ),
        ]
        if self.db.get_active_progress():   # rc103: said before it is typed (main.edit_copy refuses it then)
            blocks.append(para(bold("⏳ A video is being made. A new text can be checked only once that has ended.")))
        if _text_to_edit(r.posted, r.payload):
            blocks.append(para(SHORT_EDIT_NOTE.strip()))
        if slides:   # rc102
            blocks.append(
                para(
                    "The words on the carousel's slides can be changed too: start with the label, such as "
                    "“slide 4:”. The slides are then drawn again."
                )
            )
        if current:
            blocks += [
                para(bold(f"Now · {review_card._units(current)} characters")),
                *review_card.caption_parts(current),
            ]
        offer = (
            [[{"text": "Copy these words", "copy_text": {"text": current}}]]
            if whole
            else [[{"text": "📄 Send it to copy", "callback_data": f"rvf:{key}"}]]
            if current
            else []
        )
        if slides:
            offer = [*offer, [{"text": "🖼 Send the slides' words", "callback_data": f"rvf:{key}:slides"}]]
        return blocks + [para(until)] + notice, offer + [cancel]

    @staticmethod
    def _caption(r: review_card.Review) -> str:
        copy = r.posted.get("copy") or {}
        return _text_to_edit(r.posted, r.payload) or copy.get("reel.caption") or r.payload.get("caption") or ""

    def _reasons(self, view, r, notice, back):
        from .telegram_ui import HOME

        regen, key = view["face"] == "regen", r.key
        if regen:
            from .telegram_bot import typical_run_seconds

            typical = typical_run_seconds()
            takes = f" It takes about {max(1, round(typical / 60))} minutes." if typical else ""
            said = [
                para(bold("🔄 What should change?")),
                para(f"Pick one and a new version starts.{takes} You can stop it on the progress card."),
            ]
        else:
            said = [
                para(bold("❌ What was wrong?")),
                para(
                    "Pick one and it is rejected. Nothing is posted, and the topic is set aside (the queue's “Set "
                    "aside” list brings it back). Undo stands on the card."
                ),
            ]
        said.append(para("To add a note, type it first."))
        if note := self._kept_note(view):
            said.append(para(f"📝 Note kept: “{cut(note, NOTE_SHOWN)}”"))
        chips = [{"text": label, "callback_data": f"rvs:{key}:{code}"} for code, label in reason_labels().items()]
        rows = [chips[i : i + 2] for i in range(0, len(chips), 2)]
        if regen:
            rows.append([{"text": "Same again, no reason", "callback_data": f"rvn:{key}"}])
        return said + notice, rows + [[back, HOME]]

    # ---------------------------------------------------------- uploads
    def _handle_of(self, handle: str | None, digest: str | None) -> bool:
        """True when this Telegram file handle was returned for an upload of exactly these bytes."""
        from .telegram_state import get

        if not handle or not digest:
            return False
        try:
            return get(self.db, HANDLES, handle) == digest
        except ValueError:
            return False

    @staticmethod
    def _files(record: dict[str, Any]) -> list[dict[str, Any]]:
        """The pictures a review shows: covers, pictures of the video, drawn pictures and slides, the preview's
        pages."""
        return (
            (record.get("covers") or [])
            + (record.get("frames") or [])
            + (record.get("pictures") or [])
            + ((record.get("carousel") or {}).get("pages") or [])
        )

    def _missing(self, record: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
        """(whether its video, the pictures) Telegram does not have yet."""
        video = not (
            self._handle_of(record.get("video_id"), record.get("video_hash"))
            and (not record.get("cover") or self._handle_of(record.get("cover_id"), record.get("cover_hash")))
        )
        return video, [p for p in self._files(record) if not self._handle_of(p.get("id"), p.get("sha256"))]

    def _call(self, method: str, data: dict[str, Any], files: dict[str, tuple[Path, str]] | None = None) -> Any:
        from contextlib import ExitStack

        from .telegram_state import reviewed_upload

        with ExitStack() as stack, self.drawing():
            handles = {
                name: stack.enter_context(reviewed_upload(path, digest))
                for name, (path, digest) in (files or {}).items()
            }
            from .telegram_bot import _MASKER

            data = {k: _MASKER.mask(v) if k in ("caption", "rich_message") else v for k, v in data.items()}
            return self.bot._api(
                method,
                timeout=300 if files else 30,
                data={"chat_id": self.bot.chat_id, **data},
                **({"files": handles} if handles else {}),
            )

    def _learn(self, run_id: str, ids: dict[str, str], pairs: list[tuple[str, str]]) -> None:
        """What Telegram called the uploaded files: `ids` by their digest, into the review's record as it is now."""
        from .telegram_state import get_record, put

        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for handle, digest in pairs:
                put(self.db, HANDLES, handle, digest, conn=conn)
            record = get_record(self.db, STATE, run_id, conn=conn)
            if not record:
                return
            for item in self._files(record):
                item["id"] = ids.get(item.get("sha256") or "", item.get("id"))
            record["video_id"] = ids.get(record.get("video_hash") or "", record.get("video_id"))
            record["cover_id"] = ids.get("cover:" + str(record.get("cover_hash")), record.get("cover_id"))
            put(self.db, STATE, run_id, record, conn=conn)

    def _known_as_other(self, handle: str | None, digest: str) -> bool:
        """A handle Telegram returns that is on record for other bytes is not the file meant."""
        from .telegram_state import get

        try:
            known = get(self.db, HANDLES, handle) if handle else None
        except ValueError:
            known = None
        return known is not None and known != digest

    def _upload_pictures(self, run_id: str, wanted: list[dict[str, Any]], sent: list[int]) -> dict[str, str]:
        """Each picture once, in albums of at most ten; `sent` takes the messages to remove. One that cannot be sent is
        left without a number, and the card counts it. Returns Telegram's numbers by the pictures' digests."""
        found: dict[str, str] = {}
        todo = list(
            {p["sha256"]: p for p in wanted if p.get("sha256") and Path(str(p.get("path") or "")).is_file()}.values()
        )
        for start in range(0, len(todo), 10):
            batch = todo[start : start + 10]
            try:
                if len(batch) == 1:
                    results = [
                        self._call(
                            "sendPhoto",
                            {"disable_notification": "true"},
                            {"photo": (Path(batch[0]["path"]), batch[0]["sha256"])},
                        )
                    ]
                else:
                    results = self._call(
                        "sendMediaGroup",
                        {
                            "disable_notification": "true",
                            "media": json.dumps(
                                [{"type": "photo", "media": f"attach://p{n}"} for n in range(len(batch))]
                            ),
                        },
                        {f"p{n}": (Path(p["path"]), p["sha256"]) for n, p in enumerate(batch)},
                    )
            except Exception as e:  # noqa: BLE001 - said on the card; tried again when the review is opened next
                log.warning("Pictures of %s could not be sent: %s", run_id, e)
                continue
            results = [m for m in results if isinstance(m, dict)] if isinstance(results, list) else []
            sent += [m["message_id"] for m in results if type(m.get("message_id")) is int]
            if len(results) != len(batch):
                log.warning("Telegram did not take every picture of %s.", run_id)
                continue
            ids: dict[str, str] = {}
            pairs: list[tuple[str, str]] = []
            for item, message in zip(batch, results, strict=True):
                best = (message.get("photo") or [{}])[-1]
                if best.get("file_id") and not self._known_as_other(best["file_id"], item["sha256"]):
                    ids[item["sha256"]] = best["file_id"]
                    pairs += [(h, item["sha256"]) for h in (best["file_id"], best.get("file_unique_id")) if h]
            self._learn(run_id, ids, pairs)
            found |= ids
        return found

    def _send_video(self, run_id: str, caption: str = "", rows: list | None = None) -> int | None:
        """The review's video as a message, with its words and buttons: from Telegram's own number for it, else
        uploaded. None when it was not accepted, or when the files are no longer those of the review."""
        from .telegram_state import review_matches

        record = self.record(run_id) or {}
        if not review_matches(self.db, run_id, record.get("fingerprint"), record.get("files")):
            log.warning("The files of %s changed since its review was recorded: its video is not shown.", run_id)
            return None
        upload, _ = self._missing(record)
        data: dict[str, Any] = {
            "disable_notification": "true",
            "supports_streaming": "true",
            **(
                {
                    "caption": caption,
                    "parse_mode": "HTML",
                    "reply_markup": json.dumps({"inline_keyboard": rows or []}, ensure_ascii=False),
                }
                if caption
                else {}
            ),
            **{k: v for k, v in (record.get("width_height") or {}).items() if k in ("width", "height")},
        }
        files: dict[str, tuple[Path, str]] = {}
        if upload:
            files["video"] = (Path(record["video"]), record["video_hash"])
            if record.get("cover"):
                files["cover"] = (Path(record["cover"]), record["cover_hash"])
                data["cover"] = "attach://cover"
        else:
            data["video"] = record["video_id"]
            if record.get("cover_id"):
                data["cover"] = record["cover_id"]
        try:
            result = self._call("sendVideo", data, files)
        except Exception as e:  # noqa: BLE001 - said on the card, with a button to send it again
            log.warning("The video of %s could not be sent: %s", run_id, e)
            self._stray = "http 4" not in str(e).lower()  # not refused: it may be in the chat all the same
            return None
        mid = result.get("message_id") if isinstance(result, dict) else None
        if type(mid) is not int:
            return None
        video = result.get("video") or {}
        cover = (video.get("cover") or [{}])[-1]
        if any(self._known_as_other(video.get(k), record["video_hash"]) for k in ("file_id", "file_unique_id")):
            with self.drawing():
                self.bot.delete_message(mid)
            log.warning("Telegram returned another video than the one of %s.", run_id)
            return None
        if upload and video.get("file_id"):
            ids = {record["video_hash"]: video["file_id"]}
            pairs = [(h, record["video_hash"]) for h in (video["file_id"], video.get("file_unique_id")) if h]
            if cover.get("file_id") and record.get("cover_hash"):
                ids["cover:" + record["cover_hash"]] = cover["file_id"]
                pairs += [(h, record["cover_hash"]) for h in (cover["file_id"], cover.get("file_unique_id")) if h]
            self._learn(run_id, ids, pairs)
        return mid

    def prepare(self, run_id: str) -> None:
        """Everything the review shows is with Telegram afterwards, and nothing of it stays in the chat. Holds none of
        the review's locks: an upload can take a minute."""
        with self._uploads:
            record = self.record(run_id)
            if not has_delivery_manifest(record):
                return
            video, wanted = self._missing(record)
            sent: list[int] = []
            try:
                self._upload_pictures(run_id, wanted, sent)
                if video and (mid := self._send_video(run_id)):
                    self._keep_video(mid)
                    sent.append(mid)
            finally:
                if sent:
                    with self.drawing():
                        self.bot.delete_messages(sent)

    def _keep_video(self, mid: int) -> None:
        """On record to be deleted a while from now, whatever happens to this process or to this release."""
        self.bot.layout.keep_until(mid, self.clock() + VIDEO_KEPT_SECONDS)

    def upload_ahead(self, now: float) -> bool:
        """The renderer's round: the next waiting review's files go to Telegram, so opening it is quick. Never within
        QUIET_SECONDS of a tap or a word of the operator's, never while an Approve is on the screen."""
        active = float(getattr(self.bot, "_last_activity", 0) or 0)
        if self._uploading or self.approve_shown() or now - active < QUIET_SECONDS:
            return False
        for run_id in self.waiting():
            record = self.record(run_id) or {}
            if now - self._tried.get(run_id, 0.0) < UPLOAD_AGAIN_SECONDS or not has_delivery_manifest(record):
                continue
            if any(self._missing(record)):
                self._tried[run_id] = now
                self._uploading = True

                def work(run_id=run_id) -> None:
                    try:
                        self.prepare(run_id)
                    except Exception as e:  # noqa: BLE001 - opening it sends them again
                        log.warning("The files of %s were not sent ahead: %s", run_id, e)
                    finally:
                        self._uploading = False

                self._start(work)
                return True
        return False

    @staticmethod
    def _start(work) -> None:
        threading.Thread(target=work, name="review-upload", daemon=True).start()

    # ---------------------------------------------------------- delivery
    def deliver(
        self,
        run_id: str,
        video_path: Path,
        thumbnail_path: Path,
        payload: dict[str, Any],
        release: dict[str, Any] | None,
        *,
        revision: int,
        delivery,
    ) -> bool:
        """The review is on record, ready to be opened: what Approve posts, its files with their digests, and the gate's
        result. Nothing is sent, but an open card of it is drawn again. False when it no longer waits."""
        from .telegram_state import put

        run = self.db.get_run(run_id) or {}
        root = video_path.resolve().parent
        assets = delivery.assets
        video_hash = assets[video_path.name]
        cover_hash = assets[thumbnail_path.resolve().relative_to(root).as_posix()]
        try:
            sizer = getattr(self.bot, "approval_window", None)
            decider = getattr(self.bot, "approve_posting", None)
            mode = self.db.get_setting("run_mode:" + run_id)
            posting = decider(run_id) if callable(decider) else ("dry_run" if mode == "dry_run" else "now")
            posted = publishable.card_record(
                payload,
                self.db,
                run_dir=video_path.parent,
                window_seconds=sizer() if callable(sizer) else None,
                topic_id=run.get("topic_id") or "",
                posting=posting,
                # the media Approve posts decide the AI label (QF-65a)
                master=run.get("master_video_path") or None,
                cover=run.get("thumbnail_cover_path") or None,
                run_id=run_id,
            )  # QF-73: its own run never spaces it
        except Exception as e:  # noqa: BLE001 - shown on the card; with no copy recorded the envelope refuses to post
            log.warning("Could not work out what Approve posts for %s: %s", run_id, e)
            posted = {"error": f"{type(e).__name__}: {e}"}
        old = self.record(run_id) or {}
        known = {p.get("sha256"): p.get("id") for p in self._files(old) if p.get("sha256")}
        listed = {
            "pictures": pictures_of(payload, root),
            "covers": covers_of(payload, root, thumbnail_path),
            "frames": frames_of(root),
        }
        for picture in [p for items in listed.values() for p in items]:
            path = Path(picture["path"])
            relative = path.resolve().relative_to(root).as_posix() if path.resolve().is_relative_to(root) else None
            digest = assets.get(relative) or sha256_file(path)
            picture.update(sha256=digest, id=known.get(digest))
        same = video_hash == old.get("video_hash")
        record = {
            "revision": revision,
            "files": delivery.files,
            "assets": assets,
            "video": str(video_path),
            "video_hash": video_hash,
            "video_id": old.get("video_id") if same else None,
            "cover": str(thumbnail_path),
            "cover_hash": cover_hash,
            "cover_id": old.get("cover_id") if same and cover_hash == old.get("cover_hash") else None,
            **listed,
            "photos": video_photos(root),
            "fingerprint": delivery.fingerprint,
            "width_height": _dims(video_path),
        }
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            pending = conn.execute(
                "SELECT 1 FROM approvals WHERE run_id=? AND revision=? AND decision='pending'", (run_id, revision)
            ).fetchone()
            if not pending:
                return False
            publishable.save_record(self.db, run_id, posted, release=release, conn=conn)
            put(self.db, STATE, run_id, record, conn=conn)
            put(self.db, "review-assets", run_id, assets, conn=conn)
            from . import version_review

            version_review.delivered(conn, run_id, datetime.now(UTC).isoformat())
        self.db.set_setting(OLD_REDRAW, "draw")
        self._tried.pop(run_id, None)
        if self.view().get("run") == run_id:
            if self._may_draw():
                self.delivered_again(run_id)
            else:
                self.db.set_setting(REDRAW_KEY, run_id)
        self.bot.review_delivered(run_id)
        self._kick()
        return True

    @_serial
    def delivered_again(self, run_id: str) -> None:
        """The open review has other words or another video on record now."""
        if self.view().get("run") == run_id and self.message():
            self.draw({"run": run_id, "opened": self.clock()})

    @_serial
    def redraw_if_asked(self) -> bool:
        """What another process asked of the open review: to draw it again, or to put its Approve to sleep."""
        if self.db.get_setting(SLEEP_KEY):
            self.db.set_setting(SLEEP_KEY, "")
            self.sleep()
        run_id = self.db.get_setting(REDRAW_KEY)
        if not run_id:
            return False
        self.db.set_setting(REDRAW_KEY, "")
        self.delivered_again(run_id)
        return True

    # ---------------------------------------------------------- opening and leaving
    def open(self, run_id: str) -> bool:
        """Shows this review: the navigator with all it is made of, and its video with the decision. True when it is
        up."""
        if not self._may_draw():
            return False
        self.prepare(run_id)
        return self._open(run_id)

    @_serial
    def _open(self, run_id: str) -> bool:
        self._take_ring_down(run_id)
        view = {"run": run_id, "opened": self.clock()}
        if self.video_message():
            return self.draw(view)  # another review in the same two messages (Next): nothing moves
        return self._pair(view)

    def _take_ring_down(self, run_id: str) -> None:
        """The ring line that called for it goes first, so nothing moves once the card is up."""
        layout = self.bot.layout
        try:
            layout.ring_opened(f"rvshow:{self.db.run_key(run_id)}")
            with self.drawing():
                layout.tend_ring(layout.clock())
        except Exception as e:  # noqa: BLE001 - the renderer's round takes it down
            log.debug("The ring line was not taken down: %s", e)

    def _pair(self, view: dict[str, Any]) -> bool:
        """The card and its video as two new messages, the last of the chat; the navigator's old copy goes."""
        from .telegram_state import review_matches

        run_id = view["run"]
        old, before, record = self._navigator(), self.view(), self.record(run_id) or {}
        proven = review_matches(self.db, run_id, record.get("fingerprint"), record.get("files"))
        view.update(
            video=-1 if proven else None,
            video_hash=record.get("video_hash") if proven else None,
            seen=record.get("fingerprint") if proven else None,
            revision=record.get("revision"),
            number=self.number(),
            process=self._process(),
            resend=None if proven else True,
        )
        view["stands"] = self._stands(view) if self.decided(view) else None
        blocks, rows, caption, keys = self.page(view)
        card = self._send_card(blocks, rows)
        if not card:
            return False
        view["mid"], view["card"] = card, _digest(blocks, rows)
        if proven:
            self._stray = False
            view["video"] = self._send_video(run_id, caption, keys)
            if not view["video"] and self._stray:
                self.db.set_setting(STRAY, str(card))  # the round removes what arrived under the card (tick)
            if view["video"]:
                self._keep_video(view["video"])
            else:  # the card carries the verdict and the buttons itself, and says why there is no Approve
                view.update(seen=None, video_hash=None)
                blocks, rows, _, _ = self.page(view)
                view["card"] = _digest(blocks, rows)
                if self._edit(card, "editMessageText", self._card_data(blocks, rows)) != "shown":
                    with self.drawing():
                        self.bot.delete_message(card)
                    return False
        self._take_navigator(old, card, rows)
        self._ack(view)
        with self.drawing():
            for gone in dict.fromkeys(m for m in (old, before.get("video")) if m and m not in (card, view["video"])):
                if not self.bot.delete_message(int(gone)):
                    self.bot._strip_buttons(int(gone))
        view["shown_at"] = self.clock()
        self._save(view)
        return True

    @staticmethod
    def _card_data(blocks, rows) -> dict[str, Any]:
        return {
            "rich_message": json.dumps({"blocks": blocks, "skip_entity_detection": True}, ensure_ascii=False),
            "reply_markup": json.dumps({"inline_keyboard": rows}, ensure_ascii=False),
        }

    @staticmethod
    def _without_pictures(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        kept = review_card.simple(blocks, pictures=False)
        return kept[:-2] + [para("⚠️ The pictures could not be shown here.")] + kept[-2:]

    def _send_card(self, blocks, rows) -> int | None:
        """The card as a new message. Refused with its pictures, it is sent without them, and says so."""
        for attempt in (blocks, self._without_pictures(blocks)):
            data = {**self._card_data(attempt, rows), "disable_notification": "true"}
            if config.TELEGRAM_CARDS_V2 and "studio" in getattr(config, "TELEGRAM_TOPICS", {}):
                data["message_thread_id"] = config.TELEGRAM_TOPICS["studio"]
            try:
                result = self._call("sendRichMessage", data)
            except Exception as e:  # noqa: BLE001 - the navigator stays as it is
                log.warning("The review card was not sent: %s", e)
                if "HTTP 400" in str(e):
                    continue
                return None
            mid = result.get("message_id") if isinstance(result, dict) else None
            return mid if type(mid) is int else None
        return None

    def _take_navigator(self, old: int | None, new: int, rows) -> None:
        """The new card is the navigator: a tap on the old copy still finds it (as TelegramApprovalBot.come_down)."""
        from .layout_repost import ALIAS_LIMIT, ALIASES_KEY, aliases, chat_scope, seen

        self.db.set_setting("telegram_dashboard_id", str(new))
        self.db.set_setting("layout-dashboard-sent", json.dumps(self.clock()))
        if old:
            kept = list({**aliases(self.db), old: new}.items())[-ALIAS_LIMIT:]
            self.db.set_setting(ALIASES_KEY, json.dumps({str(k): v for k, v in kept}))
        self.bot.adopt_copies({"dashboard": new}, {"dashboard": old})
        self._screen(new, rows)
        with self.bot._panel_lock:  # a job that began on another page no longer draws its result here
            self.bot._panel_revisions[new] = self.bot._panel_revisions.get(new, 0) + 1
        seen(self.db, new, chat_scope(self.bot))

    def _screen(self, mid: int, rows) -> None:
        """What the navigator shows, for those who draw it: never Home, so no redraw of Home lands on it."""
        self.bot.__dict__.setdefault("_content", {})[mid] = ("🎬 A review is open", rows)
        with self.bot._panel_lock:
            self.bot._panel_screen[mid] = "rvshow:"
            self.bot._panel_trail[mid] = ["cdash:"]
            self.bot._panel_note.pop(mid, None)

    def _ack(self, view: dict[str, Any], *, moved: bool = True) -> None:
        """Telegram shows this page: it may decide, when its video was shown with the files on record. `moved`: it was
        drawn just now (Approve's wait begins); not when an edit was refused and the page is as it was."""
        from .telegram_state import get, put

        run_id, mid, record = view["run"], self._board_of(view), self.record(view["run"]) or {}
        view["drawing"] = None
        if moved:
            view["shown_at"] = self.clock()
            self._refused = (0.0, 0.0)
        proven = bool(
            view.get("seen")
            and view["seen"] == record.get("fingerprint")
            and view.get("revision") is not None
            and view["revision"] == record.get("revision")
        )
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._unbind(view, conn)
            if proven:
                key = f"{run_id}:{mid}"
                if (
                    get(self.db, "review-card", key, conn=conn) != record["fingerprint"]
                    or get(self.db, "review-files", key, conn=conn) != record["files"]
                ):
                    put(self.db, "review-card", key, record["fingerprint"], files=record["files"], conn=conn)
                self.db.bind_review_message(run_id, view["revision"], mid, conn=conn)
            for shown in dict.fromkeys((mid, view["mid"])):
                put(self.db, "message-run", f"{self.bot.chat_id}:{shown}", run_id, conn=conn)
            self._save(view, conn=conn)
        self._sync_input(view)

    @staticmethod
    def _unbind(view: dict[str, Any], conn) -> None:
        """No review is decided on these messages until one is acknowledged on them."""
        conn.execute(
            "UPDATE approvals SET telegram_message_id=NULL WHERE telegram_message_id IN (?,?) AND decision='pending'",
            (view.get("mid"), view.get("video")),
        )

    def left(self, mid: Any) -> bool:
        """The navigator shows something else now (called where the bot's draws leave for Telegram, holding that
        message's lock): the review is closed in one step, and its video goes. Takes no lock."""
        view = self.view()
        if not view or view.get("mid") != mid:
            return False
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            gone = conn.execute(
                "DELETE FROM settings WHERE key=? AND json_extract(value,'$.mid')=?", (OPEN, mid)
            ).rowcount
            self._unbind(view, conn)
        if not gone:
            return False
        self._disarm()
        self._drop_edit_text()
        if view.get("video"):
            self.bot._delete_soon(int(view["video"]))
        return True

    @_serial
    def rest(self) -> bool:
        """Nobody looks at the open review any more (15 minutes, a restart, the re-post of the cards). Its video goes. A
        card whose Undo runs stays: True. Any other may become Home: False."""
        view = self.view()
        if not self.message():
            if view:
                self.left(view.get("mid"))
            return False
        stays = self._undo_runs(view)
        if view.get("video"):
            video = int(view["video"])
            with self.db._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")
                self._unbind(view, conn)
                self._save(
                    {**view, "video": None, "seen": None, "video_hash": None, "face": None, "input": None}, conn=conn
                )
            self._disarm()
            if stays and not self.draw():  # its Undo is on the card before the video goes; else both stay as they are
                self._save(view)
                return True
            with self.drawing():
                self.bot.delete_message(video)
        return stays

    def close(self) -> None:
        """The operator asked for the cards anew, or they are posted again: the review is left, and the navigator is
        Home."""
        mid = self.message()
        if mid and self.left(mid):
            self.bot.__dict__.setdefault("_content", {}).pop(mid, None)
            with self.bot._panel_lock:
                self.bot._panel_screen[mid] = "cdash:"

    def holds(self) -> bool:
        """Whether the navigator keeps the review when something other than the operator wants to draw it."""
        view = self.view()
        return bool(self.message() and (view.get("process") == self._process() or self._undo_runs(view)))

    def copy_card(self) -> int | None:
        """The open card sent again as it is (the daily re-post of the cards), without its video; the caller makes the
        copy the navigator, then tells moved()."""
        blocks, rows, _, _ = self.page(self.view())
        mid = self._send_card(blocks, rows)
        if mid:
            self.bot.__dict__.setdefault("_copied", {})["dashboard"] = ("🎬 A review is open", rows)
        return mid

    def moved(self, old: int, new: int) -> None:
        """The navigator is another message now, with the same card on it."""
        view = self.view()
        if view.get("mid") == old:
            self._save({**view, "mid": new, "shown_at": self.clock()})

    @_serial
    def redraw(self, run_id: str) -> None:
        """This run's open card, drawn again: something about it was changed elsewhere."""
        if self.view().get("run") == run_id:
            self.draw()

    @_serial
    def start_up(self) -> None:
        """The renderer's start: the review message of an earlier release goes, and a review that was open when the bot
        stopped is left (rest): what an earlier process put on the screen decides nothing."""
        self._retire_old_message()
        view = self.view()
        if not view or view.get("process") == self._process():
            return
        if view.get("face") == "got":
            self._say_edit_cut_off(view)
        if self.rest():
            view = {**self.view(), "process": self._process(), "face": None, "input": None}
            self._save(view)
            self.draw(view)
        elif self.message():
            self._later(self.bot.show_dashboard)

    def _retire_old_message(self) -> None:
        """The review message of rc89 to rc92 leaves the chat; its reviews wait as before."""
        card = self.db.get_telegram_card(OLD_SLOT)
        if not card:
            return
        mid = card.get("message_id")
        note = (card.get("payload") or {}).get("note") or {}
        if note.get("text") and note.get("run"):  # typed at its reason step, not used yet
            self.db.set_setting(NOTE + note["run"], json.dumps(note))
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM telegram_cards WHERE card_id=?", (OLD_SLOT,))
            conn.execute("DELETE FROM telegram_transport WHERE namespace='review-edit-journal'")
            conn.execute(
                "UPDATE approvals SET telegram_message_id=NULL WHERE telegram_message_id=? AND decision='pending'",
                (mid,),
            )
        self._disarm()
        if (card.get("payload") or {}).get("face") == "got":
            self._say_edit_cut_off(card["payload"])
        if self.waiting():
            self.db.set_setting(OLD_REDRAW, "draw")
        if mid and not self.bot.delete_message(int(mid)):
            self.bot._strip_buttons(int(mid))

    def _say_edit_cut_off(self, view: dict[str, Any]) -> None:
        """The bot stopped while the facts of an edit were checked: said on the pinned card, never "checking" for
        good."""
        from . import notifications as notes

        run_id = view["run"]
        saved = (self.db.get_approval(run_id) or {}).get("revision") != view.get("revision")
        typed = _e(cut(view.get("typed") or view.get("said") or "", 1500))
        notes.say(
            self.bot.notify,
            "⌛ <b>"
            + ("Your edit was saved" if saved else "Not done: send it again")
            + f"</b> · {_e(self.db.run_name(run_id))}\n\n"
            + (
                "The bot stopped before the review was made again. Open the review, then tap Open it again."
                if saved
                else f"The bot stopped while it checked this text, so nothing was changed:\n<i>{typed}</i>"
            ),
            group="info",
            key="typed-while-off",
        )

    # ---------------------------------------------------------- drawing in place
    def draw(self, view: dict[str, Any] | None = None) -> bool:
        """The open review's page, drawn in its two messages. False: Telegram did not take it, and the card shows what
        it showed. Nothing on the screen decides anything while an edit is on its way."""
        previous, mid = self.view(), self.message()
        if not mid:
            return False
        if not self._may_draw():
            self.db.set_setting(REDRAW_KEY, str(previous.get("run") or ""))
            return False
        view = dict(previous if view is None else view)
        run_id = view["run"]
        record = self.record(run_id) or {}
        for kept in ("mid", "video", "video_hash", "seen", "process"):
            view[kept] = previous.get(kept)
        view.update(revision=record.get("revision"), number=self.number())
        view["stands"] = self._stands(view) if self.decided(view) else None
        with self.bot._message_lock(mid):
            if self.view().get("mid") != mid:
                return False  # another page was drawn meanwhile
            changes = _control_revision(previous) != _control_revision(view) or previous.get("run") != run_id
            if changes:
                self._suspend(previous)
            other = (
                record.get("video_hash") != view.get("video_hash")
                or view.get("seen") != record.get("fingerprint")
                or previous.get("run") != run_id
            ) and not self.decided(view)
            if previous.get("drawing") or (other and (not view.get("video") or not self._proves(view, record))):
                if previous.get("drawing"):  # an edit that was cut off: nobody knows which video the message shows
                    self._save({**self.view(), "drawing": self.clock()})  # if this fails too, the next try waits
                return self._pair(view)
            blocks, rows, caption, keys = self.page(view)
            now, outcome = _digest(blocks, rows), "shown"
            if now != previous.get("card") or not view.get("video"):  # the card changes only with what it is made of
                outcome = self._edit(
                    mid,
                    "editMessageText",
                    self._card_data(blocks, rows),
                    self._card_data(self._without_pictures(blocks), rows),
                )
                view["card"] = now
            apart = False
            if outcome == "shown" and view.get("video"):
                outcome = self._edit(view["video"], *self._video_data(previous, view, record, caption, keys))
                if outcome != "shown" and now != previous.get("card"):
                    previous["card"] = None  # the card is ahead of the video: drawn again next
                    # and when it says something else than the buttons below it, they must not stay together
                    apart = changes or bool(view.get("approve")) != bool(previous.get("approve"))
            if outcome == "shown":
                self._screen(mid, rows)
                self._ack(view)
                return True
            if apart or outcome in ("gone", "unknown"):
                # The two do not show one review, or nobody knows what they show: two new messages take their place, and
                # until they are there nothing in the chat decides anything
                self._part(view)
                return self._pair(view)
            if changes or previous.get("card") is None:  # refused: it still shows what it showed
                self._ack(previous, moved=False)
            return False

    def _part(self, view: dict[str, Any]) -> None:
        """The card and the video under it may show two different things: no message is bound to a review any more, the
        buttons under the video go when Telegram lets them, and the round tries until both show the same (_follow)."""
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._unbind(view, conn)
            self._save(
                {**view, "drawing": self.clock(), "approve": False, "seen": None, "video_hash": None, "card": None},
                conn=conn,
            )
        if view.get("video"):
            again = [[{"text": "🎬 Open the review", "callback_data": f"rvshow:{self.db.run_key(view['run'])}"}]]
            markup = json.dumps({"inline_keyboard": again}, ensure_ascii=False)
            self._edit(int(view["video"]), "editMessageReplyMarkup", {"reply_markup": markup})

    def _proves(self, view: dict[str, Any], record: dict[str, Any]) -> bool:
        """The video of this record can be shown in the same message, from Telegram's own number for it, and its files
        are those on record."""
        from .telegram_state import review_matches

        if self._missing(record)[0] or not review_matches(
            self.db, view["run"], record.get("fingerprint"), record.get("files")
        ):
            return False
        view.update(video_hash=record["video_hash"], seen=record["fingerprint"])
        return True

    def _video_data(
        self, previous: dict[str, Any], view: dict[str, Any], record: dict[str, Any], caption: str, keys: list
    ) -> tuple[str, dict[str, Any]]:
        """The edit of the message with the video: another video with its words and buttons in one, or only those."""
        markup = json.dumps({"inline_keyboard": keys}, ensure_ascii=False)
        if previous.get("video_hash") == view.get("video_hash"):
            return "editMessageCaption", {"caption": caption, "parse_mode": "HTML", "reply_markup": markup}
        media = {
            "type": "video",
            "media": record["video_id"],
            "supports_streaming": True,
            "caption": caption,
            "parse_mode": "HTML",
            **(record.get("width_height") or {}),
            **({"cover": record["cover_id"]} if record.get("cover_id") else {}),
        }
        return "editMessageMedia", {"media": json.dumps(media, ensure_ascii=False), "reply_markup": markup}

    def _suspend(self, view: dict[str, Any]) -> None:
        """Before an edit that changes what the buttons mean: the review is bound to no message until Telegram answers,
        so a crash or a lost answer leaves no saved button able to decide."""
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._save({**self.view(), "drawing": self.clock()}, conn=conn)
            self._unbind(view, conn)

    def _edit(self, mid: int, method: str, data: dict[str, Any], plainer: dict[str, Any] | None = None) -> str:
        """ "shown", "refused" (definitely not), "unknown" (it may have been taken), or "gone". `plainer`: what is
        tried when Telegram refuses the content itself."""
        from .telegram_bot import TelegramEditUncertain, TelegramRateLimited

        waited = False
        while True:
            try:
                result = self._call(method, {"message_id": mid, **data})
                known = isinstance(result, dict) and (
                    result.get("message_id") == mid or result.get("message_not_modified")
                )
                return "shown" if known else "unknown"
            except TelegramRateLimited as e:
                if waited or e.retry_after > 5:
                    self._refused = (self.clock(), max(REFUSED_SECONDS, e.retry_after))
                    log.warning("Telegram asks to wait %.0f s before the review is drawn.", e.retry_after)
                    return "refused"
                waited = True
                time.sleep(e.retry_after)
            except TelegramEditUncertain:
                return "unknown"
            except Exception as e:  # noqa: BLE001 - classified by Telegram's own words
                said = str(e).lower()
                if wait := re.search(r"retry after (\d+)", said):  # the video's message: _api gave up waiting
                    self._refused = (self.clock(), max(REFUSED_SECONDS, float(wait[1])))
                if "to edit not found" in said or "message_id_invalid" in said or "can't be edited" in said:
                    return "gone"
                log.warning("The review was not drawn: %s", e)
                if "http 400" not in said or not plainer:
                    return "refused"
                data, plainer = plainer, None

    # ---------------------------------------------------------- when Approve counts
    def number(self) -> str:
        return str(self.db.get_setting(APPROVE_NUMBER) or "0")

    @_serial
    def renumber(self) -> None:
        """The number changed (TelegramApprovalBot._heard_from_telegram): the Approve on the screen is drawn again
        with the one that counts now."""
        view = self.view()
        if self.approve_shown(view) and view.get("number") != self.number():
            self.draw(view)

    def sleep(self) -> bool:
        """The bot is about to send something: a live Approve becomes "Show Approve again" first, so the message cannot
        move it under the finger. Safe for a thread that holds the layout's lock."""
        if self.is_drawing() or not self.approve_shown():
            return False
        if not self._may_draw():  # another process draws: asked, and given a moment
            self.db.set_setting(SLEEP_KEY, "1")
            end = time.monotonic() + 3.0
            while self.approve_shown() and time.monotonic() < end:
                time.sleep(0.1)
            return not self.approve_shown()
        with self._lock:
            view = self.view()
            return bool(self.approve_shown(view) and self.draw({**view, "asleep": True, "notice": None}))

    def _still(self, view: dict[str, Any], received: float) -> float:
        """How long the card had stood still when a tap arrived, in seconds: since its last acknowledged drawing and
        since a process of the bot last moved the chat (TelegramApprovalBot._chat_moved). Below 0: it changed after. A
        time still to come was written before the computer's clock was set back: it says nothing."""
        moved = (
            float(view.get("shown_at") or 0),
            float(getattr(self.bot, "_chat_moved_at", 0.0)),
            float(self.db.get_setting(CHAT_MOVED) or 0),
        )
        return received - max((at for at in moved if at <= self.clock()), default=0.0)

    def _approve(
        self,
        view: dict[str, Any],
        mid: Any,
        run_id: str | None,
        number: str,
        stamp: str | None,
        by: str,
        received: float,
    ) -> tuple[str, str | None]:
        """A tap on Approve: (the toast, "approved" when it decided). One tap decides, with no question; it is held
        back only when it cannot be told from a tap that was meant for something else."""
        if not run_id:
            return "That review is not known. Nothing was approved.", None
        name = self.db.run_name(run_id)
        # a second tap, another device, a late tap
        if (self.db.get_approval(run_id) or {}).get("decision") == "approved":
            return f"Already approved: {name}. Nothing changed.", None
        if run_id not in self.waiting():
            return f"{name} no longer waits for you. Nothing was approved.", None
        if (
            not self.board()
            or mid != self.board()
            or run_id != view.get("run")
            or not stamp
            or stamp != _control_revision(view)
        ):
            return CHANGED_REVIEW, None
        # its last drawing was cut off: what the screen shows is not known until it is drawn again
        if view.get("drawing"):
            self.draw(view)
            return NOT_YET_MOVED, None
        if view.get("asleep"):
            return NOT_YET_MOVED.replace("Tap Approve again", "Tap Show Approve again"), None
        set_back = float(view.get("shown_at") or 0) > self.clock()  # the clock was: the wait is begun anew
        why = (
            NOT_YET_AWAY
            if number != self.number()
            else NOT_YET_MOVED
            if set_back or self._still(view, received) < APPROVE_STILL_SECONDS
            else ""
        )
        if why:
            # Said on the card too; not drawn again when it says so already with the number that counts: a quick second
            # tap would start the wait again each time
            if view.get("notice") != why or view.get("number") != self.number() or set_back:
                if not self.draw({**view, "notice": why}) and why == NOT_YET_AWAY and self.message():
                    # Its Approve keeps the old number while Telegram refuses the edit, so no tap on it can count: two
                    # new messages take its place
                    self._pair({"run": run_id, "opened": self.clock(), "notice": why})
            return why, None
        effect = self.review(run_id).effect  # what the card said beside this Approve
        if not self._decide({**view, "effect": effect}, int(mid), "approved", by):
            return self._refused_decision(view), None
        until, drawn = self.undo_until(run_id), False
        try:  # decided: whatever fails from here on, the answer says so
            self._after_decision(run_id, "approved")
            drawn = self.draw(self.view())  # as _decide saved it
        except Exception as e:  # noqa: BLE001 - the renderer's round draws it again (tick)
            log.warning("The approved card of %s could not be drawn: %s", run_id, e)
        return (
            f"Approved: {name}."
            + self._goes_out(run_id)
            + (f" {effect}" if effect else "")
            + (f" Undo until {self._undo_ends(until)}." if until else "")
            + ("" if drawn else " The card is not redrawn yet; Undo is also in the notifications.")
        ), "approved"

    def _goes_out(self, run_id: str) -> str:
        """" Goes out Fri 25 Dec 18:00 ABT.": the slot this approval took, for its answer."""
        slot = review_card.moment(publishable.shown_record(self.db, run_id).get("slot"))
        return f" Goes out {slot}." if slot else ""

    def _undo_decided(
        self, view: dict[str, Any], run_id: str | None, stamp: str | None, received: float, command_handler
    ) -> Any:
        """Undo on the decided card, with _undo_item's rules. It counts whatever its number is (it is the safe
        direction), but not as the second half of a double tap."""
        approval = (self.db.get_approval(run_id) or {}) if run_id else {}
        if approval.get("decision") not in ("approved", "rejected") or stamp != f"{approval.get('revision') or 0:x}":
            name = self.db.run_name(run_id) if run_id else "That review"
            return f"{name} is not decided any more, so there was nothing to undo."
        if view.get("run") == run_id and self._still(view, received) < OTHER_STILL_SECONDS:
            return JUST_MOVED
        return self._undo_item(run_id, command_handler)

    # ---------------------------------------------------------- typed words
    def _arm(self, view: dict[str, Any], user: str, seconds: float) -> None:
        view["input"] = {"run": view["run"], "face": view["face"], "prompt": view.get("prompt"), "user": user}
        view["input_until"] = self.clock() + seconds
        waiting = self.bot._awaiting
        if waiting and waiting[0] != INPUT and float(waiting[1]) > self.clock():  # said on the page that takes over
            from .own_time import waits_for

            view["notice"] = f"{waits_for(waiting[0])} is no longer waiting for your text: this page asks for it now."

    def _sync_input(self, view: dict[str, Any]) -> None:
        """Only a page on the screen that asks for words takes the next message."""
        prompt = self._input_prompt(view)
        if not prompt:
            self._disarm()
            return
        self.bot._awaiting = (INPUT, view["input_until"])

    def _input_prompt(self, view: dict[str, Any], user: str | None = None) -> dict[str, Any] | None:
        prompt = view.get("input")
        if (
            isinstance(prompt, dict)
            and prompt.get("user")
            and (user is None or prompt["user"] == user)
            and self.clock() < float(view.get("input_until") or 0)
            and all(prompt.get(k) == view.get(k) for k in ("run", "face", "prompt"))
        ):
            return prompt
        return None

    def _disarm(self) -> None:
        waiting = self.bot._awaiting
        if waiting and waiting[0] == INPUT:
            self.bot._awaiting = None

    def waiting_input(self, user: str | None = None) -> dict[str, Any] | None:
        waiting = self.bot._awaiting
        if waiting and waiting[0] == INPUT and float(waiting[1]) > self.clock() and self.message():
            return self._input_prompt(self.view(), user)
        return None

    def armed(self, user: str | None = None) -> bool:
        return self.waiting_input(user) is not None

    @_serial
    def say(self, words: str) -> None:
        """A line right above the buttons of the page in view."""
        view = self.view()
        if self.message():
            view["notice"] = words
            self.draw(view)

    def typed_photo(self) -> None:
        self.say("That was a photo; type the text instead.")

    @staticmethod
    def _words(text: str) -> str:
        """What was typed for the caption, without the lines the bot put over it: the whole message of Full caption
        copied instead of its text brought "LIVE BOT · …" and its heading into the caption (rc92)."""
        from .bot_identity import without_first_line
        from .notifications import plain

        for heading in plain(f"{CAPTION_HEAD}\n{SLIDES_HEAD}").split("\n"):
            text = without_first_line(text).lstrip()
            if text.startswith(heading):
                text = text[len(heading) :].lstrip()
        return text

    @_serial
    def typed(self, text: str, command_handler, prompt: dict[str, Any], reply: dict[str, Any] | None = None) -> bool:
        """The operator's text answers the page that asks. Returns True when it was taken."""
        view = self.view()
        if prompt != self.waiting_input(prompt["user"]):
            return False
        purpose, run_id, revision = prompt["face"], prompt["run"], view.get("revision")
        if purpose == "edit":
            text = self._words(text)
        message_id = self.board()
        if reply:
            sent = self.db.get_setting(FULL_CAPTION_KEY)
            other = self.bot._run_named(reply.get("caption")) not in (None, str(self.db.run_key(run_id)))
            if other or reply.get("message_id") not in {
                message_id,
                view.get("mid"),
                int(sent) if sent and sent.isdigit() else None,
            }:
                if not other and not reply.get("rich_message") and not reply.get("video"):
                    return False  # an answer to something else of the bot's
                self.bot.keep_words()  # rc92: words this review does not take stay in the chat
                self.say("That reply was for an earlier review. Send your text on the page that asks now.")
                return True
        approval = self.db.get_approval(run_id) or {}
        self._disarm()
        expected = view.get("decision") if purpose == "noted" else "pending"
        if (
            not message_id
            or approval.get("revision") != revision
            or approval.get("decision") != expected
            or (purpose != "noted" and approval.get("telegram_message_id") != message_id)
        ):
            self.bot.keep_words()
            view.update(face=None, input=None, notice=CHANGED_REVIEW)
            self.draw(view)
            return True
        from .improve import record_reason

        if purpose == "edit":
            mid = self.bot.keep_words()  # it leaves once the check has passed; a refused text is not typed again
            if command_handler is None:  # nothing here can apply it: said, never consumed in silence
                view.update(
                    face=None, input=None, notice="Edit text works while the bot is running; your text was not applied."
                )
                self.draw(view)
                return True
            view.update(face="got", said=cut(text, 300), typed=text, input=None, notice=None)
            self.draw(view)
            self._drop_edit_text()

            def check() -> None:  # the fact check of the new text can take a while: not under the locks
                answer = self._edited(command_handler, f"{self.db.run_key(run_id)}@{revision} {text}")
                if str(answer or "").startswith("✅"):
                    self.bot.drop_words(mid)
                self._edit_result(run_id, revision, answer)

            self._later(lambda: self._edit_beside(run_id, revision, check))
            return True
        if purpose == "words":
            decision = view.get("decision") or "rejected"
            if self._no_more_versions(view, run_id, decision):
                self.bot.keep_words()
                return True
            if not self._decide(view, message_id, decision, f"telegram:{prompt['user']}"):
                self.bot.keep_words()
                view.update(face=None, input=None, notice="This review is no longer waiting for a decision.")
                self.draw(view)
                return True
            from .photo_directions import capture
            topic = (self.db.get_run(run_id) or {}).get("topic_id") or ""
            choices = capture(topic, text) if decision == "regenerate" else ""
            record_reason(self.db, run_id, "other", decision, text, choices=choices)
            self._after_decision(run_id, decision, "other")
            self.draw({**self.view(), "face": None, "input": None, "notice": None})
            return True
        feedback = json.loads(self.db.get_setting(f"decision_reason:{run_id}") or "{}")  # "noted"
        record_reason(
            self.db,
            run_id,
            feedback.get("reason") or view.get("reason") or "other",
            feedback.get("decision") or view.get("decision") or "",
            "\n".join(t for t in (feedback.get("text") if view.get("kept") else "", text) if t),
        )
        self.draw({**view, "face": None, "input": None, "notice": None, "kept": None})
        return True

    @staticmethod
    def _edited(command_handler, args: str) -> str:
        """The edit's answer. Whatever stops it is an answer too, so the page gets its buttons back (rc90 F2)."""
        from .operator_jobs import JobCancelled, refusal_of

        try:
            reply = command_handler("edittext", args)
        except JobCancelled:  # Cancel job: _edit_beside says it
            raise
        except Exception as e:  # noqa: BLE001 - said in plain words; the details are the log's
            log.exception("An edit from the review did not finish")
            why = refusal_of(e)
            return f"❌ Not changed: {_e(why)}" if why else EDIT_FAILED
        return str((reply[0] if isinstance(reply, tuple) else reply) or "")

    def _edit_beside(self, run_id: str, revision: int, check) -> None:
        """An edit is checked for up to about a minute: it runs as an operator job, so every other tap is answered
        meanwhile. One at a time for a review; a second is refused in words."""
        key = self.db.run_key(run_id)
        answered = []

        def work() -> None:
            check()
            answered.append(True)

        def complete(job, _result):
            if not answered:  # cancelled in Jobs, or stopped
                self._edit_result(
                    run_id,
                    revision,
                    "❌ Not changed: the edit was cancelled." if job.get("state") == "cancelled" else EDIT_FAILED,
                )
            return True

        try:
            self.bot.jobs.submit(self.bot._background(), "Editing text", work, complete, resource=f"edittext:{key}",
                                 waiting=lambda job, behind: self._edit_waits(run_id, behind))
        except ValueError as e:
            log.info("The edit of %s was not started: %s", run_id, e)
            busy = any(job.get("resource") == f"edittext:{key}" for job, _event in list(self.bot.jobs.active.values()))
            self._edit_result(
                run_id,
                revision,
                EDIT_BUSY
                if busy
                else "❌ Not changed: too many jobs are waiting. Send it again when one has finished.",
            )

    @_serial
    def _edit_waits(self, run_id: str, behind: int) -> None:
        """rc103: a new text that waits for a worker says so."""
        view = self.view()
        if self.message() and view.get("run") == run_id and view.get("face") == "got":
            self.draw({**view, "behind": behind})

    @_serial
    def _edit_result(self, run_id: str, revision: int, reply: str) -> None:
        """After Edit text: a text that passed is on the card already (deliver drew it); one that did not says why right
        above the buttons, with the refused sentence and the reason; all of them stand under Posts. The operator may
        have gone on meanwhile, or closed the review: said there too, never lost."""
        from .edit_refusal import card_notice
        from .notifications import plain

        view, said = self.view(), card_notice(plain(reply or ""))
        if self.message() and view.get("run") == run_id and view.get("face") == "got":
            view.update(face=None, typed=None, notice=said or None)
            self.draw(view)
        elif reply and not reply.startswith("✅"):
            words = f"Run #{self.db.run_key(run_id)}: " + said
            if self.message():
                self.say(words)
            else:
                from . import notifications as notes

                self._later(
                    lambda: notes.say(
                        self.bot.notify,
                        f"⌛ <b>Not done: send it again</b>\n\n{_e(words)}",
                        group="info",
                        key="typed-while-off",
                    )
                )

    def _send_full_caption(self, view: dict[str, Any], run_id: str, slides: bool = False) -> str:
        """The current caption, or the words of the slides with their labels (rc102), sent whole, once a prompt, as a
        message of its own (a code block: one tap copies it all) that leaves when the prompt does; a second tap says
        where it is."""
        if view.get("face") != "edit" or not self.waiting_input():
            return "The text prompt has closed. Tap Edit text again."
        this = f"{view.get('prompt')}{':slides' * slides}"
        if view.get("full_sent") == this:
            return "It is already below this card."
        review = self.review(run_id)
        current = (
            "\n".join(f"{label}: {text}" for label, text in slide_words.fields(review.payload))
            if slides
            else self._caption(review)
        )
        if not current:
            return "There is no caption to copy."
        self._drop_edit_text()
        until = float(view.get("input_until") or self.clock() + INPUT_SECONDS)
        bot = self.bot

        def send() -> None:  # outside the locks: the layout keeps it until the prompt closes
            try:
                result = bot._api(
                    "sendMessage",
                    data={
                        "chat_id": bot.chat_id,
                        "text": f"{SLIDES_HEAD if slides else CAPTION_HEAD}\n<pre>{_e(current)}</pre>",
                        "parse_mode": "HTML",
                        "disable_web_page_preview": "true",
                        "disable_notification": "true",
                    },
                )
            except Exception as e:  # noqa: BLE001 - the tap was answered; the prompt still waits
                log.warning("Could not send the text to edit: %s", e)
                return
            mid = result.get("message_id") if isinstance(result, dict) else None
            if mid:
                bot.layout.keep_until(int(mid), until)
                self.db.set_setting(FULL_CAPTION_KEY, str(int(mid)))  # Cancel or the saved text takes it away

        view["full_sent"] = this
        self._save(view)
        self._later(send)
        return f"The {'words of the slides are' if slides else 'full caption is'} below this card. Copy, edit and send."

    def _drop_edit_text(self) -> None:
        """The message Full caption sent leaves with the prompt it served."""
        mid = self.db.get_setting(FULL_CAPTION_KEY)
        if mid and mid.isdigit():
            self.db.set_setting(FULL_CAPTION_KEY, "")
            self.bot._delete_soon(int(mid))

    # ---------------------------------------------------------- a note typed at a reason page
    def _note_record(self, view: dict[str, Any]) -> dict[str, Any]:
        """Keep a note and its picture choices together for the revision in view."""
        try:
            note = json.loads(self.db.get_setting(NOTE + str(view.get("run"))) or "{}")
        except ValueError:
            return {}
        if (isinstance(note, dict) and note.get("revision") == view.get("revision")
                and note.get("run") == view.get("run")):
            return note
        return {}

    def _kept_note(self, view: dict[str, Any]) -> str:
        return str(self._note_record(view).get("text") or "")

    def _drop_note(self, run_id: str) -> None:
        self.db.set_setting(NOTE + run_id, "")

    @_serial
    def reason_note(self, text: str, reply: dict[str, Any] | None = None) -> bool:
        """Plain text (or a reply to this card) while a reason page is open is that decision's note: kept, shown, and
        saved with the reason picked. Returns True when it was taken. Typing gives the page its five minutes again; a
        second message is added to the first."""
        view, message_id = self.view(), self.message()
        if (
            not message_id
            or view.get("face") not in ("reject", "regen")
            or view.get("revision") is None
            or self.clock() >= float(view.get("face_until") or 0)
        ):
            return False
        if reply is not None and self.bot._current_panel(reply.get("message_id")) not in (
            message_id,
            view.get("video"),
        ):
            return False
        from .photo_directions import FIELD, extend
        kept = self._note_record(view)
        message = "\n".join(t for t in (str(kept.get("text") or ""), text.strip()) if t)
        record = {"run": view["run"], "revision": view["revision"], "text": message}
        if view.get("face") == "regen":
            topic = (self.db.get_run(view["run"]) or {}).get("topic_id") or ""
            if choices := extend(topic, message, kept):
                record[FIELD] = choices
        self.db.set_setting(NOTE + view["run"], json.dumps(record))
        view["face_until"] = self.clock() + REASON_SECONDS
        self.draw(view)
        return True

    def _no_more_versions(self, view: dict[str, Any], run_id: str, wanted: str = "regenerate") -> str | None:
        """A new version of a video that has had every one it may have, or whose topic has too few pictures to be made
        at all, is refused before anything is decided: the card says so, the review stays open and nothing is queued.
        Returns the toast, or None when one can be made."""
        from .control import NO_MORE_VERSIONS, new_version_short, regeneration_limit_reached

        if wanted != "regenerate":
            return None
        limit = regeneration_limit_reached(self.db, run_id)
        short = "" if limit else new_version_short(self.db, run_id)
        if not limit and not short:
            return None
        self._disarm()
        view.update(
            face="limit",
            short=short,
            prompt=secrets.token_urlsafe(6),
            face_until=self.clock() + REASON_SECONDS,
            input=None,
            notice=None,
            opened=self.clock(),
        )
        self.draw(view)
        return NO_MORE_VERSIONS if limit else "A new version cannot be made now. Nothing was changed."

    def _timed_out(self, view: dict[str, Any], action: str, run_id: str | None, message_id, stamp) -> str | None:
        """The button ("Reject" / "New version") that opens again the reason page this tap answers, when the tap is late
        for that page and for no other cause. None for anything else (a changed review says so itself)."""
        if (
            action not in {"rvs", "rvn", "rvk"}
            or not stamp
            or message_id != self.board()
            or run_id != view.get("run")
            or stamp.count(".") != 2
        ):
            return None
        late = (
            self.clock() >= float(view.get("face_until") or 0)
            if stamp == _control_revision(view)
            else not view.get("face") and stamp == view.get("timed_out")
        )
        return REASON_VERBS.get(stamp.split(".")[1]) if late else None

    # ---------------------------------------------------------- decisions
    class _ApprovalHeld(Exception):
        """The operator needs current release checks and posting copy to approve."""

    def _decide(self, view: dict[str, Any], mid: int, decision: str, by: str) -> bool:
        from .telegram_state import card_matches, put

        run_id = view["run"]
        if not mid or not card_matches(self.db, run_id, mid):
            return False
        # Another process can change the page while the video is being hashed: the acknowledged view is compared again
        # in the transaction that decides, with the page's own deadline.
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM settings WHERE key=?", (OPEN,)).fetchone()
            shown = json.loads(row[0]) if row and row[0] else {}
            if (
                self._board_of(shown) != mid
                or shown.get("run") != run_id
                or shown.get("drawing")
                or _control_revision(shown) != _control_revision(view)
            ):
                return False
            until = (
                shown.get("input_until")
                if shown.get("face") == "words"
                else shown.get("face_until")
                if shown.get("face") in {"reject", "regen"}
                else None
            )
            if until is not None and self.clock() >= until:
                return False
            if decision == "approved":
                evidence = ReviewEvidence.load(self.db, run_id)
                if evidence.hold:
                    raise self._ApprovalHeld(f"{evidence.hold}. The card says why.")
            decided = self.db.decide_telegram_review(run_id, mid, decision, by, revision=view["revision"], conn=conn)
            if decided and decision == "approved" and evidence.posted.get("posting") == "slot":
                plan = {k: evidence.posted.get(k) for k in publishable.PLAN}
                put(self.db, publishable.PROMISED, run_id, plan, conn=conn)
            if decided:
                # In the same transaction the card is this decision's: an edit Telegram refuses, a crash or a restart
                # leaves it decided, and the renderer's round draws it (tick)
                self._save(
                    {
                        **shown,
                        "effect": view.get("effect"),
                        **dict.fromkeys(("back", "notice", "asleep", "stands")),
                        "opened": self.clock(),
                    },
                    conn=conn,
                )
        if decided:
            self._drop_note(run_id)
        return decided

    REFUSED = "Not decided: this copy is not verified or changed, or the review has closed. Open it again."

    def _refused_decision(self, view: dict[str, Any]) -> str:
        """A decision the review refused: the toast, and the card with the way on. The view is read again first: one
        that changed meanwhile is kept as it is now."""
        current = self.view()
        if current.get("run") == view.get("run") and current.get("revision") == view.get("revision"):
            current.update(notice=self.REFUSED, resend=True, face=None, input=None)
            self.draw(current)
        return self.REFUSED

    def undo_until(self, run_id: str) -> float | None:
        """When the decided item's Undo ends, as it is enforced: for an Approve whose slot is booked, 15 minutes
        before the slot (Posting's cancel then takes the booking back); until the booking exists, the end of the
        UI-02 Undo window (db.undo_review_decision's limit), before the worker acts on the decision. The slot the
        review showed is not booked yet, so its time is no Undo deadline (QF-191: 225 minutes were shown and the
        Undo was refused at minute 12)."""
        from datetime import datetime

        from .telegram_bot import undo_until

        lead = float(config.REVIEW_APPROVE_UNDO_LEAD_MINUTES) * 60
        approval = self.db.get_approval(run_id) or {}
        if approval.get("decision") == "approved":
            booked = [p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"]
            if booked:
                try:
                    return datetime.fromisoformat(booked[0]["due_at"]).timestamp() - lead
                except (TypeError, ValueError):
                    return None
        if float(config.REVIEW_UNDO_MINUTES) <= 0:
            return None
        return undo_until(approval)

    def _after_decision(self, run_id: str, decision: str, reason: str | None = None) -> None:
        """The decided review's item (design §6.5): "✅ Approved" with Undo until 15 minutes before its slot,
        "❌ Rejected" with Undo for the Undo window, or "🔄 New version" (its progress panel follows)."""
        from . import notifications as notes
        from . import publishable

        label = self.db.run_label(run_id)
        key = self.db.run_key(run_id)
        until = self.undo_until(run_id)
        undo = (
            [{"text": "Undo approval" if decision == "approved" else "Undo", "callback_data": f"rvua:{key}"}]
            if until and until > self.clock() and decision in ("approved", "rejected")
            else []
        )
        then = f"Undo until {self._undo_ends(until)}." if undo else ""
        if decision == "approved":
            posted = publishable.shown_record(self.db, run_id)
            body = "\n".join(x for x in (self._posting_line(posted), then) if x)
            notes.post(
                self.db,
                notes.INFO,
                f"posted:{run_id}",
                "Approved",
                body,
                emoji="✅",
                subject=label,
                actions=undo,
                run=run_id,
                replace=True,
            )
        elif decision == "rejected":
            said = reason_labels().get(reason or "", "")
            body = (
                "Nothing was posted."
                + (f" Reason: {said}." if said else "")
                + (f"\n{then} Then the topic is set aside." if then else " The topic is set aside.")
            )
            notes.post(
                self.db,
                notes.INFO,
                f"rejected:{run_id}",
                "Rejected",
                body,
                emoji="❌",
                subject=label,
                actions=undo,
                run=run_id,
                replace=True,
            )
        elif decision == "regenerate":
            said = reason_labels().get(reason or "", "")
            notes.post(
                self.db,
                notes.INFO,
                f"regen:{run_id}",
                "New version",
                (f"Your note: {said}. " if said else "") + "Its progress panel follows.",
                emoji="🔄",
                subject=label,
                run=run_id,
                replace=True,
            )
        self._kick()

    @staticmethod
    def _posting_line(posted: dict[str, Any]) -> str:
        """What the Approve does, from the copy record the card showed (QF-43): its slot, at once, or a dry run."""
        from datetime import datetime

        from . import post_schedule

        if not posted or posted.get("error"):
            return ""
        if posted.get("slot"):
            try:
                why = f" ({posted['slot_reason']})" if posted.get("slot_reason") else ""
                return f"Posts {post_schedule.fmt(datetime.fromisoformat(str(posted['slot'])))}{why}."
            except (TypeError, ValueError):
                return ""
        if posted.get("posting") == "dry_run":
            return "Dry run: nothing is posted."
        return "Posts once the Undo window has passed." if float(config.REVIEW_UNDO_MINUTES) > 0 else "Posting now."

    def booked(self, run_id: str) -> None:
        """The Approve booked its slot: the "✅ Approved" item says when it posts, and keeps Undo until 15 minutes
        before it."""
        from datetime import datetime

        from . import notifications as notes
        from . import post_schedule

        booked = [p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"]
        if not booked:
            return
        try:
            when = post_schedule.fmt(datetime.fromisoformat(booked[0]["due_at"]))
        except (TypeError, ValueError):
            return
        until = self.undo_until(run_id)
        undo = until and until > self.clock()
        notes.post(
            self.db,
            notes.INFO,
            f"posted:{run_id}",
            "Approved",
            f"Posts {when}." + (f"\nUndo until {self._undo_ends(until)}." if undo else ""),
            emoji="✅",
            subject=self.db.run_label(run_id),
            run=run_id,
            replace=True,
            ring=False,
            matter=str(booked[0]["due_at"]),   # the time it names (_follow_booking)
            actions=[{"text": "Undo approval", "callback_data": f"rvua:{self.db.run_key(run_id)}"}] if undo else [],
        )
        self._kick()
        self.redraw_decided(run_id)  # its card: the booked time, and Undo until near it

    def _follow_booking(self, item: dict[str, Any]) -> None:
        """rc103: the "Approved" item names the time its Reel has now, and goes when nothing is booked any more: after
        Change time, Cancel or a missed slot it went on naming the old one."""
        from . import notifications as notes

        run_id, said = str(item["dedupe_key"]).partition(":")[2], str(item.get("matter") or "")
        try:
            datetime.fromisoformat(said)
        except ValueError:
            return  # not booked yet, or written before rc103
        reels = [
            p
            for p in self.db.list_scheduled_posts(("pending", "posting", "published", "unknown"), run_id=run_id)
            if p["kind"] == "reel"
        ]
        if not reels:
            notes.close_key(self.db, item["dedupe_key"], notes.RESOLVED)
            self._kick()
        elif reels[0]["status"] == "pending" and str(reels[0]["due_at"]) != said:
            self.booked(run_id)

    def remind(self, run_id: str, closes: float) -> None:
        """An hour before it closes undecided: the reviews item rings once more, "⏰ Review closes 16:40 · Petra". Once
        for a delivery, whichever process asks and however often."""
        revision = str((self.db.get_approval(run_id) or {}).get("revision"))
        if self.db.get_setting(REMINDED + run_id) == revision:
            return
        self.db.set_setting(REMINDED + run_id, revision)
        from . import notice_conditions
        from .local_time import show

        notice_conditions.sync(self.db)
        from .review_state import state

        if not state(self.db, run_id).yours:   # nothing for you to decide on it: the item that would ring is another's
            return
        line = f"⏰ Review closes {show(closes, '%H:%M %Z')} · "
        line += self.db.run_name_within(run_id, 38 - len(line))
        with self.db._conn() as conn:
            conn.execute(
                "UPDATE notifications SET push_pending = 1, alert = ? WHERE dedupe_key = ? AND state = 'open'",
                (line, notice_conditions.PREFIX + "reviews"),
            )  # the alert keeps its ⏰ (design §9)
        self.db.set_setting(
            CLOSING,
            json.dumps(
                {
                    "line": line,
                    "button": {
                        # not the newest: this one
                        "text": "🎬 Open the review",
                        "callback_data": f"rvshow:{self.db.run_key(run_id)}",
                    },
                }
            ),
        )
        self._kick()

    def claimed(self, run_id: str) -> None:
        """The worker acts on the decision now (main.undone_before_acting): an Undo that can no longer work leaves
        the item. A booked Approve keeps it until 15 minutes before its slot (the tick removes it then)."""
        until = self.undo_until(run_id)
        if until and until > self.clock() and (self.db.get_approval(run_id) or {}).get("decision") == "approved":
            if publishable.shown_record(self.db, run_id).get("posting") == "slot":
                return
        self._drop_undo(run_id)
        self.redraw_decided(run_id)

    def redraw_decided(self, run_id: str) -> None:
        """The decided card of this run, drawn again where it is open (its booking came, its Undo ended)."""
        if self.view().get("run") != run_id:
            return
        if self._may_draw():
            self._draw_decided(run_id)
        else:
            self.db.set_setting(REDRAW_KEY, run_id)

    def follows_closely(self) -> bool:
        """Whether the open review waits for words or shows a question, or its clock runs: looked at each second."""
        view = self.view()
        return bool(
            view
            and (view.get("face") or view.get("drawing") or view.get("preview") or view.get("number") != self.number())
        )

    @_serial
    def _draw_decided(self, run_id: str) -> None:
        view = self.view()
        if view.get("run") == run_id and self.decided(view) and not view.get("face"):
            self.draw(view)

    def _drop_undo(self, run_id: str) -> None:
        from . import notifications as notes

        for prefix in ("posted:", "rejected:"):
            with self.db._conn() as conn:
                row = conn.execute(
                    "SELECT * FROM notifications WHERE dedupe_key = ? AND state = 'open' ORDER BY id DESC LIMIT 1",
                    (prefix + run_id,),
                ).fetchone()
            if not row:
                continue
            item = dict(row)
            actions = [
                a for a in json.loads(item.get("actions") or "[]")
                if not str(a.get("callback_data", "")).startswith("rvua:")
            ]
            body = re.sub(
                r"\n?Undo until [^.]*\.( Then the topic is set aside\.)?",
                lambda m: " The topic is set aside." if m.group(1) else "",
                item.get("body") or "",
            ).strip()
            notes.post(
                self.db,
                item["section"],
                item["dedupe_key"],
                item["title"],
                body,
                emoji=item.get("emoji") or "",
                subject=item.get("subject") or "",
                actions=actions,
                run=run_id,
                replace=True,
                ring=False,
                keep_time=True,
                matter=item.get("matter"),
            )  # UI-01g: losing its Undo is not news; its time stays the decision's
        self._kick()

    @_serial
    def tick(self, now: float | None = None) -> None:
        """The renderer's round for the open review: a reason page goes back after 5 minutes, a note's time ends, an
        input expires, a decided card follows its booking and its Undo, and a decision taken elsewhere is shown."""
        now = self.clock() if now is None else now
        view = self.view()
        if stray := self.db.get_setting(STRAY):
            self.db.set_setting(STRAY, "")
            with self.drawing():
                self.bot.layout.repost.sweep(force=True, below=int(stray) + 4, depth=3)
        if self.message():
            if view.get("video"):
                self._keep_video(int(view["video"]))
            self._follow(view, now)
        elif view:
            self.left(view.get("mid"))
        if not self.waiting() and self.db.get_setting(OLD_REDRAW):
            self.db.set_setting(OLD_REDRAW, "")
        from . import notifications as notes

        for item in notes.open_items(self.db):
            key = str(item.get("dedupe_key") or "")
            if key.startswith("posted:") and item.get("title") == "Approved":
                self._follow_booking(item)
            if key.startswith(("posted:", "rejected:")) and any(
                str(a.get("callback_data", "")).startswith("rvua:") for a in item.get("actions") or []
            ):
                until = self.undo_until(key.partition(":")[2])
                if not until or now >= until:
                    self._drop_undo(key.partition(":")[2])

    def _current(self, view: dict[str, Any]) -> bool:
        """Whether the card in the chat is of the review as it is on record. Not after an Undo or new words whose
        drawing Telegram refused: it would say "Approved" of a review that waits, for as long as it is open."""
        record = self.record(view["run"]) or {}
        return record.get("revision") is None or view.get("revision") == record["revision"]

    def _follow(self, view: dict[str, Any], now: float) -> None:
        if not view.get("drawing"):
            refused, wait = self._refused
            if 0 <= now - refused < wait:
                return  # a refused drawing saves the old page, so the same reason would ask again each second
            if not self._current(view):  # its page and its words are of what the review was: a fresh one
                self._try({"run": view["run"], "opened": self.clock()}, now)
                return
        # an edit that was cut off is drawn again, not each second while Telegram refuses
        face, changed = view.get("face"), now - float(view.get("drawing") or now) >= PARTED_SECONDS
        if face in ("reject", "regen", "limit") and now >= float(view.get("face_until") or 0):
            if face != "limit":  # its buttons then answer "timed out", not "changed"
                verb = REASON_VERBS[face[:3]]
                view.update(
                    timed_out=_control_revision(view),
                    notice=(
                        f"That page timed out. Tap {verb} again: your note is kept." if self._kept_note(view) else None
                    ),
                )
            view["face"], changed = None, True
        if view.get("input") and now >= float(view.get("input_until") or 0):
            if face in ("edit", "words"):
                view["notice"] = "Nothing was typed in time; nothing changed."
            view.update(face=None, input=None)
            changed = True
        if view.get("preview") and now - float(view["preview"]) >= PREVIEW_SECONDS:
            view.update(
                preview=None, notice="The carousel preview was not drawn in time. Tap 🖼 Preview carousel to try again."
            )
            changed = True
        if self.decided(view):
            if view.get("face") in PROMPTS - {"noted"}:  # decided elsewhere meanwhile
                view.update(face=None, input=None)
                changed = True
            changed = changed or (not view.get("face") and self._stands(view) != view.get("stands"))
        elif view.get("late") != self.late(view["run"]):
            view["late"] = self.late(view["run"])
            changed = changed or view["late"]
        if changed or (self.approve_shown(view) and view.get("number") != self.number()):
            self._try(view, now)

    def _try(self, view: dict[str, Any], now: float) -> None:
        """A drawing of the round's own: refused, the next one waits a minute, or longer when Telegram said so."""
        before = self._refused
        if not self.draw(view) and self._refused == before:
            self._refused = (now, REFUSED_SECONDS)

    # ---------------------------------------------------------- taps
    def tap(self, cq: dict[str, Any], command_handler=None) -> str | None:
        """A tap on the review (or a review action from an item). Answers with a toast and draws in place; returns
        the decision it recorded, if any."""
        action, _, rest = str(cq.get("data", "")).partition(":")
        if action not in OPENERS:
            return self._tap(cq, command_handler)
        waiting = self.waiting()
        run_id = self.db.resolve_run(rest) if rest else waiting[0] if waiting else None
        cq_id = cq.get("id", "")
        if run_id and self.late(run_id) and (gone := self.db.review_gone(run_id)):
            self.bot._item_outcome(False, gone)
            self.bot._answer_callback(cq_id, f"{gone} Nothing was opened.")
            return None
        if not run_id or not (run_id in waiting or self.late(run_id)):
            self.bot._answer_callback(
                cq_id,
                "That review no longer waits for you. Nothing was opened." if rest else "No review waits for you.",
            )
            return None
        if any(self._missing(self.record(run_id) or {})):  # its files go up first: said at once
            self.bot._answer_callback(cq_id, "Opening the review…")
        try:
            opened = self.open(run_id)
        except Exception as e:  # noqa: BLE001 - a tap always gets its answer
            log.warning("The review of %s could not be opened: %s", run_id, e)
            opened = False
        self.bot._item_outcome(opened, "" if opened else "the review was not opened; try again")
        self.bot._answer_callback(
            cq_id, "" if opened else "The review was not opened: Telegram did not take it. Try again."
        )
        if action == AGAIN and opened and self.late(run_id):
            self._bring_back(run_id, command_handler)
        return None

    def _no_flash(self, run_id: str, by: str, command_handler) -> str:
        """You watched the stretch and it does not flash: recorded for these exact bytes and stretches, as `review
        clear-flash` does, then the checks run again and the card has its Approve. A stretch that fails the check is
        never cleared (release.clear_flash_hold)."""
        from .release import clear_flash_hold

        if command_handler is None:
            return "It can be recorded while the bot is running. Nothing was done."
        run = self.db.get_run(run_id) or {}
        evidence = ReviewEvidence.load(self.db, run_id, run)
        found = review_card.blocked(evidence, self.db.run_key(run_id))
        if not found or not evidence.report or (found.fix or {}).get("callback_data", "").partition(":")[0] != NO_FLASH:
            return CHANGED_REVIEW
        try:
            clear_flash_hold(Path(run["master_video_path"]).parent, evidence.report, by=by)
        except ValueError as e:
            return f"Not recorded: {e}"
        self._later(lambda: self._bring_back(run_id, command_handler, asked=True))
        return "Recorded. Its checks run once more, then you can decide."

    def _bring_back(self, run_id: str, command_handler, asked: bool = False) -> None:
        """A closed review opened again: its video is there at once, and its checks run anew (main.request_approval);
        then the same card has its Approve (deliver). `asked`: one still open, whose checks run again (_no_flash)."""
        if command_handler is None:
            self.say("It can be opened again while the bot is running.")
            return
        self.say("⏳ Its checks run once more. Then you can decide here.")
        try:
            reply = command_handler("resend", self.db.run_key(run_id))
        except Exception as e:  # noqa: BLE001 - said on the card, where it was asked
            log.warning("The review of %s could not be opened again: %s", run_id, e)
            reply = f"It was not opened again: {e}"
        if (asked or self.late(run_id)) and self.view().get("run") == run_id and not str(reply).startswith("📨"):
            self.say(review_card.plain_text(reply[0] if isinstance(reply, tuple) else reply))

    @_serial
    def _tap(self, cq: dict[str, Any], command_handler=None) -> str | None:
        action, _, rest = str(cq.get("data", "")).partition(":")
        stamp = None
        if action in DECISION_CONTROLS:
            rest, _, stamp = rest.rpartition(":")
        ref, _, arg = rest.partition(":")
        bot = self.bot
        sender = cq.get("from") or {}
        by = f"telegram:{sender.get('id', '')}"
        # When the tap reached the bot, not when its turn came. Telegram does not say when it was made.
        received = float(cq.get("_received") or self.clock())
        view, message_id = self.view(), (cq.get("message") or {}).get("message_id")
        run_id = self.db.resolve_run(ref) if ref else None
        answer: Any = ""
        decision = None
        self._wrote = False
        try:
            if action == LABEL:
                answer = "This is only a label." + (
                    " Undo stands above it while it can be undone."
                    if self.decided(view) in ("approved", "rejected")
                    else ""
                )
            elif action == APPROVE:
                answer, decision = self._approve(view, message_id, run_id, arg, stamp, by, received)
            elif action == UNDO:
                answer = self._undo_decided(view, run_id, stamp, received, command_handler)
            elif action == "rvua":
                answer = self._undo_item(run_id, command_handler)
            elif stamp is not None and run_id == view.get("run") and self.decided(view) and view.get("face") != "noted":
                # a late tap on the card as it was before the decision: Reject, New version, Edit text
                answer = f"{self._already(run_id)}: {self.db.run_name(run_id)}. Nothing changed."
            elif verb := self._timed_out(view, action, run_id, message_id, stamp):
                answer = (
                    "That page timed out; the review is as it was."
                    if action == "rvk"
                    else f"That page timed out, so nothing was done. Tap {verb} again."
                    + (" Your note is kept." if self._kept_note(view) else "")
                )
                if view.get("face") in ("reject", "regen"):  # the renderer's round has not restored it yet
                    self.draw({**view, "timed_out": _control_revision(view), "face": None, "notice": None})
            elif (
                not self.board()
                or message_id != self.board()
                or run_id != view.get("run")
                or (stamp is not None and (not stamp or stamp != _control_revision(view)))
                or (action in {"rvs", "rvn", "rvk"} and self.clock() >= float(view.get("face_until") or 0))
            ):
                answer = CHANGED_REVIEW
            elif action in {"rvs", "rvn", "rvu", "rvd", NO_FLASH} and (
                self._still(view, received) < OTHER_STILL_SECONDS or view.get("drawing")
            ):
                answer = JUST_MOVED  # a double tap on what stood there before
            else:
                view["opened"] = self.clock()
                answer, decision = self._act(
                    action, arg, view, run_id, message_id, by, str(sender.get("id", "")), command_handler
                )
        except self._ApprovalHeld as held:
            answer = f"Not approved. {held}"
        except Exception as e:  # noqa: BLE001 - a tap always gets its answer
            log.warning("Review tap %s failed: %s", action, e)
            answer = "That did not finish. Look at the card before you tap again."
        if callable(answer):  # Posting's cancel: it runs once the locks are released
            finish = answer

            def cancel_then_answer() -> None:
                try:
                    said = finish()
                except Exception as e:  # noqa: BLE001 - a tap always gets its answer
                    log.warning("Undo of a booking failed: %s", e)
                    said = "The Undo did not finish. Posting shows whether it is still booked."
                bot._answer_callback(cq.get("id", ""), said)

            self._later(cancel_then_answer)
        else:
            bot._answer_callback(cq.get("id", ""), answer)
        if self._wrote:
            self._later(self._redraw_notes)  # the item it wrote is drawn now
        return decision

    def _already(self, run_id: str) -> str:
        return {"approved": "Already approved", "rejected": "Already rejected"}.get(
            (self.db.get_approval(run_id) or {}).get("decision") or "", "A new version is already ordered"
        )

    def _act(
        self,
        action: str,
        arg: str,
        view: dict[str, Any],
        run_id: str,
        message_id: int,
        by: str,
        user: str,
        command_handler,
    ) -> tuple[Any, str | None]:
        """What a tap on the page in view does: (the toast, the decision it took)."""
        from .improve import note_done

        if action == WAKE:
            self.draw({**view, "asleep": None, "notice": None})
            return "", None
        if action == NO_FLASH:
            return self._no_flash(run_id, by, command_handler), None
        if action == "rvx":
            self.draw({**view, "preview": self.clock(), "notice": None})
            self._later(lambda: self._start_preview(run_id, command_handler))  # outside the locks
            return "Drawing the carousel preview", None
        if action in ("rvr", "rvg"):
            if self.late(run_id):
                return "This review is closed. Tap Open again first. Nothing was done.", None
            if action == "rvg" and (refused := self._no_more_versions(view, run_id)):
                return refused, None
            view.update(
                face="reject" if action == "rvr" else "regen",
                face_until=self.clock() + REASON_SECONDS,
                prompt=secrets.token_urlsafe(6),
                input=None,
                notice=None,
            )
            return (
                ("Pick a reason" if action == "rvr" else "Pick what to change")
                if self.draw(view)
                else "Could not open that page. Try again."
            ), None
        if action == "rvk":
            said = "Kept. Your note was dropped." if self._kept_note(view) else "Kept"
            self._drop_note(run_id)
            self.draw({**view, "face": None, "notice": None})
            return said, None
        if action in ("rvs", "rvn"):
            return self._reason_picked(action, arg, view, run_id, message_id, by, user)
        if action == "rvd":
            regen = view.get("decision") == "regenerate"
            note_done(self.db, run_id, view.get("decision") or "regenerate")  # starts the new version
            self.draw({**view, "face": None, "input": None, "notice": None})
            return ("Starting the new version" if regen else "Done"), None
        if action == "rvu":
            return self._undo_item(run_id, command_handler), None
        if action == "rve":
            if self.late(run_id):
                return "This review is closed. Tap Open again first. Nothing was done.", None
            view.update(face="edit", prompt=secrets.token_urlsafe(6), notice=None)
            self._arm(view, user, INPUT_SECONDS)
            return ("Send the new caption as a message" if self.draw(view) else "Could not open the text page."), None
        if action == "rvf":
            return self._send_full_caption(view, run_id, slides=arg == "slides"), None
        if action == "rvc":
            self.draw({**view, "face": None, "input": None, "notice": None})
            self._drop_edit_text()
            return "Nothing was changed", None
        return "Nothing was done.", None

    def _reason_picked(
        self, action: str, code: str, view: dict[str, Any], run_id: str, message_id: int, by: str, user: str
    ) -> tuple[str, str | None]:
        from .improve import note_done, record_reason

        regen = view.get("face") == "regen"
        wanted = "regenerate" if regen else "rejected"
        from .photo_directions import FIELD
        kept = self._note_record(view)
        note = str(kept.get("text") or "")
        choices = kept.get(FIELD) or ""
        if view.get("face") not in ("reject", "regen") or (action == "rvn" and not regen):
            return "Nothing was done. Tap Reject or New version first.", None
        if action == "rvs" and code not in reason_labels():
            return "That reason is no longer offered. Nothing was done; pick another.", None
        if refused := self._no_more_versions(view, run_id, wanted):  # a page drawn before the limit
            return refused, None
        if action == "rvs" and code == "other" and not note:
            view.update(face="words", decision=wanted, notice=None)
            self._arm(view, user, INPUT_SECONDS)
            return ("Type it below and send" if self.draw(view) else "Could not open the text page."), None
        if not self._decide(view, message_id, wanted, by):
            return self._refused_decision(view), None
        if action == "rvn":
            if note:
                record_reason(self.db, run_id, "other", "regenerate", note, choices=choices)
            else:
                note_done(self.db, run_id, fresh=True)  # a new decision with no reason or note
            self._after_decision(run_id, "regenerate", "other" if note else None)
            self.draw({**self.view(), "face": None})
            return "New version started" + (" (your note is kept)" if note else ""), wanted
        # With no note kept, the card asks for one and the new version starts on the note, Done or the window's end; a
        # note kept at the reason page is that note, so nothing is waited for
        record_reason(self.db, run_id, code, wanted, note, note_asked=regen, choices=choices)
        self._after_decision(run_id, wanted, code)
        after = {**self.view(), "decision": wanted, "reason": code}
        if code == "other":  # the kept note is the operator's words: nothing more to ask
            self.draw({**after, "face": None})
        else:
            from .telegram_bot import REGEN_DETAIL_SECONDS

            after.update(face="noted", kept=cut(note, NOTE_SHOWN) or None)
            self._arm(after, user, REGEN_DETAIL_SECONDS if regen else REJECT_NOTE_SECONDS)
            self.draw(after)
        label = reason_labels()[code]
        if regen and not note:
            return f"New version ({label}): type a note or tap Done to start it", wanted
        return ("New version started" if regen else "Rejected") + f" ({label})", wanted

    # ---------------------------------------------------------- the carousel preview (QF-81)
    def _start_preview(self, run_id: str, command_handler) -> None:
        """The drawing runs as an operator job (both copies are drawn and audited), holding none of the locks; its pages
        come back through _preview_done. One at a time for a review."""
        pages_of = getattr(command_handler, "carousel_pages", None)
        if not callable(pages_of):
            self._preview_done(
                run_id, {"pages": [], "note": "The carousel preview works while the bot or daemon is running."}
            )
            return
        key = self.db.run_key(run_id)

        def complete(job, result):
            if job.get("state") == "completed" and isinstance(result, dict):
                self._preview_done(run_id, result)
            else:
                from .operator_jobs import said as job_said

                why = (
                    "It was cancelled."
                    if job.get("state") == "cancelled"
                    else "It could not be drawn" + (f": {_e(job_said(job).rstrip('.'))}." if job_said(job) else ".")
                )
                self._preview_done(run_id, {"pages": [], "note": f"⚠️ {why} Tap 🖼 Preview carousel to try again."})
            return True

        try:
            self.bot.jobs.submit(
                self.bot._background(), "Carousel preview", lambda: pages_of(key), complete, resource=f"rvx:{key}"
            )
        except ValueError as e:
            if any(job.get("resource") == f"rvx:{key}" for job, _event in list(self.bot.jobs.active.values())):
                log.info("The carousel preview of %s is already being drawn.", run_id)  # a second tap
                return
            log.info("The carousel preview of %s was not started: %s", run_id, e)
            self._preview_done(
                run_id,
                {
                    "pages": [],
                    "note": "⚠️ It was not drawn: the job queue is full. Wait for "
                    "a job to finish or cancel one in /jobs, then tap 🖼 Preview carousel again.",
                },
            )

    def _process(self) -> str:
        """This process, as the renderer lease names it."""
        from .telegram_layout import PROCESS_IDENTITY

        return PROCESS_IDENTITY

    def _preview_done(self, run_id: str, result: dict[str, Any]) -> None:
        """The drawing's pages are kept with the review's record (a page already uploaded keeps its file id while
        its file is unchanged) and shown on the card while it is open."""
        from .telegram_state import put

        record = self.record(run_id)
        if record is None:
            return
        known = {p.get("sha256"): p.get("id") for p in self._files(record) if p.get("sha256")}
        pages = [
            {"path": p["path"], "caption": p.get("caption") or "", "sha256": sha256_file(Path(p["path"]))}
            for p in result.get("pages") or []
        ]
        record["carousel"] = {
            "pages": [{**p, "id": known.get(p["sha256"])} for p in pages],
            "note": str(result.get("note") or ""),
            **({"rehearsal_passed": True} if result.get("rehearsal_passed") else {}),
        }
        put(self.db, STATE, run_id, record)
        if self.view().get("run") == run_id:
            self.prepare(run_id)
            self._show_preview(run_id)

    @_serial
    def _show_preview(self, run_id: str) -> None:
        view = self.view()
        if view.get("run") == run_id and self.message():
            view["preview"] = None
            self.draw(view)

    # ---------------------------------------------------------- Undo
    @_serial
    def _taken_back(self, run_id: str) -> None:
        """A booked approval was undone: its card says that nothing goes out."""
        view = self.view()
        if view.get("run") == run_id and self.decided(view) == "approved":
            view.update(back=run_id, face=None, notice=None, opened=self.clock())
            self.draw(view)

    def _undo_item(self, run_id: str | None, command_handler) -> Any:
        """Undo of a decision, from its card or from its item: within the Undo window the review is open again
        (db.undo_review_decision, UI-02's rules); an Approve whose slot is booked has the booking cancelled (Posting's
        cancel) until 15 minutes before its slot. Returns the answer, or for a booking's cancel a call that makes it and
        returns the answer: _tap runs it once the locks are released."""
        from . import notifications as notes
        from .telegram_bot import undo_minutes
        from .telegram_state import get, put

        if not run_id:
            return "That review is not known. Nothing was undone."
        approval = self.db.get_approval(run_id) or {}
        decision = approval.get("decision")
        from .post_schedule import review_seconds

        window = review_seconds(datetime.now(UTC))
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            reopened = (
                decision in ("approved", "rejected")
                and undo_minutes() > 0
                and self.db.undo_review_decision(
                    run_id,
                    decision,
                    approval.get("telegram_message_id"),
                    undo_minutes() * 60,
                    window,
                    revision=approval["revision"],
                    conn=conn,
                )
            )
            if reopened:
                conn.execute("UPDATE approvals SET telegram_message_id=NULL WHERE run_id=?", (run_id,))
                record = get(self.db, STATE, run_id, {}, conn=conn)
                if record.get("revision") == approval["revision"]:
                    put(self.db, STATE, run_id, {**record, "revision": approval["revision"] + 1}, conn=conn)
        if reopened:
            notes.close_key(self.db, f"{'posted' if decision == 'approved' else 'rejected'}:{run_id}", notes.HANDLED)
            self.db.set_setting(OLD_REDRAW, "draw")
            if self.view().get("run") == run_id:
                self._disarm()
                self.draw({"run": run_id, "opened": self.clock()})
            closes = (self.db.get_approval(run_id) or {}).get("expires_at")
            if closes:  # in the words of its card: "Decide by ..."
                closes = review_card.moment(datetime.fromtimestamp(float(closes), UTC), brief=True)
            self._kick()
            return (
                ("Rejection" if decision == "rejected" else "Approval")
                + " undone. The review is open"
                + (f" until {closes}." if closes else " again.")
            )
        if decision == "approved":
            booked = [p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"]
            until = self.undo_until(run_id)
            if booked and until and self.clock() < until and command_handler is not None:
                from .booked_version import cancel_stamp
                booking = str(booked[0]["id"])
                if stamp := cancel_stamp(self.db, booked[0]):
                    booking += ":" + stamp

                def cancel() -> str:
                    reply = command_handler("cancelpost", booking)
                    reply = reply[0] if isinstance(reply, tuple) else reply
                    # Only Posting's affirmative receipt can close this item. A stale owner or a late tap keeps it.
                    if str(reply).startswith("⏹ Booking cancelled"):
                        notes.close_key(self.db, f"posted:{run_id}", notes.HANDLED)
                        self._taken_back(run_id)
                    else:
                        self.redraw_decided(run_id)
                    self._redraw_notes()
                    # its first words: Posting's page follows them
                    return notes.clip(notes.plain(str(reply or "Check Posting.").split("\n\n", 1)[0]), 190)

                return cancel
            if booked and until and self.clock() >= until:
                self._drop_undo(run_id)
                self.redraw_decided(run_id)
                return (
                    "Too late to undo: it goes out in less than 15 minutes. Nothing was undone; Posting can cancel it."
                )
        self._drop_undo(run_id)
        return self.bot._undo_refusal(run_id, decision or "approved", True)


def _same_time(one: Any, other: Any) -> bool:
    try:
        return datetime.fromisoformat(str(one)) == datetime.fromisoformat(str(other))
    except (TypeError, ValueError):
        return False


def approve_label(name, key: str, others: list, live: bool = True) -> str:
    """Approve's words with the episode's name, whole on a phone (telegram_ui.BUTTON_LIMIT) and like no other waiting
    review's: "Approve & post · Derinkuyu", "Approve (test) · Derinkuyu"; a longer name takes the room of the middle
    words, and two that would read the same carry the run's number. `name`, `others`: each a call that gives the name
    within a room (db.run_name_within)."""
    from .telegram_ui import BUTTON_LIMIT

    for lead in ("Approve & post · ", "Approve · ") if live else ("Approve (test) · ", "Test · "):
        room = BUTTON_LIMIT - len(lead)
        said = name(room)
        if not said.endswith("…") and not any(o(room).casefold() == said.casefold() for o in others):
            return lead + said
    if any(o(room).casefold() == said.casefold() for o in others):
        mark = f" #{key}"
        said = name(room - len(mark)) + mark
    return lead + said


def where_it_goes(posted: dict[str, Any], brief: bool = False) -> str:
    """Where an approved episode goes, from the copy its card showed: "Reel on Instagram and Facebook, Short on
    YouTube, a carousel"; "" when it is not on record."""
    copy = posted.get("copy") if isinstance(posted, dict) else None
    if not isinstance(copy, dict):
        return ""
    if posted.get("documentary"):
        return "film on YouTube" if brief else "the long film on YouTube"
    platforms = publishable._posted_platforms(copy)
    parts = ["Reel" if brief else "Reel on Instagram and Facebook"]
    if "youtube_short" in platforms:
        parts.append("Short" if brief else "Short on YouTube")
    if "tiktok" in platforms:
        parts.append("TikTok")
    if not posted.get("carousel_held") and (
        posted.get("carousel_at_slot") or any(name.startswith("carousel.") for name in copy)
    ):
        parts.append("carousel" if brief else "a carousel")
    return ", ".join(parts)


def _digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def _dims(path: Path) -> dict[str, int]:
    from .telegram_bot import _video_dimensions

    try:
        return dict(_video_dimensions(path) or {})
    except Exception:  # noqa: BLE001 - Telegram works the size out itself
        return {}
