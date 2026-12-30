"""The US National Archives catalogue as a picture source (src/national_archives.py, rc104).

Nothing leaves the machine: the catalogue's answer is tests/fixtures/national_archives/search_excerpt.json, records
cut from the answers saved by hand on 2026-12-28 (one of each kind the reader must tell apart; their aggregations
and reference-unit addresses left out; the records added for the review of 2026-12-29 are cut to the fields the
reader reads), and requests.get is a fake that records what it was asked."""

import copy
import importlib
import io
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import requests
from PIL import Image

from src import archives_hold, commons, config, credits, footage, image_rights
from src import museum_sources as ms
from src import national_archives as na
from src.source_policy import blocked_source

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "national_archives" / "search_excerpt.json"

NO_SERIES = "its series is not one read as an agency's own photographs"
ORIGIN = "its series or file names another origin"
NOT_PHOTOGRAPHER = "it names a contributor who is not its photographer"
NOT_FEDERAL = "its photographer is an organisation that is not a federal department"
DRAWN = "a drawn or printed work, or its stock is not a photograph's"
CLAIM = "its own text names somebody else's claim"
UNKNOWN = "its own text says who took it is unknown"
OLDER = "older than its series: a copy of an earlier picture"
TIFF_ONLY = "its only picture file is a TIFF"
NO_FILE = "no picture file we can use"

