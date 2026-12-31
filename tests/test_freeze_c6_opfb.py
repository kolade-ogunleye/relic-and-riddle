"""Freeze cycle 6, stream opfb (operator feedback on dev run roman_self_healing_concrete_1795857682, 2026-11-28).

F4: the loop bridge holds the LAST body frame. With the default constant-rate sync, an image output fed a window
that starts late in the programme was padded from t=0 with copies of the window's first frame and stopped by
`-frames:v 1000` after 33.3 s of them, so on any Reel narrated longer than that the bridge held the window's first
frame (the Roman run: body frame 1451 of 1456, a 12.4 step at the hand-over against ~4 of normal motion).
"""
from __future__ import annotations

import inspect
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import video_composer
from tests.stand_ins import fixed_beats


# freeze cycle 8 (captype, operator decision 2026-12-01): the 9:16 / 16:9 bursts are built phrases first
# (src/caption_construct.py); tests marked cycle7_captions pin the cycle 1-7 builder, kept as the measured
# alternative (CAPTION_PHRASE_FIRST False), and run against it unchanged (tests/conftest.py cycle7_captions).


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        pytest.skip("FFmpeg is required")
    return exe


@pytest.mark.parametrize("vo_dur", [4.0, 40.0], ids=["short programme", "longer than 1000 frames"])
def test_the_held_frame_is_the_last_frame_of_the_body(tmp_path, vo_dur):
    """The composer's own graph shape (split, a trimmed window on the card branch, the body output cut by -t and a
    longer audio output), at a size a test can afford; the held file must equal the body's last frame."""
    ff = _ffmpeg()
    body, last, audio = tmp_path / "body.mkv", tmp_path / "last.png", tmp_path / "a.wav"
    graph = (f"[0:v]format=yuv420p,split[v_graded][v_card_src];[v_graded]null[v_final];"
             f"[v_card_src]trim=start={vo_dur - 0.2:.3f}:end={vo_dur:.3f},format=rgb24[v_last];[1:a]anull[a_final]")
    subprocess.run([ff, "-y", "-hide_banner", "-v", "error",
                    "-f", "lavfi", "-i", f"testsrc2=s=96x64:r=30:d={vo_dur + 1}",
                    "-f", "lavfi", "-i", f"sine=d={vo_dur + 1}", "-filter_complex", graph,
                    "-map", "[v_final]", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", "-r", "30",
                    "-t", f"{vo_dur:.3f}", str(body),
                    *video_composer.held_frame_output("[v_last]", last),
                    "-map", "[a_final]", "-c:a", "pcm_s16le", "-t", f"{vo_dur + 1:.3f}", str(audio)],
                   check=True, capture_output=True, timeout=300)
    frames = tmp_path / "f"
    frames.mkdir()
    subprocess.run([ff, "-y", "-v", "error", "-i", str(body), "-vf", f"select=gte(n\\,{round(vo_dur * 30) - 6})",
                    "-fps_mode", "passthrough", str(frames / "%02d.png")], check=True, capture_output=True, timeout=300)
    tail = sorted(frames.glob("*.png"))
    held = np.asarray(Image.open(last).convert("RGB"), np.float32)
    mad = [float(np.abs(np.asarray(Image.open(p).convert("RGB"), np.float32) - held).mean()) for p in tail]
    assert len(mad) == 6 and min(range(6), key=lambda k: mad[k]) == 5, mad   # the last body frame, not N-5
    assert mad[-1] < 0.6 * min(mad[:-1]), mad                               # by a clear margin


def test_the_bridge_reads_its_held_frame_through_that_output():
    src = inspect.getsource(video_composer.VideoComposer._render_with_loop_bridge)
    assert 'held_frame_output("[v_last]", last)' in src
    args = video_composer.held_frame_output("[v_last]", Path("x.png"))
    assert args[args.index("-fps_mode") + 1] == "passthrough" and "-frames:v" not in args


