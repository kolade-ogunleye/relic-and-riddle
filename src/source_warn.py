"""
src/source_warn.py
==================
A second look at an episode's finished sentences before its review (rc102): each is compared with the quotes of its fact
sheet (src/own_quotes.py), and the review card names every one that may say more than its source, with the reason and a
better wording.

It only warns. No word, sheet, script, voice, gate or booking changes: besides the ledger of what it cost it writes one
file beside the video, FILE, which no check, digest or release reads. A sentence found faulty is always named, also when
the money or the time ended right after it was found.

Off until it is switched on in the bot (Status, Sources; /sources on), kept in the database, so it holds at once in
every process. Off, nothing here asks a model or reads a file. It is asked wherever a review is made ready
(TelegramApprovalBot.send_approval_request): after Edit text or a corrected slide only the changed texts are asked
about, and a warning goes with the sentence it was about.

Limits for one episode: LIMIT_USD and LIMIT_SECONDS. What fails, a locked database too, is one line on the card.
"""
from __future__ import annotations

import html
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .check_call import NotChecked, Purse, writers
from .operator_jobs import JobCancelled
from .own_quotes import DROPPED, NOT_CHECKED, REWORDED, Claim, settle

log = logging.getLogger(__name__)

SWITCH = "source_warn:switch"
FILE = "source_warnings.json"       # beside the video: {"texts": {sentence: what was found}, "failed": why}
LIMIT_USD, LIMIT_SECONDS = 1.00, 300.0
GROUP = 15                          # sentences in one question: a group is finished before the next one begins
MEASURED = "claude-opus-5-5"        # the model this check was measured with (2026-12-28: 24 of 25 faults, no false one)
NOT_COMPARED = "The facts of this episode were not compared with their sources."
Screen = tuple[str, list[list[dict[str, str]]]]


# ------------------------------------------------------------------ the switch
def on(db: Any) -> bool:
    """Whether it is switched on. A database that cannot be read counts as off: a run never stops for it."""
    try:
        return db is not None and db.get_setting(SWITCH) == "on"
    except Exception as e:  # noqa: BLE001 - locked, busy or gone
        log.warning("The source check's switch could not be read (%s); it is left out.", type(e).__name__)
        return False


def line(db: Any) -> str:
    """Status's line."""
    return f"\U0001f50e Source check: {'on, it warns on the review card' if on(db) else 'off'}"


def screen(db: Any, note: str = "") -> Screen:
    is_on = on(db)
    state = "\u2705 On" if is_on else "\u23f9 Off"
    text = (f"\U0001f50e <b>Sources</b>\n\n{note}The source check: {state}\n\n"
            "Before a review opens, every sentence of the episode is compared with the sources of its facts. The "
            "review card then names each one that may say more than its source, with a better wording. It only warns: "
            "no text, voice or booking changes.\n\n"
            f"At most ${LIMIT_USD:.2f} and {LIMIT_SECONDS / 60:.0f} minutes an episode, usually about $0.30.")
    button = ({"text": "\u23f9 Turn it off", "callback_data": "v2.srcset:off"} if is_on else
              {"text": f"\u25b6\ufe0f Turn it on \u00b7 max ${LIMIT_USD:.0f} each", "callback_data": "v2.srcset:on"})
    return text, [[button]]


def answer(db: Any, args: str) -> Screen:
    """/sources, /sources on, /sources off and the page's button."""
    want = args.strip().lower()
    if want not in ("on", "off"):
        return screen(db, f"Not understood: {html.escape(want)}. Say on or off.\n\n" if want else "")
    db.set_setting(SWITCH, want)
    return screen(db, "It holds from the next review on.\n\n" if want == "on" else "")


# ------------------------------------------------------------------ what is read
@dataclass
class Unit:
    """One sentence of the copy, by where it stands first."""
    text: str
    where: str
    shown: str = ""            # what stands on the screen with it (a slide's heading)


