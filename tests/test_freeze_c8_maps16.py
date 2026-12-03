"""Design freeze cycle 8, stream maps16: map labels by construction (decision maps-contrast-by-construction,
2026-11-30; REDESIGN-BY-CONSTRUCTION, 2026-12-01). Each test fails when its rule is reverted (the revert in its
docstring)."""
from __future__ import annotations

import pytest
from omission_ledger import omission_ledger  # noqa: F401  (autouse: renders record into a ledger, as make_all)
from PIL import Image

from src import brand, graphics
from src.typography import get_font, plan_text


def _relief(size=(1920, 1080), lo=40, hi=110, seed=8):
    """A busy land ground: LAND_TINT-hued relief from `lo` to `hi` luma."""
    import numpy as np
    rng = np.random.default_rng(seed)
    w, h = size
    noise = rng.random((h // 8 + 1, w // 8 + 1))
    big = np.asarray(Image.fromarray((noise * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC), np.float32) / 255
    lum = lo + (hi - lo) * big
    tint = np.asarray(brand.LAND_TINT, np.float32) / max(brand.LAND_TINT)
    return Image.fromarray(np.clip(lum[..., None] * tint, 0, 255).astype(np.uint8), "RGB")


def _name_plate(ground, text="E S T O N I A", xy=(400, 300), px=30, fill=None):
    return plan_text(ground, xy, text, get_font(brand.TEXT_FONT, px, weight=graphics.MAP_NAME_WEIGHT),
                     fill or brand.MAP_NAME, "la", target=1.0, max_halo=0.0)


def test_a_light_names_known_ground_stands_the_ratio_as_drawn():
    """GroundCalm: on bright relief a STONE_LT name is under the gate; on its known ground it stands
    LABEL_GROUND_RATIO as drawn, and the relief outside its footprint is untouched.
    Revert: GroundCalm.draw returns `im` unchanged."""
    import numpy as np
    ground = _relief(lo=70, hi=150)
    bare = _name_plate(ground)
    assert bare.measure(bare.draw(ground.copy())) < brand.TEXT_CONTRAST
    calm = graphics.GroundCalm(ground.size, graphics.plate_marks([bare]), brand.MAP_NAME, graphics.ground_reach(1920))
    calmed = calm.draw(ground.copy())
    on = _name_plate(calmed)
    assert on.measure(on.draw(calmed.copy())) >= graphics.LABEL_GROUND_RATIO * 0.97
    a, b = np.asarray(ground), np.asarray(calmed)
    x0, y0, x1, y1 = calm.box
    outside = np.ones(a.shape[:2], bool)
    outside[y0:y1, x0:x1] = False
    assert (a[outside] == b[outside]).all()


def test_r3_r4_a_names_known_ground_is_one_even_field_from_its_box():
    """Round 7b (lander rulings R3 + R4, 2026-12-02; restates "a dark name's ground is lifted never past its own
    light", whose relief-shaped lift read as pale patches under RUSSIA): under a name, every row of it, the ground is
    ONE rounded field built from the name's box, and inside it the relief is replaced by one even tone: the flat fill
    where that stands the ratio (the home's INK on HOME_TINT), so the field's L* spread is under 1.
    Revert: the field grown from the glyphs (core = dilate(ink)) or the relief kept (tone = src)."""
    import cv2
    import numpy as np
    gold = np.asarray(brand.HOME_TINT, np.float32)
    rng = np.random.default_rng(3)
    shade = 0.86 + 0.14 * rng.random((1080, 1920, 1)).astype(np.float32)
    ground = Image.fromarray(np.clip(gold * shade, 0, 255).astype(np.uint8), "RGB")
    rows = [_name_plate(ground, "H O M E", (400, 300), fill=brand.INK),
            _name_plate(ground, "L A N D S W I D E", (400, 345), fill=brand.INK)]
    calm = graphics.GroundCalm(ground.size, graphics.plate_marks(rows), brand.INK, graphics.ground_reach(1920))
    a = calm.alpha_mask
    assert cv2.connectedComponents((a > 0.02).astype(np.uint8), connectivity=8)[0] - 1 == 1
    x0, y0, x1, y1 = calm.box
    ink = [(np.nonzero(np.asarray(p.glyphs) > 0), p.origin) for p in rows]
    right = max(int(o[0] + xs.max()) for (ys, xs), o in ink)               # the longer row's end
    (ys0, xs0), o0 = ink[0]
    assert o0[0] + xs0.max() < right - 60                                   # the short row ends well before it
    gap = (right - 5 - x0, int(o0[1] + ys0.min()) + 2 - y0)                 # beside the short row, under its line
    assert a[gap[1], gap[0]] >= 0.999, "the field is the box's, not the glyphs'"
    out = np.asarray(calm.draw(ground.copy()), np.float32)[y0:y1, x0:x1] / 255
    lin = graphics._to_linear(out) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    L = np.where(lin > 0.008856, 116 * np.cbrt(lin) - 16, 903.3 * lin)[a >= 0.999]
    assert np.percentile(L, 95) - np.percentile(L, 5) < 1.0


def test_r3_a_sea_names_field_is_never_darker_than_the_seas_own_darkest_fill():
    """Round 7b (R3 and its addendum: the second palettes' black cloud): a sea's name whose ratio no ground can reach
    (its cap is black) takes the palette's calm tone for water, the sea's own darkest flat fill, never black.
    Revert: field_tone without the ground's own darkest bound."""
    import numpy as np
    lum = np.array([0.2126, 0.7152, 0.0722], np.float32)
    deep = graphics._to_linear(np.asarray(brand.SEA_DEEP, np.float32) / 255) @ lum
    ink = (110, 136, 166)                                         # the second palettes' sea name: cap 0
    assert graphics.ground_cap(ink)[1] == 0.0
    tone = graphics.field_tone(ink, True, sea=brand.SEA_TOP)
    assert float(tone @ lum) >= deep - 1e-6
    flat = graphics.field_tone(brand.MAP_NAME, True, sea=brand.SEA_TOP)   # 8.5:1 on the sea: its flat fill, unchanged
    assert np.allclose(flat, graphics._to_linear(np.asarray(brand.SEA_TOP, np.float32) / 255), atol=1e-6)


def test_the_platform_model_is_judged_at_its_own_size():
    """J1: the platform view is the platform model's own frame (960 wide), on 16:9 and 9:16 alike.
    Revert: delivered_views uses multi_format.platform_encode (scaled back to the frame)."""
    for size in ((1920, 1080), (1080, 1920)):
        views = dict(graphics.delivered_views(Image.new("RGB", size, (20, 24, 30))))
        pf = views.get("video_platform", views.get("platform"))
        assert pf.size[0] == 960, (size, pf.size)


def test_one_delivered_picture_reads_alike_on_both_ratios():
    """J1's reason: the same delivered glyphs (a 16:9 name twice the 9:16 one's size, both 24 px at the model's
    width) on the same ground read alike on the platform view (within 0.6), where measured back at the frame's size
    they read about 0.7 apart."""
    import numpy as np  # noqa: F401
    reads = []
    for size, px in (((1920, 1080), 54), ((1080, 1920), 27)):
        g = Image.new("RGB", size, (30, 28, 25))
        p = _name_plate(g, "S O U T H  S E A", (60, 300), px)
        frame = p.draw(g.copy())
        pf = graphics.platform_delivered(frame)
        reads.append(graphics.measure_scaled(p, pf, frame.size))
    assert abs(reads[0] - reads[1]) < 0.6, reads


def test_16x9_map_labels_meet_the_16x9_label_floor():
    """Fix-list item 7: TYPE_FLOOR's 16:9 label row (30 px) is in force on maps and routes; 9:16 unchanged.
    Revert: map_floored returns floored (9:16 only)."""
    from src.brand_system import label_floor_px
    floor = label_floor_px(1920, 1080)
    assert graphics.map_name_px(1920, 1080) >= floor
    assert min(graphics.place_steps(1920, 1080)) >= floor
    assert graphics.map_floored(graphics.WATER_PX, 1920, 1080) >= floor
    assert graphics.map_floored(graphics.COUNTRY_OUT_PX, 1920, 1080) >= floor
    assert graphics.map_name_px(1080, 1920) == graphics.floored(graphics.MAP_NAME_PX, 1080, 1920)


@pytest.mark.parametrize("width,height", [(1920, 1080), (1080, 1920)])
def test_scale_figures_stand_outside_their_ring_of_the_bar(width, height):
    """TY-A1 / panel 9 class 5: a figure's ring (its known ground, ground_reach) never reaches the bar's line or the
    end tick it names, so no ground or plate of the figure lies over them.
    Revert: scale_bar(..., air=...) ignored (SCALE_LABEL_AIR)."""
    from src.graphics import ink_box
    bar = graphics.scale_bar(42.0, 900.0 / 3.0, "", bar_range=graphics.scale_range(width, height),
                             air=graphics.scale_label_air(width))
    font = graphics.scale_label_font(width, height)
    x, y = 300.0, 600.0
    reach = graphics.LABEL_GROUND_RING * max(1.0, width / 960)   # the ring's outer edge on the frame
    tick_top = y - graphics.SCALE_TICK - graphics.SCALE_CASE_W
    tick_bottom = y + graphics.SCALE_TICK + graphics.SCALE_CASE_W
    for name, text, xy in graphics.scale_bar_label_specs(bar, x, y, font):
        bb = ink_box(xy, text, font, "ls", font.size * graphics.SCALE_LABEL_TRACK)
        if name == "scale":
            assert tick_top - bb[3] >= reach, (name, bb, tick_top, reach)
        else:
            assert bb[1] - tick_bottom >= reach, (name, bb, tick_bottom, reach)


def test_a_map_plate_holds_the_measures_whole_ring():
    """c7 re-review ("the plate measure at about 24 px"): a map label's held plate reaches ground_reach past its ink
    whatever its size, so its ring never reads the ground beyond the plate.
    Revert: plate_ring_extra returns []."""
    from src.typography import plan_label
    ground = Image.new("RGB", (1920, 1080), (150, 140, 125))
    font = get_font(brand.TEXT_FONT, 24, weight=500)
    rows = [((400, 300), "SOUTH PACIFIC OCEAN", font, "ls", 0)]
    plates, rec = plan_label(ground, rows, (brand.BONE,), target=brand.TEXT_CONTRAST, only=("plate", 0),
                             extra=graphics.plate_ring_extra(rows, 1920))
    assert rec.get("shown"), rec
    from src.graphics import ink_box
    ib = ink_box(*rows[0][:2], font, "ls", 0)
    pb = plates[0].backing.parent.box
    r = graphics.ground_reach(1920) - 1
    assert pb[0] <= ib[0] - r and pb[1] <= ib[1] - r and pb[2] >= ib[2] + r and pb[3] >= ib[3] + r, (pb, ib)


def test_j2_a_teal_land_beside_a_navy_sea_is_refused():
    """c7 re-review J2: teal or cyan land passed every check beside a blue or navy sea. The absolute water-hue floor
    refuses it; muted earth tones still pass.
    Revert: drop the MAP_WATER_LAB_HUES check in map_land_sea_problems."""
    navy = {"SEA_TOP": (16, 30, 70), "SEA_DEEP": (8, 16, 44), "WATER_FILL": (110, 140, 200)}
    for land, bad in (((48, 118, 106), True), ((57, 117, 99), True), ((83, 64, 45), False), ((90, 95, 60), False)):
        cfg = brand.DEFAULT_BRAND.derive("navy", palette={**navy, "LAND_TINT": land})
        probs = [p for p in brand.map_land_sea_problems(cfg) if p.startswith("map land LAND_TINT")]
        assert bool(probs) is bad, (land, probs)
        if bad:
            assert any("whatever the sea is" in p for p in probs), probs


# ---- the c7 lander's test follow-ups, written against the mechanism that survives the redesign (REVIEW-maps-c7,
# "Lander ruling on the round-3 re-review": the sea-with-no-place row, base names never dropped at a raised target,
# N5, the APPROX plate)

def test_followup_1_a_sea_in_view_with_no_place_for_its_name_writes_a_ledger_row(tmp_path, monkeypatch):
    """Follow-up 1 (J5 / N10): a sea in view whose own water holds no place for its name is on the ledger with
    WATER_NAME_RULE (here a thin gulf between the coast world's home and its Black Sea).
    Revert: record_water_drops' loop runs over [] (`for name, why in []:`)."""
    import json

    from test_freeze_c7_maps import _coast, _map

    from src import geo
    _coast(monkeypatch, tmp_path)
    data = json.loads(geo.MARINE_FILE.read_text(encoding="utf-8"))
    ring = [[33.0, 42.2], [37.0, 42.2], [37.0, 42.32], [33.0, 42.32], [33.0, 42.2]]
    data["features"].append({"type": "Feature", "properties": {"name": "Gulf of Thin", "name_en": "Gulf of Thin",
                                                               "featurecla": "gulf", "scalerank": 3},
                             "geometry": {"type": "Polygon", "coordinates": [ring]}})
    geo.MARINE_FILE.write_text(json.dumps(data), encoding="utf-8")
    geo.marine_polygons.cache_clear()
    place = {"lat": 41.2, "lon": 35.0, "label": "Sinop", "country": "Turkey", "approximate": False}
    _rec, lay, omitted, _f = _map(tmp_path, place, (1080, 1920), "thin", monkeypatch)
    assert "Gulf of Thin" not in lay["water"], lay["water"]
    rows = {o["omitted"]: o for o in omitted}
    row = rows.get("the sea's name GULF OF THIN")
    assert row is not None and row["rule"] == graphics.WATER_NAME_RULE, list(rows)


def test_followup_2_no_label_is_ever_planned_at_a_raised_target():
    """Follow-up 2 (J3), against the surviving mechanism: the delivered measure is a check. A short label's next
    boost is math.inf (withheld, recorded) on its first shortfall, never a finite raise, so no base name (nor any
    label) is dropped at a raised target: there is none.
    Revert: next_boosts raising a short label to its shortfall (the cycle-7 body)."""
    import math
    short = {"neighbour_ROMANIA": (4.0, "video_platform", 4.4, None), "water_Black Sea": (4.2, "video", 5.0, 1),
             "country": (4.3, "video_platform", 6.0, None)}
    out = graphics.next_boosts({}, short)
    assert all(v[0] == math.inf for v in out.values()), out
    assert all(graphics.boosted_target(k, 4.8) in (4.8, math.inf) for k in out)


def test_followup_4_the_approx_qualifier_short_on_its_check_takes_the_held_plate_at_the_gate(tmp_path, monkeypatch):
    """Follow-up 4: the qualifier is essential (an area read as an exact place is false), so where its delivered check
    withholds it (math.inf) it takes the held INK plate at the gate itself before the map is declined.
    Revert: drop the plate-at-the-gate call after the first plan_label (the map is then declined)."""
    import math

    from test_freeze_c7_maps import _coast, _map
    _coast(monkeypatch, tmp_path)
    place = {"lat": 41.0, "lon": 35.0, "label": "Pontus", "country": "Turkey", "approximate": True, "matched": "region"}
    token = graphics._LABEL_BOOST.set({"approx": (math.inf, 4.1, "video_platform", 1)})
    try:
        _rec, _lay, _om, _f = _map(tmp_path, place, (1080, 1920), "approx", monkeypatch)
    finally:
        graphics._LABEL_BOOST.reset(token)
    st = __import__("json").loads((tmp_path / "approx.mp4.labels.json").read_text(encoding="utf-8"))
    assert any(r["text"] == "APPROX. LOCATION" for r in st["labels"]), [r["text"] for r in st["labels"]]


def test_replanned_withholds_a_short_label_at_once_and_still_draws():
    """The check (graphics.replanned) on a stand-in renderer: a label short on its delivered frame is withheld
    (math.inf) on the next plan, never raised; the drawing is still made, in two plans.
    Revert: next_boosts raising a short label (the cycle-7 body): the stand-in then plans more than twice."""
    seen = []

    def go():
        b = {k: graphics.label_boost(k) for k in ("neighbour_X", "water_Y")}
        seen.append(b)
        short = {k: (3.9, "video_platform", 6.1, None) for k, v in b.items() if v != float("inf")}
        if short:
            raise graphics._Replan(short)
        return "drawn"
    assert graphics.replanned(go, "Test") == "drawn"
    assert len(seen) == 2 and seen[0] == {"neighbour_X": 1.0, "water_Y": 1.0}
    assert seen[1] == {"neighbour_X": float("inf"), "water_Y": float("inf")}


def _micro_route(tmp_path, monkeypatch):
    from test_freeze_c7_maps import _locked_world

    from src import refusal
    _locked_world(monkeypatch)
    monkeypatch.setattr(graphics, "country_name_place", lambda *a, **k: None)   # the fill holds the name nowhere
    from src import geo
    pts = {"borgo": (42.6, 11.2), "old town": (42.0, 12.0)}
    monkeypatch.setattr(geo, "locate", lambda topic: dict(
        zip(("lat", "lon"), pts[topic["location"]["name"].lower()]), label=topic["location"]["name"],
        approximate=False, matched="name", country=topic["location"]["country"]))
    stops = [{"place": "Borgo", "country": "Bigland", "label": "Borgo", "latitude": 42.6, "longitude": 11.2},
             {"place": "Old Town", "country": "Microland", "label": "Old Town", "latitude": 42.0, "longitude": 12.0}]
    out = tmp_path / "route.mp4"
    err = None
    with refusal.collecting() as omitted, graphics.poster_only():
        try:
            graphics.render_route(stops, out, 1080, 1920)
        except refusal.LayoutError as e:
            err = e
    lay = None
    if (tmp_path / "route.mp4.layout.json").is_file():
        lay = __import__("json").loads((tmp_path / "route.mp4.layout.json").read_text(encoding="utf-8"))
    return err, lay, [dict(r) for r in omitted]


def test_b5_a_route_into_a_microstate_names_its_home_or_is_declined(tmp_path, monkeypatch):
    """c7 B5 / R3 for routes: a route whose home has no place in its fill nor on open water sets the home's name off
    its ground with its leader; it never draws the neighbours named and the home not.
    Revert: drop the off-ground place in render_route (country_outside_place(..., over_land=True))."""
    err, lay, _om = _micro_route(tmp_path, monkeypatch)
    assert err is None, err
    country = (lay or {}).get("country") or {}
    assert country.get("text") == "MICROLAND" and not country.get("inside") and country.get("leader"), lay


def test_b5_a_route_that_cannot_name_its_home_records_it_and_declines_beside_named_neighbours(tmp_path, monkeypatch):
    """c7 B5: where no place holds the home's name at all, the drop is on the ledger (Rimini to San Marino's was
    not), and a route naming a country none of its stops stands in is declined.
    Revert: drop the record_drop / decline block before r_nbplates in render_route."""
    monkeypatch.setattr(graphics, "country_outside_place", lambda *a, **k: None)
    err, lay, om = _micro_route(tmp_path, monkeypatch)
    rows = [r for r in om if r.get("omitted") == "the home's name MICROLAND"]
    if err is None:
        named = [n for n in ((lay or {}).get("neighbours") or []) if n.upper() not in ("BIGLAND",)]
        assert not named, (named, lay)
    else:
        assert getattr(err, "code", "") == "map_home_label_refused", err
    assert rows and rows[0]["rule"] == graphics.ROUTE_HOME_RULE, om


def test_a_site_name_short_on_its_check_takes_the_held_plate_once_then_is_withheld():
    """The site's and a stop's names are essential: short on the delivered check once, the set takes the overlay
    rule's held plate at the gate (holding the whole ring); short again, it is withheld (the map then declined).
    Revert: place_plate_set without its `plate_now` branch (a short site name withheld at once)."""
    import math
    ground = _relief((1920, 1080), 60, 140)
    font = get_font(brand.TEXT_FONT, 56, weight=700)
    rows = [((500, 400), "CATHERINE PALACE", font, "ls")]
    for n, plated in ((1, True), (2, False)):
        token = graphics._LABEL_BOOST.set({"place": (math.inf, 4.1, "video_platform", n)})
        try:
            got = graphics.place_plate_set(ground, [rows])[0]
        finally:
            graphics._LABEL_BOOST.reset(token)
        drawn = [p for p in got if not p.empty and p.contrast]
        assert bool(drawn) is plated, (n, [(p.empty, p.contrast) for p in got])
        if plated:
            assert getattr(drawn[0], "backing", None) is not None


def test_a_route_stop_short_on_its_check_takes_the_plate_alone():
    """A route's stop names answer their own checks (`keys`): the short stop takes the held plate at the gate, the
    other keeps its rule step; neither is raised.
    Revert: place_plate_set ignoring `keys` (one stop's check then plates or withholds every stop)."""
    import math
    rest = Image.new("RGB", (1080, 1920), (80, 78, 72))
    font = get_font("Montserrat", 40, weight=700)
    labels = [[((300, 800), "SITE NAME", font, "la")], [((300, 1100), "OTHER STOP", font, "la")]]
    token = graphics._LABEL_BOOST.set({"stop0": (math.inf, 3.0, "video_platform", 1)})
    try:
        got = graphics.place_plate_set(rest, labels, keys=["stop0", "stop1"])
    finally:
        graphics._LABEL_BOOST.reset(token)
    assert got[0][0].step == ("plate", 0), got[0][0].step
    assert got[1][0].step != ("plate", 0) and not got[1][0].empty, got[1][0].step


# --- round 2, ruling M1: the platform reading is calibrated against labels of known drawn contrast ---------------

def _grey_at(ground, ratio):
    """The grey ink that stands `ratio` to the flat `ground` (the nearest of the 256 greys)."""
    from src.typography import contrast_ratio
    return min(((v, v, v) for v in range(256)), key=lambda c: abs(contrast_ratio(c, ground) - ratio))


def _calibration_reads(size, px, ground, ratio, text="M A U R I T A N I A", encode=None):
    """(drawn, native, old) for a map name of drawn contrast `ratio` on a flat `ground`: the native reading on the
    platform model's own frame (the gate's), the old one on the model's frame scaled back to the frame's (c7)."""
    from src.multi_format import platform_encode
    g = Image.new("RGB", size, ground)
    p = plan_text(g, (120, 300), text, get_font(brand.TEXT_FONT, px, weight=graphics.MAP_NAME_WEIGHT),
                  _grey_at(ground, ratio), "la", target=1.0, max_halo=0.0)
    frame = p.draw(g.copy())
    model = encode(frame) if encode else graphics.platform_delivered(frame)
    return (p.measure(frame), graphics.measure_scaled(p, model, frame.size),
            graphics.measure_scaled(p, platform_encode(frame), frame.size))


_GROUNDS = ((196, 176, 120), (28, 34, 44))      # a light (gold) ground under dark ink, a dark (navy) under light ink
_RATIOS = (3.0, 4.5, 6.0, 8.0)


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_m1_the_native_reading_recovers_known_drawn_contrast_at_every_map_label_size(size):
    """M1 calibration: names of known drawn contrast (3.0, 4.5, 6.0, 8.0:1) through the platform model (960 px, q70,
    4:2:0) read back within 10 % on flat grounds and in rank, at the map's floor and its largest name; the old reading
    (the model's frame scaled back up, c7) does not (16:9: 22-57 % low). Revert: measure_scaled's surround from 1 px
    (40 px 16:9 MAURITANIA reads 13 % low), or delivered_views' platform view scaled back up (platform_encode)."""
    w, h = size
    floor = graphics.map_floored(1, w, h)
    errs_old = []
    for px in (floor, graphics.map_name_px(w, h) if h > w else 48):
        for ground in _GROUNDS:
            reads = []
            for ratio in _RATIOS:
                drawn, nat, old = _calibration_reads(size, px, ground, ratio)
                assert abs(drawn / ratio - 1) < 0.01, (drawn, ratio)
                assert abs(nat / drawn - 1) <= 0.10, (size, px, ground, ratio, drawn, nat)
                errs_old.append(old / drawn - 1)
                reads.append(nat)
            assert reads == sorted(reads), (size, px, ground, reads)
    if w > h:
        assert max(errs_old) < -0.10, errs_old      # the old reading fails every 16:9 case
    else:
        assert min(errs_old) < -0.10, errs_old      # and some 9:16 ones
        # the encoded frame's surround (from 2 px, the first band at its median): the 9:16 floor's 8:1 name reads
        # back within 5 % (from 1 px, 10 % low: the q70 encode's ring in the first px band)
        drawn, nat, _old = _calibration_reads(size, floor, _GROUNDS[0], 8.0, text="E S T O N I A")
        assert abs(nat / drawn - 1) <= 0.05, (drawn, nat)


def test_m1_the_16x9_map_floor_is_where_the_encode_keeps_the_drawn_contrast():
    """MAP_DELIVERED_PX: at the old 16:9 floor (30 px, 15 at the model's width) the q70 encode itself takes a 6:1 name
    more than 10 % under its drawn ratio; the same reading on the same frame encoded at q95 reads back within 5 %
    (so the reading is calibrated, the loss is the encode's). The map floor on 16:9 is 36 px (18 delivered), where it
    holds within 10 %. Revert: MAP_DELIVERED_PX 0 (the floor back to 30 px)."""
    assert graphics.map_floored(1, 1920, 1080) == 36
    assert graphics.map_floored(1, 1080, 1920) == 27                     # 9:16 keeps TYPE_FLOOR's 27 px
    def hi(f):
        return graphics._jpeg(f.convert("RGB").resize((960, 540), Image.Resampling.LANCZOS), quality=95,
                              subsampling=2)
    q70, q95 = [], []
    for ground in _GROUNDS:
        for ratio in _RATIOS:
            drawn, nat, _old = _calibration_reads((1920, 1080), 30, ground, ratio)
            q70.append(nat / drawn - 1)
            drawn, ctl, _old = _calibration_reads((1920, 1080), 30, ground, ratio, encode=hi)
            q95.append(ctl / drawn - 1)
    assert min(q70) < -0.10, q70
    assert max(abs(e) for e in q95) <= 0.05, q95


# --- round 2, ruling M4: a label's own marker dot and leader are not its ground ----------------------------------

def test_m4_a_labels_own_dot_is_left_out_of_its_ring_on_every_view():
    """M4: a light stop name set beside its own dot (bone ring in an ink keyline) reads its ground, not the dot: with the dot's pixels as its
    own_marks it measures as on the bare ground, on the frame and on the platform model's frame; without them the dot
    in its ring pulls it under the gate. Another label's dot stays ground. Revert: measure_scaled ignoring
    own_marks (or typography's `exclude`)."""
    size = (1920, 1080)
    ground = Image.new("RGB", size, (98, 100, 106))     # BONE on it about 5.4:1
    p = _name_plate(ground, "C I T A D E L", (400, 300), 36, fill=brand.BONE)
    bare = p.draw(ground.copy())
    dotted = graphics._draw_dot(bare.copy(), (388, 322), 1.0)   # its dot 1 px off its first letter
    own = graphics.own_marks_between(dotted, bare)
    assert own.any()
    views = [(dotted, size), (graphics.platform_delivered(dotted), size)]
    reads_bare = [graphics.measure_scaled(p, graphics.platform_delivered(bare) if im.size != size else bare, size)
                  for im, _s in views]
    without = [graphics.measure_scaled(p, im, s) for im, s in views]
    p.own_marks = own
    try:
        with_own = [graphics.measure_scaled(p, im, s) for im, s in views]
    finally:
        del p.own_marks
    assert min(without) < brand.TEXT_CONTRAST, without
    for w_, b_ in zip(with_own, reads_bare):
        assert w_ >= brand.TEXT_CONTRAST and abs(w_ / b_ - 1) < 0.08, (with_own, reads_bare)


# --- round 2, ruling M2: the home's name short on its check takes the held plate where it stands, once ----------

def test_m2_the_home_name_short_once_takes_the_held_plate_where_it_stands():
    """M2 (Richat 16:9, MAURITANIA 4.43 on its x264 frame): the home's name short on its first delivered check is set
    where it stands on the overlay rule's held INK plate, bone on it, at the gate, holding the measure's ring
    (plate_ring_extra); label_checked counts the checks (a second shortfall declines the map). Revert:
    home_plate_plates not called (the home's name dropped and the map declined on its first shortfall)."""
    import math
    rest = _relief((1920, 1080), 120, 200)
    cn = graphics.CountryName("MAURITANIA", (900, 500), 48, (60, 50, 30), (700, 470, 1100, 530), True, 0.85, 0.0)
    got = graphics.home_plate_plates(rest, cn)
    assert [n for n, _p in got] == ["country"], got
    pl = got[0][1]
    assert getattr(pl, "backing", None) is not None and tuple(pl.fill) == tuple(brand.BONE[:3])
    framed = pl.draw(rest.copy())
    for _v, im in graphics.delivered_views(framed):
        assert graphics.measure_scaled(pl, im, rest.size) >= brand.TEXT_CONTRAST
    for n, want in ((1, 1), (2, 2)):
        token = graphics._LABEL_BOOST.set({"country": (math.inf, 4.43, "video", n)})
        try:
            assert graphics.label_checked(["country"]) == want
        finally:
            graphics._LABEL_BOOST.reset(token)
    assert graphics.label_checked(["country"]) == 0


def test_m2_a_several_row_plate_holds_the_ring_past_its_longer_rows_end():
    """M2, Kailasa 9:16 (root cause): the site's name KAILASA TEMPLE, over ELLORA CAVES on the held plate read 3.17 on
    the platform's frame (round 1): the plate is cut into one band a row, each as wide as its row, and the comma's ring at the
    end of the longer first row fell below the cut, beside the shorter second row, on the light ground. Each row's
    width now carries a ring deep across the cut (plate_ring_extra). Revert: plate_ring_extra without the cross-cut
    boxes."""
    import math
    rest = Image.new("RGB", (1080, 1920), (196, 168, 104))         # the Deccan's light gold relief, flat
    font = get_font(brand.TEXT_FONT, 50, weight=700)        # as drawn: rows 49 px apart, 6 px between their inks
    rows = [((300, 790), "KAILASA TEMPLE,", font, "la"), ((335, 839), "ELLORA CAVES", font, "la")]
    token = graphics._LABEL_BOOST.set({"place": (math.inf, 3.17, "video_platform", 1)})
    try:
        got = graphics.place_plate_set(rest, [rows])[0]
    finally:
        graphics._LABEL_BOOST.reset(token)
    assert got and all(getattr(p, "backing", None) is not None for p in got)
    frame = rest.copy()
    for p in got:
        frame = p.draw(frame)
    named = [("place", p) for p in got]
    assert not graphics.delivered_shortfalls(frame, named), graphics.delivered_shortfalls(frame, named)


# --- round 3 (review F3, F7, F10, F2): the known ground's own region, its wiring, the route's home plate ---------

def _plan_on_known_ground(ground, text="E S T O N I A", xy=(400, 300), px=30):
    font = get_font(brand.TEXT_FONT, px, weight=graphics.MAP_NAME_WEIGHT)
    return graphics.on_known_ground(ground, lambda g: plan_text(g, xy, text, font, brand.MAP_NAME, "la", target=1.0,
                                                                max_halo=0.0), brand.MAP_NAME)


def test_f7_a_name_planned_through_on_known_ground_stands_the_ratio_as_drawn():
    """F7 (the wiring, not the class): a light name planned through on_known_ground on bright relief carries its
    known ground and, drawn as the frames draw it (draw_plate: the ground first), stands LABEL_GROUND_RATIO.
    Revert: on_known_ground never calms (`if calm.empty:` -> `if True:`)."""
    ground = _relief(lo=70, hi=150)
    pl = _plan_on_known_ground(ground)
    assert getattr(pl, "ground", None) is not None
    framed = graphics.draw_plate(ground.copy(), pl)
    assert pl.measure(framed) >= graphics.LABEL_GROUND_RATIO * 0.97


class _TwoRegions:
    """Resting-frame regions with a vertical border at x = `cut`: 1 to its left (the name's land), 2 to its right."""

    def __init__(self, size, cut):
        import numpy as np
        self.size = size
        self._ids = np.ones((size[1], size[0]), np.uint16)
        self._ids[:, cut:] = 2

    def region(self, box, ink):
        return graphics.GroundRegions.region(self, box, ink)

    def ids(self):
        return self._ids


def test_f3_the_known_ground_never_crosses_its_own_regions_edge():
    """F3 (a): the known ground is clipped to the region its ink stands on, LABEL_GROUND_BORDER short of the edge:
    a light name beside a bright neighbouring fill leaves that fill's pixels unchanged (it stained the home's gold
    next to GERMANY, NEPAL, MOLDOVA). Revert: GroundCalm ignores `region` (the render's regions)."""
    import numpy as np
    ground = _relief(lo=70, hi=150)
    cut = int(_plan_on_known_ground(ground).box[2]) + 8   # just past the name's ink: its ground's reach runs past it
    token = graphics._GROUND_REGIONS.set(_TwoRegions(ground.size, cut))
    try:
        pl = _plan_on_known_ground(ground)
    finally:
        graphics._GROUND_REGIONS.reset(token)
    calm = pl.ground
    assert calm is not None and calm.box[2] > cut, calm.box
    framed = np.asarray(graphics.draw_plate(ground.copy(), pl))
    a = np.asarray(ground)
    keep = graphics.LABEL_GROUND_BORDER
    assert (framed[:, cut - keep:] == a[:, cut - keep:]).all()       # the other fill, and the border's own px
    assert pl.measure(Image.fromarray(framed)) >= brand.TEXT_CONTRAST


def test_f3_a_name_the_frames_draw_leaves_no_ground_in_the_base():
    """F3 (b), root cause: a neighbour's name outside the close-up is drawn by the frames only while wholly inside
    the safe box (map_label_plan), but its known ground was drawn into the map's base, so it stayed on every later
    frame as a calmed pill with no name (Odessa, Kailasa, Wieliczka). The base is untouched; the ground is the
    frames' own (transient_ground), clipped to the name's land. Revert: _place_name draws the ground into the base."""
    import numpy as np
    from PIL import ImageDraw
    base = _relief((1200, 900), lo=70, hi=150)
    before = np.asarray(base).copy()
    font = get_font(brand.TEXT_FONT, 40, weight=graphics.MAP_NAME_WEIGHT)
    draw = ImageDraw.Draw(base, "RGBA")
    xy = (300.0, 150.0)
    l_, t_, r_, b_ = draw.textbbox(xy, "LANDIA", font=font, anchor="mm")
    land = [[[(100.0, 60.0), (520.0, 60.0), (520.0, 260.0), (100.0, 260.0)]]]
    transient: list = []
    ok = graphics._place_name({"display": "Landia"}, "LANDIA", font, xy, (l_, t_, r_, b_), 1200, 900, 1.0,
                              (600.0, 400.0, 1100.0, 850.0), None, [], transient, draw, rings=land)
    assert ok and transient and transient[0]["sprite"] is not None
    assert (np.asarray(base) == before).all()
    lab = {"name": "Landia", "box": tuple(int(v) for v in transient[0]["box"]),
           "mask": transient[0]["sprite"], "ground_of": (transient[0]["sprite"],
                                                        (transient[0]["region"][1], transient[0]["region"][0]))}
    calm = graphics.transient_ground(lab, base.size, 1200)
    assert calm is not None and not calm.empty
    x0, y0, x1, y1 = calm.box
    am = np.zeros((900, 1200), np.float32)
    am[y0:y1, x0:x1] = calm.alpha_mask
    assert am[100:200, 200:400].max() > 0.99 and am[:, 521:].max() == 0 and am[:57, :].max() == 0


def test_f2_a_bar_with_no_clear_place_keeps_its_figures_on_its_own_plate_then_the_legend_corner():
    """F2 (Singing Colossi 9:16 lost its bar at M6's air): where no corner place is clear, the bar and its figures
    take their own held plate (a land border may pass under it, never a hard mark), then the legend corner (the
    content box's corner, clear of every word); M6's air between the bar and its figures is kept.
    Revert: furniture_scale_bar returns None after the clear places (the bar omitted)."""
    import numpy as np
    w, h = 1080, 1920
    air = graphics.scale_label_air(w)
    bars = graphics.scale_bar_family(lambda m: graphics.scale_bar(25.0, 7.0, "", m, bar_range=graphics.scale_range(w, h),
                                                                   air=air))
    assert bars
    full = np.ones((h, w), bool)
    # round 7b (R6 + R7): borders and coasts both keep a plate off; with every place on one, the ruled fallback
    soft_only = graphics.furniture_scale_bar(bars, w, h, [], hard=None, soft=full)
    assert soft_only is not None and soft_only.bar.plate and soft_only.corner.startswith("fallback-")
    hard_all = graphics.furniture_scale_bar(bars, w, h, [], hard=full, soft=None)
    assert hard_all is not None and hard_all.bar.plate and hard_all.corner.startswith("fallback-")
    for fb in (soft_only, hard_all):
        assert fb.bar.air == air                                       # M6 binding
        plate = graphics.scale_bar_plate(fb.bar, fb.layout.box, (w, h))
        g_ = graphics.scale_plate_grow(w)
        assert plate is not None and plate.box[0] <= fb.layout.box[0] - g_ + 1 and plate.box[3] >= fb.layout.box[3] + g_ - 1


def test_f10_a_routes_home_name_short_once_takes_the_held_plate_where_it_stands(tmp_path, monkeypatch):
    """F10 (Rimini to Guaita Tower 16:9: SAN MARINO, off its ground with its leader, read 3.99 on the platform's
    view and the route was declined): as a map's (M2), the route's home name short on its first delivered check is
    set where it stands on the held INK plate, once, and the route is drawn.
    Revert: render_route without its r_home_plate block (the route declined: map_home_label_refused)."""
    import math
    calls = []
    real = graphics.home_plate_plates

    def spy(rest, cn):
        got = real(rest, cn)
        calls.append((cn.text, bool(got)))
        return got
    monkeypatch.setattr(graphics, "home_plate_plates", spy)
    token = graphics._LABEL_BOOST.set({"country": (math.inf, 3.99, "video_platform", 1)})
    try:
        err, lay, _om = _micro_route(tmp_path, monkeypatch)
    finally:
        graphics._LABEL_BOOST.reset(token)
    assert err is None, err
    assert calls and calls[0] == ("MICROLAND", True), calls
    assert ((lay or {}).get("country") or {}).get("text") == "MICROLAND", lay


def test_r4_a_neighbours_ring_lies_on_its_own_land_where_the_land_holds_it(monkeypatch):
    """Round 4 (CYPRUS on Damascus, BRAZIL on Nazca 16:9: each name's measured ring reached its border or coast line,
    the clipped known ground left the line light and the delivered check withheld the name): a neighbour's place
    keeps its measured ring as delivered (ground_reach, plus LABEL_GROUND_BORDER) wholly on its country wherever the
    country holds such a place, at a smaller step before a ring that crosses its edge.
    Revert: close_neighbours' place grown NEIGHBOUR_AIR (6 px) only."""
    width, height = 1920, 1080
    air = graphics.ground_reach(width) + graphics.LABEL_GROUND_BORDER

    def place(rings):
        country = {"display": "Mauritania", "names": {"mauritania"}, "label_rank": 2, "type": "Sovereign country",
                   "polygons": [rings]}
        monkeypatch.setattr(graphics, "_view_polygons", lambda *_a: [(country, rings)])
        return graphics.close_neighbours(width, height, None, lambda x, y: (x, y), [], set())
    big = place([[(300, 250), (1600, 250), (1600, 850), (300, 850)]])
    assert len(big) == 1
    w_, h_ = big[0].box[2] - big[0].box[0], big[0].box[3] - big[0].box[1]
    # the land's deepest part (a block 12 px wider than the name each side: it holds the name 6 px clear, not its
    # ring) and, joined to it, a band that holds the ring
    bx0, by0 = 400, 300
    bx1, by1 = bx0 + w_ + 24, by0 + 500
    band_y0, band_y1 = by0, by0 + h_ + 2 * air + 8
    ring = [(bx0, by0), (bx1, by0), (bx1, band_y0), (bx1 + w_ + 2 * air + 60, band_y0),
            (bx1 + w_ + 2 * air + 60, band_y1), (bx1, band_y1), (bx1, by1), (bx0, by1)]
    names = place([ring])
    assert len(names) == 1
    import numpy as np
    from PIL import ImageDraw
    m = Image.new("L", (width, height), 0)
    ImageDraw.Draw(m).polygon(ring, fill=1)
    land = np.asarray(m) > 0
    b = names[0].box
    x0, y0, x1, y1 = int(b[0] - air), int(b[1] - air), int(np.ceil(b[2] + air)), int(np.ceil(b[3] + air))
    assert land[y0:y1, x0:x1].all(), (b, air)                       # the measured ring wholly on its own land

def test_r4_a_held_plate_never_covers_its_own_marker():
    """Round 4 (review F4: the site's held plate reached over its own pin head, 12 of 25 by eye): the marker's box is
    a keep-out for its own label's plate, by construction (typography.held_plate_row): the pin's pixels are the
    ground's, the plate drawn or not, and the plate still holds the name's ink.
    Revert: place_plates without keep_off (the plate's ring-and-a-half reaches over the pin)."""
    import numpy as np
    ground = Image.new("RGB", (1920, 1080), (200, 190, 170))
    import math
    font = graphics.place_font(48)
    xy = (900, 500)
    ink = graphics.ink_box(xy, "PARACAS", font, "ls", 0)
    pin = (ink[0] + 40, ink[3] + 14, ink[0] + 80, ink[3] + 54)     # under the name, inside the plate's reach
    reach = graphics.plate_ring_extra([(xy, "PARACAS", font, "ls", 0)], 1920)
    assert any(r[3] > pin[1] for r in reach)                         # the plate would reach the pin
    token = graphics._LABEL_BOOST.set({"place": (math.inf, 3.9, "video_platform", 1)})   # the held plate, once
    try:
        plain = graphics.place_plates(ground, [(xy, "PARACAS", font, "ls")])
        kept = graphics.place_plates(ground, [(xy, "PARACAS", font, "ls")], keep_off=[pin])
    finally:
        graphics._LABEL_BOOST.reset(token)
    for plates, covers in ((plain, True), (kept, False)):
        assert plates and not plates[0].empty and getattr(plates[0], "backing", None) is not None
        out = np.asarray(plates[0].draw(ground.copy()).convert("RGB"), float)
        g = np.asarray(ground, float)
        x0, y0, x1, y1 = (int(v) for v in pin)
        changed = bool(np.abs(out[y0:y1, x0:x1] - g[y0:y1, x0:x1]).max() > 0)
        assert changed is covers, (covers, plates[0].backing.record())
        box = plates[0].backing.record()["box"] if "box" in plates[0].backing.record() else None
        if box is not None:
            assert box[0] <= ink[0] and box[2] >= ink[2] and box[1] <= ink[1] and box[3] >= ink[3]


def test_r4_a_legend_corner_plate_never_covers_an_island_or_the_home():
    """Round 4 (lander ruling: Richat's legend plate covered the Canary Islands): a legend corner's plate may lie over
    a coast that runs on past it (a mainland's), never over a whole feature: an island wholly in view or the home's
    fill (legend_keep_off). Revert: furniture_scale_bar's legend corner without `whole`."""
    import numpy as np
    w, h = 1080, 1920
    bars = graphics.scale_bar_family(lambda m: graphics.scale_bar(25.0, 7.0, "", m, bar_range=graphics.scale_range(w, h),
                                                                   air=graphics.scale_label_air(w)))
    full = np.ones((h, w), bool)
    land = np.zeros((h, w), bool)
    home = np.zeros((h, w), bool)
    got = graphics.furniture_scale_bar(bars, w, h, [], hard=full, soft=None, whole=graphics.legend_keep_off(home, land))
    assert got is not None and got.corner.startswith("fallback-")    # round 7b: a coast under every place
    pl = graphics.scale_bar_plate(got.bar, got.layout.box, (w, h)).box
    x0, y0, x1, y1 = (int(v) for v in pl)
    islands = land.copy()
    islands[y0 + 10:y1 - 10, x0 + 10:x0 + 40] = True                 # an island wholly in view under that plate
    keep = graphics.legend_keep_off(home, islands)
    assert keep[y0 + 20, x0 + 20]
    moved = graphics.furniture_scale_bar(bars, w, h, [], hard=full, soft=None, whole=keep)
    if moved is not None:                                            # round 7b: the fallback's place moves off it
        q = [int(v) for v in graphics.scale_bar_plate(moved.bar, moved.layout.box, (w, h)).box]
        assert not keep[max(0, q[1]):q[3], max(0, q[0]):q[2]].any()
    mainland = land.copy()
    mainland[y0 + 10:, :] = True                                     # land running off the frame's edge
    assert not graphics.legend_keep_off(home, mainland).any()
    same = graphics.furniture_scale_bar(bars, w, h, [], hard=full, soft=None,
                                        whole=graphics.legend_keep_off(home, mainland))
    assert same is not None and same.corner == got.corner
    every = graphics.furniture_scale_bar(bars, w, h, [], hard=full, soft=None, whole=graphics.legend_keep_off(full, land))
    assert every is None                                             # the home's fill under every corner: no bar


def test_r5_a_site_name_plate_never_meets_its_own_marker():
    """Round 5 (lander ruling on round 4: a name and its own pin never overlap; Aswan's pin head stood inside the
    plate of ASWAN GRANITE QUARRIES, the Q's tail under the baseline): every candidate position for a site name keeps
    its plate's least reach (marker_plate_reach) plus PLATE_KEEP_OFF_AIR off its marker's box, so the held plate's
    cut always clears it. Revert: plate_clear_shift returning 0 (the name at MARKER_LABEL_GAP, its plate on the pin)."""
    from src import typography
    assert typography.PLATE_KEEP_OFF_AIR == 4.0
    for w, h in ((1920, 1080), (1080, 1920)):
        for text in ("ASWAN GRANITE QUARRIES", "QUAY", "PARACAS"):
            for anchor in ((w * 0.5, h * 0.5), (w * 0.3, h * 0.3)):
                for style in ("pin", "dot", "leader"):
                    lay = graphics.marker_layout(style, anchor, text, w, h)
                    font = graphics.place_font(lay.font_px)
                    for t, xy, a in lay.rows:
                        b = graphics.ink_box(xy, t, font, a, 0)
                        assert not graphics.plate_meets_marker(b, lay.marker_box, font), (w, text, anchor, style)
                    for kb in graphics.leader_keep_off(lay, min(w, h) / 1080):
                        g = graphics.marker_plate_reach(font) - 1.0
                        lb = lay.label_box
                        assert (kb[2] <= lb[0] - g or kb[0] >= lb[2] + g or kb[3] <= lb[1] - g
                                or kb[1] >= lb[3] + g), (w, text, anchor, kb, lb)


def test_r5_a_feature_floor_is_one_constant():
    """Round 5 (lander ruling on round 4, the feature-size floor): an island under FEATURE_FLOOR_RING_SQUARES of the
    measure's ring square may lie under a bar's plate; one at the floor is kept off."""
    import numpy as np
    assert graphics.FEATURE_FLOOR_RING_SQUARES == 1.0
    w, h = 1080, 1920
    r = graphics.ground_reach(w)
    home = np.zeros((h, w), bool)
    land = np.zeros((h, w), bool)
    land[100:100 + r, 100:100 + r] = True                 # at the floor: a feature
    land[400:400 + r - 2, 400:400 + r - 2] = True         # under it: not a shape at feed size
    keep = graphics.legend_keep_off(home, land)
    assert keep[100 + r // 2, 100 + r // 2] and not keep[400 + r // 2, 400 + r // 2]


def test_r5_a_lower_row_plate_is_cut_off_its_marker():
    """Round 5 (Aswan 9:16, QUARRIES over the pin: 70 px of the pin under the plate): a lower row's top is the cut
    between rows, nearer its ink than the hold; only the side cut back is held to the ink, so the cut off the marker
    is legal. Revert: every side held to the ink (no cut; the plate stays on the pin)."""
    from src import typography
    ink = (408, 640, 673, 684)
    pin = (508, 698, 572, 794)
    got = typography.held_plate_row((380, 637.5, 700, 720), ink, [pin], 16.8)
    assert got[3] <= pin[1] - typography.PLATE_KEEP_OFF_AIR and got[3] >= ink[3] + typography.held_plate_hold(16.8)
    assert got[1] == 637.5


def test_r3_a_field_cut_by_its_regions_edge_keeps_one_piece():
    """Round 7b (R3: one connected calm per label): where the region's clip cuts a corner piece off the field (a
    lake, a bend of the coast), the largest piece is the name's field and the rest are dropped.
    Revert: the largest-piece rule in GroundCalm removed."""
    import cv2
    import numpy as np
    ground = _relief(lo=70, hi=150)
    p = _name_plate(ground)
    probe = graphics.GroundCalm(ground.size, graphics.plate_marks([p]), brand.MAP_NAME, graphics.ground_reach(1920))
    cut = int(np.nonzero(probe.alpha_mask.max(axis=0) > 0)[0].max()) - 12   # a 4 px gap 12 px in from its end

    def region(box, _ink):
        m = np.ones((box[3] - box[1], box[2] - box[0]), bool)
        m[:, cut:cut + 4] = False
        return m
    calm = graphics.GroundCalm(ground.size, graphics.plate_marks([p]), brand.MAP_NAME, graphics.ground_reach(1920),
                               region=region, border=0)
    n = cv2.connectedComponents((calm.alpha_mask > 0).astype(np.uint8), connectivity=8)[0] - 1
    assert n == 1, n


def test_r6_an_off_ground_plate_keeps_off_a_border_where_a_place_does():
    """Round 7b (R6 + R7, "boundaries are truth"): an off-ground held plate (over_land) takes, after the water-first
    preference, a place whose plate covers no border or coast where one exists.
    Revert: the border/coast count left out of country_outside_place's sort."""
    import numpy as np
    w, h = 1920, 1080
    yy, xx = np.mgrid[0:h, 0:w]
    home = (xx - 960) ** 2 + (yy - 540) ** 2 <= 24 ** 2
    land = np.ones((h, w), bool)
    ids = np.ones((h // 2, w // 2), np.uint16)
    ids[:, : 480] = 3                                    # a border running north-south through the home
    hy, hx = np.nonzero(home[::2, ::2])
    ids[hy, hx] = 2
    got = graphics.country_outside_place("MICROSTATE", home, (960.0, 540.0), [], w, h, (960.0, 300.0), land, None,
                                         (ids, 2), over_land=True)
    assert got is not None
    b, r = got[1], graphics.held_plate_reach(graphics.map_floored(graphics.COUNTRY_OUT_PX, w, h), w) +         graphics.ground_reach(w)                         # round 7c (F2): the plate as drawn, then its ring
    edge = np.zeros(ids.shape, bool)
    edge[:, 1:] |= ids[:, 1:] != ids[:, :-1]
    edge[1:, :] |= ids[1:, :] != ids[:-1, :]
    full = np.repeat(np.repeat(edge, 2, 0), 2, 1)
    q = [max(0, int(b[0] - r)), max(0, int(b[1] - r)), int(b[2] + r), int(b[3] + r)]
    assert not full[q[1]:q[3], q[0]:q[2]].any(), b


def _field_on(colour, sea: bool, fill):
    """A frame of one flat `colour` (all sea or all one land region), a name's field drawn on it; its whole-field px."""
    import numpy as np
    w, h = 1920, 1080
    ground = Image.new("RGB", (w, h), colour)
    regions = graphics.GroundRegions((w, h), lambda lo, la: (0.0, 0.0))
    regions._ids = np.full((h, w), 0 if sea else 1, np.uint16)
    tok = graphics._GROUND_REGIONS.set(regions)
    try:
        p = _name_plate(ground, fill=fill)
        calm = graphics.GroundCalm(ground.size, graphics.plate_marks([p]), fill, graphics.ground_reach(w))
        out = np.asarray(calm.draw(ground.copy()))
    finally:
        graphics._GROUND_REGIONS.reset(tok)
    x0, y0, x1, y1 = calm.box
    return out[y0:y1, x0:x1][calm.alpha_mask >= 0.999]


def test_r3_a_sea_field_is_the_sea_as_drawn_not_its_gradients_mid():
    """Round 7c (re-review F4): a sea name's field is the sea as drawn at its rows (the median of the frame's sea
    there), which stands the ratio to the name, not the palette gradient's mid: no step at the field's edge.
    Revert: GroundCalm.tones passes no `sea` (field_tone's gradient mid)."""
    import numpy as np
    drawn = (20, 30, 45)                                  # 7.7:1 to the neighbour ink, off the gradient's mid
    px = _field_on(drawn, True, brand.MAP_NAME)
    assert px.size and np.abs(px.astype(int) - np.array(drawn)).max() <= 1


def test_r3_a_land_field_is_the_land_as_drawn_round_it():
    """Round 7c (F1: PERU's field stood 3.04 L* off the home relief round it): a land name's field is its region as
    drawn in the ring outside the field where that stands the ratio, not the palette's flat fill.
    Revert: GroundCalm.tones passes no `land` (field_tone's palette flat fill)."""
    import numpy as np
    drawn = (40, 38, 34)                                  # darker than LAND_TINT's flat fill, 6:1 to the name
    px = _field_on(drawn, False, brand.MAP_NAME)
    assert px.size and np.abs(px.astype(int) - np.array(drawn)).max() <= 1


def _palettes(land=None):
    """Every palette the maps are measured on: default, second (Montserrat), second-colours (default face), third;
    `land` replaces the default LAND_TINT first (the others derive from it)."""
    import runpy
    from pathlib import Path
    rs = runpy.run_path(str(Path(__file__).resolve().parents[1] / "docs/reviews/quality-fixes-2026-11/QF-35a/"
                            "render_surfaces.py"), run_name="rs")
    base = brand.DEFAULT_BRAND
    if land is not None:
        base = base.derive(base.name, palette={**dict(base.palette), "LAND_TINT": tuple(land)})
    old = brand.DEFAULT_BRAND
    brand.DEFAULT_BRAND = base
    try:
        return {"default": base, "second": rs["second_brand"](brand, "Montserrat"),
                "second-colours": rs["second_brand"](brand, None), "third": rs["third_brand"](brand)}
    finally:
        brand.DEFAULT_BRAND = old


def _land_sea_cvd_short(palettes):
    from src import colour_vision
    out = []
    for name, cfg in palettes.items():
        land = cfg.colour("LAND_TINT")
        for sea in ("SEA_TOP", "SEA_DEEP"):
            for vision, de in colour_vision.pair_distance(land, cfg.colour(sea)).items():
                if de < colour_vision.MIN_DE00:
                    out.append((name, sea, vision, de))
    return out


def test_r7d_the_land_tint_stays_apart_from_the_sea_under_every_vision_on_every_palette():
    """Round 7d (r4 re-review, lander ruling): LAND_TINT, darkened in 7c to (48, 45, 41) so the neighbour ink stands
    6:1 on its flat fill, keeps the project's colour-vision margin (colour_vision.MIN_DE00, CIEDE2000) to SEA_TOP and
    SEA_DEEP under every simulated vision, on every palette. One step darker (the 7c search's 1 % step of the old
    (56, 53, 48): x0.84 = (47, 45, 40)) falls under it on the third palette (9.8), so the tint has no darker room."""
    assert brand.DEFAULT_BRAND.colour("LAND_TINT") == (48, 45, 41)
    assert _land_sea_cvd_short(_palettes()) == []
    assert _land_sea_cvd_short(_palettes(land=(47, 45, 40))), "one step darker must fall under the margin"
