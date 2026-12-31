"""rc104 (operator, 2026-12-29): OpenAI second in line behind Claude for text, with Claude's kind of spending control,
and the measurements that must pass before anything of it is switched on.

The order (Claude, OpenAI, free Gemini, billed Gemini) holds only while OpenAI is on; an OpenAI failure moves the call
on to Gemini and starts a rest; the cap of the month and the brake of the day are held before a request is sent; a
model without a price is never asked; a picture, a task whose limits were set on Gemini's answers and a web-search
task never go to OpenAI. The OpenAI SDK is real and its client a stub (tests/test_rc_openai_2026_12_08.py's), so
nothing calls a network or a model.

Review round 1 (2026-12-29), the second half of this file: "on" is a stored switch that only the confirmed question
sets, and only with a recorded writer comparison that passed for the models that would write; a switch nobody set
keeps rc103's last tier and nothing more."""
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import openai
import pytest

from src import claude_compare as compare
from src import claude_first, config, control, free_llm, llm, openai_eval, openai_llm, openai_tier, telegram_ui
from src import telegram_commands as tc
from src.operator_jobs import JobCancelled, Refusal, Spent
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
TOP, MID, SMALL = "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-terra"


def _record(verdict="pass", heavy=TOP, light=SMALL, stamp="20261229T000000Z"):
    """A finished writer comparison's record under config.DATA_DIR, as claude_compare.finish writes it."""
    where = openai_tier.comparison_folder() / stamp
    where.mkdir(parents=True, exist_ok=True)
    (where / openai_tier.PASS_RECORD).write_text(json.dumps({"rule": compare.PASS_MARK, "stopped": "", "outcome": {
        "openai-top": {"verdict": verdict, "why": "w", "models": {"heavy": heavy, "light": light}}}}),
        encoding="utf-8")
    return where


@pytest.fixture
def unset(tiers, monkeypatch, tmp_path):
    """Claude first on and Claude out for every call (`state.claude_out`); Gemini answers unless told to fail. The
    settings allow OpenAI (OPENAI_FALLBACK=true, a key, a cap) and nobody has set its switch: what a host that had
    rc103's last tier is on the day it installs rc104."""
    state = tiers
    state.claude_out, state.gemini_asked = True, []
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "OPENAI_MID_MODEL", MID)
    monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", SMALL)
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
    monkeypatch.setattr(config, "OPENAI_MODEL", TOP)
    return state


@pytest.fixture
def second(unset):
    """... and OpenAI switched on, as the confirmed question does it after a writer comparison that passed."""
    _record()
    openai_tier.answer(unset.db, *_confirmation(unset.db))
    assert openai_tier.second(unset.db)
    return unset


# ------------------------------------------------------------------ the order
def test_with_claude_out_openai_answers_a_text_call_before_gemini(second):
    with llm.task("script_writing"), llm.watch_served() as served:
        assert free_llm.call("s", "p", Out).ok
    assert len(second.openai.asked) == 1 and second.gemini_asked == []
    assert served == ["gpt-6.2-astra"] and second.openai.asked[0]["timeout"] == openai_tier.HEAVY_TIMEOUT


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
    _, rows = openai_tier.answer(second.db, "v2.openaiset", "on")
    assert free_llm.call("s", "p", Out).note == "gemini" and second.openai.asked == []
    openai_tier.answer(second.db, *rows[0][0]["callback_data"].split(":", 1))
    assert free_llm.call("s", "p", Out).ok and len(second.openai.asked) == 1


def test_the_shipped_default_is_off_and_names_a_listed_model():
    source = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    assert re.search(r'^OPENAI_FALLBACK = os\.getenv\("OPENAI_FALLBACK", "false"\)', source, re.M)
    assert re.search(r'^OPENAI_MODEL = \(os\.getenv\("OPENAI_MODEL"\) or "gpt-6\.2-astra"\)', source, re.M)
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
    error = openai_llm.OpenAIUnavailable("OpenAI (gpt-6.2-astra) did not answer in time.")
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
    db.record_llm_usage("gpt-6.2-astra (OpenAI fallback)", 1, 1, 0, usd, task="openai-fallback:heavy", run_id=run_id)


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
    most = (tokens * 20.00 + (1000 + openai_llm.REASONING_RESERVE_TOKENS) * 40.00) / 1e6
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
    assert per_million["gpt-6.2-astra"] == (8.00, 40.00) and per_million["gpt-6.2-sol"] == (2.00, 10.00)
    assert per_million["gpt-6.1-terra"] == (1.00, 5.00) and per_million["gpt-6-luna"] == (0.10, 0.50)
    assert openai_llm.call_cost("gpt-6.2-astra", _usage(100_000, 100_000)) == pytest.approx(4.8)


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
    openai_tier.answer(second.db, "v2.openaiset", "last")
    for command in ("v2.openaiask", "v2.openaion"):
        assert "Not turned on" in openai_tier.answer(second.db, command, "")[0]
    assert not openai_tier.second(second.db)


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
    assert openai_llm.month_spend() == pytest.approx(tokens + 2 * openai_llm.UNVERIFIED_WEB_SEARCH_PRICE)


# ------------------------------------------------------------------ one table of models
def test_the_top_model_writes_and_checks_and_a_cheaper_one_takes_small_tasks(second, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_MID_MODEL", "gpt-6.2-sol")
    monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", "gpt-6.1-terra")
    for task in ("script_writing", "fact_sheet", "trace_check", "evidence_check", "own_quotes"):
        assert openai_tier.model_for(task) == "gpt-6.2-astra", task
    assert openai_tier.model_for("script_writing", "light") == "gpt-6.1-terra"
    assert openai_tier.model_for("idea_check") == "gpt-6.2-sol"
    assert openai_tier.model_for("sound_plan") == "gpt-6.1-terra"
    assert openai_tier.model_for("") == openai_tier.model_for("", "light") == "gpt-6.2-astra"
    with llm.task("script_writing"):
        free_llm.call("s", "p", Out, task_class="light")
    assert second.openai.asked[0]["model"] == "gpt-6.1-terra"
    assert second.openai.asked[0]["timeout"] == openai_tier.LIGHT_TIMEOUT
    assert openai_llm.wrote(["gemini-3.8-flash", "gpt-6.1-terra"]) and not openai_llm.wrote(["claude-opus-5-6"])


# ------------------------------------------------------------------ the bot
def test_openais_state_stands_on_the_spending_screen_and_its_own(second):
    db = second.db
    _spend(db, 1.25, run_id="run_1")
    openai_tier.note_failure(openai_llm.OpenAIUnavailable("OpenAI (gpt-6.2-astra) did not answer in time."),
                             openai_tier.WAITED_FOR)
    text, rows = openai_tier.screen(db)
    for said in ("Now: <b>on</b>", "This month: $1.25 of $20.00", "Today: $1.25 of $5.00",
                 "Last error, 0 min ago: OpenAI (gpt-6.2-astra) did not answer in time."):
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
    assert rows[0][0]["callback_data"] == "v2.openaiask:"


def test_the_screens_are_registered_with_short_labels_and_one_home(second):
    for code in ("v2.openai", "v2.openaiset", "v2.openaigo", "v2.openaiask", "v2.openaion"):
        assert code in telegram_ui.SCREENS and code in telegram_ui.BUTTONS
    assert "v2.openaigo" in telegram_ui.STARTS and "v2.openaiset" in telegram_ui.DECIDES
    handler = control.make_command_handler(second.db, lambda: None, lambda: "started")
    for command, args in (("v2.openai", ""), ("v2.openaiset", "brake 6"), ("v2.claude", ""),
                          ("v2.openaiset", "off"), ("v2.openaiask", ""), ("v2.openaiset", "last"), ("v2.openai", "")):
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
    return {"topic": topic, "arm": arm, "failed": failed, "mixed": mixed, "writers": [], "title": topic,
            "list_usd": 1.0, "minutes": 1.0}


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
    read = [f"a{n}" for n in range(compare.MIN_TOPICS)]               # enough topics read for both to decide
    rows = [*(_row(t, arm) for t in read for arm in ("gemini", "openai-top")), *rows]
    scored = [s for t in read for s in _scores(t, "openai-top", mine) + _scores(t, "gemini", gemini)]
    with compare.with_arms(compare.openai_arms()):
        got = compare.pass_mark(rows, scored)
    assert got["openai-top"]["verdict"] == verdict and why in got["openai-top"]["why"]
    assert got["openai-mid"]["verdict"] == "not decided"              # it wrote nothing here
    assert set(got) == {"openai-top", "openai-mid"}


def test_the_comparison_has_two_openai_arms_beside_claude_and_gemini(monkeypatch):
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.2-astra")
    monkeypatch.setattr(config, "OPENAI_MID_MODEL", "gpt-6.2-sol")
    arms = compare.openai_arms()
    assert [(a.writer, a.openai, a.claude) for a in arms.values()] == [
        ("", False, False), (config.CLAUDE_FIRST_WRITER[0], False, True), ("gpt-6.2-astra", True, False),
        ("gpt-6.2-sol", True, False)]
    assert compare.arms() is compare.ARMS and len(compare.LETTERS) >= len(arms)
    with compare.with_arms(arms):
        assert compare.folder().name == "openai_compare"
        ids, limit = compare.parse("a b")
        assert ids == ["a", "b"] and compare.estimate(2)["usd"] + compare.SPARE_USD <= limit <= compare.MOST_USD
    assert compare.folder().name == "claude_compare" and compare.parse("a b") == (["a", "b"], compare.LIMIT_USD)


def test_an_openai_arm_writes_alone_while_openai_is_switched_off(unset, monkeypatch):
    second = unset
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
            if openai_tier.writer():                                   # as the script engine: a draft, a copy edit
                with llm.task("script_writing"):
                    free_llm.call("s", "p", Out)
                    free_llm.call("s", "p", Out, task_class="light", effort="low", max_tokens=4000)
            (run_dir / "script_metadata.json").write_text(json.dumps({
                "narration_script": f"words by {model}", "origin": "gemini-free", "llm_models": {"writer": [model]}}),
                encoding="utf-8")

    def judge(who, prompt):
        letters = re.findall(r"<script_(\w)>\n(.*?)\n</script_", prompt, re.S)
        return compare.Verdict(scores=[compare.Score(text=n, why="w", **dict.fromkeys(
            compare.SCORES, 9 if "gpt-6.2-astra" in words else 7 if "gemini" in words else 5)) for n, words in letters])
    monkeypatch.setattr(compare, "_judge", judge)
    arms = compare.openai_arms()
    topics = [{"id": f"t{n}", "title": f"The {n}"} for n in range(compare.MIN_TOPICS)]
    said, _ = compare.job(Coordinator(), topics, 40, arms)
    assert len(seen) == 4 * len(topics) and all(marks == 1 for marks, _, _ in seen)
    assert {(w, c) for _, w, c in seen} == {("", ""), ("", arms["claude"].writer), ("gpt-6.2-astra", ""),
                                             ("gpt-6.2-sol", "")}
    where = next(p for p in (tmp_path / "data" / "evals" / "openai_compare").glob("*") if (p / "result.md").is_file())
    assert compare.PASS_MARK in (where / "pass_mark.md").read_text(encoding="utf-8")
    result = (where / "result.md").read_text(encoding="utf-8")
    assert compare.PASS_MARK in result and "OpenAI (gpt-6.2-astra): **PASS**" in result
    assert "OpenAI (gpt-6.2-sol): **FAIL**" in result
    outcome = json.loads((where / "pass_mark.json").read_text(encoding="utf-8"))["outcome"]
    assert outcome["openai-top"]["score"] == 36 and outcome["openai-top"]["gemini"] == 28
    assert "PASS" in said and not (tmp_path / "data" / "evals" / "claude_compare").exists()
    # review round 1, blocker 3: each call was written by the model it would have live, and the result says so
    assert [(k["model"], k["reasoning"]["effort"], k["timeout"]) for k in second.openai.asked[:2]] in (
        [(TOP, "high", openai_tier.HEAVY_TIMEOUT), (SMALL, "low", openai_tier.LIGHT_TIMEOUT)],
        [(MID, "high", openai_tier.HEAVY_TIMEOUT), (SMALL, "low", openai_tier.LIGHT_TIMEOUT)])
    assert outcome["openai-top"]["models"] == {"heavy": TOP, "light": SMALL} == openai_tier.writing_models()
    assert outcome["openai-top"]["written_by"] == [{"class": "heavy", "model": TOP, "calls": 5},
                                                    {"class": "light", "model": SMALL, "calls": 5}]
    assert outcome["openai-mid"]["written_by"] == [{"class": "heavy", "model": MID, "calls": 5},
                                                    {"class": "light", "model": SMALL, "calls": 5}]
    rows = json.loads((where / "rows.json").read_text(encoding="utf-8"))
    assert all(r["openai_calls"] == ([] if not r["arm"].startswith("openai") else [
        {"class": "heavy", "model": TOP if r["arm"] == "openai-top" else MID, "calls": 1},
        {"class": "light", "model": SMALL, "calls": 1}]) for r in rows)
    assert f"its calls: 5 large by {TOP}, 5 small by {SMALL}" in result
    assert openai_tier.writer_pass() == ""                              # the record the switch reads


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
    said = openai_eval.run_pictures(second.db, {"folders": [str(run)], "models": ["gpt-6.2-astra", "gpt-6.1-terra"]},
                                    purse, where)
    from src.fb_photo_card import SUBJECT_SYSTEM
    assert len(asked) == 30 and all(system == SUBJECT_SYSTEM and pictures == 1 for _, system, pictures in asked)
    outcome = json.loads((where / "outcome.json").read_text(encoding="utf-8"))
    assert outcome["rule"] == openai_eval.PICTURES_MARK
    label = outcome["outcome"]["label"]
    assert label["cases"] == 10 and label["gemini"] == 8
    assert label["models"] == {"gpt-6.2-astra": {"agreed": 10, "verdict": "pass"},
                               "gpt-6.1-terra": {"agreed": 0, "verdict": "fail"}}
    assert "gpt-6.2-astra agrees in 10: <b>PASS</b>" in said and openai_eval.PICTURES_MARK in said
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
        return [{"grade": {"gemini": g, "gpt-6.2-astra": m}} for g, m in zip(gemini, model, strict=True)]
    good, bad, bare = "correct", "wrong", "unsupported"
    got = openai_eval.fact_outcome(rows([good] * 9 + [bad], [good] * 10))
    assert got["gpt-6.2-astra"] == {"correct": 10, "wrong": 0, "unsupported": 0, "verdict": "pass"}
    assert got["gemini"] == {"correct": 9, "wrong": 1, "unsupported": 0}
    assert openai_eval.fact_outcome(rows([good] * 10, [good] * 9 + [bare]))["gpt-6.2-astra"]["verdict"] == "fail"
    assert openai_eval.fact_outcome(rows([bad] * 10, [good] * 8 + [bad] * 2))["gpt-6.2-astra"]["verdict"] == "fail"
    assert openai_eval.fact_outcome(rows([good] * 9, [good] * 9))["gpt-6.2-astra"]["verdict"] == "not decided"


def test_the_search_measurement_asks_both_and_writes_what_each_said(second, tmp_path, monkeypatch):
    from src import gemini
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION], 3))
    monkeypatch.setattr(free_llm, "billed", lambda ask, what, task_class="heavy", **k: ask())
    monkeypatch.setattr(gemini, "research", lambda system, prompt, model="": (
        "ANSWER: 1518", [SimpleNamespace(url="https://example.org/p", title="p")]))
    monkeypatch.setattr(openai_llm, "searched", lambda system, prompt, model=None, **k: (
        "ANSWER: 1519", ["https://example.org/q"]) if openai_tier.measured_now() else 1 / 0)
    where = tmp_path / "out"
    where.mkdir()
    purse = SimpleNamespace(between=lambda: None)
    said = openai_eval.run_facts(second.db, {"models": ["gpt-6.2-astra"]}, purse, where)
    row = json.loads((where / "rows.json").read_text(encoding="utf-8"))[0]
    assert row["grade"] == {"gemini": "correct", "gpt-6.2-astra": "wrong"}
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
    with trace_check.checked_by(lambda prompt: (report, "gpt-6.2-astra")):
        status, _, audits, summary = trace_check.evidence_check(payload, SHEET)
    assert status == "pass" and "evidence re-check (gpt-6.2-astra)" in summary and len(audits) == 1
    assert second.openai.asked == [] and second.gemini_asked == []      # nobody else was asked
    no = trace_check.EvidenceReport.model_validate_json(SUPPORTED.replace('"supported"', '"contradicted"'))
    with trace_check.checked_by(lambda prompt: (no, "gpt-6.2-astra")):
        assert trace_check.evidence_check(payload, SHEET)[0] == "fail"


