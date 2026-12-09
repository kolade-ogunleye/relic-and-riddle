"""
src/notifications.py
====================
The pinned notifications panel's items (UI-01, design docs/design/telegram-clean-chat-2026-11-11.md §6.1, §8, §9).

Every sender writes an item here; nothing a sender says becomes a message of its own. The renderer
(telegram_layout) draws the items into the one pinned panel: a list page (header with the counts, Needs you above
Info, newest first, numbered items) or one item's page, switched by editing the same message.

An item is **Needs you** when nothing happens until the operator acts, or something is wrong that only the operator
can fix; everything else is **info**. Items with the same `dedupe_key` that are still open are one item (the latest
text, a count shown as ×n); replaceable keys (a weekly digest, the release notice) replace the older text instead.
The panel shows the last 50 items; Needs-you items are never dropped; every row stays 90 days for 📊 Status ›
🗒️ Notices.
"""
from __future__ import annotations

import hashlib
import html
import inspect
import json
import logging
import re
import sqlite3
import time
from collections.abc import Sequence
from typing import Any, Self

from .db import OUTAGE_HOLD_PREFIX, RUN_OUTAGE_PREFIX as OUTAGE_PREFIX

log = logging.getLogger(__name__)
NEEDS, INFO = "needs", "info"
KEEP = 50                  # items the panel shows; the oldest info items go first, Needs you never
RETAIN_DAYS = 90           # every row's life in the database (the Notices screen), as alerts had
PAGE_ITEMS = 5             # items a list page holds
PAGE_CHARS = 3600          # characters a list page holds after entities (Telegram's limit is 4,096)
TEXT_LIMIT = 4096
TITLE_LIMIT = 40           # a title shows whole on the list
# A list heading's room, in Telegram's visible units (tg_len): icon, event, short subject and run, never an ellipsis
# (rc-notehead). The phone shows about 34 of them a line after the item's number, so a heading takes one or two
# lines (48 + "① " is under two of them), and "run N" stays with most events (rc-notehead round 1c).
HEADING_ROOM = 48
LINES_LIMIT = 140          # the two plain lines under a title on the list
QUOTE_LIMIT = 1200         # a reason a sender quotes whole in one notice (main, posting_view sizing)
BODY_ROOM = 2800          # displayed characters of an item's body one item page shows; a longer body is paged
PLAIN_BODY = 280           # an item page shows a body this short as it is; a longer one folds
NOTE_LIMIT = 200           # why an action was not done, on the item's page
MEMBERS_KEEP = 20          # QF-185: the earlier occurrences an aggregated (×n) item keeps, newest last
MEMBERS_SHOWN = 600        # ... and the characters of them its page shows, folded
PUSH_REPEAT_SECONDS = 6 * 3600   # an open item's key rings again only after this
UNDO_SECONDS = 30          # Dismiss all info can be undone this long
RETURN_SECONDS = 120       # the panel returns to list page 1 after this without a tap
INFO_SECONDS = 24 * 3600   # an info item leaves the panel by itself this long after it was last written (UI-01g)
BACK_ONLINE_SECONDS = 12 * 3600   # ... and the info "Back online" after this (a night), or once Posting or History opens
CHECK_FRESH_SECONDS = 120  # a condition's last check counts as "still true" this long (it is checked every 20 s)
CHECK_SHOWN_SECONDS = 300  # the panel is written again for a newer check time alone once the one shown is this old
SERVICE_KEY = "service-state"   # "Bot stopped" and "Back online": one item, the newer replaces the older
STOPPED_TITLE = "Bot stopped"   # ... the one that leaves only when the bot is back, never by time
# Keys whose newer item replaces the older text instead of counting it (design §6.1.3).
REPLACEABLE = ("digest:", "maintenance:", "policy:", SERVICE_KEY, "release")
# An episode's posting receipt: replaced by its latest outcome, section included, so a partial receipt corrected to
# full success leaves Needs you (QF-198)
OUTCOME_PREFIXES = ("posted:",)
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
REVISION_KEY = "notifications-rev"
VIEW_KEY = "notifications-view"
UNDO_KEY = "notifications-undo"
BULK_DONE_KEY = "notifications-bulk-done"   # QF-200: the info_token of the last Dismiss all info that was applied
SEEN_NEEDS_KEY = "notifications-needs-seen"
CHECKS_KEY = "notifications-checks"   # QF-188: "ok" after a scan read every condition, "failed" after one did not
FAIL_PREFIX = "fail:"       # a run's failure item: fail:<run>
LATE_PREFIX = "cond:late:"  # the late-failure condition for a run (notice_conditions)
DISMISS = "x"              # the verb of an item page's Dismiss button: n:<id>:x
PART = "p"                 # the verb of a long item's step to another part of its body: n:<id>:p<k> (QF-216)
OPEN, HANDLED, DISMISSED, DROPPED, RESOLVED = "open", "handled", "dismissed", "dropped", "resolved"
EXPIRED = "expired"        # an info item past its time: out of the panel, on Notices for RETAIN_DAYS (UI-01g)
# What an item no longer in the panel says on its page, and to a tap on one of its buttons (the same words)
GONE_WORDS = {EXPIRED: "This is older info: it moved to 📊 Status › 🗒️ Notices.",
              DISMISSED: "Dismissed from the panel: 📊 Status › 🗒️ Notices keeps it.",   # QF-200
              "": "This has been dealt with."}
RESTORED, PANEL_FULL, SUPERSEDED, ALREADY_OPEN, NOT_RESTORABLE = "restored", "full", "superseded", "open", "gone"
CONDITION_PREFIX = "cond:"  # a condition item's key (notice_conditions): derived from the state, not sent

_ready: set = set()


def ensure(db) -> None:
    """The items table (additive: a rollback to an earlier release leaves it unused)."""
    path = str(getattr(db, "db_path", id(db)))
    if path in _ready:
        return
    with db._conn() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dedupe_key TEXT NOT NULL,
            section TEXT NOT NULL,
            emoji TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            subject TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL DEFAULT '',
            actions TEXT NOT NULL DEFAULT '[]',
            run_id TEXT,
            count INTEGER NOT NULL DEFAULT 1,
            state TEXT NOT NULL DEFAULT 'open',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            pushed_at REAL,
            push_pending INTEGER NOT NULL DEFAULT 0,
            closed_at REAL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notifications_key ON notifications(dedupe_key, state)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notifications_state ON notifications(state, updated_at)")
        have = {r[1] for r in conn.execute("PRAGMA table_info(notifications)")}
        for column, decl in (("alert", "TEXT"), ("cond_count", "INTEGER"),   # UI-01b: condition items
                             ("note", "TEXT"),    # why the item's last action was not done (shown on its page)
                             ("checked_at", "REAL"),   # UI-01g: when a condition item was last found to hold
                             ("members", "TEXT")):   # QF-185: an aggregate's earlier occurrences (JSON)
            if column not in have:
                conn.execute(f"ALTER TABLE notifications ADD COLUMN {column} {decl}")
    _ready.add(path)


def _row(row) -> dict[str, Any]:
    item = dict(row)
    try:
        item["actions"] = json.loads(item.get("actions") or "[]")
    except ValueError:
        item["actions"] = []
    try:
        item["members"] = json.loads(item.get("members") or "[]")
    except ValueError:
        item["members"] = []
    return item


def _members(item: dict[str, Any], replaced: bool) -> str | None:
    """QF-185: the item's earlier occurrences once a new one is counted into it (×n): the text it showed until now
    joins them, so an aggregate keeps every member it counts (up to MEMBERS_KEEP) rather than only the newest. A key
    whose newer item replaces the older text (a digest, the release notice, a condition) adds none."""
    if replaced:
        return json.dumps(item["members"]) if item.get("members") else None
    members = list(item.get("members") or [])
    members.append({"at": float(item["updated_at"]), "subject": item.get("subject") or "",
                    "body": clip(plain(item.get("body") or ""), 300)})
    return json.dumps(members[-MEMBERS_KEEP:])


def bump(db) -> int:
    """A new revision of the panel's content: the renderer draws when it changes."""
    rev = int(db.get_setting(REVISION_KEY) or 0) + 1
    db.set_setting(REVISION_KEY, str(rev))
    return rev


