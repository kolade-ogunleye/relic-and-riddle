"""Next release, small fixes B: each item from the 17-19 Dec production and dev runs (queue/STATUS.md items (3), (8),
(17), (18), (23), (28), i2, i3, i4). (21) and (22) are held by tests/test_stab_caption_credit_hold.py and (24) by
tests/test_stab_regen_span_contrast.py, as the stability release made them."""
from datetime import UTC, datetime

import numpy as np
import pytest
import test_qf115_startup_pool_count as qf115_tests
from PIL import Image

from src import asset_pipeline, control
from src.credits import save_credits

slow_pools = qf115_tests.slow_pools   # QF-115's photo sets counted slowly (its fake Bot API too)

# ------------------------------------------------------------------------------------------------ (3) Render offer
_VERDICT = {"shows_topic": "yes", "usable": True, "safe": True}


def _photo_set(folder, n, reviewed=True, unchecked=0, by=None):
    """A photo set on disk with `n` distinct photos the review kept as showing the topic, the last `unchecked` of
    them not screened yet; `by` "operator": approved by you."""
    folder.mkdir(parents=True, exist_ok=True)
    images = []
    for i in range(1, n + 1):
        name = f"{i:02d}_commons.jpg"
        pixels = np.random.default_rng(i).integers(0, 256, (48, 64, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name)
        images.append({"file": name, "title": f"File:Photo {i}.jpg", "license": "CC0", "relevance": i,
                       "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg",
                       "artist": f"Photographer {i}", "shot_class": ("wide", "interior", "detail")[i % 3],
                       **({} if i > n - unchecked else {"vision_review": dict(_VERDICT)})})
    save_credits(folder, {"images": images, "reviewed": reviewed, **({"reviewed_by": by} if by else {}),
                          "pool_fetched_at": datetime.now(UTC).isoformat()})


@pytest.fixture
def assets(tmp_path, monkeypatch):
    root = tmp_path / "assets"
    root.mkdir()
    monkeypatch.setattr(control, "ASSETS_DIR", root)
    monkeypatch.setattr(asset_pipeline, "ASSETS_DIR", root)
    return root


def _queue(db, assets):
    return control.make_command_handler(db, lambda: None, lambda **kw: "", assets_dir=assets)("qrefresh", "")


def _render_buttons(buttons):
    return [b for row in buttons for b in row if b["callback_data"].startswith("qrender:")]


def test_3_render_offers_the_first_topic_whose_photos_are_ready_not_the_next_by_rank(db, assets, proven_facts):
    from src.telegram_images import topic_ref
    topics = db.list_all_topics()
    nxt = db.get_next_topic()
    ready = next(t for t in topics if t["id"] != nxt["id"])
    _photo_set(assets / ready["id"], 12)                      # only this one is ready; the next has no photo set
    serial = next(i for i, t in enumerate(topics, 1) if t["id"] == ready["id"])
    assert asset_pipeline.pool_ready(ready["id"]) and not asset_pipeline.pool_ready(nxt["id"])
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    (render,) = _render_buttons(buttons)
    assert render["text"] == f"⚡ Render #{serial} now"
    assert render["callback_data"] == f"qrender:{topic_ref(ready['id'])}"
    assert f"{serial}. {ready['title']}" in text and nxt["title"] not in text   # rc92: it is the next one now
    q_text, q_buttons = _queue(db, assets)
    (q_render,) = _render_buttons(q_buttons)
    assert q_render == render                                   # the queue offers the same topic, by the same number
    assert f"🎯 <b>Next:</b> {serial}. {ready['title']}" in q_text   # and names it, as the dashboard


def test_3_no_ready_set_offers_no_render_and_says_so(db, assets):
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    assert not _render_buttons(buttons) and "No topic has its photos ready to render" in text
    q_text, q_buttons = _queue(db, assets)
    assert not _render_buttons(q_buttons) and "No topic has its photos ready to render" in q_text


def test_3_a_tap_on_the_offered_topic_starts_exactly_it(db, assets):
    topics = db.list_all_topics()
    nxt = db.get_next_topic()
    ready = next(t for t in topics if t["id"] != nxt["id"])
    _photo_set(assets / ready["id"], 12)
    started = []

    def trigger_run(content_format="reel", extra=None):
        started.append(extra)
        return "🎬 Starting"
    h = control.make_command_handler(db, lambda: None, trigger_run, assets_dir=assets)
    _, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    (render,) = _render_buttons(buttons)
    priorities = {t["id"]: t.get("priority") for t in db.list_all_topics()}
    h(*render["callback_data"].split(":", 1))
    assert started == [["--topic-id", ready["id"]]]
    # started as it is: the offer never bumps it (review L4: its priority went 0 -> 1 and stayed)
    assert {t["id"]: t.get("priority") for t in db.list_all_topics()} == priorities


def test_3_a_set_whose_unchecked_photos_the_run_screens_is_offered_as_the_queue_labels_it(db, assets, proven_facts):
    """Review M1: the next topic's set has 12 photos, 9 not screened yet: short now, made ready when the run starts
    (ensure_pool screens them). The queue labels it "🟢 Ready to render · 9 photos get their check first"; the offer
    was "No topic has its photos ready to render", with no Render."""
    from src.telegram_images import topic_ref
    nxt = db.get_next_topic()
    _photo_set(assets / nxt["id"], 12, unchecked=9)
    r = asset_pipeline.pool_readiness(nxt["id"])
    assert not r["ready"] and r["pending"]
    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    (render,) = _render_buttons(buttons)
    assert render["callback_data"] == f"qrender:{topic_ref(nxt['id'])}" and "No topic has" not in text
    q_text, q_buttons = _queue(db, assets)
    assert _render_buttons(q_buttons) == [render] and "🟢 Ready to render · 9 photos get their check first" in q_text


def test_n2_an_operator_approved_set_with_unchecked_photos_ahead_of_a_ready_one_starts_when_tapped(db, assets):
    """Review round 2, N2: rank 1 approved by the operator, 12 photos, 9 not screened yet (pending), rank 2 ready. The
    offer named rank 1 and its tap refused it ("its photo set is not ready"), so nothing started; the run's start
    screens those photos first (ensure_pool) as the offer says."""
    ranked = db.ranked_topics()
    first, second = ranked[0], ranked[1]
    _photo_set(assets / first["id"], 12, unchecked=9, by="operator")
    _photo_set(assets / second["id"], 12)
    r = asset_pipeline.pool_readiness(first["id"])
    assert not r["ready"] and r["pending"]
    assert control.render_blocker(db, first, assets) == ""
    started = []

    def trigger_run(content_format="reel", extra=None):
        started.append(extra)
        return "🎬 Starting"
    _, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    (render,) = _render_buttons(buttons)
    handler = control.make_command_handler(db, lambda: None, trigger_run, assets_dir=assets)
    handler(*render["callback_data"].split(":", 1))
    assert started == [["--topic-id", first["id"]]]


def test_n2_an_operator_decided_set_neither_ready_nor_pending_is_still_refused(db, assets):
    first = db.ranked_topics()[0]
    _photo_set(assets / first["id"], 3, by="operator")             # 3 kept photos, none left to check: short
    r = asset_pipeline.pool_readiness(first["id"])
    assert not r["ready"] and not r["pending"]
    assert control.render_blocker(db, first, assets).startswith("its photo set is not ready: ")


def test_n1_a_queue_opened_while_the_sets_are_counted_stays_the_queue_and_gets_its_render(db, monkeypatch, slow_pools):
    """Review round 2, N1: the queue says "Render: counting photo sets…" while the sets are counted; when the count
    ended, the redraw for the counted sets drew home over it. It is drawn again as the queue, with its Render."""
    import json

    from test_qf115_startup_pool_count import counted, make_bot, start

    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False)
    slow_pools["delay"] = None   # no clock: the count ends when the gate is set
    bot, fake = make_bot(db, monkeypatch)
    # the bot's command handler, as poll_once keeps it
    bot.command_handler = control.make_command_handler(db, lambda: None, lambda **kw: "", assets_dir=control.ASSETS_DIR)
    start(db, bot)
    panel = int(db.get_setting("telegram_dashboard_id"))
    bot._dispatch_in_dashboard({"id": "q1", "from": {"id": 7}}, "qrefresh:", bot.command_handler)   # /queue, tapped
    shown = fake.messages[panel]["text"]
    assert shown.startswith("📋 <b>Queue</b>") and control.COUNTING_POOLS in shown
    slow_pools["gate"].set()
    counted()
    after = fake.messages[panel]
    assert after["text"].startswith("📋 <b>Queue</b>"), "the queue was drawn over"
    assert control.COUNTING_POOLS not in after["text"]
    rows = json.loads(after["reply_markup"])["inline_keyboard"]
    assert any(b["callback_data"].startswith("qrender:") for row in rows for b in row)   # its Render, now known
    assert sum(1 for m, _d in fake.calls if m == "sendMessage") == 1                     # in place


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")   # it dies, as the test asks
def test_n3_a_counter_that_dies_does_not_leave_counting_until_a_restart(db, assets, monkeypatch):
    """Review round 2, N3: a counter thread that died left _counter set, so every later screen said "counting"."""
    import threading
    nxt = db.get_next_topic()
    _photo_set(assets / nxt["id"], 12)
    monkeypatch.setattr(control, "_count_listener", lambda: None)
    real_key, real_count, dying = control._ready_key, control._count, {"on": True}

    def key(*a, **k):
        if dying["on"] and threading.current_thread().name == "photo-set-count":
            raise TypeError("a set the counter cannot name")
        return real_key(*a, **k)

    def count(*a, **k):
        if dying["on"]:
            raise RuntimeError("the set could not be read")
        return real_count(*a, **k)
    monkeypatch.setattr(control, "_count", count)
    monkeypatch.setattr(control, "_ready_key", key)
    assert control.ready_pools(db, [nxt], wait=0.0, assets_dir=assets) is None
    thread = control._counter
    thread.join(30)
    assert not thread.is_alive() and control._counter is None and not control.counting()
    dying["on"] = False
    assert control.ready_pools(db, [nxt], wait=30.0, assets_dir=assets) == 1   # counted again by a new counter


