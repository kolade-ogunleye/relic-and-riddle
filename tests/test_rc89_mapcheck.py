"""rc89 (production 2026-12-23, Las Medulas): a map with nothing drawn near the captions blocked its release.

The check read the brightness of the band between the graphics' floor (y 1090) and the captions, so bright land beside
a dark sea was "a graphic running into the captions"; the repair then rendered the same map three times, because an
audit finding was not one of the spans the D-16 stop and the D-16b withdrawal look at.

Part 1 drives the real audit (QualityAuditor.audit_rendered_timeline) on drawn frames: the elements are the brand's own
plates, pin and nodes, recorded by the graphics' own record functions; the frame grab and the loudness are stand-ins.
Part 2 drives the real render loop offline (tests/test_d16_graphic_repair._setup) in this run's shape.
"""
import json
import random
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src import brand, caption_band, config, graphic_repair, graphics, scene_planner, video_qa
from src.typography import LabelBacking, get_font, plan_text
from src.video_qa import QualityAuditor, audit_scene_feedback, audit_scene_findings

from tests.test_d16_graphic_repair import _setup

FLOOR = graphics.get_text_bounds(1080, 1920)[1]
SEA, LAND = (16, 22, 30), (196, 162, 92)


def _ground():
    """Bright land with a ragged coast beside a dark sea, across the whole band: what tripped the old check."""
    im = Image.new("RGB", (1080, 1920), SEA)
    d = ImageDraw.Draw(im)
    rng = random.Random(3)
    coast = [(430 + 26 * rng.uniform(-1, 1), y) for y in range(0, 1930, 9)]
    d.polygon([*coast, (1080, 1920), (1080, 0)], fill=LAND)
    d.line(coast, fill=(206, 206, 200), width=4)
    return im


def _text(im, words, x, low, px=40, fill=brand.BONE, face="Montserrat"):
    """`words` planned as the graphics plan them, moved so their lowest ink is at y `low`."""
    f = get_font(face, px, weight=700 if face.startswith("Mont") else None)
    probe = plan_text(im, (x, 1000), words, f, fill)
    return plan_text(im, (x, 1000 + low - probe.box[3]), words, f, fill)


def _draw(kind, low):
    """One graphic with an element of `kind` whose lowest pixel is at `low`: (frame, its plates, its marks)."""
    flat = Image.new("RGB", (1080, 1920), SEA)
    im = _ground() if kind in ("label", "dark label", "pin", "panel", "legend") else flat
    plates, marks = [], []
    if kind == "label":
        plates = [("neighbour", _text(im, "PORTUGAL", 150, low))]
    elif kind == "dark label":
        plates = [("country", _text(im, "KINGDOM OF SPAIN", 560, low, fill=brand.INK))]
    elif kind == "pin":
        tip = (700.0, float(low))
        im = graphics._draw_pin(im, tip, 1.0, graphics.pin_motion(5.0))
        marks = [("marker", graphics.mark_mask(im.size, lambda d: d.polygon(graphics.pin_outline(tip, 1.0), fill=255)))]
    elif kind in ("panel", "legend"):
        plate = _text(im, "ROMAN GOLD MINES", 200, low - 30)
        b = plate.box
        plate.backing = LabelBacking((b[0] - 24, b[1] - 24, b[2] + 24, low), im.size, 0.9, 10)
        plates = [("legend", plate)]
    elif kind == "number card line":
        plates = [("figure", _text(im, "85", 150, 800, 260, face="Anton")),
                  ("label", _text(im, "BY ONE ESTIMATE", 150, low))]
    elif kind == "timeline row":
        plates = [("year2", _text(im, "1963", 210, low - 60, 120, face="Anton")),
                  ("label2", _text(im, "MODERN REDISCOVERY", 210, low, 34))]
        marks = [("node2", graphics.mark_mask(im.size, lambda d: d.ellipse([145, 1000, 177, 1032], fill=255)))]
    elif kind == "timeline node":
        plates = [("label2", _text(im, "MODERN REDISCOVERY", 210, 1000, 34))]
        marks = [("node2", graphics.mark_mask(im.size, lambda d: d.ellipse([145, low - 32, 177, low - 1], fill=255)))]
    elif kind == "scale figure's caption":
        plates = [("ref_name0", _text(im, "STATUE OF LIBERTY", 140, low, 30))]
    for _n, plate in plates:
        im = plate.draw(im)
    for _n, mask in marks if kind != "pin" else ():
        im.paste(brand.GOLD, (0, 0), mask)
    return im.convert("RGB"), plates, marks


