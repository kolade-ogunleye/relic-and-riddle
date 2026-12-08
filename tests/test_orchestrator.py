import pytest

from main import PipelineCoordinator


@pytest.fixture
def rendered_run(db, tmp_path, curated_payload, monkeypatch):
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    video = tmp_path / "m.mp4"
    video.write_bytes(b"0")
    cover = tmp_path / "c.jpg"
    cover.write_bytes(b"0")
    curated_payload["topic_id"] = "01_topic"
    curated_payload["human_reviewed"] = True
    db.create_run("r1", "01_topic")
    db.update_run("r1", "pending_approval", script_payload=curated_payload, master_video_path=video,
                  thumbnail_cover_path=cover, thumbnail_grid_path=cover)
    return PipelineCoordinator(db)


@pytest.mark.parametrize("pub_status, run_status, topic_status, count", [
    ("published", "published", "published", 1),
    ("simulated", "simulated", "queued", 0),
    ("failed", "failed", "failed", 0),
    ("unknown", "publish_unknown", "publish_unknown", 0),
])
def test_only_confirmed_publishes_count(rendered_run, monkeypatch, pub_status, run_status, topic_status, count):
    monkeypatch.setattr(rendered_run.publisher, "publish_reel", lambda env, dry_run=False: {"status": pub_status})
    rendered_run.publish_run("r1")
    db = rendered_run.db
    assert db.get_run("r1")["status"] == run_status
    topic = db.get_topic_by_id("01_topic")
    assert (topic["status"], topic["times_published"]) == (topic_status, count)


def test_unknown_publish_topic_is_not_picked_again(rendered_run, monkeypatch):
    monkeypatch.setattr(rendered_run.publisher, "publish_reel", lambda env, dry_run=False: {"status": "unknown"})
    rendered_run.publish_run("r1")
    assert rendered_run.db.get_next_topic()["id"] != "01_topic"


def test_confirmed_publication_cannot_upload_twice(rendered_run, monkeypatch):
    calls = []
    monkeypatch.setattr(rendered_run.publisher, "publish_reel",
                        lambda *a, **k: calls.append(1) or {"status": "published"})
    rendered_run.publish_run("r1")
    assert rendered_run.publish_run("r1")["already_published"]
    assert calls == [1]


def test_unexpected_upload_exception_blocks_retry(rendered_run, monkeypatch):
    def upload(*args, **kwargs):
        raise RuntimeError("Connection lost after upload may have started")
    monkeypatch.setattr(rendered_run.publisher, "publish_reel", upload)
    with pytest.raises(RuntimeError):
        rendered_run.publish_run("r1")
    assert rendered_run.db.get_run("r1")["status"] == "publish_unknown"
    with pytest.raises(ValueError, match="outcome is unknown"):
        rendered_run.publish_run("r1")


def test_unreviewed_curated_run_cannot_be_published(rendered_run):
    run = rendered_run.db.get_run("r1")
    payload = dict(run["script_payload"], human_reviewed=False)
    rendered_run.db.update_run("r1", "pending_approval", script_payload=payload)
    with pytest.raises(ValueError, match="unreviewed"):
        rendered_run.publish_run("r1")


def test_failed_fact_check_is_revised_then_fails_closed(db, monkeypatch, tmp_path, curated_payload):
    from src.visual_engine import VisualEngine
    coord = PipelineCoordinator(db)
    monkeypatch.setattr(coord.visual_engine, "get_scene_sequence", lambda t: [tmp_path / "a.jpg"])
    monkeypatch.setattr(VisualEngine, "hero_image", staticmethod(lambda s, **_: s[0]))
    notes_seen = []

    def gen(topic, revision_notes="", previous=None):
        notes_seen.append(revision_notes)
        return dict(curated_payload, origin="claude", topic_id=topic["id"])

    monkeypatch.setattr(coord.script_engine, "generate_script", gen)
    monkeypatch.setattr(coord.script_engine, "verify_claims",
                        lambda p, topic=None, allow_unreviewed_curated=False: (False, p, f"bad claim {len(notes_seen)}"))
    db.create_run("r9", "01_topic")
    with pytest.raises(RuntimeError, match="guardrail"):
        coord._produce_and_publish({"id": "01_topic"}, "r9", tmp_path, True, True, "queued")
    assert len(notes_seen) == 3  # original + MAX_FACT_REVISIONS rewrites
    assert notes_seen[:2] == ["", "bad claim 1"]
    # The latest findings lead; every earlier draft's rejection follows, so none comes back reworded.
    assert notes_seen[2].startswith("bad claim 2") and "- bad claim 1" in notes_seen[2]


