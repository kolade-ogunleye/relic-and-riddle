"""
tests/test_qf77_provider_watch.py
=================================
QF-77 (rescoped 2026-12-01): provider and ops watchdogs. Every HTTP call is a stand-in; no test reads the real .env
(temporary files with fake values only).
1. the Upload-Post probe in the live pre-flight: reachable, auth-failed or unreachable, said plainly;
2. the weekly Gemini model-id check: a retired or unknown id is one operator notice, not one per check;
3. env_sync takes a changed key at the next idle moment, never while a run or a daemon job holds a lease;
4. the narrator provider-change flag: a publication from before `voice_provider` is never "unknown -> provider".
"""
import types

import pytest
import requests

from src import config, env_sync, provider_watch

# ------------------------------------------------------------------ 1. Upload-Post probe


class _Http:
    """requests stand-in: answers `status` (or raises `error`) with `body`; records each URL asked."""

    def __init__(self, status=200, body=None, error=None):
        self.status, self.body, self.error, self.asked = status, body, error, []

    def get(self, url, **kw):
        self.asked.append(url)
        if self.error:
            raise self.error
        body = self.body
        return types.SimpleNamespace(status_code=self.status, json=lambda: body)


@pytest.fixture
def upload_post(monkeypatch):
    """Upload-Post configured with fake values; the retry's pause is recorded, never slept (the list it returns)."""
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "up-fake-key")
    monkeypatch.setattr(config, "UPLOAD_POST_USER", "fake_profile")
    monkeypatch.setattr(config, "UPLOAD_POST_BASE_URL", "https://upload.example/api")
    paused = []
    monkeypatch.setattr(provider_watch, "_sleep", paused.append)
    return paused


PROFILE = {"success": True, "profile": {"username": "fake_profile", "social_accounts": {}}}


def test_upload_post_reachable_is_a_note(upload_post):
    http = _Http(200, PROFILE)
    status, msg = provider_watch.upload_post_probe(http)
    assert status == provider_watch.REACHABLE and "fake_profile" in msg and "OK" in msg
    assert http.asked == ["https://upload.example/api/uploadposts/users/fake_profile"]


@pytest.mark.parametrize("code, words", [(401, "rejected the API key (HTTP 401)"),
                                         (403, "rejected the API key (HTTP 403)"),
                                         (404, "no profile fake_profile for this API key (HTTP 404)")])
def test_upload_post_auth_failed_says_why(upload_post, code, words):
    status, msg = provider_watch.upload_post_probe(_Http(code, {"message": "up-fake-key bad"}))
    assert status == provider_watch.AUTH_FAILED and words in msg
    assert "up-fake-key" not in msg   # a provider body is never repeated: it can echo the key


@pytest.mark.parametrize("http, words", [
    (_Http(error=requests.ConnectionError("up-fake-key")), "unreachable (ConnectionError)"),
    (_Http(error=requests.Timeout()), "unreachable (Timeout)"),
    (_Http(503, {}), "did not answer (HTTP 503)"),
    (_Http(200, {"success": False}), "not a profile"),
    (_Http(200, ["x"]), "not a profile")])
def test_upload_post_unreachable_says_why(upload_post, http, words):
    status, msg = provider_watch.upload_post_probe(http)
    assert status == provider_watch.UNREACHABLE and words in msg and "up-fake-key" not in msg


class _Seq(_Http):
    """Answers each status of `statuses` in turn (a profile body for 200)."""

    def __init__(self, *statuses):
        super().__init__()
        self.statuses = list(statuses)

    def get(self, url, **kw):
        self.asked.append(url)
        status = self.statuses.pop(0)
        if isinstance(status, Exception):
            raise status
        return types.SimpleNamespace(status_code=status, json=lambda: PROFILE if status == 200 else {})


@pytest.mark.parametrize("first", [503, 429, requests.Timeout()])
def test_a_passing_unreachable_answer_is_asked_once_more(upload_post, first):
    http = _Seq(first, 200)
    status, _ = provider_watch.upload_post_probe(http)
    assert status == provider_watch.REACHABLE and len(http.asked) == 2
    assert len(upload_post) == 1 and 5 <= upload_post[0] <= 10   # one pause of 5 to 10 s between the two


