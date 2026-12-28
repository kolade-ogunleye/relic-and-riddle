"""What the first walk through the new pages found on the development bot (26 December): what a topic waits for is one
answer on Home, Queue and Pictures; a name on a button names the thing; every page answers to its own name; a page that
takes a moment says only "Working"; one count of the ready topics; one line for a fault that came several times."""

import re
import threading
import time

import pytest

from src import config, control, ideas, notifications as notes, queue_page, status_page, telegram_ui, topic_intake
from src.telegram_commands import ALIASES, menu
from src.telegram_images import topic_ref
from tests import test_rc93_look as look93
from tests.test_rc93_look import codes, daily, failed, flat, sets

bench, clean_chat, db = look93.bench, look93.clean_chat, look93.db  # its fixtures


@pytest.fixture
def desk(db, monkeypatch, tmp_path):
    """Twelve topics: 1 is ready, 2 to 4 have enough pictures nobody approved, 5 needs its page, 6 too few, 7 a fact, 8
    is ready and on hold, the others were never looked for."""
    sets(monkeypatch, db, ready=(0, 7), APPROVE=(1, 2, 3), IDENTITY=(4,), SHORT=(5,), FACTS=(6,))
    kinds = {t["id"]: topic_intake.pictures(t["id"]).kind for t in db.list_all_topics()}
    lines = {topic_intake.IN: (0, "✅ 12 in use"), topic_intake.APPROVE: (1, "look through 17")}
    monkeypatch.setattr(control, "picture_line", lambda folder, t, hold="": lines.get(kinds[t["id"]], (2, "none yet")))
    held = {db.list_all_topics()[7]["id"]: "its review waits"}
    monkeypatch.setattr(type(db), "topic_holds", lambda self, lasting=False: held)

    def page(command, args=""):
        handler = control.make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=tmp_path)
        text, rows = handler(command, args)
        return re.sub(r"</?[bi]>", "", text), rows

    page.home = lambda: control.dashboard_text_and_buttons(db, assets_dir=tmp_path)
    return page


def test_home_queue_and_pictures_say_the_same_of_what_waits(db, desk):
    said = "1 topic is ready, 1 on hold, 10 wait: 5 for pictures, 1 for facts, 3 for your look, 1 for a Wikipedia page"
    home, rows = desk.home()
    assert said in re.sub(r"</?b>", "", home) and said in desk("qrefresh")[0]
    assert {"text": "🖼 Pictures for your look", "callback_data": "cimages:"} in [
        {k: b[k] for k in ("text", "callback_data")} for b in flat(rows)
    ]
    text, rows = desk("cimages")
    assert "4 wait for you · page 1 of 2" in text
    first, rest = text.split("Too few pictures yet")
    assert "For you" in first and first.count("look through 17") == 3 and "which Wikipedia page is it?" in first
    assert "look through" not in rest and "none yet" not in first
    assert [b["text"] for b in rows[0]] == ["2", "3", "4", "5"]
    second = desk("cimages", "1")[0]
    assert "For you" not in second and "On hold" not in second  # the one on hold has its pictures


def test_a_night_that_looks_by_itself_leaves_nothing_of_it_to_you(db, desk, monkeypatch):
    daily(db)
    home, rows = desk.home()
    assert "3 for tonight's look, 1 for a Wikipedia page" in home and "your look" not in home
    ref = topic_ref(db.list_all_topics()[4]["id"])
    assert f"v2.pics:{ref}" in codes(rows) and "📖 Page for Place 5" in [b["text"] for b in flat(rows)]
    text = desk("cimages")[0]
    assert text.index("For you") < text.index("The bot looks tonight") < text.index("Too few pictures yet")
    assert "1 waits for you" in text and "tonight's look" in desk("qrefresh")[0]
    # a set you decided on is yours, night or not
    monkeypatch.setattr(
        control, "search_steps", lambda topics, a=None: {t["id"]: (topic_intake.YOU, None) for t in topics}
    )
    assert "3 for your look" in desk.home()[0]


def test_a_topics_page_says_what_helps_it(db, desk, monkeypatch):
    refs = [topic_ref(t["id"]) for t in db.list_all_topics()]
    assert "Look through its pictures and approve them." in desk("v2.topic", refs[1])[0]
    assert "Name its Wikipedia page" in desk("v2.topic", refs[4])[0]
    assert "joins the ready ones by itself" in desk("v2.topic", refs[5])[0]
    monkeypatch.setattr(
        control, "search_steps", lambda topics, a=None: {t["id"]: (topic_intake.YOU, None) for t in topics}
    )
    assert "the nights leave it alone" in desk("v2.topic", refs[5])[0]
    daily(db)
    monkeypatch.setattr(
        control, "search_steps", lambda topics, a=None: {t["id"]: (topic_intake.LOOK, None) for t in topics}
    )
    assert "Tonight the bot looks through them by itself." in desk("v2.topic", refs[1])[0]