def _counting(monkeypatch):
    """A bot process (a listener drawing again once the sets are counted) that waits for no count, its background
    count held until the test lets it finish (_counted_all)."""
    import threading
    monkeypatch.setattr(control, "_count_listener", lambda: None)
    monkeypatch.setattr(control, "count_wait", lambda: 0.0)
    calls, held = [], threading.Event()
    real = asset_pipeline.pool_readiness

    def counted(*a, **k):
        calls.append(threading.current_thread().name)
        held.wait(30)
        return real(*a, **k)
    monkeypatch.setattr(asset_pipeline, "pool_readiness", counted)
    _counting.held = held
    return calls


def _counted_all():
    _counting.held.set()
    thread = control._counter
    if thread is not None:
        thread.join(30)


def test_3_while_the_sets_are_counted_both_screens_say_so_and_never_count_here(db, assets, monkeypatch):
    """Review M2: the queue said "No topic has its photos ready to render", with no Render, while a count ran; with
    none running it counted every set in place, on the bot's thread (QF-115)."""
    import threading
    nxt = db.get_next_topic()
    _photo_set(assets / nxt["id"], 12)
    calls = _counting(monkeypatch)
    try:
        q_text, q_buttons = control.make_command_handler(db, lambda: None, lambda **kw: "",
                                                         assets_dir=assets)("qrefresh", "")
        assert not _render_buttons(q_buttons) and "No topic has" not in q_text
        assert control.COUNTING_POOLS in q_text
        text, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
        assert not _render_buttons(buttons) and "No topic has" not in text and control.COUNTING_POOLS in text
    finally:
        _counted_all()
    assert calls and threading.current_thread().name not in calls     # counted in the background only


