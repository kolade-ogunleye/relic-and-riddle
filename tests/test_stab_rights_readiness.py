"""Stability release (2026-12-18): a photo set is ready only if its photos can pass the release's rights check.
Production made a $0.34 video of a set "Ready to render" whose 13 usable photos were CC BY by "Unknown": at render
their rights were "unverified" and the release held it on "Photo rights". One rule (credits.rights_gap) now decides
both the render's rights_status and which photos readiness, approval and the video count."""
import importlib

import numpy as np
import pytest
from PIL import Image

from src import credits, image_review
from src.credits import rights_gap, save_credits

YES = {"shows_topic": "yes", "usable": True, "safe": True}


def commons(i, **over):
    """A clean Commons CC BY photo record with a named author (Gol Gumbaz's kind)."""
    return {"file": f"{i:02d}.jpg", "title": f"File:Photo {i}.jpg", "artist": f"Photographer {i}",
            "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "source_url": f"https://commons.wikimedia.org/wiki/File:Photo_{i}.jpg", "provider": "commons",
            "relevance": i, "shot_class": ("wide", "interior", "detail")[i % 3], "vision_review": dict(YES), **over}


def unknown_author(i):
    return commons(i, artist="Unknown")


def openverse(i):
    return commons(i, provider="openverse", source_url=f"https://www.flickr.com/photos/someone/{1000 + i}/")


def save_pool(folder, images, reviewed=True):
    folder.mkdir(parents=True, exist_ok=True)
    for i, image in enumerate(images):
        pixels = np.random.default_rng(i).integers(0, 256, (48, 64, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / image["file"])
    save_credits(folder, {"images": images, "reviewed": reviewed, "reviewed_by": "vision"})


def pipeline():
    import src.asset_pipeline as ap
    return importlib.reload(ap)   # the conftest stub replaced ensure_pool on the loaded module


def test_a_set_of_cc_by_photos_by_unknown_is_not_ready_and_says_why(tmp_path):
    images = [unknown_author(i) for i in range(1, 14)]
    save_pool(tmp_path / "t", images)
    assert pipeline().pool_ready("t", tmp_path) is False
    r = image_review.readiness(images)
    assert r["usable"] == 0 and r["rights_held"] == {"author unknown": 13} and not r["ready"]
    assert "13 held back for rights (author unknown)" in image_review.readiness_text(images)
    assert "13 held back for rights (author unknown)" in pipeline().not_ready_reason("t", tmp_path)


def test_openverse_photos_whose_licence_was_not_confirmed_are_not_ready(tmp_path):
    images = [openverse(i) for i in range(1, 12)]
    save_pool(tmp_path / "t", images)
    assert pipeline().pool_ready("t", tmp_path) is False
    assert image_review.readiness(images)["rights_held"] == {"licence not confirmed at source": 11}
    confirmed = [{**im, "license_verified_at": "2026-12-01T00:00:00+00:00"} for im in images]
    assert image_review.readiness(confirmed)["usable"] == 11


def test_a_clean_commons_set_is_ready_and_its_text_is_unchanged(tmp_path):
    images = [commons(i) for i in range(1, 10)]
    save_pool(tmp_path / "t", images)
    assert pipeline().pool_ready("t", tmp_path) is True
    r = image_review.readiness(images)
    assert r["rights_held"] == {} and r["usable"] == 9
    assert image_review.readiness_text(images) == "9 topic photos, 0 context: 9 usable pictures, at least 9 needed"


def test_the_video_never_takes_a_photo_held_for_rights_in_a_mixed_set():
    clean = [commons(i) for i in range(1, 10)]
    held = [unknown_author(i) for i in range(10, 14)]   # most relevant: the video would have shown them first
    chosen = image_review.usable_photos(clean + held)
    assert {im["file"] for im in chosen} == {im["file"] for im in clean}
    r = image_review.readiness(clean + held)
    assert r["ready"] and r["rights_held"] == {"author unknown": 4}
    assert image_review.readiness_text(clean + held).endswith(
        "4 held back for rights (author unknown): 9 usable pictures, at least 9 needed")
    context = [commons(i, vision_review={**YES, "shows_topic": "partly"}) for i in range(20, 24)]
    assert all(not rights_gap(im) for im in image_review.reserve_photos(context + [
        unknown_author(30) | {"relevance": 0, "vision_review": {**YES, "shows_topic": "partly"}}]))


def test_several_reasons_are_counted_most_first():
    images = [unknown_author(i) for i in range(1, 4)] + [openverse(i) for i in range(4, 6)]
    assert image_review.rights_held_text(image_review.readiness(images)["rights_held"]) == (
        "5 held back for rights (3 author unknown, 2 licence not confirmed at source)")


def _old_rights_known(rec):
    """credits.py's render-time rule as it was at e577d9d3 (describe in generate_provenance_ledger)."""
    known = credits.rights_evidence_ok(rec)
    if str(rec.get("license", "")).strip().lower().startswith("cc by"):
        known = known and bool(rec.get("title") and rec.get("artist") and rec["artist"].strip().lower() != "unknown")
    return known


RECORDS = [
    {}, commons(1), unknown_author(2), commons(3, artist=""), commons(4, artist=" unknown "), commons(5, title=""),
    commons(6, artist="  "), openverse(7), {**openverse(8), "license_verified_at": "2026-12-01T00:00:00+00:00"},
    commons(9, license_url=""), commons(10, source_url=""), commons(11, license="CC BY-SA 4.0"),
    commons(12, license="CC BY-NC 4.0"), commons(13, license="CC0", license_url="", artist="Unknown"),
    commons(14, license="Public domain", license_url=""),
    commons(15, license="Public domain", license_url="", worldwide_basis={"kind": "anything", "evidence": "x"}),
    commons(16, source_url="https://www.esa.int/x"), commons(17, source_url="https://www.alamy.com/x"),
    {"license": "PD", "source_url": "https://x"}, {"license": "CC0", "source_url": "https://x"},
]


@pytest.mark.parametrize("share_alike", [False, True])
@pytest.mark.parametrize("index", range(len(RECORDS)))
def test_the_render_time_rights_decision_is_unchanged(monkeypatch, share_alike, index):
    monkeypatch.setattr("src.credits.share_alike_kept", lambda run_id=None: share_alike)
    rec = RECORDS[index]
    # Changed on purpose (next release, item (17)): a CC BY author is the name its credit prints (credits.named_author),
    # so an artist field naming no one ("  ", "Unknown artistUnknown artist") is held, as "Unknown" always was
    names_no_one = str(rec.get("license", "")).lower().startswith("cc by") and not credits.named_author(rec)
    assert (not rights_gap(rec)) == (_old_rights_known(rec) and not names_no_one)


def test_the_photo_screens_name_the_photos_held_back(tmp_path):
    from src import control
    save_pool(tmp_path / "t", [unknown_author(i) for i in range(1, 14)], reviewed=False)
    listing = control.images_text(tmp_path)
    assert "has 0, needs at least 9 usable pictures · 13 held back for rights (author unknown)" in listing
    assert "To review" not in listing   # a review cannot clear them
    caption = control.review_caption(tmp_path / "t")
    assert "13 held back for rights (author unknown): a video may not use them." in caption


# ---------------------------------------------------------------- review of f050d99b
def _topics(tmp_path, ids):
    import json

    from src.db import PipelineDatabase
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [{"id": i, "title": i.title(), "hook": "h",
                                            "location": {"name": "L", "country": "C"}} for i in ids]}),
                    encoding="utf-8")
    return PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)


