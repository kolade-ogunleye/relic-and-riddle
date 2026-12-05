"""Freeze cycle 8, maptokens (PANEL10-PREP "post-merge stream maptokens"; lander rulings on captype round 8 and on the
maps16 merge review S3-2):

- the map roles (brand_system.MAP_ROLES) are rows of the token table: role_sizes answers them, from one ladder that
  graphics reads (place_steps, site_steps, map_floored are the token table's map_steps / map_floored_px);
- every word a registry map or route draws carries a map role and is one of its tokens on its frame (none open but the
  size-specific relief-base and length-measure exceptions);
- R8's drawn-plate keep-out covers the bare scale bar too: a bare bar's box grown by its figures' halo covers no border
  or coast (Aswan 16:9, 41-88 border/coast px under it at int6).

Reverts are in docs/reviews/maptokens-c8-2026-12/README.md (each fails a test below)."""
from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import numpy as np
import pytest

# autouse (lane A: a module that renders a lane A surface opens it); the redundant alias marks the re-export
from omission_ledger import omission_ledger as omission_ledger
from src import brand_system as bs
from src import graphics

ROOT = Path(__file__).resolve().parent.parent

JUDGE = ROOT / "docs" / "reviews" / "maptokens-c8-2026-12" / "offtoken.py"
# the map surfaces' own sites (graphics functions that draw a map's or a route's words)
MAP_SITES = ("relief_base", "country_", "home_plate_plates", "water_labels", "close_neighbours", "neighbour_plates",
             "_render_map", "render_route", "place_", "marker_label_lines", "label_plates_for", "with_region_line",
             "_scale_bar_plates", "scale_bar", "_home_plate", "_JoinedPlate", "_plan_thin", "_place_name",
             "_MaskPlate", "draw_plate", "ink_box", "<lambda>", "<listcomp>", "_italic_mask")


def test_review_counts_match_the_corpus_and_registry_records():
    evidence = json.loads(JUDGE.with_name("measurement-counts.json").read_text(encoding="utf-8"))
    report = JUDGE.with_name("README.md").read_text(encoding="utf-8")
    pixels = evidence["changed_rgb_pixels"]
    assert len(pixels) == 82
    same = sum(previous == 0 for previous, _ in pixels.values())
    assert f"{same} identical and {len(pixels) - same} changed" in report
    untagged = evidence["untagged_int6"].values()
    draws = sum(n for n, _ in untagged)
    lines = sum(n for _, n in untagged)
    assert f"| Untagged | {draws} / {lines} | 0 / 0 |" in report
    recorder = (ROOT / "src" / "font_engine.py").read_text(encoding="utf-8")
    assert f"{draws} untagged draws" in recorder


@pytest.mark.parametrize("canvas", ["tall", "wide"])
def test_map_roles_are_rows_of_the_token_table(canvas):
    """The role/token rule: role_sizes answers each map role, and the map_label ladder is exactly the steps graphics
    sets a place, a site and a floored name at (one source: brand_system.map_steps). Revert: role_sizes without its
    map-role branch (KeyError), or graphics' own 2 px ladders back with another step."""
    w, h = bs.CANVASES[canvas]
    label = bs.role_sizes("map_label", canvas)
    floor = graphics.map_floored(0, w, h)
    assert set(label) == {float(v) for v in [*graphics.place_steps(w, h), *graphics.site_steps(w, h), floor]}
    assert label == tuple(sorted(label, reverse=True)) and min(label) == floor
    assert bs.role_sizes("map_data", canvas) == (float(graphics.data_floored(0, w, h)),)
    # every size the map's own ladders and floors reach is a token (names under the floor are raised to it)
    for px in range(0, int(floor) + 1):
        assert bs.token_problem("map_label", canvas, graphics.map_floored(px, w, h)) == ""
    for px in (graphics.COUNTRY_PX if canvas == "tall" else graphics.COUNTRY_PX_WIDE, graphics.MAP_NAME_PX,
               graphics.MAP_NAME_PX_WIDE, graphics.WATER_PX, *graphics.COUNTRY_SMALL_PX):
        assert bs.token_problem("map_label", canvas, graphics.map_floored(px, w, h)) == "", px
    assert bs.token_problem("map_data", canvas, graphics.scale_label_font(w, h).size) == ""
    # a size between two tokens is off (a free size is never drawn)
    assert bs.token_problem("map_label", canvas, 29 if canvas == "tall" else 37) != ""
    assert bs.token_problem("map_label", canvas, max(label) - 1) != ""
    with pytest.raises(KeyError):
        bs.role_sizes("map_label", "carousel")


