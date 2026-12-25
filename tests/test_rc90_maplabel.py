"""rc90 map labels: what a map's label paints (its known ground, its halo, its held plate) never covers another label's
letters, nor the marker it names. Measured on the pixels of the resting frame, not on the boxes the layout used: every
operator run of the Nazca map showed the foot of NAZCA under the ground of "APPROX. LOCATION" while the letters' own
boxes were 16 px apart."""
from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from omission_ledger import omission_ledger
from PIL import Image

from src import brand, graphics
from tests import surface_registry as registry

pytestmark = pytest.mark.usefixtures(omission_ledger.__name__)      # the ledger round each test, as make_all opens it
SIZES = {"9x16": (1080, 1920), "16x9": (1920, 1080)}
STEPS = {"as planned": (), "the qualifier's boost": ("approx",)}


def _rest(monkeypatch, tmp_path, place: dict[str, Any], size) -> tuple[Image.Image, list[tuple[str, Any]]]:
    """(the map's resting frame, its measured labels)."""
    seen: dict[str, Any] = {"plates": []}

    def encode(frames, out, n, width=1080, height=1920):
        for frame in frames:
            seen["last"] = frame
        out.write_bytes(b"x")
        return out
    monkeypatch.setattr(graphics, "_encode", encode)
    monkeypatch.setattr(graphics, "record_contrast",
                        lambda out, frame, plates, rulers=None: seen["plates"].extend(plates))
    monkeypatch.setattr(graphics, "VIDEO_FPS", 1)
    graphics.render_locator(place, tmp_path / "m.mp4", width=size[0], height=size[1])
    return seen["last"].convert("RGB"), [(n, p) for n, p in seen["plates"] if not p.empty]


def covered(frame: Image.Image, plate: Any) -> int:
    """How many of a label's solid letter pixels are not as the label alone leaves them (its own fill)."""
    alone = np.asarray(plate.draw(frame).convert("RGB")).astype(int)
    solid = np.zeros(alone.shape[:2], bool)
    h, w = plate.glyphs.shape
    x, y = plate.origin
    solid[y:y + h, x:x + w] = np.asarray(plate.glyphs)[:solid.shape[0] - y, :solid.shape[1] - x] >= 250
    solid &= np.abs(alone - np.array(plate.fill)).max(2) <= 12
    got = np.asarray(frame).astype(int)
    assert solid.sum() > 50
    return int((np.abs(got - alone).max(2)[solid] > 12).sum())


@pytest.fixture
def world(monkeypatch):
    for target, name, value in registry._synthetic_geo():
        monkeypatch.setattr(target, name, value)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("label,step", [("Nazca", "as planned"), ("Podkamennaya Tunguska", "the qualifier's boost")])
def test_a_regions_name_and_its_qualifier_never_paint_over_each_other(label, size, step, world, monkeypatch, tmp_path):
    boost = graphics.label_boost
    monkeypatch.setattr(graphics, "label_boost", lambda key: 1.3 if key in STEPS[step] else boost(key))
    place = {"lat": 38.3735, "lon": 34.7347, "label": label, "country": "Turkey", "approximate": True,
             "matched": "region"}
    frame, plates = _rest(monkeypatch, tmp_path, place, SIZES[size])
    names = [n for n, _p in plates]
    assert "place" in names and "approx" in names
    lost = {f"{n} {p.text}": c for n, p in plates if hasattr(p, "draw") and (c := covered(frame, p))}
    assert not lost, lost
    # and the disc that stands for the region keeps its whole rim: the qualifier's ground cut its top
    w, h = SIZES[size]
    k = min(w, h) / 1080
    a = np.linspace(0, 2 * np.pi, 180, endpoint=False)
    r = 70 * k - 1.5
    rim = np.asarray(frame)[np.round(h / 2 + r * np.sin(a)).astype(int), np.round(w / 2 + r * np.cos(a)).astype(int)]
    off = np.abs(rim.astype(int) - np.array(brand.GOLD)).max(1) > 60
    assert off.sum() <= 2, np.degrees(a[off])


def test_painted_reach_holds_what_a_name_is_drawn_on():
    """The reach the layout uses, against the pixels a label's ground and its held plate really change."""
    from src.typography import get_font, plan_text
    for width, height in SIZES.values():
        ground = Image.effect_noise((width, height), 40).convert("RGB")
        for px in (27, 36, 64):
            font = get_font(brand.TEXT_FONT, px, weight=700, role="map_label")
            plate = graphics.on_known_ground(ground, lambda g, f=font: plan_text(
                g, (g.width // 2, g.height // 2), "APPROX. LOCATION", f, brand.STONE_LT, "ms", track=4, halo_px=21),
                brand.STONE_LT)
            before = np.asarray(ground).astype(int)
            after = np.asarray(graphics.draw_plate(ground.copy(), plate)).astype(int)
            ys, xs = np.nonzero(np.abs(after - before).max(2) > 0)
            reach = max(plate.box[0] - xs.min(), plate.box[1] - ys.min(), xs.max() + 1 - plate.box[2],
                        ys.max() + 1 - plate.box[3])
            assert 0 < reach <= graphics.painted_reach(px, width), (px, reach)