def test_the_dry_checker_lists_where_it_differs_and_changes_no_run(tiers, tmp_path, monkeypatch, curated_payload):
    """The real evidence check, twice a script: once as a run has it (Gemini, here a stub of its request) and once
    given by OpenAI (a stub of its client). Nothing of trace_check is replaced."""
    from src import trace_check
    from tests.test_rc_openai_2026_12_08 import SHEET, SUPPORTED
    state = tiers
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)             # measured while it is off
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: True)
    monkeypatch.setattr("src.fact_sheet.load", lambda topic_id, *a, **k: SHEET if topic_id == "t1" else {})
    payload = dict(curated_payload, topic_id="t1", llm_models={"writer": ["claude-opus-5-6"]})
    runs, base = [], tmp_path / "output"
    for name in ("run_1", "run_2"):
        (base / name).mkdir(parents=True)
        (base / name / "script_metadata.json").write_text(json.dumps(payload), encoding="utf-8")
        runs.append(str(base / name))
    before = {p: (Path(p) / "script_metadata.json").read_bytes() for p in runs}
    gemini_asked = []

    def gemini(system, prompt, schema, **k):                          # the checker in use: it supports the claim
        gemini_asked.append((system, schema))
        return schema.model_validate_json(SUPPORTED)
    monkeypatch.setattr(free_llm, "structured", gemini)
    against = SUPPORTED.replace('"supported"', '"contradicted"').replace("Q1 states it.", "Q1 says 80")
    state.use(openai_fake=FakeOpenAI(answer=lambda kw: _response(     # OpenAI: the same on run_1, against it on run_2
        text=SUPPORTED if len(state.openai.asked) == 1 else against)))
    usage = sqlite3.connect(state.db.db_path).execute("SELECT COUNT(*) FROM llm_usage").fetchone()[0]
    where = tmp_path / "out"
    where.mkdir()
    said = openai_eval.run_checker(state.db, {"runs": runs, "models": [TOP]},
                                   SimpleNamespace(between=lambda: None), where)
    assert gemini_asked == [(trace_check.EVIDENCE_SYSTEM, trace_check.EvidenceReport)] * 2
    sent = state.openai.asked
    assert [k["model"] for k in sent] == [TOP, TOP] and all(k["instructions"] == trace_check.EVIDENCE_SYSTEM
                                                           for k in sent)
    assert sent[0]["max_output_tokens"] == openai_eval.CHECK_ROOM + openai_llm.REASONING_RESERVE_TOKENS
    assert "The tunnel is 85 m deep." in str(sent[0]["input"])        # the same quotes the checker in use was given
    rows = json.loads((where / "rows.json").read_text(encoding="utf-8"))
    assert [r["same"] for r in rows] == [True, False]
    assert [r["in use"]["status"] for r in rows] == ["pass", "pass"]
    assert [r[TOP]["status"] for r in rows] == ["pass", "fail"]
    assert rows[1][TOP]["blocking"] == ["The tunnel is 85 m deep. (contradicted: Q1 says 80)"]
    assert rows[0][TOP]["by"] == f"evidence re-check ({TOP})"
    assert rows[0]["in use"]["by"].startswith("evidence re-check (") and TOP not in rows[0]["in use"]["by"]
    assert "the same verdict on 1, a different one on 1" in said
    assert "Passed by the checker in use and failed by OpenAI: 1" in said and "The tunnel is 85 m deep." in said
    assert before == {p: (Path(p) / "script_metadata.json").read_bytes() for p in runs}
    assert sorted(p.name for p in base.rglob("*")) == ["run_1", "run_2", "script_metadata.json",
                                                        "script_metadata.json"]   # nothing was added to a run
    with sqlite3.connect(state.db.db_path) as conn:                   # the only rows written: OpenAI's two costs
        assert conn.execute("SELECT COUNT(*) FROM llm_usage").fetchone()[0] == usage + 2
        assert conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'openai:hold:%'").fetchone()[0] == 0


# ------------------------------------------------------------------ asked first, in development only
def command_of(button):
    return button["callback_data"].partition(":")[0]


def test_a_measurement_asks_first_with_its_price_and_runs_in_development_only(second, tmp_path, monkeypatch):
    from src.bot_identity import DEVELOPMENT_BOT_ID, PRODUCTION_BOT_ID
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
    # review round 2: the production bot's token with RELIC_ENVIRONMENT not set, which config reads as development
    source = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    assert 'RELIC_ENVIRONMENT = (os.getenv("RELIC_ENVIRONMENT") or "development")' in source
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{PRODUCTION_BOT_ID}:x")
    for typed in (f"checker {tmp_path / 'run_1'}", "pictures x", "facts", f"pictures draft {tmp_path / 'run_1'}"):
        with pytest.raises(Refusal, match="development bot only"):
            handler("v2.openai", typed)
    with pytest.raises(Refusal, match="development bot only"):
        openai_eval.answer(second.db, "v2.openaigo", "checker.token", lambda *a: started.append(a))
    assert started == [] and not openai_eval.folder("pictures").exists()   # no draft was written either
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:x")
    text, buttons = handler("v2.openai", f"checker {tmp_path / 'run_1'} max 2")
    assert "1 stored script" in text and "It stops before $2.00" in text and openai_eval.CHECKER_MARK in text
    assert started == [] and second.openai.asked == []                 # nothing is asked before its button
    go = buttons[0][0]
    assert go["text"] == "✅ Start, at most $2.00" and telegram_ui.long_labels(buttons) == []
    assert command_of(go) in telegram_ui.STARTS and command_of(go) in telegram_ui.NOT_REPLAYABLE
    assert sum(b == control.HOME for row in buttons for b in row) == 1
    command, _, token = go["callback_data"].partition(":")
    assert handler(command, token) is None
    work = {"runs": [str(tmp_path / "run_1")], "models": ["gpt-6.2-astra"]}
    work["scripts"] = openai_eval._digest([({}, None)])
    confirmed = openai_eval._agreement(second.db, "checker", work, 2.0)
    assert started == [("checker", {**work, "confirmed": confirmed}, 2.0)]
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

    def searched(system, prompt, model=None, **k):
        llm.before_request.get()(1.0)                                  # as every request asks
        second.db.record_llm_usage("gpt-6.2-astra (OpenAI fallback)", 1, 1, 1, 1.0, task="openai-fallback:light")
        return "ANSWER: 1518", ["https://example.org/p"]
    monkeypatch.setattr(openai_llm, "searched", searched)
    monkeypatch.setattr(openai_eval, "_dev_only", lambda: None)
    work = {"models": [TOP]}
    # Keep room to reserve a full pair twice. The first two return cheaper actual costs.
    work["confirmed"] = openai_eval._agreement(second.db, "facts", work, 3.75)
    said, _ = openai_eval.job(None, second.db, "facts", work, 3.75)
    where = next((tmp_path / "data" / "evals" / "openai_facts").glob(f"{stamp}*"))
    assert openai_eval.FACTS_MARK in (where / "pass_mark.md").read_text(encoding="utf-8")
    assert "It stopped early: the limit of $3.75" in said
    assert len(json.loads((where / "rows.json").read_text(encoding="utf-8"))) == 2
    assert openai_llm.month_spend() == pytest.approx(2.0)              # the third request was never sent


# ====================================================================================================================
# Review round 1 (2026-12-29)
# ------------------------------------------------------------------ 1: second in line needs the stored switch "on"
def test_a_host_with_only_the_setting_keeps_rc103s_last_tier_and_nothing_more(unset):
    """OPENAI_FALLBACK=true, a key and a cap, and a switch nobody set: Claude out is Gemini's call as in rc103, and
    OpenAI is asked only when Gemini failed too, on OPENAI_MODEL whatever the size of the call."""
    state = unset
    assert openai_tier.switch(state.db) == "" and not openai_tier.second(state.db)
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out).note == "gemini"
    assert state.openai.asked == [] and len(state.gemini_asked) == 1
    assert "not switched on: the last tier only" in openai_tier.screen(state.db)[0]
    state.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out, task_class="light").ok       # the last tier, as rc103
    assert [k["model"] for k in state.openai.asked] == [TOP]             # no cheaper model before it was measured
    assert openai_tier.model_now("sound_plan", db=state.db) == TOP != openai_tier.model_for("sound_plan")


def test_openai_is_switched_on_only_with_a_recorded_pass_for_the_models_that_would_write(unset, monkeypatch):
    db = unset.db
    handler = control.make_command_handler(db, lambda: None, lambda: "started")
    for command, args in (("v2.openaiset", "on"), ("v2.openaiask", ""), ("v2.openaion", "")):
        text, _ = handler(command, args)                                 # nothing was measured here
        assert "Not turned on" in text and "No writer comparison with OpenAI is recorded" in text
        assert not openai_tier.second(db) and openai_tier.switch(db) == ""
    assert "It cannot be switched on yet. No writer comparison" in openai_tier.screen(db)[0]   # the reason, standing
    _record("not decided", stamp="20261229T010000Z")
    assert "No recorded writer comparison decided for the models that would write now" in openai_tier.may_switch_on(db)
    _record("pass", heavy=MID, stamp="20261229T020000Z")                 # a PASS, of another model
    assert f"({TOP}, and {SMALL} for the small calls)" in openai_tier.may_switch_on(db)
    _record("pass", stamp="20261229T030000Z")
    assert openai_tier.may_switch_on(db) == ""
    assert "It can be switched on" in openai_tier.screen(db)[0]
    _record("not decided", stamp="20261229T040000Z")                     # decides nothing: the PASS stands
    assert openai_tier.may_switch_on(db) == ""
    monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", "gpt-6-luna")      # another small model was never measured
    assert "gpt-6-luna for the small calls" in openai_tier.may_switch_on(db)
    monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", SMALL)
    _record("fail", stamp="20261229T050000Z")                            # a later FAIL takes the PASS away
    assert "ended in a FAIL" in handler("v2.openaion", "")[0] and not openai_tier.second(db)
    (openai_tier.comparison_folder() / "20261229T060000Z").mkdir()
    (openai_tier.comparison_folder() / "20261229T060000Z" / openai_tier.PASS_RECORD).write_text("{", encoding="utf-8")
    assert "cannot be read" in openai_tier.may_switch_on(db)


