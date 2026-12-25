"""A failed UNESCO download wrote an empty stub (<query><row></row></query>) to the real cache, which was then trusted
as fresh for CACHE_TTL_DAYS: on production one failed download would have left discovery with no sites for 30 days,
and in the suite the stub un-skipped the real-list tests on the next run (2026-10-29). Only a real dataset (parses,
lists a site) is now written or trusted; a failure leaves nothing on disk and is retried after a short in-memory
back-off; and the suite's UNESCO cache is a scratch path unless a test reads the real list."""
import json
import os
import time
from pathlib import Path

import pytest

from src import config, unesco
from src.unesco import UNESCOEngine, has_dataset

SITE = (b"<query><row><id_number>91</id_number><site>Historic Centre of Rome</site><states>Italy</states>"
        b"<category>Cultural</category></row></query>")
ROME = {"id_no": "91", "name_en": "Historic Centre of Rome", "states_names": ["Italy"]}
RECORDED = json.loads((Path(__file__).parent / "fixtures" / "unesco_open_data_2026_12_24.json").read_text(
    encoding="utf-8"))["answers"]   # what the open data service answered on 24 December 2026
STUB = "<query><row></row></query>"


class _Reply:
    def __init__(self, answer):
        self.answer = answer

    def raise_for_status(self):
        pass

    def json(self):
        return self.answer


@pytest.fixture
def downloads(monkeypatch):
    """UNESCO's open data service as a stand-in: serve(records) answers them page by page, with their total_count (or
    `total`); serve(exception) fails every request."""
    calls = []

    def serve(result, total=None):
        def get(url, params=None, **kwargs):
            calls.append(params)
            if isinstance(result, Exception):
                raise result
            page = result[params["offset"]:params["offset"] + params["limit"]]
            return _Reply({"total_count": len(result) if total is None else total, "results": page})
        monkeypatch.setattr(unesco.requests, "get", get)
    return calls, serve


def test_a_failed_download_with_no_cache_writes_nothing_and_is_retried(tmp_path, downloads, monkeypatch):
    calls, serve = downloads
    cache = tmp_path / "unesco" / "sites.xml"
    serve(OSError("blocked"))
    assert UNESCOEngine(cache).load_sites() == {} and not cache.exists()
    assert UNESCOEngine(cache).load_sites() == {} and len(calls) == 1            # backed off, in memory only
    monkeypatch.setattr(unesco, "DOWNLOAD_RETRY_SECONDS", 0)
    serve([ROME])
    sites = UNESCOEngine(cache).load_sites()
    assert list(sites) == [91] and len(calls) == 2 and has_dataset(cache)
    assert not cache.with_name("sites.xml.partial").exists()


def test_the_same_engine_tries_again_after_a_failure(tmp_path, downloads, monkeypatch):
    calls, serve = downloads
    monkeypatch.setattr(unesco, "DOWNLOAD_RETRY_SECONDS", 0)
    engine = UNESCOEngine(tmp_path / "sites.xml")
    serve(OSError("blocked"))
    assert engine.load_sites() == {}
    serve([ROME])
    assert list(engine.load_sites()) == [91] and len(calls) == 2


def test_an_empty_stub_is_never_trusted_and_an_empty_download_never_written(tmp_path, downloads):
    calls, serve = downloads
    cache = tmp_path / "sites.xml"
    cache.write_text(STUB, encoding="utf-8")                                    # fresh, but no site in it
    assert not has_dataset(cache)
    serve([])
    assert UNESCOEngine(cache).load_sites() == {} and len(calls) == 1
    assert cache.read_text(encoding="utf-8") == STUB                             # left as found, never trusted
    assert not has_dataset(tmp_path / "missing.xml")
    (tmp_path / "broken.xml").write_text("<query><row>", encoding="utf-8")
    assert not has_dataset(tmp_path / "broken.xml")


def test_a_stale_dataset_is_used_when_the_download_fails(tmp_path, downloads):
    calls, serve = downloads
    cache = tmp_path / "sites.xml"
    cache.write_bytes(SITE)
    old = time.time() - (unesco.CACHE_TTL_DAYS + 1) * 86400
    os.utime(cache, (old, old))
    serve(OSError("blocked"))
    assert list(UNESCOEngine(cache).load_sites()) == [91] and len(calls) == 1
    assert cache.read_bytes() == SITE


def _stale(tmp_path, content):
    cache = tmp_path / "sites.xml"
    cache.write_bytes(content)
    old = time.time() - (unesco.CACHE_TTL_DAYS + 1) * 86400
    os.utime(cache, (old, old))
    return cache


