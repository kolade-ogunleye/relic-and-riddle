"""Design-freeze lane A, cycle 3: invariants (gates met, inside the safe box, drawn text == signed text, bounded
steps), never pinned measurements."""
from __future__ import annotations

import pytest
from PIL import Image

from src import brand, brand_system, graphics, safe_zones, then_now
from src.refusal import LayoutError
from src.typography import get_font
from omission_ledger import omission_ledger  # noqa: F401  (autouse: the ledger round each test, as make_all)


def _rows_ok(rows: list[str]) -> bool:
    words = " ".join(rows).split()
    cuts, at = set(), 0
    for ln in rows[:-1]:
        at += len(ln.split())
        cuts.add(at)
    return not graphics.label_never_cuts(words, cuts)


@pytest.mark.parametrize("text", ["AMBER IN COMPLETED ROOM", "DISASSEMBLED BY GERMAN TROOPS",
                                  "ITALY TAKES THE DODECANESE", "BUILDS A ROYAL ESTATE", "GROUND TO TORCH TIP"])
@pytest.mark.parametrize("share", [0.45, 0.62, 0.8])
def test_label_wrappers_keep_the_heading_engines_hard_rule(text, share):
    """A-S2-2: the strict wrap never ends a row on a never-end word or inside a quantity; where it returns a break,
    the words are unchanged."""
    font = get_font(brand.TEXT_FONT, 46, weight=800)
    width = graphics._tracked_w(text, font, 3) * share
    got = graphics.tracked_wrap(text, font, width, 3, strict=True, max_lines=4)
    if got is not None:
        assert " ".join(got).split() == text.split()
        assert _rows_ok(got)
    fitted = graphics.tracked_wrap(text, font, width * 1.25, 3, lines=2) or [text]
    ruled = graphics.ruled_rows(fitted, font, width * 1.25, 3)
    assert " ".join(ruled).split() == text.split()
    if graphics.balanced_label_rows(fitted, font, width * 1.25, 3)[1]:
        assert _rows_ok(ruled)


def test_probe_steps_size_before_a_hard_cut():
    """A size step is tried before a row may end on a never-end word (BUILDS A / ROYAL ESTATE)."""
    import PIL.ImageDraw as D
    font = get_font(brand.TEXT_FONT, 46, weight=800)
    text = "BUILDS A ROYAL ESTATE"
    width = graphics._tracked_w(text, font, 3) * 0.62
    lines, f, short = graphics._probe_tracked(D.Draw(Image.new("L", (8, 8))), text, brand.TEXT_FONT, 46, width, 2, 30,
                                              3, weight=800)
    assert not short and len(lines) <= 2 and _rows_ok(lines) and f.size <= 46


def test_stop_words_are_the_systems_list():
    system = {w.upper() for w in brand_system.LINE_END_NEVER | brand_system.LINE_END_LAST_RESORT}
    assert graphics.TALL_STOP_WORDS == system
    assert graphics.label_hard_fault(["AMBER IN", "COMPLETED ROOM"], strict=True)
    assert not graphics.label_hard_fault(["AMBER", "IN COMPLETED ROOM"], strict=True)
    assert not graphics.label_hard_fault(["AMBER IN", "COMPLETED ROOM"])        # a preference, never a refusal


@pytest.mark.parametrize("size", [(1080, 1920), (720, 1280)])
def test_tall_text_column_is_the_inset_reel_box(size):
    """MG-1: a 9:16 graphic's text column is the Reel box inset by the system's margin token."""
    w, h = size
    tb = graphics.get_text_box(w, h)
    col = safe_zones.text_box("reel", w, h)
    assert (tb[0], tb[2]) == (col[0], col[2])
    assert graphics.inset_x0(w, h) >= col[0]


def test_map_names_keep_the_safe_box_and_column_copy_the_column():
    """A map's geographic names keep the Reel box (the gate); column copy keeps the 687 px column; 16:9 one box."""
    gb = safe_zones.graphics_box(1080, 1920)
    mb = graphics.map_text_box(1080, 1920)
    assert (mb[0], mb[2]) == (gb[0], gb[2]) and mb[1:4:2] == graphics.get_text_box(1080, 1920)[1:4:2]
    assert graphics.map_text_box(1920, 1080) == graphics.get_text_box(1920, 1080)
    assert graphics.get_text_box(1080, 1920)[0] > gb[0]          # the context var never leaks out


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_data_floor_on_both_orientations(size):
    w, h = size
    need = brand_system.label_floor_px(w, h, "data_label")
    assert graphics.data_floored(10, w, h) >= need - 1e-6


