"""rc104 (improvement rows 54 and 7, the map half): a Reel's locator map is never on screen before 10.0 s.

Production, 27 to 29 Dec: the map stood on the beat after the hook, at 3 to 5 s, in 10 of the 11 run folders read
(scene_planner.map_beat took the strongest naming beat whatever its time, and the beat after the hook when the hook
named the place). The rule now reads the beats' start times: the first beat from 10.0 s on that names the place (or
whose sentence does) while that is in the Reel's first half, else the first free beat from 10.0 s on once the place
has been named, never a line that names another place; else no map and one line on the review card saying why.

tests/fixtures/rc104_map_runs.json holds what the placement reads of those eleven runs and nothing else: the words
and their times (words.json), the beats' starts (script_metadata.json "beat_times"), the topic's place, the beats
the other graphics held and where the map was. No model, network or repository write.
"""
import json
from pathlib import Path

import pytest
from PIL import Image

from src import beat_cues, config, graphic_match, scene_planner as sp
from src.lineage import record_graphic

RUNS = json.loads((Path(__file__).parent / "fixtures" / "rc104_map_runs.json").read_text(encoding="utf-8"))
# beat (1-based) and first frame's time of the map under the rule. sph and san3 have a beat from 10 s on, in the Reel's
# first half, that names the place; the others take the first free beat from 10 s on that names no other place (ob,
# ob2, ob3: after the number card's; gw: after "discerned at the Moon,"; hal: after "Inside the Oracle Room,"; cal:
# its naming beat, at 34.6 s of 49.5, is past the half)
NOW = {"ob": (5, 19.6), "ob2": (5, 17.4), "ob3": (5, 17.4), "ob4": (4, 11.433), "gw": (5, 19.267),
       "san2": (4, 12.167), "baal2": (4, 12.867), "cal": (4, 13.533), "hal": (6, 21.933), "sph": (6, 19.233),
       "san3": (6, 17.6)}
NAMED = {"sph", "san3"}


