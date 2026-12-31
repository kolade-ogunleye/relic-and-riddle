"""Dev, 2026-12-09 (run_roman_dodecahedra_1796846242): "Voiceover is 41.1s; too short for the 42s minimum". The
90-word script measured 41.184 s at the measurement voice and was judged at production's ElevenLabs pace (ONE take,
1.0291: 42.38 s, a pass, at exactly the window's floor), while the dry run voiced on Azure (0.99-1.00 over 8 takes) and
read 41.14 s. Two caption edits (222 s, 289 s) were refused, the first for taking the narration to 88 words, and the
short take failed the run with nothing tried. Now: the length is judged at the pace of the voice the run uses, with a
margin over the minimum and a widened window until a voice has 3 takes; caption edits keep the narration's length and
are not asked again after a length or figure refusal; a short take is extended with verified facts and voiced once
more. No network, no spend: every provider is mocked."""
import json

import pytest

from src import audio_engine, config, script_engine
from src.models import ScriptPackage
from src.script_engine import CAPTION_BREAK_PROBLEM, CAPTION_FIT_PROBLEM, ScriptEngine

DODECA_MEASURED = 41.184            # the 90-word script at the measurement voice (edge-tts)
DODECA_AZURE_TAKE = 41.14           # what Azure read
AZURE_TAKES = [0.99, 0.992, 0.995, 0.996, 0.998, 0.999, 1.0, 1.0]   # dev's 8 Azure takes, 0.99-1.00
AZURE = "azure:en-US-BrianMultilingualNeural"
ELEVEN = "elevenlabs:v:m"


@pytest.fixture
def dev_paces(monkeypatch, tmp_path):
    """Dev's pace file on 2026-12-09: production's ElevenLabs voice with one take, Azure with eight."""
    pace = tmp_path / "voice_pace.json"
    pace.write_text(json.dumps({ELEVEN: [1.0291], AZURE: AZURE_TAKES}), encoding="utf-8")
    monkeypatch.setattr(audio_engine, "PACE_FILE", pace)
    monkeypatch.setattr(audio_engine, "production_voice_key", lambda: ELEVEN)
    return pace


def _ninety(curated_payload):
    """The curated draft cut to 90 words, its closing sentence kept."""
    words = curated_payload["narration_script"].split()
    closing = curated_payload["closing_sentence"].split()
    body = [w for w in words[:len(words) - len(closing)]][:90 - len(closing)]
    body[-1] = body[-1].rstrip(",;:") + ("" if body[-1].endswith(".") else ".")
    return ScriptPackage.model_validate(dict(curated_payload, narration_script=" ".join(body + closing)))


# ------------------------------------------------------------------------------------------- A, B: pace and margin
def test_the_dodecahedra_script_is_extended_before_the_voice_at_the_pace_of_the_voice_used(dev_paces, monkeypatch,
                                                                                           curated_payload):
    monkeypatch.setattr(audio_engine, "measure_spoken_seconds", lambda text, speed=1.0: DODECA_MEASURED / speed)
    monkeypatch.setattr(script_engine, "record_word_pace", lambda *a, **k: None)
    pkg = _ninety(curated_payload)
    assert len(pkg.narration_script.split()) == 90
    with audio_engine.run_voice(AZURE):                                # the dry run's voice
        assert script_engine._pace_window() == (0.99, 0.997)           # its fastest take; the ceiling at its median
        problems = script_engine.spoken_length_problems(pkg)
        window = script_engine.length_window(DODECA_MEASURED / 90, *script_engine._pace_window())
    assert window.low >= 94 > 90                                       # 42.5 s at 0.99: 90 words are short
    text = " ".join(problems)
    assert "Narration runs 40.8s when spoken (minimum 42s, planned from 42.5s)" in text
    assert "This draft is 90 words; extend the narration to" in text and "more verified facts" in text
    low = int(text.split("extend the narration to ")[1].split("-")[0])
    assert low * DODECA_MEASURED / 90 * 0.99 >= script_engine.SHORTEST_PLANNED - 1e-6   # the window reaches it at 0.99


