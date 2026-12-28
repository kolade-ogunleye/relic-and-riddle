"""rc97 (the Sphinx, 2026-12-26): every pass of the video check said the map ran into the space above the captions.

Two faults met. The check read the record of the drawing as designed (6 s), which is in no video: the master shows the
drawing made for its beat (4.7 s), whose names all stood clear. And in the designed one a sea's name, placed clear of
the captions while the view rests, had ridden its water 9 px under the graphics' floor by the last frame.
"""
from pathlib import Path

import pytest
from omission_ledger import omission_ledger as omission_ledger
from PIL import Image

from src import (
    beat_cues,
    caption_band,
    geo,
    graphic_timing,
    graphics,
    map_card,
    safe_zones,
    scene_planner,
    video_qa,
)
from src.typography import get_font, plan_text
from tests.test_d16_graphic_repair import _photos, _setup
from tests.test_rc89_mapcheck import _clip, _draw, _report

FLOOR = graphics.get_text_bounds(1080, 1920)[1]


@pytest.fixture(autouse=True)
def _no_grade(monkeypatch):
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)


@pytest.mark.parametrize("seconds", (0.8, 2.0, 4.733, 6.0, 9.0))
@pytest.mark.parametrize("pin_y", (450.0, 614.2, 900.0, 1080.0))
def test_a_name_set_as_low_as_it_may_be_ends_on_the_floor_or_over_it(seconds, pin_y):
    end = map_card.camera(seconds, beat_cues.map_clock(seconds))
    low = map_card.under_names((480.5, pin_y), end, 0.0, 1080, 1920)[1]
    assert pin_y <= low <= FLOOR                                                # and at rest it is over it too
    name = plan_text(Image.new("RGB", (1080, 1920)), (800, 1000), "RED SEA", get_font("Montserrat", 24, weight=600),
                     (255, 255, 255), "ls", target=0.0)
    name = name.shifted(0, low - name.box[3])
    assert map_card.riding(name, max(end, 1.0), (480.5, pin_y)).box[3] <= FLOOR + 1
    assert map_card.under_names((480.5, pin_y), end, 48.0, 1080, 1920)[1] == pytest.approx(low + 48)


def _egypt(monkeypatch, tmp_path, seconds):
    """The run's own map, its framing and its words' place given: what the card names round them, on the last frame."""
    lat, lon, pin = 29.97527, 31.13768, (480.5, 614.2)

    def chosen(name, line, lat_, lon_, home, *a):
        title = map_card.title_at(*map_card.plate_words(name, line, 1080, 1920)[-1], pin[0], 347, "ms")
        place = map_card.Place(map_card.View("plate, over", title, pin), "plate", 17.1906, 0.0)
        return place, map_card.Ground(lat, lon, 17.1906, home, 1080, 1920, [pin]), lat, lon
    monkeypatch.setattr(map_card, "chosen", chosen)
    out = tmp_path / f"{seconds}" / "graphic_map.mp4"
    with graphics.resting_only(), graphics.poster_only(), beat_cues.drawing(beat_cues.Plan(beat_cues.Beat(seconds))):
        graphics.render_map({"label": "Great Sphinx of Giza", "lat": lat, "lon": lon, "country": "Egypt",
                             "region": "Giza Governorate", "matched": "name", "approximate": False}, out)
    names = {i["text"] for i in graphic_timing.read(out)["items"] if i["ambient"]}
    return caption_band.recorded(out, FLOOR), names


@pytest.mark.skipif(not geo.available(), reason="no map data on this machine")
def test_the_seas_name_stays_over_the_captions_to_the_last_frame(monkeypatch, tmp_path):
    with monkeypatch.context() as rc96:
        rc96.setattr(map_card, "under_names", lambda pin, end, air, w, h: (
            0.0, float(safe_zones.caption_band_top(w, h)), float(w), float(h)))
        found, names = _egypt(rc96, tmp_path / "rc96", 6.6)         # (6.0 s before the longer flight in of rc100)
        assert [f.name for f in found] == ["RED SEA"] and "Red Sea" in names    # as the run's designed drawing was
    found, names = _egypt(monkeypatch, tmp_path / "now", 4.733)                 # the beat's own length: as it was
    assert found == [] and "Red Sea" in names
    found, names = _egypt(monkeypatch, tmp_path / "now", 9.0)                   # no room over the floor: not named
    assert found == [] and names and "Red Sea" not in names


