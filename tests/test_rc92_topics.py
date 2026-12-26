"""The 44 topics of rc92 and what they need: planned days (src/anniversaries.py `season`), the night's larger share
while few topics are ready, their photo searches, and an install on a host that has a queue of its own. No network."""
import contextlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import test_daemon_wiring as wiring

import main
from src import anniversaries as an, asset_pipeline as ap, cadence, config, photo_queries, topic_intake as ti
from src import topic_policy, topic_store, url_guard
from src.db import PipelineDatabase

ROOT = Path(__file__).resolve().parents[1]
BANK = json.loads((ROOT / "data/topics/topic_bank.json").read_text(encoding="utf-8"))
QUERIES = json.loads((ROOT / "data/topics/image_queries.json").read_text(encoding="utf-8"))
daemon_env = wiring.daemon_env   # its fixture
NEW = [t for t in BANK["topics"] if (t.get("added") or {}).get("via") == "fact-checked list approved by the operator"]
SEASONAL = {t["id"]: an.season_day(t, date(2026, 12, 26)) for t in NEW if t.get("season")}


def _topic(tid="t", **fields):
    return {"id": tid, "title": tid, "sub_theme": f"Theme {tid}", "hook": "Why build 40 rooms?", "location": {},
            "key_facts": ["40 rooms"], "sources": [{"url": "https://source.example/a"}], "region_group": f"R {tid}",
            "sensitivity": [], **fields}


def _season(day="02-22", before=0, why="a birthday"):
    return {"day": day, "before": before, "why": why}


def _db(tmp_path, *topics):
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"total": len(topics), "topics": list(topics)}), encoding="utf-8")
    return PipelineDatabase(tmp_path / "t.db", bank)


# ------------------------------------------------------------------------------------------------ the 44 topics

def test_the_44_topics_have_facts_two_sources_and_no_wikipedia():
    assert len(NEW) == 44
    for t in NEW:
        sites = {an.site(s["url"]) for s in t["sources"]}
        assert len(t["sources"]) >= 2 and not sites & set(an.WIKIMEDIA_SITES), t["id"]
        assert all(url_guard.checked(s["url"], lambda _h: True, resolve=False) for s in t["sources"]), t["id"]
        assert len(t["key_facts"]) >= 4 and topic_policy.has_concrete_fact(t), t["id"]
        assert t["hashtags"] and t["sub_theme"] and t["region_group"] != topic_policy.UNCLASSIFIED, t["id"]


def test_what_the_fact_check_warned_of_is_not_said():
    """One case for each warning that a script would most easily fall into."""
    text = {t["id"]: json.dumps({k: t[k] for k in ("title", "hook", "key_facts")}, ensure_ascii=False).lower()
            for t in NEW}
    never = {"great_pyramid_big_void": ("chamber above", "room", "treasure", "40 m"), "shroud_of_turin_image": (
        "fake", "forger", "proved"), "liberty_bell_crack": ("marshall", "1835", "4 july 1776"),
        "how_tutankhamun_died": ("murder", "chariot", "solved", "deform", "incest"),
        "franklin_basement_bones": ("murder", "grave robb", "children"), "herculaneum_scrolls": ("complete book",),
        "washington_crossing_flag": ("betsy ross",), "pocahontas_grave": ("smallpox", "tuberculosis", "john smith"),
        "sphinx_missing_nose": ("islam", "muslim", "sufi"), "crown_of_thorns_paris": ("bought", "700"),
        "winchester_house_ghosts": ("38 years", "nonstop"), "dollar_bill_eye": ("freemason", "mason"),
        "moses_michelangelo_horns": ("mistake", "devil"), "hunley_submarine": ("solved",),
        "enigma_fatal_habit": ("war", "killed", "u-boat", "hitler"), "betsy_ross_first_flag": ("she did not",),
        "mary_queen_of_scots_letters": ("behead", "execut"), "machu_picchu_purpose": ("skelet", "buried", "bones"),
        "nefertiti_unfinished_eye": ("certain",), "mona_lisa_margin_note": ("never delivered",)}
    said = [(tid, w) for tid, words in never.items() for w in words if w in text[tid]]
    assert said == []


