"""rc92, graphics redesign B: the Reel's map (src/map_card.py) on the product's own ground."""
import json
from pathlib import Path
import math

import numpy as np
import pytest
from omission_ledger import omission_ledger as omission_ledger
from PIL import Image

from src import beat_cues, brand, geo, graphics, map_card
from src import graphic_timing as gt

pytestmark = pytest.mark.skipif(not geo.available(), reason="no map data on this machine")

# each contested place the operator named, with every state that claims it as the topic's country
CONTESTED = [
    ("Laayoune", 27.1536, -13.2033, ("Morocco", "Western Sahara")),
    ("Simferopol", 44.9521, 34.1024, ("Russia", "Ukraine")),
    ("Srinagar", 34.0837, 74.7973, ("India", "Pakistan")),
    ("Taipei", 25.0330, 121.5654, ("China", "Taiwan")),
    ("Stanley", -51.6977, -57.8517, ("Argentina", "United Kingdom")),
    ("Yuzhno-Kurilsk", 44.0310, 145.8620, ("Russia", "Japan")),
]
CASES = [(name, lat, lon, who) for name, lat, lon, claimants in CONTESTED for who in claimants]


def place(label, lat, lon, country, **more):
    return {"label": label, "lat": lat, "lon": lon, "country": country, "matched": "name", "approximate": False, **more}


