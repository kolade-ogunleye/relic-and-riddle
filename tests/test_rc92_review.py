"""rc92 graphics: the independent review's findings, each held by a test that failed before its fix."""
import contextlib
import json
from pathlib import Path

import pytest
from omission_ledger import omission_ledger
from PIL import Image

from src import beat_cues, figure_gate, geo, graphic_match, graphics, map_card, multi_format, number_card, scene_planner

pytestmark = pytest.mark.usefixtures(omission_ledger.__name__)      # the ledger round each test, as make_all opens it

TURKEY = {"label": "Derinkuyu", "country": "Turkey", "lat": 38.37, "lon": 34.73, "approximate": False}


def said(text: str, start: float = 0.0, step: float = 0.4) -> list[dict]:
    return [{"word": w, "start": round(start + k * step, 3), "dur": step - 0.05} for k, w in enumerate(text.split())]


@pytest.fixture
def small_world(monkeypatch):
    from surface_registry import _synthetic_geo
    for mod, name, value in _synthetic_geo():
        monkeypatch.setattr(mod, name, value)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)


# ------------------------------------------------------------------------------------- 1. the carousel's map slide
def test_the_map_slide_draws_the_locator_never_the_reels_card(tmp_path, monkeypatch, small_world):
    """The slide is cut about a pin at the poster's centre with its name over it: the Reel's card cut its name off."""
    clip = tmp_path / "graphics" / "graphic_map.mp4"
    with graphics.poster_only():
        graphics.render_map(TURKEY, clip, 1080, 1920)
    reel = clip.with_suffix(".jpg")
    assert json.loads(Path(f"{clip}.layout.json").read_text("utf-8"))["form"] == "card"
    assert graphics.poster_current(reel)
    Path(f"{clip}.lineage.json").write_text(json.dumps({"settings": {"inputs": {"place": TURKEY}}}), "utf-8")
    kind, poster = multi_format.diagram_poster(tmp_path)
    assert (kind, poster) == ("map", reel)
    slide, why = multi_format.current_poster(tmp_path, poster, {})
    assert slide is not None and slide != reel and "redrawn" in why
    drawn = slide.with_suffix(".mp4")
    assert json.loads(Path(f"{drawn}.layout.json").read_text("utf-8")).get("form") != "card"
    assert Path(f"{drawn}{graphics.LABEL_MASKS}").is_file()                   # the slide measures its labels again
    with Image.open(slide) as im:
        assert im.size == (1080, 1920)
    monkeypatch.setattr(graphics, "render_locator", lambda *a, **k: pytest.fail("drawn once, then kept"))
    assert multi_format.current_poster(tmp_path, poster, {})[0] == slide


# --------------------------------------------------------------- 2. an approved storyboard's graphic is the operator's
def _storyboard(tmp_path, monkeypatch, cards, lines, at):
    """plan_scenes over an approved storyboard whose line `at` shows the number card."""
    numbers = {"builder": "numbers", "payload": {"stat_cards": cards}}
    monkeypatch.setattr(graphic_match, "_declaration", lambda p: numbers
                        if Path(p).stem == "graphic_numbers" else {})
    clip = tmp_path / "graphics" / "graphic_numbers.mp4"
    clip.parent.mkdir()
    clip.write_bytes(b"x")
    Image.new("RGB", (64, 64)).save(clip.with_suffix(".jpg"))
    stills = []
    for i in range(8):
        stills.append(tmp_path / "t" / f"s{i}.jpg")
        stills[-1].parent.mkdir(exist_ok=True)
        Image.new("RGB", (64, 64), (i * 20, 90, 90)).save(stills[-1])
    board = [{"text": line, "file": clip.name if k == at else f"s{k + 3}.jpg"} for k, line in enumerate(lines)]
    (tmp_path / "t" / "storyboard.json").write_text(json.dumps(board), "utf-8")
    words = said(" ".join(lines))
    beats = scene_planner.segment_beats(words, words[-1]["start"] + 0.6)
    scenes, durations, notes = scene_planner.plan_scenes(beats, [*stills, clip])
    assert notes == scene_planner.STORYBOARD_NOTES
    return clip, scenes, durations, beats, words


LINES = ["People carved this place out of rock long ago.", "Then the shaft goes on down for 180 feet.",
         "The city held many families and their animals below it."]


