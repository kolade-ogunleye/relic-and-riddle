"""Ideas (rc93): what is proven before it is offered, Add all with its Undo, Keep the queue full, and the pages. The
picture records, the sheets, the bank, the settings and the queue's own gate are real; the models, the search for
pictures and the network are stand-ins."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_r3_fixes_b import _photo_set

from src import (
    asset_pipeline as ap,
    cadence,
    config,
    control,
    fact_sheet,
    free_llm,
    gemini,
    idea_pool as pool,
    ideas,
    llm,
    notifications,
    topic_intake,
    topic_policy,
    topic_proposer as tp,
)
from src.control import make_command_handler
from src.llm import ProviderUnavailable
from src.models import ProposedLocation, Source
from src.operator_jobs import Refusal

ROOT = Path(__file__).resolve().parents[1]
LIST = json.loads((ROOT / "data/topics/ideas.json").read_text(encoding="utf-8"))["ideas"]
NAMES = ["Amber Kettle", "Brass Lantern", "Copper Whistle", "Dented Helmet", "Ebony Flute", "Fossil Drum",
         "Gilded Saddle", "Hollow Anchor", "Ivory Compass", "Jade Trumpet", "Knotted Banner", "Leaden Sundial",
         "Marble Ladder", "Nickel Bridge", "Onyx Chariot", "Painted Windmill"]
SLUG = "amber_kettle"
REAL_DEAR = cadence._too_dear
PAGES = [Source(title="s", url="https://museum.example/a"), Source(title="w", url="https://en.wikipedia.org/x")]


def _raises(error):
    def fail(*_a, **_k):
        raise error
    return fail


def _idea(name, n=1, **change):
    return {"n": n, "title": name, "opening": f"How did 40 smiths make the {name}?", "why": "Nobody expects it",
            "field": "objects", "region": "Oceania", "sensitive": [], "photos": 12, "source": "A museum",
            "state": "unchecked", "page": name, **change}


def _record(name, **change):
    return {"slug": tp._slugify(name), "title": name, "sub_theme": "Crafts",
            "hook": f"How did 40 smiths make the {name}?",
            "location": {"name": "Site", "city": "", "region": "", "country": "Fiji"}, "hashtags": ["#a"],
            "key_facts": [f"The {name} took {n} years." for n in range(10, 16)], "image_queries": [name],
            "image_keywords": [name.lower()], "why_it_works": "Nobody expects it", "region_group": "Oceania",
            "sources": [{"title": name, "url": "https://museum.example/a"},
                        {"title": name, "url": "https://uni.example/b"}],
            "answer": "By 40 hands.", "sensitivity": [], **change}


@pytest.fixture
def world(db, tmp_path, monkeypatch):
    assets, sheets, catalogue = tmp_path / "assets", tmp_path / "sheets", tmp_path / "ideas.json"
    for folder in (assets, sheets):
        folder.mkdir()
    for module in (control, ap, config):
        monkeypatch.setattr(module, "ASSETS_DIR", assets)
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", sheets)
    monkeypatch.setattr(tp, "BANK", db.topic_bank_file)
    monkeypatch.setattr(tp, "QUERIES", tmp_path / "image_queries.json")
    (tmp_path / "image_queries.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(ideas, "CATALOGUE", catalogue)
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 5.0)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(ap, "rate_limit_hold", lambda *a, **k: None)
    monkeypatch.setattr(ap, "search_rests", lambda *a, **k: False)
    monkeypatch.setattr(ap, "documentary_step_fits", lambda seconds, now=None: True)
    for clock in ("before_the_run", "before_the_night"):
        monkeypatch.setattr(pool, clock, lambda seconds, now=None: True)
    monkeypatch.setattr(cadence, "_too_dear", lambda *a, **k: "")
    monkeypatch.setattr(tp, "photo_spec", lambda record: {"queries": record["image_queries"], "keywords": ["x"]})
    w = SimpleNamespace(db=db, assets=assets, sheets=sheets, said=[], calls=[], monkeypatch=monkeypatch)

    def listed(*entries):
        catalogue.write_text(json.dumps({"ideas": list(entries)}), encoding="utf-8")
        ideas._read.cache_clear()
    w.listed = listed
    listed()

    def sheet(name, sites=("museum.example", "uni.example"), n=6):
        slug = tp._slugify(name)
        facts = [{"id": f"F{i}", "statement": f"The {name} took {10 + i} years.", "kind": "event", "hedge": "",
                  "disputed": False, "evidence": [{"url": f"https://{sites[i % len(sites)]}/{slug}", "tier": 2,
                                                   "quote": f"The {name} took {10 + i} years, probably.",
                                                   "fetch": "declared"}]} for i in range(n)]
        (sheets / f"{slug}.json").write_text(json.dumps({
            "topic_id": slug, "built_at": datetime.now(UTC).isoformat(), "rules_version": fact_sheet.RULES_VERSION,
            "facts": facts, "dropped": [], "sources": [{"title": name, "url": f"https://{s}/{slug}"} for s in sites]}),
            encoding="utf-8")
    w.sheet = sheet

    def passed(*names, stage="ready", **change):
        """Ideas that passed every check, as the night files them."""
        store = tp.pending(db)
        for name in names:
            record = _record(name, stage=stage, **change)
            sheet(name)
            _photo_set(assets / record["slug"], 9)
            seen = topic_intake.sheet_on_file(tp.bank_topic(record))
            record["proof"] = {"by": ["second"], "writers": ["first"], "weak": [], "facts": 6,
                               "sites": ["a", "b"], "pictures": 9,
                               "saw": pool._digest(seen, record)}
            store[record["slug"]] = record
        db.set_setting(tp.PENDING_KEY, json.dumps(store))
    w.passed = passed
    w.notify = lambda text, **k: w.said.append((k.get("key"), k.get("group"), text, k.get("actions")))
    w.tap = make_command_handler(db, lambda: None, lambda: "", propose_topics=lambda **k: w.calls.append(k) or "")
    w.ready = lambda: {r["title"] for r in pool.ready(db)}
    w.edit = lambda slug, **fields: db.set_setting(tp.PENDING_KEY, json.dumps(
        {k: v | (fields if k == slug else {}) for k, v in tp.pending(db).items()}))
    return w


def _data(buttons, start):
    return next((b["callback_data"] for row in buttons for b in row if b["callback_data"].startswith(start)), None)


def _press(w, buttons, start):
    command, _, args = _data(buttons, start).partition(":")
    return w.tap(command, args)


def _bank_ids(db):
    return [t["id"] for t in ideas.bank_topics() if not t["id"].endswith("_topic")]


# ------------------------------------------------------------------ the shipped list
def test_the_list_ships_only_what_a_card_needs_and_nothing_private_or_known():
    from src.script_engine import hook_problems
    bank = json.loads((ROOT / "data/topics/topic_bank.json").read_text(encoding="utf-8"))["topics"]
    offered = [i for i in LIST if i["state"] != "dropped"]
    assert len(offered) > 400 and len({i["n"] for i in LIST}) == len(LIST) == len({i["title"] for i in LIST})
    keys = {"n", "title", "opening", "why", "field", "region", "sensitive", "photos", "photos_unsure", "score",
            "source", "state", "page", "also", "categories"}
    for i in offered:
        assert set(i) <= keys and i["state"] in ideas.STATES and i["field"] in ideas.FIELDS and i["photos"] >= 9, i
        assert not hook_problems(i["opening"]) and i["opening"].endswith("?"), i["title"]
        assert not pool.title_problem(i["title"]) and len(i["why"]) <= 80, i["title"]
        assert not tp.near_duplicate(i["title"], [t["title"] for t in bank]), i["title"]
        assert set(topic_policy.care_words(i["title"], i["opening"], i["why"])) <= set(i["sensitive"]), i["title"]
        assert bool(i.get("page")) != bool(i.get("photos_unsure")), i["title"]
    assert all(set(i) == {"n", "title", "state", "why"} for i in LIST if i["state"] == "dropped")
    text = (ROOT / "data/topics/ideas.json").read_text(encoding="utf-8").lower()
    assert not [w for w in ("c:/", "c:\\", "/tmp", "/users/", "operator", "rate-limited", "timed out") if w in text]


# ------------------------------------------------------------------ each criterion alone
def _proof(w):
    return tp.pending(w.db)[SLUG]["proof"]


def _banked(w):
    w.passed("Kettle of Amber")
    tp.add_many(w.db, ["kettle_of_amber"])


@pytest.mark.parametrize("spoil", [
    lambda w: w.sheet("Amber Kettle", n=5),
    lambda w: w.sheet("Amber Kettle", sites=("en.wikipedia.org",)),
    lambda w: w.sheet("Amber Kettle", sites=("museum.example",)),
    lambda w: w.sheet("Amber Kettle", sites=("en.wikipedia.org", "www.reddit.com")),
    lambda w: w.sheet("Amber Kettle", n=7),                                              # not what the check saw
    lambda w: _photo_set(w.assets / SLUG, 8),
    lambda w: _photo_set(w.assets / SLUG, 9, unchecked=1),
    _banked,
    lambda w: w.edit(SLUG, proof={}),                                                    # no second check
    lambda w: w.edit(SLUG, proof=_proof(w) | {"by": ["first-20261001"]}),                # by the one that wrote it
    lambda w: w.edit(SLUG, proof=_proof(w) | {"writers": []}),                           # nobody knows who wrote it
    lambda w: w.edit(SLUG, proof=_proof(w) | {"weak": ["uni.example"]}),                 # a source it called weak
    lambda w: w.edit(SLUG, answer="By 40 hands, before the massacre."),
    lambda w: w.edit(SLUG, answer=""),
    lambda w: w.edit(SLUG, answer="Other words than the second check saw."),
    lambda w: w.edit(SLUG, sensitivity=["deaths"]),
    lambda w: w.edit(SLUG, doubt="Two museums differ"),
    lambda w: w.edit(SLUG, hook="The Amber Kettle is a very old kettle."),
    lambda w: w.edit(SLUG, title="Amber Kettle, and what became of it in the long years after the war"),
    lambda w: w.edit(SLUG, stage="short"),
    lambda w: w.edit(SLUG, stage=None),
    lambda w: ideas.decide(w.db, "Amber Kettle", ideas.NOT_FOR_US),
    lambda w: w.listed({"n": 1, "title": "The Amber Kettle", "state": "dropped", "why": "x"}),
])
def test_each_criterion_alone_keeps_an_idea_out_of_add_all_and_of_auto_fill(world, spoil):
    world.passed("Amber Kettle", "Brass Lantern")
    assert world.ready() == {"Amber Kettle", "Brass Lantern"}
    spoil(world)
    assert world.ready() == {"Brass Lantern"}
    pool.set_auto(world.db, True)
    pool.fill(world.db, world.notify)
    assert "brass_lantern" in _bank_ids(world.db) and SLUG not in _bank_ids(world.db)
    record = tp.pending(world.db)[SLUG]                      # and out of every other way in
    for way in (lambda: tp.add(world.db, SLUG), lambda: tp.add_many(world.db, [SLUG])):
        with pytest.raises(ValueError, match="Nothing was added"):
            way()
    assert not pool.add_one(world.db, SLUG)
    for button in ("ptadd", "tadd"):
        world.tap(button, f"0:{SLUG}" if button == "ptadd" else SLUG)
    if record["stage"] == "decide" or pool.gate(world.db, record, tuple(pool.open_questions(record))):
        world.tap("ptadd", f"{pool.question_mark(record)}:{SLUG}")
    assert SLUG not in _bank_ids(world.db)


def test_wikipedia_may_be_one_of_the_two_sources(world):
    world.passed("Amber Kettle")
    world.sheet("Amber Kettle", sites=("en.wikipedia.org", "museum.example"))
    assert pool.facts_problem(topic_intake.sheet_on_file(tp.bank_topic(_record("Amber Kettle")))) == ""


# ------------------------------------------------------------------ Add all, Undo, two taps
def test_add_all_puts_every_passed_idea_in_the_queue_ready_and_undo_takes_them_back(world):
    world.passed(*NAMES[:3])
    text, buttons = world.tap("cideas", "")
    assert "<b>3 ideas passed every check</b>" in text and buttons[0][0]["text"] == "➕ Add all 3"
    said, after = _press(world, buttons, "v2.ideaall:")
    assert "Added 3 topics" in said and len(_bank_ids(world.db)) == 3 and not world.ready()
    assert all(topic_intake.state(world.db.get_topic_by_id(i)).ready for i in _bank_ids(world.db))
    assert "passed every check, added in Telegram" in str(world.db.get_topic_by_id(SLUG)["added"])
    assert after[0][0]["text"].startswith("↩️ Undo · until ")
    said, _ = _press(world, after, "v2.ideaundo:")
    assert "3 topics are out of the queue again" in said and not _bank_ids(world.db)
    assert world.db.get_topic_by_id(SLUG) is None and world.ready() == set(NAMES[:3])
    world.db._seed_topics_from_json()
    assert world.db.get_topic_by_id(SLUG) is None   # and a restart does not bring them back


def test_a_second_tap_on_add_adds_nothing_more(world):
    world.passed(*NAMES[:14])
    _, buttons = world.tap("cideas", "")
    best = _data(buttons, "v2.ideabest:").partition(":")[2]
    said = [world.tap("v2.ideabest", best)[0] for _ in range(2)]
    assert len(_bank_ids(world.db)) == 10 and all("Added 10 topics" in s for s in said)


def test_two_taps_at_once_add_each_idea_once(world):
    world.passed(*NAMES[:4])
    offered, got = pool.token(pool.ready(world.db)), []
    threads = [threading.Thread(target=lambda: got.append(pool.add_ready(world.db, offered))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(len(g or []) for g in got) == [0, 4]
    assert len(_bank_ids(world.db)) == len(set(_bank_ids(world.db))) == 4


def test_a_list_that_changed_since_the_button_was_drawn_adds_nothing(world):
    world.passed(*NAMES[:2])
    _, buttons = world.tap("cideas", "")
    world.passed(NAMES[2])
    said, _ = _press(world, buttons, "v2.ideaall:")
    assert "The list has changed since. Nothing was added." in said and not _bank_ids(world.db)


def test_undo_leaves_a_topic_that_was_touched_and_says_so(world):
    world.passed(*NAMES[:4])
    pool.add_ready(world.db, pool.token(pool.ready(world.db)))
    name = pool.additions(world.db)[-1]["token"]
    world.db.bump_topic(SLUG)
    world.db.create_run("r1", "brass_lantern")
    world.db.record_topic_status("copper_whistle", "in_production")
    assert pool.undo(world.db, name) == (1, 3)
    assert set(_bank_ids(world.db)) == {SLUG, "brass_lantern", "copper_whistle"}


def test_undo_ends_after_ten_minutes(world):
    world.passed("Amber Kettle")
    pool.add_ready(world.db, pool.token(pool.ready(world.db)))
    name, later = pool.additions(world.db)[-1]["token"], datetime.now(UTC) + timedelta(minutes=11)
    assert pool.undo(world.db, name, later) is None and _bank_ids(world.db) == [SLUG]
    assert "Too late to undo" in world.tap("v2.ideaundo", "gone")[0]


def test_a_stop_in_the_middle_of_add_all_leaves_a_whole_addition_that_can_be_undone(world):
    """The process ends after the bank was written, before the database and the waiting list were."""
    from src import topic_store
    world.passed(*NAMES[:3])
    commit = topic_store.commit

    def stop(*a):
        commit(*a)
        raise KeyboardInterrupt
    world.monkeypatch.setattr(topic_store, "commit", stop)
    with pytest.raises(KeyboardInterrupt):
        pool.add_ready(world.db, pool.token(pool.ready(world.db)))
    world.monkeypatch.setattr(topic_store, "commit", commit)
    world.db._seed_topics_from_json()                       # the next start
    assert len(_bank_ids(world.db)) == 3 and not world.ready()
    assert pool.undo(world.db, pool.additions(world.db)[-1]["token"]) == (3, 0) and len(world.ready()) == 3


# ------------------------------------------------------------------ the list
def test_the_list_shows_ten_a_page_and_a_number_leaves_one_out_of_add_all(world):
    world.passed(*NAMES[:12])
    text, buttons = world.tap("v2.idealist", "0")
    assert "12 to add · page 1 of 2" in text and text.count("How did 40 smiths") == 10
    args = _data(buttons, "v2.idealeave:").removeprefix("v2.idealeave:")
    for _ in range(2):                                      # a second tap changes nothing back
        text, buttons = world.tap("v2.idealeave", args)
    assert "11 to add · 1 left out" in text and "<s>" in text and len(world.ready()) == 11
    assert "1 more you left out" in world.tap("cideas", "")[0]
    pool.set_auto(world.db, True)
    pool.fill(world.db, world.notify)
    assert len(_bank_ids(world.db)) == 10 and len(world.ready()) == 1     # never the one left out
    world.tap("v2.idealeave", args[:-1] + "0")
    assert len(world.ready()) == 2


# ------------------------------------------------------------------ Keep the queue full
def test_keep_the_queue_full_is_off_until_you_turn_it_on(world):
    world.passed(*NAMES[:3])
    assert pool.fill(world.db, world.notify) == [] and not _bank_ids(world.db)
    _, buttons = world.tap("cideas", "")
    assert buttons[-2][0]["text"] == "🔁 Keep the queue full: Off"
    for _ in range(2):                                      # the button says which way, so two taps leave it on
        _press(world, buttons, "v2.ideafill:")
    assert pool.auto(world.db)
    assert pool.fill(world.db, world.notify) and len(_bank_ids(world.db)) == 3
    key, _, text, actions = world.said[-1]
    assert key.startswith("ideas-added:") and "Added 3 topics</b>: " in text and "Amber Kettle" in text
    assert actions[0]["callback_data"].startswith("v2.ideaundo:")
    from src.message_table import NOTED, find
    assert find(key).where == NOTED                         # one line in What happened: no ring


def test_keep_the_queue_full_never_adds_more_than_ten_a_day_nor_past_its_mark(world):
    now = datetime(2026, 12, 28, 18, tzinfo=UTC)
    pool.set_auto(world.db, True)
    world.passed(*NAMES)
    assert len(pool.fill(world.db, world.notify, now)) == 10
    assert pool.fill(world.db, world.notify, now) == []                                      # the same day
    assert len(pool.fill(world.db, world.notify, now + timedelta(days=1))) == 4   # 14 are ready then: enough
    assert pool.fill(world.db, world.notify, now + timedelta(days=2)) == []
    world.monkeypatch.setattr(cadence, "two", lambda db: True)                               # two a day: up to 30
    assert len(pool.fill(world.db, world.notify, now + timedelta(days=3))) == 2


def test_a_stop_in_the_middle_of_a_fill_never_lets_more_in_that_day(world):
    now = datetime(2026, 12, 28, 18, tzinfo=UTC)
    pool.set_auto(world.db, True)
    world.passed(*NAMES)
    add_many = tp.add_many
    world.monkeypatch.setattr(tp, "add_many", _raises(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        pool.fill(world.db, world.notify, now)
    world.monkeypatch.setattr(tp, "add_many", add_many)
    assert pool.fill(world.db, world.notify, now) == []


def test_the_line_in_what_happened_offers_undo_while_it_can(world):
    pool.set_auto(world.db, True)
    world.passed("Amber Kettle")
    pool.fill(world.db, world.notify)
    key, _, _, actions = world.said[-1]
    notifications.post(world.db, notifications.INFO, key, "Added 1 topic", actions=actions)
    item = notifications.recent(world.db, limit=1)[0]
    _, buttons = control._what_happened(world.db, item)
    assert "1 topic is out of the queue again" in _press(world, buttons, "v2.ideaundo:")[0]
    assert not _data(control._what_happened(world.db, item)[1], "v2.ideaundo:")


# ------------------------------------------------------------------ proving one
@pytest.fixture
def prover(world):
    """The steps' outside: the look-up, the research, the second model and the picture search."""
    w = world
    w.paid = []
    w.monkeypatch.setattr(tp, "look_up", lambda idea: w.paid.append("look") or llm.note_served("writer") or _record(
        idea["title"]))
    w.facts_found, w.sites = 6, ("museum.example", "uni.example")

    def build(topic, least=6, **_k):
        w.paid.append("facts")
        llm.note_served("writer")
        if w.facts_found < least:
            raise fact_sheet.FactStarvedTopicError("few")
        w.sheet(topic["title"], w.sites, w.facts_found)
    w.monkeypatch.setattr(fact_sheet, "build", build)
    w.monkeypatch.setattr(fact_sheet, "research_hold", lambda: None)
    w.verdicts = []

    def second(_record, sheet, _news, _writers=()):
        w.paid.append("check")
        change = w.verdicts.pop(0) if w.verdicts else {}
        good = {"in_source": True, "too_certain": False, "correction": ""}
        facts = [pool.FactVerdict(id=f["id"], **(good | change.get("facts", {}).get(f["id"], {})))
                 for f in sheet["facts"]]
        whole = {"answers": True, "answer_correction": "", "question_correction": "", "contradicted": "",
                 "missing": "", "weak_sites": [], "title_fits": True, "sensitivity": [], "doubt": ""} | change
        return pool.IdeaVerdict(**(whole | {"facts": facts})), "news", ["second-model"]
    w.monkeypatch.setattr(pool, "_ask_second", second)
    w.found = 9

    def ensure_pool(topic, assets_dir=None, beats=None, refresh=False, documentary=False):
        ap._fetch_rate_limited.set(False)   # the real entry point starts a new search, even on the same thread
        w.paid.append("pictures")
        _photo_set(w.assets / topic["id"], w.found)
        return w.found >= 9
    w.monkeypatch.setattr(ap, "ensure_pool", ensure_pool)
    pool.set_auto(w.db, True)                                # the nights work only then
    w.fill = pool.fill
    w.monkeypatch.setattr(pool, "fill", lambda *a, **k: [])   # what is ready stays to be looked at
    return w


