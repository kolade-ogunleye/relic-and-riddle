"""D-16 (dev run 2026-12-07, Nazca): a repair must be able to reach a graphic the video check flagged.

The scene planner locks each of our own graphics to the beat that names what it shows
(scene_planner.lock_narrative_graphics), so a re-plan that "replaces the flawed map" with a photo still showed the map:
three repair passes (about 40 minutes) re-rendered the same span and the run ended blocked on the same finding.

A repair pass never re-renders a span it could not change: once the next plan is made, each flagged span is compared
with what that plan puts there (same source file, same bytes); where none changed and nothing else is being repaired,
the loop stops and the review card says which finding the repair could not change.

A finding on one of our graphics that names a known defect of that kind of graphic (GRAPHIC_FIXES) has the graphic
redrawn with that part withheld (make_all(only=[name]) with payload["graphic_repairs"]; the renderer reads
graphics.repair_withholds). Any other finding on a graphic goes to the re-plan like a photo's, and the graphic is never
dropped whole (lander ruling on review F5, 2026-12-08). The map's scale bar was the one known fix; the bar was removed
(lander ruling, 2026-12-08), so GRAPHIC_FIXES is empty and no finding redraws a graphic today.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .graphics import GRAPHIC_STEMS

# The known defects of our graphics a finding can name, by graphic kind: (pattern on the finding, the part make_all
# withholds on the redraw: payload["graphic_repairs"][name], read by graphics.repair_withholds). Topic-agnostic: each
# names a part of the drawing. None today.
GRAPHIC_FIXES: dict[str, tuple[tuple[re.Pattern[str], str], ...]] = {}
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
    action: str = ""                      # "redrawn", "unchanged", or "" (the re-plan decides)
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
                    redraw: Callable[[str], Sequence[Path]]) -> list[Flag]:
    """Each flagged graphic with a known fix redrawn with it (`redraw(name)`: make_all for that graphic, the fixes
    read from payload["graphic_repairs"]). Where the redraw does not change its bytes (or fails), the fix is taken
    back off payload["graphic_repairs"] and the graphic stays as it was ("unchanged"). A graphic with no known fix is
    left to the re-plan (review F5: never dropped whole). Returns the graphic flags with a fix, with their action. The
    caller clears payload["graphic_repairs"] when its render loop ends, so a later re-render draws the graphic whole."""
    done: list[Flag] = []
    for fl in found:
        if fl.graphic is None or not fl.fix:
            continue
        repairs = payload.setdefault("graphic_repairs", {})
        fixes = repairs.setdefault(fl.graphic, [])
        added = fl.fix not in fixes
        if added:
            fixes.append(fl.fix)
        try:
            made = list(redraw(fl.graphic) or [])
        except Exception as e:  # noqa: BLE001  a failed redraw leaves the graphic as it was
            made = []
            fl.notes.append(f"redraw failed: {e}")
        same = [p for p in made if graphic_name(p) == fl.graphic]
        if same and digest(same[0]) not in ("", fl.digest):
            fl.action = "redrawn"
            fl.notes.append(f"redrawn without its {fl.fix.replace('_', ' ')}")
        else:
            fl.action = "unchanged"
            fl.notes.append("the redraw did not change it")
            if added:
                fixes.remove(fl.fix)
                if not fixes:
                    repairs.pop(fl.graphic, None)
                if not repairs:
                    payload.pop("graphic_repairs", None)
        done.append(fl)
    return done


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

