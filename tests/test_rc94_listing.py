"""rc94: a waiting topic's pictures come from its own Commons categories by listing, which asks no search engine (on
25 December 2026 Commons' search was too busy for hours). The real fetch, filters and night over a stand-in network
with answers in the API's recorded shape."""
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from tests import test_rc92_busy as busy_tests, test_rc92_gate as gate_tests
from tests.test_rc92_busy import BUSY, Answer

from scripts import fetch_commons_images as fetch
from src import asset_pipeline as ap, commons, topic_intake as ti, topic_policy
from src.credits import load_credits
from src.db import PipelineDatabase, QueueEmpty

ROOT = Path(__file__).resolve().parents[1]
world = gate_tests.world   # its fixture: three queued topics on this test's own folders
busy_run = busy_tests.busy_run   # its fixture: a real run over fetches that meet a too busy search
TOPIC = {"id": "t", "title": "The Nemi Ships", "commons_categories": ["Nemi ships"]}
SPEC = {"queries": ["Nemi ships"], "keywords": ["nemi"], "exclude": ["replica"], "museums": False}


def _file(n, name="Nemi ship", licence="CC BY 4.0", width=3000, height=3000, artist=None, categories="Nemi ships"):
    def value(text):
        return {"value": text}
    return {"pageid": n, "ns": 6, "title": f"File:{name} {n}.jpg", "imageinfo": [{
        "url": f"https://upload.wikimedia.org/{n}.jpg", "width": width, "height": height, "size": 1000,
        "mime": "image/jpeg", "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{n}.jpg", "extmetadata": {
            "LicenseShortName": value(licence), "Artist": value(f"Author {n}" if artist is None else artist),
            "Categories": value(categories), "ImageDescription": value("A ship"),
            "LicenseUrl": value("https://creativecommons.org/licenses/by/4.0/")}}]}


@pytest.fixture
def net(monkeypatch, tmp_path):
    """Categories {name: files} and subcategories {name: {name: files count}}; every search is too busy."""
    state = SimpleNamespace(files={}, subs={}, asked=[], downloads=[], fails=None, tmp=tmp_path)

    def get(url, params=None, **k):
        params = dict(params or {})
        state.asked.append(params)
        if state.fails is not None:
            return state.fails
        if commons._searches(params):
            return Answer(BUSY)
        assert params["generator"] == "categorymembers" and params["maxlag"] == commons.MAXLAG
        name = params["gcmtitle"].removeprefix("Category:")
        if params["gcmtype"] == "subcat":
            return Answer({"query": {"pages": {str(i): {"title": f"Category:{sub}", "categoryinfo": {"files": n}}
                                               for i, (sub, n) in enumerate(state.subs.get(name, {}).items())}}})
        rows, at = state.files.get(name, []), int(params.get("gcmcontinue", 0))
        more = {"continue": {"gcmcontinue": str(at + 50), "continue": "gcmcontinue||"}} if len(rows) > at + 50 else {}
        return Answer({**more, "query": {"pages": {str(p["pageid"]): p for p in rows[at:at + 50]}}})

    def download(url, dest, **k):
        state.downloads.append(int(url.rsplit("/", 1)[1].split(".")[0]))
        dest.write_bytes(url.encode())
        return 3000, 3000
    monkeypatch.setattr(commons.requests, "get", get)
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    monkeypatch.setattr(commons, "_search_rests_until", {})
    monkeypatch.setattr(commons, "_held_until", {})
    from src import commons_pause
    state.elapsed = 0
    base = datetime.now(UTC)
    monkeypatch.setattr(commons_pause, "_now", lambda: base + timedelta(seconds=state.elapsed))
    monkeypatch.setattr(commons, "time", SimpleNamespace(sleep=lambda s: None, monotonic=lambda: state.elapsed))

    def later():
        state.elapsed += commons.search_rest_seconds() + 1
        assert commons.search_rest_seconds() == 0
    state.later = later
    monkeypatch.setattr(fetch, "download_jpeg", download)
    monkeypatch.setattr(fetch, "stored", lambda dest: dest)
    monkeypatch.setattr("src.photo_pool.signature", lambda path: {})
    monkeypatch.setattr("src.storyboard.generate_storyboard", lambda *a, **k: None)
    state.fetch = lambda target=9, topic=TOPIC, spec=SPEC: fetch.fetch_topic(topic, spec, target, tmp_path)
    state.credits = lambda: load_credits(tmp_path / "t")
    state.searches = lambda: [p for p in state.asked if commons._searches(p)]
    return state


