"""
src/second_check.py
===================
The second fact check that Gemini could not give in time (rc102, Claude first).

Whoever wrote is never the only provider that checked. When Claude wrote an episode while Gemini (and OpenAI) could not
be reached, a Claude model that neither wrote nor traced it gives the check, so that nothing stops, and the episode says
that its second check is still missing. It goes to your review and may be booked, and nothing of it posts before another
provider has checked its words. The check is made up by itself as soon as one answers (`sweep`, a job of its own), at
the latest around its slot (`due`), whatever its growing wait says; until then the post is held. A post never waits
inside the posting pass: the pass only looks. A check that says no is final for these words.

Whether it is missing is read from the signed review itself: every model that gave a part of the second check. The check
that was made up is kept beside the video (FILE), signed and bound to the very same words; the approved package is never
changed. Without FACT_RECORD_KEY nothing could be signed or trusted, so nothing is asked and paid for."""
from __future__ import annotations

import copy
import json
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import claude_first
from .fact_evidence import RecheckUnavailable

log = logging.getLogger(__name__)

FILE = "second_check.json"
MISSING, PASSED, FAILED = "missing", "passed", "failed"
WAITS = "the second fact check by another provider than the writer's is still missing"
KEPT = "second_check:"                      # setting per run: {"tries", "next_at", "why"} while nobody gives it
FIRST_WAIT, LONGEST_WAIT = 300.0, 6 * 3600.0   # seconds, doubled each time
AT_A_POST = 180.0                           # seconds the whole check may take where a post waits for it
SOON = 600.0                                # it is asked for this long before a slot, and at most this often
STATUSES = ("pending_approval", "approved", "scheduled", "timeout", "simulated")   # finished, and not posted


class StillMissing(RecheckUnavailable):
    """Nobody but the writer's provider could be reached: the post is held and tried again."""


def needed(payload: dict[str, Any] | None) -> bool:
    """Whether Claude wrote these words, or may have, and some of them were checked by Claude alone."""
    from .llm import writer_models
    models = (payload or {}).get("llm_models") or {}
    if models.get("order") != claude_first.ENGINE:   # made without it: the checks are as they always were
        return False
    given = (((payload or {}).get("fact_review") or {}).get("check") or {}).get("evidence") or {}
    by = [m for m in re.split(r"[\s()]+", str(given.get("model") or "")) if "-" in m]
    return claude_first.one_provider(writer_models(payload), by or [str(m) for m in models.get("second_check") or []])


