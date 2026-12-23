"""rc89 stand-in: production's Amber Room run on rc88 (23 Dec 2026) held beat 4 ("By one estimate, soldiers of Nazi
Germany's Army Group North dismantled the entire chamber ...") and the gate stopped the run, while beat 7 took a
stand-in.

Root cause: the set-level rule that bars inside views (_set_names_line) read every picture record of the plan,
including photos fetched for other lines and every description. A palace facade fetched for beat 2 is described as
"... German ..." and the line says "Nazi Germany's", so every inside view of the room was barred, though no photo of
the topic's own names anything the line names. Now only what the topic's own photos are recorded to show counts
(archive title and photo review), never a fetched photo, a description, a look's verdict, a place, a month or a word of
how a view was taken. The 2026-12-18 ruling holds: a set whose own photo names the line's feature still refuses.

The detail class: a photo the review saw as a view of a space ("Wide shot of the corner of the reconstructed Amber
Room with mosaic panels and clock") is no detail for a thing it names in that space; a close-up or detail word still
makes one, and a view of a thing in a space ("view of the statue in the hall") is still a detail.

Records are shaped from production's (credits.json of the topic and of beat_images)."""

import json
from pathlib import Path

import pytest

from src import scene_planner
from src.picture_coverage import NAMED_SUBJECT
from tests.test_stab_standin import make_set

AMBER = "The Looted Amber Room of Catherine Palace"
PLACES = "Pushkin Pushkin Russia Catherine Palace"
SOLDIERS = ("By one estimate, soldiers of Nazi Germany's Army Group North dismantled the entire chamber within 36 "
            "hours under expert supervision.")
BOMBING = "Royal Air Force bombing in August 1944 struck."
ROOM = [   # the topic's own photos as production records them (photo review reasons)
    ("Reconstructed Amber Room IMG 6163 12.jpg", "Clear view of the reconstructed Amber Room in Catherine Palace."),
    ("Russland - St. Petersburg - Das Bernsteinzimmer - Panoramafoto.jpg",
     "Panoramic view of the reconstructed Amber Room."),
    ("Reconstructed Amber Room IMG 6182 01.jpg",
     "Detailed view of the upper frieze and amber paneling in the reconstructed Amber Room."),
    ("Reconstructed Amber Room IMG 6182 15.jpg",
     "View of the upper wall, windows, and ornate doorway in the reconstructed Amber Room."),
    ("Reconstructed Amber Room IMG 6182 20.jpg",
     "Florentine mosaic within amber frame and corner table in the reconstructed Amber Room."),
    # unused by the plan
    ("20230518 Reconstructed Amber Room 02.jpg",
     "Upward view toward the painted ceiling and gilded cornice of the Amber Room."),
    ("20230518 Reconstructed Amber Room 09.jpg",
     "Arched windows and gilded mirrors on the window wall of the Amber Room."),
    ("Reconstructed Amber Room IMG 6163 15.jpg",
     "Close-up of the ornate corner clock and amber wall mosaic in the reconstructed room."),
]
FACADE = {   # production's beat_images record of the palace facade fetched for beat 2 (no photo review)
    "file": "beat02_2.jpg", "title": "File:Ekaterininsky Palace. Tsarskoe Selo. (34760026411).jpg",
    "license": "CC BY-SA 2.0", "artist": "A. Photographer", "source_url": "https://example.org/beat02_2.jpg",
    "description": "The Catherine Palace was the Rococo summer residence of the Russian tsars. German troops "
                   "occupied it in 1941.",
    "beat": 2, "looked": "The image shows the grand blue and gold exterior facade and garden grounds of the palace."}


