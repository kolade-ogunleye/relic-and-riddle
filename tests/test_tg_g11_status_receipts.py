"""TG group 11 (2026-12-06): status and receipt truth, QF-198, 194, 196, 195, 221 and 218.

What the bot says was posted, booked, running or staged must be what the database, the ledgers and the files hold.
Taps go through the bot's own dispatch (TelegramApprovalBot._process_update into the real command handler) where a
tap exists; each test asserts what is persisted and what Telegram was asked to show."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src import config, control, notifications
from tests import test_tg_g2_posting_consent as g2
from tests.test_tg_g2_posting_consent import _failed_reel, _said, _yes
from tests.test_ui02_receipt_and_v2_card import _final, _publishing_coordinator, v2_review

from tests import test_daemon_wiring as wiring

daemon_env = wiring.daemon_env   # the daemon's stand-ins (scheduler, bot, coordinator), used by name below
chat, live = g2.chat, g2.live   # G2's fixtures (the G1 review chat, its posting actions), used by name below


def _callback(data, mid=700):
    return {"callback_query": {"id": f"g11-{data}", "data": data, "from": {"id": 555, "first_name": "Op"},
                               "message": {"message_id": mid, "chat": {"id": 555}}}}


# ------------------------------------------------------------------------------------------------ QF-198
@pytest.mark.parametrize("mode", ["dry_run", "live"])
def test_qf198_an_approval_with_no_undo_states_the_runs_frozen_mode(db, tmp_path, monkeypatch, mode):
    """A dry run approved with Undo off said "release check and publishing under way"."""
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 0)
    bot, calls, key = v2_review(db, tmp_path, monkeypatch, "v2dry")
    db.set_setting("run_mode:v2dry", mode)
    from src import publishable
    run = db.get_run("v2dry")
    root = Path(run["master_video_path"]).parent   # the card's record of what Approve does, in that mode
    posted = publishable.card_record(run["script_payload"], db, root, topic_id=run["topic_id"],
                                     posting="dry_run" if mode == "dry_run" else "now")
    publishable.save_record(db, "v2dry", posted, release=json.loads((root / "release_report.json").read_text()))
    handle = control.make_command_handler(db, lambda: None, lambda: "")
    bot._process_update(_callback(f"approve:{key}"), handle)
    bot.drain()
    caption = next(kw["data"]["caption"] for m, kw in calls if m == "editMessageCaption")
    assert db.get_approval("v2dry")["decision"] == "approved"
    if mode == "dry_run":
        assert caption == "✅ Approved by Op · dry run: nothing will be posted"
    else:
        assert caption == "✅ Approved by Op · release check and publishing under way"


def _stills_bot(db, monkeypatch, tmp_path, stories, slides):
    from tests.test_ui02_receipt_and_v2_card import offline_bot
    bot, _ = offline_bot(db, monkeypatch)
    root = tmp_path / "album"
    (root / "stories").mkdir(parents=True)
    (root / "carousel").mkdir()
    for i in range(stories):
        Image.new("RGB", (4, 4)).save(root / "stories" / f"story_{i + 1:02d}.jpg")
    for i in range(slides):
        Image.new("RGB", (4, 4)).save(root / "carousel" / f"carousel_slide_{i + 1:02d}.jpg")
    (root / "master.mp4").write_bytes(b"v")
    Image.new("RGB", (4, 4)).save(root / "thumbnail_cover.jpg")
    albums = []
    monkeypatch.setattr(bot, "_album", lambda items: albums.append(items) or list(range(len(items))))
    monkeypatch.setattr(bot, "send_chat_action", lambda *a: None)
    from src import telegram_bot
    monkeypatch.setattr(telegram_bot, "scene_strip", lambda *a: None)
    monkeypatch.setattr(telegram_bot, "illustration_review_items", lambda *a: [])
    assets = {"thumbnail_cover.jpg": "x", "master.mp4": "y"}
    return bot, root, assets, albums


@pytest.mark.parametrize("dry", [True, False], ids=["dry", "live"])
def test_qf198_the_review_album_names_only_existing_parts_and_a_dry_run_posts_nothing(db, tmp_path, monkeypatch, dry):
    """A dry review with no carousel said "Also posted on approval ... 0-slide carousel". Story pictures an
    earlier release drew are in no album."""
    bot, root, assets, albums = _stills_bot(db, monkeypatch, tmp_path, stories=2, slides=0)
    bot._send_review_media(root / "master.mp4", root / "thumbnail_cover.jpg", {"title": "T"}, assets, dry=dry)
    said = json.dumps([[i.get("caption") for i in album] for album in albums], ensure_ascii=False)
    assert "0-slide" not in said and "carousel" not in said and "Stor" not in said
    bot, root, assets, albums = _stills_bot(db, monkeypatch, tmp_path / "b", stories=1, slides=3)
    bot._send_review_media(root / "master.mp4", root / "thumbnail_cover.jpg", {"title": "T"}, assets, dry=dry)
    assert len(albums[-1]) == 3 and albums[-1][0]["caption"] == (
        "Dry-run preview · the 3-slide carousel. Nothing is posted." if dry else
        "Also posted on approval: the 3-slide carousel")


def test_r6_2_a_failed_short_is_upload_posts_word_on_the_receipt_and_the_card(db, tmp_path, monkeypatch):
    """Review round 6 (R6-2): Upload-Post's "failed" for the Short is not YouTube refusing it (operator ruling
    2026-12-19). The receipt, the Runs line and the review card's stamp say "Upload-Post says it failed" in its own
    words and send you to YouTube Studio: never a ❌ "not posted", never its answer dumped."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    reel = {"status": "published", "post_urls": {"facebook": "https://f/1", "instagram": "https://i/1"}}
    coord, _, _ = _publishing_coordinator(db, tmp_path, monkeypatch, reel)
    topic = db.get_run("ui02")["topic_id"]

    def short(envelope, dry_run=False):   # the publisher records the Short's failed outcome, as it does live
        db.record_publication(topic, "ui02", "youtube-shorts", "failed", {"error": "rejected"})
        return {"status": "failed", "reason": "Daily upload limit reached",
                "error": "Upload-Post rejected the Short (400): {'success': False, 'limits': {'daily': 10}}"}
    coord.publisher.publish_short = short
    coord.publish_run("ui02")
    assert coord.telegram_bot.notes[-1] == ("⚠️ Fixture partly confirmed · Instagram Reel and Facebook Reel; YouTube "
                                            "Short unconfirmed: check before retrying")
    receipt = _final(coord.telegram_bot)
    assert "⚠️ YouTube Short: not confirmed (Upload-Post says it failed: Daily upload limit reached)" in receipt
    stamp = coord.telegram_bot.stamp
    assert stamp.startswith("⚠️ <b>Approved · posted, partly unconfirmed</b>"), stamp
    assert ("⚠️ YouTube Short: Upload-Post says it failed (Daily upload limit reached), which is not YouTube refusing "
            "it: look in YouTube Studio before retrying") in stamp
    for text in (receipt, stamp):
        assert "❌" not in text and "not posted" not in text.lower() and "{" not in text


