"""The cost ledger books what the providers bill (28 December 2026: Google billed twice what was booked, since the
thinking of every text call was left out), and two names of one model are one model."""
import ast
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import anthropic
import pytest
import requests
from pydantic import BaseModel

from src import (
    claude_first,
    config,
    control,
    cost_ledger,
    fact_checker,
    free_llm,
    gemini,
    llm,
    shot_archetypes,
    trace_check,
)
from src.db import PipelineDatabase

WRITER, CHECKER, CLAUDE = "gemini-3.8-flash", "gemini-3.7-flash", "claude-fable-5-1"
FREE, PAID = "free-key-0123456789", "paid-key-0123456789"
IMAGE = [{"type": "text", "text": "look"}, {"type": "image", "source": {"media_type": "image/jpeg", "data": "QUJD"}}]


class Answer(BaseModel):
    ok: bool


class Reply:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.ok, self.headers = body, status, status < 400, {}
        self.text = json.dumps(body)

    def json(self):
        return self.body


def text_reply(text='{"ok": true}', status="completed", steps=(), **usage):
    return Reply({"status": status, "usage": usage, "steps": [*steps, {"type": "model_output", "content": [
        {"type": "text", "text": text, "annotations": [{"type": "url_citation", "url": "https://a.org/x"}]}]}]})


def picture_reply(text='{"ok": true}', end="STOP", **usage):
    return Reply({"usageMetadata": usage,
                  "candidates": [{"finishReason": end, "content": {"parts": [{"text": text}]}}]})


@pytest.fixture
def world(monkeypatch, tmp_path):
    db = PipelineDatabase(db_path=tmp_path / "t.db", topic_bank_file=tmp_path / "none.json")
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)
    for name, value in {"GEMINI_FREE_API_KEY": "", "GEMINI_API_KEY": PAID, "PAID_FALLBACK_LIGHT_MONTHLY_USD": 5.0,
                        "PAID_FALLBACK_HEAVY_MONTHLY_USD": 10.0, "SCRIPT_ENGINE": "free", "GROQ_LIGHT_FALLBACK": False,
                        "CLAUDE_FALLBACK": False, "OPENAI_FALLBACK": False, "FREE_WRITER_MODEL": WRITER,
                        "FREE_CHECKER_MODEL": CHECKER, "RELIC_ENVIRONMENT": "production"}.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(gemini, "GEMINI_API_KEY", PAID)
    monkeypatch.setattr(free_llm, "_today", lambda: date(2026, 12, 28))
    monkeypatch.setattr(free_llm.time, "sleep", lambda s: None)
    replies, sent = [], []

    def post(url, **kw):
        sent.append((url, kw))
        got = replies.pop(0)
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(gemini.requests, "post", post)

    def rows():
        with db._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM llm_usage ORDER BY id")]
    return SimpleNamespace(db=db, replies=replies, sent=sent, rows=rows)


def holds(db):
    with db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'gemini:hold:%'").fetchone()[0]


# ------------------------------------------------------------------ the thinking
def test_a_text_calls_thinking_is_booked_as_output(world):
    world.replies.append(text_reply(total_input_tokens=1_000, total_output_tokens=443, total_thought_tokens=10_800,
                                    total_tokens=12_243))
    assert free_llm.structured("s", "p", Answer).ok
    row, = world.rows()
    assert (row["input_tokens"], row["output_tokens"]) == (1_000, 11_243)
    assert row["cost_usd"] == pytest.approx((1_000 * .75 + 11_243 * 3.75) / 1e6, abs=1e-6)
    assert holds(world.db) == 0


def test_thinking_is_never_counted_twice(world):
    world.replies.append(text_reply(total_input_tokens=100, total_output_tokens=900, total_thought_tokens=700,
                                    total_tokens=1_000))   # its total shows that the output holds the thinking
    free_llm.structured("s", "p", Answer)
    world.replies.append(picture_reply(promptTokenCount=100, candidatesTokenCount=20, thoughtsTokenCount=300,
                                       totalTokenCount=420))
    free_llm.structured("s", IMAGE, Answer)
    assert [r["output_tokens"] for r in world.rows()] == [900, 320]