# ------------------------------------------------------------------ 9: the question before it is switched on
def test_turning_openai_on_asks_first_with_the_models_the_prices_the_cap_and_the_brake(unset):
    db = unset.db
    _record()
    handler = control.make_command_handler(db, lambda: None, lambda: "started")
    assert tc.normalise_command("claude", "openai on") == ("v2.openaiask", "")
    assert tc.normalise_command("openai", "on") == ("v2.openaiask", "")
    assert tc.normalise_command("claude", "openai last") == ("v2.openaiset", "last")
    page, rows = handler("v2.openai", "")
    assert rows[0] == [{"text": "▶️ Turn OpenAI on", "callback_data": "v2.openaiask:"},
                       {"text": "⏹ Turn OpenAI off", "callback_data": "v2.openaiset:off"}]
    for command, args in (("v2.openaiask", ""), ("v2.openaiset", "on")):
        text, buttons = handler(command, args)
        assert "<b>Turn OpenAI on?</b>" in text and not openai_tier.second(db)      # nothing changes before its button
        for said in (f"Writing and fact checks: {TOP}, $8.00 in and $40.00 out",
                     f"Ideas and the post reader: {MID}, $2.00 in and $10.00 out",
                     f"Small tasks: {SMALL}, $1.00 in and $5.00 out",
                     "At most <b>$20.00</b> a calendar month and <b>$5.00</b> a day", "a writing request at $1.64",
                     "The newest writer comparison passed for these models", "This counts development only"):
            assert said in text, said
        assert buttons[0][0]["callback_data"].startswith("v2.openaion:")
        assert buttons[1][0]["callback_data"] == "v2.openai:dismiss " + buttons[0][0]["callback_data"].split(":")[1]
        assert telegram_ui.long_labels(buttons) == [] and sum(b == control.HOME for row in buttons for b in row) == 1
    assert "v2.openaiask" in telegram_ui.OPENS_ONLY and "v2.openaion" in telegram_ui.STARTS
    assert {"v2.openaiask", "v2.openaion"} <= telegram_ui.NOT_REPLAYABLE
    assert control.AUDIT_NAMES["v2.openaiask"] == "Turn OpenAI on?"
    text, rows = handler(*buttons[0][0]["callback_data"].split(":", 1))
    assert "Turned on" in text and openai_tier.second(db) and rows[0][0]["callback_data"] == "v2.openaiset:off"
    assert "Already on" in handler("v2.openaiask", "")[0]
    text, rows = handler("v2.openaiset", "last")                         # back to what rc103 did, without a new PASS
    assert "last tier only" in text and openai_tier.switch(db) == "" and not openai_tier.second(db)


def test_turned_off_says_that_a_measurement_may_still_ask(second):
    text, _ = openai_tier.answer(second.db, "v2.openaiset", "off")
    assert "No call of a run goes to OpenAI" in text and "A measurement you start on the test bot still asks it" in text
    assert "No call goes to OpenAI from now on" not in text
    with openai_tier.measuring():                                        # and so it does
        assert openai_llm.ready()
    assert not openai_llm.ready()


# ------------------------------------------------------------------ 2: no model or price without a source
def test_no_model_or_price_stands_without_its_source():
    source = (ROOT / "src" / "openai_llm.py").read_text(encoding="utf-8")
    assert set(openai_llm.PRICES) == set(openai_llm.DISPLAY_NAMES) == {TOP, MID, SMALL, "gpt-6-luna"}   # rc103's rows
    rows = re.findall(r'^    "(gpt-[\w.-]+)": \(\(.*\)\),\s*#\s*(.*)$', source, re.M)
    assert [name for name, _ in rows] == list(openai_llm.PRICES)
    assert all(re.fullmatch(r"read \d{4}-\d{2}-\d{2}", said) for _, said in rows)       # each row: when it was read
    assert "developers.openai.com/api/docs/pricing" in source.split("PRICES = {")[1].split("}")[0]
    for path in ("src/openai_llm.py", "src/openai_tier.py", "src/openai_eval.py", "src/config.py", ".env.example",
                 "docs/deployment.md"):
        assert "6.3" not in (ROOT / path).read_text(encoding="utf-8"), path
    names = [n for n in vars(openai_llm) if "SEARCH" in n and n.isupper()]
    assert sorted(names) == ["UNVERIFIED_SEARCHES_HELD", "UNVERIFIED_SEARCH_TOKENS_HELD",
                             "UNVERIFIED_WEB_SEARCH_PRICE"]
    assert "tools-web-search" not in source                              # no page is cited that nobody read


def test_the_search_measurement_says_on_its_question_that_the_search_price_is_unverified(second, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(openai_eval, "_dev_only", lambda: None)
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION] * 10, 0))
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 60.0)
    text, _ = openai_eval.screen(second.db, "facts")
    assert "The price of an OpenAI web search is UNVERIFIED: no official page was read for it" in text
    assert "booked at $0.01 and a request is held as 5 searches of 15,000 tokens" in text
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    (tmp_path / "output" / "run_1").mkdir(parents=True)
    (tmp_path / "output" / "run_1" / "script_metadata.json").write_text("{}", encoding="utf-8")
    assert "UNVERIFIED" not in openai_eval.screen(second.db, "checker")[0]             # it searches nothing


def test_a_searched_request_may_search_no_more_than_was_held(second):
    answer = SimpleNamespace(status="completed", error=None, usage=_usage(10, 10), output_text="ANSWER: 1", output=[])
    second.use(openai_fake=FakeOpenAI(answer=answer))
    with openai_tier.measuring():
        openai_llm.searched("s", "When?")
    assert second.openai.asked[0]["max_tool_calls"] == openai_llm.UNVERIFIED_SEARCHES_HELD == 5


# ------------------------------------------------------------------ 3: the arm writes as the live routing would
def test_a_comparisons_openai_arm_sends_each_call_to_the_model_it_would_have_live(unset):
    state = unset
    with openai_tier.measuring(TOP) as calls, llm.task("script_writing"):
        free_llm.call("s", "p", Out)                                                   # a draft
        free_llm.call("s", "p", Out, task_class="light", effort="low", max_tokens=800)   # the shortening
    sent = [(k["model"], k["reasoning"]["effort"], k["timeout"], k["max_output_tokens"]) for k in state.openai.asked]
    reserve = openai_llm.REASONING_RESERVE_TOKENS
    assert sent == [(TOP, "high", openai_tier.HEAVY_TIMEOUT, 16000 + reserve),
                    (SMALL, "low", openai_tier.LIGHT_TIMEOUT, 800 + reserve)]
    assert calls == [{"class": "heavy", "model": TOP}, {"class": "light", "model": SMALL}]
    live = [openai_tier.model_for("script_writing", size) for size in ("heavy", "light")]
    assert [m for m, *_ in sent] == live                                               # what passes is what runs
    with openai_tier.measuring(MID) as calls, llm.task("script_writing"):              # the middle model's arm
        free_llm.call("s", "p", Out)
        free_llm.call("s", "p", Out, task_class="light")
    assert calls == [{"class": "heavy", "model": MID}, {"class": "light", "model": SMALL}]
    assert state.openai.asked[-1]["reasoning"] == {"effort": "low"}                    # as _openai_second asks it
    assert openai_tier.writing_models(MID) == {"heavy": MID, "light": SMALL}


# ------------------------------------------------------------------ 8a: five topics, and to its end
def _five(mine=8, gemini=6):
    read = [f"a{n}" for n in range(compare.MIN_TOPICS)]
    rows = [_row(t, arm) for t in read for arm in ("gemini", "openai-top")]
    return rows, [s for t in read for s in _scores(t, "openai-top", mine) + _scores(t, "gemini", gemini)]


def test_fewer_than_five_topics_or_a_comparison_that_stopped_early_decides_nothing():
    assert compare.MIN_TOPICS == 5
    assert "fewer than 5 topics" in compare.PASS_MARK and "stopped early" in compare.PASS_MARK
    rows, scored = _five()
    with compare.with_arms(compare.openai_arms()):
        assert compare.pass_mark(rows, scored)["openai-top"]["verdict"] == "pass"
        four = [r for r in rows if r["topic"] != "a4"], [s for s in scored if s["topic"] != "a4"]
        got = compare.pass_mark(*four)["openai-top"]
        assert got["verdict"] == "not decided" and "fewer than the 5" in got["why"]
        worse = [r for r in rows if r["topic"] != "a4"], [s for s in _five(5, 6)[1] if s["topic"] != "a4"]
        assert compare.pass_mark(*worse)["openai-top"]["verdict"] == "not decided"   # nor a fail on four
        got = compare.pass_mark(rows, scored, "the limit of $30.00")["openai-top"]
        assert got["verdict"] == "not decided" and "It stopped early (the limit of $30.00)" in got["why"]
        assert compare.pass_mark(rows, scored, "you cancelled it")["openai-top"]["verdict"] == "not decided"
        lost = [*rows, _row("b", "gemini"), _row("b", "openai-top", failed="a claim is wrong")]
        assert compare.pass_mark(lost, scored, "the limit of $30.00")["openai-top"]["verdict"] == "fail"
        assert "⏹ It stopped early" in compare.summary(rows, scored, "the limit of $30.00")
        assert "<b>NOT DECIDED</b>" in compare.summary(rows, scored, "the limit of $30.00")


def test_the_comparisons_question_says_when_too_few_topics_were_named(second, monkeypatch):
    monkeypatch.setattr(compare, "_allowed", lambda: None)
    monkeypatch.setattr(compare, "_ready", lambda db, ids, limit: [{"title": i} for i in ids])
    with compare.with_arms(compare.openai_arms()):
        few, _ = compare.screen(second.db, "a b")
        enough, _ = compare.screen(second.db, "a b c d e")
        with pytest.raises(Refusal, match="send /claude openai compare again"):          # 13: its own command
            compare.confirmed(second.db, "no-such-token")
    assert "With 2 topics nothing can be decided: the pass mark needs 5" in few
    assert "nothing can be decided" not in enough
    with pytest.raises(Refusal, match="send /claude compare again"):
        compare.confirmed(second.db, "no-such-token")


# ------------------------------------------------------------------ 4: OpenAI's own limits never hide an outage
def _refuses(monkeypatch, error):
    def hold(usd):
        raise error
    monkeypatch.setattr(openai_tier, "hold", hold)


LIMITS = {"brake": openai_tier.OpenAIBudgetExceeded("OpenAI's brake for the day is reached ($5.00 of $5.00)."),
          "ledger": sqlite3.OperationalError("database is locked"),            # review round 2, N4
          "does not fit": openai_tier.DoesNotFit("This request might pass OpenAI's cap for this month."),
          "no price": openai_llm.UnknownModel("No price is known for the OpenAI model 'x'.", model="x"),
          "not asked": openai_tier.NotAsked("OpenAI (x) is not asked.")}


@pytest.mark.parametrize("why", list(LIMITS))
def test_in_last_position_openais_own_limit_leaves_the_earlier_tiers_outage(tiers, monkeypatch, why):
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    _refuses(monkeypatch, LIMITS[why])
    with pytest.raises(free_llm.GeminiQuotaOutage) as raised:            # rc103: OpenAI not ready, Gemini's error
        free_llm.call("s", "p", Out)
    assert raised.value is GEMINI_FAILURES["free 429, billed 503"] and isinstance(raised.value, llm.ProviderUnavailable)
    assert state.openai.asked == []
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)                 # behind Gemini and Claude, both out
    state.use(claude_error=CLAUDE_FAILURES["overloaded"])
    with pytest.raises(llm.ProviderUnavailable, match="Gemini and Claude were unavailable") as raised:
        free_llm.call("s", "p", Out)
    assert raised.value.providers == ("Gemini", "Claude") and state.openai.asked == []
    state.use(claude_error=CLAUDE_FAILURES["cap reached"])               # Claude's cap stays Claude's cap
    with pytest.raises(llm.BudgetExceeded, match="Monthly Claude budget reached"):
        free_llm.call("s", "p", Out)
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude")               # on the Claude engine: Claude's own error
    state.use(claude_error=CLAUDE_FAILURES["timed out"])
    with pytest.raises(llm.ProviderUnavailable) as raised:
        free_llm.call("s", "p", Out)
    assert raised.value is CLAUDE_FAILURES["timed out"]


def test_a_request_that_does_not_fit_the_real_ledger_leaves_geminis_outage(tiers):
    """No stub of the hold: $19.50 of the $20 cap is spent, so the tier is ready and one writing request is not."""
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    state.db.record_llm_usage("gpt-6.2-astra (OpenAI fallback)", 1, 1, 0, 19.5, task="openai-fallback:heavy",
                              run_id="compare_20261229T000000Z_openai-top_a")     # not of today's brake
    assert openai_llm.ready()
    with pytest.raises(free_llm.GeminiQuotaOutage):
        free_llm.call("s", "p", Out)
    assert state.openai.asked == [] and openai_tier.resting(openai_tier.HEAVY, state.db) == ""


