"""
src/notifications.py
====================
The pinned notifications panel's items (UI-01, design docs/design/telegram-clean-chat-2026-11-11.md §6.1, §8, §9).

Every sender writes an item here; nothing a sender says becomes a message of its own. The renderer
(telegram_layout) draws the items into the one pinned panel, switched by editing the same message. Its default view
is the phone layout (design note 2026-12-18, operator ruling 2026-12-19): the top Needs-you entry open with its own
buttons (its heading leads the pin strip), the other entries one line and one number each under it ("Also
waiting"), and info and parked (Later) items folded to a line each, with their own lists. Acting on the open item
opens the next one in place, with a line that says what was done (and Undo for a Dismiss or Later).

An item is **Needs you** when nothing happens until the operator acts, or something is wrong that only the operator
can fix; everything else is **info** (it can wait). Which of the two a message is, or whether it only leaves a line in
🗒️ What happened, is read from src/message_table.py by its key (rc92). Items with the same `dedupe_key` that are
still open are one item (the latest text, a count shown as ×n); replaceable keys (a weekly digest, the release notice) replace the older text instead.
The panel shows the last 50 items; Needs-you items are never dropped; every row stays 90 days for 📊 Status ›
🗒️ What happened.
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

from .db import OUTAGE_HOLD_PREFIX
from .db import RUN_OUTAGE_PREFIX as OUTAGE_PREFIX
from .token_mask import meta_tokens

log = logging.getLogger(__name__)
NEEDS, INFO = "needs", "info"
KEEP = 50                  # items the panel shows; the oldest info items go first, Needs you never
RETAIN_DAYS = 90           # every row's life in the database (the Notices screen), as alerts had
# The phone layout (design note 2026-12-18, operator ruling 2026-12-19): the top Needs-you entry open, the others a line
# each under it, info and Later folded to a line each.
PHONE_COLS = 32            # visible units (tg_len) a phone line holds at the largest text size (grill 5)
LIST_LINE = 32             # an Also waiting / Info / Later line's room, its number included: it never wraps
OPEN_LINES = 6             # phone lines the open item's body shows open; past them it folds (and pages) (grill 1)
FOLDED_LINES = 3           # lines a folded (expandable) quote shows closed
LIST_ROOM = 6              # other Needs-you entries one page of Also waiting lists
ARROWS_PAST = 7            # ◀ ▶ under Also waiting only with more entries than this
INFO_ROOM = 10             # lines a page of the info list holds
CAN_WAIT = 3               # things that can wait named on the pinned card when nothing needs you
TEXT_LIMIT = 4096
TITLE_LIMIT = 40           # a title shows whole on the list
# A list heading's room, in Telegram's visible units (tg_len): icon, event, short subject and run, never an ellipsis
# (rc-notehead). The phone shows about 34 of them a line after the item's number, so a heading takes one or two
# lines (50 + "① " is under two of them), and "run N" stays with most events (rc-notehead rounds 1c and 3).
HEADING_ROOM = 50
LINES_LIMIT = 140          # the two plain lines under a title on the list
QUOTE_LIMIT = 1200         # a reason a sender quotes whole in one notice (main, posting_view sizing)
BODY_ROOM = 2800          # displayed characters of an item's body one item page shows; a longer body is paged
PLAIN_BODY = 280           # an item page shows a body this short as it is; a longer one folds
NOTE_LIMIT = 200           # why an action was not done, on the item's page
MEMBERS_KEEP = 20          # QF-185: the earlier occurrences an aggregated (×n) item keeps, newest last
MEMBERS_SHOWN = 600        # ... and the characters of them its page shows, folded
PUSH_REPEAT_SECONDS = 6 * 3600   # an open item's key rings again only after this
DISMISSED_GAP = 25 * 3600        # a dismissed message not said for this long has happened again (a daily one has not)
DISMISSED_FOR = 7 * 24 * 3600    # and nothing stays silent longer than this, however often it is said
UNDO_SECONDS = 30          # Dismiss all info, and a single Dismiss or Later, can be undone this long
RETURN_SECONDS = 120       # the panel returns to its default view after this without a tap
INFO_SECONDS = 24 * 3600   # an info item of no known kind leaves the panel this long after it was last written
#                            (UI-01g); each kind has its own hours (message_table.Kind.hours, rc93)
BACK_ONLINE_SECONDS = 12 * 3600   # ... and the info "Back online" after this (a night), or once Posting or History opens
CHECK_FRESH_SECONDS = 120  # a condition's last check counts as "still true" this long (it is checked every 20 s)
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
GONE_WORDS = {EXPIRED: "This is older: it stands in 📊 Status › 🗒️ What happened.",
              DISMISSED: "Dismissed: 📊 Status › 🗒️ What happened keeps it.",   # QF-200
              "": "This has been dealt with."}
RESTORED, PANEL_FULL, SUPERSEDED, ALREADY_OPEN, NOT_RESTORABLE = "restored", "full", "superseded", "open", "gone"
# The buttons that answer a question about a post (asks)
ANSWERS = frozenset({"pubok", "pubno", "rpok", "rpno", "ttok", "ttno", "fbtok", "fbtno", "fbpok", "fbpno", "shlive",
                     "shnot"})
CONDITION_PREFIX = "cond:"  # a condition item's key (notice_conditions): derived from the state, not sent
NOT_APPROVABLE = "review-not-approvable:"   # + run, a condition: only a new version, or its later run, settles it
REVIEWS_KEY = CONDITION_PREFIX + "reviews"   # reviews waiting: a live decision, never replaced by a newer run (M1)

_ready: set = set()


def ensure(db) -> None:
    """The items table (additive: a rollback to an earlier release leaves it unused)."""
    path = str(getattr(db, "db_path", id(db)))
    if path in _ready:
        return
    from .db import add_column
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
        for column, decl in (("alert", "TEXT"), ("cond_count", "INTEGER"),   # UI-01b: condition items
                             ("note", "TEXT"),    # why the item's last action was not done (shown on its page)
                             ("checked_at", "REAL"),   # UI-01g: when a condition item was last found to hold
                             ("members", "TEXT"),   # QF-185: an aggregate's earlier occurrences (JSON)
                             # The phone panel (design note 2026-12-18, ruling 12-19): Later parks an item until
                             # parked_until (FOREVER: until it changes); parked_sig is what it said when parked, so
                             # a write that changes it brings it back. due_at is the item's own deadline and slot_at
                             # the upcoming post it blocks: the Needs-you order (deadline, then slot, then first seen).
                             ("parked_until", "REAL"), ("parked_sig", "TEXT"), ("due_at", "REAL"),
                             ("slot_at", "REAL"),
                             ("matter", "TEXT")):   # rc92: what you must do about it, as its last write said it
            add_column(conn, "notifications", column, decl)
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


def said_sig(section: str, title: str, subject: str, body: str) -> str:
    """What an item says, as a short fingerprint: a parked item (Later) comes back once a write changes it. Spacing
    and tags are not a change; a word, a number or the section is."""
    said = "\n".join((section, " ".join(str(title or "").split()), " ".join(str(subject or "").split()),
                      " ".join(plain(body).split())))
    return hashlib.sha1(said.encode()).hexdigest()[:16]


def matter_of(actions: Sequence[dict[str, str]]) -> str:
    """rc92: what a message asks of you, when its sender does not say: what its buttons do."""
    return "\n".join(sorted(str(a.get("callback_data", "")) for a in actions if a.get("callback_data")))


def asks(item: dict[str, Any]) -> bool:
    """Whether an item is a question only you can answer (It posted, It didn't post): it has no Dismiss, as the question
    would come back by itself (notice_conditions.unanswered_uploads) and ring a second time for one event (rc93)."""
    return any(str(a.get("callback_data", "")).partition(":")[0] in ANSWERS for a in item.get("actions") or [])


def _stays_dismissed(row, kind, matter: str | None, sig: str, now: float) -> bool:
    """rc93: whether a message you dismissed is only said again: the same words or, where its sender names a matter,
    that very matter (another is news, whatever the words). Never the answer to something you asked for (Kind.each). A
    kind that names nothing ("a run crashed") can happen anew, so only within PUSH_REPEAT_SECONDS. One about a run,
    topic or post stays dismissed while its sender goes on saying it, for DISMISSED_FOR at most; after DISMISSED_GAP of
    silence it has happened again. A new attempt of yours ends all this at once (new_attempt)."""
    if row is None or row["state"] != DISMISSED or str(row["dedupe_key"]).startswith(CONDITION_PREFIX):
        return False
    if kind is not None and kind.each:
        return False
    if matter is not None:
        if row["matter"] != str(matter):
            return False
    elif said_sig("", row["title"], row["subject"], row["body"]) != sig:
        return False
    closed = float(row["closed_at"] or 0)
    if matter is None and (kind is None or not kind.key.endswith((":", "-"))):
        return now - closed < PUSH_REPEAT_SECONDS   # rc103: where the matter is named, as one about a run
    return now - max(closed, float(row["checked_at"] or 0)) < DISMISSED_GAP and now - closed < DISMISSED_FOR


STARTS = ("rerender-refused", "preflight", "worker-crash", "batch-failed", "research-wait", "no-video", "queue-empty",
          "run-skipped")   # what is said of a start that made no run


def new_attempt(db, run_id: str = "", booking: str = "", topic: str = "", start: bool = False) -> None:
    """You (or the bot, for a run made again) try something anew: what you dismissed about that run, booking, topic or
    start is over, so its next failure is told, also in the same words."""
    from . import message_table as table
    ensure(db)
    with db._conn() as conn:
        over = []
        for row in conn.execute("SELECT id, dedupe_key, run_id FROM notifications WHERE state = ?", (DISMISSED,)):
            key, kind = str(row["dedupe_key"]), table.find(row["dedupe_key"])
            about = key.rpartition(":")[2]
            if (run_id and (row["run_id"] == run_id or key.endswith(":" + run_id))) or (
                    booking and about == booking and kind is not None and kind.page == "Posting") or (
                    topic and about == topic) or (start and key in STARTS):
                over.append((RESOLVED, row["id"]))
        conn.executemany("UPDATE notifications SET state = ? WHERE id = ?", over)


def _noted(conn, now: float, section: str, key: str, title: str, subject: str, body: str, emoji: str, payload: str,
           run: str | None) -> tuple[int, bool]:
    """rc92: a message that stands only in 🗒️ What happened (message_table.NOTED): a closed row, closed when written
    (its mark there: noted_only). The same words again are the same line, counted, with its newest time. Returns its id
    and whether it took an item out of the panel (one an earlier release had put there)."""
    row = conn.execute("SELECT * FROM notifications WHERE dedupe_key = ? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
    opened = bool(row) and row["state"] == OPEN
    again = bool(row) and not opened and noted_only(row) and said_sig(
        "", title, subject, body) == said_sig("", row["title"], row["subject"], row["body"])
    if opened or again:
        conn.execute("UPDATE notifications SET section = ?, emoji = ?, title = ?, subject = ?, body = ?, actions = ?, "
                     "run_id = COALESCE(?, run_id), count = count + ?, state = ?, updated_at = ?, closed_at = ?, "
                     "push_pending = 0 WHERE id = ?",
                     (INFO, emoji, title, subject, body, payload, run, int(again), EXPIRED, now, now, row["id"]))
        return int(row["id"]), opened
    cur = conn.execute("INSERT INTO notifications (dedupe_key, section, emoji, title, subject, body, actions, run_id, "
                       "state, created_at, updated_at, closed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (key, INFO, emoji, title, subject, body, payload, run, EXPIRED, now, now, now))
    return int(cur.lastrowid), False


def noted_only(item) -> bool:
    """Whether a row was never in the panel: a line of What happened from the start (_noted)."""
    return item["state"] == EXPIRED and item["closed_at"] is not None and item["closed_at"] == item["updated_at"]


def apply_table(db) -> int:
    """rc92, at the bot's start: open items an earlier release left as Needs you, whose kind only waits now, wait; those
    whose kind is only noted leave the panel for What happened. Nothing rings. Returns how many changed."""
    from . import message_table as table
    ensure(db)
    changed, now = 0, time.time()
    with db._conn() as conn:
        for item in map(_row, conn.execute("SELECT * FROM notifications WHERE state = 'open'").fetchall()):
            kind = table.find(item["dedupe_key"])
            if kind and kind.where == table.WAITS and item["section"] == NEEDS:
                conn.execute("UPDATE notifications SET section = ?, push_pending = 0, updated_at = ? WHERE id = ?",
                             (INFO, now, item["id"]))
            elif kind and kind.where == table.NOTED:
                conn.execute("UPDATE notifications SET section = ?, state = ?, push_pending = 0, "
                             "closed_at = updated_at WHERE id = ?", (INFO, EXPIRED, item["id"]))
            else:
                continue
            changed += 1
    if changed:
        bump(db)
    return changed


def post(db, section: str, key: str, title: str, body: str = "", *, emoji: str = "", subject: str = "",
         actions: Sequence[dict[str, str]] = (), run: str | None = None, replace: bool = False,
         now: float | None = None, ring: bool | str | None = None, alert: str | None = None,
         cond_count: int | None = None, keep_time: bool = False, due_at: float | None = None,
         slot_at: float | None = None, matter: str | None = None) -> dict[str, Any]:
    """rc92: the key's kind (src/message_table.py) says whether the message rings, waits or is only noted, whatever
    `section` its sender gave; a kind left as before, or one the table does not know, is as its sender asked. A kind
    that rings, rings again while open only when `matter` changed (what you must do: by default matter_of).

    Writes one item and bumps the panel's revision; it never sends. Returns {"id", "push"}: push is True when
    the item should ring (a Needs-you item added, reopened or escalated, its key quiet for 6 h). `ring` overrides
    that rule for an item that is still open (a condition whose count rose rings, an unchanged one does not);
    `alert` is the alert's own line when it differs from the title. `keep_time` leaves an open item's time as it
    was: for a writer that only takes something away (an Undo whose time is up), so the item neither looks new
    nor starts its day in the panel again (UI-01g). `due_at` (the item's own deadline) and `slot_at` (the upcoming
    post it blocks) order Needs you; an item written without them keeps the ones it had. A parked item (Later)
    stays parked, and silent, while it says the same; a write that changes what it says brings it back."""
    if section not in (NEEDS, INFO):
        raise ValueError(f"a notification needs a section (needs or info), not {section!r}")
    from . import message_table as table
    title, body, subject = (meta_tokens(str(x or "")) for x in (title, body, subject))
    alert = meta_tokens(alert) if alert else alert
    ensure(db)
    now = time.time() if now is None else now
    kind = table.find(key)
    if kind is None:
        log.warning("The message %r (%s) is not in src/message_table.py; shown as its sender asked.", key, title)
    elif kind.where in (table.RINGS, table.WAITS):
        section = NEEDS if kind.where == table.RINGS else INFO
        if section == NEEDS and key.startswith(FAIL_PREFIX) and _handled(db, key[len(FAIL_PREFIX):]):
            section = INFO   # rc98: the bot tries it again by itself, so there is nothing for you to do
    if run and hasattr(db, "run_name") and run_labelled(db, run, subject):
        subject = db.run_name(run)   # rc-notehead: a run's item is headed by its short name, never the hook title
    key = key or auto_key(title, subject, run)
    payload = json.dumps([{"text": str(a.get("text", "")), "callback_data": str(a.get("callback_data", ""))}
                          for a in actions if a.get("callback_data")])
    if kind is not None and kind.where == table.NOTED:
        with db._conn() as conn:
            item_id, left = _noted(conn, now, section, key, title, subject, body, emoji, payload, run)
            _retain(conn, now)
        if left:
            bump(db)
        return {"id": item_id, "push": False}
    named, matter = matter, matter_of(actions) if matter is None else str(matter)
    if kind is not None and (ended := table.ENDS.get(kind.key)):
        close_key(db, ended)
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
        last = None if row else conn.execute(
            "SELECT * FROM notifications WHERE dedupe_key = ? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        if _stays_dismissed(last, kind, named, said_sig("", title, subject, body), now):
            log.info("%s was dismissed and says nothing new: it stays dismissed.", key)
            conn.execute("UPDATE notifications SET checked_at = ? WHERE id = ?", (now, last["id"]))   # said again now
            return {"id": last["id"], "push": False}
        if row:
            item = _row(row)
            escalated = item["section"] == INFO and section == NEEDS
            kept_section = NEEDS if NEEDS in (item["section"], section) else INFO
            if (replace and key.startswith(OUTCOME_PREFIXES)) or (kind and kind.where != table.AS_TODAY):
                kept_section = section   # an outcome's section is its latest one (QF-198), a kind's the table's (rc92)
            parked = bool(item.get("parked_until")) and float(item["parked_until"]) > now
            # H2: a deadline or a slot it blocks takes an item out of Later at once (it never hides past its time)
            changed = item.get("parked_sig") != said_sig(kept_section, title, subject, body)
            if changed and item.get("matter") == matter and (cond_count or 0) <= (item.get("cond_count") or 0) and (
                    named is not None or (cond_count is not None and key.startswith("cond:"))):
                changed = False   # rc93: other words for the same matter (a new version's): its sender names the
                # matter, or it is a condition (its key names it) that asks the same and has not grown
            back = parked and (changed or due_at is not None or slot_at is not None)
            still = parked and not back
            # L3: a repeat that says the same while parked is the one item it was, not counted again
            count = (int(item["count"]) if still else 1 if (replace or replaceable(key)) else int(item["count"]) + 1)
            members = (json.dumps(item["members"]) if item.get("members") else None) if still else _members(
                item, replace or replaceable(key))
            push = kept_section == NEEDS and (escalated or not item["pushed_at"]
                                              or now - float(item["pushed_at"]) >= PUSH_REPEAT_SECONDS)
            if kept_section == NEEDS and kind and kind.where == table.RINGS and item.get("matter") is not None:
                push = escalated or not item["pushed_at"] or matter != item["matter"]   # rc92: one matter, one ring
            if ring is not None:
                push = ring == LOUD or kept_section == NEEDS and bool(ring or escalated)
            if still:
                push = False   # still parked: it says what it said when parked, so it stays out of the way
            conn.execute("""UPDATE notifications SET section = ?, emoji = ?, title = ?, subject = ?, body = ?, actions = ?,
                            run_id = COALESCE(?, run_id), count = ?, updated_at = ?, pushed_at = ?,
                            push_pending = MAX(push_pending, ?), alert = ?, cond_count = ?, note = NULL, members = ?,
                            matter = ?,
                            due_at = COALESCE(?, due_at), slot_at = COALESCE(?, slot_at),
                            parked_until = CASE WHEN ? THEN NULL ELSE parked_until END,
                            parked_sig = CASE WHEN ? THEN NULL ELSE parked_sig END
                            WHERE id = ?""",
                         (kept_section, emoji, title, subject, body, payload, run, count,
                          float(item["updated_at"]) if keep_time else now,
                          now if push else item["pushed_at"], int(push), alert, cond_count, members, matter,
                          due_at, slot_at, int(back), int(back), item["id"]))
            item_id = item["id"]
        else:
            push = ring == LOUD or section == NEEDS and ring is not False
            cur = conn.execute("""INSERT INTO notifications (dedupe_key, section, emoji, title, subject, body, actions,
                                  run_id, count, state, created_at, updated_at, pushed_at, push_pending, alert,
                                  cond_count, due_at, slot_at, matter)
                                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                               (key, section, emoji, title, subject, body, payload, run, now, now, now if push else None,
                                int(push), alert, cond_count, due_at, slot_at, matter))
            item_id = cur.lastrowid
        _retain(conn, now)
    bump(db)
    return {"id": item_id, "push": push}


