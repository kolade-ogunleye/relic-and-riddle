"""
src/telegram_bot.py
===================
Human-in-the-loop approval. Sends the cover, the video preview and a review card with
[Approve & Publish] [Regenerate] [Reject] buttons to Telegram, then waits for a decision
from an authorized approver.

Decisions can also be made from the CLI (`python main.py review approve <run_id>`);
both paths write to the same SQLite row, and the first decision wins.
Nothing is ever approved automatically: no decision before the timeout means "timeout".
"""

import copy
import html
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections import Counter
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

import requests

from .asset_names import names_topic_of, operator_text
from .local_time import show as show_time
from .telegram_images import topic_ref as photo_topic_ref
from . import config
from .review_evidence import ReviewEvidence, read_gate, valid_gate
from .config import (
    APPROVAL_TIMEOUT_SECONDS,
    TELEGRAM_APPROVER_IDS,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    is_configured,
)
from .db import PipelineDatabase
from .operator_jobs import failure_words, final_refusal, refusal_of
from .operator_jobs import said as job_said
from .ops import SecretMasker
from .story_retired import about_story

log = logging.getLogger(__name__)

ACTIONS = {
    "approve": "approved", "regen": "regenerate", "reject": "rejected", "cancel": "cancelled",
    "rejres": "rejected", "keepit": "keep", "undoappr": "undo_approved", "undorej": "undo_rejected",
}
DECISIONS = {"approved", "regenerate", "rejected", "cancelled"}   # what a review can be decided as
TELEGRAM_VIDEO_LIMIT_MB = 49.0
REASON_CARD_HOURS = 2  # a decided review's reason card survives /clear this long (the window for a reply)
STALE_COMMAND_SECONDS = 600  # commands queued while the bot was down longer than this are not replayed
# What a message someone sent carries (Bot API Message): text, a caption or a piece of media or content. A message
# with none of these is a service message Telegram writes itself ("auto-delete timer changed", a pin, a member or
# title change, a forum topic, a video chat ...): nobody typed it, so it is never answered (rc84 item 8: the bot
# answered "auto-delete timer changed" with "Type a command…").
MESSAGE_CONTENT_KEYS = frozenset({
    "text", "caption", "photo", "document", "video", "audio", "voice", "sticker", "animation", "video_note",
    "contact", "location", "venue", "poll", "dice", "game", "story", "paid_media", "checklist", "invoice"})


def service_message(msg: dict[str, Any] | None) -> bool:
    """Whether `msg` is a Telegram service message (MESSAGE_CONTENT_KEYS: it carries nothing anyone sent)."""
    return bool(msg) and not any(msg.get(key) for key in MESSAGE_CONTENT_KEYS)
# Typed commands run as a job. Not /propose: it only starts the research job, and wrapping that in a
# second job showed an empty "Completed." over the research panel.
SLOW_COMMANDS = {"status", "add", "issue", "music", "discover", "ask", "review", "covers", "edittext", "fetchimages", "accounts",
                 "filmfind", "fbtextset", "photosubject"}

from .telegram_ui import HOME as DONE_BUTTON
from .telegram_ui import hourglass  # 🏠 Dashboard: one home button everywhere (2026-10-25 overhaul)
PAGER_ICONS = {"⏮", "◀", "▶", "⏭"}
_PANEL = ContextVar("telegram_navigation_panel", default=None)
# A notifications item's action being run (UI-01): its callback's answers are collected here and its outcome
# recorded, so the item closes only when the action was done and the tap gets one toast saying what happened.
_ITEM_ACTION = ContextVar("notifications_item_action", default=None)
# An automatic dashboard redraw (show_dashboard's expect: D-13, QF-115) is being drawn: a failed edit gives up until the
# next change; it never posts a fresh dashboard or the layout again (only an operator's action does).
_AUTOMATIC = ContextVar("automatic_dashboard_redraw", default=False)
# The edits that carry a message's keyboard: without reply_markup Telegram removes it (rc-dashfix's guard).
_KEYBOARD_EDITS = frozenset({"editMessageText", "editMessageCaption", "editMessageReplyMarkup"})
# Toasts that only say a tap arrived: an item action's own toast says what was done instead.
# Item actions whose handler closes the item itself when it is done (the review panel's Undo approval).
CLOSE_THEIR_ITEM = {"rvua"}
# Items closed by what their action leads to, not by the tap (QF-192): a Resend only queues the delivery, so its item
# stays open until the new review is in the chat (TelegramApprovalBot.review_delivered).
DONE_ON_DELIVERY = {"resend"}
LEGACY_ACTIONS_NS = "alert-actions"   # an earlier-chat notice's buttons by "<chat>:<message>" (UI-01f, §13)
# Item actions whose handler says whether it was done (notifications.Outcome); a reply that does not say is not done.
SAY_THEIR_OUTCOME = {"upd", "rerender", "carredraw", "carspace", "carexpire", "qretry"}
PLAIN_TOASTS = {"", "Working", "Request checked", "Request received", "Updated", "Working; you can keep using the bot"}
PANEL_ACTIONS = {"ccar", "reviewpick", "pickbump", "pickdrop", "cideas", "cpropose", "ccov", "cmusic", "cdisc", "cprop", "cstat", "cimages", "caccounts", "imagepick", "imagehelp", "review", "restore", "filmlist", "filmundo", "mkeep", "mnext", "mdel", "mcancel", "mreview", "musicmenu", "mfmenu", "mlibrary", "chelp",
                 "impinfo"}   # a proposal's card opens in the panel it was tapped in, never as a message (2026-12-19)
# An improvement proposal's decisions: in the clean chat a toast and the Improvements list in place (2026-12-19),
# as an item's action answers, so no receipt is left in the chat.
PROPOSAL_DECISIONS = {"impok", "impno", "imprev"}
# A photo set's own actions (its sheet's buttons): refused for a set that is gone, their way on is Pictures.
PHOTO_SET_ACTIONS = {"imgok", "keep", "drop", "unkeep", "photoundo", "phundo"}
# Cards removed before acting (their own Cancel/Skip/Next buttons).
DELETE_FIRST = {"tskip"}
# Decision buttons: disabled before acting so a second tap can't repeat the decision.
ONE_SHOT = {"uadd", "tadd", "imgok", "mkeep", "cov", "rsn", "impok", "impno", "imprev",
            "pubok", "pubno", "simpub", "resend", "rerender", "promote", "requeue", "qretry", "fbcaptions", "fbcover", "ytshort", "rebook", "ytthumb",
            "newversion", "carredraw", "carspace", "carexpire", "shlive", "shnot", "shundo"}
# Of those, the ones that upload the YouTube Short once their confirmation (<run>:<token>) is taken: Post Short now and
# "Not there, post it" (the operator ruling of 2026-12-19).
SENDS_SHORT = {"ytshort", "shnot"}
# Replies that only acknowledge (the card or panel itself shows the result): a nudge that leaves on its own,
# not a message that stays (operator, 2026-10-25: "Sending ... for review again" and "Thanks, noted" stayed).
NUDGE_REPLIES = {"resend", "whytext", "requeue"}
# Of those, the notices whose only job was the button tapped: removed once it is used.
NOTICE_ACTIONS = {"resend"}
# How long a rejected run's reason card stays open for details before it leaves the chat.
REASON_CARD_MINUTES = 30
# After "Other" on a Regenerate, until how long after the Regenerate tap the new version waits for your words
# before deciding what to keep (production 2026-10-26: the words came 20 s after the tap, 7 s after the run
# began, and the script was kept unread). At least 10 s after the reason is seen.
REGEN_DETAIL_SECONDS = 90
# A tap that starts work or posts, delivered with an outage's backlog (QF-189). Telegram gives a callback no time, so
# a tap made just after the restart can arrive in the same batch: the words hold for both.
OFFLINE_TAP = ("Nothing was done: this tap came in with the backlog from while the bot was offline. "
               "Tap it again if you still want it.")
UPDATES_PER_BATCH = 100   # getUpdates' default (and largest) batch: a full one means more are waiting
CALLBACK_ANSWER_SECONDS = 8.0   # a tap's answer is retried this long (Telegram drops an unanswered query after ~15 s)
STOP_CONFIRM_SECONDS = 300  # the progress panel's Cancel run confirmation stands this long (UI-01c)
# U-09 (operator rule: confirm a long or paid Cancel job; a short free one cancels at once): a job running this long,
# or with spend recorded since it started, asks first; the question stands STOP_CONFIRM_SECONDS, like Cancel run's.
LONG_JOB_SECONDS = 60
JOB_TAPS = {"jobcancel", "jobok", "jobkeep"}
# A review whose delivery failed (the "Review not delivered" Needs-you item with Resend is open): no wait follows a card
# that is not in the chat, so there is no reminder and no "timed out" for it (QF-191/192 round 2, lander F4)
UNDELIVERED = "undelivered"
REAP_GRACE_SECONDS = 30     # a run that has just ended is left to its own process's finisher this long (UI-01c)
INTERRUPTED_ERROR = "Interrupted: the process making it ended (crash or stop) before it finished."
# Replies that replace the card they came from (text only).
EDIT_IN_PLACE = {"uadd", "tadd", "simpub", "rsn", "impok", "impno", "imprev"}

# Plain names for jobs in /jobs and progress panels (never the internal button name).
JOB_TITLES = {"ccar": "Carousel preview", "fetchimages": "Fetching images", "filmfind": "Finding archive film", "mfetch": "Finding documentary music", "caccounts": "Checking accounts",
              "ccov": "Covers", "cmusic": "Music", "cstat": "Status", "cprop": "Waiting ideas",
              "cdisc": "UNESCO marvels", "mreview": "Music review", "mlibrary": "Music library", "mkeep": "Keeping a track",
              "mdel": "Removing a track", "mnext": "Next track", "review": "Image review", "uadd": "Adding a marvel",
              "tadd": "Adding an idea", "edittext": "Editing text", "ask": "Ask", "issue": "Logging an issue",
              "status": "Status", "accounts": "Checking accounts", "discover": "UNESCO marvels",
              "propose": "Researching topic ideas", "covers": "Covers", "music": "Music", "add": "Adding a topic",
              "fbtextset": "Checking your text post", "photosubject": "Setting the subject page"}

# The screen a background job was started from, by its resource (the part before ":"): its card
# offers a way back one level, not only to the dashboard (topic research had only ← Dashboard).
JOB_PARENTS = {
    "topic-research": ("← Topic ideas", "cideas:"),
    "propose": ("← Topic ideas", "cideas:"),
    "tadd": ("← Topic ideas", "cideas:"),
    "fetchimages": ("← Pictures", "cimages:"),
    "photosubject": ("← Pictures", "cimages:"),
    "imagepick": ("← Pictures", "cimages:"),
    "mfetch": ("← Music", "cmusic:"),
    "uadd": ("← UNESCO marvels", "cdisc:"),
}


from .telegram_ui import screen_name  # noqa: E402


def refusal_screen(error: BaseException, tapped: bool = False):
    """rc86 A9: (text, buttons) for a command or a screen that raised: a refusal's own sentence, or what kind of
    failure it was (operator_jobs.failure_words), with the way home. `tapped`: a button whose topic or photo set
    names nothing here any more says that first. 🤔 is for a request that cannot be done; a temporary refusal (a
    provider overloaded for now) is a failure that passes, so it is ⚠️ (fix round 3)."""
    from .telegram_images import UnknownReference
    words = html.escape(failure_words(error)[:300])
    if tapped and isinstance(error, UnknownReference):
        return f"🤔 That is no longer here.\n{words}", [[DONE_BUTTON]]
    return ("🤔 " if final_refusal(error) else "⚠️ ") + words, [[DONE_BUTTON]]


def job_parent(resource: str) -> Optional[Dict[str, str]]:
    found = JOB_PARENTS.get((resource or "").partition(":")[0])
    return screen_button(found[1]) or {"text": found[0], "callback_data": found[1]} if found else None


# Names for screens a job can be started from, so its back button says where it goes.
# The names come from telegram_ui.SCREENS, the one table of screen names (these said "Full status", "Images",
# "Audit" and "Storyboards" after the screens were renamed: review, 2026-10-25).
SCREEN_NAMES = {"cideas", "cdisc", "cprop", "cimages", "imagepick", "cmusic", "mfmenu", "mlibrary", "creviews",
                "covers", "ccov", "qrefresh", "cstat", "caudit", "cimprove", "reviewpick"}


def screen_button(callback: Optional[str]) -> Optional[Dict[str, str]]:
    """'← <screen>' back to the exact screen (and page) a callback showed. Only the read-only screens
    named above qualify: a back button replays its callback, and replaying an action (adding a marvel,
    starting research) would repeat it. The dashboard has its own button."""
    from .telegram_ui import SCREENS
    key = (callback or "").partition(":")[0]
    return {"text": f"← {SCREENS[key][1]}", "callback_data": callback} if key in SCREEN_NAMES and key in SCREENS else None


_MASKER = SecretMasker()
# Keep-alive connections shared by every bot thread: a new TLS connection costs ~1 s, a reused one
# ~0.2 s. Sessions are per thread; the connection pool (thread-safe) is shared.
_HTTP = threading.local()
_POOL = requests.adapters.HTTPAdapter(pool_connections=2, pool_maxsize=16)
CONNECT_TIMEOUT = 6  # a stalled connect fails fast (edits retry) instead of waiting out the OS timeout


class TelegramEditUncertain(RuntimeError):
    """Telegram may have applied an edit before its reply was lost: an attempt was interrupted after it was sent,
    so a later refusal (a 429, a 400) or no answer at all does not say the message is as it was."""


class TelegramMediaEditUncertain(TelegramEditUncertain):
    """Telegram may have changed the displayed media before its reply was lost."""


# as review_panel.CHANGED_REVIEW
CHANGED_REVIEW_TEXT = "This review changed since this card was drawn, so nothing was done."


# A numeric field of a button (a run key, an item id, a page) is at most this many digits: SQLite's integers stop at
# 2**63 - 1, so a longer one overflowed before the tap was answered (QF-220).
MAX_CALLBACK_DIGITS = 18
_LONG_NUMBER = re.compile(rf"(?<![0-9A-Za-z])[0-9]{{{MAX_CALLBACK_DIGITS + 1},}}(?![0-9A-Za-z])")
OLD_BUTTON = "That button is old. Nothing was done."
# Approve counts only while the bot has been listening: after a start, or this long without an answer from Telegram,
# every Approve drawn before gets a new number (_heard_from_telegram). A long poll answers within about 25 s.
SILENCE_SECONDS = 45.0


def old_button(data: str) -> bool:
    """Whether a tap's data is no button of this release (rc92): a code it does not draw or answer
    (telegram_ui.BUTTONS), a button of a review layout that is not in use here, a reference whose record is gone
    (telegram_state.decode gives "expired:"), or a number longer than any key or id (QF-220)."""
    from .telegram_ui import BUTTONS, PANEL_KINDS
    action = data.partition(":")[0]
    if action not in BUTTONS or (action == "approve" if clean_chat() else action in PANEL_KINDS):
        return True
    # a field of digits other than 0-9 ("²", "٣"): str.isdigit() accepts it and int() then fails or misreads it
    return bool(_LONG_NUMBER.search(data)) or any(f.isdigit() and not f.isascii() for f in re.split(r"[:,|]", data))


class TelegramAdmissionFailed(RuntimeError):
    """poll_once could not record an update as taken (the database refused): the offset stays at that update, and
    the poll loop waits before fetching it again (QF-178)."""


class TelegramTransient(RuntimeError):
    """A request Telegram did not settle and may settle if asked again: the connection broke or timed out, a 5xx,
    or flood control (QF-220). Its answer is unknown, never a success."""


class _Retry(Exception):
    """_api: try the request again (flood control asked the bot to wait, and it did)."""


class TelegramRateLimited(RuntimeError):
    """Telegram's flood control on a message edit (HTTP 429), with the seconds it asked the bot to wait."""

    def __init__(self, method: str, retry_after: float, description: str = ""):
        super().__init__(f"Telegram {method} failed: HTTP 429 {description}".rstrip())
        self.retry_after = float(retry_after)


class V2CardUnavailable(ValueError):
    """A value the V2 review card shows that the run does not record: the live card is sent instead, never a
    stand-in value (UI-02)."""


# The run's notes the live card lists (_card_text), shown on the V2 card under its findings
V2_NOTE_KEYS = ("operator_copy_note", "scene_plan_note", "topic_origin_note", "fact_sheet_note", "copy_check_note",
                "subject_note", "hook_signal_note", "payoff_note", "picture_lines_note", "voice_note", "models_note",
                "music_note", "motion_note", "graphics_note", "reconstruction_note", "footage_note", "beat_image_note",
                "source_note")
V2_SCRIPT_ROOM = 1500   # characters of narration the V2 card shows; the rest is named (Edit text has it whole)


def undo_minutes() -> float:
    """A V2 card's Undo window (config.REVIEW_UNDO_MINUTES): the worker acts on its decision only after it."""
    return float(config.REVIEW_UNDO_MINUTES)


def undo_until(approval: dict[str, Any]) -> float | None:
    """When the Undo window of this decision ends (epoch seconds), or None without a decision time."""
    try:
        return datetime.fromisoformat(str(approval.get("decision_timestamp"))).timestamp() + undo_minutes() * 60
    except (TypeError, ValueError):
        return None


def _review_pair(db, run_id, mid):
    """Find the delivered pair, including an older sender interrupted before it saved the card kind."""
    if not run_id or type(mid) is not int or not hasattr(db, "get_telegram_card"):
        return None
    card_id = f"review:{run_id}"
    card = db.get_telegram_card(card_id) or {}
    pair = card.get("payload") or {}
    if card.get("card_kind") == "review_pair" and card.get("message_id") == mid and pair.get("video_mid") == mid:
        return pair
    if not hasattr(db, "_conn"):
        return None
    from .telegram_state import get, put
    import sqlite3
    try:
        mids = get(db, "review-messages", run_id)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):   # no Telegram delivery in this database
            return None
        raise
    # A rich pair put its buttons on the first message and bound BOTH IDs to the same fingerprint.
    # A legacy album or rich-to-plain fallback put its buttons on the last message.
    if not (isinstance(mids, list) and len(mids) == 2 and mids[0] == mid and type(mids[1]) is int and mids[1] != mid):
        return None
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT a.decision, c.payload FROM approvals a LEFT JOIN telegram_cards c "
                           "ON c.card_id=? AND c.card_kind='review_pair' AND c.message_id=a.telegram_message_id "
                           "WHERE a.run_id=? AND a.telegram_message_id=?", (card_id, run_id, mid)).fetchone()
        if not row or get(db, "review-messages", run_id, conn=conn) != mids:
            return None
        if row["payload"]:   # another process already recovered it
            return json.loads(row["payload"])
        shown = get(db, "review-card", f"{run_id}:{mid}", conn=conn)
        if not isinstance(shown, str) or not re.fullmatch("[0-9a-f]{64}", shown):
            return None
        if get(db, "review-card", f"{run_id}:{mids[1]}", conn=conn) != shown:
            return None
        pending = row["decision"] == "pending"
        pair = {"video_mid": mid, "card_mid": mids[1], "run_id": run_id,
                "status": "waiting" if pending else row["decision"]}
        db.put_telegram_card(card_id, config.TELEGRAM_TOPICS["reviews"], mid, "review_pair", pair, conn=conn)
        if pending and get(db, "review-need-notice", run_id, conn=conn) is None:
            put(db, "review-need-notice", run_id, {"pending": mid}, conn=conn)
    return pair


REVIEW_KIND = "review-kind"   # telegram_state: each decision message's layout ("pair" or "legacy"), written at delivery


def _legacy_layout(db, run_id, msg: dict[str, Any]) -> bool:
    """True only when this message is known to be a legacy decision card: its durable layout record says so, or (a
    card delivered before that record) it is a text card, not a video (a V2 pair's buttons are on its video)."""
    from .telegram_state import get
    try:
        kind = get(db, REVIEW_KIND, f"{run_id}:{msg.get('message_id')}")
    except Exception:  # noqa: BLE001 - no transport table or a damaged row: decided by the message itself
        kind = None
    if kind in ("pair", "legacy"):
        return kind == "legacy"
    return not any(msg.get(k) for k in ("video", "animation", "photo"))


def _legacy_keyboard(key: str, revision: int, evidence, payload: dict[str, Any], posted: dict[str, Any]) -> dict:
    """The legacy decision card's buttons. Its decisions name the revision they were delivered at, so a card bound
    again in place (a cover lock) answers only with the buttons drawn for its new revision (TG G1 review, S1-10)."""
    cut = f"{key}:{revision:x}"
    markup = {"inline_keyboard": format_responsive_keyboard([
        ([] if evidence.hold else [{"text": "🚀 Approve & Post", "callback_data": f"approve:{cut}"}])
        + [{"text": "✏️ Edit text", "callback_data": f"edit:{cut}"}],
        [{"text": "♻️ Regenerate", "callback_data": f"regen:{cut}"},
         {"text": "❌ Reject", "callback_data": f"reject:{cut}"}],
    ] + ([] if payload.get("delivery_profile") == "deep_dive_16x9"  # 9:16 covers don't fit a documentary
         else [[{"text": "🎨 Covers", "callback_data": f"ccov:{key}"}]])
      + ([[{"text": "🖼 Preview carousel", "callback_data": f"ccar:{key}"}]]
         if posted.get("carousel_at_slot") and not posted.get("carousel_held") else [])   # QF-65c: none to draw
      + [[DONE_BUTTON]])}
    if evidence.report is None:
        markup["inline_keyboard"].insert(0, [gate_recheck_button(key)])
    return markup


PAIR_JOURNAL = "review-pair-journal"   # telegram_state: a V2 pair being sent, its acknowledged message IDs
PAIR_JOURNAL_SECONDS = 300             # a journal older than this (of any process) was interrupted


REVIEW_VIDEO_KEY = "review-video:"   # the info item a review's video being made again is said by (D-05)


def review_video_notice(bot, db, run_id: str) -> Callable[[], None]:
    """What a review being sent says while its review video is made again (TG G1 F6)."""
    from . import notifications

    def notice() -> None:
        label = html.escape(db.run_label(run_id))
        notifications.say(bot.notify, f"🎞 <b>Preparing the review video</b> · {label}\n\nThe review card follows; "
                          "the bot stays usable meanwhile.", record_alert=False, transient=True, group="reviews",
                          key=REVIEW_VIDEO_KEY + run_id, run=run_id, replace=True)
    return notice


def send_prepared_review(bot, db, run: dict[str, Any], cover: Path, payload: dict[str, Any]) -> None:
    """A review sent once its review video is made again: run in a `review-video` thread, never on the thread that
    answers the chat (Edit text, the clean chat's first-start move of the reviews). A failure is said, with Resend
    for review: never a silent non-delivery (TG G1 F6, round 3b)."""
    from . import notifications
    from .telegram_state import review_video
    run_id = run["run_id"]
    try:
        video = review_video(run, on_encode=review_video_notice(bot, db, run_id))
        bot.send_approval_request(video, cover, payload, run_id)
    except Exception as e:  # noqa: BLE001 - said, with a retry
        log.warning("The review of %s was not sent: %s", run_id, e)
        resend = [{"text": "Resend for review", "callback_data": f"resend:{db.run_key(run_id)}"}]
        notifications.say(bot.notify, f"⚠️ <b>Review not sent</b> · {html.escape(db.run_label(run_id))}\n\n"
                          f"{html.escape(str(e)[:400], quote=False)}",
                          buttons=resend, group="needs", key=f"review-lost:{run_id}", run=run_id, actions=resend)


def _journal_pair(db, run_id: str, revision: int, mids: list[int] | None) -> None:
    from .telegram_state import put
    if mids is None:
        with db._conn() as conn:
            conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=?", (PAIR_JOURNAL, str(run_id)))
        return
    put(db, PAIR_JOURNAL, run_id, {"revision": revision, "mids": mids, "pid": os.getpid(), "at": time.time()})


def v2_card_decision(db: Any, run_id: str, approval: dict[str, Any]) -> bool:
    """The decision was tapped on the run's delivered V2 review pair (its video message), so its Undo applies."""
    if not str(approval.get("decided_by") or "").startswith("telegram:") or not hasattr(db, "get_telegram_card"):
        return False
    if clean_chat():
        # The clean chat's review panel (UI-01e) decides with the same Undo window: its Undo is the decided item's.
        from .review_panel import STATE
        from .telegram_state import get
        if get(db, STATE, run_id) and get(db, "review-card", f"{run_id}:{approval.get('telegram_message_id')}"):
            return True
    return _review_pair(db, run_id, approval.get("telegram_message_id")) is not None


OLD_APPROVE = {"rva", "approve"}   # Approve as earlier releases drew it: in the clean chat it opens its review
V2_ONLY_ACTIONS = {"keepit", "undoappr", "undorej", "rejres"}   # buttons only the V2 review card carries


def gate_recheck_button(key: str) -> dict[str, str]:
    return {"text": "Recheck release gate", "callback_data": f"resend:{key}"}


def _v2_review_keyboard(key: str, blocked: bool, revision: int) -> dict[str, Any]:
    """The V2 review video's decision buttons; no Approve on a version the release gate blocks (the card's rule:
    "Keep it" and an Undo rebuilt it with Approve whatever the gate said)."""
    cut = f"{key}:{revision:x}"
    return {"inline_keyboard": [
        ([] if blocked else [{"text": "🚀 Approve & post", "style": "success", "callback_data": f"approve:{cut}"}])
        + [{"text": "✏️ Edit text", "style": "primary", "callback_data": f"edit:{cut}"}],
        [{"text": "♻️ Redo with a note", "style": "primary", "callback_data": f"regen:{cut}"},
         {"text": "❌ Reject", "style": "danger", "callback_data": f"reject:{cut}"}],
        [DONE_BUTTON],
    ]}


def _v2_undo_keyboard(key: str, revision: int, decision: str, until: float | None) -> dict[str, Any]:
    action, label = ("undoappr", "↩️ Undo approval") if decision == "approved" else ("undorej", "↩️ Undo")
    button = {"text": label, "style": "primary", "callback_data": f"{action}:{key}:{revision:x}"}
    return {"inline_keyboard": [[button], [DONE_BUTTON]] if until else []}


def _v2_reason_keyboard(target: str) -> dict[str, Any]:
    """Reject's reasons on the V2 card: improve.REASONS, the one set every reason card uses (operator ruling,
    UI-01 spec), three to a row, then "← Keep it"."""
    from .improve import REASONS
    chips = [{"text": label, "callback_data": f"rejres:{target}:{code}"} for code, label in REASONS.items()]
    rows = [chips[i:i + 3] for i in range(0, len(chips), 3)]
    keep = {"text": "← Keep it", "style": "primary", "callback_data": f"keepit:{target}"}
    return {"inline_keyboard": rows + [[keep], [DONE_BUTTON]]}


def _age_anchor(run: dict[str, Any]) -> float:
    """When a run's record last changed, as epoch seconds (0 when it cannot be read: old enough)."""
    from datetime import UTC, datetime
    try:
        at = datetime.fromisoformat(str(run.get("updated_at") or ""))
    except ValueError:
        return 0.0
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp()


def _reviews_shown(buttons) -> int | None:
    """The count a dashboard's 🎬 Reviews button shows ("🎬 Reviews (2)": 2; the plain label: 0), or None when it
    has no Reviews button (D-13)."""
    for row in buttons or []:
        for b in row or []:
            if isinstance(b, dict) and b.get("callback_data") == "creviews:":
                found = re.search(r"\((\d+)\)\s*$", str(b.get("text") or ""))
                return int(found.group(1)) if found else 0
    return None


def clean_chat() -> bool:
    """Whether the clean chat (UI-01) is on. A function: _process_update imports `config` locally further down,
    so the module name is not reachable there."""
    return bool(getattr(config, "TELEGRAM_CLEAN_CHAT", False))


def plain_reason(error: Any, limit: int = 160) -> str:
    """A failure reason in plain words: no exception or outcome class name in front ("PublishFailed: ..."),
    cut at a word (control.short_reason)."""
    from .control import short_reason
    text = re.sub(r"^(?:[A-Z]\w*(?:Error|Exception|Failed|Unknown|NotConfigured)|NotConfigured):\s*", "", str(error or "").strip())
    return short_reason(text, limit) or "no reason was returned"


def _plain(text: Any) -> str:
    """HTML card text as plain rich-message text: tags removed, entities decoded."""
    return html.unescape(re.sub(r"<[^>]+>", "", str(text or ""))).strip()


def voice_overclaim_flag(run_id: str) -> str:
    """The review card's line for a run whose saved voice record says "licensed" for a voice the licence table
    does not license (QF-127: a master voiced by Azure before its tier was recorded), or ""."""
    from .config import OUTPUT_DIR
    from .voice_licence import overclaim_flag
    return overclaim_flag(_run_json(Path(OUTPUT_DIR) / str(run_id), "voice.json")) if run_id else ""


def _run_json(run_dir: Path | None, name: str) -> dict[str, Any]:
    """A run's JSON record, or {} when it is missing or unreadable."""
    try:
        data = json.loads((Path(run_dir) / name).read_text(encoding="utf-8")) if run_dir else {}
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def approval_is_dry(db: Any, run_id: str) -> bool:
    """Whether an approval of this run simulates: its card's record says so, or its frozen run mode does."""
    from . import publishable
    mode = db.get_setting("run_mode:" + run_id) if hasattr(db, "get_setting") else None
    return publishable.shown_record(db, run_id).get("posting") == "dry_run" or mode == "dry_run"


def approval_consequence(db: Any, run_id: str) -> str:
    """What an approval that has no Undo window does now, from the run's own frozen mode (QF-198): a dry run never
    promises publishing ("release check and publishing under way" was said of dry runs)."""
    from . import publishable
    if approval_is_dry(db, run_id):
        return "dry run: nothing will be posted"
    posting = publishable.shown_record(db, run_id).get("posting")
    return "release check, then it books its slot" if posting == "slot" else "release check and publishing under way"


def upload_switch_screen(switch: Any) -> tuple[str, list[list[dict[str, str]]]]:
    """Upload opened for topic B while A's upload is open (QF-218): resume A, or cancel it and start B; nothing is
    staged until one is chosen. Callbacks: A's own ref, and B's bound to A's upload id (an older tap is stale)."""
    from .telegram_images import topic_ref
    open_, new = switch.state, switch.topic
    a, b = html.escape(str(open_.get("title") or open_.get("topic"))), html.escape(str(new.get("title") or new["id"]))
    text = (f"🖼 <b>An upload for {a} is open.</b>\n\nResume it, or cancel it and start an upload for <b>{b}</b>. "
            "Nothing is staged until you choose.")
    return text, [[{"text": "▶️ Resume open upload", "callback_data": f"upload:{topic_ref(open_['topic'])}"}],
                  [{"text": "🆕 Start new upload",
                    "callback_data": f"uploadnew:{open_['id'][:8]}:{topic_ref(new['id'])}"}],
                  [{"text": "← Pictures", "callback_data": "cimages:"}, DONE_BUTTON]]


def topic_disposition(db: Any, run_id: str) -> str:
    from .control import topic_disposition as disposition   # control imports this module: imported when used
    return disposition(db, run_id)


def _disposition_actions(db: Any, run_id: str) -> list[dict[str, str]]:
    from .control import disposition_actions
    return disposition_actions(db, run_id)


def nothing_posted(db: Any, run_id: str) -> str:
    from .control import nothing_posted as claim
    return claim(db, run_id)


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def review_stills_caption(n_slides: int, *, dry: bool) -> str:
    """The review album's caption over its carousel slides: a dry run's are a preview, never "posted on approval"
    (QF-198)."""
    if dry:
        return f"Dry-run preview · the {n_slides}-slide carousel. Nothing is posted."
    return f"Also posted on approval: the {n_slides}-slide carousel"


RECEIPT_NAMES = {"instagram": "Instagram Reel", "facebook": "Facebook Reel", "youtube": "YouTube Short",
                 "youtube-video": "YouTube video"}


class PublishReceipt:
    """Consolidated in-place publication notification in topic Runs (4909): one message, edited as each
    attempted platform comes out, ending with its outcome and a single Dashboard button. It says what really
    happened (UI-02): the header is ✅ only when every attempted platform posted, ⚠️ "Posted with problems" when
    some did not, ❌ when none did; a failure is "❌ <platform>: <plain reason>"; the Short is listed only when it
    is attempted; the Runs log line names only what posted."""
    def __init__(self, bot, run_id: str, title: str, platforms: list[str] | None = None,
                 initial: dict[str, dict[str, Any]] | None = None):
        self.bot = bot
        self.run_id = run_id
        self.title = title
        self.message_id = None
        keys = list(platforms) if platforms is not None else (
            ["instagram", "facebook"] + (["youtube"] if config.YOUTUBE_SHORTS else []))
        self.platforms = {k: {"name": RECEIPT_NAMES.get(k, k), "status": "waiting" if k == "youtube" else "uploading",
                              "url": None, "error": None} for k in keys}
        for k, state in (initial or {}).items():
            if k in self.platforms:
                self.platforms[k].update(state)
        self.follow_up = ""
        self._send_or_update()

    def update_platform(self, key: str, status: str, url: Optional[str] = None, error: Optional[str] = None):
        """`status`: uploading, waiting, live, failed, unknown (sent, not confirmed), skipped (not attempted) or later
        (a Short posted private first: not public yet, and it follows by itself)."""
        if key in self.platforms:
            self.platforms[key].update(status=status, url=url, error=error)
            self._send_or_update()

    def _attempted(self) -> list[dict[str, Any]]:
        return [p for p in self.platforms.values() if p["status"] not in ("skipped", "later")]

    def finalize(self, follow_up: str = ""):
        self.follow_up = follow_up
        self._send_or_update(final=True)
        # Outcome line in Runs log (silent): only what posted is named
        live = [p["name"] for p in self._attempted() if p["status"] == "live"]
        failed = [p["name"] for p in self._attempted() if p["status"] == "failed"]
        unsure = [p["name"] for p in self._attempted() if p["status"] not in ("live", "failed")]
        title = html.escape(self.title)
        # An unconfirmed part is never called "not posted" (QF-198: "not YouTube Short" for a Short of unknown outcome)
        missed = ([f"not {_and_list(failed)}"] if failed else []) + (
            [f"{_and_list(unsure)} unconfirmed: check before retrying"] if unsure else [])
        if live and not missed:
            line = f"📮 {title} posted · {_and_list(live)}"
        elif live:
            line = f"⚠️ {title} {'posted with problems' if failed else 'partly confirmed'} · {_and_list(live)}; " + (
                "; ".join(missed))
        elif unsure:
            line = f"⚠️ {title} not confirmed · " + "; ".join(missed)
        else:
            line = f"❌ {title} not posted"
        if not config.TELEGRAM_CLEAN_CHAT:   # the clean chat has one item per episode, the receipt itself
            self.bot.notify(line, group="runs", silent=True)

    def _header(self, final: bool) -> str:
        title = f"<b>{html.escape(self.title)}</b>"
        if not final:
            return f"⚡ <b>Posting</b> · {title}"
        attempted = self._attempted()
        live = [p for p in attempted if p["status"] == "live"]
        if attempted and len(live) == len(attempted):
            return f"✅ <b>Posted</b> · {title}"
        if live and any(p["status"] == "failed" for p in attempted):
            return f"⚠️ <b>Posted with problems</b> · {title}"
        if live:   # the rest unconfirmed, never failed (QF-198)
            return f"⚠️ <b>Posted, partly unconfirmed</b> · {title}"
        if attempted and all(p["status"] == "failed" for p in attempted):
            return f"❌ <b>Not posted</b> · {title}"
        return f"⚠️ <b>Not confirmed</b> · {title}" if attempted else f"❌ <b>Not posted</b> · {title}"

    def _render_text(self, final: bool = False) -> str:
        lines = [self._header(final) + "\n"]
        for p in self.platforms.values():
            why = html.escape(plain_reason(p.get("error")))
            if p["status"] == "live" and p["url"]:
                lines.append(f"✅ {p['name']}: <a href=\"{html.escape(str(p['url']))}\">live</a>")
            elif p["status"] == "live":
                lines.append(f"✅ {p['name']}: live")
            elif p["status"] == "uploading":
                lines.append(f"⏳ {p['name']}: uploading…")
            elif p["status"] == "waiting":
                lines.append(f"◽ {p['name']}: queued")
            elif p["status"] == "failed":
                lines.append(f"❌ {p['name']}: {why}")
            elif p["status"] == "unknown":
                lines.append(f"⚠️ {p['name']}: not confirmed ({why}); check the account before posting it again")
            elif p["status"] == "skipped":
                lines.append(f"◽ {p['name']}: not attempted ({why})")
            elif p["status"] == "later":
                lines.append(f"◽ {p['name']}: {why}")
        cost_line = _payload_cost_line(getattr(self.bot, "db", None), self.run_id, None)
        if cost_line:
            lines.append(f"\n{cost_line}")
        if self.follow_up:
            lines.append(f"\n{self.follow_up}")
        return "\n".join(lines)

    def _send_or_update(self, final: bool = False):
        text = self._render_text(final=final)
        buttons = [[DONE_BUTTON]]
        if config.TELEGRAM_CLEAN_CHAT:
            # One "📮 Posted" item per episode, updated in place as each platform lands (design §10.1).
            missed = final and any(p["status"] != "live" for p in self._attempted())
            db = getattr(self.bot, "db", None)
            # A partial outcome opens its episode's Posting page, where Retry and Post Short now are (QF-198)
            episode = ([{"text": "🗓️ Posting", "callback_data": f"cpost:{db.run_key(self.run_id)}"}]
                       if missed and hasattr(db, "run_key") else [])
            name = db.run_name(self.run_id) if hasattr(db, "run_name") and db.get_run(self.run_id) else None
            self.bot.notify(text, group="runs", section="needs" if missed else "info", key=f"posted:{self.run_id}",
                            run=self.run_id, replace=True, subject=name, **({"actions": episode} if episode else {}))
            return
        if not self.message_id:
            res = self.bot.notify(text, buttons=buttons, group="runs", silent=True)
            if isinstance(res, int):
                self.message_id = res
        else:
            self.bot.edit_message_text(self.message_id, text, buttons=buttons)


def _and_list(items: list[str]) -> str:
    """'A', 'A and B', 'A, B and C'."""
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _post(url, timeout=30, **kwargs):
    session = getattr(_HTTP, "session", None)
    if session is None:
        session = _HTTP.session = requests.Session()
        session.mount("https://", _POOL)
    # Uploads keep one timeout: with a (connect, read) pair the short connect value also bounds each socket
    # write while the file is sent, which made review videos fail ("The write operation timed out").
    return session.post(url, timeout=timeout if kwargs.get("files") else (CONNECT_TIMEOUT, timeout), **kwargs)


def navigation_buttons(buttons=None, parent=None):
    """The screen's buttons plus the one navigation row: ← the parent screen (when given) and 🏠 Dashboard."""
    from .telegram_ui import with_nav
    rows = format_responsive_keyboard(buttons) if buttons else []
    return with_nav(rows, parent) if parent else (rows if any(b.get("callback_data") == "cdash:" for row in rows for b in row)
                                                  else rows + [[DONE_BUTTON]])


# The review card's budget (HTML, UTF-16 units): under telegram_pages.PAGE_ABOVE with room for a decision's
# badge, so the card and its approved/rejected form stay one formatted message (a paged card lost its
# blockquotes and its buttons failed: 2026-10-25).
CARD_PAGE_LIMIT = 3880


_HASHTAG_ONLY_LINE = re.compile(r"^(?:\s*#\w+)+\s*$")
_TRAILING_HASHTAGS = re.compile(r"(?:\s+#\w+)+\s*$")


# The rest is sent whole under the card (operator, 2026-10-28: "why can't I have all the details... we are already
# using a blockquote"): "reply /ask" asked the model to retell a list the bot already had
CARD_LIST_MORE = "the full list is in the reply under this card"
FOOTAGE_MAX_BYTES = 20 * 1024 * 1024  # the Bot API's getFile limit
FORM = "/footage topic | source: URL | licence: CC BY 4.0 | licence_url: URL"


def _capped(lines: List[str], cap: Optional[int]) -> List[str]:
    # One item past the cap is shown, not counted: "1 item: the full list is in the reply" stood in for a one-line
    # list, and as long as the line itself (production review card, 2026-10-29).
    if cap is None or len(lines) <= cap + 1:
        return lines
    if cap == 0:  # nothing shown: say how many there are, not "…and N more" under no item
        return [f"<i>{len(lines)} item{'s' if len(lines) != 1 else ''}: {CARD_LIST_MORE}</i>"]
    return lines[:cap] + [f"<i>…and {len(lines) - cap} more: {CARD_LIST_MORE}</i>"]


def listed(heading: str, items: List[str], cap: Optional[int] = None) -> str:
    """A card list the one way the card shows one: its heading in bold, then each item whole in an expandable
    blockquote (Telegram folds it), never cut to fit. `cap` (a long card): the first `cap` items, then
    "…and N more". `heading` and `items` are HTML already."""
    head = heading if "<b>" in heading else f"<b>{heading}</b>"
    body = _capped([x for x in items if x], cap)
    return head + ("\n<blockquote expandable>" + "\n".join(f"• {x}" for x in body) + "</blockquote>" if body else "")


# Freeze panel 2026-11-04 (M12 (3), operator decision): a design card's quality notes (its <graphic>.design.json, written
# by design_cards) reach the review card, so a myth card whose correction drops every specific is seen before approval
DESIGN_NOTE_TEXT = {
    "correction_drops_specifics": "the correction keeps none of its fact's figures, dates or names",
}


def design_card_notes(run_dir: Path) -> List[str]:
    """Each drawn design card's quality notes in `run_dir` (or one folder under it), as 'graphic_mythfact_01: ...'
    lines. A refused, unreadable or note-free record gives none."""
    out: List[str] = []
    try:
        found = sorted(set(run_dir.glob("graphic_*.design.json")) | set(run_dir.glob("*/graphic_*.design.json")))
    except OSError:
        return out
    for p in found:
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict) or rec.get("refused"):
            continue
        for n in rec.get("quality_notes") or []:
            out.append(f"{p.name.split('.', 1)[0]}: {DESIGN_NOTE_TEXT.get(str(n), str(n))}")
    return out


def _refusal_effect(where: str) -> str:
    """What a refused field costs on its surface, in the operator's words."""
    if where.startswith("graphic") or where == "photo callouts":
        return "so the graphic is left out of the video"
    if where.startswith("design card"):
        return "so the card is left out"
    return "so that render stopped"


def glyph_notes(run_dir: Path) -> list[str]:
    """The run's lettering notes (QF-94), from its glyph ledger (font_engine.LEDGER_NAME), each naming the surface it
    was drawn on: a field set in a fallback face because its face has no glyph for some of its characters; a field
    no bundled face can draw, and what that cost (a graphic left out); a caption word libass
    draws in a system face; and one count of the fields an emoji was removed from. A part of a field (a line, a word,
    a fitting trial: `part_of`) is shown with its field, not on its own line."""
    from .font_engine import LEDGER_NAME
    out: list[str] = []
    seen: set[tuple] = set()
    emoji: set[str] = set()
    try:
        lines = (Path(run_dir) / LEDGER_NAME).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return out
    for line in lines:
        try:
            ev = json.loads(line)
            kind, face = ev["kind"], str(ev["face"])
            # a field's lines (a credit's licence line and its "This frame" line) joined as the field reads
            text = " / ".join(" ".join(line.split()) for line in str(ev["text"]).splitlines() if line.strip())
            chars, scripts = " ".join(str(ev.get("chars") or "")), ", ".join(ev.get("scripts") or [])
            where = str(ev.get("where") or "an image (surface not named)")
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if kind == "emoji_removed":
            emoji.add(text)
            continue
        # a caption word is listed once whichever caption face measured it (9:16 Anton, upper-cased; 16:9
        # Montserrat): the note does not name the face (QF-94b)
        key = ((kind, text.casefold(), where) if kind == "caption_system_face"
               else (kind, text, face, ev.get("fallback"), where))
        if ev.get("part_of") or key in seen or about_story(ev):
            continue
        seen.add(key)
        head = where[0].upper() + where[1:]
        if kind == "fallback":
            out.append(f"{head}: \u201c{text}\u201d set in {ev.get('fallback')} ({face} has no {chars}, {scripts})")
        elif kind == "refused":
            out.append(f"{head}: \u201c{text}\u201d not drawn, {_refusal_effect(where)}: no bundled face draws "
                       f"{chars} ({scripts})")
        elif kind == "caption_system_face":
            out.append(f"{head}: \u201c{text}\u201d has {chars} ({scripts}), which no bundled face draws; libass "
                       "draws them in a system face")
    if emoji:
        out.append(f"Emoji removed from {len(emoji)} field(s) (no emoji in art)")
    return out


LAYOUT_HOLD_NAMES = {"carousel": "Instagram carousel", "carousel_fb": "Facebook carousel"}


def layout_hold_lines(holds: Any) -> list[str]:
    """Each surface held for a typography.LayoutError (payload["layout_holds"]: graphics.make_all for the graphics, the
    cover job for the covers; QF-23), as 'cover: Checked copy does not fit ...' lines."""
    out: list[str] = []
    for h in holds if isinstance(holds, list) else []:
        if about_story(h):
            continue
        if isinstance(h, dict) and h.get("deck"):
            deck = str(h["deck"])
            name = LAYOUT_HOLD_NAMES.get(deck) or ("graphic: " + deck.split("/", 1)[1] if deck.startswith("graphics/")
                                                   else deck)
            out.append(f"{name}: {h.get('error') or 'held'}")
        elif isinstance(h, dict) and h.get("surface"):   # cycle 0 round 8: a cover surface refused (main.cover_job)
            out.append(f"{h['surface']}: {h.get('reason') or 'held'}")
    return out


def figure_hedge_lines(hedges: Any) -> list[str]:
    """Each figure a surface drew with its signed hedge (payload["figure_hedges"]: visual_engine.record_hedged, lane B
    c3c), as 'cover: OVER 830 SQ MI (copy: 830 SQ MI; signed MORE THAN)' lines."""
    out: list[str] = []
    for h in hedges if isinstance(hedges, list) else []:
        if isinstance(h, dict) and h.get("surface") and h.get("drawn") and not about_story(h):
            signed = h.get("reason", "").partition("hedged (")[2].partition(")")[0]
            out.append(f"{h['surface']}: {h['drawn']} (copy: {h.get('from') or '?'}"
                       + (f"; signed {signed}" if signed else "") + ")")
    return out


def detail_messages(full_card: str, limit: int = CARD_PAGE_LIMIT) -> List[str]:
    """The card's lists whole, for the message under a card whose lists were shortened: each section with an
    expandable blockquote, in order, packed into as few messages as Telegram's limit allows (a section longer
    than one message is split between its items, each part in its own blockquote)."""
    sections = [sec for sec in full_card.split("\n\n") if "<blockquote expandable>" in sec]
    parts: List[str] = []
    for sec in sections:
        head, _, rest = sec.partition("<blockquote expandable>")
        items = rest.rsplit("</blockquote>", 1)[0].split("\n")
        chunk: List[str] = []
        for item in items:
            trial = head + "<blockquote expandable>" + "\n".join(chunk + [item]) + "</blockquote>"
            if chunk and _tg_len(trial) > limit:
                parts.append(head + "<blockquote expandable>" + "\n".join(chunk) + "</blockquote>")
                chunk = []
            chunk.append(item)
        parts.append(head + "<blockquote expandable>" + "\n".join(chunk) + "</blockquote>")
    messages: List[str] = []
    for part in parts:
        if messages and _tg_len(messages[-1] + "\n\n" + part) <= limit:
            messages[-1] += "\n\n" + part
        else:
            messages.append(part)
    return messages


def without_hashtags(text: str) -> str:
    """A caption as the review card shows it: lines of hashtags and a closing run of them taken out (the card
    lists the hashtags on their own line). A hashtag inside a sentence stays, so no sentence is cut."""
    lines = [ln for ln in (text or "").splitlines() if not _HASHTAG_ONLY_LINE.match(ln)]
    return _TRAILING_HASHTAGS.sub("", "\n".join(lines).strip()).strip()


def _one_line(text: str) -> str:
    """A posted string as one card list item, HTML-escaped: each line break shown as ⏎ (a list item is one line)."""
    return html.escape(str(text or "")).replace("\r\n", "\n").replace("\n", " ⏎ ")


# The forms of a review's slot line, longest first (_with_publish_lines takes the first of the three close forms that
# leaves the "Also posted" count its room, else the longest form that fits: QF-43, the slot line before the count):
# the close in both zones with the audience's named; in both zones; in the operator's alone; then "compact", the slot
# and the close each a weekday and a time in the operator's zone ("🗓 Slot: Sat 18:00 ABT · closes Sun 01:30"), which
# keeps the slot line on a card too full for the others (r5 review F1), never taken for the count's sake.
CLOSE_FORMS = ("whole", "zones", "operator", "compact")


def _schedule_line(posted: dict[str, Any], close: str = "whole") -> str:
    """'🗓 Slot: Tue 27 Oct 17:00 MDT · review closes Tue 27 Oct 16:40 MDT': the Reel slot an Approve books now
    (post_schedule.next_reel_slot), only when it books one (otherwise that it posts at once, or nothing on a dry
    run), and when this review closes (QF-43). `close`, one of CLOSE_FORMS: the close time as post_schedule.fmt
    states it ("whole"); both zones without the word "audience" ("zones": "00:30 ABT (01:30 EST)"); the operator's
    zone alone ("operator"). In those three the slot's own time is whole, its audience time in brackets. "compact":
    the slot and the close in the operator's zone only, each its weekday and time, the zone label said once ("Sat
    18:00 ABT · closes Sun 01:30"; a slot more than six days after the close keeps its date); a slot's anniversary
    reason is left to the review panel's whole line."""
    from . import post_schedule
    from .local_time import show
    if posted.get("error"):   # nothing was worked out: Approve posts nothing (the "Also posted" list says why)
        return ""

    def moment_of(iso: str | None) -> datetime | None:
        try:
            return datetime.fromisoformat(str(iso))
        except (TypeError, ValueError):
            return None

    def when(iso: str | None, form: str = "whole") -> str:
        moment = moment_of(iso)
        if moment is None:
            return ""
        if form == "operator":
            return show(moment, "%a %d %b %H:%M %Z")
        said = post_schedule.fmt(moment)
        return said.replace(" audience)", ")") if form == "zones" and said.endswith(" audience)") else said
    if close == "compact":
        return _compact_schedule_line(posted, moment_of(posted.get("slot")), moment_of(posted.get("closes")))
    slot = when(posted.get("slot"))
    closes = when(posted.get("closes"), close)
    if posted.get("scheduling_hold") and posted.get("posting") != "dry_run":   # QF-73: Approve cannot post it yet
        return ("🗓 <b>Waiting:</b> " + html.escape(str(posted["scheduling_hold"]))
                + (f" · <b>review closes</b> {html.escape(closes)}" if closes else "") + "\n")
    if slot and closes and slot[:10] == closes[:10]:   # the same day: its time alone ("Tue 27 Oct 16:40 MDT" -> "16:40 MDT")
        closes = closes[11:]
    line = "🗓 <b>Slot:</b> " + (html.escape(slot) if slot else "none, a dry run posts nothing"
                                 if posted.get("posting") == "dry_run" else "posted as soon as you approve")
    if slot and posted.get("slot_reason"):   # a slot days out: its anniversary (src/anniversaries.slot_reason)
        line += f" ({html.escape(str(posted['slot_reason']))})"
    # Q3: other Reels with an unreadable time are a note, never a hold on this booking
    note = f"\n⚠️ {html.escape(str(posted['booking_note']))}" if posted.get("booking_note") else ""
    return line + (f" · <b>review closes</b> {html.escape(closes)}" if closes else "") + note + "\n"


def _compact_schedule_line(posted: dict[str, Any], slot: datetime | None, closes: datetime | None) -> str:
    """_schedule_line's "compact" form: the slot and the review's close in the operator's zone, each a weekday and a
    time, the zone label once ("🗓 Slot: Sat 18:00 ABT · closes Sun 01:30"), about 40 characters, so a full card keeps
    the decision's deadline and the posting time (r5 review F1). A slot is named by its weekday alone only within the
    operator's next six days (today and the five after, each weekday once); any other keeps its date, so a slot a
    week out never reads as today (r5 re-review N1: it was measured from the close, which can be tomorrow)."""
    from .local_time import local, show
    slot_said = ""
    if slot is not None:
        far = not 0 <= (local(slot).date() - local().date()).days <= 5
        slot_said = show(slot, "%a %d %b %H:%M %Z" if far else "%a %H:%M %Z")
    held = posted.get("scheduling_hold") and posted.get("posting") != "dry_run"   # QF-73: Approve cannot post it yet
    if held:
        slot_said = ""   # the hold is said instead of a slot
    close_said = show(closes, "%a %H:%M" if slot_said else "%a %H:%M %Z") if closes is not None else ""
    tail = f" · <b>closes</b> {html.escape(close_said)}" if close_said else ""
    if held:
        return "🗓 <b>Waiting:</b> " + html.escape(str(posted["scheduling_hold"])) + tail + "\n"
    line = "🗓 <b>Slot:</b> " + (html.escape(slot_said) if slot_said else "none, a dry run posts nothing"
                                 if posted.get("posting") == "dry_run" else "posted as soon as you approve")
    note = f"\n⚠️ {html.escape(str(posted['booking_note']))}" if posted.get("booking_note") else ""
    return line + tail + note + "\n"


def _posted_hashtags_line(posted: dict[str, Any]) -> str:
    """The hashtags posted (the topic's candidate list decides)."""
    tags = posted.get("hashtags") or []
    line = f"<b>Hashtags:</b> {html.escape(' '.join(tags))}" if tags else "<b>Hashtags:</b> none (none is on this topic's list)"
    return line   # the written ones left out are in the "Also posted" list (_also_posted)


def _changed_lines(shown: str, posted: str) -> str:
    """`posted` said as its changes to `shown` ("“old” → “new”" per changed line), or "" when that is not shorter
    than `posted` itself. Exact: every other line of `posted` is the same line of `shown`."""
    import difflib
    a, b = shown.splitlines(), posted.splitlines()
    parts: list[str] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        old, new = " ⏎ ".join(a[i1:i2]), " ⏎ ".join(b[j1:j2])
        parts.append(f"“{old}” → “{new}”" if old and new else f"without “{old}”" if old else f"with “{new}” added")
    said = "; ".join(parts)
    return said if parts and len(said) < len(posted) else ""


def _as_changes(caption: str, text: str) -> str:
    """How a platform's own text (platform_copy) differs from the caption the card shows: "reordered to open with
    “...”" when it holds the same lines (or sentences) in another order and opens on another, "reordered: the same
    first line, then “...”" when it opens on the same one (Facebook keeps the hook first, item (18)), else its changed
    lines (_changed_lines), else ""."""
    from collections import Counter

    def moved(own: list[str], shown: list[str]) -> str:
        i = next((k for k, (a, b) in enumerate(zip(own, shown, strict=False)) if a != b), 0)
        return (f"reordered to open with “{own[0]}”" if i == 0
                else f"reordered: the same first line, then “{own[i]}”")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    shown = [ln.strip() for ln in caption.splitlines() if ln.strip()]
    if lines and Counter(lines) == Counter(shown):
        return moved(lines, shown)

    def split(t: str) -> list[str]:
        return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", t) if s.strip()]
    if lines and Counter(split(text)) == Counter(split(caption)):
        return moved(split(text), split(caption))
    changes = _changed_lines(caption, text)
    return f"with {changes}" if changes else ""


TIKTOK_PRIVACY_WORDS = {"SELF_ONLY": "private, only the account sees it",
                        "MUTUAL_FOLLOW_FRIENDS": "friends only", "FOLLOWER_OF_CREATOR": "followers only",
                        "PUBLIC_TO_EVERYONE": "public"}


def _tiktok_item(tiktok: dict[str, Any], label: Any, text: str) -> str:
    """The card's TikTok item (QF-152): when it posts, who sees it, its AI label and its caption word for word."""
    minutes = int(tiktok.get("offset_minutes") or 0)
    after = f"{minutes // 60} h" if minutes and minutes % 60 == 0 else f"{minutes} min"
    privacy = str(tiktok.get("privacy_level") or "")
    ai = "on" if not isinstance(label, dict) or label.get("on", True) else "off"
    who, caption = html.escape(TIKTOK_PRIVACY_WORDS.get(privacy, privacy)), _one_line(text)
    return f"TikTok, {after} after the Reel once it has posted ({who}; AI label {ai}), caption word for word: {caption}"


SHORT_LABELS = (("reel.facebook_caption", "Facebook Reel"), ("reel.caption", "Instagram Reel"),
                ("short.description", "YouTube Short"), ("tiktok.caption", "TikTok"),
                ("carousel.facebook", "Facebook gallery"), ("carousel.instagram", "Instagram carousel"))


def short_caption_lines(posted: dict[str, Any]) -> list[str]:
    """What the card says of the post's short captions (rc91, publishable.short_copy): each text whole with its length
    against its limit, the credits page, and when the full credits below go out instead. [] while no page is set up."""
    from .short_caption import limit_of
    short = posted.get("short_copy")
    if not isinstance(short, dict):
        return []
    if not isinstance(short.get("copy"), dict):
        return [f"Short captions: not for this episode, because {short.get('problem') or 'they could not be written'}. "
                "The captions with the full credits are posted."]
    copy, lengths, over = short["copy"], short.get("lengths") or {}, short.get("over") or []
    lines = ["Short captions: these are posted when the credits page is live and holds every credit at that moment. If "
             "it is not, the captions with the full credits, listed after them, are posted instead."]
    lines.append(f"Credits page: {short.get('address')}" + ("" if short.get("line") else
                                                          " (no photo or music here asks for a credit line)"))
    for label, name in SHORT_LABELS:
        if label not in copy or (label == "short.description" and not posted.get("shorts")):
            continue
        n, most = int(lengths.get(label) or 0), limit_of(label)
        note = (f": {n - most} over. Its whole sentences and the names its licences need do not fit, and they win over "
                "the limit; Edit text can shorten the caption" if label in over else "")
        deck = ", with the longest credit line its photos can need; the line is written for the slides shown" \
            if label.startswith("carousel.") else ""
        lines.append(f"{name}, caption {n} of {most}{note}{deck}\n{copy[label]}")
    if short.get("carousel_problem"):
        lines.append(f"The carousel and the gallery are posted with their full credits: {short['carousel_problem']}")
    return lines


def _also_posted(posted: dict[str, Any], copy: dict[str, str], short_captions: bool = True) -> list[str]:
    """Every other string Approve posts, word for word, as card list items (QF-43): the Facebook Reel title, the
    YouTube Short's title, description and tags (a documentary: its YouTube title, description and tags), the
    carousel caption as Facebook's photo grid carries it, and each slide's alt text. A string the card already shows
    (the title, the caption, the carousel caption) is named, not repeated; one that differs from it only in a few
    lines is said as those lines' changes. `short_captions`: with the short captions first (short_caption_lines), for
    a card that does not show them itself."""
    e = html.escape
    if posted.get("error"):
        return [f"<i>could not be worked out ({e(str(posted['error'])[:200])}): Approve will not post</i>"]
    if posted.get("documentary"):
        return [f"YouTube title: {_one_line(copy.get('youtube.title'))}",
                f"YouTube description: {_one_line(copy.get('youtube.description'))}",
                f"YouTube tags: {_one_line(copy.get('youtube.tags') or 'none')}"]
    title, caption = copy.get("reel.title", ""), copy.get("reel.caption", "")
    tags = ", ".join(t.lstrip("#") for t in posted.get("hashtags") or [])
    short = []
    short.append("the title above" if copy.get("short.title") == title else f"title {_one_line(copy.get('short.title'))}")
    description = copy.get("short.description", "")
    changes = _as_changes(caption, description) if description != caption else ""
    short.append("the caption above" if description == caption else f"the caption above {e(changes)}" if changes
                 else f"description {_one_line(description)}")
    short.append("the hashtags as tags" if copy.get("short.tags", "") == tags
                 else f"tags {_one_line(copy.get('short.tags') or 'none')}")
    pinned = copy.get("short.first_comment", "")   # its own first comment (platform_copy, round 2)
    if pinned:
        short.append("the first comment above" if pinned == copy.get("reel.first_comment")
                     else f"first comment {_one_line(pinned)}")
    if posted.get("shorts") and config.SHORTS_PRIVATE_FIRST:
        short.append("uploaded early as private, it goes public after the Reel posts")
    off = "" if posted.get("shorts") else " (not posted: YouTube Shorts are turned off)"
    # The first item is the one the card keeps when its room is short (_card_text): the YouTube Short when it is
    # posted; while YOUTUBE_SHORTS is off it is not, and goes last.
    # Facebook's text is its own (platform_copy: no two platforms receive identical text), said as its changes
    fb = copy.get("reel.facebook_caption", caption)
    fb_changes = _as_changes(caption, fb) if fb != caption else ""
    # the card's title and caption are the Facebook Reel's when its text is the caption (_card_text)
    items = ["Facebook Reel: the title and the caption above" if fb == caption
             else f"Facebook Reel: the title above, and the caption above {e(fb_changes)}" if fb_changes
             else f"Facebook Reel: the title above, and the text {_one_line(fb)}"]
    items.insert(0 if posted.get("shorts") else 1, f"YouTube Short{off}: " + ", ".join(short))
    # review REL-BAIT S1: a sentence the safe removal took out before posting is named, never removed silently
    for gone in reversed(posted.get("copy_removed") or []):
        items.insert(0, f"Removed before posting from the {e(str(gone.get('field', 'text')))}: "
                        f"“{e(str(gone.get('text', '')))}” ({e(str(gone.get('why', '')))})")
    for held in posted.get("copy_held") or []:   # release bait check and caption variation (2026-12-05)
        items.insert(0, "⚠️ " + e(str(held)))
    if short_captions:
        items[:0] = [_one_line(said) for said in short_caption_lines(posted)]
    # review REL-BAIT S2 (QF-43: every posted string word for word): each platform's own text whole, after the summary
    if fb != caption:
        items.append(f"Facebook Reel text, word for word: {_one_line(fb)}")
    if description and description != caption and posted.get("shorts"):
        items.append(f"YouTube Short description, word for word: {_one_line(description)}")
    tiktok = posted.get("tiktok")
    if isinstance(tiktok, dict) and copy.get("tiktok.caption"):   # QF-152: the cross-post Approve books, word for word
        items.append(_tiktok_item(tiktok, posted.get("ai_label"), copy["tiktok.caption"]))
    if posted.get("carousel_held"):   # QF-65c: its plan cannot make a deck; Approve books it held, never posted
        items.append("Carousel (Instagram and Facebook), its caption and slides: not posted, held when you approve: "
                     + e(str(posted["carousel_held"])))
    elif "carousel.facebook" in copy:
        ig, fb = copy.get("carousel.instagram", ""), copy["carousel.facebook"]
        above = "the carousel caption above"
        if not posted.get("carousel_own", True):   # no carousel caption of its own: the card shows none (_card_text)
            changes = _changed_lines(caption, ig)
            items.append("Instagram carousel caption: " + (
                "the caption above" if ig == caption else f"the caption above with {e(changes)}" if changes
                else _one_line(ig)) + ", then the photo credit lines")
            above = "the Instagram carousel caption"
        changes = _changed_lines(ig, fb)
        items.append("Facebook carousel caption: " + (
            above if fb == ig else f"{above} with {e(changes)}" if changes
            else _one_line(fb)) + ", then the photo credit lines")
    for label in sorted((k for k in copy if k.startswith("alt.")), key=lambda k: (k.split(".")[1] != "instagram",
                                                                                  int(k.rsplit(".", 1)[1]))):
        _, platform, n = label.split(".")
        twin = copy.get(f"alt.instagram.{n}")
        if platform == "facebook" and copy[label] == twin:
            continue
        items.append(f"Alt text, slide {n} ({platform.capitalize()}): {_one_line(copy[label])}")
    if posted.get("carousel_at_slot") and not posted.get("carousel_held"):   # QF-81: drawn on demand or at its slot
        items.append("Carousel slides and their alt text: drawn from this run's photos and carousel cards when you "
                     "tap 🖼 Preview carousel or when it takes its carousel slot, and checked before they post")
    if posted.get("dropped"):
        items.append(f"Hashtags not posted (not on this topic's list): {e(' '.join(posted['dropped']))}")
    return items


def _tg_len(text: str) -> int:
    """Length as Telegram counts it (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def _video_dimensions(path) -> Dict[str, int]:
    """width, height and duration for an uploaded video, so Telegram shows its real shape."""
    import subprocess
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height:format=duration", "-of", "json", str(path)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        info = json.loads(out.stdout or "{}")
        stream = (info.get("streams") or [{}])[0]
        dims = {"width": int(stream["width"]), "height": int(stream["height"])}
        dims["duration"] = int(round(float((info.get("format") or {}).get("duration", 0))))
        return dims
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return {}


OUTCOME_CAUSE_CHARS = 60   # the reason an outcome line names, cut at a word (the item has it whole)


def _outcome_cause(outage: str, error: str) -> str:
    """The few words an outcome line gives for the stop: "Gemini unavailable" for an outage ("Gemini and Claude were
    unavailable"), else the failure's reason cut short."""
    if outage:
        return re.sub(r"\s+(?:was|were)\s+unavailable$", " unavailable", outage.strip())
    from .control import short_reason
    return short_reason(str(error or "").splitlines()[0] if error else "", OUTCOME_CAUSE_CHARS)


def outcome_line(title: str, step: int | None, cancelled: bool = False, cause: str = "") -> str:
    """A finished progress panel's one line (L-4, design telegram-two-card-2026-10-29 §2 Runs): "❌ The Nazca Lines
    stopped at step 1/5: Gemini unavailable · see Notifications", "⏹ The Nazca Lines cancelled at step 3/5 · see
    Notifications". No item number: it goes stale as items arrive (RC-LLMFAIL Q6). HTML-escaped; without a known
    step, that part is left out."""
    at = f" at step {step}/{len(PROGRESS_STEPS)}" if step else ""
    where = " · see Notifications"
    if cancelled:
        return f"⏹ <b>{html.escape(title)}</b> cancelled{at}{where}"
    because = f": {html.escape(cause)}" if cause else ""
    return f"❌ <b>{html.escape(title)}</b> stopped{at}{because}{where}"


def _second_check_line(second: Optional[Dict[str, Any]]) -> str:
    if not second:
        return ""
    name = re.search(r"^\[([^\]]+)\]", second.get("summary", ""))
    who = f" by {name.group(1)}" if name else ""
    if second.get("status") == "pass":
        return f"✅ Second check{html.escape(who)}: passed ({second.get('confidence', 0)}% of {len(second.get('audits', []))} claims)\n"
    return "⚠️ Second check: unavailable (first check only)\n"


CREDIT_CARD_CLIP = 60     # a credit that is not a photo's, on a card with no room left (QF-42)
CREDIT_CARD_TITLE = 32    # a photo credit's title in its short form on a long card (QF-42)
CREDITS_HEAD = "📷 <b>Credits posted with the captions:</b>"
CREDITS_UNLISTED = "📷 <b>Credits:</b>"  # the count alone, on a card the findings fill (shortened first)
CARD_CAPTION_ROOM = 400   # the caption text the credits leave room for before they are shortened
CAPTION_TOO_LONG = "<i>(too long for this card: see Edit)</i>"
ALSO_HEAD = "📤 <b>Also posted, word for word</b>"   # what else Approve posts (QF-43)
ALSO_SHORT = "📤 <b>Also posted:</b>"                # its one-line count, in the room a decision's badge keeps
AI_HEAD = "🤖 <b>AI transparency:</b>"                 # whether the post carries the AI label, and why (QF-65a)
_CARD_BLOCK_END = "</blockquote>\n"


def _ai_label_line(posted: Any, brief: bool = False) -> str:
    """The card's AI-label line from its record (publishable.card_record, QF-65a), whole or `brief` (whether the
    label is on and its first reason); "" for a record without the assessment."""
    if not isinstance(posted, dict):
        return ""
    from .ai_label import card_line
    text = card_line(posted.get("ai_label"), documentary=bool(posted.get("documentary")),
                     # QF-81: a carousel drawn at its slot is labelled from its slides there (the slot's alert names
                     # a Facebook hold), whatever pictures an earlier release's card assessed
                     photos=None if posted.get("carousel_at_slot") else posted.get("ai_label_photos"), brief=brief)
    return f"{AI_HEAD} {html.escape(text)}" if text else ""


def _said_once(card: str) -> str:
    """Where the rest of a shortened list is, said once: each shortened list repeated it (production review card,
    2026-10-29). The card's room is measured on this form, the one sent (QF-42)."""
    first, sep, rest = card.partition(f": {CARD_LIST_MORE}")
    return first + sep + rest.replace(f": {CARD_LIST_MORE}", "")


def _with_publish_lines(card: str, posted: dict[str, Any], limit: int, reserve: int, shift: int = 0) -> str:
    """The fitted review card (QF-42's fit, unchanged) with what else Approve posts and when (QF-43), each only in
    room the card leaves, so neither costs the narration, a caption or a finding anything (review of QF-43 on 30
    real cards: laid out with the card, they cut narration and dropped captions' "see Edit" lines):
    - the "Also posted, word for word" list after the copy's folded section, in the longest form within `limit`
      (whole; its first items and "…and N more"; its count): the reply under the card has it whole
      (needs_publish_reply);
    - on the card waiting for a decision only (`reserve` 0), in the room CARD_PAGE_LIMIT keeps for a decision's
      badge: the slot line under the title (its close shortened, CLOSE_FORMS, where only that leaves the count room;
      the compact form where no other fits), then (when no form of the list fit) the list's count. The card stays
      one message under telegram_pages.PAGE_ABOVE; the decided card, rebuilt with its badge, has neither (its
      receipt says what was booked). A card the findings already push past that keeps them in the reply.
    - the AI-label line (QF-65a) under the title, on every card with the record: brief (the label and its first
      reason) in the room the fit gives up for it (_ai_layout, ai_line_room), then whole once everything
      else is laid out when the room left takes it; the reply under the card has it whole otherwise."""
    from .telegram_pages import PAGE_ABOVE
    also = _also_posted(posted, posted.get("copy") or {})
    ai_whole, ai_brief = _ai_label_line(posted), _ai_label_line(posted, brief=True)
    # `shift`: the room the fit freed beyond the AI line's own (TelegramApprovalBot._ai_layout); the slot
    # line and the "Also posted" list or count are laid out in the room they had without the line.
    page_cap, list_cap = PAGE_ABOVE - shift, limit - shift

    with_ai = _under_title

    def whole_ai(text: str, room: int) -> str:
        """The brief AI line swapped for the whole one when the room takes it."""
        trial = text.replace(ai_brief + "\n", ai_whole + "\n", 1) if ai_brief and ai_whole != ai_brief else text
        return trial if _tg_len(trial) <= room else text

    card = with_ai(card, ai_brief)

    def with_list(text: str, cap: int | None) -> str:
        head = text.find("<b>Narration and timings:</b>")
        at = text.find(_CARD_BLOCK_END, head) if head >= 0 else -1
        if not also or at < 0:
            return text
        at += len(_CARD_BLOCK_END)
        section = (listed(ALSO_HEAD, also, cap) if cap is None or cap >= 0   # -1: its count on one line
                   else f"{ALSO_SHORT} <i>{len(also)} item{'s' if len(also) != 1 else ''} in the reply</i>")
        return _said_once(text[:at] + "\n" + section + "\n" + text[at:])

    listed_ = False
    for k in (None, *range(len(also) - 2, -1, -1)):
        trial = with_list(card, k)
        if trial != card and _tg_len(trial) <= list_cap:
            card, listed_ = trial, True
            break
    if reserve > 0:
        return whole_ai(card, limit)
    pin = card.find("📌 <b>")
    title = card.find("\n", pin) if pin >= 0 else -1
    if title >= 0 and _schedule_line(posted):
        def slotted(line: str) -> str:
            return card[:title + 1] + line + card[title + 1:]

        def counted(text: str) -> bool:   # the "Also posted" count still fits under the slot line
            return listed_ or not also or _tg_len(with_list(text, -1)) <= page_cap
        # The longest form that leaves the count its room (r5, 2026-12-19): the close's audience time gains a weekday,
        # and from 18Z in production's zone the close keeps its full date beside a booked slot, which cost a full card
        # its count (r4 last review F1-1). Both zones are kept whenever dropping "audience" is enough (F1-2). When no
        # form leaves the count room, QF-43's order holds: the slot line (the review's deadline and the posting time,
        # what the decision needs) stays on the card in the longest form that fits, and the count, which only points
        # at the reply, yields (r5 review F1). Only a card with no room for even the compact form sends the slot line
        # in the reply (needs_publish_reply).
        # The compact form is that last resort only: it is never taken to make room for the count, which would trade
        # the close's date and audience time for a pointer to the reply.
        fitting = [(form, t) for form, t in ((form, slotted(_schedule_line(posted, form))) for form in CLOSE_FORMS)
                   if _tg_len(t) <= page_cap]
        trial = next((t for form, t in fitting if form != "compact" and counted(t)),
                     fitting[0][1] if fitting else None)
        if trial is not None:
            card = trial
    if not listed_ and also:
        for trial in (with_list(card, 0), with_list(card, -1)):
            if trial != card and _tg_len(trial) <= page_cap:
                card = trial
                break
    return whole_ai(card, PAGE_ABOVE)


def _under_title(card: str, line: str) -> str:
    """The card with `line` (the AI-label line, QF-65a) under its title; unchanged without a line or a title."""
    pin = card.find("📌 <b>")
    at = card.find("\n", pin) if pin >= 0 else -1
    if not line or at < 0:
        return card
    return card[:at + 1] + line + "\n" + card[at + 1:]


def _payload_cost_line(db: Any, run_id: str, script_payload: dict[str, Any] | None) -> str:
    """Resolve the run's one-line cost summary once, preferring a precomputed payload field."""
    if isinstance(script_payload, dict) and "_run_cost_line" in script_payload:
        return str(script_payload.get("_run_cost_line") or "").strip()
    if db is None or not run_id:
        return ""
    try:
        from .run_cost import format_run_cost_line

        return format_run_cost_line(db, run_id)
    except Exception:
        return ""


def _publish_lines_shown(card: str) -> tuple[str, str]:
    """What a card shows of Approve's lines (QF-43): its slot line and its "Also posted" section, as text."""
    slot = next((ln for ln in card.splitlines() if ln.startswith("🗓 <b>Slot:</b>")), "")
    at = card.find("📤 <b>Also posted")
    if at < 0:
        return slot, ""
    end = card.find("</blockquote>", at) if card.startswith(ALSO_HEAD, at) else card.find("\n", at)
    return slot, card[at:end if end >= 0 else len(card)]


def _captions_named(card: str) -> int:
    """How many captions a review card names: their text, or where to read it (QF-42)."""
    return sum(card.count(f"<b>{label}:</b>") for label in ("Caption", "Carousel caption"))


def _qf42_kept(card: str, reference: str, previews: bool = True) -> bool:
    """Whether a fitted card keeps what QF-42's fit keeps on `reference` (the card without the AI-label line): the
    narration whole if it was, every caption named, the credits' own lines, and (`previews`) each caption preview."""
    return (("[shortened:" not in card or "[shortened:" in reference)
            and _captions_named(card) >= _captions_named(reference)
            and (CREDITS_UNLISTED not in card or CREDITS_UNLISTED in reference)
            and (not previews or _caption_previews(card) >= _caption_previews(reference)))


def _without_ai_line(card: str) -> str:
    """The card without its AI-label line (QF-65a), for comparing what else it shows."""
    return re.sub(r"(?m)^" + re.escape(AI_HEAD) + r"[^\n]*\n", "", card, count=1)


def ai_line_room(posted: Any) -> int:
    """The room the card's brief AI-label line takes (QF-65a): kept out of the fit, so the line is always on the card
    and the narration, captions, findings and the other publish lines are laid out in what is left. 0 without one."""
    line = _ai_label_line(posted, brief=True)
    return _tg_len(line) + 1 if line else 0


def needs_publish_reply(card: str, posted: Any) -> bool:
    """Whether the reply under the card must carry what Approve posts: the card shows the "Also posted" list only in
    part, or not at all, or no form of the slot line (_with_publish_lines, slot_shown)."""
    if not isinstance(posted, dict):
        return False
    also = _also_posted(posted, posted.get("copy") or {})
    ai = _ai_label_line(posted)   # QF-65a: a card showing the brief AI line has the whole one in the reply
    return (bool(also and listed(ALSO_HEAD, also) not in card) or not slot_shown(card, posted)
            or bool(ai and ai not in card))


def slot_shown(card: str, posted: dict[str, Any]) -> bool:
    """Whether the card states the slot line in any of its forms (CLOSE_FORMS), or has none to state. The reply under
    the card carries the whole line only when no form is on the card, so it never repeats it (r5 review F5)."""
    if not _schedule_line(posted):
        return True
    return any(_schedule_line(posted, form) in card for form in CLOSE_FORMS)


def _caption_previews(card: str) -> int:
    """How many captions a review card shows some text of: on it, and not only where to read it (QF-42)."""
    return sum(f"<b>{label}:</b>" in card for label in ("Caption", "Carousel caption")) - card.count(CAPTION_TOO_LONG)


def _credit_card_line(line: str, form: int) -> str:
    """A caption credit line as a long review card lists it (QF-42): whole (form 0); a photo credit
    ("📷 author | title | licence | source | licence URL") without its two links (1), as author and title cut to
    CREDIT_CARD_TITLE (2), or the author alone (3). Any other credit line (music, footage, the share-alike notice)
    is whole, cut to CREDIT_CARD_CLIP characters in form 3. A compact line (QF-126b, one licence's photos) is whole
    (0), its licence, authors and titles without the links (1), with the titles cut (2), or the licence and each
    author with a count (3)."""
    from .control import clip_words
    from .credits import compact_credit_works
    works = compact_credit_works(line)
    if works:   # QF-126b: one line for a licence's photos; shortened the same way, every photo still named
        if not form:
            return line
        by_author: dict[str, list[str]] = {}
        for author, title, *_ in works:
            title = title.removeprefix("File:")
            by_author.setdefault(author, []).append(title if form == 1 else clip_words(title, CREDIT_CARD_TITLE))
        return "📷 " + " · ".join([works[0][2]] + [
            f"{author}: {'; '.join(titles)}" if form < 3 else author + (f" (×{len(titles)})" if len(titles) > 1 else "")
            for author, titles in by_author.items()])
    fields = [f.strip() for f in line.removeprefix("📷").split(" | ")] if line.startswith("📷") else []
    if len(fields) != 5:
        return line if form < 3 else clip_words(line, CREDIT_CARD_CLIP)
    author, title, licence = fields[0], fields[1].removeprefix("File:"), fields[2]
    return line if not form else "📷 " + " · ".join(
        [author, title, licence] if form == 1 else [author, clip_words(title, CREDIT_CARD_TITLE)] if form == 2
        else [author])


def _clip_copy(text: str, limit: int) -> str:
    """Public copy shortened at a word for the review card, saying where the whole of it is."""
    from .control import clip_words
    text = (text or "").strip()
    return text if len(text) <= limit else clip_words(text, limit) + " (full text: Edit)"


def safe_html_truncate(html_str: str, max_chars: int = 4000) -> str:
    """`html_str` cut to `max_chars` characters as Telegram counts them (after its tags are parsed, in UTF-16
    units), between tags and entities, with its open tags closed (QF-216: counting the raw HTML cut a 1,088-character
    caption that Telegram would have shown whole, and a raw slice broke its markup)."""
    from .telegram_pages import truncate
    return truncate(html_str, max_chars)


def format_responsive_keyboard(buttons: Optional[Any], max_per_row: int = 2, max_btn_len: int = 16) -> List[List[Dict[str, str]]]:
    """
    Transforms any flat list or nested list of inline buttons into an ergonomically
    responsive grid optimized for all screen sizes (smartphones, tablets, and desktop).
    - Buttons with text > max_btn_len receive their own full-width row (100% width).
    - Shorter buttons are paired in rows of at most max_per_row (default 2).
    - Eliminates cramped 3-4 button rows that truncate titles on mobile devices.
    """
    if not buttons:
        return []

    # If already a list of rows, process row by row
    if isinstance(buttons, list) and buttons and isinstance(buttons[0], list):
        out_rows: List[List[Dict[str, str]]] = []
        for row in buttons:
            if not isinstance(row, list):
                continue
            if len(row) == 1 or (len(row) <= 5 and all(str(b.get("text", "")).strip() in PAGER_ICONS or str(b.get("text", "")).isdigit() for b in row if isinstance(b, dict))):
                out_rows.append(row)  # one button, or a pager/number row (⏮ ◀ ▶ ⏭, 1 2 3 4) that fits any screen
                continue
            cur: List[Dict[str, str]] = []
            for btn in row:
                if not isinstance(btn, dict):
                    continue
                text = str(btn.get("text", "")).strip()
                if len(text) > max_btn_len:
                    if cur:
                        out_rows.append(cur)
                        cur = []
                    out_rows.append([btn])
                else:
                    cur.append(btn)
                    if len(cur) >= max_per_row:
                        out_rows.append(cur)
                        cur = []
            if cur:
                out_rows.append(cur)
        return out_rows

    # Flat list: pack up to max_per_row per row, isolating long buttons
    flat = [b for b in buttons if isinstance(b, dict)] if isinstance(buttons, list) else []
    out_rows: List[List[Dict[str, str]]] = []
    cur: List[Dict[str, str]] = []
    for btn in flat:
        text = str(btn.get("text", "")).strip()
        if len(text) > max_btn_len:
            if cur:
                out_rows.append(cur)
                cur = []
            out_rows.append([btn])
        else:
            cur.append(btn)
            if len(cur) >= max_per_row:
                out_rows.append(cur)
                cur = []
    if cur:
        out_rows.append(cur)
    return out_rows


def scene_strip(video: Path, out: Path, frames: int = 12, cols: int = 6) -> Optional[Path]:
    """One frame every few seconds of the review video, tiled with timestamps, so picture choices
    can be judged at a glance. None if ffmpeg can't read the video."""
    import subprocess
    from PIL import Image, ImageDraw
    try:
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                                   capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=30, check=True).stdout.strip())
    except (subprocess.SubprocessError, ValueError, OSError):
        return None
    tile_w, tiles = 270, []
    for k in range(frames):
        t = dur * (k + 0.5) / frames
        frame = out.with_name(f"_strip_{k:02d}.jpg")
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                            "-vf", f"scale={tile_w}:-2", str(frame)], timeout=60, check=True)
            with Image.open(frame) as im:
                tiles.append((t, im.convert("RGB")))
        except (subprocess.SubprocessError, OSError):
            continue
        finally:
            frame.unlink(missing_ok=True)
    if not tiles:
        return None
    tile_h = tiles[0][1].height
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tile_w, rows * tile_h), (12, 12, 14))
    d = ImageDraw.Draw(sheet)
    for k, (t, im) in enumerate(tiles):
        x, y = (k % cols) * tile_w, (k // cols) * tile_h
        sheet.paste(im, (x, y))
        d.rectangle([x, y, x + 64, y + 26], fill=(0, 0, 0))
        d.text((x + 6, y + 6), f"{int(t // 60)}:{int(t % 60):02d}", fill=(255, 215, 0))
    sheet.save(out, quality=85)
    return out



def _minutes(seconds: float) -> str:
    return f"~{int(round(seconds / 60))} min" if seconds >= 90 else "about a minute" if seconds >= 30 else "under a minute"


# What happens between one progress report and the next (main.py reports a step when the one before
# it is done). The old names were one step behind: "Mastering narration voiceover" stayed on screen
# while the pictures were prepared, a reused voiceover having taken 0.08 s (2026-10-24).
PROGRESS_STEPS = [
    "Script, fact check & voiceover",
    "Music & photos",
    "Graphics, scene plan, motion & render",
    "Quality checks",
    "Review package",
]


# Each step's usual share of a run, measured on 8 complete runs (2026-10-24): the script stage and the
# render dominate, the checks and the review package take a minute. Used until this install has
# recorded its own step lengths; a flat 20% a step put the bar at 60% with most of the work still to do.
STEP_SHARES = [0.33, 0.19, 0.44, 0.02, 0.02]


def step_seconds(db, total: int, typical: Optional[float], content_format: str = "reel") -> Optional[List[float]]:
    """How long each step usually takes in this format: this install's recorded medians for it, else (a Reel) the
    measured shares of its usual run length (None when neither is known). STEP_SHARES were measured on Reels; a 16:9
    documentary's steps are its own (rc84 item 3), so it waits for its own record."""
    fmt = (content_format or "reel").strip().lower().replace("-", "_")
    recorded = db.typical_step_seconds(total, fmt) if hasattr(db, "typical_step_seconds") else None
    if recorded:
        return recorded
    if typical and total == len(STEP_SHARES) and fmt == "reel":
        return [share * typical for share in STEP_SHARES]
    return None


def run_format(db, run_id: str | None) -> str:
    """The run's content format ("reel" when it is unknown)."""
    try:
        run = db.get_run(run_id) if run_id and hasattr(db, "get_run") else None
    except Exception:  # noqa: BLE001 - an estimate never fails a card
        run = None
    return str((run or {}).get("content_format") or "reel")


TRANSPORT_SIGNS = ("timed out", "timeout", "502", "503", "504", "bad gateway", "connection", "remotedisconnected",
                   "max retries", "rate-limited", "temporarily unavailable", "name resolution")


def transport_error(error: BaseException) -> bool:
    """A failure of the connection to Telegram rather than of our request: a long poll that timed out, a
    gateway error, a dropped connection. Expected now and then; retried quietly."""
    if isinstance(error, TelegramAdmissionFailed):   # retried quietly, with the same growing wait
        return True
    text = str(error).lower()
    return any(sign in text for sign in TRANSPORT_SIGNS)


def progress_figures(step: int, total: int, elapsed: float, typical: Optional[float],
                     step_elapsed: Optional[float] = None, typical_steps: Optional[List[float]] = None) -> tuple:
    """Bar, percent and time left for a run on step `step` of `total` (1-based, the step in progress).

    With per-step history (typical_steps: how long each step usually takes), progress is weighted by
    those lengths and grows within a step, and time left is what remains of this step plus the usual
    length of the later ones. A step running past its usual length says so rather than counting down
    (2026-10-23: a slow fact check showed "under a minute" left with four steps still to go).
    Without it, only the whole-run length of recent runs is known: the bar counts finished steps and a
    run past that length says it is running long. With no history at all it says so."""
    done = max(0, min(total, step - 1))
    if typical_steps and len(typical_steps) == total and sum(typical_steps) > 0 and step_elapsed is not None:
        current = typical_steps[min(step, total) - 1]
        later = sum(typical_steps[step:])
        within = min(step_elapsed, current * 0.95)  # a step is never shown complete before it is
        pct = min(99, int((sum(typical_steps[:done]) + within) / sum(typical_steps) * 100))
        if step_elapsed > current * 1.25 + 30:
            from . import slowdown
            why = slowdown.current()
            eta = (f"this step is taking longer than usual (usually {_minutes(current)})"
                   + (f": {why}" if why else "")
                   + (f"; {_minutes(later)} after it" if later >= 30 else ""))
        else:
            eta = _minutes(max(0.0, current - step_elapsed) + later)
    else:
        pct = int(done / total * 100) if total else 0
        if typical and elapsed < typical - 60:
            eta = _minutes(typical - elapsed)
        elif typical:
            from . import slowdown
            why = slowdown.current()
            eta = f"running longer than usual (runs usually take {_minutes(typical)})" + (f": {why}" if why else "")
        else:
            eta = "estimating…"
    bar = "▰" * (pct // 10) + "▱" * (10 - pct // 10)
    return bar, pct, eta


def progress_estimate(db, active: Optional[dict], step: int, total: int) -> tuple:
    """progress_figures for a live run from its progress record: bar, percent, time left, elapsed
    seconds and seconds on the current step (None when the record has no step times)."""
    now = time.time()
    active = active or {}
    start = float(active.get("start_time") or now)
    started = (active.get("step_started") or {}).get(str(step))
    step_elapsed = max(0.0, now - float(started)) if started else None
    # A regeneration that keeps its voice and music is judged by past runs that did the same: judged by full runs,
    # a 10-minute Richat regeneration was promised ~27 min (self-audit, production 2026-10-26)
    reused = bool(active.get("run_id") and hasattr(db, "get_setting") and db.get_setting("regenerating:" + str(active["run_id"])))
    typical = typical_run_seconds(reused_voice=reused)
    # step medians come from full runs of the same format
    steps = None if reused else step_seconds(db, total, typical, run_format(db, active.get("run_id")))
    bar, pct, eta = progress_figures(step, total, now - start, typical, step_elapsed, steps)
    return bar, pct, eta, int(max(0, now - start)), step_elapsed


def step_running_note(step_elapsed: Optional[float]) -> str:
    """' · 5:12 on this step' once a step has run a minute, so a long step is visibly still working."""
    if step_elapsed is None or step_elapsed < 60:
        return ""
    s = int(step_elapsed)
    return f" · {s // 60}:{s % 60:02d} on this step"


VOICE_REUSED_SECONDS = 10  # a voiceover stage this short was carried over, not made


def typical_run_seconds(last: int = 5, reused_voice: Optional[bool] = None) -> Optional[float]:
    """Average wall-clock length of the most recent finished runs, from their stage timings (stages
    overlap, so it is first start to last finish, not a sum). None without history.
    Only a run made in one go to its review counts: a resumed run's stamps span the hours between its
    sessions (2026-10-24: "~79 min" left for a re-render), and one that stopped early is not a run's length."""
    from .config import OUTPUT_DIR
    from .stage_timer import stage_rows
    totals = []
    for timings in sorted(OUTPUT_DIR.glob("*/timings.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:last * 4]:
        try:
            rows, damaged = stage_rows(json.loads(timings.read_text(encoding="utf-8")))
        except (OSError, ValueError, RecursionError):
            continue
        if damaged or not rows:   # a damaged timings file is no run's length, and never stops the card (TG-G4 N3a)
            continue
        try:
            stamps = [datetime.fromisoformat(r["at"]) for r in rows]   # stage_rows read each "at"
            if not any(r.get("stage") == "review_proxy" for r in rows):
                continue
            gaps = [(b - a).total_seconds() - float(r["seconds"]) for a, b, r in zip(stamps, stamps[1:], rows[1:])]
            if any(g > 600 for g in gaps):  # idle for 10 minutes between stages: two sessions
                continue
            if reused_voice is not None:  # like with like: a run that carried its voice over, or one that made it
                voice = next((float(r["seconds"]) for r in rows if r.get("stage") == "voiceover"), None)
                if voice is None or (voice < VOICE_REUSED_SECONDS) != reused_voice:
                    continue
            totals.append((max(stamps) - min(stamps)).total_seconds() + float(rows[0]["seconds"]))
        except (ValueError, KeyError, TypeError, OverflowError):   # a row without a time, or naive beside aware
            continue
        if len(totals) == last:
            break
    if not totals and reused_voice is not None:
        return typical_run_seconds(last)  # none of that kind yet: every run
    return sum(totals) / len(totals) if totals else None


def origin_label(origin: str, models: dict | None = None) -> str:
    """Who wrote the script, in plain words. "gemini-free" names the writing engine, not the key it used:
    production sends writing and checking to the billed key (FREE_TIER_HEAVY=false), and the card said
    "gemini-free" for a run billed on the paid key (operator, 2026-10-25). `models`, the run's llm_models: a writer
    that stood in for Gemini is named (rc-openai: "OpenAI (GPT-6.2 Astra)", or a Claude model), never "Gemini"."""
    from . import config, openai_llm
    writers = [str(m) for m in (models or {}).get("writer") or []] if origin == "gemini-free" else []
    stand_ins = [m for m in dict.fromkeys(writers) if m.startswith("claude") or openai_llm.is_openai_model(m)]
    if stand_ins:
        named = " and ".join(openai_llm.label(m) if openai_llm.is_openai_model(m) else m for m in stand_ins)
        return (f"Gemini and {named}" if len(stand_ins) < len(set(writers)) else named) +             " (standing in while Gemini was unavailable)"
    if origin == "gemini-free":
        return "Gemini, billed key" if not config.FREE_TIER_HEAVY else "Gemini, free tier first (billed key if it is busy)"
    return {"curated": "curated script", "claude": "Claude"}.get(origin, origin)



def illustration_review_items(payload: dict[str, Any], run_dir: Path) -> list[list[dict[str, Any]]]:
    """Albums (at most 10 photos each) showing each illustrated beat of the run (payload["picture_fit"]["generated"])
    followed by its reference image(s), captioned with the beat's narrated line and each reference's title and
    licence. Files that are missing are left out; [] when the run has no illustration."""
    e = html.escape
    items: list[dict[str, Any]] = []
    for g in (payload.get("picture_fit") or {}).get("generated") or []:
        if not isinstance(g, dict):
            continue
        art = Path(str(g.get("path") or "")) if g.get("path") else Path(run_dir) / str(g.get("to") or "")
        if not art.is_file():
            continue
        refs = [r for r in g.get("references") or [] if isinstance(r, dict) and Path(str(r.get("path") or "")).is_file()]
        items.append({"type": "photo", "path": art, "caption": (
            f"🏛 Beat {e(str(g.get('beat')))} illustration (needs your approval) · “{e(str(g.get('line') or '')[:600])}”"
            + ("" if refs else " · no reference: a kind of thing, drawn from the facts"))})
        for r in refs:
            items.append({"type": "photo", "path": Path(str(r["path"])), "caption": (
                f"Reference for beat {e(str(g.get('beat')))}: {e(str(r.get('title') or '')[:300])} "
                f"({e(str(r.get('licence') or '?'))}" + (f", {e(str(r['url'])[:300])}" if r.get("url") else "") + ")")})
    return [items[i:i + 10] for i in range(0, len(items), 10)]

# QF-70, b1209 L3: a worker's wait on a review handed to its launcher, which frees the run slot (wait_for_decision)
HANDED_OFF = "handed_off"


class TelegramApprovalBot:
    def __init__(
        self,
        db: Optional[PipelineDatabase] = None,
        bot_token: Optional[str] = None,
        chat_id: Optional[str] = None,
        approver_ids: Optional[Set[str]] = None,
    ):
        self.db = db or PipelineDatabase()
        from .telegram_state import initialize
        initialize(self.db)
        self._missing_messages = set()
        self._workers = None
        self._offset = None
        self.bot_token = bot_token if bot_token is not None else TELEGRAM_BOT_TOKEN
        self.chat_id = chat_id if chat_id is not None else TELEGRAM_CHAT_ID
        self.approver_ids = approver_ids if approver_ids is not None else TELEGRAM_APPROVER_IDS
        self.base_url = f"https://api.telegram.org/bot{self.bot_token}"
        self._progress_start_time: Dict[str, float] = {}
        self._last_progress_edit: Dict[int, float] = {}
        self._last_progress_step: Dict[int, int] = {}
        import threading
        # Telegram's flood control, per message (edit_message_text): until when its edits are held, the latest
        # content asked for meanwhile (with its order, so an older edit never replaces a newer one) and the timer
        # that sends it once the wait is over.
        self._edit_lock = threading.Lock()
        self._edit_seq = 0
        self._edit_held_until: Dict[int, float] = {}
        self._edit_pending: Dict[int, tuple] = {}
        self._edit_timers: Dict[int, Any] = {}
        self._edit_sending: Set[int] = set()     # messages whose held edit is being sent
        self._edit_chat_held_until = 0.0         # flood control is usually per chat: every edit waits
        self._edit_delivered: Dict[int, int] = {}  # the latest edit (its order) shown on each message
        self._edit_closed = False                # drained: edits go straight out, nothing is held or timed
        self._edit_timer = threading.Timer  # replaceable in tests
        self._panel_revisions = {}
        self._panel_aliases = {}
        self._panel_media = {}
        # The screen (callback) each panel shows, and the one it showed before the latest tap: a job a
        # button starts returns to the screen that button was on.
        self._panel_screen: Dict[int, str] = {}
        self._panel_origin: Dict[int, Optional[str]] = {}
        self._panel_trail: Dict[int, List[str]] = {}  # the screens shown, Dashboard first: ← goes back along it
        # rc84 item 2: a screen a notification item opened (Details): {"item": its id, "trail": the path with it
        # last}. While the panel shows it there, its ← is ← Notification, back to that item (back_for)
        self._panel_note: dict[int, dict[str, Any]] = {}
        self._panel_lock = threading.RLock()  # bookkeeping only (revisions, aliases, trail): never across a request
        # Posting or moving the one panel is serialized on its own lock, the ticker's redraw and a run's receipt on
        # theirs, so the poll thread never waits on a Telegram request another thread is making (review, 2026-10-25).
        self._dashboard_lock = threading.RLock()
        self._progress_lock = threading.Lock()
        self._answered_lock = threading.Lock()
        self._finished_runs: set = set()  # runs whose progress card became a receipt: the ticker leaves it
        self._answered = {}  # callback ids already answered (insertion-ordered, bounded)
        self._last_opened = 0.0  # monotonic time of the last /start or /dashboard panel
        self._dispatch_slots = threading.BoundedSemaphore(16)
        self._navigation_pool = None
        self._last_maintenance = 0
        from .operator_jobs import Jobs
        self.jobs = Jobs(self.db)

    def navigation_target(self):
        panel = _PANEL.get()
        if panel and panel[0] is self:
            return panel[1], panel[2], self._panel_revisions.get(panel[1], 0)
        return None

    def _current_panel(self, message_id):
        while message_id in self._panel_aliases:
            message_id = self._panel_aliases[message_id]
        return message_id

    def show_dashboard(self, text=None, buttons=None, fresh=False, rebuild=False, expect=None):
        """One dashboard anchor survives /start and routine process reloads. Serialized: two refreshes at
        once (production's startup card and a queued Dashboard tap) each found the stored panel gone and
        each posted one; under the lock the second edits the panel the first posted. `expect` (panel, revision,
        text): drawn only in that panel, and only while it is still at that revision with that text
        (draw_counted_dashboard, QF-115)."""
        if text is None:  # built before the lock: building reads the database, not Telegram's
            from .control import dashboard_text_and_buttons
            from .config import ASSETS_DIR
            text, buttons = dashboard_text_and_buttons(self.db, getattr(self, "next_run_func", lambda: None)(), assets_dir=ASSETS_DIR)
        if not rebuild:
            self._panel_first()
            made = None if expect is not None else self._first_dashboard(text, buttons)
            if made:
                self._counted_meanwhile(text)
                return made
        with self._dashboard_lock:
            shown = self._show_dashboard_locked(text, buttons, fresh, rebuild, expect=expect)
        self._repost_if_asked()
        self._counted_meanwhile(text)
        return shown

    def _counted_meanwhile(self, text) -> None:
        """QF-115: a dashboard that says it is counting the photo sets, drawn after the count ended (the count can
        end while the layout is being posted, before the dashboard's message is known): drawn again now. Called
        holding no lock."""
        from .control import COUNTING_POOLS, counting
        if text and COUNTING_POOLS in text and not counting():
            self.draw_counted_dashboard()

    def _first_dashboard(self, text, buttons) -> int | None:
        """The clean chat (UI-01f): the first dashboard goes in its place, under the notifications panel and above
        any temporary panel, by posting the layout again from the dashboard down. Called before _dashboard_lock is
        taken (the re-post takes _rebuild_lock, then _dashboard_lock: telegram_layout's lock order); only the
        renderer does it. Returns the dashboard's message, or None when it is drawn the usual way."""
        if not clean_chat() or not self.is_configured() or self.db.get_setting("telegram_dashboard_id"):
            return None
        layout = self.layout
        if not layout.renders_here():
            return None
        with layout._rebuild_lock:
            if self.db.get_setting("telegram_dashboard_id"):   # another thread placed it meanwhile: drawn in place
                return None
            self._pending_dashboard = (text, buttons)
            try:
                layout.rebuild("dashboard")
            finally:
                self._pending_dashboard = None
        made = self.db.get_setting("telegram_dashboard_id")
        return int(made) if made and made.isdigit() else None

    def _panels_below_dashboard(self) -> bool:
        """Whether a progress or review panel sits below the dashboard (a dashboard sent at the bottom would break the
        order)."""
        from .telegram_layout import SLOT_PREFIX
        names = [str(c.get("card_id", "")).removeprefix(SLOT_PREFIX)
                 for c in self.db.list_telegram_cards(topic_id=0, card_kind="layout")]
        return any(n.startswith("progress:") or n == "review" for n in names)

    # ------------------------------------------------------------ typed words, and where they are answered (rc92)
    WORDS_KEPT = 50   # of the operator's texts the bot could not use, how many are remembered as staying in the chat
    LEAD_SECONDS = 120.0

    def words_left(self) -> list[int]:
        """The operator's messages the bot left in the chat because it could not use them; /clear tidies them."""
        try:
            value = json.loads(self.db.get_setting("words-left") or "[]")
        except (AttributeError, TypeError, ValueError):
            return []
        return [int(m) for m in value if isinstance(m, int)] if isinstance(value, list) else []

    def keep_words(self, message_id: Any = None) -> int | None:
        """rc92: nothing typed is lost. The message in hand (or `message_id`) stays in the chat: not deleted once read,
        and left alone by the gap sweep. Returns its id."""
        mid = message_id or getattr(self, "_typed_id", None)
        if type(mid) is not int:
            return None
        self._typed_kept = mid
        with self._panel_lock:
            left = [m for m in self.words_left() if m != mid] + [mid]
            self.db.set_setting("words-left", json.dumps(left[-self.WORDS_KEPT:]))
        return mid

    def drop_words(self, message_id: int | None) -> None:
        """Words that were taken after all (an edit whose check passed): they leave the chat as any answered text."""
        if message_id is None:
            return
        with self._panel_lock:
            self.db.set_setting("words-left", json.dumps([m for m in self.words_left() if m != message_id]))
        self._delete_soon(message_id)

    def _settling_words(self, handler, message_id: int | None, text: bool):
        """`handler` for what was typed: it leaves the chat once it was answered, and stays when the answer is a
        refusal or a failure. `text`: your own words or link (not a command), which leave only when the answer says that they
        were taken."""
        def handle(command, args):
            reply = handler(command, args)   # what it raises leaves the words where they are
            said = reply[0] if isinstance(reply, tuple) else reply
            taken = (str(said or "").startswith(("✅", "✏️ Your text is in", "▶️ Recorded")) if text else
                     not self._refuses(command, args, said))
            if taken:
                self.drop_words(message_id)
            return reply
        return handle

    @staticmethod
    def _refuses(command: str, args: str, said: Any) -> bool:
        """Whether a typed command was refused, also when the refusal is an answer like any other. A page opened by its
        name alone asks for nothing, so its words are not read."""
        from .notifications import reads_refused
        from .telegram_ui import SCREENS
        if command in SCREENS and not str(args or "").strip() and getattr(said, "done", None) is None:
            return False
        return reads_refused(said, prose=command == "ask")

    def come_down(self) -> bool:
        """rc92: the reply stands where you type. When another card of the bot (a review, a progress card) or a text of
        yours stands below the navigator, the navigator is sent again as the chat's last message and its old copy goes;
        otherwise it already is the last one and is drawn in place. Only the process that draws the cards does it. The
        order of the cards is put back by /start and by the daily re-post."""
        if not clean_chat() or not self.is_configured():
            return False
        from .layout_repost import ALIASES_KEY, ALIAS_LIMIT, aliases, chat_scope, seen
        from .telegram_layout import NOTIFICATIONS, panel_ids, slot_message
        stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()) or not self.layout.renders_here():
            return False
        old = self._current_panel(int(stored))
        below = (panel_ids(self.db) - {slot_message(self.db, NOTIFICATIONS)}) | set(self.words_left())
        if not any(m > old for m in below if m != old):
            return False
        try:
            with self.layout._rebuild_lock, self._dashboard_lock:   # the lock order (telegram_layout)
                result = self._api("sendMessage", data={
                    "chat_id": self.chat_id, "text": "⏳ <b>Working…</b>", "parse_mode": "HTML",
                    "disable_notification": "true", "reply_markup": json.dumps({"inline_keyboard": [[DONE_BUTTON]]})})
                new = result.get("message_id") if isinstance(result, dict) else None
                if type(new) is not int or new == old:
                    return False
                self.db.set_setting("telegram_dashboard_id", str(new))
                self.db.set_setting("layout-dashboard-sent", json.dumps(time.time()))
                known = {**aliases(self.db), old: new}   # a tap on the old copy still finds the navigator
                kept = list(known.items())[-ALIAS_LIMIT:]
                self.db.set_setting(ALIASES_KEY, json.dumps({str(k): v for k, v in kept}))
                self.adopt_copies({"dashboard": new}, {"dashboard": old})
                self.__dict__.setdefault("_content", {})[new] = ("⏳ <b>Working…</b>", [[DONE_BUTTON]])
                seen(self.db, new, chat_scope(self))
            self._delete_soon(old)
            return True
        except Exception as e:  # noqa: BLE001 - the answer is drawn in the navigator where it stands
            log.warning("The navigator could not be brought down: %s", _MASKER.mask(str(e)))
            return False

    def answer_typed(self, text: str, buttons: list | None = None) -> Any:
        """The one answer to a typed word: in the navigator, under what was typed. The earlier chat: a message."""
        if not clean_chat():
            return self.notify(text, buttons=buttons or [[DONE_BUTTON]], record_alert=False, transient=True,
                               group="studio")
        self.come_down()
        return self.show_dashboard(text, buttons or [[DONE_BUTTON]])

    def _passed_by(self, command: str, user: str, waits_for_file: Any) -> None:
        """rc92: a command is a command, also while a page waits for your words. That page says that nothing was sent to
        it, and so does the command's own page (its first drawn screen: _with_lead)."""
        from .review_panel import INPUT
        waiting = self._awaiting
        review = clean_chat() and self.review.armed(user)
        other = bool(waiting) and waiting[0] != INPUT and waiting[1] > time.time()
        if command in ("ask", "issue") and not review:
            return   # its own text; the bare one still waits
        if review:
            self.review.passed_by(command)
        if review or other or waits_for_file:
            from .own_time import waits_for
            what = ("The review" if review else waits_for(waiting[0]) if other else "The picture upload")
            left = "It still waits." if review or (waits_for_file and not other) else "Send it again to start over."
            said = f"✋ {html.escape(str(what))} was waiting for your words. Nothing was sent to it. {left}"
            self._lead = (said, time.time())

    def _with_lead(self, text: str) -> str:
        """The page a command draws, led by what _passed_by has to say, once."""
        lead, at = getattr(self, "_lead", None) or ("", 0.0)
        if not lead or str(text or "").lstrip().startswith("⏳"):   # "Working…": the page itself comes next
            return text
        self._lead = None
        return f"{lead}\n\n{text}" if time.time() - at < self.LEAD_SECONDS else text

    DASHBOARD_ASK_KEY = "dashboard-redraw"   # a dashboard another process asked the renderer to draw (UI-01f)

    def answer_asked(self, text: str, buttons: list, since: float) -> None:
        """rc92: the answer to something asked on the navigator that another process found out (a Render of a topic
        whose pictures are not ready): drawn there by the process that draws the cards, unless the operator has used the
        navigator since (`since`: when the other process began). Its message stands on the pinned card either way."""
        self.db.set_setting(self.DASHBOARD_ASK_KEY, json.dumps({"text": text, "buttons": buttons, "at": time.time(),
                                                                "since": since}))

    def _ask_renderer_for_dashboard(self, text, buttons) -> None:
        """A process that is not the renderer records the dashboard it would draw; the renderer's tick draws it
        (design §5.4: only the renderer sends layout messages), as review-panel-redraw does for the review."""
        self.db.set_setting(self.DASHBOARD_ASK_KEY, json.dumps({"text": text, "buttons": buttons, "at": time.time()}))

    def draw_asked_dashboard(self) -> bool:
        """The renderer's side: the dashboard another process asked for is drawn here (in place, or posted again in
        order when it leaves a media screen). Never called holding _dashboard_lock or Layout._lock."""
        raw = self.db.get_setting(self.DASHBOARD_ASK_KEY)
        if not raw or not clean_chat() or not self.layout.is_renderer():
            return False
        self.db.set_setting(self.DASHBOARD_ASK_KEY, "")
        try:
            asked = json.loads(raw)
        except ValueError:
            asked = {}
        if asked.get("since") and float(getattr(self, "_dashboard_touched", 0) or 0) > float(asked["since"]):
            return False   # rc92: they have moved on; the pinned card says it
        self.show_dashboard(asked.get("text"), asked.get("buttons"))
        return True

    def pools_counted(self) -> None:
        """control.when_pools_counted (QF-115): the photo sets a dashboard said it was counting are counted. With the
        clean chat's renderer running, its tick draws the dashboard again (outside Layout._lock: the lock order);
        otherwise it is drawn here, in the counter's thread, which holds no lock."""
        layout = getattr(self, "_layout", None)
        thread = getattr(layout, "_thread", None)
        if clean_chat() and thread is not None and thread.is_alive():
            self._counted_due = True
            return
        self.draw_counted_dashboard()

    def draw_counted_dashboard(self) -> bool:
        """The dashboard drawn again with the photo-set count it was waiting for, only while it still shows the
        counting line and nothing was opened in it since that line was drawn (a tap raises the panel's revision as
        it arrives, before its screen is drawn): a screen the operator opened meanwhile is left alone (home counts
        when next drawn). Checked again under _dashboard_lock just before the draw (show_dashboard's expect): the
        card is built in between. The startup card is built again by its own builder (startup_card, set by main),
        so its started line stays; a note leading the dashboard (⏸ Paused…) is kept. The queue, which says it is
        counting where its Render goes, is drawn again as the queue, with its Render (N1: it was drawn over with
        home); any other screen is left alone."""
        from .control import COUNTING_POOLS, DASHBOARD_HEADING, STARTED_MARKS
        self._counted_due = False
        self._counted_retry_at = None
        stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()):
            return False
        with self._panel_lock:
            panel = self._current_panel(int(stored))
            content = (getattr(self, "_content", {}) or {}).get(panel)
            revision = self._panel_revisions.get(panel, 0)
            marked = (getattr(self, "_counting_marks", {}) or {}).get(panel, revision)
            screen = self._panel_screen.get(panel)
        if not content or COUNTING_POOLS not in content[0] or marked != revision:
            return False
        home = DASHBOARD_HEADING in content[0] or any(mark in content[0] for mark in STARTED_MARKS)
        built = self._home_again(content[0]) if home else self._counted_screen_again(screen, panel)
        if built is None:
            return False
        text, buttons = built
        if COUNTING_POOLS in text:   # still counting (a set changed meanwhile): the count's end calls again
            return False
        lead = content[0].find(DASHBOARD_HEADING) if home else -1
        if lead > 0:
            text = content[0][:lead] + text
        drawn = bool(self.show_dashboard(text, buttons, expect=(panel, revision, content[0])))
        if not drawn:
            with self._panel_lock:
                restored = (self._panel_revisions.get(panel, 0) == revision
                            and ((getattr(self, "_content", {}) or {}).get(panel) or (None,))[0] == content[0])
            if restored:   # a passing error put the counting line back: the renderer's tick tries again
                self._counted_retry_at = self.layout.clock() + self.REVIEWS_REDRAW_SECONDS
        return drawn

    COUNTED_SCREENS = ("qrefresh", "qpage")   # screens besides home that say they are counting (control's queue)

    def _counted_screen_again(self, screen: str | None, panel: int):
        """The screen `screen` (its callback) built again as its tap builds it, by the bot's command handler, when it is
        one that says it is counting the photo sets (COUNTED_SCREENS); else None, and it is left alone."""
        handler = getattr(self, "command_handler", None)
        action, _, target = (screen or "").partition(":")
        if handler is None or action not in self.COUNTED_SCREENS:
            return None
        reply = handler(action, target)
        if not isinstance(reply, tuple):
            return None
        from .telegram_ui import with_nav
        text, buttons = reply
        return text, with_nav(buttons, self.back_for(panel, screen))

    def _home_again(self, shown: str):
        """The home dashboard built again for a panel showing `shown`: the startup card by its own builder
        (startup_card, set by main) while its started line is shown, else the dashboard."""
        from .config import ASSETS_DIR
        from .control import STARTED_MARKS, dashboard_text_and_buttons
        build = getattr(self, "startup_card", None)
        if callable(build) and any(mark in shown for mark in STARTED_MARKS):
            return build()
        return dashboard_text_and_buttons(self.db, getattr(self, "next_run_func", lambda: None)(),
                                          assets_dir=ASSETS_DIR)

    # D-13 and QF-115: the same automatic redraw is not asked again sooner, whether show_dashboard refused it (the
    # panel moved on: its expect) or its edit failed with a passing error (the panel's record put back). Never a post.
    REVIEWS_REDRAW_SECONDS = 30.0

    def draw_reviews_dashboard(self, now: float | None = None) -> bool:
        """D-13: the home dashboard drawn again when the reviews waiting (control.reviews_waiting, the one count of
        D-03) differ from its 🎬 Reviews (N): a review delivered, decided or timed out in any process redraws it (it
        said "Reviews (1)" with two waiting), and when its "⏳ Making … step N" line is no longer the run being made
        or its step (D-18, _making_differs). Only while the panel shows the home dashboard, at the revision read
        (show_dashboard's expect): a screen the operator opened is left alone, and counts when home is next drawn.
        The renderer's tick runs it every few seconds (telegram_layout.REVIEWS_SECONDS), holding no lock; a note
        leading the dashboard (⏸ Paused…) is kept. Automatic: a failed edit is never answered with a fresh dashboard
        or a re-post (_AUTOMATIC); a passing error is drawn again after REVIEWS_REDRAW_SECONDS, a message gone is left
        to the operator's next screen."""
        from .control import DASHBOARD_HEADING, reviews_waiting_count
        stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()):
            return False
        with self._panel_lock:
            panel = self._current_panel(int(stored))
            content = (getattr(self, "_content", {}) or {}).get(panel)
            revision = self._panel_revisions.get(panel, 0)
        if not content or DASHBOARD_HEADING not in content[0] or panel in getattr(self, "_missing_messages", ()):
            return False   # not home, or its message is gone: the operator's next screen replaces it (QF-206)
        shown = _reviews_shown(content[1])
        if shown is None:
            return False
        waiting = reviews_waiting_count(self.db)
        making = self._making_differs(content[0])
        if waiting == shown and making is None:
            return False
        now = time.time() if now is None else now
        asked = (panel, revision, shown, waiting, making)
        last = getattr(self, "_reviews_redrawn", None)
        if last and last[0] == asked and now - last[1] < self.REVIEWS_REDRAW_SECONDS:
            return False
        if making is not None and waiting == shown:
            # D-18: one redraw per run step and panel for REVIEWS_REDRAW_SECONDS, whatever the revision, so a line
            # that a drawn home still does not match is never drawn again on every check
            made = getattr(self, "_making_redrawn", None)
            if made and made[0] == (panel, making) and now - made[1] < self.REVIEWS_REDRAW_SECONDS:
                return False
            self._making_redrawn = ((panel, making), now)
        self._reviews_redrawn = (asked, now)
        text, buttons = self._home_again(content[0])
        lead = content[0].find(DASHBOARD_HEADING)
        if lead > 0:
            text = content[0][:lead] + text
        return bool(self.show_dashboard(text, buttons, expect=(panel, revision, content[0])))

    def _making_differs(self, text: str) -> tuple | None:
        """D-18: None while home's "⏳ Making … step N of M" line (control.making_line) is the run being made now and
        its step; else what is being made now ((run_id, step, total), or "ended"), so draw_reviews_dashboard draws
        home again. It said "step 1 of 5" through steps 2-5 and after the run ended. One lean read each check
        (db.active_progress_step); the run's label is read only when the run or its step changes, so home is drawn
        again on a step change, never on every check."""
        from .control import MAKING_RE
        found = MAKING_RE.search(text or "")
        now = self.db.active_progress_step() if hasattr(self.db, "active_progress_step") else None
        if found is None and now is None:
            return None
        if found is None or now is None:
            return now or ("ended",)
        if (int(found.group(2)), int(found.group(3))) != now[1:]:
            return now
        asked = (now, found.group(1))
        cached = getattr(self, "_making_label", None)
        if not cached or cached[0] != asked:
            # the run's label (a title written during the run changes it), read once per run, step and line shown
            self._making_label = cached = (asked, html.escape(self.db.run_label(now[0])))
        return None if cached[1] == found.group(1) else now

    def _mark_counting(self, message_id, text) -> None:
        """QF-115: the panel's revision when a dashboard that says it is counting the photo sets is drawn in it;
        draw_counted_dashboard draws the count only while the panel is still at that revision. A screen built before
        the count ended and drawn after it (its listener has been called) is drawn again from a new thread: this
        may run under _dashboard_lock or Layout._lock, so it never draws here."""
        from .control import COUNTING_POOLS, counting
        if text and COUNTING_POOLS in text:
            with self._panel_lock:
                self.__dict__.setdefault("_counting_marks", {})[message_id] = self._panel_revisions.get(message_id, 0)
            if not counting():
                threading.Thread(target=self.pools_counted, name="photo-set-redraw", daemon=True).start()

    def _repost_if_asked(self) -> None:
        """A dashboard drawn under _dashboard_lock that had to be posted again in order (design §6.3 path B: it
        left a media screen) asked for it; the re-post runs now that the lock is released (lock order). The
        renderer's tick runs one left behind."""
        slot = getattr(self, "_repost_from", None)
        if not slot or self._dashboard_lock._is_owned():
            return
        self._repost_from = None
        try:
            self.layout.rebuild(slot)
        except Exception as e:  # noqa: BLE001 - the age rule and the next tick post it again
            log.warning("Could not post the layout again from the %s: %s", slot, e)

    def _panel_first(self) -> None:
        """The clean chat: the pinned panel is made before a dashboard is drawn, so the dashboard always sits
        under it. Called before _dashboard_lock is taken, never under it (telegram_layout's lock order); only the
        renderer sends the panel (ensure checks the lease)."""
        if not clean_chat() or not self.is_configured():
            return
        from .telegram_layout import NOTIFICATIONS, slot_message
        if slot_message(self.db, NOTIFICATIONS):
            return
        try:
            self.layout.ensure()
        except Exception as e:  # noqa: BLE001 - the dashboard is still drawn
            log.warning("Could not post the notifications panel before the dashboard: %s", e)

    def _show_dashboard_locked(self, text, buttons, fresh, rebuild=False, expect=None):
        from .control import dashboard_text_and_buttons
        from .config import ASSETS_DIR
        if text is None:
            text, buttons = dashboard_text_and_buttons(self.db, getattr(self, "next_run_func", lambda: None)(), assets_dir=ASSETS_DIR)
        stored = self.db.get_setting("telegram_dashboard_id")
        previous = int(stored) if stored and stored.isdigit() else None
        clean = config.TELEGRAM_CLEAN_CHAT and not rebuild
        if clean:
            # The clean chat (UI-01b): the dashboard is drawn in place, never sent fresh at the bottom (that broke
            # the layout's order). Only the ordered rebuild sends a new copy (telegram_layout.rebuild).
            fresh = False
        if expect is not None and not (previous and not fresh):
            return None   # QF-115: the panel the count was for is gone; the next dashboard draw counts
        if previous and not fresh:
            current = self._current_panel(previous)
            with self._panel_lock:   # checked with the revision raised together: a tap raises it under this lock
                if expect is not None and (
                        current != expect[0] or self._panel_revisions.get(current, 0) != expect[1]
                        or ((getattr(self, "_content", {}) or {}).get(current) or (None,))[0] != expect[2]):
                    return None   # QF-115: a screen was opened in the panel meanwhile; it is left alone
                before = (self._panel_revisions.get(current, 0), (getattr(self, "_content", {}) or {}).get(current))
                self._panel_revisions[current] = before[0] + 1
            token = _AUTOMATIC.set(expect is not None)
            try:
                drawn = self.show_navigation_panel(current, text, buttons)
            finally:
                _AUTOMATIC.reset(token)
            if drawn:
                self.db.set_setting("telegram_dashboard_id", str(self._current_panel(current)))
                return self._current_panel(current)
            if expect is not None:
                # An automatic redraw whose edit failed is never answered with a post (_AUTOMATIC). A passing error
                # (a 502, a timeout) puts the panel's record back as Telegram still shows it, so the next check
                # draws again (D-13's and QF-115's 30 s guard pace it); a message gone stays given up until the
                # operator's next screen (QF-206)
                self._restore_after_failed_redraw(current, before)
                return None
        if clean and self.is_configured() and not self.layout.renders_here():
            # UI-01f: a process that is not the renderer never sends a dashboard (design §5.4): it asks the renderer.
            self._ask_renderer_for_dashboard(text, buttons)
            return None
        if clean and previous and self.is_configured() and self._panels_below_dashboard():
            # The dashboard's message is gone and panels sit below it: it is posted again in its place, in order
            # (after the lock is released), never at the bottom under them.
            self.__dict__.setdefault("_content", {})[self._current_panel(previous)] = (text, copy.deepcopy(buttons))
            self._repost_from = "dashboard"
            return self._current_panel(previous)
        message_id = self.notify(text, buttons=buttons, record_alert=False, group="studio")
        if type(message_id) is int:
            self.__dict__.setdefault("_content", {})[message_id] = (text, copy.deepcopy(buttons))
            self._mark_counting(message_id, text)
            self.db.set_setting("telegram_dashboard_id", str(message_id))
            self._record_kind(message_id, media=False)
            # One panel in the chat: the one this replaces goes (a review card is never the panel).
            if previous and self._current_panel(previous) != message_id:
                self._delete_soon(self._current_panel(previous))
        return message_id

    def _restore_after_failed_redraw(self, panel: int, before: tuple) -> bool:
        """An automatic redraw's edit failed: edit_message_text recorded its text as the panel's before sending, and
        the revision was raised for it. Unless Telegram said the message is gone, both are put back (while nothing
        was drawn in the panel since), so the panel's record is what Telegram still shows. Returns whether."""
        if panel in getattr(self, "_missing_messages", ()):
            return False
        revision, content = before
        with self._panel_lock:
            if self._panel_revisions.get(panel, 0) != revision + 1:
                return False   # a tap arrived meanwhile: its screen is drawn, the record is its
            self._panel_revisions[panel] = revision
            recorded = self.__dict__.setdefault("_content", {})
            if content is None:
                recorded.pop(panel, None)
            else:
                recorded[panel] = content
        return True

    def _typed_panel(self, screen: str | None = None, typed: bool = True):
        """A typed command opens the one panel at the bottom of the chat and runs in it, as a tap would. `screen`:
        the callback of the screen it draws there (telegram_ui.typed_callback), which starts the panel's ← trail as
        the Dashboard does, so a screen opened from it goes back to it, never to a screen tapped before (D-04)."""
        self._dashboard_touched = time.time()   # the operator is using the dashboard (its return home waits)
        self._panel_first()                     # before the lock (telegram_layout's lock order)
        if typed:   # rc92: under what was typed; a tap on another card moves nothing
            self._ring_opened(screen or "")
            self.come_down()
        stored = self.db.get_setting("telegram_dashboard_id")
        shown = self._current_panel(int(stored)) if stored and stored.isdigit() else None
        media = bool(clean_chat() and shown and self._is_media(shown))
        if media:
            # D-06: a dashboard showing a picture (a cover, a photo sheet) is not drawn over with "Working…": a
            # media message cannot become text, so that posted the dashboard and every panel below it again (the
            # review panel too, design §6.3 path B) and left the screen to edit a message that was gone ("Could not
            # open Covers"). The screen is drawn in it as it is: a picture edits it in place, a text screen takes
            # path B once, as any screen leaving a picture does.
            message_id = shown
        else:
            message_id = self._first_dashboard("⏳ <b>Working…</b>", [[DONE_BUTTON]])   # UI-01f, before the lock too
        if not message_id:
            with self._dashboard_lock:   # the clean chat draws it in the dashboard (UI-01b)
                message_id = self._show_dashboard_locked("⏳ <b>Working…</b>", [[DONE_BUTTON]], fresh=True)
            self._repost_if_asked()
        if type(message_id) is not int:
            return None
        from .telegram_ui import step
        with self._panel_lock:
            message_id = self._current_panel(message_id)   # the message the dashboard is now, after a re-post
            self._panel_trail[message_id] = step(["cdash:"], screen) if screen else ["cdash:"]
            if screen:
                self._panel_screen[message_id] = screen
        return message_id, media, self._panel_revisions.get(message_id, 0)

    def show_navigation_panel(self, message_id, text, buttons=None, is_media=False):
        """A text screen must not keep an unrelated cover/audio attachment. No screen names an asset by its file or
        a host path (asset_names.operator_text, r5 item 6)."""
        from .telegram_pages import panel as paginate
        text, buttons = paginate(self.db, operator_text(_MASKER.mask(self._with_lead(text))), buttons)
        current = self._current_panel(message_id)
        with self._dashboard_lock:
            stored = self.db.get_setting("telegram_dashboard_id")
            anchor = self._current_panel(int(stored)) if stored and stored.isdigit() else None
            if clean_chat() and anchor and anchor != current:
                # The clean chat (UI-01b): every screen is drawn in the dashboard. A screen asked for from another
                # message (an older card) never turns that message into a second dashboard.
                current, is_media = anchor, self._is_media(anchor)
            if anchor and anchor != current and current in self._protected_messages():
                # A screen asked for from a card that must stay (a review card, its receipt): it opens as the
                # one panel at the bottom and the old panel goes. Drawn in the card, it left two dashboards in
                # the chat, since a protected card never becomes the panel (production, 2026-10-25). Outside
                # the panel context, so the fresh message is sent, not routed back here.
                token = _PANEL.set(None)
                try:   # the clean chat draws it in the dashboard itself (fresh is ignored there: UI-01b)
                    return type(self._show_dashboard_locked(text, buttons, fresh=True)) is int
                finally:
                    _PANEL.reset(token)
        media = self._is_media(current, is_media)
        edited = False
        if not media:
            edited = self.edit_message_text(current, text, buttons=buttons)
            if edited:
                # A screen opened in another message (a failure card's "← Dashboard") makes that message the
                # one panel: the old panel goes, as for a photo panel below (it was left behind, two panels).
                stored = self.db.get_setting("telegram_dashboard_id")
                anchor = self._current_panel(int(stored)) if stored and stored.isdigit() else None
                protected = self._protected_messages()
                if anchor and anchor != current and current not in protected:
                    self.db.set_setting("telegram_dashboard_id", str(current))
                    if anchor not in protected:
                        self._delete_soon(anchor)
            # QF-206: a panel Telegram said is gone ("message to edit not found") is replaced, once, as a media
            # panel is: it was left as the anchor, and every later screen made no request and showed nothing.
            gone = not edited and current in self._missing_messages
            if edited or not (self._is_media(current) or gone):
                return edited
            # The edit found a photo/audio/video panel this process had no record of (a restart, a worker
            # process): it is replaced by a text message below, as a known media panel is.
        else:
            gone = False
        if _AUTOMATIC.get():
            return edited   # an automatic redraw never posts the dashboard again: the next screen opened does (QF-206)
        if clean_chat() and (media or gone) and self.is_configured():
            stored = self.db.get_setting("telegram_dashboard_id")
            if stored == str(current) and not self.layout.renders_here():
                # Not the renderer (a run's worker ending its run): only the renderer sends a dashboard (design
                # §5.4), so it is asked to draw this one; the layout's order holds.
                self._ask_renderer_for_dashboard(text, buttons)
                return True
            if stored == str(current):
                # Design §6.3 path B: the dashboard leaves a picture or music screen. A media message cannot become
                # text, so the dashboard and every panel below it are posted again in order and the old copies go.
                self.__dict__.setdefault("_content", {})[current] = (text, copy.deepcopy(buttons))
                if self._dashboard_lock._is_owned():
                    # Drawn under the dashboard lock (show_dashboard): the re-post takes _rebuild_lock first, so it
                    # runs once that lock is released (_repost_if_asked; the renderer's tick as a fallback).
                    self._repost_from = "dashboard"
                    return True
                self._record_kind(current, media=False)   # its copy is text
                if self.layout.rebuild("dashboard") is not None and self.db.get_setting("telegram_dashboard_id") != stored:
                    return True
                if gone:
                    return False   # nothing is shown: the next screen asks for the re-post again
                self._record_kind(current, media=True)
                # The re-post could not run (its back-off, a refused copy): the media panel stays as it is, never a
                # new dashboard at the bottom (that broke the order); the content is kept for the next re-post.
                return True
        screen_data = {
            "chat_id": self.chat_id,
            "text": safe_html_truncate(operator_text(_MASKER.mask(text)), 4000),
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
            "reply_markup": json.dumps({"inline_keyboard": format_responsive_keyboard(buttons) if buttons else []}),
        }
        if config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS") and "studio" in config.TELEGRAM_TOPICS:
            screen_data["message_thread_id"] = config.TELEGRAM_TOPICS["studio"]
        result = self._api("sendMessage", data=screen_data)
        new_id = result["message_id"]
        if new_id == current:
            raise RuntimeError("Telegram returned an invalid replacement message identity")
        stored = self.db.get_setting("telegram_dashboard_id")
        anchor = self._current_panel(int(stored)) if stored and stored.isdigit() else None
        self._panel_aliases[current] = new_id
        self._record_kind(new_id, media=False)
        self._panel_revisions[new_id] = self._panel_revisions.get(current, 0)
        for screens in (self._panel_screen, self._panel_origin, self._panel_trail,   # the same panel, a new message
                        self._panel_note):
            if current in screens:
                screens[new_id] = screens[current]
        # The replacement is the newest screen, so it is the one panel: an older panel elsewhere goes too.
        self.db.set_setting("telegram_dashboard_id", str(new_id))
        if anchor and anchor not in (current, new_id) and anchor not in self._protected_messages():
            self._delete_soon(anchor)
        if not self.delete_message(current):
            self._strip_buttons(current)
        return True

    @property
    def _awaiting(self):
        """(command, deadline[, source]): a bare /ask or /issue takes the operator's next message. Kept in the
        database with a wall-clock deadline, so a restart in between no longer drops it silently
        (2026-10-23 audit). A bare /issue replied to a card keeps the run it was about as the third item, so the
        source lives and expires with the prompt (TG-G1 F1): it is never left behind for a later report."""
        try:
            value = json.loads(self.db.get_setting("awaiting_reply") or "null") if hasattr(self.db, "get_setting") else None
        except ValueError:
            return None
        return tuple(value) if isinstance(value, list) and len(value) in (2, 3) else None

    @_awaiting.setter
    def _awaiting(self, value):
        if hasattr(self.db, "set_setting"):
            self.db.set_setting("awaiting_reply", json.dumps(list(value)) if value else "")

    _EDIT_START = re.compile(r"^\s*(?:title|first comment|carousel caption|caption)[ \t]*:", re.IGNORECASE)
    _EDIT_MARKER = re.compile(r"\[edit run ([0-9]+(?:@[0-9]+)?)\]")

    def _open_edit_for(self, text: str, user: str, reply: dict | None) -> Optional[str]:
        """An edit response belongs to the operator's open form and its original delivery revision."""
        marker = self._EDIT_MARKER.search(reply.get("text") or "") if reply else self._EDIT_MARKER.match(text)
        if not marker and (reply or not self._EDIT_START.match(text)):
            return None
        from .control import EDIT_OPEN_KEY, EDIT_OPEN_SECONDS
        try:
            owned = self.db.get_setting(f"{EDIT_OPEN_KEY}:{user}")
            opened = json.loads(owned or self.db.get_setting(EDIT_OPEN_KEY) or "{}")
        except ValueError:
            return None
        key = str(opened.get("run") or "")
        if not key or time.time() - float(opened.get("at") or 0) > EDIT_OPEN_SECONDS:
            return None
        if marker and marker[1] != key:
            return None
        if "@" in key:
            return key if owned and marker else None
        # An old marker cannot prove which revision of an actual approval was shown.
        return None if self.db.get_approval(self.db.resolve_run(key)) else key

    def _own_time_wait(self, reply: dict | None) -> str | None:
        """The post whose 🕐 Another time page waits for a typed time (own_time.WAIT), taken by this message; None
        when none waits, or the message replies to another card than the dashboard."""
        from .own_time import WAIT
        with self._panel_lock:
            waiting = self._awaiting
            if not waiting or waiting[0] != WAIT or waiting[1] <= time.time() or (
                    reply and not self._is_dashboard(reply.get("message_id"))):
                return None
            self._awaiting = None
        return waiting[2]

    def _fb_text_edit(self, reply: dict | None) -> str | None:
        """The "<post>@<revision>" of the Facebook text post whose open Edit text prompt `reply` answers
        (fb_text_post.open_edit), or None: only a reply to that prompt is taken as the new text."""
        if not reply or not hasattr(self.db, "get_setting"):
            return None
        from .fb_text_post import open_edit
        return open_edit(self.db, reply)

    def clear_protected(self) -> Set[int]:
        """Messages a clear never removes: the live progress card, and every open review's card with its
        albums (cover, scene strip, video and carousel are what Approve publishes; /clear kept
        only the card and deleted its media: 2026-10-23 audit)."""
        from .telegram_state import get
        keep: Set[int] = set()
        if hasattr(self.db, 'list_telegram_cards'):
            from .telegram_layout import panel_ids
            keep.update(panel_ids(self.db))   # the clean chat's always-on panels (UI-01)
        if clean_chat() and (line := self.layout.ring_line()):
            keep.add(line)   # rc92: what rang and still waits
        progress = self.db.get_active_progress() if hasattr(self.db, 'get_active_progress') else None
        if (progress or {}).get('message_id'):
            keep.add(progress['message_id'])
        for approval in (self.db.list_pending_approvals() if hasattr(self.db, 'list_pending_approvals') else []):
            if approval.get('telegram_message_id'):
                keep.add(approval['telegram_message_id'])
            keep.update(m for m in (get(self.db, 'review-messages', approval['run_id']) or []) if isinstance(m, int))
        # A Reject/Regenerate reason card, for REASON_CARD_HOURS after the decision: replying to it is how
        # details reach the improvement log and the regenerated run (a /clear deleted it: 2026-10-23 audit).
        if hasattr(self.db, '_conn'):
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=REASON_CARD_HOURS)).isoformat()
            try:
                with self.db._conn() as conn:
                    keep.update(r[0] for r in conn.execute(
                        "SELECT telegram_message_id FROM approvals WHERE decision IN ('rejected', 'regenerate') "
                        "AND telegram_message_id IS NOT NULL AND decision_timestamp >= ?", (cutoff,)))
            except Exception as e:
                log.debug("Could not list reason cards to keep: %s", e)
        return keep

    def _tidy_words(self) -> None:
        """/clear takes the texts that were left in the chat too."""
        left = self.words_left()
        if left:
            self.delete_messages(left)
            self.db.set_setting("words-left", "")

    def clear_chat(self, below: Optional[int] = None, depth: int = 500) -> int:
        """Removes the bot's messages (and, given a message id, the `depth` messages below it), keeping
        what clear_protected names. /clear and an installed release use this one routine."""
        keep = self.clear_protected()
        candidates: List[int] = []
        if hasattr(self.db, 'list_known_message_ids'):
            candidates = [m for m in self.db.list_known_message_ids() if m not in keep]
        if below:
            for mid in range(below - 1, max(1, below - depth) - 1, -1):
                if mid not in keep and mid not in candidates:
                    candidates.append(mid)
        if candidates:
            self.delete_messages(candidates)
        self.cleanup_transient_messages()
        return len(candidates)

    def _protected_messages(self):
        """Messages that are never removed to keep one panel: the same list a clear keeps."""
        return self.clear_protected()

    def update_navigation_target(self, target, text, buttons):
        if target:
            message_id, is_media, revision = target
            with self._panel_lock:
                message_id = self._current_panel(message_id)
                current = self._panel_revisions.get(message_id, 0) == revision
            if current:
                return self.show_navigation_panel(message_id, text, buttons=buttons, is_media=is_media)
            return False
        return self.notify(text, buttons=buttons, record_alert=False, group="studio")

    def start_operator_job(self, title, work, resource="", navigation=None, late=False):
        from .telegram_ui import SCREENS, with_nav
        destination = [navigation if navigation is not None else self.navigation_target()]
        # Back to the screen whose button started the job; for a typed command (no panel), by what it is.
        origin = self._panel_origin.get(self._current_panel(destination[0][0])) if destination[0] else None
        if origin and origin.partition(":")[0] == (resource or "").partition(":")[0]:
            # rc86 A11: started from its own screen (Try again, or the same button twice): that screen is no way
            # back from its card ("← Covers" on Covers); the screen above it is
            from .telegram_ui import parent_of
            origin = parent_of(origin)
        parent = screen_button(origin) or job_parent(resource)
        up = [[parent]] if parent else []
        def announce(job, behind=0):
            # U-09: Cancel job is never the first row, where the tap that started the job lands
            buttons = [[{"text": "Jobs", "callback_data": "jobs:"}],
                       [{"text": "⏹ Cancel job", "callback_data": f"jobcancel:{job['id']}"}], *up, [DONE_BUTTON]]
            text = (f"⏳ <b>{html.escape(title)}</b>\n\n"
                    + (f"Waiting behind {behind} job{'s' * (behind != 1)}: it starts when a worker is free (Jobs lists "
                       "them). " if behind else "")
                    + "You can keep using the bot. Cancellation stops further work at a safe boundary; an in-flight "
                      "request may finish.")
            if destination[0]:
                self.update_navigation_target(destination[0], text, buttons)
            else:
                mid = self.notify(text, buttons=buttons, record_alert=False, group="studio")
                if type(mid) is int:
                    self._record_kind(mid, media=False)
                    destination[0] = (mid, False, self._panel_revisions.get(mid, 0))
        def complete(job, result):
            if job["state"] == "completed":
                if result is None:
                    return None  # the work drew its own screen (a photo or audio panel): shown, not lost
                text, buttons = result if isinstance(result, tuple) else (str(result or "Completed."), [[DONE_BUTTON]])
                screen = resource.partition(":")[0]
                if screen in SCREENS and screen != "cdash" and destination[0]:
                    buttons = with_nav(buttons, self.back_for(destination[0][0], resource))
            elif job["state"] == "failed" and job.get("refused"):
                # rc86 A9: the work refused (its handler's own sentence): said in plain words, not as a failed job,
                # and with no Try again (the same request is refused the same way). A temporary refusal is not
                # "refused" (operator_jobs.final_refusal): it is a failure below, its sentence with Try again
                text = f"⚠️ <b>{html.escape(title)}</b>: not done.\n{html.escape(job_said(job))}"
                buttons = [*up, [DONE_BUTTON]]
            else:
                text = f"{'⏹' if job['state'] == 'cancelled' else '⚠️'} <b>{html.escape(title)}</b>: {job['state']}.\nExisting approved assets and usage records are preserved."
                buttons = [[{"text": "Jobs", "callback_data": "jobs:"}], *up, [DONE_BUTTON]]
                if job["state"] == "failed" and navigation and resource.partition(":")[0] in PANEL_ACTIONS:
                    buttons.insert(0, [{"text": "Try again", "callback_data": resource}])
                if job_said(job):   # rc86 A9: what went wrong in plain words; the exception's text stays in the log
                    text += "\n" + html.escape(job_said(job))
            delivered = self.update_navigation_target(destination[0], text, buttons)
            if not delivered and config.TELEGRAM_CLEAN_CHAT:
                # The operator moved on while it ran: the result is an info item with a way to its screen; the
                # dashboard is not yanked back (design §6.2).
                ended = {"completed": " done", "failed": ": not done"}.get(job["state"], f": {job['state']}")
                head = f"🧰 <b>{html.escape(title)}{ended}</b>"
                return bool(self.notify(head + "\n" + text, buttons=buttons, group="info", key=f"job:{job['id']}"))
            if not delivered and late:
                # Requested work whose screen was left while it ran: its result becomes the one panel
                # (a second message would leave two cards in the chat).
                delivered = type(self.show_dashboard(text, navigation_buttons(buttons), fresh=True)) is int
            return delivered
        return self.jobs.submit(self._background(), title, work, complete, resource, announce,
                                waiting=lambda job, behind: announce(job, behind))

    def jobs_view(self):
        """What is running now (with Cancel) and what finished recently, in plain words."""
        from .operator_jobs import NOT_STARTED
        e = html.escape
        jobs = self.jobs.recent()
        running = [j for j in jobs if j["id"] in self.jobs.active and j["state"] in {"queued", "running", "cancelling"}]
        with self.db._conn() as conn:
            runs = conn.execute("SELECT run_id FROM runs WHERE status='producing' ORDER BY created_at DESC LIMIT 3").fetchall()
        lines, buttons = ["🧰 <b>Jobs</b>", "", "<b>Running now</b>"], []
        for job in running:
            if job["state"] == "cancelling":   # U-09: still stopping; no second Cancel
                lines.append(f"⏹ {e(job['title'])} · cancelling, stops at its next safe point")
                continue
            behind = self.jobs.ahead(job["id"]) if job["state"] == "queued" else 0
            lines.append(f"⏳ {e(job['title'])} · " + (f"waiting behind {behind} job{'s' * (behind != 1)}" if behind
                                                      else f"since {show_time(job['updated_at'], '%H:%M %Z')}"))
            from .telegram_ui import label
            buttons.append([{"text": label(f"✖ Cancel {job['title']}"), "callback_data": f"jobcancel:{job['id']}"}])
        for run in runs:
            lines.append(f"🎬 {e(self.db.run_label(run[0]))} · being made\n   <i>Cancel run stops it after its current stage.</i>")
            buttons.append([{"text": "⏹ Cancel run", "callback_data": f"runstop:{self.db.run_key(run[0])}"}])
        if not running and not runs:
            lines.append("Nothing is running.")
        icons = {"completed": "✅", "failed": "❌", "cancelled": "⏹", NOT_STARTED: "🚫"}
        finished = [j for j in jobs if j not in running][:8]
        if finished:
            lines += ["", "<b>Recent</b>"]
        for job in finished:
            line = f"{icons.get(job['state'], '•')} {show_time(job['updated_at'], '%H:%M %Z')} {e(job['title'])}"
            if job["state"] == "cancelled":
                line += " (cancelled)"
            elif job["state"] == NOT_STARTED:   # a run that never started: why, in full (record_not_started)
                repeats = int(job.get("count") or 1)   # the same refusal in a row is one line (N5); its latest time
                line += (" · did not start" + (f" (×{repeats})" if repeats > 1 else "") + "\n   "
                         + e(job.get("error_detail") or ""))
            elif job_said(job):
                line += " — " + e(job_said(job)[:140])
            elif job.get("delivery") in {"suppressed_or_unconfirmed", "failed"} and not job["title"].startswith("Receiving"):
                line += "\n   ⚠️ its result was not shown: you had left that screen. Open it again."
            lines.append(line)
        if not jobs and not runs:
            lines[-1] = "Nothing is running, and no jobs have run yet."
        # U-09: Refresh first: a second tap on the job card's Jobs lands here, never on a Cancel
        return "\n".join(lines), [[{"text": "🔄 Refresh", "callback_data": "jobs:"}]] + buttons + [[DONE_BUTTON]]

    def job_tap(self, action: str, key: str, message_id: int | None) -> dict[str, Any]:
        """U-09: Cancel job (jobcancel), its confirmation (jobok) and Keep running (jobkeep). The poll loop decides
        them before the screen is queued (once a navigation slot is free: a busy bot refuses the tap and cancels
        nothing). A short, free job cancels at once; a long one (LONG_JOB_SECONDS) or one with spend recorded since it
        started asks first. The question is bound to its job, the message it was asked on and its expiry, and is used
        once (as Cancel run's, QF-168): after Keep running, after 5 minutes, from another message, a second time or once
        the job has ended, a confirm cancels nothing and says so. A job already cancelling says that, whichever of the
        three is tapped (a double-tapped Yes, cancel; an older keyboard's Cancel job). Returns {"ask": stakes},
        {"cancelled": bool}, {"already": True}, {"kept": stakes or None} or {"closed": still running}."""
        from .telegram_state import put, take
        asked = take(self.db, "jobcancel-ask", key) if action != "jobcancel" else None
        stakes = self.jobs.stakes(key)
        if stakes and stakes["state"] == "cancelling":
            return {"already": True}
        if action == "jobcancel":
            if stakes and (stakes["elapsed"] >= LONG_JOB_SECONDS or stakes["spent"] > 0):
                put(self.db, "jobcancel-ask", key, {"at": time.time(), "message_id": message_id})
                return {"ask": stakes}
            return {"cancelled": self.jobs.cancel(key)}
        if action == "jobkeep":
            return {"kept": stakes}
        fresh = (isinstance(asked, dict) and isinstance(asked.get("at"), (int, float))
                 and time.time() - asked["at"] < STOP_CONFIRM_SECONDS)
        # Its own panel, followed when a redraw moved it to a new message (as Cancel run's question survives that)
        here = (fresh and message_id is not None
                and self._current_panel(asked.get("message_id")) == self._current_panel(message_id))
        if not fresh or not here:
            return {"closed": stakes is not None}
        return {"cancelled": self.jobs.cancel(key)}

    def _job_gone(self, key: str, after: str = "; nothing was cancelled") -> str:
        """What became of a job no longer running in this process, from its record (/jobs reads it the same way)."""
        from .operator_jobs import ENDED_STATES
        state = self.jobs.recorded_state(key)
        if state in ENDED_STATES:
            return f"That job has already finished{after}."
        if state == "interrupted":
            return f"That job was interrupted: the bot process running it stopped{after}."
        if state == "unverified":
            return f"That job belongs to another bot process{after}."
        return f"That job is no longer listed{after}."

    def job_tap_note(self, tap: dict[str, Any], key: str) -> str:
        """The line above the Jobs screen that says what a job tap did (empty when it did nothing to say)."""
        if tap.get("already"):
            return "⏹ Cancellation already requested. An in-flight request may finish.\n\n"
        if "cancelled" in tap:
            return ("⏹ Cancellation requested. An in-flight request may finish.\n\n" if tap["cancelled"]
                    else self._job_gone(key) + "\n\n")
        if "kept" in tap:
            return (f"▶️ Still running: {html.escape(tap['kept']['title'])}.\n\n" if tap["kept"]
                    else self._job_gone(key, "") + "\n\n")
        if "closed" in tap:
            return ("That question has closed; nothing was cancelled. Tap Cancel job to ask again.\n\n" if tap["closed"]
                    else self._job_gone(key) + "\n\n")
        return ""

    @staticmethod
    def job_cancel_question(key: str, stakes: dict[str, Any]) -> tuple[str, list]:
        """The confirmation a long or paid Cancel job asks (U-09), in the style of the other cancel questions: what
        is lost (time running; spend recorded since it started, which other work running at the same time can add
        to, so it is never claimed as this job's alone), Keep running before Yes, cancel."""
        lost = [f"Running {_minutes(stakes['elapsed'])}."]
        if stakes["spent"] > 0:
            amount = "under $0.01" if stakes["spent"] < 0.01 else f"${stakes['spent']:.2f}"
            lost.append(f"Spend recorded since it started: {amount} (may include other work running at the same time).")
        text = (f"⏹ <b>Cancel this job?</b>\n{html.escape(stakes['title'])}\n\n" + "\n".join(lost)
                + "\nCancelling stops it at a safe point and its work so far is lost; an in-flight request may finish."
                + f"\n\nThis question closes in {STOP_CONFIRM_SECONDS // 60} min.")
        return text, [[{"text": "Keep running", "callback_data": f"jobkeep:{key}"},
                       {"text": "⏹ Yes, cancel", "style": "danger", "callback_data": f"jobok:{key}"}]]

    def is_configured(self) -> bool:
        return is_configured(self.bot_token) and is_configured(self.chat_id) and bool(self.approver_ids)

    def create_publish_receipt(self, run_id: str, title: str, platforms: list[str] | None = None,
                               initial: dict[str, dict[str, Any]] | None = None) -> PublishReceipt:
        return PublishReceipt(self, run_id, title, platforms=platforms, initial=initial)

    def image_wizard(self):
        from . import config
        from .image_upload import ImageUpload
        return ImageUpload(self.db, config.BASE_DIR / "staging" / "telegram-uploads", config.ASSETS_DIR)

    def show_upload(self, state, note="", expected_revision=None):
        from .image_upload import PROMPTS
        if expected_revision is not None:
            current = self._current_panel(state["message_id"])
            if self._panel_revisions.get(current, 0) != expected_revision:
                return False
        stage = state["stage"]
        buttons = [[{"text": "Cancel upload", "callback_data": f"uploadcancel:{state['id']}"}]]
        if stage == "source":
            buttons.insert(0, [{"text": "📷 I took this photo", "callback_data": f"uploadown:{state['id']}"}])
        if stage == "licence":
            from .image_upload import OWN_WORK_LICENCES
            licences = (list(OWN_WORK_LICENCES) if state["rights"].get("own_work") else
                        # No "Public domain" button (QF-57): an upload carries no recorded worldwide basis, so a
                        # public-domain upload would be held and never used. CC0 covers a worldwide waiver.
                        ["CC0", "CC BY 4.0"])
            buttons.insert(0, [{"text": licence, "callback_data": f"uploadlic:{state['id']}:{licence}"} for licence in licences])
        text = f"🖼 <b>Upload: {html.escape(state.get('title', state['topic']))}</b>\n\n{html.escape(PROMPTS[stage])}"
        if note:
            text = html.escape(note) + "\n\n" + text
        if not self.show_navigation_panel(state["message_id"], text, buttons):
            message_id = self.notify(text, buttons=buttons, record_alert=False, group="studio")
        else:
            message_id = self._current_panel(state["message_id"])
        if type(message_id) is int:
            from .image_upload import _LOCK
            wizard = self.image_wizard()
            with _LOCK:
                current = wizard.load(state["chat"], state["user"])
                if current and current["id"] == state["id"]:
                    current["message_id"] = message_id
                    wizard.save(state["chat"], state["user"], current)
        return True

    def download_image(self, image):
        from .telegram_images import MAX_BYTES
        from .operator_jobs import checkpoint
        if image.get("file_size", 0) > MAX_BYTES:
            raise ValueError("Image exceeds 20 MiB")
        info = self._api("getFile", data={"file_id": image["file_id"]})
        content = bytearray()
        deadline = time.monotonic() + 90
        with requests.get(f"https://api.telegram.org/file/bot{self.bot_token}/{info['file_path']}", stream=True, timeout=30) as response:
            response.raise_for_status()
            for chunk in response.iter_content(65536):
                checkpoint()
                if time.monotonic() > deadline:
                    raise ValueError("Upload download timed out; retry explicitly")
                content.extend(chunk)
                if len(content) > MAX_BYTES:
                    raise ValueError("Image exceeds 20 MiB")
        return content

    def receive_guided_image(self, msg, image, state):
        chat, user = msg["chat"]["id"], msg["from"]["id"]
        try:
            updated = self.image_wizard().file(chat, user, self.download_image(image), state["id"])
            if updated:
                self._delete_soon(msg.get("message_id"))  # received and staged: the copy in the chat is clutter
                self.show_upload(updated, expected_revision=state.get("_navigation_revision"))
        except Exception as exc:
            from .image_upload import TopicSwitch
            if clean_chat():   # read, and answered in the upload panel: the photo leaves (UI-01d)
                self._delete_soon(msg.get("message_id"))
            current = self.image_wizard().load(chat, user)
            if isinstance(exc, TopicSwitch):   # QF-218: not staged in the open upload; the choice again
                self.show_navigation_panel(state["message_id"], *upload_switch_screen(exc))
            elif current and current["id"] == state["id"]:
                self.show_upload(current, str(exc) if isinstance(exc, ValueError) else "The image could not be read; try another image")

    def edit_message_media(
        self,
        message_id: int,
        media_path_or_file_id: Any,
        caption: str = "",
        buttons: Optional[list] = None,
        cache_key: Optional[str] = None,
    ) -> Optional[str]:
        """Edits an existing media message in-place using Telegram's editMessageMedia API.
        If a cached Telegram file_id string is provided, zero bytes are uploaded.
        Returns the active Telegram file_id."""
        if not self.is_configured():
            return None
        is_file_id = isinstance(media_path_or_file_id, str) and not Path(media_path_or_file_id).is_file()
        if not is_file_id and cache_key:
            # The same image was uploaded before: its file id, never the bytes again (TG-G3 review S3: a return to
            # the same film page re-uploaded its sheet). Only for a key that names the file's own bytes (it ends in
            # their sha256): a key that names a slot (a run's cover) would show an older upload (TG-G3 review R5).
            from .credits import sha256_file
            if cache_key.rpartition(":")[2] == sha256_file(Path(media_path_or_file_id)):
                cached = self.db.get_cached_telegram_media(cache_key)
                if cached:
                    media_path_or_file_id, is_file_id = cached, True
        media_input = {
            "type": "photo",
            "media": media_path_or_file_id if is_file_id else "attach://photo_file",
            "caption": safe_html_truncate(operator_text(_MASKER.mask(caption)), 1024),
            "parse_mode": "HTML",
        }
        data = {
            "chat_id": self.chat_id,
            "message_id": message_id,
            "media": json.dumps(media_input),
        }
        if buttons:
            markup = {"inline_keyboard": format_responsive_keyboard(buttons)}
            data["reply_markup"] = json.dumps(markup)

        try:
            if is_file_id:
                res = self._api("editMessageMedia", data=data)
            else:
                path = Path(media_path_or_file_id)
                with open(path, "rb") as f:
                    res = self._api("editMessageMedia", data=data, files={"photo_file": f})

            new_file_id = None
            if isinstance(res, dict) and res.get("photo"):
                new_file_id = res["photo"][-1].get("file_id")
                if new_file_id and cache_key:
                    self.db.set_cached_telegram_media(cache_key, new_file_id, "photo")
            # QF-206: an acknowledged edit is a success even with no photo in the answer: Telegram's "message is not
            # modified" (the same cover chosen again, answered by _api as {"message_not_modified": True}) was taken
            # for a failure, and the Covers fallback then drew a reply without its Lock and Back buttons.
            return new_file_id or str(media_path_or_file_id)
        except Exception as e:
            if "message is not modified" in str(e).lower():
                return str(media_path_or_file_id)
            if "message to edit not found" in str(e).lower():
                self._missing_messages.add(message_id)   # gone: a panel's picture is sent fresh (send_photo, D-06)
            log.warning("editMessageMedia failed: %s", _MASKER.mask(str(e)))
            return None

    def register_commands(self) -> bool:
        """Registers bot commands with Telegram for native autocomplete and the Menu button."""
        if not self.is_configured():
            return False
        from .telegram_commands import menu
        commands = menu()
        try:
            self._api("setMyCommands", json={"commands": commands})
            return True
        except Exception as e:
            log.warning("Could not set Telegram commands: %s", e)
            return False

    def _api(self, method: str, timeout: float = 30, **kwargs) -> Dict[str, Any]:
        from .telegram_presentation import format_payload
        if not kwargs.get("files"):
            kwargs.pop("files", None)
        if method in _KEYBOARD_EDITS and isinstance(kwargs.get("data"), dict) and not self._keeps_dashboard_keyboard(
                method, kwargs["data"]):
            return {}   # an edit that would strip the dashboard's buttons is not sent (rc-dashfix)
        for field in ("data", "json"):
            if isinstance(kwargs.get(field), dict):
                from .telegram_state import prepare
                kwargs[field] = prepare(self.db, self._with_first_line(method, format_payload(method, kwargs[field])))
        rest = self._cut_long_text(method, kwargs)
        if rest is not None:   # one card in two messages: the first part, then what follows with its buttons
            self._api(method, timeout, **kwargs)
            return self._api(method, timeout, **rest)
        # Edits address an existing message, so a connection retry cannot create a
        # second card. Sending/uploading a new message is deliberately excluded.
        retry_edit = method in {"editMessageMedia", "editMessageText", "editMessageCaption", "editMessageReplyMarkup"}
        streams = []
        for attachment in kwargs.get("files", {}).values():
            stream = attachment[1] if isinstance(attachment, tuple) else attachment
            if hasattr(stream, "tell") and hasattr(stream, "seek"):
                streams.append((stream, stream.tell()))
            elif not isinstance(stream, (bytes, str)):
                retry_edit = False
        edit = method.startswith("editMessage")
        uncertain = TelegramMediaEditUncertain if method == "editMessageMedia" else TelegramEditUncertain
        ambiguous = False   # an earlier attempt of this edit may have been applied: no later answer undoes that
        for attempt in range(3):
            try:
                resp = _post(f"{self.base_url}/{method}", timeout=timeout, **kwargs)
            except requests.RequestException as e:  # its message carries the URL, and so the token
                interrupted = isinstance(e, (requests.ConnectionError, requests.Timeout))
                if interrupted:   # it may have arrived: the chat may have moved
                    self._chat_moved(method, kwargs.get("data") or kwargs.get("json") or {})
                if retry_edit and attempt < 2 and interrupted:
                    ambiguous = True
                    for stream, position in streams:
                        stream.seek(position)
                    log.info("Telegram %s connection interrupted; retrying the existing message edit.", method)
                    time.sleep(0.5 * (attempt + 1))
                    continue
                error = (uncertain if edit and (interrupted or ambiguous)
                         else TelegramTransient if interrupted else RuntimeError)
                raise error(f"Telegram {method} failed: {_MASKER.mask(str(e))}") from None
            try:
                answer = self._api_answer(method, resp, kwargs, attempt)
                self._chat_moved(method, kwargs.get("data") or kwargs.get("json") or {})
                return answer
            except _Retry:
                continue
            except TelegramRateLimited:
                if ambiguous:
                    raise uncertain(f"Telegram {method} failed after an interrupted attempt: rate-limited") from None
                raise
            except RuntimeError as e:
                # a 5xx: it may have been done. A 429 was not, but it is the same error here: one more wait at most
                if isinstance(e, (TelegramTransient, TelegramEditUncertain)):
                    self._chat_moved(method, kwargs.get("data") or kwargs.get("json") or {})
                if ambiguous and edit and not isinstance(e, TelegramEditUncertain):
                    raise uncertain(f"{e} (after an interrupted attempt)") from None
                raise
        if ambiguous:
            raise uncertain(f"Telegram {method} failed after an interrupted attempt: still rate-limited")
        raise RuntimeError(f"Telegram {method} failed: still rate-limited")

    @staticmethod
    def _cut_long_text(method: str, kwargs: dict[str, Any]) -> dict[str, Any] | None:
        """rc92: a plain text (the retry of a refused HTML one; the HTML is cut where it is formatted) that its first
        line pushed over Telegram's limit. A new message is cut in two at a line or a word: `kwargs` keeps the first
        part, without the buttons, and what the second is sent with is returned. An edit has no second message: its end
        is cut with "…". None: nothing to send after it."""
        field = next((k for k in ("data", "json") if isinstance(kwargs.get(k), dict)), "")
        data = kwargs.get(field) or {}
        text = str(data.get("text") or "")
        if method not in ("sendMessage", "editMessageText") or data.get("parse_mode") or _tg_len(text) <= 4096:
            return None
        part = text.encode("utf-16-le")[:2 * 4095].decode("utf-16-le", "ignore")
        if method == "editMessageText":
            kwargs[field] = {**data, "text": part + "…"}
            return None
        at = max(part.rfind("\n"), part.rfind(" "))
        part = part[:at] if at > 2048 else part
        kwargs[field] = {k: v for k, v in data.items() if k != "reply_markup"} | {"text": part}
        return {**kwargs, field: {**data, "text": text[len(part):].lstrip()}}

    def _with_first_line(self, method: str, data: dict[str, Any]) -> dict[str, Any]:
        """rc92: every card's first line says LIVE or TEST, from the token this bot uses (bot_identity). Put on where
        the card leaves for Telegram, so no screen can miss it and none compares its text with it. A line that names
        the bot already (the pinned card's, an alert's) stays as it is; an album's pictures carry none."""
        from .bot_identity import first_line, tag
        mark = tag(self.bot_token)
        field = "text" if method in ("sendMessage", "editMessageText") else "caption" if method in (
            "sendPhoto", "sendVideo", "sendAudio", "editMessageCaption") else ""
        if not mark or not (field or method == "editMessageMedia"):
            return data
        from .control import runs_are_dry
        line = first_line(self.bot_token, not runs_are_dry(self.db))

        def led(text: Any, limit: int, html_text: bool) -> str:
            if str(text or "").startswith(mark):
                return str(text)
            head = line if html_text else re.sub(r"<[^>]+>", "", line)
            room = limit - len(head) - 2
            if html_text and _tg_len(str(text or "")) > room:
                text = safe_html_truncate(str(text), room)
            return f"{head}\n\n{text}" if text else head
        out = dict(data)
        if method == "editMessageMedia":
            try:
                media = json.loads(out["media"])
            except (KeyError, TypeError, ValueError):
                return data
            if not media.get("caption"):
                media["parse_mode"] = "HTML"
            media["caption"] = led(media.get("caption"), 1024, media.get("parse_mode") == "HTML")
            return {**out, "media": json.dumps(media)}
        if field == "caption" and not out.get("caption"):
            out["parse_mode"] = "HTML"
        if field in out or field == "caption":
            out[field] = led(out.get(field), 4096 if field == "text" else 1024, out.get("parse_mode") == "HTML")
        return out

    @staticmethod
    def _without_first_lines(update: dict[str, Any]) -> None:
        """The bot's own card as an update brings it back (the one tapped, the one replied to), without the first line
        that _with_first_line gave it: what reads a card's text reads what the bot wrote."""
        from .bot_identity import without_first_line
        for card in ((update.get("callback_query") or {}).get("message"),
                     (update.get("message") or {}).get("reply_to_message")):
            for field in ("text", "caption"):
                if isinstance(card, dict) and isinstance(card.get(field), str):
                    card[field] = without_first_line(card[field])

    _typed_id: Any = None      # the message being read (poll thread), and it again once it stays (keep_words)
    _typed_kept: Any = None

    _chat_moved_at = 0.0

    def _chat_moved(self, method: str, data: dict[str, Any]) -> None:
        """rc92: notes when the bot last moved what the operator sees around the review card: a message sent (they
        arrive under it), a message deleted, an edit of a message below it, whose height may change. Its own drawings
        are noted with it (ReviewPanel shown_at), and an edit above it is not counted: Telegram's apps keep the
        message on the screen where it is. A send or a deletion is noted in the database too, so the process that
        reads the taps sees those of a run's own process (its progress panel, sent under the review). Another
        process's edits are not: the progress panel is redrawn every minute at the same height, and each redraw would
        hold back an honest tap."""
        if method.startswith("editMessage"):
            from .telegram_layout import slot_message
            card = slot_message(self.db, "review") if clean_chat() else None
            try:
                moved = bool(card) and int(data.get("message_id") or 0) > int(card)
            except (TypeError, ValueError):
                moved = False
        else:
            moved = method.startswith("deleteMessage") or (method.startswith("send") and method != "sendChatAction")
            if moved and clean_chat():
                from .review_panel import CHAT_MOVED
                try:
                    self.db.set_setting(CHAT_MOVED, repr(time.time()))
                except (sqlite3.Error, AttributeError) as e:   # Telegram did it: its answer is never lost for this
                    log.warning("Could not note that the chat moved: %s", e)
        if moved:
            self._chat_moved_at = time.time()

    _heard_at: float | None = None

    def _heard_from_telegram(self, received: float) -> None:
        """rc92: Telegram answered a poll. After a start, or more than SILENCE_SECONDS without an answer, taps made
        meanwhile arrive now, and Telegram does not say when they were made. So the number an Approve must carry
        changes before any of them is read: they carry the old one and are only answered "Not approved yet". The card
        is drawn again with the new number. Every other button counts as before."""
        last = self._heard_at
        if last is not None and 0 <= received - last <= SILENCE_SECONDS:
            self._heard_at = received
            return
        import secrets

        from .review_panel import APPROVE_NUMBER
        self.db.set_setting(APPROVE_NUMBER, secrets.token_hex(3))
        self._heard_at = received   # only once the number is saved: until then the next poll must change it
        self._queue_navigation(self.review.renumber)

    def _answer_old_button(self, cq: dict[str, Any]) -> bool:
        """An old or unknown button (old_button): written as ignored, answered OLD_BUTTON, and its page opened: the
        review it was on, the panel it was on, else the dashboard. Nothing it named is run. False for any other."""
        data = str(cq.get("data") or "")
        if not old_button(data):
            return False
        self._audit_tap(cq, ignored=True)
        self._answer_callback(cq["id"], OLD_BUTTON)
        if _ITEM_ACTION.get() is not None:   # a notification's own old button: its page says so
            self._item_outcome(False, OLD_BUTTON)
            return True
        from .telegram_layout import NOTIFICATIONS, slot_message
        action, _, rest = data.partition(":")
        tapped = self._current_panel((cq.get("message") or {}).get("message_id"))
        if clean_chat():
            run_id = self.db.resolve_run(rest.partition(":")[0]) if action in OLD_APPROVE else None
            if run_id and self.review.show(run_id):
                return True
            if tapped and tapped == self.review.message() and self.review.refresh():
                return True
            if tapped and tapped == slot_message(self.db, NOTIFICATIONS):
                self.layout.redraw()
                return True
        self.show_dashboard()
        return True

    def _keeps_dashboard_keyboard(self, method: str, data: dict) -> bool:
        """rc-dashfix's guard, drop-only: it never adds or changes buttons. It reads only the LIVE dashboard message
        (never an old copy aliased to it, such as a re-post's tombstone), and only an edit with an empty or missing
        keyboard while the dashboard's record has buttons (in Telegram an edit without reply_markup removes them):
        a keyboard-only edit (a strip, the class of the dev bug of 2026-12-07) is not sent (False); a text or caption
        edit is sent as asked, its caller named in the log, so a regression shows there."""
        try:
            markup = data.get("reply_markup")
            markup = json.loads(markup) if isinstance(markup, str) else markup
            if (markup or {}).get("inline_keyboard"):
                return True
            message_id = int(data.get("message_id") or 0)
            stored = self.db.get_setting("telegram_dashboard_id") if hasattr(self.db, "get_setting") else None
            if not (message_id and stored and stored.isdigit() and self._current_panel(int(stored)) == message_id
                    and self._current_panel(message_id) == message_id):
                return True   # not the live dashboard: an old copy, a tombstone, a card
            recorded = ((getattr(self, "_content", {}) or {}).get(message_id) or (None, None))[1]
        except (TypeError, ValueError, AttributeError):
            return True   # not a shape this guard reads: the edit goes as asked
        if not recorded:
            return True
        if method == "editMessageReplyMarkup":
            log.warning("Not removing the dashboard's buttons (message %s): it shows a screen with buttons.",
                        message_id)
            return False
        import traceback
        caller = " < ".join(f"{f.name}:{f.lineno}" for f in reversed(traceback.extract_stack(limit=8)[:-2]))
        log.warning("The dashboard's %s (message %s) has no buttons while its screen had some (from %s).",
                    method, message_id, caller)
        return True

    def _api_answer(self, method: str, resp, kwargs: dict, attempt: int):
        """One answer of _api's loop: the result, _Retry to try again, or the error."""
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        retry_after = (data.get("parameters") or {}).get("retry_after")
        if method == "editMessageText" and resp.status_code == 429 and retry_after:
            # A text edit is not waited for here: edit_message_text holds that message's edits for the time
            # Telegram gave and then sends the latest content once. Waiting and retrying in place blocked the
            # run for 16 s an edit and was refused again (production 2026-10-26: 25 refusals in 40 minutes).
            raise TelegramRateLimited(method, retry_after, str(data.get("description", "")))
        # Flood control (HTTP 429): wait as told, briefly, then retry. Uploads are not resent (their
        # file handles are consumed), and a long wait is left to the caller.
        if method != "answerCallbackQuery" and resp.status_code == 429 and retry_after and retry_after <= 30 and attempt < 2 and "files" not in kwargs:
            log.info("Telegram %s rate-limited; retrying in %ss.", method, retry_after)
            from . import slowdown
            slowdown.note("Telegram is rate-limiting the bot, waiting")
            time.sleep(float(retry_after))
            raise _Retry()
        if method.startswith("editMessage") and "message is not modified" in str(data.get("description", "")):
            return data.get("result") or {"message_not_modified": True}
        if not resp.ok or not data.get("ok"):
            uncertain = TelegramMediaEditUncertain if method == "editMessageMedia" else TelegramEditUncertain
            error = (uncertain if method.startswith("editMessage") and resp.status_code >= 500
                     else TelegramTransient if resp.status_code >= 500 or resp.status_code == 429 else RuntimeError)
            raise error(f"Telegram {method} failed: HTTP {resp.status_code} {data.get('description', '')}")
        result = data["result"]
        if method in {"sendMessage", "sendPhoto", "sendAudio", "sendVideo", "sendMediaGroup"}:
            from .telegram_state import put
            payload = kwargs.get("data") or kwargs.get("json") or {}
            caption = html.unescape(re.sub(r"<[^>]+>", "", str(payload.get("text") or payload.get("caption") or "")))
            named = re.search(r"\brun_[\w]+", caption)
            run_id = named[0] if named and self.db.get_run(named[0]) else None
            for message in result if isinstance(result, list) else [result]:
                if isinstance(message, dict) and message.get("message_id"):
                    put(self.db, "outbound", f"{self.chat_id}:{message['message_id']}", message['message_id'])
                    if run_id:
                        put(self.db, "message-run", f"{self.chat_id}:{message['message_id']}", run_id)
        if method in {"sendMessage", "sendPhoto", "sendAudio", "sendVideo", "sendMediaGroup", "editMessageMedia"}:
            # Each card's kind, so a later edit uses the method its message takes (_record_kind).
            for message in result if isinstance(result, list) else [result]:
                if isinstance(message, dict) and type(message.get("message_id")) is int:
                    self._record_kind(message["message_id"], media=method != "sendMessage")
        return result

    @staticmethod
    def release_lines(report: Optional[Dict[str, Any]], cap: Optional[int] = None) -> str:
        """The release gate's measured values and verdict, for the review card (nothing assumed)."""
        if not report or not report.get("checks"):
            return "🚦 <b>Release gate:</b> <i>unavailable</i>\n"
        e = html.escape
        checks = {c["name"]: c for c in report.get("checks", [])}
        measured = []
        dur = re.search(r"Measured ([\d.]+)s", str((checks.get("duration") or {}).get("detail", "")))
        if dur:
            measured.append(f"{float(dur.group(1)):.1f} s")
        loud = (checks.get("loudness") or {}).get("detail")
        if isinstance(loud, dict) and loud.get("integrated_lufs") is not None:
            measured.append(f"{loud['integrated_lufs']} LUFS, peak {loud.get('true_peak_dbtp')} dBTP")
        drift = re.search(r"Measured ([\d.]+)ms", str((checks.get("sync_drift") or {}).get("detail", "")))
        if drift:
            measured.append(f"A/V drift {float(drift.group(1)):.0f} ms")
        open_checks = [c for c in report.get("checks", []) if c.get("status") != "pass"]
        minor = [c for c in report.get("checks", []) if c.get("status") == "pass" and c.get("minor")]
        if not open_checks and minor:
            # Minor audit findings allowed through (MINOR_FINDINGS_BLOCK_RELEASE=false): shown for the reviewer.
            from .hold_advice import REVIEW
            from .release import check_problems
            found = "\n".join(_capped([f"• {e(c['name'])}: {e(p)}" for c in minor for p in check_problems(c, surface=REVIEW)], cap))
            line = f"🚦 <b>Release gate:</b> ✅ all checks pass · minor findings, not blocking:\n<blockquote expandable>{found}</blockquote>\n"
        elif not open_checks:
            line = "🚦 <b>Release gate:</b> ✅ all checks pass\n"
        else:
            # What was found, in its own words (the card said "visual_checks: fail (… (>1.2s)'})" and
            # Approve led to a failure notice: 2026-10-24 production run).
            from .hold_advice import REVIEW
            from .release import blocking_checks, check_problems
            blocking = sorted(blocking_checks(report, dry_run=report.get("dry_run", False)),
                              key=lambda c: c.get("status") != "fail")   # a failed check before one awaiting review
            blocked = bool(blocking)
            # What blocks first, then what does not (dev, 2026-10-27, Trepanation: ten files awaiting rights
            # review came first and the blocking visual_checks finding was cut off behind "…and 10 more").
            later = [c for c in open_checks if not any(c is b for b in blocking)]
            # A blocked check's minor findings are notes, after every reason (production, rc72, 2026-10-29: a minor
            # photo note was listed as a reason the release was blocked).
            found = "\n".join(_capped([f"• {e(c['name'])}: {e(p)}" for c in blocking for p in check_problems(c, surface=REVIEW)]
                                      + [f"• {e(c['name'])}" + (" (not blocking)" if blocked else "") + f": {e(p)}"
                                         for c in later for p in check_problems(c, surface=REVIEW)]
                                      + [f"• {e(c['name'])} (minor, not blocking): {e(p)}"
                                         for c in open_checks for p in check_problems(c, "notes", surface=REVIEW)]
                                      # the operator's old-master note (QF-10b) and QF-88's notes are shown even when another
                                      # check blocks: it says what a re-render will also fix
                                      + [f"• {e(c['name'])} (note, not blocking): {e(p)}"
                                         for c in report.get("checks", [])
                                         if c.get("status") == "pass" and (c.get("grandfathered") or c.get("note"))
                                         for p in check_problems(c, surface=REVIEW)], cap))
            # QF-88: a held flash stretch alone is not a defect found; it waits for the operator's look.
            # Only a pure hold: a flash check with a failing interval is blocked, not held (round 7).
            held = blocked and all(c.get("name") == "picture_flash" and c.get("hold") and c.get("status") == "needs_review"
                                   and not c.get("intervals") for c in blocking)
            line = ("⏸ <b>Release gate:</b> held: possible flash; needs your look. Nothing posts until you have "
                    "looked and cleared it (<code>review clear-flash</code>), or it is re-rendered.\n" if held else
                    "⛔ <b>Release gate:</b> blocked. This version can't be posted: Edit, Regenerate or Reject it.\n"
                    if blocked else "⚠️ <b>Release gate:</b> needs review before a live post.\n")
            line += f"<blockquote expandable>{found}</blockquote>\n"
        if measured:
            line += f"📏 <b>Measured:</b> <code>{e(' · '.join(measured))}</code>\n"
        return line

    @staticmethod
    def format_card_text(
        script_payload: Dict[str, Any],
        run_id: str,
        release: Optional[Dict[str, Any]] = None,
        reserve: int = 0,
    ) -> str:
        """HTML review card (Telegram message limit is 4,096 characters), always one message: the narration
        and the captions come first; when the findings leave them no room, each folded list is shortened
        to its first items and "…and N more" (a long Wieliczka card lost its narration and both captions,
        then was paged as plain text with buttons that failed: review of 2026-10-25)."""
        card, _ = TelegramApprovalBot._ai_layout(script_payload, run_id, release, reserve)
        return card

    @staticmethod
    def _card_with_note(script_payload: dict[str, Any], run_id: str, release: dict[str, Any] | None,
                        regen: str | None) -> str:
        """The review card with a regeneration's note: whole, unless the whole note would cost the narration its
        place (format_card_text's "[shortened:"); then the longest note, cut at a sentence or a word end with "…",
        that keeps it (rc88: the note is stored whole, no longer capped at 160 characters)."""
        def card(note: str) -> str:
            return TelegramApprovalBot.format_card_text({**script_payload, "_regeneration_note": note} if note
                                                        else script_payload, run_id, release=release)
        whole = card(regen or "")
        if not regen or "[shortened:" not in whole or "[shortened:" in card(""):
            return whole
        from .telegram_pages import _units, shorten_plain
        lo, hi = 0, _units(regen)
        while lo < hi:   # the most room the note can have with the narration whole
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if "[shortened:" not in card(shorten_plain(regen, mid)) else (lo, mid - 1)
        return card(shorten_plain(regen, max(lo, 1)))

    @staticmethod
    def _ai_layout(script_payload: dict[str, Any], run_id: str, release: dict[str, Any] | None,
                   reserve: int) -> tuple[str, int]:
        """(the card, the room its narration, captions and findings were fitted in). With the AI-label record
        (QF-65a) the brief AI line is a fact of the card: it does not change what else Approve's lines show (the slot
        line and the "Also posted" list or count, as the card without the record lays them out, the narration's
        old AI line included), unless keeping them would cost what QF-42 keeps (the last point):
        - when the QF-42 fit leaves room for it with those lines unchanged, the fit is untouched;
        - otherwise the fit gives up the line's room from what the card without the record fills, and when a fit
          step (a finding list's cap) frees more than that, the publish lines are held to the room they had
          (_with_publish_lines' `shift`);
        - what QF-42 keeps comes first (_qf42_kept: the narration whole, every caption named, the credits' lines,
          the caption previews): when giving up the line's room would cost one of them, the fit takes the room still
          left under the page cap with the publish lines unchanged; when no fit does, the card keeps QF-42's fit and
          the slot line or the "Also posted" count that no longer fits goes to the reply (needs_publish_reply), never
          a caption or the narration. A lost caption preview alone (the caption still named, "see Edit") is the
          line's accepted cost on the waiting card;
        - the decided card (`reserve`: its badge) stays in CARD_PAGE_LIMIT less the badge and has no slot line or
          "Also posted" count to give: where the line's room would cost what QF-42 keeps, it is QF-42's card with
          the line under its title only where that card still has room for it (round 3, QF-65b). A card QF-42 cannot
          fit in its page (its floor) has no line."""
        limit = CARD_PAGE_LIMIT - max(0, reserve)
        posted = script_payload.get("_publish_copy")
        natural = TelegramApprovalBot._fitted_card(script_payload, run_id, release, limit)
        if not isinstance(posted, dict):
            return natural, limit
        need = ai_line_room(posted)
        card = _with_publish_lines(natural, posted, limit, reserve)
        if not need:
            return card, limit
        from .telegram_pages import PAGE_ABOVE
        bare = {k: v for k, v in posted.items() if k not in ("ai_label", "ai_label_photos")}
        bare_payload = {**script_payload, "_publish_copy": bare}
        before_fit = TelegramApprovalBot._fitted_card(bare_payload, run_id, release, limit)
        bare_card = _with_publish_lines(before_fit, bare, limit, reserve)
        before = _publish_lines_shown(bare_card)
        # The page the card fills: one message under PAGE_ABOVE; the decided card stays in the badge's room (QF-43).
        cap = limit if reserve > 0 else PAGE_ABOVE
        if _tg_len(card) <= cap and _publish_lines_shown(card) == before:
            return card, limit

        def laid_out(fit_limit: int) -> tuple[str, str]:
            fitted = TelegramApprovalBot._fitted_card(script_payload, run_id, release, fit_limit)
            shift = max(0, _tg_len(before_fit) - (_tg_len(fitted) + need))
            return fitted, _with_publish_lines(fitted, posted, limit, reserve, shift=shift)

        def on_page(text: str) -> str:
            """The card within `cap`, or the line goes to the reply: QF-42's fit cannot shrink below the page less
            the line (its floor; a long name's Approved badge on 2 of 140 real decided renders, QF-65a round 3)."""
            return _without_ai_line(text) if _tg_len(text) > cap else text

        fit_limit = max(0, _tg_len(before_fit) - need)
        fitted, laid = laid_out(fit_limit)
        if _qf42_kept(fitted, before_fit):
            return on_page(laid), fit_limit
        if reserve > 0:
            # The decided card (rebuilt with its badge, _render_decision) has no slot line or "Also posted" count to
            # give, and its page is the badge's room (QF-43): where the line's room would cost what QF-42 keeps (a
            # caption or the whole narration on up to 33 of 860 fixture shapes, QF-65a round 2 review), it is QF-42's
            # card without the line, its publish lines as that card lays them out (and without the narration's old
            # AI line, which the record replaces). The AI line, whole or else brief, is then put back under the title
            # where that card still has room for it in the badge's room (QF-65b): the line is the only change, so it
            # costs QF-42 nothing (the reviewer's real decided renders without the line: 11 -> 8).
            plain = _without_ai_line(bare_card)
            for line in (_ai_label_line(posted), _ai_label_line(posted, brief=True)):
                trial = _under_title(plain, line)
                if trial != plain and _tg_len(trial) <= limit:
                    return trial, limit
            return plain, limit
        # The line's own room would cost what QF-42 keeps (a caption's preview or its "see Edit" pointer, the whole
        # narration, the credits' lines: a real card lost its caption's pointer, QF-65a round 2): the fit takes the
        # room the page still has under `cap` with the publish lines as the card without the record shows them.
        roomy = min(limit, cap - need - (_tg_len(bare_card) - _tg_len(before_fit)))
        if roomy > fit_limit:
            fitted_r, laid_r = laid_out(roomy)
            if (_qf42_kept(fitted_r, before_fit) and _tg_len(laid_r) <= cap
                    and _publish_lines_shown(laid_r) == before):
                return laid_r, roomy
        if not _qf42_kept(fitted, before_fit, previews=False) and _tg_len(card) <= cap:
            return card, limit   # no fit keeps a caption named or the narration whole: the publish lines go to the reply
        return on_page(laid), fit_limit

    @staticmethod
    def _fitted_card(script_payload: dict[str, Any], run_id: str, release: dict[str, Any] | None, limit: int) -> str:
        """The card in `limit`, fitted as QF-42 fits it. What else Approve posts and the slot it books are laid out
        afterwards, in the room this leaves (_with_publish_lines), so they cost the narration, the captions and the
        findings nothing (review of QF-43 on 30 real cards)."""

        def first_fit(credits: bool, previews: int = 0) -> tuple:
            card = ""
            for cap in (None, 4, 3, 2, 1, 0):
                card = TelegramApprovalBot._card_text(script_payload, run_id, release, cap, limit, credits=credits)
                # The narration whole first; the findings are shortened only as far as that needs; the captions
                # take what is left (the long caption is clipped, "full text: Edit", as before). Every caption
                # credit keeps its own line (QF-42), in the shortest form at worst (_card_text's credits).
                captions = all(f"<b>{label}:</b>" in card for key, label in (("caption", "Caption"), ("carousel_caption", "Carousel caption"))
                               if script_payload.get(key))  # at least its first lines, or where to read it
                if ("[shortened:" not in card and captions and CREDITS_UNLISTED not in card
                        and _tg_len(card) <= limit and _caption_previews(card) >= previews):
                    return card, True
            return card, False

        card, fits = first_fit(True)
        if not fits or CREDITS_HEAD not in card:
            return card
        # The credits list costs no caption the preview the card without it shows (review of QF-42: six cards lost
        # theirs): the findings are shortened further first, when that gives it back.
        target = _caption_previews(first_fit(False)[0])
        if _caption_previews(card) >= target:
            return card
        better, fits = first_fit(True, target)
        return better if fits else card

    @staticmethod
    @names_topic_of("script_payload")   # its photos by their /photos sheet numbers (r5 item 6)
    def _card_text(script_payload: Dict[str, Any], run_id: str, release: Optional[Dict[str, Any]], cap: Optional[int],
                   limit: int = CARD_PAGE_LIMIT, credits: bool = True, extras: bool = False) -> str:
        """The review card at findings cap `cap`. `credits=False`: the card as it was before the credits list
        (QF-42), each credit line only inside its caption: format_card_text's measure of the captions' room.
        `extras`: with the whole "Also posted" list (QF-43), as the reply under the card has it."""
        e = html.escape
        # What Approve posts, as each platform receives it (QF-43: publishable.card_record, added by
        # send_review_card): the caption after the illustration disclosure, the hashtags from the topic's list. A
        # carousel posting the Reel caption (a script without its own) is in the "Also posted" list, not repeated.
        posted = script_payload.get("_publish_copy")
        copy = (posted or {}).get("copy") or {} if isinstance(posted, dict) else {}
        if isinstance(posted, dict):
            script_payload = {**script_payload, **{key: copy[label] for key, label in (
                ("title", "reel.title"), ("caption", "reel.caption"), ("carousel_caption", "carousel.instagram"),
                ("first_comment", "reel.first_comment")) if label in copy and (key != "carousel_caption"
                                                                               or script_payload.get(key))}}
        loc = script_payload.get("location") or {}
        place = ", ".join(e(str(v)) for v in (loc.get("name"), loc.get("country")) if v)
        regen = script_payload.get("_regeneration_note")  # added by send_review_card for a regenerated run
        audits = script_payload.get("fact_audits") or []
        from .models import GOOD_VERDICTS
        flagged = [a for a in audits if a.get("verdict") not in GOOD_VERDICTS]
        sources = script_payload.get("sources", [])[:4]
        conf = script_payload.get("consensus_confidence")
        integrity = f"🛡️ <b>Integrity score:</b> {conf}% (Pass — {len(flagged)} hedged)" if not flagged else f"⚠️ <b>Integrity alert:</b> {conf}% ({len(flagged)} disputed/hedged)"

        if not audits or conf is None:
            integrity = "⚠️ <b>Integrity:</b> verification not recorded"
        # Every image credit the captions carry, each on its own line in its own folded list (QF-42): they were only
        # inside the caption block, which a long caption clips or replaces with "too long for this card".
        # The list has a length budget (review of QF-42: whole lines, two URLs each, pushed real cards past Telegram's
        # 4,096): it is filled after the narration, in the longest of _credit_card_line's forms that fits.
        from .credits import split_attribution
        credit_lines = list(dict.fromkeys(line.strip() for key in ("caption", "carousel_caption")
                                          for line in split_attribution(script_payload.get(key) or "")[1])) if credits else []
        credit_forms = []
        for form in range(4):
            shown = [_credit_card_line(x, form) for x in credit_lines]
            if form >= 2:  # a short form can repeat itself (five photos by one author): each once, with its count
                counts = Counter(shown)
                shown = [x if counts[x] == 1 else f"{x} (×{counts[x]})" for x in dict.fromkeys(shown)]
            credit_forms.append("\n" + listed(f"{CREDITS_HEAD} {len(credit_lines)}", [e(x) for x in shown])
                                + (f"\n<i>Shortened to fit: {CARD_LIST_MORE}</i>" if shown != credit_lines else "") + "\n")

        writer = origin_label(script_payload.get("origin", "?"), script_payload.get("llm_models"))   # rc-openai F2
        text = (
            f"🎬 <b>Master review</b>\n\n"
            f"📌 <b>{e(script_payload.get('title', ''))}</b>\n"
            + (f"🔄 <i>Regenerated · your feedback: {e(regen)}</i>\n" if regen else "")
            + (f"📍 <i>{place}</i>\n" if place else "") +
            f"⏱️ {script_payload.get('word_count', 0)} words · written by: <i>{e(writer)}</i>\n"
            f"{integrity}\n"
            + _second_check_line(script_payload.get("second_check"))
            + TelegramApprovalBot.release_lines(release, None if cap is None else max(cap, 2)) + "\n"
            "<blockquote expandable><b>Narration and timings:</b>\n<i>\x00NARRATION\x00</i>\n\n"
            f"<b>First comment:</b> <i>{e(script_payload.get('first_comment', ''))}</i>\n"
            # Everything Approve publishes is readable here (the caption and carousel caption were only
            # visible in the Edit template: 2026-10-23 UI review). Inside the collapsed section.
            # Filled last from whatever room the full narration leaves (format_card_text's end); Edit always
            # has the whole text.
            + ("\x00CAPTION\x00" if script_payload.get("caption") else "")
            + ("\x00CAROUSEL\x00" if script_payload.get("carousel_caption") else "")
            + (_posted_hashtags_line(posted) if isinstance(posted, dict) and not posted.get("documentary")
               else f"<b>Hashtags:</b> {e(' '.join(script_payload['hashtags']))}" if script_payload.get("hashtags")
               else f"<b>Tags:</b> {e(', '.join(script_payload.get('tags') or []))}") + "</blockquote>\n"
            + ("\x00CREDITS\x00" if credit_lines else "")
        )
        if extras and isinstance(posted, dict) and _also_posted(posted, copy):
            # Its own section (detail_messages' sections are split at a blank line). On the card it takes only the
            # room the fitted card leaves (_with_publish_lines); the reply under the card has it whole.
            text += "\n" + listed(ALSO_HEAD, _also_posted(posted, copy)) + "\n"
        poll = script_payload.get("poll") or {}
        if poll.get("question") and poll.get("options") and len(poll["options"]) >= 2:
            opts = [e(str(o)) for o in poll["options"]]
            text += f"📊 <b>Debate poll:</b> {e(poll['question'])} (A: {opts[0]} / B: {opts[1]})\n"
        # Whether the post carries the AI label and why, from the media Approve posts (QF-65a: the card's record,
        # publishable.card_record). The card lays it out with what else Approve posts (_with_publish_lines), so it
        # costs the narration nothing; the reply under the card (`extras`) has it whole. A card without the record
        # keeps the narration's line.
        ai_line = _ai_label_line(posted)
        if ai_line and extras:
            text += ai_line + "\n"
        elif not ai_line and script_payload.get("is_generated_by_ai"):
            text += "🤖 <b>AI transparency:</b> AI label sent with the post (each platform's AI-content label)\n"
        def _format_note(note_val: Any) -> str:
            if not note_val:
                return ""
            raw = str(note_val).replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "").strip()
            raw = operator_text(raw)   # a photo by its sheet number, never its file (r5 item 6)
            if ":" in raw:
                lbl, _, rest = raw.partition(":")
                # The emoji stays outside the bold, as on every other line of the card ("🛡️ <b>Integrity
                # score:</b>"): notes had it inside ("<b>🗂 Topic origin:</b>").
                icon, words = (lbl.split(" ", 1) + [""])[:2] if lbl and not lbl[0].isalnum() else ("", lbl)
                return (f"{e(icon)} " if icon else "") + f"<b>{e(words.strip())}:</b> {e(rest.strip())}"
            return e(raw)

        if script_payload.get("scene_plan_note"):  # first: a picture problem decides the review
            text += "\n" + _format_note(script_payload["scene_plan_note"])
        if script_payload.get("topic_origin_note"):
            text += "\n" + _format_note(script_payload["topic_origin_note"])
        if script_payload.get("fact_sheet_note"):
            text += "\n" + _format_note(script_payload["fact_sheet_note"])
        if script_payload.get("copy_check_note"):  # rc88: advisory copy checks, each sentence quoted
            text += "\n" + _format_note(script_payload["copy_check_note"])
        if script_payload.get("operator_copy_note"):  # rc93: what you corrected and this version does not have
            text += "\n" + _format_note(script_payload["operator_copy_note"])
        if script_payload.get("subject_note"):  # the script tells the topic's place, not its subject (L2): judge it
            text += "\n" + _format_note(script_payload["subject_note"])
        if script_payload.get("hook_signal_note"):  # an opening shipped without an early signal (QF-14): judge it
            text += "\n" + _format_note(script_payload["hook_signal_note"])
        if script_payload.get("payoff_note"):  # a payoff shipped naming no opening noun (QF-15): judge it
            text += "\n" + _format_note(script_payload["payoff_note"])
        if script_payload.get("hedge_note"):  # an opening, payoff or loop shipped qualified (QF-16): judge it
            text += "\n" + _format_note(script_payload["hedge_note"])
        if script_payload.get("trimmed_sentences"):  # said, so the reviewer can judge the flow without them
            where = list(script_payload.get("trimmed_from") or [])  # where each was read, beyond the narration
            where += [""] * (len(script_payload["trimmed_sentences"]) - len(where))
            text += "\n" + _format_note("✂️ Removed after the fact check blocked them: " + " ".join(
                f"“{x}”" + (f" ({w})" if w and w != "narration" else "")
                for x, w in zip(script_payload["trimmed_sentences"], where)))
        if script_payload.get("repaired_claims"):  # the last draft's blocked claims, edited once and checked again (L2)
            text += "\n" + _format_note("🩹 Rewritten after the fact check blocked them: " + " ".join(
                f"“{x}”" for x in script_payload["repaired_claims"]))
        if script_payload.get("picture_lines_note"):  # lines checked against the photos before the voice (2026-10-28)
            text += "\n" + _format_note(script_payload["picture_lines_note"])
        voice_flag = voice_overclaim_flag(run_id)   # QF-127: a saved "licensed" the licence table denies
        if voice_flag:   # in place of the saved note, which still says "Commercially Licensed"
            text += "\n" + html.escape(voice_flag)
        elif script_payload.get("voice_note"):
            text += "\n" + _format_note(script_payload["voice_note"])
        from .provider_watch import voice_change_line
        voice_change = voice_change_line(script_payload.get("voice_provider_review"))
        if voice_change:   # QF-77: its own line, shown whatever the voice line above says
            text += "\n" + _format_note(voice_change)
        if script_payload.get("models_note"):   # L-2: who wrote and who checked when Claude stood in for Gemini
            text += "\n" + _format_note(script_payload["models_note"])
        if script_payload.get("music_note"):
            text += "\n" + _format_note(script_payload["music_note"])
        if script_payload.get("motion_note"):
            text += "\n" + _format_note(script_payload["motion_note"])
        if script_payload.get("graphics_note"):
            text += "\n" + _format_note(script_payload["graphics_note"])
        if script_payload.get("thumbnail_note"):   # QF-23: the YouTube thumbnail's headline, never cut
            text += "\n" + _format_note(script_payload["thumbnail_note"])
        holds = layout_hold_lines(script_payload.get("layout_holds"))
        if holds:   # QF-23: a deck or graphic refused rather than drawn with its checked copy cut
            text += "\n" + listed(f"✋ Held, its text would not fit whole: {len(holds)}", [e(x) for x in holds], cap) + "\n"
        hedges = figure_hedge_lines(script_payload.get("figure_hedges"))
        if hedges:   # lane B c3c: a figure drawn with its signed hedge (it is drawn: never a hold)
            text += "\n" + listed(f"〰 Drawn with the signed hedge: {len(hedges)}", [e(x) for x in hedges], cap) + "\n"
        photo_holds = layout_hold_lines(script_payload.get("photo_holds"))
        if photo_holds:   # QF-65c: a deck whose every picture is AI-made is not made, never padded with one
            text += "\n" + listed(f"✋ Held, no real photo to draw on: {len(photo_holds)}",
                                  [e(x) for x in photo_holds], cap) + "\n"
        if script_payload.get("reconstruction_note"):
            text += "\n" + _format_note(script_payload["reconstruction_note"])
        if script_payload.get("footage_note"):
            text += "\n" + _format_note(script_payload["footage_note"])
        # Each outside photo whole, folded (operator, 2026-10-25: cut mid-word); a run made before the lines were
        # kept has them in its credits.
        photo_lines = script_payload.get("beat_image_lines") or [
            f"line {c.get('beat', '?')}: {str(c.get('looked') or c.get('title', '')).removeprefix('File:')}"
            for c in script_payload.get("beat_image_credits") or [] if isinstance(c, dict)]
        if photo_lines and script_payload.get("beat_image_note"):
            text += "\n" + listed(e(script_payload["beat_image_note"].partition(":")[0]), [e(x) for x in photo_lines], cap)
        elif script_payload.get("beat_image_note"):
            text += "\n" + _format_note(script_payload["beat_image_note"])
        if script_payload.get("source_note"):
            text += "\n" + _format_note(script_payload["source_note"]) + "\n"
        if script_payload.get("qa_summary"):  # already HTML-escaped by video_qa: its heading, then each issue folded
            head, *found = script_payload["qa_summary"].splitlines()
            text += "\n" + (listed(head, [x.lstrip("· ").strip() for x in found], cap) if found else head) + "\n"
        # The look at the stills and the cover (info findings: never a block) was kept but shown nowhere when
        # the gate passed (2026-10-24 review doc said they were on the card; audit 2026-10-25).
        notes = [i for i in ((script_payload.get("self_healing") or {}).get("issues") or [])
                 if isinstance(i, dict) and str(i.get("severity", "")).lower() == "info" and i.get("issue")
                 and not about_story(i)]
        # The graphic keyword check's notes (info since 2026-12-08) are about the Reel's own graphics, not the stills:
        # listed apart, in the words video_qa wrote for the operator (review of rc-decom1, F1)
        from .video_qa import REEL_GRAPHIC
        reel = [i for i in notes if i.get("card") == REEL_GRAPHIC]
        notes = [i for i in notes if i.get("card") != REEL_GRAPHIC]
        if reel:
            text += "\n" + listed(f"🎞 {REEL_GRAPHIC}s: {len(reel)} note(s)", cap=cap,
                                  items=[e(str(i["issue"])) for i in reel]) + "\n"
        if notes:
            # Each note whole, folded, as the gate's findings are (operator, 2026-10-25: cut mid-word at 160)
            text += "\n" + listed(f"👀 Look at the stills and cover: {len(notes)} note(s)", cap=cap, items=
                                  [f"{e(str(i.get('card') or i.get('type') or ''))}: {e(str(i['issue']))}" for i in notes]) + "\n"
        from .config import OUTPUT_DIR
        r_dir = (Path(OUTPUT_DIR) / str(run_id)).resolve() if run_id else None
        card_notes = (design_card_notes(r_dir) if r_dir is not None and r_dir.parent == Path(OUTPUT_DIR).resolve()
                      and r_dir.is_dir() else [])
        if card_notes:     # freeze panel M12 (3): e.g. a myth card whose correction drops every specific
            text += "\n" + listed(f"🃏 Design cards: {len(card_notes)} note(s)", [e(x) for x in card_notes], cap) + "\n"
        type_notes = (glyph_notes(r_dir) if r_dir is not None and r_dir.parent == Path(OUTPUT_DIR).resolve()
                      and r_dir.is_dir() else [])
        if type_notes:     # QF-94: a field set in a fallback face, or refused, is never silent
            text += "\n" + listed(f"🔤 Lettering: {len(type_notes)} note(s)", [e(x) for x in type_notes], cap) + "\n"
        if sources:
            text += "\n📚 " + "\n📚 ".join(e(s.get("url", "")) for s in sources) + "\n"
        cost_line = str(script_payload.get("_run_cost_line") or "").strip()
        if cost_line:
            text += f"\n{cost_line}"
        full = text + f"\n<i>Run ID (for the command line):</i> <code>{e(run_id)}</code>"  # code: Telegram linked the digits
        # A card over the page limit is paged as plain text and loses its collapsible script, so a long
        # (documentary) narration is shortened inside it instead; the full script is in the run folder.
        narration = script_payload.get("narration_script", "")
        unlisted = f"\n{CREDITS_UNLISTED} {len(credit_lines)}: {CARD_LIST_MORE}\n"  # no form of the list fits
        bare = full.replace("\x00CAPTION\x00", "").replace("\x00CAROUSEL\x00", "").replace("\x00NARRATION\x00", "")
        note = f" … [shortened: all {len(narration.split())} words are in the run's script_metadata.json]"
        # Room is kept for every credit's own line in the shortest form (the author: QF-42); on a card the notes
        # already fill (no word of the narration fits), for the count alone.
        room = limit - _tg_len(_said_once(bare.replace("\x00CREDITS\x00", credit_forms[-1] if credit_lines else "")))
        if credit_lines and room < _tg_len(e(narration)) and room <= _tg_len(e(note)):
            room = limit - _tg_len(_said_once(bare.replace("\x00CREDITS\x00", unlisted)))
        if _tg_len(e(narration)) > room:
            cut = narration
            while cut and _tg_len(e(cut)) + _tg_len(e(note)) > room:
                cut = cut[:-40].rsplit(" ", 1)[0]
            narration = cut + note
        full = full.replace("\x00NARRATION\x00", e(narration), 1)
        # The captions take only the room the narration leaves (adding them in full shortened the narration
        # of real cards: 2026-10-23 UI review); what does not fit says where the whole of it is.
        # Without its hashtags: they have their own line on the card (operator, 2026-10-25). Posted as written.
        captions = [(label, marker, without_hashtags(script_payload.get(key) or "")) for key, label, marker in (
            ("carousel_caption", "Carousel caption", "\x00CAROUSEL\x00"),
            ("caption", "Caption", "\x00CAPTION\x00")) if marker in full]  # the short one first
        if credit_lines:  # shown in the credits list
            captions = [(label, marker, split_attribution(value)[0]) for label, marker, value in captions]

        def caption_block(label: str, value: str, spare: int) -> tuple:
            """The caption's block in `spare` (whole, clipped at a word, or where to read it) and how many
            characters of its text it shows."""
            head = f"\n<b>{label}:</b>\n"
            block = head + e(value) + "\n"
            if _tg_len(block) <= spare:
                return block, len(value)
            fit = spare - _tg_len(head) - 30
            while fit >= 120:  # clipped at a word to the room (its escaped form can be longer than the clip)
                clipped = _clip_copy(value, fit)
                block = head + e(clipped) + "\n"
                if _tg_len(block) <= spare:
                    return block, len(clipped.removesuffix(" (full text: Edit)"))
                fit -= _tg_len(block) - spare
            block = head + CAPTION_TOO_LONG + "\n"  # else where to read it, when that fits
            return (block, 0) if _tg_len(block) <= spare else ("", 0)

        def fill(card: str) -> tuple:
            """`card` with its captions in the room left, and its score: (captions on the card, captions with a
            preview, characters of their text shown). A caption on the card, if only as where to read it, ranks
            ahead of another's preview (review of QF-42: Wieliczka dropped its carousel caption for a clipped main
            caption, though both "see Edit" lines fit)."""
            spare = limit - _tg_len(_said_once(card.replace("\x00CAPTION\x00", "").replace("\x00CAROUSEL\x00", "")))
            whole = [_tg_len(f"\n<b>{label}:</b>\n" + e(value) + "\n") for label, _, value in captions]
            heads = [_tg_len(f"\n<b>{label}:</b>\n") for label, _, _ in captions]
            # On a card with credits the short caption, filled first, may keep back the room of the main caption's
            # clipped preview, or of where to read it (review of QF-42: a whole carousel caption took the room, and
            # the caption read "too long for this card" or was left out): whichever shows the captions best.
            keeps = [[0] * len(captions)] + ([[min(w, h + 150) for w, h in zip(whole, heads)],
                                              [min(w, h + _tg_len(CAPTION_TOO_LONG + "\n")) for w, h in zip(whole, heads)]]
                                             if credit_lines else [])
            best = None
            for keep in keeps:
                out, left, score = card, spare, (0, 0, 0)
                for i, (label, marker, value) in enumerate(captions):
                    block, chars = caption_block(label, value, left - sum(keep[i + 1:]))
                    out, left = out.replace(marker, block, 1), left - _tg_len(block)
                    score = (score[0] + bool(block), score[1] + bool(block and (chars or not value)), score[2] + chars)
                if best is None or score > best[0]:
                    best = (score, out)
            return best[1], best[0]

        if credit_lines:
            # The credits next, in the longest form that leaves each caption a preview and the captions their text
            # (at most CARD_CAPTION_ROOM of it); else the form that shows the most of the captions (a shorter form
            # before a caption is dropped); the count alone, and where the lines are, only when no form fits (a
            # card the findings already fill: format_card_text then shortens those first).
            whole = sum(len(value) for _, _, value in captions)
            best = None
            for section in credit_forms:
                with_credits = full.replace("\x00CREDITS\x00", section, 1)
                if _tg_len(_said_once(with_credits.replace("\x00CAPTION\x00", "").replace("\x00CAROUSEL\x00", ""))) > limit:
                    continue
                card, score = fill(with_credits)
                if score[1] == len(captions) and score[2] >= min(whole, CARD_CAPTION_ROOM):
                    best = (score, card)
                    break
                if best is None or score > best[0]:
                    best = (score, card)
            full = best[1] if best else fill(full.replace("\x00CREDITS\x00", unlisted, 1))[0]
        else:
            full = fill(full)[0]
        return _said_once(full)

    def review_undelivered(self, run_id: str, approval: dict | None = None) -> bool:
        """Whether the run's pending review has no card in the chat because its delivery failed: the delivery's own
        "Review not delivered" item (or a failed Resend's) is open, and nothing delivered it since (review_delivered
        closes those)."""
        try:
            if approval is None:
                approval = self.db.get_approval(run_id) or {}
            return approval.get("decision") == "pending" and self._delivery_failed(run_id)
        except Exception as e:  # noqa: BLE001 - not known: the wait goes on as before
            log.debug("Could not tell whether the review of %s was delivered: %s", run_id, e)
            return False

    def _delivery_failed(self, run_id: str) -> bool:
        """The run's "Review not delivered" (or failed Resend) item is open: nothing delivered its review since."""
        from . import notifications as notes
        try:
            return any(notes.has_open(self.db, f"{key}:{run_id}") for key in ("undelivered", "review-lost"))
        except Exception as e:  # noqa: BLE001 - not known: treated as delivered, as before
            log.debug("Could not read the delivery items of %s: %s", run_id, e)
            return False

    def review_delivered(self, run_id: str) -> None:
        """The run's review is in the chat again: the items that asked for its Resend are done (QF-192: closed by the
        acknowledged delivery, never by the tap)."""
        from . import notifications as notes
        for key in (f"undelivered:{run_id}", f"review-lost:{run_id}", f"redraw-refused:{run_id}"):
            notes.close_key(self.db, key, notes.RESOLVED)

    def _review_undelivered(self, run_id, reason, *, revision=None, key="undelivered") -> None:
        """The item that offers Resend for review. `key`: "undelivered" ends the run's wait (_delivery_failed: no card
        is in the chat); "redraw-refused" does not (the card is there, only its redrawing is refused)."""
        from . import notifications as notes
        if revision is not None:
            current = self.db.get_approval(run_id) or {}
            if current.get("revision") != revision or current.get("decision") != "pending" or current.get("telegram_message_id"):
                return
        head, body = (("Your review card is out of date", "Telegram refuses to redraw it. Tap Resend for review, then "
                       "Approve on the new card.") if key == "redraw-refused" else
                      ("Review not delivered", "Approval is unavailable until the review is delivered.\n"
                       + html.escape(plain_reason(reason, 300))))
        notes.say(self.notify, f"⚠️ <b>{head}</b> · {html.escape(self.db.run_label(run_id))}\n\n{body}",
                  group="needs", key=f"{key}:{run_id}", run=run_id, replace=True,
                  subject=self.db.run_label(run_id),
                  buttons=[{"text": "Resend for review", "callback_data": f"resend:{self.db.run_key(run_id)}"}])

    def _review_window(self) -> dict[str, float]:
        """record_approval's window for a review delivered now: the coordinator's approval_window (the window the
        card states), so the review's expires_at is its true end from delivery (D-01); none when it is unknown."""
        sizer = getattr(self, "approval_window", None)
        try:
            return {"window_seconds": float(sizer())} if callable(sizer) else {}
        except Exception as e:  # noqa: BLE001 - the wait narrows the placeholder, as before
            log.debug("The review window was not sized at delivery: %s", e)
            return {}

    def send_approval_request(self, video_path: Path, thumbnail_path: Path, script_payload: Dict[str, Any], run_id: str) -> Optional[int]:
        """Delivers the review of what one Approve publishes, by the layout in use:
        - the clean chat (TELEGRAM_CLEAN_CHAT): the review joins the one review panel (review_panel.deliver);
        - V2 cards (TELEGRAM_CARDS_V2): one review video with its decision buttons, the rich details card under it
          (no buttons), then one alert in Needs you; a rich card that cannot be used falls back to the legacy card
          under the same video;
        - otherwise the legacy layout: the media, then the decision card, whose decisions name their revision.
        Each records the delivered bytes' proof with the message that decides. Review media may be saved by the
        operator (it is not sent protected)."""
        previous = self.db.get_approval(run_id) if hasattr(self.db, "get_approval") else None
        delivery_revision = self.db.record_approval(run_id, script_payload.get("topic_id", ""), only_pending=True,
                                                    **self._review_window())
        if delivery_revision is None:
            return None
        from .telegram_state import put, get as get_state_early
        put(self.db, "review-media", run_id, None)
        if not self.is_configured():
            log.warning("Telegram not configured. Review with: python main.py review approve|reject %s", run_id)
            return None
        earlier_card = (get_state_early(self.db, "review-messages", run_id) or [None])[-1]
        if clean_chat():
            pass   # the review panel is shared by every review waiting: its keyboard is redrawn, never stripped
        elif previous and previous.get("telegram_message_id"):
            self._strip_buttons(previous["telegram_message_id"])  # a resend leaves one live card
        elif isinstance(earlier_card, int):
            # An edit or a cover lock clears the approval's card id first, so the card the chat still showed
            # kept its buttons while the new one was delivered: two live review cards (prod, 2026-10-29).
            self._strip_buttons(earlier_card)
        run = self.db.get_run(run_id) if hasattr(self.db, "get_run") else None
        from .telegram_state import ReviewDelivery, review_matches, put, get as get_state
        try:
            video_path, thumbnail_path = Path(video_path).resolve(), Path(thumbnail_path).resolve()
            if not video_path.is_file() or not 0 < video_path.stat().st_size <= TELEGRAM_VIDEO_LIMIT_MB * 1024 * 1024:
                raise ValueError("A deliverable review video is required")
            delivery = ReviewDelivery.capture(self.db, run, video_path, thumbnail_path)
        except (ValueError, OSError) as e:
            self._review_undelivered(run_id, e, revision=delivery_revision)
            return None
        # The upload verifies the hashes captured before the gate ran, so a replacement cannot inherit its pass.
        release = read_gate(run["master_video_path"])
        if release or (previous or {}).get("telegram_message_id"):
            try:  # A resend also recovers a missing report. A failed recheck cannot authorize an old pass.
                from .release import write_release_report
                mode = self.db.get_setting("run_mode:" + run_id)
                dry = mode == "dry_run" if mode else bool(release and release.get("dry_run"))
                release = valid_gate(write_release_report(run, dry_run=dry))
            except Exception as e:
                release = None
                log.warning("Could not re-check the release gate for the review card: %s", e)
        script_payload = run.get("script_payload") or {}
        if clean_chat():
            # One paged review panel (UI-01e): the review joins it; no album, card or "In full" reply is sent.
            try:
                return self.review.deliver(run_id, video_path, thumbnail_path, script_payload, release,
                                           revision=delivery_revision, delivery=delivery)
            except Exception as e:  # noqa: BLE001 - the review stays pending; Resend delivers it again
                log.warning("Could not deliver the review of %s to the panel: %s", run_id, _MASKER.mask(str(e)))
                self._review_undelivered(run_id, e, revision=delivery_revision)
                return None
        if config.TELEGRAM_CARDS_V2:
            # Only when every value it shows comes from the run; otherwise the live card, and why (UI-02)
            try:
                plan = self._v2_review_plan(run_id, script_payload, release, Path(video_path).parent)
            except V2CardUnavailable as e:
                log.warning("V2 review card not used for %s: %s. Sending the live card instead.", run_id, e)
            else:
                card = self._send_review_pair_v2(video_path, thumbnail_path, script_payload, run_id,
                                                 release, plan=plan, revision=delivery_revision, delivery=delivery)
                if card is None:
                    self._review_undelivered(run_id, "Telegram did not acknowledge the review pair.", revision=delivery_revision)
                else:
                    self.review_delivered(run_id)
                return card
        earlier = get_state(self.db, "review-messages", run_id) or []  # the previous delivery's card and albums
        earlier_notice = get_state(self.db, "review-need-notice", run_id)
        if isinstance(earlier_notice, int):
            earlier.append(earlier_notice)
        media_ids: List[int] = []
        try:
            fingerprint, files, assets = delivery.fingerprint, delivery.files, delivery.assets
            media_ids = self._send_review_media(video_path, thumbnail_path, script_payload, assets,
                                                dry=self.db.get_setting("run_mode:" + run_id) == "dry_run")
            if not media_ids or not review_matches(self.db, run_id, fingerprint, files):
                raise ValueError("Review artifacts changed during delivery")
        except Exception as e:
            log.warning("Could not send the review media: %s", _MASKER.mask(str(e)))
            # A way out on the notice itself: it said "resend the review" but offered only the dashboard.
            self._review_undelivered(run_id, e, revision=delivery_revision)
            return None
        try:
            card = self.send_review_card(run_id, script_payload, release, revision=delivery_revision, delivery=delivery,
                                         media_ids=media_ids, cover_id=media_ids[0] if Path(thumbnail_path).is_file() else None)
        except Exception as e:
            log.error("Failed to send Telegram approval request: %s. Use the CLI to review %s.", e, run_id)
            self._review_undelivered(run_id, e, revision=delivery_revision)
            return None
        if card:
            self.review_delivered(run_id)
            # Only once the new card is in the chat: the previous card and its albums go, so a resend or an
            # edit replaces the review instead of stacking another copy (dev, 2026-10-23). Removing them
            # first would leave no review if this delivery had failed.
            old = [m for m in [*(earlier or []), (previous or {}).get("telegram_message_id")] if isinstance(m, int)]
            old += self._superseded_review_messages(run_id)  # a regenerated version replaces its predecessor
            from .telegram_state import get as state_get
            notice = state_get(self.db, "timeout-notice", run_id)
            if isinstance(notice, int):  # "No decision ... resend it": done now
                old.append(notice)
                put(self.db, "timeout-notice", run_id, None)
            stale = sorted(set(old) - set(media_ids) - {card})
            if stale:
                removed = self.delete_messages(stale)
                log.info("Replaced the earlier review of %s: %d of %d message(s) removed.", run_id, removed, len(stale))
        return card

    def _send_review_pair_v2(self, video_path: Path, thumbnail_path: Path, script_payload: Dict[str, Any],
                             run_id: str, release: dict[str, Any] | None = None,
                             *, plan: dict[str, Any], revision: int, delivery) -> int | None:
        """Telegram V2 Two-Card Review Pair in topic Reviews (4908):
        1. Plain sendVideo with cover and solid inline decision buttons.
        2. Rich card directly underneath with computed verdict lede, hook quote, facts table, and folded Details.
        3. Plain notification line in Needs you (4907): '🎬 Review waiting · {short_name}'.
        """
        from .telegram_state import get, put, review_matches, reviewed_upload

        key = self.db.run_key(run_id)
        blocked = plan["blocked"]
        title = script_payload.get("title", self.db.run_label(run_id))

        earlier = get(self.db, "review-messages", run_id) or []
        notice_id = get(self.db, "review-need-notice", run_id)
        if isinstance(notice_id, int):
            earlier.append(notice_id)

        # 1. Message 1: sendVideo with cover and solid inline decision buttons
        kb = _v2_review_keyboard(key, blocked, revision)
        fingerprint, files = delivery.fingerprint, delivery.files
        vid_params = {
            "chat_id": self.chat_id,
            "message_thread_id": config.TELEGRAM_TOPICS["reviews"],
            "supports_streaming": True,
            "caption": f"🎬 {title}",
            "reply_markup": json.dumps(kb),
            "disable_notification": True,
        }
        vid_files = {}
        try:
            vid_files["video"] = reviewed_upload(video_path, delivery.assets[video_path.name])
            cover_key = thumbnail_path.relative_to(video_path.parent).as_posix()
            vid_files["cover"] = reviewed_upload(thumbnail_path, delivery.assets[cover_key])
            vid_resp = self._api("sendVideo", timeout=300, data=vid_params, files=vid_files)
        except Exception as e:
            log.warning("Could not send review video: %s", e)
            vid_resp = None
        finally:
            for f in vid_files.values():
                f.close()

        vid_mid = vid_resp.get("message_id") if isinstance(vid_resp, dict) else None
        if not vid_mid:
            log.error("Failed to send review video for %s: %s", run_id, vid_resp)
            return None
        # Each acknowledged message is journaled before the next step: a stop before the pair is recorded leaves
        # a journal that the next start (the reaper) clears, alerting with Resend (TG G1 review, S2)
        _journal_pair(self.db, run_id, revision, [vid_mid])
        # 2. Message 2: Rich Details Card directly under Message 1
        card_blocks = plan["blocks"]
        rich_params = {
            "chat_id": self.chat_id,
            "message_thread_id": config.TELEGRAM_TOPICS["reviews"],
            "rich_message": json.dumps({"blocks": card_blocks}),
            "disable_notification": True,
        }
        card_mid = None
        try:
            rich_resp = self._api("sendRichMessage", timeout=120, data=rich_params)
            card_mid = rich_resp.get("message_id") if isinstance(rich_resp, dict) else None
        except Exception as e:
            log.warning("sendRichMessage failed: %s", e)
            rich_resp = None
        if card_mid:
            _journal_pair(self.db, run_id, revision, [vid_mid, card_mid])

        if not review_matches(self.db, run_id, fingerprint, files):
            log.warning("Review artifacts of %s changed during delivery.", run_id)
            self.delete_messages([mid for mid in (vid_mid, card_mid) if mid])
            return None
        if card_mid:
            current = ReviewEvidence.assess(self.db, self.db.get_run(run_id) or {}, release, plan["posted"])
            if current.report is None or current.posted.get("error"):
                # The rich summary was built before either upload. Withdraw it and show the current evidence
                # on the live card under the same acknowledged video.
                self.delete_messages([card_mid])
                card_mid, rich_resp = None, current.hold
                if current.report is None:
                    release = None
        if not card_mid:
            log.warning("Could not use the rich review card for %s: %s; sending the live card under the video", run_id, rich_resp)
            with self.db._conn() as conn:
                current = self.db.bind_review_message(run_id, revision, None, conn=conn)
            if not current:
                self.delete_message(vid_mid)
                return None
            # The live card decides: the video keeps no decision buttons of its own
            try:
                self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": vid_mid,
                                                          "reply_markup": json.dumps({"inline_keyboard": []})})
            except Exception as e:  # noqa: BLE001 - the live card is sent either way
                log.warning("Could not remove the review video's buttons: %s", e)
            try:
                card_mid = self.send_review_card(run_id, script_payload, release, revision=revision,
                                                 delivery=delivery, media_ids=[vid_mid])
            except Exception as e:
                log.error("Failed to send fallback review card: %s", e)
                card_mid = None
            if not card_mid:
                # Only once no card could be sent: no headless video sits in the chat
                self.delete_message(vid_mid)
                return None
            earlier += self._superseded_review_messages(run_id)
            stale = sorted({m for m in earlier if isinstance(m, int)} - {vid_mid, card_mid})
            if stale:
                self.delete_messages(stale)
            return card_mid

        from . import publishable
        with self.db._conn() as conn:
            bound = self.db.bind_review_message(run_id, revision, vid_mid, conn=conn)
            if bound:
                self.db.put_telegram_card(f"review:{run_id}", config.TELEGRAM_TOPICS["reviews"], vid_mid, "review_pair",
                                          {"video_mid": vid_mid, "card_mid": card_mid, "run_id": run_id,
                                           "status": "waiting"}, conn=conn)
                publishable.save_record(self.db, run_id, plan["posted"], release=release, conn=conn)
                put(self.db, "review-media", run_id, fingerprint, files=files, conn=conn)
                put(self.db, "review-assets", run_id, delivery.assets, conn=conn)
                put(self.db, "review-messages", run_id, [vid_mid, card_mid], conn=conn)
                put(self.db, REVIEW_KIND, f"{run_id}:{vid_mid}", "pair", conn=conn)   # its layout, durably
                put(self.db, "review-cover", run_id, vid_mid if "cover" in vid_files else None, conn=conn)
                for mid in (vid_mid, card_mid):
                    put(self.db, "review-card", f"{run_id}:{mid}", fingerprint, files=files, conn=conn)
                    put(self.db, "message-run", f"{self.chat_id}:{mid}", run_id, conn=conn)
                put(self.db, "review-need-notice", run_id, {"pending": vid_mid}, conn=conn)
        _journal_pair(self.db, run_id, revision, None)   # recorded (or withdrawn below): nothing left to recover
        if not bound:
            self.delete_messages([vid_mid, card_mid])
            return None

        # 4. Clean up stale review messages only after successful delivery
        old = [m for m in earlier if isinstance(m, int)] + self._superseded_review_messages(run_id)
        notice = get(self.db, "timeout-notice", run_id)
        if isinstance(notice, int):
            old.append(notice)
            put(self.db, "timeout-notice", run_id, None)
        stale = sorted(set(old) - {vid_mid, card_mid})
        if stale:
            self.delete_messages(stale)

        self._send_review_need_notice(run_id, vid_mid)
        return vid_mid

    def _send_review_need_notice(self, run_id: str, video_mid: int) -> None:
        """Retry only the alert for this still-pending delivery, including after a restart."""
        from .publication_lock import exclusive
        from .telegram_state import get
        marker = {"pending": video_mid}
        if not self.is_configured() or get(self.db, "review-need-notice", run_id) != marker:
            return
        with exclusive(self.db.db_path, f"review-notice:{run_id}") as mine:
            if not mine or get(self.db, "review-need-notice", run_id) != marker:
                return
            approval = self.db.get_approval(run_id) or {}
            if (approval.get("telegram_message_id") != video_mid or approval.get("decision") != "pending"
                    or (approval.get("expires_at") or 0) <= time.time() or self.db.review_stale(run_id)):
                return
            try:
                result = self._api("sendMessage", data={
                    "chat_id": self.chat_id, "message_thread_id": config.TELEGRAM_TOPICS["needs"],
                    "text": f"🎬 Review waiting · {self.db.run_name(run_id)} · run {self.db.run_key(run_id)}",
                    "link_preview_options": json.dumps({"is_disabled": True}),
                })
            except Exception as e:
                log.warning("Could not send the review alert for %s: %s", run_id, _MASKER.mask(str(e)))
                return
            mid = result.get("message_id") if isinstance(result, dict) else None
            if isinstance(mid, int):
                # A decision or resend can land while Telegram acknowledges the alert.
                with self.db._conn() as conn:
                    kept = conn.execute("UPDATE telegram_transport SET value=?, touched=? WHERE "
                                        "namespace='review-need-notice' AND key=? AND value=? AND EXISTS "
                                        "(SELECT 1 FROM approvals WHERE run_id=? AND decision='pending' "
                                        "AND telegram_message_id=? AND expires_at>?)",
                                        (json.dumps(mid), time.time(), run_id, json.dumps(marker), run_id, video_mid,
                                         time.time()))
                if not kept.rowcount:
                    self.delete_message(mid)

    def _close_review_need_notice(self, run_id: str, video_mid: int) -> None:
        """Retire the pending alert or its delivered message for this decision."""
        with self.db._conn() as conn:
            row = conn.execute("DELETE FROM telegram_transport WHERE namespace='review-need-notice' AND key=? "
                               "AND EXISTS (SELECT 1 FROM approvals WHERE run_id=? AND telegram_message_id=? "
                               "AND decision!='pending') RETURNING value", (run_id, run_id, video_mid)).fetchone()
        notice = json.loads(row["value"]) if row else None
        if isinstance(notice, int):
            self.delete_message(notice)

    def _is_v2_card(self, run_id: str | None, message_id: Any) -> bool:
        return _review_pair(self.db, run_id, message_id) is not None

    def _current_v2_keyboard(self, run_id: str, key: str, revision: int) -> dict[str, Any]:
        evidence = ReviewEvidence.load(self.db, run_id)
        markup = _v2_review_keyboard(key, bool(evidence.hold), revision)
        if evidence.report is None:
            markup["inline_keyboard"].insert(0, [gate_recheck_button(key)])
        return markup

    def _v2_card_status(self, run_id: str, mid: int, status: str, **extra: Any) -> None:
        patch = {"status": status, "reason": None, "prompt": None, **extra}
        with self.db._conn() as conn:
            conn.execute("UPDATE telegram_cards SET payload=json_patch(payload, ?), revision=revision+1, "
                         "updated_at=? WHERE card_id=? AND card_kind='review_pair' AND message_id=?",
                         (json.dumps(patch), datetime.now(UTC).isoformat(), f"review:{run_id}", mid))

    def _restore_v2_controls(self, run_id, mid, key, revision):
        self._v2_card_status(run_id, mid, "waiting")
        self._api("editMessageReplyMarkup", data={
            "chat_id": self.chat_id, "message_id": mid,
            "reply_markup": json.dumps(self._current_v2_keyboard(run_id, key, revision)),
        })

    def close_undo(self, run_id: str) -> bool:
        """The V2 review video loses its Undo button: called when the worker claims the decision (its Undo window
        has ended), so no Undo stays tappable once it can no longer work. Best effort; never raises."""
        if clean_chat():
            try:   # the clean chat: the decided item's Undo (UI-01e), kept for a booked Approve until near its slot
                self.review.claimed(run_id)
                return True
            except Exception as e:  # noqa: BLE001 - a stale Undo is answered "too late"; acting goes on
                log.info("Could not update the Undo of %s: %s", run_id, e)
                return False
        try:
            card = self.db.get_telegram_card(f"review:{run_id}") if hasattr(self.db, "get_telegram_card") else None
            video = ((card or {}).get("payload") or {}).get("video_mid")
            if not isinstance(video, int) or not self.is_configured():
                return False
            self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": video,
                                                      "reply_markup": json.dumps({"inline_keyboard": []})})
            return True
        except Exception as e:  # noqa: BLE001 - a stale button is answered "too late"; acting goes on
            log.info("Could not remove the Undo button of %s: %s", run_id, e)
            return False

    def _resend_row(self, run_id: str) -> list[dict[str, str]]:
        return [{"text": "📨 Resend for review", "callback_data": f"resend:{self.db.run_key(run_id)}"}]

    def _refuse_on_card(self, cq: dict[str, Any], run_id: str, text: str) -> None:
        """A review card's refusal that names Resend for review: the toast, and the button it names on that card
        (its other buttons kept), so the advice always names a button on the screen (TG G1 round 3d)."""
        self._answer_callback(cq["id"], text)
        msg = cq.get("message") or {}
        if not msg.get("message_id") or not run_id:
            return
        rows = [row for row in ((msg.get("reply_markup") or {}).get("inline_keyboard") or [])
                if not any(str(b.get("callback_data", "")).startswith("resend:") for b in row)]
        try:
            self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": msg["message_id"],
                      "reply_markup": json.dumps({"inline_keyboard": rows + [self._resend_row(run_id)]})})
        except Exception as e:  # noqa: BLE001 - the toast was said; the review stays in Reviews with Resend
            log.warning("Resend not offered on the card of %s: %s", run_id, _MASKER.mask(str(e)))

    @staticmethod
    def _closed_words(existing: str) -> str:
        """A decision on a review that takes none any more."""
        said = {"approved": "it is already approved", "rejected": "it is already rejected",
                "regenerate": "a new version was already asked for"}.get(existing, "its time is over")
        return f"Nothing was changed: {said}."

    def _undo_refusal(self, run_id: str, decision: str, fresh: bool) -> str:
        """Why an Undo did nothing, in plain words."""
        if undo_minutes() <= 0:
            return "Nothing was undone: Undo is turned off."
        if not fresh:
            return "Not undone: this copy changed or is not verified. Resend it for review."
        approval = self.db.get_approval(run_id) or {}
        what = "rejection" if decision == "rejected" else "approval"
        if approval.get("decision") != decision:
            return f"Nothing to undo: the review is no longer at this {what}."
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(str(approval.get("decision_timestamp")))).total_seconds()
        except (TypeError, ValueError):
            age = 0.0
        if age > undo_minutes() * 60:
            return f"Too late to undo: {undo_minutes():g} minutes have passed."
        if decision == "rejected":
            return "Too late to undo: the rejection was acted on. Restore the topic from the queue's “Can be restored” list."
        return "Too late to undo: publishing or booking has started. Posting shows what happens next."

    def _v2_review_plan(self, run_id: str, payload: dict[str, Any], release: dict[str, Any] | None,
                        run_dir: Path | None) -> dict[str, Any]:
        """The V2 review card, every value from the run (UI-02): {"blocks", "posted" (publishable.card_record, the
        copy Approve posts, saved once the card is delivered), "blocked"}. Raises V2CardUnavailable, naming the
        value, when the run does not record one the card shows; the caller then sends the live card. The card had
        shown invented values: "9 distinct / 10 beats", "✅ Cleared", "~$0.41", "Gemini 2.5 Pro", "ElevenLabs ·
        Archivist", "Ancient Winds · licensed", "rc70", "made just now", a 52 s default length, a stock caption and
        first comment, and two findings lines that were never checked."""
        from . import publishable
        run = self.db.get_run(run_id) if hasattr(self.db, "get_run") else None
        try:
            sizer = getattr(self, "approval_window", None)
            decider = getattr(self, "approve_posting", None)
            mode = self.db.get_setting("run_mode:" + run_id) if hasattr(self.db, "get_setting") else None
            posting = decider(run_id) if callable(decider) else ("dry_run" if mode == "dry_run" else "now")
            posted = publishable.card_record(payload, self.db, run_dir=run_dir if run_dir and run_dir.is_dir() else None,
                                             window_seconds=sizer() if callable(sizer) else None,
                                             topic_id=(run or {}).get("topic_id") or "", posting=posting,
                                             # the media Approve posts decide the AI label, as on the live card
                                             # (QF-65a; without them the label is on for no media reason)
                                             master=(run or {}).get("master_video_path") or None,
                                             cover=(run or {}).get("thumbnail_cover_path") or None, run_id=run_id)
        except Exception as e:  # noqa: BLE001 - the live card shows the reason; the V2 card is not sent without it
            raise V2CardUnavailable(f"what Approve posts could not be worked out ({type(e).__name__}: {e})") from None
        evidence = ReviewEvidence.assess(self.db, run or {}, release, posted)
        if not evidence.report:
            raise V2CardUnavailable("the run has no release gate report")
        blocked = bool(evidence.hold)
        blocks = self._build_review_rich_blocks(run_id, payload, evidence.report, blocked,
                                                 posted=evidence.posted, run_dir=run_dir)
        return {"blocks": blocks, "posted": posted, "blocked": blocked}

    @names_topic_of("payload")   # its photos by their /photos sheet numbers (r5 item 6)
    def _build_review_rich_blocks(self, run_id: str, payload: dict[str, Any], release: dict[str, Any] | None,
                                  blocked: bool, posted: dict[str, Any] | None = None,
                                  run_dir: Path | None = None) -> list[dict[str, Any]]:
        """The V2 rich card's blocks. Every value comes from the run: its payload (script_metadata), its release
        gate report, the copy Approve posts (`posted`), and its voice.json and music_selection.json. A value the
        card needs and the run does not record raises V2CardUnavailable; an optional row (voice, music, who wrote
        it) is left out when its record is missing, never filled in."""
        from .release import blocking_checks
        if not isinstance(posted, dict) or posted.get("error"):
            raise V2CardUnavailable("what Approve posts is not recorded"
                                    + (f" ({posted['error']})" if isinstance(posted, dict) and posted.get("error") else ""))
        if not release or not release.get("checks"):
            raise V2CardUnavailable("the run has no release gate report")
        copy = posted.get("copy") or {}
        title = copy.get("reel.title") or payload.get("title")
        if not title:
            raise V2CardUnavailable("the run records no title")
        measured = re.search(r"Measured ([\d.]+)s", str(next((c.get("detail") for c in release["checks"]
                                                             if c.get("name") == "duration"), "")))
        if not measured:
            raise V2CardUnavailable("the release gate measured no length")
        length = float(measured.group(1))
        narration = str(payload.get("narration_script") or "").strip()
        if not narration:
            raise V2CardUnavailable("the run records no narration")
        key = self.db.run_key(run_id)
        checks = release["checks"]
        open_checks = [c for c in checks if c.get("status") != "pass"]

        def count(n: int, one: str, many: str) -> str:
            return f"{n} {one if n == 1 else many}"

        if blocked:
            # rc-blockline (U-17): the lede names what blocks it, as the review panel's does (D-12's plain names)
            from .review_evidence import ReviewEvidence
            stop = blocking_checks(release, dry_run=release.get("dry_run", False))
            names = ReviewEvidence(release, posted, stop).blocker_names
            lede = ["⛔ ", {"type": "bold", "text": "Can't be approved yet"},
                    f" · blocked by: {names}" if names else " · a check blocks it"]
            gate = "⛔ Blocked"
        elif open_checks:
            lede = ["⚠️ ", {"type": "bold", "text": "Needs review before a live post"},
                    f" · {count(len(open_checks), 'open check', 'open checks')}"]
            gate = "⚠️ Needs review"
        else:
            lede = ["✅ ", {"type": "bold", "text": "Ready to approve"}, f" · {length:.0f} s"]
            gate = "✅ All checks pass"

        blocks: list[dict[str, Any]] = [
            {"type": "heading", "size": 2, "text": f"🎬 {title}"},
            {"type": "paragraph", "text": lede},
        ]
        hook = payload.get("hook_sentence") or payload.get("hook") or ""
        if hook:
            blocks.append({"type": "paragraph", "text": {"type": "italic", "text": f"“{hook}” (opening line)"}})

        def row(label: str, value: str) -> list[dict[str, Any]]:
            return [{"text": {"type": "bold", "text": label}, "align": "left", "valign": "middle"},
                    {"text": value, "align": "right", "valign": "middle"}]

        blocks.append({"type": "table", "is_bordered": True, "is_striped": True, "is_compact": True,
                       "cells": [row("Length", f"{length:.1f} s"), row("Release gate", gate)]})

        illustrated = [g for g in (payload.get("picture_fit") or {}).get("generated") or [] if isinstance(g, dict)]
        if illustrated:
            from .image_gen import review_note
            blocks.append({"type": "paragraph", "text": _plain(review_note(illustrated))})

        # The whole narration when it is a Reel's (it showed the first four sentences under a summary that
        # implied all of it); a long one up to SCRIPT_ROOM, then where the rest is.
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", narration) if s.strip()]
        shown, used = [], 0
        for s in sentences:
            if shown and used + len(s) > V2_SCRIPT_ROOM:
                break
            shown.append(s)
            used += len(s)
        script = [{"type": "paragraph", "text": s} for s in shown]
        if len(shown) < len(sentences):
            script.append({"type": "paragraph", "text": {"type": "italic", "text": (
                f"…and {count(len(sentences) - len(shown), 'more sentence', 'more sentences')}: Edit text shows the whole script.")}})
        blocks.append({"type": "details", "summary": f"📜 Script · {length:.0f} s, {len(narration.split())} words",
                       "blocks": script})

        # The gate's own findings (as release_lines words them for the live card) and the run's notes
        found = [line[2:].strip() for line in _plain(TelegramApprovalBot.release_lines(release)).splitlines()
                 if line.startswith("• ")]
        from .voice_licence import NOT_LICENSED, overclaim_flag, record_licensed
        voice_flag = overclaim_flag(_run_json(run_dir, "voice.json"))   # QF-127: a saved "licensed" the table denies
        found += [operator_text(_plain(payload[k])) for k in V2_NOTE_KEYS if payload.get(k) and _plain(payload[k])
                  and not (voice_flag and k == "voice_note")]   # the saved note still says "Commercially Licensed"
        if voice_flag:   # said among the findings, not only in the details row
            found.append(voice_flag)
        from .provider_watch import voice_change_line, voice_name
        voice_change = voice_change_line(payload.get("voice_provider_review"))
        if voice_change:   # QF-77: the narrator changed since the last post, whatever the voice note says
            found.append(voice_change)
        if found:
            blocks.append({"type": "details", "summary": f"🔎 Findings and notes · {len(found)}",
                           "blocks": [{"type": "list", "items": [{"blocks": [{"type": "paragraph", "text": f}]}
                                                                 for f in found]}]})

        # What Approve posts, word for word (QF-43's record, saved when the card is delivered)
        posts: list[dict[str, Any]] = [{"type": "paragraph", "text": said} for said in short_caption_lines(posted)]
        for label, value in (("Caption", copy.get("reel.caption")), ("First comment", copy.get("reel.first_comment")),
                             ("Carousel caption", copy.get("carousel.instagram") if posted.get("carousel_own") else "")):
            if value:
                posts += [{"type": "heading", "size": 3, "text": label}, {"type": "paragraph", "text": value}]
        if not posted.get("documentary"):
            posts.append({"type": "paragraph", "text": _plain(_posted_hashtags_line(posted))})
        posts += [{"type": "paragraph", "text": _plain(item)}
                  for item in _also_posted(posted, copy, short_captions=False)]
        when = _plain(_schedule_line(posted))
        if when:
            posts.append({"type": "paragraph", "text": when})
        ai = _plain(_ai_label_line(posted))   # whether the posts carry the AI label, and why (QF-65a), whole
        if ai:
            posts.append({"type": "paragraph", "text": ai})
        if not copy.get("reel.caption") and not posted.get("documentary"):
            raise V2CardUnavailable("the run records no caption")
        blocks.append({"type": "details", "summary": "📤 What Approve posts", "blocks": posts})

        details = []
        if payload.get("origin"):
            details.append(row("Written by", origin_label(str(payload["origin"]), payload.get("llm_models"))))
        voice = _run_json(run_dir, "voice.json")
        if voice.get("provider"):
            details.append(row("Voice", f"{voice_name(voice['provider'])} · "
                                        + ("licensed" if record_licensed(voice) else
                                           NOT_LICENSED if voice.get("licensed") else "not licensed")))
        music = str(_run_json(run_dir, "music_selection.json").get("credit") or "")
        music = re.sub(r"^\W*Music:\s*", "", music).strip()
        if music:
            details.append(row("Music", music))
        if getattr(self, "db", None) is not None:
            try:
                from .run_cost import format_run_cost_line, summarize_run_cost

                cost_summary = summarize_run_cost(self.db, run_id)
            except Exception:
                cost_summary = None
            if cost_summary and cost_summary.get("row_count"):
                details.append(row("Cost", format_run_cost_line(cost_summary, html_mode=False, include_prefix=False)))
        if details:
            blocks.append({"type": "details", "summary": "Run details", "blocks": [
                {"type": "table", "is_bordered": True, "is_striped": True, "is_compact": True, "cells": details}]})

        buttons = [{"text": "📋 Copy run id", "copy_text": {"text": run_id}}]
        if payload.get("delivery_profile") != "deep_dive_16x9":   # 9:16 covers don't fit a documentary
            buttons.insert(0, {"text": "🎨 Covers", "style": "primary", "callback_data": f"ccov:{key}"})
        blocks.append({"type": "buttons", "align": "center", "buttons": buttons})
        return blocks

    def refresh_review_cover(self, run_id: str) -> bool:
        """After a cover lock, the review in the chat shows the locked cover and stays the one live card:
        its cover photo is replaced in place (editMessageMedia) and the same card is bound to the new copy.
        A lock re-sent the whole review, a second card with its albums 51 s after the first (prod, 2026-10-29,
        Derinkuyu: cards 1744 and 1760). Returns False when the review cannot be refreshed in place (no
        recorded card or cover photo, the edit failed, the review closed); the caller then resends it,
        which replaces the earlier card."""
        from .telegram_state import get, put, review_fingerprint, review_matches, reviewed_upload
        if not self.is_configured():
            return False
        run = self.db.get_run(run_id) or {}
        approval = self.db.get_approval(run_id) or {}
        if run.get("status") != "pending_approval" or approval.get("decision") != "pending":
            return False
        if clean_chat():
            # The review panel (UI-01e): False, so the caller delivers it again, which redraws the panel in place
            # with the locked cover (uploaded once) and binds the copy; nothing new is sent to the chat.
            return False
        messages = [m for m in (get(self.db, "review-messages", run_id) or []) if isinstance(m, int)]
        cover_id = get(self.db, "review-cover", run_id)
        if not messages or not isinstance(cover_id, int) or cover_id not in messages[:-1]:
            return False
        card = messages[-1]
        if approval.get("telegram_message_id") not in (None, card):
            return False  # another card is current: not this one to rebind
        root = Path(run.get("master_video_path") or "").parent
        cover = Path(run.get("thumbnail_cover_path") or root / "thumbnail_cover.jpg")
        if not cover.is_file():
            return False
        payload = run.get("script_payload") or {}
        media = {"type": "photo", "media": "attach://photo_file", "parse_mode": "HTML",
                 "caption": f"Cover · {html.escape(str(payload.get('title', '')))}"}
        try:
            assets = {}
            fingerprint = review_fingerprint(self.db, run_id, assets=assets)
            previous = get(self.db, "review-card-assets", f"{run_id}:{card}") or {}
            files = get(self.db, "review-files", f"{run_id}:{card}")
            # Only the cover is being replaced. Every other byte must still be from the acknowledged album.
            cover_key = cover.resolve().relative_to(root.resolve()).as_posix()
            previous.pop(cover_key, None)
            if previous != {k: v for k, v in assets.items() if k != cover_key}:
                return False
            with reviewed_upload(cover, assets[cover_key]) as f:
                result = self._api("editMessageMedia", files={"photo_file": f},
                                   data={"chat_id": self.chat_id, "message_id": cover_id, "media": json.dumps(media)})
        except Exception as e:
            log.warning("Could not replace the cover on the review of %s: %s", run_id, _MASKER.mask(str(e)))
            return False
        if (not isinstance(result, dict) or result.get("message_id") != cover_id
                or not review_matches(self.db, run_id, fingerprint, files)):
            return False
        # The card is bound again at the review's new revision: its decisions are redrawn for that revision first,
        # so a saved tap from before the lock names the old one and is refused (TG G1 review, S1-10)
        from .review_evidence import ReviewEvidence
        evidence = ReviewEvidence.load(self.db, run_id)
        markup = _legacy_keyboard(self.db.run_key(run_id), approval["revision"], evidence, payload, evidence.posted)
        try:
            redrawn = self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": card,
                                                                 "reply_markup": json.dumps(markup)})
        except Exception as e:  # noqa: BLE001 - not redrawn: the caller sends the review again instead
            log.warning("Could not redraw the decisions of %s after its cover lock: %s", run_id, _MASKER.mask(str(e)))
            redrawn = None
        if not isinstance(redrawn, dict) or redrawn.get("message_id") != card:
            return False
        with self.db._conn() as conn:
            if not self.db.bind_review_message(run_id, approval["revision"], card, conn=conn):
                return False
            put(self.db, "review-media", run_id, fingerprint, files=files, conn=conn)
            put(self.db, "review-assets", run_id, assets, conn=conn)
            put(self.db, "review-card-assets", f"{run_id}:{card}", assets, conn=conn)
            put(self.db, "review-card", f"{run_id}:{card}", fingerprint, files=files, conn=conn)
        from .card_ledger import record as record_card
        record_card(run_id, "review-cover", f"Cover photo (message {cover_id}) replaced in place; card {card} bound to the new copy.",
                    None, card)
        log.info("Review card %s of %s now shows the locked cover (edited in place).", card, run_id)
        return True

    def _superseded_review_messages(self, run_id: str) -> List[int]:
        """The card and albums of earlier runs of this topic that were sent back to Regenerate: the new
        version's review replaces them (its run is a different one, so a resend's replacement missed them)."""
        from .telegram_state import get, put
        run = self.db.get_run(run_id) if hasattr(self.db, "get_run") else None
        if not run:
            return []
        try:
            with self.db._conn() as conn:
                rows = conn.execute("SELECT r.run_id, a.telegram_message_id FROM runs r LEFT JOIN approvals a ON a.run_id = r.run_id "
                                    "WHERE r.topic_id = ? AND r.status = 'regenerate' AND r.run_id != ?",
                                    (run["topic_id"], run_id)).fetchall()
        except Exception as e:
            log.debug("Could not look up superseded reviews: %s", e)
            return []
        ids: List[int] = []
        for row in rows:
            ids += [m for m in (get(self.db, "review-messages", row["run_id"]) or []) if isinstance(m, int)]
            if isinstance(row["telegram_message_id"], int):
                ids.append(row["telegram_message_id"])
            put(self.db, "review-messages", row["run_id"], [])  # removed once
        return ids

    def _strip_buttons(self, message_id: int) -> None:
        try:
            self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": message_id,
                                                      "reply_markup": json.dumps({"inline_keyboard": []})})
        except Exception as e:
            log.debug("Could not remove buttons from %s: %s", message_id, e)

    def _album(self, items: List[Dict[str, Any]]) -> list[int]:
        """sendMediaGroup (2-10 items, photos and videos mixed); a single item is sent on its own."""
        files, media = {}, []
        from .telegram_state import reviewed_upload
        try:
            for k, it in enumerate(items):
                name = f"f{k}"
                files[name] = reviewed_upload(it["path"], it["sha256"]) if it.get("sha256") else open(it["path"], "rb")
                entry = {"type": it["type"], "media": f"attach://{name}"}
                if it.get("caption"):
                    entry.update(caption=it["caption"], parse_mode="HTML")   # fitted by format_payload (QF-216)
                if it["type"] == "video":
                    entry["supports_streaming"] = True
                    entry.update(_video_dimensions(it["path"]))  # without them Telegram can show 16:9 as a square
                media.append(entry)
            # Not protected (operator, 2026-10-29): the review video can be saved or forwarded to check it elsewhere.
            rev_tid = config.TELEGRAM_TOPICS.get("reviews") if (config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS")) else None
            if len(media) == 1:
                kind = media[0]["type"]
                # Silent (QF-71): the review card itself is what rings, once, not each album before it
                send_data = {"chat_id": self.chat_id, "caption": media[0].get("caption", ""), "parse_mode": "HTML",
                             "disable_notification": "true"}
                if rev_tid:
                    send_data["message_thread_id"] = rev_tid
                sent = self._api("send" + kind.capitalize(), timeout=300, files={kind: files["f0"]},
                                 data=send_data)
            else:
                send_data = {"chat_id": self.chat_id, "media": json.dumps(media), "disable_notification": "true"}
                if rev_tid:
                    send_data["message_thread_id"] = rev_tid
                sent = self._api("sendMediaGroup", timeout=300, files=files,
                                 data=send_data)
        finally:
            for f in files.values():
                f.close()
        messages = sent if isinstance(sent, list) else [sent]
        ids = [m["message_id"] for m in messages if isinstance(m, dict) and type(m.get("message_id")) is int]
        if len(ids) != len(items) or len(set(ids)) != len(items):
            raise ValueError("Telegram did not acknowledge every item in the review album.")
        return ids

    def _send_review_media(self, video_path: Path, thumbnail_path: Path, payload: Dict[str, Any], assets: dict,
                           *, dry: bool = False) -> List[int]:
        """Sends the review's albums; returns their message ids (so a later delivery can remove them). `dry`: the
        run's frozen mode is a dry run, so the stills are a preview, never "posted on approval" (QF-198)."""
        sent: List[int] = []
        run_dir = video_path.parent
        e = html.escape
        self.send_chat_action("upload_video")  # Telegram's own "sending a video…" indicator while the album goes
        first: List[Dict[str, Any]] = []
        first.append({"type": "photo", "path": thumbnail_path, "sha256": assets[thumbnail_path.relative_to(run_dir).as_posix()],
                      "caption": f"Cover · {e(payload.get('title', ''))}"})
        strip = scene_strip(video_path, run_dir / "review_scene_strip.jpg")
        if strip:
            first.append({"type": "photo", "path": strip, "caption": "One frame every few seconds, in order"})
        size_mb = video_path.stat().st_size / (1024 * 1024)
        first.append({"type": "video", "path": video_path, "sha256": assets[video_path.name],
                      "caption": f"Review copy, 720p ({size_mb:.1f} MB)"})
        sent += self._album(first)
        # Every illustrated beat beside its reference(s) and its narrated line (reliable depiction, 2026-11-02): the
        # operator approves each illustration on the review itself.
        for batch in illustration_review_items(payload, run_dir):
            sent += self._album(batch)
        stills = sorted((run_dir / "carousel").glob("carousel_slide_*.jpg"))
        caption = review_stills_caption(len(stills), dry=dry)
        for start in range(0, len(stills), 10):
            batch = stills[start:start + 10]
            items = [{"type": "photo", "path": p, "sha256": assets.get(p.relative_to(run_dir).as_posix())} for p in batch]
            if start == 0:
                items[0]["caption"] = caption
            sent += self._album(items)
        return sent

    def send_review_card(self, run_id: str, script_payload: Dict[str, Any], release: Optional[Dict[str, Any]] = None,
                         *, revision: int | None = None, media_ids=(), cover_id: int | None = None,
                         delivery=None) -> Optional[int]:
        from .telegram_state import get, review_matches, put
        fingerprint = delivery.fingerprint if delivery else get(self.db, "review-media", run_id)
        files = delivery.files if delivery else get(self.db, "review-media-files", run_id)
        if not review_matches(self.db, run_id, fingerprint, files):
            raise ValueError("Review media must be delivered for this exact copy before approval")
        if revision is None:
            revision = self.db.record_approval(run_id, script_payload.get("topic_id", ""), only_pending=True,
                                               **self._review_window())
            if revision is None:
                return None
        key = self.db.run_key(run_id)  # short: Telegram limits button data to 64 bytes
        regen = self.db.get_setting("regenerating:" + run_id) if hasattr(self.db, "get_setting") else None
        # What Approve posts, word for word per platform, with the slot it books and when the review closes; kept
        # as the card's record, which the envelope must match (publisher.build_envelope; QF-43).
        from . import publishable
        from .config import OUTPUT_DIR
        run = self.db.get_run(run_id) if hasattr(self.db, "get_run") else None
        run_dir = Path((run or {}).get("master_video_path") or Path(OUTPUT_DIR) / str(run_id) / "x").parent
        try:
            sizer = getattr(self, "approval_window", None)
            decider = getattr(self, "approve_posting", None)   # the coordinator's; a bot alone posts at once
            mode = self.db.get_setting("run_mode:" + run_id) if hasattr(self.db, "get_setting") else None
            posting = decider(run_id) if callable(decider) else ("dry_run" if mode == "dry_run" else "now")
            posted = publishable.card_record(script_payload, self.db, run_dir=run_dir if run_dir.is_dir() else None,
                                             window_seconds=sizer() if callable(sizer) else None,
                                             topic_id=(run or {}).get("topic_id") or "", posting=posting,
                                             master=(run or {}).get("master_video_path") or None,
                                             cover=(run or {}).get("thumbnail_cover_path") or None, run_id=run_id)
        except Exception as e:  # noqa: BLE001  shown on the card; with no copy recorded, the envelope check refuses to post
            log.warning("Could not work out what Approve posts for %s: %s", run_id, e)
            posted = {"error": f"{type(e).__name__}: {e}"}
        evidence = ReviewEvidence.assess(self.db, run or {}, release, posted)
        posted = evidence.posted
        cost_line = _payload_cost_line(self.db, run_id, script_payload)
        script_payload = {
            **script_payload,
            "_publish_copy": posted,
            **({"_run_cost_line": cost_line} if cost_line else {}),
        }
        card_text = self._card_with_note(script_payload, run_id, evidence.report, regen)
        markup = _legacy_keyboard(key, revision, evidence, script_payload, posted)
        # One message, never paged: a paged card moved into a panel whose buttons failed (2026-10-25);
        # format_card_text keeps it inside the limit by shortening its folded lists.
        rev_tid = config.TELEGRAM_TOPICS.get("reviews") if (config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS")) else None
        try:
            send_card_data = {"chat_id": self.chat_id, "text": card_text, "parse_mode": "HTML",
                              "disable_web_page_preview": "true", "reply_markup": json.dumps(markup)}
            if rev_tid:
                send_card_data["message_thread_id"] = rev_tid
            msg = self._api("sendMessage", data=send_card_data)
        except Exception as e:
            if "can't parse entities" not in str(e).lower() and "bad request" not in str(e).lower():
                raise
            log.warning("Telegram parse error on approval card (%s); retrying plain text", e)
            send_card_data = {"chat_id": self.chat_id, "text": re.sub(r"<[^>]+>", "", card_text)[:4000],
                              "disable_web_page_preview": "true", "reply_markup": json.dumps(markup)}
            if rev_tid:
                send_card_data["message_thread_id"] = rev_tid
            msg = self._api("sendMessage", data=send_card_data)
        message_id = msg["message_id"]
        detail_ids = []
        # The lists the card had to shorten, whole, in the reply under it; and what else Approve posts, and the slot,
        # when the card had no room for them (QF-43: _with_publish_lines).
        if CARD_LIST_MORE in card_text or needs_publish_reply(card_text, posted):
            try:
                if CARD_LIST_MORE in card_text:
                    full = self._card_text({**script_payload, "_regeneration_note": regen} if regen else script_payload,
                                           run_id, release, None, 10 ** 6, extras=True)
                else:
                    also = _also_posted(posted, posted.get("copy") or {})
                    full = "\n\n" + listed(ALSO_HEAD, also) + "\n" if also else ""
                slot = _schedule_line(posted) if isinstance(posted, dict) else ""
                slot = "" if not slot or slot_shown(card_text, posted) else slot   # never repeated (r5 review F5)
                # The whole AI-label line when the card had room only for its brief form (QF-65a); the full
                # card text (CARD_LIST_MORE) already carries it.
                ai = _ai_label_line(posted)
                ai = "" if (ai in card_text or CARD_LIST_MORE in card_text) else ai
                slot = "\n".join(x for x in (slot, ai) if x)
                for n, text in enumerate(detail_messages(full) or ([""] if slot else []), 1):
                    detail_data = {"chat_id": self.chat_id, "parse_mode": "HTML", "disable_notification": "true",
                                   "text": ("📋 <b>In full</b>\n\n" + slot + ("\n" if slot and text else "")
                                            if n == 1 else "") + text,
                                   "reply_to_message_id": message_id,
                                   "disable_web_page_preview": "true"}
                    if rev_tid:
                        detail_data["message_thread_id"] = rev_tid
                    sent = self._api("sendMessage", data=detail_data)
                    detail_ids.append(sent["message_id"])
            except Exception as e:  # the card stands without it
                log.warning("Could not send the review card's lists in full: %s", e)
        from .card_ledger import record as record_card
        record_card(run_id, "review", card_text, markup["inline_keyboard"], message_id)
        with self.db._conn() as conn:
            bound = self.db.bind_review_message(run_id, revision, message_id, conn=conn)
            if bound:
                publishable.save_record(self.db, run_id, posted, release=release, conn=conn)
                mids = [*media_ids, *detail_ids, message_id]
                put(self.db, "review-messages", run_id, mids, conn=conn)
                put(self.db, "review-cover", run_id, cover_id, conn=conn)
                put(self.db, "review-need-notice", run_id, None, conn=conn)
                for mid in mids:
                    put(self.db, "message-run", f"{self.chat_id}:{mid}", run_id, conn=conn)
                put(self.db, "review-card", f"{run_id}:{message_id}", fingerprint, files=files, conn=conn)
                put(self.db, REVIEW_KIND, f"{run_id}:{message_id}", "legacy", conn=conn)
                if delivery:
                    put(self.db, "review-media", run_id, fingerprint, files=files, conn=conn)
                    put(self.db, "review-assets", run_id, delivery.assets, conn=conn)
                    put(self.db, "review-card-assets", f"{run_id}:{message_id}", delivery.assets, conn=conn)
        if not bound:
            self.delete_messages([message_id, *detail_ids])
            return None
        log.info("Approval request sent to Telegram (message %s).", message_id)
        return message_id

    def _authorized(self, user_id: Any, chat_id: Any) -> bool:
        return str(user_id) in self.approver_ids and str(chat_id) == str(self.chat_id)

    def _requalify_review_controls(self, run_id: str | None, msg_id: int) -> bool:
        """Redraws a pending review card's decision buttons for its current revision (V2 pair or legacy card), only
        when `msg_id` is the card the review is bound to. Returns whether it was redrawn."""
        approval = (self.db.get_approval(run_id) or {}) if run_id else {}
        revision = approval.get("revision")
        if revision is None or approval.get("decision") != "pending" or approval.get("telegram_message_id") != msg_id:
            return False
        key = self.db.run_key(run_id)
        try:
            if _review_pair(self.db, run_id, msg_id):
                self._restore_v2_controls(run_id, msg_id, key, revision)
                return True
            from .review_evidence import ReviewEvidence
            evidence = ReviewEvidence.load(self.db, run_id)
            payload = (self.db.get_run(run_id) or {}).get("script_payload") or {}
            self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": msg_id, "reply_markup":
                      json.dumps(_legacy_keyboard(key, revision, evidence, payload, evidence.posted))})
        except Exception as e:  # noqa: BLE001 - the old buttons stay; each still opens nothing
            log.warning("Could not redraw the review buttons of %s: %s", run_id, _MASKER.mask(str(e)))
            return False
        return True

    def _say_refusal(self, cq: dict[str, Any], text: str) -> None:
        """A refusal the operator must see: the tap's answer when it is still free; once the generic "Working" or
        "Request received" took the one answer a tap gets, a short message says it instead (TG G1 F5)."""
        with self._answered_lock:
            answered = cq.get("id") in self._answered
        if not answered and self._answer_callback(cq["id"], text):
            return
        self.notify(html.escape(text), record_alert=False, transient=True, group="reviews")

    def _answer_callback(self, cq_id: str, text: str = "") -> bool:
        """Answers a Telegram callback query once. A transient failure (a broken connection, a 5xx, flood control) is
        retried within the answer's lifetime (CALLBACK_ANSWER_SECONDS); the answer is remembered as sent only once
        Telegram acknowledged it (QF-220: a 503 was remembered as sent, and the refusal it carried was lost).
        Returns whether Telegram acknowledged this answer."""
        # Telegram shows only the first answer and rejects the rest; each rejected call still costs a round trip.
        # A toast names an asset as the operator knows it, never a file or a host path (r5 review F4). A name is longer
        # than its file ("one of the topic's photos" for 26_commons.png), so a toast the naming changed is fitted
        # again within Telegram's 200 characters (notifications.toast); one it left alone is as its caller fitted it
        # (r5 re-review N2: a 197-character toast became 208, and Telegram refuses it)
        masked = _MASKER.mask(str(text or "")) if text else ""
        named = operator_text(masked) if masked else ""
        if named != masked:
            from .notifications import toast as fit_toast
            named = fit_toast(named)
        text = named
        acting = _ITEM_ACTION.get()
        if acting is not None and acting["cq"] == cq_id:   # an item's action: one toast once its outcome is known
            acting["toasts"].append(str(text or ""))
            return True
        with self._answered_lock:
            if cq_id in self._answered:
                return False
            self._answered[cq_id] = None   # being answered: a concurrent second answer is not sent
            while len(self._answered) > 512:
                self._answered.pop(next(iter(self._answered)))
        deadline, delay = time.monotonic() + CALLBACK_ANSWER_SECONDS, 0.5
        while True:
            try:
                self._api("answerCallbackQuery", timeout=5, data={"callback_query_id": cq_id, "text": text})
                return True
            except TelegramTransient as e:
                if time.monotonic() + delay < deadline:
                    log.info("answerCallbackQuery not settled (%s); answering again.", _MASKER.mask(str(e)))
                    time.sleep(delay)
                    delay *= 2
                    continue
                failure = e
            except Exception as e:  # noqa: BLE001 - an expired query (400) cannot be answered at all
                failure = e
            log.debug("answerCallbackQuery not acknowledged: %s", _MASKER.mask(str(failure)))
            with self._answered_lock:
                self._answered.pop(cq_id, None)   # not sent: a later answer (or _say_refusal's message) may follow
            return False

    def _handle_callback(self, cq: Dict[str, Any]) -> Optional[str]:
        from .telegram_state import decode
        from .publication_lock import publication_lock
        data = decode(self.db, cq.get("data", ""))
        action, _, target = data.partition(":")
        from .review_panel import REVIEW_ACTIONS
        if clean_chat() and action in REVIEW_ACTIONS:
            msg = cq.get("message") or {}
            if not self._authorized(str(cq.get("from", {}).get("id", "")), msg.get("chat", {}).get("id", "")):
                self._answer_callback(cq["id"], "Not authorized.")
                return None
            return self.review.tap({**cq, "data": data})
        if action not in ACTIONS:
            return None
        run_target = target.partition(":")[0]
        resolved = self.db.resolve_run(run_target)
        try:
            with publication_lock(self.db.db_path, resolved or "unknown-review"):
                return self._handle_callback_locked(cq, resolved, action, target)
        except ValueError:
            self._answer_callback(cq["id"], "Nothing was decided: this review is busy. Try again in a moment.")
            return None

    def _handle_callback_locked(self, cq, run_id, action, target) -> Optional[str]:
        """Apply the button to its own run while holding that run's publication lock."""
        from .review_panel import CHANGED_REVIEW, REASON_SECONDS
        from .telegram_state import card_matches
        user_id = str(cq.get("from", {}).get("id", ""))
        msg = cq.get("message") or {}
        msg_id = msg.get("message_id")
        if not self._authorized(user_id, msg.get("chat", {}).get("id", "")):
            log.warning("Ignoring approval click from unauthorized user %s.", user_id)
            self._answer_callback(cq["id"], "Not authorized.")
            return None

        # --- Telegram V2 Review Pair Interactive Flow ---
        # Only on a V2 card, and only while the flag is on: with it off, "← Keep it" was recorded as the decision
        # "keep" and failed the run and its topic; an Undo reset any decision (UI-02).
        v2_card = _review_pair(self.db, run_id, msg_id)
        key, _, qualifier = target.partition(":")
        if not v2_card and not _legacy_layout(self.db, run_id, msg):
            # A V2 pair whose record cannot be read (an ID or the list lost): its unqualified Reject must not fall
            # back to the legacy card's immediate Reject (TG G1 review, S1-8). A fresh delivery restores the controls.
            self._refuse_on_card(cq, run_id, "Nothing was decided: this card could not be verified. "
                                 "Resend it for review.")
            return None
        legacy_rev = None if v2_card or not qualifier or action in V2_ONLY_ACTIONS else qualifier
        if (v2_card and not config.TELEGRAM_CARDS_V2) or (not v2_card and (action in V2_ONLY_ACTIONS
                                                                           or (qualifier and not legacy_rev))):
            self._answer_callback(cq["id"], "This button belongs to a review layout that is switched off. Nothing changed.")
            return None
        if not v2_card:
            # A legacy card's decision names the revision it was drawn for; an unnamed one is from a card delivered
            # before that (no layout record), and is refused on a card bound again since (TG G1 review, S1-10)
            current = (self.db.get_approval(run_id) or {}).get("revision")
            from .telegram_state import get as _get
            drawn = _get(self.db, REVIEW_KIND, f"{run_id}:{msg_id}")
            if (legacy_rev is not None and (current is None or legacy_rev != f"{current:x}")) or (
                    legacy_rev is None and drawn is not None and action in {"approve", "reject", "regen"}):
                from .review_panel import CHANGED_REVIEW as _changed
                self._answer_callback(cq["id"], _changed)
                return None

        approval = self.db.get_approval(run_id) or {}
        revision = approval.get("revision") if v2_card else None
        if v2_card:
            if revision is None or approval.get("telegram_message_id") != msg_id:
                self._answer_callback(cq["id"], CHANGED_REVIEW)
                return None
            pending = approval.get("decision") == "pending"
            if not pending and action not in {"undoappr", "undorej"}:
                self._answer_callback(cq["id"], CHANGED_REVIEW)
                return None   # a delayed decision must leave the current Undo button in place
            prompt = v2_card.get("prompt") if pending else None
            stamp, _, reason = qualifier.partition(":")
            expected = prompt["stamp"] if prompt else f"{revision:x}"
            expired = prompt and time.time() >= prompt["until"]
            answers_prompt = action in {"keepit", "rejres"}
            if (stamp != expected or stamp.partition(".")[0] != f"{revision:x}"
                    or answers_prompt != bool(prompt) or expired):
                if pending and (expired or (not prompt and (answers_prompt or not qualifier))):
                    self._restore_v2_controls(run_id, msg_id, key, revision)
                elif not qualifier and action in {"undoappr", "undorej"}:
                    decision = "approved" if action == "undoappr" else "rejected"
                    until = undo_until(approval)
                    if approval.get("decision") == decision and until and time.time() < until:
                        # A decision made before revisioned buttons can still be undone during its grace period.
                        keyboard = _v2_undo_keyboard(key, revision, decision, until)
                        self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": msg_id,
                                  "reply_markup": json.dumps(keyboard)})
                self._answer_callback(cq["id"], CHANGED_REVIEW)
                return None

        if v2_card and action == "reject":
            import secrets
            # Invalidate the old keyboard first. An interrupted edit leaves a recoverable, expired prompt.
            self._v2_card_status(run_id, msg_id, "waiting", prompt={"stamp": "", "until": 0})
            stamp = f"{revision:x}.{secrets.token_urlsafe(6)}"
            self._api("editMessageReplyMarkup", data={
                "chat_id": self.chat_id, "message_id": msg_id,
                "reply_markup": json.dumps(_v2_reason_keyboard(f"{key}:{stamp}")),
            })
            self._v2_card_status(run_id, msg_id, "waiting",
                                 prompt={"stamp": stamp, "until": time.time() + REASON_SECONDS})
            self._answer_callback(cq["id"], "Pick a reason within 5 minutes.")
            return "reject_prompt"

        if v2_card and action == "keepit":
            self._restore_v2_controls(run_id, msg_id, key, revision)
            self._answer_callback(cq["id"], "Kept.")
            return "kept"

        if v2_card and action == "rejres":
            from . import improve
            if reason not in improve.REASONS:   # a chip of the retired 7-reason set: not a decision
                self._restore_v2_controls(run_id, msg_id, key, revision)
                self._answer_callback(cq["id"], "Nothing was rejected: that reason is no longer offered. "
                                      "Tap Reject again.")
                return None
            if not card_matches(self.db, run_id, msg_id):
                self._refuse_on_card(cq, run_id, "Nothing was rejected: this copy is not verified or changed. "
                                     "Resend it for review.")
                return None
            applied = self.db.decide_telegram_review(run_id, msg_id, "rejected", f"telegram:{user_id}",
                                                     revision=revision, until=prompt["until"])
            if not applied:
                existing = (self.db.get_approval(run_id) or {}).get("decision", "unknown")
                self._answer_callback(cq["id"], self._closed_words(existing))
                return existing
            label = improve.REASONS[reason]
            improve.record_reason(self.db, run_id, reason, "rejected")   # the ledger the live card's chips feed
            self._v2_card_status(run_id, msg_id, "rejected", reason=reason)
            sender = cq.get("from") or {}
            name = next((n for n in (sender.get("first_name"), sender.get("username")) if n and re.search(r"\w", n)), "you")
            until = undo_until(self.db.get_approval(run_id) or {}) if undo_minutes() > 0 else None
            # The Undo works for its whole window: the worker sets the topic aside only once it has passed (UI-02)
            undo_kb = _v2_undo_keyboard(key, revision, "rejected", until)
            when = f" Undo until {show_time(until, '%H:%M %Z')}; then the" if until else " The"
            self._api("editMessageCaption", data={
                "chat_id": self.chat_id, "message_id": msg_id,
                "caption": (f"❌ Rejected by {name} · reason: {label}. Nothing was posted.{when} topic is set aside "
                            "(restore it from the queue's “Can be restored” list)."),
                "reply_markup": json.dumps(undo_kb),
            })
            self._close_review_need_notice(run_id, msg_id)
            self._answer_callback(cq["id"], f"Rejected ({label}).")
            return "rejected"

        if v2_card and action in ("undorej", "undoappr"):
            decision = "rejected" if action == "undorej" else "approved"
            fresh = card_matches(self.db, run_id, msg_id)
            # Reopened only while the decision is untouched (db.undo_review_decision): it reset any decision,
            # days later, on a published or regenerated run, and redrew Approve buttons that could not decide.
            sizer = getattr(self, "approval_window", None)     # what it gives back: at most the review window
            try:
                window = float(sizer()) if callable(sizer) else float(APPROVAL_TIMEOUT_SECONDS)
            except Exception as e:  # noqa: BLE001 - sized as a review without the coordinator's slot rules
                log.warning("Review window not sized for the Undo (%s); the configured timeout caps it.", e)
                window = float(APPROVAL_TIMEOUT_SECONDS)
            if not fresh or not self.db.undo_review_decision(run_id, decision, msg_id, undo_minutes() * 60, window,
                                                             revision=revision):
                refusal = self._undo_refusal(run_id, decision, fresh)
                self._answer_callback(cq["id"], refusal)
                rows = [self._resend_row(run_id)] if "resend" in refusal.lower() else []   # what it names is there
                self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": msg_id,
                                                          "reply_markup": json.dumps({"inline_keyboard": rows})})
                return None
            self._v2_card_status(run_id, msg_id, "waiting")
            reopened = self.db.get_approval(run_id)
            run = self.db.get_run(run_id) or {}
            title = run.get("script_payload", {}).get("title", self.db.run_label(run_id))
            self._api("editMessageCaption", data={
                "chat_id": self.chat_id, "message_id": msg_id,
                "caption": f"🎬 {title}",
                "reply_markup": json.dumps(self._current_v2_keyboard(run_id, key, reopened["revision"])),
            })
            closes = reopened.get("expires_at")
            self._answer_callback(cq["id"], ("Rejection" if decision == "rejected" else "Approval") + " undone. The review is open"
                                  + (f" until {show_time(float(closes), '%H:%M %Z')}." if closes else " again."))
            return "undone"

        if not approval:
            self._answer_callback(cq["id"], "Nothing was decided: that review is not known.")
            return None

        if not card_matches(self.db, run_id, msg_id):
            self._refuse_on_card(cq, run_id, "Nothing was decided: this copy is not verified or changed. "
                                 "Resend it for review.")
            return None
        decision = ACTIONS[action]
        if decision == "approved":
            hold = ReviewEvidence.load(self.db, run_id).hold
            if hold:
                from .review_evidence import MADE_BEFORE_HOLD
                self._refuse_on_card(cq, run_id, "Not approved. " + hold
                                     + ("" if hold == MADE_BEFORE_HOLD else ". Resend it for review."))
                return None
        if decision == "regenerate":
            # rc86 A1: refused before it is decided, as on the review panel: the card keeps its buttons
            from .control import NO_MORE_VERSIONS, no_more_versions_words, regeneration_limit_reached
            if regeneration_limit_reached(self.db, run_id):
                # fix round 1, R9: Approve is named only where this card's Approve would not be refused (a held one)
                offered = not ReviewEvidence.load(self.db, run_id).hold
                self._answer_callback(cq["id"], f"{NO_MORE_VERSIONS}. "
                                      + no_more_versions_words(offered).replace("\n", " "))
                return None
        applied = self.db.decide_telegram_review(run_id, msg_id, decision, f"telegram:{user_id}", revision=revision)
        if not applied:
            existing = (self.db.get_approval(run_id) or {}).get("decision", "unknown")
            self._answer_callback(cq["id"], self._closed_words(existing))
            self._queue_navigation(lambda: self._strip_buttons(msg.get("message_id")))
            return existing

        if v2_card:
            self._v2_card_status(run_id, msg_id, decision)

        self._answer_callback(cq["id"], f"Decision: {decision.upper()}")
        self._queue_navigation(lambda: self._render_decision(cq, run_id, decision, user_id, revision=revision))
        return decision

    def _render_decision(self, cq, run_id, decision, user_id, *, revision=None):
        msg = cq.get("message") or {}
        msg_id = msg.get("message_id")
        orig_text = msg.get("text") or ""
        sender = cq.get("from") or {}
        # A name, not an ID; a placeholder first name such as "-" is no name.
        name = next((n for n in (sender.get("first_name"), sender.get("username")) if n and re.search(r"\w", n)), "you")
        who = html.escape(name)
        if decision == "approved" and config.TELEGRAM_CARDS_V2 and self._is_v2_card(run_id, msg_id):
            approval = self.db.get_approval(run_id) or {}
            if approval.get("revision") != revision or approval.get("decision") != decision:
                return
            until = undo_until(approval) if undo_minutes() > 0 else None
            undo_kb = _v2_undo_keyboard(self.db.run_key(run_id), revision, decision, until)
            # What happens, and when: the worker acts only once the Undo window has passed (UI-02). Plain text.
            from . import publishable
            posting = publishable.shown_record(self.db, run_id).get("posting")
            then = show_time(until, "%H:%M %Z") if until else ""   # with its zone, as the slot line and reminder
            dry = approval_is_dry(self.db, run_id)   # one rule for every approval caption (review N1)
            stamp_caption = (f"✅ Approved by {name} · " + (
                approval_consequence(self.db, run_id) if not until else
                f"dry run after {then} unless you undo; nothing is posted" if dry else
                f"books its slot after {then} unless you undo" if posting == "slot" else
                f"posts after {then} unless you undo"))
            self._api("editMessageCaption", data={
                "chat_id": self.chat_id, "message_id": msg_id,
                "caption": stamp_caption,
                "reply_markup": json.dumps(undo_kb),
            })
            self._close_review_need_notice(run_id, msg_id)
            return
        if decision in ("rejected", "regenerate") and msg_id:
            # One card for the whole decision (operator, 2026-10-23): the review becomes a short receipt
            # with the reason chips on it, instead of the full card plus a separate "Why?" message.
            if self._reason_card(msg_id, run_id, decision, who):
                # Its albums are not needed once decided; the card stays for the reason and any reply.
                from .telegram_state import get, put
                albums = [m for m in (get(self.db, "review-messages", run_id) or []) if isinstance(m, int) and m != msg_id]
                if albums:
                    self.delete_messages(albums)
                put(self.db, "review-messages", run_id, [msg_id])
                if decision == "rejected" and hasattr(self.db, "record_alert"):
                    # Its clock starts now, reason or not: a rejected Nazca card with no chip tapped stayed in
                    # the chat for good (operator, 2026-10-28). A reason or a reply settles it sooner.
                    self.db.record_alert("reason card", message_id=msg_id, kind="transient", expires_at=(
                        datetime.now(timezone.utc) + timedelta(minutes=REASON_CARD_MINUTES)).isoformat())
                return
        badge = (
            # Sentence case, as everywhere else (docs/telegram-style.md); the receipt replaces it once the
            # release check and publishing have a result.
            f"\n\n✅ <b>Approved</b> by {who} · {approval_consequence(self.db, run_id)}" if decision == "approved"
            else f"\n\n🔄 <b>Regeneration requested</b> by {who}" if decision == "regenerate"
            else f"\n\n❌ <b>Rejected</b> by {who}" if decision == "rejected"
            else f"\n\n✖ <b>Cancelled</b> by {who}"
        )
        # The card is rebuilt from the run's payload (the message text Telegram returns has lost its
        # formatting, and re-sending it as HTML could break on a stray "<").
        run = self.db.get_run(run_id) if hasattr(self.db, "get_run") else None
        if run and run.get("script_payload"):
            # With the gate's report, as on the card that was tapped (it said "Release gate: not run yet")
            from .publishable import shown_record
            shown = shown_record(self.db, run_id)   # what the tapped card showed would be posted
            cost_line = _payload_cost_line(self.db, run_id, run["script_payload"])
            rebuilt = {
                **run["script_payload"],
                **({"_publish_copy": shown} if shown else {}),
                **({"_run_cost_line": cost_line} if cost_line else {}),
            }
            updated_text = self.format_card_text(
                rebuilt,
                run_id,
                release=self._release_report(run),
                reserve=_tg_len(badge),
            ) + badge   # the badge fits: never paged
        elif orig_text:
            updated_text = html.escape(orig_text) + badge
        else:
            updated_text = f"Decision: <b>{html.escape(decision.upper())}</b> for {html.escape(self.db.run_label(run_id))}"
        from .card_ledger import record as record_card
        record_card(run_id, "decision", updated_text, None, msg_id)
        try:
            self._api("editMessageReplyMarkup", data={
                "chat_id": self.chat_id, "message_id": msg_id,
                "reply_markup": json.dumps({"inline_keyboard": []}),
            })
            if msg_id:
                self.edit_message_text(msg_id, updated_text)
            else:
                self.notify(updated_text, group="reviews", record_alert=False)
        except Exception as e:
            log.warning("Could not update Telegram card: %s", e)
        if decision in ("rejected", "regenerate"):
            self.ask_reason(run_id, decision)

    @staticmethod
    def _release_report(run: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return read_gate(run.get("master_video_path"))

    def stamp_review_outcome(self, run_id: str, outcome: str) -> bool:
        """After the decision and its result, the review card becomes a short receipt (what was approved and
        what happened), and the panel comes to the bottom: the card said "delivery not yet confirmed" long
        after a dry run had finished. The full review stays on record in the run folder and the database."""
        # One panel (operator, 2026-10-23): the decided review's card and its albums (cover, video,
        # carousel) leave the chat, and the receipt becomes the dashboard's "Last review" line. The receipt
        # sat above the dashboard as a second panel with the review's media still under it.
        appr = self.db.get_approval(run_id) if hasattr(self.db, "get_approval") else None
        mid = (appr or {}).get("telegram_message_id")
        if not self.is_configured():
            return False
        if clean_chat():
            # The decided review left the panel already (UI-01e); its item says what happened: a booking adds the
            # slot to "✅ Approved", a publication is the receipt's "📮 Posted" (the same item, in place).
            from .card_ledger import record as record_card
            record_card(run_id, "receipt", outcome)
            if outcome.startswith("🗓"):
                self.review.booked(run_id)
            return True
        from .control import LAST_REVIEW_KEY
        from .telegram_state import get, put
        cost_line = _payload_cost_line(getattr(self, "db", None), run_id, None)
        receipt = (f"<b>{html.escape(self.db.run_label(run_id))}</b>: {outcome}\n"
                   + (f"{cost_line}\n" if cost_line else "")
                   + f"<i>Run ID:</i> <code>{html.escape(run_id)}</code>")
        from .card_ledger import record as record_card
        record_card(run_id, "receipt", receipt)
        self.db.set_setting(LAST_REVIEW_KEY, json.dumps({"text": receipt, "at": time.time(), "run_id": run_id}))
        review = [m for m in (get(self.db, "review-messages", run_id) or []) if isinstance(m, int)]
        stale = sorted(set(review + ([mid] if isinstance(mid, int) else [])))
        try:
            shown = type(self.show_dashboard(fresh=True)) is int   # the panel first; then the review goes
        except Exception as e:
            log.debug("Could not bring the panel down after the receipt: %s", e)
            shown = False
        if shown and stale:
            self.delete_messages(stale)
            put(self.db, "review-messages", run_id, [])
        elif not shown and isinstance(mid, int):  # no panel: the card itself keeps the receipt
            self.edit_message_text(mid, f"🎬 {receipt}", buttons=[[DONE_BUTTON]])
        return True

    def _reason_card(self, message_id: int, run_id: str, decision: str, who: str) -> bool:
        """The decided review card, as a receipt that asks why (the reason chips edit this same card)."""
        from .improve import REASONS
        key = self.db.run_key(run_id)
        when = show_time(time.time(), "%H:%M %Z")
        if decision == "regenerate":
            head = (f"🔄 <b>Regeneration requested</b> by {who} at {when}. A new version is being made; its "
                    "progress card follows, and its review replaces this card. Pick what was wrong so it can act on it.")
        else:
            # Said as it is: a rejected topic is set aside, not queued (it said "goes back to the queue").
            head = (f"❌ <b>Rejected</b> by {who} at {when}. Nothing was posted; the topic is set aside "
                    "(restore it from the queue's \"Can be restored\" list).")
        verb = "regenerate" if decision == "regenerate" else "reject"
        text = (f"🎬 <b>{html.escape(self.db.run_label(run_id))}</b>\n\n{head}\n\n"
                f"📝 <b>Why {verb}?</b> One tap helps the next version (and the system) improve; then you can "
                f"reply to this card with details. [run {html.escape(key)}]")
        buttons = [{"text": label, "callback_data": f"rsn:{key}:{code}"} for code, label in REASONS.items()] + [DONE_BUTTON]
        return bool(self.edit_message_text(message_id, text, buttons=buttons))

    def ask_reason(self, run_id: str, decision: str) -> None:
        """One tap tells the system what was wrong; it goes to the improvement ledger and, for a
        regenerate, into the new run (script revised, or pictures re-planned)."""
        from .improve import REASONS
        key = self.db.run_key(run_id)
        buttons = [{"text": label, "callback_data": f"rsn:{key}:{code}"} for code, label in REASONS.items()]
        verb = "regenerate" if decision == "regenerate" else "reject"
        self.notify(f"📝 <b>Why {verb}?</b> One tap helps the next version (and the system) improve. "
                    f"After tapping, you can reply to this message with details. [run {html.escape(key)}]",
                    buttons=buttons, record_alert=False, group="reviews")

    def show_regeneration_plan(self, run_id: str, fb: Dict[str, Any], plan: str) -> bool:
        """The decided review card, once the new version has settled what it carries over: what it keeps and
        redoes, said before it starts (2026-10-26: the card said "made fresh" while the script was kept word
        for word). It stays a reason card ("✅ Reason:" and the run tag), so a reply still adds details."""
        from .control import clip_words
        from .improve import REASONS
        mid = (self.db.get_approval(run_id) or {}).get("telegram_message_id")
        if not self.is_configured() or not isinstance(mid, int):
            return False
        if clean_chat():
            return False   # the review panel is not this run's card any more (UI-01e)
        reason = fb.get("reason")
        said = (f"✅ Reason: <b>{html.escape(REASONS.get(reason, reason))}</b>"
                + (f": <i>{html.escape(clip_words(str(fb['text']), 200))}</i>" if fb.get("text") else "") + "."
                if reason else "✅ Reason: <b>none given</b>.")
        text = (f"🎬 <b>{html.escape(self.db.run_label(run_id))}</b>\n\n🔄 <b>New version starting.</b> {plan}\n\n"
                f"{said} Reply to this card to add details; steps not yet run use them. "
                f"Its review replaces this card. [run {html.escape(self.db.run_key(run_id))}]")
        return bool(self.edit_message_text(mid, text, buttons=[[DONE_BUTTON]]))

    # ------------------------------------------------------------ notifications
    NOTICE_TTL_MINUTES = 360  # an informational notice leaves the chat after this; its record stays in the database

    def notify(self, text: str, buttons: Optional[list] = None, transient: Optional[bool] = None, ttl_minutes: Optional[int] = None,
               record_alert: bool = True, silent: bool = False, group: Optional[str] = None,
               section: str | None = None, key: str | None = None, subject: str | None = None,
               run: str | None = None, replace: bool = False, actions: list | None = None,
               due: float | None = None, slot: float | None = None, matter: str | None = None) -> bool:
        """Sends an operational message (HTML), optionally with inline buttons (single or multi-row).
        Never raises: alerts must not break a run. `actions` are the clean chat's item-page buttons for a notice
        that had none of its own (design §10.2); the earlier chat ignores them, as it did before.
        In Telegram V2 (TELEGRAM_CARDS_V2), routes by topic (group):
          studio (4906), needs (4907), reviews (4908), runs (4909), info (4910).
        Only a Needs-you notice rings (group or section "needs"); every other one is sent with
        disable_notification, in either layout (QF-71: in the earlier layout every notice rang). A call that names
        neither group nor section is silent too (operator, 2026-11-16: one rule)."""
        if config.TELEGRAM_CARDS_V2 and not group and config.RELIC_STRICT_TOPICS:
            raise ValueError("TELEGRAM_CARDS_V2 requires explicit 'group' parameter on all notify() calls.")
        if "needs" not in (group, section):
            silent = True  # strictly: "only Needs you rings"
        if transient is None:
            transient = not buttons
        if ttl_minutes is None:
            ttl_minutes = self.NOTICE_TTL_MINUTES if transient else 0
        panel = _PANEL.get()
        if panel and panel[0] is self:
            if len(panel) > 4 and self._panel_revisions.get(self._current_panel(panel[1]), 0) != panel[4]:
                panel[3] = True
                return False
            panel[3] = True
            # Every screen a command draws keeps a way back to the dashboard (a command's own button
            # list, such as /bump's topics, often had none).
            return self.show_navigation_panel(panel[1], text, is_media=panel[2], buttons=navigation_buttons(buttons))
        if config.TELEGRAM_CLEAN_CHAT and not (group == "studio" and record_alert is False):
            # The clean chat (UI-01): a sender's notice is an item of the pinned notifications panel, never a
            # message of its own. Only the screens a command draws (studio, unrecorded) still send here.
            return self._post_notice(text, buttons, group, section, key, subject, run, replace, record_alert,
                                     actions, due, slot, matter)
        if not self.is_configured():
            log.info("Notification (Telegram not configured): %s", text)
            if record_alert and hasattr(self.db, "record_alert"):
                self.db.record_alert(text, message_id=None, kind="transient" if transient else "persistent")
            return False
        text = operator_text(_MASKER.mask(text))  # error details can carry a credential, or a host path; never shown
        # No message is a dead end: one tap back to the panel, whether or not it carries buttons of its own
        # (a timeout notice or a proposal card had only its actions: 2026-10-25 overhaul).
        buttons = navigation_buttons(buttons) if buttons else [DONE_BUTTON]
        offered = buttons   # the notice's own buttons, before a long text's page arrows
        from .telegram_pages import panel as paginate
        text, buttons = paginate(self.db, text, buttons)
        truncated_text = text
        data = {"chat_id": self.chat_id, "text": truncated_text, "parse_mode": "HTML", "disable_web_page_preview": "true"}
        if config.TELEGRAM_CARDS_V2:
            tid = config.TELEGRAM_TOPICS.get(group or "studio", config.TELEGRAM_TOPICS["studio"])
            data["message_thread_id"] = tid
        if silent:
            data["disable_notification"] = "true"
        if buttons:
            markup = {"inline_keyboard": format_responsive_keyboard(buttons)}
            data["reply_markup"] = json.dumps(markup)
        try:
            res = self._api("sendMessage", data=data)
            msg_id = res.get("message_id") if isinstance(res, dict) else None
            expires_at = None
            if transient and ttl_minutes > 0:
                expires_at = (datetime.now(timezone.utc) + timedelta(minutes=ttl_minutes)).isoformat()
            # A transient message is always recorded: its expiry lives in that record (without it, it stayed).
            if (record_alert or transient) and hasattr(self.db, "record_alert"):
                self.db.record_alert(text, message_id=msg_id, kind="transient" if transient else "persistent", expires_at=expires_at)
                self._remember_actions(msg_id, offered)   # the clean chat's first start keeps them (§13)
            return msg_id if msg_id else True
        except Exception as e:
            err_msg = str(e).lower()
            if "message is not modified" in err_msg:
                return True
            if "can't parse entities" in err_msg:
                log.warning("Telegram parse error in notify (%s); falling back to plain text", e)
                try:
                    fallback_data = dict(data)
                    fallback_data.pop("parse_mode", None)
                    fallback_data["text"] = re.sub(r"<[^>]+>", "", text)[:4000]
                    res = self._api("sendMessage", data=fallback_data)
                    msg_id = res.get("message_id") if isinstance(res, dict) else None
                    if record_alert and hasattr(self.db, "record_alert"):
                        self.db.record_alert(text, message_id=msg_id, kind="transient" if transient else "persistent")
                    return msg_id if msg_id else True
                except Exception as e2:
                    log.warning("Fallback plain text notify also failed: %s", e2)
            log.warning("Could not send Telegram notification: %s", e)
            return False

    def _post_notice(self, text: str, buttons: list | None, group: str | None, section: str | None,
                     key: str | None, subject: str | None, run: str | None, replace: bool,
                     record_alert: bool, extra: list | None = None, due: float | None = None,
                     slot: float | None = None, matter: str | None = None) -> bool:
        """A sender's message as a notifications-panel item (design §8): Needs you for group "needs" (or a
        notice with actions to take), info for the run log and info groups. Its buttons become the item page's
        actions, its links lines of the body; `due`, its deadline, and `slot`, the booked slot it holds up (L1), order
        Needs you. Returns True, never a message
        id: nothing was sent."""
        from . import notifications as notes
        from .asset_names import topic_dir_of
        try:   # a run's notice names its topic's photos by their sheet numbers; any other, no file or path (r5 item 6)
            topic = topic_dir_of((self.db.get_run(self.db.resolve_run(run)) or {}).get("topic_id")) if run else None
        except Exception:  # noqa: BLE001 - alerts must not break a run: named without the topic
            topic = None
        text = operator_text(_MASKER.mask(text), topic)
        emoji, title, parsed_subject, body = notes.parse(text)
        subject = subject or parsed_subject
        links = notes.links_from(buttons)
        if links:
            body = (body + "\n" if body else "") + " · ".join(links)
        actions = notes.actions_from(buttons)
        actions += [a for a in notes.actions_from([list(extra or [])]) if a not in actions]
        if section is None:
            section = (notes.NEEDS if group == "needs" else notes.INFO if group in ("runs", "info", "reviews")
                       else notes.NEEDS if actions else notes.INFO)
        try:
            notes.post(self.db, section, key or "", title, body, emoji=emoji, subject=subject or "",
                       actions=actions, run=run, replace=replace, due_at=due, slot_at=slot, matter=matter)
        except Exception as e:  # noqa: BLE001 - alerts must not break a run
            log.warning("Could not record the notice %r: %s", title, e)
            return False
        if record_alert and hasattr(self.db, "record_alert"):
            self.db.record_alert(text, message_id=None, kind="persistent")   # the alert history, as before
        self.layout.kick()
        return True

    @property
    def review(self):
        """The clean chat's one review panel (review_panel.ReviewPanel), made on first use."""
        if getattr(self, "_review", None) is None:
            from .review_panel import ReviewPanel
            self._review = ReviewPanel(self)
        return self._review

    @property
    def layout(self):
        """The clean chat's renderer for this bot (telegram_layout.Layout), made on first use."""
        if getattr(self, "_layout", None) is None:
            from .telegram_layout import Layout
            self._layout = Layout(self)
        return self._layout

    # ------------------------------------------------------------ the ordered re-post (UI-01f)
    def _note_update(self, update: dict[str, Any]) -> None:
        """An update from the chat: the operator was active now (the re-post waits for an idle moment), its message
        id is the newest seen (the gap sweep's bound), and a message just received is not swept while it is read.
        Only an update from this bot's own chat counts: another chat's message ids are no bound here, and its sender
        is not the operator at work (QF-177: a foreign chat's update advanced the cleanup cursor)."""
        from .layout_repost import chat_scope, seen
        msg = update.get("message") or (update.get("callback_query") or {}).get("message") or {}
        if str((msg.get("chat") or {}).get("id", "")) != str(self.chat_id):
            return
        mid = msg.get("message_id")
        if mid:
            seen(self.db, mid, chat_scope(self))
        if update.get("message") and mid:
            recent = self.__dict__.setdefault("_recent_ids", {})
            recent[int(mid)] = self._chat_moved_at = time.time()   # it arrived under the review card
            for old in [k for k, at in recent.items() if time.time() - at > 120]:
                recent.pop(old, None)
        sender = (update.get("message") or update.get("callback_query") or {}).get("from") or {}
        if str(sender.get("id", "")) in self.approver_ids:
            self._last_activity = time.time()

    def panel_copy(self, message_id: int | None, name: str) -> dict[str, Any] | None:
        """A layout panel as it shows now, as sendMessage data (silent is added by the caller): the content last
        drawn in it, or for a dashboard with none recorded its home screen, for a progress panel its run's
        current stage."""
        from .telegram_pages import panel as paginate
        content = None
        if message_id:
            content = (getattr(self, "_content", {}) or {}).get(self._current_panel(int(message_id)))
        if name == "dashboard" and getattr(self, "_pending_dashboard", None):
            content = self._pending_dashboard
        if name.startswith("progress:"):
            # an ended run's outcome line (L-4), as recorded on its row: the run's worker edited it, so this process
            # may still hold the panel's earlier content
            from .telegram_layout import slot as layout_slot
            line = ((layout_slot(self.db, name) or {}).get("payload") or {}).get("outcome")
            if line:
                content = (str(line), [])
        if content is None and name == "dashboard":
            from .config import ASSETS_DIR
            from .control import dashboard_text_and_buttons
            content = dashboard_text_and_buttons(self.db, getattr(self, "next_run_func", lambda: None)(), assets_dir=ASSETS_DIR)
        if content is None and name.startswith("progress:"):
            run_id = name.partition(":")[2]
            content = (f"{hourglass()} <b>Progress</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>",
                       self._progress_buttons(run_id))
        if content is None:
            return None
        self.__dict__.setdefault("_copied", {})[name] = content   # what the new copy shows (adopt_copies)
        text, buttons = content
        text, buttons = paginate(self.db, operator_text(_MASKER.mask(text)), buttons)
        return {"chat_id": self.chat_id, "text": safe_html_truncate(text, 4000), "parse_mode": "HTML",
                "disable_web_page_preview": "true",
                "reply_markup": json.dumps({"inline_keyboard": format_responsive_keyboard(buttons) if buttons else []})}

    def adopt_copies(self, sent: dict[str, int], old: dict[str, int | None]) -> None:
        """After the re-post's swap: each panel's new message takes over its old one's screen, path, content and
        taps (the alias table); the progress record and the reviews follow their panels."""
        with self._panel_lock:
            for name, new in sent.items():
                before = old.get(name)
                media = name == "review"
                if before:
                    before = int(before)
                    self._panel_aliases[before] = int(new)
                    for cache in (self._panel_screen, self._panel_origin, self._panel_trail, self._panel_note,
                                  self._panel_revisions,
                                  self.__dict__.setdefault("_content", {})):
                        if before in cache:
                            cache[int(new)] = cache[before]
                self._panel_media[int(new)] = media
                copied = self.__dict__.setdefault("_copied", {}).pop(name, None)
                if copied is not None:
                    self.__dict__.setdefault("_content", {})[int(new)] = copied
        for name, new in sent.items():
            self._record_kind(int(new), media=name == "review")
            if name.startswith("progress:"):
                try:
                    record = json.loads(self.db.get_setting("active_progress") or "{}")
                except ValueError:
                    record = {}
                if record.get("run_id") == name.partition(":")[2]:
                    record["message_id"] = int(new)
                    self.db.set_setting("active_progress", json.dumps(record))
                self._last_progress_edit[int(new)] = time.monotonic()
            elif name == "review":
                self.review._sync_input(self.review.view())

    def pending_legacy_reviews(self) -> list[dict[str, Any]]:
        """Reviews waiting on a card of the earlier layout (no review-panel record): moved into the review panel at
        the first start of the clean chat's re-post build (design §13)."""
        from .review_panel import STATE
        from .telegram_state import get
        out = []
        for approval in self.db.list_pending_approvals():
            run = self.db.get_run(approval["run_id"]) or {}
            if run.get("status") == "pending_approval" and run.get("master_video_path") and not get(self.db, STATE, approval["run_id"]):
                out.append(run)
        return out

    def redeliver_review(self, run: dict[str, Any]) -> int | None:
        """The review copy sent again (as a Resend does), into the review panel. A review video that must be made
        again first (a review from before proxies were recorded) is made and sent in a `review-video` thread
        (send_prepared_review): this is called while the layout is rebuilt, which must not wait minutes on it.
        Returns the message ID when it was sent at once, else None."""
        from .telegram_state import proven_review_proxy
        root = Path(run["master_video_path"]).parent
        cover = Path(run.get("thumbnail_cover_path") or root / "thumbnail_cover.jpg")
        payload = run.get("script_payload") or {}
        video = proven_review_proxy(run)   # the proxy only when it is proven to be of this master
        if video is not None:
            return self.send_approval_request(video, cover, payload, run["run_id"])
        threading.Thread(target=send_prepared_review, args=(self, self.db, run, cover, payload),
                         name="review-video", daemon=True).start()
        return None

    def legacy_message_ids(self) -> list[int]:
        """Every message id the earlier layout recorded (design §13): alerts, review cards and albums, the timeout
        and "Review waiting" notices, cards, media screens, the messages runs were mapped to."""
        from .layout_repost import STUCK_KEY
        ids: set = set(self.db.list_known_message_ids() if hasattr(self.db, "list_known_message_ids") else [])
        with self.db._conn() as conn:
            for namespace, key, value in conn.execute(
                    "SELECT namespace, key, value FROM telegram_transport WHERE namespace IN "
                    "('review-messages', 'timeout-notice', 'review-need-notice', 'message-run', 'review-cover')"):
                try:
                    data = json.loads(value)
                except ValueError:
                    data = None
                if namespace == "message-run":
                    tail = str(key).rpartition(":")[2]
                    if tail.isdigit():
                        ids.add(int(tail))
                elif isinstance(data, list):
                    ids.update(m for m in data if isinstance(m, int))
                elif isinstance(data, int):
                    ids.add(data)
        for card in self.db.list_telegram_cards() if hasattr(self.db, "list_telegram_cards") else []:
            if card.get("card_kind") == "layout":
                continue
            payload = card.get("payload") or {}
            ids.update(m for m in (card.get("message_id"), payload.get("video_mid"), payload.get("card_mid"))
                       if isinstance(m, int))
        ids.update(self._media_ids())
        stuck = set(json.loads(self.db.get_setting(STUCK_KEY) or "[]") or [])
        return sorted(m for m in ids if isinstance(m, int) and m > 0 and m not in stuck)

    def legacy_notices(self) -> list[dict[str, Any]]:
        """The earlier chat's notices still in the chat (alerts not purged: persistent ones, and transient ones not
        yet expired) younger than 48 hours, oldest first: {"id", "text", "message_id", "run", "kind", "actions"}
        (design §13). The run is the one their message was mapped to, if any; the actions are the buttons the notice
        carried when this build recorded them (_remember_actions), else none."""
        from .telegram_state import get
        now = datetime.now(UTC)
        cutoff = now - timedelta(hours=48)
        out = []
        try:
            with self.db._conn() as conn:
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, message_id, text, kind, expires_at, created_at FROM alerts WHERE purged = 0 "
                    "AND message_id IS NOT NULL AND kind IN ('persistent', 'transient') ORDER BY id")]
        except Exception as e:  # noqa: BLE001 - no alerts table: nothing to move
            log.debug("No earlier notices to move: %s", e)
            return []
        for row in rows:
            try:
                created = datetime.fromisoformat(str(row["created_at"]))
                expires = datetime.fromisoformat(str(row["expires_at"])) if row.get("expires_at") else None
            except ValueError:
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if expires is not None and expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            if created < cutoff or not str(row.get("text") or "").strip():
                continue
            if row["kind"] == "transient" and expires is not None and expires <= now:   # gone with its lifetime
                continue
            key = f"{self.chat_id}:{row['message_id']}"
            run = get(self.db, "message-run", key)
            actions = get(self.db, LEGACY_ACTIONS_NS, key) or []
            out.append({"id": row["id"], "text": row["text"], "message_id": row["message_id"], "run": run or None,
                        "kind": row["kind"], "actions": [a for a in actions if isinstance(a, dict)]})
        return out

    def _remember_actions(self, message_id: Any, buttons: Any) -> None:
        """A notice's own buttons, kept by its message id (the alerts table records only its text): when the clean
        chat starts (§13) its Needs-you item offers the same actions instead of only Details or 📊 Status."""
        from . import notifications as notes
        actions = notes.actions_from(buttons)
        if not (message_id and actions):
            return
        try:
            from .telegram_state import put
            put(self.db, LEGACY_ACTIONS_NS, f"{self.chat_id}:{message_id}", actions)
        except Exception as e:  # noqa: BLE001 - a notice is never lost over its record
            log.debug("Could not keep the notice's buttons: %s", e)

    def chat_is_older_than_48h(self) -> bool:
        """Whether the earlier chat holds messages the bot can no longer delete (its oldest recorded alert)."""
        try:
            with self.db._conn() as conn:
                row = conn.execute("SELECT MIN(created_at) FROM alerts WHERE message_id IS NOT NULL").fetchone()
            oldest = datetime.fromisoformat(str(row[0])) if row and row[0] else None
        except Exception:  # noqa: BLE001 - unknown: no note
            return False
        if oldest is None:
            return False
        if oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=UTC)
        return datetime.now(UTC) - oldest > timedelta(hours=48)

    def stopped_footer(self, line: str) -> bool:
        """A clean stop: the dashboard's last line says the bot is stopped (design §7.3)."""
        stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()):
            return False
        with self._dashboard_lock:   # a dashboard edit (telegram_layout's lock order: taken before Layout._lock)
            mid = self._current_panel(int(stored))
            content = (getattr(self, "_content", {}) or {}).get(mid)
            if not content or self._is_media(mid):
                return False
            text, buttons = content
            return self.edit_message_text(mid, f"{text}\n\n<i>{html.escape(line)}</i>", buttons=buttons)

    def service_stopped(self) -> None:
        """The bot or daemon stops cleanly: said on the dashboard and in the service-state item, then the renderer
        lease is released (the next process takes it at once). The renderer thread stops first, so nothing draws
        after the stop line; only the renderer says it (the lease)."""
        layout = self.layout
        try:
            layout.halt()
            if layout.is_renderer():
                layout.repost.stopping()
        except Exception as e:  # noqa: BLE001 - stopping goes on
            log.warning("Could not say the bot stopped: %s", e)
        finally:
            layout.release()

    def _notifications_tap(self, cq: dict[str, Any], command_handler) -> None:
        """A tap on the notifications panel (n:<item>[:<verb>], np:<page|i…|l…|g…>, nall, nundo). It acts in place
        with a toast, or opens a dashboard screen in the dashboard; it never sends a message. Every verb names its
        item (n:<id>:<verb>), so a tap never acts on another item than the one drawn. Acting on an item opens the next
        one in place (act-and-advance, ruling 2026-12-19), with a line saying what was done."""
        from . import notifications as notes
        data = cq.get("data", "")
        action, _, rest = data.partition(":")
        state = notes.view(self.db)
        answer = ""
        dispatch = None
        acting = None
        opened_from = None   # the item whose button opens a screen (rc84 item 2: that screen's ← comes back to it)
        tapped = (cq.get("message") or {}).get("message_id")
        # rc84 item 2: ← Notification, tapped on a screen an item opened in the dashboard: the item, and the
        # dashboard as it was before that screen
        returning = action == "n" and ":" not in rest and bool(tapped) and self._is_dashboard(tapped)
        if action == "np":
            answer = notes.open_list(self.db, rest, state)   # a group that no longer is says so (L7)
        elif action == "nall":
            # QF-200: the button names the info it was drawn over (nall:<token>); one drawn before carries none and
            # is a list that changed. A replay never dismisses an item that arrived since.
            ids = notes.dismiss_all_info(self.db, token=rest)
            notes.set_view(self.db)
            if ids is None:
                applied = bool(rest) and rest == self.db.get_setting(notes.BULK_DONE_KEY)
                answer = ("That dismissal was already handled." if applied
                          else "The list changed since it was drawn: nothing was dismissed. Check it, then tap again.")
            else:
                answer = f"{len(ids)} info dismissed. Undo for {notes.UNDO_SECONDS} s." if ids else "No info to dismiss"
        elif action == "nundo":
            # QF-200: an Undo restores only its own batch (nundo:<token>), and says what it did
            record = notes.undo_record(self.db)
            batch = len(record.get("ids") or [])
            if not rest or (record.get("undone") or record.get("token")) != rest:
                answer = "That Undo was for an earlier dismissal: nothing changed."
            elif record.get("undone"):
                answer = "Already undone"
            else:
                back = notes.undo_dismiss_all(self.db, token=rest)
                answer = ("Too late to undo" if not notes.undo_record(self.db).get("undone") else
                          "Restored" if back == batch else
                          f"Restored {back} of {batch}: the others were replaced since, or the panel is full "
                          "(📊 Status › 🗒️ What happened keeps them)")
            notes.set_view(self.db, kind="info")
        elif action == "n":
            ref, _, verb = rest.partition(":")
            item = notes.get(self.db, int(ref)) if ref.isdigit() else None
            group = str(state.get("group") or "")
            alone = bool(state.get("alone"))
            if not item:
                answer = "That item has gone."
                notes.set_view(self.db)
            elif not verb:   # a number, a ◀/▶ step, or ← Back from Later's choices: that item, open in place
                notes.set_view(self.db, int(state.get("page") or 1) if not state.get("list") else 1, item["id"])
            elif verb == notes.OPEN_ONE:   # a group's member by itself: its whole text, parts and ← Group
                notes.set_view(self.db, 1, item["id"], group=notes.group_ref(notes.group_key(item)), alone=True)
            elif verb == notes.UNDO_ONE:   # the last single Dismiss or Later, undone (its item, by id)
                answer = notes.undo_one(self.db, item["id"])
                notes.set_view(self.db, 1, item["id"])
            elif item["state"] != notes.OPEN:
                # UI-01g: the toast says what the item's page says (an info item that left by its time moved to
                # Notices; it was not "dealt with")
                answer = notes.GONE_WORDS.get(item["state"], notes.GONE_WORDS[""])
                notes.set_view(self.db, 1, item["id"])
            elif verb == notes.DISMISS:
                after = notes.next_view(self.db, item["id"])
                notes.close(self.db, item["id"], notes.DISMISSED)
                notes.set_last(self.db, item, "Dismissed", notes.DISMISS)
                notes.set_view(self.db, **after)
                answer = "Dismissed"
            elif verb in (notes.LATER, *notes.LATER_CHOICES) and notes.timed(item, slots := notes.upcoming_slots(
                    self.db)):   # H2: an item with a deadline, or that holds up a booked post, stays in Needs you
                answer = notes.refusal(item, slots, time.time())   # R5: the real reason
                notes.set_view(self.db, 1, item["id"], group=group, alone=alone)
            elif verb == notes.LATER:   # how long: a day, a week, or until what it says changes
                notes.set_view(self.db, 1, item["id"], group=group, choose=item["id"], alone=alone)
            elif verb in notes.LATER_CHOICES:
                text, seconds = notes.LATER_CHOICES[verb]
                if item["section"] != notes.NEEDS:
                    answer = "Only an item that needs you waits for later."
                    notes.set_view(self.db, 1, item["id"])
                else:
                    after = notes.next_view(self.db, item["id"])
                    notes.park(self.db, item["id"], seconds)
                    notes.set_last(self.db, item, "Parked", notes.LATER)
                    notes.set_view(self.db, **after)
                    answer = f"Later: {text[:1].lower() + text[1:]}"
            elif verb == notes.BRING_BACK:
                answer = "Back in Needs you" if notes.unpark(self.db, item["id"]) else "It is already back."
                notes.set_view(self.db, 1, item["id"])
            elif notes.part_of(verb):   # another part of a long body (QF-216), in place
                notes.set_view(self.db, 1, item["id"], part=notes.part_of(verb), group=group, alone=alone)
            elif notes.find_action(item, verb):
                dispatch = notes.find_action(item, verb)["callback_data"]
                if notes.opens_a_screen(dispatch):   # a screen: drawn in the dashboard, the item stays open
                    notes.set_view(self.db, 1, item["id"], group=group, alone=alone)
                    opened_from = item["id"]
                else:   # an action: the item closes only once it is done (_act_on_item)
                    acting = item
            else:
                answer = "That button is no longer offered."
        if acting is not None:
            self._act_on_item(cq, acting, dispatch, command_handler, str(state.get("group") or ""))
            return
        if dispatch is None:
            self._answer_callback(cq["id"], answer)
        try:
            self.layout.redraw()
        except Exception as e:  # noqa: BLE001 - the tap's own action still runs
            log.warning("Could not redraw the notifications panel: %s", e)
        if dispatch is not None:
            if opened_from is not None:
                cq["_from_item"] = opened_from   # rc84 item 2: the screen's ← comes back to this item
            self._dispatch_in_dashboard(cq, dispatch, command_handler)
        elif returning:
            self._back_from_item_screen(cq, command_handler)

    def _back_from_item_screen(self, cq: dict[str, Any], command_handler) -> None:
        """← Notification (rc84 item 2): the item is open again in the notifications panel (above), and the
        dashboard shows what it showed before the item's screen opened (Details over Posting: Posting again), the
        Dashboard when that is not known."""
        stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()):
            return
        with self._panel_lock:
            mid = self._current_panel(int(stored))
            opened = self._panel_note.pop(mid, None) or {}
            before = list(opened.get("trail") or [])[:-1]
            callback = opened.get("before") or "cdash:"
            if callback in before:   # fix round 1, R10: the path up to the screen put back (an answer's own way back)
                before = before[:len(before) - before[::-1].index(callback)]
            else:   # rc86 A11: the path does not hold what is put back
                before = [callback]
            self._panel_trail[mid] = before
            self._panel_screen[mid] = callback
            self._panel_revisions[mid] = self._panel_revisions.get(mid, 0) + 1
            revision = self._panel_revisions[mid]
        message = {"message_id": mid, "chat": {"id": self.chat_id}}
        # The bot's own redraw, not a tap: ← Notification was audited when it was tapped (_audit_tap)
        self._process_update({"callback_query": {"id": cq["id"], "from": cq.get("from") or {}, "message": message,
                                                 "data": callback, "_revision": revision, "_synthetic": True}},
                             command_handler)

    def _act_on_item(self, cq: dict[str, Any], item: dict[str, Any], callback: str, command_handler,
                     group: str = "") -> None:
        """An item's action (Re-render, Back to the queue, Retry, Resend for review ...), run as a tap on the dashboard.
        The item closes only when the action was done (design §6.1, spec: Needs you stays until handled); when it
        was refused or failed, the item stays open and its page says why, in the handler's own words (design §10.1).
        Done, the next item opens in place with a line saying what was done (act-and-advance). The tap gets one toast
        saying what happened; nothing is sent as a message (design §6.1, §9)."""
        from . import notifications as notes
        kind, _, target = callback.partition(":")
        after = notes.next_view(self.db, item["id"])   # the next item as drawn, read before this one leaves
        acting = {"cq": cq["id"], "done": None, "reason": "", "said": "", "toasts": [], "asked": False}
        token = _ITEM_ACTION.set(acting)
        error = None
        try:
            self._dispatch_in_dashboard(cq, callback, command_handler)
        except Exception as e:  # noqa: BLE001 - a failed action leaves its item open, saying why
            error = e
            log.warning("The item's %s action failed: %s", kind, _MASKER.mask(str(e)))
        finally:
            _ITEM_ACTION.reset(token)
        done = acting["done"]
        if done is None:
            done = error is None and self._item_action_done(kind, target)
        reason = acting["reason"] or acting["said"] or next((t for t in acting["toasts"] if t not in PLAIN_TOASTS), "") or (
            f"it failed ({type(error).__name__}). Try again, or open Details." if error is not None else "")
        # the item's page and the panel's last line name an asset as the operator knows it, as the tap's toast does
        # (r5 integration: a refused Book again's reason drew a host path and a photo's file name on its item)
        reason = operator_text(reason, self._item_topic(item))
        now = notes.get(self.db, item["id"]) or item
        if acting["asked"] and error is None and now.get("state") == notes.OPEN:
            # It asked first (telegram_ui.ASKS_WHEN_TAPPED: Cancel job of a long or paid job): nothing is answered
            # yet, so the item stays open, as an opener's does, with no "not done" note (r5, F2-2)
            notes.set_view(self.db, 1, item["id"], group=group)
            toast = next((t for t in acting["toasts"] if t not in PLAIN_TOASTS), "") or acting["said"] or "Opened"
        elif now.get("state") != notes.OPEN or done:
            if now.get("state") == notes.OPEN and not str(item.get("dedupe_key", "")).startswith("cond:"):
                notes.close(self.db, item["id"], notes.HANDLED)   # a condition resolves itself
            toast = acting["said"] or next((t for t in acting["toasts"] if t not in PLAIN_TOASTS), "") or "Done"
            notes.set_last(self.db, item, notes.clip(notes.plain(operator_text(toast, self._item_topic(item))), 60))
            notes.set_view(self.db, **after)
        else:
            notes.note(self.db, item["id"], reason or "the action did not run.")
            notes.set_view(self.db, 1, item["id"], group=group)
            toast = notes.clip(notes.plain(reason), 190) or "Not done"
        self._answer_callback(cq["id"], notes.clip(notes.plain(toast), 190))
        try:
            self.layout.redraw()
        except Exception as e:  # noqa: BLE001 - the item is recorded; the next tick draws it
            log.warning("Could not redraw the notifications panel: %s", e)

    def _proposal_decided(self, cq: dict[str, Any], msg_id: int | None, is_media: bool, reply: Any,
                          command_handler) -> None:
        """An improvement proposal's decision (Adopt, Decline, Noted, Queue fix, Revert) in the clean chat: its answer
        is the tap's toast, and the panel it was tapped in shows the Improvements list again (2026-12-19), so no
        receipt stays in the chat. A card sent as a message of its own (before this release) leaves, and the list
        is drawn in the dashboard."""
        from . import notifications as notes
        from .telegram_ui import with_nav
        text = reply[0] if isinstance(reply, tuple) else str(reply or "")
        self._answer_callback(cq["id"], notes.toast(text) or "Done")   # L6: the decision word, the rule cut first
        screen = command_handler("cimprove", "")
        body, buttons = screen if isinstance(screen, tuple) else (str(screen or ""), [])
        if msg_id and self._is_dashboard(msg_id):
            self.show_navigation_panel(msg_id, body, is_media=is_media,
                                       buttons=with_nav(buttons, self.back_for(msg_id, "cimprove:")))
            return
        if msg_id:
            self.delete_message(msg_id)
        self.show_dashboard(body, with_nav(buttons, "cstat:"))

    @staticmethod
    def _item_outcome(done: bool, reason: str = "") -> None:
        """A branch that ran an item's action says whether it was done (and if not, why)."""
        acting = _ITEM_ACTION.get()
        if acting is not None:
            acting["done"] = bool(done)
            acting["reason"] = "" if done else str(reason or "")

    def _item_topic(self, item: dict[str, Any]):
        """The photo set folder of the item's run, so its words name that topic's photos by their sheet numbers
        (asset_names); None when it has no run or it cannot be read."""
        from .asset_names import topic_dir_of
        try:
            run_id = item.get("run_id")
            return topic_dir_of((self.db.get_run(run_id) or {}).get("topic_id")) if run_id else None
        except Exception:  # noqa: BLE001 - named without the topic
            return None

    @staticmethod
    def _item_asked() -> None:
        """A branch that ran an item's action only asked a question (telegram_ui.ASKS_WHEN_TAPPED): the item stays
        open until it is answered."""
        acting = _ITEM_ACTION.get()
        if acting is not None:
            acting["asked"] = True

    def _item_action_done(self, kind: str, target: str) -> bool:
        """Whether an item's action did what its item asks, read from the recorded state where there is one (a
        topic back in the queue, a booking posted); any other action that ran without an error is done."""
        if kind in CLOSE_THEIR_ITEM:   # done means its item was closed by it (handled above)
            return False
        if kind in SAY_THEIR_OUTCOME or kind in DONE_ON_DELIVERY:   # its handler or its delivery says so
            return False
        try:
            if kind == "requeue":
                from .telegram_images import topic_id_of
                return (self.db.get_topic_by_id(topic_id_of(self.db, target)) or {}).get("status") == "queued"
            if kind == "retrypost" and target.strip().isdigit():
                post = next((p for p in self.db.list_scheduled_posts(
                    ("pending", "waiting", "published", "failed", "unknown", "cancelled", "expired", "blocked"))
                    if p["id"] == int(target)), None)
                return bool(post) and post.get("status") == "published"
            ref = target.partition(":")[0].strip()
            if kind == "movepost" and ref.isdigit():
                # Book again on a "Not posted" item (r5 item4): done only once its booking is no longer blocked; a
                # "⏭ Not booked again" keeps the item open with its reason (r5 integration)
                return not any(p["id"] == int(ref) for p in self.db.list_scheduled_posts(("blocked",)))
        except Exception as e:  # noqa: BLE001 - not known: the item stays open (never lost)
            log.warning("Could not tell whether the %s action was done: %s", kind, e)
            return False
        return True

    @staticmethod
    def _item_reply(reply: Any) -> None:
        """An item's action answered: its first line is what the toast (or, when not done, the item) says."""
        acting = _ITEM_ACTION.get()
        text = reply[0] if isinstance(reply, tuple) else reply
        if acting is not None and not acting["said"] and isinstance(text, str) and text.strip():
            from . import notifications as notes
            acting["said"] = " ".join(notes.plain(text.strip().split("\n\n", 1)[0]).split())
        if acting is not None and acting["done"] is None and getattr(text, "done", None) is not None:
            # The handler said whether it was done (notifications.Outcome): its words are only what is shown
            TelegramApprovalBot._item_outcome(bool(text.done), acting["said"])

    def _say_reply(self, cq: dict[str, Any], reply: Any) -> None:
        """The clean chat's answer to a tap whose reply only acknowledges (Back to the queue, Resend for review):
        the callback's toast when it fits (≤ 190 characters) and the tap is not answered yet, else a line drawn in
        the dashboard. Never a message (design §6.1, §9: "No other ring")."""
        from . import notifications as notes
        text = reply[0] if isinstance(reply, tuple) else reply
        if not (isinstance(text, str) and text.strip()):
            return
        plain_text = " ".join(notes.plain(text).split())
        acting = _ITEM_ACTION.get()
        if acting is not None and acting["cq"] == cq.get("id"):
            acting["said"] = plain_text
            if len(plain_text) <= 190:
                return
        elif len(plain_text) <= 190 and cq.get("id") not in self._answered:
            self._answer_callback(cq["id"], plain_text)
            return
        self.show_dashboard(text, [[DONE_BUTTON]])

    def dashboard_idle_tick(self, now: float | None = None) -> bool:
        """Back home by itself (design §6.2): after 15 minutes without a tap the dashboard returns to its home
        screen; 30 minutes while typed input is armed or a wizard (upload, music review) is mid-step."""
        if not config.TELEGRAM_CLEAN_CHAT:
            return False
        from .telegram_layout import HOME_IDLE_BUSY_SECONDS, HOME_IDLE_SECONDS
        from .telegram_ui import NOT_REPLAYABLE
        now = time.time() if now is None else now
        stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()):
            return False
        mid = self._current_panel(int(stored))
        screen = self._panel_screen.get(mid)
        if not screen or screen.partition(":")[0] == "cdash":
            return False
        busy = bool(self._awaiting) or screen.partition(":")[0] in NOT_REPLAYABLE
        if now - float(getattr(self, "_dashboard_touched", now)) < (HOME_IDLE_BUSY_SECONDS if busy else HOME_IDLE_SECONDS):
            return False
        with self._panel_lock:
            self._panel_screen[mid] = "cdash:"
            self._panel_trail[mid] = ["cdash:"]
            self._panel_note.pop(mid, None)
        self.show_dashboard()
        return True

    def _dispatch_in_dashboard(self, cq: dict[str, Any], callback: str, command_handler) -> None:
        """Runs an item's action as a tap on the dashboard, so its screen or result is drawn there (the item
        page stays where it is). A screen an item's button opened (cq["_from_item"]: that item) goes back to the
        item with its ← while the dashboard shows it (rc84 item 2)."""
        from_item = cq.get("_from_item")
        stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()):
            self.show_dashboard()
            stored = self.db.get_setting("telegram_dashboard_id")
        if not (stored and stored.isdigit()):
            # Nothing ran: an item's action is not done (QF-192: a Resend item closed with zero calls)
            self._item_outcome(False, "the dashboard is not available, so nothing was done; open it with /dashboard "
                                      "and tap again")
            self._answer_callback(cq["id"], "The dashboard is not available; open it with /dashboard")
            return
        from .telegram_ui import SCREENS, answered_from, replayable, step
        with self._panel_lock:
            mid = self._current_panel(int(stored))
            self._panel_revisions[mid] = self._panel_revisions.get(mid, 0) + 1
            revision = self._panel_revisions[mid]
            shown = self._panel_screen.get(mid)   # what the dashboard shows now, before this screen
            self._panel_origin[mid] = shown
            self._panel_screen[mid] = callback
            before = list(self._panel_trail.get(mid, []))
            self._panel_trail[mid] = step(before, callback)
            if from_item is not None and replayable(callback):
                trail = self._panel_trail[mid]
                if not trail or trail[-1] != callback:   # stepped back onto it: its path is the one before, then it
                    trail = self._panel_trail[mid] = before + [callback]
                # rc86 A11: ← Notification puts back what the dashboard showed. A job's card is no step of the path
                # (fetchimages is not a screen), so under one the path still ends on an older screen that has nothing
                # to do with the item (the weekly digest went "back" to a topic's pictures): the Dashboard is what ←
                # shows then. Fix round 1, R10: only then. A screen is put back as it was (Jobs too: its tap is a
                # step of the path that is not recorded as the screen shown, so a path that ends past a screen
                # shown ends on Jobs); under an action's answer or a screen that cannot be replayed (a photo set's
                # sheet, a keep on it, a Post now's answer) it is the screen that answer's own ← names
                # (answered_from: Photo sets, the episode, never the question again).
                last = before[-1] if before else None
                key = (shown or "").partition(":")[0]
                if not shown or not last:
                    put_back = "cdash:"
                elif shown == last or replayable(shown):
                    put_back = last
                elif key in JOB_TITLES and key not in SCREENS:
                    put_back = "cdash:"
                else:
                    put_back = answered_from(before, shown) or "cdash:"
                self._panel_note[mid] = {"item": int(from_item), "trail": list(trail), "before": put_back}
            else:
                self._panel_note.pop(mid, None)
        message = {"message_id": mid, "chat": {"id": self.chat_id}}
        update = {"callback_query": {"id": cq["id"], "from": cq.get("from") or {}, "message": message,
                                     "data": callback, "_revision": revision}}
        self._process_update(update, command_handler)

    # ------------------------------------------------------------ live render progress
    def progress_mode(self, run_id, over: int = 0):
        """The card's run-mode line, with the operator's whole note on a regeneration. `over`: the displayed units
        the card is past its page (telegram_pages.PAGE_ABOVE); only then is the note shortened, at a sentence or a
        word end with "…" (rc88: a 160-character cap cut it at 'inhabited' with 2,366 characters to spare)."""
        mode = self.db.get_setting("run_mode:" + run_id)
        regen = self.db.get_setting("regenerating:" + run_id)  # set when the run is a regeneration
        if regen and over > 0:
            from .telegram_pages import _units, shorten_plain
            regen = shorten_plain(regen, max(1, _units(regen) - over))
        note = f"\n🔄 Regeneration · your feedback: <b>{html.escape(regen)}</b>" if regen else ""
        if mode == "dry_run":
            return "🧪 Dry run · publishing/scheduling skipped · configured generation may incur API costs" + note
        if mode == "live":
            return "🔴 Live production · publication requires approval and release checks" + note
        return "⚠️ Run mode not recorded · inspect before publication" + note

    def _with_mode(self, run_id: str, compose: Callable[[str], str]) -> str:
        """The progress card `compose` builds around the mode line: whole, or with the note shortened by what the
        card is past its page, and only then."""
        from .telegram_pages import PAGE_ABOVE, shown_len
        text = compose(self.progress_mode(run_id))
        over = shown_len(text) - PAGE_ABOVE
        return compose(self.progress_mode(run_id, over)) if over > 0 else text

    PROGRESS_TICK_SECONDS = 60

    def start_progress_ticker(self, run_id: str) -> threading.Thread:
        """Redraws the run's progress card every PROGRESS_TICK_SECONDS, so its elapsed time, the running
        step's time and the time left move during a long step (operator, 2026-10-25: it only changed when a
        step did). It stops once the run is no longer being made, or another run's card is the live one. An
        edit does not buzz the phone, so this is silent."""
        def tick():
            while True:
                time.sleep(self.PROGRESS_TICK_SECONDS)
                try:
                    run = self.db.get_run(run_id)
                    if not run or run.get("status") != "producing":
                        return
                    active = self.db.get_active_progress()
                    if active and active.get("run_id") != run_id:
                        return
                    if active and active.get("message_id"):
                        with self._progress_lock:  # never over the receipt the run's end is writing (review, 2026-10-25)
                            if run_id in self._finished_runs:
                                return
                            self.update_progress_card(active["message_id"], int(active.get("step") or 1),
                                                      int(active.get("total_steps") or 5), active.get("topic_title") or "",
                                                      run_id, active.get("details") or "")
                except Exception as e:  # a missed tick is harmless; the next one tries again
                    log.debug("Progress tick for %s failed: %s", run_id, _MASKER.mask(str(e)))
        thread = threading.Thread(target=tick, name=f"progress-tick-{run_id[-10:]}", daemon=True)
        thread.start()
        return thread

    def send_progress_card(self, run_id: str, topic_title: str) -> Optional[int]:
        """Sends an initial progress card for a running pipeline job, returning message_id."""
        if not self.is_configured():
            return None
        self._progress_start_time[run_id] = time.time()
        typical = typical_run_seconds()
        bar, pct, eta = progress_figures(1, 5, 0, typical, 0.0,
                                         step_seconds(self.db, 5, typical, run_format(self.db, run_id)))
        text = (
            f"{hourglass()} <b>Progress</b>\n\n"
            f"<b>{html.escape(topic_title)}</b> · started {show_time(None, '%H:%M %Z')}\n\n"
            f"🔄 <b>Step 1/5:</b> <i>{PROGRESS_STEPS[0]}...</i>\n"
            + "".join(f"◽ <b>Step {n}/5:</b> {m}\n" for n, m in enumerate(PROGRESS_STEPS[1:], start=2)) + "\n"
            + ("" if clean_chat() else f"Progress: <code>[{bar}] {pct}%</code>\n")   # the clean chat: no bar (§6.4)
            + f"⏱ <b>Elapsed:</b> 00:00 · <b>Time left:</b> {eta}"
        )
        text = self._with_mode(run_id, lambda mode: mode + "\n\n" + text)
        buttons = self._progress_buttons(run_id)
        markup = {"inline_keyboard": format_responsive_keyboard(buttons)}
        try:
            from .telegram_state import get as state_get, put as state_put
            reuse = state_get(self.db, "progress-reuse", run_id) if not clean_chat() else None
            mid = None
            if reuse:  # a re-render tapped on a card: that card becomes the progress card
                state_put(self.db, "progress-reuse", run_id, "")
                if self.edit_message_text(int(reuse), text, buttons=buttons):
                    mid = int(reuse)
            if mid is None:
                prog_data = {   # a run's progress is routine: silent (QF-71)
                    "chat_id": self.chat_id,
                    "disable_notification": "true",
                    "text": operator_text(_MASKER.mask(text)),   # as the edit path draws it (r5 review F4)
                    "parse_mode": "HTML",
                    "reply_markup": json.dumps(markup),
                }
                if config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS") and "runs" in config.TELEGRAM_TOPICS:
                    prog_data["message_thread_id"] = config.TELEGRAM_TOPICS["runs"]
                msg = self._api("sendMessage", data=prog_data)
                mid = msg.get("message_id") if isinstance(msg, dict) else None
            if mid:
                from .telegram_state import put
                from .card_ledger import record as record_card
                put(self.db, "message-run", f"{self.chat_id}:{mid}", run_id)
                record_card(run_id, "progress", text, buttons, mid)
                self.__dict__.setdefault("_content", {})[mid] = (text, copy.deepcopy(buttons))
                if clean_chat():   # a layout row: the reaper deletes it if its run ends without its finisher
                    from .process_state import identity
                    from .telegram_layout import put_slot
                    try:   # an earlier outcome line gives way to this panel (L-4), this run's own too (a Re-render)
                        self._replace_outcomes(mid)
                    except Exception as e:  # noqa: BLE001 - a line left over never stops a run
                        log.debug("Earlier outcome lines not replaced: %s", e)
                    put_slot(self.db, f"progress:{run_id}", mid, owner_pid=os.getpid(),
                             owner_identity=identity(os.getpid()))   # the process making the run (design §5.6)
                self._last_progress_edit[mid] = time.monotonic()
                self._last_progress_step[mid] = 1
                if hasattr(self.db, "set_active_progress"):
                    self.db.set_active_progress(
                        run_id=run_id,
                        topic_title=topic_title,
                        step=1,
                        total_steps=5,
                        details="Verifying script & historical fact sheets",
                        message_id=mid,
                        start_time=time.time(),
                    )
                self.start_progress_ticker(run_id)
            return mid
        except Exception as e:
            log.warning("Could not send Telegram progress card: %s", e)
            return None

    def bring_progress_down(self) -> bool:
        """Progress during a run: the live card moves to the bottom of the chat (deleted, then redrawn from
        the recorded progress; the worker keeps updating the new card) instead of a second copy that goes
        stale. False when no verified run is being made."""
        active = self.db.get_active_progress() if hasattr(self.db, "get_active_progress") else None
        if not active or active.get("worker_state") != "running" or not active.get("message_id"):
            return False
        old = int(active["message_id"])
        self.delete_message(old)
        self._missing_messages.add(old)
        self._last_progress_edit.pop(old, None)
        # Redrawn outright: editing the card just deleted only produced "message to edit not found" first.
        self.update_progress_card(old, active.get("step", 1), active.get("total_steps", 5), active.get("topic_title", ""),
                                  active["run_id"], active.get("details", ""), redraw=True)
        new = self._live_progress_card(active["run_id"])
        if clean_chat() and new and new != old:   # the layout row follows the panel (its finisher and the reaper)
            from .telegram_layout import SLOT_PREFIX, put_slot
            card = self.db.get_telegram_card(SLOT_PREFIX + f"progress:{active['run_id']}") or {}
            extra = {k: v for k, v in (card.get("payload") or {}).items() if k != "sent_at"}
            put_slot(self.db, f"progress:{active['run_id']}", new, **extra)
        return True

    def _live_progress_card(self, run_id: str) -> Optional[int]:
        """The progress card now in the chat for this run, from the raw record (get_active_progress drops a
        record whose run has already ended, which is exactly when the card is finished)."""
        try:
            record = json.loads(self.db.get_setting("active_progress") or "{}")
        except (ValueError, TypeError):
            return None
        mid = record.get("message_id") if record.get("run_id") == run_id else None
        return int(mid) if mid else None

    def update_progress_card(self, message_id: int, step: int, total_steps: int, topic_title: str, run_id: str,
                             details: str = "", redraw: bool = False) -> bool:
        """Updates the progress card in-place with smooth bar, active sub-step, and ETA debouncing.
        redraw: the card is known to be gone (Refresh Progress deleted it); post a new one at once."""
        if not self.is_configured() or not message_id:
            return False

        active = self.db.get_active_progress()
        run = self.db.get_run(run_id)
        if run and run.get("status") != "producing":
            return False
        if active and active.get("run_id") != run_id:
            return False
        if active:
            message_id = active.get("message_id") or message_id
            self._progress_start_time[run_id] = active.get("start_time", time.time())

        now = time.monotonic()
        last_edit = self._last_progress_edit.get(message_id, 0.0)
        last_step = self._last_progress_step.get(message_id, 0)
        # Token-bucket rate limiter: ensure ≥1.2s between Telegram edits unless milestone step advances or step completes
        if (now - last_edit < 1.2) and (step == last_step) and (step < total_steps):
            if active and details != active.get("details") and hasattr(self.db, "set_active_progress"):
                # a new sub-step inside the limit is kept for the ticker's next redraw, never dropped (the card
                # otherwise named the sub-step before it for the rest of the step: batch 2026-12-09)
                self.db.set_active_progress(run_id=run_id, topic_title=topic_title, step=step,
                                            total_steps=total_steps, details=details, message_id=message_id)
            return True

        milestones = PROGRESS_STEPS

        lines = [
            f"{hourglass()} <b>Progress</b>\n\n<b>{html.escape(topic_title)}</b> · started "
            f"{show_time(self._progress_start_time.get(run_id), '%H:%M %Z')}",
            "",
        ]
        record = dict(active or {})
        record.setdefault("start_time", self._progress_start_time.get(run_id, time.time()))
        if record.get("step") != step:  # this update starts the step: count it from now
            record["step_started"] = {**(record.get("step_started") or {}), str(step): time.time()}
        bar, pct, eta, elapsed_sec, step_elapsed = progress_estimate(self.db, record, step, total_steps)
        for idx, m in enumerate(milestones, start=1):
            if idx < step:
                lines.append(f"✅ <b>Step {idx}/{total_steps}:</b> {m}")
            elif idx == step:
                detail_str = f" <i>({html.escape(details)})</i>" if details else ""
                lines.append(f"🔄 <b>Step {idx}/{total_steps}:</b> {m}...{detail_str}{step_running_note(step_elapsed)}")
            else:
                lines.append(f"◽ <b>Step {idx}/{total_steps}:</b> {m}")

        if not clean_chat():   # the clean chat drops the bar (design §6.4): the stages say it
            lines.append(f"\nProgress: <code>[{bar}] {pct}%</code>")
        lines.append(f"⏱ <b>Elapsed:</b> {elapsed_sec // 60:02d}:{elapsed_sec % 60:02d} · <b>Time left:</b> {eta}")

        text = self._with_mode(run_id, lambda mode: "\n".join(lines[:1] + [mode] + lines[1:]))
        self._last_progress_edit[message_id] = now
        self._last_progress_step[message_id] = step

        buttons = self._progress_buttons(run_id)

        # Keep DB updated with real-time active progress
        if hasattr(self.db, "set_active_progress"):
            self.db.set_active_progress(
                run_id=run_id,
                topic_title=topic_title,
                step=step,
                total_steps=total_steps,
                details=details,
                message_id=message_id,
            )

        from .card_ledger import record as record_card
        success = False if redraw else self.edit_message_text(message_id, text, buttons=buttons)
        if success:
            record_card(run_id, "progress", text, buttons, message_id)
        if not success and (redraw or message_id in self._missing_messages):
            # Self-healing: if the card was purged/cleared from Telegram, recreate it!
            try:
                heal_data = {   # the progress card drawn again: silent, as it was (QF-71)
                    "chat_id": self.chat_id,
                    "disable_notification": "true",
                    "text": operator_text(_MASKER.mask(text)),   # as the edit path draws it (r5 review F4)
                    "parse_mode": "HTML",
                    "reply_markup": json.dumps({"inline_keyboard": format_responsive_keyboard(buttons)}),
                }
                if config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS") and "runs" in config.TELEGRAM_TOPICS:
                    heal_data["message_thread_id"] = config.TELEGRAM_TOPICS["runs"]
                msg = self._api("sendMessage", data=heal_data)
                new_mid = msg.get("message_id") if isinstance(msg, dict) else None
                if new_mid:
                    record_card(run_id, "progress", text, buttons, new_mid)
                    self._last_progress_edit[new_mid] = now
                    self._last_progress_step[new_mid] = step
                    if hasattr(self.db, "set_active_progress"):
                        self.db.set_active_progress(
                            run_id=run_id,
                            topic_title=topic_title,
                            step=step,
                            total_steps=total_steps,
                            details=details,
                            message_id=new_mid,
                        )
                    return True
            except Exception as e:
                log.warning("Could not recreate progress card: %s", e)
        return success

    def finish_progress_card(self, message_id: int, topic_title: str, run_id: str, success: bool = True, error: str = "") -> bool:
        """Finishes the progress card into a completed receipt, or deletes it if video review was sent. The
        dashboard is redrawn after it, so it never shows the previous outcome (operator, 2026-10-25: it still
        said 53.7 s after the re-render had failed at 54.4 s)."""
        with self._progress_lock:
            self._finished_runs.add(run_id)  # the ticker's next redraw must not overwrite the receipt
        try:
            return self._finish_progress_card(message_id, topic_title, run_id, success, error)
        finally:
            try:
                if self.db.get_setting("telegram_dashboard_id"):  # redraw the panel there is; never post one
                    self.show_dashboard()
            except Exception as e:  # a redraw never breaks a run's ending
                log.debug("Dashboard not redrawn after %s: %s", run_id, e)

    def pause_progress_card(self, message_id: int, title: str, run_id: str, why: str) -> None:
        """Ends the progress card of a run that stopped because it must wait (rc89: a Wikimedia hold), in one line and
        with no item of its own: the run did not fail, and its caller says what waits, once."""
        with self._progress_lock:
            self._finished_runs.add(run_id)
        message_id = self._live_progress_card(run_id) or message_id
        if hasattr(self.db, "clear_active_progress"):
            self.db.clear_active_progress(run_id)
        if not self.is_configured() or not message_id:
            return
        line = f"⏳ {html.escape(title)} waits: {html.escape(why)}"
        if clean_chat():
            self._show_outcome(message_id, run_id, line)
            self.layout.kick()
        else:
            self.edit_message_text(message_id, line, buttons=[[DONE_BUTTON]])
        if self.db.get_setting("telegram_dashboard_id"):
            self.show_dashboard()

    def _finish_progress_card(self, message_id: int, topic_title: str, run_id: str, success: bool = True, error: str = "") -> bool:
        # The live card, not the one the run started with: Refresh Progress moves the card to the bottom (a
        # new message each time), and the run's own id then points at a deleted one. Read before clearing.
        message_id = self._live_progress_card(run_id) or message_id
        step = self._progress_step(run_id)   # the step it stopped at, read before the record is cleared (L-4)
        if hasattr(self.db, "clear_active_progress"):
            self.db.clear_active_progress(run_id)
        if not self.is_configured() or not message_id:
            return False
        if clean_chat():
            return self._end_progress_panel(message_id, run_id, success, error, title=topic_title, step=step)
        if not success:
            run = self.db.get_run(run_id)
            if run and run.get("status") == "cancelled":
                # The label once (it was printed twice: once as the title, once in a code line; 2026-10-24),
                # and the run id in the receipt's form.
                text = (f"⏹ <b>Render cancelled:</b> {html.escape(self.db.run_label(run_id))}\n"
                        f"<i>Run ID:</i> <code>{html.escape(run_id)}</code>\n\n"
                        "Stopped at a stage boundary. Work already made is kept. "
                        + html.escape(topic_disposition(self.db, run_id)))   # its committed topic state (QF-194)
                from .card_ledger import record as record_card
                record_card(run_id, "cancelled", text, [[DONE_BUTTON]], message_id)
                return self.edit_message_text(message_id, text, buttons=[[DONE_BUTTON]])
            # The run's one failure card (the separate "Production failed" alert is not sent as well).
            from .control import short_reason
            # The whole reason, folded (as on the dashboard): 600 characters cut a release finding mid-way.
            # Re-render once the script has passed the fact check (src/resume_points.py), saying what it keeps.
            from .config import OUTPUT_DIR
            from .resume_points import kept_phrase, worth_resuming
            late = bool(run) and worth_resuming(OUTPUT_DIR / run_id, run)
            kept = kept_phrase(OUTPUT_DIR / run_id, run) if late else ""
            # The run id is on the card, as on the review card and receipts: a typed /rerender or /resume
            # needs it, and the operator had nowhere to read it once the review card was gone (2026-10-24).
            from .control import failed_heading
            from . import notifications as notes
            outage = notes.outage_of(self.db, run_id) if run and run.get("status") == "failed" else ""
            if outage:   # L-3: a provider outage is not the topic's problem: it stays queued, Try again
                capped = notes.outage_capped(self.db, run_id)   # M4: or set aside, after 3 in a row
                text = (f"❌ <b>{failed_heading(self.db, run_id)}:</b> {html.escape(self.db.run_label(run_id))}\n"
                        f"<i>Run ID:</i> <code>{html.escape(run_id)}</code>\n\n"
                        f"<blockquote expandable>{html.escape(short_reason(error, 1200))}</blockquote>\n\n"
                        f"{html.escape(notes.outage_body(outage, late, kept, capped))}\n\n"
                        "<i>Reply to this card with a question to ask about this run.</i>")
                buttons = [[notes.try_again_action(self.db, run_id, late)], [DONE_BUTTON]]
                from .card_ledger import record as record_card
                record_card(run_id, "failure", text, buttons, message_id)
                return self.edit_message_text(message_id, text, buttons=buttons)
            text = (f"❌ <b>{failed_heading(self.db, run_id)}:</b> {html.escape(self.db.run_label(run_id))}\n"
                    f"<i>Run ID:</i> <code>{html.escape(run_id)}</code>\n\n"
                    f"<blockquote expandable>{html.escape(short_reason(error, 1200))}</blockquote>\n\n"
                    + (f"Nothing was posted. Re-render continues from where it stopped, keeping {html.escape(kept)} "
                       "(anything whose inputs changed is made again; a voiceover outside the length limits is made again, "
                       "after its script is lengthened or shortened for this voice if it needs it).\n\n" if late else
                       "Nothing was posted. It stopped before its script passed the fact check, so nothing is worth "
                       "keeping. The topic is set aside, not retried on its own: tap Back to the queue to have it "
                       "made again, or restore it later from the queue.\n\n")
                    + "<i>Reply to this card with a question to ask about this run.</i>")
            buttons = [[DONE_BUTTON]]
            if late:  # from a fact-checked script onward it is made again in place
                buttons.insert(0, [{"text": "🔁 Re-render", "callback_data": f"rerender:{self.db.run_key(run_id)}"}])
            elif run and run.get("topic_id"):  # a failed topic is set aside (operator, 2026-10-25: "wasn't requeued")
                back = f"requeue:{photo_topic_ref(run['topic_id'])}"   # its compact token (TG-G4 integration N1)
                buttons.insert(0, [{"text": "↩️ Back to the queue", "callback_data": back}])
            from .card_ledger import record as record_card
            record_card(run_id, "failure", text, buttons, message_id)
            return self.edit_message_text(message_id, text, buttons=buttons)
        else:
            return self.delete_message(message_id)

    def _stop_question(self, run_id: str) -> dict | None:
        """The open Cancel run question for this run: {"at", "message_id"} while it stands (STOP_CONFIRM_SECONDS),
        else None. Kept in the database, not this process, so a redraw from any process shows it (QF-168)."""
        from .telegram_state import get_record
        asked = get_record(self.db, "cancel-ask", run_id)
        if asked and isinstance(asked.get("at"), (int, float)) and time.time() - asked["at"] < STOP_CONFIRM_SECONDS:
            return asked
        return None

    def _progress_buttons(self, run_id: str) -> list:
        """The progress panel's keyboard. The clean chat (UI-01c): Cancel run alone (no Refresh: it redraws
        itself; no 🏠: the dashboard is just above), or, for 5 minutes after it is tapped, its confirmation
        ← Keep making · Cancel run. The earlier chat: Refresh, Cancel run and 🏠."""
        key = self.db.run_key(run_id)
        if not clean_chat():
            return [[{"text": "🔄 Refresh", "callback_data": f"cprog:{key}"},
                     {"text": "⏹ Cancel run", "callback_data": f"runstop:{key}"}], [DONE_BUTTON]]
        if self._stop_question(run_id):
            return [[{"text": "← Keep making", "callback_data": f"pkeep:{key}"},
                     {"text": "Cancel run", "style": "danger", "callback_data": f"pstopok:{key}"}]]
        return [[{"text": "Cancel run", "callback_data": f"pstop:{key}"}]]

    def _progress_tap(self, cq: dict[str, Any]) -> None:
        """Cancel run on the progress panel: the confirmation replaces only its keyboard (design §6.4). The
        confirmation is bound to its run, the message it was asked on and its expiry, and is used once (QF-168):
        after Keep, after 5 minutes, on another run's or another message's keyboard, or a second time, the confirm
        tap cancels nothing and says so."""
        from .telegram_state import drop, put, take
        action, _, ref = cq.get("data", "").partition(":")
        run_id = self.db.resolve_run(ref)
        mid = (cq.get("message") or {}).get("message_id")
        if not run_id:
            self._answer_callback(cq["id"], "This run is no longer listed; nothing was cancelled.")
            return
        if action == "pstop":
            put(self.db, "cancel-ask", run_id, {"at": time.time(), "message_id": mid})
            self._answer_callback(cq["id"], "Cancel this run? It stops at the next step; what was made and paid for "
                                            "is kept, and the topic is set aside until you restore it from Queue.")
        elif action == "pkeep":
            drop(self.db, "cancel-ask", run_id)
            self._answer_callback(cq["id"], "Still making it")
        else:
            asked = take(self.db, "cancel-ask", run_id)
            fresh = (isinstance(asked, dict) and isinstance(asked.get("at"), (int, float))
                     and time.time() - asked["at"] < STOP_CONFIRM_SECONDS)
            # Its own message, or the run's panel when a redraw moved it to a new one (the question survives that).
            here = mid is not None and mid in ((asked or {}).get("message_id"), self._live_progress_card(run_id))
            if not fresh or not here:
                self._answer_callback(cq["id"], "That question has closed; nothing was cancelled. "
                                                "Tap Cancel run to ask again.")
            else:
                accepted = self.db.request_run_cancel(run_id)
                self._answer_callback(cq["id"], "Cancel requested: it stops at the next step." if accepted
                                      else "This run is no longer being made; nothing was cancelled.")
                if accepted and mid:
                    self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": mid,
                                                              "reply_markup": json.dumps({"inline_keyboard": []})})
                    return
        if mid:
            self._api("editMessageReplyMarkup", data={"chat_id": self.chat_id, "message_id": mid, "reply_markup":
                                                      json.dumps({"inline_keyboard": self._progress_buttons(run_id)})})

    def _progress_step(self, run_id: str) -> int | None:
        """The step the run's progress record is at (1-5), or None when no record of it is left."""
        try:
            record = json.loads(self.db.get_setting("active_progress") or "{}")
        except (ValueError, TypeError):
            return None
        step = record.get("step") if isinstance(record, dict) and record.get("run_id") == run_id else None
        return int(step) if isinstance(step, (int, float)) and step >= 1 else None

    def _end_progress_panel(self, message_id: int, run_id: str, success: bool, error: str, title: str = "",
                            step: int | None = None) -> bool:
        """The clean chat (UI-01c): the progress panel lives as long as its run, then its one-line outcome (design
        telegram-two-card-2026-10-29 §2 Runs; L-4, U-15: the panel the operator watched vanished without saying why).
        A success deletes it. A failure becomes the Needs-you item "❌ <heading> · <title>" (Re-render, or Back to the
        queue when nothing is worth keeping, or 🔁 Try again after a provider outage, · Details) and rings once; a
        cancel becomes an info item; and the panel is edited, in place (its order kept), into the one line that says
        where it stopped ("❌ <title> stopped at step 1/5: Gemini unavailable · see Notifications"), kept until the
        next run's panel replaces it. Returns True: the ending was said (so no second failure alert is sent)."""
        from . import notifications as notes
        from .telegram_layout import drop_slot
        if success:
            self.delete_message(message_id)
            drop_slot(self.db, f"progress:{run_id}")
            return True
        run = self.db.get_run(run_id) or {}
        label = self.db.run_label(run_id)
        cancelled = run.get("status") == "cancelled"
        outage = notes.outage_of(self.db, run_id) if run.get("status") == "failed" else ""
        if cancelled:
            notes.post(self.db, notes.INFO, f"cancel:{run_id}", "You cancelled this run", emoji="⏹️", subject=label,
                       run=run_id, body="Work already made is kept. "   # its topic as committed (QF-194)
                            + html.escape(topic_disposition(self.db, run_id)),
                       actions=_disposition_actions(self.db, run_id))   # the screen its words name
        else:
            from .config import OUTPUT_DIR
            from .control import failed_heading, short_reason
            from .resume_points import kept_phrase, worth_resuming
            late = bool(run) and worth_resuming(OUTPUT_DIR / run_id, run)
            kept = kept_phrase(OUTPUT_DIR / run_id, run) if late else ""
            reason = html.escape(short_reason(error, 1000))
            if outage:   # L-3: the cause is the provider, the topic stays queued; Try again, never "set aside"
                capped = notes.outage_capped(self.db, run_id)   # M4: or set aside, after 3 in a row
                body = f"{html.escape(notes.outage_body(outage, late, kept, capped))}\n{reason}"
                actions = [notes.try_again_action(self.db, run_id, late)]
            elif late:
                body = f"{reason}\nNothing was posted. Re-render goes on from there, keeping {html.escape(kept)}."
                actions = [{"text": "Re-render", "callback_data": f"rerender:{self.db.run_key(run_id)}"}]
            else:
                body = f"{reason}\nNothing was posted, and nothing is worth keeping. The topic is set aside."
                back = "requeue:" + photo_topic_ref(run["topic_id"]) if run.get("topic_id") else ""
                actions = [{"text": "Back to the queue", "callback_data": back}] if back else []
            actions.append({"text": "Details", "callback_data": f"chist:{self.db.run_key(run_id)}"})
            notes.post(self.db, notes.NEEDS, f"fail:{run_id}", failed_heading(self.db, run_id), body, emoji="❌",
                       subject=label, actions=actions, run=run_id, replace=True)
        self._show_outcome(message_id, run_id, outcome_line(
            title or label, step, cancelled=cancelled, cause=_outcome_cause(outage, error)))
        self.layout.kick()
        return True

    def _show_outcome(self, message_id: int, run_id: str, line: str) -> None:
        """The progress panel edited into its outcome line, in place, no keyboard (L-4). Its layout row stays, marked
        with the line: the reaper leaves it, a re-post copies the line, and the next run's panel replaces it. A panel
        that cannot be edited (gone) is deleted and its row dropped, as before; its item still says the ending.
        A re-post (another process) may move the panel to a new copy meanwhile (RC-LLMFAIL S3): the line is written
        onto the row without touching which message it points to, and the copy the row points to then is edited
        too; a copy the re-post sent from the live panel before the line was written is turned by the re-post itself
        (layout_repost._swap)."""
        from .telegram_layout import SLOT_PREFIX, drop_slot
        name = f"progress:{run_id}"
        edited = bool(self.edit_message_text(message_id, line, buttons=[]))
        with self.db._conn() as conn:   # one statement: a re-post's swap of the row's message is never undone
            conn.execute("UPDATE telegram_cards SET payload = json_set(COALESCE(payload, '{}'), '$.outcome', ?) "
                         "WHERE card_id = ?", (line, SLOT_PREFIX + name))
        card = self.db.get_telegram_card(SLOT_PREFIX + name) or {}
        current = int(card["message_id"]) if card.get("message_id") else None
        if current and current != int(message_id):   # the re-post's copy is the panel now: it shows the line too
            edited = bool(self.edit_message_text(current, line, buttons=[]))
            message_id = current
        if edited and card:
            return
        self.delete_message(message_id)
        drop_slot(self.db, name)

    def _replace_outcomes(self, panel: int) -> None:
        """The next panel (message `panel`, already in the chat) replaces every outcome line (L-4): their messages are
        deleted and their rows dropped, before the new panel's row is written. A Re-render or Regenerate keeps its
        run id, so its own earlier "stopped at step" line goes too (its row would otherwise be overwritten by the new
        panel's and the line left in the chat for good: batch 2026-12-09)."""
        from .telegram_layout import SLOT_PREFIX, drop_slot
        for card in self.db.list_telegram_cards(topic_id=0, card_kind="layout"):
            name = str(card.get("card_id", "")).removeprefix(SLOT_PREFIX)
            if (name.startswith("progress:") and (card.get("payload") or {}).get("outcome")
                    and int(card.get("message_id") or 0) != int(panel)):
                self.delete_message(int(card["message_id"]))
                drop_slot(self.db, name)

    def reap_progress_panels(self, now: float | None = None) -> int:
        """The reaper (design §5.6, §7.4; the renderer runs it every 60 s). A progress panel goes when its run is
        no longer being made and its finisher did not remove it (after REAP_GRACE_SECONDS, so the finisher always
        has its turn), or when the process making the run has died (its recorded pid is gone or is another
        process now): that run is marked interrupted, its topic goes back in the queue, and it becomes the
        Needs-you item "⚠️ Run interrupted" under its failure key, so a worker-crash notice or the start-up
        clearing for the same run are the same item. A cancelled run is the info item "⏹️ Render cancelled"."""
        from . import notifications as notes
        from .telegram_layout import SLOT_PREFIX, drop_slot
        now = time.time() if now is None else now
        reaped = 0
        for card in self.db.list_telegram_cards(topic_id=0, card_kind="layout"):
            name = str(card.get("card_id", "")).removeprefix(SLOT_PREFIX)
            if not name.startswith("progress:"):
                continue
            run_id = name.partition(":")[2]
            if (card.get("payload") or {}).get("outcome"):
                continue   # an ended run's outcome line (L-4): it stays until the next run's panel replaces it
            run = self.db.get_run(run_id) or {}
            status = run.get("status")
            if status == "producing":
                if not self._run_owner_dead(card.get("payload") or {}, run_id):
                    continue
                self._mark_interrupted(run)
                status = "interrupted"
            elif run and now - _age_anchor(run) < REAP_GRACE_SECONDS:
                continue   # just ended: its own process is still finishing it
            self.delete_message(int(card["message_id"]))
            drop_slot(self.db, name)
            reaped += 1
            label = self.db.run_label(run_id) if run else run_id
            if status == "cancelled":
                if not notes.has_key(self.db, f"cancel:{run_id}"):
                    notes.post(self.db, notes.INFO, f"cancel:{run_id}", "You cancelled this run", emoji="⏹️",
                               subject=label, run=run_id, body="What was made and paid for is kept.")
            elif (status in ("failed", "timed_out", "interrupted") or not run) and not notes.has_open(self.db, f"fail:{run_id}"):
                # QF-194: only what the record supports; a run no longer recorded makes no posting claim
                said = (" ".join(x for x in (nothing_posted(self.db, run_id), topic_disposition(self.db, run_id)) if x)
                        if run else "Its run is no longer recorded: check Posting before acting on it.")
                notes.post(self.db, notes.NEEDS, f"fail:{run_id}", "Run interrupted", emoji="⚠️", subject=label,
                           run=run_id, body="It was cut off before it was finished. " + html.escape(said),
                           actions=notes.failure_actions(self.db, run_id))
        return reaped   # the renderer's tick draws the panel right after (no kick: it runs under Layout._lock)

    def _run_owner_dead(self, payload: dict[str, Any], run_id: str) -> bool:
        """Whether the process recorded as making run_id has ended: its pid is gone, or is now another process
        (a different creation identity). A process that cannot be checked ("unknown") is never declared dead on a
        guess, as main.reconcile_interrupted_runs decides."""
        from .process_state import identity
        pid, owner = payload.get("owner_pid"), payload.get("owner_identity")
        if not pid:
            try:
                record = json.loads(self.db.get_setting("run_owner:" + run_id) or "{}")
            except ValueError:
                record = {}
            pid, owner = record.get("pid"), record.get("identity")
        if not pid:
            return False
        observed = identity(int(pid))
        if observed is None:
            return True
        return observed != "unknown" and bool(owner) and owner != "unknown" and observed != owner

    def _mark_interrupted(self, run: dict[str, Any]) -> None:
        """The run whose process died: failed as interrupted, its progress record cleared, its topic back in the
        queue (the start-up reconcile's own steps, main.reconcile_interrupted_runs)."""
        from .worker_deadline import forget
        run_id = run["run_id"]
        self.db.update_run(run_id, "failed", error=INTERRUPTED_ERROR)
        if hasattr(self.db, "clear_active_progress"):
            self.db.clear_active_progress(run_id)
        if run.get("topic_id") and hasattr(self.db, "record_topic_status"):
            self.db.record_topic_status(run["topic_id"], "queued", run_id=run_id)
        forget(self.db, run_id)
        log.warning("Run %s was interrupted (its process ended); marked failed, topic back in the queue.", run_id)

    def delete_message(self, message_id: int) -> bool:
        """Deletes a message from Telegram. Returns True if deleted, False otherwise."""
        if not self.is_configured() or not message_id:
            return False
        try:
            self._api("deleteMessage", data={"chat_id": self.chat_id, "message_id": message_id})
            return True
        except Exception as e:
            log.debug("Could not delete Telegram message %s: %s", message_id, e)
            return False

    def send_chat_action(self, action: str = "typing") -> bool:
        """Sends a chat action (e.g. 'typing') to provide instant responsiveness feedback."""
        if not self.is_configured():
            return False
        try:
            self._api("sendChatAction", data={"chat_id": self.chat_id, "action": action})
            return True
        except Exception:
            return False

    def delete_messages(self, message_ids: List[int]) -> int:
        """
        Deletes multiple messages in atomic batches of up to 100 using Telegram's
        bulk deleteMessages API. Fast, instant, and eliminates slow one-by-one UI animations.
        """
        if not self.is_configured() or not message_ids:
            return 0
        valid_ids = [m for m in message_ids if isinstance(m, int) and m > 0]
        if not valid_ids:
            return 0

        chunks = [valid_ids[i:i + 100] for i in range(0, len(valid_ids), 100)]

        def _delete_chunk(chunk: List[int]) -> int:
            try:
                self._api("deleteMessages", data={
                    "chat_id": self.chat_id,
                    "message_ids": json.dumps(chunk),
                })
                return len(chunk)
            except Exception as e:
                log.debug("Bulk deleteMessages failed for chunk: %s. Falling back to individual delete.", e)
                cnt = 0
                consecutive_fails = 0
                for mid in chunk:
                    try:
                        if self.delete_message(mid):
                            cnt += 1
                            consecutive_fails = 0
                        else:
                            consecutive_fails += 1
                    except Exception:
                        consecutive_fails += 1
                    if consecutive_fails >= 5:
                        break
                return cnt

        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(5, max(1, len(chunks)))) as pool:
            results = list(pool.map(_delete_chunk, chunks))

        return sum(results)

    MEDIA_MESSAGES_KEY = "telegram_media_messages"  # message ids known to be photo/audio/video (no text to edit)
    MEDIA_MESSAGES_KEPT = 300

    def _media_ids(self) -> List[int]:
        try:
            value = json.loads(self.db.get_setting(self.MEDIA_MESSAGES_KEY) or "[]") if hasattr(self.db, "get_setting") else []
        except (TypeError, ValueError):
            return []
        return [m for m in value if type(m) is int] if isinstance(value, list) else []

    def _record_kind(self, message_id: Optional[int], media: bool) -> None:
        """Records whether a tracked message is media (photo/audio/video with a caption) or text, in memory and in
        the database: a new process (a restart, the run's worker) knew nothing of it and sent editMessageText to a
        photo panel ("there is no text in the message to edit": dev 2026-10-28, production 2026-10-29)."""
        if not message_id:
            return
        cache = getattr(self, "_panel_media", None)
        if cache is None:
            cache = self._panel_media = {}
        cache[message_id] = bool(media)
        if not hasattr(self.db, "set_setting"):
            return
        try:
            ids = self._media_ids()
            if media and message_id not in ids:
                ids = (ids + [message_id])[-self.MEDIA_MESSAGES_KEPT:]
            elif not media and message_id in ids:
                ids = [m for m in ids if m != message_id]
            else:
                return  # unchanged: no write
            self.db.set_setting(self.MEDIA_MESSAGES_KEY, json.dumps(ids))
        except Exception as e:  # bookkeeping never breaks a screen
            log.debug("Could not record the kind of message %s: %s", message_id, e)

    def _is_media(self, message_id: Optional[int], default: bool = False) -> bool:
        """Whether a message is media: this process's record first, then the one kept in the database."""
        cache = getattr(self, "_panel_media", None) or {}
        if message_id in cache:
            return cache[message_id]
        return True if message_id and message_id in self._media_ids() else default

    def _edit_caption_instead(self, message_id: int, text: str, buttons: Optional[list]) -> bool:
        """A text edit meant for a media message: its caption takes the text when it fits Telegram's 1,024
        characters (as Telegram counts them: after the tags are parsed); otherwise False, and the caller sends a
        fresh card, as after any failed edit."""
        from .telegram_pages import shown_len
        if shown_len(_MASKER.mask(text)) > 1024:
            log.info("Message %s is media and the new text is longer than a caption; a fresh card replaces it.", message_id)
            return False
        return self.edit_message_caption(message_id, text, buttons)

    def edit_message_text(self, message_id: int, text: str, buttons: Optional[list] = None) -> bool:
        """Edits an existing Telegram message in-place (HTML) and updates or removes buttons.
        True means shown, or queued: while Telegram's flood control has the bot wait (a 429 on an edit holds the
        chat's edits for the time it gave), or while a held edit of this message is being sent, the content is kept
        and sent once the wait is over; a later edit of the same message replaces it (the latest wins). A queued
        edit that then fails is logged, and one whose message is gone marks it missing (_missing_messages), so the
        next edit of it returns False and its caller posts a fresh one."""
        if not self.is_configured() or not message_id:
            return False
        content = (text, copy.deepcopy(buttons))  # a caller may change its list after a queued edit returns
        self._mark_counting(message_id, text)
        with self._edit_lock:  # the order edits were asked for: the latest content wins a hold
            self._edit_seq += 1
            seq = self._edit_seq
            # a re-post sends this copy (UI-01f); kept with its order, so the copy is the latest asked for (QF-206)
            self.__dict__.setdefault("_content", {})[message_id] = content
        if message_id in self._missing_messages:
            # Known to be gone (deleted by a clear, a redraw or an install): no request, no log line; the
            # caller posts a fresh one as it would after a failed edit (six attempts on one cleared panel in
            # the three seconds after a restart, 2026-10-24).
            return False
        if self._is_media(message_id):
            # A photo/audio/video message has a caption, not text: its caption is edited instead (a panel never
            # gets here: show_navigation_panel replaces a media panel with a text message).
            return self._edit_caption_instead(message_id, text, buttons)
        if self._edit_is_held(message_id, seq, content):
            return True  # sent when the wait is over, unless a later edit replaces it first
        # False when Telegram answers that the message is media: it is recorded so, the caller replaces it now
        # (a panel) or sends a fresh card, and a later edit of it goes to its caption.
        return self._deliver_edit(message_id, seq, content)

    def _message_lock(self, message_id: int):
        """The lock that serializes the edits of one message (QF-206)."""
        with self._edit_lock:
            return self.__dict__.setdefault("_edit_message_locks", {}).setdefault(message_id, threading.RLock())

    def _deliver_edit(self, message_id: int, seq: int, content: tuple, hold_on_limit: bool = True) -> bool:
        """One editMessageText request for `content`, one at a time per message (QF-206): two edits asked for at
        once were both sent and Telegram applied the older last ("Older" shown after "Newer"); now an edit waits
        for the one in flight, and one older than the edit shown by then is not sent. A 429 holds the edits
        (hold_on_limit) and counts as queued; on shutdown (drain) it is only logged."""
        with self._message_lock(message_id):
            return self._deliver_edit_now(message_id, seq, content, hold_on_limit)

    def _deliver_edit_now(self, message_id: int, seq: int, content: tuple, hold_on_limit: bool) -> bool:
        with self._edit_lock:
            if seq < self._edit_delivered.get(message_id, -1):
                return True  # a newer content is already shown: this older one is not sent after it
        text, buttons = content
        from .telegram_pages import panel as paginate
        text, buttons = paginate(self.db, operator_text(_MASKER.mask(text)), buttons)
        markup = {"inline_keyboard": format_responsive_keyboard(buttons) if buttons else []}
        data = {
            "chat_id": self.chat_id,
            "message_id": message_id,
            "text": safe_html_truncate(text, max_chars=4000),
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
            "reply_markup": json.dumps(markup),
        }

        def shown() -> bool:
            with self._edit_lock:
                self._edit_delivered[message_id] = max(seq, self._edit_delivered.get(message_id, -1))
            return True

        def limited(e: TelegramRateLimited) -> bool:
            if hold_on_limit and not self._edit_closed:
                self._hold_edits(message_id, e.retry_after, seq, content)
                return True
            log.warning("Could not edit message text %s before shutting down: %s", message_id, e)
            return False
        try:
            self._api("editMessageText", data=data)
            return shown()
        except TelegramRateLimited as e:
            return limited(e)
        except Exception as e:
            err_msg = str(e).lower()
            if "message to edit not found" in err_msg:
                # Expected after a card or panel was cleared: every caller then posts a fresh one. Noted,
                # not a warning (28 of them on production in three days, all handled).
                self._missing_messages.add(message_id)
                log.info("Message %s is no longer in the chat; a fresh one replaces it.", message_id)
                return False
            if "message is not modified" in err_msg:
                return shown()
            if "there is no text in the message to edit" in err_msg:
                # A media message (photo/audio/video with a caption): recorded as such, so the caller edits its
                # caption or replaces it (edit_message_text, show_navigation_panel), and no later edit asks again.
                self._record_kind(message_id, media=True)
                log.info("Message %s is media, not text; its caption is edited or it is replaced.", message_id)
                return False
            if "can't parse entities" in err_msg:
                log.warning("Telegram parse error in edit_message_text (%s); falling back to plain text", e)
                try:
                    fallback_data = dict(data)
                    fallback_data.pop("parse_mode", None)
                    fallback_data["text"] = re.sub(r"<[^>]+>", "", text)[:4000]
                    self._api("editMessageText", data=fallback_data)
                    return shown()
                except TelegramRateLimited as e2:
                    return limited(e2)
                except Exception as e2:
                    log.warning("Fallback plain text edit also failed: %s", e2)
            log.warning("Could not edit message text %s: %s", message_id, e)
            return False

    def _keep_latest_edit(self, message_id: int, seq: int, content: tuple) -> None:
        """Keeps `content` as the message's edit to send when its hold ends, unless a later one is kept already
        (called under _edit_lock)."""
        if seq >= self._edit_pending.get(message_id, (-1, None))[0] and seq >= self._edit_delivered.get(message_id, -1):
            self._edit_pending[message_id] = (seq, content)

    def _held_edit_timer(self, message_id: int, until: float):
        """A new timer to send the message's held edit at `until`, or None when one is set or a send of it is in
        flight (which sends what is queued after it). Called under _edit_lock; the caller starts it outside."""
        if message_id in self._edit_timers or message_id in self._edit_sending or self._edit_closed:
            return None
        timer = self._edit_timer(max(0.0, until - time.monotonic()), self._send_held_edit, args=(message_id,))
        timer.daemon = True
        self._edit_timers[message_id] = timer
        return timer

    def _edit_is_held(self, message_id: int, seq: int, content: tuple) -> bool:
        """Whether this edit must wait: Telegram asked the bot to wait before editing in this chat (its flood control
        is usually per chat), or a held edit of this message is being sent. If so the content is kept to be sent
        then (the latest asked for wins), and no request is made now."""
        with self._edit_lock:
            until = max(self._edit_held_until.get(message_id, 0.0), self._edit_chat_held_until)
            if self._edit_closed or (time.monotonic() >= until and message_id not in self._edit_sending):
                return False
            self._keep_latest_edit(message_id, seq, content)
            timer = self._held_edit_timer(message_id, until)
        if timer is not None:
            timer.start()
        return True

    def _hold_edits(self, message_id: int, seconds: float, seq: int, content: tuple) -> None:
        """Telegram's flood control refused an edit: the chat's edits are held for the time it gave (they are not
        tried again meanwhile, which only lengthens the wait), and each message's latest content is sent once then."""
        with self._edit_lock:
            until = time.monotonic() + max(0.0, seconds) + 0.5
            until = self._edit_held_until[message_id] = max(until, self._edit_held_until.get(message_id, 0.0))
            self._edit_chat_held_until = max(until, self._edit_chat_held_until)
            self._keep_latest_edit(message_id, seq, content)
            timer = self._held_edit_timer(message_id, until)
        if timer is not None:
            timer.start()
            # A long wait freezes the progress and review cards: said as a warning, not a note.
            log.log(logging.WARNING if seconds > 60 else logging.INFO,
                    "Telegram asked the bot to wait %.0f s before editing message %s; its latest content is sent "
                    "then.", seconds, message_id)

    _HOLD_SLACK = 0.05  # a timer may wake a hair before its time; that is the time

    def _take_held_edit(self, message_id: int):
        """Under _edit_lock: the message's queued edit to send now (it is then marked as being sent), or None. While
        the message's or the chat's hold is still on (a longer hold came after this timer was set, or the send was
        refused again) nothing is sent, and a timer for the end of the hold is returned for the caller to start."""
        self._edit_sending.discard(message_id)
        until = max(self._edit_held_until.get(message_id, 0.0), self._edit_chat_held_until)
        if time.monotonic() < until - self._HOLD_SLACK:
            timer = self._held_edit_timer(message_id, until) if message_id in self._edit_pending else None
            return None, timer
        self._edit_held_until.pop(message_id, None)
        pending = self._edit_pending.pop(message_id, None)
        if pending is not None:
            self._edit_sending.add(message_id)
        return pending, None

    def _send_held_edit(self, message_id: int) -> None:
        """The hold is over: the latest content asked for meanwhile is sent, once. Edits made while it is in flight
        are queued and sent after it, so an older content never lands last; a send refused again waits out its new
        hold on a timer (never a loop of requests)."""
        with self._edit_lock:
            self._edit_timers.pop(message_id, None)
            if message_id in self._edit_sending:
                return
            pending, timer = self._take_held_edit(message_id)
        try:
            while pending is not None:
                try:
                    self._deliver_edit(message_id, *pending)
                except Exception as e:  # the timer thread never raises; the next edit tries again
                    log.warning("Could not send the held edit of message %s: %s", message_id, _MASKER.mask(str(e)))
                with self._edit_lock:  # the sending mark is cleared in the same step: nothing is left queued unsent
                    pending, timer = self._take_held_edit(message_id)
        except BaseException:
            with self._edit_lock:
                self._edit_sending.discard(message_id)
            raise
        if timer is not None:
            timer.start()

    def _wait_for_held_sends(self, seconds: float = 5.0) -> None:
        """Waits (at most `seconds`) for held edits already on their way, so a drain sends what queued behind them."""
        deadline = time.monotonic() + seconds
        while True:
            with self._edit_lock:
                if not self._edit_sending:
                    return
            if time.monotonic() >= deadline:
                break
            threading.Event().wait(0.02)
        log.warning("A held Telegram edit was still being sent after %.0f s; draining without it.", seconds)

    FLUSH_WAIT_SECONDS = 5.0  # a drain waits out a chat hold this short before its final sends

    def _flush_held_edits(self, final: bool = False, wait_limit: float = FLUSH_WAIT_SECONDS) -> None:
        """Shutdown: the timers are cancelled and every held edit is sent now, once (a final card is not lost, and
        no timer reaches the network after the bot is done). `final`: no more edits are held or timed after it.
        A chat hold with at most FLUSH_WAIT_SECONDS left is waited out first; a longer one is not (said in the log),
        and its edits are tried anyway."""
        with self._edit_lock:
            if final:
                self._edit_closed = True
            left = self._edit_chat_held_until - time.monotonic() if self._edit_pending else 0.0
        if 0 < left <= min(self.FLUSH_WAIT_SECONDS, wait_limit):
            threading.Event().wait(left)
        elif left > 0:
            log.warning("Telegram holds edits for %.0f s more; sending the held edits before stopping anyway.", left)
        with self._edit_lock:
            timers = list(self._edit_timers.values())
            self._edit_timers.clear()
            pending = dict(self._edit_pending)
            self._edit_pending.clear()
            self._edit_held_until.clear()
            self._edit_chat_held_until = 0.0
        for timer in timers:
            timer.cancel()
        for message_id, (seq, content) in pending.items():
            try:
                self._deliver_edit(message_id, seq, content, hold_on_limit=False)
            except Exception as e:
                log.warning("Could not send the held edit of message %s: %s", message_id, _MASKER.mask(str(e)))

    NUDGE_SECONDS = 60

    def nudge(self, text: str) -> bool:
        """A short message that buzzes the phone and leaves after NUDGE_SECONDS (operator, 2026-10-25: a nudge
        when the dashboard updates, not a new message that stays). Telegram does not notify an edit, so the
        nudge is the only way to buzz; the panel carries the substance. A cleanup sweep removes it if the
        timer could not (it is recorded as a transient notice, expiring in two minutes)."""
        if not self.is_configured():
            return False
        try:
            nudge_data = {"chat_id": self.chat_id, "text": operator_text(_MASKER.mask(text)), "parse_mode": "HTML"}
            if config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS") and "needs" in config.TELEGRAM_TOPICS:
                nudge_data["message_thread_id"] = config.TELEGRAM_TOPICS["needs"]
            res = self._api("sendMessage", data=nudge_data)
        except Exception as e:
            log.warning("Nudge not sent: %s", _MASKER.mask(str(e)))
            return False
        msg_id = res.get("message_id") if isinstance(res, dict) else None
        if not msg_id:
            return False
        if hasattr(self.db, "record_alert"):
            self.db.record_alert(text, message_id=msg_id, kind="transient",
                                 expires_at=(datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat())
        timers = self.__dict__.setdefault("_nudge_timers", set())

        def leave() -> None:
            with self._panel_lock:
                if timer not in timers:   # cancelled by drain (shutdown): nothing is sent after it
                    return
            try:
                self.delete_message(msg_id)
            finally:   # kept until its deletion is over: a drain meanwhile waits for it
                with self._panel_lock:
                    timers.discard(timer)
        timer = threading.Timer(self.NUDGE_SECONDS, leave)
        timer.daemon = True
        with self._panel_lock:
            timers.add(timer)
        timer.start()
        return True

    def _cancel_timers(self, wait: float = 5.0) -> None:
        """drain(): the nudges' deletion timers and the layout's timers are cancelled, so no timer of this bot reaches
        Telegram after it (TG-G10 round 3: a nudge's 60 s timer and the layout's debounced draw fired after a test,
        and after a shutdown). A nudge left in the chat is a transient notice: the cleanup sweep removes it. A timer
        whose callback had already begun is waited for, `wait` seconds in all (first release: a debounced draw in
        flight at the drain sent its edit after it); one still running then is said in the log."""
        from .telegram_layout import stop_timers
        deadline = time.monotonic() + max(0.0, wait)
        with self._panel_lock:
            timers = list(self.__dict__.get("_nudge_timers") or ())
            self.__dict__.get("_nudge_timers", set()).clear()
        running = stop_timers(timers, wait)
        layout = self.__dict__.get("_layout")
        if layout is not None:
            running += layout.cancel_timers(deadline - time.monotonic())
        if running:
            log.warning("Telegram drain stopped with %d timer(s) still at work.", len(running))

    def _is_dashboard(self, message_id) -> bool:
        stored = self.db.get_setting("telegram_dashboard_id") if hasattr(self.db, "get_setting") else None
        return bool(stored and stored.isdigit()) and self._current_panel(int(stored)) == self._current_panel(message_id)

    def _settle_rejected_card(self, run_key: str, card_id: int, now: bool = False) -> None:
        """A rejected run's review leaves the chat (operator, 2026-10-25: decided cards stayed): its video and
        frames at once, the reason card when details are added (now) or after REASON_CARD_MINUTES. The run,
        its decision and reason stay in History. A regenerated run's card is replaced by the new review."""
        try:
            run_id = self.db.resolve_run(run_key)
            if (self.db.get_approval(run_id) or {}).get("decision") != "rejected":
                return
            from .telegram_state import get, put
            album = [m for m in (get(self.db, "review-messages", run_id) or []) if isinstance(m, int) and m != card_id]
            if album:
                self.delete_messages(album)
            put(self.db, "review-messages", run_id, [card_id])
            if now:
                self.delete_message(card_id)
            elif hasattr(self.db, "record_alert"):
                self.db.record_alert("reason card", message_id=card_id, kind="transient", expires_at=(
                    datetime.now(timezone.utc) + timedelta(minutes=REASON_CARD_MINUTES)).isoformat())
        except Exception as e:  # tidying must never break the reply
            log.debug("Rejected review not tidied: %s", e)

    def run_card_message(self, run_id: str) -> Optional[int]:
        """The message of the run's latest failure card, from its card ledger, or None."""
        from .card_ledger import cards
        from .config import OUTPUT_DIR
        for card in reversed(cards(OUTPUT_DIR / run_id)):
            if card.get("kind") == "failure" and card.get("message_id"):
                return int(card["message_id"])
        return None

    def cleanup_transient_messages(self) -> int:
        """Deletes expired transient alerts from the Telegram chat and updates the DB."""
        if not hasattr(self.db, "get_expired_alerts"):
            return 0
        expired = self.db.get_expired_alerts()
        deleted_count = 0
        for alert in expired:
            msg_id = alert.get("message_id")
            if msg_id:
                if self.delete_message(msg_id):
                    deleted_count += 1
            self.db.mark_alert_purged(alert["id"])
        if deleted_count:
            log.info("Cleaned up %d transient alert(s) from Telegram chat.", deleted_count)
        return deleted_count

    def dismiss_approval_buttons(self, run_id: str) -> bool:
        """Strips inline action buttons from a run's review card in Telegram."""
        if not self.is_configured():
            return False
        if clean_chat():
            return self.review.refresh()   # the review leaves the pager; the panel goes with the last one (UI-01e)
        appr = self.db.get_approval(run_id) if hasattr(self.db, "get_approval") else None
        if not appr or not appr.get("telegram_message_id"):
            return False
        try:
            self._api("editMessageReplyMarkup", data={
                "chat_id": self.chat_id, "message_id": appr["telegram_message_id"],
                "reply_markup": json.dumps({"inline_keyboard": []}),
            })
            return True
        except Exception as e:
            log.debug("Could not dismiss approval buttons for %s: %s", run_id, e)
            return False

    def timeout_notice(self, run_id: str) -> None:
        """Says a review closed without a decision, with Resend: from the wait, and from the stale sweep (which
        closed reviews silently: their buttons just went, 2026-10-25)."""
        if clean_chat():
            # The run's own Needs-you item (UI-01e, design §6.5, mock-up 3), said through notifications.say under the
            # run's failure key fail:<run> (UI-01a's §10.2 rule: one item per run, replacing an earlier one), with
            # Resend for review · Details; it resolves itself once resent (notice_conditions.sync).
            from . import notifications as notes
            key = self.db.run_key(run_id)
            notes.say(self.notify, f"⏰ <b>Review timed out</b> · {html.escape(self.db.run_label(run_id))}\n\n"
                      "No decision came within the review window, so nothing was posted. The render is kept: "
                      "Resend for review brings its card back, with its decision buttons.",
                      group="needs", key=f"fail:{run_id}", run=run_id, replace=True,
                      subject=self.db.run_label(run_id),
                      actions=[{"text": "Resend for review", "callback_data": f"resend:{key}"},
                               {"text": "Details", "callback_data": f"chist:{key}"}])
            return
        notice = self.notify(f"⌛ No decision on {html.escape(self.db.run_label(run_id))}; nothing was posted. "
                             "The render is kept: Resend for review brings its card back, with its decision buttons.",
                             buttons=[{"text": "📨 Resend for review", "callback_data": f"resend:{self.db.run_key(run_id)}"}],
                             group="needs")
        if type(notice) is int:  # removed when the review is sent again, from wherever
            from .telegram_state import put
            put(self.db, "timeout-notice", run_id, notice)

    def _went_stale(self, run_id: str, revision: int | None = None) -> bool:
        """The review's window passed undecided: marked stale, still pending (QF-70: db.mark_review_stale), only the
        delivery `revision` that was seen expiring (QF-191); a database without stale reviews records "timeout" as
        before. True when this call marked it."""
        mark = getattr(self.db, "mark_review_stale", None)
        if callable(mark):
            return bool(mark(run_id, revision) if revision is not None else mark(run_id))
        return self.db.update_approval_decision(run_id, "timeout", decided_by="system")

    def cleanup_stale_approvals(self, max_age_hours: int = 26) -> int:  # past the longest review window (24 h)
        """Sweeps any pending approvals older than max_age_hours: each is marked stale (still pending, QF-70), its
        buttons are stripped and the timeout notice offers Resend."""
        if not hasattr(self.db, "list_pending_approvals"):
            return 0
        cleaned = 0
        try:
            pending = self.db.list_pending_approvals()
            now = datetime.now(timezone.utc)
            for item in pending:
                created_str = item.get("created_at")
                if not created_str:
                    continue
                created = datetime.fromisoformat(created_str)
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                age_hours = (now - created).total_seconds() / 3600.0
                if age_hours >= max_age_hours:
                    r_id = item["run_id"]
                    if self._went_stale(r_id, item.get("revision")):
                        self.dismiss_approval_buttons(r_id)
                        cleaned += 1
                        try:  # one notice failing must not stop the sweep of the others
                            self.timeout_notice(r_id)
                        except Exception as exc:
                            log.warning("Could not post the timeout notice for %s: %s", r_id, _MASKER.mask(str(exc)))
            if cleaned:
                log.info("Cleaned up %d stale/timed-out approval(s) from Telegram.", cleaned)
        except Exception as e:
            log.debug("Error in cleanup_stale_approvals: %s", e)
        return cleaned

    def reap_decided_reviews(self, max_hours: float = 6.0) -> int:
        """Reaps decided review cards from topic Reviews (4908) after max_hours.
        Ensures the review messages are deleted from the chat while the full record
        and artifacts remain preserved in SQLite and local disk. Also sweeps expired cards."""
        if not hasattr(self.db, "list_telegram_cards"):
            return 0
        now = time.time()
        if hasattr(self.db, "sweep_expired_telegram_cards"):
            try:
                self.db.sweep_expired_telegram_cards()   # its own age rule (it was given the time as max_age_hours)
            except Exception as e:
                log.debug("sweep_expired_telegram_cards failed: %s", e)

        cutoff = now - (max_hours * 3600.0)
        reaped = 0
        self._recover_pair_journals(now)
        try:
            cards = self.db.list_telegram_cards(topic_id=config.TELEGRAM_TOPICS.get("reviews"), card_kind="review_pair")
        except Exception as e:  # noqa: BLE001 - nothing to sweep this round
            log.warning("reap_decided_reviews could not list the review cards: %s", e)
            cards = []
        for card in cards:
            try:
                reaped += self._reap_card(card, cutoff)
            except Exception as e:  # noqa: BLE001 - one damaged card never stops the others' sweep
                log.warning("reap_decided_reviews skipped card %s: %s", card.get("card_id"), e)
        if reaped:
            log.info("Reaped %d decided review card(s) older than %.1f hours.", reaped, max_hours)
        return reaped

    def _recover_pair_journals(self, now: float, only: set | None = None) -> None:
        """A V2 pair whose sender stopped after Telegram acknowledged it but before it was recorded: its messages
        are withdrawn and the review is alerted with Resend (a startup with resend=False would otherwise leave
        visible, undecidable messages and no alert)."""
        from .telegram_state import get_record
        try:
            with self.db._conn() as conn:
                keys = [r[0] for r in conn.execute("SELECT key FROM telegram_transport WHERE namespace=?",
                                                   (PAIR_JOURNAL,)).fetchall()]
        except Exception:  # noqa: BLE001 - no transport table
            return
        for run_id in keys:
            entry = get_record(self.db, PAIR_JOURNAL, run_id) or {}
            if not entry:
                _journal_pair(self.db, run_id, 0, None)   # nothing recorded in it: nothing to recover
                continue
            if only is not None:
                if run_id not in only:
                    continue   # at startup: only runs no other live process owns
            elif now - float(entry.get("at") or 0) < PAIR_JOURNAL_SECONDS:
                # Being sent right now, by this process or another (the worker sends, the daemon's reaper sweeps):
                # a fresh journal is never withdrawn from under its sender, whatever its process ID (TG G1 F3).
                continue
            mids = [m for m in entry.get("mids") or [] if type(m) is int]
            approval = self.db.get_approval(run_id) or {}
            _journal_pair(self.db, run_id, 0, None)
            if approval.get("telegram_message_id") in mids:
                continue   # recorded after all
            if mids:
                self.delete_messages(mids)
            if approval.get("decision") == "pending":
                self._review_undelivered(run_id, "The review was interrupted before it was recorded.")
        # A pending review whose alert was never delivered and that has no pair row yet (a card sent before the
        # pair was recorded, or a database from before it): recover the pair and retry its alert, each on its own
        if not (config.TELEGRAM_CARDS_V2 and not clean_chat()):
            return
        try:
            with self.db._conn() as conn:
                waiting = conn.execute("SELECT key FROM telegram_transport WHERE namespace='review-need-notice'"
                                       ).fetchall()
        except Exception:  # noqa: BLE001
            return
        for (run_id,) in waiting:
            try:
                notice = get_record(self.db, "review-need-notice", run_id) or {}
                mid = notice.get("pending")
                if (type(mid) is int and not self.db.get_telegram_card(f"review:{run_id}")
                        and _review_pair(self.db, run_id, mid)):
                    self._send_review_need_notice(run_id, mid)
            except Exception as e:  # noqa: BLE001 - one damaged record never stops the others
                log.warning("Could not recover the review alert of %s: %s", run_id, e)

    def _reap_card(self, card: dict[str, Any], cutoff: float) -> int:
        """One review pair's sweep: its Needs-you notice while waiting, its messages once decided and old."""
        payload = card.get("payload") or {}
        if not isinstance(payload, dict):
            return 0
        status = payload.get("status")
        if status == "waiting" and payload.get("run_id") and config.TELEGRAM_CARDS_V2 and not clean_chat():
            self._send_review_need_notice(payload["run_id"], card["message_id"])
        updated_at = card.get("updated_at")
        ts = 0.0
        if isinstance(updated_at, (int, float)):
            ts = float(updated_at)
        elif isinstance(updated_at, str):
            try:
                ts = datetime.fromisoformat(updated_at).timestamp()
            except Exception:
                try:
                    ts = float(updated_at)
                except Exception:
                    ts = 0.0
        if status in ("approved", "rejected") and ts < cutoff:   # an archived card is gone already
            # A resend or an Undo can replace the snapshot read above.
            with self.db._conn() as conn:
                archived = conn.execute(
                    "UPDATE telegram_cards SET payload=json_set(payload,'$.status','archived'), "
                    "revision=revision+1, updated_at=? WHERE card_id=? AND message_id=? AND revision=?",
                    (datetime.now(UTC).isoformat(), card["card_id"], card["message_id"],
                     card["revision"])).rowcount
            if not archived:
                return 0
            mids = [m for m in (payload.get("video_mid"), payload.get("card_mid"), card.get("message_id"))
                    if isinstance(m, int)]
            if mids:
                self.delete_messages(list(set(mids)))
            return 1
        return 0

    def edit_message_caption(self, message_id: int, caption: str, buttons: Optional[list] = None) -> bool:
        """Edits the caption and optional buttons of a media message (photo/audio/video)."""
        if not self.is_configured() or not message_id:
            return False
        data = {
            "chat_id": self.chat_id,
            "message_id": message_id,
            "caption": safe_html_truncate(operator_text(_MASKER.mask(caption)), 1024),
            "parse_mode": "HTML",
            "reply_markup": json.dumps({"inline_keyboard": format_responsive_keyboard(buttons) if buttons else []}),
        }
        try:
            self._api("editMessageCaption", data=data)
            return True
        except Exception as e:
            if "message is not modified" in str(e).lower():
                return True
            log.warning("Could not edit message caption %s: %s", message_id, e)
            return False

    def edit_message_any(self, message_id: int, text: str, is_media: bool = False, buttons: Optional[list] = None) -> bool:
        """Edits either a media caption or text message, with automatic fallback."""
        if not self.is_configured() or not message_id:
            return False
        if is_media:
            if self.edit_message_caption(message_id, text, buttons):
                return True
            return self.edit_message_text(message_id, text, buttons)
        else:
            if self.edit_message_text(message_id, text, buttons):
                return True
            return self.edit_message_caption(message_id, text, buttons)

    def send_audio(self, path: Path, caption: str, buttons: Optional[list] = None, group: str = "studio") -> bool:
        """Sends a playable audio file with an HTML caption and optional inline buttons."""
        panel = _PANEL.get()
        if panel and panel[0] is self:
            if len(panel) > 4 and self._panel_revisions.get(self._current_panel(panel[1]), 0) != panel[4]:
                panel[3] = True
                return False
            panel[3] = True
            with open(path, "rb") as audio:
                self._api("editMessageMedia", data={"chat_id": self.chat_id, "message_id": panel[1],
                    "media": json.dumps({"type": "audio", "media": "attach://audio", "caption": safe_html_truncate(caption, 1024), "parse_mode": "HTML"}),
                    "reply_markup": json.dumps({"inline_keyboard": navigation_buttons(buttons)})}, files={"audio": audio})
            self._record_kind(panel[1], media=True)
            return True
        if not self.is_configured():
            return False
        data = {"chat_id": self.chat_id, "caption": caption, "parse_mode": "HTML"}   # fitted by format_payload
        if config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS"):
            data["message_thread_id"] = config.TELEGRAM_TOPICS.get(group, config.TELEGRAM_TOPICS["studio"])
        if buttons:
            data["reply_markup"] = json.dumps({"inline_keyboard": format_responsive_keyboard(buttons)})
        try:
            with open(path, "rb") as f:
                res = self._api("sendAudio", timeout=120, data=data, files={"audio": f})
            msg_id = res.get("message_id") if isinstance(res, dict) else None
            return msg_id if msg_id else True
        except Exception as e:
            log.warning("Could not send audio: %s", e)
            return False

    def flip_cover(self, message_id: int, run_name: str, variant_letter: str, back: Optional[dict] = None) -> bool:
        """Flips the cover variant in-place on an existing Telegram photo message using editMessageMedia."""
        var_letter = variant_letter.lower()
        from .config import OUTPUT_DIR
        run_name = self.db.resolve_run(run_name)   # the Covers screen's buttons name the run by its key (TG-G4 N1)
        if Path(run_name).name != run_name or run_name in (".", "..") or var_letter not in ("a", "b", "c"):
            return False
        r_dir = (OUTPUT_DIR / run_name).resolve()
        if r_dir.parent != OUTPUT_DIR.resolve():
            return False
        if not r_dir.is_dir():
            return False
        var_file = (r_dir / f"thumbnail_variant_{var_letter}_blueprint.jpg" if var_letter == "a"
                    else r_dir / f"thumbnail_variant_{var_letter}_intrigue.jpg" if var_letter == "b"
                    else r_dir / f"thumbnail_variant_{var_letter}_minimal.jpg")
        if not var_file.exists():
            return False

        styles = {"a": "Forensic Blueprint", "b": "Discovery Intrigue", "c": "Cinematic Minimal"}
        style_name = styles.get(var_letter, var_letter.upper())
        # ✓ the cover the video has, 👁 the one shown (a flip ticked the preview as if chosen: 2026-10-25);
        # Lock only while the video waits for its review, as on the Covers screen.
        from .control import chosen_cover
        chosen = chosen_cover(r_dir)
        mark = lambda v: "✓" if v == chosen else ("👁" if v == var_letter else "📌")  # noqa: E731
        run_rec = self.db.get_run(run_name) or {}
        reviewable = run_rec.get("status") == "pending_approval" and (self.db.get_approval(run_name) or {}).get("decision") == "pending"
        key = self.db.run_key(run_name) if run_rec else run_name   # within 64 bytes: the folder name carries the topic
        buttons = [
            [
                {"text": f"{mark('a')} A: Blueprint", "callback_data": f"cov:{key}:a"},
                {"text": f"{mark('b')} B: Intrigue", "callback_data": f"cov:{key}:b"},
            ],
            [
                {"text": f"{mark('c')} C: Minimal", "callback_data": f"cov:{key}:c"},
            ],
            *([[{"text": f"🔒 Lock {var_letter.upper()}", "callback_data": f"covlock:{key}:{var_letter}"}]]
              if reviewable else []),
            [back or DONE_BUTTON],  # keep the way back the panel was opened with (Close or Dashboard)
        ]
        caption = (
            f"🎨 <b>Thumbnail Cover Studio</b> • <code>{html.escape(run_name)}</code>\n\n"
            f"Previewing: <b>Variant {var_letter.upper()} ({style_name})</b>\n"
            f"Tap A, B, or C to flip preview in-place, or Lock to finalize:"
        )
        cache_key = f"cover:{run_name}:{var_letter}"
        cached_id = self.db.get_cached_telegram_media(cache_key)
        res = self.edit_message_media(
            message_id=message_id,
            media_path_or_file_id=cached_id or var_file,
            caption=caption,
            buttons=navigation_buttons(buttons),
            cache_key=cache_key
        )
        return bool(res)

    def _photo_panel_again(self, gone: int, path: Path, caption: str, buttons: list, cache_key: str | None) -> bool:
        """D-06: the panel a picture was drawn in is gone ("message to edit not found"): the picture is sent fresh
        and becomes that panel (its screen and ← trail move with it), with no error. The clean chat's order holds: only
        the renderer sends the dashboard (design §5.4), and the panels below it (progress, review) are posted again
        under the new picture by the ordered re-post (layout_repost), never left above it."""
        dashboard = self.db.get_setting("telegram_dashboard_id") == str(gone)
        if clean_chat() and dashboard and not self.layout.renders_here():
            return False   # not the renderer: nothing is sent here (the failed screen asks the renderer, QF-206)
        token = _PANEL.set(None)   # a message of its own, never routed back into the gone panel
        try:
            new_id = self.send_photo(path, caption, buttons, cache_key=cache_key)
        finally:
            _PANEL.reset(token)
        if type(new_id) is not int:
            return False
        with self._panel_lock:
            self._panel_aliases[gone] = new_id
            self._panel_revisions[new_id] = self._panel_revisions.get(gone, 0)
            for screens in (self._panel_screen, self._panel_origin, self._panel_trail, self._panel_note):
                if gone in screens:
                    screens[new_id] = screens[gone]
        self._record_kind(new_id, media=True)
        if dashboard:
            self.db.set_setting("telegram_dashboard_id", str(new_id))
        if clean_chat() and dashboard and self._panels_below_dashboard():
            self._repost_below_dashboard()
        return True

    def _repost_below_dashboard(self) -> None:
        """The panels below a dashboard that was just sent at the bottom (D-06's fresh picture) are posted again under
        it, in order (layout_repost's rebuild from the first of them), and their old copies go. Under _dashboard_lock
        the re-post waits for its release (_repost_if_asked; the renderer's tick as a fallback): lock order."""
        plan = self.layout.repost.plan("dashboard")
        below = next((row["name"] for row in plan if row["name"] != "dashboard"), None)
        if below is None:
            return
        if self._dashboard_lock._is_owned():
            self._repost_from = below
            return
        try:
            self.layout.rebuild(below)
        except Exception as e:  # noqa: BLE001 - the age rule and the next tick post it again
            log.warning("Could not post the panels below the dashboard again: %s", e)

    def send_photo(self, path: Path, caption: str, buttons: Optional[list] = None, cache_key: Optional[str] = None, group: str = "studio") -> Any:
        """Sends an image with an HTML caption (max 1,024 chars) and optional inline buttons."""
        panel = _PANEL.get()
        if panel and panel[0] is self:
            if len(panel) > 4 and self._panel_revisions.get(self._current_panel(panel[1]), 0) != panel[4]:
                panel[3] = True
                return False
            panel[3] = True
            if not self.edit_message_media(panel[1], path, caption, navigation_buttons(buttons), cache_key):
                again = navigation_buttons(buttons)
                if panel[1] in self._missing_messages and self._photo_panel_again(panel[1], path, caption, again,
                                                                                  cache_key):
                    return True
                panel[3] = False   # nothing was drawn: the caller replaces "Working…" with what failed (QF-206)
                raise RuntimeError("Could not update the media panel")
            self._record_kind(panel[1], media=True)
            return True
        if not self.is_configured():
            return False
        cached_id = self.db.get_cached_telegram_media(cache_key) if cache_key else None
        # fitted by format_payload; an asset named as the operator knows it, as the edit path does (r5 review F4)
        data = {"chat_id": self.chat_id, "caption": operator_text(_MASKER.mask(caption)), "parse_mode": "HTML"}
        if config.TELEGRAM_CARDS_V2 and hasattr(config, "TELEGRAM_TOPICS"):
            data["message_thread_id"] = config.TELEGRAM_TOPICS.get(group, config.TELEGRAM_TOPICS["studio"])
        if buttons:
            markup = {"inline_keyboard": format_responsive_keyboard(buttons)}
            data["reply_markup"] = json.dumps(markup)
        try:
            if cached_id:
                data["photo"] = cached_id
                res = self._api("sendPhoto", data=data)
            else:
                with open(path, "rb") as f:
                    res = self._api("sendPhoto", data=data, files={"photo": f})
                if isinstance(res, dict) and res.get("photo") and cache_key:
                    file_id = res["photo"][-1].get("file_id")
                    if file_id:
                        self.db.set_cached_telegram_media(cache_key, file_id, "photo")
            msg_id = res.get("message_id") if isinstance(res, dict) else None
            return msg_id if msg_id else True
        except Exception as e:
            log.warning("Could not send photo: %s", e)
            return False

    # ------------------------------------------------- shared update poller
    # Telegram allows one getUpdates consumer per bot. In daemon mode a single background
    # thread calls poll_once() for both approval clicks and commands; approval waits then
    # only watch the database (background_polling = True).
    background_polling = False
    _offset: Optional[int] = None

    @staticmethod
    def warm_up() -> threading.Thread:
        """Imports the modules behind the slower panels in the background, so the first tap on Ideas or
        Discoveries does not pay a ~4 s import (the LLM SDKs and the UNESCO list)."""
        def load():
            import importlib
            for name in ("src.topic_proposer", "src.unesco", "src.music", "src.accounts"):
                try:
                    importlib.import_module(name)
                except Exception as exc:  # a failed warm-up only costs the first tap its import time
                    log.debug("Warm-up import of %s failed: %s", name, exc)
        thread = threading.Thread(target=load, name="telegram-warm-up", daemon=True)
        thread.start()
        return thread

    def _submit_update(self, update, handler):
        def work():
            self._process_update(update, handler)
        self.jobs.submit(self._background(), "Receiving media", work, lambda job, result: False,
                         resource=f"telegram-upload:{update.get('update_id')}")

    DRAIN_SECONDS = 10.0  # the whole drain: its passes, its waits and the final sends

    def drain(self) -> None:
        """Waits for queued navigation and background commands to finish (shutdown, tests). Navigation
        work can queue more navigation, so the pools are drained until both are empty, within DRAIN_SECONDS
        in all; what is left then is said in the log."""
        deadline = time.monotonic() + self.DRAIN_SECONDS

        def left() -> float:
            return max(0.0, deadline - time.monotonic())
        joined: list = []  # every pool drained, to say which are still busy when the time is up
        while True:
            self._wait_for_held_sends(min(5.0, left()))  # a held edit already on its way first, then what queued
            with self._panel_lock:
                pools = [p for p in (self._navigation_pool, self._workers, self._cleanup) if p is not None]
                self._navigation_pool = self._workers = self._cleanup = None
            last = not pools or not left()
            # Held edits go now; on the last pass nothing is held or timed after it.
            self._flush_held_edits(final=last, wait_limit=left())
            if last:
                self._cancel_timers(left())
                self._wait_for_held_sends(min(5.0, left()))  # a timer that took its edit just before the flush
                with self._edit_lock:
                    unsent = len(self._edit_pending) + len(self._edit_sending)
                busy = [p for p in joined + pools if any(t.is_alive() for t in getattr(p, "_threads", ()))]
                if unsent or busy:
                    log.warning("Telegram drain stopped after %.0f s with %d edit(s) unsent and %d pool(s) still "
                                "busy.", self.DRAIN_SECONDS, unsent, len(busy))
                return
            joined += pools
            for pool in pools:
                pool.shutdown(wait=False)
                for thread in list(getattr(pool, "_threads", ())):
                    thread.join(left())

    BUSY_TAP = "The bot is busy, so nothing was done. Tap it again in a moment."
    BUSY_COMMAND = "The bot is busy, so that command was not run. Send it again in a moment."

    def _slot_free(self) -> bool:
        """Whether a navigation slot is free now (taken and given back): a tap is not acknowledged as received
        when nothing can run it."""
        if self._dispatch_slots.acquire(blocking=False):
            self._dispatch_slots.release()
            return True
        log.warning("Telegram navigation queue is full; the tap is answered as not done")
        return False

    def _settling(self, settled, work):
        """The work, then its admitted update recorded as done (telegram_state.settle)."""
        from .telegram_state import settle

        def run():
            try:
                work()
            finally:
                settle(self.db, *settled, "done")
        return run

    def _busy(self, cq, settled, msg=None) -> None:
        """An admitted update that could not be queued (every slot busy): its tap is answered that nothing was done,
        a typed command is told the same, and the inbox records it as refused, never pending (QF-178)."""
        from .telegram_state import settle
        settle(self.db, *settled, "refused")
        if cq is not None:
            self._say_refusal(cq, self.BUSY_TAP)
        elif msg and self._authorized((msg.get("from") or {}).get("id"), (msg.get("chat") or {}).get("id")):
            self.keep_words(msg.get("message_id"))
            self.answer_typed(html.escape(self.BUSY_COMMAND))

    def _dispatch_tap(self, cq, settled, work) -> bool:
        """A tap's work on the navigation pool; when every slot is busy, the tap is answered so (QF-178). True: the
        update is settled by the work or the refusal."""
        if self._queue_navigation(self._settling(settled, work)) is False:
            self._busy(cq, settled)
        return True

    def _say_interrupted_taps(self) -> None:
        """Taps an earlier process admitted and never finished (it stopped or crashed meanwhile): never replayed
        (admission is at most once), recorded as interrupted, and said once as a Needs-you item, so a restart
        leaves no admitted tap silently pending (QF-178)."""
        from .posting_view import short_sends_owed
        from .telegram_state import interrupted
        try:   # rc89: a Short's send that had begun has its own item (_say_cut_off_shorts): that tap, no other
            taps = interrupted(self.db, self.bot_token.split(":")[0], short_sends_owed(self.db))
        except Exception as e:  # noqa: BLE001 - the next process start looks again
            log.warning("Could not check for taps left unfinished: %s", _MASKER.mask(str(e)))
            return
        if not taps:
            return
        from . import notifications as notes
        from .control import audit_action_name
        from .posting_view import SHORT_CHECK
        # rc89: a Short's send is never tapped again on this notice's word (the re-post rule of 2026-12-19): one cut
        # off before its send began is looked up first
        shorts = sum(t in SENDS_SHORT for t in taps)
        # rc92: a tap that only opened a page changed nothing: it is a line in What happened. An act rings
        from .telegram_ui import NOTE_PAGES, opens_only, replayable
        opened = [t for t in taps if t not in SENDS_SHORT and t not in ("restore", "mreview") and (   # these may act
            t in NOTE_PAGES or replayable(f"{t}:") or opens_only(f"{t}:"))]
        others = [t for t in taps if t not in SENDS_SHORT and t not in opened]

        def named(which: list[str]) -> str:
            return html.escape(", ".join(sorted({audit_action_name(f"{t}:") or t for t in which})))
        if opened:
            notes.say(self.notify, f"👆 <b>{len(opened)} tap(s) only opened a page</b>\n\nThe bot restarted before it "
                      f"opened: {named(opened)}. Nothing else was lost.", group="info", key="taps-opened", replace=True)
        if not others and not shorts:
            return
        notes.say(self.notify, "⚠️ <b>Your tap was lost</b>\n\n"
                  + (f"The bot restarted when you tapped: {named(others)}. Look whether it happened; if not, tap again."
                     if others else "")
                  + (f"{' ' if others else ''}A YouTube Short was not sent: open its episode on Posting and use "
                     f"{SHORT_CHECK} first where it is offered." if shorts else ""),
                  group="needs", key="taps-interrupted", replace=True, matter=str(time.time()),   # each loss rings
                  actions=[{"text": "📊 Status", "callback_data": "cstat:"}])

    def _short_sending(self, cq: dict[str, Any], target: str, msg_id: int, is_media: bool,
                       update_id: int | None) -> dict[str, Any]:
        """A Short's send begins (rc89): the panel its sending card is drawn in and that panel's revision, so its answer
        is drawn there only while nothing else was opened in it, and a record that the answer is owed."""
        from .posting_view import short_owed
        run_id = self.db.resolve_run(target.partition(":")[0])
        stored = self.db.get_setting("telegram_dashboard_id") if config.TELEGRAM_CLEAN_CHAT else None
        panel = self._current_panel(int(stored) if stored and stored.isdigit() else msg_id)
        send = str(update_id if update_id is not None else cq.get("id"))   # its update: _say_interrupted_taps
        try:
            short_owed(self.db, run_id, send, True)
        except Exception as e:  # noqa: BLE001 - only a restart's word of it is lost
            log.warning("The Short's send of %s was not noted: %s", run_id, e)
        return {"run": run_id, "send": send, "panel": (panel, self._is_media(panel, is_media),
                          cq.get("_revision", self._panel_revisions.get(panel, 0)))}

    def _short_answered(self, sending: dict[str, Any], text: str, buttons: list) -> None:
        """The answer of a Short's send: in the panel while it still shows the sending card (its revision, as a job's
        result), else as a notice, never over the screen opened meanwhile and never lost."""
        from .posting_view import short_note, short_owed
        run_id = sending["run"]
        if not self.update_navigation_target(sending["panel"], text, buttons):
            said = text.partition("\n\n")[0]
            note, actions, needs = short_note(self.db, run_id, "YouTube Short: its result", said)
            self.notify(note, buttons=[[b] for b in actions], group="needs" if needs else "info",
                        section="needs" if needs else "info", key=f"short:{run_id}", run=run_id, replace=True,
                        record_alert=False)
        try:
            short_owed(self.db, run_id, sending["send"], False)
        except Exception as e:  # noqa: BLE001 - the next start says it once more
            log.warning("The Short's send of %s could not be closed: %s", run_id, e)

    def _say_cut_off_shorts(self) -> None:
        """Once a process: a Short whose send an earlier process never answered (rc89). Its sending card promised a
        result; the start's own dashboard replaces that card, and one notice says what Posting knows."""
        from .posting_view import short_cut_off, short_note, short_state
        try:
            for run_id in short_cut_off(self.db):
                known = short_state(self.db, run_id)
                said = ("The bot restarted while it was sending it. Posting says: <b>"
                        + html.escape(known[1] if known else "nothing is recorded") + "</b>.")
                note, actions, needs = short_note(self.db, run_id, "YouTube Short: its send was cut off", said)
                self.notify(note, buttons=[[b] for b in actions], group="needs" if needs else "info",
                            section="needs" if needs else "info", key=f"short:{run_id}", run=run_id, replace=True,
                            record_alert=False)
        except Exception as e:  # noqa: BLE001 - Posting says it anyway
            log.warning("A Short's cut-off send could not be said: %s", _MASKER.mask(str(e)))

    def _queue_navigation(self, work):
        if not self._dispatch_slots.acquire(blocking=False):
            log.warning("Telegram navigation queue is full; reopen the current command")
            return False
        def guarded():
            try:
                work()
            except Exception as exc:
                log.warning("Telegram navigation failed: %s", _MASKER.mask(str(exc)))
            finally:
                self._dispatch_slots.release()
        import concurrent.futures
        with self._panel_lock:
            if self._navigation_pool is None:
                self._navigation_pool = concurrent.futures.ThreadPoolExecutor(2, thread_name_prefix="tg-navigation")
        self._navigation_pool.submit(guarded)
        return True

    LAST_POLL_KEY = "telegram_last_poll"

    def _offline_gap(self) -> bool:
        """Whether this batch follows a time the bot was not polling for longer than STALE_COMMAND_SECONDS
        (the last poll is kept in the database, so a restart after an outage knows it was one)."""
        now = time.time()
        try:
            last = float(self.db.get_setting(self.LAST_POLL_KEY) or 0)
        except (TypeError, ValueError, AttributeError):
            last = 0.0
        if now - getattr(self, "_last_poll_saved", 0.0) > 60 and hasattr(self.db, "set_setting"):
            self.db.set_setting(self.LAST_POLL_KEY, f"{now:.0f}")
            self._last_poll_saved = now
        return bool(last) and now - last > STALE_COMMAND_SECONDS

    @staticmethod
    def _stale_tap(data: str) -> bool:
        """A tap that does something (starts work, posts, changes the queue) rather than show a screen or
        decide a review; such taps are not replayed after an outage."""
        from .review_panel import DECISION_CONTROLS
        from .telegram_ui import replayable
        action = (data or "").partition(":")[0]
        return not (action in ACTIONS or action in DECISION_CONTROLS or replayable(data)
                    or action in {"done", "resend", "jobs", "rsn"})

    STANDALONE_RUN = ("This process is only waiting for a review, so it cannot start a run. Start runs from the bot "
                      "while it is running.")

    def standalone_handler(self) -> Callable[[str, str], Any]:
        """The command handler of a process that waits on a review with no bot polling (the worker or a command-line
        run): every command works as in the bot, with the run actions this process has (`standalone_actions`, set
        by its coordinator: Edit text). A run is never started from here."""
        handler = getattr(self, "_standalone_handler", None)
        if handler is None:
            from .control import make_command_handler
            from .notifications import Outcome
            # Takes a Render's topic and options like a launcher does; never starts a run (QF-173 review F1)
            handler = make_command_handler(
                self.db, lambda: None, lambda *a, **k: Outcome(self.STANDALONE_RUN, done=False),
                send_photo=self.send_photo,
                send_audio=self.send_audio,
                send_message=lambda text, buttons=None: self.notify(text, buttons=buttons, record_alert=False,
                                                                    group="studio"),
                run_actions=dict(getattr(self, "standalone_actions", None) or {}))
            self._standalone_handler = handler
        return handler

    def _audit_tap(self, cq: dict[str, Any], ignored: bool = False) -> bool:
        """Writes a tap to the audit log (🛡 Activity) as the navigator's taps are written, allowed or denied, and
        returns whether its sender may act. Every panel's taps come through here: the review panel's, the pinned
        notifications panel's and the progress panel's were dispatched before the navigator's audit, so Activity
        never showed an Approve, a Dismiss or a Cancel run (rc84 item 5). A redraw the bot makes itself
        (cq["_synthetic"]: ← Notification's dashboard put back) is checked but not written: no one tapped it."""
        user_id = str(cq.get('from', {}).get('id', ''))
        chat_id = str((cq.get('message') or {}).get('chat', {}).get('id', ''))
        username = str(cq.get('from', {}).get('username', '') or cq.get('from', {}).get('first_name', ''))
        ok = self._authorized(user_id, chat_id)
        if cq.get('_synthetic'):
            return ok
        try:
            # rc86 A19: a tap that names nothing (no data) is the operator's, but nothing is allowed by it
            self.db.record_audit_event(user_id=user_id, username=username, chat_id=chat_id, event_type='callback_query',
                                       payload=cq.get('data', ''),
                                       status='denied' if not ok else 'ignored' if ignored else 'allowed')
        except Exception as ea:  # noqa: BLE001 - the tap is still acted on
            log.debug('Could not record callback audit: %s', ea)
        if ok and not ignored:
            self._ring_opened(cq.get('data', ''))
        return ok

    def _ring_opened(self, data: str) -> None:
        """rc92: what was opened no longer needs its ring line in the chat. Never in the way of the tap."""
        if clean_chat():
            try:
                self.layout.ring_opened(str(data or ''))
            except Exception as e:  # noqa: BLE001 - the line then goes when the matter ends
                log.debug('The ring line was not settled: %s', e)

    def _end_typed_wait(self, tapped: Any = None) -> None:
        """rc86 A20: a bare /ask or /issue waits for the operator's next message; any other command or any button
        ends that wait, so text typed later is not saved as the question or report (it was, for 10 minutes, whatever
        was done in between). `tapped`: the message whose button was tapped; on another panel than the dashboard, the
        dashboard still shows the prompt: it says the wait is over. The review panel's own typed input is not this
        wait: its panel says what it waits for."""
        from .review_panel import INPUT
        with self._panel_lock:
            waiting = self._awaiting
            if not waiting or waiting[0] == INPUT:
                return
            self._awaiting = None
        if tapped is not None and clean_chat() and waiting[1] > time.time():
            try:   # which panel it was is read in here too (fix round 2): a failed read never costs the tap either
                if not self._is_dashboard(tapped):
                    from .own_time import waits_for
                    self.show_dashboard(f"⌨️ {html.escape(waits_for(waiting[0]))} is no longer waiting for your "
                                        "text: you tapped a button instead. Open it again to start over.",
                                        [[DONE_BUTTON]])
            except Exception as e:  # noqa: BLE001 - rc86 fix round 1, R5: the tap (an Approve, say) is still dispatched
                log.warning("Could not say that /%s stopped waiting for text: %s", waiting[0], _MASKER.mask(str(e)))

    def _for_another_bot(self, addressed: str) -> bool:
        """rc86 A19: whether a command's "@name" names another bot than this one. This bot's name is asked of
        Telegram once (getMe), the first time a command carries a name; while it is not known (the request failed)
        the command is run as before, never dropped on a guess."""
        name = addressed.strip().lower()
        if not name:
            return False
        own = self.__dict__.get('_own_username')
        if not own:
            try:
                me = self._api('getMe')
            except RuntimeError as e:
                log.debug('Could not ask Telegram for the bot\'s name: %s', e)
                return False
            own = str(me.get('username') or '').lower() if isinstance(me, dict) else ''
            if not own:
                return False
            self._own_username = own
        return name != own

    def _refuse_stranger(self, update: dict[str, Any]) -> bool:
        """rc86 fix round 1, R3: whether `update` is from anyone but the operator in the operator's chat, refused
        here before anything else reads it. It leaves one denied audit row and, for a tap, the one answer "Not
        authorized."; nothing else is answered, written or asked of Telegram. Checked first in poll_once and in
        _process_update, so no branch ahead of the old checks is reached by a stranger: an unusable or expired
        button, the backlog and busy answers, a command naming another bot (it asked Telegram for the bot's name), a
        message older than the stale limit, and an /issue sent as a reply (it wrote to the operator's chat).
        Telegram's own service lines pass (nobody sent them; they are handled as before). An update of a kind the
        bot does not ask for (an edited message, a channel post) is acted on for no one: denied, or for the
        operator's own written as ignored."""
        cq = update.get('callback_query')
        if cq:
            chat_id = ((cq.get('message') or {}).get('chat') or {}).get('id')
            if self._authorized((cq.get('from') or {}).get('id'), chat_id):
                return False
            data = str(cq.get('data') or '')
            try:   # what the button stood for, when its record is still kept: Activity names the button they tried
                from .telegram_state import decode
                named = decode(self.db, data)
            except Exception as e:  # noqa: BLE001 - the row is written with the data as it came
                log.debug('Could not read a refused button\'s reference: %s', e)
                named = data
            self._audit_tap({**cq, 'data': data if str(named).startswith('expired:') else named})
            self._answer_callback(cq['id'], 'Not authorized.')
            return True
        msg = update.get('message')
        if msg:
            sender = msg.get('from') or {}
            if service_message(msg) or self._authorized(sender.get('id', ''), (msg.get('chat') or {}).get('id', '')):
                return False
            text = (msg.get('text') or '').strip()
            if not text.startswith('/'):   # what kind of message, never its words; a photo whatever its caption says
                self._audit_stranger(msg)
                return True
            try:
                self.db.record_audit_event(
                    user_id=str(sender.get('id', '')), chat_id=str((msg.get('chat') or {}).get('id', '')),
                    username=str(sender.get('username', '') or sender.get('first_name', '')), event_type='command',
                    payload=text, status='denied')
            except Exception as ea:  # noqa: BLE001 - it is refused either way
                log.debug('Could not record command audit: %s', ea)
            log.warning('Ignoring command from unauthorized user %s.', sender.get('id', ''))
            return True
        kind, body = next(((k, v) for k, v in update.items() if isinstance(v, dict) and v), ('', {}))
        if not kind:
            return False
        chat = (body.get('chat') or (body.get('message') or {}).get('chat') or {}).get('id', '')
        own = self._authorized((body.get('from') or {}).get('id', ''), chat)
        self._audit_stranger(body, kind=kind, status='ignored' if own else 'denied')
        if own and kind == 'edited_message' and clean_chat() and body.get('message_id') in self.words_left():
            # rc92: words that were refused stay to be sent again, and Edit is the natural next step on a phone
            self.answer_typed("✋ I don't read a message that is changed. Copy the text and send it as a new message.\n"
                              "Nothing was done.")
        return True

    STRANGER_ROWS = 10        # rc86 A19: audit rows in STRANGER_WINDOW seconds for messages that are not commands
    STRANGER_WINDOW = 600.0   # from people who are not the operator, all of them together

    def _audit_stranger(self, msg: dict[str, Any], kind: str = '', status: str = 'denied') -> None:
        """rc86 A19: a message that is not a command, from someone who is not the operator (plain text, a photo, a
        sticker), leaves one denied audit row, as their commands do: what kind of message, never its content. At
        most STRANGER_ROWS rows in STRANGER_WINDOW seconds, so a stranger cannot flood the log; the next row
        written says how many were left out."""
        now = time.time()
        state = self.__dict__.setdefault('_stranger_rows', [now, 0, 0])   # window start, rows written, left out
        if now - state[0] >= self.STRANGER_WINDOW:
            state[0], state[1] = now, 0
        if state[1] >= self.STRANGER_ROWS:
            state[2] += 1
            return
        sender = msg.get('from') or {}
        kind = kind or next((k for k in ('text', 'photo', 'sticker', 'document', 'video', 'audio', 'voice', 'animation')
                             if msg.get(k)), 'message')
        try:
            self.db.record_audit_event(
                user_id=str(sender.get('id', '')), chat_id=str((msg.get('chat') or {}).get('id', '')),
                username=str(sender.get('username', '') or sender.get('first_name', '')), event_type='message',
                payload=kind + (f' (+{state[2]} earlier not written)' if state[2] else ''), status=status)
        except sqlite3.Error as ea:
            log.debug('Could not record the audit row: %s', ea)
            return
        state[1], state[2] = state[1] + 1, 0

    def _audit_typed(self, msg: dict[str, Any], payload: str, kind: str = 'typed') -> None:
        """rc86 A4: the operator's own text that decided or changed something without the command path's audit row
        (words typed to the review panel, `/photos N upload` arming the wizard) is written to the audit log as a
        tap is: who, when and what it was for (control.AUDIT_NAMES). A typed answer's words are not copied here:
        they are kept where the action stores them (the decision's reason, the post's copy)."""
        sender = msg.get('from', {})
        try:
            self.db.record_audit_event(user_id=str(sender.get('id', '')), chat_id=str(msg.get('chat', {}).get('id', '')),
                                       username=str(sender.get('username', '') or sender.get('first_name', '')),
                                       event_type=kind, payload=payload, status='allowed')
        except sqlite3.Error as ea:   # the text is still acted on
            log.debug('Could not record typed audit: %s', ea)

    def poll_once(self, command_handler: Optional[Callable[[str, str], str]] = None, timeout: int = 25,
                  *, review_wait: bool = False) -> None:
        """One long-poll: applies approval clicks for any run and answers authorized /commands."""
        if time.monotonic() - self._last_maintenance > 300:
            self._last_maintenance = time.monotonic()
            self._queue_navigation(lambda: (self.cleanup_transient_messages(), self.cleanup_stale_approvals(), self.reap_decided_reviews()))
        with self._panel_lock:
            if not self.jobs.active:
                for cache in (self._panel_aliases, self._panel_media, self._panel_revisions,
                              self._last_progress_edit, self._last_progress_step, self._progress_start_time):
                    while len(cache) > 512:
                        cache.pop(next(iter(cache)))
        # Updates that arrived while the bot was down are processed, not skipped, but an Approve among them does not
        # count (_heard_from_telegram): its card is drawn again and asks for the tap. Only commands older than
        # STALE_COMMAND_SECONDS are dropped, so a day-old /run doesn't fire.
        from .review_panel import REVIEW_ACTIONS
        from .telegram_layout import NOTE_ACTIONS, PROGRESS_ACTIONS
        clean = config.TELEGRAM_CLEAN_CHAT and self.is_configured()
        if clean and not review_wait:
            self.layout.start()   # the long-running bot renders the layout (telegram_layout)
        if review_wait and command_handler is None:
            # A standalone waiter (no daemon polling) answers what is typed as the daemon would: the panel's typed
            # words, and every command through the same dispatch (TG G1 F4), never deleted unprocessed.
            command_handler = self.standalone_handler()
        if command_handler is not None:
            self.command_handler = command_handler   # its screens are drawn again by draw_counted_dashboard (N1)
        kinds = ["callback_query", "message", "edited_message"]   # rc92: an edit is answered, never acted on
        data = {"timeout": timeout, "allowed_updates": json.dumps(kinds)}
        if self._offset is not None:
            data["offset"] = self._offset
        updates = self._api("getUpdates", timeout=timeout + 10, data=data)
        received = time.time()
        if clean:
            self._heard_from_telegram(received)
        from .telegram_state import admit, decode, settle
        bot_id = self.bot_token.split(":")[0]
        if not getattr(self, "_inbox_checked", False):   # once a process: taps an earlier process never finished
            self._inbox_checked = True
            self._say_interrupted_taps()
            self._say_cut_off_shorts()
        # Taps queued while the bot was down: decisions and screens only. One outage's backlog can take several
        # batches (Telegram hands out at most UPDATES_PER_BATCH at a time), so the policy holds until a batch comes
        # back short: the 101st old posting tap reached ordinary dispatch when only the first batch was checked
        # (QF-189).
        offline = self._offline_gap() or getattr(self, "_draining", False)
        self._draining = offline and len(updates) >= UPDATES_PER_BATCH
        not_admitted = None   # an update whose admission failed: the batch stops there and the poll backs off
        for update in updates:
            settled, outcome, handed = None, "done", False   # one not handed to queued work is settled below
            try:
                try:
                    label = str((update.get("callback_query") or {}).get("data", "")).partition(":")[0]
                    fresh = admit(self.db, bot_id, update["update_id"],
                                  "" if label == "ref" else label or ("message" if update.get("message") else ""))
                except Exception as exc:  # noqa: BLE001 - not admitted: it and what follows come again (QF-178)
                    log.error("Telegram update %s not admitted (%s); it is fetched again.", update.get("update_id"),
                              _MASKER.mask(str(exc)))
                    self._draining = self._draining or offline   # they come again under the same outage policy
                    not_admitted = update.get("update_id")
                    break   # the offset stays at this update: Telegram hands it, and the rest, out again
                self._offset = max(self._offset or 0, update["update_id"] + 1)
                if not fresh:
                    continue
                settled = (bot_id, update["update_id"])
                cq = update.get("callback_query")
                if clean:   # UI-01f: idle moments, the gap sweep's bound and the messages being read
                    self._note_update(update)
                if self._refuse_stranger(update):   # rc86 fix round 1, R3: before anything is answered or read
                    continue
                if cq:
                    cq["data"] = decode(self.db, cq.get("data", ""))
                    cq["_received"] = received
                    if old_button(cq["data"]):   # before any lookup or typed wait: it does nothing (rc92)
                        handed = self._dispatch_tap(cq, settled, lambda tap=cq: self._answer_old_button(tap))
                        continue
                    if offline and self._stale_tap(cq["data"]):
                        # A Render, Fetch or Research tap made while the bot was down for a day must not fire
                        # when it comes back (review of 2026-10-25); a decision (first wins) or a screen still does.
                        log.info("Skipping a %s tap made while the bot was offline.", cq["data"].partition(":")[0])
                        self._answer_callback(cq["id"], OFFLINE_TAP)
                        continue
                    message = cq.get("message") or {}
                    if message.get("message_id"):
                        self._end_typed_wait(tapped=message["message_id"])   # rc86 A20
                        with self._panel_lock:
                            mid = self._current_panel(message["message_id"])
                            self._panel_revisions[mid] = self._panel_revisions.get(mid, 0) + 1
                            cq["_revision"] = self._panel_revisions[mid]
                            if cq.get("data") and not cq["data"].startswith(("jobcancel:", "jobok:", "jobkeep:", "jobs:")):
                                self._panel_origin[mid] = self._panel_screen.get(mid)  # where this button was
                                self._panel_screen[mid] = cq["data"]
                                self._dashboard_touched = time.time()
                            if cq.get("data"):
                                from .telegram_ui import left_item_screen, step
                                self._panel_trail[mid] = step(self._panel_trail.get(mid, []), cq["data"])
                                opened = self._panel_note.get(mid)
                                if opened and left_item_screen(self._panel_trail[mid], opened["trail"]):
                                    self._panel_note.pop(mid, None)   # rc84 item 2: its path was left
                            self._record_kind(mid, media=bool(message.get("photo") or message.get("audio") or message.get("video") or message.get("document") or message.get("animation")))
                msg = update.get("message") or {}
                action = (cq or {}).get("data", "").partition(":")[0]
                if clean and msg.get("pinned_message") and str((msg.get("chat") or {}).get("id")) == str(self.chat_id):
                    # The service line a pin leaves ("… pinned 🔔 …") goes at once (design §5.2).
                    self._delete_soon(msg.get("message_id"))
                    continue
                if clean and cq and action in PROGRESS_ACTIONS:
                    self._audit_tap(cq)   # rc84 item 5: written as the navigator's taps are
                    handed = self._dispatch_tap(cq, settled, lambda tap=cq: self._progress_tap(tap))
                    continue
                if clean and cq and action in REVIEW_ACTIONS:
                    # A standalone waiter owns this batch. Finish each review tap in update order
                    # before polling again or handing the worker's run back.
                    self._audit_tap(cq)   # rc84 item 5: written as the navigator's taps are
                    if review_wait:
                        self.review.tap(cq, command_handler)
                    else:
                        handed = self._dispatch_tap(cq, settled, lambda tap=cq: self.review.tap(tap, command_handler))
                    continue
                if clean and cq and action in NOTE_ACTIONS:
                    self._audit_tap(cq)   # rc84 item 5: written as the navigator's taps are
                    handed = self._dispatch_tap(cq, settled,
                                                lambda tap=cq: self._notifications_tap(tap, command_handler))
                    continue
                media_upload = msg.get("caption") and any(msg.get(k) for k in ("photo","document","video","audio","voice"))
                if media_upload or action in {"cov", "covlock"}:
                    if cq:
                        self._answer_callback(cq["id"], "Working")
                    self._submit_update(update, command_handler)
                elif cq and action not in ACTIONS:
                    message = cq.get("message") or {}
                    if not self._slot_free():   # nothing can run: said so, never a silent drop (QF-178)
                        handed = True
                        self._busy(cq, settled)
                        continue
                    if action in JOB_TAPS:  # decided here, before the screen is queued (U-09); it then says so
                        cq["_jobtap"] = self.job_tap(action, cq["data"].partition(":")[2], message.get("message_id"))
                    if action != "done":   # it answers "Closed"
                        self._answer_callback(cq["id"], "Request received")
                    handed = True
                    if self._queue_navigation(self._settling(settled, lambda item=update: self._process_update(
                            item, command_handler))) is False:
                        self._busy(cq, settled)   # taken meanwhile: "Request received" was said, so a message says it
                elif (msg.get("text") or "").split(" ",1)[0].split("@")[0].lower() in {"/start","/dashboard","/clear","/jobs"}:
                    handed = True
                    if self._queue_navigation(self._settling(settled, lambda item=update: self._process_update(
                            item, command_handler))) is False:
                        self._busy(None, settled, msg)
                else:
                    self._process_update(update, command_handler)
            except Exception as exc:
                outcome = "failed"
                log.error("Telegram update %s interrupted: %s", update.get("update_id"), _MASKER.mask(str(exc)))
                # Keep processing the rest of the batch; admitted actions are never replayed.
            finally:
                if settled is not None and not (outcome == "done" and handed):
                    try:
                        settle(self.db, *settled, outcome)
                    except Exception as exc:  # noqa: BLE001 - its next process start says it was left unfinished
                        log.warning("Telegram update %s not settled: %s", update.get("update_id"),
                                    _MASKER.mask(str(exc)))
        if not_admitted is not None:
            # Raised, so the caller's poll loop waits before asking again (QF-178 review F2): returning would re-poll
            # at once and Telegram would hand the same update straight back, again and again.
            raise TelegramAdmissionFailed(f"Telegram update {not_admitted} was not admitted; it is fetched again "
                                          "after a wait")

    def _process_update(self, update, command_handler):
        if self._refuse_stranger(update):   # rc86 fix round 1, R3: for every caller, before anything else
            return
        self._without_first_lines(update)
        # Past the gate (fix round 2, F6): a tap is the operator's; a message is the operator's or Telegram's own
        # service line; an update that holds neither is nobody's, and nothing is done with it
        if not update.get('callback_query') and not update.get('message'):
            return
        if not update.get('callback_query') and service_message(update.get('message')):
            # Telegram's own line (auto-delete timer changed, a member or title change): nothing to answer, nothing
            # to say was not acted on (rc84 item 8)
            log.debug('Telegram service message ignored: %s', ', '.join(sorted(
                k for k in update['message'] if k not in ('message_id', 'from', 'chat', 'date'))))
            return
        sent = (update.get('message') or {}).get('date')
        if sent and time.time() - sent > STALE_COMMAND_SECONDS:
            log.info('Skipping a message sent %d min ago while the bot was offline.', (time.time() - sent) // 60)
            self._leave_unanswered(update.get('message') or {}, stale=True)   # not replayed, not left, and said
            return
        cq = update.get('callback_query')
        if cq:
            user_id = str(cq.get('from', {}).get('id', ''))
            chat_id = str((cq.get('message') or {}).get('chat', {}).get('id', ''))
            data_str = cq.get('data', '')
            action, _, target = data_str.partition(':')
            if self._answer_old_button(cq):   # never handed on as a typed command (rc92); no data at all is one too
                return
            self._audit_tap(cq)
            self._lead = None   # what a typed command's page had to say is not said on a page opened by a tap
            from .review_panel import REVIEW_ACTIONS
            if action in REVIEW_ACTIONS and clean_chat():
                self.review.tap(cq, command_handler)
                return
            if action == 'cprog' and self.bring_progress_down():
                self._answer_callback(cq['id'], 'Progress card moved to the bottom')
                return
            if action == 'close':
                msg = cq.get('message') or {}
                self._answer_callback(cq['id'], 'Closed')
                if msg.get('message_id'):  # the card becomes the dashboard again: one panel, never an empty chat
                    from .control import dashboard_text_and_buttons
                    from .config import ASSETS_DIR
                    dash_text, dash_buttons = dashboard_text_and_buttons(self.db, getattr(self, 'next_run_func', lambda: None)(), assets_dir=ASSETS_DIR)
                    is_media = bool(msg.get('photo') or msg.get('audio') or msg.get('video') or msg.get('document'))
                    if self.show_navigation_panel(msg['message_id'], dash_text, dash_buttons, is_media) and not clean_chat():
                        self.db.set_setting('telegram_dashboard_id', str(self._current_panel(msg['message_id'])))
                return
            if action == 'ccov' and target:
                # From a review card: the cover studio opens in the one panel, never over the review card.
                self._answer_callback(cq['id'], 'Opening covers')
                self._run_command(command_handler, 'covers', target, self._typed_panel(f'ccov:{target}', typed=False),
                                  retry=('Covers', f'ccov:{target}'))
                return
            if action == 'done':
                msg_id = (cq.get('message') or {}).get('message_id')
                if msg_id:
                    self.delete_message(msg_id)
                self._answer_callback(cq['id'], 'Closed')
                return
            if action not in ACTIONS and not (action in PROPOSAL_DECISIONS and clean_chat()):
                self._answer_callback(cq['id'], 'Working')   # a proposal's decision answers with its own words
            if action == 'page':
                from .telegram_pages import render
                key, _, number = target.partition(':')
                text, buttons = render(self.db, key, int(number))
                self.show_navigation_panel(cq['message']['message_id'], text, buttons,
                                           bool(cq['message'].get('photo')))
                return
            if action in {'upload', 'uploadcancel', 'uploadlic', 'uploadown', 'uploadnew'}:
                from .image_upload import TopicSwitch
                msg_id = (cq.get('message') or {})['message_id']
                wizard = self.image_wizard()
                try:
                    if action == 'uploadcancel':
                        wizard.cancel(chat_id, user_id, expected_id=target)
                        self.show_navigation_panel(msg_id, 'Upload cancelled. Approved assets are unchanged.', [[{'text': '← Pictures', 'callback_data': 'cimages:'}], [DONE_BUTTON]])
                    else:
                        if action == 'upload':
                            try:
                                state = wizard.begin(chat_id, user_id, target, msg_id)
                            except TopicSwitch as switch:   # QF-218: never B's photo into A's open upload
                                self._answer_callback(cq['id'], 'Another upload is open')
                                self.show_navigation_panel(msg_id, *upload_switch_screen(switch))
                                return
                        elif action == 'uploadnew':
                            prefix, _, ref = target.partition(':')
                            state = wizard.switch(chat_id, user_id, prefix, ref, msg_id)
                        elif action == 'uploadown':
                            state = wizard.own_work(chat_id, user_id, expected_id=target)
                        else:
                            state = wizard.answer(chat_id, user_id, target.partition(':')[2], expected_id=target.partition(':')[0], expected_stage='licence')
                        if state.get('stage') == 'complete':
                            ref = photo_topic_ref(state['topic'])
                            self.show_navigation_panel(msg_id, 'Image saved. Review the set before use.', [[{'text': '🖼 Review the set', 'callback_data': f"review:{ref}"}], [{'text': '← Topic pictures', 'callback_data': f"imagehelp:{ref}"}], [DONE_BUTTON]])
                        else:
                            self.show_upload(state)
                    self._answer_callback(cq['id'], 'Updated')
                except ValueError as exc:
                    # The tap was already acknowledged, so the reason goes in the panel where it is seen.
                    self._answer_callback(cq['id'], operator_text(str(exc))[:150])   # named before it is cut
                    current = wizard.load(chat_id, user_id)
                    if isinstance(exc, TopicSwitch):   # an older wizard button while the choice is open (QF-218)
                        self.show_navigation_panel(msg_id, *upload_switch_screen(exc))
                    elif current:
                        self.show_upload(current, str(exc))
                    else:
                        self.show_navigation_panel(msg_id, html.escape(str(exc)), [[{'text': '← Pictures', 'callback_data': 'cimages:'}], [DONE_BUTTON]])
                return
            if action in ACTIONS:
                self._handle_callback(cq)
            elif action == 'cov':
                msg = cq.get('message') or {}
                msg_id = msg.get('message_id')
                rows = (msg.get('reply_markup') or {}).get('inline_keyboard') or []
                back = next((b for row in rows for b in row if b.get('callback_data') in ('close:', 'cdash:')), None)
                if msg_id and ':' in target:
                    r_name, var_letter = target.split(':', 1)
                    if self.flip_cover(msg_id, r_name, var_letter, back):
                        self._answer_callback(cq['id'], f'Flipped to Variant {var_letter.upper()}')
                        return
                if command_handler is not None:
                    reply = command_handler(action, target)
                    run = self.db.resolve_run(target.partition(':')[0]) if target else ''
                    open_ = ((self.db.get_run(run) or {}).get('status') == 'pending_approval'
                             and (self.db.get_approval(run) or {}).get('decision') == 'pending')
                    if open_:
                        # QF-206: the flip was refused while the review waits: the studio stays as drawn, with its
                        # Lock and its way back (its reply used to replace them, while telling the operator to Lock).
                        self._answer_callback(cq['id'], f"Couldn't show Variant {target.rpartition(':')[2].upper()}."
                                                        " Tap it again, or Lock the one shown.")
                    else:
                        self._answer_callback(cq['id'], 'Cover not changed')
                        if msg_id:
                            self.edit_message_any(msg_id, reply, is_media=bool(msg.get('photo')),
                                                  buttons=[[back or DONE_BUTTON]])
            elif action == 'covlock':
                msg = cq.get('message') or {}
                msg_id = msg.get('message_id')
                if command_handler is not None:
                    reply = command_handler('covlock', target)
                    self._answer_callback(cq['id'], 'Cover request checked')
                    if msg_id:
                        self.edit_message_caption(msg_id, reply, buttons=[[DONE_BUTTON]])
            elif command_handler is not None:
                msg = cq.get('message') or {}
                msg_id = msg.get('message_id')
                is_media = bool(msg.get('photo') or msg.get('audio') or msg.get('video') or msg.get('document'))
                if clean_chat() and msg_id and action in PANEL_ACTIONS and msg_id == self.review.message():
                    # A screen asked for from the review panel (UI-01e: 🖼 Preview carousel, QF-81; 🎨 Covers) is
                    # drawn in the dashboard: the review panel's video and caption are never drawn over.
                    opened = self._typed_panel(cq.get('data'), typed=False)
                    if not opened:
                        # UI-01g: the dashboard could not be drawn (a Telegram failure): the screen is refused and
                        # the panel says so. It is never drawn in the review panel's own message, over its video.
                        log.warning('The %s screen asked for from the review panel was not opened: no dashboard.', action)
                        self.review.say("That screen couldn't be opened: the dashboard could not be drawn. Try again.")
                        return
                    msg_id, is_media = opened[0], opened[1]
                if action == 'jobs' or action in JOB_TAPS:
                    from .telegram_ui import with_nav
                    tap = cq.get('_jobtap') or (self.job_tap(action, target, msg_id) if action in JOB_TAPS else {})
                    if 'ask' in tap:   # U-09: a long or paid job asks first; ← goes to Jobs
                        self._item_asked()   # from an item: it stays open until Yes, cancel or Keep running (r5)
                        text, buttons = self.job_cancel_question(target, tap['ask'])
                        self.show_navigation_panel(msg_id, text, with_nav(buttons, 'jobs:'), is_media)
                        self._answer_callback(cq['id'], 'Cancel this job?')
                        return
                    note = self.job_tap_note(tap, target)
                    text, buttons = self.jobs_view()
                    buttons = with_nav([row for row in buttons if row != [DONE_BUTTON]], self.back_for(msg_id, "jobs:"),
                                       extra=None)
                    self.show_navigation_panel(msg_id, note + text, buttons, is_media)
                    self._answer_callback(cq['id'], 'Updated')
                    return
                if action == 'rerender':
                    # One message per run (operator, 2026-10-25: a Re-render left the dashboard, a notice and a
                    # new failure card). The run's own card (the failure card, or the card tapped) says it is
                    # being re-rendered, and the progress card and its outcome then take over that message;
                    # a tap on the dashboard leaves the dashboard as the dashboard, redrawn.
                    from .telegram_state import put
                    run_id = self.db.resolve_run(target)
                    on_dashboard = bool(msg_id) and str(msg_id) == str(self.db.get_setting("telegram_dashboard_id") or "")
                    card = None if (on_dashboard or is_media or not msg_id) else msg_id
                    card = card or self.run_card_message(run_id)
                    if msg_id and not on_dashboard:
                        self._strip_buttons(msg_id)
                    reply = command_handler(action, target)
                    text = reply[0] if isinstance(reply, tuple) else (reply or "")
                    from_item = _ITEM_ACTION.get() is not None
                    told = getattr(text, "done", None)   # the handler's outcome (notifications.Outcome), not its words
                    if told is not None:
                        started = bool(told)
                    elif from_item:   # a handler that does not say: its item stays open (never lost)
                        started = False
                    else:   # the earlier chat's reading of a reply that does not say (origin/main)
                        started = "already" not in text.lower() and not text.startswith("🔁 That") and "Not" not in text[:12]
                    self._item_outcome(started, text)   # from an item: it stays open, saying why, when not started
                    if card and started:
                        put(self.db, "progress-reuse", run_id, str(card))
                        self.edit_message_text(card, text, buttons=[[DONE_BUTTON]])
                    elif text and from_item:
                        pass   # the item's page says why (and the toast)
                    elif text and clean_chat():
                        self.show_dashboard(text, [[DONE_BUTTON]])
                    elif text:
                        self.notify(text, buttons=[[DONE_BUTTON]], record_alert=False, transient=True, group="studio")
                    self._answer_callback(cq['id'], 'Re-render started' if started else 'Not started')
                    if on_dashboard and (started or not clean_chat()):   # a refusal is never drawn over
                        self.show_dashboard()
                    return
                if action in {'ccar', 'fetchimages', 'filmfind', 'caccounts', 'mfetch', 'cstat', 'ccov', 'cmusic', 'mreview', 'review', 'cdisc', 'cprop', 'uadd', 'tadd', 'edittext', 'mkeep', 'mdel', 'mnext', 'mreview', 'mlibrary'}:
                    refused = self._reference_refusal(command_handler, action, target)
                    if refused:   # rc86 A9: answered at once on the screen tapped; no job is started for it
                        self._answer_callback(cq['id'], 'That is no longer here')
                        text = f"🤔 That is no longer here.\n{html.escape(refused)}"
                        if not (msg_id and self.show_navigation_panel(msg_id, text, [[DONE_BUTTON]], is_media)):
                            self.notify(text, buttons=[[DONE_BUTTON]], record_alert=False, group="studio")
                        return
                    self._answer_callback(cq['id'], 'Working; you can keep using the bot')
                    revision = cq.get('_revision', self._panel_revisions.get(self._current_panel(msg_id), 0))
                    if action == 'fetchimages':
                        self.edit_message_any(msg_id, '🖼 Fetching images. You can keep using the bot.', is_media=is_media, buttons=[[DONE_BUTTON]])
                    elif action == 'filmfind':
                        self.edit_message_any(msg_id, '🎞 Searching the Internet Archive for openly licensed film. '
                                              'You can keep using the bot.', is_media=is_media, buttons=[[DONE_BUTTON]])
                    try:
                        self._run_panel_command(command_handler, action, target, msg_id, is_media, revision)
                    except ValueError as exc:
                        # "Already running" or "queue full": back to the screen this button was on, too.
                        up = screen_button(self._panel_origin.get(self._current_panel(msg_id))) if msg_id else None
                        self.show_navigation_panel(msg_id, html.escape(str(exc)),
                                                   [[{'text': 'Jobs', 'callback_data': 'jobs:'}], *([[up]] if up else []), [DONE_BUTTON]], is_media)
                    return
                if msg_id and action in DELETE_FIRST:
                    self.delete_message(msg_id)
                elif msg_id and action in ONE_SHOT and not (
                        action == "resend" and clean_chat() and msg_id == self.review.message()) and not (
                        self._is_dashboard(msg_id)):
                    # A card's decision is disabled before acting. The dashboard is never stripped (rc-dashfix): an
                    # item's action runs as a tap on it (_dispatch_in_dashboard), and a reply that is only a toast
                    # (Resend for review) left home with its text and no buttons (dev, 2026-12-07)
                    self._strip_buttons(msg_id)
                sending = None   # rc89: a Short being sent: its run, and the panel at its sending card
                if msg_id and action in SENDS_SHORT and ":" in target:
                    # rc89: said at once, with the button gone; the send and its answer can take minutes
                    from .posting_view import short_sending_screen
                    from .telegram_ui import nav
                    sending = self._short_sending(cq, target, msg_id, is_media, update.get("update_id"))
                    try:
                        said = self.show_navigation_panel(msg_id, short_sending_screen(self.db, target),
                                                          is_media=is_media,
                                                          buttons=nav(self.back_for(msg_id, f"{action}:{target}")))
                    except Exception as e:  # noqa: BLE001 - the tap's own action still runs, once
                        log.warning("The Short's sending card could not be shown: %s", _MASKER.mask(str(e)))
                        said = False
                    if not said:
                        self._strip_buttons(msg_id)
                try:
                    self.send_chat_action("typing")  # the native "typing…" while the screen is built
                    panel = [self, msg_id, is_media, False]
                    token = _PANEL.set(panel) if msg_id and action in PANEL_ACTIONS else None
                    if action == "edit" and ":" in target:
                        # A V2 card's Edit names its own delivery: only that card, at that revision, opens the form
                        # for it (an old card's Edit opened the replacement's form: TG G1 review, S1-9)
                        ref, _, cut = target.partition(":")
                        approval = self.db.get_approval(self.db.resolve_run(ref)) or {}
                        if (approval.get("revision") is None or f"{approval['revision']:x}" != cut
                                or approval.get("telegram_message_id") != msg_id
                                or approval.get("decision") != "pending"):
                            self._say_refusal(cq, CHANGED_REVIEW_TEXT)
                            return
                        target = f"{ref}@{approval['revision']}"
                    elif action == "edit" and msg_id and not clean_chat():
                        # An Edit drawn before cards named their revision (a card delivered before the upgrade): its
                        # card's buttons are redrawn for the current revision and the tap opens nothing (TG G1 F7)
                        self._requalify_review_controls(self.db.resolve_run(target), msg_id)
                        self._say_refusal(cq, "This card's buttons were from before an update and are redrawn now. "
                                              "Tap ✏️ Edit text again.")
                        return
                    try:
                        reply = command_handler(action, f"{target} {cq['from']['id']}" if action == "edit" else target)
                    finally:
                        if token is not None:
                            _PANEL.reset(token)
                    if token is not None and panel[3]:
                        reply = ''
                    self._item_reply(reply)   # an item's action: what its toast (or its page) says
                    if action in PROPOSAL_DECISIONS and clean_chat():
                        self._proposal_decided(cq, msg_id, is_media, reply, command_handler)
                        return
                    self._answer_callback(cq['id'], 'Request checked')
                    if sending:
                        from .telegram_ui import SCREENS, nav, with_nav
                        text, buttons = reply if isinstance(reply, tuple) else (
                            str(reply or "Done."), nav(self.answer_back(msg_id, f"{action}:{target}")))
                        if isinstance(reply, tuple) and action in SCREENS:
                            buttons = with_nav(buttons, self.back_for(msg_id, f"{action}:{target}"))
                        self._short_answered(sending, text, buttons)
                    elif isinstance(reply, tuple):
                        text, buttons = reply
                        from .telegram_ui import SCREENS, parent_of, with_nav
                        if action in SCREENS and action != "cdash":  # ← back where it came from and 🏠, on every screen
                            buttons = with_nav(buttons, self.back_for(msg_id, f"{action}:{target}"))
                        if msg_id and action not in DELETE_FIRST:
                            self.show_navigation_panel(msg_id, text, is_media=is_media, buttons=buttons)
                        else:
                            self.notify(text, buttons=buttons, record_alert=False, group="studio")
                    elif action == 'cdash' and msg_id:
                        from .control import dashboard_text_and_buttons
                        from .config import ASSETS_DIR
                        next_fn = getattr(self, 'next_run_func', lambda: None)
                        dash_text, dash_buttons = dashboard_text_and_buttons(self.db, next_fn(), assets_dir=ASSETS_DIR)
                        self.show_navigation_panel(msg_id, dash_text, is_media=is_media, buttons=dash_buttons)
                    elif action in NUDGE_REPLIES and clean_chat():
                        self._say_reply(cq, reply)   # a toast, or a dashboard line: never a message (design §6.1)
                    elif action in NUDGE_REPLIES:
                        if msg_id and action in NOTICE_ACTIONS and not self._is_dashboard(msg_id):
                            self.delete_message(msg_id)  # the notice that offered it (timed out, reminder)
                        if reply:
                            self.nudge(reply)
                    elif action in EDIT_IN_PLACE and msg_id:
                        if action == "rsn" and target.endswith(":other") and isinstance(reply, str) and (
                                self.db.get_approval(self.db.resolve_run(target.partition(":")[0])) or {}).get("decision") == "regenerate":
                            # Under Other only your words can say the script was the problem (2026-10-26).
                            reply = reply.replace(" [run ", "\n⏳ The new version waits for your words (up to "
                                                  f"{REGEN_DETAIL_SECONDS} s from Regenerate) before it decides "
                                                  "what to keep. [run ", 1)
                        self.edit_message_text(msg_id, reply, buttons=[[DONE_BUTTON]])
                        if action == "rsn":
                            self._settle_rejected_card(target.partition(":")[0], msg_id)
                    elif reply and action in ('imgok', 'mkeep', 'cov') and msg_id:
                        from .telegram_ui import nav   # a media screen keeps a way home (rc-dashfix round 2)
                        self.edit_message_any(msg_id, reply, is_media=is_media,
                                              buttons=nav(self.back_for(msg_id, f"{action}:{target}")))
                    elif action in DELETE_FIRST:
                        pass
                    elif reply:
                        from .telegram_ui import nav, parent_of
                        if msg_id and action in PANEL_ACTIONS:
                            self.show_navigation_panel(msg_id, reply, is_media=is_media, buttons=nav(self.back_for(msg_id, f"{action}:{target}")))
                        elif _ITEM_ACTION.get() is not None:   # an item's action: its answer in the dashboard
                            if _ITEM_ACTION.get()["done"] is not False:   # a refusal: the item's page says why
                                self.show_dashboard(reply, [[DONE_BUTTON]])
                        elif clean_chat() and msg_id and self._is_dashboard(msg_id):
                            # rc84 item 4: an action tapped on a screen answers on that screen, as the screens do,
                            # never as a message of its own under a panel still asking the question; ← goes back to
                            # the screen the question was asked from
                            self.show_navigation_panel(msg_id, reply, is_media=is_media,
                                                       buttons=nav(self.answer_back(msg_id, f"{action}:{target}")))
                        else:
                            self.notify(reply, buttons=[[DONE_BUTTON]], record_alert=False, group="studio")
                except Exception as e:
                    if _ITEM_ACTION.get() is not None:   # an item's action: the item stays open and says why
                        log.warning('The item action %s failed: %s', action, _MASKER.mask(str(e)))
                        self._item_outcome(False, f'it failed: {failure_words(e)[:150]}')
                        return
                    self._answer_callback(cq['id'], 'Failed')
                    if action in PANEL_ACTIONS:
                        log.warning('Navigation %s failed: %s', action, _MASKER.mask(str(e)))
                        if final_refusal(e):
                            # rc86 A9: a screen that refuses (its topic or set is gone, an empty or unknown
                            # reference) says so with the way home; Try again would be refused the same way
                            text, buttons = refusal_screen(e, tapped=True)
                        else:
                            label = {'ccov': 'Covers', 'cmusic': 'Music', 'mreview': 'music review'}.get(
                                action, 'this screen')
                            # fix round 3: a temporary refusal says why, with Try again
                            why = refusal_of(e)
                            text = f'⚠️ Could not open {label}. ' + (html.escape(why[:300]) if why else
                                                                     'Please try again.')
                            buttons = [[{'text': 'Try again', 'callback_data': f'{action}:{target}'}], [DONE_BUTTON]]
                        if not self.show_navigation_panel(msg_id, text, buttons, is_media):
                            self.notify(text, buttons=buttons, record_alert=False, group="studio")
                    else:
                        log.warning('The action %s failed: %s', action, _MASKER.mask(str(e)))
                        what = JOB_TITLES.get(action) or (screen_name(f"{action}:") or "That").split(" ", 1)[-1]
                        text = (refusal_screen(e, tapped=True)[0] if final_refusal(e) else
                                f'⚠️ {html.escape(what)} did not work: {html.escape(failure_words(e)[:300])}')
                        if sending:
                            from .telegram_ui import nav
                            self._short_answered(sending, text, nav(self.answer_back(msg_id, f"{action}:{target}")))
                        elif clean_chat() and msg_id and self._is_dashboard(msg_id):
                            # rc86 A10: an action refused on a screen answers on that screen, as its answer would
                            # (rc84 item 4), with a way on: it was left as it stood, and an Info item "That did not
                            # work" was filed. A photo action whose set is gone goes to Pictures, never back to it.
                            from .telegram_images import UnknownReference
                            from .telegram_ui import nav
                            photos = "cimages:" if action in PHOTO_SET_ACTIONS else None
                            back = photos if isinstance(e, UnknownReference) else (
                                self.answer_back(msg_id, f"{action}:{target}") or photos)   # never to itself (A11)
                            self.show_navigation_panel(msg_id, text, is_media=is_media, buttons=nav(back))
                        else:
                            self.notify(text, group="studio")
            return
        msg = update.get('message') or {}
        typed = (msg.get('text') or '').strip()
        user_id = str(msg.get('from', {}).get('id', ''))
        self._typed_id, self._typed_kept = msg.get('message_id'), None
        if (clean_chat() and typed and not typed.startswith('/') and command_handler is not None
                and (prompt := self.review.waiting_input(user_id))
                and self.review.typed(typed, command_handler, prompt, msg.get('reply_to_message'))):
            # The review panel asked for words (UI-01e, design §6.6): the next plain text, or a reply to the panel,
            # answers it; the message leaves once read and the panel shows the answer.
            kind = {"words": "rvtw", "edit": "rvte"}.get(prompt.get("face"), "rvtn")
            decided = f":{(self.db.get_approval(prompt['run']) or {}).get('decision') or ''}" if kind == "rvtw" else ""
            self._audit_typed(msg, f"{kind}:{self.db.run_key(prompt['run'])}{decided}")
            if self._typed_kept != msg.get('message_id'):   # rc92: words the review could not use stay in the chat
                self._delete_soon(msg.get('message_id'))
            return
        chat, user = (msg['chat']['id'], msg['from']['id'])
        wizard = self.image_wizard()
        state = wizard.load(chat, user)
        text = (msg.get('text') or '').strip()
        image = (msg.get('photo') or [None])[-1] or msg.get('document')
        upload_match = re.match(r'^/photos\s+(?:upload\s+(\S.*)|(\S+)\s+upload)\s*$', text, re.IGNORECASE)
        if upload_match:
            ref = upload_match.group(1) or upload_match.group(2)
            target = self._typed_panel() if clean_chat() else None
            if target:
                # The clean chat (design §6.2, §10.1 "Upload wizard step sent fresh -> D"): the wizard opens in
                # the dashboard, as the button path does; its screen is the wizard (the 30-min return home).
                panel = target[0]
                with self._panel_lock:
                    self._panel_screen[panel] = f"upload:{ref}"
            else:
                panel = self.notify('Preparing image upload…', record_alert=False, group="studio")
            self._audit_typed(msg, text, kind='command')   # rc86 A4: as every other command is written
            from .image_upload import TopicSwitch
            try:
                state = wizard.begin(chat, user, ref, panel)
                self.show_upload(state)
            except TopicSwitch as switch:   # QF-218: typed, as tapped: the open upload is never resumed for B
                self.show_navigation_panel(panel, *upload_switch_screen(switch))
            except ValueError as exc:
                self.show_navigation_panel(panel, html.escape(str(exc)), [[DONE_BUTTON]])
            if clean_chat() and msg.get('message_id'):
                self._delete_soon(msg['message_id'])   # read and answered in the dashboard: it leaves (§6.7)
            return
        if state and (image or (text and (not text.startswith('/')) and (not msg.get('reply_to_message')))):
            if image and state['stage'] == 'file':
                state['_navigation_revision'] = self._panel_revisions.get(self._current_panel(state['message_id']), 0)
                self.jobs.submit(self._background(), 'Receiving image', lambda: self.receive_guided_image(msg, image, state), lambda job, result: False, resource=f"guided-image:{chat}:{user}")
            elif image:
                if clean_chat() and msg.get('message_id'):   # answered in the upload panel: it leaves (UI-01d)
                    self._delete_soon(msg['message_id'])
                self.show_upload(state, 'The image was already received. Please answer the current prompt.')
            elif text:
                try:
                    state = wizard.answer(chat, user, text)
                    if msg.get('message_id'):
                        self._delete_soon(msg['message_id'])
                    if state['stage'] == 'complete':
                        self.show_navigation_panel(state['message_id'], 'Image saved. Review the set before use.', [[{'text': '🖼 Review the set', 'callback_data': f"review:{photo_topic_ref(state['topic'])}"}], [{'text': '← Topic pictures', 'callback_data': f"imagehelp:{photo_topic_ref(state['topic'])}"}], [DONE_BUTTON]])
                    else:
                        self.show_upload(state)
                except ValueError as exc:
                    from .image_upload import TopicSwitch
                    self.keep_words()   # rc92: a source or a licence it does not take is not typed again
                    if isinstance(exc, TopicSwitch):   # QF-218: not answered into the open upload
                        self.show_navigation_panel(state['message_id'], *upload_switch_screen(exc))
                    else:
                        self.show_upload(state, str(exc))
            return
        image_item = (msg.get('photo') or [None])[-1] or msg.get('document')
        image_caption = (msg.get('caption') or '').strip()
        # A photo sent with '/photos <topic> | source: … | licence: …' as its caption joins that topic's set
        if image_item and image_caption.split(' ', 1)[0].split('@')[0].lower() == '/photos' and '|' in image_caption:
            try:
                from . import config
                from .telegram_images import parse_caption, add_image
                ref, rights = parse_caption(image_caption.partition(' ')[2])
                content = self.download_image(image_item)
                topic_id = add_image(self.db, config.ASSETS_DIR, ref, rights, content, msg.get('from', {}).get('id'))
                self._upload_reply(msg, f'🖼 Image saved for <code>{html.escape(topic_id)}</code>. The set needs human review.', buttons=[[{'text': 'Review set', 'callback_data': f'review:{photo_topic_ref(topic_id)}'}], [DONE_BUTTON]], record_alert=False, group="studio")
            except Exception as exc:
                message = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                self._upload_reply(msg, f'⚠️ Image upload failed: {html.escape(message)}', buttons=[[DONE_BUTTON]], record_alert=False, group="studio")
            return
        photo_item = (msg.get('photo') or [None])[-1] or msg.get('document')
        photo_caption = (msg.get('caption') or '').strip()
        issue_waiting = bool(self._awaiting and self._awaiting[0] == 'issue' and self._awaiting[1] > time.time())
        if photo_item and clean_chat() and self.review.armed(user_id) and not photo_caption.startswith('/'):
            # The review panel asked for text (UI-01e, design §6.6): the photo leaves and the panel says so.
            self._delete_soon(msg.get('message_id'))
            self.review.typed_photo()
            return
        if photo_item and command_handler and not issue_waiting:
            caption = photo_caption
            word = caption.split(' ', 1)[0].split('@')[0].lower()
            if word == '/ask':
                question = caption.partition(' ')[2].strip()
                reply = command_handler('ask', question) if question else None
                note = ("\n\n<i>The screenshot itself isn't read: describe what it shows in the question, or send it "
                        "with /issue to report a problem.</i>")
                self.show_dashboard((reply if isinstance(reply, str) else "🔍 Add your question as the photo's caption: /ask &lt;question&gt;") + note,
                                    navigation_buttons(None), fresh=True)
                self._leave_unanswered(msg, hint=False)   # read and answered: the photo leaves (UI-01d)
                return
            if (clean_chat() and not caption and self._awaiting and self._awaiting[1] > time.time()
                    and not (msg.get('video') or msg.get('document'))):
                self._leave_unanswered(msg)   # "That was a photo; type the text instead." (UI-01d)
                return
            if word not in {'/photos', '/footage', '/issue'} and not (msg.get('video') or msg.get('document')):
                if caption:
                    self.keep_words()   # rc92: with the words typed for it
                self.answer_typed("📎 <b>Photo received</b>, but its caption doesn't say what to do with it.\n\n"
                                    "• Report a problem: caption <code>/issue what is wrong</code>\n"
                                    "• Ask about it: caption <code>/ask your question</code>\n"
                                    "• Add it to a topic: Pictures → Photo sets → the topic → Upload my image", navigation_buttons(None))
                if not caption:
                    self._leave_unanswered(msg, hint=False)   # the dashboard says what to do; the photo leaves
                return
        doc_or_vid = msg.get('video') or msg.get('document')
        caption = (msg.get('caption') or '').strip()
        if doc_or_vid and caption.split(' ',1)[0].split('@')[0].lower() == '/footage':
            _, _, args = caption[1:].partition(' ')
            parts = [s.strip() for s in args.split('|')]
            topic_ref = parts[0]
            rights = {}
            for part in parts[1:]:
                key, _, value = part.partition(':')
                key = key.strip().lower().replace('license', 'licence')
                if key in ('source', 'licence', 'licence_url', 'author', 'shows') and value.strip():
                    rights[key] = value.strip()
            # Every outcome is said (it failed silently: an unknown topic, a clip over Telegram's 20 MB, a bare
            # caption: review of 2026-10-25).
            if not topic_ref:
                self._upload_reply(msg, f"🎞 Say which topic the clip is for: <code>{html.escape(FORM)}</code>", group="studio")
                return
            if (doc_or_vid.get('file_size') or 0) > FOOTAGE_MAX_BYTES:
                self._upload_reply(msg, f"🎞 That clip is {doc_or_vid['file_size'] / 1048576:.0f} MB; a bot can receive up to "
                                   f"{FOOTAGE_MAX_BYTES // 1048576} MB. Trim or compress it and send it again.", group="studio")
                return
            if topic_ref:
                try:
                    file_id = doc_or_vid.get('file_id')
                    file_info = self._api('getFile', data={'file_id': file_id})
                    file_path = file_info.get('file_path')
                    if file_path:
                        from . import config
                        from . import footage
                        from .telegram_images import topic_for
                        # The topic as the caption names it: its ID (the copied caption carries it, so it stays the
                        # same topic when the list is renumbered: TG-G3 review), or a number typed from the
                        # current list. A topic needs no photo set to take a clip.
                        topic = topic_for(self.db, topic_ref)
                        footage_dir = Path(config.ASSETS_DIR) / topic['id'] / 'footage'
                        staging = footage_dir / footage.UPLOADS
                        staging.mkdir(parents=True, exist_ok=True)
                        content = self.download_image(doc_or_vid)
                        import tempfile, subprocess
                        with tempfile.NamedTemporaryFile(suffix=".upload", delete=False, dir=staging) as staged:
                            staged.write(content)
                            staged_path = Path(staged.name)
                        try:
                            check = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(staged_path)], capture_output=True, timeout=20)
                            if check.returncode or b"video" not in check.stdout:
                                raise ValueError("Upload is not a readable video")
                            cand = {'provider': 'curated', 'title': 'Telegram Curated Clip',
                                    'artist': rights.get('author') or 'unknown',
                                    'license': rights.get('licence', 'unverified'),
                                    'source_url': rights.get('source', ''),
                                    'license_url': rights.get('licence_url', ''),
                                    # rc92: only the operator's own word makes a clip real; else it is labelled
                                    'shows': 'real' if rights.get('shows', '').lower() == 'real' else 'reconstruction',
                                    'uploaded_by': f"telegram:{msg.get('from', {}).get('id', '')}"}
                            status, token = footage.save_upload(footage_dir, staged_path, cand)
                        finally:
                            staged_path.unlink(missing_ok=True)
                        missing = [k for k in ('source', 'licence', 'licence_url') if k not in rights]
                        note = '' if not missing else f"\n⚠️ No {', '.join(missing)} given, so no video with it can go out. Resend with <code>/footage topic | source: URL | licence: CC BY 4.0 | licence_url: URL | author: Name</code>."
                        refused = footage.clip_licence_problem(cand)
                        if refused and not missing:
                            note += (f"\n⚠️ It will not be used: {html.escape(refused)}. Resend it with its licence, "
                                     "its licence_url and <code>| author: Name</code>.")
                        if cand['shows'] != 'real':
                            note += ("\nIt is shown with the word RECONSTRUCTION. If it films the real "
                                     "thing, resend it with <code>| shows: real</code>.")
                        name = f"#{topic['serial']} · {html.escape(topic['title'])}"
                        said = {"saved": f"✅ Video clip saved for <b>{name}</b>.",
                                "replaced": f"✅ Video clip saved for <b>{name}</b>. It replaced the topic's earlier clip.",
                                "unchanged": f"ℹ️ <b>{name}</b> already has this clip with these rights; nothing changed.",
                                }[status]
                        from .telegram_images import topic_callback
                        undo_cb = topic_callback("footundo", topic["id"], "@" + str(token))
                        undo = [[{"text": "↩️ Undo upload", "callback_data": undo_cb}]] if token else None
                        self._upload_reply(msg, said + note, group="studio", buttons=undo)
                    else:
                        self._upload_reply(msg, "🎞 Telegram didn't hand the clip over (no file path). Send it again.", group="studio")
                except Exception as exc:
                    log.exception('Direct video download from Telegram failed')
                    reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                    self._upload_reply(msg, f"🎞 The clip wasn't saved: {html.escape(reason[:300])}", group="studio")
            return
        photos = msg.get('photo')
        media_item = (photos[-1] if photos else None) or msg.get('document') or msg.get('video') or msg.get('audio') or msg.get('voice')
        caption = (msg.get('caption') or '').strip()
        waiting_issue = bool(media_item and self._awaiting and self._awaiting[0] == 'issue' and self._awaiting[1] > time.time()
                             and not caption.startswith('/'))
        photo_source = None   # the run the bare /issue prompt was about, if it was replied to a card
        if waiting_issue:
            photo_source = self._awaiting[2] if len(self._awaiting) > 2 else None
            self._awaiting = None
            caption = '/issue ' + (caption or 'See the attached screenshot.')
        if media_item and caption.split(' ',1)[0].split('@')[0].lower() == '/issue':
            command, _, critique_text = caption[1:].partition(' ')
            command = 'issue'
            try:
                file_id = media_item.get('file_id')
                file_info = self._api('getFile', data={'file_id': file_id})
                file_path = file_info.get('file_path', '')
                if file_path:
                    from . import config as _config
                    evidence_dir = _config.ISSUES_DIR / 'evidence'
                    evidence_dir.mkdir(parents=True, exist_ok=True)
                    ext = Path(file_path).suffix or '.jpg'
                    from uuid import uuid4
                    dest = evidence_dir / f"evidence_{uuid4().hex}{ext}"
                    content = self.download_image(media_item)
                    staged = dest.with_suffix(dest.suffix + ".tmp")
                    try:
                        staged.write_bytes(content)
                        staged.replace(dest)
                    finally:
                        staged.unlink(missing_ok=True)
                    critique_text = self._issue_reply(critique_text, msg.get('reply_to_message'), msg.get('quote'),
                                                      run=None if msg.get('reply_to_message') else photo_source)
                    args_with_ev = f'{critique_text} --evidence {dest}'
                    if command_handler:
                        reply = command_handler(command, args_with_ev)
                        self.show_dashboard(reply if isinstance(reply, str) else reply[0], navigation_buttons(None), fresh=True)
                        self._delete_soon(msg.get('message_id'))
            except Exception as e:
                log.exception('Evidence upload for /issue failed')
                self.show_dashboard('⚠️ The evidence for your report could not be saved. '
                                    + html.escape(failure_words(e)[:300]), navigation_buttons(None), fresh=True)
            return
        text = (msg.get('text') or '').strip()
        reply_to = msg.get('reply_to_message')
        if not text or command_handler is None:
            if command_handler is not None:
                self._leave_unanswered(msg)
            return
        chat_id = str(msg.get('chat', {}).get('id', ''))
        username = str(msg.get('from', {}).get('username', '') or msg.get('from', {}).get('first_name', ''))
        remembered = None   # the run a bare /issue was about: only for the message that answers that prompt
        own_time_of = None if text.startswith('/') else self._own_time_wait(reply_to)
        if not text.startswith('/') and not reply_to and own_time_of is None:
            from .review_panel import INPUT
            with self._panel_lock:
                waiting = self._awaiting
                if waiting and waiting[0] != INPUT:
                    self._awaiting = None
                    if waiting[1] > time.time():
                        text = f'/{waiting[0]} {text}'
                        remembered = waiting[2] if waiting[0] == 'issue' and len(waiting) > 2 else None
        if text.startswith('/'):
            command, _, args = text[1:].partition(' ')
            command, _, addressed = command.partition('@')
            command = command.lower()
            if self._for_another_bot(addressed):
                # rc86 A19: "/pause@some_other_bot" is another bot's command: not run, not answered, not deleted
                log.info('Ignoring /%s addressed to @%s.', command[:40], addressed[:40])
                return
            report = command == 'issue' and bool(self._awaiting) and self._awaiting[0] == 'issue'
            if args.strip() or command not in {'ask', 'issue'}:   # those two, bare, take the wait over and say so
                self._passed_by(command, user_id, state)
            if not (command in {'ask', 'issue'} and not args.strip()) and not report:
                # rc86 A20: another command ends a bare /ask or /issue's wait for text. Not an explicit
                # "/issue <text>" while a bare /issue waits: it is a report of its own, and the prompt stays open
                # for its answer (TG G1 round 3, F1; fix round 1, R4)
                self._end_typed_wait()
            if command in {'ask', 'issue'} and not args.strip():
                # Help can only send the bare command: the next message is the question or report.
                if clean_chat() and self.review.armed():
                    self.review.cancelled_by(command)   # one input at a time: the review panel says so
                source = None
                if command == 'issue' and (reply_to or msg.get('quote')):
                    try:   # the run it was sent about, as it was then: the next message carries it
                        source = self._issue_source(reply_to, msg.get('quote'))
                    except self.IssueSourceConflict as conflict:
                        self.notify(html.escape(str(conflict)), record_alert=False, transient=True, group="studio")
                        return
                with self._panel_lock:
                    deadline = time.time() + 600
                    self._awaiting = (command, deadline, source) if source else (command, deadline)
            elif command == 'issue' and args.strip() and (reply_to or msg.get('quote') or remembered):
                # An explicit /issue <text> takes only its own reply or quote; the remembered source belongs to the
                # message that answered the bare /issue prompt (remembered is set only then).
                try:
                    args = self._issue_reply(args, reply_to, msg.get('quote'),
                                             run=None if (reply_to or msg.get('quote')) else remembered)
                except self.IssueSourceConflict as conflict:
                    self.notify(html.escape(str(conflict)), record_alert=False, transient=True, group="studio")
                    return
            audit_payload = text
        elif own_time_of is not None:   # rc93: the day and time a post is to go out (src/own_time.py)
            command, args = 'v2.timeat', f'{own_time_of}:{text}'
            audit_payload = f'v2.timeat:{own_time_of}:{text[:80]}'
        elif (fb_edit := self._fb_text_edit(reply_to)):
            # QF-151: the new text of the Facebook text post whose ✏️ Edit text is open (src/fb_text_post.py)
            command = 'fbtextset'
            args = f'{fb_edit} {text}'
            audit_payload = f'/fbtextset {text[:80]}'
        elif (edit_key := self._open_edit_for(text, user_id, reply_to)):
            command = 'edittext'
            marker = self._EDIT_MARKER.match(text)
            body = text[marker.end():].lstrip() if marker else text
            args = f'{edit_key} {body}'
            audit_payload = f'/edittext {text[:80]}'
        elif self._EDIT_MARKER.search((reply_to or {}).get('text') or text):
            self.keep_words()
            self.answer_typed("✏️ That page no longer waits for your text, so nothing was changed. Your words stay "
                              "here: open Edit text again and send them there.")
            return
        elif reply_to and (short_key := re.search('\\[Short (\\d+)\\]', reply_to.get('text') or '')):
            # The YouTube Short's link, replied to its check screen (posting_view.short_check_screen): "It's on
            # YouTube" with its link; a link that is not a YouTube address is refused there
            command = 'shlive'
            args = f'{short_key.group(1)} ' + next((w for w in text.split() if '://' in w), text.split()[0])
            audit_payload = f'/shlive {text[:80]}'
        elif reply_to and re.search('\\[run (\\d+)\\]', reply_to.get('text') or '') and (
                (reply_to.get('text') or '').startswith(('📝', '✅ Reason')) or
                any(marker in (reply_to.get('text') or '') for marker in ('Why regenerate?', 'Why reject?', '✅ Reason:'))):
            # A reason card: the old separate message, or the decided review card that now carries it.
            command = 'whytext'
            args = re.search('\\[run (\\d+)\\]', reply_to['text']).group(1) + ' ' + text
            audit_payload = f'/whytext {text[:80]}'
        elif clean_chat() and self.review.reason_note(text, reply_to):
            # rc86 A5: words typed, or replied to the review panel, while its reason step is open are that decision's
            # note (they were deleted with "Type a command, or use the buttons."; a reply became an /ask question)
            self._audit_typed(msg, f"rvtn:{self.db.run_key(self.review.view().get('run'))}")
            self._delete_soon(msg.get('message_id'))
            return
        elif reply_to:
            parent_text = (reply_to.get('text') or reply_to.get('caption') or '').strip()
            run_ref = self._replied_run_key(reply_to)
            command = 'ask'
            args = f'{text}\n\n[Context from replied message]: {parent_text[:1800]}'
            if run_ref:
                args = f'run {run_ref} {args}'
            audit_payload = f'/ask (reply) {text}'
        else:
            self._leave_unanswered(msg)   # plain text that answers nothing
            return
        try:
            self.db.record_audit_event(user_id=user_id, username=username, chat_id=chat_id, event_type='command', payload=audit_payload, status='allowed')
        except Exception as ea:
            log.debug('Could not record command audit: %s', ea)
        if text.startswith('/'):
            from .telegram_commands import ALIASES, menu, normalise_command
            public = {entry["command"] for entry in menu()} | set(ALIASES)
            if command not in public:
                self.keep_words()
                self.answer_typed(f"🤔 I don't know <code>/{html.escape(command[:40])}</code>. Nothing was done. Help "
                                  "lists every command.",
                                  [[{"text": "❓ Help", "callback_data": "chelp:Everyday"}], [DONE_BUTTON]])
                return
            command, args = normalise_command(command, args)  # an older name or a subcommand, as the handler knows it
            if command == 'filmreal':   # who said a film is real goes into its record (archive_film.decide)
                args = f"{args} by:telegram:{(msg.get('from') or {}).get('id', '')}"
        if command in {'start', 'dashboard'}:
            # Always a new panel at the bottom: after Telegram's "Clear history" the old one is no longer
            # visible to the operator, and editing it would leave an empty chat (and its START button) again.
            # Telegram can send /start and /dashboard together: one panel answers both.
            with self._panel_lock:
                repeat = time.monotonic() - self._last_opened < 5
                if not repeat:
                    self._last_opened = time.monotonic()
            if not repeat and clean_chat():
                # The recovery after a Telegram "Clear history" too: the layout is posted again in order, the
                # old copies deleted (design §5.3, §6.7).
                self.layout.rebuild(urgent=True)
                if not self.db.get_setting("telegram_dashboard_id"):
                    self.show_dashboard()
            elif not repeat:
                self.show_dashboard(fresh=True)
            if msg.get('message_id'):
                self._delete_soon(msg['message_id'])  # after the panel exists, so the chat is never empty
            return
        if command == 'clear':
            cmd_mid = msg.get('message_id')
            self.send_chat_action('typing')
            if cmd_mid:
                self.delete_message(cmd_mid)
            depth = 500
            arg_clean = args.strip().lower()
            if arg_clean.isdigit():
                depth = min(1000, max(50, int(arg_clean)))
            elif arg_clean in ('all', 'full', 'max', 'entire'):
                depth = 1000
            self.clear_chat(below=cmd_mid, depth=depth)
            self._tidy_words()
            from .control import dashboard_text_and_buttons
            from .config import ASSETS_DIR
            next_fn = getattr(self, 'next_run_func', lambda: None)
            dash_text, dash_buttons = dashboard_text_and_buttons(self.db, next_fn(), assets_dir=ASSETS_DIR)
            if clean_chat():
                self.layout.rebuild(urgent=True)
                self.show_dashboard(dash_text, dash_buttons)
                return
            self.show_dashboard(dash_text, dash_buttons, fresh=True)
            return
        if command == 'progress' and self.bring_progress_down():
            if msg.get('message_id'):
                self._delete_soon(msg['message_id'])
            return
        if command == 'jobs':
            if msg.get('message_id'):
                self._delete_soon(msg['message_id'])
            text, buttons = self.jobs_view()
            self.answer_typed(text, buttons)
            return
        if command == 'images':
            verb, _, ref = args.partition(' ')
            if verb == 'fetch':
                command, args = ('fetchimages', ref)
        if command == 'music' and args.startswith('fetch '):
            command, args = ('mfetch', args.partition(' ')[2])
        refused = None if command in NUDGE_REPLIES else self._reference_refusal(command_handler, command, args)
        if refused:   # rc86 A9: a mistyped topic or set number is answered at once; no job is started for it
            self.keep_words()   # rc92: to be sent again, put right
            self.answer_typed(f"🤔 {html.escape(refused)}\nNothing was done.")
            return
        own = not text.startswith('/') and command in ('edittext', 'fbtextset', 'shlive')
        if own or command in SLOW_COMMANDS:   # answered later, by a job: it leaves then, unless it was refused (rc92)
            command_handler = self._settling_words(command_handler, self.keep_words(), own)
        elif command in NUDGE_REPLIES:   # the same, at once
            command_handler = self._settling_words(command_handler, self.keep_words(), False)
        if command in NUDGE_REPLIES:
            # Details for a reason card: acknowledged by a nudge; a rejected run's card has done its job.
            try:
                reply = command_handler(command, args.strip())
            except Exception as e:
                log.warning("Command /%s failed: %s", command, _MASKER.mask(str(e)))
                reply = refusal_screen(e)[0]
            if command == 'whytext' and reply_to and reply_to.get('message_id'):
                self._settle_rejected_card(args.split(' ', 1)[0], reply_to['message_id'], now=True)
            if isinstance(reply, tuple):  # a refusal with buttons (an unrequeueable topic) still says why
                reply = reply[0]
            if isinstance(reply, str) and reply and clean_chat():
                self.answer_typed(reply)   # a typed reply is a dashboard line (design §10.1)
            elif isinstance(reply, str) and reply:
                self.nudge(reply)
            return
        from .telegram_ui import typed_callback
        target = self._typed_panel(typed_callback(command, args))
        if command in SLOW_COMMANDS:
            self.send_chat_action('typing')
            if target:
                self._run_panel_command(command_handler, command, args.strip(), target[0], False, target[2], late=True)
            else:
                self.start_operator_job(JOB_TITLES.get(command, command.replace('_',' ').capitalize()), lambda: command_handler(command, args.strip()), resource=f'{command}:{args.strip()}')
        else:
            self._run_command(command_handler, command, args.strip(), target)
            if msg.get('message_id') and self._typed_kept != msg['message_id']:
                self._delete_soon(msg['message_id'])   # answered; one that was refused stays (rc92)

    _workers = None
    _cleanup = None

    UNANSWERED = ("🤔 I can't use that, so nothing was done. Your words stay here.\nType a command, or use the buttons. "
                  "Help lists every command.")
    PHOTO_FOR_TEXT = "That was a photo; type the text instead."
    MEDIA_FOR_TEXT = "That wasn't text; type it instead."

    def _upload_reply(self, msg: dict[str, Any], text: str, **notify: Any) -> None:
        """The answer to an upload (/photos caption, /footage): the clean chat (UI-01d, design §6.6, §10.1) draws
        it in the dashboard, under the upload, which leaves once it was taken; rc92: a refused one stays, with the
        caption typed for it. The earlier chat sends the answer as before."""
        if not clean_chat():
            group = notify.pop("group", "studio")
            self.notify(text, group=group, **notify)
            return
        taken = text.startswith(("🖼 Image saved", "✅", "ℹ️"))
        if not taken:
            self.keep_words(msg.get("message_id"))
        self.answer_typed(text, navigation_buttons(notify.get("buttons")))
        if taken and msg.get('message_id'):
            self._delete_soon(msg['message_id'])

    def _replied_run_key(self, message: dict[str, Any]) -> str | None:
        """Identify the quoted view even after the shared review message has been edited to show another run."""
        from .notifications import plain
        from .review_panel import DECISION_CONTROLS
        from .telegram_state import decode, get
        caption = plain(message.get('caption') or '')
        panel = caption.startswith('🎬 Review ')
        actions = {'approve', 'reject', 'regen', 'cprog', 'resend'} | V2_ONLY_ACTIONS
        if panel:
            named = re.search(r'^Run #([0-9]+) · ', caption, re.M)
            if named:
                return named[1]
            # Older review captions only identify the run in their own controls. Pager arrows identify a neighbour.
            actions |= DECISION_CONTROLS | {'rvb', 'rvt', 'rvi', 'rvx'}
        targets = set()
        for row in (message.get('reply_markup') or {}).get('inline_keyboard', []):
            for button in row:
                action, _, target = decode(self.db, button.get('callback_data', '')).partition(':')
                if target and action in actions:
                    targets.add(target.partition(':')[0])
        if len(targets) == 1:
            return targets.pop()
        if panel:
            view = self.review.view()
            if self.review.message() != message.get('message_id') or caption != plain(self.review.face(view)[0]):
                return None
        run = get(self.db, 'message-run', f"{self.chat_id}:{message.get('message_id')}")
        return self.db.run_key(run) if run else None

    class IssueSourceConflict(ValueError):
        """The replied message and the quoted words name different runs: the operator says which."""

    def _issue_source(self, message: dict[str, Any] | None, quote: dict[str, Any] | None = None) -> str | None:
        """The run an /issue is about: the one its selected quote names (Telegram keeps the words quoted even when
        the shared review message now shows another run), else the replied message's. Raises IssueSourceConflict
        when both name a run and they differ."""
        from .notifications import plain
        quoted = re.search(r'(?:^|\n)Run #([0-9]+) · ', plain((quote or {}).get('text') or ''))
        replied = self._replied_run_key(message) if message else None
        if quoted and replied and quoted[1] != str(replied):
            raise self.IssueSourceConflict(
                f"Your quote names run #{quoted[1]}, but that message now shows run #{replied}. Send "
                f"/issue run {quoted[1]} (or run {replied}) and what you saw.")
        return quoted[1] if quoted else replied

    def _issue_reply(self, text: str, message: dict[str, Any] | None, quote: dict[str, Any] | None = None,
                     run: str | None = None) -> str:
        if not message and not quote and not run:
            return text.strip()
        run = run or self._issue_source(message, quote)
        message = message or {}
        quoted = ((quote or {}).get('text') or message.get('text') or message.get('caption') or '').strip()
        body = (f'run {run} ' if run and not re.match(r'run\s+\S+', text.strip(), re.I) else '') + text.strip()
        return body + (f'\n\n[Replied card]: {quoted[:1200]}' if quoted else '')

    def _leave_unanswered(self, msg: dict[str, Any], hint: bool = True, stale: bool = False) -> None:
        """The clean chat (UI-01d, design §6.6): a message the bot has no use for (plain text that answers nothing, a
        sticker, a photo nothing asked for, one sent while the bot was off) is answered in the navigator. rc92: one with
        words in it stays in the chat (keep_words), so nothing typed is lost; one without is deleted once read."""
        if not clean_chat() or not msg.get('message_id'):
            return
        if not self._authorized(msg.get('from', {}).get('id', ''), msg.get('chat', {}).get('id', '')):
            return
        if msg.get("text") or (msg.get("caption") and hint):
            self.keep_words(msg["message_id"])
        else:
            self._delete_soon(msg['message_id'])
        if stale:   # it was not acted on: said in the dashboard, so it never looks handled
            self._stale_dropped = getattr(self, "_stale_dropped", 0) + 1
            n = self._stale_dropped
            text = (f"⌛ {n} message{'s' if n != 1 else ''} sent while the bot was off "
                    f"{'were' if n != 1 else 'was'} not acted on; send {'them' if n != 1 else 'it'} again.")
            from . import notifications as notes
            said = str(msg.get("text") or msg.get("caption") or "a picture or file").strip()
            # rc92: which one, on the pinned card too: the dashboard's line is gone with the next page
            notes.say(self.notify, "⌛ <b>Not done: send it again</b>\n\nYou sent this while the bot was off:\n"
                      f"<i>{html.escape(said[:300])}</i>", group="info", key="typed-while-off")
        elif not hint:
            return
        else:
            media = any(msg.get(k) for k in ('photo', 'document', 'video', 'audio', 'voice', 'sticker', 'animation'))
            if media and self.review.armed(str(msg.get('from', {}).get('id', ''))):
                self.review.typed_photo()   # the review panel asked for text: it says so (design §6.6)
                return
            waiting = self._awaiting
            armed = waiting and waiting[1] > time.time()
            text = (self.PHOTO_FOR_TEXT if media and armed and msg.get('photo') else self.MEDIA_FOR_TEXT if media and armed
                    else self.UNANSWERED)
        try:
            self.answer_typed(text, [[{"text": "❓ Help", "callback_data": "chelp:Everyday"}], [DONE_BUTTON]])
        except Exception as e:  # noqa: BLE001 - the words stay either way
            log.debug("Dashboard hint not drawn: %s", e)

    def _delete_soon(self, message_id) -> None:
        """Removes a message off the reply path: what the operator sees next does not wait for it."""
        if not message_id:
            return
        import concurrent.futures
        with self._panel_lock:
            if self._cleanup is None:
                self._cleanup = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="tg-cleanup")
            self._cleanup.submit(self.delete_message, message_id)

    def _background(self):
        import concurrent.futures
        with self._panel_lock:
            if self._workers is None:
                self._workers = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="tg-command")
            return self._workers

    @staticmethod
    def _reference_refusal(command_handler, command: str, args: str) -> str | None:
        """rc86 A9: why the handler would refuse `command` for the topic or photo set it names (its own check,
        control.reference_refusal), asked before a job is started for it. None when it can go ahead."""
        check = getattr(command_handler, "reference_refusal", None)
        try:
            return check(command, args) if check else None
        except Exception as e:  # noqa: BLE001 - fix round 1, R8: the check never costs the operator the answer
            # A refusal the check raised instead of returning ("Ambiguous topic ID") is the answer itself. Anything
            # else is the check's own failure: the command goes ahead and says what it finds, as before the check
            words = refusal_of(e)
            if not words:
                log.warning("The check before /%s did not run: %s: %s", command, type(e).__name__,
                            _MASKER.mask(str(e)))
            return words or None

    def _run_command(self, command_handler: Callable[[str, str], str], command: str, args: str, target=None,
                     retry: tuple | None = None) -> None:
        """Runs a command in the panel `target` (or as a notice). `retry` (label, callback): a screen that failed in
        the panel says "Could not open <label>. Try again." with Try again, never leaving "Working…" (QF-206)."""
        if command in {"fetchimages", "mfetch", "filmfind"}:
            if command == "fetchimages":   # typed or tapped, one topic is one job (TG-G4 review S2-2)
                from .telegram_images import canonical_ref
                args = canonical_ref(self.db, args.strip())
            if target:
                self._run_panel_command(command_handler, command, args, target[0], False, target[2], late=True)
            else:
                self.start_operator_job(JOB_TITLES.get(command, "Working"),
                    lambda: command_handler(command, args), resource=f"{command}:{args}")
            return
        panel = [self, target[0], target[1], False, target[2]] if target else None
        token = _PANEL.set(panel) if panel else None
        try:
            reply = command_handler(command, args)
        except Exception as e:
            log.warning("Command /%s failed: %s", command, _MASKER.mask(str(e)))
            # rc86 A9: what went wrong in plain words; never the handler's own name for the command typed (/images
            # for /photos) nor the exception's text. A refusal is not offered a Try again; a temporary one is, with
            # its sentence (fix round 3)
            reply = refusal_screen(e)[0]
            if not retry and final_refusal(e) and clean_chat() and self._typed_id is not None:
                # rc92: a typed command that is refused stays, to be sent again put right, its answer under it
                if token is not None:
                    _PANEL.reset(token)
                    token = None
                self.keep_words()
                from .telegram_ui import SCREENS, parent_of
                self.answer_typed(f"{reply}\nNothing was done.", navigation_buttons(
                    [[DONE_BUTTON]], parent_of(command) if command in SCREENS else None))
                return
            if target and retry and not final_refusal(e):
                why = refusal_of(e)
                reply = (f"⚠️ Could not open {html.escape(retry[0])}. "
                         + (html.escape(why[:300]) if why else "Try again."),
                         [[{"text": "Try again", "callback_data": retry[1]}]])
        finally:
            if token is not None:
                _PANEL.reset(token)
        if panel and panel[3]:
            return  # the command drew its own screen in the panel
        if reply is None:
            return  # a job the command started owns the panel now
        text, buttons = reply if isinstance(reply, tuple) else (reply, [[DONE_BUTTON]])
        if not retry and clean_chat() and self._typed_id is not None and self._refuses(command, args, text):
            self.keep_words()   # rc92: refused in words: it stays too, its answer under it
        from .telegram_ui import SCREENS, parent_of
        parent = parent_of(command) if command in SCREENS and command not in ("dashboard", "cdash") else None
        if command == "analytics" and args.strip():  # a typed sub-screen goes back to the overview, not Status
            parent = "canalytics:"
        if target:
            if not self.update_navigation_target(target, text or "✅ Done.", navigation_buttons(buttons, parent)):
                self.show_dashboard(text or "✅ Done.", navigation_buttons(buttons, parent), fresh=True)
        elif text:
            self.notify(text, buttons=buttons, record_alert=False, group="studio")

    def back_for(self, message_id, callback):
        """Where ← goes from `callback` shown in this panel: the screen it was opened from, else its parent."""
        from .telegram_ui import came_from, from_item_screen
        mid = self._current_panel(message_id) if message_id else None
        trail = self._panel_trail.get(mid, []) if message_id else []
        opened = self._panel_note.get(mid) if message_id else None
        if opened and from_item_screen(trail, opened["trail"], callback):
            return f"n:{opened['item']}"   # rc84 item 2: Details opened from a notification goes back to it
        return came_from(trail, callback)

    def answer_back(self, message_id, drawn: str | None = None) -> str | None:
        """Where ← goes from an action's answer drawn in this panel: the last screen of its path that only shows
        something (telegram_ui.answered_from): the episode a Post now was asked on, never the question again, nor
        the screen `drawn` itself."""
        from .telegram_ui import answered_from
        return answered_from(self._panel_trail.get(self._current_panel(message_id), []) if message_id else [], drawn)

    def _run_panel_command(self, handler, action, target, message_id, is_media, revision, late=False):
        if action == "fetchimages":   # the job is keyed by the topic, not by how it was named (TG-G4 review S2-2)
            from .telegram_images import canonical_ref
            target = canonical_ref(self.db, target)

        def work():
            panel = [self, self._current_panel(message_id), is_media, False, revision]
            token = _PANEL.set(panel)
            try:
                result = handler(action, target)
                return None if panel[3] else result
            finally:
                _PANEL.reset(token)
        return self.start_operator_job(JOB_TITLES.get(action, action.replace("_", " ").capitalize()),
            work, resource=f"{action}:{target}", navigation=(message_id, is_media, revision), late=late)

    def wait_for_decision(self, run_id: str, timeout_seconds: Optional[int] = None, poll_interval: int = 5,
                          reminder_after: int = 1800, window: Optional[Callable[[], int]] = None,
                          hand_off_at: float | None = None) -> str:
        """Returns 'approved', 'rejected', 'regenerate', or 'timeout'. Never auto-approves. One reminder
        after `reminder_after` seconds when the window is long enough; on timeout, a Resend button.
        'timeout' is this wait's outcome, never a decision (QF-70): the review stays pending and goes stale
        (db.mark_review_stale), its render kept and its topic queued; a wait on a review already stale returns
        'timeout' at once (a resumed wait never opens a new window on a card nobody re-sent).
        The wait keeps the card's own window (QF-70 review 1): a wait resumed after a restart ends when the card it
        follows closes (approvals.expires_at, which taps are checked against), and its reminder comes at the card's
        own reminder time; it never opens a fresh window from the restart. `hand_off_at` (epoch seconds): the
        production worker gives the wait to the daemon then if the review is still undecided (HANDED_OFF), so the
        daily run that needs the worker's run lock is never skipped by an open review (operator, 2026-11-16)."""
        timeout_seconds = timeout_seconds or APPROVAL_TIMEOUT_SECONDS
        stale = getattr(self.db, "review_stale", None)
        if callable(stale) and stale(run_id):
            decided = (self.db.get_approval(run_id) or {}).get("decision")
            return decided if decided in DECISIONS else "timeout"
        with self.db._conn() as conn:
            # A review an Undo reopened keeps the time the Undo gave it (UI-02); any other is narrowed to this wait
            conn.execute("UPDATE approvals SET expires_at=CASE WHEN decided_by='undone' THEN MAX(COALESCE(expires_at,0),?) "
                         "ELSE MIN(COALESCE(expires_at,?),?) END WHERE run_id=?",
                         (time.time()+timeout_seconds, time.time()+timeout_seconds, time.time()+timeout_seconds, run_id))
        log.info("Awaiting human decision for %s (timeout %ss)...", run_id, timeout_seconds)
        started = time.monotonic()
        deadline = started + timeout_seconds
        reminded = timeout_seconds < reminder_after + 600  # no reminder for a short window
        card = self.db.get_approval(run_id) or {}
        if card.get("decided_by") != "undone":   # an Undo's own time is followed below, as before
            try:   # the card closes when its expires_at says (a resumed wait: the card delivered before the restart)
                deadline = min(deadline, started + float(card["expires_at"]) - time.time())
            except (KeyError, TypeError, ValueError):
                pass
        try:   # its reminder is due at the card's delivery + reminder_after, not the restart's
            delivered_at = datetime.fromisoformat(str(card.get("created_at")))
            if delivered_at.tzinfo is None:
                delivered_at = delivered_at.replace(tzinfo=UTC)
            open_for = max(0.0, (datetime.now(UTC) - delivered_at).total_seconds())
            started -= min(open_for, max(0.0, timeout_seconds))
            if open_for >= reminder_after and open_for > 60:   # a resumed wait (a fresh one starts at delivery)
                reminded = True   # its time passed before this wait began: said then, never twice
        except (TypeError, ValueError):
            pass
        reminder: List[Any] = []  # the reminder's message, removed once the review is decided
        delivered: Optional[str] = None  # when the card was last sent: a resend restarts the window
        observed: int | None = None   # the delivery (approvals.revision) this wait follows: only it can expire
        try:
            while True:
                if time.monotonic() >= deadline:
                    # A resend that landed during the last sleep is followed, never expired (QF-191: an old wait
                    # expired a resent card with 23 hours left); its window starts in the branch below.
                    latest = self.db.get_approval(run_id) or {}
                    if (delivered is None or latest.get("created_at") == delivered
                            or latest.get("decision") != "pending"):
                        break
                self.cleanup_transient_messages()
                if not reminded and time.monotonic() - started >= reminder_after and self._delivery_failed(run_id):
                    reminded = True   # no card in the chat to be reminded of (F4); the loop ends below
                if not reminded and time.monotonic() - started >= reminder_after and clean_chat():
                    reminded = True   # the clean chat (UI-01e): the reviews item rings once more, no message
                    self.review.remind(run_id, time.time() + deadline - time.monotonic())
                if not reminded and time.monotonic() - started >= reminder_after:
                    reminded = True
                    closes = show_time(time.time() + deadline - time.monotonic(), "%H:%M %Z")
                    reminder.append(self.notify(f"⏰ Still waiting for your review of {html.escape(self.db.run_label(run_id))} "
                                f"(the card stays open until {closes}).",
                                buttons=[{"text": "📨 Bring the card down", "callback_data": f"resend:{self.db.run_key(run_id)}"}],
                                transient=True, ttl_minutes=int((deadline - time.monotonic()) / 60) + 1, group="needs"))
                approval = self.db.get_approval(run_id)
                if approval and approval.get("created_at") != delivered:
                    if delivered is not None:  # brought down again (a resend): its window starts again
                        sizer = window or getattr(self, "approval_window", None)
                        again = sizer() if callable(sizer) else timeout_seconds   # sized as the first was, from now
                        deadline = max(deadline, time.monotonic() + again)
                        reminded = again < reminder_after + 600
                        started = time.monotonic()
                        with self.db._conn() as conn:   # the new card closes when this wait does (taps check it)
                            conn.execute("UPDATE approvals SET expires_at = ? WHERE run_id = ? AND decision = 'pending' "
                                         "AND COALESCE(decided_by, '') != 'undone'",
                                         (time.time() + deadline - time.monotonic(), run_id))
                        for old in [m for m in reminder if type(m) is int]:  # the earlier reminder's button is stale
                            self._delete_soon(old)
                        reminder.clear()
                    delivered = approval.get("created_at")
                if approval:
                    observed = approval.get("revision")
                if approval and approval.get("expires_at") and approval.get("decided_by") == "undone":
                    # A V2 Undo gives the review back its time (db.undo_review_decision, at most the review window):
                    # the wait follows. Only then: a delivery (record_approval) sets a 24 h placeholder that the wait
                    # narrows itself, and it clears the Undo's mark, so a card re-sent after an Undo is not followed.
                    try:
                        deadline = max(deadline, time.monotonic() + float(approval["expires_at"]) - time.time())
                    except (TypeError, ValueError):
                        pass
                if approval and (approval["decision"] in DECISIONS or approval["decision"] == "timeout"):
                    log.info("Decision for %s: %s (by %s)", run_id, approval["decision"], approval.get("decided_by"))
                    return approval["decision"]
                if approval and self.review_undelivered(run_id, approval):
                    # No card in the chat: nothing to remind about, nothing to time out. The "Review not delivered"
                    # item with Resend stands; a Resend that delivers starts a new wait (lander F4).
                    log.warning("The review of %s was not delivered; not waiting on it.", run_id)
                    return UNDELIVERED
                if hand_off_at is not None and time.time() >= hand_off_at:
                    log.info("The wait on %s's review goes to the launcher, which frees the run slot.", run_id)
                    return HANDED_OFF

                if not self.is_configured() or self.background_polling:
                    time.sleep(poll_interval)
                    continue

                try:
                    long_poll = int(max(1, min(25, deadline - time.monotonic())))
                    # The shared dispatcher handles the whole batch, including other runs. Only the
                    # persisted decision checked above can finish this wait.
                    self.poll_once(timeout=long_poll, review_wait=True)
                except Exception as e:
                    log.warning("Telegram polling error (will retry): %s", e)
                    time.sleep(poll_interval)

            self.__dict__.setdefault("waited_revision", {})[run_id] = observed   # its caller settles only this one
            if self._went_stale(run_id, observed):
                log.warning("No decision for %s within %ss; the review stays pending, marked stale.", run_id, timeout_seconds)
                self.dismiss_approval_buttons(run_id)
                self.timeout_notice(run_id)
                return "timeout"
            decided = (self.db.get_approval(run_id) or {}).get("decision", "timeout")
            return decided if decided in DECISIONS else "timeout"
        finally:
            for old in [m for m in reminder if type(m) is int]:
                self._delete_soon(old)  # each stayed after the approval, offering a dead button
