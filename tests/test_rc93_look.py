"""Step F of the bot remodel (rc93): one number for what needs you, a dismissed message stays dismissed, what is over
leaves by itself, only services that matter ring, and the pages Home, Queue, Status, Storage, Posting and Progress."""

import html
import json
import re
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src import (
    config,
    control,
    home_page,
    message_table,
    notice_conditions,
    notifications as notes,
    posting_page,
    progress_page,
    provider_status,
    queue_page,
    storage,
    telegram_ui,
    topic_intake,
)
from src.local_time import show
from src.telegram_images import topic_ref

GIB = 1024**3


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)


@pytest.fixture
def db(tmp_path):
    from src.db import PipelineDatabase

    bank = tmp_path / "bank.json"
    bank.write_text(
        json.dumps(
            {
                "topics": [
                    {
                        "id": f"{n:02d}_place",
                        "title": f"Place {n}: how it was built",
                        "sub_theme": f"s{n}",
                        "category": "engineering",
                    }
                    for n in range(1, 13)
                ]
            }
        ),
        encoding="utf-8",
    )
    return PipelineDatabase(tmp_path / "look.db", topic_bank_file=bank)


def a_review(db, n=0):
    topic = db.list_all_topics()[n]["id"]
    db.create_run(f"run_{n}", topic)
    db.update_run(f"run_{n}", "pending_approval", script_payload={"title": f"Episode {n}"})
    db.record_approval(f"run_{n}", topic, 1)
    return f"run_{n}"


def failed(db, key="fail:r1", body="It stopped.", matter=None):
    return notes.post(
        db,
        notes.NEEDS,
        key,
        "Production failed",
        body,
        subject="A bridge",
        actions=[{"text": "Details", "callback_data": "chist:1"}],
        replace=True,
        matter=matter,
    )


def flat(rows):
    return [b for row in rows for b in row]


def codes(rows):
    return [b["callback_data"] for b in flat(rows)]


def sets(monkeypatch, db, ready=(), **others):
    """The topics' pictures and facts: `ready` are ready, the others by their kind (IN when not named: no pictures)."""
    kinds = {db.list_all_topics()[n]["id"]: (topic_intake.IN, True) for n in ready}
    for kind, numbers in others.items():
        kinds.update({db.list_all_topics()[n]["id"]: (getattr(topic_intake, kind), False) for n in numbers})
    control._READY_CACHE.clear()

    def pictures(tid, assets=None):
        kind, _ = kinds.get(tid, (topic_intake.UNMEASURED, False))
        kind = topic_intake.IN if kind == topic_intake.FACTS else kind
        return topic_intake.Intake(
            kind, 9 if kind == topic_intake.IN else 0, 9, "" if kind == topic_intake.IN else "No"
        )

    monkeypatch.setattr(topic_intake, "pictures", pictures)
    monkeypatch.setattr(topic_intake, "_record", lambda tid, assets=None: {"images": [], "pool_search_complete_at": ""})
    monkeypatch.setattr(
        topic_intake, "sheet_on_file", lambda t: {"facts": [{}] * (6 if kinds.get(t["id"], (0, 0))[1] else 1)}
    )
    monkeypatch.setattr("src.topic_subject.off_subject", lambda *a, **k: False)
    monkeypatch.setattr("src.fact_sheet.rebuild_refused_recently", lambda *a: False)
    monkeypatch.setattr(control, "render_blocker", lambda *a, **k: "")


# ------------------------------------------------------------------ one number
def test_home_the_card_and_the_first_line_give_one_number(db):
    a_review(db, 0)
    a_review(db, 1)
    failed(db)
    notice_conditions.sync(db)
    text, _ = notes.render(db, tag="🔴 LIVE")
    assert text.startswith("🔴 LIVE · <b>3 need you</b>") and "1 of" not in text
    home, _ = control.dashboard_text_and_buttons(db)
    assert "<b>3 need you</b>: 2 reviews, and 1 more on the pinned card" in home


def test_home_counts_a_review_the_card_has_not_heard_of_yet(db, monkeypatch):
    monkeypatch.setattr(notice_conditions, "_queue", lambda db: [])
    a_review(db, 0)
    notice_conditions.sync(db)
    a_review(db, 1)
    assert notes.reviews_moved(db) and notes.need_you(db) == (2, 2)
    notice_conditions.sync(db)
    assert not notes.reviews_moved(db) and notes.needs_count(db) == 2


def test_no_button_or_line_carries_a_second_count(db):
    a_review(db, 0)
    a_review(db, 1)
    notice_conditions.sync(db)
    _, rows = control.dashboard_text_and_buttons(db)
    _, pinned = notes.render(db, tag="🧪 TEST")
    # The review number and title identify one specific episode on both surfaces. Verify the pinned action
    # through its reference too, so a second count or a link to another episode still fails here.
    expected = {"text": f"🎬 Open 1 · {db.run_name('run_1')}", "callback_data": f"rvshow:{db.run_key('run_1')}"}
    [direct] = [b for b in flat(rows) if b["callback_data"] == expected["callback_data"]]
    assert direct["text"] == expected["text"]
    [wrapped] = [b for b in flat(pinned) if b["text"] == expected["text"]]
    kind, item, ref = wrapped["callback_data"].split(":")
    assert kind == "n" and notes.find_action(notes.get(db, int(item)), ref) == expected
    assert [
        b["text"]
        for b in flat(rows + pinned)
        if re.search(r"\d", b["text"]) and "Make" not in b["text"] and "Try" not in b["text"]
        and b is not direct and b is not wrapped
    ] == []


# ------------------------------------------------------------------ dismissed stays dismissed; one event, one message
def test_a_dismissed_message_that_says_nothing_new_stays_dismissed(db):
    first = failed(db)
    notes.close(db, first["id"], notes.DISMISSED)
    again = failed(db)
    assert again == {"id": first["id"], "push": False} and notes.open_items(db) == []
    assert failed(db, body="It stopped at another step.")["push"]  # something else happened


def test_a_failure_after_a_new_attempt_is_told_even_in_the_same_words(db):
    notes.close(db, failed(db)["id"], notes.DISMISSED)
    notes.new_attempt(db, "r1")
    assert failed(db)["push"]


def test_a_kind_with_no_name_of_its_own_can_happen_again_the_next_day(db):
    now = time.time()
    first = notes.post(db, notes.NEEDS, "worker-crash", "The process crashed", "It ended.", now=now - 90000)
    notes.close(db, first["id"], notes.DISMISSED, now=now - 80000)
    assert notes.post(db, notes.NEEDS, "worker-crash", "The process crashed", "It ended.", now=now)["push"]


def test_the_same_matter_in_other_words_stays_dismissed_when_its_sender_names_it(db):
    first = failed(db, "gate:r9", matter="its checks")
    notes.close(db, first["id"], notes.DISMISSED)
    assert not failed(db, "gate:r9", body="Other words.", matter="its checks")["push"]


