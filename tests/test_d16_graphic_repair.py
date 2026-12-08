"""D-16 (dev run 2026-12-07, Nazca): a repair must be able to reach a flagged graphic.

The video check flagged the map's scale bar on beat 2 three times. Each repair re-planned the photos and the planner
said it replaced the map, but our graphics are locked to the beat that names them (lock_narrative_graphics), so the
composer laid the same map on the same span three times (~40 minutes) and the run ended blocked.

These drive the real render stage's repair loop (PipelineCoordinator._render_approve_publish) offline, with a fake
video check: the plan, the picture look and the video check are stand-ins, nothing is called over the network.
The fake planner places the map on the beat that names it whenever the map is offered, as the lock does.

The map's scale bar, the one known fix, was removed (lander ruling, 2026-12-08), so graphic_repair.GRAPHIC_FIXES is
empty; the redraw tests register a stand-in fix (a "legend" part) to drive the general mechanism. On the pre-D-16
renderer (no graphic_repair) the stand-in is not registered and each test fails on that renderer's behaviour (it
rendered the same span again), not on an import.
"""
import hashlib
import re
from pathlib import Path

from PIL import Image

from src import beat_images, config, scene_planner

HOOK = "Across the arid desert of southern Peru, ancient cultures drew vast lines."
PLACE = "The Nazca lines lie on a high plateau between the Andes and the Pacific coast of Peru."
LINES = "Builders scraped away the dark surface stones to show the pale ground beneath."
STAKES = "Wooden stakes at the ends of several lines show the builders surveyed them."
LEGEND_FINDING = "The map image shows its legend over the coast, in the wrong place for this region."


def _stand_in_fix(monkeypatch):
    """A known fix for the map (its "legend" part) in GRAPHIC_FIXES, where the D-16 registry exists."""
    try:
        from src import graphic_repair
    except ImportError:        # the pre-D-16 renderer: no registry; the test fails on what that renderer does
        return
    monkeypatch.setattr(graphic_repair, "GRAPHIC_FIXES", {"map": ((re.compile(r"\blegend\b", re.I), "legend"),)})


def _photo(folder: Path, name: str, shade: int) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    Image.new("RGB", (48, 48), (shade, 90, 40)).save(p, "JPEG")
    return p


def _beats(*lines):
    return [{"start": 3.0 * i, "end": 3.0 * (i + 1), "text": t} for i, t in enumerate(lines)]


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _stage(db, monkeypatch, tmp_path, payload, photos, plan_of, reports, redraw_bytes=None):
    """The render stage offline (as tests/test_plan_review_2026_10_28._render_stage), with our map graphic drawn by
    make_all. `plan_of(media, feedback)` is the planner; `reports` the video checks in order; `redraw_bytes` what a
    repair's redraw of the map writes (None: the redraw draws the same bytes). Returns (renders, calls), renders a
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
    calls = []

    def make_all(payload_, topic, work_dir, **k):
        calls.append({"only": k.get("only"), "retime": k.get("retime"),
                      "repairs": {k: list(v) for k, v in (payload_.get("graphic_repairs") or {}).items()}})
        if k.get("retime"):
            return []
        if k.get("only") is not None:
            if "map" in k["only"] and redraw_bytes is not None:
                the_map.write_bytes(redraw_bytes)
            return [the_map] if "map" in k["only"] else []
        return [the_map]
    monkeypatch.setattr(main.graphics, "make_all", make_all)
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
    return renders, calls, the_map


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


def test_a_finding_with_a_known_fix_redraws_the_graphic_and_the_rerender_differs(db, monkeypatch, tmp_path,
                                                                                   curated_payload):
    """A finding on the map's span that a known fix answers: the map is drawn again with that part withheld, so the
    second master carries a different map on that span, and the review is the second render."""
    _stand_in_fix(monkeypatch)
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    renders, calls, the_map = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos),
                                     [_flag(2, LEGEND_FINDING)], redraw_bytes=b"map redrawn without its legend")
    assert len(renders) == 2
    assert renders[0][1][0] == renders[1][1][0] == "graphic_map.mp4"
    assert renders[0][1][1] != renders[1][1][1]                       # the span changed: the map was redrawn
    redraws = [c for c in calls if c["only"] == ["map"]]
    assert redraws and redraws[0]["repairs"] == {"map": ["legend"]}
    # review F5 (a): the withheld part belongs to this render loop only; a later re-render draws the map whole
    assert "graphic_repairs" not in payload
    actions = [a for a in payload["self_healing_actions"] if a.get("graphics")]
    assert actions and actions[0]["graphics"][0]["action"] == "redrawn"
    assert actions[0]["graphics"][0]["span"] == [3.0, 6.0]


def test_a_graphic_finding_with_no_known_fix_keeps_the_graphic_and_goes_to_the_replan(db, monkeypatch, tmp_path,
                                                                                       curated_payload):
    """Review F5 (c), lander ruling: a finding on the map that no known fix answers never drops the whole map; it
    goes to the re-plan as it is. The lock puts the map back on its beat, so the span is the same and the loop stops
    before rendering it again (base rendered it a second time; round 2 withdrew the map)."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    renders, calls, _ = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos),
                               [_flag(2, "The map image shows the coast in the wrong place for this region.")])
    assert len(renders) == 1 and renders[0][1][0] == "graphic_map.mp4"
    assert not [c for c in calls if c["only"]]                         # no redraw: no fix is known for it
    assert not [a for a in payload["self_healing_actions"] if a.get("graphics")]
    assert "Repair stopped: beat 2 (graphic_map.mp4)" in payload["scene_plan_note"]


