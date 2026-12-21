"""rc87 "ovconfirm": where the re-confirmation of held Openverse licences runs (the photo Fetch job), what it tells
the operator, what it does to the set's approval, how it is written, and what every reader of the record then sees.
The source's answers are the fixtures of tests/test_rc87_ovconfirm.py; no test makes a request.
"""
import json
import logging
import sys
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from scripts import fetch_commons_images as fetch
from src import config, credits, image_review, telegram_images
from tests import test_rc87_ovconfirm as source

BY_SA, Commons, held, page = source.BY_SA, source.Commons, source.held, source.page


@pytest.fixture(autouse=True)
def share_alike(monkeypatch):
    monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", True)   # as where the 31 records are held


def save_set(folder, images, **record):
    folder.mkdir(parents=True, exist_ok=True)
    for i, image in enumerate(images):
        pixels = np.random.default_rng(i).integers(0, 256, (48, 64, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / image["file"])
    credits.save_credits(folder, {"images": images, "reviewed": True, "reviewed_by": "operator", **record})
    return folder


# ------------------------------------------------------------------------------------- R5: where it runs (the job)
@pytest.fixture
def searches(db, tmp_path, monkeypatch):
    topics = tmp_path / "topics"
    topics.mkdir()
    (topics / "image_queries.json").write_text(json.dumps(
        {topic: {"keywords": ["site"], "queries": ["site"]} for topic in ("01_topic", "02_topic")}))
    monkeypatch.setattr(config, "TOPICS_DIR", topics)
    monkeypatch.setattr(fetch, "TOPICS_DIR", topics)
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *args: None)
    return tmp_path / "assets"


def no_search(monkeypatch):
    for name in ("search", "search_graded", "find_categories", "search_openverse"):
        monkeypatch.setattr(fetch, name, lambda *a, **k: pytest.fail("a full set is not searched"))
    monkeypatch.setattr("src.museum_sources.search_all", lambda *a, **k: pytest.fail("a full set is not searched"))


def test_r5_the_bots_fetch_re_confirms_first_even_when_the_set_is_full(db, searches, monkeypatch):
    """/photos N fetch -> control "fetchimages" -> telegram_images.fetch_images -> reconfirm_held, then the real
    fetch_topic, which finds 20 photos and searches nothing."""
    images = [held(n) for n in range(1, 13)] + [
        {**held(n), "provider": "commons", "source_url": f"https://commons.wikimedia.org/wiki/File:Site_view_{n}.jpg"}
        for n in range(13, 21)]
    folder = save_set(searches / "01_topic", images)
    assert image_review.readiness(credits.load_credits(folder)["images"])["usable"] == 8
    api = Commons(monkeypatch, [page(n) for n in range(1, 13)])
    no_search(monkeypatch)
    topic_id, count, licences = telegram_images.fetch_images(db, searches, "1")
    assert (topic_id, count, licences) == ("01_topic", 20, {"confirmed": 12, "held": 0, "stopped": False})
    assert len(api.calls) == 1
    after = credits.load_credits(folder)
    assert [im["file"] for im in after["images"]] == [im["file"] for im in images]   # no photo added, none moved
    assert image_review.readiness(after["images"])["usable"] == 20


