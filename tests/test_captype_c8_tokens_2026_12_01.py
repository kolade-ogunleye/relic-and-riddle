"""Freeze cycle 8, stream captype item 2 (2026-12-01): type tokens by construction, enforced at render.

Panel 9 class 4 (TY-R5-STAT, TY-R5-CTA, TY-D1, TY-A1 / TY-R10-MONO / TY-R1-DATA, TY-F1, TY-R3-BREAK). Each test fails
when its rule is reverted (the hand-back's revert table names the row).
"""
from __future__ import annotations

import os

os.environ.setdefault("FONT_SIZE", "80")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from src import brand, brand_system  # noqa: E402
from src.typography import cap_height, get_font, role_font  # noqa: E402

CW = 1440


def _gap_over_cap(text: str, px: int = 28) -> float:
    """The widest blank column run inside `text`'s drawn ink, over the font's cap height (the word space as drawn)."""
    f = get_font(brand.DATA_FONT, px, weight=600)
    im = Image.new("L", (int(f.getlength(text)) + 80, px * 4), 0)
    ImageDraw.Draw(im).text((20, px * 3), text, font=f, fill=255, anchor="ls")
    cols = np.where((np.asarray(im) > 100).any(0))[0]
    return (int(np.diff(cols).max()) - 1) / cap_height(f)


# ------------------------------------------------------------------ R1: the data face's unit space (data.unit_gap)
@pytest.mark.parametrize("text", ["100 KM", "40 MI", "0 M", "200 KM", "1,000 FT"])
def test_data_label_unit_space_is_at_most_half_a_cap(text):
    """TY4 (panel 9 TY-A1): a figure and its unit in the data face are joined at data.unit_gap (0.25 em, ~0.36 cap),
    never the fixed-pitch face's whole word space (0.95-1.05 cap at base)."""
    assert _gap_over_cap(text) <= 0.5


def test_data_label_space_before_a_non_unit_word_is_kept():
    """Only a figure's unit is joined: a year before a word that is no unit keeps the face's word space."""
    assert _gap_over_cap("2019 CC") > 0.8


def test_data_label_measure_matches_its_draw():
    """The closed space is the same in every measure: getlength, getbbox and the drawn ink agree (a label placed by its
    measured box is drawn where it was measured: the scale bar's ink edge on its tick)."""
    f = get_font(brand.DATA_FONT, 28, weight=600)
    im = Image.new("L", (300, 80), 0)
    ImageDraw.Draw(im).text((20, 60), "100 KM", font=f, fill=255, anchor="ls")
    cols = np.where((np.asarray(im) > 60).any(0))[0]
    box = f.getbbox("100 KM", anchor="ls")
    assert abs((cols.max() - cols.min() + 1) - (box[2] - box[0])) <= 2
    assert f.getlength("100 KM") < f.getlength("100 K") + f.getlength("M")   # narrower than the plain advance


# ------------------------------------------------------------------ R2: the token guard (role_font, every draw)
def test_role_font_refuses_a_size_off_the_tiers():
    with pytest.raises(brand_system.TokenRefused):
        role_font(brand.DISPLAY_FONT, "display_m", "carousel", px=137.4, width=CW)   # Aswan 07's CTA at 0.92 x 149.3


def test_role_font_gives_each_tier():
    for tier, want in enumerate(brand_system.role_sizes("display_m", "carousel", CW)):
        assert role_font(brand.DISPLAY_FONT, "display_m", "carousel", tier, CW).size == pytest.approx(want, abs=0.01)


def test_every_draw_of_a_role_font_is_checked():
    """The render-time check: a role's font whose size is not that role's token is refused at the draw itself."""
    f = role_font(brand.DISPLAY_FONT, "display_m", "carousel", 0, CW)
    f._rr_role = ("kicker", "carousel", CW, None, "test")   # the same 149.3 px drawn as a kicker: off its token
    with pytest.raises(brand_system.TokenRefused):
        ImageDraw.Draw(Image.new("RGB", (400, 200))).text((10, 150), "AB", font=f, fill=(255, 255, 255))


