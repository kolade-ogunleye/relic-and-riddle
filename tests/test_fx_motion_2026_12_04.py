"""FX-MOTION (pre-panel-10 fixes, 2026-12-04): a graphic's words are read on its beat (F01); a map name the zoom
cuts is up long enough to read and every wide opening keeps a held name (F03); the video check knows a map draws
islets as land (F15)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src import graphic_timing as gt
from src import graphics


def _plate(text: str) -> SimpleNamespace:
    return SimpleNamespace(text=text, empty=False)


# ------------------------------------------------------------------ F01: each kind's record, from its own schedule
def _map_record(tmp_path: Path, kind: str = "map") -> dict:
    out = tmp_path / f"graphic_{kind}.mp4"
    t_pin = graphics.MAP_PIN_AT
    graphics.write_map_timing(out, kind, "pin", t_pin, t_pin + 0.5,
                              [("place", _plate("OUADANE")), ("region", _plate("ADRAR PLATEAU, MAURITANIA")),
                               ("country", _plate("MAURITANIA"))],
                              [("scale", _plate("200 KM")), ("scale_secondary", _plate("60 MI"))],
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
                               for k, (a, name) in enumerate(zip(arrive, stops, strict=True))]
                     + [gt.item("scale", "50 KM", arrive[-1] + 0.3 + 0.25, arrive[-1] + 0.3 + 0.4)])


@pytest.fixture
def records(tmp_path):
    return {"map": _map_record(tmp_path), "timeline": _timeline_record(tmp_path), "scale": _scale_record(tmp_path),
            "numbers": _numbers_record(), "route": _route_record()}


def test_records_carry_their_schedules(records):
    m = records["map"]
    assert m["settle_s"] == pytest.approx(graphics.MAP_PIN_AT + 0.5 + graphics.SCALE_DRAW_S)
    assert {i["name"]: i["ambient"] for i in m["items"]}["neighbour_MALI"] is True
    t = records["timeline"]
    sched = graphics.reveal_schedule(2, graphics.CLIP_SECONDS)
    assert t["settle_s"] == pytest.approx(sched.at[1] + graphics.REVEAL_APPEAR_S, abs=1e-3)
    assert records["scale"]["settle_s"] == pytest.approx(graphics.SCALE_MEANING_AT + graphics.SCALE_LABEL_IN_S)


@pytest.mark.parametrize("kind", ["map", "route", "timeline", "numbers", "scale"])
def test_full_length_beat_plays_as_designed(records, kind):
    got = gt.fit(records[kind], graphics.CLIP_SECONDS + 1.0)
    assert got["decision"] == "as designed" and got["speed"] == 1.0
    assert gt.retime_filter(got["speed"], records[kind]["settle_s"]) == ""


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


def test_retime_filter_compresses_only_the_build(tmp_path):
    """The composer's retime on a real clip: frame k of a 30 fps source encodes k in its grey level; after the filter,
    output time t shows source time t x speed in the build and settle + (t - settle / speed) after it."""
    src = tmp_path / "src.mp4"
    n = 120
    frames = b"".join(bytes([2 * k]) * (32 * 32) for k in range(n))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "32x32", "-r", "30",
                    "-i", "-", "-c:v", "ffv1", str(src)], input=frames, check=True)
    speed, settle, shown = 2.0, 2.0, 3.0
    out = tmp_path / "out.mkv"
    src_s = gt.source_seconds(speed, settle, shown)
    assert src_s == pytest.approx(settle + (shown - settle / speed))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-t", f"{src_s:.3f}", "-i", str(src), "-filter_complex",
                    f"[0:v]{gt.retime_filter(speed, settle)}tpad=stop_mode=clone:stop=-1,fps=30,"
                    f"trim=duration={shown},setpts=PTS-STARTPTS[o]", "-map", "[o]", "-c:v", "ffv1", str(out)],
                   check=True)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    got = np.frombuffer(raw, np.uint8).reshape(-1, 32, 32)[:, 16, 16].astype(int) // 2
    assert len(got) == round(shown * 30)
    for i, k in enumerate(got):
        t = i / 30
        want = t * speed * 30 if t < settle / speed else (settle + t - settle / speed) * 30
        assert abs(k - want) <= 2, (i, k, want)


def test_planner_lengthens_a_beat_onto_a_word(tmp_path, records):
    clip = tmp_path / "graphic_map.mp4"
    clip.write_bytes(b"")
    Path(str(clip) + gt.TIMING_SIDECAR).write_text(json.dumps(records["map"]), encoding="utf-8")
    from src.scene_planner import MIN_BEAT, fit_graphic_beats
    words = [{"word": f"w{i}", "start": round(0.3 * i, 3), "dur": 0.25} for i in range(60)]
    beats = [{"start": 0.0, "end": 4.2}, {"start": 4.2, "end": 7.733}, {"start": 7.733, "end": 12.6}]
    scenes = [tmp_path / "a.jpg", clip, tmp_path / "b.jpg"]
    durations = [b["end"] - b["start"] for b in beats]
    short = gt.short_by(clip, durations[1])
    assert short > 0
    nb, nd, moves = fit_graphic_beats(beats, scenes, durations, words)
    assert moves and moves[0]["cut"] == "later"
    assert nd[1] >= durations[1] + short - 1e-6 and gt.short_by(clip, nd[1]) == 0
    assert nd[2] >= MIN_BEAT and sum(nd) == pytest.approx(sum(durations))
    assert any(abs(w["start"] - nb[1]["end"]) < 1e-9 for w in words)       # the cut lands on a word's start
    # no room: the next shot is at its floor
    beats2 = [{"start": 0.0, "end": 4.2}, {"start": 4.2, "end": 7.733}, {"start": 7.733, "end": 7.733 + MIN_BEAT}]
    _b, nd2, moves2 = fit_graphic_beats(beats2, scenes, [4.2, 3.533, MIN_BEAT], words)
    assert moves2[0]["cut"] == "kept" and nd2 == [4.2, 3.533, MIN_BEAT]


def test_planner_keeps_a_frame_of_margin(tmp_path, records):
    """The composer fits the clip it shows (cuts rounded to the frame): the planner's beat leaves one frame spare, so
    the composer never records a false "short" for a beat the planner fitted."""
    clip = tmp_path / "graphic_map.mp4"
    clip.write_bytes(b"")
    Path(str(clip) + gt.TIMING_SIDECAR).write_text(json.dumps(records["map"]), encoding="utf-8")
    from src.scene_planner import fit_graphic_beats
    words = [{"word": f"w{i}", "start": round(i / 30 * 3, 4), "dur": 0.05} for i in range(200)]
    beats = [{"start": 0.0, "end": 4.2}, {"start": 4.2, "end": 7.733}, {"start": 7.733, "end": 15.0}]
    scenes = [tmp_path / "a.jpg", clip, tmp_path / "b.jpg"]
    _b, nd, moves = fit_graphic_beats(beats, scenes, [b["end"] - b["start"] for b in beats], words)
    assert moves[0]["cut"] == "later"
    assert gt.fit(records["map"], nd[1] - 1 / 30)["decision"] == "retimed"


def test_shown_to_source_follows_the_retime(tmp_path, records):
    clip = tmp_path / "graphic_map.mp4"
    Path(str(clip) + gt.TIMING_SIDECAR).write_text(json.dumps(records["map"]), encoding="utf-8")
    shown = 4.5
    f = gt.fit(records["map"], shown)
    k, s_ = f["speed"], records["map"]["settle_s"]
    assert k > 1
    assert gt.shown_to_source(clip, shown, 0.5) == pytest.approx(0.5 * k)
    assert gt.shown_to_source(clip, shown, 4.0) == pytest.approx(s_ + 4.0 - s_ / k)
    assert gt.shown_to_source(clip, 9.0, 4.0) == 4.0                          # as designed: its own seconds
    assert gt.shown_to_source(tmp_path / "graphic_none.mp4", shown, 1.0) == 1.0


def test_badge_plan_judges_the_retimed_frames(tmp_path, records, monkeypatch):
    from src import video_composer as vc
    clip = tmp_path / "graphic_map.mp4"
    Path(str(clip) + gt.TIMING_SIDECAR).write_text(json.dumps(records["map"]), encoding="utf-8")
    seen = []
    monkeypatch.setattr(vc, "badge_corner_free", lambda c, local, cn, w, h: seen.append(local) or None)
    vc.badge_plan([(9.5, 10.5)], [(10.0, 14.5, clip)], 1080, 1920)
    k = gt.fit(records["map"], 4.5)["speed"]
    assert seen and seen[0][0] == pytest.approx(0.0) and seen[0][1] == pytest.approx(0.5 * k)


def test_composer_retimes_graphics_from_their_record():
    src = (Path(__file__).resolve().parents[1] / "src" / "video_composer.py").read_text(encoding="utf-8")
    assert "graphic_timing.retime_filter(" in src and "graphic_timing.source_seconds(" in src
    assert 'manifest["graphic_timing"]' in src
    main = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert main.count('Path("src/graphic_timing.py")') == 2                 # both masters' render cache rules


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


# ------------------------------------------------------------------ F15: the video check knows islets are land
def test_video_qa_prompt_says_islets_are_land():
    from src import video_qa
    text = " ".join(video_qa.SYSTEM.split())
    assert "A map draws every island as land" in text
    assert "islands, not stray marks" in text
    assert "for example" in text and "a bar, tick or line standing without its words" in text
