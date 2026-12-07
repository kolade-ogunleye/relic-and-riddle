"""RC-LLMFAIL round 2 (independent review 2026-12-07, lander rulings M1-M4, S1-S5, Q4, Q6).

M1 an outage records its topic 'queued', never 'published', and never counts a publish.
M2 a run's outage record is cleared when it (re)starts and on any failure that is not an outage.
M3 a topic is never made twice: a late outage holds its topic for Try again (Re-render) on that run; a Try again or a
   resume of a run whose topic was made again since is refused and its item closed; an early outage leaves the topic
   queued as before.
M4 three outage stops in a row on one topic set it aside, with the reason.
S1 IndependentCheckUnavailable is a settings matter, never an outage; the web second opinion uses the wider pool.
S2 a Gemini outage in the evidence check is an outage at once, never "unavailable".
S3 a re-post racing a run's ending never leaves a live panel (with Cancel) for a run that has ended.
S4 an outage item closes once its topic is made again by a newer run.
S5 a continuation's second failure is classified like the first (a 529 is an outage, not a raw SDK error).
Q4 the paid web second opinion is never asked on the free engine unless its capped Claude fallback is ready.

Real dispatch: the coordinator's run_cycle / resume_run with their real failure handling, ranked_topics, the real
command handler and bot, gemini.structured over a fake HTTP post. Nothing calls a network."""
import json

import anthropic
import pytest

from src import config, llm, notifications
from tests.test_rc_llmfail_2026_12_07 import FakeGemini, Reply, _claude_error, _coordinator, _panel
from tests.test_rc_llmfail_2026_12_07 import outage as outage   # the fixture, used by name


def _outage_error():
    return llm.ProviderUnavailable("Gemini overloaded (HTTP 503)", providers=("Gemini",))


def _late(tmp_path, run_id):
    """The run's script passed the fact check (resume_points): its work is worth keeping."""
    folder = tmp_path / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "verified_script.json").write_text("{}", encoding="utf-8")
    (folder / "checkpoints.json").write_text(json.dumps({"script": {}}), encoding="utf-8")


def _open(db, run_id) -> bool:
    return any(i["dedupe_key"] == f"fail:{run_id}" for i in notifications.open_items(db))


def _item(db, run_id) -> dict:
    found = [i for i in notifications.open_items(db) if i["dedupe_key"] == f"fail:{run_id}"]
    assert found, f"no open item for {run_id}"
    return found[0]


def _topic(db, topic_id) -> dict:
    topic = db.get_topic_by_id(topic_id)
    assert topic is not None
    return topic


def _stops(error, late=False, tmp_path=None):
    def produce(topic, run_id, *a, **k):
        if late:
            _late(tmp_path, run_id)
        if isinstance(error, BaseException):
            raise error
        raise error()
    return produce


def _handler(db, started):
    from src.control import make_command_handler
    return make_command_handler(db, lambda: None,
                                lambda content_format="reel", extra=None: started.append(extra) or "🎬 Starting")


# ------------------------------------------------------------------------------------------------------------ M1
def test_an_outage_keeps_a_topic_published_before_queued_and_counts_no_publish(db, tmp_path, monkeypatch):
    with db._conn() as conn:   # published once, then put back in the queue (requeue keeps the count)
        conn.execute("UPDATE topics SET status = 'queued', times_published = 1 WHERE id = '01_topic'")
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_m1")
    topic = db.get_topic_by_id("01_topic")
    assert (topic["status"], topic["times_published"]) == ("queued", 1)
    assert "01_topic" in [t["id"] for t in db.ranked_topics()]
    assert "stays in the queue" in _item(db, "run_m1")["body"]


