"""rc-failover (operator ruling 2026-12-08; dev Nazca run: one writer call waited 301 s + 13 s + 301 s on the free
model before the billed key answered, and small free calls took 90-210 s while the free tier answered 503).

- The first timeout or 503 on the free tier moves the call to the capped billed key when that key can take it.
- A heavy text request on the free key is given up after FREE_HEAVY_REQUEST_TIMEOUT (the p95 of successful free heavy
  requests plus a margin); the billed key keeps its own limit.
- A billed key that times out once gives the call to Claude when Claude is ready; no tier is asked again in a call.
- After a free timeout or 503 the run's next calls on that model skip the free key for FREE_SLOW_COOLDOWN_SECONDS.
- Spend caps hold: with the billed cap spent, the free key keeps its retries and is not skipped.

Offline: gemini.structured is a scripted stub, Claude's structured_call a stub, time simulated. No network."""
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from src import config, free_llm, gemini, llm
from src.ops import RunLog

FREE, BILLED, SPARE = "f" * 30, "b" * 30, "s" * 30
OVERLOADED = "Gemini is temporarily overloaded (HTTP 503); try again later."


class Draft(BaseModel):
    narration: str


class Clock:
    def __init__(self):
        self.now, self.sleeps = 1000.0, []

    def perf_counter(self):
        return self.now

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def tiers(monkeypatch, tmp_path):
    """A free engine with the billed key behind it (heavy cap USD 80, light USD 20, nothing spent); `tiers.free` and
    `tiers.billed` are queues of (outcome, seconds); every request is noted in `tiers.seen` as (key, timeout kw)."""
    from src.db import PipelineDatabase
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", FREE)
    monkeypatch.setattr(config, "GEMINI_API_KEY", BILLED)
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY_SPARE", "")
    monkeypatch.setattr(config, "FREE_TIER_HEAVY", True)
    monkeypatch.setattr(config, "FREE_LIGHT_MODEL", "")
    monkeypatch.setattr(config, "GROQ_LIGHT_FALLBACK", False)
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 80.0)
    monkeypatch.setattr(config, "PAID_FALLBACK_LIGHT_MONTHLY_USD", 20.0)
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: False)
    db = PipelineDatabase(db_path=tmp_path / "t.db", topic_bank_file=tmp_path / "none.json")
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)
    clock = Clock()
    monkeypatch.setattr(free_llm, "time", SimpleNamespace(perf_counter=clock.perf_counter, monotonic=clock.monotonic,
                                                          sleep=clock.sleep))
    state = SimpleNamespace(free=[], billed=[], spare=[], seen=[], clock=clock, db=db)

    def stub(system, prompt, schema, model=None, key=None, **kw):
        name = {BILLED: "billed", SPARE: "spare"}.get(key, "free")
        state.seen.append((name, kw.get("timeout")))
        queue = state.billed if name == "billed" else state.spare if name == "spare" else state.free
        outcome, seconds = queue.pop(0) if queue else ("ok", 30.0)
        clock.now += seconds
        if outcome == "503":
            raise gemini.GeminiError(OVERLOADED)
        if outcome == "500":
            raise gemini.GeminiError("Gemini request failed (HTTP 500): internal error for this request")
        if outcome == "dropped":
            raise gemini.ConnectionDropped("Gemini request failed: Connection aborted.")
        if outcome == "timeout":
            raise gemini.RequestTimedOut("Gemini request failed: Read timed out.")
        gemini._set_usage(1000, 100)
        return Draft(narration=name)
    monkeypatch.setattr(gemini, "structured", stub)
    state.keys = lambda: [k for k, _ in state.seen]
    return state


def _billed_rows(db, task_class="heavy"):
    with db._conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM llm_usage WHERE task = ?",
                            (f"paid-fallback:{task_class}",)).fetchone()[0]