@pytest.mark.parametrize(("name", "lat", "lon", "claimant"), CASES)
def test_contested_ground_is_no_claimants(name, lat, lon, claimant):
    """Whoever the topic names: no country lit, none named, and with that claimant lit beside it the contested ground
    keeps the product's neutral tone, to the pixel."""
    with geo.detail_view():
        asked = place(name, lat, lon, claimant, region=f"{name} region, {claimant}")
        got, home, contested = graphics.resolved_site(asked)
        assert home is None and contested
        title, line = map_card.place_lines(got, home, contested)
        assert title == name and geo.fold(claimant) not in geo.fold(line) and line == f"{name} region"
        state = geo.find_country(claimant)
        lit = next(c for c in geo.countries() if state is not None and geo.same_entity(c, state)) \
            if any(state is not None and geo.same_entity(c, state) for c in geo.countries()) else None
        ground = map_card.Ground(lat, lon, 4.0, lit, 270, 480, [(135.0, 240.0)])
        neutral = next(c for c in geo.countries() if c.get("neutral"))
        w, h = ground.base.shape[1], ground.base.shape[0]
        _land, held = graphics.view_masks(w, h, 0, 0, 1, neutral, polar=ground.project)
        import cv2
        inside = cv2.erode(held.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0      # off its dashed edge and coast
        assert inside.any()
        tone = ground.base[inside].astype(int)
        assert np.abs(np.median(tone, axis=0) - np.array(brand.NEUTRAL_LAND)).max() <= 1
        if lit is not None:
            _l, home_on = graphics.view_masks(w, h, 0, 0, 1, lit, polar=ground.project)
            assert not (home_on & inside).any()


@pytest.mark.parametrize("claimant", ["China", "Taiwan"])
def test_the_slide_and_the_documentary_name_no_claimant_either(claimant, monkeypatch, tmp_path):
    """The slide of Taipei wrote "TAIPEI REGION, TAIWAN, TAIWAN" where the topic's region held the country."""
    drawn = []
    monkeypatch.setattr(graphics, "_render_map", lambda place_, *a, **k: drawn.append(place_))
    graphics.render_locator(place("Taipei", 25.033, 121.5654, claimant, region=f"Taipei region, {claimant}"),
                            tmp_path / "graphic_map.mp4", 1440, 1800)
    assert graphics.region_line(drawn[0]) == "TAIPEI REGION" and geo.fold(claimant) not in geo.fold(str(drawn[0]))


def test_a_country_round_the_far_side_of_the_world_is_no_land_here():
    """From Xi'an the point opposite lies in Chile: its outline is a ring round the whole view, and the wide base of
    the opening filled every sea with it."""
    with geo.detail_view():
        view = graphics.PolarProjection(108.94, 34.26, 270, 400, 10.0)
        land, _ = graphics.view_masks(540, 960, 0, 0, 1, None, polar=view)
    x, y = view(125.0, 28.0)                    # the East China Sea
    assert not land[round(y), round(x)] and land[400, 270]


@pytest.mark.parametrize(("record", "kind"), [
    ({"lat": 1.0, "lon": 2.0, "matched": "name"}, "point"),
    ({"lat": 1.0, "lon": 2.0, "matched": "city", "approximate": True}, "point"),
    ({"lat": 1.0, "lon": 2.0, "matched": "region", "approximate": True}, "area"),
    ({"lat": 1.0, "lon": 2.0, "label": "Nazca", "region": "Nazca", "approximate": True}, "area"),
    ({"lat": 1.0, "lon": 2.0, "approximate": False}, "point"),
    ({"lat": 1.0, "lon": 2.0}, "unknown"),
    ({"lat": None, "lon": 2.0, "matched": "name"}, "unknown"),
    ({"lat": math.nan, "lon": 2.0, "matched": "name"}, "unknown"),
])
def test_what_a_place_is(record, kind):
    assert geo.place_kind(record) == kind


def test_an_unknown_place_gets_no_map(tmp_path):
    assert graphics.render_map({"label": "Somewhere", "lat": 1.0, "lon": 2.0, "country": "Kenya"},
                               tmp_path / "graphic_map.mp4") is None


def test_a_regions_point_says_it_is_approximate_and_its_sourced_extent_does_not():
    region = place("Nazca", -14.8, -74.9, "Peru", region="Nazca", matched="region", approximate=True)
    with geo.detail_view():
        _got, home, contested = graphics.resolved_site(region)
        assert map_card.place_lines(region, home, contested) == ("Nazca", "Approximate location, Peru")
        known = {**region, "region": "Ica Region", "extent": {"radius_km": 25, "source": "a survey"}}
        assert map_card.place_lines(known, home, contested) == ("Nazca", "Ica Region, Peru")
        ground = map_card.Ground(-14.8, -74.9, 8.0, home, 180, 320, [(90.0, 160.0)])
        mask = map_card.extent_mask(ground, known)
        assert mask is not None and mask[int(ground.site[1]), int(ground.site[0])] > 200
        coast = {**known, "lat": -15.4, "lon": -75.2, "extent": {"radius_km": 90, "source": "a survey"}}
        cut = map_card.extent_mask(ground, coast)
        x, y = ground.project(-75.9, -15.6)                                       # on the ocean, inside the circle
        assert cut[round(y), round(x)] == 0
        assert map_card.extent_mask(ground, {**known, "extent": {"radius_km": 25}}) is None      # no source, no area


def test_the_line_names_each_part_once():
    home = {"display": "Turkey", "full_name": "Turkey", "names": {"turkey"}, "short_names": []}
    got = map_card.place_lines(place("Derinkuyu", 38.4, 34.7, "", region="Cappadocia, Turkey"), home, False)
    assert got == ("Derinkuyu", "Cappadocia, Turkey")
    assert map_card.place_lines(place("Damascus Old City", 33.5, 36.3, "", region="Levant", city="Damascus"), None,
                                False) == ("Damascus Old City", "")                       # wider than the country
    egypt = place("Aswan Granite Quarries", 24.1, 32.9, "Egypt", region="Upper Egypt", city="Aswan")
    at_home = {"display": "Egypt", "full_name": "Egypt", "names": {"egypt"}, "short_names": []}
    assert map_card.place_lines(egypt, at_home, False)[1] == "Egypt"
    got = map_card.place_lines(place("Pantheon", 41.9, 12.5, "Turkey", region="Lazio", city="Rome"), home, False)
    assert got == ("Pantheon", "Rome, Turkey")
    got = map_card.place_lines(place("Xi'an", 34.3, 108.9, "Turkey", region="Shaanxi", city="Xi'an"), home, False)
    assert got == ("Xi'an", "Shaanxi, Turkey")


def test_a_long_name_breaks_after_its_hyphens_and_a_long_word_keeps_its_map():
    lines, font, _line, _f = map_card.set_title("Port-aux-Francais", "France", 1080, 1920)
    assert len(lines) == 2 and lines[0].endswith("-") and " " not in "".join(lines) and font.size >= 96
    word = "Llanfairpwllgwyngyll"
    lines, font, _line, _f = map_card.set_title(word, "", 1080, 1920)
    assert lines == [word.upper()] and font.size < 96


class _Shores:
    """The map whose ground each scale of the move shows as `at` says: (scale) -> whose it is, a frame."""
    span, size = 6.0, (1080, 1920)

    def __init__(self, at):
        self.at = at

    def strip(self, scale, pin, height):
        import cv2
        w, h = round(1080 * map_card.SKETCH), round(height * map_card.SKETCH)
        return cv2.resize(self.at(scale), (w, h), interpolation=cv2.INTER_NEAREST)


HOME, OTHER = map_card.HOME, map_card.OTHER
CLOCK = beat_cues.map_clock(4.5)


def _ground(*boxes):
    """A frame of sea with (whose, x0, y0, x1, y1) on it, in the Reel's pixels."""
    frame = np.zeros((1920, 1080), np.uint8)
    for whose, x0, y0, x1, y1 in boxes:
        frame[y0:y1, x0:x1] = whose
    return frame


def _found(at, *spots, home=True):
    titles = {(x, y): map_card.Title((), None, (), None, "ls", (x, y, x + 300, y + 130)) for x, y in spots}
    views = [map_card.View(f"{x},{y}", title, (540.0, 800.0)) for (x, y), title in titles.items()]
    found = map_card.sea_places(_Shores(at), [(6.0, [(0.0, views)])], 4.0, home, CLOCK)
    assert all(one.ground == "sea" for one in found)
    return [one.view.name for one in found]


def test_a_name_stands_on_open_sea_and_on_no_ground_at_all():
    """The operator, 2026-12-25: "Damascus" on Turkey reads as Turkey, and "Alexandria" in the middle of Egypt as a
    place there. No country's ground, its own neither; no coast; no sea before another country's coast."""
    frame = _ground((HOME, 540, 600, 1080, 1500), (OTHER, 540, 0, 1080, 500), (OTHER, 0, 1400, 300, 1920))
    got = _found(lambda scale: frame, (100, 700), (620, 900), (620, 200), (400, 900), (100, 1210))
    assert got == ["100,700"]
    assert _found(lambda scale: frame, (100, 1210), home=False) == ["100,1210"]


def test_a_place_holds_on_every_frame_that_shows_the_words():
    """Rome: Sicily stood under "Pantheon" on the first frames alone. The name comes in on the last of the flight: what
    passes there before it does is no matter, what does after it is."""
    first = map_card.camera(CLOCK.name[0], CLOCK, map_card.opening(6.0, CLOCK))

    def at(islet_until):
        return lambda scale: _ground((HOME, 540, 600, 1080, 1500), *([(HOME, 200, 760, 240, 800)]
                                                                     if scale < islet_until else []))
    assert _found(at(first * 1.02), (100, 700)) == [] and _found(at(first * 1.02), (100, 1200)) == ["100,1200"]
    assert _found(at(first * 0.98), (100, 700)) == ["100,700"]
    assert _found(lambda scale: _ground((HOME, 200, 760, 210, 770)), (100, 700)) == []          # an islet is enough


def test_every_place_tried_for_the_words_is_beside_the_pin():
    """Name and pin are one thing to read: no more than BESIDE px between them."""
    words = map_card.title_sizes("Nazca", "Peru", 1080, 1920)[0]
    tried = map_card.views(words, 520.0, 1080, 1920, 700.0)
    gaps = [map_card.apart(v.title, v.pin, 1.0) for v in tried]
    assert len(tried) > 20 and max(gaps) <= map_card.BESIDE and min(gaps) >= 30
    title = map_card.Title((), None, (), None, "ls", (100, 1000, 400, 1100))
    assert map_card.apart(title, (250.0, 900.0), 1.0) == 100


def _placed(monkeypatch, asked):
    """Where the words of a map stand, without its picture."""
    monkeypatch.setattr(map_card, "Ground", lambda *a: None)
    got, home, contested = graphics.resolved_site(asked)
    name, line = map_card.place_lines(got, home, contested)
    best, _ground, lat, lon = map_card.chosen(name, line, got["lat"], got["lon"], home, contested, False, 135, 1080,
                                              1920)
    return best, home, lat, lon


def test_a_small_country_is_whole_in_the_frame_across_the_date_line(monkeypatch):
    """Fiji: its main island was cut by the frame."""
    with geo.detail_view():
        best, home, lat, lon = _placed(monkeypatch, place("Levuka", -17.68, 178.83, "Fiji"))
        main = map_card.main_box(map_card.home_near(lat, lon, home))
        end = map_card.camera(134 / 30, map_card.clock_now())
        assert map_card.in_frame(main, best.span, *best.view.pin, end, 1080, 1920)


def test_a_plate_keeps_off_other_countries_from_the_first_frame(monkeypatch):
    """Aswan: under its pin the plate lay on Sudan while the view opened, though little of it did at rest."""
    with geo.detail_view():
        best, *_ = _placed(monkeypatch, place("Aswan Granite Quarries", 24.0767, 32.8958, "Egypt"))
    assert best.ground == "plate" and best.view.title.box[3] < best.view.pin[1]


def test_a_country_alone_has_no_pin(monkeypatch, tmp_path):
    """Iceland as a topic: a pin in its middle would point at a site there."""
    drawn = []
    monkeypatch.setattr(graphics, "_draw_pin", lambda im, *a: drawn.append(a) or im)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
    monkeypatch.setattr(graphics, "_encode", lambda images, path, *a, **k: list(images) and path)
    out = tmp_path / "graphic_map.mp4"
    with graphics.resting_only(), graphics.poster_only(), beat_cues.drawing(beat_cues.Plan(beat_cues.Beat(4.0))):
        graphics.render_map(place("Iceland", 64.9, -18.6, "Iceland"), out)
    layout = json.loads((tmp_path / "graphic_map.mp4.layout.json").read_text("utf-8"))
    assert layout["on"] == "plate" and not layout["pin"] and not drawn and layout["label"] == "Iceland"


@pytest.mark.parametrize(("name", "country", "lat", "lon"), [
    ("Easter Island", "Chile", -27.12, -109.35), ("Sicily", "Italy", 37.08, 15.28),
    ("Sardinia", "Italy", 40.0, 9.1), ("Corsica", "France", 42.2, 9.1), ("Tasmania", "Australia", -42.0, 146.6),
    ("Scotland", "United Kingdom", 56.8, -4.2)])
def test_a_region_keeps_its_own_place_and_its_pin(name, country, lat, lon, monkeypatch):
    """Rapa Nui's "EASTER ISLAND, Chile" stood on mainland Chile, "SICILY, Italy" near Rome: their names are among the
    country's own hints. The pin's point is on the region's own ground, and the name beside it or on its plate."""
    shown = {}
    drawn = map_card.chosen

    def keep(*a):
        shown["best"], ground, shown["lat"], shown["lon"] = drawn(*a)
        shown["whole"] = a[6]
        raise StopIteration
    monkeypatch.setattr(map_card, "Ground", lambda *a: None)
    monkeypatch.setattr(map_card, "chosen", keep)
    said = {"name": name, "level": "region"}
    with geo.detail_view(), pytest.raises(StopIteration):
        got, home, contested = graphics.resolved_site(place(name, lat, lon, country, region=name))
        map_card._render(got, home, contested, said, "point", Path("x.mp4"), 1080, 1920)
    assert not shown["whole"] and abs(shown["lat"] - lat) < 0.3 and abs(shown["lon"] - lon) < 0.4
    best = shown["best"]
    assert map_card.apart(best.view.title, best.view.pin, 1.0) <= map_card.BESIDE
    with geo.detail_view():
        from shapely import Point
        near = map_card.home_near(shown["lat"], shown["lon"], home)
        assert near.distance(Point(0, 0)) < 0.1                         # its own ground is at the pin's point


PLACES = json.loads((Path(__file__).parent / "fixtures" / "rc92_map_places.json").read_text("utf-8"))


@pytest.mark.parametrize("topic", sorted(PLACES))
def test_no_topics_name_stands_on_another_countrys_ground(topic, monkeypatch):
    """Every topic of the bank (2026-12-25), against Natural Earth's own polygons rather than the card's masks: at each
    sampled moment the words stand on no country and beside the pin, or on the plate, whose pointer is the pin."""
    from shapely import box
    monkeypatch.setattr(graphics, "relief_base", lambda _lat, _lon, w, h, *a, **k: Image.new("RGB", (w, h)))
    with geo.detail_view():
        got, home, contested = graphics.resolved_site(place(**PLACES[topic]))
        said = {"name": str(got["label"]), "level": "site"}
        said = map_card.drawable(got, said, 1080, 1920)
        name, line = map_card.place_lines(map_card.as_said(got, said), home, contested)
        best, ground, lat, lon = map_card.chosen(name, line, got["lat"], got["lon"], home, contested, False, 135, 1080,
                                                 1920)
        px, py = best.view.pin
        x0, y0, x1, y1 = best.view.title.box
        if best.ground == "plate":
            assert abs((x0 + x1) / 2 - px) <= 2 and (y1 < py or y0 > py)
            return
        assert best.ground == "sea" and map_card.apart(best.view.title, best.view.pin, 1.0) <= map_card.BESIDE
        at = graphics.PolarProjection(lon, lat, 0.0, 0.0, 1.0)
        near = []
        for country in geo.countries():
            for poly in country["polygons"]:
                if abs((poly[0][0][0] - lon + 180) % 360 - 180) < 90:
                    near.append((country["display"], geo.map_geometry.polygon([at.ring(poly[0])])))
        clock = map_card.clock_now()
        for t in (clock.name[0], clock.name[1], clock.settle, 3.0, 134 / 30):
            k = ground.k * map_card.camera(t, clock, map_card.opening(best.span, clock))
            words = box((x0 - px) / k, (y0 - py) / k, (x1 - px) / k, (y1 - py) / k)
            assert [who for who, land in near if land.intersects(words)] == [], (topic, t)


def _bank():
    from pathlib import Path
    data = Path(__file__).resolve().parent.parent / "data"
    bank = json.loads((data / "topics" / "topic_bank.json").read_text("utf-8"))
    return [t for t in (bank.get("topics", bank) if isinstance(bank, dict) else bank) if t.get("location")]


@pytest.mark.parametrize(("name", "city", "region", "country", "line"), [
    ("The Golden Horn", "Constantinople / Istanbul", "", "Turkey", "Istanbul, Turkey"),
    ("Newgrange", "", "County Meath / Boyne Valley", "Ireland", "Boyne Valley, Ireland"),
    ("Nan Madol", "", "Pohnpei State", "Federated States of Micronesia", None),
    ("Bougainville Copper Mine", "", "Autonomous Region of Bougainville", "Papua New Guinea", None),
    ("Trinity Site", "", "White Sands Missile Range, New Mexico", "United States", None),
    ("Port-aux-Francais", "", "", "French Southern and Antarctic Lands", "French Southern and Antarctic Lands")])
def test_a_long_line_never_costs_the_map(name, city, region, country, line):
    whole = ", ".join(p for p in (city or region, country) if p)
    plates = map_card.plate_words(name, whole, 1080, 1920)
    assert plates and all(len(rows) <= 2 and len(under) == 1 for rows, _f, under, _l in plates)
    got = plates[0][2][0]
    assert got in map_card.line_forms(whole) and got.endswith(country) and (line is None or got in (line, whole))
    for form in map_card.line_forms(whole):         # and on the sea: two rows of the name and one of the line, or none
        assert all(len(w[0]) <= 2 and len(w[2]) == 1 for w in map_card.title_sizes(name, form, 1080, 1920))


def test_every_topic_of_the_bank_has_words_for_its_map():
    for topic in _bank():
        loc = topic["location"]
        for area in {str(loc.get(k) or "") for k in ("city", "region")}:
            whole = ", ".join(p for p in (area, str(loc.get("country") or "")) if p)
            said = map_card.drawable({**loc, "label": loc.get("name")}, {"name": str(loc.get("name")), "level": "site"},
                                     1080, 1920)["name"]
            assert map_card.plate_words(said, whole, 1080, 1920), topic["id"]


def test_a_line_that_cannot_be_drawn_is_refused_with_its_reason(monkeypatch):
    monkeypatch.setattr(map_card, "span_for", lambda lat, lon, *a: (9.0, lat, lon))
    with pytest.raises(graphics.LayoutError, match="no plate in the frame holds 'Site' and 'QQ"):
        map_card.chosen("Site", "Q" * 90, 0.0, 0.0, None, True, False, 90, 1080, 1920)


SITES = {"label": "Damascus Old City", "country": "Syria"}


@pytest.mark.parametrize(("place_", "text", "said"), [
    (SITES, "forged into swords within Damascus,", ("Damascus Old City", "site")),       # never a part of a name
    (SITES, "taken from historical Damascus steel ranged", None),
    ({"label": "Odessa", "country": "Ukraine"}, "aircraft targeted Odesa with bombs", ("Odesa", "site")),
    ({"label": "Meybod Yakhchal", "country": "Iran"}, "In the deserts of Iran, engineers built yakhch\u0101ls",
     ("Iran", "country")),
    ({"label": "Paracas Peninsula", "country": "Peru"}, "Ancient Peruvian surgeons avoided", None),
    ({"label": "Beinecke Library", "country": "USA"}, "American cryptographers of both World Wars", None),
    ({"label": "Beinecke Library", "country": "USA"}, "kept in the United States today", ("USA", "country")),
    ({"label": "Pantheon", "city": "Rome", "country": "Italy"}, "a dome in Rome, still whole", ("Rome", "city")),
    ({"label": "Derinkuyu Underground City", "region": "Cappadocia"}, "the underground city was dug", None),
    ({"label": "The Golden Horn", "country": "Turkey"}, "the Golden Horn using Greek fire",
     ("The Golden Horn", "site")),
])
def test_the_map_shows_the_place_its_line_names(place_, text, said):
    got = beat_cues.place_said(place_, text)
    assert (got and (got["name"], got["level"])) == said


def test_a_wider_name_takes_nothing_narrower_with_it():
    at = place("Pantheon", 41.9, 12.5, "Italy", city="Rome", region="Lazio")
    home = {"display": "Italy", "full_name": "Italy", "names": {"italy"}, "short_names": []}
    for name, level, line in (("Pantheon", "site", "Rome, Italy"), ("Rome", "city", "Italy"), ("Italy", "country", "")):
        got = map_card.as_said(at, {"name": name, "level": level})
        assert map_card.place_lines(got, home, False) == (name, line)


@pytest.mark.parametrize("seconds", [2.5, 3.0, 4.5, 6.0])
def test_the_camera_settles_and_never_stops(seconds):
    clock = beat_cues.map_clock(seconds)
    scale = [map_card.camera(i / 30, clock, 5.0) for i in range(round(seconds * 30))]
    assert scale[0] == pytest.approx(1 / 5.0, rel=0.07) and map_card.camera(clock.settle, clock, 5.0) == 1.0
    step = np.diff(np.log(scale))
    assert (step > 0).all()                                                       # always closer, never still
    rest = math.ceil(clock.settle * 30)
    assert step[rest:].max() == pytest.approx(map_card.DRIFT_RATE / 30, rel=1e-3)
    assert np.abs(np.diff(step))[rest - 2:].max() < 0.006                         # and no jerk where the two meet
    faster = np.sign(np.round(np.diff(step[:rest]), 9))      # it gathers speed once, then loses it: one move, no second
    faster = faster[faster != 0]                             # (a flight of 30 frames is even at its 15th: 0, or 1e-16)
    assert faster[0] == 1 and faster[-1] == -1 and np.count_nonzero(np.diff(faster)) == 1


@pytest.fixture(scope="module")
def drawn(tmp_path_factory):
    """A real place drawn for a two-second beat: its frames, and the records beside the clip."""
    out = tmp_path_factory.mktemp("map") / "graphic_map.mp4"
    frames: list[Image.Image] = []
    mp = pytest.MonkeyPatch()

    def keep(images, path, n, width, height):
        frames.extend(images)
        assert len(frames) == n
        return path
    mp.setattr(graphics, "_encode", keep)
    mp.setattr(graphics, "graded_frame", lambda *a, **k: None)
    mp.setattr(graphics, "VIDEO_FPS", 10)
    mp.setattr(map_card, "VIDEO_FPS", 10)
    try:
        with beat_cues.drawing(beat_cues.Plan(beat_cues.Beat(2.0))):
            graphics.render_map(place("Meybod Yakhchal", 32.2269, 54.0086, "Iran", region="Yazd"), out)
    finally:
        mp.undo()
    return out, frames, json.loads((out.parent / "graphic_map.mp4.layout.json").read_text("utf-8"))


def test_the_map_lasts_its_beat_and_names_the_place_as_it_lands(drawn):
    out, frames, layout = drawn
    assert len(frames) == 20 and layout["beat_s"] == 2.0
    rec = gt.read(out)
    starts = [i["start"] for i in rec["items"] if not i["ambient"]]
    assert min(starts) == pytest.approx(layout["pin_s"], abs=0.01) and max(
        i["land"] for i in rec["items"] if not i["ambient"]) <= 1.2
    assert " ".join(i["text"] for i in rec["items"] if not i["ambient"]).startswith("MEYBOD YAKHCHAL Yazd, Iran")


def test_its_words_and_pin_keep_the_safe_box_and_read(drawn):
    out, _frames, layout = drawn
    bx0, by0, bx1, by1 = graphics.get_text_box(1080, 1920)
    x0, y0, x1, y1 = layout["label_box"]
    assert bx0 - 2 <= x0 and by0 <= y0 and x1 <= bx1 + 2 and y1 <= by1 + 2
    assert by0 <= layout["marker_box"][1] and layout["marker_box"][3] <= by1
    assert not graphics.LayoutConstraintSolver.boxes_intersect(layout["label_box"], layout["marker_box"], 8)
    rows = json.loads((out.parent / "graphic_map.mp4.contrast.json").read_text("utf-8"))["elements"]
    assert {r["name"] for r in rows} >= {"place", "region"}
    assert all(r["drawn"] >= brand.TEXT_CONTRAST for r in rows)
    assert len(layout["water"]) <= 1 and layout["home"] == "Iran"
    assert len(layout["reads"]) == 4 and min(map(min, layout["reads"])) >= brand.TEXT_CONTRAST     # start to end


def test_words_with_no_open_sea_beside_the_pin_stand_on_the_maps_own_plate(monkeypatch, tmp_path):
    """Derinkuyu, Kailasa: the country lies round the pin. The plate is crisp and dark, holds every word,
    and keeps clear of the pin; no cloud is drawn."""
    monkeypatch.setattr(map_card, "sea_places", lambda *a, **k: [])
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
    out = tmp_path / "graphic_map.mp4"
    shown: list[Image.Image] = []
    monkeypatch.setattr(graphics, "_encode", lambda images, path, *a, **k: shown.extend(images) or path)
    with graphics.resting_only(), graphics.poster_only(), beat_cues.drawing(beat_cues.Plan(beat_cues.Beat(4.0))):
        graphics.render_map(place("Meybod Yakhchal", 32.2269, 54.0086, "Iran", region="Yazd"), out)
    layout = json.loads((tmp_path / "graphic_map.mp4.layout.json").read_text("utf-8"))
    assert layout["on"] == "plate" and min(map(min, layout["reads"])) >= 7
    plate = layout["label_box"]
    assert not graphics.LayoutConstraintSolver.boxes_intersect(plate, layout["marker_box"], 0)
    bx0, by0, bx1, by1 = graphics.get_text_box(1080, 1920)
    assert bx0 <= plate[0] and by0 <= plate[1] and plate[2] <= bx1 and plate[3] <= by1
    assert plate[2] - plate[0] > 1.5 * (plate[3] - plate[1])                                # wide rather than tall
    assert (plate[0] + plate[2]) / 2 == pytest.approx(layout["anchor"][0], abs=2)


def test_a_sea_as_the_place_is_named_once_and_says_where_it_is(monkeypatch, tmp_path):
    """Weddell Sea: named on its plate and again on its water, and nothing said where on Earth it is."""
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)
    monkeypatch.setattr(graphics, "_encode", lambda images, path, *a, **k: list(images) and path)
    with graphics.resting_only(), graphics.poster_only(), beat_cues.drawing(beat_cues.Plan(beat_cues.Beat(4.0))):
        graphics.render_map(place("Weddell Sea", -68.74, -52.33, "Antarctica"), tmp_path / "graphic_map.mp4")
    layout = json.loads((tmp_path / "graphic_map.mp4.layout.json").read_text("utf-8"))
    assert "Weddell Sea" not in layout["water"] and layout["line"] == "Off Antarctica"


