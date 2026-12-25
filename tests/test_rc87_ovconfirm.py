"""rc87 "ovconfirm": a held Openverse photo's licence is read again at its own source page (the reading itself:
museum_sources.reconfirm_openverse and the landing link by page id; the fetch job is tests/test_rc87_ovconfirm_job.py).

Production, 2026-12-21: 31 photos in 4 topics were held for good ("licence not confirmed at source"): they were fetched
before a result was checked at its source, nothing asked again, and their landing link (Commons' ?curid=<page id>)
was a form the check could not read. Every answer here is a recorded-shape fixture (the action API's query answer for
page ids: pages keyed by id, imageinfo with extmetadata); no test makes a request.
"""
import copy
import json
import logging
import random
from unittest.mock import Mock

import pytest
import requests

from src import commons, config, credits
from src import museum_sources as museums

BY_SA = "https://creativecommons.org/licenses/by-sa/4.0"
VERDICT = {"shows_topic": "yes", "usable": True, "safe": True, "reason": "fixture"}


def _bits(seed, size):
    return f"{random.Random(seed).getrandbits(size):0{size // 4}x}"   # far apart: no two photos read as duplicates


def file_url(name):
    return f"https://upload.wikimedia.org/wikipedia/commons/a/ab/{name}"


def held(n, licence="CC BY-SA 4.0", **over):
    """A record as production holds them: Openverse's curid landing link, the file on upload.wikimedia.org, no
    confirmation; the keys the 31 records carry."""
    return {"title": f"Site view {n}", "download_url": file_url(f"Site_view_{n}.jpg"),
            "source_url": f"https://commons.wikimedia.org/w/index.php?curid={1000 + n}", "artist": f"Uploader {n}",
            "license": licence, "license_url": BY_SA + "/", "provider": "openverse", "year": None,
            "file": f"{n:02d}_commons.jpg", "vision_review": dict(VERDICT), "operator_keep": n % 2 == 0,
            "shot_class": ("wide", "interior", "detail")[n % 3], "phash": _bits(n, 64), "dhash": _bits(n + 500, 64),
            "source_sha256": _bits(n, 256), **over}


def page(n, licence="CC BY-SA 4.0", link=BY_SA, artist=None, **info):
    """Commons' answer for the file page of held(n): what the source states."""
    meta = {"LicenseShortName": {"value": licence}, "Artist": {"value": artist or f"Author {n}"}}
    if link:
        meta["LicenseUrl"] = {"value": link}
    return {"pageid": 1000 + n, "ns": 6, "title": f"File:Site view {n}.jpg", "imageinfo": [{
        "width": 4000, "height": 3000, "size": 2_000_000, "mime": "image/jpeg", "url": file_url(f"Site_view_{n}.jpg"),
        "descriptionurl": f"https://commons.wikimedia.org/wiki/File:Site_view_{n}.jpg", "extmetadata": meta, **info}]}


def counts(confirmed, held, stopped=False, unchecked=0, other_hold=0):
    """reconfirm_openverse's answer: of the photos still held, `unchecked` could not be checked at a source and
    `other_hold` were confirmed there and are held by another rights check (fix round 1)."""
    return {"confirmed": confirmed, "held": held, "unchecked": unchecked, "other_hold": other_hold, "stopped": stopped}


class Commons:
    """commons._get's stand-in: answers a page-id query from `pages` (an id it does not hold is "missing", as the
    API answers a deleted page), and records every request."""

    def __init__(self, monkeypatch, pages, fail_from=None, error=None):
        self.pages = {p["pageid"]: p for p in pages}
        self.calls, self.fail_from = [], fail_from
        self.error = error or requests.HTTPError("429 Client Error: Too Many Requests")
        monkeypatch.setattr(commons, "_get", self)
        # commons.requests is the one requests module: no client anywhere may ask instead
        monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("a request outside commons._get"))

    def __call__(self, url, params=None, **kwargs):
        assert url == commons.API
        self.calls.append(dict(params))
        if self.fail_from is not None and len(self.calls) >= self.fail_from:
            raise self.error
        if "titles" in params:   # the /wiki/File: form's question
            named = [p for p in self.pages.values() if p["title"] == params["titles"].replace("_", " ")]
            answer = {str(p["pageid"]): copy.deepcopy(p) for p in named}
        else:
            ids = [int(i) for i in params["pageids"].split("|")]
            answer = {str(i): copy.deepcopy(self.pages.get(i, {"pageid": i, "missing": ""})) for i in ids}
        if "templates" not in params["prop"]:
            for answered in answer.values():
                answered.pop("templates", None)
                answered.pop("categories", None)
        response = Mock()
        response.json.return_value = {"batchcomplete": "", "query": {"pages": answer}}
        return response


