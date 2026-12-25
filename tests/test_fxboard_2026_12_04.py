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


def test_a_changed_composer_or_planner_rule_is_a_board_error(mods, monkeypatch):
    bb = mods["board_beats"]
    real = inspect.getsource

    def edited(obj):
        return real(obj).replace("[{i}:v]tpad=stop_mode=clone:stop=-1", "[{i}:v]tpad=stop_mode=add")
    monkeypatch.setattr(bb.inspect, "getsource", edited)
    why = bb.composer_rule()
    assert why and "[{i}:v]tpad=stop_mode=clone:stop=-1" in why and "composer_cut" in why
    with pytest.raises(bb.ComposerRuleChanged):   # an error, never a refusal row that drops the expected cases
        bb.check_rule()
    monkeypatch.setattr(bb.inspect, "getsource", real)
    assert bb.composer_rule() is None
    monkeypatch.setattr(bb, "PLANNER_MARKS", tuple(reversed(bb.PLANNER_MARKS)))   # main.py's order is checked too
    assert "main.py" in (bb.composer_rule() or "")


def test_a_faster_build_is_drawn_at_its_speed_and_cut_frame_for_frame(mods, monkeypatch, tmp_path):
    """FX-MOTION round 3: the composer shows a graphic as drawn (no setpts retime), so the cut is frame for frame;
    a beat that needs a faster build is drawn again under production's graphics.built_at at the fitted speed."""
    bb = mods["board_beats"]
    import board_evidence as be

    from src import graphics
    assert bb.composer_indices(180, 3.0) == list(range(90))
    seen = []

    def fake_graphic(run, kind, size, work):
        seen.append(graphics._CLIP_CLOCK.get())
        return ["frame"]
    monkeypatch.setattr(be, "current_graphic", fake_graphic)
    monkeypatch.setattr(be, "guarded", lambda surface, fn, *a: fn(*a))
    case = {"run": "run_x_1", "stem": "map__x__916"}
    bb._draw_one(case, "map", tmp_path, tmp_path, (1.63, 3.2))
    bb._draw_one(case, "map", tmp_path, tmp_path)
    assert seen == [(1.63, 3.2), (1.0, 0.0)] and graphics._CLIP_CLOCK.get() == (1.0, 0.0)


def test_a_graphic_its_beat_carries_is_drawn_for_that_beat_with_only_what_it_says(mods, monkeypatch, tmp_path):
    """rc92: production draws each graphic for its beat (graphics.draw_for_beats, beat_cues.plan); so does the board."""
    bb = mods["board_beats"]
    from src import beat_cues, graphics
    line = "The city stood here for ages. It lasted for 73 days before the whole city fell to the army. All ran then"
    words = [{"word": w, "start": round(k * 0.4, 2), "dur": 0.3} for k, w in enumerate(line.split())]
    cards = [{"value": "9", "label": "Gates"}, {"value": "73 days", "label": "Siege"}]
    lineage = json.dumps({"settings": {"inputs": {"builder": "numbers", "payload": {"stat_cards": cards}}}})
    run = _run(tmp_path, "run_n_1792000001", ["s1.jpg", "graphic_numbers.mp4", "s3.jpg"], [2.4, 7.2, 8.4],
               coverage=[2.4, 4.8, 1.2])
    (run / "words.json").write_text(json.dumps(words), encoding="utf-8")
    clip = run / "graphics" / "graphic_numbers.mp4"
    Path(f"{clip}.lineage.json").write_text(lineage, encoding="utf-8")
    cues = bb.replan(run, 1, clip)["cues"]
    word_at = next(w["start"] for w in words if w["word"] == "73") - 2.4
    assert cues.items == (1,) and cues.starts == (pytest.approx(word_at - beat_cues.NUMBER_IN_S, abs=0.02),)
    seen = []
    monkeypatch.setattr(graphics, "render_stat_cards", lambda shown, *a, **k: seen.append((shown, beat_cues.current())))
    bb._draw_one({"run": run.name, "stem": "n"}, "number", tmp_path / "w", tmp_path, plan=cues)
    assert seen == [([cards[1]], cues)]