def test_outside_a_run_the_production_voice_is_judged_and_one_take_is_widened(dev_paces, monkeypatch,
                                                                             curated_payload):
    monkeypatch.setattr(audio_engine, "measure_spoken_seconds", lambda text, speed=1.0: DODECA_MEASURED / speed)
    monkeypatch.setattr(script_engine, "record_word_pace", lambda *a, **k: None)
    assert audio_engine.judged_voice_key() == ELEVEN
    # one take (1.0291): +-6% around it, not a window of no width (it passed 90 words at 42.38 s)
    assert audio_engine.pace_range(ELEVEN) == (0.9674, 1.0908)
    assert "extend the narration" in " ".join(script_engine.spoken_length_problems(_ninety(curated_payload)))


def test_the_structure_guardrail_applies_the_same_floor(dev_paces, monkeypatch, curated_payload):
    """'Structure OK (90 words)' was the guardrail's verdict on a script the voice then read short."""
    monkeypatch.setattr(audio_engine, "measure_spoken_seconds", lambda text, speed=1.0: DODECA_MEASURED / speed)
    monkeypatch.setattr(script_engine, "record_word_pace", lambda *a, **k: None)
    payload = _ninety(curated_payload).model_dump()
    with audio_engine.run_voice(AZURE):
        passed, _, notes = ScriptEngine().verify_claims(payload, allow_unreviewed_curated=True)
    assert not passed and notes.startswith("REJECTED: Narration runs 40.8s when spoken (minimum 42s")


def test_a_voice_with_fewer_than_three_takes_gets_a_widened_window(monkeypatch, tmp_path):
    pace = tmp_path / "voice_pace.json"
    monkeypatch.setattr(audio_engine, "PACE_FILE", pace)
    pace.write_text(json.dumps({ELEVEN: [1.0291], AZURE: [1.0]}), encoding="utf-8")
    assert audio_engine.pace_range(ELEVEN) == (0.9674, 1.0908)        # +-6% (2 sd of production's 24 takes)
    assert audio_engine.pace_range(AZURE) == (0.98, 1.02)             # +-2% (dev's 35 Azure takes: sd 0.0132)
    assert audio_engine.pace_range("edge-tts:v") == (1.0, 1.0)        # the measurement voice itself
    assert audio_engine.pace_range("other:v") == (0.94, 1.06)         # unknown provider: the widest known
    pace.write_text(json.dumps({ELEVEN: [1.0291, 1.04]}), encoding="utf-8")
    fast, slow = audio_engine.pace_range(ELEVEN)                       # two takes: still widened around their median
    assert fast < 1.0291 and slow > 1.04


def test_three_takes_or_more_use_their_measured_spread(monkeypatch, tmp_path):
    pace = tmp_path / "voice_pace.json"
    monkeypatch.setattr(audio_engine, "PACE_FILE", pace)
    pace.write_text(json.dumps({ELEVEN: [0.98, 1.0, 1.06], AZURE: AZURE_TAKES}), encoding="utf-8")
    assert audio_engine.pace_range(ELEVEN) == (0.98, 1.06)            # the takes' own extremes
    assert audio_engine.pace_range(AZURE) == (0.99, 0.997)            # Azure: fastest take; ceiling at its median
    pace.write_text(json.dumps({AZURE: [0.99, 0.995, 1.0]}), encoding="utf-8")
    assert audio_engine.pace_range(AZURE) == (0.99, 1.0)              # under 5 takes: the slowest for the ceiling


def test_the_run_voice_is_the_provider_the_voice_stage_tries_first(monkeypatch):
    engine = audio_engine.AudioEngine(voice="nv", eleven_key="ek", eleven_voice="ev", azure_key="ak",
                                      azure_region="westus")
    monkeypatch.setattr(audio_engine, "VOICE_PREFER", "elevenlabs")
    monkeypatch.setattr(audio_engine, "ELEVENLABS_MODEL", "m")
    assert engine.run_voice_key(allow_paid=False) == "azure:nv"         # a dry run spends nothing: Azure
    assert engine.run_voice_key(allow_paid=True) == "elevenlabs:ev:m"
    monkeypatch.setattr(audio_engine, "VOICE_PREFER", "azure")
    assert engine.run_voice_key(allow_paid=True) == "azure:nv"
    monkeypatch.setattr(engine, "azure_licensed", lambda: False)
    assert engine.run_voice_key(allow_paid=True, licensed_only=True) == "elevenlabs:ev:m"
    bare = audio_engine.AudioEngine(voice="nv", eleven_key="", azure_key="", azure_region="")
    assert bare.run_voice_key(allow_paid=True) == "edge-tts:nv"
    with audio_engine.run_voice("azure:nv"):
        assert audio_engine.judged_voice_key() == "azure:nv"
    assert audio_engine.judged_voice_key() == audio_engine.production_voice_key()


