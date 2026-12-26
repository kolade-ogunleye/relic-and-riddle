"""rc97: the Ideas page took 10 to 14 seconds, Home and Queue 2 to 4, Pictures 3 to 6 (development, 26 December 2026).
What is kept between two taps is kept for what it depends on (a file's time, the very words), never for a time: a change
shows at once, and every page says what it said before."""
import difflib
import json
import random
from collections import Counter

import pytest

from src import control, host_state, ideas, topic_intake, topic_proposer
from src import topic_subject as ts
from src.credits import load_credits, save_credits
from tests.test_rc92_gate import A, B, C
from tests.test_rc92_gate import world as world
from tests.test_rc92_replies import _navigator
from tests.test_rc92_replies import rig as rig
from tests.test_ui01e_review_panel import clean_chat as clean_chat

SHIPPED = list(ideas.catalogue())


def _queue(world):
    return control.make_command_handler(world.db, lambda: None, lambda *a, **k: "", assets_dir=world.assets)


# ------------------------------------------------------------------ the same answers as before
def _ranked_before(found, share):
    total = sum(share.values()) or 1

    def region(i):
        return str(i.get("region") or i.get("region_group") or "")

    def worth(i, last):
        repeats = sum((x.get("field") == i.get("field")) + (region(x) == region(i)) for x in last)
        return float(i.get("score", ideas.UNSCORED) - ideas.REGION_WEIGHT * share[region(i)] / total
                     - ideas.REPEAT_WEIGHT * repeats - (1000 if i.get("sensitive") or i.get("sensitivity") else 0))
    out, rest = [], sorted(found, key=lambda i: str(i["title"]))
    while rest:
        best = max(rest, key=lambda i: (worth(i, out[-3:]), i.get("photos", 0)))
        rest.remove(best)
        out.append(best)
    return out


@pytest.mark.parametrize("seed", range(4))
def test_the_ideas_stand_in_the_same_order(seed):
    dice = random.Random(seed)
    found = dice.sample(SHIPPED, 120)
    share = Counter({i.get("region", ""): dice.randrange(9) for i in found[:20]})
    assert [i["title"] for i in ideas.ranked(found, share)] == [i["title"] for i in _ranked_before(found, share)]


def test_titles_repeat_one_another_as_before():
    def before(title, other):
        new, old = topic_proposer._key_words(title), topic_proposer._key_words(other)
        shared = new & old
        return (len(shared) >= 2 and len(shared) / min(len(new), len(old)) >= 0.5) or (
            difflib.SequenceMatcher(None, title.lower(), other.lower()).ratio() >= 0.75)
    titles = [i["title"] for i in random.Random(1).sample(SHIPPED, 45)] + [
        "Tutankhamun's Dagger", "Tutankhamuns Daggers", "Čatalhöyük", "Çatalhöyük", "", "aaaa", "aaab", "Ä", "ä"]
    for title in titles:
        for other in titles:
            assert (topic_proposer.near_duplicate(title, [other]) is not None) == before(title, other), (title, other)


# ------------------------------------------------------------------ a change shows at once
def test_a_topic_that_joins_or_leaves_takes_and_gives_back_its_idea_with_one_comparison(world, monkeypatch):
    bank = []
    monkeypatch.setattr(ideas, "bank_topics", lambda: bank)
    first = ideas.left(world.db)
    asked = []
    real = topic_proposer.near_duplicate
    monkeypatch.setattr(topic_proposer, "near_duplicate", lambda t, others: asked.append(t) or real(t, others))
    gone = first[0]["title"]
    bank.append({"id": "x", "title": gone})
    assert gone not in [i["title"] for i in ideas.left(world.db)]
    assert 0 < len(asked) <= len(SHIPPED)                      # the new title against the list, nothing else again
    asked.clear()
    bank.clear()
    assert ideas.left(world.db) == first and not asked


def test_an_idea_of_a_search_is_compared_with_the_shipped_ones(monkeypatch):
    title = SHIPPED[0]["title"]
    found = [{"title": title, "score": 60}, {"title": title + "s", "score": 50}]
    assert [i["title"] for i in ideas.without_twins(found, [])] == [title]
    assert [i["title"] for i in ideas.without_twins(found[1:], [])] == [title + "s"]


