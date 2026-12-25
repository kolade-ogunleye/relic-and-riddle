"""P-03 and P-04 (dev rehearsal of the release candidate, 2026-12-07): the notifications panel's event items close
once their cause is gone, and the publishing-account check is checked again instead of raising a false alarm.

Every test drives the real code that writes and closes the items (the coordinator's run_cycle and _alert, the
real TelegramApprovalBot.notify into the panel, notice_conditions.sync, the daemon's registered jobs, the bot-only
process's thread) against the real database. The publishing accounts answer through a fake HTTP stand-in for
requests.get: nothing reaches the network, and tests/telegram_guard.py stays on."""
from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests
import test_daemon_wiring
from test_daemon_wiring import FakeScheduler
from test_ui01b_dashboard_in_place import make_bot

import main
from src import accounts, config, control, notice_conditions, notifications

RUN_CYCLE = main.PipelineCoordinator.run_cycle
daemon_env = test_daemon_wiring.daemon_env      # the daemon's stand-ins (a fixture of that module)


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 8.0, raising=False)


def open_item(db, key):
    return notifications.open_item(db, key)


def coordinator(db, monkeypatch):
    """A coordinator whose notices go through its real _alert into the real bot's panel (the fake Bot API keeps
    every call; nothing is sent)."""
    bot, fake = make_bot(db, monkeypatch)
    co = object.__new__(main.PipelineCoordinator)
    co.db, co.telegram_bot = db, bot
    return co, bot, fake


# ------------------------------------------------------------------------------------------------ P-04
class FakeHTTP:
    """requests.get for the account check: Upload-Post's profile and Pages, and Meta Graph. Each service answers
    from its queue (a dict is a JSON body with status 200 unless it carries "_status"; an exception is raised);
    the last answer repeats. Every URL asked is kept."""

    def __init__(self, users=None, pages=None, meta=None):
        healthy = {"success": True, "profile": {"social_accounts": {"instagram": {"username": "ig"},
                                                                    "facebook": {"username": "fb"}},
                                                "facebook_page_id": "page"}}
        self.answers = {"users": list(users or [healthy]), "pages": list(pages or [{"pages": [{"id": "page"}]}]),
                        "meta": list(meta or [{"username": "ig"}])}
        self.asked: list[str] = []

    def _route(self, url):
        if "graph.facebook.com" in url:
            return "meta"
        return "pages" if url.endswith("/facebook/pages") else "users"

    def __call__(self, url, params=None, headers=None, timeout=None):
        name = self._route(url)
        self.asked.append(name)
        queue = self.answers[name]
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, list):   # an answer of another shape (S1)
            return SimpleNamespace(status_code=200, ok=True, headers={}, json=lambda: answer,
                                   raise_for_status=lambda: None)
        status = int(answer.get("_status", 200))
        body = {k: v for k, v in answer.items() if k not in ("_status", "_headers")}
        response = SimpleNamespace(status_code=status, ok=status < 400, json=lambda: body,
                                   headers=answer.get("_headers") or {})

        def raise_for_status():
            if status >= 400:
                raise requests.HTTPError(f"{status} error", response=response)
        response.raise_for_status = raise_for_status
        return response


@pytest.fixture
def publishers(monkeypatch):
    """Upload-Post and Meta configured (stand-in credentials), each answering through FakeHTTP."""
    for name, value in (("UPLOAD_POST_API_KEY", "up-key"), ("UPLOAD_POST_USER", "studio"),
                        ("UPLOAD_POST_BASE_URL", "https://upload-post.invalid/api"),
                        ("META_ACCESS_TOKEN", "meta-token"), ("META_IG_ACCOUNT_ID", "1789"),
                        ("UPLOAD_POST_FACEBOOK_PAGE_ID", "page")):
        monkeypatch.setattr(config, name, value, raising=False)
    http = FakeHTTP()
    monkeypatch.setattr(accounts.requests, "get", http)
    monkeypatch.setattr(accounts, "_background", lambda work: work(), raising=False)   # the check runs in place
    return http


def stored(db):
    return json.loads(db.get_setting(accounts.SETTING) or "{}")


def age_result(db, hours):
    result = stored(db)
    result["checked_at"] = result["reached_at"] = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    db.set_setting(accounts.SETTING, json.dumps(result))


def test_p04_an_old_check_is_checked_again_never_said_as_a_problem(db, publishers):
    """Dev, 7 of 8 alarms: "Account check is stale or configuration changed; run Check accounts." alone. A clean
    check older than CHECK_HOURS raises no Needs-you item; the renderer's sync says nothing, and the next turn of
    the re-check (as the daemon's job and the bot-only thread call it) checks the services again."""
    accounts.check(db, force=True)
    asked = list(publishers.asked)
    assert sorted(asked) == ["meta", "pages", "users"]
    age_result(db, accounts.CHECK_HOURS + 1)                         # 16:00: the 04:00 check is 12 h old
    notice_conditions.sync(db)
    assert open_item(db, "cond:accounts") is None                    # it said "stale … run Check accounts"
    assert "being checked again" in accounts.status_line(db)
    assert main.recheck_accounts(db) is True                         # the next turn re-checks, in the background
    assert sorted(publishers.asked[len(asked):]) == ["meta", "pages", "users"]
    assert stored(db)["problems"] == [] and not accounts.cached(db)["stale"]
    notice_conditions.sync(db)
    assert open_item(db, "cond:accounts") is None and "✅" in accounts.status_line(db)


