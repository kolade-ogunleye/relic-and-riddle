"""rc102: Claude first with the real Anthropic client over a transport of its own, so what is tested is what the
SDK really raises and returns: a stream, a parsed answer, a dropped connection, an error in the middle of an answer. And
what the independent review asked for: who may check whom, money that is never lost, patience, two processes on one
database. Gemini's one request function is a stub; nothing reaches a network."""
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

import main
from src import (
    card_fields,
    claude_first,
    config,
    fact_evidence,
    fb_text_post,
    free_llm,
    gemini,
    llm,
    script_engine,
    second_check,
    trace_check,
)
from src.db import PipelineDatabase
from src.fact_evidence import RecheckUnavailable
from src.release import ReleaseBlocked

ROOT = Path(__file__).resolve().parent.parent
OPUS, SONNET, FABLE = "claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-1"
WRITER, CHECKER = "gemini-3.8-flash", "gemini-3.7-flash"
REAL = anthropic.Anthropic


class Out(BaseModel):
    ok: bool
    by: str = "claude"


GOOD = '{"ok": true, "by": "claude"}'
USAGE = {"input_tokens": 1_000, "output_tokens": 500}


def _sse(text=GOOD, model=OPUS, stop="end_turn", usage=None, end=True, error=None):
    """An answer as the API streams it; `error`: said in its middle; `end` False: it just breaks off."""
    usage = {**USAGE, **(usage or {})}
    events = [("message_start", {"message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": usage["input_tokens"], "output_tokens": 1}}}),
        ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": text}})]
    if error:
        events.append(("error", {"error": {"type": error, "message": "said in the middle"}}))
    elif end:
        events += [("content_block_stop", {"index": 0}),
                   ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage}),
                   ("message_stop", {})]
    return "".join(f"event: {n}\ndata: {json.dumps({'type': n, **d})}\n\n" for n, d in events).encode()


def _json(text=GOOD, model=OPUS, stop="end_turn", usage=None):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": model, "stop_reason": stop,
            "stop_sequence": None, "content": [{"type": "text", "text": text}], "usage": {**USAGE, **(usage or {})}}


def _error(status, kind="invalid_request_error", message="no", **details):
    return httpx2.Response(status, json={"type": "error", "error": {"type": kind, "message": message, **details}})


