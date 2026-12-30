"""
src/notice_conditions.py
========================
The notifications panel's condition items (UI-01, design §6.1.2): derived from the state on every sync, not
written by a sender. They are the same questions the dashboard's "Needs you" block asked (pending and timed-out
reviews, ready proposals, account and provider problems, photo sets not ready, a re-renderable late failure, a
post candidate, an empty queue). A condition item appears while its condition holds and
resolves itself when it clears, so the panel and the state never disagree; it carries no Dismiss.

Every text here is built from the database's own records (run labels, the run's recorded error, account and
provider messages), as the dashboard's block was.
"""
from __future__ import annotations

import html
import json
import logging
import time
from datetime import datetime
from typing import Any

from . import notifications as notes

log = logging.getLogger(__name__)
PREFIX = "cond:"
SYNC_SECONDS = 20.0   # the renderer re-derives the conditions this often (and after a decision)


def _approval_closes(db, run_id: str, now: float | None = None) -> float | None:
    """When the review closes, or None when unknown. With `now`, a close time already past is unknown too: a resend
    reopens the review keeping its old window while its video is made again, before the delivery records the new
    one (S-3), and "Closes at <a past time>" would be false."""
    try:
        value = (db.get_approval(run_id) or {}).get("expires_at")
        closes = float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None
    return None if closes is not None and now is not None and closes <= now else closes


def closes_text(at: float) -> str:
    """A review's close time in full (post_schedule.fmt): the operator's time, the audience's POST_TIMEZONE time in
    brackets when the zones differ, each with its zone (M-1). It is the instant the card states; a full card may state
    it shorter, without the word "audience" or in the operator's zone alone, to keep its "Also posted" count
    (telegram_bot.CLOSE_FORMS, r5)."""
    from datetime import UTC, datetime

    from . import post_schedule
    return post_schedule.fmt(datetime.fromtimestamp(at, UTC))


def _failed(key: str, prefix: bool = False) -> dict[str, Any]:
    """A condition whose read failed (QF-188): its last known item stays as it was (never resolved on a failed read),
    every open item under the key or prefix, and the scan is marked incomplete."""
    return {"key": key, "keep": True, "failed": True, "prefix": prefix}


def current(db) -> list[dict[str, Any]]:
    """The conditions that hold now, each as an item: key, section, emoji, title, subject, body, actions and
    (for a Needs-you one) the count whose rise rings. Each condition is read on its own (QF-188): one that cannot be
    read keeps its last known item (a "failed" keep marker) and never takes the others with it."""
    out: list[dict[str, Any]] = []
    for read, keys in ((_reviews, ("reviews", notes.NOT_APPROVABLE + "*")), (_proposals, ("proposals",)),
                       (_accounts, ("accounts",)), (_providers, ("providers",)),
                       (_quiet_providers, ("providers-quiet",)),
                       (_photo_hold, ("photo-hold",)), (_queue, ("empty-queue", "low-queue")),
                       (_late, ("late:*",)), (_queued, ("queued:*",)),
                       (unanswered_uploads, (notes.UNCONFIRMED_PREFIX + "*", "notposted:*")),
                       (unanswered_bookings, (UNKNOWN_BOOKING + "*",)),
                       (_candidate, ("candidate:*",)), (_disk, ("disk",))):
        try:
            out += read(db)
        except Exception as err:  # noqa: BLE001 - one condition's failed read never clears or hides the others
            log.warning("Condition %s not read: %s", getattr(read, "__name__", read), err)
            out += [_failed(PREFIX + k.rstrip("*"), prefix=k.endswith("*")) for k in keys]
    return out


STEP = "Cannot be approved yet"


def _reviews(db) -> list[dict[str, Any]]:
    """The reviews that are yours (review_state): ready, or with a step of yours first, which their line names; and one
    line for each that only a new version, or its topic's later run, settles."""
    e = html.escape
    from . import review_order, review_state
    from .local_time import show
    from .review_evidence import MADE_BEFORE_NOTE, made_before_release
    states = review_state.states(db)
    # by their numbers: the newest first. One that is only now being put on record is named, and rings, once it is
    everyone = [w for w in review_order.reviews(db) if not review_state.recording(db, w.run_id)]
    out = [_blocked_item(db, w, states[w.run_id]) for w in everyone
           if w.run_id in states and not states[w.run_id].yours]
    waiting = [w for w in everyone if w.run_id not in states or states[w.run_id].yours]
    if not waiting:
        return out

    def step(run_id: str) -> str:
        """What comes before its approval. r5: a card an earlier release wrote is named as its card names it."""
        if made_before_release(db, run_id):
            return MADE_BEFORE_NOTE
        found = states.get(run_id)
        return f"{STEP[:1].lower()}{STEP[1:]}: {found.words}" if found and found.words else ""
    soonest, first = review_order.soonest(waiting), waiting[0]
    first_at, one = soonest.closes if soonest else None, len(waiting) == 1
    if one:   # its title is the item's subject already: said once (D-01)
        body = "" if first_at else "It waits for you."   # its heading says until when
        if said := step(first.run_id):
            body = f"{body}\n{e(said[:1].upper() + said[1:], quote=False)}.".strip()
    else:
        body = "\n".join(f"• {e(db.run_name_within(w.run_id, 26))}"
                         + (f" · by {show(w.closes, '%a %H:%M %Z')}" if w.closes else "")
                         + (f" · {e(said, quote=False)}" if (said := step(w.run_id)) else "") for w in waiting[:3])
        body += f"\nand {len(waiting) - 3} more" if len(waiting) > 3 else ""
        if soonest and soonest not in waiting[:3]:   # not among the ones named
            body += f"\n⏰ {e(review_order.closes_first(db, waiting))}"
    # D: its title and its ring say what comes first; one that an earlier release recorded is renewed by itself
    found = states.get(first.run_id)
    before = found.words if found and not made_before_release(db, first.run_id) else ""
    ring = f"Review: {review_state.RING[found.way]} · " if found and before else "Review ready · "
    out.append({"key": PREFIX + "reviews", "section": notes.NEEDS, "emoji": "🎬",
                "title": (f"Review: {before}" if before else "Review ready") if one else
                f"{len(waiting)} reviews for you",
                "matter": sorted(w.run_id for w in waiting),   # rc92: each review rings once
                "once": True,   # rc99: ever, also when it left the list and came back
                "subject": db.run_name(first.run_id) if one else "",
                "run": first.run_id if one else "", "body": body, "count": len(waiting),
                "alert": ring + db.run_name_within(first.run_id, 38 - len(ring)),
                "due": first_at,   # the panel's order: deadline first
                "actions": [_reviews_action(db, first.run_id, len(waiting))]})
    return out


