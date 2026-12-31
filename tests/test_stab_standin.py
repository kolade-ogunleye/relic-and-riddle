"""Stability, stand-in lane (production 2026-12-18): a Reel's beat 7 said a line no photo of its 16-photo set showed;
its pick was judged wrong, the previous shot was held (9.0 s, a repeat) and the plan gate stopped the run after the
voice, music and render. Now every unused photo is asked about in step 1, before any derived or drawn picture, and
where the gate would still refuse the hold, a declared stand-in (a general view of the topic's own site) takes the
beat: never a detail, never an inside view for a named subject, said on the card and to the video check, and graded
by it as one.

The records are production's shape: no shot class (every production verdict predates the field), the photo review's
reason, the archive title; the video-check wording is production's ("rather than", "instead of")."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src import beat_images, config, image_gen, picture_coverage, scene_planner, video_qa
from src.picture_coverage import KIND_OF_THING, NAMED_SUBJECT

# Production 2026-12-18, beat 7 (the line as it was voiced).
LINE = "Sunlight during the winter solstice illuminated the facade of the Holy of Holies from the."
STORES = "Families kept their livestock and food supplies far below."
SUBJECT = "The Ħal Saflieni Hypogeum"     # the topic's title (fit_to_lines' subject)
DEEP = "Derinkuyu Underground City"
# what the Hal line names beyond the topic's own name (scene_planner.line_names), recorded with the stand-in
NAMES = ["facade", "holie", "holy", "illuminated", "solstice", "sunlight", "winter"]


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


# A production photo set's records (2026-11-15 sample): (archive title, the photo review's reason, shows_topic,
# rights clean). No shot class, as on production.
HYPOGEUM = [
    ("Hal Saflieni Hypogeum – Middle Level – The Holy of Holies.jpg",
     "Clear photograph of the Holy of Holies inside the Hal Saflieni Hypogeum.", "yes", True),
    ("Hal Saflieni Hypogeum – Oracle Chamber – The Oracle Hole.jpg",
     "Shows the acoustic niche / oracle hole inside the Oracle Chamber.", "yes", True),
    ("Hal Saflieni Hypogeum – Middle Level – The Central Chamber.jpg",
     "Clear view of the carved architectural features in the Central Chamber.", "yes", True),
    ("Hal Saflieni Hypogeum – Middle Level – The Decorated Chamber.jpg",
     "Clear photograph of the Decorated Chamber within the hypogeum.", "yes", True),
    ("Richard Ellis, Hal Saflieni Hypogeum (one of the painted rooms).jpg",
     "Historic archival photograph by Richard Ellis showing the decorated chamber.", "yes", True),
    ("Hal Saflieni Hypogeum – Upper Level.jpg",
     "Shows the modern protective enclosure and walkways overlooking the Upper Level of the hypogeum.", "yes", True),
    ("Hal Saflieni Hypogeum – Wall paintings in the Oracle Chamber.jpg",          # beat 7's pick
     "Close-up of the prehistoric red ochre painted spiral motifs on the ceiling.", "yes", True),
    ("Richard Ellis, Hal Saflieni Hypogeum (large room with painted ceiling).jpg",
     "Historic archival photograph by Richard Ellis showing the painted ceiling and oracle niche.", "yes", True),
    ("Richard Ellis, Hal Saflieni Hypogeum (passage in lower storey).jpg",
     "Historic archival photograph by Richard Ellis showing a passage in the lower storey.", "yes", True),
    # unused
    ("Malta 04 Hypogeum Hal Saflieni.jpg",
     "Historic interior photograph showing the rock-cut 'Holy of Holies' chamber inside the Hypogeum.", "yes", False),
    ("Hal Saflieni Museum.jpeg", "Cropped shot composed almost entirely of lettering on a wall.", "yes", True),
    ("Plan des Hypogaeums von Hal Saflieni.png",              # production's description names its legend
     "Site plan and layout diagram of the three subterranean levels of the hypogeum.", "yes", True,
     "Plan des Hypogaeums von Hal Saflieni (deutsche Legende)"),
    ("Hypogeum enter.JPG", "Exterior facade and entrance building to the Hal Saflieni Hypogeum.", "yes", True),
    ("Saflieni Paola.jpg", "Street-level entrance facade of the Hal Saflieni Hypogeum site.", "yes", False),
    ("Model of the Ħal-Saflieni Hypogeum.jpg",
     "Museum scale model illustrating the multi-level layout of the hypogeum.", "partly", False),
    ("Hal Saflieni Hypogeum – Oracle Chamber.jpg", "Shows the oracle chamber's carved walls.", "yes", True),
]
ENTRANCE, PLAN = 12, 11
# the same set with a plan whose record says nothing of text in it
CLEAN_PLAN = [r if i != PLAN else r[:4] for i, r in enumerate(HYPOGEUM)]


def make_set(folder: Path, records, size=(60, 100)) -> list[Path]:
    """Photos with production-shaped credits (no shot class); a record's fifth field is its archive description (else
    the title's stem)."""
    folder.mkdir(parents=True, exist_ok=True)
    paths, images = [], []
    for index, (title, seen, shows, clean, *described) in enumerate(records):
        name = f"{index + 1:02d}_commons.jpg"
        pixels = np.random.default_rng(index).integers(0, 256, (*size, 3), dtype=np.uint8)
        Image.fromarray(pixels).save(folder / name, "JPEG")
        paths.append(folder / name)
        images.append({"file": name, "title": f"File:{title}", "description": (described or [Path(title).stem])[0],
                       "license": "CC0" if clean else "CC BY-SA 4.0",
                       "artist": "A. Photographer" if clean else "Unknown",
                       "source_url": f"https://example.org/{name}",
                       "vision_review": {"index": index + 1, "shows_topic": shows, "usable": True, "safe": True,
                                         "duplicate_of": None, "reason": seen, "kept": True}})
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return paths


