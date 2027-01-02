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


def beat(text, first, last=None, step=0.4, carried=False):
    """The beat of the text's words `first` to `last`, its neighbours' words beside it as a run has them."""
    count = len(text.split())
    last = min(count, first + 12) if last is None else last
    return beat_cues.Beat.cut(words(text, step), first * step, (last - first) * step, carried=carried)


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


ELLORA = {"label": "Kailasa Temple, Ellora Caves", "city": "Aurangabad", "region": "Maharashtra", "country": "India",
          "lat": 20.0239, "lon": 75.1792, "matched": "name", "approximate": False}


def shown(place, seconds, text, earlier=""):
    """(the map's name, the line under it) on a beat of `seconds` that says `text`, or None."""
    said = text.split()
    on = beat_cues.Beat(seconds, tuple((w, k * seconds / len(said)) for k, w in enumerate(said)), earlier=earlier)
    plan = beat_cues.plan("map", place, on)
    return (plan.place["name"], beat_cues.map_line(place, plan.place)) if plan.holds else None


@pytest.mark.parametrize(("seconds", "words_"), [
    (3.5, ("Kailasa Temple, Ellora Caves", "Aurangabad, India")), (3.0, ("Kailasa Temple, Ellora Caves", "India")),
    (2.6, ("Kailasa Temple, Ellora Caves", ""))])
def test_ellora_word_for_word(seconds, words_):
    """At 3.0 s the map was titled MAHARASHTRA, with its pin on the temple: the line goes before the name does."""
    assert shown(ELLORA, seconds, "At the Ellora Caves in Maharashtra, India,") == words_


def test_a_name_with_no_time_to_be_read_gives_way_to_a_part_of_its_own_then_to_its_city_never_to_a_region():
    long = {**ELLORA, "label": "Great Rock Temple of the Lord of Mount Kailasa, Ellora Caves"}
    assert shown(long, 2.6, "At the Ellora Caves in Maharashtra, India,") == ("Ellora Caves", "Aurangabad, India")
    town = {**ANGKOR, "label": "Temple Mountain of the Western Baray Reservoir", "region": "", "city": "Siem Reap"}
    text = "It was in Siem Reap, Cambodia then."
    assert shown(town, 2.6, text) == ("Siem Reap", "Cambodia")
    assert shown({**town, "city": "", "region": "Siem Reap"}, 2.6, text) is None
    assert shown({**town, "region": "Siem Reap"}, 2.6, text) is None            # recorded as both: which, nobody knows


BANK = json.loads((Path(__file__).parent / "fixtures" / "rc92_map_places.json").read_text("utf-8"))


@pytest.mark.parametrize("seconds", [2.6, 3.0, 3.5])
def test_every_place_of_the_bank_is_named_whole_on_a_short_beat(seconds):
    none = []
    for key, place in BANK.items():
        got = shown({"matched": "name", "approximate": False, **place}, seconds,
                    f"It stands in {place['label']} and was built there by many people")
        if got is None:
            none.append(key)
        else:
            assert got[0] == place["label"], key
    assert none == (["brontosaurus_wrong_head"] if seconds == 2.6 else [])      # 33 letters: read by 2.7 s


ROME = {**ANGKOR, "label": "Pantheon", "city": "Rome", "region": "Lazio", "country": "Italy"}
PARIS = {**ANGKOR, "label": "Notre-Dame de Paris", "city": "Paris", "region": "", "country": "France"}
NUREMBERG = {**ANGKOR, "label": "Nuremberg", "city": "Nuremberg", "region": "Bavaria", "country": "Germany"}
QUARRY = {**ANGKOR, "label": "Aswan Granite Quarries", "city": "Aswan", "region": "Upper Egypt", "country": "Egypt"}
LONDON = {**ANGKOR, "label": "British Museum", "city": "London", "region": "London", "country": "UK"}
GOBEKLI = {**ANGKOR, "label": "Gobekli Tepe", "region": "Southeastern Anatolia", "country": "Turkey"}