def test_3_a_set_already_counted_keeps_its_render_while_later_ones_are_counted(db, assets, monkeypatch):
    import threading
    nxt = db.get_next_topic()
    _photo_set(assets / nxt["id"], 12)
    control.ready_pools(db, [nxt], assets_dir=assets)                   # known: counted earlier
    calls = _counting(monkeypatch)
    try:
        q_text, q_buttons = control.make_command_handler(db, lambda: None, lambda **kw: "",
                                                         assets_dir=assets)("qrefresh", "")
    finally:
        _counted_all()
    assert len(_render_buttons(q_buttons)) == 1 and f"Render: {control.COUNTING_POOLS}" not in q_text
    assert threading.current_thread().name not in calls


# ------------------------------------------------------------------------------------------------ (8) did not start
def _worker(monkeypatch, db, run_cycle):
    import main
    from types import SimpleNamespace
    coordinator = SimpleNamespace(db=db, telegram_bot=SimpleNamespace(), run_cycle=run_cycle, reuse_from=None)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    monkeypatch.setattr(main, "apply_reuse_options", lambda coord, args: None)
    return main


def _jobs_screen(db):
    from types import SimpleNamespace

    from src.operator_jobs import Jobs
    from src.telegram_bot import TelegramApprovalBot
    return TelegramApprovalBot.jobs_view(SimpleNamespace(db=db, jobs=Jobs(db)))[0]


def test_8_a_named_render_refused_for_its_photos_is_listed_in_jobs_with_its_reason(db, monkeypatch, tmp_path):
    topic = db.list_all_topics()[1]
    main = _worker(monkeypatch, db, lambda *a, **k: {"status": "not_ready", "topic_id": topic["id"],
                                                     "reason": "not approved: 8 topic photos, 0 context: has 8, "
                                                               "needs at least 9 usable pictures"})
    rc = main.main(["run", "--topic-id", topic["id"], "--result-file", str(tmp_path / "r.json")])
    assert rc == 0, (tmp_path / "r.json").read_text()
    assert not db.list_recent_runs(limit=5)                       # no run row: nothing selects or books from it
    screen = _jobs_screen(db)
    assert f"Render {topic['title']} · did not start" in screen and "has 8, needs at least 9 usable pictures" in screen
    assert "Nothing was made or spent" in screen


def test_8_a_refused_preflight_and_an_empty_queue_are_listed_too(db, monkeypatch, tmp_path):
    def refuse(*a, **k):
        raise main.PreflightRefused("Pre-flight health check failed; not starting a run: ffmpeg: not found")
    main = _worker(monkeypatch, db, refuse)
    assert main.main(["run", "--result-file", str(tmp_path / "r.json")]) == main.PREFLIGHT_EXIT_CODE

    def empty(*a, **k):
        raise main.QueueEmpty("No queued topic has an approved photo pool")
    _worker(monkeypatch, db, empty)
    assert main.main(["run", "--result-file", str(tmp_path / "r.json")]) == 0
    screen = _jobs_screen(db)
    assert "Run · did not start" in screen and "ffmpeg: not found" in screen and "approved photo pool" in screen


def test_8_a_not_started_record_ends_its_job_and_is_pruned_with_the_others(db):
    from src.operator_jobs import ENDED_STATES, NOT_STARTED, Jobs, record_not_started
    key = record_not_started(db, "Run", "nothing ready")
    jobs = Jobs(db)
    assert jobs.recorded_state(key) == NOT_STARTED and NOT_STARTED in ENDED_STATES
    assert not jobs.active and all(j["state"] == NOT_STARTED for j in jobs.recent())