def _report(tmp_path, monkeypatch, frames, clip, events="", unreadable=False):
    """The real audit's issues on one graphic cut whose sampled frames are `frames` (four: three building, one at
    rest); `events`: further lines of the caption file; `unreadable`: those four cannot be read."""
    monkeypatch.setattr(video_qa, "measure_program_loudness", lambda path: {
        "integrated_lufs": config.TARGET_LUFS, "true_peak_dbtp": config.TARGET_TRUE_PEAK - 1})

    def grab(video, times, out_dir, width=540):
        if unreadable and len(times) == 4:
            raise ValueError("No frame could be extracted at 3.00s")
        out_dir.mkdir(parents=True, exist_ok=True)
        use = frames if len(times) == 4 else [frames[-1]] * len(times)
        out = []
        for i, im in enumerate(use):
            out.append(out_dir / f"f{i}.png")
            im.resize((width, round(im.height * width / im.width))).save(out[-1])
        return out
    monkeypatch.setattr(video_qa, "extract_frames", grab)
    master = tmp_path / "master.mp4"
    master.write_bytes(b"master")
    ass = tmp_path / "master_captions.ass"
    ass.write_text("[Events]\nDialogue: 0,0:00:00.00,0:00:09.00,CapBox,,0,0,0,,{\\pos(480,1154)}the largest gold mine\n"
                   + events,
                   encoding="utf-8")
    timeline = [{"asset": str(tmp_path / "hook.jpg"), "start": 0.0, "end": 3.0, "text": "a"},
                {"asset": str(clip), "start": 3.0, "end": 8.0, "text": "b"}]
    return QualityAuditor().audit_rendered_timeline(master, timeline, [], out_dir=tmp_path / "audit",
                                                      caption_path=ass)["issues"]


def _audit(tmp_path, monkeypatch, frames, clip, events=""):
    """_report's collisions; every frame must have been read."""
    issues = _report(tmp_path, monkeypatch, frames, clip, events)
    assert not [i for i in issues if i["type"] == "visual_check_failed"], issues
    return [i for i in issues if i["type"] == "caption_collision"]


def _clip(tmp_path, im, plates, marks, kind="map"):
    clip = tmp_path / f"graphic_{kind}.mp4"
    clip.write_bytes(b"clip")
    graphics.record_contrast(clip, im, plates)
    graphics.record_nontext(clip, im, marks)
    return clip


@pytest.fixture(autouse=True)
def _no_grade(monkeypatch):
    """No ffmpeg: the contrast ratios are not judged here."""
    monkeypatch.setattr(graphics, "graded_frame", lambda frame, work, vignette=False: None)


def test_bright_land_beside_a_dark_sea_is_no_finding(tmp_path, monkeypatch):
    """Fails on rc88: its two numbers trip on this ground (as Las Medulas': 55.6 and 99.0) with no mark in the band."""
    from PIL import ImageStat
    im, plates, marks = _draw("label", 900)
    band = ImageStat.Stat(im.crop((108, FLOOR, 972, 1154)).convert("L"))
    assert band.stddev[0] > 48 and band.mean[0] > 85
    assert _audit(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, plates, marks)) == []


CASES = ("label", "dark label", "pin", "legend", "panel", "number card line", "timeline row", "timeline node",
         "scale figure's caption")