def revision(db) -> int:
    return int(db.get_setting(REVISION_KEY) or 0)


def replaceable(key: str) -> bool:
    return any(key == k or (k.endswith(":") and key.startswith(k)) for k in REPLACEABLE)


def post(db, section: str, key: str, title: str, body: str = "", *, emoji: str = "", subject: str = "",
         actions: Sequence[dict[str, str]] = (), run: str | None = None, replace: bool = False,
         now: float | None = None, ring: bool | None = None, alert: str | None = None,
         cond_count: int | None = None, keep_time: bool = False) -> dict[str, Any]:
    """Writes one item and bumps the panel's revision; it never sends. Returns {"id", "push"}: push is True when
    the item should ring (a Needs-you item added, reopened or escalated, its key quiet for 6 h). `ring` overrides
    that rule for an item that is still open (a condition whose count rose rings, an unchanged one does not);
    `alert` is the alert's own line when it differs from the title. `keep_time` leaves an open item's time as it
    was: for a writer that only takes something away (an Undo whose time is up), so the item neither looks new
    nor starts its day in the panel again (UI-01g)."""
    if section not in (NEEDS, INFO):
        raise ValueError(f"a notification needs a section (needs or info), not {section!r}")
    ensure(db)
    now = time.time() if now is None else now
    if run and hasattr(db, "run_name") and run_labelled(db, run, subject):
        subject = db.run_name(run)   # rc-notehead: a run's item is headed by its short name, never the hook title
    key = key or auto_key(title, subject, run)
    payload = json.dumps([{"text": str(a.get("text", "")), "callback_data": str(a.get("callback_data", ""))}
                          for a in actions if a.get("callback_data")])
    with db._conn() as conn:
        row = conn.execute("SELECT * FROM notifications WHERE dedupe_key = ? AND state = 'open' ORDER BY id DESC LIMIT 1",
                           (key,)).fetchone()
        if row is None and key.startswith(FAIL_PREFIX):
            # One failure is one item: the late-failure condition already showing this run becomes the run's
            # failure item (the same item, so it never rings twice; the condition skips a run with a fail: item).
            row = conn.execute("SELECT * FROM notifications WHERE dedupe_key = ? AND state = 'open' ORDER BY id DESC "
                               "LIMIT 1", (LATE_PREFIX + key[len(FAIL_PREFIX):],)).fetchone()
            if row is not None:
                conn.execute("UPDATE notifications SET dedupe_key = ?, cond_count = NULL WHERE id = ?", (key, row["id"]))
        if row:
            item = _row(row)
            escalated = item["section"] == INFO and section == NEEDS
            kept_section = NEEDS if NEEDS in (item["section"], section) else INFO
            if replace and key.startswith(OUTCOME_PREFIXES):   # an outcome's section is its latest one (QF-198)
                kept_section = section
            count = 1 if (replace or replaceable(key)) else int(item["count"]) + 1
            members = _members(item, replace or replaceable(key))
            push = kept_section == NEEDS and (escalated or not item["pushed_at"]
                                              or now - float(item["pushed_at"]) >= PUSH_REPEAT_SECONDS)
            if ring is not None:
                push = kept_section == NEEDS and (ring or escalated)
            conn.execute("""UPDATE notifications SET section = ?, emoji = ?, title = ?, subject = ?, body = ?, actions = ?,
                            run_id = COALESCE(?, run_id), count = ?, updated_at = ?, pushed_at = ?,
                            push_pending = MAX(push_pending, ?), alert = ?, cond_count = ?, note = NULL, members = ?
                            WHERE id = ?""",
                         (kept_section, emoji, title, subject, body, payload, run, count,
                          float(item["updated_at"]) if keep_time else now,
                          now if push else item["pushed_at"], int(push), alert, cond_count, members, item["id"]))
            item_id = item["id"]
        else:
            push = section == NEEDS and ring is not False
            cur = conn.execute("""INSERT INTO notifications (dedupe_key, section, emoji, title, subject, body, actions,
                                  run_id, count, state, created_at, updated_at, pushed_at, push_pending, alert, cond_count)
                                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'open', ?, ?, ?, ?, ?, ?)""",
                               (key, section, emoji, title, subject, body, payload, run, now, now, now if push else None,
                                int(push), alert, cond_count))
            item_id = cur.lastrowid
        _retain(conn, now)
    bump(db)
    return {"id": item_id, "push": push}


def run_labelled(db, run: str, subject: str) -> bool:
    """Whether `subject` only names its run: empty, or the run's label ('"<hook>" (<place>) · <date>'), its date in
    whichever zone it was written in."""
    label = db.run_label(run)
    return not subject or subject.startswith(label.rpartition(" · ")[0] or label)


def auto_key(title: str, subject: str = "", run: str | None = None) -> str:
    """A key for a sender that gives none: the same title and subject are the same item (×n), per run (rc-notehead
    F3: two episodes of one topic share their short name, never their item)."""
    said = f"{title}\n{subject}" + (f"\n{run}" if run else "")
    return "auto:" + hashlib.sha1(said.encode()).hexdigest()[:16]


def _retain(conn, now: float) -> None:
    """The panel keeps the last KEEP items: the oldest info items beyond go to Notices; Needs you never does."""
    needs = conn.execute("SELECT COUNT(*) FROM notifications WHERE state = 'open' AND section = 'needs'").fetchone()[0]
    room = max(0, KEEP - needs)
    extra = conn.execute("""SELECT id FROM notifications WHERE state = 'open' AND section = 'info'
                            ORDER BY updated_at DESC, id DESC LIMIT -1 OFFSET ?""", (room,)).fetchall()
    if extra:
        conn.executemany("UPDATE notifications SET state = 'dropped', closed_at = ? WHERE id = ?",
                         [(now, r[0]) for r in extra])
    conn.execute("DELETE FROM notifications WHERE state <> 'open' AND COALESCE(closed_at, updated_at) < ?",
                 (now - RETAIN_DAYS * 86400,))


def pending_pushes(db) -> list[dict[str, Any]]:
    """Open items waiting for their push alert."""
    ensure(db)
    with db._conn() as conn:
        rows = conn.execute("SELECT * FROM notifications WHERE push_pending = 1 AND state = 'open' ORDER BY id").fetchall()
    return [_row(r) for r in rows]


def clear_pushes(db, ids: Sequence[int]) -> None:
    ensure(db)
    with db._conn() as conn:
        conn.executemany("UPDATE notifications SET push_pending = 0 WHERE id = ?", [(int(i),) for i in ids])
        # An item closed before its alert went never rings later.
        conn.execute("UPDATE notifications SET push_pending = 0 WHERE push_pending = 1 AND state <> 'open'")


def has_key(db, key: str) -> bool:
    """Whether any item, open or closed, was ever written under this key."""
    ensure(db)
    with db._conn() as conn:
        return conn.execute("SELECT 1 FROM notifications WHERE dedupe_key = ? LIMIT 1", (key,)).fetchone() is not None


def has_open(db, key: str) -> bool:
    ensure(db)
    with db._conn() as conn:
        return conn.execute("SELECT 1 FROM notifications WHERE dedupe_key = ? AND state = 'open' LIMIT 1",
                            (key,)).fetchone() is not None


def open_item(db, key: str) -> dict[str, Any] | None:
    """The open item of a key, or None: for a sender that brings its own item up to date (UI-01g)."""
    ensure(db)
    with db._conn() as conn:
        row = conn.execute("SELECT * FROM notifications WHERE dedupe_key = ? AND state = 'open' ORDER BY id DESC LIMIT 1",
                           (key,)).fetchone()
    return _row(row) if row else None


def checked(db, keys: Sequence[str], now: float | None = None) -> None:
    """The condition items of these keys were found to hold just now (notice_conditions.sync): their open items
    say "still true · checked HH:MM". Not a new revision: the renderer compares what it would draw."""
    keys = [k for k in keys if k]
    if not keys:
        return
    ensure(db)
    with db._conn() as conn:
        conn.execute(f"UPDATE notifications SET checked_at = ? WHERE state = 'open' AND dedupe_key IN "
                     f"({', '.join('?' * len(keys))})", (time.time() if now is None else now, *keys))


