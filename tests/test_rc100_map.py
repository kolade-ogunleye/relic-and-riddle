"""rc100: the map names its place, pins it and flies in on it (the operator, 2026-12-27: "it seems as though we've
changed the map label and no longer animation").

Two maps named only what the cut had left in their beat: "city in Siem Reap, | Cambodia. Intertwining canals" drew
CAMBODIA with no pin for Angkor, and "Machu | Picchu" drew PICCHU. And every map since rc92 opened at 1.5 times its
resting view with its name already there.
"""
import json
import math
from pathlib import Path

import numpy as np
import pytest
from omission_ledger import omission_ledger as omission_ledger
from PIL import Image

from src import beat_cues, geo, graphic_timing, graphics, map_card

ANGKOR = {"label": "Angkor", "region": "Siem Reap", "country": "Cambodia", "lat": 13.4333, "lon": 103.8333,
          "matched": "name", "approximate": False}
MACHU = {"label": "Machu Picchu", "region": "Cusco", "country": "Peru", "lat": -13.1631, "lon": -72.545,
         "matched": "name", "approximate": False}
SAID = "It was the largest city in Siem Reap, Cambodia. Intertwining canals carried water to its fields for centuries."
PERU = "High above the river the walls of Machu Picchu stand in Peru without any mortar between their stones."
real_ground = pytest.mark.skipif(not geo.available(), reason="no map data on this machine")


def words(text, step=0.4):
    return [{"word": w, "start": round(k * step, 3), "dur": step - 0.05} for k, w in enumerate(text.split())]


def beat(text, first, last=None, step=0.4, second=False):
    """The beat of the text's words `first` to `last`, its neighbours' words beside it as a run has them."""
    count = len(text.split())
    last = min(count, first + 12) if last is None else last
    return beat_cues.Beat.cut(words(text, step), first * step, (last - first) * step, second=second)


# ------------------------------------------------------------------------------------------------ the map's own name
def test_angkor_word_for_word():
    """The beat began on "Cambodia. Intertwining canals": it named the country, with no pin."""
    plan = beat_cues.plan("map", ANGKOR, beat(SAID, SAID.split().index("Cambodia.")))
    assert plan.holds and plan.place == {"name": "Angkor", "level": "site"}


def test_machu_picchu_word_for_word():
    """The beat began on "Picchu": the map was titled PICCHU."""
    plan = beat_cues.plan("map", MACHU, beat(PERU, PERU.split().index("Picchu")))
    assert plan.holds and plan.place == {"name": "Machu Picchu", "level": "site"}


@pytest.mark.parametrize(("place", "text", "phrase"), [
    (ANGKOR, SAID, "Siem Reap, Cambodia."), (MACHU, PERU, "Machu Picchu stand in Peru")])
def test_the_cut_at_each_word_of_the_phrase(place, text, phrase):
    """Wherever the cut falls in it, before it or after it, on either side: a beat with any word of the name has the
    place whole."""
    said = text.split()
    at = next(k for k in range(len(said)) if said[k:k + len(phrase.split())] == phrase.split())
    whole = {"name": place["label"], "level": "site"}
    for cut in range(at, at + len(phrase.split())):
        after = beat_cues.plan("map", place, beat(text, cut))
        assert after.holds and after.place == whole, said[cut:]
        before = beat_cues.plan("map", place, beat(text, max(0, cut - 9), cut + 1))
        assert before.holds and before.place == whole, said[:cut + 1]


def test_a_name_across_a_cut_is_read_whole_or_as_the_thing_it_belongs_to():
    said = beat_cues.name_said
    assert said("Rapa Nui", "Nui was named by sailors", "They came to Rapa") == "Rapa Nui"
    assert said("Rapa Nui", "They came to Rapa", "", "Nui was named by") == "Rapa Nui"
    assert said("Damascus Old City", "taken from historical Damascus", "", "steel ranged") is None     # it is the steel
    assert said("Damascus Old City", "the smiths of Damascus") == "Damascus Old City"
    assert said("Angkor", "stood there", "in Angkor", "Angkor Wat rose") is None                    # none of it here


def test_a_place_named_only_in_an_earlier_sentence_is_no_cue():
    text = "The city stood in Siem Reap, Cambodia. Intertwining canals carried water to its fields for many centuries."
    assert "does not name" in beat_cues.plan("map", ANGKOR, beat(text, text.split().index("Intertwining"))).why


@pytest.mark.parametrize("name", ["Beinecke Library", "Tunguska"])
def test_the_country_alone_in_the_sentence_still_shows_the_place(name):
    place = {**ANGKOR, "label": name, "region": "", "city": ""}
    plan = beat_cues.plan("map", place, beat("They were kept in Cambodia for many years after the war.", 0))
    assert plan.place == {"name": name, "level": "site"}


