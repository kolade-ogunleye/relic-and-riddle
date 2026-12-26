"""Stability release, row A3 (2026-12-18): photos the automatic vision review dropped (moved to rejected_by_review)
could never come back: the fetch skips them by title and only an operator Drop had an Undo. /photos N restore lists
them on their own numbered sheet, and /photos N restore @<sheet> 2 5 puts the chosen ones back as kept by you."""
import pytest
from PIL import Image

from src import credits, image_review
from src.control import make_command_handler
from src.telegram_commands import normalise_command

NO = {"shows_topic": "no", "usable": True, "safe": True, "reason": "a different site", "kept": False}


def row(i, **over):
    return {"file": f"tile-{i}.png", "title": f"File:Tile {i}.png", "artist": "Archive", "license": "CC BY 4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "source_url": f"https://commons.wikimedia.org/wiki/File:Tile_{i}.png", **over}


@pytest.fixture
def pictures(db, tmp_path):
    directory = tmp_path / "01_topic"
    directory.mkdir()
    for i in range(1, 13):
        Image.new("RGB", (48, 36), (i * 18, 30, 90)).save(directory / f"tile-{i}.png")
    images = [row(i, vision_review={"shows_topic": "yes", "usable": True, "safe": True, "kept": True})
              for i in range(1, 9)]
    rejected = [row(9, vision_review=dict(NO)), row(10, vision_review=dict(NO, reason="blurred")),
                row(11, operator_drop="a" * 32, undo_until=0, vision_review={"reason": "dropped by the operator"}),
                row(12, vision_review=dict(NO)) | {"file": "gone.png"}]   # no file on this host
    credits.save_credits(directory, {"reviewed": False, "images": images, "rejected_by_review": rejected})
    sent = []

    def send(path, caption, buttons):
        sent.append((path.read_bytes(), caption, buttons))
        return True

    handler = make_command_handler(db, lambda: None, lambda: "", send_photo=send, assets_dir=tmp_path)
    return directory, handler, sent


def _restore_command(pictures):
    _, handler, sent = pictures
    assert handler("photos", "1 restore") == ""
    return next(b["copy_text"]["text"] for r in sent[-1][2] for b in r if "copy_text" in b)


def test_the_typed_forms_reach_restore():
    assert normalise_command("photos", "4 restore") == ("restore", "4")
    assert normalise_command("photos", "4 restore @abc 2 5") == ("restore", "4 @abc 2 5")
    assert normalise_command("photos", "restore 4") == ("restore", "4")


def test_only_review_dropped_photos_on_this_host_are_offered(pictures):
    directory, _, sent = pictures
    assert [r["file"] for r in credits.review_dropped(directory)] == ["tile-9.png", "tile-10.png"]
    command = _restore_command(pictures)
    assert command.startswith("/photos ") and " restore @" in command
    caption = sent[-1][1]
    assert "Dropped photos" in caption and "photo 1, Tile 9: a different site" in caption
    assert "photo 2, Tile 10: blurred" in caption and "Tile 11" not in caption
    assert ".png" not in caption   # photos are named by sheet number and title, never by file
    assert not (directory / "dropped_sheet.jpg").exists()   # the set's own sheet and digest are untouched


def test_restore_puts_the_photo_back_as_kept_and_a_review_does_not_drop_it(pictures, monkeypatch):
    directory, handler, _ = pictures
    before = image_review.readiness(credits.load_credits(directory)["images"])["usable"]
    reply, _buttons = handler("photos", _restore_command(pictures).split(" ", 1)[1] + "2")
    assert "Restored 1 photo" in reply
    record = credits.load_credits(directory, include_missing=True)
    back = next(r for r in record["images"] if r["file"] == "tile-10.png")
    assert back["operator_keep"] is True and image_review.tier(back) == "kept"
    assert "tile-10.png" not in [r["file"] for r in record["rejected_by_review"]]
    assert [r["file"] for r in record["rejected_by_review"]] == ["tile-9.png", "tile-11.png", "gone.png"]
    assert image_review.readiness(credits.load_credits(directory)["images"])["usable"] == before + 1

    def reject_all(topic, topic_dir, images, cross_batch=True, subjects=None):
        return {i: image_review.PhotoVerdict(index=i, shows_topic="no", usable=True, quality=3, depiction="original",
                                             safe=True, reason="not it") for i in range(1, len(images) + 1)}

    monkeypatch.setattr(image_review, "_verdicts", reject_all)
    image_review.review_pool({"id": "01_topic", "title": "Topic 1"}, directory, force=True)
    after = credits.load_credits(directory)["images"]
    assert [r["file"] for r in after] == ["tile-10.png"] and after[0]["operator_keep"] is True


def test_a_restore_from_a_stale_list_changes_nothing(pictures):
    directory, handler, _ = pictures
    command = _restore_command(pictures).split(" ", 1)[1]
    handler("photos", command + "1")              # the list changed: tile 9 is back in the set
    reply, _ = handler("photos", command + "1")
    assert reply.startswith(credits.STALE_PHOTOS)
    assert [r["file"] for r in credits.review_dropped(directory)] == ["tile-10.png"]


def test_a_set_with_review_dropped_photos_offers_them_from_its_sheet(pictures):
    directory, handler, sent = pictures
    handler("photos", "1 review")
    labels = [b for r in sent[-1][2] for b in r if b.get("callback_data", "").startswith("restore:")]
    assert labels and len(labels[0]["text"]) <= 28 and labels[0]["text"].endswith("(2)")
    from src.telegram_ui import NOT_REPLAYABLE, SCREENS
    assert SCREENS["restore"] == ("🖼", "Dropped photos", "imagepick:0") and "restore" in NOT_REPLAYABLE


def test_the_sheet_button_opens_the_dropped_photos_through_the_bot(pictures, db, monkeypatch):
    from tests.test_tg_g3_fix import Chat
    directory, handler, sent = pictures
    handler("photos", "1 review")
    tap = next(b["callback_data"] for r in sent[-1][2] for b in r if b.get("callback_data", "").startswith("restore:"))
    Chat(db, monkeypatch).tap(handler, tap)
    assert "Dropped photos" in sent[-1][1]
    assert any(" restore @" in b.get("copy_text", {}).get("text", "") for r in sent[-1][2] for b in r)
    assert not any(directory.glob("dropped_sheet*"))


def test_restoring_a_photo_held_back_for_rights_says_so(pictures):
    directory, handler, sent = pictures
    record = credits.load_credits(directory, include_missing=True)
    record["rejected_by_review"][1]["artist"] = "Unknown"   # tile 10
    credits.save_credits(directory, record)
    command = _restore_command(pictures)
    assert "photo 2, Tile 10: blurred · held back for rights: author unknown" in sent[-1][1]
    assert "photo 1, Tile 9: a different site\n" in sent[-1][1] + "\n"   # a clean one carries no mark
    reply, _ = handler("photos", command.split(" ", 1)[1] + "2")
    assert "Restored 1 photo to the set, kept by you." in reply
    assert "Held back for rights, so a video may not use it: photo 2, Tile 10 (author unknown)." in reply
    back = next(r for r in credits.load_credits(directory)["images"] if r["file"] == "tile-10.png")
    assert back["operator_keep"] is True and image_review.tier(back) == "kept"
    assert image_review.readiness([back])["rights_held"] == {"author unknown": 1}
