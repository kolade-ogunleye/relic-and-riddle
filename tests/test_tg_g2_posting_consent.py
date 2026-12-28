"""TG group 2 (2026-12-05): posting consent and publication settlement, QF-166, 187, 162, 163, 159, 167 and 197.

Every tap goes through the bot's own dispatch (TelegramApprovalBot._process_update into the real command handler,
with the coordinator's real posting methods as its run actions) over an offline Telegram that records every call.
Each test asserts what is persisted (runs, topics, bookings, receipts, consent rows) and the publisher calls made."""
import json
import threading
from types import SimpleNamespace

import pytest

from src import config, control, notice_conditions, notifications
from tests.test_tg_g1_fix_2026_12_05 import _approved
from tests.test_tg_g1_fix_2026_12_05 import chat as g1_chat  # the G1 review fixture, used by name below
from tests.test_ui01b_dashboard_in_place import make_bot

_IDS = iter(range(1, 100_000))


class Publisher:
    """The publisher, offline: every upload is recorded and answered as configured."""

    def __init__(self, db):
        self.db, self.calls = db, []

    def voice_posted_confirmed(self, run_id, what="Reel"):
        return ""

    def build_envelope(self, run_id, video, cover, grid, payload, platforms=None):
        return {"run_id": run_id, "platforms": platforms or ["facebook", "instagram"]}

    def publish_reel(self, envelope, dry_run=False):
        self.calls.append(("reel", envelope.get("platforms"), dry_run))
        return {"status": "published", "post_urls": {p: f"https://x/{p}" for p in envelope.get("platforms") or []}}

    def publish_short(self, envelope, dry_run=False):
        self.calls.append(("short", None, dry_run))
        return {"status": "published", "post_urls": {"youtube": "https://y/short"}}


def _coordinator(db, bot):
    import main
    co = object.__new__(main.PipelineCoordinator)
    co.db, co.telegram_bot = db, bot
    co.publisher = Publisher(db)
    co.topic_engine = SimpleNamespace(record_status=lambda tid, status, run_id=None: db.record_topic_status(
        tid, status, run_id=run_id))
    co.schedule_posts = False
    co.only_promoted = False
    return co


@pytest.fixture
def desk(db, tmp_path, monkeypatch):
    """The bot on an offline Telegram, the command handler with the coordinator's real posting actions."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path, raising=False)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, wire = make_bot(db, monkeypatch)
    co = _coordinator(db, bot)
    names = ("pubok", "pubno", "retryreel", "postnow", "promote", "ytshort", "rebook", "movepost", "retrypost",
             "cancelpost", "carredraw", "carspace", "carexpire")
    actions = {n: getattr(co, {"pubok": "confirm_posted", "pubno": "confirm_not_posted", "retryreel": "retry_reel",
                               "postnow": "post_now", "promote": "promote_run", "ytshort": "post_youtube_short",
                               "rebook": "rebook_followers", "movepost": "move_post", "retrypost": "retry_post",
                               "cancelpost": "cancel_post", "carredraw": "redraw_carousel",
                               "carspace": "post_carousel_anyway", "carexpire": "expire_spaced_carousel"}[n])
               for n in names}
    handle = control.make_command_handler(db, lambda: None, lambda: "", run_actions=actions)
    wire.messages[42] = {"text": "a card"}

    def tap(data, mid=42):
        before = len(wire.calls)
        bot._process_update({"callback_query": {"id": f"q{next(_IDS)}", "data": data, "from": {"id": 7},
                                                "message": {"message_id": mid, "chat": {"id": 100}}}}, handle)
        return wire.calls[before:]

    return SimpleNamespace(db=db, bot=bot, wire=wire, co=co, tap=tap, handle=handle, root=tmp_path)


def _said(calls) -> str:
    """Everything the bot showed or answered in these calls."""
    return "\n".join(str(d.get("text") or d.get("caption") or "") for _, d in calls)


def _unknown_upload(desk, run_id="run_u1"):
    """A Reel whose booked upload started and never answered: run and topic publish_unknown, its booking unknown,
    its carousel cancelled "the Reel did not post", the coordinator's unknown receipt."""
    db = desk.db
    topic = db.list_all_topics()[0]["id"]
    db.create_run(run_id, topic)
    root = desk.root / run_id
    root.mkdir()
    (root / "master.mp4").write_bytes(b"m")
    db.update_run(run_id, "publish_unknown", master_video_path=root / "master.mp4",
                  thumbnail_cover_path=root / "master.mp4", thumbnail_grid_path=root / "master.mp4",
                  script_payload={"title": "T", "topic_id": topic})
    db.record_topic_status(topic, "publish_unknown", run_id=run_id)
    reel = db.add_scheduled_post(run_id, "reel", "2026-12-05T18:00:00+00:00", [])
    db.update_scheduled_post(reel, "unknown", detail={"error": "timeout"})
    follower = db.add_scheduled_post(run_id, "carousel", None, [], status="waiting")
    db.update_scheduled_post(follower, "cancelled", detail={"reason": "the Reel did not post"})
    db.record_publication(topic, run_id, "coordinator", "unknown", {"error_type": "Timeout"})
    db.record_publication(topic, run_id, "upload-post", "unknown",
                          {"error": "timeout", "failed": {"instagram": "timeout"}, "ok": ["facebook"]})
    return run_id, topic, reel, follower


def _state(db, run_id, topic, reel, follower):
    run = db.get_run(run_id)
    t = next(x for x in db.list_all_topics() if x["id"] == topic)
    posts = {p["id"]: p for p in db.list_scheduled_posts(
        ("pending", "waiting", "published", "unknown", "failed", "cancelled", "blocked"), run_id=run_id)}
    answers = [p["status"] for p in db.list_publications(run_id) if p["channel"] == "manual-confirmation"]
    return {"run": run["status"], "topic": t["status"], "published_count": t.get("times_published"),
            "reel": posts[reel]["status"], "follower_reason": posts[follower]["detail"].get("reason"),
            "answers": answers}


