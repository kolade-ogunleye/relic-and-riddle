"""
src/clips.py
============
Cuts one hand-picked film clip for a topic: a stated part of a file already on disk, as a stated window of its picture,
without sound (rc92). There is no search and no download: a person picks the clip, writes its record and runs

  python -m src.clips ORIGINAL RECORD.json OUT_DIR --start 18.2 --seconds 6 --window 690,0,800,1080 [--look]

RECORD.json states the rights (id, provider, title, artist, license, license_url, source_url; never CC
BY-SA), what the clip shows
("shows": "real" or "reconstruction"; anything else is written as a reconstruction) and where it may stand ("match":
"strong" when it shows the subject, else "context" with "line_names", the places or times its line must name).
OUT_DIR gets the segment, its still and the whole record, ready for assets/<topic>/footage/pending/, where the operator
approves it on the film sheet (src/archive_film.py). footage.make_segment then frames it for the video.

The window is chosen for the subject: as tall and narrow as it can be without cutting the subject, showing a channel's
mark, or being enlarged more than ENLARGE_MAX times (800 px wide or more: 800x1080 of a 1,080-line film takes three
quarters of the frame). A wide window is for a subject no taller one holds.

A segment with a cut in it is refused; with --look (one vision call) also one with a title, text, a channel's mark or a
presenter. A check that did not run is written in the record as "not run" and said on the film sheet.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .atomic_files import write_json
from .credits import sha256_file
from .encoding import BT709_FLAGS, X264_THREADS, to_bt709
from .footage import ENLARGE_MAX, REAL, RECONSTRUCTION, SEGMENT_SECONDS, clip_licence_problem, probe, shows

SECONDS = (3.0, 12.0)      # shorter reads as a flash; longer than any line it could stand under
CUT_SCORE = 6.0            # ffmpeg scdet: on the clips measured hard cuts score 14 and more, a title's flash 7.5 and
#                            a palm passing close to the camera 9.4, a false alarm (docs/reviews/rc92-clips-2026-12-25)
LOOK = """You check still frames of one short film segment before it is used in a history video. Say only what you
see. text: any title, caption, subtitle, credit or other lettering added to the film (not an inscription on the object).
mark: a channel's or maker's logo or watermark, however faint. presenter: a present-day person speaking to the camera or
posing for it (not small figures in a landscape). cut: the frames come from different shots."""


class Refused(ValueError):
    """The segment may not be used; the message says why."""


class Seen(BaseModel):
    text: bool
    mark: bool
    presenter: bool
    cut: bool
    note: str


def cuts(path: Path) -> list[float]:
    """The seconds at which the picture changes at once (ffmpeg scdet), the first frame aside."""
    run = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-protocol_whitelist", "file", "-i", str(path), "-an",
                          "-vf", f"scdet=threshold={CUT_SCORE}", "-f", "null", "-"], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=300)
    if run.returncode:
        raise ValueError(f"the cut check could not run: {run.stderr[-200:]}")
    return [float(t) for t in re.findall(r"lavfi\.scd\.time:\s*([\d.]+)", run.stderr)]


def look(path: Path, seconds: float, work: Path) -> Seen:
    """One vision call on the segment's start, middle and end (the planner's own providers). Raises when none can be
    asked."""
    from . import free_llm
    from .llm import image_block, structured_call
    stills = []
    for n, at in enumerate((0.1, seconds / 2, seconds - 0.2)):
        stills.append(work / f"look_{n}.jpg")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file", "-ss", f"{at:.2f}", "-i",
                        str(path), "-frames:v", "1", str(stills[-1])], check=True, timeout=60, capture_output=True)
    try:
        content = [image_block(p, 1024) for p in stills]
        call = free_llm.call if free_llm.enabled() else structured_call
        return call(LOOK, content, Seen, effort="low", max_tokens=600)
    finally:
        for p in stills:
            p.unlink(missing_ok=True)


def checked(path: Path, seconds: float, ask: bool) -> dict[str, str]:
    """The record's "checks": what each found. Raises Refused on a cut, a title, text, a mark or a presenter."""
    found = cuts(path)
    if found:
        raise Refused(f"the segment has a cut {found[0]:.2f} s in")
    said = {"cuts": "passed", "title, text, mark and presenter": "not run"}
    if ask:
        try:
            seen = look(path, seconds, path.parent)
        except Exception as e:  # noqa: BLE001 - recorded and said on the film sheet, never read as a pass
            said["title, text, mark and presenter"] = f"could not run ({type(e).__name__})"
        else:
            bad = [k for k in ("text", "mark", "presenter", "cut") if getattr(seen, k)]
            if bad:
                raise Refused(f"the segment shows a {' and a '.join(bad)}: {seen.note[:160]}")
            said["title, text, mark and presenter"] = "passed"
    return said