# ------------------------------------------------------------------------------------------------ the fetch

def test_a_category_fills_the_set_and_the_search_is_never_asked(net, capsys):
    net.files["Nemi ships"] = [_file(n) for n in range(1, 21)]
    assert net.fetch() == 9
    assert len(net.asked) == 1 and len(net.downloads) == 9
    assert "Category listing for t: 20 candidates by 1 requests" in capsys.readouterr().out
    credits = net.credits()
    assert credits["reviewed"] is False                                    # the look at each picture is still to come
    assert ap.LISTED_AT not in credits and not credits.get(ti.SEARCH_COMPLETE)   # more may be had: no month's rest


def test_every_filter_holds_and_junk_is_never_downloaded(net):
    net.files["Nemi ships"] = [
        _file(1), _file(2, licence="CC BY-SA 4.0"), _file(3, licence="CC BY-NC 4.0"), _file(4, licence="CC BY-ND 4.0"),
        _file(5, width=640, height=480), _file(6, artist=""), _file(7, "Another lake"), _file(8, "Nemi ship replica"),
        _file(9, "Nemi museum logo"), _file(10, "Plan of the Nemi ship"), _file(11, "Nemi visitors selfie"),
        _file(12, categories="Floor plans of ships|Nemi ships"), _file(13, categories="Pages with maps|Nemi ships")]
    with pytest.raises(requests.RequestException):
        net.fetch()                                                        # short, and the search is too busy
    assert sorted(net.downloads) == [1, 13]


def test_a_short_set_of_portraits_reads_on_and_takes_no_further_portrait(net):
    """rc95: a person's portraits filled the set, 4 of them count, and nothing more was looked for."""
    seen = {"usable": True, "safe": True, "shows_topic": "yes", "portrait": True}
    old = [{**_file(n), "file": f"{n:02d}_commons.jpg", "license": "CC0", "vision_review": seen,
            "source_url": f"https://commons.wikimedia.org/wiki/File:{n}.jpg", "artist": "Ann"} for n in range(1, 10)]
    (net.tmp / "t").mkdir()
    for row in old:
        (net.tmp / "t" / row["file"]).write_bytes(row["file"].encode())
    (net.tmp / "t" / "credits.json").write_text(json.dumps({"reviewed": False, "images": old}), encoding="utf-8")
    net.files["Nemi ships"] = [_file(n) for n in range(1, 10)] + [
        _file(n, categories="Portraits of sailors|Nemi ships") for n in range(20, 26)] + [
        _file(n) for n in range(30, 40)]
    net.fetch()
    assert sorted(net.downloads) == [30, 31, 32, 33, 34] and len(net.credits()["images"]) == 14


def test_a_short_set_that_holds_forty_takes_no_more(net, capsys):
    seen = {"usable": True, "safe": True, "shows_topic": "partly"}
    (net.tmp / "t").mkdir()
    rows = [{**_file(n), "file": f"{n:02d}_commons.jpg", "license": "CC0", "vision_review": seen,
             "source_url": f"https://commons.wikimedia.org/wiki/File:{n}.jpg", "artist": "Ann"} for n in range(1, 41)]
    for row in rows:
        (net.tmp / "t" / row["file"]).write_bytes(row["file"].encode())
    (net.tmp / "t" / "credits.json").write_text(json.dumps({"reviewed": False, "images": rows}), encoding="utf-8")
    net.files["Nemi ships"] = [_file(n) for n in range(50, 70)]
    try:
        net.fetch()
    except requests.RequestException:
        pass   # the search is too busy, as in every test here
    assert net.downloads == [] and len(net.credits()["images"]) == 40
    assert "40 is the most" in capsys.readouterr().out


