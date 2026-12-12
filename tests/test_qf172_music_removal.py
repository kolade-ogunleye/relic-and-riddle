import json
import time
from concurrent.futures import ThreadPoolExecutor
from itertools import count
from threading import Event

import pytest

from src import music
from src.control import make_command_handler
from tests.test_operator_navigation import _bot, _tap


@pytest.fixture
def track(tmp_path, monkeypatch):
    monkeypatch.setattr(music, "MUSIC_DIR", tmp_path)
    monkeypatch.setattr(music, "LIBRARY", tmp_path / "library.json")
    row = {"file": "epic/quiet.mp3", "title": "Quiet Strings", "creator": "Ensemble", "license": "cc0",
           "source_url": "https://example.org/quiet", "mood": "epic", "duration_ms": 60000, "uses": 2,
           "reviewed": False, "rights": {"evidence": "licence page"}}
    path = tmp_path / row["file"]
    path.parent.mkdir()
    path.write_bytes(b"ID3 synthetic track")
    music.save_library([row])
    return row, path


def _rows():
    """The library as saved, without the review key a card gives a row from before review keys (TG-G3 fix)."""
    return [{k: v for k, v in t.items() if k != "review_key"} for t in music.load_library(False)]


@pytest.fixture
def tap(db):
    calls = []
    bot = _bot(db, calls)
    message_ids, updates = count(901), count(1)

    def api(method, **kwargs):
        data = kwargs.get("data") or {}
        calls.append((method, data))
        return {"message_id": next(message_ids) if method.startswith("send") else data.get("message_id", 900)}

    bot._api = api
    handler = make_command_handler(db, lambda: None, lambda: "", send_audio=bot.send_audio)

    def send(callback):
        calls.clear()
        _tap(bot, callback, message_id=bot._current_panel(900), update_id=next(updates), handler=handler)
        packet = next(data for _, data in reversed(calls) if data.get("reply_markup") and
                      (data.get("text") or data.get("caption") or data.get("media")))
        text = packet.get("text") or packet.get("caption") or json.loads(packet["media"])["caption"]
        rows = json.loads(packet["reply_markup"])["inline_keyboard"]
        buttons = {b["text"]: b["callback_data"] for row in rows for b in row}
        assert all(len(label) <= 28 and len(value.encode()) <= 64 for label, value in buttons.items())
        assert sum(b["callback_data"] == "cdash:" for row in rows for b in row) == 1
        return text, buttons

    return send


def test_keep_then_late_remove_preserves_audio_and_library(track, tap):
    row, path = track
    _, buttons = tap("mreview:")
    assert "Kept “Quiet Strings”" in tap(buttons["✅ Keep Track"])[0]
    text, _ = tap(buttons["🗑 Remove Track"])
    assert path.is_file() and path.read_bytes() == b"ID3 synthetic track"
    assert _rows() == [dict(row, reviewed=True)]
    assert "Already kept “Quiet Strings”." in text


def test_pending_alias_cannot_remove_audio_used_by_a_kept_track(track):
    row, path = track
    kept = dict(row, reviewed=True)
    alias = dict(row, file="epic/../epic/quiet.mp3", source_url="https://example.org/other")
    music.save_library([kept, alias])
    assert "Two library entries share this track" in music.remove_track(music.decision_key(alias))
    assert path.is_file() and path.read_bytes() == b"ID3 synthetic track"
    assert music.load_library(False) == [kept, alias]


def test_remove_from_a_previous_download_cannot_remove_its_replacement(track, monkeypatch):
    row, path = track
    old_key = music.decision_key(row)
    music.remove_track(old_key)
    later = time.time() + 601
    monkeypatch.setattr(time, "time", lambda: later)
    assert music.register_download(row, b"ID3 new version")
    new_row, = music.pending_tracks()
    music.remove_track(old_key)
    assert music.pending_tracks() == [new_row] and path.read_bytes() == b"ID3 new version"