def _handled(db, run_id: str) -> bool:
    try:
        from .autopilot import handles
        return handles(db, run_id)
    except Exception as e:  # noqa: BLE001 - a failure nothing is known of rings
        log.debug("What the bot does about %s could not be read: %s", run_id, e)
        return False


def run_labelled(db, run: str, subject: str) -> bool:
    """Whether `subject` only names its run: empty, or exactly the run's label ('"<hook>" (<place>) · <date>'), its
    date in whichever zone it was written in; a suffix ("· TikTok") is the sender's and is kept."""
    def undated(t):   # with its zone's label (rc84 item 1: "19 Dec 12:01 ABT"), or without (written before)
        return re.sub(r" · \d\d [A-Z][a-z]{2} \d\d:\d\d(?: [A-Z]{2,5}| [+-]\d\d(?::?\d\d)?)?$", "", t)
    return not subject or undated(subject) == undated(db.run_label(run))


def auto_key(title: str, subject: str = "", run: str | None = None) -> str:
    """A key for a sender that gives none: the same title and subject are the same item (×n), per run (rc-notehead
    F3: two episodes of one topic share their short name, never their item)."""
    said = f"{title}\n{subject}" + (f"\n{run}" if run else "")
    return "auto:" + hashlib.sha1(said.encode()).hexdigest()[:16]


def _needs_kept(conn) -> int:
    """The open Needs-you items that take the panel's room: every one but those a newer run replaced (L7: those
    show in Info, and leave no less room for info items)."""
    items = [_row(r) for r in conn.execute("SELECT * FROM notifications WHERE state = 'open' AND section = 'needs'")]
    runs = [i.get("run_id") for i in items if i.get("run_id")]
    snap = {"gone": _replaced(conn, runs), "again": _replaced(conn, runs, made=True)} if runs else {}
    if not any(snap.values()):
        return len(items)
    snap["slots"] = _slots(conn)
    return sum(1 for i in items if not replaced_by(i, snap))


def _retain(conn, now: float) -> None:
    """The panel keeps the last KEEP items: the oldest info items beyond go to Notices; Needs you never does. An item
    a newer run replaced is never dropped (it is a Needs-you item) and takes no room (L7)."""
    room = max(0, KEEP - _needs_kept(conn))
    extra = conn.execute("""SELECT id FROM notifications WHERE state = 'open' AND section = 'info'
                            ORDER BY updated_at DESC, id DESC LIMIT -1 OFFSET ?""", (room,)).fetchall()
    if extra:
        conn.executemany("UPDATE notifications SET state = 'dropped', closed_at = ? WHERE id = ?",
                         [(now, r[0]) for r in extra])
    conn.execute("DELETE FROM notifications WHERE state <> 'open' AND COALESCE(closed_at, updated_at) < ?",
                 (now - RETAIN_DAYS * 86400,))


def pending_pushes(db, snap: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Open items waiting for their push alert. An item a newer run replaced (replaced_by) does not ring while it is
    replaced: it is left out here, at send time only, and its alert is kept (L1, nothing is written for it), so it
    rings if it comes back to Needs you. `snap`: the draw's snapshot (L2), read now when not given."""
    ensure(db)
    with db._conn() as conn:
        rows = conn.execute("SELECT * FROM notifications WHERE push_pending = 1 AND state = 'open' ORDER BY id").fetchall()
    items = [_row(r) for r in rows]
    if not any(i["section"] == NEEDS and i.get("run_id") for i in items):
        return items
    snap = snapshot(db) if snap is None else snap
    return [i for i in items if not replaced_by(i, snap)]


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


def dismissed(db, key: str) -> bool:
    """Whether the last item of a key was dismissed by you, and nothing was said under it since."""
    ensure(db)
    with db._conn() as conn:
        row = conn.execute("SELECT state FROM notifications WHERE dedupe_key = ? ORDER BY id DESC LIMIT 1",
                           (key,)).fetchone()
    return row is not None and row[0] == DISMISSED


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
    """Info leaves the panel by itself (UI-01g, operator 2026-11-14): an info item its kind's hours (message_table,
    else INFO_SECONDS) after it was last written, the info "Back online" after BACK_ONLINE_SECONDS. Its row
    stays on Notices for RETAIN_DAYS, with Restore. Never a Needs-you item (it stays until handled or its condition
    clears), never a condition item
    (it leaves when its condition does), and never "Bot stopped" (it is true until the bot is back: only the start
    takes it away, whoever draws the panel meanwhile). `held(item)` keeps an item whose action still has time of
    its own (an Approve's Undo before its slot). An item written again since it was read here is left: the update
    asks again that it is as old as when it was chosen. Returns how many left."""
    from . import message_table as table
    ensure(db)
    now = time.time() if now is None else now
    with db._conn() as conn:
        rows = conn.execute("SELECT * FROM notifications WHERE state = 'open' AND section = 'info' AND updated_at <= ?",
                            (now - 3600 * min(k.hours for k in table.TABLE),)).fetchall()
    gone = []
    for item in map(_row, rows):
        key = str(item.get("dedupe_key") or "")
        if key.startswith(CONDITION_PREFIX) or (key == SERVICE_KEY and item.get("title") == STOPPED_TITLE):
            continue
        kind = table.find(key)
        limit = BACK_ONLINE_SECONDS if key == SERVICE_KEY else kind.hours * 3600 if kind else INFO_SECONDS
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
    for a Dismiss. For a sender at its resolving event, which stands either way: never raises. Returns how many.
    rc103: one you dismissed is over with it, so the same thing happening again is told again."""
    closed = 0
    for key in keys:
        try:
            closed += close_key(db, key, RESOLVED)
            with db._conn() as conn:
                conn.execute("UPDATE notifications SET state = ? WHERE dedupe_key = ? AND state = ?",
                             (RESOLVED, key, DISMISSED))
        except Exception as e:  # noqa: BLE001 - an item left open is dismissed by hand, as before
            log.debug("Could not close the %s item: %s", key, e)
    return closed


VERSION_WAIT = "research-wait:"   # + run id: its new version, or its Re-render, waits for Wikimedia (rc89)
VERSION_WAIT_TOPIC = "research-wait-topic:"   # setting per such item: its topic's status when it was posted


def version_waits(db, topic_id: str | None = None) -> dict[str, str]:
    """{run id: topic id} of the open items that a new version or a Re-render waits for Wikimedia, while the topic is
    still as it was when the item was posted. A topic requeued, dropped or made otherwise since is nobody's wait."""
    ensure(db)
    with db._conn() as conn:
        return {row[0]: row[1] for row in conn.execute(
            "SELECT r.run_id, r.topic_id FROM notifications n JOIN runs r ON r.run_id = substr(n.dedupe_key, ?) "
            "JOIN topics t ON t.id = r.topic_id LEFT JOIN settings s ON s.key = ? || r.run_id "
            "WHERE n.state = 'open' AND n.dedupe_key LIKE ? AND t.status = COALESCE(s.value, t.status)",
            (len(VERSION_WAIT) + 1, VERSION_WAIT_TOPIC, VERSION_WAIT + "%")) if topic_id in (None, row[1])}


def end_version_waits(db, topic_id: str) -> None:
    """After a change of the topic's status: its items that no longer hold (version_waits) are closed at once; the
    panel's next scan (notice_conditions.resolve_events) closes any other. Never raises: the change stands."""
    try:
        live = version_waits(db)
        with db._conn() as conn:
            keys = [r[0] for r in conn.execute(
                "SELECT n.dedupe_key FROM notifications n JOIN runs r ON r.run_id = substr(n.dedupe_key, ?) "
                "WHERE n.state = 'open' AND n.dedupe_key LIKE ? AND r.topic_id = ?",
                (len(VERSION_WAIT) + 1, VERSION_WAIT + "%", topic_id))]
        resolve(db, *(k for k in keys if k[len(VERSION_WAIT):] not in live))
    except Exception as e:  # noqa: BLE001 - said by the next scan
        log.debug("The waits of topic %s were not checked: %s", topic_id, e)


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
            "SELECT id, updated_at, count FROM notifications WHERE state = 'open' AND section = 'info' AND "
            "dedupe_key NOT LIKE ?", (CONDITION_PREFIX + NOT_APPROVABLE + "%",))]   # rc99: it waits until it is decided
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


