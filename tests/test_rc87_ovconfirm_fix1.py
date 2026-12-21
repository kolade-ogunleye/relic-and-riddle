"""rc87 "ovconfirm", fix round 1 (independent review of 02b40b4c): what the review found, each as a test that was red
there. The source's answers are the fixtures of tests/test_rc87_ovconfirm.py, here in the form the action API gives a
file's address (with its query); no test makes a request.
"""
import json

import pytest

from scripts import fetch_commons_images as fetch
from src import commons, config, credits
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
    assert museums._verify_openverse_source({**item, "url": file_url("Site_view_1.jpg") + API_QUERY})["license"] == "CC BY 4.0"


def test_f1_one_stripping_for_the_line_search_and_the_re_confirm():
    from src import beat_images
    row = {"title": "T", "source_url": "https://example.org/page", "download_url": file_url("Site_view_1.jpg") + API_QUERY}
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
                                         "license_url": held(1)["license_url"]}}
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
