"""
tests/test_doc_s2_depth.py
==========================
doc-S2: the 16:9 documentary's deeper fact sheet and a length set by its evidence.

- the deep sheet is its own file (<topic>.deep.json), researched from more evidence under the same rules; the Reel's
  sheet, its research call and its prompt stay byte for byte as they were;
- the length comes from supply: min(12, facts / 4.5, picture-seconds / 60) with a floor (4:00 since the operator
  ruling of 2026-12-20, tests/test_doc_adaptive_length.py), under which the topic stays Reel-only and its card says so;
- the script is outlined first, then each act is written and checked on its own; only a failing act is written again,
  and no act restates more than 2 facts an earlier act told;
- the delivery profile (and so the release gate) allows the floor to the cap plus its cards (240-900 s by default);
- the writer fails closed: a documentary is never made of raw fact statements.
"""
import hashlib
import re

import pytest

from src import documentary_length as dl
from src import fact_sheet, free_evidence, free_llm, prompt_fence, script_engine, topic_subject, trace_check
from src.models import (ActDraft, ActPlan, DocumentaryAct, DocumentaryOutline, DocumentaryRetitle, DraftFact,
                        FactSheetDraft)

TOPIC = {"id": "01_topic", "title": "The Old Vault", "location": {"name": "Somewhere", "country": "Nowhere"},
         "hook": "A vault older than the town.", "key_facts": ["It is old."]}


# ---------------------------------------------------------------------------------------------- the deep sheet

def test_the_deep_sheet_is_its_own_file_and_the_reels_path_is_unchanged():
    assert fact_sheet.path_for("01_topic").name == "01_topic.json"
    assert fact_sheet.path_for("01_topic", deep=True).name == "01_topic.deep.json"
    assert fact_sheet.path_for("01_topic", deep=True).parent == fact_sheet.path_for("01_topic").parent


def _quotes(n):
    return [{"url": "https://en.wikipedia.org/wiki/Old_Vault", "title": "Wikipedia: Old Vault",
             "quote": f"The old vault has feature number {i} recorded in the survey.", "fetch": "wikipedia"}
            for i in range(1, n + 1)]


def _build(monkeypatch, deep, n_quotes=250, n_facts=40):
    """fact_sheet.build with the research, the writer and the gates stubbed; what it asked and where it saved."""
    seen = {}

    def quotes_for(topic, terms, **kwargs):
        seen["evidence_kwargs"] = kwargs
        return _quotes(n_quotes), [{"title": "Wikipedia: Old Vault", "url": "https://en.wikipedia.org/wiki/Old_Vault"}]

    def call(system, prompt, schema, **kwargs):
        seen.update(system=system, prompt=prompt, kwargs=kwargs)
        return FactSheetDraft(facts=[DraftFact(id=f"F{i}", statement=f"The old vault has feature number {i}.",
                                               kind="other", quote_ids=[i], disputed=False, hedge="")
                                     for i in range(1, n_facts + 1)])

    def write_json(path, value, **kwargs):
        seen["saved"] = path
        seen["sheet"] = value
    monkeypatch.setattr(free_llm, "enabled", lambda: True)
    monkeypatch.setattr(free_evidence, "quotes_for", quotes_for)
    monkeypatch.setattr(free_llm, "call", call)
    monkeypatch.setattr(prompt_fence, "new_token", lambda: "FENCE")
    monkeypatch.setattr(prompt_fence, "check_reply", lambda draft, mark: None)
    monkeypatch.setattr(fact_sheet, "_unesco_evidence", lambda topic: ([], None))
    monkeypatch.setattr(topic_subject, "subject_terms", lambda topic: ["vault"])
    monkeypatch.setattr(topic_subject, "sheet_relevance",
                        lambda sheet, topic: {"kept": sheet["facts"], "off_subject": []})
    monkeypatch.setattr(topic_subject, "off_subject", lambda sheet, topic, n: "")
    from src import card_fields, host_state
    monkeypatch.setattr(card_fields, "from_draft", lambda cards, facts, quotes: {})
    monkeypatch.setattr(card_fields, "check_cards", lambda sheet: None)
    monkeypatch.setattr(host_state, "write_json", write_json)
    sheet = fact_sheet.build(TOPIC, deep=True) if deep else fact_sheet.build(TOPIC)
    return sheet, seen


