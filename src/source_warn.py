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
every process. Off, nothing here asks a model, and nothing found before is shown. It looks while the run is still being
made, before it waits for its review (main.PipelineCoordinator._compare_with_sources), so a crash then is an interrupted
run like any other; and again when a waiting review is sent anew (TelegramApprovalBot.send_approval_request): after Edit
text or a corrected slide only the changed texts are asked about, and a warning goes with the sentence it was about.

Limits: LIMIT_USD for an episode, summed from the ledger over all its looks with what the ledger never heard of
(check_call.Purse), and LIMIT_SECONDS for a look. What fails, a locked database too, is one line on the card.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import config
from .atomic_files import write_json
from .check_call import ONLY_THE_WRITER, NotChecked, Purse, anybody, booked, writers
from .operator_jobs import JobCancelled, checkpoint
from .own_quotes import DROPPED, NOT_CHECKED, REWORDED, Claim, Result, settle

log = logging.getLogger(__name__)

SWITCH = "source_warn:switch"
FILE = "source_warnings.json"       # beside the video: {"texts": {sentence: what was found}, "failed": why, ...}
AGAIN_SECONDS = 600.0               # after a look that ended, the same texts are not asked about again so soon
LIMIT_USD, LIMIT_SECONDS = 1.00, 300.0
GROUP = 15                          # sentences in one question: a group is finished before the next one begins
MEASURED = "claude-opus-5-5"        # the model this check was measured with (2026-12-28: 24 of 25 faults, no false one)
NOT_COMPARED = "The facts of this episode were not compared with their sources."
BY_ITSELF = (" Only the model that wrote them could be asked, and it never checks itself. With Claude first on "
             "(/claude), Claude compares them.")
NOT_SHOWN = "What the source check found could not be shown."
CLEAN = "\U0001f50e"                 # how the line begins that names nothing: no note to look at
Screen = tuple[str, list[list[dict[str, str]]]]


# ------------------------------------------------------------------ the switch
def shown(db: Any) -> bool | None:
    """The switch, read once from the caller's database. None: it cannot be read just now."""
    try:
        return db is not None and db.get_setting(SWITCH) == "on"
    except Exception as e:  # noqa: BLE001 - locked, busy or gone
        log.warning("The source check's switch could not be read (%s).", type(e).__name__)
        return None


def on(db: Any) -> bool:
    """Whether it is switched on. A database that cannot be read counts as off: a run never stops for it."""
    return shown(db) is True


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
    if is_on and not anybody([config.FREE_WRITER_MODEL]):
        text += "\n\n\u26a0\ufe0f Now it compares nothing that Gemini writes." + BY_ITSELF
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
def look(db: Any, payload: dict[str, Any], run_id: str, run_dir: Path, *, stop: Callable[[], bool] | None = None,
         seconds: float | None = None) -> None:
    """Compares the texts of a run whose review is about to open, those that were not compared before, within `seconds`
    (LIMIT_SECONDS), and never raises: a Cancel (`stop`) ends it with what was found. One look at a time for a run,
    in all processes: a second one waits for the first, inside its own time, and asks what is left."""
    if not on(db):
        return
    began, most = time.monotonic(), min(seconds or LIMIT_SECONDS, LIMIT_SECONDS)
    try:
        with _alone(getattr(db, "db_path", None) or Path(run_dir) / FILE, run_id, began + most, stop):
            _look(payload, run_id, Path(run_dir) / FILE, stop, most - (time.monotonic() - began))
    except JobCancelled:
        log.info("The source check of %s was cancelled while it waited for another one.", run_id)
    except Exception as e:  # noqa: BLE001 - a warning that cannot be given never holds up a review
        log.warning("The source check of %s was not made (%s: %s).", run_id, type(e).__name__, e)


@contextmanager
def _alone(beside: Path, run_id: str, until: float, stop: Callable[[], bool] | None) -> Iterator[None]:
    """The run's one look, in all processes. Waits until `until` (TimeoutError), or a Cancel (JobCancelled)."""
    from .publication_lock import publication_lock
    with ExitStack() as held:
        while True:
            checkpoint()
            if stop is not None and stop():
                raise JobCancelled("Cancelled by operator")
            try:
                held.enter_context(publication_lock(beside, f"source-check:{run_id}"))
                break
            except ValueError:      # another look has it
                if time.monotonic() + 0.5 >= until:
                    raise TimeoutError("another look at this run took all its time") from None
                time.sleep(0.5)
        yield


def _settled(row: dict[str, Any]) -> bool:
    return row.get("result") != NOT_CHECKED or bool(row.get("fault") or row.get("seen"))


