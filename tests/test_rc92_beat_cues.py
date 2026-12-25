"""rc92, graphics redesign A: a graphic's figures land on their spoken words, on a clip of its beat's exact length."""
import json

import pytest
from PIL import Image, ImageDraw

from src import beat_cues as bc
from src import calm_place, figure_gate, figures, graphic_match, graphics, scene_planner
from src import graphic_timing as gt
from src.typography import get_font, plan_text


def said(text, start=0.0, step=0.4):
    return [{"word": w, "start": round(start + k * step, 3), "dur": step * 0.8} for k, w in enumerate(text.split())]


def beat(text, seconds=None, step=0.4):
    words = said(text, step=step)
    return bc.Beat.cut(words, 0.0, seconds or len(words) * step)


@pytest.mark.parametrize(("text", "values"), [
    ("Over 2,670 relief panels", [2670]),
    ("an estimated 144-foot dome", [144]),
    ("between 7,000 and 10,000 years", [7000, 10000]),
    ("some 10 million years", [10_000_000]),
    ("Two thousand years later", [2000]),
    ("one hundred and forty-four feet", [144]),
    ("By one estimate it held", []),
    ("for 73 days before", [73]),
    ("aged 94–104 million", [94, 104_000_000]),
])
def test_numbers_are_heard_in_any_form(text, values):
    assert [s.value for s in bc.numbers([(w["word"], w["start"]) for w in said(text)])] == values


def test_an_ordinal_is_not_a_count():
    got = bc.numbers([(w, 0.0) for w in "in the second century a 17th wall".split()])
    assert [(s.value, s.ordinal) for s in got] == [(2.0, True), (17.0, True)]
    assert bc.said_at("17", beat("a 17th wall stood here")) is None


def test_a_year_needs_its_era_and_is_no_quantity():
    assert bc.year_said_at(-210, beat("after dying in 210 B.C. there")) == pytest.approx(1.2)
    assert bc.year_said_at(210, beat("after dying in 210 B.C. there")) is None
    assert bc.year_said_at(73, beat("and lasted for 73 days")) is None
    assert bc.year_said_at(128, beat("dedicated in AD 128, it")) == pytest.approx(1.2)
    # the era said after the cut still closes the year
    words = said("built as early as 400 BCE to store")
    assert bc.year_said_at(-400, bc.Beat.cut(words, 0.0, 2.0)) == pytest.approx(1.6)


def test_a_range_is_said_whole_or_not_at_all():
    assert bc.said_at("2,670 to 2,672", beat("record between 2,670 and")) is None
    assert bc.said_at("2,670 to 2,672", beat("between 2,670 and 2,672 panels")) == pytest.approx(0.4)
    assert bc.said_at("Est. 144 ft (44 m)", beat("a 144-foot dome")) == pytest.approx(0.4)     # the conversion apart
    assert bc.said_at("Thousands", beat("Thousands of statues remain")) == 0.0


CARD = [{"value": "73 days", "label": "Siege"}]


def test_a_figure_starts_a_tenth_before_its_word():
    plan = bc.plan("numbers", CARD, beat("and it lasted for 73 days before the city fell to them", 5.0))
    assert plan.holds and plan.items == (0,) and plan.starts == (pytest.approx(1.6 - bc.LEAD_S),)
    assert bc.ENTER_S <= 0.3


@pytest.mark.parametrize(("text", "seconds", "why"), [
    ("and it lasted for a very long time in all", 4.4, "not said"),
    ("and in the end the whole siege took them 73 days", 4.4, "last 1.2 s"),
])
def test_a_figure_unsaid_or_said_too_late_leaves_the_photograph(text, seconds, why):
    plan = bc.plan("numbers", CARD, beat(text, seconds))
    assert not plan.holds and why in plan.why


def test_words_that_cannot_be_read_leave_the_photograph():
    long = [{"value": "73 days", "label": "The siege of the city by an army of a great many thousand soldiers"}]
    assert "read by" in bc.plan("numbers", long, beat("it took 73 days to end", 3.0)).why


EVENTS = [{"year": -500, "approximate": True, "label": "Begins"}, {"year": 500, "approximate": True, "label": "Ends"},
          {"year": 1994, "approximate": False, "label": "Listed"}]


def test_a_timeline_shows_only_the_dates_its_beat_says():
    plan = bc.plan("timeline", EVENTS, beat("From about 500 B.C. until AD 500 they drew lines on it all day", 6.0))
    assert plan.items == (0, 1) and plan.starts == (pytest.approx(0.7), pytest.approx(2.3))
    assert "place is not known" in bc.plan("map", None, beat("in the town of Nowhere it stood", 5.0)).why
    assert "two of its dates" in bc.plan("timeline", EVENTS, beat("listed in 1994 by the body", 5.0)).why


