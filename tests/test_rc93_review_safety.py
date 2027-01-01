"""What the independent review of rc93 found (25 December), each as the class it belongs to: the card, its video and its
Approve always name one run; a topic never goes out twice; the times are those of now; what matters for the decision
stands beside Approve; a new version that cannot be made never costs the review."""

import html
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image

import main
from src import config, publishable
from tests.test_rc93_review_close import _again, _closed
from tests.test_ui01e_review_panel import (
    a_review,
    answers,
    approve_of,
    caption,
    card,
    deliver,
    labels,
    make_bot,
    settled,
    tap,
)
from tests.test_ui01e_review_panel import clean_chat as clean_chat  # the fixture

REFUSALS = [(429, "Too Many Requests: retry after 40"), (400, "Bad Request: nope")]


def two(db, tmp_path, monkeypatch):
    """Two reviews with words of their own, "aa" open."""
    bot, fake = make_bot(db, monkeypatch)
    for n in ("aa", "bb"):
        root, payload = a_review(db, tmp_path, monkeypatch, n)
        payload.update(title="TITLE " + n, narration_script="NARRATION " + n)
        db.update_run(n, "pending_approval", script_payload=payload)
        deliver(bot, db, root, payload, n, open_=False)
        bot.review.prepare(n)
    tap(bot, f"rvshow:{db.run_key('aa')}", 1)
    return bot, fake


def live(bot, fake):
    """{message: the run its live Approve would decide}, for every Approve in the chat that can decide."""
    view = bot.review.view()
    out = {}
    for mid in list(fake.messages):
        for row in fake.rows(mid):
            for b in row:
                data = b.get("callback_data", "")
                if data.startswith("v2.ok:") and view.get("approve") and not view.get("drawing"):
                    out[mid] = bot.db.resolve_run(data.split(":")[1])
    return out


def names_one_run(bot, fake, run):
    view = bot.review.view()
    clip = fake.files[fake.messages[view["video"]]["video"]]
    other = "aa" if run == "bb" else "bb"
    return (f"NARRATION {run}" in card(bot) and f"NARRATION {other}" not in card(bot) and clip.endswith(run.encode())
            and set(live(bot, fake).values()) <= {run} and view["run"] == run)


# ------------------------------------------------------------------------------ 1: one run on the card and below it
@pytest.mark.parametrize("says", REFUSALS)
def test_next_while_telegram_refuses_the_video_never_leaves_two_runs_together(db, tmp_path, monkeypatch, says):
    bot, fake = two(db, tmp_path, monkeypatch)
    old = bot.review.board()
    stale = approve_of(fake, old)
    fake.says["editMessageMedia"] = says
    tap(bot, f"rvshow:{db.run_key('bb')}", old)
    assert names_one_run(bot, fake, "bb") and list(live(bot, fake).values()) == ["bb"]
    settled(bot)
    assert tap(bot, stale, old) is None and tap(bot, stale, bot.review.board()) is None
    assert {db.get_approval(n)["decision"] for n in ("aa", "bb")} == {"pending"}


@pytest.mark.parametrize("says", REFUSALS)
def test_while_they_cannot_be_brought_together_nothing_can_be_approved(db, tmp_path, monkeypatch, says):
    bot, fake = two(db, tmp_path, monkeypatch)
    old = bot.review.board()
    stale = approve_of(fake, old)
    for method in ("editMessageMedia", "sendRichMessage", "editMessageReplyMarkup"):
        fake.says[method] = says
    tap(bot, f"rvshow:{db.run_key('bb')}", old)
    assert "NARRATION bb" in card(bot) and live(bot, fake) == {}
    for later in (1, 16):
        bot.review.clock = lambda later=later: time.time() + later
        assert tap(bot, stale, old) is None
        bot.review.tick()
    assert {db.get_approval(n)["decision"] for n in ("aa", "bb")} == {"pending"} and live(bot, fake) == {}
    tried = len([m for m, _ in fake.calls if m == "sendRichMessage"])
    for second in range(17, 31):                                        # not each second while Telegram refuses
        bot.review.clock = lambda second=second: time.time() + second
        bot.review.tick()
    assert len([m for m, _ in fake.calls if m == "sendRichMessage"]) - tried <= 2
    fake.says.clear()                                                   # Telegram takes it again
    bot.review.clock = lambda: time.time() + 60
    bot.review.tick()
    assert names_one_run(bot, fake, "bb") and list(live(bot, fake).values()) == ["bb"]


