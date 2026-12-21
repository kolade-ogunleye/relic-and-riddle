"""rc87 "ovconfirm", fix round 1 (independent review of 02b40b4c): what the review found, each as a test that was red
there. The source's answers are the fixtures of tests/test_rc87_ovconfirm.py, here in the form the action API gives a
file's address (with its query); no test makes a request.
"""
import json

import numpy as np
import pytest
from PIL import Image

from scripts import fetch_commons_images as fetch
from src import asset_pipeline, commons, config, credits, image_review, telegram_images
from src import museum_sources as museums
from tests import test_rc87_ovconfirm as source

Commons, held, page, file_url = source.Commons, source.held, source.page, source.file_url
# how the API's imageinfo `url` ends for an original file (the address Openverse gave the held records has no query)
API_QUERY = "?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=original"


def api_page(n, *args, **kwargs):
    """Commons' answer for the file page of held(n), its file's address as the API states it: with the query."""
    answer = page(n, *args, **kwargs)
    answer["imageinfo"][0]["url"] += API_QUERY
    return answer


@pytest.fixture(autouse=True)
def share_alike(monkeypatch):
    monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", True)   # as where the held records are


# ------------------------------------------------------------- F1: the API's address of the same file has a query
def test_f1_the_apis_address_with_its_query_is_the_same_file(monkeypatch):
    api = Commons(monkeypatch, [api_page(n) for n in range(1, 13)])
    records = [held(n) for n in range(1, 13)]
    addresses = [record["download_url"] for record in records]
    outcome = museums.reconfirm_openverse(records)
    assert (outcome["confirmed"], outcome["held"], outcome["stopped"]) == (12, 0, False)   # 12 of 12 (0 of 12 before)
    assert all(record["license_verified_at"] for record in records) and len(api.calls) == 1
    assert [record["download_url"] for record in records] == addresses   # the record's own address is not rewritten


@pytest.mark.parametrize("other", ["https://upload.wikimedia.org/wikipedia/commons/a/ab/Site_view_{n}_(cropped).jpg",
                                   "https://upload.wikimedia.org/wikipedia/commons/c/cd/Site_view_{n}.jpg",
                                   "https://uploads.example.org/wikipedia/commons/a/ab/Site_view_{n}.jpg",
                                   "http://upload.wikimedia.org/wikipedia/commons/a/ab/Site_view_{n}.jpg"])
def test_f1_another_path_host_or_scheme_is_another_file(monkeypatch, other):
    Commons(monkeypatch, [api_page(n, url=other.format(n=n)) for n in range(1, 13)])
    records = [held(n) for n in range(1, 13)]
    before = json.dumps(records)
    outcome = museums.reconfirm_openverse(records)
    assert (outcome["confirmed"], outcome["held"]) == (0, 12) and json.dumps(records) == before


def test_f1_a_query_on_the_records_side_is_ignored_too(monkeypatch):
    Commons(monkeypatch, [page(1), api_page(2)])
    records = [held(1, download_url=file_url("Site_view_1.jpg") + "?download"),
               held(2, download_url=file_url("Site_view_2.jpg") + API_QUERY)]
    assert museums.reconfirm_openverse(records)["confirmed"] == 2


def test_f1_a_page_named_by_title_is_compared_the_same_way(monkeypatch):
    Commons(monkeypatch, [api_page(1)])
    record = held(1, source_url="https://commons.wikimedia.org/wiki/File:Site_view_1.jpg")
    assert museums.reconfirm_openverse([record])["confirmed"] == 1 and record["license_verified_at"]


@pytest.mark.parametrize("link", ["https://commons.wikimedia.org/wiki/File:Site_view_1.jpg",
                                  "https://commons.wikimedia.org/w/index.php?curid=1001"])
def test_f1_a_new_search_still_compares_the_whole_address(monkeypatch, link):
    # must not change (green before this round too): a search result is held to the address its source states, whole
    Commons(monkeypatch, [api_page(1, "CC BY 4.0")])
    item = {"foreign_landing_url": link, "url": file_url("Site_view_1.jpg")}
    assert museums._verify_openverse_source(item) is None
    whole = {**item, "url": file_url("Site_view_1.jpg") + API_QUERY}
    assert museums._verify_openverse_source(whole)["license"] == "CC BY 4.0"


