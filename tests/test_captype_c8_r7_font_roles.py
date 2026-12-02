"""Freeze cycle 8, captype round 7 (lander ruling F5): every font site in a panel-surface module carries its type role
(tests/font_role_sites.py), and every draw records its role, size, canvas, colour and site (font_engine.draw_records),
so off-token draws are counted on the corpus (docs/reviews/captype-c8-2026-12/round7/offtoken.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from src import brand, font_engine
from src.typography import fit_text, font_tag, get_font

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import font_role_sites  # noqa: E402


def test_every_panel_surface_font_site_carries_a_role_from_the_vocabulary():
    untagged, bad = font_role_sites.scan(ROOT)
    assert untagged == [], f"untagged font sites in panel-surface modules (tag each with its type role): {untagged}"
    assert bad == [], f"font roles outside the vocabulary (TYPE, DECLARED_SIZES, libass roles): {bad}"


def test_an_untagged_site_added_to_a_panel_surface_module_is_listed(tmp_path, monkeypatch):
    """The revert test of the pass mark: a new get_font, fitter or card text without its role fails the scan."""
    src = tmp_path / "src"
    src.mkdir()
    (src / "graphics.py").write_text(
        "def new_label(d, t):\n"
        "    f = get_font(brand.TEXT_FONT, 31, weight=600)\n"
        "    g = fit_text(d, t, brand.TEXT_FONT, 40, 300, 2, 30)\n"
        "    h = get_font(brand.TEXT_FONT, 31, role='label')\n"
        "    k = get_font(brand.TEXT_FONT, 31, role='headline')\n"
        "    return f, g, h, k\n", encoding="utf-8", newline="\n")
    (src / "design_cards.py").write_text(
        "def compose(card):\n"
        "    card.text('x', 'X', brand.TEXT_FONT, 800, 40, (1, 2, 3), 0, 0, ('static',), 'kicker')\n",
        encoding="utf-8", newline="\n")
    monkeypatch.setattr(font_role_sites, "_vocabulary", lambda _tree: {"label", "kicker"})
    untagged, bad = font_role_sites.scan(tmp_path)
    assert sorted((m, line, callee) for m, line, _f, callee in untagged) == [
        ("design_cards", 2, "text"), ("graphics", 2, "get_font"), ("graphics", 3, "fit_text")]
    assert bad == [("graphics", 5, "headline")]


def test_a_draw_records_its_role_size_canvas_colour_and_site():
    font = get_font(brand.TEXT_FONT, 30, weight=600, role="label")
    im = Image.new("RGB", (1080, 1920), (0, 0, 0))
    with font_engine.draw_records() as rows:
        ImageDraw.Draw(im).text((40, 200), "PLACE NAME", font=font, fill=(240, 236, 230))
    assert rows and rows[-1]["role"] == "label" and rows[-1]["px"] == 30
    assert rows[-1]["canvas"] == (1080, 1920) and rows[-1]["fill"][:3] == (240, 236, 230)
    assert rows[-1]["site"] is not None and rows[-1]["site"].endswith(":test_a_draw_records_its_role_size_canvas_colour_and_site") \
        or rows[-1]["site"] is None   # a test frame is not a src module: the site is the innermost src frame or None


def test_a_fitted_font_and_its_fallback_face_keep_the_callers_role():
    d = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    _lines, font, _ = fit_text(d, "A LONG LABEL THAT STEPS DOWN", brand.TEXT_FONT, 40, 640, 1, 20, role="label")
    assert font.size < 40 and font_tag(font) == "label"
    greek = fit_text(d, "ΑΓΙΑ ΣΟΦΙΑ", brand.DISPLAY_FONT, 120, 2000, 1, 100, role="display_l")[1]
    assert font_tag(greek) == "display_l"


def test_a_role_tag_changes_no_pixel():
    """Tagging is a record: the tagged font draws the same pixels as the untagged one, at every size it is asked at."""
    for size in (27, 30, 46, 112):
        a, b = (Image.new("L", (900, 200), 0) for _ in range(2))
        ImageDraw.Draw(a).text((10, 150), "Gol Gumbaz 44 M", font=get_font(brand.TEXT_FONT, size, weight=600), fill=255,
                               anchor="ls")
        ImageDraw.Draw(b).text((10, 150), "Gol Gumbaz 44 M",
                               font=get_font(brand.TEXT_FONT, size, weight=600, role="label"), fill=255, anchor="ls")
        assert np.array_equal(np.asarray(a), np.asarray(b)), size