def test_the_first_free_timeout_moves_a_heavy_call_to_the_billed_key(tiers, tmp_path):
    tiers.free = [("timeout", 270.0)]
    sink = RunLog(tmp_path / "run_x").start()
    try:
        assert free_llm.structured("s", "write", Draft).narration == "billed"
    finally:
        sink.stop()
    # the free request had the evidence-based limit; the billed one its own default (no timeout keyword)
    assert tiers.seen == [("free", free_llm.FREE_HEAVY_REQUEST_TIMEOUT), ("billed", None)]
    assert tiers.clock.sleeps == []                       # no backoff wait before the billed key
    assert _billed_rows(tiers.db) == 1                    # the billed call is priced against the heavy cap
    row = json.loads((tmp_path / "run_x" / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert row["outcome"] == "ok" and row["model"] == config.FREE_WRITER_MODEL
    assert [(a["key"], a["status"]) for a in row["attempts"]] == [("free", "timeout"), ("billed", "ok")]


def test_the_first_503_moves_the_call_to_the_billed_key_without_a_wait(tiers):
    tiers.free = [("503", 1.8)]
    assert free_llm.structured("s", "write", Draft).narration == "billed"
    assert tiers.keys() == ["free", "billed"] and tiers.clock.sleeps == []


@pytest.mark.parametrize("outcome", ["timeout", "503"])
def test_light_calls_move_on_at_the_first_failure_too(tiers, outcome):
    # 7 of 8 light free retries after a 503 or a timeout failed again in the dev runs; the billed key took 5-9 s
    tiers.free = [(outcome, 45.0)]
    out = free_llm.structured("s", [{"type": "text", "text": "photo"}], Draft, role="checker", task_class="light",
                              request_timeout=45)
    assert out.narration == "billed" and tiers.seen == [("free", 45), ("billed", 45)]   # the caller's limit kept
    assert _billed_rows(tiers.db, "light") == 1


def test_the_free_heavy_limit_is_for_heavy_text_on_the_free_key_only(tiers):
    free_llm.structured("s", "text", Draft, task_class="light")
    free_llm.structured("s", [{"type": "text", "text": "photo"}], Draft)            # vision keeps its own limit
    free_llm.structured("s", "text", Draft, request_timeout=60)                    # a caller's limit wins
    assert tiers.seen == [("free", None), ("free", None), ("free", 60)]
    assert 240 <= free_llm.FREE_HEAVY_REQUEST_TIMEOUT < 300


def test_a_billed_timeout_goes_to_claude_when_it_is_ready_and_no_tier_is_asked_twice(tiers, monkeypatch):
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    asked = []
    monkeypatch.setattr(llm, "structured_call", lambda system, prompt, schema, **kw: asked.append(kw) or Draft(
        narration="claude"))
    tiers.free, tiers.billed = [("timeout", 270.0)], [("timeout", 300.0), ("ok", 40.0)]
    assert free_llm.call("s", "write", Draft, effort="high").narration == "claude"
    assert tiers.keys() == ["free", "billed"] and len(asked) == 1 and tiers.clock.sleeps == []


def test_a_call_that_starts_on_the_billed_key_goes_to_claude_after_its_first_timeout(tiers, monkeypatch):
    monkeypatch.setattr(config, "FREE_TIER_HEAVY", False)                            # heavy calls start billed
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    monkeypatch.setattr(llm, "structured_call", lambda *a, **k: Draft(narration="claude"))
    tiers.billed = [("timeout", 300.0), ("ok", 40.0)]
    assert free_llm.call("s", "write", Draft).narration == "claude"
    assert tiers.keys() == ["billed"] and tiers.clock.sleeps == []


def test_a_billed_503_goes_to_claude_at_once_too(tiers, monkeypatch):
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    monkeypatch.setattr(llm, "structured_call", lambda *a, **k: Draft(narration="claude"))
    tiers.free, tiers.billed = [("503", 2.0)], [("503", 3.0)]
    assert free_llm.call("s", "write", Draft).narration == "claude"
    assert tiers.keys() == ["free", "billed"] and tiers.clock.sleeps == []


def test_when_claude_fails_too_no_gemini_tier_is_asked_again(tiers, monkeypatch):
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)

    def down(*a, **k):
        raise llm.ProviderUnavailable("Claude overloaded", providers=("Claude",))
    monkeypatch.setattr(llm, "structured_call", down)
    tiers.free, tiers.billed = [("timeout", 270.0), ("ok", 100.0)], [("timeout", 300.0), ("ok", 40.0)]
    with pytest.raises(llm.ProviderUnavailable):
        free_llm.call("s", "write", Draft)
    assert tiers.keys() == ["free", "billed"]


def test_without_claude_the_billed_key_keeps_its_second_try_and_the_free_key_is_not_asked_again(tiers):
    tiers.free, tiers.billed = [("timeout", 270.0)], [("timeout", 300.0), ("ok", 40.0)]
    assert free_llm.structured("s", "write", Draft).narration == "billed"
    assert tiers.keys() == ["free", "billed", "billed"]


def test_after_a_free_failure_the_run_skips_the_free_model_for_the_cooldown(tiers):
    tiers.free = [("timeout", 270.0)]
    free_llm.structured("s", "write", Draft)
    assert free_llm.free_slow(config.FREE_WRITER_MODEL)
    tiers.seen.clear()
    free_llm.structured("s", "write again", Draft)                                   # heavy: straight to billed
    free_llm.structured("s", "music mood", Draft, task_class="light")               # light, same model: billed
    free_llm.structured("s", "check", Draft, role="checker")                        # another model: free
    assert tiers.keys() == ["billed", "billed", "free"]
    tiers.seen.clear()
    tiers.clock.now += free_llm.FREE_SLOW_COOLDOWN_SECONDS + 1
    free_llm.structured("s", "write later", Draft)                                   # the window is over
    assert tiers.keys() == ["free"] and not free_llm.free_slow(config.FREE_WRITER_MODEL)


def test_a_503_starts_the_cooldown_and_an_operator_call_still_asks_the_free_key(tiers):
    tiers.free = [("503", 2.0)]
    free_llm.structured("s", "write", Draft)
    assert free_llm.free_slow(config.FREE_WRITER_MODEL)
    tiers.seen.clear()
    out = free_llm.structured("s", "ask", Draft, attempts=2, timeout=free_llm.INTERACTIVE_TIMEOUT)
    assert out.narration == "free" and tiers.keys() == ["free"]


def test_an_operator_call_timing_out_never_bills_and_starts_no_cooldown(tiers):
    tiers.free = [("timeout", 45.0), ("timeout", 45.0)]
    with pytest.raises(free_llm.LLMError, match="timed out"):
        free_llm.structured("s", "ask", Draft, attempts=2, timeout=free_llm.INTERACTIVE_TIMEOUT)
    assert tiers.keys() == ["free", "free"] and not free_llm.free_slow(config.FREE_WRITER_MODEL)


def test_with_the_billed_cap_spent_the_free_key_keeps_its_retries_and_is_not_skipped(tiers, monkeypatch):
    monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 80.0)          # this month's heavy cap is spent
    tiers.free = [("timeout", 270.0), ("ok", 120.0)]
    assert free_llm.structured("s", "write", Draft).narration == "free"
    assert tiers.keys() == ["free", "free"] and _billed_rows(tiers.db) == 0
    tiers.free = [("503", 2.0), ("ok", 120.0)]
    tiers.seen.clear()
    assert free_llm.structured("s", "write", Draft).narration == "free"           # cooling, but nothing to skip to
    assert tiers.keys() == ["free", "free"] and _billed_rows(tiers.db) == 0
    assert not free_llm.free_slow(config.FREE_WRITER_MODEL)                         # it answered: the skip is over


