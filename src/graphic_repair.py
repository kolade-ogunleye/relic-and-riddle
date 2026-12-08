"""D-16 (dev run 2026-12-07, Nazca): a repair must be able to reach a graphic the video check flagged.

The scene planner locks each of our own graphics to the beat that names what it shows
(scene_planner.lock_narrative_graphics), so a re-plan that "replaces the flawed map" with a photo still showed the map:
three repair passes (about 40 minutes) re-rendered the same span and the run ended blocked on the same finding.

A video-check finding whose beat shows one of our graphics now reaches that graphic:
- redrawn with the fix, where the finding names a known defect of that kind of graphic (GRAPHIC_FIXES: a map's or a
  route's scale bar is withheld, a recorded omission, so the drawing no longer carries the flagged figure);
- else dropped from the graphics offered to the planner, so the photo the re-plan picks is what shows.

And a repair pass never re-renders a span it could not change: once the next plan is made, each flagged span is
compared with what that plan puts there (same source file, same bytes); where none changed and nothing else is being
repaired, the loop stops and the review card says which finding the repair could not change.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .graphics import GRAPHIC_STEMS

# The known defects of our graphics a finding can name, by graphic kind: (pattern on the finding, the fix make_all
# applies on the redraw: payload["graphic_repairs"][name]). Topic-agnostic: they name parts of the drawing.
GRAPHIC_FIXES: dict[str, tuple[tuple[re.Pattern[str], str], ...]] = {
    "map": ((re.compile(r"\bscale(?:[ -]?bar)?\b|\b(?:km|kilomet\w*|mi|miles?)\b\s*(?:=|equals?|is shown as)", re.I),
             "scale_bar"),),
    "route": ((re.compile(r"\bscale(?:[ -]?bar)?\b|\b(?:km|kilomet\w*|mi|miles?)\b\s*(?:=|equals?|is shown as)", re.I),
               "scale_bar"),),
}
_NAME_OF_STEM = {stem: name for name, stem in GRAPHIC_STEMS.items()}


def is_own_graphic(path: Path | str) -> bool:
    """One of our own drawn graphics (graphic_<stem>.mp4, or a faster draw of one: graphic_<stem>.x1.82.mp4)."""
    return Path(path).stem.startswith("graphic_")


def graphic_name(path: Path | str) -> str | None:
    """make_all's name for a graphic clip ("map" for graphic_map.mp4 and graphic_map.x1.82.mp4), or None."""
    stem = Path(path).stem.removeprefix("graphic_").split(".")[0]
    return _NAME_OF_STEM.get(stem)


@dataclass
class Flag:
    """A video-check finding on one beat of the rendered video: the beat (1-based), what it showed (the plan's
    source file), the finding, and for one of our graphics its make_all name and the fix that answers it (or None)."""
    beat: int
    source: Path
    finding: str
    graphic: str | None = None
    fix: str | None = None
    start: float = 0.0
    end: float = 0.0
    digest: str = ""
    action: str = ""                      # "redrawn", "dropped", or "" (a photo: the re-plan decides)
    notes: list[str] = field(default_factory=list)


def digest(path: Path | str) -> str:
    """The file's sha256 ("" when it cannot be read): a span is the same only when its bytes are."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def known_fix(name: str | None, finding: str) -> str | None:
    """The fix GRAPHIC_FIXES names for this graphic kind and finding, or None."""
    for pattern, fix in GRAPHIC_FIXES.get(name or "", ()):
        if pattern.search(finding or ""):
            return fix
    return None


def flags(findings: Iterable[Any], scenes: Sequence[Path], durations: Sequence[float]) -> list[Flag]:
    """The flagged spans: each finding (a QAIssue: .beat 1-based, .issue) on the scene the video showed for that beat,
    with its time span on the video's clock, its bytes' digest, and for one of our graphics its name and known fix.
    A finding on a beat the plan does not have is left out."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    out: list[Flag] = []
    for f in findings:
        beat = int(getattr(f, "beat", 0) or 0)
        if not (1 <= beat <= len(scenes)):
            continue
        src = Path(scenes[beat - 1])
        name = graphic_name(src) if is_own_graphic(src) else None
        start = starts[beat - 1] if beat - 1 < len(starts) else 0.0
        end = start + (float(durations[beat - 1]) if beat - 1 < len(durations) else 0.0)
        text = str(getattr(f, "issue", "") or "")
        out.append(Flag(beat, src, text, name, known_fix(name, text) if name else None, start, end, digest(src)))
    return out


