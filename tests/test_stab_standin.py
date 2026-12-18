"""Stability, stand-in lane (production 2026-12-18): a Reel's beat 7 said a line no photo of its 16-photo set showed;
its pick was judged wrong, the previous shot was held (9.0 s, a repeat) and the plan gate stopped the run after the
voice, music and render. Now every unused photo is asked about in step 1, before any derived or drawn picture, and
where the gate would still refuse the hold, a declared stand-in (a general view of the topic's own site) takes the
beat: never a detail, never an inside view for a named subject, said on the card, passed by the judges as one."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src import beat_images, config, image_gen, picture_coverage, scene_planner, video_qa
from src.picture_coverage import KIND_OF_THING, NAMED_SUBJECT

LINE = "Sunlight during the winter solstice illuminated the facade of the inner sanctum."
STORES = "Wide rooms held livestock and food supplies."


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


# The production set's shape (16 photos): the named feature, chambers, a ceiling painting, the upper level, the
# entrance building, a model. (shot class, what the photo review saw, shows_topic)
SET = [
    ("interior", "The inner sanctum, middle level.", "yes"),
    ("interior", "The oracle chamber and its niche.", "yes"),
    ("interior", "Carved features of the central chamber.", "yes"),
    ("interior", "The decorated chamber.", "yes"),
    ("wide", "Upper level seen from the walkways.", "yes"),
    ("interior", "A lower passage, archival photograph.", "yes"),
    ("detail", "Red ochre spirals painted on the ceiling.", "yes"),     # beat 7's pick
    ("interior", "Another view of the decorated chamber.", "yes"),
    ("interior", "A side chamber.", "yes"),
    ("wide", "A wide view of the central chamber hall.", "yes"),       # unused: wide, but inside: never named
    ("detail", "Detail of the carved doorway.", "yes"),                 # unused detail
    ("interior", "The middle level's main chamber.", "yes"),            # unused interior
    ("wide", "Exterior facade and entrance building of the site.", "yes"),   # unused: the overall view
    ("unknown", "Scale model of the whole site in the museum.", "yes"),      # unused: the model
    ("wide", "The town around the site.", "partly"),                    # context, never a stand-in
    ("wide", "Upper level, protective enclosure.", "yes"),               # unused wide
]


def make_set(folder: Path, records=SET, size=(60, 100)) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths, images = [], []
    for index, (kind, seen, shows) in enumerate(records):
        name = f"{index + 1:02d}_commons.jpg"
        pixels = np.random.default_rng(index).integers(0, 256, (*size, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name, "JPEG")
        paths.append(folder / name)
        images.append({"file": name, "title": f"File:{name}", "license": "CC0", "source_url": f"https://example.org/{name}",
                       "vision_review": {"shows_topic": shows, "usable": True, "safe": True, "reason": seen,
                                         "shot_class": kind}})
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


def fit(tmp_path, pool, line, visual, plan=None):
    plan = list(plan or pool[:9])
    return scene_planner.fit_to_lines(beats_for(line, visual), plan, pool, "the site", work_dir=tmp_path / "run")


# ------------------------------------------------------------------ the production shape, replayed
def test_hal_shape_a_photo_that_shows_the_line_is_placed_first(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic")
    looks(monkeypatch, LINE, {pool[15].name})          # the last unused photo shows it
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert out[6] == pool[15] and not report.get("stand_in") and 7 in report["fits"]
    assert scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_hal_shape_with_no_photo_of_the_line_a_declared_general_view_stands_in(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic")
    asked = looks(monkeypatch, LINE, set())
    beats = beats_for(LINE, NAMED_SUBJECT)
    out, report = scene_planner.fit_to_lines(beats, list(pool[:9]), pool, "the site", work_dir=tmp_path / "run")
    # Before: beat 6's photo held over beat 7 (a repeat, 9.0 s) and the gate stopped the run. Now: the entrance
    # building (an exterior wide view, the closest record to the line), never the inside wide view or the detail.
    assert out[6] == pool[12]
    assert report["stand_in"] == [{"beat": 7, "from": pool[6].name, "to": pool[12].name, "instead_of": pool[5].name}]
    assert report["held"] == [] and 7 not in report["fits"]
    assert {"beat": 7, "tier": "stand_in", "to": pool[12].name, "cascade": True} in report["tiers"]
    [entry] = report["unshown"]
    assert entry["fallback"] == "stand_in" and entry["filled_by"] == pool[12].name
    gate = scene_planner.reel_photo_coverage(out, [4.5] * 9)
    assert gate["ok"], gate["problems"]
    for name in (p.name for p in pool[9:]):          # every unused photo was asked about first
        assert name in asked
    # Said on the card as what it is, never as a photo of the line.
    note = scene_planner.fit_note(report)
    assert "beat 7: general view in place of a matching photo" in note
    [issue] = scene_planner.no_picture_issues(report)
    assert "general view in place of a matching photo" in issue["issue"] and issue["severity"] == "info"
    # The coverage record: a lower tier, chosen because no photo showed the line.
    rows = picture_coverage.coverage(beats, out, report)
    assert rows[6]["tier"] == "stand_in" and rows[6]["cascade"] is True
    assert picture_coverage.cascade_beats({"beats": rows}) == {7: "stand_in"}


def test_a_named_subject_never_gets_an_inside_view_or_a_detail(tmp_path, monkeypatch):
    records = [r if i not in (12, 13, 15) else ("interior", "A further chamber.", "yes") for i, r in enumerate(SET)]
    pool = make_set(tmp_path / "topic", records)
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert not report.get("stand_in")                  # the wide chamber hall, the detail: none qualifies
    assert out[6] == pool[5] and report["held"][-1]["beat"] == 7     # held as ruled; the gate decides
    assert not scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_a_named_subject_may_take_the_model_of_the_whole(tmp_path, monkeypatch):
    records = [r if i not in (12, 15) else ("interior", "A further chamber.", "yes") for i, r in enumerate(SET)]
    pool = make_set(tmp_path / "topic", records)
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert out[6] == pool[13] and report["stand_in"][0]["to"] == pool[13].name


# ------------------------------------------------------------------ a kind-of-thing line (the 2026-10-29 lesson)
DEEP_CITY = [
    ("interior", "Corridor and a rolling stone door.", "yes"),
    ("interior", "A ventilation shaft, looking down.", "yes"),
    ("interior", "Carved tunnel with electric lighting.", "yes"),
    ("interior", "A rolling stone door recessed in the wall.", "yes"),
    ("interior", "A stone door mechanism.", "yes"),
    ("interior", "Lower carved level.", "yes"),
    ("detail", "A painted stone panel.", "yes"),                 # beat 7's pick
    ("interior", "Narrow passage beyond a door.", "yes"),
    ("interior", "Chamber with a masonry wall.", "yes"),
    ("detail", "A painted stone panel, close-up.", "yes"),       # unused details, first in pool order
    ("detail", "Dark rock surface close-up.", "yes"),
    ("interior", "Carved cavern with stone reinforcement.", "yes"),
    ("wide", "Interconnected carved chambers across levels.", "yes"),
]


def test_a_kind_of_thing_line_gets_a_wide_or_interior_view_never_a_detail(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", DEEP_CITY)
    looks(monkeypatch, STORES, set())
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING)
    [row] = report["stand_in"]
    chosen = DEEP_CITY[pool.index(out[6])]
    assert chosen[0] in ("wide", "interior") and out[6] not in (pool[6], pool[9], pool[10])
    assert out[6] == pool[11]                       # the planner's order among equals
    assert report["unshown"][0]["fallback"] == "stand_in"
    assert scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_only_details_left_means_no_stand_in(tmp_path, monkeypatch):
    records = DEEP_CITY[:11] + [("detail", "Chisel marks.", "yes"), ("detail", "Soot on the ceiling.", "yes")]
    pool = make_set(tmp_path / "topic", records)
    looks(monkeypatch, STORES, set())
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING)
    assert not report.get("stand_in") and report["held"][-1]["beat"] == 7


def test_a_landscape_video_never_takes_a_stand_in(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1920)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1080)
    pool = make_set(tmp_path / "topic")
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert not report.get("stand_in") and out[6] == pool[5]      # no gate in 16:9: the shot is held


# ------------------------------------------------------------------ a real photo before any derived picture
def test_a_photo_that_shows_the_line_comes_before_a_detail_crop(tmp_path, monkeypatch):
    """On a9424d8d the beat took a detail crop (the cascade) and the unused photo that shows the line was never asked
    about (the search ran only before a refused hold)."""
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 10)
    records = [("interior", f"The halls, view {i + 1}.", "yes") for i in range(13)]
    pool = make_set(tmp_path / "topic", records, size=(300, 400))
    looks(monkeypatch, STORES, {pool[12].name})
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING)
    assert out[6] == pool[12] and 7 in report["fits"]
    assert report["swapped"][-1] == {"beat": 7, "from": pool[6].name, "to": pool[12].name, "wider": True}
    assert not [t for t in report["tiers"] if t["tier"] == "detail_crop"]


# ------------------------------------------------------------------ the judges after the render
def _coverage(tier: str, planned: str) -> dict:
    return {"beats": [{"beat": i, "seconds": 4.5, "tier": "exact", "cascade": False, "planned_visual": None}
                      for i in range(1, 7)] + [{"beat": 7, "seconds": 4.5, "tier": tier, "cascade": True,
                                                "planned_visual": planned}]}


def test_the_video_check_takes_a_declared_stand_in_as_one():
    not_shown = {"beat": 7, "severity": "major", "issue": "The image does not show the inner sanctum's facade."}
    [row] = video_qa.coverage_severity([dict(not_shown)], _coverage("stand_in", NAMED_SUBJECT))
    assert row["severity"] == "info" and row["warning"] is True and row["tier"] == "stand_in"
    # A wrong subject on a stand-in still blocks; an undeclared picture and a graphic on a named subject unchanged.
    wrong = {"beat": 7, "severity": "major", "issue": "It contradicts the line: a different site."}
    assert video_qa.coverage_severity([dict(wrong)], _coverage("stand_in", NAMED_SUBJECT))[0]["severity"] == "major"
    assert video_qa.coverage_severity([dict(not_shown)], _coverage("graphic", NAMED_SUBJECT))[0]["severity"] == "major"
    undeclared = _coverage("exact", NAMED_SUBJECT)
    undeclared["beats"][-1]["cascade"] = False
    assert video_qa.coverage_severity([dict(not_shown)], undeclared)[0]["severity"] == "major"


def test_a_stand_in_said_only_not_to_show_the_thing_is_not_withdrawn_from_the_re_plan():
    fit_report = {"stand_in": [{"beat": 7, "to": "13_commons.jpg"}]}
    finding = lambda beat, text: SimpleNamespace(beat=beat, issue=text)   # noqa: E731
    assert scene_planner.declared_stand_ins(fit_report, [finding(7, "It does not show the facade.")]) == {7}
    assert scene_planner.declared_stand_ins(fit_report, [finding(7, "It does not show the facade."),
                                                         finding(7, "A watermark in the corner.")]) == set()
    assert scene_planner.declared_stand_ins(fit_report, [finding(5, "It does not show the door.")]) == set()
    assert scene_planner.declared_stand_ins({}, [finding(7, "It does not show the facade.")]) == set()


def test_renumbering_keeps_the_stand_in_record():
    report = {"stand_in": [{"beat": 3, "to": "x.jpg"}], "unshown": [], "tiers": []}
    assert scene_planner.remap_beats(report, [0, 1, 1, 2])["stand_in"] == [{"beat": 2, "to": "x.jpg"}]
