"""Freeze cycle 8, maptokens (PANEL10-PREP "post-merge stream maptokens"; lander rulings on captype round 8 and on the
maps16 merge review S3-2):

- the map roles (brand_system.MAP_ROLES) are rows of the token table: role_sizes answers them, from one ladder that
  graphics reads (place_steps, site_steps, map_floored are the token table's map_steps / map_floored_px);
- every word a registry map or route draws carries a map role and is one of its tokens on its frame (none open but the
  listed exceptions, MAP_OFF_TOKEN_EXCEPTIONS, each with its reason);
- R8's drawn-plate keep-out covers the bare scale bar too: a bare bar's box grown by its figures' halo covers no border
  or coast (Aswan 16:9, 41-88 border/coast px under it at int6).

Reverts are in docs/reviews/maptokens-c8-2026-12/README.md (each fails a test below)."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pytest

from omission_ledger import omission_ledger  # noqa: F401  (lane A: a module that renders a lane A surface opens it)
from src import brand_system as bs
from src import graphics

ROOT = Path(__file__).resolve().parent.parent

# Map draws off their role's tokens on the frame, each with its reason (proposed to the lander; listed in the README):
# (site, role) -> reason.
MAP_OFF_TOKEN_EXCEPTIONS: dict[tuple[str, str], str] = {
    ("graphics:_place_name", "map_label"): (
        "a neighbour's name drawn on the relief base, not on the frame: its base px is the map_label token "
        "map_name_px x the base's scale over the close-up's zoom (_render_map: round(map_name_px * scale / zf)), so on "
        "the frame at the close-up's rest it is the token (27 px on 9:16, 36 on 16:9, within the base's rounding); "
        "the camera's zoom moves it through other sizes on the way in, as it moves the whole base"),
    ("graphics:ink_box", "map_data"): (
        "a measure, never drawn: scale_bar's length rule (a bar at least SCALE_LABEL_HOLD of its label's width) "
        "measures the figures at SCALE_LABEL_PX 24, under the map_data token they are drawn at (27 on 9:16, 30 on "
        "16:9). Measuring at the drawn token changes which bar lengths hold (a render change), so it is a follow-up "
        "row, not taken in this round"),
}
# the map surfaces' own sites (graphics functions that draw a map's or a route's words)
MAP_SITES = ("relief_base", "country_", "home_plate_plates", "water_labels", "close_neighbours", "neighbour_plates",
             "_render_map", "render_route", "place_", "marker_label_lines", "label_plates_for", "with_region_line",
             "_scale_bar_plates", "scale_bar", "_home_plate", "_JoinedPlate", "_plan_thin", "_place_name",
             "_MaskPlate", "draw_plate", "ink_box", "<lambda>", "<listcomp>", "_italic_mask")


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


def _map_draws(keys):
    sys.path.insert(0, str(ROOT / "tests"))
    import surface_registry
    from src import font_engine
    got: dict[str, list[dict]] = {}

    def each(key, go):
        if key not in keys:
            return
        with font_engine.draw_records() as rows:
            go()
            got[key] = list(rows)
    surface_registry.render_all(Path(tempfile.mkdtemp(prefix="maptokens_")), each=each)
    return got


def test_no_map_draw_is_off_its_role_token():
    """Every word the registry's maps and routes draw (on their 1080 x 1920 and 1920 x 1080 frames) carries a map
    role and is one of its tokens, but the listed exceptions, and every line's record carries its role and site.
    Revert: a map site tagged 'label' again (its 27/28 px name off the label tier 30), a map size between two tokens,
    or draw_run's run record without its role and site (font_engine._record_run_label)."""
    keys = {"graphics.render_map:tall", "graphics.render_map:wide", "graphics.render_route:tall",
            "graphics.render_route:wide"}
    draws = _map_draws(keys)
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
            if (r["site"], role) in MAP_OFF_TOKEN_EXCEPTIONS:
                continue
            why = bs.token_problem(role, canvas, r["px"]) if role in bs.MAP_ROLES else f"{role} is not a map role"
            if why:
                off.append((key, r["site"], role, r["px"], r["text"][:30], why))
    assert not off, off[:12]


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