@pytest.fixture
def world(monkeypatch):
    """Claude first on with a $170 cap. `answer(request, body)`: the API's reply; `gemini(model)`: what Gemini does."""
    db = PipelineDatabase()
    for name, value in {"RELIC_ENVIRONMENT": "production", "SCRIPT_ENGINE": "free", "CLAUDE_FALLBACK": False,
                        "CLAUDE_MONTHLY_BUDGET_USD": 0.0, "GEMINI_FREE_API_KEY": "free-key", "GEMINI_API_KEY": "",
                        "GEMINI_FREE_API_KEY_SPARE": "", "OPENAI_FALLBACK": False, "FREE_TIER_HEAVY": True,
                        "FREE_LIGHT_MODEL": "", "FREE_WRITER_MODEL": WRITER, "FREE_CHECKER_MODEL": CHECKER,
                        "LIGHT_TASK_MODELS": [SONNET], "SECOND_CHECK_MODELS": [FABLE], "CLAUDE_MODEL": OPUS,
                        "CLAUDE_FALLBACK_MODELS": [SONNET], "ANTHROPIC_API_KEY": "sk-test"}.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(llm, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(llm, "CLAUDE_MODEL", OPUS)
    monkeypatch.setattr(llm, "CLAUDE_FALLBACK_MODELS", [SONNET])
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", True)
    monkeypatch.setattr(free_llm, "_free_down_until", {})
    monkeypatch.setattr(free_llm, "_free_slow_until", {})
    monkeypatch.setattr(claude_first, "_waited", {})
    monkeypatch.setattr(llm, "RETRY_PAUSE_SECONDS", 0)
    w = SimpleNamespace(db=db, sent=[], gemini_asked=[], answer=lambda request, body: None,
                        gemini=lambda model: Out(ok=True, by="gemini"))

    def handle(request):
        body = json.loads(request.content)
        w.sent.append(body)
        got = w.answer(request, body)
        if isinstance(got, Exception):
            raise got
        if got is not None:
            return got
        if body.get("stream"):
            return _stream()(request, body)
        return httpx2.Response(200, json=_json(model=body["model"]))

    def structured(system, prompt, schema, model="", key="", **kw):
        w.gemini_asked.append(model)
        got = w.gemini(model)
        if isinstance(got, Exception):
            raise got
        gemini._set_usage(2_000, 300)
        return got
    client = httpx2.Client(transport=httpx2.MockTransport(handle))
    monkeypatch.setattr(llm.anthropic, "Anthropic", lambda **kw: REAL(**kw, http_client=client))
    monkeypatch.setattr(gemini, "structured", structured)
    db.set_setting(claude_first.SWITCH, "on")
    w.models = lambda: [b["model"] for b in w.sent]
    return w


def _ask(task="script_writing", **kw):
    with llm.task(task):
        return free_llm.call("s", "p", Out, **kw)


def _stream(**kw):
    return lambda request, body: httpx2.Response(200, headers={"content-type": "text/event-stream"},
                                                 content=_sse(model=body["model"], **kw))


def _holds(world):
    with world.db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'claude_first:hold:%'").fetchone()[0]


# ------------------------------------------------------------------ what the client really does
def test_a_large_call_is_streamed_and_a_small_one_is_not(world):
    assert _ask().by == "claude" and _ask("beat_queries", task_class="light").by == "claude"
    large, small = world.sent
    assert large["stream"] is True and not small.get("stream")
    assert large["output_config"]["format"]["type"] == "json_schema" and large["fallbacks"] == "default"
    assert claude_first.spent() == pytest.approx((1_000 * 4 + 500 * 20 + 1_000 * 2 + 500 * 10) / 1e6)
    assert _holds(world) == 0


CAUSES = {
    400: (_error(400, message="messages: at least one message is required"), ""),
    "400 credit": (_error(400, message="Your credit balance is too low to access the Anthropic API."), "credit"),
    "400 limit": (_error(400, message="You have reached your specified API usage limits."), "limit"),
    401: (_error(401, "authentication_error"), "key"),
    402: (_error(402, "billing_error"), "credit"),
    403: (_error(403, "permission_error"), "key"),
    413: (_error(413, "request_too_large"), ""),
    429: (_error(429, "rate_limit_error"), "busy"),
    "429 spend": (_error(429, "rate_limit_error", details={"error_code": "enforced_spend_limit_reached"}), "limit"),
    500: (_error(500, "api_error"), "outage"),
    503: (_error(503, "api_error"), "outage"),
    504: (_error(504, "timeout_error"), "outage"),
    529: (_error(529, "overloaded_error"), "outage"),
}


@pytest.mark.parametrize("status", CAUSES)
@pytest.mark.parametrize("how", ["heavy", "light"])
def test_every_refusal_of_the_api_ends_with_geminis_answer_and_costs_nothing(world, status, how):
    reply, cause = CAUSES[status]
    world.answer = lambda request, body: reply
    assert _ask("beat_queries" if how == "light" else "script_writing", task_class=how).by == "gemini"
    assert claude_first.resting(kind=how) == cause and claude_first.spent() == 0 and _holds(world) == 0


@pytest.mark.parametrize("error", [httpx2.ReadTimeout("slow"), httpx2.ConnectTimeout("slow"),
                                   httpx2.RemoteProtocolError("dropped"), httpx2.ConnectError("no route")])
def test_no_answer_or_a_dropped_connection_is_sent_once_and_booked_at_the_most(world, error):
    world.answer = lambda request, body: error
    assert _ask().by == "gemini" and world.models() == [OPUS]
    assert claude_first.spent() > 0.6 and _holds(world) == 0   # 32,000 tokens of answer at $20
    assert claude_first.resting() == "outage"


@pytest.mark.parametrize("kind, cause", [("overloaded_error", "outage"), ("api_error", "outage"),
                                         ("rate_limit_error", "busy")])
def test_an_error_in_the_middle_of_an_answer_is_a_failure_and_is_booked(world, kind, cause):
    world.answer = _stream(error=kind)
    assert _ask().by == "gemini" and claude_first.resting() == cause and claude_first.spent() > 0.6


def test_a_stream_that_never_ends_in_time_is_left(world, monkeypatch):
    clock = iter(range(0, 100_000, 200))
    monkeypatch.setattr(llm.time, "monotonic", lambda: next(clock))
    assert _ask().by == "gemini" and world.models() == [OPUS] and claude_first.resting() == "outage"


def test_a_rejection_that_was_cut_off_is_no_acceptance(world):
    """A checker's answer that ran out of tokens: half a "no" must never read as "nothing to object to"."""
    said = '{"claims": [{"claim": "It is 85 m deep.", "where": "narration", "verdict": "contradic'
    world.answer = _stream(text=said, stop="max_tokens")
    world.gemini = lambda model: trace_check.TraceReport(claims=[])
    with llm.task("trace_check"):
        got = free_llm.call("s", "p", trace_check.TraceReport, role="checker")
    assert got.claims == [] and world.gemini_asked   # Gemini's own whole answer, never Claude's half
    world.answer = _stream(text='{"claims": []}', stop="max_tokens")   # whole by chance, and still cut off
    world.gemini_asked.clear()
    with llm.task("trace_check"):
        free_llm.call("s", "p", trace_check.TraceReport, role="checker")
    assert world.gemini_asked


def test_a_declined_attempt_and_the_model_that_took_over_are_each_priced(world):
    parts = [{"type": "message", "model": OPUS, "input_tokens": 20_000, "output_tokens": 0,
              "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0},
             {"type": "fallback_message", "model": "claude-opus-4-8", "input_tokens": 20_000, "output_tokens": 1_000,
              "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}]
    world.answer = _stream(usage={"input_tokens": 20_000, "output_tokens": 1_000, "iterations": parts})
    _ask()
    assert claude_first.spent() == pytest.approx(0.08 + 0.10 + 0.025)
    assert llm.call_cost("claude-nobody-knows", SimpleNamespace(input_tokens=0, output_tokens=1_000_000)) == 50.0


# ------------------------------------------------------------------ money that is never lost
def test_a_ledger_that_cannot_be_written_keeps_the_hold_and_it_is_booked_later(world, monkeypatch):
    monkeypatch.setattr(llm, "_record_usage", lambda **kw: (_ for _ in ()).throw(OSError("disk full")))
    assert _ask().by == "claude"   # accounting never breaks a run
    assert _holds(world) == 1 and claude_first.spent() == 0
    with world.db._conn() as conn:
        conn.execute("UPDATE settings SET value = replace(value, '|20', '|19') WHERE key LIKE 'claude_first:hold:%'")
    claude_first.check_cap()
    assert _holds(world) == 0 and claude_first.spent() > 0.6


def test_two_processes_on_one_database_share_the_cap(world, tmp_path):
    world.db.set_setting(claude_first.CAP, "10")
    script = ("import sys; from pathlib import Path; from src import db, claude_first\n"
              "path = Path(sys.argv[1]); db.DB_PATH = path\n"
              "db.PipelineDatabase.__init__.__defaults__ = (path,) + db.PipelineDatabase.__init__.__defaults__[1:]\n"
              "n = 0\n"
              "for _ in range(4):\n"
              "    try: claude_first.hold(3.0); n += 1\n"
              "    except Exception: pass\n"
              "print(n)")
    import os

    from src import db as database
    env = {**os.environ, "RELIC_APP_ROOT": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"}
    running = [subprocess.Popen([sys.executable, "-c", script, str(database.DB_PATH)], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, text=True) for _ in range(2)]
    assert sum(int(p.communicate(timeout=120)[0].split()[-1]) for p in running) == 3


def test_the_brake_of_the_day_and_its_change_in_the_bot(world):
    world.db.record_llm_usage(OPUS, 0, 0, 0, 12.0, task="script_writing")
    assert _ask().by == "gemini" and claude_first.resting() == "day" and world.sent == []
    claude_first.answer(world.db, "v2.claudeset", "brake 20")
    assert _ask().by == "claude"
    assert "Not changed" in claude_first.answer(world.db, "v2.claudeset", "brake 0")[0]


def test_what_a_comparison_spent_does_not_brake_the_day(world):
    world.db.record_llm_usage(OPUS, 0, 0, 0, 12.0, task="script_writing", run_id="compare_x_opus-5-5_a")
    assert _ask().by == "claude"


def test_seventy_percent_and_a_pace_past_the_cap_are_each_said_once(world, monkeypatch):
    said = []
    bot = SimpleNamespace(notify=lambda text, **kw: said.append(text) or True)
    world.db.set_setting(claude_first.BRAKE, "200")
    started = datetime.now(UTC) - timedelta(days=5)
    world.db.set_setting(claude_first.DAY, str(started.day))
    world.db.record_llm_usage(OPUS, 0, 0, 0, 120.0, task="script_writing")
    for _ in range(3):
        _ask()
    claude_first.announce(world.db, bot)
    _ask()
    assert claude_first.announce(world.db, bot) == 0 and len(said) == 1
    assert "70% of the cap is spent" in said[0] and "at this pace the cap of $170" in said[0]


def test_development_starts_low_and_every_screen_says_whose_money_it_counts(world, monkeypatch):
    assert claude_first.cap() == 170
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    assert claude_first.cap() == 20
    assert "counts development only" in claude_first.screen(world.db)[0]
    world.db.set_setting(claude_first.SWITCH, "off")
    assert "counts development only" in claude_first.answer(world.db, "v2.claudeask", "")[0]


# ------------------------------------------------------------------ patience
def _later(world, kind):
    with claude_first._changing(world.db) as (state, _):
        state[kind]["until"] = ""


def test_small_and_large_calls_rest_apart_and_longer_each_time(world):
    world.answer = lambda request, body: _error(529, "overloaded_error")
    _ask()
    assert claude_first.resting(kind="heavy") == "outage" and claude_first.resting(kind="light") == ""
    ends = []
    for _ in range(3):
        ends.append(datetime.fromisoformat(claude_first._state()["heavy"]["until"]) - datetime.now(UTC))
        _later(world, "heavy")
        _ask()
    assert [round(e.total_seconds() / 600) for e in ends] == [1, 2, 4]
    _later(world, "heavy")
    world.answer = lambda request, body: None
    assert _ask().by == "claude"   # it answered: the next outage starts at ten minutes again
    assert "heavy" not in claude_first._state()


def test_one_timeout_of_a_small_call_and_no_failure_of_one_you_wait_for_starts_a_rest(world):
    world.answer = lambda request, body: httpx2.ReadTimeout("slow")
    _ask("ask", task_class="light", interactive=True)
    _ask("beat_queries", task_class="light")
    assert claude_first.resting(kind="light") == ""
    _ask("beat_queries", task_class="light")
    assert claude_first.resting(kind="light") == "outage" and claude_first.resting(kind="interactive") == ""


def test_an_outage_that_lasts_is_said_again_after_six_hours(world):
    said = []
    bot = SimpleNamespace(notify=lambda text, **kw: said.append(text) or True)
    world.answer = lambda request, body: _error(529, "overloaded_error")
    for hours in (0, 1, 7):
        with claude_first._changing(world.db) as (state, _):
            if hours:
                state["heavy"]["until"] = ""
                state["said"]["outage"] = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
        _ask()
        claude_first.announce(world.db, bot)
    assert len(said) == 2 and "still does not answer" in said[1]


def test_a_slow_claude_costs_one_run_ten_minutes_at_most(world, monkeypatch):
    from src.run_cost import run_context
    now = [1_000.0]
    monkeypatch.setattr(claude_first.time, "time", lambda: now[0])
    real = llm.structured_call

    def slow(*a, **k):
        now[0] += 400.0   # an answer after 400 s: 250 of them were waiting
        return real(*a, **k)
    monkeypatch.setattr(llm, "structured_call", slow)
    with run_context("r1"):
        assert [_ask().by for _ in range(5)] == ["claude", "claude", "claude", "gemini", "gemini"]
    with run_context("r2"):
        assert _ask().by == "claude"   # that run only


# ------------------------------------------------------------------ who may check whom
SHEET = {"facts": [{"id": "F1", "statement": "The tunnel is 85 m deep.", "disputed": False, "hedge": "", "evidence": [
    {"url": "https://en.wikipedia.org/wiki/Derinkuyu", "quote": "It is 85 m deep.", "title": "D"}]}], "sources": []}
YES = trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
    claim="The tunnel is 85 m deep.", verdict="supported", quote_ids=[1], note="Q1")])
NO = trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
    claim="The tunnel is 85 m deep.", verdict="contradicted", quote_ids=[1], note="Q1")])
