"""FX-MOTION (pre-panel-10 fixes, 2026-12-04): a graphic's words are read on its beat (F01); a map name the zoom
cuts is up long enough to read and every wide opening keeps a held name (F03); the video check knows a map draws
islets as land (F15)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src import graphic_timing as gt
from src import beat_cues, graphics


def _plate(text: str) -> SimpleNamespace:
    return SimpleNamespace(text=text, empty=False)


# ------------------------------------------------------------------ F01: each kind's record, from its own schedule
def _map_record(tmp_path: Path, kind: str = "map") -> dict:
    out = tmp_path / f"graphic_{kind}.mp4"
    t_pin = graphics.MAP_PIN_AT
    graphics.write_map_timing(out, kind, "pin", t_pin,
                              [("place", _plate("OUADANE")), ("region", _plate("ADRAR PLATEAU, MAURITANIA")),
                               ("country", _plate("MAURITANIA"))],
                              [("neighbour_MALI", _plate("MALI"), False), ("water_X", _plate("ATLANTIC OCEAN"), False)])
    return gt.read(out)


def _timeline_record(tmp_path: Path) -> dict:
    out = tmp_path / "graphic_timeline.mp4"
    sched = graphics.reveal_schedule(2, graphics.CLIP_SECONDS)
    graphics.write_reveal_timing(out, "timeline", [("year0", _plate("1969")), ("label0", _plate("IMPACT CRATER")),
                                                    ("label0", _plate("THEORY DISPROVED")), ("year1", _plate("2022")),
                                                    ("label1", _plate("NAMED GEOLOGICAL")),
                                                    ("label1", _plate("HERITAGE SITE")),
                                                    ("gap1", _plate("53 YEARS LATER"))], sched)
    return gt.read(out)


def _scale_record(tmp_path: Path) -> dict:
    out = tmp_path / "graphic_scale.mp4"
    at = {"subject": 0.1, "figure": 0.4, "ref_label": 2.4, "meaning": graphics.SCALE_MEANING_AT}
    graphics.write_scale_timing(out, [("subject", _plate("RICHAT STRUCTURE")), ("figure", _plate("40 KM")),
                                      ("ref_label", _plate("PARIS")), ("meaning", _plate("Four times Paris"))],
                                lambda n: at[n])
    return gt.read(out)


def _numbers_record() -> dict:
    from src.art_direction import MOTION, count_start
    land = count_start(0) + max(MOTION["reveal"], graphics.FIGURE_SETTLE)
    return gt.record("numbers", [gt.item("figure", "94–104", count_start(0), land),
                                 gt.item("unit", "MILLION YEARS AGO", count_start(0), land),
                                 gt.item("label", "SUBSURFACE MAGMA INTRUSION COOLED", count_start(0), land)])


def _route_record() -> dict:
    arrive = [0.3, 1.6, 2.9]
    stops = ("YEKATERINBURG", "IVDEL", "KHOLAT SYAKHL")
    return gt.record("route", [gt.item(f"stop{k}", name, a + 0.05, a + 0.40)
                               for k, (a, name) in enumerate(zip(arrive, stops, strict=True))])


@pytest.fixture
def records(tmp_path):
    return {"map": _map_record(tmp_path), "timeline": _timeline_record(tmp_path), "scale": _scale_record(tmp_path),
            "numbers": _numbers_record(), "route": _route_record()}


def test_records_carry_their_schedules(records):
    m = records["map"]
    # the last landing: the site's and the home's names with the marker, the sea's name, the neighbour's (no scale
    # bar's figures after them since the bar's removal, lander ruling 2026-12-08)
    t_pin = graphics.MAP_PIN_AT
    assert m["settle_s"] == pytest.approx(max(graphics.marker_label_window("pin", t_pin)[1], t_pin + 0.5,
                                              graphics.MAP_TRAVEL - 0.2 + 0.4))
    assert {i["name"]: i["ambient"] for i in m["items"]}["neighbour_MALI"] is True
    t = records["timeline"]
    sched = graphics.reveal_schedule(2, graphics.CLIP_SECONDS)
    assert t["settle_s"] == pytest.approx(sched.at[1] + graphics.REVEAL_APPEAR_S, abs=1e-3)
    assert records["scale"]["settle_s"] == pytest.approx(graphics.SCALE_MEANING_AT + graphics.SCALE_LABEL_IN_S)


@pytest.mark.parametrize("kind", ["map", "route", "timeline", "numbers", "scale"])
def test_full_length_beat_plays_as_designed(records, kind):
    got = gt.fit(records[kind], graphics.CLIP_SECONDS + 1.0)
    assert got["decision"] == "as designed" and got["speed"] == 1.0


@pytest.mark.parametrize("kind", ["map", "route", "timeline", "numbers", "scale"])
def test_short_beat_holds_the_words_long_enough(records, kind):
    """On the shortest beat that can be read at SPEED_MAX, the build is compressed and the last word rests at least
    max(HOLD_MIN_S, its reading)."""
    rec = records[kind]
    need_fast = gt.reading_end(rec, gt.SPEED_MAX)
    beat = need_fast + 0.05
    got = gt.fit(rec, beat)
    if gt.reading_end(rec, 1.0) <= beat:
        pytest.skip(f"{kind}: reads on {beat:.2f} s as designed")
    assert got["decision"] == "retimed" and 1.0 < got["speed"] <= gt.SPEED_MAX
    assert got["reading_end_s"] <= beat + 1e-6
    k = got["speed"]
    read_rows = [i for i in rec["items"] if not i["ambient"]]
    last = [i for i in read_rows if i["land"] >= rec["settle_s"] - 1e-6]
    late = sum(len(i["text"]) for i in last)
    shows = min(i["start"] for i in last) / k            # the late words start to show (the build compressed)
    assert beat - rec["settle_s"] / k >= gt.HOLD_MIN_S - 1e-6          # at rest at least HOLD_MIN_S
    assert beat - shows >= late / gt.cps() - 1e-6                      # and up long enough to be read at 17 cps
    # as drawn (no retime), the same beat did not hold them
    assert (beat - rec["settle_s"] < gt.HOLD_MIN_S or beat - min(i["start"] for i in last) < late / gt.cps()
            or gt.reading_end(rec, 1.0) > beat)


def test_too_short_beat_is_recorded_short(records):
    got = gt.fit(records["map"], 3.533)       # the Richat dev master's map beat
    assert got["decision"] == "short" and got["speed"] == gt.SPEED_MAX and got["short_s"] > 0
    assert gt.fit(records["map"], 3.533 + got["short_s"] + 1e-3)["decision"] == "retimed"


def test_no_record_plays_as_before(tmp_path):
    assert gt.fit(gt.read(tmp_path / "graphic_x.mp4"), 3.0)["decision"] == "no record"


def _graphic_map(tmp_path, records, name="graphic_map.mp4"):
    """A clip with the map's timing record; under another graphic's name where the test moves a cut before 10 s (a
    map's own never is: tests/test_rc104_map_not_before_ten.py)."""
    clip = tmp_path / name
    clip.write_bytes(b"")
    Path(str(clip) + gt.TIMING_SIDECAR).write_text(json.dumps(records["map"]), encoding="utf-8")
    return clip


def _said(t0, t1, step=0.3):
    """Words every `step` s from t0 to before t1."""
    out, t = [], t0
    while t < t1 - 1e-9:
        out.append({"word": f"w{len(out)}", "start": round(t, 3), "dur": 0.25})
        t += step
    return out


def test_the_cut_after_a_graphic_stays_at_the_next_lines_first_word(tmp_path, records):
    """rc85 (production Borobudur runs 57 and 58): the cut after a graphic is never moved (it used to move later
    onto a word of the next line: the map stayed under "the complex aligns ..." and its caption). segment_beats ends
    each beat at the next line's first word, so the pause before that line is already the graphic's own; with no
    pause after the line before, the shortfall is recorded and the build plays at SPEED_MAX."""
    clip = _graphic_map(tmp_path, records)
    from src.scene_planner import MIN_BEAT, fit_graphic_beats, late_cuts
    short = gt.short_by(clip, 3.533)
    assert short > 0
    beats = [{"start": 0.0, "end": 4.2}, {"start": 4.2, "end": 7.733}, {"start": 7.733, "end": 14.0}]
    scenes = [tmp_path / "a.jpg", clip, tmp_path / "b.jpg"]
    durations = [b["end"] - b["start"] for b in beats]
    # a pause before the next line longer than the shortfall: the cut still stays
    nxt = round(7.733 + short + 0.4, 3)
    words = _said(0.0, 4.2) + _said(4.2, 7.4) + _said(nxt, 14.0)
    nb, nd, moves = fit_graphic_beats(beats, scenes, durations, words)
    assert [m["cut"] for m in moves] == ["kept"] and nd == durations
    assert moves[0]["short_s"] == pytest.approx(short, abs=1e-3) and late_cuts(nb, nd, words) == []
    # the next line's first word at the cut: the cut stays
    words2 = _said(0.0, 4.2) + _said(4.2, 7.733, step=0.3533) + _said(7.733, 14.0)
    _b, nd2, moves2 = fit_graphic_beats(beats, scenes, durations, words2)
    assert [m["cut"] for m in moves2] == ["kept"] and nd2 == durations
    assert late_cuts(_b, nd2, words2) == []
    # the next shot at its floor and the line before ending at the cut: nothing moves
    beats3 = [{"start": 0.0, "end": 4.2}, {"start": 4.2, "end": 7.733}, {"start": 7.733, "end": 7.733 + MIN_BEAT}]
    _b, nd3, moves3 = fit_graphic_beats(beats3, scenes, [4.2, 3.533, MIN_BEAT], words2)
    assert moves3[0]["cut"] == "kept" and nd3 == [4.2, 3.533, MIN_BEAT]


def test_planner_lengthens_a_beat_into_the_pause_after_the_line_before(tmp_path, records):
    """rc85: with no pause after it, the cut before the graphic moves earlier into the pause after the line before,
    HOLD_CUT_MARGIN clear of its last word; what neither pause covers is recorded "kept"."""
    clip = _graphic_map(tmp_path, records, "graphic_scale.mp4")
    from src.scene_planner import HOLD_CUT_MARGIN, fit_graphic_beats, late_cuts
    short = gt.short_by(clip, 3.533)
    last_end = round(4.2 - short - HOLD_CUT_MARGIN - 0.2, 3)   # the line before ends well before the cut
    words = _said(0.0, last_end - 0.25) + _said(4.2, 7.733, step=0.3533) + _said(7.733, 14.0)
    beats = [{"start": 0.0, "end": 4.2}, {"start": 4.2, "end": 7.733}, {"start": 7.733, "end": 14.0}]
    scenes = [tmp_path / "a.jpg", clip, tmp_path / "b.jpg"]
    durations = [b["end"] - b["start"] for b in beats]
    nb, nd, moves = fit_graphic_beats(beats, scenes, durations, words)
    assert [m["cut"] for m in moves] == ["earlier"]
    assert nb[1]["start"] == pytest.approx(4.2 - short) and gt.short_by(clip, nd[1]) == 0
    assert nb[0]["end"] >= max(w["start"] + w["dur"] for w in words if w["start"] < 4.2) + HOLD_CUT_MARGIN - 1e-9
    assert late_cuts(nb, nd, words) == []
    # a pause shorter than the shortfall gives what it has; the rest is recorded
    tight = round(4.2 - short / 2 - HOLD_CUT_MARGIN, 3)
    words2 = [w for w in words if w["start"] >= 4.2] + [{"word": "end.", "start": tight - 0.25, "dur": 0.25}]
    words2.sort(key=lambda w: w["start"])
    nb2, nd2, moves2 = fit_graphic_beats(beats, scenes, durations, words2)
    assert [m["cut"] for m in moves2] == ["earlier", "kept"]
    assert moves2[1]["short_s"] == pytest.approx(short / 2, abs=2e-3) and late_cuts(nb2, nd2, words2) == []


def test_a_planned_beat_is_never_recorded_short_for_its_frame_rounding(tmp_path, records):
    """Round 2 A1: the planner fits the beat itself (no frame of margin); the composer's fit, and
    the drawing for the beat allow the frame its cuts may land short by."""
    clip = _graphic_map(tmp_path, records, "graphic_scale.mp4")
    from src.scene_planner import fit_graphic_beats
    words = _said(0.0, 1.0) + _said(4.2, 7.733) + _said(7.733, 15.0)    # a long pause after the line before
    beats = [{"start": 0.0, "end": 4.2}, {"start": 4.2, "end": 7.733}, {"start": 7.733, "end": 15.0}]
    scenes = [tmp_path / "a.jpg", clip, tmp_path / "b.jpg"]
    _b, nd, moves = fit_graphic_beats(beats, scenes, [b["end"] - b["start"] for b in beats], words)
    assert [m["cut"] for m in moves] == ["earlier"]
    assert gt.fit(records["map"], nd[1])["decision"] == "retimed"
    shown = nd[1] - 1 / 30                                                    # the composer's cut, a frame short
    assert gt.fit(records["map"], shown + gt.FRAME_TOLERANCE_S)["decision"] == "retimed"


def test_clip_clock_draws_the_build_faster_in_even_steps():
    """Round 3: under built_at(speed, settle) every renderer frame is drawn at design time clip_time(i): the build in
    equal steps of speed / fps (every delivered frame a new drawing, no repeated or skipped cadence), the rest at its
    own pace, continuous at the seam."""
    fps = graphics.VIDEO_FPS
    assert [graphics.clip_time(i) for i in range(5)] == [i / fps for i in range(5)]
    speed, settle = 1.63, 3.2
    with graphics.built_at(speed, settle):
        ts = [graphics.clip_time(i) for i in range(int(graphics.CLIP_SECONDS * fps))]
        spans = graphics.camera_spans(10, 40.0, 4.0, graphics.MAP_TRAVEL, fps)
    seam = int(settle / speed * fps)
    steps = [b - a for a, b in zip(ts, ts[1:], strict=False)]
    assert all(abs(d - speed / fps) < 1e-9 for d in steps[:seam - 1])
    assert all(abs(d - 1 / fps) < 1e-9 for d in steps[seam + 1:])
    assert all(0 < d <= speed / fps + 1e-9 for d in steps)
    assert ts[-1] == pytest.approx(settle + (len(ts) - 1) / fps - settle / speed)
    plain = graphics.camera_spans(40, 40.0, 4.0, graphics.MAP_TRAVEL, fps)
    assert spans[5] == pytest.approx(plain[round(5 * speed)], rel=0.02) and spans[5] != plain[5]   # the camera too
    assert graphics.clip_time(3) == 3 / fps                                   # restored outside


def test_the_backdrop_drift_runs_to_the_beats_end_on_a_faster_build():
    """FX-INTEG review advisory: a build drawn faster spends its design clock early; the ground's drift and the
    card's push run on the delivered clock (delivered_time), so no frame of the beat is frozen."""
    fps = graphics.VIDEO_FPS
    with graphics.built_at(1.88, 4.41):
        scales = [graphics.drift_scale(graphics.clip_time(i)) for i in range(int(5.167 * fps))]
        assert graphics.delivered_time(graphics.clip_time(100)) == pytest.approx(100 / fps)
    assert all(b > a for a, b in zip(scales, scales[1:], strict=False))
    assert graphics.delivered_time(2.0) == 2.0


def test_each_scene_is_shown_for_its_frames():
    assert gt.clip_seconds([1.01, 2.0], 3.0, 30) == [pytest.approx(1.0), pytest.approx(2.0)]


def test_a_route_is_drawn_at_the_speed_its_reading_needs(tmp_path, records, monkeypatch):
    """rc92: every other graphic is drawn on its words (tests/test_rc92_beat_cues.py); a route's names lead."""
    clip = tmp_path / "graphic_route.mp4"
    clip.write_bytes(b"x")
    Path(str(clip) + gt.TIMING_SIDECAR).write_text(json.dumps(records["map"]), encoding="utf-8")
    calls = []

    def fake_make_all(payload, topic, work_dir, beat=None, **kw):
        calls.append(beat)
        out = Path(work_dir) / "retimed" / "graphic_route.beat2.mp4"
        out.parent.mkdir()
        out.write_bytes(b"y")
        return [out]
    monkeypatch.setattr(graphics, "make_all", fake_make_all)
    scenes = [tmp_path / "a.jpg", clip, tmp_path / "b.jpg"]
    got, rows = graphics.draw_for_beats(scenes, [4.0, 4.5, 4.0], 12.5, _said(0.0, 12.5), {}, {}, tmp_path)
    name, number, plan, speed = calls[0]
    assert (name, number) == ("route", 2) and plan.beat.seconds == pytest.approx(4.5, abs=0.02)
    assert speed == gt.fit(records["map"], plan.beat.seconds)["speed"] > 1
    assert got[1].name == "graphic_route.beat2.mp4" and got[0] == scenes[0] and rows[0]["speed"] == speed


def test_a_beat_draw_adds_no_layout_hold(tmp_path, monkeypatch):
    """FX-INTEG review F2: make_all(beat=...) re-draws a graphic whose designed clip already recorded its omissions: it
    adds none to payload["layout_holds"] (no duplicate review-card line), and a refused draw is named in beat_refused,
    never held, while its designed clip ships."""
    from src import refusal
    from src.graphics import LayoutError

    def omits(events, out, *a, **k):
        refusal.omit("timeline " + Path(out).name, "a label", "a rule", "no room")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"x")
        return Path(out)
    plan = beat_cues.Plan(beat_cues.Beat(4.0), (0,), (0.4,))
    payload = {"timeline": [{"year": 1}], "layout_holds": [{"deck": "graphics/timeline", "error": "x1's own"}]}
    monkeypatch.setattr(graphics, "render_timeline", omits)
    graphics.make_all(payload, {}, tmp_path / "graphics", beat=("timeline", 2, plan, 1.0))
    assert payload["layout_holds"] == [{"deck": "graphics/timeline", "error": "x1's own"}]

    def refuses(*a, **k):
        err = LayoutError("timeline declined at x1.5")
        err.code = "test_refused"
        raise err
    monkeypatch.setattr(graphics, "render_timeline", refuses)
    why: dict = {}
    assert graphics.make_all(payload, {}, tmp_path / "graphics", beat=("timeline", 3, plan, 1.0),
                             beat_refused=why) == []
    assert payload["layout_holds"] == [{"deck": "graphics/timeline", "error": "x1's own"}]
    assert why["timeline"].startswith("test_refused")


