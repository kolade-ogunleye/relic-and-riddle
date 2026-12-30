"""rc102: /claude compare (src/claude_compare.py), the scripts of Gemini and of two Claude models scored blind, as a
job of the development bot. No model and no network: the writer and the judges are stubs; a run's own step 1 is the
real one."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

import main
from src import claude_compare as compare
from src import claude_first, config, control, free_llm, job_names, llm, operator_jobs, script_engine, telegram_ui
from src.bot_identity import DEVELOPMENT_BOT_ID, PRODUCTION_BOT_ID
from src.db import PipelineDatabase
from src.operator_jobs import JobCancelled, NotNow, Refusal

SHEET = {"sources": [{"title": "Survey", "url": "https://example.org/report", "tier": 1}],
         "facts": [{"id": f"F{i}", "statement": f"Gate {i} is 85 m deep.", "disputed": False,
                    "hedge": "", "evidence": [{"quote": f"Gate {i} is 85 m deep.", "url": "https://example.org/report"}]}
                   for i in range(1, 7)]}
TOPICS = [{"id": "a", "title": "The A"}, {"id": "b", "title": "The B"}]


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Development with two topics that have sheets, a writer that costs `usd` a script, and judges that like Opus."""
    db = PipelineDatabase()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:x")
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "gemini-3.6-flash")
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 0.0)
    monkeypatch.setattr(claude_first, "missing", lambda: "")
    monkeypatch.setattr(PipelineDatabase, "get_topic_by_id",
                        lambda self, i: next((dict(t) for t in TOPICS if t["id"] == i), None))
    monkeypatch.setattr("src.script_library.reuses", lambda step: True)
    monkeypatch.setattr("src.fact_sheet.load", lambda *a, **k: json.loads(json.dumps(SHEET)))
    monkeypatch.setattr("src.fact_sheet.on_subject", lambda sheet, topic: sheet)
    monkeypatch.setattr(main, "load_credits", lambda *a, **k: {})
    w = SimpleNamespace(db=db, usd=0.5, seen=[], judged=[], fails=set(), on_write=lambda: None)

    def writer() -> str:
        return claude_first._writer.get() or "gemini-3.8-flash"

    class Engine:
        def __init__(self):
            self._sheets = {}

        def generate_script(self, topic, revision_notes="", previous=None):
            assert self._sheets[topic["id"]] == SHEET   # given, so nothing is researched
            w.on_write()
            llm.before_request.get()(0.1)   # as every request asks
            model = writer()
            w.seen.append((topic["id"], model, claude_first.on(), topic["hook_form"]))
            db.record_llm_usage(model if model.startswith("claude") else f"{model} (free tier)", 1_000_000, 0, 0,
                                w.usd if model.startswith("claude") else 0.0, task="script_writing")
            return {"narration_script": f"{topic['id']} by {len(w.seen)}.", "origin": "gemini-free", "caption": "c",
                    "hook_sentence": "h", "llm_models": {"writer": [model]}}

        def verify_claims(self, payload, topic=None, allow_unreviewed_curated=False):
            return (topic["id"], writer()) not in w.fails, payload, "a claim is wrong"

        def _load_curated(self, topic_id):
            return None
    monkeypatch.setattr(script_engine, "ScriptEngine", Engine)
    monkeypatch.setattr(script_engine, "without_blocked_sentences", lambda *a: None)

    def verdict(who, prompt):
        w.judged.append((who, prompt))
        llm.before_request.get()(0.0)
        letters = [n for n in "ABC" if f"<script_{n}>" in prompt]
        rows = json.loads(next(compare.folder().glob("*/rows.json")).read_text(encoding="utf-8"))
        best = {r["narration"]: r["arm"] == "opus-5-6" for r in rows}
        return compare.Verdict(scores=[compare.Score(
            text=n, facts=8, first_line=9 if best[prompt.split(f"<script_{n}>\n")[1].split("\n</")[0]] else 5, end=7,
            pull=6, why="It opens on a number.") for n in letters])
    monkeypatch.setattr(compare, "_judge", verdict)
    w.coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    w.coordinator.db = db
    w.engine = w.coordinator.script_engine = object()
    w.started = []
    w.handle = control.make_command_handler(db, lambda: None, lambda: "", run_actions={
        "v2.claudecmp": lambda topics, limit: w.started.append(([t["id"] for t in topics], limit))})
    return w


def _where():
    return next(compare.folder().glob("*"))