def _blocked_item(db, waiting: Any, state: Any) -> dict[str, Any]:
    """The line of a review that nothing of yours makes approvable: not one of the things that need you, not hidden, and
    with its closing time. One that needs a new version rings once for its run, with why: it is finished, and no other
    message says that it cannot go out."""
    from .review_state import NEW
    do = "Open it for a new version, or reject it." if state.way == NEW else html.escape(
        state.do[:1].upper() + state.do[1:], quote=False)
    if state.why == state.do:      # one sentence says both
        do = ""
    # its ring: which video it is; the reason is its item's first line
    loud = {"loud": f"Can't approve · {db.run_name_within(waiting.run_id, 22)}"} if state.way == NEW else {}
    return {"key": PREFIX + "review-not-approvable:" + waiting.run_id, "section": notes.INFO, "emoji": "🚫",
            "title": f"Cannot be approved: {state.words}", "subject": db.run_name(waiting.run_id),
            "run": waiting.run_id, "count": 1,
            "body": f"{html.escape(state.why.rstrip('.'), quote=False)}.\n{do}".strip(),
            "due": waiting.closes, "actions": [_reviews_action(db, waiting.run_id)], **loud}


def _proposals(db) -> list[dict[str, Any]]:
    # QF-188: a failed read of the improvement ledger raises to current(), which keeps the item as it was; it no
    # longer reads as "none" and resolves a rule still waiting for a decision
    from . import improve
    ready = improve.rules_won(db)
    return [proposals_item(ready)] if ready else []


def _accounts(db) -> list[dict[str, Any]]:
    from . import accounts
    e = html.escape
    out: list[dict[str, Any]] = []
    problems = accounts.cached(db).get("problems") or []
    if problems:
        out.append({"key": PREFIX + "accounts", "section": notes.NEEDS, "emoji": "⚠️", "title": "Publishing accounts",
                    "subject": "", "body": "\n".join(f"• {e(p)}" for p in problems), "count": len(problems),
                    "matter": sorted(str(p) for p in problems),
                    "actions": [{"text": "🔗 Accounts", "callback_data": "caccounts:"}]})
    return out


def _providers(db) -> list[dict[str, Any]]:
    from . import provider_status
    out: list[dict[str, Any]] = []
    lines = provider_status.dashboard_lines()
    if lines:
        out.append({"key": PREFIX + "providers", "section": notes.NEEDS, "emoji": "⛔",
                    "title": "A service does not work" if len(lines) == 1 else f"{len(lines)} services do not work", "subject": "",
                    "matter": sorted(ln.partition("</b>")[0] for ln in lines),
                    "body": "\n".join(ln.removeprefix("⛔ ") for ln in lines), "count": len(lines),
                    "actions": [{"text": "📊 Status", "callback_data": "cstat:"}]})
    return out


def _quiet_providers(db) -> list[dict[str, Any]]:
    """rc104: a paid service that refuses for want of credit while another stands in (Kling, from 29 October on) is
    said, once for each day it refused: its words name that day, so the item is written again, and comes back after
    a Dismiss, only then."""
    from . import provider_status
    body, matter = provider_status.quiet_notice()
    if not body:
        return []
    return [{"key": PREFIX + "providers-quiet", "section": notes.INFO, "emoji": "💤", "subject": "", "body": body,
             "title": "A paid service is out of credit", "count": len(matter), "matter": matter,
             "actions": [{"text": "📊 Status", "callback_data": "cstat:"}]}]


def _photo_hold(db) -> list[dict[str, Any]]:
    """rc89: Wikimedia asked for a wait of more than an hour (asset_pipeline.long_hold): one item for that hold, which
    rings once and resolves itself when the hold ends."""
    from .asset_pipeline import long_hold, rate_limit_hold
    from .local_time import show_labelled
    ends = long_hold(db)
    if ends is None and notes.has_open(db, PREFIX + "photo-hold"):
        ends = rate_limit_hold()   # still running, kept again by another process since: said until it ends
    if ends is None:
        return []
    return [{"key": PREFIX + "photo-hold", "section": notes.NEEDS, "emoji": "🖼", "title": "Photo searches are paused",
             "subject": "", "count": 1, "actions": [{"text": "🖼 Pictures", "callback_data": "cimages:"}],
             "body": f"Wikimedia asked us to slow down (HTTP 429). It is asked nothing until "
                     f"{show_labelled(ends, '%a %d %b %H:%M')}; searches start again by themselves then. Reads of "
                     "Wikipedia and Wikidata wait too. You can upload your own photos meanwhile."}]