def repair_graphics(found: Sequence[Flag], payload: dict[str, Any],
                    redraw: Callable[[str], Sequence[Path]]) -> tuple[list[Flag], set[Path]]:
    """Each flagged graphic redrawn with its fix (`redraw(name)`: make_all for that graphic, the fixes read from
    payload["graphic_repairs"]) where it has one and the redraw changes its bytes, else dropped. Returns the graphic
    flags with their action and the set of graphic files to withdraw from the planner's choices (the dropped ones,
    and a retimed clip's x1 source)."""
    done: list[Flag] = []
    drop: set[Path] = set()
    for fl in found:
        if fl.graphic is None:
            continue
        base = fl.source
        if fl.fix:
            fixes = payload.setdefault("graphic_repairs", {}).setdefault(fl.graphic, [])
            if fl.fix not in fixes:
                fixes.append(fl.fix)
            before = fl.digest
            try:
                made = list(redraw(fl.graphic) or [])
            except Exception as e:  # noqa: BLE001  a failed redraw falls back to dropping the graphic
                made = []
                fl.notes.append(f"redraw failed: {e}")
            same = [p for p in made if graphic_name(p) == fl.graphic]
            if same and digest(same[0]) not in ("", before):
                fl.action = "redrawn"
                fl.notes.append(f"redrawn without its {fl.fix.replace('_', ' ')}")
                done.append(fl)
                continue
            fl.notes.append("the redraw did not change it")
        fl.action = "dropped"
        drop.add(base)
        done.append(fl)
    return done, drop


def withdraw_graphics(paths: Iterable[Path], drop: set[Path]) -> list[Path]:
    """`paths` without the dropped graphics (by name: graphic_map.x1.82.mp4 drops graphic_map.mp4 too)."""
    names = {graphic_name(p) for p in drop}
    return [p for p in paths if not (is_own_graphic(p) and graphic_name(p) in names)]


def unchanged(found: Sequence[Flag], scenes: Sequence[Path], durations: Sequence[float]) -> list[Flag]:
    """The flagged spans the next plan leaves as they were: every scene the new plan shows over the span's time is
    the flagged source with the same bytes. [] when any flagged span changes (the repair can do something)."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    same: list[Flag] = []
    for fl in found:
        over = [Path(scenes[i]) for i, s in enumerate(starts)
                if i < len(scenes) and s < fl.end - 1e-6 and s + float(durations[i]) > fl.start + 1e-6]
        if over and all(_same_source(p, fl) for p in over):
            same.append(fl)
    return same


def _same_source(p: Path, fl: Flag) -> bool:
    if Path(p) == fl.source or (is_own_graphic(p) and is_own_graphic(fl.source)
                                and graphic_name(p) == graphic_name(fl.source) and graphic_name(p) is not None):
        return digest(p) == fl.digest
    return False


def stop_note(same: Sequence[Flag]) -> str:
    """The review card's line for a repair stopped before an identical render."""
    return "\n".join(
        f"⚠️ Repair stopped: beat {fl.beat} ({fl.source.name}) was flagged by the video check: "
        f"“{fl.finding.strip()}”. The repair could not change it (the next plan showed the same "
        f"{'graphic' if fl.graphic else 'picture'}), so the video was not rendered again." for fl in same)


def record(found: Sequence[Flag]) -> list[dict[str, Any]]:
    """The flags as the payload's self-healing record."""
    return [{"beat": fl.beat, "source": fl.source.name, "graphic": fl.graphic, "fix": fl.fix, "action": fl.action,
             "span": [round(fl.start, 2), round(fl.end, 2)], "finding": fl.finding, "notes": list(fl.notes)}
            for fl in found]

