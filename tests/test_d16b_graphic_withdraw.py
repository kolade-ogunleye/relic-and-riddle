"""D-16b (lander ruling, 2026-12-08): an optional graphic never blocks a release on its own.

The Nazca dev run (run_nazca_lines_runway_paradox_1796698298) ended with one major video-check finding, on the map
at beat 2. The planner locks the map to the beat that names the place (scene_planner.lock_narrative_graphics), so
every re-plan put it back; D-16 then stopped the loop before an identical render and the release stayed blocked.
Now the stop withdraws such a graphic from the run, the beat shows its own photo, and that pass renders (never an
extra pass); a resume keeps the withdrawal, a Regenerate (a new run folder) offers the graphic again.

Round 2 (review F1-F8): the withdrawal's plan must pass the Reel's photo coverage gate (the real gate, below), the
finding must be about the graphic, the withdrawn drawing is in no post and blocks no check, the record matches the
drawing by its bytes, and Regenerate is driven through its own path.

The beats and the finding are that run's own (its first four lines; its qa_report.json). The stage is the real render
loop offline (tests/test_d16_graphic_repair._setup): planner, picture look and video check are stand-ins.
"""
import hashlib
import json
import random
from pathlib import Path

from PIL import Image

from src import graphic_repair
from src.models import QAIssue, QAReport

from tests.test_d16_graphic_repair import _photos, _setup, _stage

NAZCA = ("How did ancient builders draw massive figures before flight existed?",
         "Across the arid Nazca Desert in southern Peru,",
         "cultures created vast geoglyphs between 500 BC and 500 AD.",
         "Archaeological surveys describe the complex as covering anywhere from 50 square")
FINDING = ("The map scale is mathematically contradictory: 200 km is depicted as equal to 60 miles, but 200 km is "
           "approximately 124 miles (or 60 miles is around 97 km).")
TIMELINE_FINDING = "The timeline graphic shows 500 BC after 500 AD, the wrong way round for this beat."
PHOTO_FINDING = "The photograph shows a modern airport runway, not the desert."   # review F3's case
RECORD = "graphic_withdrawals.json"   # the run folder's record (graphic_repair.WITHDRAWALS_FILE)
MAP_BYTES = b"map as first drawn"     # what the stage's make_all draws for the map (its digest is the record's)


def _withdrawn(run):
    """The rows the run folder's record lists ([] without one)."""
    path = run / RECORD
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def _flag(beat, text, severity="major"):
    return QAReport(summary="", issues=[QAIssue(beat=beat, severity=severity, issue=text)])


def _locked(photos, offered=None):
    """The planner as the lock makes it: the map on beat 2 and the timeline on beat 3 whenever they are offered
    (Nazca's own plan); `offered` collects the clips each plan was offered."""
    hook, plateau, scraped, stakes = photos

    def plan(media, feedback):
        names = {m.name: m for m in media}
        if offered is not None:
            offered.append(sorted(n for n in names if n.startswith("graphic_")))
        return [hook, names.get("graphic_map.mp4", plateau), names.get("graphic_timeline.mp4", scraped), stakes]
    return plan


def _names(render):
    return [name for name, _sha in render]


def _record_row(digest, beat=2):
    return {"clip": "graphic_map", "digest": digest, "beat": beat, "span": [3.0, 6.0], "finding": FINDING,
            "severity": "major", "attempt": 2, "shown": "photo"}