TRACED = trace_check.TraceReport(claims=[{"claim": "The tunnel is 85 m deep.", "where": "narration",
                                          "verdict": "traced", "fact_ids": ["F1"], "note": ""}])


def _say(report):
    return _stream(text=report.model_dump_json())


def _payload(writer, traced=(), **kw):
    models = {"writer": writer, "order": "claude-first", **({"first_check": list(traced)} if traced else {})}
    return {"narration_script": "The tunnel is 85 m deep.", "llm_models": models, **kw}


def _check(payload, episode=True):
    with llm.watch_served() as by:
        if not episode:
            return trace_check.evidence_check(payload, SHEET)[0], by
        with trace_check.may_be_missing():
            return trace_check.evidence_check(payload, SHEET)[0], by


def test_after_claude_gemini_is_first_then_openai_then_a_claude_that_neither_wrote_nor_traced(world, monkeypatch):
    world.gemini = lambda model: YES
    assert _check(_payload([OPUS])) == ("pass", [CHECKER]) and world.sent == []
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    world.answer = _say(YES)
    assert _check(_payload([OPUS], [SONNET])) == ("pass", [FABLE])
    with pytest.raises(llm.ProviderUnavailable):   # Fable traced it: nobody is left
        _check(_payload([OPUS, SONNET], [FABLE]))
    monkeypatch.setattr(free_llm, "openai_fallback_ready", lambda: True)
    monkeypatch.setattr(free_llm, "_openai_takes", lambda *a, **k: llm.note_served("gpt-6.2-astra") or YES)
    assert _check(_payload([OPUS])) == ("pass", ["gpt-6.2-astra"])