# ------------------------------------------------------------------------------------------------ QF-166
@pytest.mark.parametrize("first", ["pubok", "pubno"])
def test_qf166_opposite_answers_in_either_order_settle_one_result_everywhere(desk, monkeypatch, first):
    _accounts(monkeypatch, "upload-post")   # an account set up, so Retry Reel's question is offered (R2-1)
    run_id, topic, reel, follower = _unknown_upload(desk)
    key = desk.db.run_key(run_id)
    second = "pubno" if first == "pubok" else "pubok"
    desk.tap(f"{first}:{key}")
    settled = _state(desk.db, run_id, topic, reel, follower)
    replay = desk.tap(f"{second}:{key}")
    assert _state(desk.db, run_id, topic, reel, follower) == settled          # the second answer changed nothing
    assert "Already answered" in _said(replay) and "Nothing was changed" in _said(replay)
    if first == "pubok":
        assert settled == {"run": "published", "topic": "published", "published_count": 1, "reel": "published",
                           "follower_reason": "cancelled while the Reel's upload was unconfirmed; it did post",
                           "answers": ["published"]}
    else:
        assert settled == {"run": "failed", "topic": "failed", "published_count": 0, "reel": "cancelled",
                           "follower_reason": "the Reel did not post", "answers": ["not_posted"]}
    # No Retry for the settled destination: neither on its episode nor by an old Retry Reel button
    from src.posting_view import posting_episode
    _, rows = posting_episode(desk.db, run_id)
    assert not any(b["callback_data"].startswith("retryreel:") for row in rows for b in row)
    retry = desk.tap(f"retryreel:{key}")   # a bare old button: it asks, it never uploads
    assert desk.co.publisher.calls == []
    assert ("re-sent" in _said(retry)) if first == "pubok" else ("Retry Reel?" in _said(retry))


def test_qf166_two_answers_at_the_same_moment_settle_once(desk):
    run_id, topic, reel, follower = _unknown_upload(desk)
    barrier, results = threading.Barrier(2), []

    def answer(posted):
        barrier.wait()
        results.append(desk.db.settle_upload_answer(run_id, posted))
    threads = [threading.Thread(target=answer, args=(p,)) for p in (True, False)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r["settled"] for r in results) == [False, True]
    won = next(r["answer"] for r in results if r["settled"])
    state = _state(desk.db, run_id, topic, reel, follower)
    assert state["answers"] == [won]
    assert (state["run"], state["topic"], state["reel"]) == (
        ("published", "published", "published") if won == "published" else ("failed", "failed", "cancelled"))


def test_qf166_one_yes_settles_the_booking_and_closes_its_question(desk):
    run_id, topic, reel, follower = _unknown_upload(desk)
    notifications.post(desk.db, notifications.NEEDS, notifications.UNCONFIRMED_PREFIX + run_id, "Publish unconfirmed",
                       actions=notifications.upload_question(desk.db.run_key(run_id)), run=run_id)
    desk.tap(f"pubok:{desk.db.run_key(run_id)}")
    assert _state(desk.db, run_id, topic, reel, follower)["reel"] == "published"   # it stayed "unknown" before
    assert not notifications.has_open(desk.db, notifications.UNCONFIRMED_PREFIX + run_id)
    from src.posting_view import posting_episode
    text, rows = posting_episode(desk.db, run_id)
    assert "rebookask:" in json.dumps(rows)   # its cancelled carousel can be booked again: the Reel did post


# ------------------------------------------------------------------------------------------------ QF-187
def _deadline_stop(desk, run_id="run_d1"):
    """A worker stopped by its deadline during the upload (worker_deadline.finalize_stopped_worker)."""
    from src import worker_deadline
    db = desk.db
    topic = db.list_all_topics()[1]["id"]
    db.create_run(run_id, topic)
    db.update_run(run_id, "publishing", script_payload={"title": "D", "topic_id": topic})
    db.record_topic_status(topic, "in_production", run_id=run_id)
    db.set_setting(worker_deadline.OWNER_PREFIX + run_id, json.dumps({"attempt": "a1"}))
    worker_deadline.finalize_stopped_worker(db, "a1", desk.bot.notify, 30, 5)
    assert db.get_run(run_id)["status"] == "publish_unknown"
    return run_id, topic


def _open_items(db, run_id):
    return {i["dedupe_key"]: i for i in notifications.open_items(db) if run_id in i["dedupe_key"]}


def test_qf187_the_deadline_item_asks_the_upload_question_and_never_offers_back_to_the_queue(desk):
    run_id, topic = _deadline_stop(desk)
    items = _open_items(desk.db, run_id)
    item = items[notifications.FAIL_PREFIX + run_id]
    acts = [a["callback_data"].partition(":")[0] for a in item["actions"]]
    assert acts[:2] == ["pubok", "pubno"] and "requeue" not in acts and "rerender" not in acts
    notice_conditions.sync(desk.db)                                   # the sweep keeps the question open
    assert notifications.FAIL_PREFIX + run_id in _open_items(desk.db, run_id)


def test_qf187_back_to_the_queue_and_bulk_requeue_leave_an_unknown_upload_held(desk):
    from src.telegram_images import topic_ref
    run_id, topic = _deadline_stop(desk)
    reply = desk.tap(f"requeue:{topic_ref(topic)}")                     # an old Back to the queue button
    assert next(t for t in desk.db.list_all_topics() if t["id"] == topic)["status"] == "publish_unknown"
    assert "may already be live" in _said(reply) and "pubok:" in json.dumps([d for _, d in reply])
    assert desk.db.requeue_topic(topic, stale=True) is False         # nor any other requeue path
    with desk.db._conn() as conn:                                     # even with the topic row itself drifted
        conn.execute("UPDATE topics SET status='failed' WHERE id=?", (topic,))
    assert desk.db.requeue_topic(topic) is False


def test_qf187_a_dismissed_or_lost_question_is_rebuilt_until_answered_then_settles_via_qf166(desk):
    run_id, topic = _deadline_stop(desk)
    for item in notifications.open_items(desk.db):                    # dismissed, or lost with a restart
        notifications.close(desk.db, item["id"], notifications.DISMISSED)
    notice_conditions.sync(desk.db)
    cond = _open_items(desk.db, run_id).get(notice_conditions.PREFIX + notifications.UNCONFIRMED_PREFIX + run_id)
    assert cond and [a["callback_data"] for a in cond["actions"][:2]] == [
        f"pubok:{desk.db.run_key(run_id)}", f"pubno:{desk.db.run_key(run_id)}"]
    assert next(t for t in desk.db.list_all_topics() if t["id"] == topic)["status"] == "publish_unknown"
    desk.tap(f"pubno:{desk.db.run_key(run_id)}")
    notice_conditions.sync(desk.db)
    items = _open_items(desk.db, run_id)   # the yes/no item is gone; the not-posted choice holds the topic
    assert list(items) == [notice_conditions.PREFIX + "notposted:" + run_id]
    assert next(t for t in desk.db.list_all_topics() if t["id"] == topic)["status"] == "failed"
    assert desk.db.get_run(run_id)["status"] == "failed"