def test_what_came_from_the_cache_is_booked_at_its_own_price(world):
    world.replies.append(text_reply(total_input_tokens=10_000, total_cached_tokens=8_000, total_output_tokens=0))
    free_llm.structured("s", "p", Answer)
    assert world.rows()[0]["cost_usd"] == pytest.approx((2_000 + 800) * .75 / 1e6)


# ------------------------------------------------------------------ searches
def _search(*queries):
    return {"type": "google_search_call", "id": "1", "arguments": {"queries": list(queries)}}


def test_searches_are_counted_and_cost_only_above_the_free_ones(world):
    def ask():
        world.replies.append(text_reply("Fact.", steps=[_search("a", "b", "a", " ")], total_input_tokens=0,
                                        total_output_tokens=0, total_tool_use_tokens=5_000,
                                        grounding_tool_count=[{"type": "google_search", "count": 3}]))
        free_llm.billed(lambda: gemini.research("s", "p"), "x", requests=3)
    ask()
    row, = world.rows()
    assert (row["web_searches"], row["cost_usd"], row["input_tokens"]) == (3, 0, 0)
    world.db.record_llm_usage("gemini-3.8-flash (x)", 0, 0, cost_ledger.SEARCHES_FREE - 4, 0.0, task="other")
    ask()   # 3 + 4,996 before: one more is free, two are not
    assert world.rows()[-1]["cost_usd"] == pytest.approx(0.028)


# ------------------------------------------------------------------ answers nobody could use, and none at all
@pytest.mark.parametrize("reply, tokens", [
    (text_reply("no form", total_input_tokens=100, total_output_tokens=5, total_thought_tokens=50), (100, 55)),
    (text_reply("", status="incomplete", total_input_tokens=100, total_thought_tokens=60), (100, 60))])
def test_a_paid_answer_that_could_not_be_used_is_booked(world, reply, tokens):
    world.replies += [reply]
    with pytest.raises(free_llm.PaidFallbackFailed):
        free_llm.structured("s", "p", Answer)
    row, = world.rows()
    assert (row["input_tokens"], row["output_tokens"]) == tokens and "no usable answer" in row["model"]
    assert row["cost_usd"] > 0 and holds(world.db) == 0


@pytest.mark.parametrize("end, booked", [("SAFETY", (100, 0)), ("RECITATION", None)])
def test_google_bills_a_stopped_answer_only_as_far_as_its_page_says(world, end, booked):
    world.replies += [picture_reply("", end=end, promptTokenCount=100, thoughtsTokenCount=50) for _ in range(2)]
    with pytest.raises(free_llm.PaidFallbackFailed):
        free_llm.structured("s", IMAGE, Answer)
    assert [(r["input_tokens"], r["output_tokens"]) for r in world.rows()] == ([booked] * 2 if booked else [])


def test_a_request_that_ran_out_of_time_is_booked_as_an_estimate(world):
    world.replies += [requests.ReadTimeout("slow"), text_reply(total_input_tokens=10, total_output_tokens=10)]
    assert free_llm.structured("s" * 4_000, "p", Answer, request_timeout=45).ok
    late, good = world.rows()
    assert "estimate" in late["model"] and "estimate" not in good["model"]
    assert late["output_tokens"] == 40 * 175 and late["input_tokens"] >= 1_000 and late["cost_usd"] > 0


@pytest.mark.parametrize("error", [requests.ConnectTimeout("x"), requests.ConnectionError("refused")])
def test_a_request_that_never_reached_google_costs_nothing(world, error):
    world.replies += [error, text_reply(total_input_tokens=10, total_output_tokens=10)]
    free_llm.structured("s", "p", Answer)
    assert len(world.rows()) == 1


def test_an_error_of_the_server_is_not_booked(world):
    world.replies += [Reply({"error": "x"}, 400)]
    with pytest.raises(free_llm.PaidFallbackFailed):
        free_llm.structured("s", "p", Answer)
    assert world.rows() == [] and holds(world.db) == 0


def test_claudes_timeout_is_booked_while_claude_first_is_off(monkeypatch):
    booked = []
    monkeypatch.setattr(llm, "_record_usage", lambda **k: booked.append(k))
    monkeypatch.setattr(claude_first, "on", lambda db=None: False)

    def late(model):
        raise anthropic.APITimeoutError(request=None)
    with pytest.raises(anthropic.APITimeoutError):
        llm._metered(late, "s", "p", 1_000)("claude-opus-5-5")
    row, = booked
    assert row["model"] == "claude-opus-5-5 (estimate)" and row["cost_usd"] >= 0.02


