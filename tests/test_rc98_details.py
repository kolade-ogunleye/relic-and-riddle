"""rc98: a detail cut from a photo is shown only where there is something to see, whole, and not against its line.

Of the 37 details in 35 finished development videos sixteen were a part of the topic and poor all the same: bare
ground, a crack in plaster, a crowd under "mortar that hardened over time", the Sphinx without its head. The one look a
detail gets asked only whether it belongs to the topic. No model and no network: every look is a stub."""
import pytest
from PIL import Image

from src import beat_images, config, scene_planner
from src import picture_coverage as pc
from tests.test_rc93_filler import photos, timed
from tests import test_rc98_fewer_shots as fewer

RIVERS, plan, reel = fewer.RIVERS, fewer.plan, fewer.reel   # reel: the 9:16 fixture
LINE = "New calcium carbonate crystals reseal each crack."


def answering(monkeypatch, calls=None, **more):
    said = {"checked": True, "shows": True, "burned_in_text": False, "reason": "r", "something_to_see": True,
            "intruder": "none", "line": "fits", "cut_off": False, **more}
    monkeypatch.setattr(beat_images, "picture_look", lambda p, q, **k: (calls if calls is not None else []).append(
        k) or dict(said))


@pytest.mark.parametrize("answer, fits, grade, topic", [
    ({}, True, pc.GOOD, True),
    ({"line": "neutral"}, False, "", True),
    ({"line": "against"}, False, "", True),                      # another line may still have this photograph
    ({"cut_off": True}, False, "", True),
    ({"something_to_see": False}, False, pc.DULL, True),       # may stand where nothing else does
    ({"shows": False}, False, "", False),
    ({"burned_in_text": True}, False, "", False)])
def test_what_one_look_says_of_a_detail(tmp_path, monkeypatch, answer, fits, grade, topic):
    crop, cache, calls = tmp_path / "crop.png", {}, []
    Image.new("RGB", (60, 80), "red").save(crop)
    answering(monkeypatch, calls, **answer)
    got = pc.crop_look(crop, "Roman concrete", cache, tmp_path, line=LINE)
    assert (got["fits"], got["grade"], got["topic"]) == (fits, grade, topic)
    again = pc.crop_look(crop, "Roman concrete", cache, tmp_path, line=LINE)
    assert again == {**got, "cached": True} and len(calls) == 1 == pc._crop_looks(tmp_path)   # one look, one answer
    assert calls[0]["schema"] is beat_images.DetailVerdict and LINE in calls[0]["ask"]
    pc.crop_look(crop, "Roman concrete", cache, tmp_path, line="Another line.")
    assert len(calls) == 2                                       # it is judged under its own line


def test_an_answer_to_the_older_question_is_asked_for_anew(tmp_path, monkeypatch):
    from src.credits import sha256_file
    crop, calls = tmp_path / "crop.png", []
    Image.new("RGB", (60, 80), "red").save(crop)
    old = {beat_images.fit_key(sha256_file(crop), "crop-tier v1|Roman concrete"): {"fits": True}}
    answering(monkeypatch, calls, something_to_see=False)
    assert pc.crop_look(crop, "Roman concrete", old, tmp_path)["fits"] is False and len(calls) == 1


def test_the_look_asks_for_every_answer_in_the_one_call(monkeypatch, tmp_path):
    from src import free_llm
    crop, sent = tmp_path / "crop.png", []
    Image.new("RGB", (60, 80), "red").save(crop)
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(free_llm, "structured", lambda system, content, schema, **k: sent.append(schema) or schema(
        shows_subject=True, burned_in_text=False, intruder="none", reason="A wall of stone.",
        something_to_see=True, line="neutral", cut_off=False))
    got = pc.crop_look(crop, "The mortar", {}, tmp_path, line=LINE)
    assert not got["fits"] and got["grade"] == "" and sent == [beat_images.DetailVerdict]
    assert {"something_to_see", "line", "cut_off"} <= set(beat_images.DetailVerdict.model_json_schema()["required"])
    assert "something_to_see" not in beat_images.PictureVerdict.model_fields   # no other look answers more


