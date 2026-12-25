"""
src/layout_repost.py
====================
The clean chat's layout over time (UI-01f, design docs/design/telegram-clean-chat-2026-11-11.md §5.2, §5.3, §5.5,
§6.3 path B, §7.2, §7.3, §7.5, §13; mock-up 13): Telegram lets a bot delete only messages younger than 48 hours, so
the layout is posted again, in order, before then, and nothing else stays in the chat.

- **The ordered rebuild** (one routine, every cause): every panel at or below `from_slot` (notifications, dashboard,
  the progress panels oldest first, the review panel) is sent again silently, top to bottom; each new copy is
  recorded in its row's "next" field before the following one is sent. Then every row is swapped to its new copy in
  one transaction, the old copies are deleted in one call and the gap sweep runs. The notifications copy is pinned
  again (its "pinned" service line is deleted when its update arrives). The review copy is sent from its file ids:
  nothing is uploaded again. A tap on an old copy is mapped to the new one (the alias table, kept in the database).
- **Interrupted**: a process that dies mid-rebuild leaves "next" fields; the next renderer deletes those copies and
  starts again, so no duplicate survives.
- **When**: at the first idle moment after the oldest panel is LAYOUT_REPOST_IDLE_HOURS (30) old (no tap or message
  for LAYOUT_IDLE_MINUTES, no input waiting, no review page opened in the last 5 minutes), forced at
  LAYOUT_REPOST_FORCE_HOURS (40); at /start and /clear; when a panel is found missing; when the dashboard leaves a
  media screen (path B); at start (reconcile).
- **The gap sweep** deletes every message between the oldest panel and the newest id seen that is not a panel, an
  alert still due, or a message received in the last 30 s (at most 1,000 ids, in calls of 100), after each rebuild
  and every hour.
- **A re-post that fails** (a copy refused, Telegram's flood control) deletes the copies it sent, keeps the old
  layout and waits before the next automatic try: Telegram's retry_after, else 1, 2, 4, 8, then every 15 minutes;
  it is logged once, and after 3 failures in a row one Needs-you item says so (closed once a re-post works). /start
  and /clear (the operator asking) skip the wait, never Telegram's. A review panel whose pager is empty is closed,
  not copied.
- **A copy that cannot be deleted** (over 48 h, after a long outage) is edited once to a quiet line with no buttons
  and recorded as stuck, so it is never edited again.
- **Migration**: the first start of this build deletes every known message of the earlier layout (alerts, review
  cards and albums, notices, cards) and sweeps 1,000 ids down from the new layout; reviews waiting are delivered into
  the review panel; if old messages remain that the bot cannot remove, one info item says how to clear them.

Lock order (telegram_layout's one order: Layout._rebuild_lock -> the bot's _dashboard_lock -> Layout._lock -> the
review panel's lock): only the renderer sends layout messages (the lease). A rebuild takes the three layout locks in
that order and holds them until its old copies are deleted, so no dashboard draw, notifications edit or second
rebuild lands on a copy being replaced; it never calls the bot's show_dashboard (it sends the dashboard's copy
itself) and is never started by code holding _dashboard_lock or Layout._lock (the renderer's tick runs the age rule
after releasing Layout._lock; a dashboard that needs a re-post asks for it once its lock is released).
"""
from __future__ import annotations

import contextlib
import html
import json
import logging
import time
from typing import Any

from . import config

log = logging.getLogger(__name__)

ALIASES_KEY = "panel-aliases"            # {old message id: new message id}: taps on an old copy act on the new
STUCK_KEY = "panel-stuck"                # old copies the bot could not delete (tombstoned, never edited again)
NEWEST_KEY = "layout-newest-id"          # the newest message id seen in the chat (sent or received)
SWEPT_KEY = "layout-swept-at"
SWEPT_UPTO_KEY = "layout-swept-upto"   # the newest id the last sweep reached
MIGRATED_KEY = "layout-migrated"         # set once the earlier layout's messages have been cleaned (§13)
STOPPED_KEY = "service-stopped"          # {"at": epoch, "planned": true}: a clean stop, for the "back" item
# "Back online" after an unplanned outage asks for this look; the request is carried through a later clean stop
# and start until it is answered (UI-01g)
OUTAGE_STILL = ("Still to check after the earlier outage: 🗓️ Posting and 📜 History, for a run the schedule may "
                "have missed.")
OUTAGE_ACTIONS = [{"text": "🗓️ Posting", "callback_data": "cposts:"}]
SEND_GAP_SECONDS = 1.1                   # one send per 1.1 s (F10)
SWEEP_SECONDS = 3600.0
SWEEP_LIMIT = 1000
RECENT_SECONDS = 30.0                    # a message received this recently may still be being read
REVIEW_LOOK_SECONDS = 300.0              # a review page opened this recently means someone is looking
STUCK_TEXT = "This old panel can't be removed by the bot. Long-press › Delete to clear it."
OLD_MESSAGES_TEXT = ("Older messages can't be removed by the bot. To tidy them once: chat menu › Clear history "
                     "(tick ‘Also delete for the bot’), then send /start.")
ALIAS_LIMIT = 200
# The earlier chat's headings of a notice that needed the operator: at the migration such a notice becomes a
# Needs-you item before its message is deleted (design §13, "Needs you never lost"). Every heading mark of a Needs-you
# sender (section or group "needs" in main.py and src/) is here: tests/test_ui01f_repost.py scans for them.
NEEDS_MARKS = ("❌", "⚠️", "⚠", "💥", "🩺", "⏰", "⌛", "⛔", "🚫", "🔴", "🆘", "❓",
               "🛑", "⏱", "🗄", "🧾", "🔁", "📭", "🏛", "🖼", "⏳", "💽")
