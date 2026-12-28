import json
from unittest.mock import MagicMock

import pytest
import requests

from src.publisher import (
    MetaPublisher, NotConfigured, PublishFailed, PublishUnknown, UploadPostPublisher,
)


@pytest.fixture
def envelope(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0" * 10)
    cover = tmp_path / "c.jpg"
    cover.write_bytes(b"0")
    return {
        "run_id": "r1", "topic_id": "01_topic", "platforms": ["facebook", "instagram"],
        "media": {"video_path": str(video), "thumbnail_path": str(cover), "thumbnail_1x1_path": str(cover)},
        "metadata": {"title": "T", "caption": "Cap", "first_comment": "Q?", "is_ai_generated": True},
    }


def _stub(name, exc=None, result=None, platforms=("facebook", "instagram")):
    pub = MagicMock()
    pub.name = name
    pub.platforms = platforms
    if exc:
        pub.publish.side_effect = exc
    else:
        pub.publish.return_value = result or {"status": "published"}
    return pub


@pytest.fixture
def run(db):
    db.create_run("r1", "01_topic")
    return db


def test_dry_run_is_simulated_not_published(run, envelope):
    first = _stub("a")
    res = MetaPublisher(run, [first]).publish_reel(envelope, dry_run=True)
    assert res["status"] == "simulated"
    first.publish.assert_not_called()
    assert [p["status"] for p in run.list_publications("r1")] == ["simulated"]


def test_no_configured_publisher_is_a_failure(run, envelope):
    res = MetaPublisher(run, [_stub("a", NotConfigured("x")), _stub("b", NotConfigured("y"))]).publish_reel(envelope)
    assert res["status"] == "failed"


def test_definite_failure_fails_over(run, envelope):
    second = _stub("b")
    res = MetaPublisher(run, [_stub("a", PublishFailed("400")), second]).publish_reel(envelope)
    assert res["status"] == "published" and res["channel"] == "b"


def test_unknown_outcome_stops_failover(run, envelope):
    second = _stub("b")
    res = MetaPublisher(run, [_stub("a", PublishUnknown("timeout")), second]).publish_reel(envelope)
    assert res["status"] == "unknown"
    second.publish.assert_not_called()


def _response(status, body):
    r = MagicMock(spec=requests.Response)
    r.status_code = status
    r.json.return_value = body
    return r


def test_upload_post_request_matches_documented_api(monkeypatch, envelope):
    captured = {}

    def fake_post(url, headers, data, files, timeout):
        captured.update(url=url, headers=headers, data=data, files=files)
        return _response(200, {"success": True, "results": {
            "instagram": {"success": True, "url": "https://ig/p/1"},
            "facebook": {"success": True, "url": "https://fb/r/1"},
        }})

    monkeypatch.setattr(requests, "post", fake_post)
    res = UploadPostPublisher(api_key="k" * 20, user="profile", base_url="https://api.upload-post.com/api").publish(envelope)

    assert res["status"] == "published"
    assert captured["url"] == "https://api.upload-post.com/api/upload"
    assert captured["headers"]["Authorization"] == "Apikey " + "k" * 20
    assert captured["headers"]["Idempotency-Key"] == "r1"
    assert ("user", "profile") in captured["data"]
    assert [v for k, v in captured["data"] if k == "platform[]"] == ["facebook", "instagram"]
    assert {"video", "cover_image"} <= set(captured["files"])


NEVER_MADE = requests.ConnectionError("Max retries exceeded (Caused by NewConnectionError('Failed to establish a new "
                                      "connection'))")


@pytest.mark.parametrize("platforms", [["facebook", "instagram"], ["youtube"]])
@pytest.mark.parametrize("error, times, outcome", [
    (requests.ReadTimeout("read timed out"), 1, PublishUnknown),
    (requests.ConnectionError("('Connection aborted.', ConnectionResetError(10054))"), 1, PublishUnknown),
    (requests.ConnectionError("('Connection aborted.', BrokenPipeError(32, 'Broken pipe'))"), 1, PublishUnknown),
    (requests.exceptions.ChunkedEncodingError("the answer broke off"), 1, PublishUnknown),
    (requests.ConnectTimeout("no answer to the connect"), 2, PublishFailed),
    (NEVER_MADE, 2, PublishFailed)])
def test_only_a_connection_that_was_never_made_is_a_failure(monkeypatch, envelope, platforms, error, times, outcome):
    """rc100: a connection that broke on the way counted as failed, and the next publisher posted the Reel again."""
    calls = []

    def fake_post(url, headers, **kw):
        calls.append(headers["Idempotency-Key"])
        raise error

    monkeypatch.setattr(requests, "post", fake_post)
    with pytest.raises(outcome):
        UploadPostPublisher(api_key="k" * 20, user="u").publish(dict(envelope, platforms=platforms))
    assert calls == ["r1"] * (1 if platforms == ["youtube"] else times)      # the documentary's was never tried twice


def test_upload_post_client_error_is_definite_failure(monkeypatch, envelope):
    monkeypatch.setattr(requests, "post", lambda *a, **k: _response(401, {"success": False, "message": "bad key"}))
    with pytest.raises(PublishFailed):
        UploadPostPublisher(api_key="k" * 20, user="u").publish(envelope)


def test_partial_publish_is_unknown():
    with pytest.raises(PublishUnknown):
        UploadPostPublisher._summarize([{"platform": "instagram", "success": True},
                                        {"platform": "facebook", "success": False}], {})


def test_skipped_platforms_do_not_block_success():
    res = UploadPostPublisher._summarize([{"platform": "instagram", "success": True, "post_url": "u"},
                                          {"platform": "facebook", "success": True, "skipped": True}], {})
    assert res["status"] == "published" and res["skipped"] == ["facebook"]


def test_direct_fallbacks_cover_each_platform_once(run, envelope):
    ig = _stub("instagram-graph", result={"status": "published", "post_ids": {"instagram": "1"}}, platforms=("instagram",))
    fb = _stub("facebook-page", result={"status": "published", "post_ids": {"facebook": "2"}}, platforms=("facebook",))
    res = MetaPublisher(run, [_stub("upload-post", PublishFailed("401")), ig, fb]).publish_reel(envelope)
    assert res["status"] == "published" and res["post_ids"] == {"instagram": "1", "facebook": "2"}
    assert ig.publish.call_args[0][0]["platforms"] == ["instagram"]
    assert fb.publish.call_args[0][0]["platforms"] == ["facebook"]
    assert "missing_platforms" not in res


def test_primary_success_skips_direct_fallbacks(run, envelope):
    ig = _stub("instagram-graph", platforms=("instagram",))
    res = MetaPublisher(run, [_stub("upload-post"), ig]).publish_reel(envelope)
    assert res["status"] == "published"
    ig.publish.assert_not_called()


def test_partial_platform_coverage_is_reported(run, envelope):
    ig = _stub("instagram-graph", result={"status": "published"}, platforms=("instagram",))
    fb = _stub("facebook-page", NotConfigured("no page token"), platforms=("facebook",))
    res = MetaPublisher(run, [_stub("upload-post", NotConfigured("x")), ig, fb]).publish_reel(envelope)
    assert res["status"] == "published" and res["missing_platforms"] == ["facebook"]


def test_unknown_on_second_platform_stops_and_reports_what_posted(run, envelope):
    ig = _stub("instagram-graph", result={"status": "published"}, platforms=("instagram",))
    fb = _stub("facebook-page", PublishUnknown("timeout"), platforms=("facebook",))
    res = MetaPublisher(run, [_stub("upload-post", PublishFailed("x")), ig, fb]).publish_reel(envelope)
    assert res["status"] == "unknown" and len(res["published"]) == 1


def _fb_api(calls, finish_exc=None):
    def request(method, url, timeout=60, **kw):
        calls.append((method, url.split("?")[0], kw.get("data") if isinstance(kw.get("data"), dict) else "<file>"))
        if "video_reels" in url and kw.get("data", {}).get("upload_phase") == "start":
            body = {"video_id": "v1", "upload_url": "https://rupload.facebook.com/video-upload/v26.0/v1"}
        elif "video_reels" in url and kw.get("data", {}).get("upload_phase") == "finish":
            if finish_exc:
                raise finish_exc
            body = {"success": True}
        elif "rupload" in url:
            body = {"success": True}
        else:
            body = {"status": {"video_status": "ready"}}
        r = MagicMock(ok=True, status_code=200)
        r.json.return_value = body
        return r
    return request


def test_facebook_page_reels_flow(monkeypatch, envelope):
    from src.publisher import FacebookPageReelsPublisher
    calls = []
    monkeypatch.setattr(requests, "request", _fb_api(calls))
    pub = FacebookPageReelsPublisher(token="t" * 20, page_id="123", version="v26.0", poll_interval=0)
    res = pub.publish(envelope)
    assert res["post_ids"] == {"facebook": "v1"}
    phases = [c[2].get("upload_phase") for c in calls if isinstance(c[2], dict) and "upload_phase" in c[2]]
    assert phases == ["start", "finish"]
    finish = [c for c in calls if isinstance(c[2], dict) and c[2].get("upload_phase") == "finish"][0]
    # Facebook's own text (release caption variation, 2026-12-05; round 2): the caption, then the title
    assert finish[2]["video_state"] == "PUBLISHED" and finish[2]["description"] == "Cap\n\nT"


def test_facebook_finish_timeout_is_unknown(monkeypatch, envelope):
    from src.publisher import FacebookPageReelsPublisher
    monkeypatch.setattr(requests, "request", _fb_api([], finish_exc=requests.Timeout("slow")))
    pub = FacebookPageReelsPublisher(token="t" * 20, page_id="123", version="v26.0", poll_interval=0)
    with pytest.raises(PublishUnknown):
        pub.publish(envelope)


def _photos(tmp_path, n):
    paths = []
    for i in range(n):
        p = tmp_path / f"s{i}.jpg"
        p.write_bytes(b"0")
        paths.append(str(p))
    return paths


def _recorded(folder, name, content):
    """A slide with its record (still_layout.json, as every run since still records has it) naming a credited
    photo: a real photo, so the request it goes in is judged by it (QF-65a/QF-65b)."""
    photos = folder.parent / "photos"
    photos.mkdir(exist_ok=True)
    (photos / "p.jpg").write_bytes(b"photo")
    (photos / "credits.json").write_text(json.dumps({"images": [{"file": "p.jpg", "license": "CC0"}]}), encoding="utf-8")
    (folder / name).write_bytes(content)
    side = folder / "still_layout.json"
    data = json.loads(side.read_text(encoding="utf-8")) if side.is_file() else {}
    data[name] = {"recipe": {"photo": str(photos / "p.jpg")}}
    side.write_text(json.dumps(data), encoding="utf-8")


def test_carousel_is_one_post_with_caption_and_max_ten(monkeypatch, run, tmp_path):
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, headers, data, files, timeout: calls.append((dict(data), len(files)))
                        or _response(200, {"success": True, "results": {"instagram": {"success": True, "url": "u"}}}))
    up = UploadPostPublisher(api_key="k" * 20, user="u")
    res = MetaPublisher(db=run, publishers=[up]).publish_photos("r1", "01_topic", "carousel", _photos(tmp_path, 12), caption="Cap")
    # Instagram's carousel takes ten; Facebook's grid gets its own request of five (platform audit, 2026-10-28;
    # item 3, 2026-11-03: four until then).
    # QF-65b (decisions QF-65b.md, operator 2026-11-12): these slides have no record and no video record to judge
    # them by, so Facebook (no AI label for photo posts) is not sent them (fail closed); Instagram's label is set.
    assert res["status"] == "published" and len(calls) == 1
    data, nfiles = calls[0]
    assert nfiles == 10 and data["title"] == "Cap" and "media_type" not in data and data["platform[]"] == "instagram"
    assert "facebook_no_story" not in data  # it would keep the post out of feeds (2026-10-25)
    assert data["is_ai_generated"] == "true" and "a still with no record" in res["held_platforms"]["facebook"]


