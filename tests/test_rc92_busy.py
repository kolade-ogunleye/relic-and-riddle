"""A Wikimedia search that is too busy (Commons, 25 December 2026: HTTP 200, "cirrussearch-too-busy-error") raises from
commons._get since 87b6283a. No run, review or post may fail for it: every caller is held to that here, over the real
client and a stand-in network."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests import test_rc92_gate as gate_tests
from tests.test_rc92_gate import A, B, _run

import main
from src import (
    asset_pipeline as ap,
    commons,
    config,
    credits,
    fact_sheet,
    free_evidence,
    geo,
    image_rights,
    photo_queries,
    then_now,
)
from src.db import QueueEmpty

world = gate_tests.world   # its fixture: three queued topics on this test's own folders
BUSY = {"error": {"code": "cirrussearch-too-busy-error", "info": "Search is currently too busy."}}


class Answer:
    status_code, ok, headers = 200, True, {"Content-Type": "application/json; charset=utf-8"}

    def __init__(self, body):
        self.body, self.text = body, json.dumps(body)

    def json(self):
        return self.body

    def raise_for_status(self):
        return None

    def close(self):
        return None


@pytest.fixture
def net(monkeypatch):
    """Every Wikimedia API question is answered "too busy" (`searches`: only the searches, the others found nothing); no
    time passes."""
    state = SimpleNamespace(asked=[], searches=False)

    def get(url, params=None, **k):
        state.asked.append((url, dict(params or {})))
        busy = commons._searches(params) or not state.searches
        return Answer(BUSY if busy else {"query": {"pages": {"1": {
            "title": "Topic 1", "extract": "Topic 1 was built in 1450 by twelve masons in one winter. " * 3}}}})
    monkeypatch.setattr(commons.requests, "get", get)
    monkeypatch.setattr(commons.time, "sleep", lambda s: None)
    monkeypatch.setattr(commons, "_search_rests_until", {})
    monkeypatch.setattr(commons, "_ANCHORS", {})
    monkeypatch.setattr(free_evidence, "_waited_at", None)
    monkeypatch.setattr(fact_sheet, "_unanswered", {})
    return state


TOPIC = {"id": "t", "title": "Pavlopetri", "location": {"name": "Pavlopetri", "country": "Greece"}, "sources": []}


def _beat_images(tmp_path):
    from src import beat_images
    item = SimpleNamespace(beat=1, query="Pavlopetri harbour", keywords=["pavlopetri"], place="", broad="A harbour",
                           outside_topic=True, caption="", subject="", shows="")
    return beat_images._download([item], TOPIC, tmp_path, set(), "b")[0]


def _then_now(tmp_path):
    return then_now.source(TOPIC, tmp_path) or []


def _reconfirm(tmp_path):
    from src import museum_sources
    return museum_sources._commons_pages(titles="File:A.jpg")


CALLERS = {
    "research: the article search": (lambda t: free_evidence.find_article("Pavlopetri"), None),
    "the category search": (lambda t: commons.find_categories("Pavlopetri"), []),
    "the anchor of a widened search": (lambda t: commons.topic_anchor(TOPIC), None),
    "a line's pictures": (_beat_images, []),
    "then and now": (_then_now, []),
    "the map's place": (lambda t: geo.locate(TOPIC), None),
    "a photo search's subject": (lambda t: photo_queries.entity_anchor({"qid": "Q1"}), {}),
    "a subject page's names": (lambda t: "unchecked" in photo_queries.subject_names("Pavlopetri"), True),
    "a credit's short link": (lambda t: credits.find_page_ids(t, [{
        "source_url": "https://commons.wikimedia.org/wiki/File:A.jpg", "license": "CC BY 4.0", "artist": "A"}],
        commons.file_page_ids), 0),
    "a photo's authors": (lambda t: image_rights.creator_qids_from_sdc(987654321), None),
}


@pytest.mark.parametrize("name", CALLERS)
def test_no_caller_of_the_wikimedia_client_fails_for_a_busy_search(net, monkeypatch, tmp_path, name):
    monkeypatch.setattr("src.free_llm.ready", lambda: True)
    monkeypatch.setattr(geo, "available", lambda: True)
    monkeypatch.setattr(geo, "_load_cache", lambda: {})
    monkeypatch.setattr(geo, "find_country", lambda *a, **k: {"polygons": []})
    monkeypatch.setattr(free_evidence, "fetch_openalex_scholarly_evidence", lambda *a, **k: ([], []))
    monkeypatch.setattr("src.museum_sources.cached_search", lambda *a, **k: [])
    call, expected = CALLERS[name]
    got = call(tmp_path)
    assert net.asked, "it asked nothing, so this proves nothing"
    assert got == expected


@pytest.mark.parametrize("minutes", [10, 30, 120])
def test_known_picture_pause_reports_the_real_delay_before_taking_any_action(world, monkeypatch, minutes):
    from scripts import fetch_commons_images as child
    from src import telegram_images

    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {A: {"queries": ["Topic 1"]}})
    monkeypatch.setattr(commons, "search_rest_seconds", lambda: minutes * 60 - 1)
    monkeypatch.setattr(ap, "rate_limit_hold", lambda: None)
    monkeypatch.setattr(child, "reconfirm_held", lambda *a, **k: pytest.fail("entered reconfirmation"))
    monkeypatch.setattr(child, "fetch_topic", lambda *a, **k: pytest.fail("searched"))
    monkeypatch.setattr("src.image_review.screen_unchecked", lambda *a, **k: pytest.fail("screened"))
    from src import topic_intake
    seen = topic_intake.pictures(A, world.assets)
    with pytest.raises(ValueError, match=f"about {minutes} minutes") as held:
        telegram_images.fetch_images(world.db, world.assets, A)
    assert f"It has {seen.have} usable picture" in str(held.value)
    assert f"{seen.need} are needed." in str(held.value)


def test_the_bots_fetch_says_the_search_is_too_busy(world, net, monkeypatch):
    from src import telegram_images
    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {A: {
        "queries": ["Topic 1"], "keywords": ["topic"], "exclude": ["film"], "museums": False}})
    looked = []   # rc96: what was found before the search refused is rated all the same
    monkeypatch.setattr("src.image_review.screen_unchecked", lambda topic, folder: looked.append((topic["id"], folder)))
    with pytest.raises(ValueError, match="search is too busy just now. What was found is kept. Fetch again in"):
        telegram_images.fetch_images(world.db, world.assets, A)
    assert looked == [(A, world.assets / A)]


def test_a_run_whose_article_search_is_too_busy_goes_on(world, net, monkeypatch):
    """The review's case: the real research of a real run. The place's article is optional and looked up by a search; it
    raised, the run failed, its topic was set aside and no other topic was tried."""
    from src.script_engine import ScriptEngine
    net.searches = True
    world.pictures(A)
    monkeypatch.setattr("src.free_llm.enabled", lambda: True)
    monkeypatch.setattr("src.script_engine._ready", lambda: True)
    monkeypatch.setattr(free_evidence, "fetch_openalex_scholarly_evidence", lambda *a, **k: ([], []))
    drafted, made = [], []

    def draft(system, prompt, *a, **k):
        drafted.append("Topic 1 was built in 1450" in prompt)
        raise fact_sheet.FactStarvedTopicError("the model was reached")
    monkeypatch.setattr(fact_sheet.free_llm, "call", draft)

    def produce(topic, run_id, *a, **k):
        engine = ScriptEngine.__new__(ScriptEngine)
        engine._sheets, engine._starved, engine._report = {}, {}, lambda *a: None
        engine._sheet({**topic, "sources": [{"title": "Topic 1", "url": "https://en.wikipedia.org/wiki/Topic_1"}]})
        made.append(topic["id"])
        return {"status": "simulated", "run_id": run_id, "topic_id": topic["id"]}
    coordinator = _run(world, monkeypatch, [])
    coordinator._produce_and_publish = produce
    assert coordinator.run_cycle(None, dry_run=True)["status"] == "simulated"
    assert made == [A] and drafted == [True]                    # the subject's own article was read


# ------------------------------------------------------------------------------------ the subject's own article
class Clock:
    """commons' and free_evidence's time: a sleep moves it."""

    def __init__(self):
        self.now, self.slept = 1000.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def time(self):
        return self.now


@pytest.fixture
def research(world, net, monkeypatch):
    """Real research (fact_sheet.build) whose search for the subject's article is too busy until `answers` rests have
    passed; other evidence gives a model two facts, which alone is "too few"."""
    from src import free_llm
    clock, state = Clock(), SimpleNamespace(answers=99, sheets=0)
    with world.db._conn() as conn:   # names a subject can be told by
        for tid, title in ((A, "Pavlopetri"), (B, "Derinkuyu"), ("03_topic", "Sigiriya")):
            conn.execute("UPDATE topics SET title = ? WHERE id = ?", (title, tid))
    monkeypatch.setattr(commons, "time", clock)
    monkeypatch.setattr(free_evidence, "time", clock)
    monkeypatch.setattr(free_llm, "enabled", lambda: True)
    monkeypatch.setattr("src.script_engine._ready", lambda: True)
    monkeypatch.setattr(free_evidence, "fetch_openalex_scholarly_evidence", lambda *a, **k: ([
        {"url": "https://doi.org/10.1/x", "title": "T", "quote": "Topic 1 is old and it is near the sea.", "tier": 1,
         "fetch": "openalex"}], [{"title": "T", "url": "https://doi.org/10.1/x"}]))

    def get(url, params=None, **k):
        net.asked.append((url, dict(params or {})))
        long = [s for s in clock.slept if s > 500]
        if commons._searches(params) and len(long) < state.answers:
            return Answer(BUSY)
        return Answer({"query": {"search": [{"title": str((params or {}).get("srsearch") or "")}], "pages": {
            "1": {"title": "Pavlopetri", "extract": "Pavlopetri was built in 1450 by twelve men in a winter. " * 3}}}})
    monkeypatch.setattr(commons.requests, "get", get)

    def draft(*a, **k):
        state.sheets += 1
        raise fact_sheet.FactStarvedTopicError("only 2 verified facts")
    monkeypatch.setattr(free_llm, "call", draft)
    state.waits = lambda: [s for s in clock.slept if s > 500]
    return state


def test_the_night_never_marks_a_topic_for_a_search_that_did_not_answer(world, research, monkeypatch):
    """The delta review: the little other evidence gave the 7-day "too few facts" mark: a busy answer kept as "nothing
    found"."""
    for tid in (A, B):
        world.pictures(tid)
    monkeypatch.setattr("src.visual_engine.VisualEngine.get_scene_sequence", lambda self, t: ["x"])
    rang = []
    main.prebuild_sheets(world.db, SimpleNamespace(notify=lambda *a, **k: rang.append(a)))
    assert research.sheets == 0 and rang == [] and len(research.waits()) == 1       # one wait a night, not one a topic
    for tid in (A, B):
        assert not fact_sheet.rebuild_refused_recently(tid) and not world.state(tid).failed
    research.answers = 1                                                              # the search answers now: judged
    commons._search_rests_until.clear()
    main.prebuild_sheets(world.db, SimpleNamespace(notify=lambda *a, **k: rang.append(a)))
    assert research.sheets and fact_sheet.rebuild_refused_recently(A)