def test_composer_shows_graphics_as_drawn_and_records_their_fit():
    src = (Path(__file__).resolve().parents[1] / "src" / "video_composer.py").read_text(encoding="utf-8")
    assert "graphic_timing.fit(rec, clip_dur + graphic_timing.FRAME_TOLERANCE_S)" in src
    assert 'rec.get("built_speed")' in src
    assert "setpts='if(" not in src and "retime_filter" not in src
    assert 'manifest["graphic_timing"]' in src
    main = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert main.count('Path("src/graphic_timing.py")') == 2                 # both masters' render cache rules
    assert "graphics.draw_for_beats(" in main
    assert main.index("graphics.draw_for_beats(") < main.index("compose_video(render_scenes")


# ------------------------------------------------------------------ F03: names hold or never appear
def test_a_name_the_zoom_cuts_soon_is_never_drawn():
    w, h = 1080, 1920
    n = int(graphics.CLIP_SECONDS * graphics.VIDEO_FPS)
    travel = int(graphics.MAP_TRAVEL * graphics.VIDEO_FPS)
    zooms = [1.0 + 2.0 * min(1.0, i / travel) for i in range(n)]
    sprite = Image.new("L", (120, 30), 255)
    x0, y0, x1, y1 = graphics.get_text_box(w, h)
    cx, cy = w / 2, h / 2

    def at(dx: float, dy: float) -> dict:
        return {"name": f"n{dx}", "box": (cx + dx, cy + dy, cx + dx + 120, cy + dy + 30), "sprite": sprite,
                "halo": None}
    near_edge = at(x1 - cx - 160, 0)     # the zoom carries it out within a few frames
    held = at(-60, 0)                    # inside to the last frame
    plan = graphics.map_label_plan([near_edge, held], zooms, w, h, w, h)
    shown = {lab["name"]: sum(1 for f in plan for x in f if x["name"] == lab["name"]) for lab in (near_edge, held)}
    assert shown[held["name"]] == n
    assert shown[near_edge["name"]] == 0