def test_colour_off_its_role_is_refused():
    # restated 2026-12-01 (lander ruling F5 on the independent review: the colour is checked at every draw that passes
    # one): display_m takes GOLD for the ruled debate lockup (V10, ACCENT_LOCKUPS), so the refused colour is one off the
    # palette roles; which run is gold stays the accent rule's check
    assert brand_system.token_problem("display_m", "carousel", 149.333, CW, colour=(10, 200, 10))
    assert not brand_system.token_problem("display_m", "carousel", 149.333, CW, colour=brand.BONE)
    assert not brand_system.token_problem("display_m", "carousel", 149.333, CW, colour=brand.GOLD)


def test_declared_last_resort_is_named_never_implied():
    off = 140 * 4 / 3
    assert brand_system.token_problem("display_xl", "carousel", off, CW)
    assert not brand_system.token_problem("display_xl", "carousel", off, CW, declared="display_xl.last_resort")


# ------------------------------------------------------------------ R3: the carousel stack on its tokens
def _rows(**kw):
    from src.multi_format import MultiFormatGenerator as G
    px = G._px(CW)
    d = ImageDraw.Draw(Image.new("RGB", (CW, 1800)))
    width = CW - 2 * px(G.MARGIN)
    args = dict(heading="", body="", kicker="", stat="", h_spec=(112, 60), b_lines=3, two_tone=False, scale=1.0)
    args.update(kw)
    return G()._rows(d, px, args.pop("heading"), args.pop("body"), width, **args)[0]


@pytest.mark.parametrize("scale", [1.0, 0.92, 0.84, 0.76, 0.7])
def test_kicker_on_its_token_at_every_scale(scale):
    rows = _rows(kicker="YOUR TAKE", heading="AN ENDURING MYSTERY", scale=scale)
    k = next(r for r in rows if r["name"] == "kicker")
    assert k["font"].size == pytest.approx(brand_system.role_px("kicker", "carousel", 0, CW), abs=0.01)


@pytest.mark.parametrize("scale", [1.0, 0.92, 0.84])
def test_debate_heading_on_display_m_and_its_gold_payoff(scale):
    """TY-R5-CTA: the debate / CTA heading on display_m's tiers at every stack scale. Lander ruling V10 (2026-12-01):
    the debate heading is a gold LOCKUP on purpose (its payoff run gold; ACCENT_RULE lists it), so TY-D1's bone
    heading was withdrawn."""
    rows = _rows(heading="AN ENDURING MYSTERY", two_tone=True, scale=scale)
    heads = [r for r in rows if r["name"] == "heading"]
    sizes = brand_system.role_sizes("display_m", "carousel", CW)
    assert heads and all(any(abs(r["font"].size - s) < 0.01 for s in sizes) for r in heads)
    assert any(tuple(r["fill"][:3]) == tuple(brand.GOLD[:3]) for r in heads)


def test_the_printed_accent_rule_names_every_lockup_the_carousel_gilds():
    """Lander ruling V10: brand_system.ACCENT_RULE (printed on the board's row 13) names each carousel renderer that
    sets its heading as a two-tone lockup (_slide_text two_tone=True): the cover and the debate slide."""
    import ast
    import inspect

    from src import multi_format
    tree = ast.parse(inspect.getsource(multi_format))
    gilded = set()
    # int6 merge (2026-12-02): layout's zoned renderers draw through a nested `text` closure; the renderer is the class
    # method that holds it, so only the class's own methods are named
    methods = [fn for cls in ast.walk(tree) if isinstance(cls, ast.ClassDef) for fn in cls.body
               if isinstance(fn, ast.FunctionDef)]
    for fn in methods:
        if True:
            for call in ast.walk(fn):
                if (isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "_slide_text"
                        and any(k.arg == "two_tone" and isinstance(k.value, ast.Constant) and k.value.value is True
                                for k in call.keywords)):
                    gilded.add(fn.name)
    names = {"_render_cover": "carousel cover", "_render_debate": "debate slide"}
    assert gilded == set(names), gilded
    for fn in gilded:
        assert names[fn] in brand_system.ACCENT_LOCKUPS and names[fn] in brand_system.ACCENT_RULE


