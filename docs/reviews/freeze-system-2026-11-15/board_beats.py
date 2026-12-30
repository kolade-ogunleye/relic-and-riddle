"""Row 12's graphic beats (FX-BOARD F02, 2026-12-04): the in-video graphics (locator map, route, timeline, number
card, scale) on a real planned beat, cut by THIS tree's composer rule, so the motion lens judges what a viewer sees
on a beat as production cuts it now. Only a beat read from the run's beat record (beat_coverage.json) is called
"shipped": older masters (segment_beats re-derived) were cut with the retired 0.40 s crossfade, so their delivered
cut differs from this tree's by a few frames (FX-BOARD review, 2026-12-04).

A graphic renderer draws a fixed choreography (graphics.CLIP_SECONDS); the composer shows only the first `clip_dur`
seconds of it, its beat's length on the frame grid (video_composer.compose_video: the clip read with `-t clip_dur`,
`tpad=stop_mode=clone`, then `trim=duration=clip_dur`). Each case here is one graphic kind:

  - its beat: a REAL planned beat of that kind, read from the dev checkout's runs (the 9:16 master's composition
    record names the scenes in order; beat_coverage.json records each beat's seconds, else scene_planner.segment_beats
    re-derives them from words.json, as the planner cut them; a run whose beat count is not its scene count is
    skipped). The case takes the SHORTEST such beat of the kind (the worst case: the least of the choreography shown),
    never the first or last scene (a hook offset or the narration's end changes those);
  - its picture: the run's graphic re-drawn by THIS tree from the run's recorded inputs (board_evidence.current_graphic,
    as render_surfaces.py draws it), so a change to the renderers or to how a graphic fits its beat shows here;
  - its cut: composer_cut, the composer's rule, checked against the composer's source at this tree (composer_rule):
    when that code changes, the case is refused with the reason instead of drawn with a stale rule;
  - its clip: <out>/clips/beat_<kind>__<run>__916.mp4 by the delivery encoder, decoded once (board_motion.Seq), with a
    strip, the curves (the renderer's whole choreography against the cut) and a timing table.

No dev run ever shipped a route graphic: the route case is the route board case's stand-in stops (render_surfaces.py's
route job) cut at the shortest planned graphic beat of any kind, labelled STAND-IN (its stem says new_stops).
"""
from __future__ import annotations

import inspect
import json
import math
import re
import time
from pathlib import Path
from typing import Any

FPS = 30
# case name (the coverage row motion_<name>) -> the run's graphic file kind (graphics/graphic_<kind>.mp4)
BEAT_KINDS = {"map": "map", "route": "route", "timeline": "timeline", "number": "numbers", "scale": "scale"}
# render_surfaces.py's route job: the run's second stop is not in the offline place cache, so the board's route case
# runs from the run's own first stop to a second located place of the same country (STAND-IN, new_stops)
ROUTE_STOPS = [{"place": "Catherine Palace", "country": "Russia", "label": "Catherine Palace"},
               {"place": "Kholat Syakhl", "country": "Russia", "label": "Kholat Syakhl"}]
DONE_STEP = 24   # a pixel (half res, any channel) off the renderer's last frame by more than this is unfinished
PREFETCH: dict[str, Any] = {}   # kind -> Future of board_evidence.captured(draw_beat, ...)
_cache: dict[str, Any] = {}


# ---------------------------------------------------------------------------------------------- the composer's rule
def composer_clip_durs(durations: list[float], vo_dur: float) -> list[float]:
    """Each scene's clip length as compose_video cuts it (no act dissolve): boundaries on the frame grid
    (round(sum * VIDEO_FPS) / VIDEO_FPS), the last scene to the narration's end rounded up to a frame."""
    n = len(durations)
    bounds = [round(sum(durations[:k + 1]) * FPS) / FPS for k in range(n - 1)]
    starts, ends = [0.0, *bounds], [*bounds, math.ceil(vo_dur * FPS) / FPS]
    return [e - s for s, e in zip(starts, ends, strict=True)]


