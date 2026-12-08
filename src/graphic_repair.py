"""D-16 (dev run 2026-12-07, Nazca): a repair pass never re-renders a span it could not change.

The scene planner locks each of our own graphics to the beat that names what it shows
(scene_planner.lock_narrative_graphics), so a re-plan that "replaces the flawed map" with a photo still showed the map:
three repair passes (about 40 minutes) re-rendered the same span and the run ended blocked on the same finding.

Once the next plan is made, each flagged span is compared with what that plan puts there (same source file, same
bytes); where none changed and nothing else is being repaired, the loop stops and the review card says which finding
the repair could not change. A finding on one of our graphics goes to the re-plan like a photo's.

D-16b (lander ruling, 2026-12-08): an optional graphic never blocks a release on its own. When that stop would keep a
major finding on one of our graphics, the graphic is withdrawn from the run (withdrawable, without) and the same pass
is planned again, so the beat shows its own photo or footage; that plan is the pass's render, never an extra pass.
No real picture takes the span (replaced): nothing is withdrawn and the loop stops as before. The withdrawal is the run
folder's record (WITHDRAWALS_FILE), so a resume keeps it (without_withdrawn) and the card says it (withdrawal_note); a
Regenerate is a new run with its own folder, so the graphic is offered again there.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .graphics import GRAPHIC_STEMS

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
    source file), the finding, for one of our graphics its make_all name, its span on the video's clock, its
    bytes' digest and the finding's severity."""
    beat: int
    source: Path
    finding: str
    graphic: str | None = None
    start: float = 0.0
    end: float = 0.0
    digest: str = ""
    severity: str = ""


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


def flags(findings: Iterable[Any], scenes: Sequence[Path], durations: Sequence[float]) -> list[Flag]:
    """The flagged spans: each finding (a QAIssue: .beat 1-based, .issue) on the scene the video showed for that beat,
    with its time span on the video's clock, its bytes' digest, and for one of our graphics its name.
    A finding on a beat the plan does not have is left out."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    out: list[Flag] = []
    for f in findings:
        beat = int(getattr(f, "beat", 0) or 0)
        if not (1 <= beat <= len(scenes)):
            continue
        src = Path(scenes[beat - 1])
        start = starts[beat - 1] if beat - 1 < len(starts) else 0.0
        end = start + (float(durations[beat - 1]) if beat - 1 < len(durations) else 0.0)
        text = str(getattr(f, "issue", "") or "")
        out.append(Flag(beat, src, text, graphic_name(src) if is_own_graphic(src) else None, start, end,
                        digest(src), str(getattr(f, "severity", "") or "").lower()))
    return out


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
    return [{"beat": fl.beat, "source": fl.source.name, "graphic": fl.graphic,
             "span": [round(fl.start, 2), round(fl.end, 2)], "finding": fl.finding} for fl in found]



# D-16b: withdrawing an optional graphic whose major finding a re-plan cannot change ------------------------------

WITHDRAWALS_FILE = "graphic_withdrawals.json"   # in the run folder: this run's withdrawn graphics
MAJOR = ("major", "critical")
# The review card's name for each of our graphics (by its clip's stem); any other is "Graphic"
LABELS = {"map": "Map", "route": "Route map", "timeline": "Timeline", "numbers": "Number card",
          "scale": "Size comparison", "section": "Cross-section", "labels": "Photo labels",
          "thennow": "Then-and-now"}


def _key(path: Path | str) -> str:
    """A graphic's clip whatever its draw speed: "graphic_map" for graphic_map.mp4 and graphic_map.x1.82.mp4."""
    return Path(path).stem.split(".")[0]


def real_picture(path: Path | str) -> bool:
    """A photo or a footage clip: anything but one of our own drawn graphics or design cards."""
    return not is_own_graphic(path)