def test_p04_a_changed_configuration_is_checked_again_not_alarmed(db, publishers, monkeypatch):
    accounts.check(db, force=True)
    monkeypatch.setattr(config, "UPLOAD_POST_USER", "studio-2")      # another profile after a restart
    assert accounts.cached(db)["stale"] and accounts.cached(db)["problems"] == []
    notice_conditions.sync(db)
    assert open_item(db, "cond:accounts") is None
    before = len(publishers.asked)
    assert main.recheck_accounts(db) is True
    assert len(publishers.asked) == before + 3 and not accounts.cached(db)["stale"]


def test_p04_at_most_one_check_in_flight_and_one_per_interval(db, publishers, monkeypatch):
    """Two turns while one check is in flight start one; a turn inside RECHECK_MINUTES of the last start (in any
    process: the claim is in the database) starts none; once the interval has passed, one starts again."""
    held = []
    monkeypatch.setattr(accounts, "_background", held.append)        # the check has started and not ended yet
    now = time.time()
    assert accounts.refresh_if_due(db, now=now) is True              # never checked: due
    assert accounts.refresh_if_due(db, now=now + 3600) is False      # in flight here
    held.pop()()                                                     # it ends
    age_result(db, accounts.CHECK_HOURS + 1)
    assert accounts.refresh_if_due(db, now=now + 60) is False        # due, but one started a minute ago
    assert db.get_setting(accounts.ATTEMPT_SETTING) == repr(now)
    assert accounts.refresh_if_due(db, now=now + accounts.RECHECK_MINUTES * 60 + 1) is True
    held.pop()()
    assert publishers.asked.count("users") == 2


def test_p04_a_transient_error_is_retried_once_and_alarms_only_when_it_repeats(db, publishers):
    """A timeout is asked again at once; still failing, it is no problem yet (production said "Upload-Post could not
    be checked (Timeout)" as a Needs-you alarm). The next scheduled check meets it again: then it alarms."""
    publishers.answers["users"] = [requests.Timeout("read timed out")]
    result = accounts.check(db, force=True)
    assert publishers.asked.count("users") == 2                      # retried once, at once
    assert result["problems"] == [] and result["transient"] == {"upload_post": 1}
    notice_conditions.sync(db)
    assert open_item(db, "cond:accounts") is None
    assert "being checked again" in accounts.status_line(db)
    assert accounts.refresh_if_due(db) is False                      # not due again before RECHECK_MINUTES
    age_result(db, 0.5)                                              # the next scheduled check, 30 min later
    assert accounts.cached(db)["due"]
    db.set_setting(accounts.ATTEMPT_SETTING, "0")
    assert main.recheck_accounts(db) is True
    assert stored(db)["transient"] == {"upload_post": 2}
    notice_conditions.sync(db)
    item = open_item(db, "cond:accounts")
    assert item and "Upload-Post could not be checked (Timeout)" in item["body"]


def test_p04_a_meta_outage_is_not_a_rejected_token(db, publishers):
    """Meta's 503 with an error body read as "META_ACCESS_TOKEN is rejected by Meta": a 5xx is the service's own
    outage, retried and said only when it repeats."""
    publishers.answers["meta"] = [{"_status": 503, "error": {"message": "Service temporarily unavailable"}}]
    result = accounts.check(db, force=True)
    assert publishers.asked.count("meta") == 2
    assert result["problems"] == [] and result["meta"]["valid"] is None
    result = accounts.check(db, force=True)
    assert result["problems"] == ["Meta account verification is unknown; retry Check accounts before publishing."]


def test_p04_control_a_reauth_finding_alarms_at_once(db, publishers):
    publishers.answers["users"] = [{"success": True, "profile": {"social_accounts": {
        "instagram": {"username": "ig", "reauth_required": True}, "facebook": {"username": "fb"}},
        "facebook_page_id": "page"}}]
    result = accounts.check(db, force=True)
    assert result["problems"] == ["Upload-Post needs you to re-authenticate: instagram."]
    assert publishers.asked.count("users") == 1                      # a finding is never retried
    notice_conditions.sync(db)
    assert "re-authenticate: instagram" in open_item(db, "cond:accounts")["body"]


