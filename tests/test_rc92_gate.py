"""The intake gate (rc92, src/topic_intake.py): a topic counts as queued only with 9 usable, approved pictures and a
fact sheet of at least 6 proven facts. Every other topic waits with its reason, and joins by itself. Real records, the
real readiness rule and the real selection; the picture search, the model and everything after the choice are
stand-ins. No network."""
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from test_r3_fixes_b import _photo_set, _queue
from tests.test_rc_llmfail_2026_12_07 import _coordinator

import main
from src import (
    asset_pipeline as ap,
    commons,
    config,
    control,
    fact_sheet,
    free_evidence,
    notice_conditions,
    notifications,
    topic_intake as ti,
)
from src.credits import load_credits, save_credits
from src.db import QueueEmpty

A, B, C = "01_topic", "02_topic", "03_topic"
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)


@pytest.fixture
def world(db, tmp_path, monkeypatch):
    """Three queued topics without pictures or facts; assets, sheets and the hold on this test's own folders."""
    assets, sheets = tmp_path / "assets", tmp_path / "sheets"
    assets.mkdir()
    sheets.mkdir()
    for module in (control, ap, config):
        monkeypatch.setattr(module, "ASSETS_DIR", assets)
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", sheets)
    monkeypatch.setattr(ap, "_held_until", None)
    monkeypatch.setattr(ap, "documentary_step_fits", lambda seconds, now=None: True)   # the night, whatever the clock
    monkeypatch.setattr(ap, "_fetch_rate_limited", False)
    monkeypatch.setattr(ap, "_search_rests_until", None)
    monkeypatch.setattr(commons, "_search_rests_until", {})
    monkeypatch.setattr(commons, "_held_until", {})
    w_fetch = ap._fetch
    monkeypatch.setattr(ap, "_fetch", lambda *a, **k: pytest.fail("a picture search this test does not expect"))
    monkeypatch.setattr(ap, "ensure_pool", lambda topic, assets_dir=None, beats=None, refresh=False, documentary=False:
                        ap._ensure_pool(topic, assets_dir, beats, refresh, documentary))   # conftest stands in for it
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    w = SimpleNamespace(db=db, assets=assets, sheets=sheets, monkeypatch=monkeypatch, tmp=tmp_path, fetch=w_fetch)
    w.pictures = lambda tid, n=9, **k: _photo_set(assets / tid, n, **k)
    w.facts = lambda tid, n=6, **k: _sheet(sheets, tid, n, **k)
    w.state = lambda tid: ti.state(db.get_topic_by_id(tid))
    return w


def _sheet(sheets, tid, n=6, days=1, url="https://en.wikipedia.org/wiki/Topic", **fields):
    facts = [{"id": f"F{i}", "statement": f"Topic fact {i}.", "kind": "event",
              "evidence": [{"url": url, "tier": fact_sheet.tier(url), "quote": f"The topic says {i}.", "fetch": ""}]}
             for i in range(n)]
    (sheets / f"{tid}.json").write_text(json.dumps({
        "topic_id": tid, "built_at": (datetime.now(UTC) - timedelta(days=days)).isoformat(),
        "rules_version": fact_sheet.RULES_VERSION, "facts": facts, "sources": [], "dropped": [], **fields}),
        encoding="utf-8")


def _edit(world, tid, **fields):
    folder = world.assets / tid
    folder.mkdir(parents=True, exist_ok=True)
    save_credits(folder, {**load_credits(folder), **fields})


# ------------------------------------------------------------------------------------------------ the rule

def test_eight_pictures_wait_and_nine_with_six_facts_join_by_themselves(world):
    world.facts(A)
    world.pictures(A, 8)
    assert (world.state(A).kind, world.state(A).why) == (ti.SHORT, "Has 8, needs at least 9 usable pictures")
    world.pictures(A, 9)                      # nothing else is done: no button, no stored status
    assert world.state(A).ready and world.db.get_topic_by_id(A)["status"] == "queued"


def test_five_facts_wait_and_the_reason_is_facts_not_pictures(world):
    world.pictures(A)
    assert world.state(A).why == "Pictures ready: needs at least 6 proven facts"
    world.facts(A, 5)
    assert world.state(A).kind == ti.FACTS
    fact_sheet.note_rebuild_refused(A, "only 5 facts")
    assert world.state(A).failed
    assert world.state(A).why == "Pictures ready: research found too few, it needs at least 6 proven facts"
    world.facts(A, 6)
    assert world.state(A).ready


def test_an_old_sheet_and_one_under_older_rules_still_prove_the_facts(world):
    """Its age is the run's concern: a freshness test would empty the queue every two months."""
    world.pictures(A)
    world.facts(A, days=400, rules_version=1)
    assert fact_sheet.load(A) is None and world.state(A).ready


@pytest.mark.parametrize("case, kind, words", [
    ("never", ti.UNMEASURED, "Pictures not looked for yet"),
    ("unapproved", ti.APPROVE, "Enough pictures: waiting for approval"),
    ("unchecked", ti.APPROVE, "Its pictures are not checked yet"),
    ("rights", ti.RIGHTS, "Has 0, needs at least 9 usable pictures; 13 held back for rights"),
    ("identity", ti.IDENTITY, "Its subject page is not confirmed"),
    ("damaged", ti.UNREADABLE, "Its picture record cannot be read")])
def test_each_reason_is_said_in_plain_words(world, case, kind, words):
    if case == "unapproved":
        world.pictures(A, 12, reviewed=False)
    elif case == "unchecked":
        world.pictures(A, 12, reviewed=False, unchecked=12)
    elif case == "rights":
        world.pictures(A, 13)
        _edit(world, A, images=[{**i, "license": ""} for i in load_credits(world.assets / A)["images"]])
    elif case == "identity":
        _edit(world, A, images=[], fetch_held="no verified subject")
    elif case == "damaged":
        world.pictures(A)
        (world.assets / A / "credits.json").write_text("{", encoding="utf-8")
    world.facts(A)
    seen = world.state(A)
    assert seen.kind == kind and seen.why.startswith(words) and not seen.ready


def test_a_set_with_pictures_is_never_said_to_be_without(world):
    """An upload, or a search cut short: "Pictures not looked for yet" stood beside ten pictures held for rights."""
    world.pictures(A, 4)
    _edit(world, A, **{ti.SEARCH_COMPLETE: ""})
    assert (world.state(A).kind, world.state(A).why) == (ti.UNMEASURED, "Has 4, needs at least 9 usable pictures")