def expire(db, now: float | None = None, held=None) -> int:
    """Info leaves the panel by itself (UI-01g, operator 2026-11-14): an info item INFO_SECONDS after it was last
    written, the info "Back online" after BACK_ONLINE_SECONDS. Its row stays on Notices for RETAIN_DAYS, with
    Restore. Never a Needs-you item (it stays until handled or its condition clears), never a condition item
    (it leaves when its condition does), and never "Bot stopped" (it is true until the bot is back: only the start
    takes it away, whoever draws the panel meanwhile). `held(item)` keeps an item whose action still has time of
    its own (an Approve's Undo before its slot). An item written again since it was read here is left: the update
    asks again that it is as old as when it was chosen. Returns how many left."""
    ensure(db)
    now = time.time() if now is None else now
    with db._conn() as conn:
        rows = conn.execute("SELECT * FROM notifications WHERE state = 'open' AND section = 'info' AND updated_at <= ?",
                            (now - min(INFO_SECONDS, BACK_ONLINE_SECONDS),)).fetchall()
    gone = []
    for item in map(_row, rows):
        key = str(item.get("dedupe_key") or "")
        if key.startswith(CONDITION_PREFIX) or (key == SERVICE_KEY and item.get("title") == STOPPED_TITLE):
            continue
        limit = BACK_ONLINE_SECONDS if key == SERVICE_KEY else INFO_SECONDS
        if now - float(item["updated_at"]) < limit:
            continue
        try:
            kept = held is not None and bool(held(item))
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError) as e:
            # its Undo could not be looked up (the database, or a record that does not read): not known, so the
            # item stays; a live Undo is never taken away by a failed lookup, and the next round asks again
            log.warning("Could not look up the Undo of item %s; it stays in the panel: %s", item["id"], e)
            kept = True
        if not kept:
            gone.append((item["id"], now - limit))
    left = 0
    if gone:
        with db._conn() as conn:
            for item_id, cutoff in gone:
                left += conn.execute("UPDATE notifications SET state = ?, closed_at = ? WHERE id = ? AND state = 'open' "
                                     "AND section = 'info' AND updated_at <= ?", (EXPIRED, now, item_id, cutoff)).rowcount
    if left:
        bump(db)
    return left


def service_seen(db) -> int:
    """The operator opened 🗓 Posting or 📚 History: "Back online" asked for exactly that look (or only said the bot
    is back), so its item is dealt with (UI-01g). Returns how many items closed."""
    return close_key(db, SERVICE_KEY, HANDLED)


def get(db, item_id: int) -> dict[str, Any] | None:
    ensure(db)
    with db._conn() as conn:
        row = conn.execute("SELECT * FROM notifications WHERE id = ?", (int(item_id),)).fetchone()
    return _row(row) if row else None


def open_items(db) -> list[dict[str, Any]]:
    """The panel's items in order: Needs you (newest first), then info (newest first)."""
    ensure(db)
    with db._conn() as conn:
        rows = conn.execute("""SELECT * FROM notifications WHERE state = 'open'
                               ORDER BY CASE section WHEN 'needs' THEN 0 ELSE 1 END, updated_at DESC, id DESC""").fetchall()
    return [_row(r) for r in rows]


def close(db, item_id: int, state: str = HANDLED, now: float | None = None) -> bool:
    """Takes an item out of the panel (handled, dismissed or resolved); its row stays for Notices."""
    ensure(db)
    with db._conn() as conn:
        cur = conn.execute("UPDATE notifications SET state = ?, closed_at = ? WHERE id = ? AND state = 'open'",
                           (state, time.time() if now is None else now, int(item_id)))
    if cur.rowcount:
        bump(db)
    return bool(cur.rowcount)


def close_key(db, key: str, state: str = RESOLVED) -> int:
    """Closes the open item of a key (a condition that cleared, a failure re-rendered)."""
    ensure(db)
    with db._conn() as conn:
        cur = conn.execute("UPDATE notifications SET state = ?, closed_at = ? WHERE dedupe_key = ? AND state = 'open'",
                           (state, time.time(), key))
    if cur.rowcount:
        bump(db)
    return cur.rowcount


def resolve(db, *keys: str) -> int:
    """P-03: the event items of these keys are answered (their cause is gone): closed as resolved instead of waiting
    for a Dismiss. For a sender at its resolving event, which stands either way: never raises. Returns how many."""
    closed = 0
    for key in keys:
        try:
            closed += close_key(db, key, RESOLVED)
        except Exception as e:  # noqa: BLE001 - an item left open is dismissed by hand, as before
            log.debug("Could not close the %s item: %s", key, e)
    return closed


def bulk_token(ids: Sequence[int]) -> str:
    """QF-200: the address of an exact set of items (a Dismiss all info button's, an Undo's batch), short enough for a
    button's 64 bytes: the same items give the same token, any other set another."""
    return hashlib.sha1(",".join(str(int(i)) for i in sorted(ids)).encode()).hexdigest()[:8]


def info_token(items: Sequence[dict[str, Any]]) -> str:
    """QF-200 (review R2): the address of the info items exactly as drawn: each one's id, time and count, so an item
    written again in place since (a later occurrence folded into it, "Approved" becoming "Published") is another set,
    while a check-time or keep_time refresh, which leaves the time as it was, is not."""
    rows = sorted((int(i["id"]), repr(float(i["updated_at"])), int(i.get("count") or 1)) for i in items)
    return hashlib.sha1(";".join(f"{a}:{b}:{c}" for a, b, c in rows).encode()).hexdigest()[:8]


def dismiss_all_info(db, now: float | None = None, token: str | None = None) -> list[int] | None:
    """Dismiss all info: every open info item, on every page; Needs you is never cleared in bulk. Undo for 30 s.
    QF-200: with `token` (info_token of the info the button was drawn over) it acts only while the open info is
    still exactly that set, as drawn, and returns None otherwise: a replayed or stale tap dismisses nothing, so an item
    that arrived or was written again since is never dismissed with the ones shown."""
    ensure(db)
    now = time.time() if now is None else now
    with db._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, updated_at, count FROM notifications WHERE state = 'open' AND section = 'info'")]
        if token is not None and info_token(rows) != token:
            return None
        ids = sorted(r["id"] for r in rows)
        conn.executemany("UPDATE notifications SET state = 'dismissed', closed_at = ? WHERE id = ? AND state = 'open'",
                         [(now, i) for i in ids])
    if ids:
        db.set_setting(UNDO_KEY, json.dumps({"ids": ids, "until": now + UNDO_SECONDS, "token": bulk_token(ids)}))
        db.set_setting(BULK_DONE_KEY, info_token(rows))
        bump(db)
    return ids


def undo_record(db) -> dict[str, Any]:
    """The last Dismiss all info's Undo record as stored (live, expired or used: {"undone": token}), or {}."""
    try:
        state = json.loads(db.get_setting(UNDO_KEY) or "null")
    except ValueError:
        return {}
    return state if isinstance(state, dict) else {}


def undo_state(db, now: float | None = None) -> dict[str, Any] | None:
    """The Dismiss all info that can still be undone, or None."""
    state = undo_record(db)
    now = time.time() if now is None else now
    return state if state.get("ids") and float(state.get("until", 0)) > now else None


def _superseded(conn, item_id: int) -> bool:
    """QF-200: whether a closed item was replaced: its key has an open item, or a newer one in any state (a later
    occurrence of the same incident, "Posted" after "Approved"). Such an item stays history and is never reopened,
    so the panel keeps one current item per key."""
    row = conn.execute("SELECT dedupe_key FROM notifications WHERE id = ?", (int(item_id),)).fetchone()
    return row is not None and conn.execute(
        "SELECT 1 FROM notifications WHERE dedupe_key = ? AND id <> ? AND (state = 'open' OR id > ?) LIMIT 1",
        (row[0], int(item_id), int(item_id))).fetchone() is not None


def superseded(db, item_id: int) -> bool:
    ensure(db)
    with db._conn() as conn:
        return _superseded(conn, item_id)


