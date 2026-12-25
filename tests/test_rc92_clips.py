"""rc92: a film clip picked by hand for one topic (docs/reviews/rc92-clips-2026-12-25/README.md).

- A clip is real only when its own record says so; any other is a reconstruction: labelled RECONSTRUCTION for its whole
  time, never called real or film, and never claimed to be AI.
- src/clips.py cuts the stated part and window of an original, refuses a cut, and says which check did not run.
- A wide clip is a window on a plain ground; no clip freezes past its end; a context clip needs a line that names it.
- A share-alike clip needs the setting and sound that may go out under CC BY-SA 4.0; the credits say what was changed.
"""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from src import ai_label, archive_film, clips, config, credits, credits_page, footage, scene_planner, short_caption
from src import video_composer as vc
from src import video_qa
from src.audio_provenance import share_alike_refusal

SA = {"license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
      "source_url": "https://commons.wikimedia.org/wiki/File:Clip.webm", "title": "Old Temple",
      "artist": "ZDF/Terra X/Ann Example/Bo Example", "attribution_required": True, "provider": "commons"}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required")


def _clip(folder: Path, record: dict | None, name="footage_01.mp4") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"clip")
    Image.new("RGB", (8, 8)).save(path.with_suffix(".jpg"))
    if record is not None:
        path.with_suffix(".json").write_text(json.dumps(record), encoding="utf-8")
    return path


def _film(path: Path, parts: str = "testsrc2=s=640x360:r=25:d=8") -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", parts, "-pix_fmt", "yuv420p",
                    str(path)], check=True)
    return path


# ---------------------------------------------------------------- truth
@pytest.mark.parametrize("record", [{}, {"shows": "reconstruction"}, {"shows": "Real film"}, {"shows": True},
                                    {"place_specific": True, "provider": "archive.org"}])
def test_a_clip_not_recorded_as_real_is_a_reconstruction_everywhere(tmp_path, record):
    clip = _clip(tmp_path, {"title": "Old Temple", **record})
    for path in (clip, clip.with_suffix(".jpg")):   # its still too
        assert ai_label.on_screen(path)[0] == "reconstruction"
        assert ai_label.disclosure(path) == "RECONSTRUCTION" and not ai_label.is_ai_picture(path)
    said = [video_qa.beat_tag(clip), scene_planner._clip_label(clip), footage.footage_kind(record)]
    assert all("reconstruction" in s.lower() for s in said)
    assert not any(x in s.lower() for s in said for x in ("real archive", "real video", "footage of", "archival"))
    assert ai_label.untraced_scenes([clip]) == []


def test_a_clip_recorded_as_real_keeps_its_words(tmp_path):
    clip = _clip(tmp_path, {"title": "Old Temple", "shows": "real", "place_specific": True})
    assert ai_label.on_screen(clip) == ("real", "") and ai_label.disclosure(clip) == ""
    assert "real archive film" in video_qa.beat_tag(clip)
    assert footage.footage_kind({"shows": "real", "place_specific": True}) == footage.FOOTAGE_SITE


def test_an_unreadable_record_is_unknown_and_an_ai_made_clip_is_ai(tmp_path):
    clip = _clip(tmp_path, None)
    clip.with_suffix(".json").write_text("{", encoding="utf-8")
    assert ai_label.on_screen(clip)[0] == "unknown"
    assert ai_label.on_screen(_clip(tmp_path, {"shows": "real", "ai_generated": True}, "footage_02.mp4"))[0] == "ai"


def test_a_reconstruction_does_not_turn_the_ai_label_on(tmp_path):
    clip = _clip(tmp_path, {"title": "Old Temple"})
    master = tmp_path / "m.mp4"
    master.with_suffix(".composition.json").write_text(json.dumps({"scenes": {str(clip): "x"}}), encoding="utf-8")
    assert ai_label.assess_video(master, None, setting=False)["on"] is False