def test_a_text_post_or_a_card_is_never_checked_by_the_provider_that_wrote_it(world):
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    world.answer = _say(YES)
    with pytest.raises(llm.ProviderUnavailable):
        _check(_payload([OPUS]), episode=False)
    assert world.sent == []


def test_a_writer_nobody_recorded_counts_as_every_claude_that_writes(world):
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    world.answer = _say(YES)
    payload = {"narration_script": "The tunnel is 85 m deep."}
    assert _check(payload) == ("pass", [FABLE])
    with pytest.raises(llm.ProviderUnavailable):
        _check(payload, episode=False)


def test_when_the_gemini_checker_wrote_and_claude_is_capped_it_is_an_outage_never_a_reached_cap(world):
    world.db.set_setting(claude_first.BRAKE, "200")
    world.answer = _say(YES)
    assert _check(_payload([CHECKER]), episode=False) == ("pass", [FABLE]) and world.gemini_asked == []
    world.db.record_llm_usage(OPUS, 0, 0, 0, 170.0, task="script_writing")
    for _ in range(2):   # the cap met by the call itself, and known before it
        with pytest.raises(llm.ProviderUnavailable) as e:
            _check(_payload([CHECKER]), episode=False)
        assert not isinstance(e.value, llm.BudgetExceeded)


