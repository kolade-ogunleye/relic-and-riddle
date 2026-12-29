"""
src/feed_switch.py
==================
Facebook text posts and photo cards are switched on and off in the bot (operator, 2026-12-27), on 🗓 The week.

What you chose is stored in the database (a setting of its own for each kind, only once chosen) and wins.
FB_TEXT_POSTS and FB_PHOTO_CARDS in .env are the starting value where nothing was chosen, so installing this changes
nothing. `on` is the one reader of all of it, asked at each use: a change holds at the next pass, with no restart
(tests/test_rc100_feed_switch.py fails on any other direct read).

Switching on asks once more and starts drafts for your review: nothing posts without your approval. Switching off holds
at once: no new draft is written; what you approved stays booked and is cancelled on its own card. A kind whose every
day is a Facebook carousel day (or, for the photo cards, a text post day) is not switched on: it says which days are
taken.

How many text posts a week is chosen on the same screen (PLANS): two, or one every weekday with a photo card at the
weekend. That choice is stored too and wins; FB_TEXT_POST_DAYS is the starting value (`text_days`, its one reader). The
photo cards' days stay in the settings (FB_PHOTO_CARD_DAYS).
"""
from __future__ import annotations

import html
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config, post_schedule

log = logging.getLogger(__name__)

STATE = "facebook_feed:"        # and the kind: "on" or "off"
TEXT, PHOTO = "text", "photo"
KINDS = (TEXT, PHOTO)
NAMES = {TEXT: "Text posts", PHOTO: "Photo cards"}
ICONS = {TEXT: "📝", PHOTO: "🏞"}
_DAYS = dict(zip(config.WEEKDAYS, ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"), strict=True))


PLAN = STATE + "plan"
TWO, EVERY = "two", "every"
PLANS = {TWO: ["mon:f1", "fri:f2"], EVERY: ["mon:f1", "tue:f5", "wed:f3", "thu:f4", "fri:f2"]}
PLAN_NAMES = {TWO: "Two a week", EVERY: "Every day"}


def text_days(db: Any = None) -> list[str]:
    """The text posts' weekdays with their formats ("mon:f1"): your plan, else the setting's."""
    chosen = db.get_setting(PLAN) if db is not None else None
    return PLANS.get(chosen or "", config.FB_TEXT_POST_DAYS)


def plan(db: Any) -> str:
    """The plan that holds now, TWO or EVERY, or "" when the setting names other days."""
    days = [d.strip().lower() for d in text_days(db)]
    return next((p for p, names in PLANS.items() if days == names), "")


def choose_plan(db: Any, name: str) -> bool:
    """Stores your plan and writes it to the activity log. False when it was already so."""
    if name not in PLANS or db.get_setting(PLAN) == name:
        return False
    db.set_setting(PLAN, name)
    db.record_audit_event("", username="", action="setting", payload=f"Facebook posts: {PLAN_NAMES[name].lower()}")
    log.info("Facebook posts: %s.", PLAN_NAMES[name].lower())
    return True


def _chosen(db: Any, kind: str) -> bool | None:
    return {"on": True, "off": False}.get(db.get_setting(STATE + kind) or "") if db is not None else None


def on(db: Any, kind: str) -> bool:
    """Whether this kind is on: your choice, else the setting's starting value (`db` None: the starting value)."""
    chosen = _chosen(db, kind)
    if chosen is not None:
        return chosen
    return bool(config.FB_TEXT_POSTS if kind == TEXT else config.FB_PHOTO_CARDS)


def _lane(kind: str) -> Any:
    from .fb_text_post import PHOTO_LANE, TEXT_LANE
    return TEXT_LANE if kind == TEXT else PHOTO_LANE


def free_days(db: Any, kind: str) -> list[str]:
    """The weekdays ("mon") this kind really posts on."""
    from . import fb_photo_card, fb_text_post
    return list(fb_text_post.slot_days(db) if kind == TEXT else fb_photo_card.slot_days(db))


def _days(names: list[str]) -> str:
    said = [_DAYS[d] for d in config.WEEKDAYS if d in names]
    return " and ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)


def wanted_days(db: Any, kind: str) -> list[str]:
    raw = text_days(db) if kind == TEXT else config.FB_PHOTO_CARD_DAYS
    return list(dict.fromkeys(d for item in raw if (d := item.strip()[:3]) in _DAYS))


def taken_words(db: Any, kind: str) -> str:
    """Why some of its days are not used, or ""."""
    free = free_days(db, kind)
    left = [d for d in wanted_days(db, kind) if d not in free]
    # read from the settings themselves, as if this kind were on: whether they narrow the carousels' days while both
    # kinds are off is post_schedule's own matter, and must never stand in the way of turning one on
    named = config.FACEBOOK_CAROUSEL_DAYS
    carousel = [d for d in left if d in config.CAROUSEL_DAYS and (named is None or d in named)]
    text = [d for d in left if kind == PHOTO and d not in carousel and on(db, TEXT)]
    out = []
    if carousel:
        out.append(f"{_days(carousel)}: not used, the carousel goes to Facebook then")
    if text:
        out.append(f"{_days(text)}: not used, a text post goes out then")
    return "\n".join(out)


def no_day(db: Any, kind: str) -> str:
    """Why switching this kind on would do nothing, or ""."""
    if free_days(db, kind):
        return ""
    if kind == TEXT and wanted_days(db, kind) and not taken_words(db, kind):
        return "Its time or its formats in the settings cannot be read."
    why = taken_words(db, kind) or "The settings name no day for it."
    if "carousel" in why:
        why += "\nIt needs a day on which the carousel goes to Instagram only. Ask for one to be set."
    return why


def choose(db: Any, kind: str, value: bool) -> bool:
    """Stores your choice and writes it to the activity log. False when it was already so."""
    if _chosen(db, kind) is value:
        return False
    db.set_setting(STATE + kind, "on" if value else "off")
    db.record_audit_event("", username="", action="setting",   # shown as "operator"
                          payload=f"Facebook {NAMES[kind].lower()}: {'on' if value else 'off'}")
    log.info("Facebook %s switched %s.", NAMES[kind].lower(), "on" if value else "off")
    return True


# ------------------------------------------------------------------ whether anything writes the drafts
PLANNED = STATE + "planned:"    # and the lane's kind: {"at", "why"} of its last planning pass (fb_text_post.note_pass)
ALIVE = timedelta(minutes=90)   # three passes missed (one every 30 minutes): nothing writes the drafts any more
NO_PLANNER = ("No drafts are being written now. They are written only while the bot runs with its daily schedule, and "
              "that has planned no post in the last hour and a half. Start the bot with its schedule, and the first "
              "drafts come within half an hour.")
_here = False                   # whether this process plans the drafts itself (the daemon: planner_starts)


def planner_starts() -> None:
    """Called where the planning jobs are registered: from then on this process writes the drafts."""
    global _here
    _here = True


def planner_stops(db: Any) -> None:
    """Called where the daemon stops in order (main: Ctrl+C, an exit): this process plans no more, and its passes'
    times are taken away, so a bot on the same database says at once that nothing writes drafts. A daemon that is
    killed leaves them, and ALIVE says it. Never stops a stop."""
    global _here
    _here = False
    for kind in KINDS:
        try:
            db.set_setting(PLANNED + _lane(kind).kind, "")
        except Exception as e:  # noqa: BLE001 - ALIVE says it in time
            log.debug("The planning pass's time was not taken away: %s", e)


def beat(db: Any, kind: str, now: datetime, why: str = "") -> None:
    """Keeps the time of this kind's planning pass, and `why` it looked at no day at all. Never stops a pass."""
    try:
        db.set_setting(PLANNED + _lane(kind).kind, json.dumps({"at": now.astimezone(UTC).isoformat(), "why": why}))
    except Exception as e:  # noqa: BLE001 - the pass goes on without its time
        log.debug("The planning pass's time was not kept: %s", e)


def last_pass(db: Any, kind: str) -> tuple[datetime | None, str]:
    """(when this kind's last planning pass ran, why it looked at no day or "")."""
    try:
        held = json.loads(db.get_setting(PLANNED + _lane(kind).kind) or "{}")
        return datetime.fromisoformat(held["at"]), str(held.get("why") or "")
    except (KeyError, TypeError, ValueError, AttributeError):
        return None, ""


def planner_runs(db: Any, now: datetime | None = None) -> bool:
    """Whether anything writes drafts for this bot: this process plans them, or a planning pass ran within ALIVE."""
    now = now or datetime.now(UTC)
    return _here or any(at is not None and now - at < ALIVE for at, _ in (last_pass(db, k) for k in KINDS))


# ------------------------------------------------------------------ the screen
def slot_buttons(db: Any) -> list[dict[str, str]]:
    """The two switches as 🗓 The week shows them, each with its state."""
    return [{"text": f"{ICONS[k]} {NAMES[k]}: {'on' if on(db, k) else 'off'}", "callback_data": f"v2.feed:{k}"}
            for k in KINDS]


def _when(db: Any, kind: str) -> str:
    from . import fb_text_post
    free = free_days(db, kind)
    if not free:
        return "no free day"
    if kind == TEXT:
        days, slot = fb_text_post.slot_days(db), _next_slot(db)
        said = ", ".join(f"{_DAYS[d]} “{fb_text_post.FORMATS[days[d]].name}”" for d in config.WEEKDAYS if d in days)
        return f"{said}\nThe next one: {post_schedule.fmt(slot)}" if slot and planner_runs(db) else said
    return f"{_days(free)}, at that day's other Reel time"


def _next_slot(db: Any = None) -> datetime | None:
    """The next text post slot, for its time: yours first, the audience's in brackets (post_schedule.fmt)."""
    from .fb_text_post import slots_between
    now = datetime.now(UTC)
    return next(iter(slots_between(now, now + timedelta(days=8), db)), None)


MEANS = {TEXT: "A short post in words from an episode's checked facts that no Reel or post has told yet, or a "
               "date in history.",
         PHOTO: "One real photo with one checked fact on it, and a caption."}


def _posts(db: Any, kind: str, status: str) -> list[dict[str, Any]]:
    return [p for p in db.list_scheduled_posts((status,)) if p["kind"] == _lane(kind).kind]


def off_words(db: Any, kind: str) -> str:
    """What becomes of the posts that exist when this kind is off."""
    lane, booked = _lane(kind), _posts(db, kind, "pending")
    drafts = len(_posts(db, kind, "draft"))
    sending, unsure = len(_posts(db, kind, "posting")), len(_posts(db, kind, "unknown"))
    out = ["No new one is written."]
    if sending:
        out.append(f"{'One is' if sending == 1 else f'{sending} are'} being sent now and cannot be stopped.")
    if booked:
        times = [t for t in (post_schedule._parse(p["due_at"]) for p in booked) if t]
        first = f" (next: {post_schedule.fmt(min(times))})" if times else ""
        n = len(booked)
        out.append(f"{n} approved {lane.noun}{'' if n == 1 else 's'} stay{'s' if n == 1 else ''} booked and will "
                   f"post{first}. To stop one, open it and tap ⏹ Cancel {lane.noun}.")
    elif not sending:
        out.append("None is approved, so none will post.")
    if unsure:
        out.append(f"{'One' if unsure == 1 else unsure} may be on the Page already: its upload never answered. Open it "
                   "on Posting and say whether it is there.")
    if drafts:
        out.append(f"{drafts} draft{'' if drafts == 1 else 's'} wait{'s' if drafts == 1 else ''} for your review and "
                   "post only if you approve.")
    return " ".join(out)


def screen(db: Any, kind: str = "", note: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    lines = ["📘 <b>Facebook posts</b>"]
    if note:
        lines += ["", note]
    rows = []
    for k in (kind,) if kind in KINDS else KINDS:
        is_on = on(db, k)
        lines += ["", f"{ICONS[k]} <b>{NAMES[k]}: {'on' if is_on else 'off'}</b>", MEANS[k], html.escape(_when(db, k))]
        if taken := taken_words(db, k):
            lines.append(html.escape(taken))
        if is_on:
            lines.append("Drafts come to you for review. Nothing posts without your approval.")
        rows.append([{"text": f"⏹ Turn {NAMES[k].lower()} off", "callback_data": f"v2.feedoff:{k}"} if is_on else
                     {"text": f"▶️ Turn {NAMES[k].lower()} on", "callback_data": f"v2.feedask:{k}"}])
    if any(on(db, k) for k in KINDS) and not planner_runs(db):
        lines += ["", f"⚠️ {NO_PLANNER}"]
    if kind != PHOTO:
        held = plan(db)
        said = PLAN_NAMES[held].lower() if held else "as in the settings"
        lines += ["", f"Text posts a week: <b>{said}</b>. Every day is one each weekday, with a photo card on Saturday "
                      "and Sunday while those are on."]
        rows.append([{"text": ("✅ " if held == p else "") + PLAN_NAMES[p], "callback_data": f"v2.feedplan:{p}"}
                     for p in PLANS])
    if kind in KINDS:
        other = PHOTO if kind == TEXT else TEXT
        rows.append([next(b for b in slot_buttons(db) if b["callback_data"] == f"v2.feed:{other}")])
    rows.append([{"text": "📝 Facebook week", "callback_data": "v2.week:"}])
    return "\n".join(lines), rows


def _starts(db: Any) -> str:
    from .control import is_paused
    when = "after you resume the bot, which is paused" if is_paused(db) else "within half an hour"
    return f"The drafts for the rest of this week are written {when}, and each Sunday those of the next week."


def answer(db: Any, command: str, args: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The screen, its question and its two switches (control.make_command_handler)."""
    kind = args.strip().lower()
    if command == "v2.feedplan":
        changed = choose_plan(db, kind)
        return screen(db, TEXT, "" if kind not in PLANS else (
            f"✅ {PLAN_NAMES[kind]}. It holds from the next drafts on; those already written stay." if changed else
            "Already so. Nothing changed."))
    if kind not in KINDS or command == "v2.feed":
        return screen(db, kind)
    name = NAMES[kind].lower()
    if command == "v2.feedoff":
        changed = choose(db, kind, False)
        said = off_words(db, kind)
        return screen(db, kind, f"⏹ {'Turned off.' if changed else 'Already off.'} {html.escape(said)}")
    if on(db, kind):
        return screen(db, kind, "Already on. Nothing changed.")
    why = no_day(db, kind)
    if why:
        return screen(db, kind, f"⚠️ Not turned on: it has no free day, so it would do nothing.\n{html.escape(why)}")
    if command == "v2.feedask":
        # where nothing writes drafts, the question says first what turning on means, then why none will come yet
        ends = f"{_starts(db)} You review each one. Nothing posts by itself." if planner_runs(db) else (
            f"Once drafts are written, you review each one. Nothing posts by itself.\n\n⚠️ {NO_PLANNER}")
        return (f"{ICONS[kind]} <b>Turn {name} on?</b>\n\n{html.escape(_when(db, kind))}\n\n{ends}",
                [[{"text": f"✅ Yes, turn {name} on", "callback_data": f"v2.feedon:{kind}"}],
                 [{"text": "✖ Not now", "callback_data": f"v2.feed:{kind}"}]])
    choose(db, kind, True)
    return screen(db, kind, "✅ Turned on." + (f" {_starts(db)}" if planner_runs(db) else ""))   # else the page says