def test_a_flagged_locked_map_is_withdrawn_and_its_beat_shows_its_photo_in_one_more_render(
        db, monkeypatch, tmp_path, curated_payload):
    """Base stopped after one render with the map still on beat 2 (blocked). Now: the map is withdrawn, the second
    render shows beat 2's photo, and the run folder records the withdrawal with the drawing's digest."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, FINDING)], lines=NAZCA)
    assert len(renders) == 2                                           # one more render than base, not more
    assert _names(renders[0])[1] == "graphic_map.mp4"
    assert _names(renders[1]) == ["desert_wide.jpg", "plateau_aerial.jpg", "scraped_ground.jpg", "wooden_stake.jpg"]
    rows = _withdrawn(tmp_path / "run")
    assert [(r["clip"], r["digest"], r["beat"], r["span"], r["severity"], r["shown"]) for r in rows] == [
        ("graphic_map", hashlib.sha256(MAP_BYTES).hexdigest(), 2, [3.0, 6.0], "major", "photo")]
    acts = [a for a in payload["self_healing_actions"] if a.get("withdrawn_graphics")]
    assert acts and acts[0]["attempt"] == 2
    assert not any(a.get("stopped") for a in payload["self_healing_actions"])
    assert payload["video_check"]["issues"] == []                      # the release is no longer held by the map


def test_each_withdrawal_renders_within_the_three_pass_cap(db, monkeypatch, tmp_path, curated_payload):
    """The map flagged on pass 1, the timeline on pass 2: each is withdrawn and its pass renders; three renders in
    all, the loop's cap, never a fourth (base: one render, then the stop). rc97: the third is made since the second
    was better (two findings, then one)."""
    photos = _photos(tmp_path)
    two = QAReport(summary="", issues=[*_flag(2, FINDING).issues,
                                       *_flag(4, "The photo is unrelated to the narration.", "minor").issues])
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos),
                     [two, _flag(3, TIMELINE_FINDING), _flag(4, "The caption is hard to read.", "minor")],
                     lines=NAZCA, drawn=("map", "timeline"))
    assert len(renders) == 3
    assert _names(renders[1])[1:3] == ["plateau_aerial.jpg", "graphic_timeline.mp4"]
    assert not any(n.startswith("graphic_") for n in _names(renders[2]))
    assert [r["clip"] for r in _withdrawn(tmp_path / "run")] == ["graphic_map", "graphic_timeline"]


def test_no_withdrawal_when_no_real_picture_would_take_the_beat(db, monkeypatch, tmp_path, curated_payload):
    """Withdrawn, the map's beat would show another of our graphics (the timeline), not a photo or footage: nothing
    is withdrawn, the stop stands as before (one render, the card says what could not be changed). Base never tried
    the plan without the map."""
    photos = _photos(tmp_path)
    hook, _plateau, scraped, stakes = photos
    gdir = tmp_path / "run" / "graphics"
    offered = []

    def plan(media, feedback):
        names = {m.name: m for m in media}
        offered.append(sorted(n for n in names if n.startswith("graphic_")))
        return [hook, names.get("graphic_map.mp4", gdir / "graphic_timeline.mp4"), scraped, stakes]
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, plan, [_flag(2, FINDING)], lines=NAZCA,
                     drawn=("map", "timeline"))
    assert ["graphic_timeline.mp4"] in offered                         # the plan without the map was tried
    assert len(renders) == 1 and _names(renders[0])[1] == "graphic_map.mp4"
    assert "Repair stopped: beat 2" in payload["scene_plan_note"] and "withdrawn" not in payload["scene_plan_note"]
    assert not (tmp_path / "run" / RECORD).exists()
    assert not any(a.get("withdrawn_graphics") for a in payload["self_healing_actions"])


def _noise_photos(tmp_path):
    """Four photographs the coverage gate tells apart (seeded noise: flat colours read as near duplicates)."""
    pool = tmp_path / "assets"
    pool.mkdir(parents=True, exist_ok=True)
    out = []
    for k, name in enumerate(("desert_wide.jpg", "plateau_aerial.jpg", "scraped_ground.jpg", "wooden_stake.jpg")):
        rng = random.Random(k)
        img = Image.new("RGB", (64, 64))
        img.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(64 * 64)])
        img.save(pool / name, "JPEG")
        out.append(pool / name)
    return out


def test_a_withdrawal_whose_plan_fails_the_real_coverage_gate_stops_for_review_instead(
        db, monkeypatch, tmp_path, curated_payload):
    """Review F1, with the real Reel photo coverage gate: without the map the Reel is photos only, 4 distinct photos
    for a floor of MIN_SCENE_IMAGES. The round-1 head took that plan and the gate failed the run (MissingAssetsError,
    a Re-render stuck on the same gate); now nothing is withdrawn, no record is written, and the D-16 stop leaves the
    first render for review."""
    from src import config, scene_planner
    photos = _noise_photos(tmp_path)
    assert config.MIN_SCENE_IMAGES > 4
    assert not scene_planner.reel_photo_coverage(photos, [3.0] * 4)["ok"]          # the plan without the map
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, FINDING)], lines=NAZCA,
                     real_gate=True)
    assert len(renders) == 1 and _names(renders[0])[1] == "graphic_map.mp4"
    assert "Repair stopped: beat 2" in payload["scene_plan_note"] and "withdrawn" not in payload["scene_plan_note"]
    assert not (tmp_path / "run" / RECORD).exists()
    assert payload["video_check"]["issues"][0]["beat"] == 2            # reviewable, the finding on the card


def test_a_finding_about_the_photograph_never_withdraws_the_map(db, monkeypatch, tmp_path, curated_payload):
    """Review F3: a major finding on the map's beat that is about a photograph (a beat numbering one off) is not about
    the map: the map stays, and the stop stands as before."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, PHOTO_FINDING)],
                     lines=NAZCA)
    assert len(renders) == 1 and _names(renders[0])[1] == "graphic_map.mp4"
    assert "Repair stopped: beat 2" in payload["scene_plan_note"]
    assert not (tmp_path / "run" / RECORD).exists()