def test_the_tracer_is_kept_and_a_resumed_payload_keeps_who_wrote(world):
    payload = json.loads(json.dumps(_payload([OPUS])))   # as a resume reads it back
    world.answer = _say(TRACED)
    assert trace_check.check(payload, SHEET)[0]
    assert payload["llm_models"] == {"writer": [OPUS], "order": "claude-first", "first_check": [OPUS]}


def test_an_act_is_traced_by_another_provider_than_wrote_it(world):
    world.gemini, world.answer = lambda model: TRACED, _say(TRACED)
    text = "The tunnel is 85 m deep."
    assert trace_check.trace_act(text, SHEET, 1, [OPUS])[0] and world.sent == []
    assert trace_check.trace_act(text, SHEET, 1, [])[0] and world.sent == []            # nobody recorded: Claude's
    world.gemini_asked.clear()
    assert trace_check.trace_act(text, SHEET, 1, [WRITER])[0] and world.gemini_asked == [] and world.models() == [OPUS]
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    with pytest.raises(llm.ProviderUnavailable):
        trace_check.trace_act(text, SHEET, 1, [OPUS])


def test_a_documentary_remembers_who_wrote_each_act(world):
    engine = script_engine.ScriptEngine()
    acts = [SimpleNamespace(narration_text="One."), SimpleNamespace(narration_text="Two.")]
    engine._deep_state("t")["writers"] = {"One.": [OPUS]}
    assert engine.deep_writers("t", acts) == []   # one is unknown: so is the whole
    engine._deep_state("t")["writers"]["Two."] = [WRITER]
    assert engine.deep_writers("t", acts) == [OPUS, WRITER]


