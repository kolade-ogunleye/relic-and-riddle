"""rc-wordtiming (dev run #54, Richat, Azure F0): one Azure word boundary claimed the text from "to" in
"145,000 to 29,000" to the end of the script, split_boundary squashed its 28 words into 0.26 s, and Azure then
reported the tail again with real timings; align_words_with_script kept the repeats, so 119 timed words for 93
script words drew the last two sentences twice (sub-frame flashes, then a lone "29,000 YEARS AGO").

- _generate_azure clips each boundary's text to end before the next boundary's text offset (in the SSML).
- Every provider's words must map 1:1 onto the script's tokens, in time order, each with a positive duration; a take
  that does not is made once more (once per voice stage), then fails (no corrupt words.json).
- Round 2 (review F1-F7): the ceiling is 50 cps; only an anchored offset clips; a held real run names the timings;
  the error names where the words part; ranges with "or" or a repeated unit; no pause inside a hyphenated token.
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
                    h(SimpleNamespace(boundary_type="word", text=text, text_offset=at, word_length=len(first),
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
        assert w["start"] > prev["start"] and w["dur"] > 0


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
    bounds = [("from", 0.0, 0.2, at("from"), 4), ("roughly", 0.2, 0.3, at("roughly"), 7),
              ("145,000", 0.5, 1.4, at("145,000"), 7), ("to 29,000 years ago", 1.9, 0.26, at("to "), 2),
              ("29,000 years", 2.4, 1.2, at("29,000"), 12), ("ago", 3.6, 0.4, at("ago"), 3)]
    words = audio_engine.clip_boundaries(ssml, bounds)
    assert [w["word"] for w in words] == ["from", "roughly", "145,000", "to", "29,000", "years", "ago"]
    assert words[3]["dur"] == pytest.approx(0.26)
    # Azure's "4 to 6 inches" as one boundary keeps its words: nothing later claims them
    one = audio_engine.clip_boundaries("4 to 6 inches deep",
                                       [("4 to 6 inches", 0.0, 1.25, 0, 13), ("deep", 1.3, 0.3, 14, 4)])
    assert [w["word"] for w in one] == ["4", "to", "6", "inches", "deep"]


def test_only_an_offset_that_points_at_its_word_clips():
    """Review F2: an apostrophe is &#x27; in the SSML. Offsets counted in the decoded text (or -1) do not land on their
    word there, so they clip nothing; offsets in the SSML itself, with the entity's length, clip as before."""
    ssml = "On Mauritania&#x27;s Adrar Plateau, 4 to 6 ft deep"
    plain = "On Mauritania's Adrar Plateau, 4 to 6 ft deep"
    said = ["On", "Mauritania's", "Adrar Plateau", "4 to 6 ft", "deep"]   # drifted offsets once clipped "ft" off

    def stream(text, decoded_length=False):
        out, cursor = [], 0
        for i, words in enumerate(said):
            first = words.split()[0] if text is plain else words.split()[0].replace("'", "&#x27;")
            at = text.index(first, cursor)
            cursor = at + len(first)
            length = len(words) if decoded_length else len(first)
            out.append((words, i * 0.6, 0.5, at, length))
        return out
    whole = [w for chunk in said for w in chunk.split()]
    for bounds in (stream(plain), stream(plain, True), stream(ssml)):   # drifting offsets, then true SSML offsets
        assert [w["word"] for w in audio_engine.clip_boundaries(ssml, bounds)] == whole
    lost = [("4 to 6 ft", 0.0, 1.25, -1, 9), ("deep", 1.3, 0.3, ssml.index("deep"), 4)]   # once clipped to "4"
    assert [w["word"] for w in audio_engine.clip_boundaries(ssml, lost)] == ["4", "to", "6", "ft", "deep"]
    # an anchored runaway is still clipped at the next anchored offset
    runaway = [("Adrar Plateau, 4 to 6 ft deep", 0.0, 0.3, ssml.index("Adrar"), 5),
               ("4 to 6 ft", 1.0, 1.2, ssml.index("4 to"), 1), ("deep", 2.3, 0.3, ssml.index("deep"), 4)]
    assert [w["word"] for w in audio_engine.clip_boundaries(ssml, runaway)] == ["Adrar", "Plateau,", "4", "to", "6",
                                                                                 "ft", "deep"]