def test_a_deep_sheet_reads_further_and_asks_for_35_to_60_facts(monkeypatch):
    sheet, seen = _build(monkeypatch, deep=True)
    assert seen["evidence_kwargs"]["max_quotes"] == fact_sheet.DEEP_MAX_QUOTES == 200
    assert seen["evidence_kwargs"]["max_references"] == free_evidence.DEEP_MAX_REFERENCES == 12
    assert seen["prompt"].count("\nQ") + seen["prompt"].startswith("Q") >= 200 - 1   # 200 quotes listed, not 80
    assert "Q200:" in seen["prompt"] and "Q201:" not in seen["prompt"]
    assert "35-60 facts" in seen["system"] and "10-18 facts" not in seen["system"]
    assert seen["kwargs"]["max_tokens"] == fact_sheet.DEEP_MAX_TOKENS
    assert seen["saved"].name == "01_topic.deep.json" and sheet["depth"] == "deep"
    assert len(sheet["facts"]) == 40   # the same deterministic rules kept every cited, supported fact


def test_a_deep_sheet_applies_the_same_evidence_rules(monkeypatch):
    def call(system, prompt, schema, **kwargs):
        return FactSheetDraft(facts=[
            DraftFact(id="F1", statement="The old vault has feature number 1.", kind="other", quote_ids=[1],
                      disputed=False, hedge=""),
            DraftFact(id="F2", statement="The old vault has 999 rooms.", kind="number", quote_ids=[2], disputed=False,
                      hedge=""),                                      # a number its evidence does not hold
            DraftFact(id="F3", statement="The old vault was dug.", kind="event", quote_ids=[9999], disputed=False,
                      hedge="")] + [                                  # no valid evidence quote
            DraftFact(id=f"F{i}", statement=f"The old vault has feature number {i}.", kind="other", quote_ids=[i],
                      disputed=False, hedge="") for i in range(4, 12)])
    sheet, _ = _build(monkeypatch, deep=True)
    monkeypatch.setattr(free_llm, "call", call)
    sheet = fact_sheet.build(TOPIC, deep=True)
    kept = {f["id"] for f in sheet["facts"]}
    dropped = {d["id"]: d["reason"] for d in sheet["dropped"]}
    assert "F2" not in kept and "numbers not in its evidence" in dropped["F2"]
    assert "F3" not in kept and dropped["F3"] == "no valid evidence quote"
    assert {"F1", "F4", "F11"} <= kept


# The Reel's fact-sheet request, byte for byte (first pinned on v1.0.0-rc87, 40d9081c; changed on purpose by rc98: the
# topic's key facts are numbered, each with the quotes to look at, and the brief asks for them): its research call takes
# no new argument, its system prompt and its prompt are the same bytes, and it saves to <topic>.json without a depth.
REEL_REQUEST_SHA256 = "5c2e861770e597f45580b0f06034505fad3e4ef52615a39e2332c335688f82a8"


def test_the_reels_fact_sheet_request_is_byte_for_byte_unchanged(monkeypatch):
    sheet, seen = _build(monkeypatch, deep=False, n_quotes=120, n_facts=12)
    assert seen["evidence_kwargs"] == {}
    assert seen["kwargs"] == {"effort": "high", "max_tokens": 12000}
    assert "Q80:" in seen["prompt"] and "Q81:" not in seen["prompt"]
    assert seen["saved"].name == "01_topic.json" and "depth" not in sheet
    digest = hashlib.sha256((seen["system"] + "\x00" + seen["prompt"]).encode("utf-8")).hexdigest()
    assert digest == REEL_REQUEST_SHA256
    assert fact_sheet.system_prompt() == fact_sheet.SYSTEM.replace(
        "<MYTH_CHARS>", str(__import__("src.card_fields", fromlist=["x"]).myth_max()))


def test_ensure_keeps_the_deep_sheet_apart(monkeypatch):
    calls = []
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0, deep=False: calls.append(("load", deep)))
    monkeypatch.setattr(fact_sheet, "build", lambda topic, deep=False: calls.append(("build", deep)) or {"facts": []})
    fact_sheet.ensure(TOPIC, deep=True)
    assert calls == [("load", True), ("build", True)]
    calls.clear()
    fact_sheet.ensure(TOPIC)
    assert calls == [("load", False), ("build", False)]


