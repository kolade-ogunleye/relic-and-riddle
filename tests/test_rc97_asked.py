"""rc97: a set shows what its topic asks to see. "Why does the Monument change colour?" got 20 files of it, none with
the change (production, 2026-12-26). The real fetch over a stand-in network, whose
answers have the API's shape (made here, not recorded). No model, no network."""
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import requests
from tests import test_rc94_listing as listing_tests
from tests.test_rc92_busy import Answer
from tests.test_rc94_listing import _file

from src import asked_pictures, commons
from src.asked_pictures import Asked
from src.credits import load_credits

ROOT = Path(__file__).resolve().parents[1]
net = listing_tests.net   # its fixture
TOWER = {"id": "t", "title": "The Nemi Tower: The Two Tones", "hook": "Why does the Nemi Tower change colour?",
         "key_facts": ["Work began again with marble from other quarries."], "commons_categories": ["Nemi Tower"]}
SPEC = {"queries": ["Nemi Tower"], "keywords": ["nemi"], "exclude": ["replica"], "museums": False}


@pytest.fixture
def shop(net, monkeypatch):
    """`net`, whose Commons also answers for names alone and for named files."""
    listing = commons.requests.get

    def get(url, params=None, **k):
        params = dict(params or {})
        if net.fails is None and params.get("list") == "categorymembers":
            net.asked.append(params)
            name = params["cmtitle"].removeprefix("Category:")
            return Answer({"query": {"categorymembers": [
                *({"title": f"Category:{sub}", "type": "subcat"} for sub in net.subs.get(name, {})),
                *({"title": page["title"], "type": "file"} for page in net.files.get(name, [])[:params["cmlimit"]])]}})
        if net.fails is None and "titles" in params:
            net.asked.append(params)
            titles = params["titles"].split("|")
            assert len(titles) <= 50
            return Answer({"query": {"pages": {str(page["pageid"]): page for pages in net.files.values()
                                               for page in pages if page["title"] in titles}}})
        return listing(url, params, **k)
    monkeypatch.setattr(commons.requests, "get", get)
    net.kept = lambda: [im["title"] for im in net.credits()["images"]]
    return net


def test_what_shipped_topics_ask_to_see():
    bank = {t["id"]: t for t in json.loads((ROOT / "data/topics/topic_bank.json").read_text("utf-8"))["topics"]}
    specs = json.loads((ROOT / "data/topics/image_queries.json").read_text("utf-8"))
    asks = {tid: Asked(bank[tid], specs[tid]) for tid in (
        "washington_monument_two_tone", "terracotta_army_bright_weapons", "nefertiti_unfinished_eye",
        "liberty_bell_crack", "abu_simbel_sun", "forbidden_city_ice_road", "t_rex_tiny_arms", "el_castillo_water",
        "machu_picchu_purpose")}
    assert [sorted(a.things) for a in asks.values()] == [
        ["colour"], ["weapon"], ["eye"], ["crack"], ["sunlight"], ["ice", "road", "stone"], ["arm"], ["water"], []]
    assert asks["washington_monument_two_tone"].record([])[asked_pictures.NOTE] == "no picture shows the two tones yet"
    assert asks["machu_picchu_purpose"].record([]) == {}


@pytest.mark.parametrize("text, says", [
    ("Color change of the tower", True), ("Discolouration at 150 feet", True), ("Two tones", True),
    ("A color photograph of the tower", False), ("1 photograph : digital, TIFF file, color", False),
    ("The tower in winter", False), ("Colorado", False)])
def test_a_colour_photograph_shows_no_colour_change(text, says):
    assert Asked(TOWER).named(text) is says


def test_the_pictures_a_question_needs_are_taken_first(shop):
    """The change of colour is said in three names behind 300 others, and by a subcategory."""
    shop.files = {"Nemi Tower": [_file(n, "Nemi tower") for n in range(1, 301)]
                  + [_file(n, "Nemi tower colour change") for n in range(301, 304)],
                  "Colors of the Nemi Tower": [_file(n, "Marble bands") for n in range(401, 405)]}
    shop.subs["Nemi Tower"] = {"Colors of the Nemi Tower": 4, "Events at the Nemi Tower": 90}
    assert shop.fetch(20, TOWER, SPEC) == 20
    asked = Asked(TOWER)
    shown = [im for im in shop.credits()["images"] if asked.told(im)]
    assert len(shown) == 7 and len(shop.asked) == 3                 # the names, the subcategory, one batch of fifty
    assert {im["listed_in"] for im in shown if im["title"].startswith("File:Marble")} == {"Colors of the Nemi Tower"}