def test_the_authority_label_is_shown_and_never_required(world):
    world.pictures(A)
    world.facts(A)
    assert world.state(A).ready and world.state(A).authority == "Wikipedia only"
    world.facts(A, url="https://whc.unesco.org/en/list/1/")
    assert world.state(A).ready and world.state(A).authority == "Backed by an authority"
    assert max(len(ti.AUTHORITY), len(ti.WIKIPEDIA_ONLY)) <= 28


# ------------------------------------------------------------------------------------------------ choosing

def _run(world, monkeypatch, made, searched=(), after=None):
    """A real run_cycle(None): the topic it starts, and the topics whose pictures it looked for."""
    def fetch(tid, *a, **k):
        searched.append(tid)
        (after or (lambda tid: None))(tid)
        return True
    monkeypatch.setattr(ap, "_fetch", fetch)
    monkeypatch.setattr("src.image_review.review_pool", lambda topic, folder, **k: {"status": "-", "kept": 0})

    def produce(topic, run_id, *a, **k):
        made.append(topic["id"])
        return {"status": "simulated", "run_id": run_id, "topic_id": topic["id"]}
    return _coordinator(world.db, world.tmp, monkeypatch, produce)


def test_waiting_topics_ranked_first_are_passed_over_without_a_search_or_a_message(world, monkeypatch):
    world.pictures(C)
    world.facts(C)
    made, searched = [], []
    _run(world, monkeypatch, made, searched).run_cycle(None, dry_run=True)
    assert made == [C] and searched == []
    assert [i["dedupe_key"] for i in notifications.open_items(world.db)] == []


def test_a_topic_whose_facts_are_missing_goes_after_the_queue_and_before_the_waiting(world, monkeypatch):
    world.pictures(B)                                     # pictures, no facts: its run researches them, as before
    made = []
    _run(world, monkeypatch, made, []).run_cycle(None, dry_run=True)
    assert made == [B]
    world.pictures(C)
    world.facts(C)
    world.db.record_topic_status(B, "queued")
    _run(world, monkeypatch, made, []).run_cycle(None, dry_run=True)
    assert made == [B, C]


def test_your_bump_goes_first_whatever_its_state(world, monkeypatch):
    for tid in (A, B):
        world.pictures(tid)
        world.facts(tid)
    world.db.bump_topic(C)
    made, searched = [], []
    _run(world, monkeypatch, made, searched, after=world.pictures).run_cycle(None, dry_run=True)
    assert made == [C] and searched[:1] == [C]


def test_a_day_is_never_lost_to_the_gate(world, monkeypatch):
    """With nothing in the queue the run still looks for pictures for every topic until one has them (production
    2026-12-19: a topic never looked at was found 16 pictures at run start). The last one tried is the one found."""
    made, searched = [], []
    order = [t["id"] for t in world.db.ranked_topics()]
    _run(world, monkeypatch, made, searched,
         after=lambda tid: world.pictures(tid) if tid == order[-1] else None).run_cycle(None, dry_run=True)
    assert made == [order[-1]] and list(dict.fromkeys(searched)) == order


def test_the_order_drops_no_topic_and_puts_the_hopeful_waiting_ones_first():
    kinds = [ti.IN, ti.FACTS, ti.APPROVE, ti.UNMEASURED, ti.SHORT, ti.RIGHTS, ti.IDENTITY, ti.UNREADABLE]
    for seed in range(50):
        rng = random.Random(seed)
        topics = [{"id": str(i), "priority": rng.choice([0, 0, 0, 5])} for i in range(12)]
        states = {t["id"]: ti.Intake(rng.choice(kinds)) for t in topics}
        out = ti.in_order(topics, states)
        assert sorted(t["id"] for t in out) == sorted(t["id"] for t in topics)
        rest = [kinds.index(states[t["id"]].kind) for t in out if not t["priority"]]
        assert rest == sorted(rest) and all(t["priority"] for t in out[:len(out) - len(rest)])


def test_an_empty_day_says_what_the_topics_wait_for(world, monkeypatch):
    world.pictures(A, 2)
    coordinator = _run(world, monkeypatch, [], [])
    with pytest.raises(QueueEmpty) as said:
        coordinator.run_cycle(None, dry_run=True)
    assert str(said.value) == (
        "3 topics wait for pictures or proven facts (2 pictures not looked for yet, 1 too few pictures).")


def test_a_topic_set_aside_for_its_facts_never_starts_one_without_pictures(world, monkeypatch):
    """The next topic was started by its place alone: one without pictures failed and was set aside too."""
    world.pictures(A)
    world.db.bump_topic(A)

    def produce(topic, run_id, *a, **k):
        assert ti.pictures(topic["id"]).ready, f"{topic['id']} was started without pictures"
        raise fact_sheet.FactStarvedTopicError("only 2 facts")
    coordinator = _run(world, monkeypatch, [], [])
    coordinator._produce_and_publish = produce
    with pytest.raises(QueueEmpty):
        coordinator.run_cycle(None, dry_run=True)
    assert world.db.get_topic_by_id(A)["status"] == "fact_starved"
    assert world.db.get_topic_by_id(B)["status"] == world.db.get_topic_by_id(C)["status"] == "queued"


def test_a_run_by_name_a_review_a_booking_and_a_post_never_ask_the_gate(world, monkeypatch):
    """Nothing already approved, booked, in review or in production waits: only selection, the nightly pass, the ideas
    count and the screens name the gate, and a named run works with it broken."""
    world.pictures(A)
    made = []
    coordinator = _run(world, monkeypatch, made)
    for name in ("state", "states", "in_order", "pictures"):
        monkeypatch.setattr(ti, name, lambda *a, _n=name, **k: pytest.fail(f"topic_intake.{_n} was asked"))
    coordinator.run_cycle(A, dry_run=True, named=True)
    assert made == [A]
    asks = {p.name for p in Path(ti.__file__).parent.glob("*.py") if "topic_intake" in p.read_text(encoding="utf-8")}
    assert asks == {"topic_engine.py", "control.py", "asset_pipeline.py", "cadence.py", "idea_pool.py",
                    "ideas.py", "queue_page.py",   # rc93: an idea is no topic yet; its gate asks the same picture rule
                    "ideas.py", "queue_page.py",   # rc93: an idea is no topic yet; its gate asks the same picture rule
                    "telegram_images.py",   # rc97: a fetch's answer says how many pictures the set has and needs
                    "autopilot.py", "recovery.py", "day_worker.py", "daily_message.py"}   # rc98: what starts, and which topic is worked on
    source = Path(main.__file__).read_text(encoding="utf-8")
    users = {source[:i].rsplit("\n    def ", 1)[1].split("(")[0] if source[:i].rfind("\n    def ") > source[:i].rfind(
        "\ndef ") else source[:i].rsplit("\ndef ", 1)[1].split("(")[0]
        for i in range(len(source)) if source.startswith("import topic_intake", i)}
    assert users == {"run_cycle", "prebuild_candidates", "prebuild_sheets", "main"}