def test_a_lasting_unreachable_answer_is_asked_twice_then_said(upload_post):
    http = _Seq(503, 502)
    status, msg = provider_watch.upload_post_probe(http)
    assert status == provider_watch.UNREACHABLE and "HTTP 502" in msg and len(http.asked) == 2


@pytest.mark.parametrize("code", [401, 403, 404])
def test_a_refused_key_is_never_retried(upload_post, code):
    http = _Seq(code, 200)
    status, _ = provider_watch.upload_post_probe(http)
    assert status == provider_watch.AUTH_FAILED and len(http.asked) == 1 and upload_post == []


def test_upload_post_not_configured_is_not_probed(monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "")
    http = _Http(200, PROFILE)
    assert provider_watch.upload_post_probe(http) is None and http.asked == []


def _preflight(monkeypatch, upload_status, upload_body=PROFILE, dry_run=False):
    """The live pre-flight with Azure on a declared paid tier answering 200, Gemini answering 200, and Upload-Post
    answering `upload_status` (all stand-ins)."""
    from src.ops import PreFlightHealthChecker
    for name, value in (("AZURE_SPEECH_KEY", "a" * 32), ("AZURE_SPEECH_REGION", "eastus"), ("AZURE_SPEECH_TIER", "S0"),
                        ("ELEVENLABS_API_KEY", ""), ("GEMINI_FREE_API_KEY", "g-free"), ("GEMINI_API_KEY", "")):
        monkeypatch.setattr(config, name, value, raising=False)

    def get(url, **kw):
        if "/uploadposts/users/" in url:
            return types.SimpleNamespace(status_code=upload_status, json=lambda: upload_body)
        return types.SimpleNamespace(status_code=200, json=dict)
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", lambda url, **kw: types.SimpleNamespace(status_code=200, json=dict))
    return PreFlightHealthChecker().probe_live_services(dry_run=dry_run)


def test_preflight_passes_with_upload_post_reachable(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 200)
    assert ok and "Upload-Post profile fake_profile OK" in msg


def test_preflight_fails_on_a_refused_upload_post_key(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 401)
    assert not ok and "Upload-Post rejected the API key (HTTP 401)" in msg


def test_preflight_fails_when_upload_post_is_unreachable(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 502, {})
    assert not ok and "Upload-Post did not answer (HTTP 502)" in msg and len(upload_post) == 1   # after its retry


def test_a_dry_runs_preflight_notes_an_unreachable_upload_post(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 502, {}, dry_run=True)   # a dry run publishes nothing
    assert ok and "Upload-Post did not answer (HTTP 502)" in msg


def test_a_dry_runs_preflight_still_fails_on_a_refused_upload_post_key(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 401, dry_run=True)
    assert not ok and "Upload-Post rejected the API key (HTTP 401)" in msg


# ------------------------------------------------------------------ 2. weekly Gemini model-id check


class _Models:
    """Gemini models.get stand-in: ids in `served` answer 200, `refused` keys `refused_code`, the rest 404; `down`
    raises."""

    def __init__(self, served, refused=(), down=False, refused_code=403):
        self.served, self.refused, self.down, self.asked = set(served), set(refused), down, []
        self.refused_code = refused_code

    def get(self, url, headers=None, **kw):
        self.asked.append(url)
        if self.down:
            raise requests.ConnectionError()
        if headers.get("x-goog-api-key") in self.refused:
            return types.SimpleNamespace(status_code=self.refused_code)
        model = url.rsplit("/", 1)[-1]
        return types.SimpleNamespace(status_code=200 if model in self.served else 404)


class _Db:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key):
        return self.settings.get(key)

    def set_setting(self, key, value):
        self.settings[key] = value


class _Bot:
    def __init__(self):
        self.said = []

    def notify(self, text, group=None, key=None, **kw):
        self.said.append((text, group, key))
        return True


