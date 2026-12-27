"""rc92, graphics redesign D: the Reel's number (src/number_card.py): one figure, said once, one plain line."""
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import beat_cues as bc
from src import brand, figure_gate, figures, graphics, number_card

ROOM = 682


@pytest.mark.parametrize(("value", "label", "said", "line"), [
    ("Nearly 1,090 to 1,168 tonnes", "Calculated finished weight", "Nearly 1,090 to 1,168 TONNES",
     "Calculated finished weight"),
    ("Approx. 7,000", "Estimated human remains", "About 7,000", "Human remains"),
    ("Up to 80% (est.)", "Peruvian cranial surgery survival rate", "Up to 80%",
     "Peruvian cranial surgery survival rate, estimated"),
    ("Est. over 800", "Straight lines in complex", "Over 800", "Straight lines in complex, estimated"),
    ("Up to 30 miles", "Longest line (by 1 estimate)", "Up to 30 MILES", "Longest line, by one estimate"),
    ("Est. >13,000 pounds", "Amber by one estimate", "Over 13,000 POUNDS", "Amber, by one estimate"),
    ("62 to 67 (estimated)", "Historical Rockwell hardness", "Estimated 62 to 67", "Historical Rockwell hardness"),
    ("About 280 feet (85 meters)", "Estimated depth", "About 280 FEET", "Depth"),
    ("25 to nearly 30 miles", "Measured diameter range", "25 to nearly 30 MILES", "Measured diameter range"),
    ("94\u2013104 MILLION years ago", "Carbonatite rocks cooled", "94 to 104 MILLION YEARS AGO",
     "Carbonatite rocks cooled"),
    ("Thousands", "Statues remaining to be unearthed", "THOUSANDS", "Statues remaining to be unearthed"),
    ("Some two millennia", "Age of surviving structures", "About TWO MILLENNIA", "Age of surviving structures"),
    ("as early as 400 BCE", "First yakhch\u0101ls constructed", "As early as 400 BCE",
     "First yakhch\u0101ls constructed"),
    ("72", "openwork stupas", "72", "Openwork stupas"),
    ("AD 128", "Dedicated", "AD 128", "Dedicated"), ("c. AD 79", "Eruption", "About AD 79", "Eruption"),
    ("$142 million", "Estimated value", "$142 MILLION", "Estimated value"),
    ("Est. $1.2 million", "Cost", "Estimated $1.2 MILLION", "Cost"), ("~500", "Graves", "About 500", "Graves"),
    ("minus 40 degrees", "Winter low", "MINUS 40 DEGREES", "Winter low"),
    ("-40\u00b0F", "Winter low", "\u221240 \u00b0F", "Winter low"),
    ("\u00b150 years", "Margin", "\u00b150 YEARS", "Margin"), ("Cave 16", "Its number", "CAVE 16", "Its number"),
    ("at least 500", "Graves", "At least 500", "Graves"), ("no more than 500", "Graves", "No more than 500", "Graves"),
    ("By one estimate 73 days", "1941 Siege of Odesa", "By one estimate 73 DAYS", "1941 Siege of Odesa"),
])
def test_each_thing_is_said_once(value, label, said, line):
    st = number_card.statement_of(value, label)
    assert (st.text, st.line) == (said, line)


def test_a_drawn_statement_is_the_signed_one():
    """The release gate reads the statement whole, its hedge with it."""
    signed = figures.signed_figures(["It weighs nearly 1,090 tonnes to 1,168 tonnes.", "An estimated 73 days passed."])
    for value, label in (("Nearly 1,090 to 1,168 tonnes", "Weight"), ("estimated 73 days", "Siege")):
        assert figure_gate.figure_faults(number_card.statement_of(value, label).text, signed) == []


def test_the_reels_figure_is_in_the_runs_lead_unit(tmp_path, monkeypatch):
    drawn = []
    monkeypatch.setattr(number_card, "render", lambda card, out, *a: drawn.append(card["value"]) or out)
    for lead in ("imperial", "metric"):
        graphics.render_stat_cards([{"value": "85 m (280 ft)", "label": "Depth"}], tmp_path / "n.mp4", lead=lead,
                                   narration="It reaches about 85 m (280 ft) down.")
    assert [number_card.statement_of(v, "Depth").text for v in drawn] == ["280 FT", "85 M"]


def rows_of(value):
    rows, _tall, cap = number_card.set_statement(number_card.statement_of(value, "x"), ROOM)
    probe = ImageDraw.Draw(Image.new("L", (8, 8)))
    for row in rows:
        ink = [probe.textbbox((p.x, 0), p.text, font=p.font, anchor="ls") for p in row]
        assert abs(ink[0][0]) <= 1 and max(b[2] for b in ink) <= ROOM + 1                # every row on the one edge
        assert len({p.y for p in row}) == 1                                             # its unit on the baseline
    return [[p.text for p in r] for r in rows], cap