# ------------------------------------------------------------------------------------------------ D: caption edits
BASE = ("The old dome still stands after nearly two thousand years. Builders mixed hot lime into the wet mortar. "
        "Rain seeps in and the lime heals the cracks again.")
FLAGGED = "Dedicated in AD 128 in Italy, it holds the world's largest unreinforced concrete dome."
NARRATION = BASE + " " + FLAGGED + " The dome still holds."
SHEET = {"topic_id": "t1", "sources": [], "facts": []}


def _caption_engine(monkeypatch, curated_payload, replace_with):
    engine = ScriptEngine()
    monkeypatch.setattr(script_engine.improve, "note_problems", lambda problems, source: None)
    measured = []
    monkeypatch.setattr(script_engine, "draft_problems", lambda pkg: measured.append(pkg.narration_script) or [])
    monkeypatch.setattr(script_engine, "caption_fit_problems", lambda narration, emphasis=None: [
        f"{CAPTION_FIT_PROBLEM}the captions of “{FLAGGED}” must break at ..."] if FLAGGED in narration else [])
    calls = []

    def revise(previous, findings, sheet):
        calls.append(findings)
        return ScriptPackage.model_validate(dict(previous, narration_script=replace_with(previous["narration_script"])))
    monkeypatch.setattr(engine, "_revise_surgically", revise)
    pkg = ScriptPackage.model_validate(dict(curated_payload, narration_script=NARRATION, emphasis_words=None,
                                            sentence_trace=None))
    return engine, pkg, calls, measured


@pytest.mark.parametrize("edit, fault", [
    (lambda n: n.replace(FLAGGED, "In Italy, dedicated in AD 128, it holds the largest unreinforced dome."),
     "the narration's word count changed (46 -> 44 words)"),                    # dev 2026-12-09: 90 -> 88 words
    (lambda n: n.replace(FLAGGED, "In Italy, dedicated in AD 125, it holds the world's largest unreinforced concrete "
                                  "dome."), "a figure changed"),
])
def test_a_caption_edit_that_changes_the_narration_is_refused_and_never_asked_again(monkeypatch, curated_payload,
                                                                                   edit, fault, caplog):
    engine, pkg, calls, measured = _caption_engine(monkeypatch, curated_payload, edit)
    assert len(NARRATION.split()) == 46
    out, _ = engine._fix_caption_fit(pkg, [], SHEET)
    assert out is pkg and len(calls) == 1 and engine.last_caption_fit["kept"] is False
    assert fault in caplog.text
    assert measured == []                                                  # refused before it is measured
    # neither caption edit is asked again for this narration (the dev run's second edit took 289 s)
    engine._fix_caption_fit(pkg, [], SHEET)
    breaks = [f"{CAPTION_BREAK_PROBLEM}the captions of “{FLAGGED}” must break at ..."]
    engine._fix_caption_breaks(pkg, breaks, SHEET)
    assert len(calls) == 1


def test_a_caption_edit_refused_for_its_spoken_length_is_not_retried(monkeypatch, curated_payload):
    same_count = "In Italy, dedicated in AD 128, it holds the world's largest unreinforced concrete dome."
    engine, pkg, calls, _ = _caption_engine(monkeypatch, curated_payload, lambda n: n.replace(FLAGGED, same_count))
    monkeypatch.setattr(script_engine, "draft_problems", lambda p: (
        ["Narration runs 41.9s when spoken (minimum 42s, planned from 42.5s). This draft is 46 words; extend the "
         "narration to 44-48 words with more verified facts from the research notes, keeping the closing sentence."]
        if same_count in p.narration_script else []))
    out, _ = engine._fix_caption_fit(pkg, [], SHEET)
    assert out is pkg and len(calls) == 1
    engine._fix_caption_fit(pkg, [], SHEET)
    assert len(calls) == 1


def test_a_caption_edit_at_the_same_length_is_still_kept(monkeypatch, curated_payload, caplog):
    caplog.set_level("INFO", logger="src.script_engine")
    same_count = "In Italy, dedicated in AD 128, it holds the world's largest unreinforced concrete dome."
    engine, pkg, calls, measured = _caption_engine(monkeypatch, curated_payload,
                                                   lambda n: n.replace(FLAGGED, same_count))
    out, _ = engine._fix_caption_fit(pkg, [], SHEET)
    assert same_count in out.narration_script and engine.last_caption_fit["kept"] is True
    assert len(out.narration_script.split()) == len(NARRATION.split()) and measured
    assert "narration 46 -> 46 words" in caplog.text                       # the kept edit's counts (review F6)


