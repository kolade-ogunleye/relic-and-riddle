"""rc102: the serious faults of the bot chat found by the hunt of 28 December 2026, a class at a time: the second half
of a double tap, a slow upload, a post that failed, an approval the checks refuse, a possible flash, a carousel nobody
knows of, a forgotten picture upload, and three dead ends."""
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import autopilot, config, control, image_upload, notice_conditions, notifications as notes, posting_view
from src import recovery, telegram_bot, telegram_images, telegram_ui
from src.release import ReleaseBlocked
from src.review_panel import REVIEW_ACTIONS
from tests import test_rc93_look as look93

bench, db, still, clean_chat = look93.bench, look93.db, look93.still, look93.clean_chat
codes = look93.codes


def wait_for(what, seconds=20.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.01)


def topic_of(db, n=0):
    return db.list_all_topics()[n]["id"]


# ------------------------------------------------------------------ 1. the second half of a double tap
# What is not held back, and why. A new button is sorted here on purpose
NOT_HELD = {
    "n": "held by the action it names; Dismiss and Later have their Undo on the pinned card",
    "close": "only closes a card", "done": "only closes a card",
    "jobkeep": "changes nothing", "pkeep": "changes nothing", "pstop": "only asks",
    "v2.ask": "only shows the picture a question is about",
    "v2.pic": "names the picture and what it becomes, and stays under it",
    "v2.view": "names the picture and what it shows now, and stays under it", "cov": "only shows another cover",
}


def test_every_button_that_starts_decides_or_answers_is_held_back():
    def only_shows(code):
        return (telegram_ui.replayable(f"{code}:") or telegram_ui.opens_only(f"{code}:")
                or code in telegram_ui.NOTE_PAGES)
    sorted_ = telegram_ui.HELD_BACK | set(NOT_HELD) | REVIEW_ACTIONS   # the review's own have their own times
    assert {c for c in telegram_ui.BUTTONS if not only_shows(c)} - sorted_ == set()
    assert not telegram_ui.HELD_BACK & (set(NOT_HELD) | REVIEW_ACTIONS)
    assert telegram_ui.HELD_BACK <= telegram_ui.BUTTONS
    assert telegram_ui.UPLOADS <= telegram_ui.HELD_BACK | {"shfind", "v2.reelhistory"}
    assert notes.ANSWERS <= telegram_ui.HELD_BACK


def test_each_answer_and_decision_waits_until_the_page_stood_still(still):
    still.handler = still.bot.command_handler = lambda command, args: still.asked.append(command) or "Done."
    still.tap("qrefresh:", still.home())
    before = list(still.asked)
    for code in sorted(telegram_ui.HELD_BACK):
        assert still.tap(f"{code}:1:x", still.home()) == telegram_ui.JUST_MOVED and still.asked == before, code
    still.rest()
    still.tap("ttok:1", still.home())
    assert still.asked == [*before, "ttok"]


def test_a_double_tap_on_it_posted_answers_for_one_post(still):
    db, asked = still.db, []
    still.handler = still.bot.command_handler = lambda command, args: asked.append(f"{command}:{args}") or "Recorded."
    for n in (1, 2):
        run = f"run_{n}"
        db.create_run(run, topic_of(db, n))
        db.update_run(run, "publish_unknown")
        notes.post(db, notes.NEEDS, f"unconfirmed:{run}", "Did it go out?", "Look.", run=run,
                   now=time.time() + 60 - n,   # the newest lead the card, however quick the computer
                   actions=notes.upload_question(db.run_key(run)))
    card = int(db.get_telegram_card("layout:notifications")["message_id"])
    still.bot.layout.tick(force=True)
    still.rest()

    def first():
        return next(d for row in still.chat.rows(card) for b in row for d in [b["callback_data"]]
                    if b["text"] == "It posted")
    one = first()
    still.tap(one, card)
    assert len(asked) == 1 and first() != one   # the next post's question stands in its place
    assert still.tap(first(), card) == telegram_ui.JUST_MOVED and len(asked) == 1


def poll(bot, tap):
    """One tap through the real intake, whose work runs on the bot's own threads."""
    real, bot.layout.start = bot._api, lambda: None   # no thread of the layout's own outlives the test
    bot._api = lambda method, *a, **k: ([tap] if method == "getUpdates" else real(method, *a, **k))
    try:
        bot.poll_once(bot.command_handler, timeout=0)
    finally:
        bot._api = real


numbers = iter(range(700_000, 800_000))


