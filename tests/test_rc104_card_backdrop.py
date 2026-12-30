"""rc104: a number card stands on a picture of what it measures, or on its plain ground.

Production (two Reels of one topic, one of another): "13 FEET, height of one bronze tree" stood on a bronze head, and
a card stood on the photo another beat showed. The card's ground was the run's one hero photo. It is now the photo the
check before the voice said shows the card's own sentence, when no other beat shows it; else the plain ground."""
import json
from pathlib import Path

import pytest
from omission_ledger import omission_ledger
from PIL import Image

from src import graphic_timing as gt
from src import graphics, scene_planner
from src.lineage import sidecar
from src.prevoice_lines import RECORD_FILE

pytestmark = pytest.mark.usefixtures(omission_ledger.__name__)      # the ledger round each test, as make_all opens it

TREE = "One bronze tree from this site stands about 13 feet, or 396 centimetres, tall."
FACES = "The bronze faces have exaggerated, almond-shaped eyes."
STONE = "By one estimate, the stone is 137 feet long."
CARD_BEAT = "stands about 13 feet, or 396 centimetres,"


def said(text, start=0.0, step=0.4):
    return [{"word": w, "start": round(start + k * step, 3), "dur": step * 0.8} for k, w in enumerate(text.split())]


def photo(folder: Path, name: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (48, 64), (90, 80, 70)).save(path)
    return path


def record(run: Path, verdicts: list[dict]) -> None:
    """The pre-voice record of a run: photo 1 a head, photo 2 the tree, photo 3 another head."""
    run.mkdir(parents=True, exist_ok=True)
    (run / RECORD_FILE).write_text(json.dumps({
        "photos": [{"file": "01_head.jpg", "text": "a bronze head"}, {"file": "02_tree.jpg", "text": "the bronze tree"},
                   {"file": "03_head.jpg", "text": "another bronze head"}],
        "verdicts": verdicts}), encoding="utf-8")


SHOWN = [{"sentence": TREE, "kind": "shown", "photo": 2}, {"sentence": FACES, "kind": "shown", "photo": 3},
         {"sentence": STONE, "kind": "abstract", "photo": None}]


# ------------------------------------------------------------------ which photo a card may stand on
def test_the_card_stands_on_the_photo_of_its_own_sentence(tmp_path):
    record(tmp_path / "run", SHOWN)
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.jpg", "03_head.jpg")]
    on_beats = [pool[0], tmp_path / "graphic_map.mp4", pool[2]]
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, on_beats) == pool[1]


def test_a_prepared_copy_of_that_photo_is_the_same_picture(tmp_path):
    record(tmp_path / "run", SHOWN)
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.png", "03_head.png")]
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, [pool[0]]) == pool[1]


def test_a_photo_another_beat_shows_is_not_shown_again_under_the_card(tmp_path):
    record(tmp_path / "run", SHOWN)
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.jpg", "03_head.jpg")]
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, [pool[0], pool[1]]) is None
    crop = photo(tmp_path / "crops", "02_tree.png")          # the same picture as another copy on a beat
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, [pool[0], crop]) is None


@pytest.mark.parametrize(("beat", "why"), [
    ("By one estimate, the stone is 137 feet", "the check named no photo for its sentence"),
    ("tall. The bronze faces have", "its words lie in two sentences"),
    ("nothing the script says", "its words are in no sentence"),
    ("", "no words"),
])
def test_without_a_photo_of_its_own_sentence_the_card_keeps_its_plain_ground(tmp_path, beat, why):
    record(tmp_path / "run", SHOWN)
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.jpg", "03_head.jpg")]
    assert scene_planner.card_ground(tmp_path / "run", beat, pool, []) is None, why


def test_a_photo_named_without_a_shown_verdict_or_out_of_the_pool_is_not_used(tmp_path):
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.jpg")]
    record(tmp_path / "loose", [{"sentence": TREE, "kind": "abstract", "photo": 2}])
    assert scene_planner.card_ground(tmp_path / "loose", CARD_BEAT, pool, []) is None
    record(tmp_path / "run", SHOWN)
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool[:1], []) is None      # screened out of the pool
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, [tmp_path / "02_tree.mp4"], []) is None
    assert scene_planner.card_ground(tmp_path / "none", CARD_BEAT, pool, []) is None        # no record
    assert scene_planner.card_ground(None, CARD_BEAT, pool, []) is None


def test_a_sentence_said_twice_names_no_one_photo(tmp_path):
    record(tmp_path / "run", [*SHOWN, {"sentence": "It stands about 13 feet, or 396 centimetres, they say.",
                                       "kind": "shown", "photo": 1}])
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.jpg")]
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, []) is None


# ------------------------------------------------------------------ what the graphics draw on
PAYLOAD = {"stat_cards": [{"value": "13 feet", "label": "Height of one bronze tree"}],
           "timeline": [{"year": -1200, "label": "Buried"}, {"year": 1986, "label": "Found"}],
           "narration_script": TREE}


@pytest.fixture
def drawn(monkeypatch):
    """What each photo builder was given as its photo: {"numbers": ..., "timeline": ...}."""
    seen = {}

    def clip(out):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"clip")
        out.with_suffix(".jpg").write_bytes(b"poster")
        return out

    def numbers(cards, out, photo=None, **_k):
        seen["numbers"] = photo
        return clip(out)

    def timeline(events, out, photo=None, **_k):
        seen["timeline"] = photo
        return clip(out)
    monkeypatch.setattr(graphics, "render_stat_cards", numbers)
    monkeypatch.setattr(graphics, "render_timeline", timeline)
    return seen