def test_an_idea_that_passes_every_step_is_ready_and_nothing_is_in_the_bank(prover):
    assert pool.prove(prover.db, _idea("Amber Kettle", score=70)) == ("ready", "")
    assert prover.paid == ["pictures", "look", "facts", "check"] and prover.ready() == {"Amber Kettle"}   # cheap first
    record = tp.pending(prover.db)[SLUG]
    assert record["proof"]["by"] == ["second-model"] and record["proof"]["writers"] == ["writer"]
    assert record["region_group"] == "Oceania" and record["score"] == 70
    assert not _bank_ids(prover.db) and not pool.proving(prover.db)


def test_a_restart_goes_on_at_the_step_it_stopped_and_pays_for_nothing_twice(prover):
    second = pool._ask_second
    prover.monkeypatch.setattr(pool, "_ask_second", _raises(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        pool.prove(prover.db, _idea("Amber Kettle"))
    assert prover.paid == ["pictures", "look", "facts"] and pool.proving(prover.db)[SLUG]["step"] == "check"
    prover.monkeypatch.setattr(pool, "_ask_second", second)
    assert pool.prove(prover.db, pool.candidates(prover.db)[0])[0] == "ready"
    assert prover.paid == ["pictures", "look", "facts", "check"]


def test_a_fault_the_second_check_can_mend_is_mended_and_checked_once_more(prover):
    mended = "The Amber Kettle probably took 10 years."
    prover.verdicts = [{"facts": {"F0": {"too_certain": True, "correction": mended}},
                        "answer_correction": "Probably by 40 hands."}, {}]
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "ready"
    record = tp.pending(prover.db)[SLUG]
    assert prover.paid.count("check") == 2 and record["proof"]["corrected"]
    assert record["answer"] == "Probably by 40 hands." and record["key_facts"][0] == mended
    fact = topic_intake.sheet_on_file(tp.bank_topic(record))["facts"][0]
    assert fact["disputed"] and fact["hedge"] == mended      # the writer reads the same words


def test_a_correction_never_brings_a_number_its_quotes_lack(prover):
    prover.facts_found = 7
    prover.verdicts = [{"facts": {"F0": {"in_source": False, "correction": "The Amber Kettle took 99 years."}}}, {}]
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "ready"
    facts = topic_intake.sheet_on_file(tp.bank_topic(tp.pending(prover.db)[SLUG]))["facts"]
    assert [f["id"] for f in facts] == ["F1", "F2", "F3", "F4", "F5", "F6"] and "99" not in json.dumps(facts)


@pytest.mark.parametrize("fault", [{"answers": False}, {"contradicted": "A 2025 study, https://x.example"},
                                   {"title_fits": False}, {"facts": {"F1": {"too_certain": True}}}])
def test_a_second_fault_drops_the_idea_with_its_reason_and_it_is_not_offered_again(prover, fault):
    prover.facts_found = 8
    prover.verdicts = [fault, {"facts": {"F2": {"in_source": False}}} if "facts" in fault else fault]
    prover.listed(_idea("Amber Kettle"))
    outcome, why = pool.prove(prover.db, _idea("Amber Kettle"))
    assert outcome == "dropped" and why.startswith("The second check still found: ")
    assert not prover.ready() and ideas.left(prover.db) == []
    assert "Not proven" in ideas.decided(prover.db)["Amber Kettle"]["why"]
    assert SLUG not in json.loads(tp.QUERIES.read_text(encoding="utf-8"))


@pytest.mark.parametrize("said", ["uni.example", "https://www.uni.example/x", "uni.example/amber", "UNI", "example"])
def test_a_site_the_second_check_calls_weak_does_not_count_however_it_is_written(prover, said):
    prover.verdicts = [{"weak_sites": [said]}]
    outcome, why = pool.prove(prover.db, _idea("Amber Kettle"))
    assert outcome == "dropped" and "After the second check" in why


@pytest.mark.parametrize("change", [{"doubt": "Two museums give two makers."}, {"sensitivity": ["deaths"]}])
def test_a_doubt_and_a_sensitive_idea_wait_for_your_word_and_only_there(prover, change):
    prover.verdicts = [change]
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "decide" and not prover.ready()
    text, buttons = prover.tap("cideas", "")
    assert "1 waits for your word: sensitive, or in doubt" in text and _data(buttons, "cprop:")
    text, buttons = prover.tap("cprop", "")
    assert "Your word is needed" in text and "6 facts from 2 sites" in text
    said, _ = _press(prover, buttons, "ptadd:")
    assert "Added <b>Amber Kettle</b>" in said and "Nothing waits for your word" in said
    assert _bank_ids(prover.db) == [SLUG] and "Nothing waits" in prover.tap("ptadd", f"0:{SLUG}")[0]
    assert "but one you decided" in str(prover.db.get_topic_by_id(SLUG)["added"])


@pytest.mark.parametrize("facts", [4, 5])
def test_four_or_five_facts_wait_for_the_short_reel(prover, facts):
    prover.facts_found = facts
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "short" and not prover.ready()
    assert "1 waits for the short Reel: 4 or 5 proven facts" in prover.tap("cideas", "")[0]
    assert prover.fill(prover.db, prover.notify) == []


def test_three_facts_and_wikipedia_alone_are_dropped(prover):
    prover.facts_found = 3
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "dropped"
    prover.facts_found, prover.sites = 6, ("en.wikipedia.org",)
    assert pool.prove(prover.db, _idea("Brass Lantern")) == ("dropped", "Wikipedia is its only source.")


@pytest.mark.parametrize("found", [0, 5])
def test_paused_picture_requests_do_not_put_an_idea_aside(prover, found):
    from src import commons_pause

    w = prover
    w.found = found
    idea = _idea("Amber Kettle")
    w.listed(idea)
    commons_pause.switch(w.db, True)
    for _ in range(3):
        result, why = pool.prove(w.db, idea)
        assert result == "later" and "pause" in why.lower()
        assert not pool.resting(pool.proving(w.db)[SLUG])
    assert not w.paid
    commons_pause.switch(w.db, False)
    w.found = 9
    assert pool.prove(w.db, pool.candidates(w.db)[0])[0] == "ready"


def test_too_few_pictures_rest_ninety_days_or_until_a_new_source_then_only_they_are_looked_for(prover):
    prover.found = 5
    idea = _idea("Amber Kettle")
    prover.listed(idea)
    assert pool.prove(prover.db, idea)[0] == "aside" and pool.candidates(prover.db) == []
    work = pool.proving(prover.db)[SLUG]
    assert pool.resting(work) and not pool.resting(work, datetime.now(UTC) + timedelta(days=91))
    prover.monkeypatch.setattr(pool, "_sources", lambda: ["commons", "met", "new"])
    assert not pool.resting(work) and len(pool.candidates(prover.db)) == 1
    assert prover.paid == ["pictures"]                        # nothing was paid for its text
    prover.found = 9
    assert pool.prove(prover.db, pool.candidates(prover.db)[0])[0] == "ready"


@pytest.mark.parametrize("error", [
    ProviderUnavailable("busy"), gemini.RequestTimedOut("slow"), gemini.ConnectionDropped("x"), gemini.EmptyReply("x"),
    gemini.QuotaExhausted("used up"), tp.NotChecked("the search named no pages"), TypeError("x"),
    fact_sheet.ResearchHeld(datetime.now(UTC))])
def test_no_answer_is_no_verdict_the_idea_rests_and_is_asked_again(prover, error):
    build = fact_sheet.build
    prover.listed(_idea("Amber Kettle"))
    prover.monkeypatch.setattr(fact_sheet, "build", _raises(error))
    for _ in range(3):
        assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "later"
    work = pool.proving(prover.db)[SLUG]
    assert not ideas.decided(prover.db) and not prover.ready() and work["step"] == "facts"
    assert not pool.resting(work, datetime.now(UTC) + timedelta(days=8))
    prover.monkeypatch.setattr(fact_sheet, "build", build)
    prover.monkeypatch.setattr(pool, "resting", lambda work, now=None: False)
    assert pool.prove(prover.db, pool.candidates(prover.db)[0])[0] == "ready"


def test_a_spent_cap_ends_the_night_and_keeps_the_idea(prover):
    prover.monkeypatch.setattr(fact_sheet, "build", _raises(Refusal("The $5 cap is reached.")))
    with pytest.raises(Refusal):
        pool.prove(prover.db, _idea("Amber Kettle"))
    assert pool.proving(prover.db)[SLUG]["step"] == "facts" and pool.proving(prover.db)[SLUG]["tries"] == 0


# ------------------------------------------------------------------ the second model
def _silent(**change):
    return pool.IdeaVerdict(**({"facts": [], "answers": True, "answer_correction": "", "question_correction": "",
                                "missing": "", "contradicted": "", "weak_sites": [], "title_fits": True,
                                "sensitivity": [], "doubt": ""} | change))


def test_the_second_check_never_runs_on_the_model_that_writes(monkeypatch):
    """While another one can be asked; where none can: tests/test_rc102_ledger_review.py."""
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    for same in ("a", "b", ""):
        monkeypatch.setattr(config, "FREE_CHECKER_MODEL", same)
        assert pool.second_models(["a", "b"]) == []
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "c")
    assert pool.second_models(["a", "b"]) == [("gemini", ["c"])]


def test_the_second_check_reads_the_quotes_and_searches_with_its_own_model(world, monkeypatch):
    asked = []
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "checker")
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 0.0)
    monkeypatch.setattr(gemini, "research", lambda s, p, model="": asked.append((model, p)) or ("a 2025 paper", PAGES))

    def structured(_system, prompt, _schema, role="writer", **_k):
        asked.append((role, prompt))
        llm.note_served("checker")
        return _silent()
    monkeypatch.setattr(free_llm, "structured", structured)
    world.sheet("Amber Kettle")
    record = _record("Amber Kettle")
    sheet = topic_intake.sheet_on_file(tp.bank_topic(record))
    verdict, news, model = pool._ask_second(record, sheet, None)
    assert [a[0] for a in asked] == ["checker", "checker"] and (news, model) == ("a 2025 paper", ["checker"])
    assert "The Amber Kettle took 10 years, probably." in asked[1][1] and "a 2025 paper" in asked[1][1]
    assert len(pool._faults(record, sheet, verdict)) == 6            # a fact it did not judge is a fault