# ------------------------------------------------------------------ the command and its question
def test_it_asks_first_and_acts_once(world):
    text, rows = world.handle("claude", "compare a, b max 12")
    costs = compare.estimate(2)
    assert "The A" in text and "The B" in text and f"{costs['calls']:.0f} calls" in text
    assert f"${costs['usd']:.0f}" in text and "It stops before $12" in text and world.started == []
    code, _, token = rows[0][0]["callback_data"].partition(":")
    assert code in telegram_ui.STARTS and code in telegram_ui.NOT_REPLAYABLE and telegram_ui.long_labels(rows) == []
    assert world.handle(code, token) is None and world.started == [(["a", "b"], 12)]
    with pytest.raises(Refusal, match="used or ran out"):
        world.handle(code, token)


def test_a_question_runs_out(world, monkeypatch):
    token = world.handle("claude", "compare a")[1][0][0]["callback_data"].partition(":")[2]
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + compare.CONSENT_SECONDS + 1)
    with pytest.raises(Refusal, match="ran out"):
        world.handle("v2.claudecmp", token)


@pytest.mark.parametrize("environment, bot", [("production", PRODUCTION_BOT_ID), ("development", PRODUCTION_BOT_ID),
                                              ("production", DEVELOPMENT_BOT_ID)])
def test_production_refuses_the_command_and_an_old_button(world, monkeypatch, environment, bot):
    token = world.handle("claude", "compare a")[1][0][0]["callback_data"].partition(":")[2]
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", environment)
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{bot}:x")
    for command, args in (("claude", "compare a"), ("v2.claudecmp", token)):
        with pytest.raises(Refusal, match="development bot only"):
            world.handle(command, args)
    assert world.started == []


@pytest.mark.parametrize("typed, why", [("compare zz", "No usable fact sheet here for: zz"),
                                        ("compare a max 99", "limit is \\$4 to \\$40"),
                                        ("compare a b max 5", "limit is \\$6 to \\$40"),
                                        ("compare a b c d e f g", "At most 6")])
def test_what_cannot_be_compared_is_refused_in_words(world, typed, why):
    with pytest.raises(Refusal, match=why):
        world.handle("claude", typed)


def test_a_cap_too_low_or_a_claude_that_is_out_is_said_before_anything_is_paid(world):
    world.db.set_setting(claude_first.CAP, "10")
    with pytest.raises(Refusal, match="leaves \\$10.00"):
        world.handle("claude", "compare a")
    world.db.set_setting(claude_first.CAP, "100")
    claude_first.note_failure(llm.CreditExhausted("Anthropic credit balance is too low"))
    with pytest.raises(NotNow, match="credit"):
        world.handle("claude", "compare a")


def test_the_suggested_topics_are_six_and_the_screen_works_with_claude_first_off(world, monkeypatch):
    assert compare.parse("") == (list(compare.SUGGESTED), compare.LIMIT_USD) and len(set(compare.SUGGESTED)) == 6
    assert "No comparison was finished" in world.handle("claude", "compare result")[0]
    assert "Now: <b>off</b>" in world.handle("claude", "")[0]
    assert job_names.KINDS[compare.RESOURCE] == job_names.GIVEN


# ------------------------------------------------------------------ the job
def test_each_topic_is_written_by_every_arm_and_judged_blind(world):
    text, _ = compare.job(world.coordinator, TOPICS, 15)
    assert world.coordinator.script_engine is world.engine and world.coordinator.db is world.db
    assert sorted(world.seen) == sorted((t, m, on, None) for t in "ab" for m, on in (
        ("gemini-3.8-flash", False), ("claude-opus-5-5", True), ("claude-opus-5-6", True)))
    where = _where()
    rows = json.loads((where / "rows.json").read_text(encoding="utf-8"))
    assert [r["failed"] for r in rows] == [""] * 6
    price = free_llm.paid_price("gemini-3.8-flash")[0]
    assert {(r["arm"], r["usd"], r["list_usd"]) for r in rows} == {
        ("gemini", 0, price), ("opus-5-5", 0.5, 0.5), ("opus-5-6", 0.5, 0.5)}
    assert [who for who, _ in world.judged] == ["claude-fable-5-2"] * 2 + ["gemini-3.6-flash"] * 2 + [
        "claude-fable-5-2"] * 2 + ["gemini-3.6-flash"] * 2
    first, second = (p for _, p in world.judged[:2])   # each judge reads both orders
    assert first.index("<script_A>") < first.index("<script_C>") and second.index("<script_C>") < second.index(
        "<script_A>")
    assert not any(word in prompt.lower() for _, prompt in world.judged for word in ("opus", "gemini", "claude"))
    assert "Claude Opus 5.6</b>: 2 of 2 passed" in text and "first line 9.0" in text and "first in 8 of 8" in text
    assert "written by claude-opus-5-6" in text and "written by gemini-3.8-flash" in text
    assert text in world.handle("claude", "compare result")[0]
    assert "It opens on a number." in (where / "result.md").read_text(encoding="utf-8")
    key = json.loads((where / "key.json").read_text(encoding="utf-8"))
    assert not (where / "scores.csv").exists()
    assert {frozenset(k.values()) for k in key.values()} == {frozenset(compare.ARMS)}
    sheet = (where / "sheet.md").read_text(encoding="utf-8").lower()
    assert "**c**" in sheet and not any(word in sheet for word in ("opus", "gemini", "claude"))


