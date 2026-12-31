"""rc93 filler (2026-12-25): one beat without a fitting picture no longer ends or blocks a run.

Two recorded cases, with neutral names. (1) A dev run: the crop look refused the crop of one photo ("a crowd with
umbrellas on a wet modern street") for five beats in three planning rounds, and in the last round it was shown all the
same, because no other crop had passed; the final video check blocked the run. (2) Production, twice: a beat no photo
shows held the shot before (9.2 s, limit 6 s) or the opening photo again; the Reel plan gate ended the run although the
topic, a single room, had unused photos of the whole room. No model and no network: every look is a stub."""

import json
from pathlib import Path

import pytest
from PIL import Image

from src import beat_images, config, image_gen, scene_planner
from src import picture_coverage as pc
from tests.test_rc88_reel_context_shots import ROOM
from tests.test_stab_standin import make_set

SUBJECT = "The healing mortar"
ROOM_TOPIC = "The Amber Room"


@pytest.fixture(autouse=True)
def reel(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 20)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    monkeypatch.setattr(image_gen, "find_references", lambda *a, **k: ([], "no reference (test)"))
    monkeypatch.setattr(pc, "locate_feature", lambda *a, **k: None)
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


def source(p: Path) -> str:
    return Path(scene_planner.picture_id(Path(p))).name


class Looks:
    """beat_images.picture_look: a whole photo shows every line but those in `unshown`; a crop passes unless its photo
    is in `bad`. `crops`: the photos whose crops were looked at, in order."""

    def __init__(self, monkeypatch, unshown=(), bad=(), down=False):
        self.unshown, self.bad, self.down, self.crops, self.photos = set(unshown), set(bad), down, [], []
        monkeypatch.setattr(beat_images, "picture_look", self)

    def __call__(self, path, query, size=512, ask=None, **_k):
        crop = pc.DETAIL_DIR in Path(path).parts
        (self.crops if crop else self.photos).append(source(path))
        if self.down:
            return {"checked": False, "shows": False, "burned_in_text": False, "reason": "unavailable"}
        ok = source(path) not in self.bad if crop else str(query).strip() not in self.unshown
        return {"checked": True, "shows": ok, "burned_in_text": False, "something_to_see": True,
                "intruder": "none", "line": "fits" if ok else "against", "cut_off": False,
                "reason": "it" if ok else "a crowd with umbrellas on a wet modern street"}


def timed(lines: list[str], seconds: list[float]):
    """(beats, words): each line's words spread over its seconds."""
    beats, words, at = [], [], 0.0
    for line, length in zip(lines, seconds, strict=True):
        said = line.split()
        first = len(words)
        words += [{"word": w, "start": at + i * length / len(said), "dur": 0.8 * length / len(said)}
                  for i, w in enumerate(said)]
        beats.append({"start": at, "end": at + length, "text": line, "word_span": [first, len(words)]})
        at += length
    return beats, words


def film(folder: Path) -> Path:
    """A film clip on a beat: the Reel is then not of photos only (that floor of distinct photos is not at issue)."""
    clip = folder / "footage_01.mp4"
    clip.write_bytes(b"clip")
    Image.new("RGB", (48, 48)).save(clip.with_suffix(".jpg"))
    return clip


def spend_the_cap(run: Path) -> None:
    (run / pc.DETAIL_DIR).mkdir(parents=True, exist_ok=True)
    record = pc._crop_record(run)
    (run / pc.DETAIL_DIR / pc.CROP_LOOKS_FILE).write_text(
        json.dumps({**record, "looks": pc.CROP_LOOKS_PER_RUN}), encoding="utf-8")


# ------------------------------------------------------------------ a refused crop is never used
def photos(folder: Path, n: int, seen: str = "Shows the mortar.") -> list[Path]:
    return make_set(folder, [(f"Mortar {i}.jpg", seen, "yes", True) for i in range(n)], size=(120, 90))


def fill(pool, run, look, **more):
    return scene_planner._cascade_fill(1, "a line nothing shows", [pool[-1], pool[-1]], pool[:-1], [4.0, 4.0], {}, run,
                                       "", only=(pc.DETAIL_CROP,), look=look, **more)


def test_a_refused_crop_is_not_today_s_crop(tmp_path):
    pool = photos(tmp_path / "topic", 5)
    no = {"fits": False, "reason": "a street", "cached": False}
    assert fill(pool, tmp_path / "r1", lambda c: no) is None
    assert not list((tmp_path / "r1").rglob("*.png"))                      # every refused crop is removed
    answers = iter([no, None, None, None])                                  # refused, then the cap is spent
    got = fill(pool, tmp_path / "r2", lambda c: next(answers))
    assert source(got[1]) == pool[1].name                                   # not looked at is not refused
    answers = iter([no, {"failed": True}])
    assert source(fill(pool, tmp_path / "r3", lambda c: next(answers))[1]) == pool[1].name


