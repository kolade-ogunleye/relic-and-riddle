"""FX-BOARD (pre-panel-10, 2026-12-04): the board shows what production ships, never more nor less.

- F02: row 12 holds the in-video graphics (map, route, timeline, number card, scale) cut to a REAL shipped beat as the
  composer cuts it (board_beats.py): the beats are read from the runs' records, the shortest of each kind is the case,
  the cut is compose_video's rule and is checked against compose_video's source at this tree (a changed rule refuses
  the case instead of drawing a stale one); the expected cases follow the names the board writes.
- S6: the forced-badge caption case is drawn on a ground production draws the badge on when it would yield over the
  whole clip (a graphic ground), and records which ground and why (board.json badge_cases).
"""
from __future__ import annotations

import importlib
import inspect
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOARD = ROOT / "docs" / "reviews" / "freeze-system-2026-11-15"
FIXTURES = ROOT / "docs" / "reviews" / "freeze-panel-2026-11-04" / "fixtures"


@pytest.fixture(scope="module")
def mods():
    for p in (str(BOARD), str(FIXTURES)):
        if p not in sys.path:
            sys.path.insert(0, p)
    return {n: importlib.import_module(n) for n in ("board_beats", "exp_cases", "board_extras")}


def _run(root: Path, name: str, scenes: list[str], word_ends: list[float], coverage: list[float] | None = None,
         lineage: tuple[str, ...] = (), size=(1080, 1920)) -> Path:
    """A synthetic run folder: its master's composition record (scene order), words.json and, optionally, its beat
    record; one word per beat boundary so segment_beats cuts a beat at each '.'."""
    run = root / "output" / name
    (run / "graphics").mkdir(parents=True)
    comp = {"scenes": {f"C:\\x\\{name}\\{s}": "0" for s in scenes}, "width": size[0], "height": size[1]}
    (run / "t_master.composition.json").write_text(json.dumps(comp), encoding="utf-8")
    words, t = [], 0.0
    for end in word_ends:
        words.append({"word": "beat.", "start": t, "dur": end - t})
        t = end
    (run / "words.json").write_text(json.dumps(words), encoding="utf-8")
    if coverage is not None:
        beats = [{"beat": i + 1, "seconds": s, "line": f"line {i + 1}", "picture": sc}
                 for i, (s, sc) in enumerate(zip(coverage, scenes, strict=True))]
        (run / "beat_coverage.json").write_text(json.dumps({"beats": beats}), encoding="utf-8")
    for g in lineage:
        (run / "graphics" / f"graphic_{g}.mp4.lineage.json").write_text("{}", encoding="utf-8")
    return run


# ------------------------------------------------------------------------------------------------ F02: the cut
def test_the_cut_is_compose_videos_rule_at_this_tree(mods):
    bb = mods["board_beats"]
    assert bb.composer_rule() is None   # if this fails, compose_video changed how a graphic fits its beat: update
    #                                     board_beats.composer_cut / COMPOSER_MARKS to the new rule (FX-MOTION)
    from src.video_composer import VIDEO_FPS
    assert bb.FPS == VIDEO_FPS
    # compose_video's boundaries: round(sum * fps) / fps, the last scene to ceil(vo_dur * fps) / fps
    durs = bb.composer_clip_durs([4.279, 3.533, 4.834], 12.9)
    assert [round(d * 30) for d in durs] == [128, 106, 153]
    assert abs(sum(durs) - 387 / 30) < 1e-9


def test_a_changed_composer_rule_refuses_the_case(mods, monkeypatch):
    bb = mods["board_beats"]
    real = inspect.getsource

    def edited(obj):
        return real(obj).replace("tpad=stop_mode=clone:stop=-1", "tpad=stop_mode=add")
    monkeypatch.setattr(bb.inspect, "getsource", edited)
    why = bb.composer_rule()
    assert why and "tpad=stop_mode=clone:stop=-1" in why and "composer_cut" in why


def test_the_cut_shows_the_beats_frames_and_holds_a_short_drawing(mods):
    bb = mods["board_beats"]
    frames = list(range(180))   # a 6 s choreography
    assert bb.composer_cut(frames, 3.333333) == list(range(100))
    assert bb.composer_cut(list(range(50)), 2.0)[-11:] == [49] * 11   # tpad clone: the last frame held