# ------------------------------------------------------------------------------------------------ F3 curated footage
def _plan_fixture(tmp_path, monkeypatch, picks, notes, n_clips=1):
    import json

    from src import scene_planner
    from src.models import ScenePlan
    stills = []
    for k in range(3):
        p = tmp_path / f"s{k}.jpg"
        Image.new("RGB", (10, 10), (k * 40, 0, 0)).save(p)
        stills.append(p)
    clips = []
    for k in range(n_clips):
        c = tmp_path / f"footage_{k + 1:02d}.mp4"
        c.write_bytes(b"0")
        Image.new("RGB", (10, 10)).save(c.with_suffix(".jpg"))
        c.with_suffix(".json").write_text(json.dumps({"place_specific": True, "license": "Public domain"}),
                                          encoding="utf-8")
        clips.append(c)
    beats = [{"start": i * 3.0, "end": (i + 1) * 3.0, "text": t}
             for i, t in enumerate(("Why does Roman concrete endure", "At the Pantheon in Rome",
                                    "The volcanic ash reacts with seawater", "Two thousand years later"))]
    monkeypatch.setattr(scene_planner, "claude_available", lambda: True)
    monkeypatch.setattr(scene_planner.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(scene_planner, "structured_call", lambda *a, **k: ScenePlan(images=picks, notes=notes))
    chosen, durations, got_notes = scene_planner.plan_scenes(beats, stills + clips)
    credits = [{"file": str(c), "id": "PompeiiAndVesuvius", "title": "Pompeii And Vesuvius", "duration": 505.7,
                "place_specific": True, "description": "An actual eruption of Mt Vesuvius and the ruins of Pompeii"}
               for c in clips]
    return beats, chosen, credits, scene_planner.last_footage_trace()


def test_a_clip_the_planner_did_not_place_says_so_with_the_mechanical_reason(tmp_path, monkeypatch):
    from src import footage
    monkeypatch.setattr(footage, "probe", lambda p: {"width": 640, "height": 480, "duration": 8.4})
    beats, chosen, credits, trace = _plan_fixture(tmp_path, monkeypatch, [1, 2, 3, 1], "Opened on the dome.")
    assert trace["offered"] == [credits[0]["file"]] and trace["image"][credits[0]["file"]] == 4
    assert trace["planned"] is True and not trace["picked"]
    recs = footage.unused_records(credits, chosen, beats, trace)
    assert len(recs) == 1
    r = recs[0]
    assert (r["id"], r["title"], r["clip_s"], r["source_duration_s"], r["place_specific"], r["offered"]) == (
        "PompeiiAndVesuvius", "Pompeii And Vesuvius", 8.4, 505.7, True, True)
    assert r["reason"].startswith("the planner returned no placement for it")
    assert "no beat's line shares a word with its own record" in r["reason"]   # no beat says Vesuvius or Pompeii
    assert "planner_said" not in r
    note = footage.unused_note(recs)
    assert note.startswith("🎥 Curated clip(s) not used: Pompeii And Vesuvius (PompeiiAndVesuvius, 8.4 s)")


def test_the_planners_own_words_about_the_clip_are_carried(tmp_path, monkeypatch):
    from src import footage
    monkeypatch.setattr(footage, "probe", lambda p: {"duration": 8.4})
    notes = "Opened on the dome. Skipped Image 4, the Vesuvius film, since no line is about Pompeii."
    beats, chosen, credits, trace = _plan_fixture(tmp_path, monkeypatch, [1, 2, 3, 1], notes)
    r = footage.unused_records(credits, chosen, beats, trace)[0]
    assert r["planner_said"] == ["Skipped Image 4, the Vesuvius film, since no line is about Pompeii."]
    assert r["reason"].startswith("the planner's notes: Skipped Image 4")


def test_a_clip_placed_then_replaced_by_a_rule_names_the_rule(tmp_path, monkeypatch):
    from src import footage
    monkeypatch.setattr(footage, "probe", lambda p: {"duration": 8.4})
    # the planner opens on the clip: the opening shot is a photograph, so the rule replaces it there
    beats, chosen, credits, trace = _plan_fixture(tmp_path, monkeypatch, [4, 1, 2, 3], "n")
    assert trace["picked"] == {credits[0]["file"]: [1]}
    assert trace["replaced"] == [{"file": credits[0]["file"], "beat": 1, "step": "the opening shot is a photograph"}]
    r = footage.unused_records(credits, chosen, beats, trace)[0]
    assert r["reason"] == ("the planner placed it on beat 1; a later rule replaced it there: the opening shot is a "
                           "photograph")


def test_a_placed_clip_has_no_record_and_the_trace_does_not_change_the_plan(tmp_path, monkeypatch):
    from src import footage
    monkeypatch.setattr(footage, "probe", lambda p: {"duration": 8.4})
    beats, chosen, credits, trace = _plan_fixture(tmp_path, monkeypatch, [1, 4, 2, 3], "n")
    assert Path(credits[0]["file"]) in [Path(c) for c in chosen]
    assert footage.unused_records(credits, chosen, beats, trace) == [] and footage.unused_note([]) == ""


# ------------------------------------------------------------------------------------------------ F5 remedy records
def _corpus_c6():
    import importlib.util
    path = Path(__file__).resolve().parents[1] / "docs/reviews/freeze-system-2026-11-15/corpus/captions_c6.py"
    spec = importlib.util.spec_from_file_location("captions_c6", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _caption_cases():
    import json
    root = Path(__file__).resolve().parent
    roman = json.loads((root / "fixtures/opfb_c6/roman_caption_words.json").read_text(encoding="utf-8"))
    amber = json.loads((root / "fixtures/text_c5/amber_caption_words.json").read_text(encoding="utf-8"))
    return {"roman": (roman["words"], roman["emphasis_words"],
                      video_composer.caption_cut_times(roman["scene_durations"])),
            "amber": (amber["words"], amber["emphasis_words"], None)}


@pytest.mark.parametrize("case", ["roman", "amber"])
@pytest.mark.cycle7_captions
def test_every_remedy_record_names_its_bursts_as_drawn(tmp_path, case):
    """Audit item 17 (dev run c6): the re-cut record at 13.79 s named a cut a later pass changed. Every remedy record
    (re-cut, height run, strand remedy, forced split, kept short, one rung under, two-line, forced break) must be a
    burst as the .ass draws it, read back by the corpus's own parser and judge."""
    c6 = _corpus_c6()
    words, emph, cuts = _caption_cases()[case]
    ass = tmp_path / "c.ass"
    comp = video_composer.VideoComposer()
    comp.build_subtitles([dict(w) for w in words], ass, emphasis=emph,
                         first_frame_whole=video_composer.CAPTION_FIRST_FRAME_WHOLE_S,
                         **({"cuts": cuts} if cuts else {}))
    cap = c6._parse(ass.read_text(encoding="utf-8"), words, video_composer._col_emphasis().upper())
    rate = comp.last_reading_rate
    assert cap["words_matched"] == cap["n_words"]
    assert c6.remedy_mismatches(cap["bursts"], rate) == []
    assert [e for e in rate["recut"] if isinstance(e.get("recut") or e.get("height_run"), str)]   # not vacuous
    if case == "roman":   # the audited record: the bursts the master draws, the pass's own cut kept beside it
        rec = next(e for e in rate["recut"] if e.get("at") == 13.79 and "recut" in e)
        assert rec["recut"] == "Ancient aqueducts / continue | to deliver water / today,"
        assert rec["recut_pass"] == "Ancient aqueducts | continue to deliver / water today,"
        assert rec["redrawn"] == video_composer.REMEDY_REDRAWN


def test_rewriting_the_records_changes_no_drawn_caption(tmp_path, monkeypatch):
    words, emph, cuts = _caption_cases()["roman"]
    out = {}
    for name, fn in (("fixed", video_composer.final_remedy_records), ("off", lambda rates, *a, **k: rates)):
        monkeypatch.setattr(video_composer, "final_remedy_records", fn)
        ass = tmp_path / f"{name}.ass"
        video_composer.VideoComposer().build_subtitles([dict(w) for w in words], ass, emphasis=emph,
                                                       first_frame_whole=video_composer.CAPTION_FIRST_FRAME_WHOLE_S,
                                                       cuts=cuts)
        out[name] = ass.read_bytes()
    assert out["fixed"] == out["off"]


# ------------------------------------------------------------------------------------------------ F6 ledger truth
def test_a_replanned_attempts_picture_findings_are_closed_and_the_shipped_ones_filed(db, tmp_path):
    """Dev run c6 findings 178/179 described attempt 1's pictures (beat 4 "related photo beat02_1 shown") while the
    master shipped attempt 3's (gap04_3): a re-plan supersedes the earlier plan's picture findings; the shipped
    plan files its own (a defect it keeps is filed again)."""
    import json

    from src import improve
    run, topic = "opfb_f6", db.list_all_topics()[0]["id"]
    db.create_run(run, topic)
    from src.run_cost import run_context
    improve.collect_run(db, "flush", None)                     # an empty buffer to start from
    with run_context(run):   # the run's stages note under it (QF-186)
        improve.note("video.picture_relevance", "beat 4: 'Ancient aqueducts': no licensed photo shows it (attempt 1)",
                     source="picture_fit")
        improve.note("script.other", "Title is 63 characters; max 60.", source="structure")
        assert improve.supersede("picture_fit", "the pictures were planned again") == 1
        improve.note("video.picture_relevance", "beat 9: 'later': no licensed photo shows it (attempt 2)",
                     source="picture_fit")
    improve.collect_run(db, run, tmp_path, {})
    with db._conn() as conn:
        rows = [r[0] for r in conn.execute("SELECT detail FROM findings WHERE run_id = ?", (run,))]
    assert any("attempt 2" in r for r in rows) and not any("attempt 1" in r for r in rows)
    assert any(r.startswith("Title is 63") for r in rows)       # another source is never superseded
    closed = json.loads((tmp_path / improve.SUPERSEDED_FILE).read_text(encoding="utf-8"))
    assert [c["detail"] for c in closed] == ["beat 4: 'Ancient aqueducts': no licensed photo shows it (attempt 1)"]
    assert closed[0]["superseded"] == "the pictures were planned again"


def test_the_title_finding_names_the_string_it_counted(curated_payload):
    from src import script_engine
    from src.models import ScriptPackage
    title = "Rome's Concrete Mystery: Why Roman Structures Endure Forever 🏛️"
    pkg = ScriptPackage.model_validate(dict(curated_payload, title=title))
    msg = next(p for p in script_engine.validate_structure(pkg) if p.startswith("Title is"))
    assert msg == (f"Title is {len(title)} characters; max 60 (counted: {title!r}, {len(title)} code points).")


# ------------------------------------------------------------------------------------------------ F2 dry-run carousel
def _carousel_run(tmp_path, curated_payload):
    from src import carousel_lazy
    run = tmp_path / "run"
    photos = []
    for k in range(2):
        p = run / "photos" / f"p{k}.jpg"
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 80), (90 + 30 * k, 70, 50)).save(p)
        photos.append(p)
    payload = dict(curated_payload)
    carousel_lazy.plan(run, photos, payload)
    return run, payload