@pytest.fixture(autouse=True)
def share_alike(monkeypatch):
    monkeypatch.setattr("src.credits.share_alike_kept", lambda run_id=None: True)   # as where the 31 records are held


# ------------------------------------------------------------------------------------------------ R1: the curid form
@pytest.mark.parametrize("link", ["https://commons.wikimedia.org/w/index.php?curid=1001",
                                  "https://commons.wikimedia.org/?curid=1001"])
def test_r1_a_landing_link_by_page_id_is_read_and_holds_to_the_exact_file(monkeypatch, link):
    api = Commons(monkeypatch, [page(1, "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0")])
    item = {"foreign_landing_url": link, "url": file_url("Site_view_1.jpg")}
    found = museums._verify_openverse_source(item)
    assert found["license"] == "CC BY 4.0" and found["artist"] == "Author 1"
    assert found["license_verified_at"] and found["license_verification_source"] == link
    [asked] = api.calls
    assert asked["pageids"] == "1001" and "titles" not in asked
    assert asked["prop"] == "imageinfo|categories|templates"   # the same question as the /wiki/File: form asks
    # the confirmed file is another one: no confirmation
    assert museums._verify_openverse_source({**item, "url": file_url("Another_file.jpg")}) is None


@pytest.mark.parametrize("link", ["https://commons.wikimedia.org/w/index.php?title=File:X.jpg&curid=1001",
                                  "https://commons.wikimedia.org/w/index.php?curid=0",
                                  "https://commons.wikimedia.org/w/index.php?curid=abc",
                                  "http://commons.wikimedia.org/w/index.php?curid=1001",
                                  "https://commons.wikimedia.org/wiki/Special:Random?curid=1001",
                                  "https://example.org/w/index.php?curid=1001"])
def test_r1_any_other_link_names_no_page_and_asks_nothing(monkeypatch, link):
    api = Commons(monkeypatch, [page(1, "CC BY 4.0")])
    assert museums._verify_openverse_source({"foreign_landing_url": link, "url": file_url("Site_view_1.jpg")}) is None
    assert api.calls == []


def test_r1_a_search_still_answers_none_when_the_request_fails(monkeypatch):
    Commons(monkeypatch, [page(1, "CC BY 4.0")], fail_from=1)
    item = {"foreign_landing_url": held(1)["source_url"], "url": file_url("Site_view_1.jpg")}
    assert museums._verify_openverse_source(item) is None   # a new search never raises for this (as before)


@pytest.mark.parametrize("form", ["by title", "by page id"])
def test_a_search_reads_size_and_share_alike_as_before(monkeypatch, form):
    # must not change (green on the base too, by title): a new search's Commons reading keeps its size floors and
    # takes no CC BY-SA file; the page-id form reads the same way
    api = Commons(monkeypatch, [page(1), page(2, "CC BY 4.0", width=800, height=600), page(3, "CC BY 4.0")])
    found = []
    for n in (1, 2, 3):
        link = (held(n)["source_url"] if form == "by page id"
                else f"https://commons.wikimedia.org/wiki/File:Site_view_{n}.jpg")
        found.append(museums._verify_openverse_source({"foreign_landing_url": link,
                                                       "url": file_url(f"Site_view_{n}.jpg")}))
    assert found[0] is None and found[1] is None and found[2]["license"] == "CC BY 4.0"
    assert len(api.calls) == 3 and all(c["prop"] == "imageinfo|categories|templates" for c in api.calls)


