"""The carousel's photo band fills everything between the masthead and the text, and the photograph keeps its top
(operator rulings, 2026-12-25; docs/reviews/rc92-covers-2026-12-25/carousel.md). The band's crop had been centred on
the median subject and cut the heads of the Colossi; the text now stands low and gives the photograph the room."""
import random

import numpy as np
import pytest
from PIL import Image

from src import subject_region as sr
from src.brand_system import tok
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
@pytest.mark.parametrize("size, form", [((1200, 2000), "upright"), ((1500, 2000), None),
                                        ((2000, 2000), "fill"), ((2400, 1600), "fill"),
                                        ((3000, 1500), "fill"), ((4400, 1400), "wide"), ((5000, 1200), "whole")])
def test_the_band_fills_down_to_the_text_and_the_photograph_keeps_its_top(tmp_path, size, form, facebook):
    sr.clear_cache()
    p = _photo(tmp_path / "p.jpg", size)
    _im, lay = GEN()._render_carousel_slide("immersive", p, p, CARD, 1, 5, {}, "", facebook)
    w = next(x for x in lay.meta["windows"] if x.get("construction"))
    (s, _x, y), (x0, y0, x1, y1) = w["held"], w["out_box"]
    foot = lay.meta["zones"]["band_top"]
    text = [e["box"] for e in lay.elements if e["name"] in ("kicker", "heading", "body")]
    assert lay.problems() == [] and form in (None, w["construction"])
    form = w["construction"]
    assert 0 <= min(b[1] for b in text) - foot <= 4                          # no empty ink between the two
    assert foot >= PX(GEN.band_first("immersive", facebook))
    top = 0 if facebook else 151
    if form == "fill":
        assert (x0, x1, y1) == (0, 1440, foot) and abs(y0 - top) <= 2         # full width, masthead to text
        cut = 1 - (y1 - y0) / (s * size[1])
        lost = (y0 - y) / (s * size[1])                                       # its own first row at the band's top,
        want = max(0.0, min(GEN.TOP_LOSS, cut - GEN.FOOT_LOSS)) if cut <= GEN.ZONE_LOSS else 0.0
        assert lost == pytest.approx(want, abs=0.002)                         # or a tenth lost
        assert cut <= 1 - GEN.ZONE_FULL * (1 - GEN.ZONE_LOSS) and 1 - 1440 / (s * size[0]) <= GEN.SIDE_LOSS
    elif form == "upright":                                                   # its foot gives up the loss, not its top
        assert abs(y - y0) <= 1 and y0 == (PX(GEN.FB_SQUARE_TOP) if facebook else top + 33) and abs(y1 - foot) <= 1
        assert (y1 - y0) / (s * size[1]) == pytest.approx(1 - GEN.ZONE_LOSS, abs=0.01)
        assert abs((x0 + x1) / 2 - 720) <= 1 and x1 - x0 < GEN.ZONE_FULL * 1440
    else:                                                                     # a panorama, on the text's soft edge
        shown = 1.0 if form == "whole" else 1 - GEN.SIDE_LOSS
        assert abs((x1 - x0) / (y1 - y0) - shown * size[0] / size[1]) < 0.02 and (x0, x1) == (0, 1440)
        assert abs(_x + s * size[0] / 2 - 720) <= 1                           # both sides lose the same
        assert y0 >= top and abs(y1 - foot) <= 1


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


@pytest.mark.parametrize("width", [1080, 1440])
def test_the_text_has_the_same_room_at_both_sizes_on_both_copies(width):
    """A pixel lost to rounding set an Instagram stat's number a step smaller, and one gained set the debate heading
    another size at 1080 than at 1440 (joined CI, 2026-12-25)."""
    px = GEN._px(width)
    for facebook in (False, True):
        assert px(GEN.key_line(facebook)) - px(GEN.band_first("immersive", facebook)) == px(488)


def test_the_zone_window_for_any_shape():
    rng = random.Random(2)
    for _ in range(4000):
        W, H = rng.randint(400, 6000), rng.randint(400, 6000)
        t = rng.choice((0.0, rng.random() * 0.9))
        top, foot = rng.choice((0, 151)), rng.choice((747, 943, 1067, 1247))
        k_top = top + 32 if top else 180
        form, (s, x, y), (x0, y0, x1, y1) = GEN.zone_window((W, H), t, (0, top, 1440, foot), k_top, PX)
        if form == "fill":
            assert x <= 0.5 and x + s * W >= 1439.5 and y <= top + 0.5 and y + s * H >= foot - 0.5   # no gap
            assert top - y <= max(t, GEN.TOP_LOSS) * s * H + 0.5               # what is plain at its top, or a tenth
            assert s * W * (1 - GEN.SIDE_LOSS) <= 1441
            assert s * H * max(0.01, 1 - GEN.ZONE_LOSS - t) * GEN.ZONE_FULL <= foot - top + 1
        elif form == "upright":
            assert y0 == k_top and y1 == foot and s * W < GEN.ZONE_FULL * 1440
            assert y0 - y == pytest.approx(t * s * H, abs=1)                    # what is plain, and no more
            assert (y1 - y0) / (s * H) == pytest.approx(1 - GEN.ZONE_LOSS - t, abs=0.01)
        else:                                                                  # a panorama
            assert (x0, x1) == (0, 1440) and y0 >= top and abs((y1 - y0) - s * H) <= 1
            assert (form == "whole") is (W >= GEN.WHOLE_FROM * H)
            assert s * W * (1.0 if form == "whole" else 1 - GEN.SIDE_LOSS) == pytest.approx(1440)


