"""
src/feed_switch.py
==================
Facebook text posts and photo cards are switched on and off in the bot (operator, 2026-12-27), on 🗓 The week.

What you chose is stored in the database (STATE: {"text": true, "photo": false}, each only once chosen) and wins.
FB_TEXT_POSTS and FB_PHOTO_CARDS in .env are the starting value where nothing was chosen, so installing this changes
nothing. `on` is the one reader of all of it, asked at each use: a change holds at the next pass, with no restart
(tests/test_rc100_feed_switch.py fails on any other direct read).

Switching on asks once more and starts drafts for your review: nothing posts without your approval. Switching off holds
at once: no new draft is written; what you approved stays booked and is cancelled on its own card. A kind whose every
day is a Facebook carousel day (or, for the photo cards, a text post day) is not switched on: it says which days are
taken. The weekdays and formats stay in the settings (FB_TEXT_POST_DAYS, FB_PHOTO_CARD_DAYS).
"""
from __future__ import annotations

import html
import json
import logging
from typing import Any

from . import config, post_schedule

log = logging.getLogger(__name__)

STATE = "facebook_feed"
TEXT, PHOTO = "text", "photo"
KINDS = (TEXT, PHOTO)
NAMES = {TEXT: "Text posts", PHOTO: "Photo cards"}
ICONS = {TEXT: "📝", PHOTO: "🏞"}
_DAYS = dict(zip(config.WEEKDAYS, ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"), strict=True))


def _stored(db: Any) -> dict[str, Any]:
    try:
        value = json.loads(db.get_setting(STATE) or "{}") if db is not None else {}
    except ValueError:
        log.warning("The Facebook posts' switches cannot be read; the settings' starting values hold.")
        value = {}
    return value if isinstance(value, dict) else {}


def on(db: Any, kind: str) -> bool:
    """Whether this kind is on: your choice, else the setting's starting value (`db` None: the starting value)."""
    chosen = _stored(db).get(kind)
    if isinstance(chosen, bool):
        return chosen
    return bool(config.FB_TEXT_POSTS if kind == TEXT else config.FB_PHOTO_CARDS)


def _lane(kind: str) -> Any:
    from .fb_text_post import PHOTO_LANE, TEXT_LANE
    return TEXT_LANE if kind == TEXT else PHOTO_LANE


def free_days(db: Any, kind: str) -> list[str]:
    """The weekdays ("mon") this kind really posts on."""
    from . import fb_photo_card, fb_text_post
    return list(fb_text_post.slot_days() if kind == TEXT else fb_photo_card.slot_days(db))


def _days(names: list[str]) -> str:
    said = [_DAYS[d] for d in config.WEEKDAYS if d in names]
    return " and ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)


def wanted_days(kind: str) -> list[str]:
    raw = config.FB_TEXT_POST_DAYS if kind == TEXT else config.FB_PHOTO_CARD_DAYS
    return list(dict.fromkeys(d for item in raw if (d := item.strip()[:3]) in _DAYS))


def taken_words(db: Any, kind: str) -> str:
    """Why some of its days are not used, or ""."""
    free = free_days(db, kind)
    left = [d for d in wanted_days(kind) if d not in free]
    carousel = [d for d in left if "facebook" in post_schedule.carousel_platforms(d)]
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
    if kind == TEXT and wanted_days(kind) and not taken_words(db, kind):
        return "Its time or its formats in the settings cannot be read (FB_TEXT_POST_TIME, FB_TEXT_POST_DAYS)."
    why = taken_words(db, kind) or "The settings name no day for it."
    if "carousel" in why:
        why += ("\nFACEBOOK_CAROUSEL_DAYS says on which days carousels go to Facebook; the other carousel days go to "
                "Instagram only and are free for this.")
    return why


def choose(db: Any, kind: str, value: bool, by: str = "operator") -> bool:
    """Stores your choice and writes it to the activity log. False when it was already so."""
    state = _stored(db)
    if on(db, kind) == value and state.get(kind) is value:
        return False
    db.set_setting(STATE, json.dumps({**state, kind: value}))
    db.record_audit_event(by, action="setting", payload=f"Facebook {NAMES[kind].lower()}: {'on' if value else 'off'}")
    log.info("Facebook %s switched %s.", NAMES[kind].lower(), "on" if value else "off")
    return True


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
        days = fb_text_post.slot_days()
        said = ", ".join(f"{_DAYS[d]} “{fb_text_post.FORMATS[days[d]].name}”" for d in config.WEEKDAYS if d in days)
        return f"{said}\nAt {config.FB_TEXT_POST_TIME} (US Eastern)" if config.POST_TIMEZONE == "America/New_York" \
            else f"{said}\nAt {config.FB_TEXT_POST_TIME} (the audience's time)"
    return f"{_days(free)}, at that day's other Reel time"


MEANS = {TEXT: "A short post in words from an episode's checked facts that no Reel or post has told yet.",
         PHOTO: "One real photo with one checked fact on it, and a caption."}


def _approved(db: Any, kind: str) -> list[dict[str, Any]]:
    return [p for p in db.list_scheduled_posts(("pending",)) if p["kind"] == _lane(kind).kind]


def _drafts(db: Any, kind: str) -> int:
    return sum(p["kind"] == _lane(kind).kind for p in db.list_scheduled_posts(("draft",)))


def off_words(db: Any, kind: str) -> str:
    """What becomes of the posts that exist when this kind is off."""
    lane, booked, drafts = _lane(kind), _approved(db, kind), _drafts(db, kind)
    out = ["No new one is written."]
    if booked:
        times = [t for t in (post_schedule._parse(p["due_at"]) for p in booked) if t]
        first = f" (next: {post_schedule.fmt(min(times))})" if times else ""
        n = len(booked)
        out.append(f"{n} approved {lane.noun}{'' if n == 1 else 's'} stay{'s' if n == 1 else ''} booked and will "
                   f"post{first}. To stop one, open it and tap ⏹ Cancel {lane.noun}.")
    else:
        out.append("None is approved, so none will post.")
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
    if kind in KINDS:
        other = PHOTO if kind == TEXT else TEXT
        rows.append([next(b for b in slot_buttons(db) if b["callback_data"] == f"v2.feed:{other}")])
    return "\n".join(lines), rows


def answer(db: Any, command: str, args: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The screen, its question and its two switches (control.make_command_handler)."""
    kind = args.strip().lower()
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
        return (f"{ICONS[kind]} <b>Turn {name} on?</b>\n\n{html.escape(_when(db, kind))}\n\n"
                "The bot starts writing drafts within half an hour and sends them to you for review. "
                "Nothing posts by itself.",
                [[{"text": f"✅ Yes, turn {name} on", "callback_data": f"v2.feedon:{kind}"}],
                 [{"text": "✖ Not now", "callback_data": f"v2.feed:{kind}"}]])
    choose(db, kind, True)
    return screen(db, kind, "✅ Turned on. The first drafts come within half an hour, when a post's day is near.")
