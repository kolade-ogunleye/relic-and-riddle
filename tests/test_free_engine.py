import pytest

from src import fact_sheet, free_llm, gemini, trace_check


@pytest.fixture
def free(monkeypatch):
    monkeypatch.setattr("src.config.SCRIPT_ENGINE", "free")
    monkeypatch.setattr("src.config.GEMINI_FREE_API_KEY", "f" * 30)
    monkeypatch.setattr("src.config.GEMINI_API_KEY", "b" * 30)  # the billed key: must never be used here


def test_free_calls_use_only_the_free_key_and_model_roles(free, monkeypatch):
    seen = []
    monkeypatch.setattr(gemini, "structured", lambda system, prompt, schema, model=None, key=None, **_:
                        seen.append((model, key)) or schema(claims=[]))
    free_llm.structured("s", "p", trace_check.TraceReport, role="writer")
    free_llm.structured("s", "p", trace_check.TraceReport, role="checker")
    assert seen == [("gemini-3.8-flash", "f" * 30), ("gemini-3.7-flash", "f" * 30)]


def test_no_free_key_means_no_call_at_all(monkeypatch):
    monkeypatch.setattr("src.config.SCRIPT_ENGINE", "free")
    monkeypatch.setattr(gemini, "structured", lambda *a, **k: pytest.fail("called without a free key"))
    with pytest.raises(free_llm.FreeQuotaUnavailable):
        free_llm.structured("s", "p", trace_check.TraceReport)


def test_quota_exhausted_stops_and_overload_retries(free, monkeypatch):
    monkeypatch.setattr(free_llm.time, "sleep", lambda s: None)
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise gemini.GeminiError("Gemini is temporarily overloaded (HTTP 503); try again later.")
        return trace_check.TraceReport(claims=[])
    monkeypatch.setattr(gemini, "structured", flaky)
    assert free_llm.structured("s", "p", trace_check.TraceReport).claims == [] and len(calls) == 3
    monkeypatch.setattr(gemini, "structured", lambda *a, **k: (_ for _ in ()).throw(gemini.QuotaExhausted("429")))
    with pytest.raises(free_llm.FreeQuotaUnavailable):
        free_llm.structured("s", "p", trace_check.TraceReport)


def test_free_mode_never_calls_claude_to_check(free, monkeypatch, curated_payload, tmp_path):
    from src import script_engine
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", tmp_path)
    sheet = {"topic_id": "t1", "built_at": "2099-01-01T00:00:00+00:00", "dropped": [], "sources": [],
             "facts": [{"id": "F1", "statement": "x", "kind": "other", "disputed": False, "hedge": "",
                        "evidence": [{"url": "https://en.wikipedia.org/wiki/X", "tier": 2, "quote": "x"}]}]}
    fact_sheet.save(sheet)
    monkeypatch.setattr(trace_check, "check", lambda p, s: (True, 100.0, [], "traced"))
    monkeypatch.setattr(trace_check, "evidence_check", lambda p, s: ("pass", 100.0, [], "evidence ok"))
    eng = script_engine.ScriptEngine()
    monkeypatch.setattr(eng.fact_checker, "verify", lambda *a, **k: pytest.fail("paid first check"))
    monkeypatch.setattr(eng.fact_checker, "second_opinion", lambda *a, **k: pytest.fail("paid second check"))
    passed, out, msg = eng.verify_claims(dict(curated_payload, topic_id="t1", origin="gemini-free", fact_sheet=True))
    assert passed and "evidence ok" in msg
    passed, _, msg = eng.verify_claims(dict(curated_payload, topic_id="none", origin="gemini-free"))
    assert not passed and "fails closed" in msg