def test_n5_the_same_refusal_in_a_row_is_one_line_with_its_count_and_latest_time(db):
    """Review round 2, N5: a week paused wrote seven identical "Daily run · did not start" lines and pushed real jobs
    out of Recent. The same title and reason in a row update one record; anything else between starts a new one."""
    import json

    from src import probe
    from src.operator_jobs import Jobs, record_not_started
    paused = "skipped: production is paused. Send /resume to re-enable."
    first = record_not_started(db, "Daily run", paused)
    at = json.loads(db.get_setting("operator_job:" + first))["updated_at"]
    assert record_not_started(db, "Daily run", paused) == first
    assert record_not_started(db, "Daily run", paused) == first
    job = json.loads(db.get_setting("operator_job:" + first))
    assert job["count"] == 3 and job["updated_at"] >= at
    assert [j["id"] for j in Jobs(db).recent()] == [first]
    screen = _jobs_screen(db)
    assert screen.count("Daily run · did not start") == 1 and "Daily run · did not start (×3)" in screen
    (seen,) = [j for j in probe.system_evidence(db)["recent bot jobs"] if j["what"] == "Daily run"]
    assert seen["state"] == f"did not start (3 times in a row): {paused}"
    other = record_not_started(db, "Daily run", "skipped: another run was still in progress when it was due.")
    again = record_not_started(db, "Daily run", paused)               # not in a row any more: a new line
    assert len({first, other, again}) == 3


def _recorded(monkeypatch):
    import main
    said = []
    monkeypatch.setattr(main, "not_started", lambda co, title, reason: said.append(
        (title(co.db) if callable(title) else title, reason)))
    return said


def test_8_a_record_that_cannot_be_made_never_fails_the_worker(db):
    """Broad run, round 1: the empty queue's record read coordinator.db at the call, so a coordinator without one
    raised before the daemon's result was written (test_daemon_wiring). The database and the title are read inside
    the guard."""
    import main
    from types import SimpleNamespace
    main.not_started(SimpleNamespace(), "Run", "nothing left")                       # no database
    main.not_started(SimpleNamespace(db=db), lambda db_: 1 / 0, "nothing left")      # a title that cannot be read
    main.not_started(SimpleNamespace(db=db), lambda db_: "Render X", "nothing left")
    from src.operator_jobs import Jobs
    assert [j["title"] for j in Jobs(db).recent()] == ["Render X"]


def test_8_a_format_video_formats_leaves_out_and_a_topic_on_hold_are_listed(db, monkeypatch, tmp_path):
    """Review L2: these refusals left no Jobs record."""
    topic = db.list_all_topics()[1]
    main = _worker(monkeypatch, db, lambda *a, **k: {"status": "paused", "topic_id": topic["id"],
                                                     "reason": "reel is not in VIDEO_FORMATS"})
    main.main(["run", "--topic-id", topic["id"], "--result-file", str(tmp_path / "r.json")])   # its exit as before

    def held(*a, **k):
        raise main.TopicOnHold(f"Topic '{topic['id']}' is on hold: rights pending")
    _worker(monkeypatch, db, held)
    assert main.main(["run", "--topic-id", topic["id"], "--result-file", str(tmp_path / "r.json")]) == 1
    screen = _jobs_screen(db)
    assert screen.count(f"Render {topic['title']} · did not start") == 2
    assert "not in VIDEO_FORMATS" in screen and "is on hold: rights pending" in screen


def test_8_a_re_render_the_run_s_state_refuses_is_listed(db, monkeypatch, tmp_path):
    import main
    from types import SimpleNamespace

    def refuse(*a, **k):
        raise main.ResumeRefused("run_x is published; a re-render would replace a posted video")
    coordinator = SimpleNamespace(db=db, telegram_bot=SimpleNamespace(), resume_run=refuse)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    assert main.main(["resume", "run_x", "--result-file", str(tmp_path / "r.json")]) == 1
    assert "· did not start" in _jobs_screen(db) and "would replace a posted video" in _jobs_screen(db)


def test_n4_resume_run_s_own_refusals_are_resume_refused(db):
    import main
    from types import SimpleNamespace
    coordinator = SimpleNamespace(db=db)
    with pytest.raises(main.ResumeRefused, match="Unknown run"):
        main.PipelineCoordinator.resume_run(coordinator, "run_none")


def test_n4_a_started_re_render_that_fails_with_a_value_error_is_a_failed_run_not_one_that_did_not_start(
        db, monkeypatch, tmp_path):
    """Review round 2, N4: resume_run re-raises a started run's failure after marking the run failed; a LayoutError
    (a ValueError) was listed in Jobs as "did not start" and the daemon said "Re-render not started"."""
    import json
    from types import SimpleNamespace

    import main
    from src.refusal import LayoutError

    def fails(*a, **k):
        raise LayoutError("caption block overflows the key area")
    coordinator = SimpleNamespace(db=db, telegram_bot=SimpleNamespace(), resume_run=fails)
    monkeypatch.setattr(main, "PipelineCoordinator", lambda **kw: coordinator)
    out = tmp_path / "r.json"
    assert main.main(["resume", "run_x", "--result-file", str(out)]) == 1
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["status"] == "failed" and "LayoutError" in result["error"]
    assert "did not start" not in _jobs_screen(db)
    # the daemon reads that result: a failed run's path, never "Re-render not started"
    from tests.test_qf70_stale_review import _daily
    daily, notes, _ = _daily(monkeypatch, result)
    daily(manual=True, resume="run_x")
    assert not any("Re-render not started" in text for text, _group in notes)