# Headings only informational senders use (digests, receipts, a run started, posted, scheduled, stopped, back): a
# persistent notice is Needs you unless its mark is one of these; a transient one is Needs you only by NEEDS_MARKS
# (the earlier chat gave every Needs-you notice without buttons a 6 h life, and info ones too).
INFO_MARKS = ("✅", "📮", "📊", "📦", "⚖", "🔄", "🔎", "▶", "🗓", "📜", "🔑", "🧹", "⏸", "⏹", "🎬", "🟢", "📝", "⚡")
RETRY_KEY = "layout-repost-retry"        # a re-post that failed: {"fails", "until", "limited", "reason", "said"}
RETRY_STEPS = (60.0, 120.0, 240.0, 480.0, 900.0)   # its back-off: 1, 2, 4, 8, then every 15 minutes
RETRY_SAY_AFTER = 3                      # failures in a row before one Needs-you item says so
RETRY_ITEM_KEY = "layout-repost"


def needs_you(emoji: str, persistent: bool) -> bool:
    """An earlier-chat notice's place at the migration (§13): Needs you when its heading carries a failure or warning
    mark (NEEDS_MARKS); else info when its mark is an informational sender's (INFO_MARKS); else Needs you when it was
    persistent (it carried buttons: it asked for an action), info when transient. Never a Needs-you notice silenced."""
    mark = (emoji or "").strip()
    if mark.startswith(NEEDS_MARKS):
        return True
    if mark.startswith(INFO_MARKS):
        return False
    return bool(persistent)


MANAGED_STOP_FILE = "managed-stop.json"   # under LOG_DIR, unless the launcher names it (RELIC_STOP_RECEIPT)
MANAGED_STOP_BEFORE = 120.0              # a stop receipt may predate the last recorded poll by this much (clocks)
MANAGED_STOP_AFTER = 600.0               # and follow it by at most this much (polls are recorded every minute)
# The stop actions that write a receipt, as the receipt names them, and how the "Back online" item says each
MANAGED_STOP_ACTIONS = {"windows_runtime Stop": "scripts/windows_runtime.ps1 -Action Stop",
                        "stop": "the launcher's stop request", "release hold": "the release deployer's hold"}


def managed_stop_receipt():
    """The file a launcher writes when it stops the worker on request: scripts/windows_runtime.ps1 -Action Stop
    (development) and deployment/windows/runtime/Start-ContentVmWorkload.ps1 on its stop file or a release hold
    (production, which names it in RELIC_STOP_RECEIPT). Both end the worker tree with taskkill /F, so the bot's own
    clean-stop record (stopping(), on SIGINT/SystemExit) is never written by them."""
    import os
    from pathlib import Path
    return Path(os.environ.get("RELIC_STOP_RECEIPT") or Path(config.LOG_DIR) / MANAGED_STOP_FILE)


def managed_stop(since: float, now: float) -> dict[str, Any] | None:
    """The managed stop that ended the last run, or None: a stop receipt ({"at_unix": epoch seconds, "action": one of
    MANAGED_STOP_ACTIONS}) dated from MANAGED_STOP_BEFORE before the last recorded poll (`since`) to MANAGED_STOP_AFTER
    after it, and not in the future. Returns {"action": its words, "at": epoch}. The receipt is read once and removed:
    a later crash is never taken for a managed stop. A missing, unreadable or out-of-window receipt, or one that names
    no stop action, is no managed stop (the outage is reported as before)."""
    path = managed_stop_receipt()
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    try:
        path.unlink()
    except OSError as e:
        log.warning("Managed-stop receipt %s not removed: %s", path.name, e)
    try:
        record = json.loads(raw.decode("utf-8-sig"))
        at = float(record.get("at_unix"))
        action = MANAGED_STOP_ACTIONS.get(str(record.get("action") or ""))
    except (ValueError, TypeError, AttributeError, UnicodeDecodeError):
        log.warning("Managed-stop receipt %s unreadable: ignored", path.name)
        return None
    if action is None:
        log.warning("Managed-stop receipt %s names no stop action: ignored", path.name)
        return None
    if not (since and since - MANAGED_STOP_BEFORE <= at <= since + MANAGED_STOP_AFTER and at <= now + 60):
        log.info("Managed-stop receipt dated %.0f does not follow the last poll %.0f: not taken as this stop", at,
                 since)
        return None
    return {"action": action, "at": at}


def _managed_words(managed: dict[str, Any], since: float) -> str:
    """What a managed stop's "Back online" says: who stopped it, never that it shut down cleanly (the launcher ends
    the worker without a signal), and that it had stopped answering first when its last poll was well before the stop
    (a hung worker the operator stopped)."""
    from .local_time import show
    words = f" Stopped by the operator ({managed['action']})."
    if managed["at"] - since > MANAGED_STOP_BEFORE:
        words += f" It had not answered since {show(since, '%H:%M %Z')}, before that stop."
    return words


def _json(db, key: str, default):
    try:
        value = json.loads(db.get_setting(key) or "null")
    except ValueError:
        value = None
    return default if value is None else value


def chat_scope(bot) -> str:
    """"<bot id>:<chat id>": the chat a cursor belongs to. Message ids count per chat, so a cursor read in another
    chat, or by another bot, is no bound for this one (QF-177)."""
    return f"{str(getattr(bot, 'bot_token', '') or '').split(':', 1)[0]}:{getattr(bot, 'chat_id', '')}"


def cursor_key(base: str, scope: str) -> str:
    return f"{base}:{scope}"


def seen(db, message_id: Any, scope: str) -> None:
    """Records the newest message id seen in this bot's chat (`scope`, chat_scope): the gap sweep's upper bound."""
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return
    key = cursor_key(NEWEST_KEY, scope)
    if mid > int(db.get_setting(key) or 0):
        db.set_setting(key, str(mid))