def test_topics_about_deaths_remains_and_living_religion_are_marked_sensitive():
    marked = {t["id"] for t in NEW if t["sensitivity"]}
    assert marked >= {"how_tutankhamun_died", "franklin_basement_bones", "great_molasses_flood", "lincoln_pockets",
                      "hunley_submarine", "pocahontas_grave", "shroud_of_turin_image", "crown_of_thorns_paris",
                      "iron_maiden_nuremberg", "moses_michelangelo_horns",
                      "pied_piper_hamelin"}


@pytest.mark.parametrize("tid", [t["id"] for t in NEW])
def test_each_topics_photo_search_can_be_planned_and_never_shuts_out_its_own_pictures(tid):
    spec = QUERIES[tid]
    searches = photo_queries.query_plan(spec, anchor={})[0]
    photo_queries.require_identity(spec, {})
    assert spec.get("wikidata_title") and len(searches) <= 16
    assert all(f'incategory:"{c}"' in searches for c in spec["commons_categories"])
    # An exclusion is a substring of title, description and categories: a short word shuts out others ("man" Roman)
    assert not [x for x in spec["exclude"] if len(x) < 5 and x not in ("a171", "iowa")]
    own = " | ".join([*spec["queries"], *(s["query"] for s in spec["shot_queries"]), *spec["commons_categories"]])
    from src.commons import normalize
    assert not [x for x in spec["exclude"] if normalize(x) in normalize(own)]
    # and it is caught whatever stands beside it: a space inside the term ("nude ") would miss "Nude,"
    beside = [form.format(x) for x in spec["exclude"] for form in ("{}, 1900", "A ({})", "Old {}.")]
    assert not [b for b in beside if not any(normalize(x) in normalize(b) for x in spec["exclude"])]
    assert not [x for x in spec["exclude"] if x != x.strip()]
    assert photo_queries.naming_keywords(spec), "no keyword names it, so no museum is asked"


def test_research_reads_the_page_stored_with_the_photo_search_before_it_searches_the_titles_words(monkeypatch):
    """"The Iron Maiden" searched as words finds the band."""
    from src import free_evidence
    pages, searched = {"Iron maiden": "The iron maiden is a cabinet with spikes."}, []
    monkeypatch.setattr(free_evidence, "article", lambda t: ("https://wiki.example", pages.get(t, ""), []))
    monkeypatch.setattr(free_evidence, "subject_article", lambda q: searched.append(q) or "Iron Maiden")
    topic = next(t for t in NEW if t["id"] == "iron_maiden_nuremberg")
    assert free_evidence._subject_articles(topic) == ["Iron maiden"] and searched == []
    linked = {**topic, "sources": [{"url": "https://en.wikipedia.org/wiki/Virgin_of_Nuremberg"}]}
    assert free_evidence._subject_articles(linked) == ["Virgin of Nuremberg"]          # the topic's own link first
    pages.clear()                                                                      # renamed or gone: the words
    assert free_evidence._subject_articles(topic) == ["Iron Maiden"] and searched == ["The Iron Maiden"]
    assert free_evidence._subject_articles({**topic, "id": "no_photo_search"}) == ["Iron Maiden"]


def test_a_stored_page_that_cannot_be_read_leaves_the_topic_waiting(monkeypatch):
    """No network is no failed topic: the same answer as an unanswered search. Too many requests stays that."""
    import requests

    from src import commons, free_evidence
    topic = next(t for t in NEW if t["id"] == "iron_maiden_nuremberg")

    def fails(error):
        def read(_title):
            raise error
        return read
    monkeypatch.setattr(free_evidence, "article", fails(requests.ConnectionError("no network")))
    with pytest.raises(free_evidence.SearchUnanswered, match="Iron maiden"):
        free_evidence._subject_articles(topic)
    limited = commons.RateLimited.__new__(commons.RateLimited)
    monkeypatch.setattr(free_evidence, "article", fails(limited))
    with pytest.raises(commons.RateLimited):
        free_evidence._subject_articles(topic)


