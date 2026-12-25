"""TG group 1, fix round 3 (independent review REVIEW-TG-G1-FIX, findings F1-F8): each finding through the real
Telegram dispatch (typed messages through `_process_update`, taps through `poll_once`/`_handle_callback`, the
standalone waiter through `wait_for_decision`), asserting what is persisted."""
import json
import os
import threading
import time
from pathlib import Path

import pytest

from src import config, control, publishable, telegram_bot
from src import telegram_state as ts
from tests import test_tg_g1_fix_2026_12_05 as base
from tests.test_tg_g1_fix_2026_12_05 import _approved, _coordinator, _issues, _quoted, _reply, _Stop, _typed

chat, cards, two_reviews = base.chat, base.cards, base.two_reviews   # the round's fixtures: the real dispatch


# ------------------------------------------------------------------------------------------------ F1
def _later(monkeypatch, seconds):
    later = time.time() + seconds
    monkeypatch.setattr(telegram_bot.time, "time", lambda: later)


def test_f1_a_stale_bare_issue_source_never_attaches_to_a_later_report(chat, two_reviews, monkeypatch):
    mid = two_reviews
    _typed(chat, "/issue", reply=_quoted(chat, mid, keyboard=False))    # about A; nothing typed after it
    _later(monkeypatch, 3 * 3600)
    _typed(chat, "/issue the dashboard takes long to load")              # hours later, about nothing in particular
    assert _issues(chat) == [None]


def test_f1_an_explicit_issue_never_takes_the_remembered_source(chat, two_reviews):
    mid = two_reviews
    _typed(chat, "/issue", reply=_quoted(chat, mid, keyboard=False))    # about A, prompt still open
    _typed(chat, "/issue the dashboard takes long to load")              # an explicit report: its own words only
    assert _issues(chat) == [None]
    _typed(chat, "Check this crop")                                      # the prompt's answer: still about A
    assert sorted(_issues(chat), key=str) == [None, "rev_a"]


def test_f1_the_source_expires_with_its_prompt(chat, two_reviews, monkeypatch):
    mid = two_reviews
    _typed(chat, "/issue", reply=_quoted(chat, mid, keyboard=False))
    _later(monkeypatch, 3 * 3600)
    _typed(chat, "Check this crop")                                      # the prompt closed: nothing is filed on A
    assert _issues(chat) == []
    _typed(chat, "/issue the dashboard is slow")                         # nor on a later report
    assert _issues(chat) == [None]



def test_two_issues_in_the_same_second_are_both_filed(chat, two_reviews, monkeypatch):
    """Round 3b: issue IDs were stamped to the second, so a second report that second crashed (IntegrityError)."""
    from datetime import UTC, datetime

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 5, 12, 0, 0, tzinfo=tz or UTC)
    monkeypatch.setattr(control, "datetime", Frozen)
    _typed(chat, "/issue the crop cuts the dome")
    _typed(chat, "/issue the music is too loud")
    filed = chat.db.list_open_issues()
    assert sorted(i["critique"] for i in filed) == ["the crop cuts the dome", "the music is too loud"]
    assert len({i["id"] for i in filed}) == 2

# ------------------------------------------------------------------------------------------------ F2
def _pre_deploy(chat, run="rev_a", **change):
    """The run approved on its card, its posting copy then as save_record wrote it before the digest existed."""
    root, mid = _approved(chat, run)
    record = ts.get(chat.db, publishable.REVIEW_COPY, run)
    legacy = {k: v for k, v in record.items() if k not in ("copy_digest", "release_digest")}
    legacy["copy"] = {**legacy["copy"], **change}
    ts.put(chat.db, publishable.REVIEW_COPY, run, legacy)
    with chat.db._conn() as conn:   # approved before r5 bound the record's digest with the approval
        conn.execute("DELETE FROM telegram_transport WHERE namespace='review-copy-approved' AND key LIKE ?",
                     (f"{run}:%",))
    return root


def _startup(chat):
    import main
    main.resume_reviews(_coordinator(chat), lambda run_id, resend: None)


