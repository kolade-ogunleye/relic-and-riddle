"""rc92: a film clip picked by hand for one topic (docs/reviews/rc92-clips-2026-12-25/README.md).

- A clip is real only when its own record says so; any other is a reconstruction: labelled RECONSTRUCTION for its whole
  time, never called real or film, and never claimed to be AI.
- src/clips.py cuts the stated part and window of an original, refuses a cut, and says which check did not run.
- A wide clip is a window on a plain ground; no clip freezes past its end; a context clip needs a line that names it.
- A share-alike clip is never used; the credits name the makers and say what was changed.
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

BY = {"license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
      "source_url": "https://commons.wikimedia.org/wiki/File:Clip.webm", "title": "Old Temple",
      "artist": "ZDF/Terra X/Ann Example/Bo Example", "attribution_required": True, "provider": "commons"}
SA = {**BY, "license": "CC BY-SA 4.0", "license_url": "https://creativecommons.org/licenses/by-sa/4.0/"}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is required")


def _clip(folder: Path, record: dict | None, name="footage_01.mp4") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(b"clip")
    Image.new("RGB", (8, 8)).save(path.with_suffix(".jpg"))
    if record is not None:
        path.with_suffix(".json").write_text(json.dumps(record), encoding="utf-8")
    return path


def _film(path: Path, parts: str = "testsrc2=s=1280x720:r=25:d=8") -> Path:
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


def test_the_release_holds_a_frozen_clip_and_an_earlier_masters_unlabelled_one(tmp_path):
    from src.release import clip_length_check, screen_label_check
    clip, master = _clip(tmp_path, {"title": "Old Temple"}), tmp_path / "m.mp4"

    def write(**manifest):
        master.with_suffix(".composition.json").write_text(json.dumps({"scenes": {str(clip): "x"}, **manifest}),
                                                           encoding="utf-8")
    write()   # composed before the label
    assert [c["status"] for c in screen_label_check(master)] == ["needs_review"] and clip_length_check(master) == []
    write(clips_frozen=["footage_01.mp4"])
    assert clip_length_check(master)[0]["status"] == "needs_review"
    clip.with_suffix(".json").write_text(json.dumps({"shows": "real"}), encoding="utf-8")
    assert screen_label_check(master) == []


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
    info = {"width": 800, "height": 1080, "duration": 3.0, "segment": {"seconds": 3.0}}
    clip = tmp_path / "footage" / "footage_01.mp4"
    clip.parent.mkdir()
    footage.make_segment(_film(tmp_path / "f.mp4", "color=c=0xC8BEAA:s=800x1080:r=25:d=3"), info, clip)
    clip.with_suffix(".json").write_text(json.dumps({"framing": "window", "seconds": 3.0}), encoding="utf-8")
    master = tmp_path / "t_master.mp4"
    words = [{"word": w, "start": 0.3 + 0.9 * i, "dur": 0.5} for i, w in enumerate("Old walls still stand.".split())]
    vc.VideoComposer().compose_video([photos[0], clip, photos[1]], voice, bed, words, 4.0, master,
                                     durations=[1.5, 1.5, 1.0])
    manifest = json.loads(master.with_suffix(".composition.json").read_text(encoding="utf-8"))
    assert manifest["scene_frames"][1] == [str(clip), 45, 90] and manifest["clips_frozen"] == []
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
@pytest.mark.parametrize("size, height, top", [
    ((800, 1080), 1458, 231),    # as tall as a 1,080-line film goes: in the middle, the label and captions on it
    ((864, 1080), 1350, 285),
    ((800, 720), 972, 438),      # of 720 lines: up toward the label, its foot still under the captions
    ((1574, 1080), 742, 364)])   # the wide fallback: whole between the label and the captions
def test_the_window_takes_the_frame_and_carries_the_captions(size, height, top):
    from src.safe_zones import safe_box
    kind, graph = footage.frame_filter({"width": size[0], "height": size[1], "segment": {"seconds": 6}})
    assert kind == "-vf" and f"scale=1080:{height}:" in graph and f"pad=1080:1920:0:{top}:" in graph
    assert "blur" not in graph
    label, band = vc.recon_badge_geometry(1080, 1920)["box"], vc._caption_band_top(1080, 1920)
    if height > band - label[3]:
        assert top + height >= safe_box("reel")[3] + footage.WINDOW_AIR   # every caption line on the picture
    else:
        assert top >= label[3] and top + height <= band
    assert not top < label[3] or top < label[1]                           # the label on it or over it, never across


def test_an_upright_window_fills_and_an_old_wide_film_stays_whole():
    assert not footage.windowed({"width": 1216, "height": 2160, "segment": {"seconds": 6}})
    assert not footage.windowed({"width": 1080, "height": 1920}) and footage.windowed({"width": 2560, "height": 1440})


@needs_ffmpeg
def test_the_stated_part_and_window_are_cut_and_the_checks_are_said(tmp_path, monkeypatch):
    film = _film(tmp_path / "film.mp4")
    record = {"id": "x1", "match": "strong", **BY}
    made = clips.cut(film, record, tmp_path / "out", 1.0, (200, 0, 800, 720), 4.0)
    rec = json.loads(made.with_suffix(".json").read_text(encoding="utf-8"))
    info = footage.probe(made)
    assert (info["width"], info["height"]) == (800, 720) and abs(info["duration"] - 4.0) < 0.1
    assert rec["segment"] == {"start_s": 1.0, "seconds": 4.0}
    assert rec["window"] == {"x": 200, "y": 0, "w": 800, "h": 720, "enlarged": 1.35}
    assert rec["shows"] == "reconstruction" and rec["checks"]["cuts"] == "passed" and rec["clip_id"] == "x1"
    assert rec["checks"]["title, text, mark and presenter"] == "not run"
    assert "not checked: title, text, mark and presenter" in archive_film.clip_words(rec)
    assert "labelled RECONSTRUCTION" in archive_film.clip_words(rec)
    assert footage.segment_problem(rec, info) == ""
    assert "not the segment" in footage.segment_problem(rec, footage.probe(film))   # the uncut original in its place
    segment = footage.make_segment(made, {**info, "segment": rec["segment"]}, tmp_path / "footage_01.mp4")
    assert abs(footage.probe(segment)["duration"] - 4.0) < 0.1                       # whole, never the 35 % rule

    monkeypatch.setattr(clips, "look", lambda *a: (_ for _ in ()).throw(RuntimeError("no provider")))
    made = clips.cut(film, record, tmp_path / "out", 1.0, (0, 0, 1280, 720), 4.0, ask=True)
    rec = json.loads(made.with_suffix(".json").read_text(encoding="utf-8"))
    assert rec["checks"]["title, text, mark and presenter"].startswith("could not run")


@needs_ffmpeg
def test_a_cut_a_title_and_a_wrong_part_are_refused_and_leave_nothing(tmp_path, monkeypatch):
    two = _film(tmp_path / "two.mp4", "color=c=red:s=1280x720:r=25:d=4[a];"
                                       "color=c=white:s=1280x720:r=25:d=4[b];[a][b]concat")
    record = {"id": "x1", **BY}
    with pytest.raises(clips.Refused, match="has a cut"):
        clips.cut(two, record, tmp_path / "out", 1.0, (0, 0, 1280, 720), 6.0)
    titled = clips.Seen(text=True, mark=False, presenter=False, cut=False, note="a title")
    monkeypatch.setattr(clips, "look", lambda *a: titled)
    with pytest.raises(clips.Refused, match="shows a text"):
        clips.cut(two, record, tmp_path / "out", 0.0, (0, 0, 1280, 720), 3.0, ask=True)
    for bad in ({"start": 5.0}, {"seconds": 2.0}, {"window": (0, 0, 1920, 720)}, {"window": (1, 0, 900, 720)},
                {"window": (0, 0, 798, 720)}):   # 1.35 times enlarged is the most
        with pytest.raises(clips.Refused):
            clips.cut(two, record, tmp_path / "out", bad.get("start", 0.0), bad.get("window", (0, 0, 1280, 720)),
                      bad.get("seconds", 3.5))
    assert not list((tmp_path / "out").glob("*"))


# ---------------------------------------------------------------- placement
def test_a_clip_never_freezes_and_a_context_clip_needs_its_place_or_time():
    strong = {**BY, "segment": {"seconds": 4}, "seconds": 4.0, "match": "strong"}
    assert footage.placement_problem(strong, "A line.", 4.0) == ""
    assert "shorter than its line" in footage.placement_problem(strong, "A line.", 4.4)
    context = {**strong, "match": "context", "line_names": ["Thebes"]}
    assert footage.placement_problem(context, "West of Thebes lie the kings.", 3) == ""
    assert "context clip" in footage.placement_problem(context, "The statue sang at dawn.", 3)
    rome = {**context, "line_names": ["Rome", "1200"]}
    assert footage.placement_problem(rome, "In ROME, they built it.", 3) == ""
    assert "context clip" in footage.placement_problem(rome, "The chrome shone.", 3)   # whole words only
    assert "context clip" in footage.placement_problem({**strong, "match": None}, "Thebes.", 3)   # not said: context
    assert footage.placement_problem({"title": "an old record", "license": "Public domain"}, "Any line.", 4.5) == ""
    assert "licence" in footage.placement_problem({**strong, "license": "CC BY-NC 4.0"}, "A line.", 3)


def test_the_planner_keeps_the_placement_rules(tmp_path, monkeypatch):
    from src.models import ScenePlan
    stills = []
    for k in range(4):
        stills.append(tmp_path / f"s{k}.jpg")
        Image.new("RGB", (10, 10)).save(stills[-1])
    base = {**BY, "segment": {"seconds": 6}, "seconds": 6.0}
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


def test_a_clip_is_placed_again_on_the_beats_the_video_has(tmp_path):
    """Review M1. Before: a pause moved into the beat beside a still made a 4 s clip stand 4.5 s, and a line joined or
    cut after the plan was never read again."""
    stills = []
    for k in range(3):
        stills.append(tmp_path / f"s{k}.jpg")
        Image.new("RGB", (10, 10), (k * 40, 0, 0)).save(stills[-1])
    record = {**BY, "segment": {"seconds": 4}, "seconds": 4.0, "match": "strong"}
    clip = _clip(tmp_path / "f", record)
    limit = config.REEL_PHOTO_HOLD_MAX
    beats = [{"start": 0.0, "end": limit + .6, "text": "one two"},
             {"start": limit + .6, "end": limit + 4.5, "text": "three"}]
    words = [{"word": "one", "start": .2, "dur": .4}, {"word": "two", "start": 1, "dur": .5},
             {"word": "three", "start": limit + .7, "dur": .4}]
    _, durations, moves = scene_planner.fit_holds(beats, [stills[0], clip], [limit + .6, 3.9], words)
    assert durations[1] <= 4.0 and moves == []             # no time is given to a clip that has none left

    trace = {}
    scenes, changed = scene_planner.place_clips_again(beats, [stills[0], clip], [3.0, 4.5], stills, trace)
    assert changed == [1] and scenes == [stills[0], stills[1]]
    assert "shorter than its line" in trace["replaced"][0]["step"]
    clip.with_suffix(".json").write_text(json.dumps({**record, "match": "context", "line_names": ["Thebes"]}))
    assert scene_planner.place_clips_again(beats, [stills[0], clip], [3.0, 3.0], stills)[1] == [1]
    beats[1]["text"] = "At Thebes."
    assert scene_planner.place_clips_again(beats, [stills[0], clip], [3.0, 3.0], stills) == ([stills[0], clip], [])


# ---------------------------------------------------------------- rights
@needs_ffmpeg
def test_a_share_alike_clip_is_never_used_and_a_cc_by_clip_is(tmp_path, monkeypatch):
    folder, film = tmp_path / "assets" / "t" / "footage", _film(tmp_path / "film.mp4")
    record, window = {"id": "x1", "match": "strong", **BY}, (200, 0, 800, 720)
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr("src.credits.share_alike_kept", lambda: True)   # a run that keeps such photos
    with pytest.raises(clips.Refused, match="A CC BY 4.0, CC0 or public-domain clip can be used"):
        clips.cut(film, {**record, **SA}, folder, 0.0, window, 4.0)
    made = clips.cut(film, record, folder, 0.0, window, 4.0)
    rec = json.loads(made.with_suffix(".json").read_text(encoding="utf-8"))
    work = tmp_path / "output" / "run_t" / "footage"

    def load(**change):
        made.with_suffix(".json").write_text(json.dumps({**rec, **change}), encoding="utf-8")
        return footage.get_curated_footage("t", work)
    loaded, records = load()
    assert len(loaded) == 1 and footage.left_out_note(work) == ""
    assert records[0]["changes"] == "Shortened, cropped, sound removed." and records[0]["framing"] == "window"
    assert records[0]["shows"] == "reconstruction" and records[0]["seconds"] == pytest.approx(4.0, abs=0.1)
    assert load(**SA) == ([], [])
    said = footage.left_out_note(work)
    assert "must itself be published under CC BY-SA 4.0" in said
    assert "our voice, music and sound effects cannot be" in said
    assert load(segment={"start_s": 0, "seconds": 5})[0] == [] and "not the segment" in footage.left_out_note(work)


def test_the_film_sheet_and_the_release_refuse_a_share_alike_clip(tmp_path):
    from src.release import clip_licence_check
    cut = {"id": "x", "segment": {"start_s": 0, "seconds": 6}}
    assert archive_film.complete({**cut, **BY}) and not archive_film.complete({**cut, **SA})
    card = archive_film.card(tmp_path, {"id": "t", "title": "T"}, items=[(_clip(tmp_path, {}), {**cut, **SA})])
    assert "held: its licence is CC BY-SA 4.0" in card and "A CC BY 4.0" in card and "only be dropped" in card
    assert clip_licence_check({"assets": [_ledger_asset()]}) == []
    held = clip_licence_check({"assets": [_ledger_asset(**SA)]})
    assert held[0]["status"] == "needs_review" and "CC BY 4.0, CC0" in held[0]["detail"][0]
    assert clip_licence_check({"assets": [{**SA, "path": "x/01.jpg"}]}) == []   # photos: not changed here


def _ledger_asset(**more) -> dict:
    return {**BY, "path": "x/footage_01.mp4", "rights_status": "verified", "changes": footage.CLIP_CHANGES, **more}


def test_the_credits_name_the_makers_and_what_was_changed():
    required = credits.required_credits({"assets": [_ledger_asset()]})
    assert [i["kind"] for i in required] == ["image", "clips_adapted"]   # no photo: no photo notice
    text = "\n".join(i["line"] for i in required)
    assert "CC BY 4.0" in text and "ZDF/Terra X/Ann Example/Bo Example" in text and BY["source_url"] in text
    assert "shortened, cropped, sound removed" in text
    assert all(credits.is_credit_line(i["line"]) and credits.is_attribution_line(i["line"]) for i in required)
    assert credits.credit_reach_problems({"caption": text}, required) == []
    assert credits.credit_reach_problems({"caption": text.replace(credits.CLIPS_ADAPTED_NOTICE, "")}, required)
    photo = {**BY, "path": "x/01.jpg", "title": "A photo"}   # a record from before: exactly what it asked for
    assert [i["kind"] for i in credits.required_credits({"assets": [photo]})] == ["image", "adapted"]


def test_the_page_and_the_short_line_carry_the_clip():
    required = credits.required_credits({"assets": [_ledger_asset()]})
    entry = credits_page.photo_entry(_ledger_asset(), footage.CLIP_CHANGES)
    version = {"id": credits_page.version_id("r"), "date": "2026-12-25", "photos": [entry], "music": [],
               "share_alike": False}
    html = credits_page.page_html({"title": "T", "versions": [version]})
    assert "Film clips" in html.replace("film clips", "Film clips") and "Shortened, cropped, sound removed." in html
    page = credits_page.Page.read("a", html, "r")
    assert page.missing(required) == []
    wrong = credits_page.page_html({"title": "T", "versions": [{**version, "photos": [
        {**entry, "changes": credits_page.VIDEO_CHANGES}]}]})
    assert [i["kind"] for i in credits_page.Page.read("a", wrong, "r").missing(required)] == ["image"]
    line = short_caption.credit_of(required)
    assert not line.problem and line.optional == 0   # the makers are never "and 1 more"
    assert line.line(0).startswith("📷 ZDF/Terra X/Ann Example/Bo Example (CC BY, cropped)")


def test_a_clip_without_its_maker_is_held():
    nameless = _ledger_asset(artist="")
    assert short_caption.credit_of(credits.required_credits({"assets": [nameless]})).problem
    assert credits.rights_gap(nameless) == "author unknown"          # the release's asset_rights holds it
    cut = {"id": "x", "segment": {"start_s": 0, "seconds": 6}, **BY}
    assert archive_film.complete(cut) and "names no maker" in archive_film.held_because({**cut, "artist": ""})


CC = "https://creativecommons.org/licenses/"


@pytest.mark.parametrize("change, ok", [
    ({}, True), ({"license": "CC BY 3.0 DE", "license_url": CC + "by/3.0/de/deed.en"}, True),
    ({"license": "cc by 4.0"}, True), ({"license": "CC0", "license_url": "", "artist": ""}, True),
    ({"license": "Public domain", "license_url": "", "artist": ""}, True),
    ({"license": "CC0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/"}, True),
    ({"license": "Public domain", "license_url": "http://creativecommons.org/publicdomain/mark/1.0/"}, True),
    ({"license": "CC0", "license_url": CC + "by-nc/4.0/"}, False),                 # delta review F2: both were accepted
    ({"license": "Public domain", "license_url": CC + "by-sa/4.0/"}, False),
    ({"license": "CC0", "license_url": "HTTPS://CREATIVECOMMONS.ORG/LICENSES/BY-ND/4.0/"}, False),
    ({"license": "CC BY-NC 4.0", "license_url": CC + "by-nc/4.0/"}, False),
    ({"license": "CC BY-ND 4.0", "license_url": CC + "by-nd/4.0/"}, False),
    ({"license": "cc-by-sa-4.0", "license_url": CC + "by-sa/4.0/"}, False),
    ({"license": "Attribution-ShareAlike 4.0", "license_url": CC + "by-sa/4.0/"}, False),
    ({"license": "CC BY 4.0 NC"}, False), ({"license": "CC BY 3.0 ND", "license_url": CC + "by/3.0/"}, False),
    ({"license": "CC BY 4.0-SA"}, False), ({"license": "CC BY"}, False),
    ({"license": "CC BY 4.0 / CC BY-SA 4.0"}, False), ({"license": "unverified"}, False), ({"license": ""}, False),
    ({"license_url": CC + "by-sa/4.0/"}, False), ({"license_url": CC + "by-nc/4.0/"}, False),
    ({"license_url": CC + "by/3.0/"}, False), ({"license_url": "https://example.com"}, False),
    ({"license_url": "https://creativecommons.org.evil.example/licenses/by/4.0/"}, False), ({"license_url": ""}, False),
    ({"artist": ""}, False), ({"artist": "unknown"}, False), ({"artist": "Curated Archive"}, False)])
def test_one_licence_rule_at_the_cut_the_sheet_the_loader_the_plan_and_the_release(tmp_path, monkeypatch, change, ok):
    """Review H2. Before: NC, ND, "cc-by-sa-4.0" and a by-sa address were cut and loaded, "CC BY 4.0 NC" passed the
    release, and a clip without a maker became "Curated Archive"."""
    from src.release import clip_licence_check
    record = {"id": "x1", "match": "strong", **BY, **change}
    assert (footage.clip_licence_problem(record) == "") is ok
    assert archive_film.complete(record) is ok
    assert (footage.placement_problem({**record, "segment": {"seconds": 6}}, "A line.", 3) == "") is ok
    assert (clip_licence_check({"assets": [{**record, "path": "footage_01.mp4"}]}) == []) is ok
    monkeypatch.setattr(clips, "probe", lambda p: (_ for _ in ()).throw(LookupError("reached the film")))
    with pytest.raises(LookupError if ok else clips.Refused):
        clips.cut(tmp_path / "film.mp4", record, tmp_path / "out", 0.0, (0, 0, 800, 720))
    folder = tmp_path / "assets" / "t" / "footage"
    _clip(folder, record, "a.mp4")
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr("src.image_rights.rights_held", lambda r: False)
    monkeypatch.setattr(footage, "probe", lambda p: {"width": 1080, "height": 1920, "duration": 9.0})
    monkeypatch.setattr(footage, "make_segment", lambda s, i, out: out.write_bytes(b"x") and out)
    monkeypatch.setattr("src.picture_qa.ingest_problems", lambda p: [])
    loaded, records = footage.get_curated_footage("t", tmp_path / "work")
    assert (len(loaded) == 1) is ok and all(r["artist"] != "Curated Archive" for r in records)


def _pending_film(folder: Path, **record) -> None:
    _clip(folder / "footage" / "pending", {"id": "x1", "title": "Old Temple", "license": "Public domain",
                                           "source_url": "https://archive.org/details/x", **record}, "01_x1.mp4")


def test_the_film_sheet_offers_real_film_and_records_who_said_so_and_when(tmp_path):
    """Review M2. Before: no choice on the sheet could make a found film real, and nothing said who had."""
    from src.telegram_commands import normalise_command
    _pending_film(tmp_path / "t")
    with archive_film.review(tmp_path, {"id": "t", "title": "T"}, None, "1", False) as (text, choices, _still, _key):
        copied = {b["text"]: b["copy_text"]["text"] for row in choices for b in row if "copy_text" in b}
    assert list(copied) == ["Copy Use 1", "Copy Real film 1", "Copy Drop 1"] and "Real film" in text
    command, args = normalise_command("footage", copied["Copy Real film 1"].removeprefix("/footage "))
    assert command == "filmreal"
    _topic, number, tag = args.split()
    assert archive_film.decide(tmp_path, "t", [(int(number), tag)], True) is None      # the tag is this choice's only
    assert archive_film.decide(tmp_path, "t", [(int(number), tag)], "real", "telegram:7") == ["Old Temple"]
    record = json.loads(next((tmp_path / "t" / "footage").glob("x1*.json")).read_text(encoding="utf-8"))
    assert record["shows"] == "real" and record["shows_decided"]["by"] == "telegram:7"
    assert record["shows_decided"]["at"].endswith("Z") and record["shows_decided"]["shows"] == "real"


def test_a_plain_use_never_makes_a_film_real_nor_does_the_search(tmp_path, monkeypatch):
    _pending_film(tmp_path / "t")
    items = archive_film.pending_list(tmp_path, "t")
    stamp = archive_film.revision("t", items)
    archive_film.decide(tmp_path, "t", [(1, archive_film.choice_tag(stamp, 1, True))], True)
    record = json.loads(next((tmp_path / "t" / "footage").glob("x1*.json")).read_text(encoding="utf-8"))
    assert footage.shows(record) == "reconstruction" and record["shows_decided"]["shows"] == "reconstruction"

    def download(url, provider, dest, **k):
        dest.write_bytes(b"film")
    monkeypatch.setattr(footage, "download", download)
    monkeypatch.setattr(footage, "probe", lambda p: {"duration": 9.0, "width": 640, "height": 480})
    monkeypatch.setattr(archive_film.subprocess, "run", lambda *a, **k: None)
    (tmp_path / "u" / "footage" / "pending").mkdir(parents=True)
    found = archive_film._offer(tmp_path / "u" / "footage", {"id": "y", "title": "Y", "provider": "archive.org",
                                                             "download_url": "https://archive.org/y", "shows": "real"})
    assert "shows" not in found


def test_the_bot_passes_who_chose_real_film(tmp_path, monkeypatch):
    from src import control
    seen = {}
    monkeypatch.setattr(archive_film, "decide", lambda root, topic, picked, use, by: seen.update(
        picked=picked, use=use, by=by) or ["Old Temple"])
    from src.db import PipelineDatabase
    db = PipelineDatabase(tmp_path / "p.db")
    topic = db.list_all_topics()[0]
    handler = control.make_command_handler(db, lambda: None, lambda *a, **k: None, assets_dir=tmp_path)
    out = handler("filmreal", f"{topic['id']} 1 @a.b by:telegram:7")
    assert seen == {"picked": [(1, "@a.b")], "use": "real", "by": "telegram:7"} and "real film" in str(out)


def test_an_earlier_release_leaves_a_reconstruction_out(tmp_path, monkeypatch):
    """Review M4: rc91's own two rules, as they stood: a record's "sha256" must be the file's, and a pending film needs
    an "id". Before: rc91 took the clip and called it real archive film."""
    from src.credits import sha256_file
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path)
    folder = tmp_path / "t" / "footage"
    pending = _clip(folder / "pending", {"clip_id": "x1", "segment": {"start_s": 0, "seconds": 6}, "match": "strong",
                                          "window": {"x": 0, "y": 0, "w": 800, "h": 1080},
                                          **BY}, "01_x1.mp4")
    assert not json.loads(pending.with_suffix(".json").read_text(encoding="utf-8")).get("id")
    (_path, record), = archive_film.pending_list(tmp_path, "t")
    assert record["id"] == "x1" and archive_film.complete(record)
    stamp = archive_film.revision("t", [(_path, record)])
    assert archive_film.decide(tmp_path, "t", [(1, archive_film.choice_tag(stamp, 1, True))], True)
    clip = folder / "x1.mp4"
    kept = json.loads(clip.with_suffix(".json").read_text(encoding="utf-8"))
    assert kept["sha256"] and kept["sha256"] != sha256_file(clip)
    assert footage.recorded_digest(kept) == sha256_file(clip)                       # this release knows its bytes
    monkeypatch.setattr(footage, "probe", lambda p: {"width": 800, "height": 1080, "duration": 6.0})
    assert footage.approved_seconds("t") == [6.0]
    clip.write_bytes(b"other bytes")
    assert footage.approved_seconds("t") == []
    assert footage.guarded({"shows": "real"}, "ab") == "ab"                         # real film stays usable there


@needs_ffmpeg
def test_an_original_with_other_pixels_or_a_turned_one_is_refused_in_words(tmp_path):
    """Review L1 and L5. Before: 1440x1080 with 4:3 pixels was drawn a quarter too narrow, and a turned phone video
    failed with ffmpeg's own error."""
    film, record = _film(tmp_path / "film.mp4", "testsrc2=s=1440x1080:r=25:d=5"), {"id": "x1", **BY}
    for name, args, said in (("wide.mp4", ["-i", str(film), "-vf", "setsar=4/3", "-pix_fmt", "yuv420p"], "not square"),
                             ("turned.mp4", ["-display_rotation", "90", "-i", str(film), "-c", "copy"],
                              "turned video")):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(tmp_path / name)], check=True)
        with pytest.raises(clips.Refused, match=said):
            clips.cut(tmp_path / name, record, tmp_path / "out", 0.0, (0, 0, 1000, 1080), 4.0)