# ------------------------------------------------------------------------------------------------ planned days

@pytest.mark.parametrize("year, day", [(2024, (3, 31)), (2026, (4, 5)), (2027, (3, 28)), (2028, (4, 16)),
                                       (2038, (4, 25))])
def test_easter(year, day):
    assert an.easter(year) == date(year, *day)


def test_the_planned_days_of_2027_come_before_their_dates_apart_from_each_other():
    assert SEASONAL["great_molasses_flood"] == date(2027, 1, 15)
    assert SEASONAL["lincoln_pockets"] == date(2027, 2, 12) and SEASONAL["hunley_submarine"] == date(2027, 2, 17)
    washington = sorted(SEASONAL[t] for t in ("washington_monument_two_tone", "washington_crossing_flag",
                                              "unfinished_washington_portrait"))
    assert washington[-1] == date(2027, 2, 22)
    assert all(b - a >= timedelta(days=7) for a, b in zip(washington, washington[1:], strict=False))
    assert SEASONAL["abu_simbel_sun"] <= date(2027, 2, 22) and SEASONAL["el_castillo_water"] <= date(2027, 3, 20)
    assert SEASONAL["shroud_of_turin_image"] < an.easter(2027) > SEASONAL["crown_of_thorns_paris"]
    assert len(set(SEASONAL.values())) == len(SEASONAL) == 11                      # no two want one day
    grave = sorted(SEASONAL[t["id"]] for t in NEW if t.get("season") and t["sensitivity"])
    assert all((b - a).days > config.SENSITIVE_TOPIC_GAP_DAYS for a, b in zip(grave, grave[1:], strict=False))


def test_a_season_is_checked_by_the_bank_lint():
    for bad in ({}, _season(day="02-30"), _season(day="02-29"), _season(before=-1), _season(before=True),
                _season(why=" "), "02-22"):
        assert an.season_problems(bad) and an.season_day({"season": bad}, date(2027, 1, 1)) is None
        topic = _topic("a", season=bad)
        assert [p for p in topic_policy.lint_bank({"total": 1, "topics": [topic]}) if "season" in p]
    assert an.season_problems(_season("easter", 5)) == []


def test_a_planned_topic_is_kept_then_comes_first_and_after_its_day_waits_a_year(tmp_path, monkeypatch):
    db = _db(tmp_path, _topic("a", season=_season(before=7)), _topic("b"), _topic("c"))
    order = {}
    for day in (date(2027, 1, 1), date(2027, 2, 9), date(2027, 2, 10), date(2027, 2, 15), date(2027, 2, 16)):
        monkeypatch.setattr(an, "today", lambda day=day: day)
        order[day.isoformat()] = [t["id"] for t in db.ranked_topics()]
    assert [ids.index("a") for ids in order.values()] == [2, 2, 0, 0, 2]       # 15 February is its day
    assert db.get_topic_by_id("a")["season"] == _season(before=7)
    db.bump_topic("a")
    assert db.ranked_topics()[0]["id"] == "a"                                  # your bump goes before the date


def test_the_reel_of_a_planned_topic_is_booked_for_its_day(tmp_path):
    from zoneinfo import ZoneInfo
    db = _db(tmp_path, _topic("a", season=_season(before=7)), _topic("b"))
    now = datetime(2027, 2, 11, 15, 0, tzinfo=UTC)
    slot = topic_policy.next_safe_slot(db, "a", now, set())
    assert slot.astimezone(ZoneInfo(config.POST_TIMEZONE)).date() == date(2027, 2, 15)
    assert an.slot_reason(db.get_topic_by_id("a"), slot) == "a birthday"
    assert topic_policy.next_safe_slot(db, "b", now, set()) < slot
    assert "Planned for 15 Feb" in an.card_line(db.get_topic_by_id("a"), date(2027, 2, 9))