def test_f2_a_pre_deploy_approval_whose_copy_is_proven_is_stamped_at_startup(chat):
    _pre_deploy(chat)
    assert "approved before this check existed" in _coordinator(chat)._binding_problem("rev_a")   # not migrated yet
    _startup(chat)
    record = ts.get(chat.db, publishable.REVIEW_COPY, "rev_a")
    assert record.get("copy_digest") and record.get("release_digest") is None
    assert _coordinator(chat)._binding_problem("rev_a") is None
    assert json.loads(chat.db.get_setting("migration:review-copy-digest"))["stamped"] == ["rev_a"]


def test_f2_a_pre_deploy_approval_whose_copy_cannot_be_proven_is_held_with_the_true_reason(chat):
    _pre_deploy(chat, **{"reel.caption": "Words the card never derived from this payload"})
    _startup(chat)
    record = ts.get(chat.db, publishable.REVIEW_COPY, "rev_a")
    assert "copy_digest" not in record                                              # never stamped
    problem = _coordinator(chat)._binding_problem("rev_a")
    assert "approved before this check existed" in problem and "no longer recorded" not in problem


def test_f2_a_pre_deploy_card_without_the_facebook_carousel_is_held_as_pre_deploy(chat):
    root = _pre_deploy(chat)
    if (root / "carousel_plan.json").exists():
        pytest.skip("a planned carousel binds its plan instead")
    assert not list(root.glob("carousel_fb/*.jpg"))
    bound_before = ts.review_fingerprint(chat.db, "rev_a")   # as a pre-deploy card was bound: no Facebook copy in it
    (root / "carousel_fb").mkdir(exist_ok=True)
    from PIL import Image
    Image.new("RGB", (20, 20), "red").save(root / "carousel_fb" / "carousel_slide_01.jpg")
    mid = chat.db.get_approval("rev_a")["telegram_message_id"]
    ts.put(chat.db, "review-card", f"rev_a:{mid}", bound_before)
    _startup(chat)
    assert "copy_digest" not in ts.get(chat.db, publishable.REVIEW_COPY, "rev_a")
    problem = _coordinator(chat)._binding_problem("rev_a")
    assert "approved before this check existed" in problem and "changed after you approved" not in problem



def test_f2_a_held_pre_deploy_booking_names_the_button_that_works_on_its_screen(chat, monkeypatch):
    """Round 3b/3c: the blocked Reel booking's notice and episode screen advise ♻️ Make a new version, which is on
    both (a resend refuses an approved run)."""
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from src.posting_view import posting_episode
    _pre_deploy(chat, **{"reel.caption": "Words the card never derived from this payload"})
    _startup(chat)
    slot = datetime.now(UTC) - timedelta(minutes=1)
    chat.db.update_run("rev_a", "scheduled")
    chat.db.add_scheduled_post("rev_a", "reel", slot.isoformat(), [])
    co = _coordinator(chat)
    co.schedule_posts, co.only_promoted, co.alerts = True, False, []
    co.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    co._alert = lambda text, buttons=None: co.alerts.append((text, buttons))
    co.publish_run = lambda rid, **k: co._require_binding(rid)   # the live boundary's own proof check
    co.post_due(now=slot + timedelta(minutes=1))
    blocked = chat.db.list_scheduled_posts(("blocked",), run_id="rev_a")
    assert blocked and "approved before this check existed" in blocked[0]["detail"]["reason"]
    assert "resend" not in blocked[0]["detail"]["reason"].lower()
    text, buttons = co.alerts[-1]
    assert "approved before this check existed" in text and "Make a new version" in text
    _advice_names_its_buttons(text, buttons)
    page, rows = posting_episode(chat.db, "rev_a")
    assert "approved before this check existed" in page
    _advice_names_its_buttons(page, rows)
    assert any(b["callback_data"].startswith("newversionask:") for row in rows for b in row)