def test_a_question_about_a_post_has_no_dismiss_and_an_old_dismiss_does_nothing(db):
    item = notes.post(db, notes.NEEDS, "unconfirmed:r1", "Did it go out?", "Look.", actions=notes.upload_question("1"))
    _, rows = notes.render(db, tag="🔴 LIVE")
    assert not [b for b in flat(rows) if b["callback_data"].endswith(":" + notes.DISMISS)]
    assert notes.asks(notes.get(db, item["id"]))


def test_a_run_whose_checks_stopped_it_is_not_told_a_second_time(db, monkeypatch):
    run = {"run_id": "r5", "status": "failed", "error": "x", "topic_id": "t"}
    monkeypatch.setattr(control, "rerenderable_runs", lambda db: [run])
    monkeypatch.setattr(control, "regeneration_starting", lambda *a: False)
    monkeypatch.setattr(db, "run_key", lambda r: "5")
    assert len(notice_conditions._late(db)) == 1
    failed(db, "gate:r5")
    assert notice_conditions._late(db) == []


def test_a_parked_message_stays_parked_while_its_matter_is_the_same(db):
    """Production, 25 December: a parked notice came back after a restart, as the new version had other words for it."""
    now = time.time()

    def told(title, matter, at):
        return notes.post(db, notes.NEEDS, "preflight", title, "Words.", matter=matter, now=at)

    item = told("A check failed", "disk", now)
    notes.park(db, item["id"], None, now=now)
    assert (
        not told("A pre-flight check did not pass", "disk", now + 60)["push"] and notes.needs_count(db, now + 61) == 0
    )
    told("A pre-flight check did not pass", "disk, voice", now + 120)
    assert notes.needs_count(db, now + 121) == 1


def test_a_parked_condition_comes_back_only_when_it_grows_or_asks_something_else(db):
    now = time.time()
    act = [{"text": "🧭 Open", "callback_data": "cimprove:"}]

    def told(title, count, actions, at):
        return notes.post(
            db, notes.NEEDS, "cond:photo-hold", title, "Words.", actions=actions, cond_count=count, now=at
        )

    def parked():
        with db._conn() as conn:
            return bool(conn.execute("SELECT parked_until FROM notifications WHERE state = 'open'").fetchone()[0])

    item = told("Photo searches rest", 2, act, now)
    notes.park(db, item["id"], None, now=now)
    told("Photo searches are paused", 2, act, now + 60)
    assert parked()  # other words, the same matter
    told("Photo searches are paused", 3, act, now + 120)
    assert not parked()  # one more
    notes.park(db, item["id"], None, now=now + 130)
    told("Photo searches need you", 3, [{"text": "📋 Queue", "callback_data": "qrefresh:"}], now + 180)
    assert not parked()  # it asks something else


# ------------------------------------------------------------------ what is over leaves by itself
@pytest.mark.parametrize(
    "key, hours", [("went-out:5", 6), ("approved:r", 2), ("release:v", 6), ("job:1", 12), ("typed-while-off", 24)]
)
def test_what_needs_nothing_leaves_when_its_time_is_up(db, key, hours):
    now = time.time()
    notes.post(db, notes.INFO, key, "Done", "", now=now - hours * 3600 + 60)
    assert notes.expire(db, now) == 0
    assert notes.expire(db, now + 120) == 1 and notes.recent(db)[0]["state"] == notes.EXPIRED


def test_a_version_that_runs_ends_the_message_that_it_is_being_installed(db):
    notes.post(db, notes.INFO, "release", "Version rc93 is being installed")
    notes.post(db, notes.INFO, "release:abc", "Version rc93 runs now")
    assert [i["dedupe_key"] for i in notes.open_items(db)] == ["release:abc"]


# ------------------------------------------------------------------ services and backups
@pytest.fixture
def providers(monkeypatch):
    def give(shut, **settings):
        monkeypatch.setattr(provider_status, "capped", lambda: {p: {"message": "no credit"} for p in shut})
        base = {
            "MOTION_MAX_CLIPS": 0,
            "KLING_API_KEY": "k",
            "MEDIA_MONTHLY_BUDGET_USD": 0,
            "GEMINI_API_KEY": "g",
            "GEMINI_FREE_API_KEY": "f",
            "PAID_FALLBACK_LIGHT_MONTHLY_USD": 1,
            "PAID_FALLBACK_HEAVY_MONTHLY_USD": 1,
            "ANTHROPIC_API_KEY": "",
            "CLAUDE_FALLBACK": False,
            "CLAUDE_MONTHLY_BUDGET_USD": 0,
            "OPENAI_FALLBACK": False,
            "OPENAI_API_KEY": "",
            "OPENAI_MONTHLY_BUDGET_USD": 0,
            "SCRIPT_ENGINE": "free",
        }
        for name, value in {**base, **settings}.items():
            monkeypatch.setattr(config, name, value)
        return len(provider_status.dashboard_lines()), len(provider_status.quiet_lines())

    return give


def test_a_service_nobody_asks_is_not_said_at_all(providers):
    assert providers(["kling"]) == (0, 0)
    assert providers(["claude"]) == (0, 0)


def test_a_service_that_is_only_an_extra_or_has_a_stand_in_is_one_quiet_line(providers):
    assert providers(["kling"], MOTION_MAX_CLIPS=1, MEDIA_MONTHLY_BUDGET_USD=5) == (0, 1)
    assert providers(["gemini-billed"], OPENAI_FALLBACK=True, OPENAI_API_KEY="o", OPENAI_MONTHLY_BUDGET_USD=5) == (0, 1)


def test_the_service_that_writes_or_the_last_one_left_needs_you(providers):
    assert providers(["gemini-billed"]) == (1, 0)
    assert providers(["claude"], SCRIPT_ENGINE="claude", ANTHROPIC_API_KEY="a") == (1, 0)
    assert (
        providers(["gemini-billed", "openai"], OPENAI_FALLBACK=True, OPENAI_API_KEY="o", OPENAI_MONTHLY_BUDGET_USD=5)[0]
        == 2
    )


def test_a_late_backup_is_one_quiet_line_on_status_alone(db, monkeypatch):
    from src import backup_health

    monkeypatch.setattr(config, "BACKUP_ENVIRONMENT", "production")
    old = (datetime.now(UTC) - timedelta(days=9)).isoformat()
    monkeypatch.setattr(backup_health, "read_receipt", lambda: {"snapshot_at": old})
    bot = SimpleNamespace(notify=lambda text, **k: bool(notes.post(db, notes.NEEDS, k["key"], "A backup is late")))
    assert backup_health.notify_stale(db, bot) and notes.open_items(db) == []
    status, _ = control.make_command_handler(db, lambda: None, lambda: "")("cstat", "")
    assert status.count("Last backup copy: 9 days old") == 1
    assert "ackup" not in control.dashboard_text_and_buttons(db)[0] + "\n".join(control.wrong_lines(db))


# ------------------------------------------------------------------ the queue
def daily(db):
    db.set_setting("daemon_schedule", json.dumps({"time": "09:00", "timezone": "America/Edmonton"}))


