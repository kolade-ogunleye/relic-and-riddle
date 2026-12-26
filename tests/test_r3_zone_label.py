"""Card times say the zone label the operator set (ruling 2026-12-19: "ABT"). tzdata labels America/Edmonton "CST"
since Alberta's year-round time (1 Nov 2026), so "%Z" printed CST on every card. TIMEZONE_LABEL (empty: the zone's
own abbreviation) is the label of every time shown in DEFAULT_TIMEZONE; the effective zone is logged once at start."""
import logging
from datetime import UTC, datetime

import pytest

from src import config, local_time, post_schedule

STORED = "2026-12-17T16:58:00+00:00"


@pytest.fixture
def alberta(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "POST_TIMEZONE", "America/New_York")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "ABT", raising=False)


def test_the_label_replaces_the_zones_abbreviation(alberta, monkeypatch):
    assert local_time.show(STORED) == "17 Dec 10:58 ABT"
    assert local_time.show(STORED, "%H:%M %Z") == "10:58 ABT"
    assert local_time.show(STORED, "%d %b") == "17 Dec"
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    assert local_time.show(STORED) == "17 Dec 10:58 ABT"   # unset: Alberta Time's built-in label (tzdata: "CST")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "AT", raising=False)
    assert local_time.show(STORED) == "17 Dec 10:58 AT"    # the setting overrides it


def test_the_built_in_label_needs_its_offset_and_other_zones_keep_tzdatas(monkeypatch):
    """ABT is Alberta's year-round UTC-06:00 (from 1 Nov 2026): its earlier MST/MDT times keep tzdata's labels, and a
    zone with no built-in label keeps its own abbreviation, with no .env setting."""
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    assert local_time.show("2026-12-17T16:58:00+00:00", "%H:%M %Z") == "10:58 ABT"
    assert local_time.show("2026-07-01T16:58:00+00:00", "%H:%M %Z") == "10:58 MDT"
    assert local_time.show("2026-01-15T16:58:00+00:00", "%H:%M %Z") == "09:58 MST"
    monkeypatch.setattr(config, "TIMEZONE", "America/Chicago")
    assert local_time.show("2026-12-17T16:58:00+00:00", "%H:%M %Z") == "10:58 CST"


def test_review_and_undo_clock_times_carry_the_label():
    """The clock times read in the chat (Review closes, Undo until, Bot stopped, Last heartbeat, a job's time, a run
    started) say their zone; the <tg-time> stamps Telegram renders in the device's zone are left as they are."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for path, pattern in (("src/review_panel.py", r"Undo until \{show\(until, '%H:%M %Z'\)\}"),
                          ("src/review_panel.py", r"Review closes \{show\(closes, '%H:%M %Z'\)\}"),
                          ("src/layout_repost.py", r"Bot stopped \{show\(now, '%H:%M %Z'\)\}"),
                          ("src/control.py", r"Last heartbeat \{html.escape\(show\(at, '%a %H:%M %Z'\)\)\}"),
                          ("src/progress_page.py", r"Started \{show\(record.get\('start_time'\) or .*, '%H:%M %Z'\)\}"),
                          ("src/control.py", r'show_time\(a.get\("created_at"\), "%d %b %H:%M %Z"\)')):   # Alerts, L-e
        assert re.search(pattern, (root / path).read_text(encoding="utf-8")), (path, pattern)


def test_another_zones_time_keeps_its_own_abbreviation(alberta):
    """The audience's slot time is in POST_TIMEZONE: it keeps that zone's label (EST), only the operator's gets ABT."""
    slot = datetime(2026, 12, 18, 17, 0, tzinfo=UTC)
    assert post_schedule.fmt(slot) == "Fri 18 Dec 11:00 ABT (12:00 EST audience)"
    assert local_time.strftime(slot.astimezone(post_schedule.tz()), "%H:%M %Z") == "12:00 EST"


def test_a_label_with_a_percent_sign_is_shown_as_it_is(alberta, monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "A%dT", raising=False)
    assert local_time.show(STORED, "%H:%M %Z") == "10:58 A%dT"


def test_every_operator_time_string_takes_the_label(alberta):
    from src import control, posting_view
    assert posting_view._clock(datetime(2026, 12, 18, 17, 0, tzinfo=UTC)) == "11:00 ABT (12:00 EST)"
    assert control.digest_due_words(None).endswith(f"at {config.HEARTBEAT_TIME} ABT.")


def test_the_start_up_card_names_the_daily_time_with_the_label(alberta, monkeypatch):
    from src import control
    monkeypatch.setattr(control, "dashboard_text_and_buttons", lambda db, assets_dir=None: ("H\n\nB", []))
    card, _ = control.startup_dashboard_card(None, mode="daemon", time_str="08:00", timezone_str="America/Edmonton")
    assert "a video is made daily at 08:00 ABT" in card
    card, _ = control.startup_dashboard_card(None, mode="daemon", time_str="08:00", timezone_str="Europe/London")
    # another zone than the operator's: said by name
    assert "a video is made daily at 08:00 Europe/London" in card


def test_no_source_formats_an_operator_time_with_a_bare_zone_abbreviation():
    """Every "%Z" goes through local_time (show, show_time or local_time.strftime), never a datetime's own strftime,
    which prints tzdata's abbreviation."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    bare = [f"{path.name}:{n}" for path in [root / "main.py", *sorted((root / "src").glob("*.py"))]
            if path.name != "local_time.py"
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if "%Z" in line and ".strftime(" in line]
    assert not bare, bare


def test_the_effective_zone_is_logged_once_at_start(alberta, caplog):
    with caplog.at_level(logging.INFO, logger="src.local_time"):
        line = local_time.log_zone()
    assert line.startswith("Operator time zone: America/Edmonton, shown as ABT (UTC-0600)")
    assert "no summer time" in line and "POST_TIMEZONE is America/New_York" in line
    assert [r.getMessage() for r in caplog.records] == [line]


def test_the_setting_is_documented_and_read_in_config():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert "TIMEZONE_LABEL=" in (root / ".env.example").read_text(encoding="utf-8")
    assert 'TIMEZONE_LABEL = os.getenv("TIMEZONE_LABEL"' in (root / "src/config.py").read_text(encoding="utf-8")


def test_the_alerts_screens_sent_stamp_says_its_zone(db, monkeypatch):
    """Review round 2 (L-e): "sent DD Mon HH:MM" on the Alerts screen is a clock time the operator reads."""
    import re
    from src import control
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)
    db.record_alert("⚠️ A fixture alert")
    text = control.make_command_handler(db, lambda: None, lambda: "")("alerts", "")
    text = text[0] if isinstance(text, tuple) else text
    assert re.search(r"sent \d\d [A-Z][a-z]{2} \d\d:\d\d (ABT|MST|MDT)", text), text
