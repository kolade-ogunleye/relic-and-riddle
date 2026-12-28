"""rc100: a Facebook text post or photo card every day (operator, 27 December 2026).

Which episode gives a day its facts (src/fb_text_supply.py), the dates of history (src/history_dates.py), the tone and
the lines without a fact, the second reader (src/feed_reader.py), the week approved on one screen
(src/fb_text_week.py), the day shared with a carousel's photo grid, and what the posts bring (src/fb_post_report.py).
Every model is a stand-in and nothing reaches a network."""
import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from src import config, content_ledger, control, fb_post_report, fb_text_post as ft, fb_text_supply as supply
from src import feed_budget
from src import fb_text_week as week, feed_reader, feed_switch, free_llm, history_dates, notifications, post_schedule
from src import script_engine, telegram_ui, topic_policy, trace_check
from src.publisher import MetaPublisher, UploadPostPublisher

TZ = post_schedule.tz()
SUNDAY = datetime(2027, 1, 3, 15, 0, tzinfo=UTC)          # 10:00 in the audience's zone
MONDAY = date(2027, 1, 4)


def _at(day, hour=9):
    return datetime(day.year, day.month, day.day, hour, tzinfo=TZ)


def _fact(fid, text, disputed=False, hedge=""):
    return {"id": fid, "statement": text, "kind": "other", "disputed": disputed, "hedge": hedge,
            "evidence": [{"url": f"https://en.wikipedia.org/wiki/{fid}", "tier": 1, "quote": text}]}


def _sheet(topic, place):
    """A sheet with facts for every format: plain ones, a belief, a turn, an open question."""
    facts = [
        _fact("place", f"The {place} is located in the northern desert near the old river."),
        _fact("one", f"Masons at the {place} cut a hidden cistern beneath the granite courtyard."),
        _fact("two", "The hidden cistern held rainwater for the granite courtyard through dry summers."),
        _fact("scene", f"In 1412, sailors carried cedar beams up the cliff path to the {place}."),
        _fact("turn", "The cedar beams were abandoned on the cliff path after the harbor collapsed."),
        _fact("end", "In 1890, shepherds burned the cedar beams from the cliff path for warmth."),
        _fact("myth", f"Early travelers once thought the painted chamber of the {place} was a royal tomb."),
        _fact("proof", "The painted chamber held grain jars and loom weights, and no royal tomb goods."),
        _fact("open", "Researchers debate whether the bronze bells marked prayers or market hours."),
        _fact("side", "The bronze bells hung above the market gate."),
    ]
    tail = f" by {place[-1]}arrow {place[-1]}olden {place[-1]}ington"      # each topic's own words in all of its facts
    for f in facts:
        f["statement"] = f["statement"].rstrip(".") + tail + "."
    return {"topic_id": topic, "built_at": "2026-11-01T00:00:00+00:00", "facts": facts, "sources": [
        {"title": f"The Survey: {f['id']}", "url": f"https://en.wikipedia.org/wiki/{f['id']}"} for f in facts]}


@pytest.fixture
def desk(db, monkeypatch, tmp_path):
    """The bank's topics, each a published episode with a sheet of its own; text posts on, the week's formats, no
    dates."""
    monkeypatch.setattr(config, "TIMEZONE", config.POST_TIMEZONE)
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", False)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "tue:f5", "wed:f3", "thu:f4", "fri:f2"])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "19:00"])
    monkeypatch.setattr(history_dates, "FILE", tmp_path / "dates.json")
    feed_budget._kept.clear()
    monkeypatch.setattr(config, "CAPTION_NEAR_DUPLICATE", 0.99, raising=False)   # one story, eight times
    template = db.list_all_topics()[0]
    with db._conn() as conn:
        for n in range(4, 9):   # eight topics: a week's posts and one to spare
            conn.execute("INSERT INTO topics (id, title, editorial_json, status) VALUES (?, ?, ?, 'published')",
                         (f"extra_{n}", f"Site number {n}", json.dumps({"sensitivity": []})))
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": []}),))
    assert template
    topics = [t["id"] for t in db.list_all_topics()]
    for n, topic in enumerate(topics):
        db.create_run(f"run_{topic}", topic)
        db.update_run(f"run_{topic}", "published", script_payload={"topic_id": topic, "title": f"Episode {n}",
                                                                   "narration_script": "A quiet place."})
        with db._conn() as conn:
            conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?",
                         (f"2026-12-{n + 1:02d}T00:00:00+00:00",) * 2 + (f"run_{topic}",))
    sheets = {t: _sheet(t, f"fort {chr(65 + n)}") for n, t in enumerate(topics)}
    monkeypatch.setattr("src.fact_sheet.used_sheet", lambda topic_id, *a, **k: json.loads(json.dumps(
        sheets.get(topic_id) or {})))
    db.topics, db.sheets = topics, sheets
    return db


# ------------------------------------------------------------------ stand-ins
FEELING = "It is hard not to picture the quiet after that."
QUESTION = "Would you have kept going, or walked away?"


def _good(prompt):
    """A draft that passes the rules, built from the facts the prompt gives: each fact in its own words, then the line
    of feeling and a question."""
    import re
    facts = re.findall(r"^- \[([^\]]+)\] \w+: (.+?)(?: DISPUTED.*)?$", prompt, re.M)
    fmt = re.search(r"Format: \W*([^\"\\]+)", prompt)[1]
    low = int(re.search(r"(\d+)-\d+ words", prompt)[1])
    paragraphs = [[(text, [fid])] for fid, text in facts]
    n = sum(len(t.split()) for _, t in facts)
    fid, text = facts[-1]
    k = 0
    while n < low - 14:
        k += 1
        paragraphs.append([(("Say it aloud", "And again", "Slowly now", "Again", "Still")[k % 5] + ": "
                            + text[0].lower() + text[1:], [fid])])
        n += len(text.split()) + 3
    if "call" in fmt:
        paragraphs.append([("Nobody knows which.", [facts[0][0]])])
    paragraphs += ([] if "NEEDS CARE" in prompt else [[(FEELING, [])]]) + [[(QUESTION, [])]]
    if "by the calendar of the time" in prompt:
        paragraphs[0][0] = (paragraphs[0][0][0].rstrip(".") + ", by the calendar of the time.", paragraphs[0][0][1])
    return ft.TextPostDraft(paragraphs=[ft._Paragraph(sentences=[ft._Sentence(text=t, fact_ids=i) for t, i in p])
                                        for p in paragraphs])


class Models:
    """The writer, both fact checks and the second reader."""

    def __init__(self):
        self.prompts, self.reads, self.scores, self.down = [], [], [], False

    def write(self, system, prompt, schema, **kw):
        if self.down:
            raise RuntimeError("quota reached")
        self.prompts.append(prompt)
        return _good(prompt)

    def call(self, system, prompt, schema, **kw):
        if schema is feed_reader.ReaderReport:
            self.reads.append(prompt)
            free = [line[2:] for line in prompt.split("Lines that cite no fact:\n")[1].splitlines()]
            base = {"true": 5, "clear": 5, "pulls": 5, "warm": 4, "invites": 4, "humour": False, "holds_back": False,
                    "pretends_an_answer": False}
            return feed_reader.ReaderReport(**{**base, "free_lines": [
                {"line": x, "states_something": False} for x in free], **(self.scores.pop(0) if self.scores else {})})
        if schema is trace_check.TraceReport:
            return trace_check.TraceReport(claims=[trace_check.TracedClaim(
                claim="x", where="caption", fact_ids=["one"], verdict="traced", note="ok",
                claim_type="rhetorical_framing")])
        return trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
            claim="x", where="caption", verdict="supported", quote_ids=[1], note="ok")])


@pytest.fixture
def models(monkeypatch):
    m = Models()
    monkeypatch.setattr(script_engine, "_structured", m.write)
    monkeypatch.setattr(free_llm, "call", m.call)
    monkeypatch.setattr(free_llm, "structured", lambda system, prompt, schema, **kw: m.call(system, prompt, schema))
    return m


@pytest.fixture
def clock(monkeypatch):
    """The screens' clock at SUNDAY."""
    real = ft.slot_for
    monkeypatch.setattr(ft, "slot_for", lambda db, post, now=None: real(db, post, now or SUNDAY))


def _said():
    said = []
    return said, lambda text, buttons=None, **item: said.append((text, buttons, item))


def _by_day(db):
    return {ft._day(p["detail"]["slot"]): p for p in db.list_scheduled_posts((ft.DRAFT, "pending"))
            if p["kind"] == "fb_text"}


def _codes(rows):
    return [b["callback_data"] for row in rows for b in row]


