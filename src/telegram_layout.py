"""
src/telegram_layout.py
======================
The clean chat's layout (UI-01, design docs/design/telegram-clean-chat-2026-11-11.md §4, §5, §7, §9): the pinned
notifications panel at the top, the dashboard under it, then the temporary panels.

- **The layout table** is `telegram_cards` (topic 0, kind "layout"), one row per always-on panel, holding its
  message and the time it was sent (an edit never changes it).
- **The renderer** is the one process that writes the panels: the long-running bot (daemon or studio) takes the
  lease at start and keeps it every 30 s; it expires after 90 s. Every other process (a run worker, a CLI run, a job)
  only writes rows (notifications.post) and leaves the drawing to the holder; with no holder, the process that
  needs the panel drawn takes the lease for that moment (a CLI run alone).
- **The panel** is drawn by editing it (2 s debounce, at most one edit every 3 s); it is sent only when it is
  missing, and then the panels below it are sent again after it, so the order holds (the ordered rebuild).
- **The ring line** (rc92): a Needs-you item that should ring sends one line with sound, at most one a minute (more
  join the next one). It stays, also on the lock screen, until its matters are opened, decided, put away or solved, or
  a newer ring replaces it; one stands in the chat at a time and names every matter that still waits. It is on record
  (RING_KEY), so a restart still takes it away, and it is sent again without a sound before Telegram's 48 hours for
  deleting a message are over.

Lock order (one order, so the dashboard and the layout can never wait on each other):
  Layout._rebuild_lock  ->  TelegramApprovalBot._dashboard_lock  ->  Layout._lock
- Layout._lock is the innermost lock: code holding it never draws the dashboard (show_dashboard, which takes
  _dashboard_lock) and never starts a rebuild. A panel found missing while it is held is only noted
  (_rebuild_due); the rebuild runs once the lock is released.
- Code holding _dashboard_lock never calls ensure() or rebuild(): show_dashboard makes sure the panel exists
  before it takes its lock.
- A rebuild holds _rebuild_lock for the whole send-in-order (the panel, then the dashboard under it), and
  Layout._lock only while it writes the panel itself. With the clean chat on the rebuild is the whole layout's
  re-post (layout_repost, UI-01f): it takes _rebuild_lock, _dashboard_lock and Layout._lock, in that order, and
  holds them until the old copies are deleted; it sends the dashboard's copy itself, never through show_dashboard.
  A dashboard drawn under _dashboard_lock that needs a re-post (it left a media screen) asks for it, and the
  re-post runs once that lock is released.
- The review's own lock (review_panel.ReviewPanel._lock) comes after all three: its entries take the four in this order,
  so the tick calls them once Layout._lock is released (tend_review); only its sleep() is called under Layout._lock.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import UTC, datetime
from typing import Any

from . import config
from . import notifications as notes
from .db import name_within

log = logging.getLogger(__name__)

LEASE_KEY = "tg-renderer"
LEASE_SECONDS = 90          # a lease nobody renews is free after this
HEARTBEAT_SECONDS = 30
DEBOUNCE_SECONDS = 2.0      # writes this close together are one edit
EDIT_GAP_SECONDS = 3.0      # the panel is edited at most this often
ALERT_GAP_SECONDS = 60.0    # at most one push alert a minute; items inside the window join the next
ALERT_LIMIT = 40            # a lock screen shows a line this long whole
ALERTS_KEY = "push-alerts"  # [{"id": message id, "until": epoch}]: short-lived messages to delete
RING_KEY = "ring-line"      # {"id": message id, "at": epoch, "items": [the notifications it still stands for]}
RING_OPENED_KEY = "ring-opened"   # {notification id: the ring (its pushed_at) after which it was opened}
RING_RENEW_SECONDS = 46 * 3600   # Telegram lets a bot delete its own message for 48 h
RING_RETRY_SECONDS = 60.0
# The buttons that name a run first: what they open is about that run (qpage:2 is a page, not run 2)
RUN_BUTTONS = {"chist", "cprog", "resend", "rerender", "newversion", "reject", "regen", "postreal", "promote", "pubok",
               "pubno", "retryreel", "retrypost", "simpub"}
RING_DONE = "✅ Opened or done"   # what a line that Telegram no longer deletes says instead
LAST_ALERT_KEY = "push-last"
NOTIFICATIONS = "notifications"
DASHBOARD = "dashboard"
SLOT_PREFIX = "layout:"
PROCESS_IDENTITY = f"{os.getpid()}-{int(time.time())}"
_PROCESS = None   # this process's creation identity (process_state.identity), read once at the first lease
NOTE_ACTIONS = {"n", "np", "nall", "nundo"}   # the notifications panel's own callbacks (telegram_ui.PANEL_KINDS)
PROGRESS_ACTIONS = {"pstop", "pkeep", "pstopok"}   # the progress panel's Cancel run and its confirmation
REAP_SECONDS = 60.0         # the reaper's round (design §7.4)
SYNC_SECONDS = 20.0         # the condition items are re-derived this often (notice_conditions)
REVIEWS_SECONDS = 3.0       # D-13: the home dashboard's Reviews (N) is checked this often (as the panel's edit gap)
HOME_IDLE_SECONDS = 15 * 60          # the dashboard goes back home after this without a tap (design §6.2)
HOME_IDLE_BUSY_SECONDS = 30 * 60     # ... and after this while typed input or a wizard is mid-step


def enabled() -> bool:
    return bool(getattr(config, "TELEGRAM_CLEAN_CHAT", False))


def stop_timers(timers: list, wait: float) -> list:
    """Cancels each timer, then waits (`wait` seconds in all) for those whose callback had already begun: cancel()
    does nothing to them, and a callback left in flight reached Telegram after the bot's drain. Returns the timers
    still running then. A stand-in timer (a test's, with no thread) and the calling thread's own are passed by."""
    deadline = time.monotonic() + max(0.0, wait)
    for timer in timers:
        cancel = getattr(timer, "cancel", None)
        if cancel:
            cancel()
    threads = [t for t in timers if isinstance(t, threading.Thread) and t is not threading.current_thread()]
    for timer in threads:
        if timer.is_alive():   # never one not started yet (it cannot be joined, and is cancelled: it does nothing)
            timer.join(max(0.0, deadline - time.monotonic()))
    return [t for t in threads if t.is_alive()]


# ------------------------------------------------------------------ the layout table
def slot(db, name: str) -> dict[str, Any] | None:
    card = db.get_telegram_card(SLOT_PREFIX + name) if hasattr(db, "get_telegram_card") else None
    return card if card and card.get("card_kind") == "layout" else None


def slot_message(db, name: str) -> int | None:
    card = slot(db, name)
    return int(card["message_id"]) if card and card.get("message_id") else None


def put_slot(db, name: str, message_id: int, sent_at: float | None = None, **extra: Any) -> None:
    payload = {"sent_at": time.time() if sent_at is None else sent_at, **extra}
    db.put_telegram_card(SLOT_PREFIX + name, 0, int(message_id), "layout", payload)


def drop_slot(db, name: str) -> None:
    db.delete_telegram_card(SLOT_PREFIX + name)


def panel_ids(db) -> set:
    """Every layout panel's message (what a clear or a sweep never deletes)."""
    out = set()
    for card in db.list_telegram_cards(topic_id=0, card_kind="layout") if hasattr(db, "list_telegram_cards") else []:
        if card.get("message_id"):
            out.add(int(card["message_id"]))
    from .review_panel import OPEN
    try:   # the open review's video, under the navigator
        video = (json.loads(db.get_setting(OPEN) or "{}") or {}).get("video")
    except (AttributeError, TypeError, ValueError):
        video = None
    return out | ({video} if isinstance(video, int) and video > 0 else set())


# ------------------------------------------------------------------ the renderer lease
def _lease(db) -> dict[str, Any]:
    try:
        value = json.loads(db.get_setting(LEASE_KEY) or "{}")
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def _holder_gone(lease: dict[str, Any]) -> bool:
    """Whether the process that holds the lease has ended (its pid dead, or reused by another process): a bot that
    was stopped without releasing it (a restart that kills it) held it for up to LEASE_SECONDS, and the new bot's
    first review-card tap drew nothing meanwhile (batch 2026-12-09). Unknown is alive: the lease is kept."""
    from .process_state import identity
    if not lease.get("pid") or lease.get("identity") in (None, "", "unknown"):
        # an older lease that recorded no process identity, or a holder that could not read its own: its time
        # decides, as before (any identity observed now would differ from "unknown" while the holder is alive)
        return False
    observed = identity(lease["pid"])
    return observed is None or observed not in (lease["identity"], "unknown")


def holder(db, now: float | None = None) -> str | None:
    """The identity of the live lease's holder, or None when nobody holds it (expired, or its process ended)."""
    lease = _lease(db)
    now = time.time() if now is None else now
    live = lease.get("owner") and float(lease.get("until", 0)) > now and not _holder_gone(lease)
    return lease.get("owner") if live else None


def acquire(db, owner: str = PROCESS_IDENTITY, seconds: float = LEASE_SECONDS, now: float | None = None) -> bool:
    """Takes or renews the lease when it is free, expired, held by a process that has ended, or already ours
    (compare and set on the stored value)."""
    global _PROCESS
    if _PROCESS is None:
        from .process_state import identity
        _PROCESS = identity(os.getpid()) or "unknown"
    now = time.time() if now is None else now
    raw = db.get_setting(LEASE_KEY)
    current = _lease(db)
    if (current.get("owner") not in (None, owner) and float(current.get("until", 0)) > now
            and not _holder_gone(current)):
        return False
    new = json.dumps({"owner": owner, "pid": os.getpid(), "identity": _PROCESS, "until": now + seconds})
    with db._conn() as conn:
        if raw is None:
            cur = conn.execute("INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
                               (LEASE_KEY, new))
        else:
            cur = conn.execute("UPDATE settings SET value = ?, updated_at = datetime('now') WHERE key = ? AND value = ?",
                               (new, LEASE_KEY, raw))
        return cur.rowcount == 1


def release(db, owner: str = PROCESS_IDENTITY) -> None:
    if _lease(db).get("owner") == owner:
        db.set_setting(LEASE_KEY, json.dumps({}))


# ------------------------------------------------------------------ the renderer
class Layout:
    """Draws the layout panels for one bot. Only the lease holder calls Telegram."""

    def __init__(self, bot, owner: str = PROCESS_IDENTITY):
        self.bot = bot
        self.db = bot.db
        self.owner = owner
        self._lock = threading.RLock()          # innermost (see the lock order above)
        self._opened_lock = threading.Lock()    # what the operator opened (ring_opened)
        self._inline = threading.local()        # D-13: a tick a sender runs in its own thread (kick, no renderer)
        self._rebuild_lock = threading.RLock()  # outermost: one ordered rebuild at a time
        self._rebuild_due = False                # the panel went missing while _lock was held
        self._drawn: dict[str, Any] = {}      # slot -> the (text, keyboard) last drawn
        self._rev_seen = -1
        self._rev_since = 0.0
        self._last_edit = 0.0
        self._held_until = 0.0
        self._heartbeat = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._later: Any | None = None   # a CLI process's one pending redraw
        self._synced = 0.0                 # when the condition items were last derived
        self._reviews_asked = 0.0          # when the card's number was last compared with the reviews waiting
        self._reviews_checked = 0.0        # when D-13 last checked the home dashboard's Reviews (N)
        self._reaped = 0.0                 # when the reaper last ran
        self._review_round = 0.0           # when the open review was last looked at
        self.clock = time.time
        self.timer = threading.Timer        # replaceable in tests
        self._timers: set = set()           # the timers started (debounced draw, alerts' deletion): drain cancels them

    # ---------------------------------------------------------- lease
    def is_renderer(self) -> bool:
        return holder(self.db, self.clock()) == self.owner

    def take(self, seconds: float = LEASE_SECONDS) -> bool:
        return acquire(self.db, self.owner, seconds, self.clock())

    def start(self) -> None:
        """The long-running bot's renderer thread: holds the lease and keeps the panel current. Its first round
        reconciles the layout with the chat (UI-01f, design §7.5, §13)."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._started = False
        self._thread = threading.Thread(target=self._loop, name="telegram-layout", daemon=True)
        self._thread.start()

    def halt(self) -> None:
        """Stops the renderer thread; it finishes its current pass first."""
        self._stop.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)

    def stop(self) -> None:
        """Stops the renderer thread and gives up the lease."""
        self.halt()
        self.release()

    def release(self) -> None:
        release(self.db, self.owner)

    def started(self) -> bool:
        """The renderer's start (design §7.3, §7.5, §13): the earlier layout migrated once, an interrupted rebuild
        finished, every panel checked and the missing or too-old ones posted again, then "back online"."""
        if not enabled() or not self.bot.is_configured() or not (self.is_renderer() or self.take()):
            return False
        last_poll = float(self.db.get_setting("telegram_last_poll") or 0) or None
        with self._rebuild_lock:   # outermost (lock order); a re-post takes the dashboard lock and _lock itself
            notes.apply_table(self.db)   # rc92: what an earlier release left open, as loud as its kind is now
            self.bot.review.start_up()   # rc93: an earlier release's review message goes; a review left open is left
            if self.repost.migrate() is None:
                self.repost.reconcile()
            self.repost.back(last_poll)
        self._started = True
        return True

    def _loop(self) -> None:
        while not self._stop.is_set() and not self._started:
            try:
                self.started()
            except Exception as e:  # noqa: BLE001 - the renderer goes on; the age rule repairs the layout later
                log.warning("Telegram layout start-up check failed: %s", e)
                self._started = True
            if not self._started:
                self._stop.wait(5.0)
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - the renderer never dies on one bad draw
                log.warning("Telegram layout tick failed: %s", e)
            self._stop.wait(1.0)

    def tick(self, force: bool = False) -> bool:
        """One pass: renew the lease, then draw what changed, ring what should ring and delete expired alerts.
        Returns whether this process is the renderer."""
        now = self.clock()
        if now - self._heartbeat >= HEARTBEAT_SECONDS or not self.is_renderer():
            if not self.take():
                return False
            self._heartbeat = now
        if not notes.checks(self.db):   # QF-188: a fresh pin is first drawn from a finished scan, not before one
            from . import notice_conditions
            self._synced = now
            try:
                notice_conditions.sync(self.db, now)
            except Exception as err:  # noqa: BLE001 - the pin is drawn regardless: it says the checks are incomplete
                log.warning("First condition scan failed: %s", err)
                notes.set_checks(self.db, False)   # and the next scan comes at the normal cadence, under _lock
        self.ensure(now)   # before _lock: a rebuild draws the dashboard (lock order)
        with self._lock:
            if force or now - self._synced >= SYNC_SECONDS or self._reviews_moved(now):
                self._synced = now
                from . import notice_conditions
                notice_conditions.sync(self.db, now)   # condition items follow the state (UI-01b)
                notes.expire(self.db, now, self._undo_live)   # info leaves after its day (UI-01g)
            if now - self._reaped >= REAP_SECONDS and hasattr(self.bot, "reap_progress_panels"):
                self._reaped = now
                self.bot.reap_progress_panels()   # UI-01c: a run that ended without its finisher
            snap = notes.snapshot(self.db)   # N2: the pin and the alert of one tick from one read of the runs
            self.draw_notifications(now, force=force, snap=snap)
            self.push(now, snap=snap)
            self.tend_ring(now, snap)
            self.delete_due_alerts(now)
        self.repair()
        self.tend_review(now)
        asked = getattr(self.bot, "draw_asked_dashboard", None)
        if callable(asked):
            asked()   # UI-01f: a dashboard another process asked for (only the renderer sends one), outside _lock
        retry_at = getattr(self.bot, "_counted_retry_at", None)
        if getattr(self.bot, "_counted_due", False) is True or (isinstance(retry_at, float) and now >= retry_at):
            # QF-115: the photo-set count the dashboard waited for (or its retry after a passing error), outside _lock
            self.bot.draw_counted_dashboard()
        self.draw_reviews(now, force)
        if enabled() and getattr(self, "_started", True):
            # UI-01f: the 30 h idle / 40 h forced re-post and the hourly gap sweep, outside _lock (a re-post takes
            # _rebuild_lock, then the dashboard lock, then _lock: the lock order)
            self.repost.tick(now)
            asked = getattr(self.bot, "_repost_if_asked", None)
            if callable(asked):
                asked()   # a dashboard re-post asked for under the dashboard lock and not run yet (path B)
        idle = getattr(self.bot, "dashboard_idle_tick", None)
        if callable(idle):
            idle(now)
        return True

    def tend_review(self, now: float) -> None:
        """rc93: the open review's round, outside _lock (it takes the locks from the first one on): what another process
        asked, each minute its pages and its Undo, and the next review's files sent ahead. Never in a sender's own
        thread."""
        review = getattr(self.bot, "review", None)
        if review is None or getattr(self._inline, "sender", False):
            return
        review.redraw_if_asked()
        if now - self._review_round >= REAP_SECONDS or review.follows_closely():
            self._review_round = now
            review.tick(now)
        if self._thread is not None:   # the long-running bot, never a command line
            review.upload_ahead(now)

    def draw_reviews(self, now: float, force: bool = False) -> None:
        """D-13: a review arrived or left: the home dashboard's Reviews (N), outside _lock, checked every
        REVIEWS_SECONDS (or on a forced tick), not on every 1-second tick: a check reads a setting and counts the
        reviews (two connections). Never in a sender's own thread (kick drawing its item inline): the sender is not
        held up by a dashboard draw, and the renderer's next check draws it."""
        reviews = getattr(self.bot, "draw_reviews_dashboard", None)
        if not callable(reviews) or getattr(self._inline, "sender", False):
            return
        if not force and now - self._reviews_checked < REVIEWS_SECONDS:
            return
        self._reviews_checked = now
        reviews(now)

    def _reviews_moved(self, now: float) -> bool:
        """rc93: a review came or left: the card counts it with Home, not up to 20 seconds later."""
        if now - self._reviews_asked < REVIEWS_SECONDS:
            return False
        self._reviews_asked = now
        return notes.reviews_moved(self.db)

    def _undo_live(self, item: dict[str, Any]) -> bool:
        """Whether an info item still offers an Undo with time left (an Approve's, until 15 minutes before its
        slot: review_panel.undo_until): it then stays past its day in the panel, as its text promises "Undo until"
        (UI-01g). Reads the database only; takes no lock."""
        key = str(item.get("dedupe_key") or "")
        if not key.startswith(("posted:", "rejected:")) or not any(
                str(a.get("callback_data", "")).startswith("rvua:") for a in item.get("actions") or []):
            return False
        until = self.bot.review.undo_until(key.partition(":")[2])
        return bool(until and self.clock() < until)

    def kick(self) -> None:
        """A sender wrote an item. The renderer's own thread draws it on its tick (debounced); another holder of
        the lease draws it in its process. With no holder (a CLI process alone) this process draws it: now, or
        once the 3-second edit gap has passed, so a burst of notices is still one edit."""
        if not self.bot.is_configured() or (self._thread and self._thread.is_alive()):
            return
        other = holder(self.db, self.clock())
        if other and other != self.owner:
            return
        wait = EDIT_GAP_SECONDS - (self.clock() - self._last_edit)
        if wait <= 0:
            self._kick_now()
        elif self._later is None:
            self._later = timer = self.timer(wait + 0.05, self._kick_later)
            timer.daemon = True
            self._timers.add(timer)   # before it starts, and until its draw is over: cancel_timers waits for it
            timer.start()

    def _kick_later(self) -> None:
        """The debounced draw's timer: nothing once cancel_timers ran (a drain), as a cancelled timer that had
        already started its callback; the next tick draws it then. It stays in _timers while it draws."""
        timer = self._later
        if timer is None:
            return
        try:
            self._kick_now()
        finally:
            self._timers.discard(timer)

    def _kick_now(self) -> None:
        self._later = None
        self._inline.sender = True
        try:
            self.tick(force=True)
        except Exception as e:  # noqa: BLE001 - a notice never breaks the run that sent it
            log.warning("Could not draw the notifications panel: %s", e)
        finally:
            self._inline.sender = False

    # ---------------------------------------------------------- the notifications panel
    def renders_here(self) -> bool:
        """Whether this process may send the panels: it holds the renderer lease, or takes it because nobody does
        (a CLI process alone). Only the renderer ever sends a panel (design §5.4)."""
        return self.is_renderer() or self.take()

    def ensure(self, now: float | None = None) -> int | None:
        """The notifications panel exists, pinned, above the dashboard. When it is missing, the renderer sends it
        and then the panels below it again under it (the ordered rebuild: layout_repost with the clean chat on),
        deleting the old copies: the order holds. Another process leaves it to the renderer and returns None. Never
        call it holding _dashboard_lock or _lock."""
        mid = slot_message(self.db, NOTIFICATIONS)
        if mid or not self.renders_here():
            return mid
        with self._rebuild_lock:
            return slot_message(self.db, NOTIFICATIONS) or self._rebuild(NOTIFICATIONS)

    @property
    def repost(self):
        """The ordered rebuild, the reconcile, the gap sweep and the migration (layout_repost, UI-01f)."""
        if getattr(self, "_repost", None) is None:
            from .layout_repost import Repost
            self._repost = Repost(self)
        return self._repost

    def rebuild(self, from_slot: str = NOTIFICATIONS, urgent: bool = False) -> int | None:
        """Sends the panels from `from_slot` down again, in order, then deletes the old copies (design §5.2).
        The old copies stay on screen until every new one is sent, so the chat is never empty. Renderer only;
        never call it holding _dashboard_lock or _lock. With the clean chat on it is the whole layout's re-post
        (layout_repost: the dashboard, progress and review panels too; the dashboard's copy is sent there, under
        the dashboard lock, never through show_dashboard). `urgent` (the operator's /start, /clear) does not wait
        out a failed re-post's back-off."""
        if not self.renders_here():
            return None
        with self._rebuild_lock:
            return self._rebuild(from_slot, urgent)

    def _rebuild(self, from_slot: str, urgent: bool = False) -> int | None:
        if enabled():
            sent = self.repost.rebuild(from_slot, urgent=urgent)
            return slot_message(self.db, NOTIFICATIONS) if sent is not None else None
        old_notes = slot_message(self.db, NOTIFICATIONS)
        new_notes = old_notes
        if from_slot == NOTIFICATIONS:
            with self._lock:   # only while the panel itself is written (lock order)
                text, rows = notes.render(self.db, self.clock(), self._run_key, tag=self._tag())
                new_notes = self._send(text, rows)
                if not new_notes:
                    return None
                put_slot(self.db, NOTIFICATIONS, new_notes, self.clock())
                self._drawn[NOTIFICATIONS] = (text, rows)
                self._pin(new_notes)
        # The dashboard goes below: a fresh copy under the panel, the old one deleted by show_dashboard. _lock is
        # not held here: show_dashboard takes _dashboard_lock.
        if self.bot.db.get_setting("telegram_dashboard_id"):
            try:
                self.bot.show_dashboard(fresh=True, rebuild=True)
            except Exception as e:  # noqa: BLE001 - the panel above is already drawn
                log.warning("Could not re-send the dashboard under the notifications panel: %s", e)
        if old_notes and old_notes != new_notes:
            self.bot.delete_message(old_notes)
        return new_notes

    def repair(self) -> int | None:
        """Re-posts the panel in order when an edit found it gone (outside _lock: lock order)."""
        if not self._rebuild_due:
            return None
        self._rebuild_due = False
        return self.ensure()

    def redraw(self) -> bool:
        """Draws the panel now (a tap on it), under _lock as the renderer's tick does, so two edits never race
        and an older render never lands last; a panel found gone is posted again after the lock is released."""
        with self._lock:
            drawn = self.draw_notifications(force=True)
        self.repair()
        return drawn

    def _tag(self) -> str:
        """Which bot this is ("🔴 LIVE", "🧪 TEST"), from the token it uses; "" while that is neither bot's."""
        from .bot_identity import tag
        return tag(getattr(self.bot, "bot_token", None))

    def _run_key(self, run_id: str) -> str:
        try:
            return self.db.run_key(run_id)
        except Exception:  # noqa: BLE001 - a run the database no longer has keeps its id
            return run_id

    def _markup(self, rows: list[list[dict[str, str]]]) -> str:
        return json.dumps({"inline_keyboard": rows})

    def _send(self, text: str, rows) -> int | None:
        data = {"chat_id": self.bot.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true",
                "disable_notification": "true", "reply_markup": self._markup(rows)}
        try:
            result = self.bot._api("sendMessage", data=data)
        except RuntimeError as e:
            if "can't parse entities" not in str(e).lower():
                log.warning("Could not send the notifications panel: %s", e)
                return None
            data.pop("parse_mode")
            data["text"] = notes.plain(text)
            log.warning("Notifications panel sent as plain text: %s", e)
            result = self.bot._api("sendMessage", data=data)
        return result.get("message_id") if isinstance(result, dict) else None

    def _pin(self, message_id: int) -> None:
        try:
            self.bot._api("pinChatMessage", data={"chat_id": self.bot.chat_id, "message_id": message_id,
                                                  "disable_notification": "true"})
        except Exception as e:  # noqa: BLE001 - an unpinned panel is still the first message
            log.warning("Could not pin the notifications panel: %s", e)

    def draw_notifications(self, now: float | None = None, force: bool = False,
                           snap: dict | None = None) -> bool:
        """Edits the panel to its current content: debounced 2 s after a write, at most one edit every 3 s, and
        not at all while Telegram holds edits (429). Back to the default view (the top entry open) after 2 minutes
        without a tap, or at once when a Needs-you item arrives while a list is shown (an item opened is not moved).
        An edit never rings (editMessageText has no notification)."""
        now = self.clock() if now is None else now
        mid = slot_message(self.db, NOTIFICATIONS)
        if not mid or now < self._held_until:
            return False
        rev = notes.revision(self.db)
        if rev != self._rev_seen:
            self._rev_seen, self._rev_since = rev, now
        state = notes.view(self.db)
        if snap is None:   # L2: one read of the runs and slots for the count and the draw alike (N2: the tick's)
            snap = notes.snapshot(self.db)
        needs = notes.needs_count(self.db, now, snap=snap)
        seen = int(self.db.get_setting(notes.SEEN_NEEDS_KEY) or 0)
        if needs != seen:
            self.db.set_setting(notes.SEEN_NEEDS_KEY, str(needs))
            if needs > seen and not state.get("item") and not state.get("group") and not notes.is_home(state):
                notes.set_view(self.db, tapped=float(state.get("tapped") or now))
                state = notes.view(self.db)
        if not notes.is_home(state) and now - float(state.get("tapped") or 0) >= notes.RETURN_SECONDS:
            notes.set_view(self.db, tapped=now)
        if not force and (now - self._rev_since < DEBOUNCE_SECONDS or now - self._last_edit < EDIT_GAP_SECONDS):
            return False   # still settling (ten writes in a second are one edit), or edited a moment ago
        text, rows = notes.render(self.db, now, self._run_key, snap=snap, tag=self._tag())
        drawn = self._drawn.get(NOTIFICATIONS)
        if drawn == (text, rows):
            return False
        return self._edit(mid, text, rows, now)

    def _edit(self, mid: int, text: str, rows, now: float) -> bool:
        from .telegram_bot import TelegramRateLimited
        data = {"chat_id": self.bot.chat_id, "message_id": mid, "text": text, "parse_mode": "HTML",
                "disable_web_page_preview": "true", "reply_markup": self._markup(rows)}
        try:
            self.bot._api("editMessageText", data=data)
        except TelegramRateLimited as e:
            self._held_until = now + float(e.retry_after)
            return False
        except RuntimeError as e:
            reason = str(e).lower()
            if "message to edit not found" in reason or "message_id_invalid" in reason:
                log.warning("The notifications panel is gone (%s); posting it again in order.", e)
                drop_slot(self.db, NOTIFICATIONS)
                self._rebuild_due = True   # posted again once _lock is released (lock order)
                return True
            if "can't parse entities" in reason:
                log.warning("Notifications panel drawn as plain text: %s", e)
                data.pop("parse_mode")
                data["text"] = notes.plain(text)
                self.bot._api("editMessageText", data=data)
            else:
                log.warning("Could not draw the notifications panel: %s", e)
                return False
        self._drawn[NOTIFICATIONS] = (text, rows)
        self._last_edit = now
        return True

    # ---------------------------------------------------------- push alerts
    def push(self, now: float | None = None, snap: dict | None = None) -> int | None:
        """Sends the one-line alert for the items waiting to ring, at most one a minute (design §9)."""
        now = self.clock() if now is None else now
        if snap is None:   # L2: the alert's items and its count from one read of the runs (N2: the tick's)
            snap = notes.snapshot(self.db)
        waiting = notes.pending_pushes(self.db, snap)
        if not waiting or now - float(self.db.get_setting(LAST_ALERT_KEY) or 0) < ALERT_GAP_SECONDS:
            return None
        standing = [i for i in self._ring_items(snap, now) if i["id"] not in {w["id"] for w in waiting}]
        old = self._ring()
        mid = self._send_ring(alert_text(waiting, len(standing)), [i["id"] for i in standing + waiting], now,
                              rang=[i["id"] for i in waiting])
        if mid is None:
            return None
        notes.clear_pushes(self.db, [i["id"] for i in waiting])
        with self._opened_lock:   # it rings again (a reminder too): what was opened before counts no more
            rung = {str(i["id"]) for i in waiting}
            self.db.set_setting(RING_OPENED_KEY, json.dumps({k: v for k, v in self._opened().items() if k not in rung}))
        self.db.set_setting(LAST_ALERT_KEY, str(now))
        self._drop_line(old.get("id"), now)   # the newer line names what the old one still stood for
        return mid

    def _ring(self) -> dict[str, Any]:
        try:
            value = json.loads(self.db.get_setting(RING_KEY) or "{}")
        except ValueError:
            value = {}
        return value if isinstance(value, dict) else {}

    def _ring_items(self, snap: dict | None, now: float) -> list[dict[str, Any]]:
        """The matters the ring line still stands for: open, needing you, not put aside with Later, not replaced by a
        newer run, and not opened since they rang (ring_opened)."""
        ids = self._ring().get("items") or []
        if not ids:
            return []
        snap, opened = snap or notes.snapshot(self.db), self._opened()
        return [i for i in notes.open_items(self.db) if i["id"] in ids and (
                    i["section"] == notes.NEEDS
                    or i["dedupe_key"].startswith(notes.CONDITION_PREFIX + notes.NOT_APPROVABLE))
                and not float(i.get("parked_until") or 0) > now and not notes.replaced_by(i, snap)
                and opened.get(str(i["id"])) != i["pushed_at"]]

    def ring_line(self) -> int | None:
        """The ring line in the chat while a matter of it is open: /clear leaves it."""
        return self._ring().get("id") if self._ring_items(None, self.clock()) else None

    def _opened(self) -> dict[str, Any]:
        try:
            value = json.loads(self.db.get_setting(RING_OPENED_KEY) or "{}")
        except ValueError:
            value = {}
        return value if isinstance(value, dict) else {}

    def _send_ring(self, line: str, items: list[int], now: float, silent: bool = False,
                   rang: list[int] | None = None) -> int | None:
        text = f"{self._tag()} · {line}" if self._tag() else line   # the lock screen says which bot rings
        data = {"chat_id": self.bot.chat_id, "text": text, "disable_web_page_preview": "true"}
        if button := self._ring_button(items):
            data["reply_markup"] = self._markup(button)
        try:
            result = self.bot._api("sendMessage", data=data | ({"disable_notification": "true"} if silent else {}))
        except Exception as e:  # noqa: BLE001 - the pinned card still shows the item
            log.warning("Could not send the ring line: %s", e)
            return None
        mid = result.get("message_id") if isinstance(result, dict) else None
        if not mid:
            return None
        self.db.set_setting(RING_KEY, json.dumps({"id": int(mid), "at": now, "items": items, "rang": rang or []}))
        # kept from the gap sweep; and a release before this one deletes it then, after a step back
        with self._lock:
            due = self._due_alerts() + [{"id": int(mid), "until": now + RING_RENEW_SECONDS + 3600, "ring": True}]
            self.db.set_setting(ALERTS_KEY, json.dumps(due))
        return int(mid)

    def _ring_button(self, items: list[int]) -> list[list[dict[str, str]]]:
        """rc93: from the ring line to the open review is one tap, also when something else rang after it."""
        from .review_panel import CLOSING
        try:
            closing = json.loads(self.db.get_setting(CLOSING) or "{}")
        except ValueError:
            closing = {}
        for item in notes.open_items(self.db):
            if item["id"] in items and closing.get("line") and item.get("alert") == closing["line"]:
                return [[closing["button"]]]   # the reminder opens the review it names, whatever its number
            for action in (item.get("actions") or []) if item["id"] in items else []:
                if str(action.get("callback_data", "")).startswith("rvshow:"):
                    return [[action]]
        return []

    def _take_down(self, mid: int | None) -> bool:
        """Takes a ring line out of the chat. One that Telegram no longer deletes (older than 48 hours) is changed to a
        quiet word instead. False: neither could be done now, so it is asked again."""
        from .telegram_bot import TelegramTransient
        if not mid:
            return True
        try:
            self.bot._api("deleteMessage", data={"chat_id": self.bot.chat_id, "message_id": int(mid)})
        except Exception as e:  # noqa: BLE001 - a line left in the chat never stops the renderer
            if isinstance(e, TelegramTransient) or "rate-limited" in str(e):
                return False
            if "not found" not in str(e).lower():
                try:
                    self.bot._api("editMessageText", data={"chat_id": self.bot.chat_id, "message_id": int(mid),
                                                           "text": RING_DONE})
                except Exception as again:  # noqa: BLE001 - gone, or not to be changed either: nothing more to do
                    log.info("The ring line %s could not be taken away: %s; %s", mid, e, again)
        self.db.set_setting(ALERTS_KEY, json.dumps([a for a in self._due_alerts() if a["id"] != int(mid)]))
        return True

    def _drop_line(self, mid: int | None, now: float) -> None:
        """Takes a ring line down; one that Telegram did not take now is tried again each minute (delete_due_alerts),
        also after a restart."""
        if mid and not self._take_down(mid):
            with self._lock:
                others = [a for a in self._due_alerts() if a["id"] != int(mid)]
                self.db.set_setting(ALERTS_KEY, json.dumps(
                    others + [{"id": int(mid), "until": now + RING_RETRY_SECONDS, "ring": True}]))

    def tend_ring(self, now: float, snap: dict | None = None) -> None:
        """Every tick: the ring line goes when none of its matters waits any more, names what is left when some do, and
        is sent again without a sound before it is too old to be deleted."""
        ring = self._ring()
        if not ring.get("id") or now < float(ring.get("retry") or 0):
            return
        live = self._ring_items(snap, now)
        ids = [i["id"] for i in live]
        rang, opened = ring.get("rang", ids), self._opened()
        # rc97: what this line rang for was opened: it goes, and no older matter takes it over. One matter rings once: a
        # failure of 07:20 stood again under the time of each review that rang after it. It waits on the pinned card
        seen = not set(ids) & set(rang) and any(str(i) in opened for i in rang)
        if not live or seen:
            self.db.set_setting(RING_KEY, "")
            self._drop_line(ring["id"], now)
            return
        newest = max(live, key=lambda i: (float(i["pushed_at"] or 0), i["id"]))
        # what it rang for ended by itself, unseen: the older one is named with the time it rang
        renew = now - float(ring.get("at") or now) >= RING_RENEW_SECONDS
        older = renew or newest["id"] not in rang
        line = alert_text([newest], len(live) - 1, float(newest["pushed_at"] or 0) if older else None)
        if renew:
            if self._send_ring(line, ids, now, silent=True):
                self._drop_line(ring["id"], now)
            else:
                self.db.set_setting(RING_KEY, json.dumps({**ring, "retry": now + RING_RETRY_SECONDS}))
        elif set(ids) != set(ring.get("items") or []):
            try:   # an edit does not ring
                button = self._ring_button(ids)
                self.bot._api("editMessageText", data={
                    "chat_id": self.bot.chat_id, "message_id": int(ring["id"]), "disable_web_page_preview": "true",
                    "text": f"{self._tag()} · {line}" if self._tag() else line,
                    **({"reply_markup": self._markup(button)} if button else {})})
                self.db.set_setting(RING_KEY, json.dumps(
                    {"id": ring["id"], "at": ring.get("at"), "items": ids, "rang": rang}))
            except Exception as e:  # noqa: BLE001 - it still names one too many; the next try corrects it
                log.debug("The ring line was not corrected: %s", e)
                self.db.set_setting(RING_KEY, json.dumps({**ring, "retry": now + RING_RETRY_SECONDS}))

    def ring_opened(self, data: str) -> None:
        """A tap or a typed command opened something: the matters it is about are taken off the ring line, which goes
        at the next tick once none is left. A matter is opened by its own line on the pinned card, by a button it
        carries wherever that button stands (Home, the navigator), by any button that names its run, and a waiting
        review by any button of the reviews."""
        ids = self._ring().get("items") or []
        if not ids:
            return
        action, _, rest = data.partition(":")
        first = rest.partition(":")[0]
        from .review_panel import REVIEW_ACTIONS
        reviews = action in REVIEW_ACTIONS or action.startswith("rv") or action in ("creviews", "v2.older", "approve")

        def about(item: dict[str, Any]) -> bool:
            if action == "n":
                return first == str(item["id"])
            if data in {a.get("callback_data") for a in item.get("actions") or []}:
                return True
            if reviews and item["dedupe_key"] == notes.REVIEWS_KEY:
                return True
            return (reviews or action in RUN_BUTTONS) and bool(item.get("run_id")) and (
                first == str(self.db.run_key(item["run_id"])))
        with self._opened_lock:   # its own: the renderer's lock is held while Telegram answers, and a tap never waits
            opened = {str(i["id"]): i["pushed_at"] for i in notes.open_items(self.db) if i["id"] in ids and about(i)}
            if opened:
                kept = list({**self._opened(), **opened}.items())[-50:]
                self.db.set_setting(RING_OPENED_KEY, json.dumps(dict(kept)))

    def cancel_timers(self, wait: float = 5.0) -> list:
        """The bot's drain (shutdown): the debounced draw and the alerts' deletion timers are cancelled; what they
        would have done is done by the next tick (an alert left in the chat is deleted when its time is due). A
        timer whose callback already began cannot be cancelled: it is waited for (`wait` seconds in all), and the
        timers it started meanwhile are cancelled too. Returns the timers still running then."""
        deadline, running = time.monotonic() + max(0.0, wait), []
        while True:
            timers, self._timers, self._later = self._timers, set(), None
            if not timers:
                return running
            running += stop_timers(list(timers), deadline - time.monotonic())

    def keep_until(self, message_id: int, until: float) -> None:
        """A short-lived message of the bot's own (Edit text's full caption, QF-175): kept from the gap sweep and
        deleted at `until` by the tick, as a push alert is."""
        with self._lock:
            due = self._due_alerts() + [{"id": int(message_id), "until": float(until)}]
            self.db.set_setting(ALERTS_KEY, json.dumps(due))

    def _due_alerts(self) -> list[dict[str, Any]]:
        try:
            value = json.loads(self.db.get_setting(ALERTS_KEY) or "[]")
        except ValueError:
            value = []
        return [v for v in value if isinstance(v, dict) and v.get("id")]

    def delete_due_alerts(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        alerts = self._due_alerts()
        due = [a for a in alerts if float(a.get("until", 0)) <= now]
        if not due:
            return 0
        for alert in due:
            if alert.get("ring"):
                self._drop_line(alert["id"], now)
            else:
                self.bot.delete_message(int(alert["id"]))   # "not found" is success: it is gone either way
        gone = [a for a in due if not a.get("ring")]
        self.db.set_setting(ALERTS_KEY, json.dumps([a for a in self._due_alerts() if a not in gone]))
        return len(due)


def alert_text(waiting: list[dict[str, Any]], more: int = 0, rang: float | None = None) -> str:
    """One line of at most 40 characters: '🔔 Render failed · Göbekli Tepe'. For several, the newest and how many others
    wait: '🔔 Review waiting · Aswan, and 1 more' (`more`: those that already stood in the chat's line). `rang`: when it
    rang, for a line that is newer: '🔔 07:20 · Production failed · Petra' (on another day, that day: 'Fri')."""
    newest = max(waiting, key=lambda i: (float(i["updated_at"]), i["id"]))
    more += len(waiting) - 1
    line = newest.get("alert") or newest["title"] + (f" · {newest['subject']}" if newest.get("subject") else "")
    if rang and not line.startswith("⏰ "):   # a reminder names its own time
        from .local_time import local, show
        at = datetime.fromtimestamp(rang, UTC)
        when = show(at, "%H:%M" if local(at).date() == local().date() else "%a")
        line = f"{when} · {line}"
        if more and " · " in line.removeprefix(f"{when} · "):   # no room for its name too: the pinned card has it
            line = line.rpartition(" · ")[0]
    lead = "" if line.startswith("⏰ ") else "🔔 "   # the review reminder: "⏰ Review closes 16:40 · <title>"
    tail = f", and {more} more" if more else ""
    head, dot, name = line.rpartition(" · ")
    room = ALERT_LIMIT - len(lead) - len(tail)
    if dot and len(line) > room > len(head) + 11:   # rc93: the name is what tells it apart: shortened, never cut away
        line = head + dot + name_within(name, room - len(head) - 3)
    elif dot and len(line) > room and newest.get("subject") and not rang:   # its short kind, so that the name stays
        kind = notes.kind_word(newest)
        line = f"{kind[:1].upper()}{kind[1:]} · {name_within(name, max(8, room - len(kind) - 3))}"
    return lead + notes.clip(line, ALERT_LIMIT - len(lead) - len(tail)) + tail