def test_r5_the_automatic_fetch_re_confirms_before_its_search(db, searches, monkeypatch, capsys):
    """asset_pipeline._ensure_pool -> _fetch (a child process) -> scripts/fetch_commons_images.py main(): the held
    photos are confirmed and saved before fetch_topic reads the set."""
    folder = save_set(searches / "01_topic", [held(1), held(2)])
    api = Commons(monkeypatch, [page(1)])   # photo 2's page is gone
    seen = []

    def fetch_topic(topic, spec, allow_sa, **kwargs):
        seen.append([bool(im.get("license_verified_at")) for im in credits.load_credits(folder)["images"]])
        return 2

    monkeypatch.setattr(fetch, "fetch_topic", fetch_topic)
    monkeypatch.setattr(fetch, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(sys, "argv", ["fetch", "--topic-id", "01_topic", "--out-dir", str(searches)])
    fetch.main()
    assert seen == [[True, False]] and len(api.calls) == 1
    assert "Held photo licences for 01_topic: 1 confirmed at their source, 1 still held" in capsys.readouterr().out


def test_r5_the_pipeline_log_carries_the_automatic_fetchs_line(monkeypatch, tmp_path, caplog):
    from src import asset_pipeline
    done = Mock(returncode=0, stderr="", stdout="  Held photo licences for 01_topic: 12 confirmed at their source, "
                                                "0 still held\n  01_topic: already has 20 images\n")
    monkeypatch.setattr(asset_pipeline.subprocess, "run", lambda *a, **k: done)
    with caplog.at_level(logging.INFO, logger="src.asset_pipeline"):
        assert asset_pipeline._fetch("01_topic", tmp_path) is True
    assert "Held photo licences for 01_topic: 12 confirmed at their source, 0 still held" in caplog.text


def test_r5_a_set_without_a_held_photo_is_not_asked_locked_or_written(searches, monkeypatch):
    api = Commons(monkeypatch, [])
    assert fetch.reconfirm_held({"id": "01_topic"}, searches) is None and not (searches / "01_topic").exists()
    clean = {**held(1), "license_verified_at": "2026-12-01T00:00:00+00:00"}
    folder = save_set(searches / "02_topic", [clean, {**held(2), "provider": "commons"}])
    before = sorted(p.name for p in folder.rglob("*"))
    data = (folder / "credits.json").read_bytes()
    assert fetch.reconfirm_held({"id": "02_topic"}, searches) is None
    assert api.calls == [] and (folder / "credits.json").read_bytes() == data
    assert sorted(p.name for p in folder.rglob("*")) == before   # no lock taken


def test_r5_a_set_whose_record_cannot_be_read_is_left_to_the_fetch(searches, monkeypatch):
    api = Commons(monkeypatch, [])
    folder = searches / "01_topic"
    folder.mkdir(parents=True)
    (folder / "credits.json").write_text("{not json", encoding="utf-8")
    assert fetch.reconfirm_held({"id": "01_topic"}, searches) is None and api.calls == []


# ------------------------------------------------------------------------------------------ R6: what is said
@pytest.mark.parametrize("outcome, said", [
    (None, ""),
    ({"confirmed": 0, "held": 0, "stopped": False}, ""),
    ({"confirmed": 12, "held": 0, "stopped": False},
     "Licence confirmed at the source for 12 photos that were held back for rights."),
    ({"confirmed": 1, "held": 0, "stopped": False},
     "Licence confirmed at the source for 1 photo that was held back for rights."),
    ({"confirmed": 8, "held": 4, "stopped": False},
     "Licence confirmed at the source for 8 photos that were held back for rights; 4 more stay held back: "
     "the source did not confirm their licence."),
    ({"confirmed": 8, "held": 1, "stopped": False},
     "Licence confirmed at the source for 8 photos that were held back for rights; 1 more stays held back: "
     "the source did not confirm its licence."),
    ({"confirmed": 0, "held": 4, "stopped": False},
     "4 photos stay held back for rights: the source did not confirm their licence."),
    ({"confirmed": 0, "held": 1, "stopped": False},
     "1 photo stays held back for rights: the source did not confirm its licence."),
    ({"confirmed": 0, "held": 12, "stopped": True},
     "12 photos stay held back for rights: the source could not be asked just now. Fetch again later."),
    ({"confirmed": 50, "held": 1, "stopped": True},
     "Licence confirmed at the source for 50 photos that were held back for rights; 1 more stays held back: "
     "the source could not be asked just now. Fetch again later."),
])
def test_r6_the_result_line_in_plain_words(outcome, said):
    assert telegram_images.held_licences_text(outcome) == said


def test_r6_the_fetch_result_tells_the_operator_only_when_there_were_held_photos(db, searches, monkeypatch):
    from src import control
    handler = control.make_command_handler(db, lambda: None, lambda extra=None: "", assets_dir=searches)
    monkeypatch.setattr(fetch, "fetch_topic", lambda topic, spec, allow_sa, **kw: len(
        credits.load_credits(kw["assets_dir"] / topic["id"])["images"]))
    folder = save_set(searches / "01_topic", [held(n) for n in range(1, 4)])
    Commons(monkeypatch, [page(1), page(2)])
    text, buttons = handler("fetchimages", "1")
    assert text == ("🖼 <b>Photos fetched</b>\n3 eligible photos for <b>Topic 1</b>; review them before a video uses "
                    "them.\nLicence confirmed at the source for 2 photos that were held back for rights; 1 more "
                    "stays held back: the source did not confirm its licence.")
    assert "commons" not in text and "curid" not in text and "1003" not in text   # no file name, no id
    assert [b["callback_data"].partition(":")[0] for row in buttons for b in row][:2] == ["review", "imagehelp"]
    # a set that held none: the result as it always was
    save_set(searches / "02_topic", [{**held(1), "provider": "commons"}])
    text, _ = handler("fetchimages", "2")
    assert text == ("🖼 <b>Photos fetched</b>\n1 eligible photo for <b>Topic 2</b>; review it before a video uses it.")
    assert folder.is_dir()


# --------------------------------------------------------------------------------------- R7: the approval state
def test_r7_a_set_with_a_photo_confirmed_waits_for_review_like_a_set_that_gained_one(searches, monkeypatch):
    folder = save_set(searches / "01_topic", [held(n) for n in range(1, 11)])
    digest = telegram_images.review_digest(folder)
    Commons(monkeypatch, [page(n) for n in range(1, 11)])
    assert fetch.reconfirm_held({"id": "01_topic"}, searches)["confirmed"] == 10
    after = credits.load_credits(folder)
    assert after["reviewed"] is False and after["reviewed_by"] == "operator"   # the rule of a new photo: not approved
    r = image_review.readiness(after["images"], after["reviewed"])
    assert r["usable"] == 10 and r["ready"] is False   # enough photos now, and still not ready until it is approved
    with pytest.raises(credits.StalePhotoSelection):   # an approval card drawn before is stale
        credits.approve_set(folder, 5, digest=digest)
    assert credits.load_credits(folder)["reviewed"] is False


def test_r7_a_set_with_nothing_confirmed_keeps_its_approval(searches, monkeypatch):
    folder = save_set(searches / "01_topic", [held(n) for n in range(1, 4)])
    data = (folder / "credits.json").read_bytes()
    Commons(monkeypatch, [])   # every page gone
    assert fetch.reconfirm_held({"id": "01_topic"}, searches) == {"confirmed": 0, "held": 3, "stopped": False}
    assert (folder / "credits.json").read_bytes() == data   # byte for byte
    assert credits.load_credits(folder)["reviewed"] is True


# ------------------------------------------------------------------------------------------ R8: the record's writer
@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A stand-in app root, as tests/test_qf111_runtime_never_writes_tracked.py: this host's copies go under its
    data/host/, the shipped record stays under assets/."""
    repo = tmp_path / "app"
    (repo / "data").mkdir(parents=True)
    monkeypatch.setattr(config, "BASE_DIR", repo)
    monkeypatch.setattr(config, "HOST_STATE_DIR", repo / "data" / "host", raising=False)
    return repo


def shipped_set(checkout, images):
    folder = checkout / "assets" / "t"
    folder.mkdir(parents=True)
    for image in images:
        (folder / image["file"]).write_bytes(b"photo " + image["file"].encode())
    data = json.dumps({"reviewed": True, "reviewed_by": "operator", "images": images}, indent=2).encode()
    (folder / "credits.json").write_bytes(data)
    return folder, data


def test_r8_the_confirmation_goes_to_this_hosts_record_and_reads_back_as_the_sources(checkout, monkeypatch):
    folder, shipped = shipped_set(checkout, [held(1), held(2)])
    Commons(monkeypatch, [page(1, "CC BY-SA 3.0", "https://creativecommons.org/licenses/by-sa/3.0"), page(2)])
    assert fetch.reconfirm_held({"id": "t"}, checkout / "assets")["confirmed"] == 2
    assert (folder / "credits.json").read_bytes() == shipped   # the release's file is not written
    host = checkout / "data" / "host" / "assets" / "t" / "credits.json"
    assert json.loads(host.read_text(encoding="utf-8"))["images"][0]["license"] == "CC BY-SA 3.0"
    # every reader (load_credits, pool_record) shows the source's credit, not the unconfirmed shipped one's
    for read in (credits.load_credits(folder)["images"], credits.pool_record(folder / "credits.json")["images"]):
        assert (read[0]["license"], read[0]["artist"]) == ("CC BY-SA 3.0", "Author 1")
        assert read[0]["license_url"] == "https://creativecommons.org/licenses/by-sa/3.0"
        assert read[0]["title"] == "Site view 1" and all(im["license_verified_at"] for im in read)
        assert not any(credits.rights_gap(im) for im in read)


def test_r8_a_shipped_entry_confirmed_at_its_source_still_corrects_the_credit(checkout, monkeypatch):
    folder, _ = shipped_set(checkout, [held(1)])
    Commons(monkeypatch, [page(1)])
    fetch.reconfirm_held({"id": "t"}, checkout / "assets")
    corrected = {**held(1), "artist": "A. Person (corrected)", "license_verified_at": "2027-01-05T00:00:00+00:00"}
    (folder / "credits.json").write_text(json.dumps({"images": [corrected]}), encoding="utf-8")
    assert credits.load_credits(folder)["images"][0]["artist"] == "A. Person (corrected)"


def test_r8_a_failed_write_leaves_the_old_record(checkout, monkeypatch):
    from src import host_state
    folder, _ = shipped_set(checkout, [held(1)])
    record = credits.load_credits(folder)
    record["images"][0]["operator_keep"] = True
    credits.save_credits(folder, record)   # this host already has its own record
    host = checkout / "data" / "host" / "assets" / "t" / "credits.json"
    before = host.read_bytes()
    Commons(monkeypatch, [page(1)])

    def refuse(staged, target):
        raise OSError("disk full")

    with monkeypatch.context() as failing:
        failing.setattr(host_state.os, "replace", refuse)
        with pytest.raises(OSError, match="disk full"):
            fetch.reconfirm_held({"id": "t"}, checkout / "assets")
    assert host.read_bytes() == before and not list(host.parent.glob("*.tmp"))
    assert credits.rights_gap(credits.load_credits(folder)["images"][0]) == "licence not confirmed at source"


# ---------------------------------------------------------------------------------------------- R9: a second run
def test_r9_a_second_run_asks_nothing_and_changes_no_file(searches, monkeypatch):
    folder = save_set(searches / "01_topic", [held(n) for n in range(1, 13)])
    api = Commons(monkeypatch, [page(n) for n in range(1, 13)])
    assert fetch.reconfirm_held({"id": "01_topic"}, searches) == {"confirmed": 12, "held": 0, "stopped": False}
    assert len(api.calls) == 1
    files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    stamps = {p.name: p.stat().st_mtime_ns for p in folder.iterdir() if p.is_file()}
    assert fetch.reconfirm_held({"id": "01_topic"}, searches) is None
    assert len(api.calls) == 1
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()} == files
    assert {p.name: p.stat().st_mtime_ns for p in folder.iterdir() if p.is_file()} == stamps


# ----------------------------------------------------------------------- downstream: every reader of the record
def test_the_count_the_sheet_the_caption_credit_and_the_ledger_read_the_confirmed_record(tmp_path, monkeypatch):
    from src import asset_pipeline, control
    assets = tmp_path / "assets"
    monkeypatch.setattr(config, "ASSETS_DIR", assets)
    folder = save_set(assets / "t", [held(n) for n in range(1, 11)])
    run = tmp_path / "run"
    run.mkdir()

    def ledger_record():
        photo = folder / "01_commons.jpg"
        ledger = credits.generate_provenance_ledger(run, {"id": "t"}, {}, photo, media_items=[photo])
        return json.loads(ledger.read_text(encoding="utf-8"))["assets"][0]

    # held: not counted, said on the sheet, unverified at render
    assert "0 of 9 usable" in asset_pipeline.not_ready_reason("t", assets)
    assert "10 held back for rights (licence not confirmed at source)" in control.review_caption(folder)
    assert ledger_record()["rights_status"] == "unverified"

    Commons(monkeypatch, [page(n, artist=f"Photographer {n}") for n in range(1, 11)])
    assert fetch.reconfirm_held({"id": "t"}, assets)["confirmed"] == 10
    record = credits.load_credits(folder)
    # readiness: image_review.readiness (asset_pipeline.pool_readiness, not_ready_reason, the run's pre-check)
    assert image_review.readiness(record["images"], record["reviewed"])["usable"] == 10
    assert "10 of 9 usable" in asset_pipeline.not_ready_reason("t", assets)
    # the photo sheet: control.review_caption (its held line is gone; its licences line counts the credits)
    caption = control.review_caption(folder)
    assert "held back for rights" not in caption and "A video can use 10 of them" in caption
    assert "licences: 0 need no credit, 10 credited in the caption" in caption
    # the caption credit: credits.caption_credit_line names the source's author and licence
    line = credits.caption_credit_line(record)
    assert "Photographer 1 (CC BY-SA 4.0)" in line and "Uploader 1" not in line
    assert credits.asset_attribution(record["images"][0])
    # the provenance ledger: credits.generate_provenance_ledger (rights_status by the same rights_gap)
    in_ledger = ledger_record()
    assert in_ledger["rights_status"] == "verified" and in_ledger["license_verified_at"]
    # the source's author; its licence is the record's own, so the record's licence link stays as stored (fix round 1)
    assert (in_ledger["artist"], in_ledger["license"], in_ledger["license_url"]) == ("Photographer 1", "CC BY-SA 4.0",
                                                                                     BY_SA + "/")
