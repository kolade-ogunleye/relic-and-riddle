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


# the composer's graphic branch as this cut reproduces it: the clip read for its beat, its last frame held, trimmed
COMPOSER_MARKS = ('input_args += ["-t", f"{clip_dur:.3f}", "-i", str(item)]', "tpad=stop_mode=clone:stop=-1",
                  "trim=duration={clip_dur:.9f}", "clip_durs = [end - start for start, end in zip(starts, ends)]")


def composer_rule() -> str | None:
    """None when this tree's compose_video still fits a graphic clip to its beat as composer_cut does (read from its
    source), else what changed: the board then refuses the beat cases rather than show a rule production dropped."""
    from src.video_composer import VideoComposer
    src = inspect.getsource(VideoComposer.compose_video)
    missing = [m for m in COMPOSER_MARKS if m not in src]
    if missing:
        return ("compose_video no longer fits a graphic clip by read-for-the-beat, hold, trim (missing: "
                + "; ".join(missing) + "): update board_beats.composer_cut to this tree's rule")
    return None


def composer_cut(frames: list, clip_dur: float) -> list:
    """The frames a viewer sees on the beat: the first round(clip_dur * FPS), the last held when the drawing is
    shorter than the beat (compose_video's -t / tpad clone / trim)."""
    n = round(clip_dur * FPS)
    return [frames[min(i, len(frames) - 1)] for i in range(n)]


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
    return {"run": run.name, "scenes": scenes, "seconds": seconds, "lines": lines, "source": source,
            "clip_durs": composer_clip_durs(seconds, total)}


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
            out["route"] = {"candidates": [dict(least, kind="route", run=rr.name, shipped=0, stand_in=why,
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


def _draw_one(case: dict[str, Any], name: str, work: Path, dev: Path):
    import board_evidence as be
    run = Path(dev) / "output" / case["run"]
    Path(work).mkdir(parents=True, exist_ok=True)
    surface = f"beat_{case['stem']} (row 12)"
    if name == "route":
        return be.guarded(surface, _route_frames, run, (1080, 1920), Path(work))
    return be.guarded(surface, be.current_graphic, run, BEAT_KINDS[name], (1080, 1920), Path(work))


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
    why = composer_rule()
    if why:
        return {"clip": None, "record": dict({k: cands[0][k] for k in keys}, refused=why), "rest": None,
                "seconds": time.perf_counter() - t0}
    import board_evidence as be
    refused, frames, case = [], None, cands[0]
    for case in cands[:TRIES]:
        n_ref = len(be.REFUSED)
        frames = _draw_one(case, name, Path(work), Path(dev))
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
    mad = _mad(frames)
    left = unfinished_px(frames)
    rest = at_rest(left)
    shown = composer_cut(frames, case["clip_dur"])
    clip = bm.encode(shown, Path(clips) / f"beat_{case['stem']}.mp4", (1080, 1920))
    clip["encoder"] = "composer cut (board_beats.composer_cut) + the delivery encoder: " + clip["encoder"]
    rec.update(renderer_frames=len(frames), renderer_seconds=round(len(frames) / FPS, 3),
               clip_seconds_constant=getattr(graphics, "CLIP_SECONDS", None), shown_frames=len(shown),
               shown_share=round(min(len(shown), len(frames)) / len(frames), 3),
               renderer_mad=[round(v, 3) for v in mad],
               renderer_at_rest=rest, rest_shown=None if rest is None else rest < len(shown),
               unfinished_at_cut=left[min(len(shown), len(frames)) - 1])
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


def beat_label(seq) -> str:
    r = seq.record
    head = f"STAND-IN: {r['stand_in']}; " if r.get("stand_in") else ""
    rest = r.get("renderer_at_rest")
    rest_txt = (f"the drawing completes at {rest / FPS:.2f} s, " + ("inside the beat" if r.get("rest_shown")
                else f"AFTER the cut: never seen ({r.get('unfinished_at_cut')} px unfinished at the cut)")
                if rest is not None else "the drawing moves to its last frame")
    return (f"{head}{r['kind']} on {r['run']}'s {beat_word(r)} {r['index'] + 1} ({r['clip_dur']:.3f} s shown of the "
            f"renderer's {r['renderer_seconds']:.2f} s; {rest_txt}); this tree's renderer, cut by this tree's composer "
            "rule, production encode")


def beat_timing(seq) -> list[tuple]:
    r = seq.record
    rows: list[tuple] = [("what", "frame", "time (s)", "source")]
    rows.append(("beat (planned)", "-", f"{r['beat_s']:.3f}", f"{r['run']} beat {r['index'] + 1}: {r['source']}"))
    rows.append(("beat line", "-", "-", r["line"][:120]))
    rows.append(("beat kind", "-", "-", beat_word(r) + (" (its master was cut on it)" if shipped(r) else
                 " (re-derived; the run's master was cut by the retired crossfade rule)")))
    rows.append(("cut by this tree's composer", r["shown_frames"], f"{r['clip_dur']:.3f}",
                 "compose_video clip_durs (frame grid), -t / tpad clone / trim (board_beats.composer_cut)"))
    rows.append(("renderer clip", r["renderer_frames"], f"{r['renderer_seconds']:.3f}",
                 f"graphics.CLIP_SECONDS {r['clip_seconds_constant']}"))
    rows.append(("share of the choreography shown", "-", f"{r['shown_share']:.3f}", "shown frames / renderer frames"))
    rest = r.get("renderer_at_rest")
    rows.append(("unfinished pixels on the last shown frame", "-", "-",
                 f"{r.get('unfinished_at_cut')} px (half res) differ from the renderer's last frame by > {DONE_STEP}"))
    rows.append(("drawing complete (it and every later frame = the last)", "-" if rest is None else rest,
                 "-" if rest is None else f"{rest / FPS:.3f}",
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
    """The renderer's whole choreography (frame-to-frame MAD of its drawn frames) against the cut clip's decoded
    MAD, the cut and the frame the drawing comes to rest on, on real time."""
    import board_motion as bm
    r = seq.record
    full = r.get("renderer_mad") or []
    top = max([*full, *seq.mad, 1.0])
    series = {"renderer MAD (whole clip)": ([i / FPS for i in range(len(full))],
                                                                   [v / top for v in full]),
              "cut clip MAD (decoded)": ([i / FPS for i in range(seq.n)], [v / top for v in seq.mad])}
    marks = {"beat cut": r["clip_dur"]}
    if r.get("renderer_at_rest") is not None:
        marks["drawing complete"] = r["renderer_at_rest"] / FPS
    stand = "STAND-IN route: " if r.get("stand_in") else ""
    return bm.plot(series, f"{stand}{r['kind']} beat ({r['run']} beat {r['index'] + 1}): the choreography against "
                   "the cut",
                   f"MAD / {top:.1f}", (0, 1.05), marks=marks)
