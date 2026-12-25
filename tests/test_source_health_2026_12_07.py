"""Content-source defects from the source health audit (2026-12-07), fixed per the lander's rulings:

S-W  a Wikidata read refused for query-service lag is asked once more without maxlag; any other lag is waited out
     as before; each refusal is logged once per run at INFO with its type and lag.
S-T  Commons thumbnails, now served from thumb.wikimedia.org, are accepted for Commons and Openverse.
S-L  a Cloudflare bot challenge is a source failure, and a source that failed is not asked again in the same fetch.
S-G  the pool fetch's output tail is logged on a non-zero exit (exit 2 = short of images), with its museum summary.

Fake HTTP only: no request leaves the process."""
import json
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
    # a second source beside The Met, asked through the same client (a stand-in: no real service)
    monkeypatch.setitem(museum_sources.SOURCES, "second", lambda query, limit=12: list(
        (museum_sources._get("https://second.example/search", {"q": query}) or {}).get("items") or []))
    return museum_http


@pytest.mark.parametrize("challenge", [
    _Resp(status=403, headers={"Content-Type": "text/html", "cf-mitigated": "challenge"}, text="<html></html>"),
    _Resp(status=403, headers={"Content-Type": "text/html"}, text="<title>Just a moment...</title>")])
def test_one_fetch_asks_a_challenged_source_exactly_once(museum_http, challenge, caplog):
    museum_http.reply = lambda url: challenge
    with caplog.at_level(logging.INFO, logger="src.museum_sources"):
        with museum_sources.fetch_session("nazca_lines") as session:
            for q in ("nazca lines aerial", "nazca hummingbird", "nazca desert overview"):
                assert museum_sources.search_all(q, ["nazca"], sources=("met",)) == []
    assert len(museum_http.asked) == 1                               # one refusal, not one per curated query
    assert session.failed == {"met": "bot challenge"}
    assert "met" not in museum_sources._down_until                    # the rest ends with the fetch (D1)
    summary = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Museum sources for nazca_lines")]
    assert summary == ["Museum sources for nazca_lines: met: 0 found / 0 kept / failed (bot challenge)"]
    # a run's line search keeps its wall-clock rest, an hour after a challenge: asking again can restart the block
    assert museum_sources.cached_search("nazca lines aerial", ["nazca"], sources=("met",)) == []
    rest = museum_sources._down_until["met"] - museum_sources.time.monotonic()
    # (monotonic() + S) - monotonic() is S plus a rounding error when the clock has not ticked between the two
    # reads (Windows' clock ticks every 15.6 ms; r3 Windows CI read 3600.0000000000005)
    assert museum_sources.DOWN_SECONDS < rest <= museum_sources.CHALLENGE_SECONDS + 1e-6


def test_a_failed_source_rests_for_the_whole_fetch_while_the_others_are_still_asked(museum_http, monkeypatch):
    monkeypatch.setattr(museum_sources, "DOWN_SECONDS", 0)            # the fetch, not the timer, keeps it resting
    museum_http.reply = lambda url: (_Resp(status=500, headers={"Content-Type": "text/html"}) if "metmuseum" in url
                                     else _Resp({"items": []}))
    with museum_sources.fetch_session("t") as session:
        for q in ("a", "b", "c"):
            museum_sources.search_all(q, [], sources=("met", "second"))
    assert sum("metmuseum" in u for u in museum_http.asked) == 1
    assert sum("second.example" in u for u in museum_http.asked) == 3
    assert session.failed == {"met": "no answer"} and session.counts == {"met": [0, 0], "second": [0, 0]}


# ------------------------------------------------------------------ S-G
def test_a_short_pool_fetch_logs_its_output_tail_and_museum_summary(monkeypatch, tmp_path, caplog):
    from src import asset_pipeline as ap
    out = "\n".join([f"    skip File:{n}.jpg: too small" for n in range(30)]
                    + ["  Museum sources for nazca_lines: met: 4 found / 1 kept",
                       "  nazca_lines: 5 images, +2 new [SHORT (need 9)]", "Done. Short of images (1): nazca_lines"])
    monkeypatch.setattr(ap.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=2, stdout=out, stderr=""))
    with caplog.at_level(logging.INFO, logger="src.asset_pipeline"):
        assert ap._fetch("nazca_lines", tmp_path) is True
    [summary] = [r for r in caplog.records if r.getMessage().startswith("Museum sources for nazca_lines")]
    assert summary.levelno == logging.INFO
    [ended] = [r.getMessage() for r in caplog.records if "ended with exit 2" in r.getMessage()]
    assert "short of images" in ended and "Done. Short of images (1): nazca_lines" in ended
    assert "SHORT (need 9)" in ended and "File:29.jpg" in ended and "File:0.jpg" not in ended   # the tail only


