"""rc86 bot fixes 1, fix round 3: the operator reads the real reason AND is offered the right next step.

Fix round 2 (F1) made every sentence written for the operator a Refusal, shown as written, and a refusal gets no Try
again. Temporary causes (Gemini overloaded, a quota that resets, the fact re-check waiting) became refusals too, so
they lost the Try again they had. Now each Refusal class says whether time alone changes the answer
(`Refusal.temporary`, decided where it is raised, never from its words): a temporary one is shown as a failure, its
sentence with Try again (and Jobs where the failed path has it, ⚠️ not 🤔); a permanent one is shown as before.

Also: the fact re-check's reason no longer names a Python class (O1), nor does a refusal said on the posting path
(main._error_words); the regeneration limit names the fresh start that fits the topic as Queue shows it (O2); a
rejected OpenAI key is a refusal like its Anthropic twin (O4)."""
import html
import inspect
import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

import main as main_module
from src import config, control, fact_evidence, free_llm, gemini, groq, llm, openai_llm, operator_jobs
from src import db as db_module
from src.openai_tier import OpenAIBudgetExceeded
from src.operator_jobs import Refusal, final_refusal, refusal_of
from src.second_check import StillMissing
from src.telegram_bot import refusal_screen
from tests.test_qf110_posting_survives_updates import _approved_run, _code_update, _mock_checkers
from tests.test_rc86_a20_typed_wait_ends import _rig

OVERLOADED = "Gemini is temporarily overloaded (HTTP 503); try again later."
CREDIT = "The Gemini key's prepaid credit is depleted (HTTP 402); top up the project's billing in Google AI Studio."
CLASS_NAME = re.compile(r"[A-Z][a-z]+(Error|Refusal|Unavailable|Exhausted|Quota|Outage)\b")


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)


class _Reply:
    def __init__(self, status):
        self.status_code, self.headers, self.ok, self.text = status, {}, status < 400, "{}"

    def json(self):
        raise ValueError("no JSON")


def _gemini(monkeypatch, status):
    """A call that raises from Gemini's real raise site for this HTTP status."""
    monkeypatch.setattr(gemini.requests, "post", lambda *a, **k: _Reply(status))
    return lambda: gemini._post({}, key="a-test-key")


def _buttons(message):
    markup = message.get("reply_markup") or {}
    if isinstance(markup, str):
        markup = json.loads(markup)
    return [b.get("text") for row in (markup.get("inline_keyboard") or []) for b in row]


# ------------------------------------------------------------------ item 1: every Refusal class decides on purpose

# Every class that inherits Refusal, and whether time alone changes its answer. A new class must be added here: the
# test below fails until it is decided.
DECIDED = {
    "src.operator_jobs.Refusal": False,             # the base: a sentence that needs the operator, unless a class says
    "src.db.QueueEmpty": False,                     # nothing to make: new topics or a restore are needed
    "src.llm.LLMRefusal": False,                    # no or rejected Claude key
    "src.llm.CreditExhausted": False,               # Anthropic credit spent; the usage limit (until its date)
    "src.llm.BudgetExceeded": False,               # the monthly Claude budget: until next month or a raise
    "src.openai_tier.OpenAIBudgetExceeded": False,  # rc104: OpenAI's cap or brake: until a new month, day or a raise
    "src.llm.IndependentCheckUnavailable": False,   # settings: no independent second checker
    "src.free_llm.FreeQuotaUnavailable": False,     # no free key, FREE_TIER_HEAVY=false, the paid cap or credit
    #                                                 (after a free outage: temporary on the instance, fix round 4)
    "src.free_llm.GeminiQuotaOutage": True,         # the free quota used up or overloaded: it resets
    "src.openai_llm.OpenAICreditExhausted": False,  # OpenAI credit or a dashboard limit
    "src.gemini.GeminiRefusal": False,              # no Gemini key
    "src.gemini.CreditExhausted": False,            # the Gemini key's prepaid credit
    "src.gemini.QuotaExhausted": True,              # HTTP 429: the quota resets
    "src.gemini.GeminiOverloaded": True,            # HTTP 503: overloaded for now
    "src.groq.GroqQuota": True,                     # the free plan's limit for now
    "src.fact_evidence.RecheckUnavailable": True,   # the re-check is tried again later
    "src.second_check.StillMissing": True,          # another provider's check is asked for again by itself (rc102)
    "src.operator_jobs.NotNow": True,               # a busy or holding service, a run that holds the topic (rc97)
}


