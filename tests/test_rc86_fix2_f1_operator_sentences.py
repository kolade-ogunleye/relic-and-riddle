"""rc86 bot fixes 1, fix round 2, F1: a provider's or a checker's sentence for the operator reaches the operator.

Fix round 1 let one type through, operator_jobs.Refusal, and converted three raise sites. The second review found
the sentences the release before rc86 showed that still read "Something went wrong inside the bot. Its log has the
details.": no key, a rejected key, spent credit, the monthly budget, the quota, no independent checker, no signing
key, a fact re-check that waits, no writable improvement queue. Each is raised here by its own raise site and is
a Refusal there (the provider classes that carry only such sentences, or a subclass of both at the site), so
`failure_words(e) == str(e)`; an error that carries the SDK's, the server's or the library's text is still a plain
LLMError or GeminiError and still reads as the general line. Four real entry points show the sentence: the topic
ideas job, Edit text, Post for real and approving an improvement."""
import json

import anthropic
import httpx
import pytest
import requests

import main
from src import config, free_llm, gemini, groq, improve, llm, topic_proposer, trace_check
from src import fact_evidence as fe
from src.operator_jobs import NOT_SAID, Refusal, failure_words, refusal_of
from tests.test_rc86_a20_typed_wait_ends import _rig
from tests.test_rc86_fix1_a9_refusal_type import _raised

CREDIT = "Anthropic credit balance is too low; add credit in the Claude Console."
BUDGET = "Monthly Claude budget reached ($50.00 of $50.00)."
GEMINI_CREDIT = ("The Gemini key's prepaid credit is depleted (HTTP 402); top up the project's billing in Google AI "
                 "Studio.")
SDK_TEXT = "messages.0.content: Input should be a valid list"
SERVER_TEXT = "Internal error encountered."


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No provider is asked and nothing is written outside the test's folder (provider_status keeps its notes
    under DATA_DIR); a retry never sleeps."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(llm, "RETRY_PAUSE_SECONDS", 0)
    monkeypatch.setattr(llm, "CLAUDE_MONTHLY_BUDGET_USD", 0.0)   # no budget: the model chain as configured


def _shown(error) -> bool:
    """The operator reads the error's own sentence, whole: it is a refusal and nothing else is said."""
    return bool(str(error)) and refusal_of(error) == str(error) == failure_words(error)


def _claude(kind, text, status):
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return kind(text, response=response, body=None)


def _claude_answers(error):
    """What llm._first_request raises when Claude answers a request with `error` (its real except branches)."""
    def send(model):
        raise error
    return _raised(lambda: llm._first_request(send))


class _Reply:
    """A provider's HTTP reply, as requests returns it."""

    def __init__(self, status, body=None):
        self.status_code, self._body, self.headers = status, body, {}
        self.ok, self.text = status < 400, json.dumps(body or {})

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


def _gemini_answers(monkeypatch, status, body=None, tools=False):
    monkeypatch.setattr(gemini.requests, "post", lambda *a, **k: _Reply(status, body))
    return _raised(lambda: gemini._post({"tools": [{"type": "google_search"}]} if tools else {}, key="a-test-key"))


# ------------------------------------------------------------------ the raise sites, each by its own code
def test_claude_s_sentences_are_refusals_at_their_raise_sites(monkeypatch):
    monkeypatch.setattr(llm, "ANTHROPIC_API_KEY", "")
    no_key = _raised(llm._client)                                                             # src/llm.py: no key
    assert str(no_key) == "ANTHROPIC_API_KEY is not configured." and _shown(no_key)
    credit = _claude_answers(_claude(anthropic.BadRequestError, "Your credit balance is too low to access the API",
                                     400))
    assert str(credit) == CREDIT and _shown(credit) and type(credit) is llm.CreditExhausted
    rejected = _claude_answers(_claude(anthropic.AuthenticationError, "invalid x-api-key", 401))
    assert str(rejected) == "ANTHROPIC_API_KEY was rejected." and _shown(rejected)
    for error in (no_key, credit, rejected):                    # still what every `except LLMError` catches
        assert isinstance(error, llm.LLMError) and isinstance(error, RuntimeError)