def undo_dismiss_all(db, now: float | None = None, token: str | None = None) -> int:
    """Undo of Dismiss all info: its own batch back in the panel. QF-200: `token` binds it to that batch (an Undo for
    an earlier dismissal, or one already used, restores nothing); a member replaced since by a newer item of its key
    stays closed, and one the full panel drops at once is not counted. Returns how many are back in the panel."""
    state = undo_state(db, now)
    if token is not None and (not state or state.get("token") != token):
        return 0
    db.set_setting(UNDO_KEY, json.dumps({"undone": state["token"]}) if state and state.get("token") else "null")
    if not state:
        return 0
    ensure(db)
    with db._conn() as conn:
        ids = [i for i in (int(i) for i in state["ids"]) if not _superseded(conn, i)]
        conn.executemany("UPDATE notifications SET state = 'open', closed_at = NULL WHERE id = ? AND state = 'dismissed'",
                         [(i,) for i in ids])
        _retain(conn, time.time() if now is None else now)
        back = sum(1 for i in ids if (conn.execute("SELECT state FROM notifications WHERE id = ?", (i,)).fetchone()
                                      or ["gone"])[0] == OPEN)
    bump(db)
    return back


def recent(db, days: int = RETAIN_DAYS, limit: int = 30) -> list[dict[str, Any]]:
    """Every item of the last `days`, newest first, open or not (📊 Status › 🗒️ Notices)."""
    ensure(db)
    with db._conn() as conn:
        rows = conn.execute("SELECT * FROM notifications WHERE updated_at >= ? ORDER BY updated_at DESC, id DESC LIMIT ?",
                            (time.time() - days * 86400, limit)).fetchall()
    return [_row(r) for r in rows]


def note(db, item_id: int, text: str) -> None:
    """Why the item's action was not done (its handler's own words), shown on its page until the sender writes the
    item again or an action on it is done; the item stays open (design §10.1: "If not started: the item's body says
    why")."""
    ensure(db)
    with db._conn() as conn:
        conn.execute("UPDATE notifications SET note = ? WHERE id = ?", (clip(plain(text), NOTE_LIMIT) or None,
                                                                         int(item_id)))
    bump(db)


def restore(db, item_id: int) -> str:
    """Puts a dismissed, dropped, expired or handled item back in the panel (Notices › Restore); an info item's day
    in the panel starts again. QF-200: checked against the item's key and the panel in the same transaction, and
    returns what happened: RESTORED; PANEL_FULL (Needs you fills the panel, so the info item stays dropped);
    SUPERSEDED (a newer item of its key exists: it stays history, never a second current item); ALREADY_OPEN;
    NOT_RESTORABLE (gone, or resolved by its own condition)."""
    ensure(db)
    now = time.time()
    with db._conn() as conn:
        row = conn.execute("SELECT state FROM notifications WHERE id = ?", (int(item_id),)).fetchone()
        if row is None:
            return NOT_RESTORABLE
        if row[0] == OPEN:
            return ALREADY_OPEN
        if row[0] not in (DISMISSED, DROPPED, HANDLED, EXPIRED):
            return NOT_RESTORABLE
        if _superseded(conn, item_id):
            return SUPERSEDED
        section = conn.execute("SELECT section FROM notifications WHERE id = ?", (int(item_id),)).fetchone()[0]
        needs = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE state = 'open' AND section = 'needs'").fetchone()[0]
        if section == INFO and needs >= KEEP:
            return PANEL_FULL   # review advisory: the row is left as it was (it stays here, restorable later)
        conn.execute("UPDATE notifications SET state = 'open', closed_at = NULL, updated_at = ? WHERE id = ?",
                     (now, int(item_id)))
        _retain(conn, now)
        after = conn.execute("SELECT state FROM notifications WHERE id = ?", (int(item_id),)).fetchone()[0]
    bump(db)
    return RESTORED if after == OPEN else PANEL_FULL


# ------------------------------------------------------------------ a sender's message, as an item
_TAG = re.compile(r"<[^>]+>")
_LEAD = re.compile(r"^([^\w<&\"'(\[]+)\s*")
NAVIGATION = {"cdash:", "close:", "done:", "expired:"}


def plain(text: str) -> str:
    return html.unescape(_TAG.sub("", str(text or "")))


def clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:·(—-")
    return (cut or text[:limit - 1]) + "…"


_DANGLING = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "of", "on", "or", "so", "that",
             "the", "to", "with"}


def words_within(text: str, fits, least: int = 1) -> str:
    """`text` cut at a word until fits(cut) holds: never mid-word, never an ellipsis, and a cut never ends on a joining
    word ("Piri Reis Map of") or leaves a quote or bracket open. Empty when fewer than `least` content words (or all
    it has) would be left."""
    words = str(text or "").split()
    whole = len(words)

    def ragged(cut: str) -> bool:
        return len(words) < whole and (words[-1].lower().strip(",;:·(—-") in _DANGLING | {""}
                                       or cut.count('"') % 2 == 1 or cut.count("(") > cut.count(")"))
    while words and (not fits(" ".join(words)) or ragged(" ".join(words))):
        words.pop()
    content = lambda ws: sum(w.lower() not in _DANGLING for w in ws)   # noqa: E731
    if content(words) < min(least, content(str(text or "").split())):
        return ""
    return " ".join(words).rstrip(" ,;:·(—-")


_BOLD_HEAD = re.compile(r"^<b>(.+?)</b>(.*)$", re.DOTALL)


def parse(text: str) -> tuple[str, str, str, str]:
    """(emoji, title, subject, body HTML) from a sender's HTML message. The first line is the title, its leading
    emoji apart: its bold part when it starts bold ("❌ <b>Run failed</b>"), else the words before a colon
    ("⚠️ Scheduled posting hit an error: …"), else the line's first clause, cut at a word with no ellipsis. A
    "· <name>" after the bold part is the subject ("📮 <b>Posted</b> · Sigiriya"); any other remainder of the line
    opens the body, so no word is lost."""
    text = str(text or "").strip()
    first, _, rest = text.partition("\n")
    first = first.strip()
    match = _LEAD.match(plain(first))
    emoji = match[1].strip() if match else ""
    head = first[len(emoji):].strip() if emoji and first.startswith(emoji) else first
    body = rest.strip()
    subject, lead = "", ""
    bold = _BOLD_HEAD.match(head)
    if bold:
        title = plain(bold[1]).strip().rstrip(":").strip()
        tail = bold[2].strip()
        if tail.startswith("·") and "<a " not in tail:
            subject = plain(tail).lstrip("· ").strip()
        elif tail:
            lead = tail.lstrip(",:;·—- ").strip()
    else:
        line = plain(head).strip()
        name, colon, after = line.partition(": ")
        if colon and len(name) <= TITLE_LIMIT:
            title, lead = name, html.escape(after.strip())
        else:
            title = line.rstrip(":")
    if len(title) > TITLE_LIMIT:   # rc-notehead: its first clause, never an ellipsis; the body goes on from there,
        line = title = " ".join(title.split())   # so it adds to the heading and never repeats it
        title = re.split(r"[:;.!?] | \(| — ", title, maxsplit=1)[0]
        title = words_within(title, lambda t: len(t) <= TITLE_LIMIT) or title.split()[0]
        rest = line[len(title):].lstrip(" ,;:.—-")
        lead = html.escape(rest[:1].upper() + rest[1:]) + (" " + lead if lead else "")
    if lead:
        body = lead + ("\n" + body if body else "")
    return emoji, title or "Notice", subject, body


def actions_from(buttons: Any) -> list[dict[str, str]]:
    """A sender's buttons as an item's actions: navigation (🏠, Close) is dropped, the panel has its own."""
    out: list[dict[str, str]] = []
    rows = buttons if isinstance(buttons, list) else []
    for row in rows:
        for b in (row if isinstance(row, list) else [row]):
            if isinstance(b, dict) and b.get("callback_data") and b["callback_data"] not in NAVIGATION:
                out.append({"text": str(b.get("text", "")), "callback_data": str(b["callback_data"])})
    return out


class Outcome(str):
    """A handler's reply that also says whether its action was done (Re-render started, updates being applied).
    An item's action is judged by `done`, never by the reply's words: a topic called "Notre-Dame" is not a
    refusal. It is a str, so every earlier reader of the reply (a toast, a dashboard line, a test) is unchanged."""

    done: bool

    def __new__(cls, text: str, done: bool) -> Self:
        reply = super().__new__(cls, text)
        reply.done = bool(done)
        return reply


