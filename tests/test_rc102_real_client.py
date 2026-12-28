"""rc102: Claude first with the real Anthropic client over a transport of its own, so what is tested is what the
SDK really raises and returns: a stream, a parsed answer, a dropped connection, an error in the middle of an answer. And
what the independent review asked for: who may check whom, money that is never lost, patience, two processes on one
database. Gemini's one request function is a stub; nothing reaches a network."""
import json
import subprocess
import sys
import time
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
                        "CLAUDE_FIRST_WRITER": [OPUS],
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


@pytest.mark.parametrize("error", [
    httpx2.ReadTimeout("slow"), httpx2.WriteTimeout("slow"), httpx2.RemoteProtocolError("dropped"),
    httpx2.ReadError("reset"), httpx2.WriteError("reset")], ids=lambda e: type(e).__name__)
def test_no_answer_or_a_dropped_connection_is_sent_once_and_booked_at_the_most(world, error):
    world.answer = lambda request, body: error
    assert _ask().by == "gemini" and world.models() == [OPUS]
    assert claude_first.spent() > 0.6 and _holds(world) == 0   # 32,000 tokens of answer at $20
    assert claude_first.resting() == "outage"


@pytest.mark.parametrize("error", [httpx2.ConnectTimeout("slow"), httpx2.ConnectError("no route"),
                                   httpx2.PoolTimeout("full")], ids=lambda e: type(e).__name__)
def test_a_connection_that_was_never_made_is_an_outage_that_costs_nothing(world, error):
    """The request never left, so there is nothing to bill. The SDK says a timeout or a connection error as for a
    request that went out; only the cause tells them apart (llm._never_sent)."""
    world.answer = lambda request, body: error
    assert _ask().by == "gemini" and world.models() == [OPUS]
    assert claude_first.spent() == 0 and _holds(world) == 0
    assert claude_first.resting() == "outage"


@pytest.mark.parametrize("kind, cause", [("overloaded_error", "outage"), ("api_error", "outage"),
                                         ("rate_limit_error", "busy")])
def test_an_error_in_the_middle_of_an_answer_is_a_failure_and_is_booked(world, kind, cause):
    world.answer = _stream(error=kind)
    assert _ask().by == "gemini" and claude_first.resting() == cause and claude_first.spent() > 0.6


def test_a_stream_kept_open_by_pings_is_left_when_its_time_is_over(world, monkeypatch):
    """The limit is the clock's, not the silence's: a ping every few moments is no answer."""
    def pings():
        yield _sse(end=False)
        for _ in range(200):
            time.sleep(0.05)
            yield b'event: ping\ndata: {"type": "ping"}\n\n'
    world.answer = lambda request, body: httpx2.Response(200, headers={"content-type": "text/event-stream"},
                                                         content=pings())
    monkeypatch.setattr(claude_first, "HEAVY_TIMEOUT", 0.4)
    started = time.monotonic()
    assert _ask().by == "gemini" and time.monotonic() - started < 5
    assert world.models() == [OPUS] and claude_first.resting() == "outage" and claude_first.spent() > 0.6


def test_an_answer_that_ends_without_saying_why_broke_off(world):
    world.answer = _stream(end=False)   # its words are whole JSON by chance
    assert _ask().by == "gemini" and world.models() == [OPUS]
    assert claude_first.resting() == "outage" and claude_first.spent() > 0.6 and _holds(world) == 0


@pytest.mark.parametrize("reply, kind", [(_error(402, "billing_error"), llm.CreditExhausted),
                                         (_error(403, "permission_error"), llm.LLMRefusal),
                                         (_error(413, "request_too_large"), llm.LLMError),
                                         (_error(504, "timeout_error"), llm.ProviderUnavailable)])