def test_the_queue_says_what_the_others_wait_for_and_what_the_night_does(db, monkeypatch, tmp_path):
    daily(db)
    sets(monkeypatch, db, ready=(0, 1), FACTS=(2,), APPROVE=(3,), IDENTITY=(4,))
    topics = [t for t in db.list_all_topics() if t["status"] == "queued"][:12]
    states = control.intakes(db, topics, assets_dir=tmp_path)
    lines = queue_page.summary(db, topics, states, {}, tmp_path)
    assert lines == [
        "📋 <b>2 topics are ready</b>, 10 wait: 7 for pictures, 1 for facts, 1 for the bot's look, "
        "1 for a Wikipedia page",
        "🌙 Tonight it works on up to 9 of them",
    ]


def test_a_night_is_never_promised_where_there_is_none_or_nothing_is_due(db, monkeypatch, tmp_path):
    sets(monkeypatch, db, ready=(0,))
    topics = [t for t in db.list_all_topics() if t["status"] == "queued"][:5]
    states = control.intakes(db, topics, assets_dir=tmp_path)
    assert "no nightly search" in queue_page.summary(db, topics, states, {}, tmp_path)[1]
    daily(db)
    lately = datetime.now(UTC).isoformat()
    monkeypatch.setattr(
        topic_intake,
        "_record",
        lambda t, a=None: {"images": [], "pool_search_complete_at": lately, "pool_search_open_only": True},
    )
    control._READY_CACHE.clear()
    states = control.intakes(db, topics, assets_dir=tmp_path)
    assert "None of them is due tonight" in queue_page.summary(db, topics, states, {}, tmp_path)[1]
    # rc95: a set whose search rests, but which the night rates once more, is worked on
    monkeypatch.setattr("src.image_review.rating_due", lambda credits, folder, topic: topic["id"] == topics[2]["id"])
    control._READY_CACHE.clear()
    states = control.intakes(db, topics, assets_dir=tmp_path)
    assert "on one of them" in queue_page.summary(db, topics, states, {}, tmp_path)[1]


def test_next_step_agrees_with_the_night_s_own_choice(monkeypatch):
    now = datetime.now(UTC)
    day = timedelta(days=1)
    for credits in (
        {"images": [], "pool_search_complete_at": ""},
        {"images": [], "pool_search_complete_at": (now - 40 * day).isoformat(), "pool_search_open_only": True},
        {"images": [], "pool_search_complete_at": (now - 3 * day).isoformat(), "pool_search_open_only": True},
        {"images": [], "pool_search_complete_at": "", "reviewed_by": "operator"},
    ):
        seen = topic_intake.Intake(topic_intake.SHORT, 4, 9, "x")
        monkeypatch.setattr(topic_intake, "pictures", lambda *a, seen=seen: seen)
        monkeypatch.setattr(topic_intake, "_record", lambda *a, c=credits: c)
        due = bool(topic_intake.due_for_search([{"id": "a"}], now=now))
        step, at = topic_intake.next_step(seen, credits)
        assert due == (step == topic_intake.SEARCH and at <= now), credits


def test_home_names_what_the_next_run_really_makes(db, monkeypatch, tmp_path):
    """Production, 25 December: "Next up" named a topic that waited for a photo."""
    sets(monkeypatch, db, ready=(4,))
    ids = [t["id"] for t in db.list_all_topics()]
    db.bump_topic(ids[1])  # to the front, but it has no pictures
    control.intakes(db, db.list_all_topics(), assets_dir=tmp_path)
    assert control.next_topic(db, tmp_path)["id"] == ids[4]
    text, rows = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "Next video: <b>Place 5</b>, unless pictures for Place 2 are found first" in text
    assert "🎬 Make Place 5 now" in [b["text"] for b in flat(rows)]
    db.bump_topic(ids[4])
    assert "Next video: <b>Place 5</b>" in control.dashboard_text_and_buttons(db, assets_dir=tmp_path)[0]


@pytest.fixture
def handler(db, monkeypatch, tmp_path):
    sets(monkeypatch, db, ready=(0, 1))
    started = []
    call = control.make_command_handler(
        db, lambda: None, lambda *a, extra=None, **k: started.append(extra) or "Started.", assets_dir=tmp_path
    )
    call.started = started
    return call


def test_a_number_opens_its_topic_and_the_topic_offers_what_can_be_done(db, handler):
    text, rows = handler("qrefresh", "")
    second = db.list_all_topics()[1]
    ref = topic_ref(second["id"])
    assert f"v2.topic:{ref}" in codes(rows) and "2. " in text
    text, rows = handler("v2.topic", ref)
    assert second["title"] in text and "Ready" in text
    assert {f"v2.make:{ref}", f"v2.front:{ref}", f"v2.out:{ref}", f"v2.pics:{ref}"} <= set(codes(rows))


def test_taking_a_topic_out_offers_the_way_back_and_keeps_its_place(db, handler):
    topic = db.list_all_topics()[1]["id"]
    db.bump_topic(topic)
    text, rows = handler("v2.out", topic_ref(topic))
    assert "Taken out" in text and db.get_topic_by_id(topic)["status"] == "archived"
    back = next(b["callback_data"] for b in flat(rows) if b["text"] == "↩️ Put it back")
    handler(*back.split(":", 1))
    assert db.get_topic_by_id(topic)["status"] == "queued" and db.get_topic_by_id(topic)["priority"] > 0


def test_a_second_tap_on_take_it_out_changes_nothing(db, handler):
    ref = topic_ref(db.list_all_topics()[1]["id"])
    handler("v2.out", ref)
    assert "Nothing was changed" in handler("v2.out", ref)[0]


@pytest.mark.parametrize("code", ["qbump", "qdrop"])
def test_an_old_bump_or_drop_opens_its_topic_and_changes_nothing(db, handler, code):
    before = db.list_all_topics()
    text, rows = handler(code, topic_ref(before[1]["id"]))
    assert "That button is old. Nothing was changed." in text and db.list_all_topics() == before
    assert f"v2.topic:{topic_ref(before[1]['id'])}" not in codes(rows) and "qrefresh:" in codes(rows)


@pytest.mark.parametrize("code", ["pickbump", "pickdrop"])
def test_an_old_picker_opens_the_queue(db, handler, code):
    text, _ = handler(code, "0")
    assert "That button is old" in text and "Queue" in text


def test_make_it_now_starts_that_topic_once(db, handler):
    topic = db.list_all_topics()[1]["id"]
    handler("v2.make", topic_ref(topic))
    assert handler.started == [["--topic-id", topic]]
    assert "nothing new was started" in handler("v2.make", topic_ref(topic))[0] and len(handler.started) == 1


# ------------------------------------------------------------------ posting and the days ahead
def book(db, n, days, kind="reel", status="pending", hour=13, detail=None):
    from src import post_schedule
    from src.local_time import local

    topic = db.list_all_topics()[n]["id"]
    run_id = f"run_b{n}"
    if not db.get_run(run_id):
        db.create_run(run_id, topic)
        db.update_run(run_id, "scheduled", script_payload={"title": f"Booked {n}"})
    day = local(datetime.now(UTC)).date() + timedelta(days=days)   # your day, as the pages count (New York is ahead)
    at = datetime.combine(day, datetime.min.time().replace(hour=hour), post_schedule.tz())
    pid = db.add_scheduled_post(run_id, kind, at.astimezone(UTC).isoformat() if status != "waiting" else None, [])
    with db._conn() as c:
        c.execute(
            "UPDATE scheduled_posts SET status = ?, detail_json = ? WHERE id = ?",
            (status, json.dumps(detail or {}), pid),
        )
    return run_id