@pytest.mark.parametrize(("value", "rows", "least"), [
    ("About 280 feet", [["About"], ["280", "FEET"]], 250), ("73 days", [["73", "DAYS"]], 250),
    ("Approx. 7,000", [["About"], ["7,000"]], 240), ("Up to 80%", [["Up to"], ["80", "%"]], 250), ("72", [["72"]], 300),
    ("20 to 25", [["20", "to", "25"]], 170), ("Up to 30 miles", [["Up to"], ["30", "MILES"]], 250),
    ("Nearly 1,090 to 1,168 tonnes", [["Nearly"], ["1,090", "to"], ["1,168", "TONNES"]], 170),
    ("Over 830 square miles", [["Over"], ["830"], ["SQUARE MILES"]], 250),
    ("10 to 15 megatons TNT", [["10", "to", "15"], ["MEGATONS TNT"]], 170)])
def test_the_statement_is_stacked_on_one_edge_and_its_digits_are_large(value, rows, least):
    got, cap = rows_of(value)
    assert got == rows and least <= cap <= number_card.CAP_PX[0]


@pytest.mark.parametrize(("card", "line", "said"), [
    (("estimated 73 days", "1941 Siege of Odesa"), "By one estimate, the siege lasted for 73 days.",
     ("By one estimate 73 DAYS", "1941 Siege of Odesa")),
    (("Est. over 800", "Straight lines"), "By one estimate, there are over 800 lines.",
     ("Over 800", "Straight lines, by one estimate")),
    (("About 280 ft", "Estimated depth"), "By one estimate it reaches a depth of about 280 feet.",
     ("About 280 FT", "Depth of the old city")),
    (("Approx. 7,000", "Estimated human remains"), "It held the remains of approximately 7,000 individuals.",
     ("About 7,000", "Remains of individuals")),
    (("72", "Openwork stupas"), "Around them stand 72 openwork stupas.", ("72", "Openwork stupas"))])
def test_the_words_are_the_facts_own(card, line, said):
    got = number_card.plain_words({"value": card[0], "label": card[1]}, ["Look up.", line], "the old city")
    st = number_card.statement_of(got["value"], got["label"])
    assert (st.text, st.line) == said


def test_the_fall_of_light_has_no_edge():
    shade = number_card.soft_shade((1080, 1920), [(137, 400, 700, 560), (137, 600, 600, 640)])[..., 0]
    assert shade[480, 400] >= 0.95 and shade[-1, -1] == pytest.approx(number_card.SHADE_REST, abs=0.08)
    assert np.abs(np.diff(shade, axis=0)).max() < 0.006 and np.abs(np.diff(shade, axis=1)).max() < 0.006


def test_a_flat_pale_picture_dims_as_a_whole_where_a_local_shade_would_be_seen():
    size, words = (1080, 1920), [(137, 400, 700, 560)]
    local, sky = (number_card.soft_shade(size, words, unrest)[-1, -1, 0] for unrest in (12.0, 2.5))
    assert local == pytest.approx(number_card.SHADE_REST, abs=0.08) and sky > 0.55


def draw(tmp_path, monkeypatch, tone, cards, seconds=3.0, start=1.0, grade=lambda *a, **k: None):
    photo = tmp_path / "p.png"
    rng = np.random.default_rng(3)
    Image.fromarray((np.array(tone) + rng.integers(-6, 7, (480, 270, 3))).clip(0, 255).astype(np.uint8)).save(photo)
    frames: list[Image.Image] = []
    monkeypatch.setattr(graphics, "_encode", lambda it, out, n, **k: (frames.extend(it), out)[1])
    monkeypatch.setattr(graphics, "graded_frame", grade)
    monkeypatch.setattr(graphics, "VIDEO_FPS", 10)
    monkeypatch.setattr(number_card, "VIDEO_FPS", 10)
    with bc.drawing(bc.Plan(bc.Beat(seconds), (0,), (start,))):
        graphics.render_stat_cards(cards, tmp_path / "graphic_numbers.mp4", photo)
    return frames, json.loads((tmp_path / "graphic_numbers.mp4.contrast.json").read_text("utf-8"))


def test_a_bright_photograph_is_shown_whole_until_the_figure_then_read(tmp_path, monkeypatch):
    frames, rec = draw(tmp_path, monkeypatch, (214, 206, 190), [{"value": "72", "label": "Openwork stupas"},
                                                                {"value": "9", "label": "Never drawn"}])
    assert len(frames) == 30
    light = [np.asarray(f.convert("L"), np.float32).mean() for f in frames]
    assert max(light[:10]) - min(light[:10]) < 1.0 and light[13] < light[9] - 8              # it falls with the figure
    assert max(light[17:]) - min(light[17:]) < 2.0
    assert {e["text"] for e in rec["elements"]} == {"72", "Openwork stupas"}                  # one figure, one line
    assert all(e["drawn"] >= brand.TEXT_CONTRAST for e in rec["elements"]) and rec["layout"]["shade"] > 0.3
    assert rec["layout"]["line_px"] >= 54 and rec["layout"]["digits_px"] == 300
    assert 320 <= rec["layout"]["top"] and rec["layout"]["foot"] <= 980
    timing = json.loads((tmp_path / "graphic_numbers.mp4.timing.json").read_text("utf-8"))["items"]
    assert [round(i["start"], 2) for i in timing] == [1.0, 1.27]                 # the phrase a little after it