@pytest.mark.parametrize("says", REFUSALS)
def test_the_same_run_with_other_words_or_a_new_block_is_never_half_drawn(db, tmp_path, monkeypatch, says):
    bot, fake = two(db, tmp_path, monkeypatch)
    old = bot.review.board()
    fake.says["editMessageCaption"] = says
    from src import release
    root = tmp_path / "aa"
    report = {**json.loads((root / "release_report.json").read_text(encoding="utf-8")), "status": "fail"}
    report["checks"][0]["status"] = "fail"
    release._ui01e_reports[str(root)] = report
    (root / "release_report.json").write_text(json.dumps(report), encoding="utf-8")
    bot.review.redraw("aa")                                             # its checks block it now
    assert "Cannot be approved yet" in card(bot) and live(bot, fake) == {}
    assert old in fake.deleted and "Cannot be approved yet" in caption(fake, bot.review.board())


# ------------------------------------------------------------------------------ 9: a video whose answer was lost
def test_a_video_that_arrived_without_an_answer_does_not_stay_below_the_card(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "nv")
    deliver(bot, db, root, payload, "nv", open_=False)
    bot.review.prepare("nv")
    fake.says["sendVideo"] = "lost"
    bot.review.open("nv")
    fake.says.clear()
    assert [m for m, d in fake.messages.items() if d["kind"] == "sendVideo"]
    bot.review.tick()
    assert not [m for m, d in fake.messages.items() if d["kind"] == "sendVideo"]
    assert bot.review.message() in fake.messages


# ------------------------------------------------------------------------------ 2: a topic never goes out twice
def made_again(db, of, run_id, status, posted=None):
    db.create_run(run_id, db.get_run(of)["topic_id"])
    db.update_run(run_id, status)
    if posted:
        with db._conn() as conn:
            conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, created_at) VALUES (?, ?, "
                         "'instagram', 'published', ?)", (db.get_run(of)["topic_id"], run_id, posted.isoformat()))


@pytest.mark.parametrize("status", ["published", "scheduled", "pending_approval", "producing", "simulated"])
def test_a_closed_review_whose_topic_was_made_again_does_not_open(db, tmp_path, monkeypatch, status):
    bot, fake, root, payload = _closed(db, tmp_path, monkeypatch)
    made_again(db, "rv", "rv2", status)
    asked = []
    tap(bot, f"v2.again:{db.run_key('rv')}", 1, handler=_again(bot, db, root, payload, asked))
    assert "made again since" in answers(fake)[-1] and "Nothing was opened" in answers(fake)[-1]
    assert not asked and not bot.review.message() and db.older_reviews() == []
    coordinator = SimpleNamespace(db=db, telegram_bot=bot)
    with pytest.raises(main.ReviewSettled, match="made again since"):
        main.PipelineCoordinator._request_approval(coordinator, "rv", False, True)


def test_a_closed_review_opens_for_a_week_and_no_longer(db, tmp_path, monkeypatch):
    bot, fake, root, payload = _closed(db, tmp_path, monkeypatch)
    asked = []
    with db._conn() as conn:
        conn.execute("UPDATE settings SET value=? WHERE key='review-stale:rv'",
                     ((datetime.now(UTC) - timedelta(days=8)).isoformat(),))
    tap(bot, f"v2.again:{db.run_key('rv')}", 1, handler=_again(bot, db, root, payload, asked))
    assert "more than 7 days ago" in answers(fake)[-1] and not asked and not bot.review.message()


@pytest.mark.parametrize(("status", "stops"), [("published", True), ("scheduled", True), ("pending_approval", True),
                                               ("failed", False), ("rejected", False), ("waiting_research", False)])
def test_an_open_review_offers_no_approve_once_its_topic_was_made_again(db, tmp_path, monkeypatch, status, stops):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    board = deliver(bot, db, root, payload, "rv")
    drawn = approve_of(fake, board)
    made_again(db, "rv", "rv2", status)
    settled(bot)
    tap(bot, drawn, board)                                              # the Approve that was on the screen before
    assert (db.get_approval("rv")["decision"] == "pending") is stops
    if stops:
        bot.review.redraw("rv")
        assert approve_of(fake, bot.review.board()) is None and "made again since" in caption(fake, bot.review.board())


