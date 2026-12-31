"""Stability, regenerate (production 2026-12-18): a Reel whose line no planned photo shows held the previous photo
(9.0 s, a repeat) while photos of the set no look had been asked about stayed unused, and the plan gate stopped the
run after the voice. Before a hold the gate would refuse, the planner now asks about every unused photo (within its
looks) and places one that shows the line; with none, the operator's rulings stand (held, and the gate decides)."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import test_prevoice_lines_2026_10_28 as prevoice   # its world: fixture photos, a judge, a recorded writer
from src import beat_images, config, prevoice_lines, scene_planner

world = prevoice.world

UNSHOWN = "Zorvath quillen drabbet morskel vintrope."


@pytest.fixture(autouse=True)
def reel(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


def photos(folder: Path, count: int) -> list[Path]:
    """`count` approved photos, too small for a punch-in (no detail crop can fill a beat)."""
    folder.mkdir(parents=True, exist_ok=True)
    paths, images = [], []
    for index in range(count):
        name = f"{index + 1:02d}_commons.jpg"
        pixels = np.random.default_rng(index).integers(0, 256, (60, 100, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name, "JPEG")
        paths.append(folder / name)
        images.append({"file": name, "title": f"File:{name}", "license": "CC0",
                       "source_url": f"https://example.org/{name}",
                       "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "reason": "the halls"}})
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return paths


def looks(monkeypatch, shown_by: set[str]):
    """The light model's look: every photo shows its own line; the UNSHOWN line only by a photo in `shown_by`."""
    asked = []

    def look(path, query, size=512, ask=None, **_k):
        asked.append(Path(path).name)
        ok = UNSHOWN not in str(query) or Path(path).name in shown_by
        return {"checked": True, "shows": ok, "burned_in_text": False,
                "reason": "it" if ok else "not that", "intruder": "none", "line": "fits" if ok else "against",
                "something_to_see": True, "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)
    return asked


def beats_for(n: int, k: int, seconds: float = 4.5) -> list[dict]:
    lines = [f"The halls part {i + 1}." for i in range(n)]
    lines[k] = UNSHOWN
    return [{"start": seconds * i, "end": seconds * (i + 1), "text": t} for i, t in enumerate(lines)]


def test_a_refused_hold_takes_an_unused_photo_that_shows_the_line(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 13)            # 9 photo beats, 4 photos unused
    plan = pool[:9]
    asked = looks(monkeypatch, {pool[12].name})       # only the last unused photo shows it (past the 3 swaps)
    beats = beats_for(9, 6)
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "halls", work_dir=tmp_path / "run")
    assert out[6] == pool[12] and report["held"] == [] and report["unshown"] == []
    assert report["swapped"][-1] == {"beat": 7, "from": plan[6].name, "to": pool[12].name, "wider": True}
    assert 7 in report["fits"]
    gate = scene_planner.reel_photo_coverage(out, [4.5] * 9)
    assert gate["ok"], gate["problems"]               # no repeat, no still over 6 s
    assert asked.count(pool[12].name) == 1            # each unused photo asked once for the line


def test_with_no_unused_photo_that_shows_the_line_the_hold_stands_as_ruled(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 13)
    looks(monkeypatch, set())
    out, report = scene_planner.fit_to_lines(beats_for(9, 6), list(pool[:9]), pool, "halls", work_dir=tmp_path / "run")
    assert out[6] == pool[5] and report["held"][-1]["beat"] == 7     # the 2026-10-29 rule: the shot is held
    assert not scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]  # and the gate decides, as before


def test_the_wider_search_stays_within_the_runs_looks(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 13)
    asked = looks(monkeypatch, {pool[12].name})
    out, report = scene_planner.fit_to_lines(beats_for(9, 6), list(pool[:9]), pool, "halls", work_dir=tmp_path / "run",
                                             max_calls=9)   # 8 picks + 1 swap: none left for the wider search
    # The search declines the looks the later beats need (they are judged), rather than spending them and stopping.
    assert len(asked) == 9 and report["judged"] == 9
    assert out[6] != pool[12] and {8, 9} <= set(report["fits"])