def _released_card(chat, facebook_as_instagram):
    """A card approved on the release before the per-platform texts (review REVIEW-CAND12-BAIT-MERGE): no version
    stamp, none of the labels derived since, and (an older _caption_for had no Facebook order of its own) the
    Facebook carousel caption equal to the Instagram one."""
    _pre_deploy(chat)
    record = ts.get(chat.db, publishable.REVIEW_COPY, "rev_a")
    record.pop(publishable.PER_PLATFORM, None)
    copy = {k: v for k, v in record["copy"].items() if k not in publishable._DERIVED}
    if facebook_as_instagram:
        assert "carousel.instagram" in copy and "carousel.facebook" in copy   # the case needs a carousel
        copy["carousel.facebook"] = copy["carousel.instagram"]
    record["copy"] = copy
    ts.put(chat.db, publishable.REVIEW_COPY, "rev_a", record)
    assert publishable.is_legacy_card(record)
    return record


@pytest.mark.parametrize("facebook_as_instagram", [False, True], ids=["current-carousel-texts", "released-carousel"])
def test_a_released_legacy_card_is_stamped_at_startup_and_nothing_holds_it(chat, facebook_as_instagram):
    """REVIEW-CAND12-BAIT-MERGE (2): G1's checked_review_copy compared the carousel exactly, so a run approved on the
    released card with a carousel (Facebook caption = Instagram's) was held at startup as "approved before this check
    existed", against the lander's ruling that legacy cards post (REL-BAIT F1). Alt texts and the key set stay
    strict."""
    record = _released_card(chat, facebook_as_instagram)
    assert publishable.checked_review_copy(chat.db, chat.db.get_run("rev_a"), record).get("error") is None
    _startup(chat)
    assert json.loads(chat.db.get_setting("migration:review-copy-digest"))["stamped"] == ["rev_a"]
    assert ts.get(chat.db, publishable.REVIEW_COPY, "rev_a").get("copy_digest")
    assert _coordinator(chat)._binding_problem("rev_a") is None


def test_a_released_legacy_card_with_another_alt_text_or_caption_is_still_refused(chat):
    """The legacy allowance covers the Facebook caption and a bait-stripped Instagram one only: an alt text the
    current post does not carry, or another Instagram caption, is refused."""
    record = _released_card(chat, True)
    run = chat.db.get_run("rev_a")
    extra = {**record, "copy": {**record["copy"], "alt.slide_99": "A picture the post does not carry"}}
    assert "carousel text differs" in publishable.checked_review_copy(chat.db, run, extra)["error"]
    other = {**record, "copy": {**record["copy"], "carousel.instagram": "Another caption the card never derived"}}
    assert "carousel text differs" in publishable.checked_review_copy(chat.db, run, other)["error"]

# ------------------------------------------------------------------------------------------------ F3
@pytest.mark.parametrize("age, withdrawn", [(5, False), (telegram_bot.PAIR_JOURNAL_SECONDS + 60, True)],
                         ids=["fresh-of-another-process", "stale-of-another-process"])
def test_f3_the_reaper_never_withdraws_a_fresh_pair_of_another_process(cards, age, withdrawn):
    chat = cards
    chat.review("rev_a")
    # the worker process (another pid) sent the video and journaled it; the daemon's reaper sweeps
    ts.put(chat.db, telegram_bot.PAIR_JOURNAL, "rev_a",
           {"revision": 0, "mids": [555], "pid": os.getpid() + 1, "at": time.time() - age})
    chat.bot.reap_decided_reviews()
    assert (555 in chat.wire.deleted) is withdrawn
    assert (ts.get(chat.db, telegram_bot.PAIR_JOURNAL, "rev_a") is None) is withdrawn