# ------------------------------------------------------------------------------------------------------------ M2
def test_a_content_failure_after_a_late_outage_and_try_again_is_said_as_a_content_failure(db, tmp_path, monkeypatch):
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error, late=True, tmp_path=tmp_path))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_m2")
    item = _item(db, "run_m2")
    assert item["actions"][0] == {"text": "🔁 Try again", "callback_data": f"rerender:{db.run_key('run_m2')}"}
    assert coord.rerender_refusal("run_m2") is None
    # 🔁 Try again resumes the run; this time a content check fails it
    monkeypatch.setattr(coord, "_produce_and_publish", _stops(RuntimeError("Video check failed: 3 black frames")))
    with pytest.raises(RuntimeError):
        coord.resume_run("run_m2", dry_run=True)
    assert notifications.outage_of(db, "run_m2") == ""
    assert _topic(db, "01_topic")["status"] == "failed"
    item = _item(db, "run_m2")
    text = notifications.plain(item["title"] + " " + item["body"])
    assert "provider outage" not in text and "unavailable" not in text and "stays in the queue" not in text
    assert "set aside" in text
    assert "🔁 Try again" not in [a["text"] for a in item["actions"]]
    assert [a["text"] for a in notifications.failure_actions(db, "run_m2")] == ["Re-render", "Details"]
    # the bot's ending reads the same record: the card and item say the content failure
    from tests.test_rc_llmfail_2026_12_07 import _bot
    bot, fake = _bot(db, monkeypatch)
    db.update_run("run_m2", "producing")
    mid = bot.send_progress_card("run_m2", "Topic 1")
    assert mid is not None
    db.update_run("run_m2", "failed", error="RuntimeError: Video check failed: 3 black frames")
    bot.finish_progress_card(mid, "Topic 1", "run_m2", success=False, error="Video check failed: 3 black frames")
    item = _item(db, "run_m2")
    assert "provider outage" not in item["body"] and [a["text"] for a in item["actions"]][0] == "Re-render"
    assert _panel(db, fake, "run_m2")[1].endswith("Video check failed: 3 black frames · see Notifications")


# ------------------------------------------------------------------------------------------------------------ M3
def _picks(coord, monkeypatch):
    """The production daily slot's selection (run_cycle with no topic named: ranked_topics, then the first topic
    with a usable photo pool); returns the topics its runs were made of."""
    import src.asset_pipeline as assets
    import src.topic_engine as topics
    made = []
    monkeypatch.setattr(assets, "first_ready", lambda ranked, skipped=None: ranked[0] if ranked else None)
    monkeypatch.setattr(topics, "demote_thin", lambda ranked: (ranked, []))

    def produce(topic, run_id, *a, **k):
        made.append(topic["id"])
        return {"status": "simulated", "run_id": run_id, "topic_id": topic["id"]}
    monkeypatch.setattr(coord, "_produce_and_publish", produce)
    return made


def test_a_late_outage_holds_its_topic_for_try_again_and_an_early_one_leaves_it_queued(db, tmp_path, monkeypatch):
    db.bump_topic("01_topic")   # first in the queue: the slot would pick it
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error, late=True, tmp_path=tmp_path))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_late")
    assert _topic(db, "01_topic")["status"] == "queued"
    # (a) the production daily slot's selection does not pick it, though it is queued and first
    assert "01_topic" not in [t["id"] for t in db.ranked_topics()]
    assert db.outage_hold("01_topic") == "run_late"
    body = notifications.plain(_item(db, "run_late")["body"])
    assert "The topic waits for this run: it is not made again meanwhile" in body
    # a typed Render does not make it; the Queue says it waits
    started = []
    reply, _ = _handler(db, started)("qrender", "#1")
    assert started == [] and "Try again" in reply and "waits for its run a provider outage stopped" in reply
    from src.control import make_command_handler
    shown = make_command_handler(db, lambda: None, lambda **k: "")("queue", "")
    assert "Waits for 🔁 Try again on its stopped run" in (shown[0] if isinstance(shown, tuple) else shown)
    # (a) nor does a run of the daily slot (run_cycle with no topic named)
    made = _picks(coord, monkeypatch)
    coord.run_cycle(None, auto_approve=False, dry_run=True, run_id="run_slot")
    assert made and made[0] != "01_topic"
    # Try again (Re-render) is the way back: once the run is resumed the hold ends
    monkeypatch.setattr(coord, "_produce_and_publish", lambda topic, run_id, *a, **k: {"status": "simulated"})
    coord.resume_run("run_late", dry_run=True)
    assert db.outage_hold("01_topic") is None
    # (c) an early outage (nothing kept) leaves its topic queued, picked by the next slot as before
    db.bump_topic("02_topic")
    monkeypatch.setattr(coord, "_produce_and_publish", _stops(_outage_error))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("02_topic", auto_approve=False, dry_run=True, run_id="run_early")
    assert _topic(db, "02_topic")["status"] == "queued" and db.outage_hold("02_topic") is None
    assert "Try again starts the topic again" in _item(db, "run_early")["body"]
    made = _picks(coord, monkeypatch)
    coord.run_cycle(None, auto_approve=False, dry_run=True, run_id="run_slot2")
    assert made == ["02_topic"]