def _records():
    return [record for answer in RECORDED.values() for record in answer["results"]]


def test_the_open_data_services_recorded_answer_is_read_as_the_old_list_was(tmp_path, downloads):
    """rc92: the list's address is UNESCO's open data service. The copy on disk keeps the old XML's names, so an
    earlier release reads it after a rollback; what the service is not asked for is carried over from the old copy."""
    calls, serve = downloads
    angkor = _records()[1]
    old = ("<query><row><id_number>668</id_number><site>Angkor</site><states>Cambodia</states>"
           "<category>Cultural</category>"
           "<justification>&lt;p&gt;Criterion (i): the Angkor complex.&lt;/p&gt;</justification></row></query>")
    cache = _stale(tmp_path, old.encode())
    serve(_records())
    sites = UNESCOEngine(cache).load_sites()
    assert set(sites) == {18, 668, 1503} and len(calls) == 1
    assert (sites[668].site, sites[668].states, sites[668].date_inscribed) == ("Angkor", "Cambodia", 1992)
    assert sites[668].criteria_txt == "(i)(ii)(iii)(iv)"
    assert sites[668].short_description == angkor["short_description_en"]
    assert (sites[668].category, sites[668].justification) == ("Cultural", "Criterion (i): the Angkor complex.")
    assert sites[668].latitude is None                                  # three parts: none stands for the site
    assert (sites[18].latitude, sites[18].longitude) == (12.0333333333, 38.8166666667)    # one point, latitude first
    assert sites[1503].states == "Micronesia (Federated States of)"
    row = unesco.ET.parse(cache).getroot().find("row")                  # the names every release reads
    assert {"id_number", "site", "states", "criteria_txt", "date_inscribed", "short_description"} <= {
        c.tag for c in row}


def test_a_list_longer_than_one_answer_is_read_whole(tmp_path, downloads):
    calls, serve = downloads
    records = [{**ROME, "id_no": str(n)} for n in range(1, 251)]
    serve(records)
    assert len(UNESCOEngine(tmp_path / "sites.xml").load_sites()) == 250
    assert [(c["offset"], c["limit"]) for c in calls] == [(0, 100), (100, 100), (200, 100)]
    assert all(c["order_by"] == "id_no" and "name_en" in c["select"] for c in calls)


@pytest.mark.parametrize("fault", ["fewer than it says", "a site twice", "far fewer than the copy", "no such field",
                                   "a character XML refuses", "not the service's answer"])
def test_a_list_that_is_not_whole_leaves_the_old_copy(tmp_path, downloads, monkeypatch, fault):
    calls, serve = downloads
    rows = b"".join(b"<row><id_number>%d</id_number><site>S</site></row>" % n for n in range(1, 21))
    old = b"<query>" + rows + b"</query>"
    cache = _stale(tmp_path, old)
    records = [{**ROME, "id_no": str(n)} for n in range(1, 21)]
    if fault == "fewer than it says":
        serve(records, total=40)
    elif fault == "a site twice":
        serve(records[:19] + records[:1])
    elif fault == "far fewer than the copy":
        serve(records[:3])
    elif fault == "no such field":
        serve([{"name_en": "Rome"}] * 20)
    elif fault == "a character XML refuses":
        serve([{**r, "name_en": "Ro\x0bme"} for r in records])
    else:
        monkeypatch.setattr(unesco.requests, "get", lambda url, **k: _Reply(
            {"error_code": "InvalidRESTParameterError"}))
    assert set(UNESCOEngine(cache).load_sites()) == set(range(1, 21))
    assert cache.read_bytes() == old and not cache.with_name("sites.xml.partial").exists()


def test_a_fresh_dataset_is_not_downloaded_again(tmp_path, downloads):
    calls, serve = downloads
    cache = tmp_path / "sites.xml"
    cache.write_bytes(SITE)
    serve(OSError("must not be called"))
    assert list(UNESCOEngine(cache).load_sites()) == [91] and not calls


def test_the_suite_never_uses_the_real_cache_by_default():
    real = config.BASE_DIR / "cache" / "unesco" / "sites.xml"
    assert unesco.CACHE_FILE != real and UNESCOEngine().cache_file == unesco.CACHE_FILE
    assert unesco._failed_downloads == {}


@pytest.mark.real_unesco
def test_a_test_marked_real_unesco_reads_the_real_cache():
    assert unesco.CACHE_FILE == config.BASE_DIR / "cache" / "unesco" / "sites.xml"
