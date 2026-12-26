"""Provider outages made cheap (operator "Go ahead", 2026-12-07; dev Nazca run 07:13-07:36: free Gemini 429, billed
Gemini 503 "overloaded" again and again, the topic set to 'failed', "the topic is set aside", the progress card gone).

L-1 fail over fast: a refused or overloaded provider is waited on for at most about 30 s, a short Retry-After once, and
    the billed key is not asked again when Claude stands behind it; with nothing behind, the call fails fast.
L-2 the second check is independent: never on the Claude model that wrote the draft; none left, the run stops.
L-3 an outage is not a topic problem: the topic stays queued, the item says the cause and offers 🔁 Try again.
L-4 the progress card ends with its one-line outcome on a failure or a cancel.

Real dispatch: gemini.structured over a fake HTTP post, Claude's structured_call over a fake Anthropic client, the
coordinator's real failure handler, the real bot and command handler. Nothing calls a network."""
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from pydantic import BaseModel

from src import config, free_llm, gemini, llm


class Out(BaseModel):
    ok: bool


class Reply:
    """A Gemini Interactions reply: `status` and its Retry-After header (None: none)."""

    def __init__(self, status: int, retry_after=None, body=None):
        self.status_code, self.ok = status, status == 200
        self.headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}
        self._body = body if body is not None else (
            {"status": "completed",
             "steps": [{"type": "model_output", "content": [{"type": "text", "text": '{"ok": true}'}]}]}
            if status == 200 else {"error": {"code": status}})
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class FakeGemini:
    """requests.post for the Gemini keys: each key answers from its own script (the last answer repeats)."""

    def __init__(self, **by_key):
        self.by_key = {k: list(v) for k, v in by_key.items()}
        self.asked: list[str] = []

    def __call__(self, url, headers=None, json=None, timeout=None):
        key = (headers or {})["x-goog-api-key"]
        name = {"free-key": "free", "billed-key": "billed"}[key]
        self.asked.append(name)
        script = self.by_key[name]
        return script.pop(0) if len(script) > 1 else script[0]


def _claude_error(cls, status):
    request = httpx.Request("POST", "https://api.anthropic.invalid/v1/messages")
    return cls(f"HTTP {status}", response=httpx.Response(status, request=request), body=None)


class FakeClaude:
    """The Anthropic client's beta.messages.parse: records each model asked; `fail` maps a model to an error class."""

    def __init__(self, fail=None, answer=None):
        self.asked: list[str] = []
        self.fail = fail or {}
        self.answer = answer
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self.parse))

    def parse(self, model, output_format, **kw):
        self.asked.append(model)
        if model in self.fail:
            cls, status = self.fail[model]
            raise _claude_error(cls, status)
        parsed = self.answer(output_format) if self.answer else output_format(ok=True)
        return SimpleNamespace(model=model, stop_reason="end_turn", stop_details=None, _request_id="req",
                               usage=SimpleNamespace(input_tokens=10, output_tokens=5), parsed_output=parsed)