def _all_subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from _all_subclasses(sub)


def test_every_refusal_class_decides_whether_it_is_temporary():
    assert issubclass(StillMissing, Refusal)   # its module loads late: without it the class was not counted
    assert issubclass(OpenAIBudgetExceeded, Refusal)   # rc104: so does this one's
    found = {f"{c.__module__}.{c.__qualname__}": c for c in [Refusal, *_all_subclasses(Refusal)]
             if c.__module__.startswith("src.")}
    assert set(found) == set(DECIDED), "a Refusal class was added or removed: decide its `temporary` here"
    assert {name: getattr(cls, "temporary", None) for name, cls in found.items()} == DECIDED


def test_the_503_raises_are_gemini_overloaded_and_temporary(monkeypatch):
    assert "GeminiOverloaded(" in inspect.getsource(gemini.structured)        # the vision call's 503 too
    error = operator_jobs_raised(_gemini(monkeypatch, 503))
    assert type(error).__name__ == "GeminiOverloaded" and isinstance(error, gemini.GeminiError)
    assert refusal_of(error) == OVERLOADED and final_refusal(error) == ""
    credit = operator_jobs_raised(_gemini(monkeypatch, 402))
    assert final_refusal(credit) == CREDIT


def operator_jobs_raised(call):
    try:
        call()
    except BaseException as error:  # noqa: BLE001 - whatever it raises is what is read
        return error
    raise AssertionError("it did not raise")


@pytest.mark.parametrize("status, temporary", [(503, True), (429, True), (402, False)])
def test_a_panel_job_stopped_by_a_temporary_refusal_offers_try_again(db, monkeypatch, tmp_path, status, temporary):
    raises = _gemini(monkeypatch, status)
    words = refusal_of(operator_jobs_raised(raises))
    bot, fake, dash, _say, _handler, _asked = _rig(db, monkeypatch, tmp_path)
    bot.start_operator_job("Covers", raises, resource="ccov:",
                           navigation=(dash, False, bot._panel_revisions.get(dash, 0)))
    bot.drain()
    shown = {**fake.messages[dash], "text": html.unescape(fake.messages[dash]["text"])}
    assert words and words in shown["text"]                                  # its sentence, on both
    if temporary:   # c8455647: "Covers: not done." with only the way home
        assert shown["text"].startswith("⚠️ <b>Covers</b>: failed.")
        assert {"Try again", "Jobs"} <= set(_buttons(shown))
    else:
        assert shown["text"].startswith("⚠️ <b>Covers</b>: not done.")
        assert "Try again" not in _buttons(shown) and "Jobs" not in _buttons(shown)
    job = json.loads(db.get_setting(next(k for k in _settings(db) if k.startswith("operator_job:"))))
    assert job["refused"] is (not temporary)


def _settings(db):
    with db._conn() as conn:
        return [r[0] for r in conn.execute("SELECT key FROM settings")]


@pytest.mark.parametrize("status, temporary", [(503, True), (402, False)])
def test_a_tapped_screen_stopped_by_a_temporary_refusal_offers_try_again(db, monkeypatch, tmp_path, status,
                                                                         temporary):
    raises = _gemini(monkeypatch, status)
    bot, fake, dash, _say, _handler, _asked = _rig(db, monkeypatch, tmp_path)

    def failing(action, args):
        raises()
    tap = {"id": "c1", "from": {"id": 7}, "data": "chelp:", "message": {"message_id": dash, "chat": {"id": 100}}}
    bot._process_update({"update_id": 9001, "callback_query": tap}, failing)
    bot.drain()
    shown = {**fake.messages[dash], "text": html.unescape(fake.messages[dash]["text"])}
    if temporary:   # c8455647: "🤔 Gemini is temporarily overloaded ..." with only the way home
        assert shown["text"] == f"⚠️ Could not open this screen. {OVERLOADED}"
        assert "Try again" in _buttons(shown)
    else:
        assert shown["text"] == f"🤔 {CREDIT}"
        assert "Try again" not in _buttons(shown)


