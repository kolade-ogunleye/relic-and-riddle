"""
src/best_pass.py
================
The best pass goes on (rc97). A Reel is rendered, looked at and, when a picture is wrong, planned and rendered again.
The last pass always went on, though of 36 repaired runs 2 ended worse than a pass before it.

- `rank` orders the passes by their findings: what the release gate would hold, critical findings, major findings, the
  audit's score, then the findings about pictures. A tie keeps the earlier pass.
- `Keeper` keeps the best pass while the next one is made: every file a pass writes (its master, clips, graphics, crops,
  captions, audits and records) in the run's FOLDER, and its payload in memory. `restore` puts all of it back, so what
  goes on belongs to one pass. The master is moved and the clips are linked, so there are never more than two masters.
- `attempted` guards a whole pass: an error in a repair leaves the finished pass standing, and a cancel or the deadline
  puts its files back before the run stops.
- Only a process that dies in a repair leaves FOLDER behind; `resume` returns its files before the run is made again.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .credits import sha256_file

log = logging.getLogger(__name__)

FOLDER = "best_pass"
MANIFEST = "manifest.json"
# What a pass writes, below the run's folder. Photos and clips fetched for a line (beat_images, footage) and paid motion
# clips (motion) are only added to, and the voice, the chosen music and the cover are the run's: no pass changes them.
# The bed is the pass's: it is mixed again when the cuts move (main.bed_for_cuts), and checkpoints.json names its bytes.
FOLDERS = ("parallax", "graphics", "detail_crops", "qa_frames", "qa_opening", "audit", "stage_cache/render",
           "stage_cache/opening", "stage_cache/opening-bed", "stage_cache/caption_exports")
FILES = ("beat_coverage.json", "graphic_withdrawals.json", "scale_exclusions.json", "checkpoints.json")
BED = "ambient_bed*"       # the bed, the one mixed for an opening card, and their rights records
LINKED = "parallax"        # its clips are written as new files (parallax.render_scenes), so a link keeps the old one
ROOM = 512 * 1024 * 1024   # free space left over once the next pass has written as much as this one


class PassLost(RuntimeError):
    """A kept pass is not whole any more: nothing of it may go on beside another pass's files."""


def rank(qa: Any, audit: dict[str, Any] | None, coverage: dict[str, Any] | None, pictures: int) -> tuple[Any, ...]:
    """A pass by its findings, lower is better: (what the release gate would hold, critical, major, minus the audit's
    score, `pictures`: the findings a picture repair answers). A missing check puts a pass behind every fully
    checked one. Among incomplete passes still count the missing checks and the findings we do have."""
    from . import story_retired
    from .release import holding, split_checker_false_positives
    from .video_qa import coverage_severity
    look = [{"beat": i.beat, "severity": str(i.severity).lower(), "issue": i.issue} for i in (qa.issues if qa else [])]
    look, _ = split_checker_false_positives(look)
    said = [i for i in (audit or {}).get("issues") or [] if isinstance(i, dict) and not story_retired.about_story(i)]
    seen = [{"type": "video_check", **i} for i in coverage_severity(look, coverage)]      # as the gate reads them
    held = holding([i for i in [*said, *seen] if i.get("severity") != "info"])
    severity = [i.get("severity") for i in [*said, *look]]
    missing = int(qa is None) + int(not audit)
    return (float("inf") if missing else len(held), len(held) + missing,
            severity.count("critical"), severity.count("major"), -float((audit or {}).get("score") or 0), pictures)


def _files(run_dir: Path, stem: str) -> list[Path]:
    """Every file of the pass that stands in the run's folder, its master first."""
    found = [run_dir / f"{stem}.mp4", *sorted(p for p in run_dir.glob(f"{stem}[._]*") if p.name != f"{stem}.mp4"),
             *(run_dir / name for name in FILES), *sorted(run_dir.glob(BED))]
    for folder in FOLDERS:
        found += sorted((run_dir / folder).rglob("*"))
    return [p for p in found if p.is_file()]


def _move(source: Path, target: Path, wait: float = 10.0) -> None:
    """os.replace, waiting for a reader that still has `target` open (Windows refuses until it is closed)."""
    until = time.monotonic() + wait
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() >= until:
                raise
            time.sleep(0.2)


def _remove(run_dir: Path) -> None:
    shutil.rmtree(run_dir / FOLDER, ignore_errors=True)


def put_back(run_dir: Path | str) -> bool:
    """The kept pass's files back in their places, and the later pass's files away. Safe to do again after a stop in the
    middle. False when no pass is kept (one whose keeping was not finished puts back what it had moved); raises PassLost
    when a file of it is missing or changed."""
    run_dir = Path(run_dir)
    folder = run_dir / FOLDER
    if not folder.is_dir():
        return False
    try:
        kept = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):   # stopped while it was being kept: the originals stand, but for a moved master
        for moved in folder.glob("*_master.mp4"):
            if not (run_dir / moved.name).exists():
                _move(moved, run_dir / moved.name)
        _remove(run_dir)
        return False
    for name, digest in kept["files"].items():   # all of it is proven before any of it is moved
        source = folder / name if (folder / name).is_file() else run_dir / name
        if sha256_file(source) != digest:
            raise PassLost(f"{name} of the kept pass is missing or was changed")
    for old in _files(run_dir, kept["stem"]):
        if old.relative_to(run_dir).as_posix() not in kept["files"]:
            old.unlink(missing_ok=True)
    for name in kept["files"]:
        if (folder / name).is_file():
            (run_dir / name).parent.mkdir(parents=True, exist_ok=True)
            _move(folder / name, run_dir / name)
    _remove(run_dir)
    return True


