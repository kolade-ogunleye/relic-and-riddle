"""The cover of an upright photograph (operator ruling, 2026-12-25; docs/reviews/rc92-covers-2026-12-25/): the whole
photograph as large as it goes between the top of the 3:4 profile grid and the type, larger still with a reviewed
subject, nothing of it cut in the grid; wide photographs keep the full-width cover; covers already made stay.
"""
import json
import random
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import cover_design as cd
from src import still_layout
from src import subject_region as sr
from src.photo_fitness import UPSCALE_MAX
from src.video_qa import QualityAuditor
from src.visual_engine import VisualEngine, grid_crop, redraw_cover

COPY = {"eyebrow": "LUXOR, EGYPT", "line1": "SHATTERED 27 BC", "line2": "IT SANG AT DAWN",
        "tagline": "WHAT MADE IT SING?"}
PAYLOAD = {"thumbnail": COPY, "narration_script": "It was shattered in 27 BC and it sang at dawn."}


def _photo(path: Path, size, seed=3, sky=0.0) -> Path:
    """A photograph full of detail, its top `sky` share an even field."""
    w, h = size
    arr = np.random.default_rng(seed).integers(20, 235, (h // 20, w // 20, 3), dtype=np.uint8)
    im = Image.fromarray(arr).resize(size, Image.Resampling.NEAREST)
    if sky:
        im.paste((120, 160, 210), (0, 0, w, round(h * sky)))
    im.save(path, quality=95)
    return path


def _cover(tmp_path, size, **kw):
    hero = _photo(tmp_path / "hero.jpg", size, **kw)
    cover, grid = VisualEngine().generate_thumbnails(hero, dict(PAYLOAD), tmp_path / "out")
    return cover, grid, still_layout.load(cover)


@pytest.mark.parametrize("size", [(400, 1700), (1200, 2000), (1500, 2000), (1600, 1600)])
def test_an_upright_photograph_stands_whole_and_fills_the_height_or_the_width(tmp_path, size):
    cover, grid, entry = _cover(tmp_path, size)
    comp = entry["recipe"]["composition"]
    x0, y0, x1, y1 = comp["image_box"]
    top = min(e["box"][1] for e in entry["elements"])
    assert comp["mode"] == "upright" and entry["problems"] == []
    assert comp["source_box"] == [0, 0, *size]                 # whole
    assert abs((x1 - x0) / (y1 - y0) - size[0] / size[1]) < 0.01                     # in its own proportions
    assert y0 >= cd.UPRIGHT_TOP and top - y1 == pytest.approx(cd.UPRIGHT_GAP, abs=12)
    assert y0 <= cd.UPRIGHT_TOP + 1 or x1 - x0 == pytest.approx(1080 - 2 * cd.UPRIGHT_SIDE, abs=1)
    assert max(e["box"][3] for e in entry["elements"]) <= cd.COVER_TYPE_FOOT
    with Image.open(cover) as im:                                                    # plain INK around it, no padding
        for box in ((0, 0, 1080, y0 - 8), (0, y0, x0 - 8, y1), (0, cd.COVER_TYPE_FOOT + 8, 1080, 1920)):
            if box[2] > box[0] and box[3] > box[1]:
                part = np.asarray(im.convert("RGB").crop(box)).astype(int)
                assert np.abs(part - np.array(cd.brand.INK)).max() <= 12
    assert entry["recipe"]["grid_proof"]["ok"]


def test_a_wide_photograph_keeps_the_full_width_cover(tmp_path):
    assert cd.upright((1200, 1000)) and not cd.upright((1210, 1000))
    _, _, entry = _cover(tmp_path, (2000, 1500))
    comp = entry["recipe"]["composition"]
    assert comp["mode"] in ("photo_over_ink", "full_bleed") and comp["image_box"][:3] == [0, 0, 1080]
    assert max(e["box"][3] for e in entry["elements"]) <= cd.COVER_TYPE_FOOT


def test_a_plain_sky_runs_up_above_the_grid_and_detail_never_does(tmp_path):
    _, _, entry = _cover(tmp_path, (1200, 2000), sky=0.2)
    comp = entry["recipe"]["composition"]
    x0, y0, x1, y1 = comp["image_box"]
    assert 0 <= y0 < cd.UPRIGHT_TOP
    assert y0 + 0.2 * (y1 - y0) >= cd.UPRIGHT_TOP                                    # the detail starts in the grid
    assert x1 - x0 > 0.6 * (1152 - cd.UPRIGHT_TOP)


def test_plain_top_ends_at_the_first_edge_in_any_column():
    im = Image.new("RGB", (1000, 2000), (200, 210, 220))
    assert cd.plain_top(im) == 0.0                                                   # nothing but field: no claim
    im.paste((20, 20, 20), (495, 600, 505, 2000))                                    # a mast one hundredth wide
    assert cd.plain_top(im) == pytest.approx(0.3 - cd.PLAIN_KEEP, abs=0.02)
    im.paste((20, 20, 20), (0, 0, 60, 60))
    assert cd.plain_top(im) == 0.0


def test_the_placement_holds_the_subject_in_the_grid_for_any_shape():
    rng = random.Random(1)
    for _ in range(4000):
        sw = rng.randint(300, 8000)
        sh = rng.randint(int(sw / cd.UPRIGHT_MAX) + 1, sw * 5)
        foot, box, room = rng.randint(850, 1200), None, rng.choice((0.0, rng.random() * 0.7))
        if rng.random() < 0.6:
            (a, b), (c, d) = (sorted((rng.random(), rng.random())) for _ in range(2))
            if b - a < 0.03 or d - c < 0.03:
                continue
            box, room = (a, c, b, d), 0.0
        s, x, y = cd.upright_place((sw, sh), box, foot, room)
        w, h = sw * s, sh * s
        q = box or (0.0, room, 1.0, 1.0)
        assert x + q[0] * w >= -1.5 and x + q[2] * w <= 1081.5
        assert y + q[1] * h >= cd.UPRIGHT_TOP - 1.5 and y + q[3] * h <= foot + 1.5
        assert y + h >= foot - 1.5                                                   # it reaches the type
        assert not 1080 - 2 * cd.UPRIGHT_SIDE + 1 < w < 1079 and not 1 < y < cd.UPRIGHT_SIDE - 1   # no sliver of INK
        assert w >= 1079 or abs(x + w / 2 - 540) <= 1                                # centred while it is inset
        whole = cd.upright_place((sw, sh), None, foot, room)[0]
        assert s <= max(UPSCALE_MAX, whole) + 1e-6


def test_a_reviewed_subject_is_drawn_larger_and_whole(tmp_path, monkeypatch):
    focus = {"focus_box": [0.35, 0.3, 0.65, 0.6], "sha256": "x", "reviewed": "test"}
    _, _, plain = _cover(tmp_path, (1500, 2000))
    monkeypatch.setattr(sr, "placement_focus", lambda path, kept=None: focus)
    _, _, entry = _cover(tmp_path, (1500, 2000))
    comp = entry["recipe"]["composition"]
    assert comp["upscale"] > 1.5 * plain["recipe"]["composition"]["upscale"]
    x0, y0, x1, y1 = comp["protected_box"]
    assert x0 >= 0 and x1 <= 1080 and y0 >= cd.UPRIGHT_TOP and y1 <= min(e["box"][1] for e in entry["elements"])
    assert entry["problems"] == [] and entry["recipe"]["grid_proof"]["ok"]


def test_an_essential_photograph_is_never_enlarged(tmp_path):
    src = Image.open(_photo(tmp_path / "small.png", (300, 500))).convert("RGB")
    src.info["essential_full_image"] = True
    lay = still_layout.Layout("cover", (1080, 1920), (60, 440, 1020, 1500))
    cd.render_cover(src.resize((1080, 1920)), COPY, "badge", lay=lay, source=src)
    x0, y0, x1, y1 = lay.meta["composition"]["image_box"]
    assert (x1 - x0, y1 - y0) == (300, 500)


def test_a_transparent_picture_stands_on_the_covers_ground():
    src = Image.new("RGBA", (1000, 1500), (250, 40, 40, 0))                          # hidden red
    src.paste((200, 200, 190, 255), (300, 300, 700, 1300))
    lay = still_layout.Layout("cover", (1080, 1920), (60, 440, 1020, 1500))
    im = cd.render_cover(Image.new("RGBA", (1080, 1920)), COPY, "badge", lay=lay, source=src).convert("RGB")
    x0, y0, x1, _y1 = lay.meta["composition"]["image_box"]
    assert im.getpixel((x0 + 20, y0 + 20)) == cd.brand.INK and im.getpixel(((x0 + x1) // 2, 700))[1] > 150


def test_the_ai_label_stays_on_the_upright_photograph(tmp_path):
    src = Image.open(_photo(tmp_path / "art.png", (1000, 1500))).convert("RGB")
    lay = still_layout.Layout("cover", (1080, 1920), (60, 440, 1020, 1500))
    cd.render_cover(src.resize((1080, 1920)), COPY, "badge", lay=lay, source=src, illustration=True)
    a, b = lay.meta["provenance"]["plate"], lay.meta["composition"]["image_box"]
    assert b[0] <= a[0] and b[1] <= a[1] and a[2] <= b[2] and a[3] <= b[3]


def test_the_grid_file_is_what_the_profile_grid_shows_and_an_older_square_one_still_passes(tmp_path):
    cover, grid, _ = _cover(tmp_path, (1200, 2000))
    with Image.open(cover) as c, Image.open(grid) as g:
        assert g.size == (1080, 1440)
        assert np.abs(np.asarray(g.convert("RGB")).astype(int)
                      - np.asarray(grid_crop(c.convert("RGB"))).astype(int)).mean() < 2
    auditor = QualityAuditor()

    def ratio():
        return [i for i in auditor.audit_thumbnails(None, grid)["issues"] if i["type"] == "invalid_grid_ratio"]
    assert ratio() == []
    with Image.open(cover) as c:
        square = c.crop((0, 420, 1080, 1500))
        square.save(grid)
        assert ratio() == []
        c.save(grid)
        assert ratio()


def test_an_older_recipe_is_read_and_only_a_redraw_changes_its_cover(tmp_path):
    """A cover approved under the old layout is its file; its record, with no upright fields, still redraws."""
    cover, _, entry = _cover(tmp_path, (1200, 2000))
    old = dict(entry["recipe"], composition={"version": "cover-composition-2", "mode": "contain",
                                             "source_size": [1200, 2000], "source_box": [0, 0, 1200, 2000],
                                             "image_box": [367, 528, 713, 1086]})
    side = still_layout.sidecar(cover)
    data = json.loads(side.read_text(encoding="utf-8"))
    data[cover.name]["recipe"] = old
    side.write_text(json.dumps(data), encoding="utf-8")
    before = cover.read_bytes()
    assert still_layout.check(cover) == [] and cover.read_bytes() == before
    new = redraw_cover(cover, old)
    assert new["recipe"]["composition"]["mode"] == "upright" and new["problems"] == []


def test_a_cover_fits_the_shorts_thumbnail_limit(tmp_path):
    from src.visual_engine import save_cover_jpeg
    noise = Image.fromarray(np.random.default_rng(1).integers(0, 255, (1920, 1080, 3), dtype=np.uint8))
    assert save_cover_jpeg(noise, tmp_path / "c.jpg", "reel")["bytes"] <= 2 * 1024 * 1024


@pytest.mark.parametrize("sky, dome, blur", [((110, 150, 200), (205, 125, 70), 0),       # as bright as its sky
                                             ((225, 228, 230), (205, 204, 200), 12),     # pale, out of focus
                                             ((200, 210, 220), (120, 130, 140), 40)])
def test_a_subject_as_bright_as_its_sky_ends_the_plain_top(sky, dome, blur):
    from PIL import ImageDraw, ImageFilter
    im = Image.new("RGB", (1500, 2000), sky)
    ImageDraw.Draw(im).ellipse((450, 300, 1050, 900), fill=dome)
    assert cd.plain_top(im.filter(ImageFilter.GaussianBlur(blur)) if blur else im) <= 300 / 2000


@pytest.mark.parametrize("size, full", [((1900, 1600), True), ((1800, 1600), True),
                                        ((1700, 1600), True), ((1600, 1600), False)])
def test_a_nearly_square_photograph_runs_edge_to_edge_where_it_fits(tmp_path, size, full):
    """Blind raters, 2026-12-25: better than a frame of ink wherever the grid tile still holds the picture."""
    cover, _, entry = _cover(tmp_path, size)
    comp = entry["recipe"]["composition"]
    x0, y0, x1, y1 = comp["image_box"]
    assert ((x0, x1) == (0, 1080)) is full and comp["mode"] == "upright" and entry["problems"] == []
    if full:
        assert y0 >= cd.UPRIGHT_TOP
        assert (comp["source_box"][3] - comp["source_box"][1]) / size[1] >= 1 - cd.UPRIGHT_SPILL - cd.UPRIGHT_CROP
        with Image.open(cover) as im:                                        # its foot fades out, as a wide one's does
            low = np.asarray(im.convert("RGB").crop((0, y1 - 8, 1080, y1))).astype(int)
        assert np.abs(low - np.array(cd.brand.INK)).mean() < 12
