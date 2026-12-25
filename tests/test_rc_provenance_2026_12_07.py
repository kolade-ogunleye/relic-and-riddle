"""RC provenance (2026-12-07): the provenance ledger records what the master used, from the composer's own record of
its inputs. A graphic drawn again faster (graphics.retime_for_beats) is its own asset, linked to the clip it stands in
for, whose rights and authorship carry over; the release gate's composition_inputs check still fails on a file the
plan never chose or on changed bytes. The Nazca dev run (2026-12-07) listed graphic_timeline.mp4 in its ledger while
its master showed graphic_timeline.x2.00.mp4, and could not be approved."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from test_design_cards_2026_11_03 import _photo

from src import beat_cues, graphics, lineage, release
from src.credits import generate_provenance_ledger, sha256_file

WORDS = [{"word": w, "start": i * 0.6, "dur": 0.55}
         for i, w in enumerate("The lines were walked not flown and the timeline shows it".split())]
SCRIPT = " ".join(w["word"] for w in WORDS)


def _clip(path: Path, colour: str, seconds: float = 4.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c={colour}:s={graphics.VIDEO_WIDTH}x{graphics.VIDEO_HEIGHT}:r=30:d={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _timeline_graphic(path: Path, colour: str) -> Path:
    """An original drawing as make_all records it: the clip, its lineage (procedural_graphic) and its timing."""
    _clip(path, colour)
    lineage.record_graphic(path, Path(graphics.__file__), {"builder": "timeline"}, [])
    sched = graphics.reveal_schedule(2, graphics.CLIP_SECONDS)

    def plate(text):
        return type("Plate", (), {"text": text, "empty": False})()
    graphics.write_reveal_timing(path, "timeline", [("year0", plate("500 BC")), ("label0", plate("LINES DRAWN")),
                                                    ("year1", plate("1927")), ("label1", plate("LINES SEEN FROM AIR")),
                                                    ("gap1", plate("2,400 YEARS LATER"))], sched)
    return path


@pytest.fixture
def run(tmp_path, monkeypatch):
    """A run folder as main.py leaves it before the ledger: a planned photo and timeline graphic, the graphic drawn
    again faster by the real retime_for_beats (its draw stood in by the same files make_all writes), the voice, bed and
    words, and the composer's real master of the plan as rendered."""
    from src import encoding
    from src import video_composer as vc
    from src.audio_provenance import record_voice

    def encoder():
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "23"]
    monkeypatch.setattr(encoding, "delivery_video_encoder", encoder)
    monkeypatch.setattr(vc, "_get_video_encoder", encoder)
    run_dir = tmp_path / "run_rc_provenance"
    run_dir.mkdir()
    photo = _photo(run_dir / "photo.jpg", "warm")
    clip = _timeline_graphic(run_dir / "graphics" / "graphic_timeline.mp4", "navy")

    def beat_draw(payload, topic, work_dir, beat=None, **kwargs):   # what make_all(beat=...) leaves on disk
        out = Path(work_dir) / "retimed" / f"graphic_{beat[0]}.beat{beat[1]}.mp4"
        return [_timeline_graphic(out, "darkgreen")]
    monkeypatch.setattr(graphics, "make_all", beat_draw)
    monkeypatch.setattr(beat_cues, "plan", lambda kind, spec, beat, drawn=None: beat_cues.Plan(beat, (0,), (0.4,)))
    planned, durations, total = [photo, clip], [3.6, 2.0], 5.6
    rendered, rows = graphics.draw_for_beats(planned, durations, total, WORDS, {}, {}, run_dir / "graphics")
    assert rows and rows[0]["drawn"] == "graphic_timeline.beat2.mp4" and rendered[1] != clip   # drawn for its beat
    rate = 48000
    tone = 0.1 * np.sin(2 * np.pi * 220 * np.arange(int(rate * total)) / rate)
    voice, bed = run_dir / "voiceover.wav", run_dir / "ambient_bed.wav"
    sf.write(voice, tone, rate)
    record_voice(voice, "azure", True, SCRIPT, tier="S0")
    sf.write(bed, np.column_stack((tone * 0.3, tone * 0.3)), rate)
    (run_dir / "words.json").write_text(json.dumps(WORDS), encoding="utf-8")
    master = run_dir / "rc_master.mp4"

    def compose(scenes):
        vc.VideoComposer().compose_video(list(scenes), voice, bed, WORDS, total, master, durations=durations)

    def ledger(payload=None, items=None):   # as main.py calls it: the PLANNED pictures
        return generate_provenance_ledger(run_dir, {"id": "rc-provenance"}, payload or {}, master, voice, bed,
                                          media_items=planned if items is None else items)

    def gate():
        report = release.write_release_report({"master_video_path": str(master),
                                               "script_payload": {"narration_script": SCRIPT}}, dry_run=True)
        return {c["name"]: c for c in report["checks"]}
    compose(rendered)
    return {"dir": run_dir, "planned": planned, "rendered": rendered, "master": master, "compose": compose,
            "ledger": ledger, "gate": gate}