def test_withdrawable_needs_a_major_finding_about_our_graphic_and_a_real_picture(tmp_path):
    """Only our graphics go, only for a major (or critical) finding about the graphic (its kind, a graphic word, or
    what it draws without a photo word), and never when every candidate is a graphic."""
    the_map, photo = tmp_path / "graphic_map.mp4", tmp_path / "plateau_aerial.jpg"
    the_map.write_bytes(MAP_BYTES)
    d = graphic_repair.digest(the_map)

    def flag(text, severity="major", src=the_map):
        return graphic_repair.Flag(2, src, text, "map", 3.0, 6.0, d, severity)
    major, minor = flag(FINDING), flag(FINDING, "minor")
    on_photo = graphic_repair.Flag(3, photo, "The photo is blurred.", None, 6.0, 9.0, d, "major")
    assert graphic_repair.withdrawable([major, minor, on_photo], [photo, the_map]) == [major]
    assert graphic_repair.withdrawable([major], [the_map, tmp_path / "graphic_timeline.mp4"]) == []
    assert graphic_repair.withdrawable([flag(PHOTO_FINDING)], [photo, the_map]) == []
    assert graphic_repair.withdrawable([flag("The footage shows the wrong valley.")], [photo, the_map]) == []
    assert graphic_repair.withdrawable([flag("The locator pin sits in the ocean.")], [photo, the_map])
    assert graphic_repair.withdrawable([flag("The animated graphic flickers.", "critical")], [photo, the_map])
    # review R1: a finding that names a photograph is about it, whatever graphic words it also uses
    assert graphic_repair.withdrawable([flag("The photograph does not convey the scale of the lines; it shows a "
                                             "modern road.")], [photo, the_map]) == []
    numbers = tmp_path / "graphic_numbers.mp4"
    numbers.write_bytes(b"numbers")
    card = graphic_repair.Flag(4, numbers, "The photo shows modern figures painted on rock, not the ancient lines.",
                               "numbers", 9.0, 12.0, graphic_repair.digest(numbers), "major")
    assert graphic_repair.withdrawable([card], [photo, numbers]) == []
    assert graphic_repair.WITHDRAWALS_FILE == RECORD


def test_the_card_says_plainly_what_was_withdrawn(db, monkeypatch, tmp_path, curated_payload):
    """The review card names the graphic, the beat and the finding in words, the finding cut at a word (never an
    aside left open) within the card's room, its punctuation single; no file name, no code."""
    photos = _photos(tmp_path)
    payload = dict(curated_payload, caption="Story.")
    _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [_flag(2, FINDING)], lines=NAZCA)
    note = payload["scene_plan_note"]
    assert ("🗺 Map withdrawn at beat 2: the video check found “The map scale is mathematically contradictory: 200 km "
            "is depicted as equal to 60 miles, but 200 km is approximately 124 miles…” The beat shows its photo "
            "instead; a new version offers the map again.") in note
    line = next(n for n in note.splitlines() if "withdrawn" in n)
    assert "graphic_" not in line and ".mp4" not in line and "major" not in line and "”." not in line


def test_each_kind_has_its_own_mark_and_one_full_stop(tmp_path):
    """Review F5: a timeline is never marked as a map, and a finding that ends its own sentence gets no second stop."""
    run = tmp_path / "run"
    (run / "graphics").mkdir(parents=True)
    for clip in ("graphic_timeline", "graphic_section"):   # the drawings as withdrawn (R3: the card says only these)
        (run / "graphics" / f"{clip}.mp4").write_bytes(clip.encode())
    (run / RECORD).write_text(json.dumps([
        {**_record_row(hashlib.sha256(b"graphic_timeline").hexdigest(), 3), "clip": "graphic_timeline",
         "finding": "The dates run the wrong way."},
        {**_record_row(hashlib.sha256(b"graphic_section").hexdigest(), 4), "clip": "graphic_section",
         "finding": "The levels are mislabelled"}]), encoding="utf-8")
    lines = graphic_repair.withdrawal_note(run).splitlines()
    assert lines[0] == ("📅 Timeline withdrawn at beat 3: the video check found “The dates run the wrong way.” "
                        "The beat shows its photo instead; a new version offers the timeline again.")
    assert lines[1].startswith("Cross-section withdrawn at beat 4: the video check found "
                               "“The levels are mislabelled”. ")
    assert "🗺" not in "\n".join(lines)