def test_photos_need_upload_post(run, tmp_path):
    res = MetaPublisher(db=run, publishers=[]).publish_photos("r1", "01_topic", "carousel", _photos(tmp_path, 1))
    assert res["status"] == "failed" and "Upload-Post" in res["error"]


def test_reel_fields_map_to_each_platform(monkeypatch, envelope):
    captured = {}

    def fake_post(url, headers, data, files, timeout):
        captured.update(data=dict(data))
        return _response(200, {"success": True, "results": {"instagram": {"success": True}, "facebook": {"success": True}}})
    monkeypatch.setattr(requests, "post", fake_post)
    envelope["metadata"]["caption"] = "C" * 2000
    UploadPostPublisher(api_key="k" * 20, user="u").publish(envelope)
    d = captured["data"]
    # Facebook's text is its own (release caption variation, 2026-12-05; round 2: no title line above it): a caption
    # with nothing to reorder closes with the title
    assert d["instagram_title"] == "C" * 2000 and d["facebook_description"] == "C" * 2000 + "\n\nT"
    assert d["facebook_title"] == "T" and len(d["title"]) <= 255  # not the 2,000-char caption
    assert d["is_ai_generated"] == "true" and d["facebook_is_ai_generated"] == "true"


def test_unlicensed_voice_blocks_live_publication(monkeypatch, run, envelope, tmp_path):
    from src import config
    monkeypatch.setattr(config, "VOICE_REQUIRE_LICENSED", True)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    run_dir = tmp_path / "r1"
    run_dir.mkdir(parents=True, exist_ok=True)
    import json
    (run_dir / "voice.json").write_text(json.dumps({"provider": "edge-tts", "licensed": False}), encoding="utf-8")
    pub = _stub("a")
    res = MetaPublisher(run, [pub]).publish_reel(envelope, dry_run=False)
    assert res["status"] == "blocked_unlicensed"
    assert "Commercial Voice License Required" in res["error"]
    pub.publish.assert_not_called()