def test_map_floor_constants_are_the_token_tables():
    """graphics reads the map floor and the place ladder's last step from brand_system (one source); the platform
    width the map floor is computed at is multi_format's."""
    from src import multi_format
    assert graphics.MAP_DELIVERED_PX == bs.MAP_DELIVERED_PX and graphics.PLACE_MIN_PX == bs.PLACE_MIN_PX
    assert bs.MAP_PLATFORM_WIDTH == multi_format.PLATFORM_WIDTH


def _map_draws(keys, tmp_path):
    import surface_registry
    from src import font_engine
    got: dict[str, list[dict]] = {}

    def each(key, go):
        if key not in keys:
            return
        with font_engine.draw_records() as rows:
            go()
            got[key] = list(rows)
    surface_registry.render_all(tmp_path, each=each)
    return got


def test_no_map_draw_is_off_its_role_token(tmp_path):
    """Every word the registry's maps and routes draw (on their 1080 x 1920 and 1920 x 1080 frames) carries a map
    role and is one of its tokens, but the listed exceptions, and every line's record carries its role and site.
    Revert: a map site tagged 'label' again (its 27/28 px name off the label tier 30), a map size between two tokens,
    or draw_run's run record without its role and site (font_engine._record_run_label)."""
    keys = {"graphics.render_map:tall", "graphics.render_map:wide", "graphics.render_route:tall",
            "graphics.render_route:wide"}
    draws = _map_draws(keys, tmp_path)
    judge = runpy.run_path(str(JUDGE))
    assert set(draws) == keys
    # the judge's frame record: every line drawn carries its role and site, a run drawn through draw_run's glyph path
    # (the scale bar's figures) too (it was role None with no site: the registry's 188 "untagged" lines)
    untagged = [(k, r["text"][:20], r["px"]) for k, rows in draws.items() for r in rows if not r.get("role")
                or not r.get("site")]
    assert not untagged, untagged[:8]
    off = []
    for key, rows in draws.items():
        canvas = key.rsplit(":", 1)[1]
        for r in rows:
            site = (r.get("site") or "?").split(":", 1)[-1]
            if not (r.get("site") or "").startswith("graphics:") or not site.startswith(MAP_SITES):
                continue
            role = r.get("role") or "?"
            if judge["measure_only"](r, bs.CANVASES[canvas]):
                continue
            if r["site"] == "graphics:_place_name" and role == "map_label":
                why = judge["relief_name_issue"](r, *bs.CANVASES[canvas])
            else:
                why = bs.token_problem(role, canvas, r["px"]) if role in bs.MAP_ROLES else f"{role} is not a map role"
            if why:
                off.append((key, r["site"], role, r["px"], r["text"][:30], why))
    assert not off, off[:12]


@pytest.mark.parametrize(("canvas", "expected"), [("wide", 36), ("tall", 30)])
def test_registered_region_qualifier_is_drawn_at_its_token(tmp_path, monkeypatch, canvas, expected):
    # The tracked line is recorded as individual glyphs. Capture the plate for its full text and check its glyphs.
    plates = []
    real = graphics.plan_text

    def plan(im, xy, text, font, *args, **kwargs):
        plate = real(im, xy, text, font, *args, **kwargs)
        if text == "APPROX. LOCATION":
            plates.append((font.size, plate.box))
        return plate

    monkeypatch.setattr(graphics, "plan_text", plan)
    key = f"graphics.render_map[approx]:{canvas}"
    rows = _map_draws({key}, tmp_path)
    assert set(rows) == {key} and plates
    w, h = bs.CANVASES[canvas]
    for px, (left, top, right, bottom) in plates:
        assert px == expected and 0 <= left < right <= w and 0 <= top < bottom <= h
    glyphs = {r["text"] for r in rows[key] if r["site"] == "graphics:<lambda>"
              and r["role"] == "map_label" and r["px"] == expected}
    assert set("APPROX.LOCATION") <= set("".join(glyphs))