def test_with_no_billed_cap_at_all_nothing_is_billed(tiers, monkeypatch):
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 0.0)
    tiers.free = [("503", 2.0), ("ok", 100.0)]
    assert free_llm.structured("s", "write", Draft).narration == "free"
    tiers.free = [("ok", 100.0)]
    assert free_llm.structured("s", "write", Draft).narration == "free"
    assert "billed" not in tiers.keys()


# Round 2 (review F1, F2, F3, F5)

def test_a_direct_caller_without_a_claude_path_keeps_the_billed_second_try(tiers, monkeypatch):
    # still_vision, picture_coverage and image_quarantine call structured() and have no Claude path: Claude being
    # ready must not take the billed key's second try away from them (both billed timeouts in the dev records were
    # answered by it)
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    tiers.free, tiers.billed = [("timeout", 45.0)], [("timeout", 45.0), ("ok", 13.0)]
    out = free_llm.structured("s", [{"type": "text", "text": "photo"}], Draft, role="checker", task_class="light",
                              request_timeout=45)
    assert out.narration == "billed" and tiers.keys() == ["free", "billed", "billed"]
    tiers.seen.clear()
    tiers.clock.now += free_llm.FREE_SLOW_COOLDOWN_SECONDS + 1
    tiers.free, tiers.billed = [("503", 2.0)], [("503", 3.0), ("ok", 6.0)]       # the L-1 billed 503 case too
    out = free_llm.structured("s", [{"type": "text", "text": "photo"}], Draft, role="checker", task_class="light")
    assert out.narration == "billed" and tiers.keys() == ["free", "billed", "billed"]