@pytest.fixture
def outage(monkeypatch):
    """The free engine with a free key, a capped billed key and (when switched on) the capped Claude fallback; a fake
    clock: every sleep is recorded, none is slept."""
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "free-key")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "billed-key")
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "FREE_TIER_HEAVY", True)
    monkeypatch.setattr(config, "GEMINI_SPARE_KEY_PERMITTED", False, raising=False)
    monkeypatch.setattr(config, "GROQ_LIGHT_FALLBACK", False, raising=False)
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 50.0)
    monkeypatch.setattr(config, "CLAUDE_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK_MODELS", ["claude-sonnet-5-5"])
    monkeypatch.setattr(config, "SECOND_CHECK_MODELS", ["claude-fable-5-1", "claude-opus-5-5"])
    monkeypatch.setattr(llm, "CLAUDE_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(llm, "CLAUDE_FALLBACK_MODELS", ["claude-sonnet-5-5"])
    monkeypatch.setattr(llm, "claude_available", lambda: True)
    monkeypatch.setattr(llm, "_month_spend", None)
    monkeypatch.setattr(llm, "_record_usage", None)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", True)
    monkeypatch.setattr(free_llm, "_paid_cap", lambda task_class: 80.0)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 0.0)
    monkeypatch.setattr(free_llm, "_free_down_until", {})
    monkeypatch.setattr(free_llm, "_spare_down_until", 0.0)
    monkeypatch.setattr("src.provider_status.clear", lambda *a, **k: None)
    monkeypatch.setattr("src.provider_status.note_capped", lambda *a, **k: None)
    monkeypatch.setattr("src.db.PipelineDatabase.record_llm_usage", lambda *a, **k: None)
    slept: list[float] = []
    monkeypatch.setattr(free_llm.time, "sleep", lambda s: slept.append(float(s)))
    state = SimpleNamespace(slept=slept, claude=FakeClaude(), gemini=None)

    def use(gemini_fake=None, claude_fake=None):
        if gemini_fake is not None:
            state.gemini = gemini_fake
            monkeypatch.setattr(gemini.requests, "post", gemini_fake)
        if claude_fake is not None:
            state.claude = claude_fake
        monkeypatch.setattr(llm, "_client", lambda: state.claude)
        return state
    state.use = use
    use()
    return state


# ------------------------------------------------------------------------------------------------------------ L-1
def test_free_429_and_billed_503_go_to_claude_at_once_within_the_budget(outage, caplog):
    """Dev 2026-12-07: the billed key answered 503 and was asked again after 10 s, every call. With Claude ready the
    call moves there at once: the billed key once, no wait, one line naming the tier that took over."""
    state = outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503)]))
    caplog.set_level("INFO", logger="src.free_llm")
    assert free_llm.call("s", "p", Out).ok
    assert state.gemini.asked == ["free", "billed"]                 # the billed key is not asked a second time
    assert state.claude.asked == ["claude-opus-5-5"]
    assert sum(state.slept) == 0                                    # the switch costs no wait
    switched = [r.getMessage() for r in caplog.records if "takes this" in r.getMessage()]
    assert len(switched) == 1 and "Claude (claude-opus-5-5, then claude-sonnet-5-5)" in switched[0]


def test_a_short_retry_after_is_honoured_once_and_a_long_one_means_switch(outage):
    state = outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503, retry_after=5), Reply(200)]))
    assert free_llm.call("s", "p", Out).ok
    assert state.gemini.asked == ["free", "billed", "billed"] and state.slept == [5.0] and state.claude.asked == []
    state = outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503, retry_after=20), Reply(200)]))
    state.slept.clear()
    assert free_llm.call("s", "p", Out).ok
    assert state.gemini.asked == ["free", "billed"] and state.slept == [] and state.claude.asked == ["claude-opus-5-5"]


def test_a_free_model_that_stays_overloaded_waits_at_most_the_budget_before_switching(outage, monkeypatch):
    """No billed key that can take it (its monthly cap is spent): the free model's 503s were retried 15, 30 and 60 s
    (about 105 s); now the call waits at most FAILOVER_WAIT_SECONDS in all, then Claude takes it."""
    outage.use(FakeGemini(free=[Reply(503)], billed=[Reply(503)]))
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 80.0)
    assert free_llm.call("s", "p", Out).ok
    assert 0 < sum(outage.slept) <= free_llm.FAILOVER_WAIT_SECONDS == 30.0
    assert outage.claude.asked == ["claude-opus-5-5"]


def test_with_claude_not_ready_an_outage_fails_fast_and_says_so(outage, monkeypatch):
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", False)
    state = outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503, retry_after=60)]))
    with pytest.raises(llm.ProviderUnavailable) as raised:
        free_llm.call("s", "p", Out)
    assert raised.value.headline() == "Gemini was unavailable"
    assert state.gemini.asked == ["free", "billed"] and state.slept == [] and state.claude.asked == []
    # an overloaded free model with nothing behind it: no long exponential backoff either
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    state = outage.use(FakeGemini(free=[Reply(503)], billed=[Reply(200)]))
    state.slept.clear()
    with pytest.raises(llm.ProviderUnavailable):
        free_llm.call("s", "p", Out)
    assert sum(state.slept) <= free_llm.FAILOVER_WAIT_SECONDS and "billed" not in state.gemini.asked