# ------------------------------------------------------------------------------------------------ the nightly pass

def _night(world, monkeypatch, result="nothing"):
    """The picture searches of a night at 09:00 UTC with the daily run far off; `result`: what each search does."""
    monkeypatch.setattr(ap, "documentary_step_fits", lambda seconds, now=None: True)
    monkeypatch.setattr("src.image_review._verdicts", lambda *a, **k: pytest.fail("the model was asked"))
    searched = []

    def fetch(tid, *a, **k):
        searched.append(tid)
        if result == "complete":
            _edit(world, tid, **{ti.SEARCH_COMPLETE: datetime.now(UTC).isoformat()})
        elif result == "held":
            ap._fetch_rate_limited = True
            monkeypatch.setattr(ap, "rate_limit_hold", lambda now=None: datetime.now(UTC) + timedelta(hours=1))
        return True
    monkeypatch.setattr(ap, "_fetch", fetch)
    return searched


def _topics(n):
    return [{"id": f"t{i}", "title": f"T{i}", "priority": 0} for i in range(n)]


def test_a_night_looks_for_at_most_four_topics_one_after_the_other(world, monkeypatch):
    searched = _night(world, monkeypatch)
    ti.look_for_pictures(_topics(10))
    assert list(dict.fromkeys(searched)) == ["t0", "t1", "t2", "t3"]


def test_bumped_then_near_anniversary_then_never_searched_then_the_oldest(world, monkeypatch):
    old = (NOW - timedelta(days=80)).isoformat()
    older = (NOW - timedelta(days=90)).isoformat()
    topics = _topics(6)
    for tid, at in (("t0", old), ("t1", older), ("t5", old)):
        _edit(world, tid, images=[], pool_fetched_at=at)
    topics[5]["priority"] = 3
    monkeypatch.setattr("src.anniversaries.upcoming", lambda t, day, lead: [{"days": 1}] if t["id"] == "t3" else [])
    assert [t["id"] for t in ti.due_for_search(topics, now=NOW)] == ["t5", "t3", "t2", "t4", "t1", "t0"]


def test_a_complete_empty_search_rests_a_month_and_a_cut_one_is_tried_the_next_night(world, monkeypatch):
    topic = _topics(1)
    for result, kind in (("nothing", ti.UNMEASURED), ("complete", ti.SHORT)):   # timeout or no network; to the end
        _night(world, monkeypatch, result)
        ti.look_for_pictures(topic)
        assert ti.pictures("t0").kind == kind
        _edit(world, "t0", pool_fetched_at=(datetime.now(UTC) - timedelta(days=1)).isoformat())
        assert bool(ti.due_for_search(topic)) is (kind == ti.UNMEASURED)
    assert ti.due_for_search(topic, now=datetime.now(UTC) + timedelta(days=31)) == topic


def test_a_failed_search_leaves_the_last_complete_one_standing(world, monkeypatch):
    done = (datetime.now(UTC) - timedelta(days=40)).isoformat()
    _edit(world, "t0", images=[], pool_fetched_at=done)            # a record from before the mark: its date counts
    _night(world, monkeypatch)
    ti.look_for_pictures(_topics(1))
    credits = load_credits(world.assets / "t0")
    assert credits[ti.SEARCH_COMPLETE] == done and credits["pool_fetched_at"] > done
    assert ti.pictures("t0").kind == ti.SHORT


def test_a_topic_held_for_its_subject_page_waits_for_you_and_is_looked_for_once_it_is_set(world, monkeypatch):
    _edit(world, "t0", images=[], fetch_held="no verified subject", pool_fetched_at=NOW.isoformat())
    assert ti.pictures("t0").kind == ti.IDENTITY and ti.due_for_search(_topics(1)) == []
    ti.release_hold("t0")
    assert ti.pictures("t0").kind == ti.UNMEASURED and ti.due_for_search(_topics(1)) == _topics(1)


def test_a_wikimedia_pause_stops_the_night_and_the_topics_simply_wait(world, monkeypatch):
    searched = _night(world, monkeypatch, "held")
    ti.look_for_pictures(_topics(5))
    assert searched == ["t0"] and all(ti.pictures(f"t{i}").kind == ti.UNMEASURED for i in range(5))
    ti.look_for_pictures(_topics(5))
    assert searched == ["t0"]


def test_no_search_starts_that_could_run_into_the_daily_run(world, monkeypatch):
    searched = _night(world, monkeypatch)
    asked = []
    monkeypatch.setattr(ap, "documentary_step_fits", lambda seconds, now=None: asked.append(seconds) or False)
    ti.look_for_pictures(_topics(3))
    assert searched == [] and asked[0] >= config.PHOTO_POOL_FETCH_PASSES * ap.FETCH_TIMEOUT


def test_a_set_that_only_lacks_its_approval_gets_the_review_first_and_asks_no_model(world, monkeypatch):
    """Development 2026-12-24: four topics had 14 to 17 judged pictures and were never approved."""
    world.pictures(A, 12, reviewed=False)
    monkeypatch.setattr("src.photo_pool.assess", lambda images: {"holds": [], "problems": []})
    searched = _night(world, monkeypatch)
    ti.look_for_pictures([world.db.get_topic_by_id(A)])
    assert ti.pictures(A).ready and searched == []


def test_a_set_you_decided_on_is_never_searched(world, monkeypatch):
    world.pictures(A, 3, by="operator")
    _edit(world, A, pool_fetched_at=(datetime.now(UTC) - timedelta(days=300)).isoformat())
    assert ti.due_for_search([world.db.get_topic_by_id(A)]) == []


def _share_alike(world, tid, alike, free, by="operator", **fields):
    """An approved set, searched ten days ago, of `alike` CC BY-SA photos and `free` others."""
    world.pictures(tid, alike + free, by=by)
    images = load_credits(world.assets / tid)["images"]
    for image in images[:alike]:
        image.update(license="CC BY-SA 4.0", license_url="https://creativecommons.org/licenses/by-sa/4.0/")
    _edit(world, tid, images=images, pool_fetched_at=(datetime.now(UTC) - timedelta(days=10)).isoformat(), **fields)
    return world.db.get_topic_by_id(tid)