def test_an_approved_graphic_stays_where_its_line_says_it_and_the_card_says_what_is_short(tmp_path, monkeypatch):
    cards = [{"value": "180 ft", "label": "Depth of the shaft"}]
    clip, scenes, durations, beats, words = _storyboard(tmp_path, monkeypatch, cards, LINES, 1)
    at = scenes.index(clip)
    assert "180" in beats[at]["text"] and not graphic_match.carries(clip, beats[at])        # said as the beat ends
    asked = []
    monkeypatch.setattr(graphics, "make_all", lambda p, t, w, beat=None, **k: asked.append(beat) or [])
    payload = {"stat_cards": cards, "scene_plan_note": "before"}
    kept, rows = graphics.draw_for_beats(scenes, durations, sum(durations), words, payload, {}, tmp_path / "graphics")
    assert kept[at] == clip and rows[0]["why"]
    first, second = payload["scene_plan_note"].splitlines()
    assert first == "before" and "approved storyboard" in second and f"beat {at + 1}" in second


# ----------------------------------------------------------------------------- 4. a number is a fact only with its noun
@pytest.mark.parametrize(("value", "label", "text", "at"), [
    ("About 180 ft", "Depth of the shaft", "The city held 180 rooms for families and their animals below.", None),
    ("80% copper", "Share", "a force of 80 men poured it", None),
    ("30 miles", "Longest line", "it is 30 metres wide", None),
    ("73 days", "Siege", "and 73 men held it", None),
    ("73 days", "Siege", "and 73 men held it for 73 days before", 6),         # the mention with its own unit
    ("About 180 ft", "Depth", "it goes down 180 feet to the well", 3),
    ("80 percent", "Survival rate", "climbing over time to 80% of patients", 4),
    ("Est. 144 ft (44 m)", "Dome", "under a 144-foot dome", 2),
    ("7,000", "Estimated human remains", "held approximately 7,000 individuals", 2),
    ("2,670", "Narrative relief panels", "surveys count 2,670 reliefs and panels", 2),
    ("36", "Chambers", "after 36 years the roof fell", None),
    ("180 ft", "Depth of the shaft", "a wall 180 feet long runs beside it", None),
    ("137 ft", "Length of the obelisk", "the trench is 137 feet deep there", None),
    ("180 ft", "Depth of the shaft", "it falls to a depth of 180 feet there", 6),
    ("180 ft", "Depth of the shaft", "the shaft drops 180 feet to the water", 3),
    ("Thousands", "Statues remaining", "Thousands of men worked there", None),
    ("Some two millennia", "Age", "Two thousand years later it stands", 0),
    ("Nearly 1,090 to 1,168 tonnes", "Weight", "from nearly 1,090 tonnes to 1,168", 2),
])
def test_a_figure_is_cued_only_where_its_own_fact_is_said(value, label, text, at):
    words = said(text)
    got = beat_cues.said_at(value, beat_cues.Beat.cut(words, 0.0, len(words) * 0.4), label)
    assert got == (None if at is None else pytest.approx(at * 0.4))


def test_the_label_may_be_said_before_the_cut_in_the_same_sentence():
    words = said("Rockwell hardness of the blades ran high, at a range of 62 to 67 overall. Then 62 to 67 men")
    cards = [{"value": "62 to 67", "label": "Rockwell hardness"}]
    assert beat_cues.said_at(cards[0]["value"], beat_cues.Beat.cut(words, 4.0, 2.0), cards[0]["label"]) is not None
    assert beat_cues.said_at(cards[0]["value"], beat_cues.Beat.cut(words, 6.0, 2.0), cards[0]["label"]) is None


# ----------------------------------------------------------------- 5. the map stands where its place is named, or next
def _map_on(monkeypatch, place, text):
    monkeypatch.setattr(graphic_match, "_declaration", lambda p: {"builder": "map", "place": place})
    words = said(text)
    beats = scene_planner.segment_beats(words, words[-1]["start"] + 0.6)
    return scene_planner.map_beat(beats, Path("graphic_map.mp4")), beats


ASWAN = {"label": "Unfinished Obelisk", "city": "Aswan", "region": "Upper Egypt", "country": "Egypt"}