def test_claude_overloaded_too_is_an_outage_of_every_tier(outage):
    claude = FakeClaude(fail={"claude-opus-5-5": (anthropic.OverloadedError, 529),
                              "claude-sonnet-5-5": (anthropic.OverloadedError, 529)})
    outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503)]), claude)
    with pytest.raises(llm.ProviderUnavailable) as raised:
        free_llm.call("s", "p", Out)
    assert raised.value.headline() == "Gemini and Claude were unavailable"
    assert claude.asked == ["claude-opus-5-5", "claude-opus-5-5", "claude-sonnet-5-5"]


# ------------------------------------------------------------------------------------------------------------ L-2
SHEET = {"topic_id": "t1", "built_at": "2099-01-01T00:00:00+00:00", "dropped": [], "sources": [],
         "facts": [{"id": "F1", "statement": "The tunnel is 85 m deep.", "kind": "other", "disputed": False,
                    "hedge": "", "evidence": [{"url": "https://en.wikipedia.org/wiki/X", "tier": 2,
                                               "quote": "The tunnel is 85 m deep."}]}]}


def _supported(schema):
    from src.trace_check import EvidenceReport, EvidenceVerdict
    assert schema is EvidenceReport
    return EvidenceReport(claims=[EvidenceVerdict(claim="The tunnel is 85 m deep.", verdict="supported", quote_ids=[1],
                                                  note="Q1 states it.")])


def test_a_draft_written_on_claude_is_checked_on_another_claude_model(outage, monkeypatch, curated_payload, tmp_path):
    """The writer fell back to claude-sonnet-5-5 (Gemini out); the second check runs on claude-fable-5-1, and the run's
    record names both, as the card's notes do for the voice."""
    from src import fact_sheet, script_engine, trace_check
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", tmp_path)
    fact_sheet.save(SHEET)
    claude = FakeClaude(fail={"claude-opus-5-5": (anthropic.OverloadedError, 529)}, answer=lambda s: s(ok=True))
    outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503)]), claude)
    monkeypatch.setattr(free_llm, "available", lambda: True)
    # the writer: a real _structured call, Gemini out, Claude's first model overloaded, sonnet answers
    eng = script_engine.ScriptEngine()
    monkeypatch.setattr("src.fact_evidence.require_signing_key", lambda: None)
    draft = dict(curated_payload, topic_id="t1", origin="gemini-free", fact_sheet=True)
    monkeypatch.setattr(eng, "_generate_script",
                        lambda topic, *a: (script_engine._structured("s", "p", Out), dict(draft))[1])
    payload = eng.generate_script({"id": "t1", "title": "T"})
    assert payload["llm_models"] == {"writer": ["claude-sonnet-5-5"]}
    # the checks: the first (trace) passes; the second runs for real, Gemini still out
    monkeypatch.setattr(trace_check, "check", lambda p, s: (True, 100.0, [], "traced"))
    claude.asked.clear()
    claude.answer = _supported
    passed, out, msg = eng.verify_claims(payload)
    assert passed, msg
    assert claude.asked == ["claude-fable-5-1"]                      # never claude-sonnet-5-5, its writer
    assert out["llm_models"] == {"writer": ["claude-sonnet-5-5"], "second_check": ["claude-fable-5-1"]}
    assert "evidence re-check (claude-fable-5-1)" in out["second_check"]["summary"]
    assert out["models_note"].startswith("🧠 Models: written by claude-sonnet-5-5; second check by claude-fable-5-1")


