"""rc-openai (operator, 2026-12-08): OpenAI as the last model tier, so one provider's outage never stops a run.

Free Gemini, billed Gemini and Claude are tried first (free_llm.call); a call they could not take (a timeout, an outage,
a reached cap) goes to OpenAI when OPENAI_FALLBACK is on with a key, a model and a monthly cap above zero that is not
spent. OpenAI's spend is recorded against its own cap and shown on the dashboard; its key is never logged; the outage
hold (rc-llmfail) comes only when every tier failed. The OpenAI SDK is real (its error classes, its strict-schema
conversion); its client is a stub, so nothing calls a network."""
import json
from types import SimpleNamespace

import httpx2
import openai
import pytest
from pydantic import BaseModel, Field

from src import config, free_llm, gemini, llm, openai_llm, openai_tier


class Out(BaseModel):
    ok: bool
    note: str = Field(default="", max_length=80)


def _usage(tokens_in=1000, tokens_out=500, cached=0):
    return SimpleNamespace(input_tokens=tokens_in, output_tokens=tokens_out, total_tokens=tokens_in + tokens_out,
                           input_tokens_details=SimpleNamespace(cached_tokens=cached, cache_write_tokens=0),
                           output_tokens_details=SimpleNamespace(reasoning_tokens=0))


def _response(text='{"ok": true, "note": ""}', status="completed", usage=None, refusal=None):
    part = (SimpleNamespace(type="refusal", refusal=refusal) if refusal
            else SimpleNamespace(type="output_text", text=text))
    return SimpleNamespace(status=status, error=None, incomplete_details=None, model=config.OPENAI_MODEL,
                           output=[SimpleNamespace(type="message", content=[part])],
                           output_text="" if refusal else text, usage=usage if usage is not None else _usage())


def _sdk_error(status, error=None):
    """The SDK's own error for an HTTP `status` reply whose JSON body is {"error": error}, built as the client builds
    it (openai.OpenAI._make_status_error: the class by status, the "error" object as the body)."""
    request = httpx2.Request("POST", "https://api.openai.invalid/v1/responses")
    body = {"error": error} if error is not None else None
    client = openai.OpenAI(api_key="sk-test-builder", max_retries=0)
    return client._make_status_error(f"Error code: {status} - {body}", body=body,
                                     response=httpx2.Response(status, request=request, json=body))


def _status_error(cls, status, code=None, message=None):
    """An SDK error of `cls` for `status`, built by the SDK (_sdk_error); `code` and `message` go in its body."""
    err = _sdk_error(status, {"message": message, "code": code} if code or message else None)
    assert isinstance(err, cls)
    return err


# The current billing bodies (developers.openai.com/api/docs/guides/error-codes, read 2026-12-08): "inspect error.code";
# "the broader error.type can still be insufficient_quota"
BILLING = {
    "credit_balance_exhausted": ({"type": "insufficient_quota", "code": "credit_balance_exhausted",
                                  "message": "You exceeded your current quota."}, "credit"),
    "project_spend_limit_exceeded": ({"type": "insufficient_quota", "code": "project_spend_limit_exceeded",
                                      "message": "Project spend limit reached."}, "limit"),
    "organization_spend_limit_exceeded": ({"type": "insufficient_quota", "code": "organization_spend_limit_exceeded",
                                           "message": "Organization spend limit reached."}, "limit"),
    "api_key_spend_limit_exceeded": ({"type": "insufficient_quota", "code": "api_key_spend_limit_exceeded",
                                      "message": "API key spend limit reached."}, "limit"),
    "organization_usage_limit_exceeded": ({"code": "organization_usage_limit_exceeded",
                                           "message": "Organization usage limit reached."}, "limit"),
    "type only (legacy)": ({"type": "insufficient_quota", "code": None, "message": "quota"}, "credit"),
    "code insufficient_quota (legacy)": ({"code": "insufficient_quota", "message": "quota"}, "credit"),
}


def _timeout():
    return openai.APITimeoutError(request=httpx2.Request("POST", "https://api.openai.invalid/v1/responses"))


