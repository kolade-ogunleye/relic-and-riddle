"""rc88 B: a held shot the Reel gate refuses where unused photos of the topic were left (production, Amber Room
re-render 2026-12-22; Hal Saflieni and Borobudur the same class).

The Amber Room set: 18 on-topic photos, every one an inside view or a detail of the room. Beats 4 and 7 said lines
no photo shows ("soldiers ... dismantled the entire", "Royal Air Force bombing in August 1944 struck."); a declared
stand-in for a named subject was an exterior view or a plan only, so none existed: the previous shot was held (10.2 s
and 9.0 s, two repeats) and the plan gate stopped the run. Now an inside view of the topic's own stands in after
every exterior view and plan when the line names no part of the site (no part word, no part by name) and no record
of the set names what the line names; a line that names one (the Holy of Holies) keeps the 2026-12-18 rule. Where the
hold stays, the run's failure says why: the set is too thin, or what each photo left is (a detail, an inside view for
a line naming a part, ...).

Records are shaped from production's (archive title, the photo review's reason; no shot class)."""

import re
from pathlib import Path

import pytest

from src import config, scene_planner
from src.picture_coverage import NAMED_SUBJECT
from tests.test_stab_standin import HYPOGEUM, LINE, SUBJECT, beats_for, looks, make_set

AMBER = "The Amber Room Heist"
SOLDIERS = "By one estimate, soldiers of Nazi Germany's Army Group North dismantled the entire"
BOMBING = "Royal Air Force bombing in August 1944 struck."
# 18 photos as production's set records them: inside views and details of the reconstructed room
ROOM = [
    ("Reconstructed Amber Room IMG 6163 12.jpg", "Clear view of the reconstructed Amber Room in Catherine Palace."),
    ("Reconstructed Amber Room IMG 6163 11.jpg", "Clear view of the reconstructed Amber Room corner and wall panels."),
    ("Reconstructed Amber Room IMG 6182 01.jpg", "Detailed view of the upper frieze and amber paneling."),
    ("Reconstructed Amber Room IMG 6222 07.jpg", "Upper wall and ceiling detail of the reconstructed Amber Room."),
    ("20230518 Reconstructed Amber Room 12.jpg", "Wall detail showing amber mosaic paneling in the room."),
    ("20230518 Reconstructed Amber Room 14.jpg", "Amber mosaic wall panels with mirrored sconces in the room."),
    ("20230518 Reconstructed Amber Room 08.jpg", "Upper gilded frieze and amber panels of the reconstructed room."),
    ("20230518 Reconstructed Amber Room 24.jpg", "View above the doorway showing gilded carvings and amber paneling."),
    # unused by the plan
    ("20230518 Reconstructed Amber Room 02.jpg",
     "Upward view toward the painted ceiling and gilded cornice of the Amber Room."),
    ("Reconstructed Amber Room IMG 6182 15.jpg",
     "View of the upper wall, windows, and ornate doorway in the reconstructed Amber Room."),
    ("20230518 Reconstructed Amber Room 09.jpg", "Arched windows and gilded mirrors on the window wall of the room."),
    ("Reconstructed Amber Room IMG 6182 20.jpg", "Florentine mosaic within amber frame and corner table."),
    ("Reconstructed Amber Room IMG 6163 15.jpg", "Close-up of the ornate corner clock and amber wall mosaic."),
    ("20230518 Reconstructed Amber Room 20.jpg", "Wide shot of the corner of the room with mosaic panels."),
    ("20230518 Reconstructed Amber Room 16.jpg", "Detail of carved gilded frames on the amber wall."),
    ("20230518 Reconstructed Amber Room 18.jpg", "Close-up of an amber panel with a carved cartouche."),
    ("20230518 Reconstructed Amber Room 21.jpg", "Detail of the parquet floor and lower amber panels."),
    ("20230518 Reconstructed Amber Room 22.jpg", "Detail of a gilded sconce on an amber wall."),
]
SOLDIERS_AT, BOMBING_AT = 3, 6          # beats 4 and 7 (0-based)
SECONDS = [5.0, 5.2, 5.1, 5.1, 4.6, 4.5, 4.5, 5.0, 4.0]   # beats 3-4 held: 10.2 s, beats 6-7: 9.0 s; 9: a graphic


