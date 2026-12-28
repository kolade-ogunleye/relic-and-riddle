"""What the review of the cost ledger found (28 December 2026): the ideas' second check without a stub, in all four
positions of the two switches; a request booked twice; a connection never made that was booked; false refusals."""
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
import requests

from src import cadence, claude_first, config, cost_ledger, free_llm, gemini, idea_pool, ideas, llm, topic_proposer
from tests import test_rc102_ledger as ledger
from tests.test_rc102_ledger import CHECKER, CLAUDE, WRITER, Answer, _search, holds, text_reply

world = ledger.world   # its fixture
OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"
SHEET = {"facts": [{"id": "F1", "statement": "It took 40 years.", "evidence": [
    {"url": "https://a.org/x", "quote": "It took 40 years."}]}]}
RECORD = {"title": "Amber Kettle", "hook": "How did 40 smiths make it?", "answer": "By hand."}
GOOD = idea_pool.IdeaVerdict(facts=[{"id": "F1", "in_source": True, "too_certain": False, "correction": ""}],
                             answers=True, answer_correction="", question_correction="", missing="", contradicted="",
                             weak_sites=[], title_fits=True, sensitivity=[], doubt="")


# ------------------------------------------------------------------ 1: who checks an idea
@pytest.fixture
def pool(world, monkeypatch):
    """Only the providers' own doors are made up: Google's requests and Claude's client. The two switches are real."""
    monkeypatch.setattr("src.db.DB_PATH", world.db.db_path)
    for name, value in {"GEMINI_MODEL": WRITER, "FACT_RECORD_KEY": "k" * 64, "SECOND_CHECK_MODELS": [CLAUDE],
                        "CLAUDE_MODEL": OPUS, "CLAUDE_FALLBACK_MODELS": [SONNET], "CLAUDE_MONTHLY_BUDGET_USD": 20.0,
                        "GEMINI_FREE_API_KEY_SPARE": ""}.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(llm, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(llm, "CLAUDE_MONTHLY_BUDGET_USD", 20.0)
    monkeypatch.setattr(llm, "_month_spend", world.db.claude_cap_spend)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    asked, down = [], {}

    def parse(**kw):
        asked.append(kw["model"])
        if down.get("claude"):
            raise anthropic.APITimeoutError(request=httpx2.Request("POST", "https://api.anthropic.invalid"))
        usage = SimpleNamespace(input_tokens=10, output_tokens=10)
        return SimpleNamespace(stop_reason="end_turn", parsed_output=GOOD, content=[], model=kw["model"],
                               stop_details=None, usage=usage)
    monkeypatch.setattr(llm, "_client", lambda: SimpleNamespace(beta=SimpleNamespace(
        messages=SimpleNamespace(parse=parse))))

    def check(writers, first=False, fallback=False):
        world.db.set_setting(claude_first.SWITCH, "on" if first else "off")
        monkeypatch.setattr(config, "CLAUDE_FALLBACK", fallback)
        world.replies[:] = [text_reply("A 2025 paper.", steps=[_search("q")]), text_reply(GOOD.model_dump_json())]
        asked.clear()
        _, news, by = idea_pool._ask_second(RECORD, SHEET, None, writers)
        assert news == "A 2025 paper."
        return by, list(asked)
    return SimpleNamespace(check=check, down=down, world=world)


@pytest.mark.parametrize("first, fallback, by", [
    (True, True, CLAUDE), (True, False, CLAUDE), (False, True, CLAUDE),
    (False, False, f"{CHECKER}, the writer's own model")])
def test_what_gemini_wrote_has_a_second_check_in_every_position_of_the_switches(pool, first, fallback, by):
    said, claude = pool.check([WRITER], first, fallback)
    assert said == [by] and claude == ([CLAUDE] if by == CLAUDE else [])


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("fallback", [True, False])
def test_gemini_checks_what_claude_alone_wrote(pool, first, fallback):
    assert pool.check([OPUS], first, fallback) == ([CHECKER], [])


def test_a_claude_model_that_wrote_a_part_is_not_the_one_that_checks(pool):
    assert pool.check([WRITER, CLAUDE], True) == ([OPUS], [OPUS])


def test_openai_checks_where_claude_may_not_be_asked(pool, monkeypatch):
    monkeypatch.setattr(free_llm, "openai_fallback_ready", lambda: True)
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.2-sol")

    def takes(*a, **k):
        llm.note_served("gpt-6.2-sol")
        return GOOD
    monkeypatch.setattr(free_llm, "_openai_takes", takes)
    assert pool.check([WRITER]) == (["gpt-6.2-sol"], [])


def test_where_claude_does_not_answer_gemini_checks_and_the_idea_says_so(pool):
    pool.down["claude"] = True
    by, asked = pool.check([WRITER], first=True)
    assert by == [f"{CHECKER}, the writer's own model"] and asked
    assert idea_pool.own_check({"proof": {"by": by}}) and not idea_pool.own_check({"proof": {"by": [CLAUDE]}})


def test_the_pages_say_which_idea_only_its_own_model_checked(pool, monkeypatch):
    record = {**RECORD, "slug": "amber_kettle", "proof": {"by": [CHECKER + llm.OWN_MODEL], "facts": 6, "sites": ["a"]}}
    monkeypatch.setattr(idea_pool, "passing", lambda db: [record])
    monkeypatch.setattr(idea_pool, "ready", lambda *a, **k: [record])
    monkeypatch.setattr(idea_pool, "token", lambda taken: "x")
    assert f"Checked by {ideas.ITSELF}" in ideas.list_screen(pool.world.db)[0]
    record["proof"]["by"] = [CLAUDE]
    assert "Checked by" not in ideas.list_screen(pool.world.db)[0]


# ------------------------------------------------------------------ 2: nothing twice
def test_a_request_that_was_stopped_before_it_books_nothing_of_the_one_before(world, monkeypatch):
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "free-key-0123456789")
    monkeypatch.setattr(free_llm, "_free_slow_until", {})
    world.replies += [requests.ReadTimeout("slow")]   # on the free key: it costs nothing

    def before(most):
        if most:
            raise llm.ProviderUnavailable("the time is up")
    token = llm.before_request.set(before)
    try:
        with pytest.raises(llm.ProviderUnavailable, match="time is up"):
            free_llm.structured("s", "p", Answer)
    finally:
        llm.before_request.reset(token)
    assert len(world.sent) == 1 and world.rows() == [] and holds(world.db) == 0


