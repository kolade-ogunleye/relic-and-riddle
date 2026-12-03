"""REVIEW-ops0 Info b and c: a start notice never stops a start, and the README count's notice never crashes.

b. say_narrator_identity and say_voice_gate caught only the store's and the network's errors, so a sender raising
   anything else (a ValueError from an item it cannot build) propagated out of the bot's and the daemon's start.
c. scripts/test_count.py --notice raised ValueError when the collection had no "tests collected" line.
"""

import inspect
import logging
from types import SimpleNamespace

import pytest

import main
from src import config

STOCK = "pNInz6obpgDQGcFmaJgB"   # not the reviewed narrator: say_narrator_identity sends its item


def _raising(exc):
    def notify(*a, **k):
        raise exc
    return SimpleNamespace(notify=notify)


@pytest.mark.parametrize("exc", [ValueError("bad item"), TypeError("bad field"), KeyError("key"),
                                 RuntimeError("client closed")])
def test_the_narrator_notice_logs_a_sender_error_and_the_start_goes_on(db, monkeypatch, caplog, exc):
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "sk_test_dummy")
    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", STOCK)
    started = []
    with caplog.at_level(logging.WARNING):
        main.say_narrator_identity(db, _raising(exc))
        started.append("next start step")             # the start goes on
    assert started and "The narrator's state was not said" in caplog.text


@pytest.mark.parametrize("exc", [ValueError("bad item"), TypeError("bad field"), KeyError("key"),
                                 RuntimeError("client closed")])
def test_the_voice_gate_notice_logs_a_sender_error_and_the_start_goes_on(db, monkeypatch, caplog, exc):
    monkeypatch.setattr(config, "VOICE_REQUIRE_LICENSED", False)
    started = []
    with caplog.at_level(logging.WARNING):
        main.say_voice_gate(db, _raising(exc), False)
        started.append("next start step")
    assert started and "The voice licence gate's state was not said" in caplog.text


def test_both_notices_name_what_they_catch():
    for fn in (main.say_narrator_identity, main.say_voice_gate):
        source = inspect.getsource(fn)
        assert "except Exception" not in source and "noqa" not in source
        assert "_start_notice_errors()" in source


def _count():
    from scripts import test_count
    return test_count


@pytest.mark.parametrize("output", ["", "ERROR tests/test_x.py - ImportError\n!!! Interrupted: 1 error during collection\n"])
def test_the_count_notice_says_a_failed_collection_and_exits_cleanly(tmp_path, monkeypatch, capsys, output):
    tc = _count()
    readme = tmp_path / "README.md"
    readme.write_text("x <!-- test-count -->1,203<!-- /test-count --> tests", encoding="utf-8")
    monkeypatch.setattr(tc, "README", readme)
    out = tmp_path / "collected.txt"
    out.write_text(output, encoding="utf-8")
    assert tc.main(["--notice", str(out)]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("::notice") and "no 'tests collected' line" in printed
    assert tc.main(["--check", str(out)]) == 1                           # the enforced ref fails, in words
    assert "No 'tests collected' line" in capsys.readouterr().out
    assert tc.main(["--write", str(out)]) == 1
    assert "1,203" in readme.read_text(encoding="utf-8")                  # nothing written