# ------------------------------------------------------------------------------------- R2: the re-confirm function
def test_r2_a_held_record_takes_what_its_source_states_and_becomes_usable(monkeypatch):
    Commons(monkeypatch, [page(1, "CC BY-SA 3.0", "https://creativecommons.org/licenses/by-sa/3.0",
                               artist='<a href="//commons.wikimedia.org/wiki/User:Example">A. Person</a>')])
    record = held(1)
    before = copy.deepcopy(record)
    assert credits.rights_gap(record) == "licence not confirmed at source"
    assert museums.reconfirm_openverse([record]) == counts(1, 0)
    # the credit is the source's
    assert record["license"] == "CC BY-SA 3.0" and record["artist"] == "A. Person"
    assert record["license_url"] == "https://creativecommons.org/licenses/by-sa/3.0"
    assert record["license_verified_at"] and record["license_verification_source"] == before["source_url"]
    assert credits.rights_gap(record) == ""
    # nothing else moved: review marks, hashes, names
    stated = ("license", "license_url", "artist", "license_verified_at", "license_verification_source",
              "license_verification_replaced", "license_verification_stated")
    # what the record stated in the fields the source's statement replaced is kept beside the confirmation (fix round 1)
    assert record["license_verification_replaced"] == {k: before[k] for k in ("artist", "license", "license_url")}
    # and so is what it reads now, under its own key: the one place the standing statement is read from (fix round 2)
    assert record["license_verification_stated"] == {k: record[k] for k in ("artist", "license", "license_url")}
    assert {k: v for k, v in record.items() if k not in stated} == {k: v for k, v in before.items() if k not in stated}
    assert list(record)[:len(before)] == list(before)   # its keys keep their order; the evidence is added after


@pytest.mark.parametrize("case", ["deleted page", "another file", "not a picture", "names no author"])
def test_r2_without_a_confirmation_the_record_is_left_exactly_as_it_is(monkeypatch, case):
    pages = {"deleted page": [],
             "another file": [page(1, url=file_url("Site_view_1_(cropped).jpg"))],
             "not a picture": [page(1, mime="application/pdf")],
             "names no author": [page(1, artist="Unknown")]}[case]
    api = Commons(monkeypatch, pages)
    record = held(1)
    before = json.dumps(record)
    # a page that states another file answers nothing about this one: not checked, rather than not confirmed
    assert museums.reconfirm_openverse([record]) == counts(0, 1, unchecked=int(case == "another file"))
    assert json.dumps(record) == before and len(api.calls) == 1
    assert credits.rights_gap(record) == "licence not confirmed at source"


def test_r2_a_file_another_page_of_the_same_request_states_confirms_nothing(monkeypatch):
    # each record is held to its own landing page: page 1001 does not vouch for the file page 1002 states
    api = Commons(monkeypatch, [page(1), page(2)])
    swapped = held(1, download_url=file_url("Site_view_2.jpg"))
    records = [swapped, held(2)]
    before = json.dumps(swapped)
    assert museums.reconfirm_openverse(records) == counts(1, 1, unchecked=1)
    assert json.dumps(swapped) == before and records[1]["license_verified_at"] and len(api.calls) == 1


def test_r2_a_photos_size_is_not_judged_again(monkeypatch):
    # fetched before today's size floors: a rights check, not a new search
    Commons(monkeypatch, [page(1, width=1200, height=900)])
    record = held(1)
    assert museums.reconfirm_openverse([record])["confirmed"] == 1 and record["license_verified_at"]


def test_r2_a_public_domain_mark_is_confirmed_with_its_worldwide_basis(monkeypatch):
    marked = page(1, "Public domain", link="", artist="Agency photographer")
    marked["templates"] = [{"title": "Template:PD-USGov"}]
    api = Commons(monkeypatch, [marked, page(2)])
    records = [held(1, "Public domain", license_url="https://creativecommons.org/publicdomain/mark/1.0/"), held(2)]
    assert museums.reconfirm_openverse(records)["confirmed"] == 2
    assert records[0]["worldwide_basis"]["kind"] == "commons-pd-usgov" and credits.rights_gap(records[0]) == ""
    assert "worldwide_basis" not in records[1]
    # the set's one request, then the marked page's templates and categories
    assert [(c["pageids"], c["prop"]) for c in api.calls] == [("1001|1002", "imageinfo"),
                                                              ("1001", "imageinfo|categories|templates")]


def test_r2_only_held_openverse_records_are_read(monkeypatch):
    api = Commons(monkeypatch, [])
    others = [{**held(n), "provider": provider} for n, provider in
              enumerate(("commons", "met", "europeana", "nasa", "smithsonian", "loc"), 1)]
    confirmed = {**held(9), "license_verified_at": "2026-12-01T00:00:00+00:00"}
    records = others + [confirmed]
    before = json.dumps(records)
    assert museums.reconfirm_openverse(records) == counts(0, 0)
    assert api.calls == [] and json.dumps(records) == before


