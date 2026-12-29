"""The US National Archives catalogue as a picture source (src/national_archives.py, rc104).

Nothing leaves the machine: the catalogue's answer is tests/fixtures/national_archives/search_excerpt.json, twelve
records cut from the answers saved by hand on 2026-12-28 (one of each kind the reader must tell apart; their
aggregations and reference-unit addresses left out), and requests.get is a fake that records what it was asked."""

import copy
import importlib
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import requests
from PIL import Image

from src import commons, config, credits, footage, image_rights
from src import museum_sources as ms
from src import national_archives as na
from src.source_policy import blocked_source

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "national_archives" / "search_excerpt.json"

TAKEN = {"210375401", "505633069"}
REFUSED = {
    "301667": "not a photograph",                       # a Treasury warrant: a text record
    "1634221": "not from a federal record group",       # White House Photo Office: a collection, though unrestricted
    "180326": "not a single item",                      # a file unit
    "348541884": "its use is marked 'Restricted - Fully'",
    "341666631": "its use is marked 'Undetermined'",
    "404792725": "its use is marked 'Restricted - Possibly'",
    "209278912": "no picture file we can use",          # its only file is a TIFF declared at 263 MB
    "18519886": "its own text names somebody else's claim",   # "obtained from the Jackie Martin Papers"
    "292565": "no picture file we can use",             # a GIF only
    "271784650": "no statement on its use",
}


def _answer() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _records() -> dict:
    return {hit["_id"]: hit["_source"]["record"] for hit in _answer()["body"]["hits"]["hits"]}


def _good() -> dict:
    return copy.deepcopy(_records()["210375401"])


@pytest.fixture
def catalogue(monkeypatch):
    """The saved answer for every search; `asked` lists the parameters of each one."""
    asked = []

    def answer(params):
        asked.append(dict(params))
        return _answer()
    monkeypatch.setattr(na, "_answer", answer)
    return asked


# ------------------------------------------------------------------ which records are taken
def test_the_fixture_holds_one_record_of_each_kind():
    assert set(_records()) == TAKEN | set(REFUSED)


def test_only_unrestricted_federal_photographs_are_taken(catalogue):
    found = na.search("Nixon Elvis")
    assert {c["naid"] for c in found} == TAKEN
    assert len(catalogue) == 1   # one request: the answer carries each record whole
    assert catalogue[0] == {"q": "Nixon Elvis", "levelOfDescription": "item", "availableOnline": "true",
                            "typeOfMaterials": "Photographs and other Graphic Materials", "limit": 20}


@pytest.mark.parametrize("naid", sorted(REFUSED))
def test_every_other_record_is_refused_and_says_why(naid):
    record = _records()[naid]
    assert na.refusal(record) == REFUSED[naid]
    assert na.candidate(record) is None


@pytest.mark.parametrize("naid", sorted(TAKEN))
def test_a_taken_record_has_no_refusal(naid):
    assert na.refusal(_records()[naid]) == ""


@pytest.mark.parametrize("status", ["Restricted - Fully", "Restricted - Partly", "Restricted - Possibly",
                                    "Undetermined", "Unknown", "", None, "Unrestricted - with conditions",
                                    "CC BY-SA 4.0", "CC BY-NC 4.0", "Public domain?", 0, ["Unrestricted"]])
def test_any_use_status_but_unrestricted_is_refused(status):
    record = _good()
    record["useRestriction"] = {"status": status}
    assert na.refusal(record) and na.candidate(record) is None


@pytest.mark.parametrize("use", [None, {}, "Unrestricted", ["Unrestricted"],
                                 {"status": "Unrestricted", "note": "Credit the photographer."},
                                 {"status": "Unrestricted", "specificUseRestrictions": ["Copyright"]}])
def test_an_unrestricted_status_with_anything_beside_it_or_no_statement_is_refused(use):
    record = _good()
    record["useRestriction"] = use
    assert na.refusal(record) and na.candidate(record) is None


