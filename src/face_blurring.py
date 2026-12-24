"""
src/face_blurring.py
====================
Whether faces are blurred: the bot's switch (Status, Face blurring), and one answer for each run.

FACE_PRIVACY_ENABLED in .env is the starting value; once the switch is used, its value decides, across restarts and
releases, until it is used again. A run asks once and keeps the answer (a row of its own), so a video, its Story and
its carousel are made alike whatever is switched in between, and a resumed run goes on as it began.
"""

import logging
from typing import Any

from . import config

log = logging.getLogger(__name__)

SETTING = "face_blurring"             # settings: "on" or "off"; no row: FACE_PRIVACY_ENABLED decides
RUN_SETTING = "face_blurring_run:"    # settings, by run: the answer the run began with


def choice(db: Any) -> bool | None:
    """What the bot's switch says, or None when it was never used."""
    return {"on": True, "off": False}.get(db.get_setting(SETTING) or "")


def enabled(db: Any) -> bool:
    """Whether the next picture outside a run, or the next run, has its faces blurred."""
    chosen = choice(db)
    return config.FACE_PRIVACY_ENABLED if chosen is None else chosen


def choose(db: Any, on: bool) -> None:
    db.set_setting(SETTING, "on" if on else "off")


def for_run(db: Any, run_id: str) -> bool:
    """Whether this run's faces are blurred: the answer of its first question, whatever was switched since."""
    return db.setting_once(RUN_SETTING + run_id, "on" if enabled(db) else "off") == "on"


def current() -> bool:
    """for_run of the run being made (run_cost.run_context), else enabled. When the settings cannot be read, faces are
    blurred: nobody can say then that the operator switched it off."""
    from .run_cost import current_run_id
    try:
        from .db import PipelineDatabase
        db = PipelineDatabase()
        run_id = current_run_id()
        return for_run(db, run_id) if run_id else enabled(db)
    except Exception as e:  # noqa: BLE001 - a locked or missing database must not end a render
        log.warning("Face blurring: the setting could not be read (%s); faces are blurred.", type(e).__name__)
        return True


def note(db: Any, run_id: str, pictures: list[Any]) -> str:
    """The review card's line: how many faces are blurred and in how many of the video's pictures (`pictures`: the
    files of its scenes and its cover; one shown twice counts once), or that blurring was off."""
    if not for_run(db, run_id):
        return "🙂 Face blurring off"
    from .privacy import blurred_faces
    counts = [n for n in blurred_faces(pictures).values() if n]
    if not counts:
        return "🙈 Faces blurred: none"
    return (f"🙈 Faces blurred: {sum(counts)} in {len(counts)} picture{'s' * (len(counts) != 1)}. "
            "Please check that each one is a passer-by.")


SCREEN = "cface"          # the switch's screen; SWITCH acts
SWITCH = "cfaceset"
CHANGES = {True: "New videos will blur the faces of passers-by a viewer could recognise.",
           False: "New videos will show passers-by as they are."}


def button(db: Any) -> dict[str, str]:
    """Status's row for the switch: its state in words."""
    return {"text": f"🙈 Face blurring: {'on' if enabled(db) else 'off'}", "callback_data": SCREEN + ":"}


def screen(db: Any) -> tuple[str, list[list[dict[str, str]]]]:
    """The switch: the state, who decided it, what a change does, and the one button that confirms it."""
    on, chosen = enabled(db), choice(db)
    text = (f"🙈 <b>Face blurring: {'on' if on else 'off'}</b>\n"
            + ("Set here in the bot. The .env setting no longer decides." if chosen is not None else
               "Set by FACE_PRIVACY_ENABLED in .env. Once you use this switch, the bot decides.")
            + f"\n\n<b>If you turn it {'off' if on else 'on'}</b>\n{CHANGES[not on]} "
              "Finished and booked videos stay as they are, and a video being made now keeps its setting.")
    return text, [[{"text": f"Yes, turn face blurring {'off' if on else 'on'}",
                    "callback_data": f"{SWITCH}:{'off' if on else 'on'}"}]]


def switch(db: Any, to: str) -> tuple[str, list[list[dict[str, str]]]]:
    """The switch's button: `to` is "on" or "off", so a second tap on an old screen changes nothing."""
    if to in ("on", "off"):
        choose(db, to == "on")
    return screen(db)