@pytest.mark.parametrize("why", ["paused", "lock"])
def test_8_the_daily_run_skipped_for_the_pause_or_the_lock_is_listed(monkeypatch, why):
    import main
    from tests.test_qf70_stale_review import _daily
    inner = {}

    def worker(fmt, **kw):   # the daily run comes while this run holds the run lock
        inner["said"] = list(said)
        daily(content_format="dual")
        inner["after"] = list(said)
        return {"status": "simulated", "run_id": "r1"}
    daily, _, _ = _daily(monkeypatch, {"status": "simulated", "run_id": "r1"}, worker=worker)
    said = _recorded(monkeypatch)
    if why == "paused":
        monkeypatch.setattr(main, "is_paused", lambda db: True)
        daily(content_format="dual")
        assert said == [("Daily run", "skipped: production is paused. Send /resume to re-enable.")]
    else:
        daily(manual=True)
        assert inner["after"][len(inner["said"]):] == [
            ("Daily run", "skipped: another run was still in progress when it was due.")]


def test_8_ask_reports_a_run_that_did_not_start_with_its_masked_reason(db, monkeypatch):
    """Review L3: /ask's evidence read a not-started record as an answer still to come, and its reason was stored
    unmasked (a failed job's is masked)."""
    from src import probe
    from src.operator_jobs import record_not_started
    key = "AIzaSyA1234567890abcdefghijklmnopqrstuv"
    record_not_started(db, "Run", f"Pre-flight health check failed: Gemini key {key} refused")
    (job,) = [j for j in probe.system_evidence(db)["recent bot jobs"] if j["what"] == "Run"]
    assert job["state"].startswith("did not start: Pre-flight health check failed")
    assert job["answer shown"] == "not applicable (it did not start)"
    assert key not in job["state"] and key not in str(job["problem"]) and "AIza***" in job["state"]


# ------------------------------------------------------------------------------------------------ (17) "Unknown" author
# The production record of the photo whose Instagram credit read "📷 Unknown | ..." (17 Dec, run 1797531476), and a
# Wellcome Collection CC BY photo recorded with author "Unknown" (production sample, Trepanation)
_RED_VIEW = {"file": "16_commons.jpg", "title": "File:Lycurgus Cup red BM MME1958.12-2.1.jpg",
             "artist": "Unknown artistUnknown artist", "license": "CC BY 2.5",
             "license_url": "https://creativecommons.org/licenses/by/2.5",
             "source_url": "https://commons.wikimedia.org/wiki/File:Lycurgus_Cup_red_BM_MME1958.12-2.1.jpg"}
_WELLCOME = {"file": "03_commons.jpg", "title": "File:Trepanned skull, New Britain Wellcome M0005286.jpg",
             "artist": "Unknown", "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0",
             "source_url": "https://commons.wikimedia.org/wiki/File:Trepanned_skull,_New_Britain_Wellcome_M0005286.jpg"}


@pytest.mark.parametrize("record", [_RED_VIEW, _WELLCOME])
def test_17_a_credit_never_prints_unknown_as_the_author(record):
    from src.credits import AUTHOR_AT_SOURCE, asset_attribution, credit_line_problems, rights_gap
    line = asset_attribution(record)
    author = line.removeprefix("📷").split(" | ")[0].strip()
    assert author == AUTHOR_AT_SOURCE and "Unknown" not in line and not credit_line_problems(line)
    assert record["source_url"] in line                            # the page it points to is in the same line
    assert rights_gap(record) == "author unknown"                  # the rights rule reads the same name: held


def test_17_a_caption_written_with_the_old_unknown_line_still_carries_the_credit():
    from src.credits import credit_present
    old = ("📷 Unknown | File:Lycurgus Cup red BM MME1958.12-2.1.jpg | CC BY 2.5 | " + _RED_VIEW["source_url"] + " | "
           + _RED_VIEW["license_url"])
    assert credit_present(_RED_VIEW, "Caption.\n\n" + old)


def test_17_a_named_author_is_printed_and_verifies_as_before():
    from src.credits import asset_attribution, rights_gap
    record = dict(_RED_VIEW, artist="Chappsnet")
    assert asset_attribution(record).startswith("📷 Chappsnet | ") and rights_gap(record) == ""


def test_17_a_library_track_without_a_creator_is_not_credited_to_unknown():
    from src.music import credit_line
    line = credit_line({"title": "Night", "license": "CC BY 4.0", "source_url": "https://example.org/t",
                        "license_url": "https://creativecommons.org/licenses/by/4.0"})
    assert line and "Unknown" not in line