def test_openalex_scholarly_evidence_synthesis(monkeypatch):
    from src.free_evidence import fetch_openalex_scholarly_evidence
    class MockWorkResp:
        status_code = 200
        def json(self):
            return {
                "results": [
                    {
                        "title": "Ancient Mechanical Calculator",
                        "doi": "https://doi.org/10.1038/nature05357",
                        "abstract_inverted_index": {
                            "The": [0], "mechanism": [1], "was": [2], "constructed": [3], "in": [4],
                            "ancient": [5], "Greece.": [6], "Scans": [7], "revealed": [8], "thirty": [9],
                            "bronze": [10], "gears.": [11]
                        }
                    }
                ]
            }

    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: MockWorkResp())
    quotes, sources = fetch_openalex_scholarly_evidence("Antikythera mechanism")
    assert len(quotes) >= 1
    assert "https://doi.org/10.1038/nature05357" in quotes[0]["url"]
    assert "gears" in quotes[0]["quote"] or "Greece" in quotes[0]["quote"]
    assert len(sources) == 1
    assert sources[0]["url"] == "https://doi.org/10.1038/nature05357"



# OpenAlex's refusal as it was answered on 24 December 2026, word for word
OPENALEX_REFUSAL = {"error": "Rate limit exceeded", "message": (
    "Anonymous search is temporarily rate-limited while the search cluster is under elevated load. Please retry in "
    "34s, or use a free API key for uninterrupted access: https://openalex.org/rest-api."), "retryAfter": 34}
OPENALEX_WORK = {"title": "The Antikythera mechanism", "doi": "https://doi.org/10.1/a", "type": "article",
                 "primary_location": {"source": {"type": "journal", "display_name": "Nature"}},
                 "abstract_inverted_index": {"The": [0], "Antikythera": [1], "mechanism": [2], "had": [3],
                                             "thirty": [4], "gears.": [5]}}