# ------------------------------------------------------------------------------------------------ F4
def _wait(chat, mid, script):
    """wait_for_decision as the standalone waiter runs it (this process polls), fed `script` one update a poll."""
    step = iter(range(1, 50))
    dash = []
    chat.bot.show_dashboard = lambda *a, **k: dash.append(a[0] if a else k.get("text")) or True

    def updates(method, data, files):
        if method != "getUpdates":
            return None
        i = next(step)
        if i > len(script):
            raise _Stop()
        kind, value = script[i - 1]
        if kind == "cb":
            cq = {"id": f"w{i}", "data": value(chat, mid) if callable(value) else value,
                  "from": {"id": 7, "first_name": "Op"}, "message": {"message_id": mid, "chat": {"id": 100}}}
            return _reply(result=[{"update_id": 500 + i, "callback_query": cq}])
        if "message" not in json.loads(data["allowed_updates"]):
            return _reply(result=[])                       # Telegram never hands the message over
        msg = {"message_id": 800 + i, "from": {"id": 7}, "chat": {"id": 100}, "text": value, "date": int(time.time())}
        return _reply(result=[{"update_id": 500 + i, "message": msg}])
    chat.wire.intercept = updates
    try:
        out = chat.bot.wait_for_decision("rev_a", timeout_seconds=60, poll_interval=0)
    except _Stop:
        out = "still waiting"
    chat.wire.intercept = None
    # A typed slow command (/issue: SLOW_COMMANDS) runs as an operator job on the bot's command workers; join them,
    # so the assertions read what the commands did, never a race with their thread (CI 47688372337: 0 == 1)
    workers = chat.bot._workers
    if workers is not None:   # bounded (review CAND12-HARNESS b): a command that never ends fails, never hangs
        joiner = threading.Thread(target=workers.shutdown, kwargs={"wait": True}, daemon=True)
        joiner.start()
        joiner.join(30)
        assert not joiner.is_alive(), "a typed command never finished: its worker still runs after 30 s"
        chat.bot._workers = None
    assert not chat.bot.jobs.active
    return out, dash


def _other_chip(chat, mid):
    rows = json.loads(chat.wire.msgs[mid]["reply_markup"])["inline_keyboard"]
    return next(d for row in rows for b in row
                if (d := ts.decode(chat.db, b["callback_data"])).startswith("rvs:") and ":other:" in d)


