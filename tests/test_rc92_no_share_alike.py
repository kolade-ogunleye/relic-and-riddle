"""rc92, the owner's decision of 2026-12-25: no new episode places a share-alike picture, and a topic's nine photos are
counted without them, whoever added them. An episode that already has one keeps it (the bookings and approved posts of
tests/test_rc91_credits_page.py and test_rc92_licence.py carry such photos and post). The rule is code: no .env line
brings them back."""
import json

import pytest

from src import asset_pipeline, beat_images, commons, config, credits, fb_photo_card, footage, image_review, then_now
from src.run_cost import run_context
from src.visual_engine import MissingAssetsError, VisualEngine

BY, SA = "CC BY 4.0", "CC BY-SA 4.0"
TOPIC = {"id": "stone", "title": "The Stone"}


def _row(n, licence):
    code = licence.split()[1].lower()
    return {"file": f"{n:02d}_commons.jpg", "title": f"File:Stone {n}.jpg", "license": licence, "artist": f"Author {n}",
            "license_url": f"https://creativecommons.org/licenses/{code}/4.0/", "attribution_required": True,
            "source_url": f"https://commons.wikimedia.org/wiki/File:Stone_{n}.jpg", "provider": "commons",
            "description": "The stone",
            "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "kept": True}}


@pytest.fixture
def pool(tmp_path, monkeypatch):
    """A topic with eight open photos and four share-alike ones, the share-alike ones first."""
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr("src.photo_pool.refresh", lambda folder, records: records)
    monkeypatch.setattr(image_review, "distinct_photos", lambda images: images)

    def make(alike=4, free=8):
        folder = tmp_path / "assets" / "stone"
        folder.mkdir(parents=True, exist_ok=True)
        rows = [_row(n, SA if n < alike else BY) for n in range(alike + free)]
        for row in rows:
            (folder / row["file"]).write_bytes(b"x")
        (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": rows}), encoding="utf-8")
        return folder
    return make


def _episode(tmp_path, run_id="run_old", licence=SA, status="verified"):
    folder = tmp_path / "output" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "provenance.json").write_text(json.dumps({"assets": [{"license": licence, "rights_status": status}]}),
                                            encoding="utf-8")
    return run_id


def _photos(tmp_path):
    return [p.name for p in VisualEngine(tmp_path / "assets").get_scene_sequence(TOPIC)]


def test_nine_photos_are_counted_without_the_share_alike_ones(pool, tmp_path):
    """The one count: the pool's gate, the run's photos, its cover and carousel (chosen from them), a documentary's."""
    folder = pool()
    assert not asset_pipeline.pool_readiness("stone", tmp_path / "assets")["ready"]
    held = image_review.rights_held_back(credits.pool_images(folder / "credits.json"))
    assert held == {"share-alike": 4}
    photos = credits.pool_images(folder / "credits.json")
    assert image_review.readiness(photos)["usable"] == 8
    assert "4 pictures have a licence we no longer use" in image_review.readiness_text(photos)
    assert image_review.rights_held_text({"share-alike": 1, "author unknown": 2}) == (
        "1 picture has a licence we no longer use, 2 held back for rights (author unknown)")
    with pytest.raises(MissingAssetsError):
        _photos(tmp_path)
    pool(free=9)
    assert asset_pipeline.pool_readiness("stone", tmp_path / "assets")["ready"] and len(_photos(tmp_path)) == 9


def test_no_env_line_brings_them_back(tmp_path):
    """Production's .env may still say true; nothing reads it, so the file needs no edit."""
    import os
    import subprocess
    import sys
    env = {**os.environ, "IMAGES_ALLOW_SHARE_ALIKE": "true", "BEAT_IMAGES_ALLOW_SHARE_ALIKE": "true"}
    asked = "from src.credits import license_allowed as a; print(a('CC BY-SA 4.0'), a('CC BY 4.0'))"
    out = subprocess.run([sys.executable, "-c", asked], capture_output=True, text=True, env=env, cwd=config.BASE_DIR)
    assert out.stdout.split() == ["False", "True"], out.stderr[-500:]


def test_a_new_episode_has_none_and_one_that_has_them_keeps_them(pool, tmp_path):
    pool(alike=4, free=9)
    open_photos = [f"{n:02d}_commons.jpg" for n in range(4, 13)]
    assert _photos(tmp_path) == open_photos
    with run_context("run_new"):
        assert _photos(tmp_path) == open_photos
    with run_context(_episode(tmp_path)):                                              # its Re-render
        assert len(_photos(tmp_path)) == 13
        assert not credits.rights_gap(_row(1, SA))                                     # and its ledger verifies them
        assert not credits.license_allowed("CC BY-NC 4.0")
    for other in (_episode(tmp_path, "run_open", BY), _episode(tmp_path, "run_unproven", SA, "unverified")):
        with run_context(other):
            assert _photos(tmp_path) == open_photos
    (tmp_path / "output" / "run_open" / "provenance.json").write_text("[", encoding="utf-8")
    with run_context("run_open"):
        assert _photos(tmp_path) == open_photos


def test_the_searches_for_a_line_and_for_then_and_now_take_none(pool, tmp_path, monkeypatch):
    from src.models import BeatQueries, BeatQuery
    asked = []
    monkeypatch.setattr("src.free_llm.ready", lambda: True)
    monkeypatch.setattr(config, "MUSEUM_LINE_SEARCH", False)
    monkeypatch.setattr(beat_images, "plan_queries", lambda b, t: BeatQueries(items=[
        BeatQuery(beat=0, query="Stone", keywords=["stone"])]))
    monkeypatch.setattr(commons, "search", lambda q, **kw: ["r"])
    monkeypatch.setattr(commons, "search_widened", lambda *a, **kw: (["r"], [("Stone", 1)]))
    monkeypatch.setattr(commons, "candidates", lambda pages, kw, sa, **more: asked.append(sa) or iter([]))

    def both():
        asked.clear()
        beat_images.source([{"text": "A stone.", "start": 0.0, "end": 3.0}], TOPIC, tmp_path / "work")
        then_now._candidates("Stone", ["stone"], False)
        return asked[0], asked[-1]                     # between them: the count of what the licence left out
    with run_context("run_new"):
        assert both() == (False, False)
    with run_context(_episode(tmp_path)):
        assert both() == (True, True)


def test_a_photo_card_shows_none(pool, tmp_path, monkeypatch):
    pool(alike=2, free=3)
    monkeypatch.setattr(fb_photo_card, "_reviewed_real", lambda entry, folder: folder / entry["file"])
    monkeypatch.setattr(fb_photo_card, "credit_complete", lambda photo: True)
    monkeypatch.setattr("src.content_ledger.photo_signature", lambda path: None)
    monkeypatch.setattr("src.content_ledger.photo_in_use", lambda *a, **kw: "")
    fits, left = fb_photo_card.fitting_photos(None, {"run_id": "run_new"}, "stone")
    assert len(fits) == 3 and len(left) == 2 and all("a licence we no longer use" in why for why in left)
    record = tmp_path / "assets" / "stone" / "credits.json"
    odd = json.loads(record.read_text(encoding="utf-8"))
    odd["images"][4]["license"] = "CC-BY-SA-3.0"   # no search writes it so (review N6)
    record.write_text(json.dumps(odd), encoding="utf-8")
    fits, left = fb_photo_card.fitting_photos(None, {"run_id": "run_new"}, "stone")
    assert len(fits) == 2 and "licence not accepted" in left[-1]
    pool(alike=2, free=3)
    assert len(fb_photo_card.fitting_photos(None, {"run_id": _episode(tmp_path)}, "stone")[0]) == 5


CLIPS = [(BY, True), ("CC BY 3.0", True), ("CC0", True), ("Public domain", True), (SA, False), ("CC-BY-SA-3.0", False),
         ("cc-by-sa-4.0", False), ("CC BY-SA", False), ("CC BY-SA 1.0", False), ("Attribution-ShareAlike 4.0", False),
         ("GFDL", False), ("FAL", False), ("CC BY-NC 4.0", False), ("CC BY-ND 4.0", False), ("", False)]


@pytest.mark.parametrize("licence, used", CLIPS)
def test_a_clip_whose_licence_we_do_not_take_is_not_counted_or_used(pool, tmp_path, monkeypatch, licence, used):
    """Whatever its spelling, also in a run that has share-alike photos: the release check would hold the video
    (review N2; footage.clip_licence_problem)."""
    folder = pool() / "footage"
    folder.mkdir()
    (folder / "a.mp4").write_bytes(b"film")
    version = (licence.split() + ["", "", ""])[2]
    (folder / "a.json").write_text(json.dumps({
        "title": "a", "license": licence, "artist": "Ann Lee",
        "license_url": f"https://creativecommons.org/licenses/by/{version}/" if licence.startswith("CC BY ") else "",
        "source_url": "https://example.org/a"}), encoding="utf-8")
    monkeypatch.setattr(config, "FOOTAGE_ENABLED", True)
    monkeypatch.setattr("src.image_rights.rights_held", lambda record: False)
    monkeypatch.setattr(footage, "probe", lambda p: {"width": 1080, "height": 1920, "duration": 15.0})
    monkeypatch.setattr(footage, "make_segment", lambda src, info, out: out.write_bytes(b"cut"))
    monkeypatch.setattr("src.picture_qa.ingest_problems", lambda path: [])
    for run in ("run_new", _episode(tmp_path)):
        with run_context(run):
            assert len(footage.approved_seconds("stone")) == used
            assert len(footage.get_curated_footage("stone", tmp_path / run)[1]) == used


# ------------------------------------------------------------------------------- the operator's own Fetch and uploads
def test_a_fetch_fills_a_set_that_only_has_share_alike_photos(pool, tmp_path, monkeypatch):
    """Its count stopped the search at "already has 13 images" (Odessa: 13 share-alike photos, none a video may use)."""
    from scripts import fetch_commons_images as fetch
    pool(alike=13, free=0)

    class Searched(Exception):
        pass

    def search(spec):
        raise Searched
    monkeypatch.setattr("src.photo_queries.query_plan", search)
    with pytest.raises(Searched):
        fetch.fetch_topic(TOPIC, {"queries": ["Stone"]}, False, target_images=8, assets_dir=tmp_path / "assets")
    pool(alike=2, free=8)
    assert fetch.fetch_topic(TOPIC, {"queries": ["Stone"]}, False, target_images=8, assets_dir=tmp_path / "assets") == 8


def _jpeg():
    import io

    from PIL import Image
    out = io.BytesIO()
    Image.effect_noise((1600, 1200), 60).convert("RGB").save(out, "JPEG")
    return out.getvalue()


def test_an_upload_of_yours_is_no_exception(tmp_path):
    """Neither way of uploading takes one; the button of a card an older release sent answers in the same words."""
    from src.db import PipelineDatabase
    from src.image_upload import ImageUpload
    from src.telegram_bot import TelegramApprovalBot
    from src.telegram_images import parse_caption
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"id": "stone", "title": "The Stone", "hook": "h",
                                            "location": {"name": "L", "country": "C"}}]}), encoding="utf-8")
    db = PipelineDatabase(db_path=tmp_path / "t.db", topic_bank_file=bank)
    wizard = ImageUpload(db, tmp_path / "staging", tmp_path / "assets")
    state = wizard.begin(5, 1, "1", 42)
    wizard.file(5, 1, _jpeg(), state["id"])
    state = wizard.answer(5, 1, "https://example.org/photo")
    shown = []
    bot = TelegramApprovalBot.__new__(TelegramApprovalBot)
    bot.db = db
    bot.show_navigation_panel = lambda message_id, text, buttons: shown.append((text, buttons)) or True
    bot._current_panel = lambda message_id: None
    bot.show_upload(state)
    assert shown and "BY-SA" not in str(shown)
    words = r"We no longer use CC BY-SA \(share-alike\) photos\. A photo needs to be public domain, CC0 or CC BY\."
    with pytest.raises(ValueError, match=words):
        wizard.answer(5, 1, SA, expected_id=state["id"], expected_stage="licence")   # the old card's button
    for typed in ("CC-BY-SA-3.0", "cc by-sa", "Attribution-ShareAlike 4.0"):
        with pytest.raises(ValueError, match=words):
            wizard.answer(5, 1, typed)
    assert wizard.answer(5, 1, BY)["stage"] == "licence_url"                          # and the upload goes on
    with pytest.raises(ValueError, match=words):
        parse_caption(f"1 | source: https://example.org/p | licence: {SA} | licence_url: https://example.org/l | "
                      "author: Ann Lee | share_alike: yes")
    assert credits.rights_gap({**_row(1, SA), "share_alike_accepted": True}) == "share-alike"