def test_the_last_round_takes_no_crop_nobody_looked_at(tmp_path):
    pool = photos(tmp_path / "topic", 5)
    for i, answer in enumerate((None, {"failed": True})):
        assert fill(pool, tmp_path / f"r{i}", lambda c, answer=answer: answer, proven=True) is None
        assert not list((tmp_path / f"r{i}").rglob("*.png"))
    pc.note_crop_answer(tmp_path / "r9", scene_planner.picture_id(pool[3]), True)
    first: list[str] = []
    fill(pool, tmp_path / "r9", lambda c: first.append(source(c)) or {"fits": True, "cached": True}, proven=True)
    assert first == [pool[3].name]                                          # one that passed before comes first


def test_a_photo_whose_crop_was_refused_is_not_cut_again_for_another_beat(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 6)
    lines = ["The opening.", "First bare line.", "It heals.", "Second bare line.", "It holds."]
    beats, _ = timed(lines, [4.0] * 5)
    looks = Looks(monkeypatch, unshown={lines[1], lines[3]}, bad={pool[5].name})
    out, report = scene_planner.fit_to_lines(beats, pool[:5], pool, SUBJECT, work_dir=tmp_path / "run")
    assert looks.crops.count(pool[5].name) == 1                            # the unused photo is tried first, once
    assert [r["beat"] for r in report["crop_check"] if r["answer"] == "no"] == [2]
    assert all(source(p) != pool[5].name for p in out if pc.is_detail_crop(p))
    assert pc.refused_sources(tmp_path / "run") == {scene_planner.picture_id(pool[5])}


def test_replay_a_refused_crop_never_comes_back_in_the_third_round(tmp_path, monkeypatch):
    """The dev run's shape: beat 9's photo candidates in the last round were the refused street crop and three crops
    the spent cap left unseen. Before: the refused crop was planned. Now: no round shows it, and what the last round
    shows on beat 9 passed a look."""
    street = "12_commons.jpg"
    pool = photos(tmp_path / "topic", 12)
    lines = ["Why does it heal?", *(f"The mortar part {i}." for i in range(2, 11))]
    bare = {lines[3], lines[5], lines[8]}
    beats, _ = timed(lines, [3.8, 4.7, 3.6, 4.9, 5.0, 4.7, 4.7, 5.2, 4.7, 5.8])
    seconds = [b["end"] - b["start"] for b in beats]
    looks = Looks(monkeypatch, unshown=bare, bad={street, "11_commons.jpg"})
    run = tmp_path / "run"
    rounds: list = []
    plan = [pool[0], film(tmp_path), *pool[2:10]]
    for attempt in (1, 2, 3):
        if attempt == 3:
            spend_the_cap(run)
        candidates = pool if attempt < 3 else [p for p in pool if p != pool[10]]
        judged = pc.judged_pictures(rounds)
        out, fit = scene_planner.fit_to_lines(beats, plan, candidates, SUBJECT, durations=seconds, work_dir=run,
                                              kept=pc.kept_fallbacks(rounds), demoted=pc.demotions(rounds),
                                              judged=judged, last=attempt == 3)
        out, fit = scene_planner.settle_repeats(beats, out, seconds, fit, candidates, [], SUBJECT, work_dir=run,
                                                judged=judged)
        assert not any(pc.is_detail_crop(p) and source(p) in looks.bad for p in out)
        assert scene_planner.reel_photo_coverage(out, seconds)["ok"]
        rounds.append(pc.repair_round(beats, out, {9} if attempt < 3 else set(), fit))
    assert looks.crops.count(street) == 1
    assert not pc.is_detail_crop(out[8]) or source(out[8]) in {Path(x).name for x in pc.crop_sources(run, "passed")}


# ------------------------------------------------------------------ the last round's fillers
def test_what_the_video_checks_said_of_the_pictures():
    def row(line, picture, flagged):
        return {"beat": 1, "line": line, "picture": picture, "tier": pc.EXACT, "flagged": flagged}
    got = pc.judged_pictures([[row("a", "x.jpg", True), row("b", "y.jpg", False)], [row("c", "x.jpg", False)]])
    ident = {n: scene_planner.picture_id(Path(n)) for n in ("x.jpg", "y.jpg")}
    assert got == {"failed": {"a": {ident["x.jpg"]}}, "passed": {ident["y.jpg"]}}
    assert pc.judged_pictures([]) == {"failed": {}, "passed": set()}