def a_tap(bench, data, mid=None):
    n = next(numbers)
    mid = mid or bench.home()
    return {"update_id": n, "callback_query": {
        "id": str(n), "data": data, "from": {"id": int(next(iter(bench.bot.approver_ids)))},
        "message": {"message_id": mid, "chat": {"id": bench.bot.chat_id}}}}


@pytest.fixture
def slow(bench):
    """The bot whose uploads wait for `go`; `asked` is what reached the handler, `said` the taps' toasts."""
    del bench.bot._queue_navigation   # the bot's own threads
    bench.go, bench.asked, bench.said = threading.Event(), [], []
    answer = bench.bot._answer_callback
    bench.bot._answer_callback = lambda cq, text="", *a, **k: bench.said.append(text) or answer(cq, text, *a, **k)

    def handler(command, args):
        bench.asked.append(command)
        if command in telegram_ui.UPLOADS:
            assert bench.go.wait(30)
            return f"{command} is over.", [[telegram_ui.HOME]]
        return f"PAGE {command}", [[telegram_ui.HOME]]
    bench.handler = bench.bot.command_handler = handler
    yield bench
    bench.go.set()
    bench.bot.drain()


def test_a_second_tap_while_the_first_is_at_work_is_answered_so(slow):
    """It took the page's one-use Yes for gone and said "Not posted" of the Reel that was being uploaded."""
    for _ in range(2):
        poll(slow.bot, a_tap(slow, "postnow:1:tok"))
    wait_for(lambda: "postnow" in slow.asked)
    assert telegram_ui.IN_HAND in slow.said and slow.asked.count("postnow") == 1
    slow.go.set()
    wait_for(lambda: "postnow is over." in slow.text() and not slow.bot._taps_in_hand)
    poll(slow.bot, a_tap(slow, "postnow:1:tok"))   # done with: the same button counts again
    wait_for(lambda: slow.asked.count("postnow") == 2)


def test_two_uploads_leave_every_page_and_answer_at_once(slow):
    poll(slow.bot, a_tap(slow, "retryreel:1:a"))
    poll(slow.bot, a_tap(slow, "retryreel:2:b"))
    wait_for(lambda: slow.asked.count("retryreel") == 2)
    poll(slow.bot, a_tap(slow, "cposts:"))
    wait_for(lambda: "PAGE cposts" in slow.text())
    assert not slow.go.is_set()


def test_no_upload_takes_a_thread_that_answers_buttons(bench, monkeypatch):
    got = []
    monkeypatch.setattr(bench.bot, "_queue_navigation",
                        lambda work: got.append(getattr(work, "uploads", False)) or True)
    for code in sorted(telegram_ui.UPLOADS):
        poll(bench.bot, a_tap(bench, f"{code}:1:x"))
        assert got.pop(), code
    poll(bench.bot, a_tap(bench, "cposts:"))
    assert got and not any(got)


def test_the_drain_waits_for_an_upload(slow):
    poll(slow.bot, a_tap(slow, "postnow:1:tok"))
    wait_for(lambda: "postnow" in slow.asked)
    threading.Timer(0.3, slow.go.set).start()
    slow.bot.drain()
    assert "postnow is over." in slow.text()


def test_an_upload_takes_the_question_away_at_once(slow):
    for data in ("postnow:1:tok", "promote:1:tok", "retryreel:1:tok", "retrypost:1:tok", "carredraw:1:tok",
                 "fbcaptions:1", "fbcover:1", "ytthumb:1"):
        slow.go.clear()
        slow.bot.show_dashboard("Post it now?", [[{"text": "Yes", "callback_data": data}], [telegram_ui.HOME]])
        poll(slow.bot, a_tap(slow, data))
        wait_for(lambda: "This can take up to 15 minutes" in slow.text())
        assert data not in codes(slow.chat.rows(slow.home())) and "cdash:" in codes(slow.chat.rows(slow.home()))
        slow.go.set()
        wait_for(lambda: "is over." in slow.text())
        wait_for(lambda: not slow.bot._taps_in_hand)


def test_an_uploads_answer_never_replaces_the_page_opened_meanwhile(slow):
    run = look93.a_review(slow.db, 3)
    poll(slow.bot, a_tap(slow, f"postnow:{slow.db.run_key(run)}:tok"))
    wait_for(lambda: "This can take up to 15 minutes" in slow.text())
    poll(slow.bot, a_tap(slow, "cposts:"))
    wait_for(lambda: "PAGE cposts" in slow.text())
    slow.go.set()
    slow.bot.drain()
    assert "PAGE cposts" in slow.text()
    item = notes.open_item(slow.db, f"sent-not-done:{run}")   # nothing went out by its receipts: it rings
    assert item["section"] == notes.NEEDS and "postnow is over." in item["body"]