def test_a_ready_topic_kept_for_its_day_is_not_counted_ready_and_is_never_taken_before_the_others(
        tmp_path, monkeypatch, proven_facts):
    monkeypatch.setattr(ti, "pictures", lambda tid, assets_dir=None: ti.Intake(ti.IN, 9, 9))
    topic, other = _topic("a", season=_season()), _topic("b")
    monkeypatch.setattr(an, "today", lambda: date(2027, 1, 5))
    kept = ti.state(topic)
    assert (kept.kind, kept.ready, kept.pictures_ready) == (ti.DATED, False, True)
    assert kept.why == "Ready: kept for 22 February (a birthday)"
    states = {"a": kept, "b": ti.Intake(ti.SHORT)}
    assert [t["id"] for t in ti.in_order([topic, other], states)] == ["b", "a"]   # last, and still in the list
    assert ti.state({**topic, "priority": 1}).ready                                # bumped: yours to decide
    monkeypatch.setattr(an, "today", lambda: date(2027, 2, 17))
    assert ti.state(topic).ready


def test_the_daily_run_takes_no_topic_kept_for_its_day_and_an_empty_day_says_why(tmp_path, monkeypatch, proven_facts):
    from tests.test_rc_llmfail_2026_12_07 import _coordinator

    from src.db import QueueEmpty
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(an, "today", lambda: date(2027, 1, 5))
    monkeypatch.setattr(ti, "pictures", lambda tid, assets_dir=None: ti.Intake(ti.IN, 9, 9))
    monkeypatch.setattr(ap, "pool_ready", lambda *a, **k: True)
    taken = []
    monkeypatch.setattr(ap, "first_ready", lambda topics, *a, **k: taken.extend(t["id"] for t in topics))
    db = _db(tmp_path, _topic("a", season=_season()))
    with pytest.raises(QueueEmpty, match="is held .a: kept for 22 February"):
        _coordinator(db, tmp_path, monkeypatch, lambda *a, **k: None).run_cycle(None, dry_run=True)
    assert taken == []


def test_the_next_topic_after_one_without_facts_is_never_one_kept_for_its_day(tmp_path, monkeypatch):
    """Review of bf1a836e: on 5 January a topic without enough facts handed the day to the topic of 22 February."""
    from tests.test_rc_llmfail_2026_12_07 import _coordinator

    from src.db import QueueEmpty
    from src.fact_sheet import FactStarvedTopicError
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(an, "today", lambda: date(2027, 1, 5))
    monkeypatch.setattr(ti, "pictures", lambda *a, **k: ti.Intake(ti.IN, 9, 9))
    monkeypatch.setattr(ap, "first_ready", lambda topics, *a, **k: next(iter(topics), None))
    made, said = [], []

    def produce(topic, *a, **k):
        made.append(topic["id"])
        raise FactStarvedTopicError("only 2 facts")
    monkeypatch.setattr(main, "_notice", lambda owner, text, **k: said.append(text))
    db = _db(tmp_path, _topic("a", season=_season()), _topic("b"))
    coordinator = _coordinator(db, tmp_path, monkeypatch, produce)
    assert coordinator.run_cycle(None, dry_run=True)["reason"] == "fact_starved"
    assert made == ["b"] and "No other topic is ready" in said[-1]
    with pytest.raises(QueueEmpty, match="kept for its planned day"):
        coordinator.topic_engine.get_next_topic()