def test_a_new_graphic_is_no_filler_in_the_last_round_one_that_passed_is(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 4)
    graphic = tmp_path / "graphic_scale.mp4"
    graphic.write_bytes(b"clip")
    Image.new("RGB", (48, 48)).save(graphic.with_suffix(".jpg"))
    monkeypatch.setattr(scene_planner.graphic_match, "judgeable", lambda g: True)
    monkeypatch.setattr(scene_planner.graphic_match, "on_beat", lambda g, b: False)
    monkeypatch.setattr(scene_planner.graphic_match, "carries", lambda g, b: True)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)              # no crop possible
    lines = ["The opening.", "It heals.", "A bare line.", "It holds."]
    beats, _ = timed(lines, [4.0] * 4)
    Looks(monkeypatch, unshown={lines[2]})

    def plan(**more):
        return scene_planner.fit_to_lines(beats, pool, [*pool, graphic], SUBJECT, work_dir=tmp_path / "run", **more)[0]
    assert plan()[2] == graphic and plan(last=True)[2] != graphic
    assert plan(last=True, judged={"failed": {}, "passed": {scene_planner.picture_id(graphic)}})[2] == graphic


def test_a_flagged_photo_never_stands_in_under_the_same_line_and_last_under_another(tmp_path):
    pool = make_set(tmp_path / "topic", [("Hero.jpg", "Hero.", "yes", True),
                                         ("Mortar 1.jpg", "Exterior view of the mortar works.", "yes", True),
                                         ("Mortar 2.jpg", "Exterior view of the mortar works.", "yes", True)])
    one = {scene_planner.picture_id(pool[1])}

    def view(**more):
        return scene_planner._stand_in(1, "Nobody knew why.", [pool[0], pool[0]], pool[1:], [], pc.ABSTRACT, None,
                                       SUBJECT, **more)
    assert view() == pool[1] and view(doubtful=one) == pool[2]
    assert view(never=one | {scene_planner.picture_id(pool[2])}) is None


# ------------------------------------------------------------------ a topic that is one room (production)
WALLS = "Curators had tried to hide its fragile walls behind plain paper."
CASTLE = "Its amber panels were crated in Königsberg Castle until the bombing."
LINES = ["Where did it go?", "It glowed in gold.", WALLS, "Craftsmen spent years.", "Kings admired it.", CASTLE,
         "Fires raged.", "It was built again.", "Visitors see it today."]
LENGTHS = [4.6, 4.5, 4.7, 4.6, 4.6, 4.6, 4.5, 4.4, 4.6]


def room_run(tmp_path, monkeypatch, scenes, bare=(WALLS, CASTLE), records=ROOM, **looks):
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in records], size=(120, 90))
    beats, _ = timed(LINES, LENGTHS)
    for k in (2, 5):
        beats[k]["visual"] = pc.NAMED_SUBJECT
    seen = Looks(monkeypatch, unshown=set(bare), **looks)
    picks = [pool[i] for i in scenes]
    out, fit = scene_planner.fit_to_lines(beats, picks, pool, ROOM_TOPIC, durations=LENGTHS, work_dir=tmp_path / "run")
    return pool, beats, out, fit, seen


def test_the_whole_room_stands_in_for_lines_about_its_walls_and_its_fate(tmp_path, monkeypatch):
    """Before: "walls" and "panels" read as parts of a site, every view of the whole room was refused, the shot before
    was held 9.2 s and the gate ended the run. The room itself is honest under its own fate, declared as a general view;
    no two beats show one photo."""
    pool, _beats, out, fit, _ = room_run(tmp_path, monkeypatch, [0, 1, 2, 3, 4, 5, 6, 7, 11])
    gate = scene_planner.reel_photo_coverage(out, LENGTHS)
    assert gate["ok"], gate["problems"]
    assert [r["beat"] for r in fit["stand_in"]] == [3, 6]
    for k in (2, 5):   # a view of the room whose record does not name the walls or panels the line names
        assert out[k] in (pool[8], pool[9], pool[13])
        assert not scene_planner._names_a_feature(scene_planner._photo_entry(out[k]), LINES[k], ROOM_TOPIC)


@pytest.mark.parametrize("line, names", [
    (WALLS, False), ("Records speak of 450 kilograms of amber panels.", False), (CASTLE, False),
    ("They stood against the castle walls.", True), ("It hung in the castle's great hall.", True),
    ("It was shown in the Knights' Hall.", True), ("Its tower fell.", True),
    ("Visitors walked the Hall of Mirrors.", True),
])
def test_a_part_of_another_building_is_never_the_room(line, names):
    assert scene_planner._line_names_a_part(line, ROOM_TOPIC) is names
    assert scene_planner._line_names_a_part("Its walls fell.", "A hillside monastery")    # a site: as before


@pytest.mark.parametrize("line", [
    "They stood against the walls of Königsberg Castle.", "The panels hung on the walls of the castle.",
    "It hid behind the ceiling of a bunker.", "The walls of Königsberg fell.", "Königsberg's thick walls fell.",
    "They leaned on the walls inside the old depot.", "The castle, its walls blackened, burned down.",
    "The castle lost its walls.", "Thick walls protected the castle.", "The castle’s panels burned.",
    "They scraped walls belonging to the castle.", "The hall of the castle burned.", "The room of the castle burned.",
    "Its amber panels in Königsberg Castle were lost."])