def test_the_text_post_and_the_cards_say_who_wrote_them(world, monkeypatch):
    seen = []
    monkeypatch.setattr(trace_check, "check", lambda payload, sheet: (True, 100.0, [{}], "ok"))
    monkeypatch.setattr(trace_check, "evidence_check",
                        lambda payload, sheet: seen.append(llm.writer_models(payload)) or ("pass", 100.0, [{}], "ok"))
    assert fb_text_post.fact_check("Body.", None, SHEET, [OPUS, OPUS]) == []
    monkeypatch.setattr(card_fields, "findings", lambda *a: [])
    monkeypatch.setattr(card_fields, "texts", lambda *a: {"value": "85 m"})
    monkeypatch.setattr(card_fields, "derive", lambda *a: ("supported", {}))
    monkeypatch.setattr(card_fields, "_seal", lambda *a: {})
    monkeypatch.setattr(card_fields, "_sign_check", lambda *a: {})
    card_fields.check_field("stats", {"id": "S1"}, {**SHEET, "written_by": [OPUS]})
    assert seen == [[OPUS], [OPUS]]


# ------------------------------------------------------------------ the check that is made up
@pytest.fixture
def episode(world, monkeypatch, tmp_path):
    """A finished run whose second check only Claude gave, and what posting it asks."""
    sheet = tmp_path / "sheet.json"
    sheet.write_text(json.dumps(SHEET), encoding="utf-8")
    monkeypatch.setattr(fact_evidence, "recheck_sheet", lambda payload: sheet)
    folder = tmp_path / "run"
    folder.mkdir()
    payload = {**_payload([OPUS], [OPUS]), "caption": "", "topic_id": "t"}
    payload["llm_models"]["second_check"] = [FABLE]
    payload["fact_review"] = {"check": {"evidence": {"model": FABLE}}}
    said = []
    run = {"run_id": "r1", "topic_id": "t", "status": "pending_approval", "script_payload": payload,
           "master_video_path": str(folder / "a_master.mp4")}
    db = SimpleNamespace(get_active_progress=lambda: None, list_recent_runs=lambda limit: [run], run_label=lambda r: r,
                         get_run=lambda r: run)
    owner = SimpleNamespace(db=db, _alert=lambda text, **kw: said.append(text) or True)
    owner.need = lambda: main.PipelineCoordinator._need_second_check(owner, run)
    owner.sweep = lambda: main.PipelineCoordinator.make_up_second_checks(owner)
    return SimpleNamespace(run=run, payload=payload, folder=folder, owner=owner, said=said)