# ================================================================== round 2 (review RC-SOURCES, lander rulings)
def _met_object(oid):
    return {"objectID": oid, "isPublicDomain": True, "primaryImage": f"https://images.metmuseum.org/{oid}.jpg",
            "title": f"Object {oid}", "objectURL": f"https://www.metmuseum.org/art/collection/search/{oid}"}


# ------------------------------------------------------------------ D1: a rest lasts only for its own fetch
def test_a_rest_never_carries_to_the_next_fetch_or_topic(museum_http):
    failing = {"met": True, "second": True}

    def reply(url):
        if "metmuseum" in url and failing["met"]:
            return _Resp(status=500, headers={"Content-Type": "text/html"})
        if "second.example" in url and failing["second"]:
            return _Resp(status=403, headers={"Content-Type": "text/html", "cf-mitigated": "challenge"})
        return _Resp({"objectIDs": [], "items": []})
    museum_http.reply = reply
    with museum_sources.fetch_session("topic_A") as a:
        museum_sources.search_all("a", [], sources=("met", "second"))
    assert a.failed == {"met": "no answer", "second": "bot challenge"}
    failing.update(met=False, second=False)
    museum_http.asked.clear()
    with museum_sources.fetch_session("topic_B") as b:
        museum_sources.search_all("b", [], sources=("met", "second"))
    assert any("metmuseum" in u for u in museum_http.asked) and any("second.example" in u for u in museum_http.asked)
    assert b.failed == {} and museum_sources._down_until == {}      # the pool fetch never sets a wall-clock rest


# ------------------------------------------------------------------ D2: failures are counted per thread
def test_a_challenge_in_one_fetch_never_benches_a_healthy_source_in_a_concurrent_fetch(museum_http):
    import threading
    second_in_flight, met_done = threading.Event(), threading.Event()

    def reply(url):
        if "second.example" in url:
            second_in_flight.set()
            assert met_done.wait(60)            # its request is in flight while The Met is challenged elsewhere
            return _Resp({"items": []})
        met_done.set()
        return _Resp(status=403, headers={"Content-Type": "text/html", "cf-mitigated": "challenge"})
    museum_http.reply = reply
    sessions = {}

    def fetch(topic, source):
        with museum_sources.fetch_session(topic) as session:
            museum_sources.search_all("q", [], sources=(source,))
        sessions[topic] = session
    second = threading.Thread(target=fetch, args=("topic_second", "second"))
    second.start()
    assert second_in_flight.wait(60)
    fetch("topic_met", "met")
    second.join(60)
    assert sessions["topic_met"].failed == {"met": "bot challenge"}
    assert sessions["topic_second"].failed == {}


# ------------------------------------------------------------------ D3: a source's own error is loud
def test_a_source_that_raises_is_a_warning_with_its_traceback_once_and_an_error_in_the_summary(museum_http,
                                                                                               monkeypatch, caplog):
    monkeypatch.setattr(museum_sources, "_errors_logged", set(), raising=False)
    monkeypatch.setitem(museum_sources.SOURCES, "second", lambda q, **k: {}["renamed field"])
    with caplog.at_level(logging.INFO, logger="src.museum_sources"):
        for topic in ("t1", "t2"):
            with museum_sources.fetch_session(topic) as session:
                assert museum_sources.search_all("q", [], sources=("second",)) == []
            assert session.failed == {"second": "error"}
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "second" in r.getMessage()]
    assert len(warnings) == 1 and warnings[0].exc_info and warnings[0].exc_info[0] is KeyError
    assert any(r.getMessage().endswith("failed (error)") for r in caplog.records)
    # a network or data failure stays quiet (INFO), as before
    monkeypatch.setitem(museum_sources.SOURCES, "second",
                        lambda q, **k: (_ for _ in ()).throw(museum_sources.requests.ConnectionError("x")))
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="src.museum_sources"), museum_sources.fetch_session("t3") as session:
        museum_sources.search_all("q", [], sources=("second",))
    assert session.failed == {"second": "no answer"} and not [r for r in caplog.records if r.levelno >= logging.WARNING]


