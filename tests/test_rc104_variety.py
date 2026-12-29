"""rc104, item 12: the queue's order mixes what the topics are about. No network, no model."""
import json
import random
from pathlib import Path

import pytest

from src import topic_intake as ti
from src import topic_proposer, variety

BANK = json.loads((Path(__file__).parents[1] / "data/topics/topic_bank.json").read_text(encoding="utf-8"))["topics"]


@pytest.mark.parametrize("topic, about", [
    ("t_rex_tiny_arms", "nature"), ("enigma_fatal_habit", "codes"), ("pearl_earring_not_a_pearl", "art"),
    ("lincoln_pockets", "people"), ("pied_piper_hamelin", "myths"), ("borobudur", "places"),
    ("antikythera_mechanism", "objects"), ("great_molasses_flood", "events"), ("mona_lisa_margin_note", "art"),
    ("cleopatra_coins", "art"), ("mary_queen_of_scots_letters", "codes"), ("how_tutankhamun_died", "people"),
    ("great_wall_moon_myth", "myths"), ("coelacanth_comes_back", "nature"), ("empty_animal_mummies", "objects"),
])
def test_what_a_topic_is_about(topic, about):
    assert variety.category(next(t for t in BANK if t["id"] == topic)) == about


def test_every_topic_has_one_and_its_record_goes_before_its_words():
    assert {variety.category(t) for t in BANK} == set(variety.CATEGORIES)
    assert variety.category({}) == "objects" and variety.category({"title": "The Fossil", "category": "art"}) == "art"
    # one taken from the list of ideas before its record kept the field: its title alone says nothing
    assert variety.category({"id": "spinosaurus", "title": "Spinosaurus"}) == "nature"
    ideas = json.loads((variety.config.TOPICS_DIR / "ideas.json").read_text(encoding="utf-8"))["ideas"]
    for idea in ideas:
        if about := variety.FIELDS.get(idea.get("field")):
            assert variety.category({"id": topic_proposer._slugify(idea["title"]), "title": idea["title"]}) == about


def fine(said):
    return (all(a != b for a, b in zip(said, said[1:], strict=False)),
            all(len(set(said[i:i + 5])) >= 3 for i in range(len(said) - 4)))


def test_ten_places_in_a_row_become_a_mix():
    places = [t for t in BANK if variety.category(t) == "places"][:10]
    others = [t for t in BANK if variety.category(t) != "places"][:14]
    out = variety.mix(places + others)
    assert fine([variety.category(t) for t in out]) == (True, True)
    assert sorted(t["id"] for t in out) == sorted(t["id"] for t in places + others)
    for about in variety.CATEGORIES:   # inside one category the order stands
        assert [t["id"] for t in out if variety.category(t) == about] == [
            t["id"] for t in places + others if variety.category(t) == about]


def test_the_mix_holds_for_any_queue_that_allows_it():
    dice = random.Random(104)
    for _ in range(300):
        most = dice.randint(3, 6)
        said = [c for c in variety.CATEGORIES[:dice.randint(4, 8)] for _ in range(dice.randint(2, most))]
        dice.shuffle(said)
        before = tuple(dice.choices(variety.CATEGORIES, k=dice.randint(0, 1)))
        out = [t["category"] for t in variety.mix([{"category": c} for c in said], before)]
        if 2 * max(map(said.count, said)) <= len(said):
            assert fine([*before, *out]) == (True, True), (said, before)


def queue(*about, front=()):
    return [{"id": f"{i}_{c}", "category": c, "priority": int(i in front)} for i, c in enumerate(about)]


def test_the_queue_s_order_mixes_from_the_last_episodes_on_and_your_front_wins():
    topics = queue("places", "places", "art", "places", "nature", "places", "places", front=(5, 6))
    states = {t["id"]: ti.Intake(ti.IN if t["id"] != "4_nature" else ti.SHORT) for t in topics}
    said = [t["id"] for t in ti.in_order(topics, states)]
    assert said[:2] == ["5_places", "6_places"]                # yours first, though two of one kind
    assert said[2:] == ["2_art", "0_places", "1_places", "3_places", "4_nature"]   # what is not ready stays behind
    for t in topics:
        t["priority"], t[variety.BEFORE] = 0, ("nature", "art")
    assert ti.in_order(topics, states)[0]["category"] == "places"


def test_the_database_says_what_was_made_before(db):
    first, second = [t["id"] for t in db.ranked_topics()][:2]
    for i, tid in enumerate((first, second)):
        db.create_run(f"run_{i}", tid)
        db.update_run(f"run_{i}", "pending_approval" if i else "failed")
    ranked = db.ranked_topics()
    assert {t[variety.BEFORE] for t in ranked} == {(variety.category(db.get_topic_by_id(second)),)}
    from src.checkpoints import topic_inputs
    assert variety.BEFORE not in topic_inputs(ranked[0])   # no script is written again for it


def test_a_topic_from_an_idea_keeps_its_field():
    record = {"slug": "spinosaurus", "title": "Spinosaurus", "sub_theme": "", "hook": "What did it eat?",
              "location": {"name": "Kem Kem", "city": "", "region": "", "country": "Morocco"}, "key_facts": [],
              "hashtags": [], "image_queries": ["Spinosaurus"], "image_keywords": ["spinosaurus"],
              "why_it_works": "It swam.",
              "sources": [], "region_group": "North Africa", "sensitivity": [], "field": "fossils"}
    from src.topic_policy import EDITORIAL_KEYS
    assert topic_proposer.bank_topic(record)["category"] == "nature" and "category" in EDITORIAL_KEYS