def units(payload: dict[str, Any]) -> list[Unit]:
    """What the audience hears and reads, each text once, the weightiest first: narration, titles, cover, the YouTube
    description, captions and the first comment, slides, drawn figures. Credit lines, hashtags and what claims nothing
    are left out."""
    from .script_edits import sentences as spoken
    from .trace_check import _claim_free, _is_credit_or_tag, _public_prose, sentences, surfaces
    out: dict[str, Unit] = {}

    def add(text: Any, where: str, shown: str = "") -> None:
        text = str(text or "").strip()
        if text and not _claim_free([(where, text)], []):
            out.setdefault(text, Unit(text, where, shown))
    for s in spoken(str(payload.get("narration_script") or "")):
        add(s, "narration")
    for name in ("title", "youtube_title"):
        add(payload.get(name), "title")
    drawn = surfaces(payload)
    for where, text in drawn:
        if where == "on-screen cover":
            add(text, "cover")
    # the description first: a documentary's caption is a copy of it, and YouTube is where it is read
    for name, where in (("description", "YouTube description"), ("caption", "caption"),
                        ("carousel_caption", "carousel caption"), ("first_comment", "first comment")):
        lines = [ln for ln in str(payload.get(name) or "").splitlines() if not _is_credit_or_tag(ln)]
        for s in sentences(_public_prose("\n".join(lines))):   # a chapter line without its time
            add(s, where)
    for n, slide in enumerate(payload.get("carousel_slides") or [], 1):
        heading, body = str(slide.get("heading") or ""), str(slide.get("body") or "")
        add(heading, f"slide {n}", body)
        for s in sentences(body):
            add(s, f"slide {n}", heading)
    for where, text in drawn:
        if where == "graphic":
            add(text, "drawn figure")
    return list(out.values())


def _sheet(payload: dict[str, Any]) -> dict[str, Any]:
    """The research its fact review was made against (a documentary's own), else the topic's sheet."""
    from .fact_evidence import recheck_sheet
    from .fact_sheet import used_sheet
    path = recheck_sheet(payload)
    if path is not None and path.is_file():
        found = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(found, dict) and found.get("facts"):
            return found
    return used_sheet(str(payload.get("topic_id") or ""), max_age_days=36500) or {}


# ------------------------------------------------------------------ the look
def look(db: Any, payload: dict[str, Any], run_id: str, run_dir: Path) -> None:
    """Compares the texts of a run whose review is about to open, those that were not compared before. It returns within
    LIMIT_SECONDS and never raises: a Cancel ends the look, and the review opens with what was found."""
    if not on(db):
        return
    kept = _read(run_dir)
    used = float(kept.get("usd") or 0)      # the limit is the episode's, not one look's
    texts = {t: v for t, v in (kept.get("texts") or {}).items() if v.get("result") != NOT_CHECKED or v.get("fault")}
    try:
        now = units(payload)
        todo = [u for u in now if u.text not in texts]
        failed, usd = _ask(payload, run_id, todo, texts, LIMIT_USD - used) if todo else ("", 0.0)
    except Exception as e:  # noqa: BLE001 - a warning that cannot be given never holds up a review
        log.warning("The source check of %s was not made (%s: %s).", run_id, type(e).__name__, e)
        now, failed, usd = [], "it failed", 0.0
    known = {u.text: texts[u.text] for u in now if u.text in texts}
    try:
        from .atomic_files import write_json
        write_json(Path(run_dir) / FILE, {"texts": known or texts, "failed": failed,
                                          "usd": round(used + usd, 4),
                                          "at": datetime.now(UTC).isoformat(timespec="seconds")})
    except OSError as e:
        log.warning("The source check of %s could not be kept (%s).", run_id, type(e).__name__)