def test_bare_bar_keep_out_never_loses_a_bar():
    """With every bare and every plate place on a border, the bar is never omitted: the ruled fallback is the place,
    bare or on its plate, that covers the fewest border px (a tie keeps it bare: a plate hides the line it covers),
    recorded as "fallback-..." with its px. Revert: the plate fallback alone (Odessa 9:16 went from a bare bar over
    19 px to a plate hiding 21 px of border)."""
    w, h = 1080, 1920
    soft = np.zeros((h, w), bool)
    soft[::40, :] = True                                     # a border every 40 px: no bare place's halo is clear
    got = graphics.furniture_scale_bar(_bars(w, h), w, h, [], soft=soft)
    assert got is not None and got.corner.startswith("fallback-")
    k = 1.0
    bx = got.layout.box
    fp = graphics.bare_footprint(bx, graphics.SCALE_LABEL_HALO_PX * k) if not got.bar.plate else (
        bx[0] - graphics.scale_plate_grow(w), bx[1] - graphics.scale_plate_grow(w), bx[2] + graphics.scale_plate_grow(w),
        bx[3] + graphics.scale_plate_grow(w))
    assert got.soft == int(soft[max(0, int(fp[1])):int(np.ceil(fp[3])), max(0, int(fp[0])):int(np.ceil(fp[2]))].sum())
    # a plate never hides more line than the least bare place's halo lies over
    plate_only = graphics.furniture_scale_bar(_bars(w, h), w, h, [], hard=soft, soft=None)
    assert plate_only is not None
    if got.bar.plate:
        assert got.corner.startswith("fallback-plate") or got.corner.startswith("fallback-legend")
    else:
        assert got.corner.startswith("fallback-bare-")


OBELISK = {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}
ASWAN = "The obelisk would have stood between roughly 137 and 138 feet (41.75 to 42 m) tall."


def test_the_wide_line_of_meaning_steps_only_to_label_tokens(tmp_path, monkeypatch):
    """The 16:9 line of meaning's step under its band (captype F1, ruled to maptokens): only the label role's token
    tiers on the wide canvas (34, the fallback tier 30), largest first, never a 1 px walk. With every size splitting the
    landmark line, the sizes tried under the band are exactly the tokens under it. Revert: the 1 px walk
    `range(f_mean.size - 1, g.f(SCALE_MEANING_NAMED_MIN_WIDE) - 1, -1)` (it tries 33, 32, 31)."""
    import sys as _sys

    from src import refusal
    assert bs.role_sizes("label", "wide") == (34.0, 30.0)
    assert graphics.SCALE_MEANING_NAMED_MIN_WIDE == bs.TYPE_FALLBACK["wide"]["label"] == bs.TYPE_FLOOR["wide"]["label"]
    tried: list[int] = []
    real = graphics.get_font

    def spy(name, size, *a, **k):
        if _sys._getframe(1).f_code.co_name == "mean_rows_at":
            tried.append(int(size))
        return real(name, size, *a, **k)
    monkeypatch.setattr(graphics, "get_font", spy)
    monkeypatch.setattr(graphics, "landmark_split", lambda rows_of, roles: 1)
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 0.1)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
    fact = dict(OBELISK)
    out = tmp_path / "graphics" / "graphic_scale.mp4"
    with refusal.collecting(), graphics.poster_only():
        try:
            graphics.render_scale(fact, out, width=1920, height=1080, narration=ASWAN)
        except Exception:  # noqa: BLE001  a refusal after the step (the forced split) is not this test's concern
            pass
    assert tried, "the 16:9 line of meaning was not set"
    band = tried[0]
    under = tried[1:]
    assert under and under == [t for t in (34, 30) if t < band], (band, under)
    assert band > 31, band       # the band sits over a non-token size, so a 1 px walk would try one (the revert bites)