def test_the_rows_of_one_call_and_the_end_of_its_hold_are_written_together_or_not_at_all(world):
    with world.db._conn() as conn:
        conn.execute("CREATE TRIGGER no BEFORE INSERT ON llm_usage WHEN NEW.model LIKE '%estimate%' "
                     "BEGIN SELECT RAISE(ABORT, 'full'); END")
    key = cost_ledger.hold("heavy", 1.0, 10.0, lambda: 0.0)
    gemini._usage.value = gemini.Used(10, 10, 0, 0, 5, 5)
    assert cost_ledger.book(WRITER, "x", "heavy", True, ends=key) is False
    assert world.rows() == [] and holds(world.db) == 1   # booked once, at the most, when the hold runs out
    with world.db._conn() as conn:
        conn.execute("DROP TRIGGER no")
    assert cost_ledger.book(WRITER, "x", "heavy", True, ends=key)
    assert len(world.rows()) == 2 and holds(world.db) == 0


# ------------------------------------------------------------------ 3: a connection that was never made
@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("cause, booked", [(httpx2.ConnectTimeout("x"), 0), (httpx2.ReadTimeout("x"), 1)])
def test_claude_is_booked_only_for_a_request_that_reached_it(world, monkeypatch, first, cause, booked):
    monkeypatch.setattr(llm, "_record_usage", world.db.record_llm_usage)
    monkeypatch.setattr(claude_first, "on", lambda db=None: first)

    def late(model):
        raise anthropic.APITimeoutError(request=None) from cause
    with pytest.raises(anthropic.APITimeoutError):
        llm._metered(late, "s", "p", 1_000)(OPUS)
    assert len(world.rows()) == booked
    with world.db._conn() as conn:
        assert not conn.execute("SELECT 1 FROM settings WHERE key LIKE 'claude_first:hold:%'").fetchone()


