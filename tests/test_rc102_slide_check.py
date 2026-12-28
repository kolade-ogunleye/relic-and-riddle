"""What a correction of an approved carousel is checked for (rc102): the real main._verify_final_copy and both real
checkers over stand-in models, which refuse whatever sentence the test calls wrong."""
import json
import re

import pytest

import main
from src import claude_first, config, fact_evidence, fact_sheet, second_check, slide_fix, trace_check
from src.llm import ProviderUnavailable, note_served
from tests import test_rc102_slide_fix as fix
from tests.conftest import stamp_as_checked
from tests.test_qf81_lazy_carousels import TUE, _slot
from tests.test_qf81b_plan_fingerprint import _approve_on_card

coord, world = fix.coord, fix.world
PUBLISHED = "Workers dug the whole city in a single night."          # in the narration, and out already
NEW = "The rooms go down many levels."
FACTS = [{"id": "F1", "statement": "The city has rooms on many levels.", "kind": "event", "disputed": False,
          "hedge": "", "evidence": [{"url": "https://example.org/x", "quote": "It has rooms on many levels."}]}]


@pytest.fixture
def checked(world, monkeypatch, tmp_path):
    """r1 with a signed review of its own, whose fact sheet has changed since; `asked`: the sentences each checker was
    asked to judge; `wrong`: what it refuses; `by`: who answers as the second checker (None: nobody)."""
    c = world
    monkeypatch.delattr(c, "_verify_final_copy")                      # the real one again
    sheet = tmp_path / "sheet.json"
    sheet.write_text(json.dumps({"topic_id": "01_topic", "facts": FACTS}), encoding="utf-8")
    monkeypatch.setattr(main, "fact_sheet_path", lambda topic_id: sheet)
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda topic_id, topic, data: data)
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: True)
    payload = {**c.db.get_run("r1")["script_payload"], "carousel_caption": "", "guardrail_passed": True,
               "narration_script": PUBLISHED, "carousel_slides": [
                   {"heading": "THE CITY", "body": f"It has rooms on many levels, part {word}."}
                   for word in ("one", "two", "three", "four", "five", "six", "seven")]}
    c.models = {"writer": ["claude-opus-5-5"], "order": claude_first.ENGINE}
    from src import carousel_lazy
    stamp_as_checked(payload, sheet)
    c.payload = payload

    def approve(**fields):
        payload.update(fields)
        c.db.update_run("r1", "published", script_payload=payload)
        carousel_lazy.seal_words(c.dirs["r1"], payload)
        _approve_on_card(c, "r1")
    approve()
    sheet.write_text(json.dumps({"topic_id": "01_topic", "facts": FACTS, "changed": "since"}), encoding="utf-8")
    c.asked, c.wrong, c.by, c.approve = {"first": [], "second": []}, [PUBLISHED], "gemini-3.7-flash", approve

    def judged(prompt, kind):
        package = re.search(r"<package[^>]*>\n?(.*?)\n?</package", prompt, re.S)[1]
        lines = [ln for ln in package.splitlines() if ln.startswith("[")]
        c.asked[kind] += lines
        return [(ln.partition("] ")[0][1:], ln.partition("] ")[2]) for ln in lines]

    def first(system, prompt, schema, **k):
        note_served("claude-sonnet-5-5")
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim=text, where=where, fact_ids=["F1"], note="", verdict="contradicts" if any(
                w in text for w in c.wrong) else "traced") for where, text in judged(prompt, "first")])

    def second(system, prompt, schema, **k):
        if c.by is None:
            raise ProviderUnavailable("Gemini does not answer")
        note_served(c.by)
        return trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
            claim=text, where=where, quote_ids=[1], note="", verdict="contradicted" if any(
                w in text for w in c.wrong_second) else "supported") for where, text in judged(prompt, "second")])
    c.wrong_second = [PUBLISHED]
    monkeypatch.setattr(trace_check.free_llm, "call", first)
    monkeypatch.setattr(trace_check.free_llm, "structured", second)
    monkeypatch.setattr(trace_check.prompt_fence, "check_reply", lambda report, mark: None)
    return c


def test_the_checkers_are_told_that_the_rest_is_out_and_may_be_wrong(checked, monkeypatch):
    prompts = []
    for name in ("call", "structured"):
        real = getattr(trace_check.free_llm, name)
        monkeypatch.setattr(trace_check.free_llm, name,
                            lambda system, prompt, *a, real=real, **k: prompts.append(prompt) or real(
                                system, prompt, *a, **k))
    assert fix.send(checked, "r1", f"slide 4: {NEW}").startswith("✅")
    assert len(prompts) == 2 and all("already published. It may be wrong" in p for p in prompts)
    assert not any("already checked" in p for p in prompts)
    text, _ = slide_fix.page(None, checked.db, "r1")
    assert "The video still says" not in text


def status(c):
    return (slide_fix.new(c.db, c.db.get_run("r1")) or {}).get("status")


def test_only_what_the_carousel_says_is_judged_and_never_what_is_out_already(checked):
    """Its sheet changed since, which made an edit judge the whole episode: it was refused for its own narration."""
    c = checked
    assert main._edit_review(c.payload, {**c.payload, "caption": "x"}, main.fact_sheet_path("t"))[1] is None
    said = fix.send(c, "r1", f"slide 4: {NEW}\ncarousel caption: It has rooms on many levels. Look inside.")
    assert said.startswith("✅"), said
    for kind in ("first", "second"):
        asked = " ".join(c.asked[kind])
        assert {ln.partition("]")[0] for ln in c.asked[kind]} == {"[slide", "[carousel caption"}
        assert NEW in asked and "part one" in asked and "part seven" in asked and "Look inside." in asked   # all of it
        assert PUBLISHED not in asked
    review = slide_fix.new(c.db, c.db.get_run("r1"))["fact_review"]
    assert "only the carousel's own sentences were judged" in review["check"]["trace"]["summary"]
    assert fact_evidence.fact_review_problem(c.db.get_run("r1")["script_payload"])   # the episode's own is untouched


