"""rc96 (2026-12-26): the photos are assigned over all beats, not beat by beat.

A dev run ended after 35 minutes of work: one line ("tools detached the nose") had no unused photo that shows it, the
shot before was held for 9.8 s and the Reel gate refused it, while photos of the damaged face stood under lines another
photo shows as well. No model and no network: every look is a stub."""

import json
from pathlib import Path

import pytest

from src import beat_images, config, image_gen, scene_planner
from src import picture_coverage as pc
from tests.test_stab_standin import make_set

SUBJECT = "The Great Colossus"
LINES = ["Who broke it?", "It faces the river.", "Wind wore the stone.", "Tools detached the nose.",
         "It still puzzles all."]


@pytest.fixture(autouse=True)
def reel(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "DETAIL_CROP_MIN_WIDTH", 99999)              # no crop unless a test wants one
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    monkeypatch.setattr(image_gen, "find_references", lambda *a, **k: ([], "no reference (test)"))
    monkeypatch.setattr(pc, "locate_feature", lambda *a, **k: None)
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


class World:
    """Six photos (01 to 06) of a five-beat Reel; `shows` {photo number: the beats (from 1) whose lines it shows}. The
    planner puts 01 to 05 on the beats in order; 06 is unused."""

    def __init__(self, tmp_path, monkeypatch, shows, seen="Shows the statue.", n=6, classes=(), records=None):
        self.pool = make_set(tmp_path / "topic", records or [(f"Statue {i}.jpg", seen, "yes", True) for i in range(n)],
                             size=(120, 90))
        self.run, self.asked = tmp_path / "run", []
        monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
        self.beats = [{"start": 4.8 * i, "end": 4.8 * (i + 1), "text": t} for i, t in enumerate(LINES)]
        self.beats[3]["visual"] = pc.NAMED_SUBJECT
        for beat in classes:
            self.beats[beat - 1]["visual"] = pc.ABSTRACT

        def look(path, query, size=512, ask=None, **_k):
            name, beat = Path(path).name, LINES.index(str(query).strip()) + 1
            self.asked.append((int(name[:2]), beat))
            ok = beat in shows.get(int(name[:2]), ())
            return {"checked": True, "shows": ok, "burned_in_text": False, "reason": "it" if ok else "not that",
                    "intruder": "none", "line": "fits" if ok else "against", "something_to_see": True, "cut_off": False}
        monkeypatch.setattr(beat_images, "picture_look", look)

    def plan(self, **more):
        out, fit = scene_planner.fit_to_lines(self.beats, self.pool[:5], self.pool, SUBJECT, work_dir=self.run, **more)
        return [int(p.name[:2]) if p in self.pool else p.name for p in out], fit

    def gate(self, order):
        return scene_planner.reel_photo_coverage([self.pool[n - 1] for n in order], [4.8] * 5)


OWN = {1: {1}, 2: {2}, 3: {3}, 5: {5}}   # each photo shows its own beat's line; 4 none


def merged(*maps):
    out: dict = {}
    for m in maps:
        for k, v in m.items():
            out[k] = out.get(k, set()) | v
    return out


@pytest.mark.parametrize("width", [1080, 3840])
def test_a_photo_of_another_beat_that_shows_the_line_moves_and_every_line_is_still_shown(tmp_path, monkeypatch, width):
    """Before: beat 4 held beat 3's photo (a repeat, 9.6 s) and the gate ended the run."""
    monkeypatch.setattr(config, "VIDEO_WIDTH", width)
    w = World(tmp_path, monkeypatch, merged(OWN, {3: {4}, 6: {3}}))
    order, fit = w.plan()
    assert order == [1, 2, 6, 3, 5] and w.gate(order)["repeats"] == []
    assert fit["fits"] == [1, 2, 3, 4, 5] and fit["unshown"] == [] and fit["held"] == [] and not fit.get("macro_drifts")
    assert [(r["beat"], r["to"], r["moved"]) for r in fit["swapped"]] == [(3, "06_commons.jpg", True),
                                                                          (4, "03_commons.jpg", True)]
    out = [w.pool[n - 1] for n in order]
    assert [r["tier"] for r in pc.coverage(w.beats, out, fit)][1:] == [pc.EXACT] * 4