def looks(monkeypatch, line: str, shown_by: set[str]):
    """Every photo shows its own line; `line` only a photo in `shown_by`."""
    asked = []

    def look(path, query, size=512, ask=None, **_k):
        asked.append(Path(path).name)
        ok = line not in str(query) or Path(path).name in shown_by
        return {"checked": True, "shows": ok, "burned_in_text": False,
                "reason": "it" if ok else "not that", "intruder": "none", "line": "fits" if ok else "against",
                "something_to_see": True, "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)
    return asked


def beats_for(line: str, visual: str | None, n: int = 9, k: int = 6, seconds: float = 4.5) -> list[dict]:
    out = [{"start": seconds * i, "end": seconds * (i + 1), "text": f"The halls part {i + 1}."} for i in range(n)]
    out[k] = {**out[k], "text": line, **({"visual": visual} if visual else {})}
    return out


def fit(tmp_path, pool, line, visual, subject=SUBJECT):
    return scene_planner.fit_to_lines(beats_for(line, visual), list(pool[:9]), pool, subject,
                                      work_dir=tmp_path / "run")


# ------------------------------------------------------------------ what production's records say each photo is
def test_the_view_is_read_from_production_records_without_a_shot_class(tmp_path):
    views = {title: scene_planner._stand_in_view({"title": f"File:{title}", "description": Path(title).stem,
                                                  "vision_review": {"shows_topic": shows, "reason": seen}})
             for title, seen, shows, *_ in HYPOGEUM}
    assert views["Hypogeum enter.JPG"] == "exterior" and views["Saflieni Paola.jpg"] == "exterior"
    assert views["Plan des Hypogaeums von Hal Saflieni.png"] == "plan"
    assert views["Model of the Ħal-Saflieni Hypogeum.jpg"] == "plan"
    assert views["Hal Saflieni Hypogeum – Wall paintings in the Oracle Chamber.jpg"] == "detail"
    assert views["Hal Saflieni Museum.jpeg"] == "detail"
    assert views["Hal Saflieni Hypogeum – Middle Level – The Decorated Chamber.jpg"] == "interior"
    assert views["Hal Saflieni Hypogeum – Oracle Chamber – The Oracle Hole.jpg"] == "detail"     # a niche, a hole
    assert views["Hal Saflieni Hypogeum – Upper Level.jpg"] == "unknown"      # nothing says: never a stand-in
    # an archive's long description says what the object is, not how it was photographed
    cup = {"title": "File:British Museum The Lycurgus Cup 04.jpg",
           "description": "Lit from inside, the glass glows red.",
           "vision_review": {"reason": "Sharp and well-lit side view showing a youth throwing a stone."}}
    assert scene_planner._stand_in_view(cup) == "unknown"


@pytest.mark.parametrize("title, seen, view", [
    # production 18 Dec 2026 records the review found misread (title, the photo review's reason, the view)
    ("Top view of the famed Lycurgus Cup in the British Museum.jpg",
     "Top view looking into the Lycurgus Cup, showing the interior hollowing and dichroic glass effect.", "unknown"),
    ("Front of 4th century CE Roman Lycurgus Cup, British Museum.jpg",
     "Good view of King Lycurgus entrapped in the grapevine with interior red transmission.", "unknown"),
    ("Reconstructed Amber Room IMG 6182 20.jpg",
     "Florentine mosaic within amber frame and corner table in the reconstructed Amber Room.", "detail"),
    ("Operator-supplied image", "Shows a circular carved stone disc in an underground chamber.", "unknown"),
    ("Great Wall of Gorgan - panoramio (1).jpg",
     "Shows the regional landscape and river valley context along the corridor of the defensive wall.", "exterior"),
    ("Odesa-Catacombs of Moldovanka-inside-5", "Clear museum exhibition of World War II partisan relics inside the "
                                               "catacombs", "detail"),
    ("Nasca - Colibri - kolibřík - panoramio.jpg",
     "Clear, well-framed aerial photograph of the famous Hummingbird geoglyph.", "unknown"),
    ("Nasca - Astronaut - panoramio.jpg",
     "Clear, centered aerial view of the hillside geoglyph known as the Astronaut.", "unknown"),
    ("Kailasa Temple Cave 16 Hindu Cave Ellora Caves India - panoramio (7).jpg", "Elevated view showing the life-sized "
     "monolithic elephant and the vertical rock cliff of the excavation pit.", "unknown"),
    ("A human skull showing signs of Trepanning.jpg",
     "High-angle view of a museum skull from New Ireland displaying multiple trepanned holes.", "unknown"),
    # read right before and after
    ("The archaeological site of Göbekli Tepe - main excavation area.png",
     "Aerial archaeological view showing the layout of the circular enclosures in the main excavation area.",
     "exterior"),
    ("Interior of Gol Gumbaz building in Vijaypura, Karnataka 04.jpg",
     "Wide interior view of the tomb chamber and interlocking vaulting arches", "interior"),
    ("Salzbergwerk Wieliczka-38-Kirche-2014-gje.jpg",
     "Underground wooden chapel chamber in the Wieliczka mine complex.",
     "interior"),
    ("Pantheon (Rome) - Dome interior (11640909363).jpg",
     "Wide view of the Pantheon interior showing the walls and the springing concrete dome.", "interior"),
])
def test_production_records_misread_before_are_read_as_what_they_show(title, seen, view):
    entry = {"title": f"File:{title}", "description": "", "vision_review": {"shows_topic": "yes", "reason": seen}}
    assert scene_planner._stand_in_view(entry) == view


# ------------------------------------------------------------------ the production shape, replayed
def test_hal_shape_a_photo_that_shows_the_line_is_placed_first(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", HYPOGEUM)
    looks(monkeypatch, LINE, {pool[15].name})          # the last unused photo shows it
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert out[6] == pool[15] and not report.get("stand_in") and 7 in report["fits"]
    assert scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_hal_shape_on_production_records_with_no_photo_of_the_line_the_shot_is_held_and_the_gate_decides(
        tmp_path, monkeypatch):
    """Production's own records (H1, 2026-12-18): every unused photo is asked about first; no general view may stand
    in (the plan's description names its legend, the entrance building's record names a facade, the very word the
    line names), so the shot is held as ruled and the gate decides."""
    pool = make_set(tmp_path / "topic", HYPOGEUM)
    asked = looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert not report.get("stand_in") and report["held"][-1]["beat"] == 7
    for name in (p.name for p in pool[9:]):
        assert name in asked
    assert not scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_hal_shape_with_a_clean_site_plan_it_stands_in_declared(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", CLEAN_PLAN)
    asked = looks(monkeypatch, LINE, set())
    beats = beats_for(LINE, NAMED_SUBJECT)
    out, report = scene_planner.fit_to_lines(beats, list(pool[:9]), pool, SUBJECT, work_dir=tmp_path / "run")
    # Before: beat 6's photo held over beat 7 (a repeat, 9.0 s) and the gate stopped the run. With a plan whose record
    # says nothing of text in it: the plan. Never the entrance building (its record names a facade), the Holy of
    # Holies interior (no rights), the lettering, the Upper Level (its record says no view), or the model (context,
    # no rights).
    assert out[6] == pool[PLAN]
    assert report["stand_in"] == [{"beat": 7, "from": pool[6].name, "to": pool[PLAN].name,
                                   "instead_of": pool[5].name, "names": NAMES}]
    assert report["held"] == [] and 7 not in report["fits"]
    assert {"beat": 7, "tier": "stand_in", "to": pool[PLAN].name, "cascade": True} in report["tiers"]
    [entry] = report["unshown"]
    assert entry["fallback"] == "stand_in" and entry["filled_by"] == pool[PLAN].name
    gate = scene_planner.reel_photo_coverage(out, [4.5] * 9)
    assert gate["ok"], gate["problems"]
    for name in (p.name for p in pool[9:]):          # every unused photo was asked about first
        assert name in asked
    assert "beat 7: general view in place of a matching photo" in scene_planner.fit_note(report)
    [issue] = scene_planner.no_picture_issues(report)
    assert "general view in place of a matching photo" in issue["issue"] and issue["severity"] == "info"
    rows = picture_coverage.coverage(beats, out, report)
    assert rows[6]["tier"] == "stand_in" and rows[6]["cascade"] is True
    assert picture_coverage.cascade_beats({"beats": rows}) == {7: "stand_in"}


def test_a_named_subject_takes_an_exterior_view_that_names_nothing_of_the_site(tmp_path, monkeypatch):
    records = [r if i != PLAN else ("Hal Saflieni Hypogeum – Side chamber.jpg", "A side chamber.", "yes", True)
               for i, r in enumerate(HYPOGEUM)]
    pool = make_set(tmp_path / "topic", records)
    looks(monkeypatch, STORES, set())
    out, report = fit(tmp_path, pool, STORES, NAMED_SUBJECT)
    assert out[6] == pool[ENTRANCE] and report["stand_in"][0]["to"] == pool[ENTRANCE].name


# Production records, 18 Dec 2026 (title, the photo review's reason): one named feature of a site in place of another.
NAZCA = [("Nasca - Colibri - kolibřík - panoramio.jpg",
          "Clear, well-framed aerial photograph of the famous Hummingbird geoglyph."),
         ("Nazca Lines Hummingbird.jpg",
          "Wide aerial view showing the Hummingbird geoglyph together with adjacent trapezoid lines."),
         ("Nasca - Triangulos - panoramio.jpg",
          "Clear aerial view showing prominent trapezoidal and geometric geoglyphs in the Nazca plain."),
         ("Nasca - Astronaut - panoramio.jpg",
          "Clear, centered aerial view of the hillside geoglyph known as the Astronaut.")]
ROME = [("Pantheon, Roma, LZ, IT.jpg",
         "Exterior view of the Pantheon in Rome, though tourists in the foreground are prominent."),
        ("Pantheon (31480247997).jpg",
         "Shows the exterior of the Pantheon, the world's largest unreinforced concrete dome.")]
GOBEKLI = [("Göbekli Tepe (5).jpg",
            "Clear wide shot of the excavated enclosures and T-pillars beneath the protective canopy."),
           ("Göbekli Tepe (3).jpg", "Overhead view into an excavated enclosure showing central T-pillars, surrounding "
                                    "wall pillars, and a stone basin."),
           ("The archaeological site of Göbekli Tepe - main excavation area.png",
            "Aerial archaeological view showing the layout of the circular enclosures in the main excavation area.")]


def _named_stand_in(tmp_path, records, line, subject):
    pool = make_set(tmp_path / "topic",
                    [("Hero.jpg", "Hero.", "yes", True)] + [(t, r, "yes", True) for t, r in records])
    return pool, scene_planner._stand_in(1, line, [pool[0], pool[0]], pool[1:], [], NAMED_SUBJECT, None, subject)


@pytest.mark.parametrize("records, line, subject", [
    (NAZCA, "Few visitors ever see the Monkey from the ground.", "The Nazca Lines Runway Paradox"),
    (NAZCA, "The Spider is drawn with a single unbroken line.", "The Nazca Lines Runway Paradox"),
    (ROME, "The Baths of Caracalla still stand after eighteen centuries.", "Roman Self-Healing Concrete"),
    (ROME, "Trajan's Market was built with the same mix.", "Roman Self-Healing Concrete"),
])
def test_a_named_subject_never_gets_another_named_feature_of_the_same_site(tmp_path, records, line, subject):
    """On fff5c5f6 the Monkey took the Hummingbird and the Baths of Caracalla the Pantheon (review, 2026-12-18)."""
    _, got = _named_stand_in(tmp_path, records, line, subject)
    assert got is None


def test_a_recorded_wide_class_alone_is_no_general_view_for_a_named_subject():
    """Production's own copy (host records, 18 Dec 2026): the photo review classed one colossus of two as "wide"."""
    line, subject = "The statues were cut from a single block of quartzite.", "The Singing Colossi of Memnon"
    one = {"title": "File:Colossi of Memnon R01.jpg", "vision_review": {
        "reason": "Clear, well-composed frontal view of the southern Colossus of Memnon.", "shot_class": "wide"}}
    both = {"title": "File:Colossi of Memnon R02.jpg", "vision_review": {
        "reason": "Sharp, modern wide shot showing both the southern and northern colossi.", "shot_class": "wide"}}
    assert scene_planner._stand_in_view(one) == "exterior"
    assert scene_planner._names_a_feature(one, line, subject)
    assert not scene_planner._names_a_feature(both, line, subject)
    assert scene_planner._names_a_feature(both, "The northern colossus sang at dawn.", subject)


def test_a_named_subject_takes_a_general_view_whose_record_names_nothing_the_line_names(tmp_path):
    pool, got = _named_stand_in(tmp_path, GOBEKLI[1:], "The Vulture Stone holds a vulture and a scorpion.",
                                "Göbekli Tepe Enclosure D")
    assert got == pool[2]      # the aerial layout; never the enclosure with a stone basin (the line names a stone)


def test_a_named_subject_never_gets_an_inside_view_a_detail_or_an_unread_photo(tmp_path, monkeypatch):
    records = [r if i not in (ENTRANCE, PLAN) else ("Hal Saflieni Hypogeum – Side chamber.jpg", "A side chamber.",
                                                    "yes", True) for i, r in enumerate(HYPOGEUM)]
    pool = make_set(tmp_path / "topic", records)
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert not report.get("stand_in")
    assert out[6] == pool[5] and report["held"][-1]["beat"] == 7     # held as ruled; the gate decides
    assert not scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


# ------------------------------------------------------------------ a kind-of-thing line (the 2026-10-29 lesson)
DEEP_CITY = [
    ("Derinkuyu Underground City 9843.jpg",
     "Clear view of a corridor and massive rolling stone door inside Derinkuyu Underground City.", "yes", True),
    ("Derinkuyu Underground City 9831.jpg",
     "View looking down a deep vertical ventilation and water shaft in Derinkuyu.", "yes", True),
    ("Derinkuyu Underground City.jpg", "Underground carved tunnel in Derinkuyu with electric lighting.", "yes", True),
    ("Rolling stone door Derinkuyu.jpg",
     "Clear, vertical view of a rolling stone door and the narrow passage leading beyond.", "yes", True),
    ("Derinkuyu Underground City 9913.jpg", "A well-lit rolling stone door mechanism set into the rock passage.",
     "yes", True),
    ("Derinkuyu Underground City 9807.jpg",
     "Interconnected carved chambers and openings across different levels of Derinkuyu.", "yes", True),
    ("Derinkuyu painted panel.jpg", "A painted stone panel on the rock wall.", "yes", True),     # beat 7's pick
    ("Derinkuyu Underground City 9815.jpg",
     "Wide shot showing a round rolling stone door recessed into the tunnel wall.", "yes", True),
    ("Derinkuyu Underground City 9798.jpg",
     "View into a lower carved level with prominent modern visitors and a modern sign.", "yes", True),
    # unused, details first in the planner's order
    ("Derinkuyu rock wall.jpg", "Close-up geological detail of the limestone wall.", "yes", True),
    ("Derinkuyu dark rock.jpg", "A dark rock surface, close-up.", "yes", True),
    ("Derinkuyu Underground City, Nevşehir Province, Turkey.jpg",
     "Shows the modern surface exit booth and turnstile of Derinkuyu Underground City.", "partly", True),
    ("Underground City - Derinkuyu - October.jpg", "Carved chamber with masonry wall structure in Derinkuyu.",
     "yes", True),
]


def test_a_kind_of_thing_line_gets_an_inside_view_of_the_site_never_a_detail(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", DEEP_CITY)
    looks(monkeypatch, STORES, set())
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING, DEEP)
    assert out[6] == pool[12]                       # the carved chamber: not the details, not the context booth
    assert report["stand_in"][0]["to"] == pool[12].name and report["unshown"][0]["fallback"] == "stand_in"
    assert scene_planner.reel_photo_coverage(out, [4.5] * 9)["ok"]


def test_only_details_and_unread_photos_left_means_no_stand_in(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", DEEP_CITY[:12])
    looks(monkeypatch, STORES, set())
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING, DEEP)
    assert not report.get("stand_in") and report["held"][-1]["beat"] == 7


def test_a_landscape_video_never_takes_a_stand_in(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1920)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1080)
    pool = make_set(tmp_path / "topic", HYPOGEUM)
    looks(monkeypatch, LINE, set())
    out, report = fit(tmp_path, pool, LINE, NAMED_SUBJECT)
    assert not report.get("stand_in") and out[6] == pool[5]      # no gate in 16:9: the shot is held


# ------------------------------------------------------------------ a real photo before any derived picture
def test_a_photo_that_shows_the_line_comes_before_a_detail_crop(tmp_path, monkeypatch):
    """On a9424d8d the beat took a detail crop (the cascade) and the unused photo that shows the line was never asked
    about (the search ran only before a refused hold)."""
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 10)
    pool = make_set(tmp_path / "topic", DEEP_CITY, size=(300, 400))
    looks(monkeypatch, STORES, {pool[12].name})
    out, report = fit(tmp_path, pool, STORES, KIND_OF_THING, DEEP)
    assert out[6] == pool[12] and 7 in report["fits"]
    assert report["swapped"][-1] == {"beat": 7, "from": pool[6].name, "to": pool[12].name, "wider": True}
    assert not [t for t in report["tiers"] if t["tier"] == "detail_crop"]


# ------------------------------------------------------------------ the video check
# Production's video-check wording for a picture that does not show its line (QA records, 2026-12-18).
MODEL_RATHER = ("the image shows a modern reconstructed model of the ancient Antikythera Mechanism rather than a "
                "medieval European astronomical clock")
TEXT_PANEL = "beat 7 uses an unappealing museum text panel rather than an artifact or diagram"


def test_the_declaration_reaches_the_judge_for_the_declared_beat_only():
    beat = {"text": LINE}
    assert video_qa.STAND_IN_TAG in video_qa.beat_prompt(7, beat, None, {7})
    assert video_qa.STAND_IN_TAG not in video_qa.beat_prompt(6, beat, None, {7})
    assert video_qa.STAND_IN_TAG not in video_qa.beat_prompt(7, beat)
    assert video_qa.STAND_IN_PREFIX in video_qa.SYSTEM


def _coverage(tier: str, planned: str | None, beats=(7,), names=NAMES) -> dict:
    rows = [{"beat": i, "seconds": 4.5, "tier": "exact", "cascade": False, "planned_visual": None}
            for i in range(1, 13)]
    for b in beats:
        rows[b - 1] = {"beat": b, "seconds": 4.5, "tier": tier, "cascade": tier != "exact", "planned_visual": planned,
                       **({"stand_in_names": names} if tier == "stand_in" and names is not None else {})}
    return {"beats": rows}


def _graded(issue: str, coverage: dict, beat: int = 7, severity: str = "major") -> dict:
    return video_qa.coverage_severity([{"beat": beat, "severity": severity, "issue": issue}], coverage)[0]


GAP = f"{video_qa.STAND_IN_PREFIX} a site plan of the hypogeum's three levels, a general view."


def test_a_declared_stand_in_the_judge_marks_as_only_what_it_shows_is_a_warning():
    row = _graded(GAP, _coverage("stand_in", NAMED_SUBJECT))
    assert row["severity"] == "info" and row["warning"] is True and row["tier"] == "stand_in"
    # no names recorded with the stand-in (an older record): nothing to check the finding against, so it blocks
    assert _graded(GAP, _coverage("stand_in", NAMED_SUBJECT, names=None))["severity"] == "major"


@pytest.mark.parametrize("issue", [
    # M2 (2026-12-18 ruling): a marked finding that compares or names what the line names still blocks
    f"{video_qa.STAND_IN_PREFIX} a general view; a viewer might think this is the Monkey.",
    f"{video_qa.STAND_IN_PREFIX} a general view of the plain rather than the Monkey.",
    f"{video_qa.STAND_IN_PREFIX} a frontal view of a colossus, not the southern colossus.",
    f"{video_qa.STAND_IN_PREFIX} a general view of the site; the line is about the winter solstice.",
    f"{video_qa.STAND_IN_PREFIX} a site plan with a printed legend.",
    f"{video_qa.STAND_IN_PREFIX} a general view, its label in German.",
])
def test_a_marked_finding_that_compares_names_or_sees_text_still_blocks(issue):
    assert _graded(issue, _coverage("stand_in", NAMED_SUBJECT))["severity"] == "major"


@pytest.mark.parametrize("issue", [
    MODEL_RATHER,                      # production wording with no prefix: the judge's own finding (fff5c5f6: info)
    "Shows the Hummingbird geoglyph rather than the Monkey geoglyph named in the narration.",
    "The picture shows the entrance building instead of the Holy of Holies facade.",
    f"{video_qa.STAND_IN_PREFIX} shows a T-pillar enclosure; a viewer could take it for the Vulture Stone.",
    f"{video_qa.STAND_IN_PREFIX} the enclosure appears to be the Vulture Stone rather than a general view.",
    f"{video_qa.STAND_IN_PREFIX} the pillar resembles the Vulture Stone rather than the line's carving.",
    f"{video_qa.STAND_IN_PREFIX} presenting the Pantheon as the Baths of Caracalla rather than a general view.",
    f"{video_qa.STAND_IN_PREFIX} continues showing the entrance building from beat 6 rather than the facade.",
])
def test_a_finding_without_the_mark_or_with_a_wrong_or_misleading_picture_blocks_a_stand_in(issue):
    assert _graded(issue, _coverage("stand_in", NAMED_SUBJECT))["severity"] == "major"


@pytest.mark.parametrize("issue", [
    TEXT_PANEL,                                                                     # text in the picture
    "It shows a different site rather than the Holy of Holies.",                    # a wrong subject named outright
    "The chamber could be mistaken for the Holy of Holies itself.",                 # could pass for the named thing
    "The entrance photo is shown again: a repeat of beat 3.",                       # a repeat
    "A watermark sits in the corner rather than a clean frame.",                    # a defect
])
def test_on_a_declared_stand_in_a_wrong_misleading_defective_or_repeated_picture_still_blocks(issue):
    assert _graded(issue, _coverage("stand_in", NAMED_SUBJECT))["severity"] == "major"


def test_undeclared_beats_are_graded_as_before():
    assert _graded(MODEL_RATHER, _coverage("exact", NAMED_SUBJECT))["severity"] == "major"
    assert _graded(MODEL_RATHER, _coverage("detail_crop", KIND_OF_THING))["severity"] == "major"
    assert _graded(MODEL_RATHER, _coverage("graphic", NAMED_SUBJECT))["severity"] == "major"
    assert _graded(MODEL_RATHER, _coverage("stand_in", NAMED_SUBJECT), severity="critical")["severity"] == "critical"


def test_the_downgrade_cap_holds_for_stand_ins():
    rows = video_qa.coverage_severity([{"beat": b, "severity": "major", "issue": GAP} for b in (3, 5, 7)],
                                      _coverage("stand_in", NAMED_SUBJECT, beats=(3, 5, 7)))
    assert all(r["severity"] == "major" and r["coverage_ceiling"] for r in rows)


def test_a_stand_in_the_judge_marks_as_only_that_gap_is_not_withdrawn_from_the_re_plan(tmp_path):
    scenes = [tmp_path / f"{i:02d}_commons.jpg" for i in range(1, 10)]
    fit_report = {"stand_in": [{"beat": 7, "to": "07_commons.jpg", "names": NAMES}]}
    def finding(beat, text):
        return SimpleNamespace(beat=beat, issue=text)
    assert scene_planner.declared_stand_ins(fit_report, [finding(7, GAP)], scenes) == {7}
    assert scene_planner.declared_stand_ins({"stand_in": [{"beat": 7, "to": "07_commons.jpg"}]},
                                            [finding(7, GAP)], scenes) == set()     # no names recorded
    assert scene_planner.declared_stand_ins(fit_report, [finding(7, GAP), finding(7, TEXT_PANEL)], scenes) == set()
    assert scene_planner.declared_stand_ins(fit_report, [finding(7, MODEL_RATHER)], scenes) == set()
    assert scene_planner.declared_stand_ins(fit_report, [finding(5, GAP)], scenes) == set()
    assert scene_planner.declared_stand_ins({}, [finding(7, GAP)], scenes) == set()


def test_a_stand_in_counts_only_while_its_beat_still_shows_it_after_a_remap(tmp_path):
    """A hold or re-plan renumbers the beats and may put another picture where the stand-in was: the judge is told and
    the withdrawal guard spares only a beat that still shows it (on fff5c5f6 any row's beat number was taken)."""
    report = {"stand_in": [{"beat": 3, "to": "x.jpg", "names": NAMES}], "unshown": [], "tiers": []}
    moved = scene_planner.remap_beats(report, [0, 1, 1, 2])
    assert moved["stand_in"] == [{"beat": 2, "to": "x.jpg", "names": NAMES}]
    assert scene_planner.stand_in_beats(moved, [tmp_path / "a.jpg", tmp_path / "x.jpg", tmp_path / "c.jpg"]) == {2}
    replaced = [tmp_path / "a.jpg", tmp_path / "y.jpg", tmp_path / "c.jpg"]
    assert scene_planner.stand_in_beats(moved, replaced) == set()
    assert scene_planner.declared_stand_ins(moved, [SimpleNamespace(beat=2, issue=GAP)], replaced) == set()
    assert scene_planner.stand_in_beats(report, [tmp_path / "a.jpg"]) == set()         # a beat past the end


# ------------------------------------------------------------------ the run's looks
@pytest.mark.parametrize("width, height", [(1080, 1920), (1920, 1080)])
@pytest.mark.parametrize("found", [True, False])
def test_fruitless_beats_never_leave_a_later_beat_unjudged(tmp_path, monkeypatch, width, height, found):
    """12 beats; nothing shows beats 2-4. Later beats either have a photo found for their very line (found) or show
    nothing at all. On fff5c5f6 the searches of the fruitless beats spent the looks: in a Reel beats 6-12 were never
    judged (found), in 16:9 beats 9-12 (nothing found)."""
    monkeypatch.setattr(config, "VIDEO_WIDTH", width)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", height)
    records = [(f"Site photo {i + 1}.jpg", "A carved chamber inside the site.", "yes", True) for i in range(32)]
    paths = make_set(tmp_path / "topic", records)
    beats = [{"start": 4.0 * i, "end": 4.0 * (i + 1), "text": f"Line number {i + 1} says thing {i + 1}."}
             for i in range(12)]
    line_beat, fits = {}, set()
    if found:
        for k in range(4, 12):
            line_beat[paths[12 + k - 4]] = k + 1
            fits.add((paths[12 + k - 4].name, beats[k]["text"]))
    asked = set()

    def look(path, query, size=512, ask=None, **_k):
        line = next((b["text"] for b in beats if b["text"] in str(query)), "")
        asked.add((Path(path).name, line))
        ok = (Path(path).name, line) in fits
        return {"checked": True, "shows": ok, "burned_in_text": False,
                "reason": "it" if ok else "not that", "intruder": "none", "line": "fits" if ok else "against",
                "something_to_see": True, "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)
    out, report = scene_planner.fit_to_lines(beats, list(paths[:12]), list(paths), "the site", line_beat=line_beat,
                                             max_calls=30, swaps=3, work_dir=tmp_path / "run")
    assert report["judged"] <= 30
    for k in range(1, 12):                       # every photo beat's own picture was judged
        assert (paths[k].name, beats[k]["text"]) in asked, k + 1
    if found:
        assert report["fits"] == list(range(5, 13)) and not report["stopped"]


# ------------------------------------------------------------------ the repair loop (M4)
def test_a_graded_stand_in_sends_no_gap_to_the_repair_loop(tmp_path):
    """A declared stand-in the check graded as one is no gap: no gap search, withdrawal or re-plan for it. Any other
    finding, and every finding on an undeclared beat, reaches the loop as before."""
    from src import beat_images
    from src.models import QAIssue, QAReport
    scenes = [tmp_path / f"{i:02d}_commons.jpg" for i in range(1, 10)]
    fit_report = {"stand_in": [{"beat": 7, "to": "07_commons.jpg", "names": NAMES}]}
    wrong = "The picture shows a modern car park instead of the burial chamber the narration describes."
    qa = QAReport(summary="", issues=[QAIssue(beat=7, severity="major", issue=GAP),
                                      QAIssue(beat=4, severity="major", issue=wrong)])
    fixed = scene_planner.without_declared(qa, fit_report, scenes)
    assert beat_images.mismatched_beats(fixed) == [4] and "Beat 7" not in beat_images.picture_issues(fixed)
    assert len(qa.issues) == 2                                             # the card and the release gate keep it
    blocked = QAReport(summary="", issues=[QAIssue(beat=7, severity="major", issue=MODEL_RATHER)])
    assert scene_planner.without_declared(blocked, fit_report, scenes) == blocked
    assert scene_planner.without_declared(qa, {}, scenes) == qa            # nothing declared: exactly as before
    assert scene_planner.without_declared(None, fit_report, scenes) is None


# ------------------------------------------------------------------ 2026-12-18 rulings on candidates
@pytest.mark.parametrize("line", [
    "The carved doorway of the Holy of Holies mimics a temple front.",
    "Its porch faces the rising sun.",
])
@pytest.mark.parametrize("visual", [NAMED_SUBJECT, KIND_OF_THING])
def test_a_line_naming_a_front_never_takes_another_front(tmp_path, visual, line):
    pool = make_set(tmp_path / "topic", [("Hero.jpg", "Hero.", "yes", True), HYPOGEUM[ENTRANCE][:2] + ("yes", True)])
    assert scene_planner._stand_in(1, line, [pool[0], pool[0]], pool[1:], [], visual, None, SUBJECT) is None
    other = "The rock was cut by hand over many generations."
    if visual == NAMED_SUBJECT:     # the same view is a stand-in for a line that names no front
        assert scene_planner._stand_in(1, other, [pool[0], pool[0]], pool[1:], [], visual, None, SUBJECT) == pool[1]


def test_a_hyphenated_word_names_its_parts(tmp_path):
    """"Pillar 43" refuses "T-pillars" views (Göbekli 01/05) and keeps the aerial layout."""
    pool, got = _named_stand_in(tmp_path, GOBEKLI[:1] + GOBEKLI[2:], "Pillar 43, the Vulture Stone, shows a vulture "
                                "holding a disc.", "Göbekli Tepe Enclosure D")
    assert got == pool[2]


ROMAN_SET = [("Pantheon, Roma, LZ, IT.jpg",
              "Exterior view of the Pantheon in Rome, though tourists in the foreground are prominent.", "yes", True),
             ("Rome-Pantheon-Interieur1.jpg",
              "Wide view of the Pantheon interior showing the walls and the springing concrete dome.", "yes", True)]
GOL_SET = [("Interior of Gol Gumbaz building in Vijaypura, Karnataka 04.jpg",
            "Wide interior view of the tomb chamber and interlocking vaulting arches", "yes", True)]


def test_a_kind_of_thing_line_never_gets_a_different_named_structure(tmp_path):
    """M3: a harbour line of Roman concrete (a topic that is not one site) never takes the Pantheon; a topic's own
    site views, where a title only says where it was taken, still stand in."""
    pool = make_set(tmp_path / "rome", [("Hero.jpg", "Hero.", "yes", True)] + ROMAN_SET)
    line = "Roman harbour piers have stood in seawater for two thousand years."
    assert scene_planner._stand_in(1, line, [pool[0], pool[0]], pool[1:], [], KIND_OF_THING, None,
                                   "The Mystery of Roman Self-Healing Concrete") is None
    pool = make_set(tmp_path / "gol", [("Hero.jpg", "Hero.", "yes", True)] + GOL_SET)
    assert scene_planner._stand_in(1, "Sound carries around the gallery.", [pool[0], pool[0]], pool[1:], [],
                                   KIND_OF_THING, None, "The Whispering Gallery of Gol Gumbaz") == pool[1]


@pytest.mark.parametrize("n, k", [(10, 2), (11, 2), (11, 4), (13, 6)])
def test_an_early_beat_still_finds_the_photo_that_shows_its_line_in_a_long_reel(tmp_path, monkeypatch, n, k):
    """N1 (review, 2026-12-18): c5176c55 kept 1 + swaps looks for every later photo beat, so in a 10-13 beat Reel an
    early beat's search never asked about the photo that shows its line (held, the gate stopped the run; or Hal's
    plan stood in) with half the run's looks unspent. One look per later beat (08b5e5be) and `swaps` in all."""
    records = [(f"Site photo {i + 1}.jpg", "A carved chamber inside the site.", "yes", True) for i in range(n + 8)]
    pool = make_set(tmp_path / "topic", records)
    line = "The engineers tuned the gallery deliberately."
    beats = [{"start": 4.5 * i, "end": 4.5 * (i + 1), "text": f"Line for beat {i + 1} about the dome."}
             for i in range(n)]
    beats[k] = {**beats[k], "text": line, "visual": KIND_OF_THING}
    shower = pool[n + 3 + 2]                       # past the first `swaps` unused photos
    looks(monkeypatch, line, {shower.name})
    out, report = scene_planner.fit_to_lines(beats, list(pool[:n]), pool, "the site", work_dir=tmp_path / "run")
    assert out[k] == shower and k + 1 in report["fits"] and not report.get("stand_in")
    assert set(range(2, n + 1)) <= set(report["fits"])          # every later beat judged


@pytest.mark.parametrize("width, height", [(1080, 1920), (1920, 1080)])
def test_a_second_pass_still_repairs_the_later_beats(tmp_path, monkeypatch, width, height):
    """N2 (review, 2026-12-18): on a second pass every pick has a cached verdict, most of them "does not fit". 34ca5040
    kept nothing back for a later beat with any cached verdict, so beats 2-4 spent all the looks and beats 5-12 kept
    their wrong picks although a photo had been fetched for each of their lines. Only a cached fit needs nothing."""
    monkeypatch.setattr(config, "VIDEO_WIDTH", width)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", height)
    n = 12
    paths = make_set(tmp_path / "topic", [(f"Site photo {i + 1}.jpg", "A carved chamber inside the site.", "yes", True)
                                          for i in range(n + 4 + 8 + 8)])
    beats = [{"start": 4.0 * i, "end": 4.0 * (i + 1), "text": f"Line number {i + 1} says thing {i + 1}."}
             for i in range(n)]
    scenes, spare, fetched, other = paths[:n], paths[n:n + 4], paths[n + 4:n + 12], paths[n + 12:]
    fits = {(fetched[k - 4].name, beats[k]["text"]) for k in range(4, n)}

    def look(path, query, size=512, ask=None, **_k):
        line = next((b["text"] for b in beats if b["text"] in str(query)), "")
        ok = (Path(path).name, line) in fits
        return {"checked": True, "shows": ok, "burned_in_text": False,
                "reason": "it" if ok else "not that", "intruder": "none", "line": "fits" if ok else "against",
                "something_to_see": True, "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)
    scene_planner.fit_to_lines(beats, list(scenes), list(scenes) + spare, "the site", work_dir=tmp_path / "run1")
    line_beat = {fetched[k - 4]: k + 1 for k in range(4, n)}
    out, report = scene_planner.fit_to_lines(beats, list(scenes), list(scenes) + spare + other + fetched, "the site",
                                             line_beat=line_beat, work_dir=tmp_path / "run2")
    assert report["fits"] == list(range(5, 13)) and [out[k] for k in range(4, n)] == fetched


# Production records, 18 Dec 2026 (host copies where production has one): the topic's own site views a kind-of-thing
# line may take, and the named structures it may not. (title, the photo review's reason, description)
OWN_VIEWS = [
    ("The Kailasa Temple Monolith", "India",
     "Kailasa Temple Cave 16 Hindu Cave Ellora Caves India - panoramio (4).jpg",
     "Broad view of the monolithic structures, pillars, and rock-cut pit of the Kailasa temple complex.",
     "Kailasa Temple Cave 16 Hindu Cave Ellora Caves India"),
    ("The Kailasa Temple Monolith", "India", "Ellora Caves, India, Kailash Temple, Majestic Interior.jpg",
     "Shows the opposite corridor view of the plinth elephants and rock-cut galleries.",
     "Kailasanatha temple is a megalith carved out of one single basalt rock."),
    ("The Wieliczka Underground Salt Cathedral", "Poland", "Wieliczka, St Kingas Chapel (6467348331).jpg",
     "Elevated view of St. Kinga's Chapel with its salt crystal chandeliers.", "Wieliczka, St Kinga's Chapel"),
    ("The Wieliczka Underground Salt Cathedral", "Poland", "Salzbergwerk Wieliczka-38-Kirche-2014-gje.jpg",
     "Underground wooden chapel chamber in the Wieliczka mine complex.", "Wieliczka salt mine in Poland"),
    ("The Whispering Gallery of Gol Gumbaz", "Karnataka India",
     "Gol Gumbaz, the mausoleum of Mohammed Adil Shah, in Vijaypura 01.jpg",
     "Front exterior view of Gol Gumbaz mausoleum", ""),
    ("The Amber Room Heist", "Russia", "Russland - St. Petersburg - Das Bernsteinzimmer - Panorama.jpg",
     "Panoramic view of the reconstructed Amber Room.", ""),
    ("Göbekli Tepe: The 11,000-Year-Old Sanctuary", "Turkey", "Göbeklitepe Ören Yeri 2023.jpg",
     "Exterior wide view of the modern tensile membrane canopy covering the excavation site.", ""),
    ("The Hypogeum of Hal Saflieni", "Malta", "Hal Saflieni Hypogeum – Middle Level – The Central Chamber.jpg",
     "Clear view of the carved architectural features in the Central Chamber.",
     "Hal Saflieni Hypogeum – Middle Level – The Central Chamber"),
    # P1 (review, 2026-12-18): a record whose subject is the topic's own keeps it, whatever else it names
    ("The Whispering Gallery of Gol Gumbaz", "Karnataka Karnataka India",
     "Gol Gumbaz, the mausoleum of Mohammed Adil Shah, in Vijaypura 01.jpg",
     "Shows the exterior of Gol Gumbaz rising behind the Naqqar Khana (gateway building).",
     "Gol Gumbaz, the mausoleum of Mohammed Adil Shah, in Vijaypura"),
    ("The Singing Colossi of Memnon", "Luxor Upper Egypt Egypt", "Memnon 08.jpg",
     "Clear frontal shot of the northern 'singing' colossus, clearly displaying the Roman-era reconstructed upper "
     "blocks.", "Der nördliche der Memnonkolosse in Theben-West (bei Luxor), Ägypten"),
    ("The Singing Colossi of Memnon", "Luxor Upper Egypt Egypt", "Memnon 32.jpg",
     "Clear, sharp view of the northern colossus (the singing colossus), clearly displaying the upper sandstone "
     "tiers added during the Roman-era repair by Septimius Severus.",
     "Der nördliche der Memnonkolosse in Theben-West (bei Luxor), Ägypten"),
    ("The Singing Colossi of Memnon", "Luxor Upper Egypt Egypt", "Memnon kolosserne - panoramio.jpg",
     "Good wide establishing view showing both Colossi of Memnon with the Theban hills in the background.",
     "Memnon kolosserne"),
    ("The Hypogeum of Hal Saflieni", "Paola Southern Harbour Malta",
     "Richard Ellis, Hal Saflieni Hypogeum (one of the painted rooms).jpg",
     "Historic archival photograph by Richard Ellis showing the decorated chamber.",
     "Richard Ellis, Hal Saflieni Hypogeum (one of the painted rooms)"),
    ("The Hypogeum of Hal Saflieni", "Paola Southern Harbour Malta",
     "Richard Ellis, Hal Saflieni Hypogeum (passage in lower storey).jpg",
     "Historic archival photograph by Richard Ellis showing a passage in the lower storey.",
     "Richard Ellis, Hal Saflieni Hypogeum (passage in lower storey)"),
    ("The Wieliczka Underground Salt Cathedral", "Poland", "Kopalnia soli Wieliczka (3790545944).jpg",
     "Shows a timber-supported tunnel in the mine, providing context for the underground complex.",
     "In the famous Salt mines of village Wieliczka near the Polish city Cracow... Kopalnia soli Wieliczka"),
]
OTHER_STRUCTURES = [
    ("The Mystery of Roman Self-Healing Concrete", "Rome Lazio Italy",
     "Pantheon (Rome) - Dome interior (11640909363).jpg",
     "View looking through the monumental bronze entrance doors toward the illuminated concrete dome.",
     "Pantheon (Rome) - Dome interior"),
    ("The Mystery of Roman Self-Healing Concrete", "Rome Lazio Italy",
     "Pantheon Rome, from a series depicting (reconstructed) buildings from Roman antiquity.jpg",
     "16th-century engraving depicting the exterior structure and dome of the Pantheon.", "ca. 1530-50, Engraving"),
    # P1 (review, 2026-12-18): the repo's records, whose topic words ("Roman concrete", "Romanae") describe the
    # Pantheon; e3d29eb9 took them as naming the topic
    ("The Mystery of Roman Self-Healing Concrete", "Rome Lazio Italy", "Pantheon (31480247997).jpg",
     "Shows the exterior of the Pantheon, the world's largest unreinforced concrete dome and prime example of Roman "
     "concrete engineering.",
     "We were blown about on a rainy, stormy day in Rome. This was a great place to visit, and feel safe taking "
     "refuge. The Colosseum was closed due to high winds.\nPantheon\nBuilt in113–125 AD (current building)"),
    ("The Mystery of Roman Self-Healing Concrete", "Rome Lazio Italy",
     "Reconstruction of the Pantheon in Rome, seen from the side, cut away to reveal the interior (The Met 399993)",
     "16th-century architectural cutaway engraving showing the Pantheon's famous Roman concrete dome.",
     "1553, Engraving, Drawings and Prints"),
    ("The Mystery of Roman Self-Healing Concrete", "Rome Lazio Italy",
     'The Pantheon, broken away to show the interior, from "Speculum Romanae Magnificentiae" (The Met 403182)',
     "Clear 1553 engraving cutaway displaying the concrete dome structure and interior of the Pantheon.",
     "1553, Engraving, Drawings and Prints"),
]
KIND_LINE = "Workers shaped every surface by hand."
HARBOUR_LINE = "Modern concrete crumbles within decades, yet ancient Roman harbors endure two millennia."


def _record(title, seen, description):
    return {"title": f"File:{title}", "description": description, "vision_review": {"reason": seen}}


@pytest.mark.parametrize("subject, places, title, seen, description", OWN_VIEWS)
def test_a_kind_of_thing_line_may_take_the_topics_own_site_view(subject, places, title, seen, description):
    """T1 (review, 2026-12-18): 34ca5040 refused these for their titles' place, person, foreign and file words."""
    assert not scene_planner._names_another(_record(title, seen, description), KIND_LINE, subject, places)


@pytest.mark.parametrize("subject, places, title, seen, description", OTHER_STRUCTURES)
def test_a_kind_of_thing_line_never_takes_another_named_structure(subject, places, title, seen, description):
    for line in (KIND_LINE, HARBOUR_LINE):
        assert scene_planner._names_another(_record(title, seen, description), line, subject, places)


def test_a_line_naming_one_feature_never_takes_another_named_one():
    hummingbird = _record("Nazca Lines Hummingbird.jpg",
                          "Wide aerial view showing the Hummingbird geoglyph together with adjacent trapezoid lines.",
                          "Nazca Lines, hummingbird")
    assert scene_planner._names_another(hummingbird, "Few visitors ever see the Monkey from the ground.",
                                        "The Nazca Lines", "Nazca Peru")
    assert not scene_planner._names_another(hummingbird, "The Hummingbird's beak points to the solstice sunrise.",
                                            "The Nazca Lines", "Nazca Peru")