# ------------------------------------------------------------------ the night
def test_the_night_proves_the_best_first_and_stops_with_its_share_or_when_enough_wait(prover):
    fields = [*ideas.FIELDS, "art"]
    prover.listed(*[_idea(name, n, score=40 + 4 * n, field=fields[n], region=f"R{n}")
                    for n, name in enumerate(NAMES)])
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    pool.evening(prover.db)
    pool.night(prover.db, prover.notify)                      # both parts share one night's goal
    assert prover.ready() == set(NAMES[-3:])
    prover.monkeypatch.setattr(cadence, "ready_topics", lambda db: (40, 0))     # enough is ready: one a night
    prover.db.set_setting(pool.TONIGHT_KEY, "")
    pool.night(prover.db, prover.notify)
    assert len(prover.ready()) == 4
    prover.monkeypatch.setattr(pool, "POOL_FULL", 4)
    prover.db.set_setting(pool.TONIGHT_KEY, "")
    pool.night(prover.db, prover.notify)
    assert len(prover.ready()) == 4


def test_the_night_looks_at_twelve_at_most(prover):
    prover.listed(*[_idea(name, n) for n, name in enumerate(NAMES)])
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    prover.facts_found = 2
    pool.night(prover.db, prover.notify)
    assert prover.paid.count("pictures") == pool.NIGHT_IDEAS == 12