def test_a_place_the_hook_names_is_shown_on_the_first_beat_from_ten_seconds(monkeypatch):
    """rc104: never on the beat after the hook (3 to 5 s in production); the first beat that starts at or after 10 s
    shows the place the narration named before it."""
    at, beats = _map_on(monkeypatch, ASWAN, "Why was the greatest obelisk of Aswan abandoned in its bed? Workers cut "
                        "deep trenches around it by hand for months. Then they burned and wedged away the upper rock. "
                        "A crack ran through the granite. So the carvers walked away from it.")
    first = next(k for k, b in enumerate(beats) if b["start"] >= 10.0)
    assert at == first > 1 and "Aswan" in beats[0]["text"] and all("Aswan" not in b["text"] for b in beats[1:])
    plan = beat_cues.plan("map", ASWAN, beat_cues.Beat.of(beats[at]))
    assert plan.holds and plan.place == {"name": "Aswan", "level": "city"}
    assert not beat_cues.plan("map", ASWAN, beat_cues.Beat.of(beats[1])).holds
    short, _ = _map_on(monkeypatch, ASWAN, "Why was the greatest obelisk of Aswan abandoned in its bed? Workers cut "
                       "deep trenches around it by hand for months.")
    assert short is None                                    # no beat from 10 s on: no map


def test_no_other_beat_takes_the_map_by_a_word_it_shares(monkeypatch):
    at, _ = _map_on(monkeypatch, ASWAN, "Why was the greatest obelisk ever begun abandoned in its bed? Workers cut "
                    "deep trenches around it by hand for months. Then they burned and wedged away the upper rock.")
    assert at is None
    old_city = {"label": "Damascus Old City", "country": "Syria"}
    at, _ = _map_on(monkeypatch, old_city, "What gave the old blades their famous pattern for so long? Tiny bands "
                    "refined the structure of Damascus steel, layer by layer in the forge.")
    assert at is None
    at, _ = _map_on(monkeypatch, old_city, "Damascus steel is a crucible steel forged in the Near East for blades. Its "
                    "surface shows bands that look like flowing water, and the smiths kept the secret.")
    assert at is None


# --------------------------------------------------------------------- 6. a figure that misses narrowly is still shown
def test_a_card_is_read_as_it_is_drawn_and_never_cut_to_fit_its_beat():
    words = said("By one estimate the city extends to a depth of about 280 feet, far below", step=0.35)
    beat = beat_cues.Beat.cut(words, 0.0, 6.2)
    plan = beat_cues.plan("numbers", [{"value": "About 280 ft (85 m)", "label": "Estimated depth"}], beat)
    assert plan.holds                                          # the bracket and "Estimated" are not on the card
    long = [{"value": "About 280 ft", "label": "Depth of the lowest hall at the foot of the great northern shaft"}]
    assert "read by" in beat_cues.plan("numbers", long, beat).why       # QF-23: the photograph, not half a fact


def test_the_review_card_names_a_lead_figure_no_graphic_shows(tmp_path, monkeypatch):
    words = said("The city goes down to a depth of 280 feet. Nobody has seen its lowest hall since then at all")
    payload = {"stat_cards": [{"value": "280 ft", "label": "Depth"}]}
    photo, clip = tmp_path / "a.jpg", tmp_path / "graphic_numbers.mp4"
    graphics.draw_for_beats([photo, photo], [4.4, 3.2], 7.6, words, payload, {}, tmp_path)
    assert "280 FT (Depth)" in payload["scene_plan_note"]
    monkeypatch.setattr(graphics, "make_all", lambda *a, **k: [clip])
    monkeypatch.setattr("src.lineage.record_derivation", lambda *a, **k: None)
    shown = {"stat_cards": payload["stat_cards"]}
    graphics.draw_for_beats([clip, photo], [6.0, 1.6], 7.6, words, shown, {}, tmp_path)
    assert "scene_plan_note" not in shown


# ------------------------------------------------------------------------- 7. a clip is drawn whole once: for its beat
EVENTS = [{"year": -500, "approximate": True, "label": "Begins"}, {"year": 500, "approximate": True, "label": "Ends"},
          {"year": 1994, "approximate": False, "label": "Listed"}]
PAYLOAD = {"stat_cards": [{"value": "72", "label": "Openwork stupas"}], "timeline": EVENTS,
           "narration_script": "From about 500 BC to about AD 500. Listed in 1994.",
           "scale_fact": {"value": 280, "unit": "ft", "dimension": "depth", "subject": "City", "approximate": False},
           "cross_section": {"subject": "City", "levels": [{"depth_ft": 20, "label": "Stables"},
                                                          {"depth_ft": 280, "label": "Well"}], "total_depth_ft": 280}}