def _queue(db) -> list[dict[str, Any]]:
    from . import autopilot, config, control
    e = html.escape
    out: list[dict[str, Any]] = []
    topics = db.list_all_topics()
    queued = [t for t in topics if t.get("status") == "queued"]
    unselectable = _selector_refusal(db)   # QF-194: the selector's own answer, never "no queued row" alone
    if unselectable:
        out.append({"key": PREFIX + "low-queue", "keep": True})   # neither ended nor rung by it
        if notes.has_open(db, "queue-empty") or notes.has_open(db, "run-skipped"):
            return out   # rc92: "No video today" says it already: one matter, one message
        out.append({"key": PREFIX + "empty-queue", "section": notes.NEEDS, "emoji": "📭",
                    "title": "No topic is ready", "subject": "",
                    "body": e(unselectable) + " There is no video until one is.", "count": 1,
                    # the button the reason names: Reviews for topics whose video stands under Older reviews (review N2)
                    "actions": ([{"text": "🎬 Reviews", "callback_data": "creviews:"}] if "under Older reviews" in unselectable
                                else [{"text": "💡 Ideas", "callback_data": "cideas:"}])
                    + [{"text": "📋 Queue", "callback_data": "qrefresh:"}]})
    elif queued:
        states = control.intakes(db, queued, wait=0)   # the renderer's tick never waits on photo hashes
        holds = db.topic_holds()
        if states is None:   # still being counted (QF-115): the item stays as it was until they are
            out.append({"key": PREFIX + "low-queue", "keep": True})
        elif low := control.low_queue(db, states, holds):
            # rc92: the one message about the queue, while there is time; no waiting topic has one of its own. It
            # rings when few are ready, and again when none is left that a run can take
            none = not any(s.ready and t not in holds for t, s in states.items())
            out.append({"key": PREFIX + "low-queue", "section": notes.NEEDS, "emoji": "📋",
                        "title": "The queue is running empty", "subject": "", "count": 1,
                        "matter": ["few are ready"] + ["none is ready"] * none,
                        "body": low + (f" Up to {config.AUTOPILOT_STARTS_PER_DAY} runs a day use them."
                                       if autopilot.active(db) else " One episode is made a day.")
                        + " Queue says what each waiting topic needs.",
                        "actions": [{"text": "📋 Queue", "callback_data": "qrefresh:"},
                                    {"text": "💡 Ideas", "callback_data": "cideas:"}]})
    return out


def _late(db) -> list[dict[str, Any]]:
    """Every run that can be made again or re-rendered, one item each (U-26: only the newest was offered, so a run
    sent back to Regenerate earlier was in no list)."""
    from . import control
    e = html.escape
    out: list[dict[str, Any]] = []
    active = db.get_active_progress() if hasattr(db, "get_active_progress") else None
    busy = (db.get_run(active["run_id"]) or {}).get("topic_id") if active else None
    for late in control.rerenderable_runs(db):
        if active:   # rc103: nothing new is said while a run is made, and what was said stays: it rang again after each
            key = PREFIX + "late:" + late["run_id"]
            if late.get("topic_id") != busy and notes.has_open(db, key):   # else that run is its new version
                out.append({"key": key, "keep": True})
            continue
        if late.get("status") == "rejected":
            continue   # rc92: you did it; History makes it again
        if any(notes.has_key(db, key + late["run_id"]) for key in (notes.FAIL_PREFIX, "gate:")):
            continue   # the run's own message says it (one failure, one item; dismissed stays dismissed)
        if control.version_wait(db, late["run_id"]):
            continue   # rc89: the item that it waits for Wikimedia has the same button
        if control.regeneration_starting(db, late):
            continue   # rc84 item 6: its new version is still starting, so nothing "did not start" yet
        what = {"regenerate": "The new version did not start",
                "timed_out": "Stopped at its deadline"}.get(late.get("status"), "")
        what = what or ("Stopped after it was made" if late.get("master_video_path") else "Stopped before it was made")
        verb = "Make again" if late.get("status") == "regenerate" else "Re-render"
        from .hold_advice import FAILED, for_surface
        # its advice in a failed run's words (UI-01h): this item offers Re-render or Make again, never Edit
        reason = control.short_reason(for_surface(late.get("error") or "", FAILED), limit=1000)
        key = db.run_key(late["run_id"])
        out.append({"key": PREFIX + "late:" + late["run_id"], "section": notes.NEEDS, "emoji": "🔁", "title": what,
                    "subject": db.run_name(late["run_id"]), "run": late["run_id"],
                    "body": (e(reason) + "\n" if reason else "") + "The work made so far is kept.", "count": 1,
                    "actions": [{"text": verb, "callback_data": f"rerender:{key}"},
                                {"text": "Details", "callback_data": f"chist:{key}"}]})
    return out


def _queued(db) -> list[dict[str, Any]]:
    """U-26: each new version or re-render waiting for the run slot, in the order they start, with Cancel."""
    from . import control
    out: list[dict[str, Any]] = []
    for run_id in control.queued_run_ids(db):
        key = db.run_key(run_id)
        out.append({"key": PREFIX + "queued:" + run_id, "section": notes.INFO, "emoji": "🔁",
                    "title": "New version queued", "subject": db.run_label(run_id), "run": run_id, "count": 1,
                    "body": html.escape(control.queued_wait_text(db, run_id)),
                    "actions": [{"text": "⏹ Cancel", "callback_data": f"unqueue:{key}"},
                                {"text": "Details", "callback_data": f"chist:{key}"}]})
    return out


def _disk(db) -> list[dict[str, Any]]:
    from . import storage
    return [{**c, "key": PREFIX + "disk"} for c in storage.condition(db)]


