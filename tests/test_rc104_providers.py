"""rc104 (row 53): one broken network answer from the voice service (production's run 103: a ChunkedEncodingError, no
second try) held the run for a person. The voice request is now made three times, with a pause between, when the
network broke it and only then; a run it still stops is a provider outage: its topic waits for that run, which goes on
by itself.

Every request is a stand-in: nothing here reaches a network or sleeps."""
import base64
import io
import wave
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests

from src import audio_engine, autopilot, notifications, recovery
from src.audio_engine import AudioEngine, NoLicensedVoice, VoiceUnreachable
from src.llm import ProviderUnavailable
from tests.test_rc_llmfail_2026_12_07 import _coordinator
from tests.test_rc_llmfail_round2_2026_12_07 import _late

SCRIPT = "Deep under the plain a city waits."
PAID = {"tier": "creator", "status": "active", "used": 0, "limit": 100_000}


def _wav() -> bytes:
    held = io.BytesIO()
    with wave.open(held, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(b"\x00\x01" * 2400)
    return held.getvalue()


def _good(json):
    chars = list(json["text"])
    starts = [round(i * 0.04, 3) for i in range(len(chars))]
    data = {"audio_base64": base64.b64encode(_wav()).decode(),
            "alignment": {"characters": chars, "character_start_times_seconds": starts,
                          "character_end_times_seconds": [s + 0.04 for s in starts]}}
    return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: data)


def _refusal(status: int):
    def raise_for_status():
        raise requests.HTTPError(f"{status} Client Error", response=SimpleNamespace(status_code=status))
    return SimpleNamespace(status_code=status, raise_for_status=raise_for_status, json=lambda: {})


def _voice(monkeypatch, answers, quota=PAID):
    """An engine whose only licensed voice is ElevenLabs, answering with `answers` in turn (an exception is raised, a
    status is a refusal, None is a good take). Returns (engine, the requests made, the pauses asked for)."""
    answers, sent, pauses = list(answers), [], []

    def post(url, headers=None, json=None, timeout=None):
        sent.append(url)
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return _good(json) if answer is None else _refusal(answer)
    monkeypatch.setattr(audio_engine.requests, "post", post)
    monkeypatch.setattr(audio_engine, "VOICE_PREFER", "elevenlabs", raising=False)
    engine = AudioEngine(eleven_key="k" * 20, eleven_voice="v", azure_key="", azure_region="")
    engine.pause = pauses.append
    if quota is not None:
        engine.voice_quota = lambda: quota
    monkeypatch.setattr(AudioEngine, "_record_voice_usage", staticmethod(lambda *a, **k: None))
    return engine, sent, pauses


BROKEN = [requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead"),
          requests.ConnectionError("Connection reset by peer"), requests.Timeout("Read timed out")]


def test_two_broken_answers_and_then_a_good_one_are_one_voice_file_and_no_hold(monkeypatch, tmp_path):
    engine, sent, pauses = _voice(monkeypatch, [BROKEN[0], BROKEN[1], None])
    words = engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert len(sent) == 3 and pauses == [5.0, 20.0]            # a growing pause, never slept in a test
    assert [p.name for p in tmp_path.glob("voiceover*")] == ["voiceover.wav"] and len(words) == 7
    assert engine.last_provider == "elevenlabs" and engine.last_licensed is True


@pytest.mark.parametrize("status", [401, 402, 429])
def test_a_refusal_is_never_asked_again_and_is_no_outage(monkeypatch, tmp_path, status):
    engine, sent, pauses = _voice(monkeypatch, [status, None, None])
    with pytest.raises(NoLicensedVoice) as held:
        engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert len(sent) == 1 and pauses == [] and f"HTTP {status}" in str(held.value)
    assert not isinstance(held.value, ProviderUnavailable) and not (tmp_path / "voiceover.wav").exists()


def test_three_broken_answers_are_an_outage_not_a_missing_licence(monkeypatch, tmp_path):
    engine, sent, pauses = _voice(monkeypatch, BROKEN)
    with pytest.raises(VoiceUnreachable) as stopped:
        engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert len(sent) == 3 and pauses == [5.0, 20.0]
    assert not isinstance(stopped.value, NoLicensedVoice) and stopped.value.headline() == "ElevenLabs was unavailable"


@pytest.mark.parametrize("status", [400, 403, 422])
@pytest.mark.parametrize("reason", ["quota_exceeded", "not_authorized"])
def test_a_refusal_is_not_a_model_or_format_negotiation(monkeypatch, tmp_path, status, reason):
    engine, _, pauses = _voice(monkeypatch, [], quota={**PAID, "tier": "pro"})
    attempts = []

    def refuse(url, **kwargs):
        attempts.append((url, kwargs["json"]["model_id"]))
        response = _refusal(status)
        response.json = lambda: {"detail": {"status": reason}}
        return response

    monkeypatch.setattr(audio_engine.requests, "post", refuse)
    with pytest.raises(NoLicensedVoice, match=f"HTTP {status}"):
        engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert len(attempts) == 1 and not pauses
    assert not (tmp_path / "voiceover.wav").exists()