def test_try_again_and_resume_are_refused_once_the_topic_was_made_again_and_the_item_closes(
        db, tmp_path, monkeypatch):
    import main
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_old")
    tap = _item(db, "run_old")["actions"][0]["callback_data"]
    assert tap == f"qretry:{db.run_key('run_old')}"
    db.create_run("run_new", "01_topic")   # the topic made again meanwhile (a Render, a slot)
    started = []
    reply, _ = _handler(db, started)(*tap.split(":", 1))
    assert started == [] and getattr(reply, "done", None) is True
    assert "made again since" in reply and not _open(db, "run_old")
    # a late outage's Try again (Re-render) and a typed resume are refused the same way
    monkeypatch.setattr(coord, "_produce_and_publish", _stops(_outage_error, late=True, tmp_path=tmp_path))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("02_topic", auto_approve=False, dry_run=True, run_id="run_late_old")
    db.create_run("run_late_new", "02_topic")
    launched = []
    out = main.rerender_reply(coord, "run_late_old", lambda extra: launched.append(extra))
    assert launched == [] and out.done is True and "made again since" in out
    with pytest.raises(ValueError, match="made again since"):
        coord.resume_run("run_late_old", dry_run=True)
    assert (db.get_run("run_late_old") or {}).get("status") == "failed"   # never resumed


# ------------------------------------------------------------------------------------------------------------ S4
def test_an_outage_item_closes_when_its_topic_is_made_again_by_a_newer_run(db, tmp_path, monkeypatch):
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error))
    with pytest.raises(llm.ProviderUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_s4a")
    assert _open(db, "run_s4a")
    monkeypatch.setattr(coord, "_produce_and_publish", lambda topic, run_id, *a, **k: {"status": "simulated"})
    coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_s4b")
    assert not _open(db, "run_s4a")


# ------------------------------------------------------------------------------------------------------------ M4
def test_three_outage_stops_in_a_row_set_the_topic_aside_and_a_success_resets_the_count(db, tmp_path, monkeypatch):
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(_outage_error))
    n = iter(range(100))

    def stop():
        run_id = f"run_m4_{next(n)}"
        with pytest.raises(llm.ProviderUnavailable):
            coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id=run_id)
        return run_id
    stop()
    stop()
    monkeypatch.setattr(coord, "_produce_and_publish", lambda topic, run_id, *a, **k: {"status": "simulated"})
    coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_m4_ok")   # a success ends the count
    monkeypatch.setattr(coord, "_produce_and_publish", _stops(_outage_error))
    stop()
    stop()
    assert _topic(db, "01_topic")["status"] == "queued"
    third = stop()
    assert _topic(db, "01_topic")["status"] == "failed"
    text = notifications.plain(_item(db, third)["body"])
    assert ("The topic is set aside: stopped by a provider outage 3 times in a row; check the provider, then put it "
            "back in the queue.") in text and "stays in the queue" not in text
    assert [a["text"] for a in _item(db, third)["actions"]] == ["Back to the queue", "Details"]


# ------------------------------------------------------------------------------------------------------------ S1
def test_no_independent_model_is_a_settings_matter_never_an_outage(db, tmp_path, monkeypatch):
    from src import fact_checker, free_llm
    err = llm.IndependentCheckUnavailable("No model is set up to give the second fact check ...")
    assert not isinstance(err, llm.ProviderUnavailable)
    try:   # raised from a Gemini outage, it is still not one
        try:
            raise free_llm.GeminiQuotaOutage("free 429, billed 503", providers=("Gemini",))
        except llm.ProviderUnavailable as gemini_out:
            raise err from gemini_out
    except llm.IndependentCheckUnavailable as e:
        assert llm.provider_outage(e) is None
    coord = _coordinator(db, tmp_path, monkeypatch, _stops(err))
    with pytest.raises(llm.IndependentCheckUnavailable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_s1")
    assert _topic(db, "01_topic")["status"] == "failed" and notifications.outage_of(db, "run_s1") == ""
    assert "🔁 Try again" not in [a["text"] for a in _item(db, "run_s1")["actions"]]
    # the web second opinion uses the evidence check's wider pool: SECOND_CHECK_MODELS, then the writer chain
    checker = fact_checker.ClaimFactChecker()
    asked = []

    def check(payload, models):
        asked.append(models[0])
        return fact_checker.FactCheckReport(claims=[], summary="ok"), set()
    monkeypatch.setattr(checker, "_check_with_claude", check)
    monkeypatch.setattr(checker, "evaluate", lambda report, urls: (True, 95.0, [], "verified"))
    monkeypatch.setattr(fact_checker, "claude_available", lambda: True)
    monkeypatch.setattr(fact_checker.gemini, "available", lambda: False)
    monkeypatch.setattr(fact_checker, "SECOND_CHECK_MODELS", ["claude-opus-5-5"])
    monkeypatch.setattr(config, "CLAUDE_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK_MODELS", ["claude-sonnet-5-5"])
    status, *_ = checker.second_opinion({"llm_models": {"writer": ["claude-opus-5-5"]}})
    assert status == "pass" and asked == ["claude-sonnet-5-5"]


# ------------------------------------------------------------------------------------------------------------ S2/Q4
def test_a_gemini_outage_in_the_evidence_check_is_an_outage_at_once(outage, monkeypatch):
    from src import trace_check
    from src.script_engine import ScriptEngine
    from tests.test_rc_llmfail_2026_12_07 import SHEET
    from src import free_llm
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", False)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")   # the free key refused, no billed key: a GeminiQuotaOutage
    outage.use(FakeGemini(free=[Reply(429)], billed=[Reply(200)]))
    payload = {"narration_script": "The tunnel is 85 m deep."}
    with pytest.raises(free_llm.GeminiQuotaOutage):
        trace_check.evidence_check(payload, SHEET)
    engine = ScriptEngine()
    waited, paid = [], []
    monkeypatch.setattr("src.script_engine._sleep", lambda s: waited.append(s))
    monkeypatch.setattr(engine.fact_checker, "second_opinion", lambda p: paid.append(p) or ("pass", 99.0, [], "x"))
    with pytest.raises(llm.ProviderUnavailable):   # the run stops on the outage (L-3), at once
        engine._free_second_check(payload, SHEET)
    assert waited == [] and paid == []