class FakeOpenAI:
    """openai.OpenAI's responses.create: records each request; `fail` is raised, else `answer` (a response)."""

    def __init__(self, fail=None, answer=None):
        self.asked: list[dict] = []
        self.fail, self.answer = fail, answer
        self.responses = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.asked.append(kw)
        if self.fail is not None:
            raise self.fail
        return self.answer(kw) if callable(self.answer) else (self.answer or _response())


@pytest.fixture
def tiers(monkeypatch, tmp_path):
    """The free engine, Claude off, OpenAI on with a $20 cap, nothing spent; a scratch database for OpenAI's spend."""
    from src.db import PipelineDatabase
    db = PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=tmp_path / "bank.json")
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", False)
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", 50.0)
    monkeypatch.setattr(config, "OPENAI_FALLBACK", True)
    monkeypatch.setattr(config, "OPENAI_API_KEY", "sk-test-openai-key-0123456789abcdef")
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.2-astra")
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 20.0)
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", True)
    monkeypatch.setattr(llm, "claude_available", lambda: True)
    monkeypatch.setattr(openai_llm, "_db", lambda: db)
    monkeypatch.setattr("src.provider_status.clear", lambda *a, **k: None)
    noted: list = []
    monkeypatch.setattr("src.provider_status.note_capped", lambda *a, **k: noted.append(a))
    state = SimpleNamespace(db=db, openai=FakeOpenAI(), noted=noted, claude_asked=[])

    def use(gemini_error=None, claude_error=None, openai_fake=None):
        if gemini_error is not None:
            def gemini_fails(*a, **k):
                raise gemini_error
            monkeypatch.setattr(free_llm, "structured", gemini_fails)
        if claude_error is not None:
            def claude_fails(*a, **k):
                state.claude_asked.append(k.get("models"))
                raise claude_error
            monkeypatch.setattr(llm, "structured_call", claude_fails)
        if openai_fake is not None:
            state.openai = openai_fake
        monkeypatch.setattr(openai_llm, "_client", lambda: state.openai)
        return state
    state.use = use
    use()
    return state


GEMINI_FAILURES = {
    "free timeout": free_llm.GeminiUnavailable("Free model gemini-3.8-flash did not answer in time"),
    "free 429, billed 503": free_llm.GeminiQuotaOutage("free 429; the paid fallback also failed: HTTP 503"),
    "billed unavailable": free_llm.PaidFallbackUnavailable("the paid fallback also failed: timed out"),
    "billed cap reached": free_llm.FreeQuotaUnavailable("The paid fallback for heavy tasks has reached its $8.00 cap"),
}
CLAUDE_FAILURES = {
    "overloaded": llm.ProviderUnavailable("All Claude models failed; last error: 529", providers=("Claude",)),
    "timed out": llm.ProviderUnavailable("All Claude models failed; last error: APITimeoutError",
                                         providers=("Claude",)),
    "cap reached": llm.BudgetExceeded("Monthly Claude budget reached ($50.00 of $50.00)."),
    "credit spent": llm.CreditExhausted("Anthropic credit balance is too low"),
}


# ------------------------------------------------------------------------------------------- each failure moves on
@pytest.mark.parametrize("why", list(GEMINI_FAILURES))
def test_each_gemini_failure_moves_to_openai_when_claude_is_not_ready(tiers, why, caplog):
    state = tiers.use(gemini_error=GEMINI_FAILURES[why])
    caplog.set_level("WARNING", logger="src.free_llm")
    assert free_llm.call("s", "p", Out).ok
    assert len(state.openai.asked) == 1 and state.openai.asked[0]["model"] == "gpt-6.2-astra"
    switched = [r.getMessage() for r in caplog.records if "OpenAI (gpt-6.2-astra) takes it" in r.getMessage()]
    assert len(switched) == 1 and switched[0].startswith("Gemini could not take this writer call")


@pytest.mark.parametrize("why", list(CLAUDE_FAILURES))
def test_each_claude_failure_moves_to_openai_after_gemini(tiers, monkeypatch, why):
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"], claude_error=CLAUDE_FAILURES[why])
    assert free_llm.call("s", "p", Out, effort="medium", max_tokens=800).ok
    assert len(state.claude_asked) == 1 and len(state.openai.asked) == 1   # each tier once, never back
    asked = state.openai.asked[0]
    assert asked["reasoning"] == {"effort": "medium"}
    assert asked["max_output_tokens"] == 800 + openai_llm.REASONING_RESERVE_TOKENS


