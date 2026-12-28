"""rc102: the source check with the cost ledger in place, on the real path: the real Anthropic client over a transport of
its own and the real Gemini calls over a stand-in for its one HTTP request, so routing, holds, booking and the check's
own limit meet as they do in production. Nothing reaches a network."""

import json
import re

import httpx2
import pytest
import test_rc102_real_client as client_tests
from test_rc102_ledger import Reply
from test_rc102_source_warn import PAYLOAD, QUAKES, SHEET

from src import check_call, claude_first, config, free_llm, gemini, llm, source_warn
from src.db import PipelineDatabase

world = client_tests.world  # Claude first on, Gemini 3.8 writes, 3.7 (the same model) checks
STRUCTURED = gemini.structured  # the real one; the fixture puts a stand-in in its place
WHY = "The source says this of the nearby city of Oaxaca"


def verdicts(prompt):
    """What a checker answers: QUAKES is no fact of the subject, everything else fits."""
    rows = re.findall(r"^(\d+) \[[^\]]+\]: (.*)$", prompt, re.MULTILINE)
    return json.dumps(
        {
            "claims": [
                {"id": n, "quote_ids": [1], "verdict": "drop", "fault": "subject", "why": WHY}
                if QUAKES in text
                else {"id": n, "quote_ids": [1], "verdict": "fits"}
                for n, text in rows
            ]
        }
    )


def said(body):
    return "".join(b["text"] if isinstance(b, dict) else b for m in body["messages"] for b in m["content"])


@pytest.fixture
def rig(world, monkeypatch, tmp_path):
    """The look at one episode; `writer` is changed in `payload`. `posted`: Gemini's requests."""
    db = world.db
    db.set_setting(source_warn.SWITCH, "on")
    monkeypatch.setattr(source_warn, "_sheet", lambda payload: SHEET)
    monkeypatch.setattr(llm, "_record_usage", db.record_llm_usage)  # as main wires it
    monkeypatch.setattr(gemini, "structured", STRUCTURED)
    for name, value in {
        "GEMINI_FREE_API_KEY": "",
        "GEMINI_API_KEY": "paid-key-0123456789",
        "PAID_FALLBACK_HEAVY_MONTHLY_USD": 10.0,
        "SOURCE_CHECK_MODELS": ["claude-opus-5-5", "claude-sonnet-5-5"],
    }.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(gemini, "GEMINI_API_KEY", "paid-key-0123456789")
    world.posted, world.payload = [], {**PAYLOAD, "llm_models": {"writer": [client_tests.WRITER]}}

    def post(url, **kw):
        world.posted.append(kw["json"])
        text = verdicts(kw["json"]["input"])
        usage = {"total_input_tokens": 3_000, "total_output_tokens": 400, "total_thought_tokens": 2_000}
        step = {"type": "model_output", "content": [{"type": "text", "text": text}]}
        return Reply({"status": "completed", "usage": usage, "steps": [step]})

    monkeypatch.setattr(gemini.requests, "post", post)

    def answer(request, body):
        text = verdicts(said(body))
        if body.get("stream"):
            sse = client_tests._sse(text=text, model=body["model"])
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=sse)
        return httpx2.Response(200, json=client_tests._json(text=text, model=body["model"]))

    world.answer = answer

    def look():
        source_warn.look(db, world.payload, "run_x", tmp_path)
        return source_warn.card_lines(world.payload, tmp_path, source_warn.shown(db))

    def rows():
        with db._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM llm_usage WHERE run_id = 'run_x' ORDER BY id")]

    def kept():
        return json.loads((tmp_path / source_warn.FILE).read_text(encoding="utf-8"))

    world.look, world.rows, world.kept = look, rows, kept
    return world


def no_holds(db):
    with db._conn() as conn:
        return not conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE '%:hold:%'").fetchone()[0]


def booked_in_full(rig):
    rows = rig.rows()
    assert rows and {r["stage"] for r in rows} == {check_call.STAGE}
    assert check_call.booked("run_x") == pytest.approx(sum(r["cost_usd"] for r in rows)) and rig.kept()["unbooked"] == 0
    return no_holds(rig.db)


def test_what_gemini_wrote_is_compared_by_claude_while_claude_first_is_on(rig):
    card = rig.look()
    assert QUAKES in card[0] and WHY in card[0] and len(card) == 1
    assert set(rig.models()) == {"claude-opus-5-5"} and rig.posted == []
    assert all("fallbacks" not in b and b["max_tokens"] == 12_000 for b in rig.sent)
    assert booked_in_full(rig) and len(rig.rows()) == len(rig.sent) == 2


def test_with_claude_out_the_writer_is_not_asked_to_check_itself(rig):
    rig.answer = lambda request, body: client_tests._error(500, "api_error")
    card = rig.look()
    assert rig.posted == [] and card == [f"\u26a0\ufe0f {source_warn.NOT_COMPARED}{source_warn.BY_ITSELF}"]
    assert no_holds(rig.db) and rig.kept()["unbooked"] == 0  # a request that was refused costs nothing


def test_what_claude_wrote_is_compared_by_gemini_and_its_thinking_counts(rig, monkeypatch):
    monkeypatch.setattr(source_warn, "GROUP", 3)
    monkeypatch.setattr(config, "SOURCE_CHECK_MODELS", ["claude-opus-5-5"])
    rig.payload["llm_models"] = {"writer": ["claude-opus-5-5"]}
    card = rig.look()
    assert QUAKES in card[0] and not any("were not compared" in x for x in card)
    assert rig.sent == [] and len(rig.posted) > 2
    assert booked_in_full(rig) and len(rig.rows()) == len(rig.posted)
    price = free_llm.paid_price(config.FREE_CHECKER_MODEL)
    assert rig.rows()[0]["cost_usd"] == pytest.approx((3_000 * price[0] + 2_400 * price[1]) / 1e6)


def test_with_nobody_but_the_writer_nothing_is_asked_or_paid_and_it_is_said(rig):
    rig.db.set_setting(claude_first.SWITCH, "off")
    assert not claude_first.on() and not check_call.anybody([client_tests.WRITER])
    card = rig.look()
    assert card == [f"\u26a0\ufe0f {source_warn.NOT_COMPARED}{source_warn.BY_ITSELF}"] and "/claude" in card[0]
    assert rig.sent == rig.posted == rig.rows() == []
    assert "compares nothing that Gemini writes" in source_warn.screen(rig.db)[0]
    rig.db.set_setting(claude_first.SWITCH, "on")
    assert "compares nothing" not in source_warn.screen(rig.db)[0]


def test_with_claude_first_off_claude_compares_where_it_may_stand_in(rig, monkeypatch):
    rig.db.set_setting(claude_first.SWITCH, "off")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 50.0)
    card = rig.look()
    assert QUAKES in card[0] and rig.posted == [] and set(rig.models()) == {"claude-opus-5-5"}
    assert booked_in_full(rig)


def test_an_answer_with_two_rows_does_not_hide_the_next_request(rig):
    purse, db = check_call.Purse(5, 60), PipelineDatabase()

    def call():
        ask = llm.before_request.get()
        ask(0.4)
        for _ in range(2):  # the answer, and what was cut off before it
            db.record_llm_usage("gemini", 1, 1, 0, 0.01)
        ask(0.3)
        raise llm.LLMError("no answer, and no row")

    with purse.open("t"):
        with pytest.raises(check_call.NotChecked):
            purse.run(call, 0.1, "x")
        assert purse.spent() == pytest.approx(0.32)