def test_a_remake_of_an_episode_that_went_out_before_can_be_approved(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("first", topic)
    db.update_run("first", "published")
    with db._conn() as conn:                                            # its Reel went out, then its carousel later
        for day in (-3, 1):
            conn.execute("INSERT INTO publications (topic_id, run_id, channel, status, created_at) VALUES (?, 'first', "
                         "'instagram', 'published', ?)", (topic, (datetime.now(UTC) + timedelta(days=day)).isoformat()))
    root, payload = a_review(db, tmp_path, monkeypatch, "rv", topic=topic)
    assert approve_of(fake, deliver(bot, db, root, payload, "rv"))


@pytest.mark.parametrize(("status", "booked", "stops"), [
    ("published", True, True), ("scheduled", True, True), ("pending_approval", True, False),
    ("pending_approval", False, True), ("failed", False, False)])
def test_the_booking_and_the_slot_look_again(db, monkeypatch, status, booked, stops):
    """`booked`: the check at its slot, where a newer version that still waits for you does not stop it."""
    from src.release import ReleaseBlocked
    topic = db.list_all_topics()[0]["id"]
    db.create_run("rv", topic)
    made_again(db, "rv", "rv2", status)
    coordinator = SimpleNamespace(db=db, _require_binding=lambda r: None, _recheck_facts=lambda *a, **k: None,
                                  _ledger_gate=lambda r: None, _need_second_check=lambda *a: None)
    monkeypatch.setattr("src.release.require_release", lambda run, dry_run=False: {})
    token = main._POSTING_BOOKING.set(1 if booked else None)
    try:
        if stops:
            with pytest.raises(ReleaseBlocked, match="made again since"):
                main.PipelineCoordinator._require_release(coordinator, db.get_run("rv"))
        else:
            main.PipelineCoordinator._require_release(coordinator, db.get_run("rv"))
    finally:
        main._POSTING_BOOKING.reset(token)


def test_a_carousel_still_follows_its_own_reel_when_a_newer_version_is_booked(db, monkeypatch):
    db.create_run("rv", db.list_all_topics()[0]["id"])
    db.update_run("rv", "published")
    made_again(db, "rv", "rv2", "scheduled")
    coordinator = SimpleNamespace(db=db, _require_binding=lambda r: None, _recheck_facts=lambda *a, **k: None,
                                  _ledger_gate=lambda r: None, _need_second_check=lambda *a: None)
    monkeypatch.setattr("src.release.require_release", lambda run, dry_run=False: {"ok": True})
    assert main.PipelineCoordinator._require_release(coordinator, db.get_run("rv")) == {"ok": True}


# ------------------------------------------------------------------------------ 3: the times are those of now
@pytest.fixture
def slots(monkeypatch):
    monkeypatch.setattr(config, "POST_SCHEDULING", True)
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "19:00"])
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")


def slotted(db, tmp_path, monkeypatch, *names):
    bot, fake = make_bot(db, monkeypatch)
    bot.approve_posting = lambda run_id: "slot"
    for n in names:
        root, payload = a_review(db, tmp_path, monkeypatch, n)
        deliver(bot, db, root, payload, n, open_=False)
    return bot, fake


def slot_of(db, run_id):
    return datetime.fromisoformat(publishable.shown_record(db, run_id)["slot"])


def test_a_slot_that_passed_is_no_longer_named(db, tmp_path, monkeypatch, slots):
    from src.review_card import moment
    bot, fake = slotted(db, tmp_path, monkeypatch, "rv")
    first = slot_of(db, "rv")
    later = first + timedelta(minutes=1)
    real = publishable.schedule
    monkeypatch.setattr(publishable, "schedule", lambda db_, now=None, *a, **k: real(db_, later, *a, **k))
    bot.review.open("rv")
    said = caption(fake, bot.review.board())
    assert moment(first) not in said and f"Goes out {moment(slot_of(db, 'rv'))}" in said and slot_of(db, "rv") > later