def test_a_booking_made_while_you_looked_elsewhere_does_not_ring_as_a_failure(slow):
    run = look93.a_review(slow.db, 3)
    sending = slow.bot._working_on({}, "promote", f"{slow.db.run_key(run)}:tok", slow.home(), False)
    slow.db.add_scheduled_post(run, "reel", (datetime.now(UTC) + timedelta(days=1)).isoformat(), [])
    poll(slow.bot, a_tap(slow, "cposts:"))
    slow.bot.drain()
    slow.bot._post_answered(sending, "It is booked.", "It is booked.", [])
    assert notes.open_item(slow.db, f"sent-result:{run}") and not notes.has_open(slow.db, f"sent-not-done:{run}")


def test_a_used_yes_is_not_called_a_refusal(db):
    token = control.issue_consent(db, "ns", "r", {"a": 1})
    assert control.take_consent(db, "ns", "r", token, lambda: {"a": 1}) is None
    assert isinstance(control.take_consent(db, "ns", "r", token, lambda: {"a": 1}), control.AlreadyTaken)
    moved = control.issue_consent(db, "ns", "r", {"a": 1})
    for _ in range(2):   # refused: its first tap did nothing, so the second is told no other thing
        said = control.take_consent(db, "ns", "r", moved, lambda: {"a": 2})
        assert said and not isinstance(said, control.AlreadyTaken)


# ------------------------------------------------------------------ 2. a Reel that did not post is no failed production
@pytest.fixture
def works(db, monkeypatch):
    from src import topic_intake
    monkeypatch.setattr(topic_intake, "pictures", lambda tid, a=None: topic_intake.Intake(topic_intake.IN, 9, 9))
    db.set_setting(autopilot.LIVE, "1")
    return db


def a_failed_post(db, error="upload-post: Instagram: media upload failed", booked=True, receipt=False):
    tid = topic_of(db)
    db.create_run("run_0", tid)
    db.update_run("run_0", "failed", error=error, master_video_path="x/master.mp4")
    db.record_topic_status(tid, "failed", run_id="run_0")
    if booked:
        post = db.add_scheduled_post("run_0", "reel", datetime.now(UTC).isoformat(), [])
        db.update_scheduled_post(post, "failed", detail={"error": error})
    if receipt:
        db.record_publication(tid, "run_0", "upload-post", "failed", {"error": error})
    return tid


@pytest.mark.parametrize("error", ["upload-post: Instagram: media upload failed", "HTTPSConnectionPool: refused",
                                   "no publisher is configured"])
@pytest.mark.parametrize("known", ["booking", "receipt", "publish_run"])
def test_a_reel_that_did_not_post_rings_and_its_topic_stays_yours(works, error, known):
    tid = a_failed_post(works, error, booked=known == "booking", receipt=known == "receipt")
    if known == "publish_run":
        works.set_setting(recovery.POST_FAILED + "run_0", "1")
    item = notes.post(works, notes.NEEDS, "fail:run_0", "Publish failed", "x", run="run_0")
    assert item["push"] and notes.open_item(works, "fail:run_0")["section"] == notes.NEEDS
    later = datetime.now(UTC) + timedelta(days=8)
    recovery.sweep(works)
    assert recovery.due_again(works, later) == [] and works.get_topic_by_id(tid)["status"] == "failed"
    assert autopilot.words(works, tid) == ""


def test_a_note_of_the_version_before_does_not_put_it_back(works):
    tid = a_failed_post(works)
    due = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    row = {"run": "run_0", "at": works.get_run("run_0")["updated_at"], "cause": recovery.SCRIPT, "n": 1, "total": 1,
           "state": recovery.AGAIN, "due": due, "tried": []}
    works.set_setting(recovery.PREFIX + tid, json.dumps(row))
    assert recovery.due_again(works) == [] and works.get_topic_by_id(tid)["status"] == "failed"
    recovery.sweep(works)
    assert recovery.record(works, tid) == {}


def test_a_failed_production_is_still_tried_again_by_itself(works):
    tid = a_failed_post(works, "The script did not pass.", booked=False)
    assert not notes.post(works, notes.NEEDS, "fail:run_0", "Production failed", "x", run="run_0")["push"]
    assert recovery.due_again(works, datetime.now(UTC) + timedelta(days=2)) == [tid]


def test_failed_posts_do_not_stop_the_extra_runs(works):
    for n in range(5):
        works.create_run(f"p{n}", topic_of(works, n))
        works.update_run(f"p{n}", "failed", error="upload-post: refused")
        works.set_setting(recovery.POST_FAILED + f"p{n}", "1")
    assert autopilot.stopped(works) is None