ENTRY = {"month_day": "01-05", "year": 1927, "calendar": "gregorian",
         "event": "On January 5, 1927, divers lifted a bronze lamp from the bay of Marrow.",
         "facts": [{"id": f"f{n}", "statement": text, "sources": ["https://a.org/1", "https://b.org/2"]}
                   for n, text in (
             (1, "The lamp still had its wick."), (2, "A cook had scratched his mark on the handle."),
             (3, "It had burned for a crew of 12."))],
         "sensitivity": [], "sources": ["https://a.org/1", "https://b.org/2"], "conflict": "", "subject": "Marrow lamp",
         "fit": "core", "wording": ["say: by the usual account"], "source_names": ["Marrow Museum", "The Bay Survey"],
         "check": {"verdict": "OK", "date": "2026-12-27", "day": "confirmed",
                   "facts": {f"f{n}": "confirmed_by_two" for n in (1, 2, 3)}}}


SHIPPED = history_dates.load()        # the calendar as it ships, read before any test puts another in its place


def _dates(*entries):
    history_dates.FILE.write_text(json.dumps(list(entries)), encoding="utf-8")
    history_dates._cache.clear()


# ------------------------------------------------------------------ the dates
def test_a_date_is_used_only_when_its_fact_check_and_two_sites_stand_behind_it():
    assert history_dates.problems(ENTRY) == [] and history_dates.unused_reason(ENTRY) == ""
    check = ENTRY["check"]
    one_page = {**check["facts"], "f2": "one_source"}
    for change, why in (
            ({"check": None}, "not fact-checked"), ({"check": {**check, "verdict": "DROP"}}, "says DROP"),
            ({"check": {**check, "verdict": "FIX"}}, "not applied"), ({"check": {**check, "date": ""}}, "no date"),
            ({"check": {**check, "day": "doubtful"}}, "confirm the day"),
            ({"sources": ["https://a.org/1", "https://www.a.org/2"]}, "two independent"),
            ({"check": {**check, "facts": one_page}}, "fewer than 3"),
            ({"check": {**check, "facts": {**check["facts"], "f1": "wrong"}}}, "each of its facts"),
            ({"check": {**check, "facts": {}}}, "each of its facts"),
            ({"calendar": "julian"}, "gregorian_equivalent"), ({"year": 1488, "event": "In 1488."}, "1583"),
            ({"month_day": "02-30"}, "not a date"), ({"sensitivity": None}, "sensitivity"), ({"fit": "x"}, "fit"),
            ({"source_names": ["a.org"]}, "never an address")):
        assert why in history_dates.unused_reason({**ENTRY, **change}), change
    assert history_dates.unused_reason({**ENTRY, "check": {**check, "verdict": "FIX", "applied": True}}) == ""
    assert history_dates.unused_reason({**ENTRY, "conflict": "one page counts otherwise"}) == ""   # a note alone
    more = {**ENTRY, "facts": [*ENTRY["facts"], {**ENTRY["facts"][0], "id": "f4"}, {**ENTRY["facts"][0], "id": "f5"}],
            "check": {**check, "facts": {**one_page, "f4": "confirmed_by_two", "f5": "one_source"}}}
    assert [f["id"] for f in history_dates.sheet(more)["facts"]] == ["event", "f1", "f3", "f4"]   # confirmed ones alone


def test_the_file_shipped_holds_only_dates_that_may_be_used():
    from src.config import DATA_DIR
    data = json.loads((DATA_DIR / "history_dates.json").read_text(encoding="utf-8"))
    assert [history_dates.unused_reason(e) for e in data] == [""] * len(data)
    order = [(e["month_day"], e["year"]) for e in data]
    assert order == sorted(set(order))


def test_what_the_fact_check_corrected_is_not_in_the_file_as_it_first_read():
    """The ten entries that stand only with their corrected or added text, and the facts a post on them must tell."""
    text = (history_dates.DATA_DIR / "history_dates.json").read_text(encoding="utf-8")
    for old in ("there were reports as early as 1816", "where he had returned because his ship was damaged",
                "the welcome was hostile", "in south Wales, the first railway journey", "to settle a bet",
                "weighs around eight tons", "showed where the Great Temple", "yellow, red, white and black",
                "sold out as fast as it reached", "His first telegrams went to", "A week after the start, clay tablets",
                "where he soon uncovered a palace", "About eight million people watched", "four years late",
                "Visitors paid 50 cents each", "noticed a faint moving point", "why_surprising"):
        assert old not in text, old
    by = {(e["month_day"], e["year"]): e for e in json.loads(text)}
    assert not {"01-03", "02-03", "02-16", "03-05", "03-29", "04-05", "04-11", "04-20", "04-13", "04-26", "09-27"} & {
        day for day, _ in by}                                # held back by the coordinator
    onoda = history_dates.sheet(by[("03-09", 1974)])["facts"]
    assert any("killed about 30 people" in f["statement"] for f in onoda) and by[("03-09", 1974)]["sensitivity"]
    assert all(by[k]["sensitivity"] for k in (("01-24", 1848), ("06-30", 1908), ("08-12", 1990), ("03-18", 1990)))
    assert "still missing" in by[("03-18", 1990)]["recheck"]


def test_a_date_takes_its_own_day_in_the_audience_s_zone_and_is_told_once_in_two_years(desk):
    _dates({**ENTRY, "month_day": "01-06"})
    days = [MONDAY + timedelta(days=n) for n in range(7)]
    got = supply.week_dates(desk, days, [])
    assert list(got) == [date(2027, 1, 6)]                    # a Wednesday: a date takes any day's place
    pid = desk.add_scheduled_post(history_dates.key(ENTRY).replace("01-05", "01-06"), "fb_text",
                                  _at(date(2027, 1, 6)).isoformat(), [], status="published", detail={
                                      "slot": _at(date(2027, 1, 6)).isoformat(), "format": "F5", "text": "x",
                                      "run_id": "today-1927-01-06", "topic_id": history_dates.TOPIC,
                                      "subject": "Marrow lamp"})
    assert pid
    made = supply.told(desk)
    slot = _at(date(2028, 1, 6))
    assert supply.date_for(desk, date(2028, 1, 6), slot, made) is None
    assert supply.date_for(desk, date(2029, 1, 6), _at(date(2029, 1, 6)), made)
    # another date on the same subject keeps 21 days, and an episode on it 7
    _dates({**ENTRY, "month_day": "01-20", "subject": "The Marrow wreck"}, {**ENTRY, "month_day": "02-20"})
    assert supply.date_for(desk, date(2027, 1, 20), _at(date(2027, 1, 20)), made) is None
    assert supply.date_for(desk, date(2027, 2, 20), _at(date(2027, 2, 20)), made)
    with desk._conn() as conn:
        conn.execute("UPDATE topics SET title = 'The lamp of Marrow' WHERE id = ?", (desk.topics[0],))
    desk.add_scheduled_post(f"run_{desk.topics[0]}", "reel", _at(date(2027, 2, 15), 12).isoformat(), [])
    assert supply.date_for(desk, date(2027, 2, 20), _at(date(2027, 2, 20)), made) is None


def test_one_date_a_week_the_best_one_and_a_loose_one_only_alone(desk):
    core = [{**ENTRY, "month_day": f"01-{d:02d}", "year": y, "subject": s, "event": f"On that day in {y} it was found."}
            for d, y, s in ((4, 1911, "Aldon"), (5, 1912, "Brisk"), (7, 1927, "Corvel"))]
    loose = {**ENTRY, "month_day": "01-06", "subject": "Comet", "fit": "other"}
    days = [MONDAY + timedelta(days=n) for n in range(7)]
    _dates(*core, loose)
    assert [d.day for d in supply.week_dates(desk, days, [])] == [7]     # a hundred years: a round one comes first
    _dates(*core[:2], loose)
    assert [d.day for d in supply.week_dates(desk, days, [])] == [4]
    _dates(loose)
    assert [d.day for d in supply.week_dates(desk, days, [])] == [6]
    told = [supply.Told(history_dates.TOPIC, MONDAY, "pending", {"format": "F5"})]
    assert supply.week_dates(desk, days, told) == {}
    assert history_dates.same_subject(loose, "Comet Halley") and not history_dates.same_subject(loose, "Pompeii")


def test_a_sensitive_date_keeps_the_clear_day_of_the_sensitive_topics(desk):
    _dates({**ENTRY, "sensitivity": ["a wreck with deaths"]})
    day = date(2027, 1, 5)
    assert supply.date_for(desk, day, _at(day), [])
    with desk._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?",
                     (json.dumps({"sensitivity": ["deaths"]}), desk.topics[1]))
    desk.create_run("reel_next", desk.topics[1])
    with desk._conn() as conn:
        conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, created_at, updated_at) VALUES "
                     "('reel_next', 'reel', ?, 'pending', 'x', 'x')", (_at(date(2027, 1, 6), 12).isoformat(),))
    assert supply.date_for(desk, day, _at(day), []) is None
    # once it is out, the next text post keeps clear of it; a Reel or a carousel is never moved by one
    desk.add_scheduled_post("today-1927-01-09", "fb_text", _at(date(2027, 1, 9)).isoformat(), [], status="published",
                            detail={"sensitivity": ["deaths"]})
    with desk._conn() as conn:
        conn.execute("DELETE FROM scheduled_posts WHERE run_id = 'reel_next'")

        def why(day, **asked):
            return topic_policy.spacing_problem(conn, desk.topics[1], _at(date(2027, 1, day)), **asked)
        assert why(10, daily=True) == topic_policy.TOO_CLOSE and why(12, daily=True) == "" and why(10) == ""