def test_no_brake_that_can_be_chosen_is_below_one_writing_request_and_the_page_says_when_one_is(second, monkeypatch):
    db = second.db
    assert openai_tier.writing_hold() == pytest.approx((16000 + openai_llm.REASONING_RESERVE_TOKENS) * 40 / 1e6)
    assert openai_tier.BRAKE_RANGE[0] >= openai_tier.writing_hold()
    assert "Not changed" in openai_tier.answer(db, "v2.openaiset", "brake 1")[0]
    assert "less than one writing request" not in openai_tier.screen(db)[0]
    monkeypatch.setitem(openai_llm.PRICES, TOP, ((8.00, 0.40, 200.00, 10.00, 20.00),) * 2)   # a dearer top model
    assert openai_tier.writing_hold() > openai_tier.brake(db)
    for page in (openai_tier.screen(db)[0], claude_first.screen(db)[0]):
        assert "The day's brake of $5.00 is less than one writing request of gpt-6.2-astra is held at ($8.20" in page


# ------------------------------------------------------------------ 5: any failure of OpenAI's is Gemini's call
def test_a_failure_that_is_no_llm_error_still_moves_the_call_to_gemini(second, monkeypatch):
    def schema_cannot_be_held(schema):
        raise TypeError("Object of type set is not JSON serializable")
    monkeypatch.setattr(openai_llm, "text_format", schema_cannot_be_held)
    assert free_llm.call("s", "p", Out).note == "gemini" and second.openai.asked == []


def test_a_database_error_after_a_paid_answer_still_moves_the_call_to_gemini(second, monkeypatch):
    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr("src.ops.record_llm_call", locked)
    assert free_llm.call("s", "p", Out).note == "gemini"
    assert len(second.openai.asked) == 1 and len(second.gemini_asked) == 1


@pytest.mark.parametrize("stop", [JobCancelled("Cancelled by operator"), Spent("the limit of $5.00")])
def test_what_ends_the_job_is_never_swallowed_as_openais_failure(second, stop):
    def before(usd):
        raise stop
    token = llm.before_request.set(before)
    try:
        with pytest.raises(type(stop)):
            free_llm.call("s", "p", Out)
    finally:
        llm.before_request.reset(token)
    assert second.openai.asked == [] and second.gemini_asked == []
    from src.check_call import NotChecked
    assert set(free_llm._job_stops()) == {JobCancelled, Spent, NotChecked} and compare.Spent is Spent


def test_a_jobs_own_stop_before_the_request_starts_no_rest_for_openai(second):
    """trace_check.within's limit of time raises ProviderUnavailable before the request: no outage of OpenAI's."""
    def in_time(usd):
        raise llm.ProviderUnavailable("No provider gave the second fact check within 60 s.")
    token = llm.before_request.set(in_time)
    try:
        with pytest.raises(llm.ProviderUnavailable):
            openai_llm.structured("s", "p", Out)
    finally:
        llm.before_request.reset(token)
    assert second.openai.asked == [] and openai_tier.resting(openai_tier.HEAVY, second.db) == ""
    assert "last" not in json.loads(second.db.get_setting(openai_tier.STATE) or "{}")


# ------------------------------------------------------------------ 6: a cost that cannot be written keeps its hold
def _holds(db):
    with db._conn() as conn:
        return conn.execute("SELECT key, value FROM settings WHERE key LIKE 'openai:hold:%'").fetchall()


@pytest.mark.parametrize("answer", [None, "no usage", "timeout"])
def test_a_cost_that_could_not_be_written_stays_held_and_is_booked_at_the_most(second, monkeypatch, answer):
    db, write = second.db, second.db.record_llm_usages
    if answer == "no usage":
        second.use(openai_fake=FakeOpenAI(answer=SimpleNamespace(
            status="completed", error=None, incomplete_details=None, usage=None, output_text='{"ok": true}',
            output=[])))
    if answer == "timeout":
        second.use(openai_fake=FakeOpenAI(fail=_timeout()))

    def cannot(rows, *a, **k):
        if any("OpenAI" in row[0] for row in rows):
            raise sqlite3.OperationalError("database is locked")
        return write(rows, *a, **k)
    monkeypatch.setattr(db, "record_llm_usages", cannot)
    got = free_llm.call("s", "p", Out, max_tokens=1000)
    assert got.note == ("gemini" if answer == "timeout" else "")          # the answer is used all the same
    most = openai_tier.most(TOP, openai_llm.estimated_input_tokens("s", "p"),
                            1000 + openai_llm.REASONING_RESERVE_TOKENS)
    held = _holds(db)
    assert len(held) == 1 and float(held[0][1].split("|")[0]) == pytest.approx(most)   # not released: still counted
    assert openai_llm.month_spend() == 0
    monkeypatch.setattr(db, "record_llm_usages", write)
    with db._conn() as conn:                                               # ... and when it has run out
        conn.execute("UPDATE settings SET value = ? WHERE key = ?", (f"{most:.6f}|2000-01-01T00:00:00+00:00",
                                                                      held[0][0]))
    openai_tier.release(openai_tier.hold(0.01))
    assert _holds(db) == [] and openai_llm.month_spend() == pytest.approx(most)      # booked at the most


def test_a_request_that_was_never_served_releases_its_hold(second):
    second.use(openai_fake=FakeOpenAI(fail=_status_error(openai.RateLimitError, 429)))
    assert free_llm.call("s", "p", Out).note == "gemini"
    assert _holds(second.db) == [] and openai_llm.month_spend() == 0


# ------------------------------------------------------------------ 7: the price shown is the money the purse counts
def test_a_measurements_price_is_what_its_requests_are_held_at(second):
    reserve = openai_llm.REASONING_RESERVE_TOKENS
    hold = openai_eval.request_hold
    assert hold("pictures", TOP) == pytest.approx((4000 * 20 + (800 + reserve) * 40) / 1e6)
    assert hold("facts", TOP) == pytest.approx((75_500 * 20 + (2000 + reserve) * 40) / 1e6 + 5 * 0.01)
    assert hold("checker", TOP) == pytest.approx((14_000 * 20 + (8000 + reserve) * 40) / 1e6)
    assert hold("pictures", TOP) == pytest.approx(1.112)
    assert hold("facts", TOP) == pytest.approx(2.64)
    assert hold("checker", TOP) == pytest.approx(1.6)
    both = [TOP, SMALL]
    assert openai_eval.estimate("pictures", 10, both) == pytest.approx(
        10 * (hold("pictures", TOP) + hold("pictures", SMALL)))
    assert openai_eval.estimate("facts", 3, [TOP]) == pytest.approx(
        3 * (hold("facts", TOP) + openai_eval.GEMINI_SEARCH_USD))
    for kind, models in (("pictures", both), ("facts", both), ("checker", [TOP])):
        usd = openai_eval.estimate(kind, 4, models)
        limit = openai_eval.limit_for(kind, None, usd, models)
        assert limit >= usd + openai_eval.first_request(kind, models) > usd      # floored: the estimate and one hold
        assert openai_eval.limit_for(kind, 50.0, usd, models) == 50.0
        with pytest.raises(Refusal, match="cannot pay for the first request"):
            openai_eval.limit_for(kind, 1.0, usd, models)


def test_the_request_the_checker_sends_is_held_inside_the_price_shown(second):
    """The real hold of a request with the measurement's own room, against request_hold."""
    held = []

    def answer(kw):
        held.extend(float(v.split("|")[0]) for _, v in _holds(second.db))
        return _response()
    second.use(openai_fake=FakeOpenAI(answer=answer))
    with openai_tier.measuring():
        openai_llm.structured("s" * 3000, "p" * 30_000, Out, max_tokens=openai_eval.CHECK_ROOM, model=TOP)
        openai_eval._ask_openai(TOP, "s", ["Is it?", IMAGE, IMAGE], Out)
    assert held[0] <= openai_eval.request_hold("checker", TOP) and held[1] <= openai_eval.request_hold("pictures", TOP)
    assert second.openai.asked[1]["max_output_tokens"] == openai_eval.PICTURE_ROOM + openai_llm.REASONING_RESERVE_TOKENS


def test_a_job_that_cannot_pay_for_its_first_request_refuses_before_anything_is_spent(second, tmp_path, monkeypatch):
    from src.bot_identity import DEVELOPMENT_BOT_ID
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:x")
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION] * 10, 0))
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 60.0)
    asked = []
    monkeypatch.setattr(free_llm, "billed", lambda ask, what, task_class="heavy", **k: asked.append(what))
    why = r"A limit of \$1.00 cannot pay for the first request: one is held at up to \$2.67 "
    with pytest.raises(Refusal, match=why):
        openai_eval.screen(second.db, "facts max 1")
    with pytest.raises(Refusal, match="cannot pay for the first request"):
        work = {"models": [TOP]}
        work["confirmed"] = openai_eval._agreement(second.db, "facts", work, 1.0)
        openai_eval.job(None, second.db, "facts", work, 1.0)
    assert asked == [] and second.openai.asked == []
    assert not (tmp_path / "data" / "evals" / "openai_facts").exists()
    text, buttons = openai_eval.screen(second.db, "facts")
    usd = openai_eval.estimate("facts", 10, openai_eval.models())
    assert f"At most <b>${usd:.2f}</b>" in text and "a guess" not in text
    limit = float(re.search(r"It stops before \$(\d+\.\d\d)", text)[1])
    assert limit >= usd + openai_eval.first_request("facts", openai_eval.models())
    started = []
    second.db.record_llm_usage("gpt-6.2-astra (OpenAI fallback)", 1, 1, 0, 59.0, task="openai-fallback:heavy",
                               run_id="eval_x")                         # the cap leaves $1: less than one request
    with pytest.raises(Refusal, match="OpenAI's cap leaves"):
        openai_eval.answer(second.db, "v2.openaigo", buttons[0][0]["callback_data"].partition(":")[2],
                           lambda *a: started.append(a))
    assert started == []


# ------------------------------------------------------------------ 8b: Gemini's failed request is nobody's fault
def _picture_rows(gemini, model, gaps=0):
    rows = [{"task": "label", "agree": {"gemini": g, TOP: m}, "no_answer": []}
            for g, m in zip(gemini, model, strict=True)]
    return rows + [{"task": "label", "agree": {"gemini": False, TOP: True}, "no_answer": ["gemini"]}] * gaps


def test_a_picture_case_gemini_gave_no_answer_to_counts_against_nobody():
    for mark in (openai_eval.PICTURES_MARK, openai_eval.FACTS_MARK):
        assert "counts against nobody" in mark and "more than 1 such" in mark
    yes = [True] * 10
    got = openai_eval.picture_outcome(_picture_rows(yes, yes, gaps=1))["label"]
    assert got == {"cases": 10, "gemini": 10, "gemini_no_answer": 1, "models": {TOP: {"agreed": 10, "verdict": "pass"}}}
    behind = openai_eval.picture_outcome(_picture_rows(yes, [True] * 9 + [False], gaps=1))["label"]
    assert behind["models"][TOP] == {"agreed": 9, "verdict": "fail"}     # Gemini's gap is not Gemini's miss
    two = openai_eval.picture_outcome(_picture_rows(yes, yes, gaps=2))["label"]
    assert two["models"][TOP]["verdict"] == "not decided" and two["gemini_no_answer"] == 2
    short = openai_eval.picture_outcome(_picture_rows(yes[:9], yes[:9], gaps=1))["label"]
    assert short["models"][TOP]["verdict"] == "not decided"              # nine left: too few
    assert openai_eval.decide(10, 10, 10, 2) == "not decided" and openai_eval.decide(10, 10, 10, 1) == "pass"


def test_a_question_geminis_search_failed_on_counts_against_nobody(second, tmp_path, monkeypatch):
    def rows(gemini, model, gaps=0):
        asked = [{"grade": {"gemini": g, TOP: m}} for g, m in zip(gemini, model, strict=True)]
        return asked + [{"grade": {"gemini": "no answer", TOP: "correct"}, "no_answer": ["gemini"]}] * gaps
    good = ["correct"] * 10
    got = openai_eval.fact_outcome(rows(good, good, gaps=1))
    assert got["gemini"] == {"correct": 10, "wrong": 0, "unsupported": 0, "no_answer": 1}
    assert got[TOP] == {"correct": 10, "wrong": 0, "unsupported": 0, "verdict": "pass"}
    assert openai_eval.fact_outcome(rows(good, good[:9] + ["wrong"], gaps=1))[TOP]["verdict"] == "fail"
    assert openai_eval.fact_outcome(rows(good, good, gaps=2))[TOP]["verdict"] == "not decided"
    assert openai_eval.fact_outcome(rows(good[:9], good[:9], gaps=1))[TOP]["verdict"] == "not decided"
    from src import gemini

    def out(ask, what, task_class="heavy", **k):
        raise gemini.GeminiError("HTTP 503")
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION], 0))
    monkeypatch.setattr(free_llm, "billed", out)
    monkeypatch.setattr(openai_llm, "searched", lambda system, prompt, model=None, **k: (
        "ANSWER: 1518", ["https://example.org/p"]))
    where = tmp_path / "out"
    where.mkdir()
    said = openai_eval.run_facts(second.db, {"models": [TOP]}, SimpleNamespace(between=lambda: None), where)
    row = json.loads((where / "rows.json").read_text(encoding="utf-8"))[0]
    assert row["grade"] == {"gemini": "no answer", TOP: "correct"} and row["no_answer"] == ["gemini"]
    assert "0 correct, 0 wrong, 0 unsupported, and no answer to 1 more, left out for both" in said
    assert "UNVERIFIED" in said                                           # the result says it too


