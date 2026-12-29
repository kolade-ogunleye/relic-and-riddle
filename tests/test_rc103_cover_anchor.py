"""One place for every cover's type (operator, 2026-12-28): side by side in the profile grid, the text of the covers
stands at one height whatever the photograph's shape, the headline's rows, an accent or a missing line.
"""
import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import cover_design as cd
from src.still_layout import Layout

TWO = {"eyebrow": "LUXOR, EGYPT", "line1": "SHATTERED 27 BC", "line2": "IT SANG AT DAWN",
       "tagline": "WHAT MADE IT SING?"}
PLAIN = {"eyebrow": "SAHARA DESERT", "line1": "THE GIANT EYE", "line2": "IN THE SAND", "tagline": "METEOR OR VOLCANO?"}
THREE = {"eyebrow": "ANCIENT MEDICINE", "line1": "ANCIENT SKULL SURGERY", "line2": "WITH 80% SURVIVAL",
         "tagline": "PARACAS PENINSULA"}
ACCENTS = {"eyebrow": "NEVŞEHİR, TÜRKİYE", "line1": "ÇATALHÖYÜK, QUARRY", "line2": "OF ÉTIENNE'S SAINTS",
           "tagline": "WHO CARVED IT?"}
SHAPES = [(3000, 1000), (2000, 1330), (1600, 1500), (1500, 2000), (500, 1900)]