@pytest.fixture
def models(monkeypatch):
    for name, value in (("GEMINI_FREE_API_KEY", "g-free"), ("GEMINI_API_KEY", "g-paid"),
                        ("FREE_WRITER_MODEL", "gemini-writer"), ("FREE_CHECKER_MODEL", "gemini-checker"),
                        ("FREE_LIGHT_MODEL", ""), ("GEMINI_MODEL", "gemini-paid")):
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


ALL = {"gemini-writer", "gemini-checker", "gemini-paid"}


def test_each_configured_model_is_checked_on_its_own_key(models):
    http = _Models(ALL)
    found = provider_watch.model_findings(http)
    assert {(f["setting"], f["model"], f["state"]) for f in found} == {
        ("GEMINI_FREE_API_KEY", "gemini-checker", "ok"), ("GEMINI_FREE_API_KEY", "gemini-writer", "ok"),
        ("GEMINI_API_KEY", "gemini-paid", "ok")}
    assert all(u.startswith(provider_watch.GEMINI) for u in http.asked)


def test_a_retired_model_is_one_notice_not_one_per_check(models):
    db, bot = _Db(), _Bot()
    http = _Models(ALL - {"gemini-checker"})
    lines = provider_watch.notify_models(db, bot, http)
    assert len(bot.said) == 1 and lines and "gemini-checker" in lines[0] and "retired or unknown" in lines[0]
    text, group, key = bot.said[0]
    assert group == "needs" and key == "gemini-models" and "gemini-checker" in text
    for _ in range(3):   # the next weekly checks: still retired, said once
        assert provider_watch.notify_models(db, bot, http) == []
    assert len(bot.said) == 1


def test_no_answer_says_nothing_and_keeps_what_was_said(models):
    db, bot = _Db(), _Bot()
    provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-paid"}))
    assert provider_watch.notify_models(db, bot, _Models(ALL, down=True)) == []   # network down: no information
    assert provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-paid"})) == []   # still the same problem
    assert len(bot.said) == 1


def test_a_fixed_model_is_forgotten_so_a_later_retirement_is_said(models):
    db, bot = _Db(), _Bot()
    provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-writer"}))
    assert provider_watch.notify_models(db, bot, _Models(ALL)) == [] and len(bot.said) == 1
    assert provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-writer"}))
    assert len(bot.said) == 2


def test_a_refused_key_is_said(models):
    db, bot = _Db(), _Bot()
    lines = provider_watch.notify_models(db, bot, _Models(ALL, refused={"g-paid"}))
    assert lines == ["GEMINI_API_KEY was refused when checking gemini-paid (HTTP 403)"]


def test_a_key_answered_400_is_refused_not_a_retired_model(models):
    # Gemini answers an invalid or deleted key with HTTP 400 (API_KEY_INVALID); an unknown id is 404
    lines = provider_watch.notify_models(_Db(), _Bot(), _Models(ALL, refused={"g-paid"}, refused_code=400))
    assert lines == ["GEMINI_API_KEY was refused when checking gemini-paid (HTTP 400)"]


def test_a_new_problem_relists_every_lasting_one(models):
    db, bot = _Db(), _Bot()
    provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-checker"}))
    lines = provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-checker", "gemini-paid"}))
    assert len(lines) == 1 and "gemini-paid" in lines[0]          # the new one, returned
    text = bot.said[-1][0]   # the clean chat replaces the open notice in place: it must still name the first
    assert "gemini-checker" in text and "🆕 gemini-paid" in text and "🆕 gemini-checker" not in text
    assert provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-checker", "gemini-paid"})) == []
    assert len(bot.said) == 2


def test_the_weekly_check_is_due_when_never_answered_or_over_a_week_old(models):
    from datetime import UTC, datetime, timedelta
    db, bot = _Db(), _Bot()
    assert provider_watch.model_check_due(db)                                     # never checked
    provider_watch.notify_models(db, bot, _Models(ALL, down=True))
    assert provider_watch.model_check_due(db)                                     # no answer is no check
    provider_watch.notify_models(db, bot, _Models(ALL))
    assert not provider_watch.model_check_due(db)
    now = datetime.now(UTC)
    assert not provider_watch.model_check_due(db, now + timedelta(days=6))
    assert provider_watch.model_check_due(db, now + timedelta(days=8))            # down across the slot
    db.settings[provider_watch.MODEL_CHECKED_KEY] = "garbage"
    assert provider_watch.model_check_due(db)
    assert provider_watch.model_check_due(types.SimpleNamespace()) is False   # unreadable: never breaks a start


