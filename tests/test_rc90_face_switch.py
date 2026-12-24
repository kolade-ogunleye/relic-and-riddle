"""rc90: Face blurring is switched in the bot, on Status. The switch wins over .env once used, a run keeps the value it
began with, and nothing made while it was off is used while it is on, or the other way round."""
import cv2
import numpy as np
import pytest

from src import control, face_blurring, privacy
from src.db import PipelineDatabase
from src.run_cost import run_context
from src.telegram_ui import BUTTON_LIMIT, NOT_REPLAYABLE, SCREENS


@pytest.fixture
def bot(db, monkeypatch, tmp_path):
    """The settings' database, as every part of the application opens it, and the bot's command handler."""
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)
    monkeypatch.setattr("src.config.FACE_PRIVACY_ENABLED", True)
    monkeypatch.setattr(privacy, "CACHE_DIR", tmp_path / "cache")
    db.handle = control.make_command_handler(db, lambda: "2026-12-25 09:00", lambda *a, **k: None)
    return db


@pytest.fixture
def looked(monkeypatch):
    """A stand-in detector that finds one face; the pictures it was asked about."""
    asked = []

    def detect(img, threshold=0.0, status=None, art_like=False, frame=None):
        asked.append(img.shape)
        if status is not None:
            status["complete"] = True
        return [(100, 100, 60, 70)]
    monkeypatch.setattr(privacy, "detect_human_faces", detect)
    return asked


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "photo.png"
    cv2.imwrite(str(path), np.full((400, 400, 3), 120, np.uint8))
    return path


def test_env_decides_until_the_switch_is_used_and_the_switch_after_that(bot, monkeypatch):
    for value in (True, False):
        monkeypatch.setattr("src.config.FACE_PRIVACY_ENABLED", value)
        assert face_blurring.enabled(bot) is value and "FACE_PRIVACY_ENABLED in .env" in face_blurring.screen(bot)[0]
    bot.handle("cfaceset", "on")
    assert face_blurring.enabled(bot) and "The .env setting no longer decides" in face_blurring.screen(bot)[0]
    monkeypatch.setattr("src.config.FACE_PRIVACY_ENABLED", True)
    bot.handle("cfaceset", "off")
    assert not face_blurring.enabled(bot)
    again = PipelineDatabase(db_path=bot.db_path, topic_bank_file=bot.topic_bank_file)   # a restart, a release
    assert not face_blurring.enabled(again)


def test_the_screen_says_what_changes_and_one_tap_makes_it(bot):
    status_buttons = [b for row in bot.handle("cstat", "")[1] for b in row]
    door = next(b for b in status_buttons if b["callback_data"] == "cface:")
    assert door["text"] == "🙈 Face blurring: on"
    text, rows = bot.handle("cface", "")
    assert "Face blurring: on" in text and "New videos will show passers-by as they are." in text
    assert "Finished and booked videos stay as they are" in text
    assert rows[0] == [{"text": "Yes, turn face blurring off", "callback_data": "cfaceset:off"}]
    assert sum(b["callback_data"] == "cdash:" for row in rows for b in row) == 1
    assert any(b["callback_data"] == "cstat:" for row in rows for b in row)
    assert face_blurring.enabled(bot)                      # looking changes nothing
    text, rows = bot.handle("cfaceset", "off")
    assert "Face blurring: off" in text and rows[0][0]["text"] == "Yes, turn face blurring on"
    bot.handle("cfaceset", "off")                          # an old screen tapped again changes nothing
    assert not face_blurring.enabled(bot)
    bot.handle("cfaceset", "nonsense")
    assert not face_blurring.enabled(bot)
    assert next(b for row in bot.handle("cstat", "")[1] for b in row
                if b["callback_data"] == "cface:")["text"] == "🙈 Face blurring: off"
    assert all(len(b["text"]) <= BUTTON_LIMIT for row in rows for b in row)


def test_the_tap_is_named_in_the_audit_log_and_never_replayed():
    assert SCREENS["cface"][2] == "cstat:" and control.audit_action_name("cfaceset:off") == "Face blurring"
    assert "cfaceset" in NOT_REPLAYABLE and "cface" not in NOT_REPLAYABLE