def test_f1_one_stripping_for_the_line_search_and_the_re_confirm():
    from src import beat_images
    row = {"title": "T", "source_url": "https://example.org/page",
           "download_url": file_url("Site_view_1.jpg") + API_QUERY}
    assert commons.without_query(row["download_url"]) == file_url("Site_view_1.jpg")
    assert beat_images._source_names(row) == {"T", "https://example.org/page", file_url("Site_view_1.jpg")}
    assert commons.without_query(None) == "" and commons.without_query(file_url("a.jpg")) == file_url("a.jpg")


# ------------------------------------------------- F2: a release's withdrawal reaches a photo this host confirmed
@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A stand-in app root (as tests/test_rc87_ovconfirm_job.py): this host's copies go under its data/host/, the
    shipped record stays under assets/."""
    repo = tmp_path / "app"
    (repo / "data").mkdir(parents=True)
    monkeypatch.setattr(config, "BASE_DIR", repo)
    monkeypatch.setattr(config, "HOST_STATE_DIR", repo / "data" / "host", raising=False)
    return repo


def ship(checkout, images):
    """The release's record of a set (written again: the next release's)."""
    folder = checkout / "assets" / "t"
    folder.mkdir(parents=True, exist_ok=True)
    for image in images:
        (folder / image["file"]).write_bytes(b"photo " + image["file"].encode())
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "reviewed_by": "operator", "images": images}),
                                         encoding="utf-8", newline="\n")
    return folder


def reads(folder):
    """What every reader of the record sees for the set's first photo, and what a post is told about it."""
    entry = credits.load_credits(folder)["images"][0]
    assert credits.pool_record(folder / "credits.json")["images"][0] == entry
    return entry, credits.rights_gap(entry), credits.withdrawn_credit(folder / entry["file"])


BY_SA_3 = "https://creativecommons.org/licenses/by-sa/3.0"
WITHDRAWALS = {"no licence": {"license": "", "license_url": ""},
               "a refused licence": {"license": "CC BY-NC 4.0",
                                     "license_url": "https://creativecommons.org/licenses/by-nc/4.0/"},
               "all rights reserved": {"license": "All rights reserved", "license_url": ""}}
# what the source states: the record's own licence and author, or another licence and author
SOURCES = {"as the record": lambda: page(1, artist="Uploader 1"),
           "otherwise": lambda: page(1, "CC BY-SA 3.0", BY_SA_3, artist="Another Name")}


@pytest.mark.parametrize("stated", list(SOURCES))
@pytest.mark.parametrize("withdrawal", list(WITHDRAWALS))
def test_f2_a_releases_withdrawal_reaches_a_photo_this_host_confirmed(checkout, monkeypatch, withdrawal, stated):
    folder = ship(checkout, [held(1)])
    api = Commons(monkeypatch, [SOURCES[stated]()])
    assert fetch.reconfirm_held({"id": "t"}, checkout / "assets")["confirmed"] == 1
    entry, gap, withdrawn = reads(folder)
    assert entry["license_verified_at"] and (gap, withdrawn) == ("", "")
    ship(checkout, [{**held(1), **WITHDRAWALS[withdrawal]}])   # the next release withdraws it (it carries no stamp)
    entry, gap, withdrawn = reads(folder)
    assert entry["license"] == WITHDRAWALS[withdrawal]["license"] and entry["artist"] == "Uploader 1"
    assert gap == "licence not accepted" and withdrawn   # as before this host could confirm a photo
    # and no later Fetch undoes it: the withdrawn photo is not asked about, and stays withdrawn
    asked = len(api.calls)
    assert fetch.reconfirm_held({"id": "t"}, checkout / "assets") is None and len(api.calls) == asked
    assert reads(folder)[1:] == ("licence not accepted", withdrawn)


@pytest.mark.parametrize("withdrawal", list(WITHDRAWALS))
def test_f2_a_photo_the_release_withdrew_is_never_asked_about(checkout, monkeypatch, withdrawal):
    folder = ship(checkout, [{**held(1), **WITHDRAWALS[withdrawal]}, held(2)])
    api = Commons(monkeypatch, [page(1), page(2)])
    outcome = fetch.reconfirm_held({"id": "t"}, checkout / "assets")
    assert (outcome["confirmed"], outcome["held"]) == (1, 0) and [c["pageids"] for c in api.calls] == ["1002"]
    entry, gap, withdrawn = reads(folder)
    assert "license_verified_at" not in entry and gap == "licence not accepted" and withdrawn