def test_a_surplus_picture_is_fetched_again_only_for_other_subjects(net):
    from src import main_subjects as ms
    now = {"of": ms._digest(TOPIC, ms._page(TOPIC)), "by": "model",
           "subjects": [{"name": "Nemi ships", "kind": "thing", "likeness": False}]}
    gone = [{"title": f"File:Nemi ship {n}.jpg", "file": f"{n:02d}_commons.jpg", "surplus": True,
             "vision_review": {"shows_topic": "partly", "about": mark}}
            for n, mark in ((1, "others"), (2, ms.about(now)))]
    (net.tmp / "t").mkdir()
    (net.tmp / "t" / "credits.json").write_text(json.dumps(
        {"reviewed": False, "images": [], "rejected_by_review": gone, ms.KEY: now}), encoding="utf-8")
    net.files["Nemi ships"] = [_file(1), _file(2), _file(3)]
    with pytest.raises(requests.RequestException):
        net.fetch()
    assert sorted(net.downloads) == [1, 3]


def test_a_word_the_topic_names_is_no_junk():
    old_map = {"title": "File:Map of California as an island.jpg", "categories": ["Maps of California"]}
    assert commons.listing_junk(old_map, "The Great Pyramid")
    assert not commons.listing_junk(old_map, "Island of California | old map California island")


def test_too_few_goes_on_to_the_subcategories_and_then_to_the_search(net):
    net.files = {"Nemi ships": [_file(1)], "Nemi ship finds": [_file(2)], "Hull of the Nemi ships": [_file(3)]}
    net.subs["Nemi ships"] = {"Hull of the Nemi ships": 1, "Nemi ship finds": 5, "Plans of the Nemi ships": 9,
                              "Empty Nemi": 0}
    with pytest.raises(requests.RequestException, match="too busy"):
        net.fetch()
    listed = [p["gcmtitle"][9:] for p in net.asked if p.get("generator") == "categorymembers"]
    assert listed == ["Nemi ships", "Nemi ships", "Nemi ship finds", "Hull of the Nemi ships"]
    assert net.searches()
    credits = net.credits()
    assert len(credits["images"]) == 3 and credits[ap.LISTED_AT] and not credits.get(ti.SEARCH_COMPLETE)


def test_a_topic_whose_item_names_no_category_does_not_keep_the_nights_first_place(net):
    with pytest.raises(requests.RequestException):
        net.fetch(topic={"id": "t", "title": "The Nemi Ships"})
    assert net.credits()[ap.LISTED_AT]


def test_a_topics_requests_are_bounded(net):
    topic = {**TOPIC, "commons_categories": ["Nemi ships", "Lake Nemi"]}
    names = [f"Nemi {i}" for i in range(40)]
    net.subs = {name: dict.fromkeys(names, 900) for name in topic["commons_categories"]}
    net.files = {name: [_file(1000 * k + n, licence="CC BY-SA 4.0") for n in range(900)]
                 for k, name in enumerate([*topic["commons_categories"], *names])}
    commons.rest_search(600)
    with pytest.raises(requests.RequestException):
        net.fetch(topic=topic)
    assert not net.asked
    net.later()
    with pytest.raises(requests.RequestException):
        net.fetch(topic=topic)
    listed = [p for p in net.asked if not commons._searches(p)]
    assert len(listed) == commons.LIST_REQUESTS and not net.downloads


def test_an_answer_continued_with_more_about_the_same_files_is_merged(monkeypatch):
    answers = [Answer({"continue": {"clcontinue": "1|x"}, "query": {"pages": {"1": {
                   "title": "File:A.jpg", "categories": [{"title": "Category:Quality images"}]}}}}),
               Answer({"query": {"pages": {"1": {"title": "File:A.jpg", "imageinfo": [{"width": 5}],
                                                 "categories": [{"title": "Category:Valued images"}]}}}})]
    monkeypatch.setattr(commons, "_get", lambda *a, **k: answers.pop(0))
    *_, ([page], more) = commons.category_files("A")
    assert not more
    assert len(page["categories"]) == 2 and page["imageinfo"] and commons.grade(page) == 2


