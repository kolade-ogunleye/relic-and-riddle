"""Design freeze cycle 7, MAP stream (panel 8 items 1 and 4; queue/PANEL8-RESULT.md). Lander's rulings M1-M5.

M3: land must not read as sea in any palette: brand.map_land_sea_problems, checked at configure (map_fill_problems).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from omission_ledger import omission_ledger  # noqa: F401  (autouse: renders record into a ledger, as make_all)
from src import brand

ROOT = Path(__file__).resolve().parents[1]
QF35A = ROOT / "docs" / "reviews" / "quality-fixes-2026-11" / "QF-35a"


def _render_surfaces():
    if str(QF35A) not in sys.path:
        sys.path.insert(0, str(QF35A))
    import render_surfaces
    return render_surfaces


# ---------------------------------------------------------------------------------------------------------------- M3
def test_m3_the_default_palette_passes_the_land_sea_check_unchanged():
    assert brand.map_land_sea_problems(brand.DEFAULT_BRAND) == []
    assert brand.map_fill_problems(brand.DEFAULT_BRAND) == []
    # the default's measures, as the rule states them: every land over its water by >= MAP_LAND_SEA_DL L*
    for land, waters in brand.MAP_LAND_WATER:
        for water in waters:
            dl = brand._lab(brand.DEFAULT_BRAND.colour(land))[0] - brand._lab(brand.DEFAULT_BRAND.colour(water))[0]
            assert dl >= brand.MAP_LAND_SEA_DL, (land, water, dl)


def _old_swap():
    """The test palette as panel 8 saw it (every colour red/blue swapped): land blue, sea brown near-black."""
    base = brand.DEFAULT_BRAND
    pal = {k: (v if isinstance(v, str) else (v[2], v[1], v[0])) for k, v in base.palette.items()}
    return base.derive("old second", palette=pal)


def test_m3_a_palette_whose_land_reads_as_water_is_refused_at_configure_naming_both_tokens():
    old = _old_swap()
    probs = brand.map_fill_problems(old)
    # the land in the water family (round 3, N9: its own waters are brown here, so the home's blue is refused by the
    # home-sea rule's water hue, not by its distance to the palette's waters)
    assert any(p.startswith("map HOME") and "water hue" in p for p in probs), probs
    # the sea in a land colour is out of the water family
    assert any(p.startswith("map water SEA_TOP") and "not in the water family" in p for p in probs), probs
    with pytest.raises(brand.BrandRefused) as e:
        brand.configure(old)
    assert "HOME" in str(e.value) and "SEA" in str(e.value)
    assert brand.active() is brand.DEFAULT_BRAND


@pytest.mark.parametrize("land", [(40, 110, 95), (85, 60, 150), (40, 70, 110)], ids=["teal-165", "violet-262", "blue"])
def test_m3_a_land_near_a_water_colour_is_refused_by_colour_distance(land):
    """Review N3 / lander ruling 2026-11-29: the check is a colour distance (CIEDE2000 at equal lightness) from every
    water colour, not a hue band: a teal land (hue 165) and a violet-blue one (hue 262) passed the band; refused now,
    naming the land token and the water token it is too near."""
    probs = brand.map_land_sea_problems(brand.DEFAULT_BRAND.derive("near water", palette={"LAND_TINT": land}))
    assert any(p.startswith("map land LAND_TINT") and "reads as the water colour" in p for p in probs), probs
    # the default's land stays clear of every chromatic water colour with a real margin (round 3, ruling N9: HOME
    # cleared the old test by 1.2): 23 CIEDE2000 and 139 degrees of hue at its nearest
    chromatic = [w for w in brand.MAP_WATER_ROLES if brand._chroma(brand.DEFAULT_BRAND.colour(w)) >= 6]
    assert set(chromatic) == {"SEA_TOP", "WATER_FILL"}
    for role in brand.MAP_LAND_ROLES:
        c = brand.DEFAULT_BRAND.colour(role)
        if brand._chroma(c) >= brand.MAP_NEUTRAL_CHROMA:
            ws = [brand.DEFAULT_BRAND.colour(w) for w in chromatic]
            assert min(brand.land_water_de00(c, w) for w in ws) >= 2 * brand.MAP_LAND_WATER_DE00, role
            assert min(brand.land_water_hue_apart(c, w) for w in ws) >= 2 * brand.MAP_WATER_HUE_REACH, role


def _lab_to_rgb(L, a, b):
    """CIELAB (D65) to 8-bit sRGB; None out of gamut."""
    fy = (L + 16) / 116
    fx, fz = fy + a / 500, fy - b / 200

    def finv(t):
        return t ** 3 if t ** 3 > 0.008856 else (t - 16 / 116) / 7.787
    X, Y, Z = 0.95047 * finv(fx), finv(fy), 1.08883 * finv(fz)
    lin = (3.2406 * X - 1.5372 * Y - 0.4986 * Z, -0.9689 * X + 1.8758 * Y + 0.0415 * Z,
           0.0557 * X - 0.2040 * Y + 1.0570 * Z)
    out = []
    for v in lin:
        if v < -1e-4 or v > 1 + 1e-4:
            return None
        v = min(1.0, max(0.0, v))
        out.append(round(255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)))
    return tuple(out)


SWEEP_L = (25, 40, 55, 70)
SWEEP_C = (7, 10, 15, 25, 40)
SWEEP_H = tuple(range(0, 360, 15))
LAND_HUES = (15, 150)     # browns, ochres, olives and greens: CIELAB hue 15-150 (the default HOME is 82)
SEA_HUES = (165, 330)     # teal, grey-green, cyan, blue, violet-blue: toward the default's waters (221, 273)


def m3_sweep(cfg=None):
    """Each in-gamut (L*, C*, h) of the sweep as the palette's HOME: (lab, rgb, refused)."""
    import math
    cfg = cfg or brand.DEFAULT_BRAND
    rows = []
    for L in SWEEP_L:
        for C in SWEEP_C:
            for h in SWEEP_H:
                rgb = _lab_to_rgb(L, C * math.cos(math.radians(h)), C * math.sin(math.radians(h)))
                if rgb is None or brand._chroma(rgb) < brand.MAP_NEUTRAL_CHROMA:
                    continue
                probs = brand.map_land_sea_problems(cfg.derive("sweep", palette={"HOME": rgb}))
                rows.append(((L, C, h), rgb, any(p.startswith("map land HOME") and "water colour" in p
                                                  for p in probs)))
    return rows


def test_m3_n9_palette_sweep_keeps_earth_tones_and_refuses_the_seas_colours():
    """Lander ruling N9: over hue x chroma x lightness, no muted or strong brown, ochre, olive or green (CIELAB hue
    15-150) is refused; every teal, grey-green, cyan, blue or violet-blue (165-330) at chroma 7 or more is."""
    rows = m3_sweep()
    land = [r for r in rows if LAND_HUES[0] <= r[0][2] <= LAND_HUES[1]]
    sea = [r for r in rows if SEA_HUES[0] <= r[0][2] <= SEA_HUES[1]]
    assert len(land) > 100 and len(sea) > 100
    assert [r for r in land if r[2]] == []
    assert [r for r in sea if not r[2]] == []


@pytest.mark.parametrize("land", [(60, 78, 74), (104, 140, 128), (46, 52, 62)], ids=["grey-green-dark",
                                                                                  "grey-green-light", "slate"])
def test_m3_grey_green_and_slate_near_the_sea_are_refused(land):
    probs = brand.map_land_sea_problems(brand.DEFAULT_BRAND.derive("near water", palette={"HOME": land}))
    assert any(p.startswith("map land HOME") and "reads as the water colour" in p for p in probs), probs


