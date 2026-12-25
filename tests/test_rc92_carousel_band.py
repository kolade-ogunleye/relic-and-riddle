"""The carousel's photo band keeps the photograph's top (operator's principle, 2026-12-25: the whole subject visible
where feasible, nearly filling the space; docs/reviews/rc92-covers-2026-12-25/carousel.md). The band's crop had been
centred on the median subject and cut the heads of the Colossi."""
import random

import numpy as np
import pytest
from PIL import Image

from src import subject_region as sr
from src.multi_format import MultiFormatGenerator

GEN = MultiFormatGenerator
CARD = {"heading": "The eye of the desert", "body": "A ring of rock forty kilometres across, seen whole from orbit."}
PX = GEN._px(1440)


def _photo(path, size):
    w, h = size
    arr = np.random.default_rng(5).integers(20, 235, (h // 20, w // 20, 3), dtype=np.uint8)
    Image.fromarray(arr).resize(size, Image.Resampling.NEAREST).save(path, quality=95)
    return path


@pytest.mark.parametrize("facebook", [False, True])
@pytest.mark.parametrize("size", [(1200, 2000), (2000, 2000), (2400, 1600), (3600, 1400)])
def test_the_band_keeps_the_top_of_the_photograph(tmp_path, size, facebook):
    sr.clear_cache()
    p = _photo(tmp_path / "p.jpg", size)
    im, lay = GEN()._render_carousel_slide("immersive", p, p, CARD, 1, 5, {}, "", facebook)
    w = next(x for x in lay.meta["windows"] if x.get("construction"))
    s, x, y = w["held"]
    foot = lay.meta["zones"]["band_top"]
    assert lay.problems() == [] and lay.meta["zones"]["mode"] == "zoned"
    assert y >= (0 if facebook else 150)                                      # nothing of its top is cut
    assert (min(foot, y + s * size[1]) - y) / (s * size[1]) >= 0.85          # nor much of its foot
    if w["construction"] == "whole":
        x0, y0, x1, y1 = w["out_box"]
        assert x0 >= PX(GEN.ZONE_SIDE) - 1 and x1 <= 1440 - PX(GEN.ZONE_SIDE) + 1 and y1 <= foot
        assert abs((x0 + x1) / 2 - 720) <= 1
        # as large as it goes: the clear rows' height or the width between the margins
        assert y1 - y0 >= foot - PX(GEN.ZONE_AIR) - 185 or x1 - x0 >= 1440 - 2 * PX(GEN.ZONE_SIDE) - 2


def test_the_zone_window_for_any_shape():
    rng = random.Random(2)
    for _ in range(3000):
        W, H = rng.randint(400, 6000), rng.randint(400, 6000)
        t, f = rng.choice((0.0, rng.random() * 0.5)), rng.choice((0.0, rng.random() * 0.3))
        top, foot = rng.choice((0, 151)), rng.choice((747, 900, 1080))
        k_top = top + 32 if top else 180
        form, (s, x, y) = GEN.zone_window((W, H), (t, f), (0, top, 1440, foot), k_top, PX)
        assert y + t * s * H >= k_top - 33                                    # the first detail stands clear
        shown = (foot - (PX(GEN.HELD_FADE) / 2 if form == "full_width" else PX(GEN.ZONE_AIR)) - y) / (s * H)
        assert shown >= 1 - max(GEN.ZONE_LOSS if form == "full_width" else GEN.FOOT_TRIM, f) - 0.01
        if form == "full_width":
            assert abs(s * W - 1440) < 1 and y <= top and y + s * H >= foot
        else:
            assert s * W <= 1440 - 2 * PX(GEN.ZONE_SIDE) + 1


def test_a_trusted_subject_is_held_whole(tmp_path, monkeypatch):
    p = _photo(tmp_path / "p.jpg", (2000, 2000))
    box = [0.3, 0.05, 0.7, 0.95]
    monkeypatch.setattr(sr, "region", lambda path: {"box": box, "source": "reviewed", "confidence": 1.0, "version": 1,
                                                   "method": "test"})
    held = GEN()._zone_photo(p, (0, 151, 1440, 900), 183, PX)
    assert held is not None and held[3] == "subject"
    s, _x, y = held[1]
    assert y + 0.05 * 2000 * s >= 182 and y + 0.95 * 2000 * s <= 900 - PX(GEN.HELD_FADE) + 1