def _look(payload: dict[str, Any], run_id: str, file: Path, stop: Callable[[], bool] | None, seconds: float) -> None:
    """The look, alone with the file: it was read after whatever another look wrote, it is written after every group,
    and no other text's row is taken out of it."""
    kept, now = _read(file.parent), units(payload)
    asked_for = hashlib.sha256("\n".join(u.text for u in now).encode()).hexdigest()
    if kept.get("asked_for") == asked_for and time.time() - float(kept.get("ended") or 0) < AGAIN_SECONDS:
        return      # these very texts, a moment ago: what is open got no answer, and would get none now
    texts = {t: v for t, v in (kept.get("texts") or {}).items() if _settled(v)}
    known = {"texts": texts, "unbooked": float(kept.get("unbooked") or 0)}
    earlier = known["unbooked"]

    def put(**more: Any) -> None:
        try:
            write_json(file, {**known, **more, "at": datetime.now(UTC).isoformat(timespec="seconds")})
        except OSError as e:
            log.warning("The source check of %s could not be kept (%s).", run_id, type(e).__name__)

    def may_have_cost(usd: float) -> None:      # before a request goes out: a process that dies then forgets nothing
        if known["unbooked"] != earlier + usd:
            known["unbooked"] = earlier + usd
            put()
    todo, failed = [u for u in now if u.text not in texts], ""
    if todo:
        try:
            purse = Purse(LIMIT_USD - booked(run_id) - earlier, seconds, stop=stop, note=may_have_cost)
            failed = _ask(payload, run_id, todo, texts, purse, put)
        except Exception as e:  # noqa: BLE001 - as in look
            log.warning("The source check of %s was not made (%s: %s).", run_id, type(e).__name__, e)
            failed = str(e) if isinstance(e, NotChecked) else "it failed"
    try:
        usd: float | None = round(booked(run_id), 4)
    except NotChecked:
        usd = None
    # usd: to read, never counted from here. ended: not when another look had taken most of the time
    put(failed=failed, asked_for=asked_for, ended=time.time() if seconds > LIMIT_SECONDS / 2 else 0, usd=usd)


def _ask(payload: dict[str, Any], run_id: str, todo: list[Unit], texts: dict[str, Any], purse: Purse,
         put: Callable[[], None]) -> str:
    """Asks about `todo`, a group at a time, each finished before the next, and puts what was found into `texts` and
    the file. Returns why some were not compared, or ""."""
    from .run_cost import run_context
    sheet = _sheet(payload)
    facts = sheet.get("facts") or []
    quotes = _quotes(facts)
    if not quotes:
        return "its sources are not at hand"
    told, traps = [_said(f) for f in facts], [str(t) for t in sheet.get("traps") or []]
    near = _near(payload, facts)
    topic = str(payload.get("title") or payload.get("topic_id") or "")
    wrote = writers(payload)
    why = ""
    with run_context(run_id):
        try:
            with purse.open(run_id):
                for at in range(0, len(todo), GROUP):
                    part, found = todo[at:at + GROUP], dict[str, Result]()
                    try:
                        settle([Claim(str(n), u.text, quotes, u.where, topic, u.shown,
                                      near.get(" ".join(u.text.split()), []), told=told, traps=traps)
                                for n, u in enumerate(part)], purse, wrote, room=8, done=found)
                    finally:        # a cancel too leaves what was found until then
                        for n, u in enumerate(part):
                            if (r := found.get(str(n))) is None:
                                continue
                            texts[u.text] = {
                                "where": u.where, "result": r.result, "fault": "" if r.fault == "none" else r.fault,
                                "seen": r.seen, "why": r.why, "better": r.text if r.result == REWORDED else "",
                                "source": r.passage, "url": r.url, "by": purse.last}
                            if r.result == NOT_CHECKED and not r.seen:
                                why = why or r.why
                        put()
        except (NotChecked, JobCancelled) as e:
            why = str(e)
    log.info("Source check of %s: %d sentences, %d named, %d s, by %s%s.", run_id, len(todo),
             sum(bool(_named(texts[u.text])) for u in todo if u.text in texts), purse.seconds(),
             ", ".join(purse.answered) or "nobody", f"; {why}" if why else "")
    return why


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
    return row.get("result") in (REWORDED, DROPPED) or bool(row.get("fault") or row.get("seen"))


def _model(name: str) -> str:
    from .llm import base_model
    return base_model(name)


def card_lines(payload: dict[str, Any], run_dir: Path | None, switched_on: bool | None) -> list[str]:
    """The review card's lines for the texts as they are now: every sentence that may say more than its source, then
    what was not compared and by whom. [] while it is switched off (`switched_on`: what shown says). It opens no
    database and never raises: the card opens anyway."""
    try:
        if run_dir is None or switched_on is False:
            return []
        if switched_on is None:
            return [f"\u26a0\ufe0f {NOT_SHOWN}"] if (Path(run_dir) / FILE).is_file() else []
        return _card_lines(payload, run_dir)
    except Exception as e:  # noqa: BLE001 - never no card
        log.warning("The source check's lines could not be drawn (%s: %s).", type(e).__name__, e)
        return [f"\u26a0\ufe0f {NOT_SHOWN}"]


def _card_lines(payload: dict[str, Any], run_dir: Path) -> list[str]:
    kept = _read(run_dir)       # none: it was never looked at, or what was found could not be kept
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
    compared = [r for _, r in there if _settled(r)]
    left = len(now) - len(compared)
    if not compared:
        return [f"\u26a0\ufe0f {NOT_COMPARED}{BY_ITSELF if kept.get('failed') == ONLY_THE_WRITER else ''}"]
    if left:
        out.append(f"\u26a0\ufe0f {left} of {len(now)} sentences were not compared with their sources.")
    if not out:
        out.append(f"{CLEAN} {len(compared)} sentences compared with their sources: none says more than they do.")
    others = dict.fromkeys(m for r in compared if (m := str(r.get("by") or "")) and _model(m) != MEASURED)
    if others:
        out.append(f"\u2139\ufe0f Compared by {', '.join(others)}, not by Claude Opus 5.5, with which this check was "
                   "measured.")
    return out