def _researching(world, monkeypatch):
    from src.script_engine import ScriptEngine
    tried, made = [], []

    def produce(topic, run_id, *a, **k):
        tried.append(topic["id"])
        engine = ScriptEngine.__new__(ScriptEngine)
        engine._sheets, engine._starved, engine._report = {}, {}, lambda *a: None
        engine._sheet(topic)
        if topic["id"] in engine._starved:
            raise engine._starved[topic["id"]]
        made.append(topic["id"])
        return {"status": "simulated", "run_id": run_id, "topic_id": topic["id"]}
    coordinator = _run(world, monkeypatch, [], [])
    coordinator._produce_and_publish = produce
    return coordinator, tried, made


def test_a_run_never_sets_a_topic_aside_for_a_search_that_did_not_answer(world, research, monkeypatch):
    from src import notifications
    for tid in (A, B):
        world.pictures(tid)
    coordinator, tried, made = _researching(world, monkeypatch)
    result = coordinator.run_cycle(None, dry_run=True)
    assert result["status"] == main.WAITED and sorted(tried) == [A, B] and made == []   # each once, never in a circle
    assert len(research.waits()) == 1
    assert {world.db.get_topic_by_id(t)["status"] for t in (A, B)} == {"queued"}
    [item] = [i for i in notifications.open_items(world.db) if i["dedupe_key"] == main.RESEARCH_WAIT]
    assert "whose search does not answer just now" in item["body"] and "HTTP 429" not in item["body"]