def test_transient_floor_is_the_names_reading_at_the_fastest_build():
    from src.graphic_timing import SPEED_MAX, cps
    for name in ("Mali", "Portugal", "United Kingdom"):
        want = SPEED_MAX * (len(name) / cps() + graphics.TRANSIENT_NAME_FADE_S) * graphics.VIDEO_FPS
        assert graphics.transient_frames(name) == int(np.ceil(want - 1e-9))
    assert graphics.transient_frames("Portugal") / graphics.VIDEO_FPS < graphics.MAP_TRAVEL   # can be met


def test_opening_name_keeps_a_held_name_and_needs_no_early_home():
    early: dict = {}
    plan = [[{"name": "Syria", "mask": None}] for _ in range(10)]
    got = graphics.opening_name(plan, [("country", _plate("TURKEY"))], None, None, None, early, [], None, 1.0, 1, 1,
                                None, 1080, 1920, "pin")
    assert got == {"held": ["Syria"], "rule": "a name the frames hold"} and early == {}
    got = graphics.opening_name([[] for _ in range(10)], [], None, None, None, early, [], None, 1.0, 1, 1, None,
                                1080, 1920, "pin")
    assert got["held"] == [] and got["why"] and early == {}


def test_scale_fit_is_checked_at_authoring_on_the_longest_reel_beat(monkeypatch):
    """Round 3 (SCALE SHORT): a scale comparison whose words cannot be read on the longest beat a Reel plans a graphic
    on, even with its build at the fastest, goes to the copy edit (scale_fact), never blocking."""
    from src import script_engine as se
    from src.models import ScaleFact
    from src.scene_planner import MAX_BEAT
    assert graphics.SCALE_FIT_BEAT == MAX_BEAT
    rec = gt.record("scale", [gt.item("subject", "WIELICZKA SALT MINE", 0.1, 0.5),
                              gt.item("meaning", "The Great Pyramid, 146.5 meters, would vanish below the ground.",
                                      2.75, 3.15)])
    seen = []

    def need(fact, narration="", evidence=None):
        seen.append(fact["subject"])
        return {"record": rec, "fit": gt.fit(rec, graphics.SCALE_FIT_BEAT)}
    monkeypatch.setattr(graphics, "scale_fit_need", need)
    se._SCALE_FIT_MEMO.clear()
    pkg = SimpleNamespace(scale_fact=ScaleFact(value=327, unit="m", dimension="depth", subject="Wieliczka Salt Mine"),
                          narration_script="It is 327 meters deep.")
    got = se.scale_fit_problems(pkg)
    assert len(got) == 1 and got[0].startswith(se.SCALE_FIT_PROBLEM) and "scale_fact" in got[0]
    assert se.blocking_problems(got) == []
    assert any(prefix == se.SCALE_FIT_PROBLEM and fields == ("scale_fact",) for prefix, fields in se._COPY_PREFIXES)
    se.scale_fit_problems(pkg)
    assert seen == ["Wieliczka Salt Mine"]                                   # measured once per fact and narration
    assert se.scale_fit_problems(SimpleNamespace(scale_fact=None, narration_script="")) == []