class _Gen:
    def __init__(self):
        self.calls = []

    def generate_carousel_sequence(self, stills, payload, output_dir, facebook=False, graphics=None, strict_match=False):
        self.calls.append({"facebook": facebook, "strict": strict_match, "out": Path(output_dir)})
        folder = Path(output_dir) / ("carousel_fb" if facebook else "carousel")
        folder.mkdir(parents=True, exist_ok=True)
        out = []
        for n in range(1, 4):
            p = folder / f"carousel_slide_{n:02d}.jpg"
            Image.new("RGB", (40, 50), (n * 40, 20, 20)).save(p)
            out.append(p)
        return out


class _Auditor:
    def audit_carousel_slides(self, d, payload=None):
        return {"issues": []}


def test_a_dry_run_draws_its_carousel_for_review_through_the_slots_drawing(tmp_path, curated_payload):
    from src import carousel_lazy
    run, payload = _carousel_run(tmp_path, curated_payload)
    gen = _Gen()
    rec = carousel_lazy.draw_for_review(run, payload, gen, _Auditor())
    assert [c["facebook"] for c in gen.calls] == [False, True] and all(c["strict"] for c in gen.calls)
    assert all(c["out"] == run / carousel_lazy.STAGE for c in gen.calls)          # draw's own staging folder
    assert rec["review"]["status"] == carousel_lazy.REVIEW_MARK and rec["review"]["booked"] is False
    assert rec["held"] == "" and len(rec["slides"]["carousel"]) == 3 and len(rec["slides"]["carousel_fb"]) == 3
    assert carousel_lazy.drawn(run) == []                                          # nothing where the publisher posts from
    line = carousel_lazy.review_line(run)
    assert line == (f"carousel {carousel_lazy.REVIEW_MARK}: 3 Instagram slide(s), 3 Facebook slide(s) in "
                    f"{carousel_lazy.STAGE}/")
    # the slot (render) reuses the very drawing, installs it, and the record is no longer marked for review
    files = carousel_lazy.render(run, payload, gen, _Auditor())
    assert len(gen.calls) == 2 and [Path(f).name for f in files] == [s["name"] for s in rec["slides"]["carousel"]]
    assert "review" not in carousel_lazy.load(run)


