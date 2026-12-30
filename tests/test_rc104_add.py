"""rc104: a topic takes a World Heritage site only when it names it (src/unesco.py), and /add says what it took."""
import json
from pathlib import Path

import pytest

from src import unesco
from src.config import TOPICS_DIR
from src.unesco import UNESCOEngine, listed_id
from tests import test_rc93_ideas as rc93

# Rows of the official list as it names them (id, site, states, the first sentence of its description)
ROWS = [
    (956, "Island of Saint-Louis", "Senegal", "Founded as a French colonial settlement in the 17th century."),
    (1008, "Archaeological Landscape of the First Coffee Plantations in the South-East of Cuba", "Cuba",
     "The remains of the 19th-century coffee plantations in the foothills of the Sierra Maestra."),
    (307, "Statue of Liberty", "United States of America", "Made in Paris by the French sculptor Bartholdi."),
    (364, "Great Zimbabwe National Monument", "Zimbabwe", "The ruins of Great Zimbabwe cover nearly 80 ha."),
    (274, "Historic Sanctuary of Machu Picchu", "Peru", "Machu Picchu stands 2,430 m above sea-level."),
    (88, "Nubian Monuments from Abu Simbel to Philae", "Egypt", "This outstanding archaeological area."),
    (668, "Angkor", "Cambodia", "Angkor is one of the most important archaeological sites in South-East Asia. They "
     "include the famous Temple of Angkor Wat and, at Angkor Thom, the Bayon Temple."),
    (20, "Ancient City of Damascus", "Syrian Arab Republic", "Founded in the 3rd millennium B.C."),
    (1182, "Islands and Protected Areas of the Gulf of California", "Mexico", "The site comprises 244 islands."),
    (243, "Ellora Caves", "India", "These 34 monasteries and temples extend over more than 2 km."),
    (83, "Palace and Park of Versailles", "France", "The principal residence of the French kings."),
    (1250, "Central University City Campus of the Universidad Nacional Autónoma de México (UNAM)", "Mexico",
     "The ensemble of buildings, sports facilities and open spaces."),
]


def write_list(path):
    rows = "".join(f"<row><id_number>{n}</id_number><site>{site}</site><states>{states}</states>"
                   f"<short_description>{said}</short_description></row>" for n, site, states, said in ROWS)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"<query>{rows}</query>", encoding="utf-8")
    return path


@pytest.fixture
def engine(tmp_path):
    return UNESCOEngine(write_list(tmp_path / "sites.xml"))


def found(engine, title, **location):
    site = engine.match_topic({"title": title, "location": location})
    return site and site.id_number


# ------------------------------------------------------------------ the rule
@pytest.mark.parametrize("title", [
    "Spirit of St. Louis",                       # production, the 1927 aircraft: it took #956 for "Louis"
    "Spirit of Saint Louis",
    "The U-2 Photographs of Cuba, 1962",         # production: it took #1008 for "Cuba"
    "The Liberty Bell: The Crack",               # the bank: it took the Statue of Liberty
    "The California Island: How Maps Made It",   # the bank: it took the islands of the Gulf of California
    "The Wheeled Animals of Ancient Mexico",     # the bank: it took a university campus for "Mexico"
    "Damascus Steel", "The Treaty of Versailles", "Cuba", "Mexico", "The Island", "Ancient City",
])
def test_a_title_that_shares_a_word_with_a_site_does_not_name_it(engine, title):
    assert found(engine, title) is None


@pytest.mark.parametrize(("title", "site"), [
    ("Island of Saint-Louis", 956), ("Angkor", 668), ("Angkor Wat", 668), ("Great Zimbabwe", 364),
    ("Machu Picchu", 274), ("Machu Picchu: What It Was For", 274), ("Abu Simbel: The Sunlit Statues", 88),
    ("The Statue of Liberty", 307), ("Versailles", 83), ("The Ancient City of Damascus", 20),
    ("Statue of Liberty (New York)", 307), ("Ellora Caves - the carved mountain", 243),
])
def test_a_title_made_of_the_sites_own_words_names_it(engine, title, site):
    assert found(engine, title) == site