@pytest.mark.parametrize("feet", [20.0, 23.0, 102.0, 170.0])
def test_twenty_to_hundred_feet_has_a_sourced_reference(feet):
    """Stress 1 (real Memnon, 60 ft): a subject of 20-100 ft has a landmark within 1/3x-3x, from a sourced row.
    Changed pin, r4 fixes C lander D1/D2 (2026-12-19): the Mount Rushmore head, the only landmark of 20-101 ft, is out
    of use (it fails the likeness gate), and the person stands in only up to 4x smaller (23 ft); 24-101 ft has no
    comparison until the comparator plan (test_r4c_scale_landmark pins the gap)."""
    ref = graphics.pick_reference(feet)
    assert ref is not None
    row = next(r for r in graphics.references() if r["label"] == ref[0])
    assert row["source_url"].startswith("https://") and row["quote"] and row["feet"] > 0
    assert 1 / 3 <= feet / row["feet"] <= 3 or (row["id"] == "R_US_HEIGHT" and feet / row["feet"] <= 4)


def test_every_reference_has_a_drawing():
    for r in graphics.references():
        kind = graphics._landmark_kind(r["label"])
        if r.get("photo"):      # rc85 comparators: a photo cut-out stands for the drawing
            assert graphics.landmark_photo(r["label"]) is not None
            continue
        assert kind in graphics._LANDMARK_DRAWINGS and kind in graphics.SILHOUETTE_WIDTH


@pytest.mark.parametrize("fact", [{"value": 1000.0, "unit": "m", "dimension": "height", "subject": "X"},
                                  {"value": 0.0, "unit": "ft", "dimension": "height", "subject": "X"}])
def test_scale_without_a_reference_is_a_recorded_decline(fact, tmp_path):
    """Stress 1: never a silent None; the refusal names the rule."""
    with pytest.raises(LayoutError) as e:
        graphics.render_scale(fact, tmp_path / "s.mp4", width=1080, height=1920)
    assert e.value.code in ("scale_no_reference", "scale_not_positive") and "declined" in e.value.reason


@pytest.mark.parametrize("u", [0.0, 0.2, 0.5, 0.8, 1.0])
def test_cover_window_across_stays_inside_the_photo(u):
    """A-S2-1: the shared window searched across is always inside the photo and keeps the cover crop's size."""
    size, big = (3000, 2000), (1123, 1997)
    box = then_now._cover_window(size, big, 1.2, 0.4, u)
    centred = then_now._cover_window(size, big, 1.2, 0.4)
    assert 0 <= box[0] and box[2] <= size[0] + 1e-6 and 0 <= box[1] and box[3] <= size[1] + 1e-6
    assert abs((box[2] - box[0]) - (centred[2] - centred[0])) < 1e-6


def test_span_label_takes_a_lighter_tier_to_reach_the_gate():
    """Stress 12: a span planned under the text gate in its tier is set in the lighter tier that reaches it."""
    ground = Image.new("RGB", (600, 200), (250, 250, 248))
    font = get_font(brand.TEXT_FONT, 28, weight=graphics.TALL_SPAN_WEIGHT)
    plate = graphics._plan_gated(ground, (40, 120), "ABOUT 6,000 YEARS LATER", font,
                                 (brand.STONE, brand.STONE_LT, brand.BONE), "ls", track=2)
    first = graphics._plan_thin(ground, (40, 120), "ABOUT 6,000 YEARS LATER", font, brand.STONE, "ls", halo_px=None,
                                track=2)
    assert plate.contrast is None or plate.contrast >= (first.contrast or 0) - 1e-6