def test_licensed_voice_allows_live_publication(monkeypatch, run, envelope, tmp_path):
    from src import config
    monkeypatch.setattr(config, "VOICE_REQUIRE_LICENSED", True)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    run_dir = tmp_path / "r1"
    run_dir.mkdir(parents=True, exist_ok=True)
    import json
    (run_dir / "voice.json").write_text(json.dumps({"provider": "elevenlabs", "licensed": True}), encoding="utf-8")
    pub = _stub("a")
    res = MetaPublisher(run, [pub]).publish_reel(envelope, dry_run=False)
    assert res["status"] == "published"
    pub.publish.assert_called_once()



def test_documentary_goes_to_youtube_with_its_own_fields(monkeypatch, envelope):
    captured = {}

    def fake_post(url, headers, data, files, timeout):
        captured.update(data=data, files=set(files))
        return _response(200, {"success": True, "results": {"youtube": {"success": True, "url": "https://youtu.be/x"}}})

    monkeypatch.setattr(requests, "post", fake_post)
    doc = dict(envelope, platforms=["youtube"])
    doc["metadata"] = dict(envelope["metadata"], youtube_title="The 18-Story City Under Cappadocia" * 5,
                           description="Chapters\n0:00 Intro", tags=["history", "derinkuyu"])
    res = UploadPostPublisher(api_key="k" * 20, user="profile").publish(doc)
    data = dict(captured["data"])
    assert res["status"] == "published"
    assert [v for k, v in captured["data"] if k == "platform[]"] == ["youtube"]
    assert len(data["youtube_title"]) <= 100 and data["youtube_description"].startswith("Chapters")
    assert [v for k, v in captured["data"] if k == "tags[]"] == ["history", "derinkuyu"]
    assert data["containsSyntheticMedia"] == "true" and data["selfDeclaredMadeForKids"] == "false"
    assert data["categoryId"] == "27" and data["privacyStatus"] in ("public", "unlisted", "private")
    assert "instagram_title" not in data and "media_type" not in data          # none of the Reel fields
    assert captured["files"] == {"video", "thumbnail"}


