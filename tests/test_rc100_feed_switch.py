"""rc100: Facebook text posts and photo cards are switched on and off in the bot (src/feed_switch.py), on The week. The
stored choice wins over FB_TEXT_POSTS / FB_PHOTO_CARDS, which stay the starting values; it is read at each use."""
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src import config, control, fb_photo_card, fb_text_post as ft, feed_switch, posting_view, telegram_ui
from src.telegram_commands import normalise_command
from tests import test_rc93_look as look93

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)   # a Wednesday


@pytest.fixture
def desk(db, monkeypatch):
    # one zone for both, whatever this machine or CI is set to; two zones: test_your_own_time_comes_first
    monkeypatch.setattr(config, "TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "FB_TEXT_POSTS", False)
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", False)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1", "fri:F2"])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    monkeypatch.setattr(config, "FB_PHOTO_CARD_DAYS", ["sat", "sun"])
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monkeypatch.setattr(feed_switch, "_here", True)   # the daemon's own bot: it writes the drafts (rc104)
    db.handle = control.make_command_handler(db, lambda: None, lambda *a: "")
    return db


def _codes(rows):
    return [b["callback_data"] for row in rows for b in row]


def _audit(db):
    return [r["payload"] for r in db.list_audit_logs(50) if r["action"] == "setting"]


def test_nothing_changes_at_install_and_then_the_stored_choice_wins(desk, monkeypatch):
    assert not feed_switch.on(desk, "text") and not feed_switch.on(desk, "photo")
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)
    assert feed_switch.on(desk, "text") and not feed_switch.on(desk, "photo")   # the starting value, nothing chosen
    desk.handle("v2.feedoff", "text")
    assert not feed_switch.on(desk, "text")                    # chosen: it wins over the setting
    monkeypatch.setattr(config, "FB_TEXT_POSTS", False)
    desk.handle("v2.feedon", "text")
    assert feed_switch.on(desk, "text") and not feed_switch.on(desk, "photo")
    desk.set_setting(feed_switch.STATE + "text", "?")
    assert not feed_switch.on(desk, "text")                    # unreadable: the starting value


def test_the_week_shows_both_switches_and_turning_on_asks_once_more(desk):
    text, rows = desk.handle("cslots", "")
    labels = [b["text"] for row in rows for b in row]
    assert "📝 Text posts: off" in labels and "🏞 Photo cards: off" in labels
    text, rows = desk.handle("v2.feed", "text")
    assert "Text posts: off" in text and "Mon “The Detail”, Fri “Myth vs evidence”" in text and "The next one: " in text
    assert "v2.feedask:text" in _codes(rows) and "v2.feed:photo" in _codes(rows)
    text, rows = desk.handle("v2.feedask", "text")
    assert "Turn text posts on?" in text and "Nothing posts by itself" in text
    assert not feed_switch.on(desk, "text") and not _audit(desk)      # asking changes nothing
    text, rows = desk.handle("v2.feedon", "text")
    assert "Turned on" in text and "v2.feedoff:text" in _codes(rows) and feed_switch.on(desk, "text")
    assert "📝 Text posts: on" in [b["text"] for row in desk.handle("cslots", "")[1] for b in row]
    assert "📝 Text post 09:00" in posting_view.slots_screen(desk, now=NOW)[0]   # its slots are on The week at once
    desk.handle("v2.feedon", "text")
    assert "Already on" in desk.handle("v2.feedask", "text")[0]
    desk.handle("v2.feedoff", "text")
    assert "Already off" in desk.handle("v2.feedoff", "text")[0]
    assert _audit(desk) == ["Facebook text posts: off", "Facebook text posts: on"]   # each change once