@pytest.mark.parametrize(("place", "text"), [
    (ANGKOR, "The prince was crowned near Phnom Penh, Cambodia"), (ANGKOR, "Near Phnom Penh, Cambodia, he was crowned"),
    (NUREMBERG, "He was born in Frankfurt, Germany"),
    (PARIS, "The Pantheon in Paris is older"), (ROME, "The Pantheon in Paris is older"),
    (GOBEKLI, "the narrow sea between Greece and Turkey"),
    ({**GOBEKLI, "country": "Greece"}, "between Greece and Turkey"),
    (ROME, "The aqueducts deliver water to Rome today"), (QUARRY, "the blocks were shipped from Aswan by river"),
    ({**MACHU, "country": "Mexico"}, "found in New Mexico last year")])
def test_a_line_about_another_place_there_gets_no_map_of_ours(place, text):
    assert shown(place, 4.0, text) is None
    assert shown(place, 4.0, "The workers cut it by hand over many years.", earlier=text) is None


@pytest.mark.parametrize(("place", "text"), [
    (ANGKOR, "Across Cambodia, builders cut stone"), (ANGKOR, "Angkor in Cambodia was a city"),
    (ROME, "a dome in Rome, still whole"), (ROME, "In ancient Rome, builders poured concrete"),
    (ROME, "The Pantheon in Rome is older"), (MACHU, "Machu Picchu in South America stands"),
    (MACHU, "Machu Picchu in July is dry"), (QUARRY, "Deep inside an ancient quarry in Aswan, the largest"),
    (QUARRY, "In Upper Egypt, workers cut granite"), (NUREMBERG, "Workers in Germany built it"),
    ({**ANGKOR, "label": "Paracas Peninsula", "city": "Ica", "region": "Ica", "country": "Peru"},
     "On the Paracas Peninsula in Ica, Peru,"),
    ({**ANGKOR, "label": "Paracas", "city": "Ica", "region": "Ica", "country": "Peru"}, "At Paracas in Ica, Peru,"),
    (LONDON, "The British Museum in the UK holds it"), (LONDON, "The British Museum in Britain holds it"),
    (LONDON, "The British Museum in Bloomsbury holds it"), (MACHU, "Machu Picchu in the Andes was built"),
    ({**ANGKOR, "label": "Nan Madol", "region": "Pohnpei", "country": "Micronesia"}, "Nan Madol in the Pacific is"),
    ({**ANGKOR, "label": "Catherine Palace", "city": "Pushkin", "region": "Pushkin", "country": "Russia"},
     "The Catherine Palace in St Petersburg was"),
    ({**ANGKOR, "label": "Odessa", "city": "Odesa Oblast", "region": "Odesa Oblast", "country": "Ukraine"},
     "the 1941 Siege of Odesa began"),
    ({**ANGKOR, "label": "Wieliczka", "city": "Lesser Poland", "region": "Lesser Poland", "country": "Poland"},
     "Near Krakow in southern Poland, the mine's rock salt"),
    ({**ANGKOR, "label": "Tongeren", "city": "Tongeren", "region": "Limburg", "country": "Belgium"},
     "Located in Tongeren within South East Flanders, Belgium,")])
def test_a_line_about_our_place_keeps_its_map(place, text):
    assert shown(place, 4.0, text)[0] == ("Odesa" if "Odesa" in text else place["label"])       # as the voice says it


def test_a_country_across_the_cut_from_our_own_town_keeps_its_map():
    text = "Located in Tongeren within South East Flanders, Belgium, its collection began in the last century."
    place = {**ANGKOR, "label": "Tongeren", "city": "Tongeren", "region": "Limburg", "country": "Belgium"}
    assert beat_cues.plan("map", place, beat(text, text.split().index("Belgium,"))).place["name"] == "Tongeren"