def test_an_error_is_never_an_empty_category_and_a_429_stops_everything(net):
    net.fails = Answer({"error": {"code": "internal_api_error"}})
    # This fixture fails every request, including the ordinary fallback search.
    # Neither the listing nor the fallback is evidence that the topic has no pictures.
    with pytest.raises(requests.RequestException, match="complete picture search"):
        net.fetch()
    assert ap.LISTED_AT not in net.credits() and not net.credits().get(ti.SEARCH_COMPLETE) and net.searches()
    net.fails = Answer({})
    net.fails.status_code, net.fails.headers = 429, {"Retry-After": "900"}
    net.asked.clear()
    with pytest.raises(commons.RateLimited):
        net.fetch()
    assert len(net.asked) == 1 and commons.wikimedia_held()


def test_a_full_category_gives_different_series_and_authors_first():
    rows = [{"title": f"File:Hull {n}.jpg", "artist": "Ann"} for n in range(4)] + [
        {"title": "File:Anchor.jpg", "artist": "Ann"}, {"title": "File:Lake.jpg", "artist": "Ben"}]
    assert [r["title"][5:-4] for r in commons.varied(rows)] == [
        "Hull 0", "Lake", "Hull 1", "Hull 2", "Anchor", "Hull 3"]


def _listed_once(net, **k):
    net.later()  # each attempt is a later pass, outside any preceding server hold
    with pytest.raises(requests.RequestException):
        net.fetch(**k)
    return ap.LISTED_AT in net.credits()


def test_only_a_listing_that_ran_to_its_end_is_marked(net, monkeypatch):
    """A partial listing never suppresses the next eligible pass."""
    from src import photo_queries
    net.files["Nemi ships"] = [_file(n) for n in range(1, 4)]
    download = fetch.download_jpeg

    def fails(error):
        def get(*a, **k):
            raise error
        monkeypatch.setattr(fetch, "download_jpeg", get)
    fails(requests.ConnectTimeout("no answer"))
    assert not _listed_once(net)
    fails(commons.RateLimited("429"))
    assert not _listed_once(net)
    monkeypatch.setattr(fetch, "download_jpeg", download)
    net.later()
    with pytest.raises(requests.RequestException):
        fetch.fetch_topic(TOPIC, SPEC, 9, net.tmp, max_downloads=2)                     # the documentary's cap
    assert ap.LISTED_AT not in net.credits()
    shots = [{"query": f"Nemi {kind} {n}", "shot_type": kind} for kind in sorted(photo_queries.SHOT_TYPES)
             for n in "ab"]
    monkeypatch.setattr(photo_queries, "entity_anchor", lambda spec: {})                # Wikidata did not answer
    assert not _listed_once(net, spec={**SPEC, "qid": "Q1", "shot_queries": shots})
    assert _listed_once(net)                                                            # read whole, and short


def test_what_it_did_not_get_to_is_read_on_in_the_same_fetch(net):
    net.files["Nemi ships"] = [_file(n, "Nemi hull", artist="Ann") for n in range(1, 201)] + [
        _file(n) for n in range(201, 221)]                                              # the fifth request finds them
    net.fetch()
    assert len(net.credits()["images"]) == 9 and len([p for p in net.asked if p["gcmtype"] == "file"]) == 5


def test_a_fetch_whose_requests_ran_out_is_not_marked_while_it_still_adds(net):
    net.files["Nemi ships"] = [_file(n, "Nemi hull", artist="Ann") for n in range(1, 900)]
    assert not _listed_once(net) and net.credits()["images"]
    for _ in range(3):  # nothing more to add: marked
        marked = _listed_once(net)
    assert marked


