"""QF-78: the ElevenLabs narrator comes from data/voice/voices.json (no stock fallback), `health --live` and a real
run's pre-flight fail on a voice id that is not the manifest's narrator or that the account does not hold
(GET /v1/voices/{id}, QF-77's probe), the operator's blind listening record backs the narrator, and each take
records the voice it was made with."""
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from src import config
from src import narrator_manifest as nm
from src.ops import PreFlightHealthChecker

ROOT = Path(__file__).resolve().parent.parent
VOICES = ROOT / "data" / "voice" / "voices.json"
LISTENING = ROOT / "data" / "voice" / "listening"
NARRATOR = "Lw3t0NVPjUgkx9YLkoH0"          # candidate B of the blind listening, the production narrator
ALTERNATE = "1w3OV52WT559RUb0wB1h"
STOCK = "pNInz6obpgDQGcFmaJgB"             # the stock "Adam" default before QF-78


def manifest(tmp_path, rows):
    path = tmp_path / "voices.json"
    path.write_text(json.dumps({"voices": rows}), encoding="utf-8")
    return path


def test_the_manifest_names_the_listening_choice_as_narrator():
    assert nm.narrator(VOICES)["voice_id"] == NARRATOR
    assert nm.default_voice_id() == NARRATOR


def test_the_narrator_is_chosen_by_role_not_by_order(tmp_path):
    path = manifest(tmp_path, [{"role": "alternate", "voice_id": "other"}, {"role": "narrator", "voice_id": "chosen"}])
    assert nm.default_voice_id(path) == "chosen"


@pytest.mark.parametrize("rows", [[], [{"role": "alternate", "voice_id": "other"}],
                                  [{"role": "narrator", "voice_id": " padded "}],
                                  [{"role": "narrator", "voice_id": "a"}, {"role": "narrator", "voice_id": "b"}]])
def test_a_missing_or_ambiguous_narrator_has_no_stock_fallback(tmp_path, rows):
    path = manifest(tmp_path, rows)
    assert nm.default_voice_id(path) == ""
    assert nm.identity_problem(STOCK, path)


def test_the_configured_default_is_the_manifest_narrator(monkeypatch, tmp_path):
    # A fresh config module over an empty application root: no real .env is read.
    monkeypatch.setenv("RELIC_APP_ROOT", str(tmp_path))
    for value in (None, "", "  "):
        if value is None:
            monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)
        else:
            monkeypatch.setenv("ELEVENLABS_VOICE_ID", value)
        spec = importlib.util.spec_from_file_location("src._qf78_config", config.__file__,
                                                      submodule_search_locations=None)
        settings = importlib.util.module_from_spec(spec)
        settings.__package__ = "src"
        spec.loader.exec_module(settings)
        assert settings.ELEVENLABS_VOICE_ID == NARRATOR, value


def test_identity_problems_name_the_case():
    assert nm.identity_problem(NARRATOR) == ""
    assert "is not in the voice manifest" in nm.identity_problem(STOCK)
    assert "alternate voice, not the narrator" in nm.identity_problem(ALTERNATE)


def _live(monkeypatch, voice_id, voice_status=200):
    """Every credential a real run needs, with the network replaced: ElevenLabs Creator active, the voices endpoint
    answering `voice_status` for the configured id, Gemini answering 200."""
    for name, value in (("SCRIPT_ENGINE", "gemini"), ("GEMINI_FREE_API_KEY", "g-free"), ("GEMINI_API_KEY", ""),
                        ("TELEGRAM_BOT_TOKEN", "123:abc"), ("TELEGRAM_CHAT_ID", "456"),
                        ("TELEGRAM_APPROVER_IDS", [456]), ("UPLOAD_POST_API_KEY", "up"), ("UPLOAD_POST_USER", "u"),
                        ("AZURE_SPEECH_KEY", ""), ("AZURE_SPEECH_REGION", ""), ("ELEVENLABS_API_KEY", "el-key"),
                        ("ELEVENLABS_VOICE_ID", voice_id)):
        monkeypatch.setattr(config, name, value, raising=False)
    from src import audio_engine
    monkeypatch.setattr(audio_engine.AudioEngine, "voice_quota",
                        lambda self: {"tier": "creator", "status": "active", "used": 0, "limit": 100000})
    asked = []

    def get(url, **kwargs):
        asked.append(url)
        if "/v1/voices/" in url:
            status = voice_status if url.endswith("/" + voice_id) else 404
            return SimpleNamespace(status_code=status, json=lambda: {"name": "Relic & Riddle Narrator"})
        if "/uploadposts/users/" in url:   # QF-77: the configured Upload-Post profile answers
            return SimpleNamespace(status_code=200, json=lambda: {"success": True, "profile": {}})
        return SimpleNamespace(status_code=200, json=lambda: {})
    monkeypatch.setattr(requests, "get", get)
    for check in ("check_ffmpeg", "check_ffprobe", "check_disk_space", "check_fonts", "check_network"):
        monkeypatch.setattr(PreFlightHealthChecker, check, lambda self: (True, "stand-in"))
    return asked