def test_a_command_with_a_retry_offers_try_again_with_a_temporary_refusal_s_sentence(db, monkeypatch, tmp_path):
    raises = _gemini(monkeypatch, 503)
    bot, fake, dash, _say, _handler, _asked = _rig(db, monkeypatch, tmp_path)

    def failing(command, args):
        raises()
    bot._run_command(failing, "covers", "", target=(dash, False, bot._panel_revisions.get(dash, 0)),
                     retry=("Covers", "ccov:"))
    shown = fake.messages[dash]
    assert shown["text"].startswith(f"⚠️ Could not open Covers. {OVERLOADED}")
    assert "Try again" in _buttons(shown)
    permanent = _gemini(monkeypatch, 402)
    bot._run_command(lambda command, args: permanent(), "covers", "",
                     target=(dash, False, bot._panel_revisions.get(dash, 0)), retry=("Covers", "ccov:"))
    assert html.unescape(fake.messages[dash]["text"]).startswith(f"🤔 {CREDIT}")
    assert "Try again" not in _buttons(fake.messages[dash])


def test_the_refusal_screen_marks_a_temporary_refusal_as_a_failure_that_passes():
    assert refusal_screen(groq.GroqQuota("Groq free-plan limit reached for now"))[0] == (
        "⚠️ Groq free-plan limit reached for now")
    assert refusal_screen(fact_evidence.RecheckUnavailable("waiting before the next try"))[0].startswith("⚠️ ")
    budget = "Monthly Claude budget reached."
    assert refusal_screen(llm.BudgetExceeded(budget))[0] == f"🤔 {budget}"


def test_the_free_quota_outage_is_temporary_and_its_configuration_refusals_are_not(monkeypatch):
    monkeypatch.setattr(free_llm, "paid_fallback_allowed", lambda: False)
    why = "The free Gemini quota is used up for now (gemini-test): Gemini quota exceeded (HTTP 429)."
    outage = operator_jobs_raised(lambda: free_llm._paid_fallback("s", "p", None, "gemini-test", "heavy", why,
                                                                  outage=True))
    assert isinstance(outage, free_llm.GeminiQuotaOutage) and final_refusal(outage) == ""
    no_key = operator_jobs_raised(lambda: free_llm._paid_fallback("s", "p", None, "gemini-test", "heavy",
                                                                  "GEMINI_FREE_API_KEY is not set."))
    assert type(no_key) is free_llm.FreeQuotaUnavailable and final_refusal(no_key) == "GEMINI_FREE_API_KEY is not set."


# ------------------------------------------------------------------ fix round 4, item 1: the free outage behind a
# billed key that is capped or out of credit passes with the free quota (the next call asks the free key again)

FREE_WHY = "The free Gemini quota is used up for now (gemini-test): Gemini quota exceeded (HTTP 429)."
CAPPED = "The paid fallback for heavy tasks has reached its $5.00 monthly cap ($5.00 spent)."
NO_CREDIT = f"The paid fallback cannot run either: {CREDIT}"
LATER = "Try again later, when the free model can take it again."


def _billed_closed(monkeypatch, billed, outage):
    """A call that raises from _paid_fallback's real raise site: the billed key's cap spent or its credit (402)."""
    monkeypatch.setattr(free_llm, "paid_fallback_allowed", lambda: True)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "a-billed-key")
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "a-free-key")
    monkeypatch.setattr(free_llm, "_paid_cap", lambda task_class: 5.0)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 5.0 if billed == "capped" else 0.0)
    if billed == "credit":
        def no_credit(*a, **k):
            raise gemini.CreditExhausted(CREDIT)
        monkeypatch.setattr(free_llm, "_ask", no_credit)
    return lambda: free_llm._paid_fallback("s", "p", None, "gemini-test", "heavy", FREE_WHY, outage=outage)


