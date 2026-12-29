"""rc104, item 8: a picture that shows something else than its sentence never reaches the render. The two real cases of
28 December 2026 with a stand-in for the model: a Triceratops under T. rex (the photo had both, the tall crop one), and
a railing under a river. No network, no model."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

import main
from src import beat_images, config, contradiction, line_rewording, scene_planner
from src.credits import save_credits

ROW = {"license": "CC0", "source_url": "https://commons.wikimedia.org/wiki/File:Fixture.jpg", "artist": "Someone"}
LINES = ["How did T. rex use its arms?", "One was the family of T. rex, whose tiny arms remain a mystery.",
         "The largest known skulls reach five feet long."]


def photos(folder, said):
    """{name: (its title, what its review saw)} as a topic's set on disk, each of its own colour."""
    folder.mkdir()
    rows = []
    for i, (name, (title, seen)) in enumerate(said.items()):
        im = Image.new("RGB", (900, 1600), (30 + 25 * i, 90, 200 - 20 * i))
        ImageDraw.Draw(im).ellipse((100 + 40 * i, 300, 800, 1200 - 60 * i), fill=(240, 20 * i, 80))
        im.save(folder / name)
        rows.append({**ROW, "file": name, "title": f"File:{title}.jpg", "vision_review": {
            "shows_topic": "yes", "usable": True, "safe": True, "duplicate_of": None, "reason": seen}})
    save_credits(folder, {"images": rows, "reviewed": True})
    scene_planner._folder_credits.cache_clear()
    return [folder / name for name in said]


@pytest.fixture
def rex(tmp_path, monkeypatch):
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "fit.json")
    monkeypatch.setattr(contradiction, "window", lambda *a: (0.2, 0.0, 0.8, 1.0))
    return photos(tmp_path / "t_rex", {
        "hook.jpg": ("Tyrannosaurus skeleton", "The mounted skeleton of a T. rex."),
        "both.jpg": ("T. rex and Triceratops", "A T. rex meets a Triceratops."),
        "skull.jpg": ("Tyrannosaurus skull", "The skull of a T. rex."),
        "hall.jpg": ("Tyrannosaurus in the hall", "Wide view of the whole mounted T. rex in a hall.")})


class Model:
    """Answers by the photo a piece was cut from; counts what it was asked."""

    def __init__(self, said, monkeypatch):
        self.said, self.asked = said, []
        monkeypatch.setattr(beat_images, "picture_look", self.look)

    def look(self, path, query, size=512, ask=None, own="", schema=None):
        name = next(n for n in self.said if n in path.stem)
        self.asked.append(name)
        line, shows, reason = self.said[name]
        assert ask and schema is beat_images.OnScreenVerdict
        return {"checked": line is not None, "shows": shows, "line": line, "reason": reason}


GOOD = {"hook": ("fits", True, "A T. rex."), "skull": ("fits", True, "A T. rex skull."),
        "hall": ("neutral", True, "The whole T. rex.")}


def mend(rex, tmp_path, scenes=(0, 1, 2), pool=None, fit=None):
    beats = [{"text": t} for t in LINES]
    return contradiction.mend(beats, [rex[i] for i in scenes], [3.0] * 3, fit or {}, rex if pool is None else pool, [],
                              "T. rex", tmp_path / "run")


def test_the_triceratops_gives_way_to_the_topic(rex, tmp_path, monkeypatch):
    model = Model({**GOOD, "both": ("other", False, "The head of a Triceratops.")}, monkeypatch)
    was = {"fits": [1, 2, 3], "tiers": [{"beat": 2, "tier": "exact", "to": "both.jpg"}]}
    out, fit, said = mend(rex, tmp_path, fit=was)
    assert [p.name for p in out] == ["hook.jpg", "hall.jpg", "skull.jpg"] and not said["left"]
    assert said["replaced"][0]["sees"] == "The head of a Triceratops." and fit["fits"] == [1, 3]
    assert [t["to"] for t in fit["tiers"]] == ["hall.jpg"]
    n = len(model.asked)
    mend(rex, tmp_path)
    assert len(model.asked) == n   # what was seen is kept: a resumed run asks nothing again


def test_with_nothing_to_take_its_place_the_run_stops_and_says_what_was_seen(rex, tmp_path, monkeypatch):
    Model({**GOOD, "both": ("other", False, "The head of a Triceratops.")}, monkeypatch)
    _, _, said = mend(rex, tmp_path, pool=rex[:3])
    assert [r["beat"] for r in said["left"]] == [2]
    words = contradiction.refusal(said["left"])
    assert "“One was the family of T. rex" in words and "The head of a Triceratops" in words
    from src.improve import classify_failure
    assert classify_failure(f"MissingAssetsError: {words}") == "run.failed.missing_photos"