def test_your_own_time_comes_first(desk, monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    slot = datetime(2026, 12, 11, 14, 0, tzinfo=UTC)
    monkeypatch.setattr(feed_switch, "_next_slot", lambda db: slot)
    text = desk.handle("v2.feed", "text")[0]
    assert "The next one: Fri 11 Dec 0" in text
    assert text.index("Fri 11 Dec 0") < text.index("09:00 EST audience")
    desk.handle("v2.feedon", "text")
    assert " (09:00 EST)" in posting_view.slots_screen(desk, now=NOW)[0].split("📝 Text post ")[1].split("·")[0]


def test_turning_off_says_what_becomes_of_the_approved_posts_and_drafts(desk):
    desk.handle("v2.feedon", "text")
    desk.create_run("r1", desk.list_all_topics()[0]["id"])
    desk.add_scheduled_post("r1", "fb_text", "2026-12-11T14:00:00+00:00", [])
    desk.add_scheduled_post("r1", "fb_photo", "2026-12-12T17:00:00+00:00", [])
    desk.add_scheduled_post("r1", "fb_text", "2026-12-14T14:00:00+00:00", [], status=ft.DRAFT)
    text, _ = desk.handle("v2.feedoff", "text")
    assert "1 approved text post stays booked and will post" in text and "11 Dec" in text
    assert "⏹ Cancel text post" in text and "1 draft waits for your review" in text
    assert len(desk.list_scheduled_posts(("pending",))) == 2    # nothing was cancelled
    assert "1 approved photo card stays booked" in desk.handle("v2.feedoff", "photo")[0]


def test_a_kind_without_a_free_day_is_not_switched_on_and_says_why(desk, monkeypatch):
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", None)   # carousels go to Facebook on all seven days
    for command in ("v2.feedask", "v2.feedon"):
        for kind in feed_switch.KINDS:
            text, rows = desk.handle(command, kind)
            assert "Not turned on" in text and "the carousel goes to Facebook then" in text, (command, kind)
            assert "goes to Instagram only" in text and not feed_switch.on(desk, kind)
            assert f"v2.feedon:{kind}" not in _codes(rows)
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["tue"])
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["sat:F1", "sun:F1"])
    desk.handle("v2.feedon", "text")
    assert "a text post goes out then" in desk.handle("v2.feedon", "photo")[0] and not feed_switch.on(desk, "photo")
    desk.handle("v2.feedoff", "text")
    desk.handle("v2.feedon", "photo")
    assert feed_switch.on(desk, "photo") and fb_photo_card.slot_days(desk) == ["sat", "sun"]
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "9 o'clock")
    assert "cannot be read" in desk.handle("v2.feedon", "text")[0] and not feed_switch.on(desk, "text")


def test_both_kinds_off_never_stands_in_the_way_of_turning_one_on(desk, monkeypatch):
    """Carousels on all seven days, Facebook's narrowed to three: the other days are free the moment a kind is on, even
    where the narrowing itself holds only while one is (the gallery's post_schedule.carousel_platforms(day, feed))."""
    from src import post_schedule
    assert not feed_switch.on(desk, "text") and not feed_switch.on(desk, "photo")
    for kind in feed_switch.KINDS:
        assert feed_switch.no_day(desk, kind) == ""
        assert f"v2.feedon:{kind}" in _codes(desk.handle("v2.feedask", kind)[1])
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1", "sun:F1"])
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["sun"])
    free = {k: feed_switch.free_days(desk, k) for k in feed_switch.KINDS}
    monkeypatch.setattr(feed_switch, "free_days", lambda db, kind: free[kind])
    monkeypatch.setattr(post_schedule, "carousel_platforms", lambda day, feed=None: ("instagram", "facebook"))
    assert feed_switch.taken_words(desk, "text") == "Sun: not used, the carousel goes to Facebook then"
    desk.handle("v2.feedon", "photo")
    desk.handle("v2.feedon", "text")
    assert feed_switch.on(desk, "photo") and feed_switch.on(desk, "text")


def test_the_planner_reads_the_switch_at_each_pass(desk, monkeypatch):
    asked = []
    monkeypatch.setattr(ft, "offers", lambda db, now, end: asked.append("text") or [])
    monkeypatch.setattr(fb_photo_card, "offers", lambda db, now, end: asked.append("photo") or [])
    ft.plan_drafts(desk, NOW)
    fb_photo_card.plan_drafts(desk, NOW)
    assert asked == []
    desk.handle("v2.feedon", "text")
    ft.plan_drafts(desk, NOW)
    fb_photo_card.plan_drafts(desk, NOW)
    assert asked == ["text"]
    desk.handle("v2.feedoff", "text")
    ft.plan_drafts(desk, NOW)
    assert asked == ["text"]


def test_every_screen_has_a_way_back_and_labels_that_show_whole(desk):
    for code in ("v2.feed", "v2.feedask", "v2.feedon", "v2.feedoff"):
        assert telegram_ui.SCREENS[code][2] in ("cslots:", "v2.feed:") and code in telegram_ui.BUTTONS
        assert telegram_ui.replayable(f"{code}:text") == (code == "v2.feed")
        for kind in ("", *feed_switch.KINDS):
            text, rows = desk.handle(code, kind)
            assert telegram_ui.long_labels(rows) == [] and "<code>" not in text and "None" not in text.split("\n")
    assert {"v2.feedon", "v2.feedoff"} <= telegram_ui.STARTS
    assert normalise_command("posts", "facebook") == ("v2.feed", "")


