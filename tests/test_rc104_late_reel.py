"""N31. A Reel may reach the two sites minutes after the upload poll gave up."""
import json

import pytest

from src import control, posting_view, publisher


@pytest.fixture
def late(db, monkeypatch):
    db.create_run("late", "01_topic")
    db.update_run("late", "publish_unknown")
    db.set_setting(control.RUNS_DRY_KEY, "false")
    monkeypatch.setattr(posting_view, "reel_targets", lambda: ["instagram", "facebook"])
    up = publisher.UploadPostPublisher(api_key="", user="example")
    monkeypatch.setattr(up, "configured", lambda: True)

    def timed_out(envelope):
        error = publisher.PublishUnknown("timeout")
        error.request_id = "provider-123"
        raise error

    monkeypatch.setattr(up, "publish", timed_out)
    meta = publisher.MetaPublisher(db, [up])
    monkeypatch.setattr(meta, "voice_gate", lambda *a: {"blocked": False})
    result = meta.publish_reel({"run_id": "late", "topic_id": "01_topic", "platforms": ["instagram", "facebook"]})
    assert result["status"] == "unknown"
    monkeypatch.setattr(up, "publish", lambda *a: pytest.fail("attempted to resend a Reel"))
    return up


def test_timeout_keeps_request_and_profile(db, late):
    receipt, = db.list_publications("late")
    said = json.loads(receipt["response_payload_json"])
    assert said["reel_lookup"] == {"request_id": "provider-123", "profile": "example"}


def item(site, **other):
    return {**dict(request_id="provider-123", profile_username="example", media_type="video",
                   platform=site, success=True, post_url="https://www." + site + ".com/reel/123/"), **other}


def test_late_both_sites_after_restart(db, late, monkeypatch):
    from src import reel_history
    saved = db.list_publications("late")
    asked = []

    def history(key, *a, **kw):
        asked.append(key)
        return {"history": [item("instagram"), item("facebook")]}

    monkeypatch.setattr(late, "upload_history", history)
    reopened = publisher.MetaPublisher(db, [late])
    text, rows = reel_history.screen(db, "late", reopened.publishers, dry=False)
    assert "Instagram" in text and "Facebook" in text and text.count("reported success") == 2
    assert "www.facebook.com/reel/123/" in text and "Do not resend" in text
    assert asked == ["provider-123"]
    assert db.list_publications("late") == saved and not db.upload_answer("late")
    assert not posting_view.on_record(db, "late")
    assert db.get_run("late")["status"] == "publish_unknown"
    assert all(b["callback_data"].startswith("cpost:") for row in rows for b in row)


@pytest.mark.parametrize("change", [
    {"profile_username": "other"}, {"profile_username": None}, {"request_id": "different"},
    {"request_id": None}, {"platform": "youtube"}, {"media_type": "photo"}, {"success": "true"},
    {"success": False}, {"success": None},
])
def test_mixed_or_unrelated(db, late, monkeypatch, change):
    from src import reel_history
    response = {"history": [item("instagram"), item("facebook", **change)]}
    monkeypatch.setattr(late, "upload_history", lambda *a, **kw: response)
    text, _ = reel_history.screen(db, "late", [late], dry=False)
    assert text.count("reported success") == 1
    assert "www.instagram.com" in text and "www.facebook.com" not in text
    assert "Facebook" in text and "Do not resend" in text
    assert db.upload_answer("late") is None and not posting_view.on_record(db, "late")


@pytest.mark.parametrize("case", ["answered", "dry", "profile", "missing", "replaced", "process", "simulated"])
def test_no_remote_lookup(db, late, monkeypatch, case):
    from src import reel_history
    monkeypatch.setattr(late, "upload_history", lambda *a, **kw: pytest.fail("unexpected lookup"))
    if case == "answered":
        db.record_publication("01_topic", "late", db.UPLOAD_ANSWER_CHANNEL, "published", {})
    if case == "profile":
        late.user = "other"
    if case == "dry":
        db.set_setting(control.RUNS_DRY_KEY, "true")
    if case == "missing":
        db.record_publication("01_topic", "late", "upload-post", "unknown", {})
    if case == "replaced":
        db.update_run("late", "published")
    if case == "simulated":
        db.record_publication("01_topic", "late", "dry-run", "simulated", {})
    text, _ = reel_history.screen(db, "late", [late], dry=case == "process")
    assert "reported success" not in text


def test_answer_during_check(db, late, monkeypatch):
    from src import reel_history

    def history(*a, **kw):
        db.record_publication("01_topic", "late", db.UPLOAD_ANSWER_CHANNEL, db.NOT_POSTED, {})
        return {"history": [item("instagram")]}

    monkeypatch.setattr(late, "upload_history", history)
    text, _ = reel_history.screen(db, "late", [late], dry=False)
    assert "reported success" not in text
    assert db.upload_answer("late") == db.NOT_POSTED


@pytest.mark.parametrize("history", [
    None, {}, {"history": None}, {"history": "bogus"}, {"history": []},
    {"history": [item("facebook"), item("facebook", success=False)]},
    {"in_progress": [item("facebook")], "history": []},
])
def test_no_usable_proof(db, late, monkeypatch, history):
    from src import reel_history
    monkeypatch.setattr(late, "upload_history", lambda *a, **kw: history)
    text, _ = reel_history.screen(db, "late", [late], dry=False)
    assert "reported success" not in text and "Do not resend" in text


def test_render_no_untrusted_links(db, late, monkeypatch):
    from src import reel_history
    response = {"history": [item("facebook", post_url="https://www.facebook.com.invalid/reel/abc/",
                                 error_message="internal"), item("instagram", post_url="<bad>")]}
    monkeypatch.setattr(late, "upload_history", lambda *a, **kw: response)
    text, _ = reel_history.screen(db, "late", [late], dry=False)
    assert "internal" not in text and "invalid" not in text and "<bad>" not in text
    assert "href" not in text


def test_posting_lookup_route(db, late, monkeypatch):
    from src import reel_history, telegram_ui
    monkeypatch.setattr(late, "upload_history", lambda *a, **kw: {"history": [item("instagram")]})
    run = db.run_key("late")
    db.add_scheduled_post("late", "reel", None, [], status="unknown")
    _, buttons = posting_view.posting_episode(db, "late")
    assert [b["callback_data"] for row in buttons for b in row if b.get("text") == "🔎 Check Reel history"] == [
        "v2.reelhistory:" + run]
    assert "v2.reelhistory" in telegram_ui.UPLOADS & telegram_ui.NOT_REPLAYABLE & telegram_ui.OPENS_ONLY
    actions = {"v2.reelhistory": lambda r: reel_history.screen(db, r, [late], dry=False)}
    handler = control.make_command_handler(db, lambda: None, lambda: "no", run_actions=actions)
    text, _ = handler("v2.reelhistory", run)
    assert "reported success" in text
    assert db.get_run("late")["status"] == "publish_unknown"
    assert db.list_scheduled_posts(("unknown",), run_id="late")