def test_a_short_graphic_keeps_the_cut_after_it_in_the_planners_replay(mods, tmp_path):
    """rc85: fit_graphic_beats never moves the cut after a graphic (it used to move it later, into the next beat);
    here the line before ends at the graphic's cut, so nothing moves and the shortfall is recorded "kept"."""
    bb = mods["board_beats"]
    from src import graphic_timing
    # scene 2 a graphic whose record cannot be read in its 2.6 s beat even at SPEED_MAX; the next word at 7.2 s
    words = [{"word": w, "start": s, "dur": 0.3} for w, s in
             (("a.", 0.0), ("b", 3.7), ("c.", 4.0), ("d", 7.2), ("e.", 7.6), ("f.", 12.0))]
    run = tmp_path / "output" / "run_s_1792000001"
    run.mkdir(parents=True)
    scenes = [str(tmp_path / "s1.jpg"), str(tmp_path / "graphic_map.mp4"), str(tmp_path / "s3.jpg")]
    (run / "t_master.composition.json").write_text(json.dumps({"scenes": {s: "0" for s in scenes}, "width": 1080,
                                                               "height": 1920}), encoding="utf-8")
    (run / "words.json").write_text(json.dumps(words), encoding="utf-8")
    beats = [{"beat": 1, "seconds": 4.0, "line": "a"}, {"beat": 2, "seconds": 2.6, "line": "b"},
             {"beat": 3, "seconds": 5.7, "line": "c"}]
    (run / "beat_coverage.json").write_text(json.dumps({"beats": beats}), encoding="utf-8")
    clip = tmp_path / "plan" / "graphic_map.mp4"
    clip.parent.mkdir()
    graphic_timing.write(clip, "map", [graphic_timing.item("site", "A LONG SITE NAME HERE", 1.0, 2.0),
                                       graphic_timing.item("home", "A HOME COUNTRY NAME", 1.5, 2.2)])
    assert graphic_timing.short_by(clip, 2.6 - 1 / 30) > 0
    plan = bb.replan(run, 1, clip)
    assert plan["planned_s"] == 2.6 and plan["beat_s"] == 2.6 and plan["moves"][0]["cut"] == "kept"
    assert abs(plan["clip_dur"] - plan["beat_s"]) <= 1 / 30 + 1e-9


def test_unregistered_then_and_now_pairs_are_stand_ins(mods, monkeypatch):
    import board_evidence as be
    monkeypatch.setattr(be, "thennow_registered", lambda topic: False)
    cls, why = be.pairing("thennow__roman_self_healing_concrete__916")
    assert cls == be.STAND_IN and "unregistered pair" in why and "registered pairs only" in why
    monkeypatch.setattr(be, "thennow_registered", lambda topic: True)
    assert be.pairing("thennow__roman_self_healing_concrete__916")[0] == be.REAL


def test_caption_whole_runs_and_render_surfaces_badges_carry_their_records():
    bx_src = (BOARD / "board_extras.py").read_text(encoding="utf-8")
    assert "ground, _gclips, note, _scene = caption_case_ground(case, bursts[0][\"show\"] + 0.05" in bx_src
    rs = (ROOT / "docs" / "reviews" / "quality-fixes-2026-11" / "QF-35a" / "render_surfaces.py").read_text(
        encoding="utf-8")
    assert 'result.setdefault("badge_plans", {})' in rs
    b_src = (BOARD / "board.py").read_text(encoding="utf-8")
    assert '"badge_plans",' in b_src and '(surfaces_rec or {}).get("badge_plans")' in b_src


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


# ------------------------------------------------------------------------------------------------ F02 round 2
def _seq(record, n=89):
    class S:
        pass
    s = S()
    s.record, s.n, s.mad, s.clip = record, n, [0.0] * n, {"encoder": "x"}
    return s


def _rec(**kw):
    r = {"kind": "route", "run": "run_r_1", "index": 1, "beat_s": 2.985, "clip_dur": 2.966667, "line": "l",
         "source": "scene_planner.segment_beats over the run's words.json (no beat record kept)", "shipped": 0,
         "stand_in": None, "renderer_frames": 180, "renderer_seconds": 6.0, "clip_seconds_constant": 6.0,
         "shown_frames": 89, "shown_share": 0.494, "renderer_mad": [0.0] * 180, "renderer_at_rest": 141,
         "rest_shown": False, "unfinished_at_cut": 10, "refused_tries": []}
    r.update(kw)
    return r


def test_only_a_beat_from_the_runs_beat_record_is_called_shipped(mods):
    bb = mods["board_beats"]
    derived = bb.beat_label(_seq(_rec()))
    assert "real planned beat" in derived and "shipped" not in derived and "this tree's composer rule" in derived
    rows = bb.beat_timing(_seq(_rec()))
    assert not any("shipped" in str(r[0]) for r in rows)
    recorded = bb.beat_label(_seq(_rec(source="beat_coverage.json (the run's beat record)")))
    assert "real shipped beat" in recorded


def test_the_route_stand_in_is_labelled_on_its_curves_and_rest_sheet(mods, monkeypatch):
    bb = mods["board_beats"]
    import board_motion as bm
    titles = []
    monkeypatch.setattr(bm, "plot", lambda series, title, *a, **k: titles.append(title))
    bb.beat_curves(_seq(_rec(stand_in="no dev run shipped a route graphic")))
    assert titles[-1].startswith("STAND-IN")
    src = (BOARD / "board.py").read_text(encoding="utf-8")
    assert 'stand = "STAND-IN (route stops not the run' in src and 'if seq.record.get("stand_in")' in src


