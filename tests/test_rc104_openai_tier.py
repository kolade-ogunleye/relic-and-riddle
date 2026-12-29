"""rc104 (operator, 2026-12-29): OpenAI second in line behind Claude for text, with Claude's kind of spending control,
and the measurements that must pass before anything of it is switched on.

The order (Claude, OpenAI, free Gemini, billed Gemini) holds only while OpenAI is on; an OpenAI failure moves the call
on to Gemini and starts a rest; the cap of the month and the brake of the day are held before a request is sent; a
model without a price is never asked; a picture, a task whose limits were set on Gemini's answers and a web-search
task never go to OpenAI. The OpenAI SDK is real and its client a stub (tests/test_rc_openai_2026_12_08.py's), so
nothing calls a network or a model."""
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import openai
import pytest

from src import claude_compare as compare
from src import claude_first, config, control, free_llm, llm, openai_eval, openai_llm, openai_tier, telegram_ui
from src import telegram_commands as tc
from src.operator_jobs import Refusal
from tests.test_rc_openai_2026_12_08 import (
    CLAUDE_FAILURES,
    GEMINI_FAILURES,
    FakeOpenAI,
    Out,
    _response,
    _status_error,
    _timeout,
    _usage,
)
from tests.test_rc_openai_2026_12_08 import tiers as tiers_fixture  # noqa: F401 - a fixture, asked for by name below

tiers = tiers_fixture

ROOT = Path(__file__).resolve().parent.parent
IMAGE = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}


@pytest.fixture
def second(tiers, monkeypatch):
    """Claude first on, and Claude out for every call (`state.claude_out`); Gemini answers unless told to fail."""
    state = tiers
    state.claude_out, state.gemini_asked = True, []
    monkeypatch.setattr(claude_first, "on", lambda db=None: True)

    def ask(*a, **k):
        if state.claude_out:   # as the real one: asked, failed, and out
            claude_first._call.get()["asked"] = True
            claude_first._note_out()
        return None
    monkeypatch.setattr(claude_first, "ask", ask)
    monkeypatch.setattr(claude_first, "stands_in", lambda: False)   # nor does it take a call Gemini failed

    def gemini(system, prompt, schema, **k):
        state.gemini_asked.append(k)
        return schema(ok=False, note="gemini")
    monkeypatch.setattr(free_llm, "structured", gemini)
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.3-astra")
    return state


# ------------------------------------------------------------------ the order
def test_with_claude_out_openai_answers_a_text_call_before_gemini(second):
    with llm.task("script_writing"), llm.watch_served() as served:
        assert free_llm.call("s", "p", Out).ok
    assert len(second.openai.asked) == 1 and second.gemini_asked == []
    assert served == ["gpt-6.3-astra"] and second.openai.asked[0]["timeout"] == openai_tier.HEAVY_TIMEOUT