def test_a_set_only_the_share_alike_rule_left_short_is_searched_once_whatever_its_rest(world, monkeypatch):
    """Review N3 and N4: a set you approved was never searched again, one the review approved only after the month."""
    yours, reviews = _share_alike(world, A, 5, 6), _share_alike(world, B, 5, 6, by="vision")
    short = _share_alike(world, C, 2, 3, by="vision")                    # short before the rule too: the month's rest
    assert ti.due_for_search([yours, reviews, short]) == [yours, reviews]
    for tid in (A, B):
        _edit(world, tid, **{ti.SEARCH_COMPLETE: datetime.now(UTC).isoformat(), ti.OPEN_ONLY: True})
    assert ti.due_for_search([yours, reviews, short]) == []
    assert ti.due_for_search([yours], now=datetime.now(UTC) + timedelta(days=31)) == [yours]     # then as the others
    _edit(world, A, reviewed=False)                                      # you took its approval back
    assert ti.due_for_search([yours], now=datetime.now(UTC) + timedelta(days=31)) == []


@pytest.mark.parametrize("accepted", [True, False])
def test_a_night_adds_found_pictures_to_a_set_you_approved_and_changes_nothing_of_yours(
        world, monkeypatch, capsys, accepted):
    import numpy as np
    from PIL import Image

    from scripts import fetch_commons_images as fetch
    from src.image_review import PhotoVerdict
    topic = _share_alike(world, A, 5, 6, review_note="Approved by you")
    from src.storyboard import generate_storyboard
    monkeypatch.chdir(world.tmp)
    generate_storyboard(A, world.assets / A)
    board = (world.assets / A / "storyboard.json").read_bytes()
    gone = world.assets / A / "gone.png"
    Image.fromarray(np.random.default_rng(1003).integers(0, 256, (48, 64, 3), dtype=np.uint8)).save(gone)
    from src.photo_pool import signature
    row = {"file": "gone.png", "title": "File:Another name.jpg", "operator_drop": "r", **signature(gone)}
    gone.unlink()
    _edit(world, A, rejected_by_review=[row, {"file": "old.png", "title": "File:Old.jpg", "operator_drop": "r"}])
    before = load_credits(world.assets / A)
    _night(world, monkeypatch)
    looked = []

    def verdicts(topic, folder, images, cross_batch=True, subjects=None):
        looked.extend(im["title"] for im in images)
        return {i: PhotoVerdict(index=i, shows_topic="yes" if accepted else "no", usable=True, safe=True, reason="x",
                                quality=4, depiction="original")
                for i in range(1, len(images) + 1)}
    monkeypatch.setattr("src.image_review._verdicts", verdicts)
    found = [{"title": f"File:Found {i}.jpg", "description": "Pavlopetri", "categories": [], "relevance": 2,
              "license": "CC0", "source_url": f"https://commons.wikimedia.org/wiki/File:Found_{i}.jpg", "artist": "Ann",
              "download_url": f"https://upload.wikimedia.org/{i}.jpg", "width": 3000, "height": 3000} for i in range(4)]
    monkeypatch.setattr(fetch, "search", lambda *a, **k: [{"title": "x"}])
    monkeypatch.setattr(fetch, "search_graded", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "candidates", lambda pages, *a, **k: [dict(c) for c in found] if pages else [])
    monkeypatch.setattr(fetch, "best_first", lambda cands, *a, **k: list(cands))
    monkeypatch.setattr("src.commons.topic_anchor", lambda *a, **k: None)
    monkeypatch.setattr("src.photo_queries.query_plan", lambda spec: (["Pavlopetri"], ["pavlopetri"], {"qid": "Q1"}))

    def download(url, dest, **k):
        pixels = np.random.default_rng(1000 + int(url[-5])).integers(0, 256, (48, 64, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(dest)
        return 3000, 3000
    monkeypatch.setattr(fetch, "download_jpeg", download)
    monkeypatch.setattr(fetch, "stored", lambda dest: dest)
    monkeypatch.setattr(ap, "_fetch", lambda tid, folder, target=None, **mode: fetch.fetch_topic(
        topic, {"queries": ["Pavlopetri"], "keywords": ["pavlopetri"], "museums": False, "exclude": []},
        **({"target_images": target} if target else {}), assets_dir=folder, **mode) >= 0)
    assert ti.look_for_pictures([topic]) == [A]
    after = load_credits(world.assets / A)
    assert (after["reviewed"], after["reviewed_by"], after["review_note"]) == (True, "operator", "Approved by you")
    hashes = ("source_sha256", "phash", "dhash", "hash_flat")
    plain = [{k: v for k, v in im.items() if k not in hashes} for im in after["images"]]
    assert plain[:11] == [{k: v for k, v in im.items() if k not in hashes} for im in before["images"]]
    assert len(plain) == 14 and looked == [c["title"] for c in found[:3]]   # the fourth is one you dropped, renamed
    assert "1 picture(s) you dropped have no stored hash" in capsys.readouterr().out
    assert (world.assets / A / "storyboard.json").read_bytes() == board
    assert ti.pictures(A).ready is accepted and ti.due_for_search([topic]) == []


def test_the_topics_the_rule_emptied_are_named_once_and_quietly(world, monkeypatch):
    topics = [_share_alike(world, A, 5, 6), _share_alike(world, B, 2, 3), _share_alike(world, C, 2, 9)]
    sent = []

    def notify(text, section=None, key=None, actions=None):
        sent.append((text, section))
        return len(sent) > 1
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    assert ti.say_rule(world.db, notify, topics) == []                                 # not sent: tried again
    assert ti.say_rule(world.db, notify, topics) == [A] and ti.say_rule(world.db, notify, topics) == []
    text, section = sent[-1]
    assert len(sent) == 2 and section == "info" and "1 topic that was ready now waits" in text
    assert f"{topics[0]['title']}: has 6" in text and topics[1]["title"] not in text and topics[2]["title"] not in text


def test_one_waiting_topic_a_night_is_researched_after_the_next_three_and_never_rings(world, monkeypatch):
    for tid in (A, B, C):
        world.pictures(tid)
    for tid in (A, B):
        world.facts(tid)
    built, rung = [], []
    monkeypatch.setattr(main, "prebuild_candidates", lambda db, n, waiting=0, real=main.prebuild_candidates:
                        real(db, 2, waiting))                    # the next two are in the queue; one more waits
    monkeypatch.setattr("src.visual_engine.VisualEngine.get_scene_sequence", lambda self, t: ["x"])

    def build(topic):
        built.append(topic["id"])
        raise fact_sheet.FactStarvedTopicError("only 3 verified facts")
    monkeypatch.setattr(fact_sheet, "build", build)
    bot = SimpleNamespace(notify=lambda *a, **k: rung.append(a))
    main.prebuild_sheets(world.db, bot)
    assert built == [C] and rung == [] and world.state(C).failed
    main.prebuild_sheets(world.db, bot)
    assert built == [C]                                          # recorded: not paid for again each night


# ------------------------------------------------------------------------------------------------ the fetch script

def _fetch_pictures(world, monkeypatch, download=None, search=None):
    from scripts import fetch_commons_images as fetch
    cand = {"title": "File:Pavlopetri.jpg", "description": "Pavlopetri", "categories": [], "relevance": 2,
            "license": "CC0", "source_url": "https://commons.wikimedia.org/wiki/File:Pavlopetri.jpg",
            "download_url": "https://upload.wikimedia.org/p.jpg", "width": 3000, "height": 3000}
    monkeypatch.setattr(fetch, "search", search or (lambda *a, **k: [{"title": cand["title"]}]))
    monkeypatch.setattr(fetch, "search_graded", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "candidates", lambda pages, *a, **k: [dict(cand)] if pages else [])
    monkeypatch.setattr(fetch, "best_first", lambda cands, *a, **k: list(cands))
    monkeypatch.setattr("src.museum_sources.search_all", lambda *a, **k: [])
    monkeypatch.setattr("src.commons.topic_anchor", lambda *a, **k: None)
    monkeypatch.setattr("src.photo_queries.query_plan", lambda spec: (["Pavlopetri"], ["pavlopetri"], {"qid": "Q1"}))

    def refuse(*a, **k):
        raise download
    monkeypatch.setattr(fetch, "download_jpeg", refuse)
    spec = {"queries": ["Pavlopetri"], "keywords": ["pavlopetri"], "exclude": ["film"], "museums": False}
    fetch.fetch_topic({"id": "t0", "title": "Pavlopetri"}, spec, assets_dir=world.assets)
    return load_credits(world.assets / "t0").get(ti.SEARCH_COMPLETE)


def _http(code):
    response = requests.Response()
    response.status_code = code
    return requests.HTTPError(str(code), response=response)


@pytest.mark.parametrize("download, complete", [
    (ValueError("too small"), True), (_http(404), True),
    (requests.ConnectionError("no network"), False), (requests.Timeout("slow"), False), (_http(503), False),
    (commons.RateLimited("HTTP 429"), False)])
def test_only_a_search_that_ran_to_its_end_is_marked_complete(world, monkeypatch, download, complete):
    assert bool(_fetch_pictures(world, monkeypatch, download)) is complete


def test_a_search_the_network_refused_is_not_marked_complete(world, monkeypatch):
    def offline(*a, **k):
        raise requests.ConnectionError("no network")
    with pytest.raises(requests.ConnectionError):
        _fetch_pictures(world, monkeypatch, ValueError("x"), search=offline)
    assert not load_credits(world.assets / "t0").get(ti.SEARCH_COMPLETE)


# ------------------------------------------------------------------------------------------------ counts and words

def test_queue_shows_the_two_lists_each_waiting_topic_with_its_reason(world):
    world.pictures(B)
    world.facts(B)
    world.pictures(C, 2)
    text, _ = _queue(world.db, world.assets)
    assert "<b>1 topic is ready</b>, 2 wait: 2 for pictures" in text and "2. Topic 2 · 🟢 ready" in text
    assert "3. Topic 3 · pictures 2 of 9" in text
    assert "1. Topic 1 · no pictures yet" in text


def _panel(db):
    return {c["key"]: c for c in notice_conditions._queue(db)}


def test_the_queue_running_empty_is_said_early_and_a_waiting_topic_never(world, monkeypatch):
    monkeypatch.setattr(ti, "LOW_QUEUE", 1)
    for tid in (A, B):
        world.pictures(tid)
        world.facts(tid)
    control.ready_pools(world.db, world.db.list_all_topics())    # counted, as a running bot has them
    assert _panel(world.db) == {}                                # two ready, one waits: nothing is said
    world.db.archive_topics([B], "x")
    [item] = _panel(world.db).values()
    assert item["title"] == "The queue is running empty" and "Only 1 topic is ready to be made" in item["body"]


def test_the_early_warning_is_at_three_topics(db):
    ready = {str(i): ti.Intake(ti.IN) for i in range(4)}
    assert control.low_queue(db, ready, {}) == ""
    ready["3"] = ti.Intake(ti.SHORT)
    assert control.low_queue(db, ready, {}) == "Only 3 topics are ready to be made."
    # one on hold is not ready: Home, Queue, Ideas and this message count the same (2026-12-26)
    assert control.low_queue(db, ready, {"0": "held"}) == (
        "Only 2 topics are ready to be made (1 more on hold: Queue says why).")


def test_adding_a_topic_says_it_waits_and_what_for(world, monkeypatch):
    monkeypatch.setattr(control, "_add_topic_to_bank", lambda db, title, **k: (A, "", {}))
    handle = control.make_command_handler(world.db, lambda: None, lambda **kw: "", assets_dir=world.assets)
    text, buttons = handle("add", "Topic 1")
    assert "joins the queue with at least 9 usable pictures and at least 6 proven facts" in text
    assert "to topic queue!" not in text
    labels = [b["text"] for row in buttons for b in row]
    assert "🔎 Find its pictures now" in labels and max(map(len, labels)) <= 28
    world.db.archive_topics([A], "x")
    reply = handle("requeue", A)
    assert "restored to the queue" not in reply and "⏳ It waits: pictures not looked for yet" in reply


def test_no_idea_search_runs_by_itself_whatever_the_environment_says():
    """Review H2, ruled 2026-12-25: the scheduled search is gone, with every setting that could turn it on again."""
    source = Path(main.__file__).read_text(encoding="utf-8")
    root = Path(main.__file__).parent
    assert source.count("_proposal_trigger(") == 3                       # its definition and the two Ideas buttons
    for name in ("TOPIC_QUEUE_FLOOR", "TOPIC_NIGHTLY_PROPOSALS", "TOPIC_PROPOSAL_TIME", "TOPIC_RESEARCH_RUNS_PER_WEEK"):
        assert not hasattr(config, name) and name not in source
        assert name not in (root / ".env.example").read_text(encoding="utf-8")
    from src import topic_policy
    assert not hasattr(topic_policy, "nightly_proposals")


def test_one_press_of_ideas_is_recorded_and_stands_inside_the_monthly_cap(world, monkeypatch):
    """Review H2: its calls went to the billed key beside the caps and were in no record."""
    from src import free_llm, gemini, topic_proposer
    from src.operator_jobs import Refusal
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: world.db)
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 1.0)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(gemini, "available", lambda: True)
    monkeypatch.setattr(topic_proposer, "BANK", world.db.topic_bank_file)   # never the real bank's lock (data/topics)
    monkeypatch.setattr(topic_proposer, "_bank", lambda: {"topics": []})
    asked = []

    def post(body, **k):
        asked.append(body)
        text = "Notes." if body.get("tools") else '{"topics": []}'
        block = {"type": "text", "text": text, "annotations": [{"type": "url_citation", "url": "https://a.example/x"}]}
        return {"steps": [{"type": "model_output", "content": [block]}],
                "usage": {"total_input_tokens": 100_000, "total_output_tokens": 100_000}}
    monkeypatch.setattr(gemini, "_post", post)
    monkeypatch.setattr(gemini, "_resolve", lambda url: url)
    monkeypatch.setattr(free_llm, "_today", lambda: NOW.date())
    assert topic_proposer.propose(world.db) == [] and len(asked) == 2
    assert free_llm._paid_spend("heavy") == pytest.approx(0.9)              # two calls: 2 x (0.075 + 0.375)
    with world.db._conn() as conn:
        rows = [tuple(r) for r in conn.execute("SELECT task, input_tokens FROM llm_usage")]
    assert rows == [("paid-fallback:heavy", 100_000)] * 2
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 0.9)
    with pytest.raises(Refusal, match="monthly cap for heavy AI tasks is reached"):
        topic_proposer.propose(world.db)
    assert len(asked) == 2                                                   # nothing was asked