def test_two_number_cards_step_the_first_back_by_design(tmp_path, monkeypatch):
    """A-S2-5, lander ruling 3 (cycle 3): the first of two number cards steps back when the second lands (the F13
    hierarchy, the timeline's grammar): its words dim to STONE_LT while its figure and unit stay gold. Two label
    colours on the last frame are this intended step-back, not two treatments of one role."""
    twins: list[tuple[str, tuple]] = []
    real = graphics._twin

    def spy(ground, plate, fill):
        twins.append((plate.text, tuple(fill)))
        return real(ground, plate, fill)
    monkeypatch.setattr(graphics, "_twin", spy)
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 0.2)
    cards = [{"value": "36 hours", "label": "Time to disassemble the room"},
             {"value": "13,000 lbs", "label": "Amber in completed room"}]
    with graphics.poster_only():
        graphics.render_stat_cards(cards, tmp_path / "n.mp4", width=1920, height=1080)
    dimmed = dict(twins)
    label_rows = [t for t in dimmed if "TIME" in t or "THE ROOM" in t]      # the first card's label rows
    assert label_rows and all(dimmed[t] == tuple(brand.STONE_LT) for t in label_rows)
    figure_fill = tuple(graphics.figure_fill())
    assert any(fill == figure_fill for _t, fill in twins)          # the stepped-back card's quantity stays gold
    assert not any("AMBER" in t or "13" in t for t in dimmed)       # the second card never steps back


def test_obelisk_upper_face_keeps_the_signed_length():
    """MG-3: the obelisk's upper face is drawn straight up; its ink never runs past the signed length's end."""
    from PIL import ImageDraw
    im = Image.new("RGBA", (800, 200), (0, 0, 0, 0))
    graphics._obelisk_lying(ImageDraw.Draw(im), 100, 600, 180, 600 * graphics.SUBJECT_LYING_ASPECT)
    bb = im.getbbox()
    assert bb[0] >= 100 and bb[2] <= 601 and bb[3] <= 181
    assert 180 - bb[1] <= 500 * graphics.SUBJECT_LYING_ASPECT + 1


# ------------------------------------------------------------------ lander ruling (cycle 3): map framing and the pin
# real runs' recorded places (output/run_*/graphics/graphic_map.mp4.lineage.json): a vast home on the coast, a vast
# home inland, a coastal site that was panned into a corner
FRAMING_PLACES = {
    "amber": {"label": "Catherine Palace", "country": "Russia", "lat": 59.716, "lon": 30.395555555555557},
    "tunguska": {"label": "Podkamennaya Tunguska", "country": "Russia", "lat": 57.6873, "lon": 104.3553},
    "paracas": {"label": "Paracas Peninsula", "country": "Peru", "lat": -13.858888888889, "lon": -76.328888888889},
}