@pytest.mark.parametrize("stop, words", [
    (lambda m: m.setattr(cadence, "_too_dear", lambda *a: "the billed AI cap is nearly spent"), "cap is nearly spent"),
    (lambda m: m.setattr(cadence, "_too_dear", lambda *a: None), "could not be read"),
    (lambda m: m.setattr(ap, "rate_limit_hold", lambda *a: datetime.now(UTC)), "Wikimedia asked for a pause"),
    (lambda m: m.setattr(ap, "documentary_step_fits", lambda *a: False), "the time was up"),
    (lambda m: m.setattr(tp, "look_up", _raises(Refusal("The $5 cap is reached."))), "The $5 cap is reached")])
def test_the_night_stops_for_money_time_and_wikimedia_and_the_page_says_why(prover, stop, words):
    prover.listed(*[_idea(name, n) for n, name in enumerate(NAMES[:3])])
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    stop(prover.monkeypatch)
    pool.night(prover.db, prover.notify)
    assert "facts" not in prover.paid and not prover.ready()
    text = prover.tap("cideas", "")[0]
    assert "The last check stopped" in text and words in text


def test_a_fault_in_the_night_never_leaves_it(prover):
    prover.monkeypatch.setattr(pool, "_prove_some", _raises(ZeroDivisionError()))
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    pool.night(prover.db, prover.notify)
    assert "stopped with a fault" in prover.tap("cideas", "")[0]


def test_the_cost_is_measured_and_shown_once(prover):
    look = tp.look_up

    def paid(idea):
        prover.db.record_llm_usage("m", 1, 1, 0, 0.4, task="paid-fallback:heavy")
        return look(idea)
    prover.monkeypatch.setattr(tp, "look_up", paid)
    assert "about $" in pool.cost_line(prover.db)
    pool.prove(prover.db, _idea("Amber Kettle"))
    pool.prove(prover.db, _idea("Brass Lantern"))
    text = prover.tap("cideas", "")[0]
    assert "$0.40 per proven idea · $0.80 of $10 this month" in text and text.count("$0.40") == 1


def test_an_estimate_doubles_with_the_price_on_1_january(monkeypatch):
    monkeypatch.setattr(free_llm, "_today", lambda: datetime(2026, 12, 31).date())
    assert ideas.price() == "about $0.50"
    monkeypatch.setattr(free_llm, "_today", lambda: datetime(2027, 1, 1).date())
    assert ideas.price() == "about $1.00"


# ------------------------------------------------------------------ the stock
def test_the_stock_line_uses_the_real_pass_rate_and_the_reels_a_day(world):
    world.listed(*[_idea(hashlib.md5(str(n).encode()).hexdigest()[:20], n) for n in range(140)])
    assert "140 ideas left to check · enough for about 5 weeks" in world.tap("cideas", "")[0]    # 1 in 4, one a day
    pool._count(world.db, judged=40, passed=20)
    assert pool.weeks_left(world.db) == 10
    world.monkeypatch.setattr(cadence, "two", lambda db: True)
    assert pool.weeks_left(world.db) == 5


def test_a_low_list_is_searched_for_once_a_night_in_the_field_with_the_fewest(prover):
    asked, fields = [], [f for f in ideas.FIELDS if f != "fossils"] + ["art", "art"]
    prover.listed(*[_idea(name, n, field=fields[n]) for n, name in enumerate(NAMES)])
    prover.monkeypatch.setattr(tp, "propose", lambda db, n, field: asked.append((n, field)) or [])
    pool.night(prover.db, prover.notify)
    assert asked == [(pool.REFILL, "fossils")]
    needs = [s for s in prover.said if s[0] == pool.LOW]
    assert len(needs) == 1 and needs[0][1] == "needs" and "Ideas run low" in needs[0][2]


def test_a_full_list_is_not_searched_for_and_not_warned_of(prover):
    prover.monkeypatch.setattr(tp, "propose", _raises(AssertionError("no search was needed")))
    prover.monkeypatch.setattr(pool, "left_to_check", lambda db: 400)
    pool.night(prover.db, prover.notify)
    assert prover.said == [] and not prover.db.get_setting(pool.PAUSED_KEY)


def test_a_limit_of_zero_searches_nothing_and_the_page_says_so(prover):
    prover.monkeypatch.setattr(tp, "propose", _raises(AssertionError("nobody can pay for it")))
    prover.monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 0.0)
    prover.monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    pool.night(prover.db, prover.notify)
    assert prover.said == [] and "switched off" in prover.tap("cideas", "")[0]


def test_what_a_search_finds_is_proven_like_the_rest_before_it_is_offered(prover):
    prover.db.set_setting(tp.PENDING_KEY, json.dumps({"kettle_x": _record("Amber Kettle", slug="kettle_x")}))
    assert not prover.ready() and pool.undecided(prover.db) == {}
    with pytest.raises(ValueError, match="not checked yet"):
        tp.add(prover.db, "kettle_x")                       # as `main.py topic add` does
    assert "not checked yet" in prover.tap("ptadd", "0:kettle_x")[0]        # an earlier release's card
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    pool.night(prover.db, prover.notify)
    assert prover.ready() == {"Amber Kettle"} and list(tp.pending(prover.db)) == [SLUG]


# ------------------------------------------------------------------ the search and the look-up
def _found(name, **change):
    fields = _record(name) | {"location": ProposedLocation(name="Site", city="", region="", country="Fiji"),
                              "sources": [Source(title="s", url="https://museum.example/a")], **change}
    return tp.LookedUp(**({"holds": True, "problem": ""} | fields))


@pytest.fixture
def model(world, monkeypatch):
    monkeypatch.setattr(tp, "claude_available", lambda: True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: True)
    monkeypatch.setattr(tp, "research", lambda s, p, **k: world.calls.append((s, p)) or ("notes", PAGES))
    return lambda answer: monkeypatch.setattr(tp, "structured_call", lambda *a, **k: answer)


def test_the_search_covers_the_whole_range_with_the_rules_that_proved_themselves(world, model):
    world.listed(_idea("Brass Lantern"), {"n": 2, "title": "Dented Helmet", "state": "dropped", "why": "x"})
    ideas.decide(world.db, "Copper Whistle", ideas.NOT_FOR_US)
    model(SimpleNamespace(topics=[_found("Amber Kettle"), _found("The Brass Lantern"), _found("Dented Helmet"),
                                  _found("Copper Whistle")]))
    assert [p.title for p in tp.propose(world.db, field="fossils")] == ["Amber Kettle"]
    system, prompt = world.calls[-1]
    for words in ("presidents", "Black and Native history", "art", "dinosaurs", "inventions", "codes", "old maps",
                  "folklore", "most US adults know", "clashes with what they believe", "at most 12 words", "ANSWER",
                  "At least 6 provable facts", "never the only one", "said as disputed",
                  "At least 9 different pictures",
                  "Share-alike", "not sensitive", "No pseudo-archaeology"):
        assert words in system, words
    assert "Ancient Marvels" not in system and "Dinosaurs, fossils" in prompt and "Oceania 1" in prompt
    assert all(f"- {t}" in prompt for t in ("Brass Lantern", "Dented Helmet", "Copper Whistle"))


@pytest.mark.parametrize("change, words", [
    ({"holds": False, "problem": "It is a legend."}, "It is a legend."),
    ({"key_facts": ["One.", "Two.", "Two.", "Three."]}, "Only 3 facts were found"),
    ({"answer": " "}, "do not answer"),
    ({"sources": PAGES[1:]}, "Wikipedia alone is not enough"),
    ({"sources": [Source(title="w", url="https://made-up.example/x")]}, "No serious source")])
def test_a_look_up_that_does_not_hold_says_why_and_writes_nothing(world, model, change, words):
    model(_found("Whatever it calls it", **change))
    with pytest.raises(tp.NotProven, match=words):
        tp.look_up(_idea("Amber Kettle"))
    model(_found("Whatever it calls it"))
    assert tp.look_up(_idea("Amber Kettle"))["slug"] == SLUG and tp.pending(world.db) == {}


def test_a_search_that_names_no_pages_proves_nothing(world, model, monkeypatch):
    model(SimpleNamespace(topics=[_found("Amber Kettle")]))
    monkeypatch.setattr(tp, "research", lambda *a, **k: ("notes", []))
    with pytest.raises(tp.NotChecked, match="named no pages"):
        tp.propose(world.db)


def test_no_page_or_tap_waits_for_a_search_that_runs(world, model, monkeypatch):
    """The search held the topic store's lock for its minutes, so a tap that writes stood still meanwhile."""
    world.passed("Amber Kettle")
    model(SimpleNamespace(topics=[]))
    done = []

    def meanwhile():
        world.tap("cideas", "")
        tp.skip(world.db, SLUG)
        done.append(1)

    def research(*_a, **_k):
        t = threading.Thread(target=meanwhile)
        t.start()
        t.join(20)
        assert done
        return "notes", PAGES
    monkeypatch.setattr(tp, "research", research)
    tp.propose(world.db)