# ------------------------------------------------------------------ 8c: one answer, on its ANSWER line
def test_an_answer_without_its_line_or_with_two_candidates_is_wrong():
    cited = ["https://example.org/p"]
    assert openai_eval.grade(QUESTION, "It began in 1518, the page says.", cited) == "wrong"       # no ANSWER line
    assert openai_eval.grade(QUESTION, "ANSWER: 1518 or 1519", cited) == "wrong"                   # two candidates
    assert openai_eval.grade(QUESTION, "ANSWER: 1517-1518", cited) == "wrong"
    assert openai_eval.grade(QUESTION, "ANSWER: 1518 (some say 1519)", cited) == "wrong"
    assert openai_eval.grade(QUESTION, "ANSWER: 1518\nOthers give 1519.", cited) == "correct"      # the line decides
    assert openai_eval.grade(QUESTION, "answer: July 1518", cited) == "correct"
    span = {"accept": [r"\b1404\b.*\b1438\b"]}
    assert openai_eval.grade(span, "ANSWER: 1404 to 1438", cited) == "correct"                     # a span: one answer
    assert openai_eval.grade(span, "ANSWER: 1404 to 1438, or 1450", cited) == "wrong"
    nine = {"accept": [r"\b(9|nine)\b"]}
    assert openai_eval.grade(nine, "ANSWER: nine hikers", []) == "unsupported"
    assert openai_eval.grade(nine, "ANSWER: 9 or 10", cited) == "wrong"
    assert "no second figure" in openai_eval.FACT_SYSTEM and "no other number" in openai_eval.FACTS_MARK
    about = json.loads((ROOT / "data" / "openai_fact_questions.json").read_text(encoding="utf-8"))["about"]
    assert "no other number outside what the pattern matched" in about


# ------------------------------------------------------------------ 8d: the set's sha256 is in the pass-mark record
def test_the_picture_sets_sha256_is_in_the_pass_mark_record(second, tmp_path, monkeypatch):
    import hashlib
    cases = [{"id": f"c{n}", "task": "label", "pictures": ["run_7/photos/a.jpg"], "label": "the gate",
              "caption": "A gate", "expected": "yes"} for n in range(10)]
    run = _picture_set(tmp_path, monkeypatch, cases)
    monkeypatch.setattr(openai_eval, "_dev_only", lambda: None)
    monkeypatch.setattr(openai_eval, "_ask_gemini", lambda system, content, schema: schema(shows="yes", reason="r"))
    monkeypatch.setattr(openai_eval, "_ask_openai", lambda model, system, content, schema, max_tokens=800: schema(
        shows="yes", reason="r"))
    set_file = openai_eval.folder("pictures") / openai_eval.SET
    digest = hashlib.sha256(set_file.read_bytes()).hexdigest()
    text, _ = openai_eval.screen(second.db, f"pictures {run}")
    assert f"sha256 <code>{digest}</code>" in text
    asked = {"folders": [str(run)], "models": [TOP], "set_sha256": digest}
    asked["resolved"] = openai_eval._pictures([{**c, "paths": [run / "photos/a.jpg"]} for c in cases])
    asked["confirmed"] = openai_eval._agreement(second.db, "pictures", asked, 50.0)
    openai_eval.job(None, second.db, "pictures", asked, 50.0)
    where = next(p for p in openai_eval.folder("pictures").glob("*") if p.is_dir())
    assert f"The fixed answers: set.json, sha256 {digest}" in (where / "pass_mark.md").read_text(encoding="utf-8")
    assert json.loads((where / "outcome.json").read_text(encoding="utf-8"))["set_sha256"] == digest
    set_file.write_text(set_file.read_text(encoding="utf-8").replace('"yes"', '"no"'), encoding="utf-8")
    with pytest.raises(Refusal, match="set.json changed since you were asked"):       # the answers were moved
        openai_eval.job(None, second.db, "pictures", asked, 50.0)


# ------------------------------------------------------------------ 10: a Facebook text post, the last tier only
def test_a_facebook_text_post_keeps_rc103s_last_tier_and_is_never_second_in_line(second):
    """An intended exclusion from the second position (openai_tier.LAST_TIER_ONLY): in rc103 the last tier took it
    where OPENAI_FALLBACK was on, and it still does; before Gemini it does not go to OpenAI."""
    assert openai_tier.LAST_TIER_ONLY == {"fb_text_post"} and not openai_tier.LAST_TIER_ONLY & openai_tier.ALLOWED
    assert openai_tier.refused("fb_text_post") == ""
    assert "last tier only" in openai_tier.refused("fb_text_post", second=True)
    assert openai_tier.refused("fb_text_post", pictures=True)
    with llm.task("fb_text_post"):
        assert free_llm.call("s", "p", Out).note == "gemini"             # Claude out: Gemini, not OpenAI
    assert second.openai.asked == [] and len(second.gemini_asked) == 1
    second.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    with llm.task("fb_text_post"):
        assert free_llm.call("s", "p", Out, effort="low", max_tokens=2000).ok        # Gemini failed too: the last tier
    assert len(second.openai.asked) == 1
    from src import fb_text_post
    import inspect
    assert inspect.signature(fb_text_post._write).parameters["label"].default == "fb_text_post"


# ------------------------------------------------------------------ 11, 12: pictures in any sequence; gpt names
def test_a_picture_is_seen_in_any_sequence_and_never_sent_outside_a_measurement(second):
    for prompt in (["look:", IMAGE], ("look:", IMAGE), [IMAGE], (IMAGE,)):
        assert claude_first.has_pictures(prompt)
    for prompt in ("text", ["text", {"type": "text", "text": "t"}], None, {"type": "image"}, b"bytes", 7, ()):
        assert not claude_first.has_pictures(prompt)
    with llm.task("script_writing"):
        assert free_llm.call("s", ("look:", IMAGE), Out).note == "gemini"            # a tuple is guarded as a list
        with pytest.raises(openai_tier.NotAsked, match="not sent a picture outside a measurement"):
            openai_llm.structured("s", ("look:", IMAGE), Out)                         # whoever calls it
    assert second.openai.asked == [] and openai_tier.resting(openai_tier.HEAVY, second.db) == ""
    with openai_tier.measuring():
        assert openai_llm.structured("s", ("look:", IMAGE), Out, model=TOP).ok
    assert second.openai.asked[0]["input"][0]["content"][1]["type"] == "input_image"


def test_a_name_that_starts_with_gpt_is_openais_whatever_the_settings_name(second):
    assert openai_llm.wrote(["gpt-5.5-old"]) and openai_llm.wrote(["GPT-6-luna"]) and openai_llm.wrote([TOP])
    assert not openai_llm.wrote(["gemini-3.8-flash", "claude-opus-5-6"]) and not openai_llm.wrote(None)
    assert claude_first.provider("gpt-5.5-old") == "openai"


# ------------------------------------------------------------------ 13: the small things
def test_a_model_openai_does_not_have_names_its_setting_and_rests_alone(second):
    def answer(kw):
        if kw["model"] == SMALL:
            raise _status_error(openai.NotFoundError, 404, message="The model does not exist")
        return _response()
    state = second.use(openai_fake=FakeOpenAI(answer=answer))
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out, task_class="light").note == "gemini"
    last = json.loads(state.db.get_setting(openai_tier.STATE))["last"]
    assert "OPENAI_LIGHT_MODEL" in last["words"] and "(OPENAI_MODEL)" not in last["words"]
    assert openai_tier.resting_model(SMALL, state.db) == "model" and openai_tier.resting_model(TOP, state.db) == ""
    assert openai_tier.resting(openai_tier.HEAVY, state.db) == "" == openai_tier.resting(openai_tier.LIGHT, state.db)
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out).ok                           # the top model is asked as before
        assert free_llm.call("s", "p", Out, task_class="light").note == "gemini"     # the small one is not asked again
    assert [k["model"] for k in state.openai.asked] == [SMALL, TOP]
    assert openai_llm.settings_naming(TOP) == "OPENAI_MODEL" and "OPENAI_MID_MODEL" in openai_llm.settings_naming("x")
    openai_tier.answer(state.db, "v2.openaiset", "brake 6")              # a change of the settings asks it again
    assert openai_tier.resting_model(SMALL, state.db) == ""


def test_the_second_check_of_an_idea_by_openai_runs_as_its_own_task(second, monkeypatch):
    from src import idea_pool
    seen = []

    def takes(system, prompt, schema, role, task_class, failed, kwargs):
        seen.append((llm.current_task(), openai_tier.refused(llm.current_task()),
                     openai_tier.model_now(llm.current_task(), task_class)))
        return "verdict"
    monkeypatch.setattr(free_llm, "_openai_takes", takes)
    assert idea_pool._verdict("openai", [MID], "p") == "verdict"           # called by itself, outside any task
    assert seen == [("idea_check", "", MID)] and llm.current_task() != "idea_check"


def test_a_folder_with_a_space_in_its_path_can_be_named(tmp_path):
    spaced, plain = tmp_path / "run 7 final", tmp_path / "run_8"
    for folder in (spaced, plain):
        folder.mkdir()
        (folder / "script_metadata.json").write_text("{}", encoding="utf-8")
    assert openai_eval._folders(f'"{spaced}" {plain}') == [spaced, plain]
    assert openai_eval._folders(str(spaced)) == [spaced]                 # one path, typed without quotes
    assert openai_eval._folders("") == [] and openai_eval._words('a "b c" d') == ["a", "b c", "d"]
    with pytest.raises(Refusal, match="double quotes"):
        openai_eval._folders(f"{spaced} {plain}")
    assert openai_eval.stored_scripts(f'"{spaced}" {plain}', 5) == [spaced, plain]


def test_the_deployment_guide_lists_every_openai_setting():
    guide = (ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")
    source = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    for name in set(re.findall(r'os\.getenv\("(OPENAI_\w+)"', source)):
        assert f"`{name}`" in guide, name
    assert "/claude openai on" in guide and "pass_mark.json" in guide


# ====================================================================================================================
# Review round 2 (2026-12-29)
# ------------------------------------------------------------------ N1: a switch nobody set is rc103, and the cap
OUT = "free 429, billed 503"                                            # Gemini out: the last tier is asked


def test_with_a_switch_nobody_set_the_days_brake_does_not_count(unset):
    state = unset.use(gemini_error=GEMINI_FAILURES[OUT])
    _spend(state.db, 6.0, run_id="run_1")                               # above the $5 a day
    assert openai_tier.spent(state.db)[1] == pytest.approx(6.0) and openai_tier.brake(state.db) == 5
    assert not openai_tier.limited(state.db) and openai_tier.not_now(db=state.db) == "" and openai_llm.ready()
    openai_tier.release(openai_tier.hold(1.0))                          # no brake holds it
    page = openai_tier.screen(state.db)[0]
    assert "Today: $6.00 (the day's brake counts only once it is switched on)" in page
    assert "Room today" not in page and "today's brake" not in page
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out).ok                          # as rc103: asked until the cap is spent
    assert len(state.openai.asked) == 1
    _record()
    openai_tier.answer(state.db, *_confirmation(state.db))
    assert openai_tier.limited(state.db) and "brake" in openai_tier.not_now(db=state.db)
    with pytest.raises(openai_tier.OpenAIBudgetExceeded, match="brake for the day"):
        openai_tier.hold(0.01)
    openai_tier.answer(state.db, "v2.openaiset", "last")                # back to the last tier only: no brake again
    assert openai_tier.not_now(db=state.db) == "" and not openai_tier.limited(state.db)


@pytest.mark.parametrize("failure", [_timeout(), _status_error(openai.RateLimitError, 429),
                                     _status_error(openai.AuthenticationError, 401),
                                     _status_error(openai.NotFoundError, 404, message="The model does not exist")])
def test_with_a_switch_nobody_set_no_rest_follows_a_failure(unset, failure):
    """rc103 asked OpenAI on every call the tiers before it failed, whatever it had answered the time before."""
    state = unset.use(gemini_error=GEMINI_FAILURES[OUT], openai_fake=FakeOpenAI(fail=failure))
    for _ in range(2):
        with llm.task("script_writing"), pytest.raises(llm.LLMError):
            free_llm.call("s", "p", Out)
    assert len(state.openai.asked) == 2                                 # asked again at once
    assert openai_tier.not_now(db=state.db) == "" and openai_llm.ready()
    assert "Last error, 0 min ago" in openai_tier.screen(state.db)[0]   # kept for the page all the same
    assert "but not asked now" not in openai_tier.screen(state.db)[0]


def test_with_a_switch_nobody_set_calls_side_by_side_are_held_by_the_cap_alone(unset, monkeypatch):
    first, other = openai_tier.hold(3.0), openai_tier.hold(3.0)         # $6 under way: above the $5 a day, under $20
    assert first != other
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 7.0)
    with pytest.raises(openai_tier.DoesNotFit, match="cap for this month"):   # the one thing rc103 did not have
        openai_tier.hold(3.0)
    openai_tier.release(first)
    openai_tier.release(openai_tier.hold(3.0))