# --------------------------------------------------------------------------------------------- E: short take
def test_a_short_take_asks_for_the_extension_at_the_take_s_own_pace():
    narration = " ".join(["word"] * 89 + ["end."])
    problems = script_engine.short_take_problems(narration, DODECA_AZURE_TAKE)
    text = " ".join(problems)
    assert "Narration runs 41.1s when spoken (minimum 42s, planned from 42.5s; measured on the voiceover take)" in text
    low, high = (int(x) for x in text.split("extend the narration to ")[1].split(" words")[0].split("-"))
    per_word = DODECA_AZURE_TAKE / 90
    assert low * per_word >= script_engine.SHORTEST_PLANNED and high * per_word <= script_engine.HARD_DURATION_CEILING
    assert script_engine.short_take_problems(narration, 42.0) == []          # reached the minimum: nothing to do
    assert script_engine._short_reason(problems) == "wrong length"


def _coordinator(db, monkeypatch, tmp_path, payload, takes, extended, provider="azure"):
    """A coordinator whose script stage returns `payload` (then `extended` when asked to extend), whose voice
    (`provider`) reads each take for the next of `takes` seconds, and whose render stops at review."""
    import main
    from src.visual_engine import VisualEngine
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    coord = main.PipelineCoordinator(db)
    monkeypatch.setattr(coord.visual_engine, "get_scene_sequence", lambda t: [tmp_path / "a.jpg"])
    monkeypatch.setattr(VisualEngine, "hero_image", staticmethod(lambda s, **_: s[0]))
    monkeypatch.setattr(coord, "_script_from_library", lambda topic: None)
    seen = {"notes": [], "judged": [], "voiced": [], "rendered": None}

    def write(topic, run_id, run_dir, dry_run, initial_payload=None, initial_notes=""):
        seen["notes"].append(initial_notes)
        seen["judged"].append(audio_engine.judged_voice_key())
        return dict(extended if "extend the narration" in initial_notes else payload)
    monkeypatch.setattr(coord, "_write_and_check_script", write)
    monkeypatch.setattr(coord, "_verify_final_copy", lambda p, topic: None)
    monkeypatch.setattr(coord, "_lines_against_pictures", lambda topic, run_id, run_dir, dry_run, p, *a, **k: p)
    coord.audio_engine.azure_key, coord.audio_engine.azure_region = "test-key", "westus"
    if provider == "elevenlabs":   # dev since 2026-12-09: ELEVENLABS_IN_DRY_RUNS on
        coord.audio_engine.eleven_key, coord.audio_engine.eleven_voice = "test-key", "Lw3t0NVPjUgkx9YLkoH0"
        monkeypatch.setattr(config, "ELEVENLABS_IN_DRY_RUNS", True)
        monkeypatch.setattr(audio_engine, "VOICE_PREFER", "elevenlabs")
    durations = list(takes)

    def narrate(text, output_path, **k):
        seen["voiced"].append(len(text.split()))
        seen.setdefault("speeds", []).append(k.get("speed", 1.0))
        output_path.write_bytes(b"RIFF")
        coord.audio_engine.last_provider = provider
        return [{"word": w, "start": i * 0.4, "dur": 0.4} for i, w in enumerate(text.split())]
    monkeypatch.setattr(coord.audio_engine, "generate_narration", narrate)
    monkeypatch.setattr(coord.audio_engine, "get_duration",
                        lambda p: durations[min(len(seen["voiced"]), len(durations)) - 1])
    monkeypatch.setattr(audio_engine, "calibrate_pace", lambda *a, **k: None)
    monkeypatch.setattr("src.audio_provenance.record_voice", lambda *a, **k: None)
    monkeypatch.setattr(coord, "_prepare_images", lambda *a, **k: (a[0], a[1]))

    def render(topic, run_id, run_dir, payload, *a):
        seen["rendered"] = payload
        return {"status": "pending_approval"}
    monkeypatch.setattr(coord, "_produce_bed_and_render", render)
    return coord, seen