def test_qf198_a_live_reel_with_an_unknown_short_says_the_same_everywhere(db, tmp_path, monkeypatch):
    """Facebook and Instagram posted, the Short unknown: Runs said "not YouTube Short" and the stamp ❌."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    reel = {"status": "published", "post_urls": {"facebook": "https://f/1", "instagram": "https://i/1"}}
    coord, _, _ = _publishing_coordinator(db, tmp_path, monkeypatch, reel)
    topic = db.get_run("ui02")["topic_id"]

    def short(envelope, dry_run=False):   # the publisher records the Short's unknown outcome, as it does live
        db.record_publication(topic, "ui02", "youtube-shorts", "unknown", {"error": "timeout"})
        return {"status": "unknown", "error": "no answer in 120 s"}
    coord.publisher.publish_short = short
    coord.publish_run("ui02")
    runs_line = coord.telegram_bot.notes[-1]
    assert runs_line == ("⚠️ Fixture partly confirmed · Instagram Reel and Facebook Reel; YouTube Short "
                         "unconfirmed: check before retrying")
    receipt = _final(coord.telegram_bot)
    assert receipt.startswith("⚠️ <b>Posted, partly unconfirmed</b>")
    assert "⚠️ YouTube Short: not confirmed" in receipt and "❌" not in receipt
    stamp = coord.telegram_bot.stamp
    assert stamp.startswith("⚠️ <b>Approved · posted, partly unconfirmed</b>") and "❌" not in stamp
    assert "⚠️ YouTube Short: unconfirmed (no answer in 120 s); check YouTube before retrying" in stamp
    from src.posting_view import SHORT_UNCONFIRMED, posting_episode
    text, rows = posting_episode(db, "ui02")
    assert SHORT_UNCONFIRMED in text and "not posted" not in text
    assert not any(b["callback_data"].startswith(("ytshort", "retryreel")) for row in rows for b in row)


def test_qf198_an_ambiguous_post_short_now_is_unconfirmed_never_not_posted(live, monkeypatch):
    """The manual Short action said "Short not posted (unknown)" after an ambiguous response."""
    monkeypatch.setattr("src.config.BOT_RUNS_DRY", False)   # a live service, production's shape (r3 L-a)
    _failed_reel(live, monkeypatch)
    live.db.record_publication(live.db.get_run("rev_a")["topic_id"], "rev_a", "reel-retry", "published",
                               {"retry": "retry1-instagram", "platforms": ["instagram"]})
    monkeypatch.setattr(live.co, "_binding_problem", lambda *a, **k: None)

    def short(envelope, dry_run=False):   # the publisher records the Short's unknown outcome, as it does live
        live.db.record_publication(live.db.get_run("rev_a")["topic_id"], "rev_a", "youtube-shorts", "unknown",
                                   {"error": "timeout"})
        return {"status": "unknown", "error": "timeout"}
    live.co.publisher.publish_short = short
    _, buttons = live.tap(f"ytshortask:{live.db.run_key('rev_a')}")
    said, _ = live.tap(_yes(buttons, "ytshort"))
    assert "YouTube Short unconfirmed (timeout). Check YouTube Studio before retrying" in said
    assert "not posted" not in said


def test_qf198_a_partial_receipt_opens_posting_and_a_corrected_success_moves_to_info(live, monkeypatch):
    """The clean chat's partial receipt had no way to its episode, and a Retry that reached the missing platform
    left it in Needs you as "posted with problems"."""
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    _failed_reel(live, monkeypatch)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    receipt = live.chat.bot.create_publish_receipt("rev_a", "T", platforms=["instagram", "facebook"],
                                                   initial={"facebook": {"status": "live"},
                                                            "instagram": {"status": "failed", "error": "refused"}})
    receipt.finalize()
    item = notifications.open_item(live.db, "posted:rev_a")
    assert item["section"] == notifications.NEEDS
    assert [a["callback_data"] for a in item["actions"]] == [f"cpost:{live.db.run_key('rev_a')}"]
    _, buttons = live.tap(f"retryreelask:{live.db.run_key('rev_a')}")
    live.tap(_yes(buttons, "retryreel"))
    assert [c[:2] for c in live.co.publisher.calls] == [("reel", ["instagram"])]
    item = notifications.open_item(live.db, "posted:rev_a")
    assert item["section"] == notifications.INFO and item["title"] == "Posted"
    assert "Every part it missed is now posted" in item["body"]


# ------------------------------------------------------------------------------------------------ QF-194
def _every_topic(db, status):
    for t in db.list_all_topics():
        db.record_topic_status(t["id"], status)


def _empty_item(db):
    from src import notice_conditions
    return next((c for c in notice_conditions.current(db) if c["key"].endswith("empty-queue")), None)


def test_qf194_failed_topics_with_no_publication_are_never_every_topic_published(db, monkeypatch):
    """Three failed topics and zero publications produced "every topic has been published"."""
    import main
    from src.db import QueueEmpty
    _every_topic(db, "failed")
    assert sum(t.get("times_published") or 0 for t in db.list_all_topics()) == 0
    with pytest.raises(QueueEmpty) as refused:
        db.ranked_topics()
    n = len(db.list_all_topics())
    assert str(refused.value) == (f"Nothing is queued; {n} set aside by an earlier run (failed, cancelled, rejected "
                                  "or short of sources) can be restored from Queue.")
    item = _empty_item(db)
    assert item["title"] == "No topic is ready" and "set aside" in item["body"]
    said = []
    bot = type("B", (), {"notify": lambda self, text, **kw: said.append((text, kw)) or True})()
    main.say_queue_empty(bot, {"status": "queue_empty", "detail": str(refused.value)})
    text, kw = said[0]
    assert "every topic has been published" not in text and "No video today" in text and "No topic is ready" in text
    assert "set aside by an earlier run" in text
    assert [b["callback_data"] for b in kw["buttons"]][0] == "qrefresh:"


def test_qf194_a_stale_in_production_topic_is_selectable_so_no_skip_is_claimed(db):
    """A stale in_production topic was selectable while the condition said runs would be skipped."""
    _every_topic(db, "archived")
    stale = db.list_all_topics()[0]["id"]
    db.record_topic_status(stale, "in_production")
    with db._conn() as conn:
        conn.execute("UPDATE topics SET updated_at = '2020-01-01T00:00:00+00:00' WHERE id = ?", (stale,))
    assert [t["id"] for t in db.ranked_topics()] == [stale]   # the selector picks it
    assert _empty_item(db) is None


def test_qf194_a_photo_blocked_queue_says_the_selectors_reason(db):
    import main
    said = []
    bot = type("B", (), {"notify": lambda self, text, **kw: said.append(text) or True})()
    main.say_queue_empty(bot, {"status": "queue_empty",
                               "detail": "No queued topic has an approved photo pool; see `python main.py assets "
                                         "review`."})
    assert "No topic is ready. No queued topic has an approved photo pool" in said[0]
    assert "published" not in said[0]


def test_qf194_a_cancelled_render_says_its_topic_is_set_aside_as_committed(db, monkeypatch):
    """A cancelled render left its topic cancelled while saying it was back in the queue."""
    from src import notifications
    from tests.test_ui01c_progress_panel import a_run
    from tests.test_ui01c_progress_panel import make_bot as progress_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake = progress_bot(db, monkeypatch)
    run = a_run(db, "c194")
    mid = bot.send_progress_card(run, "Title")
    db.update_run(run, "cancelled")
    db.record_topic_status(db.get_run(run)["topic_id"], "cancelled", run_id=run)
    bot.finish_progress_card(mid, "Title", run, success=False)
    [item] = [i for i in notifications.recent(db) if i["dedupe_key"].startswith("cancel:")]   # rc92: What happened
    assert "back in the queue" not in item["body"]
    assert item["body"].endswith("The topic is set aside: restore it from Queue.")


def test_qf194_a_failed_publish_never_promises_an_automatic_requeue(db, tmp_path, monkeypatch):
    coord, alerts, _ = _publishing_coordinator(db, tmp_path, monkeypatch, {"status": "failed", "error": "all down"})
    coord.topic_engine.record_status = lambda tid, status, run_id=None: db.record_topic_status(tid, status,
                                                                                              run_id=run_id)
    coord.publish_run("ui02")
    topic = db.get_topic_by_id(db.get_run("ui02")["topic_id"])
    assert topic["status"] == "failed"
    assert "goes back in the queue" not in alerts[0]
    assert "Nothing was posted. The topic is set aside: restore it from Queue." in alerts[0]


def test_qf194_deadline_details_show_the_stored_reason_and_checkpoint(db, tmp_path, monkeypatch):
    """Reviews said "their Details say why" for a timed_out render; Details opened "How it did" (a clean audit) and
    History reported zero blocked."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path, raising=False)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("t194", topic)
    (tmp_path / "t194").mkdir()
    (tmp_path / "t194" / "master.mp4").write_bytes(b"m")
    db.update_run("t194", "timed_out", error="Passed its 90-minute production deadline and stopped at a stage "
                                             "boundary.", master_video_path=tmp_path / "t194" / "master.mp4")
    handle = control.make_command_handler(db, lambda: None, lambda: "")
    from tests.test_ui01b_dashboard_in_place import make_bot
    bot, wire = make_bot(db, monkeypatch)
    wire.messages[42] = {"text": "a card"}
    before = len(wire.calls)
    bot._process_update({"callback_query": {"id": "q194", "data": f"chist:{db.run_key('t194')}", "from": {"id": 7},
                                            "message": {"message_id": 42, "chat": {"id": 100}}}}, handle)
    shown = "\n".join(str(d.get("text") or "") for _, d in wire.calls[before:])
    assert "Stopped at its deadline" in shown and "How it did" not in shown and "self-audit" not in shown
    assert "Passed its 90-minute production deadline" in shown
    assert "It stopped before its script passed the fact check" in shown   # its checkpoint, as kept_line says it
    text, _ = control.review_history(db)
    assert "1 blocked" in text