# ------------------------------------------------------------------ D4: a refusal is told once per run
def test_a_wikidata_refusal_is_told_again_in_each_run(wikimedia, caplog, monkeypatch):
    entity = _Resp({"entities": {}})
    wikimedia.state["answer"] = lambda p: _refusal("wikibase-queryservice") if "maxlag" in p else entity
    with caplog.at_level(logging.INFO, logger="src.commons"):
        for _run in range(2):
            commons.begin_run()
            commons._get(WIKIDATA, params={"action": "wbgetentities", "ids": "Q1"})
            commons._get(WIKIDATA, params={"action": "wbgetentities", "ids": "Q2"})
    assert len([r for r in caplog.records if "maxlag type" in r.getMessage()]) == 2   # once in each run

    class Started(Exception):
        pass
    monkeypatch.setattr(commons, "begin_run", lambda: (_ for _ in ()).throw(Started()))
    from scripts import fetch_commons_images
    with pytest.raises(Started):   # the pool fetch (in-process in the daemon's Telegram "Fetch photos") is a run
        fetch_commons_images.fetch_topic({"id": "t"}, {}, False)


# ------------------------------------------------------------------ D5: one object failure does not bench The Met
def test_one_object_failure_keeps_the_met_and_two_in_a_row_bench_it(museum_http, monkeypatch, tmp_path):
    bad = {"1"}

    def reply(url):
        if url.endswith("/v1.1/search"):
            return _Resp({"objectIDs": [1, 2, 3]})
        oid = url.rsplit("/", 1)[1]
        if oid in bad:
            return _Resp(status=503, headers={"Content-Type": "text/html"})
        return _Resp(_met_object(oid))
    museum_http.reply = reply
    with museum_sources.fetch_session("one") as session:
        found = museum_sources.search_all("jar", [], sources=("met",))
    assert len(found) == 2 and session.failed == {}
    # the line search neither rests it nor caches the incomplete answer
    monkeypatch.setattr(museum_sources, "CACHE_FILE", tmp_path / "m.json")
    museum_sources.cached_search("jar", [], sources=("met",))
    assert "met" not in museum_sources._down_until and not (tmp_path / "m.json").exists()
    bad.update({"2"})                                  # objects 1 and 2: two failures in a row
    with museum_sources.fetch_session("two") as session:
        museum_sources.search_all("jar", [], sources=("met",))
    assert session.failed == {"met": "no answer"}


# ------------------------------------------------------------------ S-1: the right author, every author
def _pd_us_page(artist="", credit="", creators=None):
    meta = {"LicenseShortName": {"value": "Public domain"}, "Artist": {"value": artist}, "Credit": {"value": credit}}
    pg = {"title": "File:Artifact.jpg", "templates": [{"title": "Template:PD-US-expired"}],
          "imageinfo": [{"width": 3000, "height": 2400, "size": 100000, "mime": "image/jpeg",
                         "url": "https://upload.wikimedia.org/fixture.jpg",
                         "descriptionurl": "https://commons.wikimedia.org/wiki/File:Artifact.jpg",
                         "extmetadata": meta}]}
    if creators is not None:
        pg["statements"] = {"P170": creators}
    return pg


def _creator(qid=None):
    if qid is None:
        return {"rank": "normal", "mainsnak": {"snaktype": "somevalue", "property": "P170"}}
    return {"rank": "normal", "mainsnak": {"snaktype": "value", "datavalue": {"value": {"id": qid}}}}


DIED = {"Q30": 1930, "Q1": 1900, "Q2": 1920, "Q3": 1990}


@pytest.fixture
def deaths(wikimedia):
    def answer(p):
        qid = p.get("ids", "")
        claims = [{"rank": "normal", "mainsnak": {"datavalue": {"value": {
            "time": f"+{DIED[qid]}-01-01T00:00:00Z", "precision": 11}}}}] if qid in DIED else []
        return _Resp({"entities": {qid: {"claims": {"P570": claims}}}})
    wikimedia.state["answer"] = answer
    return wikimedia


def test_a_collector_linked_in_credit_is_never_taken_for_the_author(deaths):
    collector = '<a href="https://www.wikidata.org/wiki/Q30">From the collection of X</a>'
    assert list(commons.candidates([_pd_us_page(artist="Unknown photographer", credit=collector)], [])) == []
    assert deaths.calls == []                                    # the Credit link was never even looked up