def test_a_part_of_another_building_in_any_word_order_bars_the_room(tmp_path, line):
    pool = make_set(tmp_path / "topic", [("Hero.jpg", "Hero.", "yes", True),
                                         ("Room.jpg", "Clear view of the reconstructed Amber Room.", "yes", True)])
    assert scene_planner._line_names_a_part(line, ROOM_TOPIC)
    assert scene_planner._stand_in(1, line, [pool[0], pool[0]], pool[1:], [], pc.NAMED_SUBJECT, None,
                                   ROOM_TOPIC) is None


@pytest.mark.parametrize("line", [
    "Its amber panels were crated in Königsberg Castle until the bombing.", "Walls of gold lit it.",
    "Curators hid the fragile walls behind plain paper, but troops shipped them to Königsberg Castle.",
    "The room was shipped to the castle.", "They saved the panels of the room."])
def test_the_room_s_own_fittings_and_fate_stay_its_own(line):
    assert not scene_planner._line_names_a_part(line, ROOM_TOPIC)


@pytest.mark.parametrize("title, room", [
    ("The Looted Amber Room of Catherine Palace", True), ("The Hypostyle Hall of Karnak", False),
    ("The Hidden Chamber of the Great Pyramid", False), ("The Painted Chapel", False),
    ("The Cabinet War Rooms", False)])
def test_only_a_title_that_says_room_is_one_room(title, room):
    assert scene_planner._is_one_room(title) is room


def test_no_palace_front_passes_for_the_castle_a_line_names(tmp_path):
    records = [("Hero.jpg", "Hero."), ("Amber Room.jpg", "Exterior view from the park.")]
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in records])
    why: dict = {}
    for visual in (pc.NAMED_SUBJECT, pc.ABSTRACT):
        assert scene_planner._stand_in(1, "It was shipped to the castle.", [pool[0], pool[0]], pool[1:], [], visual,
                                       None, ROOM_TOPIC, why=why) is None
    assert why == {"names": 2}


# ------------------------------------------------------------------ the last fallbacks before the gate
DETAILS = [ROOM[0], *[r for r in ROOM if "etail" in r[1] or "Close-up" in r[1]]]    # one view of the room, 9 details


def settle(tmp_path, beats, out, fit, pool, seconds=LENGTHS, subject=ROOM_TOPIC, **more):
    return scene_planner.settle_repeats(beats, out, list(seconds), fit, pool, [], subject, work_dir=tmp_path / "run",
                                        **more)


def test_with_only_details_left_a_checked_region_of_the_general_view_fills_the_beat(tmp_path, monkeypatch):
    """Both problems of the production run at once: beat 3 repeats the opening, beats 5 and 6 are one photo for 9.2 s.
    A detail may not stand in; a crop of the one general view whose look passes may, once; the other beat's hold stays
    for the gate, and its message says what to do."""
    pool, beats, out, fit, seen = room_run(tmp_path, monkeypatch, range(9), records=DETAILS)
    gate = scene_planner.reel_photo_coverage(out, LENGTHS)
    assert len(gate["repeats"]) == 2 and not fit.get("stand_in")
    spend_the_cap(tmp_path / "run")
    seen.crops.clear()
    scenes, after = settle(tmp_path, beats, out, fit, pool)
    assert seen.crops == [pool[0].name]
    assert pc.is_detail_crop(scenes[2]) and source(scenes[2]) == pool[0].name
    rows = pc.coverage(beats, scenes, after)
    assert rows[2]["tier"] == pc.STAND_IN and rows[5]["tier"] == pc.HELD      # graded as a declared general view
    assert rows[2]["stand_in_names"] == scene_planner.line_names(WALLS, ROOM_TOPIC)
    left = scene_planner.reel_photo_coverage(scenes, LENGTHS)
    assert [r["beat"] for r in left["repeats"]] == [6]
    message = scene_planner.coverage_refusal(left, after, {"short": False})
    assert "What to do: add a photo in /photos: one that shows “Its amber panels were crated" in message
    assert WALLS[:30] not in message and "Re-render keeps the script" in message


FIVE = ["The opening.", "It healed well.", "Nobody knew why.", "It holds fast.", "It lasts long."]


def test_no_step_makes_anything_else_worse(tmp_path, monkeypatch):
    """A crop of beat 2's photo on beat 3 would end the repeat and make an 8 s hold of it: refused, and removed."""
    pool = photos(tmp_path / "topic", 3, "Exterior view of the mortar works.")
    beats, _ = timed(FIVE, [4.0, 4.0, 4.0, 4.0, 4.0])
    scenes = [pool[0], pool[1], pool[0], film(tmp_path), pool[2]]
    fit = {"fits": [2, 5], "stopped": "", "unshown": []}

    def made(*a, **k):
        got = pc.detail_crop(pool[1], tmp_path / "run", [], 9 / 16, min_width=20)
        return pc.DETAIL_CROP, got[0]
    monkeypatch.setattr(scene_planner, "_cascade_fill", made)
    Looks(monkeypatch)
    out, _fit = scene_planner.settle_repeats(beats, scenes, [4.0] * 5, fit, pool, [], SUBJECT,
                                                  work_dir=tmp_path / "run")
    assert out == scenes and not list((tmp_path / "run").rglob("*.png"))