def test_after_a_wait_for_commons_the_run_still_takes_no_kept_topic(tmp_path, monkeypatch):
    from tests.test_rc_llmfail_2026_12_07 import _coordinator

    from src.db import QueueEmpty
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    monkeypatch.setattr(an, "today", lambda: date(2027, 1, 5))
    monkeypatch.setattr(ti, "pictures", lambda *a, **k: ti.Intake(ti.SHORT, 0, 9))
    offered = []
    monkeypatch.setattr(ap, "first_ready", lambda topics, *a, **k: offered.append([t["id"] for t in topics]))
    soon = datetime.now(UTC) + timedelta(minutes=5)
    monkeypatch.setattr(ap, "search_rests", lambda: soon if len(offered) < 2 else None)
    monkeypatch.setattr(main, "_wait_for_search", lambda owner, rests: None)
    db = _db(tmp_path, _topic("a", season=_season()), _topic("b"))
    with pytest.raises(QueueEmpty):
        _coordinator(db, tmp_path, monkeypatch, lambda *a, **k: None).run_cycle(None, dry_run=True)
    assert offered == [["b"], ["b"]]                                     # before the wait, and after it


def test_a_one_tap_render_of_a_kept_topic_names_its_day_first(monkeypatch):
    from src import control
    monkeypatch.setattr(an, "today", lambda: date(2027, 1, 5))
    monkeypatch.setattr(control, "_counted", lambda *a, **k: True)
    kept, plain = _topic("a", season=_season()), _topic("b")
    assert control.offer_button(kept, 47, "⚡ Render")["text"] == "⚡ Render #47 · for 22 Feb"
    assert control.offer_button(plain, 47, "⚡ Render")["text"] == "⚡ Render #47 now"
    assert "planned for 22 Feb: Render now makes it early" in control.offer_line(kept, 47)
    monkeypatch.setattr(control, "render_offer", lambda db: (kept, False))
    db = type("Db", (), {"list_all_topics": lambda self: [plain, kept]})()
    assert control.make_now_buttons(db)[0]["text"] == "🎬 Make #2 · for 22 Feb"


def test_the_second_episode_of_a_day_leaves_a_planned_topic_for_its_day(tmp_path, monkeypatch):
    db = _db(tmp_path, _topic("a", season=_season()), _topic("b"))
    monkeypatch.setattr(ti, "states", lambda ts, assets_dir=None: {t["id"]: ti.Intake(ti.IN) for t in ts})
    monkeypatch.setattr(an, "today", lambda: date(2027, 2, 19))
    assert db.ranked_topics()[0]["id"] == "a"
    assert cadence._topic(db, [], datetime(2027, 2, 20, 0, 0, tzinfo=UTC))["id"] == "b"      # 19 February, 19:00 ET
    assert cadence._topic(db, [], datetime(2027, 2, 23, 0, 0, tzinfo=UTC))["id"] == "a"      # its own day


def test_the_next_reel_is_of_another_region_when_it_can_be(tmp_path):
    db = _db(tmp_path, _topic("a", region_group="North America"), _topic("b", region_group="North America"),
             _topic("c", region_group="Europe"), _topic("d", region_group="unclassified"))
    assert [t["id"] for t in db.ranked_topics()][:2] == ["a", "b"]
    db.create_run("run_a", "a")
    db.record_topic_status("a", "published", run_id="run_a")
    db.update_run("run_a", "published")
    assert [t["id"] for t in db.ranked_topics()] == ["c", "d", "b"]


def test_a_booked_reel_of_the_day_after_counts_for_the_region_too(tmp_path):
    db = _db(tmp_path, *[_topic(i, region_group=r) for i, r in (
        ("a", "Europe"), ("b", "North America"), ("c", "Europe"), ("d", "North America"), ("e", "Oceania"))])
    now = datetime(2027, 2, 11, 12, 0, tzinfo=UTC)
    for tid, day in (("a", 10), ("b", 12)):
        db.create_run(f"run_{tid}", tid)
        db.add_scheduled_post(f"run_{tid}", "reel", datetime(2027, 2, day, 17, 0, tzinfo=UTC).isoformat(), [])
        db.record_topic_status(tid, "archived")
    assert [t["id"] for t in db.ranked_topics(now=now)] == ["e", "c", "d"]


# ------------------------------------------------------------------------------------------------ the night

