"""QF-65a: any post whose media holds an AI-generated or AI-edited picture or clip carries the AI label on every platform
path, derived from the run's media records (an illustration, an AI motion clip, a hook clip with no record); missing or
unreadable records set it (fail closed); the review card says it is on, and why. No network: requests are recorded."""

import json
import shutil
import types
from pathlib import Path

import pytest
import requests

from src import config, publisher
from src.lineage import record_derived
from tests.telegram_stand_in import card_text

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


class _Resp:
    status_code = 200
    ok = True
    text = ""

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


def _photo(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_bytes(FAKE_JPEG + name.encode())
    credits = folder / "credits.json"
    data = json.loads(credits.read_text(encoding="utf-8")) if credits.is_file() else {"images": []}
    data["images"].append({"file": name, "license": "CC0"})
    credits.write_text(json.dumps(data), encoding="utf-8")
    return p


def _still(path: Path, recipe: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(FAKE_JPEG + path.name.encode())
    side = path.parent / "still_layout.json"
    data = json.loads(side.read_text(encoding="utf-8")) if side.is_file() else {}
    data[path.name] = {"recipe": recipe}
    side.write_text(json.dumps(data), encoding="utf-8")
    return path


def _run(tmp_path: Path, extra: str = "") -> tuple[Path, Path, Path]:
    """A run folder: a master whose scenes are a parallax clip of a credited photo and our own map graphic, plus
    `extra` ("motion", "illustration", "hook"), and a cover drawn from the photo."""
    pool = tmp_path / "assets" / "topic"
    photo = _photo(pool, "01_commons.jpg")
    run = tmp_path / "output" / "run_x"
    (run / "parallax").mkdir(parents=True)
    (run / "graphics").mkdir()
    scenes = []
    clip = run / "parallax" / "scene_01.mp4"
    clip.write_bytes(b"clip1")
    record_derived(clip, [photo], "parallax", {"preset": "push"})
    scenes.append(clip)
    gen = tmp_path / "generator.py"
    gen.write_text("# generator\n", encoding="utf-8")
    graphic = run / "graphics" / "graphic_map.mp4"
    graphic.write_bytes(b"map")
    record_derived(graphic, [gen], "procedural_graphic", {"original_drawing": True, "media_sources": []})
    scenes.append(graphic)
    if extra == "motion":
        (run / "motion").mkdir()
        motion = run / "motion" / "motion_01.mp4"
        motion.write_bytes(b"ai clip")
        record_derived(motion, [photo], "ai_motion", {"provider": "kling", "ai_generated": True})
        scenes.append(motion)
    if extra == "illustration":
        art = run / "gap_gen_beat04.jpg"
        art.write_bytes(FAKE_JPEG + b"art")
        px = run / "parallax" / "scene_04.mp4"
        px.write_bytes(b"clip4")
        record_derived(px, [art], "parallax", {"preset": "drift"})
        scenes.append(px)
    if extra == "hook":
        hook = pool / "hook_motion.mp4"
        hook.write_bytes(b"hook")
        scenes.insert(0, hook)
    master = run / "topic_master.mp4"
    master.write_bytes(b"master")
    master.with_suffix(".composition.json").write_text(
        json.dumps({"scenes": {str(s): "x" for s in scenes}}), encoding="utf-8")
    cover = _still(run / "thumbnail_cover.jpg", {"renderer": "visual_engine.redraw_cover", "hero": str(photo)})
    return run, master, cover


PAYLOAD = {"topic_id": "topic", "title": "T", "caption": "A caption.", "description": "Long description."}


@pytest.fixture
def setting_off(monkeypatch):
    """The narration setting off, so only the media decide (the gap: nothing forced the label)."""
    monkeypatch.setattr(config, "META_IS_AI_GENERATED", False)


def _envelope(master, cover, payload=None, db=None, platforms=None):
    mp = publisher.MetaPublisher(db=db or types.SimpleNamespace(), publishers=[])
    return mp.build_envelope("run_x", master, cover, cover, dict(payload or PAYLOAD), platforms=platforms)


@pytest.mark.parametrize("extra", ["motion", "illustration", "hook"])
def test_ai_media_force_the_label_with_the_setting_off(tmp_path, setting_off, extra):
    _, master, cover = _run(tmp_path, extra)
    env = _envelope(master, cover)
    assert env["metadata"]["is_ai_generated"] is True
    why = " ".join(env["ai_label"]["reasons"])
    assert {"motion": "AI motion clip (motion_01.mp4, kling)", "illustration": "AI illustration (gap_gen_beat04.jpg)",
            "hook": "a clip with no record of where it came from (hook_motion.mp4)"}[extra] in why


def test_an_illustrated_beat_in_the_picture_check_forces_the_label(tmp_path, setting_off):
    _, master, cover = _run(tmp_path)
    env = _envelope(master, cover, dict(PAYLOAD, picture_fit={"generated": [{"beat": 6}]}))
    assert env["metadata"]["is_ai_generated"] is True
    assert "AI illustration (beat 6)" in env["ai_label"]["reasons"]


def test_real_photos_footage_and_graphics_do_not_set_it(tmp_path, setting_off):
    _, master, cover = _run(tmp_path)
    env = _envelope(master, cover)
    assert env["metadata"]["is_ai_generated"] is False and env["ai_label"]["reasons"] == []


def test_the_setting_still_sets_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "META_IS_AI_GENERATED", True)
    _, master, cover = _run(tmp_path)
    env = _envelope(master, cover)
    assert env["metadata"]["is_ai_generated"] is True
    assert env["ai_label"]["reasons"] == ["synthetic narration (setting)"]


@pytest.mark.parametrize("damage", ["no manifest", "bad manifest", "scene gone", "bad lineage", "no cover record",
                                    "uncredited photo"])
def test_missing_or_unreadable_provenance_sets_it(tmp_path, setting_off, damage):
    run, master, cover = _run(tmp_path)
    manifest = master.with_suffix(".composition.json")
    if damage == "no manifest":
        manifest.unlink()
    elif damage == "bad manifest":
        manifest.write_text("{not json", encoding="utf-8")
    elif damage == "scene gone":
        (run / "parallax" / "scene_01.mp4").unlink()
    elif damage == "bad lineage":
        (run / "parallax" / "scene_01.mp4.lineage.json").write_text("[", encoding="utf-8")
    elif damage == "no cover record":
        (run / "still_layout.json").unlink()
    else:
        (tmp_path / "assets" / "topic" / "credits.json").write_text('{"images": []}', encoding="utf-8")
    env = _envelope(master, cover)
    assert env["metadata"]["is_ai_generated"] is True and env["ai_label"]["unknown"] is True


def _capture(monkeypatch):
    sent = []

    def fake_post(url, headers=None, data=None, files=None, timeout=None):
        sent.append({"url": url, "data": list(data)})
        names = [v for k, v in data if k == "platform[]"]
        return _Resp({"success": True, "results": {p: {"success": True, "url": f"https://{p}/x"} for p in names}})
    monkeypatch.setattr(requests, "post", fake_post)
    return sent


def test_reel_short_and_documentary_requests_carry_it(tmp_path, setting_off, monkeypatch):
    _, master, cover = _run(tmp_path, "motion")
    sent = _capture(monkeypatch)
    up = publisher.UploadPostPublisher(api_key="k" * 20, user="u")
    reel = _envelope(master, cover)
    up.publish(reel)
    up.publish_short(reel)
    up.publish(_envelope(master, cover, platforms=["youtube"]))
    reel_data, short_data, doc_data = (dict(s["data"]) for s in sent)
    assert reel_data["is_ai_generated"] == "true" and reel_data["facebook_is_ai_generated"] == "true"
    assert short_data["containsSyntheticMedia"] == "true" and doc_data["containsSyntheticMedia"] == "true"


def test_the_direct_graph_publishers_send_it(monkeypatch):
    calls = []

    def fake_request(method, url, timeout=None, **kw):
        calls.append((url, kw.get("data")))
        if url.endswith("/media"):
            return _Resp({"id": "c1"})
        if "fields" in str(kw.get("params") or ""):
            return _Resp({"status_code": "FINISHED", "status": {"video_status": "ready"}})
        if "video_reels" in url and isinstance(kw.get("data"), dict) and kw["data"].get("upload_phase") == "start":
            return _Resp({"video_id": "v1", "upload_url": "https://rupload.example/v1"})
        return _Resp({"id": "m1", "success": True})
    monkeypatch.setattr(requests, "request", fake_request)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        video = Path(d) / "v.mp4"
        video.write_bytes(b"0" * 10)
        env = {"run_id": "r", "topic_id": "t", "platforms": ["instagram"], "media": {"video_path": str(video)},
               "metadata": {"caption": "c", "is_ai_generated": True}}
        publisher.InstagramGraphPublisher(token="t" * 20, ig_user_id="1", poll_interval=0).publish(env)
        publisher.FacebookPageReelsPublisher(token="t" * 20, page_id="2", poll_interval=0).publish(
            dict(env, platforms=["facebook"]))
    container = next(data for url, data in calls if url.endswith("/media"))
    finish = next(data for url, data in calls if isinstance(data, dict) and data.get("upload_phase") == "finish")
    assert container["is_ai_generated"] == "true" and finish["is_ai_generated"] == "true"


@pytest.fixture
def run_db(db):
    db.create_run("run_x", "01_topic")
    return db


def _frames(tmp_path, photo: Path, folder: str, names: list[str]) -> list[str]:
    return [str(_still(tmp_path / "output" / "run_x" / folder / n, {"photo": str(photo)})) for n in names]


def test_a_story_showing_an_illustration_is_labelled_on_instagram_and_kept_off_facebook(tmp_path, run_db, monkeypatch):
    art = tmp_path / "output" / "run_x" / "gap_gen_beat04.jpg"
    art.parent.mkdir(parents=True)
    art.write_bytes(FAKE_JPEG)
    frames = _frames(tmp_path, art, "stories", ["story_01_hook.jpg"])
    sent = _capture(monkeypatch)
    up = publisher.UploadPostPublisher(api_key="k" * 20, user="u")
    res = publisher.MetaPublisher(db=run_db, publishers=[up]).publish_photos("run_x", "01_topic", "story", frames)
    assert res["status"] == "published" and "facebook" in res["held_platforms"]
    data = sent[0]["data"]
    assert [v for k, v in data if k == "platform[]"] == ["instagram"] and ("is_ai_generated", "true") in data
    assert "AI illustration (gap_gen_beat04.jpg)" in res["held_platforms"]["facebook"]


def test_a_carousel_of_real_photos_goes_to_both_unflagged(tmp_path, run_db, monkeypatch):
    photo = _photo(tmp_path / "assets" / "topic", "01_commons.jpg")
    slides = _frames(tmp_path, photo, "carousel", ["carousel_slide_01.jpg", "carousel_slide_02.jpg"])
    sent = _capture(monkeypatch)
    up = publisher.UploadPostPublisher(api_key="k" * 20, user="u")
    res = publisher.MetaPublisher(db=run_db, publishers=[up]).publish_photos("run_x", "01_topic", "carousel", slides,
                                                                             caption="c")
    assert res["status"] == "published" and "held_platforms" not in res
    assert sorted(v for s in sent for k, v in s["data"] if k == "platform[]") == ["facebook", "instagram"]
    assert all(k != "is_ai_generated" for s in sent for k, _ in s["data"])


def test_a_facebook_only_request_with_ai_media_is_not_sent(tmp_path, run_db, monkeypatch):
    art = tmp_path / "output" / "run_x" / "gap_gen_beat04.jpg"
    art.parent.mkdir(parents=True)
    art.write_bytes(FAKE_JPEG)
    frames = _frames(tmp_path, art, "stories", ["story_01_hook.jpg"])
    sent = _capture(monkeypatch)
    up = publisher.UploadPostPublisher(api_key="k" * 20, user="u")
    res = publisher.MetaPublisher(db=run_db, publishers=[up]).publish_photos("run_x", "01_topic", "story", frames,
                                                                             platforms=["facebook"])
    assert res["status"] == "failed" and sent == [] and "facebook" in res["held_platforms"]


def test_a_still_without_a_record_is_labelled_on_instagram(tmp_path, run_db, monkeypatch):
    """Fail closed: a slide whose record is missing cannot be traced, so Instagram's label is set. (Facebook, which has
    no label for photos, is judged by the run's video since QF-65b: tests/test_qf65b_ai_label_follow_up.py.)"""
    slide = tmp_path / "output" / "run_x" / "carousel" / "carousel_slide_01.jpg"
    slide.parent.mkdir(parents=True)
    slide.write_bytes(FAKE_JPEG)
    sent = _capture(monkeypatch)
    up = publisher.UploadPostPublisher(api_key="k" * 20, user="u")
    res = publisher.MetaPublisher(db=run_db, publishers=[up]).publish_photos("run_x", "01_topic", "carousel",
                                                                             [str(slide)], caption="c")
    assert res["status"] == "published"
    ig = next(s["data"] for s in sent if ("platform[]", "instagram") in s["data"])
    assert ("is_ai_generated", "true") in ig


def test_the_review_card_says_the_label_is_on_and_why(tmp_path, setting_off, monkeypatch):
    from src import publishable
    run, master, cover = _run(tmp_path, "motion")
    record = publishable.card_record(dict(PAYLOAD), types.SimpleNamespace(), run_dir=run, master=master, cover=cover)
    assert record["ai_label"]["on"] is True
    card = card_text(dict(PAYLOAD, narration_script="n", _publish_copy=record), "run_x")
    assert "AI label on (Instagram, Facebook, YouTube): AI motion clip (AI motion clip 1, kling)" in card
    shutil.rmtree(run / "motion")
    master.with_suffix(".composition.json").write_text(
        json.dumps({"scenes": {str(run / "parallax" / "scene_01.mp4"): "x"}}), encoding="utf-8")
    off = publishable.card_record(dict(PAYLOAD), types.SimpleNamespace(), run_dir=run, master=master, cover=cover)
    card = card_text(dict(PAYLOAD, narration_script="n", _publish_copy=off), "run_x")
    assert "no AI label: no AI picture or clip in this video" in card


def test_the_envelope_keeps_the_label_the_card_showed(tmp_path, setting_off, monkeypatch):
    from src import publishable
    _, master, cover = _run(tmp_path)
    shown = publishable.card_record(dict(PAYLOAD), types.SimpleNamespace(), master=master, cover=cover)
    shown["ai_label"] = dict(shown["ai_label"], on=True)
    monkeypatch.setattr(publishable, "load_record", lambda db, run_id: shown)
    assert _envelope(master, cover)["metadata"]["is_ai_generated"] is True


DECIDED_BADGES = {"approved": "\n\n✅ <b>Approved</b> by Ada · release check and publishing under way",
                  "rejected": "\n\n❌ <b>Rejected</b> by Ada"}


def test_a_carousel_drawn_at_its_slot_is_not_claimed_by_the_cards_photo_line():
    """Port onto QF-81: a planned carousel has no slides at review: the slot labels it from its slides, and the slot's
    alert names a Facebook hold, so the card says nothing of it yet."""
    from src.telegram_bot import _ai_label_line
    label = {"on": True, "ai_media": False, "unknown": False, "setting": True, "reasons": ["synthetic narration (setting)"],
             "ai_reasons": [], "unknown_reasons": []}
    photos = {"on": True, "ai_media": True, "unknown": False, "setting": False,
              "reasons": ["AI illustration (gap_gen_beat04.jpg)"], "ai_reasons": ["AI illustration (gap_gen_beat04.jpg)"],
              "unknown_reasons": []}
    for brief in (False, True):
        drawn = _ai_label_line({"ai_label": label, "ai_label_photos": photos}, brief=brief)
        at_slot = _ai_label_line({"ai_label": label, "ai_label_photos": photos, "carousel_at_slot": True}, brief=brief)
        assert "arousel" in drawn and "arousel" not in at_slot and "Stor" not in drawn + at_slot
        assert len(at_slot) <= len(drawn)