def test_no_step_trades_the_repeat_for_another_problem(tmp_path, monkeypatch):
    """A second crop of a photo already cut would end the repeat, but the gate refuses two crops of one photo."""
    pool = photos(tmp_path / "topic", 3, "Exterior view of the mortar works.")

    def cut():
        return pc.detail_crop(pool[2], tmp_path / "run", [], 9 / 16, min_width=20)[0]
    scenes = [pool[0], pool[1], pool[0], film(tmp_path), cut(), pool[2]]
    seconds = [4.0, 5.0, 4.5, 5.0, 2.0, 2.0]
    beats, _ = timed([*FIVE, "It stayed."], seconds)
    monkeypatch.setattr(scene_planner, "_cascade_fill", lambda *a, **k: (pc.DETAIL_CROP, cut()))
    Looks(monkeypatch)
    fit = {"fits": [2, 5, 6], "stopped": "", "unshown": []}
    out, _fit = scene_planner.settle_repeats(beats, scenes, seconds, fit, pool, [], SUBJECT, work_dir=tmp_path / "run")
    assert out == scenes


def test_a_flagged_photo_is_not_cut_for_the_last_fallback(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 3, "Exterior view of the mortar works.")
    beats, _ = timed(FIVE, [4.0, 5.0, 4.5, 5.0, 4.0])
    beats[2]["visual"] = pc.ABSTRACT
    scenes = [pool[0], pool[1], pool[0], film(tmp_path), pool[2]]

    def cut(name, flagged):
        seen = Looks(monkeypatch)
        judged = {"failed": {"another line": {scene_planner.picture_id(p) for p in flagged}}, "passed": set()}
        fit = {"fits": [2, 5], "stopped": "", "unshown": []}
        scene_planner.settle_repeats(beats, scenes, [4.0, 5.0, 4.5, 5.0, 4.0], fit, pool, [], SUBJECT,
                                     work_dir=tmp_path / name, judged=judged)
        return seen.crops
    assert cut("free", []) == [pool[0].name] and cut("flagged", pool[:2]) == [pool[2].name]


def test_a_photo_found_for_another_line_is_left_to_that_line(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 4, "Exterior view of the mortar works.")
    beats, _ = timed(FIVE, [4.0, 5.0, 4.5, 5.0, 4.0])
    beats[2]["visual"] = pc.ABSTRACT
    Looks(monkeypatch, bad={p.name for p in pool})
    scenes = [pool[0], pool[1], pool[0], film(tmp_path), pool[2]]

    def third(line_beat):
        fit = {"fits": [2, 5], "stopped": "", "unshown": []}
        return scene_planner.settle_repeats(beats, scenes, [4.0, 5.0, 4.5, 5.0, 4.0], fit, pool, [], SUBJECT,
                                            work_dir=tmp_path / "run", line_beat=line_beat)[0][2]
    assert third({}) == pool[3] and third({pool[3]: 5}) == pool[0] and third({pool[3]: 3}) == pool[3]


def test_a_photo_held_over_several_beats_past_the_limit_is_settled_too(tmp_path, monkeypatch):
    """A photo and its own crop side by side are one hold (no repeat): 9 s. An unused view takes the crop's beat."""
    pool = photos(tmp_path / "topic", 4, "Exterior view of the mortar works.")
    seconds = [4.0, 4.5, 4.5, 4.0, 4.0]
    beats, _ = timed(FIVE, seconds)
    beats[2]["visual"] = pc.ABSTRACT
    crop, _box = pc.detail_crop(pool[1], tmp_path / "run", [], 9 / 16, min_width=20)
    scenes = [pool[0], pool[1], crop, film(tmp_path), pool[2]]
    gate = scene_planner.reel_photo_coverage(scenes, seconds)
    assert gate["repeats"] == [] and gate["long_holds"][0]["beats"] == [2, 3]
    Looks(monkeypatch)
    fit = {"fits": [2, 5], "stopped": "", "unshown": [],
           "tiers": [{"beat": 3, "tier": pc.DETAIL_CROP, "to": crop.name}]}
    out, fit = scene_planner.settle_repeats(beats, scenes, seconds, fit, pool, [], SUBJECT, work_dir=tmp_path / "run")
    assert out[2] == pool[3] and scene_planner.reel_photo_coverage(out, seconds)["ok"]
    assert [(t["beat"], t["tier"]) for t in fit["tiers"]] == [(3, pc.STAND_IN)]


