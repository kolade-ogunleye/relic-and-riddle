"""
src/fb_text_week.py
===================
📝 Facebook week: next week's text posts and photo cards on one screen (operator, 2026-12-27). On Sunday from
OFFER_HOUR (the audience's time) the bot writes the drafts of the coming week and offers them together; on the other
days the screen shows what is left of this week.

  each post     word for word, with its day, its format and what it rests on, and its own buttons: Edit (a text post's
                text), Skip, Swap for another
  Approve all   on the last page. It carries what the page showed (`digest`: each post's id, revision, text or card and
                slot) and is refused when the page changed since. It asks once more, naming how many posts and days; its
                confirmation is used once and is bound to the same. A post another one is being written for, and one
                whose shown day is taken, stay out and are named; no post is booked for a day other than the one shown
  Swap          writes another post for the same day, from another episode where one fits. The one there now stays (a
                booked one stays booked) until the new one is written; a booked one is replaced only when you approve
                the new one

A draft you did not approve before its slot expires; its facts and its date are free again. Such a day, and one nothing
could be written for, is said in the next week's message, never on its own. Each week's message rings once.

Nothing is posted without an approval: a draft whose text or slot changes needs a new one.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import secrets
import time as _clock
from datetime import UTC, datetime, time, timedelta
from typing import Any

from . import fb_text_post as ft, feed_budget, feed_switch, notifications, post_schedule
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
    for p in ft.feed_rows(db, (ft.DRAFT, "pending", ft.SKIPPED)):
        if not p["detail"].get("text"):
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
    live = {p["id"] for p in db.list_scheduled_posts(ft.LIVE)}
    todo = [p for p in found if p["status"] == ft.DRAFT]
    booked = sum(p["status"] == "pending" for p in found)
    lines = ["📝 <b>Facebook week</b>",
             f"{len(todo)} to approve · {booked} approved" if found else "No post is waiting for you."]
    if note:
        lines += ["", note]
    rows: list[list[dict[str, str]]] = []
    if todo:
        rows.append([{"text": f"✅ Approve all ({len(todo)})", "callback_data": f"v2.weekask:{digest(db, now)}"}])
    for p in found:
        at, day, pid = _slot(p), _day(p), p["id"]
        photo = p["kind"] == ft.PHOTO_LANE.kind
        state = {"pending": " · ✅ approved", ft.SKIPPED: " · ⏭ skipped"}.get(p["status"], "")
        lines += ["", f"<b>{html.escape(post_schedule.fmt(at)) if at else day}</b>",
                  f"{ft.lane_of(p['kind']).icon} {html.escape(_format(p))}: {html.escape(about(db, p))}{state}"]
        if sources := source_words(p):
            lines.append(html.escape(sources))
        if p["status"] == ft.DRAFT and p["detail"].get("replaces") in live:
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
    if not found and (why := why_empty(db, now, bool(empty))):
        lines += ["", html.escape(why)]
    if found:
        lines += ["", "Nothing is posted without your approval."]
    from . import fb_text_trial
    if fb_text_trial.allowed(db):   # never on a bot that posts
        rows.append([fb_text_trial.BUTTON])
    rows.append([{"text": "📊 How they do", "callback_data": "v2.weekrep:"},
                 {"text": "📘 On or off", "callback_data": "v2.feed:"}])
    return "\n".join(lines), rows


def why_empty(db: Any, now: datetime, days_said: bool = False) -> str:
    """Why no post waits for you, in a sentence: what holds every draft back now, else (unless the days say why
    themselves, `days_said`) what the last planning pass found. "" when nothing is known."""
    from . import fb_text_supply
    from .control import is_paused
    kinds = [k for k in feed_switch.KINDS if feed_switch.on(db, k)]
    if not kinds:
        return "Text posts and photo cards are off."
    if not feed_switch.planner_runs(db, now):
        return feed_switch.NO_PLANNER
    if is_paused(db):
        return "The bot is paused: drafts are written again once you resume it."
    if held := feed_budget.braked(db, now):
        return f"Held by the weekly cost brake: {held}."
    if days_said:
        return ""
    passes = {k: feed_switch.last_pass(db, k) for k in kinds}
    said = [f"{feed_switch.NAMES[k]}: {PASS_SAID.get(why, why)}." for k, (_, why) in passes.items() if why]
    if said:   # what the last pass itself found comes first: a date in history needs no episode
        return "\n".join(said)
    if not fb_text_supply.episodes(db):
        return "No episode is published yet, so no post can be written, except a date in history."
    if not all(at for at, _ in passes.values()):
        return "The first drafts are written at the next planning pass, within half an hour."
    return ""


# A pass's own reason (feed_switch.last_pass) as a sentence of its own: BROKEN is written to follow "because"
PASS_SAID = {ft.BROKEN: "the last planning pass stopped on an error in the bot (its log has the details); the next "
                        "pass tries again within half an hour"}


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
    said = [f"{datetime.fromisoformat(d):%A}: no draft, because {why}" for d, why in sorted(_empty(db).items())
            if today <= d <= end]
    return "\n".join(said)


def expire(db: Any, now: datetime) -> None:
    """Ends each draft whose slot has come without your approval."""
    gone = [p for p in ft.feed_rows(db, (ft.DRAFT,)) if p["detail"].get("text")
            and (at := _slot(p)) and at <= now]
    for p in gone:
        if db.update_scheduled_post(p["id"], ft.EXPIRED, expect=ft.DRAFT, detail=dict(
                p["detail"], reason="not approved before its slot", expired_at=now.astimezone(UTC).isoformat())):
            notifications.close_key(db, item_key(p["id"], ft.lane_of(p["kind"])))
    if gone:
        settle(db, now)


# ------------------------------------------------------------------ the offer
OFFERED = "fb_week_offered"      # {"week": its last day, "missed": what its message says of the week before}


def _week(db: Any, now: datetime) -> tuple[bool, str, str]:
    """(whether this week is offered for the first time, its name, what its message says of the days missed before)."""
    try:
        held = json.loads(db.get_setting(OFFERED) or "{}")
    except ValueError:
        held = {}
    name = week_end(now).date().isoformat()
    if held.get("week") == name:
        return False, name, str(held.get("missed") or "")
    today = now.astimezone(post_schedule.tz()).date()
    since = datetime.fromisoformat(held["week"]).date() if held.get("week") else today
    since = min(since, today) - timedelta(days=6)
    late = {day: f"{_day(p)}: {_format(p)}, {about(db, p)}: not approved in time" for p in ft.feed_rows(
        db, (ft.EXPIRED,)) if p["detail"].get("expired_at") and not p["detail"].get(
        "approved_at") and (at := _slot(p)) and since <= (day := at.astimezone(post_schedule.tz()).date()) <= today}
    for iso, why in _empty(db).items():
        day = datetime.fromisoformat(iso).date()
        if since <= day < today:
            late.setdefault(day, f"{day:%A}: no draft, because {why}")
    missed = "\n".join(["Not posted last week:", *(late[d] for d in sorted(late))]) if late and held else ""
    db.set_setting(OFFERED, json.dumps({"week": name, "missed": missed}))
    return True, name, missed


ON_CARD = "fb_week_on_card"      # what the single post's card says of the days without a draft


def _on_card(db: Any) -> str:
    return db.get_setting(ON_CARD) or ""


def offer(db: Any, say: Any, now: datetime, made: list[int]) -> None:
    """Puts what waits for you in one Needs-you item, which rings once a week: the week when several posts wait, a
    single one's own card when one does. An empty day is said there; a week nothing could be written for is said
    once."""
    todo, empty = drafts(db, now), _empty_words(db, now)
    first, name, missed = _week(db, now)
    empty = "\n\n".join(x for x in (empty, missed) if x)
    if len(todo) > 1 or (todo and missed):
        lines = [f"📝 <b>Facebook posts to approve: {len(todo)}</b>", ""]
        lines += [f"{_day(p)}: {html.escape(_format(p))}, {html.escape(about(db, p))}" for p in todo]
        lines += ["", html.escape(empty)] if empty else []
        lines += ["", "Read them, change what you like, approve them in one go. Nothing is posted without you."]
        ft._say(say, "\n".join(lines), section="needs", key=ITEM, replace=True, buttons=[[OPEN]], matter=name,
                slot=min(s.timestamp() for p in todo if (s := _slot(p))))
        for p in todo:
            notifications.close_key(db, item_key(p["id"], ft.lane_of(p["kind"])))
    elif todo and (todo[0]["id"] in made or (empty != _on_card(db) and notifications.has_open(
            db, item_key(todo[0]["id"], ft.lane_of(todo[0]["kind"]))))):   # new, or a day was lost since it was sent
        lane = ft.lane_of(todo[0]["kind"])
        text, buttons = ft._hooks(lane).card(db, todo[0])
        text += f"\n\n{html.escape(empty)}" if empty else ""
        db.set_setting(ON_CARD, empty)
        run = todo[0]["run_id"]
        ft._say(say, text, section="needs", key=item_key(todo[0]["id"], lane), replace=True, buttons=buttons,
                **({"run": run} if db.get_run(run) else {}))
    elif empty and first and not todo:
        ft._say(say, f"📝 <b>No Facebook post waits for you this week</b>\n\n{html.escape(empty)}", section="info",
                key="fbweek-empty", replace=True)


def settle(db: Any, now: datetime | None = None) -> None:
    """The week's item is answered once no draft of it waits any more."""
    if not drafts(db, now or datetime.now(UTC)):
        notifications.resolve(db, ITEM)