def test_a_cap_below_one_request_refuses_it_with_a_warning_on_the_page(unset, monkeypatch):
    """Chosen: the cap stays a limit nothing passes, so the request is not sent, and the page says so before anybody
    has to ask why OpenAI never answers."""
    state = unset.use(gemini_error=GEMINI_FAILURES[OUT])
    assert "Room this month for at most 12 more large writing requests: each is set aside at $1.64 and its input" in (
        openai_tier.screen(state.db)[0])
    assert "⚠️ No large writing request fits" not in openai_tier.screen(state.db)[0]
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 1.5)
    assert openai_llm.ready()                                           # the cap is not spent
    with llm.task("script_writing"), pytest.raises(free_llm.GeminiQuotaOutage) as raised:
        free_llm.call("s", "p", Out)
    assert raised.value is GEMINI_FAILURES[OUT] and state.openai.asked == []
    for page in (openai_tier.screen(state.db)[0], claude_first.screen(state.db)[0]):
        assert ("⚠️ No large writing request fits in what is left of this month's cap ($1.50 of $1.50): each is "
                "set aside at $1.64 and its input before it is sent") in page
        assert "OPENAI_MONTHLY_BUDGET_USD" in page
    with llm.task("script_writing"):                                    # a small request still fits, and is served
        assert free_llm.call("s", "p", Out, task_class="light", max_tokens=100, effort="low").note == ""
    assert len(state.openai.asked) == 1
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 20.0)
    _spend(state.db, 19.0 - openai_llm.month_spend(), run_id="run_1")   # the same when the month has used it up
    assert "month's cap ($1.00 of $20.00)" in openai_tier.screen(state.db)[0]


def test_with_a_switch_nobody_set_only_the_one_model_that_is_asked_needs_a_price(unset, monkeypatch):
    monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", "gpt-9-unpriced")
    assert openai_tier.not_now(db=unset.db) == "" and openai_llm.ready()
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-9-unpriced")
    assert "no price is known for gpt-9-unpriced" in openai_tier.not_now(db=unset.db)


def test_the_guide_and_the_module_list_what_differs_from_rc103_before_the_switch():
    guide = (ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")
    module = openai_tier.__doc__
    assert "keeps exactly that" not in guide and "what rc103 did and nothing more" not in module
    for said in ("these things differ from rc103", "A call with a picture in it", "search", "is set aside against",
                 "has no price for is not asked", "A job's own stop", "any OpenAI model wrote",
                 "counted only once OpenAI is switched on"):
        assert said in guide, said
    for said in ("What differs from rc103", "`refused`", "`hold`", "price table does not know", "before_request",
                 "openai_llm.wrote"):
        assert said in module, said


# ------------------------------------------------------------------ N2: on is tied to what was confirmed
def test_other_models_than_the_confirmed_ones_are_not_second_and_the_page_says_why(second, monkeypatch):
    db = second.db
    assert openai_tier.switched_for(db) == {"heavy": TOP, "light": SMALL, "mid": MID}
    assert openai_tier.not_second(db) == ""
    monkeypatch.setattr(config, "OPENAI_MODEL", MID)                    # priced, and never measured as the writer
    assert openai_tier.switch(db) == "on" and not openai_tier.second(db) and not openai_tier.on(db)
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out).note == "gemini"            # Claude out: Gemini, as with no switch
    assert second.openai.asked == [] and openai_tier.model_now("sound_plan", db=db) == MID
    for page in (openai_tier.screen(db)[0], claude_first.screen(db)[0]):
        assert "Now: <b>switched on, but the last tier only for now</b>" in page
        assert (f"⚠️ It was switched on for {TOP}, and {SMALL} for the small calls; the settings now name {MID}, "
                f"and {SMALL} for the small calls, which nobody confirmed. To put it right: put the old names "
                "back") in page
        assert "/claude openai compare" in page
    text, rows = openai_tier.screen(db)
    assert f"Writing and fact checks: {MID}" in text and f"Small tasks: {MID}" in text   # what answers now
    assert [b["callback_data"] for b in rows[0]] == ["v2.openaiask:", "v2.openaiset:off"]
    assert "Not turned on" in openai_tier.answer(db, "v2.openaion", "")[0]
    _record(heavy=MID, stamp="20261229T070000Z")                        # measured and passed: it asks to confirm
    assert "tap Turn OpenAI on to confirm the new ones" in openai_tier.screen(db)[0]
    assert not openai_tier.second(db)                                   # a PASS alone confirms nothing
    text, rows = openai_tier.answer(db, "v2.openaiask", "")
    assert "<b>Turn OpenAI on?</b>" in text
    assert "Turned on" in openai_tier.answer(db, *rows[0][0]["callback_data"].split(":", 1))[0]
    assert openai_tier.second(db) and openai_tier.switched_for(db) == {"heavy": MID, "light": SMALL, "mid": MID}
    monkeypatch.setattr(config, "OPENAI_MODEL", TOP)                    # and back: not what was confirmed last
    assert not openai_tier.second(db)
    with second.db._conn() as conn:                                     # a switch with no models kept is not second
        conn.execute("DELETE FROM settings WHERE key = ?", (openai_tier.SWITCHED_FOR,))
    assert not openai_tier.second(db) and "are not kept" in openai_tier.screen(db)[0]


def test_a_newer_fail_ends_second_in_line_and_a_newer_pass_brings_it_back(second):
    db = second.db
    _record("fail", stamp="20261229T080000Z")
    assert openai_tier.switch(db) == "on" and not openai_tier.second(db)
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out).note == "gemini"
    assert second.openai.asked == []
    page = openai_tier.screen(db)[0]
    assert "switched on, but the last tier only for now" in page
    assert (f"⚠️ The writer comparison 20261229T080000Z ended in a FAIL for {TOP}, and {SMALL} for the small "
            "calls. To put it right: run /claude openai compare on the test bot") in page
    assert "It cannot be switched on yet" not in page                   # said once
    second.use(gemini_error=GEMINI_FAILURES[OUT])
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out, task_class="light").ok      # the last tier still answers, on OPENAI_MODEL
    assert [k["model"] for k in second.openai.asked] == [TOP]
    _record("not decided", stamp="20261229T090000Z")                    # decides nothing
    assert not openai_tier.second(db)
    _record("pass", stamp="20261229T100000Z")
    assert openai_tier.second(db) and openai_tier.not_second(db) == ""
    assert "Now: <b>on</b>" in openai_tier.screen(db)[0]


# ------------------------------------------------------------------ N3: only a comparison's own folder is a record
def test_a_folder_that_is_not_named_by_its_time_is_no_record(unset):
    _record("pass", stamp="old-backup")                                 # sorts after every time by its letters
    assert "No writer comparison with OpenAI is recorded" in openai_tier.may_switch_on(unset.db)
    _record("fail", stamp="20261229T000000Z")
    assert "20261229T000000Z ended in a FAIL" in openai_tier.may_switch_on(unset.db)
    for name in ("20261229T000000Z copy", "x20261229T010000Z", "20261229T010000", "2026-12-29T010000Z", "latest"):
        _record("pass", stamp=name)
        assert "ended in a FAIL" in openai_tier.may_switch_on(unset.db), name
    _record("pass", stamp="20261229T010000Z")
    assert openai_tier.may_switch_on(unset.db) == ""


# ------------------------------------------------------------------ N4: this side's errors leave the earlier outage
@pytest.mark.parametrize("row", ["abc|2999-01-01T00:00:00+00:00", "|", "1.0.0|x", ""])
def test_a_hold_that_cannot_be_read_leaves_geminis_outage(tiers, row):
    state = tiers.use(gemini_error=GEMINI_FAILURES[OUT])
    with state.db._conn() as conn:
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES ('openai:hold:bad', ?, '2026')", (row,))
    with pytest.raises(openai_tier.NotAsked, match="a hold in its ledger cannot be read"):
        openai_tier.hold(0.01)
    with pytest.raises(free_llm.GeminiQuotaOutage) as raised:
        free_llm.call("s", "p", Out)
    assert raised.value is GEMINI_FAILURES[OUT] and state.openai.asked == []
    assert openai_tier.resting(openai_tier.HEAVY, state.db) == ""       # no outage of OpenAI's was noted
    assert "Room this month" in openai_tier.screen(state.db)[0]         # and the page still draws


def test_a_ledger_that_cannot_be_written_is_not_asked_and_starts_no_rest(second, monkeypatch):
    def locked(usd):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(openai_tier, "hold", locked)
    with pytest.raises(openai_tier.NotAsked, match="its ledger cannot be written"):
        openai_llm.structured("s", "p", Out)
    assert second.openai.asked == [] and openai_tier.resting(openai_tier.HEAVY, second.db) == ""
    assert "last" not in json.loads(second.db.get_setting(openai_tier.STATE) or "{}")


# ------------------------------------------------------------------ N5: the page says what the brake leaves room for
def test_the_page_says_how_many_large_requests_the_brake_and_the_cap_still_leave_room_for(second):
    db = second.db
    one = openai_tier.writing_hold()
    assert one == pytest.approx(1.64) and openai_tier.room(db) == (12, 3)
    page = openai_tier.screen(db)[0]
    assert ("Room today for at most 3 more large writing requests: a new one starts only while $3.36 or less of the "
            "$5.00 is spent or under way, so that none can pass the brake.") in page
    assert "Room this month for at most 12 more large writing requests" in page
    _spend(db, 1.25, run_id="run_1")
    assert openai_tier.room(db) == (11, 2) and "at most 2 more large writing requests" in claude_first.screen(db)[0]
    held = openai_tier.hold(one)                                        # one under way counts as the hold counts it
    assert openai_tier.room(db) == (10, 1) and "at most 1 more large writing request:" in openai_tier.screen(db)[0]
    openai_tier.release(held)
    _spend(db, 2.2, run_id="run_1")                                     # $3.45 of $5.00: less than one hold is left
    assert openai_tier.room(db) == (10, 0)
    page = openai_tier.screen(db)[0]
    assert ("⚠️ No large writing request fits under today's brake any more: a new one starts only while $3.36 or "
            "less of the $5.00 is spent or under way. The next tier takes each. A higher brake makes room.") in page
    assert "Today: $3.45 of $5.00" in page and "but not asked now" not in page
    with pytest.raises(openai_tier.DoesNotFit):                         # and so the hold decides
        openai_tier.hold(one)
    openai_tier.release(openai_tier.hold(1.5))                          # a smaller one still fits
    openai_tier.answer(db, "v2.openaiset", "brake 9")
    assert openai_tier.room(db) == (10, 3)
    for n in range(4):                                                  # the number is the most that fit: as holds
        if n < 3:
            openai_tier.hold(one)
        else:
            with pytest.raises(openai_tier.DoesNotFit):
                openai_tier.hold(one)
    openai_tier.answer(db, "v2.openaiset", "off")
    assert "Room" not in openai_tier.screen(db)[0]


# ------------------------------------------------------------------ N6: the draft too is the development bot's
def test_the_picture_draft_is_refused_on_the_production_bot_whatever_the_environment_says(tiers, tmp_path, monkeypatch):
    from src.bot_identity import DEVELOPMENT_BOT_ID, PRODUCTION_BOT_ID
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    run = tmp_path / "run_7"
    (run / "photos").mkdir(parents=True)
    (run / "photos" / "a.jpg").write_bytes(b"x")
    for environment, bot in (("development", PRODUCTION_BOT_ID), ("production", DEVELOPMENT_BOT_ID),
                             ("production", PRODUCTION_BOT_ID), ("development", "")):
        monkeypatch.setattr(config, "RELIC_ENVIRONMENT", environment)
        monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{bot}:x")
        with pytest.raises(Refusal, match="development bot only"):
            openai_eval.screen(tiers.db, f"pictures draft {run}")
    assert not openai_eval.folder("pictures").exists()
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:x")
    assert "1 empty cases" in openai_eval.screen(tiers.db, f"pictures draft {run}")[0]


# ------------------------------------------------------------------ N7: the set is read once, and that is hashed
def test_the_picture_set_is_read_once_and_its_sha256_is_of_what_was_asked(second, tmp_path, monkeypatch):
    import hashlib
    cases = [{"id": f"c{n}", "task": "label", "pictures": ["run_7/photos/a.jpg"], "label": "the gate",
              "caption": "A gate", "expected": "yes"} for n in range(10)]
    run = _picture_set(tmp_path, monkeypatch, cases)
    set_file = openai_eval.folder("pictures") / openai_eval.SET
    first = set_file.read_bytes()
    moved = first.replace(b'"yes"', b'"no"')
    reads, read_bytes, read_text = [], Path.read_bytes, Path.read_text

    def counted(real):
        def read(self, *a, **k):
            got = real(self, *a, **k)
            if self.name == openai_eval.SET:
                reads.append(self)
                set_file.write_bytes(moved if got in (first, first.decode()) else first)   # it changes under the reader
            return got
        return read
    monkeypatch.setattr(Path, "read_bytes", counted(read_bytes))
    monkeypatch.setattr(Path, "read_text", counted(read_text))
    monkeypatch.setattr(openai_eval, "_dev_only", lambda: None)
    expected = []
    monkeypatch.setattr(openai_eval, "_ask_gemini", lambda system, content, schema: schema(shows="yes", reason="r"))
    monkeypatch.setattr(openai_eval, "_ask_openai", lambda model, system, content, schema, max_tokens=800: schema(
        shows="yes", reason="r"))
    monkeypatch.setattr(openai_eval, "agrees", lambda case, got: expected.append(case["expected"]) or True)
    text, _ = openai_eval.screen(second.db, f"pictures {run}")
    assert len(reads) == 1 and f"sha256 <code>{hashlib.sha256(first).hexdigest()}</code>" in text
    reads.clear()
    set_file.write_bytes(first)
    asked = {"folders": [str(run)], "models": [TOP], "set_sha256": hashlib.sha256(first).hexdigest()}
    asked["resolved"] = openai_eval._pictures([{**c, "paths": [run / "photos/a.jpg"]} for c in cases])
    asked["confirmed"] = openai_eval._agreement(second.db, "pictures", asked, 50.0)
    openai_eval.job(None, second.db, "pictures", asked, 50.0)
    assert len(reads) == 1                                              # one reading for the whole job
    where = next(p for p in openai_eval.folder("pictures").glob("*") if p.is_dir())
    digest = hashlib.sha256(first).hexdigest()                          # of the answers that were asked against
    assert set(expected) == {"yes"} and len(expected) == 20
    assert json.loads(read_text(where / "outcome.json", encoding="utf-8"))["set_sha256"] == digest
    assert f"sha256 {digest}" in read_text(where / "pass_mark.md", encoding="utf-8")
    assert not hasattr(openai_eval, "set_digest")                       # no second reading to take a sha256 from