def test_the_planner_gives_a_graphic_no_beat_that_cannot_carry_it(monkeypatch, tmp_path):
    clip = tmp_path / "graphic_numbers.mp4"
    monkeypatch.setattr(graphic_match, "_declaration",
                        lambda p: {"builder": "numbers", "payload": {"stat_cards": CARD}})
    words = said("The city stood on the coast. " "The siege there took them 73 days. "
                 "It lasted for 73 days before the whole city fell to them at last.", step=0.6)
    beats = scene_planner.segment_beats(words, words[-1]["start"] + 0.6)
    assert all(b["words"][0][1] >= b["start"] for b in beats)
    late = {"start": 0.0, "end": 4.2, "text": "The siege there took them 73 days.",
            "words": [(w["word"], w["start"]) for w in said("The siege there took them 73 days.", step=0.6)]}
    assert graphic_match.score(clip, late["text"]) >= graphic_match.THRESHOLD and graphic_match.on_beat(clip, late) == 0
    assert graphic_match.on_beat(clip, {"text": late["text"]}) > 0      # a cut with no word times is judged by its text


def test_a_drawing_waits_for_its_figure_in_its_own_unit():
    """A scale's figure, designed in at 0.4 s, meets its word: its drawing's clock is moved, its name leads."""
    designed = gt.record("scale", [gt.item("subject", "DEPTH", 0.1, 0.5), gt.item("figure", "280 FEET", 0.4, 0.8),
                                   gt.item("ref_label", "305 FEET", 2.4, 2.8), gt.item("ruler0", "0 FT", 0.2, 0.6)])
    fact = {"value": 280.0, "unit": "ft", "subject": "Depth"}
    plan = bc.plan("scale", fact, beat("it goes down some 280 feet below the town above it and no more than that", 7.0),
                   designed)
    assert plan.starts == (pytest.approx(1.5),) and plan.shift == pytest.approx(1.1)
    with bc.drawing(plan):
        assert graphics.clip_time(round(1.5 * graphics.VIDEO_FPS)) == pytest.approx(0.4)
    rows = {r["name"]: r["start"] for r in bc.shifted(designed, plan.shift)["items"]}
    assert rows["subject"] == 0.1 and rows["figure"] == pytest.approx(1.5) and rows["ref_label"] == pytest.approx(3.5)
    assert "not said" in bc.plan("scale", fact, beat("or 85 metres below the town above it", 7.0), designed).why


# ------------------------------------------------------------------ the clip
def test_a_clip_is_drawn_at_its_beats_exact_length():
    assert graphics.clip_frames() == 180
    with bc.drawing(bc.Plan(bc.Beat(3.7), (0,), (0.5,))):
        assert graphics.clip_frames() == 111 and graphics.clip_seconds() == 3.7
        assert graphics.figure_start(0) == 0.5
        begin, land = graphics.entrance_span(0.5, 0.6)
        assert begin == 0.5 and land - begin <= 0.3 + 1e-9
        assert graphics.drift_scale(3.6) > graphics.drift_scale(3.5)                       # never frozen
        sched = graphics.reveal_schedule(1, 6.0)
        assert sched.at == [0.5] and sched.restore >= graphics.NEVER


def test_one_statement_is_gold():
    assert graphics.stepped_back_fill() == graphics.figure_fill()
    with bc.drawing(bc.Plan(bc.Beat(4.0), (0, 1), (0.5, 1.5))):
        assert graphics.stepped_back_fill() == graphics.brand.BONE
        sched = graphics.reveal_schedule(2, 6.0)
        assert sched.focus(0, 1.4) == 0 and sched.focus(0, 3.9) == pytest.approx(1.0)      # and it stays so


def test_the_photograph_leads_until_the_figure():
    bare, dark = Image.new("RGB", (8, 8), (200, 200, 200)), Image.new("RGB", (8, 8), (20, 20, 20))
    with bc.drawing(bc.Plan(bc.Beat(4.0), (0,), (1.5,))):
        lead = graphics.LeadIn(bare, dark)
        assert lead(0.0).getpixel((0, 0)) == (200, 200, 200)
        assert lead(1.5 + bc.ENTER_S).getpixel((0, 0)) == (20, 20, 20)
    assert graphics.LeadIn(bare, dark)(0.0) is dark


def test_no_shadow_greys_another_lines_letters():
    ground = Image.new("RGB", (400, 260), (150, 140, 120))
    font = get_font(graphics.brand.DISPLAY_FONT, 90)
    first = plan_text(ground, (20, 110), "HILLS", font, (243, 237, 226), "ls", min_halo=0.9)
    second = plan_text(ground, (20, 205), "HILLS", font, (243, 237, 226), "ls", min_halo=0.9)
    assert second.origin[1] < first.box[3]                          # the second's shadow reaches the first's feet
    alone = first.draw(ground.copy())
    feet = [(x, first.box[3] - 3) for x in range(first.box[0], first.box[2]) if alone.getpixel((x, first.box[3] - 3))
            == (243, 237, 226)]
    one_by_one = second.draw(first.draw(ground.copy()))
    assert feet and any(one_by_one.getpixel(p) != (243, 237, 226) for p in feet)           # the fault
    still = graphics.Move()
    together = graphics.draw_set(ground.copy(), [(first, 1.0, still), (second, 1.0, still)])
    assert all(together.getpixel(p) == (243, 237, 226) for p in feet)


