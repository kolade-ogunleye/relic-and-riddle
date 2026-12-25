"""Freeze cycle 8, maptokens (PANEL10-PREP "post-merge stream maptokens"; lander rulings on captype round 8 and on the
maps16 merge review S3-2):

- the map roles (brand_system.MAP_ROLES) are rows of the token table: role_sizes answers them, from one ladder that
  graphics reads (place_steps, site_steps, map_floored are the token table's map_steps / map_floored_px);
- every word a registry map or route draws carries a map role and is one of its tokens on its frame (none open but the
  size-specific relief-base and length-measure exceptions).
(The scale bar's keep-out tests left with the bar: lander ruling, 2026-12-08.)

Reverts are in docs/reviews/maptokens-c8-2026-12/README.md (each fails a test below)."""
from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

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
             "_home_plate", "_JoinedPlate", "_plan_thin", "_place_name",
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
    # every size the map's own ladders and floors reach is a token (names under the floor are raised to it)
    for px in range(0, int(floor) + 1):
        assert bs.token_problem("map_label", canvas, graphics.map_floored(px, w, h)) == ""
    for px in (graphics.COUNTRY_PX if canvas == "tall" else graphics.COUNTRY_PX_WIDE, graphics.MAP_NAME_PX,
               graphics.MAP_NAME_PX_WIDE, graphics.WATER_PX, *graphics.COUNTRY_SMALL_PX):
        assert bs.token_problem("map_label", canvas, graphics.map_floored(px, w, h)) == "", px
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
            if judge["measure_only"](r):
                continue
            if r["site"] == "graphics:_place_name" and role == "map_label":
                why = judge["relief_name_issue"](r, *bs.CANVASES[canvas])
            else:
                why = bs.token_problem(role, canvas, r["px"]) if role in bs.MAP_ROLES else f"{role} is not a map role"
            if why:
                off.append((key, r["site"], role, r["px"], r["text"][:30], why))
    assert not off, off[:12]


@pytest.mark.parametrize(("canvas", "expected", "qualifier"), [
    ("wide", 36, "APPROX. LOCATION"), ("tall", 34, "Approximate location, Turkey")])      # tall: the Reel's map (rc92)
def test_registered_region_qualifier_is_drawn_at_its_token(tmp_path, monkeypatch, canvas, expected, qualifier):
    # The tracked line is recorded as individual glyphs. Capture the plate for its full text and check its glyphs.
    plates = []
    real = graphics.plan_text

    def plan(im, xy, text, font, *args, **kwargs):
        plate = real(im, xy, text, font, *args, **kwargs)
        if text == qualifier:
            plates.append((font.size, plate.box))
        return plate

    monkeypatch.setattr(graphics, "plan_text", plan)
    monkeypatch.setattr("src.map_card.plan_text", plan)
    key = f"graphics.render_map[approx]:{canvas}"
    rows = _map_draws({key}, tmp_path)
    assert set(rows) == {key} and plates
    w, h = bs.CANVASES[canvas]
    for px, (left, top, right, bottom) in plates:
        assert px == expected and 0 <= left < right <= w and 0 <= top < bottom <= h
    if canvas == "tall":
        return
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


def test_frame_judge_limits_the_relief_name_exception_and_measures_every_ink_box_draw(tmp_path):
    # 1.5 base pixels per frame pixel at rest, e.g. a 3x relief base with 2x camera zoom.
    def row(site, role, px):
        return dict(site="graphics:" + site, role=role, text="map", px=px, canvas=[100, 50], relief_view_width=2880)

    records = tmp_path / "records.json"
    rows = [row("_place_name", "map_label", px) for px in (54, 53)]
    rows.append(dict(row("_place_name", "map_label", 36), token_role=("map_label", "wide", 1920, None)))
    # ink_box only measures glyph bounds (the scale bar, its one draw judged at its size, was removed): every draw
    # there is a measure, an older record's bar figures (role map_data, off the 24 px ruling) included
    rows.extend(row("ink_box", role, px) for role, px in (("map_label", 30), ("map_data", 24), ("map_data", 25)))
    records.write_text(json.dumps({"surfaces": {"registry|example:wide": rows}}), encoding="utf-8")
    result = runpy.run_path(str(JUDGE))["judge"](ROOT, [records])
    assert result["exempt_measure_only"]["graphics:ink_box"]["n"] == 3
    assert result["off_token_ruled"] == 1
    assert {(r["site"], tuple(r["px"])) for r in result["open"]} == {("graphics:_place_name", (36, 53))}


OBELISK = {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}
ASWAN = "The obelisk would have stood between roughly 137 and 138 feet (41.75 to 42 m) tall."


def test_map_roles_have_checked_palette_rows():
    from src import brand
    assert set(bs.MAP_ROLES) == {"map_label"}   # map_data left with the scale bar (lander ruling, 2026-12-08)
    assert not hasattr(bs.MAP_ROLES, "values") and not hasattr(bs, "MAP_RULE")
    for role, px, ink in (("map_label", 36, brand.BONE),):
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
