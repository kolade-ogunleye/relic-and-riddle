"""rc104: a number card stands on a picture of what it measures, or on its plain ground.

Production (two Reels of one topic, one of another): "13 FEET, height of one bronze tree" stood on a bronze head, and
a card stood on the photo another beat showed. The card's ground was the run's one hero photo. It is now the photo the
check before the voice said shows the card's own sentence, when no other beat shows it; else the plain ground.

The plan's own clip is drawn again on that ground before the beat's draw (review of the first build): the provenance
ledger lends the beat's draw the plan's rights only when both declare the same media, and the caption credits the
photos the plan's pictures are made from."""
import json
import subprocess
from pathlib import Path

import pytest
from omission_ledger import omission_ledger
from PIL import Image

from src import graphic_timing as gt
from src import graphics, lineage, scene_planner
from src.credits import _declaration_mismatch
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


def test_a_figure_inside_a_longer_figure_is_not_the_beats_sentence(tmp_path):
    """"13 feet" is not said by "113 feet": with the one sentence that says it, the card took the other's photo."""
    record(tmp_path / "run", [{"sentence": "The mound around it is 113 feet, or 34 metres, across.", "kind": "shown",
                               "photo": 1}, {"sentence": STONE, "kind": "abstract", "photo": None}])
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.jpg")]
    assert scene_planner.card_ground(tmp_path / "run", "13 feet, or 34 metres,", pool, []) is None
    assert scene_planner.card_ground(tmp_path / "run", "is 113 feet, or 34 metres,", pool, []) == pool[0]


def prepared(folder: Path, original: Path, operation: str) -> Path:
    """A copy of a photo as the pipeline prepares one: another file, in a folder named by a key, under another name
    and type, with the lineage record that names its original (colour_balance.balanced, a detail crop)."""
    out = folder / operation / "1687511453020d41" / f"{original.stem}_{operation}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(original) as im:
        im.point(lambda v: min(255, v + 3)).save(out)
    lineage.record_derived(out, [original], operation, {"version": 1})
    return out


def test_the_record_names_originals_and_the_pool_holds_prepared_copies(tmp_path):
    """The record of the check before the voice names the topic's files; the plan's pool and its beats hold prepared
    copies under other names, known as those files only by their lineage records."""
    record(tmp_path / "run", SHOWN)
    head, tree, other = (photo(tmp_path / "topic", n) for n in ("01_head.jpg", "02_tree.jpg", "03_head.jpg"))
    pool = [prepared(tmp_path, p, "colour_balance") for p in (head, tree, other)]
    assert [p.name for p in pool] == ["01_head_colour_balance.png", "02_tree_colour_balance.png",
                                      "03_head_colour_balance.png"]
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, [pool[0], pool[2]]) == pool[1]
    crop = prepared(tmp_path, pool[1], "detail_crop")            # a crop of the prepared copy, on another beat
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, [pool[0], crop]) is None
    lineage.sidecar(pool[1]).unlink()                            # a copy that cannot be traced is no one's photo
    scene_planner._photo_names.cache_clear()
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, [pool[0]]) is None


def test_a_sentence_said_twice_names_no_one_photo(tmp_path):
    record(tmp_path / "run", [*SHOWN, {"sentence": "It stands about 13 feet, or 396 centimetres, they say.",
                                       "kind": "shown", "photo": 1}])
    pool = [photo(tmp_path, n) for n in ("01_head.jpg", "02_tree.jpg")]
    assert scene_planner.card_ground(tmp_path / "run", CARD_BEAT, pool, []) is None


# ------------------------------------------------------------------ what the graphics draw on
PAYLOAD = {"stat_cards": [{"value": "13 feet", "label": "Height of one bronze tree"}],
           "timeline": [{"year": -1200, "label": "Buried"}, {"year": 1986, "label": "Found"}],
           "narration_script": TREE + " Buried in 1200 BC and found in 1986."}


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

    def fake(payload_, topic, work, beat=None, only=None, **kw):
        if beat is None:                    # the plan's clip drawn again in place on the ground
            assert only == {"numbers"}
            lineage.record_graphic(clip, Path(graphics.__file__), {"builder": "numbers"},
                                   [kw["ground"]] if kw.get("ground") else [])
            return [clip]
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