def test_every_creator_must_pass_and_one_unknown_fails_the_photo_closed(deaths):
    assert list(commons.candidates([_pd_us_page(creators=[_creator("Q1"), _creator()])], [])) == []
    [both] = commons.candidates([_pd_us_page(creators=[_creator("Q1"), _creator("Q2")])], [])
    assert both["worldwide_basis"]["source_life_term"] == "wikidata-p570:Q2:1920"   # the one who died last
    assert both["worldwide_basis"]["kind"] == "commons-pd-old"
    assert both["worldwide_basis"]["us_basis"] == "pd-us-expired"


# ------------------------------------------------------------------ S-4: Wikipedia goes through the shared client
def test_the_wikipedia_research_calls_carry_maxlag_and_the_contact_through_the_shared_client(wikimedia):
    from src import free_evidence
    hits = _Resp({"query": {"search": [{"title": "Nazca lines"}]}})
    wikimedia.state["answer"] = lambda p: _refusal("wikibase-queryservice") if "maxlag" in p else hits
    assert free_evidence.find_article("Nazca") == "Nazca lines"
    assert [(u, "maxlag" in p) for u, p in wikimedia.calls] == [(free_evidence.WIKI_API, True),
                                                                 (free_evidence.WIKI_API, False)]
    assert wikimedia.calls[0][1]["maxlag"] == commons.MAXLAG


# ================================================================== round 3 (review RC-SOURCES R2-1, lander rulings)
def _sdc(creators):
    return _Resp({"entities": {"M4242": {"type": "mediainfo", "statements": {"P170": creators}}}})


@pytest.fixture
def sdc_and_deaths(deaths):
    """The `deaths` fake, with Commons answering the SDC lookup for M4242 as `state["sdc"]` says."""
    death_answer = deaths.state["answer"]
    deaths.state["sdc"] = lambda p: _sdc([])

    def answer(p):
        return deaths.state["sdc"](p) if str(p.get("ids", "")).startswith("M") else death_answer(p)
    deaths.state["answer"] = answer
    image_rights.creator_qids_from_sdc.cache_clear()
    yield deaths
    image_rights.creator_qids_from_sdc.cache_clear()


def _sdc_page(artist=""):
    pg = _pd_us_page(artist=artist)
    pg["pageid"] = 4242
    return pg


def test_a_failed_creator_lookup_fails_closed_never_falls_back_to_artist_and_is_not_cached(sdc_and_deaths):
    painter = '<a href="https://www.wikidata.org/wiki/Q1">Painter</a>'     # died 1900: would pass on its own
    sdc_and_deaths.state["sdc"] = lambda p: _refusal("db", lag=9.0, retry_after="1")   # database lag: not re-asked
    assert list(commons.candidates([_sdc_page(artist=painter)], [])) == []
    assert image_rights.creator_qids_from_sdc(4242) is None                # a failure, told apart from "no creator"
    sdc_and_deaths.state["sdc"] = lambda p: _sdc([_creator("Q1"), _creator("Q3")])  # the lookup answers next time
    assert image_rights.creator_qids_from_sdc(4242) == ("Q1", "Q3")       # the failure was never cached
    assert list(commons.candidates([_sdc_page(artist=painter)], [])) == []   # Q3 died 1990: refused, not Q1's 1900


def test_one_creator_who_died_too_recently_refuses_the_file(sdc_and_deaths):
    sdc_and_deaths.state["sdc"] = lambda p: _sdc([_creator("Q3")])
    assert list(commons.candidates([_sdc_page()], [])) == []
    assert image_rights.judge_authors(("Q1", "Q3")) == ("refused", "", "Q3 died in 1990: protected until 2061")


def test_a_valueerror_from_a_sources_own_parsing_is_an_error_with_its_traceback(museum_http, monkeypatch, caplog):
    monkeypatch.setattr(museum_sources, "_errors_logged", set(), raising=False)
    monkeypatch.setitem(museum_sources.SOURCES, "second", lambda q, **k: int("not a year"))
    with caplog.at_level(logging.INFO, logger="src.museum_sources"), museum_sources.fetch_session("t") as session:
        museum_sources.search_all("q", [], sources=("second",))
    assert session.failed == {"second": "error"}
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warning.exc_info and warning.exc_info[0] is ValueError