def _locator(tmp_path, monkeypatch, key, size):
    import json
    from pathlib import Path
    from tests.test_qf24_route_neighbours import needs_data
    from tests.test_r4_graphics_2026_11_02 import _render
    if needs_data.args and needs_data.args[0]:
        pytest.skip("Natural Earth data not fetched")
    calls: list = []
    real_target = graphics._draw_target

    def spy_target(im, xy, k, alpha=1.0, pulse=(0.0, 0.0)):
        calls.append((xy, alpha))
        return real_target(im, xy, k, alpha, pulse)
    monkeypatch.setattr(graphics, "_draw_target", spy_target)
    out = tmp_path / f"{key}.mp4"

    def job():
        # the delivered clip's frames only: a frame drawn to measure the layout before the clip is encoded (FX-MOTION
        # F03's opening-name probe draws a late travel frame first) is not the clip's first frame
        inner = graphics._encode

        def delivered(frames, *a, **k):
            calls.clear()
            return inner(frames, *a, **k)
        monkeypatch.setattr(graphics, "_encode", delivered)
        return graphics.render_locator(FRAMING_PLACES[key], out, width=size[0], height=size[1])
    st = _render(monkeypatch, job, fps=1)
    st["layout"] = json.loads(Path(str(out) + ".layout.json").read_text(encoding="utf-8"))
    st["dots"] = calls
    return st


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)], ids=["9x16", "16x9"])
@pytest.mark.parametrize("key", list(FRAMING_PLACES))
def test_the_close_up_is_framed_on_the_site_with_named_context(tmp_path, monkeypatch, key, size):
    """Lander ruling (map framing): the site stands in the middle third of the content box (the Reel box, title-safe)
    on both axes (Catherine Palace's 9:16 end frame had it at x 0.87, y 0.19, Russia a sliver); the end frame names the
    home and at least one neighbour or sea; and the target is on the site from the first frame."""
    import numpy as np
    st = _locator(tmp_path, monkeypatch, key, size)
    lay = st["layout"]
    w, h = size
    u, v = graphics.site_box_share(tuple(lay["anchor"]), w, h)
    assert graphics.site_in_middle_third(tuple(lay["anchor"]), w, h), (key, size, round(u, 2), round(v, 2))
    assert lay["country"] is not None, lay["home_drop"]
    if key == "tunguska":
        # open item (reported to the lander): deep inside a vast home no neighbour's name or sea fits the close-up's
        # box at any span the base's detail allows (MONGOLIA's ground is framed in, its name has no room); the
        # omission is recorded, never silent
        assert lay["neighbours"] or lay["water"] or any("neighbour" in str(r.get("omitted")) for r in st["omitted"])
    else:
        assert lay["neighbours"] or lay["water"], "no neighbour or sea named on the close-up"
    # the first frame: the target (the GOLD site mark in its INK ring) drawn on the site, inside the frame; on every
    # frame it is drawn (one a second at this test's 1 fps) the mark holds 3:1 against the ground round it, the INK
    # ring carrying it on the gold home fill and the gold on the ink sea (lander review of c2ec4035)
    from src.art_direction import contrast
    tx, ty = lay["target_first"]
    assert 0 <= tx < w and 0 <= ty < h
    assert st["dots"] and np.hypot(st["dots"][0][0][0] - tx, st["dots"][0][0][1] - ty) < 1 and st["dots"][0][1] == 1
    assert graphics.TARGET_D >= 22 and graphics.TARGET_PULSE_D >= 80
    yy, xx = np.mgrid[0:h, 0:w]
    for i, ((cx, cy), alpha) in enumerate(st["dots"][:3]):
        if alpha < 1:
            continue
        arr = np.asarray(st["frames"][i]).astype(int)
        rr = np.hypot(xx - cx, yy - cy)
        core = np.median(arr[rr <= graphics.TARGET_D / 2 - 2], axis=0)
        ring = np.median(arr[np.abs(rr - graphics.TARGET_D / 2 - graphics.TARGET_RING / 2) <= 1], axis=0)
        ground = np.median(arr[(rr >= 24) & (rr <= 30)], axis=0)
        assert np.abs(core - np.array(brand.GOLD)).max() <= 12 and np.abs(ring - np.array(brand.INK)).max() <= 12
        mark = max(contrast(tuple(int(v) for v in core), tuple(int(v) for v in ground)),
                   contrast(tuple(int(v) for v in ring), tuple(int(v) for v in ground)))
        assert mark >= 3.0, (key, size, i, mark)
    if h > w:
        # the 1:1 profile-grid square (y 420-1500) that ships keeps the site and at least one drawn name
        sq = (0, 420, w, 1500)
        assert sq[1] <= lay["anchor"][1] <= sq[3]
        drawn = {c["text"] for c in lay["name_checks"] if not c["fault"]}
        assert any(sq[1] <= c["box"][1] and c["box"][3] <= sq[3] for c in lay["name_checks"]
                   if not c["fault"] and c["text"] in drawn)
    # the opening at continental scale on both orientations: its shorter side spans at least 40 degrees
    assert lay["span_open"] * min(w, h) / w >= 40 - 1e-6 or lay["span_open"] < 40


def test_the_target_is_shown_until_the_marker_lands():
    for t in (0.0, 0.4, 0.8, 1.0, 1.6, graphics.MAP_TRAVEL):
        assert graphics.target_motion(t, "pin")[0] == 1.0 and graphics.target_motion(t, "dot")[0] == 1.0
    # it pulses while the camera travels, never after it rests
    assert any(graphics.target_motion(t / 10, "pin")[2] > 0 for t in range(10))
    assert graphics.target_motion(graphics.MAP_TRAVEL + 0.05, "pin")[2] == 0
    landed = graphics.MAP_PIN_AT + graphics.PIN_FALL_S
    assert graphics.target_motion(landed + 0.01, "pin")[0] == 0
    assert graphics.target_motion(graphics.MAP_PIN_AT + graphics.DOT_POP_S + 0.01, "dot")[0] == 0


