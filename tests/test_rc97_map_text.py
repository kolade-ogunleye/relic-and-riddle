"""rc97 (2026-12-26): the lettering of an old map belongs to the map when the map is the subject.

A topic about maps that drew a land as an island has thirteen old maps; the picture screen would have set each aside
for its place names, its cartouche and its scale. A stamp, a shelf mark, a colour chart or a watermark is still text,
and so is a street sign or a map board in a photo of a palace. No model: the looks are stubs."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import beat_images, own_lettering, picture_coverage, scene_planner, video_qa
from src.beat_images import PictureVerdict
from src.photo_hygiene import picture_frame

MAPS = {"title": "The Northern Island: How Maps Made It", "sub_theme": "Old Map Riddle",
        "hook": "Why did mapmakers draw an island that is none?"}
PALACE = {"title": "The Winter Palace", "sub_theme": "Lost Rooms", "hook": "Who emptied its rooms?"}
MAP = {"file": "01_commons.jpg", "title": "File:Novissima tabula 1652.jpg",
       "description": "Map of the north with a large island", "license": "CC0", "source_url": "https://example.org/1",
       "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "reason": "A 17th-century engraved map."}}
NAMES = "Place names, a title cartouche and a scale bar are printed across the map."


# ------------------------------------------------------------------ what is whose
@pytest.mark.parametrize("said, kinds", [
    (own_lettering.about(MAPS), {"map"}), (own_lettering.about(PALACE), set()), ("A sea chart of the gulf", {"map"}),
    ("Carte de l'île", {"map"}), ("A terrestrial globe", {"map"}), ("Fol. 4 of the codex", {"page"}),
    ("A silver coin of the king", {"coin"}), ("Ground plan of the abbey", {"plan"}), ("A bar chart", set()),
    ("The mapped area", set()), ("A carved letter", set()), ("How historians plan a dig", set())])
def test_the_kinds_of_object_with_lettering_of_their_own(said, kinds):
    assert own_lettering.kinds(said) == kinds


def test_the_object_must_be_the_subject_as_well_as_the_picture():
    board = {"title": "File:Palace gate.jpg", "description": "The gate with a map board for visitors"}
    assert own_lettering.own(MAP, own_lettering.about(MAPS)) == "an old map, chart or globe"
    assert own_lettering.own(MAP, own_lettering.about(PALACE)) == "" == own_lettering.own(board, PALACE["title"])
    assert own_lettering.own({"title": "File:Harbour.jpg"}, own_lettering.about(MAPS)) == ""
    assert own_lettering.own(MAP, "In 1652 a map showed it as an island.")              # what the line speaks of


@pytest.mark.parametrize("said, own", [
    (NAMES, True), ("Handwritten text on the manuscript page.", True), ("The coin's legend runs round its edge.", True),
    ("A library stamp in the lower right corner.", False), ("Place names and a library stamp.", False),
    ("A shelf mark in pencil at the top.", False), ("A colour chart beside the map.", False),
    ("A watermark of the web site across the map.", False), ("A grey-scale ruler along the bottom.", False),
    ("", False)])
def test_what_was_added_later_is_never_the_objects_own(said, own):
    assert own_lettering.only_own(said) is own


def test_the_question_says_the_rule_in_general_words():
    text = beat_images.PICTURE_SYSTEM
    for words in ("carved on a monument", "manuscript", "place names", "cartouche", "sea chart, globe",
                  "legend of a coin",
                  "library or collection stamp", "shelf mark", "colour chart", "watermark", "street sign",
                  "what was searched for or what the line speaks of"):
        assert words in text


# ------------------------------------------------------------------ the look
def answers(monkeypatch, *verdicts):
    """The light model behind picture_look; the questions put are kept."""
    from src import free_llm
    asked, left = [], list(verdicts)

    def structured(system, content, schema, **k):
        asked.append(content[0]["text"])
        return left.pop(0)
    monkeypatch.setattr(beat_images.config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(free_llm, "claude_engine", lambda: False)
    monkeypatch.setattr(free_llm, "structured", structured)
    return asked


def verdict(text=False, why="", edge="none", box=(), shows=True):
    return PictureVerdict(shows_subject=shows, burned_in_text=text, reason="An old engraved map.", text_reason=why,
                          text_edge=edge, text_box=list(box), edge_object="", object_edge="none", object_box=[])


def saved(folder: Path, record=None, name="01_commons.jpg", seed=0) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pixels = np.random.default_rng(seed).integers(0, 255, (1600, 2000, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(folder / name, "JPEG")
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": [{**(record or MAP), "file": name}]}),
                                         encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return folder / name


def test_an_answer_in_the_questions_own_words_about_the_maps_lettering_stands(tmp_path, monkeypatch):
    said = "The place names, title, cartouche, legend and scale of an old map, sea chart."
    asked = answers(monkeypatch, verdict(True, said, "inside"))
    look = beat_images.picture_look(saved(tmp_path / "t"), "maps", own="an old map, chart or globe")
    assert look["burned_in_text"] is False and "invalid" not in look and len(asked) == 1


def test_an_answer_that_names_only_the_maps_own_lettering_finds_no_text(tmp_path, monkeypatch):
    photo = saved(tmp_path / "t")
    asked = answers(monkeypatch, verdict(True, NAMES), verdict(True, "A library stamp at the edge.", "right",
                                                               [800, 900, 900, 990]), verdict(True, NAMES, "inside"))
    look = beat_images.picture_look(photo, "maps", own="an old map, chart or globe")
    assert look["burned_in_text"] is False and look["own_text"] == NAMES and "invalid" not in look     # not asked again
    assert "an old map, chart or globe" in asked[0] and len(asked) == 1
    stamp = beat_images.picture_look(photo, "maps", own="an old map, chart or globe")
    assert stamp["burned_in_text"] is True and stamp["text_edge"] == "right" and "own_text" not in stamp
    other = beat_images.picture_look(photo, "The Winter Palace")
    assert other["burned_in_text"] is True and "its own lettering" not in asked[2]


# ------------------------------------------------------------------ the topic's own photos
def screen(monkeypatch, text, why, edge="inside", box=(100, 100, 900, 900)):
    seen = []

    def look(path, query, size=512, ask=None, own="", **_k):
        seen.append((Path(path).name, own))
        return {"checked": True, "shows": True, "burned_in_text": text, "reason": "the map", "text_reason": why,
                "intruder": "none", "line": "fits" if own else "against", "cut_off": False, "something_to_see": True,
                "text_edge": edge if text else "none", "text_box": list(box) if text else []}
    monkeypatch.setattr(beat_images.config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "picture_look", look)
    return seen


def kept_before(photo, **more):
    from src.credits import sha256_file
    (photo.parent / beat_images.TEXT_SCREEN_FILE).write_text(json.dumps({sha256_file(photo): {
        "text": True, "reason": NAMES, "edge": "inside", "box": [100, 100, 900, 900],
        "screen": beat_images.TEXT_SCREEN_VERSION, "answer_check": beat_images.ANSWER_CHECK, **more}}),
        encoding="utf-8")


def test_a_map_set_aside_under_the_older_rule_is_asked_again_once_and_kept(tmp_path, monkeypatch):
    photo = saved(tmp_path / "t")
    kept_before(photo)
    seen = screen(monkeypatch, False, "")
    for _ in range(2):
        assert beat_images.without_burned_in_text([photo], MAPS["title"], 0, about=own_lettering.about(MAPS)) == [photo]
    assert seen == [("01_commons.jpg", "an old map, chart or globe")]


def test_the_older_verdict_stands_for_every_other_picture_and_topic(tmp_path, monkeypatch):
    photo = saved(tmp_path / "t")
    kept_before(photo)
    seen = screen(monkeypatch, False, "")
    assert beat_images.without_burned_in_text([photo], PALACE["title"], 0, about=own_lettering.about(PALACE)) == []
    street = saved(tmp_path / "s", {**MAP, "title": "File:Street.jpg", "description": "A street sign by the palace",
                                    "vision_review": {"reason": "A street."}})
    kept_before(street)
    assert beat_images.without_burned_in_text([street], MAPS["title"], 0, about=own_lettering.about(MAPS)) == []
    assert seen == []


def test_a_stamp_found_under_the_new_rule_is_kept_and_not_asked_about_again(tmp_path, monkeypatch):
    photo = saved(tmp_path / "t")
    seen = screen(monkeypatch, True, "A library stamp in the middle.")
    for _ in range(2):
        assert beat_images.without_burned_in_text([photo], MAPS["title"], 0, about=own_lettering.about(MAPS)) == []
    assert len(seen) == 1


def test_a_maps_title_along_its_edge_is_no_providers_caption_strip(tmp_path, monkeypatch):
    photo, cut = saved(tmp_path / "t"), []
    screen(monkeypatch, False, "")
    monkeypatch.setattr(beat_images, "without_caption_strips", lambda photos: cut.extend(photos) or list(photos))
    beat_images.without_burned_in_text([photo], MAPS["title"], 0, about=own_lettering.about(MAPS))
    assert cut == []
    beat_images.without_burned_in_text([photo], PALACE["title"], 0)
    assert cut == [photo]


def test_a_picture_searched_for_as_a_map_is_asked_about_as_one(tmp_path, monkeypatch):
    photo = saved(tmp_path / "t")
    seen = screen(monkeypatch, False, "")
    found, hall = {"title": "File:Map of the northern island.jpg"}, {"title": "File:Town hall.jpg"}
    beat_images.screened_picture(photo, "engraved map of the northern island 1652", found)
    beat_images.screened_picture(photo, "engraved map of the northern island 1652", hall)
    beat_images.screened_picture(photo, "engraved map of the northern island 1652")
    beat_images.screened_picture(photo, "winter palace gate", found)
    assert [own for _name, own in seen] == ["an old map, chart or globe", "", "", ""]


def test_the_run_tells_the_screen_what_the_topic_is_about():
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert source.count("without_burned_in_text(") == source.count("about=own_lettering.about(topic)") == 4


# ------------------------------------------------------------------ crops of a map, a stand-in
def test_a_detail_of_the_map_keeps_its_names_and_an_older_refusal_is_not_read(tmp_path, monkeypatch):
    photo = saved(tmp_path / "t")
    subject, cache = MAPS["title"], {}
    old = beat_images.fit_key(beat_images_digest(photo), picture_coverage.CROP_QUESTION_KEY + subject)
    cache[old] = {"fits": False, "reason": NAMES}
    seen = screen(monkeypatch, False, "")
    assert picture_coverage.crop_look(photo, subject, cache, tmp_path / "run")["fits"] is True
    assert seen == [("01_commons.jpg", "an old map, chart or globe")]
    assert picture_coverage.crop_look(photo, subject, cache, tmp_path / "run")["cached"] is True
    palace = {beat_images.fit_key(beat_images_digest(photo), picture_coverage.CROP_QUESTION_KEY + PALACE["title"]): {
        "fits": False, "reason": NAMES}}
    assert picture_coverage.crop_look(photo, PALACE["title"], palace, tmp_path / "run")["fits"] is False
    assert seen[-1] == (photo.name, "")  # a separate, fresh decision about this map as a palace picture


def beat_images_digest(path):
    from src.credits import sha256_file
    return sha256_file(path)


@pytest.mark.parametrize("subject, more, stands", [
    (MAPS["title"], "", True), (PALACE["title"], "", False), (MAPS["title"], " with a library stamp", False)])
def test_a_map_stands_in_with_its_labels_only_where_maps_are_the_subject(tmp_path, subject, more, stands):
    record = {**MAP, "title": "File:Map of the northern island.jpg",
              "description": f"Map of the whole north, general view, with labels{more}",
              "vision_review": {**MAP["vision_review"], "reason": "Wide view of the whole map.", "shot_class": "wide"}}
    photo = saved(tmp_path / "t", record)
    hero = saved(tmp_path / "h", {**MAP, "title": "File:Hero.jpg"}, "09_commons.jpg", 1)
    why: dict = {}
    got = scene_planner._stand_in(1, "Nobody knew why.", [hero, hero], [photo], [], picture_coverage.ABSTRACT, None,
                                  subject, why=why)
    assert (got == photo) is stands and (stands or why.get("text", 0) + why.get("names", 0) == 1)


# ------------------------------------------------------------------ the frame finder
def old_map(line=0):
    """A map on pale paper: coasts all over it, a dark framed cartouche in one corner."""
    im = Image.new("RGB", (2400, 1800), (232, 224, 204))
    draw, rng = ImageDraw.Draw(im), np.random.default_rng(3)
    for _ in range(14):
        x, y = rng.integers(150, 2200), rng.integers(150, 1600)
        points = [(int(x + rng.integers(-220, 220)), int(y + rng.integers(-160, 160))) for _ in range(9)]
        draw.line(points, fill=(70, 60, 45), width=7)
    for _ in range(70):
        x, y = rng.integers(60, 2250), rng.integers(60, 1720)
        draw.rectangle((x, y, x + 60, y + 9), fill=(60, 50, 40))
    pixels = rng.integers(40, 150, (620, 860, 1), dtype=np.uint8).repeat(3, axis=2)
    im.paste(Image.fromarray(pixels), (1400, 1050))
    if line:
        draw.rectangle((60, 60, 2340, 1740), outline=(60, 50, 40), width=line)
    return im


def test_a_map_is_never_cut_to_its_cartouche():
    bare = Image.new("RGB", (2400, 1800), (232, 224, 204))
    bare.paste(old_map().crop((1400, 1050, 2260, 1670)), (1400, 1050))
    assert picture_frame(bare) is not None                               # alone on its sheet it is a picture
    assert picture_frame(old_map()) is None
    whole = picture_frame(old_map(line=10))
    assert whole is None or (whole[2] - whole[0]) * (whole[3] - whole[1]) > 0.8 * 2400 * 1800


# ------------------------------------------------------------------ the finished video's check
def report(*issues):
    from src.models import QAIssue, QAReport
    return QAReport(summary="", issues=[QAIssue(beat=1, severity="major", issue=text) for text in issues])


ABOUT = "Old maps drew it as an island. Mapmakers copied each other."


def test_the_check_is_told_whose_lettering_it_is(tmp_path):
    photo = saved(tmp_path / "t")
    plain = {"text": "Nobody knew why."}
    assert "its own lettering belongs to it" in video_qa.beat_prompt(1, plain, [photo], None, own_lettering.about(MAPS))
    assert "its own lettering belongs to it" in video_qa.beat_prompt(1, {"text": "The old map says so."}, [photo])
    assert "its own lettering" not in video_qa.beat_prompt(1, plain, [photo]) + video_qa.beat_prompt(
        1, {"text": "The blast was heard around the globe."}, [photo])
    assert "cartouche" in video_qa.SYSTEM and "library stamp" in video_qa.SYSTEM
    clip = tmp_path / "graphic_map.mp4"
    assert video_qa.own_object(clip, ABOUT) == "" == video_qa.own_object(None, ABOUT)


def test_no_finding_about_a_map_is_ever_dropped(tmp_path, monkeypatch):
    """The release gate hears everything the judge says: "a map of a different region" is worded like "its names"."""
    photo, said = saved(tmp_path / "t"), ["The map shows names of a different region.",
                                          "The image contains printed text: place names and a cartouche.",
                                          "The map contains labels generated with garbled letters."]
    monkeypatch.setattr(video_qa.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(video_qa, "claude_available", lambda: True)
    monkeypatch.setattr(video_qa, "extract_frames", lambda *a: [photo])
    monkeypatch.setattr(video_qa, "structured_call", lambda *a, **k: report(*said))
    monkeypatch.setattr(video_qa, "image_block", lambda *a, **k: {"type": "image"})
    got = video_qa.review_render(tmp_path / "m.mp4", [{"start": 0, "end": 3, "text": "The old map."}], photo, tmp_path,
                                 [photo], None, own_lettering.about(MAPS))
    assert got is not None and [i.issue for i in got.issues] == said


@pytest.mark.parametrize("said", [
    "Alamy overlay across the map", "Repeated 'shutterstock' over the place names",
    "Google Maps labels and interface buttons", "Map data attribution and place names", "A 'You are here' label",
    "A source caption below the map", "The photographer's signature beside the title", "An exhibition number label",
    "Subtitles over the map's title"])
def test_what_was_laid_over_a_map_is_not_its_own(said):
    assert not own_lettering.only_own(said)


def test_a_record_that_names_nothing_is_no_such_object():
    assert own_lettering.own(None, MAPS["title"]) == "" == own_lettering.own({"vision_review": None}, MAPS["title"])
    assert own_lettering.told("") == ""