def test_p04_control_a_rejected_meta_token_and_a_missing_account_alarm_at_once(db, publishers):
    publishers.answers["meta"] = [{"_status": 400, "error": {"message": "Invalid OAuth access token"}}]
    publishers.answers["users"] = [{"success": True, "profile": {"social_accounts": {
        "facebook": {"username": "fb"}}, "facebook_page_id": "page"}}]
    result = accounts.check(db, force=True)
    assert any("no instagram account connected" in p for p in result["problems"])
    assert any("META_ACCESS_TOKEN is rejected by Meta" in p for p in result["problems"])
    notice_conditions.sync(db)
    assert "META_ACCESS_TOKEN is rejected" in open_item(db, "cond:accounts")["body"]


def test_p04_the_daemon_registers_the_recheck_and_keeps_its_startup_and_0400_checks(daemon_env, db, publishers,
                                                                                    monkeypatch):
    """Production: the daemon's own job re-checks an old result; the startup check and the 04:00 forced check stay.
    A clean check closes the 04:00 check's own "Publishing accounts" item (P-03)."""
    real_bot, _ = make_bot(db, monkeypatch)
    co = main.PipelineCoordinator()
    co.db = db
    co.telegram_bot.notify = real_bot.notify                         # the notices land in the real panel
    co.telegram_bot.service_stopped = lambda: None
    main.main(["daemon", "--time", "07:00"])
    for t in [t for t in threading.enumerate() if t.name == "account-check"]:   # the startup check (kept)
        t.join(30)
    assert sorted(publishers.asked) == ["meta", "pages", "users"]
    jobs = FakeScheduler.instances[-1].jobs
    [recheck] = [f for f, t, k in jobs if t == "interval" and getattr(f, "__name__", "") == "account_rechecks"]
    assert [k["minutes"] for f, t, k in jobs if f is recheck] == [accounts.RECHECK_POLL_MINUTES]
    recheck()
    assert len(publishers.asked) == 3                                # fresh: nothing to do
    age_result(db, accounts.CHECK_HOURS + 4)
    db.set_setting(accounts.ATTEMPT_SETTING, "0")
    recheck()
    assert len(publishers.asked) == 6 and not accounts.cached(db)["stale"]
    nightly = next(f for f, t, _ in jobs if getattr(f, "__name__", "") == "improvement_cycle")
    publishers.answers["users"] = [{"success": True, "profile": {"social_accounts": {
        "instagram": {"username": "ig", "reauth_required": True}, "facebook": {"username": "fb"}},
        "facebook_page_id": "page"}}, {"success": True, "profile": {"social_accounts": {
            "instagram": {"username": "ig"}, "facebook": {"username": "fb"}}, "facebook_page_id": "page"}}]
    monkeypatch.setattr("src.improve.make_proposals", lambda db_: [])
    monkeypatch.setattr("src.improve.proposals", lambda db_, *a: [])
    nightly()                                                        # 04:00: forced, finds the re-auth
    assert len(publishers.asked) == 9
    assert "re-authenticate" in open_item(db, "accounts")["body"]
    nightly()                                                        # the next one is clean: its item is answered
    assert open_item(db, "accounts") is None


def test_p04_the_bot_only_process_starts_the_rechecks(monkeypatch, daemon_env):
    """Dev: `main.py bot` has no scheduler, so an old check stayed old until a restart or a tap."""
    started = []
    monkeypatch.setattr(main, "start_account_rechecks", lambda db_, stop=None: started.append(db_))
    main.PipelineCoordinator().telegram_bot.service_stopped = lambda: None   # the clean chat's shutdown step
    test_daemon_wiring._bot_mode(monkeypatch, daemon_env, False)
    assert len(started) == 1


def test_p04_the_bot_only_thread_rechecks_an_old_result(db, publishers):
    """Its thread asks the same re-check as the daemon's job, at once and then every RECHECK_POLL_MINUTES."""
    stop = threading.Event()
    thread = main.start_account_rechecks(db, stop)                   # the real thread: its first turn checks
    deadline = time.monotonic() + 30
    while not stored(db) and time.monotonic() < deadline:
        time.sleep(0.05)
    stop.set()
    thread.join(10)
    assert not thread.is_alive() and sorted(publishers.asked) == ["meta", "pages", "users"]


# ------------------------------------------------------------------------------------------------ P-03
class _Started(Exception):
    """The run went on past the step under test: the test stops it there."""