def test_the_daemon_catches_up_a_missed_weekly_check_at_start():
    import inspect

    import main
    source = inspect.getsource(main)
    at = source.index("scheduler.add_job(weekly_model_check, CronTrigger(")
    block = source[at:at + 700]
    assert "if model_check_due(coordinator.db):" in block
    assert "scheduler.add_job(weekly_model_check, next_run_time=datetime.now(UTC))" in block


def test_an_undelivered_notice_is_tried_again(models):
    db, bot = _Db(), _Bot()
    bot.notify = lambda text, **kw: False
    assert provider_watch.notify_models(db, bot, _Models(ALL - {"gemini-paid"})) == []
    bot2 = _Bot()
    assert provider_watch.notify_models(db, bot2, _Models(ALL - {"gemini-paid"})) and len(bot2.said) == 1


def test_the_daemon_schedules_the_model_check_weekly():
    import inspect

    import main
    source = inspect.getsource(main)
    at = source.index("def weekly_model_check")
    block = source[at:at + 900]
    assert "provider_watch.notify_models(coordinator.db, bot)" in block
    assert "scheduler.add_job(weekly_model_check, CronTrigger(day_of_week=" in block


# ------------------------------------------------------------------ 3. env_sync at the next idle lease

KEY = env_sync.LIVE_CREDENTIALS[0]


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    """A temporary .env with fake values; the running key came from a .env (ENV_FILE_KEYS) as old-fake."""
    path = tmp_path / ".env"
    path.write_text(f"{KEY}=new-fake-value\n", encoding="utf-8")
    monkeypatch.setattr(config, KEY, "old-fake-value")
    monkeypatch.setattr(config, "ENV_FILE_KEYS", {KEY})
    monkeypatch.setenv(KEY, "old-fake-value")
    return path


def test_a_changed_key_waits_while_a_run_holds_the_lease(env_file):
    assert env_sync.pick_up_credentials(env_file, idle=lambda: False) == []
    assert getattr(config, KEY) == "old-fake-value"


def test_a_changed_key_is_applied_at_idle(env_file):
    import os
    assert env_sync.pick_up_credentials(env_file, idle=lambda: True) == [KEY]
    assert getattr(config, KEY) == "new-fake-value" and os.environ[KEY] == "new-fake-value"


def test_a_deferred_key_is_applied_at_the_first_idle_check_after(env_file):
    busy = [True, True, False]
    seen = []
    for state in busy:
        seen.append(env_sync.pick_up_credentials(env_file, idle=lambda s=state: not s))
        if state:
            assert getattr(config, KEY) == "old-fake-value"
    assert seen == [[], [], [KEY]] and getattr(config, KEY) == "new-fake-value"
    assert env_sync.pick_up_credentials(env_file, idle=lambda: True) == []   # once taken, nothing more to do


def test_without_an_idle_check_a_changed_key_waits_and_a_failing_check_is_busy(env_file):
    assert env_sync.pick_up_credentials(env_file) == []

    def broken():
        raise RuntimeError("db locked")
    assert env_sync.pick_up_credentials(env_file, idle=broken) == []
    assert getattr(config, KEY) == "old-fake-value"


def test_an_empty_key_is_still_taken_at_once(env_file, monkeypatch):
    monkeypatch.setattr(config, KEY, "")
    assert env_sync.pick_up_credentials(env_file, idle=lambda: False) == [KEY]
    assert getattr(config, KEY) == "new-fake-value"


def test_a_key_from_the_real_environment_is_never_replaced(env_file, monkeypatch):
    monkeypatch.setattr(config, "ENV_FILE_KEYS", set())
    assert env_sync.pick_up_credentials(env_file, idle=lambda: True) == []
    assert getattr(config, KEY) == "old-fake-value"