def test_the_words_take_the_calmest_place():
    im = Image.new("RGB", (400, 600), (90, 90, 90))
    d = ImageDraw.Draw(im)
    for y in range(200, 400, 8):
        d.line([(0, y), (400, y)], fill=(230, 230, 230), width=4)
    boxes = [(50, 220, 350, 380), (50, 20, 350, 180), (50, 420, 350, 580)]
    assert calm_place.calmest(im, boxes)[0] == 1
    assert calm_place.calmest(Image.new("RGB", (400, 600), (90, 90, 90)), boxes)[0] == 0    # the designed place stays


# ------------------------------------------------------------------ the hedge
def test_a_hedged_fact_draws_its_hedge():
    evidence = [figures.signed_figures(["It was about 144 feet across.", "It holds 72 stupas."])]
    assert figure_gate.bind_hedge("144 ft", evidence) == "About 144 ft"
    assert figure_gate.bind_hedge("Est. 144 ft", evidence) == "Est. 144 ft"
    assert figure_gate.bind_hedge("72", evidence) == "72"
    heavy = [figures.signed_figures(["It weighs nearly 1,090 tonnes to 1,168 tonnes."]),
             figures.signed_figures(["1,090 to 1,168 tonnes, calculated."])]     # one source without it changes nothing
    assert figure_gate.bind_hedge("1,090 to 1,168 tonnes", heavy) == "Nearly 1,090 to 1,168 tonnes"


def test_a_disputed_date_is_drawn_circa(monkeypatch):
    payload = {"narration_script": "The first walls rose around 780 AD, and the last fell in 1923.",
               "timeline": [{"year": 780, "approximate": False, "label": "Walls"},
                            {"year": 1923, "approximate": False, "label": "Fall"}],
               "stat_cards": [{"value": "1923", "label": "Fall"}]}
    got = graphics.bound_to_facts(payload, {})
    assert [e["approximate"] for e in got["timeline"]] == [True, False]
    assert payload["timeline"][0]["approximate"] is False             # the run's own is not changed


# ------------------------------------------------------------------ the pipeline's step
def test_each_graphic_is_drawn_for_its_beat(tmp_path, monkeypatch):
    clip = tmp_path / "graphic_numbers.mp4"
    clip.write_bytes(b"x")
    payload = {"stat_cards": CARD}
    words = said("The city stood here. It lasted for 73 days before the whole city fell", step=0.5)
    calls = []

    def fake(payload_, topic, work, beat=None, **kw):
        calls.append(beat)
        out = tmp_path / "retimed" / f"graphic_numbers.beat{beat[1]}.mp4"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(b"y")
        gt.write(out, "numbers", [gt.item("figure", "73", beat[2].starts[0], beat[2].starts[0] + 0.25)])
        return [out]
    monkeypatch.setattr(graphics, "make_all", fake)
    scenes, rows = graphics.draw_for_beats([tmp_path / "a.jpg", clip], [2.0, 5.0], 7.0, words, payload, {}, tmp_path)
    name, number, plan, speed = calls[0]
    assert (name, number, speed) == ("numbers", 2, 1.0) and plan.beat.seconds == pytest.approx(5.0)
    assert scenes[1].name == "graphic_numbers.beat2.mp4" and scenes[0].name == "a.jpg"
    word_at = next(w["start"] for w in words if w["word"] == "73") - 2.0
    cue = rows[0]["cues"][0]
    assert abs(cue["start"] - (word_at - bc.LEAD_S)) < 1e-6 and cue["in"] - cue["start"] <= 0.3
    record = json.loads((tmp_path / "retimed" / "graphic_numbers.beat2.mp4.derivation.json").read_text("utf-8"))
    assert record["operation"] == "retimed_draw"


def test_a_beat_the_operator_chose_that_cannot_carry_it_keeps_the_designed_clip(tmp_path, monkeypatch):
    clip = tmp_path / "graphic_numbers.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(graphics, "make_all", lambda *a, **k: pytest.fail("drawn"))
    scenes, rows = graphics.draw_for_beats([tmp_path / "a.jpg", clip], [2.0, 3.0], 5.0, said("no figure is said here"),
                                           {"stat_cards": CARD}, {}, tmp_path)
    assert scenes[1] == clip and "not said" in rows[0]["why"]