ITEM_FIELDS = ("section", "key", "subject", "run", "replace", "actions")   # the clean chat's, for say()


def say(send, text: str, **kw: Any) -> Any:
    """Calls a notice sender (TelegramApprovalBot.notify, a coordinator's _alert, or a test's stand-in for either)
    with the text and only the keywords it takes; None values are left out. The clean chat's item fields (section,
    key, run, replace, actions: UI-01) are for the real bot; a stand-in that records only the text still gets it,
    and an error inside the sender is never mistaken for a signature mismatch. With the clean chat off the item
    fields are left out altogether: the earlier chat's senders are called exactly as before UI-01."""
    from . import config
    clean = bool(getattr(config, "TELEGRAM_CLEAN_CHAT", False))
    kw = {k: v for k, v in kw.items() if v is not None and (clean or k not in ITEM_FIELDS)}
    try:
        params = list(inspect.signature(send).parameters.values())
    except (TypeError, ValueError):   # a callable with no readable signature: the text alone
        return send(text)
    if any(p.kind is p.VAR_KEYWORD for p in params):
        return send(text, **kw)
    names = {p.name for p in params if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)}
    return send(text, **{k: v for k, v in kw.items() if k in names})


UNCONFIRMED_PREFIX = "unconfirmed:"   # a run's upload of unknown outcome: its It posted / It didn't post item


def upload_question(key: str) -> list[dict[str, str]]:
    """The two answers that settle an upload of unknown outcome (main._settle_upload), for the run key `key`."""
    return [{"text": "✅ It posted", "callback_data": f"pubok:{key}"},
            {"text": "🔁 It didn't post", "callback_data": f"pubno:{key}"}]


TRY_AGAIN = "🔁 Try again"
# RC-LLMFAIL M4: a topic whose runs stop on a provider outage this many times in a row is set aside, so a provider
# that keeps failing (or a request that always times out) never retries one topic at the head of the queue for ever
OUTAGE_STOP_CAP = 3
OUTAGE_CAP_REASON = (f"stopped by a provider outage {OUTAGE_STOP_CAP} times in a row; check the provider, then put "
                     "it back in the queue")
OUTAGE_STREAK_PREFIX = "outage-streak:"   # topic -> {"count": outage stops in a row, "step": the step they stopped at}
OUTAGE_CAPPED_PREFIX = "outage-capped:"   # a run whose outage stop set its topic aside (the cap) -> "1"


def note_outage(db, run_id: str, headline: str) -> None:
    """Records that a provider outage stopped `run_id` ("Gemini and Claude were unavailable"): its ending says so and
    offers Try again, and its topic stays queued (L-3, U-12). Read across processes (the worker writes, the bot
    reads)."""
    db.set_setting(OUTAGE_PREFIX + run_id, str(headline or "The AI provider was unavailable"))


def clear_outage(db, run_id: str) -> None:
    """The run starts again, or it ended for another reason (RC-LLMFAIL M2): an earlier outage no longer describes
    it, so its card and item never say an outage (nor offer Try again) for a later content failure. Its topic's
    outage hold ends with it (db.outage_hold reads this record)."""
    for key in (OUTAGE_PREFIX + run_id, OUTAGE_CAPPED_PREFIX + run_id):
        if db.get_setting(key):
            db.set_setting(key, "")


def outage_of(db, run_id: str) -> str:
    """What was unavailable when a provider outage stopped `run_id`, or "" when no outage stopped it."""
    try:
        return str(db.get_setting(OUTAGE_PREFIX + run_id) or "")
    except Exception:  # noqa: BLE001 - read while a failure is being reported: never raises over it
        return ""


def outage_capped(db, run_id: str) -> bool:
    """Whether `run_id`'s outage stop was its topic's OUTAGE_STOP_CAP-th in a row, so the topic was set aside (M4)."""
    try:
        return bool(db.get_setting(OUTAGE_CAPPED_PREFIX + run_id))
    except Exception:  # noqa: BLE001 - read while a failure is being reported
        return False