def test_health_live_fails_when_the_id_is_not_in_voices_json(monkeypatch):
    _live(monkeypatch, STOCK)
    ok, message = PreFlightHealthChecker().check_live_credentials()
    assert not ok and "is not in the voice manifest" in message
    result = PreFlightHealthChecker().run_all(require_live=True)
    assert not result["all_passed"] and not result["details"]["credentials"]["passed"]


def test_health_live_fails_on_an_alternate_voice(monkeypatch):
    _live(monkeypatch, ALTERNATE)
    ok, message = PreFlightHealthChecker().check_live_credentials()
    assert not ok and "not the narrator" in message


def test_the_narrator_passes_and_its_voice_is_verified_on_the_account(monkeypatch):
    asked = _live(monkeypatch, NARRATOR)
    assert PreFlightHealthChecker().check_live_credentials() == (True, "Script, approval and publishing credentials configured")
    ok, message = PreFlightHealthChecker().probe_live_services()
    assert ok and f"ElevenLabs voice {NARRATOR} (Relic & Riddle Narrator) found" in message
    assert f"https://api.elevenlabs.io/v1/voices/{NARRATOR}" in asked


def test_health_live_fails_when_the_account_does_not_hold_the_voice(monkeypatch):
    _live(monkeypatch, NARRATOR, voice_status=404)
    ok, message = PreFlightHealthChecker().probe_live_services()
    assert not ok and f"ElevenLabs has no voice {NARRATOR} on this account (HTTP 404)" in message
    assert "No working commercially licensed voice" in message
    ok, message = PreFlightHealthChecker().probe_live_services(dry_run=True)   # no other voice: a dry run fails too
    assert not ok and f"ElevenLabs has no voice {NARRATOR}" in message


def test_a_key_without_voice_read_access_is_a_note_not_a_failure(monkeypatch):
    _live(monkeypatch, NARRATOR, voice_status=401)
    ok, message = PreFlightHealthChecker().probe_live_services()
    assert ok and f"ElevenLabs voice {NARRATOR} not verified (HTTP 401)" in message


def test_a_dry_run_pre_flight_does_not_require_the_narrator(monkeypatch):
    _live(monkeypatch, STOCK)
    ok, message = PreFlightHealthChecker().check_live_credentials(dry_run=True)
    assert "voice manifest" not in message


def test_the_listening_record_backs_the_narrator():
    assert nm.listening_problem() == ""
    validation = json.loads((LISTENING / "validation.json").read_text(encoding="utf-8"))
    review = json.loads((LISTENING / "review.json").read_text(encoding="utf-8"))
    assert validation["selected_candidate"] == review["preferred_candidate"] == "B"
    assert validation["selected_voice_id"] == NARRATOR and review["narrator_approved"] is True
    assert len(review["clips"]) == 9 and all(len(c["scores"]) == 3 for c in review["clips"])
    for clip in review["clips"]:                                   # the nine takes the operator heard, unchanged
        assert hashlib.sha256((LISTENING / clip["file"]).read_bytes()).hexdigest() == clip["audio_sha256"]
    means = {c: round(sum(x["scores"]["warmth"] for x in review["clips"] if x["candidate"] == c) / 3, 4) for c in "ABC"}
    assert means == {"A": 3.6667, "B": 4.6667, "C": 4.3333}


def test_a_changed_review_or_narrator_breaks_the_record(tmp_path):
    copy = tmp_path / "listening"
    shutil.copytree(LISTENING, copy)
    review = copy / "review.json"
    review.write_bytes(review.read_bytes().replace(b'"Natural"', b'"Robotic"', 1))
    assert "does not match its recorded hash" in nm.listening_problem(copy)
    other = manifest(tmp_path, [{"role": "narrator", "voice_id": ALTERNATE}])
    assert "the listening record chose " + NARRATOR in nm.listening_problem(LISTENING, other)


def test_the_pre_flight_fails_when_the_record_no_longer_backs_the_narrator(monkeypatch, tmp_path):
    _live(monkeypatch, ALTERNATE)
    monkeypatch.setattr(nm, "VOICES_FILE", manifest(tmp_path, [{"role": "narrator", "voice_id": ALTERNATE}]))
    monkeypatch.setattr(nm.identity_problem, "__defaults__", (nm.VOICES_FILE,))
    monkeypatch.setattr(nm.listening_problem, "__defaults__", (nm.LISTENING_DIR, nm.VOICES_FILE))
    ok, message = PreFlightHealthChecker().check_live_credentials()
    assert not ok and "the listening record chose " + NARRATOR in message