def test_the_web_second_opinion_skips_the_writers_model(monkeypatch):
    """The Claude second opinion (SECOND_CHECK_MODELS) after fable failed went on to opus: the writer's own model."""
    from src import fact_checker
    checker = fact_checker.ClaimFactChecker()
    asked = []

    def check(payload, models):
        asked.append(models[0])
        raise llm.LLMError("overloaded")
    monkeypatch.setattr(checker, "_check_with_claude", check)
    monkeypatch.setattr(fact_checker, "claude_available", lambda: True)
    monkeypatch.setattr(fact_checker.gemini, "available", lambda: False)
    monkeypatch.setattr(fact_checker, "SECOND_CHECK_MODELS", ["claude-fable-5-1", "claude-opus-5-5"])
    monkeypatch.setattr(config, "CLAUDE_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK_MODELS", ["claude-sonnet-5-5"])
    status, *_ = checker.second_opinion({"llm_models": {"writer": ["claude-opus-5-5"]}})
    # the writer chain after SECOND_CHECK_MODELS (round 2, S1), never opus, the writer
    assert status == "unavailable" and asked == ["claude-fable-5-1", "claude-sonnet-5-5"]


def test_with_no_other_model_the_run_stops_and_never_self_checks(outage, monkeypatch):
    from src import trace_check
    monkeypatch.setattr(config, "SECOND_CHECK_MODELS", ["claude-fable-5-1"])
    claude = FakeClaude(answer=_supported)
    outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503)]), claude)
    wrote = {"llm_models": {"writer": ["claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5"]}}
    with pytest.raises(llm.IndependentCheckUnavailable, match="never|rather than let a model check its own"):
        trace_check.evidence_check({"narration_script": "The tunnel is 85 m deep.", **wrote}, SHEET)
    assert claude.asked == []                                        # no model checked its own writing
    from src import fact_checker
    checker = fact_checker.ClaimFactChecker()
    monkeypatch.setattr(fact_checker, "claude_available", lambda: True)
    monkeypatch.setattr(fact_checker.gemini, "available", lambda: False)
    monkeypatch.setattr(fact_checker, "SECOND_CHECK_MODELS", ["claude-fable-5-1"])
    with pytest.raises(llm.IndependentCheckUnavailable):
        checker.second_opinion(wrote)


# ------------------------------------------------------------------------------------------------------------ L-3
def _coordinator(db, tmp_path, monkeypatch, produce):
    import main
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    coord = main.PipelineCoordinator(db)
    monkeypatch.setattr(coord.health_checker, "run_all",
                        lambda require_live=False, dry_run=False: {"all_passed": True, "details": {}})
    monkeypatch.setattr(coord, "_collect_findings", lambda *a, **k: None)
    monkeypatch.setattr(coord, "_produce_and_publish", produce)
    return coord


def test_an_outage_keeps_the_topic_queued_with_try_again_and_a_rejection_still_sets_it_aside(
        db, tmp_path, monkeypatch, outage):
    from src import notifications
    from src.control import make_command_handler
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", False)
    outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(503)]))

    def write_script(topic, *a, **k):   # the run's first model call meets the outage (real dispatch)
        free_llm.call("s", "p", Out)
    coord = _coordinator(db, tmp_path, monkeypatch, write_script)
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_01_topic_1")
    assert db.get_topic_by_id("01_topic")["status"] == "queued"      # not 'failed': not the topic's problem
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"] == "fail:run_01_topic_1"]
    text = notifications.plain(item["title"] + " " + item["body"])
    assert "Gemini was unavailable" in text and "provider outage" in text and "set aside" not in text
    assert item["actions"][0] == {"text": "🔁 Try again", "callback_data": f"qretry:{db.run_key('run_01_topic_1')}"}
    # Try again starts that topic now, even when it is not the next in the queue
    db.bump_topic("02_topic")
    started = []
    h = make_command_handler(db, lambda: None,
                             lambda content_format="reel", extra=None: started.append(extra) or "🎬 Starting")
    reply, _ = h(*item["actions"][0]["callback_data"].split(":", 1))
    assert started == [["--topic-id", "01_topic"]] and getattr(reply, "done", None) is True

    # a content failure (the fact check rejecting the script) keeps today's behaviour: the topic is set aside
    def rejected(topic, *a, **k):
        raise RuntimeError("Script rejected by guardrail: REJECTED by fact checker: 2 untraceable claim(s)")
    monkeypatch.setattr(coord, "_produce_and_publish", rejected)
    with pytest.raises(RuntimeError):
        coord.run_cycle("03_topic", auto_approve=False, dry_run=True, run_id="run_03_topic_1")
    assert db.get_topic_by_id("03_topic")["status"] == "failed"
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"] == "fail:run_03_topic_1"]
    assert "set aside" in item["body"] and [a["text"] for a in item["actions"]][0] == "Back to the queue"


