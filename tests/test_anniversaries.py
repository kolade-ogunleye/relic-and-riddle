"""The anniversary calendar (first release, 2026-12-05): verified dates only, the 7-14 day window, topic selection
and the topic card line. No network: the Wikidata and Wikipedia answers are stubs."""
from datetime import date
import json

import pytest

from src import anniversaries as an
from src.control import make_command_handler
from src.db import PipelineDatabase

GREG = an.GREGORIAN
JULIAN = "http://www.wikidata.org/entity/Q1985786"


def _time(value, precision=11, calendar=GREG):
    return {"snaktype": "value", "datavalue": {"type": "time", "value": {
        "time": value, "precision": precision, "calendarmodel": calendar}}}


def _record(month_day="06-30", year=1908, **change):
    return {"event": "A sample event", "month_day": month_day, "year": year, "source": "https://source.example/a",
            "verified": True, "how": "fact sheet statement cites https://source.example/a", "conflict": "",
            "use": "reel", **change}


def _fs_fact(statement, quotes, disputed=False, fid="f1", url="https://source.example/page"):
    return {"id": fid, "statement": statement, "disputed": disputed,
            "evidence": [{"url": url, "quote": q} for q in quotes]}


# ------------------------------------------------------------------ reading dates

def test_dates_are_read_in_both_orders_across_an_old_style_bracket_and_never_from_a_bc_year():
    assert an.dates_in("on the morning of 30 June [O.S. 17 June] 1908, at 7:14") == [(1908, 6, 30)]
    assert an.dates_in("in the November 4, 1894 issue") == [(1894, 11, 4)]
    assert an.dates_in("proposing 23 December 178 BC") == []
    assert an.dates_in("on 31 June 1950") == []          # no such day
    assert an.dates_in("in May 1902") == []              # no day: no anniversary


# ------------------------------------------------------------------ candidates and the verification rule

def test_wikidata_candidates_exclude_heritage_listings_julian_days_and_non_event_qualifiers():
    entity = {"id": "Q1", "labels": {"en": {"value": "Sample item"}}, "claims": {
        "P585": [{"rank": "normal", "mainsnak": _time("+1908-06-30T00:00:00Z")}],
        "P575": [{"rank": "deprecated", "mainsnak": _time("+1907-06-30T00:00:00Z")}],
        "P571": [{"rank": "normal", "mainsnak": _time("+1500-01-01T00:00:00Z", precision=9)}],   # a year only
        "P580": [{"rank": "normal", "mainsnak": _time("+1600-03-01T00:00:00Z", calendar=JULIAN)}],
        "P1435": [{"rank": "normal", "mainsnak": {}, "qualifiers": {"P580": [_time("+1994-09-08T00:00:00Z")]}}],
        "P18": [{"rank": "normal", "mainsnak": {}, "qualifiers": {"P585": [_time("+1959-02-26T00:00:00Z")]}}],
        "P793": [{"rank": "normal", "mainsnak": {"datavalue": {"value": {"id": "Q9"}}},
                  "qualifiers": {"P585": [_time("+1915-10-07T00:00:00Z")]}}],
    }}
    found = an.wikidata_candidates(entity, {"Q9": "an exhibition"})
    assert [(c["property"], c["year"], c["month"], c["day"]) for c in found["candidates"]] == [
        ("P585", 1908, 6, 30), ("P793>P585", 1915, 10, 7)]
    assert found["candidates"][1]["event"] == "Sample item: an exhibition"
    assert [(h["year"], h["month"], h["day"]) for h in found["heritage"]] == [(1994, 9, 8)]
    assert [s["year"] for s in found["skipped"]] == [1600]


def test_a_fact_sheet_date_counts_only_when_its_own_evidence_gives_it():
    sheet = {"facts": [
        _fs_fact("The blast struck on 30 June 1908.", ["occurred on the morning of 30 June [O.S.", "17 June] 1908"]),
        _fs_fact("It was found on 2 March 1950.", ["It was found in 1950."], fid="f2"),          # no day in evidence
        _fs_fact("In 1941 it was moved.", ["On 14 October 1941, the room reached the castle."], fid="f3"),
    ]}
    found = {(c["fact"], c["year"], c["month"], c["day"], c["where"]) for c in an.fact_sheet_candidates(sheet)}
    assert found == {("f1", 1908, 6, 30, "statement"), ("f3", 1941, 10, 14, "quote")}