@pytest.mark.parametrize("sizes, across", [(((1000, 1500), (1000, 1500)), True), (((1400, 1400), (1400, 1400)), True),
                                           (((1500, 1000), (1000, 1500)), True), (((1500, 1000), (1600, 1000)), False)])
def test_two_photographs_fill_the_band_side_by_side_or_one_over_the_other(tmp_path, sizes, across):
    sr.clear_cache()
    a, b = (_photo(tmp_path / f"{n}.jpg", q, n) for n, q in enumerate(sizes))
    _im, lay = GEN()._render_carousel_slide("comparison", a, b, CARD, 2, 5, {}, "", False)
    one, two = (w["out_box"] for w in lay.meta["windows"])
    assert (two[0] >= one[2]) is across and (two[1] >= one[3]) is not across
    foot, gutter = lay.meta["zones"]["band_top"], PX(tok("plate.gutter"))
    assert one[:2] == [0, 152] and two[2:] == [1440, foot]                    # nothing of the band is left empty
    for k, win in enumerate((one, two)):                                      # the photo pickers ask this window
        asked, tall = GEN.photo_window("comparison", False, bool(k), pair=(a, b)).size, foot - 152
        least = PX(GEN.band_first("comparison", False)) - 152
        assert asked[0] == win[2] - win[0] and abs(asked[1] / least - (win[3] - win[1]) / tall) <= 0.01
    assert (two[0] - one[2], one[3], two[1]) == (gutter, foot, 152) if across else two[1] - one[3] == gutter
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


def _sky(path, size, cloud, seed=9):
    """An upright photograph whose top `cloud` share is soft cloud: slow swells of grey, no edge."""
    w, h = size
    im = Image.open(_photo(path, size, seed)).convert("RGB")
    n = round(h * cloud)
    swell = Image.fromarray(np.random.default_rng(seed).integers(150, 190, (5, 4, 3), dtype=np.uint8))
    im.paste(swell.resize((w, n), Image.Resampling.BICUBIC), (0, 0))
    im.save(path, quality=95)
    return path


def test_an_empty_top_goes_and_the_photograph_grows(tmp_path):
    """Operator ruling, 2026-12-25: "The Riddle of Borobudur" stood smaller than it had, under a wide cloudy sky."""
    zone, shown = (0, 151, 1440, 1067), {}
    for cloud in (0.0, 0.2):
        p = _sky(tmp_path / f"{cloud}.jpg", (1500, 2000), cloud) if cloud else _photo(tmp_path / "0.jpg", (1500, 2000))
        subj, (s, _x, y), clean, form = GEN()._zone_photo(p, zone, 183, PX)
        shown[cloud] = (form, subj.out_box[2] - subj.out_box[0])
        assert y + cloud * 2000 * s >= 182                                      # the first detail stands clear
    assert shown[0.0][0] == "upright" and shown[0.2] == ("fill", 1440) and shown[0.0][1] < 1440


def test_a_print_is_taken_off_its_even_mount_and_an_object_is_not_cut_from_its_ground(tmp_path):
    from PIL import ImageDraw

    from src.photo_fitness import mount_box
    sheet = Image.new("RGB", (1500, 2200), (244, 240, 230))
    sheet.paste(Image.open(_photo(tmp_path / "print.png", (760, 900))), (370, 560))
    sheet.save(tmp_path / "sheet.png")
    a, b, c, d = mount_box(sheet)
    assert 370 <= a <= 385 and 560 <= b <= 575 and 1115 <= c <= 1130 and 1445 <= d <= 1460
    subj, (s, _x, _y), _clean, _form = GEN()._zone_photo(tmp_path / "sheet.png", (0, 151, 1440, 1067), 183, PX)
    assert (subj.out_box[2] - subj.out_box[0]) >= 740 * s and s > 1                # the print, not its sheet
    skull = Image.new("RGB", (1500, 2200), (244, 240, 230))
    ImageDraw.Draw(skull).ellipse((370, 560, 1130, 1460), fill=(120, 100, 80))
    assert mount_box(skull) is None and mount_box(Image.open(tmp_path / "print.png")) is None