def test_the_monthly_budget_is_a_refusal(monkeypatch):
    monkeypatch.setattr(llm, "CLAUDE_MONTHLY_BUDGET_USD", 50.0)
    monkeypatch.setattr(llm, "CLAUDE_BUDGET_MODEL", "")
    monkeypatch.setattr(llm, "_month_spend", lambda month: 50.0)
    error = _raised(llm.model_chain)
    assert str(error) == BUDGET and _shown(error) and type(error) is llm.BudgetExceeded


def test_the_usage_limit_says_when_access_returns_and_never_the_sdk_s_text():
    sdk = "You have reached your specified API usage limits. You will regain access on 2027-11-01 at 00:00 UTC"
    error = _claude_answers(_claude(anthropic.BadRequestError, sdk, 400))
    assert str(error) == ("The Anthropic account's API usage limit is reached (set in the Claude Console under "
                          "Limits); raise it to continue. Access returns 2027-11-01 00:00 UTC.")
    assert _shown(error) and "specified" not in str(error) and type(error) is llm.CreditExhausted
    undated = _claude_answers(_claude(anthropic.BadRequestError, "You have reached your usage limit", 400))
    assert str(undated).endswith("raise it to continue.") and _shown(undated)


def test_gemini_s_sentences_are_refusals_at_their_raise_sites(monkeypatch):
    no_key = _raised(lambda: gemini._post({}, key=""))
    assert str(no_key) == "No Gemini API key is configured for this call." and _shown(no_key)
    quota = _gemini_answers(monkeypatch, 429)
    assert str(quota) == "Gemini quota exceeded (HTTP 429)." and _shown(quota)
    grounded = _gemini_answers(monkeypatch, 429, tools=True)
    assert str(grounded).startswith("Gemini quota exceeded (HTTP 429). Google Search grounding") and _shown(grounded)
    credit = _gemini_answers(monkeypatch, 402)
    assert str(credit) == GEMINI_CREDIT and _shown(credit) and type(credit) is gemini.CreditExhausted
    busy = _gemini_answers(monkeypatch, 503)
    assert str(busy) == "Gemini is temporarily overloaded (HTTP 503); try again later." and _shown(busy)
    for error in (no_key, quota, grounded, credit, busy):       # still what every `except GeminiError` catches
        assert isinstance(error, gemini.GeminiError) and isinstance(error, RuntimeError)
    assert type(quota) is gemini.QuotaExhausted and busy.retry_after is None


def test_the_vision_call_s_sentences_are_refusals_too(monkeypatch):
    from pydantic import BaseModel

    class Answer(BaseModel):
        ok: bool

    monkeypatch.setattr(gemini, "GEMINI_API_KEY", "")
    no_key = _raised(lambda: gemini.structured("s", "p", Answer, key=""))
    assert str(no_key) == "No Gemini API key is configured for this call." and _shown(no_key)
    for status, words in ((429, "Gemini quota exceeded (HTTP 429)."),
                          (503, "Gemini is temporarily overloaded (HTTP 503); try again later.")):
        monkeypatch.setattr(gemini.requests, "post", lambda *a, status=status, **k: _Reply(status))
        error = _raised(lambda: gemini.structured("s", "p", Answer, key="a-test-key"))
        assert str(error) == words and _shown(error) and isinstance(error, gemini.GeminiError)


def test_groq_s_limit_is_a_refusal_and_still_a_groq_error(monkeypatch):
    from pydantic import BaseModel

    class Answer(BaseModel):
        ok: bool

    monkeypatch.setattr(groq, "available", lambda: True)
    monkeypatch.setattr(groq.requests, "post", lambda *a, **k: _Reply(429))
    error = _raised(lambda: groq.structured("s", "p", Answer))
    assert str(error) == "Groq free-plan limit reached for now" and _shown(error)
    assert isinstance(error, groq.GroqError) and type(error) is groq.GroqQuota