def test_qf194_an_unidentified_exit_makes_no_posting_claim(db, monkeypatch):
    from src import notifications
    from tests.test_ui01c_progress_panel import a_run
    from tests.test_ui01c_progress_panel import make_bot as progress_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, _ = progress_bot(db, monkeypatch)
    run = a_run(db, "gone194")
    bot.send_progress_card(run, "Title")
    with db._conn() as conn:
        conn.execute("DELETE FROM runs WHERE run_id = ?", (run,))
    import time
    assert bot.reap_progress_panels(now=time.time() + 31) == 1
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"].startswith("fail:")]
    assert "Nothing was posted" not in item["body"] and "back in the queue" not in item["body"]
    assert "no longer recorded" in item["body"]


# ------------------------------------------------------------------------------------------------ QF-196
def _due_carousel(live, monkeypatch, files=True):
    """A published Reel whose carousel has reached its slot, its slides on disk (or not)."""
    root, _ = g2._approved(live.chat)
    live.db.update_run("rev_a", "published", thumbnail_grid_path=root / "thumbnail_cover.jpg")
    folder = root / "carousel"
    folder.mkdir(exist_ok=True)
    slides = [folder / "carousel_slide_01.jpg", folder / "carousel_slide_02.jpg"]
    if files:
        for f in slides:
            Image.new("RGB", (4, 4)).save(f)
    else:
        for f in slides:
            f.unlink(missing_ok=True)
    post_id = live.db.add_scheduled_post("rev_a", "carousel", None, [str(f) for f in slides], status="waiting")
    monkeypatch.setattr(live.co, "_carousel_request", lambda *a, **k: ("caption", ""))
    monkeypatch.setattr(live.co, "_binding_problem", lambda *a, **k: None)
    monkeypatch.setattr(live.co, "_may_post", lambda run_id: True)
    sent = []

    def publish_photos(run_id, topic_id, kind, photos, caption="", platforms=None, retry_tag="", **kw):
        sent.append((kind, list(photos), platforms, retry_tag))
        return live.outcomes.pop(0)
    live.co.publisher.publish_photos = publish_photos
    post = next(p for p in live.db.list_scheduled_posts(("waiting",)) if p["id"] == post_id)
    return post, sent