def _ask(payload: dict[str, Any], run_id: str, todo: list[Unit], texts: dict[str, Any],
         left: float) -> tuple[str, float]:
    """Asks about `todo`, a group at a time, each finished before the next, and puts what was found into `texts`.
    Returns (why some were not compared, or "", and what it cost)."""
    from .run_cost import run_context
    sheet = _sheet(payload)
    facts = sheet.get("facts") or []
    quotes = _quotes(facts)
    if not quotes:
        return "its sources are not at hand", 0.0
    told = [_said(f) for f in facts]
    near = _near(payload, facts)
    topic = str(payload.get("title") or payload.get("topic_id") or "")
    wrote = writers(payload)
    purse = Purse(left, LIMIT_SECONDS)
    why = ""
    with run_context(run_id):
        try:
            with purse.open(run_id):
                for at in range(0, len(todo), GROUP):
                    part = todo[at:at + GROUP]
                    found = settle([Claim(str(n), u.text, quotes, u.where, topic, u.shown,
                                          near.get(" ".join(u.text.split()), []), told=told)
                                    for n, u in enumerate(part)], purse, wrote, room=8)
                    for n, u in enumerate(part):
                        r = found[str(n)]
                        texts[u.text] = {
                            "where": u.where, "result": r.result, "fault": "" if r.fault == "none" else r.fault,
                            "why": r.why, "better": r.text if r.result == REWORDED else "", "source": r.passage,
                            "url": r.url, "by": purse.last}
                        if r.result == NOT_CHECKED and not r.seen:
                            why = why or r.why
        except (NotChecked, JobCancelled) as e:
            why = str(e)
    log.info("Source check of %s: %d sentences, %d named, $%.3f, %d s, by %s%s.", run_id, len(todo),
             sum(bool(_named(v)) for v in texts.values()), _spent(purse), purse.seconds(),
             ", ".join(purse.answered) or "nobody", f"; {why}" if why else "")
    return why, _spent(purse)


def _spent(purse: Purse) -> float:
    try:
        return purse.spent()
    except NotChecked:
        return 0.0


def _said(fact: dict[str, Any]) -> str:
    return str((fact.get("hedge") if fact.get("disputed") else "") or fact.get("statement") or "").strip()


def _quotes(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list({(e["url"], e["quote"]): e for f in facts for e in f.get("evidence") or []}.values())


def _near(payload: dict[str, Any], facts: list[dict[str, Any]]) -> dict[str, list[str]]:
    """The quotes of the facts each narration sentence was written from (the writer's own trace)."""
    by_id = {f.get("id"): f for f in facts}
    return {" ".join(str(row.get("sentence") or "").split()): [
        e["quote"] for i in row.get("fact_ids") or [] if i in by_id for e in by_id[i].get("evidence") or []]
        for row in payload.get("sentence_trace") or [] if isinstance(row, dict)}


# ------------------------------------------------------------------ the card
def _read(run_dir: Path | None) -> dict[str, Any]:
    try:
        found = json.loads((Path(run_dir or "") / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _named(row: dict[str, Any]) -> bool:
    return row.get("result") in (REWORDED, DROPPED) or bool(row.get("fault"))


def _model(name: str) -> str:
    from .llm import base_model
    return base_model(name)


def card_lines(payload: dict[str, Any], run_dir: Path | None) -> list[str]:
    """The review card's lines for the texts as they are now: every sentence that may say more than its source, then
    what was not compared and by whom. [] when this episode was never looked at. Never raises: the card opens anyway."""
    try:
        return _card_lines(payload, run_dir)
    except Exception as e:  # noqa: BLE001 - a line less on the card, never no card
        log.warning("The source check's lines could not be drawn (%s: %s).", type(e).__name__, e)
        return []


def _card_lines(payload: dict[str, Any], run_dir: Path | None) -> list[str]:
    kept = _read(run_dir) if run_dir is not None else {}
    if not kept:
        return []
    rows = kept.get("texts") or {}
    now = units(payload)
    there = [(u, rows[u.text]) for u in now if u.text in rows]
    out = []
    for u, row in there:
        if not _named(row):
            continue
        why = str(row.get("why") or "").strip().rstrip(".")
        better = str(row.get("better") or "").strip()
        out.append(f"\u26a0\ufe0f Not settled: \u201c{u.text}\u201d ({u.where}) may say more than its source"
                   + (f" ({why})." if why else ".") + (f" Better: \u201c{better}\u201d" if better else ""))
    compared = [r for _, r in there if r.get("result") != NOT_CHECKED or r.get("fault")]
    left = len(now) - len(compared)
    if not compared:
        return [f"\u26a0\ufe0f {NOT_COMPARED}"]
    if left:
        out.append(f"\u26a0\ufe0f {left} of {len(now)} sentences were not compared with their sources.")
    if not out:
        out.append(f"\U0001f50e {len(compared)} sentences compared with their sources: none says more than they do.")
    others = dict.fromkeys(m for r in compared if (m := str(r.get("by") or "")) and _model(m) != MEASURED)
    if others:
        out.append(f"\u2139\ufe0f Compared by {', '.join(others)}, not by Claude Opus 5.5, with which this check was "
                   "measured.")
    return out