def test_a_location_names_a_site_only_with_real_coordinates(engine):
    place = {"name": "Kailasa Temple, Ellora Caves", "country": "India"}
    assert found(engine, "The Kailasa Temple Monolith", **place, latitude=20.02, longitude=75.18) == 243
    assert found(engine, "The Kailasa Temple Monolith", **place, latitude=0.0, longitude=0.0) is None
    assert found(engine, "The Kailasa Temple Monolith", **place) is None
    assert engine.find_site("Kailasa Temple, Ellora Caves", "India", 20.02, 75.18).id_number == 243


def test_the_country_of_the_topic_still_rules_a_site_out(engine):
    assert found(engine, "Angkor", country="Cambodia") == 668 and found(engine, "Angkor", country="Peru") is None


def test_a_pinned_answer_stands_whatever_the_title_says(engine):
    assert found(engine, "The Giant Stones", unesco_id=668) == 668
    assert found(engine, "Angkor", unesco_id=None) is None


@pytest.mark.parametrize(("url", "site"), [
    ("https://whc.unesco.org/en/list/956", 956), ("https://whc.unesco.org/en/list/956/", 956),
    ("https://whc.unesco.org/fr/list/20/", 20), ("https://WHC.unesco.org/list/668", 668),
    ("https://whc.unesco.org/en/list/", None), ("https://whc.unesco.org/en/news/956", None),
    ("https://en.wikipedia.org/wiki/Spirit_of_St._Louis", None), ("https://example.org/en/list/956", None),
    ("https://whc.unesco.org.example.org/en/list/956", None), ("", None), ("https://[", None),
])
def test_only_a_page_of_the_list_names_a_site(url, site):
    assert listed_id(url) == site


# ------------------------------------------------------------------ every word counts (review of rc104)
# 40 rows of the official list as it names them: the 21 sites of the shipped bank, and 19 that a title or a place
# once took for one shared word.
SHIPPED_ROWS = Path(__file__).parent / "fixtures" / "unesco_sites_rc104.xml"


@pytest.fixture(scope="module")
def shipped():
    sites = unesco.held_sites(SHIPPED_ROWS)
    assert sites is not None and len(sites) == 40
    return UNESCOEngine(sites=sites)   # read once, and no download ever writes over the rows


@pytest.mark.parametrize("title", [
    "Apollo 11",                        # it took the Temple of Apollo Epicurius: "11" was not read
    "St Louis", "St. Louis", "Louis XIV",                    # the Island of Saint-Louis
    "London Eye", "London Zoo", "Paris Gun", "Paris Zoo",    # the Tower of London; Paris, Banks of the Seine
    "Babylon 5", "Hiroshima Day", "Holy See", "Cologne War", "Troy VI", "Petra II", "Tikal 2", "Kyoto 794",
    "Bath Bun", "Bath Spa",
    "Angkor Beer", "Angkor Air", "Angkor Wat Hotel",         # more than the site's name, and the List says no such
    "Warsaw Uprising",                  # the List's description says it, but Warsaw's site is its Historic Centre
])
def test_a_short_word_or_a_number_beside_a_sites_name_names_something_else(shipped, title):
    assert found(shipped, title) is None


@pytest.mark.parametrize(("title", "site"), [
    ("Angkor", 668), ("Angkor Wat", 668), ("Angkor Wat: The City of Temples", 668),   # a part the List names so
    ("Petra", 326), ("Babylon", 278), ("Tikal", 64), ("Tower of London", 488), ("The Tower of London", 488),
    ("Hiroshima Peace Memorial", 775), ("Cologne Cathedral", 292), ("The Statue of Liberty", 307),
    ("Island of Saint-Louis", 956), ("Machu Picchu", 274), ("Great Zimbabwe", 364), ("Abu Simbel", 88),
    ("Temple of Apollo Epicurius", 392), ("Historic Centre of Warsaw", 30),
])
def test_a_sites_own_name_still_names_it_on_the_real_rows(shipped, title, site):
    assert found(shipped, title) == site


def test_the_small_joining_words_are_few_and_st_is_not_one_of_them():
    assert not {"st", "saint", "san", "santa", "new", "old", "i", "ii", "v"} & unesco.SMALL_WORDS
    assert unesco._tokens("The Temple of Apollo 11 at St. Louis") == {"temple", "apollo", "11", "st", "louis"}