# ------------------------------------------------------------------------------------- QF-162, 163, 159, 167

_Q = iter(range(1, 100_000))


def _real_promote():
    import main
    return main.PipelineCoordinator.promote_run


REAL_PROMOTE = _real_promote()


chat = g1_chat


@pytest.fixture
def live(chat, monkeypatch):
    """An approved review (the G1 fixture) whose posting actions go through the real handler and dispatch, with
    Upload-Post set up (Facebook, Instagram, YouTube) and the coordinator's calls recorded."""
    import main
    from src import publisher
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: True)
    monkeypatch.setattr(publisher.InstagramGraphPublisher, "configured", lambda self: False)
    monkeypatch.setattr(publisher.FacebookPageReelsPublisher, "configured", lambda self: False)
    monkeypatch.setattr(config, "POST_SCHEDULING", True, raising=False)
    from tests.test_tg_g4_fix import SyncPool
    monkeypatch.setattr(chat.bot, "_background", lambda: SyncPool())   # a long action's job runs at once
    co = _coordinator(chat.db, chat.bot)
    co.schedule_posts = True
    calls = []
    for name in ("promote_run", "post_now"):
        monkeypatch.setattr(main.PipelineCoordinator, name,
                            lambda self, run_id, now=False, _n=name: calls.append((_n, run_id, now)) or f"{_n} done")
    actions = {"promote": co.promote_run, "postnow": co.post_now, "ytshort": co.post_youtube_short,
               "retryreel": co.retry_reel, "retrypost": co.retry_post, "rebook": co.rebook_followers,
               "movepost": co.move_post, "carspace": co.post_carousel_anyway, "carredraw": co.redraw_carousel}
    handle = control.make_command_handler(chat.db, lambda: None, lambda: "", run_actions=actions)
    shown = {}

    def tap(data):
        mid = 4242
        chat.wire.msgs.setdefault(mid, {"message_id": mid, "text": "screen"})
        before = len(chat.wire.answers)
        sent = []
        orig = chat.wire.intercept

        def watch(method, d, f):
            sent.append((method, d))
            return orig(method, d, f) if orig else None
        chat.wire.intercept = watch
        try:
            chat.bot._process_update({"callback_query": {"id": f"g2-{next(_Q)}", "data": data, "from": {"id": 7},
                                                         "message": {"message_id": mid, "chat": {"id": 100}}}},
                                     handle)
        finally:
            chat.wire.intercept = orig
        text = "\n".join(str(d.get("text") or d.get("caption") or "") for _, d in sent) + "\n".join(
            chat.wire.answers[before:])
        rows = []
        for _, d in sent:
            markup = d.get("reply_markup")
            if markup:
                rows += [b.get("callback_data", "") for row in (json.loads(markup) if isinstance(markup, str)
                                                               else markup).get("inline_keyboard", []) for b in row]
        shown["text"], shown["buttons"] = text, [ts_decode(chat.db, b) for b in rows]
        return text, shown["buttons"]

    return SimpleNamespace(chat=chat, db=chat.db, co=co, calls=calls, tap=tap, handle=handle, actions=actions)


def ts_decode(db, data):
    from src.telegram_state import decode
    return decode(db, data)


def _yes(buttons, verb):
    return next(b for b in buttons if b.startswith(verb + ":") and b.count(":") >= 2)


def test_qf162_a_youtube_only_documentary_says_post_now_and_books_nothing(live, monkeypatch):
    import main
    from src import release
    _approved(live.chat)
    live.db.update_run("rev_a", "simulated", content_format="deep_dive")
    text, buttons = live.tap(f"postreal:{live.db.run_key('rev_a')}")
    assert "goes out now on YouTube" in text and "booked" not in text.split("never booked")[0]
    assert not any(b.startswith("postnow:") for b in buttons)            # no second plan offered
    monkeypatch.setattr(main.PipelineCoordinator, "promote_run", REAL_PROMOTE)   # the real one: what it books
    published = []
    monkeypatch.setattr(release, "require_release", lambda run, dry_run=False: None)
    monkeypatch.setattr(main.PipelineCoordinator, "publish_run",
                        lambda self, run_id, dry_run=False, previous_status="queued": published.append(run_id)
                        or {"status": "published"})
    live.actions["promote"] = live.co.promote_run
    said, _ = live.tap(_yes(buttons, "promote"))
    assert published == ["rev_a"], said and live.db.list_scheduled_posts(("pending", "waiting")) == []


@pytest.mark.parametrize("shorts", [False, True], ids=["shorts-off", "shorts-on"])
@pytest.mark.parametrize("dry", [True, False], ids=["dry-daily", "live-daily"])
def test_qf162_a_slotted_reel_names_its_targets_slot_and_daily_mode(live, monkeypatch, shorts, dry):
    from datetime import datetime

    from src import post_schedule, publishable
    _approved(live.chat)
    live.db.update_run("rev_a", "simulated")
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", shorts, raising=False)
    control.record_run_mode(live.db, dry)
    text, buttons = live.tap(f"postreal:{live.db.run_key('rev_a')}")
    slot = publishable.schedule(live.db, posting="slot", topic_id=live.db.get_run("rev_a")["topic_id"],
                                run_id="rev_a")["slot"]
    assert f"booked for {post_schedule.fmt(datetime.fromisoformat(slot))} on Facebook and Instagram" in text
    assert ("YouTube Short" in text) is shorts and "Facebook, Instagram and YouTube" not in text
    assert ("stay in dry-run mode" in text) is dry and ("post live as well" in text) is (not dry)
    assert "Post now instead: The Reel goes out now on Facebook and Instagram" in text


