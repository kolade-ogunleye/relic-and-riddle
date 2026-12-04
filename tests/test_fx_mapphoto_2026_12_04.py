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
