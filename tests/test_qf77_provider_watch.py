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
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "up-fake-key")
    monkeypatch.setattr(config, "UPLOAD_POST_USER", "fake_profile")
    monkeypatch.setattr(config, "UPLOAD_POST_BASE_URL", "https://upload.example/api")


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


def test_upload_post_not_configured_is_not_probed(monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_POST_API_KEY", "")
    http = _Http(200, PROFILE)
    assert provider_watch.upload_post_probe(http) is None and http.asked == []


def _preflight(monkeypatch, upload_status, upload_body=PROFILE):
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
    return PreFlightHealthChecker().probe_live_services()


def test_preflight_passes_with_upload_post_reachable(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 200)
    assert ok and "Upload-Post profile fake_profile OK" in msg


def test_preflight_fails_on_a_refused_upload_post_key(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 401)
    assert not ok and "Upload-Post rejected the API key (HTTP 401)" in msg


def test_preflight_fails_when_upload_post_is_unreachable(upload_post, monkeypatch):
    ok, msg = _preflight(monkeypatch, 502, {})
    assert not ok and "Upload-Post did not answer (HTTP 502)" in msg


# ------------------------------------------------------------------ 2. weekly Gemini model-id check


class _Models:
    """Gemini models.get stand-in: ids in `served` answer 200, `refused` keys 403, the rest 404; `down` raises."""

    def __init__(self, served, refused=(), down=False):
        self.served, self.refused, self.down, self.asked = set(served), set(refused), down, []

    def get(self, url, headers=None, **kw):
        self.asked.append(url)
        if self.down:
            raise requests.ConnectionError()
        if headers.get("x-goog-api-key") in self.refused:
            return types.SimpleNamespace(status_code=403)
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
    assert ("Listen before approving" in payload["voice_note"]) is flagged
    allowed = main.PipelineCoordinator._auto_approve_allowed(me, "new", payload, True)
    assert allowed is (not flagged)
    if flagged:
        assert "narrator changed from azure to elevenlabs" in alerts[0] and "Listen to the voiceover" in alerts[0]
    else:
        assert alerts == []