def test_a_graphic_drawn_faster_passes_composition_inputs(run):
    data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert data["status"] == "recorded" and data["issues"] == []
    composition = json.loads(run["master"].with_suffix(".composition.json").read_text(encoding="utf-8"))
    assert {a["path"]: a["sha256"] for a in data["assets"]} == composition["scenes"]
    checks = run["gate"]()
    assert checks["composition_inputs"]["status"] == "pass", checks["composition_inputs"]
    assert checks["provenance"]["status"] == "pass", checks["provenance"]
    # the faster draw is its own asset: its file and bytes, linked to the clip it was drawn from, whose rights and
    # authorship carry over; the original is bound by sha256 among the ledger's sources
    faster, original = run["rendered"][1], run["planned"][1]
    asset = next(a for a in data["assets"] if a["path"] == str(faster.resolve()))
    assert asset["file"] == faster.name and asset["sha256"] == sha256_file(faster)
    assert asset["derived_from"]["path"] == str(original.resolve())
    assert asset["derived_from"]["sha256"] == sha256_file(original)
    assert asset["derived_from"]["operation"] == "retimed_draw" and asset["derived_from"]["settings"]["seconds"] == 2.0
    assert asset["title"] == original.stem and asset["origin"] == "original_drawing"
    assert asset["rights_status"] == "verified"
    assert str(original.resolve()) in asset["source_paths"]
    sources = {d["path"]: d["sha256"] for d in data["derived_sources"]}
    assert sources[str(original.resolve())] == sha256_file(original)
    assert str(original.resolve()) not in {a["path"] for a in data["assets"]}   # not shown, so not an asset


def test_a_changed_checksum_fails_composition_inputs(run):
    run["ledger"]()
    assert run["gate"]()["composition_inputs"]["status"] == "pass"
    faster = run["rendered"][1]
    kept = faster.read_bytes()
    faster.write_bytes(kept + b"\0")   # the shown graphic's bytes change after the master was made
    try:
        checks = run["gate"]()
        assert checks["composition_inputs"]["status"] == "fail"
        # recorded again from the changed bytes, the derivation no longer binds them: named, and still failing
        data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
        assert data["status"] == "failed" and any("Stale derivation record" in i for i in data["issues"])
        assert run["gate"]()["composition_inputs"]["status"] == "fail"
    finally:
        faster.write_bytes(kept)


def test_a_changed_original_fails_the_ledger(run):
    original = run["planned"][1]
    original.write_bytes(original.read_bytes() + b"\0")
    data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert data["status"] == "failed" and any("Changed or missing original" in i or "Stale derived" in i
                                              for i in data["issues"])


def test_a_foreign_file_in_the_composition_fails_composition_inputs(run):
    foreign = _clip(run["dir"] / "graphics" / "elsewhere.mp4", "maroon")
    run["compose"]([run["rendered"][0], foreign])   # a file the plan never chose, with no derivation record
    data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert str(foreign.resolve()) not in {a["path"] for a in data["assets"]}
    assert any("elsewhere.mp4" in i and "neither a planned picture" in i for i in data["issues"])
    assert any("graphic_timeline.mp4" in i and "not in the master" in i for i in data["issues"])
    assert run["gate"]()["composition_inputs"]["status"] == "fail"


def test_a_derivation_from_an_unplanned_original_is_foreign(run):
    """A derivation record is not a pass: its original must be a picture the plan chose."""
    stray = _timeline_graphic(run["dir"] / "graphics" / "graphic_stray.mp4", "gray")
    faster = run["rendered"][1]
    lineage.record_derivation(faster, stray, "retimed_draw")
    data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any(faster.name in i and "neither a planned picture" in i for i in data["issues"])
    assert run["gate"]()["composition_inputs"]["status"] == "fail"