def test_a_repeat_judged_right_for_its_line_is_no_fit_once_replaced(tmp_path, monkeypatch):
    """The planner put one photo under two lines it shows: the replaced beat's fit goes with the photo."""
    pool = photos(tmp_path / "topic", 4, "Exterior view of the mortar works.")
    beats, _ = timed(FIVE, [4.0] * 5)
    scenes = [pool[0], pool[1], pool[1], film(tmp_path), pool[2]]
    beats[2]["visual"] = pc.ABSTRACT
    Looks(monkeypatch)
    fit = {"fits": [2, 3, 5], "stopped": "", "unshown": []}
    out, fit = scene_planner.settle_repeats(beats, scenes, [4.0] * 5, fit, pool, [], SUBJECT, work_dir=tmp_path / "run")
    assert out[2] == pool[3] and fit["fits"] == [2, 5] and pc.coverage(beats, out, fit)[2]["tier"] == pc.STAND_IN


def test_the_last_fallback_makes_two_looks_beyond_the_cap_at_most_and_none_with_the_model_down(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 6, "Exterior view of the mortar works.")
    seconds = [4.0, 5.0, 4.5, 5.0, 4.0, 5.0, 4.5]
    beats, _ = timed([*FIVE, "It stood.", "It stayed."], seconds)
    scenes = [pool[0], pool[1], pool[0], pool[2], pool[3], pool[4], pool[0]]
    monkeypatch.setattr(scene_planner, "_stand_in", lambda *a, **k: None)

    def looked(name, stopped):
        run = tmp_path / name
        spend_the_cap(run)
        seen = Looks(monkeypatch, bad={p.name for p in pool})
        fit = {"fits": [2, 4, 5, 6], "stopped": stopped, "unshown": []}
        scene_planner.settle_repeats(beats, scenes, seconds, fit, pool, [], SUBJECT, work_dir=run)
        return len(seen.crops)
    assert looked("up", "") == pc.LAST_CROP_LOOKS == 2
    assert looked("down", "the picture check could not run") == 0


def test_once_the_checks_stopped_only_a_known_answer_is_read(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 2)
    crop, _box = pc.detail_crop(pool[0], tmp_path / "run", [], 9 / 16, min_width=20)
    seen = Looks(monkeypatch)
    cache: dict = {}
    look = scene_planner._crop_looks_for(1, SUBJECT, cache, tmp_path / "run", {"stopped": "call budget"})
    assert look(crop) is None and seen.crops == []
    scene_planner._crop_looks_for(1, SUBJECT, cache, tmp_path / "run", {"stopped": ""})(crop)
    assert look(crop)["fits"] is True and len(seen.crops) == 1


def test_a_photo_one_crop_of_which_passed_is_not_barred_by_another(tmp_path):
    for fits in (True, False):
        pc.note_crop_answer(tmp_path, "both", fits)
    pc.note_crop_answer(tmp_path, "bad", False)
    assert pc.refused_sources(tmp_path) == {"bad"}


def test_no_graphic_is_added_after_the_checks_stopped(tmp_path, monkeypatch):
    """The review's a5: settle_repeats adds no graphic, map or film; fit_to_lines decides those by its own rules."""
    graphic = tmp_path / "graphic_scale.mp4"
    graphic.write_bytes(b"clip")
    Image.new("RGB", (48, 48)).save(graphic.with_suffix(".jpg"))
    for name in ("judgeable", "carries", "on_beat"):
        monkeypatch.setattr(scene_planner.graphic_match, name, lambda *a: True)
    pool = photos(tmp_path / "topic", 3)
    beats, _ = timed(FIVE, [4.0, 5.5, 4.8, 5.5, 4.0])
    scenes = [pool[0], pool[1], pool[0], film(tmp_path), pool[2]]
    Looks(monkeypatch, bad={p.name for p in pool})
    out = scene_planner.settle_repeats(beats, scenes, [4.0, 5.5, 4.8, 5.5, 4.0], {"fits": [2, 5], "stopped": "budget",
                                       "unshown": []}, [*pool, graphic], [], SUBJECT, work_dir=tmp_path / "run")
    assert out[0] == scenes