def test_inside_claude_behind_the_billed_key_is_not_asked_twice(tiers, monkeypatch):
    monkeypatch.setattr(free_llm, "claude_fallback_ready", lambda: True)
    tiers.free, tiers.billed = [("timeout", 270.0)], [("timeout", 300.0), ("ok", 40.0)]
    with pytest.raises(free_llm.PaidFallbackUnavailable), free_llm.claude_behind():
        free_llm.structured("s", "write", Draft)
    assert tiers.keys() == ["free", "billed"]
    assert free_llm._claude_behind.get() is False                                  # reset on the way out


def test_an_operator_call_that_reaches_the_billed_key_keeps_the_operator_limit(tiers):
    tiers.free = [("503", 2.0)]
    out = free_llm.structured("s", "ask", Draft, attempts=2, timeout=free_llm.INTERACTIVE_TIMEOUT)
    assert out.narration == "billed"
    assert tiers.seen == [("free", free_llm.INTERACTIVE_TIMEOUT), ("billed", free_llm.INTERACTIVE_TIMEOUT)]
    assert not free_llm.free_slow(config.FREE_WRITER_MODEL)            # an operator call's 503 starts no skip


@pytest.mark.parametrize("why", ["cap spent", "no cap", "free only"])
def test_without_a_billed_key_to_take_over_the_free_key_keeps_its_own_limit(tiers, monkeypatch, why):
    if why == "cap spent":
        monkeypatch.setattr(free_llm, "_paid_spend", lambda task_class: 80.0)
    elif why == "no cap":
        monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 0.0)
    if why == "free only":
        with free_llm.free_only():
            free_llm.structured("s", "write", Draft)
    else:
        free_llm.structured("s", "write", Draft)
    assert tiers.seen == [("free", None)]                                   # Gemini's own default, not 270 s


def test_a_request_specific_500_or_a_dropped_connection_starts_no_skip(tiers):
    tiers.free = [("500", 1.0)]
    free_llm.structured("s", "write", Draft)                                # it moves on, as any 5xx did
    assert tiers.keys() == ["free", "billed"] and not free_llm.free_slow(config.FREE_WRITER_MODEL)
    tiers.free = [("dropped", 1.0), ("ok", 100.0)]
    assert free_llm.structured("s", "write", Draft).narration == "free"
    assert not free_llm.free_slow(config.FREE_WRITER_MODEL)


def test_a_permitted_spare_key_is_asked_first_while_the_free_key_is_skipped(tiers, monkeypatch):
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY_SPARE", SPARE)
    monkeypatch.setattr(config, "GEMINI_SPARE_KEY_PERMITTED", True)
    tiers.free = [("timeout", 270.0)]
    tiers.spare = [("ok", 60.0)]
    assert free_llm.structured("s", "write", Draft).narration == "billed"   # a timeout goes to billed, as before
    tiers.seen.clear()
    assert free_llm.structured("s", "write again", Draft).narration == "spare"
    assert tiers.keys() == ["spare"]


def test_a_skipped_free_key_is_in_the_run_record(tiers, tmp_path):
    tiers.free = [("503", 2.0)]
    sink = RunLog(tmp_path / "run_x").start()
    try:
        free_llm.structured("s", "write", Draft)
        free_llm.structured("s", "write again", Draft)
    finally:
        sink.stop()
    rows = [json.loads(ln) for ln in (tmp_path / "run_x" / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(a["key"], a["status"]) for a in rows[1]["attempts"]] == [("free", "skipped"), ("billed", "ok")]
    assert rows[1]["outcome"] == "ok" and rows[1]["model"] == config.FREE_WRITER_MODEL