def test_the_status_is_read_whatever_its_case_or_spacing():
    record = _good()
    record["useRestriction"] = {"status": " unrestricted "}
    assert na.refusal(record) == ""


@pytest.mark.parametrize("change, why", [
    (lambda r: r.update(accessRestriction={"status": "Restricted - Partly"}),
     "access to it is restricted or not stated"),
    (lambda r: r.pop("accessRestriction"), "access to it is restricted or not stated"),
    (lambda r: r.update(levelOfDescription="fileUnit"), "not a single item"),
    (lambda r: r.update(generalRecordsTypes=["Textual Records"]), "not a photograph"),
    (lambda r: r.update(generalRecordsTypes=None), "not a photograph"),
    (lambda r: r.update(naId=None), "no National Archives identifier"),
    (lambda r: r.update(naId="12/../3"), "no National Archives identifier"),
    (lambda r: r.update(ancestors=[]), "not from a federal record group"),
    (lambda r: r.update(ancestors=[{"levelOfDescription": "series", "title": "A series"}]),
     "not from a federal record group"),
    (lambda r: r["ancestors"].append({"levelOfDescription": "collection", "title": "Donated papers"}),
     "not from a federal record group"),
    (lambda r: r.update(copyrightDates=[{"year": 1950}]), "its own text names somebody else's claim"),
    (lambda r: r.update(scopeAndContentNote="Photo courtesy of the Daily Planet."),
     "its own text names somebody else's claim"),
    (lambda r: r.update(title="Parade. © 1950 A. Photographer"), "its own text names somebody else's claim"),
    (lambda r: r.update(generalNotes=[{"note": "Associated Press photograph."}]),
     "its own text names somebody else's claim"),
    (lambda r: r.update(contributors=[{"contributorType": "Photographer", "authorityType": "organization",
                                       "heading": "Wide World Photos"}]), "its own text names somebody else's claim"),
    (lambda r: r.update(digitalObjects=[]), "no picture file we can use"),
    (lambda r: r.update(digitalObjects="none"), "no picture file we can use"),
])
def test_what_else_refuses_a_record(change, why):
    record = _good()
    change(record)
    assert na.refusal(record) == why


@pytest.mark.parametrize("url", [
    "http://catalog.archives.gov/medialz/a.jpg",                 # not https
    "https://catalog.archives.gov.example.org/medialz/a.jpg",    # another host that begins alike
    "https://s3.amazonaws.com/NARAprodstorage/a.jpg",            # a host no saved answer named
    "https://user:secret@catalog.archives.gov/medialz/a.jpg",
    "https://catalog.archives.gov:8443/medialz/a.jpg",
    "https://127.0.0.1/a.jpg", "", None,
])
def test_a_picture_file_anywhere_but_the_catalogues_own_https_host_is_no_picture(url):
    record = _good()
    record["digitalObjects"] = [{"objectType": "Image (JPG)", "objectUrl": url, "objectFileSize": 5000}]
    assert na.refusal(record) == "no picture file we can use"


def test_the_jpeg_is_preferred_and_a_tiff_within_the_cap_is_taken_when_there_is_none(monkeypatch):
    both = _records()["505633069"]   # a TIFF first, then its JPEG
    assert [o["objectType"] for o in both["digitalObjects"]] == ["Image (TIFF)", "Image (JPG)"]
    assert na.candidate(both)["download_url"].endswith("114-P-37-NM-260_002.jpg")
    tiff = _records()["209278912"]   # a TIFF only, declared at 263 MB
    assert na.candidate(tiff) is None
    tiff["digitalObjects"][0]["objectFileSize"] = 30 * 1024 * 1024
    assert na.candidate(tiff)["download_url"].endswith("554-NP-064.tif")
    monkeypatch.setattr(config, "COMMONS_DOWNLOAD_MAX_MB", 10)   # the project's own download cap decides
    assert na.candidate(tiff) is None