@pytest.mark.parametrize(("title", "place"), [
    ("The Great Stink", {"name": "London", "country": "United Kingdom", "latitude": 51.5, "longitude": -0.12}),
    ("The Ghost Army", {"name": "Paris", "country": "France", "latitude": 48.85, "longitude": 2.35}),
    ("The Emu War", {"name": "Campion, Western Australia", "country": "Australia", "latitude": -31.0,
                     "longitude": 118.5}),
    ("The Sword Makers", {"name": "Damascus", "country": "Syria", "latitude": 33.5, "longitude": 36.3}),
    ("The Night Market", {"name": "Old Town, Warsaw", "country": "Poland", "latitude": 52.25, "longitude": 21.0}),
])
def test_a_city_or_a_region_where_a_topic_is_names_no_site(shipped, title, place):
    assert found(shipped, title, **place) is None


@pytest.mark.parametrize(("title", "place", "site"), [
    ("The Kailasa Temple Monolith", {"name": "Kailasa Temple, Ellora Caves", "country": "India"}, 243),
    ("The Ravens", {"name": "Tower of London, London", "country": "United Kingdom"}, 488),
    ("The Sunlit Statues", {"name": "Great Temple, Abu Simbel", "country": "Egypt"}, None),   # half its name
    ("The Stone Birds", {"name": "Great Zimbabwe", "country": "Zimbabwe"}, None),             # no "monument"
    ("The Stone Birds", {"name": "Great Zimbabwe National Monument", "country": "Zimbabwe"}, 364),
])
def test_a_place_that_says_a_sites_whole_name_names_it(shipped, title, place, site):
    assert found(shipped, title, **place, latitude=1.0, longitude=1.0) == site


def test_the_bank_keeps_its_21_sites_on_the_rows_shipped_with_the_tests(shipped):
    """Never skipped: the rows the bank's sites need ship with the tests. The same on the whole list is asked below,
    where this computer holds it."""
    bank = json.loads((TOPICS_DIR / "topic_bank.json").read_text(encoding="utf-8"))["topics"]
    assert len(bank) == 103 and len(BANK_SITES) == 21
    assert {t["id"]: site.id_number for t in bank if (site := shipped.match_topic(t))} == BANK_SITES


# ------------------------------------------------------------------ the real list and the real bank
# Every topic of the shipped bank that has a site, as measured on the official list on 2026-12-29. Before rc104 three
# more had one, each for one shared word: liberty_bell_crack #307 (Statue of Liberty), island_of_california #1182
# (Islands and Protected Areas of the Gulf of California), wheeled_animals_mexico #1250 (a university campus).
BANK_SITES = {
    "roman_self_healing_concrete": 91, "kailasa_temple_monolith": 243, "gobekli_tepe_enclosure_d": 1572,
    "hal_saflieni_hypogeum": 130, "nazca_lines_runway_paradox": 700, "odessa_catacombs": 1703,
    "wieliczka_salt_mine": 32, "great_zimbabwe": 364, "lalibela": 18, "monte_alban": 415, "palenque": 411,
    "borobudur": 592, "angkor": 668, "nan_madol": 1503, "rapa_nui": 715, "great_pyramid_big_void": 86,
    "herculaneum_scrolls": 829, "abu_simbel_sun": 88, "crown_of_thorns_paris": 600, "machu_picchu_purpose": 274,
    "baalbek_giant_stones": 294,
}


@pytest.fixture(scope="module")
def registries(shipped):
    """Every runner checks all names. Also check the complete local XML when available, without downloading it."""
    # World Heritage List, https://whc.unesco.org/en/list/xml/ (the 2026-12-29 matching review).
    # The frozen index holds only ids, names and states in list order. The existing 40 case rows supply
    # descriptive text for the part-name matches, such as Angkor Wat.
    rows = json.loads(SHIPPED_ROWS.with_name("unesco_names_rc104.json").read_text(encoding="utf-8"))
    cases = shipped.load_sites()
    index = {i: unesco.UNESCOSite(id_number=i, site=name, states=states,
                                short_description=cases[i].short_description if i in cases else "")
             for i, name, states in rows}
    assert len(index) == len(rows) == 1273 and cases.keys() <= index.keys()
    engines = [UNESCOEngine(sites=index)]
    if held := unesco.held_sites():
        engines.append(UNESCOEngine(sites=held))
    return engines