@pytest.mark.parametrize("past", (5, 20, 40))
@pytest.mark.parametrize("kind", CASES)
def test_an_element_that_reaches_the_band_is_found_and_the_same_one_at_the_floor_is_not(
        tmp_path, monkeypatch, kind, past):
    if kind in ("legend", "panel"):
        past = max(past, 20)      # a held plate's margin round its words may pass the floor by PANEL_AIR
    im, plates, marks = _draw(kind, FLOOR + past)
    found = _audit(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, plates, marks))
    assert len(found) == 1 and found[0]["severity"] == "major" and found[0]["scene_index"] == 1
    assert max(e["bottom"] for e in found[0]["elements"]) in range(FLOOR + past - 2, FLOOR + past + 3)
    assert found[0]["issue"].startswith("Beat 2: the map runs into the space above the captions")
    im, plates, marks = _draw(kind, FLOOR)
    assert _audit(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, plates, marks)) == []


@pytest.mark.parametrize("past", (5, 20, 40))
@pytest.mark.parametrize("kind", ("label", "dark label", "number card line", "timeline row", "scale figure's caption"))
def test_words_in_the_band_are_read_on_the_frame_without_a_record(tmp_path, monkeypatch, kind, past):
    """The rendered frame is judged by itself: a clip with no record, or one its drawing disagrees with."""
    im, _plates, _marks = _draw(kind, FLOOR + past)
    clip = tmp_path / "graphic_map.mp4"
    clip.write_bytes(b"clip")
    found = _audit(tmp_path, monkeypatch, [im] * 4, clip)
    assert found and {e["source"] for e in found[0]["elements"]} == {"frame"}


def test_a_line_that_crosses_the_band_only_while_it_animates_is_found_and_the_designed_entry_is_not(
        tmp_path, monkeypatch):
    rest, plates, marks = _draw("number card line", FLOOR)
    clip = _clip(tmp_path, rest, plates, marks, "numbers")
    low, _p, _m = _draw("number card line", FLOOR + 30)
    found = _audit(tmp_path, monkeypatch, [low, rest, rest, rest], clip)       # rc88 looked at the middle frame only
    assert found and found[0]["elements"][0]["source"] == "frame"
    rising, _p, _m = _draw("number card line", FLOOR + caption_band.ENTRY_RISE)
    assert _audit(tmp_path, monkeypatch, [rising, rest, rest, rest], clip) == []


@pytest.mark.parametrize("style", ("ReconPlate", "ReconBadge", "SomeLaterMark"))
def test_only_captions_say_where_the_captions_are(tmp_path, monkeypatch, style):
    """Review 1: the AI badge of the cut before (y 300) runs into this cut through the crossfade; read as a caption, it
    left no band to look at and the frames were skipped with no word."""
    im, plates, marks = _draw("label", FLOOR + 40)
    _rest, listed, _m = _draw("label", 900)
    badge = f"Dialogue: 2,0:00:00.00,0:00:03.20,{style},,0,0,0,,{{\\pos(132,300)}}AI-MADE\n"
    found = _audit(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, listed, marks), badge)   # not in its record
    assert found and {e["source"] for e in found[0]["elements"]} == {"frame"}


def test_a_frame_that_cannot_be_read_keeps_what_the_record_shows(tmp_path, monkeypatch):
    im, plates, marks = _draw("label", FLOOR + 40)
    issues = _report(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, plates, marks), unreadable=True)
    assert [(i["type"], i["scene_index"]) for i in issues] == [("visual_check_failed", -1), ("caption_collision", 1)]