def test_a_region_topic_is_named_by_its_region():
    region = {**ANGKOR, "label": "Cappadocia", "region": "Cappadocia", "country": "Turkey", "matched": "region",
              "approximate": True}
    assert geo.place_kind(region) == "area"
    plan = beat_cues.plan("map", region, beat("Soft rock in Turkey was cut into whole cities by its people.", 0))
    assert plan.place == {"name": "Cappadocia", "level": "site"}


def test_an_unknown_point_keeps_what_the_line_says(tmp_path):
    """Nothing says where the place is: no pin could be right (and the card draws no map)."""
    nowhere = {"label": "Angkor", "region": "Siem Reap", "country": "Cambodia"}
    plan = beat_cues.plan("map", nowhere, beat(SAID, SAID.split().index("Cambodia.")))
    assert plan.place == {"name": "Cambodia", "level": "country"}
    with beat_cues.drawing(plan):
        assert graphics.render_map(nowhere, tmp_path / "graphic_map.mp4") is None


def test_a_name_with_no_time_to_be_read_gives_way_to_the_part_the_sentence_names_never_to_the_country():
    long = {**ANGKOR, "label": "Temple Mountain of the Western Baray Reservoir"}
    text = "It was in Siem Reap, Cambodia. Canals ran there."
    short = beat(text, 3, 8, step=0.56)
    plan = beat_cues.plan("map", long, short)
    assert plan.holds and plan.place == {"name": "Siem Reap", "level": "region"}
    assert not beat_cues.plan("map", {**long, "region": ""}, short).holds


# ------------------------------------------------------------------------------------- and every other graphic's names
def test_no_graphic_takes_a_name_from_its_beat():
    """Only the map reads a name from the beat. A route, a timeline, a scale and a number take from it which of their
    items show, and when: their names are their spec's, whole, wherever the cut falls."""
    specs = {"route": [{"name": "Cusco"}, {"name": "Machu Picchu"}],
             "timeline": [{"year": 1450, "label": "Machu Picchu is built"},
                          {"year": 1911, "label": "Machu Picchu is seen"}],
             "scale": {"value": 280.0, "unit": "ft", "subject": "Machu Picchu"},
             "numbers": [{"value": "280 feet", "label": "Height of Machu Picchu"}]}
    text = "In 1450 the walls of Machu Picchu rose 280 feet and in 1911 a party came back to Machu Picchu again."
    drawn = graphic_timing.record("scale", [graphic_timing.item("subject", "Machu Picchu", 0.0, 0.3),
                                            graphic_timing.item("figure", "280 FEET", 0.5, 0.8)])
    cut = text.split().index("Picchu")
    for kind, spec in specs.items():
        for first, last in ((0, cut), (cut, len(text.split())), (0, len(text.split()))):
            kept = json.dumps(spec)
            plan = beat_cues.plan(kind, spec, beat(text, first, last), drawn if kind == "scale" else None)
            assert plan.place is None and json.dumps(spec) == kept


@real_ground
def test_a_route_a_span_and_a_scale_draw_the_whole_name_on_a_beat_cut_inside_it(tmp_path, monkeypatch):
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
    at = {"Lima": {**MACHU, "label": "Lima", "lat": -12.05, "lon": -77.04}, "Machu Picchu": MACHU}
    monkeypatch.setattr(geo, "locate", lambda topic, *a, **k: dict(at[topic["location"]["name"]]))
    text = "In 1450 the walls stood and in 1911 a party came back to Machu Picchu in Peru again."
    cut = beat(text, 0, text.split().index("Picchu"))
    photo = tmp_path / "photo.jpg"
    Image.new("RGB", (1080, 1920), (90, 90, 90)).save(photo)
    events = [{"year": 1450, "label": "Machu Picchu is built"}, {"year": 1911, "label": "Machu Picchu is seen"}]
    with graphics.poster_only():
        with beat_cues.drawing(beat_cues.Plan(cut, (0, 1), (0.4, 2.4))):
            graphics.render_timeline(events, tmp_path / "span.mp4", photo=photo)
        with beat_cues.drawing(beat_cues.Plan(cut)):
            graphics.render_route([{"place": name, "label": name, "country": "Peru"} for name in at],
                                  tmp_path / "route.mp4")
            graphics.render_scale({"value": 280.0, "unit": "ft", "subject": "Machu Picchu", "kind": "height",
                                   "approximate": False}, tmp_path / "scale.mp4")
    for clip in ("span", "route", "scale"):
        shown = " ".join(i["text"] for i in graphic_timing.read(tmp_path / f"{clip}.mp4")["items"]).upper()
        assert "MACHU PICCHU" in shown and shown.count("PICCHU") == shown.count("MACHU"), clip