def test_f2_the_three_withdrawals_read_as_before_on_a_confirmed_entry(tmp_path):
    # the review's reproduction (D1), on the merge itself: a host entry confirmed at its source, a shipped entry
    host = {**held(1), "artist": "Author 1", "license_url": BY_SA_3, "license": "CC BY-SA 3.0",
            "license_verified_at": "2026-12-21T00:00:00+00:00", "license_verification_source": held(1)["source_url"],
            credits.REPLACED_AT_SOURCE: {"artist": "Uploader 1", "license": "CC BY-SA 4.0",
                                         "license_url": held(1)["license_url"]},
            credits.STATED_AT_SOURCE: {"artist": "Author 1", "license": "CC BY-SA 3.0", "license_url": BY_SA_3}}
    shipped = tmp_path / "credits.json"

    def merged(over):
        shipped.write_text(json.dumps({"images": [{**held(1), **over}]}), encoding="utf-8")
        return credits.with_shipped_attribution({"images": [dict(host)]}, shipped)["images"][0]

    read = [merged(over) for over in WITHDRAWALS.values()]
    assert [credits.rights_gap(entry) for entry in read] == ["licence not accepted"] * 3   # 3 of 3
    assert [(entry["license"], entry["artist"]) for entry in read] == [
        (over["license"], "Uploader 1") for over in WITHDRAWALS.values()]
    assert not any(credits.license_allowed(entry["license"], allow_share_alike=True) for entry in read)
    # the shipped entry as it was when the photo was confirmed: the source's statement stands
    same = merged({})
    assert (same["license"], same["license_url"], same["artist"]) == ("CC BY-SA 3.0", BY_SA_3, "Author 1")
    assert credits.rights_gap(same) == ""


@pytest.mark.parametrize("change", [{"artist": "A. Person (corrected)"}, {"license": "CC BY 4.0"},
                                    {"license_url": "https://creativecommons.org/licenses/by-sa/4.0/deed.en"}])
def test_f2_a_shipped_entry_changed_since_reads_as_the_release_states(checkout, monkeypatch, change):
    folder = ship(checkout, [held(1)])
    Commons(monkeypatch, [SOURCES["otherwise"]()])
    fetch.reconfirm_held({"id": "t"}, checkout / "assets")
    assert reads(folder)[0]["artist"] == "Another Name"
    ship(checkout, [{**held(1), **change}])   # a correction without a stamp: the release's own, as before
    entry = reads(folder)[0]
    shipped = {**held(1), **change}
    assert [entry[k] for k in credits.SOURCE_STATED_FIELDS] == [shipped[k] for k in credits.SOURCE_STATED_FIELDS]


def test_f2_an_unchanged_shipped_entry_still_reads_as_the_source_states(checkout, monkeypatch):
    folder = ship(checkout, [held(1)])
    Commons(monkeypatch, [SOURCES["otherwise"]()])
    fetch.reconfirm_held({"id": "t"}, checkout / "assets")
    ship(checkout, [held(1)])   # the next release ships the same entry
    entry, gap, withdrawn = reads(folder)
    assert (entry["license"], entry["license_url"], entry["artist"]) == ("CC BY-SA 3.0", BY_SA_3, "Another Name")
    assert (gap, withdrawn) == ("", "") and entry["license_verified_at"]
    assert entry[credits.REPLACED_AT_SOURCE] == {"artist": "Uploader 1", "license": "CC BY-SA 4.0",
                                                 "license_url": held(1)["license_url"]}


# --------------------------------------- F3: a booked post is not reworded by a confirmation that states the same
# The held records' shapes: Openverse's licence links end with a slash, the licence link Commons states does not.
REAL_SHAPES = [("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0"),
               ("CC BY-SA 3.0", "https://creativecommons.org/licenses/by-sa/3.0"),
               ("CC BY-SA 2.0", "https://creativecommons.org/licenses/by-sa/2.0"),
               ("CC BY 2.0", "https://creativecommons.org/licenses/by/2.0")]
SAME_AUTHORS = ["Uploader {n}", '<a href="//commons.wikimedia.org/wiki/User:Uploader_{n}" title="User:Uploader {n}">'
                                "Uploader {n}</a>", "Uploader  {n}"]   # the record's author, as a source words it


def shape(n):
    return REAL_SHAPES[n % len(REAL_SHAPES)]