def test_a_picture_switched_off_shows_on_every_page_at_once(world):
    world.pictures(A, 9)
    world.facts(A)
    handler = _queue(world)
    assert "9 in use" in handler("cimages", "all")[0] and "1 topic is ready" in str(handler("qrefresh", ""))
    assert "9 in use" in handler("cimages", "all")[0]          # from what is kept
    folder = world.assets / A
    record = load_credits(folder)
    save_credits(folder, {**record, "images": record["images"][1:]})
    assert "8 of 9" in handler("cimages", "all")[0]
    assert "No topic is ready" in str(handler("qrefresh", "")) and "pictures 8 of 9" in str(handler("qrefresh", ""))
    save_credits(folder, record)
    assert "9 in use" in handler("cimages", "all")[0] and "1 topic is ready" in str(handler("qrefresh", ""))
    (folder / record["images"][0]["file"]).unlink()            # its file alone went: the record is as it was
    assert "9 in use" not in handler("cimages", "all")[0]


def test_a_fact_that_goes_shows_at_once(world):
    world.pictures(A)
    world.facts(A)
    assert world.state(A).ready and world.state(A).ready
    world.facts(A, 5)
    assert world.state(A).kind == topic_intake.FACTS
    world.facts(A)
    assert world.state(A).ready


def test_what_is_kept_of_a_sheet_is_nobodys_to_change():
    topic = {"id": "x", "title": "The Lycurgus Cup"}
    sheet = {"facts": [{"id": "F1", "statement": "The Lycurgus Cup is glass.", "evidence": []},
                       {"id": "F2", "statement": "Rome fell.", "evidence": []}], "sources": []}
    first = ts.sheet_relevance(sheet, topic)
    assert first == ts._judged_sheet(sheet, topic) and first["kept"][0] is sheet["facts"][0]
    first["off_subject"].append("F9")
    assert ts.sheet_relevance(sheet, topic) == ts._judged_sheet(sheet, topic)


def test_a_topic_taken_out_leaves_the_queue_page_at_once(world):
    handler = _queue(world)
    name = world.db.get_topic_by_id(B)["title"]
    assert name in handler("qrefresh", "")[0]
    handler("drop_topic", "2")
    assert f"2. {name}" not in handler("qrefresh", "")[0]


def test_this_hosts_copy_is_read_as_soon_as_it_is_there(tmp_path, monkeypatch):
    monkeypatch.setattr(host_state.config, "BASE_DIR", tmp_path)
    monkeypatch.setattr(host_state.config, "HOST_STATE_DIR", tmp_path / "data" / "host")
    file = tmp_path / "assets" / "a" / "credits.json"
    file.parent.mkdir(parents=True)
    file.write_text("1", encoding="utf-8")
    assert host_state.read_json(file) == 1
    host_state.write_json(file, 2)
    assert host_state.read_json(file) == 2 and host_state.current(file) != file


# ------------------------------------------------------------------ one look for one page
def test_a_page_looks_at_each_record_once_and_the_next_page_looks_again(world, monkeypatch):
    for topic in (A, B, C):
        world.pictures(topic)
    handler, looked = _queue(world), Counter()
    handler("qrefresh", "")
    real = host_state.current
    monkeypatch.setattr(host_state, "current", lambda p: looked.update([str(p)]) or real(p))
    monkeypatch.setattr(topic_intake, "state", lambda t, *a, **k: topic_intake.Intake(topic_intake.SHORT))
    handler("qrefresh", "")
    records = {k: n for k, n in looked.items() if k.endswith("credits.json")}
    assert len(records) == 3 and set(records.values()) == {1}
    handler("qrefresh", "")
    assert {looked[k] for k in records} == {2} and topic_intake.ONE_LOOK.get() is None


def test_ideas_says_the_sets_are_counted_and_does_not_wait_for_them(world, monkeypatch):
    monkeypatch.setattr(control, "intakes", lambda *a, **k: None)
    assert control.COUNTING_POOLS in ideas.home(world.db)[0]


# ------------------------------------------------------------------ /review
def test_review_is_reviews(rig):
    rig.say("/reviews")
    page = _navigator(rig)[1]
    rig.say("/review")
    assert _navigator(rig)[1] == page and "I don't know" not in str(page)
    rig.say("/review 1")
    shown = rig.fake.messages[_navigator(rig)[0]]
    assert "Review 1 of 1" in _navigator(rig)[1] and f"rvshow:{rig.key}" in json.dumps(shown["reply_markup"])
    rig.say("/photos 1 review")                                # that word of /photos is as it was
    assert "Reviews waiting" not in str(_navigator(rig)[1])