def test_no_caller_meets_an_error_of_the_sdks_own(world, reply, kind):
    world.answer = lambda request, body: reply
    with pytest.raises(kind):
        llm.structured_call("s", "p", Out)
    world.answer = _stream(error="overloaded_error")
    with pytest.raises(llm.ProviderUnavailable):
        llm.structured_call("s", "p", Out, request_timeout=30.0, stream=True)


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
    assert fb_text_post.fact_check("Body.", None, SHEET, writers=[OPUS, OPUS]) == []
    monkeypatch.setattr(card_fields, "findings", lambda *a: [])
    monkeypatch.setattr(card_fields, "texts", lambda *a: {"value": "85 m"})
    monkeypatch.setattr(card_fields, "derive", lambda *a: ("supported", {}))
    monkeypatch.setattr(card_fields, "_seal", lambda *a: {})
    monkeypatch.setattr(card_fields, "_sign_check", lambda *a: {})
    card_fields.check_field("stats", {"id": "S1"}, {**SHEET, "written_by": [OPUS]})
    assert seen == [[OPUS], [OPUS]]


# ------------------------------------------------------------------ who writes the scripts
NEW = "claude-opus-5-6"


@pytest.fixture
def opus6(world, monkeypatch):
    """The setting as it is by default; CLAUDE_MODEL names Opus 5.5, as production's file does."""
    monkeypatch.setattr(config, "CLAUDE_FIRST_WRITER", [NEW, OPUS])
    return world


def test_the_script_is_written_by_its_own_setting_and_nothing_else_is(opus6):
    with llm.watch_served() as wrote:
        assert _ask().by == "claude"
    _ask("trace_check")
    _ask("script_writing", task_class="light")
    assert opus6.models() == [NEW, OPUS, SONNET] and wrote == [NEW]
    sent = opus6.sent[0]
    assert sent["stream"] is True and sent["output_config"]["effort"] == "medium"
    assert not {"thinking", "temperature", "top_p", "top_k", "tool_choice", "fallbacks"} & set(sent)
    assert "Scripts: claude-opus-5-6, else claude-opus-5-5, else Gemini" in claude_first.screen(opus6.db)[0]
    assert f"written by {NEW};" in claude_first.card_line({"writer": wrote, "second_check": [CHECKER]})
    with opus6.db._conn() as conn:
        rows = conn.execute("SELECT model, task FROM llm_usage ORDER BY id").fetchall()
    assert [tuple(r) for r in rows][:2] == [(NEW, "script_writing"), (OPUS, "trace_check")]


def test_with_claude_first_off_the_setting_is_not_read(opus6, monkeypatch):
    opus6.db.set_setting(claude_first.SWITCH, "off")
    assert _ask().by == "gemini" and opus6.sent == [] and script_engine.writer_name().startswith(WRITER)
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude")
    with llm.task("script_writing"):
        script_engine._structured("s", "p", Out)
    assert opus6.models() == [OPUS] == [script_engine.writer_name()]
    assert llm.may_have_written({}) == []


def _declines(request, body):
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_sse(
        model=body["model"], stop="refusal"))


@pytest.mark.parametrize("why, times", [
    (_declines, 1), (_stream(stop="schema_enforcement_failed"), 1),
    (lambda *a: _error(404, "not_found_error"), 1), (lambda *a: _error(403, "permission_error"), 1),
    (lambda *a: _error(400, message="this model needs 30-day data retention"), 1),
    (lambda *a: _error(529, "overloaded_error"), 2)],
    ids=["declines", "form", "unknown", "not allowed", "retention", "overloaded"])
def test_when_the_first_writer_is_not_to_be_had_the_second_writes_and_is_named(opus6, why, times):
    opus6.answer = lambda request, body: why(request, body) if body["model"] == NEW else None
    with llm.watch_served() as wrote:
        assert _ask().by == "claude"
    assert opus6.models() == [NEW] * times + [OPUS] and wrote == [OPUS] and opus6.gemini_asked == []
    assert claude_first.resting() == "" and _holds(opus6) == 0


def test_after_both_writers_gemini_writes(opus6):
    opus6.answer = _declines
    assert _ask().by == "gemini" and opus6.models() == [NEW, OPUS]