def test_one_count_of_the_ready_topics_everywhere(db, desk, monkeypatch):
    from src import cadence, notice_conditions

    everyone = {t["id"]: "on hold" for t in db.list_all_topics()[:8]}
    for held, count in (({db.list_all_topics()[7]["id"]: "x"}, 1), (everyone, 0)):
        monkeypatch.setattr(type(db), "topic_holds", lambda self, lasting=False, held=held: held)
        words = "1 topic is ready" if count else "No topic is ready"
        assert words in re.sub(r"</?b>", "", desk.home()[0]) and words in desk("qrefresh")[0]
        assert cadence.ready_topics(db)[0] == count
        assert f"{count} topic{' is' if count else 's are'} ready in the queue" in ideas.home(db)[0]
        assert f"Topics · {count} ready" in desk("v2.figures")[0]
        notice_conditions.sync(db)
        body = notes.open_item(db, "cond:low-queue")["body"]
        assert ("Only 1 topic is ready" if count else "No topic is ready") in body


@pytest.mark.parametrize(
    "title, room, said",
    [
        ("Natural and Cultural Heritage of the Ohrid region", 22, "Ohrid region"),
        ("Historic and Architectural Complex", 22, "Architectural Complex"),
        ("Ancient and Primeval Beech Forests of the Carpathians", 12, "Carpathians"),
        ("The Woman Who Is Not Sappho", 20, ""),
        ("Zhang Heng's Earthquake Detector", 16, ""),
        ("Florida's Fountain of Youth", 16, ""),
        ("Mary Anning and the Seashells", 22, "Mary Anning"),
        ("Joyeuse, the Sword of Charlemagne", 22, "Joyeuse"),
    ],
)
def test_a_button_names_the_thing_or_nothing(title, room, said):
    assert queue_page.on_button({"id": "x", "title": title}, room) == said


def test_without_a_name_the_button_says_so_plainly():
    topic = {"id": "x", "title": "Supercalifragilistic Expialidocious"}
    assert queue_page.make_words("🎬 Make", topic) == "🎬 Make the next one now"
    assert queue_page.look_button([topic], {"x": queue_page.LOOK})["text"] == "🖼 See the pictures"
    assert queue_page.look_button([topic], {"x": queue_page.PAGE_})["text"] == "📖 Page for its pictures"


def test_every_page_answers_to_the_name_it_carries(bench):
    """/posting was unknown although the page is called Posting: each page's button, typed by its word."""
    public = {entry["command"] for entry in menu()} | set(ALIASES)
    pages = {"cdash:": "home"}
    for page in ("cdash:", "cstat:", "cposts:", "qrefresh:"):
        bench.tap(page, bench.home())
        for b in flat(bench.chat.rows(bench.home())):
            code, _, args = b["callback_data"].partition(":")
            if code in telegram_ui.SCREENS and not args and code not in ("cdash", "chelp"):
                pages[b["callback_data"]] = telegram_ui.SCREENS[code][1].casefold().split()[-1]
    assert {
        "posting",
        "pictures",
        "queue",
        "status",
        "ideas",
        "reviews",
        "history",
        "storage",
        "figures",
        "week",
    } <= set(pages.values())
    names = {"overview": "audience", "accounts": "accounts", "itself": "autopilot"}
    unknown = [w for w in pages.values() if names.get(w, w) not in public]
    assert not unknown
    handler = control.make_command_handler(bench.db, lambda: None, lambda *a, **k: "")
    for name in ALIASES:
        if ALIASES[name] != "dashboard":  # the bot draws that one itself
            reply = handler(name, "")
            assert "Unknown command" not in (reply[0] if isinstance(reply, tuple) else reply), name
    assert "progress" in public


def test_status_never_waits_long_for_the_voice_services(db, monkeypatch):
    monkeypatch.setattr(status_page, "VOICE_PATIENCE", 0.05)
    monkeypatch.setattr(control, "quota_lines", lambda q: ["🚨 no voice"] if q == "low" else [])
    gate, asked = threading.Event(), []

    def fetch():
        asked.append(1)
        gate.wait(20)
        return "low"

    handler = control.make_command_handler(db, lambda: None, lambda *a, **k: "", voice_quota=fetch)
    began = time.monotonic()
    text = handler("cstat", "")[0]
    assert time.monotonic() - began < 10 and "⏳ Voice: being asked" in text and "no fault known" not in text
    assert "▫️ No fault known so far" in text and "All in order" not in text
    gate.set()
    status_page._asking[fetch].join(20)
    assert "🚨 no voice" in handler("cstat", "")[0] and "🚨 no voice" in handler("cstat", "")[0] and len(asked) == 1
    at, lines = status_page._said[fetch]
    status_page._said[fetch] = (at - status_page.VOICE_FRESH - 1, lines)
    assert status_page.voice(fetch) == ["🚨 no voice"]  # the last answer, while it asks again
    status_page._asking[fetch].join(20)
    assert len(asked) == 2


