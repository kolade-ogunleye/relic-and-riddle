"""rc87 "ovconfirm", fix round 1 (independent review of 02b40b4c): what the review found, each as a test that was red
there. The source's answers are the fixtures of tests/test_rc87_ovconfirm.py, here in the form the action API gives a
file's address (with its query); no test makes a request.
"""
import json

import pytest

from src import commons, config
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
