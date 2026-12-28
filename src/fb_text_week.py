"""
src/fb_text_week.py
===================
📝 Facebook week: next week's text posts and photo cards on one screen (operator, 2026-12-27). On Sunday from
OFFER_HOUR (the audience's time) the bot writes the drafts of the coming week and offers them together; on the other
days the screen shows what is left of this week.

  each post     word for word, with its day, its format and what it rests on, and its own buttons: Edit (a text post's
                text), Skip, Swap for another
  Approve all   asks once more; its confirmation is used once and is bound to the exact texts, cards and slots shown. If
                one of them changed since, nothing is booked and it says which
  Swap          writes another post for the same day, from another episode where one fits. The one there now stays (a
                booked one stays booked) until the new one is written; a booked one is replaced only when you approve
                the new one

Nothing is posted without an approval: a draft whose text or slot changes needs a new one.
"""
from __future__ import annotations

import html
import json
import logging
import secrets
import time as _clock
from datetime import UTC, datetime, time, timedelta
from typing import Any

from . import fb_text_post as ft, feed_switch, notifications, post_schedule
from .fb_text_post import item_key

log = logging.getLogger(__name__)

OFFER_HOUR = 8
ITEM = "fbweek"
CONSENT_NS = "fbweek-consent"
SWAPS = "fb_week_swaps"          # the posts you asked another one for: ids, until each is written
OPEN = {"text": "📝 See the posts", "callback_data": "v2.week:"}
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def week_end(now: datetime) -> datetime:
    """The end of the days on offer: this Sunday, or from Sunday OFFER_HOUR the next one."""
    here = now.astimezone(post_schedule.tz())
    left = 6 - here.weekday()
    if left == 0 and here.hour >= OFFER_HOUR:
        left = 7
    return datetime.combine(here.date() + timedelta(days=left), time(23, 59), post_schedule.tz())


def _slot(post: dict[str, Any]) -> datetime | None:
    raw = post.get("due_at") if post["status"] in ft.LIVE else (post["detail"].get("slot") or post.get("due_at"))
    return post_schedule._parse(raw)


def posts(db: Any, now: datetime) -> list[dict[str, Any]]:
    """The days' posts, by slot: drafts, booked ones, those you skipped (they can come back)."""
    end, out = week_end(now), []
    for p in db.list_scheduled_posts((ft.DRAFT, "pending", ft.SKIPPED)):
        if p["kind"] not in ft.FEED_KINDS or not p["detail"].get("text"):
            continue
        if p["status"] == ft.SKIPPED and p["detail"].get("skipped_by") != "operator":
            continue
        at = _slot(p)
        if at and now <= at <= end:
            out.append((at, p["id"], p))
    return [p for _, _, p in sorted(out, key=lambda x: x[:2])]


def drafts(db: Any, now: datetime) -> list[dict[str, Any]]:
    return [p for p in posts(db, now) if p["status"] == ft.DRAFT]


def _day(post: dict[str, Any]) -> str:
    at = _slot(post)
    return DAYS[at.astimezone(post_schedule.tz()).weekday()] if at else "?"


def about(db: Any, post: dict[str, Any]) -> str:
    """What a post is about, in few words: its episode's short name, or its date."""
    from . import history_dates
    return history_dates.label(post["run_id"]).partition(": ")[2] or db.run_name(post["run_id"])


def source_words(post: dict[str, Any]) -> str:
    """The sites a date rests on; an episode's post names its sources in its own last line."""
    from .anniversaries import site
    pages = (post["detail"].get("entry") or {}).get("sources") or []
    return "Checked against " + ", ".join(dict.fromkeys(site(u) for u in pages)) if pages else ""


def _format(post: dict[str, Any]) -> str:
    return ft.ALL_FORMATS[post["detail"].get("format") or "F1"].name


def _swapping(db: Any) -> list[int]:
    try:
        return [int(i) for i in json.loads(db.get_setting(SWAPS) or "[]")]
    except (TypeError, ValueError):
        return []