def test_a_fault_of_the_gate_never_costs_the_day(world, monkeypatch):
    """Review M1: an error in it ended the run, the nightly sheets and the next pick; production's order is kept."""
    world.pictures(B)
    world.facts(B)
    world.db.bump_topic(B)
    first = [t["id"] for t in world.db.ranked_topics()]

    def broken(*a, **k):
        raise TypeError("a fault in the gate")
    monkeypatch.setattr(ti, "states", broken)
    monkeypatch.setattr("src.visual_engine.VisualEngine.get_scene_sequence", lambda self, t: ["x"])
    assert [t["id"] for t in main.prebuild_candidates(world.db, 3, waiting=1)] == first
    from src.topic_engine import TopicEngine
    assert TopicEngine(world.db).get_next_topic()["id"] == B
    made = []
    _run(world, monkeypatch, made).run_cycle(None, dry_run=True)
    assert made == [B]


def test_a_readiness_answer_of_the_wrong_shape_is_an_unreadable_set(world, monkeypatch):
    monkeypatch.setattr(ap, "pool_readiness", lambda *a, **k: {"ready": False})
    assert ti.state(world.db.get_topic_by_id(A)).kind == ti.UNREADABLE


@pytest.mark.parametrize("stuck", ["yours", "model down", "model raises"])
def test_stuck_sets_never_use_up_the_nights_searches(world, monkeypatch, stuck):
    """Review M2: four sets whose review could change nothing took all four places, night after night; one review that
    raised ended the night."""
    searched, topics, looked = _night(world, monkeypatch), _topics(9), []
    for t in topics[:4]:
        world.pictures(t["id"], 12, reviewed=False, unchecked=12, **({"by": "operator"} if stuck == "yours" else {}))

    def verdicts(topic, *a, **k):
        looked.append(topic["id"])
        if stuck == "model raises":
            raise RuntimeError("nonsense")
    monkeypatch.setattr("src.image_review._verdicts", verdicts)
    ti.look_for_pictures(topics, now=NOW)
    assert list(dict.fromkeys(searched)) == ["t4", "t5", "t6", "t7"]
    ti.look_for_pictures(topics, now=NOW + timedelta(days=1))
    assert sorted(set(looked)) == ([] if stuck == "yours" else ["t0", "t1", "t2", "t3"])   # they take turns