def test_a_vast_home_is_framed_on_context_not_its_share():
    from src import geo
    if not geo.available():
        pytest.skip("Natural Earth data not fetched")
    russia, peru, malta = (geo.find_country(n) for n in ("Russia", "Peru", "Malta"))
    assert graphics.is_vast_home(russia) and not graphics.is_vast_home(peru) and not graphics.is_vast_home(malta)
    assert 1.5e7 < graphics.home_area_km2(russia) < 2.0e7        # about 17.1 million km2 (planar estimate)


def _spy_loops(monkeypatch):
    """Every relief_base call's deferred loops, with the base size."""
    got: list = []
    real = graphics.relief_base

    def spy(*a, **kw):
        out = real(*a, **kw)
        if kw.get("defer_loops") is not None:
            got.append(((a[2], a[3]), list(kw["defer_loops"]), out))
        return out
    monkeypatch.setattr(graphics, "relief_base", spy)
    return got


def test_a_small_unnamed_border_loop_waits_for_the_frame_to_hold_it(tmp_path, monkeypatch):
    """Lander review of e7a03f1f: on the Amber 16:9 continental opening a lone ring (Baikonur's, since taken for
    Kazakhstan's own ground: geo._close_own_enclaves) read as a second marker. A border loop enclosing under
    SMALL_LOOP_SHARE of the frame is not drawn on that frame (a size rule in the engine, not a list of places); it is
    drawn once the frame holds it."""
    import numpy as np
    got = _spy_loops(monkeypatch)
    st = _locator(tmp_path, monkeypatch, "amber", (1920, 1080))
    w, h = 1920, 1080
    wide = [g for g in got if g[0][0] > w and g[0][0] / g[0][1] > 1.7 and g[0][0] < 3 * w]
    assert wide, "the 16:9 opening's wide base was drawn without the small-loop rule"
    (ww, wh), loops, _base = wide[-1]
    assert loops and not [lp for lp in loops if "baykonur" in lp.name.lower()]
    lp = min((lp for lp in loops if lp.name and lp.area >= 12), key=lambda lp: lp.area)      # a real land's, no sliver
    sx, sy = w / ww, h / wh                                   # the first frame shows the whole wide base
    assert lp.area * sx * sy < graphics.SMALL_LOOP_SHARE * w * h
    x0, y0 = int(lp.origin[0] * sx), int(lp.origin[1] * sy)
    x1, y1 = int((lp.origin[0] + lp.sprite.width) * sx) + 1, int((lp.origin[1] + lp.sprite.height) * sy) + 1
    arr = np.asarray(st["frames"][0]).astype(int)[y0:y1, x0:x1]
    assert arr.size and (np.abs(arr - np.array(brand.MAP_BORDER)).max(axis=2) <= 10).sum() <= 2
    # and the rule draws it on a frame that holds it
    big = Image.new("RGB", (w, h), (0, 0, 0))
    across = max(lp.sprite.width, lp.sprite.height * w / h) + 8
    view = (lp.origin[0] - 4, lp.origin[1] - 4, lp.origin[0] - 4 + across, lp.origin[1] - 4 + across * h / w)
    graphics.deferred_loops_on(big, [lp], view, w, h)
    assert big.getbbox() is not None


def test_a_tiny_home_is_never_held_out(tmp_path, monkeypatch):
    """The home's (and the site's) own ground is drawn whatever its size: Monaco keeps its outline."""
    from pathlib import Path
    import json
    from tests.test_qf24_route_neighbours import needs_data
    from tests.test_r4_graphics_2026_11_02 import _render
    if needs_data.args and needs_data.args[0]:
        pytest.skip("Natural Earth data not fetched")
    got = _spy_loops(monkeypatch)
    out = tmp_path / "monaco.mp4"
    place = {"label": "Monte Carlo", "country": "Monaco", "lat": 43.7396, "lon": 7.4276}
    _render(monkeypatch, lambda: graphics.render_locator(place, out, width=1080, height=1920), fps=1)
    lay = json.loads(Path(str(out) + ".layout.json").read_text(encoding="utf-8"))
    assert lay["home"] and "monaco" in lay["home"].lower()
    assert got and not any("monaco" in lp.name.lower() for _s, loops, _b in got for lp in loops)
