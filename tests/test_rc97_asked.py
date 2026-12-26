"""rc97: a set shows what its topic asks to see. "Why does the Monument change colour?" got 20 files of it, none with
the change (production, 2026-12-26). The real fetch over a stand-in network, whose
answers have the API's shape (made here, not recorded). No model, no network."""
import json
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
        ["colour"], ["weapon"], ["eye"], ["crack"], ["sunlight"], ["ice", "stone"], ["arm"], ["water"], []]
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


def test_requests_stay_within_a_topics_share_and_a_429_ends_them(shop):
    subs = {f"Color of Nemi {n}": 900 for n in range(20)}
    shop.subs = {"Nemi Tower": subs}
    shop.files = {name: [_file(1000 * k + n, "Nemi tower", licence="CC BY-SA 4.0") for n in range(900)]
                  for k, name in enumerate(["Nemi Tower", *subs])}
    commons.rest_search(600)
    with pytest.raises(requests.RequestException):
        shop.fetch(20, TOWER, SPEC)
    assert len(shop.asked) == commons.LIST_REQUESTS and not shop.downloads
    shop.asked.clear()
    shop.fails = Answer({})
    shop.fails.status_code, shop.fails.headers = 429, {"Retry-After": "900"}
    with pytest.raises(commons.RateLimited):
        shop.fetch(20, TOWER, SPEC)
    assert len(shop.asked) == 1


def test_a_set_held_for_it_takes_it_although_its_places_are_full(shop, monkeypatch):
    shop.files["Nemi Tower"] = [_file(n, "Nemi tower") for n in range(1, 60)]
    shop.fetch(20, TOWER, SPEC)
    before = shop.kept()
    folder = shop.tmp / "t"
    record = load_credits(folder)
    for row in record["images"]:
        row["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True, "shows_asked": False}
    shop.files["Nemi Tower"] += [_file(n, "Nemi tower colour") for n in range(60, 63)]
    from src.credits import save_credits
    save_credits(folder, record)
    shop.fetch(20, TOWER, SPEC)
    assert shop.kept() == before                                    # full, and no review held it: as before
    save_credits(folder, {**record, asked_pictures.NOTE: "no picture shows the two tones yet"})
    shop.asked.clear()
    shop.fetch(20, TOWER, SPEC)
    assert len(shop.kept()) == 23 and set(before) < set(shop.kept())