def test_one_search_that_fails_never_ends_the_night(world, monkeypatch):
    _night(world, monkeypatch)
    searched = []

    def ensure(topic, *a, **k):
        searched.append(topic["id"])
        raise KeyError("x")
    monkeypatch.setattr(ap, "ensure_pool", ensure)
    ti.look_for_pictures(_topics(6))
    assert len(searched) == 4


def _low(world, monkeypatch, counts):
    """The item after each count of ready topics (None: the read fails): (open, times it asked to ring)."""
    rang, open_ = 0, []
    for i, n in enumerate(counts):
        def read(*a, _n=n, **k):
            if _n is None:
                raise OSError("the database is locked")
            return {str(j): ti.Intake(ti.IN if j < _n else ti.SHORT) for j in range(8)}
        monkeypatch.setattr(control, "intakes", read)
        notice_conditions.sync(world.db, NOW.timestamp() + i * 21600)
        with world.db._conn() as conn:
            rang += conn.execute("SELECT COUNT(*) FROM notifications WHERE dedupe_key = 'cond:low-queue' AND "
                                 "push_pending = 1").fetchone()[0]
            conn.execute("UPDATE notifications SET push_pending = 0")
        open_.append(notifications.has_open(world.db, control.LOW_QUEUE_KEY))
    return open_, rang


def test_the_warning_opens_at_three_and_closes_only_at_six(world, monkeypatch):
    """Review M3: a count that went 3, 4, 3 each day closed and opened the item, and rang, every day."""
    assert _low(world, monkeypatch, [4, 3, 4, 3, 5, 3, 5]) == ([False] + [True] * 6, 1)
    assert _low(world, monkeypatch, [6, 5, 4]) == ([False] * 3, 0)


def test_none_left_rings_again_and_one_more_ready_does_not(world, monkeypatch):
    """rc92 messages, review B2: from two ready topics to none is a new matter, heard the evening before."""
    assert _low(world, monkeypatch, [2, 1, 0]) == ([True] * 3, 2)
    assert _low(world, monkeypatch, [0, 1, 2, 0, 0]) == ([True] * 5, 1)   # each time none is left, once