@pytest.mark.real_unesco
def test_every_topic_of_the_bank_has_the_site_it_is_about_and_no_other(registries):
    for real in registries:
        bank = json.loads((TOPICS_DIR / "topic_bank.json").read_text(encoding="utf-8"))["topics"]
        sites = {t["id"]: site.id_number for t in bank if (site := real.match_topic(t))}
        assert sites == BANK_SITES


@pytest.mark.real_unesco
def test_the_two_topics_of_production_take_no_site_on_the_real_list(registries):
    for real in registries:
        assert real.find_site("Spirit of St. Louis") is None
        assert real.find_site("The U-2 Photographs of Cuba, 1962") is None
        assert real.find_site("Island of Saint-Louis").id_number == 956


@pytest.mark.real_unesco
def test_short_words_and_numbers_count_on_the_real_list_too(registries):
    for real in registries:
        for title in ("Apollo 11", "St Louis", "Louis XIV", "London Eye", "London Zoo", "Paris Gun", "Babylon 5",
                      "Hiroshima Day", "Holy See", "Cologne War", "Warsaw Uprising", "Angkor Beer"):
            assert real.find_site(title) is None, title
        assert real.find_site("Angkor Wat").id_number == 668
        assert real.match_topic({"title": "The Great Stink", "location": {
            "name": "London", "latitude": 51.5, "longitude": -0.12}}) is None


# ------------------------------------------------------------------ /add
@pytest.fixture
def add(db, monkeypatch, tmp_path):
    from src import control, shot_archetypes, topic_proposer as tp
    write_list(unesco.CACHE_FILE)
    queries = tmp_path / "queries.json"
    queries.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tp, "BANK", db.topic_bank_file)
    monkeypatch.setattr(tp, "QUERIES", queries)
    db.asked = []
    monkeypatch.setattr(shot_archetypes, "decompose_topic_visuals", lambda title, **k: db.asked.append(k) or {
        "queries": ["site"], "keywords": ["site"]})
    handle = control.make_command_handler(db, lambda: None, lambda: "")
    return lambda said: handle("add", said)[0]


def topic(db, topic_id):
    return next(t for t in json.loads(db.topic_bank_file.read_text(encoding="utf-8"))["topics"] if t["id"] == topic_id)


def test_the_aircraft_is_added_without_a_site_and_the_reply_says_so(db, add):
    reply = add("Spirit of St. Louis")
    new = topic(db, "spirit_of_st_louis")
    assert "No World Heritage site matched" in reply and "UNESCO Verified" not in reply
    assert new["location"] == {"name": "Spirit of St. Louis", "country": "Global", "latitude": 0.0, "longitude": 0.0,
                               "unesco_id": None}
    assert new["key_facts"] == [] and "wikipedia.org/wiki/Spirit_of_St._Louis" in new["sources"][0]["url"]
    assert db.asked == [{"context_facts": [], "unesco_context": None}]      # nothing of Senegal for the pictures


def test_a_topic_without_a_site_claims_no_theme_and_no_age(db, add):
    add("The U-2 Photographs of Cuba, 1962")
    new = topic(db, "the_u_2_photographs_of_cuba_1962")
    assert new["sub_theme"] == "" and new["hashtags"] == ["#theu2photographs", "#history", "#relicandriddle"]
    assert not any(word in " ".join(new["hashtags"]).lower() for word in ("ancient", "archaeolog"))
    assert new["location"]["country"] == "Global" and new["location"]["unesco_id"] is None


def test_a_title_that_names_a_site_takes_it_and_says_which(db, add):
    reply = add("Island of Saint-Louis")
    new = topic(db, "island_of_saint_louis")
    assert "UNESCO Verified:</b> #956 (Island of Saint-Louis)" in reply and "No World Heritage site" not in reply
    assert new["location"]["unesco_id"] == 956 and new["location"]["country"] == "Senegal"
    assert new["sub_theme"] == "World Heritage Sites" and "#worldheritage" in new["hashtags"]
    assert new["sources"][0]["url"] == "https://whc.unesco.org/en/list/956/"