@pytest.mark.parametrize("why", list(CLAUDE_FAILURES))
def test_on_the_claude_engine_openai_stands_behind_claude(tiers, monkeypatch, why):
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude")
    state = tiers.use(claude_error=CLAUDE_FAILURES[why])
    assert free_llm.call("s", "p", Out).ok
    assert len(state.openai.asked) == 1


def test_a_claude_failure_that_is_not_an_outage_or_a_cap_is_not_sent_to_openai(tiers, monkeypatch):
    """A refusal or an unparsable answer is the call's own matter: it fails as before, OpenAI is not asked."""
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"],
                      claude_error=llm.LLMError("Claude declined the request (cyber)."))
    with pytest.raises(llm.LLMError, match="declined"):
        free_llm.call("s", "p", Out)
    assert state.openai.asked == []


def test_real_dispatch_gemini_out_claude_overloaded_openai_answers(tiers, monkeypatch):
    """No stub between the tiers: Gemini's free key 429 and billed key 503 over a fake HTTP post, Claude's 529 over a
    fake Anthropic client (llm.structured_call's real chain), then OpenAI's fake client answers."""
    import anthropic
    import httpx
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "free-key")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "billed-key")
    monkeypatch.setattr(config, "FREE_TIER_HEAVY", True)
    monkeypatch.setattr(config, "GEMINI_SPARE_KEY_PERMITTED", False, raising=False)
    monkeypatch.setattr(free_llm, "_paid_cap", lambda task_class: 80.0)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 0.0)
    monkeypatch.setattr(free_llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "CLAUDE_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(llm, "CLAUDE_FALLBACK_MODELS", ["claude-sonnet-5-5"])
    asked_gemini: list[str] = []

    def post(url, headers=None, json=None, timeout=None):
        key = (headers or {})["x-goog-api-key"]
        asked_gemini.append(key)
        status = 429 if key == "free-key" else 503
        return SimpleNamespace(status_code=status, ok=False, headers={}, text="{}",
                               json=lambda: {"error": {"code": status}})
    monkeypatch.setattr(gemini.requests, "post", post)
    asked_claude: list[str] = []

    def parse(model, output_format, **kw):
        asked_claude.append(model)
        request = httpx.Request("POST", "https://api.anthropic.invalid/v1/messages")
        raise anthropic.OverloadedError("HTTP 529", response=httpx.Response(529, request=request), body=None)
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    monkeypatch.setattr(llm, "_client", lambda: client)
    state = tiers.use()
    with llm.watch_served() as served:
        assert free_llm.call("s", "p", Out).ok
    assert asked_gemini[0] == "free-key" and "billed-key" in asked_gemini
    assert asked_claude and len(state.openai.asked) == 1
    assert served == ["gpt-6.2-astra"]                       # the run's record names the model that answered


# -------------------------------------------------------------------------------------------- never used when off
@pytest.mark.parametrize("setting, value", [("OPENAI_FALLBACK", False), ("OPENAI_API_KEY", ""),
                                            ("OPENAI_API_KEY", "your_openai_key"), ("OPENAI_MODEL", ""),
                                            ("OPENAI_MONTHLY_BUDGET_USD", 0.0)])
def test_openai_is_never_used_when_off_without_a_key_or_with_a_zero_cap(tiers, monkeypatch, setting, value):
    monkeypatch.setattr(config, setting, value)
    built = []
    monkeypatch.setattr(openai_llm, "_client", lambda: built.append(1) or tiers.openai)
    tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    monkeypatch.setattr(openai_llm, "_client", lambda: built.append(1) or tiers.openai)
    with pytest.raises(free_llm.GeminiQuotaOutage):
        free_llm.call("s", "p", Out)
    assert built == [] and not free_llm.openai_fallback_ready()


def test_openai_is_never_used_once_its_cap_is_spent(tiers):
    tiers.db.record_llm_usage("gpt-6.2-astra (OpenAI fallback)", 1, 1, 0, 20.0, task="openai-fallback:heavy")
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    with pytest.raises(free_llm.GeminiQuotaOutage):
        free_llm.call("s", "p", Out)
    assert state.openai.asked == []
    assert state.noted and state.noted[-1][0] == "openai" and "$20.00 monthly cap" in state.noted[-1][1]


def test_openai_is_not_used_inside_free_only_or_an_eval(tiers, monkeypatch):
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"])
    with free_llm.free_only(), pytest.raises(free_llm.GeminiQuotaOutage):
        free_llm.call("s", "p", Out)
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", False)
    with pytest.raises(free_llm.GeminiQuotaOutage):
        free_llm.call("s", "p", Out)
    assert state.openai.asked == []


def test_the_default_settings_leave_the_tier_off():
    """Nothing changes until the operator turns it on: the shipped defaults are off with a 0 cap (read from the
    module source, as the test process's config is the conftest's)."""
    import re
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "src" / "config.py").read_text(encoding="utf-8")
    assert re.search(r'^OPENAI_FALLBACK = os\.getenv\("OPENAI_FALLBACK", "false"\)', source, re.M)
    assert re.search(r'^OPENAI_MONTHLY_BUDGET_USD = float\(os\.getenv\("OPENAI_MONTHLY_BUDGET_USD"\) or 0\)',
                     source, re.M)
    assert re.search(r'^OPENAI_API_KEY = \(os\.getenv\("OPENAI_API_KEY"\) or ""\)', source, re.M)