def _made(run_dir: Path) -> dict[str, Any]:
    try:
        run = json.loads((Path(run_dir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return run if isinstance(run, dict) else {}


def state(payload: dict[str, Any], run_dir: Path) -> str:
    """"" when nothing is missing, else MISSING, PASSED or FAILED: what the check made up since said of these words."""
    if not needed(payload):
        return ""
    from .fact_evidence import _run_problem, public_fingerprint
    run = _made(run_dir)
    if (not run or _run_problem("evidence_check", public_fingerprint(payload), run)   # not signed, or for other words
            or claude_first.provider(str(run.get("model") or "claude")) == "claude"):
        return MISSING
    return PASSED if run.get("passed") is True else FAILED


def made_by(run_dir: Path) -> str:
    """The model that made up the missing check, "" when none had to."""
    return str(_made(run_dir).get("model") or "")


def why_failed(run_dir: Path) -> str:
    return str(_made(run_dir).get("summary") or "")[:300]


def refused(run_dir: Path) -> str:
    """The release's own words for a check that said no: final for these words, so nothing tries it again."""
    return f"Release blocked: the second fact check, made up since, did not pass: {why_failed(run_dir)}"


def card_note(said: str, payload: dict[str, Any], run_dir: Path | None) -> str:
    """The card's line about the models as it is now: what was missing when the video was made may be made up since."""
    head, mark, _ = said.partition(claude_first.STILL_MISSING)
    if not mark or run_dir is None:
        return said
    now = state(payload, run_dir)
    if now not in (PASSED, FAILED):
        return said
    by = _made(run_dir).get("model")
    return head + (f". ✅ Second check made up since by {by}: it passed" if now == PASSED else
                   f". ⛔ Second check made up since by {by}: it did not pass, so nothing of it posts")


def key_missing() -> str:
    """Why no check could be kept, "" when one can."""
    from .record_signing import key_problem
    return "FACT_RECORD_KEY is missing in the settings, so no check can be signed" if key_problem() else ""


def make_up(payload: dict[str, Any], run_dir: Path, within: float | None = None,
            only: list[tuple[str, str]] | None = None) -> str:
    """Asks a provider that did not write for the check, keeps its signed answer and returns PASSED or FAILED. `within`:
    the seconds all of it may take. `only`: the sentences that are judged (a carousel's correction: src/slide_fix.py),
    None for all. Raises llm.LLMError or StillMissing while nobody gives one."""
    from . import trace_check
    from .atomic_files import write_json
    from .fact_evidence import checker_run, public_fingerprint, recheck_sheet
    from .llm import watch_served
    if why := key_missing():
        raise StillMissing(why)
    sheet = recheck_sheet(payload)
    if sheet is None or not sheet.is_file():
        raise StillMissing("its fact sheet is gone")
    work = copy.deepcopy(payload)
    # never Claude, also when it was switched off since
    with claude_first.forced_order(), trace_check.within(within), watch_served() as by:
        status, _, audits, notes = trace_check.evidence_check(
            work, json.loads(sheet.read_text(encoding="utf-8")),
            **({"only": only, "alone": True} if only is not None else {}))
    if status == "fail" and isinstance(notes, trace_check.EditorialHold):
        # Persist only a refusal. A pass still requires an independent model with reviewed claims.
        write_json(Path(run_dir) / FILE, checker_run("evidence_check", public_fingerprint(payload),
                                                     "editorial hold", False, list(notes.items), str(notes)))
        return FAILED
    if status not in ("pass", "fail") or not audits or not by or claude_first.provider(by[-1]) == "claude":
        raise StillMissing(f"it gave no verdict: {notes}")
    write_json(Path(run_dir) / FILE, checker_run("evidence_check", public_fingerprint(payload), by[-1],
                                                 status == "pass", audits, str(notes)))
    log.info("The missing second check of %s was made up by %s: %s.", Path(run_dir).name, by[-1], status)
    return PASSED if status == "pass" else FAILED


# ------------------------------------------------------------------ asked for, never twice at once
def _waiting(db: Any, run_id: str) -> dict[str, Any]:
    try:
        kept = json.loads(db.get_setting(KEPT + run_id) or "{}")
    except ValueError:
        return {}
    return kept if isinstance(kept, dict) else {}


def ask(db: Any, run_id: str, payload: dict[str, Any], run_dir: Path, *, within: float | None = None,
        at_once: bool = False, at_slot: bool = False, only: list[tuple[str, str]] | None = None) -> str:
    """state(), with a missing check asked for once: by one process at a time, and after a failure only when its wait is
    over. `at_once`: your own tap does not wait. `at_slot`: nor does a slot, but it asks at most every SOON seconds.
    `only`: as make_up's. Raises StillMissing with why while there is none."""
    from .publication_lock import exclusive
    got = state(payload, run_dir)
    if got != MISSING:
        return got
    kept = _waiting(db, run_id)
    wait_until = float(kept.get("asked_at") or 0) + SOON if at_slot else float(kept.get("next_at") or 0)
    if not at_once and wait_until > time.time():
        raise StillMissing(f"{WAITS} ({kept.get('why') or 'nobody gave it yet'})")
    if why := key_missing():
        raise StillMissing(f"{WAITS} ({why})")
    with exclusive(db.db_path, "second-check:" + run_id) as mine:
        if not mine:
            raise StillMissing(f"{WAITS} (it is being made now)")
        got = state(payload, run_dir)   # another process may have made it since
        if got != MISSING:
            return got
        try:
            got = make_up(payload, run_dir, within, **({"only": only} if only is not None else {}))
        except Exception as e:
            from .operator_jobs import refusal_of
            tries = int(kept.get("tries") or 0) + 1
            why = refusal_of(e)[:200] or "no provider answered"
            db.set_setting(KEPT + run_id, json.dumps({
                "tries": tries, "why": why, "asked_at": time.time(),
                "next_at": time.time() + min(FIRST_WAIT * 2 ** min(tries - 1, 10), LONGEST_WAIT)}))
            raise StillMissing(f"{WAITS} ({why})") from e
        if kept:
            db.set_setting(KEPT + run_id, "")
    return got


def runs(db: Any) -> list[tuple[str, dict[str, Any], Path]]:
    """(run, its package, its folder) of every finished run that has not posted and whose second check is missing, the
    oldest first."""
    marks = ",".join("?" * len(STATUSES))
    with db._conn() as conn:
        rows = conn.execute(
            f"SELECT run_id, topic_id, master_video_path, script_payload_json FROM runs WHERE status IN ({marks}) AND "
            "COALESCE(master_video_path, '') <> '' AND script_payload_json LIKE ? ORDER BY created_at",
            (*STATUSES, f"%{claude_first.ENGINE}%")).fetchall()
    out = []
    for run_id, topic_id, master, text in rows:
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            continue
        payload["topic_id"] = payload.get("topic_id") or topic_id
        if state(payload, Path(master).parent) == MISSING:
            out.append((run_id, payload, Path(master).parent))
    return out


def sweep(db: Any, done: Callable[[str, str, Path], None]) -> list[str]:
    """Makes up what is missing, by one process at a time and only while no video is being made; returns the runs whose
    check was made, each told to `done` (run, PASSED or FAILED, folder). A fault of one run's own stops no other; when
    no provider answers, the rest is left for the next time."""
    from .llm import ProviderUnavailable
    from .publication_lock import exclusive
    made: list[str] = []
    if key_missing():
        return made
    with exclusive(db.db_path, "second-checks") as mine:
        if not mine:
            return made
        for run_id, payload, run_dir in runs(db):
            if db.get_active_progress() is not None:   # the checkers are left to it
                break
            try:
                got = ask(db, run_id, payload, run_dir)
            except StillMissing as e:
                if isinstance(e.__cause__, ProviderUnavailable):
                    log.info("The second check of %s is still missing: no provider answers.", run_id)
                    break
                continue
            except Exception as e:  # noqa: BLE001 - this run's own fault
                log.warning("The second check of %s could not be asked for: %s", run_id, e)
                continue
            made.append(run_id)
            done(run_id, got, run_dir)
    return made