def _pass(live, post):
    live.co._post_photos(post, live.db.get_run(post["run_id"]), "carousel")


def _items(db, key):
    return [i for i in notifications.open_items(db) if i["dedupe_key"] == key]


def test_qf196_a_missing_booked_slide_raises_one_incident_linked_to_its_booking(live, monkeypatch):
    """At a due slot with missing files the booking became failed with zero notices."""
    live.outcomes = []
    post, sent = _due_carousel(live, monkeypatch, files=False)
    _pass(live, post)
    _pass(live, post)   # the posting loop's next pass: still one incident
    booking = next(p for p in live.db.list_scheduled_posts(("failed",)) if p["id"] == post["id"])
    assert booking["detail"]["error"] == "image files are missing" and sent == []
    [item] = _items(live.db, f"post-failed:{post['id']}")
    assert item["section"] == notifications.NEEDS and item["run_id"] == "rev_a"
    assert "booked image files are missing" in item["title"] + item["body"]
    assert [a["callback_data"] for a in item["actions"]] == [f"cpost:{live.db.run_key('rev_a')}"]


def test_qf196_an_unconfigured_provider_opens_repair_and_never_offers_retry(live, monkeypatch):
    """An unconfigured upload provider produced Retry; tapping it made zero further provider calls."""
    live.outcomes = [{"status": "failed", "error": "Upload-Post is not configured (needed for carousels)"}]
    post, sent = _due_carousel(live, monkeypatch)
    _pass(live, post)
    [item] = _items(live.db, f"post-failed:{post['id']}")
    actions = [a["callback_data"] for a in item["actions"]]
    assert actions == ["caccounts:", f"cpost:{live.db.run_key('rev_a')}"]
    assert not any(a.startswith("retrypost") for a in actions)
    from src.posting_view import posting_episode
    _, rows = posting_episode(live.db, "rev_a")
    assert not any(b["callback_data"].startswith("retrypost") for row in rows for b in row)