def test_the_slow_beat_draws_are_estimated_before_the_generic_key(mods):
    import board
    assert board.compose_estimate("graphic beat route", {}) == 700
    assert board.compose_estimate("graphic beat map", {}) == 260
    assert board.compose_estimate("graphic beat number", {}) == 90


# ------------------------------------------------------------------------------------------------ S6
def test_background_at_no_longer_collapses_after_a_start_with_no_length(mods, tmp_path):
    import fixtures as fx
    stills = []
    for i in range(4):
        p = tmp_path / f"s{i}.png"
        p.write_bytes(b"x")
        stills.append({"clip": str(p), "photo": str(p), "start_s_est": 0.0 if i == 0 else None, "duration_s": None})
    case = {"run": "r", "duration_s": 40.0, "timeline": stills}
    assert Path(fx.background_at(case, 2.0)).name == "s0.png"     # was s1.png: every scene "started" at 0 s
    assert Path(fx.background_at(case, 25.0)).name == "s2.png"


def _amber_like(tmp_path, monkeypatch, mods):
    bx, bb = mods["board_extras"], mods["board_beats"]
    from PIL import Image
    photo = tmp_path / "scene1.png"
    Image.new("RGB", (400, 300), (120, 60, 30)).save(photo)
    case = {"run": str(tmp_path / "run_x_1792000001"), "topic": "x",
            "timeline": [{"photo": str(photo), "clip": "missing.mp4"}, {"photo": None, "clip": "g.mp4"},
                         {"photo": str(photo), "clip": "missing.mp4"}]}
    rb = {"scenes": ["scene_01.mp4", "graphic_numbers.mp4", "scene_03.mp4"], "clip_durs": [4.6, 3.8, 4.0],
          "source": "test"}
    monkeypatch.setattr(bb, "run_beats", lambda run: rb)
    import board_evidence as be
    monkeypatch.setattr(be, "current_graphic", lambda run, kind, size, work: [Image.new("RGB", size, (0, 0, i))
                                                                           for i in range(180)])
    return bx, case


def test_plain_and_badge_cases_stand_on_the_runs_real_scene_at_t(mods, tmp_path, monkeypatch):
    bx, case = _amber_like(tmp_path, monkeypatch, mods)
    g, gclips, note, scene = bx.caption_case_ground(case, 2.09, (1080, 1920), tmp_path, 40.0)
    assert gclips is None and g.getpixel((540, 960)) == (120, 60, 30) and scene["scene"] == 1
    assert "scene 1 (0.00-4.60 s" in note and not scene["estimated"]
    # inside the graphic scene: the graphic re-drawn at its own frame, its clip passed for the scene's span only
    g, gclips, note, scene = bx.caption_case_ground(case, 5.1, (1080, 1920), tmp_path, 40.0)
    assert g.getpixel((0, 0)) == (0, 0, 15) and [(round(a, 6), round(b, 6)) for a, b, _ in gclips] == [(4.6, 8.4)]
    # the badge record says the real photo stands in for a reconstruction beat
    rec = bx.badge_ground((1080, 1920), [(0.0, 6.0)], None, note, scene)
    assert "stands in" in rec["why"] and "reconstruction" in rec["why"]


def test_a_run_with_no_usable_composition_is_labelled_estimated(mods, tmp_path, monkeypatch):
    bx, bb = mods["board_extras"], mods["board_beats"]
    import board_evidence as be
    from PIL import Image
    monkeypatch.setattr(bb, "run_beats", lambda run: None)
    monkeypatch.setattr(be, "caption_ground",
                        lambda case, t, size, work: (Image.new("RGB", size), "the run's ground a.jpg"))
    case = {"run": "r", "topic": "x", "timeline": [{}]}
    _g, gclips, note, scene = bx.caption_case_ground(case, 1.2, (1920, 1080), tmp_path, 10.0)
    assert note.startswith("ESTIMATED ground") and scene["estimated"] and gclips is None


def test_the_caption_over_graphic_probe_is_a_real_t_inside_the_graphic_scene(mods, tmp_path, monkeypatch):
    bx, case = _amber_like(tmp_path, monkeypatch, mods)
    words = [{"word": w, "start": s, "dur": 0.3} for w, s in (("a", 4.0), ("b", 4.62), ("c", 4.70), ("d", 9.0))]
    t, g, gclips, note, scene = bx.over_graphic_ground(case, words, (1080, 1920), tmp_path)
    assert abs(t - 4.75) < 1e-9 and scene["scene"] == 2 and scene["file"] == "graphic_numbers.mp4"
    assert [(round(a, 6), round(b, 6)) for a, b, _ in gclips] == [(4.6, 8.4)] and "graphic_numbers re-drawn" in note
    src = (BOARD / "board_extras.py").read_text(encoding="utf-8")
    assert "__over_graphic__encoded" in src and "CAPTION OVER GRAPHIC (real scene" in src
    ec = mods["exp_cases"]
    assert {"surface": "clips", "case": "captions__*__over_graphic__encoded", "format": "default"} in ec.beat_rows()