def test_a_failed_read_neither_closes_the_warning_nor_rings_it_again(world, monkeypatch):
    """Review M4: the failed read kept the item of an earlier name, so this one closed and rang again."""
    assert _low(world, monkeypatch, [2, None, 2, None, 2]) == ([True] * 5, 1)


def test_after_a_run_that_looked_the_reasons_are_the_ones_that_hold_now(world, monkeypatch):
    """Review L1: it said "3 pictures not looked for yet" right after looking for all three."""
    coordinator = _run(world, monkeypatch, [], [], after=lambda tid: _edit(
        world, tid, images=[], **{ti.SEARCH_COMPLETE: datetime.now(UTC).isoformat()}))
    with pytest.raises(QueueEmpty) as said:
        coordinator.run_cycle(None, dry_run=True)
    assert "(3 too few pictures)" in str(said.value)


def test_approved_sets_a_video_cannot_use_are_named_as_that_and_never_as_missing(world, monkeypatch):
    """Review L1, and the wider protection of the deleted r4 F10 test: three approved sets whose unchecked pictures
    could not be looked at were "No queued topic has an approved photo pool"."""
    for tid in (A, B):
        world.pictures(tid, 12, unchecked=12)
        world.facts(tid)
    world.pictures(C, 2)
    monkeypatch.setattr("src.image_review.screen_unchecked", lambda *a, **k: 0)
    coordinator = _run(world, monkeypatch, [], [])
    with pytest.raises(QueueEmpty) as said:
        coordinator.run_cycle(None, dry_run=True)
    text = str(said.value)
    assert "These approved photo sets cannot make a video (Topic 1: approved" in text and "Topic 2" in text
    assert "1 topic waits for pictures or proven facts (1 too few pictures)" in text
    assert "no approved" not in text.lower()


def test_duplicates_and_weak_pictures_never_make_the_nine(world):
    """The wider protection of the deleted image-gate test: the same photo twice, or one judged off the subject."""
    world.pictures(A, 12)
    images = load_credits(world.assets / A)["images"]
    for i in (9, 10, 11):
        images[i]["vision_review"] = {"shows_topic": "no", "usable": True, "safe": True}
    _edit(world, A, images=images)
    assert ti.pictures(A).ready
    (world.assets / A / images[8]["file"]).write_bytes((world.assets / A / images[0]["file"]).read_bytes())
    seen = ti.pictures(A)
    assert (seen.kind, seen.have) == (ti.SHORT, 8)


def test_a_topic_whose_research_failed_is_tried_before_any_picture_search(world, monkeypatch):
    """Review L4: it came last, after a search for every waiting topic."""
    world.pictures(C)
    fact_sheet.note_rebuild_refused(C, "5 facts")
    made, searched = [], []
    _run(world, monkeypatch, made, searched).run_cycle(None, dry_run=True)
    assert made == [C] and searched == []


def test_no_search_is_dated_the_year_one(world, monkeypatch):
    """Review L6: a set reviewed before search dates were kept was written 0001-01-01, which breaks date arithmetic."""
    _edit(world, "t0", images=[], review_note="Vision review 2026-10-22: kept 0 of 1")
    _night(world, monkeypatch)
    ti.look_for_pictures(_topics(1))
    assert load_credits(world.assets / "t0")[ti.SEARCH_COMPLETE] == "2026-01-01T00:00:00+00:00"
    assert ti.last_complete_search({ti.SEARCH_COMPLETE: "0001-01-01T00:00:00+00:00"}) == ti.LONG_AGO


def test_a_run_makes_no_search_the_months_complete_one_left_empty_handed(world, monkeypatch):
    """Review: the month's rest held at night only, so on each day without a ready topic every short set was searched
    again. Named, or after its subject page is set, a topic is searched as before."""
    two_days = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    for tid in (A, B, C):
        _edit(world, tid, images=[], pool_fetched_at=two_days, pool_fetch_added=0, **{ti.SEARCH_COMPLETE: two_days})
    searched = []
    coordinator = _run(world, monkeypatch, [], searched)
    with pytest.raises(QueueEmpty):
        coordinator.run_cycle(None, dry_run=True)
    assert searched == []
    coordinator.run_cycle(A, dry_run=True, named=True)
    assert searched == [A]
    ti.release_hold(B)
    with pytest.raises(QueueEmpty):
        coordinator.run_cycle(None, dry_run=True)
    assert searched == [A, B]


def test_too_few_facts_rests_a_week_and_off_the_subject_two_months(world, monkeypatch):
    """Review: a night whose pages did not answer kept a topic from being researched for 60 days."""
    monkeypatch.setattr("src.visual_engine.VisualEngine.get_scene_sequence", lambda self, t: ["x"])
    for error, day, again in ((fact_sheet.FactStarvedTopicError, 6, False), (fact_sheet.FactStarvedTopicError, 8, True),
                              (fact_sheet.OffSubjectSheetError, 8, False)):
        world.pictures(A)

        def build(topic, _e=error):
            raise _e("x")
        monkeypatch.setattr(fact_sheet, "build", build)
        main.prebuild_sheets(world.db, SimpleNamespace(notify=lambda *a, **k: None))
        path = fact_sheet._rebuild_refused_path(A)
        mark = json.loads(path.read_text(encoding="utf-8"))
        mark["at"] = (datetime.now(UTC) - timedelta(days=day)).isoformat()
        path.write_text(json.dumps(mark), encoding="utf-8")
        assert fact_sheet.rebuild_refused_recently(A) is not again
        path.unlink()


def _too_busy(world, monkeypatch, asked):
    """The real _fetch over a fetch script whose Commons search is too busy (25 December: HTTP 200, no pictures)."""
    monkeypatch.setattr(ap, "_fetch", world.fetch)

    def script(cmd, **k):
        asked.append(cmd[cmd.index("--topic-id") + 1])
        return SimpleNamespace(returncode=ap.FETCH_SHORT_EXIT, stderr="",
                               stdout=f"Commons request failed\n{commons.SEARCH_RESTS_LINE}600\n")
    monkeypatch.setattr(ap.subprocess, "run", script)


def test_a_search_that_was_too_busy_is_never_a_complete_one(world, monkeypatch):
    def busy(*a, **k):
        raise requests.RequestException("Wikimedia's search is too busy; try again later.")
    with pytest.raises(requests.RequestException):
        _fetch_pictures(world, monkeypatch, ValueError("x"), search=busy)
    assert not load_credits(world.assets / "t0").get(ti.SEARCH_COMPLETE)
    _night(world, monkeypatch)
    _too_busy(world, monkeypatch, [])
    ti.look_for_pictures(_topics(1))
    credits = load_credits(world.assets / "t0")
    assert ti.pictures("t0").kind == ti.UNMEASURED and "pool_fetch_added" not in credits   # no rest of any length
    assert ti.due_for_search(_topics(1)) == _topics(1)