@pytest.mark.parametrize("why", [
    lambda *a: _error(401, "authentication_error"), lambda *a: _error(402, "billing_error"),
    lambda *a: _error(400, message="You have reached your specified API usage limits."),
    lambda *a: httpx2.ReadTimeout("slow")], ids=["key", "credit", "limit", "slow"])
def test_what_no_other_model_can_help_goes_to_gemini_at_once(opus6, why):
    opus6.answer = why
    assert _ask().by == "gemini" and set(opus6.models()) == {NEW} and len(opus6.sent) == 1


def test_claude_asked_for_a_draft_after_gemini_is_the_same_writers(opus6):
    opus6.answer = lambda request, body: _error(404, "not_found_error") if body["model"] == NEW else None
    ask, name = script_engine._other_writer([WRITER])
    with llm.task("script_writing"):
        assert name == NEW and ask("s", "p", Out, effort="high").by == "claude"
    assert opus6.models() == [NEW, OPUS] and NEW in llm.may_have_written({})


# ------------------------------------------------------------------ the check that is made up
@pytest.fixture
def episode(world, monkeypatch, tmp_path):
    """A finished run whose second check only Claude gave, on a real database, and what posting it asks."""
    sheet = tmp_path / "sheet.json"
    sheet.write_text(json.dumps(SHEET), encoding="utf-8")
    monkeypatch.setattr(fact_evidence, "recheck_sheet", lambda payload: sheet)
    e = SimpleNamespace(said=[], folder=tmp_path / "r1")
    with world.db._conn() as conn:
        conn.execute("INSERT INTO topics (id, title, status) VALUES ('t', 'The Tunnel', 'in_production')")

    def make(run_id="r1", status="pending_approval", words="The tunnel is 85 m deep.", **fields):
        folder = tmp_path / run_id
        folder.mkdir()
        payload = {**_payload([OPUS], [OPUS]), "narration_script": words, "caption": "", "topic_id": "t"}
        payload["llm_models"]["second_check"] = [FABLE]
        payload["fact_review"] = {"check": {"evidence": {"model": FABLE}}}
        world.db.create_run(run_id, "t")
        world.db.update_run(run_id, status, script_payload=payload, master_video_path=str(folder / "a_master.mp4"),
                            **fields)
        return payload
    e.make = make
    e.payload = make()
    e.owner = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    e.owner.db, e.owner.schedule_posts, e.owner.only_promoted = world.db, True, False
    e.owner._alert = lambda text, **kw: e.said.append(text) or True
    e.owner._episode_action = lambda run_id: []
    e.run = lambda run_id="r1": world.db.get_run(run_id)
    e.sweep = e.owner.make_up_second_checks
    e.due = lambda run_id="r1": world.db.set_setting(second_check.KEPT + run_id, "")   # its wait is over
    return e


def test_it_is_marked_on_the_card_and_never_approved_by_itself(world, episode):
    assert second_check.needed(episode.payload) and second_check.state(episode.payload, episode.folder) == "missing"
    said = claude_first.card_line(episode.payload["llm_models"])
    assert "Second check still missing" in said
    assert episode.owner._auto_approve_allowed("r1", episode.payload, True) is False
    for models in ({"writer": [OPUS], "second_check": [CHECKER]}, {"writer": [WRITER], "second_check": [CHECKER]}):
        assert "missing" not in claude_first.card_line({**models, "order": "claude-first"})
        assert not second_check.needed({"llm_models": {**models, "order": "claude-first"}})
    world.gemini = lambda model: YES
    episode.sweep()
    now = second_check.card_note(said, episode.payload, episode.folder)
    assert "missing" not in now and f"made up since by {CHECKER}: it passed" in now


def test_a_part_only_claude_checked_keeps_it_missing(world, episode):
    """The review of an edit names everybody who checked a part: Gemini's look at one sentence hides nobody's rest."""
    for model in (f"{FABLE} + {CHECKER}", f"{CHECKER} + {FABLE}", f"no checker ran (the earlier review's: {FABLE})"):
        episode.payload["fact_review"]["check"]["evidence"]["model"] = model
        assert second_check.needed(episode.payload), model
    episode.payload["fact_review"]["check"]["evidence"]["model"] = CHECKER
    assert not second_check.needed(episode.payload)