# The dev host record (roman_dodecahedra, photo 16; used in run_roman_dodecahedra_1796876756): its source names the
# author, after a phrase the artist field's parser does not read
_CORBRIDGE = {"file": "16_commons.jpg",
              "title": "File:Corbridge Roman Town Museum, The dodecahedron whose function still puzzles - "
                       "geograph.org.uk - 7849831.jpg",
              "artist": "Corbridge Roman Town Museum: The dodecahedron whose function still puzzles by Michael Garlick",
              "license": "CC BY-SA 2.0", "license_url": "https://creativecommons.org/licenses/by-sa/2.0",
              "source_url": "https://commons.wikimedia.org/wiki/File:Corbridge_Roman_Town_Museum,_The_dodecahedron_whose"
                            "_function_still_puzzles_-_geograph.org.uk_-_7849831.jpg"}


def test_17_a_source_that_names_an_author_the_parser_cannot_read_keeps_the_check_the_credit_hold(monkeypatch):
    """Review L1: rights_gap called it "author unknown" and the pool dropped the photo; the source names Michael
    Garlick. As before, the photo's rights are not refused for its author, and its credit is held for a person to
    check, with the hold's own words. (Where share-alike photos are accepted: dev refuses them by licence.)"""
    from src import credits
    monkeypatch.setattr("src.credits.share_alike_kept", lambda run_id=None: True)
    assert credits.named_author(_CORBRIDGE) == "" and credits.rights_gap(_CORBRIDGE) == ""
    for record in (_RED_VIEW, _WELLCOME):                       # names no one: still refused, as (17) made it
        assert credits.rights_gap(record) == "author unknown"
    held = credits.incomplete_credit({"kind": "image", "line": credits.asset_attribution(_CORBRIDGE),
                                      "record": _CORBRIDGE})
    assert "the source names one: check the credit" in held


# ------------------------------------------------------------------------------------------------ (18) Facebook opening
# The caption's shape on the production Reels (hook line, facts, question, share line, hashtags, credits)
_CAPTION = ("Astronauts use this massive bullseye to find their bearings from orbit. 🛰️\n\n"
            "Located on a desert plateau, this formation was named a geological heritage site in 2022. Stone tools lie "
            "across it.\n\nWhat do you think drew ancient toolmakers across these rings? 🧭\n\n"
            "Send this to a geology enthusiast, and follow for the next marvel.\n\n#Geology #Desert\n\n"
            "📷 Ann Lee | File:Rings.jpg | CC BY 4.0 | https://commons.wikimedia.org/wiki/File:Rings.jpg | "
            "https://creativecommons.org/licenses/by/4.0")


@pytest.mark.parametrize("caption", [_CAPTION, _CAPTION.replace("\n\nWhat do", " What do")])
def test_18_facebook_opens_on_the_hook_line_instagram_opens_on(caption):
    from src.platform_copy import FACEBOOK, INSTAGRAM, identical_pairs, platform_captions
    out = platform_captions(caption, "The Desert Bullseye")
    hook = caption.splitlines()[0]
    assert out[FACEBOOK].splitlines()[0] == hook == out[INSTAGRAM].splitlines()[0]
    assert out[FACEBOOK].split("\n\n")[1].startswith("What do you think")   # its own order: the question next
    assert not identical_pairs(out) and out[FACEBOOK].endswith(caption.split("\n\n")[-1])   # credits kept whole


def test_18_the_reel_title_is_the_title_never_the_first_line():
    from src.publisher import reel_fields
    fields = reel_fields({"title": "The Desert Bullseye", "caption": _CAPTION, "first_comment": ""})
    assert fields["title"] == "The Desert Bullseye" and fields["facebook_caption"].startswith(_CAPTION.splitlines()[0])


# ------------------------------------------------------------------------------------------------ (23) closing line
# Real closing lines: the pipeline's plain one (every December caption, dev and production) and writers' own share
# lines (production sample); and the real bait the same scan found (a dev first comment).
_CLOSING = ["Share this with someone who loves a good mystery, and follow for the next one.",
            "Send this to a treasure hunter you know, and follow for the next lost marvel. 🔍",
            "Send this to the codebreaker you know, and follow for the next relic.",
            "Share this with a friend who loves wartime history, and follow for more stories! ⚓"]
_BODY = ("In 1963, a homeowner opened a wall during renovations and found a hidden room. 🏛️\n\n"
         "The site was abandoned in 1923. Could you spend months underground to survive a siege? 🕯️")


def _everywhere(monkeypatch, platforms):
    from src import config
    monkeypatch.setattr(config, "ENGAGEMENT_ASK_PLATFORMS", frozenset(platforms))


@pytest.mark.parametrize("closing", _CLOSING)
def test_23_a_closing_line_every_platform_allows_survives_and_real_bait_is_still_cut(monkeypatch, closing):
    from src.bait_check import strip_bait
    _everywhere(monkeypatch, ("facebook", "instagram", "tiktok", "youtube"))
    caption = f"{_BODY}\n\n{closing}\n\n#Derinkuyu"
    assert strip_bait(caption)[0] == caption                      # the text reaches every platform: allowed on each
    baited = f"{_BODY} Tell us in the comments!\n\n{closing}\n\n#Derinkuyu"
    assert strip_bait(baited)[0] == caption
    assert strip_bait(f"{_BODY}\n\nYou won't believe what they found next.\n\n{closing}")[0] == f"{_BODY}\n\n{closing}"