def test_a_day_given_as_one_of_two_is_not_an_exact_date_and_never_confirms_one():
    # The measured case: the item's article says "on 1 or 2 February 1959", Wikidata says 2 February.
    assert an.dates_in("died on 1 or 2 February 1959 under") == []
    assert an.dates_in("died on 1 or 2 February 1959", uncertain=True) == [(1959, 2, 2)]
    assert an.dates_in("from 1–2 March 1950") == []
    wd = [{"source": "wikidata", "property": "P585", "year": 1959, "month": 2, "day": 2,
           "url": "https://www.wikidata.org/wiki/Q3#P585", "event": "Sample: the event"}]
    records = an.reconcile(wd, [], "nine hikers died on 1 or 2 February 1959.", "https://en.wikipedia.org/wiki/S")
    assert "one of two" in records[0]["conflict"] and not an.usable(records[0])


def test_a_byline_or_side_mention_in_a_quote_is_not_the_facts_date():
    sheet = {"facts": [
        _fs_fact("The rock is soft volcanic tuff.", ["Published March 26, 2015 • When the invaders came"]),
        _fs_fact("On 3 July 1941 a speech called for partisans.",
                 ["in his radio speech on 3 July 1941, and appointed himself commander on 20 July 1941."], fid="f2"),
    ]}
    assert [(c["fact"], c["month"], c["day"]) for c in an.fact_sheet_candidates(sheet)] == [("f2", 7, 3)]


def test_a_curated_skip_is_verified_but_never_used():
    assert not an.usable(_record(use="skip", note="not an on-this-day post"))
    assert an.on_this_day([{"id": "t", "anniversaries": [_record(use="skip")]}], date(2026, 6, 30)) == []


def test_verification_rule_unverified_and_conflicting_dates_are_never_used():
    wd = [{"source": "wikidata", "property": "P585", "year": 1908, "month": 6, "day": 30,
           "url": "https://www.wikidata.org/wiki/Q1#P585", "event": "Sample: the event"}]
    # Wikidata alone: unverified, never used.
    alone = an.reconcile(wd, [])
    assert [r["verified"] for r in alone] == [False] and not any(map(an.usable, alone))
    assert "no second source" in alone[0]["how"]
    # Wikidata and the item's article agreeing: verified, the topic's own event (a Reel anniversary).
    agreed = an.reconcile(wd, [], "It happened on 30 June 1908.", "https://en.wikipedia.org/wiki/Sample")
    assert an.usable(agreed[0]) and agreed[0]["use"] == "reel"
    assert "https://en.wikipedia.org/wiki/Sample" in agreed[0]["checked"]
    # The article gives the same day in another year: a conflict, recorded, never used.
    differs = an.reconcile(wd, [], "It happened on 30 June 1907.", "https://en.wikipedia.org/wiki/Sample")
    assert differs[0]["conflict"] and not an.usable(differs[0])
    # A fact sheet date with its source: verified on its own, a side date ("text") unless Wikidata dates the item.
    fs = an.fact_sheet_candidates({"facts": [_fs_fact("On 4 November 1894 an article ran.",
                                                      ["the November 4, 1894 issue"])]})
    side = an.reconcile([], fs)
    assert an.usable(side[0]) and side[0]["use"] == "text"
    # A disputed fact alone: unverified.
    disputed = an.fact_sheet_candidates({"facts": [_fs_fact("On 17 May 1902 a gear was noticed.",
                                                            ["On 17 May 1902, a gear was noticed."], disputed=True)]})
    assert not any(map(an.usable, an.reconcile([], disputed)))