# ---------------------------------------------------------------- the label
def test_the_label_is_the_ai_badge_with_its_own_word():
    for size in ((1080, 1920), (1920, 1080)):
        ai, clip = vc.recon_badge_geometry(*size), vc.recon_badge_geometry(*size, label=vc.CLIP_BADGE_LABEL)
        assert [t for t, _ in clip["lines"]] == ["RECONSTRUCTION"] and "AI" not in vc.CLIP_BADGE_LABEL.split()
        assert clip["box"][:2] == ai["box"][:2] and clip["px"] == ai["px"] and clip["plate"][1] == ai["plate"][1]
        assert clip["plate"][0] > ai["plate"][0]


def test_covers_carry_the_word_and_no_slide_shows_a_frame(tmp_path):
    from src import cover_design, still_layout
    from src import youtube_thumbnail as yt
    frame = _clip(tmp_path, {"title": "Old Temple"}).with_suffix(".jpg")
    word = ai_label.disclosure(frame)
    lay = still_layout.Layout("reel_cover", (1080, 1920), (0, 0, 1080, 1920))
    lay.meta["composition"] = {"image_box": [84, 560, 996, 1100]}
    cover_design._provenance(Image.new("RGB", (1080, 1920), (240, 236, 228)), lay, word)
    assert lay.meta["provenance"]["label"] == "RECONSTRUCTION"
    assert yt._provenance(Image.new("RGB", (yt.W, yt.H), (240, 236, 228)), word)[1].text == "RECONSTRUCTION"
    kept, left = ai_label.real_stills([frame])
    assert kept == [] and left == [frame]
    why = ai_label.no_real_photo_reason(left, "carousel")
    assert "reconstruction frame" in why and "AI" not in why


def test_the_release_holds_an_unlabelled_reconstruction_and_a_frozen_clip(tmp_path):
    from src.release import clip_checks
    clip, master = _clip(tmp_path, {"title": "Old Temple"}), tmp_path / "m.mp4"

    def checks(**manifest):
        master.with_suffix(".composition.json").write_text(json.dumps({"scenes": {str(clip): "x"}, **manifest}),
                                                           encoding="utf-8")
        return {c["name"]: c["status"] for c in clip_checks(master)}
    assert checks() == {"reconstruction_label": "needs_review"}   # composed before the label
    assert checks(reconstruction_labelled=["footage_01.mp4"]) == {"reconstruction_label": "pass"}
    both = checks(reconstruction_labelled=["footage_01.mp4"], clips_frozen=["footage_01.mp4"])
    assert both["clip_length"] == "needs_review"
    clip.with_suffix(".json").write_text(json.dumps({"shows": "real"}), encoding="utf-8")
    assert checks() == {}