# ----------------------------------------------------------------------------------------------------- the flight in
@pytest.mark.parametrize(("seconds", "least", "most"), [(3.0, 0.9, 1.1), (5.0, 1.5, 1.6), (6.0, 1.6, 1.8)])
def test_the_flight_is_as_long_as_the_beat_allows(seconds, least, most):
    clock = beat_cues.map_clock(seconds)
    assert least <= clock.settle <= most
    assert clock.name[0] == clock.pin < clock.settle < clock.around[0]            # with the pin; the neighbours after
    assert clock.line[1] - clock.settle <= 0.2
    if seconds == 3.0:
        assert clock.name[1] <= 1.2


@pytest.mark.parametrize("seconds", [2.7, 3.0, 3.5, 4.5, 6.0])
def test_its_words_are_read_within_the_beat(seconds):
    place = {**ANGKOR, "label": "Catherine Palace", "region": "Pushkin", "country": "Russia"}
    plan = beat_cues.plan("map", place, beat("They stood in Russia at this time and for many years after.", 0,
                                              9, step=seconds / 9))
    assert plan.holds and plan.place["name"] == "Catherine Palace"
    assert graphic_timing.reading_end(plan.clock.reading("Catherine Palace", "Pushkin, Russia")) <= seconds + 0.04
    assert beat_cues.MAP_MOVE_S[0] <= plan.clock.settle <= beat_cues.map_clock(seconds).settle


@pytest.mark.parametrize(("span", "across"), [(8.0, 48), (12.0, 60), (18.0, 60), (30.0, 60), (40.0, 68), (60.0, 90)])
def test_it_opens_on_the_continent(span, across):
    assert span * map_card.opening(span, beat_cues.map_clock(4.5)) == pytest.approx(across)


def test_the_site_glides_from_the_middle_of_the_first_frame_and_is_there_as_the_pin_lands():
    """Borobudur's layout holds it high in the frame, over its name: the flight opened on Australia and Antarctica."""
    clock, pin = beat_cues.map_clock(4.4), (480.0, 480.0)
    way = np.array([map_card.flown(i / 30, clock, pin, 1080, 1920) for i in range(80)])
    assert tuple(way[0]) == pytest.approx((540, 806.4)) and (way[math.ceil(clock.pin * 30):] == pin).all()
    assert (np.diff(way[:, 1]) <= 0).all() and np.abs(np.diff(way, 2, axis=0)).max() < 3          # no turn, no jerk


def test_a_short_flight_opens_no_wider_than_it_can_cross():
    """On a three-second beat a view 9 degrees across opens on some 37, not on 54: the map would only streak past."""
    clock = beat_cues.map_clock(3.0)
    assert 3.5 < map_card.opening(9.0, clock) < 4.2
    step = np.diff([math.log(map_card.camera(i / 30, clock, map_card.opening(9.0, clock))) for i in range(60)])
    assert step.max() < 0.09


def test_a_line_in_fast_flight_is_one_streak_not_a_comb():
    """Eight copies of a border 60 px apart at the frame's edge stood as eight lines."""
    im = Image.new("RGB", (1080, 1920))
    im.paste((255, 255, 255), (0, 1700, 1080, 1703))
    comb, streak = (np.asarray(graphics.shuttered(im, math.exp(0.2), (540, 600), apart).convert("L"))[1500:1900, 540]
                    .astype(int) for apart in (0.0, map_card.STREAK_PX))

    def dips(line):
        seen = line[line.nonzero()[0].min():line.nonzero()[0].max() + 1]
        return int((seen < seen.max() * 0.3).sum())
    assert dips(comb) > 15 and dips(streak) <= 4


@real_ground
@pytest.mark.parametrize(("lat", "lon"), [
    (-13.16, -72.55), (13.43, 103.83), (-7.6, 110.2), (59.7, 30.4), (24.1, 32.9), (17.0, -96.8), (-27.1, -109.3),
    (64.9, -18.6), (-41.0, 174.8), (71.3, -156.8), (-51.7, -57.9), (34.3, 108.9), (-20.3, 30.9), (19.8, -155.5),
    (-17.7, 178.8), (55.7, 37.6), (-54.8, -68.3), (40.4, -3.7)])