@pytest.mark.parametrize("kind", ("labels", "thennow", "labels.x1.82"))
def test_on_a_whole_photograph_the_frame_alone_is_a_note_and_the_record_still_blocks(tmp_path, monkeypatch, kind):
    """Review 3: a railing or a balustrade can read as a line of text; a false block is what this lane removes."""
    im, plates, marks = _draw("label", FLOOR + 40)
    _rest, listed, _m = _draw("label", 900)
    note, = _report(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, listed, marks, kind))
    assert (note["type"], note["severity"], note["card"]) == ("caption_band_note", "info", video_qa.REEL_GRAPHIC)
    assert audit_scene_findings({"issues": [note]}) == []              # no re-render, no withdrawal
    found, = _report(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, plates, marks, kind))
    assert (found["type"], found["severity"]) == ("caption_collision", "major")
    assert {e["source"] for e in found["elements"]} == {"record"}
    other, = _report(tmp_path, monkeypatch, [im] * 4, _clip(tmp_path, im, listed, marks, "numbers"))
    assert other["severity"] == "major"                                # every other graphic: as before


# ---------------------------------------------------------------- the repair loop on an audit finding

LINES = tuple(f"Line {n} says what the picture of its own beat shows here." for n in range(1, 11))


def _noise(folder, name, seed):
    folder.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    im = Image.new("RGB", (64, 64))
    im.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(64 * 64)])
    im.save(folder / name)
    return folder / name


def _run(db, monkeypatch, tmp_path, payload, spare):
    """Las Medulas' shape: 10 beats, the map on beat 2, a number card on beat 6, a detail crop on beat 9 and 7 photo
    beats; `spare`: an eighth photo can take the map's beat (else only our number card could). The audit
    finds the map wherever it is shown; the video check finds nothing. Returns the renders."""
    import main
    from src import picture_coverage
    photos = [_noise(tmp_path / "assets", f"photo_{n}.png", n) for n in range(8 if spare else 7)]
    # A detail is a real, traceable crop. Its view and frame boundaries need a verdict as well as its line.
    with Image.open(photos[0]) as im:
        crop = picture_coverage._save_crop(photos[0], im, (0., 0., 0.25, 0.4375), tmp_path, {})
    assert crop is not None and picture_coverage.is_detail_crop(crop)

    def plan(media, feedback):
        drawn = {m.name: m for m in media if m.name.startswith("graphic_")}
        rest = list(photos[:7])
        beat2 = drawn.get("graphic_map.mp4") or (photos[7] if spare else drawn["graphic_numbers.mp4"])
        return [rest[0], beat2, *rest[1:4], drawn["graphic_numbers.mp4"], *rest[4:6], crop, rest[6]]

    class Auditor:
        def certify(self, timeline, **k):
            issues = [{"type": "caption_collision", "severity": "major", "scene_index": i, "asset": str(c["asset"]),
                       "issue": "x"} for i, c in enumerate(timeline) if Path(c["asset"]).name == "graphic_map.mp4"]
            return {"score": 85 if issues else 100, "certified": not issues, "issues": issues}
    _coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, plan, [], lines=LINES,
                                    drawn=("map", "numbers"), real_gate=True)
    from tests.test_rc104_picture_match import _answers
    checks = _answers(monkeypatch)
    monkeypatch.setattr(main, "QualityAuditor", Auditor)
    db.create_run("r_medulas", "01_topic")
    start(payload, tmp_path / "run", "r_medulas")
    assert any(path == crop and LINES[8] in kwargs["ask"] for path, _, kwargs in checks)
    return [[name for name, _sha in r] for r in renders]


def test_a_map_the_audit_flags_is_withdrawn_and_its_beat_shows_a_photo(db, monkeypatch, tmp_path, curated_payload):
    """rc88: three renders, each with the map on beat 2, and the finding still blocked the release."""
    payload = dict(curated_payload, caption="Story.")
    renders = _run(db, monkeypatch, tmp_path, payload, spare=True)
    assert [r[1] for r in renders] == ["graphic_map.mp4", "photo_7.png"]
    assert renders[1][5] == "graphic_numbers.mp4"                      # only the flagged graphic goes
    assert payload["photo_coverage_gate"]["ok"]
    assert payload["self_healing"]["issues"] == []                     # nothing left to block the release
    row, = json.loads((tmp_path / "run" / graphic_repair.WITHDRAWALS_FILE).read_text(encoding="utf-8"))
    assert (row["clip"], row["beat"], row["severity"]) == ("graphic_map", 2, "major")
    note = payload["scene_plan_note"]
    assert "Map withdrawn at beat 2" in note and "runs into the space above the captions" in note
    assert "the automatic checks found" in note and "video check" not in note   # the audit found it, not the look