@pytest.mark.parametrize("closing", _CLOSING)
def test_23_under_the_ruling_a_share_ask_is_still_cut(monkeypatch, closing):
    from src.bait_check import strip_bait
    _everywhere(monkeypatch, ("youtube",))                        # the default: operator ruling 2026-12-05
    assert strip_bait(f"{_BODY}\n\n{closing}\n\n#Derinkuyu")[0] == f"{_BODY}\n\n#Derinkuyu"


def test_23_the_pipeline_adds_no_closing_line_the_check_would_cut(monkeypatch):
    """main.py adds the share line to the captions only where every platform allows it: under the ruling the plain
    line was added to every caption, then cut before posting (production 2026-12-18)."""
    import inspect

    import main
    from src.bait_check import ask_allowed, removed_sentences
    from src.script_engine import share_prompt, with_share_line
    source = inspect.getsource(main.PipelineCoordinator)
    assert "share = share_prompt(payload) if ask_allowed(None) else \"\"" in source
    for platforms, kept in ((("youtube",), False), (("facebook", "instagram", "tiktok", "youtube"), True)):
        _everywhere(monkeypatch, platforms)
        share = share_prompt({}) if ask_allowed(None) else ""
        caption = with_share_line(_BODY + "\n\n#Derinkuyu", share)
        assert bool(share) is kept and (not share or share in caption)
        assert removed_sentences(caption) == []


def test_23_the_learning_credits_the_share_line_the_captions_carried():
    """Review L6: with no closing line in the captions, the engagement learning still classified the writer's
    share_line. A run made before the line placed was recorded is read as before."""
    from src.audience import opening_fields
    from src.engagement_learning import posted_share
    line = "Send this to the codebreaker you know, and follow for the next relic."
    assert posted_share({"share_line": line, "caption_share": ""}) == ""
    assert posted_share({"share_line": line, "caption_share": line}) == line
    assert posted_share({"share_line": line}) == line                    # an older record
    run = {"script_payload": {"share_line": line, "caption_share": "", "caption": "Hook. Why?"}}
    assert opening_fields(run, {}, 30.0)["share_form"] is None


# ----------------------------------------------------------------------------------------------- (28) slot notice cause
_MEMNON = {"title": "File:Memnon kolosserne - panoramio.jpg", "artist": "Spar Es Danmark", "license": "CC BY 3.0",
           "license_url": "https://creativecommons.org/licenses/by/3.0",
           "source_url": "https://commons.wikimedia.org/wiki/File:Memnon_kolosserne_-_panoramio.jpg"}


def _held_reason(posted: str, reviewed: str | None):
    from src.credits import asset_attribution, credit_reach_problems
    required = [{"kind": "image", "line": asset_attribution(_MEMNON), "record": _MEMNON}]
    name = "Reel caption (Instagram)"
    (reason,) = credit_reach_problems({name: posted}, required, {name: 2200},
                                      reviewed=None if reviewed is None else {name: reviewed})
    return reason


def test_28_a_credit_the_posting_clean_up_lost_is_named_as_such_not_blamed_on_the_copy():
    """Colossi, 18 Dec: the reviewed caption carried every credit; the clean-up before posting cut the closing line
    and the first credit's 📷 with it. The notice said "this copy was written before they were asked for"."""
    from src.credits import asset_attribution
    line = asset_attribution(_MEMNON)
    reviewed = "The statues sang at dawn.\nShare this with someone who loves a good mystery.\n" + line
    posted = "The statues sang at dawn.\n" + line.removeprefix("📷 ")          # what the old clean-up left
    reason = _held_reason(posted, reviewed)
    assert "in the reviewed copy but not in the text to be posted" in reason
    assert "clean-up before posting changed their lines" in reason and "written before" not in reason


def test_28_a_credit_the_copy_never_had_is_not_blamed_on_the_clean_up_or_on_its_age():
    reason = _held_reason("The statues sang at dawn.", "The statues sang at dawn.")
    assert "not in it yet" in reason and "clean-up" not in reason and "written before" not in reason
    assert "They fit" in reason


# ------------------------------------------------------------------------------------------------ i2 photos on the card
def test_i2_the_card_counts_the_photos_the_video_shows_not_the_pictures_tab(tmp_path):
    """Dev Derinkuyu 2026-12-18: the card said "2 pictures" (its two Story frames) for a video of 7 photos, a drawn
    map and two graphics over photos already counted."""
    import json

    from src.review_panel import video_photos
    page = "https://commons.wikimedia.org/?curid="
    assets = ([{"origin": "source_media", "source_url": page + str(i)} for i in range(7)]
              + [{"origin": "source_media", "source_url": page + "3"},          # a graphic over photo 3
                 {"origin": "source_media", "source_url": ""},                 # the drawn map
                 {"origin": "original_drawing", "source_url": None}])          # the timeline
    (tmp_path / "provenance.json").write_text(json.dumps({"assets": assets}), encoding="utf-8")
    assert video_photos(tmp_path) == 7
    assert video_photos(tmp_path / "missing") is None