def test_before_the_plan_a_reels_graphic_is_its_resting_frame_and_the_documentarys_a_whole_clip(tmp_path, monkeypatch):
    drawn = {}

    def encode(frames, out, n, width=1080, height=1920):
        kept = [f.copy() for f in frames]
        drawn.setdefault((width, out.stem), []).append(len(kept))
        out.parent.mkdir(parents=True, exist_ok=True)
        kept[-1].save(out.with_suffix(".png"))
        kept[-1].save(out.with_suffix(".jpg"))
        out.write_bytes(b"clip")
        return out
    monkeypatch.setattr(graphics, "_encode", encode)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
    monkeypatch.setattr(graphics, "VIDEO_FPS", 2)
    monkeypatch.setattr("src.card_composition.make_all", lambda *a, **k: [])
    graphics.make_all(PAYLOAD, {}, tmp_path / "reel")
    names = ("graphic_numbers", "graphic_timeline", "graphic_scale", "graphic_section")
    assert {k: v for k, v in drawn.items() if k[0] == 1080} == {(1080, name): [1] for name in names}
    with monkeypatch.context() as whole_clips:
        whole_clips.setattr(graphics, "resting_only", contextlib.nullcontext)
        graphics.make_all(PAYLOAD, {}, tmp_path / "whole")
    for name in names:                                            # the frame at rest is the whole clip's last frame
        with Image.open(tmp_path / "whole" / f"{name}.png") as whole, \
                Image.open(tmp_path / "reel" / f"{name}.png") as one:
            same = whole.tobytes() == one.tobytes()
        assert drawn[(1080, name)] == [1, 12] and same, name
    drawn.clear()
    graphics.make_all({"timeline": EVENTS}, {}, tmp_path / "film", width=1920, height=1080)
    assert drawn == {(1920, "graphic_timeline"): [12]}


def test_a_graphic_whose_beat_draw_fails_is_drawn_whole_as_designed(tmp_path, monkeypatch):
    words = said("The city goes down to a depth of 280 feet. Nobody has seen it")
    asked = []

    def make(payload, topic, work, beat=None, beat_refused=None, **k):
        asked.append(beat[2])
        return [] if beat[2] else [tmp_path / "retimed" / "graphic_numbers.beat1.mp4"]
    monkeypatch.setattr(graphics, "make_all", make)
    monkeypatch.setattr("src.lineage.record_derivation", lambda *a, **k: None)
    scenes, rows = graphics.draw_for_beats([tmp_path / "graphic_numbers.mp4"], [6.0], 6.0, words,
                                           {"stat_cards": [{"value": "280 ft", "label": "Depth"}]}, {}, tmp_path)
    assert len(asked) == 2 and asked[1] is None and scenes[0].parent.name == "retimed" and rows[0]["why"]


# ----------------------------------------------------------------- 8. an uncertain figure is never drawn as a sure one
@pytest.mark.parametrize(("line", "value", "drawn"), [
    ("It rises to perhaps 144 feet.", "144 ft", "About 144 ft"),
    ("It may be 144 feet tall.", "144 ft", "About 144 ft"),
    ("It is said to be 144 feet tall.", "144 ft", "About 144 ft"),
    ("They came as early as 500 BC.", "500 BC", "As early as 500 BC"),
    ("It cost about $1.2 million to build.", "$1.2 million", "About $1.2 million"),
    ("It is worth over $142 million today.", "$142 million", "Over $142 million"),
    ("In May 144 feet of wall fell.", "144 ft", "144 ft"),
    ("It held fewer than 500 graves.", "fewer than 500 graves", "fewer than 500 graves"),
    ("It held more than 500 graves.", "500+ graves", "500+ graves"),
    ("It held about 500 graves.", "500 or so graves", "500 or so graves"),
    ("It held no more than 500 graves.", "no more than 500 graves", "no more than 500 graves"),
    ("Perhaps it was a tomb. It is 144 feet tall.", "144 ft", "144 ft"),
    ("Perhaps 144 feet at first; today it is 144 feet tall.", "144 ft", "144 ft"),
])
def test_an_uncertain_word_reaches_the_card(line, value, drawn):
    evidence = figure_gate.stated_beside_graphics({"narration_script": line})
    assert figure_gate.bind_hedge(value, evidence) == drawn