# ------------------------------------------------------------------------------------------ errors and the request
@pytest.mark.parametrize("error, outage", [
    (_status_error(openai.RateLimitError, 429), True),
    (_status_error(openai.InternalServerError, 500), True),
    (_status_error(openai.InternalServerError, 503), True),
    (_timeout(), True),
    (openai.APIConnectionError(request=httpx2.Request("POST", "https://api.openai.invalid/v1/responses")), True),
    (_status_error(openai.RateLimitError, 429, code="insufficient_quota"), False),
    (_status_error(openai.BadRequestError, 400), False),
    (_status_error(openai.NotFoundError, 404), False),
])
def test_the_sdk_errors_are_said_as_outages_or_not(tiers, error, outage):
    tiers.use(openai_fake=FakeOpenAI(fail=error))
    with pytest.raises(llm.LLMError) as got:
        openai_llm.structured("s", "p", Out)
    assert isinstance(got.value, llm.ProviderUnavailable) is outage
    if outage:
        assert got.value.providers == ("OpenAI",)
    if getattr(error, "code", None) == "insufficient_quota":
        assert isinstance(got.value, llm.CreditExhausted) and tiers.noted[-1][0] == "openai"


def test_the_request_holds_the_answer_to_a_strict_schema_and_sends_images(tiers):
    state = tiers.use()
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}
    with openai_tier.measuring():   # rc104 review: a picture is sent in a measurement only
        openai_llm.structured("the system", [{"type": "text", "text": "Photo 1:"}, image, "Which?"], Out,
                              effort="low", request_timeout=45)
    kw = state.openai.asked[0]
    assert kw["instructions"] == "the system" and kw["timeout"] == 45 and kw["reasoning"] == {"effort": "low"}
    assert kw["input"][0]["content"] == [
        {"type": "input_text", "text": "Photo 1:"},
        {"type": "input_image", "detail": "auto", "image_url": "data:image/jpeg;base64,QUJD"},
        {"type": "input_text", "text": "Which?"}]
    fmt = kw["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["name"] == "Out"
    assert fmt["schema"]["required"] == ["ok", "note"] and fmt["schema"]["additionalProperties"] is False
    assert "default" not in json.dumps(fmt["schema"])


@pytest.mark.parametrize("answer, said", [
    (_response(status="incomplete"), "cut off"),
    (_response(refusal="I can't help with that."), "declined"),
    (_response(text='{"ok": "maybe"}'), "did not validate"),
    (_response(text=""), "no answer"),
])
def test_an_answer_that_is_not_one_is_an_error_not_an_outage(tiers, answer, said):
    tiers.use(openai_fake=FakeOpenAI(answer=answer))
    with pytest.raises(llm.LLMError, match=said) as got:
        openai_llm.structured("s", "p", Out)
    assert not isinstance(got.value, llm.ProviderUnavailable)


# ----------------------------------------------------------------------------------------------------- the key
def test_the_key_is_never_logged(tiers, caplog):
    """A rejected key: the SDK's message echoes it; the pipeline's error does not carry it, is not chained to the SDK
    error, and the masker hides the key in any line that still has it."""
    from src.ops import SecretMasker
    key = config.OPENAI_API_KEY
    rejected = _status_error(openai.AuthenticationError, 401, message=f"Incorrect API key provided: {key}.")
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"], openai_fake=FakeOpenAI(fail=rejected))
    caplog.set_level("DEBUG")
    with pytest.raises(llm.LLMError) as got:
        free_llm.call("s", "p", Out)
    assert "OPENAI_API_KEY was rejected (HTTP 401)" in str(got.value)
    assert key not in str(got.value) and got.value.__cause__ is None and got.value.__suppress_context__
    assert all(key not in r.getMessage() for r in caplog.records)
    assert len(state.openai.asked) == 1
    assert "OPENAI_API_KEY" in SecretMasker.SECRET_NAMES
    assert key not in SecretMasker().mask(f"error: {key}")


# ------------------------------------------------------------------------------------------------- spend recorded
def test_spend_and_the_call_are_recorded_against_openais_own_cap(tiers, monkeypatch, tmp_path):
    from datetime import UTC, datetime

    from src import ops
    monkeypatch.setattr(ops, "_run_dir_for_evidence", tmp_path)
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"],
                      openai_fake=FakeOpenAI(answer=_response(usage=_usage(1000, 500, cached=200))))
    with llm.task("script_writing"):
        assert free_llm.call("s", "p", Out).ok
    month = datetime.now(UTC).strftime("%Y-%m")
    # 800 input at $8, 200 cached at $0.40, 500 output at $40, per million
    expected = round((800 * 8.00 + 200 * 0.40 + 500 * 40.00) / 1e6, 6)
    rows = {r["task"]: r for r in state.db.llm_spend_by_task(month)}
    assert rows["openai-fallback:heavy"]["cost"] == pytest.approx(expected)
    assert openai_llm.month_spend() == pytest.approx(expected)
    assert state.db.llm_spend(month) == pytest.approx(expected)        # the ledger holds it
    assert state.db.claude_cap_spend(month) == 0                         # Claude's cap does not
    line = json.loads((tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert (line["task"], line["model"], line["outcome"], line["tokens_in"], line["tokens_out"]) == (
        "script_writing", "gpt-6.2-astra", "ok", 1000, 500)
    assert line["attempts"][0]["key"] == "openai" and line["attempts"][0]["status"] == "ok"
    assert line["seconds"] >= 0


def test_a_failed_call_is_recorded_with_its_outcome(tiers, monkeypatch, tmp_path):
    from src import ops
    monkeypatch.setattr(ops, "_run_dir_for_evidence", tmp_path)
    tiers.use(openai_fake=FakeOpenAI(fail=_timeout()))
    with pytest.raises(openai_llm.OpenAIUnavailable):
        openai_llm.structured("s", "p", Out)
    line = json.loads((tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert line["outcome"] == "OpenAIUnavailable" and line["attempts"][0]["status"] == "timeout"


def test_an_unknown_model_has_no_price_and_a_listed_one_has_its_own():
    """Until rc104 a model not listed was priced as the dearest listed. The operator's ruling of 2026-12-29: an
    unknown name fails closed with a clear message, never a silent price that may be wrong
    (tests/test_rc104_openai_tier.py has the tier's side of it)."""
    short, long = _usage(100_000, 0), _usage(300_000, 0)     # input under and over LONG_CONTEXT_TOKENS
    for usage in (short, long):
        with pytest.raises(openai_llm.UnknownModel, match="No price is known for the OpenAI model 'gpt-unlisted'"):
            openai_llm.call_cost("gpt-unlisted", usage)
    assert openai_llm.call_cost("gpt-6.2-astra", short) == pytest.approx(0.1 * 8.00)
    assert openai_llm.call_cost("gpt-6.2-astra", long) == pytest.approx(0.3 * 16.00)
    assert openai_llm.call_cost("gpt-6-luna", short) == pytest.approx(0.1 * 0.10)


# ---------------------------------------------------------------------------------------------------- dashboard
class _SpendDB:
    def __init__(self, rows):
        self.rows = rows

    def llm_spend_by_task(self, month):
        return [{"task": t, "calls": 1, "cost": c} for t, c in self.rows.items()]

    def media_spend(self, month, *a, **k):
        return 0.0


def test_the_dashboard_shows_openais_spend_against_its_cap_apart_from_claudes(monkeypatch):
    from src import control
    monkeypatch.setattr(config, "OPENAI_FALLBACK", True)
    monkeypatch.setattr(config, "OPENAI_MONTHLY_BUDGET_USD", 20.0)
    monkeypatch.setattr(control, "CLAUDE_MONTHLY_BUDGET_USD", 50.0)
    db = _SpendDB({"script_writing": 3.0, "openai-fallback:heavy": 1.25, "openai-fallback:light": 0.5})
    lines = control.spend_lines(db)
    assert "OpenAI this month: $1.75 of $20.00" in lines
    assert "Claude this month: $3.00 of $50.00" in lines


def test_the_dashboard_says_nothing_of_openai_while_it_is_off_and_unspent(monkeypatch):
    from src import control
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)
    assert not any("OpenAI" in line for line in control.spend_lines(_SpendDB({"script_writing": 3.0})))


# ------------------------------------------------------------------------------------- the outage hold (rc-llmfail)
def test_the_outage_hold_comes_only_when_every_tier_failed(tiers, monkeypatch):
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"], claude_error=CLAUDE_FAILURES["overloaded"],
              openai_fake=FakeOpenAI(fail=_status_error(openai.InternalServerError, 503)))
    with pytest.raises(llm.ProviderUnavailable) as got:
        free_llm.call("s", "p", Out)
    assert got.value.providers == ("Gemini", "Claude", "OpenAI")
    assert got.value.headline() == "Gemini, Claude and OpenAI were unavailable"
    assert llm.provider_outage(got.value) is got.value


def test_a_capped_tier_counts_as_unable_so_the_rest_out_is_still_an_outage(tiers, monkeypatch):
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"], claude_error=CLAUDE_FAILURES["cap reached"],
              openai_fake=FakeOpenAI(fail=_timeout()))
    with pytest.raises(llm.ProviderUnavailable) as got:
        free_llm.call("s", "p", Out)
    assert got.value.providers == ("Gemini", "Claude", "OpenAI")


def test_no_outage_hold_when_openai_answers_or_an_earlier_tier_failed_otherwise(tiers, monkeypatch):
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"], claude_error=CLAUDE_FAILURES["overloaded"])
    assert free_llm.call("s", "p", Out).ok                     # OpenAI answered: no hold
    tiers.use(gemini_error=llm.LLMError("Free model gemini-3.8-flash failed: HTTP 400"),
              openai_fake=FakeOpenAI(fail=_timeout()))
    with pytest.raises(llm.LLMError) as got:
        free_llm.call("s", "p", Out)
    assert llm.provider_outage(got.value) is None              # Gemini's own failure is not an outage


def test_with_openai_off_the_gemini_and_claude_outage_is_unchanged(tiers, monkeypatch):
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    monkeypatch.setattr(config, "OPENAI_FALLBACK", False)
    tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"], claude_error=CLAUDE_FAILURES["overloaded"])
    with pytest.raises(llm.ProviderUnavailable) as got:
        free_llm.call("s", "p", Out)
    assert got.value.providers == ("Gemini", "Claude")
    assert tiers.openai.asked == []


# ------------------------------------------------------------------------------------- the second check (L-2)
SHEET = {"topic_id": "t1", "built_at": "2099-01-01T00:00:00+00:00", "dropped": [], "sources": [],
         "facts": [{"id": "F1", "statement": "The tunnel is 85 m deep.", "kind": "other", "disputed": False,
                    "hedge": "", "evidence": [{"url": "https://en.wikipedia.org/wiki/X", "tier": 2,
                                               "quote": "The tunnel is 85 m deep."}]}]}
SUPPORTED = json.dumps({"claims": [{"claim": "The tunnel is 85 m deep.", "verdict": "supported", "quote_ids": [1],
                                    "note": "Q1 states it."}]})


def test_the_evidence_check_goes_to_openai_but_never_when_openai_wrote_the_draft(tiers, monkeypatch, curated_payload):
    from src import trace_check
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: True)
    state = tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"],
                      openai_fake=FakeOpenAI(answer=lambda kw: _response(text=SUPPORTED)))
    payload = dict(curated_payload, topic_id="t1", llm_models={"writer": ["claude-sonnet-5-5"]})
    status, _, _, summary = trace_check.evidence_check(payload, SHEET)
    assert len(state.openai.asked) == 1 and "evidence re-check (gpt-6.2-astra)" in summary
    state.openai.asked.clear()
    wrote = dict(payload, llm_models={"writer": ["gpt-6.2-astra"]})
    with pytest.raises(llm.ProviderUnavailable):
        trace_check.evidence_check(wrote, SHEET)
    assert state.openai.asked == []