def test_frame_judge_counts_draws_and_distinct_lines_after_measures(tmp_path):
    # mk and <listcomp> also draw the visible masthead. Check the same sites both on and off the validation frame.
    def row(site, text, **extra):
        return dict(role="label", px=31, text=text, canvas=[160, 80], site=site, **extra)

    prefix = "one long line whose endings disagree after position 48 "
    rows = [row("masthead:mk", prefix + "A"), row("masthead:mk", prefix + "A"),
            row("masthead:<listcomp>", prefix + "A"), row("masthead:<listcomp>", prefix + "B"),
            row("masthead:mk", "validation", masthead_validation=True),
            row("masthead:<listcomp>", "validation", masthead_validation=True),
            row("masthead:_light_full_lift", "validation"), row("graphics:ink_box", "measure"),
            row("design_cards:_ink", "measure")]
    records = tmp_path / "records.json"
    records.write_text(json.dumps({"surfaces": {"registry|example:wide": rows}}), encoding="utf-8")
    result = runpy.run_path(str(JUDGE))["judge"](ROOT, [records])
    assert (result["draws"], result["unique_lines"]) == (9, 4)
    assert (result["off_token_open"], result["off_token_open_lines"]) == (4, 2)
    assert (result["measure_only_draws"], result["measure_only_lines"]) == (5, 2)


def test_frame_judge_limits_both_map_exceptions_to_the_ruled_size(tmp_path):
    # 1.5 base pixels per frame pixel at rest, e.g. a 3x relief base with 2x camera zoom.
    def row(site, role, px):
        return dict(site="graphics:" + site, role=role, text="map", px=px, canvas=[100, 50], relief_view_width=2880)

    records = tmp_path / "records.json"
    rows = [row("_place_name", "map_label", px) for px in (54, 53)]
    rows.extend(row("ink_box", "map_data", px) for px in (24, 25, 30))
    rows.append(dict(row("_place_name", "map_label", 36), token_role=("map_label", "wide", 1920, None)))
    records.write_text(json.dumps({"surfaces": {"registry|example:wide": rows}}), encoding="utf-8")
    result = runpy.run_path(str(JUDGE))["judge"](ROOT, [records])
    assert result["exempt_measure_only"]["graphics:ink_box"]["n"] == 2
    assert result["off_token_ruled"] == 1
    assert {(r["site"], tuple(r["px"])) for r in result["open"]} == {
        ("graphics:_place_name", (36, 53)), ("graphics:ink_box", (25,))}


def _bars(w, h):
    return graphics.scale_bar_family(lambda m: graphics.scale_bar(45.0, 60.0, "", m,
                                                                  bar_range=graphics.scale_range(w, h)))


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)])
def test_bare_bar_keeps_its_halo_off_borders_and_coasts(size):
    """R8's drawn-plate keep-out for the bare bar: a border run SCALE_MARK_PAD + 4 px under the home place's line (clear
    of the line's padded casing, inside the figures' halo reach) moves the bar; the bare bar's box grown by its
    halo covers 0 border px, and it stays bare where a bare place is clear. Revert: furniture_scale_bar's bare loop
    without the `bare_footprint` check (the bar stays on the border, its footprint over 50+ border px)."""
    w, h = size
    k = 1.0 if h > w else min(w / 1920, h / 1080)
    free = graphics.furniture_scale_bar(_bars(w, h), w, h, [])
    assert free is not None and not free.bar.plate
    b = free.layout.box
    soft = np.zeros((h, w), bool)
    y = int(b[3] + graphics.SCALE_MARK_PAD * k + 4)
    soft[y, int(b[0]):int(b[2])] = True                      # a border just under the bar's box, in its halo's reach
    got = graphics.furniture_scale_bar(_bars(w, h), w, h, [], soft=soft)
    assert got is not None and not got.bar.plate, "a bare place clear of the border exists"
    fx0, fy0, fx1, fy1 = graphics.bare_footprint(got.layout.box, graphics.SCALE_LABEL_HALO_PX * k)
    under = soft[max(0, int(fy0)):int(np.ceil(fy1)), max(0, int(fx0)):int(np.ceil(fx1))].sum()
    assert under == 0, (got.corner, got.layout.box, under)
    assert got.layout.box != free.layout.box


