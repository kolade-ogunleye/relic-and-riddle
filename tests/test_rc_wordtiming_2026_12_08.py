"""rc-wordtiming (dev run #54, Richat, Azure F0): one Azure word boundary claimed the text from "to" in
"145,000 to 29,000" to the end of the script, split_boundary squashed its 28 words into 0.26 s, and Azure then
reported the tail again with real timings; align_words_with_script kept the repeats, so 119 timed words for 93
script words drew the last two sentences twice (sub-frame flashes, then a lone "29,000 YEARS AGO").

- _generate_azure clips each boundary's text to end before the next boundary's text offset (in the SSML).
- Every provider's words must map 1:1 onto the script's tokens, in time order, each with a real duration; a take
  that does not is made once more, then fails (no corrupt words.json).
- The prosody pass puts no pause between a range's joiner and its second number.
- caption_rate fails a burst spoken faster than any voice speaks as broken word timings.
- The caption gate names bursts shown for less than one frame.
- U-27: a Regenerate or Reject whose reason is Voice re-voices.

Offline: a fake Azure SDK replays run #54's boundary stream (tests/fixtures/rc_wordtiming/run54_words.json); no
network, no spend."""
import datetime
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import audio_engine
from src.audio_engine import AudioEngine
from src.voice_prosody import VoiceProsody

RUN54 = json.loads((Path(__file__).parent / "fixtures" / "rc_wordtiming" / "run54_words.json")
                   .read_text(encoding="utf-8"))
NARRATION, WORDS54 = RUN54["narration"], RUN54["words"]


def script_tokens(text=NARRATION):
    return [t for t in audio_engine.strip_ssml_tags(audio_engine.normalize_speech_text(text)).split()
            if re.search(r"\w", t)]


def run54_stream():
    """Run #54's word boundaries as Azure sent them, from its words.json: the words before "to" one boundary each,
    then the runaway boundary (from "to" to the end of the script, 0.26 s), then the tail again with real timings."""
    to = next(i for i, w in enumerate(WORDS54) if w["word"] == "to" and w["dur"] == 0.05)
    tail = next(i for i in range(to + 1, len(WORDS54)) if WORDS54[i]["start"] - WORDS54[i - 1]["start"] > 0.1)
    plain = audio_engine.normalize_speech_text(NARRATION)
    stream = [(w["word"].strip(".,?!"), w["start"], w["dur"]) for w in WORDS54[:to]]
    stream.append((plain[plain.index("to 29,000"):], WORDS54[to]["start"], 0.26))
    stream += [(w["word"], w["start"], w["dur"]) for w in WORDS54[tail:]]
    return stream


def fake_sdk(stream, ssml_sent):
    """A stand-in for azure.cognitiveservices.speech: each boundary of `stream` is raised with its text offset found
    in the SSML actually sent (the character position before the word, as Azure reports it)."""
    class Synth:
        def __init__(self, speech_config=None, audio_config=None):
            self.handlers = []
            self.synthesis_word_boundary = SimpleNamespace(connect=self.handlers.append)

        def speak_ssml_async(self, ssml):
            ssml_sent.append(ssml)
            cursor = ssml.index("pitch=")
            for text, start, dur in stream:
                first = re.sub(r"^\W+|\W+$", "", text.split()[0]).replace("'", "&#x27;")
                at = ssml.index(first, cursor)
                cursor = at + len(first)
                for h in self.handlers:
                    h(SimpleNamespace(boundary_type="word", text=text, text_offset=at,
                                      audio_offset=round(start * 10_000_000),
                                      duration=datetime.timedelta(seconds=dur)))
            done = SimpleNamespace(reason="done", audio_data=b"RIFF" + b"\0" * 64)
            return SimpleNamespace(get=lambda: done)

    class Config:
        def __init__(self, **k):
            pass

        def set_speech_synthesis_output_format(self, f):
            pass

        def set_property(self, p, v):
            pass
    return SimpleNamespace(SpeechConfig=Config, SpeechSynthesizer=Synth,
                           SpeechSynthesisOutputFormat=SimpleNamespace(Riff48Khz16BitMonoPcm=1),
                           PropertyId=SimpleNamespace(SpeechServiceResponse_RequestWordBoundary=2),
                           SpeechSynthesisBoundaryType=SimpleNamespace(Word="word"),
                           ResultReason=SimpleNamespace(SynthesizingAudioCompleted="done"))