def test_a_41_1_s_take_reaches_review_through_the_extension(db, monkeypatch, tmp_path, curated_payload):
    short = dict(_ninety(curated_payload).model_dump(), origin="claude", guardrail_passed=True)
    longer = dict(short, narration_script=short["narration_script"].replace(
        short["closing_sentence"], "Builders cut it from soft volcanic rock. " + short["closing_sentence"]))
    coord, seen = _coordinator(db, monkeypatch, tmp_path, short, [DODECA_AZURE_TAKE, 44.0], longer)
    db.create_run("r_short", "01_topic")
    run_dir = tmp_path / "r_short"
    run_dir.mkdir()
    out = coord._produce_and_publish({"id": "01_topic", "title": "Topic 1"}, "r_short", run_dir, True, True, "queued")
    assert out == {"status": "pending_approval"}                               # reached review
    assert seen["voiced"] == [90, 97]                                         # voiced once more, extended
    assert "This draft is 90 words; extend the narration to 93-" in seen["notes"][1]
    assert set(seen["judged"]) == {"azure:" + coord.audio_engine.voice}       # judged at the voice the run used
    assert seen["rendered"]["narration_script"] == longer["narration_script"]
    voice = json.loads((run_dir / "voice.json").read_text(encoding="utf-8"))
    assert voice["short_take_recovery"] == {"seconds": 41.14, "words_before": 90, "words_after": 97,
                                            "seconds_after": 44.0}
    assert voice["first_take"]["band"] == "short"
    saved = json.loads((run_dir / "verified_script.json").read_text(encoding="utf-8"))
    assert saved["narration_script"] == longer["narration_script"]          # the checked extension is the run's script
    assert len(json.loads((run_dir / "words.json").read_text(encoding="utf-8"))) == 97   # the second take's timings


def test_a_take_still_short_after_the_extension_fails_with_a_clear_reason(db, monkeypatch, tmp_path,
                                                                          curated_payload):
    short = dict(_ninety(curated_payload).model_dump(), origin="claude", guardrail_passed=True)
    longer = dict(short, narration_script="Builders cut it from soft volcanic rock. " + short["narration_script"])
    coord, seen = _coordinator(db, monkeypatch, tmp_path, short, [DODECA_AZURE_TAKE, 41.6], longer)
    db.create_run("r_short2", "01_topic")
    run_dir = tmp_path / "r_short2"
    run_dir.mkdir()
    with pytest.raises(RuntimeError, match="Voiceover is 41.6s; too short for the 42s minimum"):
        coord._produce_and_publish({"id": "01_topic", "title": "Topic 1"}, "r_short2", run_dir, True, True, "queued")
    assert seen["voiced"] == [90, 97]                                         # one more take only, never a third


def test_an_extension_the_checks_refuse_fails_with_the_take_and_the_reason(db, monkeypatch, tmp_path,
                                                                           curated_payload):
    short = dict(_ninety(curated_payload).model_dump(), origin="claude", guardrail_passed=True)
    coord, seen = _coordinator(db, monkeypatch, tmp_path, short, [DODECA_AZURE_TAKE], short)
    calls = {"n": 0}

    def write(topic, run_id, run_dir, dry_run, initial_payload=None, initial_notes=""):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("Script rejected by guardrail: REJECTED by fact checker: unsupported claim")
        return dict(short)
    monkeypatch.setattr(coord, "_write_and_check_script", write)
    db.create_run("r_short3", "01_topic")
    run_dir = tmp_path / "r_short3"
    run_dir.mkdir()
    with pytest.raises(RuntimeError, match=r"Voiceover is 41.1s; too short .* Extending the script with verified "
                                           r"facts failed: Script rejected by guardrail"):
        coord._produce_and_publish({"id": "01_topic", "title": "Topic 1"}, "r_short3", run_dir, True, True, "queued")
    assert seen["voiced"] == [90]


def test_never_stretched(db):
    assert not hasattr(audio_engine.AudioEngine, "stretch_to_fit")
    assert config.TARGET_DURATION_MIN == 42.0


# ------------------------------------------------------------------------- the production voice: ElevenLabs
TOXIC_MEASURED = 42.408   # run_toxic_rivers_first_emperor_1796853806: 94 words at the measurement voice
TOXIC_TAKE = 39.44        # ElevenLabs (Lw3t0NVPjUgkx9YLkoH0) read it in 39.44 s, and 39.44 s again when read again