def test_the_plans_posters_are_sealed_once_production_drew_them(tmp_path, curated_payload):
    """The plan is written while the graphics are still drawing their posters (the Roman dev run: posters {} in the
    plan, three posters on disk), so every slot held the carousel ("its diagram poster ... changed")."""
    from src import carousel_lazy
    run, payload = _carousel_run(tmp_path, curated_payload)
    (run / "graphics").mkdir()
    Image.new("RGB", (8, 8)).save(run / "graphics" / "graphic_map.jpg")   # drawn after the plan
    held = carousel_lazy.draw(run, payload, _Gen(), _Auditor())
    assert held["held"] == "its diagram poster graphic_map.jpg changed since the run was made"
    sealed = carousel_lazy.seal_posters(run)
    assert list(sealed["posters"]) == ["graphic_map.jpg"] and sealed["posters_sealed_at"]
    assert carousel_lazy.draw(run, payload, _Gen(), _Auditor())["held"] == ""


def test_production_seals_the_posters_then_draws_a_dry_runs_carousel_before_the_gate():
    src = inspect.getsource(__import__("main").PipelineCoordinator._render_approve_publish)
    seal = src.index("carousel_lazy.seal_posters(run_dir)")
    review = src.index("carousel_review = self._draw_carousel_for_review(run_id, run_dir, payload, dry_run=dry_run)")
    gate = src.index('blocked = self._blocked_at_gate(run_id, release, dry_run, "auto-approve flag")')
    assert seal < review < gate
    assert '"carousel_review": carousel_review' in src[gate:]