@pytest.mark.parametrize("damage", [{"segment": {"seconds": 4}}, {"segment": {"start_s": "a", "seconds": 4}},
                                    {"segment": {"start_s": 1, "seconds": 4}, "checks": ["x"]}])
def test_a_damaged_segment_does_not_break_the_film_sheet(tmp_path, damage):
    """Review L2. Before: one such record made the topic's whole sheet fail."""
    card = archive_film.card(tmp_path, {"id": "t", "title": "T"}, items=[
        (_clip(tmp_path, {}), {"id": "x", **BY, **damage}),
        (_clip(tmp_path, {}, "b.mp4"), {"id": "y", **BY, "title": "B"})])
    assert "1. <b>Old Temple" in card and "2. <b>B" in card


def test_the_video_check_is_told_how_clips_are_drawn_now():
    """Review L3. Before: its instructions still described the blurred copy behind a wide film."""
    said = " ".join(video_qa.SYSTEM.split())
    assert "blurred, darkened copy" not in said and "a window on a plain dark ground" in said
    assert "RECONSTRUCTION in its corner" in said


def test_a_reconstruction_is_a_film_clip_in_the_caption_never_footage():
    """Review L4. Before: "🎥 Footage: ..." for every clip."""
    used = [{**BY, "shows": "real", "artist": "Ann Example"}, {**BY, "artist": "Bo Example"}]
    text = footage.with_credits("Story.", used)
    assert text.splitlines()[1:] == ["🎥 Footage: Ann Example (CC BY 4.0) via Wikimedia Commons",
                                     "🎥 Film clip: Bo Example (CC BY 4.0) via Wikimedia Commons"]
    assert footage.with_credits(text, used) == text and footage.with_credits(text, []) == "Story."
    assert all(credits.is_credit_line(line) for line in text.splitlines()[1:])
