"""🏛️ Home (rc93): what needs you, today's video, the next post and the queue, a line or two each, and the next useful
button on top. Everything else has its page: the figures and the version stand under Status.

One number says how many things need you (notifications.need_you), here and on the pinned card. Nothing in the text
changes by the minute, so the renderer can compare it and draw it again when a fact has changed
(TelegramApprovalBot.draw_reviews_dashboard)."""

from __future__ import annotations

import html
import logging
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from . import config, notifications, progress_page, queue_page, today

log = logging.getLogger(__name__)
HEADING = "🏛️ <b>Relic &amp; Riddle</b>"  # the first line of Home (a note may stand above it)
LATE = timedelta(minutes=10)  # a post this long past its time is said as late
REEL_DAYS = 3  # the days from tomorrow on that should have their Reel


def moment(when: datetime) -> str:
    """A post's time as the screens say it: "Sun 27 Dec 11:00 ABT (13:00 EST)", the audience's in brackets."""
    from .post_schedule import fmt

    return fmt(when).replace(" audience)", ")")


def next_out(db, outlook: dict[str, Any] | None = None) -> tuple[datetime | None, dict[str, Any]] | None:
    """(its time, its booking) of the post that goes out next: one going out now, else the soonest booked or planned."""
    from .post_schedule import booking_time
    from .posting_view import carousel_outlook, _skipped

    posts = [p for p in db.list_scheduled_posts(("pending", "waiting", "posting")) if not _skipped(db, p["run_id"])]
    if now := next((p for p in posts if p["status"] == "posting"), None):
        return None, now
    plan = (outlook or carousel_outlook(db))["plan"] if any(p["status"] == "waiting" for p in posts) else {}
    times = []
    for p in posts:
        try:
            at = plan.get(p["id"]) if p["status"] == "waiting" else booking_time(p.get("due_at"))
        except ValueError:  # Posting names it
            at = None
        if at:
            times.append((at, p["id"], p))
    return min(times)[::2] if times else None


def named(db) -> list[tuple[datetime, str]]:
    """(time, run) of each slot an approval has just named: its booking follows when the Undo time is over."""
    from .post_schedule import booking_time
    from .publishable import promised

    return sorted((at, p["run_id"]) for p in promised(db) if (at := booking_time(p["due_at"])))


def days_without_reel(db, now: datetime | None = None) -> tuple[list[datetime], bool]:
    """(the slot of each of the next REEL_DAYS days, from tomorrow on, that no Reel is booked for; whether no Reel is
    booked at all, a late one included). A day is yours, as the pages show it."""
    from . import post_schedule
    from .posting_view import _skipped
    from .publishable import promised

    from .local_time import local

    now = now or datetime.now(UTC)
    booked = [p for p in db.list_scheduled_posts(("pending", "posting")) if not _skipped(db, p["run_id"])]
    held = set()
    for p in booked + promised(db):
        try:
            at = post_schedule.booking_time(p.get("due_at")) if p["kind"] == "reel" else None
        except ValueError:  # Posting names it
            at = None
        if at:
            held.add(local(at).date())
    today_ = local(now).date()
    # each day's Reel time, by the day you read on your own clock
    first = now.astimezone(post_schedule.tz()).date() - timedelta(days=1)
    slots = {
        local(at).date(): at for n in range(REEL_DAYS + 4) if (at := post_schedule.reel_time(first + timedelta(days=n)))
    }
    days = [today_ + timedelta(days=n) for n in range(1, REEL_DAYS + 1)]
    return [slots[d] for d in days if d in slots and d not in held], not held