def test_a_resume_keeps_the_withdrawal(db, monkeypatch, tmp_path, curated_payload):
    """A run resumed in its own folder plans without the withdrawn map (the same drawing, by its bytes) from its first
    pass, and its card still says so (base: the map back on beat 2)."""
    photos = _photos(tmp_path)
    run = tmp_path / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / RECORD).write_text(json.dumps([_record_row(hashlib.sha256(MAP_BYTES).hexdigest())]), encoding="utf-8")
    offered = []
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos, offered), [], lines=NAZCA)
    assert len(renders) == 1 and "graphic_map.mp4" not in _names(renders[0])
    assert offered and all("graphic_map.mp4" not in o for o in offered)
    assert "Map withdrawn at beat 2" in payload["scene_plan_note"]


def test_a_map_drawn_again_with_other_bytes_is_offered_again(db, monkeypatch, tmp_path, curated_payload):
    """Review F7: the record names the withdrawn drawing by its digest. A resume whose map was drawn again differently
    (other bytes) offers it again; the round-1 head withdrew it by name. Review R3: the card then says nothing of a
    withdrawal (round 2 still printed the record's row)."""
    photos = _photos(tmp_path)
    run = tmp_path / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / RECORD).write_text(json.dumps([_record_row(hashlib.sha256(MAP_BYTES).hexdigest())]), encoding="utf-8")
    payload = dict(curated_payload, caption="Story.")
    renders = _stage(db, monkeypatch, tmp_path, payload, photos, _locked(photos), [], lines=NAZCA,
                     version=" again, corrected")
    assert _names(renders[0])[1] == "graphic_map.mp4"
    assert "withdrawn" not in (payload.get("scene_plan_note") or "")


def _graphics_run(tmp_path):
    """A run folder with a scale comparison and a map (clip, poster, contrast record each), the scale withdrawn."""
    run = tmp_path / "run"
    gdir = run / "graphics"
    gdir.mkdir(parents=True)
    for kind in ("scale", "map"):
        clip = gdir / f"graphic_{kind}.mp4"
        clip.write_bytes(f"{kind} as first drawn".encode())
        Image.new("RGB", (48, 48), (200, 160, 40)).save(clip.with_suffix(".jpg"))
        Path(str(clip) + ".contrast.json").write_text(json.dumps({"clip": clip.name, "elements": [
            {"name": "label", "text": "200 KM", "graded": 1.5}]}), encoding="utf-8")
    scale_digest = hashlib.sha256(b"scale as first drawn").hexdigest()
    (run / RECORD).write_text(json.dumps([{**_record_row(scale_digest), "clip": "graphic_scale"}]), encoding="utf-8")
    return run, gdir


def test_a_withdrawn_drawing_is_in_no_post_and_blocks_no_check(tmp_path, monkeypatch):
    """Review F2 and F4: the carousel's posters and its diagram slide, the colour-blind release check, the graphics'
    text-contrast audit and the figure gate's drawn surfaces all leave the withdrawn scale comparison out (base: the
    scale was the deck's diagram slide); the map stays. Drawn again with other bytes, the scale is back."""
    from src import carousel_lazy, colour_vision, figure_gate, multi_format, video_qa
    run, gdir = _graphics_run(tmp_path)
    monkeypatch.setattr(colour_vision, "check", lambda p, accent=None: {"pairs": []})
    colour_vision._CACHE.clear()
    assert multi_format.diagram_poster(run) == ("map", gdir / "graphic_map.jpg")
    assert [p.name for p in carousel_lazy._shown_posters(run)] == ["graphic_map.jpg"]
    assert list(carousel_lazy._posters(run)) == ["graphic_map.jpg"]
    assert [r["graphic"] for r in colour_vision.run_check(run)] == ["graphic_map.jpg"]
    assert [p.split(":")[0] for p in video_qa.graphic_contrast_problems(gdir)] == ["graphic_map.mp4"]
    assert "graphics/graphic_scale.mp4" not in figure_gate.drawn_surfaces(run)
    assert "graphics/graphic_map.mp4" in figure_gate.drawn_surfaces(run)
    (gdir / "graphic_scale.mp4").write_bytes(b"scale drawn again, corrected")
    assert multi_format.diagram_poster(run) == ("scale", gdir / "graphic_scale.jpg")
    assert [r["graphic"] for r in colour_vision.run_check(run)] == ["graphic_map.jpg", "graphic_scale.jpg"]