def test_two_reviews_never_go_out_in_one_slot_and_the_answer_names_the_real_one(db, tmp_path, monkeypatch, slots):
    from src.review_card import moment
    bot, fake = slotted(db, tmp_path, monkeypatch, "aa", "bb")
    assert slot_of(db, "aa") == slot_of(db, "bb")                      # until one is approved either can have it
    bot.review.open("aa")
    settled(bot)
    board = bot.review.board()
    first = slot_of(db, "aa")
    assert tap(bot, approve_of(fake, board), board) == "approved"
    assert f"Goes out {moment(first)}." in answers(fake)[-1] and slot_of(db, "aa") == first
    second = slot_of(db, "bb")
    assert second > first
    bot.review.open("bb")
    assert f"Goes out {moment(second)}" in caption(fake, bot.review.board())
    # the booking keeps to it, whichever is booked first
    coordinator = SimpleNamespace(db=db)
    taken = main.PipelineCoordinator._booked_reel_days(coordinator, topic_id=db.get_run("bb")["topic_id"], run_id="bb")
    now = datetime.now(UTC)
    assert main.PipelineCoordinator._reel_slot(coordinator, "bb", now, taken) == second
    taken = main.PipelineCoordinator._booked_reel_days(coordinator, topic_id=db.get_run("aa")["topic_id"], run_id="aa")
    assert main.PipelineCoordinator._reel_slot(coordinator, "aa", now, taken) == first


def test_what_an_approval_moves_stands_under_the_time_and_in_its_answer(db, tmp_path, monkeypatch, slots):
    line = "Gol Gumbaz carousel moves from today 11:00 to Mon 28 Dec 18:00."
    monkeypatch.setattr("src.own_time.approve_effect", lambda db, run_id, now=None: line)
    bot, fake = slotted(db, tmp_path, monkeypatch, "rv")
    bot.review.open("rv")
    board = bot.review.board()
    under = caption(fake, board).split("\n")
    assert next(i for i, x in enumerate(under) if x.startswith("Goes out")) + 1 == under.index(line)
    settled(bot)
    assert tap(bot, approve_of(fake, board), board) == "approved"
    assert line in answers(fake)[-1] and len(answers(fake)[-1]) <= 200 and line in caption(fake, board)


def test_an_approval_that_moves_nothing_says_nothing_of_it(db, tmp_path, monkeypatch, slots):
    bot, fake = slotted(db, tmp_path, monkeypatch, "rv")
    bot.review.open("rv")
    board = bot.review.board()
    assert "carousel moves" not in caption(fake, board)
    settled(bot)
    tap(bot, approve_of(fake, board), board)
    assert "carousel moves" not in answers(fake)[-1] + caption(fake, board)


def approve(bot, fake, run_id):
    bot.review.open(run_id)
    settled(bot)
    board = bot.review.board()
    assert tap(bot, approve_of(fake, board), board) == "approved"


def test_a_slot_an_approval_named_is_free_for_nobody_else(db, tmp_path, monkeypatch, slots):
    """While its Undo time runs it has no booking yet: every place that asks for a free slot leaves it."""
    from src import control, own_time, post_schedule, posting_view, today, topic_policy
    bot, fake = slotted(db, tmp_path, monkeypatch, "aa", "bb")
    named = slot_of(db, "aa")
    db.update_run("bb", "scheduled")
    booking = db.add_scheduled_post("bb", "reel", (named + timedelta(days=5)).astimezone(UTC).isoformat(), [])
    target, now = own_time._target(db, f"b{booking}"), datetime.now(UTC)
    assert named in own_time._choices(db, target, now) and own_time.refusal(db, target, named, now) == ""
    assert control.next_free_reel(db) == named
    approve(bot, fake, "aa")
    assert slot_of(db, "aa") == named and not db.list_scheduled_posts(("pending",), run_id="aa")
    # Change time: not offered, not taken when typed, and a Yes tapped on an older page moves nothing
    assert named not in own_time._choices(db, target, now)
    assert own_time.slot_taken(db, "reel", named, own_time._taken(db, target))
    assert own_time.refusal(db, target, named, now)
    with pytest.raises(ValueError):
        own_time.move(db, target, named)
    # Home's next free slot, the Slots page, how late a daily run may start, and what production picks a topic for
    assert control.next_free_reel(db) != named
    page = posting_view.slots_screen(db)[0].split("\n")
    name = html.escape(db.run_name_within("aa", 26))
    row = next(x for x in page if posting_view.POST_NAME["reel"] in x and name in x)
    assert posting_view._clock(named) in row and "approved" in row and "free" not in row
    seen = []
    monkeypatch.setattr("src.post_schedule.next_reel_slot", lambda at, taken=(), real=post_schedule.next_reel_slot: (
        seen.append(real(at, taken)) or seen[-1]))
    with db._conn() as conn:
        topic_policy.selection_problem(conn, {"id": db.get_run("bb")["topic_id"]})
        topic_policy.regions_beside(conn)
    today.start_until(db, named - timedelta(hours=8))
    assert len(seen) == 3 and named not in seen
    # its own booking takes it, whatever stood between
    taken = main.PipelineCoordinator._booked_reel_days(SimpleNamespace(db=db), topic_id=db.get_run("aa")["topic_id"],
                                                       run_id="aa")
    assert main.PipelineCoordinator._reel_slot(SimpleNamespace(db=db), "aa", now, taken) == named