def _candidate(db) -> list[dict[str, Any]]:
    from . import control
    out: list[dict[str, Any]] = []
    active = db.get_active_progress() if hasattr(db, "get_active_progress") else None
    candidates = control.post_candidates(db, limit=1) if not active else []
    if candidates:
        run_id = candidates[0]["run_id"]
        unbooked = db.cancelled_booking(run_id)   # rc103: a real video whose booking was cancelled is no test
        out.append({"key": PREFIX + "candidate:" + run_id, "section": notes.INFO, "emoji": "🚀",
                    "title": "Approved, not booked" if unbooked else "A test run can be posted",
                    "subject": db.run_name(run_id), "run": run_id,
                    "body": ("Its booking was cancelled." if unbooked else "It is finished.")
                    + " Post for real asks you first.", "count": 1,
                    "actions": [{"text": "Post for real", "callback_data": f"postreal:{db.run_key(run_id)}"}]})
    return out


def _selector_refusal(db) -> str:
    """Why the topic selector picks nothing now (db.ranked_topics' QueueEmpty reason), or "" when it would pick a
    topic: a stale in-production topic is selectable although no row is queued, and a queue whose every topic is
    held is not (QF-194). A failed read claims nothing."""
    from .db import QueueEmpty
    try:
        db.ranked_topics()
    except QueueEmpty as err:
        return str(err)
    except Exception as err:  # noqa: BLE001 - the panel never fails over the selector
        log.debug("The selector was not read for the panel: %s", err)
    return ""


def unanswered_uploads(db) -> list[dict[str, Any]]:
    """QF-187: every run whose upload's outcome is unknown keeps one It posted / It didn't post item until it is
    answered, derived from the run itself: its own notice (unconfirmed:<run>, or the deadline's fail:<run>) while that
    is open, else this condition, so a dismissal, a restart or a lost notice never removes the decision. The topic
    stays held meanwhile (db.requeue_topic refuses it)."""
    with db._conn() as conn:
        runs = [r[0] for r in conn.execute("SELECT run_id FROM runs WHERE status = 'publish_unknown' ORDER BY rowid")]
    out = []
    from .posting_view import where_unsure
    for run_id in runs:
        if notes.has_open(db, notes.UNCONFIRMED_PREFIX + run_id) or notes.has_open(db, notes.FAIL_PREFIX + run_id):
            continue
        key = db.run_key(run_id)
        out.append({"key": PREFIX + notes.UNCONFIRMED_PREFIX + run_id, "section": notes.NEEDS, "emoji": "⚠️",
                    "title": "Did it post?", "subject": db.run_name(run_id), "run": run_id, "count": 1,
                    "body": "Its upload started and no confirmation came, so it may be live. Nothing is retried and "
                            f"its topic stays held until you answer. Check {where_unsure(db, run_id)}, then tap "
                            "It posted or It didn't post.",
                    "actions": notes.upload_question(key) + [{"text": "Details", "callback_data": f"chist:{key}"}]})
    # Lander ruling on QF-166: after "It didn't post" the choice stays one item until made (Retry Reel or Back to
    # queue), its topic held out of the queue meanwhile; a retry under way or of unknown outcome says so
    from .posting_view import not_posted_buttons
    with db._conn() as conn:
        waiting = [(r[0][len(db.NOT_POSTED_PREFIX):], r[1]) for r in conn.execute(
            "SELECT key, value FROM settings WHERE key LIKE 'not_posted:%' ORDER BY updated_at")]
    for run_id, state in waiting:
        if state not in db.CHOICE_HOLDS or not db.get_run(run_id):
            continue
        key = db.run_key(run_id)
        details = [{"text": "Details", "callback_data": f"chist:{key}"}]
        choices = not_posted_buttons(db, run_id)   # only what can be done now, and the words name only those
        verbs = {c["callback_data"].partition(":")[0] for c in choices}
        if state == db.CHOICE_OPEN:
            retry = "retryreelask" in verbs
            body = ("You said it did not post; its booking is cancelled. "
                    + ("Retry Reel re-sends the video you approved; " if retry else "")
                    + "Back to queue closes this run and makes the topic again. Nothing happens until you choose.")
        elif "rpok" in verbs:   # a retry whose outcome is not known (review F1): its own answer settles it
            from .posting_view import PLATFORM_WORDS
            claim = db.retry_claim(run_id) or {}   # named, so a later retry's item is redrawn with its own answers
            where = " and ".join(PLATFORM_WORDS.get(p, p) for p in claim.get("platforms") or []) or "the platforms"
            body = (f"Its Retry Reel (retry {claim.get('n')}) started and no confirmation came, so it may be live. "
                    f"Check {where}, then answer It posted or It didn't post for that retry. Its topic stays out of "
                    "the queue meanwhile.")
        else:
            body = "A retry of its Reel is under way; its result comes here when it ends."
        title = "Did the retry post?" if "rpok" in verbs else "Not posted: choose"
        actions = choices + details
        out.append({"key": PREFIX + "notposted:" + run_id, "section": notes.NEEDS, "emoji": "🔁",
                    "title": title, "subject": db.run_name(run_id), "run": run_id, "count": 1,
                    "body": body, "actions": actions})
    return out


UNKNOWN_BOOKING = "booking-unknown:"   # + the booking id: a TikTok, text post or photo card that may be live