def test_facebook_gets_its_own_carousel_copy_without_swipe_cues(monkeypatch, run, tmp_path):
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, headers, data, files, timeout: calls.append(
        (headers["Idempotency-Key"], [v for k, v in data if k == "platform[]"], [f[1][1].read() for f in files]))
        or _response(200, {"success": True, "results": {"instagram": {"success": True, "url": "u"}}}))
    ig, fb = tmp_path / "carousel", tmp_path / "carousel_fb"
    ig.mkdir(); fb.mkdir()
    slides = []
    for i in range(1, 4):   # each slide with its record (QF-65b: a slide without one is judged by its run's video)
        _recorded(ig, f"carousel_slide_{i:02d}.jpg", b"IG")
        _recorded(fb, f"carousel_slide_{i:02d}.jpg", b"FB")
        slides.append(str(ig / f"carousel_slide_{i:02d}.jpg"))
    up = UploadPostPublisher(api_key="k" * 20, user="u")
    res = MetaPublisher(db=run, publishers=[up]).publish_photos("r1", "01_topic", "carousel", slides, caption="Cap")
    assert res["status"] == "published" and len(calls) == 2
    assert calls[0][:2] == ("r1-carousel-1", ["instagram"])  # the swipe copy, under the key it always had
    assert calls[1][:2] == ("r1-carousel-facebook-1", ["facebook"])
    assert calls[0][2] == [b"IG"] * 3 and calls[1][2] == [b"FB"] * 3  # Facebook's request carries its own copy