def install_sdk(monkeypatch, sdk):
    """The fake SDK under its import name (its parents too, so a real azure package already imported is not used)."""
    services = SimpleNamespace(speech=sdk)
    monkeypatch.setitem(sys.modules, "azure", SimpleNamespace(cognitiveservices=services))
    monkeypatch.setitem(sys.modules, "azure.cognitiveservices", services)
    monkeypatch.setitem(sys.modules, "azure.cognitiveservices.speech", sdk)


def azure_engine(monkeypatch):
    monkeypatch.setattr(audio_engine, "VOICE_PREFER", "azure")
    eng = AudioEngine(eleven_key="", azure_key="a" * 20, azure_region="eastus")
    monkeypatch.setattr(eng, "_record_voice_usage", lambda *a, **k: None)
    return eng


def assert_sound(words, tokens):
    assert [w["word"] for w in words] == tokens
    for prev, w in zip(words, words[1:], strict=False):
        assert w["start"] - prev["start"] >= audio_engine.MIN_WORD_S and w["dur"] > 0


# ---------------------------------------------------------------- Azure's boundary stream (run #54)

def test_run54s_boundary_stream_gives_the_scripts_tokens_once_each_with_real_durations(monkeypatch, tmp_path):
    stream, sent = run54_stream(), []
    assert sum(len(t.split()) for t, _, _ in stream) == len(WORDS54) == 119   # what split_boundary made of it
    install_sdk(monkeypatch, fake_sdk(stream, sent))
    eng = azure_engine(monkeypatch)
    words = eng.generate_narration(NARRATION, tmp_path / "vo.wav")
    tokens = script_tokens()
    assert len(tokens) == 93 and len(sent) == 1               # one take: the first is sound
    assert_sound(words, tokens)
    to = tokens.index("29,000") - 1
    assert words[to]["word"] == "to" and abs(words[to]["dur"] - 0.26) < 1e-6   # the runaway keeps its own time
    assert words[to + 1]["start"] == pytest.approx(32.361229)  # 29,000 at its real time, said once
    assert eng.last_provider == "azure"


def test_a_boundary_is_clipped_at_the_next_ones_offset_across_a_break_tag():
    # the SSML run #54 sent: a pause inside the range, between the runaway boundary and the next
    ssml = 'from roughly 145,000 to <break time="200ms"/> 29,000 years ago.'
    at = ssml.index
    bounds = [("from", 0.0, 0.2, at("from")), ("roughly", 0.2, 0.3, at("roughly")),
              ("145,000", 0.5, 1.4, at("145,000")), ("to 29,000 years ago", 1.9, 0.26, at("to ")),
              ("29,000 years", 2.4, 1.2, at("29,000")), ("ago", 3.6, 0.4, at("ago"))]
    words = audio_engine.clip_boundaries(ssml, bounds)
    assert [w["word"] for w in words] == ["from", "roughly", "145,000", "to", "29,000", "years", "ago"]
    assert words[3]["dur"] == pytest.approx(0.26)
    # Azure's "4 to 6 inches" as one boundary keeps its words: nothing later claims them
    one = audio_engine.clip_boundaries("4 to 6 inches deep", [("4 to 6 inches", 0.0, 1.25, 0), ("deep", 1.3, 0.3, 14)])
    assert [w["word"] for w in one] == ["4", "to", "6", "inches", "deep"]


# ---------------------------------------------------------------- the invariant, for every provider

def test_run54s_words_json_raises_instead_of_being_captioned():
    with pytest.raises(audio_engine.WordTimingError, match="119 words timed for 93 script words"):
        audio_engine.align_words_with_script(NARRATION, WORDS54)


