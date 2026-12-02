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
        "from PIL import Image, ImageDraw\n"
        "def new_label(d, t):\n"
        "    f = get_font(brand.TEXT_FONT, 31, weight=600)\n"
        "    g = fit_text(d, t, brand.TEXT_FONT, 40, 300, 2, 30)\n"
        "    h = get_font(brand.TEXT_FONT, 31, role='label')\n"
        "    k = get_font(brand.TEXT_FONT, 31, role='headline')\n"
        "    return f, g, h, k\n", encoding="utf-8", newline="\n")
    (src / "design_cards.py").write_text(
        "from PIL import ImageDraw\n"
        "def compose(card):\n"
        "    card.text('x', 'X', brand.TEXT_FONT, 800, 40, (1, 2, 3), 0, 0, ('static',), 'kicker')\n",
        encoding="utf-8", newline="\n")
    monkeypatch.setattr(font_role_sites, "_vocabulary", lambda _tree: {"label", "kicker"})
    untagged, bad = font_role_sites.scan(tmp_path)
    assert sorted((m, line, callee) for m, line, _f, callee in untagged) == [
        ("design_cards", 3, "text"), ("graphics", 3, "get_font"), ("graphics", 4, "fit_text")]
    assert bad == [("graphics", 6, "headline")]


def test_a_raw_pil_font_in_a_drawing_module_is_listed_and_modules_are_derived(tmp_path, monkeypatch):
    """Round 11b, ruling R7 (the reviewer's mutation, RR/mut_lister): a raw ImageFont.truetype appended to the real
    end_card.py is listed beside an untagged get_font; a NEW module that draws is scanned without being listed
    anywhere; a module that never draws is not scanned."""
    src = tmp_path / "src"
    src.mkdir()
    end_card = (ROOT / "src" / "end_card.py").read_text(encoding="utf-8")
    probes = ("\n\ndef _rr_probe_a(d, text):\n"
              "    from PIL import ImageFont\n"
              "    f = ImageFont.truetype(\"fonts/x.ttf\", 37)\n"
              "    d.text((0, 0), text, font=f)\n"
              "\n\ndef _rr_probe_b(d, text):\n"
              "    from .typography import get_font\n"
              "    d.text((0, 0), text, font=get_font(\"display\", 37))\n")
    (src / "end_card.py").write_text(end_card + probes, encoding="utf-8", newline="\n")
    (src / "new_surface.py").write_text(
        "from PIL import ImageDraw\n"
        "from PIL.ImageFont import FreeTypeFont as F\n"
        "def draw(im, t):\n"
        "    ImageDraw.Draw(im).text((0, 0), t, font=F('x.ttf', 41))\n"
        "    return get_font('x', 41)\n", encoding="utf-8", newline="\n")
    (src / "helper_only.py").write_text(
        "def draw(d, t):\n"
        "    draw_run(d, (0, 0), t, get_font('x', 43), (1, 2, 3))\n", encoding="utf-8", newline="\n")
    (src / "no_canvas.py").write_text("def size():\n    return get_font('x', 45)\n", encoding="utf-8", newline="\n")
    monkeypatch.setattr(font_role_sites, "_vocabulary", lambda _tree: set(font_role_sites.LIBASS))
    assert font_role_sites.canvas_modules(tmp_path) == ["end_card", "helper_only", "new_surface"]
    untagged, _bad = font_role_sites.scan(tmp_path)
    n = end_card.count("\n")
    assert sorted((m, line, callee) for m, line, _f, callee in untagged) == [
        ("end_card", n + 5, "truetype"), ("end_card", n + 11, "get_font"), ("helper_only", 2, "get_font"),
        ("new_surface", 4, "F"), ("new_surface", 5, "get_font")]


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
