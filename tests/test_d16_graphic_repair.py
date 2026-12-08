"""D-16 (dev run 2026-12-07, Nazca): a repair never renders again a span it could not change.

The video check flagged the map on beat 2 three times. Each repair re-planned the photos and the planner said it
replaced the map, but our graphics are locked to the beat that names them (lock_narrative_graphics), so the composer
laid the same map on the same span three times (~40 minutes) and the run ended blocked.

These drive the real render stage's repair loop (PipelineCoordinator._render_approve_publish) offline, with a fake
video check: the plan, the picture look and the video check are stand-ins, nothing is called over the network.
The fake planner places the map on the beat that names it whenever the map is offered, as the lock does.
"""
import hashlib
from pathlib import Path

from PIL import Image

from src import beat_images, config, scene_planner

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


def _stage(db, monkeypatch, tmp_path, payload, photos, plan_of, reports):
    """The render stage offline (as tests/test_plan_review_2026_10_28._render_stage), with our map graphic drawn by
    make_all. `plan_of(media, feedback)` is the planner; `reports` the video checks in order. Returns the renders: a
    list of [(name, sha256)] per master composed."""
    import main
    from main import PipelineCoordinator
    from src.models import QAReport
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "picture_look", lambda path, query, size=512, ask=None: {
        "checked": True, "shows": True, "burned_in_text": False, "reason": "shows it"})
    coord = PipelineCoordinator(db)
    monkeypatch.setattr(coord, "_verify_final_copy", lambda *a: None)
    monkeypatch.setattr(scene_planner, "reel_photo_coverage", lambda *a: {"ok": True, "problems": []})
    monkeypatch.setattr(main, "ensure_all", lambda paths: (paths, 0))
    monkeypatch.setattr(main, "ensure_resolution", lambda p: p)
    monkeypatch.setattr(main, "load_credits", lambda d: {"images": []})
    monkeypatch.setattr(main, "llm_available", lambda: True)
    monkeypatch.setattr(main.beat_images, "plan_queries", lambda beats, topic: "plan")
    monkeypatch.setattr(main.footage, "source", lambda beats, topic, d, plan=None: ([], []))
    monkeypatch.setattr(main.beat_images, "source", lambda beats, topic, d, plan=None: ([], []))
    monkeypatch.setattr(main.beat_images, "source_gaps", lambda *a, **k: ([], []))
    gdir = tmp_path / "run" / "graphics"
    gdir.mkdir(parents=True, exist_ok=True)
    the_map = gdir / "graphic_map.mp4"
    the_map.write_bytes(b"map as first drawn")
    Image.new("RGB", (48, 48)).save(the_map.with_suffix(".jpg"))      # its poster: what marks our own graphic
    monkeypatch.setattr(main.graphics, "make_all", lambda payload_, topic, work_dir, **k: [] if k.get("retime")
                        else [the_map])
    monkeypatch.setattr(main.callouts, "make", lambda *a, **k: None)
    monkeypatch.setattr(main.then_now, "make", lambda *a, **k: (None, []))
    beats = _beats(HOOK, PLACE, LINES, STAKES)
    monkeypatch.setattr(main, "segment_beats", lambda w, d: beats)

    def plan(beats_, media, feedback="", **k):
        return plan_of([Path(m) for m in media], feedback), [3.0] * 4, "n"
    monkeypatch.setattr(main, "plan_scenes", plan)
    monkeypatch.setattr(main, "render_parallax", lambda *a, **k: None)
    reports = iter(list(reports) + [QAReport(summary="", issues=[])] * 3)
    monkeypatch.setattr(main, "review_render", lambda *a: next(reports))
    monkeypatch.setattr(coord.visual_engine, "generate_thumbnails",
                        lambda *a, **k: (tmp_path / "c.jpg", tmp_path / "g.jpg"))
    monkeypatch.setattr(coord.multiformat_gen, "generate_story_sequence", lambda *a, **k: [])
    monkeypatch.setattr(coord.multiformat_gen, "generate_carousel_sequence", lambda *a, **k: [])
    renders = []
    monkeypatch.setattr(coord.video_composer, "compose_video", lambda scenes, *a, **k: renders.append(
        [(Path(x).name, _sha(x)) for x in scenes]))
    monkeypatch.setattr(coord.video_composer, "make_review_proxy", lambda m, o: o)
    monkeypatch.setattr(coord, "publish_run", lambda run_id, dry_run, previous_status: {"status": "simulated"})
    db.create_run("r_nazca", "01_topic")
    coord._render_approve_publish({"id": "01_topic", "title": "Nazca lines"}, "r_nazca", tmp_path / "run", payload,
                                  list(photos), photos[0], tmp_path / "v.mp3", tmp_path / "bed.wav", [], 12.0,
                                  True, True, None)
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


def test_a_finding_on_a_locked_graphic_keeps_it_and_stops_before_an_identical_render(db, monkeypatch, tmp_path,
                                                                                      curated_payload):
    """Review F5 (c), lander ruling: a finding on the map (here the Nazca run's own) never drops the whole map; it
    goes to the re-plan like a photo's. The lock puts the map back on its beat, so the span is the same and the loop
    stops before rendering it again (base rendered it a second time)."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    finding = ("The map scale bar is mathematically incorrect: 200 km is shown as equal to 60 mi "
               "(200 km is approximately 124 mi).")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, finding)])
    assert len(renders) == 1 and renders[0][1][0] == "graphic_map.mp4"
    assert "Repair stopped: beat 2 (graphic_map.mp4)" in payload["scene_plan_note"]
    assert "the next plan showed the same graphic" in payload["scene_plan_note"]
    stopped = [a for a in payload["self_healing_actions"] if a.get("stopped")]
    assert stopped and stopped[0]["unchanged"][0]["graphic"] == "map"
    assert stopped[0]["unchanged"][0]["span"] == [3.0, 6.0]


def test_a_repair_that_cannot_change_the_flagged_span_stops_without_rendering_again(db, monkeypatch, tmp_path,
                                                                                    curated_payload):
    """The D-16 run: the next plan shows the same map on the same span (here a planner that places it whatever it is
    offered, as the composer did). No second master; the review carries the finding and says the repair could not
    change it."""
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
