"""D-16 (dev run 2026-12-07, Nazca): a repair never renders again a span it could not change.

The video check flagged the map on beat 2 three times. Each repair re-planned the photos and the planner said it
replaced the map, but our graphics are locked to the beat that names them (lock_narrative_graphics), so the composer
laid the same map on the same span three times (~40 minutes) and the run ended blocked.

A major finding on a locked graphic withdraws it (D-16b): tests/test_d16b_graphic_withdraw.py.

These drive the real render stage's repair loop (PipelineCoordinator._render_approve_publish) offline, with a fake
video check: the plan, the picture look and the video check are stand-ins, nothing is called over the network.
The fake planner places the map on the beat that names it whenever the map is offered, as the lock does.
"""
import hashlib
from pathlib import Path

from PIL import Image

from src import beat_cues, beat_images, config, scene_planner
from tests.stand_ins import fixed_beats

HOOK = "Across the arid desert of southern Peru, ancient cultures drew vast lines."
PLACE = "The Nazca lines lie on a high plateau between the Andes and the Pacific coast of Peru."
LINES = "Builders scraped away the dark surface stones to show the pale ground beneath."
STAKES = "Wooden stakes at the ends of several lines show the builders surveyed them."


def _photo(folder: Path, name: str, shade: int) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    Image.new("RGB", (48, 48), (shade, 90, 40)).save(p, "JPEG")
    return p


def _beats(*lines):
    return [{"start": 3.0 * i, "end": 3.0 * (i + 1), "text": t} for i, t in enumerate(lines)]


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _setup(db, monkeypatch, tmp_path, photos, plan_of, reports, *, lines=(HOOK, PLACE, LINES, STAKES),
           drawn=("map",), real_gate=False, version=""):
    """The render stage offline (as tests/test_plan_review_2026_10_28._render_stage), with our graphics `drawn` by
    make_all into the run's graphics folder (the map first; `version` changes their bytes, a drawing made again).
    `plan_of(media, feedback)` is the planner; `reports` the video checks in order; `real_gate`: the Reel's photo
    coverage gate as it is (else it passes). Returns (coordinator, renders, start): `start(payload, run, run_id)` runs
    the stage into tmp_path/run; renders is a list of [(name, sha256)] per master composed."""
    import main
    from main import PipelineCoordinator
    from src.models import QAReport
    # These Reels are a few made-up lines of 3 s, and the stand-in planner puts the map on beat 2: on the clock a real
    # Reel has, the draw for its beat refuses it there (rc104, tests/test_rc104_map_not_before_ten.py)
    monkeypatch.setattr(beat_cues, "MAP_EARLIEST_S", 0.0)
    # The stand-in planner has no recorded voice or location. Give its fake map a local place and cue only,
    # keeping the cut durations and the words used by the repair and coverage checks.
    nazca = {"label": "Nazca", "country": "Peru", "lat": -14.7, "lon": -75.1, "matched": "name"}
    monkeypatch.setattr(main.graphics, "map_place", lambda topic: nazca)
    map_plan = beat_cues.map_plan

    def map_on_its_line(place, beat):
        if place is nazca:
            beat = beat_cues.Beat(beat.seconds, (("Nazca", 0.0),))
        return map_plan(place, beat)

    monkeypatch.setattr(beat_cues, "map_plan", map_on_its_line)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "picture_look", lambda path, query, size=512, ask=None, **_k: {
        "checked": True, "shows": True, "burned_in_text": False, "reason": "shows it", "intruder": "none",
        "line": "fits"})
    coord = PipelineCoordinator(db)
    monkeypatch.setattr(coord, "_verify_final_copy", lambda *a: None)
    if not real_gate:
        monkeypatch.setattr(scene_planner, "reel_photo_coverage", lambda *a: {"ok": True, "problems": []})
    monkeypatch.setattr(main, "ensure_all", lambda paths: (paths, 0))
    monkeypatch.setattr(main, "ensure_resolution", lambda p: p)
    monkeypatch.setattr(main, "load_credits", lambda d: {"images": []})
    monkeypatch.setattr(main, "llm_available", lambda: True)
    monkeypatch.setattr(main.beat_images, "plan_queries", lambda beats, topic: "plan")
    monkeypatch.setattr(main.footage, "source", lambda beats, topic, d, plan=None: ([], []))
    monkeypatch.setattr(main.beat_images, "source", lambda beats, topic, d, plan=None: ([], []))
    monkeypatch.setattr(main.beat_images, "source_gaps", lambda *a, **k: ([], []))

    def make_all(payload_, topic, work_dir, **k):
        if k.get("beat"):
            return []
        clips = []
        for name in drawn:
            clip = Path(work_dir) / f"graphic_{name}.mp4"
            clip.parent.mkdir(parents=True, exist_ok=True)
            clip.write_bytes(f"{name} as first drawn{version}".encode())
            Image.new("RGB", (48, 48)).save(clip.with_suffix(".jpg"))     # its poster: what marks our own graphic
            clips.append(clip)
        return clips
    monkeypatch.setattr(main.graphics, "make_all", make_all)
    monkeypatch.setattr(main.callouts, "make", lambda *a, **k: None)
    monkeypatch.setattr(main.then_now, "make", lambda *a, **k: (None, []))
    beats = _beats(*lines)
    fixed_beats(monkeypatch, beats)

    def plan(beats_, media, feedback="", **k):
        return plan_of([Path(m) for m in media], feedback), [3.0] * len(beats_), "n"
    monkeypatch.setattr(main, "plan_scenes", plan)
    monkeypatch.setattr(main, "render_parallax", lambda *a, **k: None)
    reports = iter(list(reports) + [QAReport(summary="", issues=[])] * 6)
    monkeypatch.setattr(main, "review_render", lambda *a: next(reports))
    monkeypatch.setattr(coord.visual_engine, "generate_thumbnails",
                        lambda *a, **k: (tmp_path / "c.jpg", tmp_path / "g.jpg"))
    monkeypatch.setattr(coord.multiformat_gen, "generate_carousel_sequence", lambda *a, **k: [])
    renders = []
    monkeypatch.setattr(coord.video_composer, "compose_video", lambda scenes, *a, **k: renders.append(
        [(Path(x).name, _sha(x)) for x in scenes]))
    monkeypatch.setattr(coord.video_composer, "make_review_proxy", lambda m, o: o)
    monkeypatch.setattr(coord, "publish_run", lambda run_id, dry_run, previous_status: {"status": "simulated"})

    def start(payload, run_dir, run_id, topic=None):
        from tests.stand_ins import recorded_lines
        recorded_lines(run_dir, lines)
        return coord._render_approve_publish(topic or {"id": "01_topic", "title": "Nazca lines"}, run_id, run_dir,
                                             payload, list(photos), photos[0], tmp_path / "v.mp3",
                                             tmp_path / "bed.wav", [], 12.0, True, True, None)
    return coord, renders, start


