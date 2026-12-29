"""🗓 Posting (rc93): what needs you, what goes out next, what follows, and what went out lately, a number for each
episode. The pages after the first hold what is over. Only the display: when something is posted is decided elsewhere
(main, posting_view.carousel_outlook), and every act on a post stands on its episode's page."""

from __future__ import annotations

import html
from datetime import UTC, datetime, timedelta
from typing import Any

from . import home_page, post_schedule
from .control import POST_NAME, _episode_bookings, is_paused, next_free_reel, pager, runs_are_dry
from .posting_view import (
    PLATFORM_WORDS,
    acts_offered,
    carousel_outlook,
    carousel_reach,
    load_line,
    never_posts,
    no_slot_told,
    post_error,
    reel_failed_platforms,
    reel_unsure,
    reel_targets,
    short_state,
    _skipped,
    spacing_wait,
    status_words,
)
from .local_time import zone_label
from .telegram_ui import label

LATER = 14  # posts listed after the next one
LATELY = 3  # what went out lately, on the first page
PAGE = 8  # episodes a page of what is over
FRESH = timedelta(days=7)  # a post that did not go out needs you this long; after it, it is history


def _name(db, run_id: str, room: int = 26) -> str:
    return db.run_name_within(run_id, room)


def _kind(p: dict[str, Any]) -> str:
    return str(POST_NAME.get(p["kind"]) or p["kind"])


def _fresh(p: dict[str, Any]) -> bool:
    at = post_schedule._parse(p.get("updated_at"))
    return at is not None and datetime.now(UTC) - at < FRESH


NO_WAY_ON = ("fb_text", "fb_photo", "tiktok")   # one that did not post is not sent again: history, nothing to do


def _settled(db, p: dict[str, Any]) -> bool:
    """rc103: whether a post that did not go out asks nothing of you: nothing can be done about it and its message is
    gone, or you dismissed that. While the message is open Home and the pinned card count it, so it stands here too. One
    held by its checks never goes out without you, so it stays."""
    from .notifications import dismissed, has_open
    key = f"post-failed:{p['id']}"
    return p["status"] == "failed" and (
        dismissed(db, key) or (_no_way_on(db, p) and not has_open(db, key))
        or (p["kind"] == "reel" and dismissed(db, f"fail:{p['run_id']}")))


def _no_way_on(db, p: dict[str, Any]) -> bool:
    return p["kind"] in NO_WAY_ON or never_posts(db, p)


def _said(db, run_id: str, posts: list[dict[str, Any]]) -> list[str]:
    """The open messages about this episode's posts that Home counts, a line each: what `trouble` finds no words for
    itself, so that no counted post is missing here. Lately said what of the episode is out ("Reel; its carousel did not
    go out"); the episode stands here instead, so its line says that too."""
    from . import message_table
    from . import notifications as notes

    out = " and ".join(dict.fromkeys(_kind(p) for p in posts if p["status"] == "published"))
    out = f"\nOut: {html.escape(out)}" if out else ""
    rows = []
    for item in notes.open_items(db):
        kind = message_table.find(item["dedupe_key"])
        if item["section"] == notes.NEEDS and item.get("run_id") == run_id and kind and (
                kind.page == "Posting" and kind.rule in (5, 6, 7)):
            rows.append(f"{html.escape(item.get('emoji') or '❗')} {html.escape(item['title'])}\n"
                        f"Its message is on the pinned card{out}")
    return rows