# ------------------------------------------------------------------ Approve all
def digest(db: Any, now: datetime) -> str:
    """What the page shows of the posts Approve all is for: any change of it makes the button say so."""
    waiting = _swapping(db)
    shown = [[p["id"], p["detail"].get("revision"), ft._hooks(ft.lane_of(p["kind"])).content_sha(p), str(_slot(p)),
              p["id"] in waiting] for p in drafts(db, now)]
    return hashlib.sha256(json.dumps(shown).encode()).hexdigest()[:16]


def _left_out(db: Any, post: dict[str, Any], held: dict[str, Any] | None) -> str:
    """Why a waiting post is not among those Approve all books, or ""."""
    if post["id"] in _swapping(db):
        return "another one is being written"
    if why := ft.booking_problem(db, post):
        return why
    if held is None:
        return "no free slot is ahead"
    return "" if post_schedule._parse(held["slot"]) == _slot(post) else "its day is taken"


def consent(db: Any, now: datetime) -> tuple[str | None, list[dict[str, Any]], list[str]]:
    """(a one-use confirmation of every waiting draft as it is now, those drafts, why some cannot be booked)."""
    from .telegram_state import initialize, put
    initialize(db)
    bindings, ready, left = [], [], []
    for p in drafts(db, now):
        held = ft._binding(db, p, ft.lane_of(p["kind"]))
        why = _left_out(db, p, held)
        if held is None or why:
            left.append(f"{_day(p)}: {why}")
            continue
        bindings.append({**held, "kind": p["kind"]})
        ready.append(p)
    if not bindings:
        return None, [], left
    token = secrets.token_urlsafe(6)
    put(db, CONSENT_NS, token, {"posts": bindings, "until": _clock.time() + ft.CONSENT_SECONDS})
    return token, ready, left