@pytest.mark.parametrize("before", ["missing", "failed"])
def test_an_edit_of_such_a_copy_is_checked_whole(world, episode, monkeypatch, before):
    if before == "failed":
        world.gemini = lambda model: NO
        episode.sweep()
        assert second_check.state(episode.payload, episode.folder) == "failed"
    monkeypatch.setattr("src.fact_evidence.checked_fact_review", lambda payload: (True, ""))
    monkeypatch.setattr(trace_check, "edit_scope", lambda *a: pytest.fail("only the edited sentences would be checked"))
    assert main._edit_review(episode.payload, {**episode.payload, "caption": "New."}, episode.folder) == (None, None)


def test_nothing_posts_before_another_provider_checked_it_and_the_sweep_makes_it_up(world, episode):
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    with pytest.raises(RecheckUnavailable, match="still missing"):
        episode.owner._ask_second_check(episode.run())
    assert world.sent == []                                     # Claude is not asked again for it
    with pytest.raises(RecheckUnavailable):
        episode.owner._need_second_check(episode.run())
    episode.owner._need_second_check(episode.run(), posting=False)   # booked it may be
    world.gemini = lambda model: YES
    world.db.set_setting(claude_first.SWITCH, "off")            # switched off since: the order stays
    assert episode.sweep() == []                                # its wait is not over
    episode.due()
    assert episode.sweep() == ["r1"] and "made up" in episode.said[0]
    world.gemini_asked.clear()
    episode.owner._ask_second_check(episode.run())              # kept: not asked twice
    assert world.gemini_asked == [] and episode.sweep() == [] and len(episode.said) == 1


def _slot(world, episode, minutes, run_id="r1"):
    due = datetime.now(UTC) + timedelta(minutes=minutes)
    world.db.add_scheduled_post(run_id, "reel", due.isoformat(), [], status="pending")

    def pass_():
        episode.owner._ask_for_slots(datetime.now(UTC))
        if (asking := episode.owner._asking_for_slots) is not None:
            asking.join(30)
    return pass_


def test_before_a_slot_it_is_asked_whatever_its_wait_and_at_most_every_ten_minutes(world, episode):
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    world.db.set_setting(second_check.KEPT + "r1", json.dumps({"tries": 7, "next_at": time.time() + 20_000}))
    pass_ = _slot(world, episode, 8)
    pass_()
    asked = len(world.gemini_asked)
    pass_()
    assert asked and len(world.gemini_asked) == asked   # a minute later: not again
    kept = second_check._waiting(world.db, "r1")
    world.db.set_setting(second_check.KEPT + "r1", json.dumps({**kept, "asked_at": time.time() - 601}))
    world.gemini = lambda model: YES
    pass_()
    assert second_check.state(episode.payload, episode.folder) == "passed" and "made up" in episode.said[0]
    episode.owner._need_second_check(episode.run())     # and the slot finds it


def test_a_slot_that_is_far_off_asks_nobody(world, episode):
    _slot(world, episode, 30)()
    assert world.gemini_asked == [] and episode.owner._asking_for_slots is None


def test_the_posting_pass_asks_before_its_lock_and_never_waits_for_the_answer(world, episode, monkeypatch):
    import threading
    from src.publication_lock import exclusive
    answer, free = threading.Event(), []

    def slow(model):
        with exclusive(world.db.db_path, main.SCHEDULED_POSTING_LOCK) as mine:
            free.append(mine)
        answer.wait(20)
        return YES
    world.gemini = slow
    monkeypatch.setattr(main.PipelineCoordinator, "_post_due", lambda self, now=None: free.append("passed"))
    _slot(world, episode, 0)
    started = time.monotonic()
    episode.owner.post_due()
    assert time.monotonic() - started < 5 and "passed" in free
    answer.set()
    episode.owner._asking_for_slots.join(30)
    assert True in free and second_check.state(episode.payload, episode.folder) == "passed"


