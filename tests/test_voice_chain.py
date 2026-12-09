import numpy as np
import pytest

from src.audio_engine import AudioEngine, NoLicensedVoice

WORDS = [{"word": "Hi", "start": 0.0, "dur": 0.3}]


def engine(monkeypatch, tier=None, eleven_ok=True, azure=True, azure_ok=True):
    eng = AudioEngine(eleven_key="k" * 20, eleven_voice="v",
                      azure_key=("a" * 20) if azure else "", azure_region="eastus" if azure else "")
    calls = []
    monkeypatch.setattr(eng, "voice_quota", lambda: {"tier": tier} if tier else None)

    def eleven(text, out):
        calls.append("elevenlabs")
        if not eleven_ok:
            raise RuntimeError("down")
        return WORDS

    def az(text, out):
        calls.append("azure")
        if not azure_ok:
            raise RuntimeError("quota")
        return WORDS

    async def edge(text, out):
        calls.append("edge-tts")
        return WORDS
    monkeypatch.setattr(eng, "_generate_elevenlabs", eleven)
    monkeypatch.setattr(eng, "_generate_azure", az)
    monkeypatch.setattr(eng, "_generate_edge_tts", edge)
    return eng, calls


def test_paid_elevenlabs_is_used_and_licensed(monkeypatch, tmp_path):
    eng, calls = engine(monkeypatch, tier="starter")
    eng.generate_narration("x", tmp_path / "v.mp3", licensed_only=True)
    assert calls == ["elevenlabs"] and eng.last_licensed


def test_free_elevenlabs_is_skipped_in_real_runs(monkeypatch, tmp_path):
    eng, calls = engine(monkeypatch, tier="free")
    with pytest.raises(NoLicensedVoice):   # QF-127: Azure's free tier is no licensed fallback (decisions QF-127, A)
        eng.generate_narration("x", tmp_path / "v.mp3", licensed_only=True)
    assert calls == [] and eng.last_provider == "" and "Free plan" in eng.fallback_reason


def test_free_elevenlabs_is_fine_for_test_runs_but_marked_unlicensed(monkeypatch, tmp_path):
    eng, calls = engine(monkeypatch, tier="free")
    eng.generate_narration("x", tmp_path / "v.mp3")
    assert calls == ["elevenlabs"] and not eng.last_licensed


def test_elevenlabs_failure_falls_back_to_azure(monkeypatch, tmp_path):
    eng, calls = engine(monkeypatch, tier="creator", eleven_ok=False)
    with pytest.raises(NoLicensedVoice):   # QF-127: a real run never falls back to Azure's free tier
        eng.generate_narration("x", tmp_path / "v.mp3", licensed_only=True)
    assert calls == ["elevenlabs"] and not eng.last_licensed


def test_no_licensed_voice_stops_a_real_run(monkeypatch, tmp_path):
    eng, calls = engine(monkeypatch, tier="free", azure_ok=False)
    with pytest.raises(NoLicensedVoice):
        eng.generate_narration("x", tmp_path / "v.mp3", licensed_only=True)
    assert "edge-tts" not in calls


def test_edge_tts_only_in_test_runs(monkeypatch, tmp_path):
    eng, calls = engine(monkeypatch, tier="creator", eleven_ok=False, azure=False)

    def run(coro):  # asyncio's Windows event loop opens a local socket pair, which the test guard blocks
        try:
            coro.send(None)
        except StopIteration as done:
            return done.value
    monkeypatch.setattr("src.audio_engine.asyncio.run", run)
    eng.generate_narration("x", tmp_path / "v.mp3")
    assert calls == ["elevenlabs", "edge-tts"] and not eng.last_licensed


def test_azure_multiword_boundaries_split_into_words():
    from src.audio_engine import split_boundary
    words = split_boundary("In 1963", 0.05, 1.5)
    assert [w["word"] for w in words] == ["In", "1963"]
    assert words[0]["start"] == 0.05 and abs(words[-1]["start"] + words[-1]["dur"] - 1.55) < 1e-9
    single = split_boundary("tunnel", 2.0, 0.4)
    assert len(single) == 1 and single[0]["word"] == "tunnel" and abs(single[0]["dur"] - 0.4) < 1e-9