def _graphic(folder: Path, name: str, inputs: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    code, g = folder / "draw.py", folder / name
    code.write_bytes(b"drawing code")
    g.write_bytes(b"graphic")
    Image.new("RGB", (32, 32), (0, 0, 120)).save(g.with_suffix(".jpg"))
    record_graphic(g, code, inputs)
    return g


def _map(folder: Path, location: dict) -> Path:
    """The run's map as graphics.map_place declares it: the topic's own point, with its region and city."""
    place = {"lat": 10.0, "lon": 10.0, "qid": "", "label": location["name"], "country": location["country"],
             "approximate": False, "matched": "name", **{k: location[k] for k in ("region", "city") if k in location}}
    return _graphic(folder, "graphic_map.mp4", {"builder": "map", "payload": {}, "place": place})


def _words(run: dict) -> list[dict]:
    return [{"word": w, "start": s, "dur": d} for w, s, d in run["words"]]


def _beats(words: list[dict], starts: list[float], seconds: float) -> list[dict]:
    """The beats as the run cut them (segment_beats' shape), from its recorded starts."""
    beats = []
    for k, start in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else seconds
        first = sum(w["start"] < start - 1e-3 for w in words) if k else 0
        last = sum(w["start"] < end - 1e-3 for w in words) if k + 1 < len(starts) else len(words)
        beats.append({"start": start, "end": end, "text": " ".join(w["word"] for w in words[first:last]),
                      "word_span": [first, last]})
    return sp._worded(beats, words)


def _run(tmp_path: Path, name: str) -> tuple[list[dict], Path, set[int]]:
    run = RUNS[name]
    beats = _beats(_words(run), run["beat_starts"], run["seconds"])
    return beats, _map(tmp_path / name, run["location"]), {b - 1 for b in run["other_graphics"].values()}


def _on_screen(beats: list[dict], at: int) -> float:
    """The first frame of beat `at` as the composer cuts it (graphic_timing.clip_seconds: cuts on the frame grid)."""
    return round(round(float(beats[at]["start"]) * config.VIDEO_FPS) / config.VIDEO_FPS, 3)


def _said(lines: list[tuple[float, str]], step: float = 0.3) -> list[dict]:
    return [{"word": w, "start": round(t0 + k * step, 3), "dur": 0.2}
            for t0, line in lines for k, w in enumerate(line.split())]


# ---------------------------------------------------------------- the production runs

@pytest.mark.parametrize("name", sorted(RUNS))
def test_the_map_of_a_production_run_is_never_before_ten_seconds(tmp_path, name):
    beats, place, taken = _run(tmp_path, name)
    assert RUNS[name]["map_was"]["start"] == _on_screen(beats, RUNS[name]["map_was"]["beat"] - 1)   # the replay's clock
    at = sp.map_beat(beats, place, taken)
    assert at is not None and at not in taken
    assert (sp.map_beat(beats, place, taken, carried=False) == at) == (name in NAMED)
    assert _on_screen(beats, at) >= 10.0
    assert (at + 1, _on_screen(beats, at)) == NOW[name]
    assert graphic_match.cued(place, beats[at])            # read on its beat: its place is said there or before it


def test_a_map_already_after_ten_seconds_keeps_its_beat(tmp_path):
    beats, place, taken = _run(tmp_path, "san3")
    assert (RUNS["san3"]["map_was"]["beat"], RUNS["san3"]["map_was"]["start"]) == (6, 17.6)
    at = sp.map_beat(beats, place, taken)
    assert (at + 1, _on_screen(beats, at)) == (6, 17.6)
    assert "Sichuan, China" in beats[at]["text"]           # the beat that names it, not the first from 10 s on (beat 4)
    assert beats[3]["start"] >= 10.0


def test_the_lock_never_puts_the_map_before_ten_seconds_and_a_number_card_keeps_its_beat(tmp_path):
    """ob: "Aswan, Egypt" is said at 5.6 s (beat 2) and never again; the first beat from 10 s on (beat 4, 12.56 s)
    says the number card's figure, so the card keeps it and the map takes the next."""
    run = RUNS["ob"]
    beats, place, _ = _run(tmp_path, "ob")
    numbers = _graphic(tmp_path / "ob", "graphic_numbers.mp4",
                       {"builder": "numbers", "payload": {"stat_cards": run["stat_cards"]}})
    locked = sp.lock_narrative_graphics(beats, [place, numbers])
    assert locked == {3: numbers, 4: place}
    assert all(beats[k]["start"] >= 10.0 for k, g in locked.items() if g == place)


@pytest.mark.parametrize("name", sorted(RUNS))
def test_no_graphic_lock_of_a_production_run_shows_the_map_early(tmp_path, name):
    beats, place, _ = _run(tmp_path, name)
    for k, g in sp.lock_narrative_graphics(beats, [place]).items():
        assert g != place or _on_screen(beats, k) >= 10.0


# ---------------------------------------------------------------- the rule, on made-up lines

PLACE = {"name": "Stone City", "city": "Harlow", "region": "North Vale", "country": "Freedonia"}
PLACE_SAID = {"label": "Stone City", "city": "Harlow", "region": "North Vale", "country": "Freedonia"}
LINES = [(0.0, "Why was the Stone City in Freedonia left unfinished?"), (4.0, "Workers cut the first blocks by hand."),
         (8.0, "Then the quarry flooded."), (11.0, "Nobody came back for a century."),
         (15.0, "Today the Stone City stands in Freedonia."), (19.0, "And the question stays open.")]


def _made(tmp_path: Path, lines: list[tuple[float, str]]) -> tuple[list[dict], list[dict], Path]:
    words = _said(lines)
    return _beats(words, [t for t, _ in lines], lines[-1][0] + 4.0), words, _map(tmp_path, PLACE)


def test_the_first_beat_from_ten_seconds_that_names_the_place_wins_in_the_reel_s_first_half(tmp_path):
    longer = [*LINES, (23.0, "Its builders left no record."), (27.0, "Was the rock or the plan at fault?")]
    beats, _, place = _made(tmp_path, longer)               # 31 s
    assert sp.map_beat(beats, place) == 4                   # 15.0 s: named there; not 4.0 s, not 11.0 s
    assert sp.map_beat(beats, place, {4}) == 3              # that beat taken: the first free one from 10 s on
    assert sp.map_beat(beats, place, {3, 4}) == 5
    assert sp.map_beat(beats, place, carried=False) == 4 and sp.map_beat(beats, place, {4}, carried=False) is None
    beats, _, _ = _made(tmp_path, LINES)                    # 23 s: named at 15.0 s, past its half
    assert sp.map_beat(beats, place) == 3 and beats[3]["start"] == 11.0     # the first line that follows the naming
    assert sp.map_beat(beats, place, carried=False) is None


def test_a_place_named_only_before_ten_seconds_is_shown_on_the_first_beat_from_ten(tmp_path):
    lines = [*LINES[:4], (15.0, "Today it stands empty."), LINES[5]]
    beats, _, place = _made(tmp_path, lines)
    assert sp.map_beat(beats, place) == 3 and beats[3]["start"] == 11.0
    assert graphic_match.on_beat(place, beats[1]) == 0 and not graphic_match.carries(place, beats[1])   # 4.0 s
    assert graphic_match.on_beat(place, beats[2]) == 0                                                  # 8.0 s
    assert graphic_match.on_beat(place, beats[3]) >= graphic_match.THRESHOLD


def test_no_beat_from_ten_seconds_or_a_place_never_named_gives_no_map_and_one_line_saying_why(tmp_path):
    beats, _, place = _made(tmp_path, LINES[:3])                       # the last beat starts at 8.0 s
    photos = [tmp_path / "photo.jpg"] * 6
    assert sp.map_beat(beats, place) is None
    assert sp.map_note(beats, photos[:3], [photos[0], place]) == (
        "🗺️ Map: not shown. No line starts at or after 10 s, and the map never comes earlier.")
    unnamed = [(t, line.replace("Stone City", "site").replace("in Freedonia", "there")) for t, line in LINES]
    beats, _, _ = _made(tmp_path, unnamed)
    assert sp.map_beat(beats, place) is None
    assert sp.map_note(beats, photos, [photos[0], place]) == (
        "🗺️ Map: not shown. No line from 10 s on can carry it: its place is not said by then, or the line names "
        "another place or is too short to read it.")
    beats, _, _ = _made(tmp_path, LINES)
    assert sp.map_note(beats, photos, [photos[0], place]) == (
        "🗺️ Map: not shown. The lines from 10 s on that could carry it went to other pictures.")
    assert sp.map_note(beats, [*photos[:4], place, photos[0]], [photos[0], place]) == ""    # it is on screen
    assert sp.map_note(beats, photos, photos) == ""                                         # no map was made
    main = (Path(__file__).parents[1] / "main.py").read_text(encoding="utf-8")              # on the review card
    card = main.split('payload["scene_plan_note"] = "\\n".join(n for n in (d')[1][:400]
    assert "map_note(beats, scenes, candidates)," in card


def test_the_planner_cannot_put_the_map_before_ten_seconds(tmp_path, monkeypatch):
    """The picture planner's own pick of the map for the beat after the hook (it names the place) becomes a photo
    there; the map stands once, on the first beat from 10 s on."""
    beats, _, place = _made(tmp_path, LINES)
    photos = []
    for i in range(6):
        photos.append(tmp_path / f"p{i}.jpg")
        Image.new("RGB", (64, 64), (i * 40, 0, 0)).save(photos[-1])
    monkeypatch.setattr(sp, "claude_available", lambda: True)
    monkeypatch.setattr(sp.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(sp, "structured_call", lambda *a, **k: sp.ScenePlan(images=[1, 7, 2, 3, 4, 5], notes="planner"))
    scenes, _, _ = sp.plan_scenes(beats, [*photos, place], use_storyboard=False)
    assert [k for k, s in enumerate(scenes) if s == place] == [3]
    early = [dict(b) for b in beats[:3]]                    # a Reel with no beat from 10 s on: the pick is refused
    monkeypatch.setattr(sp, "structured_call", lambda *a, **k: sp.ScenePlan(images=[1, 7, 2], notes="planner"))
    scenes, _, _ = sp.plan_scenes(early, [*photos, place], use_storyboard=False)
    assert place not in scenes


def test_a_cut_is_never_moved_to_start_the_map_before_ten_seconds(tmp_path, monkeypatch):
    """fit_graphic_beats lengthens a graphic's beat into the pause before it: for the map, not past 10.0 s."""
    lines = [(0.0, "Why was the Stone City in Freedonia left unfinished?"), (4.0, "Workers cut blocks."),
             (10.4, "Nobody came back."), (14.0, "And the question stays open.")]
    beats, words, place = _made(tmp_path, lines)
    scenes = [tmp_path / "a.jpg", tmp_path / "b.jpg", place, tmp_path / "c.jpg"]
    durations = [b["end"] - b["start"] for b in beats]
    monkeypatch.setattr(graphic_match, "cued", lambda clip, beat: True)
    monkeypatch.setattr(graphic_match, "early", lambda clip, beat: 2.0)        # it asks for 2 s more
    numbers = tmp_path / "graphic_numbers.mp4"
    nb, nd, moves = sp.fit_graphic_beats(beats, [*scenes[:2], numbers, scenes[3]], durations, words)
    assert nb[2]["start"] == pytest.approx(8.4)             # any other graphic takes the pause it asks for
    nb, nd, moves = sp.fit_graphic_beats(beats, scenes, durations, words)
    assert nb[2]["start"] == pytest.approx(10.0) and nd[2] == pytest.approx(4.0) and sum(nd) == pytest.approx(18.0)
    assert [(m["cut"], m["seconds"] if m["cut"] == "earlier" else m["short_s"]) for m in moves] == [
        ("earlier", pytest.approx(0.4)), ("kept", pytest.approx(1.6))]


def test_the_draw_for_a_beat_reads_the_same_clock(tmp_path, monkeypatch):
    """graphics.draw_for_beats cuts its beats from the words: a map on a beat from 10 s on is worded by the place
    said before it. If the cut moves too early after photo coverage was checked, stop before composing a repeat."""
    from src import graphics
    from src.visual_engine import MissingAssetsError
    run = RUNS["ob"]
    words, clip = _words(run), _map(tmp_path, run["location"])
    starts = run["beat_starts"]
    durations = [b - a for a, b in zip(starts, [*starts[1:], run["seconds"]], strict=True)]
    asked = []

    def fake(payload, topic, work_dir, beat=None, **kw):
        asked.append(beat)
        return []
    monkeypatch.setattr(graphics, "make_all", fake)
    monkeypatch.setattr(graphics, "map_place", lambda topic: dict(graphic_match.place_of(clip)))

    shown: list[Path] = []

    def draw(at: int, payload: dict) -> dict:
        asked.clear()
        scenes = [clip if k == at else tmp_path / f"p{k}.jpg" for k in range(len(starts))]
        shown[:], rows = graphics.draw_for_beats(scenes, durations, run["seconds"], words, payload, {}, tmp_path)
        return rows[0]
    row = draw(4, {})                                        # 19.6 s, "weighing around 1,200 short tons, ..."
    plan = asked[0][2]
    assert plan is not None and plan.place["name"] == "Aswan Granite Quarries" and row["start"] == 19.6
    assert shown[4] == clip                                  # (the stub draws nothing: its resting picture)
    payload = {"scene_plan_note": "Existing reason."}
    with pytest.raises(MissingAssetsError, match="before 10 s"):
        draw(1, payload)                                     # 4.4 s, "In the stone quarries of Aswan, Egypt, ..."
    assert asked == []
    assert payload["scene_plan_note"].startswith("Existing reason.\n🗺️")
    assert "beat 2" in payload["scene_plan_note"] and "before 10 s" in payload["scene_plan_note"]
    # with nothing said before it, a beat from 10 s on that does not name the place cannot carry it
    elsewhere = {**graphic_match.place_of(clip), "label": "Stone City", "city": "Harlow", "region": "Vale",
                 "country": "Ruritania"}
    monkeypatch.setattr(graphics, "map_place", lambda topic: elsewhere)
    payload = {}
    with pytest.raises(MissingAssetsError, match="does not name the place"):
        draw(4, payload)
    assert asked == [] and "beat 5" in payload["scene_plan_note"]


# ---------------------------------------------------------------- review round 1 (29 Dec): the holes

ELSEWHERE = [*LINES[:3], (11.0, "The blocks were shipped down the river to Karnak and Luxor."),
             (16.0, "And the question stays open today.")]


def test_a_long_held_still_never_gives_its_pause_to_a_map_before_ten_seconds(tmp_path):
    """fit_holds runs after fit_graphic_beats: a still held 6.6 s before the map's beat at 10.4 s, its words over by
    5.6 s, moved the map's cut to 9.8 s."""
    lines = [LINES[0], (3.8, "Workers cut blocks by hand."), (10.4, "Nobody came back for a century."),
             (14.0, "And the question stays open today.")]
    beats, words, place = _made(tmp_path, lines)
    assert sp.map_beat(beats, place) == 2
    stills = [tmp_path / f"{c}.jpg" for c in "abcd"]
    durations = [b["end"] - b["start"] for b in beats]

    def fitted(scenes: list[Path]) -> tuple[list[dict], list[float], list[dict]]:
        nb, nd, _ = sp.fit_graphic_beats([dict(b) for b in beats], scenes, list(durations), words)
        return sp.fit_holds(nb, scenes, nd, words)
    nb, nd, moves = fitted([*stills[:2], tmp_path / "graphic_numbers.mp4", stills[3]])
    assert nb[2]["start"] == pytest.approx(9.8) and [m["cut"] for m in moves] == ["earlier"]   # any other graphic
    nb, nd, moves = fitted([*stills[:2], place, stills[3]])
    assert nb[2]["start"] == pytest.approx(10.4) and not beat_cues.map_early(nb[2]["start"])
    assert nd == pytest.approx(durations) and graphic_match.cued(place, nb[2])
    assert all(m["beat"] != 3 for m in moves)


@pytest.mark.parametrize("line", [
    "The blocks were shipped down the river to Karnak and Luxor.",
    "William Stukeley wrote the wall may be discerned at the Moon, and a 1932 Ripley's",      # gw, beat 4
    "Its twin stands in Rome today.", "Traders carried the salt from Timbuktu.",
    "A copy was raised near Paris, France, a century later."])
def test_a_line_that_names_another_place_is_told(line):
    assert beat_cues.names_another(PLACE_SAID, line)


@pytest.mark.parametrize("line", [
    "Nobody came back for a century.", "Today the Stone City stands in Freedonia.",
    "In Harlow, the quarry lies in North Vale.", "In 1922, Reginald Engelbach investigated the unfinished obelisk.",
    "Cannonfire from Napoleon Bonaparte's troops during his 1798 Egyptian campaign",          # sph, beat 4
    "Antonio de la Ascension's chart, and Henry Briggs printed the insular claim in",         # cal, beat 4
    "It was meant for the Temple of Jupiter.", "In Roman times the work stopped.",
    "In January the rains came. Then the quarry flooded."])
def test_a_line_that_names_no_other_place_is_not(line):
    assert not beat_cues.names_another(PLACE_SAID, line)


def test_a_name_the_beat_before_said_is_not_this_beat_s():
    """gw, beats 4 and 5: "... discerned at the Moon, and a 1932 Ripley's | cartoon repeated the claim."."""
    before = "William Stukeley wrote the wall may be discerned at the Moon, and a 1932 Ripley's"
    assert not beat_cues.names_another(PLACE_SAID, "cartoon repeated the claim.", before)
    assert beat_cues.names_another(PLACE_SAID, "Karnak and Luxor, where they stand.", "The blocks went to")
    assert beat_cues.names_another(PLACE_SAID, "Valley, far away.", "The blocks went to Karnak")


def test_a_line_about_another_place_never_gets_the_map(tmp_path):
    """The narration before a beat from 10 s on is carried with it, so the map was taken on "shipped down the river to
    Karnak and Luxor": the lock, the planner's own pick, the filler and the cascade's map tier all read the same
    plan (beat_cues.map_plan), which now reads the beat's own line too."""
    from src import picture_coverage as pc
    beats, _, place = _made(tmp_path, ELSEWHERE)
    photo = tmp_path / "photo.jpg"
    assert "Karnak" in beats[3]["text"] and beats[3]["start"] == 11.0
    assert sp.map_beat(beats, place) == 4
    assert graphic_match._plan(place, beats[3]).why == "its beat names another place"
    assert not graphic_match.carries(place, beats[3]) and graphic_match.carries(place, beats[4])
    assert sp.lock_narrative_graphics(beats, [place]) == {4: place}
    assert sp.keep_if_it_matches(place, beats[3], photo) == photo
    assert sp.keep_if_it_matches(place, beats[4], photo) == place
    out, durations = [photo] * 5, [b["end"] - b["start"] for b in beats]
    assert sp._filler_graphic(3, beats[3], out, [place], durations) is None
    assert sp._filler_graphic(4, beats[4], out, [place], durations) == place

    def cascade(k: int) -> tuple[str, Path] | None:
        return sp._cascade_fill(k, beats[k]["text"], out, [place], durations, {}, None, "", only=(pc.MAP,),
                                beat=beats[k])
    assert cascade(3) is None and cascade(4) == (pc.MAP, place)
    # a line that names our own place is judged where it names it, as before (tests/test_rc100_map.py: "Machu Picchu
    # in the Andes", "The British Museum in Bloomsbury" keep their map; "deliver water to Rome" does not)
    both = [*LINES[:3], (11.0, "Today the Stone City in the Iron Hills stands empty."), ELSEWHERE[4]]
    beats, _, _ = _made(tmp_path, both)
    assert beat_cues.names_another(PLACE_SAID, beats[3]["text"]) and sp.map_beat(beats, place) == 3
    beats, _, _ = _made(tmp_path, ELSEWHERE[:4])          # no other line from 10 s on: no map, and the card says so
    assert sp.map_beat(beats, place) is None
    assert sp.map_note(beats, [photo] * 4, [photo, place]) == (
        "🗺️ Map: not shown. No line from 10 s on can carry it: its place is not said by then, or the line names "
        "another place or is too short to read it.")


@pytest.mark.parametrize("name", sorted(RUNS))
def test_no_production_run_shows_the_map_on_a_line_that_names_another_place(tmp_path, name):
    beats, place, taken = _run(tmp_path, name)
    spec = graphic_match.place_of(place)
    for k, beat in enumerate(beats):
        said = beat_cues.place_said(spec, beat["text"], " ".join(beat["before"]), " ".join(beat["after"]))
        if not said and beat_cues.names_another(spec, beat["text"], " ".join(beat["before"])):
            assert not graphic_match.carries(place, beat)
            assert sp.map_beat(beats, place, taken) != k


@pytest.mark.parametrize("line", [
    "At Stone City, workers sent the blocks to Karnak.",
    "Workers left Stone City for the city of Rome.",
    "Workers left Stone City for Rome.",
    "Karnak was the destination.",
    "In Rome they raised another monument.",
    "In Rome workers built its twin.",
    "Workers in Rome lifted the block.",
    "Stone City had a twin in Paris.",
    "At Stone City, the stones were cut. In Rome, they were raised.",
    "In Paris they kept a copy of Stone City.",
    "Traders took the stone from Stone City to Rome each spring.",
    "They sent it to Rome every year.",
    "Rome, Italy, housed a copy.",
    "A copy stood in New York City.",
    "Traders from Rome brought it here.",
    "The workers marched through Rome.",
])
def test_a_second_destination_does_not_take_the_sites_map(tmp_path, line):
    beats, _, place = _made(tmp_path, [*LINES[:3], (11.0, line), ELSEWHERE[4]])
    assert not graphic_match.carries(place, beats[3])
    assert sp.map_beat(beats, place) == 4


def test_a_map_rejected_for_its_line_stays_out_of_the_final_draw(tmp_path, monkeypatch):
    from src import graphics
    from src.visual_engine import MissingAssetsError

    beats, words, place = _made(tmp_path, ELSEWHERE)
    monkeypatch.setattr(graphics, "map_place", lambda topic: dict(graphic_match.place_of(place)))
    monkeypatch.setattr(graphics, "make_all", lambda *a, **kw: pytest.fail("map would be drawn on the wrong line"))
    scenes = [tmp_path / f"p{k}.jpg" for k in range(len(beats))]
    scenes[3] = place
    payload = {}
    with pytest.raises(MissingAssetsError, match=beat_cues.MAP_ELSEWHERE):
        graphics.draw_for_beats(scenes, [4, 4, 3, 5, 4], 20, words, payload, {}, tmp_path)
    assert "another place" in payload["scene_plan_note"]


def test_an_early_map_cannot_be_its_own_fallback_or_borrow_another_graphic(tmp_path):
    from src import graphics
    from src.visual_engine import MissingAssetsError

    _, words, place = _made(tmp_path, LINES)
    for scenes in ([place], [place, tmp_path / "graphic_numbers.mp4"]):
        with pytest.raises(MissingAssetsError, match="before 10 s"):
            graphics.draw_for_beats(scenes, [4] * len(scenes), 4 * len(scenes), words, {}, {}, tmp_path)


@pytest.mark.parametrize("line, at", [(LINES[1][1], 1), ("The stone was sent from Stone City to Karnak.", 3)])
def test_a_pinned_map_is_checked_on_the_new_clock_and_line(tmp_path, monkeypatch, line, at):
    lines = [*LINES[:4], ELSEWHERE[4]]
    lines[at] = (lines[at][0], line)
    beats, _, place = _made(tmp_path, lines)
    photos = [tmp_path / f"p{k}.jpg" for k in range(len(beats))]
    for k, photo in enumerate(photos):
        Image.new("RGB", (64, 64), (k * 40, 0, 0)).save(photo)
    monkeypatch.setattr(sp, "claude_available", lambda: True)
    monkeypatch.setattr(sp.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(sp, "structured_call", lambda *a, **kw: sp.ScenePlan(images=[1, 2, 3, 4, 5], notes="planner"))
    scenes, _, _ = sp.plan_scenes(beats, [*photos, place], pinned={at: place}, use_storyboard=False)
    assert scenes[at] != place
    assert scenes.count(place) == 1


def test_a_storyboard_cannot_restore_a_map_on_a_different_destination(tmp_path, monkeypatch):
    lines = [*LINES[:3], (11.0, "At Stone City, workers sent the blocks to Karnak."), ELSEWHERE[4]]
    beats, _, place = _made(tmp_path, lines)
    photos = [tmp_path / f"p{k}.jpg" for k in range(len(beats))]
    board = [{"text": b["text"], "file": (place if k == 3 else photos[k]).name} for k, b in enumerate(beats)]
    monkeypatch.setattr(sp.host_state, "exists", lambda path: path.name == "storyboard.json")
    monkeypatch.setattr(sp.host_state, "read_json", lambda path: board)
    scenes, _, notes = sp.plan_scenes(beats, [*photos, place])
    assert notes == sp.STORYBOARD_NOTES
    assert scenes[3] in photos and scenes[4] == place and scenes.count(place) == 1


@pytest.mark.parametrize("count", [1, 2])
def test_a_quote_at_a_place_keeps_the_reel_clock_for_the_map(tmp_path, monkeypatch, count):
    from src import card_composition as cards

    lines = [LINES[0], (4.0, "Workers cut the blocks at Stone City."), *LINES[2:]]
    lines += [(23.0 + 4 * k, f"Further evidence {k}.") for k in range(10)]
    beats, words, place = _made(tmp_path, lines)
    quote = " ".join(b["text"] for b in beats[1:1 + count])
    monkeypatch.setattr(cards, "load_contract", lambda p: {"kind": "quote", "seconds": 3, "narration_text": [quote]})
    cut = cards.card_cuts(beats, [tmp_path / "quote.mp4"], words)
    assert len(cut) == len(beats) + 1 - count
    assert cut[1]["word_span"] == [beats[1]["word_span"][0], beats[count]["word_span"][1]]
    assert cut[1]["words"] == [pair for b in beats[1:1 + count] for pair in b["words"]]
    assert cut[1]["before"] == beats[1]["before"] and cut[1]["after"] == beats[count]["after"]
    assert not graphic_match.carries(place, cut[1])
    at = sp.map_beat(cut, place)
    assert at is not None and _on_screen(cut, at) >= 10.0
    assert sp.map_note(cut, [tmp_path / "photo.jpg"] * len(cut), [place])