def test_draw_for_beats_records_the_derivation(tmp_path, monkeypatch):
    clip = _timeline_graphic(tmp_path / "graphic_timeline.mp4", "navy")
    monkeypatch.setattr(graphics, "make_all", lambda payload, topic, work_dir, beat=None, **kw: [
        _clip(Path(work_dir) / "retimed" / "graphic_timeline.beat1.mp4", "black")])
    monkeypatch.setattr(beat_cues, "plan", lambda kind, spec, beat, drawn=None: beat_cues.Plan(beat, (0,), (0.4,)))
    got, _rows = graphics.draw_for_beats([clip], [2.0], 2.0, WORDS, {}, {}, tmp_path)
    origin = lineage.derived_original(got[0])
    assert origin is not None and origin["path"] == str(clip.resolve()) and origin["sha256"] == sha256_file(clip)
    assert origin["operation"] == "retimed_draw"


# ---------------------------------------------------------------- round 2 (review of 841f7d75): M1, S1, S2, N1, N2
BY_SA = {"license": "CC BY-SA 4.0", "title": "File:Lines.jpg", "artist": "A. Surveyor",
         "source_url": "https://commons.wikimedia.org/wiki/File:Lines.jpg",
         "license_url": "https://creativecommons.org/licenses/by-sa/4.0/", "attribution_required": True}


def _redeclare(path: Path, media: list[Path], builder: str = "timeline", credits: list | None = None) -> None:
    """The graphic's lineage declaration as make_all writes it for a builder drawing `media` (its bytes unchanged)."""
    lineage.record_graphic(path, Path(graphics.__file__), {"builder": builder}, media, credits or [])


def test_a_retimed_file_naming_a_different_photo_is_refused(run):
    """M1: the faster draw says it was made from another photo than its original: no rights carry over."""
    photo, original = run["planned"]
    faster = run["rendered"][1]
    other = _photo(run["dir"] / "other.jpg", "sky")
    _redeclare(original, [photo])
    _redeclare(faster, [other])
    lineage.record_derivation(faster, original, "retimed_draw", {"speed": 2.0})
    data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any(faster.name in i and "other media sources" in i for i in data["issues"])
    asset = next(a for a in data["assets"] if a["path"] == str(faster.resolve()))
    assert asset["rights_status"] == "unverified" and "derived_from" not in asset
    assert data["status"] == "failed" and run["gate"]()["provenance"]["status"] == "fail"


def test_the_map_named_as_original_of_a_by_sa_drawing_is_refused(run):
    """M1: a faster draw embedding a CC BY-SA photo recorded as drawn from the public-domain map is not the map."""
    photo, timeline = run["planned"]
    faster = run["rendered"][1]
    geo = run["dir"] / "relief.tif"
    geo.write_bytes(b"public domain relief")
    pd = [{"path": str(geo.resolve()), "license": "Public domain", "source_url": "https://www.naturalearthdata.com/",
           "license_url": "https://www.naturalearthdata.com/about/terms-of-use/", "attribution_required": False}]
    the_map = _clip(run["dir"] / "graphics" / "graphic_map.mp4", "teal")
    _redeclare(the_map, [geo], "map", pd)
    _redeclare(faster, [photo])
    lineage.record_derivation(faster, the_map, "retimed_draw", {"speed": 2.0})
    payload = {"beat_image_credits": [{**BY_SA, "file": str(photo.resolve())}]}
    data = json.loads(run["ledger"](payload, [photo, the_map]).read_text(encoding="utf-8"))
    asset = next(a for a in data["assets"] if a["path"] == str(faster.resolve()))
    assert asset["rights_status"] == "unverified" and asset["title"] != "graphic_map"
    assert asset.get("license") != "Public domain" and "derived_from" not in asset
    assert any(faster.name in i and "graphic_map.mp4" in i for i in data["issues"])
    assert run["gate"]()["provenance"]["status"] == "fail"