def test_a_wrong_slide_is_refused_also_one_you_did_not_change(checked):
    checked.wrong = ["part six"]
    said = fix.send(checked, "r1", f"slide 4: {NEW}")
    assert "failed the fact check" in said and "part six" in said and slide_fix.STOPPED in said


def test_a_number_no_fact_has_is_refused_on_a_slide_and_not_asked_of_the_narration(checked):
    checked.approve(narration_script="It is 777 metres deep.")
    assert fix.send(checked, "r1", f"slide 4: {NEW}").startswith("✅")
    assert "999" in fix.send(checked, "r1", "slide 4: It is 999 metres deep.")


def test_before_the_approval_an_edited_slide_is_judged_alone(checked):
    c = checked
    before = {**c.payload}
    after = {**before, "carousel_slides": [*before["carousel_slides"][:3], {"heading": "THE CITY", "body": NEW},
                                           *before["carousel_slides"][4:]]}
    assert trace_check.edit_scope(before, after) == [("slide", f"THE CITY: {NEW}")]


# ------------------------------------------------------------------ the second check, while Gemini does not answer
@pytest.fixture
def alone(checked, monkeypatch):
    """Claude wrote the episode and, while Gemini is out, gives both checks of the correction."""
    c = checked
    c.approve(llm_models=c.models)
    monkeypatch.setattr(config, "SCRIPT_ENGINE", claude_first.ENGINE)
    c.by = "claude-fable-5-1"
    assert fix.send(c, "r1", f"slide 4: {NEW}").startswith("✅")
    checked_by = {**c.payload, "fact_review": slide_fix.new(c.db, c.db.get_run("r1"))["fact_review"]}
    assert second_check.needed(checked_by)
    return c


def test_checked_by_claude_alone_the_slides_cannot_be_used_and_the_check_is_made_up(alone):
    c = alone
    c.by = None
    slide_fix.draw_new(c, "r1")
    assert status(c) == "second"
    text, buttons = slide_fix.page(None, c.db, "r1")
    assert "second fact check" in text and "asked for again by itself" in text and "v2.slidedeck" not in str(buttons)
    assert slide_fix.MOVED in slide_fix.use(c, "r1", "")
    _slot(c, TUE)
    assert [run for run, *_ in c.posted] == ["r2"]
    c.asked["second"].clear()
    c.by = "gemini-3.7-flash"
    slide_fix.draw_new(c, "r1")                                        # its wait is not over: nobody is asked
    assert status(c) == "second" and c.asked["second"] == []
    n = slide_fix.new(c.db, c.db.get_run("r1"))["n"]
    c.db.set_setting(f"{second_check.KEPT}r1:slides{n}", "")          # the wait is over
    drawn = len(c.drawn)
    slide_fix.draw_new(c, "r1")
    assert status(c) == "ready" and len(c.drawn) == drawn and "are ready" in c.alerts[-1]
    assert c.asked["second"] and not any(PUBLISHED in ln for ln in c.asked["second"])
    assert slide_fix.use(c, "r1", slide_fix.new(c.db, c.db.get_run("r1"))["seal"]).startswith("✅")


def test_a_second_check_missing_for_an_hour_is_said_once(alone):
    from datetime import UTC, datetime, timedelta
    c = alone
    c.by = None
    slide_fix.draw_new(c, "r1")
    said = len(c.alerts)
    slide_fix.resume(c)
    assert len(c.alerts) == said
    n = slide_fix.new(c.db, c.db.get_run("r1"))["n"]
    slide_fix._change(c.db, "r1", "new", n, missing_since=(datetime.now(UTC) - timedelta(minutes=61)).isoformat())
    slide_fix.resume(c)
    slide_fix.resume(c)
    assert len(c.alerts) == said + 1 and "the corrected slides still wait" in c.alerts[-1]


def test_a_second_check_that_says_no_holds_the_slides_for_other_words(alone):
    c = alone
    c.by, c.wrong_second = "gemini-3.7-flash", ["go down many levels"]
    slide_fix.draw_new(c, "r1")
    assert status(c) == "held" and "second fact check did not pass" in c.alerts[-1]
    taps = [b["text"] for row in slide_fix.page(None, c.db, "r1")[1] for b in row]
    assert taps == ["✏️ Change the words", "↩️ Keep the old slides"]    # drawing them again would change nothing


def test_the_check_waits_while_an_episode_is_made(alone, monkeypatch):
    alone.by = "gemini-3.7-flash"
    alone.asked["second"].clear()
    monkeypatch.setattr(alone.db, "get_active_progress", lambda: {"run_id": "r9"})
    slide_fix.draw_new(alone, "r1")
    assert status(alone) == "second" and alone.asked["second"] == []


def test_another_provider_that_checked_is_enough(checked, monkeypatch):
    c = checked
    c.approve(llm_models=c.models)
    monkeypatch.setattr(config, "SCRIPT_ENGINE", claude_first.ENGINE)
    assert fix.send(c, "r1", f"slide 4: {NEW}").startswith("✅")
    slide_fix.draw_new(c, "r1")
    assert status(c) == "ready"