def test_one_failed_listing_costs_only_its_own_category(net, monkeypatch, capsys):
    net.files = {"Nemi ships": [_file(1)], "Hull of the Nemi ships": [_file(2)]}
    listed = commons._listed

    def one_fails(category, kind, **k):
        if category == "Lake Nemi" or kind == "subcat":
            raise requests.ReadTimeout("no answer")
        return listed(category, kind, **k)
    monkeypatch.setattr(commons, "_listed", one_fails)
    names = ["Lake Nemi", "Nemi ships", "Hull of the Nemi ships"]
    assert not _listed_once(net, topic={**TOPIC, "commons_categories": names})
    assert len(net.credits()["images"]) == 2 and net.searches()                         # and the search follows


def test_maxlag_stops_the_listing_and_the_search(net):
    net.fails = Answer({"error": {"code": "maxlag", "lag": 9}})
    net.fails.headers = {**Answer.headers, "Retry-After": "999"}
    with pytest.raises(commons.ServerLag):
        net.fetch()
    assert len(net.asked) == 1


@pytest.mark.parametrize("ships, context", [(30, 0), (6, 2), (0, 2)])
def test_a_context_category_only_adds_what_is_missing_and_at_most_a_quarter(net, ships, context):
    net.files = {"Nemi ships": [_file(n) for n in range(1, ships + 1)],
                 "Nemi museum": [_file(n, "Nemi museum", categories="Nemi museum") for n in range(100, 130)]}
    for _ in range(2):                                                                  # the second pass adds no more
        commons._search_rests_until.clear()
        try:
            net.fetch(topic={**TOPIC, "commons_categories": ["Nemi ships", "Nemi museum"]})
        except requests.RequestException:
            pass
    assert sum("museum" in row["title"] for row in net.credits()["images"]) == context


@pytest.mark.parametrize("series, most", [({"artist": "Ann"}, 7), ({"name": "Nemi ship interior"}, 10)])
def test_a_full_quota_is_seen_before_the_download(net, series, most):
    """The delta review: 899 free files of one uploader were 550 downloads for 7 pictures."""
    net.files["Nemi ships"] = [_file(n, **series) for n in range(1, 900)]
    with pytest.raises(requests.RequestException):
        net.fetch(20)
    assert len(net.credits()["images"]) == len(net.downloads) == most


def test_no_fetch_downloads_without_end(net, monkeypatch, capsys):
    net.files["Nemi ships"] = [_file(n) for n in range(1, 900)]
    taken = []

    def unreadable(url, dest, **k):
        taken.append(url)
        raise ValueError("not an image")
    monkeypatch.setattr(fetch, "download_jpeg", unreadable)
    assert not _listed_once(net) and len(taken) == fetch.MOST_DOWNLOADS
    commons._search_rests_until.clear()
    taken.clear()
    monkeypatch.setattr(fetch.shutil, "disk_usage", lambda path: SimpleNamespace(free=4.9 * 1024 ** 3))
    assert not _listed_once(net) and taken == []


def test_two_requests_are_kept_for_the_context_category(net):
    net.files = {"Nemi ships": [_file(n, licence="CC BY-SA 4.0") for n in range(1, 900)],
                 "Nemi museum": [_file(n, "Nemi museum") for n in range(1000, 1003)]}
    with pytest.raises(requests.RequestException):
        net.fetch(topic={**TOPIC, "commons_categories": ["Nemi ships", "Nemi museum"]})
    assert len(net.credits()["images"]) == 2                                            # a quarter of nine


def test_papers_are_no_junk_for_a_topic_about_one():
    paper = {"title": "File:X.jpg", "categories": ["Documents of the American Revolution"]}
    old_map = {"title": "File:Map of the colonies.jpg", "categories": []}
    for cand in (paper, old_map):
        assert commons.listing_junk(cand, "The Great Pyramid")
        assert not commons.listing_junk(cand, "Declaration of Independence")
    assert not commons.listing_junk(old_map, "The Lost Colony", "A patch on an old map hides a fort.")   # its facts
    assert commons.listing_junk({"title": "File:Declaration logo.jpg"}, "Declaration of Independence")