# ------------------------------------------------------------------ the cap
def test_the_most_a_call_may_cost_holds_its_thinking(world):
    asked = []
    token = llm.before_request.set(asked.append)
    try:
        world.replies.append(text_reply())
        free_llm.structured("s", "p", Answer)
    finally:
        llm.before_request.reset(token)
    assert asked[0] >= 65_536 * 3.75 / 1e6


def test_a_call_that_might_pass_the_cap_is_not_sent_and_says_so(world, monkeypatch):
    world.db.record_llm_usage(WRITER, 0, 0, 0, 9.9, task="paid-fallback:heavy")
    with pytest.raises(free_llm.FreeQuotaUnavailable, match=r"\$10\.00 monthly cap.*\$9\.90 spent"):
        free_llm.structured("s", "p", Answer)
    with pytest.raises(free_llm.FreeQuotaUnavailable, match="Nothing was asked"):
        free_llm.billed(lambda: pytest.fail("asked"), "x")
    assert world.sent == [] and holds(world.db) == 0 and not free_llm._billed_can_take("heavy")


def test_calls_side_by_side_hold_the_cap_together(world):
    first = cost_ledger.hold("heavy", 6.0, 10.0, lambda: 0.0)
    with pytest.raises(cost_ledger.DoesNotFit) as no:
        cost_ledger.hold("heavy", 6.0, 10.0, lambda: 0.0)
    assert no.value.under_way == 6.0
    assert cost_ledger.hold("light", 4.0, 5.0, lambda: 0.0)   # the classes have a cap each
    cost_ledger.release(first)
    assert cost_ledger.hold("heavy", 6.0, 10.0, lambda: 0.0)


def test_a_hold_whose_process_died_is_booked_as_an_estimate(world):
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    world.db.set_setting("gemini:hold:heavy:dead", f"0.25|{past}")
    cost_ledger.release(cost_ledger.hold("heavy", 0.1, 10.0, lambda: 0.0))
    row, = world.rows()
    assert row["cost_usd"] == 0.25 and "estimate" in row["model"] and row["task"] == "paid-fallback:heavy"
    assert free_llm._paid_spend("heavy") == 0.25 and holds(world.db) == 0


# ------------------------------------------------------------------ calls that had no row
def test_the_second_opinions_gemini_calls_are_booked(world, monkeypatch):
    monkeypatch.setattr(fact_checker.ClaimFactChecker, "_material", staticmethod(lambda p: "m"))
    world.replies += [text_reply("Notes.", total_input_tokens=10, total_output_tokens=1, total_thought_tokens=9),
                      text_reply('{"claims": [], "summary": "x"}', total_input_tokens=20, total_output_tokens=2)]
    fact_checker.ClaimFactChecker()._check_with_gemini({})
    assert [(r["input_tokens"], r["output_tokens"], r["task"]) for r in world.rows()] == [
        (10, 10, "paid-fallback:heavy"), (20, 2, "paid-fallback:heavy")]


@pytest.mark.parametrize("free, task, account", [("", "paid-fallback:light", "production/gemini-paid"),
                                                 (FREE, "free:light", "production/gemini-free")])
def test_the_picture_searches_are_booked_on_the_key_that_answered(world, monkeypatch, free, task, account):
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", free)
    monkeypatch.setattr(shot_archetypes, "GEMINI_FREE_API_KEY", free)
    monkeypatch.setattr(shot_archetypes, "GEMINI_API_KEY", PAID)
    said = {k: "x" for k in ("landscape_query", "interior_query", "artifact_query", "schematic_query")}
    world.replies.append(text_reply(json.dumps({**said, "keywords": ["temple"]}), total_input_tokens=5,
                                    total_output_tokens=5, total_thought_tokens=5))
    assert shot_archetypes.decompose_topic_visuals("T")["keywords"] == ["temple"]
    row, = world.rows()
    assert (row["task"], row["account"], row["output_tokens"]) == (task, account, 10)