@pytest.mark.parametrize("land", [(83, 64, 45), (120, 100, 70), (90, 95, 60), (80, 100, 70), (110, 125, 100)],
                         ids=["muted-brown", "ochre", "olive", "muted-green", "sage"])
def test_m3_muted_earth_tones_are_not_refused(land):
    probs = brand.map_land_sea_problems(brand.DEFAULT_BRAND.derive("earth", palette={"HOME": land}))
    assert not any(p.startswith("map land HOME") and "water colour" in p for p in probs), probs


def test_m3_lightness_order_land_darker_than_its_water_is_refused():
    dark = brand.DEFAULT_BRAND.derive("dark land", palette={"LAND_TINT": (16, 18, 22)})
    probs = brand.map_land_sea_problems(dark)
    assert any("map land LAND_TINT" in p and "reads as water SEA_TOP" in p for p in probs), probs
    olive_sea = brand.DEFAULT_BRAND.derive("olive sea", palette={"SEA_DEEP": (30, 34, 10)})
    assert any(p.startswith("map water SEA_DEEP") for p in brand.map_land_sea_problems(olive_sea))


@pytest.mark.parametrize("display", ["Montserrat", None])
def test_m3_the_test_palettes_map_tokens_pass_and_still_move_every_role(display):
    rs = _render_surfaces()
    cfg = rs.second_brand(brand, display)
    assert brand.map_fill_problems(cfg) == []
    base = brand.DEFAULT_BRAND
    for role in rs.SECOND_LAND + rs.SECOND_WATER + ("GLOBE_HOME",):
        assert tuple(cfg.colour(role)) != tuple(base.colour(role)), role
    # the rest of the test palette is the red/blue swap as before
    gold = base.colour("GOLD")
    assert tuple(cfg.colour("GOLD")) == (gold[2], gold[1], gold[0])


# ---------------------------------------------------------------------------------------------------------------- M4
W327 = {"value": 327.0, "unit": "m", "dimension": "depth", "subject": "Wieliczka Salt Mine", "approximate": True}
A138 = {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}


def _scale(tmp_path, fact, size, evidence=None, name="s"):
    """render_scale as production calls it, the clip's last frame and records kept (no encoder)."""
    from src import graphics, refusal
    out = tmp_path / f"{name}.mp4"
    with refusal.collecting() as omitted:
        made = graphics.render_scale(fact, out, width=size[0], height=size[1], evidence=evidence)
    import json
    rec = json.loads((tmp_path / f"{name}.mp4.contrast.json").read_text(encoding="utf-8")) if made else {}
    return rec, [dict(r) for r in omitted]


@pytest.fixture()
def no_encode(monkeypatch):
    from src import graphics

    def encode(frames, out, n, width=None, height=None, **_k):
        last = None
        for last in frames:
            pass
        return Path(out)
    monkeypatch.setattr(graphics, "_encode", encode)


@pytest.mark.scale_evidence_checked
def test_m4_derived_figure_faults_reads_the_runs_evidence_and_the_landmarks_name():
    from src import figures, graphics
    a = figures.operand("subject", "Mine", "327 M", 327, "M", True, "scale_fact")
    b = figures.operand("reference", "Pyramid", "146.5 M", 146.5, "M", False, "https://example.org/ref")
    rec = figures.derivation("difference", [a, b], "181", "ABOUT 181 M")
    unsigned = figures.signed_figures(["The mine is about 327 metres deep."])
    signed = figures.signed_figures(["The pyramid would vanish about 181 m below the surface."])
    tok = graphics._SCALE_EVIDENCE.set(None)
    try:
        # no evidence passed: withheld (production); the test-only opt-out alone draws it unchecked
        assert any("no evidence passed" in f for f in graphics.derived_figure_faults(rec, False, {"reference"}))
        with graphics.scale_evidence_test_opt_out():
            assert graphics.derived_figure_faults(rec, False, {"reference"}) == []
        graphics._SCALE_EVIDENCE.set(unsigned)
        assert any("does not sign it" in f for f in graphics.derived_figure_faults(rec, False, {"reference"}))
        graphics._SCALE_EVIDENCE.set(signed)
        assert graphics.derived_figure_faults(rec, False, {"reference"}) == []
        # a depth's difference also needs its landmark NAMED on the drawing
        assert graphics.derived_figure_faults(rec, True, {"reference"}) == [
            "its comparison object, the landmark, is not named on the drawing"]
        assert graphics.derived_figure_faults(rec, True, {"reference", graphics.SCALE_NAMED}) == []
        # a word form states no figure
        level = figures.derivation("difference", [a, b], "", "NEARLY LEVEL", threshold=0.05)
        graphics._SCALE_EVIDENCE.set(None)
        assert graphics.derived_figure_faults(level, False, set()) == []
    finally:
        graphics._SCALE_EVIDENCE.reset(tok)


@pytest.mark.scale_evidence_checked
@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_m4_wieliczka_draws_no_unsigned_181_and_records_it(tmp_path, no_encode, size):
    from src import figures
    signed = figures.signed_figures(["Wieliczka Salt Mine reaches a depth of about 327 metres."])
    rec, omitted = _scale(tmp_path, W327, size, evidence=signed)
    texts = " ".join(str(e.get("text") or "") for e in rec["elements"])
    assert "181" not in texts, texts
    assert any("the derived figure ABOUT 181 M" in str(o.get("omitted")) and "does not sign it" in str(o.get("reason"))
               for o in omitted), omitted
    # the line of meaning still names the pyramid with its own figure
    assert "Great Pyramid, 146.5 m," in texts


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_m4_a_height_landmarks_figure_is_drawn_with_its_name(tmp_path, no_encode, size):
    rec, _omitted = _scale(tmp_path, A138, size)
    rows = {e["name"]: e["text"] for e in rec["elements"]}
    if "ref_label" in rows:
        notes = " ".join(v for k, v in rows.items() if k.startswith("ref_note"))
        assert "STATUE OF LIBERTY" in notes, rows


# ------------------------------------------------------------------------------------------------- M1 / M2 / M5
from src import geo  # noqa: E402

needs_geo = pytest.mark.skipif(not (geo.available() and geo.RELIEF_FILE.exists() and geo.COUNTRIES_10M_FILE.is_file()),
                               reason="Natural Earth data and relief not on disk (tools/geo)")
NAZCA = {"lat": -14.739, "lon": -75.13, "label": "Nazca", "country": "Peru"}
ROME = {"lat": 41.8902, "lon": 12.4922, "label": "Rome", "country": "Italy"}


class _Plate:
    """A drawn text element measured as graphics measures a _MaskPlate (typography.text_contrast)."""

    def __init__(self, mask, origin, fill):
        import numpy as np
        self.glyphs, self.origin, self.fill, self.text, self.empty = np.asarray(mask), origin, fill, "X", False
        self.contrast = None

    def measure(self, im):
        import numpy as np

        from src.typography import text_contrast
        return text_contrast(np.asarray(im.convert("RGB")), self.glyphs, self.origin, self.fill)


def _thin_label(ground_rgb, fill, size=(1080, 1920)):
    from PIL import Image, ImageDraw

    from src.typography import get_font
    im = Image.new("RGB", size, ground_rgb)
    mask = Image.new("L", (520, 80), 0)
    ImageDraw.Draw(mask).text((10, 10), "S O U T H  S E A", font=get_font("Montserrat", 26, weight=500), fill=255)
    im.paste(fill, (300, 700), mask)
    return im, mask