def test_the_real_claude_first_path_hands_an_overloaded_claude_to_openai(tiers, monkeypatch):
    """No stub of claude_first.ask: Claude first forced on, Claude's own call fails as overloaded, OpenAI answers."""
    state = tiers.use(claude_error=CLAUDE_FAILURES["overloaded"],
                      gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    with claude_first.forced(True), llm.task("script_writing"):
        assert free_llm.call("s", "p", Out).ok
    assert state.claude_asked and len(state.openai.asked) == 1      # each Claude writer in turn, then OpenAI once


def test_a_call_that_is_geminis_by_choice_is_not_openais(second):
    """Not Claude's task, or the part of the cap kept for writing: Claude was not out, so Gemini takes it."""
    second.claude_out = False
    assert free_llm.call("s", "p", Out).note == "gemini"
    assert second.openai.asked == [] and len(second.gemini_asked) == 1


def test_the_new_order_needs_openai_switched_on(second, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)
    assert free_llm.call("s", "p", Out).note == "gemini" and second.openai.asked == []
    monkeypatch.setattr(config, "OPENAI_FALLBACK", True)
    openai_tier.answer(second.db, "v2.openaiset", "off")
    assert free_llm.call("s", "p", Out).note == "gemini" and second.openai.asked == []
    openai_tier.answer(second.db, "v2.openaiset", "on")
    assert free_llm.call("s", "p", Out).ok and len(second.openai.asked) == 1


def test_the_shipped_default_is_off_and_names_a_listed_model():
    source = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    assert re.search(r'^OPENAI_FALLBACK = os\.getenv\("OPENAI_FALLBACK", "false"\)', source, re.M)
    assert re.search(r'^OPENAI_MODEL = \(os\.getenv\("OPENAI_MODEL"\) or "gpt-6\.3-astra"\)', source, re.M)
    names = dict(re.findall(r'^(OPENAI_\w*MODEL) = \(os\.getenv\("\w+"\) or "([^"]+)"\)', source, re.M))
    assert set(names) == {"OPENAI_MODEL", "OPENAI_MID_MODEL", "OPENAI_LIGHT_MODEL"}
    assert set(names.values()) <= set(openai_llm.PRICES)


# ------------------------------------------------------------------ fall-through, and the rest
@pytest.mark.parametrize("failure, cause", [
    (_timeout(), "outage"), (_status_error(openai.InternalServerError, 503), "outage"),
    (_status_error(openai.RateLimitError, 429), "busy"),
    (_status_error(openai.RateLimitError, 429, code="credit_balance_exhausted"), "credit"),
    (_status_error(openai.RateLimitError, 429, code="project_spend_limit_exceeded"), "limit"),
    (_status_error(openai.AuthenticationError, 401), "key")])
def test_an_openai_failure_falls_through_to_gemini_and_starts_a_rest(second, failure, cause):
    state = second.use(openai_fake=FakeOpenAI(fail=failure))
    assert free_llm.call("s", "p", Out).note == "gemini"          # the run goes on
    assert len(state.openai.asked) == 1 and len(state.gemini_asked) == 1
    assert openai_tier.resting(openai_tier.HEAVY, state.db) == cause
    assert free_llm.call("s", "p", Out).note == "gemini"          # nobody waits for it again
    assert len(state.openai.asked) == 1
    last = json.loads(state.db.get_setting(openai_tier.STATE))["last"]
    assert last["cause"] == cause and config.OPENAI_API_KEY not in last["words"]


def test_openai_is_asked_once_in_a_call_never_again_behind_gemini(second, monkeypatch):
    state = second.use(openai_fake=FakeOpenAI(fail=_timeout()), gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    with pytest.raises(free_llm.GeminiQuotaOutage):
        free_llm.call("s", "p", Out)
    assert len(state.openai.asked) == 1


def test_a_rest_grows_and_ends_with_an_answer(second):
    db = second.db
    error = openai_llm.OpenAIUnavailable("OpenAI (gpt-6.3-astra) did not answer in time.")
    openai_tier.note_failure(error, openai_tier.HEAVY)
    first = json.loads(db.get_setting(openai_tier.STATE))["heavy"]
    openai_tier.note_failure(error, openai_tier.HEAVY)
    again = json.loads(db.get_setting(openai_tier.STATE))["heavy"]
    assert again["times"] == 2 and again["until"] > first["until"]
    assert openai_tier.resting(openai_tier.LIGHT, db) == ""       # small calls rest apart
    openai_tier.note_failure(error, openai_tier.WAITED_FOR)        # a call somebody waits for starts none
    assert "interactive" not in json.loads(db.get_setting(openai_tier.STATE))
    openai_tier.note_success(again["at"] + 1, openai_tier.HEAVY)
    assert openai_tier.resting(openai_tier.HEAVY, db) == ""


def test_an_answer_that_could_not_be_read_starts_no_rest(second):
    state = second.use(openai_fake=FakeOpenAI(answer=_response(text='{"ok": "maybe"}')))
    assert free_llm.call("s", "p", Out).note == "gemini"
    assert openai_tier.resting(openai_tier.HEAVY, state.db) == ""


# ------------------------------------------------------------------ the money
def _spend(db, usd, run_id=None):
    db.record_llm_usage("gpt-6.3-astra (OpenAI fallback)", 1, 1, 0, usd, task="openai-fallback:heavy", run_id=run_id)


def test_a_cap_of_zero_never_calls(second, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 0.0)
    assert free_llm.call("s", "p", Out).note == "gemini" and second.openai.asked == []
    assert not openai_tier.on(second.db)


def test_the_most_a_request_may_cost_is_held_before_it_is_sent(second):
    held = []

    def answer(kw):
        with second.db._conn() as conn:
            held.extend(conn.execute("SELECT value FROM settings WHERE key LIKE 'openai:hold:%'").fetchall())
        return _response()
    second.use(openai_fake=FakeOpenAI(answer=answer))
    assert free_llm.call("s", "p" * 3000, Out, max_tokens=1000).ok
    tokens = openai_llm.estimated_input_tokens("s", "p" * 3000)
    most = (tokens * 8.00 + (1000 + openai_llm.REASONING_RESERVE_TOKENS) * 40.00) / 1e6
    assert len(held) == 1 and float(held[0][0].split("|")[0]) == pytest.approx(most)
    with second.db._conn() as conn:   # the real cost took its place
        assert conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'openai:hold:%'").fetchone()[0] == 0
    assert openai_llm.month_spend() == pytest.approx((1000 * 8.00 + 500 * 40.00) / 1e6)


def test_two_requests_side_by_side_cannot_pass_the_cap_together(second, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 2.0)
    openai_tier.hold(1.2)
    with pytest.raises(openai_tier.DoesNotFit):
        openai_tier.hold(1.2)
    _spend(second.db, 2.0)
    with pytest.raises(openai_tier.OpenAIBudgetExceeded, match="cap for this month"):
        openai_tier.hold(0.01)


def test_the_days_brake_stops_it_and_a_measurement_is_not_counted_in_it(second):
    openai_tier.answer(second.db, "v2.openaiset", "brake 2")
    _spend(second.db, 1.5, run_id="compare_20261229T000000Z_openai-top_a")
    _spend(second.db, 1.5, run_id="eval_20261229T000000Z_pictures")
    assert openai_tier.spent(second.db) == (pytest.approx(3.0), 0.0)
    assert free_llm.call("s", "p", Out, max_tokens=100).ok          # the measurements had limits of their own
    _spend(second.db, 2.0, run_id="run_1")
    assert "brake" in openai_tier.not_now(db=second.db)
    assert free_llm.call("s", "p", Out).note == "gemini" and len(second.openai.asked) == 1
    with pytest.raises(openai_tier.OpenAIBudgetExceeded, match="brake for the day"):
        openai_tier.hold(0.01)
    with openai_tier.measuring():                                   # its own limit holds it, and the month's cap
        openai_tier.release(openai_tier.hold(0.01))


def test_a_hold_whose_process_died_is_booked_at_the_most(second):
    with second.db._conn() as conn:
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                     ("openai:hold:dead", "1.500000|2000-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00"))
    openai_tier.release(openai_tier.hold(0.01))
    assert openai_llm.month_spend() == pytest.approx(1.5)


def test_the_platforms_models_have_their_prices():
    per_million = {m: (tiers_[0][0], tiers_[0][2]) for m, tiers_ in openai_llm.PRICES.items()}
    assert per_million["gpt-6.3-astra"] == (8.00, 40.00) and per_million["gpt-6.2-sol"] == (2.00, 10.00)
    assert per_million["gpt-6.1-terra"] == (1.00, 5.00) and per_million["gpt-6-luna"] == (0.10, 0.50)
    assert openai_llm.call_cost("gpt-6.3-astra", _usage(100_000, 100_000)) == pytest.approx(4.8)


# ------------------------------------------------------------------ an unknown model fails closed
def test_a_model_without_a_price_keeps_the_tier_off_and_says_so(second, monkeypatch, caplog):
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.2-astro")
    built = []
    monkeypatch.setattr(openai_llm, "_client", lambda: built.append(1) or second.openai)
    monkeypatch.setattr(openai_llm, "_said_why", set())
    caplog.set_level("WARNING", logger="src.openai_llm")
    assert not openai_llm.ready() and free_llm.call("s", "p", Out).note == "gemini" and built == []
    assert any("no price is known for gpt-6.2-astro" in r.getMessage() for r in caplog.records)
    with pytest.raises(openai_llm.UnknownModel, match="No price is known for the OpenAI model 'gpt-6.2-astro'"):
        openai_llm.structured("s", "p", Out)
    assert built == [] and openai_llm.month_spend() == 0             # never asked, nothing priced by guess
    assert "Not turned on" in openai_tier.answer(second.db, "v2.openaiset", "on")[0]


# ------------------------------------------------------------------ the guard: text tasks only
def test_every_picture_and_search_task_is_refused_and_no_list_overlaps():
    for task in claude_first.THRESHOLDS_ON_GEMINI:
        assert openai_tier.refused(task, pictures=True), task
        assert openai_tier.refused(task) or task == "other", task    # "other" is also a text call nobody named
    for task in openai_tier.WEB_SEARCH:
        assert "search" in openai_tier.refused(task)
    assert not openai_tier.ALLOWED & openai_tier.WEB_SEARCH and openai_tier.PICTURES_MEASURED == frozenset()
    assert openai_tier.ALLOWED & set(claude_first.THRESHOLDS_ON_GEMINI) == {"other"}
    assert all(openai_tier.refused(task, pictures=True) for task in openai_tier.ALLOWED)
    assert openai_tier.refused("a_task_added_later") and not openai_tier.refused("script_writing")


@pytest.mark.parametrize("task, prompt", [("picture_check", "text only"), ("image_review", ["Photo 1:", IMAGE]),
                                          ("scene_plan", ["Photo 1:", IMAGE]), ("script_writing", ["look:", IMAGE]),
                                          ("topic_proposals", "ideas"), ("policy_watch", "what changed")])
def test_a_picture_or_search_task_never_reaches_openai_in_either_position(second, task, prompt):
    with llm.task(task):                                              # second in line, Claude out
        assert free_llm.call("s", prompt, Out).note == "gemini"
    second.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    second.claude_out = False
    with llm.task(task), pytest.raises(free_llm.GeminiQuotaOutage):  # the last tier, Gemini out
        free_llm.call("s", prompt, Out)
    with llm.task(task), pytest.raises(llm.LLMError, match="OpenAI does not take this call"):
        free_llm._openai_takes("s", prompt, Out, "checker", "light", [], {})
    assert second.openai.asked == []


def test_openais_search_is_for_a_measurement_only(second):
    with pytest.raises(llm.LLMError, match="measurement only"):
        openai_llm.searched("s", "When?")
    note = SimpleNamespace(type="url_citation", url="https://example.org/page")
    answer = SimpleNamespace(status="completed", error=None, usage=_usage(2000, 100), output_text="ANSWER: 1518",
                             output=[SimpleNamespace(type="web_search_call"), SimpleNamespace(type="web_search_call"),
                                     SimpleNamespace(type="message", content=[SimpleNamespace(
                                         type="output_text", annotations=[note, note])])])
    second.use(openai_fake=FakeOpenAI(answer=answer))
    with openai_tier.measuring():
        assert openai_llm.searched("s", "When?") == ("ANSWER: 1518", ["https://example.org/page"])
    sent = second.openai.asked[0]
    assert sent["tools"] == [{"type": "web_search"}] and sent["store"] is False
    tokens = (2000 * 8.00 + 100 * 40.00) / 1e6
    assert openai_llm.month_spend() == pytest.approx(tokens + 2 * openai_llm.WEB_SEARCH_PRICE)


# ------------------------------------------------------------------ one table of models
def test_the_top_model_writes_and_checks_and_a_cheaper_one_takes_small_tasks(second, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_MID_MODEL", "gpt-6.2-sol")
    monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", "gpt-6.1-terra")
    for task in ("script_writing", "fact_sheet", "trace_check", "evidence_check", "own_quotes"):
        assert openai_tier.model_for(task) == "gpt-6.3-astra", task
    assert openai_tier.model_for("script_writing", "light") == "gpt-6.1-terra"
    assert openai_tier.model_for("idea_check") == "gpt-6.2-sol"
    assert openai_tier.model_for("sound_plan") == "gpt-6.1-terra"
    assert openai_tier.model_for("") == openai_tier.model_for("", "light") == "gpt-6.3-astra"
    with llm.task("script_writing"):
        free_llm.call("s", "p", Out, task_class="light")
    assert second.openai.asked[0]["model"] == "gpt-6.1-terra"
    assert second.openai.asked[0]["timeout"] == openai_tier.LIGHT_TIMEOUT
    assert openai_llm.wrote(["gemini-3.8-flash", "gpt-6.1-terra"]) and not openai_llm.wrote(["claude-opus-5-6"])


# ------------------------------------------------------------------ the bot
def test_openais_state_stands_on_the_spending_screen_and_its_own(second):
    db = second.db
    _spend(db, 1.25, run_id="run_1")
    openai_tier.note_failure(openai_llm.OpenAIUnavailable("OpenAI (gpt-6.3-astra) did not answer in time."),
                             openai_tier.WAITED_FOR)
    text, rows = openai_tier.screen(db)
    for said in ("Now: <b>on</b>", "This month: $1.25 of $20.00", "Today: $1.25 of $5.00",
                 "Last error, 0 min ago: OpenAI (gpt-6.3-astra) did not answer in time."):
        assert said in text, said
    assert rows[0][0]["callback_data"] == "v2.openaiset:off"
    assert [b["callback_data"] for b in rows[1]] == ["v2.openaiset:brake 4", "v2.openaiset:brake 6"]
    claude, claude_rows = claude_first.screen(db)
    assert "This month: $1.25 of $20.00" in claude and "Last error" in claude
    assert claude_rows[-1] == [{"text": "🤖 OpenAI", "callback_data": "v2.openai:"}]
    assert "Turned off" in openai_tier.answer(db, "v2.openaiset", "off")[0] and not openai_tier.on(db)
    assert "off (switched off here)" in openai_tier.screen(db)[0]
    assert "Not changed" in openai_tier.answer(db, "v2.openaiset", "brake 0")[0]
    assert "at most $7 a day" in openai_tier.answer(db, "v2.openaiset", "brake 7")[0] and openai_tier.brake(db) == 7


def test_the_switch_cannot_turn_on_what_the_settings_do_not_allow(second, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)
    text, rows = openai_tier.answer(second.db, "v2.openaiset", "on")
    assert "Not turned on" in text and "OPENAI_FALLBACK is false" in text and not openai_tier.on(second.db)
    assert rows[0][0]["callback_data"] == "v2.openaiset:on"


def test_the_screens_are_registered_with_short_labels_and_one_home(second):
    for code in ("v2.openai", "v2.openaiset", "v2.openaigo"):
        assert code in telegram_ui.SCREENS and code in telegram_ui.BUTTONS
    assert "v2.openaigo" in telegram_ui.STARTS and "v2.openaiset" in telegram_ui.DECIDES
    handler = control.make_command_handler(second.db, lambda: None, lambda: "started")
    for command, args in (("v2.openai", ""), ("v2.openaiset", "brake 6"), ("v2.claude", "")):
        text, buttons = handler(command, args)
        labels = [b["text"] for row in buttons for b in row]
        assert all(len(label) <= 28 for label in labels), labels
        assert sum(b == control.HOME for row in buttons for b in row) == 1
    assert tc.normalise_command("claude", "openai") == ("v2.openai", "")
    assert tc.normalise_command("openai", "") == ("v2.openai", "")
    assert tc.normalise_command("openai", "brake 6") == ("v2.openaiset", "brake 6")
    assert tc.normalise_command("claude", "openai off") == ("v2.openaiset", "off")
    assert tc.normalise_command("claude", "openai compare a b") == ("v2.openai", "compare a b")
    assert tc.normalise_command("claude", "brake 12") == ("v2.claudeset", "brake 12")


def test_the_example_settings_name_every_openai_setting():
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    source = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    names = set(re.findall(r'os\.getenv\("(OPENAI_\w+)"', source))
    assert names == {"OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_MID_MODEL", "OPENAI_LIGHT_MODEL", "OPENAI_FALLBACK",
                     "OPENAI_MONTHLY_BUDGET_USD", "OPENAI_DAILY_BRAKE_USD"}
    for name in names:
        assert re.search(rf"^{name}=", template, re.M), name
    assert re.search(r"^OPENAI_FALLBACK=false$", template, re.M)
    assert re.search(r"^OPENAI_MONTHLY_BUDGET_USD=0$", template, re.M)


# ------------------------------------------------------------------ the comparison's OpenAI arms
def _row(topic, arm, failed="", mixed=""):
    return {"topic": topic, "arm": arm, "failed": failed, "mixed": mixed, "writers": [], "title": topic}


def _scores(topic, arm, each, readings=2):
    return [{"topic": topic, "arm": arm, "judge": "j", "order": str(n), **dict.fromkeys(compare.SCORES, each)}
            for n in range(readings)]


@pytest.mark.parametrize("mine, gemini, rows, verdict, why", [
    (8, 6, [], "pass", "lost no fact check"),
    (6, 6, [], "fail", "not above Gemini's"),
    (9, 6, [_row("b", "gemini"), _row("b", "openai-top", failed="a claim is wrong")], "fail", "lost a fact check"),
    (9, 6, [_row("b", "gemini"), _row("b", "openai-top", mixed="a provider was out")], "not decided", "Set aside"),
    (9, 6, [_row("b", "gemini")], "not decided", "Set aside or not written"),
    (9, 6, [_row("b", "gemini", failed="x"), _row("b", "openai-top", failed="y")], "pass", "lost no fact check"),
])
def test_the_pass_mark_is_a_higher_score_and_no_lost_fact_check(mine, gemini, rows, verdict, why):
    rows = [_row("a", "gemini"), _row("a", "openai-top"), *rows]
    scored = _scores("a", "openai-top", mine) + _scores("a", "gemini", gemini)
    with compare.with_arms(compare.openai_arms()):
        got = compare.pass_mark(rows, scored)
    assert got["openai-top"]["verdict"] == verdict and why in got["openai-top"]["why"]
    assert got["openai-mid"]["verdict"] == "not decided"              # it wrote nothing here
    assert set(got) == {"openai-top", "openai-mid"}


def test_the_comparison_has_two_openai_arms_beside_claude_and_gemini(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.3-astra")
    monkeypatch.setattr(config, "OPENAI_MID_MODEL", "gpt-6.2-sol")
    arms = compare.openai_arms()
    assert [(a.writer, a.openai, a.claude) for a in arms.values()] == [
        ("", False, False), (config.CLAUDE_FIRST_WRITER[0], False, True), ("gpt-6.3-astra", True, False),
        ("gpt-6.2-sol", True, False)]
    assert compare.arms() is compare.ARMS and len(compare.LETTERS) >= len(arms)
    with compare.with_arms(arms):
        assert compare.folder().name == "openai_compare"
        ids, limit = compare.parse("a b")
        assert ids == ["a", "b"] and compare.estimate(2)["usd"] + compare.SPARE_USD <= limit <= compare.MOST_USD
    assert compare.folder().name == "claude_compare" and compare.parse("a b") == (["a", "b"], compare.LIMIT_USD)


def test_an_openai_arm_writes_alone_while_openai_is_switched_off(second, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)
    with openai_tier.measuring("gpt-6.2-sol"), llm.task("script_writing"), llm.watch_served() as served:
        assert free_llm.call("s", "p", Out).ok
    assert served == ["gpt-6.2-sol"] and second.gemini_asked == []
    with openai_tier.measuring("gpt-6.2-sol"), llm.task("trace_check"):   # its checks are not OpenAI's
        assert free_llm.call("s", "p", Out).note == "gemini"
    second.use(openai_fake=FakeOpenAI(fail=_timeout()))
    with openai_tier.measuring("gpt-6.2-sol"), llm.task("script_writing"), pytest.raises(llm.ProviderUnavailable):
        free_llm.call("s", "p", Out)                                   # no other writer stands in for its arm


def test_the_comparison_writes_its_pass_mark_before_the_first_request(second, monkeypatch, tmp_path):
    from src import script_engine
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "gemini-3.6-flash")
    monkeypatch.setattr("src.fact_sheet.load", lambda *a, **k: {"facts": []})
    monkeypatch.setattr("src.fact_sheet.on_subject", lambda sheet, topic: sheet)
    monkeypatch.setattr(script_engine, "ScriptEngine", lambda: SimpleNamespace(_sheets={}))
    seen = []

    class Coordinator:
        db = second.db

        def _write_and_check_script(self, topic, run_id, run_dir, first):
            marks = list(compare.folder().glob("*/pass_mark.md"))
            seen.append((len(marks), openai_tier.writer(), claude_first._writer.get()))
            model = openai_tier.writer() or claude_first._writer.get() or "gemini-3.8-flash"
            (run_dir / "script_metadata.json").write_text(json.dumps({
                "narration_script": f"words by {model}", "origin": "gemini-free", "llm_models": {"writer": [model]}}),
                encoding="utf-8")

    def judge(who, prompt):
        letters = re.findall(r"<script_(\w)>\n(.*?)\n</script_", prompt, re.S)
        return compare.Verdict(scores=[compare.Score(text=n, why="w", **dict.fromkeys(
            compare.SCORES, 9 if "gpt-6.3" in words else 7 if "gemini" in words else 5)) for n, words in letters])
    monkeypatch.setattr(compare, "_judge", judge)
    arms = compare.openai_arms()
    said, _ = compare.job(Coordinator(), [{"id": "a", "title": "The A"}], 30, arms)
    assert len(seen) == 4 and all(marks == 1 for marks, _, _ in seen)
    assert {(w, c) for _, w, c in seen} == {("", ""), ("", arms["claude"].writer), ("gpt-6.3-astra", ""),
                                             ("gpt-6.2-sol", "")}
    where = next((tmp_path / "data" / "evals" / "openai_compare").glob("*"))
    assert compare.PASS_MARK in (where / "pass_mark.md").read_text(encoding="utf-8")
    result = (where / "result.md").read_text(encoding="utf-8")
    assert compare.PASS_MARK in result and "OpenAI (gpt-6.3-astra): **PASS**" in result
    assert "OpenAI (gpt-6.2-sol): **FAIL**" in result
    outcome = json.loads((where / "pass_mark.json").read_text(encoding="utf-8"))["outcome"]
    assert outcome["openai-top"]["score"] == 36 and outcome["openai-top"]["gemini"] == 28
    assert "PASS" in said and not (tmp_path / "data" / "evals" / "claude_compare").exists()


# ------------------------------------------------------------------ the picture measurement
def _picture_set(tmp_path, monkeypatch, cases):
    from PIL import Image
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    run = tmp_path / "run_7"
    (run / "photos").mkdir(parents=True)
    for name in ("a.jpg", "b.jpg"):
        Image.new("RGB", (40, 30), "white").save(run / "photos" / name)
    openai_eval.folder("pictures").mkdir(parents=True)
    (openai_eval.folder("pictures") / openai_eval.SET).write_text(json.dumps({"cases": cases}), encoding="utf-8")
    return run


def test_only_cases_with_a_fixed_answer_and_a_picture_from_the_named_runs_are_asked(tmp_path, monkeypatch):
    run = _picture_set(tmp_path, monkeypatch, [
        {"id": "ok", "task": "label", "pictures": ["run_7/photos/a.jpg"], "label": "the gate", "expected": "yes"},
        {"id": "open", "task": "label", "pictures": ["run_7/photos/a.jpg"], "label": "the gate", "expected": None},
        {"id": "gone", "task": "label", "pictures": ["run_9/photos/a.jpg"], "expected": "no"},
        {"id": "pair", "task": "viewpoint", "pictures": ["run_7/photos/a.jpg"], "expected": True},
        {"id": "odd", "task": "label", "pictures": ["run_7/photos/b.jpg"], "expected": "maybe"},
        {"id": "new", "task": "ocr", "pictures": ["run_7/photos/b.jpg"], "expected": "x"}])
    cases, left = openai_eval.load_set([run])
    assert [c["id"] for c in cases] == ["ok"] and len(left) == 5
    assert "no fixed answer" in left[0] and "none of the folders" in left[1] and "no such task" in left[4]
    made = openai_eval.draft([run])
    drafted = json.loads(made.read_text(encoding="utf-8"))["cases"]
    assert [c["pictures"] for c in drafted] == [["run_7/photos/a.jpg"], ["run_7/photos/b.jpg"]]
    assert all(c["expected"] is None for c in drafted) and made.name != openai_eval.SET


def test_an_answer_agrees_as_the_pipeline_reads_it():
    from src.fb_photo_card import SubjectVerdict
    from src.then_now import ViewpointCheck
    same = ViewpointCheck(same_structure=True, similar_camera_position=True, confidence="high", note="")
    unsure = ViewpointCheck(same_structure=True, similar_camera_position=True, confidence="medium", note="")
    assert openai_eval.agrees({"task": "viewpoint", "expected": True}, same)
    assert openai_eval.agrees({"task": "viewpoint", "expected": False}, unsure)
    assert openai_eval.agrees({"task": "label", "expected": "no"}, SubjectVerdict(shows="no", reason="r"))
    assert not openai_eval.agrees({"task": "label", "expected": "yes"}, SubjectVerdict(shows="uncertain", reason="r"))
    assert openai_eval.agrees({"task": "sheet", "expected": [5, 2]}, openai_eval.Picked(picks=[2, 5, 5], reason="r"))
    described = openai_eval.Described(shows="A stone gateway with carved towers.", kind="photograph")
    assert openai_eval.agrees({"task": "describe", "expected": ["temple", "gate"]}, described)
    assert not openai_eval.agrees({"task": "describe", "expected": ["bridge"]}, described)
    assert not openai_eval.agrees({"task": "label", "expected": "yes"}, None)       # no answer counts against it


@pytest.mark.parametrize("agreed, cases, gemini, verdict", [
    (10, 10, 10, "pass"), (9, 10, 9, "pass"), (9, 10, 10, "fail"), (8, 10, 7, "fail"), (9, 9, 5, "not decided")])
def test_the_picture_pass_mark(agreed, cases, gemini, verdict):
    assert openai_eval.decide(agreed, cases, gemini) == verdict
    assert str(openai_eval.MIN_CASES) in openai_eval.PICTURES_MARK and "90%" in openai_eval.PICTURES_MARK


def test_the_picture_measurement_reports_agreement_per_task_with_its_pass_mark(second, tmp_path, monkeypatch):
    cases = [{"id": f"c{n}", "task": "label", "pictures": ["run_7/photos/a.jpg"], "label": "the gate",
              "caption": "A gate", "expected": "yes"} for n in range(10)]
    run = _picture_set(tmp_path, monkeypatch, cases)
    asked = []

    def gemini(system, content, schema):
        asked.append(("gemini", system, sum(isinstance(b, dict) and b.get("type") == "image" for b in content)))
        return schema(shows="yes" if len(asked) < 25 else "no", reason="r")

    def by_openai(model, system, content, schema, max_tokens=800):
        asked.append((model, system, 1))
        if model == "gpt-6.1-terra":
            raise llm.LLMError("OpenAI returned no answer.")
        return schema(shows="yes", reason="r")
    monkeypatch.setattr(openai_eval, "_ask_gemini", gemini)
    monkeypatch.setattr(openai_eval, "_ask_openai", by_openai)
    where = tmp_path / "out"
    where.mkdir()
    purse = SimpleNamespace(between=lambda: None)
    said = openai_eval.run_pictures(second.db, {"folders": [str(run)], "models": ["gpt-6.3-astra", "gpt-6.1-terra"]},
                                    purse, where)
    from src.fb_photo_card import SUBJECT_SYSTEM
    assert len(asked) == 30 and all(system == SUBJECT_SYSTEM and pictures == 1 for _, system, pictures in asked)
    outcome = json.loads((where / "outcome.json").read_text(encoding="utf-8"))
    assert outcome["rule"] == openai_eval.PICTURES_MARK
    label = outcome["outcome"]["label"]
    assert label["cases"] == 10 and label["gemini"] == 8
    assert label["models"] == {"gpt-6.3-astra": {"agreed": 10, "verdict": "pass"},
                               "gpt-6.1-terra": {"agreed": 0, "verdict": "fail"}}
    assert "gpt-6.3-astra agrees in 10: <b>PASS</b>" in said and openai_eval.PICTURES_MARK in said
    assert "pictures stay" in openai_tier.refused("fb_photo_card_subject", pictures=True)   # a pass moves nothing


# ------------------------------------------------------------------ the search measurement
QUESTION = {"id": "q", "question": "When?", "accept": [r"\b1518\b"], "source": "https://example.org/p",
            "checked_by": "A person, 2026-12-29"}


def test_an_answer_is_correct_wrong_or_unsupported():
    assert openai_eval.grade(QUESTION, "ANSWER: 1518\nFrom the page.", ["https://example.org/p"]) == "correct"
    assert openai_eval.grade(QUESTION, "ANSWER: 1518", []) == "unsupported"
    assert openai_eval.grade(QUESTION, "ANSWER: 1519\nSome say 1518.", ["https://example.org/p"]) == "wrong"
    assert openai_eval.grade(QUESTION, "ANSWER: unknown", ["https://example.org/p"]) == "wrong"
    assert openai_eval.grade(QUESTION, None, []) == "wrong"


def test_the_shipped_questions_wait_for_a_person_and_none_is_asked_before(second, monkeypatch):
    shipped = json.loads((ROOT / "data" / "openai_fact_questions.json").read_text(encoding="utf-8"))["questions"]
    assert len(shipped) >= openai_eval.MIN_CASES and len({q["id"] for q in shipped}) == len(shipped)
    for q in shipped:
        assert q["source"].startswith("https://") and all(re.compile(p) for p in q["accept"])
    checked, waiting = openai_eval.load_questions(ROOT / "data" / "openai_fact_questions.json")
    assert len(checked) + waiting == len(shipped)
    monkeypatch.setattr(openai_eval, "_dev_only", lambda: None)
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([], 16))
    with pytest.raises(Refusal, match="checked against its source by a person"):
        openai_eval.screen(second.db, "facts")


def test_the_search_pass_mark_counts_correct_wrong_and_unsupported():
    def rows(gemini, model):
        return [{"grade": {"gemini": g, "gpt-6.3-astra": m}} for g, m in zip(gemini, model, strict=True)]
    good, bad, bare = "correct", "wrong", "unsupported"
    got = openai_eval.fact_outcome(rows([good] * 9 + [bad], [good] * 10))
    assert got["gpt-6.3-astra"] == {"correct": 10, "wrong": 0, "unsupported": 0, "verdict": "pass"}
    assert got["gemini"] == {"correct": 9, "wrong": 1, "unsupported": 0}
    assert openai_eval.fact_outcome(rows([good] * 10, [good] * 9 + [bare]))["gpt-6.3-astra"]["verdict"] == "fail"
    assert openai_eval.fact_outcome(rows([bad] * 10, [good] * 8 + [bad] * 2))["gpt-6.3-astra"]["verdict"] == "fail"
    assert openai_eval.fact_outcome(rows([good] * 9, [good] * 9))["gpt-6.3-astra"]["verdict"] == "not decided"


def test_the_search_measurement_asks_both_and_writes_what_each_said(second, tmp_path, monkeypatch):
    from src import gemini
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION], 3))
    monkeypatch.setattr(free_llm, "billed", lambda ask, what, task_class="heavy", **k: ask())
    monkeypatch.setattr(gemini, "research", lambda system, prompt, model="": (
        "ANSWER: 1518", [SimpleNamespace(url="https://example.org/p", title="p")]))
    monkeypatch.setattr(openai_llm, "searched", lambda system, prompt, model=None: (
        "ANSWER: 1519", ["https://example.org/q"]) if openai_tier.measured_now() else 1 / 0)
    where = tmp_path / "out"
    where.mkdir()
    purse = SimpleNamespace(between=lambda: None)
    said = openai_eval.run_facts(second.db, {"models": ["gpt-6.3-astra"]}, purse, where)
    row = json.loads((where / "rows.json").read_text(encoding="utf-8"))[0]
    assert row["grade"] == {"gemini": "correct", "gpt-6.3-astra": "wrong"}
    assert "1 correct, 0 wrong, 0 unsupported" in said
    assert "0 correct, 1 wrong, 0 unsupported: <b>NOT DECIDED</b>" in said
    assert "3 questions not asked" in said and openai_eval.FACTS_MARK in said


