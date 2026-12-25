"""
src/label_frames.py
===================
Whether a master shows each picture's word (ai_label.LABELS) on every frame the picture is on screen, read from the
frames themselves (rc92). The composition record says only which frames each picture is on ("scene_frames", the loop
bridge's included); which word a picture needs comes from its own records, and whether it is there from the pixels.

The badge is Bone letters on a dark plate at a fixed place (video_composer.recon_badge_geometry), so on a labelled frame
the letters' pixels are far lighter than the plate's around them, and on any other the two are much alike.
"""

from __future__ import annotations

import functools
import json
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

# Measured on 25 December 2026 through the delivery encode, both words on 9:16 and 16:9, over ten pictures (white,
# black, grey, a gradient, checks of 3, 8 and 24 px, three film frames). The letters are lighter than the plate by 183
# to 225 (0-255) where the word asked for is drawn, by 70 to 125 where the other word is, by -53 to 36 where none is;
# the plate's mean is at most 51 under its own word. STEP stands midway between the first two.
STEP = 154
PLATE_MAX = 75


@functools.lru_cache(maxsize=16)
def _masks(word: str, width: int, height: int, corner: str) -> tuple[tuple[int, int, int, int], np.ndarray, np.ndarray]:
    """((x, y, w, h) of the badge, its letters' pixels, its plate's pixels clear of them), read off the badge as libass
    draws it from the composer's own file (video_composer.badge_sheet) on a black and on a white frame: the letters
    are what is light on black, the plate what is dark on white."""
    import tempfile

    from PIL import Image, ImageFilter

    from .config import FONTS_DIR
    from .video_composer import badge_sheet, recon_badge_geometry, subtitles_filter
    x0, y0, x1, y1 = recon_badge_geometry(width, height, corner, word)["box"]
    x, y, w, h = x0 // 2 * 2, y0 // 2 * 2, (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    grounds = []
    with tempfile.TemporaryDirectory(prefix="badge-") as folder:
        sheet = Path(folder) / "badge.ass"
        sheet.write_text(badge_sheet(word, corner, width, height), encoding="utf-8")
        for ground in ("black", "white"):
            run = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                  f"color=c={ground}:s={width}x{height}:r=30", "-frames:v", "1", "-vf",
                                  f"format=gbrp,{subtitles_filter(sheet, FONTS_DIR)},crop={w}:{h}:{x}:{y},format=gray",
                                  "-f", "rawvideo", "-"], capture_output=True, timeout=120)
            if run.returncode or len(run.stdout) != w * h:
                raise ValueError(f"the badge could not be drawn: {run.stderr[-160:].decode('utf-8', 'replace')}")
            grounds.append(np.frombuffer(run.stdout, np.uint8).reshape(h, w))
    letters = grounds[0] > 200
    near = np.asarray(Image.fromarray((grounds[0] > 40).astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(7))) > 0
    plate = np.asarray(Image.fromarray((grounds[1] < 100).astype(np.uint8) * 255).filter(ImageFilter.MinFilter(5))) > 0
    if not letters.any() or not (plate & ~near).any():
        raise ValueError(f"the badge {word} drew no letters or no plate")
    return (x, y, w, h), letters, plate & ~near


@functools.lru_cache(maxsize=16)
def _drawn(master: str, _stamp: tuple[int, int], word: str, corner: str) -> tuple[bool, ...]:
    """Per frame of `master`, whether `word`'s badge stands in `corner`. Raises when the file cannot be decoded."""
    from .footage import probe
    info = probe(Path(master))
    (x, y, w, h), letters, plate = _masks(word, info["width"], info["height"], corner)
    run = subprocess.run(["ffmpeg", "-v", "error", "-protocol_whitelist", "file", "-i", master, "-an", "-vf",
                          f"crop={w}:{h}:{x}:{y}", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray",
                          "-"],
                         capture_output=True, timeout=900)
    if run.returncode or not run.stdout:
        raise ValueError(f"the master's frames could not be read: {run.stderr[-160:].decode('utf-8', 'replace')}")
    a = np.frombuffer(run.stdout, np.uint8).reshape(-1, h, w)
    light, dark = a[:, letters].mean(axis=1), a[:, plate].mean(axis=1)
    return tuple(bool(v) for v in (light - dark >= STEP) & (dark <= PLATE_MAX))


def word_for(scene: str) -> str:
    """The word a composed scene must carry, by its own records: AI-GENERATED, RECONSTRUCTION, or "" for none. A film
    clip that is not shown to be real or AI-made (its record gone or damaged too) needs RECONSTRUCTION."""
    from .ai_label import LABELS, on_screen
    verdict = on_screen(scene)[0]
    if Path(scene).stem.startswith("footage_") and verdict not in ("real", "ai"):
        verdict = "reconstruction"
    return LABELS.get(verdict, "")


def unlabelled(master: Path, spans: list[list[Any]], frames=_drawn) -> list[dict[str, Any]]:
    """Each picture that needs a word and is on screen without it: {"scene", "word", "frames": [first, last], "count"}.
    A frame a graphic shares in a dissolve is not asked for one (the badge yields to it: RECON_BADGE_RULE)."""
    from .video_composer import RECON_BADGE_CORNERS
    stat = Path(master).stat()
    graphics = {n for scene, a, b in spans if Path(scene).stem.startswith("graphic_") for n in range(a, b)}
    missing: dict[tuple[str, str], set[int]] = {}
    for scene, first, past in spans:
        word = word_for(scene)
        if not word:
            continue
        seen = [frames(str(master), (stat.st_mtime_ns, stat.st_size), word, c) for c in RECON_BADGE_CORNERS[:1]]
        bare = {n for n in range(first, past) if n not in graphics and not any(n < len(s) and s[n] for s in seen)}
        if bare:
            seen = [frames(str(master), (stat.st_mtime_ns, stat.st_size), word, RECON_BADGE_CORNERS[1])]
            bare = {n for n in bare if not (n < len(seen[0]) and seen[0][n])}
        if bare:
            missing.setdefault((Path(scene).name, word), set()).update(bare)
    return [{"scene": s, "word": w, "frames": [min(f), max(f)], "count": len(f)} for (s, w), f in missing.items()]


def reused(report_path: Path, master_sha256: str, need: list[list[Any]]) -> list[dict[str, Any]] | None:
    """What an earlier release report found for these very bytes, pictures and words; None when it says nothing."""
    try:
        checks = json.loads(Path(report_path).read_text(encoding="utf-8"))["checks"]
        found = next(c["measurement"] for c in checks if c["name"] == "screen_labels")
        return found["unlabelled"] if [found["master_sha256"], found["need"]] == [master_sha256, need] else None
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