def _billed_words(billed, outage):
    said = CAPPED if billed == "capped" else NO_CREDIT
    return f"{FREE_WHY[:-1]}. {said} {LATER}" if outage else f"{FREE_WHY} {said}"


BILLED_CASES = [("capped", True), ("credit", True), ("capped", False), ("credit", False)]


@pytest.mark.parametrize("billed, outage", BILLED_CASES)
def test_a_free_outage_behind_a_closed_billed_key_is_temporary_on_its_instance(monkeypatch, billed, outage):
    error = operator_jobs_raised(_billed_closed(monkeypatch, billed, outage))
    assert type(error) is free_llm.FreeQuotaUnavailable                  # its class, and so its paths, unchanged
    assert not isinstance(error, free_llm.ProviderUnavailable)
    assert error.temporary is outage and free_llm.FreeQuotaUnavailable.temporary is False
    assert refusal_of(error) == _billed_words(billed, outage)            # d595ffc0: permanent, no "Try again later"
    assert final_refusal(error) == ("" if outage else _billed_words(billed, outage))


@pytest.mark.parametrize("billed, outage", BILLED_CASES)
def test_a_free_outage_behind_a_closed_billed_key_offers_try_again_on_job_screen_and_command(
        db, monkeypatch, tmp_path, billed, outage):
    raises = _billed_closed(monkeypatch, billed, outage)
    words = _billed_words(billed, outage)
    bot, fake, dash, _say, _handler, _asked = _rig(db, monkeypatch, tmp_path)
    bot.start_operator_job("Covers", raises, resource="ccov:",
                           navigation=(dash, False, bot._panel_revisions.get(dash, 0)))
    bot.drain()
    job = {**fake.messages[dash], "text": html.unescape(fake.messages[dash]["text"])}
    assert words in job["text"]
    assert job["text"].startswith("⚠️ <b>Covers</b>: " + ("failed." if outage else "not done."))
    assert ({"Try again", "Jobs"} <= set(_buttons(job))) is outage
    assert ("Try again" in _buttons(job)) is outage

    def failing(*_args):
        raises()
    tap = {"id": "c1", "from": {"id": 7}, "data": "chelp:", "message": {"message_id": dash, "chat": {"id": 100}}}
    bot._process_update({"update_id": 9001, "callback_query": tap}, failing)
    bot.drain()
    screen = html.unescape(fake.messages[dash]["text"])
    assert screen == (f"⚠️ Could not open this screen. {words}" if outage else f"🤔 {words}")
    assert ("Try again" in _buttons(fake.messages[dash])) is outage

    bot._run_command(failing, "covers", "", target=(dash, False, bot._panel_revisions.get(dash, 0)),
                     retry=("Covers", "ccov:"))
    command = html.unescape(fake.messages[dash]["text"])
    assert command.startswith(f"⚠️ Could not open Covers. {words}" if outage else f"🤔 {words}")
    assert ("Try again" in _buttons(fake.messages[dash])) is outage


# ------------------------------------------------------------------ item 4: a rejected OpenAI key is a refusal

def test_a_rejected_openai_key_is_a_permanent_refusal_like_its_anthropic_twin():
    import openai
    response = httpx.Response(401, request=httpx.Request("POST", "https://api.openai.com/v1/responses"))
    error = openai_llm._translate(openai.AuthenticationError("invalid key", response=response, body=None), "m")
    assert isinstance(error, llm.LLMRefusal) and isinstance(error, llm.LLMError)   # c8455647: a plain LLMError
    assert final_refusal(error) == "OPENAI_API_KEY was rejected (HTTP 401)."


# ------------------------------------------------------------------ item 2: no class name in the re-check's reason

