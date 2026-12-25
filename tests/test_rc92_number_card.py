"""rc92, graphics redesign D: the Reel's number (src/number_card.py): one figure, said once, one plain line."""
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from src import beat_cues as bc
from src import brand, figure_gate, figures, graphics, number_card

ROOM = 687


@pytest.mark.parametrize(("value", "label", "said", "line"), [
    ("Nearly 1,090 to 1,168 tonnes", "Calculated finished weight", "Nearly 1,090 to 1,168 TONNES",
     "Calculated finished weight"),
    ("Approx. 7,000", "Estimated human remains", "About 7,000", "Human remains"),
    ("Up to 80% (est.)", "Peruvian cranial surgery survival rate", "Up to 80%",
     "Peruvian cranial surgery survival rate, estimated"),
    ("Est. over 800", "Straight lines in complex", "Over 800", "Straight lines in complex, estimated"),
    ("Up to 30 miles", "Longest line (by 1 estimate)", "Up to 30 MILES", "Longest line, by one estimate"),
    ("Est. >13,000 pounds", "Amber by one estimate", "Over 13,000 POUNDS", "Amber, by one estimate"),
    ("62 to 67 (estimated)", "Historical Rockwell hardness", "About 62 to 67", "Historical Rockwell hardness"),
    ("About 280 feet (85 meters)", "Estimated depth", "About 280 FEET", "Depth"),
    ("25 to nearly 30 miles", "Measured diameter range", "25 to nearly 30 MILES", "Measured diameter range"),
    ("94\u2013104 MILLION years ago", "Carbonatite rocks cooled", "94 to 104 MILLION YEARS AGO",
     "Carbonatite rocks cooled"),
    ("Thousands", "Statues remaining to be unearthed", "THOUSANDS", "Statues remaining to be unearthed"),
    ("Some two millennia", "Age of surviving structures", "About TWO MILLENNIA", "Age of surviving structures"),
    ("as early as 400 BCE", "First yakhch\u0101ls constructed", "As early as 400 BCE",
     "First yakhch\u0101ls constructed"),
    ("72", "openwork stupas", "72", "Openwork stupas"),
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


def test_the_statement_fills_the_column_in_as_few_rows_as_it_can():
    one = number_card.statement_of("About 73 days", "Siege")
    rows, _tall, px = number_card.set_statement(one, ROOM)
    assert [[p.text for p in r] for r in rows] == [["About", "73", "DAYS"]] and px >= 200
    assert len({p.y for p in rows[0]}) == 1                                                   # one baseline
    heavy = number_card.statement_of("Nearly 1,090 to 1,168 tonnes", "W")
    span, _tall, px = number_card.set_statement(heavy, ROOM)
    assert [[p.text for p in r] for r in span] == [["Nearly", "1,090"], ["to", "1,168", "TONNES"]] and px >= 140
    assert abs(span[0][1].x - span[1][1].x) < 6                                  # the numbers share an edge
    for value in ("7,000 to 10,000 years ago", "50 to 450 square kilometers", "10 to 15 megatons TNT"):
        for row in number_card.set_statement(number_card.statement_of(value, "x"), ROOM)[0]:
            probe = ImageDraw.Draw(Image.new("L", (8, 8)))
            assert max(probe.textbbox((p.x, 0), p.text, font=p.font, anchor="ls")[2] for p in row) <= ROOM + 1
            assert min(p.font.size for p in row) >= 44


@pytest.mark.parametrize(("value", "label", "marks"), [
    ("About 7,000", "Human remains", (70, 100)), ("250 workers", "At the site", (25, 10)),
    ("7,150 people", "Buried", None), ("7,000", "Straight lines", None), ("20 to 30 people", "Rooms", None),
    ("8,000", "Terracotta warriors", None), ("3 people", "Survivors", None)])
def test_figures_of_people_are_people_and_exact(value, label, marks):
    got = number_card.people_of(number_card.statement_of(value, label))
    assert got == marks
    assert got is None or f"{got[0] * got[1]:,}" in value


def test_the_fall_of_light_has_no_edge():
    shade = number_card.soft_shade((1080, 1920), [(137, 400, 700, 560), (137, 600, 600, 640)])[..., 0]
    assert shade[480, 400] >= 0.98 and shade[-1, -1] == pytest.approx(number_card.SHADE_REST, abs=0.08)
    assert np.abs(np.diff(shade, axis=0)).max() < 0.004 and np.abs(np.diff(shade, axis=1)).max() < 0.004


def draw(tmp_path, monkeypatch, tone, cards, seconds=3.0, start=1.0):
    photo = tmp_path / "p.png"
    rng = np.random.default_rng(3)
    Image.fromarray((np.array(tone) + rng.integers(-6, 7, (480, 270, 3))).clip(0, 255).astype(np.uint8)).save(photo)
    frames: list[Image.Image] = []
    monkeypatch.setattr(graphics, "_encode", lambda it, out, n, **k: (frames.extend(it), out)[1])
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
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
    assert max(light[:10]) - min(light[:10]) < 1.0 and light[13] < light[9] - 20              # it falls with the figure
    assert max(light[14:]) - min(light[14:]) < 2.0
    assert {e["text"] for e in rec["elements"]} == {"72", "Openwork stupas"}                  # one figure, one line
    assert all(e["drawn"] >= brand.TEXT_CONTRAST for e in rec["elements"]) and rec["layout"]["shade"] > 0.3
    assert rec["layout"]["line_px"] >= 44


def test_a_dark_photograph_is_not_darkened(tmp_path, monkeypatch):
    _frames, rec = draw(tmp_path, monkeypatch, (26, 24, 22), [{"value": "About 73 days", "label": "Siege of Odesa"}])
    assert rec["layout"]["shade"] == 0 and all(e["drawn"] >= brand.TEXT_CONTRAST for e in rec["elements"])


def test_the_beat_shows_one_figure_the_first_it_can_carry():
    cards = [{"value": "36 hours", "label": "Late"}, {"value": "13,000 pounds", "label": "Amber"}]
    said = "it held 13,000 pounds then in 36 hours".split()
    words = [{"word": w, "start": k * 0.4, "dur": 0.3} for k, w in enumerate(said)]
    plan = bc.plan("numbers", cards, bc.Beat.cut(words, 0.0, 3.6))
    assert plan.holds and plan.items == (1,) and len(plan.starts) == 1
