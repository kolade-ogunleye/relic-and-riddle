"""A typed photo edit belongs to the numbered sheet from which the operator copied it."""

import json
import shutil
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from src import credits
from src.control import make_command_handler
from src.publication_lock import publication_lock
from src.telegram_bot import TelegramApprovalBot


@pytest.fixture
def pictures(db, tmp_path):
    directory = tmp_path / "01_topic"
    directory.mkdir()
    rows = []
    for i in range(9):
        name = f"tile-{i + 1}.png"
        Image.new("RGB", (48, 36), (i * 24, 30, 90)).save(directory / name)
        rows.append({"file": name, "title": f"Tile {i + 1}", "license": "CC BY 4.0",
                     "license_url": "https://creativecommons.org/licenses/by/4.0/",
                     "source_url": f"https://example.org/photo/{i}", "artist": "Archive",
                     "vision_review": {"reason": "awaiting a closer look"},
                     "field_from_older_release": {"position": i}})
    credits.save_credits(directory, {"reviewed": True, "images": rows,
                                     "rejected_by_review": [{"title": "Earlier rejection"}]})
    sent = []

    def send(path, caption, buttons):
        sent.append((path.read_bytes(), caption, buttons))
        return True

    handler = make_command_handler(db, lambda: None, lambda: "", send_photo=send, assets_dir=tmp_path)
    return directory, handler, sent


def _sheet(pictures, verb="drop"):
    _, handler, sent = pictures
    handler("photos", "1 review")
    return next(b["copy_text"]["text"] for row in sent[-1][2] for b in row
                if "copy_text" in b and f" {verb} " in b["copy_text"]["text"])


def _send(handler, copied, numbers):
    command, args = (copied + numbers).split(maxsplit=1)
    return handler(command.lstrip("/"), args)


def _tap(handler, button):
    return handler(*button["callback_data"].split(":", 1))


def _undo(reply):
    buttons = reply[1] if isinstance(reply, tuple) else []
    undo = next((b for row in buttons for b in row if b["text"] == "Undo drop"), None)
    assert undo is not None, "A current drop must offer Undo"
    return undo


def test_drop_replay_then_undo_after_restart_restores_the_original_photo(db, pictures):
    directory, handler, _ = pictures
    original = credits.load_credits(directory)
    file = directory / "tile-2.png"
    image = file.read_bytes()
    command = _sheet(pictures)
    original_sheet = (directory / credits.CONTACT_SHEET).read_bytes()
    _send(handler, command, "2")
    reply = _send(handler, command, "2")
    after = credits.load_credits(directory)
    assert after["images"] == original["images"][:1] + original["images"][2:]
    assert not file.exists() and (directory / "tile-3.png").is_file()
    assert not after["reviewed"] and reply[0].startswith("These photos changed. Open the current set.")
    assert (directory / credits.CONTACT_SHEET).read_bytes() != original_sheet
    buttons = [b for row in reply[1] for b in row]
    undo = _undo(reply)
    assert sum(b["callback_data"] == "cdash:" for b in buttons) == 1
    assert all(len(b["text"]) <= 28 and len(b["callback_data"].encode()) <= 64 for b in buttons)

    restarted = make_command_handler(db, lambda: None, lambda: "", assets_dir=directory.parent)
    assert "Restored 1 photo" in _tap(restarted, undo)[0]
    restored = credits.load_credits(directory)
    assert file.read_bytes() == image
    assert (directory / credits.CONTACT_SHEET).read_bytes() == original_sheet
    assert restored["images"] == original["images"] and restored["reviewed"]
    assert restored["rejected_by_review"] == original["rejected_by_review"]
    _tap(restarted, undo)
    _send(restarted, command, "2")
    assert credits.load_credits(directory) == restored