def _two_bar_places(w, h, monkeypatch):
    """A one-bar-wide column and no inward steps leave just its top and bottom positions."""
    monkeypatch.setattr(graphics, "SCALE_CORNER_STEPS", 0)
    bar = graphics.ScaleBar(graphics.ScaleUnit(200, "KM", 300), graphics.ScaleUnit(100, "MI", 241.4), 300, 111)
    rel = graphics.scale_bar_box(bar, 0, 0, graphics.scale_label_font(w, h))
    box = (200, 100, 200 + rel[2] - rel[0], 800)
    return bar, box, rel


@pytest.mark.parametrize("upper_pixels,corner,covered", [
    (1, "fallback-plate-ul", 1), (2, "fallback-bare-ll", 2), (3, "fallback-bare-ll", 2),
])
def test_least_cover_compares_bare_halo_and_plate(upper_pixels, corner, covered, monkeypatch):
    """Both fallbacks exist. The lower bare halo covers two pixels, its plate three.
    The upper mark crosses the bar itself, leaving only a plate there. A tie stays bare."""
    w, h = 1920, 1080
    bar, box, rel = _two_bar_places(w, h, monkeypatch)
    marks = np.zeros((h, w), bool)
    bottom_top = int(box[3] - graphics.SCALE_MARK_PAD - (rel[3] - rel[1]))
    marks[bottom_top, box[0] - 17:box[0] - 15] = True   # inside the 21 px halo, clear of ticks and figures
    marks[bottom_top, box[0] - 26] = True               # inside only the wider plate
    marks[round(box[1] - rel[1]), 250:250 + upper_pixels] = True
    got = graphics.furniture_scale_bar([bar], w, h, [], soft=marks, box=box)
    assert got is not None
    assert (got.corner, got.soft, got.bar.plate) == (corner, covered, corner == "fallback-plate-ul")


@pytest.mark.parametrize("mark,corner", [
    ("none", "ul"), ("near figure", "plate-ul"), ("on bar", "keepoff-ll"),
])
def test_bar_prefers_clear_off_home_then_clear_home_before_least_cover(mark, corner, monkeypatch):
    """The clear lower bar is on home. Both an upper bare bar and an upper plate outrank it
    when clear of the border. If the upper plate covers even one pixel, the lower bare bar wins."""
    w, h = 1080, 1920
    bar, box, rel = _two_bar_places(w, h, monkeypatch)
    home = np.zeros((h, w), bool)
    home[600:, :] = True
    marks = np.zeros_like(home)
    if mark == "near figure":
        # Just outside the plate but inside the upper figure's halo + mark pad.
        marks[box[1] + 5, int(box[2]) + 23] = True
    elif mark == "on bar":
        marks[round(box[1] - rel[1]), 250] = True
    got = graphics.furniture_scale_bar([bar], w, h, [], soft=marks, home=home, box=box)
    assert got is not None
    assert (got.corner, got.bar.plate) == (corner, corner == "plate-ul")


@pytest.mark.parametrize("upper_clear,island,corner,covered", [
    (True, False, "plate-ul", 0),
    (False, False, "keepoff-plate-ll", 0),
    (False, True, "fallback-plate-ul", 1),
])
def test_home_plate_precedes_border_cover_and_preserves_islands(upper_clear, island, corner, covered, monkeypatch):
    w, h = 1080, 1920
    bar, box, rel = _two_bar_places(w, h, monkeypatch)
    home = np.zeros((h, w), bool)
    home[600:, :] = True
    land = np.ones_like(home)
    if island:
        land[600:, :] = False
        land[730:770, 250:300] = True    # above the whole-feature floor, even within the home mask
    marks = np.zeros_like(home)
    bottom_top = round(box[3] - graphics.SCALE_MARK_PAD - (rel[3] - rel[1]))
    marks[bottom_top + 5, int(box[2]) + 23] = True  # bare fails its mark pad, held plate covers no border
    if upper_clear:
        marks[box[1] + 5, int(box[2]) + 23] = True
    else:
        marks[round(box[1] - rel[1]), 250] = True   # the only off-home plate covers a border pixel
    got = graphics.furniture_scale_bar([bar], w, h, [], soft=marks, box=box,
                                       whole=graphics.legend_keep_off(None, land), home=home)
    assert got is not None and got.bar.plate
    assert got.corner == corner
    plate = graphics.scale_bar_plate(got.bar, got.layout.box, (w, h))
    x0, y0, x1, y1 = plate.box
    assert int(marks[int(y0):int(np.ceil(y1)), int(x0):int(np.ceil(x1))].sum()) == covered