@pytest.fixture
def openalex(monkeypatch):
    """OpenAlex's stand-in: each question takes the next (status, body, headers); the clock moves only by sleeping."""
    from types import SimpleNamespace

    import requests

    from src import free_evidence
    from datetime import UTC, datetime, timedelta
    state = SimpleNamespace(answers=[], asked=[], slept=[], now=datetime.now(UTC))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state.now

    def get(url, **kwargs):
        state.asked.append(url)
        status, body, headers = state.answers.pop(0)
        return SimpleNamespace(status_code=status, headers=headers, json=lambda: body)

    def sleep(seconds):
        state.slept.append(seconds)
        state.now += timedelta(seconds=seconds)
    monkeypatch.setattr(requests, "get", get)
    state.later = lambda seconds: setattr(state, "now", state.now + timedelta(seconds=seconds))
    monkeypatch.setattr(free_evidence, "time", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(free_evidence, "datetime", Clock)
    monkeypatch.setattr(free_evidence, "_openalex_held_until", None)
    monkeypatch.setattr(free_evidence, "_openalex_waited", False)
    monkeypatch.setattr(free_evidence, "_openalex_store", None)
    monkeypatch.setattr(free_evidence, "_openalex_reader", None)
    return state


@pytest.mark.parametrize("body, headers", [(OPENALEX_REFUSAL, {}), ({}, {"Retry-After": "34"})])
def test_openalex_is_asked_once_more_after_the_wait_it_names(openalex, caplog, body, headers):
    from src.free_evidence import fetch_openalex_scholarly_evidence
    openalex.answers = [(429, body, headers), (200, {"results": [OPENALEX_WORK]}, {})]
    with caplog.at_level("INFO", logger="src.free_evidence"):
        quotes, _ = fetch_openalex_scholarly_evidence("Antikythera mechanism")
    assert [q["tier"] for q in quotes] == [1] and openalex.slept == [35] and len(openalex.asked) == 2
    assert "HTTP 429" in caplog.text and "34 s" in caplog.text


def test_an_openalex_refusal_is_logged_and_its_wait_respected(openalex, caplog):
    from src.free_evidence import fetch_openalex_scholarly_evidence
    openalex.answers = [(429, {}, {"Retry-After": "7200"})]
    with caplog.at_level("WARNING", logger="src.free_evidence"):
        assert fetch_openalex_scholarly_evidence("Antikythera mechanism") == ([], [])
    assert "OpenAlex refused a search (HTTP 429)" in caplog.text and "7200 s" in caplog.text
    openalex.later(7199)                                              # another sheet of this process, inside the wait
    assert fetch_openalex_scholarly_evidence("Roman concrete") == ([], []) and len(openalex.asked) == 1
    openalex.later(2)
    openalex.answers = [(200, {"results": [OPENALEX_WORK]}, {})]
    assert fetch_openalex_scholarly_evidence("Antikythera mechanism")[0] and openalex.slept == []


def test_openalex_refused_twice_or_without_a_wait_rests_and_another_error_is_logged(openalex, caplog):
    from src.free_evidence import fetch_openalex_scholarly_evidence
    openalex.answers = [(429, OPENALEX_REFUSAL, {}), (429, OPENALEX_REFUSAL, {})]
    assert fetch_openalex_scholarly_evidence("a") == ([], []) and len(openalex.asked) == 2   # never a third time
    openalex.later(601)                                               # at least ten minutes' rest (hold_seconds)
    openalex.answers = [(503, {}, {})]
    assert fetch_openalex_scholarly_evidence("b") == ([], []) and len(openalex.asked) == 3   # no wait named: not again
    openalex.later(601)
    openalex.answers = [(500, {}, {})]
    with caplog.at_level("WARNING", logger="src.free_evidence"):
        assert fetch_openalex_scholarly_evidence("c") == ([], [])
    assert "OpenAlex answered HTTP 500" in caplog.text


def test_a_process_waits_for_openalex_once_however_many_sheets_it_builds(openalex):
    """Review of rc92, finding 2: every sheet waited out its own refusal (three sheets: 321 seconds)."""
    from src.free_evidence import fetch_openalex_scholarly_evidence
    refusal, answer = (429, OPENALEX_REFUSAL, {}), (200, {"results": [OPENALEX_WORK]}, {})
    openalex.answers = [refusal, answer, refusal]
    assert fetch_openalex_scholarly_evidence("Antikythera mechanism")[0] and openalex.slept == [35]
    assert fetch_openalex_scholarly_evidence("b") == ([], []) and openalex.slept == [35]      # refused: no second wait
    assert fetch_openalex_scholarly_evidence("c") == ([], []) and len(openalex.asked) == 3    # held: not asked


def test_an_openalex_hold_is_every_processs_and_never_wikimedias(openalex, monkeypatch, tmp_path):
    """Review of rc92, finding 2: the hold was kept in the process that met it; each new process asked again."""
    from src import asset_pipeline, commons, db, free_evidence
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "pipeline.db")
    db.PipelineDatabase(db.DB_PATH)
    asset_pipeline.register_holds()
    openalex.answers = [(429, {}, {"Retry-After": "7200"})]
    assert free_evidence.fetch_openalex_scholarly_evidence("a") == ([], []) and len(openalex.asked) == 1
    monkeypatch.setattr(free_evidence, "_openalex_held_until", None)  # another process: only the store is shared
    assert free_evidence.openalex_held() is not None
    assert free_evidence.fetch_openalex_scholarly_evidence("b") == ([], []) and len(openalex.asked) == 1
    assert commons.wikimedia_held() == [] and asset_pipeline.rate_limit_hold() is None
    openalex.later(7201)
    openalex.answers = [(200, {"results": [OPENALEX_WORK]}, {})]
    assert free_evidence.fetch_openalex_scholarly_evidence("Antikythera mechanism")[0]


def test_other_processes_leave_openalex_alone_while_one_waits(openalex):
    from src import free_evidence
    kept = []
    free_evidence._openalex_store = kept.append
    openalex.answers = [(429, OPENALEX_REFUSAL, {}), (200, {"results": []}, {})]
    free_evidence.openalex_works(free_evidence.OPENALEX_WORKS)
    assert len(kept) == 1 and 34 <= (openalex.now - kept[0]).total_seconds() + 34 <= 36     # its 34 s, before the sleep


def test_interactive_calls_wait_briefly_and_never_bill_on_a_timeout(monkeypatch):
    from src import config, free_llm
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free", raising=False)
    monkeypatch.setattr(free_llm, "enabled", lambda: True)
    monkeypatch.setattr(free_llm, "available", lambda: True)
    seen = []
    def stalled(system, prompt, schema, model=None, key=None, timeout=None):
        seen.append(timeout)
        raise gemini.GeminiError("Gemini request failed: Read timed out.")
    monkeypatch.setattr(gemini, "structured", stalled)
    monkeypatch.setattr(free_llm, "_paid_fallback", lambda *a, **k: pytest.fail("a timeout must not bill"))
    with pytest.raises(Exception):
        free_llm.call("s", "p", object, role="checker", task_class="light", interactive=True)
    assert seen == [free_llm.INTERACTIVE_TIMEOUT]


