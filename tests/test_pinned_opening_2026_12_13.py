"""
Dev run, 13 Dec 2026: a repair pass (attempt 2) failed the photo coverage gate after a good render, "a photo shown
again: beat 5 repeats beat 1". The check had flagged beat 1, so beat 1 was planned again and the eight passing beats
were pinned to their pictures. The opening rule then took a pinned beat's picture for beat 1 (every Topic photo in
the pool was pinned; the planner's own opening was a photo found for the line), and the pin put the same picture
back on its beat: 8 distinct photos for 9 photo beats while the pool held 11.

With pins, the opening never takes a picture pinned on a later beat, a pinned opening stands, and a pinned picture
counts as shown wherever else the plan put it. Without pins nothing changes.
Photo names and lines below are test data shaped like that run's pool.
"""

import json
import random
from pathlib import Path

import pytest
from PIL import Image

from src import scene_planner as sp
from src.models import ScenePlan

TOPIC, WIDE, FOUND = "Shows the subject.", "Wide aerial overview of the whole site.", None


def _pool(folder: Path, entries) -> dict:
    """Distinct photos with a credits.json: (file, vision reason; None = found for a line, never looked at)."""
    folder.mkdir(parents=True, exist_ok=True)
    images = []
    for name, reason in entries:
        rnd = random.Random(name)
        im = Image.new("RGB", (32, 32))
        im.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(32 * 32)])
        im.resize((320, 320)).save(folder / name)
        entry = {"file": name, "title": f"File:{name}", "width": 2400, "height": 1800}
        if reason:
            entry["vision_review"] = {"shows_topic": "yes", "usable": True, "safe": True, "duplicate_of": None,
                                      "reason": reason}
        images.append(entry)
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}), encoding="utf-8")
    sp._folder_credits.cache_clear()
    return {name: folder / name for name, _ in entries}


def _plan(monkeypatch, pool, picks, pinned=None):
    """plan_scenes with the picture planner answering `picks` (names, one per beat); pins by 0-based beat."""
    media = list(pool.values())
    by = {p.name: i + 1 for i, p in enumerate(media)}
    monkeypatch.setattr(sp.free_llm, "enabled", lambda: True)
    monkeypatch.setattr(sp.free_llm, "available", lambda: True)
    monkeypatch.setattr(sp.free_llm, "call", lambda *a, **k: ScenePlan(images=[by[n] for n in picks], notes="planned"))
    beats = [{"start": 4.0 * i, "end": 4.0 * (i + 1), "text": f"Line {i + 1}."} for i in range(len(picks))]
    scenes, durations, _ = sp.plan_scenes(beats, media, feedback="Beat 1: wrong picture." if pinned else "",
                                          use_storyboard=False,
                                          pinned={k: pool[n] for k, n in (pinned or {}).items()} or None)
    return [p.name for p in scenes], sp.reel_photo_coverage(scenes, durations)


@pytest.fixture
def pool(tmp_path):
    """Four Topic photos (none with a recorded wide view) and three photos found for single lines."""
    return _pool(tmp_path / "assets", [("01.jpg", TOPIC), ("02.jpg", TOPIC), ("03.jpg", TOPIC), ("04.jpg", TOPIC),
                                       ("line_a.jpg", FOUND), ("line_b.jpg", FOUND), ("line_c.jpg", FOUND)])


def test_no_free_strong_photo_keeps_the_planned_opening_and_every_pin(pool, monkeypatch):
    """The run's case: beat 1 planned again on a photo found for its line, every Topic photo pinned on a later beat.
    The opening stays as planned; before, it took beat 3's pinned photo and the pin showed it a second time."""
    picks = ["line_a.jpg", "02.jpg", "01.jpg", "03.jpg", "04.jpg"]
    pinned = {1: "02.jpg", 2: "01.jpg", 3: "03.jpg", 4: "04.jpg"}
    names, gate = _plan(monkeypatch, pool, picks, pinned)
    assert names == picks
    assert gate["repeats"] == [] and gate["distinct"] == gate["photo_beats"] == 5