def amber_set(tmp_path: Path, rows=ROOM) -> tuple[list[Path], list[Path]]:
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in rows])
    fetched = tmp_path / "topic" / "beat_images"
    fetched.mkdir()
    (fetched / FACADE["file"]).write_bytes((tmp_path / "topic" / "01_commons.jpg").read_bytes())
    (fetched / "credits.json").write_text(json.dumps({"reviewed": True, "images": [FACADE]}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return pool, [fetched / FACADE["file"]]


def plan_of(pool: list[Path], reserve: list[Path]) -> list[Path]:
    # beats 1-10 as production planned them: the room's 01, 02, 04, 05 shown; beat 4's own pick a mosaic detail
    return [pool[1], reserve[0], pool[2], pool[4], reserve[0], reserve[0], reserve[0], reserve[0], pool[0], pool[3]]


def test_a_photo_fetched_for_another_line_no_longer_bars_the_room_from_standing_in(tmp_path):
    """Production 23 Dec: beat 4 held ({'detail': 10, 'names': 2}); now an unused inside view of the room stands in,
    and beat 7 takes the other one."""
    pool, reserve = amber_set(tmp_path)
    out = plan_of(pool, reserve)
    assert not scene_planner._set_names_line(SOLDIERS, AMBER, [*out, *pool, *reserve], PLACES)
    why: dict = {}
    first = scene_planner._stand_in(3, SOLDIERS, out, pool, reserve, NAMED_SUBJECT, None, AMBER, PLACES, why=why)
    assert first in pool[5:7] and why == {"detail": 2}
    out[3] = first
    second = scene_planner._stand_in(6, BOMBING, out, pool, reserve, NAMED_SUBJECT, None, AMBER, PLACES)
    assert second in pool[5:7] and second != first


def own_record(tmp_path: Path, title: str, seen: str, description: str = "", looked: str = "") -> list[Path]:
    pool = make_set(tmp_path / "own", [(title, seen, "yes", True, description or Path(title).stem)])
    if looked:
        credits = tmp_path / "own" / "credits.json"
        data = json.loads(credits.read_text(encoding="utf-8"))
        data["images"][0]["looked"] = looked
        credits.write_text(json.dumps(data), encoding="utf-8")
        scene_planner._folder_credits.cache_clear()
    return pool


@pytest.mark.parametrize("title, seen, description, looked, line", [
    # an archive's description says what befell the object, not what the photo shows
    ("Reconstructed Amber Room 02.jpg", "View of the reconstructed Amber Room.",
     "The original panels were dismantled by German soldiers of Army Group North in 1941.", "", SOLDIERS),
    # a look's verdict may repeat the line it refused
    ("Reconstructed Amber Room 15.jpg", "View of the reconstructed Amber Room.", "",
     "The image shows the reconstructed Amber Room rather than German soldiers of Army Group North dismantling it.",
     SOLDIERS),
    # a month, a place, a word of how a view was taken
    ("Reconstructed Amber Room, August 2012.jpg", "View of the reconstructed Amber Room.", "", "", BOMBING),
    ("Amber Room, Pushkin, Russia.jpg", "The reconstructed Amber Room in Pushkin, Russia.", "", "",
     "Soldiers reached Pushkin, Russia."),
    ("Amber Room north wall.jpg", "View of the north wall of the Amber Room.", "", "", SOLDIERS),
])
def test_what_no_own_photo_shows_does_not_bar_an_inside_view(tmp_path, title, seen, description, looked, line):
    pool = own_record(tmp_path, title, seen, description, looked)
    assert not scene_planner._set_names_line(line, AMBER, pool, PLACES)


def test_a_photo_fetched_for_a_line_or_a_context_shot_never_counts(tmp_path):
    pool, reserve = amber_set(tmp_path)
    line = "German troops occupied the Rococo summer residence of the tsars."
    assert not scene_planner._set_names_line(line, AMBER, [*pool, *reserve], PLACES)
    context = make_set(tmp_path / "ctx", [("Rococo summer residence.jpg", "The Rococo summer residence.", "partly",
                                           True)])
    assert not scene_planner._set_names_line(line, AMBER, context, PLACES)


@pytest.mark.parametrize("title, seen, line", [
    ("Hal Saflieni Hypogeum – Middle Level – The Holy of Holies.jpg",
     "Clear photograph of the Holy of Holies inside the Hal Saflieni Hypogeum.",
     "Its Holy of Holies faced the winter sun."),
    ("Amber Room, the Mirror Pilaster.jpg", "View of the Amber Room.", "Its Mirror Pilasters survived the fire."),
    ("Amber Room.jpg", "The Mirror Pilaster on the south wall of the Amber Room.", "Its Mirror Pilasters survived."),
])
def test_an_own_photo_naming_the_lines_feature_still_bars_an_inside_view(tmp_path, title, seen, line):
    """The 2026-12-18 ruling: the set records the feature the line names, so an inside view could be taken for it."""
    pool = own_record(tmp_path, title, seen)
    subject = "The Hal Saflieni Hypogeum" if "Hypogeum" in title else AMBER
    assert scene_planner._set_names_line(line, subject, pool, PLACES)


def entry(seen: str, title: str = "File:Reconstructed Amber Room.jpg", description: str = "") -> dict:
    return {"title": title, "description": description,
            "vision_review": {"shows_topic": "yes", "usable": True, "safe": True, "duplicate_of": None,
                              "reason": seen}}


@pytest.mark.parametrize("seen", [
    "Wide shot of the corner of the reconstructed Amber Room with mosaic panels and clock.",
    "Clear view of the reconstructed Amber Room corner and wall panels.",
    "View into the chamber with carved panels.", "View of the room with a display case.",
])
def test_a_view_of_a_space_is_no_detail_for_the_things_it_names(seen):
    assert scene_planner._stand_in_view(entry(seen)) == "interior"


@pytest.mark.parametrize("seen, description", [
    ("Close-up of the ornate corner clock and amber wall mosaic in the reconstructed room.", ""),
    ("Detailed view of the upper frieze and amber paneling in the reconstructed Amber Room.", ""),
    ("View above the doorway showing gilded carvings and amber paneling.", ""),
    ("Amber mosaic wall panels with mirrored sconces in the reconstructed room.", ""),
    ("View of the statue in the great hall.", ""),
    ("Wide view of the carved reliefs in the hall.", ""),
    ("View of the reconstructed Amber Room.", "Detail of the north wall."),
    # review fix 1: a thing named through its space
    ("Shot of the room's frieze.", ""), ("View of the chapel's niches.", ""), ("View of the vault mosaics.", ""),
    ("View of the chamber wall reliefs.", ""), ("View of the hall statues.", ""), ("View of the rooms' panels.", ""),
])
def test_a_close_up_or_a_thing_in_a_space_stays_a_detail(seen, description):
    assert scene_planner._stand_in_view(entry(seen, description=description)) == "detail"


# Fix round 1, R2: a single definite capitalised name of the line ("the Treasury", "the Sleeping Lady") that any record
# of the set carries as written bars an inside view, whichever photo it is and whatever field (as on rc88)
def carried_by(tmp_path: Path, where: str, text: str) -> list[Path]:
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in ROOM[:6]])
    if where == "own description":
        pool = make_set(tmp_path / "topic", [(t, r, "yes", True, text if i == 5 else Path(t).stem)
                                             for i, (t, r) in enumerate(ROOM[:6])])
        return pool
    if where == "context shot":
        return pool + make_set(tmp_path / "ctx", [("Old print.jpg", "An old print.", "partly", True, text)])
    fetched = dict(FACADE, description=text)
    folder = tmp_path / "topic" / "beat_images"
    folder.mkdir()
    (folder / fetched["file"]).write_bytes(pool[0].read_bytes())
    (folder / "credits.json").write_text(json.dumps({"reviewed": True, "images": [fetched]}), encoding="utf-8")
    scene_planner._folder_credits.cache_clear()
    return pool + [folder / fetched["file"]]