def test_r2_a_flickr_photo_is_confirmed_where_a_key_is_set(monkeypatch):
    Commons(monkeypatch, [])
    record = held(1, "CC BY 2.0", source_url="https://www.flickr.com/photos/someone/123/",
                  download_url="https://live.staticflickr.com/12/123_secret.jpg")
    asked = []

    def flickr(url, params=None, **kwargs):
        asked.append(params["method"])
        if params["method"] == "flickr.photos.getInfo":
            return {"stat": "ok", "photo": {"id": "123", "license": "4", "visibility": {"ispublic": 1},
                                            "owner": {"realname": "Current author"}}}
        return {"stat": "ok", "licenses": {"license": [{"id": "4", "url": "https://creativecommons.org/licenses/by/2.0/"}]}}

    monkeypatch.setattr(museums, "_get", flickr)
    monkeypatch.setattr(config, "FLICKR_API_KEY", "", raising=False)
    assert museums.reconfirm_openverse([record])["confirmed"] == 0 and asked == []   # no key: held, nothing asked
    monkeypatch.setattr(config, "FLICKR_API_KEY", "fixture-key", raising=False)
    assert museums.reconfirm_openverse([record]) == counts(1, 0)
    assert record["artist"] == "Current author" and record["license"] == "CC BY 2.0"
    assert record["license_verification_source"] == "https://www.flickr.com/photos/someone/123/"


# ------------------------------------------------------------------------------- R3: what the source states now
@pytest.mark.parametrize("stated, share_alike_on", [("CC BY-NC-SA 2.0", True), ("CC BY-ND 4.0", True),
                                                    ("All rights reserved", True), ("CC BY-SA 4.0", False),
                                                    ("Public domain", True)])
def test_r3_a_refused_licence_or_a_mark_without_a_basis_stays_held_and_unstamped(monkeypatch, stated, share_alike_on):
    monkeypatch.setattr("src.credits.share_alike_kept", lambda run_id=None: share_alike_on)
    api = Commons(monkeypatch, [page(1, stated)])   # the mark's page carries no template or category of a basis
    record = held(1, license="CC BY 4.0")
    before = json.dumps(record)
    assert museums.reconfirm_openverse([record]) == counts(0, 1)
    assert json.dumps(record) == before and "license_verified_at" not in record
    assert len(api.calls) == (2 if stated == "Public domain" else 1)


def test_r3_the_refusals_hold_whatever_reads_the_source(monkeypatch):
    # the same two refusals for a statement that did not come through commons.candidates (Flickr's)
    record = held(1)
    for stated in ({"license": "CC BY-NC 2.0"}, {"license": "Public domain"},
                   {"license": "Public domain", "worldwide_basis": {"kind": "commons-pd-old", "evidence": "x",
                                                                    "checked_at": "2026-12-21"}}):
        full = {"license_url": "", "license_verified_at": "now", "license_verification_source": "there", **stated}
        assert museums._record_confirmation(record, full) is False and record == held(1)


# -------------------------------------------------------------------------------------------- R4: request budget
@pytest.mark.parametrize("count, requests_made", [(1, 1), (12, 1), (31, 1), (50, 1), (51, 2), (120, 3)])
def test_r4_page_ids_are_asked_fifty_to_a_request(monkeypatch, count, requests_made):
    api = Commons(monkeypatch, [page(n) for n in range(1, count + 1)])
    records = [held(n) for n in range(1, count + 1)]
    assert museums.reconfirm_openverse(records) == counts(count, 0)
    assert len(api.calls) == requests_made
    assert all(len(c["pageids"].split("|")) <= 50 for c in api.calls)
    asked = sorted(i for c in api.calls for i in c["pageids"].split("|"))
    assert asked == sorted(str(1000 + n) for n in range(1, count + 1))   # every page once


def test_r4_a_failed_request_stops_the_whole_re_confirm(monkeypatch, caplog):
    api = Commons(monkeypatch, [page(n) for n in range(1, 121)], fail_from=2)
    records = [held(n) for n in range(1, 121)]
    before = copy.deepcopy(records)
    with caplog.at_level(logging.INFO, logger="src.museum_sources"):
        outcome = museums.reconfirm_openverse(records)
    assert outcome == counts(50, 70, stopped=True)
    assert len(api.calls) == 2   # the failed one is the last: no third batch, no second try
    untouched = [r for r in records if "license_verified_at" not in r]
    assert len(untouched) == 70 and all(r in before for r in untouched)
    lines = [r for r in caplog.records if r.name == "src.museum_sources"]
    assert len(lines) == 1 and lines[0].levelno == logging.WARNING and "429" in lines[0].getMessage()