def test_p03_a_passing_preflight_closes_the_failed_ones_item(db, monkeypatch):
    """Dev: "Run not started: a pre-flight check failed" stayed after the 05:26 run passed its pre-flight."""
    co, bot, _ = coordinator(db, monkeypatch)
    verdict = {"all_passed": False,
               "details": {"ffprobe": {"passed": False, "required": True, "msg": "ffprobe missing"}}}
    co.health_checker = SimpleNamespace(voice_fallback=None, run_all=lambda **kw: verdict)

    def stop():
        raise _Started()
    co.lifecycle_manager = SimpleNamespace(purge_intermediate_assets=stop)
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "warn_shipped_changes"):
        monkeypatch.setattr(main, name, lambda *a, **k: [])
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)
    with pytest.raises(main.PreflightRefused):
        RUN_CYCLE(co, dry_run=True)
    item = open_item(db, "preflight")                                # control: a failing pre-flight raises it
    assert item["section"] == "needs" and "ffprobe missing" in item["body"]
    with pytest.raises(main.PreflightRefused):
        RUN_CYCLE(co, dry_run=True)
    assert open_item(db, "preflight")["count"] == 2                  # still failing: still open
    verdict.update(all_passed=True, details={"ffprobe": {"passed": True, "required": True, "msg": "ok"}})
    with pytest.raises(_Started):
        RUN_CYCLE(co, dry_run=True)
    assert open_item(db, "preflight") is None
    with db._conn() as conn:
        state = conn.execute("SELECT state FROM notifications WHERE dedupe_key = 'preflight'").fetchone()[0]
    assert state == "resolved"


def _named_run(co, db, monkeypatch, tmp_path, ready):
    from src import asset_pipeline
    monkeypatch.setattr(asset_pipeline, "ensure_pool", lambda topic, assets_dir=None, beats=None: ready["now"])
    monkeypatch.setattr(asset_pipeline, "not_ready_reason",
                        lambda tid, assets_dir=None: "not approved: 3 of 9 usable photos")
    co.health_checker = SimpleNamespace(voice_fallback=None, run_all=lambda **kw: {"all_passed": True, "details": {}})
    co.lifecycle_manager = SimpleNamespace(purge_intermediate_assets=lambda: None)
    co.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "warn_shipped_changes"):
        monkeypatch.setattr(main, name, lambda *a, **k: [])
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path / "output")

    def lock(*a, **k):
        raise _Started()   # the run has its topic and is about to be made
    monkeypatch.setattr("src.publication_lock.publication_lock", lock)


def test_p03_a_topics_not_started_item_reads_as_sentences_and_closes_when_the_topic_runs(db, monkeypatch, tmp_path):
    """Dev: "The Piri Reis Map was not started …" read "was not started not approved" on the list, and stayed while
    the topic ran later. Its title and topic are the heading, the reason a sentence; the topic's run closes it."""
    co, bot, _ = coordinator(db, monkeypatch)
    ready = {"now": False}
    _named_run(co, db, monkeypatch, tmp_path, ready)
    result = RUN_CYCLE(co, topic_id="02_topic", named=True, dry_run=True)
    assert result["status"] == "not_ready"
    item = open_item(db, "not-ready:02_topic")
    assert (item["title"], item["subject"]) == ("Photos not ready", "Topic 2")   # rc-notehead
    assert item["body"].startswith("Not started: its photo set is not ready (not approved: 3 of 9 usable photos). "
                                   "Nothing was made")
    assert "started not approved" not in notifications.plain(item["title"] + " " + item["body"])
    ready["now"] = True
    with pytest.raises(_Started):
        RUN_CYCLE(co, topic_id="02_topic", named=True, dry_run=True)
    assert open_item(db, "not-ready:02_topic") is None