def test_qf163_a_booked_runs_post_now_is_one_use_bound_and_expiring(live, monkeypatch):
    root, _ = _approved(live.chat)
    live.db.update_run("rev_a", "scheduled")
    reel = live.db.add_scheduled_post("rev_a", "reel", "2026-12-20T18:00:00+00:00", [])
    key = live.db.run_key("rev_a")
    live.tap(f"postnow:{key}")                                              # an older token-less button
    assert live.calls == []
    _, buttons = live.tap(f"postnowask:{key}")
    yes = _yes(buttons, "postnow")
    live.tap(yes)
    live.tap(yes)                                                           # replayed
    assert live.calls == [("post_now", "rev_a", False)]
    # expiry
    _, buttons = live.tap(f"postnowask:{key}")
    later = control.clock.time() + control.PROMOTE_CONSENT_SECONDS + 1
    monkeypatch.setattr(control.clock, "time", lambda: later)
    text, again = live.tap(_yes(buttons, "postnow"))
    assert len(live.calls) == 1 and "expired" in text and f"postnowask:{key}" in again
    monkeypatch.setattr(control.clock, "time", lambda: later - control.PROMOTE_CONSENT_SECONDS)
    # changed destinations, a booking moved since, then a replaced cut: each refused
    _, buttons = live.tap(f"postnowask:{key}")
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    live.tap(_yes(buttons, "postnow"))
    _, buttons = live.tap(f"postnowask:{key}")
    live.db.update_scheduled_post(reel, "pending", due_at="2026-12-21T18:00:00+00:00")
    live.tap(_yes(buttons, "postnow"))
    _, buttons = live.tap(f"postnowask:{key}")
    (root / "master.mp4").write_bytes(b"a replacement cut")
    text, _ = live.tap(_yes(buttons, "postnow"))
    assert len(live.calls) == 1 and "changed since you confirmed" in text


def _posted_reel(live, monkeypatch, shorts=()):
    root, _ = _approved(live.chat)
    live.db.update_run("rev_a", "published", thumbnail_grid_path=root / "thumbnail_cover.jpg")
    reel = live.db.add_scheduled_post("rev_a", "reel", "2026-12-01T18:00:00+00:00", [])
    live.db.update_scheduled_post(reel, "published", detail={"posted_at": "2026-12-01T18:00:05+00:00"})
    topic = live.db.get_run("rev_a")["topic_id"]
    live.db.record_publication(topic, "rev_a", "upload-post", "published",
                               {"post_urls": {"facebook": "https://f/1", "instagram": "https://i/1"}})
    for status in shorts:
        live.db.record_publication(topic, "rev_a", "youtube-shorts", status, {})
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    return reel


def test_qf159_post_short_now_is_a_single_use_confirmation(live, monkeypatch):
    monkeypatch.setattr("src.config.BOT_RUNS_DRY", False)   # a live service, production's shape (r3 L-a)
    _posted_reel(live, monkeypatch)
    key = live.db.run_key("rev_a")
    live.tap(f"ytshort:{key}")                                              # the older bare button
    assert live.co.publisher.calls == []
    _, episode = live.tap(f"cpost:{key}")
    assert f"ytshortask:{key}" in episode and f"ytshort:{key}" not in episode
    text, buttons = live.tap(f"ytshortask:{key}")
    assert "Post Short now?" in text and "YouTube as a Short" in text
    yes = _yes(buttons, "ytshort")
    said, _ = live.tap(yes)
    live.tap(yes)
    assert [c[0] for c in live.co.publisher.calls] == ["short"], said


@pytest.mark.parametrize("state", ["pending", "posted", "unknown"])
def test_qf159_pending_posted_and_unknown_shorts_make_zero_uploads(live, monkeypatch, state):
    _posted_reel(live, monkeypatch, shorts={"posted": ("published",), "unknown": ("unknown",)}.get(state, ()))
    key = live.db.run_key("rev_a")
    if state == "pending":
        live.db.reset_approval("rev_a")
    text, buttons = live.tap(f"ytshortask:{key}")
    assert "Short not offered" in text and not any(b.startswith("ytshort:") for b in buttons)
    live.tap(f"ytshort:{key}:forged")
    assert live.co.publisher.calls == []


def _failed_reel(live, monkeypatch):
    root, _ = _approved(live.chat)
    live.db.update_run("rev_a", "published", thumbnail_grid_path=root / "thumbnail_cover.jpg")
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    reel = live.db.add_scheduled_post("rev_a", "reel", "2026-12-01T18:00:00+00:00", [])
    live.db.update_scheduled_post(reel, "failed", detail={"error": "instagram refused"})
    topic = live.db.get_run("rev_a")["topic_id"]
    live.db.record_publication(topic, "rev_a", "upload-post", "failed",
                               {"failed": {"instagram": "refused"}, "post_urls": {"facebook": "https://f/1"}})
    monkeypatch.setattr(live.co, "_require_release", lambda *a, **k: None)
    monkeypatch.setattr(live.co, "_facebook_finishing", lambda run_id: None)
    monkeypatch.setattr(live.co, "_book_followers", lambda *a, **k: [])
    return reel


def test_qf167_retry_reel_states_its_consequence_back_changes_nothing_and_yes_acts_once(live, monkeypatch):
    monkeypatch.setattr("src.config.BOT_RUNS_DRY", False)   # a live service, production's shape (r3 L-a)
    reel = _failed_reel(live, monkeypatch)
    key = live.db.run_key("rev_a")
    before = (live.db.list_publications("rev_a"), live.db.list_scheduled_posts(("failed", "published")))
    text, buttons = live.tap(f"retryreel:{key}")                           # older bare button: it asks
    assert live.co.publisher.calls == []
    assert "Retry Reel?" in text and "to Instagram only" in text and "retry 1 of 2" in text
    assert "YouTube Short" in text                                          # what follows it, named
    back = next(b for b in buttons if b.startswith("cpost:"))
    live.tap(back)
    assert (live.db.list_publications("rev_a"), live.db.list_scheduled_posts(("failed", "published"))) == before
    yes = _yes(buttons, "retryreel")
    live.tap(yes)
    live.tap(yes)
    assert [c[:2] for c in live.co.publisher.calls] == [("reel", ["instagram"]), ("short", None)]
    assert next(p for p in live.db.list_scheduled_posts(("published",)) if p["id"] == reel)


def test_qf167_retry_rebook_spacing_and_redraw_ask_with_their_consequence(live, monkeypatch):
    _failed_reel(live, monkeypatch)
    key = live.db.run_key("rev_a")
    photos = live.db.add_scheduled_post("rev_a", "carousel", "2026-12-01T18:45:00+00:00", [])
    live.db.update_scheduled_post(photos, "failed", detail={"failed": {"facebook": "x"}, "retries": 0})
    text, buttons = live.tap(f"retrypost:{photos}")
    assert "Retry Carousel?" in text and "to Facebook only" in text and live.co.publisher.calls == []
    with live.db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status='cancelled' WHERE id=?", (photos,))
    text, buttons = live.tap(f"rebook:{key}")
    assert "Book carousel again?" in text and "Its carousel is booked for its next carousel slot" in text
    assert live.db.list_scheduled_posts(("pending", "waiting"), run_id="rev_a") == []
    car = live.db.add_scheduled_post("rev_a", "carousel", None, [], status="failed")
    live.db.update_scheduled_post(car, "failed", detail={"held": True, "error": "held"})
    text, buttons = live.tap(f"carredraw:{car}")
    assert "Redraw carousel?" in text and "drawn again for its next carousel slot" in text
    assert live.db.list_scheduled_posts(("failed",), run_id="rev_a")[-1]["detail"].get("held") is True