def test_a_run_keeps_the_value_it_began_with(bot, looked, photo):
    with run_context("run_a"):
        blurred = privacy.anonymize_media(photo)
    assert blurred != photo
    face_blurring.choose(bot, False)
    with run_context("run_a"):    # its carousel, drawn at its slot
        assert privacy.anonymize_media(photo) == blurred
    with run_context("run_b"):    # the next picture prepared, without a restart
        assert privacy.anonymize_media(photo) == photo
    face_blurring.choose(bot, True)
    with run_context("run_b"):
        assert privacy.anonymize_media(photo) == photo
    with run_context("run_c"):
        assert privacy.anonymize_media(photo) == blurred


def test_off_looks_for_nothing_and_keeps_nothing(bot, looked, photo):
    from PIL import Image
    face_blurring.choose(bot, False)
    assert privacy.anonymize_all([photo, photo]) == [photo, photo]
    crop = Image.new("RGB", (200, 200))
    assert privacy.blurred_crop(crop, photo) == (crop, 0)
    assert looked == [] and not (privacy.CACHE_DIR.exists() and list(privacy.CACHE_DIR.iterdir()))
    face_blurring.choose(bot, True)
    copy = privacy.anonymize_media(photo)
    assert copy != photo and len(looked) == 1      # looked at now: "off" was not kept as an answer
    face_blurring.choose(bot, False)
    assert privacy.anonymize_media(photo) == photo   # and the blurred copy, still in the cache, is not used


def test_when_the_settings_cannot_be_read_faces_are_blurred(monkeypatch):
    # The switch may say on while .env says off: the .env value is not an answer then.
    def broken(*a, **k):
        raise OSError("locked")
    monkeypatch.setattr("src.db.PipelineDatabase", broken)
    for value in (True, False):
        monkeypatch.setattr("src.config.FACE_PRIVACY_ENABLED", value)
        assert face_blurring.current() is True


@pytest.mark.parametrize("kind", ["reel", "documentary"])
def test_a_run_takes_its_value_when_it_starts_not_at_its_first_picture(bot, monkeypatch, tmp_path, kind):
    """Tapped off while the script and the voice are being made: this run was begun with it on."""
    from unittest.mock import MagicMock

    from main import PipelineCoordinator
    topic, run_id = {"id": "01_topic", "title": "Topic 1"}, "run_01_topic_1"
    bot.create_run(run_id, "01_topic")
    making = MagicMock(db=bot)

    def tapped_off(_run_id):
        face_blurring.choose(bot, False)
        raise RuntimeError("the test ends the run here")
    making._check_cancel = tapped_off
    making._run_voice_key.return_value = None
    monkeypatch.setattr("main.OUTPUT_DIR", tmp_path)
    monkeypatch.setattr("src.config.documentary_enabled", lambda: True)
    try:
        if kind == "reel":
            PipelineCoordinator._produce_and_publish(making, topic, run_id, tmp_path, False, True, "queued")
        else:
            PipelineCoordinator.produce_deep_dive(making, topic, run_id=run_id, dry_run=True)
    except RuntimeError as e:
        assert "the test ends" in str(e)
    assert not face_blurring.enabled(bot)              # the tap was made ...
    assert face_blurring.for_run(bot, run_id) is True  # ... and counts for the next run


def test_the_review_card_says_how_many_faces_are_blurred_or_that_it_was_off(bot, looked, photo, tmp_path):
    from src.telegram_bot import TelegramApprovalBot
    plain = tmp_path / "plain.png"
    cv2.imwrite(str(plain), np.zeros((10, 10, 3), np.uint8))
    with run_context("run_a"):
        shown = [privacy.anonymize_media(photo), privacy.anonymize_media(photo), plain]
    note = face_blurring.note(bot, "run_a", shown)
    assert note.startswith("🙈 Faces blurred: 1 in 1 picture.")
    assert face_blurring.note(bot, "run_a", [plain]) == "🙈 Faces blurred: none"
    face_blurring.choose(bot, False)
    assert face_blurring.note(bot, "run_a", shown) == note        # what the run did, whatever is set now
    assert face_blurring.note(bot, "run_b", [photo]) == "🙂 Face blurring off"
    for text, words in ((note, "1 in 1 picture"), ("🙂 Face blurring off", "Face blurring off")):
        card = TelegramApprovalBot.format_card_text({"title": "T", "narration_script": "x", "caption": "c",
                                                     "face_note": text}, "run_a")
        assert words in card