@pytest.mark.parametrize("size", [{}, {"width": 1920, "height": 1080}])
def test_the_number_card_never_stands_on_the_hero_photo(tmp_path, drawn, size):
    hero = photo(tmp_path, "hero.jpg")
    made = graphics.make_all(PAYLOAD, {}, tmp_path / "graphics", photo=hero, **size)
    assert drawn == {"numbers": None, "timeline": hero}
    card = next(p for p in made if p.name == "graphic_numbers.mp4")
    sources = json.loads(sidecar(card).read_text(encoding="utf-8"))["settings"]["media_sources"]
    assert str(hero.resolve()) not in sources             # nor is the hero credited as a photo the card shows


def test_the_number_card_stands_on_the_ground_it_is_given_and_is_drawn_again_for_another(tmp_path, drawn):
    hero, tree = photo(tmp_path, "hero.jpg"), photo(tmp_path, "02_tree.jpg")
    made = graphics.make_all(PAYLOAD, {}, tmp_path / "graphics", photo=hero, ground=tree)
    assert drawn == {"numbers": tree, "timeline": hero}
    card = next(p for p in made if p.name == "graphic_numbers.mp4")
    sources = json.loads(sidecar(card).read_text(encoding="utf-8"))["settings"]["media_sources"]
    assert str(tree.resolve()) in sources and str(hero.resolve()) not in sources
    drawn.clear()
    graphics.make_all(PAYLOAD, {}, tmp_path / "graphics", photo=hero, ground=tree)
    assert drawn == {}                                      # both kept
    graphics.make_all(PAYLOAD, {}, tmp_path / "graphics", photo=hero)
    assert drawn == {"numbers": None}                       # the card on its plain ground is another picture


def test_the_card_of_a_beat_asks_for_its_ground_with_the_beats_own_words(tmp_path, monkeypatch):
    clip = tmp_path / "graphic_numbers.mp4"
    clip.write_bytes(b"x")
    tree, asked, given = photo(tmp_path, "02_tree.jpg"), [], []

    def fake(payload_, topic, work, beat=None, **kw):
        given.append(kw.get("ground"))
        out = tmp_path / "retimed" / f"graphic_numbers.beat{beat[1]}.mp4"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(b"y")
        gt.write(out, "numbers", [gt.item("figure", "13", beat[2].starts[0], beat[2].starts[0] + 0.25)])
        return [out]
    monkeypatch.setattr(graphics, "make_all", fake)
    words = said("One bronze tree from this site stands about 13 feet, or 396 centimetres, tall", step=0.5)

    def ground(index, text):
        asked.append((index, text))
        return tree
    _scenes, rows = graphics.draw_for_beats([tmp_path / "a.jpg", clip], [3.0, 4.5], 7.5, words, PAYLOAD, {}, tmp_path,
                                            photo=tmp_path / "hero.jpg", number_ground=ground)
    assert asked == [(1, "stands about 13 feet, or 396 centimetres, tall")]
    assert given == [tree] and rows[0]["ground"] == "02_tree.jpg"


def test_a_card_on_a_beat_that_does_not_say_its_figure_keeps_its_plain_ground(tmp_path, monkeypatch):
    clip = tmp_path / "graphic_numbers.mp4"
    clip.write_bytes(b"x")
    given = []

    def fake(payload_, topic, work, beat=None, **kw):
        given.append(kw.get("ground"))
        out = tmp_path / "retimed" / "graphic_numbers.beat2.mp4"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(b"y")
        return [out]
    monkeypatch.setattr(graphics, "make_all", fake)
    _scenes, rows = graphics.draw_for_beats(
        [tmp_path / "a.jpg", clip], [2.0, 3.0], 5.0, said("no figure is said here at all"), PAYLOAD, {}, tmp_path,
        number_ground=lambda index, text: pytest.fail("a beat that does not say the figure names no photo for it"))
    assert given == [None] and rows[0]["ground"] is None


def test_a_timeline_on_a_beat_is_not_asked_for_a_number_cards_ground(tmp_path, monkeypatch):
    clip = tmp_path / "graphic_timeline.mp4"
    clip.write_bytes(b"x")
    given = []
    monkeypatch.setattr(graphics, "make_all", lambda *a, beat, **k: given.append(k) or [])
    _scenes, rows = graphics.draw_for_beats(
        [clip], [6.0], 6.0, said("Buried in 1200 BC and found in 1986 by workers"), PAYLOAD, {}, tmp_path,
        photo=tmp_path / "hero.jpg", number_ground=lambda index, text: pytest.fail("a timeline measures no one thing"))
    assert given and all(k.get("ground") is None and k["photo"] == tmp_path / "hero.jpg" for k in given)
    assert "ground" not in rows[0]


# ------------------------------------------------------------------ the pipeline's step
def test_the_render_gives_each_number_card_the_ground_of_its_own_beat():
    main = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    call = main[main.index("graphics.draw_for_beats("):]
    call = call[:call.index("render_inputs")]
    assert "number_ground=" in call and "card_ground(" in main
    # the plan's pictures are taken before motion and parallax turn them into clips, whose picture is not known
    assert main.index("on_beats = list(scenes)") < main.index("motion.apply(") < main.index("number_ground=")