# ------------------------------------------------------------------------------------------------ QF-197
def test_an_older_pages_next_free_slot_opens_the_page_of_times_and_moves_nothing(live, monkeypatch):
    _approved(live.chat)
    live.db.update_run("rev_a", "scheduled")
    reel = live.db.add_scheduled_post("rev_a", "reel", "2026-12-24T23:00:00+00:00", [])
    tiktok = live.db.add_scheduled_post("rev_a", "tiktok", "2026-12-25T01:00:00+00:00", [])
    _, episode = live.tap(f"cpost:{live.db.run_key('rev_a')}")
    assert f"v2.time:b{reel}" in episode and not [b for b in episode if b.startswith(("movepost:", "postnowask:"))]
    first = {p["id"]: p["due_at"] for p in live.db.list_scheduled_posts(("pending",))}
    for old in (f"movepost:{reel}:0123456789", f"movepost:{reel}"):         # with its time, and from before it had one
        text, buttons = live.tap(old)
        assert "Change time" in text and [b for b in buttons if b.startswith(f"v2.timeat:b{reel}:")]
        assert {p["id"]: p["due_at"] for p in live.db.list_scheduled_posts(("pending",))} == first
    assert tiktok in first


@pytest.mark.parametrize("undo", [0.0, 10.0], ids=["no-undo", "undo"])
def test_qf167_a_card_with_no_undo_says_approve_posts_at_once(chat, monkeypatch, undo):
    monkeypatch.setattr(config, "POST_SCHEDULING", False, raising=False)
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", undo, raising=False)
    chat.review("rev_a")
    mid = chat.send("rev_a")
    shown = str(chat.wire.msgs[mid].get("caption") or chat.wire.msgs[mid].get("text") or "")
    assert ("posts at once: there is no Undo" in shown) is (undo == 0.0)


# ------------------------------------------------------------------ QF-166 lander ruling: the not-posted choice
def _not_posted(desk, monkeypatch, outcome="published"):
    """An unknown upload answered "It didn't post", through the dispatch; the retry's checks stubbed, its upload
    answered `outcome` by the recorded publisher."""
    from src import publisher
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: True)   # the accounts set up
    monkeypatch.setattr(publisher.InstagramGraphPublisher, "configured", lambda self: False)
    monkeypatch.setattr(publisher.FacebookPageReelsPublisher, "configured", lambda self: False)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    monkeypatch.setattr(desk.co, "_require_release", lambda *a, **k: None)
    monkeypatch.setattr(desk.co, "_facebook_finishing", lambda run_id: None)
    monkeypatch.setattr(desk.co, "_book_followers", lambda *a, **k: [])

    def upload(envelope, dry_run=False):
        desk.co.publisher.calls.append(("reel", envelope.get("platforms"), dry_run))
        return {"status": outcome, "error": None if outcome == "published" else "refused"}
    monkeypatch.setattr(desk.co.publisher, "publish_reel", upload)
    run_id, topic, reel, follower = _unknown_upload(desk)
    key = desk.db.run_key(run_id)
    said = _said(desk.tap(f"pubno:{key}"))
    return run_id, topic, key, said


def _yes_in(calls, verb):
    for _, d in calls:
        markup = d.get("reply_markup")
        rows = (json.loads(markup) if isinstance(markup, str) else markup or {}).get("inline_keyboard", [])
        for row in rows:
            for b in row:
                data = b.get("callback_data", "")
                if data.startswith(verb + ":") and data.count(":") >= 2:
                    return data
    raise AssertionError(f"no {verb} Yes in {calls}")


def _topic_status(desk, topic):
    return next(t for t in desk.db.list_all_topics() if t["id"] == topic)["status"]


def test_qf166r_not_posted_waits_for_a_choice_and_no_other_path_requeues(desk, monkeypatch):
    from src.telegram_images import topic_ref
    run_id, topic, key, said = _not_posted(desk, monkeypatch)
    assert "Retry Reel" in said and "Back to queue" in said and _topic_status(desk, topic) == "failed"
    assert desk.db.not_posted_choice(run_id) == "open" and desk.co.publisher.calls == []
    notice_conditions.sync(desk.db)
    item = _open_items(desk.db, run_id)[notice_conditions.PREFIX + "notposted:" + run_id]
    assert [a["callback_data"] for a in item["actions"][:2]] == [f"retryreelask:{key}", f"npqueueask:{key}"]
    desk.tap(f"requeue:{topic_ref(topic)}")                                  # every other requeue path refuses
    assert desk.db.requeue_topic(topic) is False and desk.db.bump_topic(topic) is False
    remade = []                                                             # nor an old Re-render button
    handle = control.make_command_handler(desk.db, lambda: None, lambda: "",
                                          run_actions={"rerender": lambda r: remade.append(r) or "started"})
    desk.bot._process_update({"callback_query": {"id": "rr1", "data": f"rerender:{key}", "from": {"id": 7},
                                                 "message": {"message_id": 42, "chat": {"id": 100}}}}, handle)
    assert remade == [] and _topic_status(desk, topic) == "failed"


def test_qf166r_back_to_queue_closes_the_retry_and_a_replay_says_what_was_chosen(desk, monkeypatch):
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    retry_yes = _yes_in(desk.tap(f"retryreelask:{key}"), "retryreel")          # a Retry confirmation shown first
    back = desk.tap(f"npqueue:{key}")                                       # a bare tap asks first
    assert _topic_status(desk, topic) == "failed" and "Back to queue?" in _said(back)
    yes = _yes_in(back, "npqueue")
    desk.tap(yes)
    assert _topic_status(desk, topic) == "queued" and desk.db.not_posted_choice(run_id) == "requeued"
    again = desk.tap(yes)                                                   # replayed
    assert "Nothing was done" in _said(again) or "already" in _said(again)
    late = desk.tap(retry_yes)                                              # Retry after Back to queue: refused
    assert desk.co.publisher.calls == [] and "Nothing was done" in _said(late)
    asked = desk.tap(f"retryreelask:{key}")
    assert "not offered" in _said(asked) and "back to the queue" in _said(asked)
    notice_conditions.sync(desk.db)
    assert not _open_items(desk.db, run_id)