def booked(folder, photos):
    """What a carousel's caption and a Story's frame check read for `photos` at post time, through their own builders:
    multi_format.carousel_credits and story_credit_report, on slides and frames drawn before (their layout records)."""
    from src import multi_format, still_layout
    run = folder.parent / "run"
    slides = []
    for kind in ("carousel", "stories"):
        (run / kind).mkdir(parents=True, exist_ok=True)
        stills = [run / kind / f"{kind}_{i:02d}.jpg" for i, _ in enumerate(photos, 1)]
        (run / kind / still_layout.SIDECAR).write_text(json.dumps(
            {still.name: {"recipe": {"photo": str(photo)}} for still, photo in zip(stills, photos, strict=True)}),
            encoding="utf-8")
        slides.append(stills)
    drawn = run / "stories" / "layout.json"
    if not drawn.is_file():   # each frame's credit as it was drawn: the lines its photo needed then
        drawn.write_text(json.dumps([{"frame": frame.name, "photo_credit": {
            "lines": (lines := multi_format.story_credit(photo)["lines"]), "drawn": lines, "fits": True, "px": 26,
            "complete": True, "contrast": 21.0}} for frame, photo in zip(slides[1], photos, strict=True)]),
            encoding="utf-8")
    return multi_format.carousel_credits(slides[0])[0], multi_format.story_credit_report(slides[1])


def test_f3_a_source_stating_the_same_author_and_licence_rewords_no_credit_line(tmp_path, monkeypatch):
    from tests.test_rc87_ovconfirm_job import save_set
    count = 12
    images = [held(n, shape(n)[0], license_url=shape(n)[1] + "/") for n in range(1, count + 1)]
    folder = save_set(tmp_path / "assets" / "01_topic", images)
    photos = [folder / image["file"] for image in images]
    lines, stories = booked(folder, photos)
    assert len([line for line in lines if line.startswith("\U0001f4f7 Uploader")]) == count
    assert len(stories["credited"]) == count and stories["problems"] == []
    fingerprint = json.dumps([(im["artist"], im["license"], im["license_url"]) for im in images])
    Commons(monkeypatch, [page(n, *shape(n), artist=SAME_AUTHORS[n % 3].format(n=n)) for n in range(1, count + 1)])
    assert fetch.reconfirm_held({"id": "01_topic"}, tmp_path / "assets")["confirmed"] == count
    after = credits.load_credits(folder)["images"]
    assert all(im["license_verified_at"] for im in after)
    # post time: 0 credit lines changed (every line changed before), and every Story frame still carries its credit
    lines_after, stories_after = booked(folder, photos)
    assert sum(1 for a, b in zip(lines, lines_after, strict=True) if a != b) == 0 and lines_after == lines
    assert stories_after == stories
    # the record: licence link (closing slash included) and author exactly as stored; the source replaced nothing
    assert json.dumps([(im["artist"], im["license"], im["license_url"]) for im in after]) == fingerprint
    assert not any("license_verification_replaced" in im for im in after)


def test_f3_another_licence_or_author_is_still_the_sources(monkeypatch):
    Commons(monkeypatch, [page(1, "CC BY-SA 3.0", REAL_SHAPES[1][1]), page(2, artist="Another Name"),
                          page(3, artist="Uploader 3")])
    records = [held(1), held(2), held(3, license_url="")]
    assert museums.reconfirm_openverse(records)["confirmed"] == 3
    assert (records[0]["license"], records[0]["license_url"]) == ("CC BY-SA 3.0", REAL_SHAPES[1][1])
    assert (records[1]["artist"], records[1]["license_url"]) == ("Another Name", held(2)["license_url"])
    assert records[1][credits.REPLACED_AT_SOURCE] == {"artist": "Uploader 2"}
    # a record with no licence link takes the one its source gives
    assert records[2]["license_url"] == REAL_SHAPES[0][1] and records[2]["artist"] == "Uploader 3"


def test_f3_an_author_the_credit_already_prints_is_kept_as_stored(monkeypatch):
    stated = {"license": "CC BY-SA 4.0", "license_url": REAL_SHAPES[0][1], "license_verified_at": "now",
              "license_verification_source": "there"}
    record = held(1, artist="Photo by Jane Roe")
    assert museums._record_confirmation(record, {**stated, "artist": "Jane Roe"}) is True
    assert record["artist"] == "Photo by Jane Roe" and record["license_url"] == held(1)["license_url"]
    unnamed = held(2, artist="Unknown")   # a record that names nobody takes the source's author
    assert museums._record_confirmation(unnamed, {**stated, "artist": "Jane Roe"}) is True
    assert unnamed["artist"] == "Jane Roe" and credits.rights_gap(unnamed) == ""