def test_a_low_effort_vision_call_limits_thinking_and_falls_back_when_refused(monkeypatch):
    # A 10-beat scene plan spent 20,000 output tokens and 2.5 minutes thinking (production 2026-10-24).
    import json as _json
    from types import SimpleNamespace
    from src import config as cfg
    monkeypatch.setattr(cfg, "GEMINI_API_KEY", "paid-key-456")
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        import copy
        bodies.append(copy.deepcopy(json))
        if "thinkingConfig" in json["generationConfig"] and len(bodies) == 1:
            return SimpleNamespace(status_code=400, text='{"error": "Unknown name thinking_config"}', json=lambda: {})
        return SimpleNamespace(status_code=200, text="", json=lambda: {"usageMetadata": {}, "candidates": [{"content": {"parts": [{"text": _json.dumps({"claims": []})}]}}]})
    monkeypatch.setattr(gemini.requests, "post", post)
    out = gemini.structured("s", [{"type": "text", "text": "p"}], trace_check.TraceReport, model="gemini-3.8-flash", key="paid-key-456", thinking="low")
    assert out.claims == [] and len(bodies) == 2
    assert bodies[0]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"} and "thinkingConfig" not in bodies[1]["generationConfig"]
    bodies.clear()
    gemini.structured("s", [{"type": "text", "text": "p"}], trace_check.TraceReport, model="gemini-3.8-flash", key="paid-key-456")
    assert len(bodies) == 1 and "thinkingConfig" not in bodies[0]["generationConfig"]   # no effort given: the default


def test_a_gemini_error_body_that_is_a_list_reads_as_the_error_not_an_attribute_error(monkeypatch):
    # 2026-10-24: the billed key's refusal came as [{"error": {...}}]; data.get raised AttributeError and
    # every run on the fallback died without saying why.
    from types import SimpleNamespace
    body = [{"error": {"code": 400, "message": "the real reason", "status": "INVALID_ARGUMENT"}}]
    monkeypatch.setattr(gemini.requests, "post", lambda *a, **k: SimpleNamespace(status_code=400, ok=False, text="", json=lambda: body))
    with pytest.raises(gemini.GeminiError, match="the real reason"):
        gemini._post({"contents": []}, key="paid-key-456")


def test_a_depleted_prepaid_credit_shuts_the_billed_key_until_a_call_goes_through(db, monkeypatch):
    from types import SimpleNamespace
    from src import config, provider_status
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "free-key-123")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "paid-key-456")
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 10.0)
    monkeypatch.setattr(free_llm, "ALLOW_PAID_FALLBACK", True)
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)
    depleted = [{"error": {"code": 402, "message": "Your prepayment credits are depleted.", "status": "RESOURCE_EXHAUSTED"}}]
    monkeypatch.setattr(gemini.requests, "post", lambda *a, **k: SimpleNamespace(status_code=402, ok=False, text="", json=lambda: depleted))
    with pytest.raises(free_llm.FreeQuotaUnavailable, match="prepaid credit"):   # a wait, like the monthly cap, not a run failure
        free_llm._paid_fallback("s", "p", trace_check.TraceReport, "gemini-3.8-flash", "heavy", "quota used up.")
    assert "AI Studio" in provider_status.capped()["gemini-billed"]["message"]
    monkeypatch.setattr(gemini, "structured", lambda *a, **k: trace_check.TraceReport(claims=[]))   # topped up
    monkeypatch.setattr(gemini, "last_usage", lambda: (10, 2))
    free_llm._paid_fallback("s", "p", trace_check.TraceReport, "gemini-3.8-flash", "heavy", "quota used up.")
    assert "gemini-billed" not in provider_status.capped()                       # topped up: the notice is gone