def test_with_a_page_of_your_own_a_title_that_names_a_site_still_takes_it(db, add):
    page = "https://en.wikipedia.org/wiki/Saint-Louis,_Senegal"
    reply = add(f"Island of Saint-Louis | {page}")
    new = topic(db, "island_of_saint_louis")
    assert "UNESCO Verified:</b> #956 (Island of Saint-Louis)" in reply and "No World Heritage site" not in reply
    assert new["location"]["unesco_id"] == 956 and new["location"]["country"] == "Senegal"
    assert new["sources"] == [{"title": "Island of Saint-Louis", "url": page}]      # your page stays its source
    assert new["sub_theme"] == "World Heritage Sites"


def test_with_a_page_of_your_own_a_title_that_names_no_site_takes_none(db, add):
    reply = add("Spirit of St. Louis | https://en.wikipedia.org/wiki/Spirit_of_St._Louis")
    new = topic(db, "spirit_of_st_louis")
    assert "No World Heritage site matched" in reply and "UNESCO Verified" not in reply
    assert new["location"]["unesco_id"] is None and new["key_facts"] == [] and new["sub_theme"] == ""
    reply = add("Saint-Louis by Night | https://en.wikipedia.org/wiki/Saint-Louis,_Senegal")
    assert "No World Heritage site matched" in reply
    assert topic(db, "saint_louis_by_night")["location"]["unesco_id"] is None


def test_a_page_of_the_list_names_the_site_whatever_the_title(db, add):
    reply = add("The Town on the Sandbank | https://whc.unesco.org/en/list/956")
    new = topic(db, "the_town_on_the_sandbank")
    assert "#956 (Island of Saint-Louis)" in reply and new["location"]["unesco_id"] == 956
    assert new["sources"] == [{"title": "The Town on the Sandbank", "url": "https://whc.unesco.org/en/list/956"}]
    assert new["key_facts"] == ["Founded as a French colonial settlement in the 17th century."]


def test_what_was_decided_at_the_add_is_what_research_reads(db, add):
    add("Spirit of St. Louis")
    add("Island of Saint-Louis")
    engine = UNESCOEngine()
    assert engine.match_topic(db.get_topic_by_id("spirit_of_st_louis")) is None
    assert engine.match_topic(db.get_topic_by_id("island_of_saint_louis")).id_number == 956


# ------------------------------------------------------------------ an idea that joins the bank
world = rc93.world   # the desk of rc93's ideas: an idea that passed every check, and the one way into the bank


def test_an_approved_idea_has_its_site_decided_as_it_joins_the_bank(world):
    from src import topic_proposer as tp
    write_list(unesco.CACHE_FILE)
    peru = {"name": "Machu Picchu", "city": "", "region": "Cusco", "country": "Peru"}
    world.passed("Amber Kettle")
    world.passed("Machu Picchu", location=peru)
    world.passed("Brass Lantern", location={"name": "Angkor", "city": "", "region": "", "country": "Cambodia"})
    assert tp.add_many(world.db, ["amber_kettle", "machu_picchu", "brass_lantern"]) == [
        "amber_kettle", "machu_picchu", "brass_lantern"]
    assert topic(world.db, "machu_picchu")["location"]["unesco_id"] == 274
    assert topic(world.db, "amber_kettle")["location"]["unesco_id"] is None
    assert topic(world.db, "brass_lantern")["location"]["unesco_id"] is None      # a place without coordinates
    assert UNESCOEngine().match_topic(world.db.get_topic_by_id("machu_picchu")).id_number == 274


def test_without_a_list_on_this_computer_an_idea_joins_undecided_and_nobody_is_asked(world, monkeypatch):
    from src import topic_proposer as tp
    monkeypatch.setattr(unesco.requests, "get", lambda *a, **k: pytest.fail("the network was asked for the list"))
    world.passed("Amber Kettle")
    tp.add_many(world.db, ["amber_kettle"])
    assert "unesco_id" not in topic(world.db, "amber_kettle")["location"]


@pytest.mark.parametrize("name", [
    "London: The Great Stink", "Paris: The Liberation", "Warsaw — The Uprising", "London",
])
def test_a_city_only_title_or_title_head_is_not_a_particular_site(shipped, name):
    assert found(shipped, name) is None


