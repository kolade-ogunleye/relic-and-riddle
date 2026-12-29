"""rc104: a topic takes a World Heritage site only when it names it (src/unesco.py), and /add says what it took."""
import json

import pytest

from src import unesco
from src.config import TOPICS_DIR
from src.unesco import UNESCOEngine, has_dataset, listed_id

# Rows of the official list as it names them (id, site, states, the first sentence of its description)
ROWS = [
    (956, "Island of Saint-Louis", "Senegal", "Founded as a French colonial settlement in the 17th century."),
    (1008, "Archaeological Landscape of the First Coffee Plantations in the South-East of Cuba", "Cuba",
     "The remains of the 19th-century coffee plantations in the foothills of the Sierra Maestra."),
    (307, "Statue of Liberty", "United States of America", "Made in Paris by the French sculptor Bartholdi."),
    (364, "Great Zimbabwe National Monument", "Zimbabwe", "The ruins of Great Zimbabwe cover nearly 80 ha."),
    (274, "Historic Sanctuary of Machu Picchu", "Peru", "Machu Picchu stands 2,430 m above sea-level."),
    (88, "Nubian Monuments from Abu Simbel to Philae", "Egypt", "This outstanding archaeological area."),
    (668, "Angkor", "Cambodia", "Angkor is one of the most important archaeological sites in South-East Asia."),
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


def real_list(test):
    return pytest.mark.real_unesco(pytest.mark.skipif(
        not has_dataset(), reason="UNESCO site list not downloaded (it is fetched on first use)")(test))


@real_list
def test_every_topic_of_the_bank_has_the_site_it_is_about_and_no_other():
    real = UNESCOEngine()
    bank = json.loads((TOPICS_DIR / "topic_bank.json").read_text(encoding="utf-8"))["topics"]
    sites = {t["id"]: site.id_number for t in bank if (site := real.match_topic(t))}
    assert sites == BANK_SITES


@real_list
def test_the_two_topics_of_production_take_no_site_on_the_real_list():
    real = UNESCOEngine()
    assert real.find_site("Spirit of St. Louis") is None
    assert real.find_site("The U-2 Photographs of Cuba, 1962") is None
    assert real.find_site("Island of Saint-Louis").id_number == 956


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


def test_with_a_page_of_your_own_no_site_is_guessed(db, add):
    reply = add("Island of Saint-Louis | https://en.wikipedia.org/wiki/Saint-Louis,_Senegal")
    new = topic(db, "island_of_saint_louis")
    assert "No World Heritage site matched" in reply
    assert new["location"]["unesco_id"] is None and new["key_facts"] == [] and new["sub_theme"] == ""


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