def _reels_with_carousels(desk, first, days):
    """A Reel at each day's Reel time from `first`, published, each with its carousel waiting: a full schedule."""
    for n in range(days):
        at = post_schedule.reel_time(first + timedelta(days=n))
        run = f"full_{n}"
        desk.create_run(run, desk.topics[n % len(desk.topics)])
        desk.update_run(run, "published", script_payload={"title": run})
        desk.add_scheduled_post(run, "reel", at.isoformat(), [], status="published", detail={
            "posted_at": at.isoformat()})
        desk.add_scheduled_post(run, "carousel", None, ["c.jpg"], status="waiting")


@pytest.mark.parametrize("week_no", range(5))
def test_in_january_no_carousel_loses_its_slot_to_a_text_post(desk, monkeypatch, week_no):
    """Production's days: a carousel every day, to Facebook from Tuesday to Thursday, at 12:00 or 19:00 by turns; a text
    post every weekday at 09:00, at 08:00 where the grid comes at 12:00."""
    from src import posting_view
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monday = MONDAY + timedelta(days=7 * week_no)
    now = _at(monday, 0)
    _reels_with_carousels(desk, monday - timedelta(days=4), 7)

    def plan():
        found = posting_view.carousel_outlook(desk, now)["plan"]
        return {pid: (at, "facebook" in post_schedule.carousel_platforms(at, True)) for pid, at in found.items()}
    before = plan()
    booked: list[int] = []
    slots = [ft.slot_at(monday + timedelta(days=n), desk) for n in range(5)]
    for slot in slots:
        assert ft.feed_day_taken(desk, slot.date(), at=slot, now=now) is None, slot
        booked.append(desk.add_scheduled_post("today-x", "fb_text", slot.astimezone(UTC).isoformat(), []))
    assert plan() == before and len(before) == 7
    grids = {at.date(): at for at, facebook in before.values() if facebook}
    assert len(grids) == 3 and [d.isoweekday() for d in sorted(grids)] == [2, 3, 4]
    for slot, pid in zip(slots, booked, strict=True):
        grid = grids.get(slot.date())
        assert slot.hour == (8 if grid and grid.hour == 12 else 9)
        assert grid is None or grid - slot >= ft.GRID_APART
        assert ft.slot_problem(desk, ft.get(desk, pid), slot, slot) == ""


def test_a_text_post_gives_way_to_a_carousel_and_to_a_sensitive_reel_that_is_only_promised(desk, monkeypatch):
    from src import publishable
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["wed"])
    wednesday = MONDAY + timedelta(days=2)
    now = _at(MONDAY, 0)
    _reels_with_carousels(desk, MONDAY - timedelta(days=2), 1)
    early, near = _at(wednesday, 8), _at(wednesday, 9)
    grid = post_schedule.carousel_time(wednesday)
    assert abs(grid - near) < ft.GRID_APART or grid.hour == 19
    monkeypatch.setattr(config, "REEL_POST_TIMES", ["12:00", "12:00"])                 # its carousel's slot: 12:00
    assert "carousel" in ft.feed_day_taken(desk, wednesday, at=near, now=now)
    assert ft.feed_day_taken(desk, wednesday, at=early, now=now) is None
    # a sensitive text post beside a sensitive Reel an approval promised, a planned carousel of one, or an unknown one
    with desk._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": ["deaths"]}),))
        conn.execute("UPDATE runs SET updated_at = '2026-12-01T00:00:00+00:00'")
    assert supply.spaced(desk, _at(MONDAY + timedelta(days=1)), now=now) == topic_policy.TOO_CLOSE   # the carousel's
    later = _at(MONDAY + timedelta(days=9))
    assert supply.spaced(desk, later, now=now) == ""
    monkeypatch.setattr(publishable, "promised", lambda db, run_id="": [
        {"kind": "reel", "run_id": f"run_{desk.topics[1]}", "due_at": later.isoformat()}])
    assert supply.spaced(desk, later, now=now) == topic_policy.TOO_CLOSE
    monkeypatch.setattr(publishable, "promised", lambda db, run_id="": [])
    desk.add_scheduled_post(f"run_{desk.topics[1]}", "carousel", _at(MONDAY).isoformat(), [], status="unknown")
    assert supply.spaced(desk, later, now=now) == topic_policy.UNCONFIRMED


def test_an_old_calendar_s_day_is_said_as_one():
    old = {**ENTRY, "year": 1545, "calendar": "julian", "gregorian_equivalent": "01-15",
           "event": "On January 5, 1545, divers lifted a bronze lamp."}
    assert history_dates.unused_reason(old) == ""
    assert "by the calendar of the time" in ft.date_problems("On January 5, 1545, it was found.", old)[0]
    assert ft.date_problems("On January 5, 1545, by the calendar of the time, it was found.", old) == []
    assert ft.date_problems("On January 5 it was found.", ENTRY) == ["it does not name the year 1927"]


# ------------------------------------------------------------------ which episode
def test_every_published_episode_gives_facts_in_turn_and_no_topic_twice_in_a_week(desk, models, clock):
    said, say = _said()
    made = ft.plan_drafts(desk, SUNDAY, say=say)
    posts = _by_day(desk)
    assert len(made) == 5 and sorted(d.isoweekday() for d in posts) == [1, 2, 3, 4, 5]
    got = {d.isoweekday(): p["detail"]["format"] for d, p in posts.items()}
    assert got == {1: "F1", 2: "F2", 3: "F3", 4: "F4", 5: "F2"}     # no date for Tuesday: another format, said so
    assert "no checked date" in posts[MONDAY + timedelta(days=1)]["detail"]["format_note"]
    assert len({p["detail"]["topic_id"] for p in posts.values()}) == 5
    assert ft.plan_drafts(desk, SUNDAY) == []                        # each day once
    # what was told is never told again, and a topic comes back after a week at the soonest
    for p in posts.values():
        content_ledger.record(desk, ft.plan_for(p["detail"], p["id"]), "published")
    again = supply.rotation(desk, MONDAY + timedelta(days=5))
    assert {e.topic_id for e in again} == set(desk.topics) - {p["detail"]["topic_id"] for p in posts.values()}
    later = supply.rotation(desk, MONDAY + timedelta(days=20))
    assert len(later) == len(desk.topics) and later[0].topic_id not in {p["detail"]["topic_id"] for p in posts.values()}
    first = posts[MONDAY]["detail"]
    sel = supply.choose(desk, _at(MONDAY + timedelta(days=20)), ft.FORMATS["F1"],
                        [t for t in supply.told(desk) if t.topic_id == first["topic_id"]])
    e = next(e for e in supply.episodes(desk) if e.topic_id == first["topic_id"])
    used = supply.used_ids(e, desk.sheets[e.topic_id], supply.told(desk), MONDAY + timedelta(days=20))
    assert sel and {f["id"] for f in first["facts"]} <= used


def test_two_sensitive_topics_are_never_planned_beside_each_other(desk, models, clock):
    with desk._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": ["deaths"]}),))
    ft.plan_drafts(desk, SUNDAY)
    days = sorted(_by_day(desk))
    assert days and all((b - a).days > config.SENSITIVE_TOPIC_GAP_DAYS for a, b in zip(days, days[1:], strict=False))
    assert all("deaths" in p["detail"]["care"] for p in _by_day(desk).values())
    assert all("NEEDS CARE (deaths" in p for p in models.prompts)


def test_each_format_takes_the_facts_it_needs():
    sheet = _sheet("t", "fort A")

    class Ledger:   # nothing told yet
        def _conn(self):
            raise AssertionError
    run = {"run_id": "r", "topic_id": "t", "script_payload": {}}
    import src.content_ledger as ledger
    real, ledger.unused_facts = ledger.unused_facts, lambda *a, **k: sheet["facts"]
    try:
        got = {c: ft.select(None, run, sheet, ft.FORMATS[c], used=set()) for c in ("F1", "F2", "F3", "F4")}
        bare = ft.select(None, run, dict(sheet, facts=sheet["facts"][:1]), ft.FORMATS["F1"], used=set())
        flat_only = ft.select(None, run, sheet, ft.FORMATS["F1"], used={f["id"] for f in sheet["facts"][1:]})
    finally:
        ledger.unused_facts = real
    ids = {c: [f["id"] for f in s.facts] for c, s in got.items()}
    assert ids["F1"] == ["one", "two"] and ids["F2"] == ["myth", "proof"]
    assert ids["F3"] == ["scene", "turn", "end"] and ids["F4"][0] == "open" and "side" in ids["F4"]
    assert bare is not None and flat_only is None             # where a thing lies is never what a post opens with