def test_the_free_evidence_limits_are_the_reels_unless_asked(monkeypatch):
    import inspect
    params = inspect.signature(free_evidence.quotes_for).parameters
    assert params["max_quotes"].default == 90 and params["max_references"].default == free_evidence.MAX_REFERENCES == 6
    assert params["per_article"].default == 45 and params["per_page"].default == 8


# ---------------------------------------------------------------------------------------------- length from supply

def test_length_is_the_least_of_the_cap_the_facts_and_the_pictures():
    p = dl.plan(58, 200, 3)
    assert p.minutes == 12.0 and p.limited_by == "cap" and p.documentary and p.words == 1680
    p = dl.plan(45, 200, 3)
    assert p.minutes == 10.0 and p.limited_by == "facts" and p.words == 1400
    p = dl.plan(58, 60, 3)                       # 60 x 7.5 s + 3 x 9 s = 477 s: over the 4:00 floor, under 8:00
    assert p.limited_by == "pictures" and abs(p.minutes - 477 / 60) < 1e-9 and p.documentary and p.below_target
    p = dl.plan(36, None)                        # pictures not counted: facts and the cap only
    assert p.minutes == 8.0 and p.documentary and "pictures" not in p.supplies


def test_under_the_floor_the_topic_stays_reel_only_and_says_why():
    p = dl.plan(31, 12, 3)
    assert not p.documentary
    note = p.reel_only_note()
    assert note.startswith("Reel only:") and "31 facts" in note and "12 photos + 3 graphics" in note
    assert "1:57" in note and "4:00 floor" in note and "too few pictures" in note
    assert "too few verified facts" in dl.plan(20, 500, 3).reel_only_note()


def test_the_word_budget_and_act_count_follow_the_length():
    assert dl.plan(36, None).words == 1120 and dl.plan(36, None).acts == 5
    assert dl.plan(60, None).words == 1680 and dl.plan(60, None).acts == 8
    assert sum(dl.plan(45, None).act_words()) == dl.plan(45, None).words
    assert 1100 <= dl.plan(36, None).words and dl.plan(99, None).words <= 1700


def test_the_documentary_delivery_profile_and_release_gate_allow_4_to_15_minutes():
    from src.delivery_profiles import get_delivery_profile
    profile = get_delivery_profile("deep_dive")
    assert (profile.duration_min, profile.duration_max) == (240.0, 900.0)
    import inspect
    from src import release
    gate = inspect.getsource(release)
    assert "profile.duration_min <= duration <= profile.duration_max" in gate   # the gate reads the profile's bounds
    assert get_delivery_profile("reel").duration_max < 480                     # the Reel's bounds are its own


# ---------------------------------------------------------------------------------------------- outline, then acts