# ------------------------------------------------------------------ the plan's clip and the beat's stand on one ground
WORDS = said("One bronze tree from this site stands about 13 feet, or 396 centimetres, tall", step=0.5)
BY = {"license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
      "attribution_required": True, "license_verified_at": "2026-12-01"}
CREDITS = [{"file": "01_head.jpg", "title": "File:Bronze head.jpg", "artist": "H. Maker",
            "source_url": "https://commons.wikimedia.org/wiki/File:Bronze_head.jpg", **BY},
           {"file": "02_tree.jpg", "title": "File:Bronze tree.jpg", "artist": "T. Grower",
            "source_url": "https://commons.wikimedia.org/wiki/File:Bronze_tree.jpg", **BY},
           {"file": "hero.jpg", "title": "File:Bronze mask.jpg", "artist": "M. Caster",
            "source_url": "https://commons.wikimedia.org/wiki/File:Bronze_mask.jpg", **BY}]


@pytest.fixture
def cards(monkeypatch):
    """The number card's renderer stood in by a clip whose bytes say what it stands on, with the records the real one
    leaves (poster, timing); make_all and draw_for_beats are the real ones."""
    def numbers(cards_, out, photo=None, **_k):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"card on " + (Path(photo).name.encode() if photo else b"its plain ground") + out.name.encode())
        out.with_suffix(".jpg").write_bytes(b"poster")
        gt.write(out, "numbers", [gt.item("figure", "13", 0.5, 0.75)])
        return out
    monkeypatch.setattr(graphics, "render_stat_cards", numbers)


def planned_card(folder: Path, hero: Path) -> Path:
    """The plan's number card as main.py draws it before the plan is made."""
    return next(p for p in graphics.make_all(PAYLOAD, {}, folder, photo=hero) if p.name == "graphic_numbers.mp4")


def test_the_plans_card_and_the_beats_card_declare_one_ground(tmp_path, cards):
    """The beat's card stands in for the plan's: drawn on a ground the plan's clip did not declare, the provenance
    ledger refused it ("was made from other media sources")."""
    hero, head, tree = (photo(tmp_path, n) for n in ("hero.jpg", "01_head.jpg", "02_tree.jpg"))
    work = tmp_path / "graphics"
    clip = planned_card(work, hero)
    assert graphics.planned_ground(clip) is None
    scenes, rows = graphics.draw_for_beats([head, clip], [3.0, 4.5], 7.5, WORDS, PAYLOAD, {}, work, photo=hero,
                                           number_ground=lambda index, text: tree)
    assert rows[0]["ground"] == "02_tree.jpg" and scenes[1] != clip
    assert graphics.planned_ground(clip) == tree.resolve() == graphics.planned_ground(scenes[1])
    assert _declaration_mismatch(scenes[1], clip) == ""
    assert lineage.derived_original(scenes[1])["path"] == str(clip.resolve())      # bound to the clip as drawn again
    assert b"02_tree.jpg" in clip.read_bytes() and b"02_tree.jpg" in scenes[1].read_bytes()
    # a later pass whose card has no photo of its own: both back on the plain ground
    scenes, rows = graphics.draw_for_beats([head, clip], [3.0, 4.5], 7.5, WORDS, PAYLOAD, {}, work, photo=hero,
                                           number_ground=lambda index, text: None)
    assert rows[0]["ground"] is None and graphics.planned_ground(clip) is None
    assert _declaration_mismatch(scenes[1], clip) == "" and b"its plain ground" in scenes[1].read_bytes()
    assert lineage.derived_original(scenes[1])["path"] == str(clip.resolve())


def test_a_plans_card_that_cannot_be_drawn_again_keeps_the_beats_card_on_its_ground(tmp_path, cards, monkeypatch):
    hero, head, tree = (photo(tmp_path, n) for n in ("hero.jpg", "01_head.jpg", "02_tree.jpg"))
    work = tmp_path / "graphics"
    clip = planned_card(work, hero)
    real = graphics.make_all
    monkeypatch.setattr(graphics, "make_all", lambda *a, only=None, **k: [] if only else real(*a, **k))
    scenes, rows = graphics.draw_for_beats([head, clip], [3.0, 4.5], 7.5, WORDS, PAYLOAD, {}, work, photo=hero,
                                           number_ground=lambda index, text: tree)
    assert rows[0]["ground"] is None and _declaration_mismatch(scenes[1], clip) == ""