def recent(db, days: int = RETAIN_DAYS, limit: int = 30, offset: int = 0) -> list[dict[str, Any]]:
    """Every item of the last `days`, newest first, open or not (📊 Status › 🗒️ What happened)."""
    ensure(db)
    with db._conn() as conn:
        rows = conn.execute("SELECT * FROM notifications WHERE updated_at >= ? ORDER BY updated_at DESC, id DESC "
                            "LIMIT ? OFFSET ?", (time.time() - days * 86400, limit, offset)).fetchall()
    return [_row(r) for r in rows]


def recent_count(db, days: int = RETAIN_DAYS) -> int:
    ensure(db)
    with db._conn() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM notifications WHERE updated_at >= ?",
                                (time.time() - days * 86400,)).fetchone()[0])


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
        if section == INFO and _needs_kept(conn) >= KEEP:   # a replaced item takes no room (L7)
            return PANEL_FULL   # review advisory: the row is left as it was (it stays here, restorable later)
        conn.execute("UPDATE notifications SET state = 'open', closed_at = NULL, updated_at = ?, parked_until = NULL, "
                     "parked_sig = NULL WHERE id = ?", (now, int(item_id)))
        _retain(conn, now)
        after = conn.execute("SELECT state FROM notifications WHERE id = ?", (int(item_id),)).fetchone()[0]
    bump(db)
    return RESTORED if after == OPEN else PANEL_FULL


# ------------------------------------------------------------------ Later, the last action and its Undo
FOREVER = 253402300799.0   # parked_until for "until it changes" (the last second of year 9999)
LATER = "l"                # n:<id>:l asks how long; n:<id>:<choice> parks (LATER_CHOICES)
LATER_CHOICES = {"l1": ("For a day", 86400.0), "l7": ("For a week", 7 * 86400.0), "lc": ("Until it changes", None)}
BRING_BACK = "b"           # n:<id>:b: a parked item back in Needs you (the Later list)
UNDO_ONE = "u"             # n:<id>:u: the last single Dismiss or Later undone, for UNDO_SECONDS
OPEN_ONE = "o"             # n:<id>:o: a group's member open alone (its whole text and parts), ← Group back
LAST_KEY = "notifications-last"


def is_parked(item: dict[str, Any], now: float, slots: dict[str, float] | None = None) -> bool:
    """Whether Later keeps the item out of Needs you now: parked, its date not reached, and nothing makes it timed
    (H2: an item with a deadline, or one that blocks a booked slot, is never hidden by Later)."""
    until = item.get("parked_until")
    return until is not None and float(until) > now and not timed(item, slots or {})


def blocked_slot(item: dict[str, Any], slots: dict[str, float]) -> float | None:
    """The booked slot the item holds up: its own (slot_at) or its run's soonest pending post; None."""
    slot = item.get("slot_at") or slots.get(str(item.get("run_id") or ""))
    return float(slot) if slot else None


def timed(item: dict[str, Any], slots: dict[str, float]) -> bool:
    """Whether the item has a time it must be seen by: a deadline, or a booked slot it blocks. Later is not offered
    on it, a parked one comes back (H2), and no newer run replaces it (M1). The reviews condition is timed by its
    deadline like any other item: with none known, Later is allowed (L6)."""
    return bool(item.get("due_at") or blocked_slot(item, slots))


def set_deadline(db, item_id: int, due: float | None) -> bool:
    """An item's deadline as its sender knows it now (None: it has none any more, L2), written only when it differs;
    its time of writing is left as it was, so nothing moves or rings for it. A deadline takes it out of Later."""
    ensure(db)
    with db._conn() as conn:
        done = conn.execute("UPDATE notifications SET due_at = ?, parked_until = CASE WHEN ? IS NOT NULL THEN NULL "
                            "ELSE parked_until END, parked_sig = CASE WHEN ? IS NOT NULL THEN NULL ELSE parked_sig "
                            "END WHERE id = ? AND due_at IS NOT ?", (due, due, due, int(item_id), due)).rowcount
    if done:
        bump(db)
    return bool(done)


def park(db, item_id: int, seconds: float | None, now: float | None = None) -> bool:
    """Later: the open item leaves Needs you until `seconds` from now (None: until what it says changes), and it
    does not ring meanwhile. Returns whether it was parked."""
    ensure(db)
    now = time.time() if now is None else now
    item = get(db, item_id)
    if not item or item["state"] != OPEN:
        return False
    until = FOREVER if seconds is None else now + float(seconds)
    with db._conn() as conn:
        done = conn.execute("UPDATE notifications SET parked_until = ?, parked_sig = ?, push_pending = 0 "
                            "WHERE id = ? AND state = 'open'",
                            (until, said_sig(item["section"], item["title"], item.get("subject") or "",
                                             item.get("body") or ""), int(item_id))).rowcount
    if done:
        bump(db)
    return bool(done)


def unpark(db, item_id: int) -> bool:
    """A parked item back in Needs you (the Later list's ↩️, or the Undo of Later)."""
    ensure(db)
    with db._conn() as conn:
        done = conn.execute("UPDATE notifications SET parked_until = NULL, parked_sig = NULL WHERE id = ? "
                            "AND parked_until IS NOT NULL", (int(item_id),)).rowcount
    if done:
        bump(db)
    return bool(done)


def set_last(db, item: dict[str, Any], word: str, undo: str = "", now: float | None = None) -> None:
    """The panel's line about the last action, shown for UNDO_SECONDS under the item that opened next:
    "Dismissed <subject> · Undo". `undo` is the verb that can be undone (Dismiss, Later), or "" for an action
    that cannot (its line then only says what happened)."""
    now = time.time() if now is None else now
    db.set_setting(LAST_KEY, json.dumps({"id": int(item["id"]), "word": str(word or "Done"),
                                         "subject": str(item.get("subject") or item.get("title") or ""),
                                         "undo": undo, "until": now + UNDO_SECONDS}))


def last_state(db, now: float | None = None) -> dict[str, Any] | None:
    """The last action's line while it is shown, or None."""
    try:
        state = json.loads(db.get_setting(LAST_KEY) or "null")
    except ValueError:
        return None
    now = time.time() if now is None else now
    return state if isinstance(state, dict) and float(state.get("until") or 0) > now else None


def undo_one(db, item_id: int, now: float | None = None) -> str:
    """The Undo of the last single Dismiss or Later, bound to its item (n:<id>:u): a dismissed item back in the panel
    (never one a newer item of its key replaced: QF-200), a parked one back in Needs you. Returns the toast."""
    now = time.time() if now is None else now
    try:
        record = json.loads(db.get_setting(LAST_KEY) or "null") or {}
    except ValueError:
        record = {}
    if not isinstance(record, dict) or int(record.get("id") or 0) != int(item_id) or not record.get("undo"):
        return "That Undo was for an earlier action: nothing changed."
    if record.get("used"):
        return "Already undone"
    if float(record.get("until") or 0) <= now:
        return "Too late to undo"
    db.set_setting(LAST_KEY, json.dumps({**record, "used": True, "until": 0}))
    if record["undo"] == LATER:
        return "Back in Needs you" if unpark(db, item_id) else "It is already back."
    ensure(db)
    with db._conn() as conn:
        if _superseded(conn, item_id):
            return "Not restored: a newer notice replaced it."
        back = conn.execute("UPDATE notifications SET state = 'open', closed_at = NULL WHERE id = ? AND state = ?",
                            (int(item_id), DISMISSED)).rowcount
    if back:
        bump(db)
    return "Restored" if back else "It is no longer dismissed."


def unpark_timed(db, items: Sequence[dict[str, Any]], now: float, slots: dict[str, float]) -> None:
    """A parked item that is timed now (a deadline, a booked slot) is out of Later for good (R4): its parked_until and
    parked_sig are cleared, so it never drops back silently once the booking has posted or gone."""
    back = [i["id"] for i in items if i.get("parked_until") and float(i["parked_until"]) > now and timed(i, slots)]
    if not back:
        return
    try:
        with db._conn() as conn:
            conn.executemany("UPDATE notifications SET parked_until = NULL, parked_sig = NULL WHERE id = ?",
                             [(i,) for i in back])
    except sqlite3.Error:   # read-only or busy: the next round clears it; it already counts (is_parked)
        return
    for item in items:
        if item["id"] in back:
            item["parked_until"] = item["parked_sig"] = None


def refusal(item: dict[str, Any], slots: dict[str, float], now: float) -> str:
    """Why Later is refused on a timed item (R5, L6): its deadline, else the booked post its run holds up; "" when
    neither applies (Later is allowed)."""
    if item.get("due_at"):
        return "It has a deadline: it stays in Needs you."
    slot = blocked_slot(item, slots)
    return f"Its run is booked for {due_text(slot, now, short=True, zone=True)}: it stays in Needs you." if slot else ""


USABLE_RUNS = ("pending_approval", "approved", "scheduled", "publishing", "published", "publish_unknown")


def usable_run_states() -> tuple[str, ...]:
    """The run statuses (src/db.py) in which a newer run of a topic replaces an older run's items: waiting for review,
    approved, booked, posting, posted or its outcome unknown. A dry run's "simulated" counts off production only
    (production has no dry run). Failed, rejected, regenerate, timeout, cancelled and producing never replace."""
    from . import config
    return USABLE_RUNS + (() if config.RELIC_ENVIRONMENT == "production" else ("simulated",))


FAILURE_KEYS = (FAIL_PREFIX, LATE_PREFIX, "gate:", "fact-starved:", "regen-limit:", "rerender-refused", "worker-crash")
# what went wrong with one run of a topic that is over (_replaced, `made`: never one whose review still waits)


def ended_short() -> tuple[str, ...]:
    """The statuses of a run that brought its topic no further: a failure before it still stands."""
    from .control import STOPPED, WAITED
    return (*STOPPED, WAITED, "cancelled", "interrupted")


def replaced_runs(db, run_ids, made: bool = False) -> dict[str, str]:
    """{run_id: the newest newer run of the same topic in a usable state} for each of `run_ids` some newer run
    replaced (operator rule, 2026-12-19). Read live from the runs table at each draw, as the slots are, so nothing is
    stored: once that newer run fails, is rejected or cancelled, the older run is not replaced any more and its item
    is back in Needs you. Empty for no run ids, or when the runs cannot be read. `made`: also a newer run that is being
    made now or got as far as your review, whatever you decided: what a failure (FAILURE_KEYS) is overtaken by
    (operator, 27 December: a run that failed at night still "needed" them while its topic was made again)."""
    if not any(run_ids):
        return {}
    try:
        with db._conn() as conn:
            return _replaced(conn, run_ids, made)
    except sqlite3.Error:
        return {}


POSTING_RUNS = ("approved", "scheduled", "publishing", "published", "publish_unknown")
# a run approved or booked (R5-L1: a live decision, even when none of its bookings is pending, all blocked), or whose
# own posting is under way, done or of unknown outcome (N1): its items are about its live state on the platforms
# (a Short to check in Studio, "posted with problems", a TikTok not booked, a text post or photo card, an upload of
# unknown outcome), never about its render, so no newer run replaces them


_LONG = "COALESCE({}.content_format, '') IN ('deep_dive', 'deep-dive')"


def _replaced(conn, run_ids, made: bool = False) -> dict[str, str]:
    """replaced_runs on an open connection (_retain's, within its write). A run in a posting state (POSTING_RUNS)
    is never replaced (N1)."""
    ids = sorted({str(r) for r in run_ids if r})
    states = ended_short() if made else usable_run_states()
    out: dict[str, str] = {}
    try:
        for k in range(0, len(ids), 500):
            chunk = ids[k:k + 500]
            rows = conn.execute(
                "SELECT o.run_id, o.status, (SELECT n.run_id FROM runs n WHERE n.topic_id = o.topic_id AND "
                # a documentary says nothing of a Reel that failed, nor a Reel of a documentary
                f"({_LONG.format('n')}) = ({_LONG.format('o')}) AND "
                f"n.created_at > o.created_at AND n.status {'NOT ' if made else ''}IN "
                f"({','.join('?' * len(states))}) ORDER BY "
                f"n.created_at DESC, n.run_id DESC LIMIT 1) FROM runs o WHERE o.run_id IN "
                f"({','.join('?' * len(chunk))})", (*states, *chunk)).fetchall()
            over = (*ended_short(), "regenerate", "rejected") if made else ()
            out.update({str(a): str(b) for a, own, b in rows if b and own not in POSTING_RUNS
                        and (not made or own in over)})
    except sqlite3.Error:
        return {}
    return out


OUTCOME_KEYS = ("post-failed:", "unconfirmed:", "cond:unconfirmed:", "cond:notposted:", "cond:booking-unknown:")
# a publication outcome's item (M1, L4): "Did it post?", "Not posted", a post that failed, a carousel without a slot.
# Its subject is the old run's live state on a platform, not its render, so no newer run replaces it. Every other
# item about a run's posting is spared by its run's own state (POSTING_RUNS, N1); these keys stay for the bookings'.