def _sheet(n=45):
    return {"topic_id": "01_topic", "facts": [{"id": f"F{i}", "statement": f"The vault has feature {i}.",
                                               "kind": "other", "disputed": False, "hedge": "", "evidence": []}
                                              for i in range(1, n + 1)],
            "sources": [{"title": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Old_Vault", "tier": 2}]}


def _outline(n_acts=6, n_facts=45, recap_last=False):
    per = -(-n_facts // n_acts)
    acts = []
    for i in range(n_acts):
        ids = [f"F{k}" for k in range(i * per + 1, min(n_facts, (i + 1) * per) + 1)]
        if recap_last and i == n_acts - 1:
            ids = ["F1", "F2", "F3", "F4"]
        acts.append(ActPlan(act_number=i + 1, act_title=f"Part {i + 1}", purpose="tells its facts", fact_ids=ids,
                            visual_intent="photos"))
    return DocumentaryOutline(title="The Old Vault", youtube_title="The Old Vault", description="About the vault.",
                              tags=["history"], closing_debate_question="What was it for?", acts=acts)


class FakeWriter:
    """script_engine._structured: an outline, then each act as its listed facts ("Feature F3 is told."); `bad` act
    numbers write an untraced claim on their first attempt, `recaps` restate the first act's facts once."""

    def __init__(self, outline, bad=(), recaps=(), words_per_fact=30):
        self.outline, self.bad, self.recaps = outline, set(bad), set(recaps)
        self.words = " in plain words" * ((words_per_fact - 4) // 3)
        self.acts, self.outlines, self.retitles = [], 0, 0

    def __call__(self, system, prompt, schema, **kwargs):
        if schema is DocumentaryOutline:
            self.outlines += 1
            return self.outline
        if schema is DocumentaryRetitle:
            self.retitles += 1
            return DocumentaryRetitle(title="Vault", youtube_title="Vault", act_titles=[
                f"New {a.act_number}" for a in self.outline.acts])
        assert schema is ActDraft
        n = int(re.search(r"Write act (\d+) of", prompt).group(1))
        attempt = sum(1 for a in self.acts if a == n) + 1
        self.acts.append(n)
        own = re.findall(r"^(F\d+): ", prompt.split("<this_act_facts>")[1].split("</this_act_facts>")[0], re.M)
        text = " ".join(f"Feature {i} is told{self.words}." for i in own)
        if n in self.bad and attempt == 1:
            text += " UNTRACED claim."
        if n in self.recaps and attempt == 1:
            text += " Recall F1, F2 and F3."
        if "<previous_draft>" in prompt and n not in self.bad and n not in self.recaps:
            text += " Again."
        return ActDraft(narration_text=text, claim_fact_ids=own)


@pytest.fixture
def engine(monkeypatch):
    checks = []

    def trace_act(text, sheet, act_number):
        checks.append((act_number, text))
        ids = list(dict.fromkeys(re.findall(r"\bF\d+\b", text)))
        if "UNTRACED" in text or "FAILS" in text:
            return False, [f"'UNTRACED claim.' (Act {act_number}; untraced: no fact)"], ids
        return True, [], ids
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(script_engine.fact_sheet, "ensure", lambda topic, report=None, deep=False: _sheet())
    monkeypatch.setattr(trace_check, "trace_act", trace_act)
    eng = script_engine.ScriptEngine()
    eng.checks = checks
    return eng


def test_the_documentary_is_outlined_first_then_written_act_by_act_to_its_length(engine, monkeypatch):
    writer = FakeWriter(_outline())
    monkeypatch.setattr(script_engine, "_structured", writer)
    plan = engine.documentary_length(TOPIC, photos=None)
    assert plan.minutes == 10.0 and plan.acts == 6
    pkg = engine.generate_deep_dive(TOPIC)
    assert writer.outlines == 1 and writer.acts == [1, 2, 3, 4, 5, 6]
    assert [a.act_number for a in pkg.acts] == [1, 2, 3, 4, 5, 6]
    told = [i for a in pkg.acts for i in a.claim_fact_ids]
    assert len(told) == len(set(told)) == 45                   # every fact once, none repeated
    assert all(a.target_duration_sec > 0 for a in pkg.acts)


def test_only_the_act_that_fails_its_check_is_written_again(engine, monkeypatch):
    writer = FakeWriter(_outline(), bad={3})
    monkeypatch.setattr(script_engine, "_structured", writer)
    engine.documentary_length(TOPIC, photos=None)
    pkg = engine.generate_deep_dive(TOPIC)
    assert writer.acts == [1, 2, 3, 3, 4, 5, 6]               # act 3 twice, every other act once
    assert "UNTRACED" not in " ".join(a.narration_text for a in pkg.acts)


def test_an_act_restating_more_than_two_earlier_facts_is_sent_back(engine, monkeypatch):
    writer = FakeWriter(_outline(), recaps={4})
    monkeypatch.setattr(script_engine, "_structured", writer)
    engine.documentary_length(TOPIC, photos=None)
    pkg = engine.generate_deep_dive(TOPIC)
    assert writer.acts == [1, 2, 3, 4, 4, 5, 6]
    assert "Recall F1" not in pkg.acts[3].narration_text
    assert script_engine.restatement_findings(4, ["F1", "F2", "F30"], ["F1", "F2", "F3"]) == []
    assert script_engine.restatement_findings(4, ["F1", "F2", "F3", "F30"], ["F1", "F2", "F3"])


def test_the_run_check_reuses_each_acts_verdict_and_holds_the_no_recap_rule(engine, monkeypatch):
    writer = FakeWriter(_outline())
    monkeypatch.setattr(script_engine, "_structured", writer)
    engine.documentary_length(TOPIC, photos=None)
    pkg = engine.generate_deep_dive(TOPIC)
    n = len(engine.checks)
    assert engine.verify_deep_dive_act_by_act(pkg, TOPIC) == (True, [])
    assert len(engine.checks) == n                              # the same texts are never checked twice
    recap = pkg.model_copy(update={"acts": pkg.acts[:-1] + [pkg.acts[-1].model_copy(update={
        "narration_text": "Feature F1, F2, F3 and F4 again: a recap."})]})
    passed, findings = engine.verify_deep_dive_act_by_act(recap, TOPIC)
    assert not passed and "restates 4 facts" in findings[0]


def test_the_runs_feedback_rewrites_only_the_refused_acts_or_only_the_titles(engine, monkeypatch):
    writer = FakeWriter(_outline())
    monkeypatch.setattr(script_engine, "_structured", writer)
    engine.documentary_length(TOPIC, photos=None)
    pkg = engine.generate_deep_dive(TOPIC)
    # the run's check refuses act 5 (a finding of the whole-package view): only act 5 is written again
    state = engine._deep_state(TOPIC["id"])
    broken = pkg.model_copy(update={"acts": pkg.acts[:4] + [pkg.acts[4].model_copy(update={
        "narration_text": pkg.acts[4].narration_text + " FAILS."})] + pkg.acts[5:]})
    state["package"] = broken
    passed, findings = engine.verify_deep_dive_act_by_act(broken, TOPIC)
    assert not passed and state["failed"] == [5]
    writer.acts.clear()
    again = engine.generate_deep_dive(TOPIC, feedback="\n".join(findings))
    assert writer.acts == [5] and writer.outlines == 1
    assert [a.narration_text for a in again.acts[:4]] == [a.narration_text for a in pkg.acts[:4]]
    assert engine.verify_deep_dive_act_by_act(again, TOPIC)[0]
    # a passed narration sent back for its title: the titles only, no act written
    writer.acts.clear()
    retitled = engine.generate_deep_dive(TOPIC, feedback="The title does not set on the thumbnail.")
    assert writer.acts == [] and writer.retitles == 1 and retitled.title == "Vault"
    assert [a.narration_text for a in retitled.acts] == [a.narration_text for a in again.acts]
    assert [a.act_title for a in retitled.acts][0] == "New 1"


def test_an_outline_with_a_recap_act_or_too_few_facts_is_asked_again():
    plan = dl.plan(45, None)
    assert script_engine.outline_problems(_outline(), _sheet(), plan) == []
    problems = script_engine.outline_problems(_outline(recap_last=True), _sheet(), plan)
    assert any("Act 6 repeats facts" in p for p in problems)
    assert any("Act 6 tells 0 new fact" in p for p in problems)
    assert any("outline has 3 acts" in p for p in script_engine.outline_problems(_outline(3), _sheet(), plan))
    thin = _outline()
    thin.acts = [a.model_copy(update={"fact_ids": a.fact_ids[:3]}) for a in thin.acts]
    assert any("needs at least" in p for p in script_engine.outline_problems(thin, _sheet(), plan))


def test_facts_told_in_fewer_words_than_the_floor_make_no_documentary(engine, monkeypatch):
    writer = FakeWriter(_outline(), words_per_fact=10)        # 45 facts told in about 450 words: never padded
    monkeypatch.setattr(script_engine, "_structured", writer)
    engine.documentary_length(TOPIC, photos=None)
    with pytest.raises(script_engine.ScriptUnavailableError, match="Reel only: the deep sheet's facts were told in"):
        engine.generate_deep_dive(TOPIC)
    assert writer.acts == [1, 2, 3, 4, 5, 6]                  # each act written once: no act is asked to be longer


def test_a_plan_under_the_floor_writes_no_documentary(engine, monkeypatch):
    writer = FakeWriter(_outline())
    monkeypatch.setattr(script_engine, "_structured", writer)
    plan = engine.documentary_length(TOPIC, photos=12, graphics=3)
    assert not plan.documentary
    with pytest.raises(script_engine.ScriptUnavailableError, match="Reel only"):
        engine.generate_deep_dive(TOPIC)
    assert writer.acts == [] and writer.outlines == 0


# ---------------------------------------------------------------------------------------------- fails closed

def test_without_a_writer_the_documentary_fails_closed(engine, monkeypatch):
    monkeypatch.setattr(script_engine, "_ready", lambda: False)
    with pytest.raises(script_engine.ScriptUnavailableError):
        engine.generate_deep_dive(TOPIC)


def test_a_writer_failure_never_ships_raw_fact_statements(engine, monkeypatch):
    from src.llm import LLMError

    def fails(*a, **k):
        raise LLMError("the writer is down")
    monkeypatch.setattr(script_engine, "_structured", fails)
    with pytest.raises(script_engine.ScriptUnavailableError, match="never made of raw fact statements"):
        engine.generate_deep_dive(TOPIC)


def test_no_fallback_script_is_built_from_the_sheet():
    import inspect
    source = inspect.getsource(script_engine.ScriptEngine.generate_deep_dive)
    assert "_build_fallback" not in source and 'f.get("statement"' not in source


# ---------------------------------------------------------------------------------------------- the run

class _Stop(Exception):
    pass


def _coordinator(db, tmp_path, monkeypatch, plan, cards):
    import main
    monkeypatch.setattr("src.config.VIDEO_FORMATS", ["reel", "documentary"])
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    written, seen = [], {}

    class Visuals:
        def get_scene_sequence(self, topic):
            return [tmp_path / f"{i:02d}_commons.jpg" for i in range(12)]

        def hero_image(self, media, **_):
            return None

    class Writer:
        def documentary_length(self, topic, photos, graphics=0, footage=()):
            seen["supply"] = (photos, graphics)
            return plan

        def deep_sheet(self, topic):
            return {"facts": [], "depth": "deep"}

        def generate_deep_dive(self, topic, feedback=""):
            written.append(feedback)
            act = DocumentaryAct(act_number=1, act_title="A", target_duration_sec=40, narration_text="x",
                                 visual_intent="v")
            from src.models import DeepDivePackage
            return DeepDivePackage(topic_id="01_topic", title="T", youtube_title="T", description="d", tags=[],
                                   acts=[act], closing_debate_question="q", sources=[])

        def verify_deep_dive_act_by_act(self, pkg, topic):
            return True, []

    class Bot:
        def send_progress_card(self, run_id, title):
            return 77

        def update_progress_card(self, *a, **k):
            cards.append(("step", a[1], a[-1]))

        def finish_progress_card(self, mid, title, run_id, success=True, error=""):
            cards.append(("finish", success, error))
            return True
    coordinator = object.__new__(main.PipelineCoordinator)
    coordinator.db, coordinator.telegram_bot = db, Bot()
    coordinator.visual_engine, coordinator.script_engine = Visuals(), Writer()
    coordinator._screen_photos = lambda topic: None
    return main, coordinator, written, seen


def test_a_topic_under_the_floor_stays_reel_only_and_its_card_says_so(db, tmp_path, monkeypatch):
    cards = []
    main, coordinator, written, seen = _coordinator(db, tmp_path, monkeypatch, dl.plan(31, 12, 3), cards)
    result = coordinator.produce_deep_dive({"id": "01_topic", "title": "Topic 1"}, dry_run=True)
    assert result["status"] == "reel_only" and result["reason"].startswith("Reel only:")
    from src.scene_planner import MAX_GRAPHICS
    assert seen["supply"] == (12, MAX_GRAPHICS)                 # the planner's approved photos and its graphics
    assert written == []                                        # no script is written
    assert cards[-1][0] == "finish" and cards[-1][1] is False and "Reel only" in cards[-1][2]
    assert any(c[0] == "step" and "Reel only" in c[2] for c in cards)


def test_a_documentary_is_written_and_checked_on_its_deep_sheet(db, tmp_path, monkeypatch):
    cards = []
    main, coordinator, written, seen = _coordinator(db, tmp_path, monkeypatch, dl.plan(54, None), cards)
    sheets = []

    def headline(h, thumb, ctx, hero, sheet):
        sheets.append(sheet)
        raise _Stop
    monkeypatch.setattr(main, "documentary_cover", lambda title, **k: {})
    monkeypatch.setattr(main, "signed_youtube_headline", headline)
    monkeypatch.setattr(coordinator, "_inherit_graphics_data", lambda *a: None, raising=False)
    coordinator.produce_deep_dive({"id": "01_topic", "title": "Topic 1"}, dry_run=True)
    assert written == [""] and sheets == [{"facts": [], "depth": "deep"}]
    assert any(c[0] == "step" and "Writing the documentary: 12:00 (cap)" in c[2] for c in cards)
    import inspect
    source = inspect.getsource(main.PipelineCoordinator.produce_deep_dive)
    assert "check_chapter_fields(\n                    payload, sheet_path(tid, deep=True)" in source
    assert "sheet_path(tid, deep=True), Path(\"src/script_engine.py\")" in source   # the script's inputs bind it