def test_resume_reuses_passed_script_and_voiceover(db, monkeypatch, tmp_path, curated_payload, checked_stamp):
    import json
    import main
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    run_dir = tmp_path / "r5"
    run_dir.mkdir()
    from src import config as test_config
    data_dir = tmp_path / "data"
    sheet = data_dir / "fact_sheets" / "01_topic.json"
    sheet.parent.mkdir(parents=True)
    sheet.write_text('{"facts": []}', encoding="utf-8")
    monkeypatch.setattr(test_config, "DATA_DIR", data_dir)
    saved_payload = dict(curated_payload, guardrail_passed=True)
    checked_stamp(saved_payload, sheet)   # the checkers passed on it (2026-11-04: a stamp needs their record)
    (run_dir / "script_metadata.json").write_text(json.dumps(saved_payload), encoding="utf-8")
    (run_dir / "voiceover.mp3").write_bytes(b"x")
    (run_dir / "words.json").write_text("[]", encoding="utf-8")
    db.create_run("r5", "01_topic")
    db.update_run("r5", "failed", error="RenderError")
    coord = PipelineCoordinator(db)
    monkeypatch.setattr(coord.visual_engine, "get_scene_sequence", lambda t: [tmp_path / "a.jpg"])
    monkeypatch.setattr(main.VisualEngine if hasattr(main, "VisualEngine") else type(coord.visual_engine), "hero_image", staticmethod(lambda s, **_: s[0]))
    from src.checkpoints import Checkpoints, file_inputs, topic_inputs
    from src import config as pipeline_config
    checkpoints = Checkpoints(run_dir)
    (run_dir / "verified_script.json").write_bytes((run_dir / "script_metadata.json").read_bytes())
    topic = db.get_topic_by_id("01_topic")
    checkpoints.complete("script", {"topic": topic_inputs(topic), "engine": pipeline_config.SCRIPT_ENGINE,
        "fact_sheet": file_inputs([pipeline_config.DATA_DIR / "fact_sheets" / "01_topic.json"])},
        [run_dir / "verified_script.json"])
    (run_dir / "voice.json").write_text(json.dumps({"provider": "edge-tts", "licensed": False}))
    checkpoints.complete("voice", coord.voice_inputs(curated_payload["narration_script"], dry_run=True),
        [run_dir / "voiceover.mp3", run_dir / "words.json", run_dir / "voice.json"])
    for name in ("generate_script", "verify_claims"):
        monkeypatch.setattr(coord.script_engine, name, lambda *a, **k: pytest.fail("script was regenerated"))
    monkeypatch.setattr(coord.audio_engine, "generate_narration", lambda *a, **k: pytest.fail("voice was regenerated"))
    monkeypatch.setattr(coord.audio_engine, "get_duration", lambda p: 44.0)
    monkeypatch.setattr(coord.audio_engine, "generate_ambient_bed", lambda *a, **k: None)
    seen = {}
    monkeypatch.setattr(coord, "_render_approve_publish", lambda *a: seen.setdefault("ok", True) and {"status": "simulated"})
    assert coord.resume_run("r5", dry_run=True)["status"] == "simulated"
    assert seen["ok"]


def test_resume_refuses_published_run(rendered_run):
    rendered_run.db.update_run("r1", "published")
    with pytest.raises(ValueError, match="can't be resumed"):
        rendered_run.resume_run("r1")


def test_run_label_and_short_keys(rendered_run):
    db = rendered_run.db
    label = db.run_label("r1")
    assert "City Hidden Behind One Basement Wall" in label and "r1" not in label
    key = db.run_key("r1")
    assert key.isdigit() and db.resolve_run(key) == "r1" and db.resolve_run("r1") == "r1"