# ------------------------------------------------------------------ the third checker, dry
def test_a_named_checker_gives_the_evidence_check_and_it_is_judged_as_any(second, monkeypatch, curated_payload):
    from src import trace_check
    from tests.test_rc_openai_2026_12_08 import SHEET, SUPPORTED
    monkeypatch.setattr(claude_first, "on", lambda db=None: False)
    payload = dict(curated_payload, topic_id="t1", llm_models={"writer": ["claude-opus-5-6"]})
    report = trace_check.EvidenceReport.model_validate_json(SUPPORTED)
    with trace_check.checked_by(lambda prompt: (report, "gpt-6.3-astra")):
        status, _, audits, summary = trace_check.evidence_check(payload, SHEET)
    assert status == "pass" and "evidence re-check (gpt-6.3-astra)" in summary and len(audits) == 1
    assert second.openai.asked == [] and second.gemini_asked == []      # nobody else was asked
    no = trace_check.EvidenceReport.model_validate_json(SUPPORTED.replace('"supported"', '"contradicted"'))
    with trace_check.checked_by(lambda prompt: (no, "gpt-6.3-astra")):
        assert trace_check.evidence_check(payload, SHEET)[0] == "fail"


def test_the_dry_checker_lists_where_it_differs_and_changes_no_run(second, tmp_path, monkeypatch):
    from src import trace_check
    runs, base = [], tmp_path / "output"
    for name in ("run_1", "run_2"):
        (base / name).mkdir(parents=True)
        (base / name / "script_metadata.json").write_text(json.dumps({"topic_id": name}), encoding="utf-8")
        runs.append(str(base / name))
    before = {p: (Path(p) / "script_metadata.json").read_bytes() for p in runs}
    monkeypatch.setattr("src.fact_sheet.load", lambda topic_id, *a, **k: {"facts": []})

    def check(payload, sheet, **k):
        third = trace_check._checked_by.get() is not None
        if third and payload["topic_id"] == "run_2":
            return "fail", 50.0, [{"claim": "It is 90 m deep.", "verdict": "contradicted", "note": "Q1 says 85"}], "s"
        return "pass", 100.0, [{"claim": "c", "verdict": "supported", "note": ""}], "[evidence re-check (x)] ok"
    monkeypatch.setattr(trace_check, "evidence_check", check)
    where = tmp_path / "out"
    where.mkdir()
    said = openai_eval.run_checker(second.db, {"runs": runs, "models": ["gpt-6.3-astra"]},
                                   SimpleNamespace(between=lambda: None), where)
    rows = json.loads((where / "rows.json").read_text(encoding="utf-8"))
    assert [r["same"] for r in rows] == [True, False]
    assert rows[1]["gpt-6.3-astra"]["blocking"] == ["It is 90 m deep. (contradicted: Q1 says 85)"]
    assert "the same verdict on 1, a different one on 1" in said
    assert "Passed by the checker in use and failed by OpenAI: 1" in said and "It is 90 m deep." in said
    assert before == {p: (Path(p) / "script_metadata.json").read_bytes() for p in runs}
    assert sorted(p.name for p in base.rglob("*")) == ["run_1", "run_2", "script_metadata.json",
                                                        "script_metadata.json"]   # nothing was added to a run