def test_a_site_whose_name_cannot_be_drawn_keeps_a_photograph_and_holds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(map_card, "title_sizes", lambda *a: [])
    monkeypatch.setattr(map_card, "plate_words", lambda *a: [])
    said = {"name": "Angkor", "level": "site"}
    assert map_card.drawable(ANGKOR, said, 1080, 1920) is None
    assert map_card.render(dict(ANGKOR), tmp_path / "graphic_map.mp4", 1080, 1920) is None          # and nothing raised
    monkeypatch.setattr(map_card, "title_sizes", lambda name, *a: [1] if name == "Siem Reap" else [])
    town = {"name": "Siem Reap", "level": "city"}
    assert map_card.drawable({**ANGKOR, "city": "Siem Reap"}, said, 1080, 1920) == town
    assert map_card.drawable(ANGKOR, said, 1080, 1920) is None                                      # its region: never


def test_a_polygons_distance_is_reckoned_once_for_each_centre(monkeypatch):
    asked = []
    real = geo._nearest_vertex
    monkeypatch.setattr(geo, "_nearest_vertex", lambda *a: asked.append(1) or real(*a))
    ring, other = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)], [(50.0, 0.0), (60.0, 0.0), (60.0, 10.0)]
    for _ in range(3):
        assert geo.nearest_vertex(ring, 0.0, 5.0) == pytest.approx(5.0) and geo.nearest_vertex(other, 0.0, 5.0) > 49
    assert len(asked) == 2
    assert geo.nearest_vertex(ring, 10.0, 12.0) == pytest.approx(2.0) and len(asked) == 3


def test_a_long_name_is_also_tried_on_two_rows():
    """Beside Peru's coast the one row of MACHU PICCHU had no sea, and the name went small onto the plate."""
    rows = {(tuple(w[0]), len(w[2])) for w in map_card.title_sizes("Machu Picchu", "Cusco, Peru", 1080, 1920)}
    assert {(("MACHU PICCHU",), 1), (("MACHU", "PICCHU"), 1)} <= rows
    assert all(len(w[0]) == 1 for w in map_card.title_sizes("Borobudur", "Java, Indonesia", 1080, 1920))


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


def test_the_pin_falls_a_short_way_onto_its_site():
    """From 156 px up it hung over Thailand on its way to Angkor: now no more than a tenth of a second clear of its
    site."""
    clock = beat_cues.map_clock(4.4)
    poses = [map_card.dropped(clock.pin + k / 1000, clock) for k in range(-600, 1000)]
    high = [p for p in poses if p.visible and p.alpha >= 0.5 and -p.drop * map_card.PIN_K > 20]
    assert 0 < len(high) <= 100 and min(p.drop for p in poses if p.visible) * map_card.PIN_K >= -52
    assert poses[600].drop == 0 and all(p.drop == 0 and p.alpha == 1 for p in poses[600:])
    assert all(b.drop >= a.drop for a, b in zip(poses, poses[1:], strict=False) if a.visible)


@pytest.mark.parametrize(("seconds", "rings"), [(3.0, 1), (4.5, 2), (4.96, 2), (6.0, 2), (8.5, 4)])
def test_a_ring_runs_out_as_the_pin_lands_and_calm_ones_follow_none_cut_off(seconds, rings):
    """The operator, 2026-12-28: where has the circle round the pin gone?"""
    clock, last_s = beat_cues.map_clock(seconds), seconds - 1 / 30
    on = [map_card.rung(t / 1000, clock, last_s) for t in range(round(last_s * 1000) + 1)]
    begins = [k / 1000 for k in range(1, len(on)) if on[k] and (not on[k - 1] or on[k][0] < on[k - 1][0])]
    assert len(begins) == rings and begins[0] == pytest.approx(clock.pin, abs=0.002) and on[-1] is None
    assert np.diff(begins) == pytest.approx([1.6] * (rings - 1), abs=0.002)
    ends = [on[k - 1][2] for k in range(1, len(on)) if on[k - 1] and not on[k]]
    assert len(ends) == rings and max(ends) < 0.01                                           # each fades right out
    landing, calm = (max((r[2] for r in on if r and r[1] == of[3]), default=0) for of in (
        map_card.LANDING_RING, map_card.CALM_RING))
    assert landing > 0.9 and (rings == 1 or 0.4 < calm < 0.7 * landing)