def test_m1_the_delivered_views_catch_a_label_the_drawn_frame_passes():
    """A thin letter-spaced name that clears 4.5 as drawn falls under it after the platform re-encode: judged on every
    view, it is short (the plan alone, on the drawn frame, passed it)."""
    from src import graphics
    im, mask = _thin_label((58, 56, 50), (150, 146, 138))
    pl = _Plate(mask, (300, 700), (150, 146, 138))
    drawn = pl.measure(im)
    views = graphics.delivered_views(im)
    assert [v for v, _i in views][0] == "drawn" and "slide_platform" in [v for v, _i in views]
    short = graphics.delivered_shortfalls(im, [("water_X", pl)], views)
    worst = min(pl.measure(i) for _v, i in views)
    assert worst < drawn
    assert ("water_X" in short) == (worst < 4.5)


def test_m1_next_boosts_raise_to_the_shortfall_then_withhold():
    from src import graphics
    b = graphics.next_boosts({}, {"country": (4.31, "slide_platform", 4.82)})
    assert b["country"][0] == pytest.approx(4.82 / 4.31 * graphics.LABEL_BOOST_STEP)
    tok = graphics._LABEL_BOOST.set(b)
    try:
        assert graphics.boosted_target("country", 4.5) == pytest.approx(4.5 * b["country"][0])
        assert graphics.boosted_target("water_SEA", 4.5) == 4.5      # an unboosted label keeps its own target
    finally:
        graphics._LABEL_BOOST.reset(tok)
    for _ in range(graphics.LABEL_REPLAN_MAX):
        b = graphics.next_boosts(b, {"country": (4.4, "video_platform", 4.6)})
    assert b["country"][0] == float("inf")


def test_m2_a_base_name_that_clears_the_target_unaided_draws_no_halo():
    from PIL import Image, ImageDraw

    from src import brand, graphics
    from src.typography import get_font
    glyph = Image.new("L", (300, 60), 0)
    ImageDraw.Draw(glyph).text((8, 8), "LATVIA", font=get_font("Montserrat", 34, weight=500), fill=255)
    flat = Image.new("RGB", (400, 120), (55, 55, 55))          # the Amber map's flat grey land
    assert graphics.least_name_halo(flat, glyph, (40, 30), 34, brand.PLACE_TARGET) == 0.0
    busy = Image.new("RGB", (400, 120), (150, 140, 120))       # light relief: the name needs ink under it
    d = graphics.least_name_halo(busy, glyph, (40, 30), 34, brand.PLACE_TARGET)
    assert 0.0 < d <= graphics.MAP_NAME_HALO


def test_m5_side_blocked_takes_only_the_side_of_an_unnamed_edge_neighbour():
    from src import graphics
    anchor = (540.0, 900.0)
    where = {"FRANCE": (60.0, 700.0, True),       # a sliver at the left edge, a little north of the site
             "GERMANY": (420.0, 300.0, False),    # north
             "GREECE": (1000.0, 1300.0, False),   # south-east
             "VATICAN": (541.0, 901.0, False)}    # an enclave by the site: no side
    got = graphics.side_blocked(["GERMANY", "GREECE"], ["FRANCE", "VATICAN"], where, anchor)
    assert got == {} or set(got) <= {"GERMANY"}
    where["FRANCE"] = (200.0, 400.0, True)        # north-west: Germany is on its side
    assert graphics.side_blocked(["GERMANY", "GREECE"], ["FRANCE"], where, anchor) == {"GERMANY": "FRANCE"}
    assert graphics.side_blocked(["GERMANY"], ["VATICAN"], where, anchor) == {}


def _map(tmp_path, place, size, name="m", monkeypatch=None):
    """render_map as a slide's redraw calls it (poster only: the resting frame alone), its resting frame kept."""
    import json

    from src import graphics, refusal
    kept = {}
    real = graphics._encode

    def encode(frames, out, n, width=None, height=None, **_k):
        frames = list(frames)
        kept["frame"] = frames[-1].copy()
        return real(iter(frames), out, n, width=width, height=height)
    monkeypatch.setattr(graphics, "_encode", encode)
    out = tmp_path / f"{name}.mp4"
    with refusal.collecting() as omitted, graphics.poster_only():
        made = graphics.render_map(place, out, width=size[0], height=size[1])
    assert made
    rec = json.loads((tmp_path / f"{name}.mp4.contrast.json").read_text(encoding="utf-8"))
    lay = json.loads((tmp_path / f"{name}.mp4.layout.json").read_text(encoding="utf-8"))
    return rec, lay, [dict(r) for r in omitted], kept["frame"]


def _label_plates(tmp_path, name="m"):
    import base64
    import io
    import json

    from PIL import Image
    rows = json.loads((tmp_path / f"{name}.mp4.labels.json").read_text(encoding="utf-8"))["labels"]
    return [(r["name"], _Plate(Image.open(io.BytesIO(base64.b64decode(r["mask"]))).convert("L"), tuple(r["origin"]),
                               tuple(r["fill"]))) for r in rows]


@needs_geo
def test_m5_rome_names_no_non_neighbour_on_frances_side(tmp_path, monkeypatch):
    _rec, lay, omitted, _im = _map(tmp_path, ROME, (1080, 1920), monkeypatch=monkeypatch)
    assert "GERMANY" not in lay["neighbours"], lay["neighbours"]
    if "FRANCE" not in lay["neighbours"]:
        assert any(o["omitted"] == "the neighbour's name FRANCE" for o in omitted), omitted


@needs_geo
@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_m1_nazca_every_label_holds_the_gate_on_its_delivered_views(tmp_path, monkeypatch, size):
    """Every label the map draws, measured from its own glyph mask on the resting frame's delivered views (drawn,
    delivery encoder + platform re-encode, and on 9:16 as the map slide lays the poster): none under 4.5. Before the
    fix the Nazca 9:16 frame read BOLIVIA 4.26 and SOUTH PACIFIC OCEAN 3.82 after the re-encode."""
    from src import graphics
    rec, _lay, _om, frame = _map(tmp_path, NAZCA, size, monkeypatch=monkeypatch)
    plates = _label_plates(tmp_path)
    assert plates and {n for n, _p in plates} == {e["name"] for e in rec["elements"]}
    assert graphics.delivered_shortfalls(frame, plates) == {}


def test_m4_every_production_scale_call_hands_the_runs_evidence():
    """make_all, the carousel slide's redraw and the board's surfaces call render_scale with the run's signed figures
    (a call without them is not checked: a unit test of the drawing)."""
    import re
    src = (ROOT / "src" / "graphics.py").read_text(encoding="utf-8")
    calls = re.findall(r"render_scale\(payload\[\"scale_fact\"\][^)]*\)", src)
    assert calls and all("evidence=" in c for c in calls), calls
    mf = (ROOT / "src" / "multi_format.py").read_text(encoding="utf-8")
    assert all("evidence=evidence" in c for c in re.findall(r"graphics\.render_scale\([^)]*\)", mf))
    rs = (QF35A / "render_surfaces.py").read_text(encoding="utf-8")
    assert "evidence=ev" in rs


@pytest.mark.scale_evidence_checked
@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_m4_a_production_call_with_no_evidence_draws_no_derived_figure(tmp_path, no_encode, size):
    """Fail closed (lander correction 2026-11-28): render_scale called as production calls it but with no evidence
    draws no derived figure and records why."""
    rec, omitted = _scale(tmp_path, W327, size, evidence=None)
    texts = " ".join(str(e.get("text") or "") for e in rec["elements"])
    assert "181" not in texts, texts
    assert any("derived figure" in str(o.get("omitted")) and "no evidence passed" in str(o.get("reason"))
               for o in omitted), omitted