# ------------------------------------------------------------------------------------------------ the night and the run

def _night(world, monkeypatch, found=0):
    """The real _fetch over a stand-in script; topics t0 and t2 have a category, t1 has none."""
    commands = []
    monkeypatch.setattr(ap, "_fetch", world.fetch)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {f"t{i}": SPEC for i in range(3)})
    monkeypatch.setattr("src.image_review.review_pool", lambda *a, **k: {"status": "ok", "kept": 0})

    def script(cmd, **k):
        commands.append(cmd)
        tid = cmd[cmd.index("--topic-id") + 1]
        gate_tests._edit(world, tid, images=[], **{ap.LISTED_AT: datetime.now(UTC).isoformat()})
        return SimpleNamespace(returncode=ap.FETCH_SHORT_EXIT, stderr="", stdout=f"{commons.SEARCH_RESTS_LINE}500\n")
    monkeypatch.setattr(ap.subprocess, "run", script)
    topics = [{"id": f"t{i}", "title": f"T{i}", "priority": 0, "commons_categories": names}
              for i, names in enumerate((["A"], [], ["B"]))]
    return topics, commands


def test_the_night_resumes_with_the_first_category_only_after_the_pause(world, monkeypatch):
    topics, commands = _night(world, monkeypatch)
    monkeypatch.setattr(ap, "_search_rests_until", datetime.now(UTC) + timedelta(seconds=590))
    assert ti.look_for_pictures(topics) == [] and not commands
    assert not ap.listing_due(topics[0], {})
    monkeypatch.setattr(ap, "_search_rests_until", datetime.now(UTC) - timedelta(seconds=1))
    assert ti.look_for_pictures(topics) == ["t0"]  # its refusal also stops the remaining topics
    assert len(commands) == 1 and "--search-rests" not in commands[0]
    assert ti.look_for_pictures(topics) == []
    credits = load_credits(world.assets / "t0")
    monkeypatch.setattr(ap, "_search_rests_until", None)
    assert not ap.listing_due(topics[0], credits)
    assert ap.listing_due(topics[0], credits, datetime.now(UTC) + timedelta(days=ap.LIST_AGAIN_DAYS))


def test_a_429_still_stops_the_whole_night(world, monkeypatch):
    topics, commands = _night(world, monkeypatch)
    monkeypatch.setattr(ap, "_search_rests_until", datetime.now(UTC) + timedelta(seconds=590))
    monkeypatch.setattr(ap, "_held_until", datetime.now(UTC) + timedelta(seconds=590))
    assert ti.look_for_pictures(topics) == [] and commands == []


def test_the_script_told_that_the_search_rests_sends_no_listing_or_download(net, monkeypatch, capsys):
    net.files["Nemi ships"] = [_file(n) for n in range(1, 4)]
    monkeypatch.setattr(ap, "register_holds", lambda: None)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {"t": SPEC})
    monkeypatch.setattr(fetch, "PipelineDatabase", lambda: SimpleNamespace(get_topic_by_id=lambda tid: TOPIC))
    monkeypatch.setattr(sys, "argv", ["fetch", "--topic-id", "t", "--out-dir", str(net.tmp), "--search-rests", "300"])
    assert fetch.main() == ap.FETCH_SHORT_EXIT
    assert not net.asked and not net.downloads and not net.credits().get("images")
    assert commons.SEARCH_RESTS_LINE in capsys.readouterr().out


def test_the_nights_order_is_by_chance_of_success(world):
    topics = [{"id": tid, "title": tid, "priority": priority, **fields} for tid, priority, fields in (
        ("emptied", 0, {"free_photos": 40}), ("none", 0, {"free_photos": 0}), ("unmeasured", 0, {}),
        ("sensitive", 0, {"free_photos": 44, "sensitivity": ["Human remains"]}), ("many", 0, {"free_photos": 30}),
        ("few", 0, {"free_photos": 10}), ("bumped", 2, {}))]
    gate_tests._edit(world, "emptied", images=[{"file": "1.jpg", "license": "CC BY-SA 4.0"}])
    (world.assets / "emptied" / "1.jpg").write_bytes(b"x")
    assert [t["id"] for t in ti.due_for_search(topics)] == [
        "bumped", "many", "few", "unmeasured", "none", "sensitive", "emptied"]


