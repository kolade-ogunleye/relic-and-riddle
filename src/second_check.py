"""
src/second_check.py
===================
The second fact check that Gemini could not give in time (rc102, Claude first).

Whoever wrote is never the only provider that checked. When Claude wrote an episode while Gemini (and OpenAI) could not
be reached, a Claude model that neither wrote nor traced it gives the check, so that nothing stops, and the episode says
that its second check is still missing. It goes to your review and may be booked, and nothing of it posts before another
provider has checked its words: the check is made up by itself as soon as one answers (main's sweep), at the latest
before the post.

Whether it is missing is read from the signed review itself: which model gave the second check. The check that was made
up is kept beside the video (FILE), signed and bound to the very same words; the approved package is never changed."""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

from . import claude_first
from .fact_evidence import RecheckUnavailable

log = logging.getLogger(__name__)

FILE = "second_check.json"
MISSING, PASSED, FAILED = "missing", "passed", "failed"
WAITS = "the second fact check by another provider than the writer's is still missing"


class StillMissing(RecheckUnavailable):
    """Nobody but the writer's provider could be reached: the post is held and tried again."""


def needed(payload: dict[str, Any] | None) -> bool:
    """Whether Claude wrote these words, or may have, and only Claude has checked them."""
    from .llm import writer_models
    models = (payload or {}).get("llm_models") or {}
    if models.get("order") != claude_first.ENGINE:   # made without it: the checks are as they always were
        return False
    given = (((payload or {}).get("fact_review") or {}).get("check") or {}).get("evidence") or {}
    by = [m for m in str(given.get("model") or "").replace("(", " ").replace(")", " ").split() if "-" in m]
    return claude_first.one_provider(writer_models(payload), by or [str(m) for m in models.get("second_check") or []])


def state(payload: dict[str, Any], run_dir: Path) -> str:
    """"" when nothing is missing, else MISSING, PASSED or FAILED: what the check made up since said of these words."""
    if not needed(payload):
        return ""
    from .fact_evidence import _run_problem, public_fingerprint
    try:
        run = json.loads((Path(run_dir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return MISSING
    if _run_problem("evidence_check", public_fingerprint(payload), run) or not isinstance(run.get("model"), str):
        return MISSING   # not signed, or for other words
    if claude_first.provider(run["model"]) == "claude":
        return MISSING
    return PASSED if run.get("passed") is True else FAILED


def why_failed(run_dir: Path) -> str:
    try:
        return str(json.loads((Path(run_dir) / FILE).read_text(encoding="utf-8")).get("summary") or "")[:300]
    except (OSError, ValueError):
        return ""


def make_up(payload: dict[str, Any], run_dir: Path) -> str:
    """Asks a provider that did not write for the check, keeps its signed answer and returns PASSED or FAILED. Raises
    llm.LLMError or StillMissing while nobody gives one."""
    from . import trace_check
    from .atomic_files import write_json
    from .fact_evidence import checker_run, public_fingerprint, recheck_sheet
    from .llm import watch_served
    sheet = recheck_sheet(payload)
    if sheet is None or not sheet.is_file():
        raise StillMissing("its fact sheet is gone")
    work = copy.deepcopy(payload)
    with claude_first.forced_order(), watch_served() as by:   # never Claude, also when it was switched off since
        status, _, audits, notes = trace_check.evidence_check(work, json.loads(sheet.read_text(encoding="utf-8")))
    if status not in ("pass", "fail") or not audits or not by or claude_first.provider(by[-1]) == "claude":
        raise StillMissing(f"it gave no verdict: {notes}")
    write_json(Path(run_dir) / FILE, checker_run("evidence_check", public_fingerprint(payload), by[-1],
                                                 status == "pass", audits, str(notes)))
    log.info("The missing second check of %s was made up by %s: %s.", Path(run_dir).name, by[-1], status)
    return PASSED if status == "pass" else FAILED