def test_the_drawing_is_complete_only_when_it_holds_its_last_frame_even_a_small_late_label(mods):
    bb = mods["board_beats"]
    from PIL import Image, ImageDraw
    frames = []
    for i in range(10):
        im = Image.new("RGB", (1000, 1000), (20, 20, 20))
        if i >= 6:   # a small late label (a scale bar's figure): too small to move a frame's mean step
            ImageDraw.Draw(im).rectangle((10, 10, 16, 14), fill=(240, 240, 240))
        frames.append(im)
    left = bb.unfinished_px(frames)
    assert left[5] > 0 and left[6] == 0 and max(bb._mad(frames)) < 0.05   # under the mean step it once used
    assert bb.at_rest(left) == 6
    assert bb.at_rest([5, 3, 1]) is None   # a drawing that moves to its last frame never holds it


# ------------------------------------------------------------------------------------------------ F02: the beats
def test_beats_come_from_the_runs_record_else_the_planners_cut(mods, tmp_path):
    bb = mods["board_beats"]
    a = _run(tmp_path, "run_a_1792000001", ["s1.mp4", "graphic_map.mp4", "s3.mp4"], [4.0, 7.5, 12.0],
             coverage=[4.1, 3.4, 4.5])
    rb = bb.run_beats(a)
    assert rb["seconds"] == [4.1, 3.4, 4.5] and rb["source"].startswith("beat_coverage.json")
    (a / "beat_coverage.json").unlink()
    _cache_clear(bb)
    rb = bb.run_beats(a)
    assert [round(s, 3) for s in rb["seconds"]] == [4.0, 3.5, 4.5] and "segment_beats" in rb["source"]
    b = _run(tmp_path, "run_b_1792000002", ["s1.mp4", "graphic_map.mp4"], [4.0, 7.5, 12.0])   # 3 beats, 2 scenes
    assert bb.run_beats(b) is None
    c = _run(tmp_path, "run_c_1792000003", ["s1.mp4", "graphic_map.mp4", "s3.mp4"], [4.0, 7.5, 12.0],
             size=(1920, 1080))
    assert bb.run_beats(c) is None   # a 16:9 master: no shipped 9:16 beat


def _cache_clear(bb):
    bb._cache.clear()


def test_each_kind_takes_its_shortest_shipped_beat_never_the_first_or_last_scene(mods, tmp_path):
    bb = mods["board_beats"]
    _cache_clear(bb)
    _run(tmp_path, "run_a_1792000001", ["s1.mp4", "graphic_map.mp4", "graphic_numbers.mp4", "s4.mp4"],
         [4.0, 8.0, 11.0, 15.0], lineage=("map", "numbers"))
    _run(tmp_path, "run_b_1792000002", ["graphic_map.mp4", "s2.mp4", "graphic_map.mp4"], [2.6, 7.0, 9.6],
         lineage=("map",))                                     # first and last scene: never a case
    _run(tmp_path, "run_c_1792000003", ["s1.mp4", "graphic_map.mp4", "s3.mp4"], [4.0, 7.0, 12.0])   # no lineage
    _run(tmp_path, "run_d_1792000004", ["s1.mp4", "graphic_map.mp4", "s3.mp4"], [4.0, 7.2, 12.0], lineage=("map",))
    cases = bb.beat_cases(tmp_path)
    maps = cases["map"]["candidates"]
    assert [(m["run"], round(m["clip_dur"], 3)) for m in maps] == [("run_d_1792000004", 3.2),
                                                                    ("run_a_1792000001", 4.0)]
    assert maps[0]["stem"] == "map__d_1792000004__916" and maps[0]["shipped"] == 2
    assert cases["number"]["candidates"][0]["stem"] == "number__a_1792000001__916"
    assert "route" not in cases and "timeline" not in cases and "scale" not in cases   # no route run, no shipped beat
    _cache_clear(bb)


def test_the_route_is_a_labelled_stand_in_at_the_shortest_shipped_beat(mods, tmp_path):
    bb = mods["board_beats"]
    _cache_clear(bb)
    _run(tmp_path, "run_a_1792000001", ["s1.mp4", "graphic_numbers.mp4", "s3.mp4"], [4.0, 6.9, 11.0],
         lineage=("numbers",))
    r = _run(tmp_path, "run_r_1792000009", ["s1.mp4"], [3.0])
    (r / "verified_script.json").write_text(json.dumps({"route": [{"place": "x"}]}), encoding="utf-8")
    route = bb.beat_cases(tmp_path)["route"]
    (c,) = route["candidates"]
    assert c["run"] == "run_r_1792000009" and c["stem"] == "route__r_1792000009_new_stops__916"
    assert round(c["clip_dur"], 3) == 2.9 and c["shipped"] == 0 and "no dev run shipped a route" in c["stand_in"]
    _cache_clear(bb)