def test_p03_a_topics_not_started_item_closes_once_its_photo_set_is_ready(db, monkeypatch, tmp_path):
    """The renderer's sync reads the set as production does (control.ready_pools): ready closes the item; not
    ready, or still being counted, keeps it."""
    from src import asset_pipeline
    co, bot, _ = coordinator(db, monkeypatch)
    _named_run(co, db, monkeypatch, tmp_path, {"now": False})
    RUN_CYCLE(co, topic_id="02_topic", named=True, dry_run=True)
    monkeypatch.setattr(control, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(control, "_READY_CACHE", {})
    pool = {"ready": False}
    monkeypatch.setattr(asset_pipeline, "pool_readiness",
                        lambda tid, assets_dir=None, beats=None: {"ready": pool["ready"], "pending": False,
                                                                   "usable": 9, "need": 9})

    def settle():
        notice_conditions.sync(db)
        deadline = time.monotonic() + 20
        while control.counting() and time.monotonic() < deadline:
            time.sleep(0.02)
        notice_conditions.sync(db)
    settle()
    assert open_item(db, "not-ready:02_topic") is not None           # control: not ready, it stays
    pool["ready"] = True
    control._READY_CACHE.clear()                                    # (its credits.json changed: counted again)
    settle()
    assert open_item(db, "not-ready:02_topic") is None


def test_p03_no_topic_ready_and_skipped_run_items_close_once_a_topic_can_be_picked(db, monkeypatch, tmp_path):
    from src import asset_pipeline
    co, bot, _ = coordinator(db, monkeypatch)
    monkeypatch.setattr(control, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(control, "_READY_CACHE", {})
    monkeypatch.setattr(asset_pipeline, "pool_readiness",
                        lambda tid, assets_dir=None, beats=None: {"ready": True, "pending": False,
                                                                   "usable": 9, "need": 9})
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'published'")
    main.say_queue_empty(bot, {"detail": "Every queued topic has been published."})
    main.say_queue_empty(bot, {"detail": "Every topic left waits for a timed-out review."})
    notice_conditions.sync(db)
    assert open_item(db, "queue-empty") and open_item(db, "run-skipped")   # control: nothing can be picked
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = 'queued' WHERE id = '01_topic'")
    _settle(db)                                                      # its photo set is ready (round 2: D1)
    assert open_item(db, "queue-empty") is None and open_item(db, "run-skipped") is None


def test_p03_run_scoped_items_close_when_the_run_leaves_their_state(db, monkeypatch):
    """A release-gate block once the run is re-rendered, an auto-approve refusal once its review is decided, an
    unlicensed-voice block once the run is posted, simulated or rejected."""
    co, bot, _ = coordinator(db, monkeypatch)
    for run in ("r_gate", "r_auto", "r_voice"):
        db.create_run(run, "01_topic")
    db.update_run("r_gate", "failed", error="Blocked at the release gate")
    db.record_approval("r_auto", "01_topic", 9)
    db.update_run("r_voice", "approved")
    co._alert("⛔ <b>Blocked at the release gate</b>", section="needs", key="gate:r_gate", run="r_gate")
    co._alert("🏛 <b>Auto-approve refused</b>", section="needs", key="autoapprove-illustration:r_auto", run="r_auto")
    co._alert("🛑 <b>Blocked: unlicensed voice</b>", section="needs", key="unlicensed:r_voice", run="r_voice")
    notice_conditions.sync(db)
    keys = ("gate:r_gate", "autoapprove-illustration:r_auto", "unlicensed:r_voice")
    assert all(open_item(db, k) for k in keys)                       # control: each cause still holds
    db.update_run("r_gate", "producing")
    db.update_approval_decision("r_auto", "approved")
    db.update_run("r_voice", "simulated")
    notice_conditions.sync(db)
    assert [k for k in keys if open_item(db, k)] == []


def test_p03_a_posting_pass_that_works_closes_the_posting_error(db, monkeypatch):
    co, bot, _ = coordinator(db, monkeypatch)
    main.say_posting_error(db, bot, RuntimeError("database is locked"))
    assert "database is locked" in open_item(db, "posting-error")["body"]
    main.say_posting_error(db, bot, None)
    assert open_item(db, "posting-error") is None


def test_p03_a_new_batch_closes_the_stopped_ones_item(db, monkeypatch):
    co, bot, _ = coordinator(db, monkeypatch)
    bot.notify("⚠️ Batch production stopped: the last episode did not finish cleanly.", group="needs",
               key="batch-stopped")
    assert open_item(db, "batch-stopped")
    refused = main.reserve_batch(db, 2, lambda: notifications.Outcome("busy", done=False), lambda: None)
    assert refused.done is False and open_item(db, "batch-stopped")   # control: refused, nothing new started
    main.reserve_batch(db, 2, lambda: notifications.Outcome("launched", done=True), lambda: None)
    assert open_item(db, "batch-stopped") is None


def test_p03_host_copies_matching_the_release_close_the_shipped_changes_item(db, monkeypatch):
    from src import host_state
    co, bot, _ = coordinator(db, monkeypatch)
    changed = ["data/host/music/library.json"]
    monkeypatch.setattr(host_state, "shipped_changed", lambda: changed)
    main.warn_shipped_changes(co)
    assert open_item(db, "shipped-changed")
    changed.clear()
    main.warn_shipped_changes(co)
    assert open_item(db, "shipped-changed") is None


def test_p03_a_settled_booking_closes_its_missed_slot_item(db, monkeypatch):
    co, bot, _ = coordinator(db, monkeypatch)
    db.create_run("r1", "01_topic")
    pid = db.add_scheduled_post("r1", "reel", datetime.now(UTC).isoformat(), [])
    co._alert("⏰ Missed the 09:00 slot for Topic 1 (the daemon was off or paused). Moved to 18:00.",
              section="needs", key=f"missed:{pid}")
    post = db.list_scheduled_posts(("pending",))[0]
    co._close_held_item(post)
    assert open_item(db, f"missed:{pid}")                            # control: still booked
    db.update_scheduled_post(pid, "published")
    co._close_held_item(post)
    assert open_item(db, f"missed:{pid}") is None


def test_p03_a_tiktok_booked_later_closes_its_not_booked_item(db, monkeypatch):
    co, bot, _ = coordinator(db, monkeypatch)
    co._alert("⚠️ <b>TikTok not booked</b> for Topic 1: boom.", section="needs", key="tiktok-not-booked:r1",
              run="r1")
    monkeypatch.setattr("src.posting_view.tiktok_standing", lambda db_, run_id: "live")
    assert co._book_tiktok_checked({"run_id": "r1"}, datetime.now(UTC)) == []
    assert open_item(db, "tiktok-not-booked:r1") is None


def test_p03_watchers_close_their_items_once_their_check_is_clean(db, monkeypatch):
    """Backups healthy again, MONETISED_PLATFORMS corrected, every Gemini model served again, no Graph date due."""
    from src import backup_health, graph_watch, music, provider_watch
    co, bot, _ = coordinator(db, monkeypatch)
    for key in ("backups", "monetised-platforms", "gemini-models", "graph-dates"):
        bot.notify(f"⚠️ <b>{key}</b> needs attention", group="needs", key=key)
    monkeypatch.setattr(backup_health, "health", lambda now_at=None: {"alerts": [], "line": "ok"})
    monkeypatch.setattr(config, "unknown_monetised_platforms", lambda: [])
    monkeypatch.setattr(provider_watch, "model_findings", lambda http=None: [
        {"setting": "GEMINI_MODEL", "model": "gemini-x", "state": "ok", "code": 200}])
    monkeypatch.setattr(graph_watch, "findings", lambda today=None: [])
    backup_health.notify_stale(db, bot)
    music.monetised_setting_notice(bot)
    provider_watch.notify_models(db, bot)
    graph_watch.notify_due(db, bot)
    assert [k for k in ("backups", "monetised-platforms", "gemini-models", "graph-dates") if open_item(db, k)] == []


def test_p03_control_watchers_keep_their_items_while_the_cause_holds(db, monkeypatch):
    from src import provider_watch
    co, bot, _ = coordinator(db, monkeypatch)
    bot.notify("⚠️ <b>gemini</b>", group="needs", key="gemini-models")
    monkeypatch.setattr(provider_watch, "model_findings", lambda http=None: [
        {"setting": "GEMINI_MODEL", "model": "gemini-x", "state": "no-answer", "code": 0}])
    provider_watch.notify_models(db, bot)
    assert open_item(db, "gemini-models")                            # no answer is no news: it stays


def test_p03_a_drafted_slot_closes_its_not_drafted_item(fb_setup, monkeypatch):
    """A Facebook text post's slot whose draft failed ("not drafted … tried again at the next pass") is answered once
    the next pass drafts it; the failed pass's item no longer stays beside the draft's own card."""
    import test_qf151_fb_text_posts as fbt

    from src import fb_text_post
    db = fb_setup
    bot, _ = make_bot(db, monkeypatch)
    fbt._run(db)
    fbt._checkers(monkeypatch)

    def down(*a, **k):
        raise RuntimeError("quota reached")
    monkeypatch.setattr(fbt.script_engine, "_structured", down)
    assert fb_text_post.plan_drafts(db, fbt.NOW, say=bot.notify) == []
    [key] = [k for k in _open_keys(db) if k.endswith(f"-slot:{fbt.MONDAY.date().isoformat()}")]
    assert "not drafted" in open_item(db, key)["title"]
    monkeypatch.setattr(fbt.script_engine, "_structured", fbt.Writer(fbt.F1_COPY))
    assert len(fb_text_post.plan_drafts(db, fbt.NOW, say=bot.notify)) == 1
    assert open_item(db, key) is None


def _open_keys(db):
    with db._conn() as conn:
        return [r[0] for r in conn.execute("SELECT dedupe_key FROM notifications WHERE state = 'open'")]


@pytest.fixture
def fb_setup(db, monkeypatch):
    """test_qf151_fb_text_posts' setup: text posts on, Monday F1 at 09:00, its fact sheet."""
    import test_qf151_fb_text_posts as fbt
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", ["mon:F1", "fri:F2"])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["tue", "wed", "thu"])
    monkeypatch.setattr("src.fact_sheet.load", lambda topic_id, max_age_days=0: json.loads(json.dumps(fbt.SHEET)))
    return db


# ------------------------------------------------------------------------------------------------ round 2 (review)
REAUTH = {"success": True, "profile": {"social_accounts": {
    "instagram": {"username": "ig", "reauth_required": True}, "facebook": {"username": "fb"}},
    "facebook_page_id": "page"}}


def _settle(db):
    """Two renderer syncs with the background photo-set count between them (control.ready_pools, wait=0)."""
    notice_conditions.sync(db)
    deadline = time.monotonic() + 20
    while control.counting() and time.monotonic() < deadline:
        time.sleep(0.02)
    notice_conditions.sync(db)


def test_r2_d1_no_topic_ready_stays_while_no_queued_topic_has_a_ready_photo_set(db, monkeypatch, tmp_path):
    """Production's variant: topics are queued but none has a ready pool, so the daily run found nothing to render.
    The item stays until one set is ready (it closed in the same render that showed it)."""
    from src import asset_pipeline
    co, bot, _ = coordinator(db, monkeypatch)
    monkeypatch.setattr(control, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(control, "_READY_CACHE", {})
    ready = set()
    monkeypatch.setattr(asset_pipeline, "pool_readiness",
                        lambda tid, assets_dir=None, beats=None: {"ready": tid in ready, "pending": False,
                                                                   "usable": 9, "need": 9})
    main.say_queue_empty(bot, {"detail": "No queued topic has an approved photo pool; see `python main.py assets "
                                         "review`."})
    _settle(db)
    assert open_item(db, "queue-empty") is not None and db.ranked_topics()   # queued, none ready: it stays
    ready.add("02_topic")
    control._READY_CACHE.clear()
    _settle(db)
    assert open_item(db, "queue-empty") is None


def test_r2_d2_a_timeout_never_erases_an_open_reauth(db, publishers, monkeypatch):
    """04:00 finds a re-auth; at 16:00 Upload-Post times out twice in a row. The finding and the nightly item stay;
    only a check that reads the service again (and finds it clean) answers them."""
    co, bot, _ = coordinator(db, monkeypatch)
    publishers.answers["users"] = [REAUTH]
    accounts.check(db, force=True)
    bot.notify("⚠️ <b>Publishing accounts</b>\n• Upload-Post needs you to re-authenticate: instagram.",
               group="needs", key="accounts")
    notice_conditions.sync(db)
    assert "re-authenticate: instagram" in open_item(db, "cond:accounts")["body"]
    publishers.answers["users"] = [requests.Timeout("read timed out")]
    for streak in (1, 2):
        result = accounts.check(db, force=True)
        assert "Upload-Post needs you to re-authenticate: instagram." in result["problems"]
        assert result["transient"] == {"upload_post": streak}
        notice_conditions.sync(db)
        assert "re-authenticate: instagram" in open_item(db, "cond:accounts")["body"]
        assert open_item(db, "accounts") is not None
    publishers.answers["users"] = [{"success": True, "profile": {"social_accounts": {
        "instagram": {"username": "ig"}, "facebook": {"username": "fb"}}, "facebook_page_id": "page"}}]
    assert accounts.check(db, force=True)["problems"] == []
    notice_conditions.sync(db)
    assert open_item(db, "cond:accounts") is None and open_item(db, "accounts") is None


def test_r2_d2_a_timeout_after_a_clean_check_does_not_answer_the_nightly_item(db, publishers, monkeypatch):
    co, bot, _ = coordinator(db, monkeypatch)
    bot.notify("⚠️ <b>Publishing accounts</b>\n• something", group="needs", key="accounts")
    publishers.answers["meta"] = [requests.ConnectionError("reset")]
    assert accounts.check(db, force=True)["problems"] == []          # first temporary error: no alarm
    assert open_item(db, "accounts") is not None                     # ... and no claim that all is well


def test_r2_s1_an_answer_of_another_shape_alarms_at_once(db, publishers):
    publishers.answers["pages"] = [[{"id": "page"}]]                 # a list where an object was
    result = accounts.check(db, force=True)
    assert "Upload-Post could not be checked (unexpected answer: AttributeError)." in result["problems"]
    assert publishers.asked.count("pages") == 1                      # not a temporary error: no retry
    notice_conditions.sync(db)
    assert "unexpected answer" in open_item(db, "cond:accounts")["body"]


def test_r2_s1_no_completed_check_for_two_check_periods_alarms(db, publishers, monkeypatch):
    """A check that raises every time writes nothing: once no check has completed for 2 x CHECK_HOURS, it says so."""
    accounts.check(db, force=True)
    age_result(db, accounts.CHECK_HOURS + 1)
    assert accounts.cached(db)["problems"] == []                     # old: checked again, no alarm yet
    age_result(db, 2 * accounts.CHECK_HOURS + 1)
    [said] = accounts.cached(db)["problems"]
    assert said.startswith("The account check has not completed since ") and "automatic check is failing" in said
    monkeypatch.setattr(accounts, "_upload_post", lambda: 1 / 0)    # every automatic check raises
    db.set_setting(accounts.ATTEMPT_SETTING, "0")
    assert main.recheck_accounts(db) is True
    notice_conditions.sync(db)
    assert "has not completed since" in open_item(db, "cond:accounts")["body"]


def test_r2_s1_temporary_errors_for_two_check_periods_alarm_as_not_completed(db, publishers):
    accounts.check(db, force=True)
    result = stored(db)
    result["reached_at"] = (datetime.now(UTC) - timedelta(hours=2 * accounts.CHECK_HOURS + 1)).isoformat()
    db.set_setting(accounts.SETTING, json.dumps(result))
    publishers.answers["meta"] = [requests.Timeout("t")]
    accounts.check(db, force=True)                                   # a temporary error: it did not reach Meta
    assert any("has not completed since" in p for p in accounts.cached(db)["problems"])


def _preflight_co(db, monkeypatch):
    co, bot, _ = coordinator(db, monkeypatch)
    verdict = {"all_passed": False, "details": {"services": {"passed": False, "required": True, "msg": "HTTP 401"}}}
    co.health_checker = SimpleNamespace(voice_fallback=None, run_all=lambda **kw: verdict)

    def stop():
        raise _Started()
    co.lifecycle_manager = SimpleNamespace(purge_intermediate_assets=stop)
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "warn_shipped_changes"):
        monkeypatch.setattr(main, name, lambda *a, **k: [])
    monkeypatch.setattr(main, "ping_healthcheck", lambda *a: None)

    def run(passing, **mode):
        verdict["all_passed"] = passing
        with pytest.raises(_Started if passing else main.PreflightRefused):
            RUN_CYCLE(co, **mode)
    return run


LIVE, DRY = {"require_live": True, "dry_run": False}, {"require_live": False, "dry_run": True}


def test_r2_s2_a_dry_pass_never_answers_a_live_preflight_failure(db, monkeypatch):
    run = _preflight_co(db, monkeypatch)
    run(False, **LIVE)                                               # the daemon's worker: live
    run(True, **DRY)                                                 # `main.py test`: dry
    assert open_item(db, "preflight") is not None
    run(False, **DRY)                                                # a dry failure meanwhile keeps it live
    run(True, **DRY)
    assert open_item(db, "preflight") is not None
    run(True, **LIVE)
    assert open_item(db, "preflight") is None


def test_r2_s2_a_dry_pass_answers_a_dry_failure(db, monkeypatch):
    """Dev: every run is dry, and its item came from a dry pre-flight: the next dry pass closes it."""
    run = _preflight_co(db, monkeypatch)
    run(False, **DRY)
    assert open_item(db, "preflight") is not None
    run(True, **DRY)
    assert open_item(db, "preflight") is None


def test_r2_s3_booked_later_closes_once_the_reel_booking_settles(db, monkeypatch):
    """missed:<run> ("approved too late for its slot, so it is booked for …") from the booking (main.py
    _book_reel): it stays while the Reel is booked and closes once it posts, is cancelled or expires."""
    co, bot, _ = coordinator(db, monkeypatch)
    db.create_run("r_late", "01_topic")
    pid = db.add_scheduled_post("r_late", "reel", datetime.now(UTC).isoformat(), [])
    co._alert("⏰ <b>Missed its first slot</b> (Mon 09:00): Topic 1 was approved too late for it, so it is booked "
              "for Tue 09:00.", section="needs", key="missed:r_late")
    notice_conditions.sync(db)
    assert open_item(db, "missed:r_late") is not None                # still booked
    db.update_scheduled_post(pid, "cancelled")
    notice_conditions.sync(db)
    assert open_item(db, "missed:r_late") is None


def test_r2_n1_a_timed_out_review_keeps_its_auto_approve_refusal(db, monkeypatch):
    co, bot, _ = coordinator(db, monkeypatch)
    db.create_run("r_auto", "01_topic")
    db.update_run("r_auto", "pending_approval")
    db.record_approval("r_auto", "01_topic", 9)
    co._alert("🏛 <b>Auto-approve refused</b>", section="needs", key="autoapprove-flash:r_auto", run="r_auto")
    db.update_approval_decision("r_auto", "timeout")
    notice_conditions.sync(db)
    assert open_item(db, "autoapprove-flash:r_auto") is not None     # it still waits (QF-70)
    db.reopen_approval("r_auto")
    db.update_approval_decision("r_auto", "rejected")
    notice_conditions.sync(db)
    assert open_item(db, "autoapprove-flash:r_auto") is None


def test_r2_n2_a_429_waits_its_retry_after_or_is_not_retried_at_once(db, publishers, monkeypatch):
    slept = []
    monkeypatch.setattr(accounts, "_sleep", slept.append, raising=False)
    publishers.answers["meta"] = [{"_status": 429, "_headers": {"Retry-After": "2"}}, {"username": "ig"}]
    assert accounts.check(db, force=True)["meta"]["valid"] is True
    assert slept == [2.0] and publishers.asked.count("meta") == 2
    publishers.answers["meta"] = [{"_status": 429, "_headers": {"Retry-After": "600"}}]
    result = accounts.check(db, force=True)
    assert slept == [2.0] and publishers.asked.count("meta") == 3   # too long to wait: the next check asks
    assert result["problems"] == [] and result["transient"] == {"meta": 1}


def test_r2_n3_a_forced_check_waits_for_the_automatic_one(db, publishers, monkeypatch):
    held = []
    monkeypatch.setattr(accounts, "_background", held.append)
    assert accounts.refresh_if_due(db) is True                       # the automatic check is in flight
    forced = threading.Thread(target=accounts.forced_check, args=(db,))
    forced.start()
    forced.join(0.5)
    assert forced.is_alive() and publishers.asked == []              # the start's check waits its turn
    held.pop()()
    forced.join(10)
    assert not forced.is_alive() and publishers.asked.count("users") == 2
