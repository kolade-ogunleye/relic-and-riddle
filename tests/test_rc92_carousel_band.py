"""The carousel's photo band fills everything between the masthead and the text, and the photograph keeps its top
(operator rulings, 2026-12-25; docs/reviews/rc92-covers-2026-12-25/carousel.md). The band's crop had been centred on
the median subject and cut the heads of the Colossi; the text now stands low and gives the photograph the room."""
import random

import numpy as np
import pytest
from PIL import Image

from src import subject_region as sr
from src.multi_format import MultiFormatGenerator

GEN = MultiFormatGenerator
CARD = {"heading": "The eye of the desert", "body": "A ring of rock forty kilometres across, "
                                                    "seen whole only from orbit, and still not explained."}
PX = GEN._px(1440)


def _photo(path, size, seed=5):
    w, h = size
    arr = np.random.default_rng(seed).integers(20, 235, (h // 20, w // 20, 3), dtype=np.uint8)
    Image.fromarray(arr).resize(size, Image.Resampling.NEAREST).save(path, quality=95)
    return path


@pytest.mark.parametrize("facebook", [False, True])
@pytest.mark.parametrize("size, form", [((1200, 2000), "whole"), ((2000, 2000), "fill"), ((2400, 1600), "fill"),
                                        ((3000, 1500), "fill"), ((4400, 1400), "whole")])
def test_the_band_fills_down_to_the_text_and_the_photograph_keeps_its_top(tmp_path, size, form, facebook):
    sr.clear_cache()
    p = _photo(tmp_path / "p.jpg", size)
    _im, lay = GEN()._render_carousel_slide("immersive", p, p, CARD, 1, 5, {}, "", facebook)
    w = next(x for x in lay.meta["windows"] if x.get("construction"))
    (s, _x, y), (x0, y0, x1, y1) = w["held"], w["out_box"]
    foot = lay.meta["zones"]["band_top"]
    text = [e["box"] for e in lay.elements if e["name"] in ("kicker", "heading", "body")]
    assert lay.problems() == [] and w["construction"] == form
    assert 0 <= min(b[1] for b in text) - foot <= 4                          # no empty ink between the two
    assert foot >= PX(GEN.band_first("immersive", facebook))
    top = 0 if facebook else 151
    if form == "fill":
        assert (x0, x1, y1) == (0, 1440, foot) and abs(y0 - top) <= 2         # full width, masthead to text
        cut = 1 - (y1 - y0) / (s * size[1])
        lost = (y0 - y) / (s * size[1])                                       # its own first row at the band's top,
        assert lost == pytest.approx(max(0.0, min(GEN.TOP_LOSS, cut - GEN.FOOT_LOSS)), abs=0.002)   # or a tenth lost
        assert cut <= GEN.ZONE_LOSS and 1 - 1440 / (s * size[0]) <= GEN.SIDE_LOSS
    else:
        assert abs((x1 - x0) / (y1 - y0) - size[0] / size[1]) < 0.02          # all of it
        assert y0 >= (PX(GEN.FB_SQUARE_TOP) if facebook else top) and abs((x0 + x1) / 2 - 720) <= 1
        assert abs(y1 - foot) <= 1                                            # on the text's soft edge
        assert y1 - y0 >= foot - y0 - 2 or x1 - x0 >= 1438


def test_the_text_stands_as_low_as_its_copy_allows(tmp_path):
    p = _photo(tmp_path / "p.jpg", (2400, 1600))
    chh = GEN.CAROUSEL_SIZE[1]
    for facebook, limit in ((False, GEN()._footer_top(chh)), (True, chh - PX(GEN.FB_SQUARE_TOP))):
        for arch, card in (("cover", CARD), ("immersive", CARD), ("debate", dict(CARD, body="Was it built, or did "
                                                                                 "the ground make it?"))):
            sr.clear_cache()
            _im, lay = GEN()._render_carousel_slide(arch, p, p, card, 0 if arch == "cover" else 2, 5, {},
                                                    "Send this on." if arch == "debate" else "", facebook)
            foot = max(e["box"][3] for e in lay.elements if e["name"] != "header_brand")
            assert limit - 80 <= foot <= limit, (arch, facebook)


def test_a_scans_own_frame_is_not_drawn(tmp_path):
    sr.clear_cache()
    inner = Image.open(_photo(tmp_path / "in.png", (2000, 1400)))
    sheet = Image.new("RGB", (2200, 1600), (4, 4, 4))
    sheet.paste(inner, (100, 100))
    sheet.save(tmp_path / "scan.png")
    held = GEN()._zone_photo(tmp_path / "scan.png", (0, 151, 1440, 1067), 183, PX)
    assert held[3] == "fill" and held[2].size[0] <= 2000 and held[2].size[1] <= 1400


def test_the_zone_window_for_any_shape():
    rng = random.Random(2)
    for _ in range(4000):
        W, H = rng.randint(400, 6000), rng.randint(400, 6000)
        t = rng.choice((0.0, rng.random() * 0.5))
        top, foot = rng.choice((0, 151)), rng.choice((747, 943, 1067, 1247))
        k_top = top + 32 if top else 180
        form, (s, x, y), (x0, y0, x1, y1) = GEN.zone_window((W, H), t, (0, top, 1440, foot), k_top, PX)
        if form == "fill":
            assert x <= 0.5 and x + s * W >= 1439.5 and y <= top + 0.5 and y + s * H >= foot - 0.5   # no gap
            assert top - y <= max(t, GEN.TOP_LOSS) * s * H + 0.5               # what is plain at its top, or a tenth
            assert s * W * (1 - GEN.SIDE_LOSS) <= 1441 and s * H * (1 - GEN.ZONE_LOSS) <= foot - top + 1
        else:
            assert x0 >= 0 and y0 >= k_top and x1 <= 1440 and y1 <= foot + 1
            assert abs((x1 - x0) - s * W) <= 1 and abs((y1 - y0) - s * H) <= 1
            assert x1 - x0 >= 1439 or x1 - x0 <= 1440 - 2 * PX(GEN.ZONE_SIDE) + 1


@pytest.mark.parametrize("sizes, across", [(((1000, 1500), (1000, 1500)), True), (((4000, 1400), (4000, 1400)), False)])
def test_two_photographs_stand_where_more_of_both_shows(tmp_path, sizes, across):
    sr.clear_cache()
    a, b = (_photo(tmp_path / f"{n}.jpg", q, n) for n, q in enumerate(sizes))
    _im, lay = GEN()._render_carousel_slide("comparison", a, b, CARD, 2, 5, {}, "", False)
    one, two = (w["out_box"] for w in lay.meta["windows"])
    assert (two[0] >= one[2]) is across and (two[1] >= one[3]) is not across
    assert min(one[1], two[1]) >= 151 and max(one[3], two[3]) <= lay.meta["zones"]["band_top"] + 1
    assert lay.problems() == []


def test_a_trusted_subject_is_held_whole(tmp_path, monkeypatch):
    p = _photo(tmp_path / "p.jpg", (2000, 2000))
    for box in ([0.3, 0.05, 0.7, 0.95], [0.3, 0.55, 0.7, 0.9]):
        monkeypatch.setattr(sr, "region", lambda path, box=box: {"box": box, "source": "reviewed", "confidence": 1.0,
                                                                 "version": 1, "method": "test"})
        held = GEN()._zone_photo(p, (0, 151, 1440, 1067), 183, PX)
        assert held is not None and held[3] == "subject"
        s, _x, y = held[1]
        assert y + box[1] * 2000 * s >= 182 and y + box[3] * 2000 * s <= 1067 - PX(GEN.HELD_FADE) + 1