def test_unknown_publish_buttons(rendered_run, monkeypatch):
    monkeypatch.setattr(rendered_run.publisher, "publish_reel", lambda env, dry_run=False: {"status": "unknown"})
    rendered_run.publish_run("r1")
    assert "Recorded as published" in rendered_run.confirm_posted("r1")
    t = rendered_run.db.get_topic_by_id("01_topic")
    assert (t["status"], t["times_published"]) == ("published", 1)
    # already answered: said, and nothing changes (QF-166: it raised, and the race of the two left both applied)
    assert "Already answered" in rendered_run.confirm_not_posted("r1")
    t = rendered_run.db.get_topic_by_id("01_topic")
    assert (t["status"], t["times_published"], rendered_run.db.get_run("r1")["status"]) == ("published", 1, "published")


def test_not_posted_requeues(rendered_run, monkeypatch):
    monkeypatch.setattr(rendered_run.publisher, "publish_reel", lambda env, dry_run=False: {"status": "unknown"})
    rendered_run.publish_run("r1")
    rendered_run.confirm_not_posted("r1")
    # QF-166 ruling: held out of the queue until Retry Reel or Back to queue is chosen
    assert rendered_run.db.get_topic_by_id("01_topic")["status"] == "failed"
    assert rendered_run.db.get_run("r1")["status"] == "failed" and rendered_run.db.not_posted_choice("r1") == "open"
    assert rendered_run.db.requeue_topic("01_topic") is False
    assert rendered_run.db.choose_not_posted("r1", "requeued") is None
    assert rendered_run.db.get_topic_by_id("01_topic")["status"] == "queued"


def test_approval_button_uses_short_key(db, monkeypatch, tmp_path):
    # A long run name still fits Telegram's 64-byte callback limit through the run's short key, and
    # that key decides the current, delivered review (approvals need a delivered card: audit F01/F04).
    from tests.test_telegram_release_safety import ready_review
    from src.telegram_bot import TelegramApprovalBot
    rid = "run_12_flannan_isle_lighthouse_disappearance_1791781280"
    ready_review(db, tmp_path, run_id=rid, mid=1)
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="555", approver_ids={"555"})
    monkeypatch.setattr(bot, "_api", lambda method, **kw: {})
    key = db.run_key(rid)
    assert len(f"approve:{key}".encode()) <= 64 < len(f"approve:{rid}_long_documentary_suffix".encode())
    cq = {"id": "q", "data": f"approve:{key}", "from": {"id": 555}, "message": {"chat": {"id": 555}, "message_id": 1}}
    assert bot._handle_callback(cq) == "approved"
    bot.drain()
    assert db.get_approval(rid)["decision"] == "approved"