def replaced_by(item: dict[str, Any], snap: dict[str, Any]) -> str | None:
    """The run that replaced the item's run (operator rule, 2026-12-19), from the draw's snapshot, or None. The rule
    moves only a Needs-you item about a render: never one with a deadline or a booked slot it holds up (timed, as
    H2 keeps them out of Later), never a publication outcome (OUTCOME_KEYS), never the reviews waiting (M1), never
    one whose own run is posting, posted or of unknown outcome (POSTING_RUNS, N1: absent from the snapshot). A failure
    is overtaken as soon as its topic is made again (replaced_runs, `made`), and is back if that run fails too."""
    key, run = str(item.get("dedupe_key") or ""), str(item.get("run_id") or "")
    newer = (snap.get("gone") or {}).get(run) if item.get("section") == NEEDS else None
    if not newer and item.get("section") == NEEDS and key.startswith(FAILURE_KEYS):
        newer = (snap.get("again") or {}).get(run)
    if not newer:
        return None
    if key == REVIEWS_KEY or key.startswith(OUTCOME_KEYS) or timed(item, snap.get("slots") or {}):
        return None
    return newer


def snapshot(db, items: Sequence[dict[str, Any]] | None = None) -> dict[str, Any]:
    """What the panel reads besides its items, read once for one draw (L2): the booked slots ("slots") and the runs
    a newer run replaced ("gone"), for the open Needs-you items (or `items`). The count, the list, the pin and the
    push alert given the same snapshot agree, even when the runs table changes between them."""
    if items is None:
        ensure(db)
        with db._conn() as conn:
            runs = [r[0] for r in conn.execute("SELECT DISTINCT run_id FROM notifications WHERE state = 'open' "
                                               "AND section = 'needs' AND run_id IS NOT NULL AND run_id <> ''")]
        needs = True
    else:
        runs = [i.get("run_id") for i in items if i["section"] == NEEDS]
        needs = any(i["section"] == NEEDS for i in items)
    return {"slots": upcoming_slots(db) if needs else {}, "gone": replaced_runs(db, runs),
            "again": replaced_runs(db, runs, made=True)}


def _run_number(db, run_id: str) -> str:
    try:
        return str(db.run_key(run_id))
    except Exception:  # noqa: BLE001 - a run with no number shows its id
        return str(run_id)


def upcoming_slots(db) -> dict[str, float]:
    """Each run's soonest upcoming post (a booking still to post: pending or waiting), as a time: an item of that run
    blocks it. Empty when the bookings cannot be read (the order then falls back to first seen)."""
    try:
        with db._conn() as conn:
            return _slots(conn)
    except sqlite3.Error:
        return {}


def _slots(conn) -> dict[str, float]:
    """upcoming_slots on an open connection (_retain's, within its write)."""
    from datetime import datetime
    out: dict[str, float] = {}
    try:
        rows = conn.execute("SELECT run_id, due_at FROM scheduled_posts WHERE status IN ('pending', 'gallery', "
                            "'waiting') AND due_at IS NOT NULL").fetchall()
    except sqlite3.Error:
        return out
    for run_id, due in rows:
        try:
            at = datetime.fromisoformat(str(due)).timestamp()
        except (TypeError, ValueError):
            continue
        if run_id and (run_id not in out or at < out[run_id]):
            out[str(run_id)] = at
    return out


def rank(item: dict[str, Any], slots: dict[str, float]) -> tuple:
    """Needs you's order (ruling 2026-12-19, design point 2): an item with a deadline first, soonest first; then one
    that blocks an upcoming post, soonest slot first; then the rest; newest first within each (by when it first
    appeared). A write that does not change what is asked (a re-check, a "still true" stamp, the same text again)
    never moves an item: created_at is never written again, and no other time of writing counts."""
    newest = (-float(item.get("created_at") or 0), -int(item["id"]))
    if item.get("due_at"):
        return (0, float(item["due_at"]), *newest)
    slot = blocked_slot(item, slots)
    if slot:
        return (1, slot, *newest)
    return (2, 0.0, *newest)


def group_key(item: dict[str, Any]) -> str:
    """The subject items merge under (grill 6: by subject only, never by text): "" for none, or a count."""
    subject = " ".join(str(item.get("subject") or "").split()).casefold()
    return "" if not subject or subject.isdigit() else subject


def group_ref(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:6]


def entries(items: Sequence[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Needs-you items, in order, as the panel's entries: items about the same subject are one entry (a group) where
    the first of them stands; every other item is an entry of its own."""
    out: list[list[dict[str, Any]]] = []
    at: dict[str, int] = {}
    for item in items:
        key = group_key(item)
        if key and key in at:
            out[at[key]].append(item)
            continue
        if key:
            at[key] = len(out)
        out.append([item])
    return out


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
    def content(ws):
        return sum(w.lower() not in _DANGLING for w in ws)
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


# How an answer that did nothing reads: by its sign, or by what its first lines say
_REFUSED_SIGNS = ("⚠️", "🤔", "❌", "✋", "⛔")
_REFUSED_WORDS = re.compile(
    r"\b(nothing (was|to|restored)\b|not (added|started|found|set|offered|posted|re-rendered|back in|a view|"
    r"moved|cancelled|changed|saved|sent|booked|removed|made|done|applied)\b"
    r"|unknown\b|no longer\b|does not exist|is not valid|there is no\b|can(?:no|')t\b|could ?n[o']t\b"
    r"|only works? while|works while|need the bot"
    r"|usage:|at most \d|already (queued|running|in progress)|no unqueued)", re.IGNORECASE)


def reads_refused(said: Any) -> bool:
    """Whether the answer to a typed command says that it was not done (rc92: then the command stays in the chat). The
    handler's own word (Outcome) counts; an answer that carries none is read, its first paragraph only: when in doubt
    it reads as refused, as a command that stays costs a line and one that goes costs the words."""
    done = getattr(said, "done", None)
    if done is not None:
        return not done
    first = plain(str(said or "")).strip().split("\n\n")[0]
    return first.startswith(_REFUSED_SIGNS) or bool(_REFUSED_WORDS.search(first))


# the clean chat's own fields, for say()
ITEM_FIELDS = ("section", "key", "subject", "run", "replace", "actions", "due", "slot", "matter", "ring")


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


def outage_body(headline: str, late: bool, kept: str = "", capped: bool = False, again: str = "") -> str:
    """A run an outage stopped, as its item and card say it: the cause, that the topic is not the problem, and the
    way back. Its work worth keeping: the topic waits for this run (never made twice), and Try again (Re-render)
    continues from where it stopped; else Try again starts the topic again. After OUTAGE_STOP_CAP stops in a row
    the topic is set aside instead (M4), with the reason. `again`: what the bot does about it by itself, which is then
    all that is said of the way back (rc103: "put it back in the queue" stood beside "it tries it again by itself")."""
    resume = (f"Re-render continues from where it stopped, keeping {kept}." if late and kept else
              "Re-render continues from where it stopped." if late else "")
    if capped and again:
        return (f"Nothing was posted. {headline}. The topic is set aside after {OUTAGE_STOP_CAP} outages in a row. "
                f"{again} Nothing for you to do.")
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
    from . import booked_version, version_review
    if run.get("status") != "publish_unknown" and (booking := booked_version.recovery(db, run_id)):
        return [booking[1], {"text": "Details", "callback_data": f"chist:{key}"}]
    if button := version_review.review_button(db, run_id):
        return [button, {"text": "Details", "callback_data": f"chist:{key}"}]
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
TOAST_LIMIT = 200   # Telegram's limit for a callback answer's text


def toast(text: str, limit: int = TOAST_LIMIT) -> str:
    """A reply as a tap's toast within Telegram's limit (L6): the decision's words are kept, and what it quotes (a
    rule, a subject, in “…” or "…") is cut first, at a word; only past that is the end cut."""
    said = " ".join(plain(text).split())
    if len(said) <= limit:
        return said
    for quoted in sorted(re.findall(r"“([^”]+)”|\"([^\"]+)\"", said), key=lambda q: -len("".join(q))):
        inner = "".join(quoted)
        room = len(inner) - (len(said) - limit) - 1
        cut = words_within(inner, lambda t, room=room: len(t) <= room) if room > 0 else ""
        said = said.replace(inner, (cut + "…") if cut else "…", 1)
        if len(said) <= limit:
            return said
    return clip(said, limit)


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


def pin_line(tag: str, count: int, checked: str = "ok") -> str:
    """rc92: the pinned card's first line, which the pin strip leads with: which bot this is and how many things need
    you ("🔴 LIVE · 2 need you")."""
    return (f"{tag} · <b>{f'{count} ' + ('needs' if count == 1 else 'need') + ' you' if count else 'nothing needs you'}"
            "</b>" + (" · checks incomplete" if checked == "failed" else ""))


def needs_header(count: int, checked: str = "ok") -> str:
    """The panel's count line: "🔔 8 need you", the Needs-you ITEMS not parked (the push alert's count, needs_count),
    or "🔔 Nothing needs you". No position ("1 of 8"): QF-153 (operator, 2026-12-03) took it away, it read as a
    second count. QF-188: a failed scan says the checks are incomplete beside it."""
    text = f"🔔 <b>{count} {'needs' if count == 1 else 'need'} you</b>" if count else "🔔 Nothing needs you"
    return text + (" · checks incomplete" if checked == "failed" else "")


def other_day(due: float, now: float) -> bool:
    """Whether a deadline falls on another day than today, in the operator's zone."""
    from .local_time import show
    return show(float(due), "%Y%m%d") != show(float(now), "%Y%m%d")


def due_text(due: float, now: float, short: bool = False, zone: bool = False, day: bool = False) -> str:
    """A deadline as a list line says it: "closes 07:09" within a day ("closes Sat 07:09" past it, "closed …" once it
    passed); `short` gives the time alone, for a line with no room for the word. A pin or list line has no room for
    the zone's label (rc84 item 1: on the 12-19 phone layout it cost the subject its words, "The Roman" became "no
    slot"); a sentence (`zone`) says it: "07:09 ABT". `day` (the open item's heading, rc86 A8): the weekday is named
    whenever the deadline is not today, not only a day or more away: "closes 15:29" for tomorrow's 15:29, read at
    15:56, said a time that had passed."""
    from .local_time import show
    far = abs(float(due) - now) >= 86400 or (day and other_day(due, now))
    clock = "%a %H:%M" if far else "%H:%M"   # no zone: a line's own budget
    at = show(float(due), clock + " %Z" if zone else clock)
    return at if short else f"{'closes' if float(due) > now else 'closed'} {at}"


WORKING = "⏳"   # work in progress, and nothing else (the operator read it on a deadline as loading, 27 December)


def mark(item: dict[str, Any]) -> str:
    """The item's own mark. One stored with the hourglass before it meant only work in progress: a waiting carousel's is
    its picture, any other that waits is a day on the calendar."""
    own = str(item.get("emoji") or "")
    if own != WORKING:
        return own
    return "🖼" if "carousel" in str(item.get("title") or "").casefold() else "🗓"


def short_name(item: dict[str, Any], room: int, whole: bool = False) -> str:
    """The item's subject in `room` units, still saying which topic it is (topic_names.within): as it is; its place;
    else its longest part that no other topic's title holds. "" when no part of that length does: the line then gives
    its other words up first. Unless `whole`, one that fits nowhere is cut with an ellipsis: a line never loses its
    topic."""
    from .db import name_within
    from .topic_names import within
    subject = " ".join(str(item.get("subject") or "").split())
    if not subject or tg_len(subject) <= room:
        return subject
    if room < 3:
        return ""
    name = within(subject, room, str(item.get("place") or ""), item.get("titles") or ())
    return name or ("" if whole else name_within(subject, room, str(item.get("place") or "")))


KIND_WORDS = {"review waiting": "review", "reviews waiting": "reviews", "review ready": "review",
              "reviews for you": "reviews", "its checks stopped it": "blocked", "no video today": "no video",
              "review timed out": "timed out",
              "run failed": "failed", "test run failed": "test failed", "render failed": "failed",
              "production failed": "failed", "rejected, can be made again": "rejected",
              "blocked at the release gate": "blocked", "carousel without a slot": "no slot",
              "carousel held": "held", "photo sets not ready": "photos", "photos not ready": "photos",
              "run interrupted": "interrupted", "run not started": "not started",
              "regeneration limit reached": "no new version",
              "cannot be approved: needs a new version": "can't approve",
              "cannot be approved: its topic was made again": "made again",
              "cannot be approved: its topic is being made again now": "being made again"}


def kind_word(item: dict[str, Any]) -> str:
    """The item's kind in a word or two for a list line (the mock's "· failed", "· rejected"): the known kinds by
    their title; any other title as it is, lower-cased, cut at a word to 14 units."""
    title = " ".join(str(item.get("title") or "").split())
    if title.startswith("Review: "):   # what comes before its approval is in the item
        return "review"
    if title.endswith(" reviews for you"):
        return title.removesuffix(" for you")
    known = KIND_WORDS.get(title.casefold())
    if known:
        return known
    low = title[:1].lower() + title[1:]
    return low if tg_len(low) <= 14 else (words_within(low, lambda t: tg_len(t) <= 14) or low.split(" ")[0])


def when(ts: float, now: float) -> str:
    """A moment as a Telegram date-time entity (relative within 12 h, weekday and time after), with the
    operator-zone time as its text for clients that do not draw the entity."""
    from .local_time import show
    recent_ = now - ts < 12 * 3600
    fallback = show(ts, "%H:%M" if recent_ else "%a %H:%M")
    return f'<tg-time unix="{int(ts)}" format="{"r" if recent_ else "wt"}">{html.escape(fallback)}</tg-time>'