def test_it_is_marked_on_the_card_and_never_approved_by_itself(world, episode):
    assert second_check.needed(episode.payload) and second_check.state(episode.payload, episode.folder) == "missing"
    assert "Second check still missing" in claude_first.card_line(episode.payload["llm_models"])
    allowed = main.PipelineCoordinator._auto_approve_allowed
    owner = SimpleNamespace(_alert=lambda *a, **k: True, db=SimpleNamespace(run_label=lambda r: r))
    assert allowed(owner, "r1", episode.payload, True) is False
    for models in ({"writer": [OPUS], "second_check": [CHECKER]}, {"writer": [WRITER], "second_check": [CHECKER]}):
        assert "missing" not in claude_first.card_line({**models, "order": "claude-first"})
        assert not second_check.needed({"llm_models": {**models, "order": "claude-first"}})


def test_nothing_posts_before_another_provider_checked_it_and_the_sweep_makes_it_up(world, episode):
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    with pytest.raises(RecheckUnavailable, match="still missing"):
        episode.owner.need()
    assert episode.owner.sweep() == [] and world.sent == []   # Claude is not asked again for it
    world.gemini = lambda model: YES
    world.db.set_setting(claude_first.SWITCH, "off")            # switched off since: the order stays
    assert episode.owner.sweep() == ["r1"] and "made up" in episode.said[0]
    world.gemini_asked.clear()
    episode.owner.need()                                        # kept: not asked twice
    assert world.gemini_asked == [] and second_check.state(episode.payload, episode.folder) == "passed"


def test_at_the_post_it_is_asked_for_and_a_no_blocks_it(world, episode):
    world.gemini = lambda model: NO
    with pytest.raises(ReleaseBlocked, match="did not pass"):
        episode.owner.need()
    with pytest.raises(ReleaseBlocked):
        episode.owner.need()
    assert len(world.gemini_asked) == 1


def test_a_check_for_other_words_or_a_forged_one_counts_for_nothing(world, episode):
    world.gemini = lambda model: YES
    episode.owner.need()
    other = {**episode.payload, "narration_script": "The tunnel is 90 m deep."}
    assert second_check.state(other, episode.folder) == "missing"
    path = episode.folder / second_check.FILE
    path.write_text(path.read_text(encoding="utf-8").replace("supported", "supportet"), encoding="utf-8")
    assert second_check.state(episode.payload, episode.folder) == "missing"


def test_what_was_made_without_claude_first_is_left_as_it_was(world, episode):
    del episode.payload["llm_models"]["order"]
    world.gemini = lambda model: pytest.fail("asked")
    episode.owner.need()
    assert episode.owner.sweep() == []


def test_a_hold_outlives_the_longest_a_request_may_take():
    assert claude_first.HOLD_MINUTES * 60 > claude_first.HEAVY_TIMEOUT * 3