def test_route_passes_the_destination_fill_to_its_bar(tmp_path, monkeypatch):
    import surface_registry

    class ReachedBar(Exception):
        pass

    def inspect(bars, width, height, labels, *, hard, home=None):
        assert home is not None and home.shape == hard.shape == (height, width)
        assert home.any() and not home.all()
        raise ReachedBar

    monkeypatch.setattr(graphics, "furniture_scale_bar", inspect)
    with pytest.raises(ReachedBar):
        surface_registry.render_all(tmp_path,
                                    each=lambda key, go: go() if key == "graphics.render_route:tall" else None)


OBELISK = {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}
ASWAN = "The obelisk would have stood between roughly 137 and 138 feet (41.75 to 42 m) tall."


def test_map_roles_have_checked_palette_rows():
    from src import brand
    assert set(bs.MAP_ROLES) == {"map_label", "map_data"}
    assert not hasattr(bs.MAP_ROLES, "values") and not hasattr(bs, "MAP_RULE")
    for role, px, ink in (("map_label", 36, brand.BONE), ("map_data", 30, brand.SCALE_LINE)):
        assert bs.token_problem(role, "wide", px, colour=ink) == ""
        assert "colour" in bs.token_problem(role, "wide", px, colour=(1, 2, 3))
    # MT3 (S2-A): the map's own reviewed inks are on the map_label row
    for ink in (brand.MAP_NAME, brand.STONE_LT, brand.GOLD_LIGHT):
        assert bs.token_problem("map_label", "wide", 36, colour=ink) == "", ink
    assert "colour" in bs.token_problem("map_label", "wide", 36, colour=(1, 2, 3))


def test_the_home_name_ink_is_accepted_only_as_country_spot_builds_it():
    """MT3: INK at a COUNTRY_INK step over the home fill (in its relief envelope) is the home name's reviewed ink;
    a colour that is no such mix stays off-colour. The judge's steps mirror graphics.country_spot's."""
    import numpy as np
    from src import brand, graphics
    assert bs.HOME_NAME_INK_STEPS == (graphics.COUNTRY_INK, 0.65, 0.75, 0.85, 0.95)
    lo, hi = brand.MAP_RELIEF_ENVELOPE["HOME_TINT"]
    for k in (lo, 0.93, hi):
        ground = np.array(brand.HOME_TINT[:3], float) * k
        for a in bs.HOME_NAME_INK_STEPS:
            fill = tuple(round(g * (1 - a) + i * a) for g, i in zip(ground, brand.INK[:3], strict=True))
            assert bs.token_problem("map_label", "wide", 36, colour=fill) == "", (k, a, fill)
    assert bs.home_name_ink((0x26, 0x24, 0x1e))
    assert not bs.home_name_ink((200, 30, 30)) and not bs.home_name_ink((1, 2, 3))
    assert "colour" in bs.token_problem("map_data", "wide", 30, colour=(0x26, 0x24, 0x1e))   # map_label only


def test_the_wide_line_of_meaning_steps_only_to_label_tokens(tmp_path, monkeypatch):
    """An Aswan composition forced to the last step draws that line with its declared font."""
    from src import font_engine, refusal
    declared = "label.line_of_meaning"
    assert bs.role_sizes("label", "wide") == (34.0,)
    assert bs.token_problem("label", "wide", 30)
    assert bs.token_problem("label", "wide", 30, declared=declared) == ""
    assert bs.token_problem("label", "wide", 31, declared=declared)
    tried = []
    real = graphics.get_font

    def spy(name, size, *args, **kwargs):
        if sys._getframe(1).f_code.co_name == "mean_rows_at":
            tried.append((int(size), kwargs["role"]))
        return real(name, size, *args, **kwargs)

    monkeypatch.setattr(graphics, "get_font", spy)
    monkeypatch.setattr(graphics, "landmark_split", lambda rows, roles: tried[-1][0] > 30)
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 0.1)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
    out = tmp_path / "graphics" / "graphic_scale.mp4"
    with refusal.collecting(), graphics.poster_only(), font_engine.draw_records() as records:
        graphics.render_scale(dict(OBELISK), out, width=1920, height=1080, narration=ASWAN)
    assert tried == [(36, "label"), (34, "label"), (30, declared)]
    assert any(r["role"] == declared and r["px"] == 30 and "Statue of Liberty" in r["text"] for r in records)