def aliases(db) -> dict[int, int]:
    return {int(k): int(v) for k, v in (_json(db, ALIASES_KEY, {}) or {}).items()}


def _rows(db) -> list[dict[str, Any]]:
    from .telegram_layout import SLOT_PREFIX
    out = []
    for card in db.list_telegram_cards(topic_id=0, card_kind="layout"):
        name = str(card.get("card_id", "")).removeprefix(SLOT_PREFIX)
        out.append({**card, "name": name, "payload": dict(card.get("payload") or {})})
    return out


def order(names: list[str]) -> list[str]:
    """Layout order: notifications, dashboard, the progress panels (oldest first, by name order of arrival is not
    known here: the caller sorts by sent_at), the review panel last of the temporaries."""
    rank = {"notifications": 0, "dashboard": 1}
    return sorted(names, key=lambda n: (rank.get(n, 3 if n == "review" else 2), n))


class Repost:
    """The rebuild, the reconcile, the sweep and the migration for one Layout (the renderer)."""

    def __init__(self, layout):
        self.layout = layout
        self.bot = layout.bot
        self.db = layout.db
        self.sleep = time.sleep           # replaceable in tests
        self._swept = 0.0

    # ---------------------------------------------------------- the plan
    def plan(self, from_slot: str) -> list[dict[str, Any]]:
        """The rows at or below `from_slot`, top to bottom. The dashboard is a row of its own here: its message is
        the bot's telegram_dashboard_id."""
        from .telegram_layout import DASHBOARD, NOTIFICATIONS
        rows = {r["name"]: r for r in _rows(self.db)}
        stored = self.db.get_setting("telegram_dashboard_id")
        if stored and stored.isdigit():
            rows[DASHBOARD] = {"name": DASHBOARD, "message_id": int(stored), "payload": {}}
        temporaries = sorted((r for n, r in rows.items() if n.startswith("progress:")),
                             key=lambda r: float(r["payload"].get("sent_at") or 0))
        # An always-on panel that does not exist yet is created in its place (a first start, a Clear history)
        # (the dashboard only when it is the one asked for: a notice alone creates the notifications panel)
        fresh = {"message_id": None, "payload": {}, "fresh": True}
        line = [rows.get(NOTIFICATIONS) or {"name": NOTIFICATIONS, **fresh}]
        if DASHBOARD in rows or from_slot == DASHBOARD:
            line.append(rows.get(DASHBOARD) or {"name": DASHBOARD, **fresh})
        line += temporaries
        if "review" in rows:
            line.append(rows["review"])
        names = [r["name"] for r in line]
        return line[names.index(from_slot):] if from_slot in names else line

    def oldest(self) -> float | None:
        """When the oldest panel copy was sent (the dashboard's from its own record)."""
        times = [float(r["payload"].get("sent_at") or 0) for r in _rows(self.db) if r["payload"].get("sent_at")]
        dash = _json(self.db, "layout-dashboard-sent", None)
        if dash:
            times.append(float(dash))
        return min(times) if times else None

    # ---------------------------------------------------------- sending one copy
    def _copy(self, row: dict[str, Any]) -> int | None:
        """Sends the row's panel again as it is now, silently; returns the new message id."""
        from . import notifications as notes
        from .telegram_layout import NOTIFICATIONS
        name = row["name"]
        if name == NOTIFICATIONS:
            text, rows = notes.render(self.db, self.layout.clock(), self.layout._run_key, tag=self.layout._tag())
            mid = self.layout._send(text, rows)
            if mid:
                self.layout._drawn[NOTIFICATIONS] = (text, rows)
                self.layout._pin(mid)
            return mid
        if name == "review":
            return self.bot.review.copy_send()
        data = self.bot.panel_copy(row.get("message_id"), name)
        if data is None:
            return None
        row["shown"] = data.get("text")   # what this copy shows (_swap: a run that ended meanwhile, RC-LLMFAIL S3)
        data = {**data, "disable_notification": "true"}
        try:
            result = self.bot._api("sendMessage", data=data)
        except RuntimeError as e:
            if "can't parse entities" not in str(e).lower():
                raise
            data.pop("parse_mode", None)
            data["text"] = notes.plain(data["text"])
            result = self.bot._api("sendMessage", data=data)
        mid = result.get("message_id") if isinstance(result, dict) else None
        if mid:
            seen(self.db, mid, chat_scope(self.bot))
        return mid

    def _mark_next(self, row: dict[str, Any], new: int) -> None:
        from .telegram_layout import DASHBOARD, SLOT_PREFIX
        if row.get("fresh") and row["name"] != DASHBOARD:
            self.db.put_telegram_card(SLOT_PREFIX + row["name"], 0, int(new), "layout", {"next": int(new), "fresh": True})
            return
        if row["name"] == DASHBOARD:
            self.db.set_setting("layout-dashboard-next", json.dumps({"old": row["message_id"], "next": new}))
            return
        with self.db._conn() as conn:
            conn.execute("UPDATE telegram_cards SET payload=json_set(payload, '$.next', ?) "
                         "WHERE card_id=? AND message_id=?", (int(new), SLOT_PREFIX + row["name"], row["message_id"]))

    # ---------------------------------------------------------- the rebuild
    def rebuild(self, from_slot: str = "notifications", urgent: bool = False) -> dict[str, int] | None:
        """Posts the layout again from `from_slot` down, in order; then swaps, deletes the old copies in one call and
        sweeps. Only the renderer does it. Returns {slot: new message id}, or None when it could not (or a failed
        re-post is still waiting out its back-off; `urgent`, the operator's /start or /clear, waits only for
        Telegram's own retry_after)."""
        layout = self.layout
        if not layout.renders_here() or self.held(layout.clock(), urgent):
            return None
        dashboard = getattr(self.bot, "_dashboard_lock", None) or contextlib.nullcontext()
        with layout._rebuild_lock, dashboard, layout._lock:   # the lock order (module docstring)
            self.recover()
            self._close_empty_review()
            plan = self.plan(from_slot)
            if not plan:
                return {}
            pager = list(self.bot.review.pager()) if any(r["name"] == "review" for r in plan) else None
            sent: dict[str, int] = {}
            for n, row in enumerate(plan):
                if n:
                    self.sleep(SEND_GAP_SECONDS)
                error = None
                try:
                    new = self._copy(row)
                except Exception as e:  # noqa: BLE001 - the old copies stay; the next try waits (back-off)
                    error, new = e, None
                if not new:
                    self._undo_sent(plan, sent)
                    self._failed(row["name"], error)
                    return None
                sent[row["name"]] = int(new)
                self._mark_next(row, new)
            old = self._swap(plan, sent)
            if old is None:
                self._undo_sent(plan, sent)
                self.bot.review.refresh()
                return None
            self._delete_old(old)
            if pager is not None and list(self.bot.review.pager()) != pager:
                self.bot.review.refresh()   # a review delivered during the re-post: the new copy shows the pager now
            self._succeeded()
            self.sweep(force=True, floor=min(old) if old else None)
            return sent

    def _undo_sent(self, plan: list[dict[str, Any]], sent: dict[str, int]) -> None:
        """A copy could not be sent: the new copies already sent go, the old ones stay (the order still holds)."""
        if sent:
            self.bot.delete_messages(list(sent.values()))
        self._clear_next(sent)

    def _clear_next(self, sent: dict[str, int]) -> None:
        from .telegram_layout import DASHBOARD, SLOT_PREFIX
        with self.db._conn() as conn:
            for name, mid in sent.items():
                if name == DASHBOARD:
                    conn.execute("UPDATE settings SET value='' WHERE key='layout-dashboard-next' "
                                 "AND json_extract(nullif(value,''), '$.next')=?", (mid,))
                else:
                    marker = SLOT_PREFIX + name, mid
                    conn.execute("DELETE FROM telegram_cards WHERE card_id=? AND json_extract(payload, '$.next')=? "
                                 "AND json_extract(payload, '$.fresh')=1", marker)
                    conn.execute("UPDATE telegram_cards SET payload=json_remove(payload, '$.next') "
                                 "WHERE card_id=? AND json_extract(payload, '$.next')=?", marker)

    def _swap(self, plan: list[dict[str, Any]], sent: dict[str, int]) -> list[int] | None:
        """Every row to its new copy in one transaction; the old ids are mapped to the new (taps on an old copy)."""
        from .telegram_layout import DASHBOARD, SLOT_PREFIX
        now = self.layout.clock()
        old_ids: list[int] = []
        ended: list[tuple[int, str]] = []   # copies sent from a live progress panel whose run has ended since
        mapping = aliases(self.db)
        review_lock = self.bot.review._lock if "review" in sent else contextlib.nullcontext()
        with review_lock, self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for row in plan:
                new = sent[row["name"]]
                old = int(row["message_id"]) if row.get("message_id") else None
                if old:
                    old_ids.append(old)
                    mapping[old] = new
                if row["name"] == DASHBOARD:
                    conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
                                 ("telegram_dashboard_id", str(new)))
                    conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
                                 ("layout-dashboard-sent", json.dumps(now)))
                    conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
                                 ("layout-dashboard-next", ""))
                    continue
                card = conn.execute("SELECT payload, message_id FROM telegram_cards WHERE card_id = ?",
                                    (SLOT_PREFIX + row["name"],)).fetchone()
                staged = json.loads((card[0] if card else None) or "{}")
                payload = {k: v for k, v in staged.items() if k not in ("next", "fresh")}
                if row["name"] == "review":
                    # A delivery can change the displayed cut or prompt while detached copies are in flight.
                    if (not card or card["message_id"] != old or staged.get("next") != new or payload != row["payload"]
                            or not (copied := self.bot.review.bind_copy(new, old, conn=conn))):
                        conn.rollback()
                        return None
                    payload = copied
                payload["sent_at"] = now
                if payload.get("outcome") and row.get("shown") != payload["outcome"]:
                    # RC-LLMFAIL S3: the run ended while its panel was copied (its worker wrote the outcome line on
                    # the old copy): the new copy showed the live panel and its Cancel, so it becomes the line too
                    ended.append((new, str(payload["outcome"])))
                conn.execute("UPDATE telegram_cards SET message_id = ?, payload = ?, revision = revision + 1 "
                             "WHERE card_id = ?", (new, json.dumps(payload), SLOT_PREFIX + row["name"]))
            kept = dict(list(mapping.items())[-ALIAS_LIMIT:])
            conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, datetime('now'))",
                         (ALIASES_KEY, json.dumps({str(k): v for k, v in kept.items()})))
        self.bot.adopt_copies(sent, {row["name"]: row.get("message_id") for row in plan})
        for new, line in ended:
            try:
                self.bot.edit_message_text(new, line, buttons=[])
            except Exception as e:  # noqa: BLE001 - the reaper's next round never deletes an outcome row
                log.warning("Could not turn the re-posted panel %s into its outcome line: %s", new, e)
        return old_ids

    def _delete_old(self, old: list[int]) -> None:
        """The old copies, in one call; a copy Telegram refuses to delete (over 48 h) is tombstoned once."""
        if not old:
            return
        try:
            self.bot._api("deleteMessages", data={"chat_id": self.bot.chat_id, "message_ids": json.dumps(old)})
            return
        except Exception as e:  # noqa: BLE001 - one by one, to find the copy that cannot go
            log.info("The old layout copies did not go in one call (%s); one at a time.", e)
        stuck = set(_json(self.db, STUCK_KEY, []) or [])
        for mid in old:
            try:
                self.bot._api("deleteMessage", data={"chat_id": self.bot.chat_id, "message_id": mid})
            except Exception as e:  # noqa: BLE001 - decided below
                reason = str(e).lower()
                if "not found" in reason or "already deleted" in reason:
                    continue
                if mid in stuck:
                    continue
                try:
                    if self.bot._is_media(mid):
                        self.bot._api("editMessageCaption", data={"chat_id": self.bot.chat_id, "message_id": mid,
                                                                  "caption": STUCK_TEXT,
                                                                  "reply_markup": json.dumps({"inline_keyboard": []})})
                    else:
                        self.bot._api("editMessageText", data={"chat_id": self.bot.chat_id, "message_id": mid,
                                                               "text": STUCK_TEXT,
                                                               "reply_markup": json.dumps({"inline_keyboard": []})})
                except Exception as e2:  # noqa: BLE001 - recorded either way, never tried again
                    log.info("Could not tombstone the old copy %s: %s", mid, e2)
                stuck.add(mid)
        self.db.set_setting(STUCK_KEY, json.dumps(sorted(stuck)[-500:]))

    # ---------------------------------------------------------- a re-post that failed: the back-off
    def _retry(self) -> dict[str, Any]:
        state = _json(self.db, RETRY_KEY, {})
        return state if isinstance(state, dict) else {}

    def held(self, now: float, urgent: bool = False) -> bool:
        """Whether a failed re-post is still waiting out its back-off (Telegram's retry_after, even when urgent)."""
        state = self._retry()
        if now < float(state.get("limited") or 0) or now < float(getattr(self.layout, "_held_until", 0) or 0):
            return True
        return not urgent and now < float(state.get("until") or 0)

    def _failed(self, slot: str, error: BaseException | None) -> None:
        """A copy could not be sent: wait before the next try; the first failure is logged, the rest quietly."""
        import re
        now = self.layout.clock()
        state = self._retry()
        fails = int(state.get("fails") or 0) + 1
        wait = RETRY_STEPS[min(fails, len(RETRY_STEPS)) - 1]
        retry_after = getattr(error, "retry_after", None)
        if retry_after is None and error is not None:
            found = re.search(r"retry after (\d+)", str(error), re.IGNORECASE)
            retry_after = float(found[1]) if found else None
        reason = f"the {slot} copy: {str(error)[:160]}" if error is not None else f"the {slot} copy was not sent"
        state.update(fails=fails, until=now + max(wait, float(retry_after or 0)), reason=reason,
                     limited=now + float(retry_after) if retry_after else 0)
        self.db.set_setting(RETRY_KEY, json.dumps(state))
        if fails == 1:
            log.warning("The re-post stopped at %s; the old layout stays and it is tried again in %.0f s: %s",
                        slot, state["until"] - now, error)
        else:
            log.debug("The re-post failed again (%d in a row) at %s: %s", fails, slot, error)

    def _succeeded(self) -> None:
        state = self._retry()
        if not state:
            return
        self.db.set_setting(RETRY_KEY, "")
        if state.get("said"):
            from . import notifications as notes
            notes.close_key(self.db, RETRY_ITEM_KEY, notes.RESOLVED)

    def _say_failure(self) -> None:
        """After 3 failures in a row, one Needs-you item says so (outside the layout's locks: it goes through the
        senders' path)."""
        state = self._retry()
        if int(state.get("fails") or 0) < RETRY_SAY_AFTER or state.get("said"):
            return
        state["said"] = True
        self.db.set_setting(RETRY_KEY, json.dumps(state))
        from . import notifications as notes
        notes.say(self.bot.notify, "⚠️ <b>Panels not posted again</b>\n\nThe bot could not post the chat's panels "
                  f"again ({html.escape(str(state.get('reason') or ''))}). The old ones stay and it keeps trying (up "
                  "to every 15 minutes); Telegram lets a bot delete its messages for 48 hours only.", group="needs",
                  section=notes.NEEDS, key=RETRY_ITEM_KEY, replace=True, record_alert=False,
                  actions=[{"text": "📊 Status", "callback_data": "cstat:"}])

    def _close_empty_review(self) -> None:
        """A review panel whose pager is empty (its last review decided or timed out) is closed, not copied."""
        from .telegram_layout import slot_message
        if not slot_message(self.db, "review"):
            return
        review = self.bot.review
        with review._lock:   # innermost (the lock order)
            if not review.pager():
                review.close()

    # ---------------------------------------------------------- interrupted, reconcile
    def recover(self) -> int:
        """A rebuild that was interrupted left new copies recorded in "next": they are deleted (the old copies
        are still the rows' messages), so no duplicate survives. Returns how many were removed."""
        leftovers = {r["name"]: int(r["payload"]["next"]) for r in _rows(self.db) if r["payload"].get("next")}
        # a rebuild that reached its swap but not its deletion: the old copies are known by the alias table
        dash = _json(self.db, "layout-dashboard-next", None)
        if isinstance(dash, dict) and dash.get("next"):
            leftovers["dashboard"] = int(dash["next"])
        if leftovers:
            log.warning("A re-post of the layout was interrupted; removing its %d half-sent copies.", len(leftovers))
            self.bot.delete_messages(list(leftovers.values()))
            self._clear_next(leftovers)
        return len(leftovers)

    def _alive(self, row: dict[str, Any]) -> bool | None:
        """Whether the row's message is still in the chat: a no-op edit of its keyboard ("not modified" is
        alive, "not found" is missing). None when it could not be told (a network error)."""
        data = {"chat_id": self.bot.chat_id, "message_id": int(row["message_id"]),
                "reply_markup": json.dumps({"inline_keyboard": self._keyboard(row)})}
        try:
            self.bot._api("editMessageReplyMarkup", data=data)
            return True
        except Exception as e:  # noqa: BLE001 - classified below
            reason = str(e).lower()
            if "not modified" in reason:
                return True
            if "not found" in reason or "message_id_invalid" in reason:
                return False
            return None

    def _keyboard(self, row: dict[str, Any]) -> list:
        from . import notifications as notes
        from .telegram_layout import NOTIFICATIONS
        if row["name"] == NOTIFICATIONS:
            return notes.render(self.db, self.layout.clock(), self.layout._run_key, tag=self.layout._tag())[1]
        if row["name"] == "review":
            return self.bot.review.face(self.bot.review.view())[1]
        data = self.bot.panel_copy(row.get("message_id"), row["name"]) or {}
        return (json.loads(data.get("reply_markup") or "{}") or {}).get("inline_keyboard", [])

    def reconcile(self) -> str | None:
        """At start (design §7.5): finish an interrupted rebuild, check each panel, rebuild from the first missing
        one or from the top when a copy is older than LAYOUT_REPOST_FORCE_HOURS, then reap and sweep. Returns the
        slot rebuilt from, if any."""
        from .telegram_layout import NOTIFICATIONS
        if not (self.layout.is_renderer() or self.layout.take()):
            return None
        with self.bot._panel_lock:   # taps on copies replaced before this process started still find their panel
            self.bot._panel_aliases.update(aliases(self.db))
        interrupted = self.recover()
        start = None
        line = self.plan(NOTIFICATIONS)
        for row in line:
            if row.get("fresh") or self._alive(row) is False:
                start = row["name"]
                break
        oldest = self.oldest()
        if oldest is not None and self.layout.clock() - oldest >= float(config.LAYOUT_REPOST_FORCE_HOURS) * 3600:
            start = NOTIFICATIONS
        if interrupted and start is None:
            start = NOTIFICATIONS          # it was interrupted for a reason: the whole layout again
        if start is not None:
            self.rebuild(start)
        if hasattr(self.bot, "reap_progress_panels"):
            self.bot.reap_progress_panels()
        self.sweep(force=True)
        return start

    # ---------------------------------------------------------- the age rule
    def idle(self, now: float) -> bool:
        """No tap or message for LAYOUT_IDLE_MINUTES, no input waiting, no review page opened in the last 5 min."""
        last = float(getattr(self.bot, "_last_activity", 0.0) or 0.0)
        if now - last < float(config.LAYOUT_IDLE_MINUTES) * 60:
            return False
        waiting = self.bot._awaiting
        if waiting and float(waiting[1]) > now:
            return False
        from .telegram_layout import slot
        review = (slot(self.db, "review") or {}).get("payload") or {}
        return now - float(review.get("opened") or 0) >= REVIEW_LOOK_SECONDS

    def due(self, now: float) -> bool:
        """The age rule (design §5.3): idle after 30 h, forced at 40 h, so every copy stays deletable."""
        oldest = self.oldest()
        if oldest is None:
            return False
        age = now - oldest
        if age >= float(config.LAYOUT_REPOST_FORCE_HOURS) * 3600:
            return True
        return age >= float(config.LAYOUT_REPOST_IDLE_HOURS) * 3600 and self.idle(now)

    def tick(self, now: float) -> bool:
        """The renderer's round: the age rule, then the hourly sweep."""
        self._say_failure()
        if self.due(now) and not self.held(now):
            log.info("Re-posting the layout (its oldest copy is %.1f h old).", (now - (self.oldest() or now)) / 3600)
            self.rebuild()
            return True
        if now - float(self.db.get_setting(SWEPT_KEY) or 0) >= SWEEP_SECONDS:
            self.sweep(force=True)
        return False

    # ---------------------------------------------------------- the gap sweep
    def sweep(self, force: bool = False, below: int | None = None, depth: int = SWEEP_LIMIT,
              floor: int | None = None) -> int:
        """Deletes every message that is not a panel between the oldest panel and the newest id seen (or the
        `depth` ids below `below`), except an alert still due and a message received in the last 30 s."""
        from .telegram_layout import panel_ids
        now = self.layout.clock()
        if not force and now - float(self.db.get_setting(SWEPT_KEY) or 0) < SWEEP_SECONDS:
            return 0
        self.db.set_setting(SWEPT_KEY, str(now))
        keep = set(panel_ids(self.db))
        stored = self.db.get_setting("telegram_dashboard_id")
        if stored and stored.isdigit():
            keep.add(int(stored))
        keep |= {int(a["id"]) for a in self.layout._due_alerts()}
        words = getattr(self.bot, "words_left", None)
        keep |= set(words()) if callable(words) else set()   # rc92: a text the bot could not use stays in the chat
        keep |= set(_json(self.db, STUCK_KEY, []) or [])
        recent = getattr(self.bot, "_recent_ids", {}) or {}
        keep |= {mid for mid, at in recent.items() if now - at < RECENT_SECONDS}
        if below is not None:
            ids = list(range(int(below) - 1, max(0, int(below) - depth) - 1, -1))
        else:
            # From the newest id seen down to the oldest panel (or, after a rebuild, its oldest old copy; else where
            # the last sweep stopped), at most `depth` ids.
            scope = chat_scope(self.bot)
            newest = int(self.db.get_setting(cursor_key(NEWEST_KEY, scope)) or 0)
            done = int(self.db.get_setting(cursor_key(SWEPT_UPTO_KEY, scope)) or 0)
            lowest = floor if floor is not None else (max(done, min(keep)) if keep and done else min(keep) if keep else newest)
            if not newest or newest <= lowest:
                return 0
            ids = list(range(newest, max(lowest - 1, newest - depth), -1))
            self.db.set_setting(cursor_key(SWEPT_UPTO_KEY, scope), str(newest))
        ids = [m for m in ids if m > 0 and m not in keep]
        if ids:
            self.bot.delete_messages(ids)
        return len(ids)

    # ---------------------------------------------------------- the migration
    def migrate(self) -> dict[str, int] | None:
        """The first start of this build (design §13): the layout is posted at the bottom (the reviews waiting go
        into the review panel), every known message of the earlier chat is deleted, then 1,000 ids below the new
        layout are swept. Runs once."""
        if self.db.get_setting(MIGRATED_KEY):
            return None
        if not (self.layout.is_renderer() or self.layout.take()):
            return None
        self.db.set_setting(MIGRATED_KEY, str(self.layout.clock()))
        from .telegram_layout import panel_ids
        for run in self.bot.pending_legacy_reviews():
            try:
                self.bot.redeliver_review(run)
            except Exception as e:  # noqa: BLE001 - it stays in 🎬 Reviews; Resend delivers it
                log.warning("Could not move the review of %s into the review panel: %s", run.get("run_id"), e)
        before = set(panel_ids(self.db))
        sent = self.rebuild() or {}
        self._notices_to_items()   # before their messages are deleted (after the layout exists: no extra post)
        layout = set(panel_ids(self.db))
        stored = self.db.get_setting("telegram_dashboard_id")
        if stored and stored.isdigit():
            layout.add(int(stored))
        known = [m for m in self.bot.legacy_message_ids() if m not in layout and m not in before | layout]
        removed = self.bot.delete_messages(known) if known else 0
        first = min(layout) if layout else None
        swept = self.sweep(force=True, below=first, depth=SWEEP_LIMIT) if first else 0
        refused = len(known) - int(removed or 0)
        if refused > 0 or self.bot.chat_is_older_than_48h():
            from . import notifications as notes
            notes.say(self.bot.notify, f"🧹 <b>Older messages stay</b>\n\n{OLD_MESSAGES_TEXT}", group="info",
                      section=notes.INFO, key="old-messages", replace=True, record_alert=False)
        return {"posted": len(sent), "known_deleted": int(removed or 0), "swept": swept, "refused": max(0, refused)}

    def _notices_to_items(self) -> int:
        """The earlier chat's notices still in it and young enough to be deleted (persistent alerts, and transient
        ones not yet expired: a posting error, Publish failed, a worker that ended, a deadline) become items first,
        in their senders' own words and silently (they rang when they were sent). Needs you or info by
        needs_you(); a Needs-you item keeps the buttons the notice carried when they were recorded, else offers the
        run's Details (its message mapped to a run) or 📊 Status. Returns how many."""
        from . import notifications as notes
        made = 0
        for notice in self.bot.legacy_notices():
            emoji, title, subject, body = notes.parse(notice["text"])
            needs = needs_you(emoji, persistent=notice.get("kind", "persistent") == "persistent")
            run = notice.get("run")
            own = notes.actions_from([list(notice.get("actions") or [])])
            actions = (own or ([{"text": "Details", "callback_data": f"chist:{self.db.run_key(run)}"}] if run else
                               [{"text": "📊 Status", "callback_data": "cstat:"}])) if needs else own
            # silent: each rang once in the earlier chat when it was sent
            notes.post(self.db, notes.NEEDS if needs else notes.INFO, f"earlier:{notice['id']}", title, body,
                       emoji=emoji, subject=subject, actions=actions, run=run, replace=True, ring=False)
            made += 1
        return made

    # ---------------------------------------------------------- stop and back (design §7.3)
    def stopping(self) -> None:
        """A clean stop: the dashboard's footer and the service-state item say the bot is stopped. An outage's
        request the operator has not answered yet (the Needs-you "Back online": check Posting and History) is never
        written over by it: the item then says the bot is stopped and still carries that request (UI-01g)."""
        from . import notifications as notes
        from .local_time import show
        now = self.layout.clock()
        self.db.set_setting(STOPPED_KEY, json.dumps({"at": now, "planned": True}))
        line = f"⏸️ Bot stopped {show(now, '%H:%M %Z')} · buttons work again when it is back"
        text = f"⏸️ <b>{notes.STOPPED_TITLE}</b>\n\n{line.split(' · ', 1)[1].capitalize()}"
        if self._outage_unanswered():
            self._carry_request(f"{text}.\n\n{OUTAGE_STILL}")
        else:
            notes.say(self.bot.notify, text, group="info", section=notes.INFO, key=notes.SERVICE_KEY, replace=True,
                      record_alert=False)
        self.bot.stopped_footer(line)   # under the dashboard lock, released before _lock is taken (lock order)
        try:
            with self.layout._lock:
                self.layout.draw_notifications(now, force=True)
        except Exception as e:  # noqa: BLE001 - the item is recorded; the next start draws it
            log.debug("Notifications panel not drawn at the stop: %s", e)

    def _outage_unanswered(self) -> bool:
        """Whether the service-state item in the panel is a Needs-you one: an unplanned outage's request to check
        Posting and History that the operator has neither answered (opening either closes it) nor dismissed. Only
        that request is ever written under this key as Needs you, and every text written over it carries it on."""
        from . import notifications as notes
        return (notes.open_item(self.db, notes.SERVICE_KEY) or {}).get("section") == notes.NEEDS

    def _carry_request(self, text: str) -> None:
        """Writes the service-state item again with an unanswered outage's request still in it: Needs you, its
        Posting button kept, and silently (it rang when the outage was reported; a stop or a start rings nothing
        for it)."""
        from . import notifications as notes
        emoji, title, _subject, body = notes.parse(text)
        notes.post(self.db, notes.NEEDS, notes.SERVICE_KEY, title, body, emoji=emoji, actions=OUTAGE_ACTIONS,
                   replace=True, ring=False)
        self.layout.kick()

    def _say_no_video(self, due, since: float, now: float) -> None:
        """The bot was off when the daily run was due and none has begun since (rc92): rings, with the way to make one;
        Jobs lists it, so Home and Status give the same reason."""
        from . import notifications as notes
        from .control import render_offer
        from .local_time import show
        from .operator_jobs import record_not_started
        from .telegram_images import topic_ref
        off = (f"the bot was off from {show(since, '%H:%M %Z')} to {show(now, '%H:%M %Z')}" if due.timestamp() >= since
               else f"the bot stopped at {show(since, '%H:%M %Z')}, while the video was being prepared")
        record_not_started(self.db, "Daily run", off)
        same_day = show(due.timestamp(), "%Y%m%d") == show(now, "%Y%m%d")
        day = "today" if same_day else f"on {show(due.timestamp(), '%A')}"
        try:
            offer = render_offer(self.db)[0] or {}
            number = next((i for i, t in enumerate(self.db.list_all_topics(), 1) if t["id"] == offer.get("id")), 0)
        except Exception as e:  # noqa: BLE001 - said without the button
            log.debug("No topic to offer: %s", e)
            offer, number = {}, 0
        actions = ([{"text": f"🎬 Make #{number} now", "callback_data": f"qrender:{topic_ref(offer['id'])}"}]
                   if number else []) + [{"text": "📋 Queue", "callback_data": "qrefresh:"}]
        notes.say(self.bot.notify, f"⛔ <b>No video {day}</b>\n\n{off[:1].upper() + off[1:]}. It was due at "
                  f"{show(due.timestamp(), '%H:%M %Z')}, and nothing was made.", group="needs", key="no-video", replace=True,
                  matter=show(due.timestamp(), "%Y-%m-%d"), actions=actions)

    def _look_for_a_lost_start(self, since: float, now: float) -> None:
        """The timetable against what is on record (rc92): a daily run that got lost is the message, and it rings."""
        from . import today
        from .control import is_paused
        if not is_paused(self.db) and (due := today.missed_start(self.db, since, now)):
            self._say_no_video(due, since, now)

    def back(self, last_poll: float | None) -> None:
        """At start: the service-state item says the bot is back and how long it was down. A planned stop rings
        nothing; an unplanned outage of more than 15 minutes is a Needs-you item (the schedule may have missed a run).

        UI-01g: after any start the item either says the bot is back (and what to check, while an outage's request
        is unanswered) or is closed. "Bot stopped" never stays in the panel of a running bot, and an unanswered
        request is carried through every stop and start until Posting or History is opened (or it is dismissed)."""
        from . import notifications as notes
        now = self.layout.clock()
        stopped = _json(self.db, STOPPED_KEY, {}) or {}
        since = float(stopped.get("at") or last_poll or 0)
        if since:
            self._look_for_a_lost_start(since, now)   # first: also after a short stop, and with a request open
        managed = None if stopped.get("planned") else managed_stop(since, now)
        if managed:   # the operator's stop through a launcher (it ends the worker without a signal): said as that
            stopped = dict(stopped, planned=True)
        asked = self._outage_unanswered()
        said_stopped = (notes.open_item(self.db, notes.SERVICE_KEY) or {}).get("title") == notes.STOPPED_TITLE
        if not since or now - since < 60:
            self.db.set_setting(STOPPED_KEY, "")
            # A restart inside a minute says nothing new, but "Bot stopped" is no longer true: with a request still
            # unanswered it becomes "Back online" with that request, else it is closed. Any other item is left.
            if said_stopped and asked:
                self._carry_request(f"🟢 <b>Back online</b>\n\nRestarted. {OUTAGE_STILL}")
            elif said_stopped:
                notes.close_key(self.db, notes.SERVICE_KEY, notes.RESOLVED)
            return
        planned = bool(stopped.get("planned"))
        down = int(now - since)
        hours, minutes = divmod(down // 60, 60)
        said = (f"{hours} h {minutes} min" if hours else f"{minutes} min")
        unplanned_long = not planned and down > 15 * 60
        if planned and asked:   # a clean stop over an unanswered request: the request stays, and nothing rings
            self._carry_request(f"🟢 <b>Back online</b>\n\nWas down {said}."
                                f"{_managed_words(managed, since) if managed else ''} {OUTAGE_STILL}")
            self.db.set_setting(STOPPED_KEY, "")
            return
        # rc92: a daily run that got lost has rung by itself (_look_for_a_lost_start), so "Back online" only waits. A bot
        # with no timetable on record cannot tell, so an outage asks for a look as before. A post that was due meanwhile
        # is the posting's own message (_reschedule).
        from . import today
        known = today.due_time(self.db, now) is not None
        needs = (unplanned_long and not known) or asked   # an unanswered request stays Needs you, with its button
        # Said through the senders' path (notifications.say, bot.notify: UI-01a); a Needs-you item rings, info does not
        notes.say(self.bot.notify, "🟢 <b>Back online</b>\n\n" + f"Was down {said}."
                  + (_managed_words(managed, since) if managed else "" if planned else
                     " It stopped by itself; check 🗓️ Posting and 📜 History for a run it may have missed."
                     if needs or not known else
                     " It stopped by itself. What it missed has its own message."),
                  group="needs" if needs else "info", section=notes.NEEDS if needs else notes.INFO,
                  key=notes.SERVICE_KEY, replace=True, record_alert=False, actions=OUTAGE_ACTIONS if needs else None)
        self.db.set_setting(STOPPED_KEY, "")