@pytest.mark.parametrize("seconds_left", [1, 0, -1])
def test_what_it_moves_is_said_only_while_it_goes_out_at_the_time_it_named(
        db, tmp_path, monkeypatch, slots, seconds_left):
    from src import own_time
    line = "Gol Gumbaz carousel moves from today 11:00 to Mon 28 Dec 18:00."
    monkeypatch.setattr("src.own_time.approve_effect", lambda db, run_id, now=None: line)
    bot, fake = slotted(db, tmp_path, monkeypatch, "aa")
    approve(bot, fake, "aa")
    named = slot_of(db, "aa")
    db.update_run("aa", "scheduled")
    booking = db.add_scheduled_post("aa", "reel", named.astimezone(UTC).isoformat(), [])
    # Real bookings can be inside the final 15 minutes when this test runs.
    # Exercise the same slot both while Undo is available and after it closes.
    cutoff = named.timestamp() - config.REVIEW_APPROVE_UNDO_LEAD_MINUTES * 60
    bot.review.clock = lambda: cutoff - seconds_left
    bot.review.booked("aa")
    booked = caption(fake, bot.review.board())
    if seconds_left > 0:
        assert line in booked and "Undo until" in booked
    else:
        assert line not in booked and "Undo time is over" in booked
    own_time.move(db, own_time._target(db, f"b{booking}"), named + timedelta(days=2, hours=3, minutes=7))
    bot.review.tick()
    said = caption(fake, bot.review.board())
    assert "Approved" in said and line not in said


def test_a_newer_run_nobody_can_open_any_more_blocks_nothing(db):
    from src.db import REVIEW_STALE_PREFIX, TIMEOUT_HOLD_DAYS
    db.create_run("rv", db.list_all_topics()[0]["id"])
    made_again(db, "rv", "rv2", "pending_approval")
    assert db.made_again("rv") == "rv2"                                 # it waits
    for days, blocks in ((TIMEOUT_HOLD_DAYS - 1, "rv2"), (TIMEOUT_HOLD_DAYS + 1, None)):
        db.set_setting(REVIEW_STALE_PREFIX + "rv2", (datetime.now(UTC) - timedelta(days=days)).isoformat())
        assert db.made_again("rv") == blocks                            # closed: a week under Older reviews, then gone
    db.update_run("rv2", "published")
    assert db.made_again("rv") == "rv2"                                 # and one that went out always counts