def test_the_whole_check_has_one_limit_however_many_requests_it_makes(world, episode, monkeypatch):
    """Free key, billed key, its second try: each may take a minute, and none begins that could end after the limit."""
    clock = [0.0]
    monkeypatch.setattr(trace_check.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(free_llm.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(config, "GEMINI_API_KEY", "billed-key")
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 5.0)
    limits = []

    def request(*a, **k):
        limits.append(k.get("timeout"))
        clock[0] += 60.0
        raise gemini.RequestTimedOut("slow")
    monkeypatch.setattr(gemini, "structured", request)
    with pytest.raises(second_check.StillMissing):
        episode.owner._ask_second_check(episode.run())
    assert limits and set(limits) == {trace_check.ONE_REQUEST} and clock[0] <= second_check.AT_A_POST


def test_posting_for_real_asks_first_never_raises_and_leaves_nothing_half_done(world, episode, monkeypatch):
    world.db.update_run("r1", "simulated")
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {})
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main.PipelineCoordinator, "schedule_run",
                        lambda self, run_id, **k: {"scheduled_for": datetime.now(UTC).isoformat()})
    sent = []
    monkeypatch.setattr(main.PipelineCoordinator, "publish_run",
                        lambda self, *a, **k: sent.append(a) or {"status": "x"})

    def marked() -> str:
        return world.db.get_setting(main.PROMOTED_PREFIX + "r1") or ""
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    assert "still missing" in episode.owner.promote_run("r1", now=True) and sent == [] and marked() == ""
    assert "is booked" in episode.owner.promote_run("r1") and marked()   # its slot may still find the check made
    world.db.set_setting(main.PROMOTED_PREFIX + "r1", "")
    world.gemini = lambda model: NO
    for now in (True, False):
        assert "did not pass" in episode.owner.promote_run("r1", now=now) and sent == [] and marked() == ""

    def breaks(self, *a, **k):
        raise second_check.StillMissing("held")
    monkeypatch.setattr(main.PipelineCoordinator, "publish_run", breaks)
    monkeypatch.setattr(main.PipelineCoordinator, "_ask_second_check", lambda self, run: None)
    assert "Not posted: held" in episode.owner.promote_run("r1", now=True) and marked() == ""


@pytest.mark.parametrize("error", [RuntimeError("the receipt broke"), ValueError("the receipt broke")])
@pytest.mark.parametrize("stands", ["published", "scheduled", "half booked", "publish_unknown", "simulated"])
def test_a_later_step_that_fails_never_unsays_what_is_out_or_booked(world, episode, monkeypatch, error, stands):
    world.db.update_run("r1", "simulated")
    monkeypatch.setattr("src.release.require_release", lambda *a, **k: {})
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main.PipelineCoordinator, "_ask_second_check", lambda self, run: None)
    monkeypatch.setattr(main.PipelineCoordinator, "_book_followers", lambda self, *a, **k: ["🖼 Carousel: Tuesday"])

    def breaks(self, run_id, *a, **k):
        if stands in ("scheduled", "half booked"):
            self.db.add_scheduled_post(run_id, "reel", datetime.now(UTC).isoformat(), [], status="pending")
        if stands != "half booked":
            self.db.update_run(run_id, stands)
        raise error
    monkeypatch.setattr(main.PipelineCoordinator, "publish_run", breaks)
    monkeypatch.setattr(main.PipelineCoordinator, "schedule_run", breaks)
    said = episode.owner.promote_run("r1", now=stands not in ("scheduled", "half booked"))
    marked = bool(world.db.get_setting(main.PROMOTED_PREFIX + "r1"))
    assert marked == (stands != "simulated") and ("Not posted" in said) == (stands == "simulated")
    assert "the receipt broke" in said or isinstance(error, RuntimeError)
    assert {"published": "The Reel is out. A later step failed", "simulated": "Not posted",
            "publish_unknown": "Outcome unknown"}.get(stands, "is booked for real posting. A later step failed") in said
    assert ("Carousel: Tuesday" in said) == (stands == "published")   # its followers are booked all the same