def test_qf166r_retry_reel_re_sends_the_approved_video_and_closes_back_to_queue(desk, monkeypatch):
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    back_yes = _yes_in(desk.tap(f"npqueueask:{key}"), "npqueue")               # a Back to queue confirmation first
    asked = desk.tap(f"retryreelask:{key}")
    assert "approved Reel is sent again now to Facebook and Instagram (retry 1 of 2)" in _said(asked)
    yes = _yes_in(asked, "retryreel")
    desk.tap(yes)
    desk.tap(yes)                                                           # replayed
    assert desk.co.publisher.calls == [("reel", ["facebook", "instagram"], False)]
    assert desk.db.not_posted_choice(run_id) == "posted" and desk.db.get_run(run_id)["status"] == "published"
    assert _topic_status(desk, topic) == "published"
    desk.tap(back_yes)                                                      # Back to queue after the retry: refused
    assert _topic_status(desk, topic) == "published" and desk.db.not_posted_choice(run_id) == "posted"


def test_qf166r_with_retries_exhausted_only_back_to_queue_is_offered(desk, monkeypatch):
    run_id, topic, key, _ = _not_posted(desk, monkeypatch, outcome="failed")
    for attempt in (1, 2):
        desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))
        assert len(desk.co.publisher.calls) == attempt and desk.db.not_posted_choice(run_id) == "open"
        assert _topic_status(desk, topic) == "failed"                       # still held while it is retryable
    asked = desk.tap(f"retryreelask:{key}")
    assert "not offered" in _said(asked) and "retried twice" in _said(asked)
    notice_conditions.sync(desk.db)
    item = _open_items(desk.db, run_id)[notice_conditions.PREFIX + "notposted:" + run_id]
    assert [a["callback_data"] for a in item["actions"]] == [f"npqueueask:{key}", f"chist:{key}"]
    desk.tap(_yes_in(desk.tap(f"npqueueask:{key}"), "npqueue"))
    assert _topic_status(desk, topic) == "queued" and len(desk.co.publisher.calls) == 2


# ------------------------------------------------------------------ TG-G2 review round 2 (F1-F4)
def test_r2_f1_a_retry_of_unknown_outcome_gets_its_own_answer_once(desk, monkeypatch):
    """F1: the retry's upload answers unknown: both choices refused, then that retry's own It posted / It didn't post
    settles it once; replay refused; It didn't post reopens the choice with the retry counted."""
    from src.telegram_images import topic_ref
    run_id, topic, key, _ = _not_posted(desk, monkeypatch, outcome="unknown")
    desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))
    assert desk.db.not_posted_choice(run_id) == "retrying" and desk.db.retry_unanswered(run_id)
    for ask in (f"retryreelask:{key}", f"npqueueask:{key}"):
        assert "not offered" in _said(desk.tap(ask))
    notice_conditions.sync(desk.db)
    item = _open_items(desk.db, run_id)[notice_conditions.PREFIX + "notposted:" + run_id]
    assert [a["callback_data"] for a in item["actions"]] == [f"rpok:{key}:1", f"rpno:{key}:1", f"chist:{key}"]
    refusal = desk.tap(f"requeue:{topic_ref(topic)}")     # the queue's refusal shows only buttons on its screen
    assert "rpok:" in json.dumps([d for _, d in refusal]) and "Back to queue closes" not in _said(refusal)
    desk.tap(f"rpno:{key}:1")
    assert desk.db.not_posted_choice(run_id) == "open" and _topic_status(desk, topic) == "failed"
    replay = desk.tap(f"rpok:{key}:1")                       # the other answer, replayed: nothing changes
    assert "Nothing was changed" in _said(replay) and desk.db.not_posted_choice(run_id) == "open"
    asked = _said(desk.tap(f"retryreelask:{key}"))
    assert "(retry 2 of 2)" in asked                       # the unknown retry still counts
    assert len(desk.co.publisher.calls) == 1


def test_r2_f1_a_retry_whose_process_died_is_answered_and_posted_settles_everything(desk, monkeypatch):
    from src.publication_lock import publication_lock
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    with publication_lock(desk.db.db_path, run_id):                       # the retry's process, mid-upload
        assert desk.db.choose_not_posted(run_id, "retrying") is None      # claimed, then the process died
        assert not desk.db.retry_unanswered(run_id)                       # its lock held: still under way
    assert desk.db.retry_unanswered(run_id)                               # its lock free: it ended
    desk.tap(f"rpok:{key}:1")
    desk.tap(f"rpok:{key}:1")                                               # replayed: once
    assert desk.db.not_posted_choice(run_id) == "posted" and _topic_status(desk, topic) == "published"
    t = next(x for x in desk.db.list_all_topics() if x["id"] == topic)
    assert t["times_published"] == 1 and desk.db.get_run(run_id)["status"] == "published"


def test_r2_f2_a_documentary_is_never_re_sent_to_facebook_or_instagram(desk, monkeypatch):
    run_id, topic, reel, follower = _unknown_upload(desk)
    desk.db.update_run(run_id, "publish_unknown", content_format="deep_dive",
                       script_payload={"title": "T", "topic_id": topic, "delivery_profile": "deep_dive_16x9"})
    from src import publisher
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: True)
    key = desk.db.run_key(run_id)
    desk.tap(f"pubno:{key}")
    asked = desk.tap(f"retryreelask:{key}")
    assert "not offered" in _said(asked) and "documentary" in _said(asked)
    assert "Facebook" not in _said(asked) and "Stor" not in _said(asked)
    notice_conditions.sync(desk.db)
    item = _open_items(desk.db, run_id)[notice_conditions.PREFIX + "notposted:" + run_id]
    assert [a["callback_data"] for a in item["actions"]] == [f"npqueueask:{key}", f"chist:{key}"]
    assert "Retry Reel" not in item["body"]
    desk.tap(f"retryreel:{key}:forged")
    assert desk.co.publisher.calls == []