def test_the_reel_scale_is_compact_and_reads_on_its_beat():
    """Round 4 (lander ruling): the 9:16 video scale keeps the figure, the rulers and the landmark's labels and drops
    the line of meaning, the conversion and the subject's name line, so the Wieliczka comparison (132 characters, 3.3 s
    short at 2x in its full form) reads on its 4.53 s board beat, with or without its derived note (the evidence decides
    it; this test's gate draws it), never short (reading model unchanged)."""
    fact = {"value": 327.0, "unit": "m", "dimension": "depth", "subject": "Wieliczka Salt Mine", "approximate": True}
    got = graphics.scale_fit_need(fact, "The mine runs about 327 meters deep.", None)
    names = {i["name"] for i in got["record"]["items"]}
    assert not {n for n in names if n.startswith(("meaning", "figure_metric", "subject"))}
    assert "figure" in names and any(n.startswith("ruler") for n in names)
    fit = gt.fit(got["record"], 4.533 + gt.FRAME_TOLERANCE_S)
    assert fit["decision"] in ("as designed", "retimed") and fit["short_s"] == 0, (got["record"]["items"], fit)
    assert 4.533 - got["record"]["settle_s"] / fit["speed"] >= gt.HOLD_MIN_S     # the rest after the last landing


# ------------------------------------------------------------------ F15: the video check knows islets are land
def test_video_qa_prompt_says_islets_are_land():
    from src import video_qa
    text = " ".join(video_qa.SYSTEM.split())
    assert "A map draws every island as land" in text
    assert "islands, not stray marks" in text
    assert "for example" in text and "a bar, tick or line standing without its words" in text