def test_after_it_did_not_post_the_topic_waits_for_your_choice(works):
    tid = topic_of(works)
    works.create_run("run_0", tid)
    works.update_run("run_0", "publish_unknown", error="Timeout", master_video_path="x/master.mp4")
    works.record_topic_status(tid, "publish_unknown", run_id="run_0")
    works.settle_upload_answer("run_0", False)
    recovery.sweep(works)
    assert recovery.record(works, tid) == {}
    assert not recovery._put_back(works, tid, "run_0")   # ... whatever an older record says
    assert recovery.due_again(works, datetime.now(UTC) + timedelta(days=2)) == []
    assert works.get_topic_by_id(tid)["status"] == "failed"


# ------------------------------------------------------------------ 3. approved, then refused
def a_coordinator(db, error, monkeypatch):
    tid = topic_of(db)
    db.create_run("run_0", tid)
    db.update_run("run_0", "pending_approval", master_video_path="x/master.mp4", script_payload={"title": "T"})
    db.record_approval("run_0", tid)
    db.update_approval_decision("run_0", "approved", decided_by="x")
    c = object.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts = db, True
    c.telegram_bot = SimpleNamespace(wait_for_decision=lambda *a, **k: "approved", stamp_review_outcome=lambda *a: True)
    c.topic_engine = SimpleNamespace(
        record_status=lambda t, s, run_id=None: db.record_topic_status(t, s, run_id=run_id),
        get_topic_by_id=db.get_topic_by_id)

    def refuse(*a, **k):
        raise error
    c._after_approval = refuse
    monkeypatch.setattr(main, "undone_before_acting", lambda *a, **k: False)
    monkeypatch.setattr(main, "_finalize_after_review", lambda *a, **k: None)
    return c, tid


def told(db, c):
    """What a launcher's wait says of what the approval ended in."""
    said = []
    with pytest.raises(Exception) as e:   # noqa: PT011 - each case raises its own
        c.request_approval("run_0", resend=False)
    main.say_review_not_done(db, lambda text, **k: said.append((text, k)), "run_0", False, e.value)
    [(text, k)] = said
    return text, k, [b["callback_data"].partition(":")[0] for b in k["actions"]]


@pytest.mark.parametrize("why", ["Release blocked: The caption is too long", "Its cover photo was shown by Petra.",
                                 "Not posted: its video changed after you approved the review.",
                                 "The second check says no."])
def test_a_refused_approval_is_settled_once_and_has_a_way_on(db, monkeypatch, why):
    c, tid = a_coordinator(db, ReleaseBlocked(why), monkeypatch)
    text, k, buttons = told(db, c)
    assert "Approved, but not posted" in text and k["key"] == "gate:run_0" and "nothing goes out" in text
    assert "resend" not in buttons and {"requeue", "rerender"} & set(buttons)
    assert db.get_run("run_0")["status"] == "failed" and db.get_topic_by_id(tid)["status"] == "failed"
    assert main.resume_reviews(c, lambda r, resend: None, set(), decided_only=True) == []


def test_one_whose_topic_was_made_again_leaves_the_topic_to_the_later_run(db, monkeypatch):
    c, tid = a_coordinator(db, ReleaseBlocked(f"Its topic {main.TOPIC_MADE_AGAIN} (Run 2), so this one is not posted."),
                           monkeypatch)
    db.record_topic_status(tid, "in_production")
    _, _, buttons = told(db, c)
    assert buttons == ["chist"] and db.get_topic_by_id(tid)["status"] == "in_production"


@pytest.mark.parametrize("error", [OSError("network"), ReleaseBlocked(f"Not posted: {main.CARD_RECORD_GONE}."),
                                   ReleaseBlocked("Not posted: a file of the review you approved can no longer be read "
                                                  "([Errno 13] Permission denied).")])
def test_a_passing_failure_is_tried_again_and_offers_no_dead_button(db, monkeypatch, error):
    c, _ = a_coordinator(db, error, monkeypatch)
    text, _, buttons = told(db, c)
    assert "tries it again every 2 minutes" in text and buttons == ["chist"]
    assert main.resume_reviews(c, lambda r, resend: None, set(), decided_only=True) == ["run_0"]


def test_an_open_review_that_could_not_be_sent_again_keeps_its_button(db):
    db.create_run("run_0", topic_of(db))
    db.update_run("run_0", "pending_approval")
    db.record_approval("run_0", topic_of(db))
    said = []
    main.say_review_not_done(db, lambda text, **k: said.append(k), "run_0", True, OSError("network"))
    assert said[0]["actions"][0]["callback_data"].startswith("resend:")