def test_a_dry_run_records_the_real_plan_for_each_platform(run, tmp_path):
    # Dry runs skipped Stories and carousels, so the Facebook carousel copy was never exercised before a post.
    ig, fb = tmp_path / "carousel", tmp_path / "carousel_fb"
    ig.mkdir(); fb.mkdir()
    slides = []
    for i in (1, 2):   # each slide with its record (QF-65b: a slide without one is judged by its run's video)
        _recorded(ig, f"carousel_slide_{i:02d}.jpg", b"0")
        _recorded(fb, f"carousel_slide_{i:02d}.jpg", b"0")
        slides.append(str(ig / f"carousel_slide_{i:02d}.jpg"))
    res = MetaPublisher(db=run, publishers=[]).publish_photos("r1", "01_topic", "carousel", slides, dry_run=True)
    assert res == {"status": "simulated", "posted_parts": 0, "planned_parts": 2}
    rows = [json.loads(p["response_payload_json"]) for p in run.list_publications("r1")]
    assert [(r["request_id"], r["platforms"]) for r in rows] == [("r1-carousel-1", ["instagram"]),
                                                                  ("r1-carousel-facebook-1", ["facebook"])]
    assert all("carousel_fb" in p for p in rows[1]["photos"])


def test_a_partial_publish_names_each_failed_platforms_reason_and_carries_it():
    # 2026-10-24: only "failed=['instagram']" survived; the cause was lost and nothing could target the retry.
    from src.publisher import PublishUnknown, UploadPostPublisher
    results = [{"platform": "facebook", "success": True, "post_url": "https://fb/1"},
               {"platform": "instagram", "success": False, "error": "Media processing failed (code 2207026)"}]
    try:
        UploadPostPublisher._summarize(results, {"results": results})
    except PublishUnknown as e:
        assert "instagram: Media processing failed (code 2207026)" in str(e)
        assert e.failed == {"instagram": "Media processing failed (code 2207026)"} and e.ok == {"facebook": "https://fb/1"}
    else:
        raise AssertionError("a partial publish must stay unknown")