@pytest.mark.parametrize("fallback, cap", [(False, 50.0), (True, 0.0)])
def test_the_paid_web_second_opinion_never_spends_on_the_free_engine_without_its_fallback(monkeypatch, fallback, cap):
    from src import trace_check
    from src.script_engine import ScriptEngine
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(config, "CLAUDE_FALLBACK", fallback)
    monkeypatch.setattr(config, "CLAUDE_MONTHLY_BUDGET_USD", cap)
    monkeypatch.setattr("src.llm.claude_available", lambda: True)
    monkeypatch.setattr("src.script_engine.claude_available", lambda: True)
    monkeypatch.setattr("src.script_engine.SECOND_CHECK_ATTEMPTS", 1)
    monkeypatch.setattr(trace_check, "evidence_check", lambda p, s: ("unavailable", 0.0, [], "Gemini quota 429"))
    engine = ScriptEngine()
    paid = []
    monkeypatch.setattr(engine.fact_checker, "second_opinion", lambda p: paid.append(p) or ("pass", 99.0, [], "x"))
    status, *_ = engine._free_second_check({"title": "T"}, {"facts": []})
    assert status == "unavailable" and paid == []


# ------------------------------------------------------------------------------------------------------------ S5
def test_a_continuations_second_overload_is_an_outage_not_a_raw_sdk_error(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    tries = []

    def send(model):
        tries.append(model)
        raise _claude_error(anthropic.OverloadedError, 529)  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(llm.ProviderUnavailable) as raised:
        llm._send_again(send, "claude-opus-5-5")
    assert tries == ["claude-opus-5-5"] * 2 and raised.value.headline() == "Claude was unavailable"


# ------------------------------------------------------------------------------------------------------------ S3
def test_a_repost_racing_the_runs_ending_never_leaves_a_live_panel(db, monkeypatch):
    from tests.test_rc_llmfail_2026_12_07 import _bot
    from tests.test_ui01c_progress_panel import make_bot
    bot, fake = _bot(db, monkeypatch)            # the renderer (the daemon's bot)
    worker, _ = make_bot(db, monkeypatch)        # the run's worker process
    monkeypatch.setattr(worker, "_api", fake)
    topic = db.list_all_topics()[0]["id"]
    db.create_run("race", topic)
    db.update_run("race", "producing", script_payload={"title": "Petra", "topic_id": topic})
    first = bot.send_progress_card("race", "Petra")
    assert first is not None
    repost = bot.layout.repost
    copy = repost._copy

    def copy_while_the_run_ends(row):
        new = copy(row)   # the renderer copied the live panel (with Cancel) ...
        if row["name"] == "progress:race":   # ... and the worker ends the run before the swap
            db.update_run("race", "failed", error="RuntimeError: Video check failed")
            worker.finish_progress_card(first, "Petra", "race", success=False, error="Video check failed")
        return new
    monkeypatch.setattr(repost, "_copy", copy_while_the_run_ends)
    assert repost.rebuild("progress:race", urgent=True)
    mid, text, keys = _panel(db, fake, "race")
    assert mid != first
    assert text == "❌ <b>Petra</b> stopped at step 1/5: Video check failed · see Notifications" and keys == []