def test_a_rehearsal_says_the_check_is_missing_and_asks_nobody(world, episode):
    from src import rehearsal
    seen = SimpleNamespace(note="")

    class Base:
        _need_second_check = main.PipelineCoordinator._need_second_check
        _second_check_of = main.PipelineCoordinator._second_check_of
    source = Path(rehearsal.__file__).read_text(encoding="utf-8")
    body = source[source.index("        def _need_second_check"):source.index("        def _timed_upload")]
    scope = {"Any": object, "__package__": "src", "__name__": "src.rehearsal"}
    exec("class StandIn(Base):\n" + "\n".join(line[4:] for line in body.split("\n")), {**scope, "Base": Base}, scope)
    twin = scope["StandIn"]()
    twin.db = world.db
    twin._need_second_check(episode.run())
    assert "still missing" in twin.note and world.gemini_asked == [] and seen.note == ""
    world.gemini = lambda model: NO
    episode.sweep()
    with pytest.raises(ReleaseBlocked):
        twin._need_second_check(episode.run())


def test_the_wait_doubles_to_six_hours_and_your_own_tap_does_not_wait(world, episode):
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    waits = []
    for _ in range(9):
        with pytest.raises(second_check.StillMissing):
            episode.owner._ask_second_check(episode.run())
        waits.append(round((second_check._waiting(world.db, "r1")["next_at"] - time.time()) / 60))
    assert waits == [5, 10, 20, 40, 80, 160, 320, 360, 360]


def test_a_no_is_final_said_once_not_booked_and_never_asked_again(world, episode):
    world.gemini = lambda model: NO
    assert episode.sweep() == ["r1"] and "did not pass" in episode.said[0] and "new version" in episode.said[0]
    for posting in (True, False):
        with pytest.raises(ReleaseBlocked) as e:
            episode.owner._need_second_check(episode.run(), posting)
        assert main.PipelineCoordinator._refused_for_good(e.value)   # an Approve of it is settled, not tried for ever
    assert episode.sweep() == [] and len(world.gemini_asked) == 1 and len(episode.said) == 1