@pytest.fixture
def live(db):
    db.set_setting(control.RUNS_DRY_KEY, "false")


def test_home_names_the_days_without_a_reel(db, live):
    assert "No Reel is booked" in "\n".join(home_page.posts(db))
    book(db, 0, 1)
    said = "\n".join(home_page.posts(db))
    assert "Place 1" in said and "No Reel yet for" in said and said.count(" and ") == 1
    book(db, 1, 2)
    book(db, 2, 3)
    assert "No Reel" not in "\n".join(home_page.posts(db))


def test_a_carousel_does_not_count_as_the_day_s_reel(db, live):
    book(db, 0, 1, "carousel")
    assert "No Reel is booked" in "\n".join(home_page.posts(db))


def test_the_test_bot_warns_of_no_empty_day(db):
    db.set_setting(control.RUNS_DRY_KEY, "true")
    assert home_page.posts(db) == ["🗓 Nothing is posted from here: runs are tests"]


def test_posting_leads_with_what_needs_you_and_numbers_each_episode_once(db, live):
    book(db, 0, 2)
    book(db, 1, 1)
    book(db, 2, 0, status="blocked", detail={"reasons": ["x"]})
    book(db, 1, 4, "carousel", hour=14)
    text, rows = posting_page.panel(db)
    assert text.index("Needs you") < text.index("Next out") < text.index("After that")
    assert posting_page.runs_shown(db) == ["run_b2", "run_b1", "run_b0"]
    assert [b["text"] for b in flat(rows) if b["callback_data"].startswith("cpost:")][1:] == ["2", "3"]
    from src.posting_view import episode_by_number

    assert episode_by_number(db, "3") == "run_b0" and episode_by_number(db, "4") is None


def test_a_reel_a_retry_took_out_no_longer_needs_you(db, live, monkeypatch):
    run_id = book(db, 0, 0, status="failed", detail={"error": "no"})
    assert "did not go out" in posting_page.panel(db)[0]
    db.update_run(run_id, "published")
    monkeypatch.setattr(posting_page, "reel_failed_platforms", lambda *a: ([], 1))
    assert "Needs you" not in posting_page.panel(db)[0]


def test_posting_changes_no_booking(db, live):
    book(db, 0, 1)
    book(db, 0, 3, "carousel", status="waiting")
    before = db.list_scheduled_posts(("pending", "waiting"))
    posting_page.panel(db)
    control.dashboard_text_and_buttons(db)
    assert db.list_scheduled_posts(("pending", "waiting")) == before


# ------------------------------------------------------------------ the disk
def fill(db, days, per_day, free):
    db.set_setting(
        storage.KEY, json.dumps({storage._today(time.time() - k * 86400): free + k * per_day for k in range(1, days)})
    )


def test_how_long_the_room_lasts_is_said_only_from_measured_days(db, monkeypatch):
    monkeypatch.setattr(storage, "_measured", lambda: (31.0, 100.0))
    fill(db, 3, 1.0, 31.0)
    assert storage.room(db).days is None
    fill(db, 9, 1.0, 31.0)
    assert storage.room(db).days == 26 and "about 26 days" in storage.screen(db)[0]
    fill(db, 9, -1.0, 31.0)
    assert storage.room(db).days is None and "not getting fuller" in storage.screen(db)[0]


def test_a_low_disk_rings_once_and_once_more_when_videos_stop(db, monkeypatch):
    rings = []

    def at(free):
        monkeypatch.setattr(storage, "_measured", lambda: (free, 100.0))
        notice_conditions.sync(db)
        item = notes.open_item(db, storage.CONDITION)
        rings.append(bool(item and item["push_pending"]))
        notes.clear_pushes(db, [item["id"]] if item else [])

    for free in (50, 9.5, 9.1, 10.5, 4.0, 3.0):
        at(free)
    assert rings == [False, True, False, False, True, False]
    at(50)
    assert not notes.has_open(db, storage.CONDITION)


# ------------------------------------------------------------------ progress
def test_the_card_says_what_is_made_and_your_words_whole(db):
    db.create_run("r1", db.list_all_topics()[0]["id"])
    db.set_setting(control.RUNS_DRY_KEY, "true")
    db.set_setting("run_mode:r1", "dry_run")
    db.set_setting("regenerating:r1", "Other: Never repeat a photo.")
    text = progress_page.text(
        db, "r1", "A <bridge>", {"run_id": "r1", "start_time": time.time()}, 3, 5, "Drawing the map"
    )
    assert "Making A &lt;bridge&gt;" in text and "Step 3 of 5" in text and text.count("✅") == 2
    assert "Your words: “Never repeat a photo.”" in text and "Other" not in text and "test" not in text
    db.set_setting("run_mode:r1", "live")
    assert "This one is for real" in progress_page.mode_line(db, "r1")


# ------------------------------------------------------------------ every page, every button
def test_every_new_code_is_a_button_of_this_release_and_unknown_to_rc92():
    new = {c for c in telegram_ui.BUTTONS if c.startswith("v2.")}
    assert {"v2.topic", "v2.front", "v2.out", "v2.back", "v2.make", "v2.aside", "v2.storage", "v2.figures"} <= new
    for code in ("v2.front", "v2.out", "v2.back", "v2.make"):
        assert not telegram_ui.replayable(code + ":x")


def test_the_pages_keep_to_short_labels_known_codes_and_one_way_home(db, handler, live):
    a_review(db, 5)
    book(db, 6, 1)
    pages = [control.dashboard_text_and_buttons(db)]
    for command, args in (
        ("qrefresh", ""),
        ("v2.topic", topic_ref(db.list_all_topics()[1]["id"])),
        ("v2.aside", ""),
        ("cstat", ""),
        ("v2.figures", ""),
        ("v2.storage", ""),
        ("cposts", ""),
        ("cslots", ""),
        ("cprog", ""),
    ):
        text, rows = handler(command, args)
        pages.append((text, telegram_ui.with_nav(rows, telegram_ui.parent_of(command + ":"))))
        assert codes(pages[-1][1]).count("cdash:") == 1, command
    for text, rows in pages:
        assert telegram_ui.long_labels(rows) == [] and len(text) < 3900
        assert all(c.partition(":")[0] in telegram_ui.BUTTONS and len(c.encode()) <= 64 for c in codes(rows))
        assert not re.search(r"run_[a-z0-9]|_topic|\(s\)|daemon|payload", text)


def test_home_is_drawn_again_only_when_a_fact_on_it_changed(db, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot

    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="1", approver_ids={"1"})
    drawn = []
    monkeypatch.setattr(bot, "show_dashboard", lambda text, buttons, expect=None: drawn.append(text) or 7)
    db.set_setting("telegram_dashboard_id", "7")
    bot._content = {7: control.dashboard_text_and_buttons(db)}
    now = time.time()
    assert not bot.draw_reviews_dashboard(now) and not bot.draw_reviews_dashboard(now + 5)
    a_review(db, 0)
    assert bot.draw_reviews_dashboard(now + 6) and "1 review" in drawn[-1]