# ------------------------------- F4: a confirmed photo is a photo the set gained by a fetch, on every path
# The review's reproductions (D3), with the real functions; the child fetch runs in process (asset_pipeline._fetch
# starts scripts/fetch_commons_images.py main(): reconfirm_held, then a search that adds nothing here).
REAL_ENSURE_POOL = asset_pipeline.ensure_pool   # tests/conftest.py replaces it for every test; these opt in
TOPIC = {"id": "01_topic", "title": "Topic 1"}
WORDINGS = {"the record's wording": "Uploader {n}", "another wording": "Author {n}"}


def usable(n):
    return {**held(n), "provider": "commons", "source_url": f"https://commons.wikimedia.org/wiki/File:Site_view_{n}.jpg"}


def reviewed_set(folder, images, **record):
    """A set as a review left it: real files, the hashes of those files, a verdict for each photo's bytes and the
    review's fingerprint of the set."""
    folder.mkdir(parents=True, exist_ok=True)
    for i, image in enumerate(images):
        pixels = np.random.default_rng(i).integers(0, 256, (48, 64, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / image["file"])
    credits.save_credits(folder, {"images": [{**image, "operator_keep": False} for image in images],
                                  "reviewed": True, **record})
    pool = asset_pipeline._load_pool(folder)   # the hashes of the real files, as a review records them
    for image in pool["images"]:
        image["vision_review"] = {**image["vision_review"], "sha256": image["source_sha256"], "kept": True}
    pool["review_fingerprint"] = image_review.pool_fingerprint(pool["images"])
    credits.save_credits(folder, pool)
    return folder


def state(folder, assets):
    record = credits.load_credits(folder)
    return {"reviewed": record["reviewed"], "reviewed_by": record.get("reviewed_by"),
            "usable": image_review.readiness(record["images"], record["reviewed"])["usable"],
            "ready": asset_pipeline.pool_ready(folder.name, assets),
            "confirmed": sum(1 for image in record["images"] if image.get("license_verified_at"))}


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    """The automatic path, for real: ensure_pool as it is, its child fetch in process, no model and no network."""
    import socket
    assets, fetches = tmp_path / "assets", []

    def child(tid, assets_dir, target=None):
        fetches.append(tid)
        fetch.reconfirm_held({"id": tid}, assets_dir)
        return True

    monkeypatch.setattr(asset_pipeline, "ensure_pool", REAL_ENSURE_POOL)
    monkeypatch.setattr(asset_pipeline, "_fetch", child)
    monkeypatch.setattr(image_review, "_verdicts", lambda *a, **k: pytest.fail("a vision model was asked"))
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: pytest.fail("a network connection"))
    return assets, fetches


def ready_set(assets, by="vision", usable_photos=9, held_photos=3):
    total = usable_photos + held_photos
    return reviewed_set(assets / "01_topic", [usable(n) for n in range(1, usable_photos + 1)]
                        + [held(n) for n in range(usable_photos + 1, total + 1)], reviewed_by=by)


def the_source(monkeypatch, wording, numbers=range(10, 13)):
    return Commons(monkeypatch, [page(n, artist=WORDINGS[wording].format(n=n)) for n in numbers])


@pytest.mark.parametrize("wording", list(WORDINGS))
def test_f4_the_nightly_pass_leaves_a_ready_set_ready_and_so_does_the_next_run_start(pipeline, monkeypatch, wording):
    assets, fetches = pipeline
    folder = ready_set(assets)
    assert state(folder, assets) == {"reviewed": True, "reviewed_by": "vision", "usable": 9, "ready": True,
                                     "confirmed": 0}
    the_source(monkeypatch, wording)
    assert asset_pipeline.ensure_pool(TOPIC, assets, refresh=True) is True   # main._prebuild_fact_sheets, nightly
    # judged again by the automatic review in the same pass, from the stored verdicts: approved by it, 12 usable
    assert state(folder, assets) == {"reviewed": True, "reviewed_by": "vision", "usable": 12, "ready": True,
                                     "confirmed": 3}
    assert asset_pipeline.ensure_pool(TOPIC, assets) is True and len(fetches) == 1   # the next run start
    assert asset_pipeline.first_ready([TOPIC], assets) == TOPIC