def test_a_chain_over_two_beats_is_found_and_the_shortest_is_taken(tmp_path, monkeypatch):
    """5 shows beat 4; 2 shows beat 5; the unused 6 shows beat 2 only: three moves, each line shown."""
    order, fit = World(tmp_path, monkeypatch, merged(OWN, {5: {4}, 2: {5}, 6: {2}})).plan()
    assert order == [1, 6, 3, 5, 2] and fit["fits"] == [1, 2, 3, 4, 5]
    order, _ = World(tmp_path / "short", monkeypatch, merged(OWN, {5: {4}, 2: {5}, 3: {4}, 6: {2, 3}})).plan()
    assert order == [1, 2, 6, 3, 5]


def test_no_beat_gives_up_a_photo_that_shows_its_line_for_one_that_does_not(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, merged(OWN, {3: {4}, 5: {4}}))
    order, fit = w.plan()
    assert order[1:3] + order[4:] == [2, 3, 5] and [u["beat"] for u in fit["unshown"]] == [4]
    assert not any(r.get("moved") for r in fit["swapped"]) and not w.gate(order)["ok"]


def test_the_hook_and_a_photo_kept_from_the_last_round_never_move(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, merged(OWN, {1: {4}, 6: {1, 3}}))
    assert w.plan()[0][0] == 1 and (1, 4) not in w.asked
    w = World(tmp_path / "kept", monkeypatch, merged(OWN, {3: {4}, 6: {3}}))
    order, _ = w.plan(kept={LINES[2]: {"picture": w.pool[2], "tier": pc.SAME_KIND}})
    assert order[2] == 3 and (3, 4) not in w.asked


def test_a_photo_the_video_check_flagged_under_the_line_does_not_come_back(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, merged(OWN, {3: {4}, 6: {3}}))
    flagged = {LINES[3]: {scene_planner.picture_id(w.pool[2])}}
    _, fit = w.plan(judged={"failed": flagged, "passed": set()})
    assert not any(r.get("moved") for r in fit["swapped"]) and (3, 4) not in w.asked


def test_a_photo_refused_under_a_line_does_not_return_there_further_along_the_chain(tmp_path, monkeypatch):
    """3 shows beat 4, 5 shows beat 3, 6 shows beat 5; the video check refused 5 under beat 3's line (review b2)."""
    shows = merged(OWN, {3: {4}, 5: {3}, 6: {5}})
    assert World(tmp_path, monkeypatch, shows).plan()[0] == [1, 2, 5, 3, 6]
    w = World(tmp_path / "refused", monkeypatch, shows)
    order, _ = w.plan(judged={"failed": {LINES[2]: {scene_planner.picture_id(w.pool[4])}}, "passed": set()})
    assert order[2] == 3 and (5, 3) not in w.asked


def test_the_photos_of_an_approved_storyboard_stay_on_their_beats(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, merged(OWN, {3: {4}, 6: {3}}))
    order, fit = w.plan(storyboard=True)
    assert order[:3] + order[4:] == [1, 2, 3, 5] and not any(r.get("moved") for r in fit["swapped"])


def test_a_blocked_beat_is_tried_again_once_a_later_move_freed_a_photo(tmp_path, monkeypatch):
    """Beat 3 has the only general view, 6, which shows beat 4's line; beat 4 is blocked and tried first, in vain. Then
    beat 3 gets 5 (7 goes to beat 5), 6 is free, and beat 4 takes it."""
    records = [("Colossus.jpg", "Shows the monument.", "yes", True)] * 5 + [
        ("Colossus 6.jpg", VIEW, "yes", True), ("Colossus 7.jpg", "Shows the monument.", "yes", True)]
    w = World(tmp_path, monkeypatch, {2: {2}, 5: {5, 3}, 6: {4}, 7: {5}}, records=records)
    order, fit = w.plan()
    assert order == [1, 2, 5, 6, 7] and fit["unshown"] == [] and w.gate(order)["repeats"] == []