def planned(tmp_path, monkeypatch, line_answer, seen="Shows the mortar."):
    """Beat 3's line no photo shows; every other photo shows its line; a detail answers `line_answer`."""
    pool = photos(tmp_path / "topic", 6, seen)
    lines = ["The opening.", "It heals.", "A bare line of nothing.", "It holds.", "It ends."]
    beats, _ = timed(lines, [4.0] * 5)
    beats[2]["visual"] = pc.KIND_OF_THING

    def look(p, q, **k):
        crop = pc.DETAIL_DIR in p.parts
        return {"checked": True, "shows": crop or str(q).strip() != lines[2], "burned_in_text": False, "reason": "r",
                "something_to_see": True, "intruder": "none", "line": line_answer if crop else (
                    "against" if str(q).strip() == lines[2] else "fits"), "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "picture_fit.json")   # each case its own answers
    return scene_planner.fit_to_lines(beats, pool[:5], pool, "The healing mortar", work_dir=tmp_path / "run")


def test_a_detail_showing_only_the_topic_is_refused_even_without_a_better_photo(tmp_path, monkeypatch):
    general = "Exterior view of the mortar works."
    out, report = planned(tmp_path / "a", monkeypatch, "neutral", general)
    assert not pc.is_detail_crop(out[2]) and [t["tier"] for t in report["tiers"]] == [pc.STAND_IN]
    assert report["stand_in"][0]["to"] == out[2].name and not list((tmp_path / "a").rglob("detail_crops/*/*.png"))
    out, report = planned(tmp_path / "b", monkeypatch, "fits", general)
    assert pc.is_detail_crop(out[2]) and "grade" not in report["tiers"][0]
    out, report = planned(tmp_path / "c", monkeypatch, "neutral")
    assert not pc.is_detail_crop(out[2]) and 3 not in report["fits"]
    assert all(r["answer"] == "no" for r in report["crop_check"] if r["beat"] == 3)


def test_a_marked_detail_gives_its_time_to_the_photos_beside_it_where_they_have_it(tmp_path, monkeypatch, db):
    from main import PipelineCoordinator
    monkeypatch.setattr("src.config.OUTPUT_DIR", tmp_path)
    answering(monkeypatch)
    for topic, shown, gone, length in (("toxic_rivers_first_emperor", [*RIVERS[:4], 8, *RIVERS[5:]], 5, 10),
                                       ("borobudur", [0, None, 8, 1, 2, None, 3, 4, 5, 6], 3, 10)):
        beats, scenes, durations, words = plan(tmp_path / topic, topic, shown)
        fit = {"fits": [b for b in range(2, len(beats) + 1) if b != gone and shown[b - 1] is not None], "stopped": "",
               "tiers": [{"beat": gone, "tier": pc.DETAIL_CROP, "to": scenes[gone - 1].name, "grade": pc.ALLOWED}],
               "unshown": [{"beat": gone, "line": beats[gone - 1]["text"], "picture": "x", "reason": "r",
                            "fallback": pc.DETAIL_CROP}]}

        def hold(grade, topic=topic, beats=beats, scenes=scenes, durations=durations, words=words, fit=fit):
            tiers = [{k: v for k, v in fit["tiers"][0].items() if grade or k != "grade"}]
            return PipelineCoordinator(db)._hold_short_pool(
                "r" + topic, {"id": "t", "title": "The place"}, beats, scenes, durations, {**fit, "tiers": tiers}, 9,
                settle={"pool": [], "judged": None, "line_beat": {}, "words": words})
        after, now, seconds, report, held, _where = hold(True)
        assert len(after) == length and scene_planner.reel_photo_coverage(now, seconds)["ok"]
        if topic == "borobudur":                                          # no time beside it: it stays
            assert now == scenes and not held.get("shared")
        else:
            assert scenes[gone - 1] not in now and held["shared"][0]["beat"] == gone and report["tiers"] == []
        assert hold(False)[1] == scenes                                   # a good one is never given up


# ------------------------------------------------------------------ nothing clear to see: noted first, never a new stop
def test_the_run_s_record_has_every_answer(tmp_path, monkeypatch):
    out, report = planned(tmp_path, monkeypatch, "neutral")
    row = next(r for r in report["crop_check"] if r["beat"] == 3)
    assert row["grade"] == "" and row["answer"] == "no" and set(row["look"]) == {
        "shows", "burned_in_text", "text_reason", "reason", "something_to_see", "line", "cut_off", "intruder"}
    assert row["look"]["intruder"] == "none"
    assert (row["look"]["line"], row["look"]["something_to_see"], row["look"]["cut_off"]) == ("neutral", True, False)


@pytest.mark.parametrize("mode, clear, shown", [("note", 1, "clear"), ("note", None, "dull"), ("refuse", None, "none")])
def test_a_detail_that_shows_little_stands_only_where_no_other_does(tmp_path, monkeypatch, mode, clear, shown):
    monkeypatch.setattr(pc, "DULL_DETAILS", mode)
    pool = photos(tmp_path / "topic", 5)
    asked, grades = [], {}

    def look(crop):
        asked.append(crop)
        see = clear is not None and len(asked) == clear + 1
        return {"fits": see, "grade": pc.GOOD if see else pc.DULL, "topic": True, "cached": False, "reason": "r"}
    got = scene_planner._cascade_fill(1, "a line", [pool[-1], pool[-1]], pool[:-1], [4.0, 4.0], {}, tmp_path / "run",
                                      "", only=(pc.DETAIL_CROP,), look=look, grades=grades)
    assert (got is None) == (shown == "none")
    assert list(grades.values()) == ([pc.DULL] if shown == "dull" else [])
    assert len(list((tmp_path / "run").rglob("*.png"))) == (0 if shown == "none" else 1)   # the others are removed
    assert pc.crop_sources(tmp_path / "run", pc.DULL) and not pc.refused_sources(tmp_path / "run")


@pytest.mark.parametrize("answer, stands", [({"something_to_see": False}, True), ({"line": "against"}, False),
                                            ({"shows": False}, False), ({"cut_off": True}, False),
                                            ({"burned_in_text": True}, False),
                                            ({"something_to_see": False, "cut_off": True}, False)])
@pytest.mark.parametrize("mode", ["note", "refuse"])
def test_before_a_plan_is_refused_one_that_shows_little_may_stand(tmp_path, monkeypatch, mode, answer, stands):
    """Borobudur's plan: beat 3 shows the opening again, no general view, no time beside it."""
    monkeypatch.setattr(pc, "DULL_DETAILS", mode)
    answering(monkeypatch, **answer)
    beats, scenes, durations, _words = plan(tmp_path, "borobudur", [0, None, 0, 1, 2, None, 3, 4, 5, 6])
    beats[2]["visual"] = pc.ABSTRACT
    fit = {"fits": [], "stopped": "", "tiers": [], "unshown": [{"beat": 3, "line": beats[2]["text"], "picture": "x",
                                                                 "reason": "r", "fallback": "held"}]}
    pool = [p for p in sorted(scenes[0].parent.glob("*.jpg"))]

    def settle(more=(), **k):
        return scene_planner.settle_repeats(beats, scenes, durations, {**fit, "tiers": [*more]}, pool, None,
                                            "The temple", work_dir=tmp_path / "run", **k)
    shown, report = settle()
    assert scene_planner.reel_photo_coverage(shown, durations)["ok"] is stands
    if stands:
        assert report["tiers"][0]["grade"] == pc.DULL
        assert "it shows little, look at it" in scene_planner.fit_note(report)
        assert settle(crops=False)[0] == scenes                              # first the photos beside it are asked
        again = settle([{"beat": 9, "tier": pc.DETAIL_CROP, "to": "other.png", "grade": pc.DULL}])[0]
        assert (again == scenes) is (mode == "refuse")                       # there: one a video


def test_a_refused_plan_keeps_the_answers_too(db, monkeypatch, tmp_path):
    from src.visual_engine import MissingAssetsError
    from tests import test_rc93_filler as filler
    monkeypatch.setattr(beat_images, "line_fit", lambda *a, **k: {"fits": False, "reason": "r", "cached": True})
    rows = [{"beat": 3, "crop": "x.png", "answer": "no", "grade": "", "look": {"line": "against"}}]
    real = scene_planner.settle_repeats

    def settled(*a, **k):
        shown, fit = real(*a, **k)
        fit["crop_check"] = rows
        return shown, fit
    monkeypatch.setattr(scene_planner, "settle_repeats", settled)
    _renders, payload, run, _searches = filler.loop(db, monkeypatch, tmp_path, [], placed=False)
    with pytest.raises(MissingAssetsError):
        run()
    assert payload["refused_crop_check"] == rows


@pytest.mark.parametrize("given, fits, grade, recorded", [
    ({}, False, "", ("missing", "missing", "missing")),
    ({"something_to_see": True, "line": "Against", "cut_off": False}, False, "", (True, "Against", False)),
    ({"something_to_see": True, "line": " FITS ", "cut_off": False}, True, pc.GOOD, (True, " FITS ", False)),
    ({"something_to_see": True, "line": "perhaps", "cut_off": False}, False, "", (True, "perhaps", False))])
def test_what_the_model_left_out_or_said_in_other_words(tmp_path, monkeypatch, given, fits, grade, recorded):
    from src import free_llm
    crop = tmp_path / "crop.png"
    Image.new("RGB", (60, 80), "red").save(crop)
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(free_llm, "structured", lambda system, content, schema, **k: schema(
        shows_subject=True, burned_in_text=False, intruder="none", reason="A wall of stone.", **given))
    got = pc.crop_look(crop, "The mortar", {}, tmp_path, line=LINE)
    assert (got["fits"], got["grade"]) == (fits, grade)
    assert tuple(got["look"][k] for k in ("something_to_see", "line", "cut_off")) == recorded