@pytest.fixture(autouse=True)
def reel(tmp_path, monkeypatch):
    # the stand-in lane's Reel set-up (test_stab_standin.reel is autouse there, not here)
    from src import beat_images, image_gen, picture_coverage
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(beat_images, "FIT_CACHE_FILE", tmp_path / "cache" / "picture_fit.json")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", False, raising=False)
    monkeypatch.setattr(image_gen, "find_references", lambda *a, **k: ([], "no reference (test)"))
    monkeypatch.setattr(picture_coverage, "locate_feature", lambda *a, **k: None)
    scene_planner._folder_credits.cache_clear()
    yield
    scene_planner._folder_credits.cache_clear()


def amber_beats(visual):
    beats = [{"start": sum(SECONDS[:i]), "end": sum(SECONDS[:i + 1]), "text": f"The amber panels part {i + 1}."}
             for i in range(len(SECONDS))]
    for k, line in ((SOLDIERS_AT, SOLDIERS), (BOMBING_AT, BOMBING)):
        beats[k] = {**beats[k], "text": line, **({"visual": visual} if visual else {})}
    return beats


def unmatched(monkeypatch):
    """Every photo shows its own beat's line; no photo shows beat 4's or beat 7's."""
    from src import beat_images

    def look(path, query, size=512, ask=None, **_k):
        ok = SOLDIERS not in str(query) and BOMBING not in str(query)
        return {"checked": True, "shows": ok, "burned_in_text": False,
                "reason": "it" if ok else "not that", "intruder": "none", "line": "fits" if ok else "against",
                "something_to_see": True, "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)


def plan(tmp_path, records, scenes_of, visual):
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in records])
    beats = amber_beats(visual)
    scenes = scenes_of(pool) + [tmp_path / "run" / "graphic_numbers.mp4"]   # 8 photo beats and our graphic
    out, fit = scene_planner.fit_to_lines(beats, scenes, pool, AMBER, durations=SECONDS, work_dir=tmp_path / "run")
    fits = {b - 1: True for b in fit["fits"]}
    fits.update({u["beat"] - 1: False for u in fit["unshown"]})
    available = len({scene_planner.picture_id(p) for p in pool})
    beats, out, seconds, _where, held = scene_planner.hold_for_short_pool(beats, out, list(SECONDS), fits=fits,
                                                                          available=available)
    return pool, out, seconds, fit, held


@pytest.mark.parametrize("visual", [NAMED_SUBJECT, None])
def test_the_amber_plan_takes_unused_photos_of_the_room_and_passes_the_gate(tmp_path, monkeypatch, visual):
    unmatched(monkeypatch)
    pool, out, seconds, fit, held = plan(tmp_path, ROOM, lambda pool: list(pool[:8]), visual)
    gate = scene_planner.reel_photo_coverage(out, seconds)
    assert gate["ok"], gate["problems"]
    assert gate["repeats"] == [] and gate["long_holds"] == [] and gate["distinct"] == 8
    assert fit["held"] == [] and [r["beat"] for r in fit["stand_in"]] == [4, 7]
    for k in (SOLDIERS_AT, BOMBING_AT):    # an unused photo of the room, never one the plan shows elsewhere
        assert out[k] in pool[8:] and out.count(out[k]) == 1
    assert all(u["fallback"] == "stand_in" for u in fit["unshown"])


def test_a_five_photo_set_for_eight_beats_still_fails_and_says_the_set_is_thin(tmp_path, monkeypatch):
    unmatched(monkeypatch)
    pool, out, seconds, fit, held = plan(tmp_path, ROOM[:5],
                                         lambda pool: [pool[0], pool[1], pool[2], pool[3], pool[4],
                                                       pool[2], pool[3], pool[4]], NAMED_SUBJECT)
    gate = scene_planner.reel_photo_coverage(out, seconds)
    assert not gate["ok"]
    message = scene_planner.coverage_refusal(gate, fit, held)
    assert message.startswith("Reel photo coverage: ")
    assert "The photo set is too thin (5 distinct photos for 8 photo beats): no unused photo of the topic was left " \
           "for “By one estimate, soldiers of Nazi Germany" in message
    assert " What to do: add a photo in /photos: one that shows “By one estimate, soldiers" in message   # rc93
    # beat 4: nothing left; beat 7: its own pick (a detail, no stand-in) was left by beat 4's hold
    assert [u["hold_refused"] for u in fit["unshown"]] == ["thin", "no_stand_in"]