def unanswered_bookings(db) -> list[dict[str, Any]]:
    """cand14 review S4: a TikTok, Facebook text post or photo card booking whose upload never answered keeps one
    "Did it post?" item until you answer, as a run's upload does (unanswered_uploads): its own one-off notice
    (post-failed:<id>) while that is open, else this condition, so a dismissal or a lost notice never removes the
    question. Meanwhile it is never sent again (a TikTok is never re-booked, the post's facts and photo stay held).
    Its answer (the kind's own one-use It posted / It didn't post) settles it once, and the item resolves itself."""
    from .fb_text_post import LANES
    from .posting_view import POST_NAME, unknown_answer
    out = []
    for post in db.list_scheduled_posts(("unknown",)):
        kind = post["kind"]
        if kind not in ("tiktok", "fb_gallery", "carousel", *LANES) or notes.has_open(db, f"post-failed:{post['id']}"):
            continue
        pid = post["id"]
        where, actions = unknown_answer(post, db)
        if not actions:   # a carousel that went out in part, each platform's outcome known
            continue
        where = where.partition(",")[0]
        if kind in ("tiktok", "fb_gallery", "carousel"):
            actions = actions + [{"text": "🗓️ Posting", "callback_data": f"cpost:{db.run_key(post['run_id'])}"}]
        name = POST_NAME.get(kind, kind)
        what = name.removeprefix("Facebook ")   # rc-notehead F2: the platform is the event's, never cut
        out.append({"key": PREFIX + UNKNOWN_BOOKING + str(pid), "section": notes.NEEDS, "emoji": "⚠️",
                    "title": f"{what[:1].upper()}{what[1:]}: did it post?", "subject": db.run_name(post["run_id"]),
                    "run": post["run_id"], "count": 1,
                    "body": f"Its {html.escape(name)} upload started and no confirmation came, so it may be live. It "
                            f"is not sent again until you answer. Check {where}, then "
                            + ("say of each whether it posted." if " and " in where else
                               "tap It posted or It didn't post."),
                    "actions": actions})
    return out


def _panel(db) -> bool:
    """Whether the clean chat's review panel is in use (UI-01e): the switch is on."""
    from . import config
    return bool(getattr(config, "TELEGRAM_CLEAN_CHAT", False))


def _reviews_action(db, run_id: str, waiting: int = 1) -> dict[str, str]:
    """Opens the newest review, the one it was drawn for, in one tap (rc93)."""
    return {"text": "🎬 Open the review" if waiting == 1 else "🎬 Open the newest review",
            "callback_data": f"rvshow:{db.run_key(run_id)}"}


def proposals_item(ready: list[dict[str, Any]]) -> dict[str, Any]:
    """The writing rules that won their test as one item (design §6.1.3: three cards were the 29 Oct complaint)."""
    n = len(ready)
    names = "\n".join("• " + html.escape(str((p.get("change") or {}).get("rule") or p.get("id"))) for p in ready[:3])
    more = f"\nand {n - 3} more" if n > 3 else ""
    return {"key": PREFIX + "proposals", "section": notes.INFO, "emoji": "🧭",
            "title": f"{n} new writing rules won their tests" if n != 1 else "A new writing rule won its test",
            "subject": "", "body": f"{names}{more}\nIt is used only once you say yes.", "count": n,
            "actions": [{"text": "🧭 Yes or no", "callback_data": f"impinfo:{ready[0]['id']}"} if n == 1 else
                        {"text": "📰 Digest", "callback_data": "cdigest:"}]}