# ------------------------------------------------------------------ 4. a possible flash
def flash_report(**more):
    return {"dry_run": False, "checks": [
        {"name": "picture_flash", "status": "needs_review", "hold": True, "held": [{"start": 12.0, "end": 13.5}],
         "detail": "Possible flash; needs your look (0:12.0-0:13.5)", **more},
        {"name": "picture_measurement", "status": "pass", "measurement": {"master_sha256": "a" * 64}}]}


def flash_panel(db, tmp_path, monkeypatch, report):
    from src import review_panel, review_card
    from src.release import blocking_checks
    (tmp_path / "master.mp4").write_bytes(b"x")
    db.create_run("run_0", topic_of(db))
    db.update_run("run_0", "pending_approval", master_video_path=str(tmp_path / "master.mp4"))
    evidence = review_panel.ReviewEvidence(report=report, blockers=blocking_checks(report, dry_run=False), posted={})
    monkeypatch.setattr(review_panel.ReviewEvidence, "load", classmethod(lambda cls, *a, **k: evidence))
    panel = review_panel.ReviewPanel(SimpleNamespace(db=db))
    monkeypatch.setattr(panel, "say", lambda words: None)
    return panel, review_card.blocked(evidence, "1")


def test_your_look_at_a_possible_flash_is_given_in_the_chat(db, tmp_path, monkeypatch):
    from src.release import FLASH_REVIEW
    panel, blocked = flash_panel(db, tmp_path, monkeypatch, flash_report())
    assert blocked.fix["callback_data"].startswith("v2.noflash:") and not telegram_ui.long_labels([[blocked.fix]])
    assert "computer" not in " ".join(blocked.more)
    asked = []
    said = panel._no_flash("run_0", "telegram:7", lambda command, args: asked.append(command) or "📨 Sending")
    record = json.loads((tmp_path / FLASH_REVIEW).read_text(encoding="utf-8"))
    assert record["by"] == "telegram:7" and record["master_sha256"] == "a" * 64
    assert said.startswith("Recorded") and asked == ["resend"]   # its checks run again, and the card has its Approve


def test_a_flash_that_fails_is_never_cleared(db, tmp_path, monkeypatch):
    from src.release import FLASH_REVIEW
    panel, blocked = flash_panel(db, tmp_path, monkeypatch, flash_report(status="fail", intervals=[[1, 2]]))
    assert "v2.noflash" not in blocked.fix["callback_data"]
    panel._no_flash("run_0", "telegram:7", lambda *a: pytest.fail("nothing may run"))
    assert not (tmp_path / FLASH_REVIEW).exists()


def test_a_flash_button_from_before_a_fact_change_cannot_clear_the_review(db, tmp_path, monkeypatch):
    from src import review_panel
    from src.release import FLASH_REVIEW
    panel, blocked = flash_panel(db, tmp_path, monkeypatch, flash_report())
    assert blocked.fix["callback_data"].startswith("v2.noflash:")
    review_panel.ReviewEvidence.load(db, "run_0").outdated = True
    said = panel._no_flash("run_0", "telegram:7", lambda *a: pytest.fail("nothing may run"))
    assert said == review_panel.CHANGED_REVIEW and not (tmp_path / FLASH_REVIEW).exists()


# ------------------------------------------------------------------ 5. a carousel nobody knows of
def a_carousel(db, detail=None, rows=()):
    tid = topic_of(db)
    db.create_run("run_0", tid)
    db.update_run("run_0", "published", script_payload={"title": "T"}, master_video_path="x/master.mp4")
    pid = db.add_scheduled_post("run_0", "carousel", datetime.now(UTC).isoformat(), [])
    db.update_scheduled_post(pid, "unknown", detail=detail or {"error": "timed out"})
    for status, payload in rows:
        db.record_publication(tid, "run_0", "upload-post:carousel", status, payload)
    return pid


def booking(db, pid):
    return next(p for p in db.list_scheduled_posts(("unknown", "failed", "published")) if p["id"] == pid)


def asked(db, pid):
    return [b["callback_data"] for b in posting_view.unknown_answer(booking(db, pid), db)[1]]


def settle(db, data):
    command, _, args = data.partition(":")
    return control.make_command_handler(db, lambda: None, lambda *a: "")(command, args)