def test_a_disputed_facts_figure_is_never_bare():
    fact = {"statement": "It is 144 feet tall.", "disputed": True,
            "hedge": "historians dispute whether it was 144 feet"}
    evidence = figure_gate.stated_beside_graphics({"narration_script": "Look up.", "fact_sheet": {"facts": [fact]}})
    assert figure_gate.bind_hedge("144 ft", evidence) == "About 144 ft"


@pytest.mark.parametrize("line", ["It was probably begun in AD 780.", "People settled as early as AD 780.",
                                  "Perhaps in AD 780 it began."])
def test_an_uncertain_date_is_circa(line):
    drawn = graphics.bound_to_facts({"narration_script": line, "timeline": [{"year": 780, "label": "Begun"}]}, {})
    assert drawn["timeline"][0]["approximate"]


# ------------------------------------------------------------------------ 9. a stored poster and the code that drew it
def test_every_module_that_draws_a_graphic_is_in_its_stamp(monkeypatch):
    here = Path(graphics.__file__).parent
    whole = graphics.drawing_code.__wrapped__()
    read = Path.read_bytes
    for name in ("map_card.py", "map_layers.py", "calm_place.py", "beat_cues.py", "number_card.py", "span_card.py"):
        monkeypatch.setattr(Path, "read_bytes", lambda f, n=name: read(f) + (b"#" if f == here / n else b""))
        assert graphics.drawing_code.__wrapped__() != whole, name


# ----------------------------------------------------------------- 10. a country too small to see, a name not drawable
def test_a_tiny_countrys_view_opens_until_land_and_sea_tell_where_it_is():
    if not geo.available():
        pytest.skip("Natural Earth is not on this machine")
    with geo.detail_view():
        for name, lat, lon in (("Vatican", 41.902, 12.453), ("Tuvalu", -8.52, 179.2)):
            _place, home, _c = graphics.resolved_site({"label": "Site", "country": name, "lat": lat, "lon": lon})
            span, *_ = map_card.span_for(lat, lon, home, 1080, 1920, False)
            assert span >= map_card.TINY_OPENS, name
        _place, home, _c = graphics.resolved_site(TURKEY)
        assert map_card.span_for(TURKEY["lat"], TURKEY["lon"], home, 1080, 1920, False)[0] > 8


@pytest.mark.parametrize(("label", "want"), [
    ("Unfinished Obelisk", ("Unfinished Obelisk", "site")), ("\u0633\u0642\u0627\u0631\u0629", ("Aswan", "city")),
    ("The Great Temple Complex of the Sacred Precinct of the Northern Quarries of Aswan", ("Aswan", "city"))])
def test_a_name_that_cannot_be_drawn_gives_way_to_the_next_wider(label, want):
    place = {**ASWAN, "label": label}
    got = map_card.drawable(place, {"name": label, "level": "site"}, 1080, 1920)
    assert (got["name"], got["level"]) == want


# ------------------------------------------------- the operator, 2026-12-25: a length is never set against a height
OBELISK = {"value": 137, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}
STRETCHES = ("Look at it lying there in its own bed of rock. By one estimate, the monolithic monument stretches about "
             "137 feet along the quarry floor, and nobody ever raised it from there.")


def test_a_length_is_a_number_card_and_never_stands_beside_a_landmark(tmp_path, monkeypatch):
    payload = {"narration_script": STRETCHES, "scale_fact": OBELISK}
    drawn = graphics.bound_to_facts(payload, {})
    assert drawn["scale_fact"] is None and payload["scale_fact"] == OBELISK
    st = number_card.statement_of(drawn["stat_cards"][0]["value"], drawn["stat_cards"][0]["label"])
    assert (st.text, st.line) == ("By one estimate 137 FT", "Long")
    made = []
    monkeypatch.setattr(graphics, "render_scale", lambda *a, **k: pytest.fail("a length beside a landmark"))
    monkeypatch.setattr(graphics, "render_stat_cards", lambda cards, out, *a, **k: made.append(cards))
    monkeypatch.setattr("src.card_composition.make_all", lambda *a, **k: [])
    graphics.make_all(payload, {}, tmp_path)
    graphics.make_all(payload, {}, tmp_path, width=1920, height=1080)                     # the documentary too
    assert len(made) == 2 and made[0][0]["value"] == "By one estimate 137 ft"