def test_every_kind_has_hours_and_the_backup_rings_nowhere():
    assert all(k.hours > 0 for k in message_table.TABLE)
    assert message_table.find("backups").where == message_table.NOTED


def test_the_week_says_a_carousel_that_is_out_in_part_as_posting_does(db):
    """It read "not sure it posted: check the platform" while Posting named the platform that did not."""
    from src import posting_view

    part = {"id": 1, "run_id": "r", "kind": "carousel", "status": "unknown"}
    assert posting_view.status_words(db, {**part, "detail": {"failed": ["facebook"]}}) == "went out in part"
    db.create_run("r", db.list_all_topics()[0]["id"])
    due = datetime.now(UTC) + timedelta(hours=2)
    booking = db.add_scheduled_post("r", "carousel", due.isoformat(), [])
    db.update_scheduled_post(booking, "unknown", detail={"failed": ["facebook"]})
    week = posting_view.slots_screen(db, 0)[0]
    assert "went out in part" in week and "not sure it posted" not in week


def test_a_slot_an_approval_just_named_is_said_and_free_nowhere(db, monkeypatch):
    """From Approve to the end of its Undo there is no booking yet: no page calls its slot free or the plan empty."""
    from src import posting_page, posting_view, publishable

    monkeypatch.setattr(control, "runs_are_dry", lambda db: False)
    monkeypatch.setattr(posting_page, "runs_are_dry", lambda db: False)
    db.create_run("r", db.list_all_topics()[0]["id"])
    slot = control.next_free_reel(db)
    plan = {"kind": "reel", "due_at": slot.isoformat(), "run_id": "r", "status": "approved"}
    monkeypatch.setattr(publishable, "promised", lambda db, run_id="": [plan])
    said, mine = html.escape(home_page.moment(slot)), html.escape(home_page.clock(slot))
    home, posting = "\n".join(home_page.posts(db)), posting_page.panel(db)[0]
    assert (
        f"Next post: <b>Place 1</b>\n{mine}" in home
        and "booked after its Undo time" in home
        and "No Reel is booked" not in home
    )
    assert "Booked after the Undo time" in posting and posting.count(said) == 1
    assert control.next_free_reel(db) > slot
    assert not [
        ln
        for ln in posting_view.slots_screen(db, 0)[0].splitlines()
        if f"{slot:%H:%M}" in ln and "free" in ln and f"{slot:%d %b}" in ln
    ]


def test_the_time_of_the_start_does_not_move_when_home_is_built_again(db, monkeypatch):
    """Home is compared every minute: a start said with the time of now is false and an edit a minute."""
    import inspect

    import main

    began = time.time() - 3 * 3600
    assert control.startup_dashboard_card(db, began=began)[0] == control.startup_dashboard_card(db, began=began)[0]
    assert f"{home_page.STARTED} {show(began, '%H:%M %Z')}" in control.startup_dashboard_card(db, began=began)[0]
    source = inspect.getsource(main)
    assert source.count("startup_dashboard_card(") == source.count("began=began)") == 2  # both ways the bot starts


# ------------------------------------------------------------------ the independent review of 26 December
SAME = ("It did not work", "The same words.")


def told_again(db, key, matter=(None, None), after=60.0, before=None):
    """Whether a message in the same words rings again, `after` seconds after the first was dismissed."""
    first = notes.post(db, notes.NEEDS, key, *SAME, matter=matter[0])
    notes.close(db, first["id"], notes.DISMISSED)
    if before:
        before()
    return notes.post(db, notes.NEEDS, key, *SAME, matter=matter[1], now=time.time() + after)["push"]


@pytest.mark.parametrize("key", ["worker-crash", "taps-interrupted"])
def test_another_crash_or_lost_tap_is_told_although_its_words_are_the_same(db, key):
    assert told_again(db, key, ("1.0", "2.0"))  # its sender names each one


def test_a_start_you_asked_for_again_and_that_is_refused_again_is_told(db):
    assert told_again(db, "rerender-refused", ("why", "why"))


@pytest.mark.parametrize(
    "key, command, args",
    [
        ("short:run_t", "ytshort", "{key}:x"),
        ("undelivered:run_t", "resend", "{key}"),
        ("fail:run_t", "postnow", "{key}:x"),
        ("post-failed:{post}", "retrypost", "{post}"),
        ("post-held:{post}", "movepost", "{post}"),
        ("fact-starved:{topic}", "qrender", "{topic}"),
        ("preflight", "rerender", "{key}"),
    ],
)
def test_trying_it_again_makes_its_next_failure_news(db, key, command, args):
    topic = db.list_all_topics()[0]["id"]
    db.create_run("run_t", topic)
    names = {
        "key": db.run_key("run_t"),
        "post": db.add_scheduled_post("run_t", "carousel", None, []),
        "topic": "t:" + topic,
    }
    key = key.format(**{**names, "topic": topic})
    assert not told_again(db, key)  # said again by itself: it stays dismissed
    assert told_again(db, key, before=lambda: control._new_attempt(db, command, args.format(**names)))


def test_every_command_passes_the_new_attempt(db, handler, monkeypatch):
    seen = []
    monkeypatch.setattr(control, "_new_attempt", lambda db, command, args: seen.append(command))
    db.create_run("run_t", db.list_all_topics()[0]["id"])
    for command in ("rerender", "resend", "postnow", "retryreel"):
        handler(command, db.run_key("run_t"))
    assert "resend" in seen and "rerender" in seen


def test_a_new_attempt_of_one_post_leaves_the_others_dismissed(db):
    assert not told_again(db, "post-failed:7", before=lambda: notes.new_attempt(db, booking="8"))
    assert not told_again(db, "job:8", before=lambda: notes.new_attempt(db, booking="8"))  # no post: a piece of work


def test_nothing_is_silent_for_good_and_what_goes_on_is_not_told_daily(db):
    now = time.time()
    item = notes.post(db, notes.NEEDS, "fact-starved:a", *SAME)
    notes.close(db, item["id"], notes.DISMISSED)
    days = [d for d in range(1, 9) if notes.post(db, notes.NEEDS, "fact-starved:a", *SAME, now=now + d * 86400)["push"]]
    assert days in ([7], [8])  # said every day: silent for a week, then once
    assert told_again(db, "short:run_x", after=26 * 3600)  # not said for a day: it has happened again


def test_reviews_put_to_later_never_make_a_negative_count(db):
    a_review(db, 0), a_review(db, 1)
    with db._conn() as c:
        c.execute("UPDATE approvals SET expires_at = NULL")
    notice_conditions.sync(db)
    notes.park(db, notes.open_item(db, notes.REVIEWS_KEY)["id"], 86400)
    failed(db)
    assert notes.need_you(db) == (1, 0) and home_page.needs(db) == "🔔 <b>1 needs you</b>: see the pinned card"
    a_review(db, 2)
    assert notes.need_you(db) == (2, 1)  # one that came since counts