# ------------------------------------------------------------------ what a candidate records
def test_a_candidate_records_its_page_identifier_creator_and_licence(catalogue):
    found = {c["naid"]: c for c in na.search("anything")}
    cand = found["210375401"]
    assert cand["source_url"] == "https://catalog.archives.gov/id/210375401"
    assert cand["title"].endswith("(National Archives 210375401)") and cand["title"].startswith("We Were There")
    assert cand["download_url"] == ("https://catalog.archives.gov/medialz/stillpix/064-cfda/64-CFDA-20100106-01/"
                                    "64-CFDA-20100106-01-044.jpg")
    assert cand["artist"] == "National Archives and Records Administration"
    assert cand["license"] == "PD-USGov" and cand["provider"] == "nara" and cand["year"] == 2010
    assert cand["attribution_required"] is False
    basis = cand["worldwide_basis"]
    assert basis["kind"] == "us-federal-work" and basis["third_party"] is False
    assert basis["evidence"] == cand["source_url"] and basis["record_group"] == 64 and basis["checked_at"]
    assert basis["statement"] == "Unrestricted" and "17 U.S.C. 105" in basis["scope"]
    assert found["505633069"]["artist"] == "Department of Agriculture. Soil Conservation Service"
    assert found["505633069"]["year"] == 1937


def test_a_candidate_has_the_shape_of_every_museum_candidate(catalogue):
    museum = ms._candidate()
    for cand in na.search("anything"):
        assert set(museum) <= set(cand)


def test_a_candidate_passes_the_projects_own_rights_checks(catalogue):
    for cand in na.search("anything"):
        assert credits.license_allowed(cand["license"]) and image_rights.public_domain(cand["license"])
        assert not credits.is_share_alike(cand["license"])
        assert image_rights.recorded_basis_ok(cand) and not image_rights.rights_held(cand)
        assert credits.rights_gap(cand) == "" and credits.rights_evidence_ok(cand)
        assert not blocked_source(cand)
        assert footage.url_allowed(cand["download_url"], "nara") and footage.url_allowed(cand["download_url"], None)
        assert not footage.url_allowed(cand["download_url"], "met")


def test_the_photographer_is_the_creator_when_the_record_names_one():
    record = _good()
    record["contributors"] = [
        {"contributorType": "Author", "authorityType": "person", "heading": "Writer, Some, 1900-1980"},
        {"contributorType": "Photographer", "authorityType": "person", "heading": "Rowe, Abbie, 1905-1967"}]
    assert na.creator(record) == "Abbie Rowe"
    record["contributors"] = [{"contributorType": "Photographer", "authorityType": "organization",
                               "heading": "Department of Defense. Department of the Army. (09/18/1947 - )"}]
    assert na.creator(record) == "Department of Defense. Department of the Army"
    record["contributors"], record["ancestors"] = [], [{"levelOfDescription": "recordGroup", "recordGroupNumber": 1}]
    assert na.creator(record) == "U.S. National Archives and Records Administration"


def test_the_search_gives_at_most_the_number_asked_for_once_each(catalogue, monkeypatch):
    assert len(na.search("anything", limit=1)) == 1
    doubled = _answer()
    doubled["body"]["hits"]["hits"] *= 2
    monkeypatch.setattr(na, "_answer", lambda params: doubled)
    assert sorted(c["naid"] for c in na.search("anything")) == sorted(TAKEN)


@pytest.mark.parametrize("answer", [None, {}, {"body": None}, {"body": {"hits": {"hits": "none"}}},
                                    {"body": {"hits": {"hits": [None, 3, {"_source": None}, {"_source": {}}]}}}])
def test_an_answer_of_another_shape_gives_nothing(monkeypatch, answer):
    monkeypatch.setattr(na, "_answer", lambda params: answer)
    assert na.search("anything") == []


def test_an_empty_search_asks_nothing(catalogue):
    assert na.search("   ") == [] and catalogue == []