def sync(db, now: float | None = None) -> dict[str, int]:
    """Brings the panel's condition items in line with the state: new conditions are added (a Needs-you one
    rings), a changed one is updated in place (it rings again only when its count rose), a cleared one resolves
    itself. A condition dismissed with Dismiss all info stays dismissed until its text changes. Returns counts."""
    now = time.time() if now is None else now
    notes.ensure(db)
    try:
        notes.ring_anew(db)
        held = current(db)
    except Exception as err:  # noqa: BLE001 - a broken query leaves the panel as it was, never empty
        log.warning("Condition items not derived: %s", err)
        notes.set_checks(db, False)   # QF-188: the pin says the checks are incomplete, never All clear
        return {"added": 0, "updated": 0, "resolved": 0}
    counts = {"added": 0, "updated": 0, "resolved": 0}
    keys = {c["key"] for c in held}
    kept_prefixes = tuple(c["key"] for c in held if c.get("keep") and c.get("prefix"))
    with db._conn() as conn:
        rows = {r["dedupe_key"]: dict(r) for r in conn.execute(
            "SELECT * FROM notifications WHERE dedupe_key LIKE 'cond:%' AND id IN "
            "(SELECT MAX(id) FROM notifications WHERE dedupe_key LIKE 'cond:%' GROUP BY dedupe_key)")}
    if held:   # before anything is marked as rung: on the upgrade what stands on the card has rung
        stood = rows.get(notes.REVIEWS_KEY)
        notes.adopt_rung(db, str(stood.get("matter") or "") if stood and stood["state"] == notes.OPEN else "")
    for c in held:
        if c.get("keep"):
            continue   # not known yet: neither posted nor resolved
        last = rows.get(c["key"])
        fresh: list[str] = []
        if c.get("once"):   # each of them rings once, ever: one that left and came back is not new (rc99)
            fresh = notes.not_rung(db, c["matter"])
        same = last and (last["title"], last["subject"], last["body"], last["run_id"] or "") == (
            c["title"], c["subject"], c["body"], c.get("run") or "")
        if last and last["state"] == notes.OPEN and (last.get("due_at") or None) != (c.get("due") or None):
            # H1/L2: its deadline as it stands now, also on a row written before deadlines were kept, and cleared
            # once the condition has none; nothing else is written, so it neither rings nor moves by its time
            notes.set_deadline(db, last["id"], c.get("due") or None)
        if last and same and last["state"] == notes.OPEN and _actions(last) != _actions(c):
            # QF-188: only its buttons changed (🎬 Show reviews once the review panel exists): refreshed in place,
            # without ringing and without moving the item up the list
            notes.post(db, c["section"], c["key"], c["title"], c["body"], emoji=c["emoji"], subject=c["subject"],
                       actions=c["actions"], run=c.get("run") or "", replace=True, now=now, ring=False,
                       alert=c.get("alert"), cond_count=int(c.get("count") or 1), keep_time=True, due_at=c.get("due"),
                       matter="\n".join(c["matter"]) if c.get("matter") else None)
            counts["updated"] += 1
            continue
        if c.get("loud"):   # it waits, and yet rings once for its run, in words of its own
            told = f"{c['run']}:blocked"
            fresh = notes.not_rung(db, [told])
        if last and same and not fresh and (last["state"] == notes.OPEN or last["state"] == notes.DISMISSED):
            continue
        rose = bool(last and last["state"] == notes.OPEN and int(c.get("count") or 1) > int(last.get("cond_count") or 0))
        if last and last["state"] == notes.OPEN and c.get("matter") and last.get("matter"):
            # rc92: something new among them rings, also when another one left at the same moment
            rose = rose or bool(set(c["matter"]) - set(str(last["matter"]).split("\n")))
        ring = None if not last or last["state"] != notes.OPEN else rose
        if c.get("once"):
            ring = bool(fresh)
        elif c.get("loud"):
            ring = notes.LOUD if fresh else False
        notes.post(db, c["section"], c["key"], c["title"], c["body"], emoji=c["emoji"], subject=c["subject"],
                   actions=c["actions"], run=c.get("run") or "", replace=True, now=now, ring=ring,
                   alert=c.get("loud") or c.get("alert"), cond_count=int(c.get("count") or 1),
                   due_at=c.get("due"), matter="\n".join(c["matter"]) if c.get("matter") else None)
        notes.rang_for(db, fresh)   # G: only what is written has rung
        counts["updated" if last and last["state"] == notes.OPEN else "added"] += 1
    for key, row in rows.items():
        if row["state"] == notes.OPEN and key not in keys and not (kept_prefixes and key.startswith(kept_prefixes)):
            counts["resolved"] += notes.close_key(db, key, notes.RESOLVED)
    notes.set_checks(db, not any(c.get("failed") for c in held))
    # UI-01g: each condition found to hold says when it was last checked (its time on the panel), not when it was
    # first raised; one still being counted ("keep") was not checked, and says so once its last check is old.
    notes.checked(db, [c["key"] for c in held if not c.get("keep")], now)
    # A run's failure item resolves itself once the run is no longer stopped (re-rendered, approved, published).
    from .control import STOPPED
    with db._conn() as conn:
        fails = [r["dedupe_key"] for r in conn.execute(
            "SELECT dedupe_key FROM notifications WHERE state = 'open' AND dedupe_key LIKE 'fail:%'")]
    for key in fails:
        run = db.get_run(key.partition(":")[2]) if key.partition(":")[2] else None
        # QF-187: an unanswered upload keeps its question
        if run and run.get("status") not in STOPPED + ("publish_unknown",):
            # "Review timed out" of an earlier release too
            counts["resolved"] += notes.close_key(db, key, notes.RESOLVED)
    try:
        counts["resolved"] += resolve_events(db)
    except Exception as err:  # noqa: BLE001 - an event item left open is dismissed by hand, as before
        log.warning("Event items not resolved: %s", err)
    return counts


# P-03: event items whose cause can be read from the state, closed as resolved once it is gone (the senders close
# the others at their own resolving event, through notifications.resolve)
_EVENT_PATTERNS = ("not-ready:%", "gate:%", "unlicensed:%", "missed:%", notes.VERSION_WAIT + "%", "post-failed:%",
                   "post-held:%", "carousel-expired:%", "rehearsal:%", "tiktok-not-booked:%", "undelivered:%",
                   "review-lost:%", "review-blocked:%", "research-named:%", "second-check:%", "fact-starved:%")
_EVENT_KEYS = ("photos-not-ready", "photos-moved-back", "queue-empty", "run-skipped", "no-video", "worker-crash",
               "batch-failed", "rerender-refused", "accounts")
# A run that got past its review, or was given up there: what was said of sending or resuming the review is over. A
# failed or an approved one is not: the approval itself may be what failed
# (rc99 review), but for one whose topic a later run took on
SETTLED = ("rejected", "regenerate", "scheduled", "publishing", "published", "publish_unknown", "timeout", "cancelled")