@pytest.mark.parametrize("wording", list(WORDINGS))
def test_f4_no_run_in_progress_is_stopped_before_the_voice(pipeline, monkeypatch, wording):
    """main.PipelineCoordinator._photo_pool_gate, the real method, on a script of 12 photo beats: the run chose this
    topic because it was ready, and the refill before the voice confirms its three held photos."""
    import main
    from src import scene_planner
    assets, fetches = pipeline
    folder = ready_set(assets)
    the_source(monkeypatch, wording)
    monkeypatch.setattr(main, "ASSETS_DIR", assets)
    monkeypatch.setattr(asset_pipeline, "ASSETS_DIR", assets)
    monkeypatch.setattr(scene_planner, "estimated_photo_beats", lambda *a: 12)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)

    class Run:
        class db:
            @staticmethod
            def update_run(*a, **k):
                pytest.fail("the run was stopped")

    main.PipelineCoordinator._photo_pool_gate(Run(), TOPIC, "run_1", {"narration_script": "word " * 300})   # no raise
    assert len(fetches) == 1 and asset_pipeline.pool_ready("01_topic", assets, beats=[{}] * 12)
    assert state(folder, assets) == {"reviewed": True, "reviewed_by": "vision", "usable": 12, "ready": True,
                                     "confirmed": 3}


def test_f4_both_wordings_of_the_author_end_the_same(pipeline, monkeypatch):
    assets, _ = pipeline
    ended = []
    for wording in WORDINGS:
        folder = ready_set(assets / wording.replace(" ", "_").replace("'", ""))
        the_source(monkeypatch, wording)
        answer = asset_pipeline.ensure_pool(TOPIC, folder.parent, refresh=True)
        ended.append((answer, state(folder, folder.parent)))
    assert ended[0] == ended[1] and ended[0][0] is True   # 2 of 2: no string coincidence decides


def test_f4_a_set_the_review_held_is_judged_again_as_after_a_fetch(pipeline, monkeypatch):
    # the shape of the stuck topic: the automatic review held the set at 3 usable (12 held for their licence), and
    # its fingerprint says "unchanged since" for as long as no photo is added
    assets, _ = pipeline
    folder = ready_set(assets, usable_photos=3, held_photos=12)
    record = credits.load_credits(folder)
    record.update(reviewed=False, reviewed_by=None)
    credits.save_credits(folder, record)
    the_source(monkeypatch, "the record's wording", range(4, 16))
    skipped = []
    assert asset_pipeline.first_ready([TOPIC], assets, skipped=skipped) == TOPIC and skipped == []
    assert state(folder, assets) == {"reviewed": True, "reviewed_by": "vision", "usable": 15, "ready": True,
                                     "confirmed": 12}


def test_f4_only_the_automatic_reviews_own_decision_approves(pipeline, monkeypatch):
    assets, _ = pipeline
    # after the confirmation the set has 8 usable photos: the review would not approve it, so nothing does
    folder = ready_set(assets, usable_photos=5, held_photos=3)
    record = credits.load_credits(folder)
    record.update(reviewed=False, reviewed_by=None)
    credits.save_credits(folder, record)
    the_source(monkeypatch, "another wording", range(6, 9))
    assert asset_pipeline.ensure_pool(TOPIC, assets) is False
    after = state(folder, assets)
    assert (after["reviewed"], after["reviewed_by"], after["usable"], after["confirmed"]) == (False, None, 8, 3)
    # and the re-confirmation by itself (the bot's Fetch makes no review) never approves: the set waits
    other = reviewed_set(assets / "02_topic", [held(n) for n in range(1, 13)], reviewed_by="vision")
    Commons(monkeypatch, [page(n) for n in range(1, 13)])
    assert fetch.reconfirm_held({"id": "02_topic"}, assets)["confirmed"] == 12
    waiting = credits.load_credits(other)
    assert waiting["reviewed"] is False and "review_fingerprint" not in waiting


def test_f4_after_the_bots_fetch_a_set_the_review_approved_is_judged_at_the_next_run_start(pipeline, monkeypatch):
    assets, _ = pipeline
    folder = ready_set(assets)
    the_source(monkeypatch, "the record's wording")
    assert fetch.reconfirm_held(TOPIC, assets)["confirmed"] == 3   # the bot's Fetch: its job runs no review
    assert state(folder, assets) == {"reviewed": False, "reviewed_by": "vision", "usable": 12, "ready": False,
                                     "confirmed": 3}
    assert asset_pipeline.first_ready([TOPIC], assets) == TOPIC    # the next run start: the automatic review decides
    assert state(folder, assets) == {"reviewed": True, "reviewed_by": "vision", "usable": 12, "ready": True,
                                     "confirmed": 3}