def test_the_console_reports_a_review_drawing_of_a_blocked_dry_run(tmp_path, curated_payload):
    import main
    from src import carousel_lazy
    run, payload = _carousel_run(tmp_path, curated_payload)
    carousel_lazy.draw_for_review(run, payload, _Gen(), _Auditor())
    line = main.run_outputs_line({"master_video": str(run / "x_master.mp4"), "status": "blocked"})
    assert line.startswith("Carousel " + carousel_lazy.REVIEW_MARK) and "(status: blocked)" in line


# ------------------------------------------------------------------------------------------------ follow-up (review)
def _make_run(db, monkeypatch, tmp_path, curated_payload, dry_run=False, poster=False, clip=None, composed=None):
    """The production call (_render_approve_publish) on fixtures, as tests/test_qf81_lazy_carousels.py drives it."""
    import main
    from main import PipelineCoordinator
    from src.models import QAReport

    def photo(path, shade=90):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 80), (shade, 70, 50)).save(path)
        return path
    coord = PipelineCoordinator(db)
    monkeypatch.setattr(coord, "_verify_final_copy", lambda *a: None)
    monkeypatch.setattr("src.scene_planner.reel_photo_coverage", lambda *a: {"ok": True, "problems": []})
    topic_img, beat_img = photo(tmp_path / "t.jpg"), photo(tmp_path / "b.jpg", 120)
    monkeypatch.setattr(main, "ensure_all", lambda paths: (paths, 0))
    monkeypatch.setattr(main, "ensure_resolution", lambda p: p)
    monkeypatch.setattr(main, "load_credits", lambda d: {"images": []})
    monkeypatch.setattr(main, "llm_available", lambda: True)
    monkeypatch.setattr(main.beat_images, "plan_queries", lambda beats, topic: {"queries": []} if clip else None)
    monkeypatch.setattr(main.beat_images, "source", lambda *a, **k: ([], []))
    if clip:
        monkeypatch.setattr(main.footage, "source", lambda *a, **k: ([clip["file"]], [clip]))
        monkeypatch.setattr(main.footage, "probe", lambda p: {"duration": 6.0})
    monkeypatch.setattr(main, "plan_scenes", lambda beats, media, feedback="", **k: (
        [beat_img] if composed is None else [Path(clip["file"])], [3.0], "n"))
    monkeypatch.setattr("src.scene_planner.last_footage_trace", lambda: {
        "offered": [str(clip["file"])] if clip else [], "planned": True, "notes": "Opened on the dome.",
        "picked": {}, "replaced": [], "image": {}})
    fixed_beats(monkeypatch, [{"start": 0, "end": 3, "text": "A door."}])
    monkeypatch.setattr(main, "render_parallax", lambda *a, **k: None)
    monkeypatch.setattr(main, "review_render", lambda *a: QAReport(summary="", issues=[]))
    monkeypatch.setattr(coord.visual_engine, "generate_thumbnails",
                        lambda *a, **k: (tmp_path / "c.jpg", tmp_path / "g.jpg"))
    run_dir = tmp_path / "run"

    def graphics_make_all(*a, **k):   # the posters land after the carousel plan was written (the pool's order)
        if poster:
            photo(run_dir / "graphics" / "graphic_map.jpg", 30)
        return []
    monkeypatch.setattr(main.graphics, "make_all", graphics_make_all)
    monkeypatch.setattr(coord.multiformat_gen, "generate_carousel_sequence", lambda *a, **k: [])
    monkeypatch.setattr(coord.video_composer, "compose_video",
                        lambda scenes, *a, **k: composed.extend(scenes) if composed is not None else None)
    monkeypatch.setattr(coord.video_composer, "make_review_proxy", lambda m, o: o)
    monkeypatch.setattr(coord, "publish_run", lambda run_id, dry_run, previous_status: {"status": "simulated"})
    db.create_run("fu1", "01_topic")
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = dict(curated_payload, caption="Story.")
    from tests.stand_ins import checked_photos
    checked_photos(monkeypatch, run_dir, ["A door."])
    coord._render_approve_publish({"id": "01_topic"}, "fu1", run_dir, payload, [topic_img, beat_img], topic_img,
                                  tmp_path / "v.mp3", tmp_path / "bed.wav", [], 3.0, True, dry_run, None)
    return run_dir, payload