def test_an_approve_that_posts_at_once_waits_for_the_check_instead_of_failing_every_two_minutes(world, episode):
    from src.telegram_state import initialize
    initialize(world.db)
    world.db.update_run("r1", "pending_approval", content_format=config.LONG_RUN)
    with world.db._conn() as conn:
        columns = [r[1] for r in conn.execute("PRAGMA table_info(approvals)")]
        row = {"run_id": "r1", "topic_id": "t", "decision": "approved", "created_at": "2026-12-28T00:00:00+00:00"}
        row = {k: v for k, v in row.items() if k in columns}
        conn.execute(f"INSERT INTO approvals ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                     tuple(row.values()))
    followed = []

    def sweep():
        main.resume_reviews(episode.owner, lambda run_id, resend: followed.append(run_id), set(), decided_only=True)
        return followed
    assert sweep() == []
    world.gemini = lambda model: NO
    episode.sweep()
    assert sweep() == ["r1"]   # there is an answer now: the Approve is acted on, and refused for good


def test_the_sweep_goes_on_after_one_runs_own_fault_and_stops_when_nobody_answers(world, episode, monkeypatch):
    episode.make("r2", words="The tunnel is 86 m deep.")
    episode.make("r3", status="published")
    monkeypatch.setattr(fact_evidence, "recheck_sheet", lambda payload: (
        None if "85" in payload["narration_script"] else episode.folder.parent / "sheet.json"))
    world.gemini = lambda model: YES
    assert episode.sweep() == ["r2"]   # r1's sheet is gone; r3 has posted
    monkeypatch.setattr(fact_evidence, "recheck_sheet", lambda payload: episode.folder.parent / "sheet.json")
    episode.make("r4", words="The tunnel is 87 m deep.")
    episode.due()
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    world.gemini_asked.clear()
    assert episode.sweep() == [] and second_check._waiting(world.db, "r4") == {}   # one was asked, the rest left


def test_the_sweep_leaves_the_checkers_to_a_video_and_is_one_process_at_a_time(world, episode, monkeypatch):
    from src.publication_lock import publication_lock
    world.gemini = lambda model: YES
    monkeypatch.setattr(PipelineDatabase, "get_active_progress", lambda self: {"run_id": "x"})
    assert episode.sweep() == []
    monkeypatch.setattr(PipelineDatabase, "get_active_progress", lambda self: None)
    with publication_lock(world.db.db_path, "second-checks"):
        assert episode.sweep() == []
    with publication_lock(world.db.db_path, "second-check:r1"), pytest.raises(second_check.StillMissing, match="now"):
        episode.owner._ask_second_check(episode.run())
    assert world.gemini_asked == [] and episode.sweep() == ["r1"]


def test_without_the_signing_key_nothing_is_paid_for_and_it_is_said(world, episode, monkeypatch):
    monkeypatch.setattr(config, "FACT_RECORD_KEY", "")
    world.gemini = lambda model: pytest.fail("asked")
    assert episode.sweep() == []
    with pytest.raises(second_check.StillMissing, match="FACT_RECORD_KEY is missing"):
        episode.owner._ask_second_check(episode.run())


def test_a_check_for_other_words_or_a_forged_one_counts_for_nothing(world, episode):
    world.gemini = lambda model: YES
    episode.sweep()
    other = {**episode.payload, "narration_script": "The tunnel is 90 m deep."}
    assert second_check.state(other, episode.folder) == "missing"
    path = episode.folder / second_check.FILE
    path.write_text(path.read_text(encoding="utf-8").replace("supported", "supportet"), encoding="utf-8")
    assert second_check.state(episode.payload, episode.folder) == "missing"


def test_what_was_made_without_claude_first_is_left_as_it_was(world, episode):
    del episode.payload["llm_models"]["order"]
    world.db.update_run("r1", "scheduled", script_payload=episode.payload)
    world.gemini = lambda model: pytest.fail("asked")
    episode.owner._ask_second_check(episode.run())
    assert episode.sweep() == []


@pytest.fixture(params=["settings", "switch"])
def keyless(world, monkeypatch, request):
    """Claude first chosen in the settings or by the switch, and nothing to sign a check with."""
    if request.param == "settings":
        monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude-first")
        with world.db._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (claude_first.SWITCH,))
    assert claude_first.on()
    monkeypatch.setattr(config, "FACT_RECORD_KEY", "")
    return world