def _ninety_four(curated_payload):
    pkg = _ninety(curated_payload)
    text = pkg.narration_script.replace(pkg.closing_sentence, "It stayed sealed underground. "
                                        + pkg.closing_sentence)
    return ScriptPackage.model_validate(dict(pkg.model_dump(), narration_script=text))


def test_the_toxic_rivers_script_is_extended_before_the_elevenlabs_voice(dev_paces, monkeypatch, curated_payload):
    """Dev, 2026-12-09 15:56: 94 words passed at ElevenLabs' one recorded take (42.408 s x 1.0291 = 43.6 s) and read
    39.44 s. Judged with that one take widened by 6%, the draft is extended before any voice is paid for."""
    monkeypatch.setattr(audio_engine, "measure_spoken_seconds", lambda text, speed=1.0: TOXIC_MEASURED / speed)
    monkeypatch.setattr(script_engine, "record_word_pace", lambda *a, **k: None)
    pkg = _ninety_four(curated_payload)
    assert len(pkg.narration_script.split()) == 94
    assert TOXIC_MEASURED * 1.0291 > 42                                  # how it passed: one take, no width
    with audio_engine.run_voice(ELEVEN):
        text = " ".join(script_engine.spoken_length_problems(pkg))
    assert "This draft is 94 words; extend the narration to" in text and "more verified facts" in text


def test_after_both_takes_the_elevenlabs_window_reaches_the_slow_reading(dev_paces, monkeypatch):
    """Once the take is recorded (calibrate_pace: 39.44 / 42.408 = 0.930), three takes are trusted as measured: the
    window's fast end is that take, so the next scripts are planned for it."""
    data = json.loads(dev_paces.read_text(encoding="utf-8"))
    data[ELEVEN] += [round(TOXIC_TAKE / TOXIC_MEASURED, 4)] * 2
    dev_paces.write_text(json.dumps(data), encoding="utf-8")
    assert audio_engine.pace_range(ELEVEN) == (0.93, 1.0291)
    window = script_engine.length_window(TOXIC_MEASURED / 94, *audio_engine.pace_range(ELEVEN))
    assert window.low * TOXIC_MEASURED / 94 * 0.93 >= script_engine.SHORTEST_PLANNED


def test_a_short_elevenlabs_take_is_extended_never_read_again(db, monkeypatch, tmp_path, curated_payload):
    short = dict(_ninety_four(curated_payload).model_dump(), origin="claude", guardrail_passed=True)
    added = " ".join(["Builders cut it from soft volcanic rock."] * 2)
    longer = dict(short, narration_script=short["narration_script"].replace(
        short["closing_sentence"], added + " " + short["closing_sentence"]))
    coord, seen = _coordinator(db, monkeypatch, tmp_path, short, [TOXIC_TAKE, 43.2], longer, provider="elevenlabs")
    from PIL import Image
    from test_rc93_pictures import a_row

    from src import prevoice_lines as pl
    from src.credits import save_credits

    # Both the first paid take and the extension must pass the current picture check.
    folder = tmp_path / "assets" / "01_topic"
    folder.mkdir(parents=True)
    monkeypatch.setattr(config, "ASSETS_DIR", folder.parent)
    monkeypatch.setattr(coord.visual_engine, "assets_dir", folder.parent)
    media = []
    for n, _ in enumerate(pl.sentences(longer["narration_script"])):
        path = folder / f"shot_{n}.png"
        Image.new("RGB", (180, 320), (15, 70, n)).save(path)
        media.append(path)
    save_credits(folder, dict(reviewed=True, reviewed_by="operator", images=[a_row(p.name) for p in media]))
    monkeypatch.setattr(coord.visual_engine, "get_scene_sequence", lambda t: media)
    monkeypatch.setattr("src.beat_images.without_burned_in_text", lambda files, *a, **kw: files)
    checked = []

    def judge(narration, photos, title):
        checked.append(len(narration.split()))
        assert len(photos) >= len(pl.sentences(narration))
        return [dict(sentence=s, kind="shown", visual="named_subject", photo=i)
                for i, s in enumerate(pl.sentences(narration), 1)]
    monkeypatch.setattr(pl, "judge", judge)
    db.create_run("r_toxic", "01_topic")
    run_dir = tmp_path / "r_toxic"
    run_dir.mkdir()
    out = coord._produce_and_publish({"id": "01_topic", "title": "Topic 1"}, "r_toxic", run_dir, True, True, "queued")
    assert out == {"status": "pending_approval"}
    assert checked == [94, 108]
    assert seen["voiced"] == [94, 108]                       # extended and voiced once more; never read again as is
    assert "This draft is 94 words; extend the narration to 102-" in seen["notes"][1]   # at 39.44 s / 94 words
    assert set(seen["judged"]) == {"elevenlabs:Lw3t0NVPjUgkx9YLkoH0:" + config.ELEVENLABS_MODEL}
    voice = json.loads((run_dir / "voice.json").read_text(encoding="utf-8"))
    assert voice["short_take_recovery"] == {"seconds": 39.44, "words_before": 94, "words_after": 108,
                                            "seconds_after": 43.2}