def test_a_landscape_video_also_takes_an_unused_photo_that_shows_the_line(tmp_path, monkeypatch):
    """Stand-in lane (2026-12-18): the search of every unused photo is part of step 1 in either shape (a real photo
    shown wins over a derived or drawn one, gate or no gate); with none, 16:9 keeps its held shot (no gate there)."""
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1920)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1080)
    pool = photos(tmp_path / "topic", 13)
    looks(monkeypatch, {pool[12].name})
    out, report = scene_planner.fit_to_lines(beats_for(9, 6), list(pool[:9]), pool, "halls", work_dir=tmp_path / "run")
    assert out[6] == pool[12] and report["held"] == []
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache2" / "picture_fit.json")   # no cached verdict
    looks(monkeypatch, set())
    out, report = scene_planner.fit_to_lines(beats_for(9, 6), list(pool[:9]), pool, "halls", work_dir=tmp_path / "run")
    assert out[6] == pool[5] and report["held"][-1]["beat"] == 7


# ------------------------------------------------------------------ the regenerated script's picture constraint
def _photos_in(prompt: str) -> str:
    return prompt.split("Photos the video can show:\n")[1].split("\n\nNarration sentences")[0]


def test_a_regenerated_script_is_held_to_the_same_photos_as_the_first_draft(world, tmp_path):
    """A regeneration for its facts (a new script from the previous run's payload, words not kept) is checked line by
    line against the same N photo descriptions as the first draft, and a line no photo shows goes back to the writer
    with those photos; the previous run's stamp does not stand in for the check."""
    first_draft = " ".join([prevoice.HOOK, prevoice.PANTHEON, prevoice.HARBOUR, prevoice.QUESTION, prevoice.CLOSE])
    first = world.check(prevoice._payload(first_draft))
    assert len(world.judge.calls) == 1 and world.revisions == []
    regen_dir = tmp_path / "regen_run"
    regen_dir.mkdir()
    # the writer revised the previous payload (its picture_lines stamp carried along) and added a line no photo shows
    regenerated = dict(first, narration_script=prevoice.ROMAN)
    out = world.check(regenerated, kept_words=False, run=regen_dir)
    assert len(world.judge.calls) == 3                           # judged, then its rewording judged
    assert _photos_in(world.judge.calls[1]) == _photos_in(world.judge.calls[0])
    assert _photos_in(world.judge.calls[0]).count("Photo ") == 2  # the N labelled photos of the set
    assert len(world.revisions) == 1 and prevoice.MODERN in world.revisions[0]["notes"]
    assert "Pantheon" in world.revisions[0]["notes"]               # toward what the same photos show
    assert out[prevoice_lines.STAGE]["rewritten"] == [prevoice.MODERN]


def test_a_fruitless_search_leaves_a_look_for_every_later_photo_beat(tmp_path, monkeypatch):
    """Review probe: 40 photos, a 9-beat Reel, beat 3's line shown by none: the search for it stops short of the
    run's looks, so beat 6's wrong pick is still judged and repaired (a photo shows its line)."""
    pool = photos(tmp_path / "topic", 40)
    plan = pool[:9]
    wrong = "Wexmor plandish trevolk quaster."

    def look(path, query, size=512, ask=None, **_k):
        if UNSHOWN in str(query):
            ok = False
        elif wrong in str(query):
            ok = Path(path).name == pool[9].name
        else:
            ok = True
        return {"checked": True, "shows": ok, "burned_in_text": False,
                "reason": "it" if ok else "not that", "intruder": "none", "line": "fits" if ok else "against",
                "something_to_see": True, "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)
    beats = beats_for(9, 2)
    beats[5]["text"] = wrong
    out, report = scene_planner.fit_to_lines(beats, list(plan), pool, "halls", work_dir=tmp_path / "run")
    assert out[5] == pool[9] and {"beat": 6, "from": plan[5].name, "to": pool[9].name} in report["swapped"]
    assert 6 in report["fits"] and report["held"][0]["beat"] == 3        # beat 3 still held, as ruled


def test_a_photo_that_shows_the_line_wins_over_a_matched_pick_judged_wrong(tmp_path, monkeypatch):
    """A pick the planner matched to the line, but the look judged wrong, gives way to an unused photo the look judged
    right."""
    pool = photos(tmp_path / "topic", 13)
    looks(monkeypatch, {pool[12].name})
    out, report = scene_planner.fit_to_lines(beats_for(9, 6), list(pool[:9]), pool, "halls", work_dir=tmp_path / "run",
                                             line_beat={pool[6]: 7})
    assert out[6] == pool[12]
    assert report["swapped"][-1]["wider"] is True