def test_a_ring_shows_on_the_lit_country_and_keeps_off_free_words_and_captions():
    lit = Image.new("RGB", (1080, 1920), (216, 168, 70))
    at, ring = (540.0, 700.0), (120.0, 8.0, 0.9)
    got = np.asarray(map_card.draw_ring(lit.copy(), at, 1.0, ring, 500.0)).astype(int)
    changed = np.abs(got - np.asarray(lit).astype(int)).max(axis=2) > 25
    ys, xs = changed.nonzero()
    assert xs.min() == pytest.approx(540 - 70, abs=4) and ys.max() == pytest.approx(700 + 70, abs=4)       # centred
    assert (np.asarray(lit).astype(int) - got)[changed].max() > 90                           # its casing: gold on gold
    free = map_card.Title((), None, (), None, "ls", (100, 760, 500, 900))
    room = map_card.ring_room(free, at, False, 1080, 1920, 1.0)
    assert room == pytest.approx(math.hypot(40, 60) - map_card.RING_AIR)
    small = np.asarray(map_card.draw_ring(lit.copy(), at, 1.0, (230.0, 8.0, 0.9), room)).astype(int)
    assert not (np.abs(small - np.asarray(lit).astype(int)).max(axis=2) > 25)[760:900, 100:500].any()
    assert map_card.ring_room(free, at, True, 1080, 1920, 1.0) > 300                         # under the plate
    assert map_card.ring_room(free, (540.0, 1085.0), True, 1080, 1920, 1.0) < 60             # over the captions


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
    pins, draw = [], graphics._draw_pin

    def record_pin(im, tip, k, pose, *, ink_edge):
        pins.append((tip, pose, ink_edge))
        return draw(im, tip, k, pose, ink_edge=ink_edge)

    mp.setattr(graphics, "_draw_pin", record_pin)
    for module in (graphics, map_card):
        mp.setattr(module, "VIDEO_FPS", 10)
    plan = beat_cues.plan("map", ANGKOR, beat(SAID, 8, 14, step=0.5))
    try:
        with beat_cues.drawing(plan):
            graphics.render_map(dict(ANGKOR), out)
    finally:
        mp.undo()
    layout = json.loads(Path(f"{out}.layout.json").read_text("utf-8"))
    layout["pins"] = pins
    return frames, layout, out


def test_angkors_map_has_its_pin_and_its_name(flown):
    frames, layout, out = flown
    assert layout["label"] == "Angkor" and layout["line"] == "Siem Reap, Cambodia" and layout["pin"]
    assert len(frames) == 30 and layout["opens"] > 3.5 * layout["span_close"]
    read = {i["text"] for i in graphic_timing.read(out)["items"] if not i["ambient"]}
    assert read == {"ANGKOR", "Siem Reap, Cambodia"}


def test_the_pins_tip_lands_on_the_site(flown):
    """On the ground's own point: where the frame's projection puts the coordinates."""
    frames, layout, _out = flown
    at = graphics.PolarProjection(*layout["anchor_lonlat"], *layout["anchor"], 1080 / layout["span_close"])
    assert len(layout["pins"]) == len(frames)
    edges = {edge for _, _, edge in layout["pins"]}
    assert len(edges) == 1 and None not in edges  # one outline chosen on the resting ground for the whole flight
    for k, (tip, pose, _) in enumerate(layout["pins"]):
        if k / 10 >= layout["pin_s"]:
            assert pose.visible and pose.drop == 0 and tip == pytest.approx(at(ANGKOR["lon"], ANGKOR["lat"]), abs=0.5)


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