def test_a_fact_a_reel_or_an_earlier_post_said_or_you_skipped_is_not_offered(desk):
    topic = desk.topics[0]
    sheet = desk.sheets[topic]
    e = next(e for e in supply.episodes(desk) if e.topic_id == topic)
    assert supply.used_ids(e, sheet, [], MONDAY) == set()
    said = supply.Told(topic, MONDAY - timedelta(days=30), "published", {"topic_id": topic, "facts": [], "text":
                       "A hidden cistern under the granite courtyard, cut by masons at the fort. "
                       + sheet["facts"][1]["statement"].split(" by ")[-1]})
    skipped = supply.Told(topic, MONDAY - timedelta(days=30), ft.SKIPPED, {
        "skipped_by": "operator", "facts": [sheet["facts"][3]]})
    assert supply.used_ids(e, sheet, [said, skipped], MONDAY) >= {"one", "scene"}
    assert "scene" not in supply.used_ids(e, sheet, [skipped], MONDAY + timedelta(days=60))


def test_an_empty_day_is_skipped_and_said_once(desk, models, clock, monkeypatch):
    monkeypatch.setattr("src.fact_sheet.used_sheet", lambda *a, **k: {})
    said, say = _said()
    assert ft.plan_drafts(desk, SUNDAY, say=say) == [] and models.prompts == []
    assert len(said) == 1 and "Monday: no draft, because nothing left fits" in said[0][0]
    ft.plan_drafts(desk, SUNDAY + timedelta(minutes=30), say=say)
    assert len(said) == 1 and not desk.list_scheduled_posts((ft.DRAFT, ft.SKIPPED))
    assert "Friday: no draft" in week.screen(desk, SUNDAY)[0]


def test_only_the_days_on_offer_are_written(desk, models, clock):
    saturday = SUNDAY - timedelta(days=1)
    assert week.week_end(saturday).date() == SUNDAY.date() and ft.plan_drafts(desk, saturday) == []
    assert week.week_end(SUNDAY.replace(hour=11)).date() == SUNDAY.date()        # 06:00: not yet
    assert week.week_end(SUNDAY).date() == MONDAY + timedelta(days=6)


# ------------------------------------------------------------------ the tone
def _sel(code="F1", care=()):
    facts = {f["id"]: f for f in _sheet("t", "fort A")["facts"]}
    ids = {"F1": ["one", "two"], "F4": ["open", "side"]}[code]
    return ft.Selection(ft.FORMATS[code], "r", "t", facts[ids[0]], [facts[i] for i in ids[1:]], list(care))


@pytest.mark.parametrize("line, why", [
    ("Imagine standing there in the dark, listening to water.", ""),
    ("Imagine crossing an empire for a singing statue, and it has the morning off.", ""),
    ("It kept forty families alive.", "number"), ("Two brothers dug it.", "number"),
    ("Pliny would have loved it.", "a name"), ("Somewhere, Napoleon is jealous.", "a name"),
    ("It was built because the river failed.", "a cause"), ("The case is closed: that settles it, settled.", "settled"),
])
def test_the_line_without_a_fact_states_none(line, why):
    found = ft.free_line_problem(line)
    assert (why in found) if why else found == ""


def test_the_first_word_is_read_as_a_name_too_unless_the_facts_have_it():
    sel = _sel()                                                         # its facts name the masons, not Caesar
    for line in ("Caesar would have smiled at that.", "Would Caesar have smiled?", "Vikings knew the feeling."):
        assert "a name the facts do not have" in ft.free_line_problem(line, sel), line
    for line in ("Masons know the feeling.", "Picture the quiet.", "Lost, and found.", "Standing there must be odd."):
        assert ft.free_line_problem(line, sel) == "", line
    assert "Napoleon" in ft.question_problem("Napoleon or patience?", sel)


@pytest.mark.parametrize("question, why", [
    ("Would you still have carved your name?", ""), ("Lost language, or the most patient joke ever written?", ""),
    ("Why did the masons hide it?", "given"), ("Would Caesar have dared?", "a name"),
    ("Were 40 people inside?", "number"),
])
def test_the_question_asks_and_claims_nothing(question, why):
    found = ft.question_problem(question, _sel())
    assert (why in found) if why else found == ""


def test_the_shape_is_held_and_the_examples_are_not_copied():
    draft = _good(ft._prompt(_sel(), "t"))
    body, trace = ft.assemble(draft)
    sheet = _sheet("t", "fort A")
    assert ft.copy_problems(body, trace, _sel(), sheet, {}) == []
    cut = [t for t in trace if t["sentence"] != QUESTION]
    assert any("end with a question" in p for p in ft.copy_problems(body.replace(QUESTION, ""), cut, _sel(), sheet, {}))
    more = [*trace[:-1], {"sentence": "What a morning.", "fact_ids": []}, trace[-1]]
    assert any("cite no fact" in p for p in ft.copy_problems(body, more, _sel(), sheet, {}))
    copied = ft.EXAMPLES[1].split("\n\n")
    assert any("copies the example" in p for p in ft.copy_problems("\n\n".join(copied), None, _sel(), sheet, {}))
    assert any("still open" in p for p in ft.copy_problems("The bronze bells hung above the market gate.", None,
                                                           _sel("F4"), sheet, {}))
    system = ft.WRITER_SYSTEM
    assert all(x in system for x in ft.EXAMPLES) and "base" in ft.EXAMPLES[0] and " leg" not in ft.EXAMPLES[0]
    assert "broke" not in ft.EXAMPLES[1]
    assert "NEEDS CARE (deaths)" in ft._prompt(_sel(care=["deaths"]), "t")


# ------------------------------------------------------------------ the second reader
def test_under_the_bar_the_writer_gets_one_rewrite_and_then_the_draft_is_not_offered(desk, models, clock):
    models.scores = [{"warm": 2, "weakest": "The last line is flat."}]
    assert len(ft.plan_drafts(desk, SUNDAY)) == 5
    assert any("warm 2/5" in p and "The last line is flat." in p for p in models.prompts)
    assert "Second reader: true to its facts 5/5" in ft.card(desk, _by_day(desk)[MONDAY])[0]
    models.scores = [{"pulls": 3}] * 6
    post = _by_day(desk)[MONDAY]
    before = len(models.prompts)
    desk.set_setting(week.SWAPS, json.dumps([post["id"]]))
    said, say = _said()
    assert week.do_swaps(desk, say, SUNDAY) == [] and len(models.prompts) == before + 6   # two other topics are tried
    assert ft.get(desk, post["id"])["status"] == ft.DRAFT and "The one there now stays" in said[0][0]