def test_every_piece_of_land_on_the_continents_view_is_land(lat, lon):
    """From Machu Picchu the Pacific was a slab of land with a straight edge: China, which passes the point opposite,
    was filled across the view. Each point of the widest sheet, against the countries' own polygons: a lake or a strait
    may differ here and there, never four points side by side."""
    across, w, h = 90.0, 1080, 1920
    view = graphics.PolarProjection(lon, lat, w / 2, h * 0.55, w / across)
    land, _home = graphics.view_masks(w, h, 0.0, 0.0, 1.0, None, down=8, polar=view)
    wrong = np.zeros((h // 48, w // 48), bool)
    for y in range(24, h, 48):
        for x in range(24, w - 24, 48):
            if math.hypot(x - w / 2, y - h * 0.55) / view.k > 100:
                continue
            at_lon, at_lat = view.inverse(x, y)
            around = land[y // 8 - 1:y // 8 + 2, x // 8 - 1:x // 8 + 2]
            if around.all() or not around.any():                       # off the coasts: one thing or the other
                wrong[y // 48, x // 48] = bool(around.all()) != (geo.ground_at(at_lon, at_lat) is not None)
    assert not (wrong[:-1, :-1] & wrong[1:, :-1] & wrong[:-1, 1:] & wrong[1:, 1:]).any()


@pytest.fixture(scope="module")
def flown(tmp_path_factory):
    """Angkor on a three-second beat that says the country alone, every frame."""
    if not geo.available():
        pytest.skip("no map data on this machine")
    out = tmp_path_factory.mktemp("map") / "graphic_map.mp4"
    frames: list[Image.Image] = []
    mp = pytest.MonkeyPatch()
    mp.setattr(graphics, "_encode", lambda images, path, *a, **k: frames.extend(images) or path)
    mp.setattr(graphics, "graded_frame", lambda *a, **k: None)
    for module in (graphics, map_card):
        mp.setattr(module, "VIDEO_FPS", 10)
    plan = beat_cues.plan("map", ANGKOR, beat(SAID, 8, 14, step=0.5))
    try:
        with beat_cues.drawing(plan):
            graphics.render_map(dict(ANGKOR), out)
    finally:
        mp.undo()
    return frames, json.loads(Path(f"{out}.layout.json").read_text("utf-8")), out


def test_angkors_map_has_its_pin_and_its_name(flown):
    frames, layout, out = flown
    assert layout["label"] == "Angkor" and layout["line"] == "Siem Reap, Cambodia" and layout["pin"]
    assert len(frames) == 30 and layout["opens"] > 3.5 * layout["span_close"]
    read = {i["text"] for i in graphic_timing.read(out)["items"] if not i["ambient"]}
    assert read == {"ANGKOR", "Siem Reap, Cambodia"}


def test_nothing_is_named_before_the_view_is_there_and_nothing_stands_still_after(flown):
    frames, layout, _out = flown
    x0, y0, x1, y1 = (round(v) for v in layout["label_box"])
    plate = [np.asarray(im.crop((x0 + 8, y0 + 8, x1 - 8, y1 - 8)).convert("L")).astype(int) for im in frames]
    lit = [int((p > 200).sum()) for p in plate]
    landed = math.ceil(layout["pin_s"] * 10) + 3
    assert lit[landed] == lit[-1] > 500                                         # in, and on the same pixels to the end
    assert max(lit[:int(layout["pin_s"] * 10)]) < 0.2 * lit[-1]
    ground = [np.asarray(im.crop((0, 1200, 1080, 1900)).convert("L")).astype(int) for im in frames]
    moved = [np.abs(b - a).mean() for a, b in zip(ground, ground[1:], strict=False)]
    assert min(moved) > 0                                                       # the drift, to the last frame


@real_ground
def test_each_sheet_of_the_flight_lies_exactly_on_the_next():
    """Two drawings of one coast blend with no double edge: the same point of the ground is the same point of the
    frame on both, and at the hand-over one sheet stands alone."""
    with geo.detail_view():
        _place, home, _c = graphics.resolved_site(dict(ANGKOR))
        ground = map_card.Ground(13.4333, 103.8333, 8.0, home, 270, 480, [(120.0, 200.0)], 6.0)
    pin = (120.0, 200.0)
    assert len(ground.further) == 3
    for scale in (0.5, 0.25):
        near, far = [s for s in (ground, *ground.further)][round(-math.log2(scale)) - 1:][:2]
        a, b = (cv.astype(int) for cv in (near.shown(scale, pin), far.shown(scale, pin)))
        assert (ground.frame(scale, pin) == far.shown(scale, pin)).all()
        assert np.abs(a - b).mean() < 6
        lit = [(c[..., 0] - c[..., 2] > 60).astype(np.uint8) for c in (a, b)]              # the lit country
        assert np.logical_and(*lit).sum() / np.logical_or(*lit).sum() > 0.85