def test_render_adds_beat_images_and_replans_once_on_picture_mismatch(db, monkeypatch, tmp_path, curated_payload):
    import main
    from src import scene_planner
    from src.models import QAIssue, QAReport
    coord = PipelineCoordinator(db)
    monkeypatch.setattr(coord, "_verify_final_copy", lambda *a: None)  # This test isolates scene planning.
    # Withdrawal policy is covered in test_shot_pool; isolate the exact re-plan feedback here.
    monkeypatch.setattr(scene_planner, "withdrawals", lambda *a: [])
    monkeypatch.setattr(coord, "_fit_pictures", lambda run, topic, beats, scenes, *a, **k:
                        (scenes, {"fits": list(range(1, len(scenes) + 1)), "unshown": []}))
    # The real-file fixture exercises coverage; this planner test still isolates its own credit-caption step.
    provenance = tmp_path / "planner_provenance.json"
    provenance.write_text('{"assets": []}', encoding="utf-8")
    monkeypatch.setattr(main, "generate_provenance_ledger", lambda *a, **k: provenance)
    topic_img, beat_img = tmp_path / "t.jpg", tmp_path / "b.jpg"
    import numpy as np
    from PIL import Image
    topic_photos = [topic_img] + [tmp_path / f"topic_{i}.jpg" for i in range(8)]
    for index, path in enumerate(topic_photos + [beat_img]):
        Image.fromarray(np.random.default_rng(index).integers(0, 256, (64, 64, 3), dtype=np.uint8)).save(path)
    monkeypatch.setattr(main, "ensure_all", lambda paths: (paths, 0))
    monkeypatch.setattr(main, "ensure_resolution", lambda p: p)
    monkeypatch.setattr(main, "load_credits", lambda d: {"images": []})
    monkeypatch.setattr(main, "llm_available", lambda: True)
    monkeypatch.setattr(main.beat_images, "plan_queries", lambda beats, topic: "plan")
    monkeypatch.setattr(main.footage, "source", lambda beats, topic, d, plan=None: ([], []))
    monkeypatch.setattr(main.beat_images, "source", lambda beats, topic, d, plan=None: (
        [beat_img], [{"file": str(beat_img), "beat": 1, "artist": "Bob", "license": "CC BY 4.0", "attribution_required": True}]))
    plans = []

    def plan(beats, media, feedback=""):
        plans.append((list(media), feedback))
        # the re-plan answers the finding on beat 1 (D-16: a re-plan that left beat 1 as it was is not rendered)
        first = [beat_img] + topic_photos[1:]
        return (first if len(plans) == 1 else [topic_photos[0], beat_img] + topic_photos[2:]), [3.0] * 9, "n"
    monkeypatch.setattr(main, "plan_scenes", plan)
    monkeypatch.setattr(main, "segment_beats", lambda w, d: [{"start": i * 3, "end": (i + 1) * 3, "text": "A door."} for i in range(9)])
    monkeypatch.setattr(main, "render_parallax", lambda *a: None)
    reports = iter([QAReport(summary="", issues=[QAIssue(beat=1, severity="major", issue="Image shows a beach")]),
                    QAReport(summary="", issues=[])])
    monkeypatch.setattr(main, "review_render", lambda *a: next(reports))
    monkeypatch.setattr(coord.visual_engine, "generate_thumbnails", lambda *a, **k: (tmp_path / "c.jpg", tmp_path / "g.jpg"))
    monkeypatch.setattr(coord.multiformat_gen, "generate_story_sequence", lambda *a, **k: [])
    monkeypatch.setattr(coord.multiformat_gen, "generate_carousel_sequence", lambda *a: [])
    renders = []
    monkeypatch.setattr(coord.video_composer, "compose_video", lambda *a, **k: renders.append(1))
    monkeypatch.setattr(coord.video_composer, "make_review_proxy", lambda m, o: o)
    monkeypatch.setattr(coord, "publish_run", lambda run_id, dry_run, previous_status: {"status": "simulated"})
    db.create_run("r9", "01_topic")
    payload = dict(curated_payload, caption="Story.")

    coord._render_approve_publish({"id": "01_topic"}, "r9", tmp_path, payload, topic_photos, topic_img,
                                  tmp_path / "v.mp3", tmp_path / "bed.wav", [], 27.0, True, True, None)

    assert plans[0] == (topic_photos + [beat_img], "") and plans[1][1] == "Beat 1: Image shows a beach"
    assert len(renders) == 2  # one re-render, then stop
    assert payload["caption"] == "Story.\n\n📷 Images via Wikimedia Commons and partner archives: Bob (CC BY 4.0) · adapted: cropped, with motion and text added"
    assert payload["beat_image_note"].startswith("🔍 1 photo(s) from outside the topic's set") and "line 1" in payload["beat_image_note"]


def test_the_opening_shot_is_a_picture_never_a_pinned_graphic(tmp_path, monkeypatch):
    # Nazca (dev, 2026-10-25): the opening line names the place, so the map was pinned to it and opened the video.
    from PIL import Image
    from src import scene_planner
    photos = []
    for i in range(3):
        p = tmp_path / f"{i:02d}_commons.jpg"
        Image.new("RGB", (64, 64), (i * 40, 0, 0)).save(p)
        photos.append(p)
    graphic = tmp_path / "graphic_map.mp4"
    graphic.write_bytes(b"x")
    Image.new("RGB", (64, 64)).save(graphic.with_suffix(".jpg"))  # its poster frame: what marks a graphic
    beats = [{"start": 0, "end": 3, "text": "Across southern Peru's Nazca Desert"},
             {"start": 3, "end": 6, "text": "figures etched into soil"}, {"start": 6, "end": 9, "text": "lines"}]
    monkeypatch.setattr(scene_planner, "lock_narrative_graphics", lambda b, g: {0: graphic})
    monkeypatch.setattr(scene_planner.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(scene_planner, "claude_available", lambda: False)
    from pathlib import Path
    chosen, _, _ = scene_planner.plan_scenes(beats, photos + [graphic], use_storyboard=False)
    assert not scene_planner._is_graphic(Path(chosen[0])) and Path(chosen[0]) in photos
