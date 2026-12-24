"""
src/graphic_timing.py
=====================
A graphic's words are read on its beat (FX-MOTION F01, 2026-12-04).

Every animated graphic (locator map, route, timeline, number card, scale drawing) is drawn to one designed
choreography of graphics.CLIP_SECONDS (6 s): the camera travels, the marker lands, the names come in, then the frame
rests. The composer shows a clip for its beat only (2.5-4.5 s on a Reel, scene_planner.MIN_BEAT..MAX_BEAT), so on
a short beat the last words came in and were cut away before anyone could read them (Richat, beat 3.53 s: the site's
plate fully shown 0.66 s, the scale's figures 0.4 s).

Each graphic now records, beside its clip (<clip>.timing.json, write()), every text item it draws: when it starts
to show, when it has landed, and its characters. Its `settle_s` is the last landing: [0, settle_s] is the build
(travel, drops, reveals), after it the frame is at rest. fit() decides, for the seconds the clip is on screen:

  - the reading: every item read once at the reading pace (tok("motion.caption_cps"), 17 characters a second; the
    reader takes the items in the order they show, from when each starts to show: end_card.reading_need, the
    house model), and the last item held at least HOLD_MIN_S after it lands. Ambient items (a map's neighbours
    and seas, context scanned rather than read) still count toward the build's end, not toward the reading;
  - "as designed": the reading fits the beat; the clip plays as drawn;
  - "retimed": only the build is played faster, uniformly, by the least factor that makes the reading fit, never
    more than SPEED_MAX (a 2.2 s camera travel takes no less than 1.1 s: the move stays a move, not a jump). The
    rest runs at its own pace. Picture only: the narration is never touched;
  - "short": even at SPEED_MAX the reading does not fit; `short_s` says by how much. The planner lengthens the
    graphic's beat by that much where the narration's pause after the line before allows (scene_planner.
    fit_graphic_beats: the cut before it moves earlier, while the shot before keeps MIN_BEAT; the cut after it stays
    at the next line's first word), before the composer retimes.

Round 3 (2026-12-04): the faster build is DRAWN, not resampled: graphics.retime_for_beats re-draws each graphic
needed() names under graphics.built_at(speed, settle_s) (every renderer reads its frames' time from
graphics.clip_time), cached per graphic and speed, and the plan takes that clip; the composer shows it as drawn and
records every fit (the composition record's "graphic_timing"). A clip without a timing record plays as before.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from collections.abc import Iterable, Mapping
from typing import Any

log = logging.getLogger(__name__)

TIMING_SIDECAR = ".timing.json"
HOLD_MIN_S = 1.2     # s: the last word a graphic shows stays at rest at least this long (the brief's floor)
SPEED_MAX = 2.0      # the build plays at most this much faster than drawn (legible motion, no jerk)
SPEED_STEP = 0.01    # the factor's resolution
FRAME_TOLERANCE_S = 1 / 30   # s: the composer's cuts land on the frame grid, up to a frame off the planner's beat: its
#                              fit (needed, and the composition record) allows that frame, so a beat the planner
#                              fitted is never drawn or recorded short for its rounding (lander, round 2 A1)


def cps() -> float:
    from .brand_system import tok
    return float(tok("motion.caption_cps"))


def item(name: str, text: str, start: float, land: float, ambient: bool = False) -> dict[str, Any]:
    """One text item a graphic shows: from `start` (it begins to show) to `land` (fully in, at its place)."""
    return {"name": str(name), "text": " ".join(str(text or "").split()), "start": round(float(start), 4),
            "land": round(float(max(start, land)), 4), "ambient": bool(ambient)}


def record(kind: str, items: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [dict(i) for i in items if str(i.get("text") or "").strip()]
    settle = max((float(r["land"]) for r in rows), default=0.0)
    return {"kind": kind, "settle_s": round(settle, 4), "items": rows,
            "late_chars": sum(len(r["text"]) for r in rows if not r["ambient"] and float(r["land"]) >= settle - 1e-6)}


def write(out: Path, kind: str, items: Iterable[Mapping[str, Any]],
          restore: tuple[float, float] | None = None) -> dict[str, Any]:
    """The clip's timing record, beside it (<clip>.timing.json), on the design clock; "built_speed": the speed its
    build was drawn at (graphics.built_at; 1 for the clip as designed); "restore" (rc90): when its stepped-back items
    come back to full (from, to), where it has any."""
    from .graphics import _CLIP_CLOCK
    rec = record(kind, items)
    rec["built_speed"] = float(_CLIP_CLOCK.get()[0])
    if restore is not None:
        rec["restore"] = [round(float(v), 4) for v in restore]
    Path(str(out) + TIMING_SIDECAR).write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8",
                                               newline="\n")
    return rec


def read(clip: Path) -> dict[str, Any] | None:
    side = Path(str(clip) + TIMING_SIDECAR)
    try:
        rec = json.loads(side.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("items"), list) else None


def reading_end(rec: Mapping[str, Any], speed: float = 1.0) -> float:
    """When, on the clip's own clock with its build `speed` times faster, every read item has been read once and the
    last one has rested HOLD_MIN_S."""
    from .end_card import reading_need
    settle = float(rec.get("settle_s") or 0.0)

    def at(t: float) -> float:   # the build [0, settle] plays `speed` times faster; the rest at its own pace
        return t / speed if t <= settle else settle / speed + (t - settle)
    rows = sorted((r for r in rec.get("items") or () if not r.get("ambient")), key=lambda r: float(r["start"]))
    if not rows:
        return 0.0
    # the house reading model (end_card.reading_need): each item read from when it starts to show
    read = reading_need([(at(float(r["start"])), str(r["text"])) for r in rows], cps())
    last_land = max(at(float(r["land"])) for r in rows)
    return max(read, last_land + HOLD_MIN_S)


def fit(rec: Mapping[str, Any] | None, seconds: float) -> dict[str, Any]:
    """The decision for a clip shown `seconds` (see the module's notes)."""
    if not rec:
        return {"decision": "no record", "speed": 1.0}
    settle = float(rec.get("settle_s") or 0.0)
    base = {"settle_s": round(settle, 3), "seconds": round(float(seconds), 3),
            "late_chars": int(rec.get("late_chars") or 0)}
    need = reading_end(rec, 1.0)
    if need <= seconds + 1e-6 or settle <= 0:
        return {**base, "decision": "as designed", "speed": 1.0, "reading_end_s": round(need, 3),
                "hold_s": round(seconds - settle, 3), "short_s": 0.0}
    speed = 1.0
    while speed < SPEED_MAX - 1e-9:
        speed = min(SPEED_MAX, round(speed + SPEED_STEP, 4))
        need = reading_end(rec, speed)
        if need <= seconds + 1e-6:
            return {**base, "decision": "retimed", "speed": speed, "reading_end_s": round(need, 3),
                    "hold_s": round(seconds - settle / speed, 3), "short_s": 0.0}
    return {**base, "decision": "short", "speed": SPEED_MAX, "reading_end_s": round(need, 3),
            "hold_s": round(seconds - settle / SPEED_MAX, 3), "short_s": round(need - seconds, 3)}


def short_by(clip: Path, seconds: float) -> float:
    """How many seconds longer than `seconds` the clip's beat must be for its reading at SPEED_MAX (0 when it fits
    or the clip has no record)."""
    got = fit(read(clip), seconds)
    return float(got.get("short_s") or 0.0)


def clip_seconds(durations: list[float], vo_dur: float, fps: int) -> list[float]:
    """Each scene's seconds on screen as compose_video cuts a Reel (no act dissolve): boundaries on the frame grid,
    the last scene to the narration's end rounded up to a frame."""
    import math
    n = len(durations)
    bounds = [round(sum(durations[:k + 1]) * fps) / fps for k in range(n - 1)]
    starts, ends = [0.0, *bounds], [*bounds, math.ceil(vo_dur * fps) / fps]
    return [e - s for s, e in zip(starts, ends, strict=True)]


def restore_cut(rec: Mapping[str, Any], seconds: float) -> bool:
    """Whether a beat of `seconds` cuts a clip drawn at x1 while its stepped-back items come back to full, or before
    they have rested there (graphics.RESTORE_HOLD_S)."""
    from .graphics import RESTORE_HOLD_S
    span = rec.get("restore")
    return bool(span) and float(span[0]) < seconds < float(span[1]) + RESTORE_HOLD_S - FRAME_TOLERANCE_S


def needed(scenes: list[Path], durations: list[float], vo_dur: float, fps: int) -> list[dict[str, Any]]:
    """The graphics of a plan to draw again for their beat: {index, clip, speed, settle_s, shown_s, fit} for each
    graphic_* scene with a record whose fit's speed is over 1 (its beat as the composer cuts it, clip_seconds), and at
    speed 1 for one whose return to full that beat would cut (restore_cut)."""
    out: list[dict[str, Any]] = []
    for k, (clip, shown) in enumerate(zip(scenes, clip_seconds(durations, vo_dur, fps), strict=True)):
        clip = Path(clip)
        rec = read(clip) if clip.stem.startswith("graphic_") else None
        if rec is None:
            continue
        got = fit(rec, shown + FRAME_TOLERANCE_S)
        speed = float(got.get("speed") or 1.0)
        if speed > 1.0 + 1e-9 or restore_cut(rec, shown):
            out.append({"index": k, "clip": clip, "speed": speed, "settle_s": float(rec.get("settle_s") or 0.0),
                        "shown_s": round(float(shown), 4), "fit": got})
    return out