def test_r2_f2_the_retry_goes_to_the_accounts_set_up(desk, monkeypatch):
    from src import publisher
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    monkeypatch.setattr(publisher.UploadPostPublisher, "configured", lambda self: False)
    monkeypatch.setattr(publisher.config, "META_DIRECT_FALLBACK", True)     # rc99: off unless set
    monkeypatch.setattr(publisher.InstagramGraphPublisher, "configured", lambda self: True)   # Instagram only
    asked = desk.tap(f"retryreelask:{key}")
    assert "sent again now to Instagram (retry 1 of 2)" in _said(asked)
    desk.tap(_yes_in(asked, "retryreel"))
    assert desk.co.publisher.calls == [("reel", ["instagram"], False)]


def test_r2_f3_after_the_retry_posts_posting_shows_it_posted_and_offers_book_again(desk, monkeypatch):
    from src.posting_view import posting_episode
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))
    reel = next(p for p in desk.db.list_scheduled_posts(("published", "cancelled"), run_id=run_id)
                if p["kind"] == "reel")
    assert reel["status"] == "published" and "until you choose" not in json.dumps(reel["detail"])
    text, rows = posting_episode(desk.db, run_id)
    assert "until you choose" not in text and "· posted" in text and "rebookask:" in json.dumps(rows)


def test_r2_f4_a_retry_reel_confirmation_is_bound_to_what_follows_it(live, monkeypatch):
    monkeypatch.setattr("src.config.BOT_RUNS_DRY", False)   # a live service, production's shape (r3 L-a)
    _failed_reel(live, monkeypatch)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    key = live.db.run_key("rev_a")
    text, buttons = live.tap(f"retryreelask:{key}")
    assert "YouTube Short" not in text
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)   # changed between the question and Yes
    again, rows = live.tap(_yes(buttons, "retryreel"))
    assert live.co.publisher.calls == [] and "Nothing was done" in again and "YouTube Short" in again
    live.tap(_yes(rows, "retryreel"))                                      # the new question, as it is now
    assert [c[0] for c in live.co.publisher.calls] == ["reel", "short"]


# ------------------------------------------------------------------ TG-G2 review round 3 (R2-1 .. R2-4)
def _accounts(monkeypatch, *covered):
    """Which publishers are set up: "upload-post" (Facebook and Instagram), "instagram", "facebook"."""
    from src import publisher
    monkeypatch.setattr(publisher.config, "META_DIRECT_FALLBACK", True)     # rc99: off unless set
    for cls, name in ((publisher.UploadPostPublisher, "upload-post"), (publisher.InstagramGraphPublisher, "instagram"),
                      (publisher.FacebookPageReelsPublisher, "facebook")):
        monkeypatch.setattr(cls, "configured", lambda self, on=name in covered: on)


def test_r3_r2_1_an_older_receipts_platform_without_an_account_is_never_named_or_sent(desk, monkeypatch):
    """The unknown receipt names Instagram as failed; only a Facebook account is set up: the question and the upload
    name and send Facebook alone."""
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    _accounts(monkeypatch, "facebook")
    asked = desk.tap(f"retryreelask:{key}")
    assert "sent again now to Facebook (retry 1 of 2)" in _said(asked)
    assert "Instagram" not in _said(asked).split("⚠️")[0]                       # what it does; then: look there first
    desk.tap(_yes_in(asked, "retryreel"))
    assert desk.co.publisher.calls == [("reel", ["facebook"], False)]


def test_r3_r2_1_with_no_account_retry_is_not_offered_and_sends_nothing(desk, monkeypatch):
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    _accounts(monkeypatch)
    asked = _said(desk.tap(f"retryreelask:{key}"))
    assert "not offered" in asked and "No posting account is set up" in asked and "Instagram" not in asked
    notice_conditions.sync(desk.db)
    item = _open_items(desk.db, run_id)[notice_conditions.PREFIX + "notposted:" + run_id]
    assert [a["callback_data"] for a in item["actions"]] == [f"npqueueask:{key}", f"chist:{key}"]
    desk.tap(f"retryreel:{key}")
    desk.tap(f"retryreel:{key}:forged")
    said = desk.co.retry_reel(run_id)                                       # the coordinator method itself
    assert desk.co.publisher.calls == [] and "No posting account" in said
    assert desk.db.not_posted_choice(run_id) == "open"


def test_r3_r2_1_retry_reel_itself_refuses_a_documentary(desk, monkeypatch):
    run_id, topic, reel, follower = _unknown_upload(desk)
    desk.db.update_run(run_id, "publish_unknown", content_format="deep_dive",
                       script_payload={"title": "T", "topic_id": topic, "delivery_profile": "deep_dive_16x9"})
    _accounts(monkeypatch, "upload-post")
    monkeypatch.setattr(desk.co, "_require_release", lambda *a, **k: None)
    desk.tap(f"pubno:{desk.db.run_key(run_id)}")
    said = desk.co.retry_reel(run_id)                                       # not through the dispatch
    assert desk.co.publisher.calls == [] and "documentary" in said
    assert desk.db.not_posted_choice(run_id) == "open"


_LOCK_HOLDER = ("import sys\nfrom src.publication_lock import publication_lock\n"
                "with publication_lock(sys.argv[1], sys.argv[2]):\n"
                "    print('held', flush=True)\n    sys.stdin.readline()\n")


def _item_actions(desk, run_id):
    notice_conditions.sync(desk.db)
    item = _open_items(desk.db, run_id)[notice_conditions.PREFIX + "notposted:" + run_id]
    return item, [a["callback_data"] for a in item["actions"]]


def test_r3_r2_4_a_retry_is_under_way_while_another_process_holds_its_upload_lock(desk, monkeypatch):
    """Lander ruling R2-4: a retry claim is dead (its own It posted / It didn't post offered) only when its upload lock
    is free; while another process holds it the retry is under way, however old the claim."""
    import subprocess
    import sys
    from pathlib import Path
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    holder = subprocess.Popen([sys.executable, "-c", _LOCK_HOLDER, str(desk.db.db_path), run_id],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              cwd=str(Path(__file__).resolve().parents[1]))
    try:
        assert holder.stdout.readline().strip() == "held"
        assert desk.db.choose_not_posted(run_id, "retrying") is None      # that process's retry claimed the choice
        with desk.db._conn() as conn:                                     # however old: no timer decides
            conn.execute("UPDATE settings SET updated_at = '2026-01-01T00:00:00+00:00' WHERE key = ?",
                         ("not_posted:" + run_id,))
        assert not desk.db.retry_unanswered(run_id)
        item, actions = _item_actions(desk, run_id)
        assert actions == [f"chist:{key}"] and "under way" in item["body"]
        for verb in ("rpok", "rpno"):                                     # an answer tapped meanwhile: refused
            said = _said(desk.tap(f"{verb}:{key}:1"))
            assert "Nothing was changed" in said and "under way" in said
        assert desk.db.not_posted_choice(run_id) == "retrying" and _topic_status(desk, topic) == "failed"
    finally:
        holder.stdin.close()
        holder.wait(timeout=60)
    assert desk.db.retry_unanswered(run_id)                               # the process ended: the lock is free
    item, actions = _item_actions(desk, run_id)
    assert [a.partition(":")[0] for a in actions] == ["rpok", "rpno", "chist"]
    assert item["title"] == "Did the retry post?"
    desk.tap(actions[1])
    assert desk.db.not_posted_choice(run_id) == "open" and desk.co.publisher.calls == []