# ------------------------------------------------------------------------------------------- with rc-failover
def test_a_billed_key_that_times_out_is_not_asked_again_when_openai_stands_behind_it(tiers, monkeypatch):
    """rc-failover: a billed request that timed out is not waited on a second time when a tier stands behind it. With
    Claude off, OpenAI is that tier: the free key once (503), the billed key once (timeout), then OpenAI."""
    import requests
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "free-key")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "billed-key")
    monkeypatch.setattr(config, "FREE_TIER_HEAVY", True)
    monkeypatch.setattr(config, "GEMINI_SPARE_KEY_PERMITTED", False, raising=False)
    monkeypatch.setattr(free_llm, "_paid_cap", lambda task_class: 80.0)
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 0.0)
    slept: list[float] = []
    monkeypatch.setattr(free_llm.time, "sleep", lambda s: slept.append(s))
    asked: list[str] = []

    def post(url, headers=None, json=None, timeout=None):
        key = (headers or {})["x-goog-api-key"]
        asked.append(key)
        if key == "billed-key":
            raise requests.Timeout("read timed out")
        return SimpleNamespace(status_code=503, ok=False, headers={}, text="{}", json=lambda: {"error": {"code": 503}})
    monkeypatch.setattr(gemini.requests, "post", post)
    state = tiers.use()
    assert free_llm.call("s", "p", Out).ok
    assert asked == ["free-key", "billed-key"] and len(state.openai.asked) == 1 and sum(slept) == 0