# ------------------------------------------------------------------ the request itself
class _Reply:
    def __init__(self, status=200, body=b"", headers=None, url=""):
        self.status_code, self.content, self.url = status, body, url
        self.headers = {"Content-Type": "application/json; charset=UTF-8", **(headers or {})}
        self.closed = False

    @property
    def is_redirect(self):
        return "Location" in self.headers and self.status_code in (301, 302, 303, 307, 308)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def iter_content(self, n):
        yield self.content

    def close(self):
        self.closed = True


@pytest.fixture
def net(monkeypatch):
    """requests.get answers from `net.replies` (a list used in order; its last one is repeated); `net.seen` is every
    request. No pause is slept, and no hold from another test stands."""
    class Net:
        replies: list = []
        seen: list = []
        slept: list = []

    def get(url, params=None, headers=None, timeout=None, **kw):
        Net.seen.append({"url": url, "params": params, "headers": headers, "timeout": timeout, **kw})
        reply = Net.replies[min(len(Net.seen), len(Net.replies)) - 1]
        return reply(url) if callable(reply) else reply
    Net.replies, Net.seen, Net.slept = [], [], []
    monkeypatch.setattr(commons.requests, "get", get)
    monkeypatch.setattr(commons.time, "sleep", Net.slept.append)
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(na, "_last_search", 0.0)
    return Net


def test_one_plain_request_with_a_timeout_and_no_contact(net):
    net.replies = [_Reply(body=FIXTURE.read_bytes())]
    assert {c["naid"] for c in na.search("Nixon  Elvis ")} == TAKEN
    assert len(net.seen) == 1
    sent = net.seen[0]
    assert sent["url"] == "https://catalog.archives.gov/proxy/records/search"
    assert sent["params"]["q"] == "Nixon Elvis" and sent["params"]["limit"] == 20
    assert sent["timeout"] == na.TIMEOUT and sent["stream"] is True
    agent = sent["headers"]["User-Agent"]
    assert agent == commons.PLAIN_HEADERS["User-Agent"] and "@" not in agent
    assert agent.startswith("RelicAndRiddleBot/1.0")


def test_searches_are_paced(net, monkeypatch):
    net.replies = [_Reply(body=FIXTURE.read_bytes())]
    na.search("first")
    assert not any(wait > 1.0 for wait in net.slept)   # the first of a burst is not held back
    monkeypatch.setattr(na, "_last_search", na.time.monotonic())
    na.search("second")
    assert any(na.PAUSE - 0.5 < wait <= na.PAUSE for wait in net.slept)


def test_a_429_stops_the_source_at_once_and_nothing_is_asked_again(net, tmp_path, monkeypatch):
    monkeypatch.setattr(na, "HOLD_FILE", tmp_path / "hold.json")
    net.replies = [_Reply(status=429, headers={"Retry-After": "1"})]   # a wait short enough to be waited out
    with pytest.raises(commons.RateLimited):
        na.search("Nixon Elvis")
    assert len(net.seen) == 1                       # not asked again after its Retry-After
    assert not any(wait > 1.0 for wait in net.slept)   # and nothing was waited out
    assert commons.held_hosts() == ["catalog.archives.gov"] and commons.held_hosts(wikimedia=True) == []
    with pytest.raises(commons.RateLimited):
        na.search("another search")
    with pytest.raises(commons.RateLimited):        # its picture files are on the same host: not asked for either
        commons.download_jpeg("https://catalog.archives.gov/medialz/a.jpg", tmp_path / "a.png", provider="nara")
    assert len(net.seen) == 1
    until = datetime.fromisoformat(json.loads((tmp_path / "hold.json").read_text(encoding="utf-8"))["until"])
    left = (until - datetime.now(UTC)).total_seconds()
    assert commons.RATE_LIMIT_HOLD - 60 < left <= commons.RATE_LIMIT_HOLD