def test_a_listing_that_always_fails_gives_way_to_the_others(world, monkeypatch):
    topics, _ = _night(world, monkeypatch)
    monkeypatch.setattr(ap.subprocess, "run", lambda cmd, **k: SimpleNamespace(
        returncode=ap.FETCH_SHORT_EXIT, stderr="", stdout=f"{commons.SEARCH_RESTS_LINE}500\n"))
    assert ti.look_for_pictures(topics[:1]) == ["t0"]
    credits = load_credits(world.assets / "t0")
    assert "pool_fetched_at" not in credits and ap.LISTED_AT not in credits
    assert [t["id"] for t in ti.due_for_search(topics)] == ["t1", "t2", "t0"]


def test_a_read_out_listing_goes_after_one_never_tried(world):
    gate_tests._edit(world, "t0", images=[], **{ap.LISTED_AT: datetime.now(UTC).isoformat()})
    topics = [{"id": tid, "title": tid, "priority": 0} for tid in ("t0", "t1")]
    assert [t["id"] for t in ti.due_for_search(topics)] == ["t1", "t0"]


def test_an_incomplete_listing_that_adds_photos_continues_only_after_the_pause(world, monkeypatch):
    topics, commands = _night(world, monkeypatch)

    def script(cmd, **k):
        commands.append(cmd)
        rows = [{"file": f"{n}.jpg", "license": "CC0"} for n in range(len(commands) if len(commands) < 3 else 2)]
        gate_tests._edit(world, "t0", images=rows)
        for row in rows:
            (world.assets / "t0" / row["file"]).write_bytes(b"x")
        return SimpleNamespace(returncode=ap.FETCH_SHORT_EXIT, stderr="", stdout=f"{commons.SEARCH_RESTS_LINE}500\n")
    monkeypatch.setattr(ap.subprocess, "run", script)
    ap.ensure_pool(topics[0], world.assets, refresh=True)
    assert len(commands) == 1
    ap.ensure_pool(topics[0], world.assets, refresh=True)
    assert len(commands) == 1
    for count in (2, 3):
        monkeypatch.setattr(ap, "_search_rests_until", None)
        ap.ensure_pool(topics[0], world.assets, refresh=True)
        assert len(commands) == count
    assert all("--search-rests" not in cmd for cmd in commands)


def test_a_new_subject_page_is_listed_at_once(world):
    gate_tests._edit(world, "t0", images=[], **{ap.LISTED_AT: datetime.now(UTC).isoformat()})
    ti.release_hold("t0", world.assets)
    assert ap.LISTED_AT not in load_credits(world.assets / "t0")


def test_a_run_that_chooses_lists_for_fifteen_minutes_in_all(world, monkeypatch):
    topics, commands = _night(world, monkeypatch)
    topics = [{"id": f"t{i}", "title": "x", "priority": 0, "commons_categories": ["A"]} for i in range(48)]
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {t["id"]: SPEC for t in topics})
    clock, script, limits = {"passed": timedelta(0)}, ap.subprocess.run, []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + clock["passed"]
    monkeypatch.setattr(ap, "datetime", Clock)
    monkeypatch.setattr(ap, "_search_rests_until", None)

    def slow(cmd, timeout, **k):
        limits.append(timeout)
        clock["passed"] += timedelta(seconds=min(timeout, 240))
        answer = script(cmd)
        answer.stdout = ""
        return answer
    monkeypatch.setattr(ap.subprocess, "run", slow)
    with ap.choosing():
        for topic in topics:
            if not ap.listing_due(topic, {}):
                break
            assert world.fetch(topic["id"], world.assets, listing=True)
    assert len(commands) == 4 and limits[-1] <= 180 and clock["passed"] <= ap.LISTING_LIMIT
    assert ap.listing_due(topics[40], {})                                               # the night has no such end