@pytest.mark.parametrize("engine, expected", [
    (SimpleNamespace(last_provider="elevenlabs", eleven_voice=NARRATOR, voice="en-US-BrianMultilingualNeural"),
     {"voice_id": NARRATOR}),
    (SimpleNamespace(last_provider="azure", eleven_voice=NARRATOR, voice="en-US-BrianMultilingualNeural"),
     {"voice_id": "en-US-BrianMultilingualNeural"}),
    (SimpleNamespace(last_provider="", eleven_voice=NARRATOR, voice="x"), {}),
])
def test_each_take_records_its_voice(engine, expected):
    import main
    assert main.voice_identity(engine) == expected


def test_the_voice_record_carries_the_identity():
    text = (ROOT / "main.py").read_text(encoding="utf-8")
    write = text[text.index('voice_path.write_text(json.dumps({"provider": self.audio_engine.last_provider'):]
    assert "**voice_identity(self.audio_engine)," in write[:200]


# ---------------------------------------------------------------- review Info: a start says a wrong narrator once

def _needs(db):
    from src import notifications
    return [i for i in notifications.open_items(db) if i["section"] == notifications.NEEDS]


def test_a_start_says_once_when_the_narrator_is_not_in_voices_json(db, monkeypatch):
    """The dev daemon runs dry, and a dry run never checks the narrator: its start files one Needs-you item."""
    import main
    from src import notifications
    from src.layout_repost import NEEDS_MARKS
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "sk_test_dummy")
    bot = main.PipelineCoordinator(db).telegram_bot

    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", NARRATOR)
    main.say_narrator_identity(db, bot)                                   # the reviewed narrator: nothing
    assert _needs(db) == []

    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", STOCK)
    main.say_narrator_identity(db, bot)
    main.say_narrator_identity(db, bot)                                   # a restart: replaced, never stacked
    items = _needs(db)
    assert [i["dedupe_key"] for i in items] == [main.NARRATOR_KEY]
    item = items[0]
    assert int(item["count"]) == 1
    assert str(item["emoji"]).startswith(NEEDS_MARKS) and item["title"] == "Narrator is not the reviewed voice"
    assert len(item["title"]) <= notifications.TITLE_LIMIT
    assert f"ELEVENLABS_VOICE_ID {STOCK} is not in the voice manifest" in item["body"]

    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", NARRATOR)
    main.say_narrator_identity(db, bot)                                   # set right: the item resolves itself
    assert _needs(db) == []

    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", STOCK)
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "")
    main.say_narrator_identity(db, bot)                                   # no ElevenLabs: its voice is not used
    assert _needs(db) == []


def test_the_start_notice_never_stops_a_start(db, monkeypatch):
    import inspect
    import sqlite3

    import main
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "sk_test_dummy")
    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", STOCK)

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    main.say_narrator_identity(db, SimpleNamespace(notify=locked))      # logged, not raised
    assert "except Exception" not in inspect.getsource(main.say_narrator_identity)


def test_both_services_say_it_at_their_start():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "say_narrator_identity(db, bot)" in source                  # the bot
    assert "say_narrator_identity(coordinator.db, bot)" in source      # the daemon


# ---------------------------------------------------------------- review O4: -text only where a sha256 binds the bytes

BOUND = ("data/voice/listening-plan.json", "data/voice/listening/review.json", "data/voice/listening/profile.json",
         "data/voice/listening/metadata-receipt.json")


def test_only_the_sha256_bound_receipts_keep_their_bytes_and_the_rest_are_lf():
    rules = [ln.split()[0] for ln in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
             if ln.startswith("data/voice/") and "-text" in ln.split()[1:]]
    assert sorted(rules) == sorted(BOUND)
    record = {p: p.read_text(encoding="utf-8", errors="replace").lower()
              for p in [ROOT / "data" / "voice" / "listening.md", *LISTENING.glob("*.json"), ROOT / BOUND[0]]}
    for rel in BOUND:                                                  # each one is bound by another receipt
        digest = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
        assert any(digest in text for path, text in record.items() if path != ROOT / rel), rel
    for name in ("blind-key.json", "capture-receipt.json", "manifest.json", "validation.json"):
        assert b"\r\n" not in (LISTENING / name).read_bytes(), name
    assert b"\r\n" not in (ROOT / "data" / "voice" / "listening.md").read_bytes()