def test_a_hold_another_process_met_is_kept(net, tmp_path, monkeypatch):
    hold = tmp_path / "hold.json"
    monkeypatch.setattr(na, "HOLD_FILE", hold)
    hold.write_text(json.dumps({"until": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()}), encoding="utf-8")
    net.replies = [_Reply(body=FIXTURE.read_bytes())]
    with pytest.raises(commons.RateLimited):
        na.search("Nixon Elvis")
    assert net.seen == []
    hold.write_text(json.dumps({"until": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()}), encoding="utf-8")
    assert len(na.search("Nixon Elvis")) == 2 and len(net.seen) == 1   # a hold that has ended holds nothing
    for unreadable in ("{", "[]", '{"until": "soon"}', '{"until": "2026-12-29T10:00:00"}'):
        hold.write_text(unreadable, encoding="utf-8")
        assert len(na.search("Nixon Elvis")) == 2


def test_a_long_retry_after_is_kept_whole(net, tmp_path, monkeypatch):
    monkeypatch.setattr(na, "HOLD_FILE", tmp_path / "hold.json")
    net.replies = [_Reply(status=429, headers={"Retry-After": "7200"})]
    with pytest.raises(commons.RateLimited):
        na.search("Nixon Elvis")
    until = datetime.fromisoformat(json.loads((tmp_path / "hold.json").read_text(encoding="utf-8"))["until"])
    assert 7100 < (until - datetime.now(UTC)).total_seconds() <= 7200


def test_a_429_on_a_picture_file_is_final_too(net, tmp_path):
    net.replies = [_Reply(status=429, headers={"Retry-After": "1"})]
    with pytest.raises(commons.RateLimited):
        commons.download_jpeg("https://catalog.archives.gov/medialz/a.jpg", tmp_path / "a.png", provider="nara")
    assert len(net.seen) == 1 and commons.held_hosts() == ["catalog.archives.gov"]


def test_another_hosts_429_is_still_waited_out_as_before(net, tmp_path):
    """STOP_AT_429 names the catalogue alone: The Met's short Retry-After is honoured and the file asked for again."""
    net.replies = [_Reply(status=429, headers={"Retry-After": "1"}), _Reply(status=404)]
    with pytest.raises(requests.HTTPError):
        commons.download_jpeg("https://images.metmuseum.org/a.jpg", tmp_path / "a.png", provider="met")
    assert len(net.seen) == 2 and commons.held_hosts() == []


@pytest.mark.parametrize("status", [403, 404, 500, 503])
def test_a_refusal_or_an_outage_is_one_request_and_a_failed_source(net, status):
    net.replies = [_Reply(status=status)]
    with pytest.raises(requests.RequestException):
        na.search("Nixon Elvis")
    assert len(net.seen) == 1 and commons.held_hosts() == []


def test_an_answer_past_the_size_limit_is_not_read(net, monkeypatch):
    monkeypatch.setattr(na, "ANSWER_MAX_BYTES", 1000)
    declared = _Reply(body=b"{}", headers={"Content-Length": "5000"})
    net.replies = [declared]
    assert na.search("Nixon Elvis") == [] and declared.closed
    net.replies = [_Reply(body=FIXTURE.read_bytes())]   # larger than it says: read no further than the limit
    assert na.search("Nixon Elvis") == []


@pytest.mark.parametrize("body", [b"<html>Just a moment...</html>", b"", b"[1, 2]",
                                  json.dumps({"statusCode": 500, "body": {}}).encode()])
def test_an_answer_that_is_not_the_catalogues_gives_nothing_and_is_not_cached(net, body, monkeypatch):
    monkeypatch.setitem(ms.SOURCES, "nara", ms.national_archives_search)
    net.replies = [_Reply(body=body)]
    found, tally = ms._ask("nara", "Nixon Elvis")
    assert found == [] and tally.failed and tally.incomplete and not tally.error


# ------------------------------------------------------------------ the picture goes through the shared download
def _picture(size=(2000, 1600)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (120, 90, 60)).save(buf, "JPEG")
    return buf.getvalue()