def test_a_carousel_of_unknown_outcome_keeps_its_question(db):
    pid = a_carousel(db, rows=[("unknown", {"platforms": ["instagram"]}), ("published", {"platforms": ["facebook"]})])
    assert asked(db, pid) == [f"ttok:{pid}:instagram", f"ttno:{pid}:instagram"]   # only the one in doubt
    [item] = notice_conditions.unanswered_bookings(db)
    assert "Instagram" in item["body"] and "Facebook" not in item["body"]
    assert any(str(b.get("callback_data", "")).startswith("ttok:") for row in posting_view.posting_episode(
        db, "run_0")[1] for b in row)
    text, _ = settle(db, f"ttok:{pid}:instagram")
    assert "on Facebook and Instagram" in text and booking(db, pid)["status"] == "published"
    assert notice_conditions.unanswered_bookings(db) == []
    assert "settled before" in settle(db, f"ttno:{pid}:instagram")[0] and booking(db, pid)["status"] == "published"


def test_it_did_not_post_never_takes_back_a_platform_that_has_it(db):
    pid = a_carousel(db, rows=[("unknown", {"platforms": ["instagram"]}), ("published", {"platforms": ["facebook"]})])
    text, rows = settle(db, f"ttno:{pid}:instagram")
    post = booking(db, pid)
    assert list(posting_view.photo_failed_platforms(post["detail"])) == ["instagram"] and post["status"] == "unknown"
    assert "on Facebook, not on Instagram" in text
    assert any(b.get("callback_data") == f"retrypostask:{pid}" for row in rows for b in row)
    assert notice_conditions.unanswered_bookings(db) == []
    assert {p["status"] for p in db.list_publications("run_0")} == {"published", "failed"}


def test_each_platform_in_doubt_is_asked_by_itself(db):
    pid = a_carousel(db)   # interrupted: no receipt names a platform
    first, _ = asked(db, pid)
    assert first == f"ttok:{pid}:facebook"
    assert "Now Instagram" in settle(db, f"ttno:{pid}:facebook")[0]
    assert booking(db, pid)["status"] == "unknown" and asked(db, pid)[0] == f"ttok:{pid}:instagram"
    assert "did not post" in settle(db, f"ttno:{pid}:instagram")[0] and booking(db, pid)["status"] == "failed"
    assert posting_view.carousel_elsewhere(db, {"id": 0, "run_id": "run_0"}) == ""   # nothing takes it for live


def test_a_retry_that_never_answered_is_asked_about_before_another(db):
    pid = a_carousel(db, {"failed": {"instagram": "x"}, "retries": 1, "last_retry": {"status": "unknown"}},
                     [("unknown", {"platforms": ["facebook", "instagram"], "ok": {"facebook": "https://f"},
                                   "failed": {"instagram": "x"}}), ("unknown", {"platforms": ["instagram"]})])
    assert asked(db, pid)[0] == f"ttok:{pid}:instagram"
    c = object.__new__(main.PipelineCoordinator)
    c.db, c.publisher = db, None   # nothing may be sent
    assert "Not retried: it is not known whether Instagram has it" in c.retry_post(pid)
    settle(db, f"ttno:{pid}:instagram")
    assert booking(db, pid)["detail"]["last_retry"]["status"] == "failed"
    assert posting_view._ask_consequence(db, "retrypost", str(pid))[2] is None   # and Retry is offered again


@pytest.mark.parametrize("answer,left", [
    ({"status": "unknown", "error": "timed out"}, None),
    ({"status": "unknown", "error": "Partial", "ok": {"instagram": "https://i"}, "failed": {"facebook": "x"}},
     ["facebook"])])
def test_a_retry_of_one_that_failed_outright_is_never_stuck(db, tmp_path, monkeypatch, answer, left):
    pid = a_carousel(db)
    for platform in ("facebook", "instagram"):
        settle(db, f"ttno:{pid}:{platform}")
    slide = tmp_path / "s.jpg"
    slide.write_bytes(b"x")
    db.update_scheduled_post(pid, "failed", files=[str(slide)])
    c = object.__new__(main.PipelineCoordinator)
    c.db, c.publisher = db, SimpleNamespace(publish_photos=lambda *a, **k: answer)
    monkeypatch.setattr(c, "_carousel_request", lambda *a: ("c", ""), raising=False)
    monkeypatch.setattr(c, "_binding_problem", lambda *a: None, raising=False)
    monkeypatch.setattr(posting_view, "carousel_feed_refusal", lambda *a: None)
    c.retry_post(pid)
    assert booking(db, pid)["status"] == "unknown"
    if left is None:   # nobody knows: the question
        assert asked(db, pid)[0] == f"ttok:{pid}:facebook"
    else:              # each is known: Retry, for the one that has it not
        assert asked(db, pid) == [] and list(posting_view.photo_failed_platforms(booking(db, pid)["detail"])) == left
        assert posting_view._ask_consequence(db, "retrypost", str(pid))[2] is None