def withdrawable(same: Sequence[Flag], candidates: Sequence[Path]) -> list[Flag]:
    """The unchanged flagged spans to withdraw: one of our own graphics (a design card is bound, never withdrawn) with
    a major or critical finding, while a real picture is still offered. [] when none may go."""
    from .card_composition import is_card
    if not any(real_picture(c) for c in candidates):
        return []
    return [fl for fl in same if is_own_graphic(fl.source) and not is_card(fl.source) and fl.severity in MAJOR]


def without(media: Sequence[Path], gone: Iterable[Flag | dict[str, Any]]) -> list[Path]:
    """`media` without the withdrawn graphics (each Flag, or a row of the run's record), at any draw speed."""
    keys = {_key(g.source) if isinstance(g, Flag) else str(g.get("clip") or "") for g in gone}
    return [m for m in media if not (is_own_graphic(m) and _key(m) in keys)]


def replaced(gone: Sequence[Flag], scenes: Sequence[Path], durations: Sequence[float]) -> bool:
    """True when the new plan shows a real picture over every withdrawn graphic's span."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    for fl in gone:
        over = [Path(scenes[i]) for i, s in enumerate(starts)
                if i < len(scenes) and s < fl.end - 1e-6 and s + float(durations[i]) > fl.start + 1e-6]
        if not over or not all(real_picture(p) for p in over):
            return False
    return True


def _label(clip: str) -> str:
    return LABELS.get(clip.removeprefix("graphic_"), "Graphic")


def replan_note(gone: Sequence[Flag]) -> str:
    """The re-plan's feedback: the withdrawn graphics are no longer offered."""
    names = ", ".join(sorted({_label(_key(fl.source)).lower() for fl in gone}))
    return f"The {names} graphic(s) flagged above are withdrawn: show a photo or footage there instead."


def withdrawn(run_dir: Path | str) -> list[dict[str, Any]]:
    """The run's withdrawn graphics (rows of WITHDRAWALS_FILE); [] when there are none or the record is unreadable."""
    try:
        rows = json.loads((Path(run_dir) / WITHDRAWALS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("clip")] if isinstance(rows, list) else []


def withdraw(run_dir: Path | str, gone: Sequence[Flag], scenes: Sequence[Path], durations: Sequence[float],
             attempt: int) -> list[dict[str, Any]]:
    """Records the withdrawn graphics in the run folder (kept with any earlier ones) and returns the new rows:
    {clip, beat, span, finding, severity, attempt, shown: "photo" | "footage"}."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    rows = []
    for fl in gone:
        over = next((Path(scenes[i]) for i, s in enumerate(starts) if i < len(scenes)
                     and s < fl.end - 1e-6 and s + float(durations[i]) > fl.start + 1e-6), None)
        rows.append({"clip": _key(fl.source), "beat": fl.beat, "span": [round(fl.start, 2), round(fl.end, 2)],
                     "finding": fl.finding.strip(), "severity": fl.severity, "attempt": attempt,
                     "shown": "footage" if over is not None and over.stem.startswith("footage_") else "photo"})
    path = Path(run_dir) / WITHDRAWALS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(withdrawn(run_dir) + rows, indent=1, ensure_ascii=False), encoding="utf-8",
                    newline="\n")
    return rows


def without_withdrawn(run_dir: Path | str, media: Sequence[Path]) -> list[Path]:
    """`media` without the graphics this run withdrew (a resume plans without them)."""
    return without(media, withdrawn(run_dir))


def withdrawal_note(run_dir: Path | str) -> str:
    """The review card's lines for the run's withdrawn graphics ("" when none)."""
    return "\n".join(
        f"🗺 {_label(r['clip'])} withdrawn at beat {r.get('beat', '?')}: the video check found "
        f"“{str(r.get('finding') or '').strip()}”. The beat shows its {r.get('shown') or 'photo'} instead; "
        f"a Regenerate offers the {_label(r['clip']).lower()} again." for r in withdrawn(run_dir))