def test_a_photo_the_video_check_passed_moves_only_for_a_hold_the_gate_refuses(tmp_path, monkeypatch):
    for name, seen in (("held", "Shows the monument."), ("stand_in", VIEW)):
        records = [("Colossus.jpg", "Shows the monument.", "yes", True)] * 5 + [
            ("Colossus 6.jpg", "Shows the monument.", "yes", True), ("Colossus 7.jpg", seen, "yes", True)]
        w = World(tmp_path / name, monkeypatch, merged(OWN, {3: {4}, 6: {3}}), records=records)
        ids = {scene_planner.picture_id(p) for p in w.pool[:5]}
        order, fit = w.plan(judged={"failed": {}, "passed": ids})
        assert (order[3] == 3) is (name == "held"), order


# ------------------------------------------------------------------ an abstract line gives its photo
VIEW = "Exterior view of the whole site."


def test_an_abstract_line_takes_a_general_view_and_gives_the_photo_a_named_line_needs(tmp_path, monkeypatch):
    """No photo but 5 shows the named line and no look passes another under beat 5, which names nothing to see."""
    records = [("Colossus.jpg", "Shows the monument.", "yes", True)] * 5 + [("Colossus 6.jpg", VIEW, "yes", True)]
    w = World(tmp_path, monkeypatch, merged(OWN, {5: {4}}), records=records, classes=[5])
    monkeypatch.setattr(scene_planner, "_names_a_feature", lambda *a, **k: True)     # none may stand in under beat 4
    order, fit = w.plan()
    assert order == [1, 2, 3, 5, 6] and w.gate(order)["repeats"] == []
    assert fit["fits"] == [1, 2, 3, 4]
    assert [(r["beat"], r["to"]) for r in fit["stand_in"]] == [(5, "06_commons.jpg")]
    assert [(u["beat"], u["fallback"]) for u in fit["unshown"]] == [(5, "stand_in")]
    w = World(tmp_path / "named", monkeypatch, merged(OWN, {5: {4}}), records=records)      # beat 5 of unknown class
    assert w.plan()[0][4] == 5


@pytest.mark.parametrize("line, title, says", [
    ("Yet historians still puzzle over the crime.", "Great Colossus at dusk.jpg", 0),
    ("Drawings from 1737 prove it.", "Great Colossus at dusk.jpg", 1),
    ("An early engraving proves it.", "Engraving of the Great Colossus.jpg", 1),
    ("The Great Colossus remains.", "The Great Colossus.jpg", 0)])
def test_a_line_that_says_something_of_its_own_photo_does_not_give_it(tmp_path, line, title, says):
    [photo] = make_set(tmp_path / "topic", [(title, "It.", "yes", True)])
    assert scene_planner._says_of_photo(line, photo, SUBJECT) == says


@pytest.mark.parametrize("line, nothing", [
    ("Yet historians still puzzle over the ancient crime.", True), ("It still puzzles all.", True),
    ("The Great Colossus keeps its secret.", True), ("Napoleon never fired on it.", False),
    ("In that war the city burned.", False), ("The sultan ordered the attack.", False),
    ("Muhammad Sa'im al-Dahr was hanged for it.", False), ("Pilgrims left gifts.", False)])
def test_only_a_line_that_names_no_person_event_or_thing_gives_its_photo(tmp_path, monkeypatch, line, nothing):
    assert scene_planner._names_nothing(line, SUBJECT) is nothing
    monkeypatch.setitem(globals(), "LINES", [*LINES[:4], line])
    records = [("Colossus.jpg", "Shows the monument.", "yes", True)] * 5 + [("Colossus 6.jpg", VIEW, "yes", True)]
    w = World(tmp_path, monkeypatch, merged(OWN, {5: {4}}), records=records, classes=[5])
    monkeypatch.setattr(scene_planner, "_names_a_feature", lambda *a, **k: True)
    assert (w.plan()[0][4] == 6) is nothing
    from src import narrative_payoff
    monkeypatch.setattr(narrative_payoff, "nouns", lambda s: (_ for _ in ()).throw(OSError("no model")))
    assert scene_planner._names_nothing(line, SUBJECT) is False