def test_a_published_short_does_not_make_the_dead_thumbnail_request(db, monkeypatch, tmp_path):
    # QF-83: keep the Short's successful receipt without the automatic thumbnail call.
    from types import SimpleNamespace
    from src.publisher import MetaPublisher
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(b"\xff\xd8" + b"0" * 1000)
    calls = []
    uploader = SimpleNamespace(
        publish_short=lambda envelope: {"status": "published", "post_urls": {"youtube": "https://www.youtube.com/watch?v=y6_GqrOprXE"}},
        set_youtube_thumbnail=lambda video_id, image: calls.append((video_id, image.name)) or {"set": True, "error": None})
    service = MetaPublisher.__new__(MetaPublisher)
    service.db, service.publishers = db, [uploader]
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_y", topic)
    envelope = {"topic_id": topic, "run_id": "run_y", "media": {"thumbnail_path": str(cover)}, "metadata": {}}
    out = service.publish_short(envelope)
    assert calls == [] and out["status"] == "published" and "thumbnail" not in out
    recorded = db.list_publications("run_y")[-1]
    assert recorded["channel"] == "youtube-shorts" and recorded["status"] == "published"
    assert '"thumbnail"' not in recorded["response_payload_json"]


def test_set_youtube_thumbnail_respects_the_size_limit_and_reports_refusals(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from src.publisher import UploadPostPublisher
    up = UploadPostPublisher(api_key="k", user="RelicAndRiddle", base_url="https://api.upload-post.com/api")
    big = tmp_path / "big.jpg"
    big.write_bytes(b"0" * (2 * 1024 * 1024 + 1))
    assert up.set_youtube_thumbnail("vid", big)["set"] is False
    small = tmp_path / "small.jpg"
    small.write_bytes(b"\xff\xd8" + b"0" * 10)
    import src.publisher as pub
    monkeypatch.setattr(pub.requests, "post", lambda *a, **k: SimpleNamespace(status_code=403, json=lambda: {"error": "custom thumbnails require a verified channel", "youtube_status": 403}, text=""))
    res = up.set_youtube_thumbnail("vid", small)
    assert res["set"] is False and "verified channel" in res["error"]
    monkeypatch.setattr(pub.requests, "post", lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: {"success": True, "video_id": "vid", "thumbnails": {"high": {"url": "u"}}}, text=""))
    assert up.set_youtube_thumbnail("vid", small) == {"set": True, "error": None, "thumbnails": {"high": {"url": "u"}}}


def test_a_facebook_failure_after_instagram_took_the_carousel_is_unknown(monkeypatch, run, tmp_path):
    """A carousel goes in two requests, Instagram's first: once one is out, a refused second is no clean failure."""
    responses = iter([_response(200, {"success": True, "results": {"instagram": {"success": True}}}),
                      _response(400, {"success": False, "message": "bad"})])
    monkeypatch.setattr(requests, "post", lambda *a, **k: next(responses))
    folder = tmp_path / "carousel"
    folder.mkdir()
    slides = [folder / f"carousel_slide_{i:02d}.jpg" for i in (1, 2, 3)]
    for slide in slides:
        _recorded(folder, slide.name, b"IG")
    up = UploadPostPublisher(api_key="k" * 20, user="u")
    res = MetaPublisher(db=run, publishers=[up]).publish_photos("r1", "01_topic", "carousel", [str(s) for s in slides],
                                                                caption="c")
    assert res["status"] == "unknown" and res["posted_parts"] == 1