@pytest.mark.parametrize("change", ["bytes", "rights", "order", "topic"])
def test_changed_or_wrong_topic_sheet_cannot_drop_a_tile(pictures, change):
    directory, handler, _ = pictures
    command = _sheet(pictures)
    data = credits.load_credits(directory)
    if change == "bytes":
        Image.new("RGB", (48, 36), "orange").save(directory / "tile-2.png")
    elif change == "topic":
        other = directory.parent / "02_topic"
        shutil.copytree(directory, other)
        directory = other
        command = f"/photos 2 drop {command.split(' drop ')[1]}"
    else:
        if change == "rights":
            data["images"][1]["artist"] = "Corrected credit"
        else:
            data["images"].reverse()
        credits.save_credits(directory, data)
    _send(handler, command, "2")
    assert credits.load_credits(directory)["images"] == data["images"]
    assert all((directory / row["file"]).is_file() for row in data["images"])


def test_unversioned_command_routes_to_current_sheet_without_changing_the_set(pictures):
    directory, handler, _ = pictures
    _sheet(pictures)
    original = credits.load_credits(directory)
    reply = handler("photos", "1 drop 2")
    assert credits.load_credits(directory) == original
    button = next(b for row in reply[1] for b in row if b["text"] == "Open current set")
    assert _tap(handler, button) == ""


def test_keep_and_unkeep_stay_with_the_pictured_tiles_when_the_sheet_reorders(pictures):
    directory, handler, _ = pictures
    keep = _sheet(pictures, "keep")
    for _ in range(2):
        _send(handler, keep, "2 4")
    def marked():
        return [r["file"] for r in credits.load_credits(directory)["images"] if r.get("operator_keep")]
    assert marked() == ["tile-2.png", "tile-4.png"]
    unkeep = _sheet(pictures, "keep").replace(" keep ", " unkeep ")
    for _ in range(2):
        _send(handler, unkeep, "1")
    assert marked() == ["tile-4.png"]


def test_expired_undo_and_occupied_filename_preserve_the_new_file(pictures, monkeypatch):
    directory, handler, _ = pictures
    now = time.time()
    monkeypatch.setattr(credits, "time", SimpleNamespace(time=lambda: now), raising=False)
    receipt = _send(handler, _sheet(pictures), "2 2 4")
    assert len(credits.load_credits(directory)["images"]) == 7
    undo = _undo(receipt)
    occupied = directory / "tile-4.png"
    Image.new("RGB", (48, 36), "white").save(occupied)
    replacement = occupied.read_bytes()
    assert "same filename" in _tap(handler, undo)[0]
    assert not (directory / "tile-2.png").exists() and occupied.read_bytes() == replacement
    occupied.unlink()
    now += 601
    assert "Undo window" in _tap(handler, undo)[0]
    assert len(credits.load_credits(directory)["images"]) == 7


def test_normalized_and_typed_edits_share_the_topic_lock(db, pictures):
    directory, handler, _ = pictures
    command = _sheet(pictures)
    before = credits.load_credits(directory)
    with publication_lock(db.db_path, "topic-images:" + directory.name):
        with pytest.raises(ValueError, match="lock"):
            _send(handler, command, "2")
    assert credits.load_credits(directory) == before