def test_the_free_key_s_reasons_are_refusals_and_an_outage_stays_an_outage(monkeypatch):
    from pydantic import BaseModel

    class Answer(BaseModel):
        ok: bool

    why = "The free Gemini quota is used up for now (gemini-test): Gemini quota exceeded (HTTP 429)."
    monkeypatch.setattr(free_llm, "paid_fallback_allowed", lambda: True)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "a-billed-key")
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "a-free-key")
    monkeypatch.setattr(free_llm, "_paid_cap", lambda task_class: 5.0)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 5.0)
    capped = _raised(lambda: free_llm._paid_fallback("s", "p", Answer, "gemini-test", "heavy", why))
    assert str(capped) == why + " The paid fallback for heavy tasks has reached its $5.00 monthly cap ($5.00 spent)."
    assert _shown(capped) and type(capped) is free_llm.FreeQuotaUnavailable and isinstance(capped, llm.LLMError)
    monkeypatch.setattr(free_llm, "_paid_cap", lambda task_class: 0.0)       # no billed key may take the call
    plain = _raised(lambda: free_llm._paid_fallback("s", "p", Answer, "gemini-test", "heavy", why))
    assert str(plain) == why and _shown(plain) and llm.provider_outage(plain) is None
    outage = _raised(lambda: free_llm._paid_fallback("s", "p", Answer, "gemini-test", "heavy", why, outage=True))
    assert type(outage) is free_llm.GeminiQuotaOutage and _shown(outage)
    assert llm.provider_outage(outage) is outage and outage.headline() == "Gemini was unavailable"


def test_no_independent_checker_and_no_signing_key_are_refusals(monkeypatch):
    monkeypatch.setattr(config, "SECOND_CHECK_MODELS", ["claude-opus-5-5"])
    monkeypatch.setattr(config, "CLAUDE_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK_MODELS", [])
    wrote = {"llm_models": {"writer": ["claude-opus-5-5"]}}
    none = _raised(lambda: trace_check._independent_claude(wrote))                   # src/trace_check.py
    assert str(none).startswith("No model is set up to give the second fact check") and _shown(none)
    assert type(none) is llm.IndependentCheckUnavailable and llm.provider_outage(none) is None
    assert issubclass(llm.IndependentCheckUnavailable, Refusal)   # src/fact_checker.py raises the same class
    from src import record_signing
    monkeypatch.setattr(record_signing, "is_production", lambda: True)
    monkeypatch.setattr(record_signing, "key_problem", lambda: "FACT_RECORD_KEY is not set in production")
    no_key = _raised(fe.require_signing_key)                                         # src/fact_evidence.py
    assert str(no_key) == ("FACT_RECORD_KEY is not set in production. Set FACT_RECORD_KEY in this environment's "
                           ".env and restart.")
    assert _shown(no_key) and isinstance(no_key, RuntimeError)


# ------------------------------------------------------------------ a library's or a server's text is never shown
def test_an_error_that_carries_the_sdk_s_or_the_server_s_text_stays_the_general_line(monkeypatch):
    rejected = _claude_answers(_claude(anthropic.BadRequestError, SDK_TEXT, 400))    # "Claude rejected the request: …"
    assert SDK_TEXT in str(rejected) and type(rejected) is llm.LLMError
    down = _claude_answers(_claude(anthropic.InternalServerError, "upstream connect error", 500))
    assert "upstream connect error" in str(down) and type(down) is llm.ProviderUnavailable   # "All Claude models …"
    server = _gemini_answers(monkeypatch, 500, {"error": {"message": SERVER_TEXT, "status": "INTERNAL"}})
    assert SERVER_TEXT in str(server) and type(server) is gemini.GeminiError         # "Gemini error HTTP 500: …"
    no_json = _gemini_answers(monkeypatch, 502)
    assert str(no_json) == "Gemini returned HTTP 502 with no JSON." and type(no_json) is gemini.GeminiError

    def dropped(*a, **k):
        raise requests.ConnectionError("HTTPSConnectionPool(host='generativelanguage.googleapis.com', port=443)")
    monkeypatch.setattr(gemini.requests, "post", dropped)
    line = _raised(lambda: gemini._post({}, key="a-test-key"))                       # "Gemini request failed: …"
    assert "HTTPSConnectionPool" in str(line) and type(line) is gemini.ConnectionDropped
    for error in (rejected, down, server, no_json, line):
        assert refusal_of(error) == "" and failure_words(error) == NOT_SAID
        assert not isinstance(error, Refusal)
    assert not issubclass(llm.LLMError, Refusal) and not issubclass(gemini.GeminiError, Refusal)
    assert not issubclass(llm.ProviderUnavailable, Refusal)