def test_f4_commands_typed_while_the_waiter_asks_for_words_are_processed(chat, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ISSUES_DIR", tmp_path / "issues", raising=False)
    chat.review("rev_a")
    mid = chat.send("rev_a")
    before = max(chat.wire.msgs)
    _wait(chat, mid, [("cb", lambda c, m: c.wire.button(c.db, m, "rvr")), ("cb", _other_chip),
                      ("msg", "/issue the crop cuts the dome"), ("msg", "/help")])
    issues = chat.db.list_open_issues()
    assert len(issues) == 1 and "the crop cuts the dome" in issues[0]["critique"]
    assert any("Help" in str(d.get("text")) for m, d in chat.wire.msgs.items() if m > before)
    assert chat.bot.review.armed()                         # the panel still waits for its words
    assert chat.decision("rev_a") == "pending"


def test_f4_plain_text_the_waiter_has_no_prompt_for_is_answered(chat):
    chat.review("rev_a")
    mid = chat.send("rev_a")
    _, dash = _wait(chat, mid, [("msg", "hello there")])
    assert 801 not in chat.wire.deleted and dash == [telegram_bot.TelegramApprovalBot.UNANSWERED]


def test_f4_edit_text_in_the_standalone_waiter_is_applied(chat):
    chat.review("rev_a")
    mid = chat.send("rev_a")
    edits = []
    chat.bot.standalone_actions = {"edit": lambda run_id, changes, expected_revision=None:
                                   edits.append((run_id, changes, expected_revision)) or "✏️ Caption updated."}
    _wait(chat, mid, [("cb", lambda c, m: c.wire.button(c.db, m, "rve")), ("msg", "caption: A brand new caption")])
    assert edits == [("rev_a", {"caption": "A brand new caption"}, 0)]


def test_f4_edit_text_with_nothing_to_apply_it_is_refused_with_a_notice(chat):
    chat.review("rev_a")
    mid = chat.send("rev_a")
    _wait(chat, mid, [("cb", lambda c, m: c.wire.button(c.db, m, "rve")), ("msg", "caption: A brand new caption")])
    assert "Editing works while the bot" in (chat.bot.review.view().get("notice") or "")


def test_f4_edit_text_with_no_command_handler_is_refused_with_a_notice(chat):
    chat.review("rev_a")
    mid = chat.send("rev_a")
    _wait(chat, mid, [("cb", lambda c, m: c.wire.button(c.db, m, "rve"))])
    prompt = chat.bot.review.waiting_input("7")
    assert prompt and prompt["face"] == "edit"
    assert chat.bot.review.typed("caption: A brand new caption", None, prompt)
    assert "your text was not applied" in chat.bot.review.view().get("notice")
    assert chat.db.get_run("rev_a")["script_payload"].get("caption") != "A brand new caption"


# ------------------------------------------------------------------------------------------------ F5 / F7
def _poll_tap(chat, data, mid, **message):
    """One tap through the daemon's poll (its generic "Request received" answer first), handled at once."""
    chat.bot._queue_navigation = lambda work: work() or True
    cq = {"id": f"p{len(chat.wire.answers)}", "data": data, "from": {"id": 7, "first_name": "Op"},
          "message": {"message_id": mid, "chat": {"id": 100}, **message}}
    served = []

    def updates(method, payload, files):
        if method != "getUpdates":
            return None
        if served:
            return _reply(result=[])
        served.append(1)
        return _reply(result=[{"update_id": 700 + len(chat.wire.answers), "callback_query": cq}])
    chat.wire.intercept = updates
    before = max(chat.wire.msgs)
    try:
        chat.bot.poll_once(control.make_command_handler(chat.db, lambda: None, lambda: ""), timeout=0)
    finally:
        chat.wire.intercept = None
    return [d for m, d in chat.wire.msgs.items() if m > before]


def _form_open(chat):
    return chat.db.get_setting(control.EDIT_OPEN_KEY + ":7")


def test_f5_a_stale_v2_edit_tap_says_the_review_changed(cards):
    chat = cards
    chat.review("rev_a")
    old = chat.send("rev_a")
    old_edit = chat.wire.button(chat.db, old, "edit")
    assert chat.send("rev_a") != old
    sent = _poll_tap(chat, old_edit, old, video={"file_id": "v"})
    assert chat.wire.answers[-1] == "Request received"            # the tap's one answer was already used
    assert any(telegram_bot.CHANGED_REVIEW_TEXT in str(d.get("text")) for d in sent)
    assert not _form_open(chat)


def test_f7_an_old_legacy_edit_is_redrawn_for_its_revision_and_opens_nothing(cards, monkeypatch):
    chat = cards
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", False, raising=False)
    chat.review("rev_a")
    mid = chat.send("rev_a")
    key = chat.db.run_key("rev_a")
    markup = json.loads(chat.wire.msgs[mid]["reply_markup"])          # as a card delivered before the upgrade drew it
    for row in markup["inline_keyboard"]:
        for b in row:
            if ts.decode(chat.db, b["callback_data"]).startswith("edit:"):
                b["callback_data"] = f"edit:{key}"
    chat.wire.msgs[mid]["reply_markup"] = json.dumps(markup)
    sent = _poll_tap(chat, f"edit:{key}", mid)
    assert not _form_open(chat)
    assert any("redrawn" in str(d.get("text")) for d in sent)
    current = chat.wire.button(chat.db, mid, "edit")
    assert current == f"edit:{key}:{chat.db.get_approval('rev_a')['revision']:x}"
    _poll_tap(chat, current, mid)
    assert _form_open(chat)


def test_f7_cli_approve_names_the_review_on_screen_and_how_to_approve_this_one(chat, monkeypatch, capsys):
    import main
    for run in ("rev_a", "rev_b"):
        chat.review(run)
        chat.send(run)
    mid = chat.bot.review.message()
    chat.tap("rvp:" + chat.db.run_key("rev_a"), mid)                   # the panel shows A; B waits in the list
    monkeypatch.setattr(main, "PipelineDatabase", lambda: chat.db)
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    assert main.main(["review", "approve", "rev_b"]) == 1
    out = capsys.readouterr().out
    assert f"shows run #{chat.db.run_key('rev_a')}" in out and "review panel" in out and "review send rev_b" in out
    assert chat.decision("rev_b") == "pending"


# ------------------------------------------------------------------------------------------------ F8
def _tokens(chat):
    with chat.db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM telegram_transport WHERE namespace=?",
                            (control.PROMOTE_CONSENT,)).fetchone()[0]