def test_cover_lockup_keeps_its_gold_payoff():
    rows = _rows(heading="THE EYE OF THE SAHARA", two_tone=True, h_spec=(150, 72))
    assert any(tuple(r["fill"][:3]) == tuple(brand.GOLD[:3]) for r in rows if r["name"] == "heading")


@pytest.mark.parametrize("scale,step", [(1.0, 0), (0.92, 1)])
def test_stat_figure_on_the_figure_steps(scale, step):
    """TY-R5-STAT: "144 FT" fits the carousel figure token (400 px on 1440): drawn at it, one step down per scale."""
    rows = _rows(stat="144 FT", heading="MASSIVE SCALE", h_spec=(84, 52), scale=scale)
    num = next(r for r in rows if r["name"] == "stat" and r.get("part") == "number")
    assert num["font"].size == pytest.approx(brand_system.role_sizes("figure", "carousel", CW)[step], abs=0.01)


def test_long_span_figure_takes_its_unit_under_never_a_size_between_steps():
    """A span too long for its unit beside it at every step sets the unit under the number (7,000–10,000 YEARS); one
    too long even alone takes a declared long-span step, recorded on its row; never refused, never a fitted size."""
    figure = brand_system.role_sizes("figure", "carousel", CW)
    rows = _rows(stat="7,000–10,000 YEARS", heading="STONE TOOLS", h_spec=(84, 52))
    num = next(r for r in rows if r["name"] == "stat" and r.get("part") == "number")
    unit = next(r for r in rows if r["name"] == "stat" and r.get("text") == "YEARS")
    assert any(abs(num["font"].size - s) < 0.01 for s in figure) and unit["y"] > num["y"] and unit["x"] == 0
    rows = _rows(stat="ROUGHLY 145,000–29,000 YEARS AGO", heading="STONE TOOLS", h_spec=(84, 52))
    num = next(r for r in rows if r["name"] == "stat" and r.get("part") == "number")
    assert num.get("declared") == "figure.long_span"
    assert not brand_system.token_problem("figure", "carousel", num["font"].size, CW, declared="figure.long_span")


def test_stat_heading_on_display_m():
    rows = _rows(stat="144 FT", heading="MASSIVE SCALE", h_spec=(84, 52))
    heads = [r for r in rows if r["name"] == "heading"]
    assert heads and all(any(abs(r["font"].size - s) < 0.01 for s in brand_system.role_sizes("display_m", "carousel",
                                                                                              CW)) for r in heads)


@pytest.mark.parametrize("stat", ["ABOUT 20,000 PEOPLE", "1,200 TONS", "7,000–10,000 YEARS", "144 FT"])
@pytest.mark.parametrize("scale", [1.0, 0.88, 0.84, 0.72])
def test_the_row_under_the_figure_clears_its_lowest_ink(stat, scale):
    """Round 2 (C1, 2026-12-01): the gap under the figure is measured from its lowest ink (a comma's tail hangs a fifth
    of the size below the baseline): at the 400 token the "," of 20,000 touched IT WEIGHED (gold on bone, 1.57:1)."""
    from src.multi_format import MultiFormatGenerator as G
    px = G._px(CW)
    d = ImageDraw.Draw(Image.new("RGB", (CW, 1800)))
    rows = _rows(stat=stat, heading="IT WEIGHED 1,200 TONS", h_spec=(84, 52), scale=scale)
    figs = [r for r in rows if r["name"] == "stat"]
    low = max(d.textbbox((r.get("x", 0), r["y"]), r["text"], font=r["font"], anchor="ls")[3] for r in figs)
    head = [r for r in rows if r["name"] == "heading"]
    high = min(d.textbbox((r.get("x", 0), r["y"]), r["text"], font=r["font"], anchor="ls")[1] for r in head)
    assert high - low >= px(30 * scale) - 1, (stat, scale, low, high)