def resume(run_dir: Path | str) -> None:
    """Before any stage of a making: a pass an earlier making of this run left in FOLDER stands again, so what it made
    is reused. One that is not whole is dropped, and everything is made again where its inputs ask for it. A file that
    cannot be moved now (another program has it open, a disk error) keeps the folder: the error goes on, and the next
    making tries again."""
    try:
        if put_back(run_dir):
            log.info("The run was stopped during a repair: its best pass so far stands again.")
    except (PassLost, KeyError, TypeError) as e:
        log.warning("The pass kept before the run was stopped is not whole (%s); it is dropped.", e)
        _remove(Path(run_dir))


class Keeper:
    """The best pass of one making. `offer` each rendered pass; `save` it before the next pass touches a file;
    `restore` when it goes on after all."""

    def __init__(self, run_dir: Path | str, stem: str):
        self.run_dir, self.stem = Path(run_dir), stem
        self.rank: tuple[Any, ...] | None = None
        self.attempt = 0
        self.saved = False
        self.stands = False   # the pass offered last is the best one
        self._state: dict[str, Any] = {}

    def offer(self, attempt: int, found: tuple[Any, ...]) -> bool:
        """True when this pass is better than every one before it: it is the best now, and the one kept is let go."""
        self.stands = self.rank is None or found < self.rank
        if not self.stands:
            return False
        if self.saved:
            _remove(self.run_dir)
        self.rank, self.attempt, self.saved, self._state = found, attempt, False, {}
        return True

    def save(self, payload: dict[str, Any], notes: Any = None, **state: Any) -> str:
        """Keeps the pass that stands in the run's folder. "" when kept, else why not; then nothing was changed."""
        folder = self.run_dir / FOLDER
        _remove(self.run_dir)
        master = self.run_dir / f"{self.stem}.mp4"
        try:
            held, files = copy.deepcopy(payload), _files(self.run_dir, self.stem)
            size = {p: p.stat().st_size for p in files}
            again = sum(n for p, n in size.items() if p == master or p.parent.name == LINKED)
            need = sum(size.values()) - again + 2 * again + ROOM
            if (free := shutil.disk_usage(self.run_dir).free) < need:
                return f"the disk has {free / 1e9:.1f} GB free and a repair needs {need / 1e9:.1f} GB"
            kept: dict[str, str] = {}
            for p in files:
                name = p.relative_to(self.run_dir).as_posix()
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                kept[name] = sha256_file(p)
                if p == master:
                    continue   # moved last
                if p.suffix == ".mp4" and p.parent.name == LINKED:
                    try:
                        os.link(p, folder / name)
                        continue
                    except OSError:
                        log.debug("%s cannot be linked; copied.", name)
                shutil.copy2(p, folder / name)
            if master.is_file():
                _move(master, folder / master.name)
            folder.mkdir(parents=True, exist_ok=True)
            partial = folder / (MANIFEST + ".tmp")
            partial.write_text(json.dumps({"stem": self.stem, "attempt": self.attempt, "files": kept}, indent=1),
                               encoding="utf-8", newline="\n")
            os.replace(partial, folder / MANIFEST)
        except Exception as e:  # noqa: BLE001 - whatever kept it from being kept, it is finished and goes on
            put_back(self.run_dir)   # no manifest: the moved master returns, the copies go
            return f"it could not be kept ({e})"
        self._state, self.saved = {"payload": held, "notes": notes, **state}, True
        return ""

    def restore(self, payload: dict[str, Any]) -> dict[str, Any]:
        """The saved pass stands again: its files, and in `payload` (the same object) what it recorded. The repairs
        tried since stay in payload["self_healing_actions"]. Returns the state given to `save`. Raises PassLost."""
        put_back(self.run_dir)
        state, self._state, self.saved = self._state, {}, False
        tried = payload.get("self_healing_actions")
        payload.clear()
        payload.update(state.pop("payload"))
        if tried:
            payload["self_healing_actions"] = tried
        return state


def attempted(make: Callable[[], Any], keeper: Keeper) -> tuple[Any, str]:
    """A whole pass, `make`: (its answer, ""), or (None, the error's words) when it failed and a kept pass can go on
    instead. Without one the error goes on as before. So does a cancel or the deadline, once the kept pass's files are
    back in their places."""
    from .operator_jobs import JobCancelled
    try:
        return make(), ""
    except (JobCancelled, KeyboardInterrupt, SystemExit):
        if keeper.saved:
            try:
                put_back(keeper.run_dir)
                keeper.saved = False
            except (OSError, PassLost) as e:   # the next making tries again (resume)
                log.warning("The best pass could not be put back while the run stopped: %s", e)
        raise
    except Exception as e:  # noqa: BLE001 - a repair never costs the video that is already made
        if not keeper.saved:
            raise
        log.warning("The repair failed (%s: %s); the pass before it goes on.", type(e).__name__, e, exc_info=True)
        return None, f"{type(e).__name__}: {e}"[:300]