def test_a_line_naming_a_feature_the_set_records_keeps_the_ruling_and_says_why(tmp_path, monkeypatch):
    """Hal Saflieni (2026-12-18 ruling, test_stab_standin): the Holy of Holies is named by the set's own records, so
    no inside view stands in; the shot is held and the failure says that photos were left but none may stand in."""
    pool = make_set(tmp_path / "topic", HYPOGEUM)
    looks(monkeypatch, LINE, set())
    out, fit = scene_planner.fit_to_lines(beats_for(LINE, NAMED_SUBJECT), list(pool[:9]), pool, SUBJECT,
                                          work_dir=tmp_path / "run")
    assert not fit.get("stand_in") and fit["held"][-1]["beat"] == 7
    [row] = [u for u in fit["unshown"] if u.get("hold_refused")]
    assert row["hold_refused"] == "no_stand_in"
    gate = scene_planner.reel_photo_coverage(out, [4.5] * 9)
    assert not gate["ok"]
    assert ("Unused photos of the topic are left, but none may stand in for “Sunlight during the winter solstice "
            "illuminated the facade…”: 2 show text, 1 is a detail or close-up, 1 could be taken for what the line "
            "names, 1 is an inside view, and the line names a part of the site. What to do: add a photo") in \
        scene_planner.coverage_refusal(gate, fit, {"short": False})
    assert sum(row["stand_in_refusals"].values()) == row["unused_own"] == 5


def test_the_message_says_only_details_were_left_when_that_is_why(tmp_path, monkeypatch):
    """Review R4: the plan shows every inside view of the room; the ten photos left are details, never a stand-in.
    The message says so, not that they could be taken for what the line names. (rc89: the wide shot of the room's
    corner and the view of its corner are inside views, no details, so the plan shows them away from beats 4 and 7.)"""
    unmatched(monkeypatch)
    pool, out, seconds, fit, held = plan(tmp_path, ROOM, lambda pool: [pool[i] for i in (0, 8, 9, 2, 10, 1, 3, 13)],
                                         NAMED_SUBJECT)
    gate = scene_planner.reel_photo_coverage(out, seconds)
    assert not gate["ok"] and not fit.get("stand_in")
    rows = [u for u in fit["unshown"] if u.get("hold_refused")]
    assert [u["hold_refused"] for u in rows] == ["no_stand_in", "no_stand_in"]
    assert all(set(u["stand_in_refusals"]) == {"detail"} for u in rows)
    message = scene_planner.coverage_refusal(gate, fit, held)
    assert re.search(r"none may stand in for “By one estimate, soldiers[^”]*”: (\d+) are details or close-ups; nor "
                     r"for “Royal Air Force bombing in August 1944 struck\.”: (\d+) are details or close-ups\. "
                     "What to do: add", message)
    assert [u["stand_in_refusals"]["detail"] for u in rows] == [u["unused_own"] for u in rows]
    assert "could be taken" not in message


HAL_NO_RECORDS = [(t.replace("The Holy of Holies", "Lower Hall"), r.replace("Holy of Holies", "lower hall"), *rest)
                  for t, r, *rest in HYPOGEUM[:9]] + [
    ("Hal Saflieni Hypogeum interior.jpg", "Interior view of the rock-cut halls of the hypogeum.", "yes", True)]
SHRINE = "Archaeologists named its innermost shrine the Holy of Holies."


@pytest.mark.parametrize("line", [SHRINE, "Pilgrims called its innermost part “the Womb”.",
                                  "The Holy of Holies lies deeper still."])
def test_a_line_naming_a_part_never_gets_an_inside_view_even_if_no_record_names_it(tmp_path, monkeypatch, line):
    """Review R5 (the reviewer's probe): no record of the set names the Holy of Holies, one generic inside view is
    left, no exterior or plan. The line names a part of the site, so no inside view stands in (2026-12-18 ruling)."""
    pool = make_set(tmp_path / "topic", HAL_NO_RECORDS)
    looks(monkeypatch, line, set())
    out, fit = scene_planner.fit_to_lines(beats_for(line, NAMED_SUBJECT), list(pool[:9]), pool, SUBJECT,
                                          work_dir=tmp_path / "run")
    assert not fit.get("stand_in") and out[6] != pool[9]
    [row] = [u for u in fit["unshown"] if u.get("hold_refused")]
    assert row["stand_in_refusals"].get("inside") == 1


