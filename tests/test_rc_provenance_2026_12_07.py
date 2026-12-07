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

from src import graphic_timing as gt
from src import graphics, lineage, release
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

    def faster_draw(payload, topic, work_dir, retime=None, **kwargs):   # what make_all(retime=...) leaves on disk
        (name, (speed, _settle)), = retime.items()
        out = Path(work_dir) / "retimed" / f"graphic_{name}.x{speed:.2f}.mp4"
        return [_timeline_graphic(out, "darkgreen")]
    monkeypatch.setattr(graphics, "make_all", faster_draw)
    planned, durations, total = [photo, clip], [3.6, 2.0], 5.6
    rendered, rows = graphics.retime_for_beats(planned, durations, total, {}, {}, run_dir / "graphics")
    assert rows and rows[0]["drawn"].startswith("graphic_timeline.x") and rendered[1] != clip   # drawn faster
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

    def ledger():   # as main.py calls it: the PLANNED pictures
        return generate_provenance_ledger(run_dir, {"id": "rc-provenance"}, {}, master, voice, bed,
                                          media_items=planned)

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
    assert asset["derived_from"]["operation"] == "retimed_draw" and asset["derived_from"]["settings"]["speed"] > 1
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


def test_retime_for_beats_records_the_derivation(tmp_path, monkeypatch):
    clip = _timeline_graphic(tmp_path / "graphic_timeline.mp4", "navy")
    monkeypatch.setattr(graphics, "make_all", lambda payload, topic, work_dir, retime=None, **kw: [
        _clip(Path(work_dir) / "retimed" / "graphic_timeline.x2.00.mp4", "black")])
    want = gt.needed([clip], [2.0], 2.0, graphics.VIDEO_FPS)
    assert want, "the fixture's beat must need a faster build"
    got, _rows = graphics.retime_for_beats([clip], [2.0], 2.0, {}, {}, tmp_path)
    origin = lineage.derived_original(got[0])
    assert origin is not None and origin["path"] == str(clip.resolve()) and origin["sha256"] == sha256_file(clip)
    assert origin["operation"] == "retimed_draw"