@pytest.mark.parametrize("held", [True, False], ids=["held-run", "postable-run"])
def test_f8_post_now_writes_a_confirmation_only_when_it_can_post(chat, monkeypatch, held):
    from src import publisher
    for cls in (publisher.InstagramGraphPublisher, publisher.FacebookPageReelsPublisher):
        monkeypatch.setattr(cls, "configured", lambda self: True)   # accounts set up: Post now can be offered
    root, _ = _approved(chat)
    chat.db.update_run("rev_a", "simulated")
    if held:
        (root / "release_report.json").unlink()                   # the live gate cannot read it: not postable
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "")
    for _ in range(3):                                              # the confirmation drawn again and again
        text, rows = handler("postnowask", chat.db.run_key("rev_a"))
    offered = [b["callback_data"] for row in rows for b in row if b["callback_data"].startswith("postnow:")]
    assert _tokens(chat) == (0 if held else 3)
    assert bool(offered) is not held
    assert ("Not offered for posting" in text) is held


# ------------------------------------------------------------------------------------------------ F6
def _edit_coordinator(db, sent, notes):
    from types import SimpleNamespace

    from main import PipelineCoordinator
    co = PipelineCoordinator.__new__(PipelineCoordinator)
    co.db = db
    co.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    co._verify_final_copy = lambda *args, **kw: None
    co.telegram_bot = SimpleNamespace(
        _strip_buttons=lambda mid: None, notify=lambda text, **kw: notes.append((text, kw)) or True,
        send_approval_request=lambda video, thumb, payload, rid: sent.append((Path(video).name, time.time())))
    return co


def _join_review_video_threads():
    import threading
    for t in threading.enumerate():
        if t.name == "review-video":
            t.join(10)


def test_f6_an_edit_prepares_a_pre_deploy_review_video_off_the_chat_thread(db, tmp_path, monkeypatch):
    import threading

    from src.video_composer import VideoComposer
    from tests.test_telegram_release_safety import ready_review
    root = ready_review(db, tmp_path)                       # a review from before proxies were recorded
    encoded, sent, notes = [], [], []

    def encode(master, proxy):
        encoded.append(threading.current_thread().name)
        proxy.write_bytes(b"small")
        ts.record_proxy(master, proxy)
    monkeypatch.setattr(VideoComposer, "make_review_proxy", staticmethod(encode))
    monkeypatch.setattr("src.release.write_release_report", lambda run: {"checks": []})
    result = _edit_coordinator(db, sent, notes).edit_copy("review", {"title": "New title"})
    _join_review_video_threads()
    assert encoded == ["review-video"] and threading.current_thread().name not in encoded
    assert "being prepared" in result
    assert [name for name, _ in sent] == ["review_proxy.mp4"]
    assert any("Preparing the review video" in text for text, _ in notes)
    assert (root / "review_proxy.mp4").is_file()


def _no_encoder(monkeypatch, root):
    from src.video_composer import VideoComposer

    def fail(master, proxy):
        raise RuntimeError("ffmpeg exited with status 1")
    monkeypatch.setattr(VideoComposer, "make_review_proxy", staticmethod(fail))
    with (root / "master.mp4").open("wb") as f:              # a master over Telegram's 50 MB
        f.truncate(50 * 1024 * 1024 + 1024)


def test_f6_an_edit_whose_video_cannot_be_prepared_says_so_with_resend(db, tmp_path, monkeypatch):
    from tests.test_telegram_release_safety import ready_review
    root = ready_review(db, tmp_path)
    _no_encoder(monkeypatch, root)
    sent, notes = [], []
    monkeypatch.setattr("src.release.write_release_report", lambda run: {"checks": []})
    _edit_coordinator(db, sent, notes).edit_copy("review", {"title": "New title"})
    _join_review_video_threads()
    assert sent == []
    failure = [(text, kw) for text, kw in notes if "Review not sent" in text]
    assert failure and "over Telegram's 50 MB" in failure[0][0] and "ffmpeg exited" in failure[0][0]
    assert any(str(b.get("callback_data", "")).startswith("resend:") for b in failure[0][1].get("buttons") or [])