# the composer's graphic branch as this cut reproduces it (rc92): the clip as drawn for its beat (main.py's
# graphics.draw_for_beats: at the beat's length, each figure on its word, beat_cues.plan; one the beat cannot carry as
# designed, its build as fast as its reading needs, graphics.built_at), read for its beat,
# its last frame held, taken at the delivery rate, trimmed to the beat; the fit recorded (graphic_timing.fit)
COMPOSER_MARKS = ('input_args += ["-t", f"{clip_dur:.3f}", "-i", str(item)]', "[{i}:v]tpad=stop_mode=clone:stop=-1",
                  "graphic_timing.fit(rec, clip_dur + graphic_timing.FRAME_TOLERANCE_S)", 'rec.get("built_speed")', "trim=duration={clip_dur:.9f}",
                  "clip_durs = [end - start for start, end in zip(starts, ends)]")
# main.py's planner order: the cut before a graphic moves earlier first (fit_graphic_beats), then a held still's (fit_holds, 9:16);
# then each graphic is drawn for its beat and shown in its place (draw_for_beats, before the render)
PLANNER_MARKS = ("fit_graphic_beats(beats, scenes, durations, words)", "fit_holds(beats, scenes, durations, words)",
                 "graphics.draw_for_beats(", "compose_video(render_scenes")


class ComposerRuleChanged(RuntimeError):
    """This tree fits a graphic to its beat in a way board_beats does not reproduce: a board ERROR (never a refusal
    row, so no palette's expected cases drop the beat cases silently)."""


def composer_rule() -> str | None:
    """None when this tree's compose_video and main.py's planner still fit a graphic as replan/composer_cut do (read
    from their source), else what changed."""
    from src.video_composer import VideoComposer
    src = inspect.getsource(VideoComposer.compose_video)
    missing = [m for m in COMPOSER_MARKS if m not in src]
    main = Path(inspect.getsourcefile(VideoComposer)).resolve().parent.parent / "main.py"
    msrc = main.read_text(encoding="utf-8") if main.is_file() else ""
    at = [msrc.find(m) for m in PLANNER_MARKS]
    if -1 in at or at != sorted(at):
        missing.append("main.py: " + " before ".join(PLANNER_MARKS))
    if missing:
        return ("this tree no longer fits a graphic to its beat as board_beats reproduces it (missing: "
                + "; ".join(missing) + "): update board_beats.replan / composer_cut to this tree's rule")
    return None


def check_rule() -> None:
    why = composer_rule()
    if why:
        raise ComposerRuleChanged(why)