@pytest.mark.parametrize("entry", ["run start", "nightly", "run in progress, 12 beats"])
def test_f4_the_automatic_path_never_reaches_an_operators_set(pipeline, monkeypatch, entry):
    # must not change (green before this round too)
    assets, fetches = pipeline
    folder = ready_set(assets, by="operator")
    the_source(monkeypatch, "the record's wording")
    kwargs = {"run start": {}, "nightly": {"refresh": True}, "run in progress, 12 beats": {"beats": [{}] * 12}}[entry]
    asset_pipeline.ensure_pool(TOPIC, assets, **kwargs)
    assert fetches == [] and state(folder, assets) == {"reviewed": True, "reviewed_by": "operator", "usable": 9,
                                                       "ready": True, "confirmed": 0}


def test_f4_after_the_bots_fetch_an_operators_set_waits_for_the_operator_and_is_told(db, pipeline, monkeypatch):
    from src import control
    assets, _ = pipeline
    topics = assets.parent / "topics"
    topics.mkdir()
    (topics / "image_queries.json").write_text(json.dumps({"01_topic": {"keywords": ["site"], "queries": ["site"]}}))
    monkeypatch.setattr(config, "TOPICS_DIR", topics)
    monkeypatch.setattr(image_review, "screen_unchecked", lambda *a: None)
    monkeypatch.setattr(fetch, "fetch_topic", lambda topic, spec, allow_sa, **kw: len(
        credits.load_credits(kw["assets_dir"] / topic["id"])["images"]))
    folder = ready_set(assets, by="operator")
    the_source(monkeypatch, "another wording")
    handler = control.make_command_handler(db, lambda: None, lambda extra=None: "", assets_dir=assets)
    text, _ = handler("fetchimages", "1")
    assert state(folder, assets) == {"reviewed": False, "reviewed_by": "operator", "usable": 12, "ready": False,
                                     "confirmed": 3}
    assert "review them before a video uses them" in text
    assert "Licence confirmed at the source for 3 photos that were held back for rights." in text
    assert asset_pipeline.not_ready_reason("01_topic", assets).startswith("held by you")
    # and the automatic review leaves the operator's set as it is: it waits for the operator
    assert image_review.review_pool(TOPIC, folder)["status"] == "operator decision stands"
    assert asset_pipeline.ensure_pool(TOPIC, assets) is False and credits.load_credits(folder)["reviewed"] is False


# --------------------------------------------------- F5: what counts as confirmed, and what is said of the rest
def counts(confirmed, held, stopped=False, unchecked=0, other_hold=0):
    return {"confirmed": confirmed, "held": held, "unchecked": unchecked, "other_hold": other_hold, "stopped": stopped}


def test_f5_a_photo_another_rights_check_still_holds_is_not_counted_and_keeps_the_sets_approval(tmp_path, monkeypatch):
    from tests.test_rc87_ovconfirm_job import save_set
    # neither the record nor its source gives the licence's link: confirmed at its source, and still held
    folder = save_set(tmp_path / "assets" / "01_topic", [held(1, license_url=""), held(2, license_url="")],
                      review_fingerprint="as reviewed")
    api = Commons(monkeypatch, [page(1, link=""), page(2, link="")])
    outcome = fetch.reconfirm_held({"id": "01_topic"}, tmp_path / "assets")
    assert outcome == counts(0, 2, other_hold=2)
    after = credits.load_credits(folder)
    assert [credits.rights_gap(image) for image in after["images"]] == ["no licence link"] * 2
    assert all(image["license_verified_at"] for image in after["images"])   # the source's answer is kept
    assert after["reviewed"] is True and after["review_fingerprint"] == "as reviewed"   # no usable photo changed
    assert telegram_images.held_licences_text(outcome) == (
        "2 photos stay held back for rights: the source confirmed their licence, and another rights check still "
        "holds them.")
    assert fetch.reconfirm_held({"id": "01_topic"}, tmp_path / "assets") is None and len(api.calls) == 1   # asked once


