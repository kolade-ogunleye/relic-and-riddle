"""rc85 (production, rc83 and rc84 code): on the review card, Regenerate -> Pictures showed "Add a note for the new
version: type it now, or tap Done", but the regeneration started at the reason tap (decision 'regenerate' at the
tap) and the note typed about 20 s later was not used. The new version now starts on the note, on Done, or when the
note window (REGEN_DETAIL_SECONDS from the Regenerate tap) ends; Redo without a note starts at once. Driven through
the real review panel (taps and typed text) and the worker's real wait (PipelineCoordinator._await_reason)."""
import json
import time
from types import SimpleNamespace

import pytest

import main
from src import improve
from src.telegram_bot import REGEN_DETAIL_SECONDS
from tests.test_regenerate_reason_2026_10_28 import _Clock
from tests.test_ui01e_review_panel import a_review, caption, deliver, labels, make_bot, tap, typed
from tests.test_ui01e_review_panel import clean_chat as clean_chat  # noqa: F401 - the fixture


def _coordinator(db, bot):
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.telegram_bot = db, bot
    return c


def _picked(db, tmp_path, monkeypatch, reason="pictures", run_id="rn"):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, run_id)
    mid = deliver(bot, db, root, payload, run_id)
    key = db.run_key(run_id)
    tap(bot, f"rvg:{key}", mid)
    assert tap(bot, f"rvs:{key}:{reason}", mid) == "regenerate"
    assert "Add a note for the new version: type it now, or tap Done." in caption(fake, mid)
    assert labels(fake, mid) == [["Done"], ["🏠 Dashboard"]]
    return bot, fake, mid, key


def _wait(db, bot, monkeypatch, events):
    clock = _Clock(events)
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep, time=time.time))
    return _coordinator(db, bot)._await_reason("rn"), clock


def test_the_note_typed_after_the_reason_reaches_the_new_version(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _picked(db, tmp_path, monkeypatch)
    fb, clock = _wait(db, bot, monkeypatch, {20: lambda: typed(bot, "Show the stupas, not the reliefs.")})
    assert fb["reason"] == "pictures" and fb["text"] == "Show the stupas, not the reliefs."
    assert 20 <= clock.now < 24          # it started once the note came, not at the reason tap


def test_done_starts_the_new_version_without_a_note(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _picked(db, tmp_path, monkeypatch)
    fb, clock = _wait(db, bot, monkeypatch, {12: lambda: tap(bot, f"rvd:{key}", mid)})
    assert fb["reason"] == "pictures" and not fb.get("text") and fb.get("note") == improve.NOTE_DONE
    assert 12 <= clock.now < 16


def test_with_nothing_typed_it_starts_when_the_note_window_ends(db, tmp_path, monkeypatch):
    bot, fake, mid, key = _picked(db, tmp_path, monkeypatch)
    fb, clock = _wait(db, bot, monkeypatch, {})
    assert fb["reason"] == "pictures" and not fb.get("text")
    assert REGEN_DETAIL_SECONDS - 10 <= clock.now <= REGEN_DETAIL_SECONDS + 3   # counted from the Regenerate tap


@pytest.mark.parametrize("reason", ["hook", "sound", "voice"])
def test_every_reason_whose_card_asks_for_a_note_waits_for_it(db, tmp_path, monkeypatch, reason):
    bot, fake, mid, key = _picked(db, tmp_path, monkeypatch, reason)
    assert json.loads(db.get_setting("decision_reason:rn"))["note"] == improve.NOTE_ASKED
    fb, clock = _wait(db, bot, monkeypatch, {30: lambda: typed(bot, "Less loud.")})
    assert fb["text"] == "Less loud." and 30 <= clock.now < 34


def test_redo_without_a_note_starts_at_once(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rn")
    mid = deliver(bot, db, root, payload, "rn")
    key = db.run_key("rn")
    tap(bot, f"rvg:{key}", mid)
    assert tap(bot, f"rvn:{key}", mid) == "regenerate"
    fb, clock = _wait(db, bot, monkeypatch, {})
    assert clock.now == 0 and not fb.get("reason")   # no 120 s wait for a reason chip that is not coming


def test_a_rejection_note_does_not_hold_anything(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "rj")
    mid = deliver(bot, db, root, payload, "rj")
    key = db.run_key("rj")
    tap(bot, f"rvr:{key}", mid)
    assert tap(bot, f"rvs:{key}:hook", mid) == "rejected"
    assert "note" not in json.loads(db.get_setting("decision_reason:rj"))
    assert not improve.waiting_for_words(improve.operator_feedback(db, "rj"))


def test_waiting_for_words_rules():
    assert improve.waiting_for_words({"reason": "pictures", "note": "asked"})
    assert not improve.waiting_for_words({"reason": "pictures", "note": "asked", "text": "x"})
    assert not improve.waiting_for_words({"reason": "pictures", "note": "done"})
    assert not improve.waiting_for_words({"reason": "pictures"})          # a card that asked for no note
    assert improve.waiting_for_words({"reason": "other"})                 # Other: its words decide what is kept
    assert not improve.waiting_for_words({"reason": "other", "note": "done"})
    assert not improve.waiting_for_words(None)