@pytest.mark.parametrize("cause, said", [
    (gemini.QuotaExhausted("Gemini quota exceeded (HTTP 429)."), "evidence check unavailable: Gemini quota exceeded "
                                                                 "(HTTP 429)"),
    (llm.ProviderUnavailable("every tier refused", providers=("Gemini", "Claude")),
     "evidence check unavailable: Gemini and Claude were unavailable"),
    ("a library's error", "evidence check unavailable: the checker failed"),
])
def test_the_recheck_reason_says_its_cause_in_words(monkeypatch, tmp_path, cause, said):
    from src import trace_check
    sheet = tmp_path / "sheet.json"
    sheet.write_text('{"facts": []}', encoding="utf-8")
    monkeypatch.setattr(fact_evidence, "recheck_sheet", lambda payload: sheet)

    def fails(payload, sheet):
        if isinstance(cause, str):
            json.loads("")                     # raised inside the json library: its text is not a sentence
        raise cause
    monkeypatch.setattr(trace_check, "check", fails)
    trace = operator_jobs_raised(lambda: fact_evidence.run_recheck({}, "f" * 64))
    assert str(trace) == said.replace("evidence check", "trace check")    # c8455647: "...: QuotaExhausted"
    monkeypatch.setattr(trace_check, "check", lambda payload, sheet: (True, 100.0, [{"claim": "c"}], "ok"))
    monkeypatch.setattr(trace_check, "evidence_check", fails)
    evidence = operator_jobs_raised(lambda: fact_evidence.run_recheck({}, "f" * 64))
    assert str(evidence) == said and not CLASS_NAME.search(str(evidence))


def test_a_refusal_on_the_posting_path_is_said_without_its_class_name():
    assert main_module._error_words(fact_evidence.RecheckUnavailable("waiting before the next try")) == (
        "waiting before the next try")                                    # c8455647: "RecheckUnavailable: ..."
    own = operator_jobs_raised(lambda: _throw(ValueError("Not posted: its copy changed.")))
    assert main_module._error_words(own) == "Not posted: its copy changed."   # c8455647: "ValueError: Not posted: ..."
    library = operator_jobs_raised(lambda: int("x"))                   # Python's own error: said as before
    assert main_module._error_words(library) == "ValueError: invalid literal for int() with base 10: 'x'"


def _throw(error):
    raise error


# The reviewer's posting-path harness (round 3, D): 5 states x 7 entry points, every text the operator is shown
SLOT = datetime(2026, 11, 12, 17, 0, tzinfo=UTC)
STATES = ["live", "tries6", "waiting", "noverdict", "success"]
PATHS = ["promote", "postnow_unbooked", "slot", "postnow_booked", "retry_reel", "bot_promote", "bot_job"]
WAITING_WHY = "evidence check unavailable: Gemini quota exceeded (HTTP 429)"   # as this release stores it