def test_a_picture_is_downloaded_through_the_shared_guards(net, tmp_path, monkeypatch):
    url = "https://catalog.archives.gov/medialz/stillpix/a.jpg"
    net.replies = [_Reply(body=_picture(), headers={"Content-Type": "image/jpeg"})]
    assert commons.download_jpeg(url, tmp_path / "a.png", min_pixels=commons.MIN_PIXELS) == (2000, 1600)
    assert commons.stored(tmp_path / "a.png").is_file()
    assert net.seen[0]["headers"]["User-Agent"] == commons.PLAIN_HEADERS["User-Agent"]
    net.replies = [_Reply(body=_picture((400, 300)), headers={"Content-Type": "image/jpeg"})]
    with pytest.raises(ValueError, match="Resolution too low"):   # the size floors of every picture
        commons.download_jpeg(url, tmp_path / "b.png", min_pixels=commons.MIN_PIXELS)
    monkeypatch.setattr(config, "COMMONS_DOWNLOAD_MAX_MB", 1)
    net.replies = [_Reply(body=b"", headers={"Content-Length": str(3 * 1024 * 1024)})]
    with pytest.raises(ValueError, match="too large"):            # the size cap
        commons.download_jpeg(url, tmp_path / "c.png")
    seen = len(net.seen)
    net.replies = [_Reply(status=302, headers={"Location": "https://elsewhere.example.org/a.jpg"})]
    with pytest.raises(ValueError):                               # a redirect off the catalogue's host is not followed
        commons.download_jpeg(url, tmp_path / "d.png", provider="nara")
    assert [r["url"] for r in net.seen[seen:]] == [url]


# ------------------------------------------------------------------ registered behind the setting
def test_the_source_is_off_by_default_and_named_in_the_template():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assert lines.count("NATIONAL_ARCHIVES_ENABLED=false") == 1
    code = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    assert '(os.getenv("NATIONAL_ARCHIVES_ENABLED") or "false")' in code


def test_the_setting_registers_the_source_and_nothing_else_does(monkeypatch):
    try:
        monkeypatch.setattr(config, "NATIONAL_ARCHIVES_ENABLED", False)
        assert set(importlib.reload(ms).SOURCES) == {"met"}
        monkeypatch.setattr(config, "NATIONAL_ARCHIVES_ENABLED", True)
        assert list(importlib.reload(ms).SOURCES) == ["met", "nara"]   # asked after The Met
        assert ms.SOURCES["nara"] is ms.national_archives_search
    finally:
        monkeypatch.undo()
        importlib.reload(ms)


def test_its_provider_has_its_hosts():
    assert footage.ALLOWED_HOSTS[na.PROVIDER] == {na.HOST} and na.PROVIDER in footage.IMAGE_PROVIDERS
    assert na.HOST in commons.STOP_AT_429 and not commons.is_wikimedia(na.HOST)


def test_only_a_picture_that_names_the_subject_reaches_the_set(catalogue, monkeypatch):
    """As for The Met: the catalogue answers any record with a word of the search, so the keywords decide."""
    monkeypatch.setattr(ms, "SOURCES", {"nara": ms.national_archives_search})
    assert [c["naid"] for c in ms.search_all("dust storm", ["dust cloud"])] == ["505633069"]
    assert ms.search_all("dust storm", ["hindenburg"]) == []
    found = ms.cached_search("dust storm", ["clayton"], limit=6)
    assert [c["naid"] for c in found] == ["505633069"] and len(catalogue) == 3
    assert [c["naid"] for c in ms.cached_search("dust storm", ["clayton"], limit=6)] == ["505633069"]
    assert len(catalogue) == 3   # the line search's answer is cached: no fourth request


def test_a_source_that_fails_is_not_asked_again_in_its_fetch(net, tmp_path, monkeypatch):
    monkeypatch.setattr(na, "HOLD_FILE", tmp_path / "hold.json")
    monkeypatch.setattr(ms, "SOURCES", {"nara": ms.national_archives_search})
    net.replies = [_Reply(status=429)]
    with ms.fetch_session("a topic") as session:
        assert ms.search_all("first search", ["nixon"]) == []
        assert ms.search_all("second search", ["nixon"]) == []
    assert len(net.seen) == 1 and session.failed == {"nara": "no answer"}
