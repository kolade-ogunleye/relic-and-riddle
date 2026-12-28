"""rc102 "Claude first" (operator, 2026-12-27): Claude answers, and when its cap is reached or it fails for any reason
Gemini takes over by itself, so nothing stops. The Anthropic SDK is real (its error classes); its client and Gemini's
one request function are stubs, so nothing calls a network. The database is the test's own."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from src import autopilot, claude_first, config, control, free_llm, gemini, llm, script_engine, trace_check
from src.db import PipelineDatabase

OPUS, SONNET, FABLE = "claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-1"
WRITER, CHECKER = "gemini-3.8-flash", "gemini-3.7-flash"
PICTURE = [{"type": "text", "text": "Which?"},
           {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "AA=="}}]


class Out(BaseModel):
    ok: bool = True
    by: str = ""


SDK = anthropic.Anthropic(api_key="sk-test-builder", max_retries=0)   # builds each error as the SDK does


def _status(status, message="error", body=None):
    reply = httpx2.Response(status, request=httpx2.Request("POST", "https://api.anthropic.invalid/v1/messages"))
    return SDK._make_status_error(message, body=body, response=reply)


def _timeout():
    return anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.invalid/v1/messages"))


def _answer(model, out=None, stop="end_turn", tokens=(1_000, 500), read=0, written=0):
    usage = SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1], cache_creation_input_tokens=written,
                            cache_read_input_tokens=read, server_tool_use=None)
    return SimpleNamespace(stop_reason=stop, parsed_output=out or Out(by="claude"), content=[], model=model,
                           _request_id="req", stop_details=None, usage=usage)


@pytest.fixture
def world(monkeypatch):
    """Claude first on with a $170 cap; `claude` decides what each request to it does, `gemini` what Gemini does."""
    db = PipelineDatabase()
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "production")
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", False)
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 0.0)
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "free-key")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY_SPARE", "")
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)
    monkeypatch.setattr(config, "FREE_TIER_HEAVY", True)
    monkeypatch.setattr(config, "FREE_LIGHT_MODEL", "")
    monkeypatch.setattr(config, "FREE_WRITER_MODEL", WRITER)
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", CHECKER)
    monkeypatch.setattr(config, "LIGHT_TASK_MODELS", [SONNET])
    monkeypatch.setattr(config, "SECOND_CHECK_MODELS", [FABLE])
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", True)
    monkeypatch.setattr(free_llm, "_free_down_until", {})
    monkeypatch.setattr(free_llm, "_free_slow_until", {})
    monkeypatch.setattr(llm, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(llm, "CLAUDE_MODEL", OPUS)
    monkeypatch.setattr(config, "CLAUDE_MODEL", OPUS)
    monkeypatch.setattr(llm, "CLAUDE_FALLBACK_MODELS", [SONNET])
    monkeypatch.setattr(config, "CLAUDE_FALLBACK_MODELS", [SONNET])
    monkeypatch.setattr(config, "CLAUDE_FIRST_WRITER", [OPUS, SONNET])   # its order: tests/test_rc102_real_client.py
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    w = SimpleNamespace(db=db, asked=[], gemini_asked=[], said=[], claude=_answer,
                        gemini=lambda model: Out(by="gemini"))

    def parse(**kw):
        w.asked.append(kw)
        got = w.claude(kw["model"])
        if isinstance(got, Exception):
            raise got
        return got

    def structured(system, prompt, schema, model="", key="", **kw):
        w.gemini_asked.append(model)
        got = w.gemini(model)
        if isinstance(got, Exception):
            raise got
        gemini._set_usage(2_000, 300)
        return got
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    monkeypatch.setattr(llm.anthropic, "Anthropic", lambda **kw: client)
    monkeypatch.setattr(gemini, "structured", structured)
    w.bot = SimpleNamespace(notify=lambda text, **kw: w.said.append(text) or True)
    w.models = lambda: [kw["model"] for kw in w.asked]
    w.put = lambda usd, model=OPUS: db.record_llm_usage(model, 0, 0, 0, usd, task="script_writing")
    db.set_setting(claude_first.SWITCH, "on")
    db.set_setting(claude_first.BRAKE, "200")   # the day's brake has tests of its own
    return w


def _write(task="script_writing", **kw):
    with llm.task(task):
        return free_llm.call("s", "p", Out, **kw)


# ------------------------------------------------------------------ off, and on
def test_off_at_install_and_nothing_asks_claude(world, monkeypatch):
    world.db.set_setting(claude_first.SWITCH, "off")
    assert _write().by == "gemini" and world.asked == []
    with world.db._conn() as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (claude_first.SWITCH,))
    assert not claude_first.on() and _write().by == "gemini" and world.asked == []   # nothing chosen: off
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude-first")                     # the starting value for on
    assert claude_first.on() and _write().by == "claude"


def test_a_change_holds_at_the_next_call_in_every_process(world):
    assert _write().by == "claude"
    PipelineDatabase().set_setting(claude_first.SWITCH, "off")   # another process: nothing is kept in memory
    assert _write().by == "gemini"


def test_the_classes_run_on_their_models_with_room_to_think_and_a_time_limit(world):
    _write(effort="high", max_tokens=16_000)
    _write("beat_queries", task_class="light", max_tokens=3_000)
    heavy, light = world.asked
    assert (heavy["model"], light["model"]) == (OPUS, SONNET)
    assert heavy["output_config"] == {"effort": "high"} and light["output_config"] == {"effort": "low"}
    assert (heavy["max_tokens"], light["max_tokens"]) == (32_000, 7_000)
    assert (heavy["timeout"], light["timeout"]) == (claude_first.HEAVY_TIMEOUT, claude_first.LIGHT_TIMEOUT)


def test_the_fixed_parts_are_cached_and_the_words_stay_the_same(world):
    system, facts = "S" * 2_500, "<verified_facts>\n" + "f" * 2_500 + "\n</verified_facts>"
    with llm.task("script_writing"):
        free_llm.call(system, facts + "\nWrite it.", Out)
    sent = world.asked[0]
    head, tail = sent["messages"][0]["content"]
    assert sent["system"][0]["cache_control"] == head["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in tail and head["text"] + tail["text"] == facts + "\nWrite it."
    assert claude_first.system_blocks("short") == "short" and claude_first.prompt_blocks("short") == "short"


# ------------------------------------------------------------------ each failure, one call at a time
FAILURES = {   # what Claude does -> (why it rests, "" for a matter of this one request)
    "credit empty": (_status(400, "Your credit balance is too low to access the Anthropic API"), "credit"),
    "billing error": (_status(402, "billing"), "credit"),
    "limit set in the Console": (_status(400, "You have reached your API usage limits: usage limit"), "limit"),
    "the organisation's own limit": (_status(400, "Your organization has reached its monthly spend limit"), "limit"),
    "the tier's spend cap": (_status(429, "limit", {"error": {"details": {
        "error_code": "enforced_spend_limit_reached"}}}), "limit"),
    "rate limited after the tries": (_status(429, "slow down"), "busy"),
    "overloaded": (_status(529, "overloaded"), "outage"),
    "server error": (_status(500, "api_error"), "outage"),
    "gateway timeout": (_status(504, "timeout_error"), "outage"),
    "no answer in time": (_timeout(), "outage"),
    "key refused": (_status(401, "invalid x-api-key"), "key"),
    "request refused": (_status(400, "messages: something"), ""),
    "too large": (_status(413, "request_too_large"), ""),
    "unreadable twice": (ValueError("no JSON"), ""),
}


@pytest.mark.parametrize("name", FAILURES)
def test_gemini_takes_the_call_whatever_claude_failed_at(world, name):
    error, cause = FAILURES[name]
    world.claude = lambda model: error
    assert _write().by == "gemini"
    assert claude_first.resting() == cause
    before = len(world.asked)
    assert _write().by == "gemini"
    assert (len(world.asked) == before) == bool(cause)   # nobody waits for a Claude that is out; else it is asked again


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_an_answer_claude_declined_or_did_not_finish_is_geminis(world, stop):
    world.claude = lambda model: _answer(model, stop=stop)
    assert _write().by == "gemini" and claude_first.resting() == ""
    assert claude_first.spent() > 0   # it was billed all the same


def test_a_request_that_waited_its_whole_time_is_not_sent_again(world):
    world.claude = lambda model: _timeout()
    assert _write().by == "gemini" and world.models() == [OPUS]


def test_a_checkers_no_is_an_answer(world):
    world.claude = lambda model: _answer(model, Out(ok=False, by="claude"))
    got = _write("trace_check", role="checker")
    assert (got.ok, got.by) == (False, "claude") and world.gemini_asked == []


def test_each_writer_is_asked_once_even_when_gemini_fails_too(world):
    world.claude = lambda model: _status(400, "messages: something")
    world.gemini = lambda model: gemini.GeminiError("bad request")
    with pytest.raises(llm.LLMError):
        _write()
    assert world.models() == [OPUS, SONNET]


# ------------------------------------------------------------------ out, back, and what is said
def test_claude_is_tried_again_by_itself_and_each_matter_is_said_once(world):
    world.claude = lambda model: _status(529, "overloaded")
    for _ in range(3):
        _write()
    claude_first.announce(world.db, world.bot)
    claude_first.announce(world.db, world.bot)
    assert len(world.said) == 1 and "Claude does not answer" in world.said[0]
    world.claude = _answer
    assert _write().by == "gemini"   # it still rests
    _over(world)
    assert _write().by == "claude" and claude_first.resting() == ""
    claude_first.announce(world.db, world.bot)
    assert len(world.said) == 2 and "Claude is back" in world.said[1]
    world.claude = lambda model: _status(529, "overloaded")   # soon after: the same matter, not said again
    _write()
    _over(world)
    world.claude = _answer
    _write()
    assert claude_first.announce(world.db, world.bot) == 0


def _over(world):
    with claude_first._changing(world.db) as (state, _):
        state["heavy"]["until"] = ""


def test_an_answer_from_before_the_outage_does_not_end_it(world):
    world.claude = lambda model: _status(529, "overloaded")
    _write()
    claude_first.note_success(0.0)
    assert claude_first.resting() == "outage"


def test_a_credit_that_has_not_come_yet_is_an_ordinary_hand_over(world):
    from src import provider_status
    now = datetime.now(UTC)
    world.db.set_setting(claude_first.DAY, str(now.day))   # the cycle began today
    world.claude = lambda model: _status(400, "Your credit balance is too low to access the Anthropic API")
    assert _write().by == "gemini"
    claude_first.announce(world.db, world.bot)
    assert "credit is not there yet" in world.said[0] and "empty" not in world.said[0]
    assert provider_status.dashboard_lines() == []   # nothing under Needs you
    assert claude_first.resting(world.db, now + timedelta(hours=2)) == ""   # asked again by itself


def test_the_screen_suggests_the_day_the_credit_is_renewed(world, monkeypatch):
    monkeypatch.setattr(config, "CLAUDE_CREDIT_DAY", 3)
    assert "v2.claudeset:day 3" in str(claude_first.screen(world.db)[1][1]) and claude_first.cycle_day() == 1
    assert "as your credit" not in str(claude_first.answer(world.db, "v2.claudeset", "day 3")[1])


def test_a_credit_empty_before_the_cap_says_so(world):
    now = datetime.now(UTC)   # ten days into the cycle
    world.db.set_setting(claude_first.DAY, str((now - timedelta(days=10)).day))
    world.put(41.20)
    world.claude = lambda model: _status(400, "Your credit balance is too low to access the Anthropic API")
    _write()
    claude_first.announce(world.db, world.bot)
    assert "credit is empty before your cap: $41.20 of $170" in world.said[0]


def test_a_line_the_bot_did_not_send_waits(world):
    world.claude = lambda model: _status(529, "overloaded")
    _write()
    assert claude_first.announce(world.db, SimpleNamespace(notify=lambda *a, **k: False)) == 0
    assert claude_first.announce(world.db, world.bot) == 1 and claude_first.announce(world.db, world.bot) == 0


def test_a_request_that_might_not_fit_goes_to_gemini_and_claude_goes_on(world):
    world.put(168.8)   # $1.20 are left: a large request may cost more, a small one does not
    assert _write().by == "gemini" and claude_first.resting() == "" and world.asked == []
    with claude_first._changing(world.db) as (_, lines):
        assert lines == []   # nothing to say: the cap is not used up


def test_a_ledger_that_cannot_be_read_is_geminis_call_not_the_runs_end(world, monkeypatch):
    import sqlite3

    def locked(*a, **k):
        raise sqlite3.OperationalError("locked")
    monkeypatch.setattr(claude_first, "spent", locked)
    assert _write("beat_queries", task_class="light").by == "gemini"
    monkeypatch.setattr(claude_first, "hold", locked)
    assert _write().by == "gemini" and world.asked == []


def test_a_line_that_could_not_be_sent_waits(world):
    world.claude = lambda model: _status(529, "overloaded")
    _write()

    def fails(*a, **k):
        raise OSError("offline")
    with pytest.raises(OSError):
        claude_first.announce(world.db, SimpleNamespace(notify=fails))
    assert claude_first.announce(world.db, world.bot) == 1


# ------------------------------------------------------------------ the cap
def test_the_real_cost_is_counted_and_no_hold_is_left(world):
    world.claude = lambda model: _answer(model, tokens=(1_000, 2_000), read=10_000, written=4_000)
    _write()
    assert claude_first.spent() == pytest.approx((1_000 * 4 + 4_000 * 5 + 10_000 * 0.2 + 2_000 * 20) / 1e6)
    with world.db._conn() as conn:
        assert conn.execute("SELECT input_tokens FROM llm_usage").fetchone()[0] == 15_000   # the cached ones too
        assert conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'claude_first:hold:%'").fetchone()[0] == 0


def test_a_timed_out_request_counts_as_if_it_was_billed(world):
    world.claude = lambda model: _timeout()
    _write()
    assert claude_first.spent() > 0


def test_at_the_cap_gemini_takes_over_until_the_amount_or_the_cycle_changes(world):
    world.put(169.99)
    assert _write().by == "gemini" and world.asked == []   # not even one more request
    assert claude_first.resting() == "cap"
    claude_first.announce(world.db, world.bot)
    assert "cap is used up ($169.99 of $170)" in world.said[0]
    later = claude_first.cycle(db=world.db)[1] + timedelta(hours=1)
    assert claude_first.resting(world.db, later) == ""   # the new cycle
    claude_first.answer(world.db, "v2.claudeset", "cap 180")
    assert _write().by == "claude"


def test_parallel_calls_cannot_pass_the_cap_together(world):
    world.db.set_setting(claude_first.CAP, "10")

    def one(_):
        try:
            return claude_first.hold(3.0)
        except claude_first.DoesNotFit:   # three of these requests fit, and $1 is left: the cap is not used up
            return ""
    with ThreadPoolExecutor(8) as pool:
        held = [k for k in pool.map(one, range(8)) if k]
    assert len(held) == 3
    claude_first.release(held[0])
    assert claude_first.hold(3.0)   # room again


def test_a_hold_of_a_process_that_died_ends_by_itself(world):
    world.db.set_setting(claude_first.CAP, "10")
    world.db.set_setting(claude_first.HOLD + "dead", "9.0|2020-01-01T00:00:00+00:00")
    with pytest.raises(llm.BudgetExceeded):   # it is booked, not forgotten: $9 of the $10 are gone
        claude_first.hold(5.0)
    assert claude_first.spent() == 9.0


def test_only_claudes_own_cost_counts(world):
    world.db.record_llm_usage(f"{WRITER} (paid fallback)", 0, 0, 0, 500.0, task="paid-fallback:heavy")
    assert claude_first.spent() == 0 and _write().by == "claude"


def test_the_small_tasks_stop_at_70_percent_and_the_writing_goes_on(world):
    world.put(118.0)
    assert _write("beat_queries", task_class="light").by == "claude"
    world.put(2.0)
    assert _write("beat_queries", task_class="light").by == "gemini"
    assert _write("scene_plan").by == "gemini"
    for task, how in (("script_writing", "heavy"), ("script_writing", "light"), ("trace_check", "heavy"),
                      ("fact_sheet", "heavy"), ("card_fields", "heavy")):
        assert _write(task, task_class=how).by == "claude", (task, how)


@pytest.mark.parametrize("day,now,start,end", [
    (1, "2026-12-27", "2026-12-01", "2027-01-01"), (14, "2026-12-27", "2026-12-14", "2027-01-14"),
    (28, "2026-12-27", "2026-11-28", "2026-12-28"), (31, "2027-02-28", "2027-02-28", "2027-03-31"),
    (31, "2027-02-27", "2027-01-31", "2027-02-28")])
def test_the_cycle_starts_on_the_day_you_set(world, day, now, start, end):
    world.db.set_setting(claude_first.DAY, str(day))
    got = claude_first.cycle(datetime.fromisoformat(now).replace(tzinfo=UTC, hour=5))
    assert [d.date().isoformat() for d in got] == [start, end]


def test_the_cap_starts_from_the_setting(world, monkeypatch):
    assert claude_first.cap() == 170
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 60.0)
    assert claude_first.cap() == 60
    world.db.set_setting(claude_first.CAP, "150")
    assert claude_first.cap() == 150


def test_prices_follow_the_page():
    def usage(**kw):
        return SimpleNamespace(**{"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0,
                                  "cache_read_input_tokens": 0, "server_tool_use": None, **kw})
    million = usage(cache_read_input_tokens=1_000_000)
    assert [llm.call_cost(m, million) for m in (OPUS, SONNET, FABLE, "claude-opus-5")] == pytest.approx(
        [0.20, 0.10, 0.25, 0.50])
    haiku = "claude-haiku-5-5"
    assert llm.call_cost(haiku, usage(input_tokens=100_000)) == pytest.approx(0.01)
    assert llm.call_cost(haiku, usage(input_tokens=100_001)) == pytest.approx(0.0500005)


# ------------------------------------------------------------------ pictures and free-only work
def test_every_task_with_a_limit_measured_on_gemini_keeps_gemini(world):
    for task in claude_first.THRESHOLDS_ON_GEMINI:
        assert claude_first.closed(task, "light", pictures=True), task
        with llm.task(task):
            assert free_llm.structured("s", PICTURE, Out, role="checker", task_class="light").by == "gemini"
    assert world.asked == []
    with llm.task("scene_plan"):
        assert free_llm.call("s", PICTURE, Out).by == "claude" and world.models() == [SONNET]


def test_a_look_gemini_could_not_take_goes_to_claude_only_where_that_was_allowed(world, monkeypatch):
    world.gemini = lambda model: gemini.GeminiError("bad request")
    with llm.task("image_review"), pytest.raises(llm.LLMError):
        free_llm.call("s", PICTURE, Out, task_class="light")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    with llm.task("image_review"):
        assert free_llm.call("s", PICTURE, Out, task_class="light").by == "claude"


def test_work_that_may_only_be_free_never_asks_claude(world):
    with free_llm.free_only():
        assert _write().by == "gemini"
    assert world.asked == []


def test_a_free_calls_tokens_are_kept_at_no_cost(world):
    world.db.set_setting(claude_first.SWITCH, "off")
    _write("beat_queries", task_class="light")
    with world.db._conn() as conn:
        row = tuple(conn.execute("SELECT model, input_tokens, output_tokens, cost_usd, task, stage FROM llm_usage"
                                 ).fetchone())
    assert row == (f"{WRITER} (free tier)", 2_000, 300, 0.0, "free:light", "writer")


# ------------------------------------------------------------------ the writer is never the only checker
SHEET = {"facts": [{"id": "F1", "statement": "The tunnel is 85 m deep.", "disputed": False, "evidence": [
    {"url": "https://en.wikipedia.org/wiki/Derinkuyu", "quote": "It is 85 m deep.", "title": "D"}]}], "sources": []}
SUPPORTED = trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
    claim="The tunnel is 85 m deep.", verdict="supported", quote_ids=[1], note="Q1")])


def _second(world, writer):
    payload = {"narration_script": "The tunnel is 85 m deep.", "llm_models": {"writer": writer}}
    with llm.watch_served() as by:
        status, *_ = trace_check.evidence_check(payload, SHEET)
    return status, by


def test_what_claude_wrote_gemini_checks(world):
    world.gemini = lambda model: SUPPORTED
    assert _second(world, [OPUS]) == ("pass", [CHECKER]) and world.asked == []


def test_what_claude_wrote_no_claude_checks_unless_the_check_is_marked_missing(world):
    world.gemini = lambda model: gemini.QuotaExhausted("429")
    world.claude = lambda model: _answer(model, SUPPORTED)
    with pytest.raises(llm.ProviderUnavailable):
        _second(world, [OPUS, SONNET])
    with trace_check.may_be_missing():
        assert _second(world, [OPUS, SONNET]) == ("pass", [FABLE])


def test_what_gemini_wrote_another_gemini_model_checks(world, monkeypatch):
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "gemini-3.6-flash")
    world.gemini = lambda model: SUPPORTED
    assert _second(world, [WRITER]) == ("pass", ["gemini-3.6-flash"])


def test_where_the_gemini_checker_is_the_writer_under_another_name_claude_is_asked_first(world):
    """Google answers gemini-3.7-flash with gemini-3.8-flash since 8 October 2026 (llm.ROUTED_TO)."""
    world.gemini = lambda model: SUPPORTED
    world.claude = lambda model: _answer(model, SUPPORTED)
    assert _second(world, [WRITER]) == ("pass", [FABLE]) and world.gemini_asked == []
    world.claude = lambda model: _status(529, "overloaded")   # nobody else: it stands, and the card says whose it is
    assert _second(world, [WRITER]) == ("pass", [CHECKER])


def test_what_the_gemini_checker_wrote_claude_checks(world):
    world.gemini = lambda model: SUPPORTED
    world.claude = lambda model: _answer(model, SUPPORTED)
    assert _second(world, [CHECKER]) == ("pass", [FABLE]) and world.gemini_asked == []


def test_the_record_names_the_model_that_wrote_after_a_fallback(world):
    def record():
        payload = {"origin": script_engine.writer_origin()}
        with llm.watch_named() as named, llm.watch_served() as wrote:
            _write()
        script_engine._record_writer(payload, wrote, [])
        script_engine._record_named(payload, named, "", None)
        return payload["llm_models"]
    assert record() == {"writer": [OPUS], "order": "claude-first"}
    world.claude = lambda model: _status(529, "overloaded")
    models = record()
    assert models["writer"] == [WRITER] and llm.independent_models([OPUS], {"llm_models": models}) == [OPUS]
    assert script_engine.models_note({**models, "second_check": [CHECKER]}) == (
        f"🧠 Models: written by {WRITER}; checked by {CHECKER} (Gemini stood in for Claude)"
        + claude_first.CHECKED_ITSELF)
    from src.telegram_bot import origin_label
    assert origin_label("gemini-free", models) == f"{WRITER} (free tier)"


def test_the_card_says_who_wrote_and_who_checked():
    said = claude_first.card_line({"writer": [OPUS], "first_check": [OPUS], "second_check": [CHECKER]})
    assert said == f"🧠 Models: written by {OPUS}; checked by {OPUS} and {CHECKER}"


def test_the_other_writer_is_the_one_that_has_not_written(world):
    ask, name = script_engine._other_writer([OPUS])
    with llm.task("script_writing"):
        assert name == WRITER and ask("s", "p", Out).by == "gemini" and world.asked == []
    assert script_engine._other_writer([WRITER])[1] == OPUS
    assert script_engine._other_writer([OPUS, WRITER])[0] is None


# ------------------------------------------------------------------ the rest of the bot
def test_the_screen_turns_it_on_and_off_and_sets_the_cap_and_the_day(world, monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    world.db.set_setting(claude_first.SWITCH, "off")
    handler = control.make_command_handler(world.db, lambda: None, lambda *a: "")
    assert "v2.claude:" in str(handler("cstat", "")[1])
    assert "Now: <b>off</b>" in handler("v2.claude", "")[0]
    text, buttons = handler("v2.claudeask", "")
    assert "at most $170" in text and "$200 a day" in text
    assert not claude_first.on()   # the question alone changes nothing
    assert buttons[0][0]["callback_data"] == "v2.claudeon:"
    assert "Turned on" in handler("v2.claudeon", "")[0] and claude_first.on()
    from src.telegram_commands import normalise_command
    assert normalise_command("claude", "") == ("v2.claude", "")
    for typed in ("cap 155", "day 14", "brake 200"):
        handler(*normalise_command("claude", typed))
    assert claude_first.cap() == 155 and claude_first.cycle_day() == 14
    for wrong in ("cap 0", "cap 9999", "cap x", "day 32", "day"):
        assert "Not changed" in handler("v2.claudeset", wrong)[0]
    assert claude_first.cap() == 155 and claude_first.cycle_day() == 14
    assert "Turned off" in handler("v2.claudeset", "off")[0] and not claude_first.on()
    said = [r["payload"] for r in world.db.list_audit_logs() if r["action"] == "setting"]
    assert said[::-1] == ["Claude first: on", "Claude first: cap $155", "Claude first: cycle from day 14",
                          "Claude first: at most $200 a day",
                          "Claude first: off"]


def test_it_is_not_turned_on_without_a_key_or_without_gemini(world, monkeypatch):
    world.db.set_setting(claude_first.SWITCH, "off")
    monkeypatch.setattr(config, "FACT_RECORD_KEY", "")
    assert "FACT_RECORD_KEY" in claude_first.answer(world.db, "v2.claudeon", "")[0] and not claude_first.on()
    monkeypatch.setattr(config, "GEMINI_API_KEY", "billed-key")   # the billed key alone writes nothing here
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "")
    assert "nothing could take over" in claude_first.answer(world.db, "v2.claudeon", "")[0]
    monkeypatch.setattr(llm, "ANTHROPIC_API_KEY", "")
    assert "no Claude key" in claude_first.answer(world.db, "v2.claudeon", "")[0] and not claude_first.on()


def test_the_screen_shows_spent_left_and_the_projected_end(world):
    now = datetime(2027, 1, 11, tzinfo=UTC)
    with world.db._conn() as conn:
        conn.execute("INSERT INTO llm_usage (model, input_tokens, output_tokens, web_searches, cost_usd, created_at) "
                     "VALUES (?, 0, 0, 0, 100, '2027-01-05T00:00:00+00:00')", (OPUS,))
    text, _ = claude_first.screen(world.db, now=now)
    assert "$100.00 of $170 spent, $70.00 left" in text and "about $310 by its end" in text
    assert "reached on 18 Jan" in text and "Cycle: 1 Jan to 1 Feb" in text


def test_the_day_that_works_by_itself_is_not_stopped_by_the_credit(world, monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    now = datetime.now(UTC)
    world.put(50.0)
    assert "today's limit" not in autopilot.money(world.db, now, lambda: {})
    assert autopilot.uncapped(world.db) == ""
    world.db.set_setting(claude_first.SWITCH, "off")
    assert "no monthly limit" in autopilot.money(world.db, now, lambda: {})


def test_the_policy_search_goes_to_gemini_too(world, monkeypatch):
    from src import policy_watch
    from src.models import PolicyDigest
    monkeypatch.setattr(policy_watch, "research", lambda *a, **k: (_ for _ in ()).throw(
        llm.CreditExhausted("Anthropic credit balance is too low")))
    monkeypatch.setattr(gemini, "research", lambda *a, **k: ("nothing new", []))
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 5.0)
    world.gemini = lambda model: PolicyDigest(changes=[])
    assert policy_watch.check(world.db) == [] and claude_first.resting() == "credit"