def test_qf196_a_recorded_failed_platform_offers_retry_and_it_retries_that_platform(live, monkeypatch):
    live.outcomes = [{"status": "failed", "error": "instagram refused", "failed": {"instagram": "refused"},
                      "posted_parts": 0},
                     {"status": "published", "post_urls": {"instagram": "https://i/s"}, "posted_parts": 1}]
    post, sent = _due_carousel(live, monkeypatch)
    _pass(live, post)
    [item] = _items(live.db, f"post-failed:{post['id']}")
    assert [a["callback_data"] for a in item["actions"]] == [f"retrypostask:{post['id']}"]
    _, buttons = live.tap(f"retrypostask:{post['id']}")
    live.tap(_yes(buttons, "retrypost"))
    assert len(sent) == 2 and sent[1][2] == ["instagram"] and sent[1][3].startswith("retry1-")
    assert next(p for p in live.db.list_scheduled_posts(("published",)) if p["id"] == post["id"])


# ------------------------------------------------------------------------------------------------ QF-195
def test_qf195_an_uploading_carousel_beside_a_cancelled_tiktok_keeps_each_parts_state(live, monkeypatch):
    """With a published Reel, an uploading carousel and a cancelled TikTok, Episode said both followers were cancelled
    and offered to book them again."""
    _failed_reel(live, monkeypatch)
    reel = next(p for p in live.db.list_scheduled_posts(("failed",)) if p["kind"] == "reel")
    live.db.update_scheduled_post(reel["id"], "published", detail={"posted_at": "2026-12-01T18:00:00+00:00"})
    tiktok = live.db.add_scheduled_post("rev_a", "tiktok", "2026-12-01T20:00:00+00:00", [])
    car = live.db.add_scheduled_post("rev_a", "carousel", "2026-12-02T18:00:00+00:00", [])
    live.db.update_scheduled_post(car, "posting")
    live.db.update_scheduled_post(tiktok, "cancelled", detail={"reason": "cancelled by the operator"})
    text, buttons = live.tap(f"cpost:{live.db.run_key('rev_a')}")
    assert "cancelled with the failed slot" not in text and "arousel and TikTok:" not in text
    assert not any(b.startswith(("rebook", "rebookask")) for b in buttons)
    from src.posting_view import STATUS
    assert f"Carousel</b> · {STATUS['posting']}" in text and "TikTok</b> · cancelled" in text
    before = live.db.list_scheduled_posts(("pending", "waiting", "posting", "cancelled"), run_id="rev_a")
    _, asked = live.tap(f"rebookask:{live.db.run_key('rev_a')}")      # an older Book again button
    if any(b.startswith("rebook:") for b in asked):
        live.tap(_yes(asked, "rebook"))
    assert live.db.list_scheduled_posts(("pending", "waiting", "posting", "cancelled"), run_id="rev_a") == before


def test_qf195_cancelling_a_gate_held_reel_never_promises_post_for_real(live, monkeypatch):
    """Cancelling a gate-held Reel promised Post for real, which the next screen refused."""
    root, _ = g2._approved(live.chat)
    (root / "release_report.json").write_text(json.dumps(
        {"checks": [{"name": "visual_checks", "status": "fail",
                     "detail": [{"issue": "beat 2: caption clipped at the edge", "severity": "major"}]}]}),
        encoding="utf-8")
    live.db.update_run("rev_a", "scheduled")
    reel = live.db.add_scheduled_post("rev_a", "reel", "2026-12-24T23:00:00+00:00", [])
    live.actions["cancelpost"] = live.co.cancel_post
    asked, buttons = live.tap(f"cancelask:{reel}")
    assert "Post for real" not in asked and "not offered for posting" in asked
    said, _ = live.tap(next(b for b in buttons if b.startswith("cancelpost:")))
    assert "post candidate again" not in said and "not offered for posting" in said
    assert live.db.get_run("rev_a")["status"] == "simulated"
    shown, offered = live.tap(f"postreal:{live.db.run_key('rev_a')}")   # what the next screen says agrees
    assert not any(b.startswith("promote:") for b in offered)