def test_carried_rights_keep_the_stricter_attribution(run):
    """M1: where the declarations match, the original's rights carry over and the stricter attribution holds."""
    photo, original = run["planned"]
    faster = run["rendered"][1]
    _redeclare(original, [photo])
    _redeclare(faster, [photo])
    lineage.record_derivation(faster, original, "retimed_draw", {"speed": 2.0})
    cc0 = {**BY_SA, "license": "CC0 1.0", "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
           "attribution_required": False, "file": str(photo.resolve())}
    own = {**BY_SA, "file": str(faster.resolve())}   # a credit asking attribution for the faster draw itself
    data = json.loads(run["ledger"]({"beat_image_credits": [cc0], "asset_credits": [own]}).read_text(encoding="utf-8"))
    assert data["issues"] == []
    asset = next(a for a in data["assets"] if a["path"] == str(faster.resolve()))
    bound = {d["path"]: d["sha256"] for d in data["derived_sources"]}
    assert bound[str(original.resolve())] == sha256_file(original)
    assert asset["derived_from"]["file"] == original.name
    assert asset["license"] == "CC0 1.0"            # the original's rights carry over
    assert asset["attribution_required"] is True     # and the stricter attribution holds


def test_a_derived_file_outside_the_run_folder_is_refused(run, tmp_path):
    """S1: a file the composition names outside the run folder is never accepted as a derivative of this run's."""
    original = run["planned"][1]
    outside = _timeline_graphic(tmp_path / "elsewhere" / "graphic_timeline.x2.00.mp4", "darkgreen")
    lineage.record_derivation(outside, original, "retimed_draw", {"speed": 2.0})
    run["compose"]([run["planned"][0], outside])
    data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any("outside the run folder" in i for i in data["issues"])
    assert str(outside.resolve()) not in {a["path"] for a in data["assets"]}
    assert run["gate"]()["composition_inputs"]["status"] == "fail"


def test_a_record_inside_reaching_out_through_dotdot_is_refused(run):
    """S1: a path that names the run folder but leaves it through ".." resolves outside it and is refused."""
    from src.credits import _outside_run
    away = _clip(run["dir"].parent / "away" / "graphic_x.mp4", "black")
    lineage.record_derivation(away, run["planned"][1], "retimed_draw", {"speed": 2.0})   # a record beside it
    sneaky = run["dir"] / ".." / "away" / "graphic_x.mp4"
    assert sneaky.is_file() and lineage.derivation_record(sneaky).is_file()
    assert _outside_run(sneaky, run["dir"])
    assert not _outside_run(run["rendered"][1], run["dir"])


def test_only_retimed_draws_are_accepted(run):
    """S2: a derivation of another kind is an issue until the ledger is taught it deliberately."""
    faster, original = run["rendered"][1], run["planned"][1]
    lineage.record_derivation(faster, original, "cropped_still", {})
    data = json.loads(run["ledger"]().read_text(encoding="utf-8"))
    assert any("cropped_still" in i and "does not accept" in i for i in data["issues"])
    assert run["gate"]()["composition_inputs"]["status"] == "fail"


def test_the_derivation_record_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    """N1: written to a temporary file and moved into place; a failed write leaves the last record as it was."""
    import os
    a, b = _clip(tmp_path / "a.mp4", "black"), _clip(tmp_path / "b.mp4", "white")
    lineage.record_derivation(b, a, "retimed_draw", {"speed": 2.0})
    before = lineage.derivation_record(b).read_bytes()
    assert b"\r" not in before and json.loads(before)["original"]["sha256"] == sha256_file(a)

    def refuse(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(lineage.os, "replace", refuse)
    with pytest.raises(OSError):
        lineage.record_derivation(b, a, "retimed_draw", {"speed": 3.0})
    assert lineage.derivation_record(b).read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))
    assert os.path.isfile(lineage.derivation_record(b))


def test_ai_label_knows_a_retimed_graphic_by_its_derivation_record(run):
    """N2: a retimed clip whose file is gone is our own graphic by its derivation record, never by its name."""
    from src import ai_label
    run["ledger"]()
    manifest = run["master"].with_suffix(".composition.json")
    faster = run["rendered"][1]
    recorded = json.loads(manifest.read_text(encoding="utf-8"))["scenes"][str(faster.resolve())]
    faster.unlink()
    ledger = ai_label._ledger(run["dir"], manifest)
    verdict, why = ai_label._ledger_scene(run["dir"], str(faster.resolve()), recorded, ledger)
    assert verdict == "real", why
    # by its name alone (no derivation in the ledger's entry), it is not traced
    for entry in ledger["data"]["assets"]:
        entry.pop("derived_from", None)
    verdict, why = ai_label._ledger_scene(run["dir"], str(faster.resolve()), recorded, ledger)
    assert verdict == "unknown" and "does not show what made" in why