# ------------------------------------------------------------------ N8: one home for "OpenAI wrote it"
def test_whether_openai_wrote_is_decided_in_one_place(tiers, monkeypatch):
    from src import idea_pool, script_engine
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "gemini-3.6-flash")
    assert ("openai", [TOP]) in idea_pool.second_models(["gemini-3.8-flash"])
    for writer in ("gpt-5.5-old", "GPT-6-luna", MID):                   # an OpenAI model the settings do not name now
        assert "openai" not in dict(idea_pool.second_models([writer])), writer
    note = script_engine.models_note({"writer": ["gpt-5.5-old"], "second_check": ["gemini-3.6-flash"]})
    assert "written by OpenAI (gpt-5.5-old)" in note
    source = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "src").glob("*.py")}
    used = sorted(name for name, text in source.items() if "is_openai_model(" in text)
    assert used == ["openai_llm.py"]                                    # elsewhere: openai_llm.wrote
    assert source["openai_llm.py"].count("is_openai_model(") == 2      # its definition, and wrote()


def _confirmation(db):
    _, rows = openai_tier.ask(db)
    return rows[0][0]["callback_data"].split(":", 1)


@pytest.mark.parametrize("change", ["writer", "ideas", "small", "price", "cap", "brake", "environment", "no prompt"])
def test_old_confirmation_never_enables_terms_that_were_not_shown(unset, monkeypatch, change):
    db = unset.db
    _record()
    command, receipt = _confirmation(db)
    if change == "writer":
        monkeypatch.setattr(config, "OPENAI_MODEL", MID)
        _record(heavy=MID, stamp="20261229T233500Z")
    if change == "ideas":
        monkeypatch.setattr(config, "OPENAI_MID_MODEL", TOP)
    if change == "small":
        monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", MID)
        _record(light=MID, stamp="20261229T233500Z")
    if change == "price":
        monkeypatch.setitem(openai_llm.PRICES, MID, openai_llm.PRICES[TOP])
    if change == "cap":
        monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 15)
    if change == "brake":
        db.set_setting(openai_tier.BRAKE, "4")
    if change == "environment":
        monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "isolated")
    if change == "no prompt":
        receipt = ""
    assert not openai_tier.may_switch_on(db)
    controller = control.make_command_handler(db, lambda: None, lambda: "started")
    controller(command, receipt)
    assert not openai_tier.second(db) and openai_tier.switch(db) == ""
    assert not openai_tier.switched_for(db)


def test_new_confirmation_is_one_use_even_after_switching_back_off(unset, monkeypatch):
    db = unset.db
    _record()
    command, receipt = _confirmation(db)
    assert len((command + ":" + receipt).encode()) <= 64
    openai_tier.answer(db, command, receipt)
    assert openai_tier.second(db)
    openai_tier.answer(db, "v2.openaiset", "off")
    openai_tier.answer(db, command, receipt)
    assert openai_tier.switch(db) == "off"
    openai_tier.answer(db, *_confirmation(db))
    assert openai_tier.second(db)
    monkeypatch.setattr(config, "OPENAI_MID_MODEL", TOP)
    assert not openai_tier.second(db)


@pytest.mark.parametrize("stamp", ["20261299T299999Z", "20270229T230000Z", "20261229T240000Z", "20261229T235960Z"])
def test_folders_with_impossible_timestamps_cannot_reverse_a_failure(unset, stamp):
    _record(verdict="fail", stamp="20261229T010000Z")
    _record(stamp=stamp)
    assert "ended in a FAIL" in openai_tier.may_switch_on(unset.db)


@pytest.mark.parametrize("bad", ["-4.00|2099-01-01T00:00:00+00:00", "nan|a", "-inf|a", "2", "3|soon",
                                 "1|2026-12-29T00:00:00", "0.00|2099-01-01T00:00:00+00:00"])
def test_invalid_reservations_cannot_release_room_or_change_the_ledger(unset, bad):
    db = unset.db
    db.set_setting(openai_tier.HOLD + "old", bad)
    with pytest.raises(openai_tier.NotAsked):
        openai_tier.hold(0.01)
    assert openai_tier.room(db)[0] == 0
    assert db.get_setting(openai_tier.HOLD + "old") == bad
    assert openai_llm.month_spend() == 0


@pytest.mark.parametrize("model", [TOP, MID, SMALL, "gpt-6-luna"])
@pytest.mark.parametrize("tokens", [1000, 400_000])
def test_reservation_covers_the_highest_valid_cache_price(model, tokens):
    usage = _usage(tokens, 100)
    usage.input_tokens_details.cache_write_tokens = tokens
    assert openai_tier.most(model, tokens, 100) >= openai_llm.call_cost(model, usage)


@pytest.mark.parametrize("usage", [SimpleNamespace(), _usage(0, 0), _usage(-1, 30), _usage(1200, -1),
                                   _usage(45, 20, cached=60), SimpleNamespace(input_tokens=15)])
def test_a_malformed_usage_reply_cannot_clear_its_spending_hold(second, usage):
    second.use(openai_fake=FakeOpenAI(answer=_response(usage=usage)))
    result = free_llm.call("s", "p", Out, max_tokens=1000)
    assert result.ok and len(_holds(second.db)) == 1
    assert openai_llm.month_spend() == 0


@pytest.mark.parametrize("action", ["dismiss", "new question", "switch", "pass withdrawn", "expired"])
def test_answer_belongs_to_the_current_open_question_only(unset, action, monkeypatch):
    db = unset.db
    _record()
    handler = control.make_command_handler(db, lambda: None, lambda: "started")
    _, buttons = handler("v2.openaiask", "")
    command, token = buttons[0][0]["callback_data"].split(":", 1)
    if action == "dismiss":
        handler(*buttons[1][0]["callback_data"].split(":", 1))
    if action == "new question":
        new = _confirmation(db)
    if action == "switch":
        handler("v2.openaiset", "off")
        handler("v2.openaiset", "last")
    if action == "pass withdrawn":
        _record(verdict="fail", stamp="20261230T010000Z")
        handler(command, token)
        assert not openai_tier.second(db)
        _record(stamp="20261230T020000Z")
    if action == "expired":
        now = openai_tier.time.time()
        monkeypatch.setattr(openai_tier.time, "time", lambda: now + 301)
    assert not openai_tier.may_switch_on(db)
    handler(command, token)
    assert not openai_tier.second(db)
    if action == "new question":
        handler(*new)
        assert openai_tier.second(db)


def test_missing_usage_after_a_real_answer_still_keeps_the_hold(second):
    reply = _response()
    reply.usage = None
    second.use(openai_fake=FakeOpenAI(answer=reply))
    assert free_llm.call("s", "p", Out, max_tokens=1000).ok
    assert len(_holds(second.db)) == 1 and openai_llm.month_spend() == 0


def test_impossible_record_spelling_does_not_preempt_a_newer_failure(unset):
    _record(verdict="fail", stamp="20261230T000000Z")
    _record(stamp="２０２６1228T000000Z")
    assert "ended in a FAIL" in openai_tier.may_switch_on(unset.db)


@pytest.mark.parametrize("switch", ["off", "last"])
def test_explicitly_keeping_the_current_switch_cancels_a_pending_yes(unset, switch):
    db = unset.db
    _record()
    openai_tier.answer(db, "v2.openaiset", switch)
    command, token = _confirmation(db)
    openai_tier.answer(db, "v2.openaiset", switch)
    openai_tier.answer(db, command, token)
    assert not openai_tier.second(db)


@pytest.mark.parametrize("value", ["nan", "inf", "-1", "51", "9.5", "0", "oops"])
def test_an_invalid_daily_limit_keeps_the_switch_closed_and_repairable(second, value):
    db = second.db
    db.set_setting(openai_tier.BRAKE, value)
    assert openai_tier.not_now(db=db)
    text, _ = openai_tier.screen(db)
    assert "invalid" in text.lower() and "brake" in text
    with pytest.raises((openai_tier.NotAsked, openai_tier.OpenAIBudgetExceeded)):
        openai_tier.hold(.001)
    assert _holds(db) == []
    openai_tier.answer(db, "v2.openaiset", "brake 5")
    assert openai_tier.brake(db) == 5 and not openai_tier.not_now(db=db)


@pytest.mark.parametrize("bad", ["zero output", "total", "reasoning", "negative reasoning", "false total"])
def test_impossible_output_usage_never_releases_the_reservation(second, bad):
    usage = _usage(1000, 0 if bad == "zero output" else 100)
    if bad in ("reasoning", "negative reasoning"):
        usage.output_tokens_details.reasoning_tokens = 25000 if bad == "reasoning" else -1
    elif bad in ("total", "false total"):
        usage.total_tokens = 26000 if bad == "total" else False
    second.use(openai_fake=FakeOpenAI(answer=_response(usage=usage)))
    assert free_llm.call("s", "p", Out, max_tokens=1000).ok
    assert len(_holds(second.db)) == 1 and openai_llm.month_spend() == 0


@pytest.mark.parametrize("prefix", ["eval", "compare"])
def test_missing_usage_counts_against_the_same_job_before_and_after_expiry(second, prefix):
    from src.run_cost import run_context

    db = second.db
    stamp = "20261230T172800Z"
    who = f"{prefix}_{stamp}_facts"
    purse = (openai_eval._Purse if prefix == "eval" else compare.Purse)(db, stamp, 2.75)
    answer = _response()
    answer.usage = None
    second.use(openai_fake=FakeOpenAI(answer=answer))
    with run_context(who), openai_tier.measuring(TOP), purse.watched():
        assert openai_llm.structured("s", "p", Out, max_tokens=1000, model=TOP).ok
    [(key, hold)] = _holds(db)
    amount = float(hold.split("|")[0])
    assert amount > 0 and purse.used() == pytest.approx(amount)
    with pytest.raises(Spent):
        purse.before(2.75 - amount / 2)
    with db._conn() as conn:
        conn.execute("UPDATE settings SET value = ? WHERE key = ?", (f"{amount}|2000-01-01T00:00:00+00:00", key))
    openai_tier.hold(0.0)
    assert not _holds(db) and purse.used() == pytest.approx(amount)
    assert openai_tier.spent(db) == pytest.approx((amount, 0))
    with db._conn() as conn:
        assert conn.execute("SELECT run_id FROM llm_usage WHERE cost_usd>0").fetchone()[0] == who


def test_booking_a_response_and_ending_its_reservation_are_atomic(second):
    db = second.db
    with db._conn() as conn:
        conn.execute("CREATE TRIGGER cannot_end BEFORE DELETE ON settings WHEN OLD.key LIKE 'openai:hold:%' "
                     "BEGIN SELECT RAISE(ABORT, 'simulated interruption'); END;")
    assert free_llm.call("s", "p", Out, max_tokens=1000).ok
    assert len(_holds(db)) == 1 and openai_llm.month_spend() == 0


@pytest.mark.parametrize("old", ["19.99|2099-01-01T00:00:00+00:00", "corrupt"])
@pytest.mark.parametrize("step", ["question", "confirmed", "worker"])
def test_existing_holds_block_billed_comparison_work_even_before_gemini(second, monkeypatch, old, step):
    from src.bot_identity import DEVELOPMENT_BOT_ID
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:test")
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 20.0)
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION] * 3, 0))
    started = []
    monkeypatch.setattr(free_llm, "billed", lambda *a: pytest.fail("billed Gemini request attempted"))
    db = second.db
    if step != "question":
        _, rows = openai_eval.screen(db, "facts max 2.75")
        command, token = rows[0][0]["callback_data"].split(":", 1)
        if step == "worker":
            openai_eval.answer(db, command, token, lambda *a: started.append(a))
    db.set_setting(openai_tier.HOLD + "pending", old)
    with pytest.raises(Refusal):
        if step == "question":
            openai_eval.screen(db, "facts max 2.75")
        elif step == "confirmed":
            openai_eval.answer(db, command, token, lambda *a: started.append(a))
        else:
            openai_eval.job(None, db, *started[0])
    assert len(started) == int(step == "worker") and second.openai.asked == []


@pytest.mark.parametrize("change", ["to plain", "from plain", "writer", "ideas", "small", "price"])
def test_comparison_confirmations_bind_their_actual_arms(second, monkeypatch, change):
    monkeypatch.setattr(compare, "_allowed", lambda: None)
    monkeypatch.setattr(compare, "_ready", lambda db, ids, limit: [{"title": i} for i in ids])
    with compare.with_arms(None if change == "from plain" else compare.openai_arms()):
        _, rows = compare.screen(second.db, "a b")
        token = rows[0][0]["callback_data"].partition(":")[2]
    if change == "writer":
        monkeypatch.setattr(config, "OPENAI_MODEL", MID)
    if change == "ideas":
        monkeypatch.setattr(config, "OPENAI_MID_MODEL", TOP)
    if change == "small":
        monkeypatch.setattr(config, "OPENAI_LIGHT_MODEL", MID)
    if change == "price":
        monkeypatch.setitem(openai_llm.PRICES, TOP, openai_llm.PRICES[MID])
    with compare.with_arms(None if change == "to plain" else compare.openai_arms()):
        with pytest.raises(Refusal):
            compare.confirmed(second.db, token)