def test_a_picture_of_the_topic_never_stops_a_run(rex, tmp_path, monkeypatch):
    Model({**GOOD, "both": ("other", True, "A T. rex, not the skull that is named.")}, monkeypatch)
    out, _, said = mend(rex, tmp_path, pool=rex[:3])
    assert out == rex[:3] and not said["left"] and [r["beat"] for r in said["kept"]] == [2]


def test_a_picture_that_was_kept_over_other_words_is_named_on_the_review_card(rex, tmp_path, monkeypatch):
    from src import review_card
    Model({**GOOD, "both": ("other", True, "A Triceratops.")}, monkeypatch)
    _, _, said = mend(rex, tmp_path, pool=rex[:3])
    payload = {"on_screen_check": said}
    evidence = review_card.ReviewEvidence(None, {}, [])
    review = review_card.Review("run_x", "1", "", "", payload, evidence, {}, tmp_path, sources=[])
    found = [n for n in review_card.notes(review) if "Picture and words differ" in n]
    assert len(found) == 1 and "the family of T. rex" in found[0] and "shows A Triceratops." in found[0]
    assert contradiction.card_lines({**said, "kept": []}) == contradiction.card_lines(None) == []


@pytest.mark.parametrize("answer", [("neutral", True, "T. rex."), ("sometimes", False, "?"), (None, False, "")])
def test_a_neutral_view_or_no_answer_changes_nothing(rex, tmp_path, monkeypatch, answer):
    model = Model({**GOOD, "both": answer}, monkeypatch)
    out, fit, said = mend(rex, tmp_path)
    assert out == rex[:3] and fit == {} and not said["replaced"] + said["left"]
    if answer[0] is None:
        assert said["stopped"] and model.asked == ["hook", "both"]   # the model is down: it is not asked on and on


def test_a_plan_costs_no_more_looks_than_the_cap(rex, tmp_path, monkeypatch):
    model = Model({**GOOD, "both": ("fits", True, "")}, monkeypatch)
    monkeypatch.setattr(contradiction, "LOOKS_MOST", 2)
    mend(rex, tmp_path)
    assert len(model.asked) == 2


def test_a_photo_seen_whole_and_known_to_fit_is_not_asked_again(rex, tmp_path, monkeypatch):
    from src.credits import sha256_file
    monkeypatch.setattr(contradiction, "window", lambda *a: (0.0, 0.0, 0.95, 1.0))
    keys = {beat_images.fit_key(sha256_file(p), line): {"fits": True, "reason": ""}
            for p, line in zip(rex, LINES, strict=False)}
    (tmp_path / "fit.json").write_text(json.dumps(keys), encoding="utf-8")
    model = Model({**GOOD, "both": ("other", False, "")}, monkeypatch)
    assert mend(rex, tmp_path)[0] == rex[:3] and not model.asked


def test_the_run_asks_before_the_render_and_a_failed_check_never_stops_it(rex, tmp_path, monkeypatch):
    coordinator = SimpleNamespace(_check_cancel=lambda run: None)
    against = main.PipelineCoordinator._against_its_line
    beats, fit = [{"text": t} for t in LINES], {"fits": [1]}
    monkeypatch.setattr(contradiction, "mend", lambda *a, **k: 1 / 0)
    scenes, kept, said = against(coordinator, "run_x", {"id": "t", "title": "T"}, beats, rex[:3], [3.0] * 3, fit, rex,
                                 [])
    assert scenes == rex[:3] and kept is fit and said["stopped"].startswith("error")
    text = Path(main.__file__).read_text(encoding="utf-8")
    if text:   # the look stands before the gate's record, and that before the render
        assert text.index("self._against_its_line(") < text.index('payload["photo_coverage_gate"] = {**coverage_gate')


def test_the_line_may_be_said_again_toward_a_photo_there_is(rex):
    beats = [{"text": t} for t in LINES]
    row = line_rewording.line_of(2, beats, rex[:3], rex)
    assert row == {"beat": 2, "text": LINES[1], "unused": [rex[3]]}
    assert line_rewording.line_of(1, beats, rex[:3], rex) is None   # never the hook


def test_the_middle_of_a_wide_photo_is_what_is_looked_at(tmp_path, monkeypatch):
    from src import parallax
    monkeypatch.setattr(parallax, "available", lambda: False)
    wide = tmp_path / "wide.jpg"
    Image.new("RGB", (3200, 900)).save(wide)
    x0, y0, x1, y1 = contradiction.window(wide, "A line.", "T", tmp_path / "s.jpg")
    assert (y0, y1) == (0, 1) and abs((x1 - x0) * 3200 / 900 - config.VIDEO_WIDTH / config.VIDEO_HEIGHT) < 0.01
    assert abs((x0 + x1) / 2 - 0.5) < 1e-6