@pytest.mark.parametrize("bad", [
    lambda ws: ws[:-1],                                                     # a script word never timed
    lambda ws: [*ws[:5], {**ws[4], "start": ws[4]["start"] + 0.005}, *ws[5:]],  # a word timed twice
    lambda ws: [*ws[:3], {**ws[3], "start": ws[2]["start"] + 0.004}, *ws[4:]],  # squashed: no real duration
    lambda ws: [*ws[:3], {**ws[3], "start": ws[2]["start"] - 0.5}, *ws[4:]],    # out of time order
    lambda ws: [*ws[:3], {**ws[3], "dur": 0}, *ws[4:]],                     # no duration
])
def test_timings_that_do_not_map_onto_the_script_raise(bad):
    sound = [{"word": t, "start": i * 0.3, "dur": 0.25} for i, t in enumerate(script_tokens())]
    assert_sound(audio_engine.align_words_with_script(NARRATION, sound), script_tokens())
    with pytest.raises(audio_engine.WordTimingError):
        audio_engine.align_words_with_script(NARRATION, bad(sound))


def test_a_take_with_broken_timings_is_made_once_more_then_fails(monkeypatch, tmp_path):
    eng = azure_engine(monkeypatch)
    sound = [{"word": t, "start": i * 0.3, "dur": 0.25} for i, t in enumerate(script_tokens())]
    takes = [WORDS54, sound]
    monkeypatch.setattr(eng, "_generate_azure", lambda text, out: takes.pop(0))
    assert_sound(eng.generate_narration(NARRATION, tmp_path / "vo.wav"), script_tokens())   # the retry is sound
    assert takes == []

    calls = []

    def broken(*a):
        calls.append(a)
        return WORDS54

    async def broken_edge(*a):
        return broken(*a)
    monkeypatch.setattr(eng, "_generate_azure", broken)
    monkeypatch.setattr(eng, "_generate_edge_tts", broken_edge)

    def run(coro):   # asyncio's Windows event loop opens a socket pair, which the test guard blocks
        try:
            coro.send(None)
        except StopIteration as done:
            return done.value
    monkeypatch.setattr("src.audio_engine.asyncio.run", run)
    with pytest.raises(audio_engine.WordTimingError, match="119 words timed for 93"):
        eng.generate_narration(NARRATION, tmp_path / "vo.wav")
    assert len(calls) == 4                                     # Azure twice, then edge-tts twice: never returned
    assert "Azure Speech failed (119 words timed for 93 script words" in eng.fallback_reason


# ---------------------------------------------------------------- the prosody pass

@pytest.mark.parametrize("text, kept", [
    ("from roughly 145,000 to 29,000 years ago.", "145,000 to 29,000 years"),
    ("between 7,000 and 10,000 years old.", "7,000 and 10,000 years"),
    ("about 4 to 6 inches deep.", "4 to 6 inches"),
    ("lasted 94–104 years.", "94–104 years"),
])
def test_no_pause_inside_a_range(text, kept):
    for out in (VoiceProsody.apply_prosody_azure(text), VoiceProsody.apply_prosody_elevenlabs(text)):
        assert kept in out and "<break" not in out and "..." not in out, out


def test_a_lone_figure_keeps_its_pause():
    lone = 'only <break time="200ms"/> 70 nanometers wide.'
    assert VoiceProsody.apply_prosody_azure("only 70 nanometers wide.") == lone
    assert VoiceProsody.apply_prosody_elevenlabs("only 70 nanometers wide.") == "only ... 70 nanometers wide."
    assert VoiceProsody.apply_prosody_azure("300 meters deep and 20 meters wide.").count("<break") == 2


# ---------------------------------------------------------------- caption_rate and the caption gate