def test_every_gemini_call_of_the_program_goes_through_the_ledger():
    """gemini.structured and gemini.research are asked by free_llm alone, or inside free_llm.billed."""
    found = []
    for path in sorted((Path(__file__).parent.parent / "src").glob("*.py")):
        if path.name in ("free_llm.py", "gemini.py"):
            continue
        text = path.read_text(encoding="utf-8")
        if "gemini.structured" not in text and "gemini.research" not in text:
            continue
        tree = ast.parse(text)
        inside = {id(n) for c in ast.walk(tree) if isinstance(c, ast.Call)
                  and getattr(c.func, "attr", getattr(c.func, "id", "")) in ("billed", "_billed") for n in ast.walk(c)}
        found += [f"{path.name}:{n.lineno}" for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                  and isinstance(n.value, ast.Name) and n.value.id == "gemini"
                  and n.attr in ("structured", "research") and id(n) not in inside]
    assert found == []


# ------------------------------------------------------------------ whose bill, and since when
@pytest.mark.parametrize("model, account", [
    ("gemini-3.8-flash (paid fallback)", "gemini-paid"), ("gemini-3.8-flash (free tier)", "gemini-free"),
    ("claude-opus-5-5 (estimate)", "claude"), ("gpt-6.2-sol (OpenAI fallback)", "openai"),
    ("openai/gpt-oss-120b (groq free)", "groq-free"), ("ai-images", "gemini-paid"), ("elevenlabs", "elevenlabs")])
def test_a_row_names_its_account(monkeypatch, model, account):
    for where in ("production", "development"):
        monkeypatch.setattr(config, "RELIC_ENVIRONMENT", where)
        assert cost_ledger.account(model) == f"{where}/{account}"


def test_no_key_is_ever_written(world):
    world.replies += [requests.ReadTimeout(PAID), text_reply(total_input_tokens=1, total_output_tokens=1)]
    free_llm.structured("s", "p", Answer)
    world.db.record_media_usage("elevenlabs", "a voice", 0.1)
    with world.db._conn() as conn:
        assert not [x for x in conn.iterdump() if PAID in x or FREE in x]
        assert conn.execute("SELECT account FROM media_usage").fetchone()[0] == "production/elevenlabs"