def test_a_draft_that_fails_makes_room_for_two_other_topics(desk, models, clock, monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1", "fri:f2"])
    low = {"warm": 2}
    models.scores = [low, low, low, low]                               # two topics fail, the third is written
    made = ft.plan_drafts(desk, SUNDAY)
    monday = [ft.get(desk, i) for i in made if ft._day(ft.get(desk, i)["detail"]["slot"]) == MONDAY]
    assert len({p["detail"]["topic_id"] for p in monday}) >= 1
    slots = [ft.get(desk, i) for i in made]
    failed = [p for p in slots if p["status"] == ft.SKIPPED]
    assert len(failed) == 2 and len({p["detail"]["topic_id"] for p in slots}) == 4
    assert len(_by_day(desk)) == 2 and week._empty(desk) == {}
    assert ft.plan_drafts(desk, SUNDAY) == []


def test_a_day_none_of_three_topics_fills_stays_empty_and_says_why(desk, models, clock, monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1"])
    models.scores = [{"warm": 2}] * 20
    assert len(ft.plan_drafts(desk, SUNDAY)) == ft.TRIES and ft.plan_drafts(desk, SUNDAY) == []
    assert _by_day(desk) == {} and "Monday: no draft, because the writer" in week.screen(desk, SUNDAY)[0]


def test_a_legend_is_told_as_one_from_the_first_line():
    lead = _fact("one", "Legend says that a bell under the lake rings before a storm.")
    proof = _fact("two", "Divers found a pump house under the lake in 1911, and no bell.")
    sel = ft.Selection(ft.FORMATS["F2"], "r", "t", lead, [proof])

    def found(first):
        body = f"{first}\n\nDivers went down in 1911. They found a pump house, and no bell.\n\nWould you have listened?"
        return [p for p in ft.copy_problems(body, None, sel, {"facts": [lead, proof]}, {}) if "legend" in p]
    assert found("A bell under the lake rings before a storm. Legend says so.")
    assert found("A queen was in a hurry, and a bell rang under the lake.")
    for first in ("Legend says a bell under the lake rings before a storm.", "People say a bell rings under the lake.",
                  "The bell was once thought to ring before a storm.", "A bell is said to ring under the lake."):
        assert found(first) == [], first
    assert "line 1 itself says that it is a legend" in ft.FORMAT_BRIEFS["F2"]


def test_a_week_of_details_gives_way_to_facts_that_fit_other_formats_and_to_a_second_good_date(desk):
    """More than three details in a week: another format's facts come first, then a second good date."""
    from collections import Counter
    days = [MONDAY + timedelta(days=n) for n in range(5)]

    def codes():
        return Counter(o[0].format.code for _, o in supply.plan(desk, days, []) if o)
    assert codes()["F1"] == 1                                          # every episode has facts for a story and more
    for sheet in desk.sheets.values():
        sheet["facts"] = [f for f in sheet["facts"] if f["id"] in ("place", "one", "two")]
    assert codes() == {"F1": 5}
    first = {**ENTRY, "month_day": "01-05"}
    second = {**ENTRY, "month_day": "01-07", "year": 1977, "subject": "Corvel",
              "event": "On January 7, 1977, the Corvel gate was opened."}
    _dates(first, second)
    assert codes() == {"F1": 3, "F5": 2}
    _dates(first, {**second, "year": 1978, "event": second["event"].replace("1977", "1978")})
    assert codes() == {"F1": 4, "F5": 1}                               # an ordinary second date does not
    _dates(first, {**second, "sensitivity": ["deaths"]})
    assert codes() == {"F1": 4, "F5": 1}


def test_the_reader_holds_what_the_rules_cannot():
    good = {"true": 5, "clear": 5, "pulls": 5, "warm": 5, "invites": 5, "humour": False, "holds_back": False,
            "pretends_an_answer": False}
    free = [FEELING, QUESTION]
    judged = [{"line": x, "states_something": False} for x in free]

    def found(care=(), **more):
        report = feed_reader.ReaderReport(**{**good, "free_lines": judged, **more})
        return feed_reader.problems(report, free, list(care))
    assert found() == [] and found(humour=True) == []
    assert "needs care" in found(["deaths"], humour=True)[0]
    assert "holds something back" in found(holds_back=True)[0] and "settled" in found(pretends_an_answer=True)[0]
    assert "states something" in found(free_lines=[judged[0], {**judged[1], "states_something": True}])[0]
    assert "did not judge" in found(free_lines=judged[:1])[0]
    assert "at least 4" in found(invites=3)[0]
    for left_out in ("humour", "holds_back", "pretends_an_answer", "free_lines"):       # no answer is no verdict
        with pytest.raises(ValueError):
            feed_reader.ReaderReport(**{k: v for k, v in {**good, "free_lines": judged}.items() if k != left_out})


@pytest.mark.parametrize("said, why", [
    ("Two sailors died on the rocks.", "deaths"), ("The bodies lay in peat.", "remains"),
    ("Her skeleton shows a healed arm.", "remains"), ("It was the grave of a weaver.", "remains"),
    ("The mummy wore gold.", "remains"), ("His remains were moved in 1811.", "remains"),
    ("The town fell in the war.", "war"), ("Plague emptied it.", "illness"), ("The ship sank in 1628.", "illness"),
    ("Enslaved masons cut the stone.", "slavery"), ("People still pray there.", "faith"),
    ("The temple is open.", "faith"), ("The Hopi tell it otherwise.", "people"),
    ("An Indigenous guide led them.", "people"),
    ("The purpose of the room remains unknown.", ""), ("The lamp still had its wick.", ""),
])
def test_a_word_of_death_war_faith_or_a_people_needs_care(said, why):
    found = supply.care_reasons(said)
    assert any(why in r for r in found) if why else found == []


def test_a_topic_nobody_assessed_needs_care_and_keeps_its_distance(desk):
    topic = desk.topics[0]
    e = next(e for e in supply.episodes(desk) if e.topic_id == topic)

    def marked():
        sel = ft.Selection(ft.FORMATS["F1"], e.run["run_id"], topic, _fact("a", "The lamp still had its wick."))
        supply.mark_care(desk, sel)
        return sel
    with desk._conn() as conn:
        conn.execute("UPDATE topics SET title = 'A lamp'")
    assert marked().care == [] and not marked().sensitive
    for editorial in ({}, {"sensitivity": [topic_policy.UNASSESSED]}):
        with desk._conn() as conn:
            conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?", (json.dumps(editorial), topic))
        assert marked().care == [supply.UNASSESSED] and marked().sensitive


def test_in_a_post_that_needs_care_only_the_question_cites_no_fact():
    sel = _sel(care=["deaths"])
    draft = _good(f"Format: \"The Detail\", 50-110 words\n{ft._fact_lines(sel)}")
    body, trace = ft.assemble(draft)
    assert any("only the question may cite no fact" in p for p in ft.copy_problems(body, trace, sel, {"facts": []}, {}))
    trace = [t for t in trace if t["sentence"] != FEELING]
    body = body.replace(FEELING + "\n\n", "")
    assert not any("care" in p for p in ft.copy_problems(body, trace, sel, {"facts": []}, {}))
    assert "no line without a fact but the question" in ft._prompt(sel, "A fort")


def test_only_a_well_sourced_fact_leads_a_post(desk):
    """One tier-1 source or two independent sites; one page of an ordinary site gives context at most."""
    page = {"url": "https://a.org/x", "tier": 2, "quote": "q"}
    for evidence, good in (([page], False), ([page, {**page, "url": "https://a.org/y"}], False),
                           ([page, {**page, "url": "https://b.org/x"}], True), ([{**page, "tier": 1}], True),
                           ([{**page, "tier": 3}, {**page, "url": "https://b.org/x", "tier": 3}], False)):
        assert ft.well_sourced({**_fact("a", "x"), "evidence": evidence}) is good, evidence
    topic = desk.topics[0]
    e = next(e for e in supply.episodes(desk) if e.topic_id == topic)
    for code in ("F1", "F2", "F3", "F4"):
        sheet = json.loads(json.dumps(desk.sheets[topic]))
        assert ft.select(desk, e.run, sheet, ft.FORMATS[code], used=set())
        for f in sheet["facts"]:
            f["evidence"] = [{**x, "tier": 2} for x in f["evidence"]]
        assert ft.select(desk, e.run, sheet, ft.FORMATS[code], used=set()) is None, code


def test_a_fact_found_wrong_is_never_told_until_it_is_corrected(monkeypatch):
    [held] = supply.held_facts()["gobekli_tepe_enclosure_d"]
    other = _fact("b", "The pillars stand in rings.")
    monkeypatch.setattr("src.fact_sheet.used_sheet", lambda *a, **k: {"facts": [_fact("a", held["statement"]), other]})
    assert supply.sheet_of("gobekli_tepe_enclosure_d")["facts"] == [other] and len(supply.sheet_of("x")["facts"]) == 2
    better = _fact("a", "Digging at Göbekli Tepe began in 1995.")
    monkeypatch.setattr("src.fact_sheet.used_sheet", lambda *a, **k: {"facts": [better, other]})
    assert supply.sheet_of("gobekli_tepe_enclosure_d")["facts"] == [better, other]


def test_a_date_s_post_names_its_publishers_and_says_what_it_must(desk):
    assert history_dates.unused_reason({**ENTRY, "source_names": []}).startswith("source_names")
    sel, _, sheet = supply.date_selection({**ENTRY, "must": ["f2"], "must_say": ["by the usual account"]})
    assert ft.full_text("Words.", sel.sources(sheet)).endswith("Source: Marrow Museum; The Bay Survey")

    def found(text, trace):
        return [p for p in ft.copy_problems(text, trace, sel, sheet, {}) if "must" in p]
    line = "On January 5, 1927, by the usual account, divers lifted a bronze lamp from the bay of Marrow."
    trace = [{"sentence": line, "fact_ids": ["event"]}]
    assert any("leaves out f2" in p for p in found(line, trace))
    assert found(line, [*trace, {"sentence": "A cook had scratched his mark.", "fact_ids": ["f2"]}]) == []
    assert any("by the usual account" in p for p in found(line.replace(" by the usual account,", ""), trace))
    assert any("leaves out f2" in p for p in found(line, None))          # your own text too
    assert found(line + " A cook had scratched his mark on the handle.", None) == []
    laocoon, venus = (next(e for e in SHIPPED if e["subject"] == s) for s in ("Laocoon", "Venus Milo"))
    for e in (laocoon, venus):
        assert e["must_say"] == ["by the usual account"] and "by the usual account" in e["event"]
    assert all(1 <= len(e["source_names"]) <= 2 for e in SHIPPED) and len(SHIPPED) == 58


def test_an_episode_on_a_date_s_subject_keeps_off_that_week(desk):
    topic = desk.topics[0]
    with desk._conn() as conn:
        conn.execute("UPDATE topics SET title = 'The lamp of Marrow bay' WHERE id = ?", (topic,))
    told = [supply.Told(history_dates.TOPIC, MONDAY + timedelta(days=1), ft.DRAFT, {"subject": "Marrow lamp"})]
    assert topic not in {e.topic_id for e in supply.rotation(desk, MONDAY + timedelta(days=4), told)}
    assert topic in {e.topic_id for e in supply.rotation(desk, MONDAY + timedelta(days=9), told)}


def test_your_own_words_are_said_to_be_unread(planned):
    post = _by_day(planned)[MONDAY]
    planned.update_scheduled_post(post["id"], ft.DRAFT, detail=dict(post["detail"], edited=True))
    text = ft.card(planned, ft.get(planned, post["id"]))[0]
    assert "Your own words: not read again" in text and "Second reader" not in text


def test_the_four_dates_the_review_named_need_care():
    held = {(e["month_day"], e["year"]): e["sensitivity"] for e in SHIPPED}
    assert all(held[k] for k in (("10-11", 1982), ("08-18", 1590), ("02-21", 1978), ("12-17", 1790)))


class _Outage:
    """One of the models does not answer; `kind` is what is asked of it."""

    def __init__(self, monkeypatch, models, schema):
        self.up, self.asked = False, []

        def call(system, prompt, asked, **kw):
            self.asked.append(asked)
            if asked is schema and not self.up:
                from src.llm import LLMError
                raise LLMError("overloaded")
            return models.call(system, prompt, asked, **kw)
        monkeypatch.setattr(free_llm, "call", call)
        monkeypatch.setattr(free_llm, "structured", lambda system, prompt, asked, **kw: call(system, prompt, asked))


@pytest.mark.parametrize("schema", [feed_reader.ReaderReport, trace_check.TraceReport])
def test_an_outage_keeps_the_written_draft_and_asks_only_the_missing_check(desk, models, clock, monkeypatch, schema):
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1"])
    out = _Outage(monkeypatch, models, schema)
    said, say = _said()
    assert ft.plan_drafts(desk, SUNDAY, say=say) == [] and len(models.prompts) == 1
    assert not desk.list_scheduled_posts((ft.DRAFT, ft.SKIPPED)) and "did not answer" in week.screen(desk, SUNDAY)[0]
    out.up, before = True, len(out.asked)
    assert ft.plan_drafts(desk, SUNDAY + timedelta(minutes=30)) == [] and len(out.asked) == before    # not yet
    assert len(ft.plan_drafts(desk, SUNDAY + timedelta(minutes=61))) == 1
    assert len(models.prompts) == 1                                     # the draft was not written a second time
    again = out.asked[before:]
    assert again.count(schema) == 1 and (schema is trace_check.TraceReport or trace_check.TraceReport not in again)
    assert week._empty(desk) == {} and _by_day(desk)[MONDAY]["status"] == ft.DRAFT


def test_an_outage_is_asked_three_times_a_day_at_most_and_never_said_alone(desk, models, clock, monkeypatch):
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["wed:f1"])
    out = _Outage(monkeypatch, models, feed_reader.ReaderReport)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    said, say = _said()
    for half_hours in range(24):                                        # Sunday 10:00 to 22:00
        ft.plan_drafts(desk, SUNDAY + timedelta(minutes=30 * half_hours), say=say)
    assert out.asked.count(feed_reader.ReaderReport) == feed_budget.TRIES_A_DAY and len(models.prompts) == 1
    assert len(said) == 1 and said[0][2]["key"] == "fbweek-empty"       # the week's own message, once
    ft.plan_drafts(desk, SUNDAY + timedelta(days=1), say=say)           # the next day it is asked again
    assert out.asked.count(feed_reader.ReaderReport) == feed_budget.TRIES_A_DAY + 1 and len(said) == 1


def test_the_week_s_limit_stops_new_drafts_until_monday(desk, models, clock, monkeypatch):
    from src import ops
    real = models.write

    def dear(system, prompt, schema, **kw):
        ops.record_llm_call("fb_text_post", "claude-opus-5-5", 1.0, tokens_in=200_000, tokens_out=160_000)   # $4
        return real(system, prompt, schema, **kw)
    monkeypatch.setattr(script_engine, "_structured", dear)
    assert len(ft.plan_drafts(desk, SUNDAY)) == 2 and feed_budget.spent(desk, SUNDAY) == 8.0
    assert ft.plan_drafts(desk, SUNDAY + timedelta(hours=2)) == [] and len(models.prompts) == 2
    assert "limit for writing them is reached ($8)" in week.screen(desk, SUNDAY)[0]
    monday = SUNDAY + timedelta(days=1)
    assert feed_budget.spent(desk, monday) == 0 and len(ft.plan_drafts(desk, monday)) == 2
    assert feed_budget.equivalent("gemini-3.8-flash", 1_000_000, 0) > 0     # free quota counts at the paid price


def test_nothing_is_asked_while_paused_or_off(planned):
    before = len(planned.models.prompts)
    post = _by_day(planned)[MONDAY]
    planned.set_setting(week.SWAPS, json.dumps([post["id"]]))
    planned.set_setting(control.PAUSED_KEY, "true")
    assert week.do_swaps(planned, planned.say, SUNDAY) == [] and ft.plan_drafts(planned, SUNDAY) == []
    assert "paused" in planned.tap("v2.weekswap", str(post["id"]))[0]
    planned.set_setting(control.PAUSED_KEY, "false")
    feed_switch.choose(planned, "text", False)
    assert week.do_swaps(planned, planned.say, SUNDAY) == [] and len(planned.models.prompts) == before
    assert week._swapping(planned) == [post["id"]]                       # it stays asked for
    feed_switch.choose(planned, "text", True)
    assert len(week.do_swaps(planned, planned.say, SUNDAY)) == 1


def test_a_draft_nobody_approved_ends_at_its_slot_and_the_next_week_says_so(planned):
    monday, tuesday = (_by_day(planned)[MONDAY + timedelta(days=n)] for n in (0, 1))
    key = ft.item_key(monday["id"])
    notifications.post(planned, notifications.NEEDS, key, "x")
    said = len(planned.said)
    wednesday = _at(MONDAY + timedelta(days=2), 0)
    week.do_swaps(planned, planned.say, wednesday)
    for p in (monday, tuesday):
        assert ft.get(planned, p["id"])["status"] == ft.EXPIRED
    assert not notifications.has_open(planned, key) and len(planned.said) == said      # never said on its own
    told, day = supply.told(planned), MONDAY + timedelta(days=3)
    assert monday["detail"]["topic_id"] in {e.topic_id for e in supply.rotation(planned, day, told)}
    assert not supply._date_told(planned, ENTRY, date(2027, 1, 5), told)               # its facts and its date are free
    ft.plan_drafts(planned, SUNDAY + timedelta(days=7), say=planned.say)
    text, _, item = planned.said[-1]
    assert "Not posted last week:" in text and "Mon: The Detail" in text and "not approved in time" in text
    assert text.count("not approved in time") == 5 and item["matter"] != planned.said[0][2]["matter"]


# ------------------------------------------------------------------ the week on one screen
@pytest.fixture
def planned(desk, models, clock, monkeypatch):
    _dates(ENTRY)
    said, say = _said()
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    ft.plan_drafts(desk, SUNDAY, say=say)
    desk.said, desk.say, desk.models = said, say, models
    desk.tap = lambda code, arg="": week.answer(desk, code, arg, SUNDAY)
    return desk


def _ask(desk):
    """Approve all, tapped on the page as it is shown now."""
    return desk.tap("v2.weekask", next(c for c in _codes(desk.tap("v2.week")[1]) if c.startswith("v2.weekask:")
                                       ).partition(":")[2])


def test_the_week_comes_in_one_message_and_shows_every_post_word_for_word(planned):
    from src.telegram_pages import shown_len
    assert len(planned.said) == 1
    text, buttons, item = planned.said[0]
    assert item["key"] == "fbweek" and item["section"] == "needs" and "Facebook posts to approve: 5" in text
    assert _codes(buttons) == ["v2.week:"]
    text, rows = planned.tap("v2.week")
    posts = _by_day(planned)
    import html
    for p in posts.values():
        assert html.escape(p["detail"]["text"]) in text
    assert "Today in history: 5 Jan 1927" in text and "Checked against a.org, b.org" in text
    assert "Source: The Survey" in text and f"The Detail: {week.about(planned, posts[MONDAY])}" in text
    assert "5 to approve · 0 approved" in text and shown_len(text) > 0
    assert "✅ Approve all (5)" in [b["text"] for row in rows for b in row]
    first = posts[MONDAY]["id"]
    assert {f"fbtedit:{first}", f"v2.weekskip:{first}", f"v2.weekswap:{first}"} <= set(_codes(rows))
    assert telegram_ui.long_labels(rows) == [] and "<code>" not in text
    assert "https://a.org/1" in ft.card(planned, posts[MONDAY + timedelta(days=1)])[0]    # each fact with its pages
    assert "Fact-checked on 2026-12-27" in ft.card(planned, posts[MONDAY + timedelta(days=1)])[0]
    said_so = [p for p in (*planned.models.prompts, *planned.models.reads) if "by the usual account" in p]
    assert len(said_so) == 2   # the writer and the second reader both get the wording rule


def test_approve_all_asks_once_more_and_books_exactly_what_was_shown(planned):
    text, rows = _ask(planned)
    assert "Approve 5 posts for 5 days?" in text and planned.list_scheduled_posts(("pending",)) == []
    go = next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2]
    text, _ = planned.tap("v2.weekgo", go)
    booked = planned.list_scheduled_posts(("pending",))
    assert "5 posts approved and booked" in text and len(booked) == 5
    assert all(p["due_at"] == p["detail"]["slot"] and p["detail"]["approved"] == ft.text_sha(p["detail"]["text"])
               for p in booked)
    with planned._conn() as conn:
        rows = conn.execute("SELECT COUNT(*) FROM content_ledger WHERE state = 'booked' AND item = 'fact'").fetchone()
    assert rows[0] >= 10
    text, _ = planned.tap("v2.weekgo", go)                    # the same button again
    assert "already used" in text and len(planned.list_scheduled_posts(("pending",))) == 5