def trouble(db, run_id: str, posts: list[dict[str, Any]], outlook: dict[str, Any]) -> list[str]:
    """What of this episode needs you, a line each (HTML): it may be out, it did not go out, or it has no free time."""
    from .notice_conditions import replaced
    from .slide_fix import is_held, standing
    out = []
    if not _is_over(posts) and (why := _skipped(db, run_id)):
        out.append(f"⚠️ It is booked, but {html.escape(why)}")
    run = db.get_run(run_id) or {}
    for p in posts:
        if replaced(db, p) or _settled(db, p):
            continue
        what = _kind(p)
        partly = (p.get("detail") or {}).get("failed")
        if (
            p["kind"] == "reel"
            and p["status"] in ("unknown", "failed")
            and run.get("status") == "published"
            and not (reel_failed_platforms(db, run_id)[0] or reel_unsure(db, run_id))
        ):
            continue  # a retry took it out since
        if partly and p["status"] in ("unknown", "failed") and _fresh(p):
            out.append(f"❌ {what}: {html.escape(_short(post_error(p.get('detail') or {})))}")
        elif p["status"] == "unknown" and p["kind"] != "story":
            out.append(f"❓ {what}: did it go out?")
        elif p["status"] == "blocked":
            out.append(f"⛔ {what}: held by its checks")
        elif is_held(p):   # rc102
            out.append(f"❓ {what}: {standing(db, p)}")
        elif p["status"] == "failed" and _fresh(p):
            why = post_error(p.get("detail") or {})
            out.append(f"❌ {what}: did not go out" + (f"\n{html.escape(_short(why))}" if why else "")
                       + ("\nNothing can be done: dismiss it on the pinned card" if _no_way_on(db, p) else ""))
        elif p["status"] == "waiting" and (wait := spacing_wait(db, p, outlook=outlook)):
            if no_slot_told(wait) and acts_offered(wait) and not wait["unconfirmed"]:
                out.append(f"❓ {what}: no free time before {html.escape(home_page.moment(wait['deadline']))}")
    reel = next((p for p in posts if p["kind"] == "reel"), None)
    recent = _fresh(reel) or reel["status"] != "published" if reel else _fresh(run)
    short = short_state(db, run_id, reel) if recent else None
    if short and short[0] in ("❌", "❓", "⚠️"):
        out.append(f"{short[0]} YouTube Short: {html.escape(_short(short[1]))}")
    return out or _said(db, run_id, posts)


def _short(text: str) -> str:
    from .notifications import clip

    return clip(text, 90)


def _what(db: Any, p: dict[str, Any], slot: datetime | None, short: bool) -> str:
    """The post and where it goes: "Reel and Short on Facebook, Instagram, YouTube"."""
    name = _kind(p)
    if p["kind"] == "reel":
        targets = [PLATFORM_WORDS.get(t, t) for t in reel_targets()] + (["YouTube"] if short else [])
        name = "Reel and Short" if short else "Reel"
        return name + (" on " + ", ".join(targets) if targets else "")
    if p["kind"] == "carousel":
        only = carousel_reach(db, p, slot)
        return f"{name} on " + ("Instagram" if only else "Instagram, Facebook")
    return name


def upcoming(db, episodes, outlook) -> list[tuple[datetime | None, str, dict[str, Any]]]:
    """(its time, its run, its booking) of all that is still to go out, the soonest first; one going out now leads, one
    with no time yet comes last."""
    rows = []
    for run_id, posts in episodes:
        if _skipped(db, run_id):
            continue  # it stands under Needs you: it does not go out
        for p in posts:
            if p["status"] not in ("pending", "waiting", "posting"):
                continue
            try:
                at = (
                    outlook["plan"].get(p["id"])
                    if p["status"] == "waiting"
                    else post_schedule.booking_time(p.get("due_at"))
                )
            except ValueError:
                at = None
            rows.append((at, run_id, p))
    return sorted(
        rows,
        key=lambda r: (r[2]["status"] != "posting", r[0] is None, r[0] or datetime.max.replace(tzinfo=UTC), r[2]["id"]),
    )


def _brief(db, at: datetime | None, p: dict[str, Any], outlook: dict[str, Any]) -> str:
    from .local_time import local

    if p["status"] == "posting":
        return "now"
    if at:
        return f"{local(at):%a %d %b %H:%M}"
    if p["status"] != "waiting":
        return "time unreadable"
    wait = spacing_wait(db, p, outlook=outlook)
    return "no free time yet" if wait and no_slot_told(wait) else "after its Reel"


def _line(db, at: datetime | None, run_id: str, p: dict[str, Any], outlook: dict[str, Any]) -> str:
    """One post that is still to go out: when, whose and what."""
    only = " · Instagram only" if p["kind"] == "carousel" and carousel_reach(db, p, at) else ""
    return f"{_brief(db, at, p, outlook)} · {html.escape(_name(db, run_id, 20))} · {_kind(p)}{only}"