def test_f6_a_resend_whose_video_cannot_be_prepared_is_refused_not_lost(db, tmp_path, monkeypatch):
    from tests.test_telegram_release_safety import ready_review
    root = ready_review(db, tmp_path)
    _no_encoder(monkeypatch, root)
    db.update_run("review", "timeout")
    sent, notes = [], []
    try:
        _edit_coordinator(db, sent, notes).request_approval("review")
        refused = ""
    except Exception as e:  # noqa: BLE001 - the stand-in bot cannot wait: a send that went on ends there
        refused = str(e)
    assert sent == []                                        # the 50 MB+ master was never handed to Telegram
    assert "over Telegram's 50 MB upload limit" in refused and "Resend it" in refused
    assert any("Preparing the review video" in text for text, _ in notes)


def test_f6_moving_a_review_into_the_panel_never_waits_on_its_video(chat, monkeypatch):
    """Round 3b: redeliver_review (the clean chat's first-start move of the waiting reviews, run while the layout is
    rebuilt) makes a pre-deploy review video in a `review-video` thread, not on the caller's."""
    import threading

    from src.video_composer import VideoComposer
    root, _ = chat.review("rev_a")
    release, made, encoded = threading.Event(), threading.Event(), []

    def encode(master, proxy):
        encoded.append(threading.current_thread().name)
        release.wait(60)                                     # a slow encode: the caller must not be waiting on it
        proxy.write_bytes(b"small")
        ts.record_proxy(master, proxy)
        made.set()
    monkeypatch.setattr(VideoComposer, "make_review_proxy", staticmethod(encode))
    chat.bot.redeliver_review(chat.db.get_run("rev_a"))
    waited = made.is_set()                                   # by order, not by the clock: back before the video is made
    release.set()
    _join_review_video_threads()
    assert not waited and encoded == ["review-video"]
    assert chat.wire.shows(chat.bot.review.message()) == ts._sha256(root / "review_proxy.mp4")



# ------------------------------------------------------------------------------------------------ round 3c (F2-R)
ACTIONS_NAMED = ("Make a new version", "Undo", "Resend", "Cancel booking", "Retry", "Post for real", "Edit text")


def _advice_names_its_buttons(text, buttons):
    """Every action the screen's words name is a button on that screen."""
    labels = " | ".join(b.get("text", "") for row in (buttons or []) for b in row)
    for action in ACTIONS_NAMED:
        if action.lower() in text.lower():
            assert action.lower() in labels.lower(), f"{action!r} is advised but not on the screen: {labels}"


def _held_dry_run(chat):
    _pre_deploy(chat, **{"reel.caption": "Words the card never derived from this payload"})
    _startup(chat)
    chat.db.update_run("rev_a", "simulated")


def test_f2r_a_held_dry_run_is_not_offered_post_for_real_and_its_screen_has_a_working_new_version(chat):
    import main
    _held_dry_run(chat)
    key = chat.db.run_key("rev_a")
    assert "rev_a" not in [r["run_id"] for r in control.post_candidates(chat.db)]       # Reviews, dashboard, Pin
    history, rows = control.history_details(chat.db, key)
    assert not any(b["callback_data"].startswith("postreal:") for row in rows for b in row)
    co = _coordinator(chat)
    rerendered = []
    def rerender(run_id):
        rerendered.append(run_id)
        return "♻️ Re-render started"
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "", run_actions={
        "newversion": lambda run_id: main.new_version(co, run_id, rerender)})
    text, rows = handler("postreal", key)                                                  # a typed /post or old button
    assert "Not offered for posting" in text and "approved before this check existed" in text
    assert not any(b["callback_data"].startswith(("promote:", "postnow:")) for row in rows for b in row)
    _advice_names_its_buttons(text, rows)
    ask = next(b["callback_data"] for row in rows for b in row if b["text"] == "♻️ Make a new version")
    asked, rows = handler(*ask.split(":", 1))
    assert "A new version is made from this one" in asked
    yes = next(b["callback_data"] for row in rows for b in row if b["callback_data"].startswith("newversion:"))
    handler(*yes.split(":", 1))
    assert rerendered == ["rev_a"] and chat.db.get_run("rev_a")["status"] == "regenerate"