def composer_indices(n_src: int, clip_dur: float) -> list[int]:
    """Which drawn frame each delivered frame of the beat shows, found by running compose_video's own filter chain
    on an index clip (no re-derived arithmetic): the input read for the beat (-t, ms), tpad clone, fps at the delivery
    rate, trim to clip_dur. A faster build is drawn, not resampled (FX-MOTION round 3), so it is frame for frame."""
    import subprocess

    import numpy as np
    n_out = round(clip_dur * FPS)
    raw = bytearray()
    for i in range(n_src):
        raw += bytes((i % 256, i // 256, 0)) * 4
    graph = f"tpad=stop_mode=clone:stop=-1,fps={FPS},trim=duration={clip_dur:.9f},setpts=PTS-STARTPTS"
    got = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "2x2", "-r", str(FPS),
                          "-t", f"{clip_dur:.3f}", "-i", "-", "-vf", graph, "-frames:v", str(n_out), "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], input=bytes(raw), capture_output=True, check=True, timeout=120)
    px = np.frombuffer(got.stdout, np.uint8).reshape(-1, 2, 2, 3)[:, 0, 0, :].astype(int)
    idx = [int(r) + 256 * int(g) for r, g, _ in px]
    if len(idx) != n_out:
        raise RuntimeError(f"composer_indices: {len(idx)} frames, the beat holds {n_out}")
    return idx


def composer_cut(frames: list, clip_dur: float) -> list:
    """The frames a viewer sees on the beat, as compose_video shows the clip (composer_indices)."""
    return [frames[i] for i in composer_indices(len(frames), clip_dur)]


# ---------------------------------------------------------------------------------------------- the shipped beats
def run_beats(run: Path) -> dict[str, Any] | None:
    """A run's 9:16 master: its scenes in order (the composition record), each beat's seconds and line, and each
    scene's clip length as the composer cut it. None when the run has no 9:16 composition or its beats do not match
    its scenes one to one."""
    comp = next(iter(sorted(run.glob("*_master.composition.json"))), None)
    words_p = run / "words.json"
    if comp is None or not words_p.is_file():
        return None
    rec = json.loads(comp.read_text(encoding="utf-8"))
    if not (rec.get("width") and rec.get("height") and rec["width"] < rec["height"]):
        return None
    scenes = [re.split(r"[\\/]", k)[-1] for k in rec.get("scenes") or {}]
    words = json.loads(words_p.read_text(encoding="utf-8"))
    if not scenes or not words:
        return None
    total = float(words[-1]["start"]) + float(words[-1].get("dur", 0.0))
    bc = run / "beat_coverage.json"
    if bc.is_file():
        beats = sorted(json.loads(bc.read_text(encoding="utf-8")).get("beats") or [], key=lambda b: b["beat"])
        seconds = [float(b["seconds"]) for b in beats]
        lines = [str(b.get("line") or "") for b in beats]
        source = "beat_coverage.json (the run's beat record)"
    else:
        from src.scene_planner import segment_beats
        beats = segment_beats(words, total)
        seconds = [float(b["end"]) - float(b["start"]) for b in beats]
        lines = [str(b.get("text") or "") for b in beats]
        source = "scene_planner.segment_beats over the run's words.json (no beat record kept)"
    if len(seconds) != len(scenes):
        return None
    starts = [sum(seconds[:k]) for k in range(len(seconds))]
    return {"run": run.name, "scenes": scenes, "seconds": seconds, "lines": lines, "source": source,
            "clip_durs": composer_clip_durs(seconds, total), "total": total, "words": words,
            "scene_paths": list(rec.get("scenes") or {}),
            "beats": [_worded({"start": s, "end": s + d, "text": ln}, words)
                      for s, d, ln in zip(starts, seconds, lines, strict=True)]}


def _worded(beat: dict[str, Any], words: list[dict[str, Any]]) -> dict[str, Any]:
    """The beat with the words segment_beats gives it (their times, the few after, its sentence before and, from
    beat_cues.MAP_EARLIEST_S on, the narration before it)."""
    from src.beat_cues import Beat, map_early
    cut = Beat.cut(words, beat["start"], beat["end"] - beat["start"], carried=not map_early(beat["start"]))
    return {**beat, "words": [(w, t + beat["start"]) for w, t in cut.words], "after": list(cut.after),
            "before": list(cut.before), "earlier": cut.earlier}


def replan(run: Path, index: int, clip: Path) -> dict[str, Any]:
    """The beat as main.py plans it at this tree: the run's planned beats with the case's clip (its timing record
    beside it) at `index`, through scene_planner.fit_graphic_beats then fit_holds (9:16, main.py's order), cut on the
    frame grid. {planned_s, beat_s (fitted), clip_dur, moves}."""
    from src.scene_planner import fit_graphic_beats, fit_holds
    rb = run_beats(run)
    scenes = [Path(p) for p in rb["scene_paths"]]
    scenes[index] = Path(clip)
    beats, durations, words = rb["beats"], list(rb["seconds"]), rb["words"]
    beats, durations, gmoves = fit_graphic_beats(beats, scenes, durations, words)
    beats, durations, hmoves = fit_holds(beats, scenes, durations, words)
    clip_durs = composer_clip_durs(durations, rb["total"])
    return {"planned_s": round(rb["seconds"][index], 3), "beat_s": round(durations[index], 3),
            "clip_dur": round(clip_durs[index], 6), "cues": _cue_plan(run, index, clip, sum(clip_durs[:index]),
                                                                      clip_durs[index], words),
            "moves": [*gmoves, *hmoves]}


def _cue_plan(run: Path, index: int, clip: Path, start: float, seconds: float, words: list[dict[str, Any]]) -> Any:
    """What the case's graphic shows on the beat (beat_cues.plan, as graphics.draw_for_beats asks it), or None for a
    graphic that declares no spec, a route, or a beat that cannot carry it: those are drawn as designed."""
    from src import beat_cues, graphic_match, graphic_timing
    said = graphic_match._declaration(clip)
    kind = said.get("builder")
    if not kind or kind == "route":
        return None
    spec = said.get("place") if kind == "map" else (said.get("payload") or {}).get(graphic_match.SPEC_KEYS.get(kind, ""))
    if kind == "map" and beat_cues.map_early(start):
        return None
    plan = beat_cues.plan(kind, spec, beat_cues.Beat.cut(words, start, seconds, carried=kind == "map"),
                          graphic_timing.read(clip))
    return plan if plan.holds else None


def shipped_beats(dev: Path) -> list[dict[str, Any]]:
    """Every graphic beat a dev run shipped in its 9:16 master, with the run's recorded inputs on disk (its lineage),
    never the first or last scene: {kind, run, index, beat_s, clip_dur, line, source}."""
    rows = []
    for run in sorted((Path(dev) / "output").glob("run_*")):
        rb = run_beats(run)
        if rb is None:
            continue
        n = len(rb["scenes"])
        for i, scene in enumerate(rb["scenes"]):
            m = re.fullmatch(r"graphic_([a-z_]+)\.mp4", scene)
            if not m or i in (0, n - 1) or not (run / "graphics" / f"{scene}.lineage.json").is_file():
                continue
            rows.append({"kind": m.group(1), "run": run.name, "index": i, "beat_s": round(rb["seconds"][i], 3),
                         "clip_dur": round(rb["clip_durs"][i], 6), "line": rb["lines"][i], "source": rb["source"]})
    return rows


def route_run(dev: Path) -> Path | None:
    """render_surfaces.py's route run: the first run whose verified script carries a route."""
    for r in sorted((Path(dev) / "output").glob("run_*")):
        vs = r / "verified_script.json"
        if vs.is_file() and json.loads(vs.read_text(encoding="utf-8")).get("route"):
            return r
    return None


TRIES = 3   # shipped beats of a kind tried, shortest first, when this tree's renderer refuses one (each recorded)


def beat_cases(dev: Path) -> dict[str, dict[str, Any]]:
    """name -> {"candidates": the kind's shipped beats, shortest first (ties: run name), each with its case stem;
    "stand_in": why, for the route}. The route (never shipped) is the route run's stand-in stops at the shortest
    shipped beat of any kind. A kind with no shipped beat and no stand-in is left out."""
    if "cases" in _cache:
        return _cache["cases"]
    rows = shipped_beats(dev)
    out: dict[str, dict[str, Any]] = {}
    for name, kind in BEAT_KINDS.items():
        mine = sorted((r for r in rows if r["kind"] == kind), key=lambda r: (r["clip_dur"], r["run"], r["index"]))
        if mine:
            out[name] = {"candidates": [dict(r, shipped=len(mine), stand_in=None, stem=f"{name}__{r['run'][4:]}__916")
                                        for r in mine], "stand_in": None}
    if "route" not in out and rows:
        rr = route_run(dev)
        if rr is not None:
            least = min(rows, key=lambda r: (r["clip_dur"], r["run"], r["index"]))
            why = (f"no dev run shipped a route graphic: the route board case's stand-in stops (render_surfaces.py) on "
                   f"{rr.name}, cut at the shortest shipped graphic beat of any kind ({least['kind']}, {least['run']} "
                   f"beat {least['index'] + 1}, {least['clip_dur']:.3f} s)")
            out["route"] = {"candidates": [dict(least, kind="route", run=rr.name, beat_run=least["run"],
                                                shipped=0, stand_in=why,
                                                stem=f"route__{rr.name[4:]}_new_stops__916")], "stand_in": why}
    _cache["cases"] = out
    return out


# ---------------------------------------------------------------------------------------------- draw, cut, encode
def _route_frames(run: Path, size: tuple[int, int], work: Path) -> list:
    from src import graphics
    from src.art_direction import use_palette
    from src.photo_grade import using
    p = json.loads((run / "verified_script.json").read_text(encoding="utf-8"))
    pal = run / "palette.json"
    use_palette(json.loads(pal.read_text(encoding="utf-8")) if pal.is_file() else None)
    frames: list = []
    real = graphics._encode

    def keep(fr, out, *_a, **_k):
        frames.extend(im.convert("RGB") for im in fr)
        return Path(out)
    graphics._encode = keep
    from src.refusal import collecting
    try:   # the omission ledger open round the draw, as graphics.make_all and render_surfaces.py's jobs open it
        with collecting(), using(0.0):
            graphics.render_route(ROUTE_STOPS, Path(work) / f"beat_route_{run.name}.mp4", width=size[0],
                                  height=size[1], narration=p.get("narration_script") or "")
    finally:
        graphics._encode = real
        use_palette(None)
    return frames


def _mad(frames: list) -> list[float]:
    import numpy as np
    out, prev = [], None
    for im in frames:
        a = np.asarray(im.resize((im.width // 4, im.height // 4)), np.float32)
        out.append(float(np.abs(a - prev).mean()) if prev is not None else 0.0)
        prev = a
    return out


def unfinished_px(frames: list) -> list[int]:
    """Per renderer frame, the pixels (half resolution) still differing from its last frame by more than DONE_STEP:
    a small late element (a scale bar's label, a plate) counts, which a mean frame-to-frame step hides."""
    import numpy as np
    last = np.asarray(frames[-1].resize((frames[-1].width // 2, frames[-1].height // 2)), np.int16)
    return [int((np.abs(np.asarray(im.resize((im.width // 2, im.height // 2)), np.int16) - last).max(axis=2)
                 > DONE_STEP).sum()) for im in frames]


def at_rest(unfinished: list[int]) -> int | None:
    """The first renderer frame from which the drawing is complete: it and every later frame match the renderer's
    last frame (no pixel past DONE_STEP). None for a drawing that never holds its last frame (it moves to the end)."""
    for i in range(len(unfinished)):
        if all(v == 0 for v in unfinished[i:]):
            return i if i < len(unfinished) - 1 else None
    return None


def drawn_path(name: str, run: Path, work: Path) -> Path:
    """Where the draw's clip (and so its graphic_timing record, <clip>.timing.json) is written."""
    if name == "route":
        return Path(work) / f"beat_route_{run.name}.mp4"
    return Path(work) / f"ground_{BEAT_KINDS[name]}_{run.name}.mp4"


def _draw_one(case: dict[str, Any], name: str, work: Path, dev: Path, clock: tuple[float, float] = (1.0, 0.0),
              plan: Any = None):
    """(frames, the renderer's timing record or None), as main.py's graphics.draw_for_beats draws it: `plan` (a
    beat_cues.Plan), for its beat; else as designed, `clock` (speed, settle_s) under graphics.built_at."""
    import board_evidence as be

    from src import beat_cues, graphic_timing, graphics
    run = Path(dev) / "output" / case["run"]
    Path(work).mkdir(parents=True, exist_ok=True)
    side = Path(str(drawn_path(name, run, work)) + graphic_timing.TIMING_SIDECAR)
    side.unlink(missing_ok=True)   # never a previous draw's record
    surface = f"beat_{case['stem']} (row 12)"
    with graphics.built_at(*clock), beat_cues.drawing(plan):
        if name == "route":
            frames = be.guarded(surface, _route_frames, run, (1080, 1920), Path(work))
        else:
            frames = be.guarded(surface, be.current_graphic, run, BEAT_KINDS[name], (1080, 1920), Path(work))
    return frames, graphic_timing.read(drawn_path(name, run, work))


def draw_beat(clips: Path, work: Path, dev: Path, name: str) -> dict[str, Any]:
    """One beat case: the kind's shortest shipped beat whose graphic this tree draws (at most TRIES, each refusal
    recorded in the refusal table), re-drawn, cut as the composer cuts it, encoded by the delivery encoder into
    <clips>/beat_<stem>.mp4. {clip, record, rest (the renderer's last frame), seconds}; clip None with the reason in
    record["refused"] when the composer's rule changed or every try was refused."""
    import board_motion as bm
    from src import graphics
    t0 = time.perf_counter()
    cands = beat_cases(Path(dev))[name]["candidates"]
    keys = ("kind", "run", "index", "beat_s", "clip_dur", "line", "source", "shipped", "stand_in", "stem")
    check_rule()   # a changed rule is a board error, never a refusal row
    import board_evidence as be
    refused, frames, timing, case = [], None, None, cands[0]
    for case in cands[:TRIES]:
        n_ref = len(be.REFUSED)
        frames, timing = _draw_one(case, name, Path(work), Path(dev))
        if frames:
            break
        refused.append(f"{case['run']} beat {case['index'] + 1}"
                       + ("" if len(be.REFUSED) > n_ref else " (drew nothing, no refusal recorded)"))
    rec = {k: case[k] for k in keys}
    rec["refused_tries"] = refused   # shorter shipped beats of this kind this tree's renderer refused or left empty
    if not frames:
        why = f"this tree's renderer refused every try ({', '.join(refused)})"
        return {"clip": None, "record": dict(rec, refused=why),
                "rest": None, "seconds": time.perf_counter() - t0}
    # the beat as this tree plans it (FX-MOTION: a graphic too short to read gets a later cut) and fits the clip to it
    from src import graphic_timing
    beat_run = Path(dev) / "output" / case.get("beat_run", case["run"])
    plan_dir = Path(work) / f"plan_{case['stem']}"
    plan_dir.mkdir(parents=True, exist_ok=True)
    plan_clip = plan_dir / f"graphic_{BEAT_KINDS[name]}.mp4"   # the planner reads graphic_* scenes' records
    side = Path(str(plan_clip) + graphic_timing.TIMING_SIDECAR)
    side.unlink(missing_ok=True)
    if timing is not None:
        side.write_text(json.dumps(timing), encoding="utf-8", newline="\n")
    from src.lineage import sidecar
    declared = Path(dev) / "output" / case["run"] / "graphics" / f"graphic_{BEAT_KINDS[name]}.mp4.lineage.json"
    sidecar(plan_clip).unlink(missing_ok=True)
    if name != "route" and declared.is_file():      # what it was drawn from: the planner cues it by its own words
        sidecar(plan_clip).write_bytes(declared.read_bytes())
    plan = replan(beat_run, case["index"], plan_clip)
    fitted = graphic_timing.fit(timing, plan["clip_dur"] + graphic_timing.FRAME_TOLERANCE_S)   # as the composer fits
    speed, settle = float(fitted.get("speed") or 1.0), float((timing or {}).get("settle_s") or 0.0)
    drawn, drawn_note, cues = 1.0, None, plan.pop("cues")
    if cues is not None:     # drawn for its beat: at its length, each figure on its word (draw_for_beats)
        own, own_timing = _draw_one(case, name, Path(work), Path(dev), plan=cues)
        if own:
            frames, timing = own, own_timing
            fitted = graphic_timing.fit(timing, plan["clip_dur"] + graphic_timing.FRAME_TOLERANCE_S)
            drawn_note = "graphics.draw_for_beats: drawn for its beat, each figure on its word"
        else:
            drawn_note = "the draw for its beat drew nothing: the clip as designed is cut, as production ships it"
    elif speed > 1.0 + 1e-9:   # the beat cannot carry it: as designed at the speed its reading needs
        fast, _t = _draw_one(case, name, Path(work), Path(dev), (speed, settle))
        if fast:
            frames, drawn = fast, speed
        else:   # FX-INTEG review F6: production keeps the x1 clip and logs; so does the board, labelled so
            drawn_note = f"the x{speed:.2f} draw drew nothing: the clip as drawn (x1) is cut, as production ships it"
    mad = _mad(frames)
    left = unfinished_px(frames)
    rest = at_rest(left)
    shown = composer_cut(frames, plan["clip_dur"])
    left_shown = unfinished_px([*shown, frames[-1]])[:-1]
    clip = bm.encode(shown, Path(clips) / f"beat_{case['stem']}.mp4", (1080, 1920))
    clip["encoder"] = "composer cut (board_beats.composer_cut) + the delivery encoder: " + clip["encoder"]
    idx = composer_indices(len(frames), plan["clip_dur"])
    rest_t = None if rest is None else rest / FPS
    rec.update(planned_beat_s=plan["planned_s"], beat_s=plan["beat_s"], clip_dur=plan["clip_dur"],
               moves=plan["moves"], timing=fitted, has_timing_record=timing is not None,
               renderer_frames=len(frames), renderer_seconds=round(len(frames) / FPS, 3), drawn_speed=drawn,
               drawn_note=drawn_note,
               clip_seconds_constant=getattr(graphics, "CLIP_SECONDS", None), shown_frames=len(shown),
               shown_share=round((max(idx) + 1) / len(frames), 3), renderer_mad=[round(v, 3) for v in mad],
               renderer_at_rest=rest, rest_shown_s=None if rest_t is None else round(rest_t, 3),
               rest_shown=None if rest_t is None else rest_t < plan["clip_dur"] - 1e-6,
               unfinished_at_cut=left_shown[-1])
    return {"clip": clip, "record": rec, "rest": frames[-1], "seconds": time.perf_counter() - t0}


def beat_sequences(clips: Path, work: Path, dev: Path) -> dict[str, Any]:
    """name -> Seq of every beat case (drawn by a worker when prefetched), or {"refused": why} for a refused one."""
    if "seqs" in _cache:
        return _cache["seqs"]
    import board_evidence as be
    import board_motion as bm
    out: dict[str, Any] = {}
    for name in beat_cases(Path(dev)):
        got = be.replay(PREFETCH.pop(name)) if name in PREFETCH else draw_beat(clips, work, dev, name)
        if got["clip"] is None:
            out[name] = {"refused": got["record"].get("refused"), "record": got["record"]}
            continue
        n = got["clip"]["frames"]
        keys = set(range(0, n, 6)) | {n - 1}
        seq = bm.Seq(f"beat_{got['record']['stem']}", got["clip"], (1080, 1920), None,
                     keep=lambda i, keys=keys: i in keys)
        seq.record, seq.rest, seq.seconds = got["record"], got["rest"], round(got["seconds"], 1)
        seq.case = name
        out[name] = seq
    _cache["seqs"] = out
    return out


def shipped(r: dict[str, Any]) -> bool:
    """True only when the beat comes from the run's own beat record (beat_coverage.json): the master that run
    delivered was cut on it by today's rule. A re-derived beat is a real planned beat, not a shipped cut."""
    return str(r.get("source", "")).startswith("beat_coverage.json")


def beat_word(r: dict[str, Any]) -> str:
    return "real shipped beat" if shipped(r) else "real planned beat"


def _timing_txt(r: dict[str, Any]) -> str:
    tm = r.get("timing") or {}
    if not r.get("has_timing_record"):
        return "no timing record: played as drawn"
    if tm.get("decision") == "as designed":
        return "played as designed"
    return (f"{tm.get('decision')}: build x{float(tm.get('speed') or 1):.2f} (settle {tm.get('settle_s')} s), reading "
            f"ends {tm.get('reading_end_s')} s, hold {tm.get('hold_s')} s"
            + (f", {tm.get('short_s')} s short" if tm.get("decision") == "short" else ""))


def _moved_txt(r: dict[str, Any]) -> str:
    planned, fitted = r.get("planned_beat_s"), r.get("beat_s")
    if planned is None or fitted is None or abs(float(fitted) - float(planned)) < 1e-3:
        return "cut kept"
    return f"cut moved {float(fitted) - float(planned):+.3f} s (planned {planned} s -> {fitted} s)"


def beat_label(seq) -> str:
    r = seq.record
    head = f"STAND-IN: {r['stand_in']}; " if r.get("stand_in") else ""
    rest_t = r.get("rest_shown_s")
    rest_txt = (f"the drawing completes at {rest_t:.2f} s on the delivered clock, " + (
                "inside the beat" if r.get("rest_shown")
                else f"AFTER the cut: never seen ({r.get('unfinished_at_cut')} px unfinished at the cut)")
                if rest_t is not None else "the drawing moves to its last frame")
    return (f"{head}{r['kind']} on {r['run']}'s {beat_word(r)} {r['index'] + 1} ({_moved_txt(r)}; "
            f"{r['clip_dur']:.3f} s shown; {_timing_txt(r)}; {rest_txt}); this tree's renderer, planner "
            "(fit_graphic_beats, fit_holds) and this tree's composer rule (graphic_timing.fit), production encode")


def beat_timing(seq) -> list[tuple]:
    r = seq.record
    tm = r.get("timing") or {}
    rows: list[tuple] = [("what", "frame", "time (s)", "source")]
    rows.append(("beat (planned)", "-", f"{float(r.get('planned_beat_s', r['beat_s'])):.3f}",
                 f"{r['run']} beat {r['index'] + 1}: {r['source']}"))
    rows.append(("beat (fitted by this tree's planner)", "-", f"{float(r['beat_s']):.3f}",
                 _moved_txt(r) + " (scene_planner.fit_graphic_beats, then fit_holds)"))
    for m in r.get("moves") or []:
        rows.append(("planner move", "-", "-", json.dumps(m, default=str)[:200]))
    rows.append(("beat line", "-", "-", r["line"][:120]))
    rows.append(("beat kind", "-", "-", beat_word(r) + (" (its master was cut on it)" if shipped(r) else
                 " (re-derived; the run's master was cut by the retired crossfade rule)")))
    rows.append(("cut by this tree's composer", r["shown_frames"], f"{r['clip_dur']:.3f}",
                 "compose_video clip_durs (frame grid); its filter chain run on an index clip (composer_indices); "
                 "drawn for its beat, or as designed at the speed its reading needs (graphics.draw_for_beats)"))
    rows.append(("composer decision", "-", "-", _timing_txt(r) + " (graphic_timing.fit on the renderer's record)"))
    rows.append(("drawn at", "-", f"x{float(r.get('drawn_speed') or 1.0):.2f}",
                 r.get("drawn_note") or "graphics.built_at, as draw_for_beats draws what its beat cannot carry"))
    for k in ("speed", "settle_s", "reading_end_s", "hold_s", "short_s"):
        if k in tm:
            rows.append((f"  {k}", "-", str(tm[k]), "graphic_timing.fit"))
    rows.append(("renderer clip", r["renderer_frames"], f"{r['renderer_seconds']:.3f}",
                 f"graphics.CLIP_SECONDS {r['clip_seconds_constant']}"))
    rows.append(("share of the choreography shown", "-", f"{r['shown_share']:.3f}",
                 "last source frame shown / renderer frames"))
    rest = r.get("renderer_at_rest")
    rows.append(("unfinished pixels on the last shown frame", "-", "-",
                 f"{r.get('unfinished_at_cut')} px (half res) differ from the renderer's last frame by > {DONE_STEP}"))
    rows.append(("drawing complete (drawn clock = delivered)", "-" if rest is None else rest,
                 "-" if rest is None else f"{rest / FPS:.3f}", "it and every later renderer frame = the last"))
    rows.append(("drawing complete (delivered clock)", "-", "-" if r.get("rest_shown_s") is None
                 else f"{float(r['rest_shown_s']):.3f}",
                 "inside the beat" if r.get("rest_shown") else "after the cut (not shown)"))
    rows.append(("graphic beats of this kind in the dev masters", r["shipped"], "-",
                 "the case: the shortest this tree draws"))
    for tried in r.get("refused_tries") or []:
        rows.append(("shorter beat not drawn by this tree", "-", "-", tried))
    if r.get("stand_in"):
        rows.append(("STAND-IN", "-", "-", r["stand_in"]))
    rows.append(("clip", f"{seq.n} decoded frames", f"{seq.n / FPS:.3f}", seq.clip["encoder"]))
    return rows


def beat_curves(seq):
    """The renderer's whole choreography (frame-to-frame MAD of its drawn frames) on the DELIVERED clock (its build
    retimed as the composer plays it) against the cut clip's decoded MAD, the cut and when the drawing completes."""
    import board_motion as bm
    r = seq.record
    tm = r.get("timing") or {}
    speed, settle = float(tm.get("speed") or 1.0), float(tm.get("settle_s") or 0.0)
    full = r.get("renderer_mad") or []
    top = max([*full, *seq.mad, 1.0])
    series = {"renderer MAD (drawn at the fitted speed)": ([i / FPS for i in range(len(full))],
                                               [v / top for v in full]),
              "cut clip MAD (decoded)": ([i / FPS for i in range(seq.n)], [v / top for v in seq.mad])}
    marks = {"beat cut": r["clip_dur"]}
    if r.get("rest_shown_s") is not None:
        marks["drawing complete"] = float(r["rest_shown_s"])
    if speed > 1.0 + 1e-9:
        marks["build ends"] = settle / speed
    stand = "STAND-IN route: " if r.get("stand_in") else ""
    return bm.plot(series, f"{stand}{r['kind']} beat ({r['run']} beat {r['index'] + 1}, {_timing_txt(r)}): the "
                   "choreography against the cut", f"MAD / {top:.1f}", (0, 1.05), marks=marks)