# ------------------------------------------------------------------ 1. the topic ideas job (propose)
def _proposing(monkeypatch, research):
    monkeypatch.setattr(topic_proposer, "_bank", lambda: {"topics": []})
    monkeypatch.setattr(topic_proposer, "claude_available", lambda: True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: True)
    monkeypatch.setattr(topic_proposer, "research", research)


def _claude_research(error):
    def research(*a, **k):
        def send(model):
            raise error
        return llm._first_request(send)
    return research


def test_the_topic_ideas_job_says_claude_s_sentence_when_no_gemini_stands_behind(db, monkeypatch, tmp_path):
    """src/topic_proposer.py: Claude's error is raised again when Gemini is not set up. The job's card says it."""
    _proposing(monkeypatch, _claude_research(_claude(anthropic.BadRequestError, "Your credit balance is too low",
                                                     400)))
    monkeypatch.setattr(topic_proposer, "BANK", db.topic_bank_file)   # never the real bank's lock (data/topics)
    monkeypatch.setattr(gemini, "available", lambda: False)
    error = _raised(lambda: topic_proposer.propose(db))
    assert str(error) == CREDIT and _shown(error)
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    bot.start_operator_job("Researching topic ideas", lambda: topic_proposer.propose(db), resource="propose:",
                           navigation=(dash, False, bot._panel_revisions.get(dash, 0)))
    bot.drain()
    text = fake.messages[dash]["text"]
    assert CREDIT in text and NOT_SAID not in text              # the tip: "Something went wrong inside the bot"


def test_the_topic_ideas_job_says_gemini_s_sentence_when_the_fallback_is_refused(db, monkeypatch):
    """src/topic_proposer.py: gemini.research is not caught. Its own sentence leaves the job as it is."""
    _proposing(monkeypatch, _claude_research(_claude(anthropic.InternalServerError, "upstream connect error", 500)))
    monkeypatch.setattr(topic_proposer, "BANK", db.topic_bank_file)   # never the real bank's lock (data/topics)
    monkeypatch.setattr(gemini, "available", lambda: True)
    monkeypatch.setattr(gemini, "GEMINI_API_KEY", "a-test-key")
    monkeypatch.setattr("src.config.PAID_FALLBACK_HEAVY_MONTHLY_USD", 1.0)   # the calls stand inside this cap (rc92)
    monkeypatch.setattr("src.free_llm._paid_spend", lambda task_class: 0.0)
    monkeypatch.setattr(gemini.requests, "post", lambda *a, **k: _Reply(402))
    error = _raised(lambda: topic_proposer.propose(db))
    assert str(error) == GEMINI_CREDIT and _shown(error)
    monkeypatch.setattr(gemini, "available", lambda: False)     # an outage with nothing behind it: the SDK's text
    outage = _raised(lambda: topic_proposer.propose(db))
    assert "upstream connect error" in str(outage) and failure_words(outage) == NOT_SAID


