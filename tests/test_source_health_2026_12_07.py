"""Content-source defects from the source health audit (2026-12-07), fixed per the lander's rulings:

S-W  a Wikidata read refused for query-service lag is asked once more without maxlag; any other lag is waited out
     as before; each refusal is logged once per run at INFO with its type and lag.
S-T  Commons thumbnails, now served from thumb.wikimedia.org, are accepted for Commons and Openverse.
S-L  a Cloudflare bot challenge is a source failure, and a source that failed is not asked again in the same fetch.
S-G  the pool fetch's output tail is logged on a non-zero exit (exit 2 = short of images), with its museum summary.

Fake HTTP only: no request leaves the process."""
import logging
from types import SimpleNamespace

import pytest

from src import commons, footage, geo, image_rights, museum_sources

WIKIDATA = "https://www.wikidata.org/w/api.php"


class _Resp:
    def __init__(self, body=None, status=200, headers=None, text=""):
        self.status_code, self._body, self.text = status, body or {}, text
        self.headers = {"Content-Type": "application/json", **(headers or {})}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise commons.requests.HTTPError(str(self.status_code))


def _refusal(kind, lag=1259.8, retry_after="1"):
    return _Resp({"error": {"code": "maxlag", "info": "Waiting for all: 1259.8 seconds lagged.", "host": "wdqs1013",
                            "lag": lag, "type": kind}}, headers={"Retry-After": retry_after})


@pytest.fixture
def wikimedia(monkeypatch):
    """Fake Wikimedia API: `answer(params)` decides each reply; every request's params are kept."""
    calls = []
    state = {"answer": None}

    def get(url, params=None, headers=None, timeout=None, **kw):
        calls.append((url, dict(params or {})))
        return state["answer"](dict(params or {}))
    monkeypatch.setattr(commons.requests, "get", get)
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    monkeypatch.setattr(commons, "_refusals_logged", set(), raising=False)
    image_rights.wikidata_author_death.cache_clear()
    yield SimpleNamespace(calls=calls, state=state)
    image_rights.wikidata_author_death.cache_clear()


# ------------------------------------------------------------------ S-W
def test_a_queryservice_lag_refusal_is_asked_once_more_without_maxlag(wikimedia, caplog):
    entity = _Resp({"entities": {"Q1": {"id": "Q1"}}})
    wikimedia.state["answer"] = lambda p: _refusal("wikibase-queryservice") if "maxlag" in p else entity
    with caplog.at_level(logging.INFO, logger="src.commons"):
        answer = commons._get(WIKIDATA, params={"action": "wbgetentities", "ids": "Q1", "maxlag": 5}).json()
    assert answer == {"entities": {"Q1": {"id": "Q1"}}}
    assert [("maxlag" in p) for _, p in wikimedia.calls] == [True, False]        # maxlag first, then once without
    refusals = [r for r in caplog.records if "maxlag type" in r.getMessage()]
    assert len(refusals) == 1 and refusals[0].levelno == logging.INFO
    assert "wikibase-queryservice" in refusals[0].getMessage() and "1259.8" in refusals[0].getMessage()


def test_the_map_geocoder_gets_its_answer_through_a_queryservice_lag(wikimedia):
    found = _Resp({"search": [{"id": "Q1"}]})
    wikimedia.state["answer"] = lambda p: _refusal("wikibase-queryservice") if "maxlag" in p else found
    assert geo._get({"action": "wbsearchentities", "search": "Nazca"}) == {"search": [{"id": "Q1"}]}
    assert all(url == WIKIDATA for url, _ in wikimedia.calls)
    assert [("maxlag" in p) for _, p in wikimedia.calls] == [True, False]        # the shared client adds maxlag


def test_another_lag_type_is_waited_out_never_asked_without_maxlag_and_logged_once(wikimedia, caplog):
    wikimedia.state["answer"] = lambda p: _refusal("db", lag=7.2, retry_after="1")
    with caplog.at_level(logging.INFO, logger="src.commons"), pytest.raises(commons.requests.RequestException):
        commons._get(WIKIDATA, params={"action": "wbgetentities", "ids": "Q1", "maxlag": 5}, max_wait=10)
    assert len(wikimedia.calls) > 1 and all("maxlag" in p for _, p in wikimedia.calls)
    refusals = [r.getMessage() for r in caplog.records if "maxlag type" in r.getMessage()]
    assert len(refusals) == 1 and "maxlag type db" in refusals[0] and "7.2" in refusals[0]
    # the map's lookup says it failed (its caller logs "Wikidata lookup failed"), never "no coordinates"
    with pytest.raises(commons.requests.RequestException):
        geo._get({"action": "wbsearchentities", "search": "Nazca"})