# ------------------------------------------------------------------------------------------------ QF-221
def _screen(db, monkeypatch, data, next_run):
    from tests.test_ui01b_dashboard_in_place import make_bot
    from tests.test_tg_g4_fix import SyncPool
    bot, wire = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())   # Status runs as a background job: at once here
    wire.messages[42] = {"text": "a card"}
    bot.next_run_func = lambda: next_run
    handle = control.make_command_handler(db, lambda: next_run, lambda: "")
    before = len(wire.calls)
    bot._process_update({"callback_query": {"id": f"q-{data}", "data": data, "from": {"id": 7},
                                            "message": {"message_id": 42, "chat": {"id": 100}}}}, handle)
    return "\n".join(str(d.get("text") or d.get("caption") or "") for _, d in wire.calls[before:])


@pytest.mark.parametrize("state", ["on-demand", "paused", "active"])
def test_qf221_status_renders_the_schedules_actual_state(db, monkeypatch, state):
    """Bot-only startup claimed a schedule, and a paused Status still gave a next run."""
    when = "Mon 07 Dec 09:00 EST"
    if state == "paused":
        db.set_setting(control.PAUSED_KEY, "true")
    shown = _screen(db, monkeypatch, "cstat:", control.ON_DEMAND if state == "on-demand" else when)
    if state == "on-demand":
        assert "On demand" in shown and "Schedule active" not in shown and when not in shown
    elif state == "paused":
        assert "Schedule paused" in shown and "Next run: none while paused" in shown and when not in shown
    else:
        assert "Schedule active" in shown and f"Next run: {when}" in shown


def test_qf221_a_bot_only_startup_card_claims_no_schedule(db, tmp_path):
    text, _ = control.startup_dashboard_card(db, mode="bot", assets_dir=tmp_path)
    assert "no scheduled runs" in text and "Schedule active" not in text and "On demand" in text


@pytest.mark.parametrize("hours, expected", [(20, "💓 Last heartbeat"), (30, "⚠️ Last heartbeat")])
def test_qf221_a_heartbeat_says_when_it_beat_never_that_the_daemon_runs(db, tmp_path, hours, expected):
    """A 20-hour-old heartbeat said "daemon running"; an older one vanished."""
    from datetime import UTC, datetime, timedelta
    db.set_setting(control.HEARTBEAT_KEY, (datetime.now(UTC) - timedelta(hours=hours)).isoformat())
    text, _ = control.dashboard_text_and_buttons(db, "Mon 07 Dec 09:00 EST", assets_dir=tmp_path)
    assert expected in text and "daemon running" not in text
    if hours > 26:
        assert "overdue" in text
        quiet, _ = control.dashboard_text_and_buttons(db, control.ON_DEMAND, assets_dir=tmp_path)
        assert "heartbeat" not in quiet.lower()   # no schedule in this process: nothing is overdue


@pytest.mark.parametrize("on_demand", [False, True], ids=["daemon", "bot-only"])
def test_qf221_an_empty_digest_names_the_schedulers_day_and_zone(db, monkeypatch, on_demand):
    """An empty Digest promised Monday morning while the daemon schedules it on Sunday."""
    import main
    monkeypatch.setattr(config, "HEARTBEAT_TIME", "07:30", raising=False)
    monkeypatch.setattr(config, "TIMEZONE", "Europe/London", raising=False)
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "UKT", raising=False)   # the zone by its label (ruling 2026-12-19)
    shown = _screen(db, monkeypatch, "cdigest:", control.ON_DEMAND if on_demand else "Mon 07 Dec 09:00 EST")
    assert "No digest recorded in the last 7 days." in shown and "Monday" not in shown
    if on_demand:
        assert "this bot runs on demand, so it makes none" in shown
    else:
        assert "The next is made on Sunday at 07:30 UKT." in shown
    assert main.DIGEST_DAY == control.DIGEST_DAY == "sun"   # the day main's CronTrigger schedules