def test_failed_undo_can_retry_without_partly_restored_files(pictures, monkeypatch):
    directory, handler, _ = pictures
    receipt = _send(handler, _sheet(pictures), "2 4")
    undo = _undo(receipt)
    after = credits.load_credits(directory)

    def unavailable(*args):
        raise OSError("Credit record unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(credits, "save_credits", unavailable)
        with pytest.raises(OSError, match="Credit record unavailable"):
            _tap(handler, undo)
    assert not (directory / "tile-2.png").exists() and not (directory / "tile-4.png").exists()
    assert credits.load_credits(directory) == after
    assert "Restored 2 photos" in _tap(handler, undo)[0]
    assert [r["file"] for r in credits.load_credits(directory)["images"]] == [f"tile-{i}.png" for i in range(1, 10)]


def test_temporarily_missing_credit_row_survives_keep_drop_and_undo(pictures):
    directory, handler, _ = pictures
    record = directory / credits.CREDITS_FILE
    data = credits.pool_record(record)
    missing = {"file": "offline.png", "artist": "Archive", "license": "CC BY 4.0", "title": "Held off disk"}
    data["images"].insert(1, missing)
    credits.save_credits(directory, data)
    _send(handler, _sheet(pictures, "keep"), "2")
    current = credits.pool_record(record)
    assert current["images"][1] == missing
    assert [r["file"] for r in current["images"] if r.get("operator_keep")] == ["tile-2.png"]
    receipt = _send(handler, _sheet(pictures), "1")
    assert "8 remain" in receipt[0] and missing in credits.pool_record(record)["images"]
    _tap(handler, _undo(receipt))
    assert credits.pool_record(record)["images"] == current["images"]


def test_drop_and_undo_travel_with_the_source_and_photo_sidecars(pictures):
    directory, handler, _ = pictures
    outdated = _sheet(pictures)
    metadata = {
        "tile-2.png.source": b"original image before processing",
        "tile-2.png.quality.json": b'{"basis":"original"}',
        "tile-2.png.presentation.json": b'{"presentation":"full_image"}',
        "tile-2.png.lineage.json": b'{"operation":"crop"}',
    }
    for name, content in metadata.items():
        (directory / name).write_bytes(content)
    other = directory / "tile-3.png.source"
    other.write_bytes(b"another photo")
    assert "These photos changed" in _send(handler, outdated, "2")[0]

    undo = _undo(_send(handler, _sheet(pictures), "2"))
    assert all(not (directory / name).exists() for name in metadata)
    assert other.read_bytes() == b"another photo"
    occupied = directory / "tile-2.png.presentation.json"
    occupied.write_bytes(b"new designation")
    assert "same filename" in _tap(handler, undo)[0]
    assert not (directory / "tile-2.png").exists() and occupied.read_bytes() == b"new designation"
    occupied.unlink()
    assert "Restored 1 photo" in _tap(handler, undo)[0]
    assert {name: (directory / name).read_bytes() for name in metadata} == metadata


def test_typed_drop_and_undo_button_through_telegram(pictures, db, monkeypatch):
    directory, handler, _ = pictures
    bot = TelegramApprovalBot(db=db, bot_token="fixture", chat_id="11", approver_ids={"11"})
    cards = []

    def post(url, **kwargs):
        data = kwargs.get("data") or kwargs.get("json") or {}
        message_id = data.get("message_id") or len(cards) + 1
        if data.get("text") and "reply_markup" in data:
            markup = data["reply_markup"]
            buttons = json.loads(markup) if isinstance(markup, str) else markup
            cards.append((data["text"], buttons["inline_keyboard"], message_id))
        return SimpleNamespace(headers={"content-type": "application/json"}, status_code=200, ok=True,
                               json=lambda: {"ok": True, "result": {"message_id": message_id}})

    monkeypatch.setattr("src.telegram_bot._post", post)
    command = _sheet(pictures) + "2"
    for update in (1, 2):
        bot._process_update({"update_id": update, "message": {
            "from": {"id": 11}, "chat": {"id": 11}, "message_id": update, "text": command}}, handler)
        bot.drain()
    assert any("Removed 1 photo" in text for text, _, _ in cards)
    text, buttons, message_id = next(card for card in reversed(cards) if "These photos changed" in card[0])
    undo = _undo((text, buttons))
    assert (directory / "tile-3.png").is_file() and not (directory / "tile-2.png").exists()
    bot._process_update({"update_id": 3, "callback_query": {
        "id": "undo", "from": {"id": 11}, "message": {"chat": {"id": 11}, "message_id": message_id},
        "data": undo["callback_data"]}}, handler)
    bot.drain()
    assert any("Restored 1 photo" in text for text, _, _ in cards)
    assert (directory / "tile-2.png").is_file()
