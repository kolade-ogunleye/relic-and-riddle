"""rc100: corrected facts and second sources laid over the episodes' sheets for the daily Facebook posts
(src/feed_facts.py, data/feed_facts.json)."""
import json
from pathlib import Path

import pytest
import test_rc100_daily_text as day

from src import config, fb_text_post as ft, feed_facts

desk, models, clock = day.desk, day.models, day.clock
SHEETS = Path(config.__file__).resolve().parent.parent / "data" / "fact_sheets"


def _entry(was, statement="Masons cut the cistern by lamplight.", topic="", **more):
    one = {"url": "https://uni.example.edu/a", "publisher": "A University", "tier": 1, "why": "a university",
           "passage": "the cistern was cut by the light of lamps"}
    return {"topic": topic, "was": was, "use": True, "statement": statement, "sources": [one], **more}


@pytest.fixture
def laid(monkeypatch):
    held = []
    monkeypatch.setattr(feed_facts, "entries", lambda: held)
    return held


def test_every_entry_shipped_stands_on_its_own_rules_and_on_the_sheet_as_it_reads():
    entries = feed_facts.entries()
    used = [e for e in entries if e["use"]]
    assert len(entries) == 27 and len(used) == 21
    for e in entries:
        sheet = json.loads((SHEETS / f"{e['topic']}.json").read_text(encoding="utf-8"))
        assert e["was"] in [f["statement"] for f in sheet["facts"]], e["was"]
        assert (feed_facts.problem(e) == "") is e["use"] and (e["use"] or e["why"]), e
        laid = feed_facts.over(e["topic"], sheet)
        assert e["was"] not in [f["statement"] for f in laid["facts"]]
        if e["use"]:
            [fact] = [f for f in laid["facts"] if f["statement"] == e["statement"]]
            names = list(dict.fromkeys(s["publisher"] for s in e["sources"]))[:2]
            assert ft.well_sourced(fact) and ft.source_names(fact, laid)[:len(names)] == names


def test_a_sheet_that_reads_otherwise_switches_its_entry_off(laid):
    laid.append(_entry("Masons cut the cistern.", topic="t"))
    sheet = {"facts": [day._fact("a", "Masons cut the cistern."), day._fact("b", "The ink is black.")], "sources": []}
    now = feed_facts.over("t", sheet)["facts"]
    assert [f["statement"] for f in now] == ["Masons cut the cistern by lamplight.", "The ink is black."]
    assert [e["quote"] for e in now[0]["evidence"]] == ["the cistern was cut by the light of lamps"]
    assert sheet["facts"][0]["statement"] == "Masons cut the cistern."          # the sheet itself is not touched
    other = {"facts": [day._fact("a", "Masons cut the cistern in 1412.")]}
    assert feed_facts.over("t", other)["facts"] == other["facts"] and feed_facts.over("u", sheet)["facts"] == sheet[
        "facts"]


@pytest.mark.parametrize("change, why", [
    ({"use": False, "why": "no page carries it"}, "no page"), ({"statement": " "}, "no statement"),
    ({"sources": []}, "tier-1"), ({"tier": 2}, "tier-1"), ({"tier": None}, "tier"), ({"why": ""}, "reason"),
    ({"passage": "word " * 15}, "14 words"), ({"passage": ""}, "passage"),
])
def test_an_entry_that_breaks_a_rule_withholds_its_fact(laid, change, why):
    entry = _entry("Masons cut the cistern.", topic="t")
    if set(change) <= {"tier", "why", "passage"} and "use" not in change:
        entry["sources"][0].update(change)
    else:
        entry.update(change)
    laid.append(entry)
    assert why in feed_facts.problem(entry)
    assert feed_facts.over("t", {"facts": [day._fact("a", "Masons cut the cistern.")]})["facts"] == []


def test_two_pages_of_one_site_are_one_tier_2_source():
    entry = _entry("x")
    pages = [{**entry["sources"][0], "tier": 2, "url": f"https://{host}/a"}
             for host in ("one.org", "www.one.org", "b.org")]
    assert feed_facts.problem({**entry, "sources": pages[:2]})
    assert feed_facts.problem({**entry, "sources": pages[1:]}) == ""


def test_a_list_that_cannot_be_read_keeps_the_episodes_back_and_the_dates_go_on(desk, models, clock, monkeypatch,
                                                                                tmp_path):
    for name, text in (("held_facts.json", "[]"), ("feed_facts.json", "{broken")):
        (tmp_path / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    day._dates(day.ENTRY)
    said, say = day._said()
    ft.plan_drafts(desk, day.SUNDAY, say=say)
    assert [d.isoformat() for d in day._by_day(desk)] == ["2027-01-05"]
    assert any("feed_facts.json" in text for text, _, _ in said)


def test_your_own_text_is_checked_against_the_corrected_fact(desk, models, clock, monkeypatch, laid):
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:f1"])
    was = {f["id"]: f["statement"] for s in desk.sheets.values() for f in s["facts"]}
    assert was
    for topic, sheet in desk.sheets.items():
        laid.append(_entry(next(f["statement"] for f in sheet["facts"] if f["id"] == "one"), topic=topic))
    asked = []
    monkeypatch.setattr(ft, "fact_check", lambda body, trace, sheet, **k: asked.append(sheet) or [])
    ft.plan_drafts(desk, day.SUNDAY)
    post = day._by_day(desk)[day.MONDAY]
    asked.clear()
    ft.set_text(desk, post, str(post["detail"]["revision"]), ft.body_of(post["detail"]["text"]))
    assert "Masons cut the cistern by lamplight." in [f["statement"] for f in asked[0]["facts"]]