def test_m4_src_never_enters_the_test_only_opt_out():
    """No production path enters the test-only opt-out: src never opens it (`with ...scale_evidence_test_opt_out()`),
    sets its flag only inside its own definition, and the board's scripts never name it."""
    import re
    for p in (ROOT / "src").glob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"with\s+(graphics\.)?scale_evidence_test_opt_out\(", text), p.name
        assert text.count("_SCALE_EVIDENCE_TEST_OPT_OUT.set(") == (1 if p.name == "graphics.py" else 0), p.name
    for d in ("docs/reviews/quality-fixes-2026-11/QF-35a", "docs/reviews/freeze-system-2026-11-15"):
        for p in (ROOT / d).glob("*.py"):
            assert "scale_evidence_test_opt_out" not in p.read_text(encoding="utf-8"), p.name


# ---------------------------------------------------------------------------- CI-runnable forms (no tools/geo needed)
def _synthetic(monkeypatch, world=None):
    """The observer's synthetic Natural Earth stand-in (tests/surface_registry._synthetic_geo: every geo data file
    pointed nowhere, no relief), optionally with its own `world` [(name, lon, lat, rx, ry)] of ellipse countries."""
    from tests import surface_registry as sr

    from src import geo
    for mod, name, value in sr._synthetic_geo():
        monkeypatch.setattr(mod, name, value)
    if world is not None:
        countries = [sr._country(*c) for c in world]
        monkeypatch.setattr(geo, "countries", lambda: countries)
        monkeypatch.setattr(geo, "find_country",
                            lambda name, **k: next((c for c in countries if name.lower() in c["names"]), None))


# A home with a neighbour that shows only as a thin sliver cut by the frame's west edge (no room for its name), a
# neighbour with room to the south, and a non-neighbour with room north-west, on the sliver's side: Rome's case
# (FRANCE a sliver, GERMANY named in its place before the fix).
SLIVER_WORLD = [("Homeland", 12, 42, 4, 3), ("Westland", 0, 42, 8.05, 0.3), ("Farland", 5, 47, 2.6, 1.4),
                ("Southland", 12, 36.2, 4, 2.9)]


def test_m5_synthetic_a_sliver_neighbours_side_takes_no_substitute(tmp_path, monkeypatch):
    _synthetic(monkeypatch, SLIVER_WORLD)
    _rec, lay, omitted, _frame = _map(tmp_path, {"lat": 42, "lon": 12, "label": "Site", "country": "Homeland"},
                                      (1080, 1920), monkeypatch=monkeypatch)
    assert "SOUTHLAND" in lay["neighbours"]                      # the neighbour with room is named
    assert "FARLAND" not in lay["neighbours"], lay["neighbours"]  # before the fix: named in WESTLAND's place
    om = {o["omitted"]: o for o in omitted}
    assert "no place" in om["the neighbour's name WESTLAND"]["reason"]
    assert "M5" in om["the neighbour's name FARLAND"]["rule"] and "WESTLAND" in om["the neighbour's name FARLAND"]["reason"]


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_m1_synthetic_every_label_holds_the_gate_on_its_delivered_views(tmp_path, monkeypatch, size):
    """The synthetic world's map (its home name read 4.38:1 after the re-encode on the first plan): every label the map
    draws, from its own glyph mask, holds 4.5 on every delivered view of the resting frame."""
    from src import graphics
    _synthetic(monkeypatch)
    rec, _lay, _om, frame = _map(tmp_path, {"lat": 38.6, "lon": 34.8, "label": "Cappadocia", "country": "Turkey"}, size,
                                 monkeypatch=monkeypatch)
    plates = _label_plates(tmp_path)
    assert plates and {n for n, _p in plates} == {e["name"] for e in rec["elements"]}
    assert graphics.delivered_shortfalls(frame, plates) == {}


def test_m1_replanned_raises_a_short_label_then_withholds_it():
    """The planning loop (graphics.replanned) on a stand-in renderer: a label short on its delivered frame is planned
    again with its target raised by its shortfall until it holds; one that never holds is withheld (math.inf) after
    LABEL_REPLAN_MAX raises, and the drawing is still made."""
    from src import graphics
    seen = []

    def render(needs):
        def go():
            b = {k: graphics.label_boost(k) for k in ("country", "water_X")}
            seen.append(b)
            short = {}
            if b["country"] < needs:
                short["country"] = (4.5 / needs * b["country"], "video_platform", 4.8)
            if b["water_X"] != float("inf"):
                short["water_X"] = (3.0, "video_platform", 4.6)
            if short:
                raise graphics._Replan(short)
            return "drawn"
        return go
    assert graphics.replanned(render(1.2), "Test") == "drawn"
    assert seen[0] == {"country": 1.0, "water_X": 1.0}
    assert seen[-1]["country"] >= 1.2 and seen[-1]["water_X"] == float("inf")
    assert len(seen) <= graphics.LABEL_REPLAN_MAX + 2


def test_m1_the_map_slide_judges_a_label_in_its_foots_fade_and_skips_one_under_full_ink(tmp_path):
    """multi_format.map_slide_short reads each map label from the poster's own glyph masks on the composed slide: a
    label in the ink foot's fade is judged (Richat slide 2's SENEGAL / MALI lost their reading there); one wholly
    under the full ink is not read."""
    import base64
    import io
    import json

    from PIL import Image, ImageDraw

    from src import graphics
    from src.multi_format import map_slide_short
    from src.typography import get_font
    poster = tmp_path / "graphic_map.jpg"
    Image.new("RGB", (1080, 1920), (120, 112, 100)).save(poster)
    rows = []
    for name, y in (("neighbour_FADE", 700), ("neighbour_UNDER", 1300)):
        m = Image.new("L", (300, 60), 0)
        ImageDraw.Draw(m).text((5, 5), "S E N E G A L", font=get_font("Montserrat", 26, weight=500), fill=255)
        buf = io.BytesIO()
        m.save(buf, "PNG")
        rows.append({"name": name, "text": "SENEGAL", "fill": [184, 177, 163], "origin": [300, y],
                     "mask": base64.b64encode(buf.getvalue()).decode()})
    (tmp_path / ("graphic_map.mp4" + graphics.LABEL_MASKS)).write_text(json.dumps({"labels": rows}), encoding="utf-8")
    k, top = 1440 / 1080, 0
    slide = Image.new("RGB", (1440, 1800), (120, 112, 100))
    d = ImageDraw.Draw(slide)
    d.rectangle([0, 900, 1440, 1800], fill=(60, 57, 52))       # the foot's fade over the first label
    d.rectangle([0, 1600, 1440, 1800], fill=(11, 14, 18))      # full ink over the second
    for r in rows:   # the labels as the poster drew them, scaled onto the slide
        m = Image.open(io.BytesIO(base64.b64decode(r["mask"]))).convert("L")
        m = m.resize((round(m.width * k), round(m.height * k)))
        slide.paste((150, 145, 135), (round(r["origin"][0] * k), round(r["origin"][1] * k) - top), m)

    class Lay:
        meta = {"diagram": {"kind": "map", "top_px": top, "scale": k, "foot": [900, 1600]}}
    short = map_slide_short(slide, Lay(), poster)
    assert "neighbour_FADE" in short and "neighbour_UNDER" not in short, short


