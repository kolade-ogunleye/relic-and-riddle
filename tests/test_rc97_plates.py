"""rc97: a photo set aside for the lines printed on its sheet is cut to the picture itself.

Two engravings of the Description de l'Égypte, the best pictures of their subject, were set aside for the title above
and the caption below them: no one band along one edge holds both. The picture's own frame inside the paper is found,
nothing of the picture is cut, and the copy is used only when a second look finds no text left. No model: the looks are
stubs; the sheets are drawn."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import beat_images, commons, photo_hygiene
from src.lineage import sidecar
from src.photo_hygiene import picture_frame

PAPER, PLATE = (232, 226, 214), (320, 260, 2080, 1540)       # the sheet's tone; the picture on it


@pytest.fixture(autouse=True)
def crop_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", tmp_path / "text_crop")


def scene(size, sky=(178, 172, 160), seed=0) -> Image.Image:
    """An engraving: an even sky over hatched ground, a dark head standing in it."""
    w, h = size
    pixels = np.random.default_rng(seed).integers(20, 190, (h, w, 1), dtype=np.uint8).repeat(3, axis=2)
    pixels[: h // 2] = sky
    im = Image.fromarray(pixels)
    ImageDraw.Draw(im).ellipse((w * 0.4, h * 0.15, w * 0.6, h * 0.75), fill=(60, 55, 50))
    return im


def words(draw, x0, x1, y, height=26):
    for x in range(x0, x1, 40):
        draw.rectangle((x, y, x + 24, y + height), fill=(40, 36, 30))


def sheet(size=(2400, 1800), plate=PLATE, sky=(178, 172, 160), line=0, paper=PAPER) -> Image.Image:
    im = Image.new("RGB", size, paper)
    im.paste(scene((plate[2] - plate[0], plate[3] - plate[1]), sky), plate[:2])
    draw = ImageDraw.Draw(im)
    if line:
        draw.rectangle(plate, outline=(50, 45, 40), width=line)
    words(draw, 900, 1500, 120)                                       # the title, the plate number, the caption
    words(draw, 2150, 2300, 120)
    words(draw, 800, 1600, plate[3] + 90)
    return im


def near(found, plate=PLATE, most=40):
    """The frame lies within the picture and at most `most` pixels inside its edges."""
    return found is not None and all(0 <= d <= most for d in (
        found[0] - plate[0], found[1] - plate[1], plate[2] - found[2], plate[3] - found[3]))


# ------------------------------------------------------------------ the frame
def test_the_picture_is_found_whole_between_its_title_and_its_caption():
    assert near(picture_frame(sheet()))


def test_a_sky_as_pale_as_the_sheet_lies_within_its_drawn_frame():
    assert near(picture_frame(sheet(sky=PAPER, line=8)))


def test_a_sheet_on_a_scanners_backing_with_a_colour_chart_is_looked_through():
    scan = Image.new("RGB", (2900, 2500), (128, 128, 128))
    scan.paste(sheet(), (250, 120))
    draw = ImageDraw.Draw(scan)
    for i in range(20):
        draw.rectangle((500 + 80 * i, 2150, 580 + 80 * i, 2320), fill=(12 * i,) * 3)
    assert near(picture_frame(scan), tuple(v + d for v, d in zip(PLATE, (250, 120, 250, 120), strict=True)), 60)


def test_a_book_with_a_fold_through_the_plate():
    book = sheet()
    ImageDraw.Draw(book).rectangle((1190, 0, 1206, 1800), fill=(70, 55, 40))
    assert near(picture_frame(book))


def test_a_slightly_turned_plate_keeps_no_sliver_of_the_sheet():
    turned = sheet().rotate(0.4, Image.BICUBIC, fillcolor=PAPER)
    found = picture_frame(turned)
    assert near(found, most=70)
    edge = np.asarray(turned.convert("L").crop((found[0], found[3] - 6, found[2], found[3])), dtype=int)
    assert (abs(edge - 226) < 8).mean() < 0.1


def two_pictures():
    im = Image.new("RGB", (2400, 1800), PAPER)
    im.paste(scene((900, 1100)), (200, 300))
    im.paste(scene((900, 1100), seed=1), (1300, 300))
    return im


def text_page():
    im = Image.new("RGB", (1800, 2400), PAPER)
    for y in range(200, 2200, 60):
        words(ImageDraw.Draw(im), 200, 1600, y)
    return im


def bare_drawing():
    im = Image.new("RGB", (2400, 1800), (250, 250, 250))
    ImageDraw.Draw(im).ellipse((500, 200, 1900, 1400), fill=(90, 80, 70))
    words(ImageDraw.Draw(im), 700, 1700, 1600)
    return im


def photo_with_sky():
    im = scene((2400, 1800), sky=(215, 225, 235))
    ImageDraw.Draw(im).rectangle((900, 300, 1500, 850), fill=(120, 100, 80))
    return im


@pytest.mark.parametrize("made", [two_pictures, text_page, bare_drawing, photo_with_sky,
                                  lambda: Image.new("RGB", (2400, 1800), PAPER),
                                  lambda: sheet((600, 450), (80, 65, 520, 385))])
def test_what_is_no_single_picture_on_a_sheet_has_no_frame(made):
    """Two pictures, a page of text, a drawing with no edge (its caption stays in one band), an ordinary photo, a blank
    sheet, a scan too small to judge."""
    assert picture_frame(made()) is None


# ------------------------------------------------------------------ the crop and the second look
INSIDE = {"text": True, "reason": "Titles in the top and bottom margins.", "edge": "inside", "box": [28, 17, 951, 977]}
CLEAR = {"text": False, "reason": "the monument", "edge": "none", "box": [], "shows": True}


def saved(tmp_path, im=None, name="09_commons.jpg") -> Path:
    path = tmp_path / "topic" / name
    path.parent.mkdir(exist_ok=True)
    (im or sheet()).save(path, "JPEG", quality=95)
    return path


def test_the_copy_is_used_when_a_second_look_finds_no_text_and_keeps_its_source(tmp_path):
    photo, looked = saved(tmp_path), []
    use, verdict, why = beat_images.clear_edges(photo, INSIDE, lambda p: looked.append(p) or CLEAR)
    assert looked == [use] and verdict == CLEAR and why == "" and use.name == "09_commons.png"
    with Image.open(use) as im:
        assert im.size[0] >= 1690 and im.size[1] >= 1210
    record = json.loads(sidecar(use).read_text(encoding="utf-8"))
    assert record["operation"] == beat_images.PLATE_FRAME_CROP and Path(record["sources"][0]["path"]).name == photo.name
    assert near(record["settings"]["pixels"])
    again, _, _ = beat_images.clear_edges(photo, INSIDE, lambda p: CLEAR)
    assert again == use                                                      # the same copy, not a second one


@pytest.mark.parametrize("second", [None, {**INSIDE, "reason": "words on the stone"}])
def test_text_left_in_the_picture_or_nobody_looking_leaves_it_set_aside(tmp_path, second):
    use, verdict, why = beat_images.clear_edges(saved(tmp_path), INSIDE, lambda p: second)
    assert use is None and verdict == INSIDE and why == "burned-in text: Titles in the top and bottom margins."


def test_a_foreign_object_along_the_picture_s_edge_is_still_cleared_from_the_copy(tmp_path):
    answers = [{**CLEAR, "object": "a finger", "object_edge": "left", "object_box": [0, 0, 1000, 50]}, CLEAR]
    use, verdict, _ = beat_images.clear_edges(saved(tmp_path), INSIDE, lambda p: answers.pop(0))
    assert verdict == CLEAR and answers == []
    record = json.loads(sidecar(use).read_text(encoding="utf-8"))
    assert record["operation"] == beat_images.EDGE_OBJECT_CROP


def test_the_resolution_a_photo_needs_still_holds(tmp_path):
    small = sheet().resize((1600, 1200))                                    # 1.9 MP, its picture about 1.0
    assert small.width * small.height >= commons.MIN_PIXELS and picture_frame(small) is not None
    looked = []
    assert beat_images.clear_edges(saved(tmp_path, small), INSIDE, lambda p: looked.append(p) or CLEAR)[0] is None
    assert looked == []


def test_a_band_along_one_edge_is_cut_as_before_and_no_frame_is_looked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(photo_hygiene, "picture_frame", lambda im: pytest.fail("not asked"))
    band = {"text": True, "reason": "a caption", "edge": "bottom", "box": [900, 300, 950, 700]}
    use, _, _ = beat_images.clear_edges(saved(tmp_path), band, lambda p: CLEAR)
    assert json.loads(sidecar(use).read_text(encoding="utf-8"))["operation"] == "text_crop"


def test_the_pool_keeps_a_plate_it_set_aside_before_without_a_new_first_look(tmp_path, monkeypatch):
    """The verdict cached by an earlier version is read; only the copy is looked at."""
    from src.credits import sha256_file
    photo = saved(tmp_path)
    (photo.parent / beat_images.TEXT_SCREEN_FILE).write_text(json.dumps({sha256_file(photo): {
        **INSIDE, "screen": beat_images.TEXT_SCREEN_VERSION, "answer_check": beat_images.ANSWER_CHECK}}),
        encoding="utf-8")
    looked = []

    def look(path, query, size=512, ask=None, **_k):
        looked.append(Path(path).suffix)
        return {"checked": True, "shows": True, "burned_in_text": False, "reason": "the monument"}
    monkeypatch.setattr(beat_images.config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "picture_look", look)
    [kept] = beat_images.without_burned_in_text([photo], "The monument", 0)
    assert looked == [".png"] and kept.parent.parent == beat_images.TEXT_CROP_DIR
    assert beat_images.without_burned_in_text([photo], "The monument", 0) == [kept] and looked == [".png"]
    assert not beat_images.intrusion_noted(kept)


def test_a_chart_noted_on_the_sheet_does_not_follow_the_picture(tmp_path):
    from src.credits import sha256_file
    photo = saved(tmp_path)
    copy = beat_images.crop_to_frame(photo)
    (photo.parent / beat_images.TEXT_SCREEN_FILE).write_text(json.dumps({sha256_file(photo): {
        "text": True, "object": "calibration scale bar"}}), encoding="utf-8")
    assert beat_images.intrusion_noted(photo) and not beat_images.intrusion_noted(copy)


# ------------------------------------------------------------------ review: the crop must still show the subject
@pytest.mark.parametrize("says", [{"shows": False}, {}])
def test_a_frame_that_no_longer_shows_the_subject_or_is_not_said_to_is_not_used(tmp_path, says):
    """A doorway or a window in an even wall, one painting of a gallery: framed like a plate, but not the subject."""
    seen = {k: v for k, v in CLEAR.items() if k != "shows"} | says
    use, verdict, why = beat_images.clear_edges(saved(tmp_path), INSIDE, lambda p: seen)
    assert use is None and verdict == INSIDE and why.startswith("burned-in text: ")


def test_the_pool_keeps_whether_the_copy_shows_the_subject_and_asks_again_when_that_is_missing(tmp_path, monkeypatch):
    from src.credits import sha256_file
    photo, looked = saved(tmp_path), []
    cache = photo.parent / beat_images.TEXT_SCREEN_FILE
    stamp = {"screen": beat_images.TEXT_SCREEN_VERSION, "answer_check": beat_images.ANSWER_CHECK}
    copy = beat_images.crop_to_frame(photo)
    cache.write_text(json.dumps({sha256_file(photo): {**INSIDE, **stamp}, sha256_file(copy): {
        "text": False, "reason": "a doorway", "edge": "none", "box": [], **stamp}}), encoding="utf-8")

    def look(path, query, size=512, ask=None, **_k):
        looked.append(Path(path).name)
        return {"checked": True, "shows": False, "burned_in_text": False, "reason": "a bare doorway"}
    monkeypatch.setattr(beat_images.config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "picture_look", look)
    for _ in range(2):
        assert beat_images.without_burned_in_text([photo], "The inscription", 0) == []
    assert looked == [copy.name]                                             # asked once; its answer is kept
    assert json.loads(cache.read_text(encoding="utf-8"))[sha256_file(copy)]["shows"] is False


# ------------------------------------------------------------------ review: a fold, a title at the plate line
def folded(at=1190):
    book = sheet()
    ImageDraw.Draw(book).rectangle((at, 0, at + 16, 1800), fill=(20, 15, 10))
    return book


def test_a_fold_through_the_picture_leaves_one_side_of_it():
    area = picture_frame(folded(1300))
    larger, smaller = photo_hygiene.fold_sides(folded(1300), area)
    assert larger[0] == area[0] and larger[2] < 1300 and smaller[0] > 1316 and smaller[2] == area[2]
    assert photo_hygiene.fold_sides(sheet(), picture_frame(sheet())) == [picture_frame(sheet())]
    turned = folded(1300).transpose(Image.ROTATE_90)
    assert len(photo_hygiene.fold_sides(turned, picture_frame(turned))) == 2


def test_the_side_of_the_fold_that_shows_the_subject_is_used(tmp_path):
    big = folded(1300).resize((4800, 3600))
    photo, answers = saved(tmp_path, big), [{**CLEAR, "shows": False}, CLEAR]
    use, _, _ = beat_images.clear_edges(photo, INSIDE, lambda p: answers.pop(0))
    pixels = json.loads(sidecar(use).read_text(encoding="utf-8"))["settings"]["pixels"]
    assert answers == [] and pixels[0] > 2630                                # the smaller, right-hand side


def title_at_the_line(gap):
    im = sheet(line=6)
    draw = ImageDraw.Draw(im)
    x0, y0, x1, _ = PLATE
    draw.rectangle((x0 + 6, y0 + 6, x1 - 6, y0 + 60), fill=(200, 194, 182))
    words(draw, x0 + 60, x1 - 60, y0 + gap, 24)
    return im


def test_no_edge_runs_through_a_line_of_letters():
    """The title stands just inside the plate line, where the edge would be cut: it goes back to the line, whole."""
    found = picture_frame(title_at_the_line(8))
    assert found is None or found[1] <= PLATE[1] + 8


# ------------------------------------------------------------------ review: a drawing that opens the video
def opening(tmp_path, monkeypatch, shows, depictions, scenes=(0, 1, 2), **more):
    from src import config, image_gen, picture_coverage, scene_planner
    from tests.test_stab_standin import make_set
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    monkeypatch.setattr(image_gen, "find_references", lambda *a, **k: ([], "none"))
    monkeypatch.setattr(picture_coverage, "locate_feature", lambda *a, **k: None)
    pool = make_set(tmp_path / "topic", [(f"Monument {i}.jpg", "Shows the monument.", "yes", True)
                                         for i in range(len(depictions))])
    record = json.loads((tmp_path / "topic" / "credits.json").read_text(encoding="utf-8"))
    for image, depiction in zip(record["images"], depictions, strict=True):
        image["vision_review"]["depiction"] = depiction
    (tmp_path / "topic" / "credits.json").write_text(json.dumps(record), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    lines, asked = ["How did it break?", "It stands by the river.", "It is still there."], []

    def look(path, query, size=512, ask=None, **_k):
        asked.append((int(Path(path).name[:2]) - 1, lines.index(query.strip())))
        ok = asked[-1][1] > 0 or asked[-1][0] in shows
        return {"checked": True, "shows": ok, "burned_in_text": False, "reason": "it" if ok else "the nose is whole",
                "intruder": "none", "line": "fits" if ok else "against"}
    monkeypatch.setattr(beat_images, "picture_look", look)
    beats = [{"start": 4.0 * i, "end": 4.0 * (i + 1), "text": t} for i, t in enumerate(lines)]
    out, fit = scene_planner.fit_to_lines(beats, [pool[i] for i in scenes], pool, "The monument",
                                          work_dir=tmp_path / "run", **more)
    return [pool.index(p) for p in out], fit, asked


def test_a_drawing_its_first_line_does_not_fit_gives_the_opening_to_a_photograph(tmp_path, monkeypatch):
    order, fit, asked = opening(tmp_path, monkeypatch, {4}, ["drawing", "original", "original", "original", "original"])
    assert order == [4, 1, 2] and asked[0] == (0, 0)                          # the unused photograph that shows it
    assert [r for r in fit["swapped"] if r.get("opening")] == [{"beat": 1, "from": "01_commons.jpg",
                                                                "to": "05_commons.jpg", "opening": True}]
    order, failed, _ = opening(tmp_path / "none", monkeypatch, set(), ["drawing", "original", "original", "original"])
    assert order == [0, 1, 2] and 1 not in failed["fits"]      # no unverified substitute
    order, failed, _ = opening(tmp_path / "later", monkeypatch, set(), ["drawing", "original", "original"])
    assert order == [0, 1, 2] and 1 not in failed["fits"]      # never steal a later beat's photo


def test_a_fitting_drawing_a_photograph_and_a_storyboard_s_opening_stay(tmp_path, monkeypatch):
    order, _, _ = opening(tmp_path / "fits", monkeypatch, {0}, ["drawing", "original", "original", "original"])
    assert order[0] == 0
    order, failed, asked = opening(tmp_path / "photo", monkeypatch, set(), ["original"] * 4)
    assert order[0] == 0 and asked[0] == (0, 0) and 1 not in failed["fits"]
    order, failed, asked = opening(tmp_path / "board", monkeypatch, set(), ["drawing", *["original"] * 3],
                                   storyboard=True)
    assert order[0] == 0 and [p for p, beat in asked if beat == 0] == [0] and 1 not in failed["fits"]
    order, _, _ = opening(tmp_path / "drawn", monkeypatch, set(), ["drawing"] * 4)
    assert order[0] == 0                                                       # nothing else to open with