def _reels(db) -> str:
    """The warning about the coming days, "" while each has its Reel."""
    from .local_time import local

    free, none = days_without_reel(db)
    if none:
        return "⚠️ <b>No Reel is booked</b>"
    names = [f"{local(at):%a}" for at in free]
    if not names:
        return ""
    return "⚠️ No Reel yet for " + (", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else names[0])


def clock(when: datetime) -> str:
    """A post's time on Home, yours alone: "Sun 27 Dec 11:00 ABT". Posting gives the audience's too."""
    from .local_time import show

    return show(when, "%a %d %b %H:%M %Z")


def posts(db) -> list[str]:
    """The next post, by name and time, and the days ahead that have no Reel."""
    from .control import runs_are_dry

    try:
        found, soon, dry = next_out(db), named(db)[:1], runs_are_dry(db)
        if not found and not soon and dry:
            return ["🗓 Nothing is posted from here: runs are tests"]
        lines = []
        if soon and not (found and (found[0] is None or found[0] <= soon[0][0])):
            who = html.escape(db.run_name_within(soon[0][1], 24))
            lines.append(f"🗓 Next post: <b>{who}</b>\n{html.escape(clock(soon[0][0]))}, booked after its Undo time")
        elif found:
            at, post = found
            who = html.escape(db.run_name_within(post["run_id"], 24))
            if at is None:
                lines.append(f"📤 <b>{who}</b> is going out now")
            elif at < datetime.now(UTC) - LATE:
                lines.append(f"⚠️ <b>{who}</b> has not gone out yet\nIt was due {html.escape(clock(at))}")
            else:
                lines.append(f"🗓 Next post: <b>{who}</b>\n{html.escape(clock(at))}")
        if not dry and (gap := _reels(db)):
            lines.append(gap)
        if held := held_unsaid(db):
            lines.append(f"⛔ {held} held post{'' if held == 1 else 's'}: see Posting")
        return lines
    except (sqlite3.Error, ValueError, KeyError, TypeError) as e:  # an unreadable booking never costs the page
        log.warning("Home could not read the bookings: %s", e)
        return ["🗓 The bookings could not be read: open Posting"]


def held_unsaid(db) -> int:
    """rc103: the posts held by their checks whose message left the pinned card (you dismissed it): they never go out
    without you, so Home does not say that nothing needs you."""
    from .notice_conditions import replaced

    return sum(
        not notifications.has_open(db, f"post-held:{p['id']}") and not replaced(db, p)
        for p in db.list_scheduled_posts(("blocked",))
    )


def making(db, active: dict[str, Any] | None) -> str:
    """What is being made, or that nothing is."""
    said = ""
    if active:
        who = html.escape(db.run_name_within(active["run_id"], 28))
        said = (
            f"⏳ Making <b>{who}</b> · {progress_page.place(active.get('step', 1), active.get('total_steps', 5))}"
            if active.get("worker_state") == "running"
            else f"⚠️ <b>{who}</b> was being made, but nobody answers for it now"
        )
    return said or "Nothing is being made"


def needs(db, looks: int = 0, pages: int = 0) -> str:
    """The one number, and what is behind it. `looks`: the sets that wait for your look, `pages`: the
    topics whose subject page you confirm; they are not urgent, but
    "Nothing needs you" does not stand above them."""
    total, reviews = notifications.need_you(db)
    said = f"{reviews} review{'' if reviews == 1 else 's'}"
    if not total:
        fine = notifications.checks(db) == "ok" and not today.not_in_order(db) and not held_unsaid(db)
        if fine and looks:
            return f"✅ Nothing urgent. {looks} set{' waits' if looks == 1 else 's wait'} for your look"
        if fine and pages:
            return f"✅ Nothing urgent. {pages} topic{' waits' if pages == 1 else 's wait'} for a Wikipedia page"
        return "✅ Nothing needs you" if fine else ""
    if reviews == total:
        return f"🎬 <b>{said} need{'s' if total == 1 else ''} you</b>"
    rest = total - reviews
    return f"🔔 <b>{total} need{'s' if total == 1 else ''} you</b>: " + (
        f"{said}, and {rest} more on the pinned card" if reviews else "see the pinned card"
    )


def next_video(db, assets_dir) -> str:
    """What the next run really makes: not a topic that waits for pictures, whatever its place (control.next_made)."""
    from .control import next_made

    found, before = next_made(db, assets_dir)
    if not found:
        return ""
    line = f"🎬 Next video: <b>{html.escape(queue_page.name(found, 34))}</b>"
    return line + (f", unless pictures for {html.escape(queue_page.name(before))} are found first" if before else "")


def _today(db, active, paused: bool) -> tuple[str, bool]:
    """(today's video in a line, whether something is wrong with it); "" where another line says it already."""
    try:
        said = today.video(db)
    except (sqlite3.Error, AttributeError, KeyError, TypeError, ValueError):
        return "", False
    waits = config.TELEGRAM_CLEAN_CHAT and "waits for you" in said.line and notifications.reviews_to_decide(db)
    if (paused and not said.ok) or (active and (said.icon == "⏳" or "waits for the run" in said.line)) or waits:
        return "", False
    return f"{said.icon} {said.line}", not said.ok


def home(db, assets_dir) -> tuple[str, list[list[dict[str, str]]]]:
    from . import provider_status, storage
    from .bot_identity import tag
    from .control import (
        agent_line,
        batch_waits,
        count_wait,
        intakes,
        is_paused,
        making_paused,
        offer_button,
        render_offer,
        rerenderable,
        resume_button,
        run_mode_label,
        version_wait,
    )
    from .db import QueueEmpty

    paused = making_paused(db)
    all_paused = is_paused(db)
    active = db.get_active_progress() if hasattr(db, "get_active_progress") else None
    topics = db.list_all_topics()
    queued = [t for t in topics if t.get("status") == "queued"]
    states = intakes(db, queued, wait=count_wait(), assets_dir=assets_dir)  # None: still being counted (QF-115)
    known = bool(tag(config.TELEGRAM_BOT_TOKEN))  # else no first line says which bot this is
    mode = "" if known else run_mode_label(db)
    head = HEADING + ("" if known else " · IDENTITY UNVERIFIED" + (f" · <b>{mode}</b>" if mode else ""))
    clean = config.TELEGRAM_CLEAN_CHAT
    holds = db.topic_holds()
    waiting = queue_page.waits(db, queued, states, holds, assets_dir)
    looks, pages = (sum(w == kind for w in waiting.values()) for kind in queue_page.YOURS)
    # first what needs you and what goes out, then what is made and what comes after it
    if all_paused:
        stop = "⏸ <b>Paused.</b> " + (
            "The video being made can finish. Nothing is posted" if active else "Nothing new is made or posted")
    else:
        stop = "⏸ <b>Making paused.</b> Scheduled posts stay on. " + (
            "The current video can finish." if active else "You can still use /render.")
    stopped = "\n".join(x for x in (stop, batch_waits(db)) if x) if paused else ""
    said, wrong = _today(db, active, paused)
    reviews, review_said = _review_button(db)
    blocks = [
        "\n".join(
            x for x in (head, stopped, needs(db, looks, pages) if clean else "",
                        html.escape(review_said, quote=False), said if wrong else "")
            if x)
    ]
    if not clean:
        blocks += earlier_chat_needs(db, queued, states, active)
    blocks.append("\n".join(posts(db)))
    made = making(db, active) if active else ""
    blocks.append("\n".join(x for x in (made, "" if wrong else said, agent_line(db)) if x))
    blocks.append(queue_page.summary(db, queued, states, holds, assets_dir)[0])  # the night stands on Queue
    if not paused and (line := next_video(db, assets_dir)):
        blocks[-1] += f"\n{line}"
    if low := storage.warning(db):
        blocks.append(low)
    if motion := provider_status.motion_line():
        blocks.append(motion)

    top: list[list[dict[str, str]]] = []
    if paused:
        top.append([resume_button(db)])
    if reviews:
        top.append([reviews])
    if not clean:
        top += earlier_chat_buttons(db, active)
    make: dict[str, str] | None = None
    late = rerenderable(db) if not active else None
    late = None if late and version_wait(db, late["run_id"]) else late
    look = queue_page.look_button(queued, waiting)
    if paused and not active:
        pass  # Resume is the one way on
    elif active:
        top.append([{"text": "⏳ Show the progress", "callback_data": "cprog:"}])
    else:
        try:
            db.ranked_topics()
            offer, _ = render_offer(db, assets_dir)
        except (QueueEmpty, IndexError):
            offer = None
        serial = next((n for n, t in enumerate(topics, 1) if offer and t["id"] == offer["id"]), None)
        if offer and not (
            late and late.get("topic_id") == offer["id"]
        ):  # that one's own message offers it (2026-10-25)
            make = offer_button(offer, serial, queue_page.verb(states, offer))
        elif not offer and states is not None and queued and not look:
            top.append([{"text": "🖼 Pictures for the next run", "callback_data": "cimages:"}])
        elif not queued:
            top.append([{"text": "💡 Ideas", "callback_data": "cideas:"}])
    if look:
        top.append([look])
    if make and not top:
        make["style"] = "primary"
    if top:
        top[0] = [{**b, "style": "primary"} if n == 0 else b for n, b in enumerate(top[0])]
    grid = [("🖼 Pictures", "cimages:"), ("📋 Queue", "qrefresh:"), ("🗓 Posting", "cposts:"), ("📊 Status", "cstat:")]
    last = [{"text": "❓ Help", "callback_data": "chelp:Everyday"}]
    if not all_paused:  # while making is paused, the operator can still stop posting
        last.insert(0, {"text": "⏸ Pause", "callback_data": "cpause:"})
    rows = [[{"text": t, "callback_data": c} for t, c in grid[k : k + 2]] for k in (0, 2)]
    # Make stands under the pages' buttons, never where Resume or a review's button was: the second half of a double
    # tap on those started a run
    return "\n\n".join(b for b in blocks if b), top + rows + ([[make]] if make else []) + [last]


def _review_button(db) -> tuple[dict[str, str] | None, str]:
    """(the button, one line about it). It opens the newest review that is yours to decide on (as Home counts them and
    the pinned card opens them), the one it was drawn for, in one tap, and names it (review_order.open_button). rc103:
    it opened one that cannot be approved, beside "1 review needs you". The line (rc104): which newer review it passed
    over, or the step of yours that comes before the approval of the one it opens."""
    from . import review_order, review_state

    states, everyone = review_state.states(db), review_order.reviews(db)
    first = next((w for w in everyone if w.run_id in states and states[w.run_id].yours), None)
    if not first:
        return None, ""
    from .review_evidence import made_before_release   # such a card is renewed by itself: no step of yours
    step = "" if made_before_release(db, first.run_id) else states[first.run_id].words
    return review_order.open_button(db, first.run_id, everyone), review_order.passed_over(
        db, first.run_id, everyone, states
    ) or (f"{first.number} · {db.run_name_within(first.run_id, 24)} cannot be approved yet: {step}" if step else "")


# --------------------------------------------------------------- without a pinned card (TELEGRAM_CLEAN_CHAT off)
def _stopped_run(db, run: dict[str, Any], what: str) -> str:
    from .control import short_reason
    from .hold_advice import FAILED, for_surface

    reason = short_reason(for_surface(run.get("error") or "", FAILED), limit=1200)
    return f"{what}\n  • {html.escape(db.run_label(run['run_id']))}\n  {html.escape(run['run_id'])}" + (
        f"\n<blockquote expandable>{html.escape(reason)}</blockquote>" if reason else ""
    )


def earlier_chat_needs(db, queued, states, active) -> list[str]:
    """What needs you, on Home itself: that chat has no pinned card to say it."""
    from . import accounts, improve, provider_status
    from .control import (
        STOPPED,
        _digest_record,
        low_queue,
        post_candidates,
        rerenderable,
        reviews_waiting,
        version_wait,
    )

    e = html.escape
    out = []
    pending = reviews_waiting(db)
    if candidates := post_candidates(db, limit=1) if not active else []:
        out.append(f"🚀 <b>Post candidate</b>\n  • {e(db.run_label(candidates[0]['run_id']))}")
    if pending:
        out.append(
            f"🎬 <b>{len(pending)} review{'s' if len(pending) != 1 else ''} waiting</b>\n"
            + "\n".join(f"  • {e(db.run_label(p['run_id']))}" for p in pending[:3])
            + (f"\n  • and {len(pending) - 3} more" if len(pending) > 3 else "")
        )
    try:
        if improve.rules_won(db):
            out.append("🧭 <b>A new writing rule won its test</b> — /digest")
    except Exception as err:  # noqa: BLE001 - the page is drawn without it
        log.debug("Writing rules not read: %s", err)
    out += ["⚠️ " + e(p) for p in (accounts.cached(db).get("problems") or [])[:1]]
    out += provider_status.dashboard_lines()
    if low := low_queue(db, states, db.topic_holds()):
        out.append("📋 " + low)
    recent = db.list_recent_runs(limit=1)
    late = rerenderable(db) if not active else None
    late = None if late and version_wait(db, late["run_id"]) else late
    if late and not (recent and late["run_id"] == recent[0]["run_id"]):
        what = {
            "rejected": "Rejected, can be made again",
            "regenerate": "Sent back for a new version, which did not start",
            "timed_out": "Stopped at its deadline, files kept",
        }.get(late.get("status") or "") or (
            "Failed after rendering" if late.get("master_video_path") else "Failed after its fact check"
        )
        out.append(_stopped_run(db, late, f"🔁 <b>{what}</b>"))
    if recent and recent[0].get("status") in STOPPED:
        out.append(
            _stopped_run(
                db,
                recent[0],
                "⏱ <b>Last run stopped at its deadline</b>"
                if recent[0]["status"] == "timed_out"
                else "❌ <b>Last run failed</b>",
            )
        )
    digest, fault = _digest_record(db)
    if digest or fault:
        out.append(f"📰 This week's digest is ready ({e(digest['label'])})" if digest else f"📰 {fault}")
    return ["<b>Needs you</b>\n" + out[0], *out[1:]] if out else ["✅ <b>Nothing needs you right now.</b>"]


def earlier_chat_buttons(db, active) -> list[list[dict[str, str]]]:
    from . import improve
    from .control import _digest_record, post_candidates, rerenderable, version_wait

    row = []
    try:
        if won := improve.rules_won(db):
            row.append({"text": "🧭 The new rule", "callback_data": f"impinfo:{won[0]['id']}"})
    except Exception as err:  # noqa: BLE001 - the page is drawn without it
        log.debug("Writing rules not read: %s", err)
    if candidates := post_candidates(db, limit=1) if not active else []:
        row.append({"text": "🚀 Post for real", "callback_data": f"postreal:{db.run_key(candidates[0]['run_id'])}"})
    late = rerenderable(db) if not active else None
    if late and not version_wait(db, late["run_id"]):
        verb = "Make again" if late.get("status") in ("rejected", "regenerate") else "Re-render"
        row.append({"text": f"🔁 {verb}", "callback_data": f"rerender:{db.run_key(late['run_id'])}"})
    if any(_digest_record(db)):
        row.append({"text": "📰 Digest", "callback_data": "cdigest:"})
    return [row] if row else []


def started_line(mode: str, at: str, zone: str, began: float | None = None) -> str:
    """The line under Home's first block after a start, until Home is next opened."""
    from .local_time import show

    now = html.escape(show(began or time.time(), "%H:%M %Z"))
    return f"{STARTED} {now}" + (
        f" · the daily run is at {html.escape(at)} {html.escape(zone)}" if mode == "daemon" else ""
    )


STARTED = "🟢 Started at"