# ------------------------------------------------------------------------------------------------------------ L-4
def _bot(db, monkeypatch):
    from tests.test_ui01c_progress_panel import make_bot
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    return make_bot(db, monkeypatch)


def _panel(db, fake, run_id):
    """The run's progress panel as the chat shows it now (a re-post may have sent it again, in order, under a new
    message): (its message id, its text, its keyboard); the test fails when it has no row."""
    from src.telegram_layout import slot_message
    mid = slot_message(db, f"progress:{run_id}")
    assert mid is not None, f"no progress panel row for {run_id}"
    shown = fake.messages[mid]
    return mid, shown["text"], json.loads(shown.get("reply_markup") or '{"inline_keyboard": []}')["inline_keyboard"]


def test_a_failed_run_leaves_its_outcome_line_until_the_next_runs_panel(db, monkeypatch):
    from src import notifications
    from src.telegram_layout import slot
    bot, fake = _bot(db, monkeypatch)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("pr1", topic)
    db.update_run("pr1", "producing", script_payload={"title": "The Nazca Lines", "topic_id": topic})
    first = bot.send_progress_card("pr1", "The Nazca Lines")
    assert first is not None
    db.update_run("pr1", "failed", error="ProviderUnavailable: Gemini and Claude were unavailable")
    notifications.note_outage(db, "pr1", "Gemini and Claude were unavailable")
    assert bot.finish_progress_card(first, "The Nazca Lines", "pr1", success=False,
                                    error="Gemini overloaded (HTTP 503)")
    line = ("❌ <b>The Nazca Lines stopped at step\u00a01\u00a0of\u00a05</b>\nGemini and Claude unavailable.\n"
            "The pinned card says what you can do.")
    assert fake.messages[first]["text"] == line                      # edited in place, never deleted first
    mid, text, keys = _panel(db, fake, "pr1")                        # and so it shows, in the layout's order
    assert text == line and keys == [] and mid not in fake.deleted
    [item] = [i for i in notifications.open_items(db) if i["dedupe_key"] == "fail:pr1"]
    assert item["actions"][0]["text"] == "🔁 Try again" and "set aside" not in item["body"]
    # it stays: the reaper leaves it, and a re-post copies the line, not a progress panel
    import time
    assert bot.reap_progress_panels(now=time.time() + 3600) == 0 and _panel(db, fake, "pr1")[1] == line
    assert (slot(db, "progress:pr1") or {})["payload"]["outcome"] == line
    assert (bot.panel_copy(mid, "progress:pr1") or {})["text"] == line
    # the next run's panel replaces it
    db.create_run("pr2", topic)
    db.update_run("pr2", "producing", script_payload={"title": "The Nazca Lines", "topic_id": topic})
    bot.send_progress_card("pr2", "The Nazca Lines")
    assert mid in fake.deleted and slot(db, "progress:pr1") is None and _panel(db, fake, "pr2")


def test_a_cancelled_run_leaves_its_outcome_line(db, monkeypatch):
    from src.telegram_layout import slot
    bot, fake = _bot(db, monkeypatch)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("pc1", topic)
    db.update_run("pc1", "producing", script_payload={"title": "Petra", "topic_id": topic})
    first = bot.send_progress_card("pc1", "Petra")
    assert first is not None
    bot.update_progress_card(first, 3, 5, "Petra", "pc1", "voice")
    db.update_run("pc1", "cancelled")
    bot.finish_progress_card(first, "Petra", "pc1", success=False, error="Cancelled by operator")
    mid, text, keys = _panel(db, fake, "pc1")
    assert text == "⏹ <b>Petra</b> was cancelled at step\u00a03\u00a0of\u00a05" and keys == []
    assert (slot(db, "progress:pc1") or {})["payload"]["outcome"] == text