def test_with_no_photo_for_its_beat_the_repair_stops_after_one_render(db, monkeypatch, tmp_path, curated_payload):
    """No real picture for the map's beat: the map stays, the video is not rendered again and the card says why. rc88
    rendered it three times and said nothing."""
    payload = dict(curated_payload, caption="Story.")
    renders = _run(db, monkeypatch, tmp_path, payload, spare=False)
    assert len(renders) == 1 and renders[0][1] == "graphic_map.mp4"
    assert "Repair stopped: beat 2 (graphic_map.mp4) was flagged by the automatic checks" in payload["scene_plan_note"]
    assert not (tmp_path / "run" / graphic_repair.WITHDRAWALS_FILE).exists()


def test_a_flagged_graphic_goes_even_when_the_plan_answers_another_finding(db, monkeypatch, tmp_path, curated_payload):
    """A photo's finding is answered by the next plan, the map's is not: rc88's rule asked that no flagged span change,
    so the map stayed for every pass. It goes in the same pass."""
    from src.models import QAIssue, QAReport
    from tests.test_d16_graphic_repair import _photos
    hook, plateau, scraped, stakes = photos = _photos(tmp_path)

    def plan(media, feedback):
        maps = [m for m in media if m.name == "graphic_map.mp4"]
        return [hook, maps[0] if maps else plateau, stakes if feedback else scraped, scraped if feedback else stakes]
    report = QAReport(summary="", issues=[
        QAIssue(beat=2, severity="major", issue="The map shows its pin in the sea."),
        QAIssue(beat=3, severity="major", issue="The photo shows a stake, not the scraped ground.")])
    payload = dict(curated_payload, caption="Story.")
    _coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, plan, [report])
    monkeypatch.setattr(scene_planner, "withdrawals", lambda *a: [])
    db.create_run("r_two", "01_topic")
    start(payload, tmp_path / "run", "r_two")
    assert [name for name, _sha in renders[1]] == [hook.name, plateau.name, stakes.name, scraped.name]
    assert len(renders) == 2


@pytest.mark.parametrize("kind", sorted(video_qa.SCENE_FIXES))
def test_every_repairable_audit_defect_is_a_flagged_span_about_its_graphic(tmp_path, kind):
    """The class: whatever the audit can send to a repair can also stop it and withdraw its graphic."""
    clip, photo = tmp_path / "graphic_map.mp4", tmp_path / "photo.jpg"
    clip.write_bytes(b"map")
    photo.write_bytes(b"photo")
    audit = {"issues": [{"type": kind, "severity": "major", "scene_index": 1, "asset": str(clip), "issue": "x"}]}
    flags = graphic_repair.flags(audit_scene_findings(audit), [photo, clip], [3.0, 3.0])
    assert [(f.beat, f.graphic) for f in flags] == [(2, "map")]
    assert graphic_repair.unchanged(flags, [photo, clip], [3.0, 3.0]) == flags
    assert graphic_repair.withdrawable(flags, [photo, clip]) == flags
    assert audit_scene_feedback(audit).startswith("Beat 2: the graphic ")


def test_the_card_names_the_two_photo_graphics_in_words():
    """rc89 re-review: the note read "the thennow may have ..."."""
    from pathlib import Path

    from src import video_qa
    assert video_qa.graphic_words(Path("graphic_thennow.mp4")) == "the then-and-now picture"
    assert video_qa.graphic_words(Path("graphic_labels.mp4")) == "the photo-label graphic"