def test_approve_all_is_for_the_page_that_was_read(planned):
    _, rows = planned.tap("v2.week")
    code = next(c for c in _codes(rows) if c.startswith("v2.weekask:")).partition(":")[2]
    assert "Approve 5 posts for 5 days?" in planned.tap("v2.weekask", code)[0]
    post = _by_day(planned)[MONDAY]
    planned.update_scheduled_post(post["id"], ft.DRAFT, detail=dict(post["detail"], text="Other words.", revision=2))
    for stale in (code, ""):
        text, rows = planned.tap("v2.weekask", stale)
        assert "changed since you read it" in text and not any(c.startswith("v2.weekgo") for c in _codes(rows))
    assert not planned.list_scheduled_posts(("pending",))


def test_a_post_another_one_is_written_for_stays_out_of_approve_all(planned):
    posts = _by_day(planned)
    monday, tuesday = posts[MONDAY], posts[MONDAY + timedelta(days=1)]
    planned.tap("v2.weekswap", str(monday["id"]))
    text, rows = _ask(planned)
    assert "Approve 4 posts for 4 days?" in text and "Mon: another one is being written" in text
    token = next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2]
    planned.tap("v2.weekswap", str(tuesday["id"]))            # tapped after the question: nothing is booked
    assert "Nothing was approved" in planned.tap("v2.weekgo", token)[0]
    assert not planned.list_scheduled_posts(("pending",))