def test_only_the_switch_reads_the_two_settings():
    """A new direct read would ignore what was chosen in the bot."""
    direct = re.compile(r"FB_TEXT_POSTS\b|FB_PHOTO_CARDS\b|FB_TEXT_POST_DAYS\b")
    found = {}
    for path in [ROOT / "main.py", *(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")]:
        lines = [line for line in path.read_text(encoding="utf-8").splitlines()
                 if direct.search(line.partition("#")[0]) and re.search("config|getenv|environ", line)]
        if lines:
            found[path.name] = len(lines)
    assert found == {"config.py": 3, "feed_switch.py": 2,
                     "fb_text_supply.py": 1}   # the simulation sets its own plan
    loose = [f"{p.name}: {m.group(0)}" for p in (ROOT / "src").glob("*.py")   # the slots of a kind know the switch
             for m in re.finditer(r"(?:fb_photo_card|pc|photo_card)\.slot_(?:days\(\)|on\(\w+\))",
                                  p.read_text(encoding="utf-8"))]
    assert loose == []


def test_two_a_week_or_every_day_is_chosen_in_the_bot_and_wins_over_the_setting(db, monkeypatch):
    """Production's .env holds the two days of rc98 (env_sync wrote them) and nobody edits that file."""
    from datetime import date
    from src import control, fb_text_post as ft, feed_switch as fs, telegram_ui
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "fri:f2"])
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["tue", "wed", "thu"])
    handle = control.make_command_handler(db, lambda: None, lambda *a: "")
    wednesday = date(2027, 1, 6)
    assert fs.plan(db) == "two" and ft.slot_on(wednesday, db) is None
    text, rows = handle("v2.feed", "text")
    labels = [b["text"] for row in rows for b in row]
    assert "two a week" in text and {"✅ Two a week", "Every day"} <= set(labels)
    assert telegram_ui.long_labels(rows) == []
    text, _ = handle("v2.feedplan", "every")
    assert fs.plan(db) == "every" and config.FB_TEXT_POST_DAYS == ["mon:f1", "fri:f2"]
    assert ft.slot_days(db) == {"mon": "F1", "tue": "F5", "wed": "F3", "thu": "F4", "fri": "F2"}
    assert ft.format_for(ft.slot_on(wednesday, db), db).code == "F3" and "Wed “A story with a turn”" in text
    assert "Nothing changed" in handle("v2.feedplan", "every")[0]
    assert sum("every day" in str(e) for e in db.list_audit_logs()) == 1
    handle("v2.feedplan", "two")
    assert list(ft.slot_days(db)) == ["mon", "fri"] and fs.plan(db) == "two"
    assert "Nothing" not in handle("v2.feedplan", "nonsense")[0] and fs.plan(db) == "two"


# the bot with its real poll loop, on a chat that stands still
bench, db, still = look93.bench, look93.db, look93.still


def test_a_double_tap_on_yes_does_not_turn_it_off_again(still):
    """The second half of the tap lands on Turn off, which was drawn where Yes was."""
    from src.telegram_ui import JUST_MOVED
    still.tap("v2.feed:text", still.home())
    assert still.tap("v2.feedoff:text", still.home()) == JUST_MOVED and "v2.feedoff" not in still.asked
    still.rest(1.6)
    still.tap("v2.feedoff:text", still.home())
    assert "v2.feedoff" in still.asked


def test_turning_off_says_what_is_being_sent_and_what_may_be_out(desk):
    desk.create_run("r1", desk.list_all_topics()[0]["id"])
    sending = desk.add_scheduled_post("r1", "fb_text", "2026-12-11T14:00:00+00:00", [], status="posting")
    text = desk.handle("v2.feedoff", "text")[0]
    assert "One is being sent now and cannot be stopped" in text and "none will post" not in text
    desk.update_scheduled_post(sending, "unknown")
    text = desk.handle("v2.feedoff", "text")[0]
    assert "One may be on the Page already" in text and "None is approved" in text


def test_a_switch_off_in_the_middle_of_a_pass_stops_the_next_draft(desk, monkeypatch):
    desk.handle("v2.feedon", "text")
    slots = [NOW + timedelta(days=n) for n in (1, 2)]
    monkeypatch.setattr(ft, "offers", lambda db, now, end: iter([(s, "facts") for s in slots]))
    written = []
    monkeypatch.setattr(ft, "make_draft", lambda db, slot, offer: written.append(slot) or desk.handle(
        "v2.feedoff", "text") and None)
    ft.plan_drafts(desk, NOW)
    assert written == slots[:1]


def test_while_the_bot_is_paused_it_says_that_drafts_come_after_you_resume(desk, monkeypatch):
    monkeypatch.setattr(control, "is_paused", lambda db: True)
    assert "paused" in desk.handle("v2.feedask", "text")[0]
    assert "after you resume" in desk.handle("v2.feedon", "text")[0]


def test_the_two_switches_never_undo_each_other_and_the_log_names_who(desk):
    real = desk.get_setting

    def both(key, *a):   # a tap on the other kind lands between this one's reading and its writing
        found = real(key, *a)
        if key == feed_switch.STATE + "text" and not real(feed_switch.STATE + "photo"):
            desk.set_setting(feed_switch.STATE + "photo", "on")
        return found
    desk.get_setting = both
    feed_switch.choose(desk, "text", True)
    assert feed_switch.on(desk, "text") and feed_switch.on(desk, "photo")
    row = next(r for r in desk.list_audit_logs(5) if r["action"] == "setting")
    assert row["username"] == "" and "<b>operator</b>" in desk.handle("caudit", "")[0]
    assert "op:ator" not in desk.handle("caudit", "")[0]