# ------------------------------------------------------------------ 2. Edit text (edit_copy)
@pytest.fixture
def editing(db, tmp_path, monkeypatch):
    """A review waiting, and the coordinator's real edit_copy and _verify_final_copy with a fact sheet to check
    against; the test says what the trace check does."""
    from types import SimpleNamespace

    from src import fact_sheet
    from tests.test_telegram_release_safety import ready_review
    ready_review(db, tmp_path)
    sheet = tmp_path / "sheet.json"
    sheet.write_bytes(b'{"facts": []}')
    monkeypatch.setattr(main, "fact_sheet_path", lambda topic_id: sheet)
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda topic_id, topic, data: data)
    monkeypatch.setattr(fe, "current_fact_review", lambda payload: False)
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db = db
    coordinator.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    return coordinator


def _checker_raises(monkeypatch, make):
    def check(payload, sheet):
        raise make()
    monkeypatch.setattr(trace_check, "check", check)


def test_edit_text_says_the_checker_s_sentence_and_changes_nothing(editing, db, monkeypatch):
    """main.py edit_copy caught only a ValueError around the fact check: the budget's sentence left it as an
    LLMError and the job said the general line."""
    before = db.get_run("review")["script_payload"]
    monkeypatch.setattr(llm, "CLAUDE_MONTHLY_BUDGET_USD", 50.0)
    monkeypatch.setattr(llm, "CLAUDE_BUDGET_MODEL", "")
    monkeypatch.setattr(llm, "_month_spend", lambda month: 50.0)
    _checker_raises(monkeypatch, lambda: _raised(llm.model_chain))   # the budget's own raise site
    error = _raised(lambda: editing.edit_copy("review", {"caption": "New wording."}))
    assert str(error) == BUDGET and _shown(error)               # the tip: failure_words(error) == NOT_SAID
    assert db.get_run("review")["script_payload"] == before


def test_edit_text_says_what_was_unavailable_and_never_a_tier_s_own_error(editing, db, monkeypatch):
    """An outage's message carries each tier's error (src/trace_check.py, src/free_llm.py): what was unavailable is
    said in the program's words, and the edit is refused as a failed fact check is, with nothing changed."""
    before = db.get_run("review")["script_payload"]
    _checker_raises(monkeypatch, lambda: llm.ProviderUnavailable(
        "Gemini and Claude were unavailable for the second fact check. Gemini: Gemini error HTTP 500: "
        f"{SERVER_TEXT} Claude: All Claude models failed; last error: upstream connect error",
        providers=("Gemini", "Claude")))
    reply = editing.edit_copy("review", {"caption": "New wording."})
    assert reply == ("❌ Not changed: Gemini and Claude were unavailable, so the new caption could not be "
                     "fact-checked. Try again later.")          # the tip: it raised, and the job said NOT_SAID
    assert db.get_run("review")["script_payload"] == before


def test_edit_text_says_the_missing_signing_key(editing, db, monkeypatch):
    from src import record_signing
    monkeypatch.setattr(record_signing, "is_production", lambda: True)
    monkeypatch.setattr(record_signing, "key_problem", lambda: "FACT_RECORD_KEY is not set in production")
    error = _raised(lambda: editing.edit_copy("review", {"caption": "New wording."}))
    assert str(error).endswith("Set FACT_RECORD_KEY in this environment's .env and restart.") and _shown(error)


# ------------------------------------------------------------------ 3. Post for real (promote_run)
@pytest.fixture
def promoting(db, tmp_path, monkeypatch, checked_stamp):
    """A finished dry run whose fact review a code update made stale, so posting it runs the fact re-check first
    (QF-110): the coordinator's real promote_run, publish_run, _require_release and _recheck_facts. The run is
    the review that was approved (QF-114's own check, which has its own tests, is told so)."""
    from src.telegram_state import initialize, put, review_fingerprint
    from tests.test_qf110_posting_survives_updates import _approved_run, _code_update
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
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.schedule_posts, c.only_promoted = db, False, True
    c._binding_problem = lambda run_id, require_approval=False: None
    return c


def _held(db):
    """Everything a refused Post for real could have changed: the run, its bookings and what was published."""
    run = db.get_run("run_x")
    return (run["status"], run.get("times_published"), db.list_publications("run_x"),
            db.list_scheduled_posts(("pending", "waiting", "blocked", "posting", "posted"), run_id="run_x"))