def test_an_unreviewed_set_with_enough_clean_photos_still_waits_for_review_on_every_screen(tmp_path):
    from src import control
    assets = tmp_path / "assets"
    save_pool(assets / "ok", [commons(i) for i in range(1, 11)] + [unknown_author(11)], reviewed=False)
    save_pool(assets / "held", [unknown_author(i) for i in range(1, 11)], reviewed=False)
    db = _topics(tmp_path, ["ok", "held"])
    listing = control.images_text(assets, db)
    review_part, _, short_part = listing.partition("Short of")
    assert "Ok" in review_part and "Ok" not in short_part
    assert "Held" in short_part and "10 held back for rights (author unknown)" in short_part
    handler = control.make_command_handler(db, lambda: None, lambda extra=None: "", assets_dir=assets)
    queue = handler("queue", "all")
    queue = queue[0] if isinstance(queue, tuple) else queue
    assert "⏳ Enough pictures: waiting for approval" in queue
    assert "⏳ Has 0, needs at least 9 usable pictures; 10 held back for rights" in queue
    picker, _ = handler("reviewpick", "0")
    marks = {line.split(" · ")[1]: line[0] for line in picker.splitlines() if " · " in line and "#" in line}
    assert marks == {"Ok": "⚠", "Held": "⛔"}


def test_the_fetch_target_counts_only_unchecked_photos_whose_rights_verify(tmp_path, monkeypatch):
    gapped = [unknown_author(i) | {"vision_review": None} for i in range(1, 21)]
    r = image_review.readiness(gapped)
    assert r["unchecked"] == 20 and r["unchecked_usable"] == 0
    save_pool(tmp_path / "t", gapped, reviewed=False)
    ap = pipeline()
    targets = []
    monkeypatch.setattr(ap, "_fetch", lambda tid, assets, target=None: targets.append(target) or True)
    monkeypatch.setattr(image_review, "review_pool", lambda *a, **k: {"status": "held", "kept": 0})
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *a, **k: 0)
    assert not ap.ensure_pool({"id": "t"}, tmp_path)
    assert targets[0] == image_review.MAX_PHOTOS   # 20 + 2 x 9 missing, capped (it was 20: none counted missing)