def test_regenerate_makes_a_new_run_that_offers_the_graphic_again(db, monkeypatch, tmp_path, curated_payload):
    """Review F8, through Regenerate's own path: the run withdraws its map and is sent back; Regenerate is
    --regenerate-from (remake_args), regenerate_from, then run_cycle, which makes a new run id and folder. The new
    run draws the same map (same bytes) and shows it on its beat: the old run's record is its own."""
    from types import SimpleNamespace

    import main
    photos = _photos(tmp_path)
    coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, _locked(photos), [_flag(2, FINDING)],
                                   lines=NAZCA)
    db.create_run("r_nazca", "01_topic")
    start(dict(curated_payload, caption="Story."), tmp_path / "run_old", "r_nazca")
    assert len(renders) == 2 and [r["clip"] for r in _withdrawn(tmp_path / "run_old")] == ["graphic_map"]
    db.update_run("r_nazca", "rejected")
    assert coord.remake_args("r_nazca") == ["--regenerate-from", "r_nazca", "--topic-id", "01_topic"]
    topic = {"id": "01_topic", "title": "Nazca lines", "times_published": 0}
    made = {}

    def produce(topic_, run_id, run_dir, auto, dry, previous):
        made.update(run_id=run_id, run_dir=Path(run_dir), payload=dict(curated_payload, caption="Story."))
        return start(made["payload"], Path(run_dir), run_id, topic_)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main.config, "effective_format", lambda f: f)
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "warn_shipped_changes", "say_voice_fallback"):
        monkeypatch.setattr(main, name, lambda *a, **k: None)
    monkeypatch.setattr(coord, "health_checker", SimpleNamespace(run_all=lambda **k: {"all_passed": True,
                                                                                      "details": {}}))
    monkeypatch.setattr(coord, "lifecycle_manager", SimpleNamespace(purge_intermediate_assets=lambda: None))
    monkeypatch.setattr(coord, "topic_engine", SimpleNamespace(get_topic_by_id=lambda t: dict(topic),
                                                               record_status=lambda *a, **k: None))
    monkeypatch.setattr(coord, "_await_reason", lambda run_id, **k: {"reason": "pictures", "from_run": run_id})
    monkeypatch.setattr(coord, "_produce_and_publish", produce)
    monkeypatch.setattr(coord, "_finish_progress", lambda *a, **k: None)
    monkeypatch.setattr(coord, "_collect_findings", lambda *a, **k: None)
    coord.regenerate_from("r_nazca", dry_run=True)
    assert made["run_id"] != "r_nazca" and made["run_dir"] != tmp_path / "run_old"
    assert len(renders) == 3 and _names(renders[2])[1] == "graphic_map.mp4"   # the same drawing, offered again
    assert "withdrawn" not in (made["payload"].get("scene_plan_note") or "")
    assert _withdrawn(made["run_dir"]) == [] and len(_withdrawn(tmp_path / "run_old")) == 1


def test_the_record_is_written_only_once_the_plan_reaches_the_render(db, monkeypatch, tmp_path, curated_payload):
    """Review R2: the withdrawal's plan passed its own gate, but the render's gate (after the caption re-plan, which
    can drop the beat photos when their credits overflow the caption) refuses it: no record is left for a Re-render to
    meet again (round 2 had written it before). rc97: the run goes on with the pass that was made, where it failed."""
    from src import scene_planner
    photos = _photos(tmp_path)
    calls = []

    def gate(scenes, durations, _alike=()):
        # rc93: each plan's own look for a repeat comes first (settle_repeats: calls 1, 3
        calls.append(1)            # and 4); 2 is the first render's, 5 the withdrawal's own pass; the render's refuses
        ok = len(calls) < 6
        return {"ok": ok, "repeats": [], "long_holds": [], "problems": [] if ok else ["a stand-in refusal"]}
    coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, _locked(photos), [_flag(2, FINDING)],
                                   lines=NAZCA)
    monkeypatch.setattr(scene_planner, "reel_photo_coverage", gate)
    db.create_run("r_nazca", "01_topic")
    payload = dict(curated_payload, caption="Story.")
    start(payload, tmp_path / "run", "r_nazca")
    assert payload["self_healing_actions"][-1]["kept_pass"] == 1
    assert "a stand-in refusal" in payload["self_healing_actions"][-1]["why"]
    assert len(calls) == 6 and len(renders) == 1
    assert not (tmp_path / "run" / RECORD).exists()