# ------------------------------------------------------------------------------------------------------ round 2
@pytest.mark.parametrize("case", list(BILLING))
def test_a_billing_refusal_is_a_cap_with_its_notice_never_an_outage(tiers, monkeypatch, tmp_path, case):
    """F1: the current billing 429s carry the cause in error.code (type insufficient_quota): a cap the operator lifts,
    with the dashboard notice; the call's record says "429-billing" (F6), never the rate limit's "429"."""
    from src import ops
    monkeypatch.setattr(ops, "_run_dir_for_evidence", tmp_path)
    body, kind = BILLING[case]
    tiers.use(openai_fake=FakeOpenAI(fail=_sdk_error(429, body)))
    with pytest.raises(llm.CreditExhausted) as got:
        openai_llm.structured("s", "p", Out)
    assert not isinstance(got.value, llm.ProviderUnavailable)
    assert tiers.noted[-1][0] == "openai"
    assert ("add credit" if kind == "credit" else "raise it") in tiers.noted[-1][1]
    line = json.loads((tmp_path / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert line["attempts"][0]["status"] == "429-billing"


def test_a_rate_limit_or_slow_down_429_is_still_an_outage(tiers):
    for body in ({"type": "rate_limit_error", "code": "slow_down", "message": "Slow down"},
                 {"type": "requests", "code": "rate_limit_exceeded", "message": "Rate limit reached for requests"}):
        tiers.use(openai_fake=FakeOpenAI(fail=_sdk_error(429, body)))
        with pytest.raises(openai_llm.OpenAIUnavailable):
            openai_llm.structured("s", "p", Out)


def test_gemini_and_claude_out_and_openai_credit_spent_is_not_an_outage_hold(tiers, monkeypatch):
    """F1's scenario: the run is not held for an "outage" that adding credit would fix."""
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", True)
    tiers.use(gemini_error=GEMINI_FAILURES["free 429, billed 503"], claude_error=CLAUDE_FAILURES["overloaded"],
              openai_fake=FakeOpenAI(fail=_sdk_error(429, BILLING["credit_balance_exhausted"][0])))
    with pytest.raises(llm.CreditExhausted) as got:
        free_llm.call("s", "p", Out)
    assert llm.provider_outage(got.value) is None


def test_a_timed_out_call_counts_its_input_against_the_cap(tiers):
    """F3: no official page says a timed-out request is unbilled, so its input (a high estimate) is counted at the
    input rate."""
    tiers.use(openai_fake=FakeOpenAI(fail=_timeout()))
    system, prompt = "s" * 300, "p" * 2_700
    with pytest.raises(openai_llm.OpenAIUnavailable):
        openai_llm.structured(system, prompt, Out, task_class="light")
    tokens = openai_llm.estimated_input_tokens(system, prompt)
    assert tokens == 1_000                                      # 3,000 characters at 3 a token
    assert openai_llm.month_spend() == pytest.approx(tokens * 8.00 / 1e6)
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}
    assert openai_llm.estimated_input_tokens("", ["abc", image]) == 1 + openai_llm.IMAGE_TOKENS


def test_cache_writes_are_priced_by_their_retention():
    """F5: 30-minute writes at $10, 12-hour writes (and any the reply does not split) at $20 per million (Astra)."""
    def usage(written, ttl_30m):
        return SimpleNamespace(input_tokens=written, output_tokens=0, input_tokens_details=SimpleNamespace(
            cached_tokens=0, cache_write_tokens=written,
            cache_write_tokens_details=SimpleNamespace(ttl_30m_tokens=ttl_30m, ttl_12h_tokens=written - ttl_30m)))
    assert openai_llm.call_cost("gpt-6.2-astra", usage(100_000, 100_000)) == pytest.approx(0.1 * 10.00)
    assert openai_llm.call_cost("gpt-6.2-astra", usage(100_000, 0)) == pytest.approx(0.1 * 20.00)
    assert openai_llm.call_cost("gpt-6.2-astra", _usage(0, 0)) == 0


def test_every_request_asks_openai_not_to_store_it(tiers):
    """F7: the Responses API keeps a response for at least 30 days unless store is false."""
    state = tiers.use()
    openai_llm.structured("s", "p", Out)
    assert state.openai.asked[0]["store"] is False


def test_the_card_names_openai_as_the_writer_never_gemini(monkeypatch):
    """F2: a script OpenAI wrote on the free engine is said as OpenAI's on the card and in the models note."""
    from src import script_engine
    from src.telegram_bot import origin_label
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-6.2-astra")
    models = {"writer": ["gpt-6.2-astra"], "second_check": ["claude-fable-5-1"]}
    assert origin_label("gemini-free", models) == "OpenAI (GPT-6.2 Astra) (standing in while Gemini was unavailable)"
    mixed = origin_label("gemini-free", {"writer": ["gemini-3.8-flash", "gpt-6.2-astra"]})
    assert mixed.startswith("Gemini and OpenAI (GPT-6.2 Astra)")
    assert "Gemini" in origin_label("gemini-free", {"writer": ["gemini-3.8-flash"]})
    assert script_engine.models_note(models) == ("🧠 Models: written by OpenAI (GPT-6.2 Astra); second check by "
                                                 "claude-fable-5-1 (Claude and OpenAI stood in while Gemini was "
                                                 "unavailable)")
    claude_only = {"writer": ["claude-sonnet-5-5"], "second_check": ["claude-fable-5-1"]}
    assert script_engine.models_note(claude_only) == ("🧠 Models: written by claude-sonnet-5-5; second check by "
                                                      "claude-fable-5-1 (Claude stood in while Gemini was unavailable)")
    monkeypatch.setattr(config, "OPENAI_MODEL", "gpt-7-preview")   # a configured model not in the list
    assert origin_label("gemini-free", {"writer": ["gpt-7-preview"]}).startswith("OpenAI (gpt-7-preview)")


def test_a_missing_sdk_keeps_the_tier_off(tiers, monkeypatch, caplog):
    import importlib.util
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "openai" else real(name, *a))
    assert not openai_llm.ready()
    assert any("openai package is not installed" in r.getMessage() for r in caplog.records)