# ------------------------------------------------------------------------------ 7: beside Approve
def test_what_matters_for_the_decision_stands_under_the_video(db, tmp_path, monkeypatch, slots):
    bot, fake = make_bot(db, monkeypatch)
    bot.approve_posting = lambda run_id: "slot"
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    payload["topic_origin_note"] = "⚠️ Sensitive topic · Human remains"
    db.update_run("rv", "pending_approval", script_payload=payload)
    monkeypatch.setattr("src.anniversaries.slot_reason", lambda topic, slot: "the anniversary: 30 Jun 1908")
    real = publishable.card_record
    monkeypatch.setattr(publishable, "card_record", lambda *a, **k: {
        **real(*a, **k), "copy_held": ["The Short's text is the caption word for word."]})
    said = html.unescape(caption(fake, deliver(bot, db, root, payload, "rv")))
    assert "nothing blocks it" not in said and " notes above" in said
    assert "(the anniversary: 30 Jun 1908)" in said and "Sensitive topic · Human remains" in said
    assert "⚠️ The Short's text is the caption word for word." in said
    blocks = json.loads(fake.messages[bot.review.message()]["rich_message"])["blocks"]
    from src.review_card import read
    opened = read([b for b in blocks if b["type"] != "details"])
    assert "The Short's text is the caption word for word." in opened   # and never only in a fold


# ------------------------------------------------------------------------------ production, 25 December: New version
@pytest.fixture
def short_of_pictures(monkeypatch):
    why = []
    monkeypatch.setattr("src.control.new_version_short", lambda db, run_id: why[0] if why else "")
    return why


def test_a_new_version_that_cannot_be_made_keeps_the_review(db, tmp_path, monkeypatch, short_of_pictures):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    board = deliver(bot, db, root, payload, "rv")
    short_of_pictures.append("Has 5, needs at least 9 usable pictures; 13 held back for rights")
    settled(bot)
    tap(bot, f"rvg:{db.run_key('rv')}", board)
    said = caption(fake, bot.review.board())
    assert "Has 5, needs at least 9 usable pictures" in said and "This review stays as it is" in said
    assert [b.get("callback_data", "").partition(":")[0] for row in fake.rows(bot.review.board()) for b in row][:2] == [
        "fetchimages", "v2.pics"]
    assert db.get_approval("rv")["decision"] == "pending"
    tap(bot, f"rvk:{db.run_key('rv')}", bot.review.board())
    assert approve_of(fake, bot.review.board())


def test_pictures_that_went_while_the_reasons_stood_there_are_seen_too(db, tmp_path, monkeypatch, short_of_pictures):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rv")
    board = deliver(bot, db, root, payload, "rv")
    settled(bot)
    tap(bot, f"rvg:{db.run_key('rv')}", board)
    assert ["Pictures", "Facts or wording"] in labels(fake, board)
    short_of_pictures.append("Has 5, needs at least 9 usable pictures")
    settled(bot)
    tap(bot, f"rvn:{db.run_key('rv')}", board)
    assert db.get_approval("rv")["decision"] == "pending" and "cannot be made now" in answers(fake)[-1]


def test_a_new_version_counts_the_pictures_as_its_run_will(db, tmp_path, monkeypatch):
    from src import control
    from src.credits import save_credits
    monkeypatch.setattr(control, "ASSETS_DIR", tmp_path)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("rv", topic)
    assert control.new_version_short(db, "rv") == ""                    # pictures without a record are the folder's
    (tmp_path / topic).mkdir()
    rows = []
    for n in range(12):
        Image.effect_noise((90, 72), 40 + 12 * n).convert("RGB").save(tmp_path / topic / f"{n}.jpg")
        rows.append({"file": f"{n}.jpg", "title": f"Photo {n}", "artist": "A", "source_url": f"https://e.org/{n}",
                     "license": "CC BY 4.0" if n < 5 else "CC BY-SA 4.0",
                     "license_url": "https://creativecommons.org/licenses/by/4.0/",
                     "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "reason": "r"}})
    save_credits(tmp_path / topic, {"reviewed": True, "images": rows})
    assert "5" in control.new_version_short(db, "rv") and "9" in control.new_version_short(db, "rv")
    for row in rows:
        row["license"] = "CC BY 4.0"
    save_credits(tmp_path / topic, {"reviewed": True, "images": rows})
    assert control.new_version_short(db, "rv") == ""


def test_the_note_of_a_closed_review_says_until_when_its_topic_waits(db, tmp_path, monkeypatch):
    from src import notifications as notes
    from src.local_time import show
    _closed(db, tmp_path, monkeypatch)
    body = next(i for i in notes.recent(db) if i["dedupe_key"] == "review-closed:rv")["body"]
    assert f"its topic waits, until {show(time.time() + 7 * 86400, '%a %d %b')}" in body