def _next_out(db, at, run_id, p) -> list[str]:
    who = html.escape(_name(db, run_id, 34))
    run_posts = db.list_scheduled_posts(("pending", "posting"), run_id=run_id)
    reel = next((x for x in run_posts if x["kind"] == "reel"), None)
    short = p["kind"] == "reel" and bool((state := short_state(db, run_id, reel)) and state[0] not in ("•", "❌", "🧪"))
    if p["status"] == "posting":
        when = "<b>Going out now</b>"
    elif at:
        when = f"<b>{html.escape(home_page.moment(at))}</b>"
        if at < datetime.now(UTC) - timedelta(minutes=10):
            when += "\n⚠️ Its time has passed and it has not gone out yet"
    else:
        when = "<b>No time yet</b>: " + (
            "a carousel follows its Reel" if p["status"] == "waiting" else "its time cannot be read"
        )
    return [when, who, _what(db, p, at, short)]


def _is_over(posts) -> bool:
    return not any(p["status"] in ("pending", "waiting", "posting") for p in posts)


def _last(posts: list[dict[str, Any]]) -> datetime:
    """When the last of these went out, else when one last changed."""
    out = [p for p in posts if p["status"] == "published"] or posts
    times = (post_schedule._parse((p.get("detail") or {}).get("posted_at") or p.get("updated_at")) for p in out)
    return max((t for t in times if t), default=datetime.min.replace(tzinfo=UTC))


def _went(db, run_id: str, posts: list[dict[str, Any]]) -> str:
    """An episode that is over, in a line: its mark, its name, and what became of its posts."""
    from .local_time import show

    out = [p for p in posts if p["status"] == "published"]
    if out:
        last = max(str((p.get("detail") or {}).get("posted_at") or p.get("updated_at") or "") for p in out)
        kinds = " and ".join(dict.fromkeys(_kind(p) for p in out))
        lost = " and ".join(dict.fromkeys(_kind(p) for p in posts if p["status"] in ("expired", "failed")))
        lost = f"; its {lost.lower()} did not go out" if lost else ""  # its page says why
        return f"✅ {show(last, '%a %d %b')} · {html.escape(_name(db, run_id))} · {kinds}{lost}"
    p = posts[0]
    mark = {"cancelled": "⏹", "expired": "⌛", "failed": "❌"}.get(p["status"], "•")
    return f"{mark} {html.escape(_name(db, run_id))} · {html.escape(_short(status_words(db, p)))}"


def ordered(db) -> tuple[list, list, list, dict[str, Any]]:
    """(the episodes with something that needs you, all that is still to go out, the episodes that are over, the
    carousel plan)."""
    episodes, outlook = _episode_bookings(db), carousel_outlook(db)
    needs = [(run_id, posts, said) for run_id, posts in episodes if (said := trouble(db, run_id, posts, outlook))]
    asked = {run_id for run_id, _, _ in needs}
    over = sorted(((r, posts) for r, posts in episodes if _is_over(posts) and r not in asked),
                  key=lambda e: (_last(e[1]), max(p["id"] for p in e[1])), reverse=True)   # rc103: the last out first
    return needs, upcoming(db, episodes, outlook), over, outlook


def runs_shown(db) -> list[str]:
    """Every episode once, in the order Posting shows them: /posts 3 opens the third."""
    return _shown(*ordered(db)[:3])


def _shown(needs, ahead, over) -> list[str]:
    return list(dict.fromkeys([r for r, _, _ in needs] + [r for _, r, _ in ahead] + [r for r, _ in over]))