def test_every_filter_holds_for_them_too(shop):
    shop.files["Nemi Tower"] = [
        _file(1, "Nemi tower colour"), _file(2, "Nemi tower colour", licence="CC BY-SA 4.0"),
        _file(3, "Nemi tower colour", width=640, height=480), _file(4, "Nemi tower colour replica"),
        _file(5, "Nemi tower colour plan"), _file(6, "Nemi tower colour", artist="")]
    with pytest.raises(requests.RequestException):
        shop.fetch(20, TOWER, SPEC)
    assert shop.downloads == [1]


def test_text_pages_and_far_views_go_last(shop):
    shop.files["Nemi Tower"] = [
        _file(1, "Nemi tower page 12"), _file(2, "Nemi tower skyline"), *(_file(n, "Nemi tower") for n in range(3, 12))]
    shop.fetch(9, {**TOWER, "title": "The Nemi Tower", "hook": "Who built it?"}, SPEC)
    assert sorted(shop.downloads) == list(range(3, 12))
    assert not asked_pictures.poor({"title": "File:Letter, page 2.jpg"}, "The Lost Letters")
    assert asked_pictures.poor({"title": "File:Letter, page 2.jpg"}, "The Tower")


def test_a_topic_that_asks_to_see_nothing_in_particular_is_fetched_as_before(shop):
    shop.files["Nemi Tower"] = [_file(n, "Nemi tower") for n in range(1, 50)]
    shop.fetch(20, {**TOWER, "title": "The Nemi Tower", "hook": "Who built it?"}, SPEC)
    assert len(shop.asked) == 1 and shop.asked[0]["generator"] == "categorymembers"


def test_requests_stay_within_a_topics_share_and_a_429_ends_them(answering):
    shop = answering
    subs = {f"Color of Nemi {n}": 900 for n in range(20)}
    shop.subs = {"Nemi Tower": subs}
    shop.files = {name: [_file(1000 * k + n, "Nemi tower", licence="CC BY-SA 4.0") for n in range(900)]
                  for k, name in enumerate(["Nemi Tower", *subs])}
    commons.rest_search(600)
    with pytest.raises(requests.RequestException):
        shop.fetch(20, TOWER, SPEC)
    assert not shop.asked
    shop.later()
    assert shop.fetch(20, TOWER, SPEC) == 0
    assert len([p for p in shop.asked if not commons._searches(p)]) == commons.LIST_REQUESTS
    assert not shop.downloads
    shop.asked.clear()
    shop.later()
    shop.fails = Answer({})
    shop.fails.status_code, shop.fails.headers = 429, {"Retry-After": "900"}
    with pytest.raises(commons.RateLimited):
        shop.fetch(20, TOWER, SPEC)
    assert len(shop.asked) == 1