def test_older_rows_stay_as_they_are_and_status_says_since_when_costs_are_complete(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE llm_usage (id INTEGER PRIMARY KEY, model TEXT, input_tokens INTEGER, output_tokens "
                     "INTEGER, web_searches INTEGER, cost_usd REAL, created_at TEXT, task TEXT)")
        conn.execute("INSERT INTO llm_usage VALUES (1, 'gemini-3.8-flash', 1, 2, 0, 0.5, '2026-12-01T00:00:00', 'x')")
    db = PipelineDatabase(db_path=path, topic_bank_file=tmp_path / "none.json")
    began = db.get_setting(cost_ledger.SINCE)
    db = PipelineDatabase(db_path=path, topic_bank_file=tmp_path / "none.json")   # a restart moves nothing
    with db._conn() as conn:
        row = conn.execute("SELECT output_tokens, cost_usd, account FROM llm_usage").fetchone()
    assert tuple(row) == (2, 0.5, None)
    assert began and db.get_setting(cost_ledger.SINCE) == began
    db.set_setting(cost_ledger.SINCE, "2026-12-29T18:00:00+00:00")
    assert any("complete from 29 Dec 2026" in line for line in control.spend_lines(db))
    new = PipelineDatabase(db_path=tmp_path / "new.db", topic_bank_file=tmp_path / "none.json")
    assert new.get_setting(cost_ledger.SINCE) is None and cost_ledger.since_line(new) == ""


# ------------------------------------------------------------------ one model under two names
def test_two_names_of_one_model_are_one_model():
    assert llm.base_model(CHECKER) == llm.base_model(WRITER) == WRITER
    assert llm.base_model("claude-opus-5-5-20261001") == "claude-opus-5-5"
    assert llm.base_model("gemini-3.6-flash") != WRITER
    assert free_llm.paid_price(CHECKER) == free_llm.paid_price(WRITER)


SHEET = {"facts": [{"id": "F1", "statement": "x", "evidence": [{"url": "https://a.org/x", "quote": "It is old."}]}]}


@pytest.fixture
def checks(world, monkeypatch):
    """evidence_check with every provider's answer made up; `asked` says who was asked, in order."""
    asked = []
    report = trace_check.EvidenceReport(claims=[trace_check.EvidenceVerdict(
        claim="It is old.", verdict="supported", quote_ids=[1], note="")])

    def by_gemini(*a, **k):
        asked.append("gemini")
        llm.note_served(CHECKER)
        return report.model_copy(deep=True)

    def by_claude(*a, models=None, **k):
        asked.append(models[0])
        if down.get("claude"):
            raise llm.ProviderUnavailable("out", providers=("Claude",))
        llm.note_served(models[0])
        return report.model_copy(deep=True)
    down = {}
    monkeypatch.setattr(free_llm, "structured", by_gemini)
    monkeypatch.setattr(llm, "structured_call", by_claude)
    monkeypatch.setattr(config, "SECOND_CHECK_MODELS", [CLAUDE])
    monkeypatch.setattr(trace_check, "surfaces", lambda p: [("narration", "It is old.")])

    def check(writer):
        asked.clear()
        status, _, _, said = trace_check.evidence_check({"llm_models": {"writer": writer}}, SHEET)
        return status, list(asked), str(said)
    return SimpleNamespace(check=check, down=down)


@pytest.mark.parametrize("claude_is_first", [False, True])
def test_what_gemini_wrote_is_checked_by_claude_where_it_can_be_asked(checks, monkeypatch, claude_is_first):
    monkeypatch.setattr(claude_first, "on", lambda db=None: claude_is_first)
    monkeypatch.setattr(claude_first, "stands_in", lambda *a, **k: True)
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    status, asked, said = checks.check([WRITER])
    assert (status, asked) == ("pass", [CLAUDE]) and CLAUDE in said and "own model" not in said


@pytest.mark.parametrize("claude_is_first", [False, True])
@pytest.mark.parametrize("ready", [False, True])
def test_with_nobody_else_the_check_still_runs_and_says_whose_it_is(checks, monkeypatch, claude_is_first, ready):
    monkeypatch.setattr(claude_first, "on", lambda db=None: claude_is_first)
    monkeypatch.setattr(claude_first, "stands_in", lambda *a, **k: ready)
    monkeypatch.setattr(claude_first, "note_failure", lambda *a, **k: None)
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: ready)
    checks.down["claude"] = True
    status, asked, said = checks.check([WRITER])
    assert status == "pass" and asked == [*([CLAUDE] if ready else []), "gemini"]
    assert f"({CHECKER}, the writer's own model)" in said


def test_a_gemini_model_that_is_another_one_checks_as_before(checks, monkeypatch):
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "gemini-3.6-flash")
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    monkeypatch.setattr(claude_first, "on", lambda db=None: False)
    _, asked, said = checks.check([WRITER])
    assert asked == ["gemini"] and "own model" not in said


def test_the_card_says_when_the_writers_model_gave_the_second_check(world, monkeypatch):
    from src.script_engine import models_note
    for order in ({}, {"order": claude_first.ENGINE}):
        assert "by the model that wrote it" in models_note({"writer": [WRITER], "second_check": [CHECKER], **order})
        assert "by the model that wrote it" not in models_note(
            {"writer": [WRITER], "second_check": [CLAUDE], **order})


def test_gemini_judges_no_script_of_its_own_under_another_name(monkeypatch):
    from src import claude_compare
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", CHECKER)
    row = {"topic": "a", "failed": "", "mixed": "", "writers": [WRITER]}
    assert claude_compare.judges_for([row]) == {"a": [claude_compare.CLAUDE_JUDGE]}
    assert claude_compare.judges_for([{**row, "writers": ["claude-opus-5-6"]}])["a"][1] == CHECKER


def test_an_ideas_second_model_is_really_another_one(world, monkeypatch):
    from src import idea_pool
    monkeypatch.setattr(config, "GEMINI_MODEL", WRITER)
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: False)
    with pytest.raises(idea_pool.NoSecondModel, match=f"Google answers {CHECKER} with {WRITER}"):
        idea_pool.second_model()
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    monkeypatch.setattr(config, "SECOND_CHECK_MODELS", [CLAUDE])
    assert idea_pool.second_model() == CLAUDE
    monkeypatch.setattr(config, "FREE_CHECKER_MODEL", "gemini-3.6-flash")
    assert idea_pool.second_model() == "gemini-3.6-flash"