def pages(db) -> int:
    over = len(ordered(db)[2])
    return 1 + (-(-over // PAGE) if over > LATELY else 0)


def _open(db, run_id: str, text: str) -> dict[str, str]:
    return {"text": label(text), "callback_data": f"cpost:{db.run_key(run_id)}"}


def _numbers(db, runs: list[str], number: dict[str, int]) -> list[list[dict[str, str]]]:
    row = [_open(db, r, str(number[r])) for r in sorted(runs, key=lambda r: number[r])]
    return [row[k : k + 5] for k in range(0, len(row), 5)]


def _week_of(at: datetime | None) -> int | None:
    """Which page of The week has this post (slots_screen: four of seven days each), or None."""
    from .local_time import local
    n = (local(at).date() - local(datetime.now(UTC)).date()).days // 7 if at else -1
    return n if 0 <= n <= 3 else None


def panel(db, page: int = 0) -> tuple[str, list[list[dict[str, str]]]]:
    """Each episode has one number, the same in every list and in /posts 3; one that needs you has its own button."""
    needs, ahead, over, outlook = ordered(db)
    number = {r: n for n, r in enumerate(_shown(needs, ahead, over), 1)}
    last = 1 + (-(-len(over) // PAGE) if len(over) > LATELY else 0)  # Lately shows them all: no page for them
    page = max(0, min(page, last - 1))
    if page:
        shown = over[(page - 1) * PAGE : page * PAGE]
        lines = [
            f"🗓 <b>Posting</b> · earlier, page {page} of {last - 1}",
            "",
            *(f"{number[r]}. {_went(db, r, posts)}" for r, posts in shown),
        ]
        return "\n".join(lines), _numbers(db, [r for r, _ in shown], number) + pager("cposts:", page, last)
    dry, episodes = runs_are_dry(db), len({r for _, r, _ in ahead})
    lines = [
        "🗓 <b>Posting</b>",
        f"{episodes} episode{'' if episodes == 1 else 's'} still to go out"
        if ahead
        else "Nothing is booked yet"
        if home_page.named(db)
        else "Nothing is booked",
    ]
    if is_paused(db):
        lines.append("⏸ <b>Paused</b>: nothing goes out until you resume")
    buttons = [[{"text": "▶️ Resume", "callback_data": "cresume:", "style": "primary"}]] if is_paused(db) else []
    if needs:
        lines += ["", "<b>Needs you</b>"]
        for run_id, _, said in needs:
            lines += [f"{number[run_id]}. <b>{html.escape(_name(db, run_id, 34))}</b>", *said]
            buttons.append([_open(db, run_id, f"❗ {_name(db, run_id, 24)}")])
    if soon := home_page.named(db):
        lines += ["", "<b>Booked after the Undo time</b>"]
        lines += [f"{html.escape(home_page.moment(at))}\n{html.escape(_name(db, run_id, 34))}" for at, run_id in soon]
    if ahead:
        when, who, what = _next_out(db, *ahead[0])
        lines += ["", "<b>Next out</b>", when, f"{number[ahead[0][1]]}. {who}", what]
    elif dry:
        lines += ["", "This bot's runs are tests: nothing reaches Instagram, Facebook or YouTube by itself."]
    elif at := next_free_reel(db):
        lines += [
            "",
            f"Next free time\n<b>{html.escape(home_page.moment(at))}</b>\nApprove a video and it gets it.",
        ]
    week = None
    if rest := ahead[1:]:
        lines += ["", f"<b>After that</b> ({zone_label()})"]
        lines += [f"{number[r]}. {_line(db, at, r, p, outlook)}" for at, r, p in rest[:LATER]]
        if len(rest) > LATER:
            week = _week_of(rest[LATER][0])
            lines.append(f"and {len(rest) - LATER} more" + (": The week" if week is not None else ", later"))
    notes = [x for x in (load_line(outlook), "" if dry or not ahead else home_page._reels(db)) if x]
    lines += ["", *notes] if notes else []
    if over:
        lines += ["", "<b>Lately</b>", *(f"{number[r]}. {_went(db, r, posts)}" for r, posts in over[:LATELY])]
    asked = {r for r, _, _ in needs}
    listed = [r for _, r, _ in ahead[: LATER + 1]] + [r for r, _ in over[:LATELY]]
    buttons += _numbers(db, [r for r in dict.fromkeys(listed) if r not in asked], number)
    foot = [{"text": "🗓 The week", "callback_data": f"cslots:{week or ''}"}]   # that of the first one not listed
    if len(over) > LATELY:
        foot.append({"text": "📚 Earlier", "callback_data": "cposts:1"})
    return "\n".join(lines), buttons + [foot]