@pytest.mark.parametrize("state, words", [
    (None, "a run is using the checkers now; checked when it has finished"),
    ({"tries": 6, "why": "evidence check unavailable: QuotaExhausted", "next_at": 0},
     "the checkers gave no verdict 6 times; choose Instantly among its times on Posting to try once more"),
    ({"tries": 1, "why": "evidence check unavailable: QuotaExhausted", "next_at": 4102444800},
     "evidence check unavailable: QuotaExhausted"),
], ids=["a run is being made", "every try used", "waiting for the next try"])
def test_post_for_real_says_why_the_fact_re_check_waits(promoting, db, state, words):
    """main.py _recheck_facts: its three reasons are RuntimeErrors, which left promote_run once, so "Yes, post it" said
    the general line. rc102: promote_run says them itself and never raises, and nothing of the run, its bookings, its
    publications or its mark is touched. What a booking's own slot gets is still the error, with its class."""
    c = promoting
    if state is None:
        db.create_run("run_live", "02_topic")   # one of its own topic stops the post for good (db.made_again, rc93)
        db.update_run("run_live", "producing")
        db.set_setting("active_progress", json.dumps({"run_id": "run_live"}))
    else:
        db.set_setting(c.RECHECK_WAIT_PREFIX + "run_x", json.dumps(state))
    before = _held(db)
    assert c.promote_run("run_x") == f"🚀 Not posted: {words}" and _held(db) == before
    assert not db.get_setting(main.PROMOTED_PREFIX + "run_x")
    error = _raised(lambda: c._require_release(db.get_run("run_x")))
    assert str(error) == words and _shown(error)                # the tip: failure_words(error) == NOT_SAID
    assert type(error) is fe.RecheckUnavailable and type(error).__name__ == "RecheckUnavailable"
    assert isinstance(error, RuntimeError) and not isinstance(error, ValueError)
    assert main._error_words(error) == words   # a held booking's notice: its sentence, no class name (fix round 3, O1)
    assert _held(db) == before and before[0] == "simulated"


def test_post_for_real_says_that_its_own_topic_is_being_made_again(promoting, db):
    """rc93: before the re-check, whose wait would then promise a post that never comes."""
    db.create_run("run_live", "01_topic")
    db.update_run("run_live", "producing")
    before = _held(db)
    said = promoting.promote_run("run_x")
    assert said.startswith("🚀 Not posted: Its topic was made again since (") and _held(db) == before


# ------------------------------------------------------------------ 4. approving an improvement (impok)
def test_approving_an_improvement_says_there_is_no_writable_queue(db, tmp_path, monkeypatch):
    """src/improve.py: the sentence was an OSError, so the approval said the general line."""
    blocker = tmp_path / "a-file"
    blocker.write_bytes(b"not a folder")
    monkeypatch.setattr(improve, "PATCHES_FILE", tmp_path / "prompt_patches.json")
    monkeypatch.setattr(improve, "QUEUE_FILE", blocker / "queue.md")
    monkeypatch.setattr(config, "DATA_DIR", blocker / "data")
    monkeypatch.setattr("src.free_llm.ready", lambda: False)
    topic = db.list_all_topics()[0]["id"]
    for i in range(3):
        db.create_run(f"run_{i}", topic)
        improve.record(db, "release.asset_rights", f"clip {i}", "release", run_id=f"run_{i}")
    proposal = next(p for p in improve.make_proposals(db) if p["status"] == "ready")
    from src.control import make_command_handler
    handler = make_command_handler(db, lambda: None, lambda *a, **k: "")
    error = _raised(lambda: handler("impok", proposal["id"]))
    assert str(error) == "No writable improvement queue (docs/improvements or data/improvements)."
    assert _shown(error) and type(error) is Refusal             # the tip: an OSError, failure_words == NOT_SAID
    assert improve.get_proposal(db, proposal["id"])["status"] == "ready"     # nothing was recorded as queued