# ------------------------------------------------------------------ the read-only re-check of stored bases
def test_the_recheck_script_judges_stored_bases_and_never_writes(sdc_and_deaths, tmp_path, capsys):
    from scripts import recheck_pd_bases

    def rec(name, term):
        return {"file": f"{name}.png", "source_url": f"https://commons.wikimedia.org/wiki/File:{name}.jpg",
                "license": "Public domain", "worldwide_basis": {"kind": "commons-pd-old", "source_life_term": term,
                                                               "us_basis": "pd-us-expired"}}
    pool = tmp_path / "assets" / "t1"
    pool.mkdir(parents=True)
    credits = {"images": [rec("Painted", "wikidata-p570:Q1:1900"), rec("Collected", "wikidata-p570:Q30:1930"),
                          rec("Lagged", "wikidata-p570:Q1:1900"),
                          {**rec("Templated", "pd-old-100"), "file": "templated.png"}],
               "diversity_reserve": [rec("Pair", "wikidata-p570:Q1:1900")]}
    (pool / "credits.json").write_text(json.dumps(credits), encoding="utf-8")
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file()}
    artist = {"Painted": '<a href="https://www.wikidata.org/wiki/Q1">P</a>', "Lagged": "", "Pair": "",
              "Collected": "Unknown photographer"}
    credit = {"Collected": '<a href="https://www.wikidata.org/wiki/Q30">From the collection of X</a>'}
    pageids = {"Lagged": 4242, "Pair": 4242}
    deaths_answer = sdc_and_deaths.state["answer"]

    def answer(p):
        if p.get("action") == "query":
            name = p["titles"].removeprefix("File:").removesuffix(".jpg")
            meta = {"Artist": {"value": artist[name]}, "Credit": {"value": credit.get(name, "")}}
            return _Resp({"query": {"pages": {"1": {"ns": 6, "title": p["titles"], "pageid": pageids.get(name, 0),
                                                     "imageinfo": [{"extmetadata": meta}]}}}})
        return deaths_answer(p)
    sdc_and_deaths.state["answer"] = answer
    sdc_and_deaths.state["sdc"] = lambda p: _refusal("db", lag=9.0, retry_after="1")
    assert recheck_pd_bases.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out.splitlines()
    rows = {line.split(" | ")[1]: line.split(" | ")[3:] for line in out if " | " in line}
    assert rows["Painted.png"][0] == "ok"
    assert rows["Collected.png"][0] == "would be refused"                # Credit's QID is never the author
    assert rows["Lagged.png"][0] == "could not check" and "M4242" in rows["Lagged.png"][1]
    assert rows["Pair.png"][0] == "could not check"                      # a nested record is found too
    assert "templated.png" not in rows                                   # only Wikidata life-term bases
    assert out[-1] == "Checked 4: 1 ok, 1 would be refused, 2 could not check"
    after = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after                                                 # nothing written


# ================================================================== round 4 (review RC-SOURCES R3-1)
def test_the_success_only_cache_is_thread_safe_at_its_cap():
    import collections
    import sys
    import threading

    @image_rights._cached_on_success(on_failure=None)
    def lookup(x):
        if x % 7 == 0:
            raise image_rights.LookupFailed(str(x))
        return x
    cache = next(c.cell_contents for c in lookup.strict.__closure__ if isinstance(c.cell_contents, dict))
    tallies = [collections.Counter() for _ in range(8)]   # one per thread: a shared Counter would race itself

    def worker(base):
        tally = tallies[base]
        for i in range(6000):
            try:
                tally["failed" if lookup(base * 1_000_000 + i) is None else "answered"] += 1
            except Exception as e:   # noqa: BLE001 - any exception is the defect under test
                tally[type(e).__name__] += 1
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)        # switch threads as often as possible: the eviction races show at once
    try:
        threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(interval)
    total = sum(tallies, collections.Counter())
    assert set(total) <= {"failed", "answered"}, total               # no RuntimeError, KeyError or any other
    assert len(cache) <= image_rights.CACHE_SIZE == 512
    assert not [key for key in cache if key[0][0] % 7 == 0]          # a failure is never cached
    failures = sum((k * 1_000_000 + i) % 7 == 0 for k in range(8) for i in range(6000))
    assert total["failed"] == failures                               # each failure answered on_failure (None)