@pytest.mark.parametrize("error", [requests.ConnectionError("no route"), requests.Timeout("timed out"),
                                   ValueError("Expecting value")])
def test_r4_any_request_error_stops_it(monkeypatch, error):
    api = Commons(monkeypatch, [page(1)], fail_from=1, error=error)
    record = held(1)
    before = json.dumps(record)
    assert museums.reconfirm_openverse([record]) == counts(0, 1, stopped=True)
    assert json.dumps(record) == before and len(api.calls) == 1


def test_r4_an_api_error_answer_stops_it(monkeypatch):
    response = Mock()
    response.json.return_value = {"error": {"code": "toomanyvalues", "info": "Too many values"}}
    monkeypatch.setattr(commons, "_get", lambda *a, **k: response)
    record = held(1)
    assert museums.reconfirm_openverse([record]) == counts(0, 1, stopped=True)
    assert "license_verified_at" not in record


def test_r4_an_answer_that_cannot_be_read_stops_it_and_never_fails_the_fetch(monkeypatch, caplog):
    broken = page(2)
    broken["imageinfo"] = ["not a file record"]
    Commons(monkeypatch, [page(1), broken, page(3)])
    records = [held(1), held(2), held(3)]
    with caplog.at_level(logging.WARNING, logger="src.museum_sources"):
        outcome = museums.reconfirm_openverse(records)   # does not raise
    assert outcome == counts(1, 2, stopped=True)
    assert [bool(r.get("license_verified_at")) for r in records] == [True, False, False]
    assert len([r for r in caplog.records if r.name == "src.museum_sources"]) == 1


def test_r4_the_request_is_commons_get_with_its_contact_maxlag_and_retry_after(monkeypatch):
    """Through the real commons._get: the contact User-Agent and maxlag go on the request, a 429 whose Retry-After
    is longer than the wait allowed is given up on (one request, no other client), and the re-confirm stops."""
    made = []

    def get(url, params=None, headers=None, timeout=None, **kwargs):
        made.append((url, params, headers))
        refused = requests.Response()
        refused.status_code, refused.url = 429, url
        refused.headers["Retry-After"] = "3600"
        return refused

    monkeypatch.setattr(commons.requests, "get", get)
    monkeypatch.setattr(commons.time, "sleep", lambda seconds: None)
    record = held(1)
    assert museums.reconfirm_openverse([record]) == counts(0, 1, stopped=True)
    [(url, params, headers)] = made
    assert url == commons.API and params["maxlag"] == commons.MAXLAG and params["pageids"] == "1001"
    assert headers == commons.headers_for(commons.API) and "RelicAndRiddleBot" in headers["User-Agent"]


def test_r4_a_flickr_failure_stops_it_too(monkeypatch):
    Commons(monkeypatch, [])
    monkeypatch.setattr(config, "FLICKR_API_KEY", "fixture-key", raising=False)
    asked = []

    def failing(url, params=None, headers=None, timeout=None, **kwargs):
        asked.append(url)
        raise requests.ConnectionError("no route")

    monkeypatch.setattr(museums.requests, "get", failing)
    monkeypatch.setattr(museums, "PAUSE", 0)
    records = [held(n, "CC BY 2.0", source_url=f"https://www.flickr.com/photos/someone/{n}/",
                    download_url=f"https://live.staticflickr.com/12/{n}_secret.jpg") for n in (1, 2, 3)]
    before = json.dumps(records)
    assert museums.reconfirm_openverse(records) == counts(0, 3, stopped=True)
    assert json.dumps(records) == before
    assert len(asked) == 1   # the first photo's first question; the second and third photos are not asked


def test_r9_only_the_photos_still_held_are_asked_again(monkeypatch):
    api = Commons(monkeypatch, [page(1)])
    records = [held(1), held(2)]
    assert museums.reconfirm_openverse(records)["confirmed"] == 1
    stamp = records[0]["license_verified_at"]
    assert museums.reconfirm_openverse(records) == counts(0, 1)
    assert [c["pageids"] for c in api.calls] == ["1001|1002", "1002"] and records[0]["license_verified_at"] == stamp