@pytest.mark.parametrize("body, expected", [
    ("<latitude>0</latitude><longitude>14.25</longitude>", (0.0, 14.25)),
    ("<latitude>17.5</latitude><longitude>0</longitude>", (17.5, 0.0)),
    ("<latitude>0</latitude><longitude>0</longitude>", (None, None)),
    ("<latitude>90.1</latitude><longitude>10</longitude>", (None, None)),
    ("<latitude>10</latitude><longitude>181</longitude>", (None, None)),
    ("<latitude>NaN</latitude><longitude>1</longitude>", (None, None)),
    ("<latitude>12</latitude></poi><poi><longitude>22</longitude>", (None, None)),
    ("<latitude>1</latitude><longitude>2</longitude></poi><poi>"
     "<latitude>3</latitude><longitude>4</longitude>", (None, None)),
    ("<latitude>1</latitude><longitude>2</longitude></poi><poi>"
     "<latitude>1</latitude><longitude>2</longitude>", (1.0, 2.0)),
])
def test_list_points_use_a_single_unambiguous_valid_pair(tmp_path, body, expected):
    source = tmp_path / "sites.xml"
    source.write_text("<query><row><id_number>9</id_number><site>A place</site>"
                      f"<geolocations><poi>{body}</poi></geolocations></row></query>", encoding="utf-8")
    site = unesco.held_sites(source)[9]
    assert (site.latitude, site.longitude) == expected


def test_direct_and_nested_coordinates_are_never_mixed(tmp_path):
    source = tmp_path / "sites.xml"
    def pin(coords):
        source.write_text(f"<query><row><id_number>9</id_number>{coords}<geolocations><poi>"
                          "<latitude>11.5</latitude><longitude>-22</longitude></poi></geolocations>"
                          "</row></query>", encoding="utf-8")
        site = unesco.held_sites(source)[9]
        return site.latitude, site.longitude
    assert pin("<latitude>3</latitude>") == (11.5, -22.0)
    assert pin("<latitude>3</latitude><longitude>4</longitude>") == (3.0, 4.0)
    assert pin("<latitude>0</latitude><longitude>0</longitude>") == (11.5, -22.0)


def test_a_date_and_a_modern_subject_survive_offline_shot_queries():
    from src import shot_archetypes as shots
    result = shots._heuristic_decomposition("The U-2 Photographs of Cuba, 1962")
    assert set(result["archetypes"]) == {"landscape", "interior", "artifact", "schematic"}
    for query in result["queries"]:
        assert "u-2" in query.lower() and "1962" in query
        assert not any(w in query for w in ("chamber", "excavation", "relic"))
    assert not any(w in str(shots.ShotDecomposition.model_json_schema()).lower()
                   for w in ("excavation", "vault", "archaeological"))


def test_the_planners_instructions_fit_the_u2_subject(monkeypatch):
    from src import llm, shot_archetypes as shots
    from tests.test_rc104_prompt_fence_sites import _planner, _shots

    seen = _planner(monkeypatch, lambda prompt: _shots())
    stub = llm.structured_call

    def capture(system, *args, **kwargs):
        seen["system"] = system
        return stub(system, *args, **kwargs)

    monkeypatch.setattr(llm, "structured_call", capture)
    shots.decompose_topic_visuals(
        "The U-2 Photographs of Cuba, 1962", ["A camera on an aircraft took the photographs."])
    prompts = (seen["system"] + seen["prompt"]).lower()
    assert "u-2" in prompts and "1962" in prompts and "camera on an aircraft" in prompts
    assert not any(term in prompts for term in ("ancient", "ruins", "chamber", "excavation", "relic"))


@pytest.mark.parametrize(("title", "wrong"), [
    ("San Francisco", "Rock Paintings of the Sierra de San Francisco"),
    ("Western Australia", "Shark Bay, Western Australia"),
    ("Ottoman Empire", "Bursa and Cumalıkızık: the Birth of the Ottoman Empire"),
    ("New York", "Statue of Liberty, New York"),
    ("South Africa", "Fossil Hominid Sites of South Africa"),
])
def test_a_multiword_place_mentioned_in_a_site_is_not_an_identifier(title, wrong):
    site = unesco.UNESCOSite(id_number=1, site=wrong, states="Several countries")
    engine = UNESCOEngine(sites={1: site})
    assert engine.find_site(title) is None
    for separator in (": ", " (", " — "):
        assert engine.find_site(title + separator + "The story") is None
    assert engine.find_site(wrong) == site


