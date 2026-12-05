"""FX-MAPPHOTO (2026-12-04, Fable pre-read before panel 10): photo hygiene for burned-in corner marks (S8)."""
import numpy as np
from PIL import Image, ImageDraw

from src import brand, hero_window, typography


def _terrain(size=(3000, 1800), seed=5):
    """A satellite-like ground: smooth blotches of brown and grey, no text."""
    rng = np.random.default_rng(seed)
    tone = rng.integers(70, 150, (size[1] // 40, size[0] // 40, 1)).astype(np.float32)
    small = np.clip(tone * np.array([1.1, 0.95, 0.8]), 0, 255).astype(np.uint8)   # brown to grey, as a desert
    return Image.fromarray(small).resize(size, Image.Resampling.BICUBIC)


def _logo(im, corner="bottom-left", text="sentinelhub"):
    """A provider's logotype printed over a corner (mixed case, light ink, no strip behind it)."""
    w, h = im.size
    font = typography.get_font(brand.TEXT_FONT, int(0.03 * h), weight=500)
    d = ImageDraw.Draw(im)
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=font)
    x = int(0.01 * w) if "left" in corner else w - int(0.01 * w) - (x1 - x0)
    y = h - int(0.012 * h) - y1 if "bottom" in corner else int(0.012 * h) - y0
    d.text((x, y), text, font=font, fill=(235, 235, 230))
    return im, y + y0, y + y1


def test_a_logotype_over_a_corner_is_cut_from_every_window():
    im, top, bottom = _logo(_terrain())
    bands = hero_window.corner_marks(im)
    assert bands == [b for b in bands if b[0] == "row"] and len(bands) == 1
    _k, a, b = bands[0]
    assert a < top and b == im.size[1] and b - a <= hero_window.MARK_CUT_MAX * im.size[1]
    _x0, y0, _x1, y1 = hero_window.clean(im)[1]
    assert y0 == 0 and y1 <= top                  # the clean region (every hero crop, covers included) stops above it
    im2, top2, _b2 = _logo(_terrain(seed=8), "top-right", "Copernicus")
    (k2, a2, b2), = hero_window.corner_marks(im2)
    assert a2 == 0 and b2 > _b2


def test_ground_without_a_mark_and_a_caption_set_into_the_picture_are_left():
    assert hero_window.corner_marks(_terrain()) == []
    im = _terrain()
    font = typography.get_font(brand.TEXT_FONT, 54, weight=500)
    ImageDraw.Draw(im).text((1100, 1500), "a caption set in the middle", font=font, fill=(235, 235, 230))
    assert hero_window.corner_marks(im) == []    # not over a corner: photo_text's domain, not a mark
    im = Image.new("RGB", (1600, 1200), (180, 170, 150))
    d = ImageDraw.Draw(im)
    for k in range(10):                          # a row of windows at the foot, one width: no glyphs
        d.rectangle([20 + 60 * k, 1120, 60 + 60 * k, 1180], fill=(40, 40, 40))
    assert hero_window.corner_marks(im) == []


def test_the_corner_mark_detector_is_one_of_the_hero_window_detectors():
    assert hero_window.corner_marks in hero_window.DETECTORS


# ---- round 2 (review of 2026-12-04: M1-M3 and the clean() memo)

def _text(im, xy, text, fill, px=54):
    font = typography.get_font(brand.TEXT_FONT, px, weight=500)
    ImageDraw.Draw(im).text(xy, text, font=font, fill=fill)
    return im


def test_a_glyph_run_clipped_by_the_frame_is_content_not_a_mark():
    """M1: roof tiles, pickets, a mirror frame running off the picture's edge read as a glyph run; a run nearer the
    frame than MARK_FRAME_MIN of its glyph height is no mark (Amber 15, Wieliczka 20, Aswan 14 ...)."""
    im = _terrain()
    font = typography.get_font(brand.TEXT_FONT, 54, weight=500)
    _x0, y0, _x1, _y1 = ImageDraw.Draw(im).textbbox((0, 0), "sentinelhub", font=font)
    _text(im, (40, -y0 - 6), "sentinelhub", (235, 235, 230))       # its tops cut by the top edge
    assert hero_window.corner_marks(im) == []
    assert hero_window.corner_marks(_logo(_terrain())[0])         # a logo set off the frame still is one


def test_a_faint_glyph_run_is_texture_not_printed_ink():
    """M2: paper grain or worn texture is not printed ink: under MARK_CONTRAST_MIN levels the run is no mark."""
    ground = Image.new("RGB", (3000, 1800), (120, 112, 100))
    faint = _text(ground.copy(), (40, 1700), "sentinelhub", (160, 152, 140))      # 40 levels over the ground
    assert hero_window.corner_marks(faint) == []
    strong = _text(ground.copy(), (40, 1700), "sentinelhub", (235, 235, 230))
    assert hero_window.corner_marks(strong)


def test_the_mark_cut_is_taken_once_from_the_files_own_corners():
    """M3: a band whose cut exposes another glyph run on the new edge is not followed by a second cut; the mark cut
    per edge stays within MARK_CUT_MAX of the original height."""
    im, top, _bottom = _logo(_terrain())                          # logo 1 at the foot
    _text(im, (30, 1600), "copernicusdata", (235, 235, 230))      # logo 2 just past MARK_EDGE of the file's foot
    h = im.size[1]
    first = hero_window.corner_marks(im)
    assert first and first[0][1] > 1640                           # only the foot's logo in the file's corners
    hero_window._clean_memo.clear()
    _x0, y0, _x1, y1 = hero_window.clean(im)[1]
    assert y1 >= first[0][1] and h - y1 <= hero_window.MARK_CUT_MAX * h


def test_clean_is_kept_per_picture_and_keyed_by_its_pixels(monkeypatch):
    im, _t, _b = _logo(_terrain())
    hero_window._clean_memo.clear()
    first = hero_window.clean(im)
    calls = []
    monkeypatch.setattr(hero_window, "forbidden", lambda *a, **k: calls.append(1) or [])
    again = hero_window.clean(im.copy())                           # same pixels: no detector runs again
    assert not calls and again[1] == first[1] and again[0].size == first[0].size
    other = _terrain(seed=11)
    hero_window.clean(other)                                       # other pixels: detected afresh
    assert calls