# ------------------------------------------------------------------ the looks
def test_the_cited_photo_is_asked_first_and_a_beat_spends_ten_looks_at_most(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, merged(OWN, {5: {4}, 6: {5}}))
    w.run.mkdir()
    verdicts = [{"sentence": s, "kind": "shown", "visual": pc.NAMED_SUBJECT} for s in LINES]
    verdicts[3]["photo"] = 1
    (w.run / "picture_lines.json").write_text(json.dumps({
        "verdicts": verdicts, "photos": [{"file": "05_commons.jpg", "text": "the nose"}]}), encoding="utf-8")
    order, _ = w.plan()
    assert order == [1, 2, 3, 5, 6]
    assert [a for a in w.asked if a[1] == 4][:3] == [(4, 4), (6, 4), (5, 4)]   # its pick, unused, cited
    many = World(tmp_path / "many", monkeypatch, {n: {n, 4} for n in (2, 3, 5)}, n=14)
    calls = []
    real = scene_planner._spread_photos
    def spread(*args):
        calls.append(len(many.asked))
        real(*args)
        calls.append(len(many.asked))

    monkeypatch.setattr(scene_planner, "_spread_photos", spread)
    order, report = many.plan(max_calls=30)
    assert calls[1] - calls[0] == scene_planner.SPREAD_LOOKS
    # A final look outside that search can only check a photo actually selected for the resulting shot.
    assert all(order[beat - 1] == photo for photo, beat in many.asked[calls[1]:])
    assert report["judged"] == len(many.asked) <= 30


def test_with_the_runs_looks_spent_only_known_answers_are_read_and_the_checks_do_not_stop(tmp_path, monkeypatch):
    shows = merged(OWN, {3: {4}, 6: {3}})
    first = World(tmp_path, monkeypatch, shows)
    first.plan()
    used = len(first.asked)
    fresh = World(tmp_path / "fresh", monkeypatch, shows)
    _, fit = fresh.plan(max_calls=used - 1)
    assert fit["stopped"] == "" and fit["judged"] <= used - 1


# ------------------------------------------------------------------ what a photo is, by its record
def test_an_archives_description_of_the_object_does_not_make_a_photo_a_detail():
    """"One of the largest statues in the world" in the archive's text made every photo of the monument a detail."""
    entry = {"title": "File:The Great Colossus.jpg", "description": "One of the largest statues in the world.",
             "vision_review": {"reason": "Clear view of the flank with the hill behind.", "shot_class": "wide"}}
    assert scene_planner._stand_in_view(entry) == "exterior"
    assert scene_planner._stand_in_view({**entry, "description": "Detail of the paw."}) == "detail"
    entry["vision_review"]["reason"] = "A statue on a plinth."
    assert scene_planner._stand_in_view(entry) == "detail"


def test_the_topics_own_city_in_a_title_names_no_feature():
    entry = {"title": "File:The Great Colossus, Memphis.jpg", "vision_review": {"reason": VIEW}}
    assert scene_planner._names_a_feature(entry, "It fell.", SUBJECT)
    assert not scene_planner._names_a_feature(entry, "It fell.", SUBJECT, "Memphis Egypt")


def test_a_photo_is_not_moved_beside_its_own_crop_past_the_hold_limit(tmp_path, monkeypatch):
    """Beat 5 shows a crop of photo 3: photo 3 on beat 4 beside it would be one 9.6 s hold."""
    w = World(tmp_path, monkeypatch, merged(OWN, {3: {4}, 6: {3}}))
    monkeypatch.setattr(scene_planner, "_crop_hold_ok", lambda out, d, k, p: not (k == 3 and p == w.pool[2]))
    assert not any(r.get("moved") for r in w.plan()[1]["swapped"])
