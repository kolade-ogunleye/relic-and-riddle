"""Lander ruling, 2026-12-08: the map's scale bar is removed.

It was the brand overhaul's own addition (2026-10-29); no operator or platform asks for it. A viewer of a 50-second
short has about four seconds on a locator map and does not read a ruler: the home's fill, the place's name and the
zoom from the wide view already say where. At continent zoom a bar holds at one latitude only, and it blocked every
map run through the video check. Where a distance matters, the narration says it.

The locator and the route, on both frames, drawn on the observer's synthetic world (tests/surface_registry: no Natural
Earth files, no network): no bar's figures among the words, no .scale.json beside the clip, and no bar's line in the
delivered frame (a run of the bar's own SCALE_LINE colour). On the renderer before the ruling each fails: it wrote a
.scale.json with the bar's box, measured "scale" figures and drew the line.
"""
import json
from pathlib import Path

import numpy as np
import pytest
from omission_ledger import omission_ledger as omission_ledger  # autouse: the ledger round each test, as make_all

from src import brand, graphics

FRAMES = ((1080, 1920), (1920, 1080))
LINE_RUN_PX = 60          # a bar's line was at least 80 px (9:16) / 100 px (16:9) of solid SCALE_LINE


def _longest_line_run(frame: np.ndarray) -> int:
    """The longest horizontal run of the bar's line colour (brand.SCALE_LINE, within 10 per channel) in any row."""
    near = (np.abs(frame[..., :3].astype(int) - np.array(brand.SCALE_LINE[:3])) <= 10).all(axis=2)
    best = 0
    for row in near:
        edges = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
        starts, ends = np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]
        if len(starts):
            best = max(best, int((ends - starts).max()))
    return best


@pytest.mark.parametrize("size", FRAMES, ids=["9x16", "16x9"])
@pytest.mark.parametrize("job", ["map", "route"])
def test_no_map_or_route_draws_a_scale_bar(tmp_path, monkeypatch, job, size):
    from tests.surface_registry import GRAPHIC_INPUTS, _synthetic_geo
    for mod, name, value in _synthetic_geo():
        monkeypatch.setattr(mod, name, value)
    frames: list = []

    def encode(it, out, n, width=None, height=None):
        for im in it:
            frames[:] = [im]
        Path(out).write_bytes(b"")
        return Path(out)
    monkeypatch.setattr(graphics, "_encode", encode)
    out = tmp_path / f"{job}.mp4"
    GRAPHIC_INPUTS[f"render_{job}"](None, out, size)
    assert frames, "nothing drawn"
    sidecar = Path(str(out) + ".scale.json")
    assert not sidecar.exists(), sidecar.read_text(encoding="utf-8")[:200]
    contrast = json.loads(Path(str(out) + graphics.CONTRAST_SIDECAR).read_text(encoding="utf-8"))
    figures = [e["name"] for e in contrast.get("elements") or [] if str(e.get("name", "")).startswith("scale")]
    assert not figures, figures
    run = _longest_line_run(np.asarray(frames[0].convert("RGB")))
    assert run < LINE_RUN_PX, run