def test_f2r_post_now_of_a_held_dry_run_names_only_what_is_on_its_screen(chat, monkeypatch):
    from src import publisher
    for cls in (publisher.InstagramGraphPublisher, publisher.FacebookPageReelsPublisher):
        monkeypatch.setattr(cls, "configured", lambda self: True)
    _held_dry_run(chat)
    text, rows = control.make_command_handler(chat.db, lambda: None, lambda: "")("postnowask", chat.db.run_key("rev_a"))
    assert "Not offered for posting" in text and "Make a new version" in text
    _advice_names_its_buttons(text, rows)


@pytest.mark.parametrize("step", ["fbcaptions", "fbcover", "ytthumb", "ytshort"])
def test_f2r_a_finishing_step_on_a_live_reel_never_advises_a_new_version(chat, monkeypatch, step):
    _pre_deploy(chat, **{"reel.caption": "Words the card never derived from this payload"})
    _startup(chat)
    chat.db.update_run("rev_a", "published")
    topic = chat.db.get_run("rev_a")["topic_id"]
    chat.db.record_publication(topic, "rev_a", "facebook", "published",
                               {"post_urls": {"facebook": "https://example.invalid/reel/123"}})
    if step == "ytthumb":   # the Short is live too: its thumbnail is the step
        chat.db.record_publication(topic, "rev_a", "youtube-shorts", "published",
                                   {"post_urls": {"youtube": "https://youtube.com/shorts/abcdefgh"}})
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    co = _coordinator(chat)
    actions = {"fbcaptions": co.add_facebook_captions, "fbcover": co.set_facebook_cover,
               "ytthumb": co.set_youtube_thumbnail, "ytshort": co.post_youtube_short}
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "", run_actions=actions)
    reply = handler(step, chat.db.run_key("rev_a"))
    text, rows = reply if isinstance(reply, tuple) else (str(reply), [])
    assert "approved before this check existed" in text, text[:200]
    assert "Make a new version" not in text and "already live" in text
    _advice_names_its_buttons(text, rows)


def test_f2r_a_carousel_booking_after_the_live_reel_never_advises_a_new_version(chat):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    root = _pre_deploy(chat, **{"reel.caption": "Words the card never derived from this payload"})
    _startup(chat)
    chat.db.update_run("rev_a", "published")
    slot = datetime.now(UTC) - timedelta(minutes=1)
    post = chat.db.add_scheduled_post("rev_a", "carousel", slot.isoformat(), [str(root / "thumbnail_cover.jpg")])
    co = _coordinator(chat)
    co.schedule_posts, co.only_promoted, co.alerts = True, False, []
    co.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None)
    co._alert = lambda text, buttons=None, **kw: co.alerts.append((text, buttons))
    booking = next(p for p in chat.db.list_scheduled_posts(("pending",)) if p["id"] == post)
    co._post_photos(booking, chat.db.get_run("rev_a"), "carousel")
    said = [(t, b) for t, b in co.alerts if "approved before this check existed" in t]
    assert said, co.alerts
    text, buttons = said[-1]
    assert "Make a new version" not in text and "already live" in text
    _advice_names_its_buttons(text, buttons)


def test_f2r_the_promote_reply_says_not_posted_once(chat, monkeypatch):
    _held_dry_run(chat)
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {"status": "pass"})
    co = _coordinator(chat)
    co.schedule_posts = False
    co.publish_run = lambda rid, **k: co._require_binding(rid)   # the live boundary's own proof check
    reply = co.promote_run("rev_a", now=True)
    assert reply.count("Not posted") == 1 and "approved before this check existed" in reply