# ---------------------------------------------------------------- the invariant, for every provider

def test_run54s_words_json_raises_naming_where_the_words_part():
    with pytest.raises(audio_engine.WordTimingError) as e:
        audio_engine.align_words_with_script(NARRATION, WORDS54)
    assert str(e.value) == '119 words timed for 93 script words: they part at 0:31.87, around "to 29,000"'


@pytest.mark.parametrize("bad", [
    lambda ws: ws[:-1],                                                     # a script word never timed
    lambda ws: [*ws[:5], {**ws[4], "start": ws[4]["start"] + 0.005}, *ws[5:]],  # a word timed twice
    lambda ws: [*ws[:3], {**ws[3], "start": ws[2]["start"] - 0.5}, *ws[4:]],    # out of time order
    lambda ws: [*ws[:3], {**ws[3], "dur": 0}, *ws[4:]],                     # no duration
])
def test_timings_that_do_not_map_onto_the_script_raise(bad):
    sound = [{"word": t, "start": i * 0.3, "dur": 0.25} for i, t in enumerate(script_tokens())]
    assert_sound(audio_engine.align_words_with_script(NARRATION, sound), script_tokens())
    with pytest.raises(audio_engine.WordTimingError):
        audio_engine.align_words_with_script(NARRATION, bad(sound))


def test_close_starts_inside_one_merged_boundary_are_sound():
    # review F4: "a 4,000-year-old" shared by character count puts "a" 0.019 s before the next word; equal starts too
    merged = audio_engine.split_boundary("a 4,000-year-old", 0.4, 0.28)
    words = [{"word": "Builders", "start": 0.0, "dur": 0.4}, *merged,
             {"word": "wall", "start": 0.7, "dur": 0.3}, {"word": "stands.", "start": 0.7, "dur": 0.3}]
    aligned = audio_engine.align_words_with_script("Builders a 4,000-year-old wall stands.", words)
    assert [w["word"] for w in aligned] == ["Builders", "a", "4,000-year-old", "wall", "stands."]
    assert merged[1]["start"] - merged[0]["start"] < 0.02         # the gap the 20 ms rule rejected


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
    eng.timing_retries = 0                                     # a new voice stage
    with pytest.raises(audio_engine.WordTimingError, match="119 words timed for 93"):
        eng.generate_narration(NARRATION, tmp_path / "vo.wav")
    assert len(calls) == 3                     # Azure twice; edge-tts once: the stage's one retry was spent
    assert "Azure Speech failed (119 words timed for 93 script words" in eng.fallback_reason


def test_one_timing_retry_per_voice_stage_across_the_re_read(monkeypatch, tmp_path):
    """Review F7: the short-take re-read (main._fit_take) calls generate_narration again in the same stage; it may
    not buy a second take for broken timings."""
    eng = azure_engine(monkeypatch)
    sound = [{"word": t, "start": i * 0.3, "dur": 0.25} for i, t in enumerate(script_tokens())]
    takes = [WORDS54, sound, WORDS54, sound]
    monkeypatch.setattr(eng, "_generate_azure", lambda text, out: takes.pop(0))
    monkeypatch.setattr(eng, "_generate_edge_tts", lambda *a: pytest.fail("not reached in a real run"))
    eng.timing_retries = 0
    eng.generate_narration(NARRATION, tmp_path / "vo.wav")
    assert eng.timing_retries == 1 and len(takes) == 2
    monkeypatch.setattr(eng, "azure_licensed", lambda: True)
    with pytest.raises(audio_engine.BrokenTimingsHeld):        # the re-read: broken, and no retry is left
        eng.generate_narration(NARRATION, tmp_path / "vo.wav", licensed_only=True)
    assert len(takes) == 1 and eng.timing_retries == 1