def test_an_older_record_that_names_what_failed_is_no_question(db):
    pid = a_carousel(db, {"error": "Partial publish: ok=['facebook'] failed=['instagram']"})
    assert asked(db, pid) == [] and posting_view.answer_first(db, booking(db, pid)) == ""


def test_a_carousel_out_in_part_with_all_known_asks_nothing(db):
    pid = a_carousel(db, {"failed": {"instagram": "x"}, "ok": {"facebook": "https://f"}}, [
        ("unknown", {"platforms": ["facebook", "instagram"], "ok": {"facebook": "https://f"},
                     "failed": {"instagram": "x"}})])
    assert asked(db, pid) == [] and notice_conditions.unanswered_bookings(db) == []


def test_a_booking_a_later_one_took_the_place_of_is_over(db):
    """Production, 27 December: the carousel went out with its second booking, and the first still needed you."""
    from src import posting_page
    pid = a_carousel(db)
    db.update_scheduled_post(pid, "failed", detail={"held": True, "error": "held at its slot"})
    assert "Carousel" in posting_page.panel(db)[0].partition("Needs you")[2]
    later = db.add_scheduled_post("run_0", "carousel", datetime.now(UTC).isoformat(), [])
    db.update_scheduled_post(later, "published", detail={})
    assert "Needs you" not in posting_page.panel(db)[0]
    text, rows = posting_view.posting_episode(db, "run_0")
    assert "a later one took its place" in text and "held at its slot" not in text
    assert not any(b["callback_data"].endswith(f":{pid}") for row in rows for b in row)


# ------------------------------------------------------------------ 5b. a batch and the pause
def test_a_batch_is_not_started_in_a_pause_and_says_what_works(db):
    begun = []
    handle = control.make_command_handler(db, lambda: None, lambda *a: "", produce_batch=lambda n: (
        begun.append(n) or "Started."))
    db.set_setting(control.PAUSED_KEY, "true")
    text, rows = handle("produce", "2")
    assert not begun and "nothing was started" in text and "/render" in text and codes(rows)[0] == "cresume:"
    db.set_setting(control.PAUSED_KEY, "false")
    handle("produce", "2")
    assert begun == [2]


def test_a_batch_held_by_a_later_pause_is_said_with_resume(db, monkeypatch):
    look93.sets(monkeypatch, db, ready=(0, 1))
    db.set_setting("produce_remaining", "1")
    db.set_setting(main.BATCH_STARTED_KEY, datetime.now(UTC).isoformat())
    control.queue_manual_run(db, {"content_format": "reel", "batch": True})
    home, queue = (lambda: control.dashboard_text_and_buttons(db)), (
        lambda: control.make_command_handler(db, lambda: None, lambda *a: "")("qrefresh", ""))
    assert all("production is paused" not in page()[0] for page in (home, queue))
    db.set_setting(control.PAUSED_KEY, "true")
    for text, rows in (home(), queue()):
        assert "2 more videos wait: production is paused" in text and "cresume:" in codes(rows)


def test_paused_home_does_not_deny_the_video_being_made(db, monkeypatch):
    db.set_setting(control.PAUSED_KEY, "true")
    assert "Nothing new is made or posted" in control.dashboard_text_and_buttons(db)[0]
    db.create_run("run_0", topic_of(db))
    monkeypatch.setattr(db, "get_active_progress", lambda: {
        "run_id": "run_0", "step": 1, "total_steps": 5, "worker_state": "running"})
    text = control.dashboard_text_and_buttons(db)[0]
    assert "The video being made can finish. Nothing is posted" in text
    assert "Nothing new is made" not in text and "Making paused" not in text


# ------------------------------------------------------------------ 6. a forgotten picture upload
@pytest.fixture
def upload(bench, tmp_path, monkeypatch):
    from src.telegram_images import topic_ref
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    wizard = bench.bot.image_wizard()
    user = int(next(iter(bench.bot.approver_ids)))
    chat = int(bench.bot.chat_id)
    wizard.begin(chat, user, topic_ref(topic_of(bench.db)), bench.home())
    bench.asked = []
    bench.bot.command_handler = lambda c, a: bench.asked.append((c, a)) or (f"HANDLED {c}", [[telegram_ui.HOME]])

    def at(stage, age=0.0):
        state = {**wizard.load(chat, user), "stage": stage}
        wizard.save(chat, user, state)
        bench.db.set_setting(wizard.key(chat, user), json.dumps({**state, "at": time.time() - age}))

    def send(**message):
        n = next(numbers)
        poll(bench.bot, {"update_id": n, "message": {
            "message_id": n, "from": {"id": user}, "chat": {"id": chat}, "date": int(time.time()), **message}})
        bench.bot.drain()
    bench.at, bench.send, bench.state = at, send, lambda: wizard.load(chat, user)
    return bench