def test_no_listing_begins_in_the_last_two_minutes(world, monkeypatch):
    topics, _ = _night(world, monkeypatch)
    for seconds, due in ((30, True), (-1, False)):
        token = ap._choosing.set(datetime.now(UTC) + ap.LISTING_LEAST + timedelta(seconds=seconds))
        try:
            assert ap.listing_due(topics[0], {}) is due
        finally:
            ap._choosing.reset(token)


def test_a_listing_cut_by_the_clock_is_no_empty_search(world, monkeypatch):
    def slow(cmd, timeout, **k):
        raise ap.subprocess.TimeoutExpired(cmd, timeout)
    monkeypatch.setattr(ap.subprocess, "run", slow)
    assert world.fetch("t0", world.assets) and not ap.search_interrupted()              # a whole search: as before
    monkeypatch.setattr(ap, "_search_rests_until", datetime.now(UTC) + timedelta(seconds=590))
    assert not world.fetch("t0", world.assets, listing=True)
    monkeypatch.setattr(ap, "_search_rests_until", None)
    assert world.fetch("t0", world.assets, listing=True) and ap.search_interrupted()


def test_the_wait_for_the_search_counts_from_the_start_of_the_first_choice(busy_run, monkeypatch):
    coordinator, made, asked, clock = busy_run(99)
    script = ap.subprocess.run

    def slow(cmd, **k):
        clock["passed"] += timedelta(minutes=30)
        return script(cmd, **k)
    monkeypatch.setattr(ap.subprocess, "run", slow)
    with pytest.raises(QueueEmpty):
        coordinator.run_cycle(None, dry_run=True)
    assert len(asked) == 1 and clock["passed"] == timedelta(minutes=30)                 # 30 and 10 are past the 35


# ------------------------------------------------------------------------------------------------ the bank

def test_a_hosts_own_topic_gets_its_category_at_the_next_start(tmp_path, monkeypatch):
    from src import host_state
    bank, own = tmp_path / "topic_bank.json", tmp_path / "own.json"
    host = {"id": "h", "title": "The Nemi Ships", "hook": "Why?", "sensitivity": ["Mine"], "region_group": "Europe"}
    own.write_text(json.dumps({"topics": [host]}), encoding="utf-8")
    monkeypatch.setattr(host_state, "host_copy", lambda path: own if Path(path) == bank else Path(path))
    by = {"region_group": "Asia", "sensitivity": [], "why": "x"}

    def start(entry):
        shipped = {"total": 0, "topics": [], "assessments": {"topics": {"h": entry}}}
        bank.write_text(json.dumps(shipped), encoding="utf-8")
        return PipelineDatabase(tmp_path / "t.db", bank)
    start(by).bump_topic("h")
    before = start(by).get_topic_by_id("h")
    after = start({**by, "commons_categories": ["Nemi ships"], "free_photos": 10}).get_topic_by_id("h")
    assert {k: v for k, v in after.items() if before.get(k) != v} == {"commons_categories": ["Nemi ships"],
                                                                      "free_photos": 10}


def test_a_hosts_own_category_stands_against_the_releases():
    from src.topic_store import _assessed
    topic = {"id": "h", "commons_categories": ["Mine"], "free_photos": 3}
    by = {"region_group": "Asia", "sensitivity": [], "commons_categories": ["Theirs"], "free_photos": 10}
    assert _assessed(topic, by)["commons_categories"] == ["Mine"] and _assessed(topic, by)["free_photos"] == 3


def test_the_banks_categories_are_well_formed():
    bank = json.loads((ROOT / "data/topics/topic_bank.json").read_text(encoding="utf-8"))
    assert topic_policy.lint_bank(bank) == []
    assert sum("commons_categories" in a for a in bank["assessments"]["topics"].values()) == 5
    assert all(topic_policy.picture_problems(bad) for bad in (
        {"commons_categories": ["Category:X"]}, {"commons_categories": "X"}, {"free_photos": "9"}))
