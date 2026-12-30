"""rc100: the second review of the daily Facebook posts. The desk, the stand-in models and the clock are
tests/test_rc100_daily_text.py's; nothing reaches a network."""
import threading
from datetime import UTC, date, timedelta

import pytest
import test_rc100_daily_text as day

from src import config, fb_text_post as ft, fb_text_supply as supply, fb_text_week as week
from src import history_dates, narrative_payoff, script_engine

desk, models, clock, planned = day.desk, day.models, day.clock, day.planned
SUNDAY, MONDAY, _at, _said, _by_day = day.SUNDAY, day.MONDAY, day._at, day._said, day._by_day
FRIDAY = MONDAY + timedelta(days=4)


def _two(monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "fri:f1"])
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)

# ------------------------------------------------------------------ B1: a draft a restart left without its text
def _interrupted(db, kind="fb_text", when=MONDAY):
    """The row a process that stopped in the middle of the writing leaves behind."""
    return db.add_scheduled_post(f"run_{db.topics[0]}", kind, _at(when).astimezone(UTC).isoformat(), [], status="draft")


@pytest.mark.parametrize("kind", ["fb_text", "fb_photo"])
def test_a_draft_left_without_text_by_a_restart_does_not_fill_its_day(desk, models, clock, monkeypatch, kind):
    _two(monkeypatch)
    left = _interrupted(desk, kind)
    ft.plan_drafts(desk, SUNDAY)
    assert set(_by_day(desk)) == {MONDAY, FRIDAY} and ft.get(desk, left, kind) is None


def test_the_swap_job_waits_for_a_planning_pass_and_clears_the_same_rows(planned):
    post = _by_day(planned)[MONDAY]
    planned.tap("v2.weekswap", str(post["id"]))
    left = _interrupted(planned, when=MONDAY + timedelta(days=9))
    with ft._planning:                      # a planning pass is writing: that row may be the draft it writes now
        done = []
        job = threading.Thread(target=lambda: done.append(week.do_swaps(planned, planned.say, SUNDAY)))
        job.start()
        job.join(20)
        assert done == [[]] and ft.get(planned, left) and week._swapping(planned) == [post["id"]]
    assert len(week.do_swaps(planned, planned.say, SUNDAY)) == 1 and ft.get(planned, left) is None

# ------------------------------------------------------------------ B2: one bad source costs only itself
def _passes(db, said, n=3):
    for k in range(n):
        ft.plan_drafts(db, SUNDAY + timedelta(minutes=30 * k), say=said)


def _faults(said):
    return [text for text, _, item in said if item.get("key") == "fbweek-fault"]


@pytest.mark.parametrize("what", ["sheet", "run", "topic", "odd row", "unreadable row"])
def test_one_bad_source_costs_only_itself_and_is_said_once(desk, models, clock, monkeypatch, what):
    _two(monkeypatch)
    bad = supply.episodes(desk)[0].topic_id
    if what == "sheet":
        from src import fact_sheet
        read = fact_sheet.used_sheet

        def broken(topic_id, *a, **k):
            if topic_id == bad:
                raise ValueError("Expecting value: line 1 column 1")
            return read(topic_id, *a, **k)
        monkeypatch.setattr(fact_sheet, "used_sheet", broken)
    elif what == "run":
        with desk._conn() as conn:
            conn.execute("UPDATE runs SET script_payload_json = '{broken' WHERE run_id = ?", (f"run_{bad}",))
    elif what == "topic":
        with desk._conn() as conn:
            conn.execute("UPDATE topics SET editorial_json = '{broken' WHERE id = ?", (bad,))
    else:
        row = desk.add_scheduled_post(f"run_{bad}", "fb_text", _at(MONDAY - timedelta(days=9)).isoformat(), [],
                                      status="skipped")
        with desk._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET detail_json = ? WHERE id = ?",
                         ("[1, 2]" if what == "odd row" else "{broken", row))
    said, say = _said()
    _passes(desk, say)
    assert set(_by_day(desk)) == {MONDAY, FRIDAY}                      # the other sources fill the week
    assert len(_faults(said)) == 1 and "fbweek" in [i.get("key") for _, _, i in said]