def test_a_page_that_asked_later_gets_the_words(upload):
    from src.own_time import WAIT
    upload.at("author")
    upload.bot._awaiting = (WAIT, time.time() + 600, "b1")
    upload.send(text="Fri 18:00")
    assert upload.asked == [("v2.timeat", "b1:Fri 18:00")] and upload.state()["stage"] == "author"


def test_a_picture_with_a_command_is_that_command(upload, monkeypatch):
    upload.at("file")
    monkeypatch.setattr(upload.bot, "download_image", lambda item: b"x")
    real = upload.bot._api
    monkeypatch.setattr(upload.bot, "_api", lambda method, *a, **k: (
        {"file_path": "a.jpg"} if method == "getFile" else real(method, *a, **k)))
    monkeypatch.setattr(config, "ISSUES_DIR", config.ASSETS_DIR.parent / "issues")
    upload.send(photo=[{"file_id": "f"}], caption="/issue the map is wrong")
    assert upload.state()["stage"] == "file" and [c for c, _ in upload.asked] == ["issue"]


def test_an_upload_left_alone_takes_nothing_until_it_is_opened_again(upload):
    upload.at("author", age=image_upload.OPEN_SECONDS + 1)
    upload.send(text="Someone")
    assert upload.state()["stage"] == "author" and "author" not in upload.state()["rights"]
    upload.bot.image_wizard().begin(int(upload.bot.chat_id), int(next(iter(upload.bot.approver_ids))),
                                    telegram_images.topic_ref(topic_of(upload.db)), upload.home())
    assert image_upload.waits(upload.state()) and upload.state()["stage"] == "author"   # where it was left


def test_an_open_upload_still_takes_its_answer(upload):
    upload.at("source")
    upload.send(text="https://example.org/photo")
    assert upload.state()["stage"] == "licence"


# ------------------------------------------------------------------ 7. three dead ends
def test_a_picture_card_takes_the_pages_place(bench, tmp_path):
    from PIL import Image
    Image.new("RGB", (100, 120)).save(tmp_path / "card.jpg")

    def handler(command, args):
        if command == "fbp":
            bench.bot.send_photo(tmp_path / "card.jpg", "A card", [[{"text": "Skip", "callback_data": "fbpskip:1"}]])
            return ""
        return "PAGE", [[telegram_ui.HOME]]
    bench.handler = bench.bot.command_handler = handler
    bench.tap("v2.week:", bench.home())
    before = {m for m in bench.chat.messages}
    for data in ("fbp:1", "fbp:2"):
        bench.tap(data, bench.home())
    new = {m for m in bench.chat.messages} - before - set(getattr(bench.chat, "deleted", ()))
    assert new <= {bench.home()}   # no loose picture under the page
    assert "fbpskip:1" in codes(bench.chat.rows(bench.home()))
    assert "cachart" in telegram_bot.PANEL_ACTIONS


def test_words_for_a_facebook_post_sent_without_reply_keep_its_page(upload, monkeypatch):
    from src import fb_text_post
    page = ("✏️ Edit text [text post 7@1]", [[telegram_ui.HOME]])
    upload.bot.command_handler = lambda c, a: page if c == "fbtedit" else ("OTHER", [[telegram_ui.HOME]])
    upload.at("author", age=image_upload.OPEN_SECONDS + 1)
    poll(upload.bot, a_tap(upload, "fbtedit:7"))
    upload.bot.drain()
    upload.db.set_setting(fb_text_post.EDIT_OPEN_KEY, json.dumps({"post": 7, "rev": 1, "at": time.time()}))
    upload.send(text="A better text.")
    assert "must be a reply" in upload.text() and "[text post 7@1]" in upload.text()
    poll(upload.bot, a_tap(upload, "cposts:"))   # on another page they are as before
    upload.bot.drain()
    upload.send(text="A better text.")
    assert "must be a reply" not in upload.text()


@pytest.mark.parametrize("head,said", [
    (b"\0\0\0\x18ftypheic\0\0\0\0mif1heic", "HEIC"), (b"\0\0\0\x18ftypmif1\0\0\0\0mif1heic", "HEIC"),
    (b"not a picture", "could not be read"), (b"\0\0\0\x18ftypavif\0\0\0\0mif1avif", "could not be read")])
def test_a_file_that_cannot_be_read_says_what_to_do(head, said):
    with pytest.raises(ValueError, match=said) as e:
        telegram_images.opened_image(head + b"\0" * 64)
    assert "Error" not in str(e.value)