# ------------------------------------------------------------------------------------------------ QF-218
def _png() -> bytes:
    import io
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def uploads(db, tmp_path, monkeypatch):
    """The bot on an offline Telegram, its upload wizard staging under tmp_path, a photo download answered."""
    import time

    from src.image_upload import ImageUpload
    from src.telegram_images import topic_ref
    from tests.test_tg_g4_fix import SyncPool
    from tests.test_ui01b_dashboard_in_place import make_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, wire = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    staging = tmp_path / "staging"
    monkeypatch.setattr(bot, "image_wizard", lambda: ImageUpload(db, staging, tmp_path / "assets"))
    monkeypatch.setattr(bot, "download_image", lambda image: _png())
    wire.messages[42] = {"text": "Pictures"}
    handle = control.make_command_handler(db, lambda: None, lambda: "")
    topics = db.list_all_topics()
    seq = iter(range(1, 10_000))

    def tap(data):
        before = len(wire.calls)
        bot._process_update({"callback_query": {"id": f"u{next(seq)}", "data": data, "from": {"id": 7},
                                                "message": {"message_id": 42, "chat": {"id": 100}}}}, handle)
        return wire.calls[before:]

    def photo():
        before = len(wire.calls)
        bot._process_update({"message": {"message_id": 500 + next(seq), "chat": {"id": 100}, "from": {"id": 7},
                                          "date": int(time.time()), "photo": [{"file_id": "f", "file_size": 10}]}},
                            handle)
        return wire.calls[before:]

    def state():
        return ImageUpload(db, staging, tmp_path / "assets").load(100, 7)

    return SimpleNamespace(bot=bot, tap=tap, photo=photo, state=state, staging=staging,
                           a=topics[0], b=topics[1], ref=topic_ref)


def _buttons(calls):
    rows = []
    for _, d in calls:
        markup = d.get("reply_markup")
        if markup:
            rows += [b.get("callback_data", "") for row in (json.loads(markup) if isinstance(markup, str) else markup)
                     .get("inline_keyboard", []) for b in row]
    return rows


def test_qf218_upload_on_b_while_a_is_open_offers_resume_a_or_start_b_and_stages_nothing_in_a(uploads):
    """Start an upload for A, open B's pictures and tap Upload: the wizard silently resumed A and the next photo
    was staged against A."""
    u = uploads
    u.tap(f"upload:{u.ref(u.a['id'])}")
    a_id = u.state()["id"]
    shown = u.tap(f"upload:{u.ref(u.b['id'])}")
    text = _said(shown)
    assert f"An upload for {u.a['title']} is open" in text and u.b["title"] in text
    choices = _buttons(shown)
    assert f"upload:{u.ref(u.a['id'])}" in choices
    start_b = next(c for c in choices if c.startswith("uploadnew:"))
    assert len(start_b.encode()) <= 64 and all(len(c.encode()) <= 64 for c in choices)
    u.photo()                                                  # a photo before choosing: never staged in A
    assert u.state()["id"] == a_id and u.state()["stage"] == "file"
    assert not any(u.staging.glob("*.image"))
    u.tap(start_b)                                             # Start B: A is cancelled, B is open
    b_state = u.state()
    assert b_state["topic"] == u.b["id"] and b_state["id"] != a_id and b_state["stage"] == "file"
    u.photo()
    assert [p.name for p in u.staging.glob("*.image")] == [b_state["id"] + ".image"]   # zero files in A
    assert u.state()["stage"] == "source"
    u.tap(start_b)                                             # a replayed Start B leaves B as it is
    assert u.state()["id"] == b_state["id"] and u.state()["stage"] == "source"
    u.tap(f"uploadcancel:{b_state['id']}")                     # B cancelled: the old Start B is stale (round 2, F4)
    said = _said(u.tap(start_b))
    assert u.state() is None and "stale" in said and not any(u.staging.glob("*.image"))


def test_qf218_resume_a_keeps_a_and_takes_its_photo(uploads):
    u = uploads
    u.tap(f"upload:{u.ref(u.a['id'])}")
    a_id = u.state()["id"]
    u.tap(f"upload:{u.ref(u.b['id'])}")
    u.tap(f"upload:{u.ref(u.a['id'])}")                        # Resume A
    assert u.state()["id"] == a_id and "choosing" not in u.state()
    u.photo()
    assert [p.name for p in u.staging.glob("*.image")] == [a_id + ".image"] and u.state()["stage"] == "source"



# ------------------------------------------------------------------------------------------------ round 2
def test_qf194_r2_a_booked_topic_is_never_counted_as_set_aside(db):
    """F1: every topic published but one booked (scheduled): it was "1 set aside ... can be restored from Queue"."""
    from src.db import QueueEmpty
    _every_topic(db, "published")
    booked = db.list_all_topics()[0]["id"]
    db.record_topic_status(booked, "scheduled")
    with db._conn() as conn:   # booked for its first post: never published yet
        conn.execute("UPDATE topics SET times_published = 0 WHERE id = ?", (booked,))
    with pytest.raises(QueueEmpty) as refused:
        db.ranked_topics()
    assert "set aside" not in str(refused.value) and "restored" not in str(refused.value)


def test_qf194_r2_a_fact_starved_topic_is_counted_and_listed_where_it_can_be_restored(db):
    from src.db import QueueEmpty
    _every_topic(db, "published")
    starved = db.list_all_topics()[0]
    db.record_topic_status(starved["id"], "fact_starved")
    with db._conn() as conn:   # never published: its count is the one a run that went short of sources leaves
        conn.execute("UPDATE topics SET times_published = 0 WHERE id = ?", (starved["id"],))
    with pytest.raises(QueueEmpty) as refused:
        db.ranked_topics()
    assert "Nothing is queued; 1 set aside" in str(refused.value)
    reply = control.make_command_handler(db, lambda: None, lambda: "")("queue", "")
    text = reply[0] if isinstance(reply, tuple) else reply
    restore = text.split("Can be restored")[1]
    assert "Can be restored</b> · " in text and starved["title"] in restore   # the screen it names lists it