def test_a_view_of_little_but_sea_opens_to_a_coast_people_know():
    """Antikythera: its own sliver in an empty sea."""
    with geo.detail_view():
        lat, lon = 35.8833, 23.3
        _place, home, _c = graphics.resolved_site(place("Antikythera Shipwreck", lat, lon, "Greece"))
        span, lat, lon = map_card.span_for(lat, lon, home, 1080, 1920, False)
        assert map_card.lit_share(lat, lon, span, home, 1080, 1920)[1] >= 0.16 and 3 < span < 9


def test_the_pin_stays_on_its_site_while_the_view_moves(drawn):
    _out, frames, layout = drawn
    x, y = layout["anchor"]
    head = graphics.PIN_HEIGHT * map_card.PIN_K
    for im in frames[12:]:                                  # landed: its gold disc stands on the same pixels
        disc = np.asarray(im.crop((round(x) - 4, round(y - head * 0.68), round(x) + 4, round(y - head * 0.62))))
        assert np.abs(disc.reshape(-1, 3).mean(0) - np.array(brand.GOLD)).max() < 30


def test_the_slide_and_the_documentary_keep_the_locator(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(graphics, "render_locator", lambda place_, out, w, h: asked.append((w, h)) or out)
    monkeypatch.setattr(map_card, "render", lambda place_, out, w, h: asked.append("card") or out)
    for size in ((1920, 1080), (1440, 1800), (1080, 1920)):
        graphics.render_map({}, tmp_path / "graphic_map.mp4", *size)
    assert asked == [(1920, 1080), (1440, 1800), "card"]
