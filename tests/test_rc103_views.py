"""rc103: the view an old picture shows is put on record, so an unused one can stand under a sentence no photo shows,
and a set without enough such pictures starts no run. The plans are those of the three runs lost on 28 December 2026
(Iron Pillar of Delhi twice, Mary, Queen of Scots), rebuilt from their error texts and the kind of record their pictures
have.
No network, no model."""
import json
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import main
from src import asset_pipeline as ap
from src import beat_images, config, image_review, photo_views, scene_planner
from src import picture_coverage as pc
from src.credits import load_credits, save_credits
from src.visual_engine import MissingAssetsError

MARY = {"id": "mary", "title": "Mary, Queen of Scots: The Lost Letters", "location": {"city": "Paris"}}
PILLAR = {"id": "pillar", "title": "The Iron Pillar of Delhi", "location": {"city": "Delhi", "country": "India"}}
LINES = ["What did she hide?", "Nineteen years a prisoner in England,", "watched by the men of Elizabeth.",
         "She wrote in a cipher of her own.", "The papers lay in France under a wrong name,", "filed as Italian.",
         "Three codebreakers found them online,", "and read them in 2023.", "They hold fifty thousand words."]


def rows(kind, n):
    seen = {"mary": ("A picture of Mary, Queen of Scots, by its record.",
                     {"subject_kind": "person", "subject": "Mary, Queen of Scots", "portrait": True}),
            "pillar": ("Shows the Iron Pillar clearly.", {"subject_kind": "thing"})}[kind]
    title = {"mary": "Mary, Queen of Scots Met DP8900", "pillar": "Iron Pillar of Delhi "}[kind]
    return [{"file": f"{i:02d}_commons.jpg", "title": f"File:{title}{i:02d}.jpg", "license": "CC0", "relevance": i,
             "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg", "artist": f"Photographer {i}",
             "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "duplicate_of": None, "quality": 4,
                               "depiction": "drawing", "shot_class": "archival", "reason": seen[0], **seen[1]}}
            for i in range(1, n + 1)]


def make(folder, kind, n=12):
    folder.mkdir()
    images = rows(kind, n)
    for i, row in enumerate(images):
        pixels = np.random.default_rng(i).integers(0, 256, (160, 90, 3), dtype=np.uint8)
        Image.fromarray(pixels).resize((900, 1600)).save(folder / row["file"])
    save_credits(folder, {"images": images, "reviewed": True})
    scene_planner._folder_credits.cache_clear()
    return [folder / r["file"] for r in images]


@pytest.fixture
def assets(tmp_path, monkeypatch):
    for module in (ap, config, main):
        monkeypatch.setattr(module, "ASSETS_DIR", tmp_path)
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "fit.json")
    monkeypatch.setattr(pc, "crop_look", lambda *a, **k: None)   # no detail is offered: the hardest case
    return tmp_path


def answers(monkeypatch, view="whole", limit=99):
    calls = []

    def call(system, content, schema, **kw):
        n = sum(c["type"] == "image" for c in content)
        if len(calls) >= limit:
            raise photo_views.LLMError("no answer")
        calls.append(n)
        assert kw["task_class"] == "light"
        return photo_views.Views(pictures=[{"index": i, "view": view} for i in range(1, n + 1)])
    monkeypatch.setattr(photo_views.free_llm, "call", call)
    return calls


def plan(topic, photos, monkeypatch, shown=(0, 1, 4, 7)):
    """The gate's answer on the plan: only the lines of `shown` have a photo of their own."""
    own = {LINES[k]: photos[i].name for i, k in enumerate(shown)}
    monkeypatch.setattr(beat_images, "line_fit", lambda p, line, subject, cache, digest=None: {
        "fits": own.get(line) == p.name, "reason": "It does not show it.", "cached": True})
    beats = [{"text": t, "start": 3.5 * i, "end": 3.5 * (i + 1), "visual": "named_subject"}
             for i, t in enumerate(LINES)]
    seconds = [3.5] * len(beats)
    first = photos[:len(beats)]
    scenes, fit = scene_planner.fit_to_lines(beats, first, photos, topic["title"], durations=seconds, topic=topic)
    scenes, fit = scene_planner.settle_repeats(beats, scenes, seconds, fit, photos, [], topic["title"], topic)
    return scene_planner.reel_photo_coverage(scenes, seconds), fit, scenes


def test_mary_gets_her_stand_ins_from_what_the_review_said_with_no_new_look(assets, monkeypatch):
    photos = make(assets / "mary", "mary")
    calls = answers(monkeypatch)
    assert photo_views.look(MARY) == 0 and not calls
    gate, fit, scenes = plan(MARY, photos, monkeypatch)
    assert gate["ok"], gate["problems"]
    assert len({p.name for p in scenes}) == len(LINES) and len(fit["stand_in"]) >= 5   # no photo twice


def test_mary_as_it_was(assets, monkeypatch):
    photos = make(assets / "mary", "mary")
    monkeypatch.setattr(photo_views, "likeness", lambda entry: False)
    gate, fit, _ = plan(MARY, photos, monkeypatch)
    assert gate["repeats"] and "have no view on their records" in scene_planner.coverage_refusal(gate, fit)