def test_a_line_about_the_topic_as_a_whole_may_take_the_inside_view(tmp_path, monkeypatch):
    """The lander's ruling: a line about the whole ("Yet the room remains lost.") may take an inside view."""
    line = "Its builders left no written record."
    pool = make_set(tmp_path / "topic", HAL_NO_RECORDS)
    looks(monkeypatch, line, set())
    out, fit = scene_planner.fit_to_lines(beats_for(line, NAMED_SUBJECT), list(pool[:9]), pool, SUBJECT,
                                          work_dir=tmp_path / "run")
    assert [r["to"] for r in fit["stand_in"]] == [pool[9].name] and out[6] == pool[9]


@pytest.mark.parametrize("line, subject, names", [
    (SHRINE, SUBJECT, True), ("The Holy of Holies lies deeper still.", SUBJECT, True),
    ("Pilgrims called it “the Womb”.", SUBJECT, True), ("Its upper gallery collapsed.", SUBJECT, True),
    ("Yet the room remains lost.", AMBER, False), ("The Amber Room was looted.", AMBER, False),
    (SOLDIERS, AMBER, False), (BOMBING, AMBER, False),
    # re-review fix 3: a definite name is a part only with a part word, as "X of Y", or quoted
    ("Its fate after the Second World War is unknown.", AMBER, False),
    ("The Red Army reached Konigsberg in April 1945.", AMBER, False),
    ("It was shipped across the Black Sea.", AMBER, False), ("A panel went to the British Museum.", SUBJECT, True),
    ("It went to the British Museum.", SUBJECT, False), ("It sat near the Bay of Naples.", SUBJECT, False),
    ("The Battle of Actium ended it.", SUBJECT, False), ("Visitors walked the Hall of Mirrors.", SUBJECT, True),
    ("The Upper Gallery collapsed.", SUBJECT, True),
    # the topic's own kind: the Amber Room's "chamber" is the room
    ("By one estimate, soldiers dismantled the chamber within 36 hours under expert supervision.", AMBER, False),
    ("By one estimate, soldiers dismantled the chamber within 36 hours under expert supervision.", SUBJECT, True),
])
def test_what_names_a_part_of_the_site(line, subject, names):
    assert scene_planner._line_names_a_part(line, subject) is names


# Fix round 3 (the reviewer's lines, scr/partwords.py): an "X of Y" name is a part only when its head is a part word
# or the name repeats its head; an event, an institution, a title or a building elsewhere is none
@pytest.mark.parametrize("name", [
    "the Eruption of Mount Vesuvius", "the Burning of Konigsberg", "the Destruction of Konigsberg",
    "the Conquest of Mexico", "the Reign of Terror", "the Church of England", "the Knights of Malta",
    "the House of Wisdom", "the Royal Collection of Art", "the Sultan of Delhi", "the Pharaoh of Egypt",
    "the Marquis of Brandenburg", "the Catherine Palace of Tsarskoye Selo", "the Book of the Dead",
    "the Spanish Conquest of the Inca"])
@pytest.mark.parametrize("subject", [AMBER, SUBJECT])
def test_an_x_of_y_name_not_headed_by_a_part_names_none(name, subject):
    assert not scene_planner._line_names_a_part(f"It is told of {name}.", subject)


@pytest.mark.parametrize("name", ["the Holy of Holies", "the Hall of Mirrors", "the Court of the Myrtles",
                                  "the Great Hall of Columns"])
@pytest.mark.parametrize("subject", [AMBER, SUBJECT])
def test_an_x_of_y_name_headed_by_a_part_or_repeating_its_head_names_one(name, subject):
    assert scene_planner._line_names_a_part(f"It is told of {name}.", subject)


# Fix round 4: possessive and irregular plural forms of part words are read as the part word
@pytest.mark.parametrize("line", [
    "They stripped the Shrine's gold.", "They stripped the shrine’s gold.", "The Hall's mirrors shone.",
    "The halls’ mirrors shone.", "The Upper Galleries collapsed.", "Its balconies collapsed.",
    "Its sanctuaries were sealed.", "Its arches fell.", "Its porches fell.", "Its niches held lamps."])
def test_a_possessive_or_plural_part_word_names_a_part(line):
    assert scene_planner._line_names_a_part(line, SUBJECT)