def resolve_events(db) -> int:
    """Closes the open event items whose cause is gone: a topic's "not started" once its photo set is ready, the
    nightly "Photo sets not ready" and "Topics moved back" of a release before rc92,
    "No topic is ready" and "Today's run was skipped" once
    the selector picks a topic whose photo set is ready, a run's release-gate block once the run is no longer stopped,
    an unlicensed-voice
    block once the run left it, and a run's "booked later" (missed:<run>) once its Reel is no longer booked (posted,
    cancelled, expired or rejected). A post that failed, was held or missed its time once the same run's post of that
    kind was booked again later or went out (_booked_again); a review that could not be sent, or a run that crashed,
    once that run is SETTLED. What another run did says nothing about any of them: "No run could start" is closed by a
    pre-flight that passes (main.preflight_passed), a batch's by the next batch, and a topic's wait for Wikipedia when
    that topic starts (main.run_cycle). Returns how many closed."""
    from .control import STOPPED, ready_pools
    with db._conn() as conn:
        open_keys = [r[0] for r in conn.execute(
            "SELECT DISTINCT dedupe_key FROM notifications WHERE state = 'open' AND ("
            + " OR ".join(["dedupe_key LIKE ?"] * len(_EVENT_PATTERNS) + ["dedupe_key = ?"] * len(_EVENT_KEYS)) + ")",
            (*_EVENT_PATTERNS, *_EVENT_KEYS))]
    gone: list[str] = []
    topics = {t["id"]: t for t in db.list_all_topics()} if any(
        k.startswith("not-ready:") for k in open_keys) else {}

    def ready(ids: list[str]) -> bool:
        named = [topics[i] for i in ids if i in topics]
        return bool(named) and ready_pools(db, named, wait=0) == len(named)   # None while counted: not yet
    for key in open_keys:
        kind, _, ref = key.partition(":")
        if kind == "not-ready":
            done = ready([ref])
            item = notes.open_item(db, key)
            if not done and ref in topics and item and item["title"] != NOT_READY_TITLE:
                # rc-notehead F4: an item stored before the new wording ("The Piri Reis Map of 1513 was not…") is
                # said again in it, once, in place: its time kept, no ring
                from .asset_pipeline import not_ready_reason
                emoji, title, subject, body = notes.parse(not_ready_text(topics[ref], not_ready_reason(ref)))
                notes.post(db, item["section"], key, title, body, emoji=emoji, subject=subject,
                           actions=NOT_READY_ACTIONS, replace=True, ring=False, keep_time=True)
        elif key in ("photos-not-ready", "photos-moved-back", "accounts"):   # accounts: cond:accounts says it (rc103)
            done = True   # rc92: no longer sent (a waiting topic is on Queue); one from before the update closes
        elif kind == "review-blocked":   # rc99: said by the condition's own line since; one from before it closes
            done = True
        elif kind in ("post-failed", "post-held", "carousel-expired", "rehearsal") or (
                kind == "missed" and ref.isdigit()):
            # a rehearsal speaks of a post still to come: over once it went out, or was cancelled (rc103)
            done = _booked_again(db, ref) or kind == "rehearsal" and ref.isdigit() and not db.booking_open(int(ref))
        elif key == "rerender-refused" or kind == "fact-starved":   # rc103: a run began since
            from . import today
            done = today.began_since(db, float((notes.open_item(db, key) or {}).get("updated_at") or 0))
        elif kind == "tiktok-not-booked":
            done = any(p["kind"] == "tiktok" for p in db.list_scheduled_posts(LIVE_BOOKINGS, run_id=ref))
        elif kind in ("undelivered", "review-lost") or key == "worker-crash":
            run = db.get_run(ref or str((notes.open_item(db, key) or {}).get("run_id") or ""))
            done = bool(run) and (run.get("status") in SETTLED or (
                run.get("status") != "approved" and bool(notes.replaced_runs(db, [run["run_id"]], made=True))))
            done = _since(db, key, bool(run) and run.get("status") in SETTLED, (run or {}).get("updated_at")) and done
        elif kind == "second-check":   # rc102: nothing of that run posts; you gave it up, or its topic was made again
            status = (db.get_run(ref) or {}).get("status")
            done = status in ("rejected", "regenerate", "cancelled") or bool(db.made_again(ref)) or (
                status == "published" and not db.list_scheduled_posts(   # rc103: all of it is out, or settled
                    ("pending", "waiting", "posting", "blocked"), run_id=ref))
        elif kind == "research-named":   # you dropped that topic, or put it on hold: there is nothing to ask for again
            from .db import SET_ASIDE_STATUSES
            topic = db.get_topic_by_id(ref)
            done = not topic or topic.get("status") in (*SET_ASIDE_STATUSES, "archived") or (
                ref in db.topic_holds(lasting=True))
            done = _since(db, key, bool(topic) and done, (topic or {}).get("updated_at")) and done
        elif key == "batch-failed":      # "The batch goes on": it has ended since. What says that it ended stays
            item = notes.open_item(db, key)
            done = bool(item) and item["title"] == "Batch episode failed" and _batch_over(db, item)
        elif key == "no-video":   # rc92: a run began since, or its day is over
            from . import today
            item = notes.open_item(db, key)
            written = float((item or {}).get("updated_at") or 0)
            done = today.began_since(db, written) or time.time() - written > notes.INFO_SECONDS
        elif key in ("queue-empty", "run-skipped"):
            try:   # the selector's own answer (QF-194); a refusal (QueueEmpty) or a failed read keeps the item
                ranked = db.ranked_topics()
            except Exception as err:  # noqa: BLE001 - not known: the item stays
                log.debug("The selector was not read for %s: %s", key, err)
                ranked = []
            # D1: a queued topic is pickable only with a ready photo set (run_cycle's first_ready); None (still
            # being counted) is not known yet, and keeps the item
            counted = ready_pools(db, ranked, wait=0) if ranked else 0
            done = counted is not None and counted >= 1
        elif key.startswith(notes.VERSION_WAIT):   # rc89: its topic was requeued, dropped or made otherwise since
            done = ref not in notes.version_waits(db)
        elif kind == "gate":
            run = db.get_run(ref)
            done = bool(run) and run.get("status") not in STOPPED
        elif kind == "missed":
            run = db.get_run(ref)
            done = not run or not any(p.get("kind") == "reel" for p in db.list_scheduled_posts(
                db.OPEN_BOOKING_STATUSES, run_id=ref))   # R2-N3: a blocked booking is open too
        else:   # unlicensed: the block holds the run at "approved"; posted, simulated or rejected since
            run = db.get_run(ref)
            done = bool(run) and run.get("status") != "approved"
        if done:
            gone.append(key)
    return sum(notes.close_key(db, key, notes.RESOLVED) for key in gone)