def _photo(size, seed=3):
    w, h = size
    arr = np.random.default_rng(seed).integers(20, 235, (max(1, h // 40), max(1, w // 40), 3), dtype=np.uint8)
    return Image.fromarray(arr).resize(size, Image.Resampling.NEAREST).convert("RGBA")


def _cover(size, copy, style="badge", tight=False):
    lay = Layout("cover", (1080, 1920), (60, 440, 1020, 1500), tight=tight)
    im = cd.render_cover(Image.new("RGBA", (1080, 1920)), copy, style, lay=lay, source=_photo(size), tight=tight)
    return im, lay


def _base(plate):
    assert plate.anchor[1] == "s"
    return round(plate.xy[1])


def _bases(lay, name):
    return [_base(p) for p in lay.meta["plates"][name]]


@pytest.mark.parametrize("copy", [TWO, PLAIN, THREE, ACCENTS], ids=["comma", "plain", "three", "accents"])
@pytest.mark.parametrize("size", SHAPES)
def test_the_eyebrow_stands_at_one_height_whatever_the_photograph(size, copy):
    _, lay = _cover(size, copy)
    assert _bases(lay, "eyebrow") == [cd.COVER_EYEBROW_BASE]
    assert "type_lifted" not in lay.meta and lay.problems() == []
    left = {round(p.xy[0]) for n in ("title_1", "tagline") for p in lay.meta["plates"][n][:1]}
    assert left == {cd.COVER_MARGIN}


def test_two_covers_of_other_shapes_have_every_line_at_the_same_height():
    lays = [_cover(size, copy)[1] for size, copy in ((SHAPES[1], PLAIN), (SHAPES[3], TWO), (SHAPES[2], PLAIN))]
    for name in ("eyebrow", "title_1", "title_2", "tagline"):
        assert len({b for lay in lays for b in _bases(lay, name)}) == 1, name


@pytest.mark.parametrize("size", SHAPES)
def test_the_photograph_ends_at_one_line_over_the_type(size):
    ends = {}
    for copy in (TWO, THREE):
        _, lay = _cover(size, copy)
        ends[copy["eyebrow"]] = lay.meta["composition"]["image_box"][3]
        assert ends[copy["eyebrow"]] in (cd.COVER_TYPE_TOP - cd.UPRIGHT_GAP, cd.COVER_TYPE_TOP - cd.COVER_INK_CLEAR)
    assert len(set(ends.values())) == 1            # the headline's length moves neither the type nor the photograph


@pytest.mark.parametrize("style", ["badge", "lower_third", "depth_sandwich"])
@pytest.mark.parametrize("tight", [False, True])
def test_every_hung_style_keeps_the_place_and_the_safe_square(style, tight):
    for copy in (PLAIN, THREE):
        _, lay = _cover((2000, 1330), copy, style, tight)
        lift = lay.meta.get("type_lifted", 0)
        assert _bases(lay, "eyebrow") == [cd.COVER_EYEBROW_BASE - lift] and (lift == 0 or style == "depth_sandwich")
        assert max(p.box[3] for ps in lay.meta["plates"].values() for p in ps) <= cd.COVER_TYPE_FOOT


def test_a_headline_over_two_rows_takes_the_smaller_size_and_ends_in_the_square():
    _, lay = _cover(SHAPES[1], THREE)
    rec = lay.meta["lockup"]
    assert rec["tier"] == 1 and rec["stepped_for_rows"] and max(_bases(lay, "tagline")) <= cd.COVER_TYPE_FOOT
    assert lay.meta["grid_proof"]["ok"]            # still over the grid tile's size floor
    assert "stepped_for_rows" not in _cover(SHAPES[1], TWO)[1].meta["lockup"]


def test_a_cover_without_an_eyebrow_keeps_its_headline_in_place():
    _, lay = _cover(SHAPES[1], dict(PLAIN, eyebrow=""))
    assert _bases(lay, "title_1") == _bases(_cover(SHAPES[1], PLAIN)[1], "title_1")


def _rows(copy, repeat=1):
    rows, _ = cd._rows(Image.new("RGBA", (1080, 1920)), copy, 912, "badge", False)
    title = [r for r in rows if r["name"] == "title_2"]
    return rows[:-1] + title * (repeat - 1) + rows[-1:]


def test_a_block_too_tall_for_the_square_is_lifted_by_what_is_over():
    rows = [dict(r) for r in _rows(PLAIN, repeat=4)]
    top, low, lift = cd._hang(rows)
    assert lift > 0 and low == cd.COVER_TYPE_FOOT and top == cd.COVER_TYPE_TOP - lift
    assert rows[0]["base"] == cd.COVER_EYEBROW_BASE - lift


def test_no_accent_touches_the_line_above_it():
    rows = _rows(ACCENTS)
    cd._hang(rows)
    lines: dict[int, list[int]] = {}
    for r in rows:
        box = r["font"].getbbox(r["text"], anchor="ls")
        a, b = lines.get(r["base"], [9999, 0])
        lines[r["base"]] = [min(a, r["base"] + box[1]), max(b, r["base"] + box[3])]
    spans = [lines[b] for b in sorted(lines)]
    assert all(under[0] - over[1] >= cd.ROW_CLEAR for over, under in zip(spans, spans[1:], strict=False))


def test_the_type_top_is_the_eyebrows_cap_line():
    from src import brand
    from src.typography import get_font
    font = get_font(brand.TEXT_FONT, cd.EYEBROW_PX, weight=800, role="kicker")
    assert cd.COVER_TYPE_TOP == cd.COVER_EYEBROW_BASE - cd.cap_h_of(font)


def _composition(photo, focus=None):
    lay = Layout("cover", (1080, 1920), (60, 440, 1020, 1500))
    im = cd.render_cover(Image.new("RGBA", (1080, 1920)), TWO, "badge", lay=lay, source=photo, focus=focus)
    return im.convert("RGB"), lay.meta["composition"], lay


@pytest.mark.parametrize("width", [1060, 1090, 1130])
def test_a_nearly_square_photograph_fills_the_width_down_to_the_common_line(width):
    _, comp, lay = _composition(_photo((2 * width, 2000)))
    assert comp["image_box"] == [0, cd.UPRIGHT_TOP, 1080, cd.COVER_TYPE_TOP - cd.COVER_INK_CLEAR]
    x0, y0, x1, y1 = comp["source_box"]
    assert (x0, y0, x1) == (0, 0, 2 * width)                          # nothing of its top or sides
    assert y1 / 2000 >= 1 - cd.UPRIGHT_SPILL - cd.UPRIGHT_CROP - 0.002 and lay.problems() == []


def _figure(size, head, ground=(150, 180, 215), texture=0):
    """A statue in front of an even sky (or, `texture`, a rough wall), its head `head` of the height under the top."""
    w, h = size
    rng = np.random.default_rng(5)
    arr = np.full((h // 20, w // 20, 3), ground, dtype=np.int16)
    if texture:
        arr += rng.integers(-texture, texture, (*arr.shape[:2], 1), dtype=np.int16)
    im = Image.fromarray(arr.clip(0, 255).astype(np.uint8)).resize(size, Image.Resampling.NEAREST)
    stone = _photo(size, seed=9).convert("RGB")
    mask, y = Image.new("L", size, 0), round(head * h)
    d = ImageDraw.Draw(mask)
    d.ellipse((0.4 * w, y, 0.6 * w, y + 0.24 * h), fill=255)
    d.rectangle((0.28 * w, y + 0.22 * h, 0.72 * w, h), fill=255)
    im.paste(stone, mask=mask)
    return im.convert("RGBA")


@pytest.mark.parametrize("width", [1060, 1090, 1130])
@pytest.mark.parametrize("head", [0.0, 0.02, 0.03])
@pytest.mark.parametrize("texture", [0, 60])
def test_a_head_near_the_top_edge_is_never_cut(width, head, texture):
    _, comp, _ = _composition(_figure((2 * width, 2000), head, texture=texture))
    x0, y0, x1, y1 = comp["image_box"]
    assert comp["source_box"][1] == 0 and y0 + head * 2000 * (x1 - x0) / (2 * width) >= cd.UPRIGHT_TOP - 1


def test_a_plain_sky_gives_height_over_the_grid_and_the_head_stays_in_it():
    _, comp, lay = _composition(_figure((2120, 2000), 0.07))
    x0, y0, x1, y1 = comp["image_box"]
    assert (x0, x1, y1) == (0, 1080, cd.COVER_TYPE_TOP - cd.COVER_INK_CLEAR) and y0 < cd.UPRIGHT_TOP - 10
    assert y0 + 0.07 * 2000 * 1080 / 2120 >= cd.UPRIGHT_TOP and comp["source_box"][1] == 0
    assert comp["source_box"][3] / 2000 > 1 - cd.UPRIGHT_SPILL - cd.UPRIGHT_CROP + 0.02       # less goes at the foot
    assert lay.problems() == []


def test_no_other_shape_is_cropped():
    for size in ((2000, 2000), (2080, 2000), (1500, 2000)):
        _, comp, _ = _composition(_photo(size))
        assert comp["source_box"] == [0, 0, *size] and comp["image_box"][2] < 1080


def test_a_crop_the_subject_rules_refuse_leaves_the_photograph_whole():
    photo = Image.new("RGBA", (2120, 2000), (120, 120, 120, 255))      # all there is to see lies under the fade
    photo.paste(_photo((2120, 460)), (0, 1540))
    photo.paste((20, 20, 20, 255), (0, 0, 40, 40))                     # a mark: its top is not plain
    _, comp, _ = _composition(photo)
    assert comp["source_box"] == [0, 0, 2120, 2000] and comp["image_box"][0] > 0


def test_a_nearly_square_photographs_black_border_is_cut_away():
    photo = _photo((2120, 2000))
    bordered = Image.new("RGBA", photo.size, (0, 0, 0, 255))
    bordered.paste(photo.crop((24, 24, 2096, 1976)), (24, 24))
    im, comp, _ = _composition(bordered)
    assert (comp["image_box"][0], comp["image_box"][2]) == (0, 1080)
    x0, y0, x1, _y1 = comp["source_box"]
    assert x0 >= 16 and x1 <= 2104 and y0 >= 16
    assert np.asarray(im.crop((0, cd.UPRIGHT_TOP + 2, 6, cd.UPRIGHT_TOP + 600))).max(axis=-1).mean() > 40


def test_the_cached_covers_key_holds_the_code_that_places_them():
    import re
    from pathlib import Path
    source = Path("main.py").read_text(encoding="utf-8")
    key = source[source.index("packaging_inputs = {"):source.index('"thumbnails", packaging_inputs')]
    rules = re.search(r'"rules": file_inputs\(\[(.*?)\]\)', key, re.S)
    assert rules and all(f"src/{name}.py" in rules[1] for name in ("cover_design", "photo_fitness", "visual_engine"))