def test_approve_all_books_no_day_but_the_one_shown(planned):
    """A detail whose day was taken meanwhile could go on another Monday: never by Approve all."""
    monday = _by_day(planned)[MONDAY]
    planned.add_scheduled_post("today-1900-01-04", "fb_text", _at(MONDAY).isoformat(), [])
    assert ft.slot_for(planned, monday).date() == MONDAY + timedelta(days=7)
    text, _ = _ask(planned)
    assert "Approve 4 posts for 4 days?" in text and "Mon: its day is taken" in text


def test_approve_all_stands_on_the_last_page_only(planned):
    from src import telegram_pages, telegram_state
    telegram_state.initialize(planned)
    text, rows = planned.tap("v2.week")
    text += "\n" + "One more line to read. " * 400
    first = telegram_pages.panel(planned, text, rows)
    assert "Page 1 of" in first[0] and not any(c.startswith("v2.weekask") for c in _codes(first[1]))
    assert any(c.startswith("v2.weekskip") for c in _codes(first[1]))
    key = next(c for c in _codes(first[1]) if c.startswith("page:")).split(":")[1]
    last = telegram_pages.render(planned, key, int(first[0].split(" of ")[1].split("<")[0]) - 1)
    assert any(c.startswith("v2.weekask") for c in _codes(last[1]))


def test_a_swap_of_a_swap_still_takes_the_booked_ones_place(planned):
    _, rows = _ask(planned)
    planned.tap("v2.weekgo", next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2])
    booked = _by_day(planned)[MONDAY]
    planned.tap("v2.weekswap", str(booked["id"]))
    [first] = week.do_swaps(planned, planned.say, SUNDAY)
    planned.tap("v2.weekswap", str(first))
    [second] = week.do_swaps(planned, planned.say, SUNDAY)
    assert ft.get(planned, second)["detail"]["replaces"] == booked["id"] and ft.get(planned, booked["id"])[
        "status"] == "pending" and ft.get(planned, first)["status"] == ft.SKIPPED
    _, rows = _ask(planned)
    planned.tap("v2.weekgo", next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2])
    assert ft.get(planned, booked["id"])["status"] == "cancelled" and ft.get(planned, second)["status"] == "pending"


def test_an_edited_date_keeps_its_rules(planned):
    """A date's post read back from its row is still a date's: its year, its wording, its own facts as its sheet."""
    post = _by_day(planned)[MONDAY + timedelta(days=1)]
    sel = ft._selection(post["detail"])
    assert sel.entry["year"] == 1927 and sel.sensitive is False
    body = ft.body_of(post["detail"]["text"])
    text, _ = ft.set_text(planned, post, "1", body.replace("1927", "that year"))
    assert "does not name the year 1927" in text
    text, _ = ft.set_text(planned, post, "1", body + " Truly.")
    assert "Your text is in, checked" in text and ft.get(planned, post["id"])["detail"]["revision"] == 2


def test_a_post_that_changed_after_the_question_keeps_everything_unbooked(planned):
    _, rows = _ask(planned)
    go = next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2]
    post = _by_day(planned)[MONDAY]
    planned.update_scheduled_post(post["id"], ft.DRAFT, detail=dict(post["detail"], text="Another text.", revision=2))
    text, _ = planned.tap("v2.weekgo", go)
    assert "Nothing was approved: Mon changed" in text and planned.list_scheduled_posts(("pending",)) == []


def test_an_approved_post_whose_text_or_slot_changed_is_held_at_its_slot(planned, monkeypatch):
    _, rows = _ask(planned)
    planned.tap("v2.weekgo", next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2])
    sent = []
    monkeypatch.setattr("src.publisher.requests.post", lambda url, data=None, **k: sent.append(
        data) or SimpleNamespace(status_code=200, json=lambda: {"success": True, "results": {"facebook": {
            "success": True, "post_url": "https://facebook.example/1"}}}))
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted, c.notices = planned, True, False, []
    c._alert = lambda text, **k: c.notices.append(text)
    c.publisher = MetaPublisher(planned, publishers=[UploadPostPublisher(api_key="k", user="u", facebook_page_id="1")])
    monday, tuesday, wednesday = (next(p for p in planned.list_scheduled_posts(("pending",))
                                       if ft._day(p["due_at"]) == MONDAY + timedelta(days=n)) for n in range(3))
    planned.update_scheduled_post(monday["id"], "pending", detail=dict(monday["detail"], text="Tampered."))
    c._post_one_due(ft.get(planned, monday["id"]), _at(MONDAY) + timedelta(minutes=1))
    assert sent == [] and ft.get(planned, monday["id"])["status"] == "failed"
    planned.update_scheduled_post(wednesday["id"], "pending", due_at=_at(MONDAY + timedelta(days=4), 15).isoformat())
    c._post_one_due(ft.get(planned, wednesday["id"]), _at(MONDAY + timedelta(days=4), 15) + timedelta(minutes=1))
    assert sent == [] and ft.get(planned, wednesday["id"])["status"] in ("failed", "expired")
    c._post_one_due(ft.get(planned, tuesday["id"]), _at(MONDAY + timedelta(days=1)) + timedelta(minutes=1))
    assert len(sent) == 1 and ("title", tuesday["detail"]["text"]) in sent[0]      # the date's post, as approved
    assert ft.get(planned, tuesday["id"])["status"] == "published"
    assert "Today in history" in c.notices[-1]


def test_skip_takes_one_out_and_brings_it_back(planned):
    post = _by_day(planned)[MONDAY]
    text, rows = planned.tap("v2.weekskip", str(post["id"]))
    assert "Mon skipped" in text and "4 to approve" in text and f"fbtundo:{post['id']}" in _codes(rows)
    assert "Nothing changed" in planned.tap("v2.weekskip", str(post["id"]))[0]
    ft.handle(planned, "fbtundo", str(post["id"]))
    assert "5 to approve" in planned.tap("v2.week")[0]