SAID_AFTER = "notices-said-after"     # setting: {item: its row} of those written once their cause was over


def _since(db, key: str, over: bool, changed: Any) -> bool:
    """Whether what ends an item came after it was written. An item written when its run was settled already, or its
    topic set aside, tells you just that (a crash after the Reel was booked): it stays until you have read it. Found
    out at the first look, seconds after it was written, and kept: a later step of the same run changes nothing."""
    item = notes.open_item(db, key) or {}
    try:
        kept = json.loads(db.get_setting(SAID_AFTER) or "{}")
    except ValueError:
        kept = {}
    if kept.get(key) == item.get("id"):
        return False
    try:
        at = datetime.fromisoformat(str(changed)).timestamp()
    except ValueError:
        return True
    if not over or at > float(item.get("updated_at") or 0):
        return True
    kept = {k: v for k, v in kept.items() if notes.has_open(db, k)}
    db.set_setting(SAID_AFTER, json.dumps({**kept, key: item.get("id")}))
    return False


def _batch_over(db, item: dict[str, Any]) -> bool:
    """Whether "the batch goes on" has come true or is over: its last episode has begun since, or the batch ended by
    its age. Its counter goes to 0 when the last one is queued, before anything begins."""
    from . import today
    from .control import BATCH_REMAINING_KEY, MANUAL_QUEUE_KEY, batch_expired
    if int(db.get_setting(BATCH_REMAINING_KEY) or 0):
        return False
    try:
        queued = any(e.get("batch") for e in json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]"))
    except (AttributeError, TypeError, ValueError):
        queued = False
    return batch_expired(db) or not queued and today.began_since(db, float(item.get("updated_at") or 0))


LIVE_BOOKINGS = ("pending", "waiting", "posting", "published")   # booked, being sent, or out


def replaced(db, post: dict[str, Any]) -> bool:
    """rc102: whether this booking that did not go out is over, as a later one took its place: for its page and for
    what needs you, by the rule its message closes with. One you cancelled says so itself."""
    return post.get("status") in ("failed", "blocked", "expired") and _booked_again(db, str(post["id"]))


def _booked_again(db, ref: str) -> bool:
    """Whether a later booking of the same run and kind took this booking's place: it is booked, being sent or out
    (production, 27 December: a carousel "held" on the 26th still needed the operator after its second booking had
    gone out). A text post or photo card is one only of its own slot: a run has several, each with other words. Never
    while this one itself is open, or may be live: only its own answer settles that."""
    if not ref.isdigit():
        return False
    with db._conn() as conn:
        own = conn.execute("SELECT run_id, kind, status, detail_json FROM scheduled_posts WHERE id = ?",
                           (int(ref),)).fetchone()
        if own is None or own["status"] not in ("failed", "cancelled", "expired", "blocked"):
            return False
        held = own["kind"] == "carousel" and own["status"] == "failed" and _detail(own).get("held")
        later = conn.execute(f"SELECT detail_json FROM scheduled_posts WHERE run_id = ? AND kind = ? AND id > ? AND "
                             f"status IN ({','.join('?' * len(LIVE_BOOKINGS))})",
                             (own["run_id"], own["kind"], int(ref), *LIVE_BOOKINGS)).fetchall()
    if held:   # E: also one booked before it, or that may be out: the answer its Redraw gives (carousel_elsewhere)
        from .posting_view import carousel_elsewhere
        return bool(carousel_elsewhere(db, {"id": int(ref), "run_id": own["run_id"]}))
    if own["kind"] in ("reel", "carousel", "tiktok"):   # one of each a run, whatever its slot
        return bool(later)
    slot = str(_detail(own).get("slot") or "")
    return bool(slot) and slot in [str(_detail(row).get("slot") or "") for row in later]


def _detail(row: Any) -> dict[str, Any]:
    try:
        found = json.loads(row["detail_json"] or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


NOT_READY_TITLE = "Not started"
NOT_READY_ACTIONS = [{"text": "🖼 Pictures", "callback_data": "cimages:"}]


def not_ready_text(topic: dict[str, Any], reason: str) -> str:
    """A named topic's "not started" notice (P-03, rc-notehead): its short title is the subject, the reason a
    sentence of its own."""
    from .db import short_title
    return (f"⛔ <b>{NOT_READY_TITLE}</b> · {html.escape(short_title(topic.get('title') or topic['id']))}\n\n"
            f"Its pictures are not ready: {html.escape(reason)}. Nothing was made or spent; it stays in the queue.")


def _actions(item: dict[str, Any]) -> list[tuple[str, str]]:
    """An item's buttons as (text, callback) pairs: a stored row's (JSON) and a derived condition's compare alike."""
    actions = item.get("actions") or []
    if isinstance(actions, str):
        try:
            actions = json.loads(actions)
        except ValueError:
            actions = []
    return [(str(a.get("text", "")), str(a.get("callback_data", ""))) for a in actions if a.get("callback_data")]


def announce_digest(db, bot) -> None:
    """This week's digest is ready: a line in What happened (rc92; Status has 📰 Digest). The earlier chat buzzed a
    nudge that left after a minute (operator, 2026-10-25)."""
    from . import config
    if not getattr(config, "TELEGRAM_CLEAN_CHAT", False):
        bot.nudge("🔔 Dashboard updated: this week's digest is ready.")
        return
    from .control import weekly_digest
    notes.say(bot.notify, "📰 <b>The weekly report is ready</b>\n\n"
              + html.escape((weekly_digest(db) or {}).get("label") or "") + "\nStatus opens it.", group="info",
              key="digest-ready")