# ------------------------------------------------------------------ 4: refusals that are none
def test_what_gemini_cost_is_not_claudes(world, monkeypatch):
    now = datetime.now(UTC)
    world.db.record_llm_usage(f"{WRITER} (paid fallback)", 1, 1, 0, 20.10, task="paid-fallback:heavy")
    assert world.db.claude_cap_spend(now.strftime("%Y-%m")) == 0
    with world.db._conn() as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.executemany("INSERT INTO approvals (run_id, topic_id, decision, created_at) VALUES (?, ?, 'approved', ?)",
                         [(f"r{n}", f"t{n}", (now - timedelta(minutes=n)).isoformat()) for n in range(5)])
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 5.0)
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 5_000.0)
    monkeypatch.setattr(claude_first, "on", lambda db=None: False)
    assert cadence._too_dear(world.db, lambda: False, now) == ""
    world.db.record_llm_usage(OPUS, 1, 1, 0, 5.0, task="script_writing")
    assert "the Claude cap" in cadence._too_dear(world.db, lambda: False, now)


def test_a_call_waits_a_moment_for_those_under_way(world, monkeypatch):
    key, waited = cost_ledger.hold("heavy", 9.9, 10.0, lambda: 0.0), []

    def sleep(seconds):
        waited.append(seconds)
        if len(waited) == 3:
            cost_ledger.release(key)
    monkeypatch.setattr(free_llm.time, "sleep", sleep)
    assert not free_llm._billed_can_take("heavy")   # what is held counts there too
    world.replies.append(text_reply(total_input_tokens=1, total_output_tokens=1))
    assert free_llm.structured("s", "p", Answer).ok and len(waited) == 3


@pytest.mark.parametrize("direct", [True, False])
def test_the_wait_ends_and_the_refusal_passes_by_itself(world, monkeypatch, direct):
    cost_ledger.hold("heavy", 9.9, 10.0, lambda: 0.0)
    waited = []
    monkeypatch.setattr(free_llm.time, "sleep", waited.append)
    with pytest.raises(free_llm.FreeQuotaUnavailable) as no:
        if direct:
            free_llm.billed(lambda: pytest.fail("asked"), "x")
        else:
            free_llm.structured("s", "p", Answer)
    assert no.value.temporary and 50 <= sum(waited) <= 60 and world.sent == []


def test_a_spent_cap_is_not_waited_for(world, monkeypatch):
    monkeypatch.setattr(free_llm.time, "sleep", lambda s: pytest.fail("waited"))
    world.db.record_llm_usage(WRITER, 0, 0, 0, 9.9, task="paid-fallback:heavy")
    cost_ledger.hold("heavy", 0.05, 10.0, lambda: 0.0)
    with pytest.raises(free_llm.FreeQuotaUnavailable) as no:
        free_llm.structured("s", "p", Answer)
    assert not no.value.temporary


def test_an_ideas_call_keeps_that_its_refusal_passes(world, monkeypatch):
    from src.operator_jobs import Refusal
    cost_ledger.hold("heavy", 9.9, 10.0, lambda: 0.0)
    with pytest.raises(Refusal) as no:
        topic_proposer._billed(lambda: pytest.fail("asked"))
    assert no.value.temporary


@pytest.mark.parametrize("direct", [True, False])
def test_a_ledger_that_is_locked_is_an_outage_and_no_database_error(world, monkeypatch, direct):
    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(cost_ledger, "hold", locked)
    with pytest.raises(llm.ProviderUnavailable):
        if direct:
            free_llm.billed(lambda: pytest.fail("asked"), "x")
        else:
            free_llm.structured("s", "p", Answer)
    assert world.sent == []
