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
    assert [
        b["text"]
        for b in flat(rows + pinned)
        if re.search(r"\d", b["text"]) and "Make" not in b["text"] and "Try" not in b["text"]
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
        "📋 <b>2 topics are ready</b>, 10 wait: 8 for pictures, 1 for facts, 1 for your look",
        "🌙 The next night works on up to 9 of them",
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
    assert "🎬 Make #5 now" in [b["text"] for b in flat(rows)]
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

    topic = db.list_all_topics()[n]["id"]
    run_id = f"run_b{n}"
    if not db.get_run(run_id):
        db.create_run(run_id, topic)
        db.update_run(run_id, "scheduled", script_payload={"title": f"Booked {n}"})
    day = datetime.now(post_schedule.tz()).date() + timedelta(days=days)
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
    said = html.escape(home_page.moment(slot))
    home, posting = "\n".join(home_page.posts(db)), posting_page.panel(db)[0]
    assert (
        f"Next post: <b>{said}</b>" in home and "booked after its Undo time" in home and "No Reel is booked" not in home
    )
    assert "Booked after the Undo time" in posting and said in posting and f"free time: <b>{said}" not in posting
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