TAKEN = {
    "210375401",   # National Archives staff at its own event (64-CFDA)
    "6438092",     # the armed services' digital file: a sergeant behind the camera, released to the public
    "176888700",   # Army Signal Corps, 1944
    "517752",      # the Powell Survey: three photographers named
    "204827957",   # the Air Force's own file
    "219777838",   # War Relocation Authority: Dorothea Lange named as its photographer
}
REFUSED = {
    "301667": "not a photograph",                       # a Treasury warrant: a text record
    "1634221": "not from a federal record group",       # White House Photo Office: a collection, though unrestricted
    "180326": "not a single item",                      # a file unit
    "348541884": "its use is marked 'Restricted - Fully'",
    "341666631": "its use is marked 'Undetermined'",
    "404792725": "its use is marked 'Restricted - Possibly'",
    "271784650": "no statement on its use",
    # in a federal record group, and not an agency's own photograph (the review of 2026-12-29): each was taken, and
    # recorded as a federal work, by "it is in a record group"
    "6012266": NO_SERIES,    # Berryman cartoon, Senate records: an artist and the Washington Evening Star
    "6010255": NO_SERIES,    # Berryman cartoon: an artist and the Washington Post Company
    "533746": NO_SERIES,     # Mole & Thomas's "Human Statue of Liberty": American Unofficial Collection
    "523378": NO_SERIES,     # Lewis Hine for the National Child Labor Committee, in the Children's Bureau's records
    "155823097": NO_SERIES,  # Henry Peabody Collection, in the National Park Service's records
    "16577371": NO_SERIES,   # British Photographs of World War I, in the War Department's records
    "44267235": NO_SERIES,   # World War II Foreign Posters: printed for His Majesty's Stationery Office
    "515356": NO_SERIES,     # a federal poster (Office of War Information): drawn, not a photograph
    "505633069": NO_SERIES,  # Soil Conservation Service's general file: "Photographer: Al Carter, Clayton, New Mex."
    "209278912": NO_SERIES,  # a file not on the list (and its only file is a TIFF declared at 263 MB)
    "18519886": NO_SERIES,   # National Archives historic file: "obtained from the Jackie Martin Papers"
    "292565": NO_SERIES,     # a series not on the list (and a GIF only)
    # in a series that is taken, and still not the agency's own photograph
    "6598341": OLDER,        # San Francisco 1906 by the San Francisco Examiner, copied into a file begun in 1982
    "6344758": DRAWN,        # "Artwork: ... Artist: George Guzzi" in the armed services' digital file
    "6385481": UNKNOWN,      # "Scene Camera Operator: Unknown"
    "539961": TIFF_ONLY,     # Dorothea Lange for the War Relocation Authority: no JPEG, and a TIFF is not taken yet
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


@pytest.mark.parametrize("bad", ["²", "２", "0", -4, "2" * 5000])
@pytest.mark.parametrize("level", ["item", "series"])
def test_corrupt_identifiers_neither_pass_nor_stop_the_next_record(monkeypatch, level, bad):
    good, broken = _good(), _good()
    target = broken if level == "item" else na._series(broken)
    target["naId"] = bad
    assert na.refusal(broken) and na.candidate(broken) is None
    hits = [{"_source": {"record": record}} for record in (broken, good)]
    monkeypatch.setattr(na, "_answer", lambda _: {"body": {"hits": {"hits": hits}}})
    assert [r["naid"] for r in na.search("photographs")] == [str(good["naId"])]


@pytest.mark.parametrize("source", ["invalid", 8, ["bad"]])
def test_unreadable_search_hit_cannot_shadow_the_next_record(source):
    good = _good()
    hits = [{"_source": source}, {"_source": {"record": good}}]
    assert na._records({"body": {"hits": {"hits": hits}}}) == [good]


@pytest.mark.parametrize("bad", [
    lambda r: r.update(generalNotes="Associated Press photograph."),
    lambda r: r.update(generalNotes=[{"wrong": "Associated Press photograph."}]),
    lambda r: r["accessRestriction"].update(note="Subject to an additional condition"),
    lambda r: r["ancestors"].append("unknown"),
    lambda r: r["ancestors"].append(dict(na._series(r), naId="5000")),
    lambda r: r["physicalOccurrences"].append("other stock"),
    lambda r: r["physicalOccurrences"][0]["mediaOccurrences"].append(None),
    lambda r: r["digitalObjects"].append(None),
    lambda r: r.update(productionDates=["unknown"]),
    lambda r: r.update(productionDates=[{"year": "1801"}]),
    lambda r: r.update(contributors=[{"contributorType": ["Photographer"], "authorityType": "person"}]),
])
def test_a_malformed_condition_in_a_good_record_is_not_dropped(bad):
    record = _good()
    bad(record)
    assert na.refusal(record) and na.candidate(record) is None


def test_another_process_may_set_a_hold_while_this_search_is_waiting(net, tmp_path, monkeypatch):
    hold = tmp_path / "hold.json"
    monkeypatch.setattr(archives_hold, "HOLD_FILE", hold)
    monkeypatch.setattr(na, "_last_search", na.time.monotonic())
    net.replies = [_Reply(body=FIXTURE.read_bytes())]

    def wait(_seconds):
        hold.write_text(json.dumps({"until": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()}), encoding="utf-8")

    monkeypatch.setattr(na.time, "sleep", wait)
    with pytest.raises(commons.RateLimited):
        na.search("photographs")
    assert hold.exists() and net.seen == []


@pytest.mark.parametrize("operation", ["search", "file"])
@pytest.mark.parametrize("persistent", [False, True])
def test_archives_hold_arriving_during_final_wait_prevents_dispatch(net, tmp_path, monkeypatch, operation, persistent):
    hold = tmp_path / "hold.json"
    monkeypatch.setattr(archives_hold, "HOLD_FILE", hold)
    net.replies = [_Reply(status=404)]

    def final_pause(seconds):
        net.slept.append(seconds)
        if persistent:
            until = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
            hold.write_text(json.dumps({"until": until}), encoding="utf-8")
        else:
            commons._held_until[na.HOST] = na.time.monotonic() + 300

    monkeypatch.setattr(commons.time, "sleep", final_pause)
    with pytest.raises(commons.RateLimited):
        if operation == "search":
            na.search("photographs")
        else:
            commons.download_jpeg(f"https://{na.HOST}/medialz/a.jpg", tmp_path / "a.png", provider="nara")
    assert net.seen == [] and net.slept == [1.0]


def test_file_429_also_stops_search_in_the_next_process(net, tmp_path, monkeypatch):
    monkeypatch.setattr(archives_hold, "HOLD_FILE", tmp_path / "hold.json")
    net.replies = [_Reply(status=429, headers={"Retry-After": "7200"}), _Reply(body=FIXTURE.read_bytes())]
    with pytest.raises(commons.RateLimited):
        commons.download_jpeg(f"https://{na.HOST}/medialz/a.jpg", tmp_path / "a.png", provider="nara")
    commons._held_until.clear()
    with pytest.raises(commons.RateLimited):
        na.search("photographs")
    assert len(net.seen) == 1


@pytest.mark.parametrize("start", [{"year": "1982"}, {"year": False}, {"year": 0}, {"year": -1}, {}, "1982", None])
def test_archives_series_with_an_unreadable_start_cannot_admit_an_old_copy(start):
    record = _good()
    record["productionDates"] = [{"year": 1906}]
    series = na._series(record)
    series["inclusiveStartDate"] = {"year": 1982}
    assert na.refusal(record) == OLDER
    series["inclusiveStartDate"] = start
    assert na.refusal(record) and na.candidate(record) is None


@pytest.mark.parametrize("change", [
    lambda r: r.update(generalNotes=[{"note": "Description", "credit": "Associated Press photograph."}]),
    lambda r: r["ancestors"].append({"levelOfDescription": ["collection"]}),
    lambda r: r["ancestors"].append({"levelOfDescription": "Collection "}),
    lambda r: r["ancestors"].append({"levelOfDescription": "unrecognised"}),
    lambda r: na._series(r).pop("inclusiveStartDate"),
])
def test_archives_ambiguous_provenance_is_not_silently_discarded(change):
    record = _good()
    change(record)
    assert na.refusal(record) and na.candidate(record) is None


@pytest.mark.parametrize("mode", ["process", "file", "429"])
@pytest.mark.parametrize("route", ["reference", "article", "shared"])
def test_every_archives_route_respects_the_same_hold(net, tmp_path, monkeypatch, mode, route):
    from src import free_evidence, image_gen

    file = tmp_path / "hold.json"
    monkeypatch.setattr(archives_hold, "HOLD_FILE", file)
    heads = []
    monkeypatch.setattr(commons.requests, "head", lambda *a, **kw: heads.append(a) or _Reply(status=404))
    if mode == "process":
        commons._held_until[na.HOST] = na.time.monotonic() + 3600
    elif mode == "file":
        archives_hold.keep(3600)

    class Refusal(_Reply):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    net.replies = [Refusal(status=429, headers={"Retry-After": "7200"})]
    url = f"https://{na.HOST}/medialz/f.jpg"
    for _ in range(2):
        if route == "reference":
            record = {"download_url": url, "provider": "nara"}
            assert image_gen._download_reference(record, tmp_path) is None
        elif route == "article":
            assert free_evidence._page_text(url, na.time.monotonic() + 10) is None
        else:
            with pytest.raises(commons.RateLimited):
                commons.get(f"https://{na.HOST.upper()}./id/15", headers={"X-Caller": "irrelevant"})
        if mode == "429":
            commons._held_until.clear()   # the next caller may be another process
    assert heads == []
    assert len(net.seen) == (1 if mode == "429" else 0)
    if net.seen:
        assert net.seen[0]["headers"] == commons.PLAIN_HEADERS
        assert (archives_hold.held_until() - datetime.now(UTC)).total_seconds() > 7100


def test_a_shorter_overlapping_archives_reply_keeps_the_later_expiry(net, tmp_path, monkeypatch):
    monkeypatch.setattr(archives_hold, "HOLD_FILE", tmp_path / "hold.json")

    def another_reply(_):
        # An earlier request is already in flight when a concurrent one records this longer hold.
        commons._held_until[na.HOST] = na.time.monotonic() + 7200
        archives_hold.keep(7200)
        return _Reply(status=429, headers={"Retry-After": "1"})

    net.replies = [another_reply]
    with pytest.raises(commons.RateLimited):
        commons.download_jpeg(f"https://{na.HOST}/medialz/file.jpg", tmp_path / "photo.png", provider="nara")
    assert len(net.seen) == 1
    assert commons._held_until[na.HOST] - na.time.monotonic() > 7100
    assert (archives_hold.held_until() - datetime.now(UTC)).total_seconds() > 7100


@pytest.mark.parametrize("seconds", [(7200, 600), (600, 7200)])
def test_saved_archives_hold_keeps_the_longest_active_deadline(tmp_path, monkeypatch, seconds):
    monkeypatch.setattr(archives_hold, "HOLD_FILE", tmp_path / "hold.json")
    for value in seconds:
        archives_hold.keep(value)
    assert (archives_hold.held_until() - datetime.now(UTC)).total_seconds() > 7100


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
    (lambda r: r.update(generalRecordsTypes=["Textual Records", "Photographs and other Graphic Materials"]),
     "not a photograph"),   # a report or a booklet with pictures in it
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
    (lambda r: r.update(contributors=[{"contributorType": "Photographer", "authorityType": "person",
                                       "heading": "Smith, Jo, Wide World Photos"}]),
     "its own text names somebody else's claim"),
    (lambda r: r.update(scopeAndContentNote="Captured German photograph."), CLAIM),
    (lambda r: r.update(scopeAndContentNote="British official photograph, released by the Admiralty."), CLAIM),
    (lambda r: r.update(scopeAndContentNote="Boeing Aircraft Company photo."), CLAIM),
    (lambda r: r.update(scopeAndContentNote="A. Arguinzoni Foto."), CLAIM),
    (lambda r: r.update(scopeAndContentNote="Scene Camera Operator: Unknown Release Status: Released to Public"),
     UNKNOWN),
    (lambda r: r.update(scopeAndContentNote="Photographer: Unknown."), UNKNOWN),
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


def test_only_a_jpeg_is_taken_and_a_tiff_alone_is_refused_for_now():
    both = _records()["176888700"]   # a JPEG, then its TIFF
    assert [o["objectType"] for o in both["digitalObjects"]] == ["Image (JPG)", "Image (TIFF)"]
    assert na.candidate(both)["download_url"].endswith(".jpg")
    both["digitalObjects"].reverse()   # whatever their order
    assert na.candidate(both)["download_url"].endswith(".jpg")
    old_scan = _records()["517752"]   # the catalogue's small GIF first, then the JPEG
    assert [o["objectType"] for o in old_scan["digitalObjects"]] == ["Image (GIF)", "Image (JPG)"]
    assert na.candidate(old_scan)["download_url"].endswith(".jpg")
    tiff = _records()["539961"]   # in a series that is taken, with a TIFF alone
    assert [o["objectType"] for o in tiff["digitalObjects"]] == ["Image (TIFF)"]
    assert na.refusal(tiff) == TIFF_ONLY and na.candidate(tiff) is None
    tiff["digitalObjects"][0]["objectFileSize"] = 2 * 1024 * 1024   # small or not: no TIFF has been decoded here
    assert na.refusal(tiff) == TIFF_ONLY
    gif = _good()
    gif["digitalObjects"] = [{"objectType": "Image (GIF)", "objectUrl": "https://catalog.archives.gov/a.gif"}]
    assert na.refusal(gif) == NO_FILE


@pytest.mark.parametrize("declared", [1234, None, 0, "1234", True])
def test_the_size_a_record_declares_is_not_what_lets_a_file_through(declared, tmp_path, net, monkeypatch):
    """A third of the saved records declare the placeholder 1234, or nothing: the record is still a candidate, and
    the cap that holds is the download's own, which counts the bytes it reads."""
    record = _good()
    record["digitalObjects"] = [{"objectType": "Image (JPG)", "objectFileSize": declared,
                                 "objectUrl": "https://catalog.archives.gov/medialz/a.jpg"}]
    cand = na.candidate(record)
    assert cand["download_url"] == "https://catalog.archives.gov/medialz/a.jpg"
    monkeypatch.setattr(config, "COMMONS_DOWNLOAD_MAX_MB", 1)
    net.replies = [_Reply(body=b"x" * (2 * 1024 * 1024), headers={"Content-Type": "image/jpeg"})]   # no length said
    with pytest.raises(ValueError, match="too large"):
        commons.download_jpeg(cand["download_url"], tmp_path / "a.png", provider="nara")


def test_a_size_declared_over_the_cap_refuses_the_file_early(monkeypatch):
    record = _good()
    record["digitalObjects"][0]["objectFileSize"] = 60 * 1024 * 1024
    assert len(record["digitalObjects"]) == 1 and na.refusal(record) == NO_FILE
    monkeypatch.setattr(config, "COMMONS_DOWNLOAD_MAX_MB", 100)   # the project's own download cap decides
    assert na.refusal(record) == ""


# ------------------------------------------------------------------ in a record group is not made by the government
def _series_of(record: dict) -> int:
    return next(a["naId"] for a in record["ancestors"] if a["levelOfDescription"] == "series")


def test_the_real_records_the_review_found_are_each_refused_by_more_than_the_list_of_series(monkeypatch):
    """Were one of their series ever put on the list by mistake, the next rule still refuses the record."""
    records = _records()
    for naid in ("6012266", "6010255", "533746", "523378", "155823097", "16577371", "44267235", "515356"):
        monkeypatch.setitem(na.AGENCY_SERIES, _series_of(records[naid]), "listed by mistake")
        assert na.refusal(records[naid]) == ORIGIN, naid
    # "Unofficial Collection", "Committee", "Collection", "British", "Foreign Posters", "Posters", "Cartoon Collection"
    monkeypatch.setattr(na, "OTHER_ORIGIN", re.compile("(?!)"))   # and were the title's words not read either
    for naid in ("6012266", "6010255"):   # an Artist and a Publisher: not a photographer
        assert {c["contributorType"] for c in records[naid]["contributors"]} == {"Artist", "Publisher"}
        assert na.refusal(records[naid]) == NOT_PHOTOGRAPHER
        del records[naid]["contributors"]
        assert na.refusal(records[naid]) == DRAWN   # on "Paper"
    for naid in ("44267235", "515356"):   # a poster is a "Photomechanical Print", foreign or federal
        assert na.refusal(records[naid]) == DRAWN


@pytest.mark.parametrize("contributors, why", [
    ([{"contributorType": "Artist", "authorityType": "person", "heading": "Berryman, Clifford Kennedy, 1869-1949"}],
     NOT_PHOTOGRAPHER),
    ([{"contributorType": "Photographer", "authorityType": "person", "heading": "Rowe, Abbie, 1905-1967"},
      {"contributorType": "Publisher", "authorityType": "organization", "heading": "Washington Evening Star"}],
     NOT_PHOTOGRAPHER),
    ([{"contributorType": "Author", "authorityType": "organization", "heading": "National Child Labor Committee"}],
     NOT_PHOTOGRAPHER),
    ([{"contributorType": "Donor", "authorityType": "person", "heading": "Peabody, Henry"}], NOT_PHOTOGRAPHER),
    ([{"contributorType": "photographer", "authorityType": "person", "heading": "Rowe, Abbie"}], NOT_PHOTOGRAPHER),
    ([{"authorityType": "person", "heading": "Rowe, Abbie"}], NOT_PHOTOGRAPHER),          # no type stated
    ([{"contributorType": "Photographer", "authorityType": "organization", "heading": "Mole & Thomas"}], NOT_FEDERAL),
    ([{"contributorType": "Photographer", "authorityType": "organization",
       "heading": "Brady National Photographic Art Gallery (Washington, D.C.) (1858 - ?)"}], NOT_FEDERAL),
    ([{"contributorType": "Photographer", "authorityType": "organization",
       "heading": "Department of Photography, Acme Pictures"}], NOT_FEDERAL),
    ([{"contributorType": "Photographer", "heading": "Rowe, Abbie"}], NOT_FEDERAL),       # neither person nor body
    (["Rowe, Abbie"], "its contributors cannot be read"),
    ("Rowe, Abbie", "its contributors cannot be read"),
])
def test_a_contributor_who_is_not_the_photographer_refuses_the_record(contributors, why):
    record = _good()
    record["contributors"] = contributors
    assert na.refusal(record) == why and na.candidate(record) is None


@pytest.mark.parametrize("contributors", [
    None, [],
    [{"contributorType": "Photographer", "authorityType": "person", "heading": "Rowe, Abbie, 1905-1967"}],
    [{"contributorType": "Photographer", "authorityType": "organization",
      "heading": "Department of the Navy. (1798 - 09/18/1947)"}],
    [{"contributorType": "Photographer", "authorityType": "organization",
      "heading": "Department of the Interior. National Park Service. (03/02/1934 - )"}],
])
def test_a_photographer_or_nobody_named_does_not_refuse_it(contributors):
    record = _good()
    record["contributors"] = contributors
    assert na.refusal(record) == ""


def test_only_the_photographer_is_a_contributor_type_that_is_taken():
    assert na.CONTRIBUTOR_TYPES == {"Photographer"}


@pytest.mark.parametrize("series", [
    {"levelOfDescription": "series", "naId": 533461, "title": "Photographs of Military Activities"},   # not listed
    {"levelOfDescription": "series", "naId": 999999999, "title": "Photographs of Agency Activities"},  # unknown
    {"levelOfDescription": "series", "title": "Photographs of Events, Officials, Facilities, and Operations"},
    {"levelOfDescription": "series", "naId": "178931322x", "title": "Photographs"},
    {"levelOfDescription": "series", "naId": None, "title": "Photographs"},
    None,
])
def test_a_series_that_is_not_on_the_list_refuses_the_record_whatever_its_title(series):
    record = _good()
    record["ancestors"] = [a for a in record["ancestors"] if a["levelOfDescription"] != "series"]
    if series:
        record["ancestors"].append(series)
    assert na.refusal(record) == NO_SERIES and na.candidate(record) is None


def test_the_series_is_read_by_its_identifier_as_a_number_or_as_text():
    record = _good()
    for ancestor in record["ancestors"]:
        if ancestor["levelOfDescription"] == "series":
            ancestor["naId"] = str(ancestor["naId"])
    assert na.refusal(record) == "" and na.candidate(record)["worldwide_basis"]["series"] == "178931322"
    assert all(isinstance(naid, int) and label.strip() for naid, label in na.AGENCY_SERIES.items())


@pytest.mark.parametrize("title", [
    "American Unofficial Collection of World War I Photographs", "Unofficial photographs", "Henry Peabody Collection",
    "Images Collected by Brigadier General Adolphus W. Greely", "Berryman Political Cartoon Collection",
    "World War II Posters", "Original Artwork for World War II Posters", "British Photographs of World War I",
    "German Army photographs", "Japanese photographs of the attack", "World War II Foreign Posters",
    "Enemy Activities - Propaganda", "Captured film", "Seized records", "Committee Papers of the Committee on Printing",
    "National Child Labor Committee Photographs taken by Lewis Hine", "Donated materials", "Gift of the Smith family",
    "Scrapbooks, Logbooks, Photographs, and Correspondence", "Exhibits and Other Evidence", "The Dupont Company",
    "Farm Security Administration Photos from the Library of Congress", "Newspaper photographs", "Studio portraits",
])
def test_a_file_whose_title_names_another_origin_refuses_the_record(title):
    record = _good()
    record["ancestors"].append({"levelOfDescription": "fileUnit", "naId": 1, "title": title})
    assert na.refusal(record) == ORIGIN
    record = _good()   # and so does the series' own title, were it to change at the catalogue
    for ancestor in record["ancestors"]:
        if ancestor["levelOfDescription"] == "series":
            ancestor["title"] = title
    assert na.refusal(record) == ORIGIN


@pytest.mark.parametrize("title", [
    "Panel: We Were There When Nixon Met Elvis", "Foreign - Egypt", "France - Normandy Invasion Beachheads",
    "Firsthand History Exhibit at the National Archives Southeast Region Facility in Atlanta, GA",
    "[Assignment: 59-CF-DS-27632-06] American Foreign Service Association (AFSA) awards ceremony",
    "Pacific (WWII) - Saipan, Sansapor, Tarawa", "Project 18 - Operation Crossroads (Bikini) Detonation",
])
def test_a_file_title_of_the_agencys_own_work_does_not(title):
    record = _good()
    record["ancestors"].append({"levelOfDescription": "fileUnit", "naId": 1, "title": title})
    assert na.refusal(record) == ""


@pytest.mark.parametrize("stock", [
    ["Photomechanical Print"], ["Paper"], ["Artwork"], ["Cards"], ["Microfilm"], ["Paper", "Photographic Print"],
    ["Magnetic Disk", "Photomechanical Print"], [""], [None], [],
])
def test_a_poster_a_cartoon_or_an_artwork_is_not_a_photograph_whoever_made_it(stock):
    record = _good()
    record["physicalOccurrences"] = [{"mediaOccurrences": [{"specificMediaType": kind} for kind in stock]}]
    assert na.refusal(record) == DRAWN and na.candidate(record) is None
    record.pop("physicalOccurrences")   # a record that names no stock at all
    assert na.refusal(record) == DRAWN


@pytest.mark.parametrize("stock", [["Photographic Print"], ["Negative"], ["Slide"], ["Transparency"],
                                   ["Magnetic Disk", "Magnetic Disk: Hard Drive"], ["Magnetic Disk", "Negative"]])
def test_a_print_a_negative_a_slide_or_a_digital_photograph_is(stock):
    record = _good()
    record["physicalOccurrences"] = [{"mediaOccurrences": [{"specificMediaType": kind}]} for kind in stock]
    assert na.refusal(record) == ""


@pytest.mark.parametrize("title", [
    "AFIS BILLBOARD POSTERS. FOOD GUIDE PYRAMID", 'Artwork: "Don Gentile, Captain Courageous" Artist: George Guzzi',
    "A hand-sketched illustration by artist Dick Kramer", "FEMA Hazard Mitigation Grant Program pyramid flow chart",
    "Photograph of a Press Release", "Map of the landing beaches", "Cartoon of Uncle Sam", "Drawing of the monument",
    "Photograph of Sketches of the Washington Monument", "Painting of the surrender",
])
def test_a_title_that_calls_it_a_drawn_or_printed_work_refuses_it_whatever_its_stock(title):
    record = _good()
    record["title"] = title
    assert na.refusal(record) == DRAWN


def test_a_picture_dated_long_before_its_series_begins_is_a_copy_of_an_earlier_one():
    record = _good()
    series = next(a for a in record["ancestors"] if a["levelOfDescription"] == "series")
    assert series["inclusiveStartDate"]["year"] == 2006
    record["productionDates"] = [{"year": 2006 - na.OLDER_THAN_SERIES - 1}]
    assert na.refusal(record) == OLDER
    record["productionDates"] = [{"year": 2006 - na.OLDER_THAN_SERIES}]   # filed some years after it was taken
    assert na.refusal(record) == ""
    record["productionDates"] = [{"year": 2010}, {"year": 1906}]   # any of its dates
    assert na.refusal(record) == OLDER
    record.pop("productionDates")   # no date stated: its series decides
    assert na.refusal(record) == ""


# ------------------------------------------------------------------ what a candidate records
def test_a_candidate_records_its_page_identifier_creator_and_licence(catalogue):
    found = {c["naid"]: c for c in na.search("anything")}
    cand = found["210375401"]
    assert cand["source_url"] == "https://catalog.archives.gov/id/210375401"
    assert cand["title"].startswith("We Were There")
    assert cand["title"].endswith("(National Archives 210375401, Record Group 64)")
    assert cand["holder"] == "Record Group 64: Records of the National Archives and Records Administration"
    assert cand["download_url"] == ("https://catalog.archives.gov/medialz/stillpix/064-cfda/64-CFDA-20100106-01/"
                                    "64-CFDA-20100106-01-044.jpg")
    assert cand["artist"] == "U.S. National Archives"   # no photographer among its contributors: who holds it
    assert cand["license"] == "PD-USGov" and cand["provider"] == "nara" and cand["year"] == 2010
    assert cand["attribution_required"] is False
    basis = cand["worldwide_basis"]
    assert basis["kind"] == "us-federal-work" and basis["third_party"] is False
    assert basis["evidence"] == cand["source_url"] and basis["record_group"] == 64 and basis["checked_at"]
    assert basis["statement"] == "Unrestricted" and "17 U.S.C. 105" in basis["scope"]
    assert basis["series"] == 178931322 and na.AGENCY_SERIES[178931322] in basis["scope"]
    assert "record group whose use" not in basis["scope"]   # being in a record group is not the basis
    assert found["219777838"]["artist"] == "Dorothea Lange" and found["219777838"]["year"] == 1942
    assert found["517752"]["artist"] == "E. O. Beaman, James Fennemore, John K. Hillers"   # all the record names
    for naid in ("6438092", "176888700", "204827957"):   # nobody named: never the agency whose file it is in
        assert found[naid]["artist"] == "U.S. National Archives"
        assert found[naid]["title"].endswith(f"(National Archives {naid}, {found[naid]['holder'].partition(':')[0]})")


def test_the_credit_never_names_the_agency_a_picture_is_filed_under():
    """The review's finding: a cartoon was credited to "U.S. Senate. Office of Senate Curator", a studio's picture
    to "War Department". Whatever the rules take or refuse, creator() prints a named photographer or the Archives."""
    records = _records()
    for naid in ("6012266", "6010255", "533746", "155823097", "16577371", "44267235", "515356", "505633069"):
        assert na.creator(records[naid]) == "U.S. National Archives"
    assert na.creator(records["523378"]) == "Lewis Wickes Hine"   # the catalogue names him; the record is refused
    for record in records.values():
        for ancestor in record.get("ancestors") or []:
            for made_by in ancestor.get("creators") or []:
                assert na._heading(made_by) not in na.creator(record)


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
        assert footage.url_allowed(cand["download_url"], "nara")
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
    record["contributors"] = [
        {"contributorType": "Photographer", "authorityType": "person", "heading": "Hillers, John K., 1843-1925"},
        {"contributorType": "Photographer", "authorityType": "person",
         "heading": "Beaman, E. O. (Elias Olcott), 1837-1876"},
        {"contributorType": "Photographer", "authorityType": "person", "heading": "Hillers, John K., 1843-1925"}]
    assert na.creator(record) == "John K. Hillers, E. O. Beaman"
    record["contributors"] = []
    assert any(a.get("creators") for a in record["ancestors"])   # its series names the agency that kept it
    assert na.creator(record) == "U.S. National Archives"
    assert na.holder(record) == "Record Group 64: Records of the National Archives and Records Administration"
    record["ancestors"] = [{"levelOfDescription": "recordGroup", "recordGroupNumber": 1}]
    assert na.creator(record) == "U.S. National Archives" and na.holder(record) == "Record Group 1"
    record["ancestors"] = []
    assert na.holder(record) == ""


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
    monkeypatch.setattr(archives_hold, "HOLD_FILE", tmp_path / "hold.json")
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
    monkeypatch.setattr(archives_hold, "HOLD_FILE", hold)
    hold.write_text(json.dumps({"until": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()}), encoding="utf-8")
    net.replies = [_Reply(body=FIXTURE.read_bytes())]
    with pytest.raises(commons.RateLimited):
        na.search("Nixon Elvis")
    assert net.seen == []
    hold.write_text(json.dumps({"until": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()}), encoding="utf-8")
    assert len(na.search("Nixon Elvis")) == len(TAKEN) and len(net.seen) == 1   # a hold that has ended holds nothing
    for unreadable in ("{", "[]", '{"until": "soon"}', '{"until": "2026-12-29T10:00:00"}'):
        hold.write_text(unreadable, encoding="utf-8")
        assert len(na.search("Nixon Elvis")) == len(TAKEN)


def test_a_long_retry_after_is_kept_whole(net, tmp_path, monkeypatch):
    monkeypatch.setattr(archives_hold, "HOLD_FILE", tmp_path / "hold.json")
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
    with pytest.raises(ValueError):   # the source is off: the pool fetch names no provider, and nothing is asked
        commons.download_jpeg(url, tmp_path / "off.png", min_pixels=commons.MIN_PIXELS)
    assert net.seen == []
    monkeypatch.setattr(footage, "IMAGE_PROVIDERS", (*footage.IMAGE_PROVIDERS, "nara"))   # as when it is on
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
    assert footage.ALLOWED_HOSTS[na.PROVIDER] == {na.HOST}
    assert na.HOST in commons.STOP_AT_429 and not commons.is_wikimedia(na.HOST)


def test_a_picture_with_no_provider_is_not_fetched_from_the_archives_while_the_source_is_off(monkeypatch):
    """Review item 4: with the setting off (the default) the catalogue's host is not one a provider-less download
    (a Commons result, a credits.json entry) may come from; a picture recorded as "nara" is still checked there."""
    url = "https://catalog.archives.gov/medialz/stillpix/a.jpg"
    assert config.NATIONAL_ARCHIVES_ENABLED is False
    assert na.PROVIDER not in footage.IMAGE_PROVIDERS
    assert not footage.url_allowed(url, None) and footage.url_allowed(url, "nara")
    assert footage.url_allowed("https://upload.wikimedia.org/a.jpg", None)
    code = (ROOT / "src" / "footage.py").read_text(encoding="utf-8")
    assert '*(("nara",) if config.NATIONAL_ARCHIVES_ENABLED else ())' in code   # joins them only when it is on
    monkeypatch.setattr(footage, "IMAGE_PROVIDERS", (*footage.IMAGE_PROVIDERS, "nara"))
    assert footage.url_allowed(url, None)


def test_only_a_picture_that_names_the_subject_reaches_the_set(catalogue, monkeypatch):
    """As for The Met: the catalogue answers any record with a word of the search, so the keywords decide."""
    monkeypatch.setattr(ms, "SOURCES", {"nara": ms.national_archives_search})
    assert [c["naid"] for c in ms.search_all("dust storm", ["patterson field"])] == ["204827957"]
    assert ms.search_all("dust storm", ["hindenburg"]) == []
    found = ms.cached_search("dust storm", ["iceland"], limit=6)
    assert [c["naid"] for c in found] == ["204827957"] and len(catalogue) == 3
    assert [c["naid"] for c in ms.cached_search("dust storm", ["iceland"], limit=6)] == ["204827957"]
    assert len(catalogue) == 3   # the line search's answer is cached: no fourth request


def test_a_source_that_fails_is_not_asked_again_in_its_fetch(net, tmp_path, monkeypatch):
    monkeypatch.setattr(archives_hold, "HOLD_FILE", tmp_path / "hold.json")
    monkeypatch.setattr(ms, "SOURCES", {"nara": ms.national_archives_search})
    net.replies = [_Reply(status=429)]
    with ms.fetch_session("a topic") as session:
        assert ms.search_all("first search", ["nixon"]) == []
        assert ms.search_all("second search", ["nixon"]) == []
    assert len(net.seen) == 1 and session.failed == {"nara": "no answer"}