@pytest.mark.real_unesco
def test_the_multiword_titles_do_not_point_to_unrelated_property_descriptions(registries):
    for real in registries:
        for title in ("San Francisco: The 1906 Earthquake", "Western Australia: The Emu War",
                      "Ottoman Empire: The End"):
            assert real.find_site(title) is None, title
        assert real.find_site("Hiroshima Peace Memorial").id_number == 775
        assert real.find_site("Abu Simbel: The Sunlit Statues").id_number == 88
        assert real.find_site("Machu Picchu: The Citadel").id_number == 274


@pytest.mark.parametrize(("heading", "inscription"), [
    ("Saint Louis", "Island of Saint-Louis"),
    ("Saint Petersburg", "Historic Centre of Saint Petersburg and Related Groups of Monuments"),
    ("Mexico City", "Historic Centre of Mexico City and Xochimilco"),
    ("Warsaw", "Historic Centre of Warsaw"),
    ("Notre Dame", "Cathedral of Notre-Dame"),
    ("Santa Maria", "Church of Santa Maria"),
])
def test_a_locality_and_a_shortened_place_name_cannot_claim_the_property(heading, inscription):
    site = unesco.UNESCOSite(id_number=1, site=inscription, states="Several countries")
    engine = UNESCOEngine(sites={1: site})
    for heading_only in (heading, heading + ": A Journey", heading + " — The Flight"):
        assert engine.find_site(heading_only) is None
    assert engine.find_site(inscription) == site
    assert engine.match_topic({"title": heading, "location": {"unesco_id": 1}}) == site


@pytest.mark.real_unesco
def test_the_short_city_prefixes_cannot_pin_the_wrong_site(registries):
    for real in registries:
        for title in ("Saint Louis: The 1904 Olympics in Missouri", "Saint Louis: The Spirit of Flight",
                      "Saint Petersburg: The 1917 Revolution", "Warsaw: The Uprising",
                      "Mexico City: The 1968 Olympics"):
            assert real.find_site(title) is None, title
        assert real.find_site("Island of Saint-Louis").id_number == 956


@pytest.mark.parametrize("occupied", ["bank", "search"])
def test_a_title_add_checks_ownership_before_looking_up_the_site_or_planning(db, add, monkeypatch, occupied):
    from src import control, topic_proposer as tp
    slug = "spirit_of_st_louis"
    if occupied == "bank":
        bank = tp._bank()
        bank["topics"].append({"id": slug, "title": "A Different Subject"})
        tp.BANK.write_text(json.dumps(bank), encoding="utf-8")
    else:
        tp.QUERIES.write_text(json.dumps({slug: {"queries": ["kept for a proposal"]}}), encoding="utf-8")
    snapshot = tp.BANK.read_bytes(), tp.QUERIES.read_bytes()
    monkeypatch.setattr(UNESCOEngine, "find_site", lambda *a: pytest.fail("looked up an occupied slug"))
    with pytest.raises(ValueError, match="ID"):
        control._add_topic_to_bank(db, "Spirit of St. Louis")
    assert not db.asked and (tp.BANK.read_bytes(), tp.QUERIES.read_bytes()) == snapshot


@pytest.mark.parametrize("late", [None, {"queries": ["expired proposal"]}])
def test_a_delayed_idea_cannot_change_a_permanent_search(db, add, late):
    from src import topic_proposer as tp
    add("Spirit of St. Louis")
    previous = tp.QUERIES.read_bytes()
    tp.keep_spec("spirit_of_st_louis", late)
    assert tp.QUERIES.read_bytes() == previous
    tp.keep_spec("still_waiting", {"queries": ["provisional"]})
    assert "still_waiting" in json.loads(tp.QUERIES.read_bytes())
    tp.keep_spec("still_waiting", None)
    assert "still_waiting" not in json.loads(tp.QUERIES.read_bytes())