def test_without_the_signing_key_bot_and_daemon_start_and_the_daemon_posts_what_is_booked(
        keyless, monkeypatch, caplog):
    import apscheduler.schedulers.blocking as blocking

    from src.bot_identity import DEVELOPMENT_BOT_ID
    db, due = keyless.db, datetime.now(UTC) - timedelta(minutes=1)
    posted, notices, jobs = [], [], {}
    for name, value in {"ENV_FILE_IGNORED": False, "RELIC_ENVIRONMENT": "development",
                        "TELEGRAM_BOT_TOKEN": f"{DEVELOPMENT_BOT_ID}:x"}.items():
        monkeypatch.setattr(config, name, value)
    with db._conn() as conn:
        conn.execute("INSERT INTO topics (id, title, status) VALUES ('t', 'The Tunnel', 'in_production')")
    db.create_run("r1", "t")
    db.update_run("r1", "published")
    booked = db.add_scheduled_post("r1", "fb_text", due.isoformat(), [], status="pending",
                                   detail={"text": "The tunnel is 85 m deep.", "topic_id": "t"})

    class Scheduler:
        def __init__(self, *a, **k):
            pass

        def add_job(self, func, trigger=None, **k):
            jobs[func.__name__] = func
            return SimpleNamespace(next_run_time=None)

        def start(self):
            raise KeyboardInterrupt

    def polled(handler):
        jobs["polled"] = True
        raise KeyboardInterrupt
    coordinator = main.PipelineCoordinator(db=db, schedule_posts=True)
    coordinator.only_promoted = False
    bot = coordinator.telegram_bot
    for name, value in {"is_configured": lambda: "polled" not in jobs, "register_commands": lambda: None,
                        "poll_once": polled, "notify": lambda text, **k: notices.append((k.get("key"), text)) or True,
                        "_api": lambda *a, **k: {}, "show_dashboard": lambda *a, **k: None,
                        "warm_up": lambda: None}.items():
        monkeypatch.setattr(bot, name, value)
    monkeypatch.setattr(coordinator, "publisher", SimpleNamespace(
        publish_text=lambda run, topic, text, key, dry_run: posted.append((text, dry_run)) or {
            "status": "published"}))
    monkeypatch.setattr(blocking, "BlockingScheduler", Scheduler)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "POST_SCHEDULING", True)
    monkeypatch.setattr(main, "start_post_ticker", lambda *a, **k: None)

    def said():
        return [r for r in caplog.records if "FACT_RECORD_KEY" in r.getMessage() and r.name == main.log.name]
    assert main.main(["bot"]) == 0 and jobs["polled"] and len(said()) == 1
    assert main.main(["daemon", "--time", "07:00"]) == 0 and len(said()) == 2   # one line a start

    coordinator.post_due()
    assert posted == [("The tunnel is 85 m deep.", False)]
    assert next(p for p in db.list_scheduled_posts(("published",)) if p["id"] == booked)
    jobs["say_claude_first"]()
    jobs["say_claude_first"]()
    named = [text for key, text in notices if key == "claude-first"]
    assert len(named) == 1 and "FACT_RECORD_KEY is missing" in named[0]
    assert _ask().by == "gemini" and _ask("beat_queries", task_class="light").by == "gemini" and keyless.sent == []


def test_the_missing_key_is_said_once_until_it_changes_and_shown_on_the_screen(keyless, monkeypatch):
    lines = []
    bot = SimpleNamespace(notify=lambda text, **k: lines.append(text) or True)
    text, rows = claude_first.screen(keyless.db)
    assert "Now: <b>off</b>" in text and "FACT_RECORD_KEY" in text and "Turn it off" in rows[0][0]["text"]
    assert [claude_first.announce(keyless.db, bot) for _ in range(3)] == [1, 0, 0]
    monkeypatch.setattr(config, "FACT_RECORD_KEY", "k" * 40)
    assert claude_first.on() and claude_first.announce(keyless.db, bot) == 0
    monkeypatch.setattr(config, "FACT_RECORD_KEY", "short")
    assert not claude_first.on() and claude_first.announce(keyless.db, bot) == 1 and len(lines) == 2
    assert "Turned off" in claude_first.answer(keyless.db, "v2.claudeset", "off")[0]
    assert "FACT_RECORD_KEY" not in claude_first.screen(keyless.db)[0] and claude_first.announce(keyless.db, bot) == 0


def test_a_documentarys_run_is_compared_with_the_word_production_writes():
    """The database says deep_dive, the command line deep-dive: eight places asked for the wrong one, and one test
    wrote it itself."""
    import re
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "self.db.create_run(run_id, tid, parent_run_id=parent_run_id, content_format=config.LONG_RUN)" in source
    assert config.LONG_RUN == "deep_dive"
    asked = re.compile(r"""(?:\.get\("content_format"\)|content_format, ''\))[^\n]*?(?:==|!=|<>|=) *['"]deep-dive""")
    for path in [ROOT / "main.py", *(ROOT / "src").glob("*.py"), *(ROOT / "scripts").glob("*.py")]:
        assert not asked.search(path.read_text(encoding="utf-8")), path.name


def test_a_model_is_named_once(world):
    with llm.watch_named() as named, llm.watch_served() as served:
        with llm.watch_served() as inner:
            llm.note_served(OPUS)
        llm.pass_on(inner)
    assert named == [OPUS] and served == [OPUS]


def test_a_hold_outlives_the_longest_a_request_may_take():
    assert claude_first.HOLD_MINUTES * 60 > claude_first.HEAVY_TIMEOUT * 3