@pytest.mark.parametrize("where", ["own description", "context shot", "beat image"])
@pytest.mark.parametrize("line, text", [
    ("The Treasury lies deeper still.", "A view towards the Treasury, carved into the rock."),
    ("Pilgrims prayed before the Sleeping Lady.", "The Sleeping Lady was found on the lower level."),
])
def test_a_feature_named_only_by_a_description_or_another_photo_still_bars(tmp_path, where, line, text):
    assert scene_planner._set_names_line(line, AMBER, carried_by(tmp_path, where, text), PLACES)


@pytest.mark.parametrize("line", [
    "The German soldiers took the panels.", SOLDIERS, "German troops occupied the Rococo summer residence.",
    "Its fate after the Second World War is unknown.", "The Red Army reached Konigsberg.",
    "At the Catherine Palace stood an imperial amber chamber.",
])
def test_a_people_an_event_an_army_or_the_topics_own_name_does_not(tmp_path, line):
    text = ("German troops of the Red Army and the Second World War took the Rococo summer residence, the Catherine "
            "Palace.")
    for where in ("own description", "context shot", "beat image"):
        assert not scene_planner._set_names_line(line, AMBER, carried_by(tmp_path / where, where, text), PLACES)


# Fix round 1, R3: an ordinary word an own photo's review shares with the line does not bar; a capitalised name or a
# part word in it does, and an own photo's archive title still does
@pytest.mark.parametrize("seen, line, bars", [
    ("Massive carved rock walls of the central hall.", "Builders carved the massive rock in early times.", False),
    ("Partisan graffiti on the tunnel walls.", "Partisan detachments went underground.", False),
    ("Clear photograph of the Sleeping Lady figure.", "Pilgrims revered a sleeping lady figure.", True),
])
def test_only_a_feature_word_of_an_own_photos_review_bars(tmp_path, seen, line, bars):
    pool = own_record(tmp_path, "Reconstructed Amber Room 02.jpg", seen)
    assert scene_planner._set_names_line(line, AMBER, pool, PLACES) is bars


# Fix round 2: a possessive name is a name whatever follows it; without the noun model every such name is kept
@pytest.mark.parametrize("line", ["Offerings lay in the Treasury's dark.", "Offerings lay in the Treasury’s dark."])
def test_a_possessive_name_carried_by_a_context_shots_title_bars(tmp_path, line):
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in ROOM[:4]])
    context = make_set(tmp_path / "ctx", [("The Treasury at dusk.jpg", "An old print.", "partly", True)])
    assert scene_planner._set_names_line(line, AMBER, pool + context, PLACES)


def test_a_name_is_kept_when_the_noun_model_cannot_load(tmp_path, monkeypatch, caplog):
    from src import narrative_payoff

    def broken(sentence):
        raise OSError("model missing")
    monkeypatch.setattr(narrative_payoff, "nouns", broken)
    pool = make_set(tmp_path / "topic", [(t, r, "yes", True) for t, r in ROOM[:4]])
    context = make_set(tmp_path / "ctx", [("The Treasury at dusk.jpg", "An old print.", "partly", True)])
    assert scene_planner._set_names_line("The Treasury lies deeper still.", AMBER, pool + context, PLACES)
    assert "noun model is unavailable" in caplog.text