@pytest.mark.parametrize("status, words, button", [
    ("scheduled", "The topic is held by its booking: see Posting.", "cposts:"),
    ("fact_starved", "The topic is set aside: restore it from Queue.", "qrefresh:"),
    ("failed", "The topic is set aside: restore it from Queue.", "qrefresh:"),
    ("ready", "Open Queue to see where its topic stands.", "qrefresh:"),
    ("publishing", "The topic is held by another run of it.", None)])
def test_qf194_r2_topic_disposition_names_only_what_the_screen_it_opens_shows(db, status, words, button):
    """F2: a booked or fact-starved topic was "set aside: restore it from Queue"."""
    topic = db.list_all_topics()[0]["id"]
    db.create_run("d194", topic)
    db.record_topic_status(topic, status)
    assert control.topic_disposition(db, "d194") == words
    assert [a["callback_data"] for a in control.disposition_actions(db, "d194")] == ([button] if button else [])


def test_qf194_r2_a_worker_crash_mid_upload_makes_no_posting_claim_and_asks_the_upload_question(db, daemon_env,
                                                                                                monkeypatch):
    """F3: the daemon's crash notice said "Nothing was posted" whatever the run's state; a run left publishing
    (the worker died mid-upload) is quarantined as unknown and gets It posted / It didn't post."""
    import main
    from tests.test_daemon_wiring import FakeScheduler
    notes = []
    monkeypatch.setattr(main, "run_in_worker", lambda fmt, **kw: {"status": "crashed", "exit_code": 3221225477})
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: notes.append("ping"))
    monkeypatch.setattr(main, "reconcile_interrupted_runs", lambda db_, te=None: [])
    main.main(["daemon", "--time", "07:00", "--dry-run"])
    coordinator = main.PipelineCoordinator()
    coordinator.db = db
    said = []
    coordinator.telegram_bot.notify = lambda text, *a, **k: said.append((text, k))
    topic = db.list_all_topics()[0]["id"]
    db.create_run("crash194", topic)
    db.update_run("crash194", "publishing")
    daily = next(f for f, t, _ in FakeScheduler.instances[-1].jobs
                 if t not in ("interval", None) and getattr(f, "__name__", "") == "production_run")
    daily(content_format="dual")
    text, kw = said[-1]
    assert "crashed" in text and "Nothing was posted" not in text and "outcome is unknown" in text
    assert db.get_run("crash194")["status"] == "publish_unknown"           # quarantined, never retried
    assert [b["callback_data"] for b in kw["buttons"]] == [f"pubok:{db.run_key('crash194')}",
                                                           f"pubno:{db.run_key('crash194')}"]


def test_qf194_r2_a_crash_with_nothing_cleared_or_uploading_makes_no_posting_claim(db):
    import main
    said = []
    bot = type("B", (), {"notify": lambda self, text, **kw: said.append(text) or True})()
    main.say_worker_crash(db, bot, 3, [])
    assert "Nothing was posted" not in said[0] and "Check Posting" in said[0]
    main.say_worker_crash(db, bot, 3, ["run_x"])       # a run cleared from producing posted nothing
    assert "Nothing was posted" in said[1]


def test_qf194_r2_a_timed_out_review_reason_offers_reviews(db, monkeypatch):
    from src import notice_conditions
    monkeypatch.setattr(notice_conditions, "_selector_refusal",
                        lambda db_: "Every topic left waits for a timed-out review: Resend or Reject it (Reviews).")
    item = _empty_item(db)
    assert [a["callback_data"] for a in item["actions"]] == ["creviews:", "qrefresh:"]


def test_qf195_r2_cancelling_a_postable_booked_reel_promises_post_for_real_and_keeps_it(live, monkeypatch):
    """N3: the positive branch: a postable run's cancel question and receipt promise Post for real, and it is there."""
    root, _ = g2._approved(live.chat)
    (root / "release_report.json").write_text(json.dumps(
        {"status": "pass", "dry_run": True, "checks": [{"name": "visual_checks", "status": "pass"}]}),
        encoding="utf-8")
    live.db.update_run("rev_a", "scheduled")
    reel = live.db.add_scheduled_post("rev_a", "reel", "2026-12-24T23:00:00+00:00", [])
    live.actions["cancelpost"] = live.co.cancel_post
    asked, buttons = live.tap(f"cancelask:{reel}")
    assert "Reviews → Post for real" in asked
    said, _ = live.tap(next(b for b in buttons if b.startswith("cancelpost:")))
    assert "post candidate again" in said
    _, offered = live.tap(f"postreal:{live.db.run_key('rev_a')}")
    assert any(b.startswith("promote:") for b in offered)
