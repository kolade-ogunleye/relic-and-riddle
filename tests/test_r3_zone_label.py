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
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)       # unset: the zone's own abbreviation
    assert local_time.show(STORED) == "17 Dec 10:58 " + local_time.local(STORED).strftime("%Z")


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
    monkeypatch.setattr(control, "dashboard_text_and_buttons", lambda db, next_run, assets_dir=None: ("H\n\nB", []))
    card, _ = control.startup_dashboard_card(None, mode="daemon", time_str="08:00", timezone_str="America/Edmonton")
    assert "daily run at 08:00 ABT" in card
    card, _ = control.startup_dashboard_card(None, mode="daemon", time_str="08:00", timezone_str="Europe/London")
    assert "daily run at 08:00 Europe/London" in card          # another zone than the operator's: said by name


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