def test_opening_takes_a_free_strong_photo_never_a_pinned_one(pool, monkeypatch):
    """A Topic photo no pin holds opens the video (pool order, best-first), whether the pinned one is merely the
    first strong still or the one with the widest recorded view."""
    pinned = {1: "01.jpg", 2: "02.jpg", 3: "03.jpg"}
    names, gate = _plan(monkeypatch, pool, ["line_a.jpg", "01.jpg", "02.jpg", "03.jpg", "line_b.jpg"], pinned)
    assert names == ["04.jpg", "01.jpg", "02.jpg", "03.jpg", "line_b.jpg"] and gate["repeats"] == []

    wide = _pool(pool["01.jpg"].parent.parent / "wide", [("01.jpg", WIDE), ("02.jpg", TOPIC), ("03.jpg", TOPIC),
                                                          ("line_a.jpg", FOUND), ("line_b.jpg", FOUND)])
    assert sp.hook_shot(list(wide.values())) == wide["01.jpg"]
    names, gate = _plan(monkeypatch, wide, ["line_a.jpg", "02.jpg", "01.jpg", "line_b.jpg"], {1: "02.jpg", 2: "01.jpg"})
    assert names == ["03.jpg", "02.jpg", "01.jpg", "line_b.jpg"] and gate["repeats"] == []


def test_a_pinned_opening_stands_and_the_wide_shot_keeps_its_line(tmp_path, monkeypatch):
    """Beat 1 verified and pinned, a wider view planned on an unpinned later beat, every photo placed: the opening
    traded places with it, the pin restored beat 1 and the later beat was left showing beat 1's photo."""
    pool = _pool(tmp_path / "assets", [("01.jpg", TOPIC), ("02.jpg", WIDE), ("03.jpg", TOPIC)])
    picks = ["01.jpg", "03.jpg", "02.jpg"]
    names, gate = _plan(monkeypatch, pool, picks, {0: "01.jpg", 1: "03.jpg"})
    assert names == picks and gate["repeats"] == []


def test_a_pinned_picture_counts_as_shown_on_every_other_beat(pool, monkeypatch):
    a, b, c, d = (pool[n] for n in ("01.jpg", "02.jpg", "03.jpg", "04.jpg"))
    # the planner's own copy on an earlier unpinned beat is the one replaced, by the next unused photo
    assert sp.no_repeats([a, b, a, c], [a, b, c, d], [], pinned={2: a}) == [d, b, a, c]
    # a pin an earlier rule wrote over is not handed to another beat as "unused"
    assert sp.no_repeats([b, b, c], [a, b, c, d], [], pinned={2: a}) == [b, d, a]
    # nothing unused: the repeat stays for the hold to deal with, and the pin holds
    assert sp.no_repeats([a, b, a], [a, b], [], pinned={2: a}) == [a, b, a]
    # through the plan: an opening that is itself pinned later gives way to a free Topic photo
    names, gate = _plan(monkeypatch, pool, ["01.jpg", "line_a.jpg", "01.jpg", "02.jpg"], {2: "01.jpg", 3: "02.jpg"})
    assert names == ["03.jpg", "line_a.jpg", "01.jpg", "02.jpg"] and gate["repeats"] == []


def test_without_pins_the_opening_and_the_repeat_rule_are_as_before(pool, monkeypatch):
    """A fresh plan (no pins): the first strong still already placed still trades places with a weak opening, a
    wider recorded view still opens, and a later copy still takes the next unused photo."""
    names, gate = _plan(monkeypatch, pool, ["line_a.jpg", "02.jpg", "01.jpg", "03.jpg", "04.jpg"])
    assert names == ["01.jpg", "02.jpg", "line_a.jpg", "03.jpg", "04.jpg"] and gate["repeats"] == []
    stills = list(pool.values())
    a, b, c, d = stills[:4]
    assert sp.open_on_scale([pool["line_a.jpg"], b], stills) == [b, pool["line_a.jpg"]]
    assert sp.open_on_scale([a, b], stills) == [a, b]
    assert sp.no_repeats([a, b, a, c], [a, b, c, d], []) == [a, b, d, c]
    assert sp.no_repeats([a, b, a, c], [a, b, c, d], [], pinned={}) == [a, b, d, c]