# ------------------------------------------------------------------ asked first, in development only
def command_of(button):
    return button["callback_data"].partition(":")[0]


def test_a_measurement_asks_first_with_its_price_and_runs_in_development_only(second, tmp_path, monkeypatch):
    from src.bot_identity import DEVELOPMENT_BOT_ID
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)             # measured while it is off
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:x")
    (tmp_path / "run_1").mkdir()
    (tmp_path / "run_1" / "script_metadata.json").write_text("{}", encoding="utf-8")
    started = []
    handler = control.make_command_handler(second.db, lambda: None, lambda: "started", run_actions={
        "v2.openaigo": lambda kind, asked, limit: started.append((kind, asked, limit))})
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "production")
    with pytest.raises(Refusal, match="development bot only"):
        handler("v2.openai", f"checker {tmp_path / 'run_1'}")
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    text, buttons = handler("v2.openai", f"checker {tmp_path / 'run_1'} max 2")
    assert "1 stored script" in text and "It stops before $2.00" in text and openai_eval.CHECKER_MARK in text
    assert started == [] and second.openai.asked == []                 # nothing is asked before its button
    go = buttons[0][0]
    assert go["text"] == "✅ Start, at most $2.00" and telegram_ui.long_labels(buttons) == []
    assert command_of(go) in telegram_ui.STARTS and command_of(go) in telegram_ui.NOT_REPLAYABLE
    assert sum(b == control.HOME for row in buttons for b in row) == 1
    command, _, token = go["callback_data"].partition(":")
    assert handler(command, token) is None
    assert started == [("checker", {"runs": [str(tmp_path / "run_1")], "models": ["gpt-6.3-astra"]}, 2.0)]
    with pytest.raises(Refusal, match="used or ran out"):
        handler(command, token)
    assert len(started) == 1
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 0.0)
    with pytest.raises(Refusal, match="OPENAI_MONTHLY_BUDGET_USD above 0"):
        handler("v2.openai", "checker")


def test_a_measurement_stops_before_its_limit(second, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION] * 3, 0))
    monkeypatch.setattr(free_llm, "billed", lambda ask, what, task_class="heavy", **k: ("ANSWER: 1518", []))
    stamp = datetime.now(UTC).strftime("%Y%m%d")

    def searched(system, prompt, model=None):
        llm.before_request.get()(0.4)                                  # as every request asks
        second.db.record_llm_usage("gpt-6.3-astra (OpenAI fallback)", 1, 1, 1, 0.4, task="openai-fallback:light")
        return "ANSWER: 1518", ["https://example.org/p"]
    monkeypatch.setattr(openai_llm, "searched", searched)
    said, _ = openai_eval.job(None, second.db, "facts", {"models": ["gpt-6.3-astra"]}, 1.0)
    where = next((tmp_path / "data" / "evals" / "openai_facts").glob(f"{stamp}*"))
    assert openai_eval.FACTS_MARK in (where / "pass_mark.md").read_text(encoding="utf-8")
    assert "It stopped early: the limit of $1.00" in said
    assert len(json.loads((where / "rows.json").read_text(encoding="utf-8"))) == 2
    assert openai_llm.month_spend() == pytest.approx(0.8)              # the third request was never sent