def test_no_run_is_made_and_nothing_else_changes(world):
    def state():
        with world.db._conn() as conn:
            return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    for t in ("runs", "topics", "approvals", "scheduled_posts", "settings")}
    was = state()
    compare.job(world.coordinator, TOPICS[:1], 15)
    assert state() == was


def test_a_script_that_failed_its_checks_or_was_written_by_another_is_not_scored(world, monkeypatch):
    world.fails = {("a", "claude-opus-5-5")}
    compare.job(world.coordinator, TOPICS[:1], 15)
    rows = {r["arm"]: r for r in json.loads((_where() / "rows.json").read_text(encoding="utf-8"))}
    assert "rejected by guardrail" in rows["opus-5-5"]["failed"] and not rows["opus-5-6"]["failed"]
    assert "<script_C>" not in world.judged[0][1] and len(world.judged) == 4
    assert "lost The A: Script rejected" in compare.latest()   # it counts as lost, with its reason


def test_a_claude_script_gemini_wrote_is_no_claude_script(world, monkeypatch):
    real = compare.claude_first.forced
    monkeypatch.setattr(compare.claude_first, "forced", lambda on, writer="": real(on, ""))
    compare.job(world.coordinator, TOPICS[:1], 15)
    rows = json.loads((_where() / "rows.json").read_text(encoding="utf-8"))
    assert {r["arm"] for r in rows if "not written by" in r["mixed"]} == {"opus-5-5", "opus-5-6"}
    assert world.judged == [] and "1 set aside" in compare.latest()


def test_where_only_one_passed_it_won_unread(world):
    world.fails = {("a", "claude-opus-5-5"), ("a", "gemini-3.8-flash")}
    text, _ = compare.job(world.coordinator, TOPICS[:1], 15)
    assert world.judged == [] and "first in 4 of 4" in text and text.count("first in 0 of 4") == 2


def test_the_step_that_asks_the_judges_never_opens_the_key(world, monkeypatch):
    real, opened = compare.Path.read_text, []

    def read(self, *a, **k):
        if self.name == "key.json":
            opened.append(len(world.judged))
        return real(self, *a, **k)
    monkeypatch.setattr(compare.Path, "read_text", read)
    compare.job(world.coordinator, TOPICS[:1], 15)
    assert opened == [4]   # once, after the last of the four readings
    texts = json.loads((_where() / "texts.json").read_text(encoding="utf-8"))
    assert set(texts["a"]) == {"A", "B", "C"} and "opus" not in json.dumps(texts)


def test_it_needs_the_free_engine(world, monkeypatch):
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude-first")
    with pytest.raises(Refusal, match="SCRIPT_ENGINE=free"):
        world.handle("claude", "compare a")


@pytest.mark.parametrize("arm, model", [("gemini", "gemini-3.8-flash"), ("opus-5-5", "claude-opus-5-5")])
@pytest.mark.parametrize("error", [
    llm.ProviderUnavailable("both keys refused", providers=("Gemini",)),
    free_llm.FreeQuotaUnavailable("the monthly cap is spent"),
    RuntimeError("Script rejected by guardrail: REJECTED by second fact check, which could not run: quota")])
def test_a_providers_outage_sets_the_script_aside_for_every_arm(world, arm, model, error):
    def out():
        if (claude_first._writer.get() or "gemini-3.8-flash") == model:
            if not isinstance(error, llm.LLMError):
                raise error
            raise script_engine.ScriptUnavailableError("the writer failed") from error
    world.on_write = out
    text, _ = compare.job(world.coordinator, TOPICS[:1], 15)
    row = next(r for r in json.loads((_where() / "rows.json").read_text(encoding="utf-8")) if r["arm"] == arm)
    assert "a provider was out" in row["mixed"] and "1 set aside" in text and "lost The A" not in text