def test_a_duplicated_key_reads_as_start_up_reads_it_with_no_flip_flop(tmp_path, monkeypatch):
    import os
    path = tmp_path / ".env"
    path.write_text(f"{KEY}=fake-first\n{KEY}=fake-second\n", encoding="utf-8")
    at_start = config.read_env_file(path)[KEY]          # what the daemon started with (the first line counts)
    assert at_start == "fake-first"
    monkeypatch.setattr(config, KEY, at_start)
    monkeypatch.setattr(config, "ENV_FILE_KEYS", {KEY})
    monkeypatch.setenv(KEY, at_start)
    for _ in range(3):   # idle ticks: nothing to take, no "Now in use" notice
        assert env_sync.pick_up_credentials(path, idle=lambda: True) == []
    assert getattr(config, KEY) == "fake-first" and os.environ[KEY] == "fake-first"


def test_leases_held_reads_the_daemon_leases(db):
    import main
    assert main.leases_held(db) == []
    with main.busy_lease(db, main.PRODUCTION_LEASE):
        assert main.leases_held(db) == [main.PRODUCTION_LEASE]
    assert main.leases_held(db) == []
    assert main.leases_held(types.SimpleNamespace()) == ["unknown"]   # unreadable: busy


def test_the_daemon_passes_the_idle_check():
    import inspect

    import main
    source = inspect.getsource(main)
    at = source.index("def pick_up_credentials():")
    block = source[at:at + 700]
    assert "take(idle=lambda: not run_lock.locked() and not leases_held(coordinator.db))" in block


# ------------------------------------------------------------------ 4. provider-change review flag


def _published(db, run_id, payload, status="published"):
    db.create_run(run_id, "01_topic")
    db.update_run(run_id, "published", script_payload=payload)
    db.record_publication("01_topic", run_id, "instagram", status, {})


def test_a_legacy_publication_without_voice_provider_is_not_a_change(db):
    _published(db, "old", {"title": "t", "voice_note": "🎙️ Voice: Azure (🟢 Commercially Licensed)"})
    assert provider_watch.voice_provider_change(db, "new", "elevenlabs") is None


def test_the_same_provider_is_not_a_change(db):
    _published(db, "old", {"voice_provider": "elevenlabs"})
    assert provider_watch.voice_provider_change(db, "new", "elevenlabs") is None


def test_a_real_provider_change_is_flagged(db):
    _published(db, "old", {"voice_provider": "azure"})
    assert provider_watch.voice_provider_change(db, "new", "elevenlabs") == {"previous": "azure",
                                                                            "current": "elevenlabs"}


def test_only_the_latest_real_publication_counts(db):
    _published(db, "older", {"voice_provider": "azure"})
    _published(db, "sim", {"voice_provider": "edge"}, status="simulated")   # a dry run is no publication
    _published(db, "newer", {"voice_provider": "elevenlabs"})
    assert provider_watch.voice_provider_change(db, "new", "elevenlabs") is None
    assert provider_watch.voice_provider_change(db, "newer", "elevenlabs") == {"previous": "azure",
                                                                              "current": "elevenlabs"}


def test_no_publication_or_unknown_provider_is_not_a_change(db):
    assert provider_watch.voice_provider_change(db, "new", "elevenlabs") is None
    _published(db, "old", {"voice_provider": "azure"})
    assert provider_watch.voice_provider_change(db, "new", "unknown") is None


def _coordinator(db):
    alerts = []
    return types.SimpleNamespace(db=db, _alert=alerts.append), alerts