def test_a_page_that_takes_a_moment_is_no_job_to_cancel(bench, monkeypatch):
    seen = []
    draw = bench.bot.update_navigation_target

    def noted(target, text, rows):
        seen.append((text, codes(rows)))
        return draw(target, text, rows)

    monkeypatch.setattr(bench.bot, "update_navigation_target", noted)
    from src.telegram_bot import QUIET_PAGES

    assert {"cstat", "v2.figures", "caccounts", "cmusic", "ccov"} <= QUIET_PAGES
    for page in ("cstat", "v2.figures"):
        seen.clear()
        bench.tap(f"{page}:", bench.home())
        for _ in range(200):
            if len(seen) > 1:
                break
            time.sleep(0.05)
        assert seen[0][0] == "⏳ <b>Working…</b>" and not any(c.startswith("jobcancel") for c in seen[0][1]), page
        assert telegram_ui.SCREENS[page][1] in seen[-1][0]
    seen.clear()  # typed, too: /status, on the page where its answer comes
    target = (bench.home(), False, bench.bot._panel_revisions.get(bench.home(), 0))
    done = bench.bot.start_operator_job("Status", lambda: ("📊 Status", []), resource="status:", navigation=target)
    for _ in range(200):
        if done is None or len(seen) > 1:
            break
        time.sleep(0.05)
    assert not any(c.startswith("jobcancel") for _, rows in seen for c in rows)


def test_the_same_fault_of_the_same_thing_is_one_line_with_its_count(db, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    for n in range(3):
        failed(db, key=f"fail:r{n}")
    notes.post(db, notes.NEEDS, "fail:other", "Production failed", "x", subject="A tower")
    lines = [x for x in control.wrong_lines(db) if "Production failed" in x]
    assert sorted(x.endswith("×3") for x in lines) == [False, True] and "A bridge ×3" in "".join(lines)


@pytest.fixture
def one_sensitive_reel(db, monkeypatch):
    """Twelve ready topics, ten of them sensitive; a sensitive one has the next Reel, so the other nine wait for a clear
    day. Topic 11 waits for its review and 12 is on an editorial hold: these two are held for good."""
    import json
    from datetime import UTC, datetime, timedelta

    from src import post_schedule

    monkeypatch.setattr(config, "POST_SCHEDULING", True)
    sets(monkeypatch, db, ready=range(12))
    topics = db.list_all_topics()
    with db._conn() as conn:
        for n, t in enumerate(topics):
            editorial = {
                "sensitivity": ["war"] if n < 10 else [],
                **({"hold": "a source is missing"} if n == 11 else {}),
            }
            conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?", (json.dumps(editorial), t["id"]))
    db.create_run("run_s", topics[0]["id"])
    db.update_run("run_s", "scheduled")
    db.record_topic_status(topics[0]["id"], "scheduled", run_id="run_s")
    day = datetime.now(post_schedule.tz()).date() + timedelta(days=1)
    db.add_scheduled_post("run_s", "reel", post_schedule.reel_time(day).astimezone(UTC).isoformat(), [])
    db.create_run("run_r", topics[10]["id"])
    db.update_run("run_r", "pending_approval")
    db.record_approval("run_r", topics[10]["id"], 1)
    held = db.topic_holds()
    assert len(held) == 11 and set(db.topic_holds(lasting=True)) == {topics[10]["id"], topics[11]["id"]}
    return db


def test_one_booked_sensitive_reel_does_not_end_two_a_day(one_sensitive_reel, monkeypatch):
    import json

    from src import cadence

    db, said = one_sensitive_reel, []
    monkeypatch.setattr(cadence, "ONE_UNDER", 9)
    db.set_setting(cadence.STATE, json.dumps({"allowed": 2, "two": True, "since": "2026-12-01T00:00:00+00:00"}))
    assert cadence.ready_topics(db)[0] == cadence.spaced_topics(db) == 9
    cadence.check(db, lambda text, **k: said.append(text) or True)
    assert cadence.two(db) and not said
    assert "wait for a clear day" in cadence.screen(db)[0]
    monkeypatch.setattr(cadence, "ONE_UNDER", 10)  # a real shortage still ends it, and says how many of them wait
    cadence.check(db, lambda text, **k: said.append(text) or True)
    assert not cadence.two(db) and "9 topics are ready (9 of them wait for a clear day)" in said[0]


def test_one_booked_sensitive_reel_buys_no_ideas_and_ideas_says_why(one_sensitive_reel, monkeypatch):
    from src import cadence, idea_pool

    db, taken = one_sensitive_reel, []
    monkeypatch.setattr(idea_pool, "wanted_ready", lambda db: 9)
    monkeypatch.setattr(idea_pool, "ready", lambda db, **k: taken.append(1) or [])
    monkeypatch.setattr(idea_pool, "auto", lambda db: True)
    monkeypatch.setattr("src.topic_proposer.BANK", db.topic_bank_file)  # its lock: never the checkout's own folder
    assert idea_pool.wanted_ready(db) - cadence.ready_topics(db)[0] == 0  # what fill() adds
    assert idea_pool.fill(db, lambda *a, **k: True) == []
    page = ideas.home(db)[0]
    assert "0 topics are ready in the queue, 9 more wait for a clear day between sensitive ones" in page
    assert "Under 9 with those, the best ideas join" in page
    home = re.sub(r"</?b>", "", control.dashboard_text_and_buttons(db)[0])
    assert "No topic is ready, 11 on hold" in home  # what can be made now
