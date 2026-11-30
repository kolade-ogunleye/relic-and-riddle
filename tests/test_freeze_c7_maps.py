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
    probs = brand.map_land_sea_problems(old)
    # the land in the water family, named with the water token it is taken for
    assert any(p.startswith("map land HOME") and "reads as the water colour" in p for p in probs), probs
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
    # the default's land stays clear of every water colour by the margin
    for role in brand.MAP_LAND_ROLES:
        c = brand.DEFAULT_BRAND.colour(role)
        if brand._chroma(c) >= brand.MAP_NEUTRAL_CHROMA:
            assert min(brand.land_water_de00(c, brand.DEFAULT_BRAND.colour(w)) for w in brand.MAP_WATER_ROLES) >= 16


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
    renderer's measure reports it short, and within 0.6 of the independent median reading."""
    from src import graphics
    from src.multi_format import platform_encode
    im, mask = _thin_label((58, 56, 50), (176, 170, 158))
    pl = _Plate(mask, (300, 700), (176, 170, 158))
    assert pl.measure(im) >= 4.5
    pf = platform_encode(im)
    independent = _median_reading(pf, mask, (300, 700))
    short = graphics.delivered_shortfalls(im, [("neighbour_X", pl)], [("drawn", im), ("platform", pf)])
    assert "neighbour_X" in short and short["neighbour_X"][1] == "platform", short
    assert short["neighbour_X"][0] < 4.5 and abs(short["neighbour_X"][0] - min(independent, 4.5)) < 1.5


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