@pytest.fixture
def posting(db, tmp_path, monkeypatch, checked_stamp):
    from src.telegram_state import initialize, put, review_fingerprint
    run, _ = _approved_run(tmp_path, checked_stamp)
    db.create_run("run_x", "01_topic")
    db.update_run("run_x", "simulated", script_payload=run["script_payload"],
                  master_video_path=run["master_video_path"], thumbnail_cover_path=run["thumbnail_cover_path"])
    initialize(db)
    db.record_approval("run_x", "01_topic", 77)
    put(db, "review-card", "run_x:77", review_fingerprint(db, "run_x"))
    db.update_approval_decision("run_x", "approved")
    _code_update(monkeypatch)
    monkeypatch.setattr("src.release.require_release", lambda run, dry_run=False: {"status": "pass"})
    c = main_module.PipelineCoordinator.__new__(main_module.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, False, False
    c.topic_engine = SimpleNamespace(record_status=lambda *a, **k: None, get_topic_by_id=db.get_topic_by_id)
    c.alerts = []
    c._alert = lambda text, buttons=None, **k: c.alerts.append(text)
    c._binding_problem = lambda run_id, require_approval=False: None
    c.publisher = SimpleNamespace(
        build_envelope=lambda *a, **k: {"run_id": "run_x"},
        publish_reel=lambda envelope, dry_run=False: {"status": "published", "publish_result": {"ok": True},
                                                      "platforms": {}})
    return c


def _operator_texts(c, db, result, shown):
    texts = list(c.alerts) + [str(v) for v in shown]
    if "returned" in result and isinstance(result["returned"], str):
        texts.append(result["returned"])
    if "raised" in result:   # what a job card, a screen and a held notice make of it
        texts += [operator_jobs.failure_words(result["raised"]), main_module._error_words(result["raised"])]
    with db._conn() as conn:
        for (value,) in conn.execute("SELECT value FROM settings WHERE key LIKE 'fact_recheck_wait:%' "
                                     "OR key LIKE 'operator_job:%'"):
            stored = json.loads(value) if value else {}
            texts += [str(stored.get("why") or ""), str(stored.get("said") or "")]
        for (detail,) in conn.execute("SELECT detail_json FROM scheduled_posts"):
            texts.append(str((json.loads(detail) if detail else {}).get("held") or ""))
    return texts


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("state", STATES)
def test_no_class_name_reaches_the_operator_on_the_posting_path(posting, db, monkeypatch, tmp_path, state, path):
    c = posting
    if path in ("slot", "postnow_booked", "retry_reel"):
        db.update_run("run_x", "scheduled")
        db.add_scheduled_post("run_x", "reel", SLOT.isoformat(), [])
    if state == "live":
        db.create_run("run_live", "01_topic")
        db.update_run("run_live", "producing")
        db.set_setting("active_progress", json.dumps({"run_id": "run_live"}))
    elif state in ("tries6", "waiting"):
        db.set_setting(c.RECHECK_WAIT_PREFIX + "run_x", json.dumps(
            {"tries": 6 if state == "tries6" else 1, "why": WAITING_WHY,
             "next_at": 0 if state == "tries6" else 4102444800}))
    elif state == "noverdict":
        _mock_checkers(monkeypatch, evidence="unavailable")
    else:
        _mock_checkers(monkeypatch)
    result, shown = {}, []

    def call(fn):
        try:
            result["returned"] = fn()
        except Exception as e:  # noqa: BLE001 - what it raised is what is read
            result["raised"] = e
    if path.startswith("bot_"):
        bot, fake, dash, _say, handler, _asked = _rig(db, monkeypatch, tmp_path)
        if path == "bot_promote":
            def acting(action, args):
                return c.promote_run("run_x") if action == "promote" else handler(action, args)
            call(lambda: bot._process_update({"update_id": 9001, "callback_query": {
                "id": "c1", "from": {"id": 7}, "data": f"promote:{db.run_key('run_x')}",
                "message": {"message_id": dash, "chat": {"id": 100}}}}, acting))
        else:
            call(lambda: bot.start_operator_job("Post for real", lambda: c.promote_run("run_x"),
                                                resource=f"promote:{db.run_key('run_x')}",
                                                navigation=(dash, False, bot._panel_revisions.get(dash, 0))))
        bot.drain()
        shown = [m.get("text") or m.get("caption") or "" for m in fake.messages.values()]
    elif path == "promote":
        call(lambda: c.promote_run("run_x"))
    elif path in ("postnow_unbooked", "postnow_booked"):
        call(lambda: c.post_now("run_x"))
    elif path == "retry_reel":
        monkeypatch.setattr(c, "_reel_failed_platforms", lambda run_id: (["instagram"], 0))
        call(lambda: c.retry_reel("run_x"))
    else:
        call(lambda: [c.post_due(now=SLOT + timedelta(minutes=m)) for m in (1, 2, 3)])
    texts = _operator_texts(c, db, result, shown)
    assert [t for t in texts if CLASS_NAME.search(t)] == []


# ------------------------------------------------------------------ item 3: the limit names the topic's fresh start

@pytest.fixture
def held(db, tmp_path, monkeypatch):
    c = main_module.PipelineCoordinator.__new__(main_module.PipelineCoordinator)
    c.db = db
    db.create_run("held", "01_topic")
    (tmp_path / "held").mkdir()
    (tmp_path / "held" / "m.mp4").write_bytes(b"0")
    db.update_run("held", "simulated", master_video_path=tmp_path / "held" / "m.mp4")
    db.set_setting(control.REGENERATIONS_PREFIX + "held", str(control.MAX_REGENERATIONS))
    monkeypatch.setattr("src.posting_view.legacy_new_version", lambda db, run_id: True)
    return c


@pytest.mark.parametrize("status, words", [
    ("queued", "Render the topic again from the queue for a fresh start."),
    ("rejected", "Its topic is set aside: restore it from the queue's “Set aside” list for a fresh start."),
    ("published", "Its topic is in the queue's “Set aside” list: restore it from there for a fresh start."),
    ("archived", "Its topic is in the queue's “Set aside” list: restore it from there for a fresh start."),
    # d595ffc0: "waits for an approved video of it to be posted" / "waits for its booked post": it is this approved
    # video, held and not booked (fix rounds 4-5, O2; a simulated run never holds its topic: test below)
    ("approved", "Its topic is held by this video, so the queue does not offer it now."),
    ("scheduled", "Its topic is held by this video, so the queue does not offer it now."),
])
def test_the_limit_refusal_names_the_fresh_start_queue_offers_for_its_topic(held, db, status, words):
    run = "approved" if status in ("approved", "scheduled") else "simulated"   # only an approved run sets these
    db.update_run("held", run)
    db.record_topic_status("01_topic", status, "held")
    reply = held.prepare_new_version("held")
    assert reply.endswith("Nothing was changed. " + words)     # c8455647: "Render the topic again", but set aside
    assert db.get_run("held")["status"] == run
    topic = db.get_topic_by_id("01_topic")
    restorable = status in db_module.RESTORABLE_STATUSES
    assert ("Set aside" in words) is restorable           # the words name the list Queue shows it in
    handler = control.make_command_handler(db, lambda: None, lambda: "")
    queue_text = handler("qrefresh", "")[0]
    if restorable:
        assert topic["title"] in handler("v2.aside", "")[0]
    elif status != "queued":
        assert topic["title"] not in queue_text


def test_a_topic_marked_in_production_is_told_by_whether_its_last_run_is_over(held, db):
    db.record_topic_status("01_topic", "in_production", "held")
    db.update_run("held", "approved")                         # its newest run is this video, held: nothing else
    assert main_module._fresh_start_words(db, "held") == (     # d595ffc0: "waits for a run ... being made ..."
        "Its topic is held by this video, so the queue does not offer it now.")
    db.update_run("held", "producing")                        # its newest run is being made
    assert main_module._fresh_start_words(db, "held") == (
        "Its topic waits for a run of it that is being made or waits for its review, so the queue does not offer "
        "it now; a fresh start can be made once that is settled.")
    db.update_run("held", "failed")                           # its newest run is over: Queue lists it to restore
    assert "01_topic" in control.stale_topics(db)
    assert main_module._fresh_start_words(db, "held") == (
        "Its topic is in the queue's “Set aside” list: restore it from there for a fresh start.")


@pytest.mark.parametrize("topic, other, words", [
    ("in_production", "approved", "Its topic waits for a run of it that is approved or booked, so the queue does not "
                                  "offer it now; a fresh start can be made once that is settled."),
    ("in_production", "scheduled", "Its topic waits for a run of it that is approved or booked, so the queue does not "
                                   "offer it now; a fresh start can be made once that is settled."),
    ("in_production", "pending_approval", "Its topic waits for a run of it that is being made or waits for its review, "
                                          "so the queue does not offer it now; a fresh start can be made once that is "
                                          "settled."),
    ("scheduled", "scheduled", "Its topic waits for its booked post (see Posting), so the queue does not offer it now; "
                               "a fresh start can be made once that is settled."),
    ("approved", "approved", "Its topic waits for an approved video of it to be posted, so the queue does not offer it "
                             "now; a fresh start can be made once that is settled."),
])
def test_a_topic_held_by_another_run_is_told_what_that_run_is(held, db, topic, other, words):
    db.create_run("other", "01_topic")                        # a newer run of the topic holds it
    db.update_run("other", other)
    db.record_topic_status("01_topic", topic, "other")
    assert main_module._fresh_start_words(db, "held") == words


@pytest.mark.parametrize("topic", ["approved", "scheduled"])
def test_a_simulated_video_never_holds_its_topic(held, db, topic):
    db.record_topic_status("01_topic", topic, "held")         # "held" is simulated and no other run holds the topic
    assert main_module._fresh_start_words(db, "held") == (     # cd669286: "Its topic is held by this video"
        "Open Queue to see where its topic stands.")


@pytest.mark.parametrize("topic, older, booked, refused, words", [
    ("scheduled", "scheduled", True, "approved", "Its topic waits for its booked post (see Posting), so the queue does "
                                                 "not offer it now; a fresh start can be made once that is settled."),
    ("approved", "approved", False, "approved", "Its topic waits for an approved video of it to be posted, so the "
                                                "queue does not offer it now; a fresh start can be made once that is "
                                                "settled."),
    ("scheduled", "approved", True, "simulated", "Its topic waits for its booked post (see Posting), so the queue "
                                                 "does not offer it now; a fresh start can be made once that is "
                                                 "settled."),
    ("approved", "approved", False, "simulated", "Its topic waits for an approved video of it to be posted, so the "
                                                 "queue does not offer it now; a fresh start can be made once that is "
                                                 "settled."),
])
def test_an_older_run_that_holds_the_topic_is_named_not_the_newest(db, topic, older, booked, refused, words):
    db.create_run("older", "01_topic")                        # its approval or booking holds the topic
    db.update_run("older", older)
    if booked:
        db.add_scheduled_post("older", "reel", "2027-01-01T17:00:00+00:00", [])
    db.record_topic_status("01_topic", topic, "older")
    db.create_run("refused", "01_topic")                      # the newest run, the one refused
    db.update_run("refused", refused)
    assert main_module._fresh_start_words(db, "refused") == words   # cd669286: "Its topic is held by this video"


MADE = "a run of it that is being made or waits for its review"
POSTING = "a run of it whose post is being sent or still booked (see Posting)"


def _hold_with(db, others):
    """Topic 01_topic in production, the refused run approved, and the other runs (id, status, booking or None)."""
    for run_id, status, booking in others:
        db.create_run(run_id, "01_topic")
        db.update_run(run_id, status)
        if booking:
            post = db.add_scheduled_post(run_id, "reel", "2027-01-01T17:00:00+00:00", [])
            if booking != "pending":
                db.update_scheduled_post(post, booking)
    db.create_run("refused", "01_topic")
    db.update_run("refused", "approved")
    db.record_topic_status("01_topic", "in_production", "refused")
    return main_module._fresh_start_words(db, "refused")


def _waits(words):
    return (f"Its topic waits for {words}, so the queue does not offer it now; a fresh start can be made once that "
            "is settled.")


@pytest.mark.parametrize("others, words", [   # fd15b13b: "a run of it that is being made or waits for its review"
    ([("other", "publishing", None)], POSTING),                 # an upload claimed: the topic stays in production
    ([("other", "published", "pending")], POSTING),             # a follower post still booked
    ([("other", "publish_unknown", None)], POSTING),
    ([("made", "producing", None), ("other", "published", "pending")], f"{MADE}, and {POSTING}"),
])
def test_an_in_production_topic_names_each_kind_of_run_that_holds_it(db, others, words):
    assert _hold_with(db, others) == _waits(words)


@pytest.mark.parametrize("status", sorted(control.LIVE_RUN_STATUSES))
def test_every_live_status_of_another_run_has_its_words(db, status):
    assert set(main_module._HOLDER_KINDS) == control.LIVE_RUN_STATUSES   # a new live status must be named here
    assert _hold_with(db, [("other", status, None)]) == _waits(main_module._HOLDER_KINDS[status])


@pytest.mark.parametrize("booking", ["pending", "waiting", "blocked", "posting"])
def test_every_booking_that_holds_a_topic_is_a_post_still_booked(db, booking):
    assert set(main_module._HOLDING_BOOKINGS) == {*db.OPEN_BOOKING_STATUSES, "posting"} == {
        "pending", "waiting", "blocked", "posting"}                    # a new open booking status must be named here
    assert _hold_with(db, [("other", "published", booking)]) == _waits(POSTING)


def test_the_harness_reads_the_tables_it_names(db):
    with sqlite3.connect(db.db_path) as conn:
        columns = {r[1] for r in conn.execute("PRAGMA table_info(scheduled_posts)")}
    assert "detail_json" in columns