# ------------------------------------------------------------------------- round 2 (lander rulings on the review)
def _median_reading(img, mask, origin):
    """An independent reading (the panel's family): the mean luminance of the label's core ink (mask >= 200) against
    the MEDIAN luminance of its box's ground (grown by half its height, the ink and a 3 px surround excluded)."""
    import numpy as np
    from scipy import ndimage  # noqa: F401  (only to fail loudly if missing; the dilation below is numpy)
    a = np.asarray(img.convert("RGB")).astype(np.float64) / 255
    lin = np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)
    lum = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
    m = np.asarray(mask)
    h, w = m.shape
    ox, oy = origin
    full = np.zeros(lum.shape, bool)
    full[oy:oy + h, ox:ox + w] = m >= 128
    core = np.zeros(lum.shape, bool)
    core[oy:oy + h, ox:ox + w] = m >= 200
    grown = full.copy()
    for _ in range(3):
        grown = grown | np.roll(grown, 1, 0) | np.roll(grown, -1, 0) | np.roll(grown, 1, 1) | np.roll(grown, -1, 1)
    ys, xs = np.nonzero(full)
    pad = max(4, (ys.max() - ys.min()) // 2)
    box = np.zeros(lum.shape, bool)
    box[max(0, ys.min() - pad):ys.max() + pad, max(0, xs.min() - pad):xs.max() + pad] = True
    ink, ground = float(lum[core].mean()), float(np.median(lum[box & ~grown]))
    hi, lo = max(ink, ground), min(ink, ground)
    return (hi + 0.05) / (lo + 0.05)


def test_m1_the_measure_reports_a_known_short_label_after_the_platform_model():
    """Review N1: a measure that under-reads or is switched off must fail a test. A thin letter-spaced name in a grey
    close to its ground reads over 4.5 as drawn and under it after the platform model (960 px, q70, 4:2:0): the
    renderer's measure reports it short, never gentler than the independent median reading (ink core against the
    ground's median) and within 1.0 of it (review N12: the docstring and the assertion state the same bound; measured
    3.88 against 4.68)."""
    from src import graphics
    from src.multi_format import platform_encode
    im, mask = _thin_label((58, 56, 50), (176, 170, 158))
    pl = _Plate(mask, (300, 700), (176, 170, 158))
    assert pl.measure(im) >= 4.5
    pf = platform_encode(im)
    independent = _median_reading(pf, mask, (300, 700))
    short = graphics.delivered_shortfalls(im, [("neighbour_X", pl)], [("drawn", im), ("platform", pf)])
    assert "neighbour_X" in short and short["neighbour_X"][1] == "platform", short
    assert short["neighbour_X"][0] < 4.5
    assert short["neighbour_X"][0] <= independent and independent - short["neighbour_X"][0] < 1.0


def test_r1_one_platform_model_for_every_ratio(monkeypatch):
    """Lander ruling R1: every delivered view uses the project's own platform model (multi_format.platform_encode,
    960 px q70 4:2:0), 16:9 included; no per-frame-size model."""
    from PIL import Image

    from src import graphics, multi_format
    seen = []
    real = multi_format.platform_encode
    monkeypatch.setattr(multi_format, "platform_encode", lambda im: seen.append(im.size) or real(im))
    monkeypatch.setattr(graphics, "_delivery_roundtrip", lambda f: f.copy())
    views = dict(graphics.delivered_views(Image.new("RGB", (1920, 1080), (40, 40, 40))))
    assert "video_platform" in views and (1920, 1080) in seen


def test_r2_the_last_raise_before_withholding_asks_for_the_deepest_halo():
    """Lander ruling R2: a name's halo comes back before it is withheld: its raise before the last asks every halo
    planner for its deepest halo (HALO_DEEPEST_BOOST); only then is it withheld."""
    from src import graphics
    b = {}
    for _ in range(graphics.LABEL_REPLAN_MAX - 1):
        b = graphics.next_boosts(b, {"neighbour_FINLAND": (4.3, "video_platform", 5.5)})
    assert b["neighbour_FINLAND"][0] < graphics.HALO_DEEPEST_BOOST
    b = graphics.next_boosts(b, {"neighbour_FINLAND": (4.3, "video_platform", 5.5)})
    assert b["neighbour_FINLAND"][0] >= graphics.HALO_DEEPEST_BOOST
    b = graphics.next_boosts(b, {"neighbour_FINLAND": (4.3, "video_platform", 5.5)})
    assert b["neighbour_FINLAND"][0] == float("inf")


def test_r2_a_sea_name_takes_a_halo_before_it_is_let_go():
    from PIL import Image, ImageDraw

    from src import brand, graphics
    from src.typography import get_font
    mask = Image.new("L", (520, 60), 0)
    ImageDraw.Draw(mask).text((8, 8), "G U L F  O F  X", font=get_font("Montserrat", 26, weight=500), fill=255)
    rest = Image.new("RGB", (1080, 1920), (40, 50, 60))       # a lit sea: 4.28:1 at full opacity, 4.52 on its halo
    wl = graphics.WaterLabel("Gulf of X", mask, (200, 600), (200, 600, 720, 660))
    got = graphics.water_plate(rest, wl)
    assert got is not None and 0 < got[1].halo <= graphics.MAP_NAME_HALO and got[1].contrast >= brand.TEXT_CONTRAST


def test_r2_the_home_name_is_essential_on_a_map_of_more_than_one_country(tmp_path, monkeypatch):
    """Lander ruling R2: a home name still short after re-placing it in its fill and its halo outside it declines the
    map (never drawn without it) when the map shows other countries."""
    from src import graphics, refusal
    _synthetic(monkeypatch, SLIVER_WORLD)
    token = graphics._LABEL_BOOST.set({"country": (float("inf"), 4.0, "video_platform", 4)})
    try:
        with refusal.collecting(), graphics.poster_only(), pytest.raises(refusal.LayoutError) as e:
            graphics.render_map({"lat": 42, "lon": 12, "label": "Site", "country": "Homeland"}, tmp_path / "m.mp4",
                                1080, 1920)
    finally:
        graphics._LABEL_BOOST.reset(token)
    assert getattr(e.value, "code", "") == "map_home_label_refused", e.value


def test_b2_adjacency_is_the_polygons_shared_border_not_pixel_proximity():
    """Lander ruling B2: a country 0.1 degree off the home's border is no neighbour, however close it draws."""
    from src import graphics
    from tests import surface_registry as sr
    home = sr._country("Homeland", 12, 42, 4, 3)
    touching = sr._country("Westland", 0, 42, 8.05, 0.3)
    near = sr._country("Isleland", 17.4, 42, 1.3, 0.8)      # 0.1 deg of sea off the home's east edge
    assert graphics.geo_adjacent(home, touching)
    assert not graphics.geo_adjacent(home, near)


# ------------------------------------------------------------------------- round 3 (lander rulings on the re-review)
def _coast(monkeypatch, tmp_path):
    """The observer's coast world (a home with neighbours, the Black Sea and the Mediterranean beside it)."""
    from tests import surface_registry as sr

    from src import geo
    _synthetic(monkeypatch)
    for mod, name, value in sr._coast_geo(tmp_path):
        monkeypatch.setattr(mod, name, value)
    geo.marine_polygons.cache_clear()


def _gulf(ground=(40, 50, 60)):
    from PIL import Image, ImageDraw

    from src import graphics
    from src.typography import get_font
    mask = Image.new("L", (520, 60), 0)
    ImageDraw.Draw(mask).text((8, 8), "G U L F  O F  X", font=get_font("Montserrat", 26, weight=500), fill=255)
    return Image.new("RGB", (1080, 1920), ground), graphics.WaterLabel("Gulf of X", mask, (200, 600),
                                                                       (200, 600, 720, 660))


def test_b3_a_sea_names_ladder_is_full_opacity_then_its_deepest_halo_then_the_held_plate():
    """Ruling B3: each floor draws its own rung (the delivered frame moves the floor); inf alone withholds it."""
    from src import graphics
    rest, wl = _gulf((11, 14, 18))          # the darkest sea: WATER_ALPHA already clears the gate as drawn
    key = "water_Gulf of X"

    def at(floor, boost=1.5):
        tok = graphics._LABEL_BOOST.set({key: (boost, 4.0, "video_platform", 1, floor)})
        try:
            return graphics.water_plate(rest, wl)
        finally:
            graphics._LABEL_BOOST.reset(tok)
    assert graphics.water_plate(rest, wl)[1].rung == 0
    one = at(1)[1]
    assert one.rung == 1 and one.alpha == 1.0 and one.halo == 0.0
    three = at(3)[1]
    assert three.rung == 3 and three.halo == graphics.MAP_NAME_HALO
    four = at(4)[1]
    assert four.rung == 4 and getattr(four, "backing", None) is not None and four.contrast >= 4.5
    # a raised target (here 50 x the gate) never decides drawing: the rung's own measure at the gate does
    assert at(1, boost=50.0) is not None and at(1, boost=50.0)[1].rung == 1
    assert at(4, boost=float("inf")) is None


def test_b3_next_boosts_walk_a_sea_name_up_its_rungs_then_withhold_it():
    from src import graphics
    b, seen = {}, []
    for rung in (0, 1, 3, 4):
        b = graphics.next_boosts(b, {"water_X": (4.3, "video_platform", 5.0, rung)})
        seen.append((b["water_X"][0], b["water_X"][4]))
    assert [s[1] for s in seen[:3]] == [1, 3, 4] and all(s[0] < float("inf") for s in seen[:3])
    assert seen[3][0] == float("inf")
    # the slide's re-measure carries no rung: the last floor stands for it
    b2 = graphics.next_boosts({"water_X": (1.1, 4.3, "slide_platform", 1, 3)}, {"water_X": (4.2, "slide", None)})
    assert b2["water_X"][4] == 4


def test_b3_every_withheld_sea_name_writes_a_ledger_row(tmp_path, monkeypatch):
    """Ruling B3: a sea's name withheld for its delivered reading is on the omission ledger (it was dropped with no
    row once its raised target was out of reach); a sea in view is drawn or recorded, never silently absent."""
    from src import graphics, refusal
    _coast(monkeypatch, tmp_path)
    place = {"lat": 41.2, "lon": 35.0, "label": "Sinop", "country": "Turkey", "approximate": False}
    _rec, lay, omitted, _f = _map(tmp_path, place, (1080, 1920), "free", monkeypatch)
    rows = {o["omitted"]: o for o in omitted}
    assert "Black Sea" in lay["water"] or "the sea's name BLACK SEA" in rows, (lay["water"], list(rows))
    drawn = list(lay["water"])
    assert drawn, "the coast world's map names a sea"
    token = graphics._LABEL_BOOST.set({f"water_{n}": (float("inf"), 3.9, "video_platform", 4, None) for n in drawn})
    try:
        with refusal.collecting() as om2, graphics.poster_only():
            graphics.render_map(place, tmp_path / "held.mp4", 1080, 1920)
    finally:
        graphics._LABEL_BOOST.reset(token)
    rows2 = {o["omitted"]: o for o in om2}
    for n in drawn:
        row = rows2.get(f"the sea's name {n.upper()}")
        assert row is not None and "delivered frame" in row["reason"], (n, list(rows2))


def test_b3_a_raised_target_never_decides_whether_a_place_label_is_drawn():
    """A place label (the site's, a route stop's) no step carries at its raised target takes the held plate at the
    gate (it was returned empty: not drawn)."""
    from PIL import Image

    from src import graphics
    from src.typography import get_font
    rest = Image.new("RGB", (1080, 1920), (120, 116, 108))
    font = get_font("Montserrat", 40, weight=700)
    tok = graphics._LABEL_BOOST.set({"stop0": (40.0, 3.0, "video_platform", 1)})
    try:
        plates = graphics.place_plate_set(rest, [[((300, 800), "SITE NAME", font, "la")]])
    finally:
        graphics._LABEL_BOOST.reset(tok)
    assert plates[0] and not plates[0][0].empty and plates[0][0].contrast >= 4.5


def test_r2_a_route_stops_boost_raises_the_place_label_sets_target():
    """848b5690: a route's stop names take their delivered-frame boost (the set's step is chosen to the raised target)."""
    from PIL import Image

    from src import graphics
    from src.typography import get_font
    rest = Image.new("RGB", (1080, 1920), (80, 78, 72))
    font = get_font("Montserrat", 40, weight=700)
    plain = graphics.place_plate_set(rest, [[((300, 800), "SITE NAME", font, "la")]])[0][0]
    tok = graphics._LABEL_BOOST.set({"stop0": (2.5, 3.0, "video_platform", 1)})
    try:
        raised = graphics.place_plate_set(rest, [[((300, 800), "SITE NAME", font, "la")]])[0][0]
    finally:
        graphics._LABEL_BOOST.reset(tok)
    assert plain.step == ("halo", 0) and raised.step == ("plate", 0), (plain.step, raised.step)
    assert raised.contrast >= 4.5 * 2.5 > plain.contrast, (plain.contrast, raised.contrast)


def test_b2_the_renderer_ranks_neighbours_by_the_polygons_not_the_raster(monkeypatch):
    """N8 (B2 in the renderer): a country a pixel off the home's border on the frame, but not touching it in the data,
    is not ranked a neighbour by neighbours_in_view (the renderer's own path), however close it draws."""
    from src import geo, graphics
    _synthetic(monkeypatch, [("Homeland", 12, 42, 4, 3), ("Westland", 0, 42, 8.05, 0.3),
                             ("Hairland", 17.01, 42, 1.0, 0.8)])
    home = geo.find_country("homeland")

    def to_frame(lo, la):
        return 540 + (lo - 12) * 60, 960 - (la - 42) * 60
    got = dict(graphics.neighbours_in_view(1080, 1920, home, to_frame, (540.0, 960.0)))
    assert got.get("WESTLAND") is True, got
    assert got.get("HAIRLAND") is False, got


# A microstate: a home a few km across on the coast of a large neighbour, the site in it (Monaco's case)
MICRO_WORLD = [("Microland", 12.0, 42.0, 0.03, 0.022), ("Bigland", 12.0, 40.0, 3.0, 1.978),
               ("Farland", 16.5, 42.5, 1.4, 1.2)]


def _locked_world(monkeypatch):
    """A landlocked microstate (San Marino's case): Microland a hole in Bigland, no open water anywhere near."""
    import math

    from tests import surface_registry as sr

    from src import geo
    _synthetic(monkeypatch)

    def ring(cx, cy, rx, ry):
        return [(cx + rx * math.cos(2 * math.pi * i / 48), cy + ry * math.sin(2 * math.pi * i / 48)) for i in range(48)]
    micro = sr._country("Microland", 12.0, 42.0, 0.03, 0.022)
    big = sr._country("Bigland", 12.0, 42.0, 6.0, 4.0)
    big["polygons"] = [[ring(12.0, 42.0, 6.0, 4.0), list(reversed(ring(12.0, 42.0, 0.03, 0.022)))]]
    far = sr._country("Farland", 20.5, 42.0, 2.5, 2.5)
    world = [micro, big, far]
    monkeypatch.setattr(geo, "countries", lambda: world)
    monkeypatch.setattr(geo, "find_country", lambda name, **k: next((c for c in world if name.lower() in c["names"]),
                                                                     None))


def test_r3_a_microstates_name_is_drawn_off_its_ground_or_the_map_is_declined(tmp_path, monkeypatch):
    """Ruling R3: a home name with no place in its own ground nor on open water beside it (a landlocked microstate) is
    essential: set off its ground over the land beside it, with a leader to its territory, on its halo or the held
    plate; the map is not drawn naming BIGLAND and not MICROLAND."""
    from src import graphics
    _locked_world(monkeypatch)
    # the close-up zooms to the microstate until its fill holds the name; held as a real microstate is (the fill holds it
    # nowhere at any size), so the rest of the ladder is what is exercised
    monkeypatch.setattr(graphics, "country_name_place", lambda *a, **k: None)
    place = {"lat": 42.0, "lon": 12.0, "label": "Old Town", "country": "Microland", "approximate": False}
    _rec, lay, _om, _f = _map(tmp_path, place, (1080, 1920), monkeypatch=monkeypatch)
    assert lay["country"] is not None and lay["country"]["text"] == "MICROLAND", (lay["country"], lay["home_drop"])
    assert not lay["country"]["inside"] and lay["country"]["leader"], lay["country"]


def test_r3_a_home_unnamed_beside_named_neighbours_declines(tmp_path, monkeypatch):
    """Ruling R3, the last step: where no place holds the home's name (here: no place off its ground either), the map
    is declined, never drawn with the neighbours named and the home not."""
    from src import graphics, refusal
    _synthetic(monkeypatch, MICRO_WORLD)
    monkeypatch.setattr(graphics, "country_outside_place", lambda *a, **k: None)
    monkeypatch.setattr(graphics, "country_name_place", lambda *a, **k: None)
    place = {"lat": 42.0, "lon": 12.0, "label": "Old Town", "country": "Microland", "approximate": False}
    with refusal.collecting(), graphics.poster_only(), pytest.raises(refusal.LayoutError) as e:
        graphics.render_map(place, tmp_path / "m.mp4", 1080, 1920)
    assert getattr(e.value, "code", "") == "map_home_label_refused", e.value


def test_n10_every_neighbour_in_view_is_named_or_recorded(tmp_path, monkeypatch, caplog):
    """Ruling N10: every drop recorded: a base name that gives way to an unnamed adjacent neighbour (Rome's HUNGARY for
    VATICAN) is recorded with that reason unless it is named again; every visible country is named or on the ledger."""
    import logging
    import re

    from src import graphics
    seen = []
    real = graphics.yield_part
    monkeypatch.setattr(graphics, "yield_part", lambda s, el, rule, why: seen.append((el, rule, why)) or real(
        s, el, rule, why))
    _synthetic(monkeypatch, GIVE_WAY_WORLD)
    with caplog.at_level(logging.INFO, logger="src.graphics"):
        _rec, lay, omitted, _f = _map(tmp_path, {"lat": 42, "lon": 12, "label": "Site", "country": "Homeland"},
                                      (1080, 1920), monkeypatch=monkeypatch)
    named = set(lay["neighbours"])
    gave = {n.strip() for m in re.findall(r"the base's name\(s\) (.+?) give way", caplog.text) for n in m.split(",")}
    assert gave, "the world is built so a far base name gives way to an unnamed adjacent one"
    recorded = {el.rsplit(" ", 1)[-1] for el, rule, _w in seen if rule == graphics.MAP_BASE_NAME_RULE}
    for nm in gave:
        assert nm in named or nm in recorded, (nm, named, recorded)
    rows = {o["omitted"] for o in omitted}
    for c in ("WESTLAND", "FARLAND", "SOUTHLAND"):
        assert c in named or f"the neighbour's name {c}" in rows, (c, named, rows)


# Farland, a non-neighbour drawn into the zooming base, gives way to Southland, an adjacent neighbour the base left unnamed
GIVE_WAY_WORLD = [("Homeland", 12, 42, 4, 3), ("Westland", 0, 42, 8.05, 0.3), ("Farland", 6.5, 46.5, 3.0, 1.6),
                  ("Southland", 12, 36.2, 4, 2.9)]


def test_b2_the_framing_takes_no_slot_for_an_enclave_inside_the_home(monkeypatch):
    """4269661a: the framing reframes for the two nearest true neighbours that can take a name; an enclave inside the
    home's own outline (Vatican, San Marino) has no side of the frame and takes no slot (it pushed out a real one)."""
    from src import geo, graphics
    _synthetic(monkeypatch, [("Homeland", 12, 42, 4, 3), ("Pocket", 12.3, 42.1, 0.08, 0.06),
                             ("Westland", 0, 42, 8.05, 0.3), ("Southland", 12, 36.2, 4, 2.9)])
    read = []

    class Spy(dict):
        def get(self, key, default=None):
            if key == "label_at":
                read.append(self["display"].upper())
            return super().get(key, default)
    world = [Spy(c) for c in geo.countries()]
    monkeypatch.setattr(geo, "countries", lambda: world)
    home = next(c for c in world if c["display"] == "Homeland")
    assert graphics.enclave_of(home, next(c for c in world if c["display"] == "Pocket"))
    monkeypatch.setattr(graphics, "neighbours_in_view", lambda *a, **k: [("POCKET", True), ("WESTLAND", True),
                                                                          ("SOUTHLAND", True)])
    monkeypatch.setattr(graphics, "close_neighbours", lambda *a, **k: [])

    class Stop(Exception):
        pass

    def stop(*a, **k):
        raise Stop
    monkeypatch.setattr(graphics, "view_masks", stop)
    with pytest.raises(Stop):
        graphics.locator_name_frame(42.0, 12.0, home, 1080, 1920, 10.0, (540.0, 960.0), "Site", "pin")
    assert "POCKET" not in read and {"WESTLAND", "SOUTHLAND"} <= set(read), read


ODESSA = {"lat": 46.4825, "lon": 30.7233, "label": "Odessa", "country": "Ukraine"}


@needs_geo
def test_b3_odessa_black_sea_is_drawn_or_on_the_ledger(tmp_path, monkeypatch):
    """Ruling B3, the real map: Odessa 9:16 lost BLACK SEA with no ledger row at 9c5392b3; the sea's name is drawn at the
    gate on every delivered view, or recorded."""
    from src import graphics
    _rec, lay, omitted, frame = _map(tmp_path, ODESSA, (1080, 1920), monkeypatch=monkeypatch)
    rows = {o["omitted"] for o in omitted}
    assert "Black Sea" in lay["water"] or "the sea's name BLACK SEA" in rows, (lay["water"], rows)
    plates = _label_plates(tmp_path)
    assert graphics.delivered_shortfalls(frame, plates) == {}


def test_r2_the_home_name_is_re_placed_inside_its_fill_before_its_plate(monkeypatch):
    """N8 (R2 re-placement): raised, a home name whose first place in its fill no ink reads on is set at another place
    in its fill, at its own size, as INK type, before the held plate (no test reached the re-placed spot)."""
    from PIL import Image, ImageDraw

    from src import graphics
    w, h = 1080, 1920
    rings = [[(100.0, 300.0), (980.0, 300.0), (980.0, 1600.0), (100.0, 1600.0)]]
    got = graphics.country_name_place("HOMELAND", rings, (540.0, 1500.0), (500, 1450, 580, 1480), [], w, h, 28)
    assert got is not None
    spot = graphics.CountrySpot(got[0], got[1], 28, True)
    rest = Image.new("RGB", (w, h), (205, 200, 190))                 # a light fill: INK type reads anywhere ...
    b = spot.box
    ImageDraw.Draw(rest).rectangle([b[0] - 12, b[1] - 12, b[2] + 12, b[3] + 12], fill=(50, 50, 52))   # ... but here
    tok = graphics._LABEL_BOOST.set({"country": (1.2, 4.3, "video_platform", 1)})
    try:
        cn = graphics.country_name(rest, "HOMELAND", spot, rings, None, None, (540.0, 1500.0), (500, 1450, 580, 1480),
                                   [], [], w, h)
    finally:
        graphics._LABEL_BOOST.reset(tok)
    assert cn is not None and cn.inside and not cn.plate, cn
    assert cn.px == 28 and tuple(cn.xy) != tuple(spot.xy), (cn.xy, spot.xy)


def test_b3_a_close_up_name_and_the_home_name_outside_take_the_held_plate_after_their_deepest_halo():
    """Ruling B3 (non-essential) and R3 (the home's name outside its ground): short on the deepest halo, the held INK
    plate is the next rung (judged on the delivered frame), and only short on it is the name withheld (or the map
    declined)."""
    from PIL import Image

    from src import brand, graphics
    for key in ("neighbour_SOUTHLAND", "country"):
        b = {key: (graphics.HALO_DEEPEST_BOOST, 4.2, "video_platform", graphics.LABEL_REPLAN_MAX)}
        b = graphics.next_boosts(b, {key: (4.3, "video_platform", 5.0, graphics.NEIGHBOUR_PLATE_RUNG - 1)})
        assert b[key][0] < float("inf") and b[key][4] == graphics.NEIGHBOUR_PLATE_RUNG, b
        b = graphics.next_boosts(b, {key: (4.3, "video_platform", 5.0, graphics.NEIGHBOUR_PLATE_RUNG)})
        assert b[key][0] == float("inf"), b
    rest = Image.new("RGB", (1080, 1920), (90, 85, 80))     # relief no halo carries the names on
    tok = graphics._LABEL_BOOST.set({"neighbour_SOUTHLAND": (2.0, 4.2, "v", 4, graphics.NEIGHBOUR_PLATE_RUNG),
                                     "country": (2.0, 4.2, "v", 4, graphics.HOME_OUT_PLATE_RUNG)})
    try:
        nb = graphics.NeighbourName("Southland", ("S O U T H L A N D",), 27, (540.0, 900.0), (400, 880, 680, 920))
        pls = graphics.neighbour_plates(rest, [nb])
        cn = graphics.CountryName("HOMELAND", (540.0, 1200.0), 24, brand.COUNTRY_OUT_FILL, (440, 1188, 640, 1212),
                                  False, 0.0, 0.9)
        home = graphics.country_plate(rest, cn)
    finally:
        graphics._LABEL_BOOST.reset(tok)
    assert pls and all(getattr(p, "backing", None) is not None and p.contrast >= 4.5 for _n, p in pls)
    assert getattr(home, "backing", None) is not None and home.contrast >= 4.5


@needs_geo
def test_b3_a_base_names_raised_target_never_drops_it(tmp_path, monkeypatch):
    """Ruling B3 for the names drawn into the base: a raised (finite) target steers the halo, the gate decides whether
    the name is drawn (it was dropped once under the raised target). Rome's base draws AUSTRIA from the relief (the
    synthetic world draws no base names: needs_geo)."""
    from src import graphics
    drawn_in_base: list[set[str]] = []
    real_plates = graphics._base_name_plates
    monkeypatch.setattr(graphics, "_base_name_plates", lambda *a, **k: (
        lambda got: drawn_in_base.append({p.text for p in got}) or got)(real_plates(*a, **k)))
    _rec, lay, _om, _f = _map(tmp_path, ROME, (1080, 1920), "plain", monkeypatch)
    base = set().union(*drawn_in_base) & set(lay["neighbours"])
    assert base, (drawn_in_base, lay["neighbours"])
    skips: list[set[str]] = []
    real_relief = graphics.relief_base
    monkeypatch.setattr(graphics, "relief_base", lambda *a, **k: skips.append(
        {str(n).upper() for n in (k.get("skip") or ())}) or real_relief(*a, **k))
    tok = graphics._LABEL_BOOST.set({f"neighbour_{n}": (40.0, 4.2, "video_platform", 1) for n in base})
    try:
        _rec2, lay2, _om2, _f2 = _map(tmp_path, ROME, (1080, 1920), "raised", monkeypatch)
    finally:
        graphics._LABEL_BOOST.reset(tok)
    # never taken out of the base for its raised target (the close-up could name it again elsewhere: not the point)
    assert not (base & set().union(*skips)), (base, skips)
    assert base <= set(lay2["neighbours"]), (base, lay2["neighbours"])


@needs_geo
def test_n5_a_name_drawn_into_the_base_on_a_blocked_side_is_dropped_and_recorded(tmp_path, monkeypatch):
    """N8 (review N5): a name the zooming base draws that lies on an unnamed neighbour's side is dropped from the base
    (drawn again without it) and recorded, as the close-up's are. Rome's base draws its names from the relief (the
    synthetic world has no relief, so no base names: needs_geo); the side test (side_blocked) is held to say the base's
    names lie on a blocked side, so the renderer's own N5 branch is what is exercised."""
    from src import graphics
    drawn_in_base: list[set[str]] = []
    real_plates = graphics._base_name_plates
    monkeypatch.setattr(graphics, "_base_name_plates", lambda *a, **k: (
        lambda got: drawn_in_base.append({p.text for p in got}) or got)(real_plates(*a, **k)))
    _rec, lay, _om, _f = _map(tmp_path, ROME, (1080, 1920), "plain", monkeypatch)
    base = set().union(*drawn_in_base) & set(lay["neighbours"])   # names the base draws that the map shows (AUSTRIA)
    assert base, ("the base draws a name", drawn_in_base, lay["neighbours"])
    # the give-way (neighbours_in_view without `where`) sees no adjacency, so it takes no base name first; the side test
    # (with `where`) sees the base's names as non-neighbours: the base's own N5 step is what decides them
    real_niv = graphics.neighbours_in_view

    def niv(*a, **k):
        got = real_niv(*a, **k)
        if k.get("where") is None:
            return [(n, False) for n, _adj in got]
        return [(n, adj and n not in base) for n, adj in got]
    monkeypatch.setattr(graphics, "neighbours_in_view", niv)
    monkeypatch.setattr(graphics, "side_blocked",
                        lambda cands, unnamed, where, anchor: {c: "FRANCE" for c in cands if c in base})
    skips: list[set[str]] = []
    real_relief = graphics.relief_base
    monkeypatch.setattr(graphics, "relief_base", lambda *a, **k: skips.append(
        {str(n).upper() for n in (k.get("skip") or ())}) or real_relief(*a, **k))
    _rec2, lay2, om2, _f2 = _map(tmp_path, ROME, (1080, 1920), "blocked", monkeypatch)
    assert base <= set().union(*skips), ("the base is drawn again without them", base, skips)
    rows = {o["omitted"]: o for o in om2}
    for nm in base:
        assert nm not in lay2["neighbours"], (nm, lay2["neighbours"])
        row = rows.get(f"the neighbour's name {nm}")
        assert row is not None and "FRANCE" in row["reason"], (nm, list(rows))