def test_elevenlabs_quota_exhausted_routes_to_azure(monkeypatch, tmp_path):
    eng = AudioEngine(eleven_key="k" * 20, eleven_voice="v",
                      azure_key="a" * 20, azure_region="eastus")
    calls = []
    # Only 50 characters remaining in ElevenLabs paid account
    monkeypatch.setattr(eng, "voice_quota", lambda: {"tier": "creator", "used": 9950, "limit": 10000})

    def eleven(text, out):
        calls.append("elevenlabs")
        return WORDS

    def az(text, out):
        calls.append("azure")
        return WORDS

    monkeypatch.setattr(eng, "_generate_elevenlabs", eleven)
    monkeypatch.setattr(eng, "_generate_azure", az)

    # 150 characters of narration exceeds 50 characters remaining
    text = "A" * 150
    with pytest.raises(NoLicensedVoice):   # QF-127: not routed to Azure's free tier; the run is held
        eng.generate_narration(text, tmp_path / "v.mp3", licensed_only=True)
    # ElevenLabs should NOT have been called, and neither is Azure
    assert calls == []
    assert eng.last_provider == ""
    assert "balance exhausted" in eng.fallback_reason


def test_normalize_speech_text_parenthetical_metric_units():
    from src.audio_engine import normalize_speech_text
    raw = "Carved roughly 280 FEET (85 M), down into soft volcanic rock."
    normalized = normalize_speech_text(raw)
    assert "280 FEET, down into" in normalized
    assert "(85 M)" not in normalized
    assert "85 meters" not in normalized


def test_ambient_bed_with_cue_timestamps(tmp_path):
    eng = AudioEngine()
    out_bed = tmp_path / "test_ambient.wav"
    eng.generate_ambient_bed(duration=3.0, output_path=out_bed, cue_timestamps=[1.0])
    assert out_bed.exists()
    import soundfile as sf
    data, sr = sf.read(str(out_bed))
    assert sr == 48000
    assert len(data) == int(3.0 * 48000)
    assert data.ndim == 2


def test_ssml_pacing_preserved():
    from src.audio_engine import escape_ssml_preserving_tags, strip_ssml_tags
    raw = 'Beneath the earth <break time="200ms"/> lies a fortress & sanctuary.'
    escaped = escape_ssml_preserving_tags(raw)
    assert '<break time="200ms"/>' in escaped
    assert "&amp;" in escaped
    stripped = strip_ssml_tags(raw)
    assert "<break" not in stripped
    assert "Beneath the earth  lies a fortress" in stripped


def test_triple_stem_foley_synthesis():
    eng = AudioEngine()
    braam = eng._synth_sub_bass_braam(duration_sec=1.5, sr=48000)
    assert braam.shape == (int(1.5 * 48000), 2)
    assert 0.05 < np.max(np.abs(braam)) < 0.50

    draft = eng._synth_cavern_draft(total_samples=48000, sr=48000)
    assert draft.shape == (48000, 2)
    assert np.max(np.abs(draft)) > 0.001

    stone = eng._synth_stone_grind(duration_sec=1.0, sr=48000)
    assert stone.shape == (48000, 2)
    assert np.max(np.abs(stone)) > 0.01


def test_voice_prefer_azure_selects_azure_first(monkeypatch, tmp_path):
    monkeypatch.setattr("src.audio_engine.VOICE_PREFER", "azure")
    eng = AudioEngine(eleven_key="key", eleven_voice="voice", azure_key="az_key", azure_region="eastus")
    monkeypatch.setattr(eng, "voice_quota", lambda: {"tier": "starter", "limit": 30000, "used": 5000})

    calls = []
    said = [{"word": "Test", "start": 0.0, "dur": 0.5}, {"word": "narration", "start": 0.5, "dur": 0.5}]
    monkeypatch.setattr(eng, "_generate_azure", lambda text, path: calls.append("azure") or said)
    monkeypatch.setattr(eng, "_generate_elevenlabs", lambda text, path: calls.append("elevenlabs") or said)

    eng.generate_narration("Test narration", tmp_path / "vo.wav", licensed_only=True)
    assert eng.last_provider == "elevenlabs"   # QF-127: preferred, but its free tier never voices a real run
    assert calls == ["elevenlabs"]