# ------------------------------------------------------------------ one by one
def test_one_by_one_shows_one_idea_with_what_you_decide_on(world):
    world.listed(_idea("Amber Kettle", 1, score=80), _idea("Copper Whistle", 3, photos=8),
                 _idea("Brass Lantern", 2, field="art", sensitive=["deaths"], photos_unsure=True, state="checked"))
    text, buttons = world.tap("v2.idea", "all")
    for words in ("All fields · 2 left", "<b>Amber Kettle</b>", "“How did 40 smiths make the Amber Kettle?”",
                  "Nobody expects it", "Treasures, objects · Oceania", "12 free pictures counted", "Not sensitive",
                  "Not checked yet"):
        assert words in text, words
    assert [b["text"] for b in buttons[0]] == ["➕ Add to queue"]
    text, buttons = _press(world, buttons, "v2.idea:all:2")
    assert "Sensitive: deaths" in text and "some may show other things" in text and "question was checked" in text
    for _ in range(2):                                      # two taps put away this one, not the next
        text, after = world.tap("v2.ideano", "all:2")
    assert "Not for us: Brass Lantern" in text and "<b>Amber Kettle</b>" in text
    assert list(ideas.decided(world.db)) == ["Brass Lantern"]
    assert "Back on the list" in _press(world, after, "v2.ideaback:")[0] and not ideas.decided(world.db)


def test_a_field_filters_and_an_empty_one_offers_the_search(world):
    world.listed(_idea("Amber Kettle", 1))
    _, buttons = world.tap("v2.ideaf", "")
    assert "Treasures, objects · 1" in str(buttons) and "Dinosaurs, fossils · 0" in str(buttons)
    text, buttons = world.tap("v2.idea", "fossils")
    assert "none left" in text and buttons[0][0]["text"] == "🔎 Search for new ideas"
    _press(world, buttons, "v2.ideaseek:")
    assert world.calls == [{"idea": None, "field": "fossils"}]


def test_add_on_a_card_starts_one_check_and_a_second_tap_starts_none(world):
    idea = _idea("Amber Kettle", 1)
    world.listed(idea)
    assert world.tap("v2.ideaadd", "all:1") is None and world.calls == [{"idea": idea, "field": ""}]
    world.db.set_setting("operator_job:x", json.dumps({
        "resource": "topic-research", "state": "running", "owner_pid": os.getpid(),
        "updated_at": "2026-12-25T01:17:59+00:00"}))
    assert "one look-up runs at a time" in world.tap("v2.ideaadd", "all:1")[0] and len(world.calls) == 1


def test_an_idea_added_from_its_card_joins_only_once_it_passed_and_can_be_undone(prover):
    prover.listed(_idea("Amber Kettle", 1), _idea("Brass Lantern", 2))
    text, buttons = ideas.job(prover.db, _idea("Amber Kettle", 1))
    assert "Added</b>: Amber Kettle" in text and _data(buttons, "v2.ideaundo:")
    assert _bank_ids(prover.db) == [SLUG]
    assert "in the queue" in prover.tap("v2.ideaadd", "all:1")[0]
    prover.facts_found = 2
    text, _ = ideas.job(prover.db, _idea("Brass Lantern", 2))
    assert "Not added: Brass Lantern" in text and _bank_ids(prover.db) == [SLUG]


# ------------------------------------------------------------------ the look, old buttons, a step back
def test_every_label_shows_whole_and_every_new_code_is_registered(world):
    from src.telegram_ui import BUTTONS, SCREENS, long_labels
    world.passed(*NAMES[:12])
    world.passed("Onyx Chariot", stage="decide")
    world.listed(_idea("Painted Windmill"))
    pages = [world.tap(c, a) for c, a in (("cideas", ""), ("v2.idealist", "0"), ("v2.idea", "all"), ("v2.ideaf", ""),
                                          ("cprop", ""), ("v2.idea", "fossils"))]
    for _, buttons in pages:
        assert long_labels(buttons) == []
        for b in (b for row in buttons for b in row):
            code = b["callback_data"].partition(":")[0]
            assert code in BUTTONS and len(b["callback_data"].encode()) <= 64, b
            assert not code.startswith("v2.") or code in SCREENS
    assert all(len(line) <= 90 for line in pages[0][0].splitlines())


@pytest.mark.parametrize("code", ["cdisc:subterranean:2", "uadd:123::0", "uskip:123:0", "discoverpanel:x"])
def test_a_button_of_the_unesco_browser_does_nothing_and_opens_ideas(world, monkeypatch, code):
    from src.telegram_bot import OLD_BUTTON, TelegramApprovalBot
    bot = TelegramApprovalBot(db=world.db, bot_token="123:abc", chat_id="555", approver_ids={"555"})
    shown, answers = [], []
    monkeypatch.setattr(bot, "show_dashboard", lambda text=None, buttons=None, **k: shown.append(text))
    monkeypatch.setattr(bot, "_answer_callback", lambda i, text, **k: answers.append(text))
    before = world.db.topic_bank_file.read_bytes()
    assert bot._answer_old_button({"id": "1", "data": code, "from": {"id": 555}, "message": {"message_id": 7}})
    assert answers == [OLD_BUTTON] and "passed every check" in shown[0]
    assert world.db.topic_bank_file.read_bytes() == before


def test_a_step_back_to_rc92_reads_the_waiting_ideas_and_does_nothing_on_the_new_buttons(world):
    """rc92 reads every waiting idea with its own model, which has none of the new fields, and answers a code that
    starts with v2. and it does not know as an old button."""
    from src.telegram_ui import BUTTONS
    world.passed("Amber Kettle", stage="decide", doubt="x")
    record = tp.pending(world.db)[SLUG]
    rc92 = {"slug", "title", "sub_theme", "hook", "location", "key_facts", "hashtags", "image_queries",
            "image_keywords", "why_it_works", "sources", "region_group", "sensitivity"}
    assert rc92 <= set(record) and tp.TopicProposal.model_config.get("extra") is None    # others are passed over
    assert topic_policy.intake_problems(record) == [] and len(record["key_facts"]) >= 3
    known = {"v2.ok", "v2.undo", "v2.off", "v2.reels", "v2.reelset"} | set(
        (ROOT / "tests/fixtures/rc89_buttons.txt").read_text(encoding="utf-8").split())
    assert {b for b in BUTTONS - known if not b.startswith("v2.")} == set()


# ------------------------------------------------------------------ what the independent review found
def test_a_corrected_question_and_answer_are_used_and_checked_once_more(prover):
    prover.verdicts = [{"question_correction": "How did 12 smiths make the Amber Kettle?",
                        "answer_correction": "Perhaps by 12 hands."}, {}]
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "ready" and prover.paid.count("check") == 2
    r = tp.pending(prover.db)[SLUG]
    assert (r["hook"], r["answer"]) == ("How did 12 smiths make the Amber Kettle?", "Perhaps by 12 hands.")


def test_other_words_for_a_fact_that_stands_are_used_too(prover):
    better = "The Amber Kettle took about 10 years."
    prover.verdicts = [{"facts": {"F0": {"correction": better}}}, {}]
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "ready"
    assert tp.pending(prover.db)[SLUG]["key_facts"][0] == better


@pytest.mark.parametrize("verdict, words", [
    ({"missing": "it was the first ever made"}, "best-known part of the story is missing"),
    ({"answer_correction": "By many hands."}, "still wants another answer")])
def test_what_the_checker_still_misses_after_its_correction_waits_for_your_word(prover, verdict, words):
    prover.verdicts = [verdict, verdict | ({"answer_correction": "By some hands."} if "answer_correction" in verdict
                                           else {})]
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "decide" and prover.paid.count("check") == 2
    assert words in prover.tap("cprop", "")[0]


def test_what_you_undid_is_not_added_again_by_itself_but_you_can_add_it(world):
    now = datetime.now(UTC)
    world.passed(*NAMES[:3])
    pool.set_auto(world.db, True)
    pool.fill(world.db, world.notify, now)
    assert pool.undo(world.db, pool.additions(world.db)[-1]["token"]) == (3, 0)
    assert pool.fill(world.db, world.notify, now + timedelta(days=1)) == [] and len(world.ready()) == 3
    assert len(pool.add_ready(world.db, pool.token(pool.ready(world.db)))) == 3


def test_of_two_that_repeat_each_other_only_the_better_one_is_proven_and_added(prover):
    a, b = "Button Gwinnett's Grave", "Button Gwinnett's signature"
    prover.listed(_idea(a, 1, score=60), _idea(b, 2, score=70))
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    pool.night(prover.db, prover.notify)
    assert prover.ready() == {b} and prover.paid.count("look") == 1


def test_two_waiting_ideas_that_repeat_each_other_are_never_added_together(world):
    world.passed("Button Gwinnett's Grave", score=60)
    world.passed("Button Gwinnett's signature", score=70)
    assert world.ready() == {"Button Gwinnett's signature"}
    with pytest.raises(ValueError, match="it repeats"):
        tp.add_many(world.db, list(tp.pending(world.db)))
    assert _bank_ids(world.db) == []


def test_an_idea_that_did_not_hold_does_not_close_the_other_story_of_the_same_person(prover):
    a, b = "Button Gwinnett's Grave", "Button Gwinnett's signature"
    prover.listed(_idea(a, 1, score=60), _idea(b, 2, score=70))
    ideas.decide(prover.db, b, f"{pool.NOT_PROVEN}: x")
    assert [i["title"] for i in pool.candidates(prover.db)] == [a]
    assert pool.prove(prover.db, _idea(a, 1))[0] == "ready" and prover.ready() == {a}


def test_every_step_asks_the_clock_and_the_money(prover):
    for left in range(1, 5):
        asked = []
        prover.monkeypatch.setattr(ap, "documentary_step_fits",
                                   lambda s, now=None, a=asked, n=left: a.append(s) or len(a) <= n)
        prover.paid.clear()
        shutil.rmtree(prover.assets / SLUG, ignore_errors=True)
        (prover.sheets / f"{SLUG}.json").unlink(missing_ok=True)
        prover.db.set_setting(pool.PROVING_KEY, "")
        prover.listed(_idea("Amber Kettle"))
        prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
        prover.verdicts = [{"answers": False}, {}]
        pool.night(prover.db, prover.notify)
        assert len(prover.paid) == left and prover.db.get_setting(pool.PAUSED_KEY) == "the time was up"


@pytest.mark.parametrize("stop", [
    lambda m: m.setattr(cadence, "_too_dear", lambda *a, **k: "the billed AI cap is nearly spent"),
    lambda m: m.setattr(ap, "documentary_step_fits", lambda *a: False)])
def test_the_paid_search_for_new_ideas_asks_the_clock_and_the_money(prover, stop):
    prover.monkeypatch.setattr(tp, "propose", _raises(AssertionError("a search nobody could afford")))
    stop(prover.monkeypatch)
    prover.listed(_idea("Amber Kettle"))
    pool.night(prover.db, prover.notify)
    assert prover.paid == []