def screen(db: Any, now: datetime | None = None, note: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    now = now or datetime.now(UTC)
    found, waiting = posts(db, now), _swapping(db)
    todo = [p for p in found if p["status"] == ft.DRAFT]
    booked = sum(p["status"] == "pending" for p in found)
    lines = ["📝 <b>Facebook week</b>",
             f"{len(todo)} to approve · {booked} approved" if found else "No post is waiting for you."]
    if note:
        lines += ["", note]
    rows: list[list[dict[str, str]]] = []
    if todo:
        rows.append([{"text": f"✅ Approve all ({len(todo)})", "callback_data": "v2.weekask:"}])
    for p in found:
        at, day, pid = _slot(p), _day(p), p["id"]
        photo = p["kind"] == ft.PHOTO_LANE.kind
        state = {"pending": " · ✅ approved", ft.SKIPPED: " · ⏭ skipped"}.get(p["status"], "")
        lines += ["", f"<b>{html.escape(post_schedule.fmt(at)) if at else day}</b>",
                  f"{ft.lane_of(p['kind']).icon} {html.escape(_format(p))}: {html.escape(about(db, p))}{state}"]
        if sources := source_words(p):
            lines.append(html.escape(sources))
        if p["detail"].get("replaces"):
            lines.append("Takes the place of the approved post of that day when you approve it.")
        if p["status"] == ft.SKIPPED:
            rows.append([{"text": f"↩️ Bring back {day}",
                          "callback_data": f"{ft.lane_of(p['kind']).cb}undo:{pid}"}])
            continue
        if photo:
            lines.append(ft._block("On the picture: " + (p["detail"].get("overlay") or "")))
        lines.append(ft._block(p["detail"]["text"]))
        if (p["detail"].get("entry") or {}).get("recheck"):
            lines.append(f"🔎 Look this up again before the day: {html.escape(p['detail']['entry']['recheck'])}")
        if pid in waiting:
            lines.append("🔁 Another one is being written.")
        first = {"text": f"🏞 See {day}", "callback_data": f"fbp:{pid}"} if photo else (
            {"text": f"✏️ Edit {day}", "callback_data": f"fbtedit:{pid}"})
        swap = {"text": f"🔁 Swap {day}", "callback_data": f"v2.weekswap:{pid}"}
        if p["status"] == "pending":
            rows.append([{"text": f"📄 Open {day}", "callback_data": f"{ft.lane_of(p['kind']).cb}:{pid}"}, swap])
        else:
            rows.append([first, {"text": f"⏭ Skip {day}", "callback_data": f"v2.weekskip:{pid}"}, swap])
    empty = _empty_words(db, now)
    if empty:
        lines += ["", html.escape(empty)]
    if not found and not any(feed_switch.on(db, k) for k in feed_switch.KINDS):
        lines += ["", "Text posts and photo cards are off."]
    if found:
        lines += ["", "Nothing is posted without your approval."]
    rows.append([{"text": "📊 How they do", "callback_data": "v2.weekrep:"},
                 {"text": "📘 On or off", "callback_data": "v2.feed:"}])
    return "\n".join(lines), rows


# ------------------------------------------------------------------ the days without a post
EMPTY = "fb_week_empty"          # {day: why}: the days nothing fitted, each said once


def _empty(db: Any) -> dict[str, str]:
    try:
        value = json.loads(db.get_setting(EMPTY) or "{}")
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def note_empty(db: Any, slot: datetime, why: str, keep: bool = False) -> None:
    """Notes why a day has no post. `keep`: a reason noted before stands (what its drafts failed on)."""
    day = slot.astimezone(post_schedule.tz()).date().isoformat()
    kept = {d: w for d, w in _empty(db).items() if d >= (slot - timedelta(days=30)).date().isoformat()}
    if kept.get(day) != why and not (keep and kept.get(day)):
        db.set_setting(EMPTY, json.dumps({**kept, day: why}))


def clear_empty(db: Any, slot: datetime) -> None:
    kept, day = _empty(db), slot.astimezone(post_schedule.tz()).date().isoformat()
    if kept.pop(day, None):
        db.set_setting(EMPTY, json.dumps(kept))


def _empty_words(db: Any, now: datetime) -> str:
    today, end = now.astimezone(post_schedule.tz()).date().isoformat(), week_end(now).date().isoformat()
    said = [f"{DAYS[datetime.fromisoformat(d).weekday()]}: no post, {why}" for d, why in sorted(_empty(db).items())
            if today <= d <= end]
    return "\n".join(said)


# ------------------------------------------------------------------ the offer
def offer(db: Any, say: Any, now: datetime, made: list[int]) -> None:
    """Puts what waits for you in one Needs-you item: the week when several posts wait, a single one's own card when one
    does. An empty day is said there, or on its own once."""
    todo = drafts(db, now)
    empty, said = _empty_words(db, now), "fb_week_empty_said"
    if len(todo) > 1:
        lines = [f"📝 <b>Facebook posts to approve: {len(todo)}</b>", ""]
        lines += [f"{_day(p)}: {html.escape(_format(p))}, {html.escape(about(db, p))}" for p in todo]
        lines += [html.escape(empty)] if empty else []
        lines += ["", "Read them, change what you like, approve them in one go. Nothing is posted without you."]
        ft._say(say, "\n".join(lines), section="needs", key=ITEM, replace=True, buttons=[[OPEN]],
                slot=min(s.timestamp() for p in todo if (s := _slot(p))))
        for p in todo:
            notifications.close_key(db, item_key(p["id"], ft.lane_of(p["kind"])))
    elif todo and todo[0]["id"] in made:
        lane = ft.lane_of(todo[0]["kind"])
        text, buttons = ft._hooks(lane).card(db, todo[0])
        run = todo[0]["run_id"]
        ft._say(say, text, section="needs", key=item_key(todo[0]["id"], lane), replace=True, buttons=buttons,
                **({"run": run} if db.get_run(run) else {}))
    elif empty and db.get_setting(said) != empty:
        ft._say(say, f"📝 <b>A day without a Facebook post</b>\n\n{html.escape(empty)}", section="info",
                key="fbweek-empty", replace=True)
    if empty:
        db.set_setting(said, empty)


def settle(db: Any, now: datetime | None = None) -> None:
    """The week's item is answered once no draft of it waits any more."""
    if not drafts(db, now or datetime.now(UTC)):
        notifications.resolve(db, ITEM)


# ------------------------------------------------------------------ Approve all
def consent(db: Any, now: datetime) -> tuple[str | None, list[dict[str, Any]], list[str]]:
    """(a one-use confirmation of every waiting draft as it is now, those drafts, why some cannot be booked)."""
    from .telegram_state import initialize, put
    initialize(db)
    bindings, ready, left = [], [], []
    for p in drafts(db, now):
        why = ft.booking_problem(db, p)
        held = None if why else ft._binding(db, p, ft.lane_of(p["kind"]))
        if held is None:
            left.append(f"{_day(p)}: {why or 'no free slot is ahead'}")
            continue
        bindings.append({**held, "kind": p["kind"]})
        ready.append(p)
    if not bindings:
        return None, [], left
    token = secrets.token_urlsafe(6)
    put(db, CONSENT_NS, token, {"posts": bindings, "until": _clock.time() + ft.CONSENT_SECONDS})
    return token, ready, left


def ask(db: Any, now: datetime, dry_run: bool) -> tuple[str, list[list[dict[str, str]]]]:
    token, ready, left = consent(db, now)
    if not token:
        return screen(db, now, "⚠️ Nothing can be approved now."
                      + "".join(f"\n• {html.escape(x)}" for x in left))
    lines = [f"📝 <b>Approve these {len(ready)} posts?</b>" if len(ready) > 1 else "📝 <b>Approve this post?</b>", "",
             "Each is booked for its day and posted to the Facebook Page then, word for word as on the page before."]
    if dry_run:
        lines.append("This bot is in dry-run mode: at each slot the request is recorded, not sent.")
    for p in ready:
        slot = ft._hooks(ft.lane_of(p["kind"])).slot_for(db, p)
        first = ft.body_of(p["detail"]["text"]).split("\n", 1)[0]
        lines += ["", f"<b>{html.escape(post_schedule.fmt(slot))}</b>",
                  f"{html.escape(_format(p))}: {html.escape(first)}"]
    if left:
        lines += ["", "Not among them:", *(f"• {html.escape(x)}" for x in left)]
    return "\n".join(lines), [[{"text": f"✅ Yes, approve {len(ready)}", "callback_data": f"v2.weekgo:{token}"}],
                              [{"text": "← Back to the posts", "callback_data": "v2.week:"}]]


def approve(db: Any, token: str, now: datetime, dry_run: bool) -> tuple[str, list[list[dict[str, str]]]]:
    """Books every post the confirmation named, or none: each must still be the text, card and slot it named."""
    from .telegram_state import initialize, take
    initialize(db)
    held = take(db, CONSENT_NS, token) if token else None
    if not isinstance(held, dict):
        return screen(db, now, "Nothing changed: this confirmation was already used or is no longer valid.")
    if _clock.time() >= float(held.get("until") or 0):
        return screen(db, now, "Nothing changed: this confirmation expired. Tap Approve all again.")
    ready, changed = [], []
    for b in held["posts"]:
        post = ft.get(db, b["post"], b["kind"])
        current = ft._binding(db, post, ft.lane_of(b["kind"])) if post and post["status"] == ft.DRAFT else None
        if post is None or current is None or any(b.get(k) != v for k, v in current.items()):
            changed.append(_day(post) if post else "one post")
        elif why := ft.booking_problem(db, post):
            changed.append(f"{_day(post)} ({why})")
        else:
            ready.append((post, b))
    if changed:
        return screen(db, now, "Nothing was approved: " + html.escape(", ".join(changed)) + " changed since you "
                      "confirmed. Look again, then tap Approve all.")
    booked = [p for p, b in ready if ft.book(db, p, b, ft.lane_of(p["kind"]), dry_run)]
    settle(db, now)
    missed = len(ready) - len(booked)
    said = f"✅ {len(booked)} post{'' if len(booked) == 1 else 's'} approved and booked."
    return screen(db, now, said + (f" {missed} not: decided meanwhile." if missed else ""))


# ------------------------------------------------------------------ Swap
def swap(db: Any, ref: str, now: datetime) -> tuple[str, list[list[dict[str, str]]]]:
    post = next((p for p in posts(db, now) if str(p["id"]) == ref.strip()), None)
    if post is None or post["status"] == ft.SKIPPED:
        return screen(db, now, "Nothing changed: that post is not waiting any more.")
    waiting = _swapping(db)
    if post["id"] not in waiting:
        db.set_setting(SWAPS, json.dumps([*waiting, post["id"]]))
    return screen(db, now, f"🔁 Another post for {_day(post)} is being written. It takes a minute or two; this one "
                  + ("stays booked until you approve the new one." if post["status"] == "pending" else
                     "stays here until then."))


def do_swaps(db: Any, say: Any, now: datetime | None = None) -> list[int]:
    """Writes the posts you asked for (the daemon, each minute). One that cannot be written is said, and the post it was
    for stays as it was; an outage leaves it for the next minutes."""
    now = now or datetime.now(UTC)
    made = []
    for pid in _swapping(db):
        post = next((p for p in posts(db, now) if p["id"] == pid), None)
        if post is not None and post["status"] in (ft.DRAFT, "pending"):
            try:
                for _ in range(ft.TRIES):   # one that fails the checks gives way to the next
                    new = ft._hooks(ft.lane_of(post["kind"])).make_other(db, post)
                    if new is None or new["status"] == ft.DRAFT:
                        break
            except Exception:   # noqa: BLE001 - an outage: this one stays, the next pass tries again
                log.exception("Another post for %s could not be written.", post["id"])
                continue
            if new is not None and new["status"] == ft.DRAFT:
                made.append(new["id"])
                if post["status"] == ft.DRAFT:
                    db.update_scheduled_post(pid, ft.SKIPPED, expect=ft.DRAFT, detail=dict(
                        post["detail"], skipped_by="swap", reason="you took another one for its day"))
                    notifications.close_key(db, item_key(pid, ft.lane_of(post["kind"])))
            elif say:
                why = (new or {}).get("detail", {}).get("reason") or "no other episode or date has facts that fit it"
                ft._say(say, f"🔁 <b>No other post for {_day(post)}</b>\n\n{html.escape(why)}. The one there now "
                        "stays.", section="info", key=f"fbweek-swap:{pid}", replace=True, buttons=[[OPEN]])
        db.set_setting(SWAPS, json.dumps([i for i in _swapping(db) if i != pid]))
    if made and say:
        offer(db, say, now, made)
    return made


# ------------------------------------------------------------------ the buttons
def answer(db: Any, command: str, args: str, now: datetime | None = None) -> tuple[str, list[list[dict[str, str]]]]:
    from .posting_view import POSTS_ONLY_PROMOTED_KEY
    now = now or datetime.now(UTC)
    dry_run = db.get_setting(POSTS_ONLY_PROMOTED_KEY) == "true"
    if command == "v2.weekask":
        return ask(db, now, dry_run)
    if command == "v2.weekgo":
        return approve(db, args.strip(), now, dry_run)
    if command == "v2.weekswap":
        return swap(db, args, now)
    if command == "v2.weekrep":
        from .fb_post_report import screen as report
        return report(db, now)
    if command == "v2.weekskip":
        post = next((p for p in drafts(db, now) if str(p["id"]) == args.strip()), None)
        if post is None:
            return screen(db, now, "Nothing changed: that post is not waiting any more.")
        ft.handle(db, ft.lane_of(post["kind"]).cb + "skip", str(post["id"]))
        return screen(db, now, f"⏭ {_day(post)} skipped. Nothing will post then.")
    return screen(db, now)