def test_a_real_run_held_for_broken_timings_says_so_not_a_licence(monkeypatch, tmp_path):
    """Review F3: a licensed voice whose timings came back broken twice holds the run naming the timings."""
    from src.audio_engine import BROKEN_TIMINGS, BrokenTimingsHeld, NoLicensedVoice
    eng = azure_engine(monkeypatch)
    monkeypatch.setattr(eng, "azure_licensed", lambda: True)
    monkeypatch.setattr(eng, "_generate_azure", lambda text, out: WORDS54)
    eng.timing_retries = 0
    with pytest.raises(BrokenTimingsHeld) as e:
        eng.generate_narration(NARRATION, tmp_path / "vo.wav", licensed_only=True)
    assert isinstance(e.value, NoLicensedVoice)                # held like a missing voice: nothing posts
    assert str(e.value).startswith(BROKEN_TIMINGS) and "licen" not in str(e.value)
    assert "0:31.87" in str(e.value)


# ---------------------------------------------------------------- the prosody pass

@pytest.mark.parametrize("text, kept", [
    ("from roughly 145,000 to 29,000 years ago.", "145,000 to 29,000 years"),
    ("between 7,000 and 10,000 years old.", "7,000 and 10,000 years"),
    ("about 4 to 6 inches deep.", "4 to 6 inches"),
    ("lasted 94–104 years.", "94–104 years"),
    ("only 2 or 3 meters wide.", "2 or 3 meters"),                        # review F5: "or" joins a range
    ("between 4 inches to 6 inches.", "4 inches to 6 inches"),             # the unit said twice
    ("from 1,000 years to 2,000 years ago.", "1,000 years to 2,000 years"),
])
def test_no_pause_inside_a_range(text, kept):
    for out in (VoiceProsody.apply_prosody_azure(text), VoiceProsody.apply_prosody_elevenlabs(text)):
        assert kept in out, out                                    # nothing between the range's two figures


def test_no_pause_inside_a_hyphenated_token():
    for out in (VoiceProsody.apply_prosody_azure("Since COVID-19 years have passed."),
                VoiceProsody.apply_prosody_elevenlabs("Since COVID-19 years have passed.")):
        assert "COVID-19 years" in out, out


def test_a_lone_figure_keeps_its_pause():
    lone = 'only <break time="200ms"/> 70 nanometers wide.'
    assert VoiceProsody.apply_prosody_azure("only 70 nanometers wide.") == lone
    assert VoiceProsody.apply_prosody_elevenlabs("only 70 nanometers wide.") == "only ... 70 nanometers wide."
    assert VoiceProsody.apply_prosody_azure("300 meters deep and 20 meters wide.").count("<break") == 2
    # a sentence's full stop is not part of a number (review F5): the figure after it keeps its pause
    assert '<break time="200ms"/> 300 meters' in VoiceProsody.apply_prosody_azure("Built by 2020. And 300 meters deep.")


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
    # review F1: the fastest sound production burst (ElevenLabs, Nazca) is spoken at 27.5: pace, never broken timings
    # and the same take read one notch quicker (ElevenLabs takes vary about 5%; a different cut, about 15%)
    for cps in (27.5, 33.0):
        nazca = {"at": 12.0, "text": "positioned at the ends", "shown_cps": cps, "spoken_cps": cps}
        (check,) = _reading_rate_checks({"reading_rate": {"max_cps": 17.0, "bursts": 30, "over_max": 3,
                                                          "broken_timing": [], "worst": nazca}})
        assert check["status"] == "pass" and "word timings" not in check["detail"], cps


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