def test_a_redraw_that_changes_nothing_takes_its_fix_back(db, monkeypatch, tmp_path, curated_payload):
    """Review F5 (a): a finding with a known fix, but the redraw writes the same bytes (a map drawn without that
    part): the fix is taken back off payload["graphic_repairs"], the map stays (never dropped whole) and, its span the
    same, the loop stops before rendering it again (base rendered it a second time)."""
    _stand_in_fix(monkeypatch)
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    renders, calls, _ = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos),
                               [_flag(2, LEGEND_FINDING)], redraw_bytes=None)
    assert len(renders) == 1
    redraws = [c for c in calls if c["only"] == ["map"]]
    assert redraws and redraws[0]["repairs"] == {"map": ["legend"]}
    assert "graphic_repairs" not in payload
    actions = [a for a in payload["self_healing_actions"] if a.get("graphics")]
    assert actions and actions[0]["graphics"][0]["action"] == "unchanged"


def test_no_finding_redraws_a_graphic_while_no_fix_is_known(db, monkeypatch, tmp_path, curated_payload):
    """The registry as shipped (the scale bar's fix left with the bar): the Nazca run's own scale-bar finding on the
    map's span redraws nothing and drops nothing; the lock puts the map back, the span is the same and the loop stops
    (base rendered it a second time)."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    finding = ("The map scale bar is mathematically incorrect: 200 km is shown as equal to 60 mi "
               "(200 km is approximately 124 mi).")
    renders, calls, _ = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, finding)])
    assert len(renders) == 1
    assert not [c for c in calls if c["only"]]
    assert "Repair stopped: beat 2 (graphic_map.mp4)" in payload["scene_plan_note"]


def test_a_repair_that_cannot_change_the_flagged_span_stops_without_rendering_again(db, monkeypatch, tmp_path,
                                                                                    curated_payload):
    """The D-16 run: the next plan shows the same map on the same span (here a planner that places it whatever it is
    offered, as the composer did). No second master; the review carries the finding and says the repair could not
    change it."""
    photos = _photos(tmp_path)
    hook, _plateau, scraped, stakes = photos
    payload = dict(curated_payload, caption="Story.")
    the_map = tmp_path / "run" / "graphics" / "graphic_map.mp4"
    renders, _calls, _ = _stage(db, monkeypatch, tmp_path, payload, photos,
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
    renders, _calls, _ = _stage(db, monkeypatch, tmp_path, payload, photos,
                                lambda media, fb: [hook, plateau, scraped, stakes],
                                [_flag(3, "The photo of the scraped ground is shown again from an earlier scene.")])
    assert len(renders) == 1
    assert "Repair stopped: beat 3 (scraped_ground.jpg)" in payload["scene_plan_note"]