@pytest.mark.parametrize("fills, most", [(True, 8), (False, 4)])
def test_the_night_takes_its_share_and_never_a_topic_on_hold(db, monkeypatch, tmp_path, fills, most):
    daily(db)
    sets(monkeypatch, db, ready=(0,))
    monkeypatch.setattr(topic_intake, "filling", lambda ready: fills)
    topics = [t for t in db.list_all_topics() if t["status"] == "queued"]
    states = control.intakes(db, topics, assets_dir=tmp_path)
    assert queue_page.summary(db, topics, states, {}, tmp_path)[1] == f"🌙 Tonight it works on up to {most} of them"
    held = {t["id"]: "on hold" for t in topics[2:]}
    assert queue_page.summary(db, topics, states, held, tmp_path) == [
        "📋 <b>1 topic is ready</b>, 10 on hold, 1 waits: 1 for pictures",
        "🌙 Tonight it works on one of them",
    ]


def places(rows, code):
    """Where a button stands: its row from the top and from the bottom."""
    return {
        x for n, row in enumerate(rows) for b in row if b["callback_data"].startswith(code) for x in (n, n - len(rows))
    }


def test_a_second_tap_never_lands_on_make(db, handler, tmp_path):
    starts = ("qrender", "v2.make")
    db.set_setting("scheduler_paused", "true")
    paused = control.dashboard_text_and_buttons(db, None, assets_dir=tmp_path)[1]
    home = handler("cresume", "")[1]
    assert places(home, "qrender") and not places(paused, "cresume") & places(home, starts)
    ref = topic_ref(db.list_all_topics()[0]["id"])
    out = handler("v2.out", ref)[1]
    assert out[0][0]["text"] == "↩️ Put it back"
    back = handler("v2.back", ref)[1]
    assert places(back, "qrender") and not places(out, "v2.back") & places(back, starts)
    topic = handler("v2.topic", ref)[1]
    for page in (out, back):
        assert places(topic, "v2.make") and not places(page, "v2.topic") & places(topic, starts)


def test_a_number_of_set_aside_opens_the_topic_and_changes_nothing(db, handler):
    topic = db.list_all_topics()[2]
    db.record_topic_status(topic["id"], "published")
    with db._conn() as c:
        c.execute("UPDATE topics SET times_published = 1 WHERE id = ?", (topic["id"],))
    row = handler("v2.aside", "")[1][0]
    text, rows = handler(*row[0]["callback_data"].split(":", 1))
    assert db.get_topic_by_id(topic["id"])["status"] == "published"
    assert "went out already" in text and "↩️ Put it back" in [b["text"] for b in flat(rows)]
    for odd in ("\u00b2", "99999999999999999999", "-3", "x"):
        assert handler("v2.aside", odd) and handler("qpage", odd) and handler("cposts", odd) and handler("cslots", odd)


def test_status_never_says_a_fault_and_that_there_is_none(db, monkeypatch):
    from src import status_page

    monkeypatch.setattr(control, "wrong_lines", lambda db: [])
    assert "\n✅ All in order\n" in status_page.text(db) and "Voice and writing: no fault known" in status_page.text(db)
    monkeypatch.setattr(control, "quota_lines", lambda q: ["🚨 <b>Voice alert:</b> no voice works."])
    said = status_page.text(db)
    assert "no voice works" in said and "no fault known" not in said and "All in order" not in said
    monkeypatch.setattr(control, "quota_lines", lambda q: [])
    failed(db, key="narrator-identity")
    assert "no fault known" not in status_page.text(db)


@pytest.mark.parametrize(
    "hour", [15, 4, 5, 6]
)  # UTC; 4 to 6: the evening before for you, past midnight for the audience
def test_the_days_without_a_reel_are_your_days(db, live, monkeypatch, hour):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    from src.local_time import local

    now = datetime(2026, 12, 26, hour, 30, tzinfo=UTC)
    days, none = home_page.days_without_reel(db, now)
    assert none and [(local(d).date() - local(now).date()).days for d in days] == [1, 2, 3]


def test_a_late_reel_is_said_as_late_and_is_still_booked(db, live):
    book(db, 0, -1)
    said = "\n".join(home_page.posts(db))
    assert said.startswith("⚠️ <b>Place 1</b> has not gone out yet\nIt was due ")
    assert "Next post" not in said and "No Reel is booked" not in said


def test_the_next_video_while_wikipedia_asks_us_to_wait_needs_no_research(db, monkeypatch, tmp_path):
    from src import fact_sheet

    sets(monkeypatch, db, ready=(0, 1))
    ids = [t["id"] for t in db.list_all_topics()]
    control.intakes(db, db.list_all_topics(), assets_dir=tmp_path)
    monkeypatch.setattr(fact_sheet, "needs_research", lambda t, deep=False: t["id"] != ids[1])
    monkeypatch.setattr(fact_sheet, "research_hold", lambda: None)
    assert control.next_made(db, tmp_path)[0]["id"] == ids[0]
    monkeypatch.setattr(fact_sheet, "research_hold", lambda: datetime.now(UTC) + timedelta(hours=1))
    assert control.next_made(db, tmp_path)[0]["id"] == ids[1]
    monkeypatch.setattr(fact_sheet, "needs_research", lambda t, deep=False: True)
    assert control.next_made(db, tmp_path) == (None, None)


def test_pictures_that_wait_for_your_look_have_their_button(db, monkeypatch, tmp_path):
    sets(monkeypatch, db, ready=(0,), APPROVE=(3,))
    monkeypatch.setattr(
        control,
        "search_steps",
        lambda topics, a=None: {
            t["id"]: ((topic_intake.YOU if t["id"] == db.list_all_topics()[3]["id"] else topic_intake.SEARCH), None)
            for t in topics
        },
    )
    control.intakes(db, db.list_all_topics(), assets_dir=tmp_path)
    look = {b["text"]: b["callback_data"] for b in flat(control.dashboard_text_and_buttons(db, assets_dir=tmp_path)[1])}
    assert look["🖼 See Place 4"] == "v2.pics:" + topic_ref(db.list_all_topics()[3]["id"])
    states, topics = control.intakes(db, db.list_all_topics(), assets_dir=tmp_path), db.list_all_topics()
    waiting = queue_page.waits(db, topics, states, {topics[3]["id"]: "on hold"}, tmp_path)
    assert topics[3]["id"] not in waiting and queue_page.look_button(topics, waiting) is None