def test_a_run_records_its_unplaced_curated_clip_on_its_payload_and_card(db, monkeypatch, tmp_path, curated_payload):
    """Review follow-up: at the production call, not by source text (emptying payload["footage_unused"] fails)."""
    clip_file = tmp_path / "work" / "footage_01.mp4"
    clip_file.parent.mkdir(parents=True)
    clip_file.write_bytes(b"0")
    clip = {"file": str(clip_file), "id": "PompeiiAndVesuvius", "title": "Pompeii And Vesuvius", "duration": 505.7,
            "provider": "archive.org", "source_url": "https://archive.org/details/PompeiiAndVesuvius",
            "place_specific": False, "shows": "real", "description": "An eruption of Mt Vesuvius"}
    _, payload = _make_run(db, monkeypatch, tmp_path, curated_payload, clip=clip)
    recs = payload["footage_unused"]
    assert [r["id"] for r in recs] == ["PompeiiAndVesuvius"] and recs[0]["offered"] is True
    assert recs[0]["kind"] == "archival footage related to the topic"
    assert recs[0]["reason"].startswith("the planner returned no placement for it")
    assert "Curated clip(s) not used: Pompeii And Vesuvius" in payload["footage_note"]


@pytest.mark.parametrize("seconds, stays", [(2.0, False), (4.0, True)])
def test_a_run_judges_its_clips_again_on_the_beats_it_composes(db, monkeypatch, tmp_path, curated_payload, seconds,
                                                               stays):
    """rc92 review M1, at the production call. Before: a 2 s clip on a line that had grown to 3 s was composed."""
    import json
    record = {"title": "Old Temple", "license": "Public domain", "shows": "real", "provider": "archive.org",
              "source_url": "https://archive.org/details/x", "artist": "Ann", "seconds": seconds}
    clip_file = tmp_path / "work" / "footage_01.mp4"
    clip_file.parent.mkdir(parents=True)
    clip_file.write_bytes(b"0")
    clip_file.with_suffix(".json").write_text(json.dumps(record), encoding="utf-8")
    composed = []
    _, payload = _make_run(db, monkeypatch, tmp_path, curated_payload, clip={**record, "file": str(clip_file)},
                           composed=composed)
    assert (clip_file in composed) is stays and bool(payload["footage_credits"]) is stays