@pytest.fixture
def night(monkeypatch):
    searched = []
    monkeypatch.setattr(ti, "pictures", lambda tid, assets_dir=None: ti.Intake(ti.UNMEASURED, 0, 9))
    monkeypatch.setattr(ti, "_record", lambda tid, assets_dir=None: {"images": []})
    monkeypatch.setattr(ap, "ensure_pool", lambda t, *a, **k: searched.append(t["id"]))
    for name in ("rate_limit_hold", "search_rests"):
        monkeypatch.setattr(ap, name, lambda *a: None)
    monkeypatch.setattr(ap, "documentary_step_fits", lambda seconds, now=None: True)
    return searched


def test_a_night_does_more_only_while_fewer_than_14_topics_are_ready(night):
    topics = [_topic(f"t{i}") for i in range(12)]
    ti.look_for_pictures(topics)
    assert len(night) == ti.SEARCHES_PER_NIGHT == 4
    night.clear()
    ti.look_for_pictures(topics, fill=True)
    assert len(night) == ti.FILL_SEARCHES == 8
    assert [ti.filling(n) for n in (0, 13, 14, 40)] == [True, True, False, False]
    assert ti.FILL_UNTIL == cadence.TWO_FROM


def test_a_too_busy_search_still_ends_a_larger_night(night, monkeypatch):
    monkeypatch.setattr(ap, "search_rests", lambda: datetime.now(UTC) if len(night) >= 2 else None)
    ti.look_for_pictures([_topic(f"t{i}") for i in range(12)], fill=True)
    assert len(night) == 2


def test_the_night_looks_first_for_the_nearest_planned_day_and_last_for_a_far_one(night, monkeypatch):
    monkeypatch.setattr(an, "today", lambda: date(2027, 1, 1))
    topics = [_topic("far", season=_season()), _topic("plain"), _topic("near", season=_season("01-20")),
              _topic("nearer", season=_season("01-15"))]
    assert [t["id"] for t in ti.due_for_search(topics)] == ["nearer", "near", "plain", "far"]


def test_the_fact_sheets_of_the_night_follow_the_need_and_end_before_the_daily_run(tmp_path, monkeypatch):
    from src import fact_sheet, notifications
    built, fits = [], [True]
    chosen = [_topic(f"t{i}") for i in range(9)]
    asked = []
    monkeypatch.setattr(main, "prebuild_candidates", lambda db, n, waiting=0: asked.append(waiting) or chosen)
    monkeypatch.setattr(fact_sheet, "research_hold", lambda: None)
    monkeypatch.setattr(fact_sheet, "load", lambda tid: None)
    monkeypatch.setattr(fact_sheet, "rebuild_refused_recently", lambda tid: False)
    monkeypatch.setattr(fact_sheet, "build", lambda t: built.append(t["id"]))
    monkeypatch.setattr(notifications, "resolve", lambda *a: None)
    monkeypatch.setattr(ap, "documentary_step_fits", lambda seconds, now=None: seconds == ti.SHEET_SECONDS and fits[0])
    monkeypatch.setattr(ti, "state", lambda t, *a, **k: ti.Intake(ti.IN if t["id"] in ("t0", "t1") else ti.FACTS))
    main.prebuild_sheets(None, None, waiting=6)
    assert asked == [6] and len(built) == 9
    built.clear()
    fits[0] = False
    main.prebuild_sheets(None, None)
    assert asked == [6, ti.SHEETS_PER_NIGHT] and built == ["t0", "t1"]   # the next topics; no waiting one starts now