def test_the_clocks_end_before_the_nightly_pass_and_before_the_daily_run(monkeypatch):
    from src.local_time import zone
    monkeypatch.setattr(config, "DAILY_RUN_TIME", "07:00")

    def at(hour, minute=0):
        return datetime(2026, 12, 28, hour, minute, tzinfo=zone())
    assert pool.before_the_night(3600, at(22)) and pool.before_the_night(3600, at(2))
    assert not pool.before_the_night(3601, at(2)) and not pool.before_the_night(6 * 3600, at(22))
    assert pool.before_the_run(3600, at(6)) and not pool.before_the_run(3601, at(6))
    assert pool.before_the_run(3600, at(9))


def test_no_idea_is_checked_while_a_video_is_made(prover):
    prover.listed(_idea("Amber Kettle"))
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    prover.monkeypatch.setattr(prover.db, "get_active_progress", lambda: {"run_id": "r"})
    pool.evening(prover.db)
    assert prover.paid == [] and prover.db.get_setting(pool.PAUSED_KEY) == "a video is being made"


def test_one_stubborn_idea_goes_to_the_back_and_the_night_goes_on(prover):
    look = tp.look_up

    def look_up(idea):
        if idea["title"] == "Amber Kettle":
            raise tp.NotChecked("the search named no pages")
        return look(idea)
    prover.monkeypatch.setattr(tp, "look_up", look_up)
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    prover.listed(_idea("Amber Kettle", 1, score=90), *[_idea(n, i + 2) for i, n in enumerate(NAMES[1:5])])
    pool.night(prover.db, prover.notify)
    assert len(prover.ready()) == 3 and pool.candidates(prover.db)[-1]["title"] == "Amber Kettle"
    assert "Amber Kettle" not in ideas.decided(prover.db)


def test_the_night_ends_when_nothing_answers(prover):
    prover.monkeypatch.setattr(tp, "look_up", _raises(ProviderUnavailable("busy")))
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    prover.listed(*[_idea(n, i) for i, n in enumerate(NAMES)])
    pool.night(prover.db, prover.notify)
    assert prover.paid == ["pictures"] * 3
    assert "3 ideas in a row got no answer" in prover.db.get_setting(pool.PAUSED_KEY)


def test_a_model_that_checks_its_own_writing_gives_no_verdict(prover):
    second = pool._ask_second
    prover.monkeypatch.setattr(pool, "_ask_second", lambda *a: (*second(*a)[:2], ["writer-20261001"]))
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "later" and not prover.ready()
    assert not ideas.decided(prover.db) and pool.proving(prover.db)[SLUG]["step"] == "check"


def test_over_the_claude_budget_the_check_waits_since_one_model_answers_every_call(monkeypatch):
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude")
    monkeypatch.setattr(llm, "CLAUDE_MONTHLY_BUDGET_USD", 5.0)
    monkeypatch.setattr(llm, "CLAUDE_BUDGET_MODEL", "claude-haiku-5-5")
    monkeypatch.setattr(llm, "_month_spend", lambda m: 6.0)
    with pytest.raises(pool.NoSecondModel):
        pool._ask_second({}, {}, None, ["claude-haiku-5-5"])
    monkeypatch.setattr(llm, "_month_spend", lambda m: 1.0)
    wrote = [config.CLAUDE_MODEL, *config.CLAUDE_FALLBACK_MODELS]
    (who, models), = pool.second_models(wrote)
    assert who == "claude" and models and not set(models) & set(wrote)


def test_the_models_that_answer_a_search_are_known_to_the_ideas_alone():
    with llm.watch_answered() as every:
        llm.note_searched("a")
        llm.note_served("b")
    with llm.watch_served() as served:
        llm.note_searched("a")
        llm.note_served("b")
    assert every == ["a", "b"] and served == ["b"]


def test_a_search_for_newer_research_without_pages_is_no_check(world, monkeypatch):
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "checker")
    monkeypatch.setattr(free_llm, "_paid_spend", lambda c: 0.0)
    monkeypatch.setattr(gemini, "research", lambda s, p, model="": ("From memory: nothing.", []))
    world.sheet("Amber Kettle")
    record = _record("Amber Kettle")
    with pytest.raises(tp.NotChecked, match="named no pages"):
        pool._ask_second(record, topic_intake.sheet_on_file(tp.bank_topic(record)), None)


def test_a_weak_source_nobody_can_place_gives_no_verdict(prover):
    prover.verdicts = [{"weak_sites": ["The Kettle Blog"]}]
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "later" and not prover.ready()


def test_your_word_answers_only_what_the_card_named(world):
    world.passed("Amber Kettle", stage="decide", sensitivity=["deaths"])
    text, buttons = world.tap("cprop", "")
    assert "It is sensitive: deaths" in text and "9 usable pictures" in text
    named = _data(buttons, "ptadd:")
    world.edit(SLUG, doubt="Two museums differ")              # the question changed since the card was drawn
    assert "older than its open question" in world.tap("ptadd", named.partition(":")[2])[0]
    assert "older than its open question" in world.tap("ptadd", f"0:{SLUG}")[0]          # an earlier release's card
    _photo_set(world.assets / SLUG, 2)
    text, buttons = world.tap("cprop", "")
    assert "It cannot be added now" in text and "🖼 9 usable" not in text and not _data(buttons, "ptadd:")
    assert _bank_ids(world.db) == []


def test_keep_the_queue_full_turned_off_while_it_counts_adds_nothing(world):
    world.passed(*NAMES[:3])
    pool.set_auto(world.db, True)
    world.monkeypatch.setattr(cadence, "ready_topics", lambda db: pool.set_auto(db, False) or (0, 0))
    assert pool.fill(world.db, world.notify) == [] and _bank_ids(world.db) == []


@pytest.mark.parametrize("words, reasons", [
    ("Severed heads line the border.", ["deaths", "human remains"]), ("A mass killing at sea.", ["deaths"]),
    ("They were executed at dawn.", ["deaths"]), ("Human skulls were found.", ["human remains"]),
    ("A skull stretched across the painting.", []), ("The skeleton of a Spinosaurus.", []),
    ("Most animal mummies are empty.", []), ("It was well executed.", [])])
def test_words_that_need_care(words, reasons):
    assert topic_policy.care_words(words) == reasons


def test_the_catalogue_marks_what_the_review_found():
    marked = {i["n"]: i.get("sensitive") for i in LIST}
    assert "human remains" in marked[380] and "deaths" in marked[1210]


# ------------------------------------------------------------------ what the second review found
def _many(w, **change):
    w.listed(*[_idea(name, n, **change) for n, name in enumerate(NAMES)])
    w.monkeypatch.setattr(pool, "STOCK_LOW", 0)


def test_with_the_switch_off_nothing_runs_or_spends_by_itself_and_the_page_says_so(prover):
    _many(prover)
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 60)
    prover.monkeypatch.setattr(tp, "propose", _raises(AssertionError("a paid search nobody asked for")))
    pool.set_auto(prover.db, False)
    pool.evening(prover.db)
    pool.night(prover.db, prover.notify)
    assert prover.paid == [] and prover.said == []
    text = prover.tap("cideas", "")[0]
    assert "nothing by itself while the switch is off" in text and "more each night" not in text
    pool.set_auto(prover.db, True)
    assert "more each night" in prover.tap("cideas", "")[0]


def test_your_tap_checks_some_with_the_switch_off_and_says_its_price_before(prover):
    _many(prover)
    pool.set_auto(prover.db, False)
    text, buttons = prover.tap("cideas", "")
    assert "Check some now: up to 3 that pass, about $" in text
    _press(prover, buttons, "v2.ideago:")
    assert prover.calls == [{"some": True}] and prover.paid == []
    text, _ = ideas.job(prover.db, some=True)
    assert "3 more ideas passed every check" in text and len(prover.ready()) == 3 and not _bank_ids(prover.db)


@pytest.mark.parametrize("stop, words", [
    (lambda w: pool.set_auto(w.db, False), "Keep the queue full is off"),
    (lambda w: w.db.set_setting(control.PAUSED_KEY, "true"), "everything is paused"),
    (lambda w: w.monkeypatch.setattr(control, "release_waits", lambda: True), "a new version waits to be installed"),
    (lambda w: w.db.set_setting("busy:the production run", json.dumps({"started": datetime.now(UTC).isoformat()})),
     "a video is being made"),
    (lambda w: pool.set_limit(w.db, 0), "limit for this month is reached"),
    (lambda w: w.monkeypatch.setattr(ap, "documentary_space_short", lambda: "1 GB free"), "the disk is nearly full")])
def test_what_is_decided_during_a_step_ends_the_pass_with_that_step(prover, stop, words):
    _many(prover)
    prover.found = 5                                         # the next step is the next idea's pictures
    ensure = ap.ensure_pool

    def during(*a, **k):
        stop(prover)
        return ensure(*a, **k)
    prover.monkeypatch.setattr(ap, "ensure_pool", during)
    pool.evening(prover.db)
    assert prover.paid == ["pictures"] and words in prover.db.get_setting(pool.PAUSED_KEY)


def test_a_run_that_only_waits_for_your_review_stops_nothing(prover):
    _many(prover)
    prover.db.set_setting("busy:the production run", json.dumps({"started": datetime.now(UTC).isoformat(),
                                                                "review": "r1"}))
    pool.evening(prover.db)
    assert len(prover.ready()) == 3


def test_a_waiting_release_is_read_from_the_deployers_status(tmp_path, monkeypatch):
    status = tmp_path / "status.json"
    monkeypatch.setenv(control.DEPLOY_STATUS_ENV, str(status))
    monkeypatch.setattr("src.release_info.release_label", lambda: "v8")
    assert not control.release_waits()
    for text, tag, waits in (("v9 is ready; waiting for production to be idle", "v9", True),
                             ("Installing v9", "v9", True),
                             ("v8 is ready", "v8", False), ("Nothing newer", "v9", False)):
        status.write_text(json.dumps({"Status": text, "Tag": tag}), encoding="utf-8")
        assert control.release_waits() is waits, text


def test_the_nights_work_stands_in_jobs_and_cancel_ends_it_with_its_step(prover):
    import main
    from src.operator_jobs import Jobs
    _many(prover)
    prover.found = 5
    bot, ensure = SimpleNamespace(jobs=Jobs(prover.db)), ap.ensure_pool

    def during(*a, **k):
        [key] = bot.jobs.active
        assert bot.jobs.active[key][0]["title"] == "Checking ideas" and bot.jobs.cancel(key)
        return ensure(*a, **k)
    prover.monkeypatch.setattr(ap, "ensure_pool", during)
    main.ideas_job(bot, prover.db, lambda: pool.evening(prover.db))
    assert prover.paid == ["pictures"] and prover.db.get_setting(pool.PAUSED_KEY) == "you cancelled it for this night"
    assert bot.jobs.recent()[0]["state"] == "cancelled" and not bot.jobs.active
    pool.set_auto(prover.db, False)
    main.ideas_job(bot, prover.db, _raises(AssertionError("switched off")))
    assert len(bot.jobs.recent()) == 1