@pytest.mark.parametrize("last", [False, True])
@pytest.mark.parametrize("seen, shown", [("Exterior view of the mortar works.", 3), ("Shows the mortar.", 0)])
def test_a_photo_found_for_a_line_and_refused_for_it_never_shows_it(tmp_path, monkeypatch, last, seen, shown):
    """QF-58b kept a photo fetched for the very line although its look refused it, where a hold would be refused. The
    next fallback takes the beat: a general view, else the opening again (which the gate, its last fallbacks and the
    search for new photos then answer)."""
    pool = photos(tmp_path / "topic", 4, seen)
    found = make_set(tmp_path / "found", [("Kiln.jpg", "A kiln.", "no", True)], size=(120, 90))[0]
    beats, _ = timed(FIVE[:4], [4.0] * 4)
    beats[2]["visual"] = pc.ABSTRACT
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)              # no crop possible
    Looks(monkeypatch, unshown={FIVE[2]})
    out, fit = scene_planner.fit_to_lines(beats, [pool[0], film(tmp_path), found, pool[1]], [*pool, found], SUBJECT,
                                          last=last, line_beat={found: 3}, work_dir=tmp_path / "run")
    assert out[2] == pool[2 if shown else 0] and fit["unshown"][0]["fallback"] == ("stand_in" if shown else "held")
    assert found not in out


def test_with_only_clips_before_it_a_refused_photo_gives_way_too(tmp_path, monkeypatch):
    pool = photos(tmp_path / "topic", 3)
    beats, _ = timed(FIVE[:3], [4.0] * 3)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)
    Looks(monkeypatch, unshown={FIVE[1]})
    out, fit = scene_planner.fit_to_lines(beats, [film(tmp_path), pool[0], pool[1]], pool[:2], SUBJECT,
                                          line_beat={pool[0]: 2}, work_dir=tmp_path / "run")
    assert out[1] == pool[1] and fit["unshown"][0]["hold_refused"]


def test_settling_changes_nothing_where_the_gate_has_no_repeat(tmp_path, monkeypatch):
    pool, beats, out, fit, seen = room_run(tmp_path, monkeypatch, range(9), records=DETAILS)
    clean = [*pool[:9]]
    assert settle(tmp_path, beats, clean, fit, pool)[1] is fit
    clip = film(tmp_path)
    assert settle(tmp_path, beats, [clip] * 9, fit, [])[1] is fit      # film only: no photo is repeated
    monkeypatch.setattr(config, "VIDEO_WIDTH", 3840)
    assert settle(tmp_path, beats, out, fit, pool)[1] is fit          # 16:9 has no such gate


def test_a_one_photo_topic_stops_with_what_to_do_and_no_endless_search(tmp_path, monkeypatch):
    pool, beats, out, fit, _ = room_run(tmp_path, monkeypatch, [0] * 9, records=ROOM[:1])
    scenes, _fit = settle(tmp_path, beats, out, fit, pool)
    gate = scene_planner.reel_photo_coverage(scenes, LENGTHS)
    assert not gate["ok"]
    assert " What to do: add a photo in /photos: one that shows " in scene_planner.coverage_refusal(gate, fit, {})
    said = scene_planner.coverage_refusal(gate, fit, {}, storyboard=True)
    assert "What to do: edit the approved storyboard" in said


# ------------------------------------------------------------------ the run
def test_the_run_settles_after_the_hold(tmp_path, monkeypatch, db):
    """main._hold_short_pool with `settle`: a repeat gets a general view, the hold record says what is left, a photo
    found for another of the narration's lines is not taken, and an approved storyboard is never changed."""
    from main import PipelineCoordinator
    monkeypatch.setattr("src.config.OUTPUT_DIR", tmp_path)
    coord = PipelineCoordinator(db)
    pool = photos(tmp_path / "topic", 6, "Exterior view of the mortar works.")
    beats, _ = timed(FIVE, [4.0] * 5)
    beats[2]["visual"] = pc.ABSTRACT
    scenes = [pool[0], pool[1], pool[0], pool[2], pool[3]]
    fit = {"fits": [2, 4, 5], "stopped": "", "unshown": [
        {"beat": 3, "line": FIVE[2], "picture": "p", "reason": "r", "fallback": "held"}]}

    def planned(**more):
        return coord._hold_short_pool("r1", {"id": "t", "title": SUBJECT}, beats, scenes, [4.0] * 5, fit, 6, settle={
            "pool": pool, "judged": None, "line_beat": {pool[4]: 5}}, **more)
    _b, shown, _d, report, held, where = planned()
    assert shown == [pool[0], pool[1], pool[5], pool[2], pool[3]] and where == list(range(5))
    assert held["repeats"] == [] and held["distinct"] == 5 and report["unshown"][0]["fallback"] == pc.STAND_IN
    assert planned(storyboard=True)[1] == scenes


def test_the_render_loop_passes_the_rounds_and_the_last_round_on():
    import re
    source_text = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    assert len(re.findall(r"judged=judged,\s+last=attempt == 3,", source_text)) == 2  # the plan and the caption re-plan
    assert source_text.count("settle=settle(candidates, ") == 2
    assert "planned_on(where, origin)" in source_text and "once=True)" in source_text
    assert "said_by[k]: planned[k]" in source_text