# ------------------------------------------------------------------------------ review round 2 (F1, F3)
def _extendable(curated_payload):
    short = dict(_ninety(curated_payload).model_dump(), origin="claude", guardrail_passed=True)
    longer = dict(short, narration_script=short["narration_script"].replace(
        short["closing_sentence"], "Builders cut it from soft volcanic rock. " + short["closing_sentence"]))
    return short, longer


def test_the_photo_pool_gate_runs_on_the_extension_before_the_second_take(db, monkeypatch, tmp_path,
                                                                          curated_payload):
    """Review F1: the extension adds photo beats; a pool that cannot cover them stops the run before the second take
    is paid for (the QF-58 Option A gate), not at render after both."""
    import main
    from src.visual_engine import MissingAssetsError
    short, longer = _extendable(curated_payload)
    coord, seen = _coordinator(db, monkeypatch, tmp_path, short, [DODECA_AZURE_TAKE, 44.0], longer)
    gated = []
    real = main.host_state

    class Credited:   # main's view only: a Reel whose pool has its credits (the gate's condition)
        def __getattr__(self, name):
            return getattr(real, name)

        @staticmethod
        def exists(path):
            return True
    monkeypatch.setattr(main, "host_state", Credited())
    monkeypatch.setattr(main.config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(main.config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr("src.scene_planner.estimated_photo_beats", lambda text, graphics: len(text.split()) - 85)
    monkeypatch.setattr("src.asset_pipeline.ensure_pool",
                        lambda topic, assets_dir=None, beats=None: gated.append(len(beats)) or len(beats) < 10)
    monkeypatch.setattr("src.asset_pipeline.pool_ready", lambda tid, assets_dir=None: False)
    monkeypatch.setattr("src.asset_pipeline.not_ready_reason", lambda tid, assets_dir=None: "9 photos for 12 beats")
    db.create_run("r_pool", "01_topic")
    run_dir = tmp_path / "r_pool"
    run_dir.mkdir()
    with pytest.raises(MissingAssetsError, match="not ready before the voice: 9 photos for 12 beats"):
        coord._produce_and_publish({"id": "01_topic", "title": "Topic 1"}, "r_pool", run_dir, True, True, "queued")
    assert gated == [5, 12]                                                   # before each take: 90, then 97 words
    assert seen["voiced"] == [90]                                             # the second take was never paid for


def test_a_recovery_take_over_the_ceiling_gets_the_same_faster_read(db, monkeypatch, tmp_path, curated_payload):
    """Review F3: the recovery take goes through _fit_take's ceiling handling: Azure over the voice ceiling is read
    once more at the rate the overrun needs, as a first take would be."""
    monkeypatch.setattr(config, "SPEECH_SPEEDUP_MAX", 1.08)
    short, longer = _extendable(curated_payload)
    coord, seen = _coordinator(db, monkeypatch, tmp_path, short, [DODECA_AZURE_TAKE, 56.2, 52.0], longer)
    db.create_run("r_long", "01_topic")
    run_dir = tmp_path / "r_long"
    run_dir.mkdir()
    out = coord._produce_and_publish({"id": "01_topic", "title": "Topic 1"}, "r_long", run_dir, True, True, "queued")
    assert out == {"status": "pending_approval"}
    assert seen["voiced"] == [90, 97, 97] and seen["speeds"] == [1.0, 1.0, 1.05]
    voice = json.loads((run_dir / "voice.json").read_text(encoding="utf-8"))
    assert voice["first_take"] == {"seconds": 41.14, "band": "short"}            # the first take stays the record
    assert voice["short_take_recovery"]["seconds_after"] == 52.0