@pytest.mark.parametrize("previous, flagged", [(None, False), ("elevenlabs", False), ("azure", True)])
def test_the_run_payload_and_auto_approve_follow_the_flag(db, previous, flagged):
    import main
    _published(db, "old", {"title": "t"} if previous is None else {"voice_provider": previous})
    me, alerts = _coordinator(db)
    db.create_run("new", "01_topic")
    payload = {"voice_note": "🎙️ Voice: Elevenlabs (🟢 Commercially Licensed)"}
    main.PipelineCoordinator._note_voice_provider(me, "new", payload, "elevenlabs")
    assert payload["voice_provider"] == "elevenlabs"
    assert ("voice_provider_review" in payload) is flagged
    assert payload["voice_note"] == "🎙️ Voice: Elevenlabs (🟢 Commercially Licensed)"   # never appended to
    allowed = main.PipelineCoordinator._auto_approve_allowed(me, "new", payload, True)
    assert allowed is (not flagged)
    if flagged:
        assert "narrator changed from Azure Speech to ElevenLabs" in alerts[0] and "Listen to the voiceover" in alerts[0]
    else:
        assert alerts == []


# ------------------------------------------------------------------ 5. the change line on every review surface

CHANGE = {"previous": "azure", "current": "elevenlabs"}
CHANGE_LINE = "Listen before approving:</b> the narrator changed from Azure Speech to ElevenLabs."


def test_the_change_line_uses_display_names():
    assert provider_watch.voice_change_line(CHANGE) == ("⚠️ Listen before approving: the narrator changed from "
                                                        "Azure Speech to ElevenLabs.")
    assert provider_watch.voice_change_line(None) == "" and provider_watch.voice_change_line({}) == ""
    assert provider_watch.voice_name("edge-tts") == "Edge TTS" and provider_watch.voice_name("other") == "Other"


@pytest.mark.parametrize("voice", [{"provider": "azure", "licensed": True},          # the QF-127 overclaim shown
                                   {"provider": "elevenlabs", "licensed": True}])    # the saved voice note shown
def test_the_live_card_shows_the_change_line_whatever_the_voice_line(db, tmp_path, monkeypatch, voice):
    from src.telegram_bot import TelegramApprovalBot
    from tests.test_qf127_voice_licence_gate import FLAG, old_master
    payload = old_master(db, tmp_path, monkeypatch, voice)
    payload["voice_provider_review"] = CHANGE
    card = TelegramApprovalBot.format_card_text(payload, "r1")
    assert CHANGE_LINE in card and card.count("Listen before approving") == 1
    assert (FLAG in card) is (voice["provider"] == "azure")


def test_the_v2_findings_keep_the_change_line_beside_the_overclaim(db, tmp_path, monkeypatch):
    from src.voice_licence import overclaim_flag
    from tests.test_ui02_receipt_and_v2_card import fixture_run, offline_bot
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", True)
    bot, _ = offline_bot(db, monkeypatch)
    root, payload, report = fixture_run(db, tmp_path, monkeypatch)
    payload["voice_provider_review"] = CHANGE
    blocks = bot._v2_review_plan(root.name, payload, report, root)["blocks"]
    findings = next(b for b in blocks if b.get("summary", "").startswith("🔎 Findings"))
    said = [item["blocks"][0]["text"] for item in findings["blocks"][0]["items"]]
    flag = overclaim_flag({"provider": "azure", "licensed": True})
    assert flag in said and provider_watch.voice_change_line(CHANGE) in said   # the real run is an Azure overclaim


def test_the_review_panel_keeps_the_change_line_beside_the_overclaim(db, tmp_path, monkeypatch):
    from tests import test_ui01e_review_panel as panel
    from tests.test_qf127_voice_licence_gate import panel_review
    made = panel.a_review

    def with_change(db, tmp_path, monkeypatch, run_id, **kw):   # the run's saved payload, as the voice stage leaves it
        root, payload = made(db, tmp_path, monkeypatch, run_id, **kw)
        payload["voice_provider_review"] = CHANGE
        db.update_run(run_id, "pending_approval", script_payload=payload)
        return root, payload
    monkeypatch.setattr(panel, "a_review", with_change)
    text, _, _ = panel_review(db, tmp_path, monkeypatch, None)   # the real run: an Azure take saved as licensed
    notes = text.split("Notes to check", 1)[1].split("• ")
    assert "Voice not commercially licensed" in text
    assert notes[2].startswith("⚠️ Listen before approving: the narrator changed from Azure Speech to ElevenLabs.")