def test_a_pin_follows_the_narrations_beat():
    assert scene_planner.planned_on([0, 1, 1, 2, 3], [0, 1, 2, 3]) == [0, 1, 3, 4]    # lines 2 and 3 share a photo
    assert scene_planner.planned_on([0, 1, 1, 2, 2, 3], [0, 1, 1, 2, 3]) == [0, 1, 1, 3, 5]   # a hold split in two


# ------------------------------------------------------------------ a search before the gate ends the run
def loop(db, monkeypatch, tmp_path, found, placed=True):
    """The real render loop offline: the planner repeats the opening on beat 3 while it has no other photo; `found`
    are what the search for new photos brings, `placed` whether the planner then uses it.
    Returns (renders, payload, run, searches)."""
    import main
    from tests.test_d16_graphic_repair import _setup
    monkeypatch.setattr(scene_planner, "_stand_in", lambda *a, **k: None)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)
    pool = photos(tmp_path / "assets", 2, "Shows the mortar.")
    lines = ["The opening is here.", "It heals very well.", "A bare line here.", "It holds quite fast."]
    beats, words = timed(lines, [4.0, 5.0, 4.5, 5.0])

    def plan_of(media, feedback):
        media = [Path(m) for m in media]
        new = [m for m in media if m.name.startswith("gap")]
        third = new[0] if new and placed else pool[0]
        return [pool[0], next(m for m in media if m.name == "graphic_map.mp4"), third, pool[1]]
    coord, renders, _start = _setup(db, monkeypatch, tmp_path, pool, plan_of, [], real_gate=True)
    monkeypatch.setattr(main, "segment_beats", lambda *a, **k: [dict(b) for b in beats])
    monkeypatch.setattr(main, "plan_scenes", lambda beats_, media, feedback="", **k: (
        plan_of(media, feedback), [b["end"] - b["start"] for b in beats_], "n"))
    searches: list = []

    def search(beats_, gaps, *a, **k):
        searches.append(list(gaps))
        credits = [{"file": str(p), "title": f"File:{p.name}", "beat": gaps[0], "license": "CC0",
                    "source_url": "https://example.org/x"} for p in found]
        return list(found), credits
    monkeypatch.setattr(main.beat_images, "source_gaps", search)
    payload = {"title": "T", "caption": "Story.", "narration": " ".join(lines)}
    from tests.stand_ins import recorded_lines
    recorded_lines(tmp_path / "run", lines, words)
    db.create_run("r_gap", "01_topic")

    def run():
        return coord._render_approve_publish({"id": "01_topic", "title": "The site"}, "r_gap", tmp_path / "run",
                                             payload, list(pool), pool[0], tmp_path / "v.mp3", tmp_path / "bed.wav",
                                             words, beats[-1]["end"], True, True, None)
    return renders, payload, run, searches


def test_a_plan_the_gate_would_refuse_is_searched_for_and_planned_again_without_a_render(db, monkeypatch, tmp_path):
    new = tmp_path / "found" / "gap03_1.jpg"
    new.parent.mkdir()
    Image.effect_noise((90, 120), 90).convert("RGB").save(new)
    renders, payload, run, searches = loop(db, monkeypatch, tmp_path, [new])
    run()
    assert searches == [[3]] and len(renders) == 1 and "gap03_1.jpg" in [name for name, _sha in renders[0]]
    action = payload["self_healing_actions"][0]
    assert action["attempt"] == 1 and action["new_pictures"] == ["File:gap03_1.jpg"] and action["not_rendered"]
    assert payload["photo_coverage_gate"]["ok"]


@pytest.mark.parametrize("found", [False, True])
def test_nothing_found_or_used_ends_the_run_as_before_after_one_search(db, monkeypatch, tmp_path, found):
    from src.visual_engine import MissingAssetsError
    new = tmp_path / "found" / "gap03_1.jpg"
    new.parent.mkdir()
    Image.effect_noise((90, 120), 90).convert("RGB").save(new)
    renders, _payload, run, searches = loop(db, monkeypatch, tmp_path, [new] if found else [], placed=False)
    monkeypatch.setattr(beat_images, "picture_look", lambda p, q, **kw: {
        "checked": True, "burned_in_text": False, "reason": "r", "shows": "bare line" not in q,
        "intruder": "none", "line": "against" if "bare line" in q else "fits"})
    with pytest.raises(MissingAssetsError, match="a photo shown again: beat 3 repeats beat 1.*What to do: "):
        run()
    assert renders == [] and len(searches) == 1


def test_a_clip_gives_way_to_an_approved_photo_first(tmp_path, monkeypatch):
    pool = make_set(tmp_path / "topic", [("Context.jpg", "A road.", "no", True),
                                         ("Mortar.jpg", "Mortar.", "yes", True)])
    clip = film(tmp_path)
    monkeypatch.setattr("src.footage.placement_problem", lambda *a: "its line does not name it")
    out, changed = scene_planner.place_clips_again([{"text": "a"}], [clip], [3.0], pool)
    assert changed == [0] and out == [pool[1]]