# money
def _bill(w, usd, **row):
    w.db.record_llm_usage("m", 1, 1, 0, usd, **{"task": "paid-fallback:heavy", **row})


def test_only_the_ideas_own_calls_count_as_their_money(prover):
    look = tp.look_up

    def beside(idea):
        t = threading.Thread(target=_bill, args=(prover, 2.0))     # a run, at the same moment
        t.start()
        t.join()
        _bill(prover, 0.25)
        return look(idea)
    prover.monkeypatch.setattr(tp, "look_up", beside)
    pool.prove(prover.db, _idea("Amber Kettle"))
    assert pool.spent(prover.db) == pytest.approx(0.25) and pool.spent(prover.db, "2020-01") == 0
    assert "$0.25 per proven idea · $0.25 of $10 this month" in pool.cost_line(prover.db)


def test_the_ideas_have_a_limit_of_their_own_that_no_step_passes_and_you_change_it_on_the_page(prover):
    _many(prover)
    prover.monkeypatch.setattr(ideas, "price_factor", lambda: 1.0)
    _bill(prover, 50.0)                                      # the episodes' money is not the ideas'
    _bill(prover, 9.97, stage="ideas")
    pool.evening(prover.db)
    assert prover.paid == [] and "$9.97 of $10" in prover.db.get_setting(pool.PAUSED_KEY)
    assert "$9.97 of $10 this month" in prover.tap("cideas", "")[0]
    with pytest.raises(pool.Stop):                           # your own tap keeps it too
        pool.prove(prover.db, _idea("Amber Kettle"))
    text, buttons = prover.tap("v2.idealimit", "")
    assert "$9.97 of $10 used this month" in text and "✅ $10" in str(buttons)
    assert "✅ $20" in str(prover.tap("v2.idealimit", "20")[1]) and pool.limit_usd(prover.db) == 20
    prover.tap("v2.idealimit", "7")
    assert pool.limit_usd(prover.db) == 20
    pool.evening(prover.db)
    assert len(prover.ready()) == 3


@pytest.fixture
def real_money(world, monkeypatch):
    monkeypatch.setattr(cadence, "_too_dear", REAL_DEAR)
    for name in ("PAID_FALLBACK_LIGHT_MONTHLY_USD", "CLAUDE_MONTHLY_BUDGET_USD", "OPENAI_MONTHLY_BUDGET_USD",
                 "MEDIA_MONTHLY_BUDGET_USD"):
        monkeypatch.setattr(config, name, 0.0)
    now = datetime(2027, 1, 16, 12, tzinfo=UTC)
    with world.db._conn() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        for n in range(10):                                  # ten episodes of $0.50 in January
            conn.execute("INSERT INTO approvals (run_id, topic_id, decision, created_at) VALUES (?,?,'approved',?)",
                         (f"r{n}", f"t{n}", (now - timedelta(days=n)).isoformat()))
            conn.execute("INSERT INTO llm_usage (created_at, model, input_tokens, output_tokens, web_searches, "
                         "cost_usd, task, stage) VALUES (?,'g',1,1,0,0.5,'paid-fallback:heavy','writer')",
                         ((now - timedelta(days=n)).isoformat(),))

    def pay(usd):
        with world.db._conn() as conn:
            conn.execute("INSERT INTO llm_usage (created_at, model, input_tokens, output_tokens, web_searches, "
                         "cost_usd, task, stage) VALUES "
                         "(?,'g',1,1,0,?,'paid-fallback:heavy','ideas')", (now.isoformat(), usd))
    world.now, world.pay = now, pay
    return world


def test_the_ideas_money_is_no_episodes_cost_and_keeps_enough_for_two_a_day(real_money):
    """16 January: 15 days are left. At $0.50 an episode, 1.2 a day and 2 more are $10, 2.4 a day and 2 more $19."""
    def dear(cap, a_day=cadence.A_DAY):
        real_money.monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", cap)
        return REAL_DEAR(real_money.db, lambda: False, real_money.now, a_day)
    assert dear(15.01) == "" and dear(14.99)
    real_money.pay(8.0)
    assert dear(23.01) == "" and dear(22.99)                 # it is spent, yet an episode costs no more for it
    assert dear(32.01, 2 * cadence.A_DAY) == "" and dear(31.99, 2 * cadence.A_DAY)


def test_ideas_keep_the_money_of_both_episodes_while_two_a_day_are_made(prover):
    asked = []
    prover.monkeypatch.setattr(cadence, "_too_dear", lambda db, quota, now, a_day: asked.append(a_day) or "x")
    _many(prover)
    pool.evening(prover.db)
    prover.monkeypatch.setattr(cadence, "two", lambda db: True)
    pool.evening(prover.db)
    assert asked == [cadence.A_DAY, 2 * cadence.A_DAY]


def test_with_a_limit_of_zero_nothing_is_searched_and_no_settings_name_is_shown(prover, monkeypatch):
    _many(prover)
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 0.0)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    pool.evening(prover.db)
    assert prover.paid == [] and "the monthly limit for heavy AI tasks is $0" in prover.db.get_setting(pool.PAUSED_KEY)
    with pytest.raises(free_llm.FreeQuotaUnavailable) as no:
        free_llm.billed(lambda: None, "x")
    assert "_USD" not in str(no.value) and "_USD" not in prover.tap("cideas", "")[0]


def test_a_model_without_a_listed_price_costs_as_much_as_the_dearest(monkeypatch):
    monkeypatch.setattr(free_llm, "PAID_PRICES", {"a": (1.0, 2.0), "b": (3.0, 4.0)})
    monkeypatch.setattr(free_llm, "_today", lambda: datetime(2026, 12, 30).date())
    assert free_llm.paid_price("gemini-3.7-flash") == (3.0, 4.0) and free_llm.paid_price("a") == (1.0, 2.0)


# what is left behind
def test_a_dropped_idea_takes_its_pictures_with_it_and_never_a_topics(prover):
    prover.facts_found = 2
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "dropped"
    assert not (prover.assets / SLUG).exists()
    assert "amber" not in str(control.picture_list(prover.db, prover.assets, "all")).lower()
    _photo_set(prover.assets / "01_topic", 9)
    pool.remove_pictures(prover.db, "01_topic")               # a topic of the bank
    prover.passed("Brass Lantern")
    pool.remove_pictures(prover.db, "brass_lantern")          # an idea that waits
    pool.remove_pictures(prover.db, "../assets")
    assert (prover.assets / "01_topic").is_dir() and (prover.assets / "brass_lantern").is_dir()
    tp.skip(prover.db, "brass_lantern")
    assert (prover.assets / "brass_lantern").is_dir()         # rc103: kept for its Undo, until the next one goes
    prover.passed("Copper Sundial")
    tp.skip(prover.db, "copper_sundial")
    assert not (prover.assets / "brass_lantern").exists() and (prover.assets / "copper_sundial").is_dir()


def test_a_ready_idea_that_loses_a_picture_is_on_the_page_and_only_its_pictures_are_done_again(prover):
    prover.passed("Amber Kettle", score=70)
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    _photo_set(prover.assets / SLUG, 8)
    assert "1 idea that passed needs another check" in prover.tap("cideas", "")[0]
    pool.evening(prover.db)
    assert prover.paid == ["pictures"] and prover.ready() == {"Amber Kettle"}
    assert tp.pending(prover.db)[SLUG]["score"] == 70 and pool.lapsed(prover.db) == []


def test_a_ready_idea_whose_facts_changed_is_checked_again_and_one_that_repeats_a_topic_leaves(prover):
    prover.passed("Amber Kettle", "Brass Lantern")
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    prover.sheet("Amber Kettle", n=7)
    prover.passed("Lantern of Brass")
    tp.add_many(prover.db, ["lantern_of_brass"])
    pool.evening(prover.db)
    assert prover.paid == ["check"] and prover.ready() == {"Amber Kettle"}
    assert "It repeats Lantern of Brass" in ideas.decided(prover.db)["Brass Lantern"]["why"]


# the two rules nothing guarded
def test_the_night_leaves_sensitive_ideas_to_you(prover):
    prover.listed(_idea("Amber Kettle", 1, sensitive=["deaths"]), _idea("Brass Lantern", 2))
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 0)
    pool.evening(prover.db)
    assert prover.ready() == {"Brass Lantern"} and SLUG not in {*tp.pending(prover.db), *pool.proving(prover.db)}


def test_new_ideas_are_searched_for_once_a_night(prover):
    asked = []
    prover.monkeypatch.setattr(tp, "propose", lambda db, n, field: asked.append(field) or [])
    pool.evening(prover.db)
    pool.night(prover.db, prover.notify)
    assert len(asked) == 1
    prover.db.set_setting(pool.TONIGHT_KEY, "")              # the next night
    pool.evening(prover.db)
    assert len(asked) == 2


# ------------------------------------------------------------------ the third review
def test_a_question_barer_than_its_corrected_fact_is_hedged_and_the_gate_takes_it(prover):
    """The check asks the gate's question rules: what it calls ready, the gate takes."""
    _many(prover)
    said = "The Amber Kettle was made by about 40 smiths."
    second = pool._ask_second

    def ask(record, sheet, news, _writers=()):
        if record["title"] == "Amber Kettle" and not any(f["statement"] == said for f in sheet["facts"]):
            for f in sheet["facts"]:
                if f["id"] == "F0":
                    f["evidence"][0]["quote"] = "Perhaps 40 smiths made it."
            (prover.sheets / f"{SLUG}.json").write_text(json.dumps(sheet))
            prover.verdicts.insert(0, {"facts": {"F0": {"too_certain": True, "correction": said}}})
        return second(record, sheet, news)
    prover.monkeypatch.setattr(pool, "_ask_second", ask)
    out = pool.prove(prover.db, _idea("Amber Kettle"))
    record = tp.pending(prover.db)[SLUG]
    assert out == ("ready", "") and "about 40" in record["hook"] and pool.gate(prover.db, record) == ""
    assert not pool.lapsed(prover.db)


@pytest.mark.parametrize("hook, facts, says", [
    ("How did 40 smiths make it?", ["About 40 smiths made it."], "surer than its facts"),
    ("How did the 40 smiths make it?", ["About 40 smiths made it."], "surer than its facts"),
    ("How did about 40 smiths make it?", ["About 40 smiths made it."], ""),
    ("How did 40 smiths make it.", ["40 smiths made it."], "opening rule")])
def test_the_question_rules_are_one_for_check_and_gate(world, hook, facts, says):
    record = {"hook": hook, "key_facts": facts}
    assert says in pool.question_problem(record) and bool(says) == bool(pool.question_problem(record))
    if "surer" in says:
        assert pool._hedged(hook, facts) == ("How did the roughly 40 smiths make it?" if "the" in hook.split() else
                                             "How did about 40 smiths make it?")
    sheet = {"facts": [{"id": "F0", "statement": facts[0]}]}
    world.monkeypatch.setattr(pool, "question_problem", lambda r: f"asked over {r['key_facts']}")
    world.passed("Amber Kettle")
    assert pool.gate(world.db, tp.pending(world.db)[SLUG]).startswith("asked over")
    assert f"asked over {facts}" in pool._faults(record, sheet, _silent())