@pytest.mark.parametrize(("dimension", "lying"), [
    ("height", False), ("depth", False), ("length", True), ("width", True), ("diameter", True)])
def test_heights_and_depths_keep_their_scale(dimension, lying):
    fact = {**OBELISK, "dimension": dimension}
    assert (graphics.bound_to_facts({"scale_fact": fact}, {}).get("scale_fact") is None) == lying


def test_a_length_a_card_already_gives_is_not_given_twice():
    cards = [{"value": "Roughly 137–138 ft", "label": "Estimated completed length"}]
    assert len(graphics.bound_to_facts({"scale_fact": OBELISK, "stat_cards": cards}, {})["stat_cards"]) == 1


def test_the_review_card_says_what_became_of_the_length(tmp_path):
    payload = {"narration_script": STRETCHES, "scale_fact": OBELISK}
    graphics.draw_for_beats([tmp_path / "a.jpg"], [9.0], 9.0, said(STRETCHES), payload, {}, tmp_path)
    assert "137 ft is a length" in payload["scene_plan_note"] and "a photo stands there" in payload["scene_plan_note"]


@pytest.mark.parametrize(("subject", "line", "label"), [
    ("Hadrian's Wall gate", "Hadrian's Wall gate is about 120 feet long.", "Length of Hadrian's Wall gate"),
    ("suez canal lock", "Ships wait at the Suez Canal lock, about 120 feet long.", "Length of the Suez Canal lock"),
    ("The Wall", "The Wall runs about 120 feet along the ridge.", "Length of the Wall"),
    ("Unfinished obelisk", "Here the unfinished obelisk lies, about 120 feet of it.",
     "Length of the unfinished obelisk"),
    ("Granite block", "It lies there, about 120 feet of stone.", "Long")])
def test_the_length_cards_words_are_the_narrations(subject, line, label):
    fact = {**OBELISK, "value": 120, "subject": subject}
    card = graphics.bound_to_facts({"narration_script": line, "scale_fact": fact}, {})["stat_cards"][0]
    assert (card["value"], card["label"]) == ("about 120 ft", label)


@pytest.mark.parametrize(("subject", "line", "kind"), [
    ("Dome diameter", "The dome measures 137 feet.", "diameter"), ("Dome", "The dome is 137 feet across.", "diameter"),
    ("Nave", "The nave is about 137 feet wide.", "width"), ("Wall", "It runs on for 137 feet.", ""),
    ("Shaft", "The shaft falls about 137 feet across four levels.", ""), ("Long Meg", "She stands 137 feet high.", ""),
    ("Long Barrow", "It is 137 feet from floor to roof.", ""),
    ("Dome", "It is 137 feet across, by one count.", "diameter"),
    ("Dome", "It is 137 feet in diameter and still whole.", "diameter"), ("Road", "It took 137 feet long ago.", ""),
    ("Tower", "The tower is 137 feet tall and 20 feet wide.", ""), ("Shaft", "The shaft goes 137 feet down.", "")])
def test_a_measure_along_the_ground_is_known_whatever_it_was_filed_as(subject, line, kind):
    fact = {**OBELISK, "dimension": "height", "subject": subject}
    assert graphics.lies(fact, line) == kind
    drawn = graphics.bound_to_facts({"narration_script": line, "scale_fact": fact}, {})
    assert (drawn.get("scale_fact") is None) == bool(kind)


def test_the_review_cards_two_lines_never_contradict_each_other(tmp_path, monkeypatch):
    """The weight card was shown, and the note said the length's own card was."""
    line = "The unfinished obelisk weighs about 1,168 tonnes in all. It lies there still, about 137 feet long."
    words = said(line)
    payload = {"narration_script": line, "scale_fact": OBELISK, "stat_cards": [{"value": "about 1,168 tonnes",
                                                                             "label": "Weight"}]}
    clip = tmp_path / "graphic_numbers.mp4"
    monkeypatch.setattr(graphics, "make_all", lambda *a, **k: [clip])
    monkeypatch.setattr("src.lineage.record_derivation", lambda *a, **k: None)
    _scenes, rows = graphics.draw_for_beats([clip, tmp_path / "b.jpg"], [5.2, 2.4], 7.6, words, payload, {}, tmp_path)
    assert rows[0]["figures"] == [1168.0]
    (note,) = payload["scene_plan_note"].splitlines()
    assert "137 ft is a length" in note and "No graphic shows it" in note