def checked_line(item: dict[str, Any], now: float) -> str:
    """A condition item's time: none while it holds (rc93: "still true, checked at" was read by nobody and edited the
    card all day), and "not checked since ..." once its last check is older than CHECK_FRESH_SECONDS (they
    could
    not be derived, or one is still being counted): it then claims nothing."""
    from .local_time import show
    at = max(float(item.get("checked_at") or 0), float(item["updated_at"]))
    if now - at < CHECK_FRESH_SECONDS:
        return ""
    minute = int(at) // 60 * 60
    return f'not checked since <tg-time unix="{minute}" format="wt">{html.escape(show(minute, "%a %H:%M"))}</tg-time>'


def _meta(item: dict[str, Any], now: float) -> str:
    condition = str(item.get("dedupe_key") or "").startswith(CONDITION_PREFIX)
    parts = [checked_line(item, now) if condition else when(float(item["updated_at"]), now)]
    if not parts[0] and int(item.get("count") or 1) <= 1:
        return ""
    if int(item.get("count") or 1) > 1:
        parts.append(f"×{int(item['count'])}")
    return "<i>" + " · ".join(p for p in parts if p) + "</i>"


def _heading(item: dict[str, Any], run_key=None, room: int = HEADING_ROOM) -> str:
    """The item's emoji, bold event, short subject and run ("🎬 Review waiting · Nazca Lines · run 53"), within
    `room` visible units (rc-notehead; QF-216: an uncapped subject pushed a list page past the transport's cut): the
    first that fits of subject and run, subject, subject cut at words (two content words at least), the run's place
    whole (shown_items sets it), then the event alone. Never an ellipsis, never a word cut."""
    lead = f"{mark(item)} " if mark(item) else ""
    tail = _heading_tail(item, run_key, room)[0]
    return (html.escape(lead) + f"<b>{html.escape(item['title'])}</b>"
            + "".join(f" · {html.escape(t)}" for t in tail if t))


def _heading_tail(item: dict[str, Any], run_key=None, room: int = HEADING_ROOM) -> tuple[list[str], bool]:
    """What follows the event in an item's heading within `room` (_heading's order), and whether that names the
    item's subject, whole or cut at words: not when it is the place, or nothing."""
    lead = f"{mark(item)} " if mark(item) else ""
    title, subject, place = item["title"], str(item.get("subject") or ""), str(item.get("place") or "")
    run = f"run {run_key(item['run_id']) if run_key else item['run_id']}" if item.get("run_id") else ""
    def fits(*tail):
        return tg_len(" · ".join([lead + title, *[t for t in tail if t]])) <= room
    left = room - tg_len(lead + title) - 3
    options = ([subject, run], [subject], [words_within(subject, fits, least=2)], [place],
               [_whole_name(item, left)])
    at = next((k for k, t in enumerate(options) if any(t) and fits(*t)), None)
    return ([] if at is None else options[at]), at is not None and at < 3 and bool(subject.strip())


def lines_of(body: str) -> str:
    """The at most two plain lines a list item shows (≤ 140 characters, cut at a word)."""
    text = plain(body)
    lines = [ln.strip(" •") for ln in text.splitlines() if ln.strip(" •")]
    return clip(" ".join(lines[:2]) if lines else "", LINES_LIMIT)