def test_wikidata_and_fact_sheet_disagreeing_on_the_year_is_a_conflict_on_both_dates():
    # The measured case (decisions/TREND-SIGNALS-CHECK-2026-12-05): Wikidata 17 May 1901, the fact sheet 1902.
    wd = [{"source": "wikidata", "property": "P575", "year": 1901, "month": 5, "day": 17,
           "url": "https://www.wikidata.org/wiki/Q2#P575", "event": "Sample: the discovery"}]
    fs = an.fact_sheet_candidates({"facts": [_fs_fact("On 17 May 1902 a gear was noticed.",
                                                      ["On 17 May 1902, a gear was noticed."])]})
    records = an.reconcile(wd, fs, "On 17 May 1902, a gear was noticed.", "https://en.wikipedia.org/wiki/Sample")
    assert [(r["year"], bool(r["conflict"]), r["verified"]) for r in records] == [(1901, True, False),
                                                                                (1902, True, False)]
    assert not any(map(an.usable, records))
    assert "1902" in records[0]["conflict"] and "1901" in records[1]["conflict"]


def test_usable_needs_a_well_formed_verified_record_without_conflict():
    assert an.usable(_record())
    assert not an.usable(_record(verified=False))
    assert not an.usable(_record(conflict="another source gives 1907"))
    assert not an.usable(_record(month_day="02-30"))
    assert not an.usable(_record(month_day="02-29", year=1901))      # 1901 had no 29 February
    assert not an.usable(_record(source="http://insecure.example"))
    assert not an.usable(_record(use="maybe"))
    assert not an.usable(_record(how=""))


def test_the_bank_lint_refuses_a_malformed_anniversary():
    from src.topic_policy import lint_bank
    entry = {"hook": "How did 40 people build it?", "key_facts": ["It took 40 years."], "sensitivity": [],
             "hashtags": [], "sources": [{"url": "https://source.example/a"}]}
    bank = {"total": 3, "topics": [{**entry, "id": f"t{i}", "region_group": f"Region {i}"} for i in range(3)]}
    assert lint_bank(bank) == []
    bank["topics"][0]["anniversaries"] = [_record(month_day="13-01")]
    assert lint_bank(bank) == ["t0: anniversary 1: month_day '13-01' is not a day of the year"]


# ------------------------------------------------------------------ window math

@pytest.mark.parametrize("today, expected", [
    (date(2026, 6, 16), 14), (date(2026, 6, 23), 7),                 # the window's edges
    (date(2026, 6, 15), None), (date(2026, 6, 24), None),            # 15 and 6 days ahead: outside
])
def test_a_topic_is_flagged_7_to_14_days_ahead(today, expected):
    flag = an.reel_flag({"id": "t", "anniversaries": [_record()]}, today)
    assert (flag and flag["days"]) == expected


def test_the_window_crosses_the_year_end():
    flag = an.reel_flag({"id": "t", "anniversaries": [_record("01-05", 1959)]}, date(2026, 12, 25))
    assert flag["date"] == "2027-01-05" and flag["days"] == 11 and flag["years"] == 68


def test_29_february_falls_only_in_a_leap_year():
    record = _record("02-29", 1960)
    assert an.occurrence(record, 2027) is None and an.occurrence(record, 2028) == date(2028, 2, 29)
    assert an.next_occurrence(record, date(2027, 2, 20)) == date(2028, 2, 29)
    assert an.reel_flag({"id": "t", "anniversaries": [record]}, date(2027, 2, 17)) is None   # no 29 Feb in 2027
    assert an.reel_flag({"id": "t", "anniversaries": [record]}, date(2028, 2, 15))["days"] == 14
    assert an.on_this_day([{"id": "t", "anniversaries": [record]}], date(2027, 2, 28)) == []


def test_unverified_or_side_dates_never_flag_a_reel_but_side_dates_feed_the_text_post():
    topic = {"id": "t", "title": "Sample", "anniversaries": [
        _record(verified=False), _record("06-28", 1900, use="text"), _record("06-29", 1901, conflict="1902")]}
    assert an.reel_flag(topic, date(2026, 6, 16)) is None
    due = an.on_this_day([topic], date(2026, 6, 28))
    assert [(e["topic_id"], e["date"], e["years"], e["use"]) for e in due] == [("t", "2026-06-28", 126, "text")]
    assert an.on_this_day([topic], date(2026, 6, 30)) == [] and an.on_this_day([topic], date(2026, 6, 29)) == []