@pytest.mark.parametrize("ready, fill, sheets", [(3, True, 5), (12, True, 2), (14, False, None)])
def test_the_daemons_night_asks_for_the_larger_share_by_the_ready_topics(daemon_env, monkeypatch, ready, fill, sheets):
    topics = [_topic(f"t{i:02d}") for i in range(20)]
    states = {t["id"]: ti.Intake(ti.IN if i < ready else ti.UNMEASURED) for i, t in enumerate(topics)}
    coordinator = main.PipelineCoordinator()   # the daemon's stand-in
    coordinator.db.ranked_topics = lambda: topics
    asked = []
    monkeypatch.setattr(ti, "choose", lambda ranked, *a: (list(ranked), states))
    monkeypatch.setattr(ti, "say_rule", lambda *a: None)
    monkeypatch.setattr(ti, "look_for_pictures", lambda ts, fill=False: asked.append((len(ts), fill)))
    monkeypatch.setattr(ap, "ensure_pool", lambda *a, **k: True)
    monkeypatch.setattr(ap, "documentary_refresh_pick", lambda *a: None)
    monkeypatch.setattr(ap, "documentary_space_notice", lambda *a: None)
    monkeypatch.setattr(main, "prebuild_sheets", lambda db, bot, waiting=None: asked.append(waiting))
    monkeypatch.setattr(cadence, "check", lambda *a: None)
    monkeypatch.setattr(main, "busy_lease", lambda *a, **k: contextlib.nullcontext())
    main.main(["daemon", "--time", "07:00"])
    jobs = wiring.FakeScheduler.instances[-1].jobs
    next(f for f, *_ in jobs if getattr(f, "__name__", "") == "prebuild_fact_sheets")()
    assert asked == [(20 - ready, fill), sheets]


def test_the_facts_of_the_nearest_planned_day_are_proven_first(tmp_path, monkeypatch):
    from src.visual_engine import MissingAssetsError, VisualEngine
    monkeypatch.setattr(an, "today", lambda: date(2027, 1, 1))
    db = _db(tmp_path, _topic("far", season=_season()), _topic("plain"), _topic("near", season=_season("01-15")))
    monkeypatch.setattr(ti, "state", lambda t, *a, **k: ti.Intake(ti.FACTS))

    def none(self, topic):
        raise MissingAssetsError("x")
    monkeypatch.setattr(VisualEngine, "get_scene_sequence", none)
    assert [t["id"] for t in main.prebuild_candidates(db, 3, waiting=2)] == ["near", "plain"]


# ------------------------------------------------------------------------------------------------ the install

def test_an_install_keeps_the_hosts_queue_and_a_topic_it_added_under_the_same_id(tmp_path, monkeypatch):
    """The topic's own row, its state, its bump and its pictures' folder (its id) stay; its text is the release's."""
    from src import host_state
    shipped = tmp_path / "shipped"
    shipped.mkdir()
    bank, queries = shipped / "topic_bank.json", shipped / "image_queries.json"
    own = tmp_path / "own"
    own.mkdir()
    monkeypatch.setattr(host_state, "host_copy", lambda p: own / Path(p).name)
    bank.write_text(json.dumps({"total": 1, "topics": [_topic("old")]}), encoding="utf-8")
    mine = NEW[0]["id"]
    (own / "topic_bank.json").write_text(json.dumps({"total": 2, "topics": [
        _topic(mine, title="My words"), _topic("mine_only")]}), encoding="utf-8")
    (own / "image_queries.json").write_text(json.dumps({mine: {"queries": ["mine"]}, "mine_only": {"queries": ["m"]}}),
                                            encoding="utf-8")
    db = PipelineDatabase(tmp_path / "t.db", bank)
    db.record_topic_status(mine, "published")
    db.bump_topic("mine_only")
    before = {t["id"]: (t["status"], t["priority"], t["times_published"]) for t in db.list_all_topics()}

    bank.write_text(json.dumps({"total": 45, "topics": [_topic("old"), *NEW]}), encoding="utf-8")
    queries.write_text(json.dumps({t["id"]: QUERIES[t["id"]] for t in NEW}), encoding="utf-8")
    db = PipelineDatabase(tmp_path / "t.db", bank)
    after = {t["id"]: t for t in db.list_all_topics()}
    assert len(after) == 46
    assert {i: (after[i]["status"], after[i]["priority"], after[i]["times_published"]) for i in before} == before
    assert after[mine]["title"] == NEW[0]["title"]
    assert mine not in {t["id"] for t in db.ranked_topics()}                            # posted: never made again
    assert db.ranked_topics()[0]["id"] == "mine_only"
    merged = topic_store.read_queries(queries)
    assert merged[mine] == QUERIES[mine] and merged["mine_only"] == {"queries": ["m"]}