# ------------------------------------------------------------------ the pipeline's step
@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    """A topic's set (credits.json: three CC BY photos), its prepared copies, and the record of the check before the
    voice, as main.py has them at the render."""
    import main
    from src import config
    monkeypatch.setattr(main, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(config, "ASSETS_DIR", tmp_path / "assets")
    topic_dir = tmp_path / "assets" / "bronze"
    originals = [photo(topic_dir, c["file"]) for c in CREDITS]
    (topic_dir / "credits.json").write_text(json.dumps({"reviewed": True, "images": CREDITS}), encoding="utf-8")
    head, tree, hero = (prepared(tmp_path, p, "colour_balance") for p in originals)
    run_dir = tmp_path / "run_card"
    record(run_dir, SHOWN)
    credit = main.functools.partial(main.PipelineCoordinator._credit_caption, "bronze", "A bronze tree.\n\n#bronze",
                                    [], None, [], [], cover=hero)
    return {"main": main, "run": run_dir, "head": head, "tree": tree, "hero": hero, "credit": credit}


def test_the_ground_is_credited_in_the_caption_like_a_beats_photo(pipeline, cards):
    """The caption was written from the plan's pictures before the card's ground was known: its photo had no credit."""
    main, run_dir, credit = pipeline["main"], pipeline["run"], pipeline["credit"]
    head, tree, hero = pipeline["head"], pipeline["tree"], pipeline["hero"]
    clip = planned_card(run_dir / "graphics", hero)
    on_beats = [head, clip]
    before = credit(on_beats)[1]
    assert "H. Maker" in before and "M. Caster" in before and "T. Grower" not in before
    _scenes, rows = graphics.draw_for_beats(
        on_beats, [3.0, 4.5], 7.5, WORDS, PAYLOAD, {}, run_dir / "graphics", photo=hero,
        number_ground=lambda k, text: main.PipelineCoordinator._number_ground(
            run_dir, text, [head, tree, hero], [*on_beats[:k], *on_beats[k + 1:]], credit))
    assert rows[0]["ground"] == tree.name
    caption = credit(on_beats)[1]                     # main.py writes it again from the same pictures
    assert caption.count("T. Grower") == 1 and caption.count("H. Maker") == 1 and caption.count("M. Caster") == 1
    assert sum(line.startswith("\U0001f4f7") for line in caption.splitlines()) == 1


def test_a_ground_whose_credit_does_not_fit_or_cannot_be_read_is_not_used(pipeline):
    main, run_dir = pipeline["main"], pipeline["run"]
    head, tree, hero = pipeline["head"], pipeline["tree"], pipeline["hero"]
    asked = []

    def credit(shown, text="short"):
        asked.append(list(shown))
        return [], text
    ground = main.PipelineCoordinator._number_ground
    assert ground(run_dir, CARD_BEAT, [head, tree, hero], [head], credit) == tree
    assert asked == [[head, tree]]                    # asked with the photo among the pictures shown
    assert ground(run_dir, CARD_BEAT, [head, tree, hero], [head], lambda shown: credit(shown, "x" * 2201)) is None
    assert ground(run_dir, CARD_BEAT, [head, tree, hero], [head], lambda shown: credit(shown, "x" * 2200)) == tree

    def unread(shown):
        raise ValueError("Changed or missing source")
    assert ground(run_dir, CARD_BEAT, [head, tree, hero], [head], unread) is None
    asked.clear()
    assert ground(run_dir, "nothing the script says", [head, tree, hero], [head], credit) is None and asked == []


def test_a_card_on_a_ground_passes_the_provenance_ledger_and_is_credited_once(pipeline, monkeypatch):
    """The whole of it on the real functions: the plan's card, the beat's card on the photo of its sentence, the
    composer's master of them, the provenance ledger of that master, the release gate, and the caption."""
    from test_rc_provenance_2026_12_07 import _clip

    from src import encoding, release
    from src import video_composer as vc
    from src.audio_provenance import record_voice
    from src.credits import add_provenance_attributions, credit_carried, generate_provenance_ledger, required_credits
    import numpy as np
    import soundfile as sf
    main, run_dir, credit = pipeline["main"], pipeline["run"], pipeline["credit"]
    head, tree, hero = pipeline["head"], pipeline["tree"], pipeline["hero"]

    def encoder():
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "23"]
    monkeypatch.setattr(encoding, "delivery_video_encoder", encoder)
    monkeypatch.setattr(vc, "_get_video_encoder", encoder)

    def numbers(cards_, out, photo=None, **_k):       # a real clip, one colour a ground
        _clip(out, "darkgreen" if photo else "navy", 4.5)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out), "-frames:v", "1", str(out.with_suffix(".jpg"))],
                       check=True)
        gt.write(out, "numbers", [gt.item("figure", "13", 0.5, 0.75)])
        return out
    monkeypatch.setattr(graphics, "render_stat_cards", numbers)
    for p in (head, hero):                             # the composer's stills, at a size it takes
        with Image.open(p) as im:
            im.resize((540, 960)).save(p)
        lineage.record_derived(p, [json.loads(sidecar(p).read_text(encoding="utf-8"))["sources"][0]["path"]],
                               "colour_balance", {"version": 1})
    clip = planned_card(run_dir / "graphics", hero)
    on_beats, durations, total = [head, clip], [3.0, 4.5], 7.5
    rendered, rows = graphics.draw_for_beats(
        on_beats, durations, total, WORDS, PAYLOAD, {}, run_dir / "graphics", photo=hero,
        number_ground=lambda k, text: main.PipelineCoordinator._number_ground(
            run_dir, text, [head, tree, hero], [*on_beats[:k], *on_beats[k + 1:]], credit))
    assert rows[0]["ground"] == tree.name and rendered[1] != clip
    payload = {"caption": credit(on_beats)[1], "description": "A bronze tree."}
    rate = 48000
    tone = 0.1 * np.sin(2 * np.pi * 220 * np.arange(int(rate * total)) / rate)
    voice, bed, master = run_dir / "voiceover.wav", run_dir / "ambient_bed.wav", run_dir / "card_master.mp4"
    sf.write(voice, tone, rate)
    record_voice(voice, "azure", True, TREE, tier="S0")
    sf.write(bed, np.column_stack((tone * 0.3, tone * 0.3)), rate)
    (run_dir / "words.json").write_text(json.dumps(WORDS), encoding="utf-8")
    vc.VideoComposer().compose_video(list(rendered), voice, bed, WORDS, total, master, durations=durations)
    ledger = generate_provenance_ledger(run_dir, {"id": "bronze"}, payload, master, voice, bed, media_items=on_beats,
                                        cover_photo=hero)
    data = json.loads(ledger.read_text(encoding="utf-8"))
    assert data["issues"] == [] and data["status"] == "recorded"
    card = next(a for a in data["assets"] if a["path"] == str(rendered[1].resolve()))
    assert card["derived_from"]["path"] == str(clip.resolve()) and card["rights_status"] == "verified"
    assert card["artist"] == "T. Grower" and card["attribution_required"] is True     # the ground's own credit
    report = release.write_release_report({"master_video_path": str(master),
                                           "script_payload": {"narration_script": TREE}}, dry_run=True)
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["provenance"]["status"] == "pass", checks["provenance"]
    assert checks["composition_inputs"]["status"] == "pass", checks["composition_inputs"]
    add_provenance_attributions(payload, ledger)
    required = required_credits(data, run_dir)
    assert sum("Bronze tree" in item["line"] for item in required) == 1
    assert all(credit_carried(item, payload["caption"]) for item in required)
    assert sum("Bronze tree" in line for line in payload["caption"].splitlines()) == 1
    lines = payload["caption"].splitlines()      # as a beat's photo (the head): once in the summary, one line its own
    for artist in ("T. Grower", "H. Maker"):
        assert sum(line.count(artist) for line in lines if "Images via" in line) == 1, payload["caption"]
        assert sum(line.startswith(f"\U0001f4f7 {artist} |") for line in lines) == 1, payload["caption"]
        assert payload["caption"].count(artist) == 2


def test_the_render_writes_the_caption_again_once_the_cards_ground_is_known():
    main = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    call = main[main.index("graphics.draw_for_beats("):]
    after = call[call.index("render_inputs") - 900:call.index("render_inputs")]
    call = call[:call.index("render_inputs")]
    assert "number_ground=" in call and "self._number_ground(" in call
    assert 'payload["caption"] = credit(on_beats)' in after and "note_beat_images(" in after
    # the plan's pictures are taken before motion and parallax turn them into clips, whose picture is not known
    assert main.index("on_beats = list(scenes)") < main.index("motion.apply(") < main.index("number_ground=")