# ------------------------------------------------------------------------------------------------ F02: names
def test_the_expected_cases_follow_the_beat_names_the_board_writes(mods, tmp_path):
    bb, ec = mods["board_beats"], mods["exp_cases"]
    assert tuple(bb.BEAT_KINDS) == ec.BEAT_KINDS
    fx_dir = tmp_path / "docs" / "reviews" / "freeze-panel-2026-11-04" / "fixtures"
    fx_dir.mkdir(parents=True)
    (fx_dir / "fixtures.json").write_text(json.dumps({"designs": {}}), encoding="utf-8")
    rows, dropped = ec.build([], "default", tmp_path)
    import fnmatch

    def expects(surface, case, fmt):
        return any(fnmatch.fnmatch(surface, r["surface"]) and fnmatch.fnmatch(case, r["case"])
                   and fnmatch.fnmatch(fmt, r["format"]) for r in rows)
    # freeze_common.classify of the names board.beat_motion writes
    assert expects("clips", "beat_map__unfinished_obelisk_aswan_1793056896", "916")
    assert expects("row12_motion_number", "richat_structure_sahara_eye_1796358116", "916")
    assert expects("row12_motion_scale", "wieliczka_salt_mine_1792974672__916_curves", "default")
    assert expects("row12_motion_route", "amber_room_heist_1792801257_new_stops__916_rest", "default")
    # a kind the board refused whole leaves the gate's expectations, named; a refused try of a shorter beat does not
    ref = tmp_path / "refusals.json"
    ref.write_text(json.dumps([{"surface": "beat_map (row 12)", "what": "refused (board beat case)"},
                               {"surface": "beat_number__x_1__916 (row 12)", "what": "refused (LayoutError)"}]),
                   encoding="utf-8")
    rows, dropped = ec.build([], "default", tmp_path, refusals=ref)
    assert not any(r["surface"] == "row12_motion_map" for r in rows) and "clips/beat_map__*__916" in dropped
    assert any(r["surface"] == "row12_motion_number" for r in rows)


def test_board_writes_the_beat_sheets_and_records_each_beat(mods):
    src = (BOARD / "board.py").read_text(encoding="utf-8")
    assert "made += beat_motion(out, clips, work, dev, clip_rec, manifest)" in src
    assert 'sname = f"row12_motion_{stem}"' in src and '["beat"] = {' in src


# ------------------------------------------------------------------------------------------------ S6
def test_a_badge_that_would_yield_whole_moves_to_the_runs_real_picture_scene(mods, tmp_path, monkeypatch):
    bx, bb = mods["board_extras"], mods["board_beats"]
    from PIL import Image

    from src import video_composer as vc
    photo = tmp_path / "scene1.png"
    Image.new("RGB", (400, 300), (120, 60, 30)).save(photo)
    case = {"run": str(tmp_path / "run_x_1792000001"), "topic": "x",
            "timeline": [{"photo": str(photo)}, {"photo": None}, {"photo": str(photo)}]}
    rb = {"scenes": ["scene_01.mp4", "graphic_numbers.mp4", "scene_03.mp4"], "clip_durs": [4.6, 3.8, 4.0],
          "source": "test"}
    monkeypatch.setattr(bb, "run_beats", lambda run: rb)
    ground = Image.new("RGB", (1080, 1920), (0, 0, 0))
    gclips = [(0.0, 7.0, tmp_path / "graphic_numbers_x_board.mp4")]
    # the badge yields over the whole clip on the graphic ground
    monkeypatch.setattr(vc, "badge_plan", lambda iv, gc, w, h: [{"start": 0, "end": 6, "corner": None,
                                                                 "graphic": "g", "why": []}])
    g, gc, note, rec = bx.badge_ground(case, 2.09, (1080, 1920), [(0.0, 6.0)], ground, gclips, "graphic_numbers")
    assert gc is None and g.size == (1080, 1920) and g.getpixel((540, 960)) == (120, 60, 30)
    assert rec["scene"] == 1 and "yields for the whole clip" in rec["why"] and "scene 1" in note
    # at a time the real scene is itself a graphic: the yield stays, recorded
    g, gc, note, rec = bx.badge_ground(case, 5.0, (1080, 1920), [(0.0, 6.0)], ground, gclips, "graphic_numbers")
    assert g is ground and gc == gclips and "is a graphic" in rec["why"]
    # where the badge stands somewhere on the graphic, the case keeps its ground
    monkeypatch.setattr(vc, "badge_plan", lambda iv, gc, w, h: [{"start": 0, "end": 6, "corner": "top_left",
                                                                 "graphic": "g", "why": []}])
    g, gc, note, rec = bx.badge_ground(case, 2.09, (1080, 1920), [(0.0, 6.0)], ground, gclips, "graphic_numbers")
    assert g is ground and gc == gclips and "why" not in rec