def test_a_topic_nobody_assessed_on_the_host_takes_the_releases_assessment_and_nothing_else_changes(tmp_path,
                                                                                                    monkeypatch):
    """Production's ten: queued, bumped, never assessed, so each counted as sensitive."""
    from src import host_state
    (tmp_path / "shipped").mkdir()
    (tmp_path / "own").mkdir()
    bank = tmp_path / "shipped" / "topic_bank.json"
    monkeypatch.setattr(host_state, "host_copy", lambda p: tmp_path / "own" / Path(p).name)
    pending = {"region_group": "unclassified", "sensitivity": [topic_policy.UNASSESSED]}
    own = [_topic("host_a", **pending), _topic("host_b", **pending), _topic("host_c", **pending),
           _topic("judged", region_group="Oceania", sensitivity=["yours"]), _topic("unnamed", **pending),
           _topic("both", region_group="Oceania", sensitivity=[topic_policy.UNASSESSED, "Deaths"])]
    (tmp_path / "own" / "topic_bank.json").write_text(json.dumps({"total": 6, "topics": own}), encoding="utf-8")
    bank.write_text(json.dumps({"total": 1, "topics": [_topic("old")]}), encoding="utf-8")
    db = PipelineDatabase(tmp_path / "t.db", bank)
    db.bump_topic("host_b")
    db.record_topic_status("host_c", "published")
    assert db.get_topic_by_id("host_a")["sensitivity"] == [topic_policy.UNASSESSED]
    before = {t["id"]: t for t in db.list_all_topics()}

    by = {"region_group": "Europe", "sensitivity": [], "why": "x"}
    bank.write_text(json.dumps({"total": 1, "topics": [_topic("old")], "assessments": {"topics": {
        "host_a": by, "host_b": {**by, "sensitivity": ["Animals killed"]}, "host_c": by, "judged": by, "both": by,
        "gone": by}}}),
        encoding="utf-8")
    after = {t["id"]: t for t in PipelineDatabase(tmp_path / "t.db", bank).list_all_topics()}
    assert list(after) == list(before)                                                    # none added, same order
    new = {i: {k: v for k, v in t.items() if v != before[i][k]} for i, t in after.items()}
    assert new == {"old": {}, "judged": {}, "both": {}, "unnamed": {},
                   "host_a": {"region_group": "Europe", "sensitivity": []},
                   "host_b": {"region_group": "Europe", "sensitivity": ["Animals killed"]},
                   "host_c": {"region_group": "Europe", "sensitivity": []}}


def test_the_ten_assessments_are_of_topics_the_release_does_not_ship():
    given = BANK["assessments"]["topics"]
    assert len(given) == 10 and {i for i, a in given.items() if a["sensitivity"]} == {
        "gate_of_pluto_hierapolis", "sanxingdui_bronzes"}
    assert topic_policy.lint_bank(BANK) == []
    bad = {"total": 1, "topics": [_topic("a")], "assessments": {"topics": {
        "a": {"region_group": "Europe", "sensitivity": [], "why": "x"}, "b": {"region_group": "", "why": "x"}}}}
    assert len([p for p in topic_policy.lint_bank(bad) if "assessment" in p]) == 2


def test_no_shipped_topic_is_another_under_a_new_id():
    from src.topic_proposer import near_duplicate
    titles = [t["title"] for t in BANK["topics"] if t not in NEW]
    # Another wall, in Iran, and another city, under the ice of Greenland
    assert {t["id"] for t in NEW if near_duplicate(t["title"], titles)} <= {
        "great_wall_moon_myth", "forbidden_city_ice_road"}