def test_a_set_held_for_it_takes_it_although_its_places_are_full(answering, monkeypatch):
    shop = answering
    shop.files["Nemi Tower"] = [_file(n, "Nemi tower") for n in range(1, 60)]
    shop.fetch(20, TOWER, SPEC)
    before = shop.kept()
    folder = shop.tmp / "t"
    record = load_credits(folder)
    for row in record["images"]:
        row["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True, "shows_asked": False}
    shop.files["Nemi Tower"] += [_file(n, "Nemi tower colour") for n in range(60, 63)]
    from src.credits import save_credits
    save_credits(folder, {**record, "reviewed": True})
    shop.fetch(20, TOWER, SPEC)
    assert shop.kept() == before                                    # full and approved: as before
    save_credits(folder, {**record, asked_pictures.NOTE: "no picture shows the two tones yet",
                          asked_pictures.SINCE: datetime.now(UTC).isoformat()})
    shop.asked.clear()
    shop.fetch(20, TOWER, SPEC)
    assert len(shop.kept()) == 27 and set(before) < set(shop.kept())
    assert sum("colour" in title for title in shop.kept()) == 3     # and four more photographs that may show it


# ------------------------------------------------------------------------------------------------ what can go wrong
BOTH = {**TOWER, "commons_categories": ["Nemi Tower", "Colors of the Nemi Tower"]}


def test_a_category_that_names_it_and_is_read_whole_is_not_read_again(answering):
    """A completed search with no results still lets the remaining categories answer."""
    shop = answering
    shop.files = {"Nemi Tower": [_file(n, "Nemi tower") for n in range(1, 8)],
                  "Colors of the Nemi Tower": [_file(n, "Bands") for n in range(50, 53)]}
    assert shop.fetch(20, BOTH, SPEC) == 10
    assert len(shop.kept()) == 10


def test_a_category_that_names_it_and_does_not_answer_costs_only_itself(answering, monkeypatch):
    shop = answering
    shop.files["Nemi Tower"] = [_file(n, "Nemi tower") for n in range(1, 50)]
    listed = commons._listed

    def fails(category, kind, **k):
        if category.startswith("Colors"):
            raise requests.ReadTimeout("no answer")
        return listed(category, kind, **k)
    monkeypatch.setattr(commons, "_listed", fails)
    assert shop.fetch(20, BOTH, SPEC) == 20


def test_any_fault_of_this_step_leaves_the_old_way(shop, monkeypatch, capsys):
    shop.files["Nemi Tower"] = [_file(n, "Nemi tower") for n in range(1, 50)]

    def broken(name):
        raise KeyError("a bug")
    monkeypatch.setattr(commons, "category_names", broken)
    assert shop.fetch(20, TOWER, SPEC) == 20
    assert "was not looked for: KeyError" in capsys.readouterr().out


def test_no_shipped_topic_ends_its_fetch(shop, monkeypatch):
    monkeypatch.setattr("src.photo_queries.entity_anchor", lambda spec: {})
    bank = json.loads((ROOT / "data/topics/topic_bank.json").read_text("utf-8"))["topics"]
    specs = json.loads((ROOT / "data/topics/image_queries.json").read_text("utf-8"))
    tried = 0
    for topic in bank:
        spec = specs.get(topic["id"]) or {}
        if not spec.get("commons_categories") or not Asked(topic, spec):
            continue
        tried += 1
        shop.files = {name: [_file(1000 * k + n, spec["keywords"][0]) for n in range(1, 5)]
                      for k, name in enumerate(spec["commons_categories"])}
        shop.later()
        with pytest.raises(requests.RequestException):
            shop.fetch(20, {**topic, "id": f"t{tried}"}, {**spec, "museums": False})
    assert tried > 15


def test_a_request_for_named_files_fits_an_address(monkeypatch):
    asked = []
    monkeypatch.setattr(commons, "_get", lambda url, params=None, **k: asked.append(params) or Answer({"query": {}}))
    commons.described([f"File:{'兵马俑' * 12} {n}.jpg" for n in range(50)])
    commons.described([f"File:Tower {n}.jpg" for n in range(50)])
    long, short = (len(params["titles"].split("|")) for params in asked)
    assert 10 < long < 20 and short == 50
    assert len(requests.Request("GET", commons.API, params=asked[0]).prepare().url) < 7600


@pytest.mark.parametrize("fields, holds, whole", [
    ({}, True, True), ({"hook": "Who paid for it?"}, True, False), ({"title": "The Nemi Tower"}, False, False),
    ({"title": "The Nemi Tower: The Lost Colour"}, False, False), ({"asked_no_hold": "record only"}, False, False)])
def test_what_can_be_held(fields, holds, whole):
    asked = Asked({**TOWER, **fields})
    assert (asked.holds, asked.whole) == (holds, whole)


def test_the_shipped_topics_that_can_be_held():
    bank = json.loads((ROOT / "data/topics/topic_bank.json").read_text("utf-8"))["topics"]
    specs = json.loads((ROOT / "data/topics/image_queries.json").read_text("utf-8"))
    asks = {t["id"]: Asked(t, specs.get(t["id"])) for t in bank}
    whole = {"trepanation_miracle", "liberty_bell_crack", "dollar_bill_eye", "t_rex_tiny_arms",
             "moses_michelangelo_horns", "washington_crossing_flag", "washington_monument_two_tone", "abu_simbel_sun",
             "terracotta_army_bright_weapons", "nefertiti_unfinished_eye", "betsy_ross_first_flag",
             "jefferson_giant_claw"}
    assert {tid for tid, a in asks.items() if a.whole} == whole
    assert {tid for tid, a in asks.items() if a.holds} == whole | {
        "kailasa_temple_monolith", "richat_structure_sahara_eye", "forbidden_city_ice_road", "skellig_michael_monks"}


# ---- the first live test, 26 December 2026: no name says "colour change", and pages of an 1879 article filled the set
def _shot(n, name, licence="CC BY 4.0", year=None, description="", **k):
    page = _file(n, name, licence=licence, **k)
    meta = page["imageinfo"][0]["extmetadata"]
    meta["ImageDescription"] = {"value": description or "The tower"}
    if year:
        meta["DateTimeOriginal"] = {"value": str(year)}
    return page


@pytest.fixture
def answering(shop, monkeypatch):
    """`shop`, whose search answers with `shop.hits`; `shop.queries` are the searches made."""
    shop.hits, shop.queries = [], []
    inner = commons.requests.get

    def get(url, params=None, **k):
        if commons._searches(params) and shop.fails is None:
            shop.queries.append(params["gsrsearch"])
            return Answer({"query": {"pages": {str(p["pageid"]): p for p in shop.hits}}})
        return inner(url, params, **k)
    monkeypatch.setattr(commons.requests, "get", get)
    return shop


PLAN = {**SPEC, "queries": ["Nemi Tower", "Nemi Tower marble colour change"]}


def test_names_that_say_nothing_of_it_ask_the_search_once(answering):
    answering.files["Nemi Tower"] = [_shot(n, "Nemi tower", year=2015) for n in range(1, 60)]
    answering.hits = [_shot(n, "Nemi tower in June", year=2019) for n in range(900, 903)]
    assert answering.fetch(20, TOWER, PLAN) == 20
    assert answering.queries == ["Nemi Tower marble colour change filetype:bitmap"]     # the plan's own
    assert {900, 901, 902} <= set(answering.downloads[:3])                              # before the categories fill it


def test_too_few_names_that_say_it_ask_the_search_too(answering):
    """The second live test: one dim picture of the weapons was all that twenty pictures held."""
    answering.files["Nemi Tower"] = [_shot(1, "Nemi tower colour", year=2015)] + [
        _shot(n, "Nemi tower", year=2015) for n in range(2, 60)]
    answering.hits = [_shot(n, "Nemi tower in June", year=2019) for n in range(900, 903)]
    answering.fetch(20, TOWER, PLAN)
    assert len(answering.queries) == 1 and answering.downloads[0] == 1
    assert set(answering.downloads[1:4]) == {900, 901, 902}


def test_a_plan_without_such_a_query_asks_for_the_subject_and_the_word(answering):
    answering.files["Nemi Tower"] = [_shot(n, "Nemi tower", year=2015) for n in range(1, 60)]
    answering.fetch(20, TOWER, SPEC)
    assert answering.queries == ["Nemi Tower tones filetype:bitmap"]


def test_names_that_say_it_need_no_search(answering):
    answering.files["Nemi Tower"] = [_shot(n, "Nemi tower colour", year=2015) for n in range(1, 60)]
    answering.fetch(20, TOWER, PLAN)
    assert answering.queries == []


@pytest.mark.parametrize("rests", [True, False])
def test_a_busy_or_resting_search_stops_the_remaining_categories(shop, rests):
    shop.files["Nemi Tower"] = [_shot(n, "Nemi tower", year=2015) for n in range(1, 60)]
    if rests:
        commons.rest_search(600)
    with pytest.raises(requests.RequestException, match="busy"):
        shop.fetch(20, TOWER, PLAN)
    assert len(shop.searches()) == (0 if rests else 1)
    if rests:
        assert not shop.asked
    else:
        assert shop.asked[-1] == shop.searches()[0]
    assert not shop.downloads


ARTICLE = [_shot(n, f"Completion of the Nemi Tower, c. 1879, page {n}", artist="H. Searle") for n in range(1, 9)]
OLD = [*ARTICLE, *(_shot(n, "Nemi tower", year=1885) for n in range(10, 20)),
       _shot(20, "Proposed Nemi tower"), _shot(21, "Nemi tower", description="A lithograph of the tower")]


def test_what_only_a_photograph_shows_gets_photographs(answering):
    answering.files["Nemi Tower"] = OLD + [_shot(n, "Nemi tower visitors", year=2010) for n in range(30, 40)] + [
        _shot(n, "Nemi tower", year=2012) for n in range(40, 80)]
    answering.fetch(20, TOWER, PLAN)
    assert min(answering.downloads) >= 40                           # none of the old ones, nor its visitors first
    answering.files["Nemi Tower"] = OLD + [_shot(n, "Nemi tower", year=2012) for n in range(40, 45)]
    (answering.tmp / "t" / "credits.json").unlink()
    answering.fetch(20, TOWER, PLAN)
    names = answering.kept()
    assert len(asked_pictures.prints(answering.credits()["images"])) == 6 and len(names) == 11   # a third at most


def test_a_topic_about_a_printed_thing_takes_prints():
    assert Asked(TOWER, SPEC).photographs
    assert not Asked(TOWER, {**SPEC, "queries": ["Great Seal first design"]}).photographs
    assert not Asked({**TOWER, "title": "The Nemi Tower: The Flag", "hook": "Whose flag?"}, SPEC).photographs


@pytest.mark.parametrize("record, is_print", [
    ({"title": "File:Tower.jpg", "year": 1899}, True), ({"title": "File:Tower.jpg", "year": 2001}, False),
    ({"title": "File:Tower, c. 1879.jpg"}, True),
    ({"title": "File:Tower (1884) from the west.jpg", "year": 2015}, False),
    ({"title": "File:Tower.jpg", "description": "Engraving after a proposal"}, True),
    ({"title": "File:Tower.jpg", "description": "Designed by R. Mills"}, False),
    ({"title": "File:Tower.jpg", "categories": ["Drawings of the tower"]}, True)])
def test_what_a_print_is(record, is_print):
    assert bool(asked_pictures.prints([record])) is is_print


def test_the_other_pages_of_an_article_are_pages_too():
    pages = [{"title": f"File:Searle {n}.jpg", "artist": "H. Searle"} for n in range(3)]
    pages[0]["description"] = "Drawing"
    assert len(asked_pictures.prints([*pages, {"title": "File:Searle 9.jpg", "artist": "Ann"}])) == 3


def test_a_second_fetch_by_hand_goes_on_looking(answering):
    from src.credits import save_credits
    answering.files["Nemi Tower"] = [_shot(n, "Nemi tower", year=2015) for n in range(1, 90)]
    answering.fetch(20, TOWER, PLAN)
    before, record = answering.kept(), answering.credits()
    for row in record["images"]:
        row["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True, "shows_asked": False}
    save_credits(answering.tmp / "t", record)
    answering.fetch(20, TOWER, PLAN)
    assert len(answering.kept()) == 27 and set(before) < set(answering.kept())


def test_fetching_again_and_again_ends_at_the_most_a_set_holds(answering):
    from src.credits import save_credits
    from src.image_review import HELD_MAX
    answering.files["Nemi Tower"] = [_shot(n, "Nemi tower", year=2015) for n in range(1, 200)]
    sizes = []
    for _ in range(6):
        answering.fetch(20, TOWER, PLAN)
        record = answering.credits()
        for row in record["images"]:
            row["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True, "shows_asked": False}
        save_credits(answering.tmp / "t", record)
        sizes.append(len(record["images"]))
    assert sizes[1] > sizes[0] and sizes[-1] == sizes[-2] < HELD_MAX + 7