def test_a_clips_changed_record_is_a_new_render(db, monkeypatch, tmp_path, curated_payload):
    """rc92 delta review F3, at the production call. Before: a clip recorded as real after a render (or the other way)
    left the render's inputs as they were, and the earlier master was taken again with the wrong word."""
    import json

    from src.checkpoints import Checkpoints
    asked = []
    real = Checkpoints.reusable
    monkeypatch.setattr(Checkpoints, "reusable", lambda self, stage, inputs: (
        asked.append(json.dumps(inputs, sort_keys=True, default=str)) if stage == "master" else None)
        or real(self, stage, inputs))
    clip_file = tmp_path / "work" / "footage_01.mp4"
    clip_file.parent.mkdir(parents=True)
    clip_file.write_bytes(b"0")
    record = {"title": "Old Temple", "license": "CC BY 4.0", "artist": "Ann Example", "provider": "commons",
              "license_url": "https://creativecommons.org/licenses/by/4.0/", "source_url": "https://x.org/a",
              "seconds": 6.0}
    changes = ({}, {}, {"shows": "real"}, {"license": "CC BY 3.0", "license_url":
                                           "https://creativecommons.org/licenses/by/3.0/"}, {"artist": "Bo Example"})
    from src import footage
    for change in changes:
        clip_file.with_suffix(".json").write_text(json.dumps({**record, **change}), encoding="utf-8")
        asked.append(json.dumps(footage.render_facts([clip_file, tmp_path / "s.jpg"])))
    assert asked[0] == asked[1] and len(set(asked)) == 4
    asked.clear()
    _make_run(db, monkeypatch, tmp_path, curated_payload, clip={**record, "file": str(clip_file)}, composed=[])
    assert '"film_clips": [{"artist": "Bo Example", "clip": "footage_01.mp4"' in asked[0]


def test_a_finished_run_seals_the_posters_its_graphics_drew_after_the_plan(db, monkeypatch, tmp_path, curated_payload):
    """Review follow-up: the seal at the production call (removing it from main fails this, not a source pin)."""
    import json

    from src import carousel_lazy
    run_dir, _ = _make_run(db, monkeypatch, tmp_path, curated_payload, poster=True)
    plan = json.loads((run_dir / carousel_lazy.PLAN).read_text(encoding="utf-8"))
    assert list(plan["posters"]) == ["graphic_map.jpg"] and plan.get("posters_sealed_at")


def test_each_plan_closes_the_last_plans_picture_findings(db, monkeypatch, tmp_path):
    """Review follow-up: _hold_short_pool itself (removing its supersede fails this): two plans in one run file only
    the last plan's picture findings."""
    import main
    from src import improve
    monkeypatch.setattr("src.scene_planner.hold_for_short_pool",
                        lambda beats, scenes, durations, **k: (beats, scenes, durations, list(range(len(beats))),
                                                               {"merged": [], "shown": [], "repeats": []}))
    monkeypatch.setattr(main.beat_images, "load_fit_cache", lambda: {})
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord._held_looks = None
    beats = [{"start": 0.0, "end": 3.0, "text": "Ancient aqueducts continue"}]
    improve.collect_run(db, "flush", None)

    def report(tag):
        return {"fits": [], "unshown": [{"beat": 1, "line": "Ancient aqueducts continue", "fallback": "related",
                                         "related": f"{tag}.png", "reason": tag}]}
    from src.run_cost import run_context
    with run_context("fu6"):   # as inside _produce_and_publish: the notes belong to the run (QF-186)
        coord._hold_short_pool("fu6", {"id": "t"}, beats, [tmp_path / "a.jpg"], [3.0], report("attempt1"), 1)
        coord._hold_short_pool("fu6", {"id": "t"}, beats, [tmp_path / "b.jpg"], [3.0], report("attempt3"), 1)
    db.create_run("fu6", db.list_all_topics()[0]["id"])
    improve.collect_run(db, "fu6", tmp_path, {})
    with db._conn() as conn:
        rows = [r[0] for r in conn.execute("SELECT detail FROM findings WHERE run_id = 'fu6'")]
    assert len(rows) == 1 and "attempt3" in rows[0]