@pytest.mark.parametrize("facebook", [False, True], ids=["ig", "fb"])
def test_stat_stack_keeps_out_of_the_photo_window(tmp_path, facebook):
    """The larger figure never takes the stack's copy onto the photo. Restated 2026-12-01 (lander ruling F4: keep the
    hedge on its ground, or give it a known ground by construction). Restated 2026-12-02 (int6 merge, r3 merge
    resolution 3): layout's zone sets the figure slide's whole stack under its first band position (675; 560 on
    Facebook, LF1's band_first), which holds F4 by construction, so F4's own keep and ink ramp were deleted."""
    from src.multi_format import MultiFormatGenerator as G
    ground = tmp_path / "g.jpg"
    Image.new("RGB", (CW, 1800), (120, 110, 100)).save(ground)
    card = {"heading": "Massive scale", "body": "By one estimate, the central dome has an external diameter of 44 "
                                                 "meters (144 feet)."}
    im, lay = G()._render_carousel_slide("colossal_stat", ground, ground, card, 1, 7, {}, "", facebook)
    top = min(e["box"][1] for e in lay.elements if e["name"] in ("stat", "heading", "body"))
    band = G._px(CW)(560 if facebook else 675)          # literal: the first band position per copy (LF1)
    z = lay.meta["zones"]
    # the photograph ends at the zone's band top: the first position, or a recorded shrink of the photo zone (layout's
    # ruled fallback for a stack too tall for it), never the copy over the picture
    assert z["band_top"] >= band - 2 or z["fallback"] == "photo_zone_shrunk", z
    assert top >= z["band_top"] - 2, (top, z)
    assert "stat_ground" not in lay.meta


# ------------------------------------------------------------------ R4: card titles and myth facts, no conjunction end
def test_myth_fact_never_ends_a_line_on_a_conjunction():
    """TY-F1: the board's Richat myth fact set "IMPACT THEORY / DISPROVED WHEN / ..." (9:16, with its source line)."""
    from src import design_cards as dc
    fact = "IMPACT THEORY DISPROVED WHEN SUSPECTED COESITE WAS IDENTIFIED IN 1969 AS BARITE"
    for wide, size in ((False, (1080, 1920)), (True, (1920, 1080))):
        fit, _col = dc.myth_set("THE RICHAT STRUCTURE IS AN IMPACT CRATER", fact, "WIKIPEDIA.ORG", dc._Geo(*size))
        assert fit is not None
        ends = [ln.split()[-1].lower() for ln in fit[2][:-1]]
        assert not set(ends) & brand_system.LINE_END_CONJUNCTIONS, fit[2]


# ------------------------------------------------------------------ R5: the cover's legal break of best balance
def test_cover_takes_the_legal_break_of_best_balance():
    """TY-R3-BREAK: THE ROOM / STOLEN IN 36 HOURS (0.50) gives way to THE ROOM STOLEN / IN 36 HOURS (about 0.69)."""
    from src import cover_design as cd
    d = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    out, rec = cd._lockup(d, {"line1": "THE ROOM", "line2": "STOLEN IN 36 HOURS"}, 912, 120)
    rows = [" ".join(t for t, _ in lr) for k in ("line1", "line2") if k in out for lr in out[k][1]]
    assert rows == ["THE ROOM STOLEN", "IN 36 HOURS"]
    assert rec["best_balance"]["balance"] > rec["best_balance"]["ruled_balance"]
    # the gold is what the ruled stack gilds: the stated quantity, the one gold event (heading.roles)
    gold = [t for k in out for lr in out[k][1] for t, role in lr if role in ("accent", "figure")]
    assert gold == ["36 HOURS"]


def test_a_balanced_cover_stack_stands():
    from src import cover_design as cd
    d = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    out, rec = cd._lockup(d, {"line1": "THE VANISHED", "line2": "AMBER ROOM"}, 912, 120)
    assert "best_balance" not in rec and rec.get("form") is None