def test_f5_photos_that_could_not_be_checked_are_said_so(monkeypatch, capsys, tmp_path):
    from tests.test_rc87_ovconfirm_job import save_set
    monkeypatch.setattr(config, "FLICKR_API_KEY", "", raising=False)
    monkeypatch.setattr(museums, "_get", lambda *a, **k: pytest.fail("nothing can be asked without a key"))
    images = [held(1, "CC BY 2.0", source_url="https://www.flickr.com/photos/someone/123/",     # no key
                   download_url="https://live.staticflickr.com/12/123_secret.jpg"),
              held(2, source_url="https://photos.example.org/item/2"),                           # another aggregator
              held(3, download_url=file_url("Site_view_3_(cropped).jpg")),                       # another address
              held(4, source_url="https://commons.wikimedia.org/wiki/File:Site_view_4.jpg",
                   download_url=file_url("Site_view_4_(cropped).jpg"))]                          # the same, by title
    folder = save_set(tmp_path / "assets" / "01_topic", images)
    data = credits.load_credits(folder)
    Commons(monkeypatch, [api_page(3), api_page(4)])
    outcome = fetch.reconfirm_held({"id": "01_topic"}, tmp_path / "assets")
    assert outcome == counts(0, 4, unchecked=4) and credits.load_credits(folder) == data
    said = telegram_images.held_licences_text(outcome)
    assert said == "4 photos stay held back for rights: they could not be checked at their source."
    assert "did not confirm" not in said
    assert "0 confirmed at their source, 4 still held (4 could not be checked at a source)" in capsys.readouterr().out


def test_f5_a_source_that_answers_for_the_file_and_refuses_did_not_confirm(monkeypatch):
    Commons(monkeypatch, [api_page(1, "CC BY-NC 4.0"), api_page(3, artist="Unknown")])   # page 2 is gone
    outcome = museums.reconfirm_openverse([held(1), held(2), held(3)])
    assert outcome == counts(0, 3)
    assert telegram_images.held_licences_text(outcome) == (
        "3 photos stay held back for rights: the source did not confirm their licence.")


@pytest.mark.parametrize("outcome, said", [
    (counts(0, 1, unchecked=1), "1 photo stays held back for rights: it could not be checked at its source."),
    (counts(3, 2, unchecked=2), "Licence confirmed at the source for 3 photos that were held back for rights; 2 more "
                                "stay held back: they could not be checked at their source."),
    (counts(3, 1, other_hold=1), "Licence confirmed at the source for 3 photos that were held back for rights; 1 more "
                                 "stays held back: the source confirmed its licence, and another rights check still "
                                 "holds it."),
    (counts(8, 6, unchecked=3, other_hold=1),
     "Licence confirmed at the source for 8 photos that were held back for rights; 6 more stay held back: 3 could not "
     "be checked at their source, the source did not confirm the licence of 2, another rights check still holds 1."),
    (counts(0, 3, unchecked=1), "3 photos stay held back for rights: 1 could not be checked at its source, the source "
                                "did not confirm the licence of 2."),
    (counts(0, 5, stopped=True, unchecked=2),
     "5 photos stay held back for rights: the source could not be asked just now. Fetch again later."),
    (counts(2, 0), "Licence confirmed at the source for 2 photos that were held back for rights."),
])
def test_f5_the_result_line_says_why_each_photo_is_still_held(outcome, said):
    assert telegram_images.held_licences_text(outcome) == said


# ------------------------------------------------------------ F6: one predicate for "a held Openverse record"
def test_f6_the_hold_and_the_re_confirmation_share_one_predicate(monkeypatch):
    shapes = [held(1), {**held(2), "license_verified_at": "2026-12-01T00:00:00+00:00"},
              {**held(3), "provider": "commons"}, {**held(4), "provider": "met"}, held(5, "CC BY 2.0")]
    for record in shapes:   # no behaviour change: held for this reason exactly when its source is to be asked
        assert (credits._evidence_gap(record) == "licence not confirmed at source") is museums.unconfirmed(record) \
            is credits.unconfirmed_at_source(record)
    assert [museums.unconfirmed(record) for record in shapes] == [True, False, False, False, True]
    assert not museums.unconfirmed(None) and not museums.unconfirmed("x")
    monkeypatch.setattr(credits, "unconfirmed_at_source", lambda record: False)   # the one place both read
    assert credits._evidence_gap(held(1)) == "" and museums.unconfirmed(held(1)) is False
