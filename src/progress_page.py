"""⏳ The progress card (rc93): what is made, which step it is at and how long it still takes, five short lines, and
your words when it is a new version. The card and /progress say the same; the first line of every card names the bot, so
only a run that does not follow it says how it runs."""

from __future__ import annotations

import html
import time
from typing import Any

# What happens between one report and the next (main reports a step when the one before it is done)
STEPS = [
    "Script, facts and voice",
    "Music and pictures",
    "Graphics and video",
    "Quality checks",
    "Ready for your review",
]
MODE_UNKNOWN = "⚠️ It is not on record whether this run may post"


def mode_line(db, run_id: str) -> str:
    """How the run runs, only where the card's first line does not say it: a test run of the live bot, a real one of the
    test bot, or one with no record."""
    from .control import runs_are_dry

    mode, dry = db.get_setting("run_mode:" + run_id), runs_are_dry(db)
    if mode == "dry_run":
        return "" if dry else "🧪 This one is a test: it is not posted"
    if mode == "live":
        return "🔴 This one is for real: approved, it is posted" if dry else ""
    return MODE_UNKNOWN


def words(db, run_id: str, over: int = 0) -> str:
    """Your order for a new version, whole; `over`: the units the card is past its page, taken off its end at a word."""
    from .improve import REASONS
    from .telegram_pages import _units, shorten_plain

    note = str(db.get_setting("regenerating:" + run_id) or "")
    if not note:
        return ""
    reason, _, yours = note.partition(": ")
    lead = "Your reason" if note in REASONS.values() else "Your words"
    if yours and reason in REASONS.values():
        note, lead = (yours if reason == REASONS.get("other") else note), "Your words"
    if over > 0:
        note = shorten_plain(note, max(1, _units(note) - over))
    return f"🔄 {lead}: “{html.escape(note)}”" if lead == "Your words" else f"🔄 {lead}: {html.escape(note)}"


def left(eta: str) -> str:
    """The time left as a sentence's end: "about 27 min left"; what is no figure stands as it is."""
    if eta.startswith("estimating"):
        return "time left not known yet"
    if eta.startswith("~"):
        return f"about {eta[1:]} left"
    return f"{eta} left" if eta in ("about a minute", "under a minute") else eta.replace("~", "about ").rstrip("…")


def text(db, run_id: str, title: str, record: dict[str, Any], step: int, total: int, details: str = "") -> str:
    from .local_time import show
    from .telegram_bot import progress_estimate, step_running_note
    from .telegram_pages import PAGE_ABOVE, shown_len
    from .telegram_ui import hourglass

    _, _, eta, _, on_step = progress_estimate(db, record, step, total)
    lines = []
    for n, what in enumerate(STEPS, 1):
        if n < step:
            lines.append(f"✅ {what}")
        elif n == step:
            now = f": <i>{html.escape(details)}</i>" if details else ""
            lines.append(f"{hourglass()} <b>{what}</b>{now}{step_running_note(on_step)}")
        else:
            lines.append(f"▫️ {what}")
    head = f"<b>Making {html.escape(title)}</b>\nStep {step} of {total} · {html.escape(left(eta))}"
    began = f"Started {show(record.get('start_time') or time.time(), '%H:%M %Z')}"

    def card(over: int = 0) -> str:
        blocks = [head, mode_line(db, run_id), "\n".join(lines), words(db, run_id, over), f"<i>{began}</i>"]
        return "\n\n".join(b for b in blocks if b)

    whole = card()
    past = shown_len(whole) - PAGE_ABOVE
    return card(past) if past > 0 else whole


def place(step: Any, total: Any) -> str:
    """ "step 3 of 5", kept together at the end of a line."""
    return f"step {step} of {total}".replace(" ", "\u00a0")


def outcome(title: str, step: int | None, cancelled: bool = False, cause: str = "") -> str:
    """A finished card in two lines: where it stopped and why, and where to go on."""
    at = f" at {place(step, len(STEPS))}" if step else ""
    if cancelled:
        return f"⏹ <b>{html.escape(title)}</b> was cancelled{at}"
    cause = cause.rstrip(".")
    because = f"\n{html.escape(cause[:1].upper() + cause[1:])}." if cause else ""
    return f"❌ <b>{html.escape(title)} stopped{at}</b>{because}\nThe pinned card says what you can do."