def test_a_broken_list_of_held_facts_keeps_the_episodes_back_and_the_dates_go_on(desk, models, clock, monkeypatch,
                                                                                tmp_path):
    """Nobody can tell then which fact is a wrong one: no episode is told, and it is said once."""
    # Exercise a fresh planner even when a previous test has already read the care rules.
    supply._care.cache_clear()
    (tmp_path / "care_words.json").write_bytes((config.DATA_DIR / "care_words.json").read_bytes())
    (tmp_path / "held_facts.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    day._dates(day.ENTRY)
    said, say = _said()
    _passes(desk, say)
    assert set(_by_day(desk)) == {date(2027, 1, 5)} and len(_faults(said)) == 1
    assert "held_facts.json" in _faults(said)[0]


@pytest.mark.parametrize("where", ["offers", "another"])
def test_an_error_in_the_planning_still_offers_what_is_written(desk, models, clock, monkeypatch, where):
    _two(monkeypatch)
    real = getattr(ft, where)

    def broken(*a, **k):
        raise KeyError("facts")
    said, say = _said()
    if where == "another":
        models.scores = [{"warm": 2}, {"warm": 2}]   # Monday's first topic fails: another is asked for
    monkeypatch.setattr(ft, where, broken)
    _passes(desk, say, 1)
    text = " ".join(t for t, _, _ in said) + week.screen(desk, SUNDAY)[0]
    assert "Monday: no draft, because of an error in the bot" in text and len(_faults(said)) == 1
    assert set(_by_day(desk)) == (set() if where == "offers" else {FRIDAY})
    monkeypatch.setattr(ft, where, real)
    _passes(desk, say, 1)
    assert set(_by_day(desk)) == {MONDAY, FRIDAY}

# ------------------------------------------------------------------ B3: a wrong fact is held by what it says
@pytest.mark.parametrize("statement, told", [
    ("The ancient temple complex of Göbekli Tepe was discovered in southeastern Turkey in 1995.", False),
    ("In 1995, a German archaeologist discovered Gobekli Tepe.", False),
    ("Klaus Schmidt found the temple in 1995.", False),
    ("The 1995 discovery of Göbekli Tepe rewrote the history of temples.", False),
    ("The site first came to light in 1995.", False),
    ("Göbekli Tepe, unearthed in 1995, is older than Stonehenge.", False),
    ("Excavations at Göbekli Tepe began in 1995.", True),
    ("In 1995, archaeologists began to excavate the hill and found T-shaped pillars.", True),
    ("Digging began in 1995, after a survey had found the hill in 1963.", True),
    ("A survey team discovered the site in 1963.", True),
])
def test_the_wrong_year_of_gobekli_tepe_is_held_however_it_is_said(monkeypatch, statement, told):
    fact = day._fact("a", statement)
    monkeypatch.setattr("src.fact_sheet.used_sheet", lambda *a, **k: {"facts": [fact]})
    for topic in ("gobekli_tepe_enclosure_d", "gobekli_tepe_pillars"):
        assert bool(supply.sheet_of(topic)["facts"]) is told, topic
    assert supply.sheet_of("nazca_lines_runway_paradox")["facts"] == [fact] or "bekli" in statement

# ------------------------------------------------------------------ B4: the families of the words that need care
@pytest.mark.parametrize("said", [
    "The king was assassinated at the gate.", "Her food was poisoned.", "He was shot at dawn.",
    "The volcano erupted and the town vanished.", "An earthquake levelled the city.",
    "The mine collapsed with forty people inside.", "The ship went down in a storm.", "Her husband never came home.",
    "She was burned at the stake.", "The plane crashed in the jungle.", "Refugees slept in the tunnels.",
    "The boy was orphaned at six.", "A lynching followed.", "The crew froze on the ice.",
    "The nuns copied it by hand.", "A page of the Quran lay inside.", "The Torah scroll was hidden here.",
    # the same families in other words
    "Nobody survived the avalanche.", "The family was expelled from the valley.", "The heretics were tried here.",
    "A rabbi kept the key.", "The Buddhist caves were sealed.", "Its crew was lost at sea.", "The villagers fled.",
    "Rioters set fire to the archive.", "The queen was strangled.", "He was stabbed in the theater.",
    "A flood took the lower town.", "They were persecuted for it.", "The bishop paid the masons.",
    "The mob dragged him from his house.", "Cholera emptied the street.",
])
def test_a_sentence_of_loss_displacement_or_faith_needs_care(said):
    assert supply.care_reasons(said), said


@pytest.mark.parametrize("said", [
    "The gears still turn.", "Masons cut the cistern in a single summer.", "The ink came from oak galls.",
    "A cook had scratched his mark on the handle.", "The dome carries a whisper across the hall.",
    "Its purpose remains unknown.", "The glass turns red when light passes through it.",
])
def test_a_plain_sentence_keeps_its_light_line(said):
    assert supply.care_reasons(said) == []

# ------------------------------------------------------------------ 5: an empty day on the single card
def test_a_single_card_names_the_day_without_a_draft_and_why(desk, models, clock, monkeypatch):
    _two(monkeypatch)
    out = day._Outage(monkeypatch, models, day.feed_reader.ReaderReport)
    out.up = True
    write = script_engine._structured

    def once(system, prompt, schema, **kw):           # Monday is written, then the service is gone
        out.up = not models.prompts
        return write(system, prompt, schema, **kw)
    monkeypatch.setattr(script_engine, "_structured", once)
    said, say = _said()
    ft.plan_drafts(desk, SUNDAY, say=say)
    assert set(_by_day(desk)) == {MONDAY}
    [(text, _, item)] = said
    assert item["key"].startswith("fbtext:") and "Friday: no draft, because the AI service did not answer" in text


def test_a_day_lost_after_the_card_was_sent_comes_onto_it(desk, models, clock, monkeypatch):
    from src import notifications
    _two(monkeypatch)
    said, say = _said()
    ft.plan_drafts(desk, SUNDAY, say=say)
    friday = _by_day(desk)[FRIDAY]
    desk.update_scheduled_post(friday["id"], ft.SKIPPED, detail=dict(friday["detail"], text=None))
    monday = _by_day(desk)[MONDAY]
    notifications.post(desk, notifications.NEEDS, ft.item_key(monday["id"]), "x")
    week.note_empty(desk, _at(FRIDAY), "the AI service did not answer")
    for _ in range(2):
        week.offer(desk, say, SUNDAY + timedelta(hours=1), [])
    cards = [t for t, _, i in said if i["key"] == ft.item_key(monday["id"])]
    assert len(cards) == 1 and "Friday: no draft, because the AI service did not answer" in cards[0]

# ------------------------------------------------------------------ 6: a legend is told as one
@pytest.mark.parametrize("line, told", [
    ("The idea was simple.", False), ("He claimed the throne.", False), ("She thought of a better plan.", False),
    ("The story begins in a quarry.", False), ("Many believed in him.", False), ("Spain claimed the island.", False),
    ("They claimed the throne.", False),
    ("The tale of the tape: 40 meters.", False),
    ("Legend says a bell rings under the lake.", True), ("The tower was once thought to be a tomb.", True),
    ("People say the well has no bottom.", True), ("An old story puts a giant under the hill.", True),
    ("Tradition holds that a shepherd found it.", True), ("One theory puts Atlantis here.", True),
    ("Early travelers believed that a queen slept here.", True), ("It was long believed to be a fort.", True),
    ("The stone is said to sing.", True), ("For centuries it was taken for a fort.", True),
    ("The myth is older than the wall.", True), ("Some claimed that it moved at night.", True),
])
def test_only_words_that_mark_a_belief_mark_one(line, told):
    assert bool(ft._TOLD_AS_BELIEF.search(line)) is told


@pytest.mark.parametrize("code", ["F1", "F3"])
def test_a_legend_in_a_detail_or_a_story_is_marked_as_one_too(code):
    legend = day._fact("one", "According to legend, a giant carried the cedar beams up the cliff path.")
    plain = day._fact("two", "Shepherds burned the cedar beams from the cliff path in 1890.")
    third = day._fact("three", "The cliff path has 40 steps.")
    facts = [legend, plain] if code == "F1" else [plain, legend, third]
    sel = ft.Selection(ft.FORMATS[code], "r", "t", facts[0], facts[1:])

    def found(sentence, traced=True):
        said = [(sentence, "one"), ("Shepherds burned the beams in 1890.", "two")]
        said = said if code == "F1" else [said[1], said[0]]
        trace = [{"sentence": t, "fact_ids": [i]} for t, i in said]
        return [p for p in ft.copy_problems("\n\n".join(t for t, _ in said), trace if traced else None, sel,
                                            {"facts": facts}, {}) if "legend" in p]
    bare, marked = "A giant carried the cedar beams up the path.", "Legend says a giant carried the cedar beams."
    for traced in (True, False):
        assert found(bare, traced) and found(marked, traced) == [], traced

# ------------------------------------------------------------------ 7: whose fault it is
def test_a_broken_name_tagger_is_not_the_ai_service_s_silence(desk, models, clock, monkeypatch):
    _two(monkeypatch)

    def gone():
        raise OSError("the English model cannot be read")
    monkeypatch.setattr(narrative_payoff, "_load", gone)
    said, say = _said()
    assert ft.plan_drafts(desk, SUNDAY, say=say) == []
    text = " ".join(t for t, _, _ in said)
    assert "an error in the bot" in text and "did not answer" not in text


def test_a_model_that_is_away_is_still_said_so(desk, models, clock, monkeypatch):
    _two(monkeypatch)
    day._Outage(monkeypatch, models, day.feed_reader.ReaderReport)
    said, say = _said()
    ft.plan_drafts(desk, SUNDAY, say=say)
    assert "Monday: no draft, because the AI service did not answer" in said[0][0]

# ------------------------------------------------------------------ 8: a day you decided stays decided
@pytest.mark.parametrize("how", ["skipped", "cancelled"])
def test_another_time_of_the_day_never_drafts_again_what_you_turned_down(desk, models, clock, monkeypatch, how):
    _two(monkeypatch)
    ft.plan_drafts(desk, SUNDAY)
    post = _by_day(desk)[MONDAY]
    if how == "skipped":
        ft.handle(desk, "fbtskip", str(post["id"]))
    else:
        desk.update_scheduled_post(post["id"], "pending")
        desk.update_scheduled_post(post["id"], "cancelled", expect="pending")
    before = len(models.prompts)
    for time in ("08:00", "10:30"):
        monkeypatch.setattr(config, "FB_TEXT_POST_TIME", time)
        assert ft.plan_drafts(desk, SUNDAY) == [] and len(models.prompts) == before, time
    assert ft._for_slot(desk, _at(MONDAY, 10))["id"] == post["id"]     # The week still says what became of it

# ------------------------------------------------------------------ 9: two a week until you choose more
@pytest.mark.parametrize("wrote, free, claude, again", [
    (["gemini-3.8-flash"], "gemini-3.6-flash", True, False),
    (["gemini-3.8-flash"], "gemini-3.7-flash", True, True),   # one model under two names (rc102)
    (["gemini-3.7-flash"], "gemini-3.7-flash", True, True),
    (["gemini-3.7-flash"], "gemini-3.7-flash", False, False), (["claude-opus-5-5"], "claude-fable-5-1", True, False),
])
def test_the_second_reader_is_not_the_writer_where_another_can_be_asked(monkeypatch, wrote, free, claude, again):
    from src import feed_reader, free_llm, llm
    good = {**dict.fromkeys(feed_reader.ASPECTS, 5), "free_lines": [], "holds_back": False, "pretends_an_answer": False,
            "humour": False}
    asked = []

    def call(system, prompt, schema, **kw):
        asked.append(kw)
        llm.note_served(free)
        return schema(**good)

    def second(system, prompt, schema, **kw):
        asked.append(kw)
        return schema(**good)
    monkeypatch.setattr(free_llm, "call", call)
    monkeypatch.setattr(llm, "structured_call", second)
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: claude)
    feed_reader.read("A post.", [], [], "The Detail", [], [], wrote)
    assert len(asked) == (2 if again else 1)
    for kw in asked:
        assert kw["models"] and not set(kw["models"]) & set(wrote)
    feed_reader.read("A post.", [], [], "The Detail", [], [], [config.OPENAI_MODEL])
    assert asked[-1]["openai_ok"] is False


def test_the_starting_plan_is_two_a_week():
    import re
    import subprocess
    import sys
    from pathlib import Path
    root = Path(config.__file__).resolve().parent.parent
    code = ("import os; os.environ.pop('FB_TEXT_POST_DAYS', None); "
            "from src import config, feed_switch; print(feed_switch.plan(None), config.FB_TEXT_POST_DAYS)")
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=120)
    assert "two" in out.stdout.split() and "mon:f1" in out.stdout, out.stdout + out.stderr[-400:]
    template = (root / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^FB_TEXT_POST_DAYS=mon:F1,fri:F2$", template, re.M)

# ------------------------------------------------------------------ 10: no date on Wikipedia's word alone
def test_every_date_names_a_publisher_beside_wikipedia():
    assert [e["subject"] for e in day.SHIPPED if set(e["source_names"]) <= {"Wikipedia"}] == []
    [metro] = [e for e in day.SHIPPED if e["year"] == 1863 and e["month_day"] == "01-10"]
    assert metro["source_names"] == ["EBSCO", "Wikipedia"]
    assert "source_names" in history_dates.unused_reason({**day.ENTRY, "source_names": ["Wikipedia"]})