def test_a_search_that_is_too_busy_ends_the_nights_searches_and_not_its_places(world, monkeypatch):
    _night(world, monkeypatch)
    asked = []
    _too_busy(world, monkeypatch, asked)
    assert ti.look_for_pictures(_topics(9)) == ["t0"] and asked == ["t0"]
    monkeypatch.setattr(ap, "_search_rests_until", datetime.now(UTC) - timedelta(seconds=1))
    ti.look_for_pictures(_topics(9))
    assert len(asked) == 2                                              # its rest over, it is asked again


def test_a_run_that_meets_a_too_busy_search_still_makes_its_day(world, monkeypatch):
    world.db.bump_topic(A)                                              # first, and without pictures
    world.pictures(B)
    world.facts(B)
    made, asked = [], []
    coordinator = _run(world, monkeypatch, made)
    _too_busy(world, monkeypatch, asked)
    coordinator.run_cycle(None, dry_run=True)
    assert made == [B] and asked == [A]
    monkeypatch.setattr(main, "_wait_for_search", lambda owner, rests: None)   # its wait: tests/test_rc92_busy.py
    with pytest.raises(QueueEmpty, match="picture search was too busy just now"):
        coordinator.run_cycle(None, dry_run=True)
    assert asked == [A]                                                 # and no topic after it asks the resting search


# ------------------------------------------------------------------------------------------------ declared sources

LONG = "The Pavlopetri harbour was finished in 1450 by twelve masons working through a single winter."


def test_research_opens_the_pages_the_topic_names_at_their_own_tier(monkeypatch):
    asked = []
    monkeypatch.setattr(free_evidence, "page_text", lambda url: (
        asked.append(url) or f"{LONG} Nothing else is here to read."))
    monkeypatch.setattr(free_evidence, "_subject_articles", lambda topic: [])
    monkeypatch.setattr(free_evidence, "find_article", lambda q: None)
    topic = {"id": "t", "title": "Pavlopetri", "sources": [
        {"title": "NASA", "url": "https://science.nasa.gov/topic"},
        {"title": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Topic"},
        {"title": "UNESCO", "url": "https://whc.unesco.org/en/list/1/"}]}
    quotes, sources = free_evidence.quotes_for(topic, ["pavlopetri"])
    assert asked == ["https://science.nasa.gov/topic"] and sources == [{"title": "NASA", "url": asked[0]}]
    [quote] = quotes
    assert quote["fetch"] == fact_sheet.FETCH_DECLARED and quote["quote"] == LONG and fact_sheet.quote_tier(quote) == 1
    monkeypatch.setattr(free_evidence, "page_text", lambda url: (
        "Access denied. Please enable cookies on 3 devices to go on."))
    assert free_evidence.quotes_for(topic, ["pavlopetri"]) == ([], [])     # it says nothing of the subject


def test_only_sentences_that_name_the_subject_come_from_a_declared_page(monkeypatch):
    """Review H1: a tier 1 guide page gave Avebury, Stonehenge and the parking price as facts about Silbury Hill."""
    monkeypatch.setattr(free_evidence, "page_text", lambda url: (
        "Silbury Hill stands 39 metres high beside the old road. Avebury has 3 stone circles built by several hundred "
        "people. Stonehenge was raised in 2500 BC with 80 bluestones from Wales. The hill car park costs 9 pounds."))
    topic = {"id": "s", "title": "Silbury Hill", "location": {"name": "Silbury Hill", "country": ""},
             "sources": [{"title": "Silbury Hill", "url": "https://www.nps.gov/guide"}]}
    quotes, _ = free_evidence.declared_quotes(topic, ["silbury", "hill"])
    assert [q["quote"] for q in quotes] == ["Silbury Hill stands 39 metres high beside the old road."]


def test_a_page_that_never_ends_is_given_up(monkeypatch):
    """Review L5: each read had its limit, the page as a whole had none."""
    import threading
    import time
    end = threading.Event()

    class Drip:
        status_code, headers = 200, {"Content-Type": "text/html"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

        def close(self):
            return None

        def iter_content(self, size):
            while not end.is_set():
                time.sleep(0.02)
                yield b"x"
    monkeypatch.setattr(free_evidence, "PAGE_SECONDS", 0.3)
    monkeypatch.setattr(free_evidence.url_guard, "follow", lambda *a, **k: Drip())
    threading.Timer(8, end.set).start()                                 # ends the test where nothing else does
    started = time.monotonic()
    free_evidence.page_text("https://slow.example.org/")
    assert time.monotonic() - started < 5
    end.set()


def test_a_declared_doi_takes_its_journals_tier(monkeypatch):
    work = {"title": "Pavlopetri nanotubes", "doi": "https://doi.org/10.1/x", "type": "article",
            "primary_location": {"source": {"type": "journal", "display_name": "Nature"}},
            "abstract_inverted_index": {w: [i] for i, w in enumerate(
                "The Pavlopetri blade holds carbon nanotubes in its steel.".split())}}
    seen = []

    def get(url, **k):
        seen.append(url)
        return SimpleNamespace(status_code=200, json=lambda: {"results": [work]})
    monkeypatch.setattr(free_evidence.requests, "get", get)
    monkeypatch.setattr(free_evidence, "page_text", lambda url: pytest.fail("a publisher's page was asked"))
    quotes, _ = free_evidence.declared_quotes({
        "id": "t", "title": "Pavlopetri", "sources": [{"url": "https://doi.org/10.1/x"}]}, ["pavlopetri"])
    assert seen == ["https://api.openalex.org/works?filter=doi:10.1/x&per-page=1"]
    assert [q["tier"] for q in quotes] == [1]


def test_wikidata_is_one_source_with_wikipedia():
    evidence = [{"url": u, "fetch": "", "quote": "q"} for u in ("https://www.wikidata.org/wiki/Q1",
                                                                 "https://en.wikipedia.org/wiki/Topic")]
    assert fact_sheet.corroborating_sites(evidence) == {"wikipedia.org"}
    assert fact_sheet.tier(evidence[0]["url"]) == 2
    assert ti.authority({"facts": [{"evidence": evidence}]}) == ti.WIKIPEDIA_ONLY