def ask(db: Any, now: datetime, dry_run: bool, shown: str) -> tuple[str, list[list[dict[str, str]]]]:
    if shown != digest(db, now):
        return screen(db, now, "⚠️ The page changed since you read it, so nothing was approved. Please read it again.")
    token, ready, left = consent(db, now)
    if not token:
        return screen(db, now, "⚠️ Nothing can be approved now."
                      + "".join(f"\n• {html.escape(x)}" for x in left))
    n, days = len(ready), len({ft._day(p["detail"].get("slot")) for p in ready})
    lines = [f"📝 <b>Approve {n} post{'' if n == 1 else 's'} for {days} day{'' if days == 1 else 's'}?</b>", "",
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
        elif why := _left_out(db, post, current):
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
    if held_up := ft.may_write(db, ft.lane_of(post["kind"]), now):
        return screen(db, now, f"🔁 Not now: {html.escape(held_up)}. This one stays as it is.")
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
    expire(db, now)
    if not _swapping(db) or not ft._planning.acquire(blocking=False):
        return []   # nothing asked for, or a planning pass is writing: the next minute
    try:
        ft.drop_unwritten(db)
        made = _write_swaps(db, say, now)
    finally:
        ft._planning.release()
    if made and say:
        offer(db, say, now, made)
    return made


def _write_swaps(db: Any, say: Any, now: datetime) -> list[int]:
    made = []
    for pid in _swapping(db):
        post = next((p for p in posts(db, now) if p["id"] == pid), None)
        if post is not None and post["status"] in (ft.DRAFT, "pending"):
            lane, name = ft.lane_of(post["kind"]), f"swap:{pid}"
            if feed_budget.waits(db, name, now) or (ft.may_write(db, lane, now) and not feed_budget.braked(db, now)):
                continue   # a model did not answer lately; or paused or off: it stays asked for
            new, why = None, feed_budget.braked(db, now)
            try:
                for _ in range(0 if why else ft.TRIES):   # one that fails the checks gives way to the next
                    with feed_budget.metered(db, now):
                        new = ft._hooks(lane).make_other(db, post)
                    if new is None or new["status"] == ft.DRAFT:
                        break
            except Exception as e:   # noqa: BLE001 - an outage or an error: this one stays, a later pass tries again
                log.exception("Another post for %s could not be written.", post["id"])
                if feed_budget.failed(db, name, now) < feed_budget.TRIES_A_DAY:
                    continue
                new, why = None, (f"Not written, because {ft.why_not_written(e)}, three times today. "
                                  "Tap Swap again later")
            if new is not None and new["status"] == ft.DRAFT:
                made.append(new["id"])
                if post["status"] == ft.DRAFT:
                    db.update_scheduled_post(pid, ft.SKIPPED, expect=ft.DRAFT, detail=dict(
                        post["detail"], skipped_by="swap", reason="you took another one for its day"))
                    notifications.close_key(db, item_key(pid, ft.lane_of(post["kind"])))
            elif say:
                why = why or (new or {}).get("detail", {}).get("reason") or (
                    "no other episode or date has facts that fit it")
                ft._say(say, f"🔁 <b>No other post for {_day(post)}</b>\n\n"
                        f"{html.escape(why[:1].upper() + why[1:])}. The one there now stays.", section="info",
                        key=f"fbweek-swap:{pid}", replace=True, buttons=[[OPEN]])
        db.set_setting(SWAPS, json.dumps([i for i in _swapping(db) if i != pid]))
    return made


# ------------------------------------------------------------------ the buttons
def answer(db: Any, command: str, args: str, now: datetime | None = None, start: Any = None
           ) -> tuple[str, list[list[dict[str, str]]]] | None:
    """`start`: what begins the test drafts' job (fb_text_trial); None once it draws its own screen."""
    from .posting_view import POSTS_ONLY_PROMOTED_KEY
    now = now or datetime.now(UTC)
    if command.startswith("v2.weektest"):
        from . import fb_text_trial
        return fb_text_trial.answer(db, command, args, start, now)
    dry_run = db.get_setting(POSTS_ONLY_PROMOTED_KEY) == "true"
    if command == "v2.weekask":
        return ask(db, now, dry_run, args.strip())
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