def test_the_pillar_needs_one_look_and_passes_after_it(assets, monkeypatch):
    photos = make(assets / "pillar", "pillar")
    before, fit, _ = plan(PILLAR, photos, monkeypatch)
    assert before["repeats"] and "have no view on their records" in scene_planner.coverage_refusal(before, fit)
    calls = answers(monkeypatch)
    assert photo_views.look(PILLAR) == 12 and calls == [12]
    gate, fit, scenes = plan(PILLAR, photos, monkeypatch)
    assert gate["ok"], gate["problems"]
    assert len({p.name for p in scenes}) == len(LINES)
    assert photo_views.look(PILLAR) == 0 and calls == [12]   # kept: never asked again


def test_a_part_never_stands_in_and_the_look_goes_before_the_words(assets, monkeypatch):
    make(assets / "pillar", "pillar")
    answers(monkeypatch, "part")
    photo_views.look(PILLAR)
    images = load_credits(assets / "pillar")["images"]
    assert {scene_planner._stand_in_view(im) for im in images} == {"detail"} and not photo_views.general(images)
    statue = {**images[0], "title": "File:Statue.jpg", "view_look": {"view": "whole", "sha256": ""}}
    statue.pop("source_sha256", None)
    assert scene_planner._stand_in_view(statue) == "exterior"
    assert scene_planner._stand_in_view({**statue, "source_sha256": "other bytes"}) == "detail"   # a replaced file


def test_only_what_the_record_does_not_say_is_asked(assets, monkeypatch):
    make(assets / "pillar", "pillar", 6)
    data = load_credits(assets / "pillar")
    said = ["Wide view of the whole site.", "Interior of the hall.", "Close-up of the inscription.",
            "A statue on its base.", "Wide shot from outside.", None]
    for row, words in zip(data["images"], said, strict=True):
        row["vision_review"]["reason"] = words or row["vision_review"]["reason"]
        row["vision_review"].pop("shot_class")
    save_credits(assets / "pillar", data)
    assert [im["file"][:2] for im in photo_views.due(load_credits(assets / "pillar")["images"])] == ["06"]
    data["images"][0]["vision_review"]["usable"] = False   # two are left: the statue may be shown whole
    assert [im["file"][:2] for im in photo_views.due(data["images"])] == ["04", "06"]


def test_a_look_that_fails_records_nothing_and_stops_nothing(assets, monkeypatch):
    make(assets / "pillar", "pillar", 14)
    answers(monkeypatch, limit=1)
    assert photo_views.look(PILLAR) == 12   # the second dozen got no answer
    assert len(photo_views.due(load_credits(assets / "pillar")["images"])) == 2
    make(assets / "p2", "pillar")
    answers(monkeypatch, limit=0)
    topic = {**PILLAR, "id": "p2"}
    assert photo_views.look(topic) == 0 and photo_views.short(topic) == ""
    assert photo_views.short({"id": "none", "title": "T"}) == ""


def test_a_set_without_general_views_starts_no_run(assets, monkeypatch):
    make(assets / "pillar", "pillar")
    make(assets / "mary", "mary")
    answers(monkeypatch, "part")
    monkeypatch.setattr(ap, "ensure_pool", lambda topic, folder=None, **k: True)
    skipped = []
    with ap.choosing():
        assert ap.first_ready([PILLAR, MARY], skipped=skipped) is MARY
    assert "needs 3 such" in skipped[0][1] and skipped[0][0] is PILLAR
    # and before the voice is paid for, also for a run asked for by name
    kept = []
    coordinator = SimpleNamespace(db=SimpleNamespace(update_run=lambda run, status, script_payload: kept.append(run)))
    monkeypatch.setattr(main.host_state, "exists", lambda path: True)
    with pytest.raises(MissingAssetsError, match="before the voice: none of its photos shows the whole"):
        main.PipelineCoordinator._photo_pool_gate(coordinator, PILLAR, "run_x", {"narration_script": " ".join(LINES)})
    assert kept == ["run_x"]
    main.PipelineCoordinator._photo_pool_gate(coordinator, MARY, "run_y", {"narration_script": " ".join(LINES)})


def test_the_rule_counts_by_the_plan_s_own_words(assets, monkeypatch):
    make(assets / "mary", "mary", 5)
    images = load_credits(assets / "mary")["images"]
    assert len(photo_views.general(images)) == 5
    images[0]["description"] = "With a printed label."
    images[1]["vision_review"]["usable"] = False
    images[2]["license"] = "All rights reserved"
    assert len(photo_views.general(images)) == 2
    assert image_review.tier(images[1]) == "weak" and json.dumps(images)


def test_the_plan_of_a_run_that_goes_on_records_them_too(monkeypatch):
    seen = []
    monkeypatch.setattr(photo_views, "look", lambda topic, folder: seen.append(topic["id"]))
    monkeypatch.setattr(main, "fit_to_lines", lambda *a, **k: ([], {"judged": 0, "cached": 0}))
    coordinator = SimpleNamespace(_progress_note=lambda *a: None, _check_cancel=lambda run: None)
    main.PipelineCoordinator._fit_pictures(coordinator, "run_x", MARY, [], [], [], [], [])
    assert seen == ["mary"]