def _streak(db, topic_id: str) -> dict[str, Any]:
    try:
        value = json.loads(db.get_setting(OUTAGE_STREAK_PREFIX + topic_id) or "{}")
    except (TypeError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def count_outage_stop(db, topic_id: str, run_id: str, step: int | None) -> bool:
    """Counts an outage stop of `topic_id`'s run at progress step `step` (RC-LLMFAIL M4). The count runs per topic and
    starts again only at a stop further on than every earlier stop of the streak (that run got past where they all
    stopped: round 3, L4; stops taking turns between two steps used to start it again for ever). Returns True when
    this stop is the OUTAGE_STOP_CAP-th in a row: the topic is then set aside (the caller records it 'failed'), the run
    is marked so its ending says why, and the count starts again. No time window; only a success ends it otherwise."""
    step = int(step or 0)
    last = _streak(db, topic_id)
    furthest = int(last.get("step") or 0)
    count = 1 if not last or step > furthest else int(last.get("count") or 0) + 1
    if count >= OUTAGE_STOP_CAP:
        db.set_setting(OUTAGE_STREAK_PREFIX + topic_id, "")
        db.set_setting(OUTAGE_CAPPED_PREFIX + run_id, "1")
        return True
    db.set_setting(OUTAGE_STREAK_PREFIX + topic_id, json.dumps({"count": count, "step": max(step, furthest)}))
    return False


def settle_outage_streak(db, topic_id: str) -> None:
    """A run of `topic_id` succeeded (RC-LLMFAIL M4): the count of its outage stops ends. A content failure does not
    end it (round 3, L4: it is not progress)."""
    if _streak(db, topic_id):
        db.set_setting(OUTAGE_STREAK_PREFIX + topic_id, "")


def release_hold(db, topic_id: str, run_id: str) -> None:
    """The run that holds `topic_id` cannot be resumed any more (its files are gone: round 3, L3): the hold ends, so
    the topic can be rendered again (a hold another run holds is left as it is)."""
    if db.get_setting(OUTAGE_HOLD_PREFIX + topic_id) == run_id:
        db.set_setting(OUTAGE_HOLD_PREFIX + topic_id, "")


def hold_for_outage(db, topic_id: str, run_id: str) -> None:
    """A run an outage stopped after its work was worth keeping holds its topic (RC-LLMFAIL M3, db.outage_hold): the
    schedule, a Render or a fresh Try again never makes it a second time; Try again (Re-render) resumes this run."""
    db.set_setting(OUTAGE_HOLD_PREFIX + topic_id, run_id)


def outage_body(headline: str, late: bool, kept: str = "", capped: bool = False) -> str:
    """A run an outage stopped, as its item and card say it: the cause, that the topic is not the problem, and the
    way back. Its work worth keeping: the topic waits for this run (never made twice), and Try again (Re-render)
    continues from where it stopped; else Try again starts the topic again. After OUTAGE_STOP_CAP stops in a row
    the topic is set aside instead (M4), with the reason."""
    resume = (f"Re-render continues from where it stopped, keeping {kept}." if late and kept else
              "Re-render continues from where it stopped." if late else "")
    if capped:
        return (f"Nothing was posted. {headline}. The topic is set aside: {OUTAGE_CAP_REASON}."
                + (f" {resume}" if resume else ""))
    if late:
        return (f"Nothing was posted. {headline} (a provider outage, not a problem with the topic). The topic waits "
                "for this run: it is not made again meanwhile, and Try again continues from where it stopped"
                + (f", keeping {kept}." if kept else "."))
    return (f"Nothing was posted. {headline} (a provider outage, not a problem with the topic), so the topic stays "
            "in the queue. Try again starts the topic again.")


def try_again_action(db, run_id: str, late: bool) -> dict[str, str]:
    """The outage's way back: 🔁 Try again, a Re-render when the run's work is worth keeping, else the topic started
    again (qretry names this run, so a Try again after the topic was made again is refused: M3). A run whose stop
    set its topic aside (M4) offers what any set-aside failure does: Re-render, or Back to the queue."""
    from .telegram_images import topic_ref
    run = db.get_run(run_id) or {}
    key = db.run_key(run_id)
    if outage_capped(db, run_id):
        if late or not run.get("topic_id"):
            return {"text": "Re-render", "callback_data": f"rerender:{key}"}
        return {"text": "Back to the queue", "callback_data": f"requeue:{topic_ref(run['topic_id'])}"}
    if late or not run.get("topic_id"):
        return {"text": TRY_AGAIN, "callback_data": f"rerender:{key}"}
    return {"text": TRY_AGAIN, "callback_data": f"qretry:{key}"}


def failure_actions(db, run_id: str) -> list[dict[str, str]]:
    """A failed run's item actions (design §10.2, the failure card's own choice): Re-render once its script passed
    the fact check (src/resume_points.py), else Back to the queue; then Details (its review history). A run a
    provider outage stopped offers 🔁 Try again instead (L-3)."""
    from .config import OUTPUT_DIR
    from .resume_points import worth_resuming
    from .telegram_images import topic_ref
    try:   # it is called while a failure is being reported: it never raises over the failure it describes
        run = db.get_run(run_id) or {}
        late = bool(run) and worth_resuming(OUTPUT_DIR / run_id, run)
        key = db.run_key(run_id) if run else run_id
    except Exception:  # noqa: BLE001
        run, late, key = {}, False, run_id
    out = []
    if run.get("status") == "publish_unknown":
        # QF-187: an upload of unknown outcome (stopped at its deadline mid-upload) asks the one question that
        # settles it; Back to the queue or Re-render could post the topic twice
        return upload_question(key) + [{"text": "Details", "callback_data": f"chist:{key}"}]
    if run and db.not_posted_choice(run_id) in db.CHOICE_HOLDS:   # after "It didn't post" (QF-166 ruling)
        from .posting_view import not_posted_buttons
        return not_posted_buttons(db, run_id) + [{"text": "Details", "callback_data": f"chist:{key}"}]
    if run and run.get("status") == "failed" and outage_of(db, run_id):
        try:
            out.append(try_again_action(db, run_id, late))
        except Exception:  # noqa: BLE001
            pass
    elif late:
        out.append({"text": "Re-render", "callback_data": f"rerender:{key}"})
    elif run.get("topic_id"):
        out.append({"text": "Back to the queue", "callback_data": f"requeue:{topic_ref(run['topic_id'])}"})
    out.append({"text": "Details", "callback_data": f"chist:{key}"})
    return out


def links_from(buttons: Any) -> list[str]:
    """Link buttons (url) as body lines: an item page's buttons only act or open screens."""
    out = []
    for row in (buttons if isinstance(buttons, list) else []):
        for b in (row if isinstance(row, list) else [row]):
            if isinstance(b, dict) and b.get("url") and not b.get("callback_data"):
                out.append(f'<a href="{html.escape(str(b["url"]), quote=True)}">{html.escape(str(b.get("text", "Open")))}</a>')
    return out


# ------------------------------------------------------------------ drawing
def tg_len(text: str) -> int:
    """Characters as Telegram counts them: after entities, in UTF-16 units."""
    return len(plain(text).encode("utf-16-le")) // 2


def set_checks(db, complete: bool) -> None:
    """Records whether the last condition scan read every condition (QF-188); written only when it changes."""
    value = "ok" if complete else "failed"
    if db.get_setting(CHECKS_KEY) != value:
        db.set_setting(CHECKS_KEY, value)
        bump(db)


def checks(db) -> str:
    """The last condition scan: "ok", "failed", or "" when none has finished yet (a fresh pin)."""
    try:
        return str(db.get_setting(CHECKS_KEY) or "")
    except sqlite3.Error:
        return "failed"


def header(needs: int, info: int, dismissed: int = 0, checked: str = "ok") -> str:
    """The first line, which the pin strip shows. The verb agrees with the count. QF-188: an empty panel says All
    clear only after a scan read every condition ("ok"); a fresh or failed scan says the checks are incomplete, and
    a failed one says so beside the counts too."""
    if not needs and not info and not dismissed and checked != "ok":
        return "🔔 <b>Checks incomplete</b>"
    return _header(needs, info, dismissed) + (" · checks incomplete" if checked == "failed" else "")


def _header(needs: int, info: int, dismissed: int = 0) -> str:
    if dismissed:
        lead = f"<b>{needs} {'needs' if needs == 1 else 'need'} you</b>" if needs else "Nothing needs you"
        return f"🔔 {lead} · {dismissed} info dismissed"
    if not needs and not info:
        return "🔔 <b>All clear</b>"
    if not needs:
        return f"🔔 Nothing needs you · {info} info"
    lead = f"<b>{needs} {'needs' if needs == 1 else 'need'} you</b>"
    return f"🔔 {lead} · {info} info" if info else f"🔔 {lead}"


def when(ts: float, now: float) -> str:
    """A moment as a Telegram date-time entity (relative within 12 h, weekday and time after), with the
    operator-zone time as its text for clients that do not draw the entity."""
    from .local_time import show
    recent_ = now - ts < 12 * 3600
    fallback = show(ts, "%H:%M" if recent_ else "%a %H:%M")
    return f'<tg-time unix="{int(ts)}" format="{"r" if recent_ else "wt"}">{html.escape(fallback)}</tg-time>'


def checked_line(item: dict[str, Any], now: float) -> str:
    """A condition item's time (UI-01g, operator 2026-11-14): not when it was first raised, which makes a current
    item look old, but when it was last found to hold: "still true · checked Sat 14:32". The weekday is always
    there (the entity's format is the one the panel already uses for a day and a time), so a panel nobody has
    drawn for days cannot pass for today's. A check older than CHECK_FRESH_SECONDS claims nothing: "not checked
    since …" (the conditions could not be derived, or one is still being counted)."""
    from .local_time import show
    at = float(item.get("checked_at") or item["updated_at"])
    minute = int(at) // 60 * 60   # the minute it shows: a check every 20 s is then at most one edit a minute
    stamp = f'<tg-time unix="{minute}" format="wt">{html.escape(show(minute, "%a %H:%M"))}</tg-time>'
    return f"still true · checked {stamp}" if now - at < CHECK_FRESH_SECONDS else f"not checked since {stamp}"


_CHECKED = re.compile(r'(still true · checked <tg-time unix=")(\d+)("[^>]*>)[^<]*(</tg-time>)')


def check_times(text: str) -> list[int]:
    """The check times a drawn panel shows on its "still true" lines (each is the minute of a real check)."""
    return [int(m[2]) for m in _CHECKED.finditer(str(text or ""))]


def only_check_times_differ(drawn: str, text: str) -> bool:
    """Whether a new render of the panel differs from the one drawn in nothing but the time of the last check on
    its "still true" lines (operator ruling, 2026-11-14): such a render is drawn only once the time on screen is
    CHECK_SHOWN_SECONDS old (telegram_layout.Layout.draw_notifications). Everything else is a real change and is
    drawn at once: an item added, closed or written again, a count, a page, and "still true" becoming "not checked
    since" (that line is not matched here, so a check that stopped is said within CHECK_FRESH_SECONDS as before)."""
    blank = r"\g<1>\g<3>\g<4>"
    return drawn != text and _CHECKED.sub(blank, str(drawn or "")) == _CHECKED.sub(blank, str(text or ""))


def _meta(item: dict[str, Any], now: float) -> str:
    condition = str(item.get("dedupe_key") or "").startswith(CONDITION_PREFIX)
    parts = [checked_line(item, now) if condition else when(float(item["updated_at"]), now)]
    if int(item.get("count") or 1) > 1:
        parts.append(f"×{int(item['count'])}")
    return "<i>" + " · ".join(parts) + "</i>"


def _heading(item: dict[str, Any], run_key=None, room: int = HEADING_ROOM) -> str:
    """The item's emoji, bold event, short subject and run ("🎬 Review waiting · Nazca Lines · run 53"), within
    `room` visible units (rc-notehead; QF-216: an uncapped subject pushed a list page past the transport's cut). Too
    long: the run goes first; then the run's place when it fits whole (shown_items sets it); then the subject cut
    at words, never below two content words; then the event's last words. Never an ellipsis, never a word cut."""
    lead = (item["emoji"] + " ") if item.get("emoji") else ""
    title, subject, place = item["title"], str(item.get("subject") or ""), str(item.get("place") or "")
    run = f"run {run_key(item['run_id']) if run_key else item['run_id']}" if item.get("run_id") else ""
    fits = lambda event, *tail: tg_len(" · ".join([lead + event, *[t for t in tail if t]])) <= room   # noqa: E731
    if fits(title, subject, run):
        tail = [subject, run]
    elif fits(title, subject) or not subject:
        tail = [subject]
    elif place and fits(title, place):
        tail = [place]
    else:
        subject = subject.replace('"', "")   # a quoted name cut at words is never left open
        cut = words_within(subject, lambda t: fits(title, t), least=2)
        while not cut and len(title.split()) > 1:
            title = words_within(title, lambda t: len(t) < len(title))
            cut = words_within(subject, lambda t: fits(title, t), least=2)
        tail = [cut]
    return html.escape(lead) + f"<b>{html.escape(title)}</b>" + "".join(f" · {html.escape(t)}" for t in tail if t)


def lines_of(body: str) -> str:
    """The at most two plain lines a list item shows (≤ 140 characters, cut at a word)."""
    text = plain(body)
    lines = [ln.strip(" •") for ln in text.splitlines() if ln.strip(" •")]
    return clip(" ".join(lines[:2]) if lines else "", LINES_LIMIT)


def list_entry(n: int, item: dict[str, Any], now: float, run_key=None) -> str:
    lines = lines_of(item.get("body", ""))
    return "\n".join(x for x in (f"{CIRCLED[n]} {_heading(item, run_key)}", html.escape(lines) if lines else "",
                                 _meta(item, now)) if x)


def pages(items: Sequence[dict[str, Any]], now: float, run_key=None) -> list[list[dict[str, Any]]]:
    """Items packed into list pages: at most 5 a page and 3,600 characters with the header and headings; an item
    is never split across pages, and Needs you comes first (the items' order). The HTML is counted, not only the
    text Telegram shows, so the presentation layer's 4,000-character cut never shortens a page. A page never holds
    more items than there are numbers (CIRCLED): every item has its own number and its own button (UI-01g)."""
    out: list[list[dict[str, Any]]] = []
    page: list[dict[str, Any]] = []
    size = 80  # the header, the page line and the section headings
    for item in items:
        cost = len(list_entry(0, item, now, run_key)) + 24
        if page and (len(page) >= min(PAGE_ITEMS, len(CIRCLED)) or size + cost > PAGE_CHARS):
            out.append(page)
            page, size = [], 80
        page.append(item)
        size += cost
    if page:
        out.append(page)
    return out


def page_of(items: Sequence[dict[str, Any]], item_id: int, now: float, run_key=None) -> int | None:
    """The list page (from 1) that holds an open item, as pages() packs the list; None when it is not open. An
    item page's "← Back to list" goes there (QF-153), wherever the item was opened or stepped to from."""
    for no, page in enumerate(pages(items, now, run_key), 1):
        if any(i["id"] == item_id for i in page):
            return no
    return None


def pager_row(page: int, last: int, callback) -> list[dict[str, str]]:
    """Only the arrows that lead somewhere new (design §6.1): ⏮ past page 2, ◀ past page 1, ▶ before the last,
    ⏭ two or more before it. Each takes an equal share of the row; the counter is in the text."""
    row = []
    if page > 2:
        row.append({"text": "⏮", "callback_data": callback(1)})
    if page > 1:
        row.append({"text": "◀", "callback_data": callback(page - 1)})
    if page < last:
        row.append({"text": "▶", "callback_data": callback(page + 1)})
    if page < last - 1:
        row.append({"text": "⏭", "callback_data": callback(last)})
    return row


def view(db) -> dict[str, Any]:
    try:
        state = json.loads(db.get_setting(VIEW_KEY) or "{}")
    except ValueError:
        state = {}
    return state if isinstance(state, dict) else {}


def set_view(db, page: int = 1, item: int | None = None, came_from: int = 1, tapped: float | None = None,
             part: int = 1) -> None:
    """The panel's view: the list page, or the item open (with the list page it came from) and the part of its
    body shown (a long body is paged: _item_body)."""
    db.set_setting(VIEW_KEY, json.dumps({"page": max(1, int(page)), "item": item, "from": max(1, int(came_from)),
                                         "tapped": time.time() if tapped is None else tapped,
                                         "part": max(1, int(part))}))


def _named(db, item: dict[str, Any], seen: dict) -> dict[str, Any]:
    """rc-notehead F4: a run item headed by its run as it stands (db.run_names: short title, and the place the
    heading falls back to), so a row stored with the long run_label reads in the new form with no rewrite. A
    subject a sender chose (not the run's label or name) is kept."""
    run = item.get("run_id")
    if not run or not hasattr(db, "run_names"):
        return item
    if run not in seen:
        seen[run] = db.run_names(run)
    names, subject = seen[run], str(item.get("subject") or "")
    if not names or not (subject == (names[0] or names[1]) or run_labelled(db, run, subject)):
        return item
    return {**item, "subject": names[0] or names[1], "place": names[1] if names[0] else ""}


def shown_items(db) -> list[dict[str, Any]]:
    """The open items as the panel heads them (_named), in open_items' order."""
    seen: dict = {}
    return [_named(db, i, seen) for i in open_items(db)]


def render(db, now: float | None = None, run_key=None) -> tuple[str, list[list[dict[str, str]]]]:
    """The panel as it stands: the item page when one is open, else the list page in view."""
    now = time.time() if now is None else now
    items = shown_items(db)
    state = view(db)
    undo = undo_state(db, now)
    needs = sum(1 for i in items if i["section"] == NEEDS)
    info = len(items) - needs
    head = header(needs, info, len(undo["ids"]) if undo else 0, checks(db))
    if state.get("item"):
        item = get(db, state["item"])
        if item:
            item = _named(db, item, {})
            return _item_page(item, items, head, now, run_key, int(state.get("from") or 1),
                              int(state.get("part") or 1))
    return _list_page(items, head, int(state.get("page") or 1), undo, now, run_key)


def _list_page(items, head, page_no, undo, now, run_key):
    # QF-200: Undo is its own batch's (nundo:<token>), Dismiss all info the info drawn here (nall:<token>)
    batch = (undo.get("token") or bulk_token(undo["ids"])) if undo else ""
    undoing = [{"text": "↩️ Undo", "callback_data": f"nundo:{batch}"}] if undo else []
    if not items and "Checks incomplete" in head:   # QF-188: nothing is claimed until every condition was read
        text = head + ("\n\nSome checks could not run yet, so this list may be missing something. They are tried "
                       "again every 20 seconds.\n<i>New items arrive here; the ones that need you ring once.</i>")
        return text, ([undoing] if undoing else [])
    if not items:
        text = head + "\n\nNothing needs you, and there is nothing new.\n<i>New items arrive here; the ones that need you ring once.</i>"
        return text, ([undoing] if undoing else [])
    book = pages(items, now, run_key)
    page_no = min(max(1, page_no), len(book))
    shown = book[page_no - 1]
    blocks = [head + (f"\n<i>Page {page_no} of {len(book)}</i>" if len(book) > 1 else "")]
    section = None
    for n, item in enumerate(shown):
        entry = list_entry(n, item, now, run_key)
        if item["section"] != section:
            section = item["section"]
            entry = ("<b>Needs you</b>" if section == NEEDS else "<b>Info</b>") + "\n" + entry
        blocks.append(entry)
    rows = [[{"text": CIRCLED[n], "callback_data": f"n:{item['id']}"} for n, item in enumerate(shown)]]
    info = [i for i in items if i["section"] == INFO]
    if undoing:
        rows.append(undoing)
    elif info:
        rows.append([{"text": "Dismiss all info", "callback_data": f"nall:{info_token(info)}"}])
    pager = pager_row(page_no, len(book), lambda p: f"np:{p}")
    if pager:
        rows.append(pager)
    return "\n\n".join(blocks), rows


def members_text(item: dict[str, Any], now: float) -> str:
    """QF-185: an aggregated item's earlier occurrences on its page, newest first, folded: "Earlier (2):" and one line
    each (its time, its subject and the start of its text). Empty for an item counted once."""
    from .local_time import show
    members = list(item.get("members") or [])
    if not members:
        return ""
    lines = []
    for m in reversed(members):
        at = float(m.get("at") or 0)
        stamp = show(at, "%H:%M" if now - at < 12 * 3600 else "%a %H:%M")
        what = " · ".join(x for x in (str(m.get("subject") or ""), str(m.get("body") or "")) if x)
        lines.append(html.escape(clip(f"{stamp} · {what}" if what else stamp, LINES_LIMIT)))
    while len(lines) > 1 and len("\n".join(lines)) > MEMBERS_SHOWN:
        lines.pop()
    more = f"\n… and {len(members) - len(lines)} earlier" if len(lines) < len(members) else ""
    return f"<i>Earlier ({len(members)}):</i>\n<blockquote expandable>" + "\n".join(lines) + f"{more}</blockquote>"


def _linked(body: str) -> str:
    """A body as a quote's text: its links kept as links (QF-216: a notice's stored link became inert text), every
    other tag dropped; an <a> left open is closed and a stray </a> dropped, so the quote is always valid."""
    from .telegram_pages import _tokens
    out, open_ = [], False
    for kind, token, name, _ in _tokens(body):
        if kind == "text":
            out.append(token)
        elif name == "a" and kind == "open" and not open_:
            out.append(token)
            open_ = True
        elif name == "a" and kind == "close" and open_:
            out.append(token)
            open_ = False
    return " ".join("".join(out).split()) + ("</a>" if open_ else "")   # one line, as telegram_ui.quote


def _item_body(body: str, part: int = 1) -> tuple[str, int]:
    """An item page's text and the number of parts it has: a short body as it is; a long one as its first lines,
    then the rest in one folded quote with its links kept (the whole when its first line is too long to show whole
    above it; never nested: a body with its own quote is kept as it is). Nothing is cut (QF-216: a 5,118-character
    notice lost its failure reason past a 1,200-character quote): a body longer than BODY_ROOM is shown in parts,
    `part` (from 1) being the one shown."""
    from .telegram_pages import shown_len, split
    body = (body or "").strip()
    if not body:
        return "", 1
    if tg_len(body) <= PLAIN_BODY or "<blockquote" in body:
        chunks = split(body, BODY_ROOM)
        return chunks[min(max(1, part), len(chunks)) - 1], len(chunks)
    # UI-01h: the opening is said once. The lines shown whole above the quote are not quoted again (a blocked
    # booking's page said "Not posted: <label> ... because:" twice); a first line too long to show whole is cut
    # above, and the quote keeps it whole.
    lines = [ln for ln in body.splitlines() if plain(ln).strip(" •")]
    raw = [plain(ln) for ln in lines]
    shown = 0
    for n in (2, 1):
        if len(raw) > n and len(" ".join(" ".join(ln.strip(" •") for ln in raw[:n]).split())) <= LINES_LIMIT:
            shown = n
            break
    if not shown:
        opening, rest = html.escape(lines_of(body)), _linked(body)
    else:
        opening = html.escape(clip(" ".join(ln.strip(" •") for ln in raw[:shown]), LINES_LIMIT))
        rest = _linked("\n".join(lines[shown:]))
    chunks = split(rest, BODY_ROOM - shown_len(opening) - 1)
    part = min(max(1, part), len(chunks))
    quoted = f"<blockquote expandable>{chunks[part - 1]}</blockquote>"
    return (opening + "\n" + quoted if part == 1 else quoted), len(chunks)


def action_ref(action: dict[str, str]) -> str:
    """An item-page button's address: a short hash of the action it runs, not its place, so a sender that updates
    the item's actions while its page is open can never make a tap run another action than the one shown."""
    return hashlib.sha1(str(action.get("callback_data", "")).encode()).hexdigest()[:6]


def find_action(item: dict[str, Any], ref: str) -> dict[str, str] | None:
    """The item's action a tap addressed (action_ref), or None when the item no longer offers it."""
    return next((a for a in item.get("actions") or [] if action_ref(a) == ref), None)


PANEL_OPENERS = {"rvshow"}   # actions that open a panel of their own (they keep their emoji, as a screen's button)


def opens_a_screen(callback: str) -> bool:
    """Whether an action opens a dashboard screen or a panel (the item page stays open) rather than acting."""
    from .telegram_ui import replayable
    return replayable(callback) or str(callback).partition(":")[0] in PANEL_OPENERS


def action_label(action: dict[str, str]) -> str:
    """An item-page button's label (design §6.1): an action carries no emoji ("Resend for review", "Undo
    approval"); a button that opens a screen keeps its screen's emoji ("🗓️ Posting")."""
    text = " ".join(str(action.get("text", "")).split())
    if opens_a_screen(action.get("callback_data", "")):
        return text
    bare = _LEAD.sub("", text, count=1).strip()
    return bare[:1].upper() + bare[1:] if bare else text


def _item_page(item, items, head, now, run_key, came_from, part=1):
    open_ = item["state"] == OPEN
    back = [{"text": "← Back to list", "callback_data": f"np:{came_from}"}]
    if not open_:   # an item that left by its time while its page was open is said as what happened
        mark = "🗒️" if item["state"] == EXPIRED else "✅"
        gone = GONE_WORDS.get(item["state"], GONE_WORDS[""])
        return head + "\n\n" + _heading(item, run_key) + f"\n{mark} {gone}", [back]
    # QF-153 (operator 2026-12-03): no "Needs you · N of M" line under the header. It read as a second count and
    # nothing on the page acted on it; the pin strip now reads "🔔 2 need you · ⛔ Blocked at the release gate…".
    # The reason an action was not done comes first, under the title (QF-216): a long body never pushes it out.
    refused = f"⚠️ <i>Not done: {html.escape(item['note'])}</i>" if item.get("note") else ""
    body, count = _item_body(item.get("body", ""), part)
    part = min(max(1, part), count)
    shown = f"<i>Part {part} of {count}</i>" if count > 1 else ""
    parts = [head, "\n".join(x for x in (_heading(item, run_key, NOTE_LIMIT), refused, shown, body,
                                         members_text(item, now), _meta(item, now)) if x)]
    from .telegram_ui import label
    verbs = [{"text": label(action_label(a)), "callback_data": f"n:{item['id']}:{action_ref(a)}"}
             for a in item["actions"]]
    if not str(item.get("dedupe_key", "")).startswith(CONDITION_PREFIX):   # a condition resolves itself: no Dismiss
        verbs.append({"text": "Dismiss", "callback_data": f"n:{item['id']}:{DISMISS}"})
    rows = [verbs[k:k + 3] for k in range(0, len(verbs), 3)]
    # A long body's parts (QF-216): the whole saved text is reachable, one part a page, in place.
    steps = [{"text": text, "callback_data": f"n:{item['id']}:{PART}{to}"}
             for text, to, offered in ((f"◀ Part {part - 1}", part - 1, part > 1),
                                       (f"Part {part + 1} ▶", part + 1, part < count)) if offered]
    return "\n\n".join(parts), rows + ([steps] if steps else []) + [_item_nav(item, items, now, run_key, came_from)]


def part_of(verb: str) -> int | None:
    """The part a long item's step button opens (n:<id>:p<k>), or None for any other verb."""
    return int(verb[len(PART):]) if verb.startswith(PART) and verb[len(PART):].isdigit() else None


def _item_nav(item, items, now, run_key, came_from) -> list[dict[str, str]]:
    """An open item page's last row (QF-153): ◀ · ← Back to list · ▶. The arrows step through the list's order
    (Needs you newest first, then Info newest first, across the sections) and appear only where they lead
    somewhere (design §6.1); an item has no ⏮/⏭. A step is the list's own "n:<item>" tap, so a neighbour that
    closed before the tap gets the closed-item page. Back opens the list page that holds the item shown."""
    where = next((k for k, i in enumerate(items) if i["id"] == item["id"]), None)
    row = [{"text": "← Back to list", "callback_data": f"np:{page_of(items, item['id'], now, run_key) or came_from}"}]
    if where is None:
        return row
    if where > 0:
        row.insert(0, {"text": "◀", "callback_data": f"n:{items[where - 1]['id']}"})
    if where < len(items) - 1:
        row.append({"text": "▶", "callback_data": f"n:{items[where + 1]['id']}"})
    return row