def folded_height(text: str) -> int:
    """phone_lines with each expandable quote closed: at most FOLDED_LINES lines (what the phone shows unopened)."""
    height, quote = 0, None
    for raw in str(text or "").split("\n"):
        if "<blockquote" in raw:
            quote = 0
        if not plain(raw).strip() and quote is None:
            continue
        lines = max(1, -(-tg_len(raw) // PHONE_COLS))
        if quote is None:
            height += lines
        else:
            quote += lines
        if "</blockquote>" in raw and quote is not None:
            height += min(quote, FOLDED_LINES)
            quote = None
    return height + (min(quote, FOLDED_LINES) if quote else 0)


def phone_lines(text: str) -> int:
    """The lines a text takes on a phone at the largest text size: PHONE_COLS visible units a line, each of its own
    lines wrapped on its own (a blank line takes none here; the caller counts the gaps it draws)."""
    return sum(max(1, -(-tg_len(ln) // PHONE_COLS)) for ln in plain(text).splitlines() if ln.strip())


def _fit(room: int, whole: Sequence[str], cut: Sequence[str]) -> str:
    """The first of `whole` that fits `room` as it is, else the first of `cut` that fits cut at a word (never an
    ellipsis), else the first text cut to the room."""
    for text in whole:
        if text and tg_len(text) <= room:
            return text
    for text in cut:
        short = words_within(text, lambda t: tg_len(t) <= room) if text else ""
        if short:
            return short
    text = next((t for t in (*whole, *cut) if t), "")
    while text and tg_len(text) > room:
        text = text[:-1]
    return text.rstrip(" ,;:·(—-")




def entry_line(n: Any, entry: Sequence[dict[str, Any]], now: float | None = None) -> str:
    """One list line (Also waiting, Info, Later), its number included, within LIST_LINE visible units so it never
    wraps on a phone (grill 5). The entry's first item (a group's most urgent member) speaks for it: its subject and
    kind ("Colossi of Memnon · failed", L4) and, when it has a deadline, "closes <time>" (R1: never dropped, never a
    bare time; "by <time>" where that keeps the name whole). The count goes first, then the kind; the name is shortened
    (short_name) and never dropped (operator, 27 December: "carousel · closes Tue 11:00" named no topic). A group says
    how many it holds: "(3)"."""
    now = time.time() if now is None else now
    first = entry[0]
    if first.get("replaced_by"):
        return replaced_line(n, first)
    due = first.get("due_at")
    icon = mark(first)
    lead = f"{n}. " + (f"{icon} " if icon else "")
    tail = f" ({len(entry)})" if len(entry) > 1 else ""
    room = LIST_LINE - tg_len(lead) - tg_len(tail)
    subject, title = " ".join(str(first.get("subject") or "").split()), " ".join(str(first["title"]).split())
    kind = kind_word(first)
    first_kind = str(first.get("dedupe_key") or "").startswith(CONDITION_PREFIX + NOT_APPROVABLE)
    if due or first_kind:
        forms: list[str] = []
        closes = by = day = ""
        if due:
            closes, at = due_text(due, now), due_text(due, now, short=True)
            by = f" · by {at}" if float(due) > now else f" · {closes}"
            day = " · closed" if float(due) <= now else f" · by {at.split(' ')[0]}" if " " in at else by
            forms = [f" · {kind} · {closes}{tail}", f" · {kind} · {closes}", f" · {closes}", by]
        ends = [f" · {closes}", by, day]
        if first_kind:    # that it cannot be approved is what the line is for: its time goes first
            forms = ends = [*([f" · {kind} · {closes}", f" · {kind}{by}", f" · {kind}{day}"] if due else []),
                            f" · {kind}", " · blocked"]
        if not subject:
            width = LIST_LINE - tg_len(lead)
            return html.escape(lead + _fit(width, [f"{kind} · {closes}", closes] if due else [kind], [closes or kind]))
        from .topic_names import begins, clipped, end_of
        titles = first.get("titles") or ()
        for start in dict.fromkeys((lead, f"{n}. ")):    # the mark goes when a name needs its room
            width = LIST_LINE - tg_len(start)
            for end in forms:   # a name it goes by, with as much as stands beside it
                if name := _whole_name(first, width - tg_len(end)):
                    return html.escape(start + name + end)
            parts = [(short_name(first, width - tg_len(end), whole=True), end) for end in ends]
            if not first_kind and parts[0][0] != parts[1][0]:
                parts.pop(0)    # "by" leaves room for more of the name than "closes"
            for name, end in parts:   # else the part of it that says which topic this is: the other words give way
                if name:
                    return html.escape(start + name + end)
            room = width - tg_len(ends[-1])
            for way in (end_of, begins, clipped):    # its first letters or a cut one, where no other title has them
                if name := way(subject, room, titles):
                    return html.escape(start + name + ends[-1])
        return html.escape(lead + short_name(first, LIST_LINE - tg_len(lead + ends[-1])) + ends[-1])
    if subject:
        # every line says its kind: a long name gives way first, to a part that still says which topic it is, of two
        # words where it can; then the kind goes; and the name only shortens, never goes
        left = room - tg_len(f" · {kind}")
        named, alone = short_name(first, left, whole=True), short_name(first, room, whole=True)
        if named and (named == subject or " " in named or " " not in alone):
            text = f"{named} · {kind}"
        else:
            text = alone or (f"{named} · {kind}" if named else short_name(first, room))
    else:
        text = _fit(room, [title], [title])
    return html.escape(lead + text + tail)


def _whole_name(item: dict[str, Any], room: int) -> str:
    """A name its topic goes by (topic_names.usual) that fits in `room` units; else ""."""
    from .topic_names import usual
    subject = " ".join(str(item.get("subject") or "").split())
    names = usual(subject, str(item.get("place") or ""), item.get("titles") or ())
    return next((name for name in names if tg_len(name) <= room), "")


def rivals(subject: Any, subjects) -> tuple[str, ...]:
    """The other open topics a cut of `subject` could be read as (M3): those that start with the same word."""
    words = " ".join(str(subject or "").split()).casefold().split()
    return tuple(sorted({s for s in subjects if s and s.casefold().split()[:1] == words[:1]
                         and s.casefold() != " ".join(words)})) if words else ()


def distinct_name(subject: str, rivals_: Sequence[str], fits) -> str:
    """`subject` as a name no other open topic shares (M3), the longest that fits(name): whole; else cut at whole
    words where no rival starts with the same words ("Roman" is never shown for "Roman Dodecahedra" while "Roman
    Self-Healing Concrete" is open); else the words after the start it shares with its rivals, cut at words. ""
    when none fits."""
    subject = " ".join(str(subject or "").split())
    if not subject:
        return ""
    if fits(subject):
        return subject
    taken = [r.casefold().split() for r in rivals_]

    def unique(cut: str) -> bool:
        words = cut.casefold().split()
        return not any(r[:len(words)] == words for r in taken)
    cut = words_within(subject, lambda t: fits(t) and unique(t))
    if cut:
        return cut
    words = subject.split()

    def common(rival: list[str]) -> int:   # how many words the subject starts with as the rival does
        k = 0
        while k < min(len(words), len(rival)) and words[k].casefold() == rival[k]:
            k += 1
        return k
    shared = max((common(r) for r in taken), default=0)
    return words_within(" ".join(words[shared:]), fits) if shared < len(words) else ""


def replaced_runs_said(item: dict[str, Any], short: bool = False) -> str:
    """The item's own run and the run that replaced it (M3): "run 68 → 73", or "68 → 73" where room is short."""
    said = f"{item.get('replaced_run') or '?'} → {item['replaced_by']}"
    return said if short else f"run {said}"


def replaced_name(item: dict[str, Any], forms: Sequence[str], room: int) -> tuple[str, str]:
    """(name, form) for a replaced item's line or heading: the first form (most said first) whose name, within
    `room` with it, is its whole subject or two words at least; else the one whose name keeps the most words, the
    earlier on a tie; ("", the last form) when no name fits."""
    subject, found = " ".join(str(item.get("subject") or "").split()), []
    for form in forms:
        name = distinct_name(subject, item.get("rivals") or (), lambda t, form=form: tg_len(t + form) <= room)
        if name and (name == subject or len(name.split()) >= 2):
            return name, form
        found.append((len(name.split()), -len(found), name, form))
    best = max(found)
    return (best[2], best[3]) if best[2] else ("", forms[-1])


def replaced_line(n: Any, item: dict[str, Any]) -> str:
    """An Info line for an item a newer run replaced, naming its own run (M3): "<subject> · run 68 → 73", or
    "<subject> · 68 → 73" where that keeps more of the subject; the subject whole or cut at whole words to a name no
    other open topic shares (distinct_name); the title where it has none; within LIST_LINE units. Two replaced items
    of one topic never read the same: their own runs differ."""
    lead = f"{n}. " + (f"{mark(item)} " if mark(item) else "")
    width = LIST_LINE - tg_len(lead)
    forms = [f" · {replaced_runs_said(item)}", f" · {replaced_runs_said(item, short=True)}"]
    name, form = replaced_name(item, forms, width)
    if not name and (name := short_name(item, width - tg_len(forms[-1]))):
        form = forms[-1]
    if not name:   # no subject: the title, cut at words
        title = " ".join(str(item["title"]).split())
        for form in forms:
            name = words_within(title, lambda t, form=form: tg_len(t + form) <= width)
            if name:
                break
    return html.escape(lead + (name + form if name else replaced_runs_said(item)))


def circled(k: int) -> str:
    """A group member's number: ① to ⑩, then (11) and on."""
    return CIRCLED[k - 1] if 1 <= k <= len(CIRCLED) else f"({k})"


def arrows(page: int, last: int, callback) -> list[dict[str, str]]:
    """◀ ▶ under a list, only where they lead somewhere (design §6.1); the counter is in the text."""
    return ([{"text": "◀", "callback_data": callback(page - 1)}] if page > 1 else []) + (
        [{"text": "▶", "callback_data": callback(page + 1)}] if page < last else [])


def pager_row(page: int, last: int, callback) -> list[dict[str, str]]:
    """The review panel's pager (its pictures, pages and reviews): only the arrows that lead somewhere new (design
    §6.1): ⏮ past page 2, ◀ past page 1, ▶ before the last, ⏭ two or more before it. The panel's own lists use
    arrows() (◀ ▶ only, 2026-12-19 ruling)."""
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
             part: int = 1, *, kind: str = "", group: str = "", choose: int | None = None,
             advanced: bool = False, alone: bool = False) -> None:
    """The panel's view (in the database, so the worker and the bot draw the same one): with nothing else, the top
    Needs-you entry open and page `page` of the others under it; `item` or `group` opens another entry there (an
    info item opens its own page, a parked one the Later list); `kind` "info" or "later" shows that list at `page`.
    `part` is the part of a long body shown, `choose` the item whose Later asks how long, and `advanced` marks a view
    the panel moved to by itself after an action (act-and-advance): it gives way to the top if that item closes;
    `alone` opens `item`, a member of `group`, by itself (its whole text and parts)."""
    db.set_setting(VIEW_KEY, json.dumps({"page": max(1, int(page)), "item": item, "from": max(1, int(came_from)),
                                         "tapped": time.time() if tapped is None else tapped,
                                         "part": max(1, int(part)), "list": kind, "group": group,
                                         "choose": choose, "advanced": bool(advanced), "alone": bool(alone)}))


def is_home(state: dict[str, Any]) -> bool:
    """Whether the panel shows its default view: the top entry open, the first page of the others."""
    return (int(state.get("page") or 1) == 1 and not state.get("item") and not state.get("list")
            and not state.get("group") and not state.get("choose"))


def open_list(db, ref: str, state: dict[str, Any] | None = None, now: float | None = None) -> str:
    """A tap on np:<ref>: "i<p>" the info list, "l<p>" the Later list, "g<group>[<p>]" a group's page (its members,
    GROUP_ROOM a page), "<p>" a page of Also waiting under the entry open now (the entry stays open). Returns the
    toast: "" as a rule; for a group that no longer is (its members left, L7) it says so and shows the default view,
    never another entry."""
    state = view(db) if state is None else state
    kind, digits = (ref[:1], ref[1:]) if ref[:1] in ("i", "l", "g") else ("", ref)
    if kind == "g":
        group, page = digits[:6], digits[6:]
        ents = panel_items(db, time.time() if now is None else now)["entries"]
        if not any(len(e) > 1 and group_ref(group_key(e[0])) == group for e in ents):
            set_view(db)
            return "That list changed."
        set_view(db, int(page) if page.isdigit() else 1, group=group)
        return ""
    page = int(digits) if digits.isdigit() else 1
    if kind:
        set_view(db, page, kind={"i": "info", "l": "later"}[kind])
    elif state.get("list"):
        set_view(db, page)
    else:
        set_view(db, page, state.get("item"), group=str(state.get("group") or ""), alone=bool(state.get("alone")))
    return ""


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
    items = [_named(db, i, seen) for i in open_items(db)]
    if any(i.get("subject") for i in items):   # what a short name must not be read as (topic_names)
        from .db import short_title
        with db._conn() as conn:
            rows = conn.execute("SELECT title FROM topics ORDER BY id").fetchall()
        titles = tuple(dict.fromkeys(short_title(r[0]) for r in rows))
        for i in items:
            i["titles"] = titles
    return items


def weight(items: Sequence[dict[str, Any]]) -> int:
    """How many things need you among these items: one each, and each waiting review one (rc93: the card said "1 needs
    you" for the two reviews Home counted as two)."""
    return sum(max(1, int(i.get("cond_count") or 1)) if i.get("dedupe_key") == REVIEWS_KEY else 1 for i in items)


def reviews_to_decide(db) -> int:
    """How many waiting reviews are yours to decide (review_state.stored): read without opening one, so the renderer can
    ask every second."""
    from .review_state import stored
    return stored(db)


RUNG_KEY = "reviews-rung"   # setting: the reviews that have rung


def _rung(db) -> list[str]:
    try:
        return [str(r) for r in json.loads(db.get_setting(RUNG_KEY) or "[]")]
    except (TypeError, ValueError):
        return []


def not_rung(db, runs: Sequence[str]) -> list[str]:
    """Those of these reviews that have not rung yet, but for one whose run is being made anew: its video is to come."""
    rung = _rung(db)
    return [r for r in runs if r not in rung and (db.get_run(r) or {}).get("status") != "producing"]


LOUD = "loud"   # post(ring=...): this one rings although its kind waits


def adopt_rung(db, matter: str) -> None:
    """The first look of this release: what stood on the card then has rung."""
    if db.get_setting(RUNG_KEY) is None:
        db.set_setting(RUNG_KEY, json.dumps([r for r in matter.split("\n") if r]))


def ring_anew(db) -> None:
    """A run that is being made anew will have a new video to show: its review rings again when that one is ready."""
    rung = _rung(db)
    if not rung:
        return
    with db._conn() as conn:
        making = {r[0] for r in conn.execute("SELECT run_id FROM runs WHERE status = 'producing'")}
    kept = [r for r in rung if r.partition(":")[0] not in making]     # also "<run>:blocked", rung for its last video
    if kept != list(rung):
        db.set_setting(RUNG_KEY, json.dumps(kept))


def rang_for(db, runs: Sequence[str]) -> None:
    if runs := [r for r in runs if r]:
        db.set_setting(RUNG_KEY, json.dumps([*_rung(db), *runs][-200:]))


def need_you(db, now: float | None = None) -> tuple[int, int]:
    """(how many things need you, how many of them are reviews), the one number of the pinned card, Home and every
    button. The reviews are counted as they stand now; the card follows within seconds (Layout.tick)."""
    now = time.time() if now is None else now
    waiting, item = reviews_to_decide(db), open_item(db, REVIEWS_KEY)
    said = weight([item]) if item else 0
    if item and is_parked(item, now, snapshot(db, [item])["slots"]):   # put to Later: only one that came since counts
        return needs_count(db, now) + max(0, waiting - said), max(0, waiting - said)
    return needs_count(db, now) - said + waiting, waiting


def _reviews_said(db) -> int:
    """How many reviews the card's item speaks of (0: there is none)."""
    item = open_item(db, REVIEWS_KEY)
    return weight([item]) if item else 0


def reviews_moved(db) -> bool:
    """Whether a review came or left since the card's item was written."""
    return hasattr(db, "count_reviews_waiting") and _reviews_said(db) != reviews_to_decide(db)


def needs_count(db, now: float | None = None, snap: dict[str, Any] | None = None) -> int:
    """Open Needs-you items not parked by Later and not replaced by a newer run of their topic, as `weight` counts
    them: the panel's "N need you", the push alert's count, and the count that, when it rises, brings the panel back to
    the top. The same test
    the panel draws with (is_parked, replaced_by), on the draw's snapshot `snap` (L2: read now when not given), so the
    header, the alert and the pin always agree. A timed item (a deadline, a booked slot it blocks) is never parked
    (H2) and never replaced (M1)."""
    ensure(db)
    now = time.time() if now is None else now
    items = [i for i in open_items(db) if i["section"] == NEEDS]
    if not items:
        return 0
    snap = snapshot(db, items) if snap is None else snap
    return weight([i for i in items if not is_parked(i, now, snap["slots"]) and not replaced_by(i, snap)])


def panel_items(db, now: float, items: Sequence[dict[str, Any]] | None = None,
                snap: dict[str, Any] | None = None) -> dict[str, Any]:
    """The open items as the panel sorts them: Needs you in its order (rank) and as entries (groups merged), the
    info items newest first (with the Needs-you items a newer run of their topic replaced: "replaced_by", its run's
    number, and "replaced_run", the item's own), and the parked ones (Later) soonest back first. `snap`: the draw's
    snapshot (L2), read now when not given."""
    items = shown_items(db) if items is None else list(items)
    snap = snapshot(db, items) if snap is None else snap
    slots = snap["slots"]
    unpark_timed(db, items, now, slots)
    for item in items:   # replaced by a newer run of its topic: shown in Info, with its own buttons, until it is not
        newer = replaced_by(item, snap)
        item["replaced_by"] = _run_number(db, newer) if newer else None
        item["replaced_run"] = _run_number(db, item["run_id"]) if newer else None
    subjects = {" ".join(str(i.get("subject") or "").split()) for i in items}
    for item in items:   # M3: the other open topics a cut of its name must not be read as
        if item["replaced_by"]:
            item["rivals"] = rivals(item.get("subject"), subjects)
    later = sorted((i for i in items if is_parked(i, now, slots)), key=lambda i: (float(i["parked_until"]), i["id"]))
    needs = sorted((i for i in items if i["section"] == NEEDS and not i["replaced_by"]
                    and not is_parked(i, now, slots)), key=lambda i: rank(i, slots))
    info = sorted((i for i in items if (i["section"] == INFO or i["replaced_by"]) and not is_parked(i, now, slots)),
                  key=lambda i: (-float(i["updated_at"]), -int(i["id"])))
    return {"needs": needs, "info": info, "later": later, "entries": entries(needs), "slots": slots}


def next_view(db, item_id: int, now: float | None = None) -> dict[str, Any]:
    """Act-and-advance: the view to open once `item_id` leaves, read before it does. The rest of its group (one
    member left is an entry of its own), else the entry after it, else the one before it; an info item's next info
    item. {} is the default view."""
    now = time.time() if now is None else now
    st = panel_items(db, now)
    ents = st["entries"]
    for k, entry in enumerate(ents):
        if any(i["id"] == int(item_id) for i in entry):
            rest = [i for i in entry if i["id"] != int(item_id)]
            nxt = rest if rest else (ents[k + 1] if k + 1 < len(ents) else ents[k - 1] if k > 0 else None)
            if not nxt:
                return {}
            return {"item": nxt[0]["id"], "advanced": True}   # a group's most urgent member opens, as itself
    info = st["info"]
    for k, item in enumerate(info):
        if item["id"] == int(item_id):
            nxt = info[k + 1] if k + 1 < len(info) else info[k - 1] if k > 0 else None
            return {"item": nxt["id"], "advanced": True} if nxt else {}
    return {}


def render(db, now: float | None = None, run_key=None, snap: dict[str, Any] | None = None,
           tag: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    """The panel as it stands (_render), led by the bot's `tag` (bot_identity.tag: rc92) and the count, which then
    stands on no other line."""
    now = time.time() if now is None else now
    snap = snapshot(db) if snap is None else snap
    text, rows = _render(db, now, run_key, snap)
    if not tag:   # a bot whose identity is not proven claims none
        return text, rows
    count, checked = needs_count(db, now, snap), checks(db)
    head = needs_header(count, checked)
    text = text.replace("\n" + head, "", 1) if "\n" + head in text else text.removeprefix(head).lstrip("\n")
    return f"{pin_line(tag, count, checked)}\n\n{text}".rstrip(), rows


def _render(db, now: float, run_key, snap: dict[str, Any]) -> tuple[str, list[list[dict[str, str]]]]:
    """The panel as it stands (design note 2026-12-18, ruling 12-19): by default the top Needs-you entry open with its
    own buttons, the other entries one line each under it, info and Later folded to a line each; or the info list,
    the Later list, or one info item's page. `snap`: the draw's snapshot (L2), the one its count was read with."""
    st = panel_items(db, now, snap=snap)
    state = view(db)
    checked = checks(db)
    item_id = state.get("item")
    if item_id:
        item = get(db, int(item_id))
        item = _named(db, item, {}) if item else None
        if item and item["state"] == OPEN:
            if is_parked(item, now):
                return _later_page(st, now)
            shown = next((i for i in st["info"] if i["id"] == item["id"]), None)
            if item["section"] == INFO or (shown and shown.get("replaced_by")):
                return _info_item(db, shown or item, st, state, now, run_key)
        elif item and not state.get("advanced"):
            return _gone_page(item, run_key)
        else:
            item_id = None
    if state.get("list") == "info" and st["info"]:
        return _info_page(db, st, state, now)
    if state.get("list") == "later" and st["later"]:
        return _later_page(st, now)
    if state.get("group") and not item_id:
        entry = next((e for e in st["entries"] if len(e) > 1 and group_ref(group_key(e[0])) == state["group"]), None)
        if entry:
            return _group_page(st, entry, state, now, run_key, checked)
    return _needs_view(db, st, state, item_id, now, run_key, checked)


def _footer(db, st: dict[str, Any], now: float) -> tuple[list[str], list[dict[str, str]]]:
    """The lines under the list and the panel's last row: the last action ("Dismissed <subject> · Undo", for
    UNDO_SECONDS), info folded to "ℹ️ N info", parked items to "⏸ N later"; Undo, Info (N) and Later (N)."""
    lines, row = [], []
    bulk = undo_state(db, now)
    if bulk:
        lines.append(f"<i>{len(bulk['ids'])} cleared · Undo</i>")
        row.append({"text": "↩️ Undo", "callback_data": f"nundo:{bulk.get('token') or bulk_token(bulk['ids'])}"})
    said, undo = _last_line(db, now)
    lines += [said] if said else []
    row += [undo] if undo else []
    stopped = _stopped(st)
    if stopped:   # "Bot stopped" is info, yet the pin must say it: its line stays out of the fold
        lines.append(_heading(stopped))
    if st["info"]:
        shown = [i for i in st["info"] if i is not stopped][:CAN_WAIT]
        if shown and not st["entries"]:   # rc92: with nothing else on the card it stands there by name; beside what
            # needs you its button says how many (ruling 2026-12-19: one phone screen)
            rest = len(st["info"]) - len(shown) - bool(stopped)
            lines += [("\n" if lines else "") + "<b>Can wait</b>", *map(_wait_line, shown),
                      *([f"and {rest} more"] if rest else [])]
        row.append({"text": f"🕘 Can wait ({len(st['info'])})", "callback_data": "np:i1"})
    if st["later"]:
        row.append({"text": f"⏸ Later ({len(st['later'])})", "callback_data": "np:l1"})
    return lines, row


def _wait_line(item: dict[str, Any]) -> str:
    """One thing that can wait, on the pinned card: what happened and its name, within a phone's line."""
    lead = f"{mark(item)} " if mark(item) else ""
    if item.get("replaced_by"):
        return html.escape(lead) + replaced_line(0, {**item, "emoji": ""}).removeprefix("0. ")
    subject, title = " ".join(str(item.get("subject") or "").split()), " ".join(str(item["title"]).split())
    room = LIST_LINE - tg_len(lead)
    if not subject:
        return html.escape(lead + _fit(room, [title], [title]))
    kind = f" · {kind_word(item)}"
    name = short_name(item, room - tg_len(kind), whole=True)
    return html.escape(lead + (_fit(room, [f"{title}: {subject}", *([name + kind] if name else [])], [])
                               or short_name(item, room - tg_len(kind)) + kind))


def _last_line(db, now: float) -> tuple[str, dict[str, str] | None]:
    """The last action's line ("Dismissed <subject> · Undo", or "<what was done> · <subject>") and its Undo button
    (a single Dismiss or Later only), while it is shown."""
    last = last_state(db, now)
    if not last:
        return "", None
    name = clip(str(last.get("subject") or ""), 40)
    said = f"{last['word']} {name} · Undo" if last.get("undo") else f"{last['word']} · {name}"
    undo = {"text": "↩️ Undo", "callback_data": f"n:{int(last['id'])}:{UNDO_ONE}"} if last.get("undo") else None
    return f"<i>{html.escape(said)}</i>", undo


def _stopped(st: dict[str, Any]) -> dict[str, Any] | None:
    """The open "Bot stopped" item (an info item that leaves only when the bot is back), or None."""
    return next((i for i in st["info"] if i.get("dedupe_key") == SERVICE_KEY and i.get("title") == STOPPED_TITLE),
                None)


def _entry_callback(entry: Sequence[dict[str, Any]]) -> str:
    return f"np:g{group_ref(group_key(entry[0]))}" if len(entry) > 1 else f"n:{entry[0]['id']}"


def _item_rows(item: dict[str, Any], choose: Any = None, prefix: str = "", park: bool = True
               ) -> list[list[dict[str, str]]]:
    """An item's own buttons: its actions (real verbs only, action_ref-bound), Dismiss (not on a condition, which
    resolves itself) and Later (a Needs-you item that is not timed: `park`, H2); while its Later asks how long, the
    choices and ← Back."""
    from .telegram_ui import label
    ref = f"n:{item['id']}"
    if choose is not None and int(choose) == int(item["id"]):
        verbs = [{"text": label(prefix + text), "callback_data": f"{ref}:{code}"}
                 for code, (text, _) in LATER_CHOICES.items()] + [{"text": label(prefix + "← Back"),
                                                                    "callback_data": ref}]
    else:
        verbs = [{"text": label(prefix + action_label(a)), "callback_data": f"{ref}:{action_ref(a)}",
                  **({"style": "primary"} if str(a.get("callback_data")).startswith("rvshow:") else {})}
                 for a in item["actions"]]
        if not str(item.get("dedupe_key", "")).startswith(CONDITION_PREFIX) and not asks(item):
            verbs.append({"text": prefix + "Dismiss", "callback_data": f"{ref}:{DISMISS}"})
        if item["section"] == NEEDS and park:
            verbs.append({"text": prefix + "Later", "callback_data": f"{ref}:{LATER}"})
    width = -(-len(verbs) // -(-len(verbs) // 3)) if verbs else 3   # at most 3 a row, the rows as even as they go
    return [verbs[k:k + width] for k in range(0, len(verbs), width)]


ROW_ROOM = {1: 30, 2: 18, 3: 12, 4: 9}   # the longest label a phone shows whole in a row of 1 to 4 buttons


def pack(buttons: Sequence[dict[str, str]], keep_rows: bool = False,
         rows: Sequence[Sequence[dict[str, str]]] = ()) -> list[list[dict[str, str]]]:
    """Buttons in as few rows as a phone shows whole (R3): in order, at most 4 a row, a row taking the next button
    only while its longest label stays within ROW_ROOM for that many. `keep_rows`: `rows` as they are, or all in one
    row when that fits."""
    def fits(row):
        return len(row) <= 4 and max(tg_len(b["text"]) for b in row) <= ROW_ROOM[len(row)]
    if keep_rows:
        whole = [b for row in rows for b in row]
        return [whole] if whole and fits(whole) else [list(r) for r in rows if r]
    out: list[list[dict[str, str]]] = []
    for button in buttons:
        if out and fits(out[-1] + [button]):
            out[-1].append(button)
        else:
            out.append([button])
    if len(out) > 1:   # L5: as even as the same number of rows goes (four verbs 2 + 2, never 3 + 1)
        width = -(-len(buttons) // len(out))
        even = [list(buttons[k:k + width]) for k in range(0, len(buttons), width)]
        if len(even) == len(out) and all(fits(row) for row in even):
            return even
    return out


def _open_item(item: dict[str, Any], part: int, now: float, run_key) -> tuple[str, int, int]:
    """The open item's lines under its heading: why its last action was not done, the part counter, its body (at
    most OPEN_LINES lines on a phone open; the rest folded and paged), its earlier occurrences and its time."""
    refused = f"⚠️ <i>Not done: {html.escape(item['note'])}</i>" if item.get("note") else ""
    body, count = _item_body(item.get("body", ""), part, OPEN_LINES)
    part = min(max(1, part), count)
    shown = f"<i>Part {part} of {count}</i>" if count > 1 else ""
    return "\n".join(x for x in (refused, shown, body, members_text(item, now), _meta(item, now)) if x), part, count


def _steps(item: dict[str, Any], part: int, count: int) -> list[dict[str, str]]:
    """A long body's parts (QF-216): the whole saved text is reachable, one part a view, in place."""
    return [{"text": text, "callback_data": f"n:{item['id']}:{PART}{to}"}
            for text, to, offered in ((f"◀ Part {part - 1}", part - 1, part > 1),
                                      (f"Part {part + 1} ▶", part + 1, part < count)) if offered]


def open_heading(item: dict[str, Any], run_key, now: float, more: int = 0) -> str:
    """The open item's heading, the message's first line (the pin strip leads with it): its emoji, event, subject and
    run (_heading), with "(+k)" when k more items share its subject. A timed item (a deadline) always shows it: beside
    the full heading when that fits whole, else in the compact form "subject · kind · closes <time>", where the run
    number gives way first, then the subject's words, and the deadline never (M1, R2). The subject's words outrank
    the count on every heading (ruling; fix round 2, F4): a count that would leave no word of the subject is
    shortened ("+k") or left out."""
    extra = f" (+{more})" if more else ""
    counts = tuple(dict.fromkeys((extra, f" +{more}" if more else "", "")))
    subject = " ".join(str(item.get("subject") or "").split())

    def whole(count: str) -> tuple[str, bool]:
        """The full heading in the room `count` leaves, and whether it names the subject (an item that has one):
        _heading gives the event alone, or the place, when no two words of the subject fit."""
        room = HEADING_ROOM - tg_len(count)
        return _heading(item, run_key, room), not subject or _heading_tail(item, run_key, room)[1]
    due = item.get("due_at")
    full, named = whole(extra)
    if not due:
        return next((text + count for count in counts for text, shown in [whole(count)] if shown), full + extra)
    # rc86 A8: a deadline that is not today names its day; today's heading is as it was. Fix round 1 (ruling): the
    # zone's label is not in the heading (the body says the full time with its zone; rc84 item 1: on a pin it cost
    # the run number and the subject's words)
    tail = f" · {due_text(due, now, day=True)}"
    # F4: the full heading only while it names the subject. Given the room the count left, it was the event alone
    # ("Carousel without a slot · closes Tue 00:40 (+1)") where the compact form below keeps a word and the count
    if named and tg_len(plain(full) + tail + extra) <= HEADING_ROOM:
        return full + html.escape(tail) + extra
    lead = f"{mark(item)} " if mark(item) else ""
    run = f" · run {run_key(item['run_id']) if run_key else item['run_id']}" if (
        item.get("run_id") and "· run " in plain(full)) else ""   # the run, where the heading names it (F3)
    kind = f" · {kind_word(item)}"

    def fits(name: str, end: str) -> bool:
        return tg_len(lead + name + end) <= HEADING_ROOM

    def compact(name: str, end: str) -> str:
        return html.escape(lead) + f"<b>{html.escape(name)}</b>" + html.escape(end)
    if subject:
        # What gives way, in order (ruling, fix round 1): the run number, then the subject's words from the end. A
        # subject of two or more words is never cut to one while the "(+k)" count can still be shortened ("+k") or
        # left out; the deadline and its day never go.
        if run and fits(subject, kind + run + tail + extra):
            return compact(subject, kind + run + tail + extra)
        for least in (2, 1):   # one word (of several) only when two fit under no form of the count
            for count in counts:
                end = kind + tail + count
                name = subject if fits(subject, end) else words_within(
                    subject, lambda t, end=end: fits(t, end), least=least)
                if name:
                    return compact(name, end)
        if name := short_name(item, HEADING_ROOM - tg_len(lead + tail)):
            return compact(name, tail)
    return html.escape(lead) + f"<b>{html.escape(kind_word(item))}</b>" + html.escape(tail + extra)


def _needs_view(db, st, state, item_id, now, run_key, checked):
    """The default view: one Needs-you item open (by default the most urgent; a group's most urgent member speaks for
    its group), its heading first (the pin strip), the count line, its body and its own buttons, and "📂 All k" when
    others share its subject; then Also waiting, one line and one number button per other entry (◀ ▶ past ARROWS_PAST
    entries); then the last action, info and Later, folded. The open entry is the one not listed."""
    lines, tail = _footer(db, st, now)
    ents = st["entries"]
    if not ents:
        return _quiet(db, st, lines, tail, checked, now)
    at = next((k for k, e in enumerate(ents) if any(i["id"] == int(item_id) for i in e)), 0) if item_id else 0
    entry, choose = ents[at], state.get("choose")
    item = next((i for i in entry if item_id and i["id"] == int(item_id)), entry[0])
    head = needs_header(weight(st["needs"]), checked)
    block, part, count = _open_item(item, int(state.get("part") or 1) if item_id else 1, now, run_key)
    more = 0 if state.get("alone") else len(entry) - 1   # opened alone from its group's page: ← Group says it
    parts = [open_heading(item, run_key, now, more) + "\n" + head, block]
    steps = _steps(item, part, count)
    own = _item_rows(item, choose, park=not timed(item, st["slots"]))
    alone = bool(state.get("alone")) and len(entry) > 1
    if alone:   # R3: opened from its group's page, its own buttons packed (its verbs first, 4 a row at most)
        own = pack([b for row in own for b in row])
    rows = own + ([steps] if steps else [])
    back: list[dict[str, str]] = []
    if len(entry) > 1:   # the others about its subject: their page, one line each (M2)
        ref = group_ref(group_key(item))
        back = [{"text": "← Group" if alone else f"📂 All {len(entry)}", "callback_data": f"np:g{ref}"}]
        if not alone:
            rows.append(back)
    # numbered from 1: "4 need you" over a list that began at 2 read as a miscount
    others = list(enumerate((e for k, e in enumerate(ents) if k != at), 1))
    last = max(1, -(-len(others) // LIST_ROOM))
    page = min(max(1, int(state.get("page") or 1)), last)
    shown = others[(page - 1) * LIST_ROOM:page * LIST_ROOM]
    if shown:
        parts.append("<b>Also waiting</b>" + (f" · {page} of {last}" if last > 1 else "") + "\n"
                     + "\n".join(entry_line(n, e, now) for n, e in shown))
        rows.append([{"text": str(n), "callback_data": _entry_callback(e)} for n, e in shown])
    pager = arrows(page, last, lambda p: f"np:{p}") if len(ents) > ARROWS_PAST else []
    if lines:
        parts.append("\n".join(lines))
    if alone:   # ← Group, the arrows and info share one row where they fit (R3: the view stays on one screen)
        rows += pack(back + pager + (tail or []), keep_rows=True, rows=[back + pager, tail or []])
        return "\n\n".join(parts), rows
    if pager:
        rows.append(pager)
    if tail:
        rows.append(tail)
    return "\n\n".join(parts), rows


def member_line(k: int, item: dict[str, Any], now: float, run_key=None) -> str:
    """A group member's line on its group's page (members share the subject, so the line says the rest): its number,
    icon, event and run, or kind and deadline, within LIST_LINE units."""
    due = item.get("due_at")
    lead = f"{circled(k)} " + (f"{mark(item)} " if mark(item) else "")
    room = LIST_LINE - tg_len(lead)
    title, kind = " ".join(str(item["title"]).split()), kind_word(item)
    run = f"run {run_key(item['run_id']) if run_key else item['run_id']}" if item.get("run_id") else ""
    if due:
        whole = [f"{title} · {due_text(due, now)}", f"{kind} · {due_text(due, now)}", due_text(due, now)]
    else:
        whole = [f"{title} · {run}" if run else title, f"{kind} · {run}" if run else kind, title, kind]
    return html.escape(lead + _fit(room, whole, [title, kind]))


GROUP_ROOM = 5   # a group page's members a page (M2: the page fits one phone screen, every member its own Open)


SCREEN_LINES = 30   # one phone screen: the default view's budget, and a group page's with its members' own buttons


def screen_lines(text: str, rows: Sequence[Sequence[dict[str, str]]]) -> int:
    """The phone lines a message with no quote takes: PHONE_COLS units a line, each line wrapped on its own (a blank
    line is one), and two a button row (the tests' phone measure)."""
    return sum(max(1, -(-tg_len(ln) // PHONE_COLS)) for ln in plain(text).split("\n")) + 2 * len(rows)


def _group_inline(st, entry, head: str, now, run_key) -> tuple[str, list[list[dict[str, str]]]] | None:
    """A group's page with each member's own buttons (operator, 2026-12-19): the members' lines, then each member's
    buttons in its order, each label led by its number (① Resend for review), packed at most 4 a row and as even as
    they go (L5); a row of the members' numbers, each opening its member alone, its whole text and parts (M2); ←
    Back. None when that would not fit one phone screen (SCREEN_LINES), for the numbered list with ① Open."""
    text = head + "\n".join(member_line(k, i, now, run_key) for k, i in enumerate(entry, 1))
    rows: list[list[dict[str, str]]] = []
    for k, item in enumerate(entry, 1):
        own = _item_rows(item, prefix=f"{circled(k)} ", park=not timed(item, st["slots"]))
        rows += pack([b for row in own for b in row])
    opens = [{"text": circled(k), "callback_data": f"n:{i['id']}:{OPEN_ONE}"} for k, i in enumerate(entry, 1)]
    rows += [opens[k:k + 5] for k in range(0, len(opens), 5)]
    rows.append([{"text": "← Back", "callback_data": "np:1"}])
    return (text, rows) if screen_lines(text, rows) <= SCREEN_LINES else None


def _group_page(st, entry, state, now, run_key, checked):
    """A group's page (a merged Also waiting line, or 📂 All k): the members about one subject, most urgent first,
    one line each. With each member's own buttons where the page fits one phone screen (_group_inline); else one
    "① Open" each (4 a row), GROUP_ROOM a page with ◀ ▶, no member ever left without its button, each Open showing
    that member by itself, with its own buttons and ← Group."""
    first, ref = entry[0], group_ref(group_key(entry[0]))
    name = str(first.get("subject") or "")
    whole = f" · {len(entry)} items"
    title = words_within(name, lambda t: tg_len("📂 " + t + whole) <= HEADING_ROOM) or clip(name, 30)
    inline = _group_inline(st, entry, f"📂 <b>{html.escape(title)}</b>{whole}\n"
                           f"{needs_header(weight(st['needs']), checked)}\n\n", now, run_key)
    if inline:
        return inline
    last = max(1, -(-len(entry) // GROUP_ROOM))
    page = min(max(1, int(state.get("page") or 1)), last)
    shown = list(enumerate(entry, 1))[(page - 1) * GROUP_ROOM:page * GROUP_ROOM]
    count_ = f" · {len(entry)} items" + (f" · {page} of {last}" if last > 1 else "")
    name = str(first.get("subject") or "")
    name = words_within(name, lambda t: tg_len("📂 " + t + count_) <= HEADING_ROOM) or clip(name, 30)
    text = (f"📂 <b>{html.escape(name)}</b>{count_}\n{needs_header(weight(st['needs']), checked)}\n\n"
            + "\n".join(member_line(k, i, now, run_key) for k, i in shown))
    opens = [{"text": f"{circled(k)} Open", "callback_data": f"n:{i['id']}:{OPEN_ONE}"} for k, i in shown]
    rows = [opens[k:k + 4] for k in range(0, len(opens), 4)]
    pager = arrows(page, last, lambda p: f"np:g{ref}{p}")
    if pager:
        rows.append(pager)
    rows.append([{"text": "← Back", "callback_data": "np:1"}])
    return text, rows


def _quiet(db, st, lines, tail, checked, now):
    """Nothing needs you: the count line, then what can wait and Later; with nothing at all, what happens next. QF-188:
    nothing is claimed until every condition was read; rc92: nor while everything is paused or today has no video."""
    from . import today
    trouble = today.not_in_order(db, now)
    if trouble:
        lines = [trouble, *(["\n" + lines[0], *lines[1:]] if lines else [])]
    if not st["info"] and not st["later"] and not lines:
        if checked != "ok":
            return ("🔔 <b>Checks incomplete</b>\n\nSome checks could not run yet, so this list may be missing "
                    "something. They are tried again every 20 seconds."), ([tail] if tail else [])
        return "🔔 Nothing needs you\n\nYou are up to date.", ([tail] if tail else [])
    stopped = _stopped(st)
    if stopped:   # the pin strip leads with it when nothing needs you
        lines = [ln for ln in lines if ln != _heading(stopped)]
    lead = (_heading(stopped) + "\n") if stopped else ""
    return lead + needs_header(0, checked) + ("\n\n" + "\n".join(lines) if lines else ""), ([tail] if tail else [])


def _number_rows(numbered: Sequence[tuple[int, str]], label_of=str) -> list[list[dict[str, str]]]:
    buttons = [{"text": label_of(n), "callback_data": cb} for n, cb in numbered]
    return [buttons[k:k + 5] for k in range(0, len(buttons), 5)]


def _info_page(db, st, state, now):
    """The info list (point 8): one line and one number each, INFO_ROOM a page, Dismiss all info here (no longer on
    the top level), ← Back to the default view."""
    info = st["info"]
    last = max(1, -(-len(info) // INFO_ROOM))
    page = min(max(1, int(state.get("page") or 1)), last)
    start = (page - 1) * INFO_ROOM
    shown = list(enumerate(info[start:start + INFO_ROOM], start + 1))
    text = (f"🕘 <b>Can wait</b> · {len(info)}" + (f" · {page} of {last}" if last > 1 else "") + "\n\n"
            + "\n".join(entry_line(n, [i], now) for n, i in shown))
    rows = _number_rows([(n, f"n:{i['id']}") for n, i in shown])
    pager = arrows(page, last, lambda p: f"np:i{p}")
    if pager:
        rows.append(pager)
    real = [i for i in info if i["section"] == INFO and not str(i.get("dedupe_key") or "").startswith(
        CONDITION_PREFIX + NOT_APPROVABLE)]   # a replaced Needs-you item is never dismissed in bulk
    rows.append(([{"text": "Clear them all", "callback_data": f"nall:{info_token(real)}"}] if real else [])
                + [{"text": "← Back", "callback_data": "np:1"}])
    return text, rows


def _info_item(db, item, st, state, now, run_key):
    """One info item's page (QF-153's item page, opened from the info list): its heading first (no position line:
    QF-153, operator 2026-12-03), its body and buttons, the last action's line (an info item dismissed before it),
    then ◀ · ← Info · ▶ through the info list."""
    info = st["info"]
    k = next((n for n, i in enumerate(info) if i["id"] == item["id"]), 0)
    block, part, count = _open_item(item, int(state.get("part") or 1), now, run_key)
    said, undo = _last_line(db, now)
    heading = _heading(item, run_key, NOTE_LIMIT)
    if item.get("replaced_by"):   # its own buttons stay; it is back in Needs you if the newer run does not go on
        # M3, rc-notehead F3: the heading names the item's own run, "· timed out · run 68 → 73"
        lead = f"{mark(item)} " if mark(item) else ""
        kind, runs = f" · {kind_word(item)}", replaced_runs_said(item)
        short = replaced_runs_said(item, short=True)
        name, form = replaced_name(item, [f"{kind} · {runs}", f"{kind} · {short}", f" · {runs}", f" · {short}"],
                                   HEADING_ROOM - tg_len(lead))
        heading = (html.escape(lead) + f"<b>{html.escape(name)}</b>" + html.escape(form) if name else
                   html.escape(lead) + f"<b>{html.escape(str(item['title']))}</b>" + html.escape(f" · {runs}"))
        block = (f"<i>Run {html.escape(str(item['replaced_by']))}, a newer run of this topic, replaced run "
                 f"{html.escape(str(item.get('replaced_run') or '?'))}: it is back in Needs you if that run fails, is "
                 "rejected or cancelled.</i>\n" + block)
    text = heading + "\n\n" + block + (f"\n\n{said}" if said else "")
    steps = _steps(item, part, count)
    nav = [{"text": "← Can wait", "callback_data": f"np:i{k // INFO_ROOM + 1}"}]
    if k > 0:
        nav.insert(0, {"text": "◀", "callback_data": f"n:{info[k - 1]['id']}"})
    if k + 1 < len(info):
        nav.append({"text": "▶", "callback_data": f"n:{info[k + 1]['id']}"})
    own = _item_rows(item, park=not item.get("replaced_by"))
    return text, own + ([steps] if steps else []) + [nav + ([undo] if undo else [])]


def _later_page(st, now):
    """The Later list (point 6): each parked item, when it comes back by itself, and ↩️ to bring it back now."""
    from .local_time import show
    later = st["later"]
    lines = []
    for n, item in enumerate(later, 1):
        until = float(item["parked_until"])
        back = "until it changes" if until >= FOREVER else f"until {show(until, '%a %H:%M %Z')} or a change"
        lines.append(entry_line(n, [item], now) + f"\n<i>   {html.escape(back)}</i>")
    text = (f"⏸ <b>{len(later)} later</b>\n<i>Each comes back by itself when what it says changes, or at its "
            "time; a repeat of the same stays here, counted once.</i>\n\n" + "\n".join(lines))
    rows = _number_rows([(n, f"n:{i['id']}:{BRING_BACK}") for n, i in enumerate(later, 1)], lambda n: f"↩️ {n}")
    return text, rows + [[{"text": "← Back", "callback_data": "np:1"}]]


def _gone_page(item, run_key):
    """An item opened from the panel that left meanwhile (its time, a Dismiss elsewhere), said as what happened."""
    mark = "🗒️" if item["state"] == EXPIRED else "✅"
    gone = GONE_WORDS.get(item["state"], GONE_WORDS[""])
    back = "np:i1" if item["section"] == INFO else "np:1"
    return _heading(item, run_key) + f"\n{mark} {gone}", [[{"text": "← Back", "callback_data": back}]]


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
        stamp = show(at, "%H:%M %Z" if now - at < 12 * 3600 else "%a %H:%M %Z")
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


def _item_body(body: str, part: int = 1, open_lines: int | None = None) -> tuple[str, int]:
    """An item page's text and the number of parts it has: a short body as it is; a long one as its first lines,
    then the rest in one folded quote with its links kept (the whole when its first line is too long to show whole
    above it; never nested: a body with its own quote is kept as it is). Nothing is cut (QF-216: a 5,118-character
    notice lost its failure reason past a 1,200-character quote): a body longer than BODY_ROOM is shown in parts,
    `part` (from 1) being the one shown. With `open_lines` (the panel's open item: grill 1) the measure is a phone's
    lines: a body within them shows whole, a longer one opens on what fits above the folded quote's own lines."""
    from .asset_names import TYPED_BACK
    from .telegram_pages import shown_len, split
    body = (body or "").strip()
    if not body:
        return "", 1
    if open_lines and "<blockquote" in body and folded_height(body) > open_lines:
        # M3: a body with its own quote keeps to the open lines too: its quote's tags go (never nested), its lines
        # are then shown as any long body's, the first above one folded quote of the rest
        body = re.sub(r"</?blockquote[^>]*>", "\n", body)
        body = "\n".join(ln for ln in body.splitlines() if ln.strip())
    short = folded_height(body) <= open_lines if open_lines else tg_len(body) <= PLAIN_BODY
    room = max(PHONE_COLS, (open_lines - FOLDED_LINES) * PHONE_COLS) if open_lines else LINES_LIMIT
    if short or "<blockquote" in body or TYPED_BACK.search(body):   # a command to be copied is shown as it is
        chunks = split(body, BODY_ROOM)
        return chunks[min(max(1, part), len(chunks)) - 1], len(chunks)
    # UI-01h: the opening is said once. The lines shown whole above the quote are not quoted again (a blocked
    # booking's page said "Not posted: <label> ... because:" twice); a first line too long to show whole is cut
    # above, and the quote keeps it whole.
    lines = [ln for ln in body.splitlines() if plain(ln).strip(" •")]
    raw = [plain(ln) for ln in lines]
    shown = 0
    for n in (2, 1):
        if len(raw) > n and len(" ".join(" ".join(ln.strip(" •") for ln in raw[:n]).split())) <= room:
            shown = n
            break
    if not shown:
        opening, rest = html.escape(clip(lines_of(body), room)), _linked(body)
    else:
        opening = html.escape(clip(" ".join(ln.strip(" •") for ln in raw[:shown]), room))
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
    from .picture_card import today
    from .telegram_ui import opens_only, replayable
    callback = today(str(callback))   # a picture button an earlier release left on an item
    return replayable(callback) or str(callback).partition(":")[0] in PANEL_OPENERS or opens_only(str(callback))


def action_label(action: dict[str, str]) -> str:
    """An item-page button's label (design §6.1): an action carries no emoji ("Resend for review", "Undo
    approval"); a button that opens a screen keeps its screen's emoji ("🗓️ Posting")."""
    text = " ".join(str(action.get("text", "")).split())
    if opens_a_screen(action.get("callback_data", "")):
        return text
    bare = _LEAD.sub("", text, count=1).strip()
    return bare[:1].upper() + bare[1:] if bare else text


def part_of(verb: str) -> int | None:
    """The part a long item's step button opens (n:<id>:p<k>), or None for any other verb."""
    return int(verb[len(PART):]) if verb.startswith(PART) and verb[len(PART):].isdigit() else None