@pytest.mark.parametrize("more_pending", [False, True])
def test_removal_undo_restores_bytes_metadata_and_a_fresh_review(track, tap, more_pending):
    row, path = track
    others = []
    if more_pending:
        others = [dict(row, file="second.mp3", title="Second Track", source_url="https://example.org/second")]
        (music.MUSIC_DIR / "second.mp3").write_bytes(b"ID3 second")
        music.save_library([row, *others])
    _, original = tap("mreview:")
    text, removed = tap(original["🗑 Remove Track"])
    assert "Removed “Quiet Strings”." in text and _rows() == others and not path.exists()
    undo = removed["Undo removal (10 min)"]
    assert not music.register_download(row, b"ID3 duplicate")
    # Leaving the receipt and returning to Music still offers the exact removal.
    assert tap("musicmenu:")[1]["Undo last removal"] == undo
    text, current = tap(undo)
    assert "Restored “Quiet Strings” to review." in text and path.read_bytes() == b"ID3 synthetic track"
    restored = music.pending_tracks()[0]
    assert {key: restored[key] for key in row} == row
    assert current["🗑 Remove Track"] != original["🗑 Remove Track"]
    tap(original["🗑 Remove Track"])
    tap(undo)
    assert music.pending_tracks()[0] == restored and _rows()[1:] == others and path.is_file()
    tap(current["✅ Keep Track"])
    assert music.load_library(False)[0] == dict(restored, reviewed=True) and _rows()[1:] == others


def test_undo_refuses_replacement_and_expires(track, tap, monkeypatch):
    _, path = track
    _, original = tap("mreview:")
    _, removed = tap(original["🗑 Remove Track"])
    undo = removed["Undo removal (10 min)"]
    path.write_bytes(b"different audio")
    assert "different file" in tap(undo)[0]
    assert path.read_bytes() == b"different audio" and music.load_library(False) == []
    later = time.time() + 601
    monkeypatch.setattr(time, "time", lambda: later)
    assert "Undo is no longer available" in tap(undo)[0]
    assert "Undo last removal" not in tap("musicmenu:")[1]
    assert path.read_bytes() == b"different audio" and music.load_library(False) == []


def test_library_write_failure_leaves_pending_track_intact(track, monkeypatch):
    row, path = track

    def fail_save(_):
        raise OSError("library write failed")

    with monkeypatch.context() as patch, pytest.raises(OSError, match="library write failed"):
        patch.setattr(music, "save_library", fail_save)
        music.remove_track(music.decision_key(row))
    assert path.is_file() and path.read_bytes() == b"ID3 synthetic track"
    assert music.load_library(False) == [row]
    _, token = music.review_track(music.decision_key(row), keep=False)
    with monkeypatch.context() as patch, pytest.raises(OSError, match="library write failed"):
        patch.setattr(music, "save_library", fail_save)
        music.undo_track_removal(token)
    assert not path.exists() and music.load_library(False) == []
    assert "Restored" in music.undo_track_removal(token)
    assert path.read_bytes() == b"ID3 synthetic track" and len(music.pending_tracks()) == 1


def test_undo_restores_only_the_archived_audio_the_operator_removed(track, tap):
    _, path = track
    _, original = tap("mreview:")
    _, removed = tap(original["🗑 Remove Track"])
    undo = removed["Undo removal (10 min)"]
    archived, = (music.MUSIC_DIR / ".removed").glob("*.audio")
    audio = archived.read_bytes()
    archived.write_bytes(b"ID3 unrelated audio")
    assert "saved audio changed" in tap(undo)[0]
    assert not path.exists() and music.load_library(False) == [] and archived.is_file()
    archived.write_bytes(audio)
    assert "Restored" in tap(undo)[0] and path.read_bytes() == audio


def test_remove_arriving_during_keep_observes_the_committed_decision(track, monkeypatch):
    row, path = track
    writing, removing = Event(), Event()
    save = music.save_library

    def delayed_save(tracks):
        writing.set()
        assert removing.wait(60)
        save(tracks)

    def remove():
        assert writing.wait(60)
        removing.set()
        return music.remove_track(decision)

    decision = music.decision_key(row)
    monkeypatch.setattr(music, "save_library", delayed_save)
    with ThreadPoolExecutor(2) as pool:
        keep = pool.submit(music.approve_track, decision)
        late = pool.submit(remove)
        assert "Kept" in keep.result() and "Already kept" in late.result()
    assert music.load_library(False) == [dict(row, reviewed=True)] and path.is_file()