def test_r3_r2_4_retry_reel_holds_the_upload_lock_through_its_upload(desk, monkeypatch):
    """Another handle on the lock, in this process: refused while Retry Reel uploads; free once its receipt is
    written, and only then is the unknown retry offered its answer."""
    from src.publication_lock import exclusive, publication_lock
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    seen = []

    def upload(envelope, dry_run=False):
        with exclusive(desk.db.db_path, run_id) as free:
            seen.append((free, desk.db.retry_unanswered(run_id)))
        desk.co.publisher.calls.append(("reel", envelope.get("platforms"), dry_run))
        return {"status": "unknown", "error": "timeout"}
    monkeypatch.setattr(desk.co.publisher, "publish_reel", upload)
    desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))
    assert seen == [(False, False)] and desk.db.not_posted_choice(run_id) == "retrying"
    assert desk.db.retry_unanswered(run_id)
    with publication_lock(desk.db.db_path, run_id):                       # held by another handle: under way again
        assert not desk.db.retry_unanswered(run_id)
        assert "under way" in desk.co.retry_reel(run_id) and len(desk.co.publisher.calls) == 1


def _cbs(calls):
    out = []
    for _, d in calls:
        m = d.get("reply_markup")
        rows = (json.loads(m) if isinstance(m, str) else m or {}).get("inline_keyboard", [])
        out += [b.get("callback_data", "") for row in rows for b in row]
    return out


def test_r3_r2_2_an_older_retrys_answer_never_settles_a_later_retry(desk, monkeypatch):
    """Retry 1 unknown, answered It didn't post; retry 2 unknown; retry 1's It posted button tapped again: refused with
    retry 2's own answer on the screen, nothing published or uploaded; retry 2's own answer then settles it."""
    run_id, topic, key, _ = _not_posted(desk, monkeypatch, outcome="unknown")
    desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))      # retry 1: unknown
    _, actions = _item_actions(desk, run_id)
    old_ok, old_no = actions[:2]
    assert (old_ok, old_no) == (f"rpok:{key}:1", f"rpno:{key}:1") and all(len(a.encode()) <= 64 for a in actions)
    desk.tap(old_no)                                                         # retry 1 did not post
    desk.tap(_yes_in(desk.tap(f"retryreelask:{key}"), "retryreel"))      # retry 2: unknown too
    assert desk.db.not_posted_choice(run_id) == "retrying" and len(desk.co.publisher.calls) == 2
    for stale in (old_ok, f"rpok:{key}"):                                    # retry 1's button; a bare one
        calls = desk.tap(stale)
        said = _said(calls)
        assert "Nothing was changed" in said and "retry 2" in said.lower()
        assert f"rpok:{key}:2" in _cbs(calls) and old_ok not in _cbs(calls)
        assert desk.db.not_posted_choice(run_id) == "retrying"
        assert desk.db.get_run(run_id)["status"] == "failed" and _topic_status(desk, topic) == "failed"
    assert len(desk.co.publisher.calls) == 2
    _, actions = _item_actions(desk, run_id)
    assert actions[:2] == [f"rpok:{key}:2", f"rpno:{key}:2"]
    desk.tap(actions[0])
    assert desk.db.not_posted_choice(run_id) == "posted" and _topic_status(desk, topic) == "published"
    assert len(desk.co.publisher.calls) == 2


def _retry_receipts(desk, run_id):
    return [(p["status"], json.loads(p["response_payload_json"] or "{}")) for p in desk.db.list_publications(run_id)
            if p["channel"] == "reel-retry"]


@pytest.mark.parametrize("answer", ["rpok", "rpno"])
def test_r3_r2_3_a_dead_retry_answered_writes_its_receipt_so_the_count_holds(desk, monkeypatch, answer):
    """Retry 1 claimed the choice and its process died before any receipt (its lock free). Its answer writes retry 1's
    receipt in the same transaction: after It didn't post the next question says retry 2 of 2; after It posted the
    receipt says published and nothing is offered again."""
    from src.publication_lock import publication_lock
    run_id, topic, key, _ = _not_posted(desk, monkeypatch)
    with publication_lock(desk.db.db_path, run_id):                       # retry 1's process, mid-upload, then dies
        assert desk.db.choose_not_posted(run_id, "retrying",
                                         retry={"n": 1, "platforms": ["facebook", "instagram"]}) is None
    assert _retry_receipts(desk, run_id) == []
    _, actions = _item_actions(desk, run_id)
    desk.tap(actions[0] if answer == "rpok" else actions[1])
    desk.tap(actions[0] if answer == "rpok" else actions[1])              # replayed: one receipt
    receipts = _retry_receipts(desk, run_id)
    assert [(s, p["retry"], p["platforms"]) for s, p in receipts] == [
        ("published" if answer == "rpok" else "failed", "retry1-facebook-instagram", ["facebook", "instagram"])]
    assert receipts[0][1]["answered"] == "by you after the process ended"
    if answer == "rpno":
        assert desk.db.not_posted_choice(run_id) == "open"
        asked = desk.tap(f"retryreelask:{key}")
        assert "(retry 2 of 2)" in _said(asked)
        desk.tap(_yes_in(asked, "retryreel"))
        assert desk.co.publisher.calls == [("reel", ["facebook", "instagram"], False)]
        assert [p["retry"] for _, p in _retry_receipts(desk, run_id)] == ["retry1-facebook-instagram",
                                                                         "retry2-facebook-instagram"]
        assert desk.db.not_posted_choice(run_id) == "posted" and _topic_status(desk, topic) == "published"
    else:
        assert desk.db.not_posted_choice(run_id) == "posted" and _topic_status(desk, topic) == "published"
        assert "not offered" in _said(desk.tap(f"retryreelask:{key}")) and desk.co.publisher.calls == []