def test_a_sentence_names_a_clip_only_by_its_id_title_or_exact_image_number():
    from src import footage
    assert footage.names_clip("Skipped the Pompeii And Vesuvius film.", "PompeiiAndVesuvius", "Pompeii And Vesuvius", 4)
    assert footage.names_clip("Image 4 is off topic.", "X", "Y", 4)
    assert not footage.names_clip("Image 40 opens the video.", "X", "Y", 4)
    assert not footage.names_clip("The video opens on the dome; no clip fits.", "X", "Y", 4)


def test_each_plan_reads_its_own_trace():
    src = inspect.getsource(__import__("main").PipelineCoordinator)
    assert "footage.unused_records(footage_credits, scenes, beats, plan_trace, attempt)" in src


def test_a_curated_clip_is_of_the_site_only_when_its_record_says_so(tmp_path, monkeypatch):
    import json

    from src import footage, scene_planner
    assets, work = tmp_path / "assets", tmp_path / "work"
    d = assets / "t" / "footage"
    d.mkdir(parents=True)
    for name, rec in (("generic", {"title": "G", "license": "Public domain", "shows": "real"}),   # rc92: said real
                      ("site", {"title": "S", "license": "Public domain", "place_specific": True, "shows": "real"})):
        (d / f"{name}.mp4").write_bytes(b"0")
        (d / f"{name}.json").write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(footage.config, "ASSETS_DIR", assets)
    monkeypatch.setattr(footage, "probe", lambda p: {"width": 640, "height": 480, "duration": 6.0})

    def segment(src, info, out):
        Path(out).write_bytes(b"0")
        Image.new("RGB", (8, 8)).save(Path(out).with_suffix(".jpg"))
        return out
    monkeypatch.setattr(footage, "make_segment", segment)
    monkeypatch.setattr("src.picture_qa.ingest_problems", lambda p: [])
    monkeypatch.setattr("src.image_rights.rights_held", lambda c: False)
    monkeypatch.setattr("src.image_rights.effective_basis", lambda c: None)
    clips, credits = footage.get_curated_footage("t", work)
    kinds = {c["title"]: (c["place_specific"], footage.footage_kind(c)) for c in credits}
    assert kinds == {"G": (False, "archival footage related to the topic"), "S": (True, "footage of the actual site")}
    labels = {Path(c).stem: scene_planner._clip_label(Path(c)) for c in clips}
    assert labels["footage_01"].startswith("archival footage related to the topic, not the actual site")
    assert labels["footage_02"].startswith("real video footage of the actual site")
    assert json.loads((d / "generic.json").read_text(encoding="utf-8")).get("place_specific") is None   # not edited


def test_the_bridge_record_names_what_turned_the_follow_off(monkeypatch):
    """Review follow-up: the operator's rule while the switch is off; the environment's setting when the switch is on
    and the setting is false; nothing when it is requested."""
    from src import config, end_card
    monkeypatch.setattr(config, "LOOP_FOLLOW_OVERLAY", False)
    assert end_card.follow_off_reason() == end_card.LOOP_FOLLOW_RULE
    monkeypatch.setattr(end_card, "LOOP_FOLLOW_ON", True)
    assert end_card.follow_off_reason() == end_card.LOOP_FOLLOW_SETTING_RULE
    monkeypatch.setattr(config, "LOOP_FOLLOW_OVERLAY", True)
    assert end_card.follow_off_reason() is None and end_card.follow_requested()
    src = inspect.getsource(video_composer.VideoComposer._render_with_loop_bridge)
    assert "follow_rule=card_mod.follow_off_reason()" in src
