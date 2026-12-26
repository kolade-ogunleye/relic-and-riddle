"""Stability release, row A3 (2026-12-18): photos the automatic vision review dropped (moved to rejected_by_review)
could never come back: the fetch skips them by title and only an operator Drop had an Undo. They stand at the end of the
topic's page (rc93), and /photos N restore 9 10 puts them back as kept by you."""
import pytest
from PIL import Image

from src import credits, image_review, picture_set
from src.control import make_command_handler
from src.telegram_commands import normalise_command
from src.telegram_images import review_digest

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


def test_the_typed_forms_reach_restore():
    assert normalise_command("photos", "4 restore") == ("restore", "4")
    assert normalise_command("photos", "4 restore @abc 2 5") == ("restore", "4 @abc 2 5")
    assert normalise_command("photos", "restore 4") == ("restore", "4")


def test_only_review_dropped_photos_on_this_host_are_offered(pictures):
    directory, _, sent = pictures
    assert [r["file"] for r in credits.review_dropped(directory)] == ["tile-9.png", "tile-10.png"]
    listed = picture_set.pictures(directory)
    assert [(p.number, p.row["file"], p.why) for p in listed[-2:]] == [   # at the end of the topic's page
        (9, "tile-9.png", "a different site"), (10, "tile-10.png", "blurred")]


def test_restore_puts_the_photo_back_as_kept_and_a_review_does_not_drop_it(pictures, monkeypatch):
    directory, handler, _ = pictures
    before = image_review.readiness(credits.load_credits(directory)["images"])["usable"]
    reply, _buttons = handler("photos", f"1 restore @{review_digest(directory)} 10")
    assert "1 picture switched on." in reply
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