def _stage(db, monkeypatch, tmp_path, payload, photos, plan_of, reports, *, run="run", run_id="r_nazca", **setup):
    """_setup's stage run once into tmp_path/run (`setup`: _setup's keywords). Returns the renders."""
    _coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, plan_of, reports, **setup)
    db.create_run(run_id, "01_topic")
    start(payload, tmp_path / run, run_id)
    return renders


def _locked(photos):
    """The planner with the lock's behaviour: the map on beat 2 (the beat that names the place) whenever offered."""
    hook, plateau, scraped, stakes = photos

    def plan(media, feedback):
        maps = [m for m in media if m.name == "graphic_map.mp4"]
        return [hook, maps[0] if maps else plateau, scraped, stakes]
    return plan


def _flag(beat, text):
    from src.models import QAIssue, QAReport
    return QAReport(summary="", issues=[QAIssue(beat=beat, severity="major", issue=text)])


def _photos(tmp_path):
    pool = tmp_path / "assets"
    return [_photo(pool, n, s) for n, s in (("desert_wide.jpg", 10), ("plateau_aerial.jpg", 60),
                                            ("scraped_ground.jpg", 110), ("wooden_stake.jpg", 160))]


def test_a_repair_that_cannot_change_the_flagged_span_stops_without_rendering_again(db, monkeypatch, tmp_path,
                                                                                    curated_payload):
    """The D-16 run: the next plan shows the same map on the same span (here a planner that places it whatever it is
    offered, as the composer did, even once D-16b withdrew it). No second master; the review carries the finding and
    says the repair could not change it."""
    photos = _photos(tmp_path)
    hook, _plateau, scraped, stakes = photos
    payload = dict(curated_payload, caption="Story.")
    the_map = tmp_path / "run" / "graphics" / "graphic_map.mp4"
    renders = _stage(db, monkeypatch, tmp_path, payload, photos,
                     lambda media, fb: [hook, the_map, scraped, stakes],
                     [_flag(2, "The map image shows the coast in the wrong place for this region.")])
    assert len(renders) == 1                                           # never a pass on an identical span
    assert "Repair stopped: beat 2 (graphic_map.mp4)" in payload["scene_plan_note"]
    assert "could not change it" in payload["scene_plan_note"]
    assert "coast in the wrong place" in payload["scene_plan_note"]
    stopped = [a for a in payload["self_healing_actions"] if a.get("stopped")]
    assert stopped and stopped[0]["unchanged"][0]["beat"] == 2
    assert payload["video_check"]["issues"][0]["beat"] == 2            # the finding goes to the review as it stands


def test_a_photo_span_the_replan_leaves_identical_is_not_rendered_again(db, monkeypatch, tmp_path, curated_payload):
    """The same rule for a photo: the finding repeats the photo, so it is not withdrawn, and the planner keeps it."""
    photos = _photos(tmp_path)
    hook, plateau, scraped, stakes = photos
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos,
                     lambda media, fb: [hook, plateau, scraped, stakes],
                     [_flag(3, "The photo of the scraped ground is shown again from an earlier scene.")])
    assert len(renders) == 1
    assert "Repair stopped: beat 3 (scraped_ground.jpg)" in payload["scene_plan_note"]