# ------------------------------------------------------------------ round 5 (lander rulings on round 4, F4)
@pytest.mark.parametrize("scale", [1.0, 0.92])
def test_a_referent_sets_after_the_unit_which_keeps_its_size(scale):
    """F4 (round 5): a referent of two words or more ("EXTERNAL DIAMETER", the body's) is its own bone lockup after
    the unit; the unit, the accent run, keeps the unit's size beside the number (0.42 of it, the hedge's size), never
    the lockup's 0.3 (round 4 drew the Gol Gumbaz Facebook unit at 88 px instead of 123)."""
    rows = _rows(stat="ESTIMATED 144 FT", heading="MASSIVE SCALE", h_spec=(84, 52), scale=scale,
                 referent="EXTERNAL DIAMETER")
    stat = [r for r in rows if r["name"] == "stat"]
    num = next(r for r in stat if r.get("part") == "number")
    unit = next(r for r in stat if r.get("part") == "unit")
    tails = [r for r in stat if r.get("part") == "tail"]
    assert unit["text"] == "FT" and unit["y"] == num["y"]
    assert unit["font"].size == pytest.approx(num["font"].size * 0.42, rel=0.02)
    assert [r["text"] for r in tails] == ["EXTERNAL", "DIAMETER"]
    assert all(r["fill"] == brand.BONE and r["font"].size < unit["font"].size for r in tails)
    assert tails[-1]["y"] == num["y"] and min(r["x"] for r in tails) > unit["x"]



# ---------------------------------------------------------------- round 6: the accent token meets the drawn bar
def _rs():
    import sys
    from pathlib import Path
    qf35a = Path(__file__).resolve().parents[1] / "docs" / "reviews" / "quality-fixes-2026-11" / "QF-35a"
    if str(qf35a) not in sys.path:
        sys.path.insert(0, str(qf35a))
    import render_surfaces
    return render_surfaces


def _cr(a, b) -> float:
    from src import plate_form as pf
    return pf.ratio(float(pf.rel_lum(np.asarray(a, np.float32))), float(pf.rel_lum(np.asarray(b, np.float32))))


@pytest.mark.parametrize("palette", ["default", "second", "second-colours"])
def test_r6_the_palettes_accent_meets_the_drawn_bar_on_every_ground_it_is_drawn_on(palette):
    """Lander design ruling on round 5 (F4): the accent (GOLD, the kicker and figure colour) reaches target x
    block.encode_margin (8.40) on INK and INK2. The second palettes' red/blue-swapped gold (48, 182, 242: 8.32 / 7.60)
    is retuned by HLS lightness only, to (75, 191, 244); the default gold is untouched."""
    import colorsys

    from src import plate_form as pf
    from src.brand_system import colour_of
    rs = _rs()
    cfg = brand.DEFAULT_BRAND if palette == "default" else rs.second_brand(
        brand, "Montserrat" if palette == "second" else None)
    bar = pf.tk("target") * pf.tk("block.encode_margin")
    assert bar == pytest.approx(8.40)
    with brand.use(cfg, validate=False):
        accent = tuple(colour_of("kicker.colour"))
        assert accent == tuple(brand.GOLD)
        for ground in brand.ACCENT_GROUNDS:
            assert _cr(accent, cfg.colour(ground)) >= bar, (palette, ground)
    if palette == "default":
        assert accent == (242, 182, 48)
        return
    assert accent == (75, 191, 244)
    old, new = (colorsys.rgb_to_hls(*(v / 255 for v in c)) for c in ((48, 182, 242), accent))
    assert abs(old[0] - new[0]) * 360 < 0.5 and abs(old[2] - new[2]) < 0.01 and new[1] > old[1]
    # only as far as needed: one lightness step less is short of the bar on INK2
    less = tuple(round(v * 255) for v in colorsys.hls_to_rgb(old[0], new[1] - 0.004, old[2]))
    assert _cr(less, cfg.colour("INK2")) < bar