def test_the_licence_check_keeps_a_pd_us_expired_photo_whose_author_death_is_on_wikidata(wikimedia):
    death = {"time": "+1900-05-15T00:00:00Z", "precision": 11}
    died = _Resp({"entities": {"Q12345": {"claims": {"P570": [
        {"rank": "normal", "mainsnak": {"datavalue": {"value": death}}}]}}}})
    wikimedia.state["answer"] = lambda p: _refusal("wikibase-queryservice") if "maxlag" in p else died
    pg = {"title": "File:Artifact.jpg", "templates": [{"title": "Template:PD-US-expired"}],
          "imageinfo": [{"width": 3000, "height": 2400, "size": 100000, "mime": "image/jpeg",
                         "url": "https://upload.wikimedia.org/fixture.jpg",
                         "descriptionurl": "https://commons.wikimedia.org/wiki/File:Artifact.jpg",
                         "extmetadata": {"LicenseShortName": {"value": "Public domain"},
                                         "Artist": {"value": '<a href="https://www.wikidata.org/wiki/Q12345">A</a>'}}}]}
    [record] = commons.candidates([pg], [])
    assert record["worldwide_basis"]["kind"] == "commons-pd-old"
    assert record["worldwide_basis"]["source_life_term"] == "wikidata-p570:Q12345:1900"
    assert all(url == WIKIDATA for url, _ in wikimedia.calls)


# ------------------------------------------------------------------ S-T
@pytest.mark.parametrize("provider", ["commons", "openverse"])
def test_a_commons_thumbnail_host_is_accepted_and_a_random_host_still_refused(provider):
    thumb = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Nazca.jpg/2880px-Nazca.jpg"
    assert footage.url_allowed(thumb, provider)
    assert footage.url_allowed(thumb, None)                     # a Commons search result records no provider
    assert not footage.url_allowed("https://thumb.wikimedia.org.evil.example/a.jpg", provider)
    assert not footage.url_allowed("https://random-host.example.com/a.jpg", provider)
    assert not footage.url_allowed("http://thumb.wikimedia.org/a.jpg", provider)


# ------------------------------------------------------------------ S-L
@pytest.fixture
def museum_http(monkeypatch):
    monkeypatch.setattr(museum_sources, "_down_until", {})
    monkeypatch.setattr(museum_sources.time, "sleep", lambda s: None)
    asked = []

    def get(url, params=None, headers=None, timeout=None):
        asked.append(url)
        return museum_http.reply(url)
    museum_http = SimpleNamespace(asked=asked, reply=None)
    monkeypatch.setattr(museum_sources.requests, "get", get)
    return museum_http


@pytest.mark.parametrize("challenge", [
    _Resp(status=403, headers={"Content-Type": "text/html", "cf-mitigated": "challenge"}, text="<html></html>"),
    _Resp(status=403, headers={"Content-Type": "text/html"}, text="<title>Just a moment...</title>")])
def test_one_fetch_asks_a_challenged_source_exactly_once(museum_http, challenge, caplog):
    museum_http.reply = lambda url: challenge
    with caplog.at_level(logging.INFO, logger="src.museum_sources"):
        with museum_sources.fetch_session("nazca_lines") as session:
            for q in ("nazca lines aerial", "nazca hummingbird", "nazca desert overview"):
                assert museum_sources.search_all(q, ["nazca"], sources=("loc",)) == []
    assert len(museum_http.asked) == 1                               # one refusal, not one per curated query
    assert session.failed == {"loc": "bot challenge"}
    rest = museum_sources._down_until["loc"] - museum_sources.time.monotonic()
    assert museum_sources.DOWN_SECONDS < rest <= museum_sources.CHALLENGE_SECONDS   # a block is not restarted
    summary = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Museum sources for nazca_lines")]
    assert summary == ["Museum sources for nazca_lines: loc: 0 found / 0 kept / failed (bot challenge)"]


def test_a_failed_source_rests_for_the_whole_fetch_while_the_others_are_still_asked(museum_http, monkeypatch):
    monkeypatch.setattr(museum_sources, "DOWN_SECONDS", 0)            # the fetch, not the timer, keeps it resting
    nasa_hits = {"collection": {"items": []}}
    museum_http.reply = lambda url: (_Resp(status=500, headers={"Content-Type": "text/html"}) if "metmuseum" in url
                                     else _Resp(nasa_hits))
    with museum_sources.fetch_session("t") as session:
        for q in ("a", "b", "c"):
            museum_sources.search_all(q, [], sources=("met", "nasa"))
    assert sum("metmuseum" in u for u in museum_http.asked) == 1
    assert sum("nasa.gov" in u for u in museum_http.asked) == 3
    assert session.failed == {"met": "no answer"} and session.counts == {"met": [0, 0], "nasa": [0, 0]}


# ------------------------------------------------------------------ S-G
def test_a_short_pool_fetch_logs_its_output_tail_and_museum_summary(monkeypatch, tmp_path, caplog):
    from src import asset_pipeline as ap
    out = "\n".join([f"    skip File:{n}.jpg: too small" for n in range(30)]
                    + ["  Museum sources for nazca_lines: met: 4 found / 1 kept; "
                       "loc: 0 found / 0 kept / failed (bot challenge)",
                       "  nazca_lines: 5 images, +2 new [SHORT (need 9)]", "Done. Short of images (1): nazca_lines"])
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=2, stdout=out, stderr=""))
    with caplog.at_level(logging.INFO, logger="src.asset_pipeline"):
        assert ap._fetch("nazca_lines", tmp_path) is True
    [summary] = [r for r in caplog.records if r.getMessage().startswith("Museum sources for nazca_lines")]
    assert summary.levelno == logging.INFO
    [ended] = [r.getMessage() for r in caplog.records if "ended with exit 2" in r.getMessage()]
    assert "short of images" in ended and "Done. Short of images (1): nazca_lines" in ended
    assert "SHORT (need 9)" in ended and "File:29.jpg" in ended and "File:0.jpg" not in ended   # the tail only