def test_a_run_goes_on_with_a_topic_that_needs_no_search(world, research, monkeypatch):
    for tid in (A, B):
        world.pictures(tid)
    world.db.bump_topic(A)
    monkeypatch.setattr(fact_sheet, "_rechecked_cards", lambda *a: None)
    with world.db._conn() as conn:
        conn.execute("UPDATE topics SET title = 'Topic 2' WHERE id = ?", (B,))         # as its fact sheet names it
    world.facts(B)
    coordinator, tried, made = _researching(world, monkeypatch)
    coordinator.run_cycle(None, dry_run=True)
    assert tried == [A, B] and made == [B] and world.db.get_topic_by_id(A)["status"] == "queued"


def test_a_search_that_answers_after_its_rest_is_used(world, research, monkeypatch):
    research.answers = 1
    assert free_evidence.subject_article("Topic 1") == "Topic 1" and len(research.waits()) == 1
    commons._search_rests_until.clear()
    research.answers = 99
    with pytest.raises(free_evidence.SearchUnanswered):
        free_evidence.subject_article("Topic 2")
    assert len(research.waits()) == 1                                                 # it has waited already


# ------------------------------------------------------------------------------------------------ a day waits for it
@pytest.fixture
def busy_run(world, monkeypatch):
    """A real run_cycle over the real _fetch; the first `n` fetch scripts meet a search that is too busy, the others
    find 12 pictures. No time passes: a sleep moves the clock."""
    clock = {"passed": timedelta(0)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + clock["passed"]
    monkeypatch.setattr(main, "datetime", Clock)
    monkeypatch.setattr(ap, "datetime", Clock)
    monkeypatch.setattr(main.time, "sleep", lambda s: clock.update(passed=clock["passed"] + timedelta(seconds=s)))
    monkeypatch.setattr("src.asset_pipeline.pool_busy", lambda folder: False)

    def start(n):
        made, asked = [], []
        coordinator = _run(world, monkeypatch, made)
        monkeypatch.setattr(ap, "_fetch", world.fetch)

        def script(cmd, **k):
            tid = cmd[cmd.index("--topic-id") + 1]
            asked.append(tid)
            if len(asked) <= n:
                return SimpleNamespace(returncode=ap.FETCH_SHORT_EXIT, stderr="",
                                       stdout=f"{commons.SEARCH_RESTS_LINE}600\n")
            world.pictures(tid, 12)
            return SimpleNamespace(returncode=0, stderr="", stdout="")
        monkeypatch.setattr(ap.subprocess, "run", script)
        return coordinator, made, asked, clock
    return start


@pytest.mark.parametrize("busy", [1, 2, 3])
def test_a_day_with_nothing_ready_waits_for_a_search_that_is_too_busy(busy_run, world, busy):
    """The review's case: one busy answer ended the day's searches, and the day (development copy: 6 videos, base 9)."""
    from src import notifications
    coordinator, made, asked, clock = busy_run(busy)
    coordinator.run_cycle(None, dry_run=True)
    assert len(made) == 1 and len(asked) == busy + 1
    assert timedelta(minutes=10 * busy) <= clock["passed"] <= timedelta(minutes=10 * busy + 1)
    assert notifications.open_items(world.db) == []                    # its item is closed


def test_the_wait_has_an_end_and_the_day_says_why(busy_run):
    coordinator, made, asked, clock = busy_run(99)
    with pytest.raises(QueueEmpty, match="picture search was too busy just now"):
        coordinator.run_cycle(None, dry_run=True)
    assert made == [] and len(asked) == 4 and clock["passed"] <= main.SEARCH_WAIT_LIMIT


def test_nothing_else_waits_for_it(busy_run, world):
    world.db.bump_topic(A)
    world.pictures(B)
    world.facts(B)
    coordinator, made, _, clock = busy_run(99)
    coordinator.run_cycle(None, dry_run=True)                           # another topic is ready: made at once
    assert made == [B] and clock["passed"] == timedelta(0)
    assert coordinator.run_cycle(A, dry_run=True, named=True)["status"] == "not_ready"
    assert clock["passed"] == timedelta(0)                              # a topic asked for by name: answered at once


def test_after_the_wait_the_run_chooses_from_the_queue_as_it_is_then(busy_run, world, monkeypatch):
    """The delta review: the choice used the queue from before the wait, so a topic dropped meanwhile was made and a
    bumped one was not seen."""
    coordinator, made, asked, _ = busy_run(1)
    first, second, third = [t["id"] for t in world.db.ranked_topics()]
    wait = main._wait_for_search

    def meanwhile(owner, rests):
        world.db.archive_topics([first], "Drop")
        world.db.bump_topic(third)
        wait(owner, rests)
    monkeypatch.setattr(main, "_wait_for_search", meanwhile)
    coordinator.run_cycle(None, dry_run=True)
    assert made == [third] and asked == [first, third]
    assert world.db.get_topic_by_id(first)["status"] == "archived"


@pytest.mark.parametrize("scheduled", [True, False])
def test_a_pause_during_the_wait_ends_the_daily_run_and_no_other(busy_run, world, monkeypatch, scheduled):
    from src import control
    coordinator, made, _, _ = busy_run(1)
    coordinator.scheduled = scheduled
    monkeypatch.setattr(main, "_wait_for_search", lambda owner, rests, real=main._wait_for_search: (
        real(owner, rests), world.db.set_setting(control.PAUSED_KEY, "true")))
    result = coordinator.run_cycle(None, dry_run=True)
    assert (result["status"], len(made)) == (("paused", 0) if scheduled else ("simulated", 1))


def test_the_daily_run_tells_its_worker_that_it_is_the_daily_run():
    source = Path(main.__file__).read_text(encoding="utf-8")
    # a second episode of the day is not the daily run: it does not wait for Commons under its name
    assert 'extra=extra if manual or second or own else ["--scheduled", *(extra or [])]' in source
    assert 'coordinator.scheduled = getattr(args, "scheduled", False)' in source


def test_the_waiting_item_closes_however_the_wait_ends(busy_run, world, monkeypatch):
    from src import notifications
    coordinator, _, _, _ = busy_run(1)

    def died(owner, rests, real=main._wait_for_search):
        real(owner, rests)
        assert notifications.has_open(world.db, main.SEARCH_WAIT_ITEM)
        raise RuntimeError("the database went away")
    monkeypatch.setattr(main, "_wait_for_search", died)
    with pytest.raises(RuntimeError):
        coordinator.run_cycle(None, dry_run=True)
    assert not notifications.has_open(world.db, main.SEARCH_WAIT_ITEM)


def test_the_item_of_a_process_that_died_closes_at_the_next_start(world):
    from src import notifications
    notifications.post(world.db, notifications.INFO, main.SEARCH_WAIT_ITEM, "Waiting for Commons", "x", emoji="🖼")
    coordinator = SimpleNamespace(db=world.db, topic_engine=None)
    main._report_interrupted(coordinator, SimpleNamespace(notify=lambda *a, **k: None))
    assert not notifications.has_open(world.db, main.SEARCH_WAIT_ITEM)


# ------------------------------------------------------------------------------------------------ the idea search


def _ideas(monkeypatch, tasks=None):
    from src import free_llm, gemini, topic_proposer
    from src.llm import current_task
    from src.models import Source
    monkeypatch.setattr(gemini, "available", lambda: True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 0.0)
    monkeypatch.setattr(topic_proposer, "_bank", lambda: {"topics": []})
    monkeypatch.setattr(gemini, "research", lambda *a, **k: (tasks if tasks is not None else []).append(
        current_task()) or ("notes", [Source(title="s", url="https://real.org/a")]))
    monkeypatch.setattr(gemini, "structured", lambda *a, **k: SimpleNamespace(topics=[]))
    return topic_proposer


def test_an_idea_skipped_while_the_search_writes_stays_skipped(db, tmp_path, monkeypatch):
    """The review: propose() had lost its lock and its task label to _billed, so a Skip in its write was undone."""
    import threading
    tasks: list[str] = []
    proposer = _ideas(monkeypatch, tasks)
    monkeypatch.setattr(proposer, "BANK", db.topic_bank_file)
    # Price this simulated search on the date it fit, so it reaches the concurrent Skip.
    monkeypatch.setattr("src.free_llm._today", lambda: datetime(2026, 12, 31).date())
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 1.0)
    db.set_setting(proposer.PENDING_KEY, json.dumps({"old": {"title": "Old idea", "slug": "old"}}))
    read, reads, skips = proposer.pending, [], []

    def pending(d):
        out = read(d)
        reads.append(1)
        if len(reads) == 2:   # between the search's read of the waiting ideas and its write of them
            skips.append(threading.Thread(target=lambda: proposer.skip(d, "old")))
            skips[0].start()
            skips[0].join(2)
        return out
    monkeypatch.setattr(proposer, "pending", pending)
    proposer.propose(db)
    skips[0].join(30)
    assert read(db) == {} and tasks == ["topic_proposals"]