def cut(original: Path, record: dict[str, Any], out_dir: Path, start: float, window: tuple[int, int, int, int],
        seconds: float = SEGMENT_SECONDS, ask: bool = False) -> Path:
    """The segment `start` to `start` + `seconds` of `original`, its `window` (x, y, width, height) only, silent, with
    its still and record beside it. Raises Refused when it may not be used; nothing is left behind then."""
    refused = clip_licence_problem(record)
    if refused:
        raise Refused(refused)
    info = probe(original)
    if info["pixels"] not in ("", "N/A", "0:1", "1:1"):
        raise Refused(f"the original's pixels are not square ({info['pixels']}): it would be drawn squeezed. Convert "
                      "it to square pixels first")
    if info["rotation"]:
        raise Refused(f"the original is a turned video ({info['rotation']} degrees, set in its file). Save it upright "
                      "first")
    x, y, w, h = window
    if not SECONDS[0] <= seconds <= SECONDS[1]:
        raise Refused(f"a segment is {SECONDS[0]:g} to {SECONDS[1]:g} s long, not {seconds:g}")
    if start < 0 or start + seconds > info["duration"]:
        raise Refused(f"the original is {info['duration']:.1f} s long")
    if min(x, y) < 0 or min(w, h) < 2 or x + w > info["width"] or y + h > info["height"] or any(v % 2 for v in window):
        raise Refused(f"the window must lie on even pixels inside {info['width']}x{info['height']}")
    if 1080 / w > ENLARGE_MAX:
        raise Refused(f"a window {w} px wide is enlarged {1080 / w:.2f} times; at most {ENLARGE_MAX:g}, "
                      f"so {-(-1080 // ENLARGE_MAX):g} px or more")
    if not str(record.get("id") or "").strip():
        raise Refused("the record needs an id")
    out_dir.mkdir(parents=True, exist_ok=True)
    clip = out_dir / f"01_{re.sub(r'[^A-Za-z0-9-]+', '-', str(record['id']))[:50]}.mp4"
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file", "-ss", f"{start:.3f}", "-i",
                        str(original), "-t", f"{seconds:.3f}", "-an", "-map_metadata", "-1", "-vf",
                        f"crop={w}:{h}:{x}:{y}," + to_bt709(info.get("color_space"), info["height"]),
                        "-c:v", "libx264", "-preset", "medium", "-crf", "14", *X264_THREADS, *BT709_FLAGS,
                        "-pix_fmt", "yuv420p", str(clip)], check=True, timeout=600, capture_output=True)
        checks = checked(clip, seconds, ask)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file", "-ss", f"{seconds / 2:.2f}", "-i",
                        str(clip), "-frames:v", "1", "-vf", "scale=720:-2", str(clip.with_suffix(".jpg"))], check=True,
                       timeout=60, capture_output=True)
        made = probe(clip)
    except BaseException:
        for path in (clip, clip.with_suffix(".jpg")):
            path.unlink(missing_ok=True)
        raise
    write_json(clip.with_suffix(".json"), {
        "clip_id": record["id"], **{k: v for k, v in record.items() if k != "id"},
        "shows": REAL if shows(record) == REAL else RECONSTRUCTION,
        "match": "strong" if record.get("match") == "strong" else "context",
        "line_names": [str(n) for n in record.get("line_names") or []],
        "segment": {"start_s": round(start, 3), "seconds": round(seconds, 3)},
        "window": {"x": x, "y": y, "w": w, "h": h, "enlarged": round(1080 / w, 2)},
        "original": {"sha256": sha256_file(original), "width": info["width"], "height": info["height"],
                     "duration": round(info["duration"], 3)},
        "checks": checks, "duration": round(made["duration"], 3), "width": made["width"], "height": made["height"],
        "cut_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return clip


def main() -> None:
    parser = argparse.ArgumentParser(description="Cut one hand-picked film clip for the film sheet.")
    parser.add_argument("original", type=Path)
    parser.add_argument("record", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--start", type=float, required=True)
    parser.add_argument("--seconds", type=float, default=SEGMENT_SECONDS)
    parser.add_argument("--window", required=True, help="x,y,width,height in the original's pixels")
    parser.add_argument("--look", action="store_true", help="one vision call: title, text, mark, presenter")
    a = parser.parse_args()
    x, y, w, h = (int(v) for v in a.window.split(","))
    try:
        print(cut(a.original, json.loads(a.record.read_text(encoding="utf-8")), a.out_dir, a.start, (x, y, w, h),
                  a.seconds, a.look))
    except Refused as e:
        raise SystemExit(f"Refused: {e}") from e


if __name__ == "__main__":
    main()
