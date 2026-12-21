"""rc86 bot fixes 1, fix round 1, R7: a failed job writes its failure to the log before its card points there.

A9 replaced a failed job's exception text on its card with "Something went wrong inside the bot. Its log has the
details." Nothing wrote the failure to the log (review experiment S4: 0 records named it; the earlier release showed
the text on the card). Now each failed job writes 1 record at WARNING with the exception's type, its masked text and
where it was raised; no token and no address with a secret in it."""
import logging
import time

import pytest

from src import operator_jobs
from tests.test_rc86_a19_authorise_first import _rig

TOKEN = "123456789:AAE-abcdefghijklmnopqrstuvwxyz012345"


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _run_job(bot, dash, work, title="Fetch photos"):
    bot.start_operator_job(title, work, resource="fetchimages:1",
                           navigation=(dash, False, bot._panel_revisions.get(dash, 0)))
    bot.drain()
    for _ in range(100):
        if not bot.jobs.active:
            break
        time.sleep(0.1)


def _failure_records(caplog):
    return [r for r in caplog.records if r.name == "src.operator_jobs" and "failed" in r.getMessage()]


def test_a_crashed_job_writes_one_warning_naming_the_failure(db, monkeypatch, caplog):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    caplog.set_level(logging.DEBUG)

    def work():
        return {}["run_dir"]
    _run_job(bot, dash, work)
    assert operator_jobs.NOT_SAID in fake.messages[dash]["text"]      # the card points to the log ...
    [record] = _failure_records(caplog)                               # ... and the log has it: 1 record (the tip: 0)
    assert record.levelno >= logging.WARNING
    said = record.getMessage()
    assert "Fetch photos" in said and "KeyError: 'run_dir'" in said
    assert "test_rc86_fix1_r7_failed_job_logged.py" in said and "in work" in said   # where it was raised


def test_the_record_carries_no_token_and_no_address_with_a_secret(db, monkeypatch, caplog):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    caplog.set_level(logging.DEBUG)

    def work():
        raise RuntimeError(f"GET https://api.telegram.org/bot{TOKEN}/getFile failed: 502")
    _run_job(bot, dash, work)
    [record] = _failure_records(caplog)
    said = record.getMessage()
    assert record.levelno >= logging.WARNING and "RuntimeError" in said and "getFile failed: 502" in said
    assert TOKEN not in said and TOKEN.partition(":")[2] not in said and "bot***" in said
    assert record.exc_info is None and not record.exc_text            # no traceback: its last line is unmasked
    assert TOKEN not in fake.messages[dash]["text"]


def test_a_cancelled_or_completed_job_writes_no_failure(db, monkeypatch, caplog):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    caplog.set_level(logging.DEBUG)
    _run_job(bot, dash, lambda: "<b>done</b>")
    assert _failure_records(caplog) == []


def test_a_refusal_is_logged_too_and_its_card_never_points_to_the_log(db, monkeypatch, caplog):
    """A handler's own refusal is a failed job in the record: 1 log line as for any, and its card says the sentence."""
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    caplog.set_level(logging.DEBUG)

    def work():
        raise ValueError("Unknown topic number")
    _run_job(bot, dash, work)
    assert len(_failure_records(caplog)) == 1
    assert "Unknown topic number" in fake.messages[dash]["text"]
    assert "Its log has the details" not in fake.messages[dash]["text"]