def test_swap_keeps_the_post_until_another_one_is_written(planned):
    post = _by_day(planned)[MONDAY]
    text, _ = planned.tap("v2.weekswap", str(post["id"]))
    assert "is being written" in text and ft.get(planned, post["id"])["status"] == ft.DRAFT
    made = week.do_swaps(planned, planned.say, SUNDAY)
    new = _by_day(planned)[MONDAY]
    assert made == [new["id"]] and new["id"] != post["id"] and new["detail"]["topic_id"] != post["detail"]["topic_id"]
    assert ft.get(planned, post["id"])["status"] == ft.SKIPPED and week.do_swaps(planned, planned.say, SUNDAY) == []
    assert ft._for_slot(planned, _at(MONDAY))["id"] == new["id"]
    assert ft.plan_drafts(planned, SUNDAY) == []


def test_a_booked_post_is_replaced_only_when_the_new_one_is_approved(planned):
    _, rows = _ask(planned)
    planned.tap("v2.weekgo", next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2])
    old = _by_day(planned)[MONDAY]
    planned.tap("v2.weekswap", str(old["id"]))
    [new_id] = week.do_swaps(planned, planned.say, SUNDAY)
    assert ft.get(planned, old["id"])["status"] == "pending"
    text, rows = planned.tap("v2.week")
    assert "Takes the place of the approved post" in text and "1 to approve" in text
    _, rows = _ask(planned)
    planned.tap("v2.weekgo", next(c for c in _codes(rows) if c.startswith("v2.weekgo:")).partition(":")[2])
    assert ft.get(planned, old["id"])["status"] == "cancelled" and ft.get(planned, new_id)["status"] == "pending"
    assert sum(ft._day(p["due_at"]) == MONDAY for p in planned.list_scheduled_posts(("pending",))) == 1


def test_the_week_s_screens_are_wired_into_the_bot(planned):
    handle = control.make_command_handler(planned, lambda: None, lambda *a: "")
    for code in ("v2.week", "v2.weekask", "v2.weekgo", "v2.weekskip", "v2.weekswap", "v2.weekrep"):
        text, rows = handle(code, "")
        assert text and code in telegram_ui.SCREENS and telegram_ui.long_labels(rows) == []
        assert sum(c == "cdash:" for c in _codes(telegram_ui.with_nav(rows, telegram_ui.parent_of(code)))) == 1
    assert "v2.week:" in _codes(handle("v2.feed", "")[1]) and "v2.weekgo" in telegram_ui.STARTS
    assert control.audit_action_name("v2.weekgo:x") == "Approve all Facebook posts"


def test_the_item_is_answered_when_nothing_waits_any_more(planned):
    from src.notifications import actions_from
    notifications.post(planned, notifications.NEEDS, "fbweek", "x", actions=actions_from([[week.OPEN]]))
    for p in _by_day(planned).values():
        ft.handle(planned, "fbtskip", str(p["id"]))
    week.settle(planned, SUNDAY)
    assert not notifications.has_open(planned, "fbweek")


# ------------------------------------------------------------------ the day shared with a carousel
def test_the_photo_grid_shares_a_midweek_day_four_hours_apart_and_no_other(desk):
    tuesday, friday = MONDAY + timedelta(days=1), MONDAY + timedelta(days=4)
    assert ft.shares_the_day(tuesday, _at(tuesday), _at(tuesday, 13)) and not ft.shares_the_day(
        tuesday, _at(tuesday), _at(tuesday, 12)) and not ft.shares_the_day(friday, _at(friday), _at(friday, 19))
    run = f"run_{desk.topics[0]}"
    car = desk.add_scheduled_post(run, "carousel", _at(tuesday, 19).isoformat(), ["c.jpg"])
    assert ft.feed_day_taken(desk, tuesday, at=_at(tuesday)) is None and ft.feed_day_taken(desk, tuesday)
    with desk._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET due_at = ? WHERE id = ?", (_at(tuesday, 12).isoformat(), car))
    assert "carousel" in ft.feed_day_taken(desk, tuesday, at=_at(tuesday))
    with desk._conn() as conn:
        conn.execute("DELETE FROM scheduled_posts WHERE id = ?", (car,))
    text = desk.add_scheduled_post(run, "fb_text", _at(tuesday).isoformat(), [])
    assert ft.feed_post_on(desk, _at(tuesday, 12)) is None           # only booked: it gives way to the grid
    desk.update_scheduled_post(text, "published")
    assert ft.feed_post_on(desk, _at(tuesday, 19)) is None and ft.feed_post_on(desk, _at(tuesday, 12))
    assert ft.feed_day_taken(desk, tuesday, at=_at(tuesday, 19))     # never two text posts or photo cards


# ------------------------------------------------------------------ what they bring
def _posted(db, day, code="F1", topic=0, **numbers):
    fb_post_report.ensure_schema(db)
    pid = db.add_scheduled_post(f"run_{db.topics[topic]}", "fb_text", _at(day).isoformat(), [], status="published",
                                detail={"format": code, "text": f"Line one of {day}.\n\nMore words here.",
                                        "revision": 1})
    db.record_publication(db.topics[topic], f"run_{db.topics[topic]}", ft.CHANNEL, "published",
                          {"request_id": f"fbtext-{pid}-r1-abc"})
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE id = (SELECT MAX(id) FROM publications)",
                     (_at(day).isoformat(),))
        if numbers:
            conn.execute("INSERT INTO feed_post_metrics VALUES (?, '7d', ?, 'x')", (pid, json.dumps(numbers)))
    return pid


def test_each_post_s_numbers_are_read_by_its_own_request_and_kept_apart(desk, monkeypatch):
    from src import audience
    asked = []
    monkeypatch.setattr(audience, "upload_post_analytics", lambda rid, platform=None: asked.append((rid, platform)) or {
        "facebook": {"views": 200, "likes": 9, "comments": 1, "shares": 0}})
    pid = _posted(desk, MONDAY)
    assert fb_post_report.collect(desk, _at(MONDAY) + timedelta(hours=5)) == 0
    assert fb_post_report.collect(desk, _at(MONDAY) + timedelta(days=1, hours=1)) == 1
    assert fb_post_report.collect(desk, _at(MONDAY) + timedelta(days=1, hours=2)) == 0
    assert fb_post_report.collect(desk, _at(MONDAY) + timedelta(days=8)) == 1
    assert asked == [(f"fbtext-{pid}-r1-abc", "facebook")] * 2
    row = fb_post_report.rows(desk)[0]
    assert row["per_100"] == 5 and row["by"] == "views"
    assert row["hook"] == f"Line one of {MONDAY}." and row["words"] == 7
    audience.ensure_schema(desk)
    with desk._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audience_metrics").fetchone()[0] == 0     # no Reel figure counts them


def test_the_formats_are_compared_after_four_weeks_and_thin_data_says_so(desk):
    for n in range(5):
        _posted(desk, MONDAY + timedelta(days=n), "F1", views=100, reach=100, likes=n, comments=0, shares=0)
    _posted(desk, MONDAY + timedelta(days=5), "F2", reach=50, likes=1)
    early = "\n".join(fb_post_report.report(desk, _at(MONDAY) + timedelta(days=10)))
    assert "compared from 28 days on" in early
    said, say = _said()
    now = _at(MONDAY) + timedelta(days=30)
    text = "\n".join(fb_post_report.report(desk, now))
    assert "The Detail: 2.0 answers for 100 people reached" in text
    assert "Myth vs evidence: 1 posted, 1 measured. Too few" in text
    assert "too few are measured to tell whether daily posting costs them reach" in text
    assert fb_post_report.say_once(desk, say, now) and not fb_post_report.say_once(desk, say, now)
    assert fb_post_report.digest_lines(desk)


def test_the_reels_before_and_since_are_compared_when_there_are_enough(desk):
    from src import audience
    audience.ensure_schema(desk)
    _posted(desk, MONDAY, reach=10, likes=1)
    for n in range(16):
        before = n < 8
        day = MONDAY + timedelta(days=(-1 - n) if before else (n - 7))
        desk.create_run(f"reel{n}", desk.topics[0])
        desk.record_publication(desk.topics[0], f"reel{n}", "upload-post", "published", {})
        with desk._conn() as conn:
            conn.execute("UPDATE publications SET created_at = ? WHERE run_id = ?",
                         (_at(day, 12).isoformat(), f"reel{n}"))
            conn.execute("INSERT INTO audience_metrics VALUES (?, 'facebook', '7d', 'x', ?, 'x')",
                         (f"reel{n}", json.dumps({"views": 500 if before else 300})))
    text = "\n".join(fb_post_report.report(desk, _at(MONDAY) + timedelta(days=29)))
    assert "300 views since daily posting, 500 in the four weeks before" in text
    assert "40% fewer" in text and "not proof" in text


def test_with_both_kinds_off_nothing_is_written(desk, models, clock):
    feed_switch.choose(desk, "text", False)
    assert ft.plan_drafts(desk, SUNDAY) == [] and models.prompts == []
    assert "are off" in week.screen(desk, SUNDAY)[0]