@needs_ffmpeg
def test_a_composed_reel_labels_the_clip_for_its_whole_time_in_its_window(tmp_path):
    """photo | clip | photo at hard cuts (frames 45 and 90): the word's plate stands on frames 45 to 89 and on no photo
    frame, and the clip's window is on its ground above and below."""
    import soundfile as sf

    from src.audio_engine import AudioEngine
    t = np.arange(48000 * 4) / 48000
    voice = tmp_path / "voiceover.wav"
    sf.write(voice, 0.3 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)), 48000)
    bed = AudioEngine().generate_ambient_bed(4.0, tmp_path / "ambient_bed.wav")
    photos = []
    for n in (1, 2):
        photos.append(tmp_path / f"0{n}_commons.jpg")
        Image.new("RGB", (1200, 2100), (200, 190, 170)).save(photos[-1])
    (tmp_path / "credits.json").write_text(json.dumps([{"file": p.name} for p in photos]), encoding="utf-8")
    info = {"width": 640, "height": 360, "duration": 3.0, "segment": {"seconds": 3.0}}
    clip = tmp_path / "footage" / "footage_01.mp4"
    clip.parent.mkdir()
    footage.make_segment(_film(tmp_path / "f.mp4", "color=c=0xC8BEAA:s=640x360:r=25:d=3"), info, clip)
    clip.with_suffix(".json").write_text(json.dumps({"framing": "window", "seconds": 3.0}), encoding="utf-8")
    master = tmp_path / "t_master.mp4"
    words = [{"word": w, "start": 0.3 + 0.9 * i, "dur": 0.5} for i, w in enumerate("Old walls still stand.".split())]
    vc.VideoComposer().compose_video([photos[0], clip, photos[1]], voice, bed, words, 4.0, master,
                                     durations=[1.5, 1.5, 1.0])
    manifest = json.loads(master.with_suffix(".composition.json").read_text(encoding="utf-8"))
    assert manifest["reconstruction_labelled"] == ["footage_01.mp4"] and manifest["clips_frozen"] == []
    assert manifest["ai_label_untraced"] == [] and [1.5, 3.0] in manifest["full_image_spans"]
    captions = (tmp_path / "t_master_captions.ass").read_text(encoding="utf-8")
    drawn = [ln for ln in captions.splitlines() if ",ReconBadge,," in ln]
    assert len(drawn) == 1 and drawn[0].endswith("RECONSTRUCTION")
    # the badge's letters, by the brightest pixel in its text rows (the ground is dark, the photos plain)
    x0, y0, x1, y1 = vc.recon_badge_geometry(1080, 1920, label=vc.CLIP_BADGE_LABEL)["box"]
    w, h = (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    crop = f"crop={w}:{h}:{x0 // 2 * 2}:{y0 // 2 * 2}"
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(master), "-vf", crop, "-f", "rawvideo", "-pix_fmt", "gray",
                          "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(out, np.uint8).reshape(-1, w * h)
    word = [i for i, f in enumerate(frames) if int(f.max()) - int(f.min()) > 120]
    assert word == list(range(45, 90)), word


# ---------------------------------------------------------------- the segment and the window
def test_a_wide_window_when_an_upright_crop_would_enlarge_too_much():
    part = {"segment": {"seconds": 6}}
    assert footage.windowed({"width": 1574, "height": 1080, **part})      # 1.78 times
    assert not footage.windowed({"width": 2560, "height": 1440, **part})  # 1.33 times
    assert footage.windowed({"width": 2560, "height": 1440})              # an old record: whole, as before
    assert not footage.windowed({"width": 1080, "height": 1920})
    kind, graph = footage.frame_filter({"width": 1574, "height": 1080, **part})
    assert kind == "-vf" and "pad=1080:1920:0:" in graph and "blur" not in graph
    top = int(graph.split("pad=1080:1920:0:")[1].split(":")[0])
    height = int(graph.split("scale=1080:")[1].split(":")[0])
    assert top >= vc.recon_badge_geometry(1080, 1920)["box"][3] and top + height <= vc._caption_band_top(1080, 1920)


@needs_ffmpeg
def test_the_stated_part_and_window_are_cut_and_the_checks_are_said(tmp_path, monkeypatch):
    film = _film(tmp_path / "film.mp4")
    record = {"id": "x1", "match": "strong", **SA}
    made = clips.cut(film, record, tmp_path / "out", 1.0, (100, 0, 540, 360), 4.0)
    rec = json.loads(made.with_suffix(".json").read_text(encoding="utf-8"))
    info = footage.probe(made)
    assert (info["width"], info["height"]) == (540, 360) and abs(info["duration"] - 4.0) < 0.1
    assert rec["segment"] == {"start_s": 1.0, "seconds": 4.0}
    assert rec["window"] == {"x": 100, "y": 0, "w": 540, "h": 360}
    assert rec["shows"] == "reconstruction" and rec["checks"]["cuts"] == "passed"
    assert rec["checks"]["title, text, mark and presenter"] == "not run"
    assert "not checked: title, text, mark and presenter" in archive_film.clip_words(rec)
    assert "labelled RECONSTRUCTION" in archive_film.clip_words(rec)
    assert footage.segment_problem(rec, info) == ""
    assert "not the segment" in footage.segment_problem(rec, footage.probe(film))   # the uncut original in its place
    segment = footage.make_segment(made, {**info, "segment": rec["segment"]}, tmp_path / "footage_01.mp4")
    assert abs(footage.probe(segment)["duration"] - 4.0) < 0.1                       # whole, never the 35 % rule

    monkeypatch.setattr(clips, "look", lambda *a: (_ for _ in ()).throw(RuntimeError("no provider")))
    made = clips.cut(film, record, tmp_path / "out", 1.0, (0, 0, 640, 360), 4.0, ask=True)
    rec = json.loads(made.with_suffix(".json").read_text(encoding="utf-8"))
    assert rec["checks"]["title, text, mark and presenter"].startswith("could not run")


@needs_ffmpeg
def test_a_cut_a_title_and_a_wrong_part_are_refused_and_leave_nothing(tmp_path, monkeypatch):
    two = _film(tmp_path / "two.mp4", "color=c=red:s=320x180:r=25:d=4[a];"
                                       "color=c=white:s=320x180:r=25:d=4[b];[a][b]concat")
    record = {"id": "x1", **SA}
    with pytest.raises(clips.Refused, match="has a cut"):
        clips.cut(two, record, tmp_path / "out", 1.0, (0, 0, 320, 180), 6.0)
    titled = clips.Seen(text=True, mark=False, presenter=False, cut=False, note="a title")
    monkeypatch.setattr(clips, "look", lambda *a: titled)
    with pytest.raises(clips.Refused, match="shows a text"):
        clips.cut(two, record, tmp_path / "out", 0.0, (0, 0, 320, 180), 3.0, ask=True)
    for bad in ({"start": 5.0}, {"seconds": 2.0}, {"window": (0, 0, 640, 180)}, {"window": (1, 0, 318, 180)}):
        with pytest.raises(clips.Refused):
            clips.cut(two, record, tmp_path / "out", bad.get("start", 0.0), bad.get("window", (0, 0, 320, 180)),
                      bad.get("seconds", 3.5))
    assert not list((tmp_path / "out").glob("*"))


# ---------------------------------------------------------------- placement
def test_a_clip_never_freezes_and_a_context_clip_needs_its_place_or_time():
    strong = {"segment": {"seconds": 4}, "seconds": 4.0, "match": "strong"}
    assert footage.placement_problem(strong, "A line.", 4.0) == ""
    assert "shorter than its line" in footage.placement_problem(strong, "A line.", 4.4)
    context = {**strong, "match": "context", "line_names": ["Thebes"]}
    assert footage.placement_problem(context, "West of Thebes lie the kings.", 3) == ""
    assert "context clip" in footage.placement_problem(context, "The statue sang at dawn.", 3)
    rome = {**context, "line_names": ["Rome", "1200"]}
    assert footage.placement_problem(rome, "In ROME, they built it.", 3) == ""
    assert "context clip" in footage.placement_problem(rome, "The chrome shone.", 3)   # whole words only
    assert "context clip" in footage.placement_problem({**strong, "match": None}, "Thebes.", 3)   # not said: context
    assert footage.placement_problem({"title": "an old record"}, "Any line.", 4.5) == ""


def test_the_planner_keeps_the_placement_rules(tmp_path, monkeypatch):
    from src.models import ScenePlan
    stills = []
    for k in range(4):
        stills.append(tmp_path / f"s{k}.jpg")
        Image.new("RGB", (10, 10)).save(stills[-1])
    base = {"segment": {"seconds": 6}, "seconds": 6.0}
    named = _clip(tmp_path / "f", {**base, "match": "context", "line_names": ["Thebes"]}, "footage_01.mp4")
    short = _clip(tmp_path / "f", {**base, "match": "strong", "seconds": 2.0}, "footage_02.mp4")
    good = _clip(tmp_path / "f", {**base, "match": "strong"}, "footage_03.mp4")
    texts = ["Opening.", "Nothing about it.", "A long line.", "The temple itself.", "More.", "End."]
    beats = [{"start": i * 3.0, "end": (i + 1) * 3.0, "text": x} for i, x in enumerate(texts)]
    monkeypatch.setattr(scene_planner, "claude_available", lambda: True)
    plan = ScenePlan(images=[1, 5, 6, 7, 2, 3], notes="n")
    monkeypatch.setattr(scene_planner, "structured_call", lambda *a, **k: plan)
    chosen, _, _ = scene_planner.plan_scenes(beats, [*stills, named, short, good])
    assert named not in chosen and short not in chosen and chosen.count(good) == 1 and chosen[3] == good
    replaced = {r["file"]: r["step"] for r in scene_planner.last_footage_trace()["replaced"]}
    assert set(replaced) == {str(named), str(short)} and "names its place" in replaced[str(named)]


# ---------------------------------------------------------------- rights
def _sound(run: Path, voice="elevenlabs", **bed) -> None:
    run.mkdir(parents=True, exist_ok=True)
    (run / "voiceover.wav.rights.json").write_text(json.dumps({"provider": voice}), encoding="utf-8")
    (run / "ambient_bed.wav.rights.json").write_text(
        json.dumps({"origin": "none", "sources": [], **bed}), encoding="utf-8")


def test_sound_without_recorded_terms_refuses_a_share_alike_clip(tmp_path, monkeypatch):
    from src import voice_licence
    assert "no rights record" in share_alike_refusal(tmp_path)
    _sound(tmp_path, origin="elevenlabs", sources=[{"provider": "elevenlabs"}],
           sound_effects=[{"provider": "elevenlabs-sound-effects"}])
    said = share_alike_refusal(tmp_path)
    assert "the voice (elevenlabs)" in said and "the music (elevenlabs)" in said and "the sound effects" in said
    monkeypatch.setattr(voice_licence, "SHARE_ALIKE_CLEARED", {"elevenlabs-voice-test": "terms, read on a date"})
    _sound(tmp_path, "elevenlabs-voice-test", origin="library", sources=[{"license": "CC BY 4.0"}])
    assert share_alike_refusal(tmp_path) == ""
    _sound(tmp_path, "elevenlabs-voice-test", origin="library", sources=[{"license": "CC BY-NC 4.0"}])
    assert "the music" in share_alike_refusal(tmp_path)


@needs_ffmpeg
def test_the_loader_takes_a_share_alike_clip_only_where_it_may(tmp_path, monkeypatch):
    from src import voice_licence
    folder = tmp_path / "assets" / "t" / "footage"
    made = clips.cut(_film(tmp_path / "film.mp4"), {"id": "x1", "match": "strong", **SA}, folder, 0.0,
                     (100, 0, 540, 360), 4.0)
    rec = json.loads(made.with_suffix(".json").read_text(encoding="utf-8"))
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    run = tmp_path / "output" / "run_t"
    _sound(run)

    def load(allowed):
        monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", allowed)
        return footage.get_curated_footage("t", run / "footage")
    assert load(False) == ([], []) and "IMAGES_ALLOW_SHARE_ALIKE" in footage.left_out_note(run / "footage")
    assert load(True) == ([], []) and "the voice (elevenlabs)" in footage.left_out_note(run / "footage")
    monkeypatch.setattr(voice_licence, "SHARE_ALIKE_CLEARED", {"elevenlabs": "terms, read on a date"})
    loaded, records = load(True)
    assert len(loaded) == 1 and footage.left_out_note(run / "footage") == ""
    assert records[0]["changes"] == "Shortened, cropped, sound removed." and records[0]["framing"] == "window"
    assert records[0]["shows"] == "reconstruction" and records[0]["seconds"] == pytest.approx(4.0, abs=0.1)
    made.with_suffix(".json").write_text(json.dumps({**rec, "segment": {"start_s": 0, "seconds": 5}}), encoding="utf-8")
    assert load(True)[0] == [] and "not the segment" in footage.left_out_note(run / "footage")


def _ledger_asset(**more) -> dict:
    return {**SA, "path": "x/footage_01.mp4", "rights_status": "verified", "changes": footage.CLIP_CHANGES, **more}


def test_the_credits_name_the_makers_and_what_was_changed():
    required = credits.required_credits({"assets": [_ledger_asset()]})
    assert [i["kind"] for i in required] == ["share_alike", "image", "clips_adapted"]   # no photo: no photo notice
    text = "\n".join(i["line"] for i in required)
    assert "CC BY-SA 4.0" in text and "ZDF/Terra X/Ann Example/Bo Example" in text and SA["source_url"] in text
    assert "shortened, cropped, sound removed" in text
    assert all(credits.is_credit_line(i["line"]) and credits.is_attribution_line(i["line"]) for i in required)
    assert credits.credit_reach_problems({"caption": text}, required) == []
    assert credits.credit_reach_problems({"caption": text.replace(credits.CLIPS_ADAPTED_NOTICE, "")}, required)
    photo = {**SA, "path": "x/01.jpg", "title": "A photo"}   # a record from before: exactly what it asked for
    assert [i["kind"] for i in credits.required_credits({"assets": [photo]})] == ["share_alike", "image", "adapted"]


def test_the_page_and_the_short_line_carry_the_clip():
    required = credits.required_credits({"assets": [_ledger_asset()]})
    entry = credits_page.photo_entry(_ledger_asset(), footage.CLIP_CHANGES)
    version = {"id": credits_page.version_id("r"), "date": "2026-12-25", "photos": [entry], "music": [],
               "share_alike": True}
    html = credits_page.page_html({"title": "T", "versions": [version]})
    assert "Film clips" in html.replace("film clips", "Film clips") and "Shortened, cropped, sound removed." in html
    page = credits_page.Page.read("a", html, "r")
    assert page.missing(required) == []
    wrong = credits_page.page_html({"title": "T", "versions": [{**version, "photos": [
        {**entry, "changes": credits_page.VIDEO_CHANGES}]}]})
    assert [i["kind"] for i in credits_page.Page.read("a", wrong, "r").missing(required)] == ["image"]
    line = short_caption.credit_of(required)
    assert not line.problem and line.optional == 0   # the makers are never "and 1 more"
    assert line.line(0).startswith("📷 ZDF/Terra X/Ann Example/Bo Example (CC BY-SA, cropped)")


def test_a_clip_without_its_maker_is_held(monkeypatch):
    monkeypatch.setattr(config, "IMAGES_ALLOW_SHARE_ALIKE", True)
    nameless = _ledger_asset(artist="")
    assert short_caption.credit_of(credits.required_credits({"assets": [nameless]})).problem
    assert credits.rights_gap(nameless) == "author unknown"          # the release's asset_rights holds it
    cut = {"id": "x", "segment": {"start_s": 0, "seconds": 6}, **SA}
    assert archive_film.complete(cut) and archive_film.missing_fields({**cut, "artist": ""}) == ["artist"]
    assert archive_film.complete({k: v for k, v in {**cut, "artist": ""}.items() if k != "segment"})   # as before


def test_the_release_holds_a_share_alike_clip_whose_sound_may_not_follow(tmp_path, monkeypatch):
    from src import voice_licence
    from src.release import share_alike_sound_check
    _sound(tmp_path)
    clip = {"assets": [_ledger_asset()]}
    assert share_alike_sound_check(clip, tmp_path)[0]["status"] == "needs_review"
    assert share_alike_sound_check({"assets": [_ledger_asset(license="CC BY 4.0")]}, tmp_path) == []
    monkeypatch.setattr(voice_licence, "SHARE_ALIKE_CLEARED", {"elevenlabs": "terms, read on a date"})
    assert share_alike_sound_check(clip, tmp_path)[0]["status"] == "pass"