@pytest.mark.parametrize("word", ["glass", "series", "Moses", "crosses", "boxes", "well"])
def test_other_words_keep_their_form(word):
    assert scene_planner._part_word(word) == ""
    assert not scene_planner._line_names_a_part(f"It held the {word} as well.", SUBJECT)


@pytest.mark.parametrize("line", ["The room's amber glowed.", "The room’s amber glowed.", "The rooms' amber glowed.",
                                  "Its chambers were emptied."])
def test_the_topics_own_kind_stays_its_own_in_any_form(line):
    assert not scene_planner._line_names_a_part(line, AMBER)


def test_the_topics_places_are_no_part_of_it():
    assert not scene_planner._line_names_a_part("It stood on the Temple Mount.", SUBJECT, "Jerusalem Temple Mount")
    assert scene_planner._line_names_a_part("It stood on the Temple Mount.", SUBJECT)


@pytest.mark.parametrize("line", ["Its fate after the Second World War is unknown.",
                                  "The Red Army reached Konigsberg in April 1945."])
def test_an_event_or_an_army_named_by_the_line_leaves_the_room_its_stand_in(tmp_path, monkeypatch, line):
    """Re-review fix 3: with the Amber set (only inside views and details left), these lines name no part of the
    site, so an unused inside view of the room stands in and the gate passes."""
    from src import beat_images

    def look(path, query, size=512, ask=None, **_k):
        ok = line not in str(query) and BOMBING not in str(query)
        return {"checked": True, "shows": ok, "burned_in_text": False,
                "reason": "it" if ok else "not that", "intruder": "none", "line": "fits" if ok else "against",
                "something_to_see": True, "cut_off": False}
    monkeypatch.setattr(beat_images, "picture_look", look)
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in ROOM])
    beats = amber_beats(NAMED_SUBJECT)
    beats[SOLDIERS_AT] = {**beats[SOLDIERS_AT], "text": line}
    scenes = list(pool[:8]) + [tmp_path / "run" / "graphic_numbers.mp4"]
    out, fit = scene_planner.fit_to_lines(beats, scenes, pool, AMBER, durations=SECONDS, work_dir=tmp_path / "run")
    assert [r["beat"] for r in fit["stand_in"]] == [4, 7] and out[SOLDIERS_AT] in pool[8:]
    assert scene_planner.reel_photo_coverage(out, SECONDS)["ok"]


def test_an_exterior_view_still_comes_before_an_inside_one(tmp_path):
    records = [("Hero.jpg", "Hero."), ROOM[8],
               ("Reconstructed Amber Room exterior.jpg", "Exterior view of the palace from the park."), ROOM[9]]
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in records])
    got = scene_planner._stand_in(1, BOMBING, [pool[0], pool[0]], pool[1:], [], NAMED_SUBJECT, None, AMBER)
    assert got == pool[2]
    inside = scene_planner._stand_in(1, BOMBING, [pool[0], pool[0]], [pool[1], pool[3]], [], NAMED_SUBJECT, None,
                                     AMBER)
    assert inside in (pool[1], pool[3])


def test_a_landscape_video_is_unchanged(tmp_path, monkeypatch):
    """16:9 has no plan gate (_hold_refused is False there): the previous shot is held, as before."""
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1920)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1080)
    unmatched(monkeypatch)
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in ROOM])
    out, fit = scene_planner.fit_to_lines(amber_beats(NAMED_SUBJECT), list(pool[:8]), pool, AMBER,
                                          durations=SECONDS, work_dir=tmp_path / "run")
    assert not fit.get("stand_in") and out[SOLDIERS_AT] == pool[SOLDIERS_AT - 1]
    assert not any(u.get("hold_refused") for u in fit["unshown"])


def test_the_message_for_a_long_hold_alone_says_what_to_do():
    gate = {"problems": ["a photograph on screen over 6 s: beat 4 6.1 s"],
            "long_holds": [{"beats": [4], "seconds": 6.1}]}
    assert scene_planner.coverage_refusal(gate, {"unshown": []}, {"short": False}) == (
        "Reel photo coverage: a photograph on screen over 6 s: beat 4 6.1 s. What to do: shorten the line said "
        "over that photo with Regenerate (Re-render keeps the script as it is), or add a photo in /photos that shows "
        "the end of the line. Then make the video again.")


def test_the_main_run_raises_the_planners_message():
    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    said = source.index("refused = MissingAssetsError(coverage_refusal(coverage_gate, fit_report, held,")
    assert "raise refused" in source[said:said + 600]