def test_a_video_goes_first_and_the_wait_is_no_scripts_time(world, monkeypatch):
    waits, slept = [{"run_id": "r"}] * 3, []
    monkeypatch.setattr(PipelineDatabase, "get_active_progress", lambda self: waits.pop() if waits else None)
    monkeypatch.setattr(compare.time, "sleep", slept.append)
    compare.job(world.coordinator, TOPICS[:1], 15)
    assert slept == [compare.LOOK_AGAIN] * 3
    assert all(r["minutes"] == 0 for r in json.loads((_where() / "rows.json").read_text(encoding="utf-8")))


def test_every_reading_has_a_patience_of_its_own(world, monkeypatch):
    from src.run_cost import current_run_id
    runs, real = [], compare._judge
    monkeypatch.setattr(compare, "_judge", lambda *a: runs.append(current_run_id()) or real(*a))
    compare.job(world.coordinator, TOPICS[:1], 15)
    assert len(set(runs)) == 4 and all(r.startswith(f"compare_{_where().name}_") for r in runs)


def test_a_judge_that_wrote_a_text_is_left_out(world, monkeypatch):
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "gemini-3.8-flash")
    compare.job(world.coordinator, TOPICS[:1], 15)
    assert [who for who, _ in world.judged] == ["claude-fable-5-2"] * 2


def test_the_limit_holds_and_what_was_finished_is_judged(world):
    world.usd = 2.0
    text, _ = compare.job(world.coordinator, TOPICS, 5)
    with world.db._conn() as conn:
        assert conn.execute("SELECT SUM(cost_usd) FROM llm_usage").fetchone()[0] <= 6.0   # one stub's cost at most over
    assert "stopped early: the limit of $4.10" in text and 2 <= len(world.seen) < 6
    assert (_where() / "result.md").is_file()


def test_a_cancel_stops_before_the_next_request_and_keeps_what_was_finished(world):
    event = threading.Event()
    world.on_write = lambda: event.set() if len(world.seen) == 2 else None
    with pytest.raises(JobCancelled), operator_jobs.cancellable(event):
        compare.job(world.coordinator, TOPICS, 15)
    assert len(world.seen) == 2
    assert len(json.loads((_where() / "rows.json").read_text(encoding="utf-8"))) == 2
    assert "you cancelled it" in world.handle("claude", "compare result")[0]


def test_every_request_is_asked_about_first(monkeypatch):
    """The two places a request leaves from: Gemini's and Claude's."""
    asked = []

    def stop(most):
        asked.append(most)
        raise JobCancelled("stop")
    monkeypatch.setattr(free_llm.gemini, "structured", lambda *a, **k: pytest.fail("it was sent"))
    token = llm.before_request.set(stop)
    try:
        with pytest.raises(JobCancelled):
            free_llm._ask("free", "s", "p", compare.Verdict)
        with claude_first.forced(True), pytest.raises(JobCancelled):
            llm._metered(lambda model: pytest.fail("it was sent"), "s", "p", 1_000)("claude-opus-5-6")
    finally:
        llm.before_request.reset(token)
    assert asked[0] == 0.0 and asked[1] > 0.02


def test_the_named_writer_writes_and_nothing_else_changes(monkeypatch):
    got = []
    monkeypatch.setattr(llm, "claude_available", lambda: True)
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", True)
    monkeypatch.setattr(llm, "structured_call", lambda *a, **k: got.append(k["models"]) or "answer")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK_MODELS", ["claude-sonnet-5-5"])
    monkeypatch.setattr(config, "LIGHT_TASK_MODELS", ["claude-sonnet-5-5"])
    with claude_first.forced(True, "claude-opus-5-6"):
        for task, how in (("script_writing", "heavy"), ("script_writing", "light"), ("trace_check", "heavy")):
            with llm.task(task):
                assert claude_first.ask("s", "p", compare.Verdict, task_class=how) == "answer"
    assert got == [["claude-opus-5-6"], ["claude-sonnet-5-5"], None]
    with claude_first.forced(True, "claude-opus-5-5"), llm.task("script_writing"):
        claude_first.ask("s", "p", compare.Verdict)
        assert claude_first.writers() == ["claude-opus-5-5"] == got[-1]   # its arm alone, whatever the setting says
