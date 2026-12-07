"""RC-LLMFAIL round 3 (review round 2, lander rulings N1, L3, L4, L5).

N1 the Claude engine's evidence check: a Gemini outage there is taken by an independent Claude model (as Claude may be
   spent on that engine); only the free engine with no fallback ready stops on the outage (S2).
L3 a Re-render that finds its held run's folder gone ends the hold, so Render works as its answer says.
L4 the outage count starts again only at a stop further on than every earlier stop of the streak; stops taking turns
   between two steps cap; a content failure does not end the count.
L5 a Try again whose run key no longer names a run is refused plainly, never read as a queue position.

Real dispatch: evidence_check over gemini.structured on a fake HTTP post and Claude's structured_call on a fake client,
the coordinator's run_cycle, rerender_reply and the real command handler. Nothing calls a network."""
import pytest

from src import config, llm, notifications
from tests.test_rc_llmfail_2026_12_07 import SHEET, FakeClaude, FakeGemini, Reply, _coordinator, _supported
from tests.test_rc_llmfail_2026_12_07 import outage as outage   # the fixture, used by name
from tests.test_rc_llmfail_round2_2026_12_07 import _handler, _outage_error, _stops, _topic


# ------------------------------------------------------------------------------------------------------------ N1
def test_on_the_claude_engine_a_gemini_outage_in_the_evidence_check_goes_to_claude(outage, monkeypatch):
    from src import free_llm
    from src.script_engine import ScriptEngine
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "claude")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", False)   # a free-engine switch the Claude engine never sets
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")       # the free key refuses: a GeminiQuotaOutage
    claude = FakeClaude(answer=_supported)
    outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(200)]), claude)
    engine = ScriptEngine()
    paid = []
    monkeypatch.setattr(engine.fact_checker, "second_opinion", lambda p: paid.append(p) or ("fail", 0.0, [], "x"))
    payload = {"narration_script": "The tunnel is 85 m deep.", "llm_models": {"writer": ["claude-opus-5-5"]}}
    status, _, _, summary = engine._free_second_check(payload, SHEET)
    assert status == "pass" and claude.asked == ["claude-fable-5-1"]   # the run carries on, checked independently
    assert "evidence re-check (claude-fable-5-1)" in summary and paid == []
    # the free engine with no fallback ready still stops on the outage (S2)
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    claude.asked.clear()
    with pytest.raises(free_llm.GeminiQuotaOutage):
        engine._free_second_check(payload, SHEET)
    assert claude.asked == [] and paid == []


# ------------------------------------------------------------------------------------------------------------ L3
def test_a_rerender_that_finds_the_held_runs_files_gone_lets_render_start_the_topic(db, tmp_path, monkeypatch):
    import shutil

    import main
    from src.control import make_command_handler
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error, late=True, tmp_path=tmp_path))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_gone")
    assert db.outage_hold("01_topic") == "run_gone"
    shutil.rmtree(tmp_path / "run_gone")   # its folder deleted by hand
    started, launched = [], []
    h = make_command_handler(db, lambda: None,
                             lambda content_format="reel", extra=None: started.append(extra) or "🎬 Starting",
                             run_actions={"rerender": lambda r: main.rerender_reply(coord, r, launched.append)})
    reply = h("rerender", db.run_key("run_gone"))
    assert "Render the topic again instead" in reply and getattr(reply, "done", None) is False and launched == []
    assert db.outage_hold("01_topic") is None
    h("qrender", "#1")
    assert started == [["--topic-id", "01_topic"]]


# ------------------------------------------------------------------------------------------------------------ L4
def test_outage_stops_taking_turns_between_steps_cap_and_only_a_success_ends_the_count(db, tmp_path, monkeypatch):
    def caps(topic, steps):
        return [notifications.count_outage_stop(db, topic, f"r_{topic}_{i}", s) for i, s in enumerate(steps)]
    assert caps("t_alt", [2, 1, 2]) == [False, False, True]                # alternating: capped at the third
    assert caps("t_alt2", [1, 2, 1, 2]) == [False, False, False, True]     # the 2nd got further: it starts again
    assert caps("t_none", [None, None, None]) == [False, False, True]      # no progress card
    assert caps("t_down", [3, 2, 1]) == [False, False, True]
    assert caps("t_up", [1, 2, 3, 3, 3]) == [False, False, False, False, True]
    # a content failure between outage stops is not progress: the third stop still caps
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error))
    for n in (1, 2):
        with pytest.raises(llm.ProviderUnavailable):
            coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id=f"run_l4_{n}")
    monkeypatch.setattr(coord, "_produce_and_publish", _stops(RuntimeError("Video check failed")))
    with pytest.raises(RuntimeError):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_l4_content")
    monkeypatch.setattr(coord, "_produce_and_publish", _stops(_outage_error))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_l4_3")
    assert notifications.outage_capped(db, "run_l4_3") and _topic(db, "01_topic")["status"] == "failed"


# ------------------------------------------------------------------------------------------------------------ L5
def test_a_try_again_whose_run_is_gone_is_refused_never_read_as_a_queue_position(db):
    started = []
    reply, _ = _handler(db, started)("qretry", "2")   # no run has key 2; topic 2 is second in the queue
    assert started == [] and "that run is gone; open the Queue" in reply and getattr(reply, "done", None) is False