@pytest.mark.parametrize("status", [401, 402, 429])
@pytest.mark.parametrize("stage", ["plan", "take"])
def test_broken_refusal_body_cannot_undo_the_status(monkeypatch, tmp_path, status, stage):
    response = requests.Response()
    response.status_code = status
    error = requests.exceptions.ChunkedEncodingError("read failed", response=response)
    engine, sent, pauses = _voice(monkeypatch, [error, None], quota=None if stage == "plan" else PAID)
    asked = []

    def refuse(*args, **kwargs):
        asked.append(1)
        raise error

    monkeypatch.setattr(audio_engine.requests, "get", refuse)
    with pytest.raises(NoLicensedVoice):
        engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert not pauses and len(asked) == int(stage == "plan") and len(sent) == int(stage == "take")
    assert not (tmp_path / "voiceover.wav").exists()


@pytest.mark.parametrize("status,detail", [
    (403, {"status": "unsupported_model"}),
    (422, [{"loc": ["body", "model_id"], "msg": "Unsupported model", "type": "value_error"}]),
    (422, {"message": "Unsupported model"}),
])
def test_unsupported_model_uses_the_alternate_model_not_a_new_format(monkeypatch, tmp_path, status, detail):
    engine, _, pauses = _voice(monkeypatch, [])
    attempts = []

    def answer(url, **kwargs):
        attempts.append((url, kwargs["json"]["model_id"]))
        if len(attempts) > 1:
            return _good(kwargs["json"])
        response = _refusal(status)
        response.json = lambda: {"detail": detail}
        return response

    monkeypatch.setattr(audio_engine.requests, "post", answer)
    assert engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert not pauses and attempts == [(attempts[0][0], audio_engine.ELEVENLABS_MODEL),
                                       (attempts[0][0], audio_engine.ELEVENLABS_FALLBACK_MODEL)]


def test_quota_reason_overrides_option_hint(monkeypatch, tmp_path):
    engine, _, pauses = _voice(monkeypatch, [], quota={**PAID, "tier": "pro"})
    response = _refusal(400)
    response.json = lambda: {"detail": {"status": "invalid_output_format", "code": "quota_exceeded"}}
    attempts = []
    monkeypatch.setattr(audio_engine.requests, "post", lambda *a, **kw: attempts.append(1) or response)
    with pytest.raises(NoLicensedVoice, match="HTTP 400"):
        engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert len(attempts) == 1 and not pauses


def test_a_plan_the_network_hid_is_read_again_and_is_an_outage_too(monkeypatch, tmp_path):
    engine, sent, pauses = _voice(monkeypatch, [None], quota=None)
    asked = []

    def get(url, headers=None, timeout=None):
        asked.append(url)
        raise requests.ConnectionError("Connection reset by peer")
    monkeypatch.setattr(audio_engine.requests, "get", get)
    with pytest.raises(VoiceUnreachable):
        engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert len(asked) == 3 and pauses == [5.0, 20.0] and sent == []   # no take is bought on a plan nobody read
    # a plan the service refused to show (a key that is not valid) is its own word: one request, a hold for you
    asked.clear(), pauses.clear()
    monkeypatch.setattr(audio_engine.requests, "get", lambda url, **k: asked.append(url) or _refusal(401))
    with pytest.raises(NoLicensedVoice) as held:
        engine.generate_narration(SCRIPT, tmp_path / "voiceover.wav", licensed_only=True)
    assert len(asked) == 1 and pauses == [] and not isinstance(held.value, ProviderUnavailable)


def test_a_run_the_voice_service_did_not_answer_is_held_as_an_outage_and_goes_on_by_itself(db, tmp_path, monkeypatch):
    db.set_setting(autopilot.LIVE, "1")
    monkeypatch.setattr("src.release_info.release_label", lambda *a: "v104")
    engine, sent, _ = _voice(monkeypatch, BROKEN)

    def produce(topic, run_id, *a, **k):   # the script is checked and kept; the voice stage meets the broken line
        _late(tmp_path, run_id)
        engine.generate_narration(SCRIPT, tmp_path / run_id / "voiceover.wav", licensed_only=True)
    coord = _coordinator(db, tmp_path, monkeypatch, produce)
    with pytest.raises(VoiceUnreachable):
        coord.run_cycle("01_topic", auto_approve=False, dry_run=True, run_id="run_v")
    assert len(sent) == 3
    # one hold, the outage's: the topic waits for this run and is not made a second time
    assert db.outage_hold("01_topic") == "run_v" and db.get_topic_by_id("01_topic")["status"] == "queued"
    items = [i for i in notifications.open_items(db) if i["dedupe_key"] == "fail:run_v"]
    assert len(items) == 1 and items[0]["section"] == notifications.INFO      # nothing waits for a person
    text = notifications.plain(items[0]["title"] + " " + items[0]["body"])
    assert "ElevenLabs was unavailable" in text and "provider outage" in text and "Held: no licensed voice" not in text
    # ... and it goes on in place when it is due, script kept: never put back for a new, paid run
    row = recovery.record(db, "01_topic")
    assert (row["cause"], row["state"], row["run"]) == (recovery.PROVIDER, recovery.AGAIN, "run_v")
    now = datetime.now(UTC)
    assert recovery.direct(db, now) is None
    later = now + recovery.PROVIDER_WAITS[0] + timedelta(minutes=1)
    assert recovery.due_again(db, later) == []
    assert recovery.direct(db, later) == {"topic": "01_topic", "resume": "run_v"}