# ------------------------------------------------------------------------------------------------ a cut search
def test_a_busy_category_lookup_is_a_search_cut_short(world, net, monkeypatch):
    """commons.find_categories reads a search that did not answer as "no category": the set was marked searched to the
    end and rested a month, and the topic was remembered as without a category."""
    from scripts import fetch_commons_images as fetch

    from src.topic_intake import SEARCH_COMPLETE
    monkeypatch.setattr(fetch, "search", lambda *a, **k: [])
    monkeypatch.setattr(fetch, "search_graded", lambda *a, **k: [])
    spec = {"queries": ["Pavlopetri"], "keywords": ["pavlopetri"], "exclude": ["film"], "museums": False}
    fetch.fetch_topic({"id": "t0", "title": "Pavlopetri"}, spec, assets_dir=world.assets)
    assert net.asked and commons.search_rest_seconds()
    assert not credits.load_credits(world.assets / "t0").get(SEARCH_COMPLETE) and commons._ANCHORS == {}


def test_a_line_whose_commons_search_is_too_busy_still_asks_the_museums(net, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr("src.museum_sources.cached_search", lambda query, *a, **k: asked.append(query) or [])
    _beat_images(tmp_path)
    assert asked == ["Pavlopetri harbour"]


def test_with_a_limit_of_zero_the_ideas_screen_and_the_button_say_it_is_switched_off(db, monkeypatch):
    """The review: "The $0.00 monthly cap is reached ... it opens again next month" was never going to be true."""
    from src import control
    from src.operator_jobs import Refusal
    proposer = _ideas(monkeypatch)
    monkeypatch.setattr(proposer, "BANK", db.topic_bank_file)
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 0.0)
    with pytest.raises(Refusal, match=r"switched off: the monthly limit for heavy AI tasks is \$0"):
        proposer.propose(db)
    text, _ = control.make_command_handler(db, lambda: None, lambda **kw: "")("cideas", "")
    assert "Checking ideas is switched off" in text and "per proven idea" not in text
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 5.0)
    text, _ = control.make_command_handler(db, lambda: None, lambda **kw: "")("cideas", "")
    assert "per proven idea" in text


@pytest.mark.parametrize("key, title", [("photos-moved-back", "Topics moved back: too few photos for every line"),
                                        ("photos-not-ready", "Photo sets not ready")])
def test_an_item_of_an_earlier_release_that_nothing_sends_any_more_closes_itself(db, key, title):
    from src import notice_conditions, notifications
    notifications.post(db, notifications.INFO, key, title, "x", emoji="🖼")
    assert notifications.has_open(db, key)
    notice_conditions.sync(db)
    assert not notifications.has_open(db, key)
