"""Stability, stand-in lane (production 2026-12-18): a Reel's beat 7 said a line no photo of its 16-photo set showed;
its pick was judged wrong, the previous shot was held (9.0 s, a repeat) and the plan gate stopped the run after the
voice, music and render. Now every unused photo is asked about in step 1, before any derived or drawn picture, and
where the gate would still refuse the hold, a declared stand-in (a general view of the topic's own site) takes the
beat: never a detail, never an inside view for a named subject, said on the card and to the video check, and graded
by it as one.

The records are production's shape: no shot class (every production verdict predates the field), the photo review's
reason, the archive title; the video-check wording is production's ("rather than", "instead of")."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src import beat_images, config, image_gen, picture_coverage, scene_planner, video_qa
from src.picture_coverage import KIND_OF_THING, NAMED_SUBJECT

# Production 2026-12-18, beat 7 (the line as it was voiced).
LINE = "Sunlight during the winter solstice illuminated the facade of the Holy of Holies from the."
STORES = "Families kept their livestock and food supplies far below."


@pytest.fixture(autouse=True)
def reel(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    monkeypatch.setattr(image_gen, "find_references", lambda *a, **k: ([], "no reference (test)"))
    monkeypatch.setattr(picture_coverage, "locate_feature", lambda *a, **k: None)   # no locator call
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


# A production photo set's records (2026-11-15 sample): (archive title, the photo review's reason, shows_topic,
# rights clean). No shot class, as on production.
HYPOGEUM = [
    ("Hal Saflieni Hypogeum – Middle Level – The Holy of Holies.jpg",
     "Clear photograph of the Holy of Holies inside the Hal Saflieni Hypogeum.", "yes", True),
    ("Hal Saflieni Hypogeum – Oracle Chamber – The Oracle Hole.jpg",
     "Shows the acoustic niche / oracle hole inside the Oracle Chamber.", "yes", True),
    ("Hal Saflieni Hypogeum – Middle Level – The Central Chamber.jpg",
     "Clear view of the carved architectural features in the Central Chamber.", "yes", True),
    ("Hal Saflieni Hypogeum – Middle Level – The Decorated Chamber.jpg",
     "Clear photograph of the Decorated Chamber within the hypogeum.", "yes", True),
    ("Richard Ellis, Hal Saflieni Hypogeum (one of the painted rooms).jpg",
     "Historic archival photograph by Richard Ellis showing the decorated chamber.", "yes", True),
    ("Hal Saflieni Hypogeum – Upper Level.jpg",
     "Shows the modern protective enclosure and walkways overlooking the Upper Level of the hypogeum.", "yes", True),
    ("Hal Saflieni Hypogeum – Wall paintings in the Oracle Chamber.jpg",          # beat 7's pick
     "Close-up of the prehistoric red ochre painted spiral motifs on the ceiling.", "yes", True),
    ("Richard Ellis, Hal Saflieni Hypogeum (large room with painted ceiling).jpg",
     "Historic archival photograph by Richard Ellis showing the painted ceiling and oracle niche.", "yes", True),
    ("Richard Ellis, Hal Saflieni Hypogeum (passage in lower storey).jpg",
     "Historic archival photograph by Richard Ellis showing a passage in the lower storey.", "yes", True),
    # unused
    ("Malta 04 Hypogeum Hal Saflieni.jpg",
     "Historic interior photograph showing the rock-cut 'Holy of Holies' chamber inside the Hypogeum.", "yes", False),
    ("Hal Saflieni Museum.jpeg", "Cropped shot composed almost entirely of lettering on a wall.", "yes", True),
    ("Plan des Hypogaeums von Hal Saflieni.png",
     "Site plan and layout diagram of the three subterranean levels of the hypogeum.", "yes", True),
    ("Hypogeum enter.JPG", "Exterior facade and entrance building to the Hal Saflieni Hypogeum.", "yes", True),
    ("Saflieni Paola.jpg", "Street-level entrance facade of the Hal Saflieni Hypogeum site.", "yes", False),
    ("Model of the Ħal-Saflieni Hypogeum.jpg",
     "Museum scale model illustrating the multi-level layout of the hypogeum.", "partly", False),
    ("Hal Saflieni Hypogeum – Oracle Chamber.jpg", "Shows the oracle chamber's carved walls.", "yes", True),
]
ENTRANCE, PLAN = 12, 11


def make_set(folder: Path, records, size=(60, 100)) -> list[Path]:
    """Photos with production-shaped credits (no shot class)."""
    folder.mkdir(parents=True, exist_ok=True)
    paths, images = [], []
    for index, (title, seen, shows, clean) in enumerate(records):
        name = f"{index + 1:02d}_commons.jpg"
        pixels = np.random.default_rng(index).integers(0, 256, (*size, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name, "JPEG")
        paths.append(folder / name)
        images.append({"file": name, "title": f"File:{title}", "description": Path(title).stem,
                       "license": "CC0" if clean else "CC BY-SA 4.0",
                       "artist": "A. Photographer" if clean else "Unknown",
                       "source_url": f"https://example.org/{name}",
                       "vision_review": {"index": index + 1, "shows_topic": shows, "usable": True, "safe": True,
                                         "duplicate_of": None, "reason": seen, "kept": True}})
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return paths


def looks(monkeypatch, line: str, shown_by: set[str]):
    """Every photo shows its own line; `line` only a photo in `shown_by`."""
    asked = []

    def look(path, query, size=512, ask=None):
        asked.append(Path(path).name)
        ok = line not in str(query) or Path(path).name in shown_by
        return {"checked": True, "shows": ok, "burned_in_text": False, "reason": "it" if ok else "not that"}
    monkeypatch.setattr(beat_images, "picture_look", look)
    return asked


def beats_for(line: str, visual: str | None, n: int = 9, k: int = 6, seconds: float = 4.5) -> list[dict]:
    out = [{"start": seconds * i, "end": seconds * (i + 1), "text": f"The halls part {i + 1}."} for i in range(n)]
    out[k] = {**out[k], "text": line, **({"visual": visual} if visual else {})}
    return out


def fit(tmp_path, pool, line, visual):
    return scene_planner.fit_to_lines(beats_for(line, visual), list(pool[:9]), pool, "the site",
                                      work_dir=tmp_path / "run")


# ------------------------------------------------------------------ what production's records say each photo is
def test_the_view_is_read_from_production_records_without_a_shot_class(tmp_path):
    views = {title: scene_planner._stand_in_view({"title": f"File:{title}", "description": Path(title).stem,
                                                  "vision_review": {"shows_topic": shows, "reason": seen}})
             for title, seen, shows, _ in HYPOGEUM}
    assert views["Hypogeum enter.JPG"] == "exterior" and views["Saflieni Paola.jpg"] == "exterior"
    assert views["Plan des Hypogaeums von Hal Saflieni.png"] == "plan"
    assert views["Model of the Ħal-Saflieni Hypogeum.jpg"] == "plan"
    assert views["Hal Saflieni Hypogeum – Wall paintings in the Oracle Chamber.jpg"] == "detail"
    assert views["Hal Saflieni Museum.jpeg"] == "detail"
    assert views["Hal Saflieni Hypogeum – Middle Level – The Holy of Holies.jpg"] == "interior"
    assert views["Hal Saflieni Hypogeum – Upper Level.jpg"] == "unknown"      # nothing says: never a stand-in
    # an archive's long description says what the object is, not how it was photographed
    cup = {"title": "File:British Museum The Lycurgus Cup 04.jpg",
           "description": "Lit from inside, the glass glows red.",
           "vision_review": {"reason": "Sharp and well-lit side view showing a youth throwing a stone."}}
    assert scene_planner._stand_in_view(cup) == "unknown"


# ------------------------------------------------------------------ the production shape, replayed
def test_hal_shape_a_photo_that_shows_the_line_is_placed_first(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", HYPOGEUM)
    looks(monkeypatch, LINE, {pool[15].name})          # the last unused photo shows it
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert out[6] == pool[15] and not report.get("stand_in") and 7 in report["fits"]
    assert scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_hal_shape_with_no_photo_of_the_line_a_declared_general_view_stands_in(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", HYPOGEUM)
    asked = looks(monkeypatch, LINE, set())
    beats = beats_for(LINE, NAMED_SUBJECT)
    out, report = scene_planner.fit_to_lines(beats, list(pool[:9]), pool, "the site", work_dir=tmp_path / "run")
    # Before: beat 6's photo held over beat 7 (a repeat, 9.0 s) and the gate stopped the run. Now: the entrance
    # building (exterior, its record names the facade the line names); never the Holy of Holies interior (no rights),
    # the lettering, the Upper Level (its record says no view), or the model (context, no rights).
    assert out[6] == pool[ENTRANCE]
    assert report["stand_in"] == [{"beat": 7, "from": pool[6].name, "to": pool[ENTRANCE].name,
                                   "instead_of": pool[5].name}]
    assert report["held"] == [] and 7 not in report["fits"]
    assert {"beat": 7, "tier": "stand_in", "to": pool[ENTRANCE].name, "cascade": True} in report["tiers"]
    [entry] = report["unshown"]
    assert entry["fallback"] == "stand_in" and entry["filled_by"] == pool[ENTRANCE].name
    gate = scene_planner.reel_photo_coverage(out, [4.5] * 9)
    assert gate["ok"], gate["problems"]
    for name in (p.name for p in pool[9:]):          # every unused photo was asked about first
        assert name in asked
    assert "beat 7: general view in place of a matching photo" in scene_planner.fit_note(report)
    [issue] = scene_planner.no_picture_issues(report)
    assert "general view in place of a matching photo" in issue["issue"] and issue["severity"] == "info"
    rows = picture_coverage.coverage(beats, out, report)
    assert rows[6]["tier"] == "stand_in" and rows[6]["cascade"] is True
    assert picture_coverage.cascade_beats({"beats": rows}) == {7: "stand_in"}


def test_a_named_subject_takes_the_site_plan_when_no_exterior_view_is_left(tmp_path, monkeypatch):
    records = [r if i != ENTRANCE else ("Hal Saflieni Hypogeum – Side chamber.jpg", "A side chamber.", "yes", True)
               for i, r in enumerate(HYPOGEUM)]
    pool = make_set(tmp_path / "topic", records)
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert out[6] == pool[PLAN] and report["stand_in"][0]["to"] == pool[PLAN].name


def test_a_named_subject_never_gets_an_inside_view_a_detail_or_an_unread_photo(tmp_path, monkeypatch):
    records = [r if i not in (ENTRANCE, PLAN) else ("Hal Saflieni Hypogeum – Side chamber.jpg", "A side chamber.",
                                                    "yes", True) for i, r in enumerate(HYPOGEUM)]
    pool = make_set(tmp_path / "topic", records)
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert not report.get("stand_in")
    assert out[6] == pool[5] and report["held"][-1]["beat"] == 7     # held as ruled; the gate decides
    assert not scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


# ------------------------------------------------------------------ a kind-of-thing line (the 2026-10-29 lesson)
DEEP_CITY = [
    ("Derinkuyu Underground City 9843.jpg",
     "Clear view of a corridor and massive rolling stone door inside Derinkuyu Underground City.", "yes", True),
    ("Derinkuyu Underground City 9831.jpg",
     "View looking down a deep vertical ventilation and water shaft in Derinkuyu.", "yes", True),
    ("Derinkuyu Underground City.jpg", "Underground carved tunnel in Derinkuyu with electric lighting.", "yes", True),
    ("Rolling stone door Derinkuyu.jpg",
     "Clear, vertical view of a rolling stone door and the narrow passage leading beyond.", "yes", True),
    ("Derinkuyu Underground City 9913.jpg", "A well-lit rolling stone door mechanism set into the rock passage.",
     "yes", True),
    ("Derinkuyu Underground City 9807.jpg",
     "Interconnected carved chambers and openings across different levels of Derinkuyu.", "yes", True),
    ("Derinkuyu painted panel.jpg", "A painted stone panel on the rock wall.", "yes", True),     # beat 7's pick
    ("Derinkuyu Underground City 9815.jpg",
     "Wide shot showing a round rolling stone door recessed into the tunnel wall.", "yes", True),
    ("Derinkuyu Underground City 9798.jpg",
     "View into a lower carved level with prominent modern visitors and a modern sign.", "yes", True),
    # unused, details first in the planner's order
    ("Derinkuyu rock wall.jpg", "Close-up geological detail of the limestone wall.", "yes", True),
    ("Derinkuyu dark rock.jpg", "A dark rock surface, close-up.", "yes", True),
    ("Derinkuyu Underground City, Nevşehir Province, Turkey.jpg",
     "Shows the modern surface exit booth and turnstile of Derinkuyu Underground City.", "partly", True),
    ("Underground City - Derinkuyu - October.jpg", "Carved chamber with masonry wall structure in Derinkuyu.",
     "yes", True),
]


def test_a_kind_of_thing_line_gets_an_inside_view_of_the_site_never_a_detail(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", DEEP_CITY)
    looks(monkeypatch, STORES, set())
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING)
    assert out[6] == pool[12]                       # the carved chamber: not the details, not the context booth
    assert report["stand_in"][0]["to"] == pool[12].name and report["unshown"][0]["fallback"] == "stand_in"
    assert scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_only_details_and_unread_photos_left_means_no_stand_in(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", DEEP_CITY[:12])
    looks(monkeypatch, STORES, set())
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING)
    assert not report.get("stand_in") and report["held"][-1]["beat"] == 7


def test_a_landscape_video_never_takes_a_stand_in(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1920)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1080)
    pool = make_set(tmp_path / "topic", HYPOGEUM)
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert not report.get("stand_in") and out[6] == pool[5]      # no gate in 16:9: the shot is held


# ------------------------------------------------------------------ a real photo before any derived picture
def test_a_photo_that_shows_the_line_comes_before_a_detail_crop(tmp_path, monkeypatch):
    """On a9424d8d the beat took a detail crop (the cascade) and the unused photo that shows the line was never asked
    about (the search ran only before a refused hold)."""
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 10)
    pool = make_set(tmp_path / "topic", DEEP_CITY, size=(300, 400))
    looks(monkeypatch, STORES, {pool[12].name})
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING)
    assert out[6] == pool[12] and 7 in report["fits"]
    assert report["swapped"][-1] == {"beat": 7, "from": pool[6].name, "to": pool[12].name, "wider": True}
    assert not [t for t in report["tiers"] if t["tier"] == "detail_crop"]


# ------------------------------------------------------------------ the video check
# Production's video-check wording for a picture that does not show its line (QA records, 2026-12-18).
MODEL_RATHER = ("the image shows a modern reconstructed model of the ancient Antikythera Mechanism rather than a "
                "medieval European astronomical clock")
TEXT_PANEL = "beat 7 uses an unappealing museum text panel rather than an artifact or diagram"


def test_the_declaration_reaches_the_judge_for_the_declared_beat_only():
    beat = {"text": LINE}
    assert video_qa.STAND_IN_TAG in video_qa.beat_prompt(7, beat, None, {7})
    assert video_qa.STAND_IN_TAG not in video_qa.beat_prompt(6, beat, None, {7})
    assert video_qa.STAND_IN_TAG not in video_qa.beat_prompt(7, beat)
    assert video_qa.STAND_IN_PREFIX in video_qa.SYSTEM


def _coverage(tier: str, planned: str | None, beats=(7,)) -> dict:
    rows = [{"beat": i, "seconds": 4.5, "tier": "exact", "cascade": False, "planned_visual": None}
            for i in range(1, 13)]
    for b in beats:
        rows[b - 1] = {"beat": b, "seconds": 4.5, "tier": tier, "cascade": tier != "exact", "planned_visual": planned}
    return {"beats": rows}


def _graded(issue: str, coverage: dict, beat: int = 7, severity: str = "major") -> dict:
    return video_qa.coverage_severity([{"beat": beat, "severity": severity, "issue": issue}], coverage)[0]


def test_a_declared_stand_in_said_to_show_something_rather_than_the_line_is_a_warning():
    for issue in (MODEL_RATHER, f"{video_qa.STAND_IN_PREFIX} the entrance building, not the Holy of Holies facade.",
                  "The picture shows the entrance building instead of the Holy of Holies facade."):
        row = _graded(issue, _coverage("stand_in", NAMED_SUBJECT))
        assert row["severity"] == "info" and row["warning"] is True and row["tier"] == "stand_in", issue


@pytest.mark.parametrize("issue", [
    TEXT_PANEL,                                                                     # text in the picture
    "It shows a different site rather than the Holy of Holies.",                    # a wrong subject named outright
    "The chamber could be mistaken for the Holy of Holies itself.",                 # could pass for the named thing
    "The entrance photo is shown again: a repeat of beat 3.",                       # a repeat
    "A watermark sits in the corner rather than a clean frame.",                    # a defect
])
def test_on_a_declared_stand_in_a_wrong_misleading_defective_or_repeated_picture_still_blocks(issue):
    assert _graded(issue, _coverage("stand_in", NAMED_SUBJECT))["severity"] == "major"


def test_undeclared_beats_are_graded_as_before():
    assert _graded(MODEL_RATHER, _coverage("exact", NAMED_SUBJECT))["severity"] == "major"
    assert _graded(MODEL_RATHER, _coverage("detail_crop", KIND_OF_THING))["severity"] == "major"
    assert _graded(MODEL_RATHER, _coverage("graphic", NAMED_SUBJECT))["severity"] == "major"
    assert _graded(MODEL_RATHER, _coverage("stand_in", NAMED_SUBJECT), severity="critical")["severity"] == "critical"


def test_the_downgrade_cap_holds_for_stand_ins():
    rows = video_qa.coverage_severity([{"beat": b, "severity": "major", "issue": MODEL_RATHER} for b in (3, 5, 7)],
                                      _coverage("stand_in", NAMED_SUBJECT, beats=(3, 5, 7)))
    assert all(r["severity"] == "major" and r["coverage_ceiling"] for r in rows)


def test_a_stand_in_said_only_not_to_show_the_thing_is_not_withdrawn_from_the_re_plan():
    fit_report = {"stand_in": [{"beat": 7, "to": "13_commons.jpg"}]}
    finding = lambda beat, text: SimpleNamespace(beat=beat, issue=text)   # noqa: E731
    assert scene_planner.declared_stand_ins(fit_report, [finding(7, MODEL_RATHER)]) == {7}
    assert scene_planner.declared_stand_ins(fit_report, [finding(7, MODEL_RATHER), finding(7, TEXT_PANEL)]) == set()
    assert scene_planner.declared_stand_ins(fit_report, [finding(5, MODEL_RATHER)]) == set()
    assert scene_planner.declared_stand_ins({}, [finding(7, MODEL_RATHER)]) == set()


def test_renumbering_keeps_the_stand_in_record():
    report = {"stand_in": [{"beat": 3, "to": "x.jpg"}], "unshown": [], "tiers": []}
    assert scene_planner.remap_beats(report, [0, 1, 1, 2])["stand_in"] == [{"beat": 2, "to": "x.jpg"}]