def test_home_is_short_what_needs_you_and_the_next_post_first(db, live, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    daily(db)
    sets(monkeypatch, db, ready=(0, 1))
    a_review(db, 5)
    for n in (6, 7, 8):
        book(db, n, n - 5)
    control.intakes(db, db.list_all_topics(), assets_dir=tmp_path)
    text, _ = control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    lines = [x for x in text.split("\n") if x]
    assert lines[1] == "🎬 <b>1 review needs you</b>" and lines[2].startswith("🗓 Next post: ") and len(lines) <= 7
    assert not any(word in text for word in ("Nothing is being made", "Tonight", "EST", "EDT"))


def test_a_list_line_says_its_kind_and_the_list_begins_at_one(db):
    for n, name in enumerate(("Library of Shells", "Bridge of Nine Arches", "Ice Cellar of Port Amsel", "Red Canal")):
        notes.post(db, notes.NEEDS, f"fail:r{n}", "Production failed", "x", emoji="❌", subject=name)
    text, rows = notes.render(db)
    lines = notes.plain(text).split("Also waiting\n")[1].split("\n")
    assert [x[:3] for x in lines] == ["1. ", "2. ", "3. "] and all(x.endswith(" · failed") for x in lines)
    assert ["1", "2", "3"] in [[b["text"] for b in row] for row in rows]
    assert all(notes.tg_len(x) <= notes.LIST_LINE for x in lines) and "of ·" not in text


def test_one_review_says_its_deadline_once(db):
    a_review(db, 0)
    with db._conn() as c:
        c.execute("UPDATE approvals SET expires_at = ?", (time.time() + 8 * 3600,))
    notice_conditions.sync(db)
    text = notes.plain(notes.render(db)[0])
    assert text.count("closes ") == 1 and "Decide by" not in text


def test_a_clip_or_an_unused_service_never_needs_you_even_when_no_other_stands_in(monkeypatch):
    monkeypatch.setattr(provider_status, "used", lambda p: p in ("kling", "gemini-billed"))
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "gemini")
    shut = {"kling": {}, "gemini-billed": {}, "openai": {}}
    assert [p for p in shut if provider_status.matters(p, shut)] == ["gemini-billed"]


@pytest.fixture
def bench(db, monkeypatch):
    """The bot on a stand-in chat, with its pinned card and Home drawn."""
    import pathlib
    import sys

    monkeypatch.setattr(sys, "path", [str(pathlib.Path("docs/reviews/rc93-review-2026-12").resolve()), *sys.path])
    from chat import Bench, Chat

    from src import telegram_bot
    from src.bot_identity import DEVELOPMENT_BOT_ID

    monkeypatch.setattr(telegram_bot, "_post", telegram_bot._post)  # Bench replaces it: put back after the test
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    b = Bench(db.db_path, Chat(), DEVELOPMENT_BOT_ID)
    b.db.set_setting("layout-migrated", "1")
    b.bot.layout.repost.sleep = lambda s: None
    b.bot.next_run_func = lambda: None
    assert b.bot.layout.take() and b.bot.layout.started()
    for _ in range(3):
        b.bot.layout.tick(force=True)
    b.bot.show_dashboard()
    b.home = lambda: int(b.db.get_setting("telegram_dashboard_id"))
    b.text = lambda: b.chat.messages[b.home()]["text"]
    return b


def test_a_page_opened_while_home_is_built_is_not_drawn_over(bench, monkeypatch):
    build = bench.bot._home_again

    def slow(shown):
        built = build(shown)
        bench.tap("qrefresh:", bench.home())  # the operator is quicker than the redraw
        return built

    monkeypatch.setattr(bench.bot, "_home_again", slow)
    a_review(bench.db, 0)
    bench.bot.draw_reviews_dashboard(time.time() + 100)
    assert "<b>Queue</b>" in bench.text()


def test_the_card_follows_a_review_within_seconds(bench, monkeypatch):
    from src import telegram_layout

    layout, now = bench.bot.layout, [time.time() + 1000]
    monkeypatch.setattr(layout, "clock", lambda: now[0])
    layout.tick(force=True)
    a_review(bench.db, 0)
    now[0] += telegram_layout.REVIEWS_SECONDS + 1  # far less than SYNC_SECONDS
    layout.tick()
    assert notes.open_item(bench.db, notes.REVIEWS_KEY)


def test_resumed_leaves_when_a_pause_comes_from_elsewhere(bench):
    bench.tap("cpause:", bench.home())
    assert not bench.db.get_setting("scheduler_paused") == "true"
    bench.tap("cpause:all", bench.home())
    bench.tap("cresume:", bench.home())
    assert "Resumed" in bench.text()
    bench.db.set_setting("scheduler_paused", "true")
    bench.bot.draw_reviews_dashboard()
    assert "Resumed" not in bench.text() and "Paused." in bench.text()


def test_a_new_review_does_not_wait_for_the_pictures_to_be_counted(bench, monkeypatch):
    monkeypatch.setattr(control, "intakes", lambda *a, **k: None)
    bench.bot.show_dashboard(*control.dashboard_text_and_buttons(bench.db))
    assert control.COUNTING_POOLS in bench.text()
    a_review(bench.db, 0)
    bench.bot.draw_reviews_dashboard(time.time() + 100)
    assert "1 review" in bench.text()


def test_reviews_can_be_reached_by_buttons_when_none_waits(bench):
    bench.tap("cstat:", bench.home())
    assert "creviews:" in codes(bench.chat.rows(bench.home()))


# ------------------------------------------------------------------ a start needs a page that stood still
SLOW = 20  # the rule's 1.5 seconds and every rest are this much longer here: a busy computer draws slower than that


@pytest.fixture
def still(bench, monkeypatch):
    """The bot with production's rule, every start and post recorded instead of done; `rest`: the pages stood still."""
    monkeypatch.setattr(telegram_ui, "START_STILL_SECONDS", SLOW * 1.5)
    monkeypatch.setattr(control, "render_blocker", lambda *a, **k: "")
    sets(monkeypatch, bench.db, ready=(0, 1))
    control.intakes(bench.db, [t for t in bench.db.list_all_topics() if t["status"] == "queued"])
    bench.started = []
    real = control.make_command_handler(
        bench.db, lambda: None, lambda *a, extra=None, **k: bench.started.append(extra) or "Started."
    )
    bench.asked = []

    def handler(command, args):
        bench.asked.append(command)
        return "Done." if command in telegram_ui.STARTS - {"qrender", "v2.make"} else real(command, args)

    bench.handler = bench.bot.command_handler = handler

    def rest(seconds=1.6):
        seconds *= SLOW
        bench.bot._drawn_at = {k: at - seconds for k, at in bench.bot._drawn_at.items()}
        moved = float(bench.db.get_setting("review-chat-moved") or 0)
        bench.db.set_setting("review-chat-moved", repr(moved - seconds))

    bench.rest = rest
    return bench


def test_a_double_tap_on_move_to_the_front_starts_nothing(still):
    """The review's own case: the second tap landed on "Make ... now" of another topic."""
    other = topic_ref(still.db.list_all_topics()[4]["id"])
    for page in ("qrefresh:", f"v2.topic:{other}", f"v2.front:{other}"):
        still.rest()  # rc102: Move to the front decides, so it waits too
        still.tap(page, still.home())
    make = next(d for d in codes(still.chat.rows(still.home())) if d.startswith("qrender"))
    assert still.tap(make, still.home()) == telegram_ui.JUST_MOVED
    assert not still.started and "qrender" not in still.asked and make in codes(still.chat.rows(still.home()))
    still.rest()
    still.tap(make, still.home())
    assert len(still.started) == 1