def test_what_the_gate_refuses_is_not_counted_and_takes_no_place_the_next_night(prover):
    _many(prover)
    gate = pool.gate
    prover.monkeypatch.setattr(pool, "gate", lambda db, r, *a, **k: "its facts are gone" if r["title"] == "Amber Kettle"
                               else gate(db, r, *a, **k))
    pool.evening(prover.db)
    assert SLUG not in tp.pending(prover.db) and pool.resting(pool.proving(prover.db)[SLUG])
    assert pool._tonight(prover.db)["passed"] == len(prover.ready()) == 3
    paid = len(prover.paid)
    prover.db.set_setting(pool.TONIGHT_KEY, "")
    pool.evening(prover.db)
    assert prover.paid[paid:].count("pictures") == pool._tonight(prover.db)["looked"] == len(prover.ready()) - 3


def test_an_idea_not_added_says_how_long_it_really_rests(prover):
    prover.listed(_idea("Amber Kettle", 1), _idea("Brass Lantern", 2))
    prover.monkeypatch.setattr(pool, "gate", lambda *a, **k: "its facts are gone")
    assert "its facts are gone. It is looked at again in 7 days." in ideas.job(prover.db, _idea("Amber Kettle", 1))[0]
    prover.found = 5
    assert "It is looked at again in 90 days." in ideas.job(prover.db, _idea("Brass Lantern", 2))[0]


def test_a_tap_waits_for_the_episodes_money_too_and_says_so(prover):
    _many(prover)
    pool.set_auto(prover.db, False)
    prover.monkeypatch.setattr(cadence, "_too_dear", lambda *a, **k: "the billed AI cap: $30 is kept for 6 days left")
    prover.monkeypatch.setattr(tp, "propose", _raises(AssertionError("a search with the episodes' money")))
    assert pool.some_now(prover.db) == 0 and not prover.paid
    assert "the episodes' money comes first: the billed AI cap" in prover.db.get_setting(pool.PAUSED_KEY)
    with pytest.raises(pool.Stop, match="the episodes' money comes first"):
        pool.prove(prover.db, _idea("Amber Kettle"))
    with pytest.raises(pool.Stop, match="the episodes' money comes first"):
        pool.search(prover.db)
    prover.monkeypatch.setattr(cadence, "_too_dear", lambda *a, **k: cadence.NOT_KNOWN)   # a new bot's first ideas
    assert pool.some_now(prover.db) == 3
    pool.set_auto(prover.db, True)
    with pytest.raises(pool.Stop, match="is known from"):
        pool._may_start(prover.db, "look", pool.before_the_run, by_itself=True)


def test_a_stop_in_an_addition_leaves_the_topic_its_searches_and_only_clears_the_list(world):
    from src import topic_store
    world.passed("Amber Kettle")
    queries = json.loads(tp.QUERIES.read_text())
    tp.QUERIES.write_text(json.dumps({**queries, SLUG: {"queries": ["x"], "keywords": ["x"]}}))
    commit = topic_store.commit

    def stop(*a):
        commit(*a)
        raise KeyboardInterrupt
    world.monkeypatch.setattr(topic_store, "commit", stop)
    with pytest.raises(KeyboardInterrupt):
        pool.add_ready(world.db, pool.token(pool.ready(world.db)))
    world.monkeypatch.setattr(topic_store, "commit", commit)
    assert SLUG in _bank_ids(world.db) and SLUG in tp.pending(world.db) and not pool.lapsed(world.db)
    pool._again(world.db)
    assert SLUG not in tp.pending(world.db) and SLUG in topic_store.read_queries(tp.QUERIES)
    assert (world.assets / SLUG).exists() and SLUG in _bank_ids(world.db)
    pool._drop(world.db, SLUG, _idea("Amber Kettle"), "It repeats itself.")
    assert SLUG in topic_store.read_queries(tp.QUERIES) and (world.assets / SLUG).exists()


def _cancels(prover):
    """A bot whose job is cancelled while its first pictures are looked for."""
    from src.operator_jobs import Jobs
    bot, ensure = SimpleNamespace(jobs=Jobs(prover.db)), ap.ensure_pool

    def during(*a, **k):
        for key in list(bot.jobs.active):
            bot.jobs.cancel(key)
        return ensure(*a, **k)
    prover.monkeypatch.setattr(ap, "ensure_pool", during)
    return bot, ensure


@pytest.mark.parametrize("part", ["evening", "night"])
def test_cancel_holds_for_that_night_and_nothing_is_added_by_itself(prover, part):
    import main
    _many(prover)
    prover.passed("Zinc Goblet")
    prover.monkeypatch.setattr(pool, "fill", prover.fill)
    bot, ensure = _cancels(prover)
    work = {"evening": lambda: pool.evening(prover.db), "night": lambda: pool.night(prover.db, prover.notify)}
    main.ideas_job(bot, prover.db, work[part])
    prover.monkeypatch.setattr(ap, "ensure_pool", ensure)
    main.ideas_job(bot, prover.db, work["night"])
    assert prover.paid == ["pictures"] and not _bank_ids(prover.db)
    assert pool.some_now(prover.db)   # your own tap is still answered
    prover.db.set_setting(pool.TONIGHT_KEY, json.dumps({**pool._tonight(prover.db), "night": "2020-01-01"}))
    main.ideas_job(bot, prover.db, work["night"])
    assert "zinc_goblet" in _bank_ids(prover.db)


def test_every_search_for_ideas_is_booked_as_the_ideas_money(prover):
    from src.run_cost import current_stage
    stages = []
    prover.monkeypatch.setattr(tp, "propose", lambda db, n=3, field="": stages.append(current_stage()) or [])
    prover.monkeypatch.setattr(pool, "STOCK_LOW", 10 ** 6)
    pool.refill(prover.db, pool.before_the_night)
    pool.search(prover.db)
    assert stages == ["ideas", "ideas"]


def test_the_command_line_search_asks_the_ideas_limit(prover, monkeypatch, capsys):
    import main
    monkeypatch.setattr(main, "PipelineDatabase", lambda *a, **k: prover.db)
    monkeypatch.setattr(tp, "propose", _raises(AssertionError("over the limit")))
    _bill(prover, 10.0, stage="ideas")
    assert main.main(["topic", "propose"]) == 1
    assert "Nothing was searched for" in capsys.readouterr().out


def test_the_months_count_can_be_read_by_the_build_before(prover):
    pool._count(prover.db, looked=1)
    [month] = json.loads(prover.db.get_setting(pool.COST_KEY)).values()
    assert month["usd"] == 0 and month["looked"] == 1


def _script(tmp_path, monkeypatch, body):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "fetch_commons_images.py").write_text(body)
    monkeypatch.setattr(ap, "BASE_DIR", tmp_path)
    monkeypatch.setattr(ap, "STOP_POLL_SECONDS", 0.2)
    monkeypatch.setattr(ap, "search_rests", lambda: None)
    monkeypatch.setattr(ap, "rate_limit_hold", lambda: None)


def test_a_picture_search_ends_within_seconds_when_something_goes_first(tmp_path, monkeypatch):
    done = tmp_path / "ran_on"
    _script(tmp_path, monkeypatch, f"import time\ntime.sleep(4)\nopen({str(done)!r}, 'w').close()\n")
    asked = []
    with ap.stop_when(lambda: asked.append(1) or len(asked) > 2), pytest.raises(ap.SearchStopped):
        ap._fetch("x", tmp_path)
    assert len(asked) == 3
    with ap.stop_when(lambda: True), pytest.raises(ap.SearchStopped):   # nor does the next pass begin
        ap._fetch("x", tmp_path)

    def fault():
        if len(asked) > 3:
            raise RuntimeError("the database is away")
        asked.append(1)
    with ap.stop_when(fault), pytest.raises(RuntimeError):
        ap._fetch("x", tmp_path)
    time.sleep(4.5)
    assert not done.exists()   # the process was ended, not only left


def test_a_picture_search_nobody_stops_runs_to_its_end_or_its_time(tmp_path, monkeypatch):
    _script(tmp_path, monkeypatch, "import time\nprint('Museum sources for x: none')\ntime.sleep(0.6)\n")
    with ap.stop_when(lambda: False):
        assert ap._fetch("x", tmp_path) is True
        out = ap._run_fetch([sys.executable, "-c", "print('ok')"], 20)
        assert out.returncode == 0 and out.stdout.strip() == "ok"
        with pytest.raises(subprocess.TimeoutExpired):
            ap._run_fetch([sys.executable, "-c", "import time; time.sleep(9)"], 0.5)
    assert ap._stop.get() is None


@pytest.mark.parametrize("by_itself, change, why", [
    (True, lambda p: p.monkeypatch.setattr(control, "release_waits", lambda: True), "a new version waits"),
    (False, lambda p: p.monkeypatch.setattr(control, "release_waits", lambda: True), "a new version waits"),
    (True, lambda p: pool.set_auto(p.db, False), "Keep the queue full is off")])
def test_a_release_ends_the_picture_search_of_an_idea_and_it_begins_there_again(prover, by_itself, change, why):
    ensure = ap.ensure_pool

    def search(*a, **k):
        assert not ap._stop.get()()
        change(prover)
        assert ap._stop.get()()
        raise ap.SearchStopped
    prover.monkeypatch.setattr(ap, "ensure_pool", search)
    with pytest.raises(pool.Stop, match=why):
        pool.prove(prover.db, _idea("Amber Kettle"), by_itself=by_itself)
    work = pool.proving(prover.db)[SLUG]
    assert work["step"] == "pictures" and work["tries"] == 0 and "aside" not in work
    prover.monkeypatch.setattr(control, "release_waits", lambda: False)
    prover.monkeypatch.setattr(ap, "ensure_pool", ensure)
    assert pool.prove(prover.db, _idea("Amber Kettle"))[0] == "ready"


def test_an_idea_is_looked_for_in_the_category_its_pictures_were_counted_in(prover):
    from src.photo_queries import can_list
    kept = {}
    prover.monkeypatch.setattr(tp, "keep_spec", lambda slug, spec: kept.update({slug: spec}))
    prover.monkeypatch.setattr(ap, "search_rests", lambda: datetime.now(UTC) + timedelta(hours=1))
    assert pool.prove(prover.db, _idea("Amber Kettle", categories=["Amber kettles"]))[0] == "ready"
    assert kept[SLUG]["commons_categories"] == ["Amber kettles"] and can_list({"id": SLUG}, kept[SLUG])