def test_i2_the_operator_s_own_photographs_are_counted(tmp_path):
    """Review L8: an own photograph has no public page ("Own work ..."); it was left out of the count."""
    import json

    from src.review_panel import video_photos
    own = "Own work (photographed by the operator)"
    assets = [{"origin": "source_media", "source_url": "https://commons.wikimedia.org/?curid=1"},
              {"origin": "source_media", "source_url": own, "title": "Gate at dawn"},
              {"origin": "source_media", "source_url": own, "title": "Stair"},
              {"origin": "source_media", "source_url": own, "title": "Stair"},      # a graphic over the stair photo
              {"origin": "source_media", "source_url": None, "title": "graphic_map"}]
    (tmp_path / "provenance.json").write_text(json.dumps({"assets": assets}), encoding="utf-8")
    assert video_photos(tmp_path) == 3


def test_i2_own_photographs_are_counted_by_their_file_not_their_shared_title(tmp_path):
    """Review round 2, L-a: every upload is titled "Operator-supplied image" (telegram_images), so 3 own photos and
    1 Commons photo counted 2. Each is counted by its file (sha256); the same file used twice is one photo."""
    import json

    from src.review_panel import video_photos
    own = {"origin": "source_media", "source_url": "Own work (photographed by the operator)",
           "title": "Operator-supplied image"}
    assets = [{"origin": "source_media", "source_url": "https://commons.wikimedia.org/?curid=1"},
              {**own, "file": "own_1.jpg", "sha256": "a" * 64},
              {**own, "file": "own_2.jpg", "sha256": "b" * 64},
              {**own, "file": "own_3.jpg", "sha256": "c" * 64},
              {**own, "file": "own_3.jpg", "sha256": "c" * 64},                 # the same photo in a second scene
              {"origin": "source_media", "source_url": None, "title": "graphic_map"}]
    (tmp_path / "provenance.json").write_text(json.dumps({"assets": assets}), encoding="utf-8")
    assert video_photos(tmp_path) == 4


def test_i2_the_facts_line_says_photos_in_the_video():
    import inspect

    from src import review_panel
    source = inspect.getsource(review_panel)
    assert 'facts.append(f"{photos} photo{\'s\' if photos != 1 else \'\'} in the video")' in source
    assert 'facts.append(f"{pictures} picture' not in source


# ------------------------------------------------------------------------------------------------ i3 voice credit
@pytest.mark.parametrize("provider, shown", [("elevenlabs", "ElevenLabs"), ("azure", "Azure Speech"),
                                             ("edge-tts", "Edge TTS")])
def test_i3_the_voice_note_names_the_provider_as_known_and_its_licence_in_words(provider, shown):
    """"Elevenlabs ( Commercially Licensed)": the provider .title()d and a coloured dot first inside the brackets."""
    import inspect

    import main
    from src.provider_watch import voice_name
    source = inspect.getsource(main.PipelineCoordinator)
    assert 'payload["voice_note"] = (f"🎙️ Voice: {voice_name(v_prov)} ({lic_badge})"' in source
    assert ('lic_badge = "commercially licensed" if v_lic else "not commercially licensed: review and test only"'
            in source)
    assert voice_name(provider) == shown


@pytest.mark.parametrize("provider", [["elevenlabs"], {"name": "azure"}, 7])
def test_i3_a_damaged_provider_value_is_named_never_raises(provider):
    """Review L7: a damaged voice.json's list or dict provider raised TypeError (unhashable) in the publish gate."""
    from src.provider_watch import voice_name
    assert voice_name(provider) == str(provider).title()


def test_i3_an_unlicensed_voice_is_named_as_known_in_its_licence_basis():
    from src.voice_licence import record_licence
    assert record_licence({"provider": "edge-tts"}) == (False, "Edge TTS: test runs only, no commercial licence")
    assert record_licence({"provider": "elevenlabs"})[1].startswith("ElevenLabs")


# ------------------------------------------------------------------------------------------------ i4 carousel key area
def _stack(monkeypatch, floor):
    import logging

    from PIL import Image

    from src import multi_format as mf
    gen = mf.MultiFormatGenerator()
    mf._render_state.key_floor = floor
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    mf.log.addHandler(handler)
    try:
        gen._slide_text(Image.new("RGB", (1440, 1800)), None, 1440, 1800, "EXTREME DEPTHS",
                        "By one estimate, the city reaches approximately 280 feet (85 meters) deep.",
                        stat="APPROXIMATELY 280 FT DEEP", full=False, b_lines=3, h_spec=(84, 52),
                        figure_floor=4)
    finally:
        mf.log.removeHandler(handler)
        mf._render_state.key_floor = None
    return [r for r in records if r.levelname == "WARNING" and "taller than the key area" in r.getMessage()]


def test_i4_a_stack_inside_the_key_area_is_not_called_taller_than_it_when_only_the_photo_zone_gives_way(monkeypatch):
    """Dev Derinkuyu 2026-12-18, slide 4 (real copy): its stack lay 585 px inside the key area; the photo zone's band
    edge (the key floor) was what it did not clear, and the zone gave way. Four warnings said the text was taller."""
    assert _stack(monkeypatch, 1080) == []          # the band edge at 1440 wide: the zone gives way, no warning


def test_i4_a_stack_taller_than_the_key_area_is_still_reported(monkeypatch):
    from src import multi_format as mf
    monkeypatch.setattr(mf.MultiFormatGenerator, "KEY_TOP", 1100)   # a key area this stack cannot fit
    assert _stack(monkeypatch, None) != []