def test_the_check_reads_the_drawing_the_video_shows(tmp_path, monkeypatch):
    """The plan's own drawing past the floor and the beat's clear of it: no finding. The other way round: found."""
    ends = []
    for name, low in (("designed", FLOOR + 9), ("beat", FLOOR - 40)):
        im, plates, marks = _draw("label", low)
        (tmp_path / name).mkdir()
        ends.append((im, _clip(tmp_path / name, im, plates, marks)))
    (_low, designed), (clear, beat) = ends
    real = video_qa.QualityAuditor.audit_rendered_timeline
    for plan, drawn, collides in ((designed, beat, False), (beat, designed, True), (designed, None, True)):
        with monkeypatch.context() as m:
            def audit(self, master, cuts, *a, drawn=drawn, **k):
                return real(self, master, [*cuts[:1], {**cuts[1], "drawn": drawn}], *a, **k)
            m.setattr(video_qa.QualityAuditor, "audit_rendered_timeline", audit)
            found = [i for i in _report(tmp_path, m, [clear] * 4, plan) if i["type"] == "caption_collision"]
        assert bool(found) is collides
        if found:          # and the finding still names the plan's clip: what a repair compares and withdraws
            assert found[0]["asset"] == str(plan) and {e["source"] for e in found[0]["elements"]} == {"record"}


@pytest.mark.parametrize("photo_mended", (True, False))
def test_a_map_no_plan_can_mend_costs_no_render_of_its_own(db, monkeypatch, tmp_path, curated_payload, photo_mended):
    """The run's shape: the audit flags the map in every pass, the Reel cannot spare it (its withdrawal is refused), and
    the video check flags a photo beside it. Only the photo's repair renders again: once it passes, the loop stops.
    The check is given the clip made for the beat, not the plan's."""
    import main
    from src import graphic_repair
    from src.models import QAIssue, QAReport
    hook, plateau, scraped, stakes = photos = _photos(tmp_path)
    looks = []

    def plan(media, feedback):
        maps = [m for m in media if m.name == "graphic_map.mp4"]
        return [hook, maps[0] if maps else plateau, *((scraped, stakes) if len(looks) % 2 else (stakes, scraped))]

    class Auditor:
        def certify(self, timeline, **k):
            looks.append([Path(c["drawn"]).name for c in timeline])
            return {"score": 85, "certified": False, "issues": [
                {"type": "caption_collision", "severity": "major", "scene_index": i, "asset": str(c["asset"]),
                 "issue": "x"} for i, c in enumerate(timeline) if Path(c["asset"]).name == "graphic_map.mp4"]}

    def for_beats(scenes, *a, **k):
        made = [Path(s).with_name("graphic_map.beat2.mp4") if Path(s).name == "graphic_map.mp4" else s for s in scenes]
        for old, new in zip(scenes, made, strict=True):
            if old != new:
                Path(new).write_bytes(Path(old).read_bytes())
        return made, []
    wrong = QAReport(summary="", issues=[QAIssue(beat=3, severity="major", issue="The photo shows another stake.")])
    payload = dict(curated_payload, caption="Story.")
    _coord, renders, start = _setup(db, monkeypatch, tmp_path, photos, plan, [wrong] * (1 if photo_mended else 3))
    monkeypatch.setattr(main, "QualityAuditor", Auditor)
    monkeypatch.setattr(main.graphics, "draw_for_beats", for_beats)
    monkeypatch.setattr(graphic_repair, "passes_gate", lambda *a: {"ok": False, "problems": ["too few photos"]})
    monkeypatch.setattr(scene_planner, "withdrawals", lambda *a: [])
    db.create_run("r_sphinx", "01_topic")
    start(payload, tmp_path / "run", "r_sphinx")
    assert len(renders) == 2   # rc98: a second pass that is no better, flagged where the first was, ends the repairs
    assert all(shown[1] == "graphic_map.beat2.mp4" for shown in looks)
    assert ("Repair stopped: beat 2 (graphic_map.mp4)" in (payload.get("scene_plan_note") or "")) is photo_mended