def test_on_every_page_a_start_waits_for_the_page_to_stand_still(still):
    db, ref = still.db, topic_ref(still.db.list_all_topics()[0]["id"])
    run = a_review(db, 5)
    db.update_run(run, "failed", error="It stopped.", master_video_path="x/master.mp4")
    pages = [
        "cdash:",
        "qrefresh:",
        f"v2.topic:{ref}",
        "cstat:",
        "cresume:",
        f"v2.out:{ref}",
        f"v2.back:{ref}",
        "qpage:0",
    ]
    pages += ["chistory:", f"chist:{db.run_key(run)}", "creviews:", "cposts:"]
    seen = set()
    for page in pages:
        still.rest()
        still.tap(page, still.home())
        for data in [d for d in codes(still.chat.rows(still.home())) if d.partition(":")[0] in telegram_ui.STARTS]:
            seen.add((page.partition(":")[0], data.partition(":")[0]))
            before = list(still.asked)
            assert still.tap(data, still.home()) == telegram_ui.JUST_MOVED, (page, data)
            assert still.asked == before and not still.started, (page, data)
    assert {("cdash", "qrender"), ("qrefresh", "qrender"), ("v2.topic", "v2.make"), ("v2.back", "qrender")} <= seen


@pytest.mark.parametrize("code", sorted(telegram_ui.STARTS))
def test_each_button_that_starts_or_posts_is_held_back_and_then_counts(still, code):
    still.tap("qrefresh:", still.home())
    assert still.tap(f"{code}:1:x", still.home()) == telegram_ui.JUST_MOVED and code not in still.asked
    still.rest(1.0)
    still.tap(f"{code}:1:x", still.home())
    assert code not in still.asked  # one second is too early
    still.rest(0.6)
    still.tap(f"{code}:1:x", still.home())
    assert code in still.asked


def test_the_pinned_cards_own_start_is_held_back_too_and_other_taps_never_are(still):
    db = still.db
    db.create_run("run_p", db.list_all_topics()[3]["id"])
    db.update_run("run_p", "failed", error="x")
    item = notes.post(db, notes.NEEDS, "fail:run_p", "Production failed", "x", run="run_p",
                      actions=[{"text": "Re-render", "callback_data": f"rerender:{db.run_key('run_p')}"}])  # fmt: skip
    card = int(db.get_telegram_card("layout:notifications")["message_id"])
    notes.set_view(db, 1, item["id"])
    still.bot.layout.tick(force=True)
    again = next(
        d for d in codes(still.chat.rows(card)) if d.startswith(f"n:{item['id']}:") and len(d.split(":")[2]) == 6
    )
    assert still.tap(again, card) == telegram_ui.JUST_MOVED and "rerender" not in still.asked
    # rc103: Dismiss too, as the next message takes its place; what only shows something acts at once
    assert still.tap(f"n:{item['id']}:x", card) == telegram_ui.JUST_MOVED
    assert notes.get(db, item["id"])["state"] == notes.OPEN
    assert still.tap(f"n:{item['id']}", card) != telegram_ui.JUST_MOVED


def test_an_edit_that_changed_nothing_and_an_old_time_hold_nothing_back(still):
    still.tap("qrefresh:", still.home())
    still.rest()
    still.bot._drew("editMessageText", {"message_id": still.home()}, {"message_not_modified": True})
    tap = {"data": "qrender:x", "message": {"message_id": still.home()}, "_received": time.time()}
    assert not still.bot._just_moved(tap)
    still.bot._drawn_at[still.home()] = time.time() + 3600  # written before the clock was set back
    assert not still.bot._just_moved(tap)
    still.bot._drew("editMessageText", {"message_id": still.home()}, {})
    assert still.bot._just_moved({**tap, "_received": time.time()})


def test_every_action_that_can_post_is_named_a_start_or_not():
    """A new action of the coordinator is sorted here on purpose: does its tap start a run or send something?"""
    import pathlib

    text = pathlib.Path("main.py").read_text(encoding="utf-8")
    blocks = re.findall(r"run_actions=\{(.*?)\n?\s*\},?\s*\n", text, re.S)
    actions = {k for block in blocks for k in re.findall(r'"([a-z0-9.]+)":', block)}
    records = {"pubok", "pubno", "resend", "cancelpost", "npqueue", "rpok", "rpno", "carexpire"}
    records |= {"v2.reelhistory"}  # one read of an unconfirmed Reel, no decision or upload
    records |= {"edit", "shfind", "shlive", "shundo", "carpreview"}  # a form, a look, your answer, its Undo, a preview
    records |= {"slidefix"}  # the pages of a correction; its one start is a button of its own: v2.slideuse
    assert "v2.slideuse" in telegram_ui.STARTS
    assert len(actions) > 15 and actions - telegram_ui.STARTS <= records, actions - telegram_ui.STARTS - records
    assert telegram_ui.STARTS <= telegram_ui.BUTTONS


HARD = {
    "Girl with a Pearl Earring": "Pearl Earring now",
    "Zhang Heng's Earthquake Detector (AD 132)": "Earthquake Detector",
    "Jefferson's Giant Claw": "Giant Claw now",
    "The Unsolved Voynich Manuscript": "Voynich Manuscript",
    "The Baltic Sea Anomaly": "Baltic Sea Anomaly",
    "Operation Acoustic Kitty": "Acoustic Kitty now",
    "The Mystery of Roman Self-Healing Concrete": "Self-Healing Concrete",
    "The Unicorn Throne of Denmark": "Unicorn Throne now",
    "The Underground City of Derinkuyu": "Derinkuyu now",
    "Mary Anning and the Seashells": "Mary Anning now",
    "The Liberty Bell: The Crack": "Liberty Bell now",
    "The Woman Who Is Not Sappho": "the next one now",
    "Natural and Cultural Heritage of the Ohrid region": "Ohrid region now",
}


def test_a_name_on_a_button_is_whole_words_that_name_the_thing():
    import pathlib

    for title, said in HARD.items():
        assert queue_page.make_words("🎬 Make", {"id": "x", "title": title}) == f"🎬 Make {said}"
    bank = json.loads(pathlib.Path("data/topics/topic_bank.json").read_text(encoding="utf-8"))["topics"]
    made = [queue_page.make_words("🎬 Make", t) for t in bank]
    assert len(set(made)) == len(made) > 80
    for topic, words in zip(bank, made, strict=True):
        name = words.removeprefix("🎬 Make ").removesuffix(" now")
        assert len(words) <= telegram_ui.BUTTON_LIMIT
        if name == "the next one":  # no part of its title names it: said so (tests/test_rc94_walk.py)
            continue
        assert set(re.findall(r"[^\s,]+", name)) <= set(re.findall(r"[^\s,:]+", topic["title"].replace("’", "'"))), (
            words
        )
        assert name.split()[-1].casefold() not in queue_page.SMALL and not name.endswith("'s"), words
        assert name.split()[0].casefold() not in queue_page.SMALL, words


def test_nothing_needs_you_never_stands_over_pictures_for_your_look(db):
    notes.set_checks(db, True)
    assert home_page.needs(db) == "✅ Nothing needs you"
    assert home_page.needs(db, 1) == "✅ Nothing urgent. 1 set waits for your look"
    assert home_page.needs(db, 3) == "✅ Nothing urgent. 3 sets wait for your look"
    a_review(db, 0)
    assert "urgent" not in home_page.needs(db, 1)