def test_text_post_plan_queues_each_candidate_for_its_own_day():
    topics = [{"id": "a", "title": "A", "anniversaries": [_record("06-30", 1908)]},
              {"id": "b", "title": "B", "anniversaries": [_record("07-03", 1941, use="text")]}]
    plan = an.text_post_plan(topics, date(2026, 6, 25))
    assert [(e["topic_id"], e["date"], e["days"]) for e in plan] == [("a", "2026-06-30", 5), ("b", "2026-07-03", 8)]
    assert set(plan[0]) >= {"topic_id", "title", "date", "years", "event", "year", "source", "how", "use"}


# ------------------------------------------------------------------ selection and the card

def _db(tmp_path, anniversary_on):
    bank = tmp_path / "topic_bank.json"
    topics = [{"id": f"t{i}", "title": f"Topic {i}", "hook": "h", "location": {"name": "X", "country": "Y"},
               "sub_theme": f"Theme {i}"} for i in range(1, 4)]
    topics[2]["anniversaries"] = [anniversary_on]
    bank.write_text(json.dumps({"topics": topics}), encoding="utf-8")
    return PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)


def test_selection_prefers_a_flagged_anniversary_after_an_operator_bump(tmp_path, monkeypatch):
    monkeypatch.setattr(an, "today", lambda: date(2026, 6, 20))
    db = _db(tmp_path, _record())
    assert [t["id"] for t in db.ranked_topics()][:2] == ["t3", "t1"]          # 10 days ahead: made first
    assert db.bump_topic("t2") and db.get_next_topic()["id"] == "t2"           # the operator's Bump still wins


@pytest.mark.parametrize("record", [_record(verified=False), _record(conflict="1907"), _record(use="text"),
                                    _record("07-30")])
def test_selection_ignores_an_unusable_side_or_distant_anniversary(tmp_path, monkeypatch, record):
    monkeypatch.setattr(an, "today", lambda: date(2026, 6, 20))
    assert _db(tmp_path, record).get_next_topic()["id"] == "t1"


def test_an_approved_anniversary_reel_is_booked_for_the_day_itself(tmp_path):
    from datetime import UTC, datetime
    from src import post_schedule
    from src.topic_policy import next_safe_slot
    db = _db(tmp_path, _record())
    now = datetime(2026, 6, 20, 15, 0, tzinfo=UTC)

    def day(slot):
        return slot.astimezone(post_schedule.tz()).date()

    assert day(next_safe_slot(db, "t3", now, set())) == date(2026, 6, 30)            # the anniversary's own slot
    plain = day(next_safe_slot(db, "t1", now, set()))
    assert plain < date(2026, 6, 23)                                                 # no anniversary: the next free
    assert day(next_safe_slot(db, "t3", now, {date(2026, 6, 30)})) == plain           # its day taken: the next free
    assert day(next_safe_slot(db, "t3", datetime(2026, 7, 2, tzinfo=UTC), set())) < date(2026, 7, 5)   # day passed


def test_the_topic_card_shows_the_anniversary(tmp_path, monkeypatch):
    monkeypatch.setattr(an, "today", lambda: date(2026, 6, 21))
    topic = {"id": "t", "anniversaries": [_record()]}
    assert an.card_line(topic, date(2026, 6, 21)) == "📅 <b>Anniversary in 9 days:</b> 30 Jun 1908 (118 years)"
    assert an.card_line({"id": "t", "anniversaries": [_record(verified=False)]}, date(2026, 6, 21)) == ""
    db = _db(tmp_path, _record())
    text, _buttons = make_command_handler(db, lambda: None, lambda: "")("qrefresh", "")
    assert "🎯 <b>Next:</b> 3. Topic 3" in text
    assert text.count("📅 <b>Anniversary in 9 days:</b> 30 Jun 1908 (118 years)") == 1
    from src.control import dashboard_text_and_buttons
    dash, _ = dashboard_text_and_buttons(db, assets_dir=tmp_path)
    assert "➡️ Next up: <b>Topic 3</b>\n📅 <b>Anniversary in 9 days:</b>" in dash