def test_caption_rate_fails_a_burst_spoken_faster_than_any_voice():
    from src.release import _reading_rate_checks
    burst = {"at": 31.84, "text": "across the area.", "shown_cps": 790.3, "spoken_cps": 363.8}
    for rate in ({"max_cps": 17.0, "bursts": 34, "over_max": 9, "worst": burst},              # recorded before
                 {"max_cps": 17.0, "bursts": 34, "over_max": 9, "worst": burst, "broken_timing": [burst]}):
        (check,) = _reading_rate_checks({"reading_rate": rate})
        assert check["status"] == "fail" and not check.get("minor")
        assert "word timings are broken at 0:31.8" in check["detail"] and "363.8" in check["detail"]
        assert "narration is that fast" not in check["detail"]
    pace = {"at": 38.0, "text": "that builders employed surveying", "shown_cps": 19.3, "spoken_cps": 19.3}
    (check,) = _reading_rate_checks({"reading_rate": {"max_cps": 17.0, "bursts": 34, "over_max": 7, "worst": pace}})
    assert check["status"] == "pass" and check["minor"]       # the narration's own pace stays a note


def test_the_composer_records_bursts_spoken_past_the_ceiling():
    from src.video_composer import reading_rates
    fast = [{"word": w, "start": 31.84 + i * 0.005, "dur": 0.05} for i, w in enumerate("across the area.".split())]
    slow = [{"word": w, "start": 33.0 + i * 0.4, "dur": 0.35} for i, w in enumerate("Subsurface magma pushed".split())]
    rate = reading_rates([fast, slow], [(31.8, 31.9, []), (32.95, 34.3, [])])
    assert [b["text"] for b in rate["broken_timing"]] == ["across the area"]   # as drawn: no closing stop


def test_a_burst_shown_for_less_than_one_frame_is_named_so():
    from src import video_qa
    bursts = [{"start": 30000, "end": 31000, "last": 30000, "events": [(30000, 31000)], "fades": [], "text": "a"},
              {"start": 31840, "end": 31860, "last": 31840, "events": [(31840, 31860)], "fades": [],
               "text": "across the area."}]
    rows, shown = video_qa.caption_frame_plan(bursts, 30.0)
    verdict = video_qa.caption_verdict(bursts, rows, shown, {n: 9.0 for n, _, _ in rows}, 30.0)
    assert video_qa.caption_unmeasured(verdict).startswith("1 of 2 caption bursts are shown for less than one frame")


# ---------------------------------------------------------------- U-27: the Voice reason re-voices

def test_a_voice_review_re_voices_and_keeps_the_script(db, tmp_path, monkeypatch):
    import main
    from src import improve
    from src.checkpoints import Checkpoints
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    previous = tmp_path / "run_prev"
    previous.mkdir()
    (previous / "script_metadata.json").write_text(json.dumps({"narration_script": "Same words."}), encoding="utf-8")
    for n, body in (("voiceover.wav", b"azure"), ("words.json", b"[]"), ("voice.json", b'{"provider": "azure"}')):
        (previous / n).write_bytes(body)
    inputs = {"script": "Same words.", "voice": "v", "licensed_only": False, "allow_paid": False}
    made = [previous / n for n in ("voiceover.wav", "words.json", "voice.json")]
    Checkpoints(previous).complete("voice", inputs, made)
    for reason, carried in (("voice", False), ("pictures", True)):
        run_dir = tmp_path / f"run_{reason}"
        run_dir.mkdir()
        c = SimpleNamespace(_operator_feedback={"reason": reason, "from_run": "run_prev"}, db=db)
        c._feedback = lambda c=c: main.PipelineCoordinator._feedback(c)
        c._previous_run_dir = lambda c=c: main.PipelineCoordinator._previous_run_dir(c)
        main.PipelineCoordinator._seed_voice_from_previous(c, run_dir, "Same words.")
        assert (run_dir / "voiceover.wav").exists() is carried, reason
        assert (run_dir / "words.json").exists() is carried, reason
    plan = main.regeneration_plan({"reason": "voice"})
    assert "Keeps the <b>script word for word</b>" in plan and "Redoes the <b>voiceover</b>" in plan
    assert "not changed automatically" not in plan
    assert "voiceover is made again" in improve.REGENERATE_EFFECT["voice"]
    assert "voice" not in improve.SCRIPT_REASONS              # the script is kept if it still passes