@pytest.mark.parametrize("mode", ["terms", "dismiss", "queue"])
def test_change_of_terms_or_dismissal_stops_a_queued_measurement(second, monkeypatch, mode):
    from src.bot_identity import DEVELOPMENT_BOT_ID
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:test")
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION] * 3, 0))
    monkeypatch.setattr(free_llm, "billed", lambda *a: pytest.fail("comparison was no longer authorised"))
    started = []
    db = second.db
    _, rows = openai_eval.screen(db, "facts max 2.75")
    command, token = rows[0][0]["callback_data"].split(":", 1)
    if mode == "queue":
        openai_eval.answer(db, command, token, lambda *a: started.append(a))
    if mode == "dismiss":
        openai_tier.answer(db, *rows[1][0]["callback_data"].split(":", 1))
    else:
        monkeypatch.setattr(config, "OPENAI_MODEL", MID)
    with pytest.raises(Refusal):
        if mode == "queue":
            openai_eval.job(None, db, *started[0])
        else:
            openai_eval.answer(db, command, token, lambda *a: started.append(a))
    assert len(started) == int(mode == "queue") and second.openai.asked == []


@pytest.mark.parametrize("change", ["none", "stripped", "model", "limit", "search", "questions"])
def test_measured_job_checks_the_same_work_and_counts_unreported_replies(second, monkeypatch, change):
    """Replay a complete consent, queue and three-question evaluation, with a missing usage record."""
    from src.bot_identity import DEVELOPMENT_BOT_ID

    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:test")
    questions = [dict(QUESTION, id=f"q{n}") for n in range(3)]
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: (questions, 0))
    reply = _response(text="ANSWER: 1518")
    reply.usage = None
    second.use(openai_fake=FakeOpenAI(answer=reply))
    db = second.db
    charged = []

    def billed(*args):
        llm.before_request.get()(0.03)
        charged.append(0.03)
        db.record_llm_usage("Gemini test", 1, 1, 1, 0.03, task="facts")
        return "ANSWER: 1518", []

    monkeypatch.setattr(free_llm, "billed", billed)
    started = []
    _, rows = openai_eval.screen(db, "facts max 2.75")
    command, token = rows[0][0]["callback_data"].split(":", 1)
    openai_eval.answer(db, command, token, lambda *a: started.append(a))
    [(kind, asked, limit)] = started
    if change == "none":
        report, _ = openai_eval.job(None, db, kind, asked, limit)
        assert "It stopped early" in report
        holds = _holds(db)
        assert 0 < len(holds) == len(second.openai.asked) < 6 and 0 < len(charged) < 3
        assert sum(charged) + sum(float(v.split("|")[0]) for _, v in holds) <= limit
        return
    if change == "stripped":
        del asked["confirmed"]
    elif change == "model":
        asked["models"] = [MID]
    elif change == "limit":
        limit += 1.0
    elif change == "search":
        monkeypatch.setattr(openai_llm, "UNVERIFIED_WEB_SEARCH_PRICE", 0.009)
    elif change == "questions":
        questions[0]["question"] = "A new question?"
    with pytest.raises(Refusal):
        openai_eval.job(None, db, kind, asked, limit)
    assert not charged and not second.openai.asked


@pytest.mark.parametrize("case, cost", [
    ("write", .0402), ("split", .0302), ("plain", .0162), ("mixed", .0302),
    ("unreadable", None), ("invalid split", None), ("invalid cached", None),
    ("invalid reasoning", None), ("unknown reasoning", None), ("unknown writes", None),
])
def test_structured_or_mapping_usage_is_settled_once_or_left_pending(second, case, cost):
    usage = _usage(2000, 5)
    details = {"cache_write_tokens": 2000}
    usage.input_tokens_details = details
    if case in {"split", "mixed", "invalid split"}:
        details["cache_write_tokens_details"] = {"ttl_30m_tokens": 1000, "ttl_12h_tokens": 1000}
    if case == "split":
        usage = vars(usage)
    elif case == "plain":
        usage = {**vars(usage), "input_tokens_details": {"cached_tokens": 0}}
    elif case == "mixed":
        usage.input_tokens_details = SimpleNamespace(**details)
    elif case == "unreadable":
        usage.input_tokens_details = [details]
    elif case == "invalid split":
        details["cache_write_tokens_details"]["ttl_30m_tokens"] = 2000
    elif case == "invalid cached":
        details["cached_tokens"] = True
    elif case == "invalid reasoning":
        usage.output_tokens_details = {"reasoning_tokens": 6}
    elif case == "unknown reasoning":
        usage.output_tokens_details = "six"
    elif case == "unknown writes":
        details["cache_write_tokens_details"] = [1]
    second.use(openai_fake=FakeOpenAI(answer=_response(usage=usage)))
    with openai_tier.measuring(TOP):
        assert openai_llm.structured("s", "p", Out, max_tokens=1000, model=TOP).ok
    assert len(_holds(second.db)) == int(cost is None)
    assert openai_llm.month_spend() == pytest.approx(cost or 0.0)


@pytest.mark.parametrize("item", [{"type": "web_search_call"}, {"message": "count unknown"}])
def test_a_search_cost_is_counted_even_with_mapping_output(second, item):
    reply = _response(text="ANSWER: 1518")
    reply.output.insert(0, item)
    second.use(openai_fake=FakeOpenAI(answer=reply))
    with openai_tier.measuring(TOP):
        assert openai_llm.searched("s", "p", model=TOP)[0] == "ANSWER: 1518"
    if "type" in item:
        expected = openai_llm.call_cost(TOP, reply.usage) + openai_llm.UNVERIFIED_WEB_SEARCH_PRICE
        assert not _holds(second.db) and openai_llm.month_spend() == pytest.approx(expected)
    else:
        assert len(_holds(second.db)) == 1 and openai_llm.month_spend() == 0


@pytest.mark.parametrize("change", ["topics", "limit", "title", "sheet", "queued"])
def test_writer_comparison_preserves_the_agreement_shown_on_screen(second, monkeypatch, change):
    from src import fact_sheet, telegram_state

    db = second.db
    bank = {"a": "The gate", "b": "The canal"}
    facts = {"facts": ["alpha"]}
    monkeypatch.setattr(compare, "_allowed", lambda: None)
    monkeypatch.setattr(fact_sheet, "load", lambda *a, **k: facts)
    monkeypatch.setattr(compare, "_ready", lambda db, ids, limit: [{"id": i, "title": bank[i]} for i in ids])
    monkeypatch.setattr(compare, "job", lambda *a: pytest.fail("a different comparison started"))
    _, rows = openai_eval.screen(db, "compare a max 15")
    token = rows[0][0]["callback_data"].partition(":")[2]
    if change in {"topics", "limit"}:
        pending = telegram_state.take(db, compare.ASKED, token)
        pending[change] = ["b"] if change == "topics" else 35
        telegram_state.put(db, compare.ASKED, token, pending)
    if change == "title":
        bank["a"] = "Different topic"
    if change == "sheet":
        facts["facts"].append("beta")
    started = []
    with pytest.raises(Refusal):
        openai_eval.answer(db, openai_eval.CONFIRM, token, lambda *a: started.append(a))
        if change == "queued":
            bank["a"] = "New title"
            openai_eval.job(None, db, *started[0])
    assert len(started) == int(change == "queued")


@pytest.mark.parametrize("change", ["new file", "pixels", "metadata", "sheet"])
def test_a_queued_measurement_uses_only_the_data_behind_its_estimate(second, tmp_path, monkeypatch, change):
    from src import fact_sheet, trace_check

    monkeypatch.setattr(openai_eval, "_dev_only", lambda: None)
    bank = {"facts": ["unchanged"]}
    monkeypatch.setattr(fact_sheet, "load", lambda *a, **k: bank)

    def unexpected(*a, **k):
        pytest.fail("unconfirmed inputs reached a provider")

    monkeypatch.setattr(openai_eval, "_ask_gemini", unexpected)
    monkeypatch.setattr(trace_check, "evidence_check", unexpected)
    run = _picture_set(tmp_path, monkeypatch, [
        {"id": name, "task": "label", "pictures": [f"run_7/photos/{name}.jpg"], "label": "gate",
         "caption": "Gate", "expected": "yes"} for name in ("a", "c")])
    script = run / "script_metadata.json"
    script.write_text('{"topic_id":"t","title":"Original"}', encoding="utf-8")
    a = run / "photos" / "a.jpg"
    kind = "pictures" if change in {"pixels", "new file"} else "checker"
    started = []
    _, rows = openai_eval.screen(second.db, f"{kind} {run}")
    command, token = rows[0][0]["callback_data"].split(":", 1)
    openai_eval.answer(second.db, command, token, lambda *a: started.append(a))
    if change == "new file":
        a.with_name("c.jpg").write_bytes(a.read_bytes())
    if change == "pixels":
        from PIL import Image
        Image.new("RGB", (40, 30), "blue").save(a)
    if change == "metadata":
        script.write_text('{"topic_id":"t","title":"Replacement"}', encoding="utf-8")
    if change == "sheet":
        bank["facts"].append("additional")
    with pytest.raises(Refusal):
        openai_eval.job(None, second.db, *started[0])


@pytest.mark.parametrize("when", ["first", "next"])
def test_each_pair_can_still_afford_openai_after_waiting_for_a_render(second, monkeypatch, when):
    db = second.db
    monkeypatch.setattr(openai_eval, "_dev_only", lambda: None)
    monkeypatch.setattr(openai_eval, "load_questions", lambda path=None: ([QUESTION] * 3, 0))
    gemini = []
    monkeypatch.setattr(free_llm, "billed", lambda *a: (gemini.append(1) or "ANSWER: 1518", []))
    reply = _response(text="ANSWER: 1518")
    reply.usage = None
    second.use(openai_fake=FakeOpenAI(answer=reply))
    started = []
    _, rows = openai_eval.screen(db, "facts max 10")
    command, token = rows[0][0]["callback_data"].split(":", 1)
    openai_eval.answer(db, command, token, lambda *a: started.append(a))
    original = compare.Purse.between
    waited = []

    def between(purse):
        original(purse)
        if not waited:
            waited.append(True)
            amount = openai_tier.cap() - (0.01 if when == "first" else 2.75)
            db.set_setting(openai_tier.HOLD + "other", f"{amount}|2035-01-01T00:00:00+00:00")

    monkeypatch.setattr(compare.Purse, "between", between)
    report, _ = openai_eval.job(None, db, *started[0])
    assert len(gemini) == len(second.openai.asked) == int(when == "next")
    assert "It stopped early" in report


@pytest.mark.parametrize("order, after", [
    ("gemini", 0), ("openai-top", 0), ("gemini", 1), ("openai-mid", 1), ("plain", 0), ("control", 0)])
def test_a_render_cannot_leave_a_writer_trial_paying_only_the_other_providers(second, monkeypatch, order, after):
    """Even after its worker started a comparison can lose its remaining OpenAI room to a real render."""
    from src import fact_sheet

    db = second.db
    monkeypatch.setattr(compare, "_allowed", lambda: None)
    monkeypatch.setattr(compare, "_ready", lambda db, ids, limit: [{"id": i, "title": i} for i in ids])
    monkeypatch.setattr(fact_sheet, "load", lambda *a, **k: {"facts": ["a"]})
    monkeypatch.setattr(compare.random, "sample", lambda arms, n: sorted(arms, key=lambda s: s != order))
    monkeypatch.setattr(compare, "blind", lambda *a: {})
    monkeypatch.setattr(compare, "judges_for", lambda *a: {})
    monkeypatch.setattr(compare, "finish", lambda where, rows, verdicts, stopped: stopped)
    seen, judges = [], []

    def write(coordinator, topic, name, where, purse):
        purse.before(.01)
        seen.append(name)
        return {"usd": .01, "minutes": 0, "failed": "", "mixed": ""}

    monkeypatch.setattr(compare, "write_one", write)
    monkeypatch.setattr(compare, "judge", lambda *a: judges.append(True))
    original = compare.Purse.between
    waits = []

    def between(purse):
        original(purse)
        waits.append(True)
        if len(waits) == after + 1 and order != "control":
            amount = openai_tier.cap() - .01
            db.set_setting(openai_tier.HOLD + "render", f"{amount}|2035-01-01T00:00:00+00:00")

    monkeypatch.setattr(compare.Purse, "between", between)
    coordinator = SimpleNamespace(db=db)
    if order == "plain":
        _, rows = compare.screen(db, "a max 15")
        topics, limit = compare.confirmed(db, rows[0][0]["callback_data"].split(":", 1)[1])
        result, _ = compare.job(coordinator, topics, limit)
        assert len(seen) == 3 and judges and not result
        return
    started = []
    _, rows = openai_eval.screen(db, "compare a max 15")
    token = rows[0][0]["callback_data"].split(":", 1)[1]
    openai_eval.answer(db, openai_eval.CONFIRM, token, lambda *a: started.append(a))
    result, _ = openai_eval.job(coordinator, db, *started[0])
    if order == "control":
        assert len(seen) == 4 and judges and not result
    else:
        assert seen == [order] * after and not judges and "OpenAI" in result