def test_a_dark_photograph_is_not_darkened(tmp_path, monkeypatch):
    _frames, rec = draw(tmp_path, monkeypatch, (26, 24, 22), [{"value": "About 73 days", "label": "Siege of Odesa"}])
    assert rec["layout"]["shade"] == 0 and all(e["drawn"] >= brand.TEXT_CONTRAST for e in rec["elements"])


def test_the_beat_shows_one_figure_the_first_it_can_carry():
    cards = [{"value": "36 hours", "label": "Late"}, {"value": "13,000 pounds", "label": "Amber"}]
    said = "it held 13,000 pounds then in 36 hours".split()
    words = [{"word": w, "start": k * 0.4, "dur": 0.3} for k, w in enumerate(said)]
    plan = bc.plan("numbers", cards, bc.Beat.cut(words, 0.0, 3.6))
    assert plan.holds and plan.items == (1,) and len(plan.starts) == 1


def test_the_figure_is_in_on_its_word_and_stands_two_seconds():
    cards = [{"value": "280 feet", "label": "Depth"}]
    words = [{"word": w, "start": k * 0.4, "dur": 0.3} for k, w in enumerate("it has a depth of 280 feet".split())]
    plan = bc.plan("numbers", cards, bc.Beat.cut(words, 0.0, 4.4))
    assert plan.holds and plan.starts == (pytest.approx(2.0 - bc.NUMBER_IN_S),) and plan.early == 0
    assert "too late" in bc.plan("numbers", cards, bc.Beat.cut(words, 0.0, 4.1)).why
    at_once = bc.plan("numbers", cards, bc.Beat.cut(words, 2.0, 4.0))        # the pause before the beat is asked for
    assert at_once.holds and at_once.early == pytest.approx(bc.NUMBER_IN_S)


def test_an_outer_measure_has_no_place_on_a_line_that_does_not_say_so():
    card = [{"value": "144 feet", "label": "External dome diameter"}]

    def cue(text):
        words = [{"word": w, "start": k * 0.3, "dur": 0.2} for k, w in enumerate(text.split())]
        return bc.said_at(card[0]["value"], bc.Beat.cut(words, 0.0, 6.0), card[0]["label"])
    assert cue("Can a whisper cross an estimated 144-foot masonry dome") is None
    assert cue("Its external diameter is 144 feet across the dome") is not None


# rc99 (production, 27 December 2026): "At least 380 SQUARE MILES", planned at 4.8:1, read 4.41:1 on the graded frame,
# where the release gate reads it, and a finished Reel was held for it. The same card on the same photograph is one step
# darker now and reads 4.93:1; nine other photographs of that set keep their light.
def test_a_figure_the_grade_takes_under_the_gate_is_drawn_on_a_darker_ground(tmp_path, monkeypatch):
    card = [{"value": "At least 380 square miles", "label": "Mapped by laser"}]
    _frames, planned = draw(tmp_path, monkeypatch, (214, 206, 190), card)

    def grade(frame, work, vignette=False):
        """A master whose conversion lifts the ground a little (never the words)."""
        return Image.fromarray(np.clip(np.asarray(frame.convert("RGB"), np.int16) + 26, 0, 255).astype(np.uint8))
    _frames, held = draw(tmp_path, monkeypatch, (214, 206, 190), card, grade=grade)
    assert min(e["graded"] for e in held["elements"]) >= brand.TEXT_CONTRAST
    assert held["layout"]["shade"] > planned["layout"]["shade"]
    monkeypatch.setattr(number_card, "held_on_the_graded_frame", lambda depth, darker: depth)
    _frames, before = draw(tmp_path, monkeypatch, (214, 206, 190), card, grade=grade)
    assert min(e["graded"] for e in before["elements"]) < brand.TEXT_CONTRAST            # without it: refused


def test_the_ground_is_taken_down_only_as_far_as_the_gate_asks_and_never_the_gate():
    asked = []
    least = {0.5: 4.4, 0.54: 4.5, 0.58: 4.7}
    got = number_card.held_on_the_graded_frame(0.5, lambda d: asked.append(round(d, 2)) or least[round(d, 2)])
    assert round(got, 2) == 0.58 and asked == [0.5, 0.54, 0.58]
    assert number_card.held_on_the_graded_frame(0.3, lambda d: 4.8) == 0.3               # it holds: nothing is changed
    asked.clear()
    assert number_card.held_on_the_graded_frame(0.8, lambda d: asked.append(d) or 2.0) == number_card.SHADE_MOST
    assert len(asked) == 4            # it ends, and the gate says no
